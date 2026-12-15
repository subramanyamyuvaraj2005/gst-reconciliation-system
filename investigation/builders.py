from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import math
from typing import Any, Mapping, Optional, Tuple
from uuid import NAMESPACE_URL, uuid5

from .models import (
    CaseBuildError,
    EvidenceFact,
    EvidenceItem,
    EvidenceKind,
    EvidenceReferenceError,
    ExceptionType,
    InvestigationCase,
    MissingEvidenceError,
    SourceRowReference,
    UnsupportedExceptionError,
    _create_evidence_item,
    _create_investigation_case,
)


SOURCE_FIELDS = (
    "gstin",
    "invoice_number",
    "invoice_date",
    "taxable_value",
    "cgst",
    "sgst",
    "igst",
)

_FIELDS_BY_EXCEPTION = {
    ExceptionType.PURCHASE_REGISTER_ONLY: ("gstin", "invoice_number", "invoice_date"),
    ExceptionType.GSTR2B_ONLY: ("gstin", "invoice_number", "invoice_date"),
    ExceptionType.TAX_AMOUNT_MISMATCH: (
        "gstin", "invoice_number", "taxable_value", "cgst", "sgst", "igst",
    ),
    ExceptionType.INVOICE_DATE_MISMATCH: ("gstin", "invoice_number", "invoice_date"),
    ExceptionType.GSTIN_MISMATCH: ("gstin", "invoice_number"),
    ExceptionType.INVOICE_NUMBER_FORMATTING: ("gstin", "invoice_number"),
    ExceptionType.DUPLICATE_TRANSACTION: SOURCE_FIELDS,
    ExceptionType.MISSING_INVALID_DATA: SOURCE_FIELDS,
    ExceptionType.EXISTING_SPECIAL_CASE: SOURCE_FIELDS,
}

_SPECIAL_CASE_ID_FIELDS = {
    "duplicates": ("source_row_id", "candidate_row_id"),
    "split_bills": ("aggregate_row_id", "split_row_ids"),
    "amendments": ("original_record_id", "amended_record_id"),
    "special_routing": ("row_id",),
    "eligibility_routing": ("row_id",),
}

_SUPPORTED_DUPLICATE_CLASSIFICATIONS = {
    "EXACT_DUPLICATE",
    "NORMALIZED_DUPLICATE",
    "DUPLICATE_GSTIN_INVOICE",
    "DUPLICATE_INVOICE_NUMBER",
}
_SUPPORTED_ELIGIBILITY_ROUTES = {
    "ELIGIBILITY_DATA_INCOMPLETE",
    "ELIGIBILITY_REVIEW_REQUIRED",
    "POTENTIAL_ELIGIBILITY_ISSUE",
    "HUMAN_REVIEW_REQUIRED",
}

_SPECIAL_CASE_FACT_FIELDS = {
    "duplicates": ("duplicate_classification", "similarity_reason", "review_status"),
    "split_bills": ("aggregate_amount", "split_amounts", "review_status"),
    "amendments": ("relationship", "evidence_reason", "review_status"),
    "special_routing": ("routing_category", "detected_reasons"),
    "eligibility_routing": ("routing_category", "explanation"),
}

@dataclass(frozen=True)
class _RunContext:
    run_id: str
    row_id: str
    anchor: Mapping[str, Any]
    records_by_id: Mapping[str, Mapping[str, Any]]
    source_types_by_id: Mapping[str, str]
    linked_row_ids: Tuple[str, ...]
    matching_entry: Optional[Mapping[str, Any]]
    special_entries: Tuple[Tuple[str, Mapping[str, Any]], ...]


def _as_mapping(value, label):
    if not isinstance(value, Mapping):
        raise CaseBuildError(f"Active run is missing a valid {label}.")
    return value


def _as_records(value, label):
    if not isinstance(value, (list, tuple)):
        raise CaseBuildError(f"Active run is missing valid {label}.")
    if any(not isinstance(record, Mapping) for record in value):
        raise CaseBuildError(f"Active run contains an invalid {label} record.")
    return value


