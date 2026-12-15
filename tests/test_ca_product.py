import unittest

try:
    import app as ca_app
except ModuleNotFoundError:
    from gst_reconciliation_system import app as ca_app


class TestCAProductHelpers(unittest.TestCase):
    def sample_record(self, source_row_id, bucket, source_type="PR", gstin="27AAAAA1111A1Z1"):
        return {
            "source_row_id": source_row_id,
            "matched_row_id": None,
            "source_type": source_type,
            "primary_bucket": bucket,
            "matching_classification": "NO_MATCH",
            "reason": "Independent synthetic expectation",
            "review_required": bucket != "MATCHED",
            "variances": {
                "taxable_value": "60",
                "cgst": "0",
                "sgst": "0",
                "igst": "0",
            },
            "record_details": {
                "gstin": gstin,
                "invoice_number": "INV-1",
                "invoice_date": "2023-10-01",
                "taxable_value": "100",
                "cgst": "9",
                "sgst": "9",
                "igst": "0",
                "_metadata": {
                    "source_file": "synthetic.csv",
                    "source_row_num": 2,
                    "internal_id": source_row_id,
                    "raw_values": {"invoice_number": "INV-1"},
                },
            },
        }

    def test_exception_category_is_accountant_facing_and_deterministic(self):
        pr_missing = self.sample_record("PR_1", "NO_MATCH", "PR")
        gstr_missing = self.sample_record("GSTR_1", "NO_MATCH", "GSTR2B")
        variance = self.sample_record("PR_2", "MATCHED_WITH_VARIANCE")
        timing = self.sample_record("PR_3", "TIMING_DIFFERENCE")
        quality = self.sample_record("PR_4", "DATA_QUALITY_REVIEW")

        self.assertEqual("Missing in GSTR-2B", ca_app.exception_category(pr_missing))
        self.assertEqual("Missing in Purchase Register", ca_app.exception_category(gstr_missing))
        self.assertEqual("Tax differences", ca_app.exception_category(variance))
        self.assertEqual("Timing / period difference", ca_app.exception_category(timing))
        self.assertEqual("Data quality issue", ca_app.exception_category(quality))

    def test_vendor_summary_groups_without_merging_invoices(self):
        records = [
            self.sample_record("PR_1", "NO_MATCH", "PR"),
            self.sample_record("PR_2", "MATCHED_WITH_VARIANCE", "PR"),
            self.sample_record("GSTR_1", "NO_MATCH", "GSTR2B"),
        ]
        rows = ca_app.build_vendor_summary(records, {"duplicates": []})
        by_gstin = {row["Vendor GSTIN"]: row for row in rows}

        self.assertEqual(3, by_gstin["27AAAAA1111A1Z1"]["Exceptions"])
        self.assertEqual(1, by_gstin["27AAAAA1111A1Z1"]["Missing invoice count"])
        self.assertEqual(3, len(by_gstin["27AAAAA1111A1Z1"]["Records affected"]))

    def test_source_evidence_includes_pr_and_gstr_locations(self):
        record = self.sample_record("PR_1", "NO_MATCH", "PR")
        evidence = ca_app.build_source_evidence(record, {"matches": []})

        self.assertEqual("INV-1", evidence["Invoice No."])
        self.assertEqual("synthetic.csv", evidence["Source File"])
        self.assertEqual(2, evidence["Source Row"])

    def test_exception_summary_is_partitioned_by_accountant_categories(self):
        records = [
            self.sample_record("PR_1", "NO_MATCH", "PR"),
            self.sample_record("GSTR_1", "NO_MATCH", "GSTR2B"),
            self.sample_record("PR_2", "MATCHED_WITH_VARIANCE", "PR"),
        ]
        summary = ca_app.build_exception_summary(records, {"duplicates": []})

        self.assertEqual(["PR_1"], [row["source_row_id"] for row in summary["Missing in GSTR-2B"]])
        self.assertEqual(["GSTR_1"], [row["source_row_id"] for row in summary["Missing in Purchase Register"]])
        self.assertEqual(["PR_2"], [row["source_row_id"] for row in summary["Tax differences"]])


if __name__ == "__main__":
    unittest.main()
