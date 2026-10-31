from __future__ import annotations

import json
from pathlib import Path

from .providers import Provider

JUDGE_SYSTEM = """You are an impartial evaluator of one-page mathematical research-paper
reviews. Favor technically informative summaries over generic prose. Return only valid
JSON with integer scores from 1 to 5 for accuracy, coverage, clarity, and critique, plus
a short evidence-based notes string."""


def judge_review(run_dir: Path, provider: Provider) -> dict[str, object]:
    review_path = run_dir / "review.txt"
    if not review_path.is_file():
        raise FileNotFoundError(review_path)
    review = review_path.read_text(encoding="utf-8")
    prompt = (
        "Score this review. Accuracy means claims match the paper and distinguish proved "
        "results from heuristics. Coverage means it captures the question, method, main "
        "technical mechanism, assumptions/scaling, results, and limitations. Clarity "
        "means a mathematician can follow the objects and conclusions in one page. "
        "Critique means it identifies meaningful mathematical caveats rather than generic "
        "weaknesses.\n\n"
        f"REVIEW:\n{review}"
    )
    raw = provider.generate(JUDGE_SYSTEM, prompt)
    try:
        result = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError("Judge provider did not return valid JSON.") from exc
    fields = ("accuracy", "coverage", "clarity", "critique")
    if any(not isinstance(result.get(field), int) or not 1 <= result[field] <= 5 for field in fields):
        raise RuntimeError("Judge response must contain integer scores from 1 to 5.")
    (run_dir / "judge.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result
