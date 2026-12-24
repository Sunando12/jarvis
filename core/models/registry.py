"""Model capability registry with context-window, quantization, and tier metadata."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence


@dataclass(frozen=True)
class ModelCapability:
    name: str
    provider: str = "ollama"
    context_window: int = 8192
    supports_tools: bool = True
    supports_vision: bool = False
    supports_streaming: bool = True
    supports_json_schema: bool = True
    tier: str = "fast"  # "fast" | "heavy" | "vision"
    quantization: str = "Q4_K_M"
    parameter_size: str = "7B"
    estimated_vram_gb: float = 5.0
    speculative_draft_model: Optional[str] = None
    is_local: bool = True
    cost_per_1k_prompt_usd: float = 0.0
    cost_per_1k_completion_usd: float = 0.0


class ModelCapabilityRegistry:
    """Registry of known local and adapter-backed LLM capabilities."""

    def __init__(self) -> None:
        self._models: Dict[str, ModelCapability] = {}
        self._register_defaults()

    def _register_defaults(self) -> None:
        defaults = [
            ModelCapability(
                name="qwen2.5-coder:7b",
                provider="ollama",
                context_window=32768,
                supports_tools=True,
                tier="fast",
                quantization="Q4_K_M",
                parameter_size="7.6B",
                estimated_vram_gb=5.2,
            ),
            ModelCapability(
                name="qwen3.8-27b-64k:latest",
                provider="ollama",
                context_window=65536,
                supports_tools=True,
                tier="heavy",
                quantization="Q4_K_M",
                parameter_size="27B",
                estimated_vram_gb=17.5,
                speculative_draft_model="qwen2.5-coder:7b",
            ),
            ModelCapability(
                name="qwen3-coder:30b",
                provider="ollama",
                context_window=32768,
                supports_tools=True,
                tier="heavy",
                quantization="Q4_K_M",
                parameter_size="30B",
                estimated_vram_gb=19.0,
                speculative_draft_model="qwen2.5-coder:7b",
            ),
            ModelCapability(
                name="qwen3-coder:latest",
                provider="ollama",
                context_window=32768,
                supports_tools=True,
                tier="heavy",
                quantization="Q4_K_M",
                parameter_size="30B",
                estimated_vram_gb=19.0,
            ),
            ModelCapability(
                name="qwen3:latest",
                provider="ollama",
                context_window=32768,
                supports_tools=True,
                tier="heavy",
                quantization="Q4_K_M",
                parameter_size="8B",
                estimated_vram_gb=5.5,
            ),
            ModelCapability(
                name="llava:latest",
                provider="ollama",
                context_window=4096,
                supports_tools=False,
                supports_vision=True,
                tier="vision",
                quantization="Q4_0",
                parameter_size="7B",
                estimated_vram_gb=4.7,
            ),
        ]
        for cap in defaults:
            self.register(cap)

    def register(self, cap: ModelCapability) -> None:
        self._models[cap.name] = cap

    def get(self, name: str) -> Optional[ModelCapability]:
        return self._models.get(name)

    def list_models(self, provider: Optional[str] = None) -> List[ModelCapability]:
        caps = list(self._models.values())
        if provider:
            caps = [c for c in caps if c.provider == provider]
        return caps

    def select_best(
        self,
        *,
        tier: str = "fast",
        require_tools: bool = False,
        require_vision: bool = False,
        min_context: int = 2048,
        installed: Optional[Sequence[str]] = None,
    ) -> Optional[ModelCapability]:
        candidates = list(self._models.values())
        if installed is not None:
            installed_set = set(installed)
            candidates = [c for c in candidates if c.name in installed_set]
        if require_tools:
            candidates = [c for c in candidates if c.supports_tools]
        if require_vision:
            candidates = [c for c in candidates if c.supports_vision]
        candidates = [c for c in candidates if c.context_window >= min_context]
        if not candidates:
            return None
        tier_matches = [c for c in candidates if c.tier == tier]
        pool = tier_matches if tier_matches else candidates
        pool.sort(key=lambda c: c.context_window, reverse=(tier == "heavy"))
        return pool[0]
