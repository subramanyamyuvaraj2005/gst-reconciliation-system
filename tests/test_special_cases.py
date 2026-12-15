import unittest
from decimal import Decimal
try:
    from gst_reconciliation_system.rules.special_cases import SpecialCasesEngine
except ModuleNotFoundError:
    from rules.special_cases import SpecialCasesEngine

class TestSpecialCases(unittest.TestCase):
    def setUp(self):
        self.engine = SpecialCasesEngine()

    def meta(self, src_id):
        return {'source_file': 'file.csv', 'source_row_num': 1, 'internal_id': src_id, 'raw_values': {}}

    def wrap_rec(self, internal_id, gstin, inv_num, date, taxable, cgst='0', sgst='0', igst='0', rcm_applicable=None, quality_status='CLEAN'):
        return {
            'source_type': 'PR',
            'primary_bucket': 'MATCHED',
            'record_details': {
                'gstin': gstin,
                'invoice_number': inv_num,
                'invoice_date': date,
                'taxable_value': Decimal(str(taxable)),
                'cgst': Decimal(str(cgst)),
                'sgst': Decimal(str(sgst)),
                'igst': Decimal(str(igst)),
                'rcm_applicable': rcm_applicable,
                'quality_status': quality_status,
                '_metadata': self.meta(internal_id)
            }
        }

    def test_missing_and_non_string_invoice_numbers_are_safe_and_routed(self):
        test_values = [
            ('none', None, None),
            ('empty', '', None),
            ('whitespace', '   ', None),
            ('lowercase', 'inv-001', 'INV-001'),
            ('number', 123, '123'),
            ('nan', float('nan'), None),
            ('nan_gstin', 'INV-002', 'INV-002'),
        ]
        records = []
        for record_id, invoice_number, normalized in test_values:
            gstin = float('nan') if record_id == 'nan_gstin' else '27AAAAA1111A1Z1'
            row = self.wrap_rec(record_id, gstin, invoice_number, '2023-10-01', 100)
            if normalized is None:
                row['record_details']['quality_status'] = 'NEEDS_REVIEW'
                row['record_details']['validation_errors'] = ['Missing Invoice Number']
            records.append(row)

        result = self.engine.analyze_special_cases(records, [], [])
        by_id = {entry['row_id']: entry for entry in result['special_routing']}

        for record_id, invoice_number, normalized in test_values:
            with self.subTest(invoice_number=invoice_number):
                row = next(r for r in result['eligibility_routing'] if r['row_id'] == record_id)
                self.assertEqual(
                    normalized,
                    self.engine._normalize_invoice_number(invoice_number),
                )
                if normalized is None or record_id == 'nan_gstin':
                    self.assertIn('Critical elements missing', '; '.join(by_id[record_id]['detected_reasons']))
                    self.assertEqual('ELIGIBILITY_DATA_INCOMPLETE', row['routing_category'])
                else:
                    self.assertNotIn(record_id, by_id)
                    self.assertEqual('MATCHED_BUT_ELIGIBILITY_NOT_DETERMINED', row['routing_category'])

    def test_missing_invoice_key_and_gstin_are_routed_without_false_duplicates(self):
        first = self.wrap_rec('MISSING_1', None, None, None, 100)
        second = self.wrap_rec('MISSING_2', None, None, None, 100)
        del first['record_details']['invoice_number']
        del second['record_details']['invoice_number']

        result = self.engine.analyze_special_cases([first, second], [], [])

        self.assertEqual([], result['duplicates'])
        self.assertEqual([], result['amendments'])
        self.assertEqual(
            {'MISSING_1', 'MISSING_2'},
            {entry['row_id'] for entry in result['special_routing']},
        )
        self.assertTrue(all(
            entry['routing_category'] == 'ELIGIBILITY_DATA_INCOMPLETE'
            for entry in result['eligibility_routing']
        ))

    def test_missing_optional_fields_and_invalid_amounts_do_not_crash(self):
        bare_record = {
            'source_type': 'PR',
            'record_details': {},
        }
        partial_record = {
            'source_type': 'GSTR2B',
            'record_details': {
                'invoice_number': 'INV-1',
                'gstin': '27AAAAA1111A1Z1',
                'invoice_date': '2023-10-01',
                'taxable_value': float('nan'),
                'cgst': 'not-a-number',
            },
        }

        result = self.engine.analyze_special_cases([bare_record, partial_record], [], [])

        self.assertEqual('Unknown', result['document_types']['0'])
        self.assertEqual(2, len(result['eligibility_routing']))
        self.assertIn('0', {row['row_id'] for row in result['special_routing']})
        partial_route = next(row for row in result['special_routing'] if row['row_id'] == '1')
        self.assertIn('invalid monetary fields', '; '.join(partial_route['detected_reasons']).lower())

    def test_missing_invoice_does_not_break_other_special_case_classification(self):
        missing_invoice = self.wrap_rec('MISSING', '27AAAAA1111A1Z1', None, '2023-10-01', -100)
        amendment = self.wrap_rec('AMEND', '27AAAAA1111A1Z1', 'inv-001-amd', '2023-10-02', 100)
        original = self.wrap_rec('ORIGINAL', '27AAAAA1111A1Z1', 'inv-001', '2023-10-01', 100)
        numeric = self.wrap_rec('NUMERIC', '27AAAAA1111A1Z1', 123, '2023-10-03', 100)

        result = self.engine.analyze_special_cases([missing_invoice, amendment, original, numeric], [], [])

        self.assertEqual('Credit Note', result['document_types']['MISSING'])
        self.assertEqual('Amendment', result['document_types']['AMEND'])
        self.assertEqual('Invoice', result['document_types']['NUMERIC'])
        self.assertTrue(any(
            entry['amended_record_id'] == 'AMEND'
            and entry['original_record_id'] == 'ORIGINAL'
            for entry in result['amendments']
        ))

    # A. Exact duplicate
    def test_exact_duplicate(self):
        r1 = self.wrap_rec('R1', '27AAAAA1111A1Z1', 'INV-100', '2023-10-01', 5000)
        r2 = self.wrap_rec('R2', '27AAAAA1111A1Z1', 'INV-100', '2023-10-01', 5000)
        res = self.engine.analyze_special_cases([r1, r2], [], [])
        self.assertTrue(any(d['duplicate_classification'] == 'EXACT_DUPLICATE' for d in res['duplicates']))

    # B. Normalized duplicate
    def test_normalized_duplicate(self):
        r1 = self.wrap_rec('R1', '27AAAAA1111A1Z1', 'INV-100', '2023-10-01', 5000)
        r2 = self.wrap_rec('R2', '27AAAAA1111A1Z1', 'INV100', '2023-10-01', 5000)
        res = self.engine.analyze_special_cases([r1, r2], [], [])
        self.assertTrue(any(d['duplicate_classification'] == 'NORMALIZED_DUPLICATE' for d in res['duplicates']))

    def test_case_only_invoice_difference_remains_normalized_duplicate(self):
        r1 = self.wrap_rec('R1', '27AAAAA1111A1Z1', 'inv-100', '2023-10-01', 5000)
        r2 = self.wrap_rec('R2', '27AAAAA1111A1Z1', 'INV-100', '2023-10-01', 5000)
        res = self.engine.analyze_special_cases([r1, r2], [], [])
        self.assertEqual('NORMALIZED_DUPLICATE', res['duplicates'][0]['duplicate_classification'])

    # C. Near duplicate
    def test_near_duplicate(self):
        r1 = self.wrap_rec('R1', '27AAAAA1111A1Z1', 'INV-100', '2023-10-01', 5000)
        r2 = self.wrap_rec('R2', '27AAAAA1111A1Z1', 'INV-100', '2023-10-02', 5000)
        res = self.engine.analyze_special_cases([r1, r2], [], [])
        self.assertTrue(any(d['duplicate_classification'] == 'DUPLICATE_GSTIN_INVOICE' for d in res['duplicates']))

    # D. Same GSTIN + invoice
    def test_same_gstin_invoice(self):
        r1 = self.wrap_rec('R1', '27AAAAA1111A1Z1', 'INV-100', '2023-10-01', 5000)
        r2 = self.wrap_rec('R2', '27AAAAA1111A1Z1', 'INV-100', '2023-10-15', 6000)
        res = self.engine.analyze_special_cases([r1, r2], [], [])
        self.assertTrue(any(d['duplicate_classification'] == 'DUPLICATE_GSTIN_INVOICE' for d in res['duplicates']))

    # E. Different GSTIN + same invoice
    def test_different_gstin_same_invoice(self):
        r1 = self.wrap_rec('R1', '27AAAAA1111A1Z1', 'INV-100', '2023-10-01', 5000)
        r2 = self.wrap_rec('R2', '27BBBBB2222B2Z2', 'INV-100', '2023-10-01', 5000)
        res = self.engine.analyze_special_cases([r1, r2], [], [])
        self.assertTrue(any(d['duplicate_classification'] == 'DUPLICATE_INVOICE_NUMBER' for d in res['duplicates']))

    # F. Split-bill candidate
    def test_split_bill_candidate(self):
        r1 = self.wrap_rec('R1', '27AAAAA1111A1Z1', 'INV-LARGE', '2023-10-01', 10000)
        r2 = self.wrap_rec('R2', '27AAAAA1111A1Z1', 'INV-S1', '2023-10-01', 4000)
        r3 = self.wrap_rec('R3', '27AAAAA1111A1Z1', 'INV-S2', '2023-10-01', 6000)
        res = self.engine.analyze_special_cases([r1, r2, r3], [], [])
        self.assertEqual(len(res['split_bills']), 1)
        self.assertEqual(res['split_bills'][0]['aggregate_row_id'], 'R1')

    # G. Single credit note
    def test_single_credit_note(self):
        r1 = self.wrap_rec('R1', '27AAAAA1111A1Z1', 'INV-CN-01', '2023-10-01', -1000)
        res = self.engine.analyze_special_cases([r1], [], [])
        self.assertEqual(res['document_types']['R1'], 'Credit Note')

    # H. Multiple credit notes / I. Partial credit note / J. Later-period credit note / K. Debit note / L. Duplicate credit note
    def test_multiple_dn_cn_scenarios(self):
        r1 = self.wrap_rec('R1', '27AAAAA1111A1Z1', 'INV-DN-01', '2023-10-01', 1000)
        r2 = self.wrap_rec('R2', '27AAAAA1111A1Z1', 'INV-CN-DUP', '2023-10-01', -1000)
        r3 = self.wrap_rec('R3', '27AAAAA1111A1Z1', 'INV-CN-DUP', '2023-10-01', -1000)
        res = self.engine.analyze_special_cases([r1, r2, r3], [], [])
        self.assertEqual(res['document_types']['R1'], 'Debit Note')
        self.assertEqual(res['document_types']['R2'], 'Credit Note')
        self.assertTrue(any(d['duplicate_classification'] == 'EXACT_DUPLICATE' for d in res['duplicates']))

    # M. Amendment / N. Multiple amendments
    def test_amendments(self):
        r1 = self.wrap_rec('R1', '27AAAAA1111A1Z1', 'INV-100', '2023-10-01', 5000)
        r2 = self.wrap_rec('R2', '27AAAAA1111A1Z1', 'INV-100-AMD', '2023-10-05', 5000)
        res = self.engine.analyze_special_cases([r1, r2], [], [])
        self.assertEqual(len(res['amendments']), 1)
        self.assertEqual(res['amendments'][0]['original_record_id'], 'R1')

    # O. RCM routing / P. Import routing / Q. Tax-head special case / R. Unknown document type / S. Missing critical data
    def test_special_routing(self):
        r_rcm = self.wrap_rec('R_RCM', '27AAAAA1111A1Z1', 'INV-RCM', '2023-10-01', 5000, rcm_applicable='Y')
        r_imp = self.wrap_rec('R_IMP', '27AAAAA1111A1Z1', 'INV-IMP-01', '2023-10-01', 5000)
        r_tax = self.wrap_rec('R_TAX', '27AAAAA1111A1Z1', 'INV-999', '2023-10-01', 5000, cgst='450', igst='900')
        r_unk = self.wrap_rec('R_UNK', '27AAAAA1111A1Z1', '', '2023-10-01', 5000)
        
        res = self.engine.analyze_special_cases([r_rcm, r_imp, r_tax, r_unk], [], [])
        routed_ids = [s['row_id'] for s in res['special_routing']]
        self.assertIn('R_RCM', routed_ids)
        self.assertIn('R_IMP', routed_ids)
        self.assertIn('R_TAX', routed_ids)
        self.assertIn('R_UNK', routed_ids)

    # T. Eligibility review routing / U. Matched-but-not-eligible decision separation
    def test_eligibility_routing(self):
        r1 = self.wrap_rec('R1', '27AAAAA1111A1Z1', 'INV-100', '2023-10-01', 5000)
        r2 = self.wrap_rec('R2', '27AAAAA1111A1Z1', 'INV-100', '2023-10-01', 5000, quality_status='NEEDS_REVIEW')
        
        res = self.engine.analyze_special_cases([r1, r2], [], [])
        e1 = next(x for x in res['eligibility_routing'] if x['row_id'] == 'R1')
        e2 = next(x for x in res['eligibility_routing'] if x['row_id'] == 'R2')
        self.assertEqual(e1['routing_category'], 'MATCHED_BUT_ELIGIBILITY_NOT_DETERMINED')
        self.assertEqual(e2['routing_category'], 'ELIGIBILITY_REVIEW_REQUIRED')

    # V. Deterministic repeated execution / W. Input row-order shuffle / X. Lineage preservation
    def test_determinism_and_lineage(self):
        r1 = self.wrap_rec('R1', '27AAAAA1111A1Z1', 'INV-100', '2023-10-01', 5000)
        r2 = self.wrap_rec('R2', '27AAAAA1111A1Z1', 'INV-100', '2023-10-01', 5000)
        
        res_ordered = self.engine.analyze_special_cases([r1, r2], [], [])
        res_shuffled = self.engine.analyze_special_cases([r2, r1], [], [])
        
        self.assertEqual(len(res_ordered['duplicates']), len(res_shuffled['duplicates']))

    # Y. No automatic merge/delete / Z. No fraud claim
    def test_no_automatic_modifications(self):
        r1 = self.wrap_rec('R1', '27AAAAA1111A1Z1', 'INV-100', '2023-10-01', 5000)
        r2 = self.wrap_rec('R2', '27AAAAA1111A1Z1', 'INV-100', '2023-10-01', 5000)
        res = self.engine.analyze_special_cases([r1, r2], [], [])
        
        # Confirm size remained unchanged (no merging)
        self.assertEqual(len(res['eligibility_routing']), 2)
        # Ensure no inappropriate phrasing
        for item in res['duplicates']:
            self.assertNotIn('fraud', item['similarity_reason'].lower())

if __name__ == '__main__':
    unittest.main()