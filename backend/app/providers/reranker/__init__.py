"""Reranker selection. None means results are not judged."""

from __future__ import annotations

from functools import lru_cache

from app.core.config import RerankerProvider, get_settings
from app.providers import breaker
from app.providers.reranker.base import Reranker


@lru_cache
def get_reranker() -> Reranker | None:
    settings = get_settings()
    if settings.reranker_provider is RerankerProvider.NONE:
        return None
    from app.providers.reranker.openai import OpenAIReranker

    assert settings.openai_api_key  # enforced by settings validation
    judge = OpenAIReranker(
        model=settings.reranker_model,
        api_key=settings.openai_api_key.get_secret_value(),
        timeout=settings.reranker_timeout_seconds,
    )
    return breaker.BreakableReranker(judge, settings.break_file) if settings.break_file else judge
