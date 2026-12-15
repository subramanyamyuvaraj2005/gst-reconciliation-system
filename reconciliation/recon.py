import uuid
from decimal import Decimal, InvalidOperation
from datetime import datetime
from typing import Dict, List, Any, Optional, Set

class ReconEngine:
    def __init__(self, version: str = "1.0.0", config: Optional[Dict[str, Any]] = None):
        self.version = version
        self.config = config or {}

    def reconcile(self, pr_normalized: List[Dict[str, Any]], gstr_normalized: List[Dict[str, Any]], matching_results: Dict[str, Any]) -> Dict[str, Any]:
        run_id = str(uuid.uuid4())
        timestamp = datetime.now().isoformat()

        # --- 1. INITIAL SUMS & COUNTS FOR INVARIANTS (Input State) ---
        input_pr_count = len(pr_normalized)
        input_gstr_count = len(gstr_normalized)

        def sum_tax_heads(records: List[Dict[str, Any]]) -> Dict[str, Decimal]:
            sums = {'taxable_value': Decimal('0'), 'cgst': Decimal('0'), 'sgst': Decimal('0'), 'igst': Decimal('0')}
            for r in records:
                for k in sums.keys():
                    v = r.get(k)
                    if v is not None:
                        sums[k] += Decimal(str(v))
            return sums

        pr_input_totals = sum_tax_heads(pr_normalized)
        gstr_input_totals = sum_tax_heads(gstr_normalized)

        reconciled_records = []
        pr_reconciled_ids = set()
        gstr_reconciled_ids = set()

        # Helper for unique validation checking
        def validate_uniqueness(id_val: str, tracking_set: Set[str], source: str):
            if id_val in tracking_set:
                raise ValueError(f"INTERNAL_MATH_TIE_OUT_FAILURE: Duplicate primary assignment detected for {source} ID: {id_val}")
            tracking_set.add(id_val)

        # Group matching items for structured processing
        matched_by_pr = {}
        matched_by_gstr = {}
        for match in matching_results.get('matches', []):
            pid = match['pr_record']['_metadata']['internal_id']
            gid = match['gstr_record']['_metadata']['internal_id']
            matched_by_pr[pid] = match
            matched_by_gstr[gid] = match

        unmatched_pr_by_id = {r['record']['_metadata']['internal_id']: r for r in matching_results.get('unmatched_pr', [])}
        unmatched_gstr_by_id = {r['record']['_metadata']['internal_id']: r for r in matching_results.get('unmatched_gstr', [])}

        # --- 2. VALIDATE THAT MATCHING RESULTS ACCOUNT FOR EVERY SINGLE INPUT RECORD ---
        # Total records accounted for in matching must match inputs
        for pr in pr_normalized:
            pid = pr['_metadata']['internal_id']
            if pid not in matched_by_pr and pid not in unmatched_pr_by_id:
                raise ValueError(f"INTERNAL_MATH_TIE_OUT_FAILURE: Input PR record {pid} is unaccounted for in matching results.")

        for gstr in gstr_normalized:
            gid = gstr['_metadata']['internal_id']
            if gid not in matched_by_gstr and gid not in unmatched_gstr_by_id:
                raise ValueError(f"INTERNAL_MATH_TIE_OUT_FAILURE: Input GSTR record {gid} is unaccounted for in matching results.")

        # --- 3. PROCESS PURCHASE REGISTER (PR) RECORDS ---
        for pr in pr_normalized:
            pid = pr['_metadata']['internal_id']
            matched_row_id = None
            primary_bucket = "NO_MATCH"
            secondary_flags = []
            matching_classification = None
            reason = "No matching record found in GSTR-2B."
            variance = {'taxable_value': Decimal('0'), 'cgst': Decimal('0'), 'sgst': Decimal('0'), 'igst': Decimal('0')}
            timing_info = None
            review_required = True

            # Check matching outcomes
            if pid in matched_by_pr:
                match = matched_by_pr[pid]
                gstr = match['gstr_record']
                matched_row_id = gstr['_metadata']['internal_id']
                matching_classification = match['match_status']

                # Compute precise variances
                for k in variance.keys():
                    pr_val = Decimal(str(pr.get(k) or '0'))
                    gstr_val = Decimal(str(gstr.get(k) or '0'))
                    variance[k] = pr_val - gstr_val

                if pr.get('invoice_date') and gstr.get('invoice_date'):
                    dt_pr = datetime.strptime(pr['invoice_date'], '%Y-%m-%d')
                    dt_gstr = datetime.strptime(gstr['invoice_date'], '%Y-%m-%d')
                    days_diff = (dt_pr - dt_gstr).days
                    timing_info = {'days_difference': days_diff}

                if matching_classification == 'EXACT_MATCH':
                    primary_bucket = 'MATCHED'
                    reason = 'Exact match found in GSTR-2B.'
                    review_required = False
                elif matching_classification == 'NORMALIZED_MATCH':
                    primary_bucket = 'MATCHED'
                    secondary_flags.append('NORMALIZED_INVOICE_FORMAT')
                    reason = 'Matched with normalized invoice format differences.'
                    review_required = False
                elif matching_classification == 'TOLERANCE_MATCH':
                    primary_bucket = 'MATCHED_WITH_VARIANCE'
                    reason = 'Matched within standard monetary tolerances.'
                    review_required = True
                elif matching_classification == 'TIMING_MATCH':
                    primary_bucket = 'TIMING_DIFFERENCE'
                    reason = 'Valid invoice matched but carries timing differences.'
                    review_required = True
                else:
                    primary_bucket = 'PARTIAL_MATCH'
                    reason = match.get('explanation', 'Matched partially.')
                    review_required = True

            elif pid in unmatched_pr_by_id:
                un_pr = unmatched_pr_by_id[pid]
                matching_classification = un_pr.get('match_status')

                if matching_classification == 'DATA_QUALITY_BLOCKED':
                    primary_bucket = 'DATA_QUALITY_REVIEW'
                    reason = 'Blocked from matching due to missing or critical validation errors.'
                elif matching_classification == 'AMBIGUOUS_MATCH':
                    primary_bucket = 'AMBIGUOUS_MATCH'
                    reason = 'Multiple potential GSTR-2B matches detected; routing to manual ambiguity review.'
                else:
                    primary_bucket = 'NO_MATCH'
                    reason = 'No matching invoice found in GSTR-2B.'

            reconciled_records.append({
                'source_row_id': pid,
                'matched_row_id': matched_row_id,
                'source_type': 'PR',
                'primary_bucket': primary_bucket,
                'secondary_flags': secondary_flags,
                'matching_classification': matching_classification,
                'reason': reason,
                'variances': {k: str(v) for k, v in variance.items()},
                'timing_info': timing_info,
                'review_required': review_required,
                'record_details': pr
            })
            pr_reconciled_ids.add(pid)

        # --- 4. PROCESS GSTR-2B RECORDS (For GSTR-only rows / NO_MATCH) ---
        for gstr in gstr_normalized:
            gid = gstr['_metadata']['internal_id']
            # If GSTR row was matched, it was already handled via the PR side. We only write GSTR-only entries as unmatched.
            if gid in matched_by_gstr:
                gstr_reconciled_ids.add(gid)
                continue

            primary_bucket = "NO_MATCH"
            matching_classification = None
            secondary_flags = []
            reason = "No corresponding PR record found."
            review_required = True

            if gid in unmatched_gstr_by_id:
                un_gstr = unmatched_gstr_by_id[gid]
                matching_classification = un_gstr.get('match_status')
                if matching_classification == 'DATA_QUALITY_BLOCKED':
                    primary_bucket = 'DATA_QUALITY_REVIEW'
                    reason = 'GSTR row blocked due to core validation errors.'
                elif matching_classification == 'AMBIGUOUS_MATCH':
                    primary_bucket = 'AMBIGUOUS_MATCH'
                    reason = 'GSTR row matches multiple candidate PR invoices.'

            reconciled_records.append({
                'source_row_id': gid,
                'matched_row_id': None,
                'source_type': 'GSTR2B',
                'primary_bucket': primary_bucket,
                'secondary_flags': secondary_flags,
                'matching_classification': matching_classification,
                'reason': reason,
                'variances': {k: '0' for k in ['taxable_value', 'cgst', 'sgst', 'igst']},
                'timing_info': None,
                'review_required': review_required,
                'record_details': gstr
            })
            gstr_reconciled_ids.add(gid)

        # --- 5. VERIFY STRICT RECONCILIATION INVARIANTS (Mathematical Tie-out) ---
        # Total records in reconciliation must exactly equal the sum of distinct input IDs
        expected_total_outputs = input_pr_count + (input_gstr_count - len(matched_by_gstr))
        if len(reconciled_records) != expected_total_outputs:
            raise ValueError(f"INTERNAL_MATH_TIE_OUT_FAILURE: Expected {expected_total_outputs} output entries but got {len(reconciled_records)}.")

        # Tax Tie-out calculations
        sum_reconciled_pr_taxable = Decimal('0')
        sum_reconciled_gstr_only_taxable = Decimal('0')
        for item in reconciled_records:
            val = Decimal(str(item['record_details'].get('taxable_value') or '0'))
            if item['source_type'] == 'PR':
                sum_reconciled_pr_taxable += val
            else:
                sum_reconciled_gstr_only_taxable += val

        # Check PR input match
        if sum_reconciled_pr_taxable != pr_input_totals['taxable_value']:
            raise ValueError("INTERNAL_MATH_TIE_OUT_FAILURE: Total PR taxable values mismatch during reconciliation.")

        sum_reconciled_gstr_taxable = Decimal('0')
        for item in reconciled_records:
            if item['source_type'] == 'GSTR2B':
                sum_reconciled_gstr_taxable += Decimal(str(item['record_details'].get('taxable_value') or '0'))
            elif item['matched_row_id'] is not None:
                matched_gstr = matched_by_gstr[item['matched_row_id']]['gstr_record']
                sum_reconciled_gstr_taxable += Decimal(str(matched_gstr.get('taxable_value') or '0'))
        if sum_reconciled_gstr_taxable != gstr_input_totals['taxable_value']:
            raise ValueError("INTERNAL_MATH_TIE_OUT_FAILURE: Total GSTR-2B taxable values mismatch during reconciliation.")

        # Confirm unique routing
        unique_pr_check = set()
        unique_gstr_check = set()
        for item in reconciled_records:
            if item['source_type'] == 'PR':
                validate_uniqueness(item['source_row_id'], unique_pr_check, 'PR')
            else:
                validate_uniqueness(item['source_row_id'], unique_gstr_check, 'GSTR2B')

        # Bucket classification count validation
        bucket_counts = {}
        for item in reconciled_records:
            b = item['primary_bucket']
            bucket_counts[b] = bucket_counts.get(b, 0) + 1

        return {
            'run_metadata': {
                'run_id': run_id,
                'timestamp': timestamp,
                'engine_version': self.version,
                'rules_version': self.config.get('rules_version', '1.0.0')
            },
            'reconciled_records': reconciled_records,
            'summary': {
                'total_reconciled_entries': len(reconciled_records),
                'bucket_distribution': bucket_counts,
                'input_metrics': {
                    'total_pr_rows': input_pr_count,
                    'total_gstr_rows': input_gstr_count
                }
            }
        }
