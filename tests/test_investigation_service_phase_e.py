import copy
import unittest

try:
    from gst_reconciliation_system.investigation import (
        AIProvider,
        DeterministicCaseBuilder,
        InvestigationEventType,
        InvestigationFailure,
        InvestigationFailureCode,
        InvestigationFailureStage,
        InvestigationService,
        InvestigationStatus,
        MockAIProvider,
        ProviderAvailability,
        ProviderMetadata,
        ProviderStatus,
        VerificationStatus,
        append_audit_event,
        create_audit_event,
    )
    from test_investigation_provider_phase_b import build_run
except ModuleNotFoundError:
    from investigation import (
        AIProvider,
        DeterministicCaseBuilder,
        InvestigationEventType,
        InvestigationFailure,
        InvestigationFailureCode,
        InvestigationFailureStage,
        InvestigationService,
        InvestigationStatus,
        MockAIProvider,
        ProviderAvailability,
        ProviderMetadata,
        ProviderStatus,
        VerificationStatus,
        append_audit_event,
        create_audit_event,
    )
    from test_investigation_provider_phase_b import build_run


class _Provider(AIProvider):
    def __init__(self, response=None, error=None, available=True):
        self.response = response
        self.error = error
        self.available = available
        self.calls = 0

    @property
    def metadata(self):
        return ProviderMetadata("phase-e-test", "1")

    def status(self):
        availability = (
            ProviderAvailability.AVAILABLE
            if self.available
            else ProviderAvailability.UNAVAILABLE
        )
        return ProviderStatus(availability, "Ready." if self.available else "Unavailable.")

    def investigate(self, payload):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.response


class _FailingVerifier:
    def verify(self, case, payload, response):
        raise ValueError("untrusted verifier detail")


