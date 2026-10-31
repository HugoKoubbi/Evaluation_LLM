from pypdf import PdfReader

from paper_review.render import page_count, render_review


def test_short_review_renders_to_one_page() -> None:
    pdf = render_review(
        "Question and motivation\nA concise question.\n"
        "Method\nA concise method.\nMain technical points\nA theorem.\n"
        "Key results\nA result.\n"
        "Limitations and caveats\nA caveat.\nOverall assessment\nGood."
    )
    assert page_count(pdf) == 1
    assert len(PdfReader(__import__("io").BytesIO(pdf)).pages) == 1


def test_render_escapes_math_like_markup_and_markdown_headings() -> None:
    pdf = render_review("## Main technical points:\nAssume x < y and use A & B.")
    assert page_count(pdf) == 1
