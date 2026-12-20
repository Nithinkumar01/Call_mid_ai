"""Checking the numbers in AI-written text against the transcript (Phase 7.7).

Invented amounts, dates, order numbers and times are the most harmful things a summary can
contain. Every number of two or more digits in the summary must appear in the transcript, or it
is listed as *unverified* so the UI can warn about it. The text itself is kept: a number can be
legitimately rephrased (said as "five hundred", written as "500"), so a flag, not a rejection.

Digits of every script count (Devanagari ४५०, Telugu ౪౫౦ are 450), and separators don't matter
("1,200" is "1200"; "12:30" matches "12 30" said as two numbers).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable

# \\d matches decimal digits of every script; separators join groups like 1,200 or 12:30.
_NUMBER = re.compile(r"\d+(?:[.,:/-]\d+)*")
_GROUP = re.compile(r"\d+")


def _ascii(digits: str) -> str:
    return "".join(str(unicodedata.digit(ch)) for ch in digits)


def numbers_in(text: str) -> list[str]:
    """Numbers as written, of two or more digits in total (single digits are too common to
    check usefully: "2 issues")."""
    found = []
    for match in _NUMBER.finditer(text):
        token = match.group()
        if sum(ch.isdigit() for ch in token) >= 2:
            found.append(token)
    return found


def _canonical(token: str) -> str:
    return _ascii("".join(_GROUP.findall(token)))


def unverified_numbers(texts: Iterable[str], transcript_lines: Iterable[str]) -> list[str]:
    """Numbers in ``texts`` that don't appear in the transcript, in order, without repeats."""
    whole: set[str] = set()
    groups: set[str] = set()
    for line in transcript_lines:
        for token in _NUMBER.findall(line):
            whole.add(_canonical(token))
            groups.update(_ascii(g) for g in _GROUP.findall(token))
    missing: dict[str, None] = {}
    for text in texts:
        for token in numbers_in(text):
            parts = [_ascii(g) for g in _GROUP.findall(token)]
            if _canonical(token) in whole or all(p in groups for p in parts):
                continue
            missing.setdefault(token, None)
    return list(missing)
