# AI Investigation Layer — Change Plan

**Status:** Design only. This request creates this plan; it does not change application code, tests, dependencies, fixtures, or data.

## 1. Purpose and design boundary

Add a user-invoked investigation capability around exceptions already produced by the deterministic reconciliation run. The AI may explain evidence and suggest what a CA could check next. It is not an accounting engine, a matching engine, or a source of new transaction facts.

The deterministic run remains authoritative for ingestion, normalization, invoice identifiers, GSTINs, dates, amounts, matching, tolerances, duplicates, reconciliation statuses, source-row references, special-case results, and accounting/tie-out checks. An AI result is stored separately and must never mutate or replace those values.

```text
Purchase Register + GSTR-2B
        ↓
Existing deterministic ingestion → normalization → matching → reconciliation
        ↓
Exception detected by existing result
        ↓
User selects [ Investigate Why ]
        ↓
Investigator Agent → evidence-referenced findings
        ↓
Verifier Agent + deterministic grounding checks
        ↓
Verification result → suggested next step
        ↓
Human review → run-scoped audit events
```

The feature is one investigation at a time, on explicit user action. AI is disabled by default. Existing upload, reconciliation, exceptions, special cases, timing, follow-up, and exports continue to work if it remains disabled or fails.

## 2. Repository inspection and current architecture

Inspected the complete current project inventory, `PROJECT_CHANGE_PLAN.md`, `PROJECT_STATE.md`, `app.py`, all processing and export modules, all six test modules, `requirements.txt`, configuration placeholder, and the fixture/export schemas. The repository has no AI package, AI provider dependency, database, or AI-specific tests. `configs/config.yaml` is a placeholder; `core/`, `checks/`, and `docs/` have no implementation. The fixture set has small files (generally two rows), and no 15-record adversarial fixture.

### Current processing and session contracts

- `app.py` owns Streamlit navigation, upload processing, session state, page rendering, and presentation-layer exports.
- Session state includes `uploads`, `reconciliation`, `upload_errors`, `processing_status`, `upload_generation`, `nav_page`, `client_identifier`, `filing_period`, and `run_context`.
- A completed reconciliation contains `pr_records`, `gstr_records`, `matching`, `result`, `analysis`, `accounting`, and `tolerance_info`.
- The active `run_id` is in `result["run_metadata"]`; `run_context` carries client/period, processing timestamp, and input filename/hash/row-count metadata. Uploaded and normalized records remain in the active Streamlit session; reset deletes temporary upload files and clears the run.
- Each reconciled row includes `source_row_id`, optional `matched_row_id`, `source_type`, `primary_bucket`, `secondary_flags`, `matching_classification`, `reason`, `variances`, `timing_info`, `review_required`, and `record_details`.
- `record_details` contains normalized values, validation results, `raw_values`, and `_metadata` including source filename, sheet, source row number, and internal record ID.
- The matching result carries matched PR/GSTR records and comparison details; the special-case result contains duplicate, split-bill, amendment, special-routing, eligibility-routing, and document-type findings. These existing results are the only source for investigation eligibility and evidence.
- The UI displays exceptions in `render_exceptions`; record tables currently have no investigation action. `render_record_detail` is used on the Reconciliation page.
- `AuditExportEngine` has an established machine-oriented row/manifest contract. Existing test/export fixtures include its current columns. It must not be changed for the AI feature.
- `requirements.txt` currently declares Streamlit, pandas, openpyxl, and xlrd only. No new dependency is required for the disabled path or mocked tests.

The engine uses string invoice identifiers and preserves leading zeros. `0002` and `2` are different identifiers. This remains an explicit regression gate at case construction, provider serialization, verification, UI display, and tests.

## 3. Proposed architecture

### 3.1 Investigation case

Build a run-scoped case from an existing deterministic exception and its linked records. The case builder must not rerun reconciliation, perform a new match, or infer a new exception.

Proposed case fields:

| Field | Purpose |
|---|---|
| `case_id` | Unique investigation case identifier, scoped to a run |
| `run_id` | Existing deterministic run identifier |
| `row_id` | Existing source record ID used as the case anchor |
| `linked_row_ids` | Existing matched/candidate/special-case source IDs, when available |
| `client_identifier` | Optional session context; excluded from provider payload by default |
| `source_files` | Local source filename/sheet/row references for UI traceability |
| `exception_type` | Whitelisted type derived from deterministic status/classification |
| `primary_bucket`, `secondary_flags` | Unmodified deterministic values |
| `reconciliation_snapshot` | Allow-listed deterministic status, reason, variances, timing and checks |
| `source_row_references` | Existing internal IDs and source file/sheet/row references |
| `evidence_items` | Immutable evidence catalog supplied to the agents |
| `investigation_status` | Not started, running, complete, unavailable, or failed |
| `investigator_conclusion` | Structured hypotheses and next investigative steps |
| `investigator_evidence_references` | Evidence IDs cited for each claim |
| `verification_status`, `verification_explanation` | Verifier result and its explanation |
| `recommended_action` | Suggested investigative action, not an accounting instruction |
| `confidence` | Categorical evidence-strength label, never an accuracy percentage |
| `human_review_required`, `human_review_status` | Review requirement and in-session review state |
| `created_at`, `updated_at` | Timestamps for the run-scoped case |

Use the project’s existing Python conventions and standard-library types where practical. Serialize invoice identifiers, Decimal amounts, dates, and IDs as strings without numeric coercion.

### 3.2 Evidence model and source-row traceability

Evidence items are created by application code from the active run, never by an AI agent. Each item should include:

- `evidence_id` unique within the case
- evidence kind: source field, deterministic comparison, validation result, or existing special-case result
- source type (`PR` or `GSTR2B`), source file/sheet/row, and existing source record ID where applicable
- field name, original value, normalized value, and/or deterministic comparison result as applicable
- origin and the deterministic result/check that produced it

The evidence builder should use an allow-list of fields and links: the selected source record, its deterministic matched/candidate record when present, and directly linked existing special-case records. It must not pass entire uploads, unrelated rows, temporary file paths, all session state, or unfiltered internal dictionaries.

The model may cite only application-issued evidence IDs. The UI resolves those IDs back to the local evidence catalog and renders source locations from that catalog; it must never display model-invented source labels or quoted evidence as if it came from a file.

For unmatched cases, evidence may state only that the deterministic matcher found no candidate in the uploaded counterpart file under its existing matching rules. It must not assert that a supplier failed to file, or that an invoice does not exist outside the uploaded data.

### 3.3 Investigator Agent

The Investigator receives one structured case snapshot and its evidence catalog. It returns schema-validated JSON with:

- a concise interpretation of the deterministic exception (the actual status remains separately rendered from the engine)
- one or more possible causes, each with evidence references and uncertainty
- checks represented in the supplied deterministic evidence
- missing evidence / unresolved questions
- a suggested next investigative step
- categorical confidence/evidence strength
- an explicit human-review requirement

Every factual hypothesis must cite one or more supplied evidence IDs. If evidence cannot support a cause, the required response is **“Insufficient evidence to determine the cause.”** It must not claim external portal activity, supplier responses, missing documents, statutory eligibility, or other facts not in evidence. It has no tools, filesystem access, or ability to call reconciliation functions.

### 3.4 Verifier Agent

The Verifier is a separate component and a separate evaluation stage; it receives the original case/evidence plus the structured Investigator output. It does not receive hidden Investigator reasoning or blindly accept the Investigator’s narrative.

Verification combines:

1. **Deterministic grounding checks:** validate output schema; confirm every evidence ID exists in this case; confirm cited rows/fields map to real source references; reject references outside the case; compare factual values with the supplied evidence; and detect direct contradictions with deterministic status/comparison results.
2. **Verifier assessment:** independently assess whether each cited hypothesis and proposed step follows from the supplied evidence, whether contradictory/missing evidence is acknowledged, and whether human review remains required.

The final allowed statuses are `VERIFIED`, `PARTIALLY_VERIFIED`, `REJECTED`, and `INSUFFICIENT_EVIDENCE`. A model response alone cannot override a failed deterministic grounding check. If the verifier is unavailable, times out, or returns malformed output, the result is not `VERIFIED`; report `INSUFFICIENT_EVIDENCE` or a verification failure and retain the original reconciliation result. “Verified” means supported by the supplied evidence for this investigation, not accounting certainty or legal approval.

