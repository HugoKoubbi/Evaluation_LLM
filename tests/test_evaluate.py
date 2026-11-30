import json
from pathlib import Path

import httpx

from paper_review.config import Settings
from paper_review.evaluate import evaluate_models
from paper_review.prompt import DEFAULT_SKILLS


def test_evaluate_models_continues_after_a_model_failure(
    monkeypatch, tmp_path: Path
) -> None:
    settings = Settings(
        runs_dir=tmp_path,
        openai_base_url="https://os.openmathmodel.org/v1",
        openai_api_key="dummy",
        openai_model="configured-model",
        anthropic_api_key=None,
        anthropic_model="claude-sonnet-4-5",
        reasoning_effort="max",
        thinking_budget=10000,
        openai_max_tokens=32768,
        openai_timeout_seconds=900,
    )
    attempted: list[str] = []
    started: list[str] = []

    monkeypatch.setattr(
        "paper_review.evaluate.extract_paper_text",
        lambda _paper: "paper text",
    )

    def fake_evaluate_prompt(_settings, _paper, provider, _prompt):
        attempted.append(provider.model)
        assert provider.reasoning_effort == "max"
        assert provider.max_tokens == 32768
        assert provider.timeout_seconds == 900
        if provider.model == "unavailable-model":
            raise httpx.HTTPError("model unavailable")
        return tmp_path / provider.model

    monkeypatch.setattr("paper_review.evaluate._evaluate_prompt", fake_evaluate_prompt)

    outcomes = evaluate_models(
        settings,
        Path("paper.pdf"),
        ("first-model", "unavailable-model", "last-model"),
        on_model_start=started.append,
    )

    assert attempted == ["first-model", "unavailable-model", "last-model"]
    assert started == attempted
    assert outcomes[0].run_dir == tmp_path / "first-model"
    assert outcomes[0].error is None
    assert outcomes[1].run_dir is None
    assert outcomes[1].error == "HTTPError: model unavailable"
    assert outcomes[2].run_dir == tmp_path / "last-model"


def test_evaluate_models_preserves_text_when_rendering_fails(
    monkeypatch, tmp_path: Path
) -> None:
    paper = tmp_path / "paper.pdf"
    paper.write_bytes(b"paper bytes")
    settings = Settings(
        runs_dir=tmp_path / "runs",
        openai_base_url="https://os.openmathmodel.org/v1",
        openai_api_key="dummy",
        openai_model="configured-model",
        anthropic_api_key=None,
        anthropic_model="claude-sonnet-4-5",
        reasoning_effort="high",
        thinking_budget=10000,
    )
    monkeypatch.setattr(
        "paper_review.evaluate.extract_paper_text",
        lambda _paper: "paper text",
    )
    monkeypatch.setattr(
        "paper_review.evaluate.OpenAICompatibleProvider.generate",
        lambda _provider, _system, _prompt: "raw model response",
    )

    def fail_render(_response: str) -> bytes:
        raise ValueError("unsupported math")

    monkeypatch.setattr(
        "paper_review.evaluate.render_review",
        fail_render,
    )

    outcome = evaluate_models(settings, paper, ("test/model",))[0]

    failed_run = next((tmp_path / "runs").rglob("review.txt")).parent
    metadata = json.loads((failed_run / "metadata.json").read_text(encoding="utf-8"))
    assert outcome.run_dir is None
    assert str(failed_run / "review.txt") in (outcome.error or "")
    assert (failed_run / "review.txt").read_text(encoding="utf-8") == "raw model response"
    assert metadata["valid"] is False
    assert metadata["pages"] is None
    assert metadata["review_skills"] == list(DEFAULT_SKILLS)
    assert metadata["generation_settings"] == {
        "reasoning_effort": "high",
        "max_tokens": 8000,
        "timeout_seconds": 300,
        "stream": False,
        "finish_reason": None,
    }
