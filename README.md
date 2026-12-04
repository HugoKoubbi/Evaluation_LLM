# Paper Review LLM Evaluation

This repository is a shared workspace for evaluating concise mathematical-paper
reviews. Collaborators use the same review contract, prompts, renderer, and scoring
commands so that results from different agents or model routes remain comparable.

## Open Math OS review models

- `moonshotai/kimi-k3.1-pro`
- `z-ai/glm-5.3`
- `meta/muse-spark-open`
- `mistralai/mistral-large-4-0`
- `nvidia/nemotron-3-super-120b-a12b`
- `deepseek/deepseek-v4.1-flash`
- `z-ai/glm-5.3-flash`
- `thinkingmachines/inkling-2-small`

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
- target 550–750 words on one rendered PDF page by default (runs are valid up to
  1,000 words and two pages), or use
  detailed mode for a proof audit targeting 1,200–1,800 words across multiple pages;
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
   `Papers_reviews_file/Koubbi/runs/openai/deepseek__deepseek-v4.1-flash/<run-id>/`.
   Interactive subscription runs use `interactive/<agent>-<model>/`. Run directories
   are ignored, so each collaborator can work without polluting the shared history.
3. Read the whole PDF and save only the final review text to `review.txt`. Record the
   model, date, prompt, and whether the result came from an interactive subscription
   or an API-backed run in `metadata.json`; never record credentials.
4. Render before sharing a result. The default format aims for one page and allows two.

   ```bash
   .venv/bin/python -m paper_review render \
     Papers_reviews_file/<author>/runs/<route>/<model>/<run-id>/review.txt
   ```

   Add `--detailed` to render a detailed interactive review across multiple pages.
   Record `review_mode: detailed` in its run metadata so the judge applies the
   proof-audit rubric.

   API evaluations retain responses for inspection. Their `metadata.json` records
   the exact model, review mode, word count, rendered page count, and format status.

   The renderer uses XeLaTeX with STIX Two text/math fonts to typeset formulas marked
   with `$...$` or `\[...\]`. It typesets the complete response and lets it flow
   onto additional pages. Default-mode runs longer than two pages fail the format check.
   Install TeX Live with XeLaTeX and the STIX Two fonts before rendering.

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

The CLI also accepts `--provider anthropic`. Open Math Models uses the
OpenAI-compatible `OPENAI_BASE_URL`, `OPENAI_API_KEY`, and `OPENAI_MODEL` settings;
the CLI route remains `openai` because the endpoint uses that request format.
OpenRouter is also supported through `OPENROUTER_BASE_URL`, `OPENROUTER_API_KEY`,
and `OPENROUTER_MODEL`.

To generate reviews with all eight listed Open Math models, run:

```bash
.venv/bin/python -m paper_review evaluate-all \
  Papers/Koubbi/2604.01978v1.pdf
```

The batch runs sequentially in the listed order and prints each model as it
starts. It saves each response under its model-specific run directory and
continues if an individual model fails. The exit status signals model failures,
and each run records whether its PDF satisfies the selected format.
Repeat `--model <model-id>` to select a subset when retrying failures.
Open Math OS requests retry once if the upstream queue reports a short overload.
If a model response cannot be rendered, its original text is preserved in a run
directory with `render_error` metadata for diagnosis or local repair.

Open Math OS requests use `max` reasoning, a 65,536-token completion cap, and
streamed responses with a 1,800-second read timeout by default. The cap gives the
model room for reasoning and the final review. It is a request limit, and actual
token use depends on the model. Streaming keeps the connection alive during long
reasoning. When a model returns no answer text, the error and metadata record its
`finish_reason` (`length` means the cap was exhausted). The default prompt targets
550–750 words on one page; runs of 550–1,000 words on up to two pages are valid. Mistral Large and the GLM models
fall back from `max` to `high` effort: at `max` they exhaust the token cap or hit the
gateway timeout. Override these settings with
`PAPER_REVIEW_REASONING_EFFORT`, `PAPER_REVIEW_MAX_TOKENS`,
`PAPER_REVIEW_TIMEOUT_SECONDS`, and `PAPER_REVIEW_STREAM`. Anthropic runs use
`PAPER_REVIEW_THINKING_BUDGET` (default 32,000) plus 16,000 answer tokens.
Run `config` to see the effective settings and `monitor` to compare settings
saved with completed reviews.

## API review skills

The API harness adds four Markdown skills to the system prompt by default. Both
review modes use the six required headings.

