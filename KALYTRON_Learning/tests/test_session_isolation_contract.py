from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app.py").read_text(encoding="utf-8")
AUTH = (ROOT / "templates" / "auth.html").read_text(encoding="utf-8")

def test_session_idle_limit_is_five_minutes():
    assert "SESSION_TTL_SECONDS = 5 * 60" in APP

def test_account_has_one_server_side_login_session():
    schema = APP[APP.index("CREATE TABLE IF NOT EXISTS login_sessions("):]
    schema = schema[:schema.index(");", 0) + 2]
    assert "user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE" in schema

def test_authenticated_responses_are_not_cached():
    assert "Cache-Control'] = 'private, no-store, max-age=0, must-revalidate'" in APP

def test_tab_marker_is_checked_and_propagated():
    assert "secrets.compare_digest(str(tab_candidate), str(expected_tab))" in APP
    assert "query['tab_session'] = [token]" in APP

def test_login_page_explains_shared_link_isolation():
    assert "Un lien partagé ouvre la page demandée, pas le compte de la personne qui l’a envoyé." in AUTH