def _record_id(record):
    metadata = record.get("_metadata")
    if not isinstance(metadata, Mapping):
        return None
    record_id = metadata.get("internal_id")
    return record_id if isinstance(record_id, str) and record_id else None


def _entry_record_ids(kind, entry):
    values = []
    for field in _SPECIAL_CASE_ID_FIELDS[kind]:
        value = entry.get(field)
        if isinstance(value, str) and value:
            values.append(value)
        elif isinstance(value, (list, tuple)):
            values.extend(item for item in value if isinstance(item, str) and item)
    return tuple(dict.fromkeys(values))


def _special_entries_for_row(analysis, row_id):
    entries = []
    for kind in _SPECIAL_CASE_ID_FIELDS:
        values = analysis.get(kind, ())
        if not isinstance(values, (list, tuple)):
            raise CaseBuildError(f"Active run has an invalid {kind} analysis result.")
        for entry in values:
            if not isinstance(entry, Mapping):
                raise CaseBuildError(f"Active run has an invalid {kind} result.")
            if kind == "eligibility_routing" and entry.get("routing_category") == "MATCHED_BUT_ELIGIBILITY_NOT_DETERMINED":
                continue
            if row_id in _entry_record_ids(kind, entry) and _is_supported_special_entry(kind, entry):
                entries.append((kind, entry))
    return tuple(entries)


def _is_supported_special_entry(kind, entry):
    if kind == "duplicates":
        return (
            entry.get("duplicate_classification") in _SUPPORTED_DUPLICATE_CLASSIFICATIONS
            and len(_entry_record_ids(kind, entry)) == 2
        )
    if kind == "split_bills":
        return (
            len(_entry_record_ids(kind, entry)) >= 3
            and entry.get("aggregate_amount") is not None
            and entry.get("split_amounts") is not None
        )
    if kind == "amendments":
        return (
            len(_entry_record_ids(kind, entry)) == 2
            and entry.get("relationship") == "AMENDED_VERSION_MARKER"
            and isinstance(entry.get("evidence_reason"), str)
        )
    if kind == "special_routing":
        reasons = entry.get("detected_reasons")
        return (
            entry.get("routing_category") == "SPECIAL_HANDLING_REQUIRED"
            and isinstance(reasons, (list, tuple))
            and bool(reasons)
            and all(isinstance(reason, str) for reason in reasons)
        )
    if kind == "eligibility_routing":
        return (
            entry.get("routing_category") in _SUPPORTED_ELIGIBILITY_ROUTES
            and isinstance(entry.get("explanation"), str)
        )
    return False


def _matching_entry_for_row(matching, row_id):
    matches = matching.get("matches", ())
    if not isinstance(matches, (list, tuple)):
        raise CaseBuildError("Active run has invalid matching results.")
    found = []
    for match in matches:
        if not isinstance(match, Mapping):
            raise CaseBuildError("Active run contains an invalid matching result.")
        pr_record = match.get("pr_record")
        gstr_record = match.get("gstr_record")
        if not isinstance(pr_record, Mapping) or not isinstance(gstr_record, Mapping):
            raise CaseBuildError("Active run contains an incomplete matched pair.")
        if row_id in (_record_id(pr_record), _record_id(gstr_record)):
            found.append(match)
    if len(found) > 1:
        raise CaseBuildError("The selected source row has multiple deterministic matched pairs.")
    return found[0] if found else None


