import copy
import unittest
from pathlib import Path

try:
    from gst_reconciliation_system.ingestion.reader import GSTIngestionReader
    from gst_reconciliation_system.investigation import (
        DeterministicCaseBuilder,
        EvidenceItem,
        EvidenceReferenceError,
        EvidenceKind,
        ExceptionType,
        MissingEvidenceError,
        UnsupportedExceptionError,
        build_investigation_case,
        serialize_evidence_value,
        validate_evidence_reference,
    )
    from gst_reconciliation_system.matching.engine import MatchingEngine
    from gst_reconciliation_system.normalization.cleaner import GSTNormalizer
    from gst_reconciliation_system.reconciliation.recon import ReconEngine
    from gst_reconciliation_system.rules.special_cases import SpecialCasesEngine
except ModuleNotFoundError:
    from ingestion.reader import GSTIngestionReader
    from investigation import (
        DeterministicCaseBuilder,
        EvidenceItem,
        EvidenceReferenceError,
        EvidenceKind,
        ExceptionType,
        MissingEvidenceError,
        UnsupportedExceptionError,
        build_investigation_case,
        serialize_evidence_value,
        validate_evidence_reference,
    )
    from matching.engine import MatchingEngine
    from normalization.cleaner import GSTNormalizer
    from reconciliation.recon import ReconEngine
    from rules.special_cases import SpecialCasesEngine


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def build_run(pr_filename, gstr_filename):
    pr_reader = GSTIngestionReader(str(PROJECT_ROOT / "test_data" / pr_filename), "PR")
    gstr_reader = GSTIngestionReader(str(PROJECT_ROOT / "test_data" / gstr_filename), "GSTR2B")
    pr_raw = pr_reader.load_and_validate()
    gstr_raw = gstr_reader.load_and_validate()
    if pr_reader.errors or gstr_reader.errors:
        raise AssertionError(pr_reader.errors + gstr_reader.errors)

    normalizer = GSTNormalizer()
    pr_records = normalizer.normalize_records(pr_raw)
    gstr_records = normalizer.normalize_records(gstr_raw)
    matching = MatchingEngine().match_records(pr_records, gstr_records)
    result = ReconEngine().reconcile(pr_records, gstr_records, matching)
    analysis = SpecialCasesEngine().analyze_special_cases(
        result["reconciled_records"],
        pr_records,
        gstr_records,
    )
    return {
        "pr_records": pr_records,
        "gstr_records": gstr_records,
        "matching": matching,
        "result": result,
        "analysis": analysis,
        "accounting": {
            "input_records": len(pr_records) + len(gstr_records),
            "accounted_records": len(pr_records) + len(gstr_records),
        },
        "tolerance_info": MatchingEngine().get_tolerance_info(),
    }


