---
name: paper-review-provider
description: Add or change an LLM provider adapter in the paper-review harness. Use for provider configuration, request/response handling, or CLI provider selection.
---

# Paper Review Provider Integration

Keep provider work consistent across configuration, selection, generation, judging, and documentation.

## Map the change

- Read `paper_review/providers.py` for the `Provider` protocol and existing HTTP conventions.
- Read `paper_review/config.py` when the provider needs environment-backed settings.
- Read `paper_review/cli.py` when adding or renaming a selectable provider; keep both `evaluate` and `judge` choices in sync.
- Inspect `.env.example` and `README.md` only when user-facing configuration or commands change.

## Implement the adapter

- Preserve the synchronous `generate(system: str, prompt: str) -> str` boundary unless the task explicitly changes the architecture.
- Prefer the project's existing `httpx` approach. Add a provider SDK only when its behavior is required and update `pyproject.toml` deliberately.
- Set an explicit timeout, call `raise_for_status()`, and normalize successful output to a stripped string.
- Parse responses defensively. Convert malformed successful responses into a provider-specific `RuntimeError` without including credentials or full sensitive payloads.
- Keep provider identity stable because it is written into run records and output paths.
- Validate required settings in `configured_providers()` with actionable errors. Never add credentials or real tokens to source, tests, fixtures, or examples.

## Wire and verify

- Update every relevant selection point rather than only constructing the adapter.
- Add focused tests with mocked HTTP behavior for the request shape, successful parsing, missing configuration, and malformed responses. Do not call live provider APIs in the test suite.
- Run the smallest relevant tests first, then `.venv/bin/pytest` when the environment is available.
- Check that existing OpenAI-compatible endpoints and Anthropic behavior remain unchanged unless the request says otherwise.
