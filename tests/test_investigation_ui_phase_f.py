import os
import unittest
from pathlib import Path

from streamlit.testing.v1 import AppTest

try:
    from gst_reconciliation_system.investigation import (
        DeterministicCaseBuilder,
        InvestigationEventType,
        InvestigationService,
        MockAIProvider,
    )
except ModuleNotFoundError:
    from investigation import (
        DeterministicCaseBuilder,
        InvestigationEventType,
        InvestigationService,
        MockAIProvider,
    )


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class TestInvestigationUIPhaseF(unittest.TestCase):
    def test_existing_run_has_opt_in_investigation_and_reset_clears_audit_state(self):
        app = AppTest.from_file(str(PROJECT_ROOT / "app.py"), default_timeout=30).run()
        try:
            app.radio(key="nav_page").set_value("Upload your own files").run()
            purchase_register = (PROJECT_ROOT / "test_data" / "fail_pr_recon.csv").read_bytes()
            gstr2b = (PROJECT_ROOT / "test_data" / "clean_gstr2b.csv").read_bytes()
            app.file_uploader[0].set_value(
                ("fail_pr_recon.csv", purchase_register, "text/csv")
            ).run()
            app.file_uploader[1].set_value(
                ("clean_gstr2b.csv", gstr2b, "text/csv")
            ).run()
            app.button[0].click().run()

            self.assertFalse(app.exception)
            self.assertIsNotNone(app.session_state.reconciliation)
            self.assertEqual((), app.session_state.investigation_events)
            self.assertEqual(
                app.session_state.reconciliation["result"]["run_metadata"]["run_id"],
                app.session_state.investigation_run_id,
            )

            app.radio(key="nav_page").set_value("Exceptions").run()
            self.assertFalse(app.exception)
            self.assertFalse(app.session_state.investigation_local_enabled)
            investigate = next(
                button for button in app.button
                if button.label == "Investigate Why"
            )
            self.assertTrue(investigate.disabled)
            self.assertEqual((), app.session_state.investigation_events)
            self.assertEqual({}, app.session_state.investigation_outcomes)

            app.checkbox(key="investigation_local_enabled").check().run()
            self.assertTrue(app.session_state.investigation_local_enabled)
            self.assertEqual((), app.session_state.investigation_events)
            investigate = next(
                button for button in app.button
                if button.label == "Investigate Why"
            )
            self.assertFalse(investigate.disabled)

            app.button(key="header_new_reconciliation").click().run()
            self.assertIsNone(app.session_state.reconciliation)
            self.assertEqual((), app.session_state.investigation_events)
            self.assertEqual({}, app.session_state.investigation_cases)
            self.assertEqual({}, app.session_state.investigation_outcomes)
            self.assertFalse(app.session_state.investigation_local_enabled)
        finally:
            for upload in app.session_state.get("uploads", {}).values():
                filepath = upload.get("filepath")
                if filepath and os.path.exists(filepath):
                    os.unlink(filepath)

    def test_mock_investigation_result_and_human_review_render_without_ai_network(self):
        app = AppTest.from_file(str(PROJECT_ROOT / "app.py"), default_timeout=30).run()
        try:
            app.radio(key="nav_page").set_value("Upload your own files").run()
            purchase_register = (PROJECT_ROOT / "test_data" / "fail_pr_recon.csv").read_bytes()
            gstr2b = (PROJECT_ROOT / "test_data" / "clean_gstr2b.csv").read_bytes()
            app.file_uploader[0].set_value(
                ("fail_pr_recon.csv", purchase_register, "text/csv")
            ).run()
            app.file_uploader[1].set_value(
                ("clean_gstr2b.csv", gstr2b, "text/csv")
            ).run()
            app.button[0].click().run()
            app.radio(key="nav_page").set_value("Exceptions").run()

            row_id = app.session_state.investigation_selected_row_id
            case = DeterministicCaseBuilder().build(
                app.session_state.reconciliation,
                row_id,
            )
            execution = InvestigationService().investigate(case, MockAIProvider())
            app.session_state.investigation_cases = {row_id: case}
            app.session_state.investigation_outcomes = {row_id: execution.outcome}
            app.session_state.investigation_events = execution.audit_events
            app.session_state.investigation_run_id = case.run_id
            app.run()

            self.assertFalse(app.exception)
            self.assertTrue(any(
                "Insufficient evidence to determine the cause." in item.value
                for item in app.info
            ))
            review_button = next(
                button for button in app.button
                if button.label == "Mark investigation reviewed"
            )
            review_button.click().run()

            self.assertEqual(
                InvestigationEventType.REVIEWED,
                app.session_state.investigation_events[-1].event_type,
            )
            self.assertFalse(app.exception)
            app.radio(key="nav_page").set_value("Audit Proof & Exports").run()
            self.assertFalse(app.exception)
            self.assertTrue(any(
                button.label == "Download Investigation Audit"
                for button in app.get("download_button")
            ))
            app.button(key="header_new_reconciliation").click().run()
        finally:
            for upload in app.session_state.get("uploads", {}).values():
                filepath = upload.get("filepath")
                if filepath and os.path.exists(filepath):
                    os.unlink(filepath)


if __name__ == "__main__":
    unittest.main()
