from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum
from typing import Mapping, Optional, Tuple

from .builders import validate_evidence_reference
from .models import (
    ConfidenceBand,
    EvidenceKind,
    EvidenceItem,
    EvidenceReferenceError,
    ExceptionType,
    InvestigationCase,
)


class ProviderAvailability(str, Enum):
    AVAILABLE = "AVAILABLE"
    UNAVAILABLE = "UNAVAILABLE"


class ProviderResponseStatus(str, Enum):
    COMPLETED = "COMPLETED"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"


class ProviderError(RuntimeError):
    """Base error for explicit investigation-provider failures."""


class ProviderUnavailableError(ProviderError):
    """The selected provider is not available."""


class ProviderTimeoutError(ProviderError):
    """The selected provider timed out."""


class ProviderFailureError(ProviderError):
    """The provider failed to produce a response."""


class InvalidProviderResponseError(ProviderFailureError):
    """The provider response does not satisfy the structured contract."""


class InvalidProviderEvidenceReferenceError(InvalidProviderResponseError):
    """The provider referenced evidence that was not supplied in this payload."""


class ProviderPayloadError(ValueError):
    """A provider payload cannot be safely created from the supplied case."""


@dataclass(frozen=True)
class ProviderMetadata:
    provider_name: str
    version: str
    model_name: Optional[str] = None
    is_mock: bool = False
    network_enabled: bool = False

    def __post_init__(self):
        if not isinstance(self.provider_name, str) or not self.provider_name:
            raise ValueError("Provider name must be a non-empty string.")
        if not isinstance(self.version, str) or not self.version:
            raise ValueError("Provider version must be a non-empty string.")
        if self.model_name is not None and not isinstance(self.model_name, str):
            raise TypeError("Model name must be a string or None.")
        if not isinstance(self.is_mock, bool) or not isinstance(self.network_enabled, bool):
            raise TypeError("Provider metadata flags must be booleans.")


@dataclass(frozen=True)
class ProviderStatus:
    availability: ProviderAvailability
    message: str

    def __post_init__(self):
        if not isinstance(self.availability, ProviderAvailability):
            raise TypeError("Provider availability must be a ProviderAvailability.")
        if not isinstance(self.message, str):
            raise TypeError("Provider status message must be a string.")

    @property
    def is_available(self):
        return self.availability == ProviderAvailability.AVAILABLE


@dataclass(frozen=True)
class ProviderFact:
    name: str
    value: str

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name:
            raise ValueError("Provider fact names must be non-empty strings.")
        if not isinstance(self.value, str):
            raise TypeError("Provider fact values must be strings.")


@dataclass(frozen=True)
class ProviderSourceReference:
    reference_id: str
    source_type: str
    source_row_num: int
    evidence_ids: Tuple[str, ...]

    def __post_init__(self):
        if not isinstance(self.reference_id, str) or not self.reference_id:
            raise ValueError("Provider source reference IDs must be non-empty strings.")
        if self.source_type not in ("PR", "GSTR2B"):
            raise ValueError("Provider source type must be PR or GSTR2B.")
        if isinstance(self.source_row_num, bool) or not isinstance(self.source_row_num, int):
            raise TypeError("Provider source row numbers must be integers.")
        if self.source_row_num < 1:
            raise ValueError("Provider source row numbers must be positive.")
        if not isinstance(self.evidence_ids, tuple) or any(
            not isinstance(item, str) or not item for item in self.evidence_ids
        ):
            raise TypeError("Provider evidence IDs must be an immutable tuple of strings.")


@dataclass(frozen=True)
class ProviderEvidence:
    evidence_id: str
    case_id: str
    run_id: str
    kind: str
    source_reference_id: str
    linked_source_reference_ids: Tuple[str, ...]
    field_name: Optional[str]
    original_value: Optional[str]
    normalized_value: Optional[str]
    facts: Tuple[ProviderFact, ...]

    def __post_init__(self):
        if not all(isinstance(value, str) and value for value in (
            self.evidence_id,
            self.case_id,
            self.run_id,
            self.kind,
            self.source_reference_id,
        )):
            raise ValueError("Provider evidence identifiers and kind must be non-empty strings.")
        if not isinstance(self.linked_source_reference_ids, tuple) or any(
            not isinstance(item, str) or not item for item in self.linked_source_reference_ids
        ):
            raise TypeError("Linked provider source references must be an immutable tuple.")
        if self.source_reference_id not in self.linked_source_reference_ids:
            raise ValueError("Evidence source reference must be included among its linked references.")
        if self.field_name is not None and not isinstance(self.field_name, str):
            raise TypeError("Evidence field name must be a string or None.")
        if self.original_value is not None and not isinstance(self.original_value, str):
            raise TypeError("Original evidence values must remain strings or None.")
        if self.normalized_value is not None and not isinstance(self.normalized_value, str):
            raise TypeError("Normalized evidence values must remain strings or None.")
        if not isinstance(self.facts, tuple) or any(
            not isinstance(fact, ProviderFact) for fact in self.facts
        ):
            raise TypeError("Provider evidence facts must be an immutable tuple of ProviderFact values.")


