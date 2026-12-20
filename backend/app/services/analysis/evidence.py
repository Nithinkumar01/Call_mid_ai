"""Evidence verification (AI-11).

Every claim the model backs with evidence cites a transcript line (``segment``, the S number)
and a ``quote``. Before anything is stored or shown, each piece of evidence is checked:

1. the cited segment must exist;
2. the quote must appear in that segment's text (or run on into the next segment), after
   normalizing case, spacing, punctuation and Unicode form. Small slips inside words are
   tolerated (a typo, "bill" for "bills"): the quote's words must still match one unbroken run
   of the line's words, word for word. An added or missing word ("not") or a changed prefix or
   ending ("unhappy") breaks the match, so a quote whose meaning was changed never passes.

Evidence that fails is **dropped**, with the reason recorded. It is never silently accepted:
an insight whose only evidence was dropped is treated as unsupported by the analysis service.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher

from pydantic import BaseModel, Field

from app.services.analysis.transcript import SegmentLine

WORD_SIMILARITY = 0.8  # per word: tolerates typos and endings, not different words
MIN_QUOTE_CHARS = 3


class Evidence(BaseModel):
    """What the model returns for one piece of evidence."""

    segment: int = Field(ge=0, description="The S number of the transcript line")
    quote: str = Field(max_length=300, description="Words copied exactly from that line")


@dataclass(frozen=True, slots=True)
class CheckedEvidence:
    segment: int
    quote: str
    verified: bool
    reason: str | None  # why it was dropped
    speaker: str | None  # the cited line's speaker, when the segment exists
    start_ms: int | None


def normalize(text: str) -> str:
    """Case, spacing, Unicode form and punctuation (of every script) don't matter."""
    text = unicodedata.normalize("NFKC", text).casefold()
    text = "".join(" " if unicodedata.category(ch).startswith("P") else ch for ch in text)
    return " ".join(text.split())


def _same_word(a: str, b: str) -> bool:
    """The same word with at most a small slip ("bill"/"bills", "recieve"/"receive").

    Deliberately narrow: same first letter and length within one, so a prefix or ending that
    changes the meaning ("happy"/"unhappy", Telugu negative verb forms) never counts as a slip.
    """
    if a == b:
        return True
    return (
        a[:1] == b[:1]
        and abs(len(a) - len(b)) <= 1
        and SequenceMatcher(None, a, b).ratio() >= WORD_SIMILARITY
    )


def _word_run(quote: str, text: str) -> bool:
    """The quote's words match a contiguous run of the text's words, one to one."""
    q, t = quote.split(), text.split()
    n = len(q)
    return any(
        all(_same_word(a, b) for a, b in zip(q, t[i : i + n], strict=True))
        for i in range(len(t) - n + 1)
    )


def check_evidence(item: Evidence, segments: dict[int, SegmentLine]) -> CheckedEvidence:
    line = segments.get(item.segment)
    if line is None:
        return CheckedEvidence(item.segment, item.quote, False, "segment_not_found", None, None)
    quote = normalize(item.quote)
    if len(quote) < MIN_QUOTE_CHARS:
        return CheckedEvidence(
            item.segment, item.quote, False, "quote_too_short", line.speaker, line.start_ms
        )
    here = normalize(line.text)
    following = segments.get(item.segment + 1)
    spanning = f"{here} {normalize(following.text)}" if following else here
    verified = f" {quote} " in f" {spanning} " or _word_run(quote, spanning)
    return CheckedEvidence(
        item.segment,
        item.quote,
        verified,
        None if verified else "quote_not_in_segment",
        line.speaker,
        line.start_ms,
    )


def check_all(
    items: list[Evidence], segments: dict[int, SegmentLine]
) -> tuple[list[CheckedEvidence], list[CheckedEvidence]]:
    """(verified, dropped)."""
    checked = [check_evidence(item, segments) for item in items]
    return [c for c in checked if c.verified], [c for c in checked if not c.verified]