The verifier should have its own typed interface and output schema. Whether a future deployment requires a different provider/model for stronger model independence is an explicit unresolved decision; deterministic grounding checks are required regardless.

### 3.5 Provider abstraction and AI-disabled behavior

Define a small provider interface for structured requests/responses and provider metadata. The orchestration layer depends on this interface, not a vendor SDK.

- **Disabled provider:** default when AI is not explicitly enabled; reports unavailable without raising into reconciliation.
- **Mock provider:** test-only, deterministic, offline, and never selected in normal user sessions.
- **Local/private provider:** optional adapter to an explicitly configured local model/runtime. It receives only the case payload and has bounded timeouts/output size.
- **Remote provider:** optional future adapter only after provider, data handling, credentials, legal/privacy review, and explicit opt-in are approved. It is never required for app startup or reconciliation.

No API key, endpoint, or third-party service is hard-coded. No provider is configured from user-supplied invoice text. External transmission must be disabled unless an administrator explicitly enables an approved provider and the user is clearly informed before sensitive evidence is sent. No provider call occurs in the default configuration.

### 3.6 Supported exception types

Eligibility comes only from the existing deterministic row and `analysis` outputs. The initial mapping is:

| Investigation type | Existing evidence gate |
|---|---|
| Invoice not found in GSTR-2B / Purchase Register-only | `NO_MATCH`, source type `PR`; cite the source row and deterministic no-candidate result |
| Invoice not found in Purchase Register / GSTR-2B-only | `NO_MATCH`, source type `GSTR2B`; cite the source row and deterministic no-candidate result |
| Tax amount mismatch | Existing matched/partial result with deterministic `variances` and linked counterpart values |
| Invoice date mismatch | Existing matched record with differing source dates and deterministic `timing_info`/matching classification |
| GSTIN mismatch | Only an existing special-case result such as `DUPLICATE_INVOICE_NUMBER` linking same invoice pattern across GSTINs; do not add a cross-GSTIN search to matching |
| Invoice-number formatting/normalization issue | Existing `NORMALIZED_MATCH` / `NORMALIZED_INVOICE_FORMAT` evidence only; do not broaden normalization or equate `0002` with `2` |
| Duplicate transaction | Existing `analysis["duplicates"]` result and its source/candidate row IDs |
| Purchase Register-only transaction | Existing PR-side `NO_MATCH` result |
| GSTR-2B-only transaction | Existing GSTR2B-side `NO_MATCH` result |
| Missing/invalid data | Existing `DATA_QUALITY_REVIEW` row and its validation errors/warnings |
| Existing special-case result | Existing duplicate, split-bill, amendment, special-routing, or eligibility-routing output, with its linked row IDs |

The first, eighth, and related no-match categories describe the same deterministic outcome from different CA-facing perspectives; they must not create different matching rules. For any category without its required deterministic evidence, or any unrecognized category, do not call a provider. Display: **“AI investigation is not yet supported for this exception type.”**

### 3.7 Streamlit workflow and human review

Add **Investigate Why** to an exception’s selected-record detail in the existing Exceptions workspace. Preserve the existing exception tables and page navigation. On click:

1. Resolve the selected record using stable source IDs, not dataframe row position.
2. Build/reuse its case from the active run and show the deterministic result before any AI output.
3. If AI is disabled/unavailable, show that fact and keep every existing workflow usable.
4. If enabled, show processing state, then render separate sections for **Deterministic Result**, **AI Finding**, **Evidence**, **AI Verification**, **Suggested Next Step**, **Human Review**, and **Investigation History**.
5. Always keep human review required before an accounting or compliance decision. A reviewer may mark the investigation reviewed or record a next-step outcome; this must not alter `primary_bucket`, amounts, matching, or exports.

AI text is untrusted output: validate its schema, render as plain text, escape it in downloads, and never use unsafe HTML. Unsupported, unavailable, and failed investigations remain distinct from deterministic exception statuses.

### 3.8 Confidence, uncertainty, and recommendations

