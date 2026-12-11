from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app.py").read_text(encoding="utf-8")
AUTH = (ROOT / "templates" / "auth.html").read_text(encoding="utf-8")
TRACKING = (ROOT / "templates" / "registration_tracking.html").read_text(encoding="utf-8")


def test_supabase_email_confirmation_is_not_required_by_default():
    assert "SUPABASE_REQUIRE_EMAIL_CONFIRMATION', 'false'" in APP
    assert "SUPABASE_REQUIRE_EMAIL_CONFIRMATION=false" in (ROOT / ".env.example").read_text(encoding="utf-8")


def test_regular_registrations_remain_pending_until_campus_approval():
    assert "status='approved' if wants_owner else 'pending'" in APP
    assert "approval_required" in APP
    assert "users.status='pending'" in (ROOT / "docs/deploiement/INSCRIPTIONS_APPROBATION_ET_METERED_TURN_2_2_6.md").read_text(encoding="utf-8")
    assert "attend l’approbation" in APP
    assert "doit approuver ton compte" in AUTH


def test_pending_login_never_creates_campus_session():
    block = APP[APP.index("elif user['status']!='approved':"):APP.index("elif user['role'] == 'owner'", APP.index("elif user['status']!='approved':"))]
    assert "render_template('registration_tracking.html'" in block
    assert "activate_login_session" not in block


def test_metered_configuration_uses_only_server_side_api_key():
    assert "METERED_APP_NAME = os.environ.get('METERED_APP_NAME'" in APP
    assert "METERED_TURN_API_KEY = os.environ.get('METERED_TURN_API_KEY'" in APP
    assert "https://{METERED_APP_NAME}.metered.live/api/v1/turn/credentials" in APP
    script = (ROOT / "templates" / "_live_call_script.html").read_text(encoding="utf-8")
    panel = (ROOT / "templates" / "_live_call_panel.html").read_text(encoding="utf-8")
    assert "METERED_TURN_API_KEY" not in script + panel
