# Project State - GST Reconciliation System

## Module Status
- Ingestion: CSV and Excel ingestion with column alias mapping.
- Normalization: GSTIN, invoice, date, and decimal normalization.
- Matching: exact, normalized, tolerance, timing, ambiguity, and unmatched routing.
- Reconciliation: bucketed reconciliation and input/output tie-outs.
- IMS & Period / Timing Tracker: period and IMS-state logic.
- Explanation Engine: rule-based explanations.
- Vendor Follow-Up Engine: discrepancy follow-up grouping and draft generation.
- Audit-Proof Export Engine: escaped CSV export and SHA-256 manifest.
- UI: CA-facing Streamlit application with an explicit upload flow and an opt-in synthetic-data demo. Both use the same reconciliation pipeline and session-backed Overview, exceptions, special cases, timing, vendor follow-up, and audit/export workspaces.
- AI investigation scaffolding: deterministic case/evidence contracts, a case-scoped provider interface, an offline test mock, an optional loopback-only Ollama adapter (default model `gemma2:2b`), a deterministic evidence-grounding verifier, explicit per-case orchestration, immutable run-scoped audit events, an Exceptions-page investigation panel, and a separate formula-escaped investigation audit CSV. AI remains disabled by default; local Ollama requires an explicit per-run opt-in and an explicit investigation click. Audit history is session-only and is cleared on reset or run change.

## Production Data Rule
The application does not load demo, fixture, or test GST records at startup. The
recruiter demo loads only the bundled synthetic sample files after an explicit
user action. All reconciliation state is in the active Streamlit session and is
cleared by reset.

## Matching / Scope Notes
- Invoice separators and surrounding whitespace are normalized for matching; leading zeros are preserved. For example, `0002` and `2` are distinct identifiers.
- Current uploads support Purchase Register and GSTR-2B files in CSV/XLSX/XLS formats.
- Vendor names, Cess, GSTR-1, and GSTR-3B are not part of the current required-field mapping.
- Period/IMS indicators are review aids and do not determine statutory ITC eligibility.
- Session data is not persisted after the active application session ends.

## Verification Status
Run `python -m unittest discover -s tests -v` for the complete suite. Provider contract tests run offline with mocked Ollama HTTP responses. The optional Phase C live smoke test reached `gemma2:2b` through `http://127.0.0.1:11434` and passed structured-response and evidence-reference validation. Phase D's deterministic verifier uses no second model; it validates case/run identity, cited evidence, concrete values, direct contradictions, and unsafe actions. It conservatively marks claims that cannot be directly grounded as partially verified and always requires human review. Phase E adds a service boundary that records sanitized provider/verifier outcomes without modifying reconciliation data, plus immutable append-only audit tuples scoped to one run. Phase F adds a stable-source-row investigation selection, explicit local-provider opt-in, plain-text findings/evidence rendering, human-review acknowledgement, and run-reset cleanup. Phase G adds a separate current-run-only investigation audit CSV, without changing reconciliation export contracts. Phase H's final complete suite reports 124 passing tests. The live `gemma2:2b` investigation at `http://127.0.0.1:11434` succeeded on the existing missing-invoice case in 60.58 seconds: the structured response and evidence references passed Phase B validation, the deterministic verifier returned `INSUFFICIENT_EVIDENCE`, and reconciliation/matching snapshots remained unchanged. Ollama logs showed the earlier timeouts were CPU-bound prefill/generation: the original request evaluated 3,308 prompt tokens and generated at about 3.9 tokens/second; reducing the missing-data payload to three relevant evidence items and bounding concise output allowed completion. The app uses an explicit 180-second local timeout and the provider caps generation at 512 tokens; AI remains opt-in and local-only.

## Reliability Update
- CSV ingestion now detects comma, semicolon, tab or pipe delimiters and retries compatible text encodings.
- Excel serial date values are converted to ISO invoice dates.
- Filing-period review now rejects invalid month values instead of showing an unknown-date result.
- Reconciliation now verifies both PR and GSTR-2B taxable totals during its tie-out.
- Test exports use temporary files rather than overwriting repository fixtures.
- Python bytecode caches are excluded from source control.

## CA Product Workflow
- The Overview offers a one-click synthetic sample reconciliation; uploading user files remains available as a separate workflow.
- Demo inputs are documented in `test_data/DEMO_DATASET.md` and retain source-file and row lineage through evidence review and exports.
- Workspace navigation uses human-readable labels for Vendor Follow-up and Audit Proof & Exports.
- Primary upload workflow uses one obvious RECONCILE action and real processing stages.
- The reconciliation overview shows records received, matched, needs attention, tax differences, missing PR and missing GSTR-2B counts.
- Exception groups use accountant-facing categories.
- Reconciliation drill-down includes source file, source row and matched GSTR-2B evidence where applicable.
- Vendor review groups exceptions by GSTIN and separates missing, timing and duplicate counts.
- Export choices include tax differences, missing invoices, duplicate invoices and vendor follow-up reports.
- Special Cases and technical evidence remain secondary navigation/workspaces.

## Final Verification
- Complete regression suite: 148 tests, including one-click demo, deterministic sample results, source evidence, vendor follow-up, exports, and upload UI regression coverage.
- CA product helper tests cover accountant-facing exception labels, vendor grouping and source evidence.
- Browser verification covers clean and data-quality runs, exceptions, vendors, timing, follow-up and exports.