def _resolve_run_context(run_state, row_id):
    if not isinstance(run_state, Mapping):
        raise CaseBuildError("Provide the active deterministic reconciliation state.")
    if not isinstance(row_id, str) or not row_id:
        raise CaseBuildError("A source record ID from the active run is required.")

    result = _as_mapping(run_state.get("result"), "reconciliation result")
    metadata = _as_mapping(result.get("run_metadata"), "run metadata")
    run_id = metadata.get("run_id")
    if not isinstance(run_id, str) or not run_id:
        raise CaseBuildError("The active deterministic run has no valid run ID.")
    reconciled_records = _as_records(result.get("reconciled_records"), "reconciled records")
    pr_records = _as_records(run_state.get("pr_records"), "Purchase Register records")
    gstr_records = _as_records(run_state.get("gstr_records"), "GSTR-2B records")
    matching = _as_mapping(run_state.get("matching"), "matching results")
    analysis = _as_mapping(run_state.get("analysis"), "special-case analysis")

    records_by_id = {}
    source_types_by_id = {}
    for source_type, records in (("PR", pr_records), ("GSTR2B", gstr_records)):
        for record in records:
            record_id = _record_id(record)
            if record_id is None:
                raise MissingEvidenceError("A normalized source record has no source record ID.")
            if record_id in records_by_id:
                raise CaseBuildError("Source record IDs are not unique within the active run.")
            records_by_id[record_id] = record
            source_types_by_id[record_id] = source_type

    selected_rows = [
        row for row in reconciled_records
        if isinstance(row, Mapping) and row.get("source_row_id") == row_id
    ]
    if len(selected_rows) != 1:
        raise MissingEvidenceError("The selected source row is not uniquely present in this run.")
    anchor = selected_rows[0]
    if anchor.get("source_type") not in ("PR", "GSTR2B"):
        raise MissingEvidenceError("The selected reconciliation row has no valid source type.")
    if row_id not in records_by_id or source_types_by_id.get(row_id) != anchor.get("source_type"):
        raise MissingEvidenceError("The selected row does not resolve to an active source record.")
    details = anchor.get("record_details")
    if not isinstance(details, Mapping) or details is not records_by_id[row_id]:
        raise MissingEvidenceError("The selected reconciliation row has no matching source record.")

    matching_entry = _matching_entry_for_row(matching, row_id)
    special_entries = _special_entries_for_row(analysis, row_id)
    linked_ids = [row_id]

    matched_row_id = anchor.get("matched_row_id")
    if matched_row_id:
        if not isinstance(matched_row_id, str):
            raise MissingEvidenceError("The matched source record ID is invalid.")
        linked_ids.append(matched_row_id)
    if matching_entry is not None:
        for source_key in ("pr_record", "gstr_record"):
            linked_id = _record_id(matching_entry[source_key])
            if linked_id is None:
                raise MissingEvidenceError("A deterministic matching result has no source record ID.")
            if records_by_id.get(linked_id) is not matching_entry[source_key]:
                raise MissingEvidenceError("A matching result does not reference the active source record.")
            linked_ids.append(linked_id)
    for kind, entry in special_entries:
        linked_ids.extend(_entry_record_ids(kind, entry))

    linked_ids = tuple(dict.fromkeys(linked_ids))
    for linked_id in linked_ids:
        if linked_id not in records_by_id:
            raise MissingEvidenceError("A linked deterministic result references a missing source row.")

    return _RunContext(
        run_id=run_id,
        row_id=row_id,
        anchor=anchor,
        records_by_id=records_by_id,
        source_types_by_id=source_types_by_id,
        linked_row_ids=linked_ids,
        matching_entry=matching_entry,
        special_entries=special_entries,
    )


def _has_nonzero_existing_value(value):
    if value is None:
        return False
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return False
    return parsed.is_finite() and parsed != 0


