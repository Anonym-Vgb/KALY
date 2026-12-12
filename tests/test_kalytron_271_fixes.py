"""Regression tests for KALYTRON 2.7.1 production fixes."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app.py").read_text(encoding="utf-8")
SESSIONS = (ROOT / "templates/class_sessions.html").read_text(encoding="utf-8")
SESSION_TEST = (ROOT / "templates/session_test_room.html").read_text(encoding="utf-8")
CALL_JS = (ROOT / "templates/_live_call_script.html").read_text(encoding="utf-8")
BASE = (ROOT / "templates/base.html").read_text(encoding="utf-8")
CSS = (ROOT / "static/release_271_polish.css").read_text(encoding="utf-8")


class Kalytron271Fixes(unittest.TestCase):
    def test_class_room_has_no_calendar_based_access_gate(self):
        route = APP[APP.index("def class_session_join(session_id):"):APP.index("def class_session_cancel(session_id):")]
        self.assertIn("is_host or is_invited", route)
        self.assertNotIn("earliest =", route)
        self.assertNotIn("30 minutes avant", route)

    def test_room_remains_open_until_organiser_ends_or_cancels(self):
        cleanup = APP[APP.index("def _complete_expired_class_sessions(c):"):APP.index("def cleanup_expired_workspaces(c):")]
        self.assertIn("return 0", cleanup)
        self.assertNotIn("SET status='completed'", cleanup)

    def test_private_code_can_join_only_an_active_session(self):
        route = APP[APP.index("def class_session_join_code():"):APP.index("def class_session_join(session_id):")]
        self.assertIn("@login_required", APP[APP.rfind("@app.route('/class-sessions/join-code'", 0, APP.index("def class_session_join_code")):APP.index("def class_session_join_code")])
        self.assertIn("g.user['status'] != 'approved'", route)
        self.assertIn("UPPER(w.access_code)=?", route)
        self.assertIn("cs.status IN ('scheduled','live')", route)
        self.assertIn("ON CONFLICT(workspace_id,user_id) DO UPDATE", route)

    def test_date_is_optional_and_blank_means_open_now(self):
        route = APP[APP.index("def class_sessions_page():"):APP.index("def class_session_join_code():")]
        self.assertIn("else datetime.now(timezone.utc)", route)
        self.assertIn('name="scheduled_at"', SESSIONS)
        self.assertIn("Laisse vide pour ouvrir la salle immédiatement", SESSIONS)

    def test_session_test_loads_the_call_controller(self):
        self.assertIn("{% include '_live_call_panel.html' %}", SESSION_TEST)
        self.assertIn("{% include '_live_call_script.html' %}", SESSION_TEST)

    def test_meeting_url_replaces_id_even_without_trailing_slash(self):
        self.assertIn(r"replace(/\/999999(?=\/|$)/", CALL_JS)

    def test_c_runner_defaults_to_active_judge0_c_compiler(self):
        route = APP[APP.index("def virtual_code_run_api():"):APP.index("def virtual_code_run_status_api(token):")]
        self.assertIn("KALYTRON_C_LANGUAGE_ID', '50'", route)
        self.assertIn("if language_id == 4 and _code_runner_base_url().rstrip('/') == 'https://ce.judge0.com'", route)

    def test_mobile_sidebar_collapses_and_opens_accessibly(self):
        self.assertIn('id="mobile-sidebar-toggle"', BASE)
        self.assertIn('aria-controls="campus-sidebar"', BASE)
        self.assertIn("mobile-sidebar-open", BASE)
        self.assertIn("@media(max-width:760px)", CSS)
        self.assertIn(".app-shell.mobile-sidebar-open .app-sidebar", CSS)

    def test_dark_theme_uses_near_black_surfaces(self):
        self.assertIn('--paper:#050505', CSS)
        self.assertIn('background:#050505!important', CSS)
        self.assertIn('background:#101010!important', CSS)

    def test_assistant_and_radar_use_same_brand_palette(self):
        self.assertIn('.campus-assistant-launch', CSS)
        self.assertIn('background:var(--kl-plum)', CSS)
        self.assertIn('.owner-surveillance', CSS)
        self.assertIn('background:#fffaf5', CSS)


if __name__ == "__main__":
    unittest.main()
