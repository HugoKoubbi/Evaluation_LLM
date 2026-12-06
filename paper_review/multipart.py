"""Review a long paper from its LaTeX source (or, failing that, its PDF) in several requests.

A single request on a 50-page paper yields a shallow review: the model must read,
audit and summarize everything at once. Here each model instead

1. audits one part of the paper at a time (a few sections), with the whole source
   in context so cross-references resolve, and writes a part audit;
2. writes the final review (the usual six headings) from its own part audits,
   re-checking each finding against the source.

The source is sent as LaTeX, not extracted PDF text, so formulas arrive intact. It is
annotated with the printed numbers of sections and results (from the counters and the
.aux file) and with PDF page numbers (from SyncTeX, when available), so that the
reviews cite locations a reader can find in the PDF.

When only the PDF exists, its text is used instead (math-font symbols repaired, page and
section markers inserted), optionally with the LaTeX of another version of the paper,
such as the arXiv preprint, to help the models read flattened formulas.
"""

from __future__ import annotations

import json
import re
import shutil
import ssl
import subprocess
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path

import httpx

from .providers import OpenAICompatibleProvider, Provider
from .render import page_count, render_review
from .runs import save_json

# ---------------------------------------------------------------------------
# Reading and annotating the LaTeX source
# ---------------------------------------------------------------------------

_INPUT = re.compile(r"\\(?:input|include)\s*\{([^}]+)\}")
_NEWTHEOREM = re.compile(r"\\newtheorem(\*?)\s*\{([^}]+)\}\s*(?:\[([^\]]+)\])?\s*\{([^}]+)\}\s*(?:\[([^\]]+)\])?")
_SECTION = re.compile(r"\\(section|subsection)(\*?)\s*\{")
_BEGIN = re.compile(r"\\begin\s*\{([^}]+)\}")
_LABEL = re.compile(r"\\label\s*\{([^}]+)\}")
_REF = re.compile(r"\\(eqref|ref)\s*\{([^}]+)\}")
_NEWLABEL = re.compile(r"\\newlabel\{([^}]+)\}\{\{([^}]*)\}\{([^}]*)\}")
_MARGIN_MACRO = re.compile(r"\\newcommand\s*\{?\\([A-Za-z]+)\}?\s*\[1\]\s*\{.*\\marginpar")


_NUMBERWITHIN = re.compile(r"\\numberwithin\s*\{([^}]+)\}\s*\{([^}]+)\}")
_COMMENT_BEGIN = re.compile(r"\\begin\s*\{comment\}")
_COMMENT_END = re.compile(r"\\end\s*\{comment\}")
_NUMBERED_DISPLAYS = {"equation", "multline"}
_NUMBERED_ROWS = {"align", "gather", "flalign", "alignat", "eqnarray"}
# One pass over the commands that move LaTeX's counters or attach labels, in order.
_EVENT = re.compile(
    r"\\(?:(section|subsection|subsubsection)(\*?)\s*\{|begin\s*\{([^}]+)\}|end\s*\{([^}]+)\}"
    r"|label\s*\{([^}]+)\}|(appendix)(?![A-Za-z])|(caption)(?![A-Za-z])"
    r"|(nonumber|notag)(?![A-Za-z])|(\\)|(item)(?![A-Za-z]))"
)


def _braced(line: str, start: int) -> str:
    """The text of a {...} group whose opening brace ends just before ``start``."""
    depth = 1
    for position in range(start, len(line)):
        if line[position] == "{" and line[position - 1] != "\\":
            depth += 1
        elif line[position] == "}" and line[position - 1] != "\\":
            depth -= 1
            if depth == 0:
                return line[start:position]
    return line[start:]


def _plain(title: str, labels: dict[str, str] | None = None) -> str:
    """A heading as printed: references resolved, font commands and ties removed."""
    labels = labels or {}
    title = _REF.sub(lambda m: labels.get(m.group(2).strip(), m.group(2)), title)
    title = re.sub(r"\\(?:textit|textbf|emph|textrm|mathrm)\s*\{([^{}]*)\}", r"\1", title)
    return re.sub(r"\s+", " ", title.replace("~", " ").replace("\\&", "&")).strip()


def _strip_comment(line: str) -> str:
    """Remove an unescaped % comment; keep the rest of the line."""
    for match in re.finditer(r"%", line):
        backslashes = len(line[: match.start()]) - len(line[: match.start()].rstrip("\\"))
        if backslashes % 2 == 0:
            return line[: match.start()].rstrip()
    return line


def _resolve_inputs(text: str, directory: Path, depth: int = 0) -> str:
    if depth > 5:
        raise ValueError("\\input nesting is too deep")

    def replace(match: re.Match[str]) -> str:
        name = match.group(1).strip()
        path = directory / name
        if not path.suffix:
            path = path.with_suffix(".tex")
        if not path.is_file():
            return match.group(0)
        return _resolve_inputs(path.read_text(encoding="utf-8"), path.parent, depth + 1)

    return _INPUT.sub(replace, text)


@dataclass
class Block:
    """A top-level division of the document body (a section, or part of one)."""

    title: str
    lines: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


@dataclass
class AnnotatedSource:
    preamble: str
    blocks: list[Block]
    margin_macros: tuple[str, ...]
    warnings: list[str]
    kind: str = "latex"  # "latex": annotated source; "pdf": text extracted from the PDF
    companion: str = ""  # pdf only: LaTeX of another version, to help read formulas

    @property
    def body(self) -> str:
        return "\n".join(block.text for block in self.blocks)

    def full_text(self) -> str:
        if self.kind == "pdf":
            text = "PAPER TEXT (extracted from the PDF; authoritative):\n" + self.body.strip() + "\n"
            if self.companion:
                text += (
                    "\n\nCOMPANION: LaTeX SOURCE OF AN EARLIER VERSION (for reading formulas only; "
                    "see the instructions):\n" + self.companion.strip() + "\n"
                )
            return text
        return (
            "PREAMBLE (macro and theorem definitions):\n" + self.preamble.strip()
            + "\n\nDOCUMENT BODY:\n" + self.body.strip() + "\n"
        )


