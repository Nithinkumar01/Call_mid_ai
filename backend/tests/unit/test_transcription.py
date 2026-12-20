"""Module 6 logic: profile validation, response parsing, speaker roles, chunking, keys, and the
OpenAI-compatible adapter's HTTP contract (checked with a stub transport, no network)."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from app.integrations.media.audio import chunk_seconds
from app.integrations.stt.base import (
    STTConfigError,
    STTPermanentError,
    STTRequest,
    STTSegment,
    STTTransientError,
    ai_key_names,
    resolve_key,
)
from app.integrations.stt.openai_compatible import OpenAICompatibleProvider, parse_transcription
from app.integrations.stt.registry import build_provider
from app.schemas.ai import TranscriptionProfile, TranscriptionSettings
from app.services.transcription import assign_roles

OPENAI = {
    "name": "openai-diarize",
    "label": "OpenAI diarize",
    "base_url": "https://api.openai.com/v1",
    "model": "gpt-4o-transcribe-diarize",
    "api_key_env": "AI_KEY_OPENAI",
    "response_format": "diarized_json",
    "supports_speakers": True,
    "extra_params": {"chunking_strategy": "auto"},
}


# --- profiles ---------------------------------------------------------------------------------


def test_valid_profiles() -> None:
    profile = TranscriptionProfile.model_validate(OPENAI)
    assert profile.max_upload_mb == 25
    TranscriptionProfile.model_validate({"name": "dev", "label": "Test", "provider": "test"})


@pytest.mark.parametrize(
    "bad",
    [
        {"api_key_env": "DB_OWNER_PASSWORD"},  # must never be able to send other secrets
        {"api_key_env": "SECRET_KEY"},
        {"api_key_env": "ai_key_lower"},
        {"base_url": "ftp://example.com"},
        {"base_url": "https://user:pw@api.example.com/v1"},
        {"base_url": "https://api.example.com/v1?x=1"},
        {"base_url": ""},
        {"model": ""},
        {"extra_params": {"model": "other"}},  # reserved fields can't be overridden
        {"extra_params": {"file": "x"}},
        {"extra_params": {"Bad-Key": "x"}},
        {"supports_speakers": False},  # diarized_json implies speakers
        {"name": "Has Spaces"},
        {"unknown_field": 1},
    ],
)
def test_invalid_profiles(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        TranscriptionProfile.model_validate({**OPENAI, **bad})


def test_settings_require_unique_names_and_a_real_active_profile() -> None:
    p = TranscriptionProfile.model_validate(OPENAI)
    with pytest.raises(ValidationError):
        TranscriptionSettings(profiles=[p, p])
    with pytest.raises(ValidationError):
        TranscriptionSettings(profiles=[p], active_profile="missing")
    settings = TranscriptionSettings(profiles=[p], active_profile=p.name)
    assert settings.active() == p
    assert TranscriptionSettings().active() is None


def test_test_provider_only_in_development() -> None:
    profile = TranscriptionProfile.model_validate({"name": "dev", "label": "T", "provider": "test"})
    assert build_provider(profile, environment="test").is_test
    with pytest.raises(STTConfigError):
        build_provider(profile, environment="production")


# --- keys ----------------------------------------------------------------------------------


def test_only_ai_key_variables_can_be_read(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AI_KEY_UNITTEST", "sk-test-value")
    monkeypatch.setenv("NOT_AN_AI_KEY", "nope")
    assert "AI_KEY_UNITTEST" in ai_key_names()
    assert "NOT_AN_AI_KEY" not in ai_key_names()
    profile = TranscriptionProfile.model_validate({**OPENAI, "api_key_env": "AI_KEY_UNITTEST"})
    assert resolve_key(profile) == "sk-test-value"
    missing = TranscriptionProfile.model_validate({**OPENAI, "api_key_env": "AI_KEY_ABSENT_X"})
    with pytest.raises(STTConfigError, match="AI_KEY_ABSENT_X"):
        resolve_key(missing)


# --- parsing ---------------------------------------------------------------------------------


def test_parse_diarized_json() -> None:
    result = parse_transcription(
        {
            "task": "transcribe",
            "duration": 12.5,
            "text": "Hello. Hi.",
            "segments": [
                {
                    "type": "transcript.text.segment",
                    "id": "s1",
                    "start": 0.0,
                    "end": 2.1,
                    "text": "Hello.",
                    "speaker": "A",
                },
                {
                    "type": "transcript.text.segment",
                    "id": "s2",
                    "start": 2.1,
                    "end": 4.0,
                    "text": " Hi. ",
                    "speaker": "B",
                },
                {"start": 4.0, "end": 5.0, "text": ""},  # empty segments are dropped
            ],
        }
    )
    assert [(s.start, s.end, s.text, s.speaker) for s in result.segments] == [
        (Decimal("0.0"), Decimal("2.1"), "Hello.", "A"),
        (Decimal("2.1"), Decimal("4.0"), "Hi.", "B"),
    ]
    assert result.duration == Decimal("12.5")


def test_parse_verbose_json_language_and_confidence() -> None:
    result = parse_transcription(
        {
            "language": "telugu",
            "duration": 3,
            "text": "నమస్కారం",
            "segments": [{"start": 0, "end": 3, "text": "నమస్కారం", "avg_logprob": -0.1}],
        }
    )
    assert result.language == "te"
    assert result.segments[0].confidence == Decimal("0.9048")


def test_parse_plain_json_and_hugging_face_chunks() -> None:
    plain = parse_transcription({"text": "Only text", "languages": [{"code": "hi"}]})
    assert (plain.text, plain.segments, plain.language) == ("Only text", [], "hi")
    hf = parse_transcription({"text": "a b", "chunks": [{"text": "a", "timestamp": [0.0, 1.5]}]})
    assert hf.segments[0].end == Decimal("1.5")


# --- speaker roles ---------------------------------------------------------------------------


def seg(start: str, speaker: str | None = None) -> STTSegment:
    return STTSegment(Decimal(start), Decimal(start) + 1, "x", speaker)


def test_roles_from_stereo_channels() -> None:
    segments = [(Decimal(0), seg("0"), 0), (Decimal(0), seg("1"), 1)]
    roles, source = assign_roles(
        segments, split_channels=True, agent_channel=1, provider_speakers=True
    )
    assert roles == ["customer", "agent"]
    assert source == "channel"


def test_roles_from_provider_speakers_are_per_chunk() -> None:
    segments = [
        (Decimal(0), seg("0", "A"), None),
        (Decimal(0), seg("1", "B"), None),
        (Decimal(60), seg("0", "B"), None),  # next chunk: its first speaker is the agent again
        (Decimal(60), seg("1", "A"), None),
    ]
    roles, source = assign_roles(
        segments, split_channels=False, agent_channel=0, provider_speakers=True
    )
    assert roles == ["agent", "customer", "agent", "customer"]
    assert source == "provider"


def test_roles_unknown_without_separation() -> None:
    segments = [(Decimal(0), seg("0"), None)]
    roles, source = assign_roles(
        segments, split_channels=False, agent_channel=0, provider_speakers=False
    )
    assert (roles, source) == (["unknown"], "none")


def test_chunks_fit_the_upload_limit() -> None:
    assert chunk_seconds(25, 20) == 1200  # 20 min of 32 kbps MP3 ≈ 4.8 MB < 25 MB
    assert chunk_seconds(1, 20) == 235  # 1 MB → ~4 min
    assert chunk_seconds(1, 1) == 60


# --- adapter HTTP contract -------------------------------------------------------------------


def _provider(handler: Any, **overrides: Any) -> OpenAICompatibleProvider:
    profile = TranscriptionProfile.model_validate({**OPENAI, **overrides})
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return OpenAICompatibleProvider(profile, client)


@pytest.fixture
def audio(tmp_path: Path) -> STTRequest:
    path = tmp_path / "chunk.mp3"
    path.write_bytes(b"ID3fake-mp3-bytes")
    return STTRequest(path, "audio/mpeg", Decimal(5), language_hint="te")


async def test_request_shape(audio: STTRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AI_KEY_OPENAI", "sk-contract")
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        seen["body"] = request.content.decode("latin-1")
        return httpx.Response(200, json={"text": "ok", "segments": []})

    result = await _provider(handler).transcribe(audio)
    assert result.text == "ok"
    assert seen["url"] == "https://api.openai.com/v1/audio/transcriptions"
    assert seen["auth"] == "Bearer sk-contract"
    body = seen["body"]
    for field, value in (
        ("model", "gpt-4o-transcribe-diarize"),
        ("response_format", "diarized_json"),
        ("language", "te"),
        ("chunking_strategy", "auto"),
    ):
        assert f'name="{field}"\r\n\r\n{value}' in body
    assert 'filename="chunk.mp3"' in body
    assert "ID3fake-mp3-bytes" in body


async def test_languages_array_and_verbose_granularity(
    audio: STTRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AI_KEY_OPENAI", "sk")
    bodies: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(request.content.decode("latin-1"))
        return httpx.Response(200, json={"text": ""})

    await _provider(
        handler,
        response_format="json",
        supports_speakers=False,
        language_param="languages",
        extra_params={},
    ).transcribe(audio)
    await _provider(
        handler, response_format="verbose_json", supports_speakers=False, extra_params={}
    ).transcribe(audio)
    assert 'name="languages[]"\r\n\r\nte' in bodies[0]
    assert 'name="timestamp_granularities[]"\r\n\r\nsegment' in bodies[1]


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (401, STTConfigError),
        (403, STTConfigError),
        (404, STTConfigError),
        (429, STTTransientError),
        (500, STTTransientError),
        (503, STTTransientError),
        (400, STTPermanentError),
        (413, STTPermanentError),
    ],
)
async def test_status_codes_map_to_retryable_or_not(
    audio: STTRequest, monkeypatch: pytest.MonkeyPatch, status: int, error: type[Exception]
) -> None:
    monkeypatch.setenv("AI_KEY_OPENAI", "sk-must-not-leak")
    provider = _provider(lambda r: httpx.Response(status, json={"error": {"message": "nope"}}))
    with pytest.raises(error) as caught:
        await provider.transcribe(audio)
    assert "sk-must-not-leak" not in str(caught.value)
    assert not (
        issubclass(error, STTTransientError) and isinstance(caught.value, STTPermanentError)
    )


async def test_network_failures_are_transient(
    audio: STTRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AI_KEY_OPENAI", "sk")

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    for handler in (refuse, slow):
        with pytest.raises(STTTransientError):
            await _provider(handler).transcribe(audio)


async def test_missing_key_fails_before_any_request(audio: STTRequest) -> None:
    calls: list[httpx.Request] = []
    provider = _provider(
        lambda r: calls.append(r) or httpx.Response(200), api_key_env="AI_KEY_NOT_SET_ANYWHERE"
    )
    with pytest.raises(STTConfigError):
        await provider.transcribe(audio)
    assert calls == []
