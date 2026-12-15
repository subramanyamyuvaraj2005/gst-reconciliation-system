import unittest
from decimal import Decimal
try:
    from gst_reconciliation_system.reconciliation.period_tracker import PeriodTracker
except ModuleNotFoundError:
    from reconciliation.period_tracker import PeriodTracker

class TestPeriodTrackerAndExplainer(unittest.TestCase):
    def setUp(self):
        self.tracker = PeriodTracker(current_filing_period='2023-10')

    def test_timing_status_evaluation(self):
        # A. Clean same period
        res = self.tracker.determine_timing_status('2023-10-05', '2023-10')
        self.assertFalse(res['is_timing_mismatch'])
        self.assertEqual(res['aging_months'], 0)

        # B. Future billing (supplier reported later - timing difference)
        res2 = self.tracker.determine_timing_status('2023-08-15', '2023-10')
        self.assertTrue(res2['is_timing_mismatch'])
        self.assertEqual(res2['aging_months'], 2)
        self.assertTrue(res2['carry_forward_required'])
        self.assertEqual(res2['compliance_risk'], 'LOW_RISK')

        # C. Expired ITC Window (> 18 months)
        res3 = self.tracker.determine_timing_status('2022-01-01', '2023-10')
        self.assertEqual(res3['compliance_risk'], 'EXPIRED_ITC_LIMIT')

    def test_ims_states(self):
        # Acceptance scenario
        action = self.tracker.process_ims_state('R1', 'ACCEPT')
        self.assertEqual(action['gstr3b_eligibility'], 'ELIGIBLE_CLAIM')
        self.assertFalse(action['is_actionable'])

        # Keep pending scenario
        action2 = self.tracker.process_ims_state('R2', 'PENDING')
        self.assertEqual(action2['gstr3b_eligibility'], 'CARRY_FORWARD_PENDING')
        self.assertTrue(action2['is_actionable'])

if __name__ == '__main__':
    unittest.main()