def _exception_type(context):
    row = context.anchor
    bucket = row.get("primary_bucket")
    classification = row.get("matching_classification")

    if bucket == "DATA_QUALITY_REVIEW":
        details = row.get("record_details") or {}
        if not (details.get("validation_errors") or details.get("validation_warnings")):
            raise MissingEvidenceError("The data-quality result has no validation evidence.")
        return ExceptionType.MISSING_INVALID_DATA

    for kind, entry in context.special_entries:
        if kind == "duplicates" and entry.get("duplicate_classification") == "DUPLICATE_INVOICE_NUMBER":
            source_id, candidate_id = _entry_record_ids(kind, entry)
            source_gstin = context.records_by_id[source_id].get("gstin")
            candidate_gstin = context.records_by_id[candidate_id].get("gstin")
            if (
                isinstance(source_gstin, str)
                and source_gstin
                and isinstance(candidate_gstin, str)
                and candidate_gstin
                and source_gstin != candidate_gstin
            ):
                return ExceptionType.GSTIN_MISMATCH
    if any(kind == "duplicates" for kind, _ in context.special_entries):
        return ExceptionType.DUPLICATE_TRANSACTION

    if classification == "NORMALIZED_MATCH" or "NORMALIZED_INVOICE_FORMAT" in (row.get("secondary_flags") or ()):
        return ExceptionType.INVOICE_NUMBER_FORMATTING

    if bucket in ("MATCHED_WITH_VARIANCE", "PARTIAL_MATCH"):
        variances = row.get("variances")
        if not isinstance(variances, Mapping):
            raise MissingEvidenceError("The tax/value exception has no deterministic variances.")
        if any(_has_nonzero_existing_value(variances.get(field)) for field in ("taxable_value", "cgst", "sgst", "igst")):
            return ExceptionType.TAX_AMOUNT_MISMATCH

    if bucket == "TIMING_DIFFERENCE":
        timing = row.get("timing_info")
        if not isinstance(timing, Mapping) or timing.get("days_difference") in (None, 0, "0"):
            raise MissingEvidenceError("The timing exception has no deterministic date comparison.")
        return ExceptionType.INVOICE_DATE_MISMATCH

    if bucket == "NO_MATCH" and row.get("source_type") == "PR":
        return ExceptionType.PURCHASE_REGISTER_ONLY
    if bucket == "NO_MATCH" and row.get("source_type") == "GSTR2B":
        return ExceptionType.GSTR2B_ONLY
    if context.special_entries:
        return ExceptionType.EXISTING_SPECIAL_CASE

    raise UnsupportedExceptionError("AI investigation is not yet supported for this exception type.")


def _case_id(context, exception_type):
    value = f"{context.run_id}\x1f{context.row_id}\x1f{exception_type.value}"
    return str(uuid5(NAMESPACE_URL, value))


def serialize_evidence_value(value, field_name=None):
    if value is None:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    if field_name == "invoice_number" and not isinstance(value, str):
        raise MissingEvidenceError("Invoice identifiers must remain strings in investigation evidence.")
    if isinstance(value, str):
        return value
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    raise MissingEvidenceError("A deterministic evidence value has an unsupported type.")


def _fact_string(value):
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, (list, tuple)):
        values = [_fact_string(item) for item in value]
        return ", ".join(item for item in values if item is not None)
    return None


def _source_reference(context, record_id):
    record = context.records_by_id[record_id]
    metadata = record.get("_metadata")
    if not isinstance(metadata, Mapping):
        raise MissingEvidenceError("A source record has no source-row metadata.")
    source_file = metadata.get("source_file")
    source_row_num = metadata.get("source_row_num")
    sheet_name = metadata.get("sheet_name")
    if not isinstance(source_file, str) or not source_file:
        raise MissingEvidenceError("A source record has no source filename.")
    if isinstance(source_row_num, bool) or not isinstance(source_row_num, int) or source_row_num < 1:
        raise MissingEvidenceError("A source record has no valid source row number.")
    if sheet_name is not None and not isinstance(sheet_name, str):
        raise MissingEvidenceError("A source record has an invalid sheet name.")
    return SourceRowReference(
        source_record_id=record_id,
        source_type=context.source_types_by_id[record_id],
        source_file=source_file,
        source_row_num=source_row_num,
        sheet_name=sheet_name,
    )


def _special_facts(kind, entry):
    facts = []
    for key in _SPECIAL_CASE_FACT_FIELDS[kind]:
        if key not in entry:
            continue
        value = _fact_string(entry.get(key))
        if value is not None:
            facts.append(EvidenceFact(name=key, value=value))
    return tuple(facts)


