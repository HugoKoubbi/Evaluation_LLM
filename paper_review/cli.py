from __future__ import annotations

import argparse
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

from .config import Settings
from .evaluate import evaluate_paper
from .judge import judge_review
from .providers import configured_providers
from .render import page_count, render_review
from .runs import save_score


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Evaluate LLMs on one-page paper reviews.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    evaluate = subparsers.add_parser("evaluate")
    evaluate.add_argument("paper", type=Path)
    evaluate.add_argument("--provider", action="append", required=True, choices=["openai", "anthropic"])

    score = subparsers.add_parser("score")
    score.add_argument("run_dir", type=Path)
    for field in ("accuracy", "coverage", "clarity", "critique"):
        score.add_argument(f"--{field}", type=int, required=True, choices=range(1, 6))
    score.add_argument("--notes", default="")

    judge = subparsers.add_parser("judge")
    judge.add_argument("run_dir", type=Path)
    judge.add_argument("--provider", required=True, choices=["openai", "anthropic"])

    config = subparsers.add_parser(
        "config",
        help="Show which providers are configured without displaying credentials.",
    )

    render = subparsers.add_parser("render", help="Render a saved review text file to a one-page PDF.")
    render.add_argument("review", type=Path)
    render.add_argument("--output", type=Path)

    args = parser.parse_args()
    if args.command == "score":
        save_score(
            args.run_dir,
            {
                "accuracy": args.accuracy,
                "coverage": args.coverage,
                "clarity": args.clarity,
                "critique": args.critique,
                "notes": args.notes,
                "scored_at": datetime.now(timezone.utc).isoformat(),
            },
        )
        print(f"Saved score to {args.run_dir / 'score.json'}")
        return

    settings = Settings.from_env()
    if args.command == "config":
        available = settings.available_providers()
        print("Configured providers: " + (", ".join(available) if available else "none"))
        print(f"Runs directory: {settings.runs_dir}")
        return
    if args.command == "render":
        if not args.review.is_file():
            raise FileNotFoundError(args.review)
        pdf = render_review(args.review.read_text(encoding="utf-8"))
        output = args.output or args.review.with_suffix(".pdf")
        output.write_bytes(pdf)
        pages = page_count(pdf)
        if pages != 1:
            raise ValueError(f"Review rendered to {pages} pages; the hard limit is exactly one page.")
        print(f"Rendered one-page review: {output}")
        return

    if args.command == "judge":
        provider = configured_providers(settings, [args.provider])[0]
        result = judge_review(args.run_dir, provider)
        print(result)
        return

    for provider in configured_providers(settings, args.provider):
        run_dir = evaluate_paper(settings, args.paper, provider)
        print(f"{provider.name}: {run_dir}")
