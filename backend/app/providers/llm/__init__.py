"""LLM provider selection."""

from __future__ import annotations

from functools import lru_cache

from app.core.config import LLMProvider, Settings, get_settings
from app.providers import breaker
from app.providers.llm.base import LLM


@lru_cache
def get_llm() -> LLM:
    settings = get_settings()
    llm = _provider(settings)
    return breaker.BreakableLLM(llm, settings.break_file) if settings.break_file else llm


def _provider(settings: Settings) -> LLM:
    if settings.llm_provider is LLMProvider.FAKE:
        from app.providers.llm.fake import FakeLLM

        return FakeLLM()
    from app.providers.llm.vertex import VertexLLM

    assert settings.vertex_project  # enforced by settings validation
    return VertexLLM(
        small_model=settings.llm_small_model,
        project=settings.vertex_project,
        location=settings.llm_location,
        timeout=settings.llm_timeout_seconds,
    )
