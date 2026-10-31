Read the complete paper at `$ARGUMENTS` and write a one-page mathematical review.

Write 550–750 words for research mathematicians using exactly these headings:

## Question and motivation
## Method
## Main technical points
## Key results
## Limitations and caveats
## Overall assessment

Prioritize the central theorem or mechanism, essential definitions, assumptions,
scaling regimes, limiting objects, quantitative rates, and the proof idea. Clearly
distinguish proved statements from heuristics, experiments, conjectures, and author
interpretations. Include a formula only when it materially improves understanding.
Do not invent claims, notation, citations, or numerical results. Do not include hidden
reasoning, references, or meta-commentary. Return only the final review text.

After producing the review, save it to the path requested by the user, normally:

```text
runs/claude-YYYY-MM-DD/review.txt
```

Then validate it with:

```bash
.venv/bin/python -m paper_review render runs/claude-YYYY-MM-DD/review.txt
```