class TestInvestigationPhaseA(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture_run = build_run("fail_pr_recon.csv", "clean_gstr2b.csv")
        cls.clean_run = build_run("clean_pr.csv", "clean_gstr2b.csv")
        cls.missing_invoice_row = next(
            row for row in cls.fixture_run["result"]["reconciled_records"]
            if row["source_type"] == "PR"
            and row["record_details"].get("invoice_number") is None
        )
        cls.invalid_date_row = next(
            row for row in cls.fixture_run["result"]["reconciled_records"]
            if row["source_type"] == "PR"
            and row["record_details"].get("invoice_number") == "REC-FAIL-02"
        )

    def test_builds_case_from_supported_exception_and_uses_active_run_id(self):
        case = build_investigation_case(self.fixture_run, self.missing_invoice_row["source_row_id"])

        self.assertEqual(self.fixture_run["result"]["run_metadata"]["run_id"], case.run_id)
        self.assertEqual(self.missing_invoice_row["source_row_id"], case.row_id)
        self.assertEqual(ExceptionType.MISSING_INVALID_DATA, case.exception_type)
        self.assertEqual("DATA_QUALITY_REVIEW", case.primary_bucket)
        self.assertTrue(case.human_review_required)

    def test_case_source_reference_matches_active_source_row(self):
        case = DeterministicCaseBuilder().build(
            self.fixture_run,
            self.missing_invoice_row["source_row_id"],
        )
        reference = next(
            item for item in case.source_row_references
            if item.source_record_id == case.row_id
        )
        record = next(
            item for item in self.fixture_run["pr_records"] + self.fixture_run["gstr_records"]
            if item["_metadata"]["internal_id"] == case.row_id
        )

        self.assertEqual(record["_metadata"]["source_file"], reference.source_file)
        self.assertEqual(record["_metadata"]["source_row_num"], reference.source_row_num)
        self.assertEqual("PR", reference.source_type)

    def test_evidence_is_traceable_to_active_rows_and_fields(self):
        case = DeterministicCaseBuilder().build(
            self.fixture_run,
            self.invalid_date_row["source_row_id"],
        )
        source_records = {
            record["_metadata"]["internal_id"]: record
            for record in self.fixture_run["pr_records"] + self.fixture_run["gstr_records"]
        }
        reference_by_id = {
            reference.source_record_id: reference
            for reference in case.source_row_references
        }

        self.assertTrue(case.evidence_items)
        for item in case.evidence_items:
            self.assertEqual(case.run_id, item.run_id)
            self.assertEqual(case.case_id, item.case_id)
            self.assertIn(item.source_reference.source_record_id, reference_by_id)
            self.assertEqual(
                item.source_reference,
                reference_by_id[item.source_reference.source_record_id],
            )
            self.assertTrue(set(item.linked_source_record_ids).issubset(reference_by_id))
            if item.kind == EvidenceKind.SOURCE_FIELD:
                record = source_records[item.source_reference.source_record_id]
                raw_values = record["_metadata"]["raw_values"]
                self.assertEqual(item.original_value, raw_values.get(item.field_name))
                self.assertEqual(
                    item.normalized_value,
                    serialize_evidence_value(record.get(item.field_name), item.field_name),
                )

    def test_invoice_original_and_normalized_values_are_preserved(self):
        case = DeterministicCaseBuilder().build(
            self.fixture_run,
            self.invalid_date_row["source_row_id"],
        )
        invoice_evidence = next(
            item for item in case.evidence_items
            if item.kind == EvidenceKind.SOURCE_FIELD
            and item.source_reference.source_record_id == case.row_id
            and item.field_name == "invoice_number"
        )

        self.assertEqual("REC-FAIL-02", invoice_evidence.original_value)
        self.assertEqual("REC-FAIL-02", invoice_evidence.normalized_value)

    def test_invoice_evidence_serialization_never_coerces_identifiers(self):
        with_leading_zero = serialize_evidence_value("0002", "invoice_number")
        without_leading_zero = serialize_evidence_value("2", "invoice_number")

        self.assertEqual("0002", with_leading_zero)
        self.assertEqual("2", without_leading_zero)
        self.assertNotEqual(with_leading_zero, without_leading_zero)
        with self.assertRaises(MissingEvidenceError):
            serialize_evidence_value(2, "invoice_number")

    def test_evidence_ids_are_scoped_to_their_case(self):
        first_case = DeterministicCaseBuilder().build(
            self.fixture_run,
            self.missing_invoice_row["source_row_id"],
        )
        another_run = build_run("fail_pr_recon.csv", "clean_gstr2b.csv")
        second_case = DeterministicCaseBuilder().build(
            another_run,
            self.missing_invoice_row["source_row_id"],
        )
        first_evidence = first_case.evidence_items[0]

        self.assertNotEqual(first_case.case_id, second_case.case_id)
        self.assertNotEqual(first_evidence.evidence_id, second_case.evidence_items[0].evidence_id)
        self.assertIs(
            first_evidence,
            validate_evidence_reference(first_case, first_evidence.evidence_id),
        )
        with self.assertRaises(EvidenceReferenceError):
            validate_evidence_reference(second_case, first_evidence.evidence_id)

    def test_invalid_evidence_reference_is_rejected(self):
        case = DeterministicCaseBuilder().build(
            self.fixture_run,
            self.missing_invoice_row["source_row_id"],
        )

        with self.assertRaises(EvidenceReferenceError):
            validate_evidence_reference(case, "not-an-evidence-id")

    def test_evidence_cannot_be_constructed_outside_deterministic_builder(self):
        with self.assertRaises(ValueError):
            EvidenceItem(
                evidence_id="forged",
                case_id="forged",
                run_id="forged",
                kind=EvidenceKind.SOURCE_FIELD,
                source_reference=None,
                linked_source_record_ids=(),
                field_name="invoice_number",
            )

    def test_unsupported_exception_is_rejected(self):
        matched_row = next(
            row for row in self.clean_run["result"]["reconciled_records"]
            if row["primary_bucket"] == "MATCHED"
        )

        with self.assertRaises(UnsupportedExceptionError):
            DeterministicCaseBuilder().build(
                self.clean_run,
                matched_row["source_row_id"],
            )

    def test_missing_source_traceability_is_rejected(self):
        incomplete_run = copy.deepcopy(self.fixture_run)
        selected_id = self.missing_invoice_row["source_row_id"]
        record = next(
            item for item in incomplete_run["pr_records"]
            if item["_metadata"]["internal_id"] == selected_id
        )
        record["_metadata"].pop("source_file")

        with self.assertRaises(MissingEvidenceError):
            DeterministicCaseBuilder().build(incomplete_run, selected_id)

    def test_data_quality_case_without_validation_evidence_is_rejected(self):
        incomplete_run = copy.deepcopy(self.fixture_run)
        selected_id = self.missing_invoice_row["source_row_id"]
        record = next(
            item for item in incomplete_run["pr_records"]
            if item["_metadata"]["internal_id"] == selected_id
        )
        record["validation_errors"] = []
        record["validation_warnings"] = []
        row = next(
            item for item in incomplete_run["result"]["reconciled_records"]
            if item["source_row_id"] == selected_id
        )
        row["record_details"]["validation_errors"] = []
        row["record_details"]["validation_warnings"] = []

        with self.assertRaises(MissingEvidenceError):
            DeterministicCaseBuilder().build(incomplete_run, selected_id)


if __name__ == "__main__":
    unittest.main()
