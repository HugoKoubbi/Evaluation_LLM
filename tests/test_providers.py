from __future__ import annotations

from typing import Any

import httpx
import pytest

from paper_review.config import Settings
from paper_review.providers import AnthropicProvider, OpenAICompatibleProvider, configured_providers


class _Response:
    status_code = 200

    def __init__(self, data: dict[str, Any]) -> None:
        self.data = data

    def raise_for_status(self) -> None:
        pass

    def json(self) -> dict[str, Any]:
        return self.data


def test_settings_default_to_high_reasoning(monkeypatch) -> None:
    monkeypatch.delenv("OPENROUTER_BASE_URL", raising=False)
    monkeypatch.setenv("OPENAI_BASE_URL", "https://example.test/v1")
    monkeypatch.delenv("PAPER_REVIEW_REASONING_EFFORT", raising=False)
    monkeypatch.delenv("PAPER_REVIEW_THINKING_BUDGET", raising=False)

    settings = Settings.from_env()

    assert settings.reasoning_effort == "high"
    assert settings.thinking_budget == 32000
    assert settings.openai_max_tokens == 16000
    assert settings.openai_stream is False


def test_openai_compatible_provider_sends_high_reasoning(monkeypatch) -> None:
    captured: dict[str, Any] = {}

    def fake_post(url: str, *, headers: dict[str, str], json: dict[str, Any], timeout: int):
        captured.update(url=url, headers=headers, payload=json, timeout=timeout)
        return _Response({"choices": [{"message": {"content": "review"}}]})

    monkeypatch.setattr("paper_review.providers.httpx.post", fake_post)
    provider = OpenAICompatibleProvider("https://example.test/v1", "dummy", "model")

    assert provider.generate("system", "prompt") == "review"
    assert captured["payload"]["reasoning"] == {"effort": "high"}
    assert captured["payload"]["max_tokens"] == 8000


def test_openmath_uses_native_max_reasoning_and_larger_completion_cap(monkeypatch) -> None:
    for env in (
        "OPENROUTER_BASE_URL", "OPENROUTER_API_KEY", "OPENROUTER_MODEL",
        "PAPER_REVIEW_REASONING_EFFORT", "PAPER_REVIEW_MAX_TOKENS",
        "PAPER_REVIEW_TIMEOUT_SECONDS", "PAPER_REVIEW_STREAM",
    ):
        monkeypatch.delenv(env, raising=False)
    monkeypatch.setenv("OPENAI_BASE_URL", "https://os.openmathmodel.org/v1")
    assert Settings.from_env().openai_stream is True
    monkeypatch.setenv("PAPER_REVIEW_STREAM", "0")
    monkeypatch.setenv("OPENAI_API_KEY", "dummy")
    monkeypatch.setenv("OPENAI_MODEL", "z-ai/glm-5.3")
    captured: dict[str, Any] = {}

    def fake_post(url: str, *, headers: dict[str, str], json: dict[str, Any], timeout: int):
        captured.update(url=url, payload=json, timeout=timeout)
        return _Response({"choices": [{"message": {"content": "review"}}]})

    monkeypatch.setattr("paper_review.providers.httpx.post", fake_post)
    provider = configured_providers(Settings.from_env(), ["openai"])[0]

    assert provider.generate("system", "prompt") == "review"
    assert captured["url"] == "https://os.openmathmodel.org/v1/chat/completions"
    assert captured["payload"]["reasoning_effort"] == "max"
    assert "reasoning" not in captured["payload"]
    assert captured["payload"]["max_tokens"] == 65536
    assert captured["timeout"] == 1800

    monkeypatch.setenv("PAPER_REVIEW_REASONING_EFFORT", "high")
    monkeypatch.setenv("PAPER_REVIEW_MAX_TOKENS", "16384")
    monkeypatch.setenv("PAPER_REVIEW_TIMEOUT_SECONDS", "600")
    provider = configured_providers(Settings.from_env(), ["openai"])[0]
    provider.generate("system", "prompt")

    assert captured["payload"]["reasoning_effort"] == "high"
    assert captured["payload"]["max_tokens"] == 16384
    assert captured["timeout"] == 600


