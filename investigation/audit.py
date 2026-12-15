from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from typing import Optional, Tuple
from uuid import uuid4

from .builders import validate_evidence_reference
from .models import (
    HumanReviewStatus,
    InvestigationCase,
    InvestigationStatus,
    VerificationStatus,
)
from .provider import InvestigationProviderResponse, ProviderMetadata
from .verifier import VerificationResult


class InvestigationEventType(str, Enum):
    REQUESTED = "REQUESTED"
    COMPLETED = "COMPLETED"
    UNAVAILABLE = "UNAVAILABLE"
    FAILED = "FAILED"
    REVIEWED = "REVIEWED"


class InvestigationFailureStage(str, Enum):
    PAYLOAD = "PAYLOAD"
    PROVIDER = "PROVIDER"
    VERIFIER = "VERIFIER"


class InvestigationFailureCode(str, Enum):
    INVALID_PAYLOAD = "INVALID_PAYLOAD"
    PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"
    PROVIDER_TIMEOUT = "PROVIDER_TIMEOUT"
    PROVIDER_FAILED = "PROVIDER_FAILED"
    INVALID_RESPONSE = "INVALID_RESPONSE"
    INVALID_EVIDENCE_REFERENCE = "INVALID_EVIDENCE_REFERENCE"
    VERIFIER_FAILED = "VERIFIER_FAILED"


@dataclass(frozen=True)
class InvestigationFailure:
    stage: InvestigationFailureStage
    code: InvestigationFailureCode
    message: str
    retryable: bool

    def __post_init__(self):
        if not isinstance(self.stage, InvestigationFailureStage):
            raise TypeError("Investigation failure stage is invalid.")
        if not isinstance(self.code, InvestigationFailureCode):
            raise TypeError("Investigation failure code is invalid.")
        if not isinstance(self.message, str) or not self.message:
            raise ValueError("Investigation failure message must be non-empty.")
        if not isinstance(self.retryable, bool):
            raise TypeError("Investigation failure retryability must be a boolean.")


@dataclass(frozen=True)
class InvestigationAuditEvent:
    event_id: str
    case_id: str
    run_id: str
    row_id: str
    exception_type: str
    event_type: InvestigationEventType
    timestamp: str
    evidence_ids: Tuple[str, ...]
    investigation_status: InvestigationStatus
    verification_status: Optional[VerificationStatus]
    provider_metadata: Optional[ProviderMetadata]
    response: Optional[InvestigationProviderResponse]
    verification: Optional[VerificationResult]
    failure: Optional[InvestigationFailure]
    human_review_required: bool = True
    human_review_status: HumanReviewStatus = HumanReviewStatus.PENDING

    def __post_init__(self):
        if not all(isinstance(value, str) and value for value in (
            self.event_id,
            self.case_id,
            self.run_id,
            self.row_id,
            self.exception_type,
            self.timestamp,
        )):
            raise ValueError("Audit event identity fields must be non-empty strings.")
        if not isinstance(self.event_type, InvestigationEventType):
            raise TypeError("Audit event type is invalid.")
        if not isinstance(self.evidence_ids, tuple) or any(
            not isinstance(item, str) or not item for item in self.evidence_ids
        ):
            raise TypeError("Audit evidence IDs must be an immutable tuple.")
        if len(set(self.evidence_ids)) != len(self.evidence_ids):
            raise ValueError("Audit evidence IDs must be unique.")
        if not isinstance(self.investigation_status, InvestigationStatus):
            raise TypeError("Audit investigation status is invalid.")
        if self.verification_status is not None and not isinstance(
            self.verification_status,
            VerificationStatus,
        ):
            raise TypeError("Audit verification status is invalid.")
        if self.provider_metadata is not None and not isinstance(
            self.provider_metadata,
            ProviderMetadata,
        ):
            raise TypeError("Audit provider metadata is invalid.")
        if self.response is not None and not isinstance(
            self.response,
            InvestigationProviderResponse,
        ):
            raise TypeError("Audit response must be a validated provider response.")
        if self.response is not None:
            if self.response.case_id != self.case_id or self.response.run_id != self.run_id:
                raise ValueError("Audit response must belong to this case and run.")
            if self.provider_metadata != self.response.provider_metadata:
                raise ValueError("Audit provider metadata must match its response.")
            response_references = set(self.response.evidence_references)
            for cause in self.response.possible_causes:
                response_references.update(cause.evidence_references)
            if not response_references.issubset(set(self.evidence_ids)):
                raise ValueError("Audit event evidence must include every provider citation.")
        if self.verification is not None and not isinstance(
            self.verification,
            VerificationResult,
        ):
            raise TypeError("Audit verification result is invalid.")
        if self.verification is not None and not set(
            self.verification.evidence_references
        ).issubset(set(self.evidence_ids)):
            raise ValueError("Audit event evidence must include every verifier citation.")
        if self.verification is not None and self.verification_status != self.verification.status:
            raise ValueError("Audit verification status must match its verification result.")
        if self.failure is not None and not isinstance(self.failure, InvestigationFailure):
            raise TypeError("Audit failure detail is invalid.")
        if not isinstance(self.human_review_required, bool) or not self.human_review_required:
            raise ValueError("Human review must remain required.")
        if not isinstance(self.human_review_status, HumanReviewStatus):
            raise TypeError("Human review status is invalid.")
        if self.event_type == InvestigationEventType.REQUESTED:
            if self.investigation_status != InvestigationStatus.RUNNING or any(
                item is not None for item in (self.response, self.verification, self.failure)
            ):
                raise ValueError("Requested audit events must represent an active request only.")
        elif self.event_type == InvestigationEventType.COMPLETED:
            if (
                self.investigation_status != InvestigationStatus.COMPLETED
                or self.response is None
                or self.verification is None
                or self.failure is not None
            ):
                raise ValueError("Completed audit events require a response and verification.")
        elif self.event_type == InvestigationEventType.UNAVAILABLE:
            if (
                self.investigation_status != InvestigationStatus.UNAVAILABLE
                or self.failure is None
                or self.failure.code != InvestigationFailureCode.PROVIDER_UNAVAILABLE
            ):
                raise ValueError("Unavailable audit events require an unavailable provider failure.")
        elif self.event_type == InvestigationEventType.FAILED:
            if self.investigation_status != InvestigationStatus.FAILED or self.failure is None:
                raise ValueError("Failed audit events require a sanitized failure.")
        elif self.event_type == InvestigationEventType.REVIEWED:
            if (
                self.investigation_status != InvestigationStatus.COMPLETED
                or self.human_review_status != HumanReviewStatus.REVIEWED
            ):
                raise ValueError("Reviewed audit events must record a completed human review.")