| Skill | What it asks the reviewer to do |
| --- | --- |
| [`error-checking`](paper_review/skills/error-checking.md) | Check a specific theorem, proof step, or edge case and substantiate any claimed error. |
| [`critique`](paper_review/skills/critique.md) | Explain where a limiting assumption or proof bottleneck matters. |
| [`perspective`](paper_review/skills/perspective.md) | Compare the result's hypotheses, conclusion, or mechanism with evidence available in the paper. |
| [`improvements`](paper_review/skills/improvements.md) | Propose a stronger result or a concrete repair and identify the first technical step. |

Both `evaluate` and `evaluate-all` accept repeated `--skill NAME_OR_MD` flags.
Explicit selections replace the default list. Use a built-in name or a path to a
Markdown file containing your own review instructions. Each run records the
selected skills, the exact system prompt, and prompt hashes in `metadata.json`.

```bash
.venv/bin/python -m paper_review evaluate Papers/Koubbi/2604.01978v1.pdf \
  --provider openai --skill error-checking --skill improvements
```

## Detailed proof audits

Add `--detailed` to `evaluate` or `evaluate-all` for a review that targets
1,200–1,800 words and can span multiple pages. The prompt asks the reviewer to
read the full paper, trace its principal theorems to their proofs, recompute
consequential steps, and check signs, constants, rates, and numerical settings.
Under Limitations and caveats, each finding starts with a bold status, title, and
source location. Short Evidence and Impact paragraphs explain the check and its
consequence. The labels are Confirmed error, Possible proof gap, Likely typo, and
Text extraction uncertainty.
Default-mode reviews with the `error-checking` skill report up to three such findings as
short paragraphs. The skill also has the reviewer check theorem statements against
their proofs, cited labels and constants against their sources, and every quoted
formula against the paper. It treats garbled math symbols as possible extraction
artifacts.

```bash
PAPER_REVIEW_RUNS_DIR=Papers_reviews_file/Chambolle/runs \
  .venv/bin/python -m paper_review evaluate-all \
  Papers/Chambolle/BonnetierBretinChambolle_2012-14-01-01.pdf --detailed
```

Detailed runs record the actual word count and accept a rendered PDF of any
length. `judge` uses a proof-audit rubric for these runs, and `monitor` shows
the review mode alongside the format status.

## Track review quality

To compare the four skills with the baseline, run both configurations on the
same paper with the same review and judge models.

```bash
PAPER=Papers/Koubbi/2604.01978v1.pdf
.venv/bin/python -m paper_review evaluate "$PAPER" \
  --provider openai --no-skills --judge-provider openai
.venv/bin/python -m paper_review evaluate "$PAPER" \
  --provider openai --judge-provider openai
.venv/bin/python -m paper_review monitor --paper "$PAPER"
```

`--judge-provider` adds one API request per saved review, with the source paper
text and review sent to the chosen judge. It works with both evaluation commands.
Use `--judge-model <model-id>` to choose a different model on that provider.
The judge scores accuracy, coverage, and clarity plus the four skill dimensions
from 1 to 5. It records evidence for each skill in `judge.json`. Treat these
scores as model assessments and check consequential error claims against the proof.

`monitor` reads saved runs locally. It shows the skills and prompt fingerprint,
page and word counts, four skill scores, accuracy, and judge model. Pass a run
root to override `PAPER_REVIEW_RUNS_DIR` or use `--model` to filter the review
model. For comparisons, match the paper, review model, judge model, and rubric.
Check the format result alongside the scores when comparing review quality.

## Lemma-proving benchmark pilot

The separate `datasets/lemma_proving/` workflow stores proof tasks as a readable
JSON array, validates records, and emits provider-neutral prompts for open-weight
models. Source paths and page numbers are kept brief and are not included in
prompts. See
[`datasets/lemma_proving/README.md`](datasets/lemma_proving/README.md) for the
record contract and commands.

## Inspect and score existing runs

Human scores use four dimensions from 1 to 5:

```bash
.venv/bin/python -m paper_review score \
  Papers_reviews_file/<author>/runs/<route>/<model>/<run-id> \
  --accuracy 4 --coverage 5 --clarity 4 --critique 3 \
  --notes "Missed one caveat."
```

Judge a saved run with a configured provider:

```bash
.venv/bin/python -m paper_review judge \
  Papers_reviews_file/<author>/runs/<route>/<model>/<run-id> --provider openai
```

The judge uses the run's `paper.pdf`. Pass `--paper path/to/source.pdf` for an
older or interactive run without a saved copy. Add `--model <model-id>` to
override the judge model. Use the same command after editing `review.txt` to
refresh the judgment.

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
