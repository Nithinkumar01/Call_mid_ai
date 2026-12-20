"""Any OpenAI-compatible ``POST {base_url}/chat/completions`` API (OpenAI, the Hugging Face
router, self-hosted vLLM or Ollama servers).

The profile says how to ask for JSON: ``json_schema`` (strict schema, best), ``json_object``
(JSON mode), or ``none`` (instruction only, for servers without either). The answer is parsed
here; the analysis service validates it against its Pydantic model.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any

import httpx

from app.integrations.llm.base import (
    LLMConfigError,
    LLMOutputError,
    LLMPermanentError,
    LLMRequest,
    LLMResult,
    LLMTransientError,
    LLMUsage,
    resolve_key,
)
from app.schemas.ai import AnalysisProfile

_FENCE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL)


def _error_message(response: httpx.Response) -> str:
    try:
        body = response.json()
        error = body.get("error")
        message = error.get("message") if isinstance(error, dict) else error
        message = message or body.get("message") or body.get("detail")
    except (ValueError, AttributeError):
        message = None
    return str(message or response.reason_phrase or "error")[:300]


def parse_json_content(text: str) -> dict[str, Any]:
    """The JSON object in a model's answer; tolerates a ```json fence around it."""
    match = _FENCE.match(text)
    candidate = match.group(1) if match else text.strip()
    try:
        value = json.loads(candidate)
    except json.JSONDecodeError as exc:
        raise LLMOutputError("The model's answer isn't valid JSON.", text) from exc
    if not isinstance(value, dict):
        raise LLMOutputError("The model's answer isn't a JSON object.", text)
    return value


class OpenAICompatibleChatProvider:
    is_test = False

    def __init__(self, profile: AnalysisProfile, client: httpx.AsyncClient | None = None) -> None:
        self.profile = profile
        self.name = "openai_compatible"
        self.model = profile.model
        self._client = client

    def _body(self, request: LLMRequest) -> dict[str, Any]:
        p = self.profile
        system = request.system
        if p.structured_output == "none":
            # No JSON mode on this server: the schema goes into the instructions instead.
            system += "\n\nAnswer with one JSON object only, matching this JSON Schema:\n"
            system += json.dumps(request.schema, separators=(",", ":"))
        body: dict[str, Any] = {
            "model": p.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": request.user},
            ],
            "temperature": p.temperature,
            p.max_tokens_param: p.max_output_tokens,
        }
        if p.structured_output == "json_schema":
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": request.schema_name,
                    "schema": request.schema,
                    "strict": True,
                },
            }
        elif p.structured_output == "json_object":
            body["response_format"] = {"type": "json_object"}
        body.update(p.extra_params)
        return body

    async def generate(self, request: LLMRequest) -> LLMResult:
        p = self.profile
        key = resolve_key(p)
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        url = p.base_url.rstrip("/") + "/chat/completions"
        client = self._client or httpx.AsyncClient(timeout=p.timeout_seconds)
        started = time.monotonic()
        try:
            response = await client.post(
                url, headers=headers, json=self._body(request), timeout=p.timeout_seconds
            )
        except httpx.TimeoutException as exc:
            raise LLMTransientError("The analysis model timed out") from exc
        except httpx.TransportError as exc:
            raise LLMTransientError(
                f"Couldn't reach the analysis model ({type(exc).__name__})"
            ) from exc
        finally:
            if self._client is None:
                await client.aclose()
        latency_ms = int((time.monotonic() - started) * 1000)

        status = response.status_code
        if status in (401, 403):
            raise LLMConfigError(f"The analysis model rejected the API key ({status}).")
        if status == 404:
            raise LLMConfigError(f"Model or URL not found ({_error_message(response)}).")
        if status in (408, 409, 425, 429) or status >= 500:
            raise LLMTransientError(f"Analysis model busy or failing ({status}).")
        if status >= 400:
            detail = _error_message(response)
            raise LLMPermanentError(f"The analysis model refused the request ({status}: {detail}).")
        try:
            payload = response.json()
            choice = payload["choices"][0]
            message = choice.get("message") or {}
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMPermanentError("The analysis model returned an unexpected response.") from exc

        text = message.get("content") or ""
        reported = payload.get("usage") or {}
        usage = LLMUsage(
            input_tokens=int(reported.get("prompt_tokens") or 0),
            output_tokens=int(reported.get("completion_tokens") or 0),
        )
        # An unusable answer is still billed: every error below carries its usage.
        if message.get("refusal"):
            # A fixed message: the refusal's own text is model output, and a crafted transcript
            # could try to steer it into something shown to users.
            raise LLMOutputError("The model declined to analyse this call.", text, usage)
        if choice.get("finish_reason") == "length":
            raise LLMOutputError(
                "The model's answer was cut off (output token limit reached).", text, usage
            )
        try:
            content = parse_json_content(text)
        except LLMOutputError as exc:
            raise LLMOutputError(str(exc), text, usage) from exc
        return LLMResult(
            content=content,
            raw_text=text,
            usage=usage,
            model=str(payload.get("model") or p.model)[:128],
            latency_ms=latency_ms,
        )
