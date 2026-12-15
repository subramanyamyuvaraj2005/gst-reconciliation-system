import re
import math
import numbers
from decimal import Decimal, InvalidOperation
from datetime import datetime
from typing import Dict, List, Any, Optional, Set, Tuple

class SpecialCasesEngine:
    def __init__(self, config: Optional[Dict[str, Any]] = None):
        self.config = config or {}
        self.version = self.config.get('version', '1.0.0')

    @staticmethod
    def _is_missing_value(value: Any) -> bool:
        if value is None:
            return True
        if isinstance(value, str):
            return value.strip().lower() in ('', 'nan', '<na>', 'nat')
        if isinstance(value, Decimal):
            return not value.is_finite()
        if isinstance(value, numbers.Real):
            try:
                return math.isnan(float(value))
            except (TypeError, ValueError, OverflowError):
                return False
        return str(value).strip().lower() in ('', 'nan', '<na>', 'nat')

    @staticmethod
    def _safe_invoice_text(value: Any) -> Optional[str]:
        if SpecialCasesEngine._is_missing_value(value):
            return None
        return str(value).strip()

    @staticmethod
    def _normalize_invoice_number(value: Any) -> Optional[str]:
        safe_text = SpecialCasesEngine._safe_invoice_text(value)
        return safe_text.upper() if safe_text is not None else None

    @staticmethod
    def _decimal_value(value: Any) -> Decimal:
        if value is None or (isinstance(value, str) and not value.strip()):
            return Decimal('0')
        try:
            result = Decimal(str(value).strip())
        except (InvalidOperation, ValueError):
            return Decimal('0')
        return result if result.is_finite() else Decimal('0')

    @staticmethod
    def _invalid_decimal(value: Any) -> bool:
        if SpecialCasesEngine._is_missing_value(value):
            return True
        try:
            return not Decimal(str(value).strip()).is_finite()
        except (InvalidOperation, ValueError):
            return True

    def detect_document_type(self, doc_no: Any, taxable: Decimal, cgst: Decimal, sgst: Decimal, igst: Decimal) -> str:
        normalized_doc = self._normalize_invoice_number(doc_no)
        doc_clean = normalized_doc or ''
        if any(x in doc_clean for x in ['CN', 'CRN', 'CREDIT']):
            return 'Credit Note'
        if any(x in doc_clean for x in ['DN', 'DRN', 'DEBIT']):
            return 'Debit Note'
        if any(x in doc_clean for x in ['AMD', 'REV', 'AMEND']):
            return 'Amendment'
        if taxable < 0 or cgst < 0 or sgst < 0 or igst < 0:
            return 'Credit Note'
        if normalized_doc is None:
            return 'Unknown'
        return 'Invoice'

    def compute_stripped_invoice(self, val: Any) -> str:
        normalized = self._normalize_invoice_number(val)
        return re.sub(r'[^A-Za-z0-9]', '', normalized or '')

    def analyze_special_cases(
        self,
        reconciled_records: List[Dict[str, Any]],
        raw_pr: List[Dict[str, Any]],
        raw_gstr: List[Dict[str, Any]]
    ) -> Dict[str, Any]:
        duplicates = []
        split_bills = []
        document_types = {}
        amendments = []
        special_routing = []
        eligibility_routing = []

        seen_gstin_invoice: Dict[Tuple, List[str]] = {}
        seen_invoice_only: Dict[str, List[str]] = {}

        all_records = []
        for item in reconciled_records:
            rec = item.get('record_details') or {}
            if not isinstance(rec, dict):
                rec = {}
            src_type = item.get('source_type', 'PR')
            metadata = rec.get('_metadata') or {}
            if not isinstance(metadata, dict):
                metadata = {}
            internal_id = metadata.get('internal_id', str(len(all_records)))

            taxable = self._decimal_value(rec.get('taxable_value'))
            cgst = self._decimal_value(rec.get('cgst'))
            sgst = self._decimal_value(rec.get('sgst'))
            igst = self._decimal_value(rec.get('igst'))
            invalid_monetary_fields = [
                field for field in ('taxable_value', 'cgst', 'sgst', 'igst')
                if self._invalid_decimal(rec.get(field))
            ]

            gstin = None if self._is_missing_value(rec.get('gstin')) else rec.get('gstin')
            inv_num = self._safe_invoice_text(rec.get('invoice_number'))
            norm_inv = self.compute_stripped_invoice(inv_num) if inv_num else None
            dt = None if self._is_missing_value(rec.get('invoice_date')) else rec.get('invoice_date')

            doc_type = self.detect_document_type(inv_num, taxable, cgst, sgst, igst)
            document_types[internal_id] = doc_type

            all_records.append({
                'internal_id': internal_id,
                'source_type': src_type,
                'gstin': gstin,
                'original_invoice_number': inv_num,
                'normalized_invoice_number': norm_inv,
                'document_date': dt,
                'taxable_value': taxable,
                'cgst': cgst,
                'sgst': sgst,
                'igst': igst,
                'doc_type': doc_type,
                'invalid_monetary_fields': invalid_monetary_fields,
                'record': rec
            })

        for r in all_records:
            iid = r['internal_id']
            if not r['normalized_invoice_number'] or self._is_missing_value(r['gstin']):
                continue
            k_gstin_inv = (r['gstin'], r['normalized_invoice_number'])
            k_inv = r['normalized_invoice_number']

            seen_gstin_invoice.setdefault(k_gstin_inv, []).append(iid)
            if k_inv:
                seen_invoice_only.setdefault(k_inv, []).append(iid)

        records_by_id = {record['internal_id']: record for record in all_records}
        detected_dup_pairs = set()
        def add_duplicate(src, cand, reason, classification):
            pair = tuple(sorted([src, cand]))
            if pair in detected_dup_pairs:
                return
            detected_dup_pairs.add(pair)

            r_src = records_by_id[src]
            r_cand = records_by_id[cand]

            duplicates.append({
                'source_row_id': src,
                'candidate_row_id': cand,
                'gstin': r_src['gstin'],
                'original_invoice_number': r_src['original_invoice_number'],
                'normalized_invoice_number': r_src['normalized_invoice_number'],
                'document_date': r_src['document_date'],
                'monetary_values': {
                    'taxable_value': str(r_src['taxable_value']),
                    'cgst': str(r_src['cgst']),
                    'sgst': str(r_src['sgst']),
                    'igst': str(r_src['igst'])
                },
                'similarity_reason': reason,
                'duplicate_classification': classification,
                'review_status': 'NEEDS_REVIEW'
            })

        for (gstin, norm_inv), ids in seen_gstin_invoice.items():
            if len(ids) > 1:
                for i in range(len(ids)):
                    for j in range(i+1, len(ids)):
                        r1 = records_by_id[ids[i]]
                        r2 = records_by_id[ids[j]]
                        
                        # 1. Exact Duplicate (All fields including Date match exactly)
                        if r1['original_invoice_number'] == r2['original_invoice_number'] and r1['document_date'] == r2['document_date'] and r1['taxable_value'] == r2['taxable_value']:
                            add_duplicate(ids[i], ids[j], "Identical parameters across row data points", "EXACT_DUPLICATE")
                        # 2. Normalized Duplicate (Matched normalized values and taxable value, but punctuation/formatting might differ)
                        elif r1['taxable_value'] == r2['taxable_value'] and r1['document_date'] == r2['document_date']:
                            add_duplicate(ids[i], ids[j], "Matched normalize identifiers and values", "NORMALIZED_DUPLICATE")
                        # 3. Near Duplicate / Duplicate GSTIN Invoice (Same invoice number & supplier, but date/monetary values differ)
                        else:
                            add_duplicate(ids[i], ids[j], f"Same GSTIN and normalized invoice pattern ({norm_inv}) but differences in date or tax valuation", "DUPLICATE_GSTIN_INVOICE")

        for inv, ids in seen_invoice_only.items():
            if len(ids) > 1:
                for i in range(len(ids)):
                    for j in range(i+1, len(ids)):
                        r1 = records_by_id[ids[i]]
                        r2 = records_by_id[ids[j]]
                        if r1['gstin'] != r2['gstin']:
                            add_duplicate(ids[i], ids[j], f"Replicated invoice identifier across different suppliers", "DUPLICATE_INVOICE_NUMBER")

        # 2. SPLIT-BILL DETECTION
        by_gstin_date: Dict[Tuple, List[Dict[str, Any]]] = {}
        for r in all_records:
            by_gstin_date.setdefault((r['gstin'], r['document_date']), []).append(r)

        for (gstin, dt), rows in by_gstin_date.items():
            if len(rows) < 2:
                continue
            for r_large in rows:
                large_amt = r_large['taxable_value']
                if large_amt <= 0:
                    continue
                other_rows = [x for x in rows if x['internal_id'] != r_large['internal_id']]
                candidates = [
                    row for row in other_rows
                    if Decimal('0') < row['taxable_value'] < large_amt
                ]
                candidate_order = {
                    row['internal_id']: index for index, row in enumerate(candidates)
                }
                candidates_by_amount = {}
                for row in candidates:
                    candidates_by_amount.setdefault(row['taxable_value'], []).append(row)
                for index, first in enumerate(candidates):
                    target = large_amt - first['taxable_value']
                    for second in candidates_by_amount.get(target, []):
                        if candidate_order[second['internal_id']] <= index:
                            continue
                        split_bills.append({
                            'aggregate_row_id': r_large['internal_id'],
                            'split_row_ids': [first['internal_id'], second['internal_id']],
                            'gstin': gstin,
                            'aggregate_amount': str(large_amt),
                            'split_amounts': [str(first['taxable_value']), str(second['taxable_value'])],
                            'review_status': 'NEEDS_REVIEW'
                        })

        # 3. AMENDMENTS DETECTION
        for r in all_records:
            doc_clean = self._normalize_invoice_number(r['original_invoice_number']) or ''
            if not doc_clean:
                continue
            if any(x in doc_clean for x in ['AMD', 'REV', 'AMEND']):
                base_candidate = re.sub(r'(AMD|REV|AMEND|[-_])', '', doc_clean)
                for orig in all_records:
                    if orig['internal_id'] == r['internal_id']:
                        continue
                    orig_clean = self._normalize_invoice_number(orig['original_invoice_number']) or ''
                    if not orig_clean:
                        continue
                    orig_base = re.sub(r'[-_]', '', orig_clean)
                    if base_candidate in orig_base or orig_base in base_candidate:
                        amendments.append({
                            'original_record_id': orig['internal_id'],
                            'amended_record_id': r['internal_id'],
                            'relationship': 'AMENDED_VERSION_MARKER',
                            'evidence_reason': f"Invoice {r['original_invoice_number']} contains amendment keywords related to original {orig['original_invoice_number']}.",
                            'review_status': 'NEEDS_REVIEW'
                        })

        # 4. SPECIAL CASE ROUTING
        for r in all_records:
            reasons = []
            invoice_number = self._normalize_invoice_number(r['original_invoice_number']) or ''
            if 'RCM' in invoice_number or r['record'].get('rcm_applicable') == 'Y':
                reasons.append('Reverse Charge Mechanism (RCM) marker present')

            if 'IMP' in invoice_number or 'PORT' in invoice_number:
                reasons.append('Import-related transaction indicators found')

            if r['cgst'] > 0 and r['igst'] > 0:
                reasons.append('Unusual tax-head combination (CGST and IGST both present on same line)')

            if self._is_missing_value(r['gstin']) or not invoice_number or self._is_missing_value(r['document_date']):
                reasons.append('Critical elements missing from structural invoice block')

            if r['record'].get('quality_status') == 'NEEDS_REVIEW' or r['record'].get('validation_errors'):
                reasons.append('Prior normalization or validation flags unresolved')
            if r['invalid_monetary_fields']:
                reasons.append(
                    'Missing or invalid monetary fields: ' + ', '.join(r['invalid_monetary_fields'])
                )

            if reasons:
                special_routing.append({
                    'row_id': r['internal_id'],
                    'detected_reasons': reasons,
                    'routing_category': 'SPECIAL_HANDLING_REQUIRED'
                })

        # 5. ELIGIBILITY ROUTING
        for r in all_records:
            routing_category = 'MATCHED_BUT_ELIGIBILITY_NOT_DETERMINED'
            explanation = "Matched data fields validated; eligibility checks pending manual process criteria."

            if (
                r['doc_type'] == 'Unknown'
                or self._is_missing_value(r['gstin'])
                or not r['original_invoice_number']
                or self._is_missing_value(r['document_date'])
                or r['invalid_monetary_fields']
            ):
                routing_category = 'ELIGIBILITY_DATA_INCOMPLETE'
                explanation = "Missing core metadata structures necessary to establish base eligibility rules."
            elif r['record'].get('quality_status') == 'NEEDS_REVIEW':
                routing_category = 'ELIGIBILITY_REVIEW_REQUIRED'
                explanation = "Normalization quality review required to confirm tax eligibility details."
            elif r['cgst'] > 0 and r['igst'] > 0:
                routing_category = 'POTENTIAL_ELIGIBILITY_ISSUE'
                explanation = "Simultaneous CGST/IGST tax heads flagged as structural eligibility exception."
            elif r['doc_type'] in ['Credit Note', 'Debit Note']:
                routing_category = 'HUMAN_REVIEW_REQUIRED'
                explanation = "Requires compliance check for correct period reversal/adjustment rules."

            eligibility_routing.append({
                'row_id': r['internal_id'],
                'gstin': r['gstin'],
                'routing_category': routing_category,
                'explanation': explanation
            })

        return {
            'duplicates': duplicates,
            'split_bills': split_bills,
            'document_types': document_types,
            'amendments': amendments,
            'special_routing': special_routing,
            'eligibility_routing': eligibility_routing
        }
