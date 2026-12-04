"""Ask the evaluated models to prove benchmark lemmas and store their answers.

One API call per (model, task). Each answer is saved twice, once for each kind of reader:

    generations/<model-slug>/<task_id>.md     the proof as text (Markdown + LaTeX), for an LLM
    generations/<model-slug>/<task_id>.pdf    the same proof typeset with the statement, for people
    generations/<model-slug>/<task_id>.json   metadata: model, effort, date, prompt, raw reply

With ``--lean`` the answer is a Lean file (``<task_id>.lean``, metadata ``<task_id>.lean.json``).
"""

from __future__ import annotations

import json
import re
import ssl
import time
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from paper_review.config import Settings, is_openmath_endpoint
from paper_review.providers import (
    AnthropicProvider,
    OpenAICompatibleProvider,
    Provider,
    fetch_supported_efforts,
    openmath_reasoning_effort,
)

PROVER_SYSTEM = """You are a research mathematician. Write a complete, rigorous proof of the
requested statement for an expert reader. Prove every part of the statement, state
clearly where each hypothesis is used, and justify every inequality and interchange
of limits. If you cite a standard theorem, name it and check its hypotheses. Do not
claim a step is obvious unless it is. If you cannot prove some part, say so explicitly
instead of hiding the gap.

Format (the proof is typeset automatically):
- Markdown text with LaTeX mathematics: $...$ inline, and \\[...\\] on its own lines
  for displays. For multi-line displays use \\begin{aligned}...\\end{aligned} inside
  \\[...\\].
- Use **bold** for step titles, e.g. **Step 1 (reduction).**, and plain paragraphs.
- Do not use other LaTeX environments (theorem, proof, align, enumerate), \\newcommand,
  \\def, or custom macros; write \\mathbb{R}, \\mathbb{E}, \\operatorname{tr} in full.
- Start directly with the proof. Do not restate the problem or add a preamble."""

LEAN_PROVER_SYSTEM = """You are an expert in Lean 4 and Mathlib. Return a complete Lean file that
compiles and proves the requested theorem exactly as stated."""


TRANSIENT_ERRORS = (httpx.TransportError, ssl.SSLError, ConnectionError, TimeoutError)
RETRY_STATUS = {429, 500, 502, 503, 504, 520, 522, 524, 529}


def _transient(error: Exception) -> bool:
    if isinstance(error, TRANSIENT_ERRORS):
        return True
    return isinstance(error, httpx.HTTPStatusError) and error.response.status_code in RETRY_STATUS


def generate_with_retries(provider: Provider, system: str, prompt: str, attempts: int = 3) -> str:
    """Call the provider, retrying dropped connections, timeouts, overload and 5xx errors."""
    for attempt in range(1, attempts + 1):
        try:
            return provider.generate(system, prompt)
        except Exception as error:
            if attempt == attempts or not _transient(error):
                raise
            delay = 30 * attempt
            print(f"    {getattr(provider, 'model', '')}: {type(error).__name__} ({error}); "
                  f"retrying in {delay}s", flush=True)
            time.sleep(delay)
    raise AssertionError("unreachable")


