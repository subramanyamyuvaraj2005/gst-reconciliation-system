import re
from dataclasses import dataclass

from .builders import validate_evidence_reference
from .models import (
    ConfidenceBand,
    EvidenceItem,
    EvidenceKind,
    InvestigationCase,
    VerificationStatus,
)
from .provider import (
    InvestigationPayload,
    InvestigationProviderResponse,
    InvalidProviderResponseError,
    ProviderError,
    build_investigation_payload,
    validate_provider_response,
)


_TOKEN_RE = re.compile(r"[a-z0-9]+", re.IGNORECASE)
_NUMBER_RE = re.compile(r"(?<![a-z])\d+(?:,\d{3})*(?:\.\d+)?", re.IGNORECASE)
_LABELED_INVOICE_REFERENCE_RE = re.compile(
    r"\binvoice\s+(?:number|no\.?)\s*(?:is\s+|:|#)?\s*([A-Za-z0-9][A-Za-z0-9./-]*)",
    re.IGNORECASE,
)
_NUMBERED_INVOICE_REFERENCE_RE = re.compile(
    r"\binvoice\s+(?:is\s+)?([A-Za-z0-9][A-Za-z0-9./-]*\d[A-Za-z0-9./-]*)",
    re.IGNORECASE,
)
_STOP_WORDS = {
    "a", "an", "and", "are", "as", "at", "be", "been", "being", "by",
    "case", "could", "deterministic", "for", "from", "has", "have", "in",
    "is", "it", "may", "might", "of", "on", "or", "possible", "record",
    "records", "result", "run", "should", "the", "this", "to", "was", "were",
    "with", "would",
}
_MISSING_WORDS = {"absent", "missing", "unavailable"}
_INVOICE_NON_VALUES = _MISSING_WORDS | {"not", "none", "present", "unknown"}
_UNSAFE_ACTION_PATTERNS = (
    re.compile(r"\bapprove\b.*\b(?:itc|tax credit|credit claim)\b", re.IGNORECASE),
    re.compile(r"\bclaim\b.*\b(?:itc|tax credit)\b", re.IGNORECASE),
    re.compile(r"\bfile\b.*\b(?:gst|gstr|return)\b", re.IGNORECASE),
    re.compile(r"\bbook\b.*\b(?:itc|tax credit)\b", re.IGNORECASE),
    re.compile(r"\b(?:pay|remit|refund)\b.*\b(?:gst|tax|itc|credit)\b", re.IGNORECASE),
    re.compile(
        r"\b(?:change|modify|alter|update|correct)\b.*"
        r"\b(?:source|invoice|gstin|amount|tax|data|record)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:email|contact|message|ask|request)\b.*\b(?:supplier|vendor)\b",
        re.IGNORECASE,
    ),
)


@dataclass(frozen=True)
class VerificationResult:
    status: VerificationStatus
    explanation: str
    evidence_references: tuple
    contradictions: tuple
    unsupported_claim_count: int
    confidence: ConfidenceBand
    human_review_required: bool = True
    method: str = "Deterministic evidence-grounding checks"

    def __post_init__(self):
        if self.status not in (
            VerificationStatus.VERIFIED,
            VerificationStatus.PARTIALLY_VERIFIED,
            VerificationStatus.REJECTED,
            VerificationStatus.INSUFFICIENT_EVIDENCE,
        ):
            raise ValueError("Verification result must use a final verification status.")
        if not isinstance(self.explanation, str) or not self.explanation:
            raise ValueError("Verification explanation must be a non-empty string.")
        if not isinstance(self.evidence_references, tuple) or any(
            not isinstance(item, str) or not item for item in self.evidence_references
        ):
            raise TypeError("Verification evidence references must be an immutable tuple.")
        if not isinstance(self.contradictions, tuple) or any(
            not isinstance(item, str) or not item for item in self.contradictions
        ):
            raise TypeError("Verification contradictions must be an immutable tuple of strings.")
        if isinstance(self.unsupported_claim_count, bool) or not isinstance(
            self.unsupported_claim_count, int
        ) or self.unsupported_claim_count < 0:
            raise ValueError("Unsupported claim count must be a non-negative integer.")
        if not isinstance(self.confidence, ConfidenceBand):
            raise TypeError("Verification confidence must be a ConfidenceBand.")
        if self.human_review_required is not True:
            raise ValueError("Human review must remain required for AI-assisted cases.")


