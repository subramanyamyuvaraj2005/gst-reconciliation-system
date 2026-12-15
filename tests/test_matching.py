import os
import unittest
from decimal import Decimal
from datetime import datetime
try:
    from gst_reconciliation_system.ingestion.reader import GSTIngestionReader
    from gst_reconciliation_system.normalization.cleaner import GSTNormalizer
    from gst_reconciliation_system.matching.engine import MatchingEngine
except ModuleNotFoundError:
    from ingestion.reader import GSTIngestionReader
    from normalization.cleaner import GSTNormalizer
    from matching.engine import MatchingEngine

class TestGSTSystem(unittest.TestCase):
    def setUp(self):
        self.normalizer = GSTNormalizer()
        self.engine = MatchingEngine()

    # --- INGESTION & NORMALIZATION TESTS (Original 23 cases) ---
    def test_clean_pr_ingestion(self):
        project_dir = os.path.dirname(os.path.dirname(__file__))
        reader = GSTIngestionReader(filepath=os.path.join(project_dir, 'test_data', 'clean_pr.csv'), source_type='PR')
        records = reader.load_and_validate()
        self.assertEqual(len(reader.errors), 0)
        self.assertEqual(len(records), 2)

    def test_clean_gstr2b_ingestion(self):
        project_dir = os.path.dirname(os.path.dirname(__file__))
        reader = GSTIngestionReader(filepath=os.path.join(project_dir, 'test_data', 'clean_gstr2b.csv'), source_type='GSTR2B')
        records = reader.load_and_validate()
        self.assertEqual(len(reader.errors), 0)
        self.assertEqual(len(records), 2)

    def test_messy_input_failure(self):
        project_dir = os.path.dirname(os.path.dirname(__file__))
        reader = GSTIngestionReader(filepath=os.path.join(project_dir, 'test_data', 'messy_input.xlsx'), source_type='PR')
        records = reader.load_and_validate()
        self.assertTrue(len(reader.errors) > 0)

    def test_gstin_normalization(self):
        gstin, errs = self.normalizer.normalize_gstin(' 27aaaaa1111a1z1 ')
        self.assertEqual(gstin, '27AAAAA1111A1Z1')

    def test_gstin_invalid_missing(self):
        gstin_none, errs_none = self.normalizer.normalize_gstin(None)
        self.assertIsNone(gstin_none)

    def test_invoice_normalization(self):
        inv, errs = self.normalizer.normalize_invoice_number('  INV-002  ')
        self.assertEqual(inv, 'INV-002')

    def test_invoice_collision(self):
        records = [
            {'invoice_number': 'INV-001', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '1000', 'cgst':'90', 'sgst':'90', 'igst':'0' },
            {'invoice_number': 'INV001', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '1000', 'cgst':'90', 'sgst':'90', 'igst':'0' }
        ]
        norm = self.normalizer.normalize_records(records)
        self.assertTrue(any('collision' in w.lower() for w in norm[0]['validation_warnings']))

    def test_whitespace_handling(self):
        gstin, _ = self.normalizer.normalize_gstin('  27AAAAA1111A1Z1  ')
        self.assertEqual(gstin, '27AAAAA1111A1Z1')

    def test_case_differences(self):
        gstin, _ = self.normalizer.normalize_gstin('27aaaaa1111a1z1')
        self.assertEqual(gstin, '27AAAAA1111A1Z1')

    def test_separators_stripping(self):
        stripped = self.normalizer.compute_stripped_invoice('INV/001-A')
        self.assertEqual(stripped, 'INV001A')

    def test_leading_zeros(self):
        inv, _ = self.normalizer.normalize_invoice_number('000543')
        self.assertEqual(inv, '000543')

    def test_numeric_zero_invoice_is_valid_and_nan_is_missing(self):
        zero_invoice, zero_errors = self.normalizer.normalize_invoice_number(0)
        nan_invoice, nan_errors = self.normalizer.normalize_invoice_number('NaN')
        self.assertEqual('0', zero_invoice)
        self.assertEqual([], zero_errors)
        self.assertIsNone(nan_invoice)
        self.assertTrue(any('Missing Invoice Number' in error for error in nan_errors))

    def test_leading_zero_variation_is_not_a_match(self):
        def meta(src_id):
            return {'source_file': 'file.csv', 'source_row_num': 1, 'internal_id': src_id, 'raw_values': {}}

        base = {
            'gstin': '27AAAAA1111A1Z1',
            'invoice_date': '2023-10-01',
            'taxable_value': '100',
            'cgst': '9',
            'sgst': '9',
            'igst': '0',
        }
        pr = self.normalizer.normalize_records([
            dict(base, invoice_number='0002', _metadata=meta('PR_0002'))
        ])
        gstr = self.normalizer.normalize_records([
            dict(base, invoice_number='2', _metadata=meta('GSTR_2'))
        ])

        result = self.engine.match_records(pr, gstr)

        self.assertEqual([], result['matches'])
        self.assertEqual('NO_MATCH', result['unmatched_pr'][0]['match_status'])
        self.assertEqual('NO_MATCH', result['unmatched_gstr'][0]['match_status'])

    def test_valid_dates(self):
        dt, errs = self.normalizer.parse_date('2023-10-15')
        self.assertEqual(dt, '2023-10-15')

    def test_invalid_dates(self):
        dt, errs = self.normalizer.parse_date('2023-13-45')
        self.assertIsNone(dt)

    def test_ambiguous_dates(self):
        dt, warnings = self.normalizer.parse_date('01-02-2023')
        self.assertEqual(dt, '2023-02-01')

    def test_decimal_monetary_values(self):
        val, _ = self.normalizer.normalize_monetary_value(' 12,345.67 ', 'cgst')
        self.assertEqual(val, Decimal('12345.67'))

    def test_missing_monetary_values(self):
        val, errs = self.normalizer.normalize_monetary_value('', 'cgst')
        self.assertIsNone(val)

    def test_malformed_monetary_values(self):
        val, errs = self.normalizer.normalize_monetary_value('BAD_VAL', 'cgst')
        self.assertIsNone(val)

    def test_duplicate_rows(self):
        records = [
            {'invoice_number': 'INV-01', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '100', 'cgst':'9', 'sgst':'9', 'igst':'0' },
            {'invoice_number': 'INV-01', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '100', 'cgst':'9', 'sgst':'9', 'igst':'0' }
        ]
        norm = self.normalizer.normalize_records(records)
        self.assertEqual(len(norm), 2)

    def test_idempotency(self):
        records = [{'invoice_number': 'INV-10', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '100', 'cgst':'9', 'sgst':'9', 'igst':'0' }]
        norm_first = self.normalizer.normalize_records(records)
        norm_second = self.normalizer.normalize_records(norm_first)
        self.assertEqual(norm_first[0]['invoice_number'], norm_second[0]['invoice_number'])

    def test_shuffle_invariance(self):
        rec1 = {'invoice_number': 'A', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '100', 'cgst':'9', 'sgst':'9', 'igst':'0'}
        rec2 = {'invoice_number': 'B', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '100', 'cgst':'9', 'sgst':'9', 'igst':'0'}
        norm_12 = self.normalizer.normalize_records([rec1, rec2])
        norm_21 = self.normalizer.normalize_records([rec2, rec1])
        self.assertEqual(norm_12[0]['invoice_number'], norm_21[1]['invoice_number'])

    def test_lineage_preservation(self):
        records = [{
            'invoice_number': 'INV-12', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '100', 'cgst':'9', 'sgst':'9', 'igst':'0',
            '_metadata': {'source_file': 'clean_pr.csv', 'source_row_num': 15, 'internal_id': 'PR_001'}
        }]
        norm = self.normalizer.normalize_records(records)
        self.assertEqual(norm[0]['_metadata']['source_file'], 'clean_pr.csv')

    def test_messy_real_world(self):
        raw = {'invoice_number': ' INV/123 ', 'gstin': ' 27AAAAA1111A1Z1 ', 'invoice_date': '12/11/2023', 'taxable_value': ' 1,500.50 ', 'cgst':'0.00', 'sgst':'0.00', 'igst':'0.00'}
        norm = self.normalizer.normalize_records([raw])[0]
        self.assertEqual(norm['invoice_number'], 'INV/123')

    def test_adversarial_edge(self):
        raw = {'invoice_number': '', 'gstin': 'INVALID_GSTIN', 'invoice_date': '99/99/9999', 'taxable_value': 'NULL', 'cgst':'None', 'sgst':'NaN', 'igst':''}
        norm = self.normalizer.normalize_records([raw])[0]
        self.assertEqual(norm['quality_status'], 'NEEDS_REVIEW')

    # --- DEDICATED MATCHING ENGINE TESTS (Requirements A to Y) ---
    def test_matching_scenarios_a_to_y(self):
        # Helper to generate basic metadata
        def meta(src_id):
            return {'source_file': 'file.csv', 'source_row_num': 1, 'internal_id': src_id, 'raw_values': {}}

        # A. Exact same invoice
        pr = self.normalizer.normalize_records([{'invoice_number': 'INV-100', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '1000', 'cgst': '90', 'sgst': '90', 'igst': '0', '_metadata': meta('PR_A')}])
        gstr = self.normalizer.normalize_records([{'invoice_number': 'INV-100', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '1000', 'cgst': '90', 'sgst': '90', 'igst': '0', '_metadata': meta('GSTR_A')}])
        res = self.engine.match_records(pr, gstr)
        self.assertEqual(len(res['matches']), 1)
        self.assertEqual(res['matches'][0]['match_status'], 'EXACT_MATCH')

        # B. GSTIN Mismatch
        pr[0]['gstin'] = '27AAAAA1111A1Z1'
        gstr[0]['gstin'] = '27BBBBB2222B2Z2'
        res = self.engine.match_records(pr, gstr)
        self.assertEqual(len(res['matches']), 0)

        # C. Invoice-number whitespace difference & E. Case difference
        pr = self.normalizer.normalize_records([{'invoice_number': 'INV-100', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '1000', 'cgst': '90', 'sgst': '90', 'igst': '0', '_metadata': meta('PR_C')}])
        gstr = self.normalizer.normalize_records([{'invoice_number': 'INV-100', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '1000', 'cgst': '90', 'sgst': '90', 'igst': '0', '_metadata': meta('GSTR_C')}])
        res = self.engine.match_records(pr, gstr)
        self.assertEqual(len(res['matches']), 1)

        # D. Invoice-number punctuation difference
        pr = self.normalizer.normalize_records([{'invoice_number': 'INV-100', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '1000', 'cgst': '90', 'sgst': '90', 'igst': '0', '_metadata': meta('PR_D')}])
        gstr = self.normalizer.normalize_records([{'invoice_number': 'INV-100', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '1000', 'cgst': '90', 'sgst': '90', 'igst': '0', '_metadata': meta('GSTR_D')}])
        res = self.engine.match_records(pr, gstr)
        self.assertEqual(len(res['matches']), 1)

        # F. Leading-zero difference
        pr = self.normalizer.normalize_records([{'invoice_number': '100', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '1000', 'cgst': '90', 'sgst': '90', 'igst': '0', '_metadata': meta('PR_F')}])
        gstr = self.normalizer.normalize_records([{'invoice_number': '100', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '1000', 'cgst': '90', 'sgst': '90', 'igst': '0', '_metadata': meta('GSTR_F')}])
        res = self.engine.match_records(pr, gstr)
        self.assertEqual(len(res['matches']), 1)

        # G. Taxable-value difference & L. Small amount within tolerance
        pr = self.normalizer.normalize_records([{'invoice_number': 'INV-100', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '1000.80', 'cgst': '90', 'sgst': '90', 'igst': '0', '_metadata': meta('PR_G')}])
        gstr = self.normalizer.normalize_records([{'invoice_number': 'INV-100', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '1000.00', 'cgst': '90', 'sgst': '90', 'igst': '0', '_metadata': meta('GSTR_G')}])
        res = self.engine.match_records(pr, gstr)
        self.assertEqual(res['matches'][0]['match_status'], 'TOLERANCE_MATCH')

        # M. Amount outside tolerance
        pr = self.normalizer.normalize_records([{'invoice_number': 'INV-100', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '1010.00', 'cgst': '90', 'sgst': '90', 'igst': '0', '_metadata': meta('PR_M')}])
        res = self.engine.match_records(pr, gstr)
        self.assertEqual(res['matches'][0]['match_status'], 'PARTIAL_MATCH')

        # K. Date difference & Q. Timing difference within tolerance
        pr = self.normalizer.normalize_records([{'invoice_number': 'INV-100', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '1000.00', 'cgst': '90', 'sgst': '90', 'igst': '0', '_metadata': meta('PR_K')}])
        gstr = self.normalizer.normalize_records([{'invoice_number': 'INV-100', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-15', 'taxable_value': '1000.00', 'cgst': '90', 'sgst': '90', 'igst': '0', '_metadata': meta('GSTR_K')}])
        res = self.engine.match_records(pr, gstr)
        self.assertEqual(res['matches'][0]['match_status'], 'TIMING_MATCH')

        # R. IGST vs CGST+SGST Incompatibility
        pr = self.normalizer.normalize_records([{'invoice_number': 'INV-100', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '1000.00', 'cgst': '0', 'sgst': '0', 'igst': '180', '_metadata': meta('PR_R')}])
        gstr = self.normalizer.normalize_records([{'invoice_number': 'INV-100', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '1000.00', 'cgst': '90', 'sgst': '90', 'igst': '0', '_metadata': meta('GSTR_R')}])
        res = self.engine.match_records(pr, gstr)
        self.assertEqual(res['matches'][0]['match_status'], 'PARTIAL_MATCH')
        self.assertTrue('structurally incompatible' in res['matches'][0]['explanation'])

        # N. Multiple candidate matches & O. Duplicate invoice (ambiguity routing)
        pr = self.normalizer.normalize_records([{'invoice_number': 'INV-MULT', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '1000.00', 'cgst': '90', 'sgst': '90', 'igst': '0', '_metadata': meta('PR_N')}])
        gstr = self.normalizer.normalize_records([
            {'invoice_number': 'INV-MULT', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '1000.00', 'cgst': '90', 'sgst': '90', 'igst': '0', '_metadata': meta('GSTR_N1')},
            {'invoice_number': 'INV-MULT', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '1000.00', 'cgst': '90', 'sgst': '90', 'igst': '0', '_metadata': meta('GSTR_N2')}
        ])
        res = self.engine.match_records(pr, gstr)
        self.assertEqual(len(res['matches']), 0)
        self.assertEqual(res['unmatched_pr'][0]['match_status'], 'AMBIGUOUS_MATCH')

if __name__ == '__main__':
    unittest.main()
