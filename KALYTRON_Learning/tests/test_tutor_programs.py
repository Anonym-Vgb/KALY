"""Offline regression tests for paid tutor session governance and monthly negotiation."""
import json
import re
import sqlite3
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "app.py").read_text(encoding="utf-8")


def schema():
    scripts = re.findall(r"conn\.executescript\(\s*(['\"]{3})(.*?)\1\s*\)", SOURCE, re.S)
    if len(scripts) < 5:
        raise AssertionError("Could not parse the application's schema scripts")
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    for _, script in scripts:
        conn.executescript(script)
    # Mirror the additive startup migrations used by init_db() for old installs.
    columns = {r[1] for r in conn.execute("PRAGMA table_info(tutor_sessions)")}
    for name, ddl in {
        "scheduled_start_at": "TEXT NOT NULL DEFAULT ''",
        "subscription_id": "INTEGER",
        "pedagogical_stage": "TEXT NOT NULL DEFAULT 'not_started'",
        "lesson_started_at": "TEXT DEFAULT ''",
        "lesson_ends_at": "TEXT DEFAULT ''",
        "student_room_expires_at": "TEXT DEFAULT ''",
        "tutor_room_ended_at": "TEXT DEFAULT ''",
        "assessment_released_at": "TEXT DEFAULT ''",
    }.items():
        if name not in columns:
            conn.execute(f"ALTER TABLE tutor_sessions ADD COLUMN {name} {ddl}")
    app_columns = {r[1] for r in conn.execute("PRAGMA table_info(tutor_subscription_applications)")}
    if "last_proposer_role" not in app_columns:
        conn.execute("ALTER TABLE tutor_subscription_applications ADD COLUMN last_proposer_role TEXT NOT NULL DEFAULT 'teacher'")
    return conn


def seed_users(c):
    stamp = "2026-10-21T23:00:00+00:00"
    for username, label, role, balance in [
        ("student_a", "Étudiante A", "learner", 500),
        ("tutor_a", "Tuteur A", "teacher", 0),
    ]:
        c.execute(
            """INSERT INTO users(username,display_name,password_hash,requested_role,role,status,
               created_at,approved_at,token_balance) VALUES(?,?,?,?,?,?,?,?,?)""",
            (username, label, "offline-test-hash", role, role, "approved", stamp, stamp, balance),
        )
    return (
        c.execute("SELECT id FROM users WHERE username='student_a'").fetchone()[0],
        c.execute("SELECT id FROM users WHERE username='tutor_a'").fetchone()[0],
        stamp,
    )


