"""Regression tests for database-write to realtime-event classification."""
import unittest
from database import _live_topic_for_statement


class LiveTopicClassificationTests(unittest.TestCase):
    def test_chat_message_writes_emit_chat(self):
        self.assertEqual(_live_topic_for_statement("INSERT INTO direct_messages(sender_id, recipient_id, message) VALUES (?, ?, ?)"), "chat")
        self.assertEqual(_live_topic_for_statement("UPDATE community_messages SET message=? WHERE id=?"), "chat")

    def test_calls_emit_calls(self):
        self.assertEqual(_live_topic_for_statement("INSERT INTO live_call_sessions(id) VALUES (?)"), "calls")
        self.assertEqual(_live_topic_for_statement("UPDATE live_call_signals SET payload=? WHERE id=?"), "calls")

    def test_call_participant_heartbeat_is_silent_but_state_changes_broadcast(self):
        # Heartbeats are frequent; broadcasting them would make every browser
        # poll again and create an event/signalling feedback loop.
        self.assertIsNone(_live_topic_for_statement(
            "UPDATE live_call_participants SET last_seen_at=? WHERE call_id=? AND user_id=?"
        ))
        self.assertEqual(_live_topic_for_statement(
            "UPDATE live_call_participants SET status='left', left_at=? WHERE call_id=? AND user_id=?"
        ), "calls")

    def test_commerce_and_tutoring_are_separated(self):
        self.assertEqual(_live_topic_for_statement("INSERT INTO tutor_payouts(user_id, amount) VALUES (?, ?)"), "commerce")
        self.assertEqual(_live_topic_for_statement("UPDATE tutor_sessions SET status=? WHERE id=?"), "tutoring")
        self.assertEqual(_live_topic_for_statement("INSERT INTO tutor_monthly_offers(user_id) VALUES (?)"), "tutoring")

    def test_learning_and_competitions_are_classified(self):
        self.assertEqual(_live_topic_for_statement("UPDATE courses SET title=? WHERE id=?"), "learning")
        self.assertEqual(_live_topic_for_statement("INSERT INTO competition_entries(duel_id, user_id) VALUES (?, ?)"), "competitions")

    def test_high_frequency_settings_and_auth_are_suppressed(self):
        self.assertIsNone(_live_topic_for_statement("UPDATE auth_sessions SET last_activity_at=? WHERE user_id=?"))
        self.assertIsNone(_live_topic_for_statement("UPDATE app_settings SET value=? WHERE key=?"))

    def test_unknown_mutations_emit_generic_site_topic(self):
        self.assertEqual(_live_topic_for_statement("INSERT INTO custom_module_table(id) VALUES (?)"), "site")
        self.assertEqual(_live_topic_for_statement("DELETE FROM custom_module_table WHERE id=?"), "site")

    def test_reads_and_non_statements_emit_no_topic(self):
        self.assertIsNone(_live_topic_for_statement("SELECT * FROM users"))
        self.assertIsNone(_live_topic_for_statement(""))


    def test_trusted_tutor_changes_emit_account_topic(self):
        self.assertEqual(_live_topic_for_statement('INSERT INTO trusted_tutors(tutor_id, active) VALUES(?, ?)'), 'accounts')
        self.assertEqual(_live_topic_for_statement('UPDATE trusted_tutors SET active=0 WHERE tutor_id=?'), 'accounts')


if __name__ == "__main__":
    unittest.main()

