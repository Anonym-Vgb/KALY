"""Offline regression tests for visible owner supervision of live calls."""
import re
import sqlite3
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / 'app.py').read_text(encoding='utf-8')
TEMPLATE = (ROOT / 'templates' / 'owner_live_surveillance.html').read_text(encoding='utf-8')
BASE = (ROOT / 'templates' / '_live_call_panel.html').read_text(encoding='utf-8')


def make_schema():
    scripts = re.findall(r"conn\.executescript\(\s*(['\"]{3})(.*?)\1\s*\)", SOURCE, re.S)
    if len(scripts) < 8:
        raise AssertionError(f'Expected schema scripts, found {len(scripts)}')
    conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys=ON')
    for _, script in scripts:
        conn.executescript(script)
    return conn


class OwnerLiveSupervisionTests(unittest.TestCase):
    def setUp(self):
        self.conn = make_schema()
        stamp = '2026-10-22T06:00:00+00:00'
        for username, display_name, role in [
            ('owner_test', 'Owner Test', 'owner'),
            ('student_test', 'Student Test', 'learner'),
            ('tutor_test', 'Tutor Test', 'teacher'),
        ]:
            self.conn.execute(
                """INSERT INTO users(username,display_name,password_hash,requested_role,role,status,created_at,approved_at)
                   VALUES(?,?,?,?,?,'approved',?,?)""",
                (username, display_name, 'test-hash', role, role, stamp, stamp),
            )
        self.ids = {r['username']: r['id'] for r in self.conn.execute('SELECT id,username FROM users')}
        self.call_id = self.conn.execute(
            """INSERT INTO live_calls(context_type,context_id,context_key,initiator_id,media_mode,status,created_at,started_at,ended_at,duration_seconds)
               VALUES('tutor_session',1,'tutor_session:1',?,'video','active',?,?,'',0)""",
            (self.ids['student_test'], stamp, stamp),
        ).lastrowid
        for username in ('student_test', 'tutor_test'):
            uid = self.ids[username]
            self.conn.execute(
                """INSERT INTO live_call_participants(call_id,user_id,status,invited_at,responded_at,joined_at,last_seen_at,left_at,duration_seconds)
                   VALUES(?,?,'joined',?,?,?,?,'',0)""",
                (self.call_id, uid, stamp, stamp, stamp, stamp),
            )
        self.conn.commit()

    def tearDown(self):
        self.conn.close()

    def test_supervision_log_table_exists_and_is_auditable(self):
        columns = {r['name'] for r in self.conn.execute('PRAGMA table_info(live_call_supervision)')}
        self.assertTrue({'call_id', 'supervisor_id', 'status', 'reason', 'joined_at', 'ended_at'} <= columns)
        self.conn.execute(
            "INSERT INTO live_call_supervision(call_id,supervisor_id,status,reason,joined_at,ended_at) VALUES(?,?,'active','Contrôle qualité','2026-10-22T06:01:00+00:00','')",
            (self.call_id, self.ids['owner_test']),
        )
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM live_call_supervision WHERE status='active'").fetchone()[0], 1)

    def test_owner_supervisor_does_not_keep_call_alive_alone(self):
        stamp = '2026-10-22T06:01:00+00:00'
        owner_id = self.ids['owner_test']
        self.conn.execute(
            """INSERT INTO live_call_participants(call_id,user_id,status,invited_at,responded_at,joined_at,last_seen_at,left_at,duration_seconds)
               VALUES(?,?,'joined',?,?,?,?,'',0)""",
            (self.call_id, owner_id, stamp, stamp, stamp, stamp),
        )
        self.conn.execute(
            "INSERT INTO live_call_supervision(call_id,supervisor_id,status,reason,joined_at,ended_at) VALUES(?,?,'active','Contrôle qualité',?,'')",
            (self.call_id, owner_id, stamp),
        )
        self.conn.execute("UPDATE live_call_participants SET status='left' WHERE call_id=? AND user_id IN (?,?)", (self.call_id, self.ids['student_test'], self.ids['tutor_test']))
        active_users = self.conn.execute(
            """SELECT COUNT(*) FROM live_call_participants p WHERE p.call_id=? AND p.status='joined'
               AND NOT EXISTS (SELECT 1 FROM live_call_supervision s WHERE s.call_id=p.call_id AND s.supervisor_id=p.user_id AND s.status='active')""",
            (self.call_id,),
        ).fetchone()[0]
        self.assertEqual(active_users, 0)

    def test_web_page_discloses_supervision_and_no_recording(self):
        self.assertIn('Supervision transparente et sans enregistrement', TEMPLATE)
        self.assertIn('le site n’enregistre ni le son ni la vidéo', TEMPLATE.lower())
        self.assertIn('Sa présence apparaît dans la liste des participants', TEMPLATE)
        self.assertIn('le propriétaire peut rejoindre explicitement', BASE.lower())

    def test_owner_routes_and_audit_events_are_registered_in_source(self):
        for marker in [
            "@app.route('/owner/surveillance')",
            "@app.route('/api/owner/surveillance/calls')",
            "@app.route('/api/owner/surveillance/calls/<int:call_id>/join', methods=['POST'])",
            "@app.route('/api/owner/surveillance/calls/<int:call_id>/leave', methods=['POST'])",
            "owner_call_supervision_started",
            "owner_call_supervision_ended",
        ]:
            self.assertIn(marker, SOURCE)


if __name__ == '__main__':
    unittest.main()