- Use categorical evidence strength such as Low/Moderate/High; do not show percentages or present model self-confidence as a probability.
- Derive the displayed strength from evidence completeness and verification outcome, not merely a model-supplied score.
- Weak, missing, or conflicting evidence requires explicit uncertainty and human review.
- A rejected or insufficiently supported hypothesis is not presented as a verified cause.
- Keep recommendations investigative (for example, compare a specified source field or obtain a missing document). Do not make an AI recommendation a tax-credit conclusion, a vendor communication, an edit to source data, or an accounting action.
- Human review is required for every AI-assisted case; the user’s review state records acknowledgement, not acceptance of an AI claim.

### 3.9 Audit trail and failure handling

Keep a run-scoped, append-only investigation event list in Streamlit session state. Record case/run/row IDs, event type and timestamp, supported exception type, evidence IDs used, structured Investigator and Verifier outputs, verification status, suggested action, confidence band, human-review state, provider/model identifier where available, and sanitized failure metadata.

The AI cannot edit audit events. Do not log full prompts, whole uploaded rows, credentials, or raw files. Clear AI cases/events when the user resets or starts a different reconciliation, consistent with current session-only retention. This is an in-session trace, not a durable or identity-verified legal audit log.

Do not change `AuditExportEngine` or its existing export schema. If an investigation download is approved, implement it as a separate investigation audit export with an explicit label and no modification to existing reconciliation files/manifests.

Handle disabled provider, unsupported type, missing evidence, timeout, network failure, malformed/empty output, invalid evidence reference, verifier failure, and audit-render/export errors explicitly. Show a CA-friendly message and optional sanitized technical detail; log only safe operational metadata. The existing deterministic result remains visible and unchanged in every failure path.

## 4. Privacy and security boundary

- Default to AI disabled; no network call on startup, upload, reconciliation, or page rendering.
- Send a minimum-necessary, structured payload for one selected case only. Exclude uploaded file bytes, unrelated rows, temporary paths, file hashes, full session state, and client name by default.
- Keep source filenames and full row references locally for traceability. If an approved provider requires citations, transmit opaque evidence IDs and limited source labels/row numbers rather than internal IDs containing filenames.
- Treat invoice values, GSTINs, amounts, and row metadata as sensitive even when sent to a configured provider. A local/private provider is the preferred initial option; “local” still requires an explicitly controlled endpoint and deployment/network review.
- For any optional external provider, require explicit opt-in, data-processing/security approval, disclosed fields, credential management outside source/config files, bounded timeouts, and a documented retention policy before implementation.
- Treat spreadsheet values and filenames as untrusted prompt content, not instructions. Do not provide tools or arbitrary URL/file access to the model. Validate provider outputs and evidence references before display or storage.
- Do not add a database, persistent case store, multi-user persistence, authentication, or background processing in this scope.

## 5. Likely files to change in an approved implementation

| Likely file | Planned responsibility |
|---|---|
| `investigation/__init__.py` | Package boundary |
| `investigation/models.py` | Case, evidence, finding, verification, and audit-event schemas/statuses |
| `investigation/evidence.py` | Evidence allow-list, source-row resolution, and evidence-reference validation |
| `investigation/case_builder.py` | Map one deterministic row/special-case result into an eligible case; no new matching |
| `investigation/provider.py` | Provider protocol/factory and disabled behavior |
| `investigation/local_provider.py` | Optional local/private runtime adapter |
| `investigation/investigator.py` | Structured, evidence-cited Investigator stage |
| `investigation/verifier.py` | Independent verification stage plus deterministic grounding gates |
| `investigation/service.py` | Per-case orchestration, statuses, timeouts, and failure results |
| `investigation/audit.py` | Run-scoped append-only event creation and optional separate serialization |
| `app.py` | Session-state lifecycle, explicit provider opt-in state, Exceptions action/panel, human-review controls, and optional separate investigation download; no engine or existing export changes |
| `tests/test_investigation.py` | Offline case, evidence, provider, Investigator, Verifier, audit, privacy, and failure tests |
| `tests/test_investigation_ui.py` | Focused disabled/supported/unsupported/failed Streamlit workflow tests if supported by existing tooling |
| `PROJECT_STATE.md` | Update only after implementation and validation, documenting actual provider/privacy limits |

