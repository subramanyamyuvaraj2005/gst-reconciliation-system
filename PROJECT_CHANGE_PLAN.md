# GST Reconciliation System — Project Change Plan

**Status:** Planning only. This inspection added this document; no existing source code was changed.

## 1. Project inventory

The application is a single-entry-point Streamlit system with separate Python packages for its processing stages:

| Area | Current responsibility |
|---|---|
| `app.py` | Streamlit pages, session state, upload and run orchestration, CA-facing presentation, and UI-generated exports |
| `ingestion/reader.py` | CSV/Excel loading, required-column aliases, and source validation |
| `normalization/cleaner.py` | GSTIN, invoice, date, and amount normalization, with validation metadata |
| `matching/engine.py` | Exact and normalized matching, tolerance/date routing, ambiguity, and unmatched records |
| `reconciliation/recon.py` | Reconciliation entries, bucket classification, record accounting, and tie-outs |
| `reconciliation/period_tracker.py` | Period/timing and IMS workflow indicators |
| `explanations/explainer.py` | Explanations for reconciliation outcomes |
| `rules/special_cases.py` | Duplicate, amendment, split-bill, special-routing, and eligibility-review signals |
| `exports/followup.py` | Supplier follow-up eligibility, grouping, and draft messages |
| `exports/audit_exporter.py` | Formula-safe CSV rows, checksums, and audit manifest |
| `tests/` | Six test modules covering ingestion/matching, reconciliation, special cases, period/explanations, follow-up/exports, and uploaded workflows |
| `test_data/`, `reports/` | CSV/XLSX fixtures and an existing reconciled-export CSV |

`app.py` currently contains the Streamlit UI and workflow orchestration together. The processing packages are separate and should remain the authority for business rules. `configs/config.yaml` is a placeholder; `core/` and `checks/` contain no implementation; `docs/` is empty. The project has `PROJECT_STATE.md`, but no README or documented deployment/run guide. Dependencies are declared in `requirements.txt`.

## 2. Current workflow and constraints

1. The user provides a Purchase Register and GSTR-2B file.
2. The reader validates file shape and maps supported column aliases; the normalizer retains source lineage and quality flags.
3. Matching and reconciliation produce results and perform accounting/tie-out checks.
4. Special-case and follow-up analysis is calculated for the active run.
5. Session-backed pages present the overview, reconciliation entries, exceptions, special cases, timing review, follow-up drafts, and exports.

The current UI already has an empty state, step-labelled upload flow, CA-facing status labels, a prioritized overview, row details, technical-detail expanders, and human-readable export presentation. This plan therefore focuses on verification and remaining gaps rather than proposing a rebuild.

Non-negotiable rules for any future implementation:

- Do not change matching, normalization, tolerance, timing, duplicate, special-case, or accounting behavior as part of presentation work.
- Preserve invoice leading zeros: `0002` and `2` remain distinct.
- Do not load or introduce demo/sample GST data into the application.
- Keep uploaded records session-scoped unless a separate persistence/security design is approved.
- Keep internal status values and engine/export contracts stable unless a change is explicitly approved and compatibility-tested.

## 3. Findings to account for

- UI formatting and workflow orchestration are concentrated in a large `app.py`; avoid a broad component rewrite. Extract only where it reduces duplication or enables focused tests.
- Existing automated tests focus mainly on backend behavior. There is no dedicated test module for Streamlit page state, visible labels, upload errors, or the presentation helpers.
- `render_period_timing` accepts a user-entered period without the same strict format check used on the upload screen; invalid input can produce an “unknown dates” signal instead of a clear period-input error.
- The UI export path maps engine fields for presentation, while `AuditExportEngine` also exposes its own machine-oriented row/manifest shape. Preserve that engine contract and test the user-facing download shape separately.
- `tests/test_followup_exports.py` writes `test_audit_export.csv` into `test_data/`; future test maintenance should use a temporary output path so a test run does not mutate a fixture.
- Existing CSV fixtures are small (generally two data rows); `fail_pr_recon.csv` includes a missing-invoice/invalid-data case. No 15-record adversarial fixture was found. Do not fabricate one; request the intended fixture if validating that scenario is required.
- There is no current database, server-side run persistence, user/tenant access control, or multi-user audit history. These are product/security decisions, not assumed enhancements.