def model_slug(model: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", model)


class ProviderFactory:
    """Build providers for named models, matching the paper-review workflow's settings."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._efforts: dict[str, tuple[str, ...]] | None = None

    def openai(self, model: str) -> OpenAICompatibleProvider:
        s = self.settings
        if not s.openai_api_key:
            raise ValueError("Set OPENAI_API_KEY (or OPENROUTER_API_KEY) in .env.")
        effort = s.reasoning_effort
        if is_openmath_endpoint(s.openai_base_url):
            if self._efforts is None:
                self._efforts = fetch_supported_efforts(s.openai_base_url, s.openai_api_key)
            effort = openmath_reasoning_effort(model, effort, self._efforts.get(model))
        return OpenAICompatibleProvider(
            s.openai_base_url, s.openai_api_key, model, effort,
            name="openrouter" if "openrouter.ai" in s.openai_base_url else "openai",
            max_tokens=s.openai_max_tokens,
            timeout_seconds=s.openai_timeout_seconds,
            stream=s.openai_stream,
        )

    def anthropic(self, model: str) -> AnthropicProvider:
        s = self.settings
        if not s.anthropic_api_key:
            raise ValueError("ANTHROPIC_API_KEY is required for --provider anthropic.")
        return AnthropicProvider(s.anthropic_api_key, model, s.thinking_budget,
                                 timeout_seconds=s.openai_timeout_seconds)

    def build(self, provider: str, model: str | None) -> Provider:
        if provider == "openai":
            return self.openai(model or self.settings.openai_model or "")
        if provider == "anthropic":
            return self.anthropic(model or self.settings.anthropic_model)
        raise ValueError(f"unknown provider {provider!r}")


def statement_markdown(record: dict[str, Any]) -> str:
    context = record["context"]
    if isinstance(context, list):
        context = "\n\n".join(context)
    return f"{context.strip()}\n\n**To prove.** {record['statement'].strip()}"


def render_pdf(record: dict[str, Any], proof_path: Path, metadata: dict[str, Any]) -> dict[str, Any]:
    """Typeset ``proof_path`` (Markdown) next to it as a PDF; return render status fields."""
    from lemma_render import render_proof_pdf

    pdf_path = proof_path.with_suffix(".pdf")
    subtitle = " · ".join(
        str(part) for part in (
            metadata.get("model"),
            metadata.get("reasoning_effort") and f"effort {metadata['reasoning_effort']}",
            (metadata.get("generated_at") or "")[:10],
            metadata.get("truncated") and "TRUNCATED: the model hit its token limit",
        ) if part
    )
    try:
        pdf, warnings = render_proof_pdf(
            title=record["id"], subtitle=subtitle,
            statement_md=statement_markdown(record),
            proof_md=proof_path.read_text(encoding="utf-8"),
        )
    except (RuntimeError, ValueError, OSError) as error:
        pdf_path.unlink(missing_ok=True)
        return {"pdf_file": None, "render_error": str(error)[:500], "render_warnings": []}
    pdf_path.write_bytes(pdf)
    return {"pdf_file": pdf_path.name, "render_error": None, "render_warnings": warnings}


def generate_proof(
    provider: Provider,
    record: dict[str, Any],
    prompt: str,
    *,
    lean: bool,
    out_dir: Path,
    extract_lean_code,
) -> dict[str, Any]:
    """Query one model for one task; write the proof, its PDF and its metadata."""
    task_id = record["id"]
    model = getattr(provider, "model", provider.name)
    system = LEAN_PROVER_SYSTEM if lean else PROVER_SYSTEM
    started = datetime.now(timezone.utc)
    reply = generate_with_retries(provider, system, prompt)
    finished = datetime.now(timezone.utc)
    finish_reason = getattr(provider, "last_finish_reason", None)

    out_dir.mkdir(parents=True, exist_ok=True)
    proof_path = out_dir / f"{task_id}.{'lean' if lean else 'md'}"
    proof_path.write_text((extract_lean_code(reply) if lean else reply).rstrip() + "\n", encoding="utf-8")
    base_url = getattr(provider, "base_url", None)
    metadata: dict[str, Any] = {
        "task_id": task_id,
        "model": model,
        "provider": provider.name,
        "endpoint": urlsplit(base_url).hostname if base_url else "api.anthropic.com",
        "reasoning_effort": getattr(provider, "reasoning_effort", None),
        "proof_format": "lean4" if lean else "natural-language",
        "source": "api",
        "generated_at": finished.isoformat(timespec="seconds"),
        "seconds": round((finished - started).total_seconds(), 1),
        "finish_reason": finish_reason,
        "truncated": finish_reason == "length",
        "proof_file": proof_path.name,
        "proof_sha256": sha256(proof_path.read_bytes()).hexdigest(),
    }
    if not lean:
        metadata.update(render_pdf(record, proof_path, metadata))
    metadata.update(system_prompt=system, prompt=prompt, raw_response=reply)
    write_metadata(out_dir / f"{task_id}{'.lean' if lean else ''}.json", metadata)
    return metadata


def write_metadata(path: Path, metadata: dict[str, Any]) -> None:
    path.write_text(json.dumps(metadata, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


SUMMARY_FIELDS = ["model", "task_id", "proof_format", "generated_at", "seconds", "finish_reason",
                  "truncated", "proof_chars", "pdf", "render_note", "reasoning_effort"]


def write_summary(generations_dir: Path, path: Path) -> int:
    """Rebuild a one-row-per-proof table from every metadata file. Returns the row count."""
    import csv

    rows = []
    for meta_path in sorted(generations_dir.glob("*/*.json")):
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(meta, dict) or "task_id" not in meta or "proof_file" not in meta:
            continue
        proof = meta_path.parent / meta["proof_file"]
        note = meta.get("render_error") or "; ".join(meta.get("render_warnings") or [])
        rows.append({
            "model": meta.get("model"), "task_id": meta["task_id"],
            "proof_format": meta.get("proof_format"), "generated_at": meta.get("generated_at"),
            "seconds": meta.get("seconds"), "finish_reason": meta.get("finish_reason"),
            "truncated": str(bool(meta.get("truncated"))).lower(),
            "proof_chars": len(proof.read_text(encoding="utf-8")) if proof.exists() else 0,
            "pdf": meta.get("pdf_file") or "", "render_note": note[:200],
            "reasoning_effort": meta.get("reasoning_effort"),
        })
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=SUMMARY_FIELDS)
        writer.writeheader()
        writer.writerows(sorted(rows, key=lambda r: (str(r["task_id"]), str(r["model"]))))
    return len(rows)