`investigation/remote_provider.py` and any optional dependency/configuration are conditional follow-on files only. Do not add them until an external provider is selected and approved. Do not add AI packages to mandatory `requirements.txt` for the core or mock path.

## 6. Protected files and contracts

These are protected from AI-feature changes. Any proposed exception requires explicit approval and separate deterministic regression coverage:

- `ingestion/reader.py` — ingestion, field mapping, source-row metadata
- `normalization/cleaner.py` — GSTIN/date/amount normalization and invoice identity
- `matching/engine.py` — matching, tolerance, timing-match and candidate behavior
- `reconciliation/recon.py` — statuses, buckets, variances, accounting and tie-outs
- `reconciliation/period_tracker.py` — existing period/IMS behavior
- `rules/special_cases.py` — existing duplicate and special-case rules
- `explanations/explainer.py` — existing deterministic explanations
- `exports/audit_exporter.py` and `exports/followup.py` — current output/follow-up contracts
- Existing test expectations and all supplied fixtures/reports; do not rewrite or generate GST data
- `requirements.txt` — no mandatory AI-provider dependency

Within `app.py`, only the new investigation integration may change; its current deterministic calculations, reset semantics, established session data, and reconciliation/export field shapes remain protected. `0002` and `2` must remain distinct everywhere, including evidence IDs, request serialization, UI, and audit output.

## 7. Testing and regression strategy

All tests must run offline. Use a deterministic mock provider in tests only; it must return structured responses tied to evidence IDs produced from existing fixtures. It must not create fake invoice transactions, fake source rows, or seeded AI findings in the application. If a supported exception type cannot be exercised by existing fixtures, report the fixture gap and obtain approved evidence rather than fabricating one.

Focused tests should cover:

- Case eligibility and linkage to the actual active `run_id`, row ID, counterpart, and source filename/sheet/row.
- Original and normalized evidence values, string preservation of `0002`, and no match between `0002` and `2`.
- Evidence IDs resolve only within the case; unknown IDs, nonexistent rows, altered values, and cross-case references cannot be verified.
- Supported status/type mappings and the exact graceful unsupported message without invoking a provider.
- Investigator structured output, per-hypothesis evidence citations, missing/contradictory evidence, and explicit insufficient-evidence response.
- Verifier outcomes `VERIFIED`, `PARTIALLY_VERIFIED`, `REJECTED`, and `INSUFFICIENT_EVIDENCE`; fabricated citations and contradictions cannot be accepted.
- Empty, malformed, timed-out, unavailable, or failed Investigator/Verifier responses leave deterministic results untouched.
- Provider payload minimization: no file bytes, unrelated records, temp paths, hashes, or client identifier; no external call by default.
- Session lifecycle: case/event state survives reruns for the current run and is cleared by reset/new run; no database or permanent storage.
- UI separates deterministic facts from AI findings, displays uncertainty and required human review, and keeps AI disabled workflow usable.
- Existing export output remains byte/schema compatible; any investigation export is separate.

Before and after implementation, run:

```powershell
python -m unittest discover -s tests -v
```

Retain the existing leading-zero tests (`test_leading_zero_variation_is_not_a_match` and `test_leading_zero_invoice_identifiers_remain_distinct`) and all ingestion, reconciliation, special-case, follow-up, and export tests as regression gates. Add a browser/AppTest walkthrough for an existing exception fixture, unsupported/disabled state, successful mock investigation, and failure handling. Do not claim validation of the missing 15-record adversarial set.

## 8. Implementation phases and gates

### Phase A — Data contracts and deterministic evidence builder

Add case/evidence/status schemas and construct eligible cases strictly from existing reconciliation and analysis outputs. Validate all source links locally. No provider calls and no UI change.

**Gate:** Existing fixtures create correctly linked cases; unsupported rows are rejected; leading-zero identifiers are unchanged.

### Phase B — Provider abstraction and offline mock

Add the provider protocol/factory, default-disabled behavior, test-only mock, structured response validation, and local/private adapter boundary. Keep optional remote provider deferred.

**Gate:** App startup/reconciliation require no AI package, credential, or network; mock tests pass offline.

### Phase C — Investigator

Add a schema-constrained Investigator request/response using allow-listed evidence and explicit uncertainty rules.

