"""Any OpenAI-compatible ``POST {base_url}/audio/transcriptions`` API.

The same request shape is served by OpenAI, the Hugging Face router and self-hosted Whisper
servers, so one adapter covers all of them; the profile says which response format the model
returns and whether it separates speakers.
"""

from __future__ import annotations

import json
import logging
import math
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from app.integrations.stt.base import (
    STTConfigError,
    STTPermanentError,
    STTRequest,
    STTResult,
    STTSegment,
    STTTransientError,
    resolve_key,
)
from app.schemas.ai import TranscriptionProfile

logger = logging.getLogger(__name__)

# Whisper-style responses name the language in full; segments cite ISO 639-1 codes.
_LANGUAGE_NAMES = {
    "english": "en",
    "hindi": "hi",
    "telugu": "te",
    "tamil": "ta",
    "kannada": "kn",
    "malayalam": "ml",
    "marathi": "mr",
    "bengali": "bn",
    "gujarati": "gu",
    "punjabi": "pa",
    "odia": "or",
    "oriya": "or",
    "urdu": "ur",
}


def _dec(value: object) -> Decimal | None:
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return number if number.is_finite() else None


def _language(value: object) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    code = value.strip().lower()
    return _LANGUAGE_NAMES.get(code, code[:16])


def parse_transcription(payload: dict[str, Any]) -> STTResult:
    """Accepts diarized_json, verbose_json, plain json, and Hugging Face ``chunks``."""
    segments: list[STTSegment] = []
    for raw in payload.get("segments") or []:
        start, end = _dec(raw.get("start")), _dec(raw.get("end"))
        text = str(raw.get("text") or "").strip()
        if start is None or end is None or not text:
            continue
        confidence = None
        if raw.get("avg_logprob") is not None:  # whisper: log-probability → 0..1
            logprob = _dec(raw["avg_logprob"])
            if logprob is not None:
                confidence = min(
                    max(Decimal(str(math.exp(float(logprob)))), Decimal(0)), Decimal(1)
                )
        speaker = raw.get("speaker")
        segments.append(
            STTSegment(
                start=max(start, Decimal(0)),
                end=max(end, start),
                text=text,
                speaker=str(speaker)[:32] if speaker not in (None, "") else None,
                confidence=confidence.quantize(Decimal("0.0001"))
                if confidence is not None
                else None,
            )
        )
    if not segments:
        for raw in payload.get("chunks") or []:  # Hugging Face ASR output
            stamp = raw.get("timestamp") or [None, None]
            start, end = _dec(stamp[0]), _dec(stamp[1] if len(stamp) > 1 else None)
            text = str(raw.get("text") or "").strip()
            if start is not None and text:
                segments.append(STTSegment(start, end if end is not None else start, text))
    languages = payload.get("languages")
    language = _language(payload.get("language"))
    if language is None and isinstance(languages, list) and languages:
        first = languages[0]
        language = _language(first.get("code") if isinstance(first, dict) else first)
    text = str(payload.get("text") or "").strip() or " ".join(s.text for s in segments)
    return STTResult(
        text=text, segments=segments, language=language, duration=_dec(payload.get("duration"))
    )


def _error_message(response: httpx.Response) -> str:
    try:
        body = response.json()
        message = (
            body.get("error", {}).get("message")
            if isinstance(body.get("error"), dict)
            else body.get("error")
        )
        message = message or body.get("message") or body.get("detail")
    except (ValueError, AttributeError):
        message = None
    text = str(message or response.reason_phrase or "error")
    return text[:300]


class OpenAICompatibleProvider:
    is_test = False

    def __init__(
        self, profile: TranscriptionProfile, client: httpx.AsyncClient | None = None
    ) -> None:
        self.profile = profile
        self.name = "openai_compatible"
        self.model = profile.model
        self._client = client

    def _form(self, request: STTRequest) -> dict[str, str | list[str]]:
        p = self.profile
        form: dict[str, str | list[str]] = {"model": p.model, "response_format": p.response_format}
        if request.language_hint and p.language_param == "language":
            form["language"] = request.language_hint
        elif request.language_hint and p.language_param == "languages":
            form["languages[]"] = [request.language_hint]
        if p.response_format == "verbose_json":
            form["timestamp_granularities[]"] = ["segment"]
        form.update(p.extra_params)
        return form

    async def transcribe(self, request: STTRequest) -> STTResult:
        p = self.profile
        key = resolve_key(p)
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        url = p.base_url.rstrip("/") + "/audio/transcriptions"
        client = self._client or httpx.AsyncClient(timeout=p.timeout_seconds)
        try:
            with request.path.open("rb") as audio:
                response = await client.post(
                    url,
                    headers=headers,
                    data=self._form(request),
                    files={"file": (request.path.name, audio, request.content_type)},
                    timeout=p.timeout_seconds,
                )
        except httpx.TimeoutException as exc:
            raise STTTransientError("The transcription service timed out") from exc
        except httpx.TransportError as exc:
            raise STTTransientError(
                f"Couldn't reach the transcription service ({type(exc).__name__})"
            ) from exc
        finally:
            if self._client is None:
                await client.aclose()

        status = response.status_code
        if status in (401, 403):
            raise STTConfigError(f"The transcription service rejected the API key ({status}).")
        if status == 404:
            raise STTConfigError(f"Model or URL not found ({_error_message(response)}).")
        if status in (408, 409, 425, 429) or status >= 500:
            raise STTTransientError(f"Transcription service busy or failing ({status}).")
        if status >= 400:
            detail = _error_message(response)
            raise STTPermanentError(
                f"The transcription service refused the audio ({status}: {detail})."
            )
        try:
            payload = response.json()
        except (ValueError, json.JSONDecodeError):
            payload = {"text": response.text}
        if not isinstance(payload, dict):
            raise STTPermanentError("The transcription service returned an unexpected response.")
        return parse_transcription(payload)
