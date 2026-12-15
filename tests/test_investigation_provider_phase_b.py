import copy
import json
import socket
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    from gst_reconciliation_system.ingestion.reader import GSTIngestionReader
    from gst_reconciliation_system.investigation import (
        AIProvider,
        ConfidenceBand,
        DeterministicCaseBuilder,
        DisabledAIProvider,
        InvalidProviderEvidenceReferenceError,
        InvalidProviderResponseError,
        MockAIProvider,
        ProviderAvailability,
        ProviderError,
        ProviderFailureError,
        ProviderMetadata,
        ProviderPayloadError,
        ProviderResponseStatus,
        ProviderStatus,
        ProviderTimeoutError,
        ProviderUnavailableError,
        build_investigation_payload,
        default_provider,
        request_investigation,
        serialize_provider_value,
        validate_payload_evidence_references,
    )
    from gst_reconciliation_system.matching.engine import MatchingEngine
    from gst_reconciliation_system.normalization.cleaner import GSTNormalizer
    from gst_reconciliation_system.reconciliation.recon import ReconEngine
    from gst_reconciliation_system.rules.special_cases import SpecialCasesEngine
except ModuleNotFoundError:
    from ingestion.reader import GSTIngestionReader
    from investigation import (
        AIProvider,
        ConfidenceBand,
        DeterministicCaseBuilder,
        DisabledAIProvider,
        InvalidProviderEvidenceReferenceError,
        InvalidProviderResponseError,
        MockAIProvider,
        ProviderAvailability,
        ProviderError,
        ProviderFailureError,
        ProviderMetadata,
        ProviderPayloadError,
        ProviderResponseStatus,
        ProviderStatus,
        ProviderTimeoutError,
        ProviderUnavailableError,
        build_investigation_payload,
        default_provider,
        request_investigation,
        serialize_provider_value,
        validate_payload_evidence_references,
    )
    from matching.engine import MatchingEngine
    from normalization.cleaner import GSTNormalizer
    from reconciliation.recon import ReconEngine
    from rules.special_cases import SpecialCasesEngine


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def build_run():
    pr_reader = GSTIngestionReader(str(PROJECT_ROOT / "test_data" / "fail_pr_recon.csv"), "PR")
    gstr_reader = GSTIngestionReader(str(PROJECT_ROOT / "test_data" / "clean_gstr2b.csv"), "GSTR2B")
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


class _TestProvider(AIProvider):
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.investigation_called = False

    @property
    def metadata(self):
        return ProviderMetadata("test-provider", "1")

    def status(self):
        return ProviderStatus(ProviderAvailability.AVAILABLE, "Ready.")

    def investigate(self, payload):
        self.investigation_called = True
        if self.error is not None:
            raise self.error
        return self.response


class _UnavailableProvider(_TestProvider):
    def status(self):
        return ProviderStatus(ProviderAvailability.UNAVAILABLE, "Unavailable.")


