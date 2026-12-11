from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_wallet_transfer_has_server_side_validation_and_atomic_ledger():
    app = (ROOT / 'app.py').read_text(encoding='utf-8')
    assert "@app.route('/wallet/transfer', methods=['POST'])" in app
    assert "c.execute('BEGIN IMMEDIATE')" in app
    assert "token_balance-? WHERE id=? AND token_balance>=?" in app
    assert "token_transfer_sent" in app
    assert "token_transfer_received" in app
    assert "wallet_restriction(c,g.user['id'])" in app
    assert "recipient['id']==g.user['id']" in app


def test_wallet_ui_explains_irreversible_transfer_and_shows_history():
    template = (ROOT / 'templates' / 'wallet.html').read_text(encoding='utf-8')
    assert 'Historique des transferts internes' in template
    assert 'irréversible' in template
    assert "url_for('transfer_tokens')" in template
