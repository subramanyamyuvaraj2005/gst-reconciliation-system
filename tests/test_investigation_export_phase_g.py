import csv
import io
import unittest

try:
    from gst_reconciliation_system.investigation import (
        AIProvider,
        DeterministicCaseBuilder,
        InvestigationAuditExporter,
        InvestigationService,
        MockAIProvider,
        ProviderAvailability,
        ProviderMetadata,
        ProviderStatus,
    )
    from test_investigation_provider_phase_b import build_run
except ModuleNotFoundError:
    from investigation import (
        AIProvider,
        DeterministicCaseBuilder,
        InvestigationAuditExporter,
        InvestigationService,
        MockAIProvider,
        ProviderAvailability,
        ProviderMetadata,
        ProviderStatus,
    )
    from test_investigation_provider_phase_b import build_run


class _FormulaProvider(AIProvider):
    def __init__(self):
        self.payload = None

    @property
    def metadata(self):
        return ProviderMetadata("test-provider", "1")

    def status(self):
        return ProviderStatus(ProviderAvailability.AVAILABLE, "Ready.")

    def investigate(self, payload):
        self.payload = payload
        return {
            "case_id": payload.case_id,
            "run_id": payload.run_id,
            "status": "COMPLETED",
            "conclusion": "=HYPERLINK(\"https://example.test\")",
            "possible_causes": [],
            "evidence_references": [payload.evidence_ids[0]],
            "checks_performed": [],
            "missing_evidence": [],
            "next_step": "=1+1",
            "confidence": "LOW",
            "human_review_required": True,
        }


class TestInvestigationExportPhaseG(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.run_state = build_run()
        cls.exception_row = next(
            row for row in cls.run_state["result"]["reconciled_records"]
            if row["source_type"] == "PR"
            and row["record_details"].get("invoice_number") is None
        )
        cls.case = DeterministicCaseBuilder().build(
            cls.run_state,
            cls.exception_row["source_row_id"],
        )
        cls.run_id = cls.case.run_id

    def test_separate_export_includes_only_current_run_audit_events(self):
        execution = InvestigationService().investigate(self.case, MockAIProvider())
        content = InvestigationAuditExporter().generate_csv(
            execution.audit_events,
            self.run_id,
        )
        rows = list(csv.DictReader(io.StringIO(content)))

        self.assertEqual(2, len(rows))
        self.assertEqual(self.run_id, rows[0]["Run Reference"])
        self.assertEqual("Missing or invalid data", rows[0]["Exception Type"])
        self.assertEqual("Investigation completed", rows[1]["Event"])
        self.assertEqual("Insufficient evidence", rows[1]["Verification Status"])
        self.assertNotIn("source_file", content.lower())
        self.assertNotIn("session_state", content.lower())
        self.assertNotIn("prompt", content.lower())

    def test_untrusted_ai_strings_are_formula_escaped_in_separate_export(self):
        execution = InvestigationService().investigate(
            self.case,
            _FormulaProvider(),
        )
        content = InvestigationAuditExporter().generate_csv(
            execution.audit_events,
            self.run_id,
        )
        row = list(csv.DictReader(io.StringIO(content)))[-1]

        self.assertTrue(row["Investigator Conclusion"].startswith("'="))
        self.assertTrue(row["Suggested Next Step"].startswith("'="))

    def test_export_rejects_mixed_run_events_and_has_no_empty_file(self):
        exporter = InvestigationAuditExporter()

        self.assertEqual("", exporter.generate_csv((), self.run_id))
        with self.assertRaises(ValueError):
            exporter.generate_csv((), "")
        with self.assertRaises(TypeError):
            exporter.generate_csv((object(),), self.run_id)

        other_run = build_run()
        other_row = next(
            row for row in other_run["result"]["reconciled_records"]
            if row["source_type"] == "PR"
            and row["record_details"].get("invoice_number") is None
        )
        other_case = DeterministicCaseBuilder().build(other_run, other_row["source_row_id"])
        other_events = InvestigationService().investigate(
            other_case,
            MockAIProvider(),
        ).audit_events
        with self.assertRaises(ValueError):
            exporter.generate_csv(other_events, self.run_id)


if __name__ == "__main__":
    unittest.main()
