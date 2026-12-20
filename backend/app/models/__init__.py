"""ORM models. Importing this package registers every model on ``Base.metadata``."""

from app.models.audit import AuditLog
from app.models.base import Base
from app.models.call import Call, ProcessingJob, Recording
from app.models.insight import AIInsight
from app.models.notification import Notification
from app.models.organization import Branch, Organization, Plan, Subscription
from app.models.qa import (
    Evaluation,
    EvaluationCorrection,
    EvaluationScore,
    QATemplate,
    QATemplateVersion,
)
from app.models.team import Team, TeamMembership
from app.models.transcript import PlatformSetting, Transcript, TranscriptSegment
from app.models.usage import UsageRecord
from app.models.user import (
    PasswordResetToken,
    Permission,
    Role,
    RolePermission,
    User,
    UserRole,
    UserSession,
)

__all__ = [
    "AIInsight",
    "AuditLog",
    "Base",
    "Branch",
    "Call",
    "Evaluation",
    "EvaluationCorrection",
    "EvaluationScore",
    "Notification",
    "Organization",
    "PasswordResetToken",
    "Permission",
    "Plan",
    "PlatformSetting",
    "ProcessingJob",
    "QATemplate",
    "QATemplateVersion",
    "Recording",
    "Role",
    "RolePermission",
    "Subscription",
    "Team",
    "TeamMembership",
    "Transcript",
    "TranscriptSegment",
    "UsageRecord",
    "User",
    "UserRole",
    "UserSession",
]
