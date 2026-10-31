# Paper Review LLM Evaluation

An evaluation harness for comparing LLMs on concise research-paper reviews. A run
takes a local PDF, asks one or more configured model providers for a review, renders
each response to PDF, and rejects outputs that exceed the hard one-page limit.

The project is intentionally provider-agnostic:

- OpenAI-compatible endpoints (including local/open-weight model gateways)
- Anthropic's Messages API
- JSONL run records that can be manually scored or passed through a judge rubric
- A small FastAPI UI for uploading papers and inspecting saved outputs

## Quick start

```bash
python -m venv .venv
.venv/bin/pip install -e '.[dev]'
cp .env.example .env

# Evaluate a paper with configured providers
.venv/bin/python -m paper_review evaluate paper.pdf --provider openai

# Start the web UI
.venv/bin/uvicorn paper_review.web:app --reload
```

The web UI is available at <http://127.0.0.1:8000>. Results are stored under
`runs/` by default (override with `PAPER_REVIEW_RUNS_DIR`).

## Sharing the repository safely

The repository is designed to be shared without sharing API keys. Credentials are
never stored in the source code, and `.env` plus generated `runs/` are excluded by
[.gitignore](.gitignore).

Each collaborator should:

1. Clone the private repository.
2. Create their own local environment:

   ```bash
   cp .env.example .env
   ```

3. Add their own provider key and model to `.env`.
4. Check the configuration without printing any secret:

   ```bash
   .venv/bin/python -m paper_review config
   ```

5. Run evaluations locally:

   ```bash
   .venv/bin/python -m paper_review evaluate \
     Papers/2604.01978v1.pdf --provider openai
   ```

For OpenRouter, use the explicit OpenRouter variables:

```env
OPENROUTER_BASE_URL=https://openrouter.ai/api/v1
OPENROUTER_API_KEY=your_personal_openrouter_key
OPENROUTER_MODEL=openai/gpt-oss-120b
```

The CLI still uses `--provider openai` for this route because OpenRouter exposes an
OpenAI-compatible API. The environment variables are now named `OPENROUTER_*` to make
the billing boundary explicit. The older `OPENAI_*` names remain supported for
compatibility with existing setups.

Codex and Claude users can work without API keys by using the shared interactive
workflow in [AGENTS.md](AGENTS.md) and
[review-paper.prompt.md](.github/prompts/review-paper.prompt.md). Render an
interactive result with:

```bash
.venv/bin/python -m paper_review render runs/codex-2026-10-31/review.txt
```

Claude Code users can also use the repository instructions in
[CLAUDE.md](CLAUDE.md) and the `/review-paper` command in
[.claude/commands/review-paper.md](.claude/commands/review-paper.md).

Never paste a key into a commit, issue, pull request, README, notebook, or chat.
Do not upload `.env` or `runs/`. If a key is accidentally exposed, revoke it
immediately at the provider and create a replacement. A private GitHub repository
protects the source, but it does not make a committed secret safe.

## Defining the task

The default prompt asks for a review containing:

1. the paper's question and motivation,
2. the method,
3. the main technical points,
4. the main results,
5. limitations and important caveats,
6. a concise overall assessment.

The audience is mathematical: the prompt prioritizes theorem-level contributions,
assumptions, scaling regimes, limiting objects, quantitative rates, and the central
proof mechanism. It explicitly asks the model to distinguish proved statements from
heuristics and experiments.

The page constraint is enforced after generation: the review is rendered to PDF and
must contain exactly one page. This catches layout overflow rather than treating a
word count as a proxy for the requested output format. The original model response
is retained even when validation fails.

Human scores can be attached to a run with the CLI:

```bash
.venv/bin/python -m paper_review score runs/<run-id> \
  --accuracy 4 --coverage 5 --clarity 4 --critique 3 \
  --notes "Strong method summary; missed the ablation."
```

An LLM judge can score a saved review using the same four dimensions:

```bash
.venv/bin/python -m paper_review judge runs/<run-id> --provider openai
```

## Configuration

See [.env.example](.env.example). Provider configuration is loaded from each
collaborator's local environment variables or `.env`; there are no shared credentials.
The `config` command reports availability without revealing keys.

## Development

```bash
.venv/bin/pytest
```
