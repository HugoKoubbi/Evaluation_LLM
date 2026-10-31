from pathlib import Path

from pypdf import PdfReader


def extract_paper_text(path: Path) -> str:
    if path.suffix.lower() != ".pdf":
        raise ValueError("Paper input must be a PDF file.")
    if not path.is_file():
        raise FileNotFoundError(path)
    pages = PdfReader(str(path)).pages
    text = "\n\n".join(page.extract_text() or "" for page in pages).strip()
    if not text:
        raise ValueError("The PDF contains no extractable text.")
    return text

