"""Builds the analysis provider a profile describes."""

from __future__ import annotations

from app.integrations.llm.base import LLMConfigError, LLMProvider
from app.integrations.llm.mock import MockLLMProvider
from app.integrations.llm.openai_compatible import OpenAICompatibleChatProvider
from app.schemas.ai import AnalysisProfile


def build_llm_provider(profile: AnalysisProfile, *, environment: str) -> LLMProvider:
    if profile.provider == "test":
        if environment not in ("development", "test"):
            raise LLMConfigError("The mock analysis model is only available in development.")
        return MockLLMProvider()
    return OpenAICompatibleChatProvider(profile)