@dataclass(frozen=True)
class InvestigationPayload:
    case_id: str
    run_id: str
    row_id: str
    exception_type: str
    primary_bucket: str
    secondary_flags: Tuple[str, ...]
    reconciliation_snapshot: Tuple[ProviderFact, ...]
    source_row_references: Tuple[ProviderSourceReference, ...]
    evidence_items: Tuple[ProviderEvidence, ...]

    def __post_init__(self):
        if not all(isinstance(value, str) and value for value in (
            self.case_id,
            self.run_id,
            self.row_id,
            self.exception_type,
            self.primary_bucket,
        )):
            raise ValueError("Payload case, run, row, and status values must be non-empty strings.")
        if not isinstance(self.secondary_flags, tuple) or any(
            not isinstance(flag, str) for flag in self.secondary_flags
        ):
            raise TypeError("Payload flags must be an immutable tuple of strings.")
        if not isinstance(self.reconciliation_snapshot, tuple) or any(
            not isinstance(fact, ProviderFact) for fact in self.reconciliation_snapshot
        ):
            raise TypeError("Payload snapshot must contain ProviderFact values.")
        if not isinstance(self.source_row_references, tuple) or any(
            not isinstance(reference, ProviderSourceReference)
            for reference in self.source_row_references
        ):
            raise TypeError("Payload row references must contain ProviderSourceReference values.")
        if not isinstance(self.evidence_items, tuple) or not self.evidence_items:
            raise ValueError("Payload must contain case-scoped evidence.")
        source_reference_ids = {reference.reference_id for reference in self.source_row_references}
        evidence_ids = set()
        for item in self.evidence_items:
            if not isinstance(item, ProviderEvidence):
                raise TypeError("Payload evidence must contain ProviderEvidence values.")
            if item.case_id != self.case_id or item.run_id != self.run_id:
                raise ValueError("Payload evidence must belong to this case and run.")
            if item.evidence_id in evidence_ids:
                raise ValueError("Payload evidence IDs must be unique.")
            evidence_ids.add(item.evidence_id)
            if item.source_reference_id not in source_reference_ids or not set(
                item.linked_source_reference_ids
            ).issubset(source_reference_ids):
                raise ValueError("Payload evidence refers to a source outside its case.")
        for reference in self.source_row_references:
            if not set(reference.evidence_ids).issubset(evidence_ids):
                raise ValueError("Source references may only cite evidence in this payload.")

    @property
    def evidence_ids(self):
        return tuple(item.evidence_id for item in self.evidence_items)

    def to_dict(self):
        return {
            "case_id": self.case_id,
            "run_id": self.run_id,
            "row_id": self.row_id,
            "exception_type": self.exception_type,
            "primary_bucket": self.primary_bucket,
            "secondary_flags": list(self.secondary_flags),
            "reconciliation_snapshot": [
                {"name": fact.name, "value": fact.value}
                for fact in self.reconciliation_snapshot
            ],
            "source_row_references": [
                {
                    "reference_id": reference.reference_id,
                    "source_type": reference.source_type,
                    "source_row_num": reference.source_row_num,
                    "evidence_ids": list(reference.evidence_ids),
                }
                for reference in self.source_row_references
            ],
            "evidence_items": [
                {
                    "evidence_id": item.evidence_id,
                    "case_id": item.case_id,
                    "run_id": item.run_id,
                    "kind": item.kind,
                    "source_reference_id": item.source_reference_id,
                    "linked_source_reference_ids": list(item.linked_source_reference_ids),
                    "field_name": item.field_name,
                    "original_value": item.original_value,
                    "normalized_value": item.normalized_value,
                    "facts": [
                        {"name": fact.name, "value": fact.value}
                        for fact in item.facts
                    ],
                }
                for item in self.evidence_items
            ],
        }


