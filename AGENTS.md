# Paper Review Evaluation Workflow

This repository evaluates concise reviews of mathematical papers. Use the shared
workflow below whether you are Codex, Claude Code, or another coding/research agent.

## Review contract

- Read the complete local paper PDF when possible.
- Write for research mathematicians, not a general audience.
- Cover exactly: question and motivation, method, main technical points, key results,
  limitations and caveats, and overall assessment.
- Preserve theorem statements, assumptions, scaling regimes, limiting objects, rates,
  and the central proof mechanism when they are essential.
- Clearly distinguish proved results from heuristics, experiments, conjectures, and
  author interpretation.
- Typeset formulas with standard LaTeX delimiters: `$...$` inline and `\[...\]` for
  display equations.
- Default to 550–750 words on one rendered PDF page; up to 1,000 words and two pages are acceptable. When asked for a detailed
  review, target 1,200–1,800 words across multiple pages. Trace principal results to
  their proofs, check consequential calculations and hypotheses, and cite locations.
- Write for human readers: short paragraphs of complete sentences, each section
  opening with its main point, the paper's notation with symbols defined at first
  use, and a referee's voice rather than a log of the reviewer's process.
- In every review, start Limitations and caveats with status-labelled findings
  (Confirmed error, Possible proof gap, Likely typo, Text extraction uncertainty).
  Check statement-versus-proof symbols and quantifiers, cross-referenced labels and
  constants, and every formula you quote. Check the rendered page before calling a
  garbled symbol a typo. See `.github/prompts/review-paper.prompt.md`.
- Never invent notation, claims, citations, or numerical results.

## Subscription-agent workflow

Codex and Claude subscriptions are interactive tools, not API credentials for this
Python package. To use them without sharing an API key:

1. Open the paper and this repository in the agent's editor or CLI.
2. Use the shared prompt at `.github/prompts/review-paper.prompt.md`.
3. Save the final response under
   `Papers_reviews_file/<author>/runs/interactive/<agent>-<model>/review.txt`.
4. Render and validate it with XeLaTeX and the STIX Two text/math fonts:

   ```bash
   .venv/bin/python -m paper_review render \
     Papers_reviews_file/<author>/runs/interactive/<agent>-<model>/review.txt
   ```

5. Keep the prompt, model name, date, and any manual edits in the run metadata.
   For a detailed review, add `--detailed` to the render command and record
   `review_mode: detailed`.

Do not claim that a subscription-backed response is an API run. Record it as
`source: interactive_subscription` and do not put account credentials in the repo.

## Code changes

Run `.venv/bin/python -m pytest -q` after changes. Keep `.env`, API keys, and `runs/`
out of commits.
