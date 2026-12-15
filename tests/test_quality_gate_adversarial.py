import os
import tempfile
import unittest
from decimal import Decimal

from openpyxl import Workbook

try:
    from gst_reconciliation_system.ingestion.reader import GSTIngestionReader
    from gst_reconciliation_system.normalization.cleaner import GSTNormalizer
    from gst_reconciliation_system.matching.engine import MatchingEngine
    from gst_reconciliation_system.reconciliation.recon import ReconEngine
    from gst_reconciliation_system.exports.audit_exporter import AuditExportEngine
except ModuleNotFoundError:
    from ingestion.reader import GSTIngestionReader
    from normalization.cleaner import GSTNormalizer
    from matching.engine import MatchingEngine
    from reconciliation.recon import ReconEngine
    from exports.audit_exporter import AuditExportEngine


HEADERS = [
    "GSTIN", "Invoice Number", "Invoice Date", "Taxable Value",
    "CGST", "SGST", "IGST",
]


class TestQualityGateAdversarial(unittest.TestCase):
    def write_csv(self, content, encoding="utf-8"):
        fd, path = tempfile.mkstemp(suffix=".csv")
        os.close(fd)
        with open(path, "w", encoding=encoding, newline="") as handle:
            handle.write(content)
        self.addCleanup(lambda: os.path.exists(path) and os.unlink(path))
        return path

    def write_xlsx(self, rows, sheet_name="Purchase Register"):
        fd, path = tempfile.mkstemp(suffix=".xlsx")
        os.close(fd)
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = sheet_name
        for row in rows:
            sheet.append(row)
        workbook.save(path)
        self.addCleanup(lambda: os.path.exists(path) and os.unlink(path))
        return path

    def process(self, pr_path, gstr_path):
        pr_reader = GSTIngestionReader(pr_path, "PR")
        gstr_reader = GSTIngestionReader(gstr_path, "GSTR2B")
        pr_raw = pr_reader.load_and_validate()
        gstr_raw = gstr_reader.load_and_validate()
        if pr_reader.errors or gstr_reader.errors:
            return None, pr_reader.errors + gstr_reader.errors
        normalizer = GSTNormalizer()
        pr = normalizer.normalize_records(pr_raw)
        gstr = normalizer.normalize_records(gstr_raw)
        matching = MatchingEngine().match_records(pr, gstr)
        reconciliation = ReconEngine().reconcile(pr, gstr, matching)
        return reconciliation, pr_reader.errors + gstr_reader.errors

    def test_leading_zero_gstin_whitespace_blank_tax_and_duplicate_combination(self):
        pr = self.write_csv(
            ",".join(HEADERS) + "\n"
            " 27AAAAA1111A1Z1 ,0002,2023-10-01,100,9,9,0\n"
            "27AAAAA1111A1Z1,0002,2023-10-01,,9,9,0\n"
        )
        gstr = self.write_csv(
            ",".join(HEADERS) + "\n"
            "27AAAAA1111A1Z1,2,2023-10-01,100,9,9,0\n"
        )

        result, errors = self.process(pr, gstr)

        self.assertEqual([], errors)
        pr_rows = [row for row in result["reconciled_records"] if row["source_type"] == "PR"]
        gstr_rows = [row for row in result["reconciled_records"] if row["source_type"] == "GSTR2B"]
        self.assertEqual(2, len(pr_rows))
        self.assertEqual(1, len(gstr_rows))
        self.assertEqual(1, sum(row["primary_bucket"] == "DATA_QUALITY_REVIEW" for row in pr_rows))
        self.assertEqual(1, sum(row["primary_bucket"] == "NO_MATCH" for row in pr_rows))
        self.assertEqual("NO_MATCH", gstr_rows[0]["primary_bucket"])

    def test_exact_duplicate_then_missing_side_is_independently_accounted(self):
        pr = self.write_csv(
            ",".join(HEADERS) + "\n"
            "27AAAAA1111A1Z1,DUP-1,2023-10-01,100,9,9,0\n"
            "27AAAAA1111A1Z1,DUP-1,2023-10-01,100,9,9,0\n"
        )
        gstr = self.write_csv(",".join(HEADERS) + "\n")

        result, errors = self.process(pr, gstr)

        self.assertEqual([], errors)
        self.assertEqual(2, len(result["reconciled_records"]))
        self.assertTrue(all(row["primary_bucket"] == "NO_MATCH" for row in result["reconciled_records"]))

    def test_date_format_variation_with_rounding_and_tax_heads(self):
        pr = self.write_csv(
            ",".join(HEADERS) + "\n"
            "27AAAAA1111A1Z1,ROUND-1,01-10-2023,100.004,9.004,9.004,0\n"
        )
        gstr = self.write_csv(
            ",".join(HEADERS) + "\n"
            "27AAAAA1111A1Z1,ROUND-1,2023-10-15,100.004,9.004,9.004,0\n"
        )

        result, errors = self.process(pr, gstr)

        self.assertEqual([], errors)
        row = result["reconciled_records"][0]
        self.assertIn(row["primary_bucket"], ("TIMING_DIFFERENCE", "MATCHED_WITH_VARIANCE", "PARTIAL_MATCH"))
        self.assertIsNotNone(row["timing_info"])

    def test_credit_note_negative_values_remain_traceable(self):
        pr = self.write_csv(
            ",".join(HEADERS) + "\n"
            "27AAAAA1111A1Z1,CN-1,2023-10-01,-100,-9,-9,0\n"
        )
        gstr = self.write_csv(
            ",".join(HEADERS) + "\n"
            "27AAAAA1111A1Z1,CN-1,2023-10-01,-100,-9,-9,0\n"
        )

        result, errors = self.process(pr, gstr)

        self.assertEqual([], errors)
        row = result["reconciled_records"][0]
        self.assertEqual("MATCHED", row["primary_bucket"])
        self.assertEqual("-100", str(row["record_details"]["taxable_value"]))

    def test_cp1252_csv_is_rejected_or_supported_without_data_loss(self):
        path = self.write_csv(
            ",".join(HEADERS) + "\n"
            "27AAAAA1111A1Z1,INV-Café,2023-10-01,100,9,9,0\n",
            encoding="cp1252",
        )
        reader = GSTIngestionReader(path, "PR")
        records = reader.load_and_validate()
        self.assertEqual([], reader.errors)
        self.assertEqual(1, len(records))
        self.assertEqual("INV-Café", records[0]["invoice_number"])

    def test_pipe_delimited_csv_with_commas_in_field(self):
        path = self.write_csv(
            "|".join(HEADERS) + "\n"
            "27AAAAA1111A1Z1|INV-PIPE|2023-10-01|\"1,234.50\"|10|10|0\n"
        )
        reader = GSTIngestionReader(path, "PR")
        records = reader.load_and_validate()
        self.assertEqual([], reader.errors)
        self.assertEqual(1, len(records))
        self.assertEqual(Decimal("1234.50"), records[0]["taxable_value"])

    def test_xlsx_multisheet_uses_selected_first_sheet_only(self):
        workbook = Workbook()
        first = workbook.active
        first.title = "Data"
        for row in [
            HEADERS,
            ["27AAAAA1111A1Z1", "0002", "2023-10-01", 100, 9, 9, 0],
        ]:
            first.append(row)
        second = workbook.create_sheet("Notes")
        second.append(["not", "purchase", "register"])
        fd, path = tempfile.mkstemp(suffix=".xlsx")
        os.close(fd)
        workbook.save(path)
        self.addCleanup(lambda: os.path.exists(path) and os.unlink(path))

        reader = GSTIngestionReader(path, "PR")
        records = reader.load_and_validate()

        self.assertEqual([], reader.errors)
        self.assertEqual("0002", records[0]["invoice_number"])
        self.assertEqual("Data", records[0]["_metadata"]["sheet_name"])

    def test_excel_serial_date_float_is_normalized(self):
        normalized, errors = GSTNormalizer.parse_date("45200.0")
        self.assertEqual("2023-10-01", normalized)
        self.assertEqual([], errors)

    def test_formula_like_invoice_and_gstin_are_export_escaped(self):
        record = {
            "source_row_id": "PR_FORMULA",
            "source_type": "PR",
            "primary_bucket": "NO_MATCH",
            "review_required": True,
            "record_details": {
                "gstin": "=HYPERLINK(\"https://example.invalid\")",
                "invoice_number": "+INV-1",
                "_metadata": {
                    "source_file": "synthetic.csv",
                    "source_row_num": 2,
                    "raw_values": {
                        "gstin": "=HYPERLINK(\"https://example.invalid\")",
                        "invoice_number": "+INV-1",
                    },
                },
            },
        }
        rows = AuditExportEngine().generate_reconciled_rows([record])
        self.assertTrue(rows[0]["normalized_gstin"].startswith("'"))
        self.assertTrue(rows[0]["normalized_invoice_number"].startswith("'"))

    def test_missing_required_columns_are_clear_and_no_records_returned(self):
        path = self.write_csv("GSTIN,Invoice Number\n27AAAAA1111A1Z1,INV-1\n")
        reader = GSTIngestionReader(path, "PR")
        records = reader.load_and_validate()
        self.assertEqual([], records)
        self.assertTrue(any("Missing required column mapping" in error for error in reader.errors))

    def test_duplicate_gstr_candidate_is_ambiguous_not_silently_merged(self):
        pr = self.write_csv(
            ",".join(HEADERS) + "\n"
            "27AAAAA1111A1Z1,AMB-1,2023-10-01,100,9,9,0\n"
        )
        gstr = self.write_csv(
            ",".join(HEADERS) + "\n"
            "27AAAAA1111A1Z1,AMB-1,2023-10-01,100,9,9,0\n"
            "27AAAAA1111A1Z1,AMB-1,2023-10-01,100,9,9,0\n"
        )

        result, errors = self.process(pr, gstr)

        self.assertEqual([], errors)
        pr_rows = [row for row in result["reconciled_records"] if row["source_type"] == "PR"]
        self.assertEqual("AMBIGUOUS_MATCH", pr_rows[0]["primary_bucket"])
        self.assertEqual(3, len(result["reconciled_records"]))

    def test_repeat_run_is_identical_and_leading_zero_is_preserved(self):
        pr = self.write_csv(
            ",".join(HEADERS) + "\n"
            "27AAAAA1111A1Z1,0002,2023-10-01,100,9,9,0\n"
        )
        gstr = self.write_csv(
            ",".join(HEADERS) + "\n"
            "27AAAAA1111A1Z1,2,2023-10-01,100,9,9,0\n"
        )

        first, first_errors = self.process(pr, gstr)
        second, second_errors = self.process(pr, gstr)

        self.assertEqual([], first_errors)
        self.assertEqual([], second_errors)
        first_items = [
            (
                row["source_type"],
                row["source_row_id"],
                row["primary_bucket"],
                row["record_details"].get("invoice_number"),
            )
            for row in first["reconciled_records"]
        ]
        second_items = [
            (
                row["source_type"],
                row["source_row_id"],
                row["primary_bucket"],
                row["record_details"].get("invoice_number"),
            )
            for row in second["reconciled_records"]
        ]
        self.assertEqual(first_items, second_items)
        self.assertIn("0002", [item[3] for item in first_items])


if __name__ == "__main__":
    unittest.main()
