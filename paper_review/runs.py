from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path


def create_run(
    runs_dir: Path, paper: Path, provider_name: str, response: str, rendered_pdf: bytes
) -> Path:
    run_id = f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:8]}"
    run_dir = runs_dir / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    (run_dir / "paper.pdf").write_bytes(paper.read_bytes())
    (run_dir / "review.txt").write_text(response, encoding="utf-8")
    (run_dir / "review.pdf").write_bytes(rendered_pdf)
    (run_dir / "metadata.json").write_text(
        json.dumps(
            {
                "run_id": run_id,
                "paper": paper.name,
                "provider": provider_name,
                "pages": 1,
                "created_at": datetime.now(timezone.utc).isoformat(),
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return run_dir


def save_score(run_dir: Path, score: dict[str, object]) -> None:
    (run_dir / "score.json").write_text(json.dumps(score, indent=2), encoding="utf-8")