class DeterministicVerifier:
    """Independently grounds claims against case evidence without a second model."""

    @staticmethod
    def _result(status, explanation, *, references=(), contradictions=(), unsupported=0, confidence=ConfidenceBand.LOW):
        return VerificationResult(
            status=status,
            explanation=explanation,
            evidence_references=tuple(references),
            contradictions=tuple(contradictions),
            unsupported_claim_count=unsupported,
            confidence=confidence,
        )

    def verify(self, case, payload, response):
        if not isinstance(case, InvestigationCase):
            return self._result(
                VerificationStatus.REJECTED,
                "The investigation case could not be validated.",
                contradictions=("Invalid investigation case.",),
            )
        if not isinstance(payload, InvestigationPayload):
            return self._result(
                VerificationStatus.REJECTED,
                "The provider payload could not be validated.",
                contradictions=("Invalid investigation payload.",),
            )
        if payload.case_id != case.case_id or payload.run_id != case.run_id:
            return self._result(
                VerificationStatus.REJECTED,
                "The payload has a case or run mismatch with the supplied case.",
                contradictions=("Case or run reference mismatch.",),
            )

        try:
            expected_payload = build_investigation_payload(case, payload.evidence_ids)
            if expected_payload != payload:
                raise ValueError("Payload differs from deterministic case evidence.")
            if not isinstance(response, InvestigationProviderResponse):
                raise InvalidProviderResponseError("Investigator response was not structurally validated.")
            validated_response = validate_provider_response(
                response,
                payload,
                response.provider_metadata,
            )
            for evidence_id in payload.evidence_ids:
                validate_evidence_reference(case, evidence_id)
        except (ValueError, TypeError, ProviderError) as error:
            return self._result(
                VerificationStatus.REJECTED,
                "The investigator output or its evidence references did not pass validation.",
                contradictions=(str(error),),
            )

        references = validated_response.evidence_references
        if validated_response.status.value == "INSUFFICIENT_EVIDENCE":
            if validated_response.conclusion != "Insufficient evidence to determine the cause.":
                return self._result(
                    VerificationStatus.REJECTED,
                    "The insufficient-evidence response did not use the required conclusion.",
                    references=references,
                    contradictions=("Insufficient-evidence conclusion mismatch.",),
                )
            return self._result(
                VerificationStatus.INSUFFICIENT_EVIDENCE,
                "The supplied evidence is insufficient to determine a cause. Human review remains required.",
                references=references,
            )

        if not references:
            return self._result(
                VerificationStatus.INSUFFICIENT_EVIDENCE,
                "The investigator conclusion did not cite any supplied evidence.",
            )

        evidence_by_id = {item.evidence_id: item for item in case.evidence_items}
        verified_claims = 0
        unsupported_claims = 0
        contradictions = []
        claims = [
            (validated_response.conclusion, references),
        ]
        claims.extend(
            (cause.statement, cause.evidence_references)
            for cause in validated_response.possible_causes
        )
        claims.extend(
            (check, references)
            for check in validated_response.checks_performed
        )

        for claim, claim_references in claims:
            cited_items = [evidence_by_id[item] for item in claim_references]
            contradiction = self._find_contradiction(
                claim,
                case,
                cited_items,
                claim_references,
                payload,
            )
            if contradiction:
                contradictions.append(contradiction)
                continue
            if self._is_grounded(claim, cited_items, claim_references, case, payload):
                verified_claims += 1
            else:
                unsupported_claims += 1

        action = validated_response.next_step
        if action and any(pattern.search(action) for pattern in _UNSAFE_ACTION_PATTERNS):
            contradictions.append("The suggested next step is an accounting or tax decision.")

        if contradictions:
            return self._result(
                VerificationStatus.REJECTED,
                "The investigator output contains a contradiction or an unsupported concrete value.",
                references=references,
                contradictions=tuple(dict.fromkeys(contradictions)),
                unsupported=unsupported_claims,
            )
        if unsupported_claims or validated_response.missing_evidence:
            return self._result(
                VerificationStatus.PARTIALLY_VERIFIED,
                "Some claims are supported by the cited evidence, but uncertainty or missing evidence remains.",
                references=references,
                unsupported=unsupported_claims,
                confidence=ConfidenceBand.LOW,
            )

        confidence = (
            ConfidenceBand.HIGH
            if verified_claims and not validated_response.missing_evidence
            else ConfidenceBand.MODERATE
        )
        return self._result(
            VerificationStatus.VERIFIED,
            "The investigator's claims are directly supported by the cited case evidence. This is not an accounting or legal approval.",
            references=references,
            confidence=confidence,
        )

    @staticmethod
    def _evidence_text(item):
        values = [item.kind.value, item.field_name or ""]
        if item.original_value is not None:
            values.append(item.original_value)
        if item.normalized_value is not None:
            values.append(item.normalized_value)
        for fact in item.facts:
            values.extend((fact.name, fact.value))
        return " ".join(values)

    @staticmethod
    def _meaningful_tokens(text):
        return {
            token.lower()
            for token in _TOKEN_RE.findall(text)
            if token.lower() not in _STOP_WORDS
            and not re.fullmatch(r"e\d{4,}", token, re.IGNORECASE)
        }

    @staticmethod
    def _number_tokens(text):
        normalized = _NUMBER_RE.sub(
            lambda match: match.group(0).replace(",", ""),
            text,
        )
        return set(re.findall(r"\d+", normalized))

    def _claim_evidence_text(self, cited_items, evidence_ids, payload):
        evidence_text = " ".join(self._evidence_text(item) for item in cited_items)
        cited_ids = set(evidence_ids)
        source_references = [
            reference
            for reference in payload.source_row_references
            if cited_ids.intersection(reference.evidence_ids)
        ]
        evidence_text += " " + " ".join(
            f"{reference.source_type} "
            f"{'GSTR-2B GSTR 2B' if reference.source_type == 'GSTR2B' else 'Purchase Register'} "
            f"{reference.source_row_num}"
            for reference in source_references
        )
        return evidence_text

    def _is_grounded(self, claim, cited_items, evidence_ids, case, payload):
        evidence_text = self._claim_evidence_text(cited_items, evidence_ids, payload)
        evidence_numbers = self._number_tokens(evidence_text)
        evidence_numbers.update(self._number_tokens(case.case_id + " " + case.run_id))
        claim_numbers = self._number_tokens(claim)
        if not claim_numbers.issubset(evidence_numbers):
            return False

        claim_tokens = self._meaningful_tokens(claim)
        evidence_tokens = self._meaningful_tokens(evidence_text)
        if any(item.kind == EvidenceKind.RECONCILIATION_RESULT for item in cited_items):
            snapshot_text = " ".join(
                [case.exception_type.value, case.primary_bucket]
                + list(case.secondary_flags)
                + [f"{fact.name} {fact.value}" for fact in case.reconciliation_snapshot]
            )
            evidence_tokens.update(self._meaningful_tokens(snapshot_text))
        evidence_tokens.update({"purchase", "register", "gstr", "2b"})
        return bool(claim_tokens) and claim_tokens.issubset(evidence_tokens)

    def _find_contradiction(self, claim, case, cited_items, evidence_ids, payload):
        known_invoice_numbers = {
            value
            for item in payload.evidence_items
            if item.field_name == "invoice_number"
            for value in (item.original_value, item.normalized_value)
            if value
        }
        invoice_references = (
            _LABELED_INVOICE_REFERENCE_RE,
            _NUMBERED_INVOICE_REFERENCE_RE,
        )
        for pattern in invoice_references:
            for match in pattern.finditer(claim):
                value = match.group(1).rstrip(".,;:")
                if value.lower() in _INVOICE_NON_VALUES:
                    continue
                if value not in known_invoice_numbers:
                    return "The claim refers to an invoice identifier not present in the supplied evidence."

        evidence_text = self._claim_evidence_text(cited_items, evidence_ids, payload)
        evidence_numbers = self._number_tokens(evidence_text)
        evidence_numbers.update(self._number_tokens(case.case_id + " " + case.run_id))
        if not self._number_tokens(claim).issubset(evidence_numbers):
            return "The claim contains a concrete numeric value absent from its cited evidence."

        claim_lower = claim.lower()
        for field_name, aliases in (
            ("invoice_number", ("invoice", "invoice number", "invoice no")),
            ("gstin", ("gstin", "supplier gstin")),
            ("invoice_date", ("invoice date", "date")),
        ):
            known_values = [
                value
                for item in payload.evidence_items
                if item.field_name == field_name
                for value in (item.original_value, item.normalized_value)
                if value
            ]
            field_mentioned = any(alias in claim_lower for alias in aliases)
            if not field_mentioned:
                continue
            says_missing = bool(re.search(r"\b(?:missing|absent|not present)\b", claim_lower))
            says_present = bool(re.search(r"\b(?:present|available|provided)\b", claim_lower))
            if says_missing and known_values:
                return f"The claim says {field_name.replace('_', ' ')} is missing, but supplied evidence contains a value."
            if says_present and not known_values:
                return f"The claim says {field_name.replace('_', ' ')} is present, but supplied evidence has no value."

        no_match_buckets = {"NO_MATCH", "DATA_QUALITY_REVIEW", "AMBIGUOUS_MATCH"}
        says_matched = bool(re.search(r"\bmatched\b", claim_lower))
        negates_match = any(term in claim_lower for term in ("not matched", "unmatched", "no match"))
        if case.primary_bucket in no_match_buckets and says_matched and not negates_match:
            return "The claim says the record matched, contrary to the deterministic reconciliation status."
        if case.primary_bucket == "MATCHED" and negates_match:
            return "The claim says the record did not match, contrary to the deterministic reconciliation status."
        return None


def verify_investigation(case, payload, response):
    return DeterministicVerifier().verify(case, payload, response)
