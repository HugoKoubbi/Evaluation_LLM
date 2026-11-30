---
name: Mathematical Paper Review
description: "Produce a mathematical paper review for comparison with other LLMs."
argument-hint: "Path to the paper PDF"
agent: agent
---

Read the complete paper at `${input:paper_path}`. Write for research mathematicians.
Default to 550–750 words on one rendered PDF page; up to 1,000 words and two pages are acceptable. If the user requests a detailed
review, target 1,200–1,800 words and use multiple pages as needed. Do not describe
your hidden reasoning.

Use exactly these headings:

## Question and motivation
## Method
## Main technical points
## Key results
## Limitations and caveats
## Overall assessment

Prioritize the central theorem or mechanism, essential definitions, assumptions,
scaling regimes, limiting objects, quantitative rates, and the proof idea. Distinguish
proved statements from heuristics, experiments, conjectures, and interpretations.
Include a formula only when it materially improves understanding. Typeset formulas with
standard LaTeX delimiters: use `$...$` inline and `\[...\]` for display equations.
Use standard math commands and keep equations concise. Do not invent claims, notation,
or references.

The review is read by human mathematicians, so write it to be followed in one
reading. Under each heading, write short paragraphs of complete sentences, and open
with the section's main point in plain words before the detail. Use the paper's
notation, define each symbol at first use, and do not introduce symbols of your own.
Prefer a sentence to a formula when both say the same thing, and give a key formula
its own display line. Write as a referee addressing the reader, not as a log of your
process. Never copy garbled extraction text into the review.

In every review, audit the printed statements for consistency. Check that symbols in
a theorem statement denote the objects the proof uses. Check that each hypothesis is
quantified as the proof assumes, for example pointwise, at a base point, or on a
neighbourhood. Check that cited labels and constants match the results they cite.
Before finishing, compare every formula you quote with the paper: constants, exponents,
signs, numerator and denominator, and subscripts. Extracted PDF text can drop or garble
math symbols. When a symbol looks wrong, check the rendered page before labelling it.
Use Likely typo when it is wrong on the printed page. Use Text extraction uncertainty
only if you cannot see the printed page. Start Limitations and caveats with these
findings. In a one-page review, write up to three short paragraphs, each starting
with **Status — title (location).** Then give one sentence listing the checks that held.

For a detailed review, trace the principal theorem statements to their proofs.
Check that the proof uses the stated hypotheses and recompute consequential steps,
including constants, signs, rates, and special cases where applicable. Cite
theorem, equation, or page locations. Start Limitations and caveats with separate
finding blocks. Give each a bold title with a status and source location, followed
by short Evidence and Impact paragraphs. Use Confirmed error, Possible proof gap,
Likely typo, or Text extraction uncertainty.

Return only the review text.