class TutorProgramTests(unittest.TestCase):
    def setUp(self):
        self.c = schema()
        self.student_id, self.tutor_id, self.stamp = seed_users(self.c)

    def tearDown(self):
        self.c.close()

    def test_two_evaluations_and_one_homework_can_be_stored_independently(self):
        c = self.c
        session_id = c.execute(
            """INSERT INTO tutor_sessions(student_id,tutor_id,subject,duration_hours,price_tokens,status,
               escrow_tokens,session_mode,created_at) VALUES(?,?,?,1,20,'requested',20,'video',?)""",
            (self.student_id, self.tutor_id, "Mathématiques", self.stamp),
        ).lastrowid
        entries = [("evaluation", 1, "Évaluation 1"), ("evaluation", 2, "Évaluation 2"), ("homework", 1, "Devoir")]
        for kind, slot, title in entries:
            c.execute(
                """INSERT INTO tutor_session_assessment_items(session_id,kind,slot_no,title,instructions,
                   questions_json,status,created_at,updated_at) VALUES(?,?,?,?,?,'[]','published',?,?)""",
                (session_id, kind, slot, title, "Instructions suffisamment précises.", self.stamp, self.stamp),
            )
        stored = c.execute("SELECT kind,slot_no FROM tutor_session_assessment_items WHERE session_id=? ORDER BY kind,slot_no", (session_id,)).fetchall()
        self.assertEqual([(r["kind"], r["slot_no"]) for r in stored], [("evaluation", 1), ("evaluation", 2), ("homework", 1)])
        with self.assertRaises(sqlite3.IntegrityError):
            c.execute(
                """INSERT INTO tutor_session_assessment_items(session_id,kind,slot_no,title,instructions,
                   questions_json,status,created_at,updated_at) VALUES(?,?,?,?,?,'[]','published',?,?)""",
                (session_id, "evaluation", 2, "Doublon", "Instructions suffisamment précises.", self.stamp, self.stamp),
            )

    def test_monthly_offer_negotiation_records_each_counterproposal(self):
        c = self.c
        request_id = c.execute(
            """INSERT INTO tutor_subscription_requests(student_id,title,subject,level,goals,sessions_per_week,
               hours_per_session,desired_mode,preferred_days,preferred_time,timezone,start_date,duration_months,
               max_monthly_budget_tokens,additional_requirements,status,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'open',?,?)""",
            (self.student_id, "Programme de mathématiques", "Mathématiques", "Terminale",
             "Préparer l'examen avec des exercices corrigés.", 2, 1, "video", "Mardi;Jeudi", "17:00",
             "Africa/Ouagadougou", "2026-11-01", 3, 100, "Une évaluation chaque semaine", self.stamp, self.stamp),
        ).lastrowid
        application_id = c.execute(
            """INSERT INTO tutor_subscription_applications(request_id,tutor_id,message,sessions_per_week,
               hours_per_session,session_mode,preferred_days,preferred_time,timezone,start_date,duration_months,
               monthly_price_tokens,status,last_proposer_role,created_at,updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'pending','teacher',?,?)""",
            (request_id, self.tutor_id, "Je propose un suivi structuré et des exercices corrigés.", 2, 1,
             "video", "Mardi;Jeudi", "17:00", "Africa/Ouagadougou", "2026-11-01", 3, 80, self.stamp, self.stamp),
        ).lastrowid
        tutor_terms = {"sessions_per_week": 2, "hours_per_session": 1, "monthly_price_tokens": 80}
        c.execute(
            "INSERT INTO tutor_subscription_negotiation_history(application_id,author_id,author_role,message,terms_json,created_at) VALUES(?,?,?,?,?,?)",
            (application_id, self.tutor_id, "teacher", "Proposition initiale du tuteur", json.dumps(tutor_terms), self.stamp),
        )
        learner_terms = {"sessions_per_week": 3, "hours_per_session": 1, "monthly_price_tokens": 95}
        c.execute(
            "UPDATE tutor_subscription_applications SET sessions_per_week=?,monthly_price_tokens=?,last_proposer_role='learner',updated_at=? WHERE id=? AND last_proposer_role='teacher'",
            (3, 95, self.stamp, application_id),
        )
        c.execute(
            "INSERT INTO tutor_subscription_negotiation_history(application_id,author_id,author_role,message,terms_json,created_at) VALUES(?,?,?,?,?,?)",
            (application_id, self.student_id, "learner", "Je propose trois séances par semaine.", json.dumps(learner_terms), self.stamp),
        )
        app = c.execute("SELECT * FROM tutor_subscription_applications WHERE id=?", (application_id,)).fetchone()
        history = c.execute("SELECT author_role,terms_json FROM tutor_subscription_negotiation_history WHERE application_id=? ORDER BY id", (application_id,)).fetchall()
        self.assertEqual(app["last_proposer_role"], "learner")
        self.assertEqual(app["monthly_price_tokens"], 95)
        self.assertEqual([r["author_role"] for r in history], ["teacher", "learner"])
        self.assertEqual(json.loads(history[-1]["terms_json"])["sessions_per_week"], 3)

    def test_session_pedagogy_check_selects_duration_used_for_presence_threshold(self):
        checks_start = SOURCE.index("def session_pedagogy_check(c, session_id):")
        checks_end = SOURCE.index("def session_preparation_check(c, session_id):", checks_start)
        checks = SOURCE[checks_start:checks_end]
        self.assertIn("SELECT tutor_id,student_id,lesson_started_at,duration_hours FROM tutor_sessions WHERE id=?", checks)
        self.assertIn("row['duration_hours']", checks)

    def test_owner_controls_payout_and_both_confirmations_are_required(self):
        start = SOURCE.index("@app.route('/owner/commerce/sessions/<int:session_id>'")
        end = SOURCE.index("@app.route('/teacher/courses/", start)
        route = SOURCE[start:end]
        self.assertIn("row['student_confirm'] != 1 or row['tutor_confirm'] != 1", route)
        self.assertIn("session_pedagogy_check(c,session_id)", route)
        self.assertIn("UPDATE users SET token_balance=token_balance+? WHERE id=?", route)
        action_start = SOURCE.index("def tutor_session_action(session_id):")
        action_end = SOURCE.index("@app.route('/owner/commerce/sessions/", action_start)
        action = SOURCE[action_start:action_end]
        self.assertIn("awaiting_owner_release", action)
        self.assertIn("Aucun paiement n’est débloqué automatiquement", action)
        self.assertNotIn("token_balance=token_balance+", action)
        self.assertIn("preliminary=generate_tutor_session_report(c,session_id)", SOURCE[SOURCE.index("def refresh_session_lifecycle(c, session_id):"):SOURCE.index("def parse_assessment_questions", SOURCE.index("def refresh_session_lifecycle(c, session_id):"))])
        owner_template = (ROOT / "templates/owner_commerce.html").read_text(encoding="utf-8")
        self.assertIn("Rapport Bot Campus · confirmations en attente", owner_template)

    def test_finishing_participant_is_removed_from_live_room_and_polling(self):
        template = (ROOT / "templates/tutor_sessions.html").read_text(encoding="utf-8")
        self.assertIn("s.pedagogical_stage=='live' and not s.student_end_at", template)
        self.assertIn("s.pedagogical_stage=='live' and not s.tutor_end_at", template)
        start = SOURCE.index("def tutor_session_messages_api(session_id):")
        end = SOURCE.index("@app.route('/tutor-sessions/<int:session_id>/messages'", start)
        route = SOURCE[start:end]
        self.assertIn("not row['tutor_end_at']", route)
        self.assertIn("not row['student_end_at']", route)
        self.assertIn("return jsonify({'ok':False,'closed':True,'messages':[]}),410", route)

    def test_bot_presence_is_metadata_only_and_no_av_recording(self):
        start = SOURCE.index("def generate_tutor_session_report(c, session_id):")
        end = SOURCE.index("def refresh_session_lifecycle(c, session_id):", start)
        report = SOURCE[start:end]
        self.assertIn("visible_seconds", report)
        self.assertIn("aucune caméra/micro n’est enregistrée".lower(), report.lower())
        self.assertIn("pedagogical_missing", report)
        self.assertIn("published_evaluations", report)
        self.assertIn("published_homeworks", report)
        checks_start = SOURCE.index("def session_pedagogy_check(c, session_id):")
        checks_end = SOURCE.index("def session_preparation_check(c, session_id):", checks_start)
        checks = SOURCE[checks_start:checks_end]
        self.assertIn("tutor_session_presence_min_percent", checks)
        self.assertIn("visible_seconds", checks)
        owner_settings = (ROOT / "templates/owner_bot_settings.html").read_text(encoding="utf-8")
        self.assertIn('name="tutor_session_presence_min_percent"', owner_settings)
        self.assertIn("tutor-session-owner-review-prelim", SOURCE)


if __name__ == "__main__":
    unittest.main()
