import json
from pathlib import Path

from paper_review.runs import create_run


def test_run_validity_includes_word_count_and_page_count(tmp_path: Path) -> None:
    paper = tmp_path / "paper.pdf"
    paper.write_bytes(b"paper bytes")
    response = "word " * 550

    run_dir = create_run(
        tmp_path / "runs",
        paper,
        "openai",
        response,
        b"pdf bytes",
        pages=1,
        model="model",
    )

    metadata = json.loads((run_dir / "metadata.json").read_text(encoding="utf-8"))
    assert metadata["word_count"] == 550
    assert metadata["valid"] is True

    short_run = create_run(
        tmp_path / "runs",
        paper,
        "openai",
        "word " * 549,
        b"pdf bytes",
        pages=1,
        model="short-model",
    )
    short_metadata = json.loads(
        (short_run / "metadata.json").read_text(encoding="utf-8")
    )
    assert short_metadata["word_count"] == 549
    assert short_metadata["valid"] is False


def test_standard_review_may_use_two_pages_but_not_three(tmp_path: Path) -> None:
    paper = tmp_path / "paper.pdf"
    paper.write_bytes(b"paper bytes")

    def valid(pages: int) -> bool:
        run_dir = create_run(
            tmp_path / "runs", paper, "openai", "word " * 600, b"pdf", pages=pages,
            model=f"model-{pages}",
        )
        return json.loads((run_dir / "metadata.json").read_text(encoding="utf-8"))["valid"]

    assert valid(2) is True
    assert valid(3) is False


def test_standard_review_word_limit_is_1000(tmp_path: Path) -> None:
    paper = tmp_path / "paper.pdf"
    paper.write_bytes(b"paper bytes")

    def valid(words: int) -> bool:
        run_dir = create_run(
            tmp_path / "runs", paper, "openai", "word " * words, b"pdf", pages=2,
            model=f"model-{words}",
        )
        return json.loads((run_dir / "metadata.json").read_text(encoding="utf-8"))["valid"]

    assert valid(1000) is True
    assert valid(1001) is False
