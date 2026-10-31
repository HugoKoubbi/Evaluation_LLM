# Mathematical Paper Review Evaluation

This repository evaluates LLMs on concise reviews of mathematical research papers.
Follow the same contract as the API and Codex workflows.

## Review contract

Write for research mathematicians. Read the complete local PDF when possible and
produce 550–750 words under exactly these headings:

1. Question and motivation
2. Method
3. Main technical points
4. Key results
5. Limitations and caveats
6. Overall assessment

Prioritize the central theorem or mechanism, essential definitions, assumptions,
scaling regimes, limiting objects, quantitative rates, and the proof idea. Distinguish
proved statements from heuristics, experiments, conjectures, and interpretations.
Include formulas only when they materially improve understanding. Never invent claims,
notation, citations, or numerical results. The final review must fit on one rendered
PDF page.

Do not include hidden reasoning in the saved review. Return only the final review text.

## Saving and validating a review

For an interactive Claude review, save the response as a run artifact, for example:

```text
Papers_reviews_file/<author>/runs/interactive/claude-<model>/review.txt
```

Record the model, date, prompt, and `source: interactive_subscription` in
`metadata.json`. Do not record credentials.

Render and enforce the page limit:

```bash
.venv/bin/python -m paper_review render \
  Papers_reviews_file/<author>/runs/interactive/claude-<model>/review.txt
```

Keep `.env` and `runs/` out of commits. Claude subscription usage is separate from
the Python API provider configuration; do not claim an interactive response is an API
run.
