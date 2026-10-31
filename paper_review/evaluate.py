from pathlib import Path

from .config import Settings
from .paper import extract_paper_text
from .prompt import SYSTEM_PROMPT, build_prompt
from .providers import Provider
from .render import page_count, render_review
from .runs import create_run


def evaluate_paper(settings: Settings, paper: Path, provider: Provider) -> Path:
    text = extract_paper_text(paper)
    response = provider.generate(SYSTEM_PROMPT, build_prompt(text))
    rendered = render_review(response)
    pages = page_count(rendered)
    # Keep overlong responses for inspection and scoring. The run metadata records
    # the actual page count and marks the result invalid when it misses the contract.
    return create_run(
        settings.runs_dir,
        paper,
        provider.name,
        response,
        rendered,
        pages,
        getattr(provider, "model", None),
    )