def create_audit_event(
    case,
    event_type,
    *,
    evidence_ids=(),
    investigation_status=InvestigationStatus.NOT_STARTED,
    verification_status=None,
    provider_metadata=None,
    response=None,
    verification=None,
    failure=None,
    human_review_status=HumanReviewStatus.PENDING,
):
    if not isinstance(case, InvestigationCase):
        raise TypeError("Audit events require a deterministic investigation case.")
    if not isinstance(event_type, InvestigationEventType):
        raise TypeError("Audit event type is invalid.")
    if not isinstance(evidence_ids, (list, tuple)) or any(
        not isinstance(item, str) or not item for item in evidence_ids
    ):
        raise TypeError("Audit evidence references must be non-empty string IDs.")
    if len(set(evidence_ids)) != len(evidence_ids):
        raise ValueError("Audit evidence references must be a unique sequence.")
    for evidence_id in evidence_ids:
        validate_evidence_reference(case, evidence_id)
    return InvestigationAuditEvent(
        event_id=str(uuid4()),
        case_id=case.case_id,
        run_id=case.run_id,
        row_id=case.row_id,
        exception_type=case.exception_type.value,
        event_type=event_type,
        timestamp=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        evidence_ids=tuple(evidence_ids),
        investigation_status=investigation_status,
        verification_status=verification_status,
        provider_metadata=provider_metadata,
        response=response,
        verification=verification,
        failure=failure,
        human_review_status=human_review_status,
    )


def append_audit_event(events, event):
    if not isinstance(events, tuple) or any(
        not isinstance(item, InvestigationAuditEvent) for item in events
    ):
        raise TypeError("Investigation audit history must be an immutable tuple of events.")
    if not isinstance(event, InvestigationAuditEvent):
        raise TypeError("Only validated investigation audit events can be appended.")
    existing_ids = [item.event_id for item in events]
    if len(set(existing_ids)) != len(existing_ids):
        raise ValueError("Existing investigation audit history contains duplicate event IDs.")
    if any(item.run_id != event.run_id for item in events):
        raise ValueError("Investigation audit history cannot mix reconciliation runs.")
    if any(item.event_id == event.event_id for item in events):
        raise ValueError("Investigation audit event IDs must be unique.")
    return events + (event,)