@pytest.mark.parametrize("error_type", ["overloaded", "quota_exceeded"])
def test_openmath_retries_only_upstream_overload(monkeypatch, error_type: str) -> None:
    provider = OpenAICompatibleProvider("https://os.openmathmodel.org/v1", "dummy", "model")
    request = httpx.Request("POST", "https://os.openmathmodel.org/v1/chat/completions")
    delays: list[int] = []
    responses = iter([
        httpx.Response(
            429, request=request, headers={"Retry-After": "2"}, json={"error": {"type": error_type}}
        ),
        httpx.Response(
            200, request=request, json={"choices": [{"message": {"content": "review"}}]}
        ),
    ])
    monkeypatch.setattr("paper_review.providers.httpx.post", lambda *args, **kwargs: next(responses))
    monkeypatch.setattr("paper_review.providers.sleep", delays.append)

    if error_type == "overloaded":
        assert provider.generate("system", "prompt") == "review"
        assert delays == [2]
    else:
        with pytest.raises(httpx.HTTPStatusError):
            provider.generate("system", "prompt")
        assert delays == []


def test_anthropic_provider_sends_larger_thinking_budget(monkeypatch) -> None:
    captured: dict[str, Any] = {}

    def fake_post(url: str, *, headers: dict[str, str], json: dict[str, Any], timeout: int):
        captured.update(url=url, headers=headers, payload=json, timeout=timeout)
        return _Response({
            "content": [
                {"type": "thinking", "thinking": "internal"},
                {"type": "text", "text": "review"},
            ],
        })

    monkeypatch.setattr("paper_review.providers.httpx.post", fake_post)
    provider = AnthropicProvider("dummy", "model")

    assert provider.generate("system", "prompt") == "review"
    assert captured["payload"]["thinking"] == {
        "type": "enabled",
        "budget_tokens": 32000,
    }
    assert captured["payload"]["max_tokens"] == 48000
    assert captured["timeout"] == 900


class _StreamResponse:
    def __init__(self, status_code: int, lines: list[str]) -> None:
        self.status_code = status_code
        self.lines = lines

    def __enter__(self) -> "_StreamResponse":
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def read(self) -> bytes:
        return b""

    def raise_for_status(self) -> None:
        pass

    def iter_lines(self):
        return iter(self.lines)


def test_streaming_collects_content_and_ignores_reasoning(monkeypatch) -> None:
    captured: dict[str, Any] = {}
    lines = [
        'data: {"choices": [{"delta": {"reasoning_content": "thinking"}}]}',
        "",
        'data: {"choices": [{"delta": {"content": "re"}}]}',
        'data: {"choices": [{"delta": {"content": "view"}, "finish_reason": "stop"}]}',
        "data: [DONE]",
    ]

    def fake_stream(method: str, url: str, *, headers, json, timeout):
        captured.update(method=method, payload=json, timeout=timeout)
        return _StreamResponse(200, lines)

    monkeypatch.setattr("paper_review.providers.httpx.stream", fake_stream)
    provider = OpenAICompatibleProvider(
        "https://os.openmathmodel.org/v1", "dummy", "model", stream=True
    )

    assert provider.generate("system", "prompt") == "review"
    assert captured["payload"]["stream"] is True
    assert provider.last_finish_reason == "stop"


def test_streaming_reports_finish_reason_for_empty_answer(monkeypatch) -> None:
    lines = [
        'data: {"choices": [{"delta": {"reasoning_content": "thinking"}, "finish_reason": "length"}]}',
        "data: [DONE]",
    ]
    monkeypatch.setattr(
        "paper_review.providers.httpx.stream",
        lambda *args, **kwargs: _StreamResponse(200, lines),
    )
    provider = OpenAICompatibleProvider(
        "https://os.openmathmodel.org/v1", "dummy", "model", stream=True
    )

    with pytest.raises(RuntimeError, match="finish_reason=length"):
        provider.generate("system", "prompt")


def test_max_effort_falls_back_for_models_that_fail_at_max() -> None:
    from paper_review.providers import openmath_reasoning_effort

    assert openmath_reasoning_effort("z-ai/glm-5.3", "max") == "high"
    assert openmath_reasoning_effort("mistralai/mistral-large-4-0", "max") == "high"
    assert openmath_reasoning_effort("moonshotai/kimi-k3.1-pro", "max") == "max"
    assert openmath_reasoning_effort("z-ai/glm-5.3", "medium") == "medium"


def test_effort_is_clamped_to_what_the_model_supports() -> None:
    from paper_review.providers import clamp_reasoning_effort, openmath_reasoning_effort

    assert clamp_reasoning_effort("max", ("low", "medium")) == "medium"
    assert clamp_reasoning_effort("high", ("low", "high", "max")) == "high"
    assert clamp_reasoning_effort("max", None) == "max"
    assert clamp_reasoning_effort("low", ("medium", "high")) == "medium"
    assert openmath_reasoning_effort(
        "nvidia/nemotron-3-super-120b-a12b", "max", ("low", "medium")
    ) == "medium"
