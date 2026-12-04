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


# MathTime Pro 2 fonts (MT2MI* math italic, MT2SY* symbols, MT2SYA* alternative
# symbols, MT2EXA extension, MT2MCT calligraphic) and AMS MSBM ship with ToUnicode maps that
# name each slot after its ASCII position, so "(" comes out as ".", "+" as "C", "=" as
# "D", "-" as "/NUL" and "<=" as "6". The tables below give the real characters. They
# follow the TeX OML/OMS/OMX layouts, with MathTime's own slots identified from the
# embedded glyph outlines (Interfaces Free Bound. 14 (2012), typeset by EMS Press).
# A slot not listed in a symbol font becomes U+FFFD rather than a misleading letter.
_GREEK = "ΓΔΘΛΞΠΣΥΦΨΩαβγδϵζηθικλμνξπρστυϕχψωεϑϖϱςφ"
_MATH_ITALIC = {
    **{i: c for i, c in enumerate(_GREEK)},
    46: "(", 47: ")", 58: ".", 59: ",", 60: "<", 61: "/", 62: ">", 64: "∂", 96: "ℓ",
    123: "ı", 124: "ȷ", 125: "℘", 140: "[", 141: "]",
    **{c: chr(c) for c in range(48, 58)},
    **{c: chr(c) for c in range(65, 91)},
    **{c: chr(c) for c in range(97, 123)},
}
_OMS = (
    "−·×∗÷⋄±∓⊕⊖⊗⊘⊙○∘•≍≡⊆⊇≤≥⪯⪰∼≈⊂⊃≪≫≺≻"
    "←→↑↓↔↗↘≃⇐⇒⇑⇓⇔↖↙∝′∞∈∋△▽̸↦∀∃¬∅ℜℑ⊤⊥ℵ"
)
_SYMBOLS = {
    **{i: c for i, c in enumerate(_OMS)},
    **{91 + i: c for i, c in enumerate("∪∩⊎∧∨⊢⊣⌊⌋⌈⌉{}⟨⟩|‖↕⇕∖≀√⨿∇∫⊔⊓⊑⊒§†‡¶♣♦♥♠")},
    # MathTime keeps operators where OMS has calligraphic capitals.
    67: "+", 68: "=", 69: "→", 73: ";", 79: "^", 81: "~", 87: ":", 133: "∉", 164: "≠",
}
_SYMBOLS_ALT = {54: "≤", 62: "≥", 120: "⌞"}
_EXTENSION = {
    **dict(zip(range(0, 16), "()[]⌊⌋⌈⌉{}⟨⟩|‖/\\")),
    **dict(zip(range(16, 48), "()()[]⌊⌋⌈⌉{}⟨⟩/\\()[]⌊⌋⌈⌉{}⟨⟩/\\/\\")),
    **{c: "" for c in range(48, 64)}, 60: "{", 61: "}",
    **dict(zip(range(64, 72), ["", "", "", "", "⟨", "⟩", "⨆", "⨆"])),
    **dict(zip(range(72, 98), "∮∮⨀⨀⨁⨁⨂⨂∑∏∫⋃⋂⨄⋀⋁∑∏∫⋃⋂⨄⋀⋁∐∐")),
    **dict(zip(range(98, 117), "^^^~~~[]⌊⌋⌈⌉{}√√√√√")),
    **{c: "" for c in range(117, 128)}, 136: "",
}
_STRUCK = dict(zip("CHNPQRZ", "ℂℍℕℙℚℝℤ"))
_SCRIPT = dict(zip("BEFHILMR", "ℬℰℱℋℐℒℳℛ"))  # \mathcal, drawn by MathTime in a curly style


def _letters(exceptions: dict[str, str], start: int) -> dict[int, str]:
    return {ord(c): exceptions.get(c, chr(start + ord(c) - 65)) for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"}


_KEEP, _UNKNOWN = None, "\ufffd"
_FONT_TABLES: list[tuple[re.Pattern[str], dict[int, str], str | None, bool]] = [
    # (base-font pattern, code -> text, text for unlisted codes (None: pypdf's own
    #  decoding), replace a ToUnicode map the font already has)
    (re.compile(r"\+?MT2MI[A-Z]*$"), _MATH_ITALIC, _KEEP, True),
    (re.compile(r"\+?MT2SYA[A-Z]*$"), _SYMBOLS_ALT, _UNKNOWN, True),
    (re.compile(r"\+?MT2SY[TSF]$"), _SYMBOLS, _UNKNOWN, True),
    (re.compile(r"\+?MT2EX[A-Z]*$"), _EXTENSION, _UNKNOWN, True),
    (re.compile(r"\+?MT2MC[A-Z]*$"), _letters(_SCRIPT, 0x1D49C), _KEEP, True),
    (re.compile(r"\+?MSBM\d+$"), _letters(_STRUCK, 0x1D538), _KEEP, False),
]


def _cmap(table: dict[int, str], unknown: str | None) -> bytes:
    entries = [(code, table.get(code, unknown)) for code in range(256)]
    lines = [
        f"<{code:02X}> <{text.encode('utf-16-be').hex().upper() or '0020'}>"
        for code, text in entries if text is not None
    ]
    body = "".join(
        f"{len(chunk)} beginbfchar\n" + "\n".join(chunk) + "\nendbfchar\n"
        for chunk in (lines[i:i + 100] for i in range(0, len(lines), 100))
    )
    return (
        "/CIDInit /ProcSet findresource begin 12 dict begin begincmap\n"
        "/CMapName /Repaired def /CMapType 2 def\n"
        "1 begincodespacerange <00> <FF> endcodespacerange\n"
        f"{body}endcmap CMapName currentdict /CMap defineresource pop end end\n"
    ).encode("ascii")


def repair_math_fonts(reader: PdfReader) -> int:
    """Give known TeX math fonts a correct ToUnicode map, in memory. Returns fonts fixed."""
    from pypdf.generic import DecodedStreamObject, NameObject

    fixed: set[int] = set()
    for page in reader.pages:
        resources = page.get("/Resources")
        fonts = resources.get_object().get("/Font") if resources else None
        if not fonts:
            continue
        for ref in fonts.get_object().values():
            font = ref.get_object()
            if id(font) in fixed:
                continue
            name = str(font.get("/BaseFont", "")).lstrip("/")
            for pattern, table, unknown, replace in _FONT_TABLES:
                if pattern.search(name) and (replace or "/ToUnicode" not in font):
                    stream = DecodedStreamObject()
                    stream.set_data(_cmap(table, unknown))
                    font[NameObject("/ToUnicode")] = stream
                    fixed.add(id(font))
                    break
    return len(fixed)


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
    reader = PdfReader(str(path))
    repair_math_fonts(reader)
    pages = [_page_text(page) for page in reader.pages]
    if not any(pages):
        raise ValueError("The PDF contains no extractable text.")
    return "\n\n".join(
        f"[PDF page {number}]\n{text or '[No extractable text]'}"
        for number, text in enumerate(pages, start=1)
    )
