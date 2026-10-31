from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    runs_dir: Path
    openai_base_url: str
    openai_api_key: str | None
    openai_model: str | None
    anthropic_api_key: str | None
    anthropic_model: str
    reasoning_effort: str
    thinking_budget: int

    def available_providers(self) -> list[str]:
        available = []
        if self.openai_api_key and self.openai_model:
            available.append("openai")
        if self.anthropic_api_key:
            available.append("anthropic")
        return available

    @classmethod
    def from_env(cls) -> "Settings":
        openrouter_base_url = os.getenv("OPENROUTER_BASE_URL")
        openrouter_api_key = os.getenv("OPENROUTER_API_KEY")
        openrouter_model = os.getenv("OPENROUTER_MODEL")
        return cls(
            runs_dir=Path(os.getenv("PAPER_REVIEW_RUNS_DIR", "runs")),
            openai_base_url=openrouter_base_url
            or os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1"),
            openai_api_key=openrouter_api_key or os.getenv("OPENAI_API_KEY") or None,
            openai_model=openrouter_model or os.getenv("OPENAI_MODEL") or None,
            anthropic_api_key=os.getenv("ANTHROPIC_API_KEY") or None,
            anthropic_model=os.getenv("ANTHROPIC_MODEL", "claude-sonnet-4-5"),
            reasoning_effort=os.getenv("PAPER_REVIEW_REASONING_EFFORT", "medium"),
            thinking_budget=int(os.getenv("PAPER_REVIEW_THINKING_BUDGET", "6000")),
        )
