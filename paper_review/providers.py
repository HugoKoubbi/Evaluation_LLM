from __future__ import annotations

import json
from dataclasses import dataclass
from time import sleep
from typing import Protocol

import httpx

from .config import Settings, is_openmath_endpoint

OPENMATH_MODELS = (
    "moonshotai/kimi-k3.1-pro",
    "z-ai/glm-5.3",
    "meta/muse-spark-open",
    "mistralai/mistral-large-4-0",
    "nvidia/nemotron-3-super-120b-a12b",
    "deepseek/deepseek-v4.1-flash",
    "z-ai/glm-5.3-flash",
    "thinkingmachines/inkling-2-small",
)

# At "max" effort these models either spend the whole completion cap on reasoning
# (Mistral: finish_reason=length) or exceed the gateway's time-to-first-byte limit
# (GLM: HTTP 524). They complete reliably at "high".
OPENMATH_MAX_EFFORT_FALLBACK = {
    "mistralai/mistral-large-4-0": "high",
    "z-ai/glm-5.3": "high",
    "z-ai/glm-5.3-flash": "high",
}


_EFFORT_ORDER = ("low", "medium", "high", "xhigh", "max")


def fetch_supported_efforts(base_url: str, api_key: str) -> dict[str, tuple[str, ...]]:
    """Read each model's supported reasoning efforts from the endpoint's /models list."""
    try:
        response = httpx.get(
            f"{base_url.rstrip('/')}/models",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=30,
        )
        response.raise_for_status()
        models = response.json()["data"]
    except (httpx.HTTPError, KeyError, TypeError, ValueError):
        return {}
    return {
        model["id"]: tuple(model.get("supported_reasoning_efforts") or ())
        for model in models
        if isinstance(model, dict) and "id" in model
    }


def clamp_reasoning_effort(requested: str, supported: tuple[str, ...] | None) -> str:
    """Use the highest supported effort that does not exceed the requested one."""
    rank = {effort: index for index, effort in enumerate(_EFFORT_ORDER)}
    if not supported or requested in supported or requested not in rank:
        return requested
    known = [effort for effort in supported if effort in rank]
    if not known:
        return requested
    lower = [effort for effort in known if rank[effort] <= rank[requested]]
    return max(lower, key=rank.__getitem__) if lower else min(known, key=rank.__getitem__)


def openmath_reasoning_effort(
    model: str, requested: str, supported: tuple[str, ...] | None = None
) -> str:
    if requested == "max":
        requested = OPENMATH_MAX_EFFORT_FALLBACK.get(model, requested)
    return clamp_reasoning_effort(requested, supported)


class Provider(Protocol):
    name: str

    def generate(self, system: str, prompt: str) -> str: ...


def _openmath_retry_delay(response: httpx.Response) -> int | None:
    try:
        if response.json()["error"]["type"] != "overloaded":
            return None
        delay = int(response.headers.get("Retry-After", "10"))
    except (KeyError, TypeError, ValueError):
        return None
    return delay if 0 <= delay <= 30 else None


