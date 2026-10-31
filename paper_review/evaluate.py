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
    if pages != 1:
        raise ValueError(
            f"{provider.name} produced a review rendering to {pages} pages; "
            "the hard limit is exactly one page."
        )
    return create_run(settings.runs_dir, paper, provider.name, response, rendered)

