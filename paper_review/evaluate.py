import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import httpx

from .config import Settings, is_openmath_endpoint
from .paper import extract_paper_text
from .prompt import DEFAULT_SKILLS, ReviewPrompt, build_prompt, review_system_prompt
from .providers import (
    OPENMATH_MODELS,
    OpenAICompatibleProvider,
    Provider,
    fetch_supported_efforts,
    openmath_reasoning_effort,
)
from .render import page_count, render_review
from .runs import create_failed_run, create_run


@dataclass(frozen=True)
class EvaluationOutcome:
    model: str
    run_dir: Path | None
    error: str | None


def _evaluate_prompt(
    settings: Settings,
    paper: Path,
    provider: Provider,
    prompt: ReviewPrompt,
) -> Path:
    generation_settings = None
    if isinstance(provider, OpenAICompatibleProvider):
        generation_settings = {
            "reasoning_effort": provider.reasoning_effort,
            "max_tokens": provider.max_tokens,
            "timeout_seconds": provider.timeout_seconds,
            "stream": provider.stream,
        }
    response = provider.generate(prompt.system, prompt.user)
    if generation_settings is not None:
        generation_settings["finish_reason"] = provider.last_finish_reason
    try:
        rendered = render_review(response)
    except (RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
        failed_dir = create_failed_run(
            settings.runs_dir,
            paper,
            provider.name,
            response,
            f"{type(exc).__name__}: {exc}",
            getattr(provider, "model", None),
            prompt=prompt,
            generation_settings=generation_settings,
        )
        raise RuntimeError(
            f"Review rendering failed; raw response saved to "
            f"{failed_dir / 'review.txt'}: {exc}"
        ) from exc
    pages = page_count(rendered)
    return create_run(
        settings.runs_dir,
        paper,
        provider.name,
        response,
        rendered,
        pages,
        getattr(provider, "model", None),
        prompt=prompt,
        generation_settings=generation_settings,
    )


def _prepare_prompt(
    paper: Path, skills: tuple[str, ...], *, detailed: bool = False
) -> ReviewPrompt:
    system, names = review_system_prompt(skills, detailed=detailed)
    user = build_prompt(extract_paper_text(paper), detailed=detailed)
    return ReviewPrompt(system, user, names, detailed=detailed)


def evaluate_paper(
    settings: Settings,
    paper: Path,
    provider: Provider,
    *,
    skills: tuple[str, ...] = DEFAULT_SKILLS,
    detailed: bool = False,
) -> Path:
    prompt = _prepare_prompt(paper, skills, detailed=detailed)
    return _evaluate_prompt(settings, paper, provider, prompt)


def evaluate_models(
    settings: Settings,
    paper: Path,
    models: tuple[str, ...] = OPENMATH_MODELS,
    *,
    skills: tuple[str, ...] = DEFAULT_SKILLS,
    detailed: bool = False,
    on_model_start: Callable[[str], None] | None = None,
) -> list[EvaluationOutcome]:
    if not settings.openai_api_key:
        raise ValueError("OPENAI_API_KEY is required to evaluate the Open Math models.")

    prompt = _prepare_prompt(paper, skills, detailed=detailed)
    outcomes: list[EvaluationOutcome] = []
    supported_efforts = (
        fetch_supported_efforts(settings.openai_base_url, settings.openai_api_key)
        if is_openmath_endpoint(settings.openai_base_url)
        else {}
    )
    for model in models:
        if on_model_start is not None:
            on_model_start(model)
        provider = OpenAICompatibleProvider(
            settings.openai_base_url,
            settings.openai_api_key,
            model,
            openmath_reasoning_effort(
                model, settings.reasoning_effort, supported_efforts.get(model)
            ),
            max_tokens=settings.openai_max_tokens,
            timeout_seconds=settings.openai_timeout_seconds,
            stream=settings.openai_stream,
        )
        try:
            run_dir = _evaluate_prompt(settings, paper, provider, prompt)
        except (
            httpx.HTTPError,
            RuntimeError,
            ValueError,
            subprocess.TimeoutExpired,
        ) as exc:
            outcomes.append(
                EvaluationOutcome(
                    model,
                    None,
                    f"{type(exc).__name__}: {exc}",
                )
            )
        else:
            outcomes.append(EvaluationOutcome(model, run_dir, None))
    return outcomes

