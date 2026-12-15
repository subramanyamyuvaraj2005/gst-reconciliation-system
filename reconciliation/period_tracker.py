import re
from datetime import datetime
from typing import Dict, List, Any, Optional

class PeriodTracker:
    def __init__(self, current_filing_period: str = '2023-10', config: Optional[Dict[str, Any]] = None):
        self.current_filing_period = current_filing_period
        self.config = config or {}
        self.compliance_cutoff_months = int(self.config.get('compliance_cutoff_months', 18))

    def parse_year_month(self, date_str: str) -> Optional[tuple]:
        if not date_str:
            return None
        m = re.match(r'^(\d{4})[-/]\??(\d{2})', date_str.strip())
        if m:
            year, month = int(m.group(1)), int(m.group(2))
            if 1 <= month <= 12:
                return year, month
        return None

    def compute_month_diff(self, p1: str, p2: str) -> int:
        t1 = self.parse_year_month(p1)
        t2 = self.parse_year_month(p2)
        if not t1 or not t2:
            return 0
        return (t1[0] - t2[0]) * 12 + (t1[1] - t2[1])

    def determine_timing_status(self, pr_date: str, gstr_period: str) -> Dict[str, Any]:
        t_pr = self.parse_year_month(pr_date)
        t_gstr = self.parse_year_month(gstr_period)

        if not t_pr or not t_gstr:
            return {
                'is_timing_mismatch': False,
                'aging_months': 0,
                'carry_forward_required': False,
                'compliance_risk': 'UNKNOWN_DATES'
            }

        pr_period_str = f"{t_pr[0]:04d}-{t_pr[1]:02d}"
        diff = self.compute_month_diff(gstr_period, pr_period_str)

        is_mismatch = diff != 0
        cf_required = diff > 0
        
        risk = 'LOW_RISK'
        if diff < 0:
            risk = 'FUTURE_REPORTING_SUPPLIER'
        elif diff > self.compliance_cutoff_months:
            risk = 'EXPIRED_ITC_LIMIT'
        elif diff > 6:
            risk = 'HIGH_AGING_WARN'

        return {
            'is_timing_mismatch': is_mismatch,
            'aging_months': diff,
            'carry_forward_required': cf_required,
            'compliance_risk': risk
        }

    def process_ims_state(self, record_id: str, ims_action: Optional[str]) -> Dict[str, Any]:
        action = (ims_action or 'PENDING').upper().strip()
        if action not in ['ACCEPT', 'REJECT', 'PENDING']:
            action = 'PENDING'

        is_actionable = action == 'PENDING'
        
        gstr3b_status = 'BLOCKED'
        if action == 'ACCEPT':
            gstr3b_status = 'ELIGIBLE_CLAIM'
        elif action == 'REJECT':
            gstr3b_status = 'REVERSAL_REQUIRED'
        else:
            gstr3b_status = 'CARRY_FORWARD_PENDING'

        return {
            'record_id': record_id,
            'ims_action_taken': action,
            'is_actionable': is_actionable,
            'gstr3b_eligibility': gstr3b_status
        }
