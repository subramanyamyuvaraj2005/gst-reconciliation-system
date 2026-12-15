import copy
import json
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler

try:
    import gst_reconciliation_system.investigation.local_provider as local_provider_module
    from gst_reconciliation_system.ingestion.reader import GSTIngestionReader
    from gst_reconciliation_system.investigation import (
        AIProvider,
        DeterministicCaseBuilder,
        InvalidProviderEvidenceReferenceError,
        InvalidProviderResponseError,
        OllamaAIProvider,
        OllamaProviderConfig,
        ProviderAvailability,
        ProviderFailureError,
        ProviderTimeoutError,
        ProviderUnavailableError,
        build_investigation_payload,
        request_investigation,
        serialize_provider_value,
    )
    from gst_reconciliation_system.matching.engine import MatchingEngine
    from gst_reconciliation_system.normalization.cleaner import GSTNormalizer
    from gst_reconciliation_system.reconciliation.recon import ReconEngine
    from gst_reconciliation_system.rules.special_cases import SpecialCasesEngine
except ModuleNotFoundError:
    import investigation.local_provider as local_provider_module
    from ingestion.reader import GSTIngestionReader
    from investigation import (
        AIProvider,
        DeterministicCaseBuilder,
        InvalidProviderEvidenceReferenceError,
        InvalidProviderResponseError,
        OllamaAIProvider,
        OllamaProviderConfig,
        ProviderAvailability,
        ProviderFailureError,
        ProviderTimeoutError,
        ProviderUnavailableError,
        build_investigation_payload,
        request_investigation,
        serialize_provider_value,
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


class _FakeResponse:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def read(self, size=-1):
        return self.body[:size]


class TestInvestigationLocalProviderPhaseC(unittest.TestCase):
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
        cls.result_before = copy.deepcopy(cls.run_state["result"])
        cls.matching_before = copy.deepcopy(cls.run_state["matching"])

    def assert_reconciliation_unchanged(self):
        self.assertEqual(self.result_before, self.run_state["result"])
        self.assertEqual(self.matching_before, self.run_state["matching"])

    def make_provider(self):
        return OllamaAIProvider(OllamaProviderConfig(enabled=True))

    def make_api_response(self, result):
        return json.dumps({
            "message": {
                "role": "assistant",
                "content": json.dumps(result),
            },
            "done": True,
        }).encode("utf-8")

    def valid_result(self):
        return {
            "case_id": self.payload.case_id,
            "run_id": self.payload.run_id,
            "status": "COMPLETED",
            "conclusion": (
                "The deterministic run classified this case as "
                f"{self.payload.exception_type}."
            ),
            "possible_causes": [],
            "evidence_references": [self.payload.evidence_ids[0]],
            "checks_performed": [],
            "missing_evidence": [],
            "next_step": None,
            "confidence": "LOW",
            "human_review_required": True,
        }

    def test_local_provider_uses_phase_b_contract_and_safe_defaults(self):
        provider = OllamaAIProvider()

        self.assertIsInstance(provider, AIProvider)
        self.assertEqual("gemma2:2b", provider.config.model)
        self.assertEqual("http://localhost:11434", provider.config.endpoint)
        self.assertEqual(60.0, provider.config.timeout_seconds)
        self.assertFalse(provider.config.enabled)
        self.assertEqual(ProviderAvailability.UNAVAILABLE, provider.status().availability)
        with self.assertRaises(ProviderUnavailableError):
            request_investigation(provider, self.payload)
        self.assert_reconciliation_unchanged()

    def test_valid_local_ollama_json_is_accepted_using_phase_b_validation(self):
        provider = self.make_provider()
        captured = {}

        def fake_open(request):
            captured["request"] = request
            captured["body"] = json.loads(request.data.decode("utf-8"))
            return _FakeResponse(self.make_api_response(self.valid_result()))

        with patch.object(provider, "_open", side_effect=fake_open) as open_request:
            response = request_investigation(provider, self.payload)

        request_body = captured["body"]
        user_content = json.loads(request_body["messages"][1]["content"])
        self.assertEqual(1, open_request.call_count)
        self.assertEqual("http://localhost:11434/api/chat", captured["request"].full_url)
        self.assertEqual("POST", captured["request"].get_method())
        self.assertEqual("gemma2:2b", request_body["model"])
        self.assertIn("oneOf", request_body["format"])
        insufficient_schema, completed_schema = request_body["format"]["oneOf"]
        self.assertEqual(
            {"type": "array", "maxItems": 0},
            insufficient_schema["properties"]["possible_causes"],
        )
        self.assertEqual(
            "object",
            completed_schema["properties"]["possible_causes"]["items"]["type"],
        )
        self.assertEqual(
            2,
            completed_schema["properties"]["possible_causes"]["maxItems"],
        )
        self.assertEqual(
            2,
            request_body["format"]["oneOf"][0]["properties"]["checks_performed"]["maxItems"],
        )
        self.assertEqual(
            120,
            request_body["format"]["oneOf"][0]["properties"]["missing_evidence"]["items"]["maxLength"],
        )
        self.assertEqual(512, request_body["options"]["num_predict"])
        self.assertFalse(request_body["stream"])
        self.assertEqual(self.payload.to_dict(), user_content["investigation_payload"])
        self.assertNotIn("source_files", user_content["investigation_payload"])
        self.assertNotIn("client_identifier", user_content["investigation_payload"])
        self.assertNotIn(str(PROJECT_ROOT), captured["request"].data.decode("utf-8"))
        self.assertEqual("gemma2:2b", response.provider_metadata.model_name)
        self.assertTrue(response.provider_metadata.network_enabled)
        self.assertEqual(self.payload.evidence_ids[0], response.evidence_references[0])

    def test_external_endpoints_and_non_local_origins_are_rejected(self):
        for endpoint in (
            "https://localhost:11434",
            "http://example.com:11434",
            "http://localhost:11434/api/chat",
            "http://user:secret@localhost:11434",
            "http://localhost:11434?redirect=elsewhere",
        ):
            with self.subTest(endpoint=endpoint):
                with self.assertRaises(ValueError):
                    OllamaProviderConfig(enabled=True, endpoint=endpoint)

    def test_transport_disables_proxies_and_redirects(self):
        provider = self.make_provider()
        request = provider._build_request(self.payload)
        observed = {}

        class FakeOpener:
            def open(self, req, timeout):
                observed["request"] = req
                observed["timeout"] = timeout
                return _FakeResponse(b"{}")

        with patch.object(local_provider_module, "build_opener", return_value=FakeOpener()) as factory:
            provider._open(request)

        handlers = factory.call_args.args
        proxy_handlers = [handler for handler in handlers if isinstance(handler, ProxyHandler)]
        redirect_handlers = [
            handler for handler in handlers
            if isinstance(handler, local_provider_module._NoRedirectHandler)
        ]
        self.assertEqual(1, len(proxy_handlers))
        self.assertEqual({}, proxy_handlers[0].proxies)
        self.assertEqual(1, len(redirect_handlers))
        self.assertEqual("http://localhost:11434/api/chat", observed["request"].full_url)
        self.assertEqual(60.0, observed["timeout"])

    def test_malformed_api_and_model_json_are_rejected(self):
        provider = self.make_provider()
        with patch.object(provider, "_open", return_value=_FakeResponse(b"not-json")):
            with self.assertRaises(InvalidProviderResponseError):
                request_investigation(provider, self.payload)

        markdown_response = json.dumps({
            "message": {"content": "```json\n" + json.dumps(self.valid_result()) + "\n```"},
        }).encode("utf-8")
        with patch.object(provider, "_open", return_value=_FakeResponse(markdown_response)):
            with self.assertRaises(InvalidProviderResponseError):
                request_investigation(provider, self.payload)
        self.assert_reconciliation_unchanged()

    def test_unknown_evidence_reference_is_rejected_by_phase_b_validator(self):
        provider = self.make_provider()
        invalid_result = self.valid_result()
        invalid_result["evidence_references"] = ["fabricated-evidence-id"]

        with patch.object(
            provider,
            "_open",
            return_value=_FakeResponse(self.make_api_response(invalid_result)),
        ):
            with self.assertRaises(InvalidProviderEvidenceReferenceError):
                request_investigation(provider, self.payload)
        self.assert_reconciliation_unchanged()

    def test_invalid_enum_and_incomplete_schema_are_rejected(self):
        provider = self.make_provider()
        invalid_enum = self.valid_result()
        invalid_enum["status"] = "UNRECOGNIZED"
        with patch.object(
            provider,
            "_open",
            return_value=_FakeResponse(self.make_api_response(invalid_enum)),
        ):
            with self.assertRaises(InvalidProviderResponseError):
                request_investigation(provider, self.payload)

        incomplete = self.valid_result()
        incomplete.pop("human_review_required")
        with patch.object(
            provider,
            "_open",
            return_value=_FakeResponse(self.make_api_response(incomplete)),
        ):
            with self.assertRaises(InvalidProviderResponseError):
                request_investigation(provider, self.payload)
        self.assert_reconciliation_unchanged()

    def test_timeout_unavailable_and_http_errors_are_typed_and_isolated(self):
        provider = self.make_provider()
        with patch.object(provider, "_open", side_effect=TimeoutError()):
            with self.assertRaises(ProviderTimeoutError):
                request_investigation(provider, self.payload)

        connection_error = URLError(ConnectionRefusedError("local service unavailable"))
        with patch.object(provider, "_open", side_effect=connection_error):
            with self.assertRaises(ProviderUnavailableError):
                request_investigation(provider, self.payload)

        http_error = HTTPError(
            "http://localhost:11434/api/chat",
            503,
            "service unavailable",
            hdrs=None,
            fp=None,
        )
        with patch.object(provider, "_open", side_effect=http_error):
            with self.assertRaises(ProviderFailureError):
                request_investigation(provider, self.payload)
        self.assert_reconciliation_unchanged()

    def test_invoice_identifiers_remain_distinct_text(self):
        with_leading_zero = serialize_provider_value("0002", "invoice_number")
        without_leading_zero = serialize_provider_value("2", "invoice_number")

        self.assertEqual("0002", with_leading_zero)
        self.assertEqual("2", without_leading_zero)
        self.assertNotEqual(with_leading_zero, without_leading_zero)
        self.assert_reconciliation_unchanged()


if __name__ == "__main__":
    unittest.main()
