"""Offline checks for the owner system diagnostic SQL and safe 500 handling."""
import re
import sqlite3
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / 'app.py').read_text(encoding='utf-8')


def make_schema():
    scripts = re.findall(r"conn\.executescript\(\s*(['\"]{3})(.*?)\1\s*\)", SOURCE, re.S)
    if len(scripts) < 8:
        raise AssertionError(f'Expected schema scripts; found {len(scripts)}')
    conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys=ON')
    for _, script in scripts:
        conn.executescript(script)
    # Simulate additive migrations performed by init_db() on a previously created DB.
    migrations = {
        'tutor_sessions': {
            'scheduled_start_at': "TEXT NOT NULL DEFAULT ''",
            'subscription_id': 'INTEGER',
            'pedagogical_stage': "TEXT NOT NULL DEFAULT 'not_started'",
            'lesson_started_at': "TEXT DEFAULT ''",
            'lesson_ends_at': "TEXT DEFAULT ''",
            'student_room_expires_at': "TEXT DEFAULT ''",
        },
        'tutor_workspaces': {'tutor_session_id': 'INTEGER'},
    }
    for table, columns in migrations.items():
        existing = {r['name'] for r in conn.execute(f'PRAGMA table_info({table})')}
        for column, definition in columns.items():
            if column not in existing:
                conn.execute(f'ALTER TABLE {table} ADD COLUMN {column} {definition}')
    conn.commit()
    return conn


class SystemDiagnosticTests(unittest.TestCase):
    def test_all_diagnostic_queries_match_expected_schema(self):
        match = re.search(r"required=\[(.*?)\n    \]\n    for label,sql in required:", SOURCE, re.S)
        self.assertIsNotNone(match, 'Unable to find system diagnostic query list')
        queries = re.findall(r"\('([^']+)','(SELECT .*? LIMIT 0)'\)", match.group(1))
        self.assertGreaterEqual(len(queries), 20)
        conn = make_schema()
        failures = []
        for label, sql in queries:
            try:
                conn.execute(sql).fetchall()
            except sqlite3.Error as exc:
                failures.append((label, sql, str(exc)))
        conn.close()
        self.assertEqual(failures, [])

    def test_error_handler_provides_reference_without_exposing_traceback(self):
        self.assertIn("@app.errorhandler(500)", SOURCE)
        template = (ROOT / 'templates' / 'error_500.html').read_text(encoding='utf-8')
        self.assertIn('reference', template)
        self.assertNotIn('traceback', template.lower())

    def test_owner_routes_for_governance_and_diagnostics_exist(self):
        for route in ("@app.route('/owner/governance')", "@app.route('/owner/governance/users/<int:user_id>'", "@app.route('/owner/governance/transactions'", "@app.route('/owner/system-check')"):
            self.assertIn(route, SOURCE)

if __name__ == '__main__':
    unittest.main()
