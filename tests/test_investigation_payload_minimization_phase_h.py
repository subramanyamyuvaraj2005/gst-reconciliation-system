import unittest

try:
    from gst_reconciliation_system.investigation import (
        DeterministicCaseBuilder,
        EvidenceKind,
        build_investigation_payload,
        select_investigation_evidence_ids,
    )
    from test_investigation_local_provider_phase_c import build_run
except ModuleNotFoundError:
    from investigation import (
        DeterministicCaseBuilder,
        EvidenceKind,
        build_investigation_payload,
        select_investigation_evidence_ids,
    )
    from test_investigation_local_provider_phase_c import build_run


class TestInvestigationPayloadMinimizationPhaseH(unittest.TestCase):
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

    def test_missing_invoice_payload_contains_only_relevant_case_evidence(self):
        selected_ids = select_investigation_evidence_ids(self.case)
        selected = tuple(
            item for item in self.case.evidence_items
            if item.evidence_id in selected_ids
        )

        self.assertEqual(3, len(selected))
        self.assertTrue(any(
            item.kind == EvidenceKind.SOURCE_FIELD
            and item.field_name == "invoice_number"
            and item.original_value is None
            and item.normalized_value is None
            for item in selected
        ))
        self.assertTrue(any(item.kind == EvidenceKind.RECONCILIATION_RESULT for item in selected))
        self.assertTrue(any(item.kind == EvidenceKind.VALIDATION_RESULT for item in selected))
        self.assertFalse(any(
            item.kind == EvidenceKind.SOURCE_FIELD
            and item.field_name in {"taxable_value", "cgst", "sgst", "igst"}
            for item in selected
        ))

        payload = build_investigation_payload(self.case, selected_ids)
        self.assertEqual(selected_ids, payload.evidence_ids)
        self.assertEqual(1, len(payload.source_row_references))
        self.assertTrue(set(payload.evidence_ids).issubset({
            item.evidence_id for item in self.case.evidence_items
        }))


if __name__ == "__main__":
    unittest.main()
