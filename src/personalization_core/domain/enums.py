from enum import StrEnum


class Polarity(StrEnum):
    POSITIVE = "positive"
    NEUTRAL = "neutral"
    NEGATIVE = "negative"
    UNKNOWN = "unknown"


class FeedbackKind(StrEnum):
    SHOWN = "shown"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    SKIPPED = "skipped"
    MODIFIED = "modified"
    CORRECTED = "corrected"


class FeedbackAssertion(StrEnum):
    SET = "set"
    CLEAR = "clear"
    AFFIRM = "affirm"
    NEGATE = "negate"


class TraceStatus(StrEnum):
    OK = "ok"
    ERROR = "error"
    SKIPPED = "skipped"


class ReplayMode(StrEnum):
    DRY_RUN = "dry_run"
    COMMIT_PROJECTION = "commit_projection"


class ReplayStage(StrEnum):
    FEATURE = "feature"
    PROFILE = "profile"
    CONTEXT = "context"


class ConfidenceAction(StrEnum):
    ACCEPT = "accept"
    SKIP = "skip"
    DEGRADE = "degrade"
    REQUEST_CONFIRMATION = "request_confirmation"
    RETRY_STRONGER_PROVIDER = "retry_stronger_provider"


class FeatureStateStatus(StrEnum):
    CANDIDATE = "candidate"
    ESTABLISHED = "established"
    EXPIRED = "expired"


class EvidenceSourceType(StrEnum):
    CONVERSATION = "conversation"
    EVENT = "event"
    USER = "user"
    SYSTEM = "system"
    IMPORT = "import"


class IdempotencyDecision(StrEnum):
    DIFFERENT_SCOPE = "different_scope"
    REPLAY = "replay"
    CONFLICT = "conflict"


class MemoryKind(StrEnum):
    PREFERENCE = "preference"
    CONSTRAINT = "constraint"
    GOAL = "goal"
    FACT = "fact"
    INSTRUCTION = "instruction"


class MemoryAuthority(StrEnum):
    EXPLICIT = "explicit"
    CONFIRMED = "confirmed"
    INFERRED = "inferred"


class MemoryScope(StrEnum):
    GLOBAL = "global"
    USE_CASE = "use_case"
    TOPIC = "topic"
    ENTITY = "entity"


class MemoryState(StrEnum):
    CANDIDATE = "candidate"
    ACTIVE = "active"
    SUPERSEDED = "superseded"
    EXPIRED = "expired"
    DELETED = "deleted"


class MemoryTransitionType(StrEnum):
    CONFIRM = "confirm"
    SUPERSEDE = "supersede"
    EXPIRE = "expire"
    DELETE = "delete"
    RESTORE = "restore"


class MemoryConflictType(StrEnum):
    SLOT = "slot"
    SEMANTIC = "semantic"
    TEMPORAL = "temporal"


class ResolutionType(StrEnum):
    EXPLICIT_ONLY = "explicit_only"
    BEHAVIOR_ONLY = "behavior_only"
    ALIGNED = "aligned"
    EXPLICIT_OVERRIDES_BEHAVIOR = "explicit_overrides_behavior"
    UNRESOLVED_CONFLICT = "unresolved_conflict"


class ProfileStatus(StrEnum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    STALE = "stale"
    EMPTY = "empty"
    FAILED = "failed"
