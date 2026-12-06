from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

from pypdf import PdfReader

_HEADINGS = (
    "Question and motivation",
    "Method",
    "Main technical points",
    "Key results",
    "Limitations and caveats",
    "Overall assessment",
)
_MATH_OPEN = re.compile(r"(?<!\\)(\$\$|\\\[|\\\(|\$(?!\$))")
_MATH_COMMAND = re.compile(r"\\([A-Za-z]+|.)")
_ENVIRONMENT = re.compile(r"\\(?:begin|end)\s*\{([^}]+)\}")
_PLACEHOLDER = re.compile(r"__PAPER_REVIEW_MATH_X*(\d+)__")
_MARKDOWN_SPAN = re.compile(r"(\*\*[^*\n]+\*\*|(?<!\*)\*[^*\n]+\*(?!\*)|`[^`\n]+`)")
_BULLET = re.compile(r"^[-*+]\s+(.+)$")
_NUMBERED_ITEM = re.compile(r"^\d+[.)]\s+(.+)$")
_ALLOWED_ENVIRONMENTS = {
    "aligned",
    "alignedat",
    "array",
    "Bmatrix",
    "bmatrix",
    "cases",
    "gathered",
    "matrix",
    "pmatrix",
    "smallmatrix",
    "split",
    "Vmatrix",
    "vmatrix",
}
_ALLOWED_MATH_COMMANDS = {
    "Big",
    "Bigg",
    "Bigl",
    "Bigr",
    "bar",
    "begin",
    "big",
    "bigg",
    "bigl",
    "bigr",
    "Leftarrow",
    "Leftrightarrow",
    "Rightarrow",
    "S",
    "alpha",
    "approx",
    "asymp",
    "beta",
    "bigm",
    "bm",
    "bmod",
    "boldsymbol",
    "cdot",
    "chi",
    "circ",
    "cos",
    "delta",
    "displaystyle",
    "dot",
    "dots",
    "ell",
    "end",
    "epsilon",
    "equiv",
    "eta",
    "exp",
    "frac",
    "gamma",
    "ge",
    "geq",
    "gg",
    "hat",
    "in",
    "infty",
    "int",
    "iota",
    "kappa",
    "lambda",
    "left",
    "le",
    "leq",
    "lesssim",
    "ll",
    "llcorner",
    "ln",
    "log",
    "langle",
    "lceil",
    "lfloor",
    "ldots",
    "lim",
    "mapsto",
    "max",
    "mathbb",
    "mathbf",
    "mathcal",
    "mathit",
    "mathrm",
    "mathsf",
    "max",
    "mid",
    "min",
    "mu",
    "nabla",
    "ne",
    "neq",
    "nearrow",
    "nu",
    "omega",
    "operatorname",
    "overline",
    "partial",
    "perp",
    "phi",
    "pi",
    "pm",
    "prime",
    "prod",
    "psi",
    "qquad",
    "quad",
    "rangle",
    "rceil",
    "rfloor",
    "rho",
    "right",
    "sigma",
    "sim",
    "sin",
    "sqrt",
    "sum",
    "xrightarrow",
    "sup",
    "tau",
    "text",
    "theta",
    "tilde",
    "times",
    "to",
    "top",
    "tfrac",
    "underline",
    "upsilon",
    "varepsilon",
    "varphi",
    "varrho",
    "varsigma",
    "vartheta",
    "uparrow",
    "vec",
    "widehat",
    "widetilde",
    "xi",
    "zeta",
    "!",
    ",",
    ":",
    ";",
    "\\",
    "{",
    "}",
    "|",
}
_TEXT_ESCAPES = {
    "\\": r"\textbackslash{}",
    "&": r"\&",
    "%": r"\%",
    "$": r"\$",
    "#": r"\#",
    "_": r"\_",
    "{": r"\{",
    "}": r"\}",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
}
_UNICODE_MATH = {
    "∞": r"\infty",
    "∂": r"\partial",
    "∇": r"\nabla",
    "∈": r"\in",
    "∉": r"\notin",
    "∑": r"\sum",
    "∏": r"\prod",
    "∫": r"\int",
    "∪": r"\cup",
    "∩": r"\cap",
    "·": r"\cdot",
    "×": r"\times",
    "−": "-",
    "±": r"\pm",
    "≤": r"\leq",
    "≥": r"\geq",
    "≠": r"\neq",
    "≈": r"\approx",
    "∼": r"\sim",
    "→": r"\to",
    "←": r"\leftarrow",
    "↔": r"\leftrightarrow",
    "⇒": r"\Rightarrow",
    "⇔": r"\Leftrightarrow",
    "⟨": r"\langle",
    "⟩": r"\rangle",
    "⊥": r"\perp",
    "ℓ": r"\ell",
    "ℝ": r"\mathbb{R}",
    "ℕ": r"\mathbb{N}",
    "ℤ": r"\mathbb{Z}",
    "ℚ": r"\mathbb{Q}",
    "ℂ": r"\mathbb{C}",
    "²": "^{2}",
    "³": "^{3}",
    "⁴": "^{4}",
    "₀": "_{0}",
    "₁": "_{1}",
    "₂": "_{2}",
    "₃": "_{3}",
    "₄": "_{4}",
    "ᵀ": r"^{\mathsf{T}}",
    "′": r"^{\prime}",
}
_GREEK = (
    "αβγδεζηθικλμνξοπρστυφχψω",
    (
        "alpha",
        "beta",
        "gamma",
        "delta",
        "epsilon",
        "zeta",
        "eta",
        "theta",
        "iota",
        "kappa",
        "lambda",
        "mu",
        "nu",
        "xi",
        "omicron",
        "pi",
        "rho",
        "sigma",
        "tau",
        "upsilon",
        "phi",
        "chi",
        "psi",
        "omega",
    ),
)
_UNICODE_MATH.update(
    {
        character: rf"\{command}"
        for character, command in zip(*_GREEK, strict=True)
    }
)
_UNICODE_MATH["ο"] = "o"
_UNICODE_MATH.update(
    {
        "Γ": r"\Gamma",
        "Δ": r"\Delta",
        "Θ": r"\Theta",
        "Λ": r"\Lambda",
        "Ξ": r"\Xi",
        "Π": r"\Pi",
        "Σ": r"\Sigma",
        "Υ": r"\Upsilon",
        "Φ": r"\Phi",
        "Ψ": r"\Psi",
        "Ω": r"\Omega",
        "ϵ": r"\varepsilon",
        "ϑ": r"\vartheta",
        "ϕ": r"\varphi",
        "ϱ": r"\varrho",
        "ϖ": r"\varpi",
    }
)
_ALLOWED_MATH_COMMANDS.update(
    {
        "Gamma",
        "Delta",
        "Theta",
        "Lambda",
        "Xi",
        "Pi",
        "Sigma",
        "Upsilon",
        "Phi",
        "Psi",
        "Omega",
        "leftrightarrow",
        "leftarrow",
        "notin",
        "Leftrightarrow",
        "cup",
        "cap",
        "omicron",
        "varepsilon",
        "varpi",
        "ast",
        "gtrless",
        "inf",
        "mp",
        "otimes",
        "setminus",
        "subset",
        "subseteq",
        "subsetneq",
        "supset",
        "supseteq",
        "emptyset",
        "varnothing",
        "bigcup",
        "bigcap",
        "wedge",
        "vee",
        "not",
        "propto",
        "gtrsim",
        "liminf",
        "limsup",
        "det",
        "intercal",
        "dagger",
        "star",
        "oint",
        "iint",
        "hookrightarrow",
        "rightharpoonup",
        "vert",
        "Vert",
        "lvert",
        "rvert",
        "lVert",
        "rVert",
        "cdots",
        "dfrac",
        "prec",
        "preceq",
        "preccurlyeq",
        "succ",
        "succeq",
        "succcurlyeq",
        "#",
        "forall",
        "exists",
        "rightarrow",
        "longrightarrow",
        "Longrightarrow",
        "longmapsto",
        "downarrow",
        " ",
    }
)


