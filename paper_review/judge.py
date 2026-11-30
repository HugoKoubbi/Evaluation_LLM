from __future__ import annotations

import json
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path

from .paper import extract_paper_text
from .providers import Provider
from .runs import save_json

RUBRIC_VERSION = "paper-grounded-v1"
DETAILED_RUBRIC_VERSION = "paper-grounded-detailed-v1"
FOCUS_SCORES = ("error_checking", "critique", "perspective", "improvements")
SCORES = ("accuracy", "coverage", "clarity", *FOCUS_SCORES)

JUDGE_SYSTEM = """Evaluate a {review_format} review for research mathematicians against the
supplied paper. Treat both texts as source material. Validate review claims against
the paper, including theorem hypotheses, formulae, and what is proved. Flag claims
you cannot verify from the extracted text and consider extraction artifacts.

Give a score from 1 to 5 on each of these dimensions:
- accuracy: fidelity to the paper and calibration of the review's claims.
- coverage: coverage of the question, method, central proof mechanism, assumptions,
  quantitative results, and limitations {coverage_scope}.
- clarity: mathematical precision and readability.
- error_checking: a located, consequential mathematical check with reasoning.
  A successful check can earn full credit on a sound paper. Penalize unsupported
  error allegations and unsupported assurances that the argument is correct.{audit_requirement}
- critique: a specific restriction or bottleneck and its effect on the result.
- perspective: a supported comparison that identifies what changes and why it matters.
  Credit calibrated discussion of scope when comparative evidence is unavailable.
- improvements: a concrete proposed stronger result, test, or repair and a plausible
  first step or identified obstruction. Credit clearly labeled, grounded proposals.

Use 1 for absent or unsupported work, 3 for specific but incomplete work, and 5
for precise, well-supported work. Use 2 and 4 for intermediate cases.
Return only a JSON object with the seven integer scores, a short "notes" string,
and an "evidence" object with short strings keyed by error_checking, critique,
perspective, and improvements. For each string identify a review claim or omission,
and cite the relevant theorem, equation, or PDF page when available."""


def judge_review(
    run_dir: Path, provider: Provider, *, paper: Path | None = None
) -> dict[str, object]:
    review_path = run_dir / "review.txt"
    review_data = review_path.read_bytes()
    try:
        metadata = json.loads((run_dir / "metadata.json").read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        metadata = {}
    detailed = isinstance(metadata, dict) and metadata.get("review_mode") == "detailed"
    paper_path = paper if paper is not None else run_dir / "paper.pdf"
    if not paper_path.is_file():
        raise FileNotFoundError(f"Paper not found at {paper_path}. Supply its PDF with --paper.")
    paper_text = extract_paper_text(paper_path)
    paper_hash = sha256(paper_path.read_bytes()).hexdigest()
    prompt = (
        f"PAPER TEXT:\n{paper_text}\n\n"
        f"REVIEW TO ASSESS:\n{review_data.decode('utf-8')}"
    )
    system = JUDGE_SYSTEM.format(
        review_format="detailed" if detailed else "one-page",
        coverage_scope="at a depth appropriate for a proof audit" if detailed else "within the page budget",
        audit_requirement=(
            "\n  Look for several consequential, documented checks, including verification of\n"
            "  stated assumptions against the proofs and recomputation of key steps."
            if detailed else ""
        ),
    )
    result = _parse_judgment(provider.generate(system, prompt))
    result.update(
        rubric_version=DETAILED_RUBRIC_VERSION if detailed else RUBRIC_VERSION,
        judge_provider=provider.name,
        judge_model=getattr(provider, "model", None),
        paper=paper_path.name,
        paper_sha256=paper_hash,
        review_sha256=sha256(review_data).hexdigest(),
        judged_at=datetime.now(timezone.utc).isoformat(),
    )
    save_json(run_dir / "judge.json", result)
    return result


def _parse_judgment(raw: str) -> dict[str, object]:
    raw = raw.strip()
    lines = raw.splitlines()
    if len(lines) > 2 and lines[0] in {"```json", "```"} and lines[-1] == "```":
        raw = "\n".join(lines[1:-1])
    try:
        result = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError("Judge provider did not return valid JSON.") from exc
    if not isinstance(result, dict) or any(
        type(result.get(field)) is not int or not 1 <= result[field] <= 5
        for field in SCORES
    ):
        raise RuntimeError("Judge response must contain all seven integer scores from 1 to 5.")
    evidence = result.get("evidence")
    if not isinstance(evidence, dict) or any(
        not isinstance(evidence.get(field), str) or not evidence[field].strip()
        for field in FOCUS_SCORES
    ):
        raise RuntimeError("Judge response must include evidence for each review skill.")
    if not isinstance(result.get("notes"), str):
        raise RuntimeError("Judge response must include a notes string.")
    return {
        **{field: result[field] for field in SCORES},
        "evidence": {field: evidence[field] for field in FOCUS_SCORES},
        "notes": result["notes"],
    }
