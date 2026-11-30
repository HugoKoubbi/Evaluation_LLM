# Mathematical Paper Review Evaluation

This repository evaluates LLMs on concise reviews of mathematical research papers.
Follow the same contract as the API and Codex workflows.

## Review contract

Write for research mathematicians. Read the complete local PDF when possible and
use exactly these headings:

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
notation, citations, or numerical results. Default to 550–750 words on one
rendered PDF page; up to 1,000 words and two pages are acceptable. For a requested detailed review, target 1,200–1,800 words
across multiple pages. Trace the principal results to their proofs, check
consequential calculations and hypotheses, and cite locations.

The review is read by humans: use short paragraphs of complete sentences, open each
section with its main point, use the paper's notation and define symbols at first use,
and write as a referee rather than as a log of your process.

In every review, start Limitations and caveats with status-labelled findings:
Confirmed error, Possible proof gap, Likely typo, or Text extraction uncertainty.
Check that theorem statements use the same symbols, quantifiers, and evaluation
points as their proofs. Check that cited labels and constants match their sources.
Compare every formula you quote with the paper. Extracted text can garble math, so
check the rendered page before calling something a typo. The full checklist is in
`.github/prompts/review-paper.prompt.md`.

Typeset formulas with standard LaTeX delimiters: use `$...$` inline and `\[...\]` for
display equations. The renderer compiles these with XeLaTeX and STIX Two fonts.

Do not include hidden reasoning in the saved review. Return only the final review text.

## Saving and validating a review

For an interactive Claude review, save the response as a run artifact, for example:

```text
Papers_reviews_file/<author>/runs/interactive/claude-<model>/review.txt
```

Record the model, date, prompt, and `source: interactive_subscription` in
`metadata.json`. Do not record credentials.

Render and check the selected format:

```bash
.venv/bin/python -m paper_review render \
  Papers_reviews_file/<author>/runs/interactive/claude-<model>/review.txt
```

For a detailed review, pass `--detailed` to the render command and record
`review_mode: detailed` in the metadata.

Keep `.env` and `runs/` out of commits. Claude subscription usage is separate from
the Python API provider configuration; do not claim an interactive response is an API
run.
