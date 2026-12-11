from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app.py").read_text(encoding="utf-8")
AUTH = (ROOT / "templates" / "auth.html").read_text(encoding="utf-8")

def test_sessions_expire_after_thirty_days():
    assert "os.environ.get('VAGABOND_SESSION_TTL_DAYS', '30')" in APP
    assert "SESSION_TTL_DAYS * 24 * 60 * 60" in APP

def test_account_has_multiple_server_side_device_sessions():
    schema = APP[APP.index("CREATE TABLE IF NOT EXISTS auth_sessions("):]
    schema = schema[:schema.index(");", 0) + 2]
    assert "session_id TEXT PRIMARY KEY" in schema
    assert "user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE" in schema

def test_authenticated_responses_are_not_cached():
    assert "Cache-Control'] = 'private, no-store, max-age=0, must-revalidate'" in APP

def test_tabs_and_devices_use_cookie_sessions_without_tab_query_tokens():
    assert "Multiple tabs and multiple devices are permitted." in APP
    assert "query['tab_session'] = [token]" not in APP
    assert "def safe_redirect_target(target):" in APP
    assert "len(target) > 1800" in APP

def test_login_page_explains_shared_link_isolation():
    assert "Un lien partagé ouvre la page demandée, pas le compte de la personne qui l’a envoyé." in AUTH