@dataclass(frozen=True)
class ProviderHypothesis:
    statement: str
    evidence_references: Tuple[str, ...]

    def __post_init__(self):
        if not isinstance(self.statement, str) or not self.statement:
            raise ValueError("Hypothesis statement must be a non-empty string.")
        if not isinstance(self.evidence_references, tuple) or any(
            not isinstance(reference, str) or not reference
            for reference in self.evidence_references
        ):
            raise TypeError("Hypothesis evidence references must be an immutable tuple of IDs.")


@dataclass(frozen=True)
class InvestigationProviderResponse:
    case_id: str
    run_id: str
    status: ProviderResponseStatus
    conclusion: str
    possible_causes: Tuple[ProviderHypothesis, ...]
    evidence_references: Tuple[str, ...]
    checks_performed: Tuple[str, ...]
    missing_evidence: Tuple[str, ...]
    next_step: Optional[str]
    confidence: ConfidenceBand
    human_review_required: bool
    provider_metadata: ProviderMetadata

    def __post_init__(self):
        if not isinstance(self.status, ProviderResponseStatus):
            raise TypeError("Response status must be a ProviderResponseStatus.")
        if not isinstance(self.conclusion, str) or not self.conclusion:
            raise ValueError("Response conclusion must be a non-empty string.")
        if not isinstance(self.confidence, ConfidenceBand):
            raise TypeError("Response confidence must be a ConfidenceBand.")
        if self.next_step is not None and not isinstance(self.next_step, str):
            raise TypeError("Next step must be a string or None.")
        if not isinstance(self.human_review_required, bool):
            raise TypeError("Human review requirement must be a boolean.")
        if not isinstance(self.provider_metadata, ProviderMetadata):
            raise TypeError("Response requires provider metadata.")


class AIProvider(ABC):
    """Minimal boundary for an explicit, case-scoped investigation request."""

    @property
    @abstractmethod
    def metadata(self):
        raise NotImplementedError

    @abstractmethod
    def status(self):
        raise NotImplementedError

    @abstractmethod
    def investigate(self, payload):
        raise NotImplementedError


class DisabledAIProvider(AIProvider):
    @property
    def metadata(self):
        return ProviderMetadata(
            provider_name="disabled",
            version="1",
        )

    def status(self):
        return ProviderStatus(
            availability=ProviderAvailability.UNAVAILABLE,
            message="AI investigation is disabled.",
        )

    def investigate(self, payload):
        raise ProviderUnavailableError("AI investigation is disabled.")


def build_investigation_payload(case, evidence_ids=None):
    if not isinstance(case, InvestigationCase):
        raise ProviderPayloadError("Provider payloads must be built from an InvestigationCase.")

    if evidence_ids is None:
        selected = case.evidence_items
    else:
        if not isinstance(evidence_ids, (list, tuple)) or not evidence_ids:
            raise ProviderPayloadError("Select one or more evidence IDs from this case.")
        if any(not isinstance(evidence_id, str) or not evidence_id for evidence_id in evidence_ids):
            raise ProviderPayloadError("Evidence IDs must be non-empty strings.")
        if len(set(evidence_ids)) != len(evidence_ids):
            raise ProviderPayloadError("Evidence IDs in a payload must be unique.")
        selected = tuple(validate_evidence_reference(case, evidence_id) for evidence_id in evidence_ids)

    if not selected:
        raise ProviderPayloadError("Provider payloads must include evidence from this case.")

    case_references = {
        reference.source_record_id: reference
        for reference in case.source_row_references
    }
    relevant_record_ids = []
    for item in selected:
        if not isinstance(item, EvidenceItem):
            raise ProviderPayloadError("Payload evidence must come from the deterministic case.")
        if validate_evidence_reference(case, item.evidence_id) is not item:
            raise EvidenceReferenceError("Evidence does not belong to this case.")
        if item.case_id != case.case_id or item.run_id != case.run_id:
            raise EvidenceReferenceError("Evidence does not belong to this case and run.")
        for record_id in item.linked_source_record_ids:
            if record_id not in case_references:
                raise EvidenceReferenceError("Evidence contains a source row outside this case.")
            if record_id not in relevant_record_ids:
                relevant_record_ids.append(record_id)

    reference_ids = {
        record_id: f"source-{index:03d}"
        for index, record_id in enumerate(relevant_record_ids, start=1)
    }
    provider_references = []
    for record_id in relevant_record_ids:
        reference = case_references[record_id]
        provider_references.append(ProviderSourceReference(
            reference_id=reference_ids[record_id],
            source_type=reference.source_type,
            source_row_num=reference.source_row_num,
            evidence_ids=tuple(
                item.evidence_id
                for item in selected
                if record_id in item.linked_source_record_ids
            ),
        ))

    provider_evidence = []
    for item in selected:
        linked_reference_ids = tuple(reference_ids[record_id] for record_id in item.linked_source_record_ids)
        provider_evidence.append(ProviderEvidence(
            evidence_id=item.evidence_id,
            case_id=case.case_id,
            run_id=case.run_id,
            kind=item.kind.value,
            source_reference_id=reference_ids[item.source_reference.source_record_id],
            linked_source_reference_ids=linked_reference_ids,
            field_name=item.field_name,
            original_value=serialize_provider_value(item.original_value, item.field_name),
            normalized_value=serialize_provider_value(item.normalized_value, item.field_name),
            facts=tuple(ProviderFact(fact.name, fact.value) for fact in item.facts),
        ))

    return InvestigationPayload(
        case_id=case.case_id,
        run_id=case.run_id,
        row_id=case.row_id,
        exception_type=case.exception_type.value,
        primary_bucket=case.primary_bucket,
        secondary_flags=case.secondary_flags,
        reconciliation_snapshot=tuple(
            ProviderFact(fact.name, fact.value)
            for fact in case.reconciliation_snapshot
        ),
        source_row_references=tuple(provider_references),
        evidence_items=tuple(provider_evidence),
    )


