from __future__ import annotations

import argparse
import json
import re
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import httpx
from dotenv import load_dotenv

from .config import Settings
from .evaluate import evaluate_models, evaluate_paper
from .judge import judge_review
from .monitor import monitor_runs
from .prompt import DEFAULT_SKILLS
from .providers import OPENMATH_MODELS, Provider, configured_providers
from .render import MAX_STANDARD_PAGES, page_count, render_review
from .runs import save_score


PROVIDERS = ("openai", "anthropic")


def _review_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--detailed", action="store_true", help="Audit proofs in depth and allow multiple pages."
    )
    skills = parser.add_mutually_exclusive_group()
    skills.add_argument(
        "--skill",
        action="append",
        metavar="NAME_OR_MD",
        help="Repeat to select skills. Defaults to " + ", ".join(DEFAULT_SKILLS) + ".",
    )
    skills.add_argument("--no-skills", action="store_true", help="Use the baseline prompt.")
    parser.add_argument("--judge-provider", choices=PROVIDERS, help="Score each saved review.")
    parser.add_argument("--judge-model", help="Override the configured judge model.")


def _judge_provider(settings: Settings, name: str, model: str | None) -> Provider:
    if model is not None:
        settings = replace(settings, **{f"{name}_model": model})
    return configured_providers(settings, [name])[0]


def _judge_generated(runs: list[Path], provider: Provider | None) -> int:
    if provider is None:
        return 0
    failures = 0
    for run_dir in runs:
        try:
            judge_review(run_dir, provider)
        except (httpx.HTTPError, OSError, ValueError, RuntimeError) as exc:
            failures += 1
            print(f"Judging failed for {run_dir}: {exc}", flush=True)
        else:
            print(f"Saved judgment to {run_dir / 'judge.json'}", flush=True)
    return failures


def _check_result(settings: Settings, args: argparse.Namespace) -> None:
    from .multipart import default_runs_dir, run_check

    if args.paper.suffix.lower() not in (".tex", ".pdf") or not args.paper.is_file():
        raise SystemExit("check-result needs the paper's main .tex file or its PDF.")
    is_pdf = args.paper.suffix.lower() == ".pdf"
    slug = re.sub(r"[^a-z0-9]+", "-", args.target.lower()).strip("-")
    results = run_check(
        _openmath_providers(settings, args.model), args.paper, args.target,
        pdf=args.paper if is_pdf else (args.pdf or args.paper.with_suffix(".pdf")),
        runs_dir=args.runs_dir or default_runs_dir(args.paper, settings.runs_dir),
        run_label=args.run_label or f"{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}-check-{slug}",
        jobs=args.jobs, companion=args.companion_tex,
    )
    print()
    failures = 0
    for model, run_dir, meta, error in results:
        if meta is None:
            failures += 1
            print(f"{model}: FAILED ({error})")
        else:
            print(f"{model}: {run_dir / 'check.md'} ({meta['word_count']} words)")
    if failures:
        raise SystemExit(1)


def _openmath_providers(settings: Settings, models: list[str] | None) -> list[Provider]:
    from .config import is_openmath_endpoint
    from .providers import OpenAICompatibleProvider, fetch_supported_efforts, openmath_reasoning_effort

    if not settings.openai_api_key:
        raise SystemExit("OPENAI_API_KEY is required to evaluate the Open Math models.")
    efforts = (
        fetch_supported_efforts(settings.openai_base_url, settings.openai_api_key)
        if is_openmath_endpoint(settings.openai_base_url) else {}
    )
    return [
        OpenAICompatibleProvider(
            settings.openai_base_url, settings.openai_api_key, model,
            openmath_reasoning_effort(model, settings.reasoning_effort, efforts.get(model)),
            max_tokens=settings.openai_max_tokens,
            timeout_seconds=settings.openai_timeout_seconds,
            stream=settings.openai_stream,
        )
        for model in (models or OPENMATH_MODELS)
    ]


