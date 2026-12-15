import os
import tempfile
import unittest

try:
    from gst_reconciliation_system.ingestion.reader import GSTIngestionReader
    from gst_reconciliation_system.normalization.cleaner import GSTNormalizer
    from gst_reconciliation_system.matching.engine import MatchingEngine
    from gst_reconciliation_system.reconciliation.recon import ReconEngine
    from gst_reconciliation_system.reconciliation.period_tracker import PeriodTracker
except ModuleNotFoundError:
    from ingestion.reader import GSTIngestionReader
    from normalization.cleaner import GSTNormalizer
    from matching.engine import MatchingEngine
    from reconciliation.recon import ReconEngine
    from reconciliation.period_tracker import PeriodTracker


class TestAdversarialReliability(unittest.TestCase):
    def write_text(self, content, suffix=".csv"):
        fd, path = tempfile.mkstemp(suffix=suffix)
        os.close(fd)
        with open(path, "w", encoding="utf-8", newline="") as handle:
            handle.write(content)
        self.addCleanup(lambda: os.path.exists(path) and os.unlink(path))
        return path

    def test_semicolon_csv_with_quoted_separator_is_supported(self):
        path = self.write_text(
            'GSTIN;Invoice Number;Invoice Date;Taxable Value;CGST;SGST;IGST\n'
            '27AAAAA1111A1Z1;"0002;A";2023-10-01;"1,234.50";10;10;0\n'
        )
        reader = GSTIngestionReader(path, "PR")
        records = reader.load_and_validate()
        self.assertEqual([], reader.errors)
        self.assertEqual("0002;A", records[0]["invoice_number"])
        self.assertIn("1234.50", str(records[0]["taxable_value"]))

    def test_excel_serial_date_is_normalized(self):
        normalized, errors = GSTNormalizer.parse_date("45200")
        self.assertEqual("2023-10-01", normalized)
        self.assertEqual([], errors)

    def test_period_parser_rejects_month_13(self):
        tracker = PeriodTracker("2023-10")
        result = tracker.determine_timing_status("2023-10-01", "2023-13")
        self.assertEqual("UNKNOWN_DATES", result["compliance_risk"])
        self.assertFalse(result["is_timing_mismatch"])

    def test_gstr_taxable_total_is_tied_out(self):
        normalizer = GSTNormalizer()
        def meta(source_id):
            return {"source_file": "file.csv", "source_row_num": 2, "internal_id": source_id, "raw_values": {}}

        pr = normalizer.normalize_records([{
            "gstin": "27AAAAA1111A1Z1",
            "invoice_number": "INV-1",
            "invoice_date": "2023-10-01",
            "taxable_value": "100",
            "cgst": "9",
            "sgst": "9",
            "igst": "0",
            "_metadata": meta("PR_1"),
        }])
        gstr = normalizer.normalize_records([{
            "gstin": "27AAAAA1111A1Z1",
            "invoice_number": "INV-1",
            "invoice_date": "2023-10-01",
            "taxable_value": "100",
            "cgst": "9",
            "sgst": "9",
            "igst": "0",
            "_metadata": meta("GSTR_1"),
        }])
        matching = MatchingEngine().match_records(pr, gstr)
        result = ReconEngine().reconcile(pr, gstr, matching)
        self.assertEqual("MATCHED", result["reconciled_records"][0]["primary_bucket"])


if __name__ == "__main__":
    unittest.main()
