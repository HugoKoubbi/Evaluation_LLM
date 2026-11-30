from io import BytesIO

import pytest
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
    assert len(PdfReader(BytesIO(pdf)).pages) == 1


def test_render_typesets_inline_and_display_math() -> None:
    pdf = render_review(
        "## Main technical points: The equation is **inline "
        "$\\alpha \\in \\mathbb{R}$**. Assume x < y and use A & B; "
        "$x \\uparrow y$.\n\n"
        "\\[\n\\frac{x_i}{2} \\to 0\n\\]"
    )
    assert page_count(pdf) == 1
    text = PdfReader(BytesIO(pdf)).pages[0].extract_text()
    for symbol in (
        "Main technical points",
        "A & B",
        "𝛼",
        "∈",
        "ℝ",
        "The equation is inline",
        "𝑥",
        "𝑖",
        "2",
        "↑",
    ):
        assert symbol in text
    assert "**" not in text
    assert r"\frac" not in text
    assert r"\mathbb" not in text


def test_common_latex_math_commands_from_model_responses_render() -> None:
    pdf = render_review(
        r"Method: $x^\prime + \tfrac{1}{2}+\dots+\bar{x}\nearrow y\asymp z$"
        r" and $\inf_{x\in A\setminus B}f(x\otimes y)\mp c\gtrless 0\ast g$"
    )

    assert page_count(pdf) == 1
    text = PdfReader(BytesIO(pdf)).pages[0].extract_text()
    assert "′" in text
    assert "2" in text
    assert "⊗" in text
    assert "∓" in text


def test_blank_lines_render_without_losing_section_headings() -> None:
    pdf = render_review("\nQuestion and motivation\n\n\nMethod\n\n")
    assert page_count(pdf) == 1
    text = PdfReader(BytesIO(pdf)).pages[0].extract_text()
    assert "Question and motivation" in text
    assert "Method" in text


def test_typical_review_length_fits_on_one_page() -> None:
    paragraph = "The theorem identifies the limiting dynamics and gives quantitative error bounds. "
    sections = [
        "Question and motivation",
        "Method",
        "Main technical points",
        "Key results",
        "Limitations and caveats",
        "Overall assessment",
    ]
    review = "\n\n".join(f"{heading}\n{paragraph * 10}" for heading in sections)
    assert 550 <= len(review.split()) <= 750
    assert page_count(render_review(review)) == 1


def test_long_review_is_not_truncated_when_it_overflows() -> None:
    review = "Method\n" + ("A mathematical statement remains in the output. " * 1200)
    review += (
        "\n\nLimitations and caveats\n"
        "**Possible proof gap — Missing hypothesis (Theorem 2)**\n\n"
        "**Evidence.** The proof requires a nonzero gradient.\n\n"
        "**Impact.** The argument covers noncritical points."
    )
    pdf = render_review(review)
    reader = PdfReader(BytesIO(pdf))
    assert page_count(pdf) > 1
    text = reader.pages[-1].extract_text()
    assert "Possible proof gap" in text
    assert "Evidence." in text
    assert "Impact." in text
    assert "**" not in text


def test_unsafe_tex_commands_are_rejected() -> None:
    with pytest.raises(ValueError, match="Unsupported TeX math command"):
        render_review("Method\n$\\input{/etc/passwd}$")


def test_unclosed_inline_math_is_rejected() -> None:
    with pytest.raises(ValueError, match="Unclosed display or inline math delimiter"):
        render_review("Method\n$\\alpha")
