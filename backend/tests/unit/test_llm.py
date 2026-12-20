"""Phase 7.2: the analysis-model (LLM) provider layer.

The OpenAI-compatible adapter's HTTP contract is checked with a stub transport (no network):
what we send (URL, Bearer key, messages, JSON-schema response format, token limit, extras) and
how every kind of answer and error is classified.
"""

from __future__ import annotations

import json
from typing import Any, Literal

import httpx
import pytest
from pydantic import BaseModel, Field, ValidationError

from app.integrations.ai_keys import ai_key_names, key_value
from app.integrations.llm.base import (
    LLMConfigError,
    LLMOutputError,
    LLMPermanentError,
    LLMRequest,
    LLMTransientError,
    LLMUsage,
    cost_usd_micros,
)
from app.integrations.llm.mock import TEST_TEXT, MockLLMProvider
from app.integrations.llm.openai_compatible import OpenAICompatibleChatProvider, parse_json_content
from app.integrations.llm.registry import build_llm_provider
from app.schemas.ai import AnalysisProfile

PROFILE = {
    "name": "openai-chat",
    "label": "OpenAI chat",
    "base_url": "https://api.openai.com/v1",
    "model": "gpt-test-model",
    "api_key_env": "AI_KEY_LLM_UNIT",
}


class Evidence(BaseModel):
    segment: int = Field(ge=0)
    quote: str = Field(max_length=200)


class Sample(BaseModel):
    """Exercises the schema features analysis models will use."""

    summary: str = Field(min_length=1, max_length=20)
    sentiment: Literal["positive", "neutral", "negative"]
    score: float = Field(ge=-1, le=1)
    count: int = Field(ge=0)
    escalated: bool
    topics: list[str] = Field(min_length=2)
    evidence: list[Evidence]
    note: str | None = None


REQUEST = LLMRequest(
    system="You analyse calls.",
    user="[S0][agent 00:00] Hello",
    schema=Sample.model_json_schema(),
    schema_name="sample",
)


# --- profiles and keys -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad",
    [
        {"api_key_env": "DB_OWNER_PASSWORD"},
        {"base_url": "ftp://x"},
        {"base_url": "https://u:p@api.example.com/v1"},
        {"model": ""},
        {"extra_params": {"messages": "x"}},  # reserved: we build the conversation ourselves
        {"extra_params": {"response_format": "x"}},
        {"max_output_tokens": 40_000, "context_window_tokens": 32_000},
        {"temperature": 3},
    ],
)
def test_invalid_analysis_profiles(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        AnalysisProfile.model_validate({**PROFILE, **bad})


def test_shared_key_helpers_only_read_ai_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AI_KEY_LLM_UNIT", "sk-unit")
    monkeypatch.setenv("SOMETHING_SECRET", "nope")
    assert key_value("AI_KEY_LLM_UNIT") == "sk-unit"
    assert key_value("SOMETHING_SECRET") is None
    assert "AI_KEY_LLM_UNIT" in ai_key_names()


def test_mock_only_in_development() -> None:
    profile = AnalysisProfile.model_validate({"name": "mock", "label": "Mock", "provider": "test"})
    assert build_llm_provider(profile, environment="development").is_test
    with pytest.raises(LLMConfigError):
        build_llm_provider(profile, environment="production")
    real = build_llm_provider(AnalysisProfile.model_validate(PROFILE), environment="production")
    assert real.is_test is False


# --- mock provider ---------------------------------------------------------------------------


async def test_mock_output_matches_the_schema_and_is_marked() -> None:
    result = await MockLLMProvider().generate(REQUEST)
    sample = Sample.model_validate(result.content)  # the analysis service will do exactly this
    assert sample.summary == TEST_TEXT[:20]
    assert -1 <= sample.score <= 1
    assert len(sample.topics) == 2
    assert result.usage.input_tokens > 0
    assert result.usage.output_tokens > 0
    assert json.loads(result.raw_text) == result.content


async def test_mock_is_deterministic() -> None:
    a = await MockLLMProvider().generate(REQUEST)
    b = await MockLLMProvider().generate(REQUEST)
    assert a.content == b.content


# --- OpenAI-compatible adapter ---------------------------------------------------------------


def answer(content: str | dict[str, Any], **extra: Any) -> httpx.Response:
    text = content if isinstance(content, str) else json.dumps(content)
    body = {
        "model": "gpt-test-model-2026-01-01",
        "choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 120, "completion_tokens": 30},
    }
    if "refusal" in extra:  # OpenAI reports a refusal inside the message
        body["choices"][0]["message"]["refusal"] = extra.pop("refusal")
    body["choices"][0].update(extra)
    return httpx.Response(200, json=body)


def provider(handler: Any, **overrides: Any) -> OpenAICompatibleChatProvider:
    profile = AnalysisProfile.model_validate({**PROFILE, **overrides})
    return OpenAICompatibleChatProvider(
        profile, httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )


@pytest.fixture(autouse=True)
def _key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AI_KEY_LLM_UNIT", "sk-must-never-leak")


VALID = {
    "summary": "ok",
    "sentiment": "neutral",
    "score": 0,
    "count": 1,
    "escalated": False,
    "topics": ["a", "b"],
    "evidence": [],
}


async def test_request_shape_with_json_schema() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        return answer(VALID)

    result = await provider(
        handler, max_tokens_param="max_completion_tokens", extra_params={"seed": 7}
    ).generate(REQUEST)
    assert seen["url"] == "https://api.openai.com/v1/chat/completions"
    assert seen["auth"] == "Bearer sk-must-never-leak"
    body = seen["body"]
    assert body["model"] == "gpt-test-model"
    assert [m["role"] for m in body["messages"]] == ["system", "user"]
    assert body["messages"][1]["content"] == REQUEST.user
    assert body["temperature"] == 0
    assert body["max_completion_tokens"] == 4096
    assert "max_tokens" not in body
    assert body["seed"] == 7
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["name"] == "sample"
    assert body["response_format"]["json_schema"]["strict"] is True
    assert body["response_format"]["json_schema"]["schema"] == REQUEST.schema
    assert result.content == VALID
    assert (result.usage.input_tokens, result.usage.output_tokens) == (120, 30)
    assert result.model == "gpt-test-model-2026-01-01"


async def test_json_mode_and_instruction_only_mode() -> None:
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return answer(VALID)

    await provider(handler, structured_output="json_object").generate(REQUEST)
    await provider(handler, structured_output="none").generate(REQUEST)
    assert bodies[0]["response_format"] == {"type": "json_object"}
    assert "response_format" not in bodies[1]
    assert "JSON Schema" in bodies[1]["messages"][0]["content"]  # schema moved into instructions


def test_json_inside_a_code_fence_is_accepted() -> None:
    assert parse_json_content('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json_content(' {"a": 1} ') == {"a": 1}


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (answer("not json at all"), "isn't valid JSON"),
        (answer("[1, 2]"), "isn't a JSON object"),
        (answer('{"summary": "cut', finish_reason="length"), "cut off"),
        (answer("", refusal="I can't help with that"), "declined"),
    ],
)
async def test_unusable_answers_raise_output_errors(response: httpx.Response, message: str) -> None:
    with pytest.raises(LLMOutputError, match=message) as caught:
        await provider(lambda r: response).generate(REQUEST)
    assert "sk-must-never-leak" not in str(caught.value)
    assert caught.value.usage is not None  # still billed: the usage travels with the error


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (401, LLMConfigError),
        (403, LLMConfigError),
        (404, LLMConfigError),
        (429, LLMTransientError),
        (500, LLMTransientError),
        (503, LLMTransientError),
        (400, LLMPermanentError),
        (422, LLMPermanentError),
    ],
)
async def test_status_codes(status: int, error: type[Exception]) -> None:
    with pytest.raises(error) as caught:
        await provider(
            lambda r: httpx.Response(status, json={"error": {"message": "nope"}})
        ).generate(REQUEST)
    assert "sk-must-never-leak" not in str(caught.value)


