"""Enumerations stored as varchar + CHECK constraint."""

from __future__ import annotations

from enum import StrEnum


class OrganizationStatus(StrEnum):
    TRIAL = "trial"
    ACTIVE = "active"
    PAST_DUE = "past_due"
    SUSPENDED = "suspended"
    CANCELLED = "cancelled"


class TeamMemberRole(StrEnum):
    AGENT = "agent"
    SUPERVISOR = "supervisor"


class Industry(StrEnum):
    BPO = "bpo"
    CUSTOMER_SUPPORT = "customer_support"
    HEALTHCARE = "healthcare"
    EDUCATION = "education"
    BANKING_FINANCE = "banking_finance"
    REAL_ESTATE = "real_estate"
    OTHER = "other"


class SubscriptionStatus(StrEnum):
    TRIALING = "trialing"
    ACTIVE = "active"
    PAST_DUE = "past_due"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


class UserStatus(StrEnum):
    INVITED = "invited"
    ACTIVE = "active"
    DISABLED = "disabled"


class CallStatus(StrEnum):
    """Lifecycle of a call (REC-05). Phase 5 drives a call up to ``queued``."""

    UPLOADING = "uploading"  # upload links issued; waiting for the browser
    UPLOADED = "uploaded"  # object stored, size and signature checked; validation pending
    QUEUED = "queued"  # audio validated by ffprobe; waiting for transcription (Phase 6)
    TRANSCRIBING = "transcribing"
    TRANSCRIBED = "transcribed"  # transcript ready; waiting for AI analysis (Phase 7)
    ANALYZING = "analyzing"
    ANALYZED = "analyzed"  # AI insights ready; waiting for QA evaluation (Phase 8)
    EVALUATING = "evaluating"
    COMPLETED = "completed"
    FAILED = "failed"


class CallDirection(StrEnum):
    INBOUND = "inbound"
    OUTBOUND = "outbound"


class CallSource(StrEnum):
    UPLOAD = "upload"
    API = "api"  # REC-09, after the pilot


class RecordingStatus(StrEnum):
    PENDING = "pending"  # waiting for the upload
    UPLOADED = "uploaded"  # object present; not yet probed
    VERIFIED = "verified"  # probed and hashed; playable
    REJECTED = "rejected"  # failed validation; object deleted
    PURGED = "purged"  # audio deleted (retention or call deletion); metadata kept


class JobStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class JobKind(StrEnum):
    VALIDATE_RECORDING = "validate_recording"
    TRANSCRIBE_CALL = "transcribe_call"
    ANALYZE_CALL = "analyze_call"
    EVALUATE_CALL = "evaluate_call"


class SpeakerRole(StrEnum):
    AGENT = "agent"
    CUSTOMER = "customer"
    UNKNOWN = "unknown"


class SpeakerSource(StrEnum):
    """How speaker roles were decided, so the UI can say how much to trust them (STT-06)."""

    CHANNEL = "channel"  # stereo recording: one channel per party (most reliable)
    PROVIDER = "provider"  # the model separated speakers; roles assigned by heuristic
    NONE = "none"  # single speaker stream, no separation available


class CustomerSentiment(StrEnum):
    POSITIVE = "positive"
    NEUTRAL = "neutral"
    NEGATIVE = "negative"
    MIXED = "mixed"


class ResolutionStatus(StrEnum):
    """AI-07."""

    RESOLVED = "resolved"
    UNRESOLVED = "unresolved"
    PARTIALLY_RESOLVED = "partially_resolved"
    UNKNOWN = "unknown"


class TemplateStatus(StrEnum):
    ACTIVE = "active"
    ARCHIVED = "archived"


class EvaluationStatus(StrEnum):
    AI_PENDING = "ai_pending"
    AI_COMPLETED = "ai_completed"  # scored by AI; not yet reviewed
    IN_REVIEW = "in_review"  # a reviewer has changed something
    FINALIZED = "finalized"
    FAILED = "failed"


class CriterionResult(StrEnum):
    MET = "met"
    PARTIALLY_MET = "partially_met"
    NOT_MET = "not_met"
    NOT_APPLICABLE = "na"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"


class CorrectionAction(StrEnum):
    OVERRIDE = "override"
    FINALIZE = "finalize"
    REOPEN = "reopen"


class NotificationType(StrEnum):
    """In-app notification events (NOT-03)."""

    CALL_PROCESSED = "call_processed"
    CALL_FAILED = "call_failed"
    LOW_QA_SCORE = "low_qa_score"
    ESCALATION = "escalation"
    USAGE_LIMIT = "usage_limit"
    TRIAL_ENDING = "trial_ending"


class EmailStatus(StrEnum):
    NONE = "none"  # in-app only
    PENDING = "pending"  # waiting for the delivery sweep
    SENT = "sent"
    FAILED = "failed"


def check_in(column: str, enum: type[StrEnum]) -> str:
    """SQL CHECK expression restricting ``column`` to the enum's values."""
    values = ", ".join(f"'{member.value}'" for member in enum)
    return f"{column} IN ({values})"


class UsageKind(StrEnum):
    """What a usage record measures (BIL-03)."""

    TRANSCRIPTION = "transcription"  # quantity: audio seconds
    ANALYSIS = "analysis"  # quantity: LLM tokens (input + output)
    EVALUATION = "evaluation"  # quantity: LLM tokens (input + output)
