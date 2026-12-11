"""Static release contracts for changes that cannot be imported without Flask installed."""
from pathlib import Path
import ast

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / 'app.py'


def test_app_source_parses_and_uses_multi_device_thirty_day_session_ttl():
    source = APP.read_text(encoding='utf-8')
    ast.parse(source)
    assert "os.environ.get('VAGABOND_SESSION_TTL_DAYS', '30')" in source
    assert 'SESSION_TTL_DAYS * 24 * 60 * 60' in source
    assert 'PERMANENT_SESSION_LIFETIME=timedelta(seconds=SESSION_TTL_SECONDS)' in source
    assert 'Ta session a expiré après 30 jours d’inactivité.' in source
    assert 'CREATE TABLE IF NOT EXISTS auth_sessions(' in source
    assert 'Multiple tabs and multiple devices are permitted.' in source


def test_registration_is_pending_until_explicit_approval_and_not_publicly_enumerable():
    source = APP.read_text(encoding='utf-8')
    template = (ROOT / 'templates' / 'registration_tracking.html').read_text(encoding='utf-8')
    assert "status='approved' if wants_owner else 'pending'" in source
    assert "WHERE id=? AND status='pending'" in source
    assert "password=request.form.get('password','')" in source
    assert 'verify_account_password(user,password)' in source
    assert 'name="password"' in template
    assert "application={'username':user['username']" in source
    assert 'activate_login_session' not in source[source.index("def track_registration():"):source.index("@app.route('/account-status')")]


def test_login_rate_limit_stores_only_a_keyed_digest_and_uses_retry_after():
    source = APP.read_text(encoding='utf-8')
    assert 'CREATE TABLE IF NOT EXISTS login_attempt_limits' in source
    assert "hashlib.sha256(material.encode('utf-8')).hexdigest()" in source
    assert 'if failures >= 5' in source
    assert "response.headers['Retry-After']" in source


def test_private_maintenance_endpoint_requires_a_strong_bearer_secret():
    source = APP.read_text(encoding='utf-8')
    assert "os.environ.get('VAGABOND_CRON_SECRET', '').strip()" in source
    assert 'if len(secret) < 32' in source
    assert 'secrets.compare_digest(supplied, expected)' in source
    assert "@app.route('/internal/maintenance',methods=['POST'])" in source
    assert "request.endpoint == 'internal_maintenance'" in source
    assert 'ORDER BY COALESCE(lesson_ends_at,student_room_expires_at),id LIMIT ?' in source


def test_storage_warning_never_trusts_tmp_path_as_durable():
    source = APP.read_text(encoding='utf-8')
    assert "'state':'ephemeral_or_unverified'" in source
    assert 'A declaration must never override a path that is known to be ephemeral.' in source
    assert "'/tmp'" in source
    assert "Durabilité des fichiers privés et médias" in source


def test_management_monitoring_is_five_second_non_full_page_polling():
    for name in ('base.html', 'admin_monitoring.html', 'owner_live_surveillance.html'):
        source = (ROOT / 'templates' / name).read_text(encoding='utf-8')
        assert '5000' in source, name
    source = (ROOT / 'templates' / 'base.html').read_text(encoding='utf-8')
    assert 'window.__campusMutationPendingCount' in source
    assert 'session_ttl_seconds' in source


def test_render_blueprint_declares_operational_secrets_and_upload_limit():
    source = (ROOT / 'render.yaml').read_text(encoding='utf-8')
    assert 'key: DATABASE_URL' in source
    assert 'key: VAGABOND_CRON_SECRET' in source
    assert "value: '160'" in source


def test_docs_mark_render_tmp_storage_as_a_blocker_for_sensitive_production_data():
    source = (ROOT / 'docs' / 'deploiement' / 'DEPLOYMENT_WEB.md').read_text(encoding='utf-8')
    assert 'Render Free' in source
    assert 'stockage durable' in source
    assert '/internal/maintenance' in source
    assert 'Test de déploiement obligatoire' in source


def test_request_size_policy_limits_regular_posts_and_allows_bounded_media_routes():
    source = APP.read_text(encoding='utf-8')
    assert "_STANDARD_REQUEST_BYTES = 16 * 1024 * 1024" in source
    assert "_CHAT_REQUEST_BYTES = 55 * 1024 * 1024" in source
    assert "_COURSE_MEDIA_REQUEST_BYTES = 155 * 1024 * 1024" in source
    assert "def apply_request_size_policy():" in source
    assert "request.max_content_length = cap" in source
    assert "limite pour cette fonctionnalité" in source