def select_investigation_evidence_ids(case):
    if not isinstance(case, InvestigationCase):
        raise ProviderPayloadError("Evidence selection requires a deterministic investigation case.")
    if case.exception_type != ExceptionType.MISSING_INVALID_DATA:
        return tuple(item.evidence_id for item in case.evidence_items)

    selected = tuple(
        item.evidence_id
        for item in case.evidence_items
        if item.kind in (EvidenceKind.RECONCILIATION_RESULT, EvidenceKind.VALIDATION_RESULT)
        or (
            item.kind == EvidenceKind.SOURCE_FIELD
            and item.original_value is None
            and item.normalized_value is None
        )
    )
    if not selected:
        raise ProviderPayloadError(
            "Missing-data investigations require source-field and deterministic validation evidence."
        )
    return selected


def serialize_provider_value(value, field_name=None):
    """Preserve deterministic text values without coercing identifiers or amounts."""
    if value is not None and not isinstance(value, str):
        raise ProviderPayloadError(
            f"Provider evidence value for {field_name or 'field'} must remain text."
        )
    return value


def validate_payload_evidence_references(payload, evidence_references):
    if not isinstance(payload, InvestigationPayload):
        raise InvalidProviderResponseError("Evidence references require an InvestigationPayload.")
    if not isinstance(evidence_references, (list, tuple)):
        raise InvalidProviderEvidenceReferenceError("Evidence references must be a sequence of IDs.")
    if any(not isinstance(reference, str) or not reference for reference in evidence_references):
        raise InvalidProviderEvidenceReferenceError("Evidence references must be non-empty strings.")
    if len(set(evidence_references)) != len(evidence_references):
        raise InvalidProviderEvidenceReferenceError("Evidence references must not be duplicated.")
    available = set(payload.evidence_ids)
    unknown = [reference for reference in evidence_references if reference not in available]
    if unknown:
        raise InvalidProviderEvidenceReferenceError(
            "Provider response cited evidence that was not supplied for this case."
        )
    return tuple(evidence_references)


def _string_tuple(value, label):
    if not isinstance(value, (list, tuple)):
        raise InvalidProviderResponseError(f"{label} must be a sequence of strings.")
    if any(not isinstance(item, str) or not item for item in value):
        raise InvalidProviderResponseError(f"{label} must contain non-empty strings.")
    if len(set(value)) != len(value):
        raise InvalidProviderResponseError(f"{label} must not contain duplicates.")
    return tuple(value)


def _response_mapping(response):
    if isinstance(response, InvestigationProviderResponse):
        return {
            "case_id": response.case_id,
            "run_id": response.run_id,
            "status": response.status,
            "conclusion": response.conclusion,
            "possible_causes": response.possible_causes,
            "evidence_references": response.evidence_references,
            "checks_performed": response.checks_performed,
            "missing_evidence": response.missing_evidence,
            "next_step": response.next_step,
            "confidence": response.confidence,
            "human_review_required": response.human_review_required,
        }
    if not isinstance(response, Mapping):
        raise InvalidProviderResponseError("Provider returned an unsupported response type.")
    return response


