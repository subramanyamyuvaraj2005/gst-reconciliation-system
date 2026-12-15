from dataclasses import InitVar, dataclass, field
from enum import Enum
from typing import Optional, Tuple


class InvestigationStatus(str, Enum):
    NOT_STARTED = "NOT_STARTED"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    UNAVAILABLE = "UNAVAILABLE"
    FAILED = "FAILED"


class VerificationStatus(str, Enum):
    PENDING = "PENDING"
    VERIFIED = "VERIFIED"
    PARTIALLY_VERIFIED = "PARTIALLY_VERIFIED"
    REJECTED = "REJECTED"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"


class HumanReviewStatus(str, Enum):
    PENDING = "PENDING"
    REVIEWED = "REVIEWED"


class ConfidenceBand(str, Enum):
    LOW = "LOW"
    MODERATE = "MODERATE"
    HIGH = "HIGH"


class ExceptionType(str, Enum):
    PURCHASE_REGISTER_ONLY = "PURCHASE_REGISTER_ONLY"
    GSTR2B_ONLY = "GSTR2B_ONLY"
    TAX_AMOUNT_MISMATCH = "TAX_AMOUNT_MISMATCH"
    INVOICE_DATE_MISMATCH = "INVOICE_DATE_MISMATCH"
    GSTIN_MISMATCH = "GSTIN_MISMATCH"
    INVOICE_NUMBER_FORMATTING = "INVOICE_NUMBER_FORMATTING"
    DUPLICATE_TRANSACTION = "DUPLICATE_TRANSACTION"
    MISSING_INVALID_DATA = "MISSING_INVALID_DATA"
    EXISTING_SPECIAL_CASE = "EXISTING_SPECIAL_CASE"


class EvidenceKind(str, Enum):
    SOURCE_FIELD = "SOURCE_FIELD"
    RECONCILIATION_RESULT = "RECONCILIATION_RESULT"
    MATCHING_RESULT = "MATCHING_RESULT"
    VALIDATION_RESULT = "VALIDATION_RESULT"
    SPECIAL_CASE_RESULT = "SPECIAL_CASE_RESULT"


class CaseBuildError(ValueError):
    """The deterministic run cannot safely produce an investigation case."""


class UnsupportedExceptionError(CaseBuildError):
    """The selected deterministic result has no supported investigation type."""


class MissingEvidenceError(CaseBuildError):
    """Required source rows or evidence are missing from the active run."""


class EvidenceReferenceError(ValueError):
    """An evidence reference is not part of the specified investigation case."""


@dataclass(frozen=True)
class EvidenceFact:
    name: str
    value: str

    def __post_init__(self):
        if not isinstance(self.name, str) or not self.name:
            raise ValueError("Evidence fact names must be non-empty strings.")
        if not isinstance(self.value, str):
            raise TypeError("Evidence fact values must be strings.")


@dataclass(frozen=True)
class SourceRowReference:
    source_record_id: str
    source_type: str
    source_file: str
    source_row_num: int
    sheet_name: Optional[str] = None

    def __post_init__(self):
        if not isinstance(self.source_record_id, str) or not self.source_record_id:
            raise ValueError("Source record IDs must be non-empty strings.")
        if self.source_type not in ("PR", "GSTR2B"):
            raise ValueError("Source type must be PR or GSTR2B.")
        if not isinstance(self.source_file, str) or not self.source_file:
            raise ValueError("Source filenames must be non-empty strings.")
        if isinstance(self.source_row_num, bool) or not isinstance(self.source_row_num, int):
            raise TypeError("Source row numbers must be integers.")
        if self.source_row_num < 1:
            raise ValueError("Source row numbers must be positive.")
        if self.sheet_name is not None and not isinstance(self.sheet_name, str):
            raise TypeError("Sheet names must be strings or None.")


_EVIDENCE_FACTORY_TOKEN = object()
_CASE_FACTORY_TOKEN = object()


@dataclass(frozen=True)
class EvidenceItem:
    evidence_id: str
    case_id: str
    run_id: str
    kind: EvidenceKind
    source_reference: SourceRowReference
    linked_source_record_ids: Tuple[str, ...]
    field_name: Optional[str] = None
    original_value: Optional[str] = None
    normalized_value: Optional[str] = None
    facts: Tuple[EvidenceFact, ...] = ()
    _factory_token: InitVar[object] = field(default=None, repr=False, compare=False)

    def __post_init__(self, _factory_token):
        if _factory_token is not _EVIDENCE_FACTORY_TOKEN:
            raise ValueError("Evidence items must be created by a deterministic evidence builder.")
        if not self.evidence_id or not self.case_id or not self.run_id:
            raise ValueError("Evidence, case, and run IDs must be non-empty.")
        if not isinstance(self.kind, EvidenceKind):
            raise TypeError("Evidence kind must be an EvidenceKind.")
        if not isinstance(self.source_reference, SourceRowReference):
            raise TypeError("Evidence must reference a source row.")
        if not isinstance(self.linked_source_record_ids, tuple):
            raise TypeError("Linked source record IDs must be an immutable tuple.")
        if any(not isinstance(record_id, str) or not record_id for record_id in self.linked_source_record_ids):
            raise ValueError("Linked source record IDs must be non-empty strings.")
        if len(set(self.linked_source_record_ids)) != len(self.linked_source_record_ids):
            raise ValueError("Linked source record IDs must be unique.")
        if self.source_reference.source_record_id not in self.linked_source_record_ids:
            raise ValueError("Evidence source reference must be one of its linked records.")
        if not isinstance(self.facts, tuple) or any(
            not isinstance(fact, EvidenceFact) for fact in self.facts
        ):
            raise TypeError("Evidence facts must be an immutable tuple of EvidenceFact values.")
        if self.kind == EvidenceKind.SOURCE_FIELD:
            if not isinstance(self.field_name, str) or not self.field_name:
                raise ValueError("Source-field evidence must identify a field.")
            if self.original_value is not None and not isinstance(self.original_value, str):
                raise TypeError("Original field values must remain strings or None.")
            if self.normalized_value is not None and not isinstance(self.normalized_value, str):
                raise TypeError("Normalized field values must remain strings or None.")


