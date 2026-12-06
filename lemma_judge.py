"""Grade natural-language proofs with an LLM judge.

For each ``generations/<model>/<task_id>.md`` (or ``.txt``/``.tex``) the judge gets the
task, the curator's note, the source paper's statement and proof pages as reference,
and the candidate proof. It returns a verdict, the first error, and a list of issues.
Judgments are saved to ``judgments/<judge>/<model>/<task_id>.json`` and summarized in
``judgment_results.csv``.

This is refereeing, not verification: judges miss subtle errors and can be fooled by
confident prose. Calibrate against human-graded proofs before relying on the numbers.
"""

from __future__ import annotations

import csv
import json
import re
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import Any

from pypdf import PdfReader

from paper_review.config import Settings
from paper_review.paper import _page_text
from lemma_generate import ProviderFactory, generate_with_retries, model_slug
from paper_review.providers import Provider

RUBRIC_VERSION = "proof-referee-v3-strict"
VERDICTS = ("correct", "minor_issues", "major_gap", "incorrect", "incomplete")
PASSING = frozenset({"correct"})
SEVERITIES = ("critical", "major", "minor")

JUDGE_SYSTEM = """You are a meticulous referee checking a candidate proof of a research-level
mathematical statement. Decide whether the candidate proof is a complete and correct
proof of the TASK STATEMENT, read with the TASK CONTEXT.

How to check:
- Check the candidate's own argument step by step. Recompute every consequential
  calculation, check every inequality direction and constant, and check that each
  cited fact is true and applies under the stated hypotheses.
- Check quantifiers and uniformity: what the constants depend on, whether a bound is
  uniform where the statement requires it, and whether limits and expectations are
  justified (integrability, measurability, interchange of limits).
- A different route from the reference is fine. Do not penalize style or brevity;
  penalize only missing or invalid mathematics.
- A standard named theorem may be cited without proof if its hypotheses are checked.
- Be a strict referee. Any false mathematical statement, invalid inference, or
  inequality that does not hold in the stated range is at least a "major" issue,
  even if the claim it supports is true and the repair is easy. A true claim with a
  wrong justification is still an error in the proof.
- Every part of a multi-part statement must be proved.
- The REFERENCE MATERIAL is extracted PDF text of the source paper: it may contain
  extraction artifacts, and the paper's proof may itself have gaps or prove a slightly
  different statement. The task statement is authoritative. Use the CURATOR NOTE, when
  present, to see how the task differs from the paper.
- A CURATOR REFERENCE PROOF, when present, is a checked proof of the task statement
  itself. Use it to locate the delicate steps, not as a template: a correct proof by
  another route is fine, and a candidate that matches it but skips a step it needs
  still has a gap.
- Do not trust the candidate's claims that a step is "standard", "clear" or "easy".

Verdicts:
- correct: every part is proved, every written step is valid, and any omitted
  details are routine for an expert.
- minor_issues: every written mathematical statement is true and every inference is
  valid, but there are presentational slips (typos, notation, a routine step left
  unjustified). A false statement anywhere is never a minor issue.
- major_gap: a step needs a nontrivial argument that is missing, or a key step is
  justified incorrectly although it may be true.
- incorrect: a false claim is used essentially, or the proof establishes a different
  or weaker statement.
- incomplete: some part of the statement is not addressed at all.

Return only a JSON object with these fields:
{
  "verdict": one of "correct", "minor_issues", "major_gap", "incorrect", "incomplete",
  "parts": [{"claim": short description of one part of the statement,
             "status": "proved" | "gap" | "wrong" | "missing"}],
  "first_error": null, or {"quote": exact short quote from the candidate proof,
                           "explanation": why it fails},
  "issues": [{"severity": "critical" | "major" | "minor",
              "quote": exact short quote from the candidate proof,
              "explanation": the problem and, if possible, how to repair it}],
  "summary": two or three sentences for a mathematician
}
Use "critical" for errors that break the proof, "major" for nontrivial gaps and for
any false statement or invalid inference, and "minor" only for presentational slips.
If any issue is "critical" or "major", the verdict must be "major_gap", "incorrect"
or "incomplete". "first_error" is the earliest critical or major issue."""


def _tex_excerpt(source: dict[str, Any], root: Path) -> str:
    """The statement and proof line ranges of a LaTeX source, for papers without a PDF."""
    tex = root / source["tex"]
    if not tex.is_file():
        return ""
    lines = tex.read_text(encoding="utf-8").splitlines()
    ranges = [source.get("statement_lines") or []] + list(source.get("proof_lines") or [])
    return "\n\n".join(
        f"[LaTeX source lines {start}-{end}]\n" + "\n".join(lines[start - 1:end])
        for start, end in (r for r in ranges if len(r) == 2)
    )


def reference_pages(record: dict[str, Any], root: Path) -> str:
    """Extract the statement and proof pages of the source paper, if any."""
    source = record.get("source") or {}
    if source.get("tex") and not source.get("pdf"):
        return _tex_excerpt(source, root)
    pdf = source.get("pdf")
    pages = sorted(set(source.get("statement_pages", [])) | set(source.get("proof_pages", [])))
    if not pdf or not pages or not (root / pdf).is_file():
        return ""
    reader = PdfReader(str(root / pdf))
    return "\n\n".join(
        f"[PDF page {page}]\n{_page_text(reader.pages[page - 1])}"
        for page in pages
        if 1 <= page <= len(reader.pages)
    )


def reference_proof(record: dict[str, Any], root: Path) -> str:
    """The curator's checked proof of the task statement, if the record names one."""
    path = (record.get("source") or {}).get("reference_proof")
    return (root / path).read_text(encoding="utf-8") if path and (root / path).is_file() else ""