@dataclass(frozen=True)
class _Math:
    source: str
    display: bool


def _find_unescaped(text: str, delimiter: str, start: int) -> int:
    position = text.find(delimiter, start)
    while position != -1:
        backslashes = 0
        cursor = position - 1
        while cursor >= 0 and text[cursor] == "\\":
            backslashes += 1
            cursor -= 1
        if backslashes % 2 == 0:
            return position
        position = text.find(delimiter, position + len(delimiter))
    return -1


def _is_escaped(text: str, position: int) -> bool:
    backslashes = 0
    cursor = position - 1
    while cursor >= 0 and text[cursor] == "\\":
        backslashes += 1
        cursor -= 1
    return backslashes % 2 == 1


def _validate_math(source: str) -> None:
    if "^^" in source:
        raise ValueError("TeX character-code escapes are not supported in equations.")
    for index, character in enumerate(source):
        if character in "%#$" and not _is_escaped(source, index):
            raise ValueError(f"Unescaped {character!r} is not allowed in an equation.")
    for match in _ENVIRONMENT.finditer(source):
        if match.group(1) not in _ALLOWED_ENVIRONMENTS:
            raise ValueError(f"Unsupported TeX math environment: {match.group(1)}.")
    for match in _MATH_COMMAND.finditer(source):
        command = match.group(1)
        if command not in _ALLOWED_MATH_COMMANDS:
            raise ValueError(f"Unsupported TeX math command: \\{command}.")


