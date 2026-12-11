"""Regression checks for automatic session end and owner cancellation UI/routes."""
import unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
APP=(ROOT/'app.py').read_text(encoding='utf-8')
TUTOR=(ROOT/'templates'/'tutor_sessions.html').read_text(encoding='utf-8')
OWNER=(ROOT/'templates'/'owner_commerce.html').read_text(encoding='utf-8')
class SessionAutoEndOwnerCancelTests(unittest.TestCase):
    def test_deadline_transitions_session_automatically(self):
        self.assertIn("SET status='awaiting_confirmation',pedagogical_stage='assessment'", APP)
        self.assertIn("def scheduled_tutor_session_lifecycle()", APP)
        self.assertIn("confirmation_requested_at", APP)
        self.assertIn("tutor-session-auto-ended:", APP)
    def test_manual_finish_button_removed(self):
        self.assertNotIn('value="end">✓ Je termine et quitte le salon', TUTOR)
        self.assertIn('Fin automatique du créneau', APP)
    def test_owner_can_cancel_and_refund_all_open_sessions(self):
        self.assertIn("decision not in ('cancel_session','pay_tutor','partial_payout','refund_student')", APP)
        self.assertIn("decision=='cancel_session'", APP)
        self.assertIn("status='cancelled'", APP)
        self.assertIn('Annuler la séance + remboursement intégral', OWNER)
        self.assertIn('ont été rendus à l’élève', APP)
    def test_decisions_visible_for_all_open_statuses(self):
        self.assertIn("s.status in ['requested','in_progress','awaiting_confirmation','disputed']", OWNER)
        for value in ('partial_payout','pay_tutor','refund_student','cancel_session'):
            self.assertIn(f'value="{value}"', OWNER)
    def test_timer_does_not_reload_forever_after_deadline(self):
        self.assertIn("stage==='live' && left<=0", TUTOR)
if __name__=='__main__': unittest.main()
