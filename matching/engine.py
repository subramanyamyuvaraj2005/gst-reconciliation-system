import re
from decimal import Decimal
from datetime import datetime
from typing import Dict, List, Any, Optional, Tuple, Set
try:
    from gst_reconciliation_system.normalization.cleaner import GSTNormalizer
except ModuleNotFoundError:
    from normalization.cleaner import GSTNormalizer

class MatchingEngine:
    def __init__(self, config: Optional[Dict[str, Any]] = None):
        self.config = config or {}
        self.version = self.config.get('version', '1.0.0')
        self.value_tolerance = Decimal(str(self.config.get('value_tolerance', '1.00')))
        self.tax_tolerance = Decimal(str(self.config.get('tax_tolerance', '0.50')))
        self.date_tolerance_days = int(self.config.get('date_tolerance_days', 30))

    def get_tolerance_info(self) -> Dict[str, Any]:
        return {
            'version': self.version,
            'value_tolerance': str(self.value_tolerance),
            'tax_tolerance': str(self.tax_tolerance),
            'date_tolerance_days': self.date_tolerance_days
        }

    def match_records(
        self, pr_records: List[Dict[str, Any]], gstr_records: List[Dict[str, Any]]
    ) -> Dict[str, Any]:
        matched_pairs = []
        unmatched_pr = []
        unmatched_gstr = []

        matched_pr_ids = set()
        matched_gstr_ids = set()

        pr_by_id = {r['_metadata']['internal_id']: r for r in pr_records}
        gstr_by_id = {r['_metadata']['internal_id']: r for r in gstr_records}
        gstr_by_exact_key = {}
        gstr_by_normalized_key = {}
        for gid, record in gstr_by_id.items():
            exact_key = (record.get('gstin'), record.get('invoice_number'))
            normalized_key = (
                record.get('gstin'),
                GSTNormalizer.compute_stripped_invoice(record.get('invoice_number', '') or ''),
            )
            gstr_by_exact_key.setdefault(exact_key, []).append(gid)
            gstr_by_normalized_key.setdefault(normalized_key, []).append(gid)

        # Pre-route validation blocked
        for pid, r in pr_by_id.items():
            if len(r.get('validation_errors', [])) > 0:
                unmatched_pr.append({
                    'record': r,
                    'match_status': 'DATA_QUALITY_BLOCKED',
                    'explanation': 'Row blocked due to validation errors.'
                })
                matched_pr_ids.add(pid)

        for gid, r in gstr_by_id.items():
            if len(r.get('validation_errors', [])) > 0:
                unmatched_gstr.append({
                    'record': r,
                    'match_status': 'DATA_QUALITY_BLOCKED',
                    'explanation': 'Row blocked due to validation errors.'
                })
                matched_gstr_ids.add(gid)

        # First Pass: Exact Match Identification (Strict grouping check)
        for pid, pr in pr_by_id.items():
            if pid in matched_pr_ids:
                continue

            exact_candidates = []
            candidate_ids = gstr_by_exact_key.get((pr.get('gstin'), pr.get('invoice_number')), [])
            for gid in candidate_ids:
                gstr = gstr_by_id[gid]
                if gid in matched_gstr_ids:
                    continue

                tax_heads_incompatible = False
                if (pr.get('igst', Decimal('0')) > 0 and gstr.get('cgst', Decimal('0')) > 0) or                    (gstr.get('igst', Decimal('0')) > 0 and pr.get('cgst', Decimal('0')) > 0):
                    tax_heads_incompatible = True

                taxable_diff = abs(Decimal(str(pr.get('taxable_value') or '0')) - Decimal(str(gstr.get('taxable_value') or '0')))
                cgst_diff = abs(Decimal(str(pr.get('cgst') or '0')) - Decimal(str(gstr.get('cgst') or '0')))
                sgst_diff = abs(Decimal(str(pr.get('sgst') or '0')) - Decimal(str(gstr.get('sgst') or '0')))
                igst_diff = abs(Decimal(str(pr.get('igst') or '0')) - Decimal(str(gstr.get('igst') or '0')))

                date_diff_days = 0
                if pr.get('invoice_date') and gstr.get('invoice_date'):
                    dt_pr = datetime.strptime(pr['invoice_date'], '%Y-%m-%d')
                    dt_gstr = datetime.strptime(gstr['invoice_date'], '%Y-%m-%d')
                    date_diff_days = abs((dt_pr - dt_gstr).days)

                if date_diff_days == 0 and taxable_diff == 0 and cgst_diff == 0 and sgst_diff == 0 and igst_diff == 0 and not tax_heads_incompatible:
                    exact_candidates.append(gid)

            if len(exact_candidates) == 1:
                best_cand = exact_candidates[0]
                matched_pr_ids.add(pid)
                matched_gstr_ids.add(best_cand)
                matched_pairs.append({
                    'pr_record': pr,
                    'gstr_record': gstr_by_id[best_cand],
                    'match_status': 'EXACT_MATCH',
                    'explanation': 'Exact match found.',
                    'details': {
                        'match_status': 'EXACT_MATCH',
                        'explanation': 'Exact match found.',
                        'matched_fields': ['gstin', 'invoice_number', 'invoice_date', 'taxable_value', 'cgst', 'sgst', 'igst'],
                        'unmatched_fields': [],
                        'tolerance_used': self.get_tolerance_info(),
                        'variance': {'taxable_value': '0', 'date_days': 0}
                    }
                })
            elif len(exact_candidates) > 1:
                unmatched_pr.append({
                    'record': pr,
                    'match_status': 'AMBIGUOUS_MATCH',
                    'explanation': f'Multiple exact GSTR candidates detected: {exact_candidates}'
                })
                matched_pr_ids.add(pid)

        # Second Pass: Normalized / Fuzzy / Tolerance Matches
        for pid, pr in pr_by_id.items():
            if pid in matched_pr_ids:
                continue

            candidates = []
            normalized_key = (
                pr.get('gstin'),
                GSTNormalizer.compute_stripped_invoice(pr.get('invoice_number', '') or ''),
            )
            candidate_ids = gstr_by_normalized_key.get(normalized_key, [])
            for gid in candidate_ids:
                gstr = gstr_by_id[gid]
                if gid in matched_gstr_ids:
                    continue

                stripped_pr = GSTNormalizer.compute_stripped_invoice(pr.get('invoice_number', ''))
                stripped_gstr = GSTNormalizer.compute_stripped_invoice(gstr.get('invoice_number', ''))
                normalized_invoice_match = (stripped_pr == stripped_gstr)

                if not normalized_invoice_match:
                    continue

                tax_heads_incompatible = False
                if (pr.get('igst', Decimal('0')) > 0 and gstr.get('cgst', Decimal('0')) > 0) or                    (gstr.get('igst', Decimal('0')) > 0 and pr.get('cgst', Decimal('0')) > 0):
                    tax_heads_incompatible = True

                taxable_diff = abs(Decimal(str(pr.get('taxable_value') or '0')) - Decimal(str(gstr.get('taxable_value') or '0')))
                cgst_diff = abs(Decimal(str(pr.get('cgst') or '0')) - Decimal(str(gstr.get('cgst') or '0')))
                sgst_diff = abs(Decimal(str(pr.get('sgst') or '0')) - Decimal(str(gstr.get('sgst') or '0')))
                igst_diff = abs(Decimal(str(pr.get('igst') or '0')) - Decimal(str(gstr.get('igst') or '0')))

                date_diff_days = None
                if pr.get('invoice_date') and gstr.get('invoice_date'):
                    dt_pr = datetime.strptime(pr['invoice_date'], '%Y-%m-%d')
                    dt_gstr = datetime.strptime(gstr['invoice_date'], '%Y-%m-%d')
                    date_diff_days = abs((dt_pr - dt_gstr).days)

                unmatched_fields = []
                if pr.get('invoice_number') != gstr.get('invoice_number'):
                    unmatched_fields.append('original_invoice_number')
                if date_diff_days != 0:
                    unmatched_fields.append('invoice_date')
                if taxable_diff != 0:
                    unmatched_fields.append('taxable_value')
                if cgst_diff != 0 or sgst_diff != 0 or igst_diff != 0:
                    unmatched_fields.append('taxes')
                if tax_heads_incompatible:
                    unmatched_fields.append('tax_head_compatibility')

                if tax_heads_incompatible:
                    match_status = 'PARTIAL_MATCH'
                    explanation = "Tax heads are structurally incompatible (IGST mapped to CGST/SGST or vice versa)."
                elif date_diff_days is not None and date_diff_days > 0 and date_diff_days <= self.date_tolerance_days and taxable_diff == 0 and cgst_diff == 0 and sgst_diff == 0 and igst_diff == 0:
                    match_status = 'TIMING_MATCH'
                    explanation = f"Timing mismatch of {date_diff_days} days."
                elif taxable_diff <= self.value_tolerance and cgst_diff <= self.tax_tolerance and sgst_diff <= self.tax_tolerance and igst_diff <= self.tax_tolerance:
                    if taxable_diff > 0 or cgst_diff > 0 or sgst_diff > 0 or igst_diff > 0:
                        match_status = 'TOLERANCE_MATCH'
                        explanation = "Values match within explicit parameters."
                    else:
                        match_status = 'NORMALIZED_MATCH'
                        explanation = "Normalized invoice numbers match."
                else:
                    match_status = 'PARTIAL_MATCH'
                    explanation = "Exceeds standard tolerances."

                candidates.append({
                    'gid': gid,
                    'match_status': match_status,
                    'explanation': explanation,
                    'matched_fields': [f for f in ['gstin', 'invoice_number', 'invoice_date', 'taxable_value', 'cgst', 'sgst', 'igst'] if f not in unmatched_fields],
                    'unmatched_fields': unmatched_fields,
                    'tolerance_used': self.get_tolerance_info(),
                    'variance': {'taxable_value': str(taxable_diff), 'date_days': date_diff_days}
                })

            if len(candidates) == 1:
                cand = candidates[0]
                gid = cand['gid']
                matched_pr_ids.add(pid)
                matched_gstr_ids.add(gid)
                matched_pairs.append({
                    'pr_record': pr,
                    'gstr_record': gstr_by_id[gid],
                    'match_status': cand['match_status'],
                    'explanation': cand['explanation'],
                    'details': cand
                })
            elif len(candidates) > 1:
                unmatched_pr.append({
                    'record': pr,
                    'match_status': 'AMBIGUOUS_MATCH',
                    'explanation': f"Multiple potential GSTR-2B candidates detected: {[c['gid'] for c in candidates]}"
                })
                matched_pr_ids.add(pid)

        # Unmatched remaining collection
        for pid, pr in pr_by_id.items():
            if pid not in matched_pr_ids:
                unmatched_pr.append({
                    'record': pr,
                    'match_status': 'NO_MATCH',
                    'explanation': 'No corresponding GSTR-2B record found.'
                })

        for gid, gstr in gstr_by_id.items():
            if gid not in matched_gstr_ids:
                unmatched_gstr.append({
                    'record': gstr,
                    'match_status': 'NO_MATCH',
                    'explanation': 'No corresponding PR record found.'
                })

        return {
            'matches': matched_pairs,
            'unmatched_pr': unmatched_pr,
            'unmatched_gstr': unmatched_gstr,
            'summary': {
                'total_pr_processed': len(pr_records),
                'total_gstr_processed': len(gstr_records),
                'matched_count': len(matched_pairs),
                'unmatched_pr_count': len(unmatched_pr),
                'unmatched_gstr_count': len(unmatched_gstr)
            }
        }