def _extract_math(text: str) -> tuple[str, dict[str, _Math], str]:
    prefix = "__PAPER_REVIEW_MATH_"
    while prefix in text:
        prefix += "X"
    formulas: dict[str, _Math] = {}
    output: list[str] = []
    position = 0
    while match := _MATH_OPEN.search(text, position):
        opening = match.group(1)
        if opening == "$$":
            closing, display = "$$", True
        elif opening == r"\[":
            closing, display = r"\]", True
        elif opening == r"\(":
            closing, display = r"\)", False
        else:
            closing, display = "$", False

        output.append(text[position : match.start()])
        close_position = _find_unescaped(text, closing, match.end())
        if close_position == -1:
            raise ValueError(f"Unclosed display or inline math delimiter: {opening}")
        source = text[match.end() : close_position].strip()
        if not source:
            raise ValueError("Empty LaTeX equations are not supported.")
        _validate_math(source)
        key = f"{prefix}{len(formulas)}__"
        formulas[key] = _Math(source, display)
        output.append(f"\n{key}\n" if display else key)
        position = close_position + len(closing)

    output.append(text[position:])
    return "".join(output), formulas, prefix


def _escape_text(text: str) -> str:
    output: list[str] = []
    for character in text:
        if character in _UNICODE_MATH:
            output.append(r"\ensuremath{" + _UNICODE_MATH[character] + "}")
        else:
            output.append(_TEXT_ESCAPES.get(character, character))
    return "".join(output)


def _inline_content(text: str, formulas: dict[str, _Math], prefix: str) -> str:
    pieces: list[str] = []
    position = 0
    for match in _PLACEHOLDER.finditer(text):
        if not match.group(0).startswith(prefix):
            continue
        pieces.append(_escape_text(text[position : match.start()]))
        formula = formulas[match.group(0)]
        if formula.display:
            raise ValueError("Display equations must be on their own line.")
        pieces.append(r"\(" + formula.source + r"\)")
        position = match.end()
    pieces.append(_escape_text(text[position:]))
    return "".join(pieces)


def _inline_tex(text: str, formulas: dict[str, _Math], prefix: str) -> str:
    output: list[str] = []
    position = 0
    for match in _MARKDOWN_SPAN.finditer(text):
        output.append(_inline_content(text[position : match.start()], formulas, prefix))
        span = match.group(0)
        if span.startswith("**"):
            output.append(
                r"\textbf{"
                + _inline_content(span[2:-2], formulas, prefix)
                + "}"
            )
        elif span.startswith("`"):
            output.append(
                r"\texttt{"
                + _inline_content(span[1:-1], formulas, prefix)
                + "}"
            )
        else:
            output.append(
                r"\emph{"
                + _inline_content(span[1:-1], formulas, prefix)
                + "}"
            )
        position = match.end()
    output.append(_inline_content(text[position:], formulas, prefix))
    return "".join(output)


def _heading(line: str) -> tuple[str, str] | None:
    title = re.sub(r"^#{1,6}\s*", "", line.strip())
    title = re.sub(r"\s*#+$", "", title)
    title = re.sub(r"^\d+[.)]\s*", "", title).strip()
    for heading in _HEADINGS:
        if title.lower() == heading.lower():
            return heading, ""
        if title.lower().startswith(heading.lower()):
            remainder = title[len(heading) :]
            if remainder.startswith(":") or remainder[:1].isspace():
                return heading, remainder.lstrip(": ").strip()
    return None


