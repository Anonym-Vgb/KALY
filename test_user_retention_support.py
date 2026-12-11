from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / 'app.py').read_text(encoding='utf-8')
BASE = (ROOT / 'templates' / 'base.html').read_text(encoding='utf-8')
HELP = (ROOT / 'templates' / 'help_center.html').read_text(encoding='utf-8')
OWNER = (ROOT / 'templates' / 'owner_support.html').read_text(encoding='utf-8')
RETENTION = (ROOT / 'templates' / 'owner_retention.html').read_text(encoding='utf-8')
CSS = (ROOT / 'static' / 'style.css').read_text(encoding='utf-8')


def test_support_tables_and_indexes_are_in_schema():
    assert 'CREATE TABLE IF NOT EXISTS support_tickets' in APP
    assert 'CREATE TABLE IF NOT EXISTS support_ticket_messages' in APP
    assert 'idx_support_tickets_status_updated' in APP


def test_user_tickets_are_scoped_to_logged_in_user():
    assert "@app.route('/help', methods=['GET', 'POST'])" in APP
    assert "WHERE user_id=? ORDER BY updated_at DESC,id DESC LIMIT 30" in APP
    assert "WHERE id=? AND user_id=?" in APP
    assert "ticket['status'] == 'closed'" in APP
    assert 'Mes demandes' in HELP


def test_support_management_is_owner_only_and_notifies_users():
    assert "@app.route('/owner/support', methods=['GET'])\n@roles_required('owner')" in APP
    assert "@app.route('/owner/support/<int:ticket_id>', methods=['POST'])\n@roles_required('owner')" in APP
    assert 'create_notification(c, ticket[\'user_id\']' in APP
    assert 'notify_owner_action(c' in APP
    assert "metrics.open_support_tickets" in RETENTION
    assert "url_for('owner_support_tickets')" in BASE
    assert 'Enregistrer et notifier' in OWNER


def test_help_styles_support_dark_mode_and_small_screens():
    assert '.help-layout' in CSS
    assert ':root[data-theme="dark"] .help-hero' in CSS
    assert '@media(max-width:560px)' in CSS
