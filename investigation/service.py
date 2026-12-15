from dataclasses import dataclass
from typing import Optional, Tuple

from .audit import (
    InvestigationAuditEvent,
    InvestigationEventType,
    InvestigationFailure,
    InvestigationFailureCode,
    InvestigationFailureStage,
    append_audit_event,
    create_audit_event,
)
from .models import InvestigationCase, InvestigationStatus
from .provider import (
    InvestigationProviderResponse,
    InvalidProviderEvidenceReferenceError,
    InvalidProviderResponseError,
    ProviderError,
    ProviderFailureError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    build_investigation_payload,
    request_investigation,
)
from .verifier import DeterministicVerifier, VerificationResult


@dataclass(frozen=True)
class InvestigationOutcome:
    case_id: str
    run_id: str
    row_id: str
    status: InvestigationStatus
    evidence_ids: Tuple[str, ...]
    response: Optional[InvestigationProviderResponse]
    verification: Optional[VerificationResult]
    failure: Optional[InvestigationFailure]

    def __post_init__(self):
        if not all(isinstance(value, str) and value for value in (
            self.case_id,
            self.run_id,
            self.row_id,
        )):
            raise ValueError("Investigation outcome identifiers must be non-empty.")
        if not isinstance(self.status, InvestigationStatus):
            raise TypeError("Investigation outcome status is invalid.")
        if not isinstance(self.evidence_ids, tuple) or any(
            not isinstance(item, str) or not item for item in self.evidence_ids
        ):
            raise TypeError("Investigation outcome evidence IDs must be an immutable tuple.")
        if self.response is not None and not isinstance(
            self.response,
            InvestigationProviderResponse,
        ):
            raise TypeError("Investigation outcome response is invalid.")
        if self.verification is not None and not isinstance(
            self.verification,
            VerificationResult,
        ):
            raise TypeError("Investigation outcome verification is invalid.")
        if self.failure is not None and not isinstance(self.failure, InvestigationFailure):
            raise TypeError("Investigation outcome failure is invalid.")
        if self.status == InvestigationStatus.COMPLETED:
            if self.response is None or self.verification is None or self.failure is not None:
                raise ValueError("Completed investigations require a response and verification.")
        elif self.status == InvestigationStatus.UNAVAILABLE:
            if self.failure is None or self.response is not None or self.verification is not None:
                raise ValueError("Unavailable investigations require a provider failure.")
        elif self.status == InvestigationStatus.FAILED and self.failure is None:
            raise ValueError("Failed investigations require a sanitized failure.")
        elif self.status in (InvestigationStatus.NOT_STARTED, InvestigationStatus.RUNNING):
            raise ValueError("Investigation outcomes must represent a finished attempt.")

    @property
    def verification_status(self):
        return self.verification.status if self.verification else None


@dataclass(frozen=True)
class InvestigationExecution:
    outcome: InvestigationOutcome
    audit_events: Tuple[InvestigationAuditEvent, ...]

    def __post_init__(self):
        if not isinstance(self.outcome, InvestigationOutcome):
            raise TypeError("Investigation execution requires a validated outcome.")
        if not isinstance(self.audit_events, tuple) or any(
            not isinstance(event, InvestigationAuditEvent)
            for event in self.audit_events
        ):
            raise TypeError("Investigation execution audit history must be immutable.")
        if any(event.run_id != self.outcome.run_id for event in self.audit_events):
            raise ValueError("Investigation execution history cannot include another run.")