def validate_provider_response(response, payload, provider_metadata):
    if not isinstance(payload, InvestigationPayload):
        raise InvalidProviderResponseError("Provider response cannot be checked without its payload.")
    if not isinstance(provider_metadata, ProviderMetadata):
        raise InvalidProviderResponseError("Provider metadata is invalid.")

    values = _response_mapping(response)
    required_keys = {
        "case_id",
        "run_id",
        "status",
        "conclusion",
        "possible_causes",
        "evidence_references",
        "checks_performed",
        "missing_evidence",
        "next_step",
        "confidence",
        "human_review_required",
    }
    if set(values) != required_keys:
        raise InvalidProviderResponseError("Provider response fields do not match the required schema.")
    if values["case_id"] != payload.case_id or values["run_id"] != payload.run_id:
        raise InvalidProviderResponseError("Provider response does not match the requested case and run.")
    if not isinstance(values["conclusion"], str) or not values["conclusion"]:
        raise InvalidProviderResponseError("Provider conclusion must be a non-empty string.")
    if values["next_step"] is not None and not isinstance(values["next_step"], str):
        raise InvalidProviderResponseError("Provider next step must be a string or None.")
    if values["human_review_required"] is not True:
        raise InvalidProviderResponseError("Human review must remain required.")

    try:
        status = ProviderResponseStatus(values["status"])
        confidence = ConfidenceBand(values["confidence"])
    except (TypeError, ValueError) as error:
        raise InvalidProviderResponseError("Provider status or confidence is invalid.") from error

    evidence_references = validate_payload_evidence_references(
        payload,
        values["evidence_references"],
    )
    raw_causes = values["possible_causes"]
    if not isinstance(raw_causes, (list, tuple)):
        raise InvalidProviderResponseError("Possible causes must be a sequence.")
    causes = []
    for raw_cause in raw_causes:
        if isinstance(raw_cause, ProviderHypothesis):
            cause = raw_cause
            if not isinstance(cause.statement, str) or not cause.statement:
                raise InvalidProviderResponseError("Cause statements must be non-empty strings.")
            cause_references = validate_payload_evidence_references(
                payload,
                cause.evidence_references,
            )
            cause = ProviderHypothesis(cause.statement, cause_references)
        elif isinstance(raw_cause, Mapping) and set(raw_cause) == {
            "statement", "evidence_references",
        }:
            if not isinstance(raw_cause["statement"], str) or not raw_cause["statement"]:
                raise InvalidProviderResponseError("Cause statements must be non-empty strings.")
            cause_references = validate_payload_evidence_references(
                payload,
                raw_cause["evidence_references"],
            )
            cause = ProviderHypothesis(
                statement=raw_cause["statement"],
                evidence_references=cause_references,
            )
        else:
            raise InvalidProviderResponseError("Possible cause does not match the required schema.")
        if not cause.evidence_references:
            raise InvalidProviderResponseError("Each possible cause must cite supplied evidence.")
        causes.append(cause)

    checks_performed = _string_tuple(values["checks_performed"], "Checks performed")
    missing_evidence = _string_tuple(values["missing_evidence"], "Missing evidence")
    if status == ProviderResponseStatus.INSUFFICIENT_EVIDENCE:
        if causes or confidence != ConfidenceBand.LOW:
            raise InvalidProviderResponseError(
                "Insufficient-evidence responses must not assert causes and must use low confidence."
            )

    return InvestigationProviderResponse(
        case_id=payload.case_id,
        run_id=payload.run_id,
        status=status,
        conclusion=values["conclusion"],
        possible_causes=tuple(causes),
        evidence_references=evidence_references,
        checks_performed=checks_performed,
        missing_evidence=missing_evidence,
        next_step=values["next_step"],
        confidence=confidence,
        human_review_required=True,
        provider_metadata=provider_metadata,
    )


def request_investigation(provider, payload):
    if not isinstance(provider, AIProvider):
        raise TypeError("Provider must implement AIProvider.")
    if not isinstance(payload, InvestigationPayload):
        raise TypeError("Provider calls require a case-scoped InvestigationPayload.")

    try:
        status = provider.status()
        if not isinstance(status, ProviderStatus):
            raise InvalidProviderResponseError("Provider status does not match the required contract.")
        if not status.is_available:
            raise ProviderUnavailableError(status.message or "Investigation provider is unavailable.")
        response = provider.investigate(payload)
    except ProviderError:
        raise
    except TimeoutError as error:
        raise ProviderTimeoutError("Investigation provider timed out.") from error

    return validate_provider_response(response, payload, provider.metadata)


def default_provider():
    """Return a disabled provider; no provider is initialized or called implicitly."""
    return DisabledAIProvider()
