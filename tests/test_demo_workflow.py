import unittest
from pathlib import Path

from streamlit.testing.v1 import AppTest

try:
    import app as gst_app
    from exports.followup import VendorFollowUpEngine
except ModuleNotFoundError:
    from gst_reconciliation_system import app as gst_app
    from gst_reconciliation_system.exports.followup import VendorFollowUpEngine


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class TestDemoWorkflow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inputs, cls.input_files = gst_app.load_demo_inputs()
        cls.state = gst_app.build_reconciliation_state(
            cls.inputs["PR"],
            cls.inputs["GSTR2B"],
        )

    def record(self, source_type, invoice_number):
        return next(
            record
            for record in self.state["result"]["reconciled_records"]
            if record["source_type"] == source_type
            and record["record_details"].get("invoice_number") == invoice_number
        )

    def test_demo_inputs_run_through_existing_pipeline_with_representative_scenarios(self):
        self.assertEqual(7, len(self.inputs["PR"]))
        self.assertEqual(6, len(self.inputs["GSTR2B"]))
        self.assertEqual("MATCHED", self.record("PR", "D-1001")["primary_bucket"])
        self.assertEqual("PARTIAL_MATCH", self.record("PR", "D-1002")["primary_bucket"])
        self.assertEqual("10.00", self.record("PR", "D-1002")["variances"]["taxable_value"])
        self.assertEqual("PARTIAL_MATCH", self.record("PR", "D-2001")["primary_bucket"])
        self.assertEqual("20.00", self.record("PR", "D-2001")["variances"]["cgst"])
        self.assertEqual("NO_MATCH", self.record("PR", "D-2002")["primary_bucket"])
        self.assertEqual("NO_MATCH", self.record("GSTR2B", "G-3001")["primary_bucket"])

        timing = self.record("PR", "D-3002")
        self.assertEqual("TIMING_DIFFERENCE", timing["primary_bucket"])
        self.assertEqual(2, abs(timing["timing_info"]["days_difference"]))
        self.assertTrue(any(
            duplicate["original_invoice_number"] == "D-1003"
            for duplicate in self.state["analysis"]["duplicates"]
        ))

    def test_demo_results_are_repeatable_and_retain_source_and_vendor_evidence(self):
        rerun = gst_app.build_reconciliation_state(
            self.inputs["PR"],
            self.inputs["GSTR2B"],
        )
        stable_fields = ("source_row_id", "matched_row_id", "source_type", "primary_bucket", "reason", "variances")
        first_records = [
            {key: record[key] for key in stable_fields}
            for record in self.state["result"]["reconciled_records"]
        ]
        rerun_records = [
            {key: record[key] for key in stable_fields}
            for record in rerun["result"]["reconciled_records"]
        ]
        self.assertEqual(first_records, rerun_records)
        self.assertEqual(
            self.state["analysis"]["duplicates"],
            rerun["analysis"]["duplicates"],
        )

        difference = self.record("PR", "D-1002")
        evidence = gst_app.build_source_evidence(difference, self.state["matching"])
        self.assertEqual("Northstar Fasteners", evidence["Vendor"])
        self.assertEqual("demo_purchase_register.csv", evidence["Source File"])
        self.assertEqual(3, evidence["Source Row"])
        self.assertEqual("demo_gstr2b.csv", evidence["GSTR-2B Source File"])
        self.assertEqual(3, evidence["GSTR-2B Source Row"])

    def test_demo_populates_vendor_followup_and_audit_export_inputs(self):
        grouped = VendorFollowUpEngine().group_records_for_followup(
            self.state["result"]["reconciled_records"]
        )
        self.assertIn("29FGHIJ5678K1Z2", grouped)
        self.assertEqual(
            ["D-2002"],
            [
                row["record_details"]["invoice_number"]
                for row in grouped["29FGHIJ5678K1Z2"]
            ],
        )
        self.assertEqual("demo_purchase_register.csv", self.input_files["PR"]["filename"])
        self.assertEqual(7, self.input_files["PR"]["row_count"])
        self.assertEqual(64, len(self.input_files["PR"]["sha256"]))
        self.assertEqual(
            self.state["accounting"]["input_records"],
            self.state["accounting"]["accounted_records"],
        )

    def test_one_click_demo_opens_real_workspaces_and_exports(self):
        app = AppTest.from_file(str(PROJECT_ROOT / "app.py"), default_timeout=30).run()
        self.assertFalse(app.exception)
        self.assertTrue(any(
            button.label == "TRY SAMPLE RECONCILIATION"
            for button in app.button
        ))
        self.assertTrue(any(
            "Demo uses synthetic/sample data only." in item.value
            for item in app.caption
        ))
        app.button(key="open_upload_files").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(2, len(app.file_uploader))
        app.radio(key="nav_page").set_value("Overview").run()

        app.button(key="try_sample_reconciliation").click().run()
        self.assertFalse(app.exception)
        self.assertIsNotNone(app.session_state.reconciliation)
        self.assertTrue(app.session_state.run_context["demo_mode"])
        self.assertTrue(any(
            "DATA" in item.value and "AUDIT PROOF / EXPORT" in item.value
            for item in app.caption
        ))
        self.assertEqual(13, sum(
            upload["row_count"]
            for upload in app.session_state.run_context["input_files"].values()
        ))
        displayed_metrics = {metric.label: metric.value for metric in app.metric}
        result = app.session_state.reconciliation
        self.assertEqual(
            str(result["result"]["summary"]["input_metrics"]["total_pr_rows"]
                + result["result"]["summary"]["input_metrics"]["total_gstr_rows"]),
            displayed_metrics["Total records"],
        )
        self.assertEqual(
            str(result["matching"]["summary"]["matched_count"]),
            displayed_metrics["Matched"],
        )
        records = result["result"]["reconciled_records"]
        self.assertEqual(
            str(sum(record["primary_bucket"] != "MATCHED" for record in records)),
            displayed_metrics["Needs attention"],
        )
        self.assertEqual(
            str(sum(
                record["primary_bucket"] == "NO_MATCH" and record["source_type"] == "PR"
                for record in records
            )),
            displayed_metrics["Missing in GSTR-2B"],
        )
        self.assertEqual(
            str(sum(
                record["primary_bucket"] == "NO_MATCH" and record["source_type"] == "GSTR2B"
                for record in records
            )),
            displayed_metrics["Missing in Purchase Register"],
        )
        self.assertEqual(
            gst_app.format_currency(gst_app.deterministic_tax_difference_amount(records)),
            displayed_metrics["Amount differences"],
        )
        timing_count = sum(record["primary_bucket"] == "TIMING_DIFFERENCE" for record in records)
        self.assertEqual(
            f"{timing_count} / {len(result['analysis']['special_routing'])}",
            displayed_metrics["Timing / special cases"],
        )
        self.assertEqual(
            str(len(result["analysis"]["duplicates"])),
            displayed_metrics["Duplicate flags"],
        )

        for page in ("Exceptions", "Timing & Period", "Vendors", "Vendor Follow-up", "Audit Proof & Exports"):
            app.radio(key="nav_page").set_value(page).run()
            self.assertFalse(app.exception, f"{page} workspace raised an exception")

        app.radio(key="nav_page").set_value("Exceptions").run()
        source_evidence = next(
            expander for expander in app.expander
            if expander.label == "Source records and matching evidence"
        )
        self.assertIsNotNone(source_evidence)
        self.assertFalse(app.exception)
        self.assertTrue(any(
            "Why this was classified this way" in item.value
            for item in app.markdown
        ))

        app.radio(key="nav_page").set_value("Audit Proof & Exports").run()
        app.selectbox[0].set_value("Audit Working Paper").run()
        self.assertFalse(app.exception)
        self.assertTrue(any(
            item.label == "Download Audit Working Paper (JSON)"
            for item in app.get("download_button")
        ))
        app.button(key="header_new_reconciliation").click().run()
        self.assertIsNone(app.session_state.reconciliation)


if __name__ == "__main__":
    unittest.main()
