from decimal import Decimal
from typing import Dict, Any, Optional

class ExplanationEngine:
    def __init__(self, config: Optional[Dict[str, Any]] = None):
        self.config = config or {}
        self.precision_threshold = Decimal(str(self.config.get('precision_threshold', '0.01')))

    def generate_explanation(self, reconciled_record: Dict[str, Any]) -> str:
        bucket = reconciled_record.get('primary_bucket', 'NO_MATCH')
        source_type = reconciled_record.get('source_type', 'PR')
        matching_status = reconciled_record.get('matching_classification')
        variances = reconciled_record.get('variances', {})
        
        try:
            v_taxable = Decimal(str(variances.get('taxable_value', '0')))
            v_cgst = Decimal(str(variances.get('cgst', '0')))
            v_sgst = Decimal(str(variances.get('sgst', '0')))
            v_igst = Decimal(str(variances.get('igst', '0')))
        except (ValueError, TypeError):
            v_taxable = v_cgst = v_sgst = v_igst = Decimal('0')

        if bucket == 'MATCHED':
            if matching_status == 'EXACT_MATCH':
                return "All fields (GSTIN, Invoice, Date, and Tax values) match exactly between PR and GSTR-2B."
            elif matching_status == 'NORMALIZED_MATCH':
                return "Successful match accomplished after normalizing alphanumeric symbols and whitespace from the invoice identifier."
            return "Matched successfully."

        elif bucket == 'MATCHED_WITH_VARIANCE':
            reasons = []
            if abs(v_taxable) > self.precision_threshold:
                reasons.append(f"Taxable value discrepancy of {v_taxable}")
            if abs(v_cgst) > self.precision_threshold:
                reasons.append(f"CGST discrepancy of {v_cgst}")
            if abs(v_sgst) > self.precision_threshold:
                reasons.append(f"SGST discrepancy of {v_sgst}")
            if abs(v_igst) > self.precision_threshold:
                reasons.append(f"IGST discrepancy of {v_igst}")

            mismatch_str = ", ".join(reasons) if reasons else "Minor precision variance below limit"
            return f"Record matched within standard tolerance parameters but exhibits monetary variances: {mismatch_str}."

        elif bucket == 'TIMING_DIFFERENCE':
            timing_info = reconciled_record.get('timing_info') or {}
            days_diff = timing_info.get('days_difference', 0)
            return f"The invoice is matched, but there is a timing discrepancy of {abs(days_diff)} days. Requires tracking across tax periods."

        elif bucket == 'DATA_QUALITY_REVIEW':
            rec_details = reconciled_record.get('record_details', {})
            val_errs = rec_details.get('validation_errors', [])
            val_warns = rec_details.get('validation_warnings', [])
            all_issues = val_errs + val_warns
            issues_str = "; ".join(all_issues) if all_issues else "Malformed structural records"
            return f"Blocked from automated matching due to validation rules: {issues_str}."

        elif bucket == 'AMBIGUOUS_MATCH':
            return "Invoice number matches multiple candidate entries. Requires manual audit to determine unique tax-head assignment."

        else:
            if source_type == 'PR':
                return "Invoice exists in Purchase Register but was not uploaded or declared by the vendor in GSTR-2B. ITC cannot be claimed yet."
            else:
                return "Invoice declared in GSTR-2B by supplier but could not be located inside internal Purchase Register records."
