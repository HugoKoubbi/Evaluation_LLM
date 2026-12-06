"""Render a model's proof (Markdown + LaTeX math) to a readable PDF.

Reuses the paper-review renderer's Markdown conversion, but accepts any math command
except TeX primitives that read or write files or redefine syntax. Undefined macros
do not abort the render: XeLaTeX is rerun in forgiving mode and the errors are
reported, so a PDF is produced whenever the text can be typeset at all.
"""

from __future__ import annotations

import os
import re
from io import BytesIO
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from paper_review import render as review_render

_FORBIDDEN = re.compile(
    r"\\(input|include|openin|openout|read|readline|write|immediate|catcode|uccode|lccode|"
    r"def|edef|gdef|xdef|let|futurelet|csname|expandafter|usepackage|RequirePackage|"
    r"documentclass|special|directlua|latelua|newread|newwrite|scantokens|everyeof|"
    r"jobname|endinput|end\s*\{document\}|begin\s*\{document\}|makeatletter|"
    r"newcommand|renewcommand|providecommand|DeclareMathOperator)(?![A-Za-z])"
)
_MD_HEADING = re.compile(r"^\s{0,3}#{1,6}\s*(.+?)\s*#*\s*$", re.MULTILINE)
_HRULE = re.compile(r"^\s*(?:-{3,}|\*{3,}|_{3,})\s*$", re.MULTILINE)

# Common shorthand models use without defining it.
_MACROS = r"""
\providecommand{\R}{\mathbb{R}}\providecommand{\N}{\mathbb{N}}
\providecommand{\Z}{\mathbb{Z}}\providecommand{\Q}{\mathbb{Q}}
\providecommand{\C}{\mathbb{C}}\providecommand{\E}{\mathbb{E}}
\providecommand{\Prob}{\mathbb{P}}\providecommand{\eps}{\varepsilon}
\providecommand{\Var}{\operatorname{Var}}\providecommand{\Cov}{\operatorname{Cov}}
\providecommand{\tr}{\operatorname{tr}}\providecommand{\diag}{\operatorname{diag}}
\providecommand{\Diag}{\operatorname{Diag}}\providecommand{\grad}{\operatorname{grad}}
\providecommand{\Hess}{\operatorname{Hess}}\providecommand{\sgn}{\operatorname{sgn}}
\providecommand{\supp}{\operatorname{supp}}\providecommand{\rank}{\operatorname{rank}}
\providecommand{\Span}{\operatorname{span}}\providecommand{\dd}{\mathrm{d}}
\providecommand{\abs}[1]{\left\lvert #1\right\rvert}
\providecommand{\norm}[1]{\left\lVert #1\right\rVert}
\providecommand{\blacksquare}{\mdlgblksquare}\providecommand{\square}{\mdlgwhtsquare}
\providecommand{\Box}{\mdlgwhtsquare}\providecommand{\qedsymbol}{\mdlgwhtsquare}
\providecommand{\qed}{\hfill\ensuremath{\mdlgwhtsquare}}
"""


def _check_math(source: str) -> None:
    if "^^" in source:
        raise ValueError("TeX character-code escapes are not allowed in equations")
    for index, character in enumerate(source):
        if character in "%#$" and not review_render._is_escaped(source, index):
            raise ValueError(f"unescaped {character!r} in an equation")
    match = _FORBIDDEN.search(source)
    if match:
        raise ValueError(f"forbidden TeX command in an equation: {match.group(0)}")


def _extract_math(text: str) -> tuple[str, dict[str, Any], str]:
    """Same as the review renderer's extraction, with the permissive math check."""
    prefix = "__PAPER_REVIEW_MATH_"
    while prefix in text:
        prefix += "X"
    formulas: dict[str, Any] = {}
    output: list[str] = []
    position = 0
    closers = {"$$": ("$$", True), r"\[": (r"\]", True), r"\(": (r"\)", False), "$": ("$", False)}
    while match := review_render._MATH_OPEN.search(text, position):
        closing, display = closers[match.group(1)]
        output.append(text[position:match.start()])
        close_position = review_render._find_unescaped(text, closing, match.end())
        if close_position == -1:
            raise ValueError(f"unclosed math delimiter {match.group(1)}")
        source = text[match.end():close_position].strip()
        position = close_position + len(closing)
        if not source:
            continue
        _check_math(source)
        key = f"{prefix}{len(formulas)}__"
        formulas[key] = review_render._Math(source, display)
        output.append(f"\n{key}\n" if display else key)
    output.append(text[position:])
    return "".join(output), formulas, prefix


def _prepare_markdown(text: str) -> str:
    """Turn Markdown headings into bold lines and drop horizontal rules."""
    text = _HRULE.sub("", text)
    return _MD_HEADING.sub(lambda m: "\n**" + m.group(1).strip("*") + "**\n", text)


def _body(markdown: str) -> str:
    marked, formulas, prefix = _extract_math(_prepare_markdown(markdown))
    return review_render._markdown_to_tex(marked, formulas, prefix)


