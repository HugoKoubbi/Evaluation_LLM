import json
import shutil
from pathlib import Path

import pytest

from paper_review.multipart import (
    annotate_pdf,
    part_title,
    annotate_latex,
    part_prompt,
    review_in_parts,
    split_parts,
    synthesis_prompt,
)

TEX = r"""\documentclass{amsart}
\newtheorem{thm}{Theorem}[section]
\newtheorem{lem}[thm]{Lemma}
\newtheorem*{rem}{Remark}
\newcommand{\note}[1]{\mbox{}\marginpar{#1}}
\begin{document}
\section{First}
Text. % a comment that must disappear
\begin{lem}\label{key}A lemma.\end{lem}
\begin{rem}Unnumbered.\end{rem}
\begin{thm}A theorem using Lemma \ref{key}.\note{is this right?}\end{thm}
\section{Second}
\subsection{Alpha}
\begin{lem}Another.\end{lem}
\subsection{Beta}
More text, costing 50\% less.
\section*{Appendix}
Extra.
\end{document}
"""

REVIEW = """Question and motivation
Q.

Method
M.

Main technical points
P with $x^2$.

Key results
K.

Limitations and caveats
L.

Overall assessment
O.
"""


def _paper(tmp_path: Path) -> Path:
    tex = tmp_path / "paper.tex"
    tex.write_text(TEX, encoding="utf-8")
    (tmp_path / "paper.aux").write_text(r"\newlabel{key}{{1.1}{1}{}{thm.1.1}{}}", encoding="utf-8")
    return tex


def test_annotation_numbers_results_and_strips_comments(tmp_path):
    source = annotate_latex(_paper(tmp_path))
    body = source.body
    assert "<<Section 1>>" in body and "<<Lemma 1.1>>" in body and "<<Theorem 1.2>>" in body
    assert "<<Lemma 2.1>>" in body and "<<Subsection 2.2>>" in body
    assert "Remark" not in body.split("<<")[0]  # unnumbered environments get no number
    assert "\\ref{key}<<=1.1>>" in body
    assert "a comment" not in body and "50\\% less" in body
    assert source.margin_macros == ("note",)
    assert [b.title for b in source.blocks] == ["Section 1: First", "Section 2: Second", "Appendix"]
    assert not source.warnings


def test_split_parts_groups_and_splits_large_sections(tmp_path):
    blocks = annotate_latex(_paper(tmp_path)).blocks
    assert len(split_parts(blocks, 10_000)) == 1
    parts = split_parts(blocks, 120)
    titles = [b.title for part in parts for b in part]
    assert any("subsection 2.1" in t for t in titles) and any("2.2" in t for t in titles)


def test_prompts_mark_the_part_and_include_audits(tmp_path):
    source = annotate_latex(_paper(tmp_path))
    parts = split_parts(source.blocks, 120)
    prompt = part_prompt(source, parts, 1)
    assert "Audit Part 2" in prompt and "<-- YOUR PART" in prompt and "\\begin{lem}" in prompt
    synthesis = synthesis_prompt(source, parts, ["audit one", None] + ["x"] * (len(parts) - 2))
    assert "audit one" in synthesis and "audit unavailable" in synthesis


class FakeProvider:
    name = "openai"
    model = "fake/model"
    last_finish_reason = "stop"

    def __init__(self):
        self.calls = []

    def generate(self, system: str, prompt: str) -> str:
        self.calls.append(system)
        return REVIEW if "final review" in system else "## Content\nAudit with $a_n$."