class TestInvestigationServicePhaseE(unittest.TestCase):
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
        cls.original_result = copy.deepcopy(cls.run_state["result"])
        cls.original_matching = copy.deepcopy(cls.run_state["matching"])

    def test_explicit_service_call_runs_provider_and_returns_immutable_audit_history(self):
        provider = MockAIProvider()
        service = InvestigationService()

        execution = service.investigate(self.case, provider)

        self.assertEqual(InvestigationStatus.COMPLETED, execution.outcome.status)
        self.assertEqual(
            VerificationStatus.INSUFFICIENT_EVIDENCE,
            execution.outcome.verification_status,
        )
        self.assertEqual(2, len(execution.audit_events))
        self.assertEqual(InvestigationEventType.REQUESTED, execution.audit_events[0].event_type)
        self.assertEqual(InvestigationEventType.COMPLETED, execution.audit_events[1].event_type)
        self.assertEqual(self.case.run_id, execution.audit_events[1].run_id)
        self.assertIs(execution.audit_events[1].response, execution.outcome.response)
        self.assertIsInstance(execution.audit_events, tuple)
        self.assertTrue(execution.audit_events[1].human_review_required)

    def test_provider_is_not_called_when_service_is_only_constructed(self):
        provider = _Provider()
        service = InvestigationService()

        self.assertEqual(0, provider.calls)
        self.assertIsInstance(service, InvestigationService)

    def test_unavailable_provider_is_reported_without_mutating_reconciliation(self):
        provider = _Provider(available=False)
        execution = InvestigationService().investigate(self.case, provider)

        self.assertEqual(InvestigationStatus.UNAVAILABLE, execution.outcome.status)
        self.assertEqual(
            InvestigationFailureCode.PROVIDER_UNAVAILABLE,
            execution.outcome.failure.code,
        )
        self.assertEqual(0, provider.calls)
        self.assertEqual(InvestigationEventType.UNAVAILABLE, execution.audit_events[-1].event_type)
        self.assertEqual(self.original_result, self.run_state["result"])
        self.assertEqual(self.original_matching, self.run_state["matching"])

    def test_provider_timeout_and_unexpected_failure_are_sanitized(self):
        timeout_execution = InvestigationService().investigate(
            self.case,
            _Provider(error=TimeoutError("secret timeout detail")),
        )
        failure_execution = InvestigationService().investigate(
            self.case,
            _Provider(error=RuntimeError("secret provider detail")),
        )

        self.assertEqual(InvestigationStatus.FAILED, timeout_execution.outcome.status)
        self.assertEqual(
            InvestigationFailureCode.PROVIDER_TIMEOUT,
            timeout_execution.outcome.failure.code,
        )
        self.assertEqual(InvestigationStatus.FAILED, failure_execution.outcome.status)
        self.assertEqual(
            InvestigationFailureCode.PROVIDER_FAILED,
            failure_execution.outcome.failure.code,
        )
        self.assertNotIn("secret", failure_execution.outcome.failure.message.lower())

    def test_malformed_provider_output_and_invalid_evidence_are_rejected(self):
        malformed = _Provider(response={"case_id": self.case.case_id})
        invalid_evidence = _Provider(response={
            "case_id": self.case.case_id,
            "run_id": self.case.run_id,
            "status": "COMPLETED",
            "conclusion": "A result.",
            "possible_causes": [],
            "evidence_references": ["invented-evidence"],
            "checks_performed": [],
            "missing_evidence": [],
            "next_step": None,
            "confidence": "LOW",
            "human_review_required": True,
        })

        malformed_result = InvestigationService().investigate(self.case, malformed)
        evidence_result = InvestigationService().investigate(self.case, invalid_evidence)

        self.assertEqual(InvestigationStatus.FAILED, malformed_result.outcome.status)
        self.assertEqual(
            InvestigationFailureCode.INVALID_RESPONSE,
            malformed_result.outcome.failure.code,
        )
        self.assertEqual(InvestigationStatus.FAILED, evidence_result.outcome.status)
        self.assertEqual(
            InvestigationFailureCode.INVALID_EVIDENCE_REFERENCE,
            evidence_result.outcome.failure.code,
        )

    def test_verifier_failure_is_not_reported_as_verified(self):
        execution = InvestigationService(verifier=_FailingVerifier()).investigate(
            self.case,
            MockAIProvider(),
        )

        self.assertEqual(InvestigationStatus.FAILED, execution.outcome.status)
        self.assertIsNone(execution.outcome.verification)
        self.assertIsNone(execution.outcome.response)
        self.assertEqual(
            InvestigationFailureCode.VERIFIER_FAILED,
            execution.outcome.failure.code,
        )
        self.assertEqual(InvestigationEventType.FAILED, execution.audit_events[-1].event_type)
        self.assertIsNotNone(execution.audit_events[-1].response)
        self.assertNotIn("untrusted", execution.audit_events[-1].failure.message)

    def test_invalid_payload_stops_before_provider_call(self):
        provider = _Provider()
        execution = InvestigationService().investigate(
            self.case,
            provider,
            evidence_ids=[],
        )

        self.assertEqual(InvestigationStatus.FAILED, execution.outcome.status)
        self.assertEqual(
            InvestigationFailureCode.INVALID_PAYLOAD,
            execution.outcome.failure.code,
        )
        self.assertEqual(0, provider.calls)
        self.assertEqual(1, len(execution.audit_events))
        self.assertEqual(InvestigationEventType.FAILED, execution.audit_events[0].event_type)

    def test_audit_history_rejects_mutation_and_cross_run_events(self):
        first_event = create_audit_event(
            self.case,
            InvestigationEventType.REQUESTED,
            investigation_status=InvestigationStatus.RUNNING,
        )
        history = append_audit_event((), first_event)
        next_event = create_audit_event(
            self.case,
            InvestigationEventType.FAILED,
            investigation_status=InvestigationStatus.FAILED,
            failure=InvestigationFailure(
                stage=InvestigationFailureStage.PROVIDER,
                code=InvestigationFailureCode.PROVIDER_FAILED,
                message="The provider failed.",
                retryable=True,
            ),
        )

        with self.assertRaises(TypeError):
            append_audit_event(list(history), next_event)
        self.assertEqual(2, len(append_audit_event(history, next_event)))
        with self.assertRaises(ValueError):
            append_audit_event(history, first_event)

        other_run = build_run()
        other_row = next(
            row for row in other_run["result"]["reconciled_records"]
            if row["source_type"] == "PR"
            and row["record_details"].get("invoice_number") is None
        )
        other_case = DeterministicCaseBuilder().build(other_run, other_row["source_row_id"])
        foreign_event = create_audit_event(
            other_case,
            InvestigationEventType.REQUESTED,
            investigation_status=InvestigationStatus.RUNNING,
        )
        with self.assertRaises(ValueError):
            append_audit_event(history, foreign_event)

    def test_audit_events_are_case_scoped_and_exclude_payloads(self):
        execution = InvestigationService().investigate(self.case, MockAIProvider())
        event = execution.audit_events[0]

        self.assertEqual(self.case.run_id, event.run_id)
        self.assertEqual(self.case.row_id, event.row_id)
        self.assertEqual(tuple(item.evidence_id for item in self.case.evidence_items), event.evidence_ids)
        self.assertFalse(hasattr(event, "payload"))
        self.assertTrue(all(isinstance(item, str) for item in event.evidence_ids))


if __name__ == "__main__":
    unittest.main()
