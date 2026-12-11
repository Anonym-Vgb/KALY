"""Contract checks for the owner-control upgrade, without importing Flask app state."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class OwnerOperationsContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = (ROOT / "app.py").read_text(encoding="utf-8")
        cls.security_template = (ROOT / "templates" / "owner_security.html").read_text(encoding="utf-8")
        cls.operations_template = (ROOT / "templates" / "owner_operations.html").read_text(encoding="utf-8")
        cls.control_template = (ROOT / "templates" / "owner_system_control.html").read_text(encoding="utf-8")
        cls.base = (ROOT / "templates" / "base.html").read_text(encoding="utf-8")

    def test_owner_security_table_migrates_existing_deployments(self):
        self.assertIn("CREATE TABLE IF NOT EXISTS owner_security_settings", self.app)
        self.assertIn("ALTER TABLE owner_security_settings ADD COLUMN recovery_display_once", self.app)
        self.assertIn("ALTER TABLE owner_security_settings ADD COLUMN mfa_failed_attempts", self.app)
        self.assertIn("ALTER TABLE owner_security_settings ADD COLUMN mfa_blocked_until", self.app)

    def test_totp_seed_is_encrypted_before_database_storage(self):
        self.assertIn("protect_totp_secret", self.app)
        self.assertIn("protect_totp_secret", (ROOT / "owner_security_utils.py").read_text(encoding="utf-8"))
        self.assertIn("protect_totp_secret(pending, APP_SECRET)", self.app)

    def test_recovery_display_is_not_stored_in_cookie_session(self):
        self.assertNotIn("owner_recovery_codes_once", self.app)
        self.assertIn("recovery_display_once='',updated_at=?", self.app)
        self.assertIn("encrypt_owner_payload(json.dumps(clear_codes), APP_SECRET)", self.app)

    def test_mfa_bootstrap_requires_stable_render_secret(self):
        self.assertIn("not os.environ.get('VAGABOND_SECRET_KEY', '').strip()", self.app)
        self.assertIn("Configure d’abord VAGABOND_SECRET_KEY", self.app)
        self.assertIn("VAGABOND_SECRET_KEY</code> est définie", self.security_template)

    def test_mfa_bootstrap_requires_owner_password_and_registration_pin(self):
        self.assertIn("owner_registration_pin_ready()", self.app)
        self.assertIn("secrets.compare_digest(supplied_pin, OWNER_REGISTRATION_PIN)", self.app)
        self.assertIn('name="owner_pin"', self.security_template)
        self.assertIn('name="password"', self.security_template)

    def test_owner_keeps_full_control_when_optional_mfa_is_disabled(self):
        self.assertIn("# MFA is optional. When disabled, the owner keeps full access", self.app)
        self.assertIn("if enabled:", self.app)
        self.assertNotIn("Active la double authentification avant d’accéder aux opérations privilégiées", self.app)
        self.assertIn("La double authentification est facultative", self.security_template)

    def test_failed_mfa_attempts_trigger_persistent_lockout(self):
        self.assertIn("mfa_blocked_until", self.app)
        self.assertIn("time.time() + 900", self.app)
        self.assertIn("Retry-After", self.app)

    def test_sensitive_owner_exports_require_recent_mfa_when_enabled(self):
        self.assertIn("sensitive_export = request.endpoint in {'owner_finance_csv', 'owner_activity_csv'}", self.app)
        self.assertIn("@owner_step_up_required\ndef owner_finance_csv", self.app)
        self.assertIn("@owner_step_up_required\ndef owner_activity_csv", self.app)

    def test_owner_dashboard_links_to_all_new_controls(self):
        self.assertIn("url_for('owner_operations')", self.base)
        self.assertIn("url_for('owner_security')", self.base)
        self.assertIn("url_for('owner_system_control')", self.base)
        self.assertIn("Exporter les finances CSV", self.operations_template)
        self.assertIn("Mode maintenance", self.control_template)
        self.assertIn("Vérifier et configurer la double authentification", self.security_template)

    def test_dependencies_include_totp_seed_encryption_library(self):
        requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8")
        self.assertIn("cryptography>=", requirements)


if __name__ == "__main__":
    unittest.main()
