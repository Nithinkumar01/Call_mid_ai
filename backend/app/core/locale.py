"""Languages and time zones accepted by the platform."""

from __future__ import annotations

from functools import cache
from zoneinfo import available_timezones

# Languages the platform targets (India first). Transcription support per language depends on
# the STT provider chosen in Phase 6; this list only governs what organizations can configure.
SUPPORTED_LANGUAGES: dict[str, str] = {
    "en": "English",
    "hi": "Hindi",
    "te": "Telugu",
    "ta": "Tamil",
    "kn": "Kannada",
    "ml": "Malayalam",
    "mr": "Marathi",
    "bn": "Bengali",
    "gu": "Gujarati",
    "pa": "Punjabi",
    "or": "Odia",
    "ur": "Urdu",
}


@cache
def _timezones() -> frozenset[str]:
    return frozenset(available_timezones())


def check_timezone(value: str) -> str:
    if value not in _timezones():
        raise ValueError("must be an IANA time zone such as Asia/Kolkata")
    return value


def check_language(value: str) -> str:
    if value not in SUPPORTED_LANGUAGES:
        raise ValueError(f"unsupported language {value!r}")
    return value


def check_languages(values: list[str]) -> list[str]:
    for value in values:
        check_language(value)
    return list(dict.fromkeys(values))  # de-duplicate, keep order
