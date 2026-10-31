from __future__ import annotations

from io import BytesIO
from xml.sax.saxutils import escape

from pypdf import PdfReader
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer


def render_review(text: str) -> bytes:
    output = BytesIO()
    document = SimpleDocTemplate(
        output,
        pagesize=A4,
        rightMargin=18 * mm,
        leftMargin=18 * mm,
        topMargin=15 * mm,
        bottomMargin=15 * mm,
    )
    styles = getSampleStyleSheet()
    body = styles["BodyText"]
    body.fontSize = 9
    body.leading = 11
    heading = styles["Heading2"]
    heading.fontSize = 11
    heading.leading = 13
    story = []
    for block in text.split("\n"):
        line = block.strip()
        if not line:
            story.append(Spacer(1, 3))
        elif line.lstrip("#").strip().lower().rstrip(":") in {
            "question and motivation",
            "method",
            "main technical points",
            "key results",
            "limitations and caveats",
            "overall assessment",
        }:
            title = line.lstrip("#").strip().rstrip(":")
            story.append(Paragraph(escape(title), heading))
        else:
            story.append(Paragraph(escape(line), body))
    document.build(story)
    return output.getvalue()


def page_count(pdf_bytes: bytes) -> int:
    return len(PdfReader(BytesIO(pdf_bytes)).pages)
