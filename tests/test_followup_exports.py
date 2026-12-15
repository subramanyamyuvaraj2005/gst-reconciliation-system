import os
import tempfile
import unittest
from decimal import Decimal
try:
    from gst_reconciliation_system.exports.followup import VendorFollowUpEngine
    from gst_reconciliation_system.exports.audit_exporter import AuditExportEngine
except ModuleNotFoundError:
    from exports.followup import VendorFollowUpEngine
    from exports.audit_exporter import AuditExportEngine

class TestFollowupAndExports(unittest.TestCase):
    def setUp(self):
        self.followup_engine = VendorFollowUpEngine()
        self.export_engine = AuditExportEngine()

    def meta(self, internal_id, row=1):
        return {
            'source_file': 'file_A.csv',
            'source_row_num': row,
            'internal_id': internal_id,
            'raw_values': {
                'gstin': '=HYPERLINK("http://malicious.link", "27AAAAA1111A1Z1")',
                'invoice_number': '+INV-123'
            }
        }

    def test_followup_routing(self):
        clean_rec = {
            'source_row_id': 'PR_1',
            'source_type': 'PR',
            'primary_bucket': 'MATCHED',
            'matching_classification': 'EXACT_MATCH',
            'record_details': {
                'gstin': '27AAAAA1111A1Z1',
                'invoice_number': 'INV-100',
                'invoice_date': '2023-10-01',
                '_metadata': self.meta('PR_1')
            }
        }

        mismatch_rec = {
            'source_row_id': 'PR_2',
            'source_type': 'PR',
            'primary_bucket': 'NO_MATCH',
            'matching_classification': 'NO_MATCH',
            'reason': 'Invoice completely missing from GSTR-2B',
            'record_details': {
                'gstin': '27AAAAA1111A1Z1',
                'invoice_number': 'INV-200',
                'invoice_date': '2023-10-02',
                '_metadata': self.meta('PR_2')
            }
        }

        self.assertFalse(self.followup_engine.should_follow_up(clean_rec))
        self.assertTrue(self.followup_engine.should_follow_up(mismatch_rec))

        grouped = self.followup_engine.group_records_for_followup([clean_rec, mismatch_rec])
        self.assertIn('27AAAAA1111A1Z1', grouped)
        self.assertEqual(len(grouped['27AAAAA1111A1Z1']), 1)

        draft = self.followup_engine.draft_message('27AAAAA1111A1Z1', [mismatch_rec])
        self.assertIn('confirm whether this invoice was reported', draft['draft_message'])
        self.assertNotIn('avoid ITC blocks', draft['draft_message'])
        # Since 'INV-200' does not start with '=', '+', '-', or '@', it will not be escaped with an apostrophe
        self.assertIn('INV-200', draft['draft_message'])

    def test_formula_injection_escaping(self):
        malicious_rec = {
            'source_row_id': 'PR_MALICIOUS',
            'source_type': 'PR',
            'primary_bucket': 'NO_MATCH',
            'record_details': { 
                'gstin': '=HYPERLINK("http://malicious.link", "27AAAAA1111A1Z1")',
                'invoice_number': '+INV-123',
                '_metadata': self.meta('PR_MALICIOUS')
            }
        }

        rows = self.export_engine.generate_reconciled_rows([malicious_rec])
        self.assertTrue(rows[0]['normalized_gstin'].startswith("'"))
        self.assertTrue(rows[0]['normalized_invoice_number'].startswith("'"))

    def test_audit_manifest_checksum_and_creation(self):
        rec = { 
            'source_row_id': 'PR_1',
            'source_type': 'PR',
            'primary_bucket': 'MATCHED',
            'record_details': {
                'gstin': '27AAAAA1111A1Z1',
                'invoice_number': 'INV-100',
                'invoice_date': '2023-10-01',
                '_metadata': self.meta('PR_1')
            }
        }
        fd, csv_path = tempfile.mkstemp(suffix='.csv')
        os.close(fd)
        self.addCleanup(lambda: os.path.exists(csv_path) and os.unlink(csv_path))
        chk = self.export_engine.write_csv(csv_path, [rec])
        self.assertIsNotNone(chk)
        self.assertTrue(len(chk) == 64) # SHA256 character length check

        manifest = self.export_engine.generate_manifest('test-run-id', chk, 1, 0, 1)
        self.assertEqual(manifest['run_id'], 'test-run-id')
        self.assertEqual(manifest['security_checksums']['reconciled_export_sha256'], chk)

if __name__ == '__main__':
    unittest.main()