class _PageLookup:
    """Map a source line to its PDF page with the synctex command-line tool."""

    def __init__(self, tex: Path, pdf: Path | None) -> None:
        self.tex = tex.resolve()
        self.pdf = pdf.resolve() if pdf else None
        self.enabled = bool(
            self.pdf and self.pdf.is_file() and shutil.which("synctex")
            and self.pdf.with_suffix(".synctex.gz").is_file()
        )

    def __call__(self, line: int) -> int | None:
        if not self.enabled:
            return None
        result = subprocess.run(
            ["synctex", "view", "-i", f"{line}:1:{self.tex}", "-o", str(self.pdf)],
            capture_output=True, text=True, timeout=30, check=False,
        )
        match = re.search(r"^Page:(\d+)", result.stdout, flags=re.MULTILINE)
        return int(match.group(1)) if match else None


def _read_aux(path: Path) -> dict[str, tuple[str, str]]:
    if not path.is_file():
        return {}
    return {m.group(1): (m.group(2), m.group(3)) for m in _NEWLABEL.finditer(path.read_text(encoding="utf-8", errors="replace"))}


def annotate_latex(tex: Path, pdf: Path | None = None) -> AnnotatedSource:
    """Split a LaTeX paper into blocks, with printed numbers and PDF pages inserted.

    Annotations are written as ``<<...>>`` on their own line, for example
    ``<<Lemma 6.10 | PDF page 32>>``, and references become ``\\ref{key}<<=6.10>>``.
    """
    text = tex.read_text(encoding="utf-8")
    lines = text.splitlines()
    begin = next((i for i, line in enumerate(lines) if "\\begin{document}" in line), None)
    if begin is None:
        raise ValueError(f"{tex} has no \\begin{{document}}")
    preamble = _resolve_inputs("\n".join(lines[:begin]), tex.parent)
    preamble = "\n".join(
        stripped for line in preamble.splitlines() if (stripped := _strip_comment(line)).strip()
    )

    # Numbered theorem-like environments: name -> (printed title, counter name).
    environments: dict[str, tuple[str, str]] = {}
    margin_macros = tuple(_MARGIN_MACRO.findall(preamble))

    aux = _read_aux(tex.with_suffix(".aux"))
    page_of = _PageLookup(tex, pdf or tex.with_suffix(".pdf"))
    warnings: list[str] = []

    # Counters, numbered as LaTeX would print them, so that references resolve even
    # without a .aux file. ``within`` maps a counter to the counter that resets it.
    within: dict[str, str] = {"equation": "", "figure": "", "table": ""}
    for star, name, shared, title, parent in _NEWTHEOREM.findall(preamble):
        if not star:
            environments[name] = (title, shared or name)
            if not shared:
                within[name] = parent
    for counter, parent in _NUMBERWITHIN.findall(preamble):
        within[counter] = parent
    counts: dict[str, int] = {}
    section, subsection, subsubsection, appendix = 0, 0, 0, False

    def sec() -> str:
        return chr(64 + section) if appendix else str(section)

    def step(counter: str) -> str:
        counts[counter] = counts.get(counter, 0) + 1
        parent = within.get(counter, "")
        prefix = {"section": f"{sec()}.", "subsection": f"{sec()}.{subsection}."}.get(parent, "")
        return f"{prefix}{counts[counter]}"

    def reset(parent: str) -> None:
        for counter, owner in within.items():
            if owner == parent or (parent == "section" and owner == "subsection"):
                counts.pop(counter, None)

    computed: dict[str, str] = {}
    current: str | None = None  # what a \label here would refer to
    rows = 0  # depth of numbered multi-row displays (align, gather, ...)
    floats: list[str] = []
    lists: list[str | None] = []
    skipping = False  # inside \begin{comment}, which is not printed
    blocks: list[Block] = [Block("Front matter")]
    end = next((i for i in range(len(lines) - 1, begin, -1) if "\\end{document}" in lines[i]), len(lines))

    for index in range(begin + 1, end):
        number = index + 1  # 1-based source line
        raw = lines[index]
        line = _strip_comment(raw)
        if skipping:
            skipping = not _COMMENT_END.search(line)
            continue
        if _COMMENT_BEGIN.search(line):
            skipping = not _COMMENT_END.search(line)
            continue
        if not line.strip():
            if raw.strip() == "" and blocks[-1].lines and blocks[-1].lines[-1] != "":
                blocks[-1].lines.append("")
            continue
        annotation = None
        for event in _EVENT.finditer(line):
            kind, star, env_begin, env_end, label = event.group(1, 2, 3, 4, 5)
            if kind == "section":
                title = _braced(line, event.end())
                if star:
                    annotation = f"Unnumbered section: {_plain(title)}"
                    blocks.append(Block(title))
                else:
                    section, subsection, subsubsection = section + 1, 0, 0
                    reset("section")
                    current = sec()
                    annotation = f"Section {current}"
                    blocks.append(Block(f"Section {current}: {title}"))
            elif kind == "subsection":
                if not star:
                    subsection, subsubsection = subsection + 1, 0
                    reset("subsection")
                    current = f"{sec()}.{subsection}"
                    annotation = f"Subsection {current}"
            elif kind == "subsubsection":
                if not star:
                    subsubsection += 1
                    current = f"{sec()}.{subsection}.{subsubsection}"
            elif event.group(6):  # \appendix
                appendix, section, subsection = True, 0, 0
            elif env_begin:
                env = env_begin.strip()
                if env in environments:
                    title, counter = environments[env]
                    current = step(counter)
                    annotation = f"{title} {current}"
                elif env in _NUMBERED_DISPLAYS or env in _NUMBERED_ROWS:
                    current = step("equation")
                    rows += env in _NUMBERED_ROWS
                elif env in ("figure", "table"):
                    floats.append(env)
                elif env in ("enumerate", "itemize", "description"):
                    lists.append(current)
                elif env in ("dem", "proof"):
                    annotation = annotation or "Proof"
            elif env_end:
                env = env_end.strip()
                if env in _NUMBERED_ROWS:
                    rows = max(rows - 1, 0)
                elif env in ("figure", "table") and floats:
                    floats.pop()
                elif env in ("enumerate", "itemize", "description") and lists:
                    current = lists.pop()
            elif label:
                if current is not None:
                    computed.setdefault(label.strip(), current)
            elif event.group(7):  # \caption
                if floats:
                    current = step(floats[-1])
            elif event.group(8):  # \nonumber, \notag
                counts["equation"] = counts.get("equation", 1) - 1
            elif event.group(9):  # \\ inside a numbered multi-row display
                if rows:
                    current = step("equation")
            elif event.group(10):  # \item: its label format is not tracked
                if lists:
                    current = None
        if annotation:
            page = page_of(number)
            if page:
                annotation += f" | PDF page {page}"
            blocks[-1].lines.append(f"<<{annotation}>>")
        blocks[-1].lines.append(line)

    for key, printed in computed.items():
        if key in aux and aux[key][0] != printed:
            warnings.append(f"computed number {printed} but .aux says {aux[key][0]} for {key}")
    labels = {key: value[0] for key, value in aux.items()} if aux else computed

    def resolve(match: re.Match[str]) -> str:
        printed = labels.get(match.group(2).strip())
        return match.group(0) + (f"<<={printed}>>" if printed else "")

    for block in blocks:
        block.lines = [_REF.sub(resolve, line) for line in block.lines]
        block.title = _plain(block.title, labels)
    blocks = [b for b in blocks if b.text.strip()]
    return AnnotatedSource(preamble, blocks, margin_macros, warnings)


