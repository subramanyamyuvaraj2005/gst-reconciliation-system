import re
from typing import Dict, List, Any, Optional

class VendorFollowUpEngine:
    def __init__(self, config: Optional[Dict[str, Any]] = None):
        self.config = config or {}
        self.company_name = self.config.get('company_name', 'Our Enterprise')

    def should_follow_up(self, record: Dict[str, Any]) -> bool:
        bucket = record.get('primary_bucket')
        source_type = record.get('source_type')
        matching_classification = record.get('matching_classification')

        # No follow-up needed for clean matches
        if bucket == 'MATCHED' and matching_classification in ['EXACT_MATCH', 'NORMALIZED_MATCH']:
            return False

        # Do not follow up on internal data-quality blocks
        if bucket == 'DATA_QUALITY_REVIEW':
            return False

        # Expected timing differences are normal tax period lag, not supplier errors
        if bucket == 'TIMING_DIFFERENCE' or matching_classification == 'TIMING_MATCH':
            return False

        # Duplicate records are resolved internally via reconciliation
        if record.get('duplicate_status') in ['EXACT_DUPLICATE', 'NORMALIZED_DUPLICATE']:
            return False

        # Follow up on internal PR records missing in GSTR-2B or having substantial tax variances
        if source_type == 'PR':
            if bucket == 'NO_MATCH':
                return True
            if bucket == 'MATCHED_WITH_VARIANCE':
                return True
            if bucket == 'AMBIGUOUS_MATCH':
                return True

        return False

    def group_records_for_followup(self, reconciled_records: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
        grouped: Dict[str, List[Dict[str, Any]]] = {}
        for r in reconciled_records:
            if self.should_follow_up(r):
                gstin = r['record_details'].get('gstin') or 'UNKNOWN_GSTIN'
                grouped.setdefault(gstin, []).append(r)
        return grouped

    def draft_message(self, gstin: str, records: List[Dict[str, Any]]) -> Dict[str, Any]:
        if not records:
            return {}

        def escape_field(val: Any) -> str:
            s = str(val or '').strip()
            if s.startswith(('=', '+', '-', '@')):
                return "'" + s
            return s

        draft_body = f"Dear Vendor,\n\nWe are reviewing invoice records for GSTIN {escape_field(gstin)} against our GSTR-2B data.\n"
        draft_body += "The following items need clarification:\n\n"

        items_list = []
        for r in records:
            rec = r['record_details']
            inv_num = escape_field(rec.get('invoice_number', 'N/A'))
            inv_date = escape_field(rec.get('invoice_date', 'N/A'))
            taxable = escape_field(rec.get('taxable_value', '0.00'))
            bucket = r.get('primary_bucket', 'N/A')

            issue_desc = ""
            requested_action = ""
            if bucket == 'NO_MATCH':
                issue_desc = "Invoice is missing from GSTR-2B data"
                requested_action = "Please confirm whether this invoice was reported and whether any correction is needed."
            elif bucket == 'MATCHED_WITH_VARIANCE':
                issue_desc = f"Monetary tax head variance detected (Variances: {r.get('variances', {})})"
                requested_action = "Please review the invoice values and clarify any differences."
            else:
                issue_desc = "Matching discrepancy or multi-candidate pattern"
                requested_action = "Please confirm the invoice registration details on the GST portal."

            draft_body += f"- Invoice Ref: {inv_num} | Date: {inv_date} | Taxable: {taxable}\n"
            draft_body += f"  Issue: {issue_desc}\n"
            draft_body += f"  Requested Action: {requested_action}\n\n"

            items_list.append({
                'source_row_id': r.get('source_row_id'),
                'invoice_number': inv_num,
                'invoice_date': inv_date,
                'issue_type': bucket,
                'explanation': r.get('reason', '')
            })

        draft_body += f"Please review the details and respond if clarification or an update is appropriate.\n\nRegards,\n{self.company_name}"

        return {
            'supplier_gstin': gstin,
            'records_count': len(records),
            'draft_message': draft_body,
            'traced_records': items_list
        }
