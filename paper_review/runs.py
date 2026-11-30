from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

from .prompt import ReviewPrompt
from .render import MAX_STANDARD_PAGES

# Standard reviews target 550–750 words (see prompt.py); anything in 550–1,000 is
# accepted as valid.
MIN_STANDARD_WORDS = 550
MAX_STANDARD_WORDS = 1000


def save_json(path: Path, data: dict[str, object]) -> None:
    with NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as file:
        temporary = Path(file.name)
        try:
            json.dump(data, file, indent=2, ensure_ascii=False)
            file.write("\n")
            file.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def create_run(
    runs_dir: Path,
    paper: Path,
    provider_name: str,
    response: str,
    rendered_pdf: bytes,
    pages: int = 1,
    model: str | None = None,
    *,
    prompt: ReviewPrompt | None = None,
    generation_settings: dict[str, object] | None = None,
) -> Path:
    run_id = f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:8]}"
    word_count = len(response.split())
    run_parent = runs_dir / provider_name
    if model is not None:
        model_dir = model.replace("/", "__").replace(":", "_")
        run_parent = run_parent / model_dir
    run_dir = run_parent / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    (run_dir / "paper.pdf").write_bytes(paper.read_bytes())
    (run_dir / "review.txt").write_text(response, encoding="utf-8")
    (run_dir / "review.pdf").write_bytes(rendered_pdf)
    metadata = {
        "run_id": run_id,
        "paper": paper.name,
        "provider": provider_name,
        "pages": pages,
        "word_count": word_count,
        "valid": (
            pages >= 1 and word_count > 0
            if prompt is not None and prompt.detailed
            else 1 <= pages <= MAX_STANDARD_PAGES
            and MIN_STANDARD_WORDS <= word_count <= MAX_STANDARD_WORDS
        ),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    if model is not None:
        metadata["model"] = model
    if prompt is not None:
        metadata.update(prompt.metadata())
    if generation_settings is not None:
        metadata["generation_settings"] = generation_settings
    save_json(run_dir / "metadata.json", metadata)
    return run_dir


def create_failed_run(
    runs_dir: Path,
    paper: Path,
    provider_name: str,
    response: str,
    error: str,
    model: str | None = None,
    *,
    prompt: ReviewPrompt | None = None,
    generation_settings: dict[str, object] | None = None,
) -> Path:
    run_id = f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:8]}"
    word_count = len(response.split())
    run_parent = runs_dir / provider_name
    if model is not None:
        model_dir = model.replace("/", "__").replace(":", "_")
        run_parent = run_parent / model_dir
    run_dir = run_parent / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    (run_dir / "paper.pdf").write_bytes(paper.read_bytes())
    (run_dir / "review.txt").write_text(response, encoding="utf-8")
    metadata = {
        "run_id": run_id,
        "paper": paper.name,
        "provider": provider_name,
        "pages": None,
        "word_count": word_count,
        "valid": False,
        "render_error": error,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    if model is not None:
        metadata["model"] = model
    if prompt is not None:
        metadata.update(prompt.metadata())
    if generation_settings is not None:
        metadata["generation_settings"] = generation_settings
    save_json(run_dir / "metadata.json", metadata)
    return run_dir


def save_score(run_dir: Path, score: dict[str, object]) -> None:
    save_json(run_dir / "score.json", score)

