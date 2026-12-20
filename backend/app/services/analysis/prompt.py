"""The analysis prompt (versioned, AI-12).

Change ``PROMPT_VERSION`` whenever the instructions or the schema change: every stored insight
records the version that produced it, so results stay reproducible and comparable.
"""

from __future__ import annotations

import json

from app.integrations.llm.base import LLMRequest
from app.services.analysis.schema import analysis_schema
from app.services.analysis.transcript import PreparedTranscript, estimate_tokens

PROMPT_VERSION = "2026-12-v5"  # 7.5 sentiment; 7.6 intent; 7.7 summary; 7.8 outcome; 7.9 agent

ROLE = """\
You are a quality analyst for a customer contact centre. You read one call transcript and
return a structured assessment as JSON. Base every judgement only on what was said in the
transcript; never invent facts. If the transcript doesn't show something, say so in the
rationale rather than guessing. Lines may be in English, Hindi, Telugu or a mix; write your own
text (rationales) in English, but copy quotes exactly in the language they were spoken."""

SENTIMENT = """\
Sentiment (the "sentiment" field) is about the CUSTOMER, not the agent:
- overall: positive, neutral, negative, or mixed (clearly both).
- score: a number from -1 (very negative) to 1 (very positive); 0 is neutral. A positive
  overall needs a score of 0 or more, a negative overall a score of 0 or less.
- start and end: the customer's sentiment in the first and last part of the call.
- trend: improved, worsened or unchanged from start to end.
- evidence: up to 5 customer lines that show the sentiment. Give each line's S number and copy
  a short part of it exactly. Use only lines spoken by the customer. Give an empty list if no
  customer line shows the sentiment clearly."""

INTENT = """\
Intent (the "intent" field) is why the CUSTOMER called:
- primary: the main reason, chosen from this list: {intents}. If none fits, use "other" and
  describe the reason in a few words in other_description; otherwise leave other_description "".
- secondary: up to 3 other reasons from the same list (not the primary one); often empty.
- confidence: high if the customer states the reason clearly, low if you are inferring it.
- topics: up to 5 short subjects discussed (for example "late delivery", "refund").
- keywords: up to 10 important words or names (products, plans, places), as said in the call.
- evidence: up to 3 customer lines that show the reason for the call, quoted exactly."""

SUMMARY = """\
Summary (the "summary" field) describes what happened on the call, in English:
- short: one or two sentences someone can read in the call list.
- detailed: a fuller, neutral account: the customer's problem, what the agent did, and how the
  call ended. Write it as a third person account ("The customer...", "The agent...").
- key_points: up to 5 main things that happened, each with the S numbers of up to 3 lines it
  comes from.
Only state what the transcript shows. Never add names, amounts, dates, order numbers or other
details that were not said; write numbers exactly as they were said."""

OUTCOME = """\
Outcome (the "outcome" field) is how the call ended and what happens next:
- resolution: resolved (the customer's issue was fixed on this call), partially_resolved,
  unresolved, or unknown (the transcript doesn't show it); resolution_rationale says why.
- follow_up_required: true if anything still has to be done after the call.
- action_items: each thing that must be done, who must do it (agent, customer, company for
  another team, or unknown), when only if a time was said (else ""), and the S numbers of up to
  3 lines it comes from. Only actions that were agreed or promised on the call.
- escalation: kind is none, requested (the customer asked for a manager or a complaint to be
  raised), occurred (the agent transferred or escalated), or both; reason says why (else "");
  evidence quotes up to 3 lines (agent or customer) that show it.
- issues: each complaint (about a problem) or objection (to an offer or answer) the CUSTOMER
  raised, with 1-2 customer lines quoted exactly. Leave the list empty if there were none."""

AGENT = """\
Agent (the "agent" field) describes how the AGENT came across. It is feedback, not a score:
- tone: professional, friendly, neutral, rushed, impatient or rude; tone_rationale says why.
- empathy: shown, not_shown, or not_needed (nothing called for it).
- clarity: clear, mixed or unclear.
- strengths and improvements: up to 3 each, each with 1-2 AGENT lines quoted exactly. Only
  include what the transcript clearly shows; empty lists are fine."""

SCHEMA_NAME = "call_analysis"


def intent_instructions(intents: list[str]) -> str:
    return INTENT.format(intents=", ".join(f'"{i}"' for i in intents))


def system_prompt(rules: str, intents: list[str]) -> str:
    sections = [SENTIMENT, intent_instructions(intents), SUMMARY, OUTCOME, AGENT]
    return "\n\n".join([ROLE, rules, *sections])


def instructions_tokens(intents: list[str]) -> int:
    """Estimated size of everything in the request except the transcript."""
    text = ROLE + SENTIMENT + intent_instructions(intents) + SUMMARY + OUTCOME + AGENT
    return estimate_tokens(text) + estimate_tokens(json.dumps(analysis_schema(intents)))


def build_request(transcript: PreparedTranscript, intents: list[str]) -> LLMRequest:
    return LLMRequest(
        system=system_prompt(transcript.rules, intents),
        user=f"Analyse this call.\n\n{transcript.block}",
        schema=analysis_schema(intents),
        schema_name=SCHEMA_NAME,
    )


REPAIR = """\
Your previous answer could not be used because of these problems:
{errors}

Your previous answer was:
{previous}

Answer again with the complete corrected JSON object, following every instruction above."""


def repair_request(request: LLMRequest, previous: str, errors: list[str]) -> LLMRequest:
    """The same request plus what was wrong with the last answer (the one repair attempt)."""
    note = REPAIR.format(
        errors="\n".join(f"- {e}" for e in errors[:20]) or "- the answer was not valid JSON",
        previous=previous[:6000] or "(empty)",
    )
    return LLMRequest(
        system=request.system,
        user=f"{request.user}\n\n{note}",
        schema=request.schema,
        schema_name=request.schema_name,
    )
