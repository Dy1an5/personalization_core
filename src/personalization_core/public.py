"""Stable imports for independently distributed domain adapters.

Adapters must depend on this module instead of Core implementation packages.  The
module intentionally contains only generic domain contracts and the embedded
facade; platform-specific concepts belong in the adapter package.
"""

from .application.dto import (
    EventIngestionInput,
    EventIngestionResult,
    EventIngestionStatus,
    FeatureProcessingResult,
    JobAccepted,
    JobStatusView,
    MemoryCreateInput,
)
from .application.online_evaluation_service import OnlineFeedbackSummary
from .domain.context import (
    Candidate,
    CandidateSet,
    ContextAnalysisInput,
    ContextBuildMetadata,
    ContextBundle,
    ContextConflict,
    ContextConstraint,
    ContextInputSummary,
    ContextInterest,
    ContextInterestHorizon,
    ContextItemSource,
    ContextPreference,
    ContextProvenance,
    ContextRequest,
    ContextSection,
    ContextSectionCounts,
    ContextSource,
    ContextSourceSummary,
    ContextTruncation,
    ContextTruncationReason,
    MemorySearchHit,
    context_request_digest,
)
from .domain.entities import Entity, EntityCreate
from .domain.enums import (
    EvidenceSourceType,
    FeedbackKind,
    MemoryKind,
    Polarity,
    TraceStatus,
)
from .domain.events import Event, EventCreate
from .domain.evidence import Evidence, EvidenceCreate
from .domain.features import FeatureObservationDraft, FeatureState
from .domain.feedback import FeedbackEventPayload
from .domain.identifiers import (
    EntityRef,
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from .domain.jobs import JobKind, JobStatus, ProcessingRun
from .domain.memory import PreferenceTarget
from .domain.profile import ProfileCandidate, ProfileDiff, ProfileSnapshot
from .domain.traces import ContextUsageTrace, ProviderExecutionTrace
from .domain.types import JsonValue, UtcDatetime
from .plugins.contracts import FeatureAggregator, FeatureExtractor
from .plugins.registry import FeatureExtractorRegistry
from .ports.input_adapter import GenericEventAdapter
from .ports.token_budget import TokenBudgetEstimator
from .sdk.async_client import (
    ContextOperations,
    EventOperations,
    FeatureOperations,
    FeedbackOperations,
    JobOperations,
    MemoryOperations,
    PersonalizationEngine,
    ProfileOperations,
    SubjectOperations,
    TraceOperations,
    from_components,
)

PUBLIC_API_VERSION = "0.4.0"

__all__ = [
    "ContextOperations",
    "ContextBundle",
    "Candidate",
    "CandidateSet",
    "ContextAnalysisInput",
    "ContextBuildMetadata",
    "ContextConflict",
    "ContextConstraint",
    "ContextInputSummary",
    "ContextInterest",
    "ContextInterestHorizon",
    "ContextItemSource",
    "ContextPreference",
    "ContextProvenance",
    "ContextRequest",
    "ContextSection",
    "ContextSectionCounts",
    "ContextSource",
    "ContextSourceSummary",
    "ContextTruncation",
    "ContextTruncationReason",
    "MemorySearchHit",
    "TokenBudgetEstimator",
    "Entity",
    "EntityCreate",
    "EntityRef",
    "Event",
    "EventCreate",
    "EventIngestionInput",
    "EventIngestionResult",
    "EventIngestionStatus",
    "EventOperations",
    "Evidence",
    "EvidenceCreate",
    "EvidenceSourceType",
    "FeatureAggregator",
    "FeatureExtractor",
    "FeatureExtractorRegistry",
    "FeatureObservationDraft",
    "FeatureOperations",
    "FeatureProcessingResult",
    "FeatureState",
    "GenericEventAdapter",
    "JobAccepted",
    "JobKind",
    "JobOperations",
    "JobStatus",
    "JobStatusView",
    "JsonValue",
    "MemoryOperations",
    "MemoryCreateInput",
    "MemoryKind",
    "Namespace",
    "PersonalizationEngine",
    "Polarity",
    "PreferenceTarget",
    "ProfileCandidate",
    "ProfileDiff",
    "ProfileSnapshot",
    "PUBLIC_API_VERSION",
    "ProcessingRun",
    "ProfileOperations",
    "SubjectId",
    "SubjectOperations",
    "SubjectRef",
    "TenantId",
    "UtcDatetime",
    "context_request_digest",
    "from_components",
    "ContextUsageTrace",
    "FeedbackEventPayload",
    "FeedbackKind",
    "FeedbackOperations",
    "OnlineFeedbackSummary",
    "ProviderExecutionTrace",
    "TraceOperations",
    "TraceStatus",
]

# This tuple is intentionally derived once from the frozen ``__all__`` list.
# It gives release tooling a data-only export snapshot without making internal
# modules part of the adapter contract.
PUBLIC_API_EXPORTS = tuple(__all__)
