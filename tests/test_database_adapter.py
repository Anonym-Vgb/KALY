"""Offline tests for PostgreSQL SQL translation (no server needed)."""
import sqlite3
import unittest
from pathlib import Path

import database
from database import HybridRow, PostgreSQLConnection, connect_database


class PostgreSQLTranslationTests(unittest.TestCase):
    def setUp(self):
        self.adapter = object.__new__(PostgreSQLConnection)
        self.adapter._tables_with_id = {'users', 'token_payment_requests', 'lessons'}

    def test_autoincrement_primary_key_becomes_serial(self):
        sql, returning = self.adapter._translate_sql(
            'CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, username TEXT)'
        )
        self.assertIn('id SERIAL PRIMARY KEY', sql)
        self.assertTrue('users' in self.adapter._tables_with_id)

    def test_insert_id_preserves_lastrowid_with_returning(self):
        sql, returning = self.adapter._translate_sql(
            'INSERT INTO token_payment_requests(user_id,amount) VALUES(?,?)'
        )
        self.assertTrue(returning)
        self.assertTrue(sql.endswith('RETURNING id'))
        self.assertEqual(sql.count(database._BIND_TOKEN), 2)

    def test_insert_or_ignore_maps_to_on_conflict(self):
        sql, returning = self.adapter._translate_sql(
            'INSERT OR IGNORE INTO lessons(user_id,lesson_id) VALUES(?,?)', returning=False
        )
        self.assertTrue(sql.startswith('INSERT INTO lessons'))
        self.assertIn('ON CONFLICT DO NOTHING', sql)
        self.assertNotIn('OR IGNORE', sql)

    def test_insert_or_replace_has_explicit_upsert(self):
        sql, _ = self.adapter._translate_sql(
            'INSERT OR REPLACE INTO answers(attempt_id,question_id,response,is_correct,points_awarded) VALUES(?,?,?,?,?)'
        )
        self.assertIn('ON CONFLICT (attempt_id, question_id) DO UPDATE SET', sql)
        self.assertIn('response=EXCLUDED.response', sql)

    def test_case_insensitive_search_sql_is_postgres_compatible(self):
        sql, _ = self.adapter._translate_sql(
            "SELECT id FROM users WHERE username LIKE ? ESCAPE '!' COLLATE NOCASE"
        )
        self.assertIn('ILIKE', sql)
        self.assertNotIn('NOCASE', sql)
        self.assertEqual(sql.count(database._BIND_TOKEN), 1)

    def test_sql_script_split_keeps_quoted_semicolon(self):
        statements = list(self.adapter._split_sql_script(
            "CREATE TABLE demo (id INTEGER PRIMARY KEY, title TEXT DEFAULT 'a;b');\n"
            "CREATE INDEX IF NOT EXISTS idx_demo_title ON demo(title);"
        ))
        self.assertEqual(len(statements), 2)
        self.assertIn("DEFAULT 'a;b'", statements[0])

    def test_hybrid_row_behaves_like_sqlite_row_and_mapping(self):
        row = HybridRow(('id', 'display_name'), (7, 'Test'))
        self.assertEqual(row[0], 7)
        self.assertEqual(row['display_name'], 'Test')
        self.assertEqual(dict(row), {'id': 7, 'display_name': 'Test'})

    def test_all_schema_table_ids_are_detected_for_returning(self):
        import re
        source = (Path(__file__).resolve().parents[1] / 'app.py').read_text(encoding='utf-8')
        scripts = re.findall(r"conn\.executescript\(\s*['\"]{3}(.*?)['\"]{3}\s*\)", source, re.S)
        found = 0
        for script in scripts:
            for statement in self.adapter._split_sql_script(script):
                if re.match(r"(?is)^\s*CREATE\s+TABLE\b", statement):
                    translated, _ = self.adapter._translate_sql(statement, returning=False)
                    if re.search(r"(?i)(?:^|,)\s*id\s+INTEGER\s+PRIMARY\s+KEY\b", statement.split('(', 1)[-1]):
                        found += 1
                        self.assertRegex(translated, r"(?i)\bid\s+SERIAL\s+PRIMARY\s+KEY\b")
                    self.assertNotRegex(translated, r"(?i)\bid\s+INTEGER\s+PRIMARY\s+KEY\b")
        self.assertGreaterEqual(found, 50, 'The expected database schema should be inspected')

    def test_database_url_selects_postgres_without_reconfiguring_sqlite(self):
        import os
        import sys
        import types
        from unittest.mock import patch

        calls = {}
        class DummyConnection:
            def close(self):
                calls["closed"] = True

        fake_psycopg = types.ModuleType("psycopg")
        fake_psycopg.Error = Exception
        def fake_connect(url, **kwargs):
            calls["url"] = url
            calls["kwargs"] = kwargs
            return DummyConnection()
        fake_psycopg.connect = fake_connect
        with patch.dict(os.environ, {"DATABASE_URL": "postgres://test:secret@localhost/campus"}), \
             patch.dict(sys.modules, {"psycopg": fake_psycopg}):
            self.assertTrue(database.using_postgres())
            conn = connect_database(Path("ignored.sqlite3"))
            self.assertIsInstance(conn, PostgreSQLConnection)
            self.assertEqual(calls["url"], "postgresql://test:secret@localhost/campus")
            self.assertTrue(calls["kwargs"]["autocommit"])
            self.assertEqual(calls["kwargs"]["application_name"], "campus-numerique")
            conn.close()
        self.assertTrue(calls.get("closed"))

    def test_inbox_orders_aliases_from_derived_tables_for_postgres(self):
        # PostgreSQL does not permit a SELECT alias inside an ORDER BY expression
        # at the same query level. The inbox must expose last_at through a derived
        # table before applying COALESCE to it.
        source = (Path(__file__).resolve().parents[1] / 'app.py').read_text(encoding='utf-8')
        start = source.index("@app.route('/messages')")
        end = source.index("@app.route('/api/unread-counts')", start)
        inbox = source[start:end]
        self.assertIn('SELECT * FROM (', inbox)
        self.assertRegex(inbox, r"\) AS direct_conversations\s+ORDER BY COALESCE\(last_at,''\) DESC")
        self.assertRegex(inbox, r"\) AS group_conversations\s+ORDER BY COALESCE\(last_at,''\) DESC,name")

    def test_sqlite_fallback_still_works(self):
        old_url = __import__('os').environ.pop('DATABASE_URL', None)
        try:
            path = Path(__import__('tempfile').mkdtemp()) / 'fallback.sqlite3'
            conn = connect_database(path)
            conn.execute('CREATE TABLE IF NOT EXISTS sample (id INTEGER PRIMARY KEY, title TEXT)')
            cursor = conn.execute('INSERT INTO sample(title) VALUES(?)', ('SQLite fallback',))
            self.assertEqual(cursor.lastrowid, 1)
            self.assertEqual(conn.execute('SELECT title FROM sample WHERE id=?', (1,)).fetchone()['title'], 'SQLite fallback')
            conn.close()
        finally:
            if old_url is not None:
                __import__('os').environ['DATABASE_URL'] = old_url


if __name__ == '__main__':
    unittest.main()
