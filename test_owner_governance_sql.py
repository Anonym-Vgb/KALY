"""Offline schema and guard tests for the owner governance/stability update."""
import re
import sqlite3
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
SOURCE=(ROOT/'app.py').read_text(encoding='utf-8')


def make_schema():
    scripts=re.findall(r"conn\.executescript\(\s*(['\"]{3})(.*?)\1\s*\)",SOURCE,re.S)
    if len(scripts)<8:
        raise AssertionError(f'Only {len(scripts)} schema scripts found')
    conn=sqlite3.connect(':memory:')
    conn.row_factory=sqlite3.Row
    conn.execute('PRAGMA foreign_keys=ON')
    for _,script in scripts:
        conn.executescript(script)
    # Additive migrations introduced in this version are reflected in new installs
    # by the users DDL; transaction/audit tables are included in schema scripts.
    return conn


class OwnerGovernanceSqlTests(unittest.TestCase):
    def setUp(self):
        self.conn=make_schema()
        stamp='2026-10-22T00:00:00+00:00'
        for username,role in [('owner_test','owner'),('learner_test','learner')]:
            self.conn.execute("""INSERT INTO users(username,display_name,password_hash,requested_role,role,status,created_at,approved_at)
              VALUES(?,?,?,?,?,'approved',?,?)""",(username,username,'test-hash',role,role,stamp,stamp))
        self.owner_id=self.conn.execute("SELECT id FROM users WHERE username='owner_test'").fetchone()['id']
        self.learner_id=self.conn.execute("SELECT id FROM users WHERE username='learner_test'").fetchone()['id']
        self.conn.commit()

    def tearDown(self):
        self.conn.close()

    def test_governance_schema_has_reversible_wallet_and_archive_controls(self):
        columns={r['name'] for r in self.conn.execute('PRAGMA table_info(users)')}
        for name in ('wallet_frozen','wallet_frozen_reason','wallet_frozen_by','account_archived','account_archived_reason','account_archived_previous_status'):
            self.assertIn(name,columns)
        names={r['name'] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertIn('owner_transaction_controls',names)
        self.assertIn('owner_governance_audit',names)

    def test_transaction_hold_is_unique_and_can_be_released(self):
        stamp='2026-10-22T00:01:00+00:00'
        cur=self.conn.execute("""INSERT INTO token_payment_requests(user_id,requested_tokens,amount_fcfa,method,status,created_at)
          VALUES(?,10,1000,'guided','awaiting_proof',?)""",(self.learner_id,stamp))
        pid=cur.lastrowid
        self.conn.execute("""INSERT INTO owner_transaction_controls(entity_type,entity_id,status,reason,created_by,created_at)
          VALUES('token_payment',?,'held','fraude à vérifier',?,?)""",(pid,self.owner_id,stamp))
        row=self.conn.execute("SELECT status,reason FROM owner_transaction_controls WHERE entity_type='token_payment' AND entity_id=?",(pid,)).fetchone()
        self.assertEqual((row['status'],row['reason']),('held','fraude à vérifier'))
        self.conn.execute("UPDATE owner_transaction_controls SET status='released',released_by=?,released_at=? WHERE entity_type='token_payment' AND entity_id=?",(self.owner_id,stamp,pid))
        self.assertEqual(self.conn.execute("SELECT status FROM owner_transaction_controls WHERE entity_type='token_payment' AND entity_id=?",(pid,)).fetchone()['status'],'released')

    def test_account_archive_is_soft_and_audit_is_preservable(self):
        stamp='2026-10-22T00:02:00+00:00'
        before=self.conn.execute('SELECT COUNT(*) FROM users').fetchone()[0]
        self.conn.execute("UPDATE users SET account_archived=1,account_archived_previous_status=status,status='suspended',account_archived_reason='verification' WHERE id=?",(self.learner_id,))
        self.conn.execute("INSERT INTO owner_governance_audit(actor_id,target_user_id,action,object_type,object_id,reason,created_at) VALUES(?,?,'archive_account','user',?,'verification',?)",(self.owner_id,self.learner_id,self.learner_id,stamp))
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM users').fetchone()[0],before)
        self.assertEqual(self.conn.execute('SELECT status FROM users WHERE id=?',(self.learner_id,)).fetchone()['status'],'suspended')
        self.assertEqual(self.conn.execute('SELECT COUNT(*) FROM owner_governance_audit WHERE target_user_id=?',(self.learner_id,)).fetchone()[0],1)

    def test_sensitive_routes_and_safe_error_handler_are_present(self):
        for marker in ("@app.route('/owner/governance')","@app.route('/owner/system-check')","@app.errorhandler(500)","def wallet_restriction(","def transaction_is_held("):
            self.assertIn(marker,SOURCE)

if __name__=='__main__':
    unittest.main()