@pytest.mark.skipif(shutil.which("xelatex") is None, reason="needs XeLaTeX")
def test_review_in_parts_writes_audits_review_and_resumes(tmp_path):
    tex = _paper(tmp_path)
    source = annotate_latex(tex)
    parts = split_parts(source.blocks, 120)
    run_dir = tmp_path / "run"
    provider = FakeProvider()
    meta = review_in_parts(provider, source, parts, run_dir, paper=tex, pdf=None, log=lambda m: None)
    assert len(provider.calls) == len(parts) + 1
    assert (run_dir / "review.pdf").is_file() and (run_dir / "parts" / "part-01.md").is_file()
    assert meta["valid"] and meta["source"] == "api" and meta["review_mode"] == "detailed-multipart"
    saved = json.loads((run_dir / "metadata.json").read_text())
    assert saved["model"] == "fake/model" and len(saved["parts"]) == len(parts)

    again = FakeProvider()
    review_in_parts(again, source, parts, run_dir, paper=tex, pdf=None, log=lambda m: None)
    assert len(again.calls) == 1  # part audits reused, only the synthesis reruns


CHAMBOLLE = Path("Papers/Chambolle/BonnetierBretinChambolle_2012-14-01-01.pdf")


@pytest.mark.skipif(not CHAMBOLLE.is_file(), reason="needs the Chambolle PDF (MathTime Pro 2 fonts)")
def test_pdf_mode_repairs_mathtime_symbols_and_finds_sections():
    from paper_review.paper import extract_paper_text

    text = extract_paper_text(CHAMBOLLE)
    assert "/NUL" not in text and "�" not in text
    page12 = text.split("[PDF page 12]")[1].split("[PDF page 13]")[0]
    for symbol in ("≤", "−λ", "|ξ|", "ℝd", "∫", "B(0,1)", "‖u‖", "[0,1["):
        assert symbol in page12, symbol

    source = annotate_pdf(CHAMBOLLE)
    assert source.kind == "pdf" and not source.warnings
    titles = [b.title for b in source.blocks]
    assert titles[1].startswith("Section 1: Introduction") and titles[-1] == "References"
    assert [t.split(":")[0] for t in titles[1:-1]] == [f"Section {n}" for n in range(1, 6)]
    # Numbered proof steps ("2. Without loss of generality, ...") are not headings.
    assert "<<Subsection 4.2 | PDF page 22>>" in source.body
    parts = split_parts(source.blocks, 9_000)
    assert len(parts) == 7 and all("References" not in part_title(p) for p in parts)
    assert "part 1 of 2" in part_title(parts[2]) and "PDF pages 7–12" in part_title(parts[2])
    system, _ = __import__("paper_review.multipart", fromlist=["system_prompts"]).system_prompts(source)
    assert "Text extraction uncertainty" in " ".join(system.split()) and "EARLIER VERSION" not in system


def test_check_result_saves_report_and_metadata(tmp_path):
    from paper_review.multipart import CHECK_SYSTEM, check_prompt, check_result

    tex = _paper(tmp_path)
    source = annotate_latex(tex)
    prompt = check_prompt(source, "Lemma 1.1")
    assert prompt.startswith("Check Lemma 1.1") and "\\begin{lem}" in prompt
    assert "## Verdict" in CHECK_SYSTEM

    class Checker(FakeProvider):
        def generate(self, system, prompt):
            self.calls.append(system)
            return "## Statement\nS.\n\n## Proof audit\nA.\n\n## Findings\nNone.\n\n## Verdict\n(a)."

    run_dir = tmp_path / "check"
    run_dir.mkdir()
    meta = check_result(Checker(), source, "Lemma 1.1", run_dir, paper=tex, pdf=None, log=lambda m: None)
    assert (run_dir / "check.md").read_text().startswith("## Statement")
    assert meta["review_mode"] == "focused-check" and meta["target"] == "Lemma 1.1" and meta["valid"]
    assert json.loads((run_dir / "metadata.json").read_text())["source"] == "api"

    again = Checker()
    check_result(again, source, "Lemma 1.1", run_dir, paper=tex, pdf=None, log=lambda m: None)
    assert again.calls == []  # a complete saved check is kept on rerun
    meta_path = run_dir / "metadata.json"
    meta_path.write_text(json.dumps({**json.loads(meta_path.read_text()), "valid": False}))
    check_result(again, source, "Lemma 1.1", run_dir, paper=tex, pdf=None, log=lambda m: None)
    assert len(again.calls) == 1  # a truncated check is redone


