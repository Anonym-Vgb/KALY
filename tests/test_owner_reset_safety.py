from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_reset_is_owner_only_and_requires_post_confirmation():
    source = (ROOT / 'app.py').read_text(encoding='utf-8')
    route = source.split("@app.route('/owner/reset-campus'", 1)[1].split("@app.route('/owner/control-center'", 1)[0]
    assert "methods=['GET', 'POST']" in route
    assert "@roles_required('owner')" in route
    assert "secrets.compare_digest(supplied_pin, configured_pin)" in route
    assert "confirmation != 'REINITIALISER LE CAMPUS'" in route
    assert "VAGABOND_OWNER_REGISTRATION_PIN" in route


def test_reset_preserves_owner_and_global_settings_but_clears_operational_tables():
    source = (ROOT / 'app.py').read_text(encoding='utf-8')
    helper = source.split('def _owner_reset_database(c):', 1)[1].split('def _purge_reset_media_files():', 1)[0]
    assert "preserved = {'users', 'app_settings', 'owner_security_settings'}" in helper
    assert 'TRUNCATE TABLE ' in helper
    assert 'DELETE FROM "' in helper


def test_reset_purges_uploaded_media_and_revokes_sessions():
    source = (ROOT / 'app.py').read_text(encoding='utf-8')
    route = source.split("@app.route('/owner/reset-campus'", 1)[1].split("@app.route('/owner/control-center'", 1)[0]
    assert '_purge_reset_media_files()' in route
    assert 'session.clear()' in route
    assert 'activity_log' in route


def test_owner_control_center_links_to_reset_page_and_explains_irreversible_action():
    center = (ROOT / 'templates' / 'owner_control_center.html').read_text(encoding='utf-8')
    page = (ROOT / 'templates' / 'owner_reset_campus.html').read_text(encoding='utf-8')
    assert "url_for('owner_reset_campus')" in center
    assert 'Action irréversible' in page
    assert 'csrf_token()' in page
    assert 'REINITIALISER LE CAMPUS' in page
