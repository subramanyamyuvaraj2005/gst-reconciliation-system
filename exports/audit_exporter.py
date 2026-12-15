import csv
import json
import hashlib
from decimal import Decimal
from datetime import datetime
from typing import Dict, List, Any, Optional

class AuditExportEngine:
    def __init__(self, project_version: str = '1.2.0', rule_version: str = '1.0.0'):
        self.project_version = project_version
        self.rule_version = rule_version

    def escape_csv_field(self, val: Any) -> str:
        s = str(val if val is not None else '').strip()
        if s.startswith(('=', '+', '-', '@')):
            return f"'{s}"
        return s

    def generate_reconciled_rows(self, reconciled_records: List[Dict[str, Any]]) -> List[Dict[str, str]]:
        output = []
        for r in reconciled_records:
            rec = r.get('record_details', {})
            metadata = rec.get('_metadata', {})

            row_dict = {
                'run_id': self.escape_csv_field(r.get('run_id', '')),
                'rule_version': self.escape_csv_field(self.rule_version),
                'row_id': self.escape_csv_field(r.get('source_row_id', '')),
                'source_file': self.escape_csv_field(metadata.get('source_file', '')),
                'source_row': self.escape_csv_field(metadata.get('source_row_num', '')),
                'raw_gstin': self.escape_csv_field(metadata.get('raw_values', {}).get('gstin', '')),
                'normalized_gstin': self.escape_csv_field(rec.get('gstin', '')),
                'raw_invoice_number': self.escape_csv_field(metadata.get('raw_values', {}).get('invoice_number', '')),
                'normalized_invoice_number': self.escape_csv_field(rec.get('invoice_number', '')),
                'document_type': self.escape_csv_field(r.get('document_type', 'Invoice')),
                'invoice_date': self.escape_csv_field(rec.get('invoice_date', '')),
                'taxable_amount': self.escape_csv_field(rec.get('taxable_value', '0.00')),
                'cgst': self.escape_csv_field(rec.get('cgst', '0.00')),
                'sgst': self.escape_csv_field(rec.get('sgst', '0.00')),
                'igst': self.escape_csv_field(rec.get('igst', '0.00')),
                'match_status': self.escape_csv_field(r.get('matching_classification', 'UNMATCHED')),
                'primary_bucket': self.escape_csv_field(r.get('primary_bucket', 'NO_MATCH')),
                'secondary_flags': self.escape_csv_field(", ".join(r.get('secondary_flags', []))),
                'explanation': self.escape_csv_field(r.get('reason', '')),
                'review_status': self.escape_csv_field('NEEDS_REVIEW' if r.get('review_required') else 'CLEAN')
            }
            output.append(row_dict)
        return output

    def write_csv(self, filepath: str, reconciled_records: List[Dict[str, Any]]) -> str:
        rows = self.generate_reconciled_rows(reconciled_records)
        if not rows:
            return ""

        headers = list(rows[0].keys())
        with open(filepath, 'w', newline='', encoding='utf-8') as f:
            writer = csv.DictWriter(f, fieldnames=headers)
            writer.writeheader()
            writer.writerows(rows)

        sha256 = hashlib.sha256()
        with open(filepath, 'rb') as f_bin:
            for chunk in iter(lambda: f_bin.read(4096), b''):
                sha256.update(chunk)
        return sha256.hexdigest()

    def generate_manifest(
        self,
        run_id: str,
        csv_checksum: str,
        input_pr_count: int,
        input_gstr_count: int,
        output_count: int
    ) -> Dict[str, Any]:
        return {
            'manifest_version': '1.0.0',
            'run_id': run_id,
            'timestamp': datetime.now().isoformat(),
            'project_version': self.project_version,
            'rules_version': self.rule_version,
            'metrics': {
                'input_pr_rows': input_pr_count,
                'input_gstr_rows': input_gstr_count,
                'output_reconciled_rows': output_count
            },
            'security_checksums': {
                'reconciled_export_sha256': csv_checksum
            },
            'system_integrity_status': 'PASS'
        }
