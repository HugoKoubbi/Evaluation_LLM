# Paper Review LLM Evaluation

This repository is a shared workspace for evaluating concise mathematical-paper
reviews. Collaborators use the same review contract, prompts, renderer, and scoring
commands so that results from different agents or model routes remain comparable.

## What belongs in the repository

```text
Papers/                 source PDFs, organized by author or project
Papers_reviews_file/    local review artifacts, grouped by author and model
paper_review/           CLI, providers, prompt assembly, rendering, and scoring
tests/                  automated tests
.github/prompts/        shared prompts for interactive reviews
AGENTS.md               workflow and review contract for Codex-style agents
CLAUDE.md               equivalent workflow for Claude Code
cluster/                optional CEREMADE/Slurm workflows
.env.example            configuration template (safe to commit)
```

Keep personal credentials in `.env`, never in source, issues, pull requests, or
chat. Generated `runs/` directories are local working artifacts and are ignored by
Git. The repository should contain code, prompts, documentation, configuration
templates, and source papers - not API keys or private run output.

## Shared review contract

Every review must:

- read the complete local paper PDF when possible;
- target 550-750 words and exactly one rendered PDF page;
- use these six headings: Question and motivation, Method, Main technical points,
  Key results, Limitations and caveats, and Overall assessment;
- preserve essential assumptions, scaling regimes, limiting objects, rates, and proof
  mechanisms;
- distinguish proved results from heuristics, experiments, conjectures, and author
  interpretation.

The canonical prompt is
[`.github/prompts/review-paper.prompt.md`](.github/prompts/review-paper.prompt.md).
`AGENTS.md` and `CLAUDE.md` describe the same contract for interactive agents.

## How collaborators work on a paper

1. Pull the latest branch before starting. Put a paper at
   `Papers/<author-or-project>/<stable-paper-name>.pdf`; do not rename a paper while
   another collaborator is using it.
2. Store the run under the paper author's review tree. The canonical layout is
   `Papers_reviews_file/<author>/runs/<route>/<model>/<run-id>/`, for example
   `Papers_reviews_file/Koubbi/runs/openrouter/z-ai__glm-4.5/<run-id>/`.
   Interactive subscription runs use `interactive/<agent>-<model>/`. Run directories
   are ignored, so each collaborator can work without polluting the shared history.
3. Read the whole PDF and save only the final review text to `review.txt`. Record the
   model, date, prompt, and whether the result came from an interactive subscription
   or an API-backed run in `metadata.json`; never record credentials.
4. Render before sharing a result. A review is accepted only when the renderer
   reports exactly one page:

   ```bash
   .venv/bin/python -m paper_review render \
     Papers_reviews_file/<author>/runs/<route>/<model>/<run-id>/review.txt
   ```

   API evaluations retain overlong responses as local runs for inspection; their
   `metadata.json` records the exact model, actual page count, and marks `valid` as
   false when the one-page contract fails.

5. Compare reviews using the same paper and contract. Attach scores locally with
   `score`, or run the rubric judge with `judge` when the relevant credentials are
   configured. Share the run directory through the agreed private channel if another
   collaborator needs to inspect the full output.
6. Commit only reproducible repository changes: code, tests, prompts, docs, paper
   files, and safe configuration templates. Before committing, check that `.env`,
   keys, and `runs/` are absent from the staged diff.

For Codex or Claude subscriptions, use the interactive workflow in `AGENTS.md` or
`CLAUDE.md`; these are subscription sessions, not API runs. Save the result under
   `Papers_reviews_file/<author>/runs/interactive/`, set
   `source: interactive_subscription`, and render it with the command
above.

## Set up a local environment

Each collaborator creates an independent environment once:

```bash
python -m venv .venv
.venv/bin/pip install -e '.[dev]'
cp .env.example .env
```

Edit only your local `.env`. The configuration command checks which routes are
available without printing secrets:

```bash
.venv/bin/python -m paper_review config
```

For API-backed evaluations, configure the required model and key, then run:

```bash
.venv/bin/python -m paper_review evaluate \
  Papers/<author-or-project>/<paper>.pdf --provider openai
```

The CLI also accepts `--provider anthropic`. An OpenRouter account can be used via
`OPENROUTER_BASE_URL`, `OPENROUTER_API_KEY`, and `OPENROUTER_MODEL`; the CLI route
name remains `openai` because the endpoint uses the OpenAI-compatible request shape.
The older `OPENAI_*` variables remain supported.

## Inspect and score existing runs

Human scores use four dimensions from 1 to 5:

```bash
.venv/bin/python -m paper_review score \
  Papers_reviews_file/<author>/runs/<route>/<model>/<run-id> \
  --accuracy 4 --coverage 5 --clarity 4 --critique 3 \
  --notes "Missed one caveat."
```

The same dimensions can be assigned by a configured judge:

```bash
.venv/bin/python -m paper_review judge \
  Papers_reviews_file/<author>/runs/<route>/<model>/<run-id> --provider openai
```

The optional web UI is useful for local inspection, but it is not the source of
truth for a run. The saved `review.txt`, rendered `review.pdf`, and metadata are.

## Development changes

Make changes on a branch, add or update tests with code changes, and run the full
suite before opening a pull request:

```bash
.venv/bin/python -m pytest -q
```

For renderer changes, run `tests/test_render.py` first and inspect a rendered page.
Keep changes focused, document any contract change in `AGENTS.md`/`CLAUDE.md`, and
describe the paper, command, and validation performed in the pull request.