_PAGE = re.compile(r"PDF page (\d+)>>")
_SUBSECTION_MARK = re.compile(r"^<<Subsection ([^\s|>]+)")


def block_pages(block: Block) -> list[int]:
    return [int(p) for p in _PAGE.findall(block.text)]


_PAGE_START = re.compile(r"^<<PDF page \d+>>$")


def _split_block(block: Block, max_chars: int) -> list[Block]:
    """Split an oversized section at its subsections, greedily, into pieces of <= max_chars.

    A section without subsections (in PDF text) is split at page breaks instead.
    """
    pieces: list[list[str]] = [[]]
    for line in block.lines:
        if _SUBSECTION_MARK.match(line) and pieces[-1]:
            pieces.append([])
        pieces[-1].append(line)
    if len(pieces) == 1 and any(_PAGE_START.match(line) for line in block.lines):
        pieces = [[]]
        for line in block.lines:
            if _PAGE_START.match(line) and pieces[-1]:
                pieces.append([])
            pieces[-1].append(line)
        groups = _group(pieces, max_chars)
        if len(groups) == 1:
            return [block]
        return [
            Block(f"{block.title} (part {k + 1} of {len(groups)})", [line for piece in group for line in piece])
            for k, group in enumerate(groups)
        ]
    if len(pieces) == 1:
        return [block]
    groups = _group(pieces, max_chars)
    if len(groups) == 1:
        return [block]
    out = []
    for group in groups:
        subs = [m.group(1) for piece in group if (m := _SUBSECTION_MARK.match(piece[0]))]
        label = (f"subsections {subs[0]}–{subs[-1]}" if len(subs) > 1 else f"subsection {subs[0]}") if subs else "opening"
        if group is groups[0] and not _SUBSECTION_MARK.match(group[0][0]):
            label = "opening" + (f" and {label}" if subs else "")
        out.append(Block(f"{block.title} ({label})", [line for piece in group for line in piece]))
    return out


def _group(pieces: list[list[str]], max_chars: int) -> list[list[list[str]]]:
    """Greedily group consecutive pieces of lines into groups of at most ``max_chars``."""
    groups: list[list[list[str]]] = []
    size = 0
    for piece in pieces:
        length = len("\n".join(piece))
        if groups and size + length <= max_chars:
            groups[-1].append(piece)
            size += length
        else:
            groups.append([piece])
            size = length
    return groups


def split_parts(blocks: list[Block], max_chars: int = 30_000) -> list[list[Block]]:
    """Group consecutive blocks into parts of at most ``max_chars``.

    A section larger than ``max_chars`` is split at its subsections. The bibliography
    stays in the context sent to the models but is not audited as a part.
    """
    blocks = [b for b in blocks if b.title != "References"] or blocks
    units = [piece for block in blocks for piece in
             (_split_block(block, max_chars) if len(block.text) > max_chars else [block])]
    parts: list[list[Block]] = []
    size = 0
    for unit in units:
        length = len(unit.text)
        if parts and size + length <= max_chars:
            parts[-1].append(unit)
            size += length
        else:
            parts.append([unit])
            size = length
    return parts


def part_title(part: list[Block]) -> str:
    titles = [b.title for b in part if b.title != "Front matter"] or ["Front matter"]
    pages = [p for b in part for p in block_pages(b)]
    span = f" (PDF pages {min(pages)}–{max(pages)})" if pages else ""
    return "; ".join(titles) + span


# ---------------------------------------------------------------------------
# Reading a paper from its PDF
# ---------------------------------------------------------------------------

_PDF_SECTION = re.compile(r"^\s*(\d{1,2})\.\s+([A-Z~\u0394-\u03c9].{2,80})$")
_PDF_SUBSECTION = re.compile(r"^\s*(\d{1,2})\.(\d{1,2})\.?\s+(\S.{2,80})$")
_PDF_REFERENCES = re.compile(r"^\s*(References|REFERENCES|Bibliography|BIBLIOGRAPHY)\s*$")


def _heading_like(title: str) -> bool:
    """Numbered list items inside proofs ("2. Without loss of generality, ...") are not headings."""
    return not re.search(r"[,.;:=]\s*$|[=<>≤≥]", title) and len(title.split()) <= 14