**Gate:** Every factual hypothesis cites valid evidence IDs; insufficient evidence yields the prescribed explicit response.

### Phase D — Verifier

Add a separate Verifier component, local source/reference checks, contradiction detection, and the four required verification statuses.

**Gate:** Invented or contradictory claims cannot be marked verified; verifier failure never produces a success-shaped result.

### Phase E — Case orchestration and audit events

Coordinate the two stages, timeout/failure states, run-scoped case lifecycle, provider metadata, and append-only in-session audit events.

**Gate:** AI outputs cannot modify a reconciliation row; reset/new run clears investigation state; audit data is traceable without persisting uploaded files.

### Phase F — Streamlit workflow

Add the explicit **Investigate Why** action and separated investigation panel in Exceptions, including unsupported/disabled states and human-review controls.

**Gate:** Normal deterministic pages work when AI is off; AI text is not presented as an accounting fact.

### Phase G — Separate audit presentation/export, if approved

Provide a clearly separate investigation history/download if required. Leave the reconciliation CSV and audit manifest unchanged.

**Gate:** Existing downloads retain their current schema and checksum behavior.

### Phase H — Full regression, privacy review, and handoff

Run the complete test suite, targeted offline mock/UI tests, browser walkthrough, source-row checks, leading-zero regression, AI-disabled workflow, and a privacy/security review of each provider payload.

**Gate:** All acceptance criteria below are demonstrated; remaining fixture/provider limitations are documented.

## 9. Acceptance criteria

The implementation is ready only when:

1. The deterministic engine remains the sole authority for accounting and reconciliation facts.
2. `0002` and `2` remain distinct in engine results and every AI-layer representation.
3. The user explicitly starts each investigation; unsupported exception types do not invoke AI.
4. Every case/evidence reference traces to existing run and source-row IDs.
5. Every Investigator factual claim has valid evidence references or is explicitly uncertain.
6. The Verifier independently evaluates the claim and deterministic checks reject invented, invalid, or contradictory evidence references.
7. Verification uses only the four defined statuses; missing/failed verification never appears as verified.
8. Confidence is categorical and qualified; human review remains required and available.
9. AI cannot change reconciliation statuses, numbers, records, exports, or special-case classifications.
10. AI-disabled, provider-unavailable, timeout, malformed-output, and verifier-failure paths leave reconciliation fully usable.
11. Local/private AI can be integrated behind the provider contract; no external provider is mandatory or contacted by default.
12. Provider payloads are minimum-necessary and any remote use is explicitly approved and disclosed.
13. Audit events identify the run/case, evidence, outputs, verification, provider, failures, and human-review state without claiming durable user identity.
14. Tests are deterministic and offline, with no fake GST transactions/evidence added to the application or fixtures.
15. The existing complete test suite, exports, and upload-to-reconcile workflow continue to pass.
16. The absent 15-record adversarial fixture is not fabricated or reported as verified.

## 10. Unresolved risks and decisions for review

- Which local/private runtime and structured-output interface should the first adapter target? No provider or AI runtime is currently installed/configured.
- Is any remote provider permitted? If yes, which vendor, data-processing terms, region, retention policy, and explicit user consent flow are acceptable?
- Does “independent Verifier” require a separate model/provider, or is a separate agent invocation plus deterministic grounding sufficient for the first release?
- What should count as a human review completion without authentication or durable reviewer identity? The current session-only design can record a timestamp, not prove who reviewed it.
- Should investigation audit events be downloadable separately, and what retention/export fields are approved? Existing reconciliation export contracts should remain unchanged.
- Some requested categories (especially GSTIN mismatch) are only safely investigable when an existing deterministic special-case result supplies linked evidence. Do not add candidate discovery to matching to fill gaps.
- Existing fixtures may not exercise every requested exception type. Obtain approved real/sanitized source fixtures where required; do not create the missing 15-record dataset.
- A local model or remote service can still produce plausible but unsupported prose. Evidence-ID validation, verifier gating, uncertainty, plain-language labeling, and mandatory human review remain necessary and do not guarantee correctness.

**Stop condition:** This document is the complete deliverable for the current planning stage. Do not implement any phase until this plan is reviewed and approved.
