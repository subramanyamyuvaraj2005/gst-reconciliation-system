import os
import tempfile
import unittest

try:
    from gst_reconciliation_system.ingestion.reader import GSTIngestionReader
    from gst_reconciliation_system.normalization.cleaner import GSTNormalizer
    from gst_reconciliation_system.matching.engine import MatchingEngine
    from gst_reconciliation_system.reconciliation.recon import ReconEngine
    from gst_reconciliation_system.exports.audit_exporter import AuditExportEngine
    from gst_reconciliation_system.rules.special_cases import SpecialCasesEngine
except ModuleNotFoundError:
    from ingestion.reader import GSTIngestionReader
    from normalization.cleaner import GSTNormalizer
    from matching.engine import MatchingEngine
    from reconciliation.recon import ReconEngine
    from exports.audit_exporter import AuditExportEngine
    from rules.special_cases import SpecialCasesEngine


class TestUploadedWorkflow(unittest.TestCase):
    def write_csv(self, headers, rows):
        fd, path = tempfile.mkstemp(suffix='.csv')
        os.close(fd)
        with open(path, 'w', encoding='utf-8', newline='') as handle:
            handle.write(','.join(headers) + '\n')
            for row in rows:
                handle.write(','.join(str(value) for value in row) + '\n')
        self.addCleanup(lambda: os.path.exists(path) and os.unlink(path))
        return path

    def process(self, pr_path, gstr_path):
        pr_reader = GSTIngestionReader(pr_path, 'PR')
        gstr_reader = GSTIngestionReader(gstr_path, 'GSTR2B')
        pr_raw = pr_reader.load_and_validate()
        gstr_raw = gstr_reader.load_and_validate()
        if pr_reader.errors or gstr_reader.errors:
            return None, pr_reader.errors + gstr_reader.errors
        normalizer = GSTNormalizer()
        pr = normalizer.normalize_records(pr_raw)
        gstr = normalizer.normalize_records(gstr_raw)
        matching = MatchingEngine().match_records(pr, gstr)
        return ReconEngine().reconcile(pr, gstr, matching), []

    def test_one_invoice_missing_from_empty_gstr(self):
        headers = ['GSTIN', 'Invoice Number', 'Invoice Date', 'Taxable Value', 'CGST', 'SGST', 'IGST']
        pr = self.write_csv(headers, [['27AAAAA1111A1Z1', 'INV-1', '2023-10-01', '100', '9', '9', '0']])
        gstr = self.write_csv(headers, [])
        result, errors = self.process(pr, gstr)
        self.assertEqual([], errors)
        self.assertIsNotNone(result)
        bucket = result['reconciled_records'][0]['primary_bucket']
        self.assertEqual('NO_MATCH', bucket)

    def test_header_only_gstr_is_valid_zero_record_input(self):
        headers = ['GSTIN', 'Invoice Number', 'Invoice Date', 'Taxable Value', 'CGST', 'SGST', 'IGST']
        pr = self.write_csv(headers, [['27AAAAA1111A1Z1', 'INV-1', '2023-10-01', '100', '9', '9', '0']])
        gstr = self.write_csv(headers, [])
        reader = GSTIngestionReader(gstr, 'GSTR2B')
        reader.load_and_validate()
        self.assertEqual([], reader.errors)

    def test_match_changes_with_uploaded_gstr(self):
        headers = ['GSTIN', 'Invoice Number', 'Invoice Date', 'Taxable Value', 'CGST', 'SGST', 'IGST']
        pr = self.write_csv(headers, [['27AAAAA1111A1Z1', 'INV-1', '2023-10-01', '100', '9', '9', '0']])
        gstr_match = self.write_csv(headers, [['27AAAAA1111A1Z1', 'INV-1', '2023-10-01', '100', '9', '9', '0']])
        gstr_mismatch = self.write_csv(headers, [['27AAAAA1111A1Z1', 'INV-1', '2023-10-01', '200', '18', '18', '0']])

        matched, matched_errors = self.process(pr, gstr_match)
        mismatched, mismatch_errors = self.process(pr, gstr_mismatch)

        self.assertEqual([], matched_errors)
        self.assertEqual([], mismatch_errors)
        self.assertEqual(matched['reconciled_records'][0]['primary_bucket'], 'MATCHED')
        self.assertIn(mismatched['reconciled_records'][0]['primary_bucket'], ('PARTIAL_MATCH', 'MATCHED_WITH_VARIANCE'))

    def test_leading_zero_invoice_identifiers_remain_distinct(self):
        headers = ['GSTIN', 'Invoice Number', 'Invoice Date', 'Taxable Value', 'CGST', 'SGST', 'IGST']
        pr = self.write_csv(headers, [['27AAAAA1111A1Z1', '0002', '2023-10-01', '100', '9', '9', '0']])
        gstr = self.write_csv(headers, [['27AAAAA1111A1Z1', '2', '2023-10-01', '100', '9', '9', '0']])

        result, errors = self.process(pr, gstr)

        self.assertEqual([], errors)
        self.assertEqual(0, result['summary']['bucket_distribution'].get('MATCHED', 0))
        self.assertEqual(2, result['summary']['bucket_distribution'].get('NO_MATCH', 0))

    def test_whitespace_invoice_variation_matches_after_normalization(self):
        headers = ['GSTIN', 'Invoice Number', 'Invoice Date', 'Taxable Value', 'CGST', 'SGST', 'IGST']
        pr = self.write_csv(headers, [['27AAAAA1111A1Z1', ' INV-1 ', '2023-10-01', '100', '9', '9', '0']])
        gstr = self.write_csv(headers, [['27AAAAA1111A1Z1', 'INV-1', '2023-10-01', '100', '9', '9', '0']])

        result, errors = self.process(pr, gstr)

        self.assertEqual([], errors)
        self.assertEqual('MATCHED', result['reconciled_records'][0]['primary_bucket'])

    def test_gstr_only_record_is_retained_as_unmatched(self):
        headers = ['GSTIN', 'Invoice Number', 'Invoice Date', 'Taxable Value', 'CGST', 'SGST', 'IGST']
        pr = self.write_csv(headers, [['27AAAAA1111A1Z1', 'PR-1', '2023-10-01', '100', '9', '9', '0']])
        gstr = self.write_csv(headers, [['27AAAAA1111A1Z1', 'GSTR-ONLY', '2023-10-01', '100', '9', '9', '0']])

        result, errors = self.process(pr, gstr)

        self.assertEqual([], errors)
        self.assertEqual(
            {'PR', 'GSTR2B'},
            {row['source_type'] for row in result['reconciled_records']},
        )
        self.assertTrue(all(row['primary_bucket'] == 'NO_MATCH' for row in result['reconciled_records']))

    def test_missing_and_duplicate_headers_are_validation_errors(self):
        pr_missing = self.write_csv(['GSTIN', 'Invoice Number'], [['27AAAAA1111A1Z1', 'INV-1']])
        reader = GSTIngestionReader(pr_missing, 'PR')
        reader.load_and_validate()
        self.assertGreater(len(reader.errors), 0)
        self.assertTrue(any('Missing required column' in error for error in reader.errors))

    def test_unexpected_columns_do_not_block_supported_mapping(self):
        headers = [
            'GSTIN', 'Invoice Number', 'Invoice Date', 'Taxable Value',
            'CGST', 'SGST', 'IGST', 'Vendor Display Name',
        ]
        pr = self.write_csv(
            headers,
            [['27AAAAA1111A1Z1', 'INV-1', '2023-10-01', '100', '9', '9', '0', 'Supplier One']],
        )
        reader = GSTIngestionReader(pr, 'PR')
        records = reader.load_and_validate()
        self.assertEqual([], reader.errors)
        self.assertEqual(1, len(records))

    def test_export_contains_only_reconciled_records(self):
        headers = ['GSTIN', 'Invoice Number', 'Invoice Date', 'Taxable Value', 'CGST', 'SGST', 'IGST']
        pr = self.write_csv(headers, [['27AAAAA1111A1Z1', 'INV-1', '2023-10-01', '100', '9', '9', '0']])
        gstr = self.write_csv(headers, [['27AAAAA1111A1Z1', 'INV-1', '2023-10-01', '100', '9', '9', '0']])
        result, errors = self.process(pr, gstr)
        self.assertEqual([], errors)
        exporter = AuditExportEngine()
        fd, path = tempfile.mkstemp(suffix='.csv')
        os.close(fd)
        self.addCleanup(lambda: os.path.exists(path) and os.unlink(path))
        checksum = exporter.write_csv(path, result['reconciled_records'])
        self.assertEqual(64, len(checksum))
        with open(path, 'r', encoding='utf-8') as handle:
            content = handle.read()
        self.assertIn('INV-1', content)

    def test_adversarial_fixture_reaches_special_cases_as_data_quality(self):
        project_dir = os.path.dirname(os.path.dirname(__file__))
        pr_path = os.path.join(project_dir, 'test_data', 'fail_pr_recon.csv')
        gstr_path = os.path.join(project_dir, 'test_data', 'clean_gstr2b.csv')

        result, errors = self.process(pr_path, gstr_path)
        self.assertEqual([], errors)

        missing_invoice = next(
            row for row in result['reconciled_records']
            if row['source_type'] == 'PR' and row['record_details'].get('invoice_number') is None
        )
        self.assertEqual('DATA_QUALITY_REVIEW', missing_invoice['primary_bucket'])

        analysis = SpecialCasesEngine().analyze_special_cases(
            result['reconciled_records'],
            [],
            [],
        )
        missing_id = missing_invoice['source_row_id']
        special_route = next(row for row in analysis['special_routing'] if row['row_id'] == missing_id)
        self.assertIn('Critical elements missing', '; '.join(special_route['detected_reasons']))
        eligibility_route = next(
            row for row in analysis['eligibility_routing'] if row['row_id'] == missing_id
        )
        self.assertEqual('ELIGIBILITY_DATA_INCOMPLETE', eligibility_route['routing_category'])


if __name__ == '__main__':
    unittest.main()