def annotate_pdf(pdf: Path, companion: Path | None = None) -> AnnotatedSource:
    """Split a paper's PDF text into sections, with page and (sub)section markers.

    Headings are found as consecutively numbered lines ("3. Title", then "3.1 Title"),
    so numbered steps inside proofs are not mistaken for sections. Math-font symbols are
    repaired (see :func:`paper_review.paper.repair_math_fonts`).
    """
    from pypdf import PdfReader

    from .paper import _page_text, repair_math_fonts

    reader = PdfReader(str(pdf))
    repair_math_fonts(reader)
    blocks: list[Block] = [Block("Front matter")]
    section, subsection = 0, 0
    for number, page in enumerate(reader.pages, start=1):
        blocks[-1].lines.append(f"<<PDF page {number}>>")
        for line in (_page_text(page) or "[No extractable text]").splitlines():
            heading = _PDF_SECTION.match(line)
            sub = _PDF_SUBSECTION.match(line)
            if heading and int(heading.group(1)) == section + 1 and _heading_like(heading.group(2)):
                section, subsection = section + 1, 0
                blocks.append(Block(f"Section {section}: {heading.group(2).strip()}"))
                blocks[-1].lines.append(f"<<Section {section} | PDF page {number}>>")
            elif sub and int(sub.group(1)) == section and int(sub.group(2)) > subsection and _heading_like(sub.group(3)):
                subsection = int(sub.group(2))
                blocks[-1].lines.append(f"<<Subsection {section}.{subsection} | PDF page {number}>>")
            elif _PDF_REFERENCES.match(line) and section:
                blocks.append(Block("References"))
            blocks[-1].lines.append(line)
    warnings = [] if section else ["no numbered section headings found; the paper is one block"]
    companion_text = ""
    if companion:
        companion_text = "\n".join(
            stripped for line in companion.read_text(encoding="utf-8", errors="replace").splitlines()
            if (stripped := _strip_comment(line)).strip()
        )
    blocks = [b for b in blocks if b.text.strip()]
    return AnnotatedSource("", blocks, (), warnings, kind="pdf", companion=companion_text)


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------

SOURCE_NOTE = """The paper is supplied as its LaTeX source, so formulas are exact. Macros
are defined in the preamble. Lines of the form <<...>> were inserted by the review
system: they give the printed number of each section and numbered result and the PDF
page where it appears, and \\ref{key}<<=N>> gives the printed number N of a cross-
reference. Cite results by these printed numbers and pages (e.g. "Lemma 6.10, p. 32"),
never by label names or source line numbers. Text after % was removed."""


PDF_SOURCE_NOTE = """The paper is supplied as text extracted from its PDF. Symbols were recovered
from the fonts and are reliable, but the layout of formulas is flattened: fractions,
subscripts and superscripts, integral limits, matrices and multi-line displays may be
split across lines or run together (for instance "|Sd |" is $|S^d|$ and "Rd −1" is
$R^{d-1}$ or $\\mathbb R^{d-1}$ depending on context). Lines of the form <<...>> were
inserted by the review system: <<PDF page N>> marks the start of each page, and
<<Section N | PDF page P>> and <<Subsection N.M | PDF page P>> mark the printed
headings. Cite results by their printed names and numbers and the page (e.g.
"Proposition 3, p. 12"). Before calling a formula wrong or a typo, consider whether the
extraction garbled it; when you cannot tell, report it with the status Text extraction
uncertainty instead of Confirmed error or Likely typo."""

COMPANION_NOTE = """

After the paper text, the LaTeX source of an EARLIER VERSION of the paper is supplied
to help you read formulas that the extraction flattened. The PDF text is the paper under
review and is authoritative. The versions differ (sections were reorganized, and text was
added and changed), so use the source only for passages that clearly correspond, never
cite its section numbers, labels or line numbers, and never report an issue that appears
only in the earlier version. If a formula differs between the versions, the PDF text
wins; mention the difference only when it matters for correctness."""


def _source_note(source: AnnotatedSource) -> str:
    if source.kind == "pdf":
        return PDF_SOURCE_NOTE + (COMPANION_NOTE if source.companion else "")
    return SOURCE_NOTE


def _margin_note(macros: tuple[str, ...]) -> str:
    if not macros:
        return ""
    names = ", ".join(f"\\{m}{{...}}" for m in macros)
    return (
        f"\n\nThe source contains margin notes ({names}): the authors' own remarks and open "
        "questions, possibly in French. Treat them as part of the paper. For each issue they "
        "raise in your part, say whether it is a real gap and how serious it is, and keep "
        "author-acknowledged gaps distinct from problems you find yourself."
    )


PART_SYSTEM = """You are a meticulous referee auditing one part of a long mathematical paper
for research mathematicians. You will later write the full review from your audits of all
parts, so this audit must be precise, complete for its part, and checkable.

{source_note}{margin_note}

The paper may be a working draft: proofs may be sketched, marked incomplete, or deferred
to documents that are not supplied. Never assume such a proof is correct; record its
status. Do not penalize style, language or typesetting unless it changes the mathematics.

Write Markdown with LaTeX math ($...$ inline, \\[...\\] for displays), using exactly these
headings:

## Content
What this part defines and proves, and its role in the paper's main argument. List every
numbered result in the part with its location and one status: proved in full, proved
with gaps, sketched, stated without proof, deferred to an external document, or marked
incomplete by the author.

## Proof audit
For each principal result of the part, trace the proof step by step. Check that it uses
only hypotheses actually stated (quantifiers, regularity, integrability, nondegeneracy,
the scaling regime) and that each cited result says what is claimed. Recompute the
consequential calculations yourself: constants, signs, inequality directions, boundary
terms in integrations by parts, generator computations, limits and their interchange.
Show the calculation when it is the evidence for a finding or confirms a key constant.

## Findings
One block per finding, most consequential first, in this form:

**<Status> — <short title> (<result, equation or section>, p. <page>)**
**Evidence.** The claim as printed and the calculation, counterexample, or missing step,
in enough detail that the author can reproduce the check.
**Impact.** What it affects downstream, and the fix or check that would resolve it.

Status is one of: Confirmed error (a demonstrated contradiction, counterexample or invalid
inference), Possible proof gap, Likely typo. Add "(flagged by the author)" to the title
when a margin note already raises the issue. Report every supported finding; if a check
holds, say so briefly under Proof audit instead.

## Interfaces with other parts
What this part takes from other parts and what later parts use from it. Check that the
statements match where they meet (same objects, hypotheses, topologies, modes of
convergence), and report any mismatch as a finding above.

Audit only your part in depth; read the rest of the source for context and
cross-references. Aim for 1,200–2,500 words; be as long as the evidence requires and no
longer. Return only the audit."""


