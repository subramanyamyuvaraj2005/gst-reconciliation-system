import csv
import hashlib
import io
import json
import logging
import os
import re
import tempfile
from datetime import datetime
from decimal import Decimal, InvalidOperation

import pandas as pd
import streamlit as st

try:
    from gst_reconciliation_system.ingestion.reader import GSTIngestionReader
    from gst_reconciliation_system.normalization.cleaner import GSTNormalizer
    from gst_reconciliation_system.matching.engine import MatchingEngine
    from gst_reconciliation_system.reconciliation.recon import ReconEngine
    from gst_reconciliation_system.reconciliation.period_tracker import PeriodTracker
    from gst_reconciliation_system.explanations.explainer import ExplanationEngine
    from gst_reconciliation_system.exports.followup import VendorFollowUpEngine
    from gst_reconciliation_system.exports.audit_exporter import AuditExportEngine
    from gst_reconciliation_system.rules.special_cases import SpecialCasesEngine
    from gst_reconciliation_system.investigation import (
        CaseBuildError,
        HumanReviewStatus,
        InvestigationEventType,
        InvestigationAuditExporter,
        InvestigationService,
        InvestigationStatus,
        OllamaAIProvider,
        OllamaProviderConfig,
        UnsupportedExceptionError,
        VerificationStatus,
        append_audit_event,
        build_investigation_case,
        create_audit_event,
        select_investigation_evidence_ids,
    )
except ModuleNotFoundError:
    from ingestion.reader import GSTIngestionReader
    from normalization.cleaner import GSTNormalizer
    from matching.engine import MatchingEngine
    from reconciliation.recon import ReconEngine
    from reconciliation.period_tracker import PeriodTracker
    from explanations.explainer import ExplanationEngine
    from exports.followup import VendorFollowUpEngine
    from exports.audit_exporter import AuditExportEngine
    from rules.special_cases import SpecialCasesEngine
    from investigation import (
        CaseBuildError,
        HumanReviewStatus,
        InvestigationEventType,
        InvestigationAuditExporter,
        InvestigationService,
        InvestigationStatus,
        OllamaAIProvider,
        OllamaProviderConfig,
        UnsupportedExceptionError,
        VerificationStatus,
        append_audit_event,
        build_investigation_case,
        create_audit_event,
        select_investigation_evidence_ids,
    )


LOGGER = logging.getLogger(__name__)
SUPPORTED_EXTENSIONS = (".csv", ".xlsx", ".xls")
PAGES = [
    "Overview",
    "Reconciliation",
    "Exceptions",
    "Special Cases",
    "Timing & Period",
    "Vendors",
    "Vendor Follow-up",
    "Audit Proof & Exports",
]
PAGE_ALIASES = {
    "Vendors": "Vendors",
    "Follow-up": "Vendor Follow-up",
    "Audit / Working Paper": "Audit Proof & Exports",
    "Audit Proof & Exports": "Audit Proof & Exports",
}
DEMO_FILING_PERIOD = "2025-11"
DEMO_FILES = {
    "PR": "demo_purchase_register.csv",
    "GSTR2B": "demo_gstr2b.csv",
}
STATUS_LABELS = {
    "MATCHED": "Matched",
    "PARTIAL_MATCH": "Partial Match",
    "TIMING_DIFFERENCE": "Timing Difference",
    "TIMING_MATCH": "Timing Difference",
    "NO_MATCH": "Unmatched",
    "UNMATCHED": "Unmatched",
    "MATCHED_WITH_VARIANCE": "Matched with Variance",
    "DATA_QUALITY_BLOCKED": "Data Quality Issue",
    "DATA_QUALITY_REVIEW": "Data Quality Review",
    "NEEDS_REVIEW": "Needs Review",
    "AMBIGUOUS_MATCH": "Multiple Possible Matches",
    "UNKNOWN": "Needs Review",
}

