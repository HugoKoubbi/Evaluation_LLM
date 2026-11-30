from __future__ import annotations

import html
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import HTMLResponse, Response

from .config import Settings
from .evaluate import evaluate_paper
from .providers import configured_providers

app = FastAPI(title="Paper Review LLM Evaluation")


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return """<!doctype html><title>Paper review evaluation</title>
    <h1>Paper review evaluation</h1>
    <form action="/evaluate" method="post" enctype="multipart/form-data">
      <label>Paper PDF <input type="file" name="paper" accept="application/pdf" required></label><br>
      <label>Providers <input name="providers" value="openai,anthropic"></label><br>
      <label><input type="checkbox" name="detailed" value="true"> Detailed review</label><br>
      <button>Evaluate</button>
    </form>"""


@app.post("/evaluate", response_class=HTMLResponse)
async def evaluate(
    paper: UploadFile = File(...), providers: str = Form(...), detailed: bool = Form(False)
) -> str:
    if not paper.filename or not paper.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Upload a PDF paper.")
    settings = Settings.from_env()
    incoming = settings.runs_dir / "_uploads"
    incoming.mkdir(parents=True, exist_ok=True)
    paper_path = incoming / Path(paper.filename).name
    paper_path.write_bytes(await paper.read())
    try:
        selected = configured_providers(settings, [p.strip() for p in providers.split(",") if p.strip()])
        runs = [evaluate_paper(settings, paper_path, provider, detailed=detailed) for provider in selected]
    except (ValueError, FileNotFoundError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    links = "".join(
        f'<li>{html.escape(run.relative_to(settings.runs_dir).as_posix())}: '
        f'<a href="/runs/{run.relative_to(settings.runs_dir).as_posix()}/review.pdf">PDF</a> '
        f'<a href="/runs/{run.relative_to(settings.runs_dir).as_posix()}/review.txt">text</a></li>'
        for run in runs
    )
    return f"<h1>Completed</h1><ul>{links}</ul><a href='/'>New evaluation</a>"


@app.get("/runs/{run_path:path}/{filename}")
def artifact(run_path: str, filename: str) -> Response:
    if filename not in {"review.pdf", "review.txt", "score.json", "judge.json", "metadata.json"}:
        raise HTTPException(status_code=404, detail="Artifact not found.")
    root = Settings.from_env().runs_dir.resolve()
    path = (root / run_path / filename).resolve()
    if root not in path.parents:
        raise HTTPException(status_code=404, detail="Artifact not found.")
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Artifact not found.")
    media_type = "application/pdf" if filename.endswith(".pdf") else "text/plain"
    return Response(path.read_bytes(), media_type=media_type)