SYNTHESIS_SYSTEM = """You are a mathematical research-paper reviewer writing a detailed referee
report for research mathematicians, the authors among them. You audited the paper part by
part; your part audits and the full source are supplied. Now write the final review.

{source_note}{margin_note}

Use the part audits as working notes, not as ground truth. Before including a finding,
re-check it against the source; drop it if the source does not support it, merge
duplicates, and resolve contradictions between audits. If an audit is missing, audit that
part yourself from the source.

Return plain text with exactly these headings, each alone on its own line without numbering
or Markdown markers, in this order:
Question and motivation
Method
Main technical points
Key results
Limitations and caveats
Overall assessment

Write short paragraphs of complete sentences and open each section with its main point.
Use the paper's notation and say what each symbol denotes at first use. Typeset formulas
with $...$ inline and \\[...\\] for displays, using standard LaTeX commands only (no custom
macros from the paper's preamble: write \\mathcal{{L}}, \\mathbb{{R}}, \\mathcal{{C}}^2 in full,
and \\mathbf{{1}} for an indicator).
Write as a referee, not as a log of your process.

Under Main technical points, state the model, the scaling, the limiting object and the
central mechanism, and trace the main theorem to the results it depends on: which steps
(tightness, identification of limit points, uniqueness, ...) are complete, which have
gaps, and which are missing.

Under Key results, state the principal results precisely as printed (hypotheses,
conclusions, modes of convergence), with locations, and distinguish what is proved from
what is claimed, conjectured or deferred.

Start Limitations and caveats with the findings, most consequential first, each as a
separate block:

**<Status> — <short title> (<result or section>, p. <page>)**

**Evidence.** The claim as printed and the specific calculation, counterexample or missing
step, in enough detail to reproduce the check.

**Impact.** The conclusion affected and the correction or check that would resolve it.

Status is one of: Confirmed error, Possible proof gap, Likely typo. Reserve Confirmed error
for a demonstrated contradiction, counterexample or invalid inference. Mark findings the
authors already flag in margin notes "(flagged by the author)". Include every finding that
matters for correctness; group minor typos in one block at the end. Then discuss general
limitations of the approach.

Under Overall assessment, give your verdict on the state of the work and the main result,
and a prioritized list of what must be done to complete the proof, with the specific
estimate, hypothesis or argument needed for each item.

Aim for 2,500–4,000 words; completeness and precision matter more than brevity. Return
only the review."""

CHECKS_NOTE = """
You also checked individual results of the paper one at a time, each with the whole paper
as context; these focused checks are supplied after the part audits. They went deeper than
the part audits on their results. Treat them like the audits: re-check each finding
against the source before using it, and where a check and an audit disagree, decide from
the source and say which reading is right. Every Confirmed error or Possible proof gap
that survives this re-check must appear under Limitations and caveats, and the verdict of
each check should inform how you describe the corresponding result under Key results."""


def part_prompt(source: AnnotatedSource, parts: list[list[Block]], index: int) -> str:
    listing = "\n".join(
        f"  Part {i + 1}: {part_title(p)}" + ("   <-- YOUR PART" if i == index else "")
        for i, p in enumerate(parts)
    )
    return (
        f"The paper is divided into {len(parts)} parts for auditing:\n{listing}\n\n"
        f"Audit Part {index + 1}: {part_title(parts[index])}.\n\n"
        "FULL SOURCE OF THE PAPER:\n" + source.full_text()
        + f"\n\nReminder: audit Part {index + 1} ({part_title(parts[index])}) in depth."
    )


def synthesis_prompt(
    source: AnnotatedSource,
    parts: list[list[Block]],
    audits: list[str | None],
    *,
    short: bool = False,
    checks: list[tuple[str, str]] | None = None,
) -> str:
    sections = []
    for i, (part, audit) in enumerate(zip(parts, audits)):
        body = audit.strip() if audit else "(audit unavailable: review this part yourself from the source)"
        sections.append(f"===== AUDIT OF PART {i + 1}: {part_title(part)} =====\n{body}")
    checked = "".join(
        f"\n\n===== FOCUSED CHECK OF {target.upper()} =====\n{text.strip()}" for target, text in checks or []
    )
    return (
        "YOUR PART AUDITS:\n\n" + "\n\n".join(sections)
        + (f"\n\nYOUR FOCUSED CHECKS OF INDIVIDUAL RESULTS:{checked}" if checked else "")
        + (
            "\n\nSOURCE OF PART 1 ONLY (the full source did not fit):\n" + source.preamble
            + "\n\n" + "\n".join(b.text for b in parts[0])
            if short else "\n\nFULL SOURCE OF THE PAPER:\n" + source.full_text()
        )
        + "\n\nWrite the final review now, with the six headings."
    )


def system_prompts(source: AnnotatedSource) -> tuple[str, str]:
    note = _margin_note(source.margin_macros)
    source_note = _source_note(source)
    return (
        PART_SYSTEM.format(source_note=source_note, margin_note=note),
        SYNTHESIS_SYSTEM.format(source_note=source_note, margin_note=note),
    )


# ---------------------------------------------------------------------------
# Running
# ---------------------------------------------------------------------------

_RETRY_STATUS = {429, 500, 502, 503, 504, 520, 522, 524, 529}