class InvestigationService:
    """Runs one explicit provider request and verifier pass for one deterministic case."""

    def __init__(self, verifier=None):
        self._verifier = verifier if verifier is not None else DeterministicVerifier()
        if not callable(getattr(self._verifier, "verify", None)):
            raise TypeError("Investigation verifier must provide a verify method.")

    def investigate(self, case, provider, evidence_ids=None, audit_events=()):
        if not isinstance(case, InvestigationCase):
            raise TypeError("Investigation service requires a deterministic case.")
        if not isinstance(audit_events, tuple):
            raise TypeError("Investigation audit history must be an immutable tuple.")

        try:
            payload = build_investigation_payload(case, evidence_ids)
        except (ValueError, TypeError):
            failure = InvestigationFailure(
                stage=InvestigationFailureStage.PAYLOAD,
                code=InvestigationFailureCode.INVALID_PAYLOAD,
                message="The selected case evidence could not be prepared for investigation.",
                retryable=False,
            )
            outcome = InvestigationOutcome(
                case_id=case.case_id,
                run_id=case.run_id,
                row_id=case.row_id,
                status=InvestigationStatus.FAILED,
                evidence_ids=(),
                response=None,
                verification=None,
                failure=failure,
            )
            event = create_audit_event(
                case,
                InvestigationEventType.FAILED,
                investigation_status=outcome.status,
                failure=failure,
            )
            return InvestigationExecution(
                outcome,
                append_audit_event(audit_events, event),
            )

        requested = create_audit_event(
            case,
            InvestigationEventType.REQUESTED,
            evidence_ids=payload.evidence_ids,
            investigation_status=InvestigationStatus.RUNNING,
        )
        events = append_audit_event(audit_events, requested)
        try:
            response = request_investigation(provider, payload)
        except ProviderUnavailableError:
            return self._failed(
                case,
                payload,
                events,
                status=InvestigationStatus.UNAVAILABLE,
                event_type=InvestigationEventType.UNAVAILABLE,
                failure=InvestigationFailure(
                    stage=InvestigationFailureStage.PROVIDER,
                    code=InvestigationFailureCode.PROVIDER_UNAVAILABLE,
                    message="The investigation provider is unavailable. The reconciliation result is unchanged.",
                    retryable=True,
                ),
            )
        except ProviderTimeoutError:
            return self._failed(
                case,
                payload,
                events,
                status=InvestigationStatus.FAILED,
                event_type=InvestigationEventType.FAILED,
                failure=InvestigationFailure(
                    stage=InvestigationFailureStage.PROVIDER,
                    code=InvestigationFailureCode.PROVIDER_TIMEOUT,
                    message="The investigation provider did not respond in time. The reconciliation result is unchanged.",
                    retryable=True,
                ),
            )
        except InvalidProviderEvidenceReferenceError:
            return self._failed(
                case,
                payload,
                events,
                status=InvestigationStatus.FAILED,
                event_type=InvestigationEventType.FAILED,
                failure=InvestigationFailure(
                    stage=InvestigationFailureStage.PROVIDER,
                    code=InvestigationFailureCode.INVALID_EVIDENCE_REFERENCE,
                    message="The provider referenced evidence that was not supplied for this case.",
                    retryable=False,
                ),
            )
        except InvalidProviderResponseError:
            return self._failed(
                case,
                payload,
                events,
                status=InvestigationStatus.FAILED,
                event_type=InvestigationEventType.FAILED,
                failure=InvestigationFailure(
                    stage=InvestigationFailureStage.PROVIDER,
                    code=InvestigationFailureCode.INVALID_RESPONSE,
                    message="The provider returned a response that did not pass validation.",
                    retryable=False,
                ),
            )
        except ProviderFailureError:
            return self._failed(
                case,
                payload,
                events,
                status=InvestigationStatus.FAILED,
                event_type=InvestigationEventType.FAILED,
                failure=InvestigationFailure(
                    stage=InvestigationFailureStage.PROVIDER,
                    code=InvestigationFailureCode.PROVIDER_FAILED,
                    message="The investigation provider failed. The reconciliation result is unchanged.",
                    retryable=True,
                ),
            )
        except ProviderError:
            return self._failed(
                case,
                payload,
                events,
                status=InvestigationStatus.FAILED,
                event_type=InvestigationEventType.FAILED,
                failure=InvestigationFailure(
                    stage=InvestigationFailureStage.PROVIDER,
                    code=InvestigationFailureCode.PROVIDER_FAILED,
                    message="The investigation provider failed. The reconciliation result is unchanged.",
                    retryable=True,
                ),
            )
        except (RuntimeError, OSError, ValueError, TypeError):
            return self._failed(
                case,
                payload,
                events,
                status=InvestigationStatus.FAILED,
                event_type=InvestigationEventType.FAILED,
                failure=InvestigationFailure(
                    stage=InvestigationFailureStage.PROVIDER,
                    code=InvestigationFailureCode.PROVIDER_FAILED,
                    message="The investigation provider failed validation or local communication. The reconciliation result is unchanged.",
                    retryable=True,
                ),
            )

        try:
            verification = self._verifier.verify(case, payload, response)
            if not isinstance(verification, VerificationResult):
                raise TypeError("Verifier returned an invalid result.")
        except (ValueError, TypeError, ProviderError):
            failure = InvestigationFailure(
                stage=InvestigationFailureStage.VERIFIER,
                code=InvestigationFailureCode.VERIFIER_FAILED,
                message="The investigation could not be verified. No finding is treated as verified.",
                retryable=False,
            )
            outcome = InvestigationOutcome(
                case_id=case.case_id,
                run_id=case.run_id,
                row_id=case.row_id,
                status=InvestigationStatus.FAILED,
                evidence_ids=payload.evidence_ids,
                response=None,
                verification=None,
                failure=failure,
            )
            event = create_audit_event(
                case,
                InvestigationEventType.FAILED,
                evidence_ids=payload.evidence_ids,
                investigation_status=outcome.status,
                provider_metadata=response.provider_metadata,
                response=response,
                failure=failure,
            )
            return InvestigationExecution(
                outcome,
                append_audit_event(events, event),
            )

        outcome = InvestigationOutcome(
            case_id=case.case_id,
            run_id=case.run_id,
            row_id=case.row_id,
            status=InvestigationStatus.COMPLETED,
            evidence_ids=payload.evidence_ids,
            response=response,
            verification=verification,
            failure=None,
        )
        event = create_audit_event(
            case,
            InvestigationEventType.COMPLETED,
            evidence_ids=self._response_evidence_ids(response),
            investigation_status=outcome.status,
            verification_status=verification.status,
            provider_metadata=response.provider_metadata,
            response=response,
            verification=verification,
        )
        return InvestigationExecution(
            outcome,
            append_audit_event(events, event),
        )

    @staticmethod
    def _response_evidence_ids(response):
        values = list(response.evidence_references)
        for cause in response.possible_causes:
            values.extend(cause.evidence_references)
        return tuple(dict.fromkeys(values))

    @staticmethod
    def _failed(case, payload, events, *, status, event_type, failure):
        outcome = InvestigationOutcome(
            case_id=case.case_id,
            run_id=case.run_id,
            row_id=case.row_id,
            status=status,
            evidence_ids=payload.evidence_ids,
            response=None,
            verification=None,
            failure=failure,
        )
        event = create_audit_event(
            case,
            event_type,
            evidence_ids=payload.evidence_ids,
            investigation_status=status,
            failure=failure,
        )
        return InvestigationExecution(
            outcome,
            append_audit_event(events, event),
        )
