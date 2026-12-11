"""Offline SQLite smoke tests for the commercial tutor-request workflow.

These tests exercise the real DDL embedded in app.py and the SQL pattern used by
request publication, application selection, escrow, refund and reopening. They do
not require Flask or a PostgreSQL server.
"""
import re
import sqlite3
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "app.py").read_text(encoding="utf-8")


def make_schema():
    scripts = re.findall(r"conn\.executescript\(\s*(['\"]{3})(.*?)\1\s*\)", SOURCE, re.S)
    if len(scripts) < 5:
        raise AssertionError("Could not find the application's expected schema scripts")
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    for _, script in scripts:
        conn.executescript(script)
    return conn


class TutorMarketSqlTests(unittest.TestCase):
    def setUp(self):
        self.conn = make_schema()
        self.stamp = "2026-10-21T23:00:00+00:00"
        for username, label, role, balance in [
            ("student_test", "Étudiant Test", "learner", 100),
            ("tutor_test", "Tuteur Test", "teacher", 0),
        ]:
            self.conn.execute(
                """INSERT INTO users(username,display_name,password_hash,requested_role,role,status,
                   created_at,approved_at,token_balance) VALUES(?,?,?,?,?,?,?,?,?)""",
                (username, label, "offline-test-hash", role, role, "approved", self.stamp, self.stamp, balance),
            )
        self.student_id = self.conn.execute("SELECT id FROM users WHERE username='student_test'").fetchone()["id"]
        self.tutor_id = self.conn.execute("SELECT id FROM users WHERE username='tutor_test'").fetchone()["id"]
        self.conn.execute(
            "INSERT INTO tutor_profiles(user_id,headline,subjects,bio,qualifications,status,updated_at) VALUES(?,?,?,?,?,'approved',?)",
            (self.tutor_id, "Tuteur vérifié", "Mathématiques", "Bio test", "Diplôme test", self.stamp),
        )
        self.conn.execute(
            """INSERT INTO tutor_private_documents(tutor_id,diploma_stored,diploma_original,
               cnib_stored,cnib_original,status,submitted_at) VALUES(?,?,?,?,?,'approved',?)""",
            (self.tutor_id, "diploma-test", "diploma.pdf", "cnib-test", "cnib.pdf", self.stamp),
        )
        self.conn.commit()

    def tearDown(self):
        self.conn.close()

    def test_paid_request_select_refund_and_reopen_workflow(self):
        c = self.conn
        request_id = c.execute(
            """INSERT INTO student_tutor_requests(student_id,title,subject,level,description,desired_mode,
               duration_hours,max_budget_tokens,preferred_time,status,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,'open',?,?)""",
            (self.student_id, "Révision d'algèbre", "Mathématiques", "Licence 1",
             "J'ai besoin d'aide pour les équations et la méthode de résolution.",
             "private_room", 2, 35, "Samedi matin", self.stamp, self.stamp),
        ).lastrowid
        application_id = c.execute(
            """INSERT INTO tutor_request_applications(request_id,tutor_id,message,proposed_price_tokens,
               duration_hours,session_mode,availability_text,status,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,'pending',?,?)""",
            (request_id, self.tutor_id,
             "Je propose une explication étape par étape avec des exercices adaptés.",
             30, 2, "video_private_room", "Samedi à 10 h", self.stamp, self.stamp),
        ).lastrowid
        claimed = c.execute(
            "UPDATE student_tutor_requests SET status='selected',selected_application_id=?,updated_at=? WHERE id=? AND status='open'",
            (application_id, self.stamp, request_id),
        )
        self.assertEqual(claimed.rowcount, 1)
        debit = c.execute(
            "UPDATE users SET token_balance=token_balance-? WHERE id=? AND token_balance>=?",
            (30, self.student_id, 30),
        )
        self.assertEqual(debit.rowcount, 1)
        session_id = c.execute(
            """INSERT INTO tutor_sessions(student_id,tutor_id,offer_id,subject,duration_hours,price_tokens,
               status,escrow_tokens,session_mode,student_request_id,application_id,created_at)
               VALUES(?,?,NULL,?,?,?,'requested',?,?,?,?,?)""",
            (self.student_id, self.tutor_id, "Mathématiques", 2, 30, 30,
             "video_private_room", request_id, application_id, self.stamp),
        ).lastrowid
        c.execute(
            "INSERT INTO token_ledger(user_id,amount,reason,reference_type,reference_id,created_at) VALUES(?,?,?,?,?,?)",
            (self.student_id, -30, "tutor_session_escrow", "tutor_session", session_id, self.stamp),
        )
        c.execute(
            "UPDATE student_tutor_requests SET selected_session_id=?,updated_at=? WHERE id=? AND selected_application_id=? AND status='selected'",
            (session_id, self.stamp, request_id, application_id),
        )
        c.execute("UPDATE tutor_request_applications SET status='selected',updated_at=? WHERE id=? AND status='pending'", (self.stamp, application_id))
        c.commit()
        self.assertEqual(c.execute("SELECT token_balance FROM users WHERE id=?", (self.student_id,)).fetchone()[0], 70)
        session = c.execute("SELECT * FROM tutor_sessions WHERE id=?", (session_id,)).fetchone()
        self.assertEqual(session["session_mode"], "video_private_room")
        self.assertEqual(session["escrow_tokens"], 30)

        # Tutor rejects: return escrow and make the request selectable again.
        c.execute("UPDATE users SET token_balance=token_balance+? WHERE id=?", (session["escrow_tokens"], self.student_id))
        c.execute("UPDATE tutor_sessions SET status='refunded',closed_at=?,owner_decision='tutor_rejected' WHERE id=?", (self.stamp, session_id))
        c.execute("UPDATE tutor_request_applications SET status='rejected',updated_at=? WHERE id=? AND status='selected'", (self.stamp, application_id))
        c.execute("UPDATE student_tutor_requests SET status='open',selected_application_id=NULL,selected_session_id=NULL,updated_at=? WHERE id=? AND selected_session_id=?", (self.stamp, request_id, session_id))
        c.commit()
        self.assertEqual(c.execute("SELECT token_balance FROM users WHERE id=?", (self.student_id,)).fetchone()[0], 100)
        self.assertEqual(c.execute("SELECT status FROM student_tutor_requests WHERE id=?", (request_id,)).fetchone()[0], "open")
        self.assertEqual(c.execute("SELECT status FROM tutor_request_applications WHERE id=?", (application_id,)).fetchone()[0], "rejected")

    def test_request_application_is_unique_per_tutor(self):
        c = self.conn
        request_id = c.execute(
            """INSERT INTO student_tutor_requests(student_id,title,subject,description,max_budget_tokens,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?)""",
            (self.student_id, "Demande de physique", "Physique", "Aide détaillée pour préparer un examen.", 20, self.stamp, self.stamp),
        ).lastrowid
        values = (request_id, self.tutor_id, "Méthode et exercices personnalisés, avec correction.", 20, 1, "video", "Demain", self.stamp, self.stamp)
        c.execute("""INSERT INTO tutor_request_applications(request_id,tutor_id,message,proposed_price_tokens,duration_hours,session_mode,availability_text,status,created_at,updated_at)
                     VALUES(?,?,?,?,?,?,?,'pending',?,?)""", values)
        with self.assertRaises(sqlite3.IntegrityError):
            c.execute("""INSERT INTO tutor_request_applications(request_id,tutor_id,message,proposed_price_tokens,duration_hours,session_mode,availability_text,status,created_at,updated_at)
                         VALUES(?,?,?,?,?,?,?,'pending',?,?)""", values)

    def test_code_exposes_direct_contact_and_paid_private_room_guard(self):
        tutors_html = (ROOT / "templates/tutors.html").read_text(encoding="utf-8")
        workspace_html = (ROOT / "templates/workspaces.html").read_text(encoding="utf-8")
        self.assertIn("url_for('direct_chat',user_id=t.user_id)", tutors_html)
        self.assertIn("tutor_session_id", workspace_html)
        self.assertIn("prestation payante", workspace_html.lower())
        start = SOURCE.index("@app.route('/workspaces',methods=['GET','POST'])")
        end = SOURCE.index("@app.route('/workspaces/<int:workspace_id>'", start)
        route = SOURCE[start:end]
        self.assertIn("role!='teacher'", route)
        self.assertIn("s.session_mode IN ('private_room','video_private_room','audio_private_room')", route)
        self.assertIn("s.status='in_progress' AND s.pedagogical_stage='live'", route)


if __name__ == "__main__":
    unittest.main()
