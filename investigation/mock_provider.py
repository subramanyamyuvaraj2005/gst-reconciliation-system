from .models import ConfidenceBand
from .provider import (
    AIProvider,
    InvestigationPayload,
    InvestigationProviderResponse,
    ProviderAvailability,
    ProviderMetadata,
    ProviderResponseStatus,
    ProviderStatus,
    ProviderFailureError,
)


class MockAIProvider(AIProvider):
    """Offline contract-test provider; it never invents or infers GST findings."""

    @property
    def metadata(self):
        return ProviderMetadata(
            provider_name="deterministic-mock",
            version="1",
            model_name=None,
            is_mock=True,
            network_enabled=False,
        )

    def status(self):
        return ProviderStatus(
            availability=ProviderAvailability.AVAILABLE,
            message="The offline mock provider is ready for contract tests.",
        )

    def investigate(self, payload):
        if not isinstance(payload, InvestigationPayload):
            raise ProviderFailureError("Mock provider requires a structured case payload.")
        return InvestigationProviderResponse(
            case_id=payload.case_id,
            run_id=payload.run_id,
            status=ProviderResponseStatus.INSUFFICIENT_EVIDENCE,
            conclusion="Insufficient evidence to determine the cause.",
            possible_causes=(),
            evidence_references=(),
            checks_performed=(),
            missing_evidence=(),
            next_step=None,
            confidence=ConfidenceBand.LOW,
            human_review_required=True,
            provider_metadata=self.metadata,
        )
