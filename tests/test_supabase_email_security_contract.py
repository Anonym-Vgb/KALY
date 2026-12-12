from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / 'app.py').read_text(encoding='utf-8')
AUTH = (ROOT / 'templates' / 'auth.html').read_text(encoding='utf-8')
RESET = (ROOT / 'templates' / 'reset_password.html').read_text(encoding='utf-8')
SECURITY = (ROOT / 'templates' / 'account_security.html').read_text(encoding='utf-8')


def test_email_confirmation_is_not_an_app_activation_gate():
    assert 'SUPABASE_REQUIRE_EMAIL_CONFIRMATION' in APP  # legacy flag is documented as ignored
    assert 'Email confirmation is deliberately disabled for this release' in APP
    assert "user.get('email_confirmed_at') or user.get('confirmed_at')" not in APP
    assert 'désactive « Confirm Email »' in APP


def test_recovery_and_resend_use_supabase_redirects():
    assert "_supabase_auth_request('recover'" in APP
    assert "redirect_path='/reset-password'" in APP
    assert "_supabase_auth_request('resend'" in APP
    assert "redirect_path='/login'" in APP


def test_reset_password_updates_supabase_with_bearer_access_token():
    assert "@app.route('/auth/password/update', methods=['POST'])" in APP
    assert "method='PUT', access_token=access_token" in APP
    assert "type!=='recovery'" in RESET
    assert "X-CSRFToken" in RESET


def test_login_offers_password_recovery_without_email_activation_flow():
    assert "url_for('forgot_password')" in AUTH
    assert "url_for('resend_confirmation')" not in AUTH
    assert "url_for('resend_confirmation')" in SECURITY


def test_authenticated_account_can_change_password():
    assert "@app.route('/account/security', methods=['GET', 'POST'])" in APP
    assert "_supabase_password_login(str(account['email'] or ''), current_password, include_session=True)" in APP
    assert "url_for('account_security')" in (ROOT / 'templates' / 'base.html').read_text(encoding='utf-8')
    assert "confirm_password" in SECURITY