st.set_page_config(
    page_title="GST Reconciliation",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
    <style>
    :root { --ink: #172b43; --muted: #64748b; --line: #dce4ec; --surface: #fff; --canvas: #f4f6f9; --accent: #185b72; }
    [data-testid="stAppViewContainer"] { background: var(--canvas); color: var(--ink); }
    [data-testid="stHeader"] { background: transparent; }
    .block-container { max-width: 1560px; padding: 1.25rem 2rem 2.5rem; }
    h1, h2, h3 { color: var(--ink); letter-spacing: -0.025em; }
    h1 { font-size: 2rem; font-weight: 680; }
    h2, h3 { font-weight: 620; }
    [data-testid="stSidebar"] { background: #fff; border-right: 1px solid var(--line); }
    [data-testid="stSidebar"] [data-testid="stRadio"] label { padding: .18rem 0; }
    [data-testid="stMetric"] {
        background: var(--surface); border: 1px solid var(--line); border-radius: 9px;
        padding: .65rem .85rem;
    }
    [data-testid="stMetricLabel"] { color: var(--muted); font-size: .76rem; font-weight: 600; }
    [data-testid="stMetricValue"] { color: var(--ink); font-size: 1.42rem; }
    [data-testid="stVerticalBlockBorderWrapper"] { background: var(--surface); border-color: var(--line); border-radius: 9px; }
    div.stButton > button[kind="primary"] {
        background: var(--accent); border-color: var(--accent); font-weight: 600;
    }
    div.stButton > button { border-radius: 6px; border-color: #cbd5df; }
    [data-testid="stFileUploader"] { background: #fff; border: 1px solid var(--line); border-radius: 9px; padding: .45rem .65rem; }
    [data-testid="stDataFrame"] { border: 1px solid var(--line); border-radius: 8px; overflow: hidden; }
    [data-testid="stExpander"] { border-color: var(--line); border-radius: 8px; background: #fff; }
    .app-subtitle { color: var(--muted); margin-top: -.7rem; font-size: .98rem; }
    .muted-note { color: var(--muted); font-size: .88rem; }
    .eyebrow { color: var(--accent); font-size: .75rem; font-weight: 700; letter-spacing: .08em; text-transform: uppercase; }
    .empty-state { background: #fff; border: 1px solid var(--line); border-radius: 12px; padding: 1.5rem; }
    @media (max-width: 900px) { .block-container { padding-left: 1rem; padding-right: 1rem; } }
    </style>
    """,
    unsafe_allow_html=True,
)


def clear_investigation_state(run_id=None):
   st.session_state.investigation_events = ()
   st.session_state.investigation_cases = {}
   st.session_state.investigation_outcomes = {}
   st.session_state.investigation_run_id = run_id
   st.session_state.investigation_local_enabled = False
   st.session_state.investigation_selected_row_id = None


def initialize_session():
    defaults = {
        "uploads": {},
        "reconciliation": None,
        "upload_errors": {},
        "processing_status": "No reconciliation run yet",
        "upload_generation": 0,
        "nav_page": "Overview",
        "client_identifier": "",
        "filing_period": datetime.now().strftime("%Y-%m"),
        "run_context": None,
        "investigation_events": (),
        "investigation_cases": {},
        "investigation_outcomes": {},
        "investigation_run_id": None,
        "investigation_local_enabled": False,
        "investigation_selected_row_id": None,
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value
    result = st.session_state.reconciliation
    required_state = {"analysis", "accounting", "tolerance_info"}
    if result is None:
        if st.session_state.run_context:
            st.session_state.run_context = None
        clear_investigation_state()
    elif result is not None and (
        not required_state.issubset(result)
        or not st.session_state.run_context
    ):
        reset_reconciliation()
    else:
        active_run_id = result.get("result", {}).get("run_metadata", {}).get("run_id")
        if not active_run_id:
            reset_reconciliation()
        elif st.session_state.investigation_run_id != active_run_id:
            clear_investigation_state(active_run_id)
    st.session_state.nav_page = PAGE_ALIASES.get(st.session_state.nav_page, st.session_state.nav_page)
    if st.session_state.nav_page not in PAGES + ["Upload your own files"]:
        st.session_state.nav_page = "Overview"


def reset_reconciliation():
    for upload in st.session_state.get("uploads", {}).values():
        filepath = upload.get("filepath")
        if filepath and os.path.exists(filepath):
            try:
                os.unlink(filepath)
            except OSError:
                LOGGER.warning("Could not remove temporary upload file %s", filepath)
    st.session_state.uploads = {}
    st.session_state.reconciliation = None
    st.session_state.upload_errors = {}
    st.session_state.processing_status = "No reconciliation run yet"
    st.session_state.upload_generation += 1
    st.session_state.run_context = None
    clear_investigation_state()
    st.session_state.investigation_events = ()
    st.session_state.investigation_run_id = None
    st.session_state.client_identifier = ""
    st.session_state.filing_period = datetime.now().strftime("%Y-%m")
    st.session_state.nav_page = "Overview"


def select_page(page):
    st.session_state.nav_page = page


def save_uploaded_file(source_type, uploaded_file):
    content = uploaded_file.getvalue()
    if not content:
        return None, ["The uploaded file is empty."]

    digest = hashlib.sha256(content).hexdigest()
    existing = st.session_state.uploads.get(source_type)
    if existing and existing.get("sha256") == digest:
        return None, ["This identical file has already been uploaded for this source."]

    suffix = os.path.splitext(uploaded_file.name)[1].lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        return None, [f"Unsupported file extension: {suffix or '(none)'}. Use CSV or Excel."]

    filepath = None
    try:
        fd, filepath = tempfile.mkstemp(suffix=suffix, prefix="gst_upload_")
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)

        reader = GSTIngestionReader(filepath=filepath, source_type=source_type)
        records = reader.load_and_validate()
        if reader.errors:
            os.unlink(filepath)
            return None, reader.errors

        normalized = GSTNormalizer().normalize_records(records)
        return {
            "filename": uploaded_file.name,
            "filepath": filepath,
            "sha256": digest,
            "row_count": len(normalized),
            "records": normalized,
            "warnings": reader.warnings,
        }, []
    except Exception:
        if filepath and os.path.exists(filepath):
            os.unlink(filepath)
        raise


def as_decimal(value):
    if value is None or (isinstance(value, str) and not value.strip()):
        return Decimal("0")
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        return Decimal("0")
    return number if number.is_finite() else Decimal("0")


def record_gross_value(record):
    details = record.get("record_details", {})
    return sum(
        (abs(as_decimal(details.get(field))) for field in ("taxable_value", "cgst", "sgst", "igst")),
        Decimal("0"),
    )


def record_variance_value(record):
    variances = record.get("variances", {})
    return sum(
        (abs(as_decimal(variances.get(field))) for field in ("taxable_value", "cgst", "sgst", "igst")),
        Decimal("0"),
    )


def format_currency(value):
    return f"₹{as_decimal(value):,.2f}"


def status_label(value):
    status = str(value or "UNKNOWN")
    return STATUS_LABELS.get(status, status.replace("_", " ").strip().title())


def record_issue(record):
    status = record.get("primary_bucket")
    details = record.get("record_details", {})
    if status == "MATCHED":
        return "Invoice details and tax amounts match between the uploaded files."
    if status == "DATA_QUALITY_REVIEW":
        missing = []
        if not details.get("invoice_number"):
            missing.append("invoice number")
        if not details.get("gstin"):
            missing.append("supplier GSTIN")
        if not details.get("invoice_date"):
            missing.append("invoice date")
        fields = ", ".join(missing) if missing else "required invoice information"
        return f"{fields.title()} is missing or invalid; automated matching was not possible."
    if status == "TIMING_DIFFERENCE":
        days = (record.get("timing_info") or {}).get("days_difference")
        if days:
            return f"The invoice matched, but its dates differ by {abs(days)} days."
        return "The invoice appears across different reporting periods."
    if status == "MATCHED_WITH_VARIANCE":
        return ExplanationEngine().generate_explanation(record).replace("Record matched within standard tolerance parameters but exhibits monetary variances: ", "").rstrip(".")
    if status == "PARTIAL_MATCH":
        return record.get("reason") or "Some invoice details match, but other values differ."
    if status == "AMBIGUOUS_MATCH":
        return "More than one possible matching invoice was found; confirm the correct invoice."
    if status == "NO_MATCH" and record.get("source_type") == "PR":
        return "This Purchase Register invoice was not found in the uploaded GSTR-2B."
    if status == "NO_MATCH":
        return "This GSTR-2B invoice was not found in the uploaded Purchase Register."
    return "Review this invoice and its source details."


def record_impact(record):
    status = record.get("primary_bucket")
    source_type = record.get("source_type")
    if status == "DATA_QUALITY_REVIEW":
        return "This row was excluded from automated matching; review it before relying on the reconciliation."
    if status == "TIMING_DIFFERENCE":
        return "The invoice date differs between files, so confirm the correct reporting period."
    if status in ("MATCHED_WITH_VARIANCE", "PARTIAL_MATCH"):
        return "Differences may affect reconciliation totals; compare the invoice and tax amounts."
    if status == "NO_MATCH" and source_type == "PR":
        return "The uploaded supplier return does not confirm this Purchase Register invoice."
    if status == "NO_MATCH":
        return "This supplier-declared invoice was not found in the uploaded Purchase Register."
    if status == "AMBIGUOUS_MATCH":
        return "A single invoice cannot be confirmed until the possible matches are reviewed."
    return "No further review is indicated by the current reconciliation."


def record_recommendation(record):
    bucket = record.get("primary_bucket")
    source_type = record.get("source_type")
    if bucket == "DATA_QUALITY_REVIEW":
        details = record.get("record_details", {})
        if not details.get("gstin"):
            return "Confirm the supplier GSTIN against the tax invoice and update the source file."
        if not details.get("invoice_number"):
            return "Confirm the invoice number against the source document and correct the source file."
        errors = " ".join(details.get("validation_errors") or []).lower()
        if "gstin" in errors:
            return "Confirm the supplier GSTIN against the tax invoice and update the Purchase Register."
        if "invoice" in errors:
            return "Confirm the invoice number against the source document and correct the Purchase Register."
        return "Correct the required source fields and upload a revised file before relying on a match."
    if bucket == "TIMING_DIFFERENCE":
        return "Check the reporting period and confirm when the supplier document appears in GSTR-2B."
    if bucket in ("MATCHED_WITH_VARIANCE", "PARTIAL_MATCH"):
        return "Compare taxable value and each tax head with the source documents."
    if bucket == "AMBIGUOUS_MATCH":
        return "Review candidate invoices and determine the correct one-to-one assignment."
    if bucket == "NO_MATCH" and source_type == "PR":
        return "Check the invoice against the supplier's GSTR-2B declaration; do not assume why it is absent."
    if bucket == "NO_MATCH":
        return "Check whether this GSTR-2B entry belongs in the Purchase Register."
    return "No further action required."


def exception_category(record):
    bucket = record.get("primary_bucket")
    source_type = record.get("source_type")
    if bucket == "MATCHED_WITH_VARIANCE" or bucket == "PARTIAL_MATCH":
        return "Tax differences"
    if bucket == "NO_MATCH" and source_type == "PR":
        return "Missing in GSTR-2B"
    if bucket == "NO_MATCH" and source_type == "GSTR2B":
        return "Missing in Purchase Register"
    if bucket == "TIMING_DIFFERENCE":
        return "Timing / period difference"
    if bucket == "DATA_QUALITY_REVIEW":
        return "Data quality issue"
    if bucket == "AMBIGUOUS_MATCH":
        return "Other review-required case"
    return "Other review-required case"


def build_exception_summary(records, analysis, matching=None):
    summary = {
        "Tax differences": [],
        "Missing in GSTR-2B": [],
        "Missing in Purchase Register": [],
        "GSTIN mismatch": [],
        "Invoice / date mismatch": [],
        "Timing / period difference": [],
        "Duplicate": analysis.get("duplicates", []),
        "Data quality issue": [],
        "Special cases": analysis.get("special_routing", []),
        "Other review-required case": [],
    }
    gstin_mismatch_ids = set()
    if matching:
        gstr_by_id = {
            match["gstr_record"]["_metadata"]["internal_id"]: match["gstr_record"]
            for match in matching.get("matches", [])
        }
        for record in records:
            details = record.get("record_details", {}) or {}
            matched_row_id = record.get("matched_row_id")
            gstr = gstr_by_id.get(matched_row_id)
            if gstr and details.get("gstin") and gstr.get("gstin"):
                if details.get("gstin") != gstr.get("gstin"):
                    gstin_mismatch_ids.add(record.get("source_row_id"))
    for record in records:
        category = exception_category(record)
        if record.get("source_row_id") in gstin_mismatch_ids:
            summary["GSTIN mismatch"].append(record)
        elif record.get("matching_classification") == "PARTIAL_MATCH" and record.get("timing_info"):
            summary["Invoice / date mismatch"].append(record)
        elif category in summary:
            summary[category].append(record)
    return summary


def deterministic_tax_difference_amount(records):
    total = Decimal("0")
    for record in records:
        if record.get("source_type") == "PR":
            total += record_variance_value(record)
    return total


def build_vendor_summary(records, analysis):
    grouped = {}
    duplicate_ids = set()
    for duplicate in analysis.get("duplicates", []):
        duplicate_ids.update(
            value for value in (
                duplicate.get("source_row_id"),
                duplicate.get("candidate_row_id"),
            )
            if isinstance(value, str)
        )
    for record in records:
        if record.get("primary_bucket") == "MATCHED":
            continue
        details = record.get("record_details", {})
        gstin = details.get("gstin") or "GSTIN missing"
        row = grouped.setdefault(gstin, {
            "Vendor": details.get("vendor_name") or gstin,
            "Vendor GSTIN": gstin,
            "Exceptions": 0,
            "Tax difference amount": Decimal("0"),
            "Missing invoice count": 0,
            "Timing issues": 0,
            "Duplicate issues": 0,
            "Records affected": [],
        })
        row["Exceptions"] += 1
        row["Records affected"].append(record)
        if record.get("primary_bucket") in ("MATCHED_WITH_VARIANCE", "PARTIAL_MATCH"):
            row["Tax difference amount"] += record_variance_value(record)
        if record.get("primary_bucket") == "NO_MATCH" and record.get("source_type") == "PR":
            row["Missing invoice count"] += 1
        if record.get("primary_bucket") == "TIMING_DIFFERENCE":
            row["Timing issues"] += 1
        if record.get("source_row_id") in duplicate_ids:
            row["Duplicate issues"] += 1
    return list(grouped.values())


def present_vendor_draft(message):
    variance_pattern = (
        r"Monetary tax head variance detected \(Variances: "
        r"\{'taxable_value': '([^']*)', 'cgst': '([^']*)', "
        r"'sgst': '([^']*)', 'igst': '([^']*)'\}\)"
    )
    message = re.sub(
        variance_pattern,
        lambda match: (
            "Tax values differ "
            f"(Taxable Value: {match.group(1)}, CGST: {match.group(2)}, "
            f"SGST: {match.group(3)}, IGST: {match.group(4)})"
        ),
        message,
    )
    return message.replace("Invoice Ref:", "Invoice No.:").replace("Taxable:", "Taxable Value:")


def build_row_view(records):
    rows = []
    for record in records:
        details = record.get("record_details", {})
        errors = details.get("validation_errors") or []
        warnings = details.get("validation_warnings") or []
        rows.append({
            "Vendor": details.get("vendor_name") or details.get("gstin") or "Supplier not identified",
            "Source": "Purchase Register" if record.get("source_type") == "PR" else "GSTR-2B",
            "Status": status_label(record.get("primary_bucket")),
            "Invoice No.": details.get("invoice_number") or "Missing",
            "Supplier GSTIN": details.get("gstin") or "Missing",
            "Invoice Date": details.get("invoice_date") or "Missing",
            "Taxable Value": as_decimal(details.get("taxable_value")),
            "CGST": as_decimal(details.get("cgst")),
            "SGST": as_decimal(details.get("sgst")),
            "IGST": as_decimal(details.get("igst")),
            "Issue": record_issue(record),
            "Action": record_recommendation(record),
            "Review Impact": record_variance_value(record)
            if record.get("primary_bucket") in ("MATCHED_WITH_VARIANCE", "PARTIAL_MATCH")
            else record_gross_value(record),
            "Technical · Status Code": record.get("primary_bucket", "UNKNOWN"),
            "Technical · Record ID": record.get("source_row_id", ""),
            "Technical · File": (details.get("_metadata") or {}).get("source_file", ""),
            "Technical · Row": (details.get("_metadata") or {}).get("source_row_num", ""),
            "Technical · Validation": "; ".join(errors + warnings),
        })
    return pd.DataFrame(rows)


def build_source_evidence(record, matching):
    details = record.get("record_details", {}) or {}
    evidence = {
        "Vendor": details.get("vendor_name") or details.get("gstin") or "Supplier not identified",
        "Invoice No.": details.get("invoice_number") or "Missing",
        "Supplier GSTIN": details.get("gstin") or "Missing",
        "Invoice Date": details.get("invoice_date") or "Missing",
        "Taxable Value": details.get("taxable_value"),
        "CGST": details.get("cgst"),
        "SGST": details.get("sgst"),
        "IGST": details.get("igst"),
    }
    source_metadata = details.get("_metadata") or {}
    evidence["Source File"] = source_metadata.get("source_file", "")
    evidence["Source Row"] = source_metadata.get("source_row_num", "")
    matched_row_id = record.get("matched_row_id")
    evidence["Matched Source Row"] = matched_row_id or "Not applicable"
    if matched_row_id:
        for match in matching.get("matches", []):
            gstr = match.get("gstr_record", {})
            gstr_metadata = gstr.get("_metadata", {})
            if gstr_metadata.get("internal_id") == matched_row_id:
                evidence["GSTR-2B Invoice No."] = gstr.get("invoice_number") or "Missing"
                evidence["GSTR-2B Vendor"] = gstr.get("vendor_name") or gstr.get("gstin") or "Supplier not identified"
                evidence["GSTR-2B GSTIN"] = gstr.get("gstin") or "Missing"
                evidence["GSTR-2B Invoice Date"] = gstr.get("invoice_date") or "Missing"
                evidence["GSTR-2B Taxable Value"] = gstr.get("taxable_value")
                evidence["GSTR-2B CGST"] = gstr.get("cgst")
                evidence["GSTR-2B SGST"] = gstr.get("sgst")
                evidence["GSTR-2B IGST"] = gstr.get("igst")
                evidence["GSTR-2B Source File"] = gstr_metadata.get("source_file", "")
                evidence["GSTR-2B Source Row"] = gstr_metadata.get("source_row_num", "")
                break
    return evidence


def display_records(frame, *, height=440):
    if frame.empty:
        st.info("No records match this view.")
        return
    columns = [
        "Status", "Vendor", "Invoice No.", "Supplier GSTIN", "Invoice Date",
        "Taxable Value", "CGST", "SGST", "IGST", "Issue", "Action",
    ]
    widths = {
        "Status": "small",
        "Vendor": "medium",
        "Invoice No.": "small",
        "Supplier GSTIN": "medium",
        "Invoice Date": "small",
        "Taxable Value": "small",
        "CGST": "small",
        "SGST": "small",
        "IGST": "small",
        "Issue": "large",
        "Action": "large",
    }
    column_config = {
        name: st.column_config.Column(name, width=width)
        for name, width in widths.items()
        if name in frame.columns
    }
    for name in ("Taxable Value", "CGST", "SGST", "IGST"):
        if name in frame.columns:
            column_config[name] = st.column_config.NumberColumn(name, format="₹%.2f", width="small")
    st.dataframe(
        frame[[column for column in columns if column in frame.columns]],
        use_container_width=True,
        hide_index=True,
        height=height,
        column_config=column_config,
    )


def present_analysis_records(records):
    labels = {
        "source_row_id": "Technical · Source Record ID",
        "candidate_row_id": "Technical · Candidate Record ID",
        "row_id": "Technical · Record ID",
        "aggregate_row_id": "Technical · Combined Record ID",
        "split_row_ids": "Technical · Component Record IDs",
        "original_record_id": "Technical · Original Record ID",
        "amended_record_id": "Technical · Amended Record ID",
        "gstin": "Supplier GSTIN",
        "original_invoice_number": "Invoice No.",
        "normalized_invoice_number": "Technical · Normalised Invoice No.",
        "document_date": "Invoice Date",
        "monetary_values": "Technical · Tax Values",
        "similarity_reason": "Issue",
        "duplicate_classification": "Issue Category",
        "review_status": "Review Status",
        "aggregate_amount": "Combined Taxable Value",
        "split_amounts": "Component Values",
        "detected_reasons": "Additional Flags",
        "routing_category": "Review Route",
        "explanation": "Explanation",
        "relationship": "Relationship",
        "evidence_reason": "Evidence",
        "invoice_number": "Invoice No.",
        "taxable_value": "Taxable Value",
        "tax_total": "Total Tax",
    }
    translated_values = {
        "SPECIAL_HANDLING_REQUIRED": "Requires additional review",
        "ELIGIBILITY_DATA_INCOMPLETE": "Required details missing",
        "ELIGIBILITY_REVIEW_REQUIRED": "Manual review required",
        "MATCHED_BUT_ELIGIBILITY_NOT_DETERMINED": "Eligibility not determined",
        "POTENTIAL_ELIGIBILITY_ISSUE": "Potential issue to review",
        "HUMAN_REVIEW_REQUIRED": "Manual review required",
        "EXACT_DUPLICATE": "Exact duplicate",
        "NORMALIZED_DUPLICATE": "Duplicate after formatting",
        "DUPLICATE_GSTIN_INVOICE": "Repeated supplier invoice",
        "DUPLICATE_INVOICE_NUMBER": "Invoice number repeated",
        "AMENDED_VERSION_MARKER": "Possible amended invoice",
    }

    def readable(value):
        if isinstance(value, dict):
            return "; ".join(f"{key.replace('_', ' ').title()}: {item}" for key, item in value.items())
        if isinstance(value, list):
            return "; ".join(str(item) for item in value)
        if isinstance(value, str):
            return translated_values.get(value, status_label(value) if value.isupper() and "_" in value else value)
        return value

    rows = []
    for record in records:
        row = {}
        for key, value in record.items():
            label = labels.get(key, key.replace("_", " ").strip().title())
            if label.startswith("Technical ·") and key == "monetary_values":
                continue
            row[label] = readable(value)
        rows.append(row)
    return pd.DataFrame(rows)


def display_analysis_records(records):
    frame = present_analysis_records(records)
    if frame.empty:
        st.info("No records match this view.")
        return
    regular = [column for column in frame.columns if not column.startswith("Technical ·")]
    st.dataframe(frame[regular], use_container_width=True, hide_index=True)
    technical = [column for column in frame.columns if column.startswith("Technical ·")]
    if technical:
        with st.expander("Technical Details"):
            st.dataframe(frame[technical], use_container_width=True, hide_index=True)


def present_upload_error(error):
    field_labels = {
        "gstin": "Supplier GSTIN",
        "invoice_number": "Invoice No.",
        "invoice_date": "Invoice Date",
        "taxable_value": "Taxable Value",
        "cgst": "CGST",
        "sgst": "SGST",
        "igst": "IGST",
    }
    prefix = "Missing required column mapping for: "
    if error.startswith(prefix):
        field = error[len(prefix):].strip()
        return f"Required column “{field_labels.get(field, field.replace('_', ' ').title())}” was not found. Add it and upload the file again."
    if error.startswith("Ambiguous mapping for "):
        field = error.split("Ambiguous mapping for ", 1)[1].split(".", 1)[0]
        return f"More than one column could be used for {field_labels.get(field, field.replace('_', ' '))}. Keep only one matching column."
    if error.startswith("Row ") and " has invalid numeric format:" in error:
        row, remainder = error.split(": Column ", 1)
        field = remainder.split(" has invalid numeric format:", 1)[0].strip("' ")
        return f"{row}: {field_labels.get(field, field)} must contain a numeric value. Correct this cell and upload again."
    if error.startswith(("File unreadable:", "Error reading data block:")):
        return "The file could not be read. Check that it is not damaged or password-protected, then try again."
    if error.startswith("File does not exist:"):
        return "The uploaded file is no longer available. Upload it again."
    if error.startswith("Unsupported extension:"):
        return "This file format is not supported. Use CSV, XLSX or XLS."
    return error.replace("_", " ")


def render_record_detail(view, matching=None, records=None):
    if view.empty:
        return
    labels = [
        f"{row['Vendor']} · {row['Invoice No.']} · {row['Supplier GSTIN']} · {row['Status']}"
        for _, row in view.iterrows()
    ]
    selected = st.selectbox("Open a record", range(len(labels)), format_func=lambda index: labels[index])
    row = view.iloc[selected]
    with st.container(border=True):
        st.subheader(f"Invoice {row['Invoice No.']}")
        st.caption(f"{row['Status']} · {row['Source']}")
        detail_cols = st.columns(4)
        detail_cols[0].markdown(f"**Vendor**  \n{row['Vendor']}")
        detail_cols[1].markdown(f"**Supplier GSTIN**  \n{row['Supplier GSTIN']}")
        detail_cols[2].markdown(f"**Invoice date**  \n{row['Invoice Date']}")
        detail_cols[3].markdown(f"**Taxable value**  \n{format_currency(row['Taxable Value'])}")
        tax_cols = st.columns(3)
        for column, label in zip(tax_cols, ("CGST", "SGST", "IGST")):
            column.markdown(f"**{label}**  \n{format_currency(row[label])}")
        st.markdown(f"**Issue**  \n{row['Issue']}")
        st.markdown(f"**Recommended action**  \n{row['Action']}")
        source_record = None
        if records and matching:
            source_record = next(
                (item for item in records if item.get("source_row_id") == row["Technical · Record ID"]),
                None,
            )
        if source_record:
            st.markdown("**Why this was classified this way**")
            st.write(source_record.get("reason") or record_issue(source_record))
            variance_rows = [
                {
                    "Amount compared": label,
                    "Purchase Register less GSTR-2B": f"₹{as_decimal(value):+,.2f}",
                }
                for field, label in (
                    ("taxable_value", "Taxable value"),
                    ("cgst", "CGST"),
                    ("sgst", "SGST"),
                    ("igst", "IGST"),
                )
                for value in [source_record.get("variances", {}).get(field, "0")]
                if as_decimal(value) != 0
            ]
            if variance_rows:
                st.markdown("**Differences identified**")
                st.dataframe(pd.DataFrame(variance_rows), use_container_width=True, hide_index=True)
            timing_info = source_record.get("timing_info") or {}
            if timing_info.get("days_difference") is not None:
                st.caption(f"Invoice dates differ by {abs(timing_info['days_difference'])} day(s).")
        with st.expander("Source file and row"):
            technical = {
                "Source file": row["Technical · File"],
                "Source row": row["Technical · Row"],
                "Validation notes": row["Technical · Validation"],
            }
            st.json({key: value for key, value in technical.items() if value})
        if source_record:
            with st.expander("Source records and matching evidence"):
                evidence = build_source_evidence(source_record, matching)
                evidence.pop("Matched Source Row", None)
                st.dataframe(
                    pd.DataFrame([
                        {"Evidence detail": label, "Value": str(value)}
                        for label, value in evidence.items()
                        if value is not None and value != ""
                    ]),
                    use_container_width=True,
                    hide_index=True,
                )
                if source_record.get("matched_row_id"):
                    st.caption("A related GSTR-2B record is included above when a match was found.")
                elif source_record.get("source_type") == "PR":
                    st.info("No corresponding GSTR-2B record was found for this Purchase Register invoice.")


def create_csv(records, run_id, document_types):
    if not records:
        return ""
    export_records = []
    for record in records:
        row = dict(record)
        row["run_id"] = run_id
        details = row.get("record_details", {})
        internal_id = (details.get("_metadata") or {}).get("internal_id")
        row["document_type"] = document_types.get(internal_id, "Unknown")
        export_records.append(row)

    rows = AuditExportEngine().generate_reconciled_rows(export_records)
    if not rows:
        return ""
    field_labels = {
        "run_id": "Run Reference",
        "rule_version": "Technical · Rule Version",
        "row_id": "Technical · Source Record ID",
        "source_file": "Source File",
        "source_row": "Source Row",
        "raw_gstin": "Source GSTIN",
        "normalized_gstin": "Supplier GSTIN",
        "raw_invoice_number": "Source Invoice No.",
        "normalized_invoice_number": "Invoice No.",
        "document_type": "Document Type",
        "invoice_date": "Invoice Date",
        "taxable_amount": "Taxable Value",
        "cgst": "CGST",
        "sgst": "SGST",
        "igst": "IGST",
        "match_status": "Matching Result",
        "primary_bucket": "Reconciliation Status",
        "secondary_flags": "Additional Flags",
        "explanation": "Issue",
        "review_status": "Review Status",
    }
    value_labels = {
        "CLEAN": "No Review Required",
        "NORMALIZED_INVOICE_FORMAT": "Normalized Invoice Format",
    }
    rows = [
        {
            field_labels.get(key, key.replace("_", " ").title()):
                value_labels.get(value, status_label(value) if key in ("match_status", "primary_bucket", "review_status") else value)
            for key, value in row.items()
        }
        for row in rows
    ]
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=list(rows[0].keys()))
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue()


def present_audit_working_paper(manifest):
    source_labels = {"PR": "Purchase Register", "GSTR2B": "GSTR-2B"}
    files = [
        {
            "Source": source_labels.get(source, source),
            "File": details.get("filename", ""),
            "Records received": details.get("row_count", 0),
        }
        for source, details in manifest.get("input_files", {}).items()
    ]
    tolerance = manifest.get("matching_methodology", {})
    return {
        "Document": "GST Reconciliation Audit Working Paper",
        "Run reference": manifest.get("run_id", ""),
        "Prepared at": manifest.get("processed_at", manifest.get("timestamp", "")),
        "Client or entity": manifest.get("client_identifier") or "Not specified",
        "Filing period": manifest.get("filing_period", ""),
        "Source files": files,
        "Record completeness": {
            "Records received": manifest.get("accounting_check", {}).get("input_records", 0),
            "Records processed": manifest.get("accounting_check", {}).get("accounted_records", 0),
            "Records classified": manifest.get("records_accounted_for", 0),
            "Reconciliation entries": manifest.get("metrics", {}).get("output_reconciled_rows", 0),
        },
        "Reconciliation status summary": {
            status_label(status): count
            for status, count in manifest.get("bucket_distribution", {}).items()
        },
        "Integrity check": "Passed" if manifest.get("system_integrity_status") == "PASS" else "Review required",
        "Reconciliation report SHA-256": manifest.get("security_checksums", {}).get("reconciled_export_sha256", ""),
        "Matching tolerances": {
            "Value difference tolerance": tolerance.get("value_tolerance", ""),
            "Tax difference tolerance": tolerance.get("tax_tolerance", ""),
            "Invoice date tolerance (days)": tolerance.get("date_tolerance_days", ""),
        },
    }


def accounting_check(matching, pr_count, gstr_count):
    summary = matching["summary"]
    accounted = (
        2 * summary["matched_count"]
        + summary["unmatched_pr_count"]
        + summary["unmatched_gstr_count"]
    )
    expected = pr_count + gstr_count
    if accounted != expected:
        raise ValueError(f"Matching accounted for {accounted} of {expected} input records.")
    return {"input_records": expected, "accounted_records": accounted}


def load_demo_inputs():
    demo_directory = os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_data")
    normalizer = GSTNormalizer()
    records = {}
    input_files = {}
    for source_type, filename in DEMO_FILES.items():
        filepath = os.path.join(demo_directory, filename)
        reader = GSTIngestionReader(filepath=filepath, source_type=source_type)
        raw_records = reader.load_and_validate()
        if reader.errors:
            label = "Purchase Register" if source_type == "PR" else "GSTR-2B"
            raise ValueError(
                f"The bundled sample {label} could not be validated: {'; '.join(reader.errors)}"
            )
        normalized_records = normalizer.normalize_records(raw_records)
        supplier_names = pd.read_csv(filepath, dtype=str).get("Supplier Name")
        if supplier_names is not None:
            for record, supplier_name in zip(normalized_records, supplier_names):
                record["vendor_name"] = supplier_name
        records[source_type] = normalized_records
        with open(filepath, "rb") as handle:
            digest = hashlib.sha256(handle.read()).hexdigest()
        input_files[source_type] = {
            "filename": filename,
            "sha256": digest,
            "row_count": len(records[source_type]),
        }
    return records, input_files


def build_reconciliation_state(pr_records, gstr_records, progress=None):
    if progress:
        progress.write("✓ Reading and validating source records")
        progress.write("✓ Normalising GSTIN, invoice numbers, dates and tax values")
    matching_engine = MatchingEngine()
    matching = matching_engine.match_records(pr_records, gstr_records)
    if progress:
        progress.write("✓ Matching invoices and checking differences")
    reconciliation = ReconEngine().reconcile(pr_records, gstr_records, matching)
    accounting = accounting_check(matching, len(pr_records), len(gstr_records))
    if progress:
        progress.write("✓ Checking duplicates, timing and special review cases")
    analysis = SpecialCasesEngine().analyze_special_cases(
        reconciliation["reconciled_records"],
        pr_records,
        gstr_records,
    )
    if progress:
        progress.write("✓ Preparing summary, exceptions and audit evidence")
    return {
        "pr_records": pr_records,
        "gstr_records": gstr_records,
        "matching": matching,
        "result": reconciliation,
        "analysis": analysis,
        "accounting": accounting,
        "tolerance_info": matching_engine.get_tolerance_info(),
    }


def store_reconciliation(state, input_files, client_identifier, filing_period, demo_mode=False):
    st.session_state.reconciliation = state
    st.session_state.run_context = {
        "client_identifier": client_identifier,
        "filing_period": filing_period,
        "processed_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "input_files": input_files,
        "demo_mode": demo_mode,
    }
    clear_investigation_state(state["result"]["run_metadata"]["run_id"])
    st.session_state.processing_status = "Reconciliation completed"


def render_demo_landing():
    st.title("GST Reconciliation & Audit Workflow System")
    st.subheader("Interactive Demonstration")
    st.write(
        "Explore the complete GSTR-2B vs Purchase Register reconciliation workflow "
        "using prepared sample data. No upload required."
    )
    demo_col, upload_col = st.columns([1.25, 1])
    with demo_col:
        if st.button(
            "TRY SAMPLE RECONCILIATION",
            key="try_sample_reconciliation",
            type="primary",
            use_container_width=True,
        ):
            st.session_state.processing_status = "Processing"
            try:
                with st.status("Running the sample reconciliation", expanded=True) as progress:
                    sample_records, input_files = load_demo_inputs()
                    progress.write("✓ Loaded and validated synthetic sample files")
                    state = build_reconciliation_state(
                        sample_records["PR"],
                        sample_records["GSTR2B"],
                        progress,
                    )
                    store_reconciliation(
                        state,
                        input_files,
                        "",
                        DEMO_FILING_PERIOD,
                        demo_mode=True,
                    )
                    progress.update(label="Reconciliation complete", state="complete")
                st.rerun()
            except Exception as exc:
                st.session_state.processing_status = "Processing failed"
                LOGGER.exception("Sample reconciliation failed")
                st.error("The sample reconciliation could not be completed.")
                with st.expander("Technical details"):
                    st.code(f"{type(exc).__name__}: {exc}")
    with upload_col:
        st.button(
            "UPLOAD YOUR OWN FILES",
            key="open_upload_files",
            on_click=select_page,
            args=("Upload your own files",),
            use_container_width=True,
        )
    st.caption("Demo uses synthetic/sample data only. No client information is required.")


def render_header(has_results):
    left, right = st.columns([5, 1])
    with left:
        st.title("GST Reconciliation")
        st.markdown(
            '<p class="app-subtitle">Purchase Register vs GSTR-2B</p>',
            unsafe_allow_html=True,
        )
        context = st.session_state.get("run_context") or {}
        client = (
            ""
            if context.get("demo_mode")
            else context.get("client_identifier") or st.session_state.client_identifier
        )
        period = context.get("filing_period") or st.session_state.filing_period
        processed = context.get("processed_at")
        if has_results:
            caption = f"{client + '  ·  ' if client else ''}{period}  ·  Reconciliation complete"
            if processed:
                caption += f"  ·  Processed {processed}"
            st.caption(caption)
        elif client:
            st.caption(f"{client}  ·  {period}")
    if has_results:
        with right:
            st.write("")
            st.button(
                "New Reconciliation",
                key="header_new_reconciliation",
                on_click=reset_reconciliation,
                use_container_width=True,
            )
    st.divider()


def render_upload_screen():
    if not st.session_state.uploads:
        st.markdown(
            '<div class="empty-state"><div class="eyebrow">Ready when you are</div>'
            '<h3>No reconciliation run yet</h3>'
            '<p>Upload your Purchase Register and GSTR-2B to begin. Results are built only from your files.</p></div>',
            unsafe_allow_html=True,
        )
    st.subheader("Prepare a reconciliation")
    st.caption("Complete each step in order. Your files stay within this active session.")
    steps = st.columns(5)
    step_labels = ["1 · Upload Purchase Register", "2 · Upload GSTR-2B", "3 · Validate", "4 · Reconcile", "5 · Review Results"]
    for column, label in zip(steps, step_labels):
        column.markdown(f"**{label}**")
    col1, col2 = st.columns(2)
    with col1:
        st.text_input("Client or entity (optional)", key="client_identifier")
    with col2:
        st.text_input("Filing period (YYYY-MM)", key="filing_period")
    valid_period = re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", st.session_state.filing_period.strip()) is not None
    if not valid_period:
        st.error("Enter a filing period in YYYY-MM format (month 01–12).")

    generation = st.session_state.upload_generation
    upload_cols = st.columns(2)
    with upload_cols[0]:
        st.markdown("#### Step 1 — Purchase Register")
        pr_file = st.file_uploader(
            "Upload Purchase Register",
            type=["csv", "xlsx", "xls"],
            key=f"pr_uploader_{generation}",
            help="Required: GSTIN, invoice number, invoice date, taxable value and tax amounts.",
        )
    with upload_cols[1]:
        st.markdown("#### Step 2 — GSTR-2B")
        gstr_file = st.file_uploader(
            "Upload GSTR-2B",
            type=["csv", "xlsx", "xls"],
            key=f"gstr_uploader_{generation}",
            help="Required: GSTIN, invoice number, invoice date, taxable value and tax amounts.",
        )

    for source_type, uploaded_file in (("PR", pr_file), ("GSTR2B", gstr_file)):
        if uploaded_file is None or source_type in st.session_state.uploads:
            continue
        label = "Purchase Register" if source_type == "PR" else "GSTR-2B"
        try:
            upload, errors = save_uploaded_file(source_type, uploaded_file)
            if upload:
                st.session_state.uploads[source_type] = upload
                st.session_state.upload_errors.pop(source_type, None)
            else:
                st.session_state.upload_errors[source_type] = errors
        except Exception as exc:
            LOGGER.exception("Upload validation failed for %s", label)
            st.session_state.upload_errors[source_type] = [
                f"{label} could not be validated. Check that the file is readable and uses the required columns.",
                f"Technical detail: {type(exc).__name__}: {exc}",
            ]

    status_left, status_right = st.columns(2)
    for container, (label, source_type) in zip(
        (status_left, status_right),
        (("Purchase Register", "PR"), ("GSTR-2B", "GSTR2B")),
    ):
        with container:
            upload = st.session_state.uploads.get(source_type)
            errors = st.session_state.upload_errors.get(source_type, [])
            if upload:
                st.success(f"{label} validated · {upload['row_count']:,} records")
                st.caption(upload["filename"])
                for warning in upload["warnings"]:
                    st.warning(warning)
            elif errors:
                st.error(f"{label} could not be validated")
                for error in errors:
                    if error.startswith("Technical detail:"):
                        with st.expander("Technical details"):
                            st.code(error.removeprefix("Technical detail:").strip())
                    else:
                        st.write(present_upload_error(error))
            else:
                st.caption(f"{label} — awaiting upload")

    st.caption("Accepted formats: CSV, XLSX and XLS. Invoice identifiers retain leading zeros; for example, 0002 and 2 are different invoices.")

    can_run = {"PR", "GSTR2B"}.issubset(st.session_state.uploads) and valid_period
    validated = {"PR", "GSTR2B"}.issubset(st.session_state.uploads)
    st.markdown(("✓ Step 3 — Files validated" if validated else "Step 3 — Validate both files"))
    if st.button("RECONCILE", type="primary", disabled=not can_run, use_container_width=True):
        st.session_state.processing_status = "Processing"
        try:
            with st.status("Reconciling Purchase Register vs GSTR-2B", expanded=True) as progress:
                pr_records = st.session_state.uploads["PR"]["records"]
                gstr_records = st.session_state.uploads["GSTR2B"]["records"]
                state = build_reconciliation_state(pr_records, gstr_records, progress)
                input_files = {
                    source: {
                        "filename": upload["filename"],
                        "sha256": upload["sha256"],
                        "row_count": upload["row_count"],
                    }
                    for source, upload in st.session_state.uploads.items()
                }
                store_reconciliation(
                    state,
                    input_files,
                    st.session_state.client_identifier.strip(),
                    st.session_state.filing_period.strip(),
                )
                progress.update(label="Reconciliation complete", state="complete")
                st.rerun()
        except Exception as exc:
            st.session_state.processing_status = "Processing failed"
            LOGGER.exception("Reconciliation processing failed")
            st.error("The reconciliation could not be completed.")
            st.write("Confirm the uploaded files are valid and try again. Your uploaded data has not been replaced.")
            with st.expander("Technical details"):
                st.code(f"{type(exc).__name__}: {exc}")


def render_dashboard(state):
    result = state["result"]
    records = result["reconciled_records"]
    distribution = result["summary"]["bucket_distribution"]
    pr_count = result["summary"]["input_metrics"]["total_pr_rows"]
    gstr_count = result["summary"]["input_metrics"]["total_gstr_rows"]
    total_inputs = pr_count + gstr_count
    matched_pairs = state["matching"]["summary"]["matched_count"]
    no_match_pr = sum(1 for row in records if row["primary_bucket"] == "NO_MATCH" and row["source_type"] == "PR")
    no_match_gstr = sum(1 for row in records if row["primary_bucket"] == "NO_MATCH" and row["source_type"] == "GSTR2B")
    needs_attention = sum(
        1 for row in records
        if row.get("primary_bucket") != "MATCHED"
    )
    exception_summary = build_exception_summary(records, state["analysis"], state["matching"])
    tax_difference_amount = deterministic_tax_difference_amount(records)

    st.subheader("Reconciliation overview")
    if st.session_state.run_context.get("demo_mode"):
        timing_count = sum(1 for row in records if row["primary_bucket"] == "TIMING_DIFFERENCE")
        metric_values = [
            ("Total records", total_inputs),
            ("Matched", matched_pairs),
            ("Needs attention", needs_attention),
            ("Missing in GSTR-2B", no_match_pr),
            ("Missing in Purchase Register", no_match_gstr),
            ("Amount differences", format_currency(tax_difference_amount)),
            ("Duplicate flags", len(state["analysis"]["duplicates"])),
            ("Timing / special cases", f"{timing_count} / {len(state['analysis']['special_routing'])}"),
        ]
        st.success("Sample reconciliation completed")
        st.caption("The summary below is generated from the reconciliation run shown in the other workspaces.")
        metric_rows = (metric_values[:4], metric_values[4:])
        metric_columns = 4
    else:
        metric_values = [
            ("Records received", total_inputs),
            ("Matched", distribution.get("MATCHED", 0)),
            ("Needs attention", needs_attention),
            ("Tax differences", len(exception_summary["Tax differences"])),
            ("Missing in GSTR-2B", no_match_pr),
            ("Missing in Purchase Register", no_match_gstr),
        ]
        metric_rows = (metric_values[:3], metric_values[3:])
        metric_columns = 3
    for metric_row in metric_rows:
        metric_cols = st.columns(metric_columns)
        for column, (label, value) in zip(metric_cols, metric_row):
            column.metric(label, f"{value:,}" if isinstance(value, int) else value)

    accounted = state["accounting"]
    if accounted["accounted_records"] == accounted["input_records"]:
        st.success(
            f"{accounted['input_records']:,} records received  ·  "
            f"{accounted['accounted_records']:,} processed  ·  "
            f"{accounted['accounted_records']:,} classified"
        )
        st.caption(f"{matched_pairs:,} one-to-one invoice matches · All uploaded records are accounted for.")
    else:
        st.error("Not all uploaded records were accounted for. Do not rely on this run; contact your administrator.")

    review_pr_amount = sum(
        (record_gross_value(row) for row in records if row["source_type"] == "PR" and row.get("review_required")),
        Decimal("0"),
    )
    st.caption(
        f"Purchase Register value marked for review: {format_currency(review_pr_amount)}. "
        "A review-priority measure only; not a tax-credit or statutory exposure determination."
    )

    st.subheader("CA action required")
    data_quality = [r for r in records if r["primary_bucket"] == "DATA_QUALITY_REVIEW"]
    timing = [r for r in records if r["primary_bucket"] == "TIMING_DIFFERENCE"]
    variance = [r for r in records if r["primary_bucket"] in ("MATCHED_WITH_VARIANCE", "PARTIAL_MATCH")]
    unmatched = [r for r in records if r["primary_bucket"] == "NO_MATCH"]
    actions = [
        ("Data quality", data_quality, "Required invoice details are missing or invalid.", "Exceptions", "No data quality issues were identified."),
        ("Unmatched invoices", unmatched, "No corresponding invoice was found in the other uploaded file.", "Exceptions", "All invoices have a corresponding entry or are listed in another review category."),
        ("Tax or value differences", variance, "Invoice values or tax amounts differ and need comparison.", "Exceptions", "No tax or value differences were identified."),
        ("Timing differences", timing, "A corresponding invoice appears in a different period or has a date difference.", "Timing & Period", "No timing differences were identified."),
    ]
    action_cols = st.columns(2)
    for index, (label, group, explanation, target, empty_message) in enumerate(actions):
        container = action_cols[index % 2]
        with container:
            with st.container(border=True):
                st.markdown(f"**{label}**  ·  {len(group):,}")
                sample = group[0] if group else None
                if sample:
                    st.caption(f"**What is wrong?** {explanation}")
                    st.caption(f"**Why it matters:** {record_impact(sample)}")
                    st.caption(f"**Next step:** {record_recommendation(sample)}")
                    st.button(
                        "Review records",
                        key=f"dashboard_action_{target}_{label}",
                        on_click=select_page,
                        args=(target,),
                        use_container_width=True,
                    )
                else:
                    st.caption(empty_message)

    st.subheader("Source files")
    context = st.session_state.run_context
    file_rows = []
    for source, file_info in context["input_files"].items():
        file_rows.append({
            "Source": "Purchase Register" if source == "PR" else "GSTR-2B",
            "File": file_info["filename"],
            "Records": file_info["row_count"],
        })
    st.dataframe(pd.DataFrame(file_rows), use_container_width=True, hide_index=True)
    with st.expander("Technical Details · File fingerprints"):
        st.dataframe(
            pd.DataFrame([
                {"Source": "Purchase Register" if source == "PR" else "GSTR-2B", "SHA-256": info["sha256"]}
                for source, info in context["input_files"].items()
            ]),
            use_container_width=True,
            hide_index=True,
        )

    st.subheader("Priority records")
    view = build_row_view(records)
    priority = view[view["Technical · Status Code"] != "MATCHED"].head(8)
    if priority.empty:
        priority = view.head(8)
        st.caption("No items require review; showing matched invoices.")
    display_records(priority, height=360)
    if len(view) > len(priority):
        st.caption("Review the full reconciliation list for all records and matched invoices.")
    if st.session_state.run_context.get("demo_mode"):
        st.subheader("Explore the complete workflow")
        st.caption(
            "DATA → RECONCILIATION → EXCEPTIONS → INVESTIGATE EVIDENCE → PRIORITIZE "
            "→ VENDOR FOLLOW-UP → AUDIT PROOF / EXPORT"
        )
        st.caption("Use the workspace navigation to explore each step.")


def render_reconciliation(state):
    st.header("Reconciliation")
    records = state["result"]["reconciled_records"]
    view = build_row_view(records)
    st.caption(f"{len(view):,} reconciliation entries · Prioritised by value requiring review")

    filters = st.columns([1.2, 1.3, 1.3, 1.3, 1.2])
    code_to_label = {
        code: status_label(code)
        for code in view["Technical · Status Code"].dropna().unique()
    }
    status_options = ["All statuses"] + sorted(set(code_to_label.values()))
    source_options = ["Both sources", "Purchase Register", "GSTR-2B"]
    status = filters[0].selectbox("Status", status_options)
    source = filters[1].selectbox("Source", source_options)
    gstins = ["All suppliers"] + sorted(view["Supplier GSTIN"].dropna().unique().tolist())
    gstin = filters[2].selectbox("Supplier GSTIN", gstins)
    period_values = sorted(
        value[:7] for value in view["Invoice Date"].unique()
        if isinstance(value, str) and len(value) >= 7 and value != "Missing"
    )
    period_options = ["All periods"] + sorted(set(period_values))
    period = filters[3].selectbox("Invoice period", period_options)
    search = filters[4].text_input("Search invoices")

    filtered = view.copy()
    if status != "All statuses":
        filtered = filtered[filtered["Status"] == status]
    if source != "Both sources":
        filtered = filtered[filtered["Source"] == source]
    if gstin != "All suppliers":
        filtered = filtered[filtered["Supplier GSTIN"] == gstin]
    if period != "All periods":
        filtered = filtered[filtered["Invoice Date"].astype(str).str.startswith(period)]
    if search.strip():
        query = search.strip().lower()
        searchable = filtered[["Invoice No.", "Supplier GSTIN", "Issue", "Status", "Source"]].astype(str)
        mask = searchable.apply(lambda column: column.str.lower().str.contains(query, regex=False)).any(axis=1)
        filtered = filtered[mask]
    if not filtered.empty:
        filtered = filtered.sort_values("Review Impact", ascending=False, kind="stable")
    st.caption(f"{len(filtered):,} record(s) match the current filters.")
    display_records(filtered)
    st.subheader("Record detail")
    render_record_detail(filtered, state["matching"], records)
    with st.expander("Technical Details"):
        st.dataframe(
            filtered[[
                "Technical · Record ID", "Technical · File", "Technical · Row",
                "Technical · Validation", "Technical · Status Code",
            ]],
            use_container_width=True,
            hide_index=True,
        )
        st.json({
            "run_id": state["result"]["run_metadata"]["run_id"],
            "rule_version": state["tolerance_info"]["version"],
            "tolerance": state["tolerance_info"],
        })


def investigation_candidates(state):
    records = state["result"]["reconciled_records"]
    special_row_ids = set()
    for group_name in ("duplicates", "special_routing", "split_bills", "amendments"):
        for item in state["analysis"].get(group_name, []):
            for key in ("source_row_id", "row_id", "original_record_id", "amended_record_id"):
                value = item.get(key)
                if isinstance(value, str) and value:
                    special_row_ids.add(value)
            for key in ("split_row_ids", "linked_row_ids"):
                values = item.get(key) or ()
                if isinstance(values, (list, tuple)):
                    special_row_ids.update(value for value in values if isinstance(value, str))
    return [
        row for row in records
        if row.get("primary_bucket") != "MATCHED"
        or row.get("source_row_id") in special_row_ids
        or row.get("review_required")
    ]


def humanize_investigation_value(value):
    if not isinstance(value, str):
        return value
    return STATUS_LABELS.get(value, value.replace("_", " ").strip().title())


def render_investigation_evidence(case, evidence_ids):
    evidence_by_id = {item.evidence_id: item for item in case.evidence_items}
    field_labels = {
        "gstin": "Supplier GSTIN",
        "invoice_number": "Invoice No.",
        "invoice_date": "Invoice Date",
        "taxable_value": "Taxable Value",
        "cgst": "CGST",
        "sgst": "SGST",
        "igst": "IGST",
    }
    kind_labels = {
        "SOURCE_FIELD": "Source field",
        "RECONCILIATION_RESULT": "Reconciliation result",
        "MATCHING_RESULT": "Matching result",
        "VALIDATION_RESULT": "Validation result",
        "SPECIAL_CASE_RESULT": "Special-case result",
    }
    facts_labels = {
        "primary_bucket": "Reconciliation status",
        "matching_classification": "Matching classification",
        "reason": "Deterministic reason",
        "review_required": "Review required",
        "quality_status": "Data quality status",
        "validation_errors": "Validation notes",
        "validation_warnings": "Validation notes",
        "special_case_type": "Special-case type",
        "routing_category": "Handling category",
        "detected_reasons": "Detected reasons",
        "explanation": "Explanation",
        "match_status": "Matching result",
        "matched_fields": "Fields compared",
        "unmatched_fields": "Fields that differ",
        "variance.taxable_value": "Taxable value difference",
        "variance.date_days": "Invoice date difference",
        "tolerance.version": "Rule version",
        "tolerance.value_tolerance": "Value tolerance",
        "tolerance.tax_tolerance": "Tax tolerance",
        "tolerance.date_tolerance_days": "Date tolerance",
        "taxable_value": "Taxable Value difference",
        "cgst": "CGST difference",
        "sgst": "SGST difference",
        "igst": "IGST difference",
        "days_difference": "Difference in days",
        "duplicate_classification": "Duplicate classification",
        "similarity_reason": "Reason for similarity",
        "review_status": "Review status",
        "aggregate_amount": "Combined taxable value",
        "split_amounts": "Component values",
        "relationship": "Document relationship",
        "evidence_reason": "Reason recorded",
    }
    for evidence_id in evidence_ids:
        item = evidence_by_id.get(evidence_id)
        if item is None:
            continue
        label = kind_labels.get(item.kind.value, "Evidence")
        if item.field_name:
            label = field_labels.get(item.field_name, "Source field")
        source_label = (
            "Purchase Register"
            if item.source_reference.source_type == "PR"
            else "GSTR-2B"
        )
        st.markdown(f"**{label}** · {source_label} · Row {item.source_reference.source_row_num}")
        if item.field_name:
            st.text(f"{field_labels.get(item.field_name, 'Source field')}: {item.original_value or 'Missing'}")
            if item.normalized_value is not None and item.normalized_value != item.original_value:
                st.text(f"Normalized value: {item.normalized_value}")
        for fact in item.facts:
            fact_label = facts_labels.get(
                fact.name,
                "Supporting detail",
            )
            st.text(f"{fact_label}: {humanize_investigation_value(fact.value)}")
        with st.expander("Source reference"):
            st.text(f"Evidence ID: {item.evidence_id}")
            st.text(f"Source file: {item.source_reference.source_file}")
            if item.source_reference.sheet_name:
                st.text(f"Sheet: {item.source_reference.sheet_name}")


def render_investigation_history(case):
    events = [
        event for event in st.session_state.investigation_events
        if event.case_id == case.case_id and event.run_id == case.run_id
    ]
    if not events:
        st.caption("No investigation history for this record.")
        return
    event_labels = {
        InvestigationEventType.REQUESTED: "Investigation requested",
        InvestigationEventType.COMPLETED: "Investigation completed",
        InvestigationEventType.UNAVAILABLE: "Provider unavailable",
        InvestigationEventType.FAILED: "Investigation failed",
        InvestigationEventType.REVIEWED: "Human review completed",
    }
    history_rows = [
        {
            "Event": event_labels[event.event_type],
            "Time": event.timestamp,
            "Status": event.investigation_status.value.replace("_", " ").title(),
            "Verification": (
                event.verification_status.value.replace("_", " ").title()
                if event.verification_status else "Not completed"
            ),
            "Details": event.failure.message if event.failure else "",
        }
        for event in events
    ]
    st.dataframe(pd.DataFrame(history_rows), use_container_width=True, hide_index=True)


def render_investigation_outcome(case, outcome):
    st.subheader("Investigation result")
    if outcome.status == InvestigationStatus.UNAVAILABLE:
        st.info(outcome.failure.message)
    elif outcome.status == InvestigationStatus.FAILED:
        st.error(outcome.failure.message)
    elif outcome.response and outcome.verification:
        verification = outcome.verification
        st.markdown("**AI verification**")
        st.caption(
            f"{verification.status.value.replace('_', ' ').title()} · "
            f"Evidence strength: {verification.confidence.value.title()}"
        )
        st.text(verification.explanation)
        st.markdown("**AI finding**")
        if verification.status == VerificationStatus.VERIFIED:
            st.markdown("**Evidence-supported finding**")
            st.text(outcome.response.conclusion)
            for cause in outcome.response.possible_causes:
                st.text(f"Potential cause: {cause.statement}")
        elif verification.status == VerificationStatus.PARTIALLY_VERIFIED:
            st.warning("Some statements could not be fully grounded in the cited evidence.")
            st.text(outcome.response.conclusion)
            for cause in outcome.response.possible_causes:
                st.text(f"Unverified or partially supported possibility: {cause.statement}")
        elif verification.status == VerificationStatus.INSUFFICIENT_EVIDENCE:
            st.info(outcome.response.conclusion)
        else:
            st.error("The AI output was rejected and is not shown as a finding.")
            with st.expander("Rejected AI output"):
                st.text(outcome.response.conclusion)
                for cause in outcome.response.possible_causes:
                    st.text(cause.statement)

        if (
            verification.status in (
                VerificationStatus.VERIFIED,
                VerificationStatus.PARTIALLY_VERIFIED,
                VerificationStatus.INSUFFICIENT_EVIDENCE,
            )
            and outcome.response.next_step
        ):
            st.markdown("**Suggested next step**")
            st.text(outcome.response.next_step)

        evidence_ids = list(outcome.evidence_ids)
        with st.expander("Evidence supplied for this investigation"):
            render_investigation_evidence(case, evidence_ids)
        st.info("Human review is required. This result is not an accounting or tax approval.")
        reviewed = any(
            event.case_id == case.case_id
            and event.run_id == case.run_id
            and event.event_type == InvestigationEventType.REVIEWED
            for event in st.session_state.investigation_events
        )
        if reviewed:
            st.success("Human review recorded for this investigation.")
        elif st.button("Mark investigation reviewed", key=f"review_investigation_{case.row_id}"):
            review_event = create_audit_event(
                case,
                InvestigationEventType.REVIEWED,
                evidence_ids=outcome.evidence_ids,
                investigation_status=InvestigationStatus.COMPLETED,
                verification_status=verification.status,
                human_review_status=HumanReviewStatus.REVIEWED,
            )
            st.session_state.investigation_events = append_audit_event(
                st.session_state.investigation_events,
                review_event,
            )
            st.rerun()

        with st.expander("Technical details"):
            st.text(f"Run ID: {case.run_id}")
            st.text(f"Case ID: {case.case_id}")
            if outcome.response.provider_metadata:
                st.text(f"Provider: {outcome.response.provider_metadata.provider_name}")
                if outcome.response.provider_metadata.model_name:
                    st.text(f"Model: {outcome.response.provider_metadata.model_name}")
    st.subheader("Investigation history")
    render_investigation_history(case)


def render_investigation_panel(state):
    candidates = investigation_candidates(state)
    st.divider()
    st.header("Investigate an exception")
    st.caption(
        "Choose a record to review. Investigation runs only after local AI is enabled "
        "and you select Investigate Why."
    )
    if not candidates:
        st.info("There are no exception records available for investigation in this run.")
        return

    record_by_id = {
        row["source_row_id"]: row
        for row in candidates
        if isinstance(row.get("source_row_id"), str) and row["source_row_id"]
    }
    if not record_by_id:
        st.info("This run has no stable source record IDs available for investigation.")
        return
    if st.session_state.investigation_selected_row_id not in record_by_id:
        st.session_state.investigation_selected_row_id = next(iter(record_by_id))

    def option_label(row_id):
        row = record_by_id[row_id]
        details = row.get("record_details", {})
        invoice = details.get("invoice_number") or "Missing invoice number"
        source = "Purchase Register" if row.get("source_type") == "PR" else "GSTR-2B"
        return f"{invoice} · {source} · {status_label(row.get('primary_bucket'))}"

    selected_row_id = st.selectbox(
        "Select a record",
        list(record_by_id),
        format_func=option_label,
        key="investigation_selected_row_id",
    )
    selected_record = record_by_id[selected_row_id]
    details = selected_record.get("record_details", {})
    with st.container(border=True):
        st.markdown("**Deterministic result**")
        st.markdown("**Invoice No.**")
        st.text(details.get("invoice_number") or "Missing")
        info_cols = st.columns(3)
        info_cols[0].markdown("**Supplier GSTIN**")
        info_cols[0].text(details.get("gstin") or "Missing")
        info_cols[1].markdown("**Invoice date**")
        info_cols[1].text(details.get("invoice_date") or "Missing")
        info_cols[2].markdown("**Reconciliation status**")
        info_cols[2].text(status_label(selected_record.get("primary_bucket")))
        st.markdown("**Issue**")
        st.text(record_issue(selected_record))
        st.markdown("**Recommended action**")
        st.text(record_recommendation(selected_record))

    st.checkbox(
        "Enable local AI investigation for this reconciliation",
        key="investigation_local_enabled",
    )
    st.caption(
        "When enabled and you click Investigate Why, only the selected case's structured evidence "
        "is sent to local Ollama at 127.0.0.1:11434 using gemma2:2b. Uploaded files, other rows, "
        "and Streamlit session state are not sent."
    )
    if st.button(
        "Investigate Why",
        type="primary",
        disabled=not st.session_state.investigation_local_enabled,
        key=f"investigate_{selected_row_id}",
    ):
        try:
            case = build_investigation_case(state, selected_row_id)
        except UnsupportedExceptionError:
            st.warning("AI investigation is not yet supported for this exception type.")
        except CaseBuildError:
            st.error("This record does not have enough deterministic evidence for investigation.")
        else:
            provider = OllamaAIProvider(OllamaProviderConfig(
                enabled=True,
                endpoint="http://127.0.0.1:11434",
                model="gemma2:2b",
                timeout_seconds=180,
            ))
            execution = InvestigationService().investigate(
                case,
                provider,
                evidence_ids=select_investigation_evidence_ids(case),
                audit_events=st.session_state.investigation_events,
            )
            st.session_state.investigation_cases[selected_row_id] = case
            st.session_state.investigation_outcomes[selected_row_id] = execution.outcome
            st.session_state.investigation_events = execution.audit_events

    cached_case = st.session_state.investigation_cases.get(selected_row_id)
    cached_outcome = st.session_state.investigation_outcomes.get(selected_row_id)
    if cached_case and cached_outcome:
        render_investigation_outcome(cached_case, cached_outcome)
    elif not st.session_state.investigation_local_enabled:
        st.info("Local investigation is off. No AI provider is called until you enable it and click Investigate Why.")


def render_exceptions(state):
    result = state["result"]
    records = result["reconciled_records"]
    analysis = state["analysis"]
    st.header("Exceptions")
    st.caption("Review the issue, why it matters, and the recommended next step.")

    quality_rows = [r for r in records if r["primary_bucket"] == "DATA_QUALITY_REVIEW"]
    pr_unmatched = [r for r in records if r["primary_bucket"] == "NO_MATCH" and r["source_type"] == "PR"]
    gstr_unmatched = [r for r in records if r["primary_bucket"] == "NO_MATCH" and r["source_type"] == "GSTR2B"]
    variance_rows = [r for r in records if r["primary_bucket"] in ("MATCHED_WITH_VARIANCE", "PARTIAL_MATCH")]
    timing_rows = [r for r in records if r["primary_bucket"] == "TIMING_DIFFERENCE"]
    ambiguous_rows = [r for r in records if r["primary_bucket"] == "AMBIGUOUS_MATCH"]

    summaries = [
        ("Data quality issues", quality_rows),
        ("Unmatched Purchase Register", pr_unmatched),
        ("Unmatched GSTR-2B", gstr_unmatched),
        ("Tax or value differences", variance_rows),
        ("Timing differences", timing_rows),
        ("Duplicate invoices", analysis["duplicates"]),
    ]
    for row_start in (0, 3):
        metric_cols = st.columns(3)
        for container, (label, group) in zip(metric_cols, summaries[row_start:row_start + 3]):
            container.metric(label, f"{len(group):,}")

    tabs = st.tabs(["Data quality", "Purchase Register", "GSTR-2B", "Tax differences", "Timing", "Duplicates", "Other"])
    with tabs[0]:
        if quality_rows:
            display_records(build_row_view(quality_rows))
        else:
            st.info("No data quality issues were identified in this run.")
    with tabs[1]:
        display_records(build_row_view(pr_unmatched))
    with tabs[2]:
        display_records(build_row_view(gstr_unmatched))
    with tabs[3]:
        display_records(build_row_view(variance_rows))
    with tabs[4]:
        display_records(build_row_view(timing_rows))
    with tabs[5]:
        display_analysis_records(analysis["duplicates"])
    with tabs[6]:
        display_records(build_row_view(ambiguous_rows))
        special_rows = analysis["special_routing"]
        if special_rows:
            st.subheader("Additional review flags")
            display_analysis_records(special_rows)
    duplicate_ids = {
        row_id
        for duplicate in analysis["duplicates"]
        for row_id in (duplicate.get("source_row_id"), duplicate.get("candidate_row_id"))
        if row_id
    }
    review_records = [
        record for record in records
        if record.get("primary_bucket") != "MATCHED"
        or record.get("source_row_id") in duplicate_ids
    ]
    st.subheader("Open an exception")
    st.caption("Select an item to review its source record, matching evidence and suggested next step.")
    if review_records:
        render_record_detail(build_row_view(review_records), state["matching"], records)
    else:
        st.info("No exceptions or special review cases were identified.")
    render_investigation_panel(state)


def render_special_cases(state):
    result = state["result"]
    analysis = state["analysis"]
    records = result["reconciled_records"]
    st.header("Special cases")
    st.caption("Flags are review signals, not findings of non-compliance or eligibility decisions.")
    tabs = st.tabs(["Duplicate invoices", "Data quality", "Document types & zero tax", "Possible split invoices"])
    with tabs[0]:
        if analysis["duplicates"]:
            display_analysis_records(analysis["duplicates"])
        else:
            st.info("No duplicate invoice groups were identified.")
        if analysis["amendments"]:
            st.subheader("Possible amended invoices")
            display_analysis_records(analysis["amendments"])
    with tabs[1]:
        quality = [row for row in records if row["primary_bucket"] == "DATA_QUALITY_REVIEW"]
        if quality:
            display_records(build_row_view(quality))
        else:
            st.info("No data quality issues were identified in this run.")
        if analysis["special_routing"]:
            st.subheader("Additional review flags")
            display_analysis_records(analysis["special_routing"])
    with tabs[2]:
        type_rows = []
        for record in records:
            details = record["record_details"]
            internal_id = (details.get("_metadata") or {}).get("internal_id")
            document_type = analysis["document_types"].get(internal_id, "Unknown")
            tax_total = sum(
                (as_decimal(details.get(field)) for field in ("cgst", "sgst", "igst")),
                Decimal("0"),
            )
            type_rows.append({
                "Source": "Purchase Register" if record["source_type"] == "PR" else "GSTR-2B",
                "Invoice No.": details.get("invoice_number") or "Missing",
                "Supplier GSTIN": details.get("gstin") or "Missing",
                "Document Type": document_type,
                "Taxable Value": as_decimal(details.get("taxable_value")),
                "Total Tax": tax_total,
                "Review Status": status_label(record["primary_bucket"]),
            })
        types_view = pd.DataFrame(type_rows)
        doc_filter = st.multiselect(
            "Filter document or tax type",
            ["Credit Note", "Debit Note", "Amendment", "Unknown", "Zero tax"],
        )
        if doc_filter:
            selected = pd.Series(False, index=types_view.index)
            if "Zero tax" in doc_filter:
                selected |= types_view["Total Tax"] == 0
            selected |= types_view["Document Type"].isin([item for item in doc_filter if item != "Zero tax"])
            types_view = types_view[selected]
        st.dataframe(types_view, use_container_width=True, hide_index=True)
    with tabs[3]:
        st.info("These invoices may represent a split bill. Review the source documents; no records have been combined.")
        display_analysis_records(analysis["split_bills"])


def render_period_timing(state):
    result = state["result"]
    context = st.session_state.run_context
    st.header("Timing & period")
    period = st.text_input("Filing period to review (YYYY-MM)", value=context["filing_period"], key="timing_period")
    st.caption("See how invoice dates relate to the selected filing period and GSTR-2B results.")
    st.info(
        "Period indicators help organise review only. They are not a determination of tax-credit eligibility."
    )
    valid_period = re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", period.strip()) is not None
    if not valid_period:
        st.error("Enter a filing period in YYYY-MM format (month 01–12).")
        return
    tracker = PeriodTracker(current_filing_period=period)
    rows = []
    for record in result["reconciled_records"]:
        details = record["record_details"]
        timing_status = tracker.determine_timing_status(details.get("invoice_date") or "", period)
        risk_labels = {
            "LOW_RISK": "No timing concern indicated",
            "FUTURE_REPORTING_SUPPLIER": "Invoice date is after the selected period",
            "EXPIRED_ITC_LIMIT": "Beyond configured review threshold",
            "HIGH_AGING_WARN": "Older invoice — review reporting period",
            "UNKNOWN_DATES": "Date unavailable or not recognised",
        }
        rows.append({
            "Source": "Purchase Register" if record["source_type"] == "PR" else "GSTR-2B",
            "Invoice No.": details.get("invoice_number") or "Missing",
            "Supplier GSTIN": details.get("gstin") or "Missing",
            "Invoice Date": details.get("invoice_date") or "Missing",
            "Filing Period": period,
            "Reconciliation Status": status_label(record["primary_bucket"]),
            "Period Difference (Months)": timing_status["aging_months"],
            "Period Review": risk_labels.get(timing_status["compliance_risk"], "Review period dates"),
        })
    timing_view = pd.DataFrame(rows)
    if timing_view.empty:
        st.info("No invoice records are available for period review.")
    else:
        st.dataframe(timing_view, use_container_width=True, hide_index=True)
    st.caption("Supplier IMS actions are not received or stored by this application.")


def render_vendors(state):
    st.header("Vendors")
    st.caption("Review exceptions grouped by supplier GSTIN. Supplier names are not required inputs.")
    vendor_rows = build_vendor_summary(
        state["result"]["reconciled_records"],
        state["analysis"],
    )
    if not vendor_rows:
        st.info("No vendor review items were identified in this run.")
        return
    vendor_rows.sort(key=lambda row: (-row["Exceptions"], -row["Tax difference amount"]))
    table_rows = []
    for row in vendor_rows:
        table_rows.append({
            "Vendor": row["Vendor"],
            "Vendor GSTIN": row["Vendor GSTIN"],
            "Exceptions": row["Exceptions"],
            "Tax difference amount": format_currency(row["Tax difference amount"]),
            "Missing in GSTR-2B": row["Missing invoice count"],
            "Timing issues": row["Timing issues"],
            "Duplicate issues": row["Duplicate issues"],
        })
    st.dataframe(pd.DataFrame(table_rows), use_container_width=True, hide_index=True)
    selected_gstin = st.selectbox(
        "Open vendor",
        [row["Vendor GSTIN"] for row in vendor_rows],
    )
    selected = next(row for row in vendor_rows if row["Vendor GSTIN"] == selected_gstin)
    st.subheader(f"{selected['Vendor']} · {selected_gstin}")
    metric_cols = st.columns(4)
    metric_cols[0].metric("Exceptions", selected["Exceptions"])
    metric_cols[1].metric("Missing invoices", selected["Missing invoice count"])
    metric_cols[2].metric("Timing issues", selected["Timing issues"])
    metric_cols[3].metric("Duplicate issues", selected["Duplicate issues"])
    display_records(build_row_view(selected["Records affected"]), height=360)


def render_followups(state):
    result = state["result"]
    context = st.session_state.run_context
    engine = VendorFollowUpEngine({"company_name": context.get("client_identifier") or "Our Enterprise"})
    grouped = engine.group_records_for_followup(result["reconciled_records"])
    st.header("Vendor follow-up")
    st.caption("Review and edit each supplier draft before sending. Suppliers are grouped by GSTIN because supplier names are not required input fields.")
    if not grouped:
        st.info("No supplier follow-up items were identified in this run.")
        return
    for gstin, followup_records in grouped.items():
        total_amount = sum((record_gross_value(row) for row in followup_records), Decimal("0"))
        with st.container(border=True):
            vendor_name = followup_records[0]["record_details"].get("vendor_name") or "Vendor"
            st.markdown(f"**{vendor_name}**  \nSupplier GSTIN: {gstin}")
            c1, c2 = st.columns(2)
            c1.metric("Invoices for follow-up", len(followup_records))
            c2.metric("Purchase Register value", format_currency(total_amount))
            display_records(build_row_view(followup_records), height=320)
            draft = engine.draft_message(gstin, followup_records)
            st.text_area(
                f"Supplier follow-up draft · {gstin}",
                value=present_vendor_draft(draft["draft_message"]),
                height=220,
                key=f"followup_{gstin}",
            )


def render_exports(state):
    result = state["result"]
    records = result["reconciled_records"]
    analysis = state["analysis"]
    run_id = result["run_metadata"]["run_id"]
    doc_types = analysis["document_types"]
    exporter = VendorFollowUpEngine({"company_name": st.session_state.run_context.get("client_identifier") or "Our Enterprise"})
    st.header("Audit proof & exports")
    st.caption("Downloads are prepared from this reconciliation run only.")
    st.subheader("Investigation audit")
    investigation_events = tuple(
        event for event in st.session_state.investigation_events
        if event.run_id == run_id
    )
    try:
        investigation_csv = InvestigationAuditExporter().generate_csv(
            investigation_events,
            run_id,
        )
    except (TypeError, ValueError) as error:
        LOGGER.error(
            "Could not prepare the investigation audit export (%s)",
            type(error).__name__,
        )
        st.error("The investigation audit could not be prepared. Reconciliation exports remain available.")
        with st.expander("Technical details"):
            st.text(type(error).__name__)
    else:
        if investigation_csv:
            st.download_button(
                "Download Investigation Audit",
                data=investigation_csv,
                file_name=f"investigation_audit_{run_id}.csv",
                mime="text/csv",
                key="download_investigation_audit",
                use_container_width=True,
            )
            st.caption(
                "This separate file contains investigation history and evidence references, "
                "not uploaded source documents."
            )
        else:
            st.caption("No investigation events are available for this reconciliation.")
    st.divider()
    choices = [
        "Full Reconciliation Data",
        "Exception Report",
        "Tax Differences",
        "Unmatched Purchase Register",
        "Unmatched GSTR-2B",
        "Missing in GSTR-2B",
        "Missing in Purchase Register",
        "Timing Differences",
        "Data Quality Issues",
        "Duplicate Invoices",
        "Vendor Follow-up Report",
        "Audit Working Paper",
    ]
    choice = st.selectbox("Choose a report", choices)

    selected_records = records
    if choice == "Exception Report":
        selected_records = [row for row in records if row.get("review_required")]
    elif choice == "Tax Differences":
        selected_records = [
            row for row in records
            if row["primary_bucket"] in ("MATCHED_WITH_VARIANCE", "PARTIAL_MATCH")
        ]
    elif choice == "Unmatched Purchase Register":
        selected_records = [row for row in records if row["source_type"] == "PR" and row["primary_bucket"] == "NO_MATCH"]
    elif choice == "Unmatched GSTR-2B":
        selected_records = [row for row in records if row["source_type"] == "GSTR2B" and row["primary_bucket"] == "NO_MATCH"]
    elif choice == "Missing in GSTR-2B":
        selected_records = [row for row in records if row["source_type"] == "PR" and row["primary_bucket"] == "NO_MATCH"]
    elif choice == "Missing in Purchase Register":
        selected_records = [row for row in records if row["source_type"] == "GSTR2B" and row["primary_bucket"] == "NO_MATCH"]
    elif choice == "Timing Differences":
        selected_records = [row for row in records if row["primary_bucket"] == "TIMING_DIFFERENCE"]
    elif choice == "Data Quality Issues":
        selected_records = [row for row in records if row["primary_bucket"] == "DATA_QUALITY_REVIEW"]
    elif choice == "Duplicate Invoices":
        duplicate_ids = set()
        for duplicate in analysis["duplicates"]:
            for key in ("source_row_id", "candidate_row_id"):
                value = duplicate.get(key)
                if isinstance(value, str):
                    duplicate_ids.add(value)
        selected_records = [
            row for row in records
            if row.get("source_row_id") in duplicate_ids
        ]
    elif choice == "Vendor Follow-up Report":
        selected_records = [
            row for row in records if exporter.should_follow_up(row)
        ]

    if choice == "Audit Working Paper":
        csv_content = create_csv(records, run_id, doc_types)
        checksum = hashlib.sha256(csv_content.encode("utf-8")).hexdigest() if csv_content else ""
        manifest = AuditExportEngine().generate_manifest(
            run_id,
            checksum,
            len(state["pr_records"]),
            len(state["gstr_records"]),
            len(records),
        )
        manifest.update({
            "client_identifier": st.session_state.run_context.get("client_identifier") or None,
            "filing_period": st.session_state.run_context["filing_period"],
            "processed_at": st.session_state.run_context["processed_at"],
            "input_files": st.session_state.run_context["input_files"],
            "matching_methodology": state["tolerance_info"],
            "accounting_check": state["accounting"],
            "bucket_distribution": result["summary"]["bucket_distribution"],
            "records_accounted_for": state["accounting"]["accounted_records"],
        })
        working_paper = present_audit_working_paper(manifest)
        st.markdown("Includes input totals, processing counts, file fingerprints and reconciliation integrity checks.")
        summary_cols = st.columns(3)
        completeness = working_paper["Record completeness"]
        summary_cols[0].metric("Records received", f"{completeness['Records received']:,}")
        summary_cols[1].metric("Records processed", f"{completeness['Records processed']:,}")
        summary_cols[2].metric("Integrity check", working_paper["Integrity check"])
        st.subheader("Source files")
        st.dataframe(pd.DataFrame(working_paper["Source files"]), use_container_width=True, hide_index=True)
        st.subheader("Reconciliation status summary")
        st.dataframe(
            pd.DataFrame([
                {"Status": status, "Records": count}
                for status, count in working_paper["Reconciliation status summary"].items()
            ]),
            use_container_width=True,
            hide_index=True,
        )
        with st.expander("Technical Details · Run reference, fingerprints and tolerances"):
            st.caption(f"Run reference: {working_paper['Run reference']}")
            st.caption(f"Reconciliation report SHA-256: {working_paper['Reconciliation report SHA-256']}")
            tolerance_rows = [
                {"Setting": label, "Value": value}
                for label, value in working_paper["Matching tolerances"].items()
            ]
            st.dataframe(pd.DataFrame(tolerance_rows), use_container_width=True, hide_index=True)
        st.download_button(
            "Download Audit Working Paper (JSON)",
            data=json.dumps(working_paper, indent=2),
            file_name=f"audit_working_paper_{run_id}.json",
            mime="application/json",
            use_container_width=True,
        )
        return

    st.metric("Records in this report", f"{len(selected_records):,}")
    if not selected_records:
        st.info("No records meet this report selection. No empty file was generated.")
        return
    csv_content = create_csv(selected_records, run_id, doc_types)
    if not csv_content:
        st.error("This report could not be prepared. Please try again or contact your administrator.")
        return
    st.download_button(
        f"Download {choice}",
        data=csv_content,
        file_name=f"{choice.lower().replace(' ', '_')}_{run_id}.csv",
        mime="text/csv",
        use_container_width=True,
    )
    st.caption("CSV fields are escaped against spreadsheet formula execution.")


initialize_session()

has_results = st.session_state.reconciliation is not None
page_options = PAGES if has_results else ["Overview", "Upload your own files"]
if st.session_state.nav_page not in page_options:
    st.session_state.nav_page = "Overview"

st.sidebar.title("GST Reconciliation")
st.sidebar.caption("Purchase Register vs GSTR-2B")
if has_results:
    st.sidebar.button(
        "New Reconciliation",
        on_click=reset_reconciliation,
        use_container_width=True,
    )
page = st.sidebar.radio("Workspace", page_options, key="nav_page")

if has_results or page != "Overview":
    render_header(has_results)

if not has_results:
    if page == "Overview":
        render_demo_landing()
    else:
        render_upload_screen()
else:
    state = st.session_state.reconciliation
    if page == "Overview":
        render_dashboard(state)
    elif page == "Reconciliation":
        render_reconciliation(state)
    elif page == "Exceptions":
        render_exceptions(state)
    elif page == "Vendors":
        render_vendors(state)
    elif page == "Special Cases":
        render_special_cases(state)
    elif page == "Timing & Period":
        render_period_timing(state)
    elif page == "Vendor Follow-up" or page == "Follow-up":
        render_followups(state)
    elif page == "Audit Proof & Exports" or page == "Audit / Working Paper":
        render_exports(state)
