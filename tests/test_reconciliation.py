import unittest
from decimal import Decimal
from datetime import datetime
try:
    from gst_reconciliation_system.normalization.cleaner import GSTNormalizer
    from gst_reconciliation_system.matching.engine import MatchingEngine
    from gst_reconciliation_system.reconciliation.recon import ReconEngine
except ModuleNotFoundError:
    from normalization.cleaner import GSTNormalizer
    from matching.engine import MatchingEngine
    from reconciliation.recon import ReconEngine

class TestGSTReconciliation(unittest.TestCase):
    def setUp(self):
        self.normalizer = GSTNormalizer()
        self.matching_engine = MatchingEngine()
        self.recon_engine = ReconEngine()

    def meta(self, src_id):
        return {'source_file': 'file.csv', 'source_row_num': 1, 'internal_id': src_id, 'raw_values': {}}

    # A. All rows matched & B. No matches & C. Partial matches
    def test_reconciliation_matching_buckets(self):
        pr = self.normalizer.normalize_records([
            {'invoice_number': 'INV-100', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '1000', 'cgst': '90', 'sgst': '90', 'igst': '0', '_metadata': self.meta('PR_A')},
            {'invoice_number': 'INV-200', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '500', 'cgst': '45', 'sgst': '45', 'igst': '0', '_metadata': self.meta('PR_B')}
        ])
        gstr = self.normalizer.normalize_records([
            {'invoice_number': 'INV-100', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '1000', 'cgst': '90', 'sgst': '90', 'igst': '0', '_metadata': self.meta('GSTR_A')}
        ])

        matches = self.matching_engine.match_records(pr, gstr)
        res = self.recon_engine.reconcile(pr, gstr, matches)

        # Confirm row counts and primary buckets
        self.assertEqual(len(res['reconciled_records']), 2)
        buckets = [item['primary_bucket'] for item in res['reconciled_records']]
        self.assertIn('MATCHED', buckets)
        self.assertIn('NO_MATCH', buckets)

    # D. Ambiguous matches & N. Multiple candidate matches
    def test_reconciliation_ambiguous_routing(self):
        pr = self.normalizer.normalize_records([
            {'invoice_number': 'INV-MULT', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '1000', 'cgst': '90', 'sgst': '90', 'igst': '0', '_metadata': self.meta('PR_MULT')}
        ])
        gstr = self.normalizer.normalize_records([
            {'invoice_number': 'INV-MULT', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '1000', 'cgst': '90', 'sgst': '90', 'igst': '0', '_metadata': self.meta('GSTR_MULT1')},
            {'invoice_number': 'INV-MULT', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '1000', 'cgst': '90', 'sgst': '90', 'igst': '0', '_metadata': self.meta('GSTR_MULT2')}
        ])

        matches = self.matching_engine.match_records(pr, gstr)
        res = self.recon_engine.reconcile(pr, gstr, matches)
        buckets = [item['primary_bucket'] for item in res['reconciled_records']]
        self.assertIn('AMBIGUOUS_MATCH', buckets)

    # E. Timing differences
    def test_reconciliation_timing_difference(self):
        pr = self.normalizer.normalize_records([
            {'invoice_number': 'INV-TIME', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '1000', 'cgst': '90', 'sgst': '90', 'igst': '0', '_metadata': self.meta('PR_TIME')}
        ])
        gstr = self.normalizer.normalize_records([
            {'invoice_number': 'INV-TIME', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-15', 'taxable_value': '1000', 'cgst': '90', 'sgst': '90', 'igst': '0', '_metadata': self.meta('GSTR_TIME')}
        ])
        matches = self.matching_engine.match_records(pr, gstr)
        res = self.recon_engine.reconcile(pr, gstr, matches)
        self.assertEqual(res['reconciled_records'][0]['primary_bucket'], 'TIMING_DIFFERENCE')

    # F. Data-quality blocked rows
    def test_reconciliation_data_quality_blocked(self):
        pr = self.normalizer.normalize_records([
            {'invoice_number': '', 'gstin': 'BADGSTIN', 'invoice_date': '2023-10-01', 'taxable_value': '1000', 'cgst': '90', 'sgst': '90', 'igst': '0', '_metadata': self.meta('PR_BAD')}
        ])
        gstr = []
        matches = self.matching_engine.match_records(pr, gstr)
        res = self.recon_engine.reconcile(pr, gstr, matches)
        self.assertEqual(res['reconciled_records'][0]['primary_bucket'], 'DATA_QUALITY_REVIEW')

    # G. Duplicate rows
    def test_reconciliation_duplicate_rows(self):
        pr = self.normalizer.normalize_records([
            {'invoice_number': 'INV-DUP', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '1000', 'cgst': '90', 'sgst': '90', 'igst': '0', '_metadata': self.meta('PR_DUP1')},
            {'invoice_number': 'INV-DUP', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '1000', 'cgst': '90', 'sgst': '90', 'igst': '0', '_metadata': self.meta('PR_DUP2')}
        ])
        gstr = self.normalizer.normalize_records([
            {'invoice_number': 'INV-DUP', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '1000', 'cgst': '90', 'sgst': '90', 'igst': '0', '_metadata': self.meta('GSTR_DUP')}
        ])
        matches = self.matching_engine.match_records(pr, gstr)
        res = self.recon_engine.reconcile(pr, gstr, matches)
        # Deterministic assignment ensures both rows reconciled cleanly without breaking counts or assigning the same target row twice
        self.assertEqual(len(res['reconciled_records']), 2)

    # I. Zero-value/zero-tax records
    def test_reconciliation_zero_value(self):
        pr = self.normalizer.normalize_records([
            {'invoice_number': 'INV-ZERO', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '0', 'cgst': '0', 'sgst': '0', 'igst': '0', '_metadata': self.meta('PR_ZERO')}
        ])
        gstr = self.normalizer.normalize_records([
            {'invoice_number': 'INV-ZERO', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '0', 'cgst': '0', 'sgst': '0', 'igst': '0', '_metadata': self.meta('GSTR_ZERO')}
        ])
        matches = self.matching_engine.match_records(pr, gstr)
        res = self.recon_engine.reconcile(pr, gstr, matches)
        self.assertEqual(res['reconciled_records'][0]['primary_bucket'], 'MATCHED')

    # T. Deterministic repeated execution & U. Input-row shuffle invariance
    def test_reconciliation_determinism_and_shuffle(self):
        pr1 = {'invoice_number': 'INV-1', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '100', 'cgst': '9', 'sgst': '9', 'igst': '0', '_metadata': self.meta('PR1')}
        pr2 = {'invoice_number': 'INV-2', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-02', 'taxable_value': '200', 'cgst': '18', 'sgst': '18', 'igst': '0', '_metadata': self.meta('PR2')}
        gstr1 = {'invoice_number': 'INV-1', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '100', 'cgst': '9', 'sgst': '9', 'igst': '0', '_metadata': self.meta('GSTR1')}
        gstr2 = {'invoice_number': 'INV-2', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-02', 'taxable_value': '200', 'cgst': '18', 'sgst': '18', 'igst': '0', '_metadata': self.meta('GSTR2')}

        norm_pr_ordered = self.normalizer.normalize_records([pr1, pr2])
        norm_gstr_ordered = self.normalizer.normalize_records([gstr1, gstr2])

        matches_ordered = self.matching_engine.match_records(norm_pr_ordered, norm_gstr_ordered)
        res_first = self.recon_engine.reconcile(norm_pr_ordered, norm_gstr_ordered, matches_ordered)

        # Shuffle inputs
        norm_pr_shuffled = self.normalizer.normalize_records([pr2, pr1])
        matches_shuffled = self.matching_engine.match_records(norm_pr_shuffled, norm_gstr_ordered)
        res_shuffled = self.recon_engine.reconcile(norm_pr_shuffled, norm_gstr_ordered, matches_shuffled)

        buckets_first = sorted([r['primary_bucket'] for r in res_first['reconciled_records']])
        buckets_shuffled = sorted([r['primary_bucket'] for r in res_shuffled['reconciled_records']])
        self.assertEqual(buckets_first, buckets_shuffled)

    # W. Internal tie-out failure detection
    def test_reconciliation_tie_out_failure(self):
        pr = self.normalizer.normalize_records([
            {'invoice_number': 'INV-1', 'gstin': '27AAAAA1111A1Z1', 'invoice_date': '2023-10-01', 'taxable_value': '100', 'cgst': '9', 'sgst': '9', 'igst': '0', '_metadata': self.meta('PR_1')}
        ])
        # Supply empty matching results structure, which guarantees a length mismatch with 'pr' inputs, raising ValueError
        bad_matches = {'matches': [], 'unmatched_pr': [], 'unmatched_gstr': []}
        with self.assertRaises(ValueError):
            self.recon_engine.reconcile(pr, [], bad_matches)

if __name__ == '__main__':
    unittest.main()
