"""Contract checks for optional owner MFA and trusted tutor course-review exemptions."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class TrustedTutorAndOptionalMfaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = (ROOT / 'app.py').read_text(encoding='utf-8')
        cls.security_template = (ROOT / 'templates' / 'owner_security.html').read_text(encoding='utf-8')
        cls.trusted_template = (ROOT / 'templates' / 'owner_trusted_tutors.html').read_text(encoding='utf-8')
        cls.control = (ROOT / 'templates' / 'owner_control_center.html').read_text(encoding='utf-8')

    def test_mfa_is_disabled_by_default_and_optional_gate(self):
        self.assertIn("enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0,1))", self.app)
        self.assertIn('# MFA is optional. When disabled, the owner keeps full access', self.app)
        self.assertIn("if enabled:", self.app)
        self.assertIn('tu conserves l’accès à toutes les fonctions du propriétaire', self.security_template)

    def test_trusted_tutor_table_and_eligibility_require_approved_tutor(self):
        self.assertIn('CREATE TABLE IF NOT EXISTS trusted_tutors', self.app)
        self.assertIn("u.role='teacher'", self.app)
        self.assertIn("u.status='approved' AND p.status='approved'", self.app)
        self.assertIn('def is_trusted_tutor(c, user_id):', self.app)

    def test_trusted_tutor_management_is_owner_only_and_audited(self):
        self.assertIn("@app.route('/owner/trusted-tutors', methods=['GET', 'POST'])", self.app)
        self.assertIn("@roles_required('owner')\n@owner_step_up_required\ndef owner_trusted_tutors", self.app)
        self.assertIn("log_action('trusted_tutor_added'", self.app)
        self.assertIn("log_action('trusted_tutor_revoked'", self.app)
        self.assertIn("url_for('owner_trusted_tutors')", self.control)

    def test_trust_skips_only_manual_course_review_and_keeps_fee_and_file_checks(self):
        self.assertIn("trusted_tutor = bool(g.user['role'] == 'teacher' and is_trusted_tutor", self.app)
        self.assertIn("status='published',published_at=?,reviewed_by=NULL", self.app)
        self.assertIn("UPDATE shared_media_assets SET status='certified'", self.app)
        self.assertIn("UPDATE users SET token_balance=token_balance-?", self.app)
        self.assertIn("if not (UPLOADS / attached['stored_name']).is_file()", self.app)
        self.assertIn('Les frais normaux de soumission en jetons restent appliqués', self.trusted_template)
        self.assertIn('Les contrôles d’accès, les restrictions de portefeuille', self.trusted_template)

    def test_trust_revocation_returns_future_submissions_to_manual_review(self):
        self.assertIn("elif action == 'revoke':", self.app)
        self.assertIn("SET active=0,revoked_at=? WHERE tutor_id=? AND active=1", self.app)
        self.assertIn('Les prochaines soumissions seront examinées manuellement', self.app)


if __name__ == '__main__':
    unittest.main()