## 4. Proposed implementation sequence

### Phase 1 — Confirm scope and preserve a baseline

- Confirm the specific next product change before touching code.
- Record the current test results and inspect the supplied fixture inventory.
- Treat all backend invariants above as regression gates.
- Identify whether the requested work is limited to the existing CA-facing UI or includes new workflow/product behavior.

**Exit criteria:** Scope, non-goals, and acceptance criteria are explicit; no new sample records are needed or introduced.

### Phase 2 — Add focused presentation/workflow tests

- Add tests around the existing presentation helpers in `app.py` or use the repository-supported Streamlit test mechanism if available.
- Cover the no-run state, status/column labels, human-readable validation errors, missing-invoice presentation, and audit/export field labels.
- Add an upload-to-dashboard UI test only if it can use the existing fixtures without changing the engine.
- Move the test export output to a temporary directory in the same test-only change.

**Exit criteria:** New tests fail against the relevant regression and pass without altering backend expectations or repository fixtures.

### Phase 3 — Close validated input and error-state gaps

- Validate the period input on the Timing & Period page and explain invalid input directly.
- Keep file/record context in normal error messages where available; reserve stack traces and internal identifiers for technical details.
- Verify loading, validation, processing, completion, and retry states with empty, valid, malformed, and header-only inputs.

**Exit criteria:** Each state is understandable to a CA; no traceback appears in the normal UI; existing upload and reconciliation behavior remains unchanged.

### Phase 4 — Verify review, detail, and export presentation

- Verify primary reconciliation columns, filters, selected-record detail, and technical-detail separation at a normal laptop viewport.
- Check human-readable names and values across exceptions, special cases, timing, follow-up, and all report choices.
- Test actual CSV/JSON generation and downloaded headers/content, including formula-safe fields and the audit checksum.
- Confirm generated reports refer only to the active session’s uploaded records.

**Exit criteria:** Every page and report renders for clean, exceptional, and empty-result runs; exports are readable and consistent with their on-screen labels.

### Phase 5 — Full regression and handoff

- Run `python -m unittest discover -s tests -v`.
- Run targeted UI tests and a browser upload → reconcile → dashboard walkthrough.
- Recheck invoice leading-zero behavior and the supplied data-quality fixture.
- Update `PROJECT_STATE.md` and the user-facing run/deployment documentation for approved changes only.

**Exit criteria:** Backend tests pass, UI acceptance checks pass, no fake/demo data is present, and any unavailable fixture or environment limitation is reported.

## 5. Likely files by change type

| Change type | Likely files | Guardrail |
|---|---|---|
| Streamlit presentation or workflow validation | `app.py` | Keep changes in the existing architecture; do not alter engine calculations |
| UI behavior regression tests | New/updated `tests/` module | Use existing fixtures or temporary generated test files; never add demo records to startup |
| Test output isolation | `tests/test_followup_exports.py` | Do not overwrite checked-in test artifacts |
| Engine behavior | `matching/`, `normalization/`, `reconciliation/`, `rules/`, `exports/` and corresponding tests | Out of scope for UI-only work; requires explicit approval and backend regression coverage |
| Product/deployment documentation | `PROJECT_STATE.md`, a future README or `docs/` guide | Document only implemented and verified behavior |

## 6. Validation command and unresolved inputs

Primary regression command:

```powershell
python -m unittest discover -s tests -v
```

Before any later implementation, obtain the intended 15-record adversarial fixture if that exact record set must be verified. Also confirm any request that would introduce persistence, external integrations, new upload formats, additional GST return types, or changes to export compatibility.
