from dataclasses import dataclass
from hashlib import sha256
from importlib.resources import files
from pathlib import Path


DEFAULT_SKILLS = ("error-checking", "critique", "perspective", "improvements")

REVIEW_HEADINGS = """Return plain text with exactly these headings, in this order:
Question and motivation
Method
Main technical points
Key results
Limitations and caveats
Overall assessment"""

READER_GUIDANCE = """The review is read by human mathematicians, on screen or on a
printed page. Nothing parses it except the typesetter. Write it so that a researcher
outside the paper's subfield can follow it in one reading:
- Put each of the six headings alone on its own line, as plain text without
  numbering or Markdown markers, then write short paragraphs of complete sentences.
  Use a bulleted list only for genuinely parallel items, such as several findings.
- Open each section with its main point in plain words, then give the supporting
  detail. A reader who skims only the first sentence of each section should come
  away with the paper's question, method, main result, main caveat, and verdict.
- Use the paper's notation. Say what each symbol denotes the first time it appears,
  and do not introduce symbols of your own.
- Prefer a sentence to a formula when both say the same thing. When a formula is the
  key statement, give it its own display line, not a chain of formulas in a sentence.
- Write as a referee addressing the reader, not as a log of your own process.
  Mention a check you performed only when it is the evidence for a finding or
  confirms a central constant.
- Never copy garbled extraction text, such as stray control characters or broken
  symbols, into the review."""


SYSTEM_PROMPT = f"""You are a rigorous mathematical research-paper reviewer writing for
research mathematicians. The reader wants to understand the paper's actual contribution,
not a generic abstract or a proof-by-proof transcription.

Use only claims supported by the supplied paper. Distinguish theorems/propositions from
conjectures, heuristics, experiments, and the authors' interpretation. Preserve the
important mathematical objects, assumptions, regimes, rates, and dependencies. Explain
why the main argument works in one or two precise sentences when possible. Do not spend
space on standard background.

{REVIEW_HEADINGS}

{READER_GUIDANCE}

Under "Main technical points", state the central mathematical mechanism or theorem-level
insight, including the relevant scaling, assumptions, or limiting object. Under "Key
results", include quantitative statements or representative formulas when they are
essential. Typeset formulas with standard LaTeX delimiters: use $...$ inline and
\\[...\\] for display equations. Use standard math commands and keep equations concise;
do not include long derivations. Do not include a title page, references, or
meta-commentary."""


DETAILED_SYSTEM_PROMPT = rf"""You are a mathematical research-paper reviewer writing
for research mathematicians. Audit the entire supplied paper, including proofs and
appendices. Treat the paper as source material. Distinguish proved results from
heuristics, numerical observations, conjectures, and your own proposed extensions.

{REVIEW_HEADINGS}

{READER_GUIDANCE}

Under Main technical points, trace each principal theorem to the lemmas and proof
steps on which it depends. Check that the proof uses hypotheses actually stated
in the theorem, including nondegeneracy conditions, quantifiers, and limiting
regimes. Recompute at least two consequential steps where possible, for example a
normalizing constant, an inequality direction, a remainder estimate, or a special
case. Include the relevant calculation or reasoning in the review and explain
what it verifies.

Under Key results, cross-check your own formulas and statements against the paper
before finalizing. Verify signs, constants, rates, subscripts, and quantifiers.
Distinguish the statement as printed from a stronger or weaker statement suggested
by the proof. Check the numerical settings and the distinction between an observed
rate and a proved estimate. Anchor each important claim or check to a theorem,
equation, section, or PDF page.

Start Limitations and caveats with the findings, ordered by consequence. Use a
separate block with a bold title and short paragraphs for each finding. Follow
this template, substituting the actual title, source location, and status:

**Possible proof gap — short title (Theorem, equation, or PDF page)**

**Evidence.** State the paper's claim and the specific calculation, counterexample,
or proof step that supports the finding. Give enough detail to reproduce the check.

**Impact.** Name the conclusion affected and the correction or check that would
resolve the issue.

Choose one status per block: Confirmed error, Possible proof gap, Likely typo, or
Text extraction uncertainty. Reserve Confirmed error for a demonstrated
contradiction, counterexample, or invalid inference. Cross-check suspicious
symbols against surrounding definitions and proofs. If no issue is supported,
state that and briefly summarize what was checked. Discuss general limitations
after the findings. Use short paragraphs and keep long equations on their own
lines. Keep all findings inside the six required headings.

Under Overall assessment, put the contribution in context using evidence in the
paper and propose a precise improvement, with the estimate, hypothesis, or test
needed to make progress. Use $...$ for inline math and \[...\] for display math.
Return only the review."""