class DeterministicEvidenceBuilder:
    """Build allow-listed evidence only from an active deterministic run."""

    def build(self, run_state, row_id):
        context = _resolve_run_context(run_state, row_id)
        exception_type = _exception_type(context)
        case_id = _case_id(context, exception_type)
        return self._build_for_context(context, exception_type, case_id)

    def _build_for_context(self, context, exception_type, case_id):
        evidence = []
        sequence = 0

        def add(kind, source_id, linked_ids, *, field_name=None, original=None, normalized=None, facts=()):
            nonlocal sequence
            sequence += 1
            evidence_id = f"{case_id}:E{sequence:04d}"
            evidence.append(_create_evidence_item(
                evidence_id=evidence_id,
                case_id=case_id,
                run_id=context.run_id,
                kind=kind,
                source_reference=_source_reference(context, source_id),
                linked_source_record_ids=tuple(linked_ids),
                field_name=field_name,
                original_value=original,
                normalized_value=normalized,
                facts=tuple(facts),
            ))

        field_names = _FIELDS_BY_EXCEPTION[exception_type]
        for record_id in context.linked_row_ids:
            record = context.records_by_id[record_id]
            metadata = record.get("_metadata") or {}
            raw_values = metadata.get("raw_values") or record.get("raw_values") or {}
            if not isinstance(raw_values, Mapping):
                raise MissingEvidenceError("A source row has invalid original-value metadata.")
            for field_name in field_names:
                if field_name not in record and field_name not in raw_values:
                    continue
                original = serialize_evidence_value(raw_values.get(field_name), field_name)
                normalized = serialize_evidence_value(record.get(field_name), field_name)
                add(
                    EvidenceKind.SOURCE_FIELD,
                    record_id,
                    (record_id,),
                    field_name=field_name,
                    original=original,
                    normalized=normalized,
                )

        row = context.anchor
        result_facts = [
            EvidenceFact("primary_bucket", str(row.get("primary_bucket", ""))),
        ]
        for key in ("matching_classification", "reason", "review_required"):
            value = _fact_string(row.get(key))
            if value is not None:
                result_facts.append(EvidenceFact(key, value))
        add(
            EvidenceKind.RECONCILIATION_RESULT,
            context.row_id,
            (context.row_id,),
            facts=tuple(result_facts),
        )

        if context.matching_entry is not None:
            match = context.matching_entry
            pr_id = _record_id(match["pr_record"])
            gstr_id = _record_id(match["gstr_record"])
            details = match.get("details") or {}
            if not isinstance(details, Mapping):
                raise MissingEvidenceError("The matching result has invalid comparison details.")
            match_facts = []
            for key in ("match_status", "explanation", "matched_fields", "unmatched_fields"):
                value = _fact_string(details.get(key, match.get(key)))
                if value is not None:
                    match_facts.append(EvidenceFact(key, value))
            variance = details.get("variance")
            if isinstance(variance, Mapping):
                for key in ("taxable_value", "date_days"):
                    value = _fact_string(variance.get(key))
                    if value is not None:
                        match_facts.append(EvidenceFact(f"variance.{key}", value))
            tolerance = details.get("tolerance_used")
            if isinstance(tolerance, Mapping):
                for key in ("version", "value_tolerance", "tax_tolerance", "date_tolerance_days"):
                    value = _fact_string(tolerance.get(key))
                    if value is not None:
                        match_facts.append(EvidenceFact(f"tolerance.{key}", value))
            add(
                EvidenceKind.MATCHING_RESULT,
                context.row_id,
                tuple(item for item in (pr_id, gstr_id) if item),
                facts=tuple(match_facts),
            )

        if exception_type == ExceptionType.MISSING_INVALID_DATA:
            details = row.get("record_details") or {}
            validation_facts = []
            for key in ("quality_status",):
                value = _fact_string(details.get(key))
                if value is not None:
                    validation_facts.append(EvidenceFact(key, value))
            for key in ("validation_errors", "validation_warnings"):
                value = _fact_string(details.get(key) or ())
                if value:
                    validation_facts.append(EvidenceFact(key, value))
            if not any(fact.name in ("validation_errors", "validation_warnings") for fact in validation_facts):
                raise MissingEvidenceError("The data-quality case has no source validation details.")
            add(
                EvidenceKind.VALIDATION_RESULT,
                context.row_id,
                (context.row_id,),
                facts=tuple(validation_facts),
            )

        if exception_type == ExceptionType.TAX_AMOUNT_MISMATCH:
            variances = row.get("variances") or {}
            if not isinstance(variances, Mapping):
                raise MissingEvidenceError("The reconciliation result has no valid variance evidence.")
            variance_facts = []
            for key in ("taxable_value", "cgst", "sgst", "igst"):
                value = _fact_string(variances.get(key))
                if value is not None:
                    variance_facts.append(EvidenceFact(key, value))
            if not variance_facts:
                raise MissingEvidenceError("The reconciliation result has no tax/value comparisons.")
            add(
                EvidenceKind.RECONCILIATION_RESULT,
                context.row_id,
                context.linked_row_ids,
                facts=tuple(variance_facts),
            )

        if exception_type == ExceptionType.INVOICE_DATE_MISMATCH:
            timing = row.get("timing_info")
            if not isinstance(timing, Mapping) or timing.get("days_difference") is None:
                raise MissingEvidenceError("The reconciliation result has no date comparison.")
            add(
                EvidenceKind.RECONCILIATION_RESULT,
                context.row_id,
                context.linked_row_ids,
                facts=(EvidenceFact(
                    "days_difference",
                    _fact_string(timing.get("days_difference")),
                ),),
            )

        for kind, entry in context.special_entries:
            facts = _special_facts(kind, entry)
            if not facts:
                continue
            linked_ids = _entry_record_ids(kind, entry)
            add(
                EvidenceKind.SPECIAL_CASE_RESULT,
                context.row_id,
                linked_ids,
                facts=(EvidenceFact("special_case_type", kind),) + facts,
            )

        if not evidence:
            raise MissingEvidenceError("No traceable evidence is available for this case.")
        return tuple(evidence)


