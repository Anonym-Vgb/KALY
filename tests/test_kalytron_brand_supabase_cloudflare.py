from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

def test_supabase_auth_is_server_side_and_new_users_are_linked():
    source = (ROOT / "app.py").read_text(encoding="utf-8")
    assert "SUPABASE_URL" in source and "SUPABASE_ANON_KEY" in source
    assert "_supabase_signup" in source and "_supabase_password_login" in source
    assert "supabase_user_id" in source and "ALTER TABLE users ADD COLUMN email" in source
    assert "service_role" not in source

def test_cloudflare_worker_proxies_without_caching_authenticated_requests():
    worker = (ROOT / "cloudflare" / "worker.js").read_text(encoding="utf-8")
    assert "env.ORIGIN_URL" in worker
    assert "X-Forwarded-Host" in worker and "X-Forwarded-Proto" in worker
    assert "no-store, private" in worker

def test_visible_brand_is_kalytron_learning():
    base = (ROOT / "templates" / "base.html").read_text(encoding="utf-8")
    auth = (ROOT / "templates" / "auth.html").read_text(encoding="utf-8")
    manifest = (ROOT / "static" / "manifest.webmanifest").read_text(encoding="utf-8")
    assert "KALYTRON" in base and "KALYTRON" in auth and "KALYTRON Learning" in manifest
    assert "Campus Numérique" not in base and "Campus Numérique" not in auth
