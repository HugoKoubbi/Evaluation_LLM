import re
from pathlib import Path

from pypdf import PdfReader

# TeX math-italic fonts (Computer Modern CMMI, MathTime MT2MI*) place Greek letters in
# the OML encoding slots 0x00-0x27. When a PDF lacks a usable ToUnicode map, pypdf
# returns those slots as control characters or punctuation, e.g. \varphi as "'".
# Space (0x20, psi) and newline (0x0A, Omega) are left alone because pypdf itself
# inserts them while laying out text.
_MATH_ITALIC_FONT = re.compile(r"CMMI|MT2MI", re.IGNORECASE)
_OML_GREEK = str.maketrans(
    {
        0x00: "Γ", 0x01: "Δ", 0x02: "Θ", 0x03: "Λ", 0x04: "Ξ", 0x05: "Π",
        0x06: "Σ", 0x07: "Υ", 0x08: "Φ", 0x09: "Ψ", 0x0B: "α", 0x0C: "β",
        0x0D: "γ", 0x0E: "δ", 0x0F: "ϵ", 0x10: "ζ", 0x11: "η", 0x12: "θ",
        0x13: "ι", 0x14: "κ", 0x15: "λ", 0x16: "μ", 0x17: "ν", 0x18: "ξ",
        0x19: "π", 0x1A: "ρ", 0x1B: "σ", 0x1C: "τ", 0x1D: "υ", 0x1E: "ϕ",
        0x1F: "χ", 0x21: "ω", 0x22: "ε", 0x23: "ϑ", 0x24: "ϖ", 0x25: "ϱ",
        0x26: "ς", 0x27: "φ",
    }
)


def _page_text(page) -> str:
    parts: list[str] = []

    def visit(text: str, _cm, _tm, font_dict, _font_size) -> None:
        font = str(font_dict.get("/BaseFont", "")) if font_dict else ""
        if _MATH_ITALIC_FONT.search(font):
            text = text.translate(_OML_GREEK)
        parts.append(text)

    plain = page.extract_text(visitor_text=visit) or ""
    rebuilt = "".join(parts)
    # The visitor sees the same fragments extract_text joins; fall back if a pypdf
    # version ever assembles the page differently.
    if len(rebuilt) != len(plain):
        return plain.strip()
    return rebuilt.strip()


def extract_paper_text(path: Path) -> str:
    if path.suffix.lower() != ".pdf":
        raise ValueError("Paper input must be a PDF file.")
    if not path.is_file():
        raise FileNotFoundError(path)
    pages = [_page_text(page) for page in PdfReader(str(path)).pages]
    if not any(pages):
        raise ValueError("The PDF contains no extractable text.")
    return "\n\n".join(
        f"[PDF page {number}]\n{text or '[No extractable text]'}"
        for number, text in enumerate(pages, start=1)
    )