class DeterministicCaseBuilder:
    """Create an investigation case only for a supported active-run exception."""

    def __init__(self, evidence_builder=None):
        self.evidence_builder = evidence_builder or DeterministicEvidenceBuilder()
        if not isinstance(self.evidence_builder, DeterministicEvidenceBuilder):
            raise TypeError("Case builder requires a deterministic evidence builder.")

    def build(self, run_state, row_id):
        context = _resolve_run_context(run_state, row_id)
        exception_type = _exception_type(context)
        case_id = _case_id(context, exception_type)
        evidence = self.evidence_builder._build_for_context(context, exception_type, case_id)
        if not evidence:
            raise MissingEvidenceError("No traceable evidence is available for this case.")

        references = tuple(
            _source_reference(context, record_id)
            for record_id in context.linked_row_ids
        )
        source_files = tuple(dict.fromkeys(reference.source_file for reference in references))
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        reconciliation_facts = [
            EvidenceFact("primary_bucket", str(context.anchor.get("primary_bucket", ""))),
        ]
        for key in ("matching_classification", "reason", "review_required"):
            value = _fact_string(context.anchor.get(key))
            if value is not None:
                reconciliation_facts.append(EvidenceFact(key, value))

        flags = context.anchor.get("secondary_flags") or ()
        if not isinstance(flags, (list, tuple)) or any(not isinstance(flag, str) for flag in flags):
            raise CaseBuildError("Reconciliation flags must be a sequence of strings.")

        return _create_investigation_case(
            case_id=case_id,
            run_id=context.run_id,
            row_id=context.row_id,
            exception_type=exception_type,
            primary_bucket=str(context.anchor.get("primary_bucket", "")),
            secondary_flags=tuple(flags),
            linked_row_ids=context.linked_row_ids,
            client_identifier=None,
            source_files=source_files,
            source_row_references=references,
            reconciliation_snapshot=tuple(reconciliation_facts),
            evidence_items=evidence,
            created_at=now,
            updated_at=now,
        )


def validate_evidence_reference(case, evidence_id):
    if not isinstance(case, InvestigationCase):
        raise EvidenceReferenceError("Evidence can only be resolved against an investigation case.")
    if not isinstance(evidence_id, str) or not evidence_id:
        raise EvidenceReferenceError("Evidence reference must be a non-empty ID.")
    for item in case.evidence_items:
        if item.evidence_id == evidence_id:
            if item.case_id != case.case_id or item.run_id != case.run_id:
                break
            return item
    raise EvidenceReferenceError("Evidence reference does not belong to this investigation case.")


def build_investigation_case(run_state, row_id):
    return DeterministicCaseBuilder().build(run_state, row_id)