def _generate(provider: Provider, system: str, prompt: str, log: Callable[[str], None], attempts: int = 3) -> str:
    for attempt in range(1, attempts + 1):
        try:
            return provider.generate(system, prompt)
        except Exception as error:  # noqa: BLE001 - classify below
            transient = isinstance(error, (httpx.TransportError, ssl.SSLError, ConnectionError, TimeoutError)) or (
                isinstance(error, httpx.HTTPStatusError) and error.response.status_code in _RETRY_STATUS
            )
            if attempt == attempts or not transient:
                raise
            delay = 60 * attempt
            log(f"{type(error).__name__} ({str(error)[:120]}); retrying in {delay}s")
            time.sleep(delay)
    raise AssertionError("unreachable")


def _settings_of(provider: Provider) -> dict[str, object]:
    if isinstance(provider, OpenAICompatibleProvider):
        return {
            "reasoning_effort": provider.reasoning_effort,
            "max_tokens": provider.max_tokens,
            "timeout_seconds": provider.timeout_seconds,
            "stream": provider.stream,
        }
    return {}


def new_run_label() -> str:
    return f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-multipart-{uuid.uuid4().hex[:6]}"


def review_in_parts(
    provider: Provider,
    source: AnnotatedSource,
    parts: list[list[Block]],
    run_dir: Path,
    *,
    paper: Path,
    pdf: Path | None,
    log: Callable[[str], None] = print,
    checks: list[tuple[str, str]] | None = None,
    checks_meta: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    """Audit each part, then write the review. Existing part audits in ``run_dir`` are reused.

    ``checks`` are (target, report) pairs from this model's focused checks, given to the
    synthesis alongside the part audits.
    """
    model = getattr(provider, "model", provider.name)
    part_system, synthesis_system = system_prompts(source)
    if checks:
        synthesis_system += "\n" + CHECKS_NOTE
    (run_dir / "parts").mkdir(parents=True, exist_ok=True)
    source_text = source.full_text()
    source_name = "source_annotated.tex.txt" if source.kind == "latex" else "source_pdf_text.txt"
    (run_dir / source_name).write_text(source_text, encoding="utf-8")
    if pdf and pdf.is_file() and not (run_dir / "paper.pdf").exists():
        shutil.copyfile(pdf, run_dir / "paper.pdf")

    audits: list[str | None] = []
    part_meta = []
    for i, part in enumerate(parts):
        path = run_dir / "parts" / f"part-{i + 1:02d}.md"
        meta_path = path.with_suffix(".json")
        entry: dict[str, object] = {"part": i + 1, "title": part_title(part), "chars": sum(len(b.text) for b in part)}
        if path.is_file() and path.read_text(encoding="utf-8").strip():
            audits.append(path.read_text(encoding="utf-8"))
            if meta_path.is_file():
                entry.update(json.loads(meta_path.read_text(encoding="utf-8")))
            entry["reused"] = True
            part_meta.append(entry)
            continue
        log(f"part {i + 1}/{len(parts)} start: {part_title(part)}")
        started = time.monotonic()
        try:
            audit = _generate(provider, part_system, part_prompt(source, parts, i), log)
        except Exception as error:  # noqa: BLE001 - recorded, the synthesis continues
            entry["error"] = f"{type(error).__name__}: {str(error)[:300]}"
            log(f"part {i + 1} FAILED: {entry['error']}")
            audits.append(None)
            part_meta.append(entry)
            continue
        entry.update(
            seconds=round(time.monotonic() - started, 1),
            finish_reason=getattr(provider, "last_finish_reason", None),
            words=len(audit.split()),
        )
        path.write_text(audit.rstrip() + "\n", encoding="utf-8")
        save_json(meta_path, entry)
        audits.append(audit)
        part_meta.append(entry)
        log(f"part {i + 1} saved ({entry['words']} words, {entry['seconds']}s)")

    log("synthesis start")
    started = time.monotonic()
    synthesis_input = "full source"
    try:
        review = _generate(provider, synthesis_system, synthesis_prompt(source, parts, audits, checks=checks), log)
    except httpx.HTTPStatusError as error:
        if error.response.status_code not in (400, 413):
            raise
        # Most likely the context window: retry with the audits and the first part only.
        log(f"synthesis rejected ({error.response.status_code}); retrying with a shorter prompt")
        synthesis_input = "audits and part 1 only"
        review = _generate(
            provider, synthesis_system, synthesis_prompt(source, parts, audits, short=True, checks=checks), log)
    seconds = round(time.monotonic() - started, 1)
    finish_reason = getattr(provider, "last_finish_reason", None)
    (run_dir / "review.txt").write_text(review.rstrip() + "\n", encoding="utf-8")

    pages, render_error = None, None
    try:
        rendered = render_review(review)
    except (RuntimeError, ValueError, subprocess.TimeoutExpired) as error:
        render_error = f"{type(error).__name__}: {str(error)[:500]}"
        rendered = _render_permissive(review, model)
    if rendered:
        try:
            pages = page_count(rendered)
        except Exception as error:  # noqa: BLE001 - an unreadable PDF must not lose the review
            render_error = (render_error or "") + f"; unreadable PDF: {type(error).__name__}"
            rendered = None
    if rendered:
        (run_dir / "review.pdf").write_bytes(rendered)
    audits_pdf = _render_audits(run_dir, model, parts, audits)

    metadata: dict[str, object] = {
        "run_id": run_dir.name,
        "paper": paper.name,
        "paper_source": source.kind + (" + earlier-version latex" if source.companion else ""),
        "provider": provider.name,
        "model": model,
        "source": "api",
        "review_mode": "detailed-multipart" + ("+checks" if checks else ""),
        "parts": part_meta,
        "focused_checks": checks_meta or [],
        "synthesis": {"seconds": seconds, "finish_reason": finish_reason, "input": synthesis_input},
        "pages": pages,
        "word_count": len(review.split()),
        "valid": pages is not None and all(a for a in audits) and finish_reason != "length",
        "render_error": render_error,
        "audits_pdf": audits_pdf,
        "generation_settings": _settings_of(provider),
        "part_system_prompt": part_system,
        "synthesis_system_prompt": synthesis_system,
        "part_system_prompt_sha256": sha256(part_system.encode()).hexdigest(),
        "synthesis_system_prompt_sha256": sha256(synthesis_system.encode()).hexdigest(),
        "source_sha256": sha256(source_text.encode()).hexdigest(),
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    save_json(run_dir / "metadata.json", metadata)
    log(f"review saved ({metadata['word_count']} words, {pages} pages)" + (f"; render error: {render_error}" if render_error else ""))
    return metadata


def _render_permissive(review: str, model: str) -> bytes | None:
    """Fallback when the strict review renderer rejects a command: split at the six headings."""
    try:
        from lemma_render import render_markdown_pdf
    except ImportError:
        return None
    headings = ("Question and motivation", "Method", "Main technical points", "Key results",
                "Limitations and caveats", "Overall assessment")
    sections: list[tuple[str, list[str]]] = [("", [])]
    for line in review.splitlines():
        bare = re.sub(r"^[#\s\d.)*]+|[*:\s]+$", "", line)
        if bare in headings:
            sections.append((bare, []))
        else:
            sections[-1][1].append(line)
    blocks = [(h, "\n".join(body)) for h, body in sections if h or "\n".join(body).strip()]
    try:
        pdf, _ = render_markdown_pdf(title="Review", subtitle=model, sections=blocks)
    except (RuntimeError, ValueError, OSError):
        return None
    return pdf


def _render_audits(run_dir: Path, model: str, parts: list[list[Block]], audits: list[str | None]) -> str | None:
    """Typeset the part audits into one PDF (best effort; permissive about math commands)."""
    try:
        from lemma_render import render_markdown_pdf
    except ImportError:
        return None
    sections = [
        (f"Part {i + 1}: {part_title(part)}", audit or "*Audit unavailable.*")
        for i, (part, audit) in enumerate(zip(parts, audits))
    ]
    try:
        pdf, _warnings = render_markdown_pdf(title="Part audits", subtitle=model, sections=sections)
    except (RuntimeError, ValueError, OSError):
        return None
    (run_dir / "audits.pdf").write_bytes(pdf)
    return "audits.pdf"


def default_runs_dir(paper: Path, fallback: Path) -> Path:
    """``Papers/<author>/...`` reviews go to ``Papers_reviews_file/<author>/runs``."""
    parts = paper.resolve().parts
    if "Papers" in parts:
        author = parts[parts.index("Papers") + 1]
        root = Path(*parts[: parts.index("Papers")])
        return root / "Papers_reviews_file" / author / "runs"
    return fallback


def _load_source(paper: Path, pdf: Path | None, companion: Path | None) -> tuple[AnnotatedSource, Path | None]:
    if paper.suffix.lower() == ".pdf":
        source, pdf = annotate_pdf(paper, companion), paper
    else:
        source = annotate_latex(paper, pdf)
    for warning in source.warnings:
        print(f"warning: {warning}")
    return source, pdf


Outcome = tuple[str, Path, "dict[str, object] | None", "str | None"]


def _each_model(
    providers: list[Provider],
    runs_dir: Path,
    run_label: str,
    jobs: int,
    work: Callable[[Provider, Path, Callable[[str], None]], dict[str, object]],
) -> list[Outcome]:
    """Run ``work`` for every model in parallel, each in its own run directory."""

    def one(provider: Provider) -> Outcome:
        model = getattr(provider, "model", provider.name)
        run_dir = runs_dir / provider.name / model.replace("/", "__").replace(":", "_") / run_label
        run_dir.mkdir(parents=True, exist_ok=True)

        def log(message: str) -> None:
            print(f"{datetime.now().strftime('%H:%M:%S')}  {model:36s} {message}", flush=True)

        try:
            meta = work(provider, run_dir, log)
        except Exception as error:  # noqa: BLE001 - one model's failure must not stop the others
            message = f"{type(error).__name__}: {str(error)[:300]}"
            log(f"FAILED: {message}")
            return model, run_dir, None, message
        return model, run_dir, meta, None

    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        return list(pool.map(one, providers))


def run_models(
    providers: list[Provider],
    paper: Path,
    *,
    pdf: Path | None,
    runs_dir: Path,
    run_label: str,
    max_chars: int,
    jobs: int,
    companion: Path | None = None,
    checks_pattern: str | None = None,
) -> list[Outcome]:
    """``checks_pattern`` (a run-label glob such as ``20261204-check-*``) gives each model's
    synthesis that model's own focused checks."""
    source, pdf = _load_source(paper, pdf, companion)
    parts = split_parts(source.blocks, max_chars)
    print(f"{len(parts)} parts:")
    for i, part in enumerate(parts):
        print(f"  {i + 1}. {part_title(part)}  ({sum(len(b.text) for b in part):,} chars)")
    print(f"run label: {run_label}", flush=True)
    return _each_model(
        providers, runs_dir, run_label, jobs,
        lambda provider, run_dir, log: review_in_parts(
            provider, source, parts, run_dir, paper=paper, pdf=pdf, log=log,
            **_model_checks(run_dir.parent, checks_pattern, log)),
    )


def _result_order(target: str) -> tuple:
    return tuple(int(n) if n.isdigit() else n for n in re.findall(r"\d+|[A-Za-z]+", target.split(" ", 1)[-1]))


def _model_checks(model_dir: Path, pattern: str | None, log: Callable[[str], None]) -> dict[str, object]:
    """This model's saved focused checks matching ``pattern``, in the paper's order."""
    if not pattern:
        return {}
    found = []
    for run in sorted(model_dir.glob(pattern)):
        report, meta_path = run / "check.md", run / "metadata.json"
        if not report.is_file() or not report.read_text(encoding="utf-8").strip():
            continue
        meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.is_file() else {}
        target = str(meta.get("target") or run.name)
        text = report.read_text(encoding="utf-8")
        if meta.get("valid") is False:
            text = "(This check was cut off before it finished; use what it contains.)\n\n" + text
        found.append((target, text, {"target": target, "run": run.name, "valid": meta.get("valid")}))
    found.sort(key=lambda item: (item[0].split(" ", 1)[0] != "Theorem", _result_order(item[0])))
    log(f"{len(found)} focused checks found for the synthesis")
    return {"checks": [(t, x) for t, x, _ in found], "checks_meta": [m for _, _, m in found]}


# ---------------------------------------------------------------------------
# Focused check of a single result
# ---------------------------------------------------------------------------

CHECK_SYSTEM = """You are a meticulous referee asked to check ONE result of a mathematical paper
for research mathematicians. The whole paper is supplied for context, but check only the
named result: its statement and its proof, together with whatever earlier definitions,
standing assumptions and cited results the proof relies on.

{source_note}

Check the result as a strict referee would. Pin down exactly what the statement claims:
the objects, the function spaces and in what sense membership is meant (pointwise,
almost everywhere, distributional), the quantifiers, and the standing hypotheses.
Then trace the proof step by step. Recompute every consequential calculation (derivatives,
homogeneity degrees, integrability exponents, boundary terms, limits), check each
inequality and its range of validity, and check that each cited fact holds under the
hypotheses actually available. Look for the boundary cases of every estimate. If you
believe a claim is false, try to give an explicit counterexample or a proof that it
fails; if it is true but the proof is incomplete, give the missing argument or say
precisely what is missing.

Write Markdown with LaTeX math ($...$ inline, \\[...\\] for displays), with exactly these
headings:

## Statement
The result as printed, with its location, then a precise reading of each claim with
every symbol defined.

## Proof audit
The proof step by step: what each step claims, your check (with the calculation), and
whether it is valid, has a gap, or is wrong.

## Findings
One block per finding, most consequential first:

**<Status> — <short title> (<location>)**
**Evidence.** The claim as printed and the calculation, counterexample or missing step.
**Impact.** What it affects (including later results that use it) and the fix.

Status is one of: Confirmed error (a demonstrated contradiction, counterexample or
invalid inference), Possible proof gap, Likely typo, Text extraction uncertainty. Write
"None." if the check finds nothing.

## Verdict
One of: (a) correct, and the proof is complete; (b) correct, but the proof has gaps,
with how to close them; (c) false or overstated as printed, with the corrected
statement and whether its proof then goes through; (d) cannot be decided from the text,
with what is needed. Then say how the result is used later in the paper and whether
those uses survive your verdict.

Write as a referee, not as a log of your process. Aim for 1,000–2,500 words. Return only
the report."""


def check_prompt(source: AnnotatedSource, target: str) -> str:
    return (
        f"Check {target} of the paper below, and only that result.\n\n"
        "FULL TEXT OF THE PAPER:\n" + source.full_text()
        + f"\n\nReminder: check {target} (statement and proof) in depth."
    )


def check_result(
    provider: Provider,
    source: AnnotatedSource,
    target: str,
    run_dir: Path,
    *,
    paper: Path,
    pdf: Path | None,
    log: Callable[[str], None] = print,
) -> dict[str, object]:
    """Ask one model to check one named result; save check.md, check.pdf and metadata.json.

    A complete check already saved in ``run_dir`` (valid metadata, non-empty report) is
    kept, so an interrupted run can be restarted with the same run label.
    """
    model = getattr(provider, "model", provider.name)
    saved, report_path = run_dir / "metadata.json", run_dir / "check.md"
    if saved.is_file() and report_path.is_file() and report_path.read_text(encoding="utf-8").strip():
        previous = json.loads(saved.read_text(encoding="utf-8"))
        if previous.get("valid") and previous.get("target") == target:
            log(f"check of {target} already complete; kept")
            return previous
    system = CHECK_SYSTEM.format(source_note=_source_note(source))
    prompt = check_prompt(source, target)
    if pdf and pdf.is_file() and not (run_dir / "paper.pdf").exists():
        shutil.copyfile(pdf, run_dir / "paper.pdf")
    log(f"check of {target} start")
    started = time.monotonic()
    report = _generate(provider, system, prompt, log)
    seconds = round(time.monotonic() - started, 1)
    finish_reason = getattr(provider, "last_finish_reason", None)
    (run_dir / "check.md").write_text(report.rstrip() + "\n", encoding="utf-8")
    render_error = None
    try:
        from lemma_render import render_markdown_pdf

        rendered, _ = render_markdown_pdf(
            title=f"Check of {target}", subtitle=f"{paper.name} · {model}", sections=[("", report)]
        )
        (run_dir / "check.pdf").write_bytes(rendered)
    except (ImportError, RuntimeError, ValueError, OSError) as error:
        render_error = f"{type(error).__name__}: {str(error)[:300]}"
    metadata: dict[str, object] = {
        "run_id": run_dir.name,
        "paper": paper.name,
        "paper_source": source.kind + (" + earlier-version latex" if source.companion else ""),
        "target": target,
        "provider": provider.name,
        "model": model,
        "source": "api",
        "review_mode": "focused-check",
        "seconds": seconds,
        "finish_reason": finish_reason,
        "word_count": len(report.split()),
        "valid": bool(report.strip()) and finish_reason != "length",
        "pdf": "check.pdf" if render_error is None else None,
        "render_error": render_error,
        "generation_settings": _settings_of(provider),
        "system_prompt": system,
        "system_prompt_sha256": sha256(system.encode()).hexdigest(),
        "prompt_sha256": sha256(prompt.encode()).hexdigest(),
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    save_json(run_dir / "metadata.json", metadata)
    log(f"check saved ({metadata['word_count']} words, {seconds}s)" + (f"; render error: {render_error}" if render_error else ""))
    return metadata


def run_check(
    providers: list[Provider],
    paper: Path,
    target: str,
    *,
    pdf: Path | None,
    runs_dir: Path,
    run_label: str,
    jobs: int,
    companion: Path | None = None,
) -> list[Outcome]:
    source, pdf = _load_source(paper, pdf, companion)
    print(f"checking {target}; run label: {run_label}", flush=True)
    return _each_model(
        providers, runs_dir, run_label, jobs,
        lambda provider, run_dir, log: check_result(
            provider, source, target, run_dir, paper=paper, pdf=pdf, log=log),
    )