@dataclass
class OpenAICompatibleProvider:
    base_url: str
    api_key: str
    model: str
    reasoning_effort: str = "high"
    name: str = "openai"
    max_tokens: int = 8000
    timeout_seconds: int = 300
    stream: bool = False
    last_finish_reason: str | None = None

    def generate(self, system: str, prompt: str) -> str:
        openmath = is_openmath_endpoint(self.base_url)
        reasoning = (
            {"reasoning_effort": self.reasoning_effort}
            if openmath
            else {"reasoning": {"effort": self.reasoning_effort}}
        )
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            "max_tokens": self.max_tokens,
            **reasoning,
        }
        if self.stream:
            return self._generate_streaming(payload, openmath)
        for attempt in range(2):
            response = httpx.post(
                f"{self.base_url.rstrip('/')}/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json=payload,
                timeout=self.timeout_seconds,
            )
            if attempt or not openmath or response.status_code != 429:
                break
            delay = _openmath_retry_delay(response)
            if delay is None:
                break
            sleep(delay)
        response.raise_for_status()
        try:
            choice = response.json()["choices"][0]
            self.last_finish_reason = choice.get("finish_reason")
            content = (choice["message"]["content"] or "").strip()
            if content:
                return content
        except (AttributeError, KeyError, IndexError, TypeError, ValueError) as exc:
            raise RuntimeError("OpenAI-compatible API returned an invalid response.") from exc
        raise RuntimeError(
            "OpenAI-compatible API returned an empty response "
            f"(finish_reason={self.last_finish_reason})."
        )

    def _generate_streaming(self, payload: dict[str, object], openmath: bool) -> str:
        """Stream the completion so long reasoning phases keep the connection alive."""
        url = f"{self.base_url.rstrip('/')}/chat/completions"
        headers = {"Authorization": f"Bearer {self.api_key}"}
        for attempt in range(2):
            parts: list[str] = []
            finish_reason = None
            with httpx.stream(
                "POST",
                url,
                headers=headers,
                json={**payload, "stream": True},
                timeout=self.timeout_seconds,
            ) as response:
                if response.status_code != 200:
                    response.read()
                    if not attempt and openmath and response.status_code == 429:
                        delay = _openmath_retry_delay(response)
                        if delay is not None:
                            sleep(delay)
                            continue
                    response.raise_for_status()
                for line in response.iter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[len("data:") :].strip()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except ValueError as exc:
                        raise RuntimeError(
                            "OpenAI-compatible API returned an invalid stream chunk."
                        ) from exc
                    if chunk.get("error"):
                        raise RuntimeError(f"OpenAI-compatible API stream error: {chunk['error']}")
                    for choice in chunk.get("choices") or []:
                        content = (choice.get("delta") or {}).get("content")
                        if content:
                            parts.append(content)
                        if choice.get("finish_reason"):
                            finish_reason = choice["finish_reason"]
            self.last_finish_reason = finish_reason
            content = "".join(parts).strip()
            if content:
                return content
            raise RuntimeError(
                "OpenAI-compatible API returned an empty response "
                f"(finish_reason={finish_reason})."
            )
        raise RuntimeError("OpenAI-compatible API remained overloaded.")


@dataclass
class AnthropicProvider:
    api_key: str
    model: str
    thinking_budget: int = 32000
    name: str = "anthropic"
    answer_tokens: int = 16000
    timeout_seconds: int = 900

    def generate(self, system: str, prompt: str) -> str:
        response = httpx.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": self.api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            json={
                "model": self.model,
                "max_tokens": self.thinking_budget + self.answer_tokens,
                "thinking": {"type": "enabled", "budget_tokens": self.thinking_budget},
                "system": system,
                "messages": [{"role": "user", "content": prompt}],
            },
            timeout=self.timeout_seconds,
        )
        response.raise_for_status()
        try:
            content = "".join(
                block["text"]
                for block in response.json()["content"]
                if block.get("type", "text") == "text"
            ).strip()
            if content:
                return content
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise RuntimeError("Anthropic API returned an invalid response.") from exc
        raise RuntimeError("Anthropic API returned an empty text response.")


def configured_providers(settings: Settings, requested: list[str]) -> list[Provider]:
    providers: list[Provider] = []
    for name in requested:
        if name == "openai":
            if not settings.openai_api_key or not settings.openai_model:
                raise ValueError(
                    "Set OPENAI_API_KEY and OPENAI_MODEL, or "
                    "OPENROUTER_API_KEY and OPENROUTER_MODEL, for --provider openai."
                )
            providers.append(
                OpenAICompatibleProvider(
                    settings.openai_base_url,
                    settings.openai_api_key,
                    settings.openai_model,
                    settings.reasoning_effort,
                    name=(
                        "openrouter"
                        if "openrouter.ai" in settings.openai_base_url
                        else "openai"
                    ),
                    max_tokens=settings.openai_max_tokens,
                    timeout_seconds=settings.openai_timeout_seconds,
                    stream=settings.openai_stream,
                )
            )
        elif name == "anthropic":
            if not settings.anthropic_api_key:
                raise ValueError("ANTHROPIC_API_KEY is required for --provider anthropic.")
            providers.append(
                AnthropicProvider(
                    settings.anthropic_api_key,
                    settings.anthropic_model,
                    settings.thinking_budget,
                    timeout_seconds=settings.openai_timeout_seconds,
                )
            )
        else:
            raise ValueError(f"Unknown provider: {name}")
    return providers
