"""Two-Tier Local Ollama Model Routing for J.A.R.V.I.S.

Routes quick intent queries and everyday commands to a lightweight, fast model
(e.g. qwen2.5-coder:7b) to keep response times low, while routing coding,
debugging, and deep planning to a high-capacity model (e.g. qwen3-coder:latest).
Includes automatic fallback to any verified installed model.
"""
from __future__ import annotations

import re
from typing import Iterable, List, Optional, Sequence


class TwoTierModelRouter:
    """Manages two-tier local LLM model selection with graceful fallbacks."""

    CODING_KEYWORDS = re.compile(
        r"\b(code|python|debug|script|function|class|algorithm|traceback|refactor|"
        r"syntax|compile|bug|fix|unit\s*test|sql|html|css|javascript|regex|json)\b",
        re.IGNORECASE,
    )

    def __init__(
        self,
        fast_model: str = "qwen2.5-coder:7b",
        heavy_model: str = "qwen3.8-27b-64k:latest",
        fallback_candidates: Optional[Sequence[str]] = None,
    ) -> None:
        self.fast_model = fast_model
        self.heavy_model = heavy_model
        self.fallback_candidates: Sequence[str] = fallback_candidates or (
            "qwen2.5-coder:7b",
            "qwen3-coder:latest",
            "qwen3.8-27b-64k:latest",
            "qwen3-coder-32k:latest",
        )

    def select_tier(self, query: str, mode: str = "default") -> str:
        """Determine whether query requires the 'fast' or 'heavy' tier."""
        # 1. Mode override
        if mode.lower() == "coding":
            return "heavy"

        # 2. Query complexity / coding keywords
        if self.CODING_KEYWORDS.search(query):
            return "heavy"

        # 3. Default to fast tier for rapid responses
        return "fast"

    def resolve_model(
        self,
        tier: str,
        installed_models: Optional[Sequence[str]] = None,
    ) -> str:
        """Resolve model name for the selected tier, verifying against installed models."""
        target = self.heavy_model if tier == "heavy" else self.fast_model

        if not installed_models:
            return target

        # If target model is installed, use it directly
        if target in installed_models:
            return target

        # Otherwise look for a suitable match among installed models
        if tier == "heavy":
            for candidate in installed_models:
                lower = candidate.lower()
                if "coder" in lower or "30b" in lower or "27b" in lower:
                    return candidate

        # Fallback to fast model if heavy not found, or any available model
        if self.fast_model in installed_models:
            return self.fast_model

        # Final fallback: first available installed model
        return installed_models[0]

    def route(
        self,
        query: str,
        mode: str = "default",
        installed_models: Optional[Sequence[str]] = None,
    ) -> tuple[str, str]:
        """Route request to appropriate model.

        Returns:
            (selected_tier, resolved_model_name)
        """
        tier = self.select_tier(query, mode=mode)
        resolved = self.resolve_model(tier, installed_models=installed_models)
        return tier, resolved


_ROUTER_INSTANCE: Optional[TwoTierModelRouter] = None


def get_model_router(
    fast_model: Optional[str] = None,
    heavy_model: Optional[str] = None,
) -> TwoTierModelRouter:
    """Return singleton TwoTierModelRouter instance configured from settings."""
    global _ROUTER_INSTANCE
    if _ROUTER_INSTANCE is None:
        try:
            from config import SETTINGS
            f = fast_model or getattr(SETTINGS, "fast_model", "qwen2.5-coder:7b")
            h = heavy_model or getattr(SETTINGS, "heavy_model", "qwen3-coder:latest")
        except Exception:
            f = fast_model or "qwen2.5-coder:7b"
            h = heavy_model or "qwen3.8-27b-64k:latest"
        _ROUTER_INSTANCE = TwoTierModelRouter(fast_model=f, heavy_model=h)
    return _ROUTER_INSTANCE
