"""Generate Web Push VAPID keys locally; never commit or share the private output."""
from __future__ import annotations
import base64

try:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
except ImportError as exc:
    raise SystemExit("Dépendance manquante. Installe les dépendances avec : python -m pip install -r requirements.txt") from exc

key = ec.generate_private_key(ec.SECP256R1())
private_pem = key.private_bytes(
    encoding=serialization.Encoding.PEM,
    format=serialization.PrivateFormat.PKCS8,
    encryption_algorithm=serialization.NoEncryption(),
)
public_bytes = key.public_key().public_bytes(
    encoding=serialization.Encoding.X962,
    format=serialization.PublicFormat.UncompressedPoint,
)
public_key = base64.urlsafe_b64encode(public_bytes).decode("ascii").rstrip("=")
private_key_b64 = base64.b64encode(private_pem).decode("ascii")
print("VAGABOND_VAPID_PUBLIC_KEY=" + public_key)
print("VAGABOND_VAPID_PRIVATE_KEY_B64=" + private_key_b64)
print("\nIMPORTANT : colle la clé privée uniquement dans Render > Environment. Ne partage pas cette sortie et ne la pousse pas sur GitHub.")