class TestInvestigationProviderPhaseB(unittest.TestCase):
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
        cls.deterministic_result = copy.deepcopy(cls.run_state["result"])
        cls.deterministic_matching = copy.deepcopy(cls.run_state["matching"])

    def assert_deterministic_result_unchanged(self):
        self.assertEqual(self.deterministic_result, self.run_state["result"])
        self.assertEqual(self.deterministic_matching, self.run_state["matching"])

    def test_provider_contract_and_default_are_disabled(self):
        provider = default_provider()

        self.assertIsInstance(provider, DisabledAIProvider)
        self.assertEqual(ProviderAvailability.UNAVAILABLE, provider.status().availability)
        self.assertFalse(provider.metadata.network_enabled)
        with self.assertRaises(ProviderUnavailableError):
            request_investigation(provider, self.payload)
        self.assert_deterministic_result_unchanged()

    def test_mock_provider_is_available_and_returns_valid_insufficient_evidence(self):
        provider = MockAIProvider()
        response = request_investigation(provider, self.payload)

        self.assertEqual(ProviderAvailability.AVAILABLE, provider.status().availability)
        self.assertEqual(self.case.case_id, response.case_id)
        self.assertEqual(self.case.run_id, response.run_id)
        self.assertEqual(ProviderResponseStatus.INSUFFICIENT_EVIDENCE, response.status)
        self.assertEqual(ConfidenceBand.LOW, response.confidence)
        self.assertTrue(response.human_review_required)
        self.assertEqual((), response.possible_causes)
        self.assertEqual((), response.evidence_references)
        self.assertTrue(response.provider_metadata.is_mock)
        self.assertFalse(response.provider_metadata.network_enabled)

    def test_mock_provider_is_deterministic_and_offline(self):
        provider = MockAIProvider()
        with patch.object(socket, "socket", side_effect=AssertionError("network access attempted")):
            first = request_investigation(provider, self.payload)
            second = request_investigation(provider, self.payload)

        self.assertEqual(first, second)
        self.assertEqual((), first.possible_causes)
        self.assertEqual((), first.evidence_references)

    def test_payload_is_explicit_minimal_and_case_scoped(self):
        evidence_id = self.case.evidence_items[0].evidence_id
        payload = build_investigation_payload(self.case, [evidence_id])
        serialized = payload.to_dict()
        serialized_text = json.dumps(serialized)

        self.assertEqual((evidence_id,), payload.evidence_ids)
        self.assertEqual(self.case.case_id, serialized["case_id"])
        self.assertEqual(self.case.run_id, serialized["run_id"])
        self.assertEqual(1, len(serialized["evidence_items"]))
        self.assertNotIn("client_identifier", serialized)
        self.assertNotIn("source_files", serialized)
        self.assertNotIn("source_file", serialized_text)
        self.assertNotIn("sheet_name", serialized_text)
        self.assertNotIn(str(PROJECT_ROOT), serialized_text)
        for forbidden_key in (
            "dataframe",
            "file_bytes",
            "file_path",
            "filesystem_path",
            "credentials",
            "api_key",
            "session_state",
        ):
            self.assertNotIn(forbidden_key, serialized_text.lower())

    def test_payload_rejects_empty_or_cross_case_evidence_selection(self):
        with self.assertRaises(ProviderPayloadError):
            build_investigation_payload(self.case, [])
        with self.assertRaises(ProviderError):
            validate_payload_evidence_references(self.payload, ["not-issued-by-this-case"])

        another_run = build_run()
        another_row = next(
            row for row in another_run["result"]["reconciled_records"]
            if row["source_type"] == "PR"
            and row["record_details"].get("invoice_number") is None
        )
        another_case = DeterministicCaseBuilder().build(another_run, another_row["source_row_id"])
        with self.assertRaises(ValueError):
            build_investigation_payload(
                another_case,
                [self.case.evidence_items[0].evidence_id],
            )

    def test_valid_evidence_reference_is_accepted(self):
        evidence_id = self.payload.evidence_ids[0]
        self.assertEqual(
            (evidence_id,),
            validate_payload_evidence_references(self.payload, [evidence_id]),
        )

    def test_valid_structured_provider_response_cites_only_supplied_evidence(self):
        evidence_id = self.payload.evidence_ids[0]
        response = {
            "case_id": self.payload.case_id,
            "run_id": self.payload.run_id,
            "status": "COMPLETED",
            "conclusion": "A possible cause is recorded for human review.",
            "possible_causes": [{
                "statement": "Possible cause based on supplied evidence.",
                "evidence_references": [evidence_id],
            }],
            "evidence_references": [evidence_id],
            "checks_performed": [],
            "missing_evidence": [],
            "next_step": "Review the cited evidence.",
            "confidence": "LOW",
            "human_review_required": True,
        }
        result = request_investigation(_TestProvider(response=response), self.payload)

        self.assertEqual(ProviderResponseStatus.COMPLETED, result.status)
        self.assertEqual((evidence_id,), result.evidence_references)
        self.assertEqual((evidence_id,), result.possible_causes[0].evidence_references)

    def test_nonexistent_provider_evidence_reference_is_rejected(self):
        response = {
            "case_id": self.payload.case_id,
            "run_id": self.payload.run_id,
            "status": "COMPLETED",
            "conclusion": "A cause was found.",
            "possible_causes": [{
                "statement": "Unsupported cause.",
                "evidence_references": ["invented-evidence-id"],
            }],
            "evidence_references": ["invented-evidence-id"],
            "checks_performed": [],
            "missing_evidence": [],
            "next_step": None,
            "confidence": "LOW",
            "human_review_required": True,
        }
        with self.assertRaises(InvalidProviderEvidenceReferenceError):
            request_investigation(_TestProvider(response=response), self.payload)
        self.assert_deterministic_result_unchanged()

    def test_malformed_provider_response_is_rejected(self):
        with self.assertRaises(InvalidProviderResponseError):
            request_investigation(
                _TestProvider(response={"case_id": self.payload.case_id}),
                self.payload,
            )
        self.assert_deterministic_result_unchanged()

    def test_provider_failure_and_timeout_are_reported_without_changing_reconciliation(self):
        with self.assertRaises(ProviderFailureError):
            request_investigation(
                _TestProvider(error=ProviderFailureError("Simulated provider failure.")),
                self.payload,
            )
        with self.assertRaises(ProviderTimeoutError):
            request_investigation(
                _TestProvider(error=TimeoutError("Simulated timeout.")),
                self.payload,
            )
        unavailable = _UnavailableProvider()
        with self.assertRaises(ProviderUnavailableError):
            request_investigation(unavailable, self.payload)
        self.assertFalse(unavailable.investigation_called)
        self.assert_deterministic_result_unchanged()

    def test_invoice_identifiers_remain_text_and_keep_leading_zeroes(self):
        with_leading_zero = serialize_provider_value("0002", "invoice_number")
        without_leading_zero = serialize_provider_value("2", "invoice_number")

        self.assertEqual("0002", with_leading_zero)
        self.assertEqual("2", without_leading_zero)
        self.assertNotEqual(with_leading_zero, without_leading_zero)
        with self.assertRaises(ProviderPayloadError):
            serialize_provider_value(2, "invoice_number")
        self.assert_deterministic_result_unchanged()


if __name__ == "__main__":
    unittest.main()