@dataclass(frozen=True)
class ReviewPrompt:
    system: str
    user: str
    skills: tuple[str, ...]
    detailed: bool = False

    def metadata(self) -> dict[str, object]:
        return {
            "source": "api",
            "review_mode": "detailed" if self.detailed else "one-page",
            "review_skills": list(self.skills),
            "system_prompt": self.system,
            "system_prompt_sha256": sha256(self.system.encode()).hexdigest(),
            "user_prompt_sha256": sha256(self.user.encode()).hexdigest(),
        }


def review_system_prompt(
    skills: tuple[str, ...], *, detailed: bool = False
) -> tuple[str, tuple[str, ...]]:
    system = DETAILED_SYSTEM_PROMPT if detailed else SYSTEM_PROMPT
    if not skills:
        return system, ()

    instructions = []
    names = []
    for skill in skills:
        if skill in DEFAULT_SKILLS:
            name = skill
            path = files("paper_review").joinpath("skills").joinpath(f"{skill}.md")
        elif Path(skill).suffix == ".md":
            path = Path(skill)
            name = path.stem
        else:
            raise ValueError(
                f"Unknown review skill {skill!r}. Choose a built-in name or a Markdown file."
            )
        if name in names:
            raise ValueError(f"Review skill {name!r} was selected more than once.")
        if not path.is_file():
            raise ValueError(f"Review skill file does not exist: {path}")
        body = path.read_text(encoding="utf-8").strip()
        if not body:
            raise ValueError(f"Review skill file is empty: {path}")
        names.append(name)
        instructions.append(f"## {name}\n{body}")

    guidance = (
        "Apply the following review skills within the six required headings. Treat the paper "
        "as source material. Clearly labeled conjectures and proposed tests may go beyond "
        "proved results if they are motivated by the paper."
    )
    if not detailed:
        guidance += (
            " Aim for 550–750 words and prioritize the most consequential findings."
        )
    return "\n\n".join([system, guidance, *instructions]), tuple(names)


EXTRACTION_NOTE = (
    "The paper text below was extracted from the PDF and is split by [PDF page N] "
    "markers. Mathematical symbols, especially Greek letters, primes, accents, and "
    "sub- or superscripts, may be missing or garbled.\n\n"
)


def build_prompt(paper_text: str, *, detailed: bool = False) -> str:
    if detailed:
        return (
            "Review the following paper in detail. Aim for 1,200–1,800 words and use "
            "as many PDF pages as the evidence requires. Prioritize checking statements "
            "against proofs and showing the reasoning behind your findings.\n\n"
            + EXTRACTION_NOTE
            + "PAPER TEXT:\n"
            + paper_text
        )
    return (
        "Review the following paper. The final review should fit on one rendered PDF "
        "page and must not exceed two. Aim for 550–750 words: prioritize theorem-level content, "
        "definitions needed to understand it, quantitative conclusions, and meaningful "
        "caveats. Omit minor related-work discussion and routine proof steps. Do not "
        "invent notation or results.\n\n" + EXTRACTION_NOTE + "PAPER TEXT:\n" + paper_text
    )
