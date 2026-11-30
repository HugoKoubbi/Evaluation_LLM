from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path

from .judge import DETAILED_RUBRIC_VERSION, FOCUS_SCORES, RUBRIC_VERSION, SCORES


def _read_json(path: Path) -> dict[str, object]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Expected a JSON object in {path}")
    return data


def _judgment_summary(run_dir: Path, *, detailed: bool) -> str:
    try:
        judgment = _read_json(run_dir / "judge.json")
    except FileNotFoundError:
        return "unjudged"
    except ValueError:
        return "invalid judge.json"
    rubric = DETAILED_RUBRIC_VERSION if detailed else RUBRIC_VERSION
    if judgment.get("rubric_version") != rubric:
        return "different judge rubric"
    review = run_dir / "review.txt"
    try:
        review_hash = sha256(review.read_bytes()).hexdigest()
    except FileNotFoundError:
        return "review.txt missing"
    if review_hash != judgment.get("review_sha256"):
        return "review changed since judging"
    if any(
        type(judgment.get(score)) is not int or not 1 <= judgment[score] <= 5
        for score in SCORES
    ):
        return "invalid judge scores"
    scores = " ".join(str(judgment[field]) for field in FOCUS_SCORES)
    judge = judgment.get("judge_model") or judgment.get("judge_provider") or "unknown"
    return f"{scores} (accuracy {judgment['accuracy']}, judge {judge})"


def monitor_runs(
    runs_dir: Path, *, paper: str | None = None, model: str | None = None
) -> str:
    if not runs_dir.is_dir():
        raise FileNotFoundError(f"Runs directory does not exist: {runs_dir}")

    entries = []
    skipped = 0
    for path in runs_dir.rglob("metadata.json"):
        try:
            metadata = _read_json(path)
        except FileNotFoundError:
            continue
        except ValueError:
            skipped += 1
            continue
        if paper is not None and Path(str(metadata.get("paper", ""))).name != paper:
            continue
        if model is not None and metadata.get("model") != model:
            continue
        date = metadata.get("created_at") or metadata.get("date") or ""
        entries.append((str(date), path.parent, metadata))

    lines = [f"{len(entries)} run(s) in {runs_dir}"]
    if entries:
        lines.append("Judge scores (1–5): " + ", ".join(FOCUS_SCORES))
    for date, run_dir, metadata in sorted(entries, reverse=True):
        model_name = metadata.get("model") or metadata.get("provider") or "unknown model"
        detailed = metadata.get("review_mode") == "detailed"
        mode = "detailed" if detailed else "one-page"
        skills = metadata.get("review_skills")
        profile = "unrecorded"
        if isinstance(skills, list):
            profile = ", ".join(map(str, skills)) or "baseline"
        if fingerprint := metadata.get("system_prompt_sha256"):
            profile += f" [{str(fingerprint)[:8]}]"
        generation = metadata.get("generation_settings")
        reasoning = ""
        if isinstance(generation, dict):
            reasoning = (
                f" | Reasoning: {generation.get('reasoning_effort', '?')}, "
                f"cap {generation.get('max_tokens', '?')} tokens"
            )
        pages = metadata.get("pages")
        words = metadata.get("word_count")
        status = "unrecorded"
        if metadata.get("valid") is False:
            status = "fail"
        elif metadata.get("valid") is True and isinstance(words, int):
            status = "pass"
        lines.append(
            f"{date or 'undated'}  {Path(str(metadata.get('paper', '?'))).name}"
            f"  {model_name}  {run_dir.relative_to(runs_dir)}"
        )
        lines.append(
            f"  Mode: {mode} | Skills: {profile}{reasoning} | Format: {status}"
            f" ({pages if pages is not None else '?'} pages,"
            f" {words if words is not None else '?'} words)"
            f" | Judge: {_judgment_summary(run_dir, detailed=detailed)}"
        )
    if skipped:
        lines.append(f"Skipped {skipped} unreadable metadata file(s).")
    return "\n".join(lines)