def build_judge_prompt(record: dict[str, Any], proof: str, reference: str, curated: str = "") -> str:
    context = record["context"]
    if isinstance(context, list):
        context = "\n".join(context)
    note = (record.get("source") or {}).get("note")
    parts = [
        f"TASK CONTEXT:\n{context.strip()}",
        f"TASK STATEMENT:\n{record['statement'].strip()}",
    ]
    if note:
        parts.append(f"CURATOR NOTE (how the task was adapted from the paper):\n{note.strip()}")
    parts.append(
        "REFERENCE MATERIAL (source paper pages):\n" + reference
        if reference
        else "REFERENCE MATERIAL: none available; judge the proof on its own merits."
    )
    if curated.strip():
        parts.append(f"CURATOR REFERENCE PROOF (checked proof of the task statement):\n{curated.strip()}")
    parts.append(f"CANDIDATE PROOF:\n{proof.strip()}")
    return "\n\n".join(parts)


def parse_judgment(raw: str) -> dict[str, Any]:
    text = raw.strip()
    fenced = re.findall(r"```(?:json)?\s*\n(.*?)```", text, flags=re.DOTALL)
    if fenced:
        text = fenced[-1]
    elif not text.startswith("{"):
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end > start:
            text = text[start:end + 1]
    try:
        result = json.loads(text)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"judge did not return valid JSON: {raw[:300]!r}") from exc
    if not isinstance(result, dict) or result.get("verdict") not in VERDICTS:
        raise RuntimeError(f"judge verdict must be one of {', '.join(VERDICTS)}")
    issues = result.get("issues")
    if not isinstance(issues, list) or any(
        not isinstance(i, dict) or i.get("severity") not in SEVERITIES
        or not isinstance(i.get("explanation"), str)
        for i in issues
    ):
        raise RuntimeError("judge 'issues' must be a list of {severity, quote, explanation}")
    if not isinstance(result.get("summary"), str) or not result["summary"].strip():
        raise RuntimeError("judge response must include a summary")
    first = result.get("first_error")
    if first is not None and not (isinstance(first, dict) and isinstance(first.get("explanation"), str)):
        raise RuntimeError("judge 'first_error' must be null or {quote, explanation}")
    parts = result.get("parts") if isinstance(result.get("parts"), list) else []
    serious = any(i["severity"] in ("critical", "major") for i in issues)
    return {
        "verdict": result["verdict"],
        # Strict: the verdict must be "correct" and the judge's own issue list must agree.
        "passed": result["verdict"] in PASSING and not serious,
        "inconsistent": result["verdict"] in ("correct", "minor_issues") and serious,
        "parts": parts,
        "first_error": first,
        "issues": issues,
        "summary": result["summary"].strip(),
    }


def judge_provider(name: str, model: str | None) -> Provider:
    return ProviderFactory(Settings.from_env()).build(name, model)


def judge_slug(provider: Provider) -> str:
    return model_slug(getattr(provider, "model", None) or provider.name)


def judge_proof(
    record: dict[str, Any],
    proof_path: Path,
    provider: Provider,
    *,
    root: Path,
    output: Path,
    generation_model: str,
) -> dict[str, Any]:
    proof = proof_path.read_text(encoding="utf-8")
    if not proof.strip():
        raise ValueError(f"{proof_path} is empty")
    prompt = build_judge_prompt(record, proof, reference_pages(record, root), reference_proof(record, root))
    raw = generate_with_retries(provider, JUDGE_SYSTEM, prompt)
    result = parse_judgment(raw)
    result.update(
        task_id=record["id"],
        model=generation_model,
        proof_path=str(proof_path.relative_to(root)) if proof_path.is_relative_to(root) else str(proof_path),
        proof_sha256=sha256(proof.encode()).hexdigest(),
        judge_provider=provider.name,
        judge_model=getattr(provider, "model", None),
        rubric_version=RUBRIC_VERSION,
        prompt_sha256=sha256((JUDGE_SYSTEM + prompt).encode()).hexdigest(),
        judged_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        raw_response=raw,
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return result


def write_judgment_summary(results: list[dict[str, Any]], path: Path) -> None:
    """Merge results into the CSV, one row per (proof file, judge model)."""
    fields = ["task_id", "model", "judge_model", "rubric_version", "verdict", "passed", "n_critical",
              "n_major", "n_minor", "judged_at", "proof_path", "summary"]
    rows: dict[tuple[str, str], dict[str, str]] = {}
    if path.exists():
        with path.open(encoding="utf-8", newline="") as handle:
            rows = {(r["proof_path"], r["judge_model"]): r for r in csv.DictReader(handle)}
    for r in results:
        count = {s: sum(i["severity"] == s for i in r["issues"]) for s in SEVERITIES}
        rows[(r["proof_path"], str(r["judge_model"]))] = {
            "task_id": r["task_id"],
            "model": r["model"],
            "judge_model": str(r["judge_model"]),
            "rubric_version": str(r.get("rubric_version", "")),
            "verdict": r["verdict"],
            "passed": str(r["passed"]).lower(),
            "n_critical": str(count["critical"]),
            "n_major": str(count["major"]),
            "n_minor": str(count["minor"]),
            "judged_at": r["judged_at"],
            "proof_path": r["proof_path"],
            "summary": r["summary"].replace("\n", " "),
        }
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for key in sorted(rows, key=lambda k: (rows[k]["task_id"], rows[k]["model"], k[1])):
            writer.writerow(rows[key])