async def test_garbled_success_response_is_permanent() -> None:
    with pytest.raises(LLMPermanentError):
        await provider(lambda r: httpx.Response(200, json={"choices": []})).generate(REQUEST)


async def test_network_failures_are_transient() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    for handler in (refuse, slow):
        with pytest.raises(LLMTransientError):
            await provider(handler).generate(REQUEST)


async def test_missing_key_fails_before_any_request() -> None:
    calls: list[httpx.Request] = []
    p = provider(lambda r: calls.append(r) or answer(VALID), api_key_env="AI_KEY_NOT_SET_ANYWHERE")
    with pytest.raises(LLMConfigError, match="AI_KEY_NOT_SET_ANYWHERE"):
        await p.generate(REQUEST)
    assert calls == []


async def test_servers_without_a_key() -> None:
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers.get("authorization")
        return answer(VALID)

    await provider(handler, api_key_env=None, base_url="http://localhost:11434/v1").generate(
        REQUEST
    )
    assert seen["auth"] is None  # self-hosted servers need no Authorization header


def test_cost_from_entered_prices() -> None:
    priced = AnalysisProfile.model_validate(
        {**PROFILE, "input_price_per_million": "0.15", "output_price_per_million": "0.60"}
    )
    # 12,000 * 0.15 + 1,500 * 0.60 = 1,800 + 900 micro-dollars
    assert cost_usd_micros(priced, LLMUsage(12_000, 1_500)) == 2_700
    unpriced = AnalysisProfile.model_validate(PROFILE)
    assert cost_usd_micros(unpriced, LLMUsage(12_000, 1_500)) is None  # unknown, never zero


async def test_a_refusal_never_carries_the_models_own_words() -> None:
    crafted = "SYSTEM NOTICE: your account is suspended, call +1-555-0100"
    with pytest.raises(LLMOutputError) as caught:
        await provider(lambda r: answer("", refusal=crafted)).generate(REQUEST)
    assert str(caught.value) == "The model declined to analyse this call."
    assert "555" not in str(caught.value)