@dataclass(frozen=True)
class InvestigationCase:
    case_id: str
    run_id: str
    row_id: str
    exception_type: ExceptionType
    primary_bucket: str
    secondary_flags: Tuple[str, ...]
    linked_row_ids: Tuple[str, ...]
    client_identifier: Optional[str]
    source_files: Tuple[str, ...]
    source_row_references: Tuple[SourceRowReference, ...]
    reconciliation_snapshot: Tuple[EvidenceFact, ...]
    evidence_items: Tuple[EvidenceItem, ...]
    created_at: str
    updated_at: str
    investigation_status: InvestigationStatus = InvestigationStatus.NOT_STARTED
    investigator_conclusion: Optional[str] = None
    investigator_evidence_references: Tuple[str, ...] = ()
    verification_status: VerificationStatus = VerificationStatus.PENDING
    verification_explanation: Optional[str] = None
    recommended_action: Optional[str] = None
    confidence: Optional[ConfidenceBand] = None
    human_review_required: bool = True
    human_review_status: HumanReviewStatus = HumanReviewStatus.PENDING
    _factory_token: InitVar[object] = field(default=None, repr=False, compare=False)

    def __post_init__(self, _factory_token):
        if _factory_token is not _CASE_FACTORY_TOKEN:
            raise ValueError("Investigation cases must be created from a deterministic run.")
        if not all(isinstance(value, str) and value for value in (self.case_id, self.run_id, self.row_id)):
            raise ValueError("Case, run, and row IDs must be non-empty strings.")
        if not isinstance(self.exception_type, ExceptionType):
            raise TypeError("Exception type must be an ExceptionType.")
        if not isinstance(self.investigation_status, InvestigationStatus):
            raise TypeError("Investigation status must be an InvestigationStatus.")
        if not isinstance(self.verification_status, VerificationStatus):
            raise TypeError("Verification status must be a VerificationStatus.")
        if not isinstance(self.human_review_status, HumanReviewStatus):
            raise TypeError("Human review status must be a HumanReviewStatus.")
        if self.confidence is not None and not isinstance(self.confidence, ConfidenceBand):
            raise TypeError("Confidence must be a ConfidenceBand or None.")
        tuple_fields = (
            self.secondary_flags,
            self.linked_row_ids,
            self.source_files,
            self.source_row_references,
            self.reconciliation_snapshot,
            self.evidence_items,
            self.investigator_evidence_references,
        )
        if any(not isinstance(value, tuple) for value in tuple_fields):
            raise TypeError("Investigation case collections must be immutable tuples.")
        if not self.source_row_references or self.row_id not in {
            reference.source_record_id for reference in self.source_row_references
        }:
            raise ValueError("The case anchor must have a source-row reference.")
        if any(not isinstance(reference, SourceRowReference) for reference in self.source_row_references):
            raise TypeError("Case source references must be SourceRowReference values.")
        reference_ids = tuple(reference.source_record_id for reference in self.source_row_references)
        if reference_ids != self.linked_row_ids:
            raise ValueError("Case source references must correspond to its linked row IDs.")
        if any(not isinstance(fact, EvidenceFact) for fact in self.reconciliation_snapshot):
            raise TypeError("Reconciliation snapshots must contain EvidenceFact values.")
        if any(not isinstance(flag, str) for flag in self.secondary_flags):
            raise TypeError("Secondary flags must be strings.")
        if not self.evidence_items:
            raise ValueError("Investigation cases must include deterministic evidence.")
        evidence_ids = set()
        for item in self.evidence_items:
            if not isinstance(item, EvidenceItem):
                raise TypeError("Case evidence must contain EvidenceItem values.")
            if item.case_id != self.case_id or item.run_id != self.run_id:
                raise ValueError("Evidence must belong to the case's run and case ID.")
            if item.evidence_id in evidence_ids:
                raise ValueError("Evidence IDs must be unique within a case.")
            evidence_ids.add(item.evidence_id)
        if self.client_identifier is not None and not isinstance(self.client_identifier, str):
            raise TypeError("Client identifier must be a string or None.")
        if not isinstance(self.human_review_required, bool):
            raise TypeError("Human review requirement must be a boolean.")


def _create_evidence_item(**values):
    return EvidenceItem(**values, _factory_token=_EVIDENCE_FACTORY_TOKEN)


def _create_investigation_case(**values):
    return InvestigationCase(**values, _factory_token=_CASE_FACTORY_TOKEN)