def latex_document(*, title: str, subtitle: str, statement_md: str, proof_md: str) -> str:
    esc = review_render._escape_text
    return rf"""\documentclass[10.5pt,a4paper]{{article}}
\usepackage{{fontspec}}
\usepackage{{amsmath}}
\usepackage{{mathtools}}
\usepackage{{unicode-math}}
\usepackage{{geometry}}
\usepackage{{xcolor}}
\usepackage{{enumitem}}
\usepackage{{microtype}}
\setmainfont{{STIXTwoText}}[Extension=.otf, UprightFont=*-Regular, BoldFont=*-Bold,
  ItalicFont=*-Italic, BoldItalicFont=*-BoldItalic]
\setmathfont{{STIXTwoMath-Regular.otf}}
\geometry{{margin=22mm}}
\definecolor{{proofblue}}{{HTML}}{{183B5B}}
\setlength{{\parindent}}{{0pt}}
\setlength{{\parskip}}{{5pt}}
\emergencystretch=2em
{_MACROS}
\begin{{document}}
{{\Large\bfseries\color{{proofblue}} {esc(title)}\par}}
\vspace{{2pt}}{{\small\color{{gray}} {esc(subtitle)}\par}}
\vspace{{8pt}}
\colorbox{{gray!8}}{{\parbox{{\dimexpr\linewidth-2\fboxsep}}{{\setlength{{\parskip}}{{4pt}}
{{\bfseries\color{{proofblue}} Statement}}\par
{_body(statement_md)}}}}}
\vspace{{10pt}}
{{\bfseries\color{{proofblue}} Proof}}\par
{_body(proof_md)}
\end{{document}}
"""


def markdown_document(*, title: str, subtitle: str, sections: list[tuple[str, str]]) -> str:
    """A plain document: a title, then one titled section per (heading, Markdown) pair."""
    esc = review_render._escape_text
    body = "\n".join(
        rf"\section*{{{esc(heading)}}}" + "\n" + _body(markdown) for heading, markdown in sections
    )
    return rf"""\documentclass[10.5pt,a4paper]{{article}}
\usepackage{{fontspec}}
\usepackage{{amsmath}}
\usepackage{{mathtools}}
\usepackage{{unicode-math}}
\usepackage{{geometry}}
\usepackage{{xcolor}}
\usepackage{{enumitem}}
\usepackage{{titlesec}}
\usepackage{{microtype}}
\setmainfont{{STIXTwoText}}[Extension=.otf, UprightFont=*-Regular, BoldFont=*-Bold,
  ItalicFont=*-Italic, BoldItalicFont=*-BoldItalic]
\setmathfont{{STIXTwoMath-Regular.otf}}
\geometry{{margin=20mm}}
\definecolor{{proofblue}}{{HTML}}{{183B5B}}
\titleformat{{\section}}{{\bfseries\color{{proofblue}}\large}}{{}}{{0pt}}{{}}
\setlength{{\parindent}}{{0pt}}
\setlength{{\parskip}}{{5pt}}
\emergencystretch=2em
{_MACROS}
\begin{{document}}
{{\Large\bfseries\color{{proofblue}} {esc(title)}\par}}
\vspace{{2pt}}{{\small\color{{gray}} {esc(subtitle)}\par}}
{body}
\end{{document}}
"""


def _xelatex(workdir: Path, tex: Path, *, halt: bool) -> subprocess.CompletedProcess[str]:
    xelatex = shutil.which("xelatex")
    if xelatex is None:
        raise RuntimeError("XeLaTeX is required to render proofs (install TeX Live)")
    command = [xelatex, "-no-shell-escape", "-interaction=nonstopmode", "-file-line-error"]
    if halt:
        command.append("-halt-on-error")
    # Paranoid file access: TeX may only read and write inside the working directory.
    env = {**os.environ, "openin_any": "p", "openout_any": "p"}
    return subprocess.run(
        [*command, "-output-directory", str(workdir), str(tex)],
        cwd=workdir, capture_output=True, text=True, timeout=120, check=False, env=env,
    )


def render_proof_pdf(*, title: str, subtitle: str, statement_md: str, proof_md: str) -> tuple[bytes, list[str]]:
    """Return the PDF and a list of LaTeX errors that were tolerated (empty if clean)."""
    return _compile(latex_document(title=title, subtitle=subtitle, statement_md=statement_md, proof_md=proof_md))


def render_markdown_pdf(*, title: str, subtitle: str, sections: list[tuple[str, str]]) -> tuple[bytes, list[str]]:
    """Typeset titled Markdown sections; returns the PDF and any tolerated LaTeX errors."""
    return _compile(markdown_document(title=title, subtitle=subtitle, sections=sections))


def _compile(source: str) -> tuple[bytes, list[str]]:
    with tempfile.TemporaryDirectory(prefix="lemma-proof-") as directory:
        workdir = Path(directory)
        tex, pdf = workdir / "proof.tex", workdir / "proof.pdf"
        tex.write_text(source, encoding="utf-8")
        result = _xelatex(workdir, tex, halt=True)
        if result.returncode == 0 and pdf.is_file():
            return pdf.read_bytes(), []
        pdf.unlink(missing_ok=True)
        result = _xelatex(workdir, tex, halt=False)
        log = result.stdout + result.stderr
        errors = sorted(set(re.findall(r"^(?:.*?:\d+: |! )(.+)$", log, flags=re.MULTILINE)))[:10]
        if not pdf.is_file():
            raise RuntimeError("XeLaTeX could not render the proof: " + "; ".join(errors or [log[-400:]]))
        data = pdf.read_bytes()
        try:  # XeLaTeX stops after 100 errors and can leave a truncated file behind
            from pypdf import PdfReader

            PdfReader(BytesIO(data)).pages[0]
        except Exception as error:  # noqa: BLE001 - any parse failure means an unusable PDF
            raise RuntimeError(
                f"XeLaTeX left an incomplete PDF ({type(error).__name__}): " + "; ".join(errors[:3])
            ) from error
        return data, errors or ["LaTeX reported errors"]
