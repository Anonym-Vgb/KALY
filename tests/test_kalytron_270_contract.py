"""Fast source-contract regressions for KALYTRON Learning 2.7.0.

These tests intentionally do not import the Flask app: they can run in CI or a
minimal environment before application dependencies are installed.
"""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app.py").read_text(encoding="utf-8")
BASE = (ROOT / "templates" / "base.html").read_text(encoding="utf-8")
PROFILE = (ROOT / "templates" / "profile.html").read_text(encoding="utf-8")
VERIFY = (ROOT / "templates" / "owner_verified_users.html").read_text(encoding="utf-8")
MEETING = (ROOT / "templates" / "meeting_room.html").read_text(encoding="utf-8")
CALL_PANEL = (ROOT / "templates" / "_live_call_panel.html").read_text(encoding="utf-8")
CALL_JS = (ROOT / "templates" / "_live_call_script.html").read_text(encoding="utf-8")
MEETING_CSS = (ROOT / "static" / "meeting.css").read_text(encoding="utf-8")


class Kalytron270Contracts(unittest.TestCase):
    def test_profile_photo_storage_table_is_created(self):
        self.assertIn("CREATE TABLE IF NOT EXISTS user_profile_photos", APP)
        self.assertIn("image_base64 TEXT NOT NULL", APP)

    def test_photo_upload_requires_login_and_has_size_limit(self):
        route = APP[APP.index("@app.route('/profile/photo'"):APP.index("@app.route('/profile/<int:user_id>/photo'")]
        self.assertIn("@login_required", route)
        self.assertIn("4 * 1024 * 1024", route)
        self.assertIn("Image.open", route)
        self.assertIn("image.verify()", route)
        self.assertIn("image.thumbnail((640, 640)", route)

    def test_photo_route_is_private_and_authenticated(self):
        route = APP[APP.index("@app.route('/profile/<int:user_id>/photo'"):APP.index("@app.route('/owner/verified-users'")]
        self.assertIn("@login_required", route)
        self.assertIn("g.user['role'] != 'owner'", route)
        self.assertIn("X-Content-Type-Options", route)

    def test_verified_badge_migration_is_additive(self):
        self.assertIn("'is_verified': 'INTEGER NOT NULL DEFAULT 0'", APP)
        self.assertIn("'verified_at': \"TEXT NOT NULL DEFAULT ''\"", APP)
        self.assertIn("'verified_by': 'INTEGER'", APP)
        self.assertIn("CREATE TABLE IF NOT EXISTS user_verification_audit", APP)

    def test_only_owner_can_grant_verified_badge(self):
        route = APP[APP.index("@app.route('/owner/verified-users'"):APP.index("@app.route('/profile/<int:user_id>'")]
        self.assertIn("@roles_required('owner')", route)
        self.assertIn("target_id == int(g.user['id'])", route)
        self.assertIn("INSERT INTO user_verification_audit", route)

    def test_profile_page_exposes_upload_and_badge(self):
        self.assertIn("url_for('update_profile_photo')", PROFILE)
        self.assertIn("enctype=\"multipart/form-data\"", PROFILE)
        self.assertIn("profile.is_verified", PROFILE)

    def test_owner_verification_management_page_exists(self):
        self.assertIn("Attribue ou retire le badge", VERIFY)
        self.assertIn("name=\"action\" value=\"verify\"", VERIFY)
        self.assertIn("Historique des décisions", VERIFY)
        self.assertIn("url_for('owner_verified_users')", BASE)

    def test_chat_colors_are_deterministic_server_and_client(self):
        self.assertIn("def chat_user_color(user_id):", APP)
        self.assertIn("2654435761", APP)
        for filename in ("direct_chat.html", "community.html", "group_detail.html"):
            data = (ROOT / "templates" / filename).read_text(encoding="utf-8")
            self.assertIn("chat_user_color(", data)
            self.assertIn("--chat-accent", data)

    def test_chat_threads_render_photo_and_verification_metadata(self):
        for filename in ("direct_chat.html", "community.html", "group_detail.html"):
            data = (ROOT / "templates" / filename).read_text(encoding="utf-8")
            self.assertIn("sender_has_photo", data)
            self.assertIn("sender_verified", data)
            self.assertIn("profile_photo", data)

    def test_navigation_is_grouped_by_user_tasks(self):
        for label in ("Réunions & salles", "Apprentissage", "Communauté & messages", "Compétitions", "Tutorat", "Mon compte"):
            self.assertIn(label, BASE)


    def test_direct_meeting_returns_to_the_other_participant_chat(self):
        context = APP[APP.index("if context_type == 'direct':"):APP.index("if context_type == 'workspace':")]
        self.assertIn("url_for('direct_chat', user_id=context_id)", context)
        self.assertNotIn("url_for('direct_chat', user_id=user_id)", context)

    def test_dedicated_meeting_route_checks_membership(self):
        route = APP[APP.index("@app.route('/meeting/<int:call_id>'"):APP.index("@app.route('/api/live-calls/ice-servers'")]
        self.assertIn("@login_required", route)
        self.assertIn("live_call_participants", route)
        self.assertIn("member['status'] not in ('invited', 'postponed', 'joined')", route)
        self.assertIn("meeting_room.html", route)

    def test_call_start_and_accept_redirect_to_dedicated_meeting(self):
        self.assertGreaterEqual(CALL_JS.count("window.location.assign(meetingUrl("), 2)
        self.assertIn("data-meeting-url-template", CALL_PANEL)

    def test_meeting_page_has_persistent_call_controls_and_drawer(self):
        self.assertIn("data-live-call-mute", CALL_PANEL)
        self.assertIn("data-live-call-camera", CALL_PANEL)
        self.assertIn("data-live-call-screen", CALL_PANEL)
        self.assertIn("data-live-call-end", CALL_PANEL)
        self.assertIn("data-meeting-side-panel", CALL_PANEL)
        self.assertIn("data-meeting-layout-toggle", CALL_PANEL)
        self.assertIn("data-meeting-prejoin", CALL_PANEL)

    def test_meeting_script_wires_controls(self):
        for token in ("startScreenShare()", "stopScreenShare()", "getLocalMedia", "pollSignals()", "data-meeting-participants"):
            self.assertIn(token, CALL_JS)
        self.assertIn("window.location.replace(meetingReturnUrl)", CALL_JS)

    def test_meeting_css_isolated_and_responsive(self):
        self.assertIn(".meeting-page .topbar", MEETING_CSS)
        self.assertIn(".meeting-page .campus-assistant", MEETING_CSS)
        self.assertIn(".live-call-local-tile", MEETING_CSS)
        self.assertIn("@media(max-width:760px)", MEETING_CSS)
        self.assertIn("@media(prefers-reduced-motion:reduce)", MEETING_CSS)
        self.assertIn("{% include '_live_call_panel.html' %}", MEETING)

    def test_expressturn_configuration_is_not_removed(self):
        self.assertIn("EXPRESSTURN_USERNAME", APP)
        self.assertIn("EXPRESSTURN_PASSWORD", APP)
        self.assertIn("_expressturn_ice_servers", APP)


if __name__ == "__main__":
    unittest.main(verbosity=2)