def test_numbers_and_references_are_computed_without_an_aux_file(tmp_path):
    tex = tmp_path / "paper.tex"
    tex.write_text(
        "\\documentclass{amsart}\n\\numberwithin{equation}{section}\n"
        "\\newtheorem{theorem}{Theorem}[section]\n\\newtheorem{lemma}[theorem]{Lemma}\n"
        "\\newtheorem{assumption}{Assumption}\n\\begin{document}\n"
        "\\section{Setting}\n\\begin{assumption}\\label{ass:a}A\\end{assumption}\n"
        "\\begin{equation}\\label{eq:a}x\\end{equation}\n"
        "\\section{Proof of Theorem~\\ref{thm:main}}\n\\begin{theorem}\\label{thm:main}T\\end{theorem}\n"
        "\\begin{comment}\n\\begin{equation}\\label{eq:hidden}y\\end{equation}\n\\end{comment}\n"
        "\\begin{equation}\\label{eq:b}z\\end{equation}\n"
        "\\begin{assumption}\\label{ass:b}B\\end{assumption}\n"
        "\\begin{lemma}\\label{lem:c}By \\ref{ass:b}, \\eqref{eq:b} and Lemma~\\ref{lem:d}.\\end{lemma}\n"
        "\\appendix\n\\section{Extra}\\label{sec:extra}\n\\begin{lemma}\\label{lem:d}L\\end{lemma}\n"
        "\\end{document}\n",
        encoding="utf-8",
    )
    source = annotate_latex(tex)
    text = source.full_text()
    assert "eq:hidden" not in text  # \begin{comment} is not printed
    assert "\\ref{ass:b}<<=2>>" in text  # Assumption has its own counter
    assert "\\eqref{eq:b}<<=2.1>>" in text  # equations restart per section
    assert "\\ref{lem:d}<<=A.1>>" in text  # appendix sections are lettered
    assert "<<Lemma 2.2>>" in text and "<<Section A>>" in text
    assert [b.title for b in source.blocks][-2:] == ["Section 2: Proof of Theorem 2.1", "Section A: Extra"]


def test_synthesis_receives_this_models_own_focused_checks(tmp_path):
    from paper_review.multipart import _model_checks

    model_dir = tmp_path / "openai" / "fake__model"
    for label, target, valid in [("x-check-lemma-8-10", "Lemma 8.10", True),
                                 ("x-check-lemma-5-2", "Lemma 5.2", False),
                                 ("x-multipart", None, None)]:
        run = model_dir / label
        run.mkdir(parents=True)
        if target:
            (run / "check.md").write_text(f"## Verdict\n(a) {target} holds.\n")
            (run / "metadata.json").write_text(json.dumps({"target": target, "valid": valid}))
    found = _model_checks(model_dir, "x-check-*", log=lambda m: None)
    assert [m["target"] for m in found["checks_meta"]] == ["Lemma 5.2", "Lemma 8.10"]  # numeric order
    assert found["checks"][0][1].startswith("(This check was cut off")
    assert _model_checks(model_dir, None, log=lambda m: None) == {}

    source = annotate_latex(_paper(tmp_path))
    parts = split_parts(source.blocks, 120)
    prompt = synthesis_prompt(source, parts, ["a"] * len(parts), checks=found["checks"])
    assert "YOUR FOCUSED CHECKS OF INDIVIDUAL RESULTS" in prompt
    assert prompt.index("FOCUSED CHECK OF LEMMA 5.2") < prompt.index("FULL SOURCE OF THE PAPER")
    assert "FOCUSED CHECK" not in synthesis_prompt(source, parts, ["a"] * len(parts))
