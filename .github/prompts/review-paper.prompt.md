---
name: Mathematical Paper Review
description: "Produce a one-page mathematical paper review for comparison with other LLMs."
argument-hint: "Path to the paper PDF"
agent: agent
---

Read the complete paper at `${input:paper_path}`. Produce a final review of 550–750
words for research mathematicians. Do not describe your hidden reasoning.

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
Include a formula only when it materially improves understanding. Do not invent claims,
notation, or references. The result must fit on one rendered PDF page.

Return only the review text.
