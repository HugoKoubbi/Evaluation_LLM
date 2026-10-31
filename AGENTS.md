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
- Target 550–750 words and one rendered PDF page.
- Never invent notation, claims, citations, or numerical results.

## Subscription-agent workflow

Codex and Claude subscriptions are interactive tools, not API credentials for this
Python package. To use them without sharing an API key:

1. Open the paper and this repository in the agent's editor or CLI.
2. Use the shared prompt at `.github/prompts/review-paper.prompt.md`.
3. Save the final response under
   `Papers_reviews_file/<author>/runs/interactive/<agent>-<model>/review.txt`.
4. Render and validate it with:

   ```bash
   .venv/bin/python -m paper_review render \
     Papers_reviews_file/<author>/runs/interactive/<agent>-<model>/review.txt
   ```

5. Keep the prompt, model name, date, and any manual edits in the run metadata.

Do not claim that a subscription-backed response is an API run. Record it as
`source: interactive_subscription` and do not put account credentials in the repo.

## Code changes

Run `.venv/bin/python -m pytest -q` after changes. Keep `.env`, API keys, and `runs/`
out of commits.
