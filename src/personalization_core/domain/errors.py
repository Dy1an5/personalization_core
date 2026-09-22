from enum import StrEnum
from typing import ClassVar

from .types import JsonValue

INPUT_MAPPING_ERROR_CODE = "INPUT_MAPPING_ERROR"


class ErrorCode(StrEnum):
    INVALID_ARGUMENT = "INVALID_ARGUMENT"
    SUBJECT_NOT_FOUND = "SUBJECT_NOT_FOUND"
    SUBJECT_DELETED = "SUBJECT_DELETED"
    ENTITY_NOT_FOUND = "ENTITY_NOT_FOUND"
    MEMORY_NOT_FOUND = "MEMORY_NOT_FOUND"
    JOB_NOT_FOUND = "JOB_NOT_FOUND"
    MEMORY_ERROR = "MEMORY_ERROR"
    MEMORY_PROTECTION_ERROR = "MEMORY_PROTECTION_ERROR"
    MEMORY_TRANSITION_ERROR = "MEMORY_TRANSITION_ERROR"
    REVISION_CONFLICT = "REVISION_CONFLICT"
    IDEMPOTENCY_CONFLICT = "IDEMPOTENCY_CONFLICT"
    TENANT_SCOPE_VIOLATION = "TENANT_SCOPE_VIOLATION"
    PROVIDER_TIMEOUT = "PROVIDER_TIMEOUT"
    PROVIDER_NETWORK_ERROR = "PROVIDER_NETWORK_ERROR"
    PROVIDER_INVALID_RESPONSE = "PROVIDER_INVALID_RESPONSE"
    PROCESSING_FAILED = "PROCESSING_FAILED"
    PURGE_CONFIRMATION_REQUIRED = "PURGE_CONFIRMATION_REQUIRED"


class DomainError(Exception):
    code: ClassVar[ErrorCode]

    def __init__(
        self,
        message: str,
        *,
        details: dict[str, JsonValue] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}


class InvalidArgumentError(DomainError):
    """The input cannot be accepted by the current application contract."""

    code = ErrorCode.INVALID_ARGUMENT


# Durable-job failures are aliases for the existing public invalid-input error.
# Keeping aliases instead of adding new DomainError subclasses preserves the
# v0.2 error-code/export contract until a later public API step introduces
# dedicated HTTP error codes.
DurableJobError = InvalidArgumentError
JobTransitionError = InvalidArgumentError
JobLeaseError = InvalidArgumentError
JobNotReadyError = InvalidArgumentError
JobPayloadError = InvalidArgumentError


def build_input_mapping_error(
    *,
    config_name: str,
    config_version: str,
    target: str,
    path: str,
    reason: str,
) -> InvalidArgumentError:
    """Build a safe, locatable mapping error without retaining input payloads."""

    return InvalidArgumentError(
        f"input mapping failed for {target}",
        details={
            "mapping_code": INPUT_MAPPING_ERROR_CODE,
            "config_name": config_name,
            "config_version": config_version,
            "target": target,
            "path": path,
            "reason": reason,
        },
    )


class SubjectNotFoundError(DomainError):
    code = ErrorCode.SUBJECT_NOT_FOUND


class SubjectDeletedError(DomainError):
    """The requested Subject exists but no longer accepts normal operations."""

    code = ErrorCode.SUBJECT_DELETED


class EntityNotFoundError(DomainError):
    """An Event Entity reference is missing or deleted in the current scope."""

    code = ErrorCode.ENTITY_NOT_FOUND


class MemoryNotFoundError(DomainError):
    code = ErrorCode.MEMORY_NOT_FOUND


class JobNotFoundError(DomainError):
    code = ErrorCode.JOB_NOT_FOUND


class MemoryError(DomainError):
    code = ErrorCode.MEMORY_ERROR


class MemoryTransitionError(DomainError):
    code = ErrorCode.MEMORY_TRANSITION_ERROR


class MemoryProtectionError(DomainError):
    code = ErrorCode.MEMORY_PROTECTION_ERROR


class RevisionConflictError(DomainError):
    code = ErrorCode.REVISION_CONFLICT

    def __init__(
        self,
        *,
        expected_revision: int,
        actual_revision: int,
    ) -> None:
        self.expected_revision = expected_revision
        self.actual_revision = actual_revision

        super().__init__(
            "memory revision conflict: "
            f"expected={expected_revision}, actual={actual_revision}"
        )


class IdempotencyConflictError(DomainError):
    """An idempotency key was reused with different Event content."""

    code = ErrorCode.IDEMPOTENCY_CONFLICT


class TenantScopeViolationError(DomainError):
    """The requested object does not belong to the complete SubjectRef scope."""

    code = ErrorCode.TENANT_SCOPE_VIOLATION


class ProviderTimeoutError(DomainError):
    code = ErrorCode.PROVIDER_TIMEOUT


class ProviderNetworkError(DomainError):
    code = ErrorCode.PROVIDER_NETWORK_ERROR


class ProviderInvalidResponseError(DomainError):
    code = ErrorCode.PROVIDER_INVALID_RESPONSE


class ProcessingFailedError(DomainError, RuntimeError):
    code = ErrorCode.PROCESSING_FAILED


class PurgeConfirmationRequiredError(DomainError):
    code = ErrorCode.PURGE_CONFIRMATION_REQUIRED