def _evaluate_parts(settings: Settings, args: argparse.Namespace) -> None:
    from .multipart import default_runs_dir, new_run_label, run_models

    is_pdf = args.paper.suffix.lower() == ".pdf"
    if args.paper.suffix.lower() not in (".tex", ".pdf") or not args.paper.is_file():
        raise SystemExit("evaluate-parts needs the paper's main .tex file or its PDF.")
    if args.companion_tex and (not is_pdf or not args.companion_tex.is_file()):
        raise SystemExit("--companion-tex needs a PDF paper and an existing .tex file.")
    providers = _openmath_providers(settings, args.model)
    results = run_models(
        providers, args.paper,
        pdf=args.paper if is_pdf else (args.pdf or args.paper.with_suffix(".pdf")),
        companion=args.companion_tex,
        checks_pattern=args.with_checks,
        runs_dir=args.runs_dir or default_runs_dir(args.paper, settings.runs_dir),
        run_label=args.run_label or new_run_label(),
        max_chars=args.max_chars, jobs=args.jobs,
    )
    failures = 0
    print()
    for model, run_dir, meta, error in results:
        if meta is None:
            failures += 1
            print(f"{model}: FAILED ({error}); partial output in {run_dir}")
        else:
            missing = [p["part"] for p in meta["parts"] if p.get("error")]
            note = f", missing part audits {missing}" if missing else ""
            print(f"{model}: {run_dir} ({meta['word_count']} words, {meta['pages']} pages{note})")
    if failures:
        raise SystemExit(1)


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Evaluate LLMs on mathematical paper reviews.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    evaluate = subparsers.add_parser("evaluate")
    evaluate.add_argument("paper", type=Path)
    evaluate.add_argument("--provider", action="append", required=True, choices=PROVIDERS)
    _review_options(evaluate)

    evaluate_all = subparsers.add_parser(
        "evaluate-all",
        help="Evaluate a paper with every configured Open Math model.",
    )
    evaluate_all.add_argument("paper", type=Path)
    evaluate_all.add_argument(
        "--model",
        action="append",
        choices=OPENMATH_MODELS,
        help="Run this model; repeat to select multiple (default: all eight).",
    )
    _review_options(evaluate_all)

    score = subparsers.add_parser("score")
    score.add_argument("run_dir", type=Path)
    for field in ("accuracy", "coverage", "clarity", "critique"):
        score.add_argument(f"--{field}", type=int, required=True, choices=range(1, 6))
    score.add_argument("--notes", default="")

    judge = subparsers.add_parser("judge", help="Score a saved review against its paper.")
    judge.add_argument("run_dir", type=Path)
    judge.add_argument("--provider", required=True, choices=PROVIDERS)
    judge.add_argument("--model", help="Override the configured judge model.")
    judge.add_argument("--paper", type=Path, help="Source PDF if the run has no paper.pdf.")

    monitor = subparsers.add_parser("monitor", help="Compare review format and quality across runs.")
    monitor.add_argument("runs_dir", nargs="?", type=Path, help="Defaults to PAPER_REVIEW_RUNS_DIR.")
    monitor.add_argument("--paper", type=Path, help="Filter by PDF filename.")
    monitor.add_argument("--model", help="Filter by review model ID.")

    subparsers.add_parser(
        "config",
        help="Show which providers are configured without displaying credentials.",
    )

    parts = subparsers.add_parser(
        "evaluate-parts",
        help="Detailed review of a long paper from its LaTeX source: one audit per part, then a synthesis.",
    )
    parts.add_argument("paper", type=Path,
                       help="Main .tex file of the paper, or its PDF when no source is available.")
    parts.add_argument("--pdf", type=Path, help="Compiled PDF (default: next to the .tex), for page numbers.")
    parts.add_argument("--companion-tex", type=Path,
                       help="With a PDF paper: LaTeX of another version (e.g. the arXiv preprint), "
                            "sent only to help read formulas.")
    parts.add_argument("--model", action="append", choices=OPENMATH_MODELS,
                       help="Run this Open Math model; repeat to select several (default: all eight).")
    parts.add_argument("--runs-dir", type=Path,
                       help="Default: Papers_reviews_file/<author>/runs for a paper under Papers/<author>/.")
    parts.add_argument("--run-label", help="Reuse a run directory name to resume; finished part audits are kept.")
    parts.add_argument("--max-chars", type=int, default=25_000, help="Largest part, in source characters.")
    parts.add_argument("--jobs", type=int, default=8, help="Models reviewed in parallel.")
    parts.add_argument(
        "--with-checks", metavar="RUN_GLOB",
        help="Give each model's synthesis its own focused checks from check-result runs "
        "whose run label matches this glob, e.g. '20261204-check-*'.",
    )

    check = subparsers.add_parser(
        "check-result",
        help="Ask each model to check one named result (statement and proof), with the paper as context.",
    )
    check.add_argument("paper", type=Path, help="Main .tex file of the paper, or its PDF.")
    check.add_argument("--target", required=True, help='The result to check, as printed, e.g. "Proposition 1".')
    check.add_argument("--pdf", type=Path, help="Compiled PDF (default: next to the .tex), for page numbers.")
    check.add_argument("--companion-tex", type=Path,
                       help="With a PDF paper: LaTeX of another version, sent only to help read formulas.")
    check.add_argument("--model", action="append", choices=OPENMATH_MODELS,
                       help="Run this Open Math model; repeat to select several (default: all eight).")
    check.add_argument("--runs-dir", type=Path)
    check.add_argument("--run-label", help="Run directory name (default: <time>-check-<target>).")
    check.add_argument("--jobs", type=int, default=8, help="Models run in parallel.")

    render = subparsers.add_parser("render", help="Render a saved review text file to PDF.")
    render.add_argument("review", type=Path)
    render.add_argument("--output", type=Path)
    render.add_argument("--detailed", action="store_true", help="Allow multiple pages.")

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
    if args.command == "monitor":
        print(
            monitor_runs(
                args.runs_dir or settings.runs_dir,
                paper=args.paper.name if args.paper else None,
                model=args.model,
            )
        )
        return
    if args.command == "config":
        available = settings.available_providers()
        print("Configured providers: " + (", ".join(available) if available else "none"))
        if settings.openai_api_key:
            print(
                f"OpenAI-compatible requests: effort {settings.reasoning_effort}, "
                f"cap {settings.openai_max_tokens:,} tokens, "
                f"timeout {settings.openai_timeout_seconds} s"
            )
        print(f"Runs directory: {settings.runs_dir}")
        return
    if args.command == "render":
        if not args.review.is_file():
            raise FileNotFoundError(args.review)
        pdf = render_review(args.review.read_text(encoding="utf-8"))
        output = args.output or args.review.with_suffix(".pdf")
        output.write_bytes(pdf)
        pages = page_count(pdf)
        if not args.detailed and pages > MAX_STANDARD_PAGES:
            raise ValueError(
                f"Review rendered to {pages} pages; the limit is {MAX_STANDARD_PAGES} pages."
            )
        print(f"Rendered review ({pages} page(s)): {output}")
        return

    if args.command == "evaluate-parts":
        _evaluate_parts(settings, args)
        return

    if args.command == "check-result":
        _check_result(settings, args)
        return

    if args.command == "judge":
        provider = _judge_provider(settings, args.provider, args.model)
        result = judge_review(args.run_dir, provider, paper=args.paper)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return

    if args.judge_model and not args.judge_provider:
        parser.error("--judge-model requires --judge-provider.")
    judge_provider = (
        _judge_provider(settings, args.judge_provider, args.judge_model)
        if args.judge_provider
        else None
    )
    selected_skills = () if args.no_skills else tuple(args.skill or DEFAULT_SKILLS)
    completed = []
    failures = 0
    if args.command == "evaluate-all":
        models = tuple(args.model) if args.model else OPENMATH_MODELS
        outcomes = evaluate_models(
            settings,
            args.paper,
            models,
            skills=selected_skills,
            detailed=args.detailed,
            on_model_start=lambda model: print(
                f"{model}: generating review (reasoning {settings.reasoning_effort})",
                flush=True,
            ),
        )
        for outcome in outcomes:
            if outcome.run_dir is None:
                failures += 1
                print(f"{outcome.model}: FAILED: {outcome.error}")
                continue
            completed.append(outcome.run_dir)
            metadata = json.loads(
                (outcome.run_dir / "metadata.json").read_text(encoding="utf-8")
            )
            status = "valid" if metadata["valid"] else "invalid"
            print(
                f"{outcome.model}: {outcome.run_dir} "
                f"({metadata['pages']} page(s), {status})",
                flush=True,
            )
    else:
        for provider in configured_providers(settings, args.provider):
            run_dir = evaluate_paper(
                settings, args.paper, provider, skills=selected_skills, detailed=args.detailed
            )
            completed.append(run_dir)
            print(f"{provider.name}: {run_dir}", flush=True)

    failures += _judge_generated(completed, judge_provider)
    if failures:
        raise SystemExit(1)
