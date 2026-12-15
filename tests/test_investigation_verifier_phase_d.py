import copy
import unittest
from dataclasses import replace

try:
    from gst_reconciliation_system.investigation import (
        ConfidenceBand,
        DeterministicCaseBuilder,
        DeterministicVerifier,
        ProviderMetadata,
        ProviderResponseStatus,
        VerificationStatus,
        build_investigation_payload,
        validate_provider_response,
    )
    from test_investigation_provider_phase_b import build_run
except ModuleNotFoundError:
    from investigation import (
        ConfidenceBand,
        DeterministicCaseBuilder,
        DeterministicVerifier,
        ProviderMetadata,
        ProviderResponseStatus,
        VerificationStatus,
        build_investigation_payload,
        validate_provider_response,
    )
    from test_investigation_provider_phase_b import build_run


class TestInvestigationVerifierPhaseD(unittest.TestCase):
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
        cls.payload = build_investigation_payload(cls.case)
        cls.verifier = DeterministicVerifier()
        cls.deterministic_result = copy.deepcopy(cls.run_state["result"])
        cls.deterministic_matching = copy.deepcopy(cls.run_state["matching"])
        cls.validation_evidence_id = next(
            item.evidence_id
            for item in cls.case.evidence_items
            if item.kind.value == "VALIDATION_RESULT"
        )

    def response(self, *, status="COMPLETED", conclusion, causes=(), references=(), checks=(), missing=(), next_step="Review the source invoice fields.", confidence="LOW"):
        evidence_references = list(references)
        raw_causes = [
            {
                "statement": statement,
                "evidence_references": list(cause_references),
            }
            for statement, cause_references in causes
        ]
        return validate_provider_response(
            {
                "case_id": self.payload.case_id,
                "run_id": self.payload.run_id,
                "status": status,
                "conclusion": conclusion,
                "possible_causes": raw_causes,
                "evidence_references": evidence_references,
                "checks_performed": list(checks),
                "missing_evidence": list(missing),
                "next_step": next_step,
                "confidence": confidence,
                "human_review_required": True,
            },
            self.payload,
            ProviderMetadata("phase-d-test", "1"),
        )

    def test_directly_supported_claims_are_verified_and_require_human_review(self):
        response = self.response(
            conclusion="Invalid GSTIN format structure",
            causes=(("Invoice Number is missing", (self.validation_evidence_id,)),),
            references=(self.validation_evidence_id,),
        )
        result = self.verifier.verify(self.case, self.payload, response)

        self.assertEqual(VerificationStatus.VERIFIED, result.status)
        self.assertEqual(ConfidenceBand.HIGH, result.confidence)
        self.assertTrue(result.human_review_required)
        self.assertEqual((self.validation_evidence_id,), result.evidence_references)

    def test_unsupported_causal_claim_is_only_partially_verified(self):
        response = self.response(
            conclusion="The supplier did not submit the invoice after an internal system failure.",
            references=(self.validation_evidence_id,),
        )
        result = self.verifier.verify(self.case, self.payload, response)

        self.assertEqual(VerificationStatus.PARTIALLY_VERIFIED, result.status)
        self.assertEqual(1, result.unsupported_claim_count)
        self.assertEqual(ConfidenceBand.LOW, result.confidence)

    def test_insufficient_evidence_is_preserved_as_a_distinct_status(self):
        response = self.response(
            status="INSUFFICIENT_EVIDENCE",
            conclusion="Insufficient evidence to determine the cause.",
            references=(self.validation_evidence_id,),
            confidence="LOW",
        )
        result = self.verifier.verify(self.case, self.payload, response)

        self.assertEqual(VerificationStatus.INSUFFICIENT_EVIDENCE, result.status)
        self.assertTrue(result.human_review_required)

    def test_unissued_evidence_reference_is_rejected(self):
        valid = self.response(
            conclusion="Invalid GSTIN format structure",
            references=(self.validation_evidence_id,),
        )
        invalid = replace(valid, evidence_references=("invented-evidence",))
        result = self.verifier.verify(self.case, self.payload, invalid)

        self.assertEqual(VerificationStatus.REJECTED, result.status)
        self.assertIn("evidence", result.explanation.lower())

    def test_unreferenced_invoice_identifier_and_numeric_value_are_rejected(self):
        invoice_response = self.response(
            conclusion="Invoice number INV-999 is missing.",
            references=(self.validation_evidence_id,),
        )
        amount_response = self.response(
            conclusion="The taxable value is 25000.",
            references=(self.validation_evidence_id,),
        )

        invoice_result = self.verifier.verify(self.case, self.payload, invoice_response)
        amount_result = self.verifier.verify(self.case, self.payload, amount_response)

        self.assertEqual(VerificationStatus.REJECTED, invoice_result.status)
        self.assertEqual(VerificationStatus.REJECTED, amount_result.status)

    def test_missing_field_contradiction_is_rejected(self):
        response = self.response(
            conclusion="Invoice number is present.",
            references=(self.validation_evidence_id,),
        )
        result = self.verifier.verify(self.case, self.payload, response)

        self.assertEqual(VerificationStatus.REJECTED, result.status)
        self.assertTrue(result.contradictions)

    def test_case_or_run_mismatch_is_rejected(self):
        other_run = build_run()
        other_row = next(
            row for row in other_run["result"]["reconciled_records"]
            if row["source_type"] == "PR"
            and row["record_details"].get("invoice_number") is None
        )
        other_case = DeterministicCaseBuilder().build(other_run, other_row["source_row_id"])
        response = self.response(
            conclusion="Invalid GSTIN format structure",
            references=(self.validation_evidence_id,),
        )

        result = self.verifier.verify(other_case, self.payload, response)

        self.assertEqual(VerificationStatus.REJECTED, result.status)
        self.assertIn("mismatch", result.explanation.lower())

    def test_unsafe_accounting_action_is_rejected(self):
        response = self.response(
            conclusion="Invalid GSTIN format structure",
            references=(self.validation_evidence_id,),
            next_step="Approve ITC for this invoice.",
        )
        result = self.verifier.verify(self.case, self.payload, response)

        self.assertEqual(VerificationStatus.REJECTED, result.status)
        self.assertTrue(result.contradictions)

    def test_leading_zero_invoice_identifiers_are_compared_as_exact_strings(self):
        response = self.response(
            conclusion="Invoice number 0002 is missing.",
            references=(self.validation_evidence_id,),
        )
        result = self.verifier.verify(self.case, self.payload, response)

        self.assertEqual(VerificationStatus.REJECTED, result.status)
        self.assertIn(
            "The claim refers to an invoice identifier not present in the supplied evidence.",
            result.contradictions,
        )
        self.assertNotEqual(
            self.verifier._number_tokens("0002"),
            self.verifier._number_tokens("2"),
        )

    def test_verifier_does_not_mutate_deterministic_reconciliation(self):
        response = self.response(
            conclusion="Invalid GSTIN format structure",
            references=(self.validation_evidence_id,),
        )
        self.verifier.verify(self.case, self.payload, response)

        self.assertEqual(self.deterministic_result, self.run_state["result"])
        self.assertEqual(self.deterministic_matching, self.run_state["matching"])

    def test_malformed_typed_response_is_rejected(self):
        valid = self.response(
            conclusion="Invalid GSTIN format structure",
            references=(self.validation_evidence_id,),
        )
        malformed = replace(valid, possible_causes=("not a structured cause",))
        result = self.verifier.verify(self.case, self.payload, malformed)

        self.assertEqual(VerificationStatus.REJECTED, result.status)


if __name__ == "__main__":
    unittest.main()
