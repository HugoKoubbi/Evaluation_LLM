from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import httpx

from .config import Settings


class Provider(Protocol):
    name: str

    def generate(self, system: str, prompt: str) -> str: ...


@dataclass
class OpenAICompatibleProvider:
    base_url: str
    api_key: str
    model: str
    reasoning_effort: str = "medium"
    name: str = "openai"

    def generate(self, system: str, prompt: str) -> str:
        response = httpx.post(
            f"{self.base_url.rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {self.api_key}"},
            json={
                "model": self.model,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": prompt},
                ],
                "max_tokens": 4000,
                "reasoning": {"effort": self.reasoning_effort},
            },
            timeout=300,
        )
        response.raise_for_status()
        data = response.json()
        try:
            return data["choices"][0]["message"]["content"].strip()
        except (KeyError, IndexError, TypeError) as exc:
            raise RuntimeError("OpenAI-compatible API returned an invalid response.") from exc


@dataclass
class AnthropicProvider:
    api_key: str
    model: str
    thinking_budget: int = 6000
    name: str = "anthropic"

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
                "max_tokens": 10000,
                "thinking": {"type": "enabled", "budget_tokens": self.thinking_budget},
                "system": system,
                "messages": [{"role": "user", "content": prompt}],
            },
            timeout=300,
        )
        response.raise_for_status()
        data = response.json()
        try:
            return "".join(block["text"] for block in data["content"]).strip()
        except (KeyError, TypeError, IndexError) as exc:
            raise RuntimeError("Anthropic API returned an invalid response.") from exc


def configured_providers(settings: Settings, requested: list[str]) -> list[Provider]:
    providers: list[Provider] = []
    for name in requested:
        if name == "openai":
            if not settings.openai_api_key or not settings.openai_model:
                raise ValueError(
                    "OPENROUTER_API_KEY and OPENROUTER_MODEL (or the legacy "
                    "OPENAI_API_KEY and OPENAI_MODEL) are required for --provider openai."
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
                )
            )
        else:
            raise ValueError(f"Unknown provider: {name}")
    return providers
