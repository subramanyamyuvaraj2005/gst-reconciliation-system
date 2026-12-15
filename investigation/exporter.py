import csv
import io
import json

try:
    from gst_reconciliation_system.exports.audit_exporter import AuditExportEngine
except ModuleNotFoundError:
    from exports.audit_exporter import AuditExportEngine

from .audit import InvestigationAuditEvent


_EVENT_LABELS = {
    "REQUESTED": "Investigation requested",
    "COMPLETED": "Investigation completed",
    "UNAVAILABLE": "Provider unavailable",
    "FAILED": "Investigation failed",
    "REVIEWED": "Human review completed",
}
_INVESTIGATION_STATUS_LABELS = {
    "NOT_STARTED": "Not started",
    "RUNNING": "Running",
    "COMPLETED": "Completed",
    "UNAVAILABLE": "Unavailable",
    "FAILED": "Failed",
}
_VERIFICATION_STATUS_LABELS = {
    "PENDING": "Pending",
    "VERIFIED": "Verified",
    "PARTIALLY_VERIFIED": "Partially verified",
    "REJECTED": "Rejected",
    "INSUFFICIENT_EVIDENCE": "Insufficient evidence",
}
_EXCEPTION_LABELS = {
    "PURCHASE_REGISTER_ONLY": "Not found in GSTR-2B",
    "GSTR2B_ONLY": "Not found in Purchase Register",
    "TAX_AMOUNT_MISMATCH": "Tax amount difference",
    "INVOICE_DATE_MISMATCH": "Invoice date difference",
    "GSTIN_MISMATCH": "GSTIN difference",
    "INVOICE_NUMBER_FORMATTING": "Invoice number format review",
    "DUPLICATE_TRANSACTION": "Duplicate transaction",
    "MISSING_INVALID_DATA": "Missing or invalid data",
    "EXISTING_SPECIAL_CASE": "Existing special case",
}


class InvestigationAuditExporter:
    """Create a separate CSV audit file without changing reconciliation exports."""

    fieldnames = (
        "Run Reference",
        "Case Reference",
        "Source Record Reference",
        "Exception Type",
        "Event",
        "Event Time",
        "Investigation Status",
        "Verification Status",
        "Evidence References",
        "Investigator Conclusion",
        "Possible Causes",
        "Checks Performed",
        "Missing Evidence",
        "Suggested Next Step",
        "Verification Explanation",
        "Verification Issues",
        "Evidence Strength",
        "Human Review Required",
        "Human Review Status",
        "Provider",
        "Model",
        "Failure Stage",
        "Failure Category",
        "Failure Details",
        "Retryable",
    )

    def __init__(self):
        self._csv_exporter = AuditExportEngine()

    def generate_csv(self, events, run_id):
        if not isinstance(run_id, str) or not run_id:
            raise ValueError("A reconciliation run reference is required.")
        if not isinstance(events, (list, tuple)) or any(
            not isinstance(event, InvestigationAuditEvent) for event in events
        ):
            raise TypeError("Investigation export requires validated audit events.")
        if any(event.run_id != run_id for event in events):
            raise ValueError("Investigation export cannot combine reconciliation runs.")
        if not events:
            return ""

        rows = [self._row(event) for event in events]
        output = io.StringIO(newline="")
        writer = csv.DictWriter(output, fieldnames=self.fieldnames)
        writer.writeheader()
        writer.writerows(rows)
        return output.getvalue()

    def _row(self, event):
        response = event.response
        verification = event.verification
        failure = event.failure
        metadata = event.provider_metadata
        causes = []
        if response:
            causes = [
                {
                    "statement": cause.statement,
                    "evidence_references": list(cause.evidence_references),
                }
                for cause in response.possible_causes
            ]
        values = {
            "Run Reference": event.run_id,
            "Case Reference": event.case_id,
            "Source Record Reference": event.row_id,
            "Exception Type": _EXCEPTION_LABELS.get(
                event.exception_type,
                "Other review item",
            ),
            "Event": _EVENT_LABELS[event.event_type.value],
            "Event Time": event.timestamp,
            "Investigation Status": _INVESTIGATION_STATUS_LABELS[event.investigation_status.value],
            "Verification Status": (
                _VERIFICATION_STATUS_LABELS[event.verification_status.value]
                if event.verification_status else ""
            ),
            "Evidence References": json.dumps(list(event.evidence_ids), ensure_ascii=False),
            "Investigator Conclusion": response.conclusion if response else "",
            "Possible Causes": json.dumps(causes, ensure_ascii=False),
            "Checks Performed": json.dumps(
                list(response.checks_performed) if response else [],
                ensure_ascii=False,
            ),
            "Missing Evidence": json.dumps(
                list(response.missing_evidence) if response else [],
                ensure_ascii=False,
            ),
            "Suggested Next Step": response.next_step if response and response.next_step else "",
            "Verification Explanation": verification.explanation if verification else "",
            "Verification Issues": json.dumps(
                list(verification.contradictions) if verification else [],
                ensure_ascii=False,
            ),
            "Evidence Strength": verification.confidence.value.title() if verification else "",
            "Human Review Required": "Yes",
            "Human Review Status": (
                "Reviewed"
                if event.human_review_status.value == "REVIEWED"
                else "Pending"
            ),
            "Provider": metadata.provider_name if metadata else "",
            "Model": metadata.model_name if metadata and metadata.model_name else "",
            "Failure Stage": (
                failure.stage.value.replace("_", " ").title() if failure else ""
            ),
            "Failure Category": (
                failure.code.value.replace("_", " ").title() if failure else ""
            ),
            "Failure Details": failure.message if failure else "",
            "Retryable": (
                "Yes" if failure and failure.retryable
                else "No" if failure else ""
            ),
        }
        return {
            field: self._csv_exporter.escape_csv_field(value)
            for field, value in values.items()
        }