def _markdown_to_tex(text: str, formulas: dict[str, _Math], prefix: str) -> str:
    output: list[str] = []
    paragraph: list[str] = []
    active_list: str | None = None

    def flush_paragraph() -> None:
        if paragraph:
            output.append(_inline_tex(" ".join(paragraph), formulas, prefix))
            output.append("\n\n")
            paragraph.clear()

    def close_list() -> None:
        nonlocal active_list
        if active_list is not None:
            output.append(r"\end{" + active_list + "}" + "\n\n")
            active_list = None

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            flush_paragraph()
            close_list()
            continue

        display_match = _PLACEHOLDER.fullmatch(line)
        if display_match and line in formulas and formulas[line].display:
            flush_paragraph()
            close_list()
            output.append(r"\[" + r"\displaystyle " + formulas[line].source + r"\]" + "\n\n")
            continue

        heading = _heading(line)
        if heading is not None:
            flush_paragraph()
            close_list()
            title, remainder = heading
            output.append(r"\section*{" + _escape_text(title) + "}" + "\n")
            if remainder:
                paragraph.append(remainder)
            continue

        item = _BULLET.fullmatch(line)
        list_type = "itemize"
        if item is None:
            item = _NUMBERED_ITEM.fullmatch(line)
            list_type = "enumerate"
        if item is not None:
            flush_paragraph()
            if active_list != list_type:
                close_list()
                output.append(r"\begin{" + list_type + "}" + "\n")
                active_list = list_type
            output.append(r"\item " + _inline_tex(item.group(1), formulas, prefix) + "\n")
            continue

        close_list()
        paragraph.append(line)

    flush_paragraph()
    close_list()
    return "".join(output)


def _latex_document(text: str) -> str:
    marked_text, formulas, prefix = _extract_math(text)
    body = _markdown_to_tex(marked_text, formulas, prefix)
    return rf"""\documentclass[10pt,a4paper]{{article}}
\usepackage{{fontspec}}
\usepackage{{unicode-math}}
\usepackage{{amsmath}}
\usepackage{{geometry}}
\usepackage{{xcolor}}
\usepackage{{titlesec}}
\usepackage{{enumitem}}
\usepackage{{microtype}}
\setmainfont{{STIXTwoText}}[Extension=.otf, UprightFont=*-Regular, BoldFont=*-Bold,
  ItalicFont=*-Italic, BoldItalicFont=*-BoldItalic]
\setmathfont{{STIXTwoMath-Regular.otf}}
\providecommand{{\bm}}[1]{{\boldsymbol{{#1}}}}
\geometry{{margin=14mm,top=12mm,bottom=12mm}}
\definecolor{{reviewblue}}{{HTML}}{{183B5B}}
\titleformat{{\section}}{{\bfseries\color{{reviewblue}}\fontsize{{12}}{{14}}\selectfont}}{{}}{{0pt}}{{}}
\titlespacing*{{\section}}{{0pt}}{{5pt}}{{2pt}}
\setlength{{\parindent}}{{0pt}}
\setlength{{\parskip}}{{3pt}}
\setlength{{\abovedisplayskip}}{{5pt}}
\setlength{{\belowdisplayskip}}{{5pt}}
\setlist[itemize]{{leftmargin=1em,itemsep=1pt,topsep=2pt,parsep=0pt}}
\setlist[enumerate]{{leftmargin=1.4em,itemsep=1pt,topsep=2pt,parsep=0pt}}
\emergencystretch=1em
\begin{{document}}
{body}
\end{{document}}
"""


def render_review(text: str) -> bytes:
    xelatex = shutil.which("xelatex")
    if xelatex is None:
        raise RuntimeError(
            "XeLaTeX is required to render mathematical notation. "
            "Install TeX Live with the STIX Two fonts."
        )

    with tempfile.TemporaryDirectory(prefix="paper-review-") as directory:
        workdir = Path(directory)
        tex_path = workdir / "review.tex"
        pdf_path = workdir / "review.pdf"
        tex_path.write_text(_latex_document(text), encoding="utf-8")
        result = subprocess.run(
            [
                xelatex,
                "-no-shell-escape",
                "-halt-on-error",
                "-file-line-error",
                "-interaction=nonstopmode",
                "-output-directory",
                str(workdir),
                str(tex_path),
            ],
            cwd=workdir,
            capture_output=True,
            text=True,
            timeout=45,
            check=False,
        )
        if result.returncode != 0 or not pdf_path.is_file():
            diagnostic = "\n".join((result.stdout + result.stderr).splitlines()[-20:])
            raise RuntimeError(f"XeLaTeX could not render the review:\n{diagnostic}")
        return pdf_path.read_bytes()


# Standard (non-detailed) reviews aim for one page and may spill onto a second.
MAX_STANDARD_PAGES = 2


def page_count(pdf_bytes: bytes) -> int:
    return len(PdfReader(BytesIO(pdf_bytes)).pages)
