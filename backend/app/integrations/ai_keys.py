"""API keys for AI providers (speech-to-text and analysis models).

Keys live only in the server environment (or the ``.env`` file in development), in variables
named ``AI_KEY_<NAME>``. Model profiles name the variable; this module is the only place that
reads a value, and it refuses any other variable name, so a profile can never make the server
send another secret (a database password, the signing key) to a provider.
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import dotenv_values

PREFIX = "AI_KEY_"
_ENV_FILES = (Path(".env"), Path("../.env"))


def key_value(name: str) -> str | None:
    """The value of ``name`` if it is an ``AI_KEY_*`` variable that is set, else ``None``."""
    if not name.startswith(PREFIX):
        return None
    value = os.environ.get(name)
    if value:
        return value
    for path in _ENV_FILES:
        if path.is_file():
            found = dotenv_values(path).get(name)
            if found:
                return found
    return None


def ai_key_names() -> list[str]:
    """Names of the ``AI_KEY_*`` variables that are set. Never their values."""
    names = {k for k in os.environ if k.startswith(PREFIX)}
    for path in _ENV_FILES:
        if path.is_file():
            names |= {k for k, v in dotenv_values(path).items() if k.startswith(PREFIX) and v}
    return sorted(n for n in names if key_value(n))
