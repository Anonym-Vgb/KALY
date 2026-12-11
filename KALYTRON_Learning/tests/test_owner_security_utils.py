"""Standalone security-helper tests; these do not require the Flask app/database."""
import unittest

from owner_security_utils import (
    consume_recovery_code,
    decrypt_owner_payload,
    encrypt_owner_payload,
    generate_recovery_codes,
    generate_totp_secret,
    otpauth_uri,
    protect_totp_secret,
    reveal_totp_secret,
    totp_code,
    verify_totp,
)


class OwnerSecurityUtilsTests(unittest.TestCase):
    def test_totp_matches_rfc6238_sha1_vector(self):
        # RFC 6238 Appendix B, SHA-1, 8-digit token, timestamp 59.
        secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
        self.assertEqual(totp_code(secret, 59, step=30, digits=8), "94287082")

    def test_generated_totp_verifies_and_wrong_code_does_not(self):
        secret = generate_totp_secret()
        instant = 1_800_000_000
        code = totp_code(secret, instant)
        self.assertTrue(verify_totp(secret, code, at=instant))
        self.assertFalse(verify_totp(secret, "not-a-code", at=instant))
        self.assertFalse(verify_totp(secret, "12345", at=instant))

    def test_recovery_code_is_one_time_and_case_insensitive(self):
        clear, hashes = generate_recovery_codes(10, "test-pepper")
        self.assertEqual(len(clear), 10)
        self.assertEqual(len(hashes), 10)
        self.assertTrue(all(len(code) == 17 and code[8] == "-" for code in clear))
        ok, remaining = consume_recovery_code(clear[0].lower(), hashes, "test-pepper")
        self.assertTrue(ok)
        self.assertEqual(len(remaining), 9)
        ok_again, after_again = consume_recovery_code(clear[0], remaining, "test-pepper")
        self.assertFalse(ok_again)
        self.assertEqual(after_again, remaining)

    def test_invalid_recovery_code_does_not_consume_anything(self):
        clear, hashes = generate_recovery_codes(3, "test-pepper")
        ok, remaining = consume_recovery_code("AAAA-BBBB", hashes, "test-pepper")
        self.assertFalse(ok)
        self.assertEqual(remaining, hashes)
        self.assertEqual(len(clear), 3)

    def test_totp_seed_is_encrypted_and_requires_stable_master_secret(self):
        seed = "JBSWY3DPEHPK3PXP"
        saved = protect_totp_secret(seed, "stable-deployment-secret")
        self.assertTrue(saved.startswith("fernet:v1:"))
        self.assertNotIn(seed, saved)
        self.assertEqual(reveal_totp_secret(saved, "stable-deployment-secret"), seed)
        self.assertEqual(reveal_totp_secret(saved, "different-secret"), "")

    def test_one_time_recovery_display_payload_is_encrypted_at_rest(self):
        payload = '["ABCD-EFGH", "1234-5678"]'
        encrypted = encrypt_owner_payload(payload, "stable-deployment-secret")
        self.assertNotIn(payload, encrypted)
        self.assertTrue(encrypted.startswith("fernet:v1:"))
        self.assertEqual(decrypt_owner_payload(encrypted, "stable-deployment-secret"), payload)

    def test_otpauth_uri_contains_setup_metadata(self):
        uri = otpauth_uri("JBSWY3DPEHPK3PXP", "owner", "Campus Numerique")
        self.assertTrue(uri.startswith("otpauth://totp/"))
        self.assertIn("secret=JBSWY3DPEHPK3PXP", uri)
        self.assertIn("issuer=Campus%20Numerique", uri)
        self.assertIn("digits=6", uri)


if __name__ == "__main__":
    unittest.main()
