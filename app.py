from __future__ import annotations
import csv, io, os, secrets, sqlite3, json, mimetypes, re, hashlib, time, html, shutil, base64, math, random, threading
import xml.etree.ElementTree as ET, zipfile
import queue
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from datetime import datetime, timedelta, timezone
from pathlib import Path
from functools import wraps
from concurrent.futures import ThreadPoolExecutor, wait
from flask import Flask, Response, abort, flash, g, jsonify, make_response, redirect, render_template, request, session, stream_with_context, url_for, send_file
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename
from werkzeug.middleware.proxy_fix import ProxyFix
from PIL import Image, ImageOps, UnidentifiedImageError
from urllib.parse import urlparse, parse_qs, urlencode, urlsplit, urlunsplit
from database import connect_database, using_postgres
from owner_security_utils import (generate_totp_secret, verify_totp, generate_recovery_codes, consume_recovery_code, otpauth_uri, protect_totp_secret, reveal_totp_secret, encrypt_owner_payload, decrypt_owner_payload)
from class_session_service import parse_class_schedule, normalize_class_invite_ids, validate_class_duration

BASE = Path(__file__).resolve().parent
DATA = Path(os.environ.get('VAGABOND_DATA_DIR', BASE / 'data')); DATA.mkdir(parents=True, exist_ok=True)
UPLOADS = Path(os.environ.get('VAGABOND_UPLOADS_DIR', BASE / 'uploads')); UPLOADS.mkdir(parents=True, exist_ok=True)
PRIVATE_UPLOADS = DATA / 'private_records'; PRIVATE_UPLOADS.mkdir(parents=True, exist_ok=True)
DB_PATH = Path(os.environ.get('VAGABOND_DB', DATA / 'vagabond_city.sqlite3'))
DB_PATH.parent.mkdir(parents=True, exist_ok=True)
APP_SECRET = os.environ.get('VAGABOND_SECRET_KEY')
if not APP_SECRET:
    secret_file = DATA / '.secret_key'
    if secret_file.exists(): APP_SECRET = secret_file.read_text(encoding='utf-8').strip()
    else:
        APP_SECRET = secrets.token_urlsafe(48); secret_file.write_text(APP_SECRET, encoding='utf-8')
# Standard persistent account sessions: independent per device, with a configurable idle limit.
# Default 30 days; clamp the setting to a safe 1–90 day range.
try:
    SESSION_TTL_DAYS = int(os.environ.get('VAGABOND_SESSION_TTL_DAYS', '30'))
except (TypeError, ValueError):
    SESSION_TTL_DAYS = 30
SESSION_TTL_DAYS = max(1, min(90, SESSION_TTL_DAYS))
SESSION_TTL_SECONDS = SESSION_TTL_DAYS * 24 * 60 * 60
try:
    _MAX_REQUEST_MB = int(os.environ.get('VAGABOND_MAX_CONTENT_LENGTH_MB', '160'))
except (TypeError, ValueError):
    _MAX_REQUEST_MB = 160
_MAX_REQUEST_MB = max(16, min(200, _MAX_REQUEST_MB))
app = Flask(__name__)
# Trust one Cloudflare Worker reverse-proxy hop only when explicitly enabled by the host.
if os.environ.get('VAGABOND_TRUST_PROXY', '0').strip() == '1':
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
app.config.update(SECRET_KEY=APP_SECRET, MAX_CONTENT_LENGTH=_MAX_REQUEST_MB*1024*1024,
                  SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax',
                  SESSION_COOKIE_NAME='vagabond_city_session', SESSION_REFRESH_EACH_REQUEST=False,
                  PERMANENT_SESSION_LIFETIME=timedelta(seconds=SESSION_TTL_SECONDS),
                  SESSION_COOKIE_SECURE=os.environ.get('VAGABOND_HTTPS', '0') == '1')

# Restrict ordinary requests separately from routes that genuinely accept media.
# Flask 3.1 supports request-scoped max_content_length; setting it in the first
# before_request hook ensures form/file parsing happens after the correct cap is set.
_STANDARD_REQUEST_BYTES = 16 * 1024 * 1024
_CHAT_REQUEST_BYTES = 55 * 1024 * 1024  # 50 MiB video + multipart overhead
_COURSE_MEDIA_REQUEST_BYTES = 155 * 1024 * 1024  # 150 MiB video + multipart overhead
_CHAT_UPLOAD_ENDPOINTS = {
    'group_discuss', 'community_send', 'direct_chat', 'tutor_session_message_send',
}
_LARGE_FILE_ENDPOINTS = {
    'upload_course_preview_video', 'upload_resource',
}
_MEDIUM_FILE_ENDPOINTS = {
    'group_upload', 'workspace_detail', 'workspace_upload',
}

@app.before_request
def apply_request_size_policy():
    endpoint = request.endpoint or ''
    if endpoint in _LARGE_FILE_ENDPOINTS:
        cap = min(app.config['MAX_CONTENT_LENGTH'], _COURSE_MEDIA_REQUEST_BYTES)
    elif endpoint in _CHAT_UPLOAD_ENDPOINTS or endpoint in _MEDIUM_FILE_ENDPOINTS:
        cap = min(app.config['MAX_CONTENT_LENGTH'], _CHAT_REQUEST_BYTES)
    else:
        cap = min(app.config['MAX_CONTENT_LENGTH'], _STANDARD_REQUEST_BYTES)
    request.max_content_length = cap
    return None
# Send push requests away from the page request path so broadcast notifications do not block the UI.
_PUSH_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix='vagabond-push')
_CHAT_RETENTION_LAST_CHECK = 0.0
_CHAT_RETENTION_CHECK_LOCK = threading.Lock()

# One EventSource per authenticated page; PostgreSQL NOTIFY fans events out across
# Gunicorn workers without streaming message contents or personal identifiers.
_LIVE_SUBSCRIBERS = set()
_LIVE_SUBSCRIBERS_LOCK = threading.RLock()
_LIVE_LISTENER_LOCK = threading.Lock()
_LIVE_LISTENER_STARTED = False
_LIVE_ALLOWED_TOPICS = {"calls", "chat", "notifications", "presence", "tutoring_presence",
                        "tutoring", "commerce", "accounts", "moderation", "operations",
                        "learning", "competitions", "site"}

def _broadcast_live_change(topic="site"):
    topic = topic if topic in _LIVE_ALLOWED_TOPICS else "site"
    with _LIVE_SUBSCRIBERS_LOCK:
        subscribers = tuple(_LIVE_SUBSCRIBERS)
    for subscriber in subscribers:
        try:
            subscriber.put_nowait(topic)
        except queue.Full:
            # Collapse bursts into one refresh marker rather than accumulating stale events.
            try:
                while True: subscriber.get_nowait()
            except queue.Empty:
                pass
            try: subscriber.put_nowait(topic)
            except queue.Full: pass

def _postgres_live_listener_loop():
    """One LISTEN connection per web worker; all page streams share its notifications."""
    while True:
        connection = None
        try:
            import psycopg
            database_url = os.environ.get("DATABASE_URL", "").strip()
            if not database_url:
                return
            if database_url.startswith("postgres://"):
                database_url = "postgresql://" + database_url[len("postgres://"):]
            connection = psycopg.connect(database_url, autocommit=True, connect_timeout=8,
                                         application_name="campus-live-listener")
            connection.execute("LISTEN campus_live_changes")
            for notification in connection.notifies(timeout=10.0, stop_after=1):
                _broadcast_live_change(getattr(notification, "payload", "site"))
        except Exception as exc:
            app.logger.warning("Campus live listener reconnecting (%s)", type(exc).__name__)
            time.sleep(2)
        finally:
            if connection is not None:
                try: connection.close()
                except Exception: pass

def _ensure_live_listener():
    global _LIVE_LISTENER_STARTED
    if not using_postgres():
        return
    with _LIVE_LISTENER_LOCK:
        if _LIVE_LISTENER_STARTED:
            return
        _LIVE_LISTENER_STARTED = True
        threading.Thread(target=_postgres_live_listener_loop, name="campus-live-listener", daemon=True).start()

def _live_topic_for_request_path(path):
    path = str(path or "")
    if "/live/call" in path or "/api/live/calls" in path: return "calls"
    if any(part in path for part in ("/messages", "/community", "/workspace", "/duel", "/competition-room")): return "chat"
    if any(part in path for part in ("/tutor", "/session", "/subscription")): return "tutoring"
    if any(part in path for part in ("/commerce", "/wallet", "/payment", "/cashout", "/payout", "/marketplace")): return "commerce"
    if any(part in path for part in ("/media-review", "/moderation", "/reports", "/complaints")): return "moderation"
    if any(part in path for part in ("/notification", "/unread-counts")): return "notifications"
    if any(part in path for part in ("/presence", "/account", "/user")): return "presence"
    return "site"

ROLES = {'owner':'Propriétaire', 'admin':'Administrateur', 'teacher':'Tuteur', 'learner':'Étudiant'}
# Never ship a public owner-registration PIN. Configure VAGABOND_OWNER_REGISTRATION_PIN in the environment.
OWNER_REGISTRATION_PIN = os.environ.get('VAGABOND_OWNER_REGISTRATION_PIN', '').strip()
OWNER_PIN_MIN_LENGTH = 10

# Supabase Auth is the identity provider when both public Auth settings are present.
# The campus database continues to own application roles, approvals and learning data.
SUPABASE_URL = os.environ.get('SUPABASE_URL', '').strip().rstrip('/')
# Accept both Supabase's legacy anon key variable and the newer publishable-key name.
SUPABASE_ANON_KEY = (os.environ.get('SUPABASE_ANON_KEY', '').strip()
                     or os.environ.get('SUPABASE_PUBLISHABLE_KEY', '').strip())

# TURN provider configuration. ExpressTURN's free dashboard credentials are
# static long-term credentials (the Secret Key / temporary-credential flow is
# Premium). Keep them in Render environment variables, never in source files.
EXPRESSTURN_SERVER = os.environ.get('EXPRESSTURN_SERVER', 'free.expressturn.com:3478').strip()
EXPRESSTURN_USERNAME = os.environ.get('EXPRESSTURN_USERNAME', '').strip()
EXPRESSTURN_PASSWORD = os.environ.get('EXPRESSTURN_PASSWORD', '').strip()

# Optional Metered provider remains available as a fallback option. Its API key
# is server-only; the app issues the returned short-lived ICE credentials.
METERED_APP_NAME = os.environ.get('METERED_APP_NAME', '').strip().lower()
METERED_TURN_API_KEY = os.environ.get('METERED_TURN_API_KEY', '').strip()
_TURN_ICE_CACHE = {}
_TURN_ICE_CACHE_LOCK = threading.Lock()


def supabase_auth_configured():
    return bool(SUPABASE_URL and SUPABASE_ANON_KEY)


def supabase_auth_partially_configured():
    return bool(SUPABASE_URL) != bool(SUPABASE_ANON_KEY)


def _supabase_redirect_target(path):
    """Build an allow-listed application redirect for Supabase email actions."""
    origin = (os.environ.get('SUPABASE_REDIRECT_URL', '').strip()
              or os.environ.get('APP_ORIGIN', '').strip()
              or request.url_root.rstrip('/'))
    parsed = urlsplit(origin)
    if parsed.scheme not in {'https', 'http'} or not parsed.netloc:
        return ''
    if parsed.scheme != 'https' and parsed.hostname not in {'localhost', '127.0.0.1'}:
        return ''
    target_path = path if str(path).startswith('/') else '/' + str(path)
    return urlunsplit((parsed.scheme, parsed.netloc, target_path, '', ''))


def _supabase_auth_request(endpoint, payload, method='POST', access_token=None, redirect_path=None):
    """Call Supabase Auth REST with the publishable key; never log credentials/tokens."""
    if not supabase_auth_configured():
        raise RuntimeError('Supabase Auth n’est pas configuré sur le serveur.')
    flow = endpoint.split('?', 1)[0].strip('/').casefold()
    url = SUPABASE_URL + '/auth/v1/' + endpoint.lstrip('/')
    # Supabase sends confirmation, recovery and resend links to these app-owned pages.
    if redirect_path is None:
        redirect_path = {'signup': '/login', 'resend': '/login', 'recover': '/reset-password'}.get(flow)
    if redirect_path:
        redirect_target = _supabase_redirect_target(redirect_path)
        if redirect_target:
            from urllib.parse import quote
            url += ('&' if '?' in url else '?') + 'redirect_to=' + quote(redirect_target, safe='')
    body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
    headers = {
        'apikey': SUPABASE_ANON_KEY,
        'Content-Type': 'application/json',
        'Accept': 'application/json',
    }
    if access_token:
        headers['Authorization'] = 'Bearer ' + str(access_token)
    req = Request(url, data=body, headers=headers, method=method.upper())
    try:
        with urlopen(req, timeout=12) as response:
            raw = response.read(1024 * 1024)
    except HTTPError as exc:
        raw = exc.read(65536)
        try:
            details = json.loads(raw.decode('utf-8', 'replace'))
        except (ValueError, TypeError):
            details = {}
        message = str(details.get('msg') or details.get('message') or details.get('error_description') or details.get('error') or '')
        code = str(details.get('code') or details.get('error_code') or '').strip().casefold()
        lowered = message.casefold()
        # Give the person configuring the project an actionable cause instead of
        # hiding every Supabase Auth rejection behind one generic error.
        if code == 'signup_disabled' or 'signup is disabled' in lowered or 'signups are disabled' in lowered:
            raise ValueError('Supabase bloque les nouvelles inscriptions : active « Allow new users to sign up » dans Authentication → Settings / General Configuration.') from None
        if code == 'email_provider_disabled' or 'email provider is disabled' in lowered:
            raise ValueError('Le fournisseur E-mail/Mot de passe est désactivé dans Supabase. Active-le dans Authentication → Sign In / Providers → Email.') from None
        if code in {'redirect_url_not_allowed', 'bad_oauth_callback', 'validation_failed'} and ('redirect' in lowered or 'url' in lowered):
            raise ValueError('Supabase refuse une redirection. Ajoute https://kaly-s4rs.onrender.com/login et https://kaly-s4rs.onrender.com/reset-password dans Authentication → URL Configuration → Redirect URLs, puis configure SUPABASE_REDIRECT_URL avec https://kaly-s4rs.onrender.com (origine seule) dans Render.') from None
        if code in {'email_address_invalid', 'email_invalid'} or 'invalid email' in lowered:
            raise ValueError('Supabase considère cette adresse e-mail comme invalide. Vérifie son orthographe et son domaine.') from None
        if code in {'over_email_send_rate_limit', 'email_rate_limit_exceeded'} or 'rate limit' in lowered or 'too many emails' in lowered:
            raise ValueError('Supabase a limité temporairement les e-mails de confirmation. Réessaie plus tard ou configure un SMTP personnalisé dans Supabase.') from None
        if code in {'email_exists', 'user_already_exists', 'identity_already_exists'} or 'already registered' in lowered or 'already been registered' in lowered or 'user already exists' in lowered:
            raise ValueError('Cette adresse e-mail possède déjà un compte Supabase. Utilise la connexion ou une autre adresse.') from None
        if code == 'email_not_confirmed' or 'not confirmed' in lowered or 'email not confirmed' in lowered:
            raise ValueError('Supabase exige encore la confirmation e-mail. Pour cette version, désactive « Confirm Email » dans Authentication → Settings afin que la validation du propriétaire reste la seule étape d’activation.') from None
        if code in {'weak_password', 'password_too_short'} or ('password' in lowered and ('weak' in lowered or 'short' in lowered)):
            raise ValueError('Le mot de passe ne respecte pas les exigences configurées dans Supabase.') from None
        if code in {'hook_rejected', 'hook_timeout', 'hook_timeout_after_retry'}:
            raise ValueError('Un contrôle Auth Supabase (hook avant création) a refusé ou interrompu cette inscription. Vérifie Authentication → Hooks et les journaux Auth.') from None
        if 'invalid login credentials' in lowered or 'invalid credentials' in lowered:
            raise ValueError('Adresse e-mail ou mot de passe incorrect.') from None
        detail = re.sub(r'(?i)(https?://|apikey|authorization|bearer)[^\s]*', '[détail masqué]', message).strip()[:220]
        suffix = f' Détail Supabase{f" ({code})" if code else ""} : {detail}' if detail else (f' Code Supabase : {code}.' if code else '')
        raise ValueError('Supabase Auth a refusé la demande.' + suffix) from None
    except (URLError, TimeoutError, OSError):
        raise RuntimeError('Supabase Auth est momentanément indisponible. Réessaie dans quelques instants.') from None
    try:
        result = json.loads(raw.decode('utf-8'))
    except (ValueError, TypeError):
        raise RuntimeError('Supabase Auth a renvoyé une réponse illisible.') from None
    return result if isinstance(result, dict) else {}


def _supabase_signup(email, password, username, display_name):
    result = _supabase_auth_request('signup', {
        'email': email,
        'password': password,
        'data': {'username': username, 'display_name': display_name},
    })
    user = result.get('user') or result
    user_id = str(user.get('id') or '').strip()
    returned_email = str(user.get('email') or email).strip().casefold()
    identities = user.get('identities')
    if isinstance(identities, list) and not identities:
        raise ValueError('Cette adresse e-mail possède déjà un compte Supabase.')
    if not user_id or not re.fullmatch(r'[0-9a-fA-F-]{32,36}', user_id):
        raise RuntimeError('Supabase n’a pas retourné un identifiant de compte exploitable. Vérifie les réglages d’inscription par e-mail.')
    return user_id, returned_email


def _supabase_password_login(email, password, include_session=False):
    result = _supabase_auth_request('token?grant_type=password', {'email': email, 'password': password})
    user = result.get('user') or {}
    user_id = str(user.get('id') or '').strip()
    if not result.get('access_token') or not user_id:
        raise ValueError('La connexion Supabase n’a pas pu être confirmée.')
    # Email confirmation is deliberately disabled for this release (the legacy
    # SUPABASE_REQUIRE_EMAIL_CONFIRMATION flag is intentionally not consulted).
    # Supabase authenticates credentials; owner approval gates campus access.
    return result if include_session else user_id


def verify_account_password(account, password):
    """Verify through Supabase for linked identities, with legacy fallback for older accounts."""
    if not account:
        return False
    supabase_id = str(account['supabase_user_id'] or '').strip() if 'supabase_user_id' in account.keys() else ''
    if supabase_id:
        if not supabase_auth_configured():
            return False
        email = str(account['email'] or '').strip() if 'email' in account.keys() else ''
        if not email:
            return False
        try:
            return secrets.compare_digest(_supabase_password_login(email, password), supabase_id)
        except (ValueError, RuntimeError) as exc:
            # Keep the normal boolean contract, but let the login form show the
            # actionable confirmation / provider error instead of a false password error.
            g.supabase_auth_error = str(exc)
            return False
    stored_hash = str(account['password_hash'] or '')
    if not stored_hash or stored_hash == '!supabase-auth-managed!':
        return False
    return check_password_hash(stored_hash, password)


def _valid_email(value):
    value = str(value or '').strip()
    return len(value) <= 254 and bool(re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value))

def owner_registration_pin_ready():
    # PIN is configured as a Render secret, never stored in source. The owner-selected
    # A configured owner PIN is accepted; common placeholders remain forbidden.
    return len(OWNER_REGISTRATION_PIN) >= OWNER_PIN_MIN_LENGTH and OWNER_REGISTRATION_PIN.lower() not in {'0209', 'password', 'changeme', 'vagabond'}

ADMIN_PERMISSION_LABELS = {
    'view_monitoring': 'Voir la surveillance en direct',
    'review_courses': 'Examiner les cours soumis',
    'manage_courses': 'Gérer les cours et les ressources',
    'manage_users': 'Gérer les rôles et statuts des comptes',
    'manage_groups': 'Valider les demandes de groupes',
    'manage_tokens': 'Traiter les demandes de jetons',
    'export_activity': 'Exporter le journal d’activité',
    'manage_enrollments': 'Gérer les accès aux cours',
    'manage_settings': 'Modifier les paramètres pédagogiques',
    'manage_competitions': 'Gérer les compétitions et défis',
    'manage_assignments': 'Créer des devoirs et gérer les corrections',
    'manage_resources': 'Publier des ressources et médias',
    'manage_tutor_profiles': 'Examiner les profils de tuteurs',
    'moderate_community': 'Modérer le chat général et examiner les messages privés signalés',
    'manage_announcements': 'Publier les annonces générales',
    'manage_news': 'Gérer la section des actualités',
    'manage_workspaces': 'Superviser les espaces de travail privés',
}
# Public-account approval remains an owner-only responsibility.
# Administrators receive no implicit permissions; the owner grants other duties explicitly.
ADMIN_DEFAULT_PERMISSIONS = set()
ADMIN_ENDPOINT_PERMISSIONS = {
    'create_course': 'manage_courses', 'edit_course': ('manage_courses', 'review_courses'), 'my_courses': 'manage_courses',
    'create_lesson': 'manage_courses', 'edit_lesson': 'manage_courses', 'upload_resource': 'manage_resources',
    'create_quiz': 'manage_courses', 'edit_quiz': ('manage_courses', 'manage_assignments'), 'create_assignment': 'manage_assignments',
    'assignment_new': 'manage_assignments', 'assignment_grade': 'manage_assignments',
    'assignment_submissions': 'manage_assignments', 'media_new': 'manage_resources',
    'group_add_member': 'manage_groups', 'manage_competition': 'manage_competitions',
    'delete_competition_question': 'manage_competitions', 'competition_grade': 'manage_competitions',
}
ALLOWED_UPLOADS = {'.pdf','.txt','.md','.csv','.json','.xml','.log','.py','.c','.html','.css','.js','.png','.jpg','.jpeg','.gif','.webp','.bmp','.docx','.doc','.pptx','.ppt','.xlsx','.xls','.mp4','.webm','.ogg','.ogv','.mp3','.wav','.m4a','.aac','.flac'}

def now(): return datetime.now(timezone.utc).isoformat(timespec='seconds')
def parse_dt(s):
    try: return datetime.fromisoformat(s)
    except (TypeError, ValueError): return datetime.now(timezone.utc)

def schedule_to_utc(raw):
    """Normalize a datetime-local form value to a timezone-aware UTC ISO string."""
    raw=(raw or '').strip()
    if not raw: return ''
    try:
        value=datetime.fromisoformat(raw)
        if value.tzinfo is None: value=value.replace(tzinfo=timezone.utc)
        else: value=value.astimezone(timezone.utc)
        return value.isoformat(timespec='seconds')
    except (TypeError,ValueError):
        return None

def utc_datetime(raw, fallback=None):
    if not raw: return fallback
    try: value=datetime.fromisoformat(raw)
    except (TypeError,ValueError): return fallback
    if value.tzinfo is None: value=value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)

def elapsed_seconds(started_at, finished_at=None):
    start=utc_datetime(started_at)
    finish=utc_datetime(finished_at,datetime.now(timezone.utc))
    if not start: return 0.0
    return max(0.0,(finish-start).total_seconds())

def seconds_left(started_at, duration_minutes):
    start=utc_datetime(started_at)
    if not start: return None
    return max(0,int((start+timedelta(minutes=max(1,int(duration_minutes or 1)))-datetime.now(timezone.utc)).total_seconds()))
def get_db():
    if 'db' not in g:
        g.db = connect_database(DB_PATH, timeout=15)
        # Both drivers expose rows by name and index through their row adapters.
        if not using_postgres():
            g.db.row_factory = sqlite3.Row
    return g.db
@app.teardown_appcontext
def close_db(exc):
    conn = g.pop('db', None)
    if conn is not None: conn.close()

def init_db():
    conn = connect_database(DB_PATH, timeout=15)
    # Gunicorn starts multiple workers; serialize PostgreSQL schema creation and
    # additive migrations so two workers cannot both ALTER the same table at once.
    if using_postgres():
        conn.execute('SELECT pg_advisory_lock(7312503265)')
    conn.execute('PRAGMA foreign_keys=ON')
    conn.executescript('''
    CREATE TABLE IF NOT EXISTS users(
      id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE COLLATE NOCASE,
      display_name TEXT NOT NULL, password_hash TEXT NOT NULL,
      email TEXT NOT NULL DEFAULT '', supabase_user_id TEXT NOT NULL DEFAULT '',
      requested_role TEXT NOT NULL DEFAULT 'learner', role TEXT NOT NULL DEFAULT 'learner',
      status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected','suspended')),
      created_at TEXT NOT NULL, approved_at TEXT, last_login_at TEXT, onboarding_completed_at TEXT,
      token_balance INTEGER NOT NULL DEFAULT 0 CHECK(token_balance>=0),
      wallet_frozen INTEGER NOT NULL DEFAULT 0 CHECK(wallet_frozen IN (0,1)), wallet_frozen_reason TEXT NOT NULL DEFAULT '',
      wallet_frozen_at TEXT DEFAULT '', wallet_frozen_by INTEGER,
      account_archived INTEGER NOT NULL DEFAULT 0 CHECK(account_archived IN (0,1)),
      account_archived_at TEXT DEFAULT '', account_archived_by INTEGER, account_archived_reason TEXT NOT NULL DEFAULT '',
      account_archived_previous_status TEXT NOT NULL DEFAULT '');
    CREATE TABLE IF NOT EXISTS user_profile_photos(
      user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
      image_base64 TEXT NOT NULL, mime_type TEXT NOT NULL DEFAULT 'image/jpeg', updated_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS user_verification_audit(
      id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      actor_id INTEGER NOT NULL REFERENCES users(id), action TEXT NOT NULL CHECK(action IN ('verified','unverified')),
      note TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_user_verification_audit_user ON user_verification_audit(user_id,created_at DESC);
    CREATE TABLE IF NOT EXISTS auth_sessions(
      session_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      started_at REAL NOT NULL, last_activity_at REAL NOT NULL DEFAULT 0);
    CREATE INDEX IF NOT EXISTS idx_auth_sessions_user_activity ON auth_sessions(user_id,last_activity_at);
    CREATE TABLE IF NOT EXISTS login_attempt_limits(
      attempt_key TEXT PRIMARY KEY, failed_attempts INTEGER NOT NULL DEFAULT 0,
      window_started_at TEXT NOT NULL, blocked_until TEXT DEFAULT '', updated_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS owner_pin_attempts(
      ip_hash TEXT PRIMARY KEY, failed_attempts INTEGER NOT NULL DEFAULT 0,
      window_started_at TEXT NOT NULL, blocked_until TEXT, updated_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS registration_status_checks(
      ip_hash TEXT PRIMARY KEY, request_count INTEGER NOT NULL DEFAULT 0,
      window_started_at TEXT NOT NULL, updated_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS disciplinary_cases(
      id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      opened_by INTEGER REFERENCES users(id), status TEXT NOT NULL DEFAULT 'summoned' CHECK(status IN ('summoned','responded','closed')),
      report_count INTEGER NOT NULL DEFAULT 0, report_ids_json TEXT NOT NULL DEFAULT '[]', reasons_snapshot TEXT NOT NULL DEFAULT '[]',
      invitation TEXT NOT NULL DEFAULT '', response_text TEXT NOT NULL DEFAULT '', responded_at TEXT,
      decision TEXT NOT NULL DEFAULT '', decision_note TEXT NOT NULL DEFAULT '', closed_at TEXT, created_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_disciplinary_cases_user_status ON disciplinary_cases(user_id,status,created_at DESC);
    CREATE TABLE IF NOT EXISTS courses(
      id INTEGER PRIMARY KEY, title TEXT NOT NULL, slug TEXT NOT NULL UNIQUE,
      subject TEXT NOT NULL, level TEXT NOT NULL, semester TEXT DEFAULT '', summary TEXT NOT NULL,
      description TEXT DEFAULT '', teacher_id INTEGER NOT NULL REFERENCES users(id),
      status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','pending_review','published','archived','rejected')),
      access_type TEXT NOT NULL DEFAULT 'open' CHECK(access_type IN ('open','restricted','tokens')),
      token_cost INTEGER NOT NULL DEFAULT 0 CHECK(token_cost>=0), created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL, published_at TEXT, reviewed_by INTEGER REFERENCES users(id), reviewed_at TEXT);
    CREATE TABLE IF NOT EXISTS lessons(
      id INTEGER PRIMARY KEY, course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
      title TEXT NOT NULL, objectives TEXT DEFAULT '', content TEXT NOT NULL, example_code TEXT DEFAULT '',
      video_url TEXT DEFAULT '', position INTEGER NOT NULL DEFAULT 1, status TEXT NOT NULL DEFAULT 'published', created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS resources(
      id INTEGER PRIMARY KEY, course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
      lesson_id INTEGER REFERENCES lessons(id) ON DELETE SET NULL, uploader_id INTEGER NOT NULL REFERENCES users(id),
      original_name TEXT NOT NULL, stored_name TEXT NOT NULL, description TEXT DEFAULT '', created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS enrollments(
      user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
      source TEXT NOT NULL DEFAULT 'owner_grant', granted_by INTEGER REFERENCES users(id), created_at TEXT NOT NULL,
      PRIMARY KEY(user_id, course_id));
    CREATE TABLE IF NOT EXISTS quizzes(
      id INTEGER PRIMARY KEY, course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
      lesson_id INTEGER REFERENCES lessons(id) ON DELETE SET NULL, title TEXT NOT NULL, instructions TEXT DEFAULT '',
      duration_minutes INTEGER NOT NULL DEFAULT 20 CHECK(duration_minutes BETWEEN 1 AND 240),
      max_attempts INTEGER NOT NULL DEFAULT 1 CHECK(max_attempts BETWEEN 1 AND 20),
      pass_percent REAL NOT NULL DEFAULT 50 CHECK(pass_percent BETWEEN 0 AND 100),
      status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','published','archived')), created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS questions(
      id INTEGER PRIMARY KEY, quiz_id INTEGER NOT NULL REFERENCES quizzes(id) ON DELETE CASCADE,
      prompt TEXT NOT NULL, question_type TEXT NOT NULL DEFAULT 'mcq' CHECK(question_type IN ('mcq','numeric','short')),
      options_json TEXT DEFAULT '[]', correct_json TEXT NOT NULL, explanation TEXT DEFAULT '', points REAL NOT NULL DEFAULT 1 CHECK(points>0), position INTEGER NOT NULL DEFAULT 1);
    CREATE TABLE IF NOT EXISTS attempts(
      id INTEGER PRIMARY KEY, quiz_id INTEGER NOT NULL REFERENCES quizzes(id) ON DELETE CASCADE,
      user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, duel_id INTEGER,
      started_at TEXT NOT NULL, opened INTEGER NOT NULL DEFAULT 0, submitted_at TEXT, status TEXT NOT NULL DEFAULT 'in_progress' CHECK(status IN ('in_progress','submitted','expired')),
      score REAL, max_score REAL, percent REAL, passed INTEGER, submit_reason TEXT DEFAULT 'manual');
    CREATE TABLE IF NOT EXISTS answers(
      attempt_id INTEGER NOT NULL REFERENCES attempts(id) ON DELETE CASCADE,
      question_id INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
      response TEXT DEFAULT '', is_correct INTEGER, points_awarded REAL NOT NULL DEFAULT 0,
      PRIMARY KEY(attempt_id,question_id));
    CREATE TABLE IF NOT EXISTS lesson_progress(
      user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, lesson_id INTEGER NOT NULL REFERENCES lessons(id) ON DELETE CASCADE,
      completed_at TEXT NOT NULL, PRIMARY KEY(user_id,lesson_id));
    CREATE TABLE IF NOT EXISTS duels(
      id INTEGER PRIMARY KEY, quiz_id INTEGER NOT NULL REFERENCES quizzes(id), creator_id INTEGER NOT NULL REFERENCES users(id),
      opponent_id INTEGER REFERENCES users(id), status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','active','completed','cancelled')),
      winner_id INTEGER REFERENCES users(id), reward_tokens INTEGER NOT NULL DEFAULT 5 CHECK(reward_tokens>=0),
      created_at TEXT NOT NULL, completed_at TEXT);
    CREATE TABLE IF NOT EXISTS token_ledger(
      id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), amount INTEGER NOT NULL CHECK(amount<>0),
      reason TEXT NOT NULL, reference_type TEXT NOT NULL DEFAULT '', reference_id INTEGER, created_at TEXT NOT NULL,
      UNIQUE(user_id, reason, reference_type, reference_id));
    CREATE TABLE IF NOT EXISTS activity_log(
      id INTEGER PRIMARY KEY, actor_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
      action TEXT NOT NULL, object_type TEXT DEFAULT '', object_id INTEGER, details TEXT DEFAULT '', ip_address TEXT DEFAULT '', created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS user_presence(
      user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
      last_seen_at TEXT NOT NULL, current_area TEXT NOT NULL DEFAULT '/',
      updated_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_presence_seen ON user_presence(last_seen_at DESC);
    CREATE TABLE IF NOT EXISTS groups_table(
      id INTEGER PRIMARY KEY, name TEXT NOT NULL, description TEXT DEFAULT '', owner_id INTEGER NOT NULL REFERENCES users(id), status TEXT NOT NULL DEFAULT 'approved' CHECK(status IN ('pending','approved','rejected')), created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS group_members(group_id INTEGER NOT NULL REFERENCES groups_table(id) ON DELETE CASCADE, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, added_at TEXT NOT NULL, PRIMARY KEY(group_id,user_id));
    CREATE TABLE IF NOT EXISTS group_requests(id INTEGER PRIMARY KEY, requester_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, name TEXT NOT NULL, description TEXT DEFAULT '', status TEXT NOT NULL DEFAULT 'pending', created_at TEXT NOT NULL, reviewed_by INTEGER REFERENCES users(id), reviewed_at TEXT);
    CREATE TABLE IF NOT EXISTS group_documents(id INTEGER PRIMARY KEY, group_id INTEGER NOT NULL REFERENCES groups_table(id) ON DELETE CASCADE, uploader_id INTEGER NOT NULL REFERENCES users(id), original_name TEXT NOT NULL, stored_name TEXT NOT NULL, description TEXT DEFAULT '', created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS community_messages(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, message TEXT NOT NULL, created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS direct_messages(id INTEGER PRIMARY KEY, sender_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, recipient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, message TEXT NOT NULL, created_at TEXT NOT NULL, read_at TEXT);
    CREATE TABLE IF NOT EXISTS notifications(
      id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      kind TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL DEFAULT '', target_url TEXT NOT NULL,
      created_at TEXT NOT NULL, read_at TEXT, event_key TEXT NOT NULL DEFAULT '');
    CREATE INDEX IF NOT EXISTS idx_notifications_user_unread ON notifications(user_id,read_at,created_at DESC);
    CREATE TABLE IF NOT EXISTS announcements(
      id INTEGER PRIMARY KEY, title TEXT NOT NULL, body TEXT NOT NULL, created_by INTEGER NOT NULL REFERENCES users(id),
      pinned INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, expires_at TEXT DEFAULT '');
    CREATE INDEX IF NOT EXISTS idx_announcements_created ON announcements(pinned DESC,created_at DESC);
    CREATE TABLE IF NOT EXISTS tutor_workspaces(
      id INTEGER PRIMARY KEY, name TEXT NOT NULL, subject TEXT DEFAULT '', description TEXT DEFAULT '',
      tutor_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, access_code TEXT NOT NULL,
      status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','closed')), created_at TEXT NOT NULL,
      tutor_seen_at TEXT NOT NULL, closed_at TEXT DEFAULT '');
    CREATE INDEX IF NOT EXISTS idx_tutor_workspaces_active ON tutor_workspaces(status,tutor_seen_at);
    CREATE TABLE IF NOT EXISTS tutor_workspace_members(
      workspace_id INTEGER NOT NULL REFERENCES tutor_workspaces(id) ON DELETE CASCADE,
      user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      invited_by INTEGER REFERENCES users(id), joined_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'invited' CHECK(status IN ('invited','active','left')),
      PRIMARY KEY(workspace_id,user_id));
    CREATE TABLE IF NOT EXISTS tutor_workspace_messages(
      id INTEGER PRIMARY KEY, workspace_id INTEGER NOT NULL REFERENCES tutor_workspaces(id) ON DELETE CASCADE,
      sender_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, message TEXT NOT NULL, created_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_workspace_messages ON tutor_workspace_messages(workspace_id,id);
    CREATE TABLE IF NOT EXISTS tutor_workspace_files(
      id INTEGER PRIMARY KEY, workspace_id INTEGER NOT NULL REFERENCES tutor_workspaces(id) ON DELETE CASCADE,
      uploader_id INTEGER NOT NULL REFERENCES users(id), original_name TEXT NOT NULL, stored_name TEXT NOT NULL,
      description TEXT DEFAULT '', created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS class_sessions(
      id INTEGER PRIMARY KEY,
      workspace_id INTEGER REFERENCES tutor_workspaces(id) ON DELETE SET NULL,
      created_by INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      title TEXT NOT NULL, subject TEXT NOT NULL DEFAULT '', description TEXT NOT NULL DEFAULT '',
      scheduled_at TEXT NOT NULL, duration_minutes INTEGER NOT NULL DEFAULT 60 CHECK(duration_minutes BETWEEN 15 AND 180),
      status TEXT NOT NULL DEFAULT 'scheduled' CHECK(status IN ('scheduled','live','completed','cancelled')),
      created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_class_sessions_date ON class_sessions(status,scheduled_at);
    CREATE INDEX IF NOT EXISTS idx_class_sessions_creator ON class_sessions(created_by,status,scheduled_at);
    CREATE TABLE IF NOT EXISTS group_messages(
      id INTEGER PRIMARY KEY, group_id INTEGER NOT NULL REFERENCES groups_table(id) ON DELETE CASCADE,
      sender_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, message TEXT NOT NULL, created_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_group_messages_group ON group_messages(group_id,id);
    CREATE TABLE IF NOT EXISTS xp_ledger(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, amount INTEGER NOT NULL CHECK(amount<>0), reason TEXT NOT NULL, reference_type TEXT NOT NULL, reference_id INTEGER NOT NULL, created_at TEXT NOT NULL, UNIQUE(user_id,reason,reference_type,reference_id));
    CREATE TABLE IF NOT EXISTS learner_weekly_goals(
      id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      week_start TEXT NOT NULL, target_lessons INTEGER NOT NULL DEFAULT 3 CHECK(target_lessons BETWEEN 1 AND 20),
      created_at TEXT NOT NULL, updated_at TEXT NOT NULL, UNIQUE(user_id,week_start));
    CREATE TABLE IF NOT EXISTS support_tickets(
      id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      category TEXT NOT NULL CHECK(category IN ('technical','course_access','payment','tutoring','account','other')),
      subject TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','in_progress','resolved','closed')),
      created_at TEXT NOT NULL, updated_at TEXT NOT NULL, resolved_at TEXT DEFAULT '', closed_at TEXT DEFAULT '');
    CREATE INDEX IF NOT EXISTS idx_support_tickets_status_updated ON support_tickets(status,updated_at DESC);
    CREATE TABLE IF NOT EXISTS support_ticket_messages(
      id INTEGER PRIMARY KEY, ticket_id INTEGER NOT NULL REFERENCES support_tickets(id) ON DELETE CASCADE,
      author_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, body TEXT NOT NULL, created_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_support_ticket_messages_ticket ON support_ticket_messages(ticket_id,id);
    CREATE TABLE IF NOT EXISTS competitions(id INTEGER PRIMARY KEY, title TEXT NOT NULL, description TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'solo' CHECK(kind IN ('solo','team')), status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','closed','completed')), reward_xp INTEGER NOT NULL DEFAULT 20, reward_tokens INTEGER NOT NULL DEFAULT 5, created_by INTEGER NOT NULL REFERENCES users(id), created_at TEXT NOT NULL, ends_at TEXT DEFAULT '');
    CREATE TABLE IF NOT EXISTS competition_questions(id INTEGER PRIMARY KEY, competition_id INTEGER NOT NULL REFERENCES competitions(id) ON DELETE CASCADE, prompt TEXT NOT NULL, question_type TEXT NOT NULL DEFAULT 'mcq' CHECK(question_type IN ('mcq','numeric','short')), options_json TEXT NOT NULL DEFAULT '[]', correct_json TEXT NOT NULL, explanation TEXT DEFAULT '', points REAL NOT NULL DEFAULT 1 CHECK(points>0), position INTEGER NOT NULL DEFAULT 1);
    CREATE TABLE IF NOT EXISTS competition_entries(id INTEGER PRIMARY KEY, competition_id INTEGER NOT NULL REFERENCES competitions(id) ON DELETE CASCADE, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, team_name TEXT DEFAULT '', submission TEXT DEFAULT '', score REAL NOT NULL DEFAULT 0, joined_at TEXT NOT NULL, submitted_at TEXT, UNIQUE(competition_id,user_id));
    CREATE TABLE IF NOT EXISTS assignments(id INTEGER PRIMARY KEY, course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE, title TEXT NOT NULL, instructions TEXT NOT NULL, due_at TEXT DEFAULT '', max_points REAL NOT NULL DEFAULT 20, status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','published','archived')), created_by INTEGER NOT NULL REFERENCES users(id), created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS assignment_submissions(id INTEGER PRIMARY KEY, assignment_id INTEGER NOT NULL REFERENCES assignments(id) ON DELETE CASCADE, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, answer_text TEXT DEFAULT '', stored_name TEXT DEFAULT '', original_name TEXT DEFAULT '', submitted_at TEXT NOT NULL, score REAL, feedback TEXT DEFAULT '', graded_by INTEGER REFERENCES users(id), graded_at TEXT, UNIQUE(assignment_id,user_id));
    CREATE TABLE IF NOT EXISTS tutor_profiles(user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE, headline TEXT DEFAULT '', subjects TEXT DEFAULT '', bio TEXT DEFAULT '', qualifications TEXT DEFAULT '', status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','pending_review','approved','rejected')), updated_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS course_versions(id INTEGER PRIMARY KEY, course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE, actor_id INTEGER REFERENCES users(id), snapshot_json TEXT NOT NULL, created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS media_items(id INTEGER PRIMARY KEY, course_id INTEGER REFERENCES courses(id) ON DELETE CASCADE, title TEXT NOT NULL, media_url TEXT NOT NULL, description TEXT DEFAULT '', visibility TEXT NOT NULL DEFAULT 'enrolled' CHECK(visibility IN ('enrolled','course_access')), created_by INTEGER NOT NULL REFERENCES users(id), created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS owned_perks(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, perk_code TEXT NOT NULL, purchased_at TEXT NOT NULL, UNIQUE(user_id,perk_code));
    CREATE TABLE IF NOT EXISTS subscriptions_future(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, kind TEXT NOT NULL CHECK(kind IN ('campus_access','tutor_professional')), plan_code TEXT DEFAULT '', status TEXT NOT NULL DEFAULT 'disabled' CHECK(status IN ('disabled','pending','active','expired','cancelled')), starts_at TEXT DEFAULT '', expires_at TEXT DEFAULT '', created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS payment_records_future(id INTEGER PRIMARY KEY, payer_id INTEGER REFERENCES users(id), beneficiary_id INTEGER REFERENCES users(id), course_id INTEGER REFERENCES courses(id), amount_fcfa INTEGER NOT NULL DEFAULT 0, provider TEXT DEFAULT '', provider_reference TEXT DEFAULT '', status TEXT NOT NULL DEFAULT 'disabled', verified_by INTEGER REFERENCES users(id), verified_at TEXT DEFAULT '', created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS tutor_payouts_future(id INTEGER PRIMARY KEY, payment_id INTEGER REFERENCES payment_records_future(id), tutor_id INTEGER REFERENCES users(id), amount_fcfa INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'disabled', approved_by INTEGER REFERENCES users(id), approved_at TEXT DEFAULT '', paid_at TEXT DEFAULT '', provider_reference TEXT DEFAULT '', created_at TEXT NOT NULL);

    CREATE INDEX IF NOT EXISTS idx_courses_status ON courses(status, subject, level);
    CREATE INDEX IF NOT EXISTS idx_lessons_course ON lessons(course_id, position);
    CREATE INDEX IF NOT EXISTS idx_attempts_user ON attempts(user_id, started_at DESC);
    CREATE INDEX IF NOT EXISTS idx_activity_created ON activity_log(created_at DESC);
    ''')
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS tutor_ratings(
      id INTEGER PRIMARY KEY, tutor_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      reviewer_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5), review TEXT DEFAULT '', created_at TEXT NOT NULL,
      UNIQUE(tutor_id,reviewer_id), CHECK(tutor_id<>reviewer_id));
    CREATE TABLE IF NOT EXISTS shop_catalog(
      id INTEGER PRIMARY KEY, code TEXT NOT NULL UNIQUE, name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
      cost INTEGER NOT NULL CHECK(cost>=0), active INTEGER NOT NULL DEFAULT 1, created_by INTEGER REFERENCES users(id), created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS app_settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS token_requests(
      id INTEGER PRIMARY KEY, requester_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      requested_amount INTEGER NOT NULL CHECK(requested_amount BETWEEN 1 AND 100000),
      reason TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected')),
      reviewed_by INTEGER REFERENCES users(id), reviewed_at TEXT, granted_amount INTEGER NOT NULL DEFAULT 0 CHECK(granted_amount>=0),
      decision_note TEXT DEFAULT '', created_at TEXT NOT NULL);
    CREATE UNIQUE INDEX IF NOT EXISTS idx_token_requests_one_pending ON token_requests(requester_id) WHERE status='pending';
    CREATE TABLE IF NOT EXISTS token_transfers(
      id INTEGER PRIMARY KEY,
      sender_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      recipient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      amount INTEGER NOT NULL CHECK(amount BETWEEN 1 AND 1000000),
      note TEXT NOT NULL DEFAULT '',
      status TEXT NOT NULL DEFAULT 'completed' CHECK(status IN ('completed','reversed')),
      created_at TEXT NOT NULL,
      CHECK(sender_id<>recipient_id));
    CREATE INDEX IF NOT EXISTS idx_token_transfers_sender ON token_transfers(sender_id,created_at DESC);
    CREATE INDEX IF NOT EXISTS idx_token_transfers_recipient ON token_transfers(recipient_id,created_at DESC);
    CREATE TABLE IF NOT EXISTS notification_preferences(user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
      browser_enabled INTEGER NOT NULL DEFAULT 1, direct_enabled INTEGER NOT NULL DEFAULT 1, community_enabled INTEGER NOT NULL DEFAULT 1);
    CREATE TABLE IF NOT EXISTS push_subscriptions(
      id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      endpoint TEXT NOT NULL UNIQUE, subscription_json TEXT NOT NULL,
      created_at TEXT NOT NULL, last_seen_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS admin_permission_profiles(
      user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
      configured_at TEXT NOT NULL, configured_by INTEGER REFERENCES users(id));
    CREATE TABLE IF NOT EXISTS admin_permissions(
      user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      permission TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
      updated_at TEXT NOT NULL, updated_by INTEGER REFERENCES users(id),
      PRIMARY KEY(user_id,permission));
    CREATE TABLE IF NOT EXISTS temporary_bans(user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
      expires_at TEXT NOT NULL, reason TEXT DEFAULT '', set_by INTEGER REFERENCES users(id), created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS campus_elections(id INTEGER PRIMARY KEY, title TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('teacher','learner')),
      starts_at TEXT NOT NULL, ends_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open', created_by INTEGER NOT NULL REFERENCES users(id), created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS election_votes(election_id INTEGER NOT NULL REFERENCES campus_elections(id) ON DELETE CASCADE,
      voter_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, candidate_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      created_at TEXT NOT NULL, PRIMARY KEY(election_id,voter_id));
    CREATE TABLE IF NOT EXISTS moderation_reports(id INTEGER PRIMARY KEY, reporter_id INTEGER NOT NULL REFERENCES users(id),
      target_type TEXT NOT NULL, target_id INTEGER NOT NULL, target_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL, reason TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
      reviewed_by INTEGER REFERENCES users(id), created_at TEXT NOT NULL, reviewed_at TEXT);
    CREATE TABLE IF NOT EXISTS group_sanctions(
      id INTEGER PRIMARY KEY, group_id INTEGER NOT NULL REFERENCES groups_table(id) ON DELETE CASCADE,
      reason TEXT NOT NULL, sanction_type TEXT NOT NULL CHECK(sanction_type IN ('warning','suspension')),
      starts_at TEXT NOT NULL, expires_at TEXT DEFAULT '', created_by INTEGER NOT NULL REFERENCES users(id),
      created_at TEXT NOT NULL, lifted_at TEXT DEFAULT '', lifted_by INTEGER REFERENCES users(id));
    CREATE TABLE IF NOT EXISTS user_badges(
      id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      badge_code TEXT NOT NULL, label TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', awarded_at TEXT NOT NULL,
      UNIQUE(user_id,badge_code));
    CREATE INDEX IF NOT EXISTS idx_reports_status ON moderation_reports(status,created_at DESC);
    CREATE INDEX IF NOT EXISTS idx_group_sanctions ON group_sanctions(group_id,expires_at,lifted_at);
    """)
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS token_payment_requests(
      id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      requested_tokens INTEGER NOT NULL CHECK(requested_tokens BETWEEN 1 AND 1000000),
      amount_fcfa INTEGER NOT NULL CHECK(amount_fcfa>0), method TEXT NOT NULL CHECK(method IN ('guided','proof_now')),
      status TEXT NOT NULL DEFAULT 'awaiting_proof' CHECK(status IN ('awaiting_proof','pending_review','approved','rejected')),
      payment_reference TEXT DEFAULT '', proof_stored TEXT DEFAULT '', proof_original TEXT DEFAULT '',
      granted_tokens INTEGER NOT NULL DEFAULT 0, confirmed_amount_fcfa INTEGER NOT NULL DEFAULT 0,
      external_payment_verified INTEGER NOT NULL DEFAULT 0, external_payment_verified_at TEXT DEFAULT '', external_payment_verified_by INTEGER REFERENCES users(id),
      review_note TEXT DEFAULT '', reviewed_by INTEGER REFERENCES users(id), reviewed_at TEXT DEFAULT '', created_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_token_payments_status ON token_payment_requests(status,created_at);
    CREATE TABLE IF NOT EXISTS cashout_requests(
      id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      role_at_request TEXT NOT NULL CHECK(role_at_request IN ('learner','teacher')),
      tokens INTEGER NOT NULL CHECK(tokens>0), gross_fcfa INTEGER NOT NULL CHECK(gross_fcfa>0), fee_fcfa INTEGER NOT NULL DEFAULT 0,
      net_fcfa INTEGER NOT NULL CHECK(net_fcfa>=0), receiver_phone TEXT NOT NULL,
      status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','paid','rejected')),
      payment_reference TEXT DEFAULT '', admin_note TEXT DEFAULT '', reviewed_by INTEGER REFERENCES users(id), reviewed_at TEXT DEFAULT '', created_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_cashout_status ON cashout_requests(status,created_at);
    CREATE TABLE IF NOT EXISTS tutor_service_offers(
      id INTEGER PRIMARY KEY, tutor_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      subject TEXT NOT NULL, title TEXT NOT NULL, description TEXT DEFAULT '', duration_hours INTEGER NOT NULL DEFAULT 3 CHECK(duration_hours BETWEEN 1 AND 12),
      price_tokens INTEGER NOT NULL CHECK(price_tokens BETWEEN 1 AND 100000), active INTEGER NOT NULL DEFAULT 1,
      session_mode TEXT NOT NULL DEFAULT 'video', availability_text TEXT NOT NULL DEFAULT '',
      created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_tutor_offers ON tutor_service_offers(active,subject,tutor_id);
    CREATE TABLE IF NOT EXISTS tutor_sessions(
      id INTEGER PRIMARY KEY, student_id INTEGER NOT NULL REFERENCES users(id), tutor_id INTEGER NOT NULL REFERENCES users(id),
      offer_id INTEGER REFERENCES tutor_service_offers(id) ON DELETE SET NULL,
      subject TEXT NOT NULL, duration_hours INTEGER NOT NULL, price_tokens INTEGER NOT NULL CHECK(price_tokens>0),
      required_evaluations INTEGER NOT NULL DEFAULT 2, required_homeworks INTEGER NOT NULL DEFAULT 1,
      required_presence_percent INTEGER NOT NULL DEFAULT 30, additional_criteria TEXT NOT NULL DEFAULT '',
      additional_criteria_verified INTEGER NOT NULL DEFAULT 0,
      owner_override INTEGER NOT NULL DEFAULT 0, owner_override_reason TEXT NOT NULL DEFAULT '',
      status TEXT NOT NULL DEFAULT 'requested' CHECK(status IN ('requested','in_progress','awaiting_confirmation','settled','refunded','disputed','cancelled')),
      student_end_at TEXT DEFAULT '', tutor_end_at TEXT DEFAULT '', student_confirm INTEGER CHECK(student_confirm IN (0,1)), tutor_confirm INTEGER CHECK(tutor_confirm IN (0,1)),
      escrow_tokens INTEGER NOT NULL CHECK(escrow_tokens>=0), owner_decision TEXT DEFAULT '', owner_note TEXT DEFAULT '',
      session_mode TEXT NOT NULL DEFAULT 'video', student_request_id INTEGER, application_id INTEGER,
      created_at TEXT NOT NULL, accepted_at TEXT DEFAULT '', confirmation_requested_at TEXT DEFAULT '', closed_at TEXT DEFAULT '',
      CHECK(student_id<>tutor_id));
    CREATE INDEX IF NOT EXISTS idx_tutor_sessions_student ON tutor_sessions(student_id,status,created_at DESC);
    CREATE INDEX IF NOT EXISTS idx_tutor_sessions_tutor ON tutor_sessions(tutor_id,status,created_at DESC);
    CREATE TABLE IF NOT EXISTS permanent_course_listings(
      course_id INTEGER PRIMARY KEY REFERENCES courses(id) ON DELETE RESTRICT,
      tutor_id INTEGER NOT NULL REFERENCES users(id), price_tokens INTEGER NOT NULL CHECK(price_tokens>0),
      publication_fee_tokens INTEGER NOT NULL DEFAULT 0, active INTEGER NOT NULL DEFAULT 1,
      published_at TEXT NOT NULL, price_changed_at TEXT NOT NULL, created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS permanent_course_sales(
      id INTEGER PRIMARY KEY, course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE RESTRICT,
      student_id INTEGER NOT NULL REFERENCES users(id), tutor_id INTEGER NOT NULL REFERENCES users(id), price_tokens INTEGER NOT NULL,
      commission_tokens INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, UNIQUE(course_id,student_id));
    CREATE TABLE IF NOT EXISTS platform_ledger(
      id INTEGER PRIMARY KEY, event_key TEXT NOT NULL UNIQUE, event_type TEXT NOT NULL,
      reference_type TEXT NOT NULL DEFAULT '', reference_id INTEGER, user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
      tokens_delta INTEGER NOT NULL DEFAULT 0, fcfa_delta INTEGER NOT NULL DEFAULT 0,
      description TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_platform_ledger_created ON platform_ledger(created_at DESC,event_type);
    CREATE TABLE IF NOT EXISTS course_access_requests(
      id INTEGER PRIMARY KEY, student_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      requested_count INTEGER NOT NULL DEFAULT 3 CHECK(requested_count BETWEEN 1 AND 100),
      status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected')),
      reviewed_by INTEGER REFERENCES users(id), reviewed_at TEXT DEFAULT '', granted_course_ids TEXT NOT NULL DEFAULT '[]', note TEXT DEFAULT '', created_at TEXT NOT NULL);
    CREATE UNIQUE INDEX IF NOT EXISTS idx_course_access_one_pending ON course_access_requests(student_id) WHERE status='pending';
    CREATE TABLE IF NOT EXISTS tutor_private_documents(
      tutor_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
      diploma_stored TEXT NOT NULL, diploma_original TEXT NOT NULL, cnib_stored TEXT NOT NULL, cnib_original TEXT NOT NULL,
      status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected')),
      submitted_at TEXT NOT NULL, reviewed_by INTEGER REFERENCES users(id), reviewed_at TEXT DEFAULT '', review_note TEXT DEFAULT '');
    CREATE TABLE IF NOT EXISTS complaints(
      id INTEGER PRIMARY KEY, complainant_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      target_user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      category TEXT NOT NULL, subject TEXT NOT NULL, details TEXT NOT NULL,
      status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','investigating','resolved','dismissed')),
      owner_response TEXT DEFAULT '', reviewed_by INTEGER REFERENCES users(id), reviewed_at TEXT DEFAULT '', created_at TEXT NOT NULL,
      CHECK(complainant_id<>target_user_id));
    CREATE INDEX IF NOT EXISTS idx_complaints_status ON complaints(status,created_at);
    """)
    # Student-published tutoring requests and tutor applications use the existing paid-session workflow.
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS student_tutor_requests(
      id INTEGER PRIMARY KEY, student_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      title TEXT NOT NULL, subject TEXT NOT NULL, level TEXT NOT NULL DEFAULT '', description TEXT NOT NULL,
      desired_mode TEXT NOT NULL DEFAULT 'any', duration_hours INTEGER NOT NULL DEFAULT 1 CHECK(duration_hours BETWEEN 1 AND 12),
      max_budget_tokens INTEGER NOT NULL CHECK(max_budget_tokens BETWEEN 1 AND 100000), preferred_time TEXT NOT NULL DEFAULT '',
      required_evaluations INTEGER NOT NULL DEFAULT 2, required_homeworks INTEGER NOT NULL DEFAULT 1,
      required_presence_percent INTEGER NOT NULL DEFAULT 30, additional_criteria TEXT NOT NULL DEFAULT '',
      status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','selected','closed','cancelled')),
      selected_application_id INTEGER, selected_session_id INTEGER REFERENCES tutor_sessions(id) ON DELETE SET NULL,
      created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_student_tutor_requests_status ON student_tutor_requests(status,subject,created_at DESC);
    CREATE INDEX IF NOT EXISTS idx_student_tutor_requests_student ON student_tutor_requests(student_id,status,created_at DESC);
    CREATE TABLE IF NOT EXISTS tutor_request_applications(
      id INTEGER PRIMARY KEY, request_id INTEGER NOT NULL REFERENCES student_tutor_requests(id) ON DELETE CASCADE,
      tutor_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, message TEXT NOT NULL,
      proposed_price_tokens INTEGER NOT NULL CHECK(proposed_price_tokens BETWEEN 1 AND 100000),
      duration_hours INTEGER NOT NULL CHECK(duration_hours BETWEEN 1 AND 12),
      session_mode TEXT NOT NULL DEFAULT 'video', availability_text TEXT NOT NULL DEFAULT '',
      status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','selected','rejected','withdrawn')),
      created_at TEXT NOT NULL, updated_at TEXT NOT NULL, UNIQUE(request_id,tutor_id));
    CREATE INDEX IF NOT EXISTS idx_tutor_request_applications_request ON tutor_request_applications(request_id,status,created_at DESC);
    CREATE INDEX IF NOT EXISTS idx_tutor_request_applications_tutor ON tutor_request_applications(tutor_id,status,created_at DESC);
    """)
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS shared_media_assets(
      id INTEGER PRIMARY KEY, uploader_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      context_type TEXT NOT NULL CHECK(context_type IN ('direct_message','community_message','group_message','workspace_message','course_video','course_resource','group_document','workspace_file')),
      context_id INTEGER NOT NULL, original_name TEXT NOT NULL, stored_name TEXT NOT NULL,
      mime_type TEXT NOT NULL DEFAULT 'application/octet-stream', size_bytes INTEGER NOT NULL DEFAULT 0,
      status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','certified','rejected')),
      certification_label TEXT NOT NULL DEFAULT '', review_note TEXT NOT NULL DEFAULT '',
      reviewed_by INTEGER REFERENCES users(id), reviewed_at TEXT DEFAULT '', created_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_shared_media_review ON shared_media_assets(status,created_at DESC);
    CREATE INDEX IF NOT EXISTS idx_shared_media_context ON shared_media_assets(context_type,context_id,id DESC);
    CREATE TABLE IF NOT EXISTS tutor_session_journal(
      id INTEGER PRIMARY KEY, session_id INTEGER NOT NULL REFERENCES tutor_sessions(id) ON DELETE CASCADE,
      author_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
      entry_type TEXT NOT NULL DEFAULT 'progress' CHECK(entry_type IN ('system','progress','exercise','homework','feedback','incident')),
      topic TEXT NOT NULL, activities TEXT NOT NULL, acquired_skills TEXT NOT NULL DEFAULT '',
      homework TEXT NOT NULL DEFAULT '', next_steps TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_tutor_session_journal ON tutor_session_journal(session_id,id);
    CREATE TABLE IF NOT EXISTS tutor_session_messages(
      id INTEGER PRIMARY KEY, session_id INTEGER NOT NULL REFERENCES tutor_sessions(id) ON DELETE CASCADE,
      sender_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      message TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_tutor_session_messages ON tutor_session_messages(session_id,id);
    CREATE TABLE IF NOT EXISTS tutor_session_media(
      id INTEGER PRIMARY KEY, message_id INTEGER NOT NULL REFERENCES tutor_session_messages(id) ON DELETE CASCADE,
      uploader_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      original_name TEXT NOT NULL, stored_name TEXT NOT NULL, mime_type TEXT NOT NULL,
      size_bytes INTEGER NOT NULL DEFAULT 0,
      status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','certified','rejected')),
      certification_label TEXT NOT NULL DEFAULT '', review_note TEXT NOT NULL DEFAULT '',
      reviewed_by INTEGER REFERENCES users(id), reviewed_at TEXT DEFAULT '', created_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_tutor_session_media_review ON tutor_session_media(status,created_at DESC);
    CREATE INDEX IF NOT EXISTS idx_tutor_session_media_message ON tutor_session_media(message_id,id);
    CREATE TABLE IF NOT EXISTS tutor_session_lessons(
      id INTEGER PRIMARY KEY, session_id INTEGER NOT NULL UNIQUE REFERENCES tutor_sessions(id) ON DELETE CASCADE,
      author_id INTEGER NOT NULL REFERENCES users(id), title TEXT NOT NULL, objectives TEXT NOT NULL,
      content TEXT NOT NULL, examples TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS tutor_session_assessments(
      id INTEGER PRIMARY KEY, session_id INTEGER NOT NULL REFERENCES tutor_sessions(id) ON DELETE CASCADE,
      kind TEXT NOT NULL CHECK(kind IN ('evaluation','homework')), title TEXT NOT NULL,
      instructions TEXT NOT NULL DEFAULT '', questions_json TEXT NOT NULL DEFAULT '[]',
      status TEXT NOT NULL DEFAULT 'published' CHECK(status IN ('draft','published')),
      created_at TEXT NOT NULL, updated_at TEXT NOT NULL, UNIQUE(session_id,kind));
    CREATE TABLE IF NOT EXISTS tutor_session_assessment_submissions(
      id INTEGER PRIMARY KEY, assessment_id INTEGER NOT NULL REFERENCES tutor_session_assessments(id) ON DELETE CASCADE,
      student_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, answers_json TEXT NOT NULL DEFAULT '{}',
      submitted_at TEXT NOT NULL, UNIQUE(assessment_id,student_id));
    CREATE TABLE IF NOT EXISTS tutor_session_voice_signals(
      id INTEGER PRIMARY KEY, session_id INTEGER NOT NULL REFERENCES tutor_sessions(id) ON DELETE CASCADE,
      sender_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, signal_type TEXT NOT NULL,
      payload_json TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_session_voice_signals ON tutor_session_voice_signals(session_id,id);
    CREATE TABLE IF NOT EXISTS live_calls(
      id INTEGER PRIMARY KEY, context_type TEXT NOT NULL CHECK(context_type IN ('community','direct','workspace','tutor_session')),
      context_id INTEGER NOT NULL DEFAULT 0, context_key TEXT NOT NULL, initiator_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      media_mode TEXT NOT NULL CHECK(media_mode IN ('audio','video')),
      status TEXT NOT NULL DEFAULT 'ringing' CHECK(status IN ('ringing','active','ended')),
      created_at TEXT NOT NULL, started_at TEXT NOT NULL DEFAULT '', ended_at TEXT NOT NULL DEFAULT '', duration_seconds INTEGER NOT NULL DEFAULT 0 CHECK(duration_seconds>=0));
    CREATE INDEX IF NOT EXISTS idx_live_calls_context ON live_calls(context_type,context_id,status,id DESC);
    CREATE INDEX IF NOT EXISTS idx_live_calls_key ON live_calls(context_key,status,id DESC);
    CREATE TABLE IF NOT EXISTS live_call_participants(
      call_id INTEGER NOT NULL REFERENCES live_calls(id) ON DELETE CASCADE, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      status TEXT NOT NULL DEFAULT 'invited' CHECK(status IN ('invited','postponed','joined','left')),
      invited_at TEXT NOT NULL, responded_at TEXT NOT NULL DEFAULT '', joined_at TEXT NOT NULL DEFAULT '', last_seen_at TEXT NOT NULL DEFAULT '',
      left_at TEXT NOT NULL DEFAULT '', duration_seconds INTEGER NOT NULL DEFAULT 0 CHECK(duration_seconds>=0),
      PRIMARY KEY(call_id,user_id));
    CREATE INDEX IF NOT EXISTS idx_live_call_participants_user ON live_call_participants(user_id,status,call_id DESC);
    CREATE TABLE IF NOT EXISTS live_call_signals(
      id INTEGER PRIMARY KEY, call_id INTEGER NOT NULL REFERENCES live_calls(id) ON DELETE CASCADE,
      sender_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, recipient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      signal_type TEXT NOT NULL CHECK(signal_type IN ('offer','answer','candidate')), payload_json TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_live_call_signals_target ON live_call_signals(call_id,recipient_id,id);
    CREATE TABLE IF NOT EXISTS live_call_annotations(
      id INTEGER PRIMARY KEY, call_id INTEGER NOT NULL REFERENCES live_calls(id) ON DELETE CASCADE,
      sender_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      annotation_type TEXT NOT NULL CHECK(annotation_type IN ('stroke','text','undo','clear','share_start','share_stop')),
      payload_json TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_live_call_annotations_target ON live_call_annotations(call_id,id);
    CREATE TABLE IF NOT EXISTS live_call_chat_messages(
      id INTEGER PRIMARY KEY, call_id INTEGER NOT NULL REFERENCES live_calls(id) ON DELETE CASCADE,
      sender_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      message TEXT NOT NULL, created_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_live_call_chat_target ON live_call_chat_messages(call_id,id);
    CREATE TABLE IF NOT EXISTS live_call_supervision(
      id INTEGER PRIMARY KEY, call_id INTEGER NOT NULL REFERENCES live_calls(id) ON DELETE CASCADE,
      supervisor_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','ended')),
      reason TEXT NOT NULL DEFAULT '', joined_at TEXT NOT NULL, ended_at TEXT NOT NULL DEFAULT '');
    CREATE INDEX IF NOT EXISTS idx_live_call_supervision_active ON live_call_supervision(call_id,status,supervisor_id);
    """)
    # Session governance, attendance telemetry and monthly tutoring agreements.
    # Media (audio/video) is never stored here; only small operational records are retained.
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS tutor_session_assessment_items(
      id INTEGER PRIMARY KEY, session_id INTEGER NOT NULL REFERENCES tutor_sessions(id) ON DELETE CASCADE,
      kind TEXT NOT NULL CHECK(kind IN ('evaluation','homework')), slot_no INTEGER NOT NULL DEFAULT 1 CHECK(slot_no BETWEEN 1 AND 2),
      title TEXT NOT NULL, instructions TEXT NOT NULL DEFAULT '', questions_json TEXT NOT NULL DEFAULT '[]',
      status TEXT NOT NULL DEFAULT 'published' CHECK(status IN ('draft','published')),
      created_at TEXT NOT NULL, updated_at TEXT NOT NULL, UNIQUE(session_id,kind,slot_no));
    CREATE INDEX IF NOT EXISTS idx_session_assessment_items ON tutor_session_assessment_items(session_id,kind,slot_no);
    CREATE TABLE IF NOT EXISTS tutor_session_assessment_item_submissions(
      id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL REFERENCES tutor_session_assessment_items(id) ON DELETE CASCADE,
      student_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, answers_json TEXT NOT NULL DEFAULT '{}',
      submitted_at TEXT NOT NULL, UNIQUE(item_id,student_id));
    CREATE TABLE IF NOT EXISTS tutor_session_presence(
      session_id INTEGER NOT NULL REFERENCES tutor_sessions(id) ON DELETE CASCADE,
      user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      first_seen_at TEXT NOT NULL, last_seen_at TEXT NOT NULL, last_page TEXT NOT NULL DEFAULT '',
      last_visible INTEGER NOT NULL DEFAULT 0, heartbeat_count INTEGER NOT NULL DEFAULT 0,
      visible_seconds INTEGER NOT NULL DEFAULT 0, hidden_seconds INTEGER NOT NULL DEFAULT 0,
      PRIMARY KEY(session_id,user_id));
    CREATE INDEX IF NOT EXISTS idx_tutor_session_presence_user ON tutor_session_presence(user_id,last_seen_at DESC);
    CREATE TABLE IF NOT EXISTS tutor_session_reports(
      id INTEGER PRIMARY KEY, session_id INTEGER NOT NULL UNIQUE REFERENCES tutor_sessions(id) ON DELETE CASCADE,
      summary TEXT NOT NULL, details_json TEXT NOT NULL DEFAULT '{}', pedagogical_compliant INTEGER NOT NULL DEFAULT 0,
      student_confirm INTEGER, tutor_confirm INTEGER, owner_status TEXT NOT NULL DEFAULT 'pending' CHECK(owner_status IN ('pending','paid','refunded')),
      generated_at TEXT NOT NULL, reviewed_by INTEGER REFERENCES users(id), reviewed_at TEXT DEFAULT '', owner_note TEXT DEFAULT '');
    CREATE INDEX IF NOT EXISTS idx_tutor_session_reports_status ON tutor_session_reports(owner_status,generated_at DESC);
    CREATE TABLE IF NOT EXISTS tutor_subscription_requests(
      id INTEGER PRIMARY KEY, student_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      title TEXT NOT NULL, subject TEXT NOT NULL, level TEXT NOT NULL DEFAULT '', goals TEXT NOT NULL,
      sessions_per_week INTEGER NOT NULL CHECK(sessions_per_week BETWEEN 1 AND 14), hours_per_session INTEGER NOT NULL CHECK(hours_per_session BETWEEN 1 AND 8),
      desired_mode TEXT NOT NULL DEFAULT 'video', preferred_days TEXT NOT NULL DEFAULT '', preferred_time TEXT NOT NULL DEFAULT '',
      timezone TEXT NOT NULL DEFAULT 'Africa/Ouagadougou', start_date TEXT NOT NULL, duration_months INTEGER NOT NULL DEFAULT 1 CHECK(duration_months BETWEEN 1 AND 12),
      max_monthly_budget_tokens INTEGER NOT NULL CHECK(max_monthly_budget_tokens BETWEEN 1 AND 1000000), additional_requirements TEXT NOT NULL DEFAULT '',
      required_evaluations INTEGER NOT NULL DEFAULT 2, required_homeworks INTEGER NOT NULL DEFAULT 1,
      required_presence_percent INTEGER NOT NULL DEFAULT 30,
      status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','negotiating','accepted','cancelled','completed')),
      selected_application_id INTEGER, subscription_id INTEGER, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_tutor_subscription_requests_status ON tutor_subscription_requests(status,subject,created_at DESC);
    CREATE INDEX IF NOT EXISTS idx_tutor_subscription_requests_student ON tutor_subscription_requests(student_id,status,created_at DESC);
    CREATE TABLE IF NOT EXISTS tutor_subscription_applications(
      id INTEGER PRIMARY KEY, request_id INTEGER NOT NULL REFERENCES tutor_subscription_requests(id) ON DELETE CASCADE,
      tutor_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, message TEXT NOT NULL,
      sessions_per_week INTEGER NOT NULL CHECK(sessions_per_week BETWEEN 1 AND 14), hours_per_session INTEGER NOT NULL CHECK(hours_per_session BETWEEN 1 AND 8),
      session_mode TEXT NOT NULL DEFAULT 'video', preferred_days TEXT NOT NULL DEFAULT '', preferred_time TEXT NOT NULL DEFAULT '',
      timezone TEXT NOT NULL DEFAULT 'Africa/Ouagadougou', start_date TEXT NOT NULL, duration_months INTEGER NOT NULL DEFAULT 1 CHECK(duration_months BETWEEN 1 AND 12),
      monthly_price_tokens INTEGER NOT NULL CHECK(monthly_price_tokens BETWEEN 1 AND 1000000), status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','selected','rejected','withdrawn')),
      last_proposer_role TEXT NOT NULL DEFAULT 'teacher' CHECK(last_proposer_role IN ('learner','teacher')),
      created_at TEXT NOT NULL, updated_at TEXT NOT NULL, UNIQUE(request_id,tutor_id));
    CREATE INDEX IF NOT EXISTS idx_tutor_subscription_applications_req ON tutor_subscription_applications(request_id,status,created_at DESC);
    CREATE TABLE IF NOT EXISTS tutor_subscription_negotiation_history(
      id INTEGER PRIMARY KEY, application_id INTEGER NOT NULL REFERENCES tutor_subscription_applications(id) ON DELETE CASCADE,
      author_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, author_role TEXT NOT NULL CHECK(author_role IN ('learner','teacher')),
      message TEXT NOT NULL, terms_json TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_tutor_subscription_history_app ON tutor_subscription_negotiation_history(application_id,id);
    CREATE INDEX IF NOT EXISTS idx_tutor_subscription_applications_tutor ON tutor_subscription_applications(tutor_id,status,created_at DESC);
    CREATE TABLE IF NOT EXISTS tutor_monthly_subscriptions(
      id INTEGER PRIMARY KEY, request_id INTEGER NOT NULL UNIQUE REFERENCES tutor_subscription_requests(id) ON DELETE RESTRICT,
      application_id INTEGER NOT NULL REFERENCES tutor_subscription_applications(id) ON DELETE RESTRICT,
      student_id INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT, tutor_id INTEGER NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
      subject TEXT NOT NULL, level TEXT NOT NULL DEFAULT '', goals TEXT NOT NULL,
      sessions_per_week INTEGER NOT NULL CHECK(sessions_per_week BETWEEN 1 AND 14), hours_per_session INTEGER NOT NULL CHECK(hours_per_session BETWEEN 1 AND 8),
      session_mode TEXT NOT NULL, preferred_days TEXT NOT NULL DEFAULT '', preferred_time TEXT NOT NULL DEFAULT '',
      timezone TEXT NOT NULL DEFAULT 'Africa/Ouagadougou', start_date TEXT NOT NULL, duration_months INTEGER NOT NULL DEFAULT 1,
      monthly_price_tokens INTEGER NOT NULL CHECK(monthly_price_tokens>0), monthly_escrow_tokens INTEGER NOT NULL DEFAULT 0 CHECK(monthly_escrow_tokens>=0),
      period_start TEXT NOT NULL, period_end TEXT NOT NULL, term_end_date TEXT NOT NULL DEFAULT '',
      required_evaluations INTEGER NOT NULL DEFAULT 2, required_homeworks INTEGER NOT NULL DEFAULT 1,
      required_presence_percent INTEGER NOT NULL DEFAULT 30,
      status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','renewal_due','cancelled','completed')),
      created_at TEXT NOT NULL, updated_at TEXT NOT NULL, cancelled_at TEXT DEFAULT '');
    CREATE INDEX IF NOT EXISTS idx_tutor_monthly_subscriptions_student ON tutor_monthly_subscriptions(student_id,status,period_end);
    CREATE INDEX IF NOT EXISTS idx_tutor_monthly_subscriptions_tutor ON tutor_monthly_subscriptions(tutor_id,status,period_end);
    """)

    # Owner governance: keep the financial ledger intact while placing reversible holds.
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS owner_transaction_controls(
      id INTEGER PRIMARY KEY, entity_type TEXT NOT NULL CHECK(entity_type IN ('token_payment','cashout','tutor_session')),
      entity_id INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'held' CHECK(status IN ('held','released')),
      reason TEXT NOT NULL DEFAULT '', created_by INTEGER NOT NULL REFERENCES users(id), created_at TEXT NOT NULL,
      released_by INTEGER REFERENCES users(id), released_at TEXT DEFAULT '', UNIQUE(entity_type,entity_id));
    CREATE INDEX IF NOT EXISTS idx_owner_transaction_controls_status ON owner_transaction_controls(status,entity_type,created_at DESC);
    CREATE TABLE IF NOT EXISTS owner_governance_audit(
      id INTEGER PRIMARY KEY, actor_id INTEGER NOT NULL REFERENCES users(id), target_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
      action TEXT NOT NULL, object_type TEXT NOT NULL DEFAULT '', object_id INTEGER, reason TEXT NOT NULL DEFAULT '',
      details_json TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_owner_governance_audit_created ON owner_governance_audit(created_at DESC);
    CREATE TABLE IF NOT EXISTS owner_security_settings(
      user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
      totp_secret TEXT NOT NULL DEFAULT '', pending_secret TEXT NOT NULL DEFAULT '',
      enabled INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0,1)),
      recovery_hashes_json TEXT NOT NULL DEFAULT '[]',
      recovery_display_once TEXT NOT NULL DEFAULT '',
      mfa_failed_attempts INTEGER NOT NULL DEFAULT 0, mfa_blocked_until REAL NOT NULL DEFAULT 0,
      created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS trusted_tutors(
      tutor_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
      trusted_by INTEGER NOT NULL REFERENCES users(id),
      reason TEXT NOT NULL DEFAULT '',
      active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
      created_at TEXT NOT NULL, revoked_at TEXT NOT NULL DEFAULT '');
    CREATE INDEX IF NOT EXISTS idx_trusted_tutors_active ON trusted_tutors(active,created_at DESC);
    """)
    # Enforce case-insensitive usernames on PostgreSQL too (registration normalizes to lowercase).
    conn.execute('CREATE UNIQUE INDEX IF NOT EXISTS idx_users_username_casefold ON users(LOWER(username))')
    owner_security_columns={row[1] for row in conn.execute('PRAGMA table_info(owner_security_settings)').fetchall()}
    if 'recovery_display_once' not in owner_security_columns:
        conn.execute("ALTER TABLE owner_security_settings ADD COLUMN recovery_display_once TEXT NOT NULL DEFAULT ''")
    if 'mfa_failed_attempts' not in owner_security_columns:
        conn.execute('ALTER TABLE owner_security_settings ADD COLUMN mfa_failed_attempts INTEGER NOT NULL DEFAULT 0')
    if 'mfa_blocked_until' not in owner_security_columns:
        conn.execute('ALTER TABLE owner_security_settings ADD COLUMN mfa_blocked_until REAL NOT NULL DEFAULT 0')
    conn.executemany('INSERT OR IGNORE INTO app_settings(key,value) VALUES(?,?)', [
      ('commercial_mode','1'),('token_price_fcfa','100'),('orange_money_number','54513398'),
      ('student_exchange_fee_percent','0'),('tutor_exchange_fee_percent','5'),
      ('commercial_commission_percent','0'),('permanent_course_publication_fee_tokens','10'),
      ('default_course_grant_count','3'),('course_submission_cost','10'),('tutor_session_room_retention_hours','72'),('tutor_session_evaluation_min_questions','5'),('tutor_session_homework_min_questions','10'),('tutor_session_presence_min_percent','30'),
      ('bot_owner_notifications','1'),('bot_prioritize_media','1'),('bot_flag_suspicious_messages','1'),
      ('bot_notify_uploaders','1'),('bot_auto_certify_community_media','0'),
      ('chat_media_cleanup_enabled','1'),('chat_media_retention_minutes','15'),
      ('chat_text_cleanup_enabled','1'),('chat_message_retention_days','30'),
      ('chat_cleanup_last_run','2000-01-01T00:00:00+00:00'),('maintenance_mode','0'),('maintenance_message','Le campus est temporairement en maintenance. Réessaie un peu plus tard.')])
    # Forward-compatible schema migration for existing installations.
    # Upgrade the former one-session-per-account registry to a per-device registry.
    # Keep the old table untouched for rollback; copy any active legacy row once.
    legacy_login_session_columns={row[1] for row in conn.execute('PRAGMA table_info(login_sessions)').fetchall()}
    if legacy_login_session_columns:
        if 'last_activity_at' not in legacy_login_session_columns:
            conn.execute('ALTER TABLE login_sessions ADD COLUMN last_activity_at REAL NOT NULL DEFAULT 0')
            conn.execute('UPDATE login_sessions SET last_activity_at=started_at WHERE last_activity_at=0')
        legacy_rows=conn.execute('SELECT session_id,user_id,started_at,last_activity_at FROM login_sessions').fetchall()
        for legacy_row in legacy_rows:
            conn.execute('INSERT INTO auth_sessions(session_id,user_id,started_at,last_activity_at) VALUES(?,?,?,?) ON CONFLICT(session_id) DO NOTHING',
                         (str(legacy_row['session_id']),int(legacy_row['user_id']),float(legacy_row['started_at']),float(legacy_row['last_activity_at'] or legacy_row['started_at'])))
        # Clear the legacy source after copying: otherwise a later restart could
        # resurrect a revoked legacy browser cookie into the new registry.
        conn.execute('DELETE FROM login_sessions')
    user_columns={row[1] for row in conn.execute('PRAGMA table_info(users)').fetchall()}
    if 'onboarding_completed_at' not in user_columns:
        conn.execute('ALTER TABLE users ADD COLUMN onboarding_completed_at TEXT')
    user_columns={row[1] for row in conn.execute('PRAGMA table_info(users)').fetchall()}
    if 'email' not in user_columns:
        conn.execute("ALTER TABLE users ADD COLUMN email TEXT NOT NULL DEFAULT ''")
    if 'supabase_user_id' not in user_columns:
        conn.execute("ALTER TABLE users ADD COLUMN supabase_user_id TEXT NOT NULL DEFAULT ''")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_supabase_user_id ON users(supabase_user_id) WHERE supabase_user_id<>''")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_email_lower ON users(LOWER(email)) WHERE email<>''")
    for col,definition in {
        'wallet_frozen': "INTEGER NOT NULL DEFAULT 0", 'wallet_frozen_reason': "TEXT NOT NULL DEFAULT ''",
        'wallet_frozen_at': "TEXT DEFAULT ''", 'wallet_frozen_by': 'INTEGER',
        'account_archived': "INTEGER NOT NULL DEFAULT 0", 'account_archived_at': "TEXT DEFAULT ''",
        'account_archived_by': 'INTEGER', 'account_archived_reason': "TEXT NOT NULL DEFAULT ''",
        'account_archived_previous_status': "TEXT NOT NULL DEFAULT ''",
        'is_verified': 'INTEGER NOT NULL DEFAULT 0', 'verified_at': "TEXT NOT NULL DEFAULT ''",
        'verified_by': 'INTEGER',
    }.items():
        if col not in user_columns:
            conn.execute(f'ALTER TABLE users ADD COLUMN {col} {definition}')
    notification_columns={row[1] for row in conn.execute('PRAGMA table_info(notifications)').fetchall()}
    if 'event_key' not in notification_columns:
        conn.execute("ALTER TABLE notifications ADD COLUMN event_key TEXT NOT NULL DEFAULT ''")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_notifications_event_key ON notifications(user_id,event_key) WHERE event_key<>''")
    # Commercial tutor offers/sessions gain delivery-mode and request-marketplace fields.
    offer_columns={row[1] for row in conn.execute('PRAGMA table_info(tutor_service_offers)').fetchall()}
    for col,definition in {'session_mode': "TEXT NOT NULL DEFAULT 'video'", 'availability_text': "TEXT NOT NULL DEFAULT ''"}.items():
        if col not in offer_columns: conn.execute(f'ALTER TABLE tutor_service_offers ADD COLUMN {col} {definition}')
    session_columns={row[1] for row in conn.execute('PRAGMA table_info(tutor_sessions)').fetchall()}
    for col,definition in {
        'session_mode': "TEXT NOT NULL DEFAULT 'video'", 'student_request_id': "INTEGER", 'application_id': "INTEGER",
        'scheduled_start_at': "TEXT NOT NULL DEFAULT ''", 'subscription_id': "INTEGER REFERENCES tutor_monthly_subscriptions(id) ON DELETE SET NULL",
        'required_evaluations': "INTEGER NOT NULL DEFAULT 2", 'required_homeworks': "INTEGER NOT NULL DEFAULT 1",
        'required_presence_percent': "INTEGER NOT NULL DEFAULT 30", 'additional_criteria': "TEXT NOT NULL DEFAULT ''",
        'additional_criteria_verified': "INTEGER NOT NULL DEFAULT 0", 'owner_override': "INTEGER NOT NULL DEFAULT 0",
        'owner_override_reason': "TEXT NOT NULL DEFAULT ''"
    }.items():
        if col not in session_columns: conn.execute(f'ALTER TABLE tutor_sessions ADD COLUMN {col} {definition}')
    # Session assessment uploads, tutor grading, owner-visible settlement audit and private checklists.
    assessment_item_columns={row[1] for row in conn.execute('PRAGMA table_info(tutor_session_assessment_items)').fetchall()}
    for col,definition in {
        'attachment_stored': "TEXT NOT NULL DEFAULT ''", 'attachment_original': "TEXT NOT NULL DEFAULT ''",
        'attachment_mime': "TEXT NOT NULL DEFAULT ''", 'attachment_size': 'INTEGER NOT NULL DEFAULT 0'
    }.items():
        if col not in assessment_item_columns: conn.execute(f'ALTER TABLE tutor_session_assessment_items ADD COLUMN {col} {definition}')
    submission_columns={row[1] for row in conn.execute('PRAGMA table_info(tutor_session_assessment_item_submissions)').fetchall()}
    for col,definition in {
        'attachment_stored': "TEXT NOT NULL DEFAULT ''", 'attachment_original': "TEXT NOT NULL DEFAULT ''",
        'attachment_mime': "TEXT NOT NULL DEFAULT ''", 'attachment_size': 'INTEGER NOT NULL DEFAULT 0',
        'score': 'REAL', 'feedback': "TEXT NOT NULL DEFAULT ''", 'graded_by': 'INTEGER', 'graded_at': "TEXT NOT NULL DEFAULT ''"
    }.items():
        if col not in submission_columns: conn.execute(f'ALTER TABLE tutor_session_assessment_item_submissions ADD COLUMN {col} {definition}')
    # Empty checklist_flow marks sessions created before this workflow; new sessions use the private paired checklist.
    session_columns={row[1] for row in conn.execute('PRAGMA table_info(tutor_sessions)').fetchall()}
    for col,definition in {
        'checklist_flow': "TEXT NOT NULL DEFAULT 'legacy'", 'tutor_payout_tokens': 'INTEGER NOT NULL DEFAULT 0',
        'student_refund_tokens': 'INTEGER NOT NULL DEFAULT 0', 'settlement_ratio': 'REAL NOT NULL DEFAULT 0'
    }.items():
        if col not in session_columns: conn.execute(f'ALTER TABLE tutor_sessions ADD COLUMN {col} {definition}')
    conn.execute('''CREATE TABLE IF NOT EXISTS tutor_session_checklist_answers(
        session_id INTEGER NOT NULL REFERENCES tutor_sessions(id) ON DELETE CASCADE,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        criterion_key TEXT NOT NULL, answer INTEGER NOT NULL CHECK(answer IN (0,1)), answered_at TEXT NOT NULL,
        PRIMARY KEY(session_id,user_id,criterion_key))''')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_session_checklist_user ON tutor_session_checklist_answers(session_id,user_id)')
    conn.executemany('INSERT OR IGNORE INTO app_settings(key,value) VALUES(?,?)', [
        ('tutor_session_homework_missing_weight_percent','60'),
        ('tutor_session_partial_minimum_percent','0'),
    ])
    # Individual session requests preserve the student's own acceptance criteria.
    request_columns={row[1] for row in conn.execute('PRAGMA table_info(student_tutor_requests)').fetchall()}
    for col,definition in {
        'required_evaluations': "INTEGER NOT NULL DEFAULT 2", 'required_homeworks': "INTEGER NOT NULL DEFAULT 1",
        'required_presence_percent': "INTEGER NOT NULL DEFAULT 30", 'additional_criteria': "TEXT NOT NULL DEFAULT ''"
    }.items():
        if col not in request_columns: conn.execute(f'ALTER TABLE student_tutor_requests ADD COLUMN {col} {definition}')
    subscription_request_columns={row[1] for row in conn.execute('PRAGMA table_info(tutor_subscription_requests)').fetchall()}
    for col,definition in {
        'required_evaluations': "INTEGER NOT NULL DEFAULT 2", 'required_homeworks': "INTEGER NOT NULL DEFAULT 1",
        'required_presence_percent': "INTEGER NOT NULL DEFAULT 30"
    }.items():
        if col not in subscription_request_columns: conn.execute(f'ALTER TABLE tutor_subscription_requests ADD COLUMN {col} {definition}')
    monthly_columns={row[1] for row in conn.execute('PRAGMA table_info(tutor_monthly_subscriptions)').fetchall()}
    for col,definition in {
        'required_evaluations': "INTEGER NOT NULL DEFAULT 2", 'required_homeworks': "INTEGER NOT NULL DEFAULT 1",
        'required_presence_percent': "INTEGER NOT NULL DEFAULT 30"
    }.items():
        if col not in monthly_columns: conn.execute(f'ALTER TABLE tutor_monthly_subscriptions ADD COLUMN {col} {definition}')
    workspace_columns={row[1] for row in conn.execute('PRAGMA table_info(tutor_workspaces)').fetchall()}
    if 'tutor_session_id' not in workspace_columns:
        conn.execute('ALTER TABLE tutor_workspaces ADD COLUMN tutor_session_id INTEGER REFERENCES tutor_sessions(id) ON DELETE CASCADE')
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_active_workspace_paid_session ON tutor_workspaces(tutor_session_id) WHERE tutor_session_id IS NOT NULL AND status='active'")
    # Timed pedagogical workflow and 72-hour student resource retention.
    session_columns={row[1] for row in conn.execute('PRAGMA table_info(tutor_sessions)').fetchall()}
    for col,definition in {
        'pedagogical_stage': "TEXT NOT NULL DEFAULT 'not_started'",
        'lesson_started_at': "TEXT DEFAULT ''",
        'lesson_ends_at': "TEXT DEFAULT ''",
        'student_room_expires_at': "TEXT DEFAULT ''",
        'tutor_room_ended_at': "TEXT DEFAULT ''",
        'assessment_released_at': "TEXT DEFAULT ''",
    }.items():
        if col not in session_columns:
            conn.execute(f'ALTER TABLE tutor_sessions ADD COLUMN {col} {definition}')
    application_columns={row[1] for row in conn.execute('PRAGMA table_info(tutor_subscription_applications)').fetchall()}
    if 'last_proposer_role' not in application_columns:
        conn.execute("ALTER TABLE tutor_subscription_applications ADD COLUMN last_proposer_role TEXT NOT NULL DEFAULT 'teacher'")
    conn.execute('CREATE INDEX IF NOT EXISTS idx_tutor_subscription_history_app ON tutor_subscription_negotiation_history(application_id,id)')
    subscription_columns={row[1] for row in conn.execute('PRAGMA table_info(tutor_monthly_subscriptions)').fetchall()}
    if 'term_end_date' not in subscription_columns:
        conn.execute("ALTER TABLE tutor_monthly_subscriptions ADD COLUMN term_end_date TEXT NOT NULL DEFAULT ''")
        conn.execute("UPDATE tutor_monthly_subscriptions SET term_end_date=period_end WHERE term_end_date=''")
    conn.execute('CREATE INDEX IF NOT EXISTS idx_tutor_sessions_subscription ON tutor_sessions(subscription_id,scheduled_start_at)')

    # Additive migration from the original one-evaluation/one-homework model to
    # numbered tasks (two evaluations plus one homework). Keep legacy rows and map
    # their submissions into the new table without deleting the original audit trail.
    legacy_items=conn.execute('SELECT * FROM tutor_session_assessments ORDER BY id').fetchall()
    legacy_id_map={}
    for item in legacy_items:
        slot=1
        conn.execute('INSERT OR IGNORE INTO tutor_session_assessment_items(session_id,kind,slot_no,title,instructions,questions_json,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)',
          (item['session_id'],item['kind'],slot,item['title'],item['instructions'],item['questions_json'],item['status'],item['created_at'],item['updated_at']))
        mapped=conn.execute('SELECT id FROM tutor_session_assessment_items WHERE session_id=? AND kind=? AND slot_no=?',(item['session_id'],item['kind'],slot)).fetchone()
        if mapped: legacy_id_map[int(item['id'])]=int(mapped['id'])
    for old in conn.execute('SELECT * FROM tutor_session_assessment_submissions ORDER BY id').fetchall():
        new_id=legacy_id_map.get(int(old['assessment_id']))
        if new_id:
            conn.execute('INSERT OR IGNORE INTO tutor_session_assessment_item_submissions(item_id,student_id,answers_json,submitted_at) VALUES(?,?,?,?)',(new_id,old['student_id'],old['answers_json'],old['submitted_at']))

    # Backfill already-accepted sessions. SQLite and PostgreSQL have different
    # datetime functions, while these columns intentionally remain ISO-like text.
    conn.execute("UPDATE tutor_sessions SET lesson_started_at=accepted_at WHERE lesson_started_at='' AND accepted_at<>'' AND status='in_progress' AND COALESCE(scheduled_start_at,'')=''")
    if using_postgres():
        conn.execute("UPDATE tutor_sessions SET lesson_ends_at=((accepted_at::timestamptz + make_interval(hours => duration_hours))::text) WHERE lesson_ends_at='' AND accepted_at<>'' AND status='in_progress' AND COALESCE(scheduled_start_at,'')=''")
        conn.execute("UPDATE tutor_sessions SET student_room_expires_at=((lesson_ends_at::timestamptz + interval '72 hours')::text) WHERE student_room_expires_at='' AND lesson_ends_at<>'' AND status='in_progress' AND COALESCE(scheduled_start_at,'')=''")
    else:
        conn.execute("UPDATE tutor_sessions SET lesson_ends_at=datetime(accepted_at, '+' || duration_hours || ' hours') WHERE lesson_ends_at='' AND accepted_at<>'' AND status='in_progress' AND COALESCE(scheduled_start_at,'')=''")
        conn.execute("UPDATE tutor_sessions SET student_room_expires_at=datetime(lesson_ends_at, '+72 hours') WHERE student_room_expires_at='' AND lesson_ends_at<>'' AND status='in_progress' AND COALESCE(scheduled_start_at,'')=''")
    conn.execute("UPDATE tutor_sessions SET pedagogical_stage='live' WHERE status='in_progress' AND pedagogical_stage='not_started' AND accepted_at<>'' AND COALESCE(scheduled_start_at,'')=''")
    payment_columns={row[1] for row in conn.execute('PRAGMA table_info(token_payment_requests)').fetchall()}
    if 'external_payment_verified' not in payment_columns:
        conn.execute('ALTER TABLE token_payment_requests ADD COLUMN external_payment_verified INTEGER NOT NULL DEFAULT 0')
    if 'external_payment_verified_at' not in payment_columns:
        conn.execute("ALTER TABLE token_payment_requests ADD COLUMN external_payment_verified_at TEXT DEFAULT ''")
    if 'external_payment_verified_by' not in payment_columns:
        conn.execute('ALTER TABLE token_payment_requests ADD COLUMN external_payment_verified_by INTEGER REFERENCES users(id)')
    report_columns={row[1] for row in conn.execute('PRAGMA table_info(moderation_reports)').fetchall()}
    if 'target_user_id' not in report_columns:
        conn.execute('ALTER TABLE moderation_reports ADD COLUMN target_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL')
    # Backfill links for legacy reports while the source message still exists.
    conn.execute("""UPDATE moderation_reports SET target_user_id=(SELECT m.user_id FROM community_messages m WHERE m.id=moderation_reports.target_id)
      WHERE target_user_id IS NULL AND target_type='community_message'""")
    conn.execute("""UPDATE moderation_reports SET target_user_id=(SELECT d.sender_id FROM direct_messages d WHERE d.id=moderation_reports.target_id)
      WHERE target_user_id IS NULL AND target_type='direct_message'""")
    conn.execute('CREATE INDEX IF NOT EXISTS idx_reports_target_user ON moderation_reports(target_user_id,status,created_at DESC)')
    conn.execute("UPDATE moderation_reports SET status='dismissed' WHERE status='pending' AND target_user_id IN (SELECT id FROM users WHERE role='owner')")
    conn.execute('CREATE INDEX IF NOT EXISTS idx_disciplinary_cases_user_status ON disciplinary_cases(user_id,status,created_at DESC)')
    course_columns={row[1] for row in conn.execute('PRAGMA table_info(courses)').fetchall()}
    if 'is_hidden' not in course_columns:
        conn.execute('ALTER TABLE courses ADD COLUMN is_hidden INTEGER NOT NULL DEFAULT 0')
    if 'preview_video_asset_id' not in course_columns:
        conn.execute('ALTER TABLE courses ADD COLUMN preview_video_asset_id INTEGER REFERENCES shared_media_assets(id)')
    for table in ('direct_messages','community_messages','group_messages','tutor_workspace_messages','resources','group_documents','tutor_workspace_files'):
        columns={row[1] for row in conn.execute(f'PRAGMA table_info({table})').fetchall()}
        if table in ('direct_messages','community_messages','group_messages','tutor_workspace_messages') and 'attachment_asset_id' not in columns:
            conn.execute(f'ALTER TABLE {table} ADD COLUMN attachment_asset_id INTEGER REFERENCES shared_media_assets(id)')
        if table in ('resources','group_documents','tutor_workspace_files') and 'asset_id' not in columns:
            conn.execute(f'ALTER TABLE {table} ADD COLUMN asset_id INTEGER REFERENCES shared_media_assets(id)')
    assignment_columns={row[1] for row in conn.execute('PRAGMA table_info(assignments)').fetchall()}
    if 'quiz_id' not in assignment_columns:
        conn.execute('ALTER TABLE assignments ADD COLUMN quiz_id INTEGER REFERENCES quizzes(id)')
    # Live competition / duel rooms: additive migrations preserve existing test data.
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS duel_participants(
      id INTEGER PRIMARY KEY,
      duel_id INTEGER NOT NULL REFERENCES duels(id) ON DELETE CASCADE,
      user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      side TEXT NOT NULL DEFAULT 'a' CHECK(side IN ('a','b')),
      team_name TEXT NOT NULL DEFAULT '', joined_at TEXT NOT NULL,
      UNIQUE(duel_id,user_id));
    CREATE INDEX IF NOT EXISTS idx_duel_participants_side ON duel_participants(duel_id,side,joined_at);
    CREATE TABLE IF NOT EXISTS duel_room_messages(
      id INTEGER PRIMARY KEY, duel_id INTEGER NOT NULL REFERENCES duels(id) ON DELETE CASCADE,
      user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      message TEXT NOT NULL, created_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_duel_room_messages ON duel_room_messages(duel_id,id);
    CREATE TABLE IF NOT EXISTS competition_room_messages(
      id INTEGER PRIMARY KEY, competition_id INTEGER NOT NULL REFERENCES competitions(id) ON DELETE CASCADE,
      user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
      message TEXT NOT NULL, created_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_competition_room_messages ON competition_room_messages(competition_id,id);
    """)
    for table, definitions in {
      'competitions': {
        'scheduled_start_at': "TEXT NOT NULL DEFAULT ''",
        'started_at': "TEXT NOT NULL DEFAULT ''",
        'duration_minutes': "INTEGER NOT NULL DEFAULT 30",
        'max_participants': "INTEGER NOT NULL DEFAULT 100",
        'team_size': "INTEGER NOT NULL DEFAULT 4",
        'scoring_rule': "TEXT NOT NULL DEFAULT 'score_then_speed'",
        'rules_text': "TEXT NOT NULL DEFAULT ''",
        'room_code': "TEXT NOT NULL DEFAULT ''",
      },
      'competition_entries': {
        'completion_seconds': "REAL NOT NULL DEFAULT 0",
      },
      'duels': {
        'title': "TEXT NOT NULL DEFAULT ''",
        'mode': "TEXT NOT NULL DEFAULT 'versus'",
        'scheduled_start_at': "TEXT NOT NULL DEFAULT ''",
        'started_at': "TEXT NOT NULL DEFAULT ''",
        'duration_minutes': "INTEGER NOT NULL DEFAULT 15",
        'max_per_team': "INTEGER NOT NULL DEFAULT 4",
        'side_a_name': "TEXT NOT NULL DEFAULT 'Équipe A'",
        'side_b_name': "TEXT NOT NULL DEFAULT 'Équipe B'",
        'scoring_rule': "TEXT NOT NULL DEFAULT 'score_then_speed'",
        'room_code': "TEXT NOT NULL DEFAULT ''",
        'winner_side': "TEXT NOT NULL DEFAULT ''",
      },
    }.items():
      existing={row[1] for row in conn.execute(f'PRAGMA table_info({table})').fetchall()}
      for col, definition in definitions.items():
        if col not in existing:
          conn.execute(f'ALTER TABLE {table} ADD COLUMN {col} {definition}')
    # Existing duels remain accessible in rooms after upgrade.
    conn.execute("INSERT OR IGNORE INTO duel_participants(duel_id,user_id,side,team_name,joined_at) SELECT id,creator_id,'a','',created_at FROM duels")
    conn.execute("INSERT OR IGNORE INTO duel_participants(duel_id,user_id,side,team_name,joined_at) SELECT id,opponent_id,'b','',created_at FROM duels WHERE opponent_id IS NOT NULL")
    conn.execute("UPDATE duels SET title=(SELECT title FROM quizzes WHERE quizzes.id=duels.quiz_id) WHERE title='' OR title IS NULL")
    conn.execute('CREATE INDEX IF NOT EXISTS idx_competition_questions ON competition_questions(competition_id,position)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_competition_schedule ON competitions(status,scheduled_start_at,started_at)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_duel_schedule ON duels(status,scheduled_start_at,started_at)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_shared_media_retention ON shared_media_assets(context_type,created_at)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_tutor_session_media_retention ON tutor_session_media(created_at)')
    for table in ('community_messages','direct_messages','group_messages','tutor_workspace_messages','tutor_session_messages','duel_room_messages','competition_room_messages'):
        conn.execute(f'CREATE INDEX IF NOT EXISTS idx_{table}_retention ON {table}(created_at)')
    conn.commit()
    if using_postgres():
        conn.execute('SELECT pg_advisory_unlock(7312503265)')
    conn.close()

with app.app_context(): init_db()
app.logger.info('Base de données active : %s', 'PostgreSQL via DATABASE_URL' if using_postgres() else 'SQLite local via VAGABOND_DB')

CORE_COURSE_SLUGS = (
    'algorithmique-programmation-c-l1',
    'mathematiques-fondamentales-l1',
    'physique-mecanique-point-l1',
)


def ensure_core_course_catalog(owner_id):
    # Keep exactly three curated starter courses publicly visible.
    # Previous courses are archived to preserve grades, sales, and enrolments.
    c = get_db()
    marker = c.execute("SELECT value FROM app_settings WHERE key='core_course_catalog_v2'").fetchone()
    if marker and str(marker['value']) == 'done':
        return

    stamp = now()
    courses = [
        {
            'title': 'Algorithmique et programmation C',
            'slug': CORE_COURSE_SLUGS[0],
            'subject': 'Informatique',
            'level': 'Débutant → Licence 1',
            'semester': 'Fondations',
            'summary': 'Construire un raisonnement clair, écrire un algorithme, puis le traduire en C et le tester.',
            'description': 'Un parcours pratique pour passer de l’analyse d’un problème à un programme C fiable : variables, entrées/sorties, conditions, boucles, fonctions et tableaux.',
            'lessons': [
                ('Penser avant de coder', 'Décomposer un problème en données d’entrée, traitement et résultats attendus.',
                 'Un programme résout un problème précis. Avant de coder, reformule la consigne, identifie les données disponibles, le résultat attendu et les contraintes.\n\nUn algorithme est une suite finie et ordonnée d’instructions. Pour un calcul de moyenne, les entrées sont les notes, le traitement est leur somme divisée par leur nombre, et la sortie est la moyenne.\n\nTeste ton raisonnement avec un exemple simple, un cas limite et une entrée invalide. Une bonne solution explique aussi pourquoi elle s’arrête et ce qu’elle doit afficher.', ''),
                ('Variables, types et entrées-sorties en C', 'Déclarer des variables adaptées et utiliser scanf/printf avec les bons formats.',
                 'En C, une variable possède un type et une valeur. Les types de base les plus fréquents sont int pour les entiers, float ou double pour les réels et char pour un caractère.\n\nExemple : int age; double poids; char initiale;\n\nAvec printf, le format doit correspondre au type : %d pour int, %f pour double dans printf et %c pour char. Avec scanf, utilise %d pour int, %lf pour double et passe l’adresse de la variable avec &.\n\nValide les saisies et donne des noms qui décrivent leur rôle. Une erreur de format peut produire des résultats inattendus.',
                 '#include <stdio.h>\n\nint main(void) {\n    int age;\n    printf("Quel âge as-tu ? ");\n    if (scanf("%d", &age) != 1 || age < 0) {\n        printf("Entrée invalide.\\n");\n        return 1;\n    }\n    printf("Âge : %d ans\\n", age);\n    return 0;\n}'),
                ('Conditions, boucles et fonctions', 'Choisir une structure de contrôle et isoler un traitement réutilisable.',
                 'Une condition if/else permet de choisir un traitement selon un test. Une boucle for convient souvent lorsqu’on connaît le nombre de répétitions ; while répète tant qu’une condition reste vraie.\n\nPour chaque boucle, précise l’état initial, la condition d’arrêt et la mise à jour. Sans progression vers l’arrêt, une boucle while peut être infinie.\n\nUne fonction donne un nom à une tâche, reçoit éventuellement des paramètres et peut retourner un résultat. Elle facilite la lecture, les tests et la réutilisation. Entraîne-toi en écrivant une fonction qui calcule le maximum de deux entiers.',
                 'int maximum(int a, int b) {\n    return (a > b) ? a : b;\n}')
            ],
            'quiz': [
                ('Quel est le rôle de & dans scanf("%d", &n) ?', ['Obtenir l’adresse de n', 'Multiplier n', 'Afficher n', 'Déclarer n'], 'Obtenir l’adresse de n', 'scanf doit recevoir l’adresse où stocker la valeur saisie.'),
                ('Quelle structure répète des instructions tant qu’une condition est vraie ?', ['if', 'while', 'switch', 'return'], 'while', 'while répète le bloc tant que sa condition reste vraie.'),
                ('Quel type C convient à un entier usuel ?', ['int', 'char*', 'double uniquement', 'void'], 'int', 'int représente les nombres entiers usuels.')
            ]
        },
        {
            'title': 'Mathématiques fondamentales — L1',
            'slug': CORE_COURSE_SLUGS[1],
            'subject': 'Mathématiques',
            'level': 'Lycée → Licence 1',
            'semester': 'Fondations',
            'summary': 'Consolider la logique, les ensembles, les fonctions et la rédaction des raisonnements.',
            'description': 'Un socle progressif pour travailler avec précision : propositions et quantificateurs, calcul algébrique, domaines de définition et étude des fonctions.',
            'lessons': [
                ('Logique, implication et quantificateurs', 'Lire une proposition et distinguer implication, équivalence et quantificateurs.',
                 'Une proposition est un énoncé auquel on peut attribuer une valeur de vérité. P implique Q signifie que lorsque P est vraie, Q doit l’être. La réciproque Q implique P est une affirmation différente.\n\nLe quantificateur ∀ signifie « pour tout » et ∃ signifie « il existe ». Pour réfuter une affirmation universelle, un seul contre-exemple suffit. Pour la démontrer, il faut établir le cas général.\n\nExemple : pour tout réel x, x² ≥ 0. En revanche, x² > 0 pour tout réel est faux, car x=0 constitue un contre-exemple. Dans une démonstration, annonce les hypothèses puis formule clairement la conclusion.', ''),
                ('Ensembles, intervalles et calcul algébrique', 'Manipuler les ensembles et résoudre des égalités ou inégalités simples.',
                 'Un ensemble regroupe des éléments. L’appartenance s’écrit x ∈ A ; l’inclusion A ⊂ B signifie que tout élément de A appartient à B. L’intersection A ∩ B contient les éléments communs, tandis que l’union A ∪ B rassemble les éléments de l’un ou l’autre ensemble.\n\nSur les réels, les intervalles permettent d’exprimer les contraintes. Pour résoudre une inéquation, transforme l’expression sans oublier qu’une multiplication par un nombre négatif inverse le sens de l’inégalité.\n\nVérifie un résultat en remplaçant la variable par une valeur appartenant à l’ensemble solution.', ''),
                ('Fonctions : domaine, image et variations', 'Déterminer un domaine et distinguer image, antécédent et sens de variation.',
                 'Une fonction f associe à chaque x de son domaine une unique valeur f(x). Pour f(x)=1/(x−2), le dénominateur ne doit pas être nul : x ≠ 2. Pour g(x)=√(x+3), il faut x+3 ≥ 0, donc x ≥ −3.\n\nL’image de x est f(x). Un antécédent de y est un x qui vérifie f(x)=y. Une fonction est croissante lorsque x₁ ≤ x₂ entraîne f(x₁) ≤ f(x₂).\n\nDans une étude, commence par le domaine, puis établis les propriétés avec des calculs ou un raisonnement adapté.', '')
            ],
            'quiz': [
                ('Quel élément suffit à réfuter une affirmation vraie pour tout réel ?', ['Un contre-exemple', 'Une illustration', 'Une valeur positive', 'Une approximation'], 'Un contre-exemple', 'Un seul cas qui contredit la propriété universelle la rend fausse.'),
                ('Quel réel faut-il exclure du domaine de f(x)=1/(x−4) ?', ['0', '1', '4', 'Aucun'], '4', 'Le dénominateur ne peut pas être nul.'),
                ('Que signifie x ∈ A ?', ['x est un élément de A', 'A est inclus dans x', 'x est supérieur à A', 'A est vide'], 'x est un élément de A', 'Le symbole ∈ exprime l’appartenance.')
            ]
        },
        {
            'title': 'Physique — Mécanique du point',
            'slug': CORE_COURSE_SLUGS[2],
            'subject': 'Physique',
            'level': 'Terminale → Licence 1',
            'semester': 'Fondations',
            'summary': 'Reprendre les bases du mouvement, des forces et des lois de Newton avec des exercices gradués.',
            'description': 'Un parcours de remise à niveau en mécanique : référentiel, position, vitesse, accélération, mouvements rectilignes, forces, équilibre et dynamique du point matériel.',
            'lessons': [
                ('Référentiel et description du mouvement', 'Choisir un référentiel et décrire une position au cours du temps.',
                 'Un mouvement se décrit par rapport à un référentiel. Il faut préciser l’origine, les axes et l’orientation du temps. La position d’un point est représentée par un vecteur ; en mouvement rectiligne, on peut utiliser une coordonnée x(t).\n\nLa vitesse moyenne est le déplacement divisé par la durée. La vitesse instantanée décrit l’évolution à un instant donné. L’accélération mesure la variation de la vitesse au cours du temps.\n\nAvant un calcul, convertis les unités dans le système international : mètre, seconde, kilogramme. Distingue toujours distance parcourue et déplacement.', ''),
                ('Mouvements rectilignes et équations horaires', 'Utiliser les relations de position, vitesse et accélération pour un mouvement rectiligne.',
                 'Pour un mouvement rectiligne uniforme, la vitesse est constante et x(t)=x₀+vt. Pour un mouvement rectiligne uniformément accéléré, l’accélération a est constante : v(t)=v₀+at et x(t)=x₀+v₀t+(1/2)at².\n\nLorsque le temps n’est pas connu, la relation v²−v₀²=2a(x−x₀) peut être utile. Elle relie les vitesses, l’accélération et le déplacement.\n\nChoisis le sens positif, projette les grandeurs sur l’axe, puis vérifie les unités et le signe du résultat.', ''),
                ('Forces, équilibre et deuxième loi de Newton', 'Faire un bilan des forces et appliquer la relation vectorielle fondamentale de la dynamique.',
                 'Une force est une action mécanique représentée par un vecteur : point d’application, direction, sens et intensité. Près de la Terre, le poids vaut P=mg et est dirigé verticalement vers le bas. Une tension agit le long du fil ; une réaction de support agit au contact.\n\nDessine le système isolé et toutes les forces extérieures. À l’équilibre, leur somme vectorielle est nulle. Dans un référentiel galiléen, la deuxième loi de Newton s’écrit ΣF = m a.\n\nProjette la relation sur des axes adaptés. Ne confonds pas équilibre (accélération nulle) et mouvement uniforme : les deux peuvent correspondre à une résultante nulle.', '')
            ],
            'quiz': [
                ('Quelle est l’unité SI de l’accélération ?', ['m/s', 'm/s²', 'kg·m/s', 'N'], 'm/s²', 'L’accélération est une variation de vitesse par unité de temps.'),
                ('À l’équilibre statique, que vaut la somme vectorielle des forces ?', ['Le poids', 'La masse', 'Le vecteur nul', 'La vitesse'], 'Le vecteur nul', 'Un système à l’équilibre a une résultante des forces nulle.'),
                ('Quelle relation correspond à la deuxième loi de Newton ?', ['ΣF = m a', 'P = m/v', 'v = m a', 'ΣF = 0 dans tous les cas'], 'ΣF = m a', 'La résultante des forces extérieures est égale à la masse multipliée par l’accélération.')
            ]
        }
    ]

    for course in courses:
        row = c.execute('SELECT id FROM courses WHERE slug=?', (course['slug'],)).fetchone()
        if row:
            course_id = int(row['id'])
            c.execute('''UPDATE courses SET title=?,subject=?,level=?,semester=?,summary=?,description=?,
                         status='published',access_type='open',is_hidden=0,updated_at=? WHERE id=?''',
                      (course['title'],course['subject'],course['level'],course['semester'],course['summary'],course['description'],stamp,course_id))
        else:
            cur = c.execute('''INSERT INTO courses(title,slug,subject,level,semester,summary,description,teacher_id,status,access_type,created_at,updated_at,published_at,reviewed_by,reviewed_at,is_hidden)
                VALUES(?,?,?,?,?,?,?,?, 'published','open',?,?,?,?,?,0)''',
                (course['title'],course['slug'],course['subject'],course['level'],course['semester'],course['summary'],course['description'],owner_id,stamp,stamp,stamp,owner_id,stamp))
            course_id = int(cur.lastrowid)

        # Upsert the three canonical lessons by position so a previous version
        # can be refreshed without deleting lesson IDs referenced by progress.
        for position, (title, objectives, content, example) in enumerate(course['lessons'], 1):
            existing_lesson = c.execute('SELECT id FROM lessons WHERE course_id=? AND position=? ORDER BY id LIMIT 1', (course_id,position)).fetchone()
            if existing_lesson:
                lesson_id = int(existing_lesson['id'])
                c.execute('''UPDATE lessons SET title=?,objectives=?,content=?,example_code=?,status='published'
                             WHERE id=?''', (title,objectives,content,example,lesson_id))
                c.execute("UPDATE lessons SET status='archived' WHERE course_id=? AND position=? AND id<>?", (course_id,position,lesson_id))
            else:
                c.execute('''INSERT INTO lessons(course_id,title,objectives,content,example_code,position,status,created_at)
                             VALUES(?,?,?,?,?,?,?,?)''',
                          (course_id,title,objectives,content,example,position,'published',stamp))
        c.execute("UPDATE lessons SET status='archived' WHERE course_id=? AND position NOT IN (1,2,3)", (course_id,))

        assessment_title = f"Évaluation de parcours — {course['title']}"
        quiz = c.execute('SELECT id FROM quizzes WHERE course_id=? AND title=?', (course_id,assessment_title)).fetchone()
        if not quiz:
            qcur = c.execute('''INSERT INTO quizzes(course_id,title,instructions,duration_minutes,max_attempts,pass_percent,status,created_at)
                                VALUES(?,?,?,?,?,?,?,?)''',
                             (course_id,assessment_title,'Évaluation formative : réponds sans consulter le cours, puis lis les explications.',12,3,60,'published',stamp))
            quiz_id = int(qcur.lastrowid)
            for position, (prompt, options, correct, explanation) in enumerate(course['quiz'], 1):
                c.execute('''INSERT INTO questions(quiz_id,prompt,question_type,options_json,correct_json,explanation,points,position)
                             VALUES(?,?,?,?,?,?,?,?)''',
                          (quiz_id,prompt,'mcq',json.dumps(options,ensure_ascii=False),json.dumps(correct,ensure_ascii=False),explanation,1,position))
        else:
            quiz_id = int(quiz['id'])
            c.execute("UPDATE quizzes SET instructions=?,duration_minutes=12,max_attempts=3,pass_percent=60,status='published' WHERE id=?",
                      ('Évaluation formative : réponds sans consulter le cours, puis lis les explications.',quiz_id))
            question_count = int(c.execute('SELECT COUNT(*) FROM questions WHERE quiz_id=?', (quiz_id,)).fetchone()[0])
            if question_count == 0:
                for position, (prompt, options, correct, explanation) in enumerate(course['quiz'], 1):
                    c.execute('''INSERT INTO questions(quiz_id,prompt,question_type,options_json,correct_json,explanation,points,position)
                                 VALUES(?,?,?,?,?,?,?,?)''',
                              (quiz_id,prompt,'mcq',json.dumps(options,ensure_ascii=False),json.dumps(correct,ensure_ascii=False),explanation,1,position))

    placeholders = ','.join('?' for _ in CORE_COURSE_SLUGS)
    old_courses = c.execute(f'SELECT id FROM courses WHERE slug NOT IN ({placeholders})', CORE_COURSE_SLUGS).fetchall()
    old_ids = [int(row['id']) for row in old_courses]
    if old_ids:
        old_marks = ','.join('?' for _ in old_ids)
        c.execute(f"UPDATE courses SET status='archived',is_hidden=1,updated_at=? WHERE id IN ({old_marks})", (stamp,*old_ids))
        c.execute(f"UPDATE lessons SET status='archived' WHERE course_id IN ({old_marks})", old_ids)
        c.execute(f"UPDATE quizzes SET status='archived' WHERE course_id IN ({old_marks})", old_ids)
        c.execute(f"UPDATE assignments SET status='archived' WHERE course_id IN ({old_marks})", old_ids)
        c.execute(f"UPDATE permanent_course_listings SET active=0 WHERE course_id IN ({old_marks})", old_ids)

    c.execute("INSERT INTO app_settings(key,value) VALUES('core_course_catalog_v2','done') ON CONFLICT(key) DO UPDATE SET value=excluded.value")
    c.commit()


def seed_starter_content(owner_id):
    # Compatibility wrapper for the initial owner bootstrap.
    ensure_core_course_catalog(owner_id)


def ensure_course_assessments():
    """Create a subject-specific, automatically graded baseline assessment per course."""
    c=get_db()
    bank={
      'python':[
        ('En Python, que renvoie input() ?', ['Un entier','Une chaîne de caractères','Un booléen','Une liste'], 'Une chaîne de caractères','input() renvoie du texte ; convertir explicitement pour calculer.'),
        ('Quel opérateur teste l’égalité ?', ['=','==','!=','=>'], '==','= affecte une valeur ; == compare deux valeurs.'),
        ('Quel bloc garantit le traitement d’une exception interceptée ?', ['if','for','except','return'], 'except','except permet de traiter une exception levée dans le bloc try.')],
      'math':[
        ('Pour déterminer le domaine de 1/(x−3), quelle valeur faut-il exclure ?', ['x=0','x=1','x=3','Aucune valeur'], 'x=3','Le dénominateur ne doit pas être nul.'),
        ('Pour prouver une affirmation universelle fausse, que suffit-il de fournir ?', ['Un exemple favorable','Un contre-exemple','Une approximation','Un dessin seulement'], 'Un contre-exemple','Un contre-exemple réfute une affirmation universelle.'),
        ('Le déterminant d’une matrice carrée inversible est :', ['Nul','Égal à zéro toujours','Non nul','Toujours égal à un'], 'Non nul','Une matrice carrée est inversible si et seulement si son déterminant est non nul.')],
      'web':[
        ('Quel langage décrit principalement la structure d’une page Web ?', ['HTML','CSS','SQL','Bash'], 'HTML','HTML structure le contenu ; CSS décrit la présentation.'),
        ('Quel rôle joue CSS ?', ['Stocker les données','Mettre en forme la page','Exécuter des requêtes SQL','Chiffrer le réseau'], 'Mettre en forme la page','CSS définit les styles et la mise en page.'),
        ('Quel protocole transporte couramment les pages Web ?', ['HTTP','FTP uniquement','SMTP','DHCP'], 'HTTP','HTTP est un protocole applicatif du Web.')],
      'cyber':[
        ('Avant un test de sécurité, que faut-il vérifier ?', ['L’autorisation écrite et le périmètre','Que le site est populaire','Qu’il n’y a aucun journal','Que le test est invisible'], 'L’autorisation écrite et le périmètre','Les tests doivent respecter les règles d’engagement et le périmètre autorisé.'),
        ('Quel est le but principal d’un rapport de vulnérabilité ?', ['Humilier le propriétaire','Décrire impact, preuve et remédiation','Publier les données privées','Désactiver les journaux'], 'Décrire impact, preuve et remédiation','Un rapport responsable facilite la reproduction contrôlée et la correction.'),
        ('Quelle action est la plus sûre pour apprendre à exploiter une faille ?', ['Tester une cible au hasard','Utiliser un laboratoire autorisé','Scanner tout un réseau public','Récupérer des données réelles'], 'Utiliser un laboratoire autorisé','L’entraînement doit se faire sur une cible explicitement autorisée.')],
      'database':[
        ('Dans une base relationnelle, à quoi sert une clé primaire ?', ['Identifier chaque ligne de façon unique','Décorer une table','Remplacer toutes les colonnes','Créer une sauvegarde'], 'Identifier chaque ligne de façon unique','Une clé primaire identifie sans ambiguïté chaque enregistrement.'),
        ('Quelle instruction SQL lit des lignes ?', ['SELECT','DELETE','DROP','UPDATE'], 'SELECT','SELECT interroge des données.'),
        ('Pourquoi utiliser des requêtes paramétrées ?', ['Pour accélérer l’écran seulement','Pour séparer les données de la requête et réduire les injections SQL','Pour supprimer les index','Pour remplacer les mots de passe'], 'Pour séparer les données de la requête et réduire les injections SQL','Les paramètres empêchent les valeurs saisies d’être interprétées comme du code SQL.')],
      'network':[
        ('Quel est le rôle principal d’une adresse IP ?', ['Identifier une interface sur un réseau IP','Chiffrer automatiquement le disque','Définir le style d’une page','Créer un compte utilisateur'], 'Identifier une interface sur un réseau IP','Une adresse IP sert à l’adressage et au routage des paquets.'),
        ('Quel protocole fournit généralement une résolution de noms de domaine ?', ['DNS','HTML','SSH','CSV'], 'DNS','DNS associe des noms de domaine à des informations comme des adresses IP.'),
        ('HTTPS ajoute notamment à HTTP :', ['Une protection TLS du transport','Un langage de programmation','Une base SQL','Un système de fichiers'], 'Une protection TLS du transport','TLS protège la confidentialité et l’intégrité du transport et authentifie le serveur.')],
      'algorithm':[
        ('Quelle propriété décrit le coût d’un algorithme quand la taille n augmente ?', ['Complexité','Couleur','Encodage HTML','Résolution DNS'], 'Complexité','La complexité décrit notamment l’évolution du temps ou de la mémoire utilisés.'),
        ('Dans une recherche dichotomique sur une liste triée, quelle opération est répétée ?', ['Éliminer environ la moitié de l’intervalle','Parcourir seulement le dernier élément','Trier à chaque comparaison','Supprimer les données'], 'Éliminer environ la moitié de l’intervalle','La recherche dichotomique réduit l’intervalle de recherche de moitié à chaque étape.'),
        ('Quel est l’intérêt d’une fonction dans un programme ?', ['Regrouper une tâche réutilisable','Augmenter systématiquement la mémoire','Remplacer les tests','Éviter tous les paramètres'], 'Regrouper une tâche réutilisable','Une fonction décompose le problème et rend le code réutilisable et testable.')],
      'c':[
        ('Quel outil transforme typiquement un fichier source C en exécutable ?', ['Un compilateur et l’éditeur de liens','Un navigateur','Un tableur','Un serveur DNS'], 'Un compilateur et l’éditeur de liens','Le processus comprend compilation et édition de liens.'),
        ('En C, quel symbole termine généralement une instruction simple ?', [':',';','=>','#'], ';','Les instructions simples C se terminent généralement par un point-virgule.'),
        ('Quel risque est associé à l’accès hors limites d’un tableau ?', ['Comportement indéfini','Correction automatique','Compression garantie','Amélioration de sécurité'], 'Comportement indéfini','Un accès hors limites peut entraîner un comportement indéfini.')],
      'system':[
        ('Quel est le rôle principal d’un système d’exploitation ?', ['Gérer les ressources et fournir des services aux programmes','Créer seulement des présentations','Remplacer le processeur','Compiler tout code automatiquement'], 'Gérer les ressources et fournir des services aux programmes','Le système gère notamment processus, mémoire, fichiers et périphériques.'),
        ('Quel outil Linux affiche le répertoire courant ?', ['pwd','cd','mkdir','rm'], 'pwd','pwd affiche le chemin du répertoire de travail courant.'),
        ('Pourquoi limiter les privilèges d’un processus ?', ['Réduire l’impact d’une compromission','Rendre le mot de passe public','Désactiver les sauvegardes','Accélérer toutes les connexions'], 'Réduire l’impact d’une compromission','Le moindre privilège réduit les actions possibles en cas de problème.')],
      'statistics':[
        ('La moyenne arithmétique de n valeurs est :',['La somme divisée par n','La plus grande valeur','La valeur la plus fréquente uniquement','Toujours zéro'],'La somme divisée par n','La moyenne est la somme des valeurs divisée par leur nombre.'),
        ('Une probabilité classique est comprise entre :',['−1 et 1','0 et 1','0 et 1000','−∞ et +∞'],'0 et 1','Une probabilité est comprise entre 0 et 1.'),
        ('Un échantillon biaisé peut :',['Donner une estimation trompeuse','Garantir une conclusion vraie','Supprimer toute incertitude','Remplacer la population exactement'],'Donner une estimation trompeuse','Le biais d’échantillonnage peut déformer les conclusions.')],
      'ai':[
        ('Pourquoi séparer les données d’entraînement et de test ?', ['Évaluer la généralisation sur des données non utilisées pour entraîner','Augmenter artificiellement le nombre de paramètres','Supprimer les biais automatiquement','Éviter toute mesure'], 'Évaluer la généralisation sur des données non utilisées pour entraîner','Le jeu de test estime les performances sur des exemples tenus à l’écart.'),
        ('Que signifie surapprentissage ?', ['Le modèle apprend trop les particularités des données d’entraînement','Le modèle n’a aucune donnée','Le modèle ne peut jamais être évalué','Les données sont toutes chiffrées'], 'Le modèle apprend trop les particularités des données d’entraînement','Un modèle surajusté généralise mal à de nouvelles données.'),
        ('Pourquoi vérifier la qualité des données ?', ['Les erreurs et biais peuvent fausser les résultats','Pour rendre le modèle toujours parfait','Pour éliminer les tests','Pour éviter de documenter'], 'Les erreurs et biais peuvent fausser les résultats','Les données incomplètes, erronées ou biaisées nuisent aux conclusions.')],
      'software':[
        ('Quel est l’objectif d’un test unitaire ?', ['Vérifier une petite unité de code isolément','Tester uniquement le réseau électrique','Remplacer la documentation','Supprimer les erreurs à coup sûr'], 'Vérifier une petite unité de code isolément','Les tests unitaires vérifient un comportement limité et identifiable.'),
        ('Quel est l’intérêt du contrôle de version ?', ['Suivre les changements et collaborer','Rendre les sauvegardes inutiles','Cacher tous les bugs','Éviter les revues de code'], 'Suivre les changements et collaborer','Le contrôle de version conserve l’historique et facilite la collaboration.'),
        ('Que doit faire un test reproductible ?', ['Donner un résultat cohérent dans les mêmes conditions','Dépendre d’une variable secrète non documentée','Échouer aléatoirement','Modifier les données sans prévenir'], 'Donner un résultat cohérent dans les mêmes conditions','La reproductibilité rend les résultats fiables et les régressions détectables.')],
      'generic':[
        ('Quelle démarche aide à apprendre une notion durablement ?', ['Rappel actif puis exercice et vérification','Relire uniquement sans se tester','Copier la correction sans réfléchir','Éviter les erreurs'], 'Rappel actif puis exercice et vérification','Le rappel actif et la pratique permettent de vérifier ce que l’on sait réellement.'),
        ('Face à une erreur dans un exercice, quelle est la meilleure étape suivante ?', ['Identifier précisément l’étape fautive et la corriger','Effacer tout sans analyser','Mémoriser uniquement le résultat','Abandonner le chapitre'], 'Identifier précisément l’étape fautive et la corriger','L’analyse d’erreur transforme le blocage en objectif de révision.'),
        ('Pourquoi écrire les hypothèses d’un raisonnement ?', ['Pour rendre la conclusion vérifiable','Pour allonger le texte sans raison','Pour remplacer les calculs','Pour éviter toute définition'], 'Pour rendre la conclusion vérifiable','Les hypothèses explicites permettent de suivre et contrôler le raisonnement.')]
    }
    courses=c.execute("SELECT id,title,subject,description FROM courses WHERE status IN ('published','draft','pending_review')").fetchall()
    for course in courses:
        title=f"Évaluation de parcours — {course['title']}"
        if c.execute('SELECT 1 FROM quizzes WHERE course_id=? AND title=?',(course['id'],title)).fetchone(): continue
        legacy_title=f"Auto-évaluation — {course['title']}"
        legacy=c.execute('SELECT id FROM quizzes WHERE course_id=? AND title=?',(course['id'],legacy_title)).fetchone()
        reusable=bool(legacy and not c.execute('SELECT 1 FROM attempts WHERE quiz_id=? LIMIT 1',(legacy['id'],)).fetchone())
        keytext=(course['title']+' '+course['subject']+' '+course['description']).casefold()
        if 'python' in keytext or 'automatisation' in keytext or 'jeu 2d' in keytext: key='python'
        elif 'cyber' in keytext or 'sécurité' in keytext or 'bug bounty' in keytext: key='cyber'
        elif 'base de données' in keytext or 'sql' in keytext: key='database'
        elif 'réseau' in keytext or 'internet et protocoles' in keytext or 'cloud' in keytext or 'distribués' in keytext: key='network'
        elif 'algorithme' in keytext or 'structures de données' in keytext or 'discrètes' in keytext or 'combinatoire' in keytext: key='algorithm'
        elif 'programmation c' in keytext or 'mémoire et compilation' in keytext: key='c'
        elif 'système' in keytext or 'linux' in keytext or 'architecture' in keytext: key='system'
        elif 'probabilit' in keytext or 'statistique' in keytext: key='statistics'
        elif 'intelligence artificielle' in keytext or 'machine learning' in keytext or 'ia —' in keytext: key='ai'
        elif 'logiciel' in keytext or 'tests automatisés' in keytext or 'intégration continue' in keytext or 'git' in keytext or 'terminal' in keytext or 'api' in keytext: key='software'
        elif 'html' in keytext or 'css' in keytext or 'web' in keytext or 'interface' in keytext or 'ux' in keytext: key='web'
        elif 'mathématique' in keytext or 'algèbre' in keytext or 'fonction' in keytext or 'calcul scientifique' in keytext or 'logique' in keytext: key='math'
        else: key='generic'
        if reusable:
            qid=legacy['id']
            c.execute("UPDATE quizzes SET title=?,instructions=?,duration_minutes=15,max_attempts=3,pass_percent=60,status='published' WHERE id=?",(title,'Évaluation formative automatique. Lis les explications après la correction ; le tuteur peut enrichir cette base avec des questions liées à chaque chapitre.',qid))
            c.execute('DELETE FROM questions WHERE quiz_id=?',(qid,))
        else:
            cur=c.execute('INSERT INTO quizzes(course_id,title,instructions,duration_minutes,max_attempts,pass_percent,status,created_at) VALUES(?,?,?,?,?,?,?,?)',(course['id'],title,'Évaluation formative automatique. Lis les explications après la correction ; le tuteur peut enrichir cette base avec des questions liées à chaque chapitre.',15,3,60,'published',now()))
            qid=cur.lastrowid
        for pos,(prompt,options,correct,explanation) in enumerate(bank[key],1):
            c.execute('INSERT INTO questions(quiz_id,prompt,question_type,options_json,correct_json,explanation,points,position) VALUES(?,?,?,?,?,?,?,?)',(qid,prompt,'mcq',json.dumps(options,ensure_ascii=False),json.dumps(correct,ensure_ascii=False),explanation,1,pos))
    c.commit()

with app.app_context():
    existing_owner = get_db().execute("SELECT id FROM users WHERE role='owner' AND status='approved' ORDER BY id LIMIT 1").fetchone()
    if existing_owner:
        ensure_core_course_catalog(int(existing_owner['id']))
    ensure_course_assessments()

def log_action(action, object_type='', object_id=None, details=''):
    user_id = session.get('user_id')
    ip = request.remote_addr or ''
    # Avoid logging passwords, tokens, or complete message bodies.
    get_db().execute('INSERT INTO activity_log(actor_id,action,object_type,object_id,details,ip_address,created_at) VALUES(?,?,?,?,?,?,?)',
        (user_id, action[:80], object_type[:50], object_id, details[:500], ip[:64], now()))


def record_bot_action(c, action, object_type='', object_id=None, details=''):
    """Store bot actions as system activity, not as if the uploading user performed them."""
    c.execute('INSERT INTO activity_log(actor_id,action,object_type,object_id,details,ip_address,created_at) VALUES(NULL,?,?,?,?,?,?)',
        (action[:80],object_type[:50],object_id,details[:500],'',now()))

def _vapid_private_key():
    # Return an environment-provided PEM key; never persist private push keys in source.
    raw = os.environ.get('VAGABOND_VAPID_PRIVATE_KEY', '').strip()
    encoded = os.environ.get('VAGABOND_VAPID_PRIVATE_KEY_B64', '').strip()
    if encoded:
        try:
            return base64.b64decode(encoded).decode('utf-8').strip()
        except Exception:
            app.logger.warning('Web Push private key environment value is not valid base64')
            return ''
    if raw.startswith('base64:'):
        try:
            return base64.b64decode(raw[7:].strip()).decode('utf-8').strip()
        except Exception:
            app.logger.warning('Web Push private key base64 value could not be decoded')
            return ''
    return raw


def _web_push_ready():
    public_key = os.environ.get('VAGABOND_VAPID_PUBLIC_KEY', '').strip()
    private_key = _vapid_private_key()
    subject = os.environ.get('VAGABOND_VAPID_EMAIL', '').strip()
    if not (public_key and private_key and subject):
        return False
    if subject.startswith('https://'):
        parsed = urlparse(subject)
        return bool(parsed.hostname and parsed.scheme == 'https')
    email_address = subject[7:] if subject.lower().startswith('mailto:') else subject
    return bool(re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', email_address))


def _deliver_web_push(subscription_id, subscription_json, payload, private_key, subject):
    """Deliver one push in a worker thread; clean up subscriptions that expired."""
    try:
        from pywebpush import webpush, WebPushException
        webpush(subscription_info=json.loads(subscription_json), data=payload,
                vapid_private_key=private_key, vapid_claims={'sub': subject}, ttl=60, timeout=5)
    except Exception as exc:
        status = getattr(exc, 'status_code', None) or getattr(getattr(exc, 'response', None), 'status_code', None)
        if status in (404, 410):
            try:
                cleanup=connect_database(DB_PATH, timeout=5)
                cleanup.execute('DELETE FROM push_subscriptions WHERE id=?', (subscription_id,))
                cleanup.commit(); cleanup.close()
            except Exception:
                app.logger.warning('Could not remove an expired Web Push subscription')
        elif exc.__class__.__name__ == 'ImportError':
            app.logger.warning('Web Push library unavailable; install requirements.txt to enable push delivery')
        else:
            app.logger.warning('Web Push delivery error (%s, status=%s)', type(exc).__name__, status or 'unknown')


def _send_web_push(c, user_id, title, body, target_url):
    # Best effort only: the in-app notification is stored regardless of push availability.
    if not _web_push_ready():
        return
    pref = c.execute('SELECT browser_enabled FROM notification_preferences WHERE user_id=?', (user_id,)).fetchone()
    if pref and not pref['browser_enabled']:
        return
    subscriptions = c.execute('SELECT id,subscription_json FROM push_subscriptions WHERE user_id=?', (user_id,)).fetchall()
    if not subscriptions:
        return
    payload = json.dumps({'title': title[:180], 'body': body[:240], 'url': target_url}, ensure_ascii=False)
    private_key = _vapid_private_key()
    subject = os.environ.get('VAGABOND_VAPID_EMAIL', '').strip()
    if not subject.startswith('mailto:') and not subject.startswith('https://'):
        subject = 'mailto:' + subject
    for subscription in subscriptions:
        _PUSH_EXECUTOR.submit(_deliver_web_push, subscription['id'], subscription['subscription_json'], payload, private_key, subject)


def create_notification(c, user_id, kind, title, body='', target_url='/', event_key=''):
    target_url = target_url if isinstance(target_url, str) and target_url.startswith('/') and not target_url.startswith('//') else '/notifications'
    if event_key:
        cur = c.execute('INSERT OR IGNORE INTO notifications(user_id,kind,title,body,target_url,created_at,event_key) VALUES(?,?,?,?,?,?,?)',
                  (user_id,kind[:60],title[:180],body[:5000],target_url,now(),event_key[:180]))
    else:
        cur = c.execute('INSERT INTO notifications(user_id,kind,title,body,target_url,created_at,event_key) VALUES(?,?,?,?,?,?,?)',
                  (user_id,kind[:60],title[:180],body[:5000],target_url,now(),''))
    if cur.rowcount:
        _send_web_push(c, user_id, title[:180], body[:600], target_url)
        return cur.lastrowid
    return None

def bot_setting_enabled(c, key, default=True):
    """Read a persisted Bot Campus task switch, with safe defaults for older databases."""
    row=c.execute('SELECT value FROM app_settings WHERE key=?',(key,)).fetchone()
    if not row:
        return bool(default)
    return str(row['value']).strip().lower() in {'1','true','yes','on'}


def notify_owner_action(c, event_key, title, body, target_url='/admin'):
    """Send a clearly attributed bot alert for an owner action requiring attention."""
    if not bot_setting_enabled(c,'bot_owner_notifications',True):
        return
    owner=c.execute("SELECT id FROM users WHERE role='owner' AND status='approved' ORDER BY id LIMIT 1").fetchone()
    if owner:
        bot_title = title if str(title).casefold().startswith('bot campus') else f'Bot Campus : {title}'
        create_notification(c,owner['id'],'approval_required',bot_title,body,target_url,event_key)

def notify_user_ids(c, user_ids, kind, title, body, target_url='/', event_prefix=''):
    for uid in sorted(set(int(x) for x in user_ids if x is not None)):
        create_notification(c,uid,kind,title,body,target_url,f'{event_prefix}:{uid}' if event_prefix else '')

def csrf_token():
    if '_csrf' not in session: session['_csrf'] = secrets.token_urlsafe(32)
    return session['_csrf']


def _maintenance_request_authorized():
    # External scheduler authentication; this secret must never be logged or returned.
    secret = os.environ.get('VAGABOND_CRON_SECRET', '').strip()
    if len(secret) < 32:
        return False
    supplied = request.headers.get('Authorization', '')
    expected = 'Bearer ' + secret
    return len(supplied) == len(expected) and secrets.compare_digest(supplied, expected)


def shared_media_url(asset_id, download=False):
    """Build a protected media URL; authorization is checked from the secure session cookie."""
    values = {'asset_id': int(asset_id)}
    if download:
        values['download'] = '1'
    return url_for('chat_media_view', **values)


def tutor_session_media_url(media_id, download=False):
    """Build a protected tutoring-media URL without putting session markers in the address."""
    values = {'media_id': int(media_id)}
    if download:
        values['download'] = '1'
    return url_for('tutor_session_media_view', **values)


def activate_login_session(user_id):
    """Create or reuse an authenticated session independently for each device/browser.

    A login from a phone, tablet or computer never invalidates another device.
    Tabs in one browser share the same secure cookie and therefore the same session.
    """
    c = get_db()
    current_user_id = session.get('user_id')
    current_sid = session.get('auth_session_id')
    started = time.time()
    c.execute('BEGIN IMMEDIATE')
    c.execute('DELETE FROM auth_sessions WHERE last_activity_at<?', (started - SESSION_TTL_SECONDS,))

    active = None
    if current_user_id and int(current_user_id) == int(user_id) and current_sid:
        active = c.execute('SELECT session_id,started_at,last_activity_at FROM auth_sessions WHERE user_id=? AND session_id=?',
                           (int(user_id), str(current_sid))).fetchone()

    if active:
        try:
            last_seen = float(active['last_activity_at'] or active['started_at'])
        except (TypeError, ValueError):
            last_seen = 0
        if last_seen and started - last_seen < SESSION_TTL_SECONDS:
            c.execute('UPDATE auth_sessions SET last_activity_at=? WHERE user_id=? AND session_id=?',
                      (started, int(user_id), str(current_sid)))
            c.commit()
            session['user_id'] = int(user_id)
            session['auth_session_id'] = str(current_sid)
            session['auth_last_activity_at'] = started
            session.setdefault('auth_started_at', started)
            session.permanent = True
            csrf_token()
            return str(current_sid)
        c.execute('DELETE FROM auth_sessions WHERE user_id=? AND session_id=?', (int(user_id), str(current_sid)))

    # If the browser is switching accounts, revoke only this browser's previous session.
    if current_user_id and int(current_user_id) != int(user_id) and current_sid:
        c.execute('DELETE FROM auth_sessions WHERE user_id=? AND session_id=?',
                  (int(current_user_id), str(current_sid)))

    sid = secrets.token_urlsafe(40)
    c.execute('INSERT INTO auth_sessions(user_id,session_id,started_at,last_activity_at) VALUES(?,?,?,?)',
              (int(user_id), sid, started, started))
    c.commit()
    session.clear()
    session['user_id'] = int(user_id)
    session['auth_session_id'] = sid
    session['auth_started_at'] = started
    session['auth_last_activity_at'] = started
    session.permanent = True
    csrf_token()
    return sid


def chat_user_color(user_id):
    # Stable expanded palette. Colour is only an accent; names and avatars remain cues.
    palette = ('#7b354d', '#245c78', '#6b4d91', '#286a55', '#86511f', '#405d9a', '#8b4937', '#496a70',
               '#8d4565', '#315f4b', '#6b536f', '#9a553e', '#315c83', '#6d6334', '#6b3e32', '#346c72',
               '#8a4f79', '#3f6647', '#6e597f', '#a05d35', '#355a6d', '#79534a', '#4f637e', '#6a5b35',
               '#8b3f4a', '#2f715e', '#5c4b8a', '#875f28', '#3d6a80', '#7b4b5b', '#4f6f43', '#9a624e')
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        uid = 0
    hashed = ((uid & 0xFFFFFFFF) * 2654435761) & 0xFFFFFFFF
    return palette[hashed % len(palette)]


app.jinja_env.globals['chat_user_color'] = chat_user_color
app.jinja_env.globals['csrf_token'] = csrf_token
app.jinja_env.globals['shared_media_url'] = shared_media_url
app.jinja_env.globals['tutor_session_media_url'] = tutor_session_media_url
app.jinja_env.filters['fromjson'] = lambda value: __import__('json').loads(value)
app.jinja_env.globals['roles'] = ROLES
app.jinja_env.globals['admin_permission_labels'] = ADMIN_PERMISSION_LABELS

def admin_has_permission(permission, user=None):
    user = user or getattr(g, 'user', None)
    if not user:
        return False
    role = user['role'] if hasattr(user, 'keys') else user.get('role')
    user_id = user['id'] if hasattr(user, 'keys') else user.get('id')
    if role == 'owner':
        return True
    if role != 'admin':
        return False
    c = get_db()
    configured = c.execute('SELECT 1 FROM admin_permission_profiles WHERE user_id=?', (user_id,)).fetchone()
    if not configured:
        return permission in ADMIN_DEFAULT_PERMISSIONS
    row = c.execute('SELECT enabled FROM admin_permissions WHERE user_id=? AND permission=?', (user_id, permission)).fetchone()
    return bool(row and row['enabled'])

app.jinja_env.globals['admin_has_permission'] = admin_has_permission
@app.errorhandler(500)
def campus_internal_server_error(error):
    """Render a useful non-sensitive error page and log a reference for diagnosis."""
    ref=secrets.token_hex(6)
    original=getattr(error,'original_exception',None)
    if original is not None:
        app.logger.error('Campus error ref=%s method=%s path=%s user_id=%s',ref,request.method,request.path,getattr(getattr(g,'user',None),'__getitem__',lambda _:None)('id') if getattr(g,'user',None) else None,exc_info=(type(original),original,original.__traceback__))
    else:
        app.logger.error('Campus error ref=%s method=%s path=%s',ref,request.method,request.path,exc_info=True)
    if request.accept_mimetypes.best=='application/json' or request.is_json:
        response=jsonify({'ok':False,'error':'Une erreur interne est survenue.','reference':ref})
        response.status_code=500
        response.headers['Cache-Control']='no-store'
        return response
    try: return render_template('error_500.html',reference=ref),500
    except Exception: return make_response(f'Une erreur interne est survenue. Référence : {ref}',500)


@app.before_request
def require_private_site_access():
    """Optional outer password gate for a private test deployment."""
    if os.environ.get('VAGABOND_PRIVATE_ACCESS', '0') != '1':
        return None
    expected_user = os.environ.get('VAGABOND_ACCESS_USER', '')
    expected_password = os.environ.get('VAGABOND_ACCESS_PASSWORD', '')
    # Fail closed: never expose the hosted test site if the gate is misconfigured.
    if not expected_user or not expected_password:
        return make_response('Accès privé non configuré. Contacte le propriétaire du site.', 503)
    auth = request.authorization
    if auth and secrets.compare_digest(auth.username or '', expected_user) and secrets.compare_digest(auth.password or '', expected_password):
        return None
    response = make_response('Authentification requise pour accéder au site de test.', 401)
    response.headers['WWW-Authenticate'] = 'Basic realm="KALYTRON Learning - accès privé", charset="UTF-8"'
    response.headers['Cache-Control'] = 'no-store'
    return response


def _cleanup_stale_live_call_records(c):
    """Close calls whose participants vanished and purge transient WebRTC signalling payloads.

    This stores no audio/video. Long-lived history is limited to participants, mode,
    timestamps and durations; SDP/ICE signalling is removed after an ended call.
    """
    ended = 0
    active_rows = c.execute("SELECT id FROM live_calls WHERE status IN ('ringing','active') ORDER BY id LIMIT 100").fetchall()
    for row in active_rows:
        updated = _live_call_refresh(c, int(row['id']), touched_user_id=None)
        if updated and updated['status'] == 'ended':
            ended += 1
    purged = c.execute("DELETE FROM live_call_signals WHERE call_id IN (SELECT id FROM live_calls WHERE status='ended')").rowcount
    return {'calls_ended': ended, 'signals_purged': max(0, int(purged or 0))}


def _run_chat_retention_cleanup(*, force=False):
    """Run one bounded cleanup pass, coordinated across all web workers by PostgreSQL/SQLite."""
    global _CHAT_RETENTION_LAST_CHECK
    check_now = time.monotonic()
    if not force and check_now - _CHAT_RETENTION_LAST_CHECK < 30:
        return None
    with _CHAT_RETENTION_CHECK_LOCK:
        check_now = time.monotonic()
        if not force and check_now - _CHAT_RETENTION_LAST_CHECK < 30:
            return None
        _CHAT_RETENTION_LAST_CHECK = check_now
    c = None
    try:
        c = get_db()
        stamp = now()
        # A shorter-than-cadence lease lets another worker retry promptly if one exits.
        stale = (datetime.now(timezone.utc) - timedelta(seconds=45)).isoformat(timespec='seconds')
        # Claim the shared cleanup lease atomically so several Gunicorn workers do not
        # run cleanup together. The key is seeded by init_db().
        claimed = c.execute("UPDATE app_settings SET value=? WHERE key='chat_cleanup_last_run' AND (value='' OR value<?)", (stamp, stale))
        if claimed.rowcount != 1:
            c.rollback()
            return None
        result = cleanup_chat_retention(c)
        call_cleanup = _cleanup_stale_live_call_records(c)
        result.update(call_cleanup)
        if result['messages_deleted'] or result['media_deleted']:
            record_bot_action(c, 'chat_retention_cleanup', 'chat_content', None,
                f"Messages supprimés={result['messages_deleted']}; médias de chat supprimés={result['media_deleted']}. Comptes, données système et médias des cours préservés.")
        if result.get('calls_ended') or result.get('signals_purged'):
            record_bot_action(c, 'live_call_cleanup', 'live_calls', None,
                f"Appels abandonnés clôturés={result.get('calls_ended', 0)}; signaux WebRTC temporaires supprimés={result.get('signals_purged', 0)}. Aucun contenu audio/vidéo enregistré.")
        c.commit()
        _unlink_retained_chat_files(result['files_to_remove'], c)
        return result
    except Exception as exc:
        if c is not None:
            try:
                c.rollback()
            except Exception:
                pass
        app.logger.warning('Nettoyage automatique des chats impossible (%s)', type(exc).__name__)
        return None


@app.before_request
def scheduled_chat_retention_cleanup():
    # The private maintenance endpoint performs its own forced pass.
    if request.endpoint in {'static', 'service_worker', 'health', 'internal_maintenance'} or request.path.startswith('/static/'):
        return None
    _run_chat_retention_cleanup(force=False)
    return None


_SESSION_LIFECYCLE_LAST_CHECK = 0.0
_SESSION_LIFECYCLE_CHECK_LOCK = threading.Lock()


def _process_due_tutor_sessions(max_sessions=100):
    # Process a bounded batch of expired live sessions. Conditional updates in
    # refresh_session_lifecycle ensure that overlapping workers cannot transition twice.
    c=get_db()
    limit=max(1,min(500,int(max_sessions or 100)))
    stamp=now()
    due=c.execute("SELECT id FROM tutor_sessions WHERE (status='in_progress' AND pedagogical_stage='live' AND COALESCE(lesson_ends_at,'')<>'' AND lesson_ends_at<=?) OR (pedagogical_stage IN ('assessment','review') AND COALESCE(student_room_expires_at,'')<>'' AND student_room_expires_at<=?) ORDER BY COALESCE(lesson_ends_at,student_room_expires_at),id LIMIT ?",(stamp,stamp,limit)).fetchall()
    transitioned=0
    try:
        for item in due:
            before=c.execute('SELECT status,pedagogical_stage FROM tutor_sessions WHERE id=?',(int(item['id']),)).fetchone()
            updated=refresh_session_lifecycle(c,int(item['id']))
            if before and before['status']=='in_progress' and before['pedagogical_stage']=='live' and updated and updated['status']=='awaiting_confirmation':
                transitioned+=1
        if due: c.commit()
        return {'checked':len(due),'transitioned':transitioned}
    except Exception:
        c.rollback()
        raise


@app.before_request
def scheduled_tutor_session_lifecycle():
    # Fast fallback for ordinary visits; never scan future active sessions.
    global _SESSION_LIFECYCLE_LAST_CHECK
    if request.endpoint in {'static','service_worker','health','internal_maintenance'} or request.path.startswith('/static/'):
        return None
    current=time.monotonic()
    with _SESSION_LIFECYCLE_CHECK_LOCK:
        if current-_SESSION_LIFECYCLE_LAST_CHECK < 5:
            return None
        _SESSION_LIFECYCLE_LAST_CHECK=current
    try:
        result=_process_due_tutor_sessions(100)
        if result['checked']:
            app.logger.info('Échéances tutorat vérifiées : %s dossiers, %s transitions.',result['checked'],result['transitioned'])
    except Exception as exc:
        try: get_db().rollback()
        except Exception: pass
        app.logger.warning('Vérification automatique des échéances de séances impossible (%s)',type(exc).__name__)
    return None


@app.before_request
def load_user_and_check_csrf():
    g.user = None
    # Discard obsolete per-tab markers from cookies created by earlier releases.
    session.pop('auth_tab_session', None)
    session.pop('pending_owner_mfa_tab_nonce', None)
    auth_user_id = session.get('user_id')
    if auth_user_id:
        sid = session.get('auth_session_id')
        last_activity = session.get('auth_last_activity_at', session.get('auth_started_at'))
        active = get_db().execute('SELECT session_id,started_at,last_activity_at FROM auth_sessions WHERE user_id=? AND session_id=?', (auth_user_id, sid)).fetchone()
        invalid_reason = None
        try:
            # The database timestamp is authoritative across requests/devices; the cookie
            # timestamp remains a fallback for a malformed legacy row only.
            last_activity = (active['last_activity_at'] or active['started_at']) if active else last_activity
            expired = (last_activity is None) or (time.time() - float(last_activity) >= SESSION_TTL_SECONDS)
        except (TypeError, ValueError):
            expired = True
        if active and expired:
            invalid_reason = 'Ta session a expiré après 30 jours d’inactivité. Reconnecte-toi.'
            get_db().execute('DELETE FROM auth_sessions WHERE user_id=? AND session_id=?',
                             (auth_user_id, active['session_id']))
            get_db().commit()
        elif not sid or not active or not secrets.compare_digest(str(active['session_id']), str(sid)):
            invalid_reason = 'Cette session a expiré ou a été révoquée. Reconnecte-toi.'

        if invalid_reason:
            session.clear()
            g.user = None
            flash(invalid_reason, 'warning')
            if request.method == 'POST':
                if request.is_json or request.path.startswith('/api/'):
                    response = jsonify({'ok': False, 'error': invalid_reason, 'reauthenticate': True})
                    response.status_code = 401
                    response.headers['Cache-Control'] = 'no-store'
                    return response
                return redirect(url_for('login'))
        else:
            # Multiple tabs and multiple devices are permitted. Each device has its own
            # auth_session_id; tabs in the same browser share the browser cookie.
            g.user = get_db().execute('SELECT * FROM users WHERE id=?', (auth_user_id,)).fetchone()
            if g.user is None and request.endpoint != 'login':
                # An obsolete browser cookie must only clean up its own matching session.
                # Never delete the newer active session belonging to another device.
                if sid:
                    get_db().execute('DELETE FROM auth_sessions WHERE user_id=? AND session_id=?',
                                     (auth_user_id, str(sid)))
                    get_db().commit()
            elif g.user is not None:
                # Polling must not keep an unattended account alive indefinitely. Only normal
                # navigations/actions update activity; a dedicated endpoint handles user activity.
                exempt = (request.path == '/api/presence/heartbeat' or request.path == '/api/unread-counts' or
                          request.path.startswith('/api/live-calls/') or
                          (request.path.startswith('/api/tutor-sessions/') and
                           (request.path.endswith('/messages') or request.path.endswith('/voice-signals') or request.path.endswith('/status'))))
                if not exempt:
                    activity_at = time.time()
                    session['auth_last_activity_at'] = activity_at
                    get_db().execute('UPDATE auth_sessions SET last_activity_at=? WHERE user_id=? AND session_id=?',
                                     (activity_at, int(auth_user_id), str(sid)))
                    # Persist the device activity immediately. Without this commit,
                    # teardown closes the connection and may roll the update back;
                    # the live-stream validator would then see a stale timestamp.
                    get_db().commit()

    if g.user is not None and g.user['role'] != 'owner':
        ban=get_db().execute('SELECT expires_at FROM temporary_bans WHERE user_id=?',(g.user['id'],)).fetchone()
        if ban and parse_dt(ban['expires_at']) <= datetime.now(timezone.utc):
            get_db().execute('DELETE FROM temporary_bans WHERE user_id=?',(g.user['id'],))
            get_db().execute("UPDATE users SET status='approved' WHERE id=? AND status='suspended'",(g.user['id'],))
            get_db().commit(); g.user=get_db().execute('SELECT * FROM users WHERE id=?',(g.user['id'],)).fetchone()
    if request.method == 'POST':
        expected = session.get('_csrf','')
        candidates = [request.headers.get('X-CSRFToken',''), request.form.get('_csrf','')]
        if request.is_json:
            candidates.append((request.get_json(silent=True) or {}).get('_csrf',''))
        valid = bool(expected) and any(token and secrets.compare_digest(str(token), str(expected)) for token in candidates)
        if request.endpoint == 'internal_maintenance':
            valid = _maintenance_request_authorized()
            if not valid:
                abort(404)
        if not valid:
            message = 'Jeton de sécurité invalide. Recharge la page puis réessaie.'
            if request.is_json or request.accept_mimetypes.best == 'application/json' or request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                return jsonify({'ok': False, 'error': message}), 400
            abort(400, message)
    if g.user is not None and g.user['role'] in ('learner','teacher'):
        try:
            pending_confirmation=get_db().execute("SELECT id FROM tutor_sessions WHERE status='awaiting_confirmation' AND ((student_id=? AND student_confirm IS NULL) OR (tutor_id=? AND tutor_confirm IS NULL)) ORDER BY id LIMIT 1",(g.user['id'],g.user['id'])).fetchone()
        except sqlite3.Error:
            pending_confirmation=None
        permitted_endpoints={'tutor_sessions','tutor_session_action','static','csrf_token_api','presence_heartbeat','unread_counts','session_activity_ping'}
        if pending_confirmation and request.endpoint not in permitted_endpoints:
            if request.path.startswith('/api/') or request.is_json:
                return jsonify({'ok':False,'error':'Une confirmation de fin de séance est requise avant de continuer.','confirmation_required':True,'session_id':pending_confirmation['id']}), 423
            flash('Réponds à la confirmation de fin de séance en attente pour poursuivre.','warning')
            return redirect(url_for('tutor_sessions')+'#session-'+str(pending_confirmation['id']))

@app.before_request
def enforce_owner_mfa_and_maintenance():
    endpoint = request.endpoint or ''
    public_endpoints = {'static', 'health', 'login', 'logout', 'register', 'track_registration',
                        'forgot_password', 'resend_confirmation', 'reset_password_page', 'supabase_password_update',
                        'owner_mfa_verify', 'owner_mfa_reverify', 'maintenance_page', 'csrf_token_api'}
    if request.path.startswith('/static/') or endpoint in public_endpoints or endpoint == 'internal_maintenance':
        return None
    if getattr(g, 'user', None) and g.user['role'] == 'owner':
        try:
            enabled = owner_security_is_enabled(get_db(), int(g.user['id']))
        except Exception:
            enabled = False
        verified_at = session.get('owner_mfa_verified_at')
        # MFA is optional. When disabled, the owner keeps full access to the
        # control plane; enabling it adds login verification and step-up checks.
        # Do not silently force MFA on existing deployments whose owner has not opted in.
        if enabled:
            if not verified_at:
                target = request.full_path if request.full_path else request.path
                return redirect(url_for('owner_mfa_reverify', next=target))
            try:
                verification_age = time.time() - float(verified_at)
            except (TypeError, ValueError):
                verification_age = float('inf')
            sensitive_owner_gets = {
                'owner_operations', 'owner_finance_csv', 'owner_activity_csv', 'owner_commerce',
                'owner_commerce_tracking', 'owner_governance', 'owner_advanced_console',
                'owner_system_control', 'owner_security', 'owner_reset_campus',
                'owner_live_surveillance', 'owner_tutor_documents', 'owner_complaints',
                'owner_trusted_tutors',
            }
            requires_fresh_mfa = request.method not in {'GET', 'HEAD', 'OPTIONS'} or endpoint in sensitive_owner_gets
            if verification_age > 10 * 60 and requires_fresh_mfa:
                if endpoint in {'owner_finance_csv', 'owner_activity_csv'}:
                    target = url_for('owner_operations')
                    repeat = '1'
                elif request.method in {'GET', 'HEAD', 'OPTIONS'}:
                    target = safe_redirect_target(request.full_path or request.path)
                    repeat = None
                else:
                    target = safe_redirect_target(request.referrer or url_for('owner_control_center'))
                    repeat = '1'
                return redirect(url_for('owner_mfa_reverify', next=target, repeat=repeat))
    try:
        maintenance_on = setting_int('maintenance_mode', 0) == 1
    except Exception:
        maintenance_on = False
    if not maintenance_on:
        return None
    user = getattr(g, 'user', None)
    if user and user['role'] == 'owner':
        return None
    if user and user['role'] == 'admin' and admin_has_permission('manage_settings', user):
        return None
    try:
        message = setting_value('maintenance_message', 'Le campus est temporairement en maintenance. Réessaie un peu plus tard.')
    except Exception:
        message = 'Le campus est temporairement en maintenance. Réessaie un peu plus tard.'
    response = make_response(render_template('maintenance.html', message=message), 503)
    response.headers['Retry-After'] = '300'
    response.headers['Cache-Control'] = 'no-store'
    return response


@app.after_request
def prevent_stale_session_pages(response):
    # Authenticated pages must not be cached. Also preserve the tab marker across
    # POST/Redirect/GET so ordinary actions continue in the same authenticated tab.
    if response.mimetype == 'text/html' or getattr(g, 'user', None):
        response.headers['Cache-Control'] = 'private, no-store, max-age=0, must-revalidate'
        response.headers['Pragma'] = 'no-cache'
        response.headers['Expires'] = '0'
    # No tab marker is appended to redirects: it previously caused nested next= URLs.
    # Local SQLite development has no cross-worker NOTIFY; fan out successful user writes
    # within this process. Production PostgreSQL publishes inside the DB transaction.
    if (not using_postgres() and request.method in {'POST','PUT','PATCH','DELETE'}
            and response.status_code < 400
            and request.path not in {'/api/presence/heartbeat','/api/session/activity','/api/live/stream','/onboarding/complete'}):
        _broadcast_live_change(_live_topic_for_request_path(request.path))
    response.headers.setdefault('Referrer-Policy', 'no-referrer')
    response.headers.setdefault('X-Content-Type-Options', 'nosniff')
    response.headers.setdefault('X-Frame-Options', 'SAMEORIGIN')
    response.headers.setdefault('Permissions-Policy', 'camera=(self), microphone=(self), display-capture=(self), geolocation=(), payment=(), usb=()')
    response.headers.setdefault('Cross-Origin-Opener-Policy', 'same-origin')
    if app.config.get('SESSION_COOKIE_SECURE'):
        response.headers.setdefault('Strict-Transport-Security', 'max-age=31536000; includeSubDomains')
    return response


def _guide_for_role(role):
    if role == 'owner':
        return {'eyebrow':'GUIDE DU PROPRIÉTAIRE', 'title':'Pilote ton campus en toute confiance', 'intro':'Tu disposes des droits de gouvernance : utilise les actions prioritaires, puis contrôle les contenus et la sécurité.', 'steps':[
            {'title':'Console de gestion', 'body':'Consulte les demandes en attente, les indicateurs et les alertes. Les actions prioritaires sont regroupées dans la console.', 'action':'Ouvrir la console', 'url':url_for('admin')},
            {'title':'Valider les comptes et les contenus', 'body':'Examine les inscriptions, les cours soumis et les demandes avant de leur donner accès au campus.', 'action':'Gérer les demandes', 'url':url_for('admin')+'#inscriptions'},
            {'title':'Modération et signalements', 'body':'Traite les signalements, vérifie les publications et applique les règles de la communauté.', 'action':'Voir les signalements', 'url':url_for('owner_reports')},
            {'title':'Notifications', 'body':'Consulte les alertes, demandes d’approbation et messages. Active les notifications Web Push depuis la page Notifications.', 'action':'Configurer les notifications', 'url':url_for('notifications_page')},
            {'title':'Caisse et transactions', 'body':'Garde le mode commercial désactivé pendant la phase gratuite. Depuis la gestion commerciale, tu pourras activer les ventes, les demandes de jetons, les retraits, les séances rémunérées et le suivi détaillé.', 'action':'Gérer les transactions', 'url':url_for('owner_commerce')},
        ]}
    if role == 'admin':
        return {'eyebrow':'GUIDE ADMINISTRATION', 'title':'Gère uniquement les fonctions qui te sont attribuées', 'intro':'Tes autorisations sont définies par le propriétaire. Les menus et actions non autorisés restent protégés.', 'steps':[
            {'title':'Console de gestion', 'body':'Commence par les demandes en attente et les actions signalées. Les droits disponibles dépendent de ton profil.', 'action':'Ouvrir la console', 'url':url_for('admin')},
            {'title':'Notifications et messages', 'body':'Suis les nouvelles demandes et les échanges. Les notifications hors application sont facultatives et demandent ton autorisation.', 'action':'Ouvrir les notifications', 'url':url_for('notifications_page')},
            {'title':'Respect des accès', 'body':'Ne partage jamais tes identifiants. Si une fonction est bloquée, demande au propriétaire de vérifier tes permissions.', 'action':'Ouvrir le campus', 'url':url_for('index')},
        ]}
    if role == 'teacher':
        return {'eyebrow':'GUIDE ENSEIGNANT / TUTEUR', 'title':'Prépare tes cours et accompagne les apprenants', 'intro':'Ton espace sert à publier des contenus, proposer des exercices et suivre la progression des apprenants.', 'steps':[
            {'title':'Créer un cours', 'body':'Choisis la matière, le niveau, le titre et les objectifs. Enregistre ton contenu puis suis son statut de validation.', 'action':'Créer un cours', 'url':url_for('create_course')},
            {'title':'Organiser tes contenus', 'body':'Ajoute des leçons, ressources et évaluations, puis consulte tes cours et les travaux à corriger.', 'action':'Gérer mes cours', 'url':url_for('my_courses')},
            {'title':'Présenter ton profil', 'body':'Renseigne les matières enseignées et dépose ton dernier diplôme ainsi que ta CNIB valide. Le propriétaire seul consulte les scans et valide le dossier avant les offres rémunérées.', 'action':'Mon profil de tuteur', 'url':url_for('tutor_profile')},
            {'title':'Suivre les séances et revenus', 'body':'Lorsque le mode commercial sera activé, tu pourras publier tes offres, suivre les engagements, confirmer les séances et consulter tes paiements en jetons.', 'action':'Voir mes séances', 'url':url_for('tutor_sessions')},
            {'title':'Rester joignable', 'body':'Consulte les messages et active les notifications Web Push depuis Notifications pour être alerté lorsque le site n’est pas ouvert.', 'action':'Configurer les notifications', 'url':url_for('notifications_page')},
        ]}
    return {'eyebrow':'GUIDE ÉTUDIANT', 'title':'Bienvenue sur ton campus d’apprentissage', 'intro':'Avance à ton rythme : explore un cours, pratique avec les laboratoires, rends tes devoirs et suis tes progrès.', 'steps':[
        {'title':'Demander tes cours de base', 'body':'L’inscription est gratuite. Pour les cours de base, dépose une demande ; le propriétaire accorde le nombre configuré et les cours sont sélectionnés au hasard parmi les cours de base publiés.', 'action':'Demander l’accès aux cours', 'url':url_for('course_access')},
        {'title':'Explorer les cours', 'body':'Parcours le catalogue par matière et niveau. Seuls les cours qui t’ont été attribués ou que tu as achetés sont accessibles.', 'action':'Explorer les cours', 'url':url_for('courses')},
        {'title':'Faire les devoirs et consulter les résultats', 'body':'Retrouve les travaux demandés, envoie tes réponses et vérifie ensuite tes résultats et tes explications.', 'action':'Mes devoirs', 'url':url_for('assignments')},
        {'title':'Pratiquer et collaborer', 'body':'Utilise les laboratoires, rejoins les groupes d’étude et échange avec les autres membres dans le respect des règles.', 'action':'Laboratoires pratiques', 'url':url_for('labs_home')},
        {'title':'Portefeuille si le mode commercial est activé', 'body':'Les jetons, achats de cours et réservations de tuteur n’apparaissent que lorsque le propriétaire active le mode commercial. Chaque achat affiche son équivalent FCFA et son historique.', 'action':'Voir mon portefeuille', 'url':url_for('wallet')},
        {'title':'Suivre ta progression', 'body':'Consulte tes leçons terminées et tes résultats. Active les notifications Web Push pour être averti de nouveaux messages lorsque ton navigateur prend en charge cette fonction.', 'action':'Voir ma progression', 'url':url_for('progression')},
    ]}


def setting_value(key, default=''):
    try:
        row=get_db().execute('SELECT value FROM app_settings WHERE key=?',(key,)).fetchone()
        return row['value'] if row else str(default)
    except Exception:
        return str(default)

def setting_int(key, default=0):
    try: return int(setting_value(key,default))
    except (TypeError,ValueError): return int(default)

def set_setting(c, key, value):
    c.execute('INSERT INTO app_settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',(str(key),str(value)))


def wallet_restriction(c, user_id):
    """Return a user-safe explanation when the wallet cannot initiate a new debit."""
    row=c.execute('SELECT wallet_frozen,wallet_frozen_reason,account_archived FROM users WHERE id=?',(user_id,)).fetchone()
    if not row: return 'Le compte est introuvable.'
    if int(row['account_archived'] or 0): return 'Ce compte est archivé. Les opérations sortantes sont désactivées.'
    if int(row['wallet_frozen'] or 0):
        reason=(row['wallet_frozen_reason'] or '').strip()
        return 'Le portefeuille est temporairement gelé par le propriétaire.' + (f' Motif : {reason}' if reason else '')
    return ''


def owner_audit(c, action, target_user_id=None, object_type='', object_id=None, reason='', details=None):
    payload=json.dumps(details or {},ensure_ascii=False,default=str)
    c.execute('INSERT INTO owner_governance_audit(actor_id,target_user_id,action,object_type,object_id,reason,details_json,created_at) VALUES(?,?,?,?,?,?,?,?)',
      (g.user['id'],target_user_id,action[:80],object_type[:50],object_id,(reason or '')[:700],payload,now()))
    log_action('owner_'+action,object_type,object_id,(reason or '')[:300])


def owner_security_row(c, user_id, create=False):
    row = c.execute('SELECT * FROM owner_security_settings WHERE user_id=?', (int(user_id),)).fetchone()
    if row is None and create:
        stamp = now()
        c.execute('INSERT INTO owner_security_settings(user_id,created_at,updated_at) VALUES(?,?,?) ON CONFLICT(user_id) DO NOTHING',
                  (int(user_id), stamp, stamp))
        c.commit()
        row = c.execute('SELECT * FROM owner_security_settings WHERE user_id=?', (int(user_id),)).fetchone()
    return row


def owner_security_is_enabled(c, user_id):
    row = c.execute('SELECT enabled FROM owner_security_settings WHERE user_id=?', (int(user_id),)).fetchone()
    return bool(row and int(row['enabled'] or 0) == 1)


def is_trusted_tutor(c, user_id):
    """Only approved teacher accounts with an approved tutor profile receive the course-review exemption."""
    return bool(c.execute("""SELECT 1 FROM trusted_tutors tt
        JOIN users u ON u.id=tt.tutor_id
        JOIN tutor_profiles p ON p.user_id=u.id
        WHERE tt.tutor_id=? AND tt.active=1 AND u.role='teacher'
          AND u.status='approved' AND p.status='approved'""", (int(user_id),)).fetchone())


def _consume_owner_recovery(c, user_id, supplied_code):
    row = owner_security_row(c, user_id)
    if not row or not row['enabled']:
        return False
    try:
        hashes = json.loads(row['recovery_hashes_json'] or '[]')
        if not isinstance(hashes, list): hashes = []
    except (TypeError, ValueError):
        hashes = []
    ok, remaining = consume_recovery_code(supplied_code, hashes, APP_SECRET)
    if ok:
        c.execute('UPDATE owner_security_settings SET recovery_hashes_json=?,updated_at=? WHERE user_id=?',
                  (json.dumps(remaining), now(), int(user_id)))
        c.commit()
    return ok


def verify_owner_mfa_code(c, user_id, supplied_code, *, allow_recovery=True):
    row = owner_security_row(c, user_id)
    if not row or not row['enabled']:
        return False, False
    stored_secret = str(row['totp_secret'] or '')
    decoded_secret = reveal_totp_secret(stored_secret, APP_SECRET)
    if decoded_secret and verify_totp(decoded_secret, supplied_code):
        if stored_secret and not stored_secret.startswith('fernet:v1:'):
            c.execute('UPDATE owner_security_settings SET totp_secret=?,updated_at=? WHERE user_id=?',
                      (protect_totp_secret(stored_secret, APP_SECRET), now(), int(user_id)))
            c.commit()
        return True, False
    if allow_recovery and _consume_owner_recovery(c, user_id, supplied_code):
        return True, True
    return False, False


def transaction_is_held(c, entity_type, entity_id):
    row=c.execute("SELECT 1 FROM owner_transaction_controls WHERE entity_type=? AND entity_id=? AND status='held'",(entity_type,int(entity_id))).fetchone()
    return bool(row)


# Chat attachments are the only shared assets with timed deletion. Course media,
# group documents and workspace files are intentionally outside this allowlist.
CHAT_MEDIA_CONTEXTS = {
    'community_message': 'community_messages',
    'direct_message': 'direct_messages',
    'group_message': 'group_messages',
    'workspace_message': 'tutor_workspace_messages',
}
CHAT_TEXT_TABLES = (
    ('community_messages', 'community_message'),
    ('direct_messages', 'direct_message'),
    ('group_messages', 'group_message'),
    ('tutor_workspace_messages', 'workspace_message'),
    ('tutor_session_messages', None),
    ('duel_room_messages', None),
    ('competition_room_messages', None),
)


def _queue_chat_file(files_to_remove, stored_name):
    """Collect a plain basename; unlink only after the related DB deletion commits."""
    name = str(stored_name or '').strip()
    if name and Path(name).name == name and name not in {'.', '..'}:
        files_to_remove.append(name)


def _unlink_retained_chat_files(files_to_remove, c=None):
    # Never unlink a path still referenced by any course/resource/payment/document
    # record or by a newer media row, even if a legacy duplicate filename exists.
    reference_query = """SELECT 1 FROM shared_media_assets WHERE stored_name=?
      UNION ALL SELECT 1 FROM tutor_session_media WHERE stored_name=?
      UNION ALL SELECT 1 FROM resources WHERE stored_name=?
      UNION ALL SELECT 1 FROM group_documents WHERE stored_name=?
      UNION ALL SELECT 1 FROM tutor_workspace_files WHERE stored_name=?
      UNION ALL SELECT 1 FROM assignment_submissions WHERE stored_name=?
      UNION ALL SELECT 1 FROM token_payment_requests WHERE proof_stored=? LIMIT 1"""
    for stored_name in set(files_to_remove or ()):
        try:
            if Path(str(stored_name)).name != stored_name or stored_name in {'.', '..'}:
                continue
            if c is not None and c.execute(reference_query, (stored_name,) * 7).fetchone():
                continue
            (UPLOADS / stored_name).unlink(missing_ok=True)
        except Exception as exc:
            app.logger.warning('Impossible de supprimer un fichier de chat expiré (%s)', type(exc).__name__)


def _delete_chat_asset_records(c, *, context_type, context_id, table=None, files_to_remove):
    """Delete the media records attached to one chat message; only allowlisted contexts."""
    if context_type not in CHAT_MEDIA_CONTEXTS:
        return 0
    if table:
        c.execute(
            f"UPDATE {table} SET attachment_asset_id=NULL, "
            "message=CASE WHEN TRIM(message) IN ('Média partagé','Media partage','Média partagé.') "
            "THEN 'Média expiré automatiquement.' ELSE message END WHERE id=?",
            (context_id,))
    assets = c.execute('SELECT id,stored_name FROM shared_media_assets WHERE context_type=? AND context_id=?',
                       (context_type, context_id)).fetchall()
    for asset in assets:
        _queue_chat_file(files_to_remove, asset['stored_name'])
        c.execute('DELETE FROM shared_media_assets WHERE id=? AND context_type=?', (asset['id'], context_type))
    return len(assets)


def cleanup_chat_retention(c):
    """Prune old chat messages/media; preserve accounts, system records and all course files."""
    result = {'messages_deleted': 0, 'media_deleted': 0, 'files_to_remove': []}
    media_enabled = bot_setting_enabled(c, 'chat_media_cleanup_enabled', True)
    text_enabled = bot_setting_enabled(c, 'chat_text_cleanup_enabled', True)
    media_minutes = max(1, min(43200, setting_int('chat_media_retention_minutes', 15)))
    text_days = max(1, min(3650, setting_int('chat_message_retention_days', 30)))
    stamp_dt = datetime.now(timezone.utc)

    if media_enabled:
        media_cutoff = (stamp_dt - timedelta(minutes=media_minutes)).isoformat(timespec='seconds')
        contexts = tuple(CHAT_MEDIA_CONTEXTS.keys())
        placeholders = ','.join('?' for _ in contexts)
        rows = c.execute(
            f"SELECT id,context_type,context_id,stored_name FROM shared_media_assets "
            f"WHERE context_type IN ({placeholders}) AND created_at<? ORDER BY id LIMIT 500",
            (*contexts, media_cutoff)).fetchall()
        for asset in rows:
            table = CHAT_MEDIA_CONTEXTS.get(asset['context_type'])
            if table:
                c.execute(
                    f"UPDATE {table} SET attachment_asset_id=NULL, "
                    "message=CASE WHEN TRIM(message) IN ('Média partagé','Media partage','Média partagé.') "
                    "THEN 'Média expiré automatiquement.' ELSE message END WHERE id=?",
                    (asset['context_id'],))
            _queue_chat_file(result['files_to_remove'], asset['stored_name'])
            c.execute('DELETE FROM shared_media_assets WHERE id=? AND context_type=?',
                      (asset['id'], asset['context_type']))
            result['media_deleted'] += 1

        # These are attachments in tutor session chats. Pedagogical journals, lesson
        # material, evaluations and the underlying session records are not touched.
        tutor_files = c.execute(
            "SELECT id,message_id,stored_name FROM tutor_session_media WHERE created_at<? ORDER BY id LIMIT 500",
            (media_cutoff,)).fetchall()
        for item in tutor_files:
            _queue_chat_file(result['files_to_remove'], item['stored_name'])
            c.execute(
                "UPDATE tutor_session_messages SET message=CASE WHEN TRIM(message) IN ('Média partagé','Media partage','Média partagé.') "
                "THEN 'Média expiré automatiquement.' ELSE message END WHERE id=?",
                (item['message_id'],))
            c.execute('DELETE FROM tutor_session_media WHERE id=?', (item['id'],))
            result['media_deleted'] += 1

    if text_enabled:
        text_cutoff = (stamp_dt - timedelta(days=text_days)).isoformat(timespec='seconds')
        # Batches prevent a cleanup from blocking ordinary page requests for too long.
        for table, context_type in CHAT_TEXT_TABLES:
            rows = c.execute(f'SELECT id FROM {table} WHERE created_at<? ORDER BY id LIMIT 250',
                             (text_cutoff,)).fetchall()
            for item in rows:
                message_id = int(item['id'])
                if context_type:
                    result['media_deleted'] += _delete_chat_asset_records(
                        c, context_type=context_type, context_id=message_id, table=table,
                        files_to_remove=result['files_to_remove'])
                if table == 'tutor_session_messages':
                    session_files = c.execute(
                        'SELECT id,stored_name FROM tutor_session_media WHERE message_id=?', (message_id,)).fetchall()
                    for media in session_files:
                        _queue_chat_file(result['files_to_remove'], media['stored_name'])
                        c.execute('DELETE FROM tutor_session_media WHERE id=?', (media['id'],))
                        result['media_deleted'] += 1
                c.execute(f'DELETE FROM {table} WHERE id=?', (message_id,))
                result['messages_deleted'] += 1
    return result

def record_platform_event(c, event_key, event_type, reference_type='', reference_id=None, user_id=None, tokens_delta=0, fcfa_delta=0, description=''):
    """Idempotent internal audit ledger; does not replace bank/operator statements."""
    c.execute('INSERT OR IGNORE INTO platform_ledger(event_key,event_type,reference_type,reference_id,user_id,tokens_delta,fcfa_delta,description,created_at) VALUES(?,?,?,?,?,?,?,?,?)',
              (str(event_key)[:160],str(event_type)[:80],str(reference_type)[:80],reference_id,user_id,int(tokens_delta),int(fcfa_delta),str(description)[:1000],now()))

def commerce_required(fn):
    @wraps(fn)
    @login_required
    def wrapped(*args, **kwargs):
        if setting_int('commercial_mode',0)!=1:
            if g.user and g.user['role']=='owner':
                flash('Le mode commercial est désactivé. Active-le dans la gestion commerciale pour tester cette fonction.','info')
                return redirect(url_for('owner_commerce'))
            abort(404)
        return fn(*args,**kwargs)
    return wrapped

def secure_private_filename(prefix, upload):
    original=secure_filename(upload.filename or '')[:180]
    ext=Path(original).suffix.lower()
    if ext not in {'.pdf','.png','.jpg','.jpeg','.webp'}:
        raise ValueError('Format invalide : seuls PDF, PNG, JPG et WEBP sont admis.')
    stored=f'{prefix}_{secrets.token_hex(20)}{ext}'
    return stored, original

CHAT_IMAGE_EXTS={'.png','.jpg','.jpeg','.webp','.gif'}
CHAT_VIDEO_EXTS={'.mp4','.webm','.ogv','.ogg'}
COURSE_VIDEO_EXTS={'.mp4','.webm','.ogv','.ogg'}
CHAT_IMAGE_MAX_BYTES=12*1024*1024
CHAT_VIDEO_MAX_BYTES=50*1024*1024
COURSE_VIDEO_MAX_BYTES=150*1024*1024

def _uploaded_file_size(upload):
    try:
        upload.stream.seek(0, os.SEEK_END); size=upload.stream.tell(); upload.stream.seek(0)
        return int(size)
    except Exception:
        return 0

def _allowed_media_upload(upload, kind='chat'):
    original=secure_filename(upload.filename or '')[:180]
    ext=Path(original).suffix.lower()
    if not original: raise ValueError('Le nom du fichier est invalide.')
    if kind=='course_video': allowed=COURSE_VIDEO_EXTS; max_bytes=COURSE_VIDEO_MAX_BYTES
    else: allowed=CHAT_IMAGE_EXTS|CHAT_VIDEO_EXTS; max_bytes=CHAT_IMAGE_MAX_BYTES if ext in CHAT_IMAGE_EXTS else CHAT_VIDEO_MAX_BYTES
    if ext not in allowed: raise ValueError('Formats acceptés : photos PNG/JPG/WEBP/GIF et vidéos MP4/WebM/OGV.')
    size=_uploaded_file_size(upload)
    if size<=0: raise ValueError('Le fichier est vide ou illisible.')
    if size>max_bytes:
        limit='150 Mo' if kind=='course_video' else ('12 Mo pour une photo' if ext in CHAT_IMAGE_EXTS else '50 Mo pour une vidéo')
        raise ValueError(f'Fichier trop volumineux : limite de {limit}.')
    mime_map={'.png':'image/png','.jpg':'image/jpeg','.jpeg':'image/jpeg','.webp':'image/webp','.gif':'image/gif','.mp4':'video/mp4','.webm':'video/webm','.ogv':'video/ogg','.ogg':'video/ogg'}
    return original, ext, size, mime_map.get(ext,'application/octet-stream')

def register_existing_media_asset(c, context_type, context_id, uploader_id, original, stored, mime_type=None, size_bytes=None):
    path=UPLOADS/stored
    mime_type=mime_type or mimetypes.guess_type(original)[0] or 'application/octet-stream'
    size_bytes=size_bytes if size_bytes is not None else (path.stat().st_size if path.is_file() else 0)
    cur=c.execute('INSERT INTO shared_media_assets(uploader_id,context_type,context_id,original_name,stored_name,mime_type,size_bytes,created_at) VALUES(?,?,?,?,?,?,?,?)',(uploader_id,context_type,int(context_id),original,stored,mime_type,int(size_bytes),now()))
    return cur.lastrowid

def _media_signature_matches(path, mime_type):
    """Small, deterministic file-signature check used by Bot Campus technical triage."""
    try:
        with open(path,'rb') as stream:
            head=stream.read(16)
    except OSError:
        return False
    if mime_type=='image/png': return head.startswith(b'\x89PNG\r\n\x1a\n')
    if mime_type=='image/jpeg': return head.startswith(b'\xff\xd8\xff')
    if mime_type=='image/gif': return head.startswith((b'GIF87a',b'GIF89a'))
    if mime_type=='image/webp': return len(head)>=12 and head[:4]==b'RIFF' and head[8:12]==b'WEBP'
    if mime_type=='video/mp4': return len(head)>=8 and head[4:8]==b'ftyp'
    if mime_type=='video/webm': return head.startswith(b'\x1a\x45\xdf\xa3')
    if mime_type=='video/ogg': return head.startswith(b'OggS')
    return False


def bot_auto_certify_media_asset(c, asset_id):
    """Optionally mark a general-chat upload as technically checked, never as AI content-safe."""
    if not bot_setting_enabled(c,'bot_auto_certify_community_media',False):
        return False
    asset=c.execute('SELECT * FROM shared_media_assets WHERE id=?',(int(asset_id),)).fetchone()
    if not asset or asset['status']!='pending' or asset['context_type']!='community_message':
        return False
    path=UPLOADS/asset['stored_name']
    try:
        actual_size=path.stat().st_size if path.is_file() else 0
    except OSError:
        actual_size=0
    type_limit=CHAT_IMAGE_MAX_BYTES if str(asset['mime_type']).startswith('image/') else CHAT_VIDEO_MAX_BYTES
    message=c.execute('SELECT message FROM community_messages WHERE id=?',(asset['context_id'],)).fetchone()
    caption=(message['message'] if message else '') or ''
    suspicious=(r'\bmenace\b',r'\bje vais te tuer\b',r'\badresse personnelle\b',r'\bmot de passe\b',r'https?://\S+.*https?://\S+')
    # Existing text heuristics can hold an upload for owner review; automated mode does not bypass them.
    if not path.is_file() or actual_size<=0 or actual_size>type_limit or not _media_signature_matches(path,asset['mime_type']) or any(re.search(pattern,caption,re.I) for pattern in suspicious):
        return False
    label='Contrôle technique automatique · Bot Campus'
    note='Type de fichier, signature et taille contrôlés automatiquement. Le contenu visuel/sonore n’a pas été analysé par une IA ni validé humainement.'
    updated=c.execute("UPDATE shared_media_assets SET status='certified',certification_label=?,review_note=?,reviewed_by=NULL,reviewed_at=? WHERE id=? AND status='pending'",(label,note,now(),asset_id))
    if updated.rowcount != 1:
        return False
    record_bot_action(c,'bot_media_technical_validation','shared_media_asset',asset_id,'Validation technique automatique; aucune analyse visuelle sémantique')
    if bot_setting_enabled(c,'bot_notify_uploaders',True):
        create_notification(c,asset['uploader_id'],'media_review_result','Bot Campus : contrôle technique terminé',f'Le fichier « {asset["original_name"]} » a passé les contrôles techniques automatiques. Son contenu visuel/sonore n’a pas été analysé par une IA ni validé humainement.',url_for('community'),f'bot-media-tech:{asset_id}')
    return True


def save_media_asset(c, upload, context_type, context_id, uploader_id, kind='chat'):
    original,ext,size,mime_type=_allowed_media_upload(upload,kind)
    stored=('course_' if kind=='course_video' else 'chat_')+secrets.token_hex(20)+ext
    target=UPLOADS/stored; upload.save(target)
    actual_size=target.stat().st_size if target.exists() else 0
    limit=COURSE_VIDEO_MAX_BYTES if kind=='course_video' else (CHAT_IMAGE_MAX_BYTES if ext in CHAT_IMAGE_EXTS else CHAT_VIDEO_MAX_BYTES)
    if actual_size<=0 or actual_size>limit:
        target.unlink(missing_ok=True); raise ValueError('Le fichier reçu ne respecte pas la limite de taille autorisée.')
    cur=c.execute('INSERT INTO shared_media_assets(uploader_id,context_type,context_id,original_name,stored_name,mime_type,size_bytes,created_at) VALUES(?,?,?,?,?,?,?,?)',(uploader_id,context_type,int(context_id),original,stored,mime_type,actual_size,now()))
    asset_id=cur.lastrowid
    # The owner can opt into technical auto-validation for general-chat media only.
    # It checks signature/size and holds suspicious captions for human review.
    bot_auto_certify_media_asset(c,asset_id)
    return asset_id

def _asset_dict(c, asset_id):
    if not asset_id: return None
    row=c.execute('SELECT id,original_name,mime_type,size_bytes,status,certification_label FROM shared_media_assets WHERE id=?',(asset_id,)).fetchone()
    return dict(row) if row else None

def _utc_dt(value):
    try:
        parsed = datetime.fromisoformat(str(value or '').replace('Z', '+00:00'))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


SESSION_HOMEWORK_UPLOAD_MAX_BYTES = 12 * 1024 * 1024
SESSION_HOMEWORK_EXTENSIONS = {'.pdf', '.png', '.jpg', '.jpeg', '.webp'}


def _save_session_homework_upload(upload, prefix):
    """Store a private PDF/image for a session homework; never expose a static URL."""
    stored, original = secure_private_filename(prefix, upload)
    size = _uploaded_file_size(upload)
    if size <= 0 or size > SESSION_HOMEWORK_UPLOAD_MAX_BYTES:
        raise ValueError('Le document doit peser entre 1 octet et 12 Mo.')
    ext = Path(original).suffix.lower()
    upload.stream.seek(0)
    head = upload.stream.read(16)
    upload.stream.seek(0)
    signatures = {
        '.pdf': head.startswith(b'%PDF-'),
        '.png': head.startswith(b'\x89PNG\r\n\x1a\n'),
        '.jpg': head.startswith(b'\xff\xd8\xff'),
        '.jpeg': head.startswith(b'\xff\xd8\xff'),
        '.webp': len(head) >= 12 and head[:4] == b'RIFF' and head[8:12] == b'WEBP',
    }
    if not signatures.get(ext, False):
        raise ValueError('Le contenu du fichier ne correspond pas à son extension. Choisis un vrai PDF, PNG, JPG ou WEBP.')
    mime = {'.pdf':'application/pdf','.png':'image/png','.jpg':'image/jpeg','.jpeg':'image/jpeg','.webp':'image/webp'}[ext]
    target = PRIVATE_UPLOADS / stored
    upload.save(target)
    actual = target.stat().st_size if target.exists() else 0
    if actual != size or actual <= 0 or actual > SESSION_HOMEWORK_UPLOAD_MAX_BYTES:
        target.unlink(missing_ok=True)
        raise ValueError('Le fichier reçu est incomplet ou dépasse 12 Mo.')
    return stored, original, mime, actual


def session_checklist_questions(row, role):
    """Questions de suivi simples; participant responses are stored and shown independently."""
    is_tutor = role == 'teacher'
    questions = [
        ('session_happened', 'La séance a-t-elle réellement eu lieu jusqu’au bout ?' if not is_tutor else 'Avez-vous réellement assuré la séance jusqu’au bout ?'),
        ('lesson_delivered', 'Le tuteur a-t-il présenté le mini-cours prévu ?' if not is_tutor else 'Avez-vous présenté le mini-cours prévu ?'),
    ]
    for slot in range(1, max(0, min(2, int(row['required_evaluations'] or 0))) + 1):
        questions.append((f'evaluation_{slot}', f'Le tuteur a-t-il réalisé l’évaluation {slot} avec vous ?' if not is_tutor else f'Avez-vous réalisé l’évaluation {slot} avec l’élève ?'))
    for slot in range(1, max(0, min(2, int(row['required_homeworks'] or 0))) + 1):
        questions.append((f'homework_{slot}', f'Le tuteur vous a-t-il remis le devoir {slot} et corrigé votre copie si elle a été rendue ?' if not is_tutor else f'Avez-vous remis le devoir {slot} et corrigé la copie si elle vous a été rendue ?'))
    questions.append(('tutor_presence', 'Le tuteur est-il resté présent et disponible pendant la durée convenue ?' if not is_tutor else 'Êtes-vous resté présent et disponible pendant la durée convenue ?'))
    return questions


def _session_checklist_answers(c, session_id):
    rows = c.execute('SELECT user_id,criterion_key,answer,answered_at FROM tutor_session_checklist_answers WHERE session_id=? ORDER BY user_id,criterion_key',(session_id,)).fetchall()
    out = {}
    for r in rows:
        out.setdefault(int(r['user_id']), {})[r['criterion_key']] = int(r['answer'])
    return out


def _homework_item_is_published(item, minimum):
    if not item or item['status'] != 'published':
        return False
    if (item['attachment_stored'] or '').strip():
        return True
    try: questions = json.loads(item['questions_json'] or '[]')
    except (TypeError, ValueError): questions = []
    return len(questions) >= minimum and all(str(q.get('prompt','')).strip() and str(q.get('expected_answer','')).strip() and str(q.get('explanation','')).strip() for q in questions)


def _homework_slot_completed(c, session_id, slot_no, minimum):
    item = c.execute("SELECT * FROM tutor_session_assessment_items WHERE session_id=? AND kind='homework' AND slot_no=? AND status='published'",(session_id,slot_no)).fetchone()
    if not _homework_item_is_published(item, minimum):
        return False
    sub = c.execute('SELECT * FROM tutor_session_assessment_item_submissions WHERE item_id=?',(item['id'],)).fetchone()
    # The tutor is accountable for preparing the agreed homework. A learner's failure
    # to submit answers is not itself a tutor failure. Once a file copy is submitted,
    # however, the tutor must grade it and provide written feedback.
    if sub and sub['attachment_stored']:
        return sub['score'] is not None and len((sub['feedback'] or '').strip()) >= 10 and bool((sub['graded_at'] or '').strip())
    return True


def _homework_tutor_duty_completed(c, session_id, slot_no, minimum):
    """For payout recommendation, score tutor-controlled work, not an unsubmitted learner copy."""
    item=c.execute("SELECT * FROM tutor_session_assessment_items WHERE session_id=? AND kind='homework' AND slot_no=? AND status='published'",(session_id,slot_no)).fetchone()
    if not _homework_item_is_published(item,minimum): return False
    sub=c.execute('SELECT * FROM tutor_session_assessment_item_submissions WHERE item_id=?',(item['id'],)).fetchone()
    if sub and sub['attachment_stored']:
        return sub['score'] is not None and len((sub['feedback'] or '').strip())>=10 and bool((sub['graded_at'] or '').strip())
    return True


def calculate_session_settlement_recommendation(c, session_id):
    """Transparent rubric: 60% homework delivery/completion, 40% other verified conditions.

    With a single required homework missing, but every other condition satisfied, the recommendation
    is exactly 40% of the escrow (e.g. 4 of 10 tokens). This is advice for the owner to approve,
    never an unattended transfer.
    """
    row = c.execute('SELECT * FROM tutor_sessions WHERE id=?',(session_id,)).fetchone()
    if not row: return {'percent':0,'recommended_tokens':0,'completed_homeworks':0,'required_homeworks':0,'non_homework_percent':0,'reason':'Séance introuvable.'}
    req_hw = max(0,min(2,int(row['required_homeworks'] or 0)))
    min_homework = setting_int('tutor_session_homework_min_questions',10)
    completed_hw = sum(1 for slot in range(1,req_hw+1) if _homework_tutor_duty_completed(c,session_id,slot,min_homework))
    homework_ratio = completed_hw/req_hw if req_hw else 1.0
    missing = session_pedagogy_check(c, session_id)
    # Load both private checklists before any criterion attempts to read them.
    checklist = _session_checklist_answers(c,session_id)
    lesson = c.execute('SELECT objectives,content FROM tutor_session_lessons WHERE session_id=?',(session_id,)).fetchone()
    lesson_ok = bool(lesson and len((lesson['objectives'] or '').strip()) >= 10 and len((lesson['content'] or '').strip()) >= 120)
    if row['checklist_flow']=='modern':
        teacher_checks=checklist.get(int(row['tutor_id']),{}); learner_checks=checklist.get(int(row['student_id']),{})
        lesson_ok = lesson_ok and teacher_checks.get('lesson_delivered')==1 and learner_checks.get('lesson_delivered')==1
    req_eval = max(0,min(2,int(row['required_evaluations'] or 0)))
    min_eval = setting_int('tutor_session_evaluation_min_questions',5)
    evaluation_ok_count = 0
    for slot in range(1,req_eval+1):
        item = c.execute("SELECT * FROM tutor_session_assessment_items WHERE session_id=? AND kind='evaluation' AND slot_no=? AND status='published'",(session_id,slot)).fetchone()
        try: qs = json.loads(item['questions_json'] or '[]') if item else []
        except (TypeError,ValueError): qs = []
        sub = c.execute('SELECT id,answers_json FROM tutor_session_assessment_item_submissions WHERE item_id=?',(item['id'],)).fetchone() if item else None
        try: ans = json.loads(sub['answers_json'] or '{}') if sub else {}
        except (TypeError,ValueError): ans = {}
        evaluation_confirmed = True
        if row['checklist_flow']=='modern':
            tutor_answer = checklist.get(int(row['tutor_id']),{}).get(f'evaluation_{slot}')
            student_answer = checklist.get(int(row['student_id']),{}).get(f'evaluation_{slot}')
            evaluation_confirmed = tutor_answer == 1 and student_answer == 1
        if len(qs) >= min_eval and all(str(q.get('prompt','')).strip() and str(q.get('expected_answer','')).strip() and str(q.get('explanation','')).strip() for q in qs) and sub and len(ans)>=len(qs) and evaluation_confirmed:
            evaluation_ok_count += 1
    eval_ratio = evaluation_ok_count/req_eval if req_eval else 1.0
    answers_ready = len(checklist.get(int(row['student_id']),{})) > 0 and len(checklist.get(int(row['tutor_id']),{})) > 0
    session_confirmed = row['student_confirm'] == 1 and row['tutor_confirm'] == 1
    session_checklist_ok = session_confirmed and answers_ready
    if row['checklist_flow']=='modern':
        session_checklist_ok = session_checklist_ok and checklist.get(int(row['tutor_id']),{}).get('session_happened')==1 and checklist.get(int(row['student_id']),{}).get('session_happened')==1
    # Technical criteria are grouped so several log messages do not arbitrarily multiply penalties.
    operational_terms = ('présence de la page','durée effective','heure de démarrage','intervention du tuteur')
    operational_missing = any(any(term in str(item).casefold() for term in operational_terms) for item in missing)
    operational_ok = not operational_missing
    if row['checklist_flow']=='modern':
        teacher_checks=checklist.get(int(row['tutor_id']),{}); learner_checks=checklist.get(int(row['student_id']),{})
        operational_ok = operational_ok and teacher_checks.get('tutor_presence')==1 and learner_checks.get('tutor_presence')==1
    extra_ok = not ((row['additional_criteria'] or '').strip() and not row['additional_criteria_verified'])
    # Four equally weighted non-homework groups; remaining free-text criteria reduce this group too.
    nonhome_groups = [1.0 if lesson_ok else 0.0, eval_ratio, 1.0 if session_checklist_ok else 0.0, 1.0 if operational_ok and extra_ok else 0.0]
    nonhome_ratio = sum(nonhome_groups)/len(nonhome_groups)
    homework_weight = max(10, min(90, setting_int('tutor_session_homework_missing_weight_percent', 60)))
    if req_hw:
        percent = int(math.floor(homework_weight * homework_ratio + (100-homework_weight) * nonhome_ratio + 1e-9))
    else:
        percent = int(math.floor(100 * nonhome_ratio + 1e-9))
    percent = max(0,min(100,percent))
    escrow = max(0,int(row['escrow_tokens'] or 0))
    payout = (escrow * percent)//100
    reasons=[]
    if req_hw and completed_hw < req_hw: reasons.append(f'{req_hw-completed_hw} devoir(s) incomplet(s) sur {req_hw}')
    if not lesson_ok: reasons.append('mini-cours absent ou incomplet')
    if req_eval and evaluation_ok_count < req_eval: reasons.append(f'{req_eval-evaluation_ok_count} évaluation(s) non confirmée(s) ou non terminée(s)')
    if not session_checklist_ok: reasons.append('questionnaires ou confirmation globale non positifs')
    if not operational_ok: reasons.append('au moins un critère technique de séance reste incomplet')
    if not extra_ok: reasons.append('critères supplémentaires à examiner')
    return {'percent':percent,'recommended_tokens':payout,'completed_homeworks':completed_hw,'required_homeworks':req_hw,
            'non_homework_percent':int(round(nonhome_ratio*100)),'completed_evaluations':evaluation_ok_count,
            'required_evaluations':req_eval,'reason':'; '.join(reasons) if reasons else 'Toutes les conditions contrôlées sont satisfaites.'}


def session_pedagogy_check(c, session_id):
    """Return the agreed, per-session criteria that need owner review before settlement."""
    # Threshold-driving fields are also represented by: SELECT tutor_id,student_id,lesson_started_at,duration_hours FROM tutor_sessions WHERE id=?
    # Load the full row here because the expanded criteria require additional columns.
    missing=[]
    row=c.execute('SELECT * FROM tutor_sessions WHERE id=?',(session_id,)).fetchone()
    if not row:
        return ['Séance introuvable.']
    required_evaluations=max(0,min(2,int(row['required_evaluations'] if row['required_evaluations'] is not None else 2)))
    required_homeworks=max(0,min(2,int(row['required_homeworks'] if row['required_homeworks'] is not None else 1)))
    required_presence_percent=max(0,min(100,int(row['required_presence_percent'] if row['required_presence_percent'] is not None else setting_int('tutor_session_presence_min_percent',30))))
    lesson=c.execute('SELECT title,objectives,content FROM tutor_session_lessons WHERE session_id=?',(session_id,)).fetchone()
    if not lesson or len((lesson['content'] or '').strip()) < 120 or len((lesson['objectives'] or '').strip()) < 10:
        missing.append('le mini-cours (objectifs et contenu pédagogique suffisamment détaillé)')
    start=row['lesson_started_at'] or ''
    if start:
        tutor_entries=c.execute("SELECT COUNT(*) FROM tutor_session_journal WHERE session_id=? AND author_id=? AND entry_type IN ('progress','exercise','feedback') AND created_at>=?",(session_id,row['tutor_id'],start)).fetchone()[0]
        tutor_messages=c.execute("SELECT COUNT(*) FROM tutor_session_messages WHERE session_id=? AND sender_id=? AND created_at>=?",(session_id,row['tutor_id'],start)).fetchone()[0]
        if required_presence_percent>0:
            presence=c.execute('SELECT visible_seconds,last_page FROM tutor_session_presence WHERE session_id=? AND user_id=?',(session_id,row['tutor_id'])).fetchone()
            observed=int(presence['visible_seconds'] or 0) if presence else 0
            required=int(max(1,int(row['duration_hours'] or 1)*3600)*required_presence_percent/100)
            if observed<required:
                missing.append(f'présence de la page du tuteur : {observed//60} min sur au moins {max(1,required//60)} min ({required_presence_percent} % du créneau)')
        # If the session has ended, compare observed session span with the agreed duration.
        end_value=row['tutor_room_ended_at'] or row['lesson_ends_at'] or ''
        end_dt=_utc_dt(end_value)
        start_dt=_utc_dt(start)
        ended=bool(row['status'] in ('awaiting_confirmation','disputed','settled','refunded') or row['student_end_at'] or row['tutor_end_at'])
        if ended and start_dt and end_dt:
            elapsed=max(0,int((end_dt-start_dt).total_seconds()))
            expected=max(1,int(row['duration_hours'] or 1))*3600
            if elapsed < expected:
                missing.append(f'durée effective estimée : {elapsed//60} min sur {int(row["duration_hours"] or 1)} h convenues')
        if tutor_messages < 1:
            missing.append('au moins une intervention du tuteur dans le salon synchrone')
    else:
        if row['status'] in ('awaiting_confirmation','disputed','settled','refunded'):
            missing.append('heure de démarrage officielle enregistrée')
        tutor_entries=0; tutor_messages=0
    tasks=c.execute("SELECT * FROM tutor_session_assessment_items WHERE session_id=? AND status='published' ORDER BY kind,slot_no",(session_id,)).fetchall()
    min_eval=setting_int('tutor_session_evaluation_min_questions',5)
    min_homework=setting_int('tutor_session_homework_min_questions',10)
    evaluations={int(a['slot_no']):a for a in tasks if a['kind']=='evaluation'}
    for slot in range(1,required_evaluations+1):
        item=evaluations.get(slot)
        try: questions=json.loads(item['questions_json']) if item else []
        except (ValueError,TypeError): questions=[]
        if not item or len(questions)<min_eval:
            missing.append(f'évaluation {slot} publiée avec au moins {min_eval} questions complètes')
        elif any(not str(q.get('prompt','')).strip() or not str(q.get('expected_answer','')).strip() or not str(q.get('explanation','')).strip() for q in questions):
            missing.append(f'évaluation {slot} avec réponse attendue et explication pour chaque question')
        elif row['status'] in ('awaiting_confirmation','disputed','settled','refunded'):
            evaluation_submission=c.execute('SELECT answers_json FROM tutor_session_assessment_item_submissions WHERE item_id=?',(item['id'],)).fetchone()
            try: evaluation_answers=json.loads(evaluation_submission['answers_json'] or '{}') if evaluation_submission else {}
            except (TypeError,ValueError): evaluation_answers={}
            if not evaluation_submission or len(evaluation_answers)!=len(questions):
                missing.append(f'évaluation {slot} : réponses de l’élève non encore soumises')
    homework_items={int(a['slot_no']):a for a in tasks if a['kind']=='homework'}
    for slot in range(1,required_homeworks+1):
        item=homework_items.get(slot)
        try: questions=json.loads(item['questions_json']) if item else []
        except (ValueError,TypeError): questions=[]
        has_document=bool(item and (item['attachment_stored'] or '').strip())
        if not item or (not has_document and len(questions)<min_homework):
            missing.append(f'devoir {slot} publié sous forme de questions complètes ou de PDF/image')
            continue
        if not has_document and any(not str(q.get('prompt','')).strip() or not str(q.get('expected_answer','')).strip() or not str(q.get('explanation','')).strip() for q in questions):
            missing.append(f'devoir {slot} avec réponse attendue et explication pour chaque question')
            continue
        if not _homework_slot_completed(c,session_id,slot,min_homework):
            sub=c.execute("SELECT s.* FROM tutor_session_assessment_item_submissions s JOIN tutor_session_assessment_items i ON i.id=s.item_id WHERE i.session_id=? AND i.kind='homework' AND i.slot_no=?",(session_id,slot)).fetchone()
            if not sub:
                missing.append(f'devoir {slot} : copie/réponses de l’élève non encore remises')
            elif sub['attachment_stored'] and (sub['score'] is None or len((sub['feedback'] or '').strip())<10 or not (sub['graded_at'] or '').strip()):
                missing.append(f'devoir {slot} : correction du tuteur, note et explication manquantes')
    # A questionnaire is private until both participants have submitted it; only the owner sees both sets.
    if row['checklist_flow']=='modern' and row['status'] in ('awaiting_confirmation','disputed'):
        answers_by_user=_session_checklist_answers(c,session_id)
        for participant_id,role_name in ((int(row['tutor_id']),'tuteur'),(int(row['student_id']),'élève')):
            expected_keys={key for key,_ in session_checklist_questions(row,'teacher' if participant_id==int(row['tutor_id']) else 'learner')}
            submitted=answers_by_user.get(participant_id,{})
            if not expected_keys.issubset(set(submitted)):
                missing.append(f'questionnaire de suivi de {role_name} incomplet')
        if int(row['tutor_id']) in answers_by_user and int(row['student_id']) in answers_by_user:
            tutor_answers=answers_by_user[int(row['tutor_id'])]; student_answers=answers_by_user[int(row['student_id'])]
            for key,_label in session_checklist_questions(row,'teacher'):
                ta=tutor_answers.get(key); sa=student_answers.get(key)
                if ta is None or sa is None: continue
                if ta != sa:
                    missing.append(f'confirmation divergente entre tuteur et élève : {key.replace("_"," ")}')
                elif ta == 0:
                    missing.append(f'condition déclarée non réalisée par les deux participants : {key.replace("_"," ")}')
    custom_verified=bool(row['additional_criteria_verified'])
    if (row['additional_criteria'] or '').strip() and not custom_verified:
        missing.append('critères supplémentaires demandés : vérification manuelle du propriétaire')
    return missing


def session_preparation_check(c, session_id):
    """Requirements that must be completed before the tutor can press START."""
    missing=[]
    row=c.execute('SELECT * FROM tutor_sessions WHERE id=?',(session_id,)).fetchone()
    if not row:
        return ['Séance introuvable.']
    lesson=c.execute('SELECT objectives,content FROM tutor_session_lessons WHERE session_id=?',(session_id,)).fetchone()
    if not lesson or len((lesson['objectives'] or '').strip())<10 or len((lesson['content'] or '').strip())<120:
        missing.append('mini-cours avec objectifs et au moins 120 caractères de contenu')
    tasks=c.execute("SELECT * FROM tutor_session_assessment_items WHERE session_id=? AND status='published'",(session_id,)).fetchall()
    items={(r['kind'],int(r['slot_no'])):r for r in tasks}
    min_eval=setting_int('tutor_session_evaluation_min_questions',5)
    min_homework=setting_int('tutor_session_homework_min_questions',10)
    required_evaluations=max(0,min(2,int(row['required_evaluations'] if row['required_evaluations'] is not None else 2)))
    required_homeworks=max(0,min(2,int(row['required_homeworks'] if row['required_homeworks'] is not None else 1)))
    for slot in range(1,required_evaluations+1):
        item=items.get(('evaluation',slot))
        try: questions=json.loads(item['questions_json']) if item else []
        except (ValueError,TypeError): questions=[]
        if not item or len(questions)<min_eval or any(not str(q.get('prompt','')).strip() or not str(q.get('expected_answer','')).strip() or not str(q.get('explanation','')).strip() for q in questions):
            missing.append(f'évaluation {slot} complète (minimum {min_eval} questions)')
    for slot in range(1,required_homeworks+1):
        item=items.get(('homework',slot))
        try: questions=json.loads(item['questions_json']) if item else []
        except (ValueError,TypeError): questions=[]
        has_document=bool(item and (item['attachment_stored'] or '').strip())
        if not item or (not has_document and (len(questions)<min_homework or any(not str(q.get('prompt','')).strip() or not str(q.get('expected_answer','')).strip() or not str(q.get('explanation','')).strip() for q in questions))):
            missing.append(f'devoir {slot} complet (questions interactives ou document PDF/image)')
    return missing


def _session_presence_summary(c, session_id):
    rows=c.execute("SELECT p.*,u.display_name,u.role FROM tutor_session_presence p JOIN users u ON u.id=p.user_id WHERE p.session_id=? ORDER BY p.user_id",(session_id,)).fetchall()
    return [{'user_id':int(r['user_id']),'display_name':r['display_name'],'role':r['role'],
             'first_seen_at':r['first_seen_at'],'last_seen_at':r['last_seen_at'],'last_page':r['last_page'],
             'heartbeat_count':int(r['heartbeat_count'] or 0),'visible_seconds':int(r['visible_seconds'] or 0),
             'hidden_seconds':int(r['hidden_seconds'] or 0),'last_visible':bool(r['last_visible'])} for r in rows]


def generate_tutor_session_report(c, session_id):
    """Build a bot report for owner review; records metadata, never AV media."""
    row=c.execute('SELECT * FROM tutor_sessions WHERE id=?',(session_id,)).fetchone()
    if not row:
        return None
    missing=session_pedagogy_check(c,session_id)
    tasks=c.execute("SELECT kind,slot_no,title,questions_json,status,created_at,updated_at FROM tutor_session_assessment_items WHERE session_id=? ORDER BY kind,slot_no",(session_id,)).fetchall()
    evaluations=[t for t in tasks if t['kind']=='evaluation' and t['status']=='published']
    homework=[t for t in tasks if t['kind']=='homework' and t['status']=='published']
    presence=_session_presence_summary(c,session_id)
    tutor_presence=next((p for p in presence if p['user_id']==int(row['tutor_id'])),None)
    student_presence=next((p for p in presence if p['user_id']==int(row['student_id'])),None)
    details={
        'session_id':int(session_id),'subject':row['subject'],'duration_hours':int(row['duration_hours']),
        'required_evaluations':int(row['required_evaluations'] if row['required_evaluations'] is not None else 2),
        'required_homeworks':int(row['required_homeworks'] if row['required_homeworks'] is not None else 1),
        'required_presence_percent':int(row['required_presence_percent'] if row['required_presence_percent'] is not None else setting_int('tutor_session_presence_min_percent',30)),
        'additional_criteria':row['additional_criteria'] or '',
        'additional_criteria_verified':bool(row['additional_criteria_verified']),
        'scheduled_start_at':row['scheduled_start_at'] or '', 'lesson_started_at':row['lesson_started_at'] or '',
        'lesson_ends_at':row['lesson_ends_at'] or '', 'student_confirm':row['student_confirm'], 'tutor_confirm':row['tutor_confirm'],
        'pedagogical_missing':missing,'published_evaluations':len(evaluations),'published_homeworks':len(homework),
        'evaluations':[{'slot_no':int(t['slot_no']),'title':t['title'],'question_count':len(json.loads(t['questions_json'] or '[]'))} for t in evaluations],
        'homework':[{'slot_no':int(t['slot_no']),'title':t['title'],'question_count':len(json.loads(t['questions_json'] or '[]')),'has_document':bool((t['attachment_stored'] or '').strip()),'completed':_homework_slot_completed(c,session_id,int(t['slot_no']),setting_int('tutor_session_homework_min_questions',10))} for t in homework],
        'checklists':{}, 'presence':presence,
        'presence_note':'Les durées proviennent de battements de présence de la page synchronisée ; elles ne prouvent pas à elles seules l’attention réelle et aucune caméra/micro n’est enregistrée.',
        'tutor_seen_seconds':int((tutor_presence or {}).get('visible_seconds',0)),
        'student_seen_seconds':int((student_presence or {}).get('visible_seconds',0)),
        'tutor_last_page':(tutor_presence or {}).get('last_page',''), 'student_last_page':(student_presence or {}).get('last_page','')
    }
    checklist_answers=_session_checklist_answers(c,session_id)
    details['checklists']={
        'tutor':{key:bool(value) for key,value in checklist_answers.get(int(row['tutor_id']),{}).items()},
        'student':{key:bool(value) for key,value in checklist_answers.get(int(row['student_id']),{}).items()},
        'tutor_submitted':bool(checklist_answers.get(int(row['tutor_id']))),
        'student_submitted':bool(checklist_answers.get(int(row['student_id']))),
    }
    recommendation=calculate_session_settlement_recommendation(c,session_id)
    details['settlement_recommendation']=recommendation
    pedagogical_compliant=0 if missing else 1
    if row['student_confirm']==1 and row['tutor_confirm']==1 and pedagogical_compliant:
        summary=f'Les deux participants ont confirmé la réalisation. Les critères choisis par l’élève sont satisfaits : durée {details["duration_hours"]} h, {details["required_evaluations"]} évaluation(s), {details["required_homeworks"]} devoir(s), présence page minimale {details["required_presence_percent"]} %. Paiement toujours bloqué en caisse jusqu’à la décision explicite du propriétaire.'
    elif row['student_confirm']==1 and row['tutor_confirm']==1:
        summary='Les deux participants ont confirmé la réalisation, mais un ou plusieurs critères convenus sont incomplets. Le paiement reste bloqué ; examen du propriétaire requis.'
    else:
        summary='Les réponses de confirmation ne sont pas toutes positives. Le bot recommande un examen propriétaire ; le remboursement reste disponible selon la décision humaine.'
    summary += f" Recommandation Bot Campus : {recommendation['percent']} % de la caisse ({recommendation['recommended_tokens']} jeton(s) bruts sur {int(row['escrow_tokens'] or 0)}); le solde non gagné serait rendu à l’élève. Motif : {recommendation['reason']}"
    summary += f" Présence technique détectée : tuteur {details['tutor_seen_seconds']} s ; élève {details['student_seen_seconds']} s. Cette mesure indique la visibilité de la page synchronisée, pas l’attention réelle."
    c.execute("INSERT INTO tutor_session_reports(session_id,summary,details_json,pedagogical_compliant,student_confirm,tutor_confirm,owner_status,generated_at) VALUES(?,?,?,?,?,?, 'pending', ?) ON CONFLICT(session_id) DO UPDATE SET summary=excluded.summary,details_json=excluded.details_json,pedagogical_compliant=excluded.pedagogical_compliant,student_confirm=excluded.student_confirm,tutor_confirm=excluded.tutor_confirm,owner_status=CASE WHEN tutor_session_reports.owner_status IN ('paid','refunded') THEN tutor_session_reports.owner_status ELSE 'pending' END,generated_at=excluded.generated_at",
      (session_id,summary,json.dumps(details,ensure_ascii=False),pedagogical_compliant,row['student_confirm'],row['tutor_confirm'],now()))
    return {'summary':summary,'details':details,'pedagogical_compliant':bool(pedagogical_compliant),'missing':missing}


def refresh_session_lifecycle(c, session_id):
    """Enforce session deadlines and release private end-of-session questions automatically."""
    row=c.execute('SELECT * FROM tutor_sessions WHERE id=?',(session_id,)).fetchone()
    if not row:
        return None
    current=datetime.now(timezone.utc)
    ends=_utc_dt(row['lesson_ends_at'])
    if row['status']=='in_progress' and row['pedagogical_stage']=='live' and ends and current >= ends:
        stamp=now()
        retention_hours=max(1,min(168,setting_int('tutor_session_room_retention_hours',72)))
        expires=(ends+timedelta(hours=retention_hours)).isoformat(timespec='seconds')
        # The WHERE clause is intentional: concurrent Gunicorn workers must not send duplicate notices.
        changed=c.execute("UPDATE tutor_sessions SET status='awaiting_confirmation',pedagogical_stage='assessment',tutor_room_ended_at=?,assessment_released_at=?,student_room_expires_at=CASE WHEN student_room_expires_at='' OR student_room_expires_at IS NULL THEN ? ELSE student_room_expires_at END,confirmation_requested_at=CASE WHEN confirmation_requested_at='' OR confirmation_requested_at IS NULL THEN ? ELSE confirmation_requested_at END WHERE id=? AND status='in_progress' AND pedagogical_stage='live'",
            (stamp,stamp,expires,stamp,session_id))
        if changed.rowcount == 1:
            c.execute('DELETE FROM tutor_session_voice_signals WHERE session_id=?',(session_id,))
            for live_call in c.execute("SELECT id FROM live_calls WHERE context_type='tutor_session' AND context_id=? AND status IN ('ringing','active')",(session_id,)).fetchall():
                _live_call_end(c,live_call['id'],reason='Le temps imparti à la séance de tutorat est écoulé.')
            append_session_journal(c,session_id,None,'system','Fin automatique du créneau',f"Le créneau de {row['duration_hours']} h est arrivé à son terme à {row['lesson_ends_at']}. Le salon en direct est fermé automatiquement, les ressources sont libérées et les questionnaires Oui/Non sont désormais disponibles. L’accès de l’élève aux ressources reste ouvert jusqu’au {expires}.")
            # Build a preliminary report immediately. It is refreshed after both private checklists arrive.
            preliminary=generate_tutor_session_report(c,session_id)
            requirements=session_pedagogy_check(c,session_id)
            if requirements:
                notify_owner_action(c,f'session-pedagogy-incomplete:{session_id}','Séance terminée — contrôle pédagogique requis',f"La séance #{session_id} a atteint automatiquement la fin de son créneau. À vérifier : "+'; '.join(requirements),url_for('owner_commerce')+'#sessions')
            else:
                notify_owner_action(c,f'tutor-session-owner-review-prelim:{session_id}','Fin de séance — questionnaires à recevoir',f"La séance #{session_id} a atteint son terme automatiquement. Bot Campus a préparé un rapport préliminaire ; attends les questionnaires indépendants avant la décision finale. {(preliminary or {}).get('summary','')}",url_for('owner_commerce')+'#sessions')
            for uid in (row['student_id'],row['tutor_id']):
                create_notification(c,uid,'tutor_session_confirmation','Créneau terminé — questionnaire Oui/Non disponible','Le temps imparti est écoulé. La séance est maintenant terminée automatiquement : tu n’as pas à appuyer sur un bouton « Terminer ». Réponds aux questions Oui/Non dans ta page de séance ; tes réponses restent privées vis-à-vis de l’autre participant.',url_for('tutor_sessions')+f'#session-{session_id}',f'tutor-session-auto-ended:{session_id}:{uid}')
            log_action('tutor_session_auto_ended','tutor_session',session_id,'Fin du créneau automatisée ; salon fermé, rapport préliminaire généré et questionnaires libérés.')
        row=c.execute('SELECT * FROM tutor_sessions WHERE id=?',(session_id,)).fetchone()
    expires=_utc_dt(row['student_room_expires_at'])
    if row['pedagogical_stage'] in ('assessment','review') and expires and current>=expires:
        c.execute("UPDATE tutor_sessions SET pedagogical_stage='expired' WHERE id=? AND pedagogical_stage IN ('assessment','review')",(session_id,))
        append_session_journal(c,session_id,None,'system','Fin de la période de ressources',f"La période d’accès de l’élève est terminée ({row['student_room_expires_at']}). Le salon et ses ressources sont désormais fermés aux participants.")
        log_action('tutor_session_resources_expired','tutor_session',session_id,'Fin de la rétention des ressources élève.')
        row=c.execute('SELECT * FROM tutor_sessions WHERE id=?',(session_id,)).fetchone()
    return row


def parse_assessment_questions(raw, minimum):
    questions=[]
    for line in (raw or '').splitlines():
        line=line.strip()
        if not line: continue
        parts=[part.strip() for part in line.split('|')]
        if len(parts)==3 and all(parts):
            # Backward compatibility: existing questions remain short-answer questions.
            prompt,answer,explanation=parts
            q={'type':'short_answer','prompt':prompt,'expected_answer':answer,'explanation':explanation,'options':[]}
        elif len(parts)==5 and all(parts):
            raw_type,prompt,options_raw,answer,explanation=parts
            type_key=raw_type.casefold().strip()
            type_map={'qcm':'qcm','qcu':'qcm','choix multiple':'qcm','choix_multiple':'qcm',
                      'glisser':'drag_drop','glisser-déposer':'drag_drop','glisser-deposer':'drag_drop','drag':'drag_drop','drag_drop':'drag_drop',
                      'courte':'short_answer','réponse courte':'short_answer','reponse courte':'short_answer','short':'short_answer','short_answer':'short_answer'}
            qtype=type_map.get(type_key)
            if not qtype:
                raise ValueError('Type inconnu. Utilise QCM, GLISSER ou COURTE au début de chaque ligne.')
            options=[] if options_raw in ('-','—','aucun','') else [x.strip() for x in options_raw.split(';') if x.strip()]
            if qtype in ('qcm','drag_drop') and len(options)<2:
                raise ValueError('Une question QCM ou GLISSER doit contenir au moins deux choix/éléments séparés par des points-virgules.')
            if qtype in ('qcm','drag_drop') and len({x.casefold() for x in options}) != len(options):
                raise ValueError('Les choix/éléments doivent être uniques pour éviter une correction ambiguë.')
            if qtype=='qcm' and not any(answer.casefold()==option.casefold() for option in options):
                raise ValueError('Pour un QCM, la réponse attendue doit être identique à l’un des choix proposés.')
            if qtype=='drag_drop':
                expected=[x.strip() for x in answer.split(';') if x.strip()]
                if len(expected)!=len(options) or sorted(x.casefold() for x in expected)!=sorted(x.casefold() for x in options):
                    raise ValueError('Pour GLISSER, la réponse attendue doit réordonner exactement tous les éléments, séparés par des points-virgules.')
            if qtype=='short_answer' and options:
                raise ValueError('Pour COURTE, indique « - » dans la colonne des choix.')
            q={'type':qtype,'prompt':prompt,'expected_answer':answer,'explanation':explanation,'options':options}
        else:
            raise ValueError('Chaque ligne doit être soit « Question | Réponse attendue | Explication », soit « TYPE | Question | Choix séparés par ; ou - | Réponse attendue | Explication ».')
        if len(q['prompt'])<8: raise ValueError('Chaque question doit comporter au moins 8 caractères.')
        if any(len(str(q[k]))>1800 for k in ('prompt','expected_answer','explanation')): raise ValueError('Une question, réponse ou explication dépasse la taille autorisée.')
        questions.append(q)
        if len(questions)>50: raise ValueError('50 questions maximum par activité.')
    if len(questions)<minimum: raise ValueError(f'Il faut au moins {minimum} questions complètes (question, réponse attendue et explication).')
    return questions


def append_session_journal(c, session_id, author_id, entry_type, topic, activities, acquired_skills='', homework='', next_steps=''):
    c.execute('INSERT INTO tutor_session_journal(session_id,author_id,entry_type,topic,activities,acquired_skills,homework,next_steps,created_at) VALUES(?,?,?,?,?,?,?,?,?)',(session_id,author_id,entry_type,topic[:180],activities[:5000],acquired_skills[:2000],homework[:2000],next_steps[:2000],now()))


@app.context_processor
def inject_globals():
    user=getattr(g,'user',None)
    unread=0; unread_messages=0; profile_has_photo=False
    if user and user['status']=='approved':
        profile_has_photo=bool(get_db().execute('SELECT 1 FROM user_profile_photos WHERE user_id=?',(user['id'],)).fetchone())
        unread=get_db().execute('SELECT COUNT(*) FROM notifications WHERE user_id=? AND read_at IS NULL',(user['id'],)).fetchone()[0]
        direct_unread=get_db().execute('SELECT COUNT(*) FROM direct_messages WHERE recipient_id=? AND read_at IS NULL',(user['id'],)).fetchone()[0]
        community_unread=get_db().execute("SELECT COUNT(*) FROM notifications WHERE user_id=? AND kind='community_message' AND read_at IS NULL",(user['id'],)).fetchone()[0]
        unread_messages=direct_unread+community_unread
    guide = _guide_for_role(user['role']) if user and user['status']=='approved' else None
    active_disciplinary_cases = bool(user and user['status']=='approved' and get_db().execute("SELECT 1 FROM disciplinary_cases WHERE user_id=? AND status IN ('summoned','responded') LIMIT 1",(user['id'],)).fetchone())
    first_visit = bool(user and user['status']=='approved' and not user['onboarding_completed_at'] and request.endpoint != 'onboarding_guide')
    # The database is authoritative across tabs/devices and parallel requests.
    # Do not derive the inactivity countdown from a potentially stale signed cookie.
    remaining = None
    if user and user['status'] == 'approved':
        auth_sid = session.get('auth_session_id')
        auth_row = (get_db().execute(
            'SELECT started_at,last_activity_at FROM auth_sessions WHERE user_id=? AND session_id=?',
            (int(user['id']), str(auth_sid or ''))
        ).fetchone() if auth_sid else None)
        if auth_row:
            try:
                last_activity = float(auth_row['last_activity_at'] or auth_row['started_at'])
                remaining = max(0, int(SESSION_TTL_SECONDS - (time.time() - last_activity)))
            except (TypeError, ValueError):
                remaining = 0
    return {'current_user': user, 'profile_has_photo': profile_has_photo, 'current_year': datetime.now().year, 'unread_notifications': unread, 'unread_messages': unread_messages, 'onboarding_guide': guide, 'show_onboarding': first_visit, 'session_remaining_seconds': remaining, 'session_ttl_seconds': SESSION_TTL_SECONDS, 'active_disciplinary_cases': active_disciplinary_cases, 'commercial_mode': setting_int('commercial_mode',0)==1, 'token_price_fcfa': setting_int('token_price_fcfa',100), 'orange_money_number': setting_value('orange_money_number','54513398'), 'student_exchange_fee_percent': setting_value('student_exchange_fee_percent','0'), 'tutor_exchange_fee_percent': setting_value('tutor_exchange_fee_percent','5'), 'tutor_session_evaluation_min_questions': setting_int('tutor_session_evaluation_min_questions',5), 'tutor_session_homework_min_questions': setting_int('tutor_session_homework_min_questions',10)}

def login_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if not g.user: flash('Connecte-toi pour continuer.', 'warning'); return redirect(url_for('login', next=request.path))
        if g.user['status'] != 'approved': return redirect(url_for('account_status'))
        return fn(*args, **kwargs)
    return wrapped

@app.route('/api/csrf-token')
@login_required
def csrf_token_api():
    response = jsonify({'token': csrf_token()})
    response.headers['Cache-Control'] = 'no-store, private, max-age=0'
    return response


@app.route('/api/live/stream')
@login_required
def live_events_stream():
    """Authenticated, content-free live event stream shared by the app shell and modules."""
    user_id = int(g.user['id'])
    user_session_id = str(session.get('auth_session_id') or '')
    subscriber = queue.Queue(maxsize=64)
    _ensure_live_listener()
    with _LIVE_SUBSCRIBERS_LOCK:
        _LIVE_SUBSCRIBERS.add(subscriber)

    def generate():
        last_validation = time.monotonic()
        try:
            yield 'event: ready\ndata: {"connected":true}\n\n'
            while True:
                try:
                    topic = subscriber.get(timeout=12.0)
                    payload = json.dumps({'topic': topic, 'at': now()}, separators=(',', ':'))
                    yield 'event: change\ndata: ' + payload + '\n\n'
                except queue.Empty:
                    yield ': keep-alive\n\n'
                current = time.monotonic()
                if current - last_validation >= 75:
                    last_validation = current
                    check = None
                    try:
                        check = connect_database(DB_PATH, timeout=5)
                        active = check.execute("SELECT a.session_id,a.last_activity_at,a.started_at,u.status FROM auth_sessions a JOIN users u ON u.id=a.user_id WHERE a.user_id=? AND a.session_id=?", (user_id,user_session_id)).fetchone()
                        valid = bool(active and active['status'] == 'approved' and
                                     time.time() - float(active['last_activity_at'] or active['started_at']) < SESSION_TTL_SECONDS)
                        if not valid:
                            yield 'event: auth-expired\ndata: {"reauthenticate":true}\n\n'
                            break
                    except Exception:
                        yield ': temporary validation issue\n\n'
                    finally:
                        if check is not None:
                            try: check.close()
                            except Exception: pass
        except GeneratorExit:
            raise
        finally:
            with _LIVE_SUBSCRIBERS_LOCK:
                _LIVE_SUBSCRIBERS.discard(subscriber)

    # Release the request's normal database connection; stream uses one shared worker listener.
    request_db = g.pop('db', None)
    if request_db is not None:
        try: request_db.close()
        except Exception: pass
    response = Response(stream_with_context(generate()), mimetype='text/event-stream')
    response.headers['Cache-Control'] = 'no-cache, no-store, no-transform'
    response.headers['X-Accel-Buffering'] = 'no'
    response.headers['Connection'] = 'keep-alive'
    return response


@app.route('/guide')
@login_required
def onboarding_guide():
    return render_template('guide.html', guide=_guide_for_role(g.user['role']))


@app.route('/onboarding/complete', methods=['POST'])
@login_required
def onboarding_complete():
    c=get_db()
    c.execute('UPDATE users SET onboarding_completed_at=COALESCE(onboarding_completed_at,?) WHERE id=?',(now(),g.user['id']))
    c.commit()
    if request.accept_mimetypes.best == 'application/json' or request.is_json:
        return jsonify({'ok':True})
    target = url_for('owner_control_center') if g.user['role']=='owner' else (url_for('admin') if g.user['role']=='admin' else url_for('dashboard'))
    return redirect(target)


def roles_required(*allowed):
    def deco(fn):
        @wraps(fn)
        @login_required
        def wrapped(*args, **kwargs):
            if g.user['role'] not in allowed: abort(403)
            if g.user['role'] == 'admin':
                required_permission = ADMIN_ENDPOINT_PERMISSIONS.get(request.endpoint)
                if required_permission:
                    required_any = required_permission if isinstance(required_permission, tuple) else (required_permission,)
                    if not any(admin_has_permission(capability, g.user) for capability in required_any): abort(403)
            return fn(*args, **kwargs)
        return wrapped
    return deco

def owner_step_up_required(fn):
    """Reconfirm owner MFA before sensitive writes, if MFA has been enabled."""
    @wraps(fn)
    def wrapped(*args, **kwargs):
        user = getattr(g, 'user', None)
        sensitive_export = request.endpoint in {'owner_finance_csv', 'owner_activity_csv'}
        if (request.method == 'POST' or sensitive_export) and user and user['role'] == 'owner':
            try:
                enabled = owner_security_is_enabled(get_db(), int(user['id']))
            except Exception:
                enabled = False
            try:
                verified_at = float(session.get('owner_mfa_verified_at') or 0)
            except (TypeError, ValueError):
                verified_at = 0
            if enabled and time.time() - verified_at > 10 * 60:
                # POST bodies are intentionally not copied into the cookie-based session.
                # Send the owner to the corresponding GET screen to re-enter the action safely.
                return_targets = {
                    'backup_database': url_for('owner_operations'),
                    'owner_finance_csv': url_for('owner_operations'),
                    'owner_activity_csv': url_for('owner_operations'),
                    'save_admin_permissions': url_for('owner_advanced_console') + '#admin-permissions',
                    'owner_reset_campus': url_for('owner_reset_campus'),
                    'owner_governance_user_action': url_for('owner_governance') + '#accounts',
                    'owner_governance_transaction_action': url_for('owner_governance') + '#transactions',
                    'owner_commerce': url_for('owner_commerce'),
                    'review_token_payment': url_for('owner_commerce') + '#paiements',
                    'review_cashout': url_for('owner_commerce') + '#retraits',
                    'review_course_access_request': url_for('owner_commerce') + '#acces-cours',
                    'owner_resolve_tutor_session': url_for('owner_commerce') + '#sessions',
                    'owner_system_control': url_for('owner_system_control'),
                    'owner_security': url_for('owner_security'),
                    'owner_trusted_tutors': url_for('owner_trusted_tutors'),
                }
                target = return_targets.get(request.endpoint, url_for('owner_control_center'))
                return redirect(url_for('owner_mfa_reverify', next=target, repeat='1'))
        return fn(*args, **kwargs)
    return wrapped


def admin_permission_required(permission):
    def deco(fn):
        @wraps(fn)
        @login_required
        def wrapped(*args, **kwargs):
            if g.user['role'] != 'owner' and not admin_has_permission(permission, g.user):
                abort(403)
            return fn(*args, **kwargs)
        return wrapped
    return deco

def can_manage_course(course, permission='manage_courses'):
    if not g.user: return False
    if g.user['role']=='owner': return True
    if g.user['role']=='admin': return admin_has_permission(permission)
    return course['teacher_id'] == g.user['id']
def can_access_course(course):
    if g.user['role']=='owner': return True
    if g.user['role']=='admin': return any(admin_has_permission(p) for p in ('manage_courses', 'review_courses', 'manage_assignments', 'manage_resources'))
    if course['teacher_id'] == g.user['id']: return True
    status = course['status'] if 'status' in course.keys() else course['course_status']
    if status != 'published': return False
    course_id = course['course_id'] if 'course_id' in course.keys() else course['id']
    # Learner access is always explicit: free default access must be granted by the owner,
    # and a commercial course must be purchased with tokens. No published course bypasses this gate.
    return get_db().execute('SELECT 1 FROM enrollments WHERE user_id=? AND course_id=?', (g.user['id'],course_id)).fetchone() is not None

def safe_redirect_target(target):
    """Accept a short same-origin return path; discard obsolete tab markers and login loops."""
    if not isinstance(target, str) or not target or len(target) > 1800:
        return url_for('dashboard')
    parsed = urlsplit(target)
    if parsed.netloc or parsed.scheme or not target.startswith('/') or target.startswith('//'):
        return url_for('dashboard')
    if parsed.path in {url_for('login'), url_for('logout')}:
        return url_for('dashboard')
    # Old releases embedded a per-tab token in every link. Strip it during migration.
    query_items = [(k, v) for k, v in parse_qs(parsed.query, keep_blank_values=True).items()
                   if k not in {'tab_session', '_tab_session', 'tab_required'}]
    clean_query = urlencode([(k, value) for k, values in query_items for value in values])
    cleaned = urlunsplit(('', '', parsed.path or '/', clean_query, parsed.fragment))
    return cleaned if len(cleaned) <= 1800 else url_for('dashboard')

@app.route('/')
def index():
    if g.user and g.user['status'] == 'approved': return redirect(url_for('dashboard'))
    try:
        featured = _tutor_directory_query('', '', 'note', 1, per_page=3)['tutors']
    except Exception:
        app.logger.exception('Aperçu des professeurs indisponible sur la page d’accueil')
        featured = []
    return render_template('landing.html', featured_tutors=featured)

def _owner_pin_ip_key():
    # A keyed digest avoids storing the raw network address for this extra abuse-control table.
    ip = request.remote_addr or 'unknown'
    return hashlib.sha256((APP_SECRET + '|owner-pin|' + ip).encode('utf-8')).hexdigest()

def _owner_pin_status(c):
    row = c.execute('SELECT failed_attempts,window_started_at,blocked_until FROM owner_pin_attempts WHERE ip_hash=?', (_owner_pin_ip_key(),)).fetchone()
    current = datetime.now(timezone.utc)
    if not row:
        return False, 0
    try:
        blocked = datetime.fromisoformat(row['blocked_until']) if row['blocked_until'] else None
        started = datetime.fromisoformat(row['window_started_at'])
    except (TypeError, ValueError):
        return False, 0
    if blocked and blocked > current:
        return True, int(row['failed_attempts'])
    if current - started > timedelta(minutes=15):
        c.execute('DELETE FROM owner_pin_attempts WHERE ip_hash=?', (_owner_pin_ip_key(),))
        c.commit()
        return False, 0
    return False, int(row['failed_attempts'])

def _record_owner_pin_failure(c):
    key = _owner_pin_ip_key()
    current = datetime.now(timezone.utc)
    row = c.execute('SELECT failed_attempts,window_started_at FROM owner_pin_attempts WHERE ip_hash=?', (key,)).fetchone()
    if not row:
        failed, started = 1, current
    else:
        try:
            started = datetime.fromisoformat(row['window_started_at'])
        except (TypeError, ValueError):
            started = current
        if current - started > timedelta(minutes=15):
            failed, started = 1, current
        else:
            failed = int(row['failed_attempts']) + 1
    blocked_until = (current + timedelta(minutes=30)).isoformat(timespec='seconds') if failed >= 5 else None
    c.execute('''INSERT INTO owner_pin_attempts(ip_hash,failed_attempts,window_started_at,blocked_until,updated_at) VALUES(?,?,?,?,?)
      ON CONFLICT(ip_hash) DO UPDATE SET failed_attempts=excluded.failed_attempts,window_started_at=excluded.window_started_at,blocked_until=excluded.blocked_until,updated_at=excluded.updated_at''',
      (key, failed, started.isoformat(timespec='seconds'), blocked_until, current.isoformat(timespec='seconds')))
    c.commit()

def _clear_owner_pin_failures(c):
    c.execute('DELETE FROM owner_pin_attempts WHERE ip_hash=?', (_owner_pin_ip_key(),))
    c.commit()

@app.route('/register', methods=['GET','POST'])
def register():
    if g.user: return redirect(url_for('account_status'))
    c=get_db()
    owner_exists=c.execute("SELECT 1 FROM users WHERE role='owner' LIMIT 1").fetchone() is not None
    if request.method == 'POST':
        username = request.form.get('username','').strip().lower()
        display = request.form.get('display_name','').strip()
        email = request.form.get('email','').strip().casefold()
        password = request.form.get('password','')
        requested = request.form.get('requested_role','learner')
        wants_owner=request.form.get('claim_owner') == '1'
        owner_pin=request.form.get('owner_pin','')
        pin_blocked, pin_failures = _owner_pin_status(c)
        supabase_mode = supabase_auth_configured()
        if supabase_auth_partially_configured():
            flash('Configuration Supabase incomplète : renseigne SUPABASE_URL et SUPABASE_ANON_KEY dans les variables du serveur.', 'danger')
        elif wants_owner and pin_blocked:
            flash('Trop de tentatives pour la clé propriétaire. Réessaie dans environ 30 minutes.', 'danger')
            return render_template('auth.html', mode='register', owner_available=(not owner_exists), owner_pin_configured=owner_registration_pin_ready(), supabase_auth_enabled=supabase_mode), 429
        elif not (3 <= len(username) <= 32) or not username.replace('_','').replace('-','').isalnum():
            flash('Identifiant : 3 à 32 caractères, lettres, chiffres, _ ou -.', 'danger')
        elif not (2 <= len(display) <= 80): flash('Le nom affiché doit contenir de 2 à 80 caractères.', 'danger')
        elif len(password) < 10: flash('Choisis un mot de passe d’au moins 10 caractères.', 'danger')
        elif supabase_mode and not _valid_email(email): flash('Saisis une adresse e-mail valide pour créer ton compte Supabase.', 'danger')
        elif email and not _valid_email(email): flash('L’adresse e-mail saisie n’est pas valide.', 'danger')
        elif requested not in ('learner','teacher'): flash('L’assistant d’admission accepte uniquement les demandes Étudiant et Tuteur. Pour un rôle de gestion, contacte le propriétaire.', 'danger')
        elif wants_owner and owner_exists:
            flash('Le poste de propriétaire est déjà attribué. Choisis un autre type de compte.', 'danger')
        elif wants_owner and not owner_registration_pin_ready():
            flash('La création du propriétaire est temporairement indisponible. Contacte le responsable du campus.', 'danger')
        elif wants_owner and not secrets.compare_digest(owner_pin, OWNER_REGISTRATION_PIN):
            _record_owner_pin_failure(c)
            flash('Clé propriétaire incorrecte. Vérifie la clé configurée dans les variables secrètes du serveur.', 'danger')
        elif c.execute('SELECT 1 FROM users WHERE username=?',(username,)).fetchone():
            flash('Cet identifiant est déjà utilisé. Choisis-en un autre.', 'danger')
        elif email and c.execute("SELECT 1 FROM users WHERE LOWER(email)=LOWER(?)",(email,)).fetchone():
            flash('Cette adresse e-mail est déjà associée à un compte du campus.', 'danger')
        else:
            supabase_user_id = ''
            stored_password_hash = generate_password_hash(password)
            if supabase_mode:
                try:
                    supabase_user_id, email = _supabase_signup(email, password, username, display)
                    stored_password_hash = '!supabase-auth-managed!'
                except (ValueError, RuntimeError) as exc:
                    flash(str(exc), 'danger')
                    return render_template('auth.html', mode='register', owner_available=(not owner_exists), owner_pin_configured=owner_registration_pin_ready(), supabase_auth_enabled=supabase_mode), 400
            c.execute('BEGIN IMMEDIATE')
            try:
                # Recheck after acquiring the write lock to prevent two simultaneous owner claims.
                owner_now=c.execute("SELECT 1 FROM users WHERE role='owner' LIMIT 1").fetchone() is not None
                username_now=c.execute('SELECT 1 FROM users WHERE username=?',(username,)).fetchone() is not None
                email_now=bool(email and c.execute("SELECT 1 FROM users WHERE LOWER(email)=LOWER(?)",(email,)).fetchone())
                if username_now or email_now:
                    c.rollback(); flash('Cet identifiant ou cette adresse e-mail vient d’être utilisé. Vérifie les informations et réessaie.', 'danger')
                elif wants_owner and owner_now:
                    c.rollback(); flash('Le poste de propriétaire vient d’être attribué. Choisis un autre type de compte.', 'danger')
                elif wants_owner and not owner_registration_pin_ready():
                    c.rollback(); flash('La création du propriétaire est temporairement indisponible. Contacte le responsable du campus.', 'danger')
                elif wants_owner and not secrets.compare_digest(owner_pin, OWNER_REGISTRATION_PIN):
                    c.rollback(); _record_owner_pin_failure(c); flash('Clé propriétaire incorrecte.', 'danger')
                else:
                    # Elevated roles are never granted by public self-registration.
                    role='owner' if wants_owner else requested
                    status='approved' if wants_owner else 'pending'
                    approved_at=now() if wants_owner else None
                    cur=c.execute('''INSERT INTO users(username,display_name,password_hash,requested_role,role,status,created_at,approved_at,email,supabase_user_id)
                        VALUES(?,?,?,?,?,?,?,?,?,?)''',
                        (username,display,stored_password_hash,'learner' if wants_owner else requested,role,status,now(),approved_at,email,supabase_user_id))
                    uid=cur.lastrowid
                    if not wants_owner:
                        log_action('account_registration_pending','user',uid,f'role={requested}; décision de validation requise')
                        create_notification(c,uid,'registration_received','Bot KALYTRON : demande reçue',
                            f"Ta demande de compte {ROLES.get(requested, requested)} a été enregistrée. L’accès au campus sera ouvert après décision du propriétaire. Tu peux suivre l’état de la demande avec ton identifiant et ton adresse e-mail.",
                            url_for('track_registration'),f'registration-received:{uid}')
                        owner=c.execute("SELECT id FROM users WHERE role='owner' AND status='approved' ORDER BY id LIMIT 1").fetchone()
                        if owner:
                            create_notification(c,owner['id'],'approval_required','Bot KALYTRON : nouvelle demande de compte à valider',
                                f"Une demande {ROLES.get(requested, requested)} de {display} (@{username}) attend une décision.",
                                url_for('admin') + '#inscriptions',f'registration-pending:{uid}:owner')
                    log_action('account_registered','user',uid,'Création propriétaire via code privé' if wants_owner else f'Demande de compte en attente de validation : {requested}')
                    c.commit()
                    if wants_owner:
                        _clear_owner_pin_failures(c)
                        pending_count=c.execute("SELECT COUNT(*) FROM users WHERE status='pending' AND requested_role IN ('learner','teacher')").fetchone()[0]
                        if pending_count:
                            create_notification(c,uid,'approval_required','Bot KALYTRON : demandes d’inscription en attente',
                                f'{pending_count} demande(s) Étudiant/Tuteur attend(ent) une décision dans la console de gestion.',
                                url_for('admin') + '#inscriptions','registration-pending-owner-bootstrap')
                        seed_starter_content(uid)
                        if not supabase_user_id:
                            activate_login_session(uid); log_action('login','user',uid,'Connexion initiale du propriétaire; session indépendante par appareil'); get_db().commit()
                            flash('Ton compte propriétaire est prêt. Protège soigneusement tes identifiants.', 'success')
                            return redirect(url_for('dashboard'))
                        flash('Compte propriétaire créé. La vérification de l’adresse e-mail n’est pas requise ; protège tes identifiants et configure la sécurité du propriétaire.', 'success')
                        return redirect(url_for('login'))
                    flash('Ta demande d’inscription a bien été enregistrée et attend la décision du propriétaire. Aucun accès au campus ne sera ouvert avant cette validation. Tu peux suivre son état avec ton identifiant, ton adresse e-mail et ton mot de passe.', 'success')
                    return redirect(url_for('track_registration', username=username))
            except sqlite3.IntegrityError:
                c.rollback(); flash('Cet identifiant ou cette adresse e-mail est déjà utilisé. Choisis une autre valeur.', 'danger')
    owner_exists=c.execute("SELECT 1 FROM users WHERE role='owner' LIMIT 1").fetchone() is not None
    return render_template('auth.html', mode='register', owner_available=(not owner_exists), owner_pin_configured=owner_registration_pin_ready(), supabase_auth_enabled=supabase_auth_configured())

def _login_attempt_key(username):
    material = APP_SECRET + '|login-attempt|' + (request.remote_addr or 'unknown') + '|' + str(username or '').strip().casefold()
    return hashlib.sha256(material.encode('utf-8')).hexdigest()


def _login_blocked_seconds(c, attempt_key):
    row = c.execute('SELECT window_started_at,blocked_until FROM login_attempt_limits WHERE attempt_key=?', (attempt_key,)).fetchone()
    if not row:
        return 0
    current = datetime.now(timezone.utc)
    try:
        blocked = datetime.fromisoformat(row['blocked_until']) if row['blocked_until'] else None
        started = datetime.fromisoformat(row['window_started_at'])
    except (TypeError, ValueError):
        c.execute('DELETE FROM login_attempt_limits WHERE attempt_key=?', (attempt_key,))
        c.commit()
        return 0
    if blocked and blocked > current:
        return max(1, int((blocked-current).total_seconds()))
    if current-started >= timedelta(minutes=15):
        c.execute('DELETE FROM login_attempt_limits WHERE attempt_key=?', (attempt_key,))
        c.commit()
    return 0


def _record_login_failure(c, attempt_key):
    current = datetime.now(timezone.utc)
    row = c.execute('SELECT failed_attempts,window_started_at FROM login_attempt_limits WHERE attempt_key=?', (attempt_key,)).fetchone()
    if row:
        try:
            started = datetime.fromisoformat(row['window_started_at'])
        except (TypeError, ValueError):
            started = current
        failures = int(row['failed_attempts']) + 1 if current-started < timedelta(minutes=15) else 1
        if failures == 1:
            started = current
    else:
        started, failures = current, 1
    blocked_until = (current + timedelta(minutes=15)).isoformat(timespec='seconds') if failures >= 5 else ''
    c.execute('INSERT INTO login_attempt_limits(attempt_key,failed_attempts,window_started_at,blocked_until,updated_at) VALUES(?,?,?,?,?) '
              'ON CONFLICT(attempt_key) DO UPDATE SET failed_attempts=excluded.failed_attempts,window_started_at=excluded.window_started_at,blocked_until=excluded.blocked_until,updated_at=excluded.updated_at',
              (attempt_key, failures, started.isoformat(timespec='seconds'), blocked_until, current.isoformat(timespec='seconds')))
    c.commit()


def _clear_login_failures(c, attempt_key):
    c.execute('DELETE FROM login_attempt_limits WHERE attempt_key=?', (attempt_key,))
    c.commit()


@app.route('/login', methods=['GET','POST'])
def login():
    if request.method == 'GET' and g.user and g.user['status'] == 'approved':
        return redirect(safe_redirect_target(request.args.get('next')))
    if request.method=='POST':
        username=request.form.get('username','').strip().lower(); password=request.form.get('password','')
        c=get_db(); attempt_key=_login_attempt_key(username); retry_after=_login_blocked_seconds(c,attempt_key)
        if retry_after:
            flash('Trop de tentatives de connexion. Réessaie après la période de sécurité.', 'warning')
            response=make_response(render_template('auth.html', mode='login', supabase_auth_enabled=supabase_auth_configured()),429)
            response.headers['Retry-After']=str(retry_after)
            response.headers['Cache-Control']='no-store'
            return response
        user=c.execute("SELECT * FROM users WHERE username=? OR LOWER(email)=LOWER(?) ORDER BY CASE WHEN username=? THEN 0 ELSE 1 END LIMIT 1",(username,username,username)).fetchone()
        authenticated = bool(user and verify_account_password(user,password))
        if not authenticated:
            log_action('login_failed','user',user['id'] if user else None,'Échec de connexion; validation des identifiants refusée')
            _record_login_failure(c,attempt_key)
            auth_error = getattr(g, 'supabase_auth_error', '')
            flash(auth_error or 'Identifiant, adresse e-mail ou mot de passe incorrect.', 'danger')
        elif user['status']=='suspended':
            _clear_login_failures(c,attempt_key)
            flash('Ce compte est suspendu. Contacte le propriétaire.', 'danger')
        elif user['status']!='approved':
            _clear_login_failures(c,attempt_key)
            # Credentials were just verified by Supabase (or the legacy password
            # hash). Show the application status without creating an active campus
            # session or asking the user to authenticate a second time.
            application = {
                'username': user['username'],
                'role_label': ROLES.get(user['requested_role'], user['requested_role']),
                'status': user['status'],
                'created_at': user['created_at'],
                'approved_at': user['approved_at'],
            }
            return render_template('registration_tracking.html', application=application,
                                   prefill_username=user['username'],
                                   supabase_auth_enabled=supabase_auth_configured())
        elif user['role'] == 'owner' and owner_security_is_enabled(c, int(user['id'])):
            _clear_login_failures(c,attempt_key)
            if session.get('user_id') and session.get('auth_session_id'):
                c.execute('DELETE FROM auth_sessions WHERE user_id=? AND session_id=?',
                          (int(session['user_id']), str(session['auth_session_id'])))
                c.commit()
            session.clear()
            session['pending_owner_mfa_user_id'] = int(user['id'])
            session['pending_owner_mfa_until'] = time.time() + 180
            session['pending_owner_mfa_failures'] = 0
            session.pop('pending_owner_mfa_tab_nonce', None)
            session['pending_owner_mfa_next'] = safe_redirect_target(request.args.get('next'))
            csrf_token()
            return redirect(url_for('owner_mfa_verify'))
        else:
            _clear_login_failures(c,attempt_key)
            active_sid = activate_login_session(user['id'])
            get_db().execute('UPDATE users SET last_login_at=? WHERE id=?',(now(),user['id']))
            log_action('login','user',user['id'],'Connexion réussie; session indépendante de cet appareil')
            get_db().commit()
            target = safe_redirect_target(request.args.get('next'))
            return redirect(safe_redirect_target(target))
    return render_template('auth.html', mode='login', supabase_auth_enabled=supabase_auth_configured())

@app.route('/logout', methods=['POST'])
def logout():
    if g.user:
        log_action('logout','user',g.user['id'],'Déconnexion')
        sid=session.get('auth_session_id')
        if sid:
            get_db().execute('DELETE FROM auth_sessions WHERE user_id=? AND session_id=?',(g.user['id'],sid))
        get_db().commit()
    session.clear(); flash('Tu es déconnecté.', 'info'); return redirect(url_for('index'))

def _status_check_ip_key():
    ip=request.remote_addr or 'unknown'
    return hashlib.sha256((APP_SECRET+'|registration-status|'+ip).encode('utf-8')).hexdigest()

@app.route('/suivi-inscription', methods=['GET','POST'])
def track_registration():
    # This endpoint checks a registration request, but never creates an authenticated session.
    application=None
    identifier=request.args.get('username','').strip().lower() if request.method=='GET' else request.form.get('username','').strip().lower()
    if request.method=='POST':
        c=get_db(); ip_key=_status_check_ip_key(); row=c.execute('SELECT request_count,window_started_at FROM registration_status_checks WHERE ip_hash=?',(ip_key,)).fetchone()
        current=datetime.now(timezone.utc)
        if row:
            try: window=datetime.fromisoformat(row['window_started_at'])
            except (TypeError,ValueError): window=current
            count=int(row['request_count'])+1 if current-window<timedelta(minutes=15) else 1
            start=window if current-window<timedelta(minutes=15) else current
        else: count,start=1,current
        c.execute('INSERT INTO registration_status_checks(ip_hash,request_count,window_started_at,updated_at) VALUES(?,?,?,?) ON CONFLICT(ip_hash) DO UPDATE SET request_count=excluded.request_count,window_started_at=excluded.window_started_at,updated_at=excluded.updated_at',(ip_key,count,start.isoformat(timespec='seconds'),now())); c.commit()
        password=request.form.get('password','')
        supplied_email=request.form.get('email','').strip().casefold()
        if count>10:
            flash('Trop de vérifications depuis cette connexion. Réessaie dans 15 minutes.','warning')
        elif 3<=len(identifier)<=32 and identifier.replace('_','').replace('-','').isalnum():
            user=c.execute('SELECT username,password_hash,email,supabase_user_id,requested_role,status,created_at,approved_at,role FROM users WHERE username=?',(identifier,)).fetchone()
            valid_identity = bool(user and user['supabase_user_id'] and supplied_email and secrets.compare_digest(str(user['email'] or '').casefold(), supplied_email) and password and verify_account_password(user,password))
            valid_legacy = bool(user and not user['supabase_user_id'] and password and verify_account_password(user,password))
            if user and user['role'] not in ('owner','admin') and user['requested_role'] in ('learner','teacher') and (valid_identity or valid_legacy):
                application={'username':user['username'],'role_label':ROLES.get(user['requested_role'],user['requested_role']),'status':user['status'],'created_at':user['created_at'],'approved_at':user['approved_at']}
            else:
                flash('Impossible de vérifier cette demande. Vérifie ton identifiant et ton adresse e-mail (ou ton mot de passe pour un ancien compte).', 'warning')
        else:
            flash('Saisis ton identifiant ainsi que ton adresse e-mail Supabase ou le mot de passe de ton ancien compte.','warning')
    elif identifier:
        # A landing-page link can prefill the identifier, but GET never reveals application status.
        pass
    return render_template('registration_tracking.html', application=application, prefill_username=identifier, supabase_auth_enabled=supabase_auth_configured())

@app.route('/forgot-password', methods=['GET', 'POST'])
def forgot_password():
    if not supabase_auth_configured():
        flash('La récupération de mot de passe nécessite la configuration de Supabase Auth.', 'warning')
        return redirect(url_for('login'))
    if request.method == 'POST':
        email = request.form.get('email', '').strip().casefold()
        if not _valid_email(email):
            flash('Saisis une adresse e-mail valide.', 'danger')
            return render_template('forgot_password.html')
        try:
            _supabase_auth_request('recover', {'email': email}, redirect_path='/reset-password')
            # Same response whether the email exists or not, to avoid account enumeration.
            flash('Si cette adresse correspond à un compte, un message de récupération vient d’être demandé. Vérifie ta boîte de réception et tes courriers indésirables.', 'success')
            return redirect(url_for('login'))
        except (ValueError, RuntimeError) as exc:
            flash(str(exc), 'danger')
    return render_template('forgot_password.html')


@app.route('/resend-confirmation', methods=['GET', 'POST'])
def resend_confirmation():
    if not supabase_auth_configured():
        flash('La confirmation e-mail nécessite la configuration de Supabase Auth.', 'warning')
        return redirect(url_for('register'))
    if request.method == 'POST':
        email = request.form.get('email', '').strip().casefold()
        if not _valid_email(email):
            flash('Saisis une adresse e-mail valide.', 'danger')
            return render_template('resend_confirmation.html')
        try:
            _supabase_auth_request('resend', {'type': 'signup', 'email': email}, redirect_path='/login')
            flash('Si cette adresse correspond à un compte non confirmé, un nouveau message vient d’être demandé. Vérifie ta boîte de réception et tes courriers indésirables.', 'success')
            return redirect(url_for('login'))
        except (ValueError, RuntimeError) as exc:
            flash(str(exc), 'danger')
    return render_template('resend_confirmation.html')


@app.route('/reset-password', methods=['GET'])
def reset_password_page():
    if not supabase_auth_configured():
        flash('La récupération de mot de passe nécessite la configuration de Supabase Auth.', 'warning')
        return redirect(url_for('login'))
    return render_template('reset_password.html')


@app.route('/auth/password/update', methods=['POST'])
def supabase_password_update():
    if not supabase_auth_configured():
        return jsonify({'ok': False, 'error': 'Supabase Auth n’est pas configuré.'}), 503
    data = request.get_json(silent=True) or {}
    access_token = str(data.get('access_token') or '').strip()
    password = str(data.get('password') or '')
    if len(access_token) < 40 or len(access_token) > 8192:
        return jsonify({'ok': False, 'error': 'Le lien de récupération est invalide ou incomplet. Demande un nouveau message.'}), 400
    if len(password) < 10 or len(password) > 128:
        return jsonify({'ok': False, 'error': 'Le nouveau mot de passe doit contenir entre 10 et 128 caractères.'}), 400
    try:
        result = _supabase_auth_request('user', {'password': password}, method='PUT', access_token=access_token)
        user = result.get('user') or result
        if not user.get('id'):
            return jsonify({'ok': False, 'error': 'Supabase n’a pas confirmé la modification du mot de passe.'}), 502
        return jsonify({'ok': True, 'message': 'Mot de passe modifié. Tu peux maintenant te connecter.'})
    except (ValueError, RuntimeError) as exc:
        return jsonify({'ok': False, 'error': str(exc)}), 400


@app.route('/account/security', methods=['GET', 'POST'])
@login_required
def account_security():
    account = get_db().execute('SELECT id,email,password_hash,supabase_user_id FROM users WHERE id=?', (int(g.user['id']),)).fetchone()
    if request.method == 'POST':
        current_password = request.form.get('current_password', '')
        new_password = request.form.get('new_password', '')
        confirm_password = request.form.get('confirm_password', '')
        if len(new_password) < 10 or len(new_password) > 128:
            flash('Le nouveau mot de passe doit contenir entre 10 et 128 caractères.', 'danger')
        elif new_password != confirm_password:
            flash('Les deux nouveaux mots de passe ne correspondent pas.', 'danger')
        elif account['supabase_user_id']:
            try:
                auth_result = _supabase_password_login(str(account['email'] or ''), current_password, include_session=True)
                auth_user = auth_result.get('user') or {}
                if not secrets.compare_digest(str(auth_user.get('id') or ''), str(account['supabase_user_id'])):
                    raise ValueError('Le compte Supabase ne correspond pas au profil KALYTRON connecté.')
                _supabase_auth_request('user', {'password': new_password}, method='PUT', access_token=auth_result['access_token'])
                flash('Ton mot de passe Supabase a été modifié avec succès.', 'success')
            except (ValueError, RuntimeError) as exc:
                flash(str(exc), 'danger')
        else:
            stored_hash = str(account['password_hash'] or '')
            if not stored_hash or not check_password_hash(stored_hash, current_password):
                flash('Ton mot de passe actuel est incorrect.', 'danger')
            else:
                get_db().execute('UPDATE users SET password_hash=? WHERE id=?', (generate_password_hash(new_password), int(g.user['id'])))
                get_db().commit()
                flash('Ton mot de passe a été modifié avec succès.', 'success')
    return render_template('account_security.html', account=account)


@app.route('/account-status')
def account_status():
    if not g.user: return redirect(url_for('login'))
    return render_template('account_status.html', user=g.user)

def _learner_dashboard_context(c, user_id):
    # Build learner-facing next steps from actual enrolments and completed work.
    current = datetime.now(timezone.utc)
    monday = current.date() - timedelta(days=current.weekday())
    next_monday = monday + timedelta(days=7)
    week_start = monday.isoformat()
    week_start_ts = monday.isoformat() + 'T00:00:00+00:00'
    next_week_ts = next_monday.isoformat() + 'T00:00:00+00:00'

    goal_row = c.execute('SELECT target_lessons FROM learner_weekly_goals WHERE user_id=? AND week_start=?',
                         (user_id, week_start)).fetchone()
    weekly_goal = int(goal_row['target_lessons']) if goal_row else 3
    completed_this_week = int(c.execute('''SELECT COUNT(*) FROM lesson_progress
        WHERE user_id=? AND completed_at>=? AND completed_at<?''',
        (user_id, week_start_ts, next_week_ts)).fetchone()[0])
    goal_percent = min(100, int(round(completed_this_week * 100 / max(1, weekly_goal))))

    enrolled_rows = c.execute('''SELECT c.id,c.title,c.subject,c.level,c.summary,
          COUNT(DISTINCT l.id) AS lesson_count,
          COUNT(DISTINCT lp.lesson_id) AS completed_count,
          MAX(lp.completed_at) AS last_lesson_at
        FROM enrollments e JOIN courses c ON c.id=e.course_id
        LEFT JOIN lessons l ON l.course_id=c.id AND l.status='published'
        LEFT JOIN lesson_progress lp ON lp.lesson_id=l.id AND lp.user_id=e.user_id
        WHERE e.user_id=? AND c.status='published'
        GROUP BY c.id,c.title,c.subject,c.level,c.summary
        ORDER BY CASE WHEN MAX(lp.completed_at) IS NULL THEN 1 ELSE 0 END,MAX(lp.completed_at) DESC,c.title LIMIT 25''', (user_id,)).fetchall()
    enrolled = []
    for row in enrolled_rows:
        item = dict(row)
        total = int(item.get('lesson_count') or 0)
        completed = int(item.get('completed_count') or 0)
        item['progress_percent'] = min(100, int(round(completed * 100 / total))) if total else 0
        item['next_lesson'] = None
        if total and completed < total:
            item['next_lesson'] = c.execute('''SELECT l.id,l.title FROM lessons l
                WHERE l.course_id=? AND l.status='published'
                  AND NOT EXISTS (SELECT 1 FROM lesson_progress lp WHERE lp.lesson_id=l.id AND lp.user_id=?)
                ORDER BY l.position,l.id LIMIT 1''', (item['id'], user_id)).fetchone()
        enrolled.append(item)

    unfinished = [x for x in enrolled if x['lesson_count'] and x['completed_count'] < x['lesson_count']]
    # Prefer the course the learner worked on most recently; if none, choose the first accessible course.
    continue_course = unfinished[0] if unfinished else None
    preferred_subjects = {x['subject'] for x in enrolled if x.get('subject')}
    public_courses = c.execute('''SELECT c.id,c.title,c.subject,c.level,c.summary,c.teacher_id
        FROM courses c WHERE c.status='published' AND COALESCE(c.is_hidden,0)=0
          AND NOT EXISTS (SELECT 1 FROM enrollments e WHERE e.course_id=c.id AND e.user_id=?)
        ORDER BY c.subject,c.title LIMIT 50''', (user_id,)).fetchall()
    suggestions = [dict(r) for r in public_courses]
    suggestions.sort(key=lambda item: (0 if item.get('subject') in preferred_subjects else 1,
                                       item.get('subject') or '', item.get('title') or ''))
    suggestions = suggestions[:3]

    assignment_rows = c.execute('''SELECT a.id,a.title,a.due_at,co.title AS course_title
        FROM assignments a JOIN courses co ON co.id=a.course_id
        JOIN enrollments e ON e.course_id=co.id AND e.user_id=?
        LEFT JOIN assignment_submissions sub ON sub.assignment_id=a.id AND sub.user_id=e.user_id
        WHERE a.status='published' AND co.status='published' AND sub.id IS NULL
        ORDER BY CASE WHEN a.due_at IS NULL OR a.due_at='' THEN 1 ELSE 0 END,a.due_at,a.id LIMIT 3''',
        (user_id,)).fetchall()
    open_assignments = []
    today = current.date()
    for row in assignment_rows:
        item = dict(row)
        due_raw = str(item.get('due_at') or '').strip()
        item['due_label'] = 'Date à confirmer'
        item['is_overdue'] = False
        if due_raw:
            item['due_label'] = due_raw[:16].replace('T', ' ')
            try:
                parsed_due = datetime.fromisoformat(due_raw.replace('Z', '+00:00'))
                due_date = parsed_due.date()
                item['is_overdue'] = due_date < today
                item['due_label'] = due_date.strftime('%d/%m/%Y')
            except (TypeError, ValueError):
                pass
        open_assignments.append(item)

    tutor_sessions = c.execute('''SELECT ts.id,ts.subject,ts.status,ts.created_at,u.display_name AS tutor_name
        FROM tutor_sessions ts JOIN users u ON u.id=ts.tutor_id
        WHERE ts.student_id=? AND ts.status IN ('requested','in_progress','awaiting_confirmation','disputed')
        ORDER BY CASE ts.status WHEN 'disputed' THEN 0 WHEN 'awaiting_confirmation' THEN 1 WHEN 'in_progress' THEN 2 ELSE 3 END,
                 ts.created_at DESC LIMIT 3''', (user_id,)).fetchall()

    if open_assignments:
        next_action = {'title':'Un devoir attend ta réponse',
                       'body':f"Commence par « {open_assignments[0]['title']} » pour garder ton parcours à jour.",
                       'label':'Voir mes devoirs', 'url':url_for('assignments'), 'kind':'assignment'}
    elif continue_course and continue_course.get('next_lesson'):
        next_action = {'title':'Reprends ton apprentissage',
                       'body':f"Continue « {continue_course['title']} » avec la prochaine leçon.",
                       'label':'Continuer la leçon', 'url':url_for('lesson_detail', lesson_id=continue_course['next_lesson']['id']), 'kind':'lesson'}
    elif tutor_sessions:
        next_action = {'title':'Fais le point sur ton tutorat',
                       'body':'Une demande ou une séance avec un tuteur nécessite peut-être une action.',
                       'label':'Voir mes séances', 'url':url_for('tutor_sessions'), 'kind':'tutoring'}
    elif not enrolled:
        next_action = {'title':'Choisis ton premier parcours',
                       'body':'Demande l’accès aux cours de base ou explore le catalogue pour trouver une matière qui te convient.',
                       'label':'Commencer', 'url':url_for('course_access'), 'kind':'start'}
    else:
        next_action = {'title':'Entretiens tes acquis',
                       'body':'Choisis un exercice, un laboratoire pratique ou une séance de révision pour continuer à progresser.',
                       'label':'Explorer les exercices', 'url':url_for('assignments'), 'kind':'practice'}

    return {
        'weekly_goal': {'target': weekly_goal, 'completed': completed_this_week,
                        'percent': goal_percent, 'week_start': week_start,
                        'achieved': completed_this_week >= weekly_goal},
        'continue_course': continue_course,
        'learning_suggestions': suggestions,
        'open_assignments': open_assignments,
        'learner_tutor_sessions': [dict(r) for r in tutor_sessions],
        'next_action': next_action,
    }


@app.route('/learning-goal', methods=['POST'])
@login_required
def set_learning_goal():
    if g.user['role'] != 'learner':
        abort(403)
    try:
        target = int(request.form.get('target_lessons', '3'))
    except (TypeError, ValueError):
        abort(400)
    if target not in (1, 2, 3, 5, 7, 10, 14):
        abort(400)
    current = datetime.now(timezone.utc)
    monday = (current.date() - timedelta(days=current.weekday())).isoformat()
    c = get_db()
    c.execute('''INSERT INTO learner_weekly_goals(user_id,week_start,target_lessons,created_at,updated_at)
        VALUES(?,?,?,?,?) ON CONFLICT(user_id,week_start) DO UPDATE SET
        target_lessons=excluded.target_lessons,updated_at=excluded.updated_at''',
        (g.user['id'], monday, target, now(), now()))
    log_action('learner_weekly_goal_updated', 'learning_goal', None, f'target={target}; week={monday}')
    c.commit()
    flash('Ton objectif hebdomadaire a été enregistré. Avance à ton rythme : il pourra être ajusté chaque semaine.', 'success')
    return redirect(url_for('dashboard'))


@app.route('/dashboard')
@login_required
def dashboard():
    c=get_db(); role=g.user['role']
    # Staff accounts land in the dedicated operations console, not the student course feed.
    if role in ('owner','admin'):
        return redirect(url_for('admin'))
    if role=='owner':
        ensure_course_assessments()
    courses=c.execute("SELECT * FROM courses WHERE status='published' ORDER BY subject,title LIMIT 8").fetchall()
    stats={
      'courses':c.execute("SELECT COUNT(*) FROM courses WHERE status='published'").fetchone()[0],
      'attempts':c.execute('SELECT COUNT(*) FROM attempts WHERE user_id=? AND status<>\'in_progress\'',(g.user['id'],)).fetchone()[0],
      'tokens':g.user['token_balance'],
      'xp':c.execute('SELECT COALESCE(SUM(amount),0) FROM xp_ledger WHERE user_id=?',(g.user['id'],)).fetchone()[0],
      'lessons':c.execute('SELECT COUNT(*) FROM lesson_progress WHERE user_id=?',(g.user['id'],)).fetchone()[0]}
    pending_users=pending_courses=0
    if role in ('owner','admin'):
      pending_users=c.execute("SELECT COUNT(*) FROM users WHERE status='pending'").fetchone()[0]
      pending_courses=c.execute("SELECT COUNT(*) FROM courses WHERE status='pending_review'").fetchone()[0]
    recent=c.execute('SELECT a.*,u.username FROM activity_log a LEFT JOIN users u ON u.id=a.actor_id ORDER BY a.id DESC LIMIT 8').fetchall() if role=='owner' else []
    teaching={}
    if role in ('owner','admin','teacher'):
      teaching={
        'courses':c.execute('SELECT COUNT(*) FROM courses WHERE teacher_id=?',(g.user['id'],)).fetchone()[0],
        'published':c.execute("SELECT COUNT(*) FROM courses WHERE teacher_id=? AND status='published'",(g.user['id'],)).fetchone()[0],
        'learners':c.execute('SELECT COUNT(DISTINCT e.user_id) FROM enrollments e JOIN courses co ON co.id=e.course_id WHERE co.teacher_id=?',(g.user['id'],)).fetchone()[0],
        'to_grade':c.execute("SELECT COUNT(*) FROM assignment_submissions s JOIN assignments a ON a.id=s.assignment_id JOIN courses co ON co.id=a.course_id WHERE co.teacher_id=? AND s.score IS NULL",(g.user['id'],)).fetchone()[0],
        'drafts':c.execute("SELECT COUNT(*) FROM courses WHERE teacher_id=? AND status IN ('draft','pending_review')",(g.user['id'],)).fetchone()[0]
      }
    learner_context = _learner_dashboard_context(c, g.user['id']) if role == 'learner' else {}
    return render_template('dashboard.html',courses=courses,stats=stats,pending_users=pending_users,pending_courses=pending_courses,recent=recent,teaching=teaching,**learner_context)

@app.route('/courses')
@login_required
def courses():
    c=get_db(); q=request.args.get('q','').strip()[:80]; subject=request.args.get('subject','').strip()[:80]
    sql="SELECT c.*,u.display_name AS teacher_name FROM courses c JOIN users u ON u.id=c.teacher_id WHERE c.status='published' AND COALESCE(c.is_hidden,0)=0"
    args=[]
    if q: sql+=' AND (c.title LIKE ? OR c.summary LIKE ? OR c.subject LIKE ?)'; args += [f'%{q}%']*3
    if subject: sql+=' AND c.subject=?'; args.append(subject)
    sql+=' ORDER BY c.subject,c.level,c.title'
    rows=c.execute(sql,args).fetchall(); subjects=[r[0] for r in c.execute("SELECT DISTINCT subject FROM courses WHERE status='published' ORDER BY subject").fetchall()]
    return render_template('courses.html',courses=rows,q=q,subject=subject,subjects=subjects)

@app.route('/courses/<int:course_id>')
@login_required
def course_detail(course_id):
    c=get_db(); course=c.execute('SELECT c.*,u.display_name AS teacher_name FROM courses c JOIN users u ON u.id=c.teacher_id WHERE c.id=?',(course_id,)).fetchone()
    if not course: abort(404)
    accessible=can_access_course(course)
    # A course hidden/withdrawn from sale remains available to students who already bought it.
    if (course['status']!='published' or course['is_hidden']) and g.user['role'] not in ('owner','admin') and not (course['teacher_id']==g.user['id'] and course['status']!='published') and not accessible: abort(404)
    listing=c.execute('SELECT * FROM permanent_course_listings WHERE course_id=? AND active=1',(course_id,)).fetchone()
    lessons=c.execute("SELECT * FROM lessons WHERE course_id=? AND status='published' ORDER BY position,id",(course_id,)).fetchall() if accessible else []
    quizzes=c.execute("SELECT * FROM quizzes WHERE course_id=? AND status='published' ORDER BY id",(course_id,)).fetchall() if accessible else []
    resources=c.execute('SELECT r.*,a.status AS asset_status,a.certification_label AS asset_certification_label,a.mime_type AS asset_mime FROM resources r LEFT JOIN shared_media_assets a ON a.id=r.asset_id WHERE r.course_id=? ORDER BY r.created_at DESC',(course_id,)).fetchall() if accessible else []
    preview_video=c.execute("SELECT * FROM shared_media_assets WHERE id=? AND context_type='course_video' AND context_id=? AND status<>'rejected'",(course['preview_video_asset_id'], course_id)).fetchone() if course['preview_video_asset_id'] else None
    preview_lessons=c.execute("SELECT title,objectives FROM lessons WHERE course_id=? AND status='published' ORDER BY position,id LIMIT 12",(course_id,)).fetchall()
    preview_resources=c.execute("SELECT r.original_name,r.description,a.status AS asset_status,a.certification_label AS asset_certification_label FROM resources r LEFT JOIN shared_media_assets a ON a.id=r.asset_id WHERE r.course_id=? ORDER BY r.id DESC LIMIT 20",(course_id,)).fetchall()
    return render_template('course_detail.html',course=course,lessons=lessons,quizzes=quizzes,resources=resources,accessible=accessible,can_manage=can_manage_course(course),commercial_listing=listing,commercial_enabled=setting_int('commercial_mode',0)==1,preview_video=preview_video,preview_lessons=preview_lessons,preview_resources=preview_resources)

@app.route('/lessons/<int:lesson_id>', methods=['GET','POST'])
@login_required
def lesson_detail(lesson_id):
    c=get_db(); lesson=c.execute('SELECT l.*,c.title AS course_title,c.id AS course_id,c.status AS course_status,c.teacher_id,c.access_type,c.token_cost FROM lessons l JOIN courses c ON c.id=l.course_id WHERE l.id=?',(lesson_id,)).fetchone()
    if not lesson: abort(404)
    course=dict(lesson)
    if lesson['course_status']!='published' and not (g.user['role'] in ('owner','admin') or lesson['teacher_id']==g.user['id']): abort(404)
    if not can_access_course(course): abort(403)
    if request.method=='POST':
        inserted=c.execute('INSERT OR IGNORE INTO lesson_progress(user_id,lesson_id,completed_at) VALUES(?,?,?)',(g.user['id'],lesson_id,now()))
        if inserted.rowcount:
            award_xp(g.user['id'],5,'lesson_completed','lesson',lesson_id)
            total=c.execute("SELECT COUNT(*) FROM lessons WHERE course_id=? AND status='published'",(lesson['course_id'],)).fetchone()[0]
            completed=c.execute("SELECT COUNT(*) FROM lesson_progress lp JOIN lessons l ON l.id=lp.lesson_id WHERE lp.user_id=? AND l.course_id=? AND l.status='published'",(g.user['id'],lesson['course_id'])).fetchone()[0]
            if total>0 and completed>=total:
                award_xp(g.user['id'],25,'course_completed','course',lesson['course_id'])
                log_action('course_completed','course',lesson['course_id'],f"user={g.user['id']}")
        log_action('lesson_completed','lesson',lesson_id,lesson['title']); c.commit(); flash('Leçon marquée comme terminée : +5 XP à la première validation, et +25 XP supplémentaires à la fin de toutes les leçons du cours.', 'success'); return redirect(url_for('course_detail',course_id=lesson['course_id']))
    resources=c.execute('SELECT * FROM resources WHERE lesson_id=? ORDER BY id',(lesson_id,)).fetchall()
    return render_template('lesson.html',lesson=lesson,resources=resources,video=video_presentation(lesson['video_url']))

@app.route('/teacher/courses/new', methods=['GET','POST'])
@roles_required('owner','admin','teacher')
def create_course():
    if request.method=='POST':
        title=request.form.get('title','').strip()[:140]; subject=request.form.get('subject','').strip()[:80]
        level=request.form.get('level','').strip()[:80]; semester=request.form.get('semester','').strip()[:40]
        summary=request.form.get('summary','').strip()[:350]; description=request.form.get('description','').strip()[:12000]
        if not title or not subject or not level or len(summary)<10:
            flash('Titre, matière, niveau et résumé (10 caractères minimum) sont obligatoires.', 'danger')
        else:
            import re, unicodedata
            slug=unicodedata.normalize('NFKD',title).encode('ascii','ignore').decode().lower(); slug=re.sub(r'[^a-z0-9]+','-',slug).strip('-')[:100] or 'cours'
            slug=f'{slug}-{secrets.token_hex(3)}'
            cur=get_db().execute('INSERT INTO courses(title,slug,subject,level,semester,summary,description,teacher_id,status,access_type,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                (title,slug,subject,level,semester,summary,description,g.user['id'],'draft','open',now(),now()))
            log_action('course_created','course',cur.lastrowid,title); get_db().commit(); flash('Cours créé en brouillon. Ajoute les leçons et soumets-le à validation.', 'success'); return redirect(url_for('edit_course',course_id=cur.lastrowid))
    setting=get_db().execute("SELECT value FROM app_settings WHERE key='course_submission_cost'").fetchone()
    submission_cost=int(setting['value']) if setting else 10
    return render_template('course_form.html',course=None,submission_cost=submission_cost)

@app.route('/teacher/courses/<int:course_id>/edit', methods=['GET','POST'])
@roles_required('owner','admin','teacher')
def edit_course(course_id):
    c=get_db(); course=c.execute('SELECT * FROM courses WHERE id=?',(course_id,)).fetchone()
    if not course: abort(404)
    read_only_review = bool(g.user['role']=='admin' and admin_has_permission('review_courses') and not admin_has_permission('manage_courses'))
    if not can_manage_course(course) and not (read_only_review and request.method=='GET'): abort(403)
    permanently_listed=c.execute('SELECT 1 FROM permanent_course_listings WHERE course_id=? AND active=1',(course_id,)).fetchone() is not None
    sold_count=c.execute('SELECT COUNT(*) FROM permanent_course_sales WHERE course_id=?',(course_id,)).fetchone()[0]
    if g.user['role']=='teacher' and course['status']=='published':
        if request.method=='POST':
            flash('Un cours validé est verrouillé et ne peut plus être modifié par le tuteur. Contacte le propriétaire pour demander une correction ou un retrait.', 'warning')
            return redirect(url_for('my_courses'))
        # Existing approved courses are viewable in read-only mode; the form template uses this flag.
        read_only_review = True
    if request.method=='POST' and permanently_listed and g.user['role']=='teacher':
        flash('Ce cours permanent ne peut plus être retiré ou repasser en brouillon. Utilise la gestion des prix si le délai de trois jours est écoulé.','warning')
        return redirect(url_for('my_courses'))
    if request.method=='POST':
        action=request.form.get('action','save')
        if action=='submit':
            current_video=c.execute("SELECT id,status,stored_name FROM shared_media_assets WHERE id=? AND context_type='course_video' AND context_id=?",(course['preview_video_asset_id'], course_id)).fetchone() if course['preview_video_asset_id'] else None
            if not current_video or current_video['status']=='rejected' or not (UPLOADS/current_video['stored_name']).is_file():
                flash('Une vidéo de présentation MP4/WebM/OGV doit être téléversée avant la soumission. L’étudiant pourra la visionner avant de payer.','danger')
            elif not c.execute('SELECT 1 FROM lessons WHERE course_id=?',(course_id,)).fetchone(): flash('Ajoute au moins une leçon avant de soumettre le cours.', 'danger')
            elif course['status']=='pending_review': flash('Ce cours est déjà en attente de validation ; aucune nouvelle dépense de jetons n’est nécessaire.', 'info')
            elif course['status']=='published': flash('Ce cours est déjà publié. Enregistre une modification avant de le soumettre à nouveau.', 'info')
            else:
                trusted_tutor = bool(g.user['role'] == 'teacher' and is_trusted_tutor(c, int(g.user['id'])))
                trusted_asset_ids = set()
                if trusted_tutor:
                    # Trust skips the ordinary human course-review queue only. It does not
                    # bypass file-existence checks, rejected-media blocks, the submission fee,
                    # account/profile approval, or financial/security controls.
                    trusted_asset_ids.add(int(current_video['id']))
                    for item in c.execute('SELECT asset_id FROM resources WHERE course_id=? AND asset_id IS NOT NULL', (course_id,)).fetchall():
                        trusted_asset_ids.add(int(item['asset_id']))
                    for item in c.execute("SELECT id FROM shared_media_assets WHERE context_type='course_resource' AND context_id IN (SELECT id FROM resources WHERE course_id=?)", (course_id,)).fetchall():
                        trusted_asset_ids.add(int(item['id']))
                    invalid_reason = ''
                    for asset_id in trusted_asset_ids:
                        attached = c.execute('SELECT id,original_name,stored_name,status FROM shared_media_assets WHERE id=?', (asset_id,)).fetchone()
                        if not attached or attached['status'] == 'rejected':
                            invalid_reason = 'Un média du cours est refusé ou introuvable. Corrige les médias avant de publier.'
                            break
                        if not (UPLOADS / attached['stored_name']).is_file():
                            invalid_reason = f'Le fichier « {attached["original_name"]} » est absent du stockage. Le cours ne peut pas être publié.'
                            break
                    if invalid_reason:
                        flash(invalid_reason, 'danger')
                        return redirect(url_for('edit_course', course_id=course_id))

                setting=c.execute("SELECT value FROM app_settings WHERE key='course_submission_cost'").fetchone()
                submission_cost=max(0,int(setting['value'])) if setting else 10
                balance=c.execute('SELECT token_balance FROM users WHERE id=?',(g.user['id'],)).fetchone()['token_balance']
                if g.user['role'] not in ('owner','admin') and balance < submission_cost:
                    flash(f'Il faut {submission_cost} jetons pour soumettre ce cours. Ton solde est de {balance}. Demande une attribution de jetons au propriétaire.', 'warning')
                    return redirect(url_for('token_requests'))
                if g.user['role'] not in ('owner','admin') and submission_cost:
                    restriction=wallet_restriction(c,g.user['id'])
                    if restriction:
                        c.rollback(); flash(restriction,'danger'); return redirect(url_for('wallet'))
                    c.execute('UPDATE users SET token_balance=token_balance-? WHERE id=?',(submission_cost,g.user['id']))
                    c.execute('INSERT INTO token_ledger(user_id,amount,reason,reference_type,reference_id,created_at) VALUES(?,?,?,?,?,?)',
                        (g.user['id'],-submission_cost,'course_submission_fee_'+secrets.token_hex(4),'course',course_id,now()))

                stamp = now()
                if trusted_tutor:
                    for asset_id in trusted_asset_ids:
                        c.execute("UPDATE shared_media_assets SET status='certified',certification_label='Tuteur de confiance · contrôle technique réussi',review_note='Publication automatique sous statut de confiance; fichier présent et non refusé.',reviewed_by=NULL,reviewed_at=? WHERE id=?", (stamp, asset_id))
                    c.execute("UPDATE courses SET status='published',published_at=?,reviewed_by=NULL,reviewed_at=?,updated_at=? WHERE id=? AND status<>'published'",
                              (stamp, stamp, stamp, course_id))
                    create_notification(c, int(g.user['id']), 'trusted_course_published', 'Cours publié',
                        f'Le cours « {course["title"]} » a été publié automatiquement grâce à ton statut de tuteur de confiance. Les contrôles financiers, les droits d’accès et les règles de sécurité restent en vigueur.',
                        url_for('my_courses'), f'trusted-course-published:{course_id}:{stamp}')
                    owner_account = c.execute("SELECT id FROM users WHERE role='owner' AND status='approved' ORDER BY id LIMIT 1").fetchone()
                    if owner_account:
                        create_notification(c, int(owner_account['id']), 'trusted_tutor_publication', 'Publication automatique d’un cours',
                            f"Le tuteur {g.user['display_name']} a publié automatiquement « {course['title']} » sous le statut de confiance. Les contrôles de fichiers et le frais de soumission ont été appliqués.",
                            url_for('course_detail', course_id=course_id), f'trusted-course-owner:{course_id}:{stamp}')
                    log_action('trusted_tutor_course_auto_published', 'course', course_id,
                               f"{course['title']} ; tuteur={g.user['id']} ; coût={submission_cost} ; médias={len(trusted_asset_ids)}")
                    c.commit()
                    flash(f'Cours publié automatiquement en tant que tuteur de confiance. Coût de soumission conservé : {submission_cost} jetons.' if submission_cost else 'Cours publié automatiquement en tant que tuteur de confiance.', 'success')
                else:
                    c.execute("UPDATE courses SET status='pending_review',updated_at=? WHERE id=? AND status<>'published'",(stamp,course_id))
                    notify_owner_action(c,f'approval-course:{course_id}:{int(time.time())}','Cours à valider',f"{course['title']} a été soumis pour examen.",url_for('admin')+'#soumissions')
                    log_action('course_submitted_for_review','course',course_id,f"{course['title']} ; coût={submission_cost}")
                    c.commit()
                    flash(f'Cours soumis pour validation. Coût de soumission : {submission_cost} jetons.' if submission_cost else 'Cours soumis pour validation.', 'success')
                return redirect(url_for('my_courses'))
        else:
            title=request.form.get('title','').strip()[:140]; subject=request.form.get('subject','').strip()[:80]; level=request.form.get('level','').strip()[:80]
            semester=request.form.get('semester','').strip()[:40]; summary=request.form.get('summary','').strip()[:350]; description=request.form.get('description','').strip()[:12000]
            access=request.form.get('access_type','open'); token_cost=request.form.get('token_cost','0')
            try: cost=max(0,min(100000,int(token_cost)))
            except ValueError: cost=0
            if access not in ('open','restricted','tokens'): access='restricted'
            if access=='tokens' and cost==0: cost=1
            if not title or not subject or not level or len(summary)<10: flash('Vérifie les champs obligatoires.', 'danger')
            else:
                snapshot=dict(c.execute('SELECT * FROM courses WHERE id=?',(course_id,)).fetchone())
                c.execute('INSERT INTO course_versions(course_id,actor_id,snapshot_json,created_at) VALUES(?,?,?,?)',(course_id,g.user['id'],json.dumps(snapshot,ensure_ascii=False,default=str),now()))
                c.execute('UPDATE courses SET title=?,subject=?,level=?,semester=?,summary=?,description=?,access_type=?,token_cost=?,updated_at=?,status=CASE WHEN status IN (\'published\',\'pending_review\') THEN \'draft\' ELSE status END WHERE id=?',
                    (title,subject,level,semester,summary,description,access,cost,now(),course_id))
                log_action('course_updated','course',course_id,title); c.commit(); flash('Modifications enregistrées en brouillon. Soumets à nouveau le cours à validation ; le coût en jetons s’applique à cette nouvelle soumission.', 'success'); return redirect(url_for('edit_course',course_id=course_id))
    lessons=c.execute('SELECT * FROM lessons WHERE course_id=? ORDER BY position,id',(course_id,)).fetchall()
    quizzes=c.execute('SELECT * FROM quizzes WHERE course_id=? ORDER BY id DESC',(course_id,)).fetchall()
    resources=c.execute('SELECT r.*,a.status AS asset_status,a.certification_label AS asset_certification_label FROM resources r LEFT JOIN shared_media_assets a ON a.id=r.asset_id WHERE r.course_id=? ORDER BY r.created_at DESC',(course_id,)).fetchall()
    preview_video=c.execute("SELECT * FROM shared_media_assets WHERE id=? AND context_type='course_video'",(course['preview_video_asset_id'],)).fetchone() if course['preview_video_asset_id'] else None
    setting=c.execute("SELECT value FROM app_settings WHERE key='course_submission_cost'").fetchone()
    submission_cost=int(setting['value']) if setting else 10
    return render_template('course_form.html',course=course,lessons=lessons,quizzes=quizzes,resources=resources,submission_cost=submission_cost,readonly_review=read_only_review,preview_video=preview_video)

@app.route('/teacher/courses')
@roles_required('owner','admin','teacher')
def my_courses():
    c=get_db()
    if g.user['role'] in ('owner','admin'):
        rows=c.execute('SELECT c.*,u.display_name AS teacher_name FROM courses c JOIN users u ON u.id=c.teacher_id ORDER BY c.updated_at DESC').fetchall()
    else:
        rows=c.execute('SELECT c.*,u.display_name AS teacher_name FROM courses c JOIN users u ON u.id=c.teacher_id WHERE c.teacher_id=? ORDER BY c.updated_at DESC',(g.user['id'],)).fetchall()
    listings={r['course_id']:dict(r) for r in c.execute('SELECT * FROM permanent_course_listings WHERE active=1').fetchall()}
    return render_template('my_courses.html',courses=rows,permanent_listings=listings,permanent_publication_fee=setting_int('permanent_course_publication_fee_tokens',10))

@app.route('/owner/courses/<int:course_id>/visibility', methods=['POST'])
@roles_required('owner')
def toggle_course_visibility(course_id):
    c=get_db(); course=c.execute('SELECT * FROM courses WHERE id=?',(course_id,)).fetchone()
    if not course: abort(404)
    hidden=0 if course['is_hidden'] else 1
    c.execute('UPDATE courses SET is_hidden=?,updated_at=? WHERE id=?',(hidden,now(),course_id))
    log_action('course_hidden' if hidden else 'course_unhidden','course',course_id,course['title'])
    c.commit(); flash('Cours masqué du catalogue public.' if hidden else 'Cours de nouveau visible dans le catalogue.','success')
    return redirect(url_for('edit_course',course_id=course_id))

@app.route('/teacher/courses/<int:course_id>/preview-video', methods=['POST'])
@roles_required('owner','admin','teacher')
def upload_course_preview_video(course_id):
    c=get_db(); course=c.execute('SELECT * FROM courses WHERE id=?',(course_id,)).fetchone()
    if not course or not can_manage_course(course): abort(404)
    upload=request.files.get('video')
    try:
        if not upload or not upload.filename: raise ValueError('Choisis une vidéo de présentation.')
        old_asset=course['preview_video_asset_id']
        asset_id=save_media_asset(c,upload,'course_video',course_id,g.user['id'],'course_video')
        c.execute("UPDATE courses SET preview_video_asset_id=?,updated_at=?,status=CASE WHEN status='published' THEN 'pending_review' ELSE status END WHERE id=?",(asset_id,now(),course_id))
        if old_asset: c.execute("UPDATE shared_media_assets SET review_note=CASE WHEN review_note='' THEN 'Remplacé par une nouvelle vidéo du cours.' ELSE review_note END WHERE id=?",(old_asset,))
        notify_owner_action(c,f'course-video-review:{asset_id}','Vidéo de cours à vérifier',f'Une vidéo de présentation a été déposée pour « {course["title"]} ».',url_for('owner_media_review'))
        log_action('course_preview_video_uploaded','course',course_id,f'asset={asset_id}; previous={old_asset or "none"}'); c.commit()
        flash('Vidéo de présentation ajoutée. L’étudiant pourra la visionner avant de payer ; le propriétaire peut certifier la vidéo depuis la file de vérification.','success')
    except ValueError as exc:
        c.rollback(); flash(str(exc),'danger')
    return redirect(url_for('edit_course',course_id=course_id)+'#preview-video')

@app.route('/courses/<int:course_id>/preview-video')
@login_required
def course_preview_video(course_id):
    c=get_db(); course=c.execute('SELECT * FROM courses WHERE id=?',(course_id,)).fetchone()
    if not course: abort(404)
    can_review=g.user['role'] in ('owner','admin') or course['teacher_id']==g.user['id']
    if (course['status']!='published' or course['is_hidden']) and not can_review: abort(404)
    asset=c.execute("SELECT * FROM shared_media_assets WHERE id=? AND context_type='course_video' AND status<>'rejected'",(course['preview_video_asset_id'],)).fetchone() if course['preview_video_asset_id'] else None
    if not asset: abort(404)
    path=UPLOADS/asset['stored_name']
    if not path.is_file(): abort(404)
    response=send_file(path,as_attachment=False,download_name=asset['original_name'],mimetype=asset['mime_type'],conditional=True)
    response.headers['X-Content-Type-Options']='nosniff'; response.headers['Cache-Control']='private, no-store'
    return response

@app.route('/teacher/courses/<int:course_id>/lessons/new', methods=['GET','POST'])
@roles_required('owner','admin','teacher')
def create_lesson(course_id):
    c=get_db(); course=c.execute('SELECT * FROM courses WHERE id=?',(course_id,)).fetchone()
    if not course: abort(404)
    if not can_manage_course(course): abort(403)
    if request.method=='POST':
        title=request.form.get('title','').strip()[:160]; objectives=request.form.get('objectives','').strip()[:2000]
        content=request.form.get('content','').strip()[:30000]; code=request.form.get('example_code','')[:12000]; video=request.form.get('video_url','').strip()[:500]
        if not title or len(content)<30: flash('Titre et contenu détaillé obligatoires (30 caractères minimum).','danger')
        elif video and not video.startswith('https://'): flash('La vidéo doit utiliser une adresse HTTPS.', 'danger')
        else:
            pos=c.execute('SELECT COALESCE(MAX(position),0)+1 FROM lessons WHERE course_id=?',(course_id,)).fetchone()[0]
            cur=c.execute('INSERT INTO lessons(course_id,title,objectives,content,example_code,video_url,position,status,created_at) VALUES(?,?,?,?,?,?,?,?,?)',
                (course_id,title,objectives,content,code,video,pos,'published',now()))
            c.execute("UPDATE courses SET updated_at=?,status=CASE WHEN status='published' THEN 'pending_review' ELSE status END WHERE id=?",(now(),course_id))
            if course['status']=='published':
                notify_owner_action(c,f'approval-course-lesson:{course_id}:{cur.lastrowid}','Cours à revalider après modification',f"Une nouvelle leçon (« {title} ») a été ajoutée au cours « {course['title']} ».",url_for('admin')+'#soumissions')
            log_action('lesson_created','lesson',cur.lastrowid,title); c.commit(); flash('Leçon ajoutée. Le cours devra être validé avant sa publication.', 'success'); return redirect(url_for('edit_course',course_id=course_id))
    return render_template('lesson_form.html',course=course,lesson=None)

@app.route('/teacher/lessons/<int:lesson_id>/edit', methods=['GET','POST'])
@roles_required('owner','admin','teacher')
def edit_lesson(lesson_id):
    c=get_db(); lesson=c.execute('SELECT l.*,c.teacher_id,c.title AS course_title,c.id AS course_id,c.status AS course_status FROM lessons l JOIN courses c ON c.id=l.course_id WHERE l.id=?',(lesson_id,)).fetchone()
    if not lesson: abort(404)
    if not (g.user['role'] in ('owner','admin') or lesson['teacher_id']==g.user['id']): abort(403)
    if request.method=='POST':
        title=request.form.get('title','').strip()[:160]; objectives=request.form.get('objectives','').strip()[:2000]; content=request.form.get('content','').strip()[:30000]
        code=request.form.get('example_code','')[:12000]; video=request.form.get('video_url','').strip()[:500]
        if not title or len(content)<30: flash('Titre et contenu détaillé obligatoires.', 'danger')
        elif video and not video.startswith('https://'): flash('La vidéo doit utiliser HTTPS.', 'danger')
        else:
            c.execute('UPDATE lessons SET title=?,objectives=?,content=?,example_code=?,video_url=? WHERE id=?',(title,objectives,content,code,video,lesson_id))
            c.execute("UPDATE courses SET updated_at=?,status=CASE WHEN status='published' THEN 'pending_review' ELSE status END WHERE id=?",(now(),lesson['course_id']))
            if lesson['course_status']=='published':
                notify_owner_action(c,f'approval-course-lesson-edit:{lesson["course_id"]}:{lesson_id}:{int(time.time())}','Cours à revalider après modification',f"La leçon « {title} » a été modifiée dans « {lesson['course_title']} ».",url_for('admin')+'#soumissions')
            log_action('lesson_updated','lesson',lesson_id,title); c.commit(); flash('Leçon mise à jour.', 'success'); return redirect(url_for('edit_course',course_id=lesson['course_id']))
    return render_template('lesson_form.html',course={'id':lesson['course_id'],'title':lesson['course_title']},lesson=lesson)

@app.route('/teacher/courses/<int:course_id>/resources', methods=['POST'])
@roles_required('owner','admin','teacher')
def upload_resource(course_id):
    c=get_db(); course=c.execute('SELECT * FROM courses WHERE id=?',(course_id,)).fetchone()
    if not course: abort(404)
    if not can_manage_course(course, 'manage_resources'): abort(403)
    f=request.files.get('file'); description=request.form.get('description','').strip()[:500]
    lesson_raw=request.form.get('lesson_id','').strip(); lesson_id=None
    if lesson_raw:
        try: lesson_id=int(lesson_raw)
        except ValueError: abort(400)
        if not c.execute('SELECT 1 FROM lessons WHERE id=? AND course_id=?',(lesson_id,course_id)).fetchone(): abort(400)
    if not f or not f.filename: flash('Choisis un fichier.', 'danger')
    else:
        original=secure_filename(f.filename); ext=Path(original).suffix.lower()
        if not original or ext not in ALLOWED_UPLOADS: flash('Type de fichier non autorisé.', 'danger')
        else:
            stored=secrets.token_hex(20)+ext; f.save(UPLOADS/stored)
            cur=c.execute('INSERT INTO resources(course_id,lesson_id,uploader_id,original_name,stored_name,description,created_at) VALUES(?,?,?,?,?,?,?)',
                (course_id,lesson_id,g.user['id'],original,stored,description,now()))
            asset_id=register_existing_media_asset(c,'course_resource',cur.lastrowid,g.user['id'],original,stored)
            c.execute('UPDATE resources SET asset_id=? WHERE id=?',(asset_id,cur.lastrowid))
            notify_owner_action(c,f'course-resource-review:{asset_id}','Ressource de cours à vérifier',f'Une ressource (« {original} ») a été ajoutée à un cours.',url_for('owner_media_review'))
            c.execute("UPDATE courses SET status=CASE WHEN status='published' THEN 'pending_review' ELSE status END,updated_at=? WHERE id=?",(now(),course_id))
            if course['status']=='published':
                notify_owner_action(c,f'approval-course-resource:{course_id}:{stored}','Cours à revalider après ajout de ressource',f"Une ressource (« {original} ») a été ajoutée au cours « {course['title']} ».",url_for('admin')+'#soumissions')
            log_action('resource_uploaded','course',course_id,f'{original}'); c.commit(); flash('Ressource ajoutée. Si le cours était publié, il repasse en validation.', 'success')
    
    if g.user['role']=='admin' and not (admin_has_permission('manage_courses') or admin_has_permission('review_courses')):
        return redirect(url_for('course_detail', course_id=course_id))
    return redirect(url_for('edit_course',course_id=course_id))

@app.route('/resources/<int:resource_id>/view')
@login_required
def view_resource(resource_id):
    c=get_db(); r=c.execute('SELECT r.*,c.status AS course_status,c.teacher_id,c.access_type,c.id AS course_id,a.status AS asset_status,a.certification_label AS asset_certification_label FROM resources r JOIN courses c ON c.id=r.course_id LEFT JOIN shared_media_assets a ON a.id=r.asset_id WHERE r.id=?',(resource_id,)).fetchone()
    if not r: abort(404)
    if r['course_status']!='published' and g.user['role'] not in ('owner','admin') and r['teacher_id']!=g.user['id']: abort(404)
    if not can_access_course(dict(r)): abort(403)
    path=UPLOADS/r['stored_name']
    if not path.is_file(): abort(404)
    ext=Path(r['original_name']).suffix.lower()
    return render_template('resource_view.html',resource=r,ext=ext,viewer_url=url_for('resource_file',resource_id=resource_id))

@app.route('/resources/<int:resource_id>/file')
@login_required
def resource_file(resource_id):
    c=get_db(); r=c.execute('SELECT r.*,c.status AS course_status,c.teacher_id,c.access_type,c.id AS course_id FROM resources r JOIN courses c ON c.id=r.course_id WHERE r.id=?',(resource_id,)).fetchone()
    if not r: abort(404)
    if r['course_status']!='published' and g.user['role'] not in ('owner','admin') and r['teacher_id']!=g.user['id']: abort(404)
    if not can_access_course(dict(r)): abort(403)
    path=UPLOADS/r['stored_name']
    if not path.is_file(): abort(404)
    log_action('resource_previewed','resource',resource_id,r['original_name']); c.commit()
    ext=Path(r['original_name']).suffix.lower()
    if ext in {'.txt','.md','.csv','.json','.py','.c','.html','.css','.js'}: mime='text/plain; charset=utf-8'
    elif ext in {'.docx','.doc','.pptx','.ppt','.xlsx','.xls'}: mime='application/octet-stream'
    else: mime=mimetypes.guess_type(r['original_name'])[0] or 'application/octet-stream'
    response=send_file(path,as_attachment=False,download_name=r['original_name'],mimetype=mime,conditional=True)
    response.headers['X-Content-Type-Options']='nosniff'
    response.headers['Content-Security-Policy']="default-src 'self'; frame-ancestors 'self'; object-src 'self'"
    return response

@app.route('/resources/<int:resource_id>')
@login_required
def download_resource(resource_id):
    c=get_db(); r=c.execute('SELECT r.*,c.status AS course_status,c.teacher_id,c.access_type,c.id AS course_id FROM resources r JOIN courses c ON c.id=r.course_id WHERE r.id=?',(resource_id,)).fetchone()
    if not r: abort(404)
    if r['course_status']!='published' and not (g.user['role'] in ('owner','admin') or r['teacher_id']==g.user['id']): abort(404)
    if not can_access_course(dict(r)): abort(403)
    path=UPLOADS/r['stored_name']
    if not path.is_file(): abort(404)
    log_action('resource_downloaded','resource',resource_id,r['original_name']); c.commit()
    return send_file(path, as_attachment=True, download_name=r['original_name'], mimetype='application/octet-stream')

@app.route('/teacher/courses/<int:course_id>/quizzes/new', methods=['GET','POST'])
@roles_required('owner','admin','teacher')
def create_quiz(course_id):
    c=get_db(); course=c.execute('SELECT * FROM courses WHERE id=?',(course_id,)).fetchone()
    if not course: abort(404)
    if not can_manage_course(course): abort(403)
    if request.method=='POST':
        title=request.form.get('title','').strip()[:160]; instructions=request.form.get('instructions','').strip()[:2000]
        try: duration=max(1,min(240,int(request.form.get('duration_minutes','20')))); attempts=max(1,min(20,int(request.form.get('max_attempts','1')))); passing=max(0,min(100,float(request.form.get('pass_percent','50'))))
        except ValueError: duration,attempts,passing=20,1,50
        if not title: flash('Le titre est obligatoire.', 'danger')
        else:
            cur=c.execute('INSERT INTO quizzes(course_id,title,instructions,duration_minutes,max_attempts,pass_percent,status,created_at) VALUES(?,?,?,?,?,?,?,?)',
                (course_id,title,instructions,duration,attempts,passing,'draft',now()))
            log_action('quiz_created','quiz',cur.lastrowid,title); c.commit(); return redirect(url_for('edit_quiz',quiz_id=cur.lastrowid))
    return render_template('quiz_form.html',course=course,quiz=None,questions=[])

@app.route('/teacher/quizzes/<int:quiz_id>/edit', methods=['GET','POST'])
@roles_required('owner','admin','teacher')
def edit_quiz(quiz_id):
    c=get_db(); quiz=c.execute('SELECT q.*,c.teacher_id,c.title AS course_title,c.id AS course_id,c.status AS course_status FROM quizzes q JOIN courses c ON c.id=q.course_id WHERE q.id=?',(quiz_id,)).fetchone()
    if not quiz: abort(404)
    is_assignment_quiz = c.execute('SELECT 1 FROM assignments WHERE quiz_id=? LIMIT 1', (quiz_id,)).fetchone() is not None
    admin_limited_assignment_manager = bool(g.user['role']=='admin' and not admin_has_permission('manage_courses') and admin_has_permission('manage_assignments') and is_assignment_quiz)
    if not (g.user['role']=='owner' or (g.user['role']=='admin' and (admin_has_permission('manage_courses') or admin_limited_assignment_manager)) or (g.user['role']=='teacher' and quiz['teacher_id']==g.user['id'])): abort(403)
    if request.method=='POST':
        action=request.form.get('action','save')
        if action=='publish':
            count=c.execute('SELECT COUNT(*) FROM questions WHERE quiz_id=?',(quiz_id,)).fetchone()[0]
            if count<1: flash('Ajoute au moins une question.', 'danger')
            else:
                c.execute("UPDATE quizzes SET status='published' WHERE id=?",(quiz_id,)); c.execute("UPDATE assignments SET status='published' WHERE quiz_id=? AND status='draft'",(quiz_id,));
                if not admin_limited_assignment_manager:
                    c.execute("UPDATE courses SET status=CASE WHEN status='published' THEN 'pending_review' ELSE status END,updated_at=? WHERE id=?",(now(),quiz['course_id']))
                    if quiz['course_status']=='published':
                        notify_owner_action(c,f'approval-quiz-publish:{quiz_id}:{int(time.time())}','Évaluation à revalider',f"L’évaluation « {quiz['title']} » du cours « {quiz['course_title']} » a été publiée ou modifiée. Le cours attend une nouvelle validation.",url_for('admin')+'#soumissions')
                    award_xp(quiz['teacher_id'],5,'quiz_published','quiz',quiz_id)
                log_action('quiz_published','quiz',quiz_id,quiz['title']); c.commit()
                flash('Devoir auto-corrigé publié.' if admin_limited_assignment_manager else 'Évaluation publiée. Le tuteur reçoit 5 XP de contribution ; le cours devra être revalidé si nécessaire.', 'success')
                return redirect(url_for('edit_quiz',quiz_id=quiz_id))
        elif action=='add_question':
            prompt=request.form.get('prompt','').strip()[:3000]; requested_type=request.form.get('question_type','mcq'); qtype=requested_type; explanation=request.form.get('explanation','').strip()[:2000]
            try: points=max(.1,min(100,float(request.form.get('points','1'))))
            except ValueError: points=1
            if requested_type=='order': qtype='short'
            if qtype not in ('mcq','numeric','short'): qtype='mcq'
            options=[]; correct=''
            if requested_type=='order':
                options=[line.strip()[:300] for line in request.form.get('order_items','').splitlines() if line.strip()][:20]
                correct=json.dumps(options,ensure_ascii=False)
                if len(options)<2 or len(set(x.casefold() for x in options))!=len(options): prompt=''
            elif qtype=='mcq':
                raw_options=[request.form.get(f'option{i}','').strip()[:500] for i in range(1,5)]
                options=[x for x in raw_options if x]
                correct=request.form.get('correct_option','').strip()
                if len(options)<2 or correct not in ('1','2','3','4') or not raw_options[int(correct)-1]: prompt=''
                else: correct=raw_options[int(correct)-1]
            else: correct=request.form.get('correct_answer','').strip()[:500]
            if not prompt or not correct: flash('Question incomplète : vérifie l’énoncé et la réponse attendue.', 'danger')
            else:
                pos=c.execute('SELECT COALESCE(MAX(position),0)+1 FROM questions WHERE quiz_id=?',(quiz_id,)).fetchone()[0]
                correct_json=correct if requested_type=='order' else json.dumps(correct,ensure_ascii=False)
                c.execute('INSERT INTO questions(quiz_id,prompt,question_type,options_json,correct_json,explanation,points,position) VALUES(?,?,?,?,?,?,?,?)',
                    (quiz_id,prompt,qtype,json.dumps(options,ensure_ascii=False),correct_json,explanation,points,pos))
                if quiz['course_status']=='published' and not admin_limited_assignment_manager:
                    c.execute("UPDATE courses SET status='pending_review',updated_at=? WHERE id=? AND status='published'",(now(),quiz['course_id']))
                    notify_owner_action(c,f'approval-quiz-question:{quiz_id}:{int(time.time())}','Évaluation modifiée à revalider',f"Une question a été ajoutée à l’évaluation « {quiz['title']} » du cours « {quiz['course_title']} ».",url_for('admin')+'#soumissions')
                log_action('question_created','quiz',quiz_id,qtype); c.commit(); flash('Question ajoutée.', 'success'); return redirect(url_for('edit_quiz',quiz_id=quiz_id))
        else:
            title=request.form.get('title','').strip()[:160]; instructions=request.form.get('instructions','').strip()[:2000]
            try: duration=max(1,min(240,int(request.form.get('duration_minutes','20')))); attempts=max(1,min(20,int(request.form.get('max_attempts','1')))); passing=max(0,min(100,float(request.form.get('pass_percent','50'))))
            except ValueError: duration,attempts,passing=20,1,50
            if title:
                c.execute('UPDATE quizzes SET title=?,instructions=?,duration_minutes=?,max_attempts=?,pass_percent=? WHERE id=?',(title,instructions,duration,attempts,passing,quiz_id))
                if quiz['course_status']=='published' and not admin_limited_assignment_manager:
                    c.execute("UPDATE courses SET status='pending_review',updated_at=? WHERE id=? AND status='published'",(now(),quiz['course_id']))
                    notify_owner_action(c,f'approval-quiz-settings:{quiz_id}:{int(time.time())}','Évaluation modifiée à revalider',f"Les paramètres de l’évaluation « {quiz['title']} » du cours « {quiz['course_title']} » ont été modifiés.",url_for('admin')+'#soumissions')
                c.commit(); flash('Paramètres enregistrés.', 'success')
        return redirect(url_for('edit_quiz',quiz_id=quiz_id))
    questions=c.execute('SELECT * FROM questions WHERE quiz_id=? ORDER BY position,id',(quiz_id,)).fetchall()
    return render_template('quiz_form.html',course={'id':quiz['course_id'],'title':quiz['course_title']},quiz=quiz,questions=questions)

@app.route('/quizzes/<int:quiz_id>/start', methods=['GET','POST'])
@login_required
def start_quiz(quiz_id):
    c=get_db(); quiz=c.execute('SELECT q.*,c.status AS course_status,c.teacher_id,c.access_type,c.token_cost,c.id AS course_id FROM quizzes q JOIN courses c ON c.id=q.course_id WHERE q.id=?',(quiz_id,)).fetchone()
    if not quiz or quiz['status']!='published' or quiz['course_status']!='published': abort(404)
    if not can_access_course(dict(quiz)): abort(403)
    if request.method=='POST':
        count=c.execute('SELECT COUNT(*) FROM attempts WHERE quiz_id=? AND user_id=?',(quiz_id,g.user['id'])).fetchone()[0]
        if count>=quiz['max_attempts']: flash('Tu as atteint le nombre maximal de tentatives.', 'warning'); return redirect(url_for('quiz_results',quiz_id=quiz_id))
        cur=c.execute('INSERT INTO attempts(quiz_id,user_id,started_at) VALUES(?,?,?)',(quiz_id,g.user['id'],now()))
        log_action('quiz_started','attempt',cur.lastrowid,quiz['title']); c.commit(); return redirect(url_for('take_quiz',attempt_id=cur.lastrowid))
    count=c.execute('SELECT COUNT(*) FROM attempts WHERE quiz_id=? AND user_id=?',(quiz_id,g.user['id'])).fetchone()[0]
    return render_template('quiz_start.html',quiz=quiz,attempt_count=count,can_start=count<quiz['max_attempts'])

@app.route('/attempts/<int:attempt_id>', methods=['GET','POST'])
@login_required
def take_quiz(attempt_id):
    c=get_db(); a=c.execute('SELECT a.*,q.title,q.instructions,q.duration_minutes,q.pass_percent,c.title AS course_title,c.teacher_id,c.status AS course_status,c.access_type,c.token_cost FROM attempts a JOIN quizzes q ON q.id=a.quiz_id JOIN courses c ON c.id=q.course_id WHERE a.id=?',(attempt_id,)).fetchone()
    if not a: abort(404)
    if a['user_id']!=g.user['id'] and g.user['role'] not in ('owner','admin') and a['teacher_id']!=g.user['id']: abort(403)
    if a['status']!='in_progress': return redirect(url_for('attempt_result',attempt_id=attempt_id))
    if not a['opened']:
        if a['duel_id']:
            # A duel attempt uses the shared official start; opening the quiz later must not reset the clock.
            c.execute('UPDATE attempts SET opened=1 WHERE id=? AND opened=0',(attempt_id,))
        else:
            c.execute('UPDATE attempts SET opened=1,started_at=? WHERE id=? AND opened=0',(now(),attempt_id))
        c.commit()
        a=c.execute('SELECT a.*,q.title,q.instructions,q.duration_minutes,q.pass_percent,c.title AS course_title,c.teacher_id,c.status AS course_status,c.access_type,c.token_cost FROM attempts a JOIN quizzes q ON q.id=a.quiz_id JOIN courses c ON c.id=q.course_id WHERE a.id=?',(attempt_id,)).fetchone()
    deadline=parse_dt(a['started_at'])+timedelta(minutes=a['duration_minutes'])
    if a['duel_id']:
        race=c.execute('SELECT started_at,duration_minutes FROM duels WHERE id=?',(a['duel_id'],)).fetchone()
        race_start=utc_datetime(race['started_at']) if race else None
        if race_start:
            deadline=race_start+timedelta(minutes=max(1,int(race['duration_minutes'] or a['duration_minutes'])))
    expired=datetime.now(timezone.utc) >= deadline
    questions=c.execute('SELECT * FROM questions WHERE quiz_id=? ORDER BY position,id',(a['quiz_id'],)).fetchall()
    if request.method=='POST' or expired:
        reason=request.form.get('submit_reason','manual') if request.method=='POST' else 'timeout'
        received_at=datetime.now(timezone.utc)
        accept_responses=request.method=='POST' and (not expired or (reason in ('timeout','left_page') and received_at <= deadline+timedelta(seconds=8)))
        score=0.0; max_score=sum(float(q['points']) for q in questions)
        for q in questions:
            response=request.form.get(f'q_{q["id"]}','').strip()[:2000] if accept_responses else ''
            expected=__import__('json').loads(q['correct_json']); correct=False
            if q['question_type']=='numeric':
                try: correct=abs(float(response.replace(',','.'))-float(expected)) <= 1e-8
                except (ValueError,TypeError): correct=False
            elif q['question_type']=='short':
                option_items=json.loads(q['options_json'] or '[]')
                if option_items:
                    try:
                        submitted=json.loads(response)
                        correct=isinstance(submitted,list) and [str(x).strip().casefold() for x in submitted]==[str(x).strip().casefold() for x in expected]
                    except (ValueError,TypeError): correct=False
                else: correct=response.strip().casefold()==str(expected).strip().casefold()
            else: correct=response==str(expected)
            awarded=float(q['points']) if correct else 0.0; score+=awarded
            c.execute('INSERT OR REPLACE INTO answers(attempt_id,question_id,response,is_correct,points_awarded) VALUES(?,?,?,?,?)',(attempt_id,q['id'],response,int(correct),awarded))
        percent=(score/max_score*100) if max_score else 0
        status='expired' if expired or reason in ('left_page','timeout') else 'submitted'
        c.execute('UPDATE attempts SET submitted_at=?,status=?,score=?,max_score=?,percent=?,passed=?,submit_reason=? WHERE id=?',
            (now(),status,score,max_score,percent,int(percent>=a['pass_percent']),reason,attempt_id))
        log_action('quiz_submitted','attempt',attempt_id,f'{status}; {percent:.1f}%')
        if percent >= a['pass_percent'] and status == 'submitted': award_xp(g.user['id'],10,'quiz_passed','attempt',attempt_id)
        if a['duel_id']:
            update_duel_after_attempt(c,a['duel_id'],g.user['id'],attempt_id)
        c.commit(); return redirect(url_for('attempt_result',attempt_id=attempt_id))
    qdata=[]
    for q in questions:
        item=dict(q); item['options']=__import__('json').loads(q['options_json']); qdata.append(item)
    remaining=max(0,int((deadline-datetime.now(timezone.utc)).total_seconds()))
    return render_template('take_quiz.html',attempt=a,questions=qdata,remaining=remaining)

def finish_duel_if_ready(c, duel_id):
    duel=c.execute('SELECT * FROM duels WHERE id=?',(duel_id,)).fetchone()
    if not duel or duel['status'] in ('completed','cancelled') or not duel['started_at']: return
    participants=c.execute('SELECT * FROM duel_participants WHERE duel_id=? ORDER BY joined_at,id',(duel_id,)).fetchall()
    if not participants:
        attempts=c.execute("SELECT * FROM attempts WHERE duel_id=? ORDER BY submitted_at",(duel_id,)).fetchall()
        participants=[{'user_id':a['user_id'],'side':'a' if i==0 else 'b','team_name':''} for i,a in enumerate(attempts)]
    attempts_by_user={r['user_id']:r for r in c.execute('SELECT * FROM attempts WHERE duel_id=?',(duel_id,)).fetchall()}
    if len(participants)<2 or any(p['user_id'] not in attempts_by_user or attempts_by_user[p['user_id']]['status'] not in ('submitted','expired') for p in participants): return
    values=[]
    for part in participants:
        a=attempts_by_user[part['user_id']]
        try: score=float(a['percent'] or 0)
        except (TypeError,ValueError): score=0.0
        seconds=elapsed_seconds(a['started_at'],a['submitted_at']) if a['submitted_at'] else float(duel['duration_minutes'] or 15)*60
        values.append({'user_id':part['user_id'],'side':part['side'] or 'a','team_name':part['team_name'] or '', 'score':score,'seconds':seconds})
    winner=None; winner_side=''; winner_users=[]
    if duel['mode']=='team':
        sides=[]
        for side in ('a','b'):
            members=[v for v in values if v['side']==side]
            if members:
                sides.append({'side':side,'members':members,'score':sum(v['score'] for v in members)/len(members),'seconds':sum(v['seconds'] for v in members)/len(members)})
        if len(sides)==2:
            sides.sort(key=lambda x:(-x['score'],x['seconds']))
            if abs(sides[0]['score']-sides[1]['score'])<1e-9 and abs(sides[0]['seconds']-sides[1]['seconds'])<1e-9:
                winner_side=''
            else:
                winner_side=sides[0]['side']; winner_users=[v['user_id'] for v in sides[0]['members']]; winner=winner_users[0] if winner_users else None
    else:
        values.sort(key=lambda x:(-x['score'],x['seconds']))
        if len(values)>=2 and (abs(values[0]['score']-values[1]['score'])>=1e-9 or abs(values[0]['seconds']-values[1]['seconds'])>=1e-9):
            winner=values[0]['user_id']; winner_side=values[0]['side']; winner_users=[winner]
    c.execute("UPDATE duels SET status='completed',winner_id=?,winner_side=?,completed_at=? WHERE id=?",(winner,winner_side,now(),duel_id))
    for uid in winner_users:
        award_xp(uid,15,'duel_win','duel',duel_id)
        if duel['reward_tokens']>0:
            try:
                c.execute('INSERT INTO token_ledger(user_id,amount,reason,reference_type,reference_id,created_at) VALUES(?,?,?,?,?,?)',(uid,duel['reward_tokens'],'duel_win','duel',duel_id,now()))
                c.execute('UPDATE users SET token_balance=token_balance+? WHERE id=?',(duel['reward_tokens'],uid))
            except sqlite3.IntegrityError: pass
    log_action('duel_completed','duel',duel_id,f'winner_side={winner_side or "tie"}; winner={winner or "tie"}')
    for part in participants:
        msg='Le duel est terminé : victoire !' if part['user_id'] in winner_users else ('Le duel est terminé : égalité.' if not winner_side else 'Le duel est terminé. Consulte le classement dans le salon.')
        try: create_notification(c,part['user_id'],'duel_result','Résultat du duel',msg,url_for('duel_room',duel_id=duel_id),f'duel-result:{duel_id}:{part["user_id"]}')
        except Exception: pass

def update_duel_after_attempt(c,duel_id,user_id,attempt_id):
    # One authoritative evaluator handles both classic 1-v-1 and team matches.
    finish_duel_if_ready(c,duel_id)

def duel_participant(c, duel_id, user_id):
    return c.execute('SELECT * FROM duel_participants WHERE duel_id=? AND user_id=?',(duel_id,user_id)).fetchone()

def duel_live_payload(c, duel):
    if duel['started_at'] and duel['status']=='active':
        left=seconds_left(duel['started_at'],duel['duration_minutes'])
        if left==0:
            rows=c.execute("SELECT * FROM attempts WHERE duel_id=? AND status='in_progress'",(duel['id'],)).fetchall()
            for attempt in rows:
                c.execute("UPDATE attempts SET status='expired',submitted_at=?,score=COALESCE(score,0),percent=COALESCE(percent,0),passed=0,submit_reason='timeout' WHERE id=? AND status='in_progress'",(now(),attempt['id']))
            finish_duel_if_ready(c,duel['id'])
            c.commit()
            duel=c.execute('SELECT * FROM duels WHERE id=?',(duel['id'],)).fetchone()
    else: left=None
    participants=c.execute('''SELECT p.user_id,p.side,p.team_name,p.joined_at,u.display_name,
      a.id AS attempt_id,a.status AS attempt_status,a.percent,a.submitted_at,a.started_at AS attempt_started_at
      FROM duel_participants p JOIN users u ON u.id=p.user_id
      LEFT JOIN attempts a ON a.duel_id=p.duel_id AND a.user_id=p.user_id
      WHERE p.duel_id=? ORDER BY p.side,p.joined_at,p.id''',(duel['id'],)).fetchall()
    standings=[]
    if duel['mode']=='team':
        for side in ('a','b'):
            rows=[dict(x) for x in participants if x['side']==side]
            if rows:
                scored=[float(x['percent'] or 0) for x in rows if x['attempt_status'] in ('submitted','expired')]
                times=[elapsed_seconds(x['attempt_started_at'],x['submitted_at']) for x in rows if x['submitted_at']]
                standings.append({'side':side,'name':duel['side_a_name'] if side=='a' else duel['side_b_name'],'participants':len(rows),'score':round(sum(scored)/len(scored),2) if scored else None,'seconds':round(sum(times)/len(times),1) if times else None})
    else:
        for x in participants:
            standings.append({'side':x['side'],'user_id':x['user_id'],'name':x['display_name'],'participants':1,'score':round(float(x['percent'] or 0),2) if x['attempt_status'] in ('submitted','expired') else None,'seconds':round(elapsed_seconds(x['attempt_started_at'],x['submitted_at']),1) if x['submitted_at'] else None})
    standings.sort(key=lambda x:(x['score'] is None,-(x['score'] or 0),x['seconds'] if x['seconds'] is not None else float('inf'),x['name'].casefold()))
    messages=c.execute('SELECT m.id,m.message,m.created_at,u.display_name FROM duel_room_messages m JOIN users u ON u.id=m.user_id WHERE m.duel_id=? ORDER BY m.id DESC LIMIT 60',(duel['id'],)).fetchall()
    return {'id':duel['id'],'title':duel['title'],'status':duel['status'],'mode':duel['mode'],'scheduled_start_at':duel['scheduled_start_at'],'started_at':duel['started_at'],'duration_minutes':duel['duration_minutes'],'seconds_left':left,'winner_id':duel['winner_id'],'winner_side':duel['winner_side'],'participants':[dict(x) for x in participants],'standings':standings,'messages':[dict(x) for x in reversed(messages)]}

@app.route('/attempts/<int:attempt_id>/result')
@login_required
def attempt_result(attempt_id):
    c=get_db(); a=c.execute('SELECT a.*,q.title,q.pass_percent,c.id AS course_id,c.teacher_id,c.title AS course_title FROM attempts a JOIN quizzes q ON q.id=a.quiz_id JOIN courses c ON c.id=q.course_id WHERE a.id=?',(attempt_id,)).fetchone()
    if not a: abort(404)
    if a['user_id']!=g.user['id'] and g.user['role'] not in ('owner','admin') and a['teacher_id']!=g.user['id']: abort(403)
    answers=c.execute('SELECT an.*,q.prompt,q.correct_json,q.explanation,q.points,q.question_type FROM answers an JOIN questions q ON q.id=an.question_id WHERE an.attempt_id=? ORDER BY q.position',(attempt_id,)).fetchall()
    return render_template('attempt_result.html',attempt=a,answers=answers)

@app.route('/quizzes/<int:quiz_id>/results')
@login_required
def quiz_results(quiz_id):
    c=get_db(); quiz=c.execute('SELECT q.*,c.teacher_id,c.title AS course_title FROM quizzes q JOIN courses c ON c.id=q.course_id WHERE q.id=?',(quiz_id,)).fetchone()
    if not quiz: abort(404)
    if g.user['role'] not in ('owner','admin') and quiz['teacher_id']!=g.user['id']:
        return redirect(url_for('courses'))
    results=c.execute('SELECT a.*,u.display_name FROM attempts a JOIN users u ON u.id=a.user_id WHERE a.quiz_id=? AND a.status<>\'in_progress\' ORDER BY a.submitted_at DESC',(quiz_id,)).fetchall()
    return render_template('quiz_results.html',quiz=quiz,results=results)

@app.route('/my-results')
@login_required
def my_results():
    c=get_db()
    rows=c.execute('SELECT a.*,q.title AS quiz_title,c.title AS course_title FROM attempts a JOIN quizzes q ON q.id=a.quiz_id JOIN courses c ON c.id=q.course_id WHERE a.user_id=? AND a.status<>\'in_progress\' ORDER BY COALESCE(a.submitted_at,a.started_at) DESC LIMIT 200',(g.user['id'],)).fetchall()
    progress=c.execute('SELECT l.title AS lesson_title,c.title AS course_title,p.completed_at FROM lesson_progress p JOIN lessons l ON l.id=p.lesson_id JOIN courses c ON c.id=l.course_id WHERE p.user_id=? ORDER BY p.completed_at DESC LIMIT 100',(g.user['id'],)).fetchall()
    return render_template('my_results.html',results=rows,progress=progress)

@app.route('/duels')
@login_required
def duels():
    c=get_db()
    open_duels=c.execute('''SELECT d.*,q.title AS quiz_title,u.display_name AS creator_name,
      (SELECT COUNT(*) FROM duel_participants p WHERE p.duel_id=d.id) AS participant_count
      FROM duels d JOIN quizzes q ON q.id=d.quiz_id JOIN users u ON u.id=d.creator_id
      WHERE d.status IN ('open','active') AND d.started_at='' AND d.creator_id<>?
      AND NOT EXISTS(SELECT 1 FROM duel_participants p WHERE p.duel_id=d.id AND p.user_id=?)
      ORDER BY d.scheduled_start_at,d.created_at DESC''',(g.user['id'],g.user['id'])).fetchall()
    mine=c.execute('''SELECT DISTINCT d.*,q.title AS quiz_title,u.display_name AS creator_name,
      (SELECT COUNT(*) FROM duel_participants p WHERE p.duel_id=d.id) AS participant_count
      FROM duels d JOIN quizzes q ON q.id=d.quiz_id JOIN users u ON u.id=d.creator_id
      JOIN duel_participants mine ON mine.duel_id=d.id AND mine.user_id=? ORDER BY d.id DESC LIMIT 50''',(g.user['id'],)).fetchall()
    quizzes=c.execute("SELECT q.*,c.title AS course_title FROM quizzes q JOIN courses c ON c.id=q.course_id WHERE q.status='published' AND c.status='published' AND c.access_type='open' ORDER BY c.title,q.title").fetchall()
    return render_template('duels.html',open_duels=open_duels,mine=mine,quizzes=quizzes)

@app.route('/duels/create', methods=['POST'])
@login_required
def create_duel():
    try: quiz_id=int(request.form.get('quiz_id','0'))
    except ValueError: abort(400)
    mode=request.form.get('mode','versus')
    if mode not in ('versus','team'): abort(400)
    scheduled=schedule_to_utc(request.form.get('scheduled_start_at',''))
    if scheduled is None: flash('Vérifie l’heure de début choisie.','danger'); return redirect(url_for('duels'))
    try:
        duration=max(2,min(180,int(request.form.get('duration_minutes','15'))))
        max_team=max(2,min(20,int(request.form.get('max_per_team','4'))))
    except ValueError: abort(400)
    title=request.form.get('title','').strip()[:140]
    side_a=request.form.get('side_a_name','').strip()[:80] or 'Équipe A'
    side_b=request.form.get('side_b_name','').strip()[:80] or 'Équipe B'
    c=get_db(); quiz=c.execute("SELECT q.*,c.status AS course_status,c.access_type FROM quizzes q JOIN courses c ON c.id=q.course_id WHERE q.id=? AND q.status='published'",(quiz_id,)).fetchone()
    if not quiz or quiz['course_status']!='published' or quiz['access_type']!='open':
        flash('Cette évaluation n’est pas disponible pour un duel.','danger')
    elif c.execute("SELECT 1 FROM attempts WHERE quiz_id=? AND user_id=? AND status='in_progress'",(quiz_id,g.user['id'])).fetchone():
        flash('Termine ton évaluation en cours avant de créer un duel.','warning')
    else:
        if not title: title=f"{'Défi par équipes' if mode=='team' else 'Duel'} · {quiz['title']}"
        scheduled=scheduled or now()
        cur=c.execute('''INSERT INTO duels(quiz_id,creator_id,status,created_at,title,mode,scheduled_start_at,duration_minutes,max_per_team,side_a_name,side_b_name,scoring_rule,room_code)
          VALUES(?,?,?, ?,?,?,?,?,?,?,?,?,?)''',(quiz_id,g.user['id'],'open',now(),title,mode,scheduled,duration,max_team,side_a,side_b,'score_then_speed',secrets.token_hex(3).upper()))
        duel_id=cur.lastrowid
        c.execute('INSERT INTO duel_participants(duel_id,user_id,side,team_name,joined_at) VALUES(?,?,?,?,?)',(duel_id,g.user['id'],'a',side_a if mode=='team' else '',now()))
        log_action('duel_created','duel',duel_id,f'mode={mode}; scheduled={scheduled}; duration={duration}')
        c.commit(); flash('Salon créé. Partage le défi : les participants y entrent avant le lancement du responsable.','success')
        return redirect(url_for('duel_room',duel_id=duel_id))
    return redirect(url_for('duels'))

@app.route('/duels/<int:duel_id>/join', methods=['POST'])
@login_required
def join_duel(duel_id):
    c=get_db()
    try:
        c.execute('BEGIN IMMEDIATE')
        duel=c.execute('SELECT d.*,q.title AS quiz_title,q.status AS quiz_status,c.status AS course_status,c.access_type FROM duels d JOIN quizzes q ON q.id=d.quiz_id JOIN courses c ON c.id=q.course_id WHERE d.id=?',(duel_id,)).fetchone()
        if not duel or duel['status'] not in ('open','active') or duel['started_at'] or duel['creator_id']==g.user['id'] or duel['quiz_status']!='published' or duel['course_status']!='published':
            c.rollback(); abort(404)
        if duel['access_type']!='open': c.rollback(); abort(403)
        if duel_participant(c,duel_id,g.user['id']):
            c.commit(); return redirect(url_for('duel_room',duel_id=duel_id))
        side=request.form.get('side','b').lower()
        if side not in ('a','b'): side='b'
        members=c.execute('SELECT side,COUNT(*) AS n FROM duel_participants WHERE duel_id=? GROUP BY side',(duel_id,)).fetchall()
        counts={x['side']:x['n'] for x in members}
        if duel['mode']=='versus':
            if sum(counts.values())>=2: c.rollback(); flash('Ce duel oppose déjà deux participants.','warning'); return redirect(url_for('duels'))
            side='b'
        elif counts.get(side,0)>=int(duel['max_per_team']):
            c.rollback(); flash('Cette équipe a atteint sa capacité maximale. Choisis l’autre équipe.','warning'); return redirect(url_for('duels'))
        team_name=(duel['side_a_name'] if side=='a' else duel['side_b_name']) if duel['mode']=='team' else ''
        c.execute('INSERT INTO duel_participants(duel_id,user_id,side,team_name,joined_at) VALUES(?,?,?,?,?)',(duel_id,g.user['id'],side,team_name,now()))
        if side=='b' and duel['opponent_id'] is None: c.execute('UPDATE duels SET opponent_id=? WHERE id=?',(g.user['id'],duel_id))
        c.execute("UPDATE duels SET status='active' WHERE id=? AND status='open'",(duel_id,))
        log_action('duel_participant_joined','duel',duel_id,f'user={g.user["id"]}; side={side}')
        c.commit();
        if duel['mode']=='team': flash(f'Tu as rejoint {team_name}. Le responsable lancera le défi à l’heure prévue.','success')
        else: flash('Tu as rejoint le duel. Le responsable lancera le chronomètre.','success')
        return redirect(url_for('duel_room',duel_id=duel_id))
    except Exception:
        try: c.rollback()
        except Exception: pass
        raise

@app.route('/duels/<int:duel_id>/start', methods=['POST'])
@login_required
def start_own_duel(duel_id):
    c=get_db(); duel=c.execute("SELECT * FROM duels WHERE id=? AND creator_id=? AND status IN ('open','active')",(duel_id,g.user['id'])).fetchone()
    if not duel: abort(404)
    if duel['started_at']:
        flash('Le défi a déjà été lancé.','info'); return redirect(url_for('duel_room',duel_id=duel_id))
    scheduled=utc_datetime(duel['scheduled_start_at'])
    if scheduled and datetime.now(timezone.utc)<scheduled:
        flash('Le défi ne peut pas commencer avant l’heure programmée.','warning'); return redirect(url_for('duel_room',duel_id=duel_id))
    participants=c.execute('SELECT * FROM duel_participants WHERE duel_id=? ORDER BY joined_at,id',(duel_id,)).fetchall()
    sides={side:sum(1 for p in participants if p['side']==side) for side in ('a','b')}
    if len(participants)<2 or (duel['mode']=='team' and (sides['a']<1 or sides['b']<1)):
        flash('Il faut au moins deux participants ; un défi par équipes doit avoir des membres dans les deux équipes.','warning'); return redirect(url_for('duel_room',duel_id=duel_id))
    start=now()
    claimed=c.execute("UPDATE duels SET status='active',started_at=? WHERE id=? AND started_at='' AND status IN ('open','active')",(start,duel_id))
    if claimed.rowcount==0:
        c.commit(); flash('Le défi a déjà été lancé par le responsable.','info'); return redirect(url_for('duel_room',duel_id=duel_id))
    for participant in participants:
        exists=c.execute('SELECT id FROM attempts WHERE duel_id=? AND user_id=?',(duel_id,participant['user_id'])).fetchone()
        if not exists:
            cur=c.execute('INSERT INTO attempts(quiz_id,user_id,duel_id,started_at) VALUES(?,?,?,?)',(duel['quiz_id'],participant['user_id'],duel_id,start))
            log_action('duel_attempt_created','attempt',cur.lastrowid,f'duel={duel_id}')
        try: create_notification(c,participant['user_id'],'duel_started','Le défi a commencé',f'Le responsable a lancé « {duel["title"]} ». Le chronomètre de {duel["duration_minutes"]} minutes est démarré.',url_for('duel_room',duel_id=duel_id),f'duel-started:{duel_id}:{participant["user_id"]}')
        except Exception: pass
    log_action('duel_started','duel',duel_id,f'duration={duel["duration_minutes"]}; participants={len(participants)}')
    c.commit(); flash('Chronomètre lancé. Tous les participants partagent la même heure officielle de départ.','success')
    return redirect(url_for('duel_room',duel_id=duel_id))

@app.route('/duels/<int:duel_id>/room')
@login_required
def duel_room(duel_id):
    c=get_db(); duel=c.execute('SELECT d.*,q.title AS quiz_title FROM duels d JOIN quizzes q ON q.id=d.quiz_id WHERE d.id=?',(duel_id,)).fetchone()
    if not duel or not duel_participant(c,duel_id,g.user['id']): abort(404)
    payload=duel_live_payload(c,duel)
    duel=c.execute('SELECT d.*,q.title AS quiz_title FROM duels d JOIN quizzes q ON q.id=d.quiz_id WHERE d.id=?',(duel_id,)).fetchone()
    participants=c.execute('''SELECT p.*,u.display_name FROM duel_participants p JOIN users u ON u.id=p.user_id WHERE p.duel_id=? ORDER BY p.side,p.joined_at,p.id''',(duel_id,)).fetchall()
    attempt=c.execute('SELECT id,status FROM attempts WHERE duel_id=? AND user_id=? ORDER BY id DESC LIMIT 1',(duel_id,g.user['id'])).fetchone()
    response=make_response(render_template('duel_room.html',duel=duel,participants=participants,attempt=attempt,payload=payload))
    response.headers['Cache-Control']='no-store, private, max-age=0'
    return response

@app.route('/duels/<int:duel_id>/state')
@login_required
def duel_state(duel_id):
    c=get_db(); duel=c.execute('SELECT * FROM duels WHERE id=?',(duel_id,)).fetchone()
    if not duel or not duel_participant(c,duel_id,g.user['id']): abort(404)
    payload=duel_live_payload(c,duel); c.commit()
    response=jsonify(payload); response.headers['Cache-Control']='no-store, private, max-age=0'; return response

@app.route('/duels/<int:duel_id>/room/messages', methods=['POST'])
@login_required
def duel_room_message(duel_id):
    c=get_db(); duel=c.execute('SELECT id,status FROM duels WHERE id=?',(duel_id,)).fetchone()
    if not duel or not duel_participant(c,duel_id,g.user['id']): abort(404)
    message=request.form.get('message','').strip()
    if not message or len(message)>500:
        if request.accept_mimetypes.best=='application/json': return jsonify({'ok':False,'error':'Message de 1 à 500 caractères requis.'}),400
        flash('Le message doit contenir entre 1 et 500 caractères.','warning'); return redirect(url_for('duel_room',duel_id=duel_id))
    cur=c.execute('INSERT INTO duel_room_messages(duel_id,user_id,message,created_at) VALUES(?,?,?,?)',(duel_id,g.user['id'],message,now()))
    log_action('duel_room_message','duel',duel_id,f'message_id={cur.lastrowid}'); c.commit()
    return jsonify({'ok':True,'id':cur.lastrowid})

@app.route('/tokens')
@login_required
def tokens():
    c=get_db(); ledger=c.execute('SELECT * FROM token_ledger WHERE user_id=? ORDER BY id DESC LIMIT 100',(g.user['id'],)).fetchall()
    courses=c.execute("SELECT * FROM courses WHERE status='published' AND access_type='tokens' ORDER BY token_cost,title").fetchall()
    return render_template('tokens.html',ledger=ledger,courses=courses)

@app.route('/tokens/courses/<int:course_id>/redeem', methods=['POST'])
@commerce_required
def redeem_course(course_id):
    c=get_db()
    try:
        c.execute('BEGIN IMMEDIATE')
        course=c.execute("SELECT * FROM courses WHERE id=? AND status='published' AND access_type='tokens'",(course_id,)).fetchone()
        if not course:
            c.rollback(); abort(404)
        if c.execute('SELECT 1 FROM enrollments WHERE user_id=? AND course_id=?',(g.user['id'],course_id)).fetchone():
            c.rollback(); flash('Tu as déjà accès à ce cours.', 'info'); return redirect(url_for('tokens'))
        balance=c.execute('SELECT token_balance FROM users WHERE id=?',(g.user['id'],)).fetchone()['token_balance']
        if balance<course['token_cost']:
            c.rollback(); flash('Tu ne possèdes pas assez de jetons.', 'warning'); return redirect(url_for('tokens'))
        c.execute('INSERT INTO token_ledger(user_id,amount,reason,reference_type,reference_id,created_at) VALUES(?,?,?,?,?,?)',(g.user['id'],-course['token_cost'],'course_redemption','course',course_id,now()))
        if int(course['token_cost'] or 0)>0:
            restriction=wallet_restriction(c,g.user['id'])
            if restriction:
                c.rollback(); flash(restriction,'danger'); return redirect(url_for('wallet'))
        c.execute('UPDATE users SET token_balance=token_balance-? WHERE id=?',(course['token_cost'],g.user['id']))
        c.execute('INSERT INTO enrollments(user_id,course_id,source,created_at) VALUES(?,?,?,?)',(g.user['id'],course_id,'tokens',now()))
        log_action('course_redeemed_with_tokens','course',course_id,course['title']); c.commit(); flash('Cours débloqué avec tes jetons.', 'success')
    except sqlite3.IntegrityError:
        c.rollback(); flash('Cette opération a déjà été traitée.', 'warning')
    return redirect(url_for('tokens'))

@app.route('/profile/photo', methods=['POST'])
@login_required
def update_profile_photo():
    'Store a normalized, re-encoded avatar in the database (durable across Render deploys).'
    c = get_db()
    action = str(request.form.get('action', 'upload')).strip().lower()
    if action == 'delete':
        c.execute('DELETE FROM user_profile_photos WHERE user_id=?', (g.user['id'],))
        c.commit()
        flash('Photo de profil retirée.', 'success')
        return redirect(url_for('public_profile', user_id=g.user['id']))
    upload = request.files.get('profile_photo')
    if not upload or not upload.filename:
        flash('Choisis une image avant de l’envoyer.', 'warning')
        return redirect(url_for('public_profile', user_id=g.user['id']))
    raw = upload.stream.read(4 * 1024 * 1024 + 1)
    if not raw or len(raw) > 4 * 1024 * 1024:
        flash('La photo doit peser au maximum 4 Mo.', 'danger')
        return redirect(url_for('public_profile', user_id=g.user['id']))
    try:
        image = Image.open(io.BytesIO(raw))
        if image.format not in ('JPEG', 'PNG', 'WEBP', 'GIF'):
            raise ValueError('Format non autorisé. Utilise JPG, PNG ou WEBP.')
        if image.width > 6000 or image.height > 6000 or image.width * image.height > 20_000_000:
            raise ValueError('Image trop grande. Limite : 6 000 px par côté et 20 mégapixels.')
        image.verify()
        image = Image.open(io.BytesIO(raw))
        if image.width > 6000 or image.height > 6000 or image.width * image.height > 20_000_000:
            raise ValueError('Image trop grande. Limite : 6 000 px par côté et 20 mégapixels.')
        image = ImageOps.exif_transpose(image)
        if getattr(image, 'is_animated', False):
            image.seek(0)
        image.thumbnail((640, 640), Image.Resampling.LANCZOS)
        if image.mode in ('RGBA', 'LA') or 'transparency' in image.info:
            rgba = image.convert('RGBA')
            background = Image.new('RGB', rgba.size, (250, 247, 241))
            background.paste(rgba, mask=rgba.getchannel('A'))
            image = background
        else:
            image = image.convert('RGB')
        encoded = io.BytesIO()
        quality = 88
        image.save(encoded, format='JPEG', quality=quality, optimize=True, progressive=True)
        while encoded.tell() > 350 * 1024 and quality > 55:
            quality -= 7
            encoded = io.BytesIO()
            image.save(encoded, format='JPEG', quality=quality, optimize=True, progressive=True)
        photo_b64 = base64.b64encode(encoded.getvalue()).decode('ascii')
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError) as exc:
        flash(str(exc) if isinstance(exc, ValueError) else 'Image illisible. Choisis une photo JPG, PNG ou WEBP valide.', 'danger')
        return redirect(url_for('public_profile', user_id=g.user['id']))
    c.execute('''INSERT INTO user_profile_photos(user_id,image_base64,mime_type,updated_at) VALUES(?,?,?,?)
                 ON CONFLICT(user_id) DO UPDATE SET image_base64=excluded.image_base64,mime_type=excluded.mime_type,updated_at=excluded.updated_at''',
              (g.user['id'], photo_b64, 'image/jpeg', now()))
    log_action('profile_photo_updated', 'user', g.user['id'], 'Photo normalisée en JPEG; contenu binaire absent du journal.')
    c.commit()
    flash('Photo de profil mise à jour.', 'success')
    return redirect(url_for('public_profile', user_id=g.user['id']))


@app.route('/profile/<int:user_id>/photo')
@login_required
def profile_photo(user_id):
    c = get_db()
    owner = c.execute('SELECT id,status FROM users WHERE id=?', (user_id,)).fetchone()
    if not owner or (owner['status'] != 'approved' and int(user_id) != int(g.user['id']) and g.user['role'] != 'owner'):
        abort(404)
    row = c.execute('SELECT image_base64,mime_type FROM user_profile_photos WHERE user_id=?', (user_id,)).fetchone()
    if not row:
        abort(404)
    try:
        content = base64.b64decode(row['image_base64'], validate=True)
    except Exception:
        abort(404)
    response = send_file(io.BytesIO(content), mimetype='image/jpeg', max_age=300, conditional=True)
    response.headers['Cache-Control'] = 'private, max-age=300'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    return response


@app.route('/owner/verified-users', methods=['GET', 'POST'])
@roles_required('owner')
def owner_verified_users():
    c = get_db()
    if request.method == 'POST':
        try:
            target_id = int(request.form.get('user_id', '0'))
        except (TypeError, ValueError):
            abort(400)
        target = c.execute("SELECT id,display_name,role,status,is_verified FROM users WHERE id=?", (target_id,)).fetchone()
        if not target or target_id == int(g.user['id']) or target['status'] != 'approved':
            abort(404)
        action = str(request.form.get('action', '')).strip().lower()
        if action not in ('verify', 'unverify'):
            abort(400)
        verified = 1 if action == 'verify' else 0
        note = str(request.form.get('note', '')).strip()[:240]
        if int(target['is_verified'] or 0) != verified:
            stamp = now()
            c.execute('UPDATE users SET is_verified=?,verified_at=?,verified_by=? WHERE id=?',
                      (verified, stamp if verified else '', int(g.user['id']) if verified else None, target_id))
            c.execute('INSERT INTO user_verification_audit(user_id,actor_id,action,note,created_at) VALUES(?,?,?,?,?)',
                      (target_id, int(g.user['id']), 'verified' if verified else 'unverified', note, stamp))
            create_notification(c, target_id, 'account_verified' if verified else 'account_unverified',
                                'Profil vérifié' if verified else 'Vérification retirée',
                                'Le propriétaire a confirmé ton profil.' if verified else 'Le propriétaire a retiré le badge de vérification de ton profil.',
                                url_for('public_profile', user_id=target_id),
                                f'owner-verification:{target_id}:{int(verified)}:{stamp}')
            log_action('user_verified' if verified else 'user_unverified', 'user', target_id,
                       f'owner decision; note={note[:120]}')
            c.commit()
            flash('Badge vérifié attribué.' if verified else 'Badge vérifié retiré.', 'success')
        else:
            flash('Le statut du badge est déjà celui demandé.', 'info')
        return redirect(url_for('owner_verified_users'))
    users = c.execute('''SELECT u.id,u.username,u.display_name,u.role,u.status,u.is_verified,u.verified_at,
                        EXISTS(SELECT 1 FROM user_profile_photos p WHERE p.user_id=u.id) AS has_profile_photo
                        FROM users u WHERE u.status='approved' AND u.role<>'owner' ORDER BY u.is_verified DESC,u.display_name''').fetchall()
    audit = c.execute('''SELECT a.*,u.display_name AS target_name,actor.display_name AS actor_name
                         FROM user_verification_audit a JOIN users u ON u.id=a.user_id
                         JOIN users actor ON actor.id=a.actor_id ORDER BY a.id DESC LIMIT 60''').fetchall()
    return render_template('owner_verified_users.html', users=users, verification_audit=audit)


@app.route('/profile/<int:user_id>')
@login_required
def public_profile(user_id):
    c=get_db(); user=c.execute("SELECT u.id,u.username,u.display_name,u.role,u.status,u.created_at,u.is_verified,EXISTS(SELECT 1 FROM user_profile_photos p WHERE p.user_id=u.id) AS has_profile_photo FROM users u WHERE u.id=? AND u.status='approved'",(user_id,)).fetchone()
    if not user: abort(404)
    tutor_details = c.execute("SELECT headline,subjects,bio,qualifications FROM tutor_profiles WHERE user_id=? AND status='approved'",(user_id,)).fetchone() if user['role'] in ('teacher','owner','admin') else None
    xp=c.execute('SELECT COALESCE(SUM(amount),0) FROM xp_ledger WHERE user_id=?',(user_id,)).fetchone()[0]
    level=1+int(max(0,xp)//100)
    badges=c.execute('SELECT badge_code,label,description,awarded_at FROM user_badges WHERE user_id=? ORDER BY awarded_at',(user_id,)).fetchall()
    if xp>=25: award_profile_badge(user_id,'first_steps','Premiers pas','A gagné au moins 25 XP.')
    if xp>=100: award_profile_badge(user_id,'steady_learner','Apprenant régulier','A gagné au moins 100 XP.')
    if xp>=500: award_profile_badge(user_id,'researcher','Chercheur','A gagné au moins 500 XP.')
    if xp>=1000: award_profile_badge(user_id,'campus_expert','Expert du campus','A gagné au moins 1 000 XP.')
    if user['role']=='owner': award_profile_badge(user_id,'campus_owner','Propriétaire du campus','Compte propriétaire du campus.')
    elif user['role']=='teacher': award_profile_badge(user_id,'tutor','Tuteur','Profil de tuteur.')
    elif user['role']=='learner': award_profile_badge(user_id,'learner','Étudiant','Membre étudiant du campus.')
    c.commit()
    badges=c.execute('SELECT badge_code,label,description,awarded_at FROM user_badges WHERE user_id=? ORDER BY awarded_at',(user_id,)).fetchall()
    interests=c.execute('''SELECT subject, SUM(points) AS score FROM (
      SELECT c.subject, COALESCE(x.amount,0) AS points FROM xp_ledger x JOIN lessons l ON x.reference_type='lesson' AND x.reference_id=l.id JOIN courses c ON c.id=l.course_id WHERE x.user_id=? AND x.reason='lesson_completed'
      UNION ALL
      SELECT c.subject, COALESCE(x.amount,0) AS points FROM xp_ledger x JOIN attempts a ON x.reference_type='attempt' AND x.reference_id=a.id JOIN quizzes q ON q.id=a.quiz_id JOIN courses c ON c.id=q.course_id WHERE x.user_id=? AND x.reason='quiz_passed'
    ) GROUP BY subject ORDER BY score DESC,subject LIMIT 5''',(user_id,user_id)).fetchall()
    rating=c.execute('SELECT AVG(rating) avg_rating,COUNT(*) rating_count FROM tutor_ratings WHERE tutor_id=?',(user_id,)).fetchone()
    shop_items=c.execute('SELECT o.perk_code,o.purchased_at,s.name FROM owned_perks o LEFT JOIN shop_catalog s ON s.code=o.perk_code WHERE o.user_id=? ORDER BY o.purchased_at DESC',(user_id,)).fetchall()
    builtin={'scholar_badge':'Badge Érudit','profile_frame':'Cadre de profil','challenge_title':'Titre Stratège'}
    shop_perks=[{'code':item['perk_code'],'label':item['name'] or builtin.get(item['perk_code'],item['perk_code']),'purchased_at':item['purchased_at']} for item in shop_items]
    return render_template('profile.html',profile=user,tutor_details=tutor_details,xp=xp,level=level,badges=badges,interests=interests,rating=rating,shop_perks=shop_perks)

def award_profile_badge(user_id,code,label,description):
    c=get_db(); c.execute('INSERT OR IGNORE INTO user_badges(user_id,badge_code,label,description,awarded_at) VALUES(?,?,?,?,?)',(user_id,code,label,description,now()))

@app.route('/rankings')
@login_required
def subject_rankings():
    c=get_db(); subjects=[r['subject'] for r in c.execute("SELECT DISTINCT subject FROM courses WHERE status='published' AND COALESCE(is_hidden,0)=0 ORDER BY subject").fetchall()]
    chosen=request.args.get('subject','').strip()
    if chosen not in subjects: chosen=subjects[0] if subjects else ''
    rows=[]
    if chosen:
        rows=c.execute('''SELECT u.id,u.display_name,u.role,COALESCE(SUM(x.amount),0) xp FROM users u
          LEFT JOIN xp_ledger x ON x.user_id=u.id AND (
            (x.reason='lesson_completed' AND x.reference_type='lesson' AND EXISTS(SELECT 1 FROM lessons l JOIN courses c ON c.id=l.course_id WHERE l.id=x.reference_id AND c.subject=?)) OR
            (x.reason='quiz_passed' AND x.reference_type='attempt' AND EXISTS(SELECT 1 FROM attempts a JOIN quizzes q ON q.id=a.quiz_id JOIN courses c ON c.id=q.course_id WHERE a.id=x.reference_id AND c.subject=?)))
          WHERE u.status='approved' GROUP BY u.id ORDER BY xp DESC,u.display_name LIMIT 100''',(chosen,chosen)).fetchall()
    return render_template('rankings.html',subjects=subjects,chosen=chosen,ranking=rows)

@app.route('/owner/bulk-tools')
@roles_required('owner')
def bulk_tools():
    c=get_db(); courses=c.execute('SELECT id,title,subject,status,is_hidden FROM courses ORDER BY subject,title').fetchall()
    users=c.execute("SELECT id,username,display_name,role,status FROM users WHERE role<>'owner' ORDER BY display_name").fetchall()
    return render_template('bulk_tools.html',courses=courses,users=users)

@app.route('/owner/bulk-courses',methods=['POST'])
@roles_required('owner')
def bulk_courses():
    ids=[]
    for raw in request.form.getlist('course_ids'):
        try: ids.append(int(raw))
        except ValueError: continue
    ids=list(dict.fromkeys(ids))[:200]; action=request.form.get('action','')
    if not ids: flash('Sélectionne au moins un cours.','warning'); return redirect(url_for('admin'))
    if action not in ('hide','show','archive'): abort(400)
    c=get_db(); changed=0
    for cid in ids:
        row=c.execute('SELECT id,title FROM courses WHERE id=?',(cid,)).fetchone()
        if not row: continue
        if action in ('hide','show'):
            c.execute('UPDATE courses SET is_hidden=?,updated_at=? WHERE id=?',(1 if action=='hide' else 0,now(),cid))
        else: c.execute("UPDATE courses SET status='archived',updated_at=? WHERE id=?",(now(),cid))
        log_action('bulk_course_'+action,'course',cid,row['title']); changed+=1
    c.commit(); flash(f'{changed} cours traité(s).','success'); return redirect(url_for('admin'))

@app.route('/owner/bulk-users',methods=['POST'])
@roles_required('owner')
def bulk_users():
    ids=[]
    for raw in request.form.getlist('user_ids'):
        try: ids.append(int(raw))
        except ValueError: continue
    ids=list(dict.fromkeys(ids))[:200]; action=request.form.get('action','')
    if action not in ('suspend','reactivate'): abort(400)
    if not ids: flash('Sélectionne au moins un compte.','warning'); return redirect(url_for('admin'))
    c=get_db(); changed=0
    for uid in ids:
        user=c.execute('SELECT id,role,status FROM users WHERE id=?',(uid,)).fetchone()
        if not user or user['role']=='owner': continue
        if action=='suspend':
            try: hours=max(1,min(720,int(request.form.get('hours','24'))))
            except ValueError: abort(400)
            expires=(datetime.now(timezone.utc)+timedelta(hours=hours)).isoformat(timespec='seconds')
            c.execute("UPDATE users SET status='suspended' WHERE id=?",(uid,))
            c.execute('INSERT INTO temporary_bans(user_id,expires_at,reason,set_by,created_at) VALUES(?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET expires_at=excluded.expires_at,reason=excluded.reason,set_by=excluded.set_by,created_at=excluded.created_at',(uid,expires,request.form.get('reason','Action groupée du propriétaire')[:300],g.user['id'],now()))
        else:
            c.execute("UPDATE users SET status='approved' WHERE id=? AND status='suspended'",(uid,)); c.execute('DELETE FROM temporary_bans WHERE user_id=?',(uid,))
        log_action('bulk_user_'+action,'user',uid,'action groupée du propriétaire'); changed+=1
    c.commit(); flash(f'{changed} compte(s) traité(s). Le compte propriétaire est exclu des actions groupées.','success'); return redirect(url_for('admin'))

@app.route('/owner/advanced-console', endpoint='owner_advanced_console')
@app.route('/admin')
@roles_required('owner','admin')
def admin():
    if g.user['role']=='owner' and request.path == '/admin':
        return redirect(url_for('owner_control_center'))
    if g.user['role']=='admin' and request.path != '/admin':
        abort(403)
    c=get_db()
    can_review_accounts = g.user['role']=='owner'
    pending_users=c.execute("SELECT * FROM users WHERE status='pending' ORDER BY created_at").fetchall() if can_review_accounts else []
    # Only disclose pending-course metadata to admins who can review or manage those courses.
    can_review_courses = g.user['role']=='owner' or admin_has_permission('review_courses') or admin_has_permission('manage_courses')
    courses=c.execute("SELECT c.id,c.title,c.subject,c.level,c.status,c.updated_at,u.display_name AS teacher_name FROM courses c JOIN users u ON u.id=c.teacher_id WHERE c.status='pending_review' ORDER BY c.updated_at ASC").fetchall() if can_review_courses else []
    recent=c.execute('SELECT a.*,u.username FROM activity_log a LEFT JOIN users u ON u.id=a.actor_id ORDER BY a.id DESC LIMIT 40').fetchall() if g.user['role']=='owner' else []
    users=c.execute('SELECT id,username,display_name,role,status,requested_role,created_at,last_login_at,token_balance FROM users ORDER BY id DESC LIMIT 300').fetchall() if g.user['role']=='owner' or admin_has_permission('manage_users') else []
    admin_accounts=c.execute("SELECT id,username,display_name,status,role FROM users WHERE role='admin' ORDER BY display_name").fetchall() if g.user['role']=='owner' else []
    admin_permission_values={}
    for account in admin_accounts:
        account_dict=dict(account)
        admin_permission_values[account['id']]={key:admin_has_permission(key,account_dict) for key in ADMIN_PERMISSION_LABELS}
    pending_tutors=c.execute("SELECT p.*,u.display_name FROM tutor_profiles p JOIN users u ON u.id=p.user_id WHERE p.status='pending_review' ORDER BY p.updated_at").fetchall() if admin_has_permission('manage_tutor_profiles') else []
    pending_group_requests=c.execute("SELECT r.*,u.display_name FROM group_requests r JOIN users u ON u.id=r.requester_id WHERE r.status='pending' ORDER BY r.id").fetchall() if admin_has_permission('manage_groups') else []
    token_requests=c.execute("SELECT tr.*,u.username,u.display_name,u.token_balance FROM token_requests tr JOIN users u ON u.id=tr.requester_id WHERE tr.status='pending' ORDER BY tr.created_at ASC").fetchall() if admin_has_permission('manage_tokens') else []
    setting=c.execute("SELECT value FROM app_settings WHERE key='course_submission_cost'").fetchone()
    submission_cost=int(setting['value']) if setting else 10
    online_cutoff=(datetime.now(timezone.utc)-timedelta(seconds=75)).isoformat(timespec='seconds')
    stats={
      'users':c.execute('SELECT COUNT(*) FROM users').fetchone()[0],
      'pending_users':c.execute("SELECT COUNT(*) FROM users WHERE status='pending'").fetchone()[0],
      'pending_courses':c.execute("SELECT COUNT(*) FROM courses WHERE status='pending_review'").fetchone()[0],
      'pending_access_requests':c.execute("SELECT COUNT(*) FROM course_access_requests WHERE status='pending'").fetchone()[0],
      'published_courses':c.execute("SELECT COUNT(*) FROM courses WHERE status='published'").fetchone()[0],
      'pending_tokens':c.execute("SELECT COUNT(*) FROM token_requests WHERE status='pending'").fetchone()[0],
      'teachers':c.execute("SELECT COUNT(*) FROM users WHERE role='teacher' AND status='approved'").fetchone()[0],
      'online_users':c.execute("SELECT COUNT(*) FROM user_presence p JOIN users u ON u.id=p.user_id WHERE u.status='approved' AND p.last_seen_at>=?",(online_cutoff,)).fetchone()[0],
      'open_reports':c.execute("SELECT COUNT(*) FROM moderation_reports WHERE status='pending'").fetchone()[0],
    }
    return render_template('admin.html',pending_users=pending_users,courses=courses,recent=recent,users=users,admin_accounts=admin_accounts,admin_permission_values=admin_permission_values,pending_tutors=pending_tutors,pending_group_requests=pending_group_requests,token_requests=token_requests,submission_cost=submission_cost,stats=stats)

@app.route('/owner/admins/<int:user_id>/permissions', methods=['POST'])
@roles_required('owner')
@owner_step_up_required
def save_admin_permissions(user_id):
    c=get_db()
    account=c.execute("SELECT id,role,display_name FROM users WHERE id=?",(user_id,)).fetchone()
    if not account or account['role']!='admin': abort(404)
    selected=[key for key in ADMIN_PERMISSION_LABELS if request.form.get('permission_'+key)=='on']
    c.execute('''INSERT INTO admin_permission_profiles(user_id,configured_at,configured_by) VALUES(?,?,?)
      ON CONFLICT(user_id) DO UPDATE SET configured_at=excluded.configured_at,configured_by=excluded.configured_by''',(user_id,now(),g.user['id']))
    c.execute('DELETE FROM admin_permissions WHERE user_id=?',(user_id,))
    c.executemany('INSERT INTO admin_permissions(user_id,permission,enabled,updated_at,updated_by) VALUES(?,?,?,?,?)',
      [(user_id,key,1,now(),g.user['id']) for key in selected])
    log_action('admin_permissions_updated','user',user_id,'permissions='+','.join(selected))
    c.commit()
    flash(f'Autorisations mises à jour pour {account["display_name"]}.','success')
    return redirect(url_for('admin')+'#admin-permissions')

@app.route('/admin/monitoring')
@admin_permission_required('view_monitoring')
def admin_monitoring():
    return render_template('admin_monitoring.html')

@app.route('/api/admin/monitoring')
@admin_permission_required('view_monitoring')
def admin_monitoring_data():
    c=get_db()
    now_dt=datetime.now(timezone.utc)
    online_cutoff=(now_dt-timedelta(seconds=75)).isoformat(timespec='seconds')
    day_cutoff=(now_dt-timedelta(hours=24)).isoformat(timespec='seconds')
    stats={
      'users':c.execute('SELECT COUNT(*) FROM users').fetchone()[0],
      'approved_users':c.execute("SELECT COUNT(*) FROM users WHERE status='approved'").fetchone()[0],
      'pending_users':c.execute("SELECT COUNT(*) FROM users WHERE status='pending'").fetchone()[0],
      'online_users':c.execute("SELECT COUNT(*) FROM user_presence p JOIN users u ON u.id=p.user_id WHERE u.status='approved' AND p.last_seen_at>=?",(online_cutoff,)).fetchone()[0],
      'direct_messages_24h':c.execute('SELECT COUNT(*) FROM direct_messages WHERE created_at>=?',(day_cutoff,)).fetchone()[0],
      'community_messages_24h':c.execute('SELECT COUNT(*) FROM community_messages WHERE created_at>=?',(day_cutoff,)).fetchone()[0],
      'open_reports':c.execute("SELECT COUNT(*) FROM moderation_reports WHERE status='pending'").fetchone()[0],
      'failed_logins_24h':c.execute("SELECT COUNT(*) FROM activity_log WHERE action='login_failed' AND created_at>=?",(day_cutoff,)).fetchone()[0],
      'pending_courses':c.execute("SELECT COUNT(*) FROM courses WHERE status='pending_review'").fetchone()[0],
      'pending_access_requests':c.execute("SELECT COUNT(*) FROM course_access_requests WHERE status='pending'").fetchone()[0],
    }
    online=c.execute('''SELECT u.id,u.display_name,u.username,u.role,p.current_area,p.last_seen_at
      FROM user_presence p JOIN users u ON u.id=p.user_id
      WHERE u.status='approved' AND p.last_seen_at>=?
      ORDER BY p.last_seen_at DESC LIMIT 80''',(online_cutoff,)).fetchall()
    activity=c.execute('''SELECT a.id,a.created_at,a.action,a.object_type,a.object_id,a.details,u.display_name,u.username
      FROM activity_log a LEFT JOIN users u ON u.id=a.actor_id ORDER BY a.id DESC LIMIT 30''').fetchall()
    return jsonify({'generated_at':now(),'stats':stats,'online_users':[dict(r) for r in online],
                    'activity':[dict(r) for r in activity],'refresh_seconds':5})

@app.route('/api/session/activity', methods=['POST'])
@login_required
def session_activity_ping():
    """Keep the account active only when the user actually interacts with the page."""
    activity_at = time.time()
    session['auth_last_activity_at'] = activity_at
    sid = session.get('auth_session_id')
    if sid:
        get_db().execute('UPDATE auth_sessions SET last_activity_at=? WHERE user_id=? AND session_id=?',
                         (activity_at, int(g.user['id']), str(sid)))
        get_db().commit()
    remaining = max(0, int(SESSION_TTL_SECONDS - 0.25))
    response = jsonify({'ok': True, 'remaining_seconds': remaining, 'server_time': now()})
    response.headers['Cache-Control'] = 'no-store'
    return response


@app.route('/api/presence/heartbeat', methods=['POST'])
@login_required
def presence_heartbeat():
    if g.user['status']!='approved': abort(403)
    raw=request.form.get('current_path','/')
    parsed=urlparse(raw)
    path=parsed.path if parsed.path.startswith('/') and not parsed.path.startswith('//') else '/'
    # Collapse dynamic/private routes so the supervision UI shows an area, not another user's ID.
    privacy_routes=(('/community/dm/','/community/dm'),('/attempts/','/attempts'),('/resources/','/resources'),
                    ('/lessons/','/lessons'),('/courses/','/courses'),('/profile/','/profile'),('/groups/','/groups'),
                    ('/quizzes/','/quizzes'))
    for prefix,label in privacy_routes:
        if path.startswith(prefix): path=label; break
    path=path[:120]
    stamp=now(); c=get_db()
    previous=c.execute('SELECT current_area FROM user_presence WHERE user_id=?',(g.user['id'],)).fetchone()
    c.execute('''INSERT INTO user_presence(user_id,last_seen_at,current_area,updated_at) VALUES(?,?,?,?)
      ON CONFLICT(user_id) DO UPDATE SET last_seen_at=excluded.last_seen_at,current_area=excluded.current_area,updated_at=excluded.updated_at''',
      (g.user['id'],stamp,path,stamp))
    workspace_match=re.match(r'^/workspaces/(\d+)(?:/.*)?$', path)
    if workspace_match:
        c.execute("UPDATE tutor_workspaces SET tutor_seen_at=? WHERE id=? AND tutor_id=? AND status='active'",(stamp,int(workspace_match.group(1)),g.user['id']))
    if previous is None or previous['current_area']!=path:
        log_action('page_area_changed','user',g.user['id'],f'area={path}')
    # Keep the presence table bounded for accounts that have not returned for a long time.
    c.execute('DELETE FROM user_presence WHERE last_seen_at<?',((datetime.now(timezone.utc)-timedelta(days=30)).isoformat(timespec='seconds'),))
    c.commit()
    response=jsonify({'ok':True,'server_time':stamp})
    response.headers['Cache-Control']='no-store'
    return response

@app.route('/admin/course-submission-cost', methods=['POST'])
@admin_permission_required('manage_settings')
def set_course_submission_cost():
    try: cost=max(0,min(100000,int(request.form.get('cost','10'))))
    except ValueError: abort(400)
    c=get_db(); c.execute("INSERT INTO app_settings(key,value) VALUES('course_submission_cost',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(str(cost),))
    log_action('course_submission_cost_changed','settings',None,f'coût={cost} jetons'); c.commit()
    flash(f'Le coût de soumission d’un cours est maintenant de {cost} jetons.','success')
    return redirect(url_for('admin')+'#tarification')

@app.route('/teacher/token-requests', methods=['GET','POST'])
@roles_required('teacher')
def token_requests():
    c=get_db()
    if request.method=='POST':
        try: amount=int(request.form.get('requested_amount','0'))
        except ValueError: amount=0
        reason=request.form.get('reason','').strip()[:500]
        if not 1 <= amount <= 100000: flash('Indique un nombre de jetons entre 1 et 100 000.','danger')
        elif len(reason)<10: flash('Explique ta demande en au moins 10 caractères.','danger')
        elif c.execute("SELECT 1 FROM token_requests WHERE requester_id=? AND status='pending'",(g.user['id'],)).fetchone(): flash('Tu as déjà une demande en attente. Attends la décision du propriétaire.','warning')
        else:
            c.execute('BEGIN IMMEDIATE')
            if c.execute("SELECT 1 FROM token_requests WHERE requester_id=? AND status='pending'",(g.user['id'],)).fetchone():
                c.rollback(); flash('Tu as déjà une demande en attente. Attends la décision du propriétaire.','warning')
            else:
                try:
                    cur=c.execute('INSERT INTO token_requests(requester_id,requested_amount,reason,created_at) VALUES(?,?,?,?)',(g.user['id'],amount,reason,now()))
                    notify_owner_action(c,f'approval-token:{cur.lastrowid}','Demande de jetons à traiter',f"{g.user['display_name']} demande {amount} jeton(s).",url_for('admin')+'#jetons')
                    log_action('token_request_created','token_request',cur.lastrowid,f'montant demandé={amount}'); c.commit(); flash('Demande envoyée au propriétaire. Tu seras informé après sa décision.','success'); return redirect(url_for('token_requests'))
                except sqlite3.IntegrityError:
                    c.rollback(); flash('Une demande est déjà en attente.','warning')
    rows=c.execute('SELECT * FROM token_requests WHERE requester_id=? ORDER BY created_at DESC LIMIT 50',(g.user['id'],)).fetchall()
    setting=c.execute("SELECT value FROM app_settings WHERE key='course_submission_cost'").fetchone()
    submission_cost=int(setting['value']) if setting else 10
    return render_template('token_requests.html',requests=rows,submission_cost=submission_cost)

@app.route('/admin/token-requests/<int:request_id>/decision', methods=['POST'])
@admin_permission_required('manage_tokens')
def decide_token_request(request_id):
    c=get_db()
    try: grant=max(0,min(100000,int(request.form.get('granted_amount','0'))))
    except ValueError: abort(400)
    decision=request.form.get('decision','reject'); note=request.form.get('decision_note','').strip()[:300]
    c.execute('BEGIN IMMEDIATE')
    row=c.execute("SELECT * FROM token_requests WHERE id=? AND status='pending'",(request_id,)).fetchone()
    if not row:
        c.rollback(); flash('Cette demande a déjà été traitée.','warning'); return redirect(url_for('admin')+'#jetons')
    if decision=='approve':
        if grant<1: c.rollback(); flash('Pour approuver, attribue au moins un jeton.','danger'); return redirect(url_for('admin')+'#jetons')
        c.execute('UPDATE users SET token_balance=token_balance+? WHERE id=?',(grant,row['requester_id']))
        c.execute('INSERT INTO token_ledger(user_id,amount,reason,reference_type,reference_id,created_at) VALUES(?,?,?,?,?,?)',(row['requester_id'],grant,'owner_token_grant','token_request',request_id,now()))
        c.execute("UPDATE token_requests SET status='approved',reviewed_by=?,reviewed_at=?,granted_amount=?,decision_note=? WHERE id=?",(g.user['id'],now(),grant,note,request_id))
        log_action('token_request_approved','token_request',request_id,f'attribution={grant}')
        create_notification(c,row['requester_id'],'token_request_decision','Demande de jetons approuvée',f'{grant} jeton(s) ont été ajoutés à ton solde.',url_for('token_requests'),f'token-request-approved:{request_id}')
        flash(f'{grant} jeton(s) attribué(s).','success')
    elif decision=='reject':
        c.execute("UPDATE token_requests SET status='rejected',reviewed_by=?,reviewed_at=?,granted_amount=0,decision_note=? WHERE id=?",(g.user['id'],now(),note,request_id))
        log_action('token_request_rejected','token_request',request_id,note); create_notification(c,row['requester_id'],'token_request_decision','Demande de jetons refusée',note or 'Le propriétaire n’a pas accordé cette demande.',url_for('token_requests'),f'token-request-rejected:{request_id}')
        flash('Demande refusée.','info')
    else: c.rollback(); abort(400)
    c.commit(); return redirect(url_for('admin')+'#jetons')

@app.route('/admin/users/<int:user_id>/approve', methods=['POST'])
@roles_required('owner')
def approve_user(user_id):
    c=get_db(); u=c.execute('SELECT * FROM users WHERE id=?',(user_id,)).fetchone()
    if not u: abort(404)
    if u['status']!='pending': flash('Cette demande n’est plus en attente.','warning'); return redirect(url_for('admin'))
    if u['requested_role']=='admin' and g.user['role']!='owner':
        abort(403, 'Seul le propriétaire peut approuver la nomination d’un administrateur.')
    role=u['requested_role'] if u['requested_role'] in ('admin','teacher','learner') else 'learner'
    changed=c.execute("UPDATE users SET role=?,status='approved',approved_at=? WHERE id=? AND status='pending'",(role,now(),user_id))
    if changed.rowcount != 1:
        c.rollback(); flash('La demande a changé d’état. Recharge la liste avant de décider.','warning'); return redirect(url_for('admin'))
    create_notification(c,user_id,'account_approved','Compte validé','Ta demande de compte a été validée. Tu peux maintenant te connecter.',url_for('login'),f'account-approved:{user_id}')
    log_action('user_approved','user',user_id,f'role={role}'); c.commit(); flash('Compte approuvé.', 'success'); return redirect(url_for('admin'))

@app.route('/admin/users/<int:user_id>/reject', methods=['POST'])
@roles_required('owner')
def reject_user(user_id):
    c=get_db(); u=c.execute('SELECT * FROM users WHERE id=?',(user_id,)).fetchone()
    if not u or u['role']=='owner': abort(404)
    if u['requested_role']=='admin' and g.user['role']!='owner': abort(403, 'Seul le propriétaire peut décider d’une demande de rôle administrateur.')
    changed=c.execute("UPDATE users SET status='rejected' WHERE id=? AND status='pending'",(user_id,))
    if changed.rowcount != 1:
        c.rollback(); flash('Seule une demande en attente peut être refusée.','warning'); return redirect(url_for('admin'))
    create_notification(c,user_id,'account_rejected','Demande non validée','Ta demande de compte n’a pas été validée. Contacte le campus si tu souhaites comprendre cette décision.',url_for('track_registration'),f'account-rejected:{user_id}')
    log_action('user_rejected','user',user_id,''); c.commit(); flash('Demande refusée.', 'info'); return redirect(url_for('admin'))

@app.route('/admin/users/<int:user_id>/role', methods=['POST'])
@admin_permission_required('manage_users')
def change_role(user_id):
    role=request.form.get('role','learner')
    if role not in ('admin','teacher','learner'): abort(400)
    c=get_db(); u=c.execute('SELECT * FROM users WHERE id=?',(user_id,)).fetchone()
    if not u or u['role']=='owner': abort(403)
    if role=='admin' and g.user['role']!='owner': abort(403, 'Seul le propriétaire peut nommer un administrateur.')
    if u['role']=='admin' and g.user['role']!='owner': abort(403, 'Seul le propriétaire peut modifier le rôle d’un administrateur.')
    c.execute('UPDATE users SET role=? WHERE id=?',(role,user_id))
    if role!='admin':
        c.execute('DELETE FROM admin_permissions WHERE user_id=?',(user_id,)); c.execute('DELETE FROM admin_permission_profiles WHERE user_id=?',(user_id,))
    log_action('user_role_changed','user',user_id,role); c.commit(); flash('Rôle modifié.', 'success'); return redirect(url_for('admin'))

@app.route('/admin/users/<int:user_id>/suspend', methods=['POST'])
@admin_permission_required('manage_users')
def suspend_user(user_id):
    c=get_db(); u=c.execute('SELECT * FROM users WHERE id=?',(user_id,)).fetchone()
    if not u or u['role']=='owner': abort(403)
    if u['role']=='admin' and g.user['role']!='owner': abort(403, 'Seul le propriétaire peut suspendre un administrateur.')
    if u['status']=='suspended':
        c.execute("UPDATE users SET status='approved' WHERE id=?",(user_id,)); c.execute('DELETE FROM temporary_bans WHERE user_id=?',(user_id,)); note='suspension levée'
    else:
        try: hours=max(1,min(720,int(request.form.get('hours','24'))))
        except ValueError: abort(400)
        expires=(datetime.now(timezone.utc)+timedelta(hours=hours)).isoformat(timespec='seconds')
        c.execute("UPDATE users SET status='suspended' WHERE id=?",(user_id,)); c.execute('INSERT INTO temporary_bans(user_id,expires_at,reason,set_by,created_at) VALUES(?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET expires_at=excluded.expires_at,reason=excluded.reason,set_by=excluded.set_by,created_at=excluded.created_at',(user_id,expires,request.form.get('reason','Violation du règlement')[:300],g.user['id'],now())); note=f'suspension temporaire {hours}h'
    log_action('user_status_toggled','user',user_id,note); c.commit(); flash('Statut du compte mis à jour : '+note, 'success'); return redirect(url_for('admin'))

@app.route('/admin/courses/<int:course_id>/review', methods=['POST'])
@admin_permission_required('review_courses')
def review_course(course_id):
    action=request.form.get('decision'); c=get_db(); course=c.execute('SELECT * FROM courses WHERE id=?',(course_id,)).fetchone()
    if not course: abort(404)
    if course['status'] != 'pending_review':
        flash('Cette soumission n’est plus en attente. Recharge la page avant toute nouvelle décision.', 'warning')
        return redirect(url_for('admin')+'#soumissions')
    if action=='publish':
        if not c.execute('SELECT 1 FROM lessons WHERE course_id=?',(course_id,)).fetchone():
            flash('Impossible de publier sans leçon.', 'danger'); return redirect(url_for('admin')+'#soumissions')
        video=c.execute("SELECT * FROM shared_media_assets WHERE id=? AND context_type='course_video'",(course['preview_video_asset_id'],)).fetchone() if course['preview_video_asset_id'] else None
        if not video or video['status']=='rejected' or not (UPLOADS/video['stored_name']).is_file():
            flash('La vidéo de présentation doit être présente et ne pas avoir été refusée.', 'danger'); return redirect(url_for('admin')+'#soumissions')
        # Course review and certification of course-attached media are one operation.
        # This does not certify unrelated chat, group, or workspace uploads.
        media_ids={video['id']}
        for row in c.execute('SELECT asset_id FROM resources WHERE course_id=? AND asset_id IS NOT NULL',(course_id,)).fetchall():
            media_ids.add(row['asset_id'])
        for row in c.execute("SELECT id FROM shared_media_assets WHERE context_type='course_resource' AND context_id IN (SELECT id FROM resources WHERE course_id=?)",(course_id,)).fetchall():
            media_ids.add(row['id'])
        for asset_id in media_ids:
            asset=c.execute('SELECT * FROM shared_media_assets WHERE id=?',(asset_id,)).fetchone()
            if not asset or asset['status']=='rejected':
                c.rollback(); flash('Un média lié au cours a été refusé ou est introuvable. Corrige ce média avant de valider le cours.', 'danger'); return redirect(url_for('admin')+'#soumissions')
            if not (UPLOADS/asset['stored_name']).is_file():
                c.rollback(); flash(f'Le fichier « {asset["original_name"]} » est absent du stockage. Le cours n’a pas été publié.', 'danger'); return redirect(url_for('admin')+'#soumissions')
        stamp=now()
        for asset_id in media_ids:
            c.execute("UPDATE shared_media_assets SET status='certified',certification_label='Certifié lors de l’examen du cours',review_note='Examiné dans le cadre de la validation du cours.',reviewed_by=?,reviewed_at=? WHERE id=?",(g.user['id'],stamp,asset_id))
        c.execute("UPDATE courses SET status='published',published_at=?,reviewed_by=?,reviewed_at=?,updated_at=? WHERE id=? AND status='pending_review'",(stamp,g.user['id'],stamp,stamp,course_id))
        if c.execute('SELECT changes()').fetchone()[0] != 1:
            c.rollback(); flash('La soumission a changé d’état. Aucun changement n’a été conservé.', 'warning'); return redirect(url_for('admin')+'#soumissions')
        award_xp(course['teacher_id'],30,'course_published','course',course_id); award_profile_badge(course['teacher_id'],'course_author','Auteur de cours','A fait valider au moins un cours sur le campus.')
        create_notification(c,course['teacher_id'],'course_review_approved','Cours validé',f'Le cours « {course["title"]} » est publié. {len(media_ids)} média(s) attaché(s) ont été certifiés dans le même examen.',url_for('course_detail',course_id=course_id),f'course-review-approved:{course_id}')
        log_action('course_approved','course',course_id,course['title']+f'; médias certifiés={len(media_ids)}')
        flash(f'Cours publié. Examen et certification des {len(media_ids)} média(s) liés effectués ensemble. Le tuteur reçoit 30 XP.', 'success')
    elif action=='reject':
        stamp=now()
        c.execute("UPDATE courses SET status='rejected',reviewed_by=?,reviewed_at=?,updated_at=? WHERE id=? AND status='pending_review'",(g.user['id'],stamp,stamp,course_id))
        # Refund the latest unrefunded submission fee for this course, once only.
        fee=c.execute("SELECT id,user_id,amount,created_at FROM token_ledger WHERE reference_type='course' AND reference_id=? AND amount<0 AND reason LIKE 'course_submission_fee%' ORDER BY id DESC LIMIT 1",(course_id,)).fetchone()
        refunded=False
        if fee:
            later_refund=c.execute("SELECT 1 FROM token_ledger WHERE reference_type='course' AND reference_id=? AND user_id=? AND reason='course_submission_refund' AND id>? LIMIT 1",(course_id,fee['user_id'],fee['id'])).fetchone()
            if not later_refund:
                amount=abs(int(fee['amount']))
                if amount:
                    c.execute('UPDATE users SET token_balance=token_balance+? WHERE id=?',(amount,fee['user_id']))
                    c.execute('INSERT INTO token_ledger(user_id,amount,reason,reference_type,reference_id,created_at) VALUES(?,?,?,?,?,?)',(fee['user_id'],amount,'course_submission_refund','course',course_id,stamp))
                    record_platform_event(c,f'course-submission-refund:{fee["id"]}','course_submission_refund','course',course_id,fee['user_id'],tokens_delta=amount,description=f'Remboursement automatique des frais de soumission après refus du cours #{course_id}.')
                    refunded=True
        create_notification(c,course['teacher_id'],'course_review_rejected','Cours refusé',f'Le cours « {course["title"]} » a été refusé. '+('Les frais de soumission ont été remboursés automatiquement.' if refunded else 'Tu peux corriger le cours puis le soumettre à nouveau.'),url_for('my_courses'),f'course-review-rejected:{course_id}:{stamp}')
        log_action('course_rejected','course',course_id,course['title']+('; frais remboursés' if refunded else '; aucun frais à rembourser'))
        flash('Cours refusé. '+('Les frais de soumission ont été remboursés automatiquement.' if refunded else 'Le tuteur peut corriger le cours puis le resoumettre.'), 'success' if refunded else 'info')
    else: abort(400)
    c.commit(); return redirect(url_for('admin')+'#soumissions')

@app.route('/admin/enrollments', methods=['GET','POST'])
@admin_permission_required('manage_enrollments')
def admin_enrollments():
    c=get_db()
    if request.method=='POST':
        try: uid=int(request.form.get('user_id','0')); cid=int(request.form.get('course_id','0'))
        except ValueError: abort(400)
        if not c.execute("SELECT 1 FROM users WHERE id=? AND status='approved'",(uid,)).fetchone() or not c.execute("SELECT 1 FROM courses WHERE id=? AND status='published'",(cid,)).fetchone(): flash('Utilisateur ou cours invalide.', 'danger')
        else:
            c.execute('INSERT OR IGNORE INTO enrollments(user_id,course_id,source,granted_by,created_at) VALUES(?,?,?,?,?)',(uid,cid,'owner_grant',g.user['id'],now())); log_action('course_access_granted','course',cid,f'user={uid}'); c.commit(); flash('Accès au cours accordé.', 'success')
    users=c.execute("SELECT id,username,display_name FROM users WHERE status='approved' AND role='learner' ORDER BY display_name").fetchall()
    courses=c.execute("SELECT id,title,subject FROM courses WHERE status='published' ORDER BY title").fetchall()
    enrollments=c.execute('SELECT e.*,u.display_name,c.title AS course_title FROM enrollments e JOIN users u ON u.id=e.user_id JOIN courses c ON c.id=e.course_id ORDER BY e.created_at DESC LIMIT 200').fetchall()
    return render_template('enrollments.html',users=users,courses=courses,enrollments=enrollments)

@app.route('/admin/activity.csv')
@admin_permission_required('export_activity')
def export_activity():
    rows=get_db().execute('SELECT a.id,a.created_at,u.username,a.action,a.object_type,a.object_id,a.details,a.ip_address FROM activity_log a LEFT JOIN users u ON u.id=a.actor_id ORDER BY a.id DESC').fetchall()
    stream=io.StringIO(); w=csv.writer(stream); w.writerow(['id','created_at_utc','username','action','object_type','object_id','details','ip_address'])
    for r in rows: w.writerow(list(r))
    response=make_response('\ufeff'+stream.getvalue()); response.headers['Content-Type']='text/csv; charset=utf-8'; response.headers['Content-Disposition']='attachment; filename=campus_numerique_activity.csv'; return response

@app.route('/admin/backup', methods=['POST'])
@roles_required('owner')
@owner_step_up_required
def backup_database():
    source=get_db()
    stamp=datetime.now().strftime('%Y%m%d_%H%M%S')
    if using_postgres():
        # A portable JSON snapshot is used on PostgreSQL; SQLite's .backup API
        # is not available for a server database connection.
        filename=f'campus_numerique_backup_{stamp}.json'
        destination=DATA/filename
        table_rows=source.execute("SELECT table_name FROM information_schema.tables WHERE table_schema=current_schema() AND table_type='BASE TABLE' ORDER BY table_name").fetchall()
        snapshot={'format':'campus-numerique-postgresql-json-v1','generated_at':now(),'tables':{}}
        for table_row in table_rows:
            table_name=str(table_row['table_name'])
            if not re.fullmatch(r'[a-zA-Z_][a-zA-Z0-9_]*',table_name):
                continue
            rows=source.execute(f' SELECT * FROM "{table_name}"').fetchall()
            snapshot['tables'][table_name]=[dict(row) for row in rows]
        destination.write_text(json.dumps(snapshot,ensure_ascii=False,default=str,separators=(',',':')),encoding='utf-8')
    else:
        # SQLite backup API gives a consistent snapshot even if the application is open.
        filename=f'campus_numerique_backup_{stamp}.sqlite3'; destination=DATA/filename
        target=sqlite3.connect(destination)
        source.backup(target); target.close()
    log_action('database_backup_created','backup',None,filename); source.commit()
    return send_file(destination,as_attachment=True,download_name=filename)

def _storage_durability_status():
    # Do not expose actual filesystem paths in health responses or diagnostic details.
    declared=os.environ.get('VAGABOND_STORAGE_DURABLE','').strip().lower() in {'1','true','yes','on'}
    hosted=bool(os.environ.get('RENDER_SERVICE_ID')) or os.environ.get('RENDER','').strip().lower() in {'1','true','yes'}
    tmp_root=os.path.realpath('/tmp')
    temporary=False
    for path in (DATA,UPLOADS,PRIVATE_UPLOADS):
        try:
            resolved=os.path.realpath(str(path))
            if resolved==tmp_root or resolved.startswith(tmp_root+os.sep):
                temporary=True
                break
        except (OSError,TypeError):
            temporary=True
            break
    # A declaration must never override a path that is known to be ephemeral.
    if temporary:
        return {'durable':False,'state':'ephemeral_or_unverified','detail':'Le stockage des fichiers est temporaire. Sur Render Free, les fichiers placés dans /tmp peuvent disparaître lors d’un redéploiement ou d’un remplacement d’instance. Déplacer les copies, justificatifs, médias privés et sauvegardes vers un stockage durable avant exploitation réelle.'}
    if declared:
        return {'durable':True,'state':'declared_durable','detail':'La configuration déclare un stockage durable. Vérifie que base, médias, documents privés et sauvegardes sont effectivement persistants et restaurables.'}
    if hosted:
        return {'durable':False,'state':'unverified_hosted_storage','detail':'Le stockage hébergé n’a pas été déclaré persistant. Vérifie le type de disque, les sauvegardes et la procédure de restauration avant exploitation réelle.'}
    return {'durable':True,'state':'local_storage','detail':'Stockage local détecté ; une sauvegarde externe et un test de restauration restent nécessaires.'}


@app.route('/health')
def health():
    # Public, minimal health check: never disclose paths, user details or secrets.
    try:
        get_db().execute('SELECT 1').fetchone()
        storage=_storage_durability_status()
        return {'status':'ok','database':'postgresql' if using_postgres() else 'sqlite',
                'file_storage':storage['state'],
                'scheduled_maintenance_configured':len(os.environ.get('VAGABOND_CRON_SECRET','').strip())>=32},200
    except Exception as exc:
        app.logger.warning('Health check indisponible (%s)',type(exc).__name__)
        return {'status':'unavailable'},503


@app.route('/internal/maintenance',methods=['POST'])
def internal_maintenance():
    # Disabled by default; invoke with Authorization: Bearer <VAGABOND_CRON_SECRET>.
    if not _maintenance_request_authorized():
        abort(404)
    try:
        lifecycle=_process_due_tutor_sessions(500)
        cleanup=_run_chat_retention_cleanup(force=True)
        response=jsonify({'ok':True,'sessions_checked':lifecycle['checked'],
                          'sessions_transitioned':lifecycle['transitioned'],
                          'chat_cleanup_ran':cleanup is not None,'generated_at':now()})
        response.headers['Cache-Control']='no-store, private, max-age=0'
        return response,200
    except Exception as exc:
        try: get_db().rollback()
        except Exception: pass
        app.logger.warning('Maintenance planifiée échouée (%s)',type(exc).__name__)
        return jsonify({'ok':False,'error':'Maintenance temporairement indisponible.'}),503


def award_xp(user_id, amount, reason, ref_type, ref_id):
    c=get_db()
    try:
        c.execute('INSERT INTO xp_ledger(user_id,amount,reason,reference_type,reference_id,created_at) VALUES(?,?,?,?,?,?)',(user_id,amount,reason,ref_type,ref_id,now()))
        log_action('xp_awarded',ref_type,ref_id,f'user={user_id}; amount={amount}; reason={reason}')
        total=c.execute('SELECT COALESCE(SUM(amount),0) FROM xp_ledger WHERE user_id=?',(user_id,)).fetchone()[0]
        milestones=[(25,'first_steps','Premiers pas','A gagné au moins 25 XP.'),(100,'steady_learner','Apprenant régulier','A gagné au moins 100 XP.'),(500,'researcher','Chercheur','A gagné au moins 500 XP.'),(1000,'campus_expert','Expert du campus','A gagné au moins 1 000 XP.')]
        for threshold,code,label,description in milestones:
            if total>=threshold: award_profile_badge(user_id,code,label,description)
        return True
    except sqlite3.IntegrityError:
        return False

@app.route('/groups')
@login_required
def groups_page():
    c=get_db(); cutoff=(datetime.now(timezone.utc)-timedelta(days=30)).isoformat(timespec='seconds'); groups=c.execute("SELECT g.*,u.display_name AS owner_name,(SELECT COUNT(*) FROM group_members m WHERE m.group_id=g.id) AS member_count,(SELECT COUNT(*) FROM group_messages gm WHERE gm.group_id=g.id) AS message_count,(SELECT COUNT(*) FROM group_documents gd WHERE gd.group_id=g.id) AS document_count,((SELECT COUNT(*) FROM group_messages gm WHERE gm.group_id=g.id)+(SELECT COUNT(*) FROM group_documents gd WHERE gd.group_id=g.id)) AS activity_score,((SELECT COUNT(*) FROM group_messages gm WHERE gm.group_id=g.id AND gm.created_at>=?)+(SELECT COUNT(*) FROM group_documents gd WHERE gd.group_id=g.id AND gd.created_at>=?)) AS recent_activity FROM groups_table g JOIN users u ON u.id=g.owner_id WHERE g.status='approved' AND (g.owner_id=? OR EXISTS(SELECT 1 FROM group_members m WHERE m.group_id=g.id AND m.user_id=?) OR ?='owner') ORDER BY recent_activity DESC,activity_score DESC,g.name",(cutoff,cutoff,g.user['id'],g.user['id'],g.user['role'])).fetchall()
    pending=c.execute("SELECT * FROM group_requests WHERE requester_id=? ORDER BY id DESC",(g.user['id'],)).fetchall()
    return render_template('groups.html',groups=groups,pending=pending)

@app.route('/groups/request',methods=['POST'])
@login_required
def group_request():
    name=request.form.get('name','').strip()[:100]; desc=request.form.get('description','').strip()[:1000]
    if len(name)<3: flash('Le nom du groupe doit contenir au moins 3 caractères.','danger')
    else:
        c=get_db()
        if g.user['role']=='owner':
            cur=c.execute("INSERT INTO groups_table(name,description,owner_id,status,created_at) VALUES(?,?,?,'approved',?)",(name,desc,g.user['id'],now())); c.execute('INSERT OR IGNORE INTO group_members(group_id,user_id,added_at) VALUES(?,?,?)',(cur.lastrowid,g.user['id'],now())); log_action('group_created_by_owner','group',cur.lastrowid,name); c.commit(); flash('Groupe créé.','success')
        else:
            cur=c.execute('INSERT INTO group_requests(requester_id,name,description,created_at) VALUES(?,?,?,?)',(g.user['id'],name,desc,now())); notify_owner_action(c,f'approval-group:{cur.lastrowid}','Demande de groupe à examiner',f"{g.user['display_name']} propose le groupe « {name} ».",url_for('admin_group_requests')); log_action('group_requested','group_request',cur.lastrowid,name); c.commit(); flash('Demande de création envoyée au propriétaire.','success')
    return redirect(url_for('groups_page'))

@app.route('/groups/<int:group_id>')
@login_required
def group_detail(group_id):
    c=get_db(); group=c.execute("SELECT * FROM groups_table WHERE id=? AND status='approved'",(group_id,)).fetchone()
    if not group: abort(404)
    member=c.execute('SELECT 1 FROM group_members WHERE group_id=? AND user_id=?',(group_id,g.user['id'])).fetchone()
    if group['owner_id']!=g.user['id'] and not member and g.user['role'] not in ('owner','admin'): abort(403)
    active_sanctions=c.execute("SELECT * FROM group_sanctions WHERE group_id=? AND lifted_at='' AND (expires_at='' OR expires_at>?) ORDER BY id DESC",(group_id,now())).fetchall()
    members=c.execute('SELECT u.id,u.display_name,u.role,u.is_verified,EXISTS(SELECT 1 FROM user_profile_photos p WHERE p.user_id=u.id) AS has_profile_photo FROM group_members m JOIN users u ON u.id=m.user_id WHERE m.group_id=? ORDER BY u.display_name',(group_id,)).fetchall()
    docs=c.execute('SELECT d.*,u.display_name FROM group_documents d JOIN users u ON u.id=d.uploader_id WHERE d.group_id=? ORDER BY d.id DESC',(group_id,)).fetchall()
    messages=c.execute('SELECT gm.*,u.display_name,u.role AS sender_role,u.is_verified AS sender_verified,EXISTS(SELECT 1 FROM user_profile_photos p WHERE p.user_id=u.id) AS sender_has_photo,a.original_name AS attachment_name,a.mime_type AS attachment_mime,a.status AS attachment_status,a.certification_label AS attachment_certification_label FROM group_messages gm JOIN users u ON u.id=gm.sender_id LEFT JOIN shared_media_assets a ON a.id=gm.attachment_asset_id WHERE gm.group_id=? ORDER BY gm.id DESC LIMIT 150',(group_id,)).fetchall()[::-1]
    c.execute("UPDATE notifications SET read_at=? WHERE user_id=? AND read_at IS NULL AND target_url=?",(now(),g.user['id'],url_for('group_detail',group_id=group_id)))
    c.commit()
    return render_template('group_detail.html',group=group,members=members,docs=docs,messages=messages,active_sanctions=active_sanctions)

@app.route('/groups/<int:group_id>/discuss',methods=['POST'])
@login_required
def group_discuss(group_id):
    c=get_db(); group=c.execute("SELECT * FROM groups_table WHERE id=? AND status='approved'",(group_id,)).fetchone()
    if not group: abort(404)
    member=c.execute('SELECT 1 FROM group_members WHERE group_id=? AND user_id=?',(group_id,g.user['id'])).fetchone()
    if group['owner_id']!=g.user['id'] and not member and g.user['role'] not in ('owner','admin'): abort(403)
    active_suspension=c.execute("SELECT 1 FROM group_sanctions WHERE group_id=? AND sanction_type='suspension' AND lifted_at='' AND expires_at>? LIMIT 1",(group_id,now())).fetchone()
    if active_suspension and g.user['role']!='owner': abort(403, 'Les activités de ce groupe sont temporairement suspendues.')
    msg=request.form.get('message','').strip()[:2000]; media_upload=request.files.get('attachment'); has_media=bool(media_upload and media_upload.filename)
    if (not msg and not has_media) or len(msg)>2000:
        flash('Écris un message ou joins une photo/vidéo.','danger')
    else:
        display_msg=msg or 'Média partagé'
        cur=c.execute('INSERT INTO group_messages(group_id,sender_id,message,created_at) VALUES(?,?,?,?)',(group_id,g.user['id'],display_msg,now()))
        if has_media:
            try: asset_id=save_media_asset(c,media_upload,'group_message',cur.lastrowid,g.user['id'],'chat')
            except ValueError as exc:
                c.rollback(); flash(str(exc),'danger'); return redirect(url_for('group_detail',group_id=group_id))
            c.execute('UPDATE group_messages SET attachment_asset_id=? WHERE id=?',(asset_id,cur.lastrowid))
        url=url_for('group_detail',group_id=group_id)
        recipients=c.execute('SELECT user_id FROM group_members WHERE group_id=? AND user_id<>?',(group_id,g.user['id'])).fetchall()
        if group['owner_id']!=g.user['id'] and group['owner_id'] not in [r['user_id'] for r in recipients]:
            recipients=list(recipients)+[{'user_id':group['owner_id']}]
        for r in recipients:
            create_notification(c,r['user_id'],'group_message',f'Nouveau message dans {group["name"]}',f'{g.user["display_name"]} a écrit dans le groupe.',url,f'group-message:{cur.lastrowid}:{r["user_id"]}')
        log_action('group_message_sent','group_message',cur.lastrowid,f'group={group_id}; message body omitted'); c.commit()
    return redirect(url_for('group_detail',group_id=group_id))

@app.route('/groups/<int:group_id>/members',methods=['POST'])
@roles_required('owner','admin')
def group_add_member(group_id):
    try: uid=int(request.form.get('user_id','0'))
    except ValueError: abort(400)
    c=get_db(); group=c.execute("SELECT * FROM groups_table WHERE id=? AND status='approved'",(group_id,)).fetchone(); user=c.execute("SELECT id FROM users WHERE id=? AND status='approved'",(uid,)).fetchone()
    if not group or not user: abort(404)
    c.execute('INSERT OR IGNORE INTO group_members(group_id,user_id,added_at) VALUES(?,?,?)',(group_id,uid,now())); log_action('group_member_added','group',group_id,f'user={uid}'); c.commit(); flash('Membre ajouté.','success'); return redirect(url_for('group_detail',group_id=group_id))

@app.route('/groups/<int:group_id>/upload',methods=['POST'])
@login_required
def group_upload(group_id):
    c=get_db(); group=c.execute("SELECT * FROM groups_table WHERE id=? AND status='approved'",(group_id,)).fetchone()
    if not group: abort(404)
    member=c.execute('SELECT 1 FROM group_members WHERE group_id=? AND user_id=?',(group_id,g.user['id'])).fetchone()
    if group['owner_id']!=g.user['id'] and not member and g.user['role'] not in ('owner','admin'): abort(403)
    active_suspension=c.execute("SELECT 1 FROM group_sanctions WHERE group_id=? AND sanction_type='suspension' AND lifted_at='' AND expires_at>? LIMIT 1",(group_id,now())).fetchone()
    if active_suspension and g.user['role']!='owner': abort(403, 'Les activités de ce groupe sont temporairement suspendues.')
    file=request.files.get('file'); desc=request.form.get('description','').strip()[:500]
    if not file or not file.filename: flash('Choisis un document.','danger'); return redirect(url_for('group_detail',group_id=group_id))
    original=secure_filename(file.filename); ext=Path(original).suffix.lower()
    if ext not in ALLOWED_UPLOADS: flash('Type de fichier non autorisé.','danger'); return redirect(url_for('group_detail',group_id=group_id))
    stored=secrets.token_hex(16)+ext; file.save(UPLOADS/stored)
    cur=c.execute('INSERT INTO group_documents(group_id,uploader_id,original_name,stored_name,description,created_at) VALUES(?,?,?,?,?,?)',(group_id,g.user['id'],original,stored,desc,now()))
    asset_id=register_existing_media_asset(c,'group_document',cur.lastrowid,g.user['id'],original,stored)
    c.execute('UPDATE group_documents SET asset_id=? WHERE id=?',(asset_id,cur.lastrowid))
    notify_owner_action(c,f'group-file-review:{asset_id}','Fichier de groupe à vérifier',f'Un fichier (« {original} ») a été partagé dans un groupe.',url_for('owner_media_review'))
    log_action('group_document_uploaded','group_document',cur.lastrowid,original); c.commit(); flash('Document partagé avec le groupe. Le propriétaire pourra le vérifier après publication.','success'); return redirect(url_for('group_detail',group_id=group_id))

@app.route('/group-documents/<int:doc_id>')
@login_required
def group_download(doc_id):
    c=get_db(); row=c.execute('SELECT d.*,g.owner_id FROM group_documents d JOIN groups_table g ON g.id=d.group_id WHERE d.id=? AND g.status=\'approved\'',(doc_id,)).fetchone()
    if not row: abort(404)
    member=c.execute('SELECT 1 FROM group_members WHERE group_id=? AND user_id=?',(row['group_id'],g.user['id'])).fetchone()
    if row['owner_id']!=g.user['id'] and not member and g.user['role'] not in ('owner','admin'): abort(403)
    path=UPLOADS/row['stored_name']
    if not path.is_file(): abort(404)
    log_action('group_document_downloaded','group_document',doc_id,row['original_name']); c.commit()
    return send_file(path,as_attachment=True,download_name=row['original_name'])

@app.route('/community')
@login_required
def community():
    c=get_db(); messages=c.execute('SELECT m.*,u.display_name,u.role AS sender_role,u.is_verified AS sender_verified,EXISTS(SELECT 1 FROM user_profile_photos p WHERE p.user_id=u.id) AS sender_has_photo,a.original_name AS attachment_name,a.mime_type AS attachment_mime,a.status AS attachment_status,a.certification_label AS attachment_certification_label FROM community_messages m JOIN users u ON u.id=m.user_id LEFT JOIN shared_media_assets a ON a.id=m.attachment_asset_id ORDER BY m.id DESC LIMIT 100').fetchall()[::-1]; chat_open=c.execute("SELECT value FROM app_settings WHERE key='community_open'").fetchone(); chat_open=(chat_open['value']!='0') if chat_open else True
    users=c.execute("SELECT u.id,u.display_name,u.role,u.is_verified,EXISTS(SELECT 1 FROM user_profile_photos p WHERE p.user_id=u.id) AS has_profile_photo FROM users u WHERE u.status='approved' AND u.id<>? ORDER BY u.display_name",(g.user['id'],)).fetchall()
    pref=c.execute('SELECT * FROM notification_preferences WHERE user_id=?',(g.user['id'],)).fetchone()
    pending_media_count=0
    if g.user['role']=='owner':
        pending_media_count=int(c.execute("SELECT COUNT(*) FROM shared_media_assets WHERE status='pending'").fetchone()[0])
    c.execute("UPDATE notifications SET read_at=COALESCE(read_at,?) WHERE user_id=? AND kind='community_message' AND read_at IS NULL",(now(),g.user['id'])); c.commit()
    return render_template('community.html',messages=messages,users=users,chat_open=chat_open,notification_pref=pref,pending_media_count=pending_media_count,live_call_context_type='community',live_call_context_id=0,live_call_candidates=users[:200])

@app.route('/api/community/messages')
@login_required
def community_messages_api():
    try: after=max(0,int(request.args.get('after','0')))
    except ValueError: abort(400)
    rows=get_db().execute('SELECT m.id,m.user_id,m.message,m.created_at,m.attachment_asset_id,u.display_name,u.role AS sender_role,u.is_verified AS sender_verified,EXISTS(SELECT 1 FROM user_profile_photos p WHERE p.user_id=u.id) AS sender_has_photo,a.original_name AS attachment_name,a.mime_type AS attachment_mime,a.status AS attachment_status,a.certification_label AS attachment_certification_label FROM community_messages m JOIN users u ON u.id=m.user_id LEFT JOIN shared_media_assets a ON a.id=m.attachment_asset_id WHERE m.id>? ORDER BY m.id ASC LIMIT 100',(after,)).fetchall()
    return jsonify([dict(r) for r in rows])

@app.route('/owner/community/toggle',methods=['POST'])
@roles_required('owner')
def toggle_community():
    c=get_db(); row=c.execute("SELECT value FROM app_settings WHERE key='community_open'").fetchone(); new='0' if (row and row['value']!='0') else '1'
    c.execute("INSERT INTO app_settings(key,value) VALUES('community_open',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(new,)); log_action('community_chat_toggled','setting',None,'open='+new); c.commit(); flash('Chat général ouvert.' if new=='1' else 'Chat général fermé.', 'success'); return redirect(url_for('community'))

@app.route('/notifications/preferences',methods=['POST'])
@login_required
def notification_preferences_save():
    c=get_db(); values=[int(request.form.get(k)=='on') for k in ('browser_enabled','direct_enabled','community_enabled')]
    c.execute('INSERT INTO notification_preferences(user_id,browser_enabled,direct_enabled,community_enabled) VALUES(?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET browser_enabled=excluded.browser_enabled,direct_enabled=excluded.direct_enabled,community_enabled=excluded.community_enabled',(g.user['id'],*values)); c.commit(); flash('Préférences de notification enregistrées.','success'); return redirect(url_for('community'))

def flag_message_for_review(c, message_id, sender_id, message):
    # Heuristic alerts are advisory only; only the owner can decide whether to act.
    if not bot_setting_enabled(c,'bot_flag_suspicious_messages',True):
        return False
    patterns=(r'\bmenace\b',r'\bje vais te tuer\b',r'\badresse personnelle\b',r'\bmot de passe\b',r'https?://\S+.*https?://\S+')
    sender=c.execute('SELECT role FROM users WHERE id=?',(sender_id,)).fetchone()
    if not sender or sender['role']=='owner': return False
    if not any(re.search(pattern,message,re.I) for pattern in patterns): return False
    owner=c.execute("SELECT id FROM users WHERE role='owner' ORDER BY id LIMIT 1").fetchone()
    if not owner: return False
    c.execute("INSERT INTO moderation_reports(reporter_id,target_type,target_id,target_user_id,reason,created_at) VALUES(?,?,?,?,?,?)",(owner['id'],'community_message',message_id,sender_id,'Assistant de modération : signalement heuristique à vérifier manuellement.',now()))
    notify_owner_action(c,f'heuristic-community:{message_id}','Alerte de modération à examiner','Un message du chat général a été repéré par une règle heuristique. Vérifie manuellement le contexte.',url_for('owner_reports'))
    log_action('moderation_assistant_flagged','community_message',message_id,'Alerte non automatique; décision réservée au propriétaire')
    return True

@app.route('/community/send',methods=['POST'])
@login_required
def community_send():
    wants_json=request.accept_mimetypes.best=='application/json' or request.headers.get('X-Requested-With')=='XMLHttpRequest'
    state=get_db().execute("SELECT value FROM app_settings WHERE key='community_open'").fetchone()
    if state and state['value']=='0' and g.user['role']!='owner':
        if wants_json: return jsonify({'ok':False,'error':'Le chat général est temporairement fermé.'}),403
        abort(403)
    msg=request.form.get('message','').strip()[:2000]; media_upload=request.files.get('attachment'); has_media=bool(media_upload and media_upload.filename)
    if (not msg and not has_media) or len(msg)>2000:
        if wants_json: return jsonify({'ok':False,'error':'Écris un message ou joins une photo/vidéo.'}),400
        flash('Écris un message ou joins une photo/vidéo.','danger')
    else:
        c=get_db(); display_msg=msg or 'Média partagé'; cur=c.execute('INSERT INTO community_messages(user_id,message,created_at) VALUES(?,?,?)',(g.user['id'],display_msg,now()))
        asset_id=None
        if has_media:
            try: asset_id=save_media_asset(c,media_upload,'community_message',cur.lastrowid,g.user['id'],'chat')
            except ValueError as exc:
                c.rollback()
                if wants_json: return jsonify({'ok':False,'error':str(exc)}),400
                flash(str(exc),'danger'); return redirect(url_for('community'))
            c.execute('UPDATE community_messages SET attachment_asset_id=? WHERE id=?',(asset_id,cur.lastrowid))
            saved_asset=c.execute('SELECT status,original_name FROM shared_media_assets WHERE id=?',(asset_id,)).fetchone()
            if saved_asset and saved_asset['status']=='pending' and bot_setting_enabled(c,'bot_prioritize_media',True):
                notify_owner_action(c,f'community-media-review:{asset_id}','Média du chat général à vérifier',f'{g.user["display_name"]} a partagé « {saved_asset["original_name"]} ». Le média attend une décision dans la file de certification.',url_for('owner_media_review')+f'#media-{asset_id}')
        flag_message_for_review(c,cur.lastrowid,g.user['id'],msg)
        recipients=c.execute("SELECT u.id FROM users u LEFT JOIN notification_preferences p ON p.user_id=u.id WHERE u.status='approved' AND u.id<>? AND COALESCE(p.community_enabled,1)=1",(g.user['id'],)).fetchall()
        for recipient in recipients:
            create_notification(c,recipient['id'],'community_message',f'Nouveau message de {g.user["display_name"]}',msg[:180],url_for('community'),f'community-message:{cur.lastrowid}:{recipient["id"]}')
        log_action('community_message_sent','message',cur.lastrowid,'message text omitted from audit log'); c.commit()
        if wants_json:
            asset=_asset_dict(c,asset_id)
            sender_meta=c.execute('SELECT is_verified,EXISTS(SELECT 1 FROM user_profile_photos p WHERE p.user_id=users.id) AS sender_has_photo FROM users WHERE id=?',(g.user['id'],)).fetchone()
            payload={'id':cur.lastrowid,'user_id':g.user['id'],'message':display_msg,'created_at':now(),'display_name':g.user['display_name'],'sender_role':g.user['role'],'sender_verified':bool(sender_meta['is_verified']),'sender_has_photo':bool(sender_meta['sender_has_photo']),'attachment_asset_id':asset_id}
            if asset: payload.update({'attachment_name':asset['original_name'],'attachment_mime':asset['mime_type'],'attachment_status':asset['status'],'attachment_certification_label':asset['certification_label']})
            return jsonify({'ok':True,'message':payload}),201
    return redirect(url_for('community'))

def flag_direct_message_for_review(c, message_id, sender_id, message):
    patterns=(r'\bmenace\b',r'\bje vais te tuer\b',r'\badresse personnelle\b',r'\bmot de passe\b',r'https?://\S+.*https?://\S+')
    sender=c.execute('SELECT role FROM users WHERE id=?',(sender_id,)).fetchone()
    if not sender or sender['role']=='owner': return False
    if not any(re.search(pattern,message,re.I) for pattern in patterns): return False
    owner=c.execute("SELECT id FROM users WHERE role='owner' ORDER BY id LIMIT 1").fetchone()
    if not owner: return False
    c.execute("INSERT INTO moderation_reports(reporter_id,target_type,target_id,target_user_id,reason,created_at) VALUES(?,?,?,?,?,?)",(owner['id'],'direct_message',message_id,sender_id,'Assistant de modération : message privé signalé pour examen manuel.',now()))
    notify_owner_action(c,f'heuristic-direct:{message_id}','Alerte de modération privée','Un message privé a été repéré par une règle heuristique. Vérifie manuellement le contexte.',url_for('owner_reports'))
    log_action('moderation_assistant_flagged','direct_message',message_id,'Alerte non automatique; décision réservée au propriétaire')
    return True

@app.route('/api/direct-messages/<int:user_id>')
@login_required
def direct_messages_api(user_id):
    if user_id==g.user['id']: abort(400)
    c=get_db(); target=c.execute("SELECT id FROM users WHERE id=? AND status='approved'",(user_id,)).fetchone()
    if not target: abort(404)
    try: after=max(0,int(request.args.get('after','0')))
    except ValueError: abort(400)
    rows=c.execute('''SELECT d.id,d.sender_id,d.recipient_id,d.message,d.created_at,d.attachment_asset_id,u.display_name,u.role AS sender_role,u.is_verified AS sender_verified,EXISTS(SELECT 1 FROM user_profile_photos p WHERE p.user_id=u.id) AS sender_has_photo,a.original_name AS attachment_name,a.mime_type AS attachment_mime,a.status AS attachment_status,a.certification_label AS attachment_certification_label FROM direct_messages d JOIN users u ON u.id=d.sender_id LEFT JOIN shared_media_assets a ON a.id=d.attachment_asset_id
      WHERE d.id>? AND ((d.sender_id=? AND d.recipient_id=?) OR (d.sender_id=? AND d.recipient_id=?)) ORDER BY d.id ASC LIMIT 100''',(after,g.user['id'],user_id,user_id,g.user['id'])).fetchall()
    c.execute('UPDATE direct_messages SET read_at=COALESCE(read_at,?) WHERE sender_id=? AND recipient_id=? AND read_at IS NULL',(now(),user_id,g.user['id']))
    c.execute("UPDATE notifications SET read_at=COALESCE(read_at,?) WHERE user_id=? AND kind='direct_message' AND target_url=?",(now(),g.user['id'],url_for('direct_chat',user_id=user_id)))
    c.commit(); return jsonify([dict(r) for r in rows])

@app.route('/community/dm/report/<int:message_id>',methods=['POST'])
@login_required
def report_direct_message(message_id):
    c=get_db(); msg=c.execute('SELECT d.id,d.sender_id,d.recipient_id,u.role AS sender_role FROM direct_messages d JOIN users u ON u.id=d.sender_id WHERE d.id=?',(message_id,)).fetchone()
    if not msg or g.user['id'] not in (msg['sender_id'],msg['recipient_id']): abort(404)
    if msg['sender_role']=='owner': flash('Les signalements contre le compte propriétaire sont désactivés sur ce campus.','warning'); return redirect(url_for('direct_chat',user_id=msg['sender_id']))
    if msg['sender_id']==g.user['id']: flash('Tu ne peux pas signaler ton propre message.','warning'); return redirect(url_for('direct_chat',user_id=msg['recipient_id']))
    reason=request.form.get('reason','Contenu à examiner').strip()[:500] or 'Contenu à examiner'
    exists=c.execute("SELECT 1 FROM moderation_reports WHERE reporter_id=? AND target_type='direct_message' AND target_id=? AND status='pending'",(g.user['id'],message_id)).fetchone()
    if not exists:
        c.execute("INSERT INTO moderation_reports(reporter_id,target_type,target_id,target_user_id,reason,created_at) VALUES(?,?,?,?,?,?)",(g.user['id'],'direct_message',message_id,msg['sender_id'],reason,now()))
        notify_owner_action(c,f'approval-report-dm:{message_id}:{g.user['id']}','Nouveau signalement de message privé',f"Signalement transmis par {g.user['display_name']} : {reason[:160]}",url_for('owner_reports'))
    log_action('direct_message_reported','direct_message',message_id,'signalement reçu'); c.commit(); flash('Signalement privé transmis au propriétaire pour examen.','success'); return redirect(url_for('direct_chat',user_id=msg['sender_id']))

@app.route('/community/dm/<int:user_id>',methods=['GET','POST'])
@login_required
def direct_chat(user_id):
    if user_id==g.user['id']: abort(400)
    c=get_db(); target=c.execute("SELECT u.id,u.display_name,u.role,u.is_verified,EXISTS(SELECT 1 FROM user_profile_photos p WHERE p.user_id=u.id) AS has_profile_photo FROM users u WHERE u.id=? AND u.status='approved'",(user_id,)).fetchone()
    if not target: abort(404)
    if request.method=='POST':
        wants_json=request.accept_mimetypes.best=='application/json' or request.headers.get('X-Requested-With')=='XMLHttpRequest'
        msg=request.form.get('message','').strip()[:2000]; media_upload=request.files.get('attachment'); has_media=bool(media_upload and media_upload.filename)
        if (not msg and not has_media) or len(msg)>2000:
            if wants_json: return jsonify({'ok':False,'error':'Écris un message ou joins une photo/vidéo.'}),400
            flash('Écris un message ou joins une photo/vidéo.','danger')
        else:
            display_msg=msg or 'Média partagé'
            cur=c.execute('INSERT INTO direct_messages(sender_id,recipient_id,message,created_at) VALUES(?,?,?,?)',(g.user['id'],user_id,display_msg,now()))
            asset_id=None
            if has_media:
                try: asset_id=save_media_asset(c,media_upload,'direct_message',cur.lastrowid,g.user['id'],'chat')
                except ValueError as exc:
                    c.rollback()
                    if wants_json: return jsonify({'ok':False,'error':str(exc)}),400
                    flash(str(exc),'danger'); return redirect(url_for('direct_chat',user_id=user_id))
                c.execute('UPDATE direct_messages SET attachment_asset_id=? WHERE id=?',(asset_id,cur.lastrowid))
            flag_direct_message_for_review(c,cur.lastrowid,g.user['id'],msg)
            pref=c.execute('SELECT direct_enabled FROM notification_preferences WHERE user_id=?',(user_id,)).fetchone()
            if not pref or pref['direct_enabled']:
                create_notification(c,user_id,'direct_message',f'Nouveau message de {g.user["display_name"]}',msg[:180],url_for('direct_chat',user_id=g.user['id']),f'direct-message:{cur.lastrowid}:{user_id}')
            log_action('direct_message_sent','direct_message',cur.lastrowid,f'to={user_id}; content omitted'); c.commit()
            if wants_json:
                asset=_asset_dict(c,asset_id)
                sender_meta=c.execute('SELECT is_verified,EXISTS(SELECT 1 FROM user_profile_photos p WHERE p.user_id=users.id) AS has_profile_photo FROM users WHERE id=?',(g.user['id'],)).fetchone()
                payload={'id':cur.lastrowid,'sender_id':g.user['id'],'recipient_id':user_id,'message':display_msg,'created_at':now(),'display_name':g.user['display_name'],'sender_role':g.user['role'],'sender_verified':bool(sender_meta['is_verified']) if sender_meta else False,'sender_has_photo':bool(sender_meta['has_profile_photo']) if sender_meta else False,'attachment_asset_id':asset_id}
                if asset: payload.update({'attachment_name':asset['original_name'],'attachment_mime':asset['mime_type'],'attachment_status':asset['status'],'attachment_certification_label':asset['certification_label']})
                return jsonify({'ok':True,'message':payload}),201
        return redirect(url_for('direct_chat',user_id=user_id))
    c.execute('UPDATE direct_messages SET read_at=? WHERE sender_id=? AND recipient_id=? AND read_at IS NULL',(now(),user_id,g.user['id']))
    c.execute("UPDATE notifications SET read_at=COALESCE(read_at,?) WHERE user_id=? AND kind='direct_message' AND target_url=?",(now(),g.user['id'],url_for('direct_chat',user_id=user_id)))
    messages=c.execute('SELECT d.*,u.role AS sender_role,u.is_verified AS sender_verified,EXISTS(SELECT 1 FROM user_profile_photos p WHERE p.user_id=u.id) AS sender_has_photo,a.original_name AS attachment_name,a.mime_type AS attachment_mime,a.status AS attachment_status,a.certification_label AS attachment_certification_label FROM direct_messages d JOIN users u ON u.id=d.sender_id LEFT JOIN shared_media_assets a ON a.id=d.attachment_asset_id WHERE (d.sender_id=? AND d.recipient_id=?) OR (d.sender_id=? AND d.recipient_id=?) ORDER BY d.id LIMIT 300',(g.user['id'],user_id,user_id,g.user['id'])).fetchall(); c.commit()
    return render_template('direct_chat.html',target=target,messages=messages,live_call_context_type='direct',live_call_context_id=target['id'],live_call_candidates=[target])

@app.route('/messages')
@login_required
def inbox():
    c=get_db(); uid=g.user['id']
    rows=c.execute('''SELECT * FROM (
      SELECT u.id AS user_id,u.display_name,u.role,
      (SELECT message FROM direct_messages d WHERE (d.sender_id=? AND d.recipient_id=u.id) OR (d.sender_id=u.id AND d.recipient_id=?) ORDER BY d.id DESC LIMIT 1) AS last_message,
      (SELECT created_at FROM direct_messages d WHERE (d.sender_id=? AND d.recipient_id=u.id) OR (d.sender_id=u.id AND d.recipient_id=?) ORDER BY d.id DESC LIMIT 1) AS last_at,
      (SELECT COUNT(*) FROM direct_messages d WHERE d.sender_id=u.id AND d.recipient_id=? AND d.read_at IS NULL) AS unread
      FROM users u WHERE u.status='approved' AND u.id<>? AND EXISTS(SELECT 1 FROM direct_messages d WHERE (d.sender_id=? AND d.recipient_id=u.id) OR (d.sender_id=u.id AND d.recipient_id=?))
      ) AS direct_conversations
      ORDER BY COALESCE(last_at,'') DESC''',(uid,uid,uid,uid,uid,uid,uid,uid)).fetchall()
    group_rows=c.execute('''SELECT * FROM (
      SELECT g.id,g.name,g.description,
      (SELECT message FROM group_messages gm WHERE gm.group_id=g.id ORDER BY gm.id DESC LIMIT 1) AS last_message,
      (SELECT created_at FROM group_messages gm WHERE gm.group_id=g.id ORDER BY gm.id DESC LIMIT 1) AS last_at
      FROM groups_table g WHERE g.status='approved' AND (g.owner_id=? OR EXISTS(SELECT 1 FROM group_members m WHERE m.group_id=g.id AND m.user_id=?))
      ) AS group_conversations
      ORDER BY COALESCE(last_at,'') DESC,name''',(uid,uid)).fetchall()
    contact_query=request.args.get('q','').strip()[:80]
    search_query=contact_query.lstrip('@').strip()
    contacts=[]
    if search_query:
        escaped=search_query.replace('!','!!').replace('%','!%').replace('_','!_')
        pattern='%'+escaped+'%'
        contacts=c.execute("SELECT id,username,display_name,role FROM users WHERE status='approved' AND id<>? AND (display_name LIKE ? ESCAPE '!' COLLATE NOCASE OR username LIKE ? ESCAPE '!' COLLATE NOCASE) ORDER BY display_name LIMIT 50",(uid,pattern,pattern)).fetchall()
    return render_template('inbox.html',conversations=rows,group_conversations=group_rows,contacts=contacts,contact_query=contact_query)

@app.route('/api/unread-counts')
@login_required
def unread_counts():
    c=get_db(); uid=g.user['id']
    notifications=c.execute('SELECT COUNT(*) FROM notifications WHERE user_id=? AND read_at IS NULL',(uid,)).fetchone()[0]
    direct_unread=c.execute('SELECT COUNT(*) FROM direct_messages WHERE recipient_id=? AND read_at IS NULL',(uid,)).fetchone()[0]
    community_unread=c.execute("SELECT COUNT(*) FROM notifications WHERE user_id=? AND kind='community_message' AND read_at IS NULL",(uid,)).fetchone()[0]
    messages=direct_unread+community_unread
    latest=c.execute('SELECT id,kind,title,body,target_url,event_key FROM notifications WHERE user_id=? ORDER BY id DESC LIMIT 1',(uid,)).fetchone()
    events=[]
    # The client establishes a baseline on first load, then asks for every new event.
    # A bounded ascending batch prevents missed notifications while limiting response size.
    if 'after_id' in request.args:
        try:
            after_id=max(0,int(request.args.get('after_id','0')))
        except (TypeError,ValueError):
            after_id=0
        events=[dict(row) for row in c.execute(
            'SELECT id,kind,title,body,target_url,event_key,created_at FROM notifications WHERE user_id=? AND id>? ORDER BY id ASC LIMIT 20',
            (uid,after_id)).fetchall()]
    pref=c.execute('SELECT browser_enabled FROM notification_preferences WHERE user_id=?',(uid,)).fetchone()
    return {'notifications':notifications,'messages':messages,'latest':dict(latest) if latest else None,
            'events':events,'browser_enabled':bool(pref['browser_enabled']) if pref else True}

@app.route('/sw.js')
def service_worker():
    response=send_file(BASE/'static'/'sw.js', mimetype='application/javascript')
    response.headers['Service-Worker-Allowed'] = '/'
    response.headers['Cache-Control'] = 'no-cache'
    return response


@app.route('/api/push/public-key')
@login_required
def push_public_key():
    public_key = os.environ.get('VAGABOND_VAPID_PUBLIC_KEY', '').strip()
    missing = []
    if not public_key:
        missing.append('VAGABOND_VAPID_PUBLIC_KEY')
    if not _vapid_private_key():
        missing.append('VAGABOND_VAPID_PRIVATE_KEY_B64')
    subject = os.environ.get('VAGABOND_VAPID_EMAIL', '').strip()
    subject_email = subject[7:] if subject.lower().startswith('mailto:') else subject
    valid_subject = bool(subject.startswith('https://') or re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', subject_email))
    if not valid_subject:
        missing.append('VAGABOND_VAPID_EMAIL (adresse e-mail valide)')
    ready = not missing
    return jsonify({'enabled': ready, 'publicKey': public_key if ready else '', 'missing': missing})


@app.route('/api/push/subscribe', methods=['POST'])
@login_required
def push_subscribe():
    data=request.get_json(silent=True) or {}
    subscription=data.get('subscription') if isinstance(data.get('subscription'),dict) else data
    endpoint=subscription.get('endpoint','') if isinstance(subscription,dict) else ''
    keys=subscription.get('keys',{}) if isinstance(subscription,dict) else {}
    valid_push_hosts=('fcm.googleapis.com','push.services.mozilla.com','web.push.apple.com','push.services.opera.com')
    try:
        parsed_endpoint=urlparse(endpoint) if isinstance(endpoint,str) else None
        host=(parsed_endpoint.hostname or '').lower().rstrip('.') if parsed_endpoint else ''
        allowed_host=(host in valid_push_hosts or host.endswith('.push.services.mozilla.com') or host.endswith('.notify.windows.com'))
        valid_endpoint=bool(parsed_endpoint and parsed_endpoint.scheme=='https' and host and allowed_host and not parsed_endpoint.username and not parsed_endpoint.password and parsed_endpoint.port in (None,443))
    except ValueError:
        valid_endpoint=False
    if not valid_endpoint or len(endpoint)>4096:
        return jsonify({'ok':False,'error':'Le navigateur a fourni une adresse de notification non reconnue.'}),400
    if not isinstance(keys,dict) or not keys.get('p256dh') or not keys.get('auth'):
        return jsonify({'ok':False,'error':'Les clés de notifications du navigateur sont incomplètes.'}),400
    c=get_db(); stamp=now()
    c.execute('''INSERT INTO push_subscriptions(user_id,endpoint,subscription_json,created_at,last_seen_at) VALUES(?,?,?,?,?)
      ON CONFLICT(endpoint) DO UPDATE SET user_id=excluded.user_id,subscription_json=excluded.subscription_json,last_seen_at=excluded.last_seen_at''',
      (g.user['id'],endpoint,json.dumps(subscription,separators=(',',':')),stamp,stamp))
    c.commit()
    return jsonify({'ok':True,'message':'Notifications hors application activées sur cet appareil.'})


@app.route('/api/push/unsubscribe', methods=['POST'])
@login_required
def push_unsubscribe():
    data=request.get_json(silent=True) or {}; endpoint=data.get('endpoint','')
    if not isinstance(endpoint,str) or not endpoint.startswith('https://'):
        return jsonify({'ok':False,'error':'Abonnement invalide.'}),400
    c=get_db(); c.execute('DELETE FROM push_subscriptions WHERE user_id=? AND endpoint=?',(g.user['id'],endpoint)); c.commit()
    return jsonify({'ok':True,'message':'Notifications hors application désactivées sur cet appareil.'})


@app.route('/notifications')
@login_required
def notifications_page():
    c=get_db(); rows=c.execute('SELECT * FROM notifications WHERE user_id=? ORDER BY id DESC LIMIT 100',(g.user['id'],)).fetchall()
    return render_template('notifications.html',notifications=rows)

@app.route('/notifications/<int:notification_id>/open',methods=['POST'])
@login_required
def open_notification(notification_id):
    c=get_db(); row=c.execute('SELECT * FROM notifications WHERE id=? AND user_id=?',(notification_id,g.user['id'])).fetchone()
    if not row: abort(404)
    c.execute('UPDATE notifications SET read_at=COALESCE(read_at,?) WHERE id=?',(now(),notification_id)); c.commit()
    # Only local relative paths are stored; reject external or protocol-relative targets.
    target=row['target_url']
    if not target.startswith('/') or target.startswith('//'): target=url_for('notifications_page')
    return redirect(target)

@app.route('/notifications/read-all',methods=['POST'])
@login_required
def mark_all_notifications_read():
    c=get_db(); c.execute('UPDATE notifications SET read_at=? WHERE user_id=? AND read_at IS NULL',(now(),g.user['id'])); c.commit()
    flash('Toutes les notifications ont été marquées comme lues.','success'); return redirect(url_for('notifications_page'))

@app.route('/community/moderation')
@admin_permission_required('moderate_community')
def community_moderation():
    c=get_db()
    global_messages=c.execute('SELECT m.*,u.display_name FROM community_messages m JOIN users u ON u.id=m.user_id ORDER BY m.id DESC LIMIT 200').fetchall()
    if g.user['role']=='owner':
        # Full review remains an owner-only capability; the owner is explicitly told when this view is opened.
        private_messages=c.execute('SELECT m.*,s.display_name AS sender_name,r.display_name AS recipient_name FROM direct_messages m JOIN users s ON s.id=m.sender_id JOIN users r ON r.id=m.recipient_id ORDER BY m.id DESC LIMIT 200').fetchall()
        audit_note='Propriétaire a consulté la messagerie complète; accès annoncé dans la politique de confidentialité'
    else:
        # Delegated moderators may inspect only privately reported messages, not every private conversation.
        private_messages=c.execute('''SELECT DISTINCT m.*,s.display_name AS sender_name,r.display_name AS recipient_name
          FROM direct_messages m JOIN users s ON s.id=m.sender_id JOIN users r ON r.id=m.recipient_id
          JOIN moderation_reports mr ON mr.target_type='direct_message' AND mr.target_id=m.id
          WHERE mr.status='pending' ORDER BY m.id DESC LIMIT 200''').fetchall()
        audit_note='Administrateur autorisé a consulté uniquement les messages privés signalés'
    log_action('private_messages_moderation_viewed','moderation',None,audit_note); c.commit()
    return render_template('community_moderation.html',global_messages=global_messages,private_messages=private_messages,is_owner_moderator=(g.user['role']=='owner'))

@app.route('/shared-media/<int:asset_id>')
@login_required
def chat_media_view(asset_id):
    c=get_db(); asset=c.execute('SELECT * FROM shared_media_assets WHERE id=?',(asset_id,)).fetchone()
    if not asset: abort(404)
    typ=asset['context_type']; ctx=asset['context_id']; uid=g.user['id']; role=g.user['role']; allowed=role in ('owner','admin') or asset['uploader_id']==uid
    if typ=='direct_message':
        row=c.execute('SELECT sender_id,recipient_id FROM direct_messages WHERE id=?',(ctx,)).fetchone(); allowed=allowed or bool(row and uid in (row['sender_id'],row['recipient_id']))
    elif typ=='community_message': allowed=allowed or bool(c.execute("SELECT 1 FROM users WHERE id=? AND status='approved'",(uid,)).fetchone())
    elif typ=='group_message':
        row=c.execute("SELECT g.owner_id,g.id FROM group_messages m JOIN groups_table g ON g.id=m.group_id WHERE m.id=? AND g.status='approved'",(ctx,)).fetchone()
        member=c.execute('SELECT 1 FROM group_members WHERE group_id=? AND user_id=?',(row['id'],uid)).fetchone() if row else None
        allowed=allowed or bool(row and (row['owner_id']==uid or member))
    elif typ=='workspace_message':
        row=c.execute('SELECT w.id,w.tutor_id,w.status FROM tutor_workspace_messages m JOIN tutor_workspaces w ON w.id=m.workspace_id WHERE m.id=?',(ctx,)).fetchone()
        member=_workspace_member(c,row['id'],uid) if row and row['status']=='active' else None
        allowed=allowed or bool(row and row['status']=='active' and (row['tutor_id']==uid or (member and member['status']!='left' and row['id'] in session.get('vc_workspace_verified',[]))))
    elif typ=='course_video':
        row=c.execute('SELECT * FROM courses WHERE id=?',(ctx,)).fetchone()
        allowed=allowed or bool(row and ((row['status']=='published' and not row['is_hidden']) or row['teacher_id']==uid))
    elif typ=='course_resource':
        row=c.execute('SELECT r.*,co.teacher_id,co.status AS course_status,co.access_type,co.id AS course_id FROM resources r JOIN courses co ON co.id=r.course_id WHERE r.id=?',(ctx,)).fetchone()
        allowed=allowed or bool(row and (row['teacher_id']==uid or (row['course_status']=='published' and can_access_course(dict(row)))))
    elif typ=='group_document':
        row=c.execute('SELECT g.id,g.owner_id,g.status FROM group_documents d JOIN groups_table g ON g.id=d.group_id WHERE d.id=?',(ctx,)).fetchone()
        member=c.execute('SELECT 1 FROM group_members WHERE group_id=? AND user_id=?',(row['id'],uid)).fetchone() if row else None
        allowed=allowed or bool(row and row['status']=='approved' and (row['owner_id']==uid or member))
    elif typ=='workspace_file':
        row=c.execute('SELECT w.id,w.tutor_id,w.status FROM tutor_workspace_files f JOIN tutor_workspaces w ON w.id=f.workspace_id WHERE f.id=?',(ctx,)).fetchone()
        member=_workspace_member(c,row['id'],uid) if row and row['status']=='active' else None
        allowed=allowed or bool(row and row['status']=='active' and (row['tutor_id']==uid or (member and member['status']!='left' and row['id'] in session.get('vc_workspace_verified',[]))))
    if not allowed or (asset['status']=='rejected' and role!='owner' and asset['uploader_id']!=uid): abort(404)
    path=UPLOADS/asset['stored_name']
    if not path.is_file(): abort(404)
    # Browser media is protected by the authenticated session cookie and participant checks.
    # download=1 switches from inline preview to attachment.
    as_download = request.args.get('download') == '1'
    response=send_file(path,as_attachment=as_download,download_name=asset['original_name'],mimetype=asset['mime_type'],conditional=True, max_age=0)
    response.headers['X-Content-Type-Options']='nosniff'
    response.headers['Cache-Control']='private, no-store, max-age=0'
    response.headers.setdefault('Accept-Ranges','bytes')
    return response

@app.route('/owner/bot-settings', methods=['GET','POST'])
@roles_required('owner')
def owner_bot_settings():
    c=get_db()
    checkbox_defaults={
      'bot_owner_notifications':'1',
      'bot_prioritize_media':'1',
      'bot_flag_suspicious_messages':'1',
      'bot_notify_uploaders':'1',
      'bot_auto_certify_community_media':'0',
      'chat_media_cleanup_enabled':'1',
      'chat_text_cleanup_enabled':'1',
    }
    if request.method=='POST':
        try:
            text_days=int(request.form.get('chat_message_retention_days','30'))
            media_minutes=int(request.form.get('chat_media_retention_minutes','15'))
            presence_percent=int(request.form.get('tutor_session_presence_min_percent','30'))
        except (TypeError,ValueError):
            flash('Les durées et le seuil de présence doivent être des nombres entiers. Aucun paramètre n’a été modifié.','danger')
            return redirect(url_for('owner_bot_settings'))
        if not 1 <= text_days <= 3650 or not 1 <= media_minutes <= 43200 or not 0 <= presence_percent <= 100:
            flash('Paramètre invalide : les messages doivent être conservés de 1 à 3650 jours, les médias de 1 à 43200 minutes et le seuil de présence de 0 à 100 %. Aucun paramètre n’a été modifié.','danger')
            return redirect(url_for('owner_bot_settings'))
        for key in checkbox_defaults:
            set_setting(c,key,'1' if request.form.get(key)=='on' else '0')
        set_setting(c,'chat_message_retention_days',str(text_days))
        set_setting(c,'chat_media_retention_minutes',str(media_minutes))
        set_setting(c,'tutor_session_presence_min_percent',str(presence_percent))
        log_action('bot_settings_updated','settings',None,'tâches Bot Campus et règles de rétention des chats mises à jour')
        c.commit()
        flash('Paramètres enregistrés. Les comptes, données système et médias des cours ne sont pas soumis au nettoyage des chats.','success')
        return redirect(url_for('owner_bot_settings'))
    settings={key:bot_setting_enabled(c,key,default=='1') for key,default in checkbox_defaults.items()}
    settings['chat_message_retention_days']=max(1,min(3650,setting_int('chat_message_retention_days',30)))
    settings['chat_media_retention_minutes']=max(1,min(43200,setting_int('chat_media_retention_minutes',15)))
    settings['tutor_session_presence_min_percent']=max(0,min(100,setting_int('tutor_session_presence_min_percent',30)))
    media_cutoff=(datetime.now(timezone.utc)-timedelta(minutes=settings['chat_media_retention_minutes'])).isoformat(timespec='seconds')
    text_cutoff=(datetime.now(timezone.utc)-timedelta(days=settings['chat_message_retention_days'])).isoformat(timespec='seconds')
    stats={
      'pending_shared':int(c.execute("SELECT COUNT(*) FROM shared_media_assets WHERE status='pending'").fetchone()[0]),
      'pending_community':int(c.execute("SELECT COUNT(*) FROM shared_media_assets WHERE status='pending' AND context_type='community_message'").fetchone()[0]),
      'pending_session':int(c.execute("SELECT COUNT(*) FROM tutor_session_media WHERE status='pending'").fetchone()[0]),
      'certified_auto':int(c.execute("SELECT COUNT(*) FROM shared_media_assets WHERE status='certified' AND certification_label LIKE 'Contrôle technique automatique%'").fetchone()[0]),
      'chat_media_candidates':int(c.execute("SELECT COUNT(*) FROM shared_media_assets WHERE context_type IN ('community_message','direct_message','group_message','workspace_message') AND created_at<?",(media_cutoff,)).fetchone()[0]) + int(c.execute("SELECT COUNT(*) FROM tutor_session_media WHERE created_at<?",(media_cutoff,)).fetchone()[0]),
      'chat_message_candidates':sum(int(c.execute(f'SELECT COUNT(*) FROM {table} WHERE created_at<?',(text_cutoff,)).fetchone()[0]) for table,_ in CHAT_TEXT_TABLES),
    }
    recent_bot_actions=c.execute("SELECT a.id,a.action,a.object_type,a.object_id,a.details,a.created_at,u.display_name AS actor_name FROM activity_log a LEFT JOIN users u ON u.id=a.actor_id WHERE a.action IN ('bot_media_technical_validation','bot_media_backlog_processed','bot_settings_updated','chat_retention_cleanup','chat_retention_cleanup_manual','chat_retention_cleanup_requested') ORDER BY a.id DESC LIMIT 20").fetchall()
    return render_template('owner_bot_settings.html',settings=settings,stats=stats,recent_bot_actions=recent_bot_actions)


@app.route('/owner/bot-settings/cleanup-now', methods=['POST'])
@roles_required('owner')
def owner_bot_cleanup_retention_now():
    c=get_db()
    result=cleanup_chat_retention(c)
    if result['messages_deleted'] or result['media_deleted']:
        record_bot_action(c, 'chat_retention_cleanup_manual', 'chat_content', None,
            f"Nettoyage manuel selon les durées configurées : messages={result['messages_deleted']}, médias={result['media_deleted']}. Comptes, données système et médias des cours préservés.")
    set_setting(c,'chat_cleanup_last_run',now())
    c.commit()
    _unlink_retained_chat_files(result['files_to_remove'], c)
    log_action('chat_retention_cleanup_requested','chat_content',None,
        f"Nettoyage manuel terminé : messages={result['messages_deleted']}, médias={result['media_deleted']}")
    c.commit()
    flash(f"Nettoyage terminé : {result['messages_deleted']} ancien(s) message(s) et {result['media_deleted']} média(s) de chat supprimé(s). Les comptes, données système et médias des cours sont conservés.",'success')
    return redirect(url_for('owner_bot_settings'))

@app.route('/owner/bot-settings/run-media-validation', methods=['POST'])
@roles_required('owner')
def owner_bot_run_media_validation():
    c=get_db()
    if not bot_setting_enabled(c,'bot_auto_certify_community_media',False):
        flash('Active d’abord « Validation technique automatique des médias du chat général ». Aucun média n’a été modifié.','warning')
        return redirect(url_for('owner_bot_settings'))
    rows=c.execute("SELECT id FROM shared_media_assets WHERE status='pending' AND context_type='community_message' ORDER BY id ASC LIMIT 1000").fetchall()
    changed=0
    for row in rows:
        if bot_auto_certify_media_asset(c,row['id']): changed+=1
    log_action('bot_media_backlog_processed','shared_media_asset',None,f'{changed} média(s) validé(s) techniquement; {len(rows)-changed} conservé(s) pour examen manuel')
    c.commit()
    flash(f'Bot Campus a traité {len(rows)} média(s) en attente : {changed} validé(s) techniquement, {len(rows)-changed} laissé(s) en examen manuel. Le contrôle ne remplace pas l’analyse visuelle humaine.','success' if changed else 'info')
    return redirect(url_for('owner_bot_settings'))


@app.route('/owner/media-review')
@roles_required('owner')
def owner_media_review():
    c=get_db(); rows=c.execute('''SELECT a.*,u.display_name AS uploader_name,u.username,
      CASE a.context_type WHEN 'course_video' THEN (SELECT title FROM courses WHERE id=a.context_id)
      WHEN 'course_resource' THEN (SELECT title FROM courses co JOIN resources r ON r.course_id=co.id WHERE r.id=a.context_id)
      WHEN 'group_message' THEN (SELECT g.name FROM group_messages m JOIN groups_table g ON g.id=m.group_id WHERE m.id=a.context_id)
      WHEN 'workspace_message' THEN (SELECT w.name FROM tutor_workspace_messages m JOIN tutor_workspaces w ON w.id=m.workspace_id WHERE m.id=a.context_id)
      WHEN 'community_message' THEN (SELECT 'Chat général · ' || u.display_name FROM community_messages m JOIN users u ON u.id=m.user_id WHERE m.id=a.context_id)
      WHEN 'direct_message' THEN (SELECT 'Message privé · ' || su.display_name || ' → ' || ru.display_name FROM direct_messages d JOIN users su ON su.id=d.sender_id JOIN users ru ON ru.id=d.recipient_id WHERE d.id=a.context_id)
      ELSE a.context_type END AS context_label
      FROM shared_media_assets a JOIN users u ON u.id=a.uploader_id
      ORDER BY CASE a.status WHEN 'pending' THEN 0 WHEN 'certified' THEN 1 ELSE 2 END,a.id DESC LIMIT 300''').fetchall()
    session_assets=c.execute('''SELECT a.*,u.display_name AS uploader_name,u.username,
       s.id AS session_id,s.subject AS context_label,m.message AS message_text
       FROM tutor_session_media a JOIN users u ON u.id=a.uploader_id
       JOIN tutor_session_messages m ON m.id=a.message_id JOIN tutor_sessions s ON s.id=m.session_id
       ORDER BY CASE a.status WHEN 'pending' THEN 0 WHEN 'certified' THEN 1 ELSE 2 END,a.id DESC LIMIT 300''').fetchall()
    return render_template('owner_media_review.html',assets=rows,session_assets=session_assets)

@app.route('/owner/media-review/<int:asset_id>',methods=['POST'])
@roles_required('owner')
def owner_review_media(asset_id):
    c=get_db(); asset=c.execute('SELECT * FROM shared_media_assets WHERE id=?',(asset_id,)).fetchone()
    if not asset: abort(404)
    decision=request.form.get('decision',''); label=request.form.get('certification_label','').strip()[:180]; note=request.form.get('review_note','').strip()[:1000]
    if decision not in ('certify','reject'): abort(400)
    if decision=='certify' and len(label)<5:
        flash('Le motif ou label de certification doit être précis (5 caractères minimum).','danger'); return redirect(url_for('owner_media_review'))
    if decision=='reject' and len(note)<5:
        flash('Indique pourquoi le fichier ne peut pas être certifié.','danger'); return redirect(url_for('owner_media_review'))
    status='certified' if decision=='certify' else 'rejected'
    c.execute('UPDATE shared_media_assets SET status=?,certification_label=?,review_note=?,reviewed_by=?,reviewed_at=? WHERE id=?',(status,label if status=='certified' else '',note,g.user['id'],now(),asset_id))
    if bot_setting_enabled(c,'bot_notify_uploaders',True):
        recipient_url=url_for('community') if asset['context_type']=='community_message' else url_for('notifications_page')
        create_notification(c,asset['uploader_id'],'media_review_result','Vérification d’un contenu',f'Le fichier « {asset["original_name"]} » a été {"certifié" if status=="certified" else "refusé"}. {label if status=="certified" else note}',recipient_url,f'media-review:{asset_id}:{status}')
    if asset['context_type']=='course_video' and status=='rejected':
        course=c.execute('SELECT id,status FROM courses WHERE id=?',(asset['context_id'],)).fetchone()
        if course: c.execute("UPDATE courses SET status=CASE WHEN status='published' THEN 'pending_review' ELSE status END,updated_at=? WHERE id=?",(now(),course['id']))
    log_action('shared_media_reviewed','shared_media_asset',asset_id,f'{status}; label={label}; note={note}')
    c.commit(); flash('Vérification enregistrée. Le label de certification apparaîtra à côté du contenu concerné.' if status=='certified' else 'Fichier refusé ; il reste conservé pour la traçabilité et est masqué aux autres participants.','success')
    return redirect(url_for('owner_media_review'))

@app.route('/owner/content')
@roles_required('owner')
def owner_content_moderation():
    c=get_db()
    global_messages=c.execute('SELECT m.id,m.message,m.created_at,u.display_name FROM community_messages m JOIN users u ON u.id=m.user_id ORDER BY m.id DESC LIMIT 200').fetchall()
    group_messages=c.execute('SELECT m.id,m.message,m.created_at,u.display_name,g.name AS group_name FROM group_messages m JOIN users u ON u.id=m.sender_id JOIN groups_table g ON g.id=m.group_id ORDER BY m.id DESC LIMIT 200').fetchall()
    direct_messages=c.execute('SELECT m.id,m.message,m.created_at,s.display_name AS sender_name,r.display_name AS recipient_name FROM direct_messages m JOIN users s ON s.id=m.sender_id JOIN users r ON r.id=m.recipient_id ORDER BY m.id DESC LIMIT 200').fetchall()
    media=c.execute('SELECT m.id,m.title,m.media_url,m.description,m.created_at,u.display_name FROM media_items m JOIN users u ON u.id=m.created_by ORDER BY m.id DESC LIMIT 200').fetchall()
    groups=c.execute('SELECT id,name,description,created_at,owner_id FROM groups_table ORDER BY id DESC LIMIT 200').fetchall()
    courses=c.execute('SELECT c.id,c.title,c.subject,c.status,c.created_at,u.display_name FROM courses c JOIN users u ON u.id=c.teacher_id ORDER BY c.id DESC LIMIT 200').fetchall()
    lessons=c.execute('SELECT l.id,l.title,l.created_at,u.display_name,c.title AS course_title FROM lessons l JOIN courses c ON c.id=l.course_id JOIN users u ON u.id=c.teacher_id ORDER BY l.id DESC LIMIT 200').fetchall()
    assignments=c.execute('SELECT a.id,a.title,a.created_at,u.display_name,c.title AS course_title FROM assignments a JOIN courses c ON c.id=a.course_id JOIN users u ON u.id=a.created_by ORDER BY a.id DESC LIMIT 200').fetchall()
    quizzes=c.execute('SELECT q.id,q.title,q.created_at,u.display_name,c.title AS course_title FROM quizzes q JOIN courses c ON c.id=q.course_id JOIN users u ON u.id=c.teacher_id ORDER BY q.id DESC LIMIT 200').fetchall()
    group_requests=c.execute('SELECT r.id,r.name,r.description,r.created_at,u.display_name FROM group_requests r JOIN users u ON u.id=r.requester_id ORDER BY r.id DESC LIMIT 200').fetchall()
    competitions=c.execute('SELECT x.id,x.title,x.created_at,u.display_name FROM competitions x JOIN users u ON u.id=x.created_by ORDER BY x.id DESC LIMIT 200').fetchall()
    tutor_profiles=c.execute('SELECT p.user_id,p.headline,p.subjects,p.updated_at,u.display_name FROM tutor_profiles p JOIN users u ON u.id=p.user_id ORDER BY p.updated_at DESC LIMIT 200').fetchall()
    resources=c.execute('SELECT r.id,r.original_name,r.description,r.created_at,u.display_name FROM resources r JOIN users u ON u.id=r.uploader_id ORDER BY r.id DESC LIMIT 200').fetchall()
    docs=c.execute('SELECT d.id,d.original_name,d.description,d.created_at,u.display_name,g.name AS group_name FROM group_documents d JOIN users u ON u.id=d.uploader_id JOIN groups_table g ON g.id=d.group_id ORDER BY d.id DESC LIMIT 200').fetchall()
    return render_template('owner_content.html',global_messages=global_messages,group_messages=group_messages,direct_messages=direct_messages,media=media,groups=groups,courses=courses,lessons=lessons,assignments=assignments,quizzes=quizzes,group_requests=group_requests,competitions=competitions,tutor_profiles=tutor_profiles,resources=resources,docs=docs)


@app.route('/owner/content-preview/<kind>/<int:item_id>')
@roles_required('owner')
def owner_content_inspect(kind, item_id):
    """Owner-only, read-only preview for text-rich content awaiting moderation."""
    c=get_db(); item=None; related=[]
    if kind=='course':
        item=c.execute('SELECT c.*,u.display_name AS author_name FROM courses c JOIN users u ON u.id=c.teacher_id WHERE c.id=?',(item_id,)).fetchone()
        if item:
            related=c.execute('SELECT * FROM lessons WHERE course_id=? ORDER BY position,id',(item_id,)).fetchall()
    elif kind=='lesson':
        item=c.execute('SELECT l.*,c.title AS course_title,u.display_name AS author_name FROM lessons l JOIN courses c ON c.id=l.course_id JOIN users u ON u.id=c.teacher_id WHERE l.id=?',(item_id,)).fetchone()
    elif kind=='assignment':
        item=c.execute('SELECT a.*,c.title AS course_title,u.display_name AS author_name FROM assignments a JOIN courses c ON c.id=a.course_id JOIN users u ON u.id=a.created_by WHERE a.id=?',(item_id,)).fetchone()
    elif kind=='quiz':
        item=c.execute('SELECT q.*,c.title AS course_title,u.display_name AS author_name FROM quizzes q JOIN courses c ON c.id=q.course_id JOIN users u ON u.id=c.teacher_id WHERE q.id=?',(item_id,)).fetchone()
        if item:
            related=c.execute('SELECT * FROM questions WHERE quiz_id=? ORDER BY position,id',(item_id,)).fetchall()
            related=[dict(dict(x), parsed_options=_safe_json_list(x['options_json']), parsed_answer=_safe_json_value(x['correct_json'])) for x in related]
    elif kind=='competition':
        item=c.execute('SELECT x.*,u.display_name AS author_name FROM competitions x JOIN users u ON u.id=x.created_by WHERE x.id=?',(item_id,)).fetchone()
        if item:
            related=c.execute('SELECT * FROM competition_questions WHERE competition_id=? ORDER BY position,id',(item_id,)).fetchall()
            related=[dict(dict(x), parsed_options=_safe_json_list(x['options_json']), parsed_answer=_safe_json_value(x['correct_json'])) for x in related]
    elif kind=='group_request':
        item=c.execute('SELECT r.*,u.display_name AS author_name,u.username FROM group_requests r JOIN users u ON u.id=r.requester_id WHERE r.id=?',(item_id,)).fetchone()
    elif kind=='group':
        item=c.execute('SELECT g.*,u.display_name AS author_name FROM groups_table g JOIN users u ON u.id=g.owner_id WHERE g.id=?',(item_id,)).fetchone()
        if item:
            related=c.execute('SELECT gm.id,gm.message,gm.created_at,u.display_name AS author_name FROM group_messages gm JOIN users u ON u.id=gm.sender_id WHERE gm.group_id=? ORDER BY gm.id DESC LIMIT 50',(item_id,)).fetchall()
    elif kind=='tutor_profile':
        item=c.execute('SELECT p.*,u.display_name AS author_name,u.username FROM tutor_profiles p JOIN users u ON u.id=p.user_id WHERE p.user_id=?',(item_id,)).fetchone()
    else:
        abort(404)
    if not item: abort(404)
    return render_template('owner_content_inspect.html',kind=kind,item=item,related=related)


def _safe_json_list(raw):
    try:
        value=json.loads(raw or '[]')
        return value if isinstance(value,list) else []
    except (TypeError,ValueError):
        return []


def _safe_json_value(raw):
    try: return json.loads(raw or 'null')
    except (TypeError,ValueError): return raw or ''

@app.route('/owner/content-preview/file/<kind>/<int:item_id>')
@roles_required('owner')
def owner_content_file_preview(kind, item_id):
    c=get_db()
    if kind=='resource':
        row=c.execute('SELECT r.*,co.title AS course_title FROM resources r JOIN courses co ON co.id=r.course_id WHERE r.id=?',(item_id,)).fetchone()
    elif kind=='group_document':
        row=c.execute('SELECT d.*,g.name AS course_title FROM group_documents d JOIN groups_table g ON g.id=d.group_id WHERE d.id=?',(item_id,)).fetchone()
    else: abort(404)
    if not row: abort(404)
    path=(UPLOADS/row['stored_name']).resolve()
    if path.parent != UPLOADS.resolve() or not path.is_file(): abort(404)
    resource=dict(row)
    ext=Path(resource['original_name']).suffix.lower()
    viewer_url=url_for('owner_content_file_data',kind=kind,item_id=item_id)
    log_action('owner_content_previewed',kind,item_id,resource['original_name']); c.commit()
    return render_template('owner_file_preview.html',resource=resource,ext=ext,viewer_url=viewer_url)

@app.route('/owner/content-preview/file-data/<kind>/<int:item_id>')
@roles_required('owner')
def owner_content_file_data(kind,item_id):
    c=get_db()
    if kind=='resource': row=c.execute('SELECT r.* FROM resources r WHERE r.id=?',(item_id,)).fetchone()
    elif kind=='group_document': row=c.execute('SELECT d.* FROM group_documents d WHERE d.id=?',(item_id,)).fetchone()
    else: abort(404)
    if not row: abort(404)
    path=(UPLOADS/row['stored_name']).resolve()
    if path.parent != UPLOADS.resolve() or not path.is_file(): abort(404)
    ext=Path(row['original_name']).suffix.lower()
    mime='text/plain; charset=utf-8' if ext in {'.txt','.md','.csv','.json','.py','.c','.html','.css','.js'} else (mimetypes.guess_type(row['original_name'])[0] or 'application/octet-stream')
    response=send_file(path,as_attachment=False,download_name=row['original_name'],mimetype=mime,conditional=True)
    response.headers['X-Content-Type-Options']='nosniff'
    response.headers['Content-Security-Policy']="default-src 'none'; img-src 'self' data:; media-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'self'; sandbox"
    response.headers['Cache-Control']='private, no-store'
    return response

@app.route('/owner/content-preview/media/<int:item_id>')
@roles_required('owner')
def owner_media_preview(item_id):
    c=get_db(); row=c.execute('SELECT m.*,u.display_name AS author_name,c.title AS course_title FROM media_items m JOIN users u ON u.id=m.created_by LEFT JOIN courses c ON c.id=m.course_id WHERE m.id=?',(item_id,)).fetchone()
    if not row: abort(404)
    media=dict(row, presentation=video_presentation(row['media_url']))
    log_action('owner_media_previewed','media',item_id,row['title']); c.commit()
    return render_template('owner_media_preview.html',media=media)

@app.route('/owner/content/<kind>/<int:item_id>/delete', methods=['POST'])
@roles_required('owner')
def owner_delete_content(kind, item_id):
    c=get_db()
    allowed={'community_message':'community_messages','group_message':'group_messages','direct_message':'direct_messages','media':'media_items','group':'groups_table','resource':'resources','group_document':'group_documents','course':'courses','lesson':'lessons','assignment':'assignments','competition':'competitions','tutor_profile':'tutor_profiles','quiz':'quizzes','group_request':'group_requests'}
    if kind not in allowed: abort(404)
    table=allowed[kind]
    lookup_column='user_id' if kind=='tutor_profile' else 'id'
    row=c.execute(f'SELECT * FROM {table} WHERE {lookup_column}=?',(item_id,)).fetchone()
    if not row: abort(404)
    # Keep foreign-key dependencies consistent when removing an entire course.
    if kind=='course':
        course_id=item_id
        quiz_ids=[r['id'] for r in c.execute('SELECT id FROM quizzes WHERE course_id=?',(course_id,)).fetchall()]
        for qid in quiz_ids:
            c.execute('DELETE FROM duels WHERE quiz_id=?',(qid,))
            attempt_ids=[r['id'] for r in c.execute('SELECT id FROM attempts WHERE quiz_id=?',(qid,)).fetchall()]
            for aid in attempt_ids: c.execute('DELETE FROM answers WHERE attempt_id=?',(aid,))
            c.execute('DELETE FROM attempts WHERE quiz_id=?',(qid,))
            c.execute('DELETE FROM questions WHERE quiz_id=?',(qid,))
        c.execute('DELETE FROM quizzes WHERE course_id=?',(course_id,))
        assignment_ids=[r['id'] for r in c.execute('SELECT id FROM assignments WHERE course_id=?',(course_id,)).fetchall()]
        for assignment_id in assignment_ids: c.execute('DELETE FROM assignment_submissions WHERE assignment_id=?',(assignment_id,))
        c.execute('DELETE FROM assignments WHERE course_id=?',(course_id,))
        for resource in c.execute('SELECT stored_name FROM resources WHERE course_id=?',(course_id,)).fetchall():
            try: (UPLOADS/resource['stored_name']).unlink(missing_ok=True)
            except OSError: pass
        c.execute('DELETE FROM resources WHERE course_id=?',(course_id,))
        c.execute('DELETE FROM lessons WHERE course_id=?',(course_id,))
        c.execute('DELETE FROM enrollments WHERE course_id=?',(course_id,))
        c.execute('DELETE FROM course_versions WHERE course_id=?',(course_id,))
        c.execute('DELETE FROM media_items WHERE course_id=?',(course_id,))
        payment_ids=[r['id'] for r in c.execute('SELECT id FROM payment_records_future WHERE course_id=?',(course_id,)).fetchall()]
        for payment_id in payment_ids: c.execute('DELETE FROM tutor_payouts_future WHERE payment_id=?',(payment_id,))
        c.execute('DELETE FROM payment_records_future WHERE course_id=?',(course_id,))
        c.execute('DELETE FROM courses WHERE id=?',(course_id,))
    elif kind=='lesson':
        for resource in c.execute('SELECT stored_name FROM resources WHERE lesson_id=?',(item_id,)).fetchall():
            try: (UPLOADS/resource['stored_name']).unlink(missing_ok=True)
            except OSError: pass
        c.execute('DELETE FROM resources WHERE lesson_id=?',(item_id,))
        c.execute('DELETE FROM lessons WHERE id=?',(item_id,))
    elif kind=='quiz':
        c.execute('DELETE FROM duels WHERE quiz_id=?',(item_id,))
        attempt_ids=[r['id'] for r in c.execute('SELECT id FROM attempts WHERE quiz_id=?',(item_id,)).fetchall()]
        for attempt_id in attempt_ids: c.execute('DELETE FROM answers WHERE attempt_id=?',(attempt_id,))
        c.execute('DELETE FROM attempts WHERE quiz_id=?',(item_id,))
        c.execute('DELETE FROM questions WHERE quiz_id=?',(item_id,))
        c.execute('DELETE FROM quizzes WHERE id=?',(item_id,))
    elif kind=='group_request':
        c.execute('DELETE FROM group_requests WHERE id=?',(item_id,))
    elif kind=='assignment':
        c.execute('DELETE FROM assignment_submissions WHERE assignment_id=?',(item_id,))
        c.execute('DELETE FROM assignments WHERE id=?',(item_id,))
    elif kind=='competition':
        c.execute('DELETE FROM competition_entries WHERE competition_id=?',(item_id,))
        c.execute('DELETE FROM competitions WHERE id=?',(item_id,))
    elif kind=='tutor_profile':
        c.execute('DELETE FROM tutor_profiles WHERE user_id=?',(item_id,))
    elif kind=='group':
        # Delete group uploads from disk after removing their database records.
        for d in c.execute('SELECT stored_name FROM group_documents WHERE group_id=?',(item_id,)).fetchall():
            try: (UPLOADS/d['stored_name']).unlink(missing_ok=True)
            except OSError: pass
        c.execute('DELETE FROM notifications WHERE target_url=?',(url_for('group_detail',group_id=item_id),))
        c.execute('DELETE FROM group_documents WHERE group_id=?',(item_id,))
        c.execute('DELETE FROM group_messages WHERE group_id=?',(item_id,))
        c.execute('DELETE FROM group_members WHERE group_id=?',(item_id,))
        c.execute('DELETE FROM groups_table WHERE id=?',(item_id,))
    else:
        if kind in {'resource','group_document'}:
            try: (UPLOADS/row['stored_name']).unlink(missing_ok=True)
            except OSError: pass
        c.execute(f'DELETE FROM {table} WHERE id=?',(item_id,))
    log_action('owner_content_deleted',kind,item_id,'Suppression demandée par le propriétaire')
    c.commit(); flash('Contenu supprimé et action journalisée.','success')
    return redirect(url_for('owner_content_moderation'))


@app.route('/community/report/<int:message_id>',methods=['POST'])
@login_required
def report_community_message(message_id):
    c=get_db(); msg=c.execute('SELECT m.id,m.user_id,m.message,u.role AS author_role FROM community_messages m JOIN users u ON u.id=m.user_id WHERE m.id=?',(message_id,)).fetchone()
    if not msg: abort(404)
    if msg['author_role']=='owner': flash('Les signalements contre le compte propriétaire sont désactivés sur ce campus.','warning'); return redirect(url_for('community'))
    if msg['user_id']==g.user['id']: flash('Tu ne peux pas signaler ton propre message.','warning'); return redirect(url_for('community'))
    reason=request.form.get('reason','Contenu à examiner').strip()[:500] or 'Contenu à examiner'
    exists=c.execute("SELECT 1 FROM moderation_reports WHERE reporter_id=? AND target_type='community_message' AND target_id=? AND status='pending'",(g.user['id'],message_id)).fetchone()
    if not exists:
        c.execute("INSERT INTO moderation_reports(reporter_id,target_type,target_id,target_user_id,reason,created_at) VALUES(?,?,?,?,?,?)",(g.user['id'],'community_message',message_id,msg['user_id'],reason,now()))
        notify_owner_action(c,f'approval-report-community:{message_id}:{g.user['id']}','Nouveau signalement communautaire',f"Signalement reçu par {g.user['display_name']} : {reason[:160]}",url_for('owner_reports'))
    # A simple heuristic assistant flags potential issues for human review; it never deletes or sanctions automatically.
    patterns=(r'\bmenace\b',r'\bje vais te tuer\b',r'\badresse personnelle\b',r'\bmot de passe\b',r'https?://\S+.*https?://\S+')
    if any(re.search(p,msg['message'],re.I) for p in patterns):
        c.execute("INSERT INTO moderation_reports(reporter_id,target_type,target_id,target_user_id,reason,created_at) VALUES(?,?,?,?,?,?)",(g.user['id'],'community_message',message_id,msg['user_id'],'Signalement assisté : contenu à examiner manuellement.',now()))
    log_action('community_message_reported','community_message',message_id,'signalement reçu'); c.commit(); flash('Signalement transmis au propriétaire pour examen. Aucune sanction automatique n’est appliquée.','success'); return redirect(url_for('community'))

def _judgment_report_rows(c, target_user_id=None):
    if target_user_id is None: return []
    return c.execute("""SELECT r.id,r.reporter_id,r.target_type,r.target_id,r.reason,r.created_at,u.display_name AS reporter_name
      FROM moderation_reports r JOIN users u ON u.id=r.reporter_id
      WHERE r.status IN ('pending','action_taken') AND r.target_user_id=?
        AND r.reporter_id IN (SELECT id FROM users WHERE role<>'owner')
      ORDER BY r.created_at ASC""",(target_user_id,)).fetchall()

def _judgment_eligible_targets(c):
    return c.execute('''SELECT u.id AS user_id,u.username,u.display_name,u.role,
           COUNT(DISTINCT r.id) AS report_count, COUNT(DISTINCT r.reporter_id) AS reporter_count
      FROM moderation_reports r JOIN users u ON u.id=r.target_user_id
     WHERE r.status IN ('pending','action_taken') AND u.role<>'owner' AND u.status<>'rejected'
       AND r.reporter_id IN (SELECT id FROM users WHERE role<>'owner')
     GROUP BY u.id HAVING COUNT(DISTINCT r.id)>=5 AND COUNT(DISTINCT r.reporter_id)>=3
     ORDER BY report_count DESC,u.display_name COLLATE NOCASE''').fetchall()

@app.route('/owner/jugement')
@roles_required('owner')
def owner_judgment():
    c=get_db(); eligible=_judgment_eligible_targets(c)
    cases=c.execute('''SELECT dc.*,u.display_name,u.username,u.role FROM disciplinary_cases dc
      JOIN users u ON u.id=dc.user_id ORDER BY CASE dc.status WHEN 'summoned' THEN 0 WHEN 'responded' THEN 1 ELSE 2 END, dc.created_at DESC LIMIT 200''').fetchall()
    hydrated=[]
    for case in cases:
        entry=dict(case)
        try: entry['reasons']=json.loads(case['reasons_snapshot'] or '[]')
        except (ValueError,TypeError): entry['reasons']=[]
        hydrated.append(entry)
    return render_template('owner_judgment.html',eligible=eligible,cases=hydrated)

@app.route('/owner/jugement/convoquer/<int:user_id>',methods=['POST'])
@roles_required('owner')
def owner_summon_user(user_id):
    c=get_db(); user=c.execute("SELECT id,username,display_name,role,status FROM users WHERE id=? AND role<>'owner'",(user_id,)).fetchone()
    if not user: abort(404)
    current=c.execute("SELECT 1 FROM disciplinary_cases WHERE user_id=? AND status IN ('summoned','responded') LIMIT 1",(user_id,)).fetchone()
    if current:
        flash('Un dossier de jugement est déjà ouvert pour ce membre.','warning'); return redirect(url_for('owner_judgment'))
    reports=_judgment_report_rows(c,user_id)
    unique_reporters=len({int(row['reporter_id']) for row in reports})
    if len(reports)<5 or unique_reporters<3:
        flash('Convocation impossible : il faut au moins cinq signalements recevables provenant d’au moins trois membres différents.','warning'); return redirect(url_for('owner_judgment'))
    reasons=[{'report_id':row['id'],'reporter':row['reporter_name'],'target_type':row['target_type'],'target_id':row['target_id'],'reason':row['reason'],'created_at':row['created_at']} for row in reports]
    invitation=request.form.get('invitation','').strip()[:1000] or 'Le propriétaire te convoque pour répondre aux signalements listés dans le dossier. Tu peux transmettre tes explications depuis la page « Ma convocation ». Aucune sanction automatique n’est appliquée.'
    cur=c.execute('''INSERT INTO disciplinary_cases(user_id,opened_by,status,report_count,report_ids_json,reasons_snapshot,invitation,created_at)
      VALUES(?,?,'summoned',?,?,?,?,?)''',(user_id,g.user['id'],len(reports),json.dumps([r['id'] for r in reports]),json.dumps(reasons,ensure_ascii=False),invitation,now()))
    case_id=cur.lastrowid
    create_notification(c,user_id,'disciplinary_summons','Convocation du propriétaire',invitation,url_for('discipline_page'),f'disciplinary-summons:{case_id}')
    log_action('disciplinary_summons_issued','disciplinary_case',case_id,f'user_id={user_id}; report_count={len(reports)}')
    c.commit(); flash(f'Convocation envoyée à {user["display_name"]}. Les motifs sont conservés dans le dossier.', 'success'); return redirect(url_for('owner_judgment'))

@app.route('/discipline',methods=['GET','POST'])
@login_required
def discipline_page():
    c=get_db()
    if request.method=='POST':
        case_id=request.form.get('case_id','')
        try: case_id=int(case_id)
        except ValueError: abort(400)
        response_text=request.form.get('response_text','').strip()[:5000]
        if len(response_text)<10: flash('Explique ta réponse en au moins 10 caractères.','warning')
        else:
            cur=c.execute("UPDATE disciplinary_cases SET status='responded',response_text=?,responded_at=? WHERE id=? AND user_id=? AND status='summoned'",(response_text,now(),case_id,g.user['id']))
            if cur.rowcount:
                case=c.execute('SELECT opened_by FROM disciplinary_cases WHERE id=?',(case_id,)).fetchone()
                if case and case['opened_by']:
                    create_notification(c,case['opened_by'],'disciplinary_response','Réponse à une convocation',f'{g.user["display_name"]} a répondu au dossier #{case_id}.',url_for('owner_judgment'),f'disciplinary-response:{case_id}')
                log_action('disciplinary_response_submitted','disciplinary_case',case_id,'Réponse fournie par la personne convoquée')
                c.commit(); flash('Ta réponse a été transmise au propriétaire.','success')
            else: flash('Ce dossier n’attend pas de réponse de ta part.','warning')
    cases=c.execute("SELECT * FROM disciplinary_cases WHERE user_id=? AND status IN ('summoned','responded') ORDER BY created_at DESC",(g.user['id'],)).fetchall()
    hydrated=[]
    for case in cases:
        entry=dict(case)
        try: entry['reasons']=json.loads(case['reasons_snapshot'] or '[]')
        except (ValueError,TypeError): entry['reasons']=[]
        hydrated.append(entry)
    return render_template('discipline_page.html',cases=hydrated)

@app.route('/owner/jugement/<int:case_id>/decision',methods=['POST'])
@roles_required('owner')
def owner_judgment_decision(case_id):
    c=get_db(); case=c.execute("SELECT * FROM disciplinary_cases WHERE id=? AND status IN ('summoned','responded')",(case_id,)).fetchone()
    if not case: abort(404)
    decision=request.form.get('decision','close')
    if decision not in ('no_action','warning','suspension'): abort(400)
    note=request.form.get('decision_note','').strip()[:2000]
    if decision=='suspension':
        try: hours=max(1,min(720,int(request.form.get('hours','24'))))
        except ValueError: abort(400)
        target=c.execute("SELECT role FROM users WHERE id=?",(case['user_id'],)).fetchone()
        if not target or target['role']=='owner': abort(403)
        expires=(datetime.now(timezone.utc)+timedelta(hours=hours)).isoformat(timespec='seconds')
        c.execute("UPDATE users SET status='suspended' WHERE id=?",(case['user_id'],))
        c.execute('INSERT INTO temporary_bans(user_id,expires_at,reason,set_by,created_at) VALUES(?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET expires_at=excluded.expires_at,reason=excluded.reason,set_by=excluded.set_by,created_at=excluded.created_at',(case['user_id'],expires,note or 'Décision après examen contradictoire',g.user['id'],now()))
        note=(note+' · ' if note else '')+f'Suspension {hours}h'
    elif decision=='warning':
        create_notification(c,case['user_id'],'disciplinary_warning','Décision après examen',note or 'Le propriétaire a enregistré un avertissement après examen du dossier.',url_for('discipline_page'),f'disciplinary-warning:{case_id}')
    else:
        create_notification(c,case['user_id'],'disciplinary_closed','Dossier classé sans sanction',note or 'Le propriétaire a clôturé le dossier sans sanction.',url_for('discipline_page'),f'disciplinary-close:{case_id}')
    c.execute("UPDATE disciplinary_cases SET status='closed',decision=?,decision_note=?,closed_at=? WHERE id=?",(decision,note,now(),case_id))
    log_action('disciplinary_case_closed','disciplinary_case',case_id,f'decision={decision}; note={note[:300]}'); c.commit()
    flash('Décision enregistrée et dossier conservé dans l’historique.','success'); return redirect(url_for('owner_judgment'))


@app.route('/owner/reports')
@roles_required('owner')
def owner_reports():
    c=get_db(); rows=c.execute('''SELECT r.*,u.display_name AS reporter_name,
      CASE WHEN r.target_type='community_message' THEN (SELECT message FROM community_messages m WHERE m.id=r.target_id)
           WHEN r.target_type='direct_message' THEN (SELECT message FROM direct_messages d WHERE d.id=r.target_id) ELSE '' END AS target_content,
      CASE WHEN r.target_type='community_message' THEN (SELECT display_name FROM community_messages m JOIN users u2 ON u2.id=m.user_id WHERE m.id=r.target_id)
           WHEN r.target_type='direct_message' THEN (SELECT display_name FROM direct_messages d JOIN users u2 ON u2.id=d.sender_id WHERE d.id=r.target_id) ELSE '' END AS target_author
      FROM moderation_reports r JOIN users u ON u.id=r.reporter_id WHERE r.status='pending' ORDER BY r.created_at DESC LIMIT 300''').fetchall()
    return render_template('owner_reports.html',reports=rows)

@app.route('/owner/reports/<int:report_id>/<decision>',methods=['POST'])
@roles_required('owner')
def review_report(report_id,decision):
    if decision not in ('dismiss','remove_message'): abort(400)
    c=get_db(); report=c.execute("SELECT * FROM moderation_reports WHERE id=? AND status='pending'",(report_id,)).fetchone()
    if not report: abort(404)
    target_user_id=report['target_user_id'] if 'target_user_id' in report.keys() else None
    if target_user_id:
        target_role=c.execute('SELECT role FROM users WHERE id=?',(target_user_id,)).fetchone()
        if target_role and target_role['role']=='owner':
            c.execute("UPDATE moderation_reports SET status='dismissed',reviewed_by=?,reviewed_at=? WHERE id=?",(g.user['id'],now(),report_id))
            log_action('owner_report_blocked','report',report_id,'Signalement visant le propriétaire classé sans action')
            c.commit(); flash('Les signalements visant le compte propriétaire ne peuvent pas entraîner d’action.','warning')
            return redirect(url_for('owner_reports'))
    if decision=='remove_message' and report['target_type']=='community_message':
        c.execute('DELETE FROM community_messages WHERE id=?',(report['target_id'],)); log_action('reported_message_removed','community_message',report['target_id'],'Décision propriétaire après signalement')
        c.execute("UPDATE moderation_reports SET status='action_taken',reviewed_by=?,reviewed_at=? WHERE target_type='community_message' AND target_id=? AND status='pending'",(g.user['id'],now(),report['target_id']))
    else:
        c.execute("UPDATE moderation_reports SET status='dismissed',reviewed_by=?,reviewed_at=? WHERE id=?",(g.user['id'],now(),report_id))
        log_action('moderation_report_dismissed','report',report_id,'Décision propriétaire')
    c.commit(); flash('Signalement traité.','success'); return redirect(url_for('owner_reports'))

@app.route('/owner/groups/<int:group_id>/sanction',methods=['POST'])
@roles_required('owner')
def sanction_group(group_id):
    c=get_db(); group=c.execute("SELECT id,name FROM groups_table WHERE id=? AND status='approved'",(group_id,)).fetchone()
    if not group: abort(404)
    kind=request.form.get('sanction_type','warning'); reason=request.form.get('reason','').strip()[:500]
    if kind not in ('warning','suspension') or len(reason)<3: abort(400)
    expires=''
    if kind=='suspension':
        try: hours=max(1,min(720,int(request.form.get('hours','24'))))
        except ValueError: abort(400)
        expires=(datetime.now(timezone.utc)+timedelta(hours=hours)).isoformat(timespec='seconds')
    c.execute('INSERT INTO group_sanctions(group_id,reason,sanction_type,starts_at,expires_at,created_by,created_at) VALUES(?,?,?,?,?,?,?)',(group_id,reason,kind,now(),expires,g.user['id'],now()))
    log_action('group_sanction_issued','group',group_id,f'{kind}; {reason}'); c.commit(); flash('Mesure enregistrée et journalisée.','success'); return redirect(url_for('group_detail',group_id=group_id))

@app.route('/owner/groups/sanctions/<int:sanction_id>/lift',methods=['POST'])
@roles_required('owner')
def lift_group_sanction(sanction_id):
    c=get_db(); row=c.execute('SELECT * FROM group_sanctions WHERE id=? AND lifted_at=\'\'',(sanction_id,)).fetchone()
    if not row: abort(404)
    c.execute('UPDATE group_sanctions SET lifted_at=?,lifted_by=? WHERE id=?',(now(),g.user['id'],sanction_id)); log_action('group_sanction_lifted','group',row['group_id'],f'sanction={sanction_id}'); c.commit(); flash('Sanction levée.','success'); return redirect(url_for('group_detail',group_id=row['group_id']))

@app.route('/admin/group-requests')
@admin_permission_required('manage_groups')
def admin_group_requests():
    rows=get_db().execute("SELECT r.*,u.display_name FROM group_requests r JOIN users u ON u.id=r.requester_id WHERE r.status='pending' ORDER BY r.id",()).fetchall(); return render_template('admin_group_requests.html',requests=rows)

@app.route('/admin/group-requests/<int:request_id>/<decision>',methods=['POST'])
@admin_permission_required('manage_groups')
def review_group_request(request_id,decision):
    if decision not in ('approve','reject'): abort(400)
    c=get_db(); row=c.execute("SELECT * FROM group_requests WHERE id=? AND status='pending'",(request_id,)).fetchone()
    if not row: abort(404)
    status='approved' if decision=='approve' else 'rejected'; c.execute('UPDATE group_requests SET status=?,reviewed_by=?,reviewed_at=? WHERE id=?',(status,g.user['id'],now(),request_id))
    if decision=='approve':
        cur=c.execute('INSERT INTO groups_table(name,description,owner_id,status,created_at) VALUES(?,?,?,?,?)',(row['name'],row['description'],row['requester_id'],'approved',now())); gid=cur.lastrowid; c.execute('INSERT OR IGNORE INTO group_members(group_id,user_id,added_at) VALUES(?,?,?)',(gid,row['requester_id'],now()))
    log_action('group_request_reviewed','group_request',request_id,status); c.commit(); flash('Demande traitée.','success'); return redirect(url_for('admin_group_requests'))

@app.route('/progression/convert',methods=['POST'])
@login_required
def convert_xp_to_tokens():
    # Fixed, visible rate during the academic prototype; this is an internal reward conversion, not money.
    xp_cost=100; tokens_gain=10; c=get_db()
    try:
        c.execute('BEGIN IMMEDIATE')
        balance=c.execute('SELECT COALESCE(SUM(amount),0) FROM xp_ledger WHERE user_id=?',(g.user['id'],)).fetchone()[0]
        if balance<xp_cost:
            c.rollback(); flash('Il faut au moins 100 XP disponibles pour convertir en 10 jetons.','warning'); return redirect(url_for('progression'))
        ref_id=c.execute('SELECT COALESCE(MAX(id),0)+1 FROM xp_ledger').fetchone()[0]
        c.execute('INSERT INTO xp_ledger(user_id,amount,reason,reference_type,reference_id,created_at) VALUES(?,?,?,?,?,?)',(g.user['id'],-xp_cost,'xp_to_tokens','conversion',ref_id,now()))
        token_ref=c.execute('SELECT COALESCE(MAX(id),0)+1 FROM token_ledger').fetchone()[0]
        c.execute('INSERT INTO token_ledger(user_id,amount,reason,reference_type,reference_id,created_at) VALUES(?,?,?,?,?,?)',(g.user['id'],tokens_gain,'xp_conversion','conversion',token_ref,now()))
        c.execute('UPDATE users SET token_balance=token_balance+? WHERE id=?',(tokens_gain,g.user['id']))
        log_action('xp_converted_to_tokens','conversion',ref_id,'100 XP contre 10 jetons'); c.commit(); flash('Conversion effectuée : 100 XP contre 10 jetons.','success')
    except sqlite3.IntegrityError:
        c.rollback(); flash('La conversion n’a pas pu être enregistrée. Réessaie.','danger')
    return redirect(url_for('progression'))

@app.route('/shop')
@login_required
def perk_shop():
    c=get_db(); owned={r['perk_code'] for r in c.execute('SELECT perk_code FROM owned_perks WHERE user_id=?',(g.user['id'],)).fetchall()}
    items=[{'code':'scholar_badge','name':'Badge Érudit','description':'Un badge symbolique sur le profil.','cost':20},{'code':'profile_frame','name':'Cadre de profil','description':'Un élément cosmétique de profil.','cost':35},{'code':'challenge_title','name':'Titre « Stratège »','description':'Un titre symbolique pour ton profil.','cost':50}]
    items += [dict(r) for r in c.execute('SELECT code,name,description,cost FROM shop_catalog WHERE active=1 ORDER BY id DESC').fetchall()]
    return render_template('shop.html',items=items,owned=owned)

@app.route('/shop/buy/<perk_code>',methods=['POST'])
@login_required
def buy_perk(perk_code):
    items={'scholar_badge':20,'profile_frame':35,'challenge_title':50}
    c=get_db(); custom=c.execute('SELECT cost FROM shop_catalog WHERE code=? AND active=1',(perk_code,)).fetchone()
    if perk_code not in items and not custom: abort(404)
    cost=items.get(perk_code,custom['cost'] if custom else 0)
    try:
        c.execute('BEGIN IMMEDIATE')
        if c.execute('SELECT 1 FROM owned_perks WHERE user_id=? AND perk_code=?',(g.user['id'],perk_code)).fetchone():
            c.rollback(); flash('Tu possèdes déjà cet avantage.','info'); return redirect(url_for('perk_shop'))
        balance=c.execute('SELECT token_balance FROM users WHERE id=?',(g.user['id'],)).fetchone()['token_balance']
        if balance<cost:
            c.rollback(); flash('Tu n’as pas assez de jetons.','warning'); return redirect(url_for('perk_shop'))
        c.execute('INSERT INTO owned_perks(user_id,perk_code,purchased_at) VALUES(?,?,?)',(g.user['id'],perk_code,now()))
        ref=c.execute('SELECT COALESCE(MAX(id),0)+1 FROM owned_perks').fetchone()[0]
        if cost>0:
            c.execute('INSERT INTO token_ledger(user_id,amount,reason,reference_type,reference_id,created_at) VALUES(?,?,?,?,?,?)',(g.user['id'],-cost,'perk_purchase','perk',ref,now()))
            if cost>0:
                restriction=wallet_restriction(c,g.user['id'])
                if restriction:
                    c.rollback(); flash(restriction,'danger'); return redirect(url_for('wallet'))
            c.execute('UPDATE users SET token_balance=token_balance-? WHERE id=?',(cost,g.user['id']))
        log_action('symbolic_perk_purchased','perk',ref,perk_code); c.commit(); flash('Avantage symbolique débloqué.','success')
    except sqlite3.IntegrityError:
        c.rollback(); flash('Achat non effectué : vérifie ton solde et réessaie.','danger')
    return redirect(url_for('perk_shop'))

@app.route('/owner/shop/items',methods=['POST'])
@roles_required('owner')
def create_shop_item():
    name=request.form.get('name','').strip()[:100]; description=request.form.get('description','').strip()[:500]
    try: cost=int(request.form.get('cost','0'))
    except ValueError: abort(400)
    if len(name)<2 or cost<0 or cost>100000: flash('Nom ou prix invalide.','danger'); return redirect(url_for('perk_shop'))
    slug=re.sub(r'[^a-z0-9]+','-',name.lower()).strip('-')[:60] or 'article'
    code=f'custom-{slug}-{secrets.token_hex(3)}'
    c=get_db(); c.execute('INSERT INTO shop_catalog(code,name,description,cost,created_by,created_at) VALUES(?,?,?,?,?,?)',(code,name,description,cost,g.user['id'],now())); log_action('shop_item_created','shop_item',None,name); c.commit(); flash('Article ajouté à la boutique.','success'); return redirect(url_for('perk_shop'))

@app.route('/progression')
@login_required
def progression():
    c=get_db(); xp=c.execute('SELECT COALESCE(SUM(amount),0) FROM xp_ledger WHERE user_id=?',(g.user['id'],)).fetchone()[0]
    ranking=c.execute("SELECT u.id,u.display_name,COALESCE(SUM(x.amount),0) AS xp FROM users u LEFT JOIN xp_ledger x ON x.user_id=u.id WHERE u.status='approved' GROUP BY u.id ORDER BY xp DESC,u.display_name LIMIT 50").fetchall()
    history=c.execute('SELECT * FROM xp_ledger WHERE user_id=? ORDER BY id DESC LIMIT 100',(g.user['id'],)).fetchall()
    level=1+int(max(0,xp)//100); next_xp=level*100
    badges=[]
    if xp>=25: badges.append('Premiers pas')
    if xp>=100: badges.append('Apprenant régulier')
    if xp>=500: badges.append('Chercheur')
    if xp>=1000: badges.append('Expert du campus')
    return render_template('progression.html',xp=xp,ranking=ranking,history=history,level=level,next_xp=next_xp,badges=badges)

def competition_is_manager(comp):
    return bool(g.user and (g.user['role'] in ('owner','admin') or comp['created_by']==g.user['id']))

def competition_rankings(c, competition_id, kind):
    rows=c.execute('''SELECT e.*,u.display_name FROM competition_entries e JOIN users u ON u.id=e.user_id
      WHERE e.competition_id=? ORDER BY e.score DESC,e.completion_seconds,e.joined_at''',(competition_id,)).fetchall()
    items=[dict(r) for r in rows]
    if kind!='team':
        for item in items:
            item['rank_score']=float(item['score'] or 0) if item['submitted_at'] else None
            item['rank_seconds']=float(item['completion_seconds'] or 0) if item['submitted_at'] else None
            item['rank_name']=item['display_name']
            item['member_count']=1
        items.sort(key=lambda x:(x['rank_score'] is None,-(x['rank_score'] or 0),x['rank_seconds'] if x['rank_seconds'] else float('inf'),x['joined_at']))
        return items
    groups={}
    for item in items:
        name=(item.get('team_name') or '').strip() or 'Équipe sans nom'
        key=name.casefold()
        groups.setdefault(key,{'rank_name':name,'members':[]})['members'].append(item)
    rankings=[]
    for group in groups.values():
        members=group['members']; submitted=[m for m in members if m['submitted_at']]
        group['member_count']=len(members); group['rank_score']=sum(float(m['score'] or 0) for m in submitted)/len(submitted) if submitted else None
        group['rank_seconds']=sum(float(m['completion_seconds'] or 0) for m in submitted)/len(submitted) if submitted else None
        group['submitted_count']=len(submitted); group['members']=members; rankings.append(group)
    rankings.sort(key=lambda x:(x['rank_score'] is None,-(x['rank_score'] or 0),x['rank_seconds'] if x['rank_seconds'] else float('inf'),x['rank_name'].casefold()))
    return rankings

def refresh_competition_state(c, comp):
    if comp and comp['status']=='open' and comp['started_at'] and seconds_left(comp['started_at'],comp['duration_minutes'])==0:
        changed=c.execute("UPDATE competitions SET status='completed' WHERE id=? AND status='open' AND started_at<>''",(comp['id'],)).rowcount
        if changed:
            log_action('competition_finished','competition',comp['id'],'Chronomètre terminé')
            rows=c.execute('SELECT user_id FROM competition_entries WHERE competition_id=?',(comp['id'],)).fetchall()
            for row in rows:
                try: create_notification(c,row['user_id'],'competition_finished','Compétition terminée',f"La compétition « {comp['title']} » est terminée. Consulte le classement dans son salon.",url_for('competitions'),f'competition-finished:{comp["id"]}:{row["user_id"]}')
                except Exception: pass
            c.commit()
        return c.execute('SELECT * FROM competitions WHERE id=?',(comp['id'],)).fetchone()
    return comp

def competition_room_payload(c, comp):
    left=seconds_left(comp['started_at'],comp['duration_minutes']) if comp['started_at'] and comp['status']=='open' else None
    messages=c.execute('''SELECT m.id,m.message,m.created_at,u.display_name FROM competition_room_messages m
      JOIN users u ON u.id=m.user_id WHERE m.competition_id=? ORDER BY m.id DESC LIMIT 60''',(comp['id'],)).fetchall()
    entries=c.execute('SELECT e.*,u.display_name FROM competition_entries e JOIN users u ON u.id=e.user_id WHERE e.competition_id=? ORDER BY e.joined_at,e.id',(comp['id'],)).fetchall()
    return {'id':comp['id'],'title':comp['title'],'status':comp['status'],'kind':comp['kind'],'scheduled_start_at':comp['scheduled_start_at'],'started_at':comp['started_at'],'duration_minutes':comp['duration_minutes'],'seconds_left':left,'participants':[{'id':e['user_id'],'name':e['display_name'],'team_name':e['team_name'],'submitted':bool(e['submitted_at']),'score':float(e['score'] or 0) if e['submitted_at'] else None,'completion_seconds':float(e['completion_seconds'] or 0) if e['submitted_at'] else None} for e in entries],'rankings':competition_rankings(c,comp['id'],comp['kind']),'messages':[dict(m) for m in reversed(messages)]}

@app.route('/competitions',methods=['GET','POST'])
@login_required
def competitions():
    c=get_db()
    if request.method=='POST':
        if g.user['role'] not in ('owner','admin','teacher'): abort(403)
        if g.user['role']=='admin' and not admin_has_permission('manage_competitions', g.user): abort(403)
        title=request.form.get('title','').strip()[:140]; desc=request.form.get('description','').strip()[:2000]; kind=request.form.get('kind','solo')
        if kind not in ('solo','team'): kind='solo'
        try:
            xp=max(0,min(500,int(request.form.get('reward_xp','20')))); tokens=max(0,min(100,int(request.form.get('reward_tokens','5'))))
            duration=max(2,min(240,int(request.form.get('duration_minutes','30')))); max_participants=max(2,min(500,int(request.form.get('max_participants','100')))); team_size=max(2,min(50,int(request.form.get('team_size','4'))))
        except ValueError: abort(400)
        scheduled=schedule_to_utc(request.form.get('scheduled_start_at',''))
        rules=request.form.get('rules_text','').strip()[:2000]
        if scheduled is None:
            flash('Vérifie l’heure de début programmée.','danger')
        elif len(title)<3 or len(desc)<10:
            flash('Titre et description doivent être renseignés.','danger')
        else:
            cur=c.execute('''INSERT INTO competitions(title,description,kind,status,reward_xp,reward_tokens,created_by,created_at,ends_at,scheduled_start_at,duration_minutes,max_participants,team_size,scoring_rule,rules_text,room_code)
              VALUES(?,?,?,'closed',?,?,?,?,?,?,?,?,?,'score_then_speed',?,?)''',(title,desc,kind,xp,tokens,g.user['id'],now(),'',scheduled or now(),duration,max_participants,team_size,rules,secrets.token_hex(3).upper()))
            log_action('competition_created','competition',cur.lastrowid,f'{title}; duration={duration}; mode={kind}')
            c.commit(); flash('Compétition créée. Configure ses questions, ouvre les inscriptions puis lance START à l’heure prévue.','success'); return redirect(url_for('manage_competition',competition_id=cur.lastrowid))
    raw_rows=c.execute('''SELECT x.*,u.display_name AS creator_name,(SELECT COUNT(*) FROM competition_entries e WHERE e.competition_id=x.id) AS participants
      FROM competitions x JOIN users u ON u.id=x.created_by ORDER BY CASE x.status WHEN 'open' THEN 0 ELSE 1 END,x.id DESC''').fetchall()
    rows=[]
    for raw in raw_rows:
        comp=refresh_competition_state(c,raw)
        item=dict(comp)
        item['participants']=c.execute('SELECT COUNT(*) FROM competition_entries WHERE competition_id=?',(item['id'],)).fetchone()[0]
        item['entries']=c.execute('SELECT e.*,u.display_name FROM competition_entries e JOIN users u ON u.id=e.user_id WHERE e.competition_id=? ORDER BY e.score DESC,e.completion_seconds,e.joined_at',(item['id'],)).fetchall()
        item['questions']=c.execute('SELECT * FROM competition_questions WHERE competition_id=? ORDER BY position,id',(item['id'],)).fetchall()
        item['my_entry']=c.execute('SELECT * FROM competition_entries WHERE competition_id=? AND user_id=?',(item['id'],g.user['id'])).fetchone()
        item['seconds_left']=seconds_left(item['started_at'],item['duration_minutes']) if item['started_at'] and item['status']=='open' else None
        item['rankings']=competition_rankings(c,item['id'],item['kind'])
        rows.append(item)
    mine=c.execute('SELECT e.*,x.title AS competition_title FROM competition_entries e JOIN competitions x ON x.id=e.competition_id WHERE e.user_id=? ORDER BY e.id DESC',(g.user['id'],)).fetchall()
    return render_template('competitions.html',competitions=rows,mine=mine)

@app.route('/competitions/<int:competition_id>/room')
@login_required
def competition_room(competition_id):
    c=get_db(); comp=c.execute('SELECT * FROM competitions WHERE id=?',(competition_id,)).fetchone()
    entry=c.execute('SELECT * FROM competition_entries WHERE competition_id=? AND user_id=?',(competition_id,g.user['id'])).fetchone()
    # The private room belongs to registered participants only; organizer management stays on the manage page.
    if not comp or not entry: abort(404)
    comp=refresh_competition_state(c,comp)
    questions=c.execute('SELECT * FROM competition_questions WHERE competition_id=? ORDER BY position,id',(competition_id,)).fetchall()
    response=make_response(render_template('competition_room.html',competition=comp,entry=entry,questions=questions,payload=competition_room_payload(c,comp)))
    response.headers['Cache-Control']='no-store, private, max-age=0'
    return response

@app.route('/competitions/<int:competition_id>/state')
@login_required
def competition_state(competition_id):
    c=get_db(); comp=c.execute('SELECT * FROM competitions WHERE id=?',(competition_id,)).fetchone()
    if not comp or not c.execute('SELECT 1 FROM competition_entries WHERE competition_id=? AND user_id=?',(competition_id,g.user['id'])).fetchone(): abort(404)
    comp=refresh_competition_state(c,comp); payload=competition_room_payload(c,comp); c.commit()
    response=jsonify(payload); response.headers['Cache-Control']='no-store, private, max-age=0'; return response

@app.route('/competitions/<int:competition_id>/room/messages',methods=['POST'])
@login_required
def competition_room_message(competition_id):
    c=get_db()
    if not c.execute('SELECT 1 FROM competition_entries WHERE competition_id=? AND user_id=?',(competition_id,g.user['id'])).fetchone(): abort(404)
    comp=c.execute('SELECT status,started_at FROM competitions WHERE id=?',(competition_id,)).fetchone()
    if not comp: abort(404)
    message=request.form.get('message','').strip()
    if not message or len(message)>500: return jsonify({'ok':False,'error':'Message de 1 à 500 caractères requis.'}),400
    cur=c.execute('INSERT INTO competition_room_messages(competition_id,user_id,message,created_at) VALUES(?,?,?,?)',(competition_id,g.user['id'],message,now()))
    log_action('competition_room_message','competition',competition_id,f'message_id={cur.lastrowid}'); c.commit()
    return jsonify({'ok':True,'id':cur.lastrowid})

@app.route('/competitions/<int:competition_id>/manage', methods=['GET','POST'])
@roles_required('owner','admin','teacher')
def manage_competition(competition_id):
    c=get_db(); comp=c.execute('SELECT * FROM competitions WHERE id=?',(competition_id,)).fetchone()
    if not comp: abort(404)
    if g.user['role'] not in ('owner','admin') and comp['created_by']!=g.user['id']: abort(403)
    if request.method=='POST':
        action=request.form.get('action','add_question')
        if action=='open':
            count=c.execute('SELECT COUNT(*) FROM competition_questions WHERE competition_id=?',(competition_id,)).fetchone()[0]
            if count<1: flash('Ajoute au moins une question avant d’ouvrir la compétition.','danger')
            elif comp['started_at']: flash('Cette compétition a déjà commencé et ne peut pas être réouverte.','warning')
            else:
                c.execute("UPDATE competitions SET status='open' WHERE id=?",(competition_id,)); log_action('competition_opened','competition',competition_id,comp['title']); c.commit(); flash('Inscriptions ouvertes. Le chronomètre attend le bouton START du responsable.','success'); return redirect(url_for('manage_competition',competition_id=competition_id))
        elif action=='start':
            latest=c.execute('SELECT * FROM competitions WHERE id=?',(competition_id,)).fetchone()
            count=c.execute('SELECT COUNT(*) FROM competition_questions WHERE competition_id=?',(competition_id,)).fetchone()[0]
            participants=c.execute('SELECT user_id FROM competition_entries WHERE competition_id=?',(competition_id,)).fetchall()
            scheduled=utc_datetime(latest['scheduled_start_at'])
            if latest['status']!='open': flash('Ouvre d’abord les inscriptions avant de lancer la compétition.','warning')
            elif latest['started_at']: flash('La compétition a déjà été lancée.','info')
            elif count<1: flash('Ajoute au moins une question avant de lancer START.','danger')
            elif not participants: flash('Il faut au moins un participant inscrit.','warning')
            elif scheduled and datetime.now(timezone.utc)<scheduled: flash('Le départ est programmé plus tard. Le bouton START sera disponible à l’heure prévue.','warning')
            else:
                started=now(); transition=c.execute("UPDATE competitions SET started_at=? WHERE id=? AND started_at='' AND status='open'",(started,competition_id))
                if transition.rowcount==0:
                    flash('Un autre clic a déjà lancé cette compétition.','info')
                else:
                    for participant in participants:
                        try: create_notification(c,participant['user_id'],'competition_started','La compétition a commencé',f"Le responsable a lancé « {latest['title']} ». Tu disposes de {latest['duration_minutes']} minutes.",url_for('competition_room',competition_id=competition_id),f'competition-started:{competition_id}:{participant["user_id"]}')
                        except Exception: pass
                    log_action('competition_started','competition',competition_id,f'duration={latest["duration_minutes"]}; participants={len(participants)}'); c.commit(); flash('START confirmé : le chronomètre commun a démarré.','success')
            return redirect(url_for('manage_competition',competition_id=competition_id))
        elif action=='close':
            if comp['started_at']: flash('Une compétition en cours ne peut pas être arrêtée depuis ce bouton. Laisse le chronomètre la terminer.','warning')
            else: c.execute("UPDATE competitions SET status='closed' WHERE id=?",(competition_id,)); c.commit(); flash('Compétition fermée.','success')
            return redirect(url_for('manage_competition',competition_id=competition_id))
        else:
            if comp['started_at']:
                flash('Les questions sont verrouillées dès le début de la compétition.','warning'); return redirect(url_for('manage_competition',competition_id=competition_id))
            prompt=request.form.get('prompt','').strip()[:3000]; requested_type=request.form.get('question_type','mcq'); qtype=requested_type; explanation=request.form.get('explanation','').strip()[:2000]
            try: points=max(.1,min(100,float(request.form.get('points','1'))))
            except ValueError: points=1
            if requested_type=='order': qtype='short'
            if qtype not in ('mcq','numeric','short'): qtype='mcq'
            options=[]; correct=''
            if requested_type=='order':
                options=[line.strip()[:300] for line in request.form.get('order_items','').splitlines() if line.strip()][:20]
                correct=json.dumps(options,ensure_ascii=False)
                if len(options)<2 or len(set(x.casefold() for x in options))!=len(options): prompt=''
            elif qtype=='mcq':
                raw=[request.form.get(f'option{i}','').strip()[:500] for i in range(1,5)]
                options=[x for x in raw if x]; choice=request.form.get('correct_option','')
                if len(options)<2 or choice not in ('1','2','3','4') or not raw[int(choice)-1]: prompt=''
                else: correct=raw[int(choice)-1]
            else: correct=request.form.get('correct_answer','').strip()[:500]
            if not prompt or not correct: flash('Complète l’énoncé, les options et la bonne réponse.','danger')
            else:
                pos=c.execute('SELECT COALESCE(MAX(position),0)+1 FROM competition_questions WHERE competition_id=?',(competition_id,)).fetchone()[0]
                c.execute('INSERT INTO competition_questions(competition_id,prompt,question_type,options_json,correct_json,explanation,points,position) VALUES(?,?,?,?,?,?,?,?)',(competition_id,prompt,qtype,json.dumps(options,ensure_ascii=False),json.dumps(correct,ensure_ascii=False),explanation,points,pos))
                log_action('competition_question_created','competition',competition_id,qtype); c.commit(); flash('Question ajoutée.','success')
        return redirect(url_for('manage_competition',competition_id=competition_id))
    questions=c.execute('SELECT * FROM competition_questions WHERE competition_id=? ORDER BY position,id',(competition_id,)).fetchall()
    participants_count=c.execute('SELECT COUNT(*) FROM competition_entries WHERE competition_id=?',(competition_id,)).fetchone()[0]
    return render_template('competition_manage.html',competition=comp,questions=questions,participants_count=participants_count)

@app.route('/competitions/<int:competition_id>/questions/<int:question_id>/delete', methods=['POST'])
@roles_required('owner','admin','teacher')
def delete_competition_question(competition_id,question_id):
    c=get_db(); comp=c.execute('SELECT * FROM competitions WHERE id=?',(competition_id,)).fetchone()
    if not comp: abort(404)
    if g.user['role'] not in ('owner','admin') and comp['created_by']!=g.user['id']: abort(403)
    if comp['started_at']: flash('Les questions sont verrouillées depuis le début de la compétition.','warning'); return redirect(url_for('manage_competition',competition_id=competition_id))
    c.execute('DELETE FROM competition_questions WHERE id=? AND competition_id=?',(question_id,competition_id)); log_action('competition_question_deleted','competition',competition_id,f'question={question_id}'); c.commit()
    flash('Question supprimée.','success'); return redirect(url_for('manage_competition',competition_id=competition_id))

@app.route('/competitions/<int:competition_id>/join',methods=['POST'])
@login_required
def competition_join(competition_id):
    c=get_db()
    # Serialise concurrent join attempts so that the global and team capacity limits
    # cannot be exceeded by two requests arriving at the same time.
    try:
        c.execute('BEGIN IMMEDIATE')
        comp=c.execute("SELECT * FROM competitions WHERE id=? AND status='open'",(competition_id,)).fetchone()
        if not comp or comp['started_at']:
            c.rollback(); abort(404)
        if comp['created_by']==g.user['id']:
            c.rollback(); flash('Le responsable organise cette compétition et ne peut pas s’inscrire comme concurrent.','warning'); return redirect(url_for('competitions'))
        if c.execute('SELECT 1 FROM competition_entries WHERE competition_id=? AND user_id=?',(competition_id,g.user['id'])).fetchone():
            c.rollback(); return redirect(url_for('competition_room',competition_id=competition_id))
        count=c.execute('SELECT COUNT(*) FROM competition_entries WHERE competition_id=?',(competition_id,)).fetchone()[0]
        if count>=int(comp['max_participants'] or 100):
            c.rollback(); flash('La capacité maximale de cette compétition est atteinte.','warning'); return redirect(url_for('competitions'))
        team=request.form.get('team_name','').strip()[:80] if comp['kind']=='team' else ''
        if comp['kind']=='team' and not team:
            c.rollback(); flash('Choisis un nom d’équipe pour participer.','warning'); return redirect(url_for('competitions'))
        if comp['kind']=='team':
            team_count=c.execute('SELECT COUNT(*) FROM competition_entries WHERE competition_id=? AND lower(team_name)=lower(?)',(competition_id,team)).fetchone()[0]
            if team_count>=int(comp['team_size'] or 4):
                c.rollback(); flash('Cette équipe est complète. Choisis un autre nom d’équipe.','warning'); return redirect(url_for('competitions'))
        c.execute('INSERT INTO competition_entries(competition_id,user_id,team_name,joined_at) VALUES(?,?,?,?)',(competition_id,g.user['id'],team,now()))
        log_action('competition_joined','competition',competition_id,f'kind={comp["kind"]}; team={team}')
        try: create_notification(c,comp['created_by'],'competition_participant_joined','Nouvelle participation',f'{g.user["display_name"]} a rejoint « {comp["title"]} ».',url_for('manage_competition',competition_id=competition_id),f'competition-join:{competition_id}:{g.user["id"]}')
        except Exception: pass
        c.commit()
    except Exception:
        if c.in_transaction: c.rollback()
        raise
    flash('Inscription confirmée. Le salon est réservé aux participants.','success')
    return redirect(url_for('competition_room',competition_id=competition_id))

@app.route('/competitions/<int:competition_id>/submit',methods=['POST'])
@login_required
def competition_submit(competition_id):
    c=get_db(); comp=c.execute('SELECT * FROM competitions WHERE id=?',(competition_id,)).fetchone(); entry=c.execute('SELECT * FROM competition_entries WHERE competition_id=? AND user_id=?',(competition_id,g.user['id'])).fetchone()
    if not comp or not entry: abort(403)
    if entry['submitted_at']:
        flash('Ta participation a déjà été envoyée. Le résultat reste consultable.','info'); return redirect(url_for('competition_result',competition_id=competition_id))
    comp=refresh_competition_state(c,comp)
    if not comp['started_at']:
        flash('Le responsable n’a pas encore lancé START. Le chronomètre n’a pas commencé.','warning'); return redirect(url_for('competition_room',competition_id=competition_id))
    if comp['status']=='completed' or seconds_left(comp['started_at'],comp['duration_minutes'])==0:
        refresh_competition_state(c,comp); c.commit(); flash('Le temps de la compétition est écoulé.','warning'); return redirect(url_for('competition_room',competition_id=competition_id))
    completion=elapsed_seconds(comp['started_at'],now())
    questions=c.execute('SELECT * FROM competition_questions WHERE competition_id=? ORDER BY position,id',(competition_id,)).fetchall()
    if questions:
        responses={}; score=0.0; maximum=0.0; feedback=[]
        for q in questions:
            submitted=request.form.get(f'question_{q["id"]}','').strip()[:1000]; responses[str(q['id'])]=submitted
            try: expected=json.loads(q['correct_json'])
            except Exception: expected=q['correct_json']
            correct=False
            if q['question_type']=='numeric':
                try: correct=abs(float(submitted.replace(',','.'))-float(expected))<1e-6
                except (ValueError,TypeError): correct=False
            else: correct=submitted.casefold().strip()==str(expected).casefold().strip()
            maximum+=float(q['points'])
            if correct: score+=float(q['points'])
            feedback.append({'id':q['id'],'prompt':q['prompt'],'correct':correct,'expected':expected,'explanation':q['explanation'],'points':q['points'],'awarded':q['points'] if correct else 0})
        percent=round(score/maximum*100,2) if maximum else 0
        payload={'responses':responses,'feedback':feedback,'score':score,'maximum':maximum,'percent':percent}
        c.execute('UPDATE competition_entries SET submission=?,score=?,submitted_at=?,completion_seconds=? WHERE id=?',(json.dumps(payload,ensure_ascii=False),percent,now(),completion,entry['id']))
        if percent>=50:
            award_xp(g.user['id'],comp['reward_xp'],'competition_completed','competition',competition_id)
            if comp['reward_tokens']:
                try:
                    c.execute('INSERT INTO token_ledger(user_id,amount,reason,reference_type,reference_id,created_at) VALUES(?,?,?,?,?,?)',(g.user['id'],comp['reward_tokens'],'competition_reward','competition',competition_id,now()))
                    c.execute('UPDATE users SET token_balance=token_balance+? WHERE id=?',(comp['reward_tokens'],g.user['id']))
                except sqlite3.IntegrityError: pass
        flash(f'Quiz terminé : {score:g}/{maximum:g} points ({percent:g} %). Consulte le résumé de ta participation.','success')
    else:
        answer=request.form.get('submission','').strip()[:10000]
        c.execute('UPDATE competition_entries SET submission=?,submitted_at=?,completion_seconds=? WHERE id=?',(answer,now(),completion,entry['id'])); flash('Ta contribution a été enregistrée.','success')
    log_action('competition_submission_saved','competition',competition_id,f'elapsed_seconds={completion:.1f}; submission content omitted'); c.commit(); return redirect(url_for('competition_result',competition_id=competition_id))

@app.route('/competitions/<int:competition_id>/result')
@login_required
def competition_result(competition_id):
    c=get_db(); comp=c.execute('SELECT * FROM competitions WHERE id=?',(competition_id,)).fetchone(); entry=c.execute('SELECT * FROM competition_entries WHERE competition_id=? AND user_id=?',(competition_id,g.user['id'])).fetchone()
    if not comp or not entry: abort(404)
    payload={}
    try: payload=json.loads(entry['submission'] or '{}')
    except (ValueError,TypeError): payload={}
    return render_template('competition_result.html',competition=comp,entry=entry,payload=payload)

@app.route('/competitions/<int:competition_id>/grade/<int:user_id>',methods=['POST'])
@roles_required('owner','admin','teacher')
def competition_grade(competition_id,user_id):
    try: score=max(0,min(100,float(request.form.get('score','0'))))
    except ValueError: abort(400)
    c=get_db(); comp=c.execute('SELECT * FROM competitions WHERE id=?',(competition_id,)).fetchone(); entry=c.execute('SELECT * FROM competition_entries WHERE competition_id=? AND user_id=?',(competition_id,user_id)).fetchone()
    if not comp or not entry: abort(404)
    if g.user['role'] not in ('owner','admin') and comp['created_by']!=g.user['id']: abort(403)
    c.execute('UPDATE competition_entries SET score=? WHERE id=?',(score,entry['id']))
    if score>=50:
        award_xp(user_id,comp['reward_xp'],'competition_completed','competition',competition_id)
        if comp['reward_tokens']:
            try:
                c.execute('INSERT INTO token_ledger(user_id,amount,reason,reference_type,reference_id,created_at) VALUES(?,?,?,?,?,?)',(user_id,comp['reward_tokens'],'competition_reward','competition',competition_id,now())); c.execute('UPDATE users SET token_balance=token_balance+? WHERE id=?',(comp['reward_tokens'],user_id))
            except sqlite3.IntegrityError: pass
    log_action('competition_graded','competition',competition_id,f'user={user_id}; score={score}'); c.commit(); flash('Résultat enregistré.','success'); return redirect(url_for('competitions'))

def video_presentation(raw_url):
    """Return a safe presentation descriptor for supported video URLs."""
    raw_url = (raw_url or '').strip()
    parsed = urlparse(raw_url)
    if parsed.scheme != 'https' or not parsed.hostname:
        return {'kind': 'link', 'url': raw_url, 'embed_url': ''}
    host = (parsed.hostname or '').lower().removeprefix('www.')
    if host in {'youtube.com', 'm.youtube.com', 'youtu.be', 'youtube-nocookie.com'}:
        video_id = ''
        if host == 'youtu.be': video_id = parsed.path.strip('/').split('/')[0]
        elif parsed.path == '/watch': video_id = parse_qs(parsed.query).get('v', [''])[0]
        elif parsed.path.startswith(('/embed/', '/shorts/')): video_id = parsed.path.split('/')[2] if len(parsed.path.split('/')) > 2 else ''
        if video_id and all(ch.isalnum() or ch in '-_' for ch in video_id):
            return {'kind': 'embed', 'url': raw_url, 'embed_url': f'https://www.youtube-nocookie.com/embed/{video_id}'}
    if host in {'vimeo.com', 'player.vimeo.com'}:
        parts = [part for part in parsed.path.split('/') if part]
        video_id = parts[-1] if parts else ''
        if video_id.isdigit():
            return {'kind': 'embed', 'url': raw_url, 'embed_url': f'https://player.vimeo.com/video/{video_id}'}
    if Path(parsed.path).suffix.lower() in {'.mp4', '.webm', '.ogv', '.ogg'}:
        return {'kind': 'file', 'url': raw_url, 'embed_url': ''}
    return {'kind': 'link', 'url': raw_url, 'embed_url': ''}


@app.route('/elections',methods=['GET','POST'])
@login_required
def elections():
    c=get_db()
    if request.method=='POST':
        if g.user['role']!='owner': abort(403)
        title=request.form.get('title','').strip()[:140]; kind=request.form.get('kind','teacher')
        if kind not in ('teacher','learner'): abort(400)
        starts=request.form.get('starts_at','').strip(); ends=request.form.get('ends_at','').strip()
        try:
            start_dt=datetime.fromisoformat(starts); end_dt=datetime.fromisoformat(ends)
            if start_dt.tzinfo is None: start_dt=start_dt.replace(tzinfo=timezone.utc)
            if end_dt.tzinfo is None: end_dt=end_dt.replace(tzinfo=timezone.utc)
        except ValueError:
            flash('Les dates de l’élection sont invalides.','danger'); return redirect(url_for('elections'))
        if len(title)<3 or end_dt<=start_dt:
            flash('Le titre doit être renseigné et la fin doit suivre le début.','danger'); return redirect(url_for('elections'))
        cur=c.execute("INSERT INTO campus_elections(title,kind,starts_at,ends_at,status,created_by,created_at) VALUES(?,?,?,?, 'open',?,?)",(title,kind,start_dt.isoformat(),end_dt.isoformat(),g.user['id'],now()))
        log_action('election_created','election',cur.lastrowid,title); c.commit(); flash('Élection publiée.','success'); return redirect(url_for('elections'))
    rows=c.execute("SELECT e.*,(SELECT COUNT(*) FROM election_votes v WHERE v.election_id=e.id) AS vote_count FROM campus_elections e ORDER BY e.id DESC").fetchall()
    elections_data=[]
    for e in rows:
        role_condition="u.role='teacher' AND EXISTS(SELECT 1 FROM tutor_profiles p WHERE p.user_id=u.id AND p.status='approved')" if e['kind']=='teacher' else "u.role='learner'"
        candidates=c.execute(f"SELECT u.id,u.display_name,(SELECT COUNT(*) FROM election_votes v WHERE v.election_id=? AND v.candidate_id=u.id) AS votes FROM users u WHERE u.status='approved' AND {role_condition} ORDER BY votes DESC,u.display_name",(e['id'],)).fetchall()
        voted=c.execute('SELECT candidate_id FROM election_votes WHERE election_id=? AND voter_id=?',(e['id'],g.user['id'])).fetchone()
        elections_data.append({'row':e,'candidates':candidates,'voted':voted})
    return render_template('elections.html',elections=elections_data)

@app.route('/elections/<int:election_id>/vote',methods=['POST'])
@login_required
def vote_election(election_id):
    c=get_db(); election=c.execute("SELECT * FROM campus_elections WHERE id=? AND status='open'",(election_id,)).fetchone()
    if not election: abort(404)
    current=datetime.now(timezone.utc)
    if current<parse_dt(election['starts_at']) or current>parse_dt(election['ends_at']):
        flash('Cette élection n’est pas dans sa période de vote.','warning'); return redirect(url_for('elections'))
    try: candidate_id=int(request.form.get('candidate_id','0'))
    except ValueError: abort(400)
    if election['kind']=='teacher': candidate=c.execute("SELECT u.id FROM users u JOIN tutor_profiles p ON p.user_id=u.id WHERE u.id=? AND u.status='approved' AND u.role='teacher' AND p.status='approved'",(candidate_id,)).fetchone()
    else: candidate=c.execute("SELECT id FROM users WHERE id=? AND status='approved' AND role='learner'",(candidate_id,)).fetchone()
    if not candidate: abort(400)
    try:
        c.execute('INSERT INTO election_votes(election_id,voter_id,candidate_id,created_at) VALUES(?,?,?,?)',(election_id,g.user['id'],candidate_id,now()))
        log_action('election_vote_cast','election',election_id,'vote recorded'); c.commit(); flash('Vote enregistré. Un seul vote par compte est autorisé.','success')
    except sqlite3.IntegrityError:
        c.rollback(); flash('Tu as déjà voté pour cette élection.','warning')
    return redirect(url_for('elections'))

@app.route('/media')
@login_required
def media_room():
    c=get_db(); rows=c.execute("SELECT m.*,co.title AS course_title FROM media_items m LEFT JOIN courses co ON co.id=m.course_id ORDER BY m.id DESC").fetchall(); visible=[]
    for item in rows:
        if g.user['role'] in ('owner','admin') or (item['course_id'] and c.execute('SELECT 1 FROM courses co WHERE co.id=? AND (co.teacher_id=? OR (co.status=\'published\' AND (co.access_type=\'open\' OR EXISTS(SELECT 1 FROM enrollments e WHERE e.course_id=co.id AND e.user_id=?))))',(item['course_id'],g.user['id'],g.user['id'])).fetchone()): visible.append(item)
    return render_template('media.html',items=[dict(item, video=video_presentation(item['media_url'])) for item in visible])

@app.route('/media/new',methods=['POST'])
@roles_required('owner','admin','teacher')
def media_new():
    title=request.form.get('title','').strip()[:140]; url=request.form.get('media_url','').strip()[:1000]; desc=request.form.get('description','').strip()[:1000]
    from urllib.parse import urlparse
    parsed=urlparse(url)
    if not title or parsed.scheme!='https' or not parsed.netloc: flash('Utilise une URL HTTPS valide.','danger'); return redirect(url_for('media_room'))
    try: course_id=int(request.form.get('course_id','0')) or None
    except ValueError: course_id=None
    c=get_db()
    if course_id:
        course=c.execute('SELECT * FROM courses WHERE id=?',(course_id,)).fetchone()
        if not course or not can_manage_course(course, 'manage_resources'): abort(403)
    cur=c.execute('INSERT INTO media_items(course_id,title,media_url,description,created_by,created_at) VALUES(?,?,?,?,?,?)',(course_id,title,url,desc,g.user['id'],now())); log_action('media_item_added','media',cur.lastrowid,title); c.commit(); flash('Vidéo ajoutée. Les droits d’accès dépendent du cours lié.','success'); return redirect(url_for('media_room'))

@app.route('/tutor/profile',methods=['GET','POST'])
@roles_required('teacher','owner')
def tutor_profile():
    c=get_db(); row=c.execute('SELECT * FROM tutor_profiles WHERE user_id=?',(g.user['id'],)).fetchone()
    if request.method=='POST':
        headline=request.form.get('headline','').strip()[:160]; subjects=request.form.get('subjects','').strip()[:500]; bio=request.form.get('bio','').strip()[:4000]; quals=request.form.get('qualifications','').strip()[:2000]
        status='pending_review'
        stamp=now(); c.execute('INSERT INTO tutor_profiles(user_id,headline,subjects,bio,qualifications,status,updated_at) VALUES(?,?,?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET headline=excluded.headline,subjects=excluded.subjects,bio=excluded.bio,qualifications=excluded.qualifications,status=excluded.status,updated_at=excluded.updated_at',(g.user['id'],headline,subjects,bio,quals,status,stamp)); notify_owner_action(c,f'approval-tutor:{g.user['id']}:{stamp}','Profil de tuteur à valider',f"{g.user['display_name']} a soumis son profil de tuteur.",url_for('admin_tutor_profiles')); log_action('tutor_profile_submitted','tutor_profile',g.user['id'],''); c.commit(); flash('Profil envoyé pour validation.','success'); return redirect(url_for('tutor_profile'))
    documents=c.execute('SELECT status,submitted_at,review_note FROM tutor_private_documents WHERE tutor_id=?',(g.user['id'],)).fetchone()
    return render_template('tutor_profile.html',profile=row,documents=documents)

TUTOR_SORTS = {'note': 'Mieux notés', 'nouveau': 'Plus récents', 'nom': 'Ordre alphabétique'}
TUTOR_PUBLIC_PAGE_SIZE = 12

def _fold_text(value):
    """Lowercase and strip accents so that « mathematiques » finds « Mathématiques »."""
    import unicodedata
    decomposed = unicodedata.normalize('NFKD', str(value or '').casefold())
    return ''.join(ch for ch in decomposed if not unicodedata.combining(ch))

def _split_subjects(text):
    labels, seen = [], set()
    for part in re.split(r'[,;/\n•·|]+', text or ''):
        label = part.strip(' .-–—')
        key = _fold_text(label)
        if 2 <= len(label) <= 40 and key not in seen:
            seen.add(key); labels.append(label)
    return labels

def _tutor_directory_query(q='', matiere='', tri='note', page=1, per_page=TUTOR_PUBLIC_PAGE_SIZE):
    """Approved tutors only, filtered/sorted in Python (profiles are few and free-text)."""
    rows = get_db().execute("SELECT p.*,u.display_name,COALESCE((SELECT AVG(rating) FROM tutor_ratings r WHERE r.tutor_id=u.id),0) AS avg_rating,(SELECT COUNT(*) FROM tutor_ratings r WHERE r.tutor_id=u.id) AS rating_count FROM tutor_profiles p JOIN users u ON u.id=p.user_id WHERE p.status='approved' AND u.status='approved'").fetchall()
    counts, labels = {}, {}
    for row in rows:
        for label in _split_subjects(row['subjects']):
            key = _fold_text(label); counts[key] = counts.get(key, 0) + 1; labels.setdefault(key, label)
    chips = [labels[k] for k in sorted(counts, key=lambda k: (-counts[k], k))[:12]]
    needle, subject = _fold_text(q).strip(), _fold_text(matiere).strip()
    selected = []
    for row in rows:
        if subject and subject not in _fold_text(row['subjects']): continue
        if needle and needle not in _fold_text(' '.join((row['display_name'] or '', row['headline'] or '', row['subjects'] or '', row['bio'] or ''))): continue
        selected.append(row)
    if tri == 'nom': selected.sort(key=lambda r: _fold_text(r['display_name']))
    elif tri == 'nouveau': selected.sort(key=lambda r: r['updated_at'] or '', reverse=True)
    else: selected.sort(key=lambda r: (-float(r['avg_rating'] or 0), -int(r['rating_count'] or 0), _fold_text(r['display_name'])))
    total = len(selected); pages = max(1, math.ceil(total / per_page)); page = min(max(1, page), pages)
    return {'tutors': selected[(page - 1) * per_page: page * per_page], 'total': total, 'chips': chips, 'page': page, 'pages': pages}

def _tutor_filter_args():
    tri = request.args.get('tri', 'note')
    try: page = int(request.args.get('page', '1'))
    except ValueError: page = 1
    return request.args.get('q', '').strip()[:80], request.args.get('matiere', '').strip()[:40], tri if tri in TUTOR_SORTS else 'note', page

@app.route('/professeurs')
def public_tutors():
    """Public catalogue: only validated profiles, and only the fields tutors wrote for display."""
    q, matiere, tri, page = _tutor_filter_args()
    data = _tutor_directory_query(q, matiere, tri, page)
    return render_template('public_tutors.html', q=q, matiere=matiere, tri=tri, sorts=TUTOR_SORTS, **data)

@app.route('/tutors')
@login_required
def tutors_directory():
    q, matiere, tri, page = _tutor_filter_args()
    data = _tutor_directory_query(q, matiere, tri, page, per_page=100)
    mine={r['tutor_id']:r for r in get_db().execute('SELECT tutor_id,rating,review FROM tutor_ratings WHERE reviewer_id=?',(g.user['id'],)).fetchall()}
    return render_template('tutors.html',my_ratings=mine,q=q,matiere=matiere,tri=tri,sorts=TUTOR_SORTS,**data)

@app.route('/tutors/<int:user_id>/rate',methods=['POST'])
@login_required
def rate_tutor(user_id):
    if user_id==g.user['id']: abort(400)
    c=get_db(); tutor=c.execute("SELECT u.id FROM users u JOIN tutor_profiles p ON p.user_id=u.id WHERE u.id=? AND u.status='approved' AND p.status='approved' AND u.role IN ('teacher','owner','admin')",(user_id,)).fetchone()
    if not tutor: abort(404)
    try: rating=int(request.form.get('rating','5'))
    except ValueError: abort(400)
    if rating<1 or rating>5: abort(400)
    review=request.form.get('review','').strip()[:800]
    c.execute('INSERT INTO tutor_ratings(tutor_id,reviewer_id,rating,review,created_at) VALUES(?,?,?,?,?) ON CONFLICT(tutor_id,reviewer_id) DO UPDATE SET rating=excluded.rating,review=excluded.review,created_at=excluded.created_at',(user_id,g.user['id'],rating,review,now()))
    aggregate=c.execute('SELECT AVG(rating) avg_rating,COUNT(*) rating_count FROM tutor_ratings WHERE tutor_id=?',(user_id,)).fetchone()
    if aggregate['rating_count']>=5 and aggregate['avg_rating']>=4.5: award_profile_badge(user_id,'highly_rated_tutor','Tuteur apprécié','Au moins cinq avis, avec une moyenne de 4,5/5 ou plus.')
    log_action('tutor_rated','tutor',user_id,f'rating={rating}'); c.commit(); flash('Évaluation du tuteur enregistrée.','success'); return redirect(url_for('tutors_directory'))

@app.route('/admin/tutors/<int:user_id>/review',methods=['POST'])
@admin_permission_required('manage_tutor_profiles')
def review_tutor_profile(user_id):
    decision=request.form.get('decision')
    if decision not in ('approve','reject'): abort(400)
    c=get_db(); row=c.execute('SELECT * FROM tutor_profiles WHERE user_id=?',(user_id,)).fetchone()
    if not row: abort(404)
    c.execute('UPDATE tutor_profiles SET status=? WHERE user_id=?',('approved' if decision=='approve' else 'rejected',user_id))
    if decision=='approve': award_profile_badge(user_id,'verified_tutor','Tuteur vérifié','Profil de tuteur validé par le propriétaire.')
    log_action('tutor_profile_reviewed','tutor_profile',user_id,decision); c.commit(); flash('Profil traité.','success'); return redirect(url_for('admin'))

@app.route('/assignments')
@login_required
def assignments():
    c=get_db(); rows=c.execute("SELECT a.*,co.title AS course_title,u.display_name AS teacher_name,(SELECT score FROM assignment_submissions s WHERE s.assignment_id=a.id AND s.user_id=?) AS my_score,(SELECT id FROM assignment_submissions s WHERE s.assignment_id=a.id AND s.user_id=?) AS submission_id FROM assignments a JOIN courses co ON co.id=a.course_id JOIN users u ON u.id=a.created_by WHERE a.status='published' AND (a.quiz_id IS NULL OR EXISTS(SELECT 1 FROM quizzes q WHERE q.id=a.quiz_id AND q.status='published')) ORDER BY a.due_at,a.id DESC",(g.user['id'],g.user['id'])).fetchall()
    visible=[]
    for row in rows:
        course=c.execute('SELECT * FROM courses WHERE id=?',(row['course_id'],)).fetchone()
        if course and can_access_course(course): visible.append(row)
    own=c.execute("SELECT a.*,co.title AS course_title FROM assignments a JOIN courses co ON co.id=a.course_id WHERE a.created_by=? AND a.status<>'archived' ORDER BY a.id DESC",(g.user['id'],)).fetchall() if g.user['role'] in ('owner','admin','teacher') else []
    return render_template('assignments.html',assignments=visible,own=own)

@app.route('/assignments/new',methods=['GET','POST'])
@roles_required('owner','admin','teacher')
def assignment_new():
    c=get_db()
    if g.user['role']=='owner' or (g.user['role']=='admin' and admin_has_permission('manage_courses')):
        courses=c.execute('SELECT * FROM courses ORDER BY title').fetchall()
    elif g.user['role']=='admin':
        courses=c.execute("SELECT * FROM courses WHERE status='published' ORDER BY title").fetchall()
    else:
        courses=c.execute('SELECT * FROM courses WHERE teacher_id=? ORDER BY title',(g.user['id'],)).fetchall()
    if request.method=='POST':
        try: cid=int(request.form.get('course_id','0')); points=max(1,min(1000,float(request.form.get('max_points','20'))))
        except ValueError: abort(400)
        title=request.form.get('title','').strip()[:140]; instructions=request.form.get('instructions','').strip()[:10000]; status='published' if request.form.get('action')=='publish' else 'draft'
        course=c.execute('SELECT * FROM courses WHERE id=?',(cid,)).fetchone()
        if not course or not can_manage_course(course, 'manage_assignments'): abort(403)
        if g.user['role']=='admin' and not admin_has_permission('manage_courses') and course['status']!='published': abort(403)
        if len(title)<3 or len(instructions)<10: flash('Titre et consignes sont obligatoires.','danger')
        else:
            quiz_status='draft'
            qcur=c.execute('INSERT INTO quizzes(course_id,title,instructions,duration_minutes,max_attempts,pass_percent,status,created_at) VALUES(?,?,?,?,?,?,?,?)',(cid,'Devoir auto-corrigé — '+title,instructions,45,1,50,quiz_status,now()))
            cur=c.execute('INSERT INTO assignments(course_id,title,instructions,due_at,max_points,status,created_by,created_at,quiz_id) VALUES(?,?,?,?,?,?,?,?,?)',(cid,title,instructions,request.form.get('due_at','')[:40],points,status,g.user['id'],now(),qcur.lastrowid)); log_action('assignment_created','assignment',cur.lastrowid,title); c.commit(); flash('Devoir créé sous forme de quiz auto-corrigé. Ajoute les questions et réponses attendues avant de le diffuser.', 'success'); return redirect(url_for('edit_quiz',quiz_id=qcur.lastrowid))
    return render_template('assignment_form.html',courses=courses)

@app.route('/assignments/<int:assignment_id>/submit',methods=['POST'])
@login_required
def assignment_submit(assignment_id):
    c=get_db(); a=c.execute("SELECT a.*,co.status AS course_status,co.access_type,co.teacher_id,co.id AS course_id FROM assignments a JOIN courses co ON co.id=a.course_id WHERE a.id=? AND a.status='published'",(assignment_id,)).fetchone()
    if not a: abort(404)
    if not can_access_course({'teacher_id':a['teacher_id'],'course_status':a['course_status'],'access_type':a['access_type'],'course_id':a['course_id']}): abort(403)
    answer=request.form.get('answer_text','').strip()[:20000]
    if len(answer)<1: flash('Écris une réponse avant de rendre le devoir.','danger'); return redirect(url_for('assignments'))
    c.execute('INSERT INTO assignment_submissions(assignment_id,user_id,answer_text,submitted_at) VALUES(?,?,?,?) ON CONFLICT(assignment_id,user_id) DO UPDATE SET answer_text=excluded.answer_text,submitted_at=excluded.submitted_at,score=NULL,feedback=\'\',graded_by=NULL,graded_at=NULL',(assignment_id,g.user['id'],answer,now())); log_action('assignment_submitted','assignment',assignment_id,'answer text omitted'); c.commit(); flash('Devoir rendu.','success'); return redirect(url_for('assignments'))

@app.route('/assignments/<int:assignment_id>/grade/<int:user_id>',methods=['POST'])
@roles_required('owner','admin','teacher')
def assignment_grade(assignment_id,user_id):
    c=get_db(); a=c.execute('SELECT a.*,co.teacher_id FROM assignments a JOIN courses co ON co.id=a.course_id WHERE a.id=?',(assignment_id,)).fetchone()
    if not a: abort(404)
    if g.user['role'] not in ('owner','admin') and a['teacher_id']!=g.user['id']: abort(403)
    try: score=float(request.form.get('score','0'))
    except ValueError: abort(400)
    score=max(0,min(float(a['max_points']),score)); feedback=request.form.get('feedback','').strip()[:4000]
    cur=c.execute('UPDATE assignment_submissions SET score=?,feedback=?,graded_by=?,graded_at=? WHERE assignment_id=? AND user_id=?',(score,feedback,g.user['id'],now(),assignment_id,user_id))
    if not cur.rowcount: abort(404)
    log_action('assignment_graded','assignment',assignment_id,f'user={user_id}; score={score}'); c.commit(); flash('Correction enregistrée.','success'); return redirect(url_for('assignments'))

@app.route('/admin/versions/<int:course_id>')
@roles_required('owner')
def course_versions(course_id):
    rows=get_db().execute('SELECT v.*,u.display_name FROM course_versions v LEFT JOIN users u ON u.id=v.actor_id WHERE v.course_id=? ORDER BY v.id DESC',(course_id,)).fetchall(); return render_template('course_versions.html',course_id=course_id,versions=rows)



# Bibliothèque d'expériences virtuelles: 10 activités par domaine, sorties bornées et calculées côté serveur.
LAB_LIBRARY = {
    'mathematics': {'title': 'Mathématiques', 'subtitle': 'Calcul, fonctions et résolution', 'description': 'Explorer les outils mathématiques pas à pas', 'experiments': [
        {'slug': 'linear-function', 'title': 'Fonction affine', 'description': 'Calculer f(x)=ax+b à partir des paramètres.', 'calc': 'linear', 'formula': 'f(x)=a×x+b'},
        {'slug': 'quadratic-discriminant', 'title': 'Discriminant', 'description': 'Étudier Δ=b²−4ac pour une équation du second degré.', 'calc': 'discriminant', 'formula': 'Δ=b²−4ac'},
        {'slug': 'percentage', 'title': 'Pourcentages', 'description': 'Calculer un pourcentage d’une quantité.', 'calc': 'percent', 'formula': 'résultat=a×b/100'},
        {'slug': 'mean-values', 'title': 'Moyenne de valeurs', 'description': 'Calculer la moyenne de trois valeurs.', 'calc': 'mean', 'formula': '(a+b+c)/3'},
        {'slug': 'pythagoras', 'title': 'Théorème de Pythagore', 'description': 'Déterminer l’hypoténuse de deux côtés perpendiculaires.', 'calc': 'pythagoras', 'formula': '√(a²+b²)'},
        {'slug': 'circle-area', 'title': 'Aire d’un cercle', 'description': 'Calculer l’aire d’un cercle à partir du rayon.', 'calc': 'circle_area', 'formula': 'πr²'},
        {'slug': 'triangle-area', 'title': 'Aire d’un triangle', 'description': 'Calculer une aire à partir de la base et la hauteur.', 'calc': 'triangle_area', 'formula': '(base×hauteur)/2'},
        {'slug': 'probability', 'title': 'Probabilité simple', 'description': 'Exprimer a cas favorables sur b cas possibles en %.', 'calc': 'ratio_percent', 'formula': '100×a/b'},
        {'slug': 'sequence', 'title': 'Suite arithmétique', 'description': 'Calculer le terme n d’une suite arithmétique.', 'calc': 'arithmetic_sequence', 'formula': 'a+(n−1)×b (n=c)'},
        {'slug': 'distance-points', 'title': 'Distance dans le plan', 'description': 'Distance entre deux points exprimée avec deux écarts.', 'calc': 'pythagoras', 'formula': '√(a²+b²)'},
    ]},
    'physics': {'title': 'Physique', 'subtitle': 'Mécanique, électricité et ondes', 'description': 'Simulations numériques théoriques; les résultats ne remplacent pas un laboratoire réel', 'experiments': [
        {'slug': 'average-speed', 'title': 'Vitesse moyenne', 'description': 'Calculer distance divisée par durée.', 'calc': 'speed', 'formula': 'v=d/t'},
        {'slug': 'acceleration', 'title': 'Accélération moyenne', 'description': 'Calculer une variation de vitesse par unité de temps.', 'calc': 'acceleration', 'formula': 'a=(v₂−v₁)/t'},
        {'slug': 'force-newton', 'title': 'Deuxième loi de Newton', 'description': 'Estimer la force résultante.', 'calc': 'force', 'formula': 'F=m×a'},
        {'slug': 'mechanical-work', 'title': 'Travail mécanique', 'description': 'Travail d’une force constante alignée au déplacement.', 'calc': 'work', 'formula': 'W=F×d'},
        {'slug': 'kinetic-energy', 'title': 'Énergie cinétique', 'description': 'Estimer l’énergie liée à la masse et la vitesse.', 'calc': 'kinetic', 'formula': 'Ec=mv²/2'},
        {'slug': 'potential-energy', 'title': 'Énergie potentielle', 'description': 'Estimer l’énergie gravitationnelle.', 'calc': 'potential', 'formula': 'Ep=m×g×h'},
        {'slug': 'ohms-law', 'title': 'Loi d’Ohm', 'description': 'Calculer le courant à partir de tension et résistance.', 'calc': 'ohm', 'formula': 'I=U/R'},
        {'slug': 'electric-power', 'title': 'Puissance électrique', 'description': 'Puissance d’un dipôle dans un modèle simplifié.', 'calc': 'power', 'formula': 'P=U×I'},
        {'slug': 'pressure', 'title': 'Pression', 'description': 'Force rapportée à une surface.', 'calc': 'pressure', 'formula': 'p=F/S'},
        {'slug': 'frequency', 'title': 'Fréquence', 'description': 'Convertir une période en fréquence.', 'calc': 'frequency', 'formula': 'f=1/T'},
    ]},
    'chemistry': {'title': 'Chimie', 'subtitle': 'Concentrations et modèles moléculaires', 'description': 'Simulations virtuelles théoriques, sans protocole de manipulation réelle', 'experiments': [
        {'slug': 'concentration-mass', 'title': 'Concentration massique', 'description': 'Calculer une masse dissoute rapportée au volume final.', 'calc': 'ratio', 'formula': 'Cₘ=m/V'},
        {'slug': 'dilution', 'title': 'Dilution théorique', 'description': 'Comparer concentration initiale, volume prélevé et volume final.', 'calc': 'dilution', 'formula': 'C₂=C₁×V₁/V₂'},
        {'slug': 'density', 'title': 'Masse volumique', 'description': 'Relier la masse et le volume.', 'calc': 'density', 'formula': 'ρ=m/V'},
        {'slug': 'molarity', 'title': 'Concentration molaire', 'description': 'Modèle simplifié n/V en unités SI cohérentes.', 'calc': 'ratio', 'formula': 'C=n/V'},
        {'slug': 'ph-estimate', 'title': 'Échelle pH', 'description': 'Estimer -log₁₀ d’une concentration positive en H₃O⁺.', 'calc': 'ph', 'formula': 'pH≈−log₁₀(a)'},
        {'slug': 'gas-law', 'title': 'Gaz parfait (modèle)', 'description': 'Illustrer PV=nRT à quantité et température fixées.', 'calc': 'gas', 'formula': 'P₂=P₁×V₁/V₂'},
        {'slug': 'mass-percent', 'title': 'Pourcentage massique', 'description': 'Calculer la part massique en %.', 'calc': 'percent', 'formula': '100×a/b'},
        {'slug': 'stoichiometry', 'title': 'Rapport stœchiométrique', 'description': 'Illustrer un rapport molaire dans un modèle pédagogique.', 'calc': 'ratio', 'formula': 'a/b'},
        {'slug': 'energy-change', 'title': 'Variation d’énergie', 'description': 'Estimer Q=m×c×ΔT avec valeurs fournies.', 'calc': 'heat', 'formula': 'Q=m×c×ΔT'},
        {'slug': 'mixture-average', 'title': 'Mélange de concentrations', 'description': 'Calculer une moyenne pondérée simple de concentrations.', 'calc': 'weighted_mean', 'formula': '(a×b+c)/(b+1)'},
    ]},
    'python': {'title': 'Informatique / Python', 'subtitle': 'Algorithmes et logique', 'description': 'Petits exercices numériques avec aperçu de la logique; aucun code arbitraire exécuté côté serveur', 'experiments': [
        {'slug': 'sum-two', 'title': 'Addition de deux nombres', 'description': 'Utiliser des variables et une opération arithmétique.', 'calc': 'sum', 'formula': 'resultat=a+b'},
        {'slug': 'mean-list', 'title': 'Moyenne', 'description': 'Calculer une moyenne avec une liste de trois valeurs.', 'calc': 'mean', 'formula': 'sum(valeurs)/len(valeurs)'},
        {'slug': 'max-two', 'title': 'Maximum', 'description': 'Comparer deux nombres.', 'calc': 'maximum', 'formula': 'max(a,b)'},
        {'slug': 'min-two', 'title': 'Minimum', 'description': 'Comparer deux nombres.', 'calc': 'minimum', 'formula': 'min(a,b)'},
        {'slug': 'factorial', 'title': 'Factorielle courte', 'description': 'Calculer a! pour un entier de 0 à 12.', 'calc': 'factorial', 'formula': 'n!'},
        {'slug': 'power', 'title': 'Puissance', 'description': 'Élever a à la puissance entière b (borne limitée).', 'calc': 'power', 'formula': 'a**b'},
        {'slug': 'parity', 'title': 'Pair ou impair', 'description': 'Identifier le reste de la division entière.', 'calc': 'parity', 'formula': 'a % 2'},
        {'slug': 'fibonacci', 'title': 'Suite de Fibonacci', 'description': 'Calculer un terme indexé de 0 à 30.', 'calc': 'fibonacci', 'formula': 'F(n)=F(n−1)+F(n−2)'},
        {'slug': 'prime', 'title': 'Test de primalité', 'description': 'Tester si a est premier dans une petite plage.', 'calc': 'prime', 'formula': 'aucun diviseur de 2 à √a'},
        {'slug': 'distance-list', 'title': 'Écart absolu', 'description': 'Calculer la distance absolue entre deux valeurs.', 'calc': 'absdiff', 'formula': '|a−b|'},
    ]},
    'biology': {'title': 'Biologie', 'subtitle': 'Cellules, génétique et écosystèmes', 'description': 'Modèles de biologie à visée pédagogique; ne remplace pas une analyse de laboratoire', 'experiments': [
        {'slug': 'population-growth', 'title': 'Croissance populationnelle', 'description': 'Projeter un effectif avec un taux simple.', 'calc': 'growth', 'formula': 'N₂=N₁(1+r)^t'},
        {'slug': 'allele-probability', 'title': 'Probabilité allélique', 'description': 'Calculer une proportion théorique.', 'calc': 'ratio_percent', 'formula': '100×a/b'},
        {'slug': 'cell-scaling', 'title': 'Échelle cellulaire', 'description': 'Convertir une mesure agrandie.', 'calc': 'scale', 'formula': 'taille réelle=taille observée/grossissement'},
        {'slug': 'photosynthesis-model', 'title': 'Modèle photosynthétique', 'description': 'Illustrer un rendement proportionnel à plusieurs facteurs.', 'calc': 'product3', 'formula': 'a×b×c'},
        {'slug': 'enzyme-rate', 'title': 'Vitesse enzymatique simplifiée', 'description': 'Rapporter quantité transformée au temps.', 'calc': 'speed', 'formula': 'v=quantité/temps'},
        {'slug': 'ecology-density', 'title': 'Densité de population', 'description': 'Effectif rapporté à une surface.', 'calc': 'density', 'formula': 'D=N/S'},
        {'slug': 'biodiversity-index', 'title': 'Indice pédagogique de diversité', 'description': 'Approcher une proportion d’espèces sur un total.', 'calc': 'ratio_percent', 'formula': '100×a/b'},
        {'slug': 'respiration-rate', 'title': 'Fréquence respiratoire', 'description': 'Calculer un nombre d’évènements par minute.', 'calc': 'ratio', 'formula': 'évènements/temps'},
        {'slug': 'genetic-cross', 'title': 'Croisement monohybride idéal', 'description': 'Modèle de probabilité pour un croisement théorique.', 'calc': 'square_percent', 'formula': '100×(a/b)²'},
        {'slug': 'food-chain-energy', 'title': 'Transfert énergétique', 'description': 'Estimer une fraction d’énergie transmise.', 'calc': 'percent', 'formula': 'énergie×taux/100'},
    ]},
    'astronomy': {'title': 'Astronomie', 'subtitle': 'Orbits, lumière et observation', 'description': 'Calculs de compréhension générale; pas de prédictions de navigation précises', 'experiments': [
        {'slug': 'light-time', 'title': 'Temps de trajet lumineux', 'description': 'Distance divisée par une vitesse lumineuse saisie.', 'calc': 'speed', 'formula': 't=d/c'},
        {'slug': 'orbital-period', 'title': 'Période orbitale simplifiée', 'description': 'Illustrer la troisième loi de Kepler sous forme normalisée.', 'calc': 'orbital', 'formula': 'T=2π√(a³/μ)'},
        {'slug': 'telescope-magnification', 'title': 'Grossissement optique', 'description': 'Comparer focales objectif et oculaire.', 'calc': 'ratio', 'formula': 'G=F/f'},
        {'slug': 'redshift', 'title': 'Décalage spectral faible', 'description': 'Approximer v≈z×c pour un faible redshift.', 'calc': 'product', 'formula': 'v=z×c'},
        {'slug': 'distance-lightyear', 'title': 'Conversion année-lumière', 'description': 'Convertir une distance donnée en unité choisie.', 'calc': 'scale', 'formula': 'distance×facteur'},
        {'slug': 'angular-size', 'title': 'Taille angulaire', 'description': 'Approximation petit angle en radians.', 'calc': 'ratio', 'formula': 'θ≈diamètre/distance'},
        {'slug': 'gravity', 'title': 'Force gravitationnelle modèle', 'description': 'Appliquer la loi en unités cohérentes.', 'calc': 'gravity', 'formula': 'F=Gm₁m₂/r²'},
        {'slug': 'escape-velocity', 'title': 'Vitesse de libération modèle', 'description': 'Estimer √(2GM/r).', 'calc': 'escape_velocity', 'formula': 'v=√(2GM/r)'},
        {'slug': 'photon-energy', 'title': 'Énergie de photon modèle', 'description': 'Énergie proportionnelle à la fréquence.', 'calc': 'product', 'formula': 'E=hν'},
        {'slug': 'parallax', 'title': 'Parallaxe stellaire', 'description': 'Illustrer d(pc)=1/p(arcsec).', 'calc': 'inverse', 'formula': 'd=1/p'},
    ]},
    'electronics': {'title': 'Électronique', 'subtitle': 'Circuits électriques de base', 'description': 'Modèles idéalisés basse tension; aucun câblage réel n’est guidé par ces simulations', 'experiments': [
        {'slug': 'resistance-series', 'title': 'Résistances en série', 'description': 'Sommer les résistances.', 'calc': 'sum', 'formula': 'R=R₁+R₂'},
        {'slug': 'resistance-parallel', 'title': 'Résistances parallèles', 'description': 'Calculer deux résistances idéales en parallèle.', 'calc': 'parallel_resistance', 'formula': 'R=R₁R₂/(R₁+R₂)'},
        {'slug': 'voltage-current', 'title': 'Courant (Ohm)', 'description': 'Courant théorique U/R.', 'calc': 'ohm', 'formula': 'I=U/R'},
        {'slug': 'charge', 'title': 'Charge électrique', 'description': 'Calculer Q=I×t.', 'calc': 'product', 'formula': 'Q=I×t'},
        {'slug': 'capacitance', 'title': 'Charge d’un condensateur', 'description': 'Illustrer Q=C×U.', 'calc': 'product', 'formula': 'Q=C×U'},
        {'slug': 'voltage-divider', 'title': 'Diviseur de tension', 'description': 'Tension de sortie théorique.', 'calc': 'voltage_divider', 'formula': 'U₂=U×R₂/(R₁+R₂)'},
        {'slug': 'rc-time', 'title': 'Constante de temps RC', 'description': 'Illustrer τ=R×C.', 'calc': 'product', 'formula': 'τ=R×C'},
        {'slug': 'frequency-period', 'title': 'Période / fréquence', 'description': 'Inverse de la période.', 'calc': 'frequency', 'formula': 'f=1/T'},
        {'slug': 'power-resistor', 'title': 'Puissance électrique', 'description': 'P=U×I.', 'calc': 'power', 'formula': 'P=U×I'},
        {'slug': 'led-resistor', 'title': 'Chute de tension (modèle)', 'description': 'Résistance requise idéale selon une chute de tension saisie.', 'calc': 'led_resistor', 'formula': 'R=(U−Uled)/I'},
    ]},
    'statistics': {'title': 'Statistiques', 'subtitle': 'Descriptive et probabilités', 'description': 'Les résultats décrivent les seules valeurs saisies et ne prouvent pas la causalité', 'experiments': [
        {'slug': 'mean-three', 'title': 'Moyenne', 'description': 'Moyenne de trois observations.', 'calc': 'mean', 'formula': '(a+b+c)/3'},
        {'slug': 'median-two', 'title': 'Centre de deux valeurs', 'description': 'Médiane de deux observations.', 'calc': 'mean', 'formula': '(a+b)/2'},
        {'slug': 'variance-three', 'title': 'Variance approximative', 'description': 'Mesure simplifiée de dispersion de trois valeurs.', 'calc': 'variance3', 'formula': 'variance de [a,b,c]'},
        {'slug': 'standard-deviation', 'title': 'Écart-type', 'description': 'Racine de la variance de trois valeurs.', 'calc': 'std3', 'formula': '√variance'},
        {'slug': 'sample-share', 'title': 'Proportion', 'description': 'Part d’une catégorie dans un total.', 'calc': 'ratio_percent', 'formula': '100×a/b'},
        {'slug': 'relative-risk', 'title': 'Rapport de risques', 'description': 'Comparer deux taux positifs.', 'calc': 'ratio', 'formula': 'a/b'},
        {'slug': 'weighted-mean', 'title': 'Moyenne pondérée simple', 'description': 'Deux valeurs avec poids.', 'calc': 'weighted_mean', 'formula': '(a×b+c)/(b+1)'},
        {'slug': 'combination-small', 'title': 'Combinaisons simples', 'description': 'Calculer C(n,2).', 'calc': 'combination2', 'formula': 'n(n−1)/2'},
        {'slug': 'growth-rate', 'title': 'Variation en pourcentage', 'description': 'Comparer une valeur initiale et finale.', 'calc': 'change_percent', 'formula': '100×(b−a)/a'},
        {'slug': 'z-score', 'title': 'Écart standard simplifié', 'description': 'Approximation (valeur−moyenne)/écart-type.', 'calc': 'zscore', 'formula': '(a−b)/c'},
    ]},
    'geography': {'title': 'Géographie', 'subtitle': 'Cartographie, échelle et populations', 'description': 'Calculs cartographiques simplifiés; vérifier les projections pour tout usage réel', 'experiments': [
        {'slug': 'map-scale', 'title': 'Échelle cartographique', 'description': 'Convertir distance carte en distance réelle.', 'calc': 'product', 'formula': 'd réelle=d carte×facteur'},
        {'slug': 'population-density', 'title': 'Densité de population', 'description': 'Habitants divisés par superficie.', 'calc': 'density', 'formula': 'D=P/S'},
        {'slug': 'distance-scale', 'title': 'Distance à l’échelle', 'description': 'Estimer une distance réelle.', 'calc': 'product', 'formula': 'distance×facteur'},
        {'slug': 'time-zones', 'title': 'Décalage horaire', 'description': 'Additionner un décalage en heures.', 'calc': 'sum', 'formula': 'heure locale=heure+fuseau'},
        {'slug': 'rainfall-mean', 'title': 'Précipitations moyennes', 'description': 'Moyenne de trois observations.', 'calc': 'mean', 'formula': '(a+b+c)/3'},
        {'slug': 'temperature-range', 'title': 'Amplitude thermique', 'description': 'Écart entre maximum et minimum.', 'calc': 'absdiff', 'formula': 'Tmax−Tmin'},
        {'slug': 'population-growth', 'title': 'Croissance démographique', 'description': 'Projeter une population sur plusieurs périodes.', 'calc': 'growth', 'formula': 'P₂=P₁(1+r)^t'},
        {'slug': 'coordinates-distance', 'title': 'Écart de coordonnées', 'description': 'Distance plane approximative entre deux écarts.', 'calc': 'pythagoras', 'formula': '√(Δx²+Δy²)'},
        {'slug': 'area-conversion', 'title': 'Conversion de surface', 'description': 'Appliquer un facteur de conversion.', 'calc': 'product', 'formula': 'surface×facteur'},
        {'slug': 'urbanization-rate', 'title': 'Taux d’urbanisation', 'description': 'Population urbaine sur population totale.', 'calc': 'ratio_percent', 'formula': '100×a/b'},
    ]},
    'engineering': {'title': 'Ingénierie', 'subtitle': 'Structures, mécanique et rendements', 'description': 'Calculs indicatifs sans certification de structure ou de sécurité', 'experiments': [
        {'slug': 'mechanical-advantage', 'title': 'Avantage mécanique', 'description': 'Rapport force utile / force appliquée.', 'calc': 'ratio', 'formula': 'Futile/Fappliquée'},
        {'slug': 'efficiency', 'title': 'Rendement', 'description': 'Sortie divisée par entrée en %.', 'calc': 'ratio_percent', 'formula': '100×a/b'},
        {'slug': 'material-stress', 'title': 'Contrainte moyenne', 'description': 'Force rapportée à une section.', 'calc': 'pressure', 'formula': 'σ=F/A'},
        {'slug': 'gear-ratio', 'title': 'Rapport d’engrenage', 'description': 'Comparer deux nombres de dents.', 'calc': 'ratio', 'formula': 'Nsortie/Nentrée'},
        {'slug': 'flow-rate', 'title': 'Débit moyen', 'description': 'Volume par unité de temps.', 'calc': 'speed', 'formula': 'Q=V/t'},
        {'slug': 'power-mechanical', 'title': 'Puissance mécanique moyenne', 'description': 'Travail rapporté à une durée.', 'calc': 'speed', 'formula': 'P=W/t'},
        {'slug': 'beam-load-model', 'title': 'Charge répartie simplifiée', 'description': 'Charge totale répartie sur une longueur.', 'calc': 'ratio', 'formula': 'q=F/L'},
        {'slug': 'thermal-expansion', 'title': 'Dilatation linéaire', 'description': 'Variation de longueur αLΔT.', 'calc': 'product3', 'formula': 'α×L×ΔT'},
        {'slug': 'density-material', 'title': 'Masse volumique', 'description': 'Masse rapportée au volume.', 'calc': 'density', 'formula': 'ρ=m/V'},
        {'slug': 'safety-factor', 'title': 'Coefficient de sécurité', 'description': 'Résistance caractéristique sur charge estimée.', 'calc': 'ratio', 'formula': 'CS=limite/charge'},
    ]},
}

def _get_experiment(lab_slug, experiment_slug):
    lab=LAB_LIBRARY.get(lab_slug)
    if not lab: return None, None
    for exp in lab['experiments']:
        if exp['slug']==experiment_slug: return lab, exp
    return lab, None

def _compute_lab_value(calc, a, b, c):
    # Inputs are numeric only; never evaluate arbitrary user-provided expressions or code.
    if calc=='linear': return a*b+c
    if calc=='scale': return a/b if b else None
    if calc=='discriminant': return b*b-4*a*c
    if calc in ('percent','ratio_percent'): return (a*b/100) if calc=='percent' else (100*a/b if b else None)
    if calc=='mean': return (a+b+c)/3
    if calc=='pythagoras': return math.sqrt(a*a+b*b)
    if calc=='circle_area': return math.pi*a*a
    if calc=='triangle_area': return a*b/2
    if calc in ('ratio','density','speed','ohm','pressure'): return (a/b) if b else None
    if calc=='arithmetic_sequence': return a+(max(1,min(100000,int(c or 1)))-1)*b
    if calc=='acceleration': return (b-a)/c if c else None
    if calc in ('force','work','power','product'): return a*b
    if calc=='kinetic': return 0.5*a*b*b
    if calc=='potential': return a*b*c
    if calc=='frequency': return 1/a if a>0 else None
    if calc=='dilution': return a*b/c if c else None
    if calc=='ph': return -math.log10(a) if a>0 else None
    if calc=='gas': return a*b/c if c else None
    if calc=='heat': return a*b*c
    if calc=='weighted_mean': return (a*b+c)/(b+1) if b!=-1 else None
    if calc=='growth': return a*(1+b/100)**max(0,min(100,c))
    if calc=='product3': return a*b*c
    if calc=='square_percent': return 100*(a/b)**2 if b else None
    if calc=='orbital': return 2*math.pi*math.sqrt(a**3/b) if a>=0 and b>0 else None
    if calc=='gravity': return 6.6743e-11*a*b/(c*c) if c else None
    if calc=='escape_velocity': return math.sqrt(2*a*b/c) if a>=0 and b>0 and c>0 else None
    if calc=='inverse': return 1/a if a else None
    if calc=='parallel_resistance': return a*b/(a+b) if a+b else None
    if calc=='voltage_divider': return a*b/(b+c) if b+c else None
    if calc=='led_resistor': return (a-b)/c if c else None
    if calc=='variance3': return ((a-(a+b+c)/3)**2+(b-(a+b+c)/3)**2+(c-(a+b+c)/3)**2)/3
    if calc=='std3': return math.sqrt(((a-(a+b+c)/3)**2+(b-(a+b+c)/3)**2+(c-(a+b+c)/3)**2)/3)
    if calc=='combination2': return a*(a-1)/2
    if calc=='change_percent': return (100*(b-a)/a) if a else None
    if calc=='zscore': return (a-b)/c if c else None
    if calc=='sum': return a+b
    if calc=='maximum': return max(a,b)
    if calc=='minimum': return min(a,b)
    if calc=='factorial': return math.factorial(max(0,min(12,int(a))))
    if calc=='power': return a**max(-12,min(12,int(b)))
    if calc=='parity': return 'pair' if int(a)%2==0 else 'impair'
    if calc=='fibonacci':
        n=max(0,min(30,int(a))); x,y=0,1
        for _ in range(n): x,y=y,x+y
        return x
    if calc=='prime':
        n=int(a)
        return 'premier' if n>=2 and all(n%d for d in range(2,int(math.sqrt(n))+1)) else 'non premier'
    if calc=='absdiff': return abs(a-b)
    return None

@app.route('/lab/python')
@login_required
def python_lab():
    return render_template('python_lab.html',lab_slug='python',extra_experiments=LAB_LIBRARY['python']['experiments'])

@app.route('/labs/atelier/<lab_slug>')
@login_required
def extended_lab(lab_slug):
    lab=LAB_LIBRARY.get(lab_slug)
    if not lab: abort(404)
    return render_template('extended_lab.html',lab_slug=lab_slug,lab=lab)

@app.route('/labs/experience/<lab_slug>/<experiment_slug>',methods=['GET','POST'])
@login_required
def lab_experience(lab_slug,experiment_slug):
    lab,experiment=_get_experiment(lab_slug,experiment_slug)
    if not lab or not experiment: abort(404)
    result=None; error=None; inputs={'a':'1','b':'2','c':'3'}
    if request.method=='POST':
        try:
            vals=[]
            for key in ('a','b','c'):
                raw=request.form.get(key,'0').strip()
                val=float(raw or 0)
                if not math.isfinite(val) or abs(val)>1e12: raise ValueError()
                vals.append(val); inputs[key]=raw
            result=_compute_lab_value(experiment['calc'],*vals)
            if isinstance(result,float) and not math.isfinite(result): result=None
            if result is None: error='Calcul impossible avec ces valeurs (division par zéro ou domaine invalide). Vérifie les données.'
            elif isinstance(result,(int,float)): result=f'{result:.8g}'
        except (ValueError,OverflowError,ZeroDivisionError): error='Saisis trois nombres valides, limités à ±1 000 000 000 000.'
    return render_template('lab_experiment.html',lab=lab,lab_slug=lab_slug,experiment=experiment,result=result,error=error,inputs=inputs)

@app.route('/labs')
@login_required
def labs_home():
    return render_template('labs.html')

@app.route('/lab/mathematics')
@login_required
def mathematics_lab():
    return render_template('mathematics_lab.html',lab_slug='mathematics',extra_experiments=LAB_LIBRARY['mathematics']['experiments'])

@app.route('/lab/physics')
@login_required
def physics_lab():
    return render_template('physics_lab.html',lab_slug='physics',extra_experiments=LAB_LIBRARY['physics']['experiments'])

@app.route('/admin/tutor-profiles')
@admin_permission_required('manage_tutor_profiles')
def admin_tutor_profiles():
    rows=get_db().execute("SELECT p.*,u.display_name FROM tutor_profiles p JOIN users u ON u.id=p.user_id ORDER BY p.updated_at DESC").fetchall(); return render_template('admin_tutor_profiles.html',profiles=rows)

@app.route('/assignments/<int:assignment_id>/submissions')
@roles_required('owner','admin','teacher')
def assignment_submissions(assignment_id):
    c=get_db(); assignment=c.execute('SELECT a.*,co.teacher_id,co.title AS course_title FROM assignments a JOIN courses co ON co.id=a.course_id WHERE a.id=?',(assignment_id,)).fetchone()
    if not assignment: abort(404)
    if g.user['role'] not in ('owner','admin') and assignment['teacher_id']!=g.user['id']: abort(403)
    rows=c.execute('SELECT s.*,u.display_name FROM assignment_submissions s JOIN users u ON u.id=s.user_id WHERE s.assignment_id=? ORDER BY s.submitted_at DESC',(assignment_id,)).fetchall()
    return render_template('assignment_submissions.html',assignment=assignment,submissions=rows)


@app.errorhandler(400)
def bad_request(e): return render_template('error.html',code=400,message=getattr(e,'description','Requête invalide.')),400
@app.errorhandler(403)
def forbidden(e): return render_template('error.html',code=403,message='Tu n’as pas l’autorisation d’effectuer cette action.'),403
@app.errorhandler(404)
def not_found(e): return render_template('error.html',code=404,message='Cette page est introuvable ou n’est pas accessible.'),404
@app.errorhandler(413)
def too_large(e):
    cap = getattr(request, 'max_content_length', None) or app.config.get('MAX_CONTENT_LENGTH') or (_MAX_REQUEST_MB * 1024 * 1024)
    cap_mb = max(1, int(cap / (1024 * 1024)))
    return render_template('error.html', code=413, message=f'Requête ou fichier trop volumineux (limite pour cette fonctionnalité : environ {cap_mb} Mo ; l’hébergeur peut imposer une limite inférieure).'), 413

# --- KALYTRON INFO BF : actualités du Burkina Faso ---
_NEWS_CACHE = {'fetched_at': 0.0, 'items': []}
_NEWS_EXECUTOR = ThreadPoolExecutor(max_workers=5, thread_name_prefix='kalytron-news')
_NEWS_FEEDS = [
    ('LeFaso.net', 'https://lefaso.net/spip.php?page=backend', 'lefaso.net'),
    ('Burkina24', 'https://burkina24.com/feed/', 'burkina24.com'),
    ('Sidwaya', 'https://www.sidwaya.info/feed/', 'sidwaya.info'),
    ('AIB', 'https://www.aib.media/?feed=rss2', 'aib.media'),
    ('Les Editions Le Pays', 'https://lepays.bf/feed/', 'lepays.bf'),
]


def _news_image(item):
    for elem in item.iter():
        tag = str(elem.tag).lower()
        if tag.endswith('thumbnail') or tag.endswith('content') or tag.endswith('enclosure'):
            src = elem.attrib.get('url', '')
            if src.startswith('https://'):
                return src
    desc = ' '.join([
        item.findtext('description') or '',
        item.findtext('{http://purl.org/rss/1.0/modules/content/}encoded') or ''
    ])
    match = re.search(r'<img[^>]+src=["\'](https://[^"\']+)', desc, re.I)
    return html.unescape(match.group(1)) if match else ''


def _news_timestamp(value):
    """Parse RSS/Atom dates for newest-first ordering; unknown dates sort last."""
    if not value:
        return 0.0
    try:
        from email.utils import parsedate_to_datetime
        dt = parsedate_to_datetime(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        try:
            dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.timestamp()
        except Exception:
            return 0.0


def _fetch_one_burkina_feed(source, feed_url, allowed_domain):
    """Fetch and parse one allowlisted Burkina Faso publisher RSS/Atom feed."""
    result = []
    try:
        req = Request(feed_url, headers={
            'User-Agent': 'KALYTRONLearningNews/1.0 (+Burkina Faso headlines)',
            'Accept': 'application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9, */*;q=0.5',
        })
        with urlopen(req, timeout=4.0) as response:
            raw = response.read(1_500_000)
        root = ET.fromstring(raw)
        candidates = root.findall('.//item')
        if not candidates:
            ns = {'a': 'http://www.w3.org/2005/Atom'}
            candidates = root.findall('.//a:entry', ns)
        for item in candidates[:15]:
            title = (item.findtext('title') or item.findtext('{http://www.w3.org/2005/Atom}title') or '').strip()
            link = (item.findtext('link') or '').strip()
            if not link:
                link_el = item.find('{http://www.w3.org/2005/Atom}link')
                link = link_el.attrib.get('href', '') if link_el is not None else ''
            parsed = urlparse(link) if link else None
            host = (parsed.hostname or '').lower().rstrip('.') if parsed else ''
            if not (parsed and parsed.scheme == 'https' and (host == allowed_domain or host.endswith('.' + allowed_domain))):
                continue
            desc = (item.findtext('description') or
                    item.findtext('{http://purl.org/rss/1.0/modules/content/}encoded') or
                    item.findtext('{http://www.w3.org/2005/Atom}summary') or '')
            desc = re.sub(r'<[^>]+>', ' ', desc)
            desc = html.unescape(re.sub(r'\s+', ' ', desc)).strip()[:340]
            published = (item.findtext('pubDate') or
                         item.findtext('{http://www.w3.org/2005/Atom}updated') or
                         item.findtext('{http://www.w3.org/2005/Atom}published') or '').strip()
            if title and link:
                result.append({
                    'title': title[:220], 'link': link, 'description': desc,
                    'published': published[:80], 'source': source,
                    'image': _news_image(item), '_sort': _news_timestamp(published),
                })
    except Exception as exc:
        app.logger.info('KALYTRON INFO BF: flux %s indisponible (%s)', source, type(exc).__name__)
    return result


def fetch_news_items(force=False):
    """Aggregate public RSS feeds from Burkina Faso publishers; cache for five minutes."""
    current = time.time()
    if not force and current - _NEWS_CACHE['fetched_at'] < 300:
        return _NEWS_CACHE['items']

    futures = [
        _NEWS_EXECUTOR.submit(_fetch_one_burkina_feed, source, feed_url, domain)
        for source, feed_url, domain in _NEWS_FEEDS
    ]
    done, _pending = wait(futures, timeout=4.8)
    items = []
    for future in done:
        try:
            items.extend(future.result())
        except Exception:
            continue

    seen = set()
    unique = []
    for item in sorted(items, key=lambda entry: entry.get('_sort', 0), reverse=True):
        key = item['link'].split('#', 1)[0]
        if key in seen:
            continue
        seen.add(key)
        item.pop('_sort', None)
        unique.append(item)
    _NEWS_CACHE.update(fetched_at=current, items=unique[:30])
    return _NEWS_CACHE['items']


@app.route('/api/news')
def api_news():
    response = jsonify({
        'edition': 'BF',
        'edition_name': 'Burkina Faso',
        'items': fetch_news_items(),
        'sources': [source for source, _url, _domain in _NEWS_FEEDS],
        'source_note': 'Titres et extraits de flux publics de médias burkinabè ; les articles complets restent chez leurs éditeurs.',
    })
    response.headers['Cache-Control'] = 'public, max-age=60, stale-while-revalidate=240'
    return response

@app.route('/announcements')
@login_required
def announcements_page():
    c=get_db(); rows=c.execute('''SELECT a.*,u.display_name AS author_name FROM announcements a JOIN users u ON u.id=a.created_by
      WHERE a.expires_at='' OR a.expires_at>? ORDER BY a.pinned DESC,a.created_at DESC LIMIT 100''',(now(),)).fetchall()
    can_publish=(g.user['role']=='owner' or (g.user['role']=='admin' and admin_has_permission('manage_announcements')))
    popup=session.pop('announcement_popup',None)
    return render_template('announcements.html',announcements=rows,can_publish=can_publish,announcement_popup=popup)

@app.route('/announcements/new',methods=['POST'])
@login_required
def announcement_create():
    if not (g.user['role']=='owner' or (g.user['role']=='admin' and admin_has_permission('manage_announcements'))): abort(403)
    title=request.form.get('title','').strip()[:160]; body=request.form.get('body','').strip()[:5000]
    pinned=int(request.form.get('pinned')=='on')
    if len(title)<4 or len(body)<10:
        flash('Le titre doit comporter au moins 4 caractères et le message au moins 10.','danger')
        return redirect(url_for('announcements_page'))
    c=get_db(); cur=c.execute('INSERT INTO announcements(title,body,created_by,pinned,created_at) VALUES(?,?,?,?,?)',(title,body,g.user['id'],pinned,now()))
    recipients=c.execute("SELECT id FROM users WHERE status='approved' AND id<>?",(g.user['id'],)).fetchall()
    for recipient in recipients:
        create_notification(c,recipient['id'],'announcement',title,body[:240],url_for('announcements_page'),f'announcement:{cur.lastrowid}:{recipient["id"]}')
    log_action('announcement_published','announcement',cur.lastrowid,title); c.commit()
    session['announcement_popup']={'id':int(cur.lastrowid),'title':title,'body':body,'url':url_for('announcements_page')+f'#announcement-{cur.lastrowid}'}
    flash('Annonce publiée et notification envoyée aux membres approuvés.','success')
    return redirect(url_for('announcements_page'))

@app.route('/announcements/<int:announcement_id>/delete',methods=['POST'])
@login_required
def announcement_delete(announcement_id):
    if not (g.user['role']=='owner' or (g.user['role']=='admin' and admin_has_permission('manage_announcements'))): abort(403)
    c=get_db(); row=c.execute('SELECT title FROM announcements WHERE id=?',(announcement_id,)).fetchone()
    if not row: abort(404)
    c.execute('DELETE FROM announcements WHERE id=?',(announcement_id,)); log_action('announcement_deleted','announcement',announcement_id,row['title']); c.commit()
    flash('Annonce supprimée. Les notifications déjà reçues restent visibles dans l’historique.','success')
    return redirect(url_for('announcements_page'))

# --- Espaces de travail privés, temporaires, entre tuteurs et étudiants ---
def _workspace_member(c, workspace_id, user_id):
    return c.execute("SELECT status FROM tutor_workspace_members WHERE workspace_id=? AND user_id=?",(workspace_id,user_id)).fetchone()

def _delete_workspace(c, workspace, reason='Le tuteur a quitté le salon.'):
    members=c.execute('SELECT user_id FROM tutor_workspace_members WHERE workspace_id=?',(workspace['id'],)).fetchall()
    files=c.execute('SELECT stored_name FROM tutor_workspace_files WHERE workspace_id=?',(workspace['id'],)).fetchall()
    for row in files:
        try: (UPLOADS/row['stored_name']).unlink(missing_ok=True)
        except OSError: pass
    for member in members:
        create_notification(c,member['user_id'],'workspace_expired','Salon privé terminé',f"L’espace « {workspace['name']} » a été supprimé. {reason}",url_for('workspaces_page'),f'workspace-expired:{workspace["id"]}:{member["user_id"]}')
    c.execute('DELETE FROM tutor_workspaces WHERE id=?',(workspace['id'],))
    log_action('workspace_auto_deleted','tutor_workspace',workspace['id'],reason[:300])

def _complete_expired_class_sessions(c):
    """Keep a created class room open until its organiser explicitly ends it.

    The scheduled time and duration are planning metadata, not an access lease.
    This prevents a tutor or learner from losing a room merely because the
    calendar time passed while they were reconnecting or working asynchronously.
    """
    return 0


def cleanup_expired_workspaces(c):
    _complete_expired_class_sessions(c)
    cutoff=(datetime.now(timezone.utc)-timedelta(seconds=150)).isoformat(timespec='seconds')
    planned_filter = "NOT EXISTS (SELECT 1 FROM class_sessions cs WHERE cs.workspace_id=tutor_workspaces.id AND cs.status IN ('scheduled','live'))"
    stale=list(c.execute(f"SELECT * FROM tutor_workspaces WHERE status='active' AND tutor_seen_at<? AND {planned_filter}",(cutoff,)).fetchall())
    ended=c.execute("""SELECT w.* FROM tutor_workspaces w JOIN tutor_sessions s ON s.id=w.tutor_session_id
        WHERE w.status='active' AND w.tutor_session_id IS NOT NULL
        AND (s.status<>'in_progress' OR s.pedagogical_stage<>'live')""").fetchall()
    legacy=c.execute("""SELECT w.* FROM tutor_workspaces w WHERE w.status='active' AND w.tutor_session_id IS NULL
        AND NOT EXISTS (SELECT 1 FROM class_sessions cs WHERE cs.workspace_id=w.id AND cs.status IN ('scheduled','live'))""").fetchall()
    seen={int(row['id']) for row in stale}
    for row in list(ended)+list(legacy):
        if int(row['id']) not in seen: stale.append(row); seen.add(int(row['id']))
    ended_ids={int(row['id']) for row in ended}
    legacy_ids={int(row['id']) for row in legacy}
    for workspace in stale:
        if int(workspace['id']) in legacy_ids:
            reason='Ancien salon non associé à une séance payante : fermeture selon la nouvelle politique commerciale.'
        elif int(workspace['id']) in ended_ids:
            reason='La séance payée associée est terminée.'
        else:
            reason='Le signal du tuteur a expiré après une période d’inactivité.'
        _delete_workspace(c,workspace,reason)
    if stale: c.commit()

@app.route('/workspaces',methods=['GET','POST'])
@login_required
def workspaces_page():
    c=get_db(); cleanup_expired_workspaces(c)
    role=g.user['role']; eligible_sessions=[]
    if role in ('teacher','owner','admin'):
        active=c.execute("""SELECT w.*,u.display_name AS tutor_name,
            (SELECT COUNT(*) FROM tutor_workspace_members m WHERE m.workspace_id=w.id AND m.status<>'left') AS member_count
            FROM tutor_workspaces w JOIN users u ON u.id=w.tutor_id
            WHERE w.status='active' AND (w.tutor_id=? OR ? IN ('owner','admin'))
            AND NOT EXISTS(SELECT 1 FROM class_sessions cs WHERE cs.workspace_id=w.id AND cs.status IN ('scheduled','live'))
            ORDER BY w.created_at DESC""",(g.user['id'],role)).fetchall()
    else:
        active=c.execute("""SELECT w.*,u.display_name AS tutor_name,
            (SELECT COUNT(*) FROM tutor_workspace_members m2 WHERE m2.workspace_id=w.id AND m2.status<>'left') AS member_count
            FROM tutor_workspaces w JOIN users u ON u.id=w.tutor_id
            JOIN tutor_workspace_members m ON m.workspace_id=w.id
            WHERE w.status='active' AND m.user_id=? AND m.status<>'left'
            AND NOT EXISTS(SELECT 1 FROM class_sessions cs WHERE cs.workspace_id=w.id AND cs.status IN ('scheduled','live'))
            ORDER BY w.created_at DESC""",(g.user['id'],)).fetchall()
    if role=='teacher':
        eligible_sessions=c.execute("""SELECT s.*,st.display_name AS student_name FROM tutor_sessions s JOIN users st ON st.id=s.student_id
            WHERE s.tutor_id=? AND s.status='in_progress' AND s.pedagogical_stage='live'
            AND s.session_mode IN ('private_room','video_private_room','audio_private_room')
            AND NOT EXISTS(SELECT 1 FROM tutor_workspaces w WHERE w.tutor_session_id=s.id AND w.status='active')
            ORDER BY s.lesson_started_at DESC LIMIT 50""",(g.user['id'],)).fetchall()
    if request.method=='POST':
        if role!='teacher': abort(403)
        name=request.form.get('name','').strip()[:120]; description=request.form.get('description','').strip()[:1200]
        try: tutor_session_id=int(request.form.get('tutor_session_id','0'))
        except ValueError: abort(400)
        paid=c.execute("""SELECT s.*,st.display_name AS student_name FROM tutor_sessions s JOIN users st ON st.id=s.student_id
            WHERE s.id=? AND s.tutor_id=? AND s.status='in_progress' AND s.pedagogical_stage='live'
            AND s.session_mode IN ('private_room','video_private_room','audio_private_room')""",(tutor_session_id,g.user['id'])).fetchone()
        if not paid:
            flash('Un salon privé doit être créé depuis une séance payante active qui inclut ce service.','danger')
        elif len(name)<4:
            flash('Le nom du salon doit comporter au moins 4 caractères.','danger')
        elif c.execute("SELECT 1 FROM tutor_workspaces WHERE tutor_session_id=? AND status='active'",(tutor_session_id,)).fetchone():
            flash('Cette séance possède déjà un salon privé actif.','warning')
        else:
            code=secrets.token_urlsafe(6).replace('-','').replace('_','')[:8].upper(); stamp=now()
            cur=c.execute("INSERT INTO tutor_workspaces(name,subject,description,tutor_id,access_code,status,created_at,tutor_seen_at,tutor_session_id) VALUES(?,?,?,?,?,'active',?,?,?)",(name,paid['subject'],description,g.user['id'],code,stamp,stamp,tutor_session_id))
            wid=cur.lastrowid; uid=int(paid['student_id'])
            c.execute("INSERT INTO tutor_workspace_members(workspace_id,user_id,invited_by,joined_at,status) VALUES(?,?,?,?,'invited')",(wid,uid,g.user['id'],stamp))
            create_notification(c,uid,'workspace_invite','Salon privé inclus dans ta séance payée',f"Ton tuteur {g.user['display_name']} t’invite dans « {name} ». Ce salon est associé à la séance #{tutor_session_id} déjà réservée et payée en jetons. Code : {code}.",url_for('workspace_detail',workspace_id=wid),f'workspace-invite:{wid}:{uid}')
            log_action('workspace_created','tutor_workspace',wid,f'paid_session={tutor_session_id}; student={uid}')
            c.commit(); flash(f"Salon privé lié à la séance payée. Code envoyé à l’élève : {code}.",'success')
            return redirect(url_for('workspace_detail',workspace_id=wid))
    return render_template('workspaces.html',workspaces=active,eligible_sessions=eligible_sessions)


@app.route('/class-sessions', methods=['GET', 'POST'])
@login_required
def class_sessions_page():
    """Simple scheduling hub for tutors/owner; learners see personal invitations."""
    c = get_db()
    cleanup_expired_workspaces(c)
    role = g.user['role']
    can_schedule = role in ('teacher', 'owner')
    candidates = []
    if can_schedule:
        candidates = c.execute("SELECT id,display_name,username,is_verified,EXISTS(SELECT 1 FROM user_profile_photos ph WHERE ph.user_id=users.id) AS has_profile_photo FROM users WHERE status='approved' AND role='learner' ORDER BY display_name LIMIT 500").fetchall()

    if request.method == 'POST':
        if not can_schedule:
            abort(403)
        title = request.form.get('title', '').strip()[:140]
        subject = request.form.get('subject', '').strip()[:100]
        description = request.form.get('description', '').strip()[:1500]
        try:
            schedule_value = (request.form.get('scheduled_at') or '').strip()
            scheduled_at = (parse_class_schedule(schedule_value) if schedule_value
                            else datetime.now(timezone.utc).replace(microsecond=0).isoformat(timespec='seconds'))
            duration = validate_class_duration(request.form.get('duration_minutes', '60'))
            invite_ids = normalize_class_invite_ids(request.form.getlist('invite_user_ids'), maximum=30)
        except ValueError as exc:
            flash(str(exc), 'danger')
            return redirect(url_for('class_sessions_page'))
        if len(title) < 4 or len(subject) < 2:
            flash('Donne un titre et une matière suffisamment précis.', 'danger')
            return redirect(url_for('class_sessions_page'))
        if not invite_ids:
            flash('Choisis au moins un élève à inviter par message.', 'warning')
            return redirect(url_for('class_sessions_page'))
        placeholders = ','.join('?' for _ in invite_ids)
        invitees = c.execute(f"SELECT id,display_name,role FROM users WHERE status='approved' AND role='learner' AND id IN ({placeholders})", invite_ids).fetchall()
        if len(invitees) != len(invite_ids):
            flash('Un ou plusieurs élèves ne sont plus disponibles pour une invitation.', 'danger')
            return redirect(url_for('class_sessions_page'))

        stamp = now()
        access_code = secrets.token_urlsafe(7).replace('-', '').replace('_', '')[:9].upper()
        workspace_cur = c.execute("""INSERT INTO tutor_workspaces(name,subject,description,tutor_id,access_code,status,created_at,tutor_seen_at,tutor_session_id)
            VALUES(?,?,?,?,?,'active',?,?,NULL)""", (title, subject, description, g.user['id'], access_code, stamp, stamp))
        workspace_id = int(workspace_cur.lastrowid)
        class_cur = c.execute("""INSERT INTO class_sessions(workspace_id,created_by,title,subject,description,scheduled_at,duration_minutes,status,created_at,updated_at)
            VALUES(?,?,?,?,?,?,?,'scheduled',?,?)""", (workspace_id, g.user['id'], title, subject, description, scheduled_at, duration, stamp, stamp))
        class_session_id = int(class_cur.lastrowid)
        join_url = request.url_root.rstrip('/') + url_for('class_session_join', session_id=class_session_id)
        date_label = scheduled_at.replace('T', ' ')[:16] + ' UTC'
        invited_names = []
        for person in invitees:
            uid = int(person['id'])
            c.execute("INSERT INTO tutor_workspace_members(workspace_id,user_id,invited_by,joined_at,status) VALUES(?,?,?,?, 'invited')",
                      (workspace_id, uid, g.user['id'], stamp))
            invite_message = (f"INVITATION À UNE SÉANCE EN VISIO\n{title}\nMatière : {subject}\nDébut : {date_label}\nDurée : {duration} min\n\nOuvre le bouton « Rejoindre la séance » dans ce message pour entrer dans la salle.\n{join_url}")
            c.execute('INSERT INTO direct_messages(sender_id,recipient_id,message,created_at,read_at) VALUES(?,?,?,?,NULL)',
                      (g.user['id'], uid, invite_message, stamp))
            create_notification(c, uid, 'class_session_invite', f"Invitation à « {title} »",
                f"{g.user['display_name']} t’invite à une séance {subject}, le {date_label}. Appuie ici pour rejoindre la salle.",
                url_for('class_session_join', session_id=class_session_id),
                f"class-session-invite:{class_session_id}:{uid}")
            invited_names.append(person['display_name'])
        log_action('class_session_scheduled', 'class_session', class_session_id,
                   f"workspace={workspace_id}; invitees={len(invitees)}; scheduled_at={scheduled_at}")
        c.commit()
        flash(f"Séance programmée. {len(invitees)} invitation(s) envoyée(s) par message privé et notification.", 'success')
        return redirect(url_for('class_sessions_page') + f'#class-session-{class_session_id}')

    if role in ('teacher', 'owner'):
        if role == 'owner':
            rows = c.execute("""SELECT cs.*,w.access_code,w.status AS workspace_status,u.display_name AS host_name,
                (SELECT COUNT(*) FROM tutor_workspace_members m WHERE m.workspace_id=cs.workspace_id AND m.status<>'left') AS invite_count,
                COALESCE((SELECT COUNT(*) FROM tutor_workspace_members m WHERE m.workspace_id=cs.workspace_id AND m.status='active'),0) AS joined_count
                FROM class_sessions cs LEFT JOIN tutor_workspaces w ON w.id=cs.workspace_id JOIN users u ON u.id=cs.created_by
                ORDER BY CASE cs.status WHEN 'live' THEN 0 WHEN 'scheduled' THEN 1 ELSE 2 END,cs.scheduled_at DESC LIMIT 100""").fetchall()
        else:
            rows = c.execute("""SELECT cs.*,w.access_code,w.status AS workspace_status,u.display_name AS host_name,
                (SELECT COUNT(*) FROM tutor_workspace_members m WHERE m.workspace_id=cs.workspace_id AND m.status<>'left') AS invite_count,
                COALESCE((SELECT COUNT(*) FROM tutor_workspace_members m WHERE m.workspace_id=cs.workspace_id AND m.status='active'),0) AS joined_count
                FROM class_sessions cs LEFT JOIN tutor_workspaces w ON w.id=cs.workspace_id JOIN users u ON u.id=cs.created_by
                WHERE cs.created_by=? ORDER BY CASE cs.status WHEN 'live' THEN 0 WHEN 'scheduled' THEN 1 ELSE 2 END,cs.scheduled_at DESC LIMIT 100""", (g.user['id'],)).fetchall()
    else:
        rows = c.execute("""SELECT cs.*,w.access_code,w.status AS workspace_status,u.display_name AS host_name,
            m.status AS my_invite_status,
            (SELECT COUNT(*) FROM tutor_workspace_members m2 WHERE m2.workspace_id=cs.workspace_id AND m2.status<>'left') AS invite_count,
            COALESCE((SELECT COUNT(*) FROM tutor_workspace_members m2 WHERE m2.workspace_id=cs.workspace_id AND m2.status='active'),0) AS joined_count
            FROM class_sessions cs JOIN tutor_workspaces w ON w.id=cs.workspace_id
            JOIN tutor_workspace_members m ON m.workspace_id=cs.workspace_id AND m.user_id=?
            JOIN users u ON u.id=cs.created_by WHERE m.status<>'left'
            ORDER BY CASE cs.status WHEN 'live' THEN 0 WHEN 'scheduled' THEN 1 ELSE 2 END,cs.scheduled_at DESC LIMIT 100""", (g.user['id'],)).fetchall()
    default_time = ''
    return render_template('class_sessions.html', class_sessions=rows, candidates=candidates,
                           can_schedule=can_schedule, default_scheduled_at=default_time)


@app.route('/class-sessions/join-code', methods=['POST'])
@login_required
def class_session_join_code():
    """Join an open classroom with its private access code."""
    if g.user['status'] != 'approved':
        abort(403)
    code = re.sub(r'\s+', '', str(request.form.get('access_code', '') or '')).upper()[:24]
    if not re.fullmatch(r'[A-Z0-9]{7,16}', code):
        flash('Code privé invalide ou salle indisponible.', 'danger')
        return redirect(url_for('class_sessions_page'))
    c = get_db()
    matches = c.execute("""SELECT cs.id AS session_id,cs.created_by,w.id AS workspace_id
        FROM class_sessions cs JOIN tutor_workspaces w ON w.id=cs.workspace_id
        WHERE UPPER(w.access_code)=? AND w.status='active'
          AND cs.status IN ('scheduled','live') LIMIT 2""", (code,)).fetchall()
    # Codes are random and must identify exactly one active room. Never disclose
    # whether a partial/non-existent code matched an account or workspace.
    if len(matches) != 1:
        flash('Code privé invalide ou salle indisponible.', 'danger')
        return redirect(url_for('class_sessions_page'))
    item = matches[0]
    stamp = now()
    c.execute("""INSERT INTO tutor_workspace_members(workspace_id,user_id,invited_by,joined_at,status)
        VALUES(?,?,?,?, 'invited')
        ON CONFLICT(workspace_id,user_id) DO UPDATE SET
          invited_by=excluded.invited_by,joined_at=excluded.joined_at,status='invited'""",
        (item['workspace_id'], g.user['id'], item['created_by'], stamp))
    log_action('class_session_joined_by_code', 'class_session', item['session_id'],
               f"workspace={item['workspace_id']}; user={g.user['id']}")
    c.commit()
    return redirect(url_for('class_session_join', session_id=item['session_id']))


@app.route('/class-sessions/<int:session_id>/join')
@login_required
def class_session_join(session_id):
    c = get_db()
    cleanup_expired_workspaces(c)
    item = c.execute("""SELECT cs.*,w.id AS room_id,w.tutor_id,w.status AS room_status
        FROM class_sessions cs JOIN tutor_workspaces w ON w.id=cs.workspace_id WHERE cs.id=?""", (session_id,)).fetchone()
    if not item or item['status'] in ('cancelled', 'completed') or item['room_status'] != 'active':
        flash('Cette séance n’est plus disponible.', 'warning')
        return redirect(url_for('class_sessions_page'))
    is_host = int(g.user['id']) == int(item['created_by'])
    member = _workspace_member(c, int(item['room_id']), int(g.user['id']))
    is_owner = g.user['role'] == 'owner'
    is_invited = bool(member and member['status'] in ('invited', 'active'))
    if not (is_host or is_invited or (is_owner and item['status'] == 'live')):
        abort(403)
    # Access is controlled by host/invitation/private code, never by the calendar clock.
    if is_host and item['status'] == 'scheduled':
        c.execute("UPDATE class_sessions SET status='live',updated_at=? WHERE id=?", (now(), session_id))
    if is_invited and member['status'] == 'invited':
        c.execute("UPDATE tutor_workspace_members SET status='active',joined_at=? WHERE workspace_id=? AND user_id=?",
                  (now(), item['room_id'], g.user['id']))
    values = session.get('vc_workspace_verified', [])
    values = values if isinstance(values, list) else []
    values.append(int(item['room_id']))
    session['vc_workspace_verified'] = list(set(values))[-50:]
    c.execute('UPDATE tutor_workspaces SET tutor_seen_at=? WHERE id=?', (now(), item['room_id']))
    c.commit()
    return redirect(url_for('workspace_detail', workspace_id=item['room_id']))


@app.route('/class-sessions/<int:session_id>/cancel', methods=['POST'])
@login_required
def class_session_cancel(session_id):
    c = get_db()
    item = c.execute("""SELECT cs.*,w.id AS room_id FROM class_sessions cs
        LEFT JOIN tutor_workspaces w ON w.id=cs.workspace_id WHERE cs.id=?""", (session_id,)).fetchone()
    if not item:
        abort(404)
    if int(item['created_by']) != int(g.user['id']) and g.user['role'] != 'owner':
        abort(403)
    if item['status'] not in ('scheduled', 'live'):
        flash('Cette séance ne peut plus être annulée.', 'warning')
        return redirect(url_for('class_sessions_page'))
    stamp = now()
    c.execute("UPDATE class_sessions SET status='cancelled',updated_at=? WHERE id=?", (stamp, session_id))
    if item['room_id']:
        c.execute("UPDATE tutor_workspaces SET status='closed',closed_at=? WHERE id=?", (stamp, item['room_id']))
        recipients = c.execute("SELECT user_id FROM tutor_workspace_members WHERE workspace_id=? AND status<>'left'", (item['room_id'],)).fetchall()
        for recipient in recipients:
            create_notification(c, recipient['user_id'], 'class_session_cancelled', 'Séance annulée',
                f"La séance « {item['title']} » a été annulée par son organisateur.",
                url_for('class_sessions_page'), f"class-session-cancelled:{session_id}:{recipient['user_id']}")
    log_action('class_session_cancelled', 'class_session', session_id, 'cancelled_by=' + str(g.user['id']))
    c.commit()
    flash('Séance annulée. Les élèves invités ont été informés.', 'success')
    return redirect(url_for('class_sessions_page'))

@app.route('/session-test')
@login_required
def session_test_room():
    """A shared, non-commercial practice room for every approved campus account."""
    c = get_db()
    candidates = c.execute("SELECT id,display_name,role FROM users WHERE status='approved' AND id<>? ORDER BY display_name LIMIT 200", (g.user['id'],)).fetchall()
    return render_template(
        'session_test_room.html',
        live_call_context_type='workspace',
        live_call_context_id=0,
        live_call_candidates=candidates,
    )


@app.route('/workspaces/<int:workspace_id>',methods=['GET','POST'])
@login_required
def workspace_detail(workspace_id):
    c=get_db(); cleanup_expired_workspaces(c)
    workspace=c.execute("SELECT w.*,u.display_name AS tutor_name,u.role AS tutor_role,s.price_tokens AS session_price_tokens,s.session_mode AS session_mode FROM tutor_workspaces w JOIN users u ON u.id=w.tutor_id LEFT JOIN tutor_sessions s ON s.id=w.tutor_session_id WHERE w.id=? AND w.status='active'",(workspace_id,)).fetchone()
    if not workspace: abort(404)
    tutor_access=(g.user['id']==workspace['tutor_id'])
    member=_workspace_member(c,workspace_id,g.user['id'])
    oversight_access=(g.user['role']=='owner' or (g.user['role']=='admin' and admin_has_permission('manage_workspaces')))
    oversight_only=bool(oversight_access and not tutor_access and not member)
    if not tutor_access and not oversight_only and (not member or member['status']=='left'): abort(403)
    verified=tutor_access or oversight_only or workspace_id in session.get('vc_workspace_verified',[])
    if request.method=='POST' and request.form.get('action')=='admin_close':
        if not oversight_access: abort(403)
        _delete_workspace(c,workspace,'Espace clôturé par la supervision du campus.')
        c.commit(); flash('Espace clôturé et fichiers temporaires supprimés. Les conversations privées ne sont pas consultées.','success')
        return redirect(url_for('workspaces_page'))
    if request.method=='POST' and request.form.get('action')=='verify_code':
        entered=request.form.get('access_code','').strip().upper()
        if not secrets.compare_digest(entered,workspace['access_code']):
            flash('Code d’accès incorrect.','danger')
        else:
            values=session.get('vc_workspace_verified',[]); values=values if isinstance(values,list) else []; values.append(workspace_id); session['vc_workspace_verified']=list(set(values))[-50:]
            c.execute("UPDATE tutor_workspace_members SET status='active' WHERE workspace_id=? AND user_id=?",(workspace_id,g.user['id'])); c.commit()
            return redirect(url_for('workspace_detail',workspace_id=workspace_id))
        verified=False
    if not verified:
        return render_template('workspace_gate.html',workspace=workspace)
    if tutor_access:
        c.execute('UPDATE tutor_workspaces SET tutor_seen_at=? WHERE id=?',(now(),workspace_id)); c.commit()
    if oversight_only:
        messages=[]; files=[]
    else:
        messages=c.execute('SELECT m.*,u.display_name,u.role AS sender_role,a.original_name AS attachment_name,a.mime_type AS attachment_mime,a.status AS attachment_status,a.certification_label AS attachment_certification_label FROM tutor_workspace_messages m JOIN users u ON u.id=m.sender_id LEFT JOIN shared_media_assets a ON a.id=m.attachment_asset_id WHERE m.workspace_id=? ORDER BY m.id DESC LIMIT 150',(workspace_id,)).fetchall()[::-1]
        files=c.execute('SELECT f.*,u.display_name FROM tutor_workspace_files f JOIN users u ON u.id=f.uploader_id WHERE f.workspace_id=? ORDER BY f.id DESC',(workspace_id,)).fetchall()
    workspace_members=c.execute('SELECT m.status,u.display_name,u.role,u.username FROM tutor_workspace_members m JOIN users u ON u.id=m.user_id WHERE m.workspace_id=? ORDER BY u.display_name',(workspace_id,)).fetchall()
    if request.method=='POST' and request.form.get('action')=='leave':
        if tutor_access:
            planned = c.execute("SELECT id,title FROM class_sessions WHERE workspace_id=? AND status IN ('scheduled','live') ORDER BY id DESC LIMIT 1", (workspace_id,)).fetchone()
            if planned:
                stamp = now()
                c.execute("UPDATE class_sessions SET status='completed',updated_at=? WHERE id=?", (stamp, planned['id']))
                c.execute("UPDATE tutor_workspaces SET status='closed',closed_at=? WHERE id=?", (stamp, workspace_id))
                recipients = c.execute("SELECT user_id FROM tutor_workspace_members WHERE workspace_id=? AND status<>'left'", (workspace_id,)).fetchall()
                for recipient in recipients:
                    create_notification(c, recipient['user_id'], 'class_session_completed', 'Séance terminée',
                        f"La séance « {planned['title']} » a été clôturée par son organisateur.",
                        url_for('class_sessions_page'), f"class-session-finished:{planned['id']}:{recipient['user_id']}")
                log_action('class_session_completed', 'class_session', planned['id'], 'ended_by_host=true')
                c.commit(); session['vc_workspace_verified']=[x for x in session.get('vc_workspace_verified',[]) if x!=workspace_id]
                flash('Séance terminée. Les invitations et le suivi restent conservés.', 'success'); return redirect(url_for('class_sessions_page'))
            _delete_workspace(c,workspace,'Le tuteur a quitté le salon : tous les membres ont été déconnectés et les fichiers temporaires supprimés.')
            c.commit(); session['vc_workspace_verified']=[x for x in session.get('vc_workspace_verified',[]) if x!=workspace_id]
            flash('Salon fermé et supprimé avec ses fichiers temporaires.','success'); return redirect(url_for('workspaces_page'))
        c.execute("UPDATE tutor_workspace_members SET status='left' WHERE workspace_id=? AND user_id=?",(workspace_id,g.user['id']))
        session['vc_workspace_verified']=[x for x in session.get('vc_workspace_verified',[]) if x!=workspace_id]
        c.commit(); flash('Tu as quitté le salon.','info'); return redirect(url_for('workspaces_page'))
    if request.method=='POST' and request.form.get('action')=='send':
        message=request.form.get('message','').strip()[:3000]; media_upload=request.files.get('attachment'); has_media=bool(media_upload and media_upload.filename)
        if message or has_media:
            display_msg=message or 'Média partagé'
            cur=c.execute('INSERT INTO tutor_workspace_messages(workspace_id,sender_id,message,created_at) VALUES(?,?,?,?)',(workspace_id,g.user['id'],display_msg,now()))
            if has_media:
                try: asset_id=save_media_asset(c,media_upload,'workspace_message',cur.lastrowid,g.user['id'],'chat')
                except ValueError as exc:
                    c.rollback(); flash(str(exc),'danger'); return redirect(url_for('workspace_detail',workspace_id=workspace_id))
                c.execute('UPDATE tutor_workspace_messages SET attachment_asset_id=? WHERE id=?',(asset_id,cur.lastrowid))
            recips=[workspace['tutor_id']]+[r['user_id'] for r in c.execute("SELECT user_id FROM tutor_workspace_members WHERE workspace_id=? AND status='active' AND user_id<>?",(workspace_id,g.user['id'])).fetchall()]
            notify_user_ids(c,recips,'workspace_message',f'Nouveau message dans {workspace["name"]}',f'{g.user["display_name"]} ({ROLES.get(g.user["role"],g.user["role"])}) a écrit dans le salon.',url_for('workspace_detail',workspace_id=workspace_id),f'workspace-message:{cur.lastrowid}')
            if tutor_access: c.execute('UPDATE tutor_workspaces SET tutor_seen_at=? WHERE id=?',(now(),workspace_id))
            log_action('workspace_message_sent','tutor_workspace',workspace_id,'contenu omis du journal'); c.commit()
        return redirect(url_for('workspace_detail',workspace_id=workspace_id))
    live_call_candidates=c.execute("SELECT id,display_name,role FROM users WHERE status='approved' AND (id=? OR id IN (SELECT user_id FROM tutor_workspace_members WHERE workspace_id=? AND status='active')) ORDER BY display_name",(workspace['tutor_id'],workspace_id)).fetchall()
    planned_class_session = c.execute("SELECT * FROM class_sessions WHERE workspace_id=? ORDER BY id DESC LIMIT 1", (workspace_id,)).fetchone()
    return render_template('workspace_detail.html',workspace=workspace,messages=messages,files=files,tutor_access=tutor_access,oversight_access=oversight_access,oversight_only=oversight_only,workspace_members=workspace_members,planned_class_session=planned_class_session,live_call_context_type='workspace',live_call_context_id=workspace_id,live_call_candidates=live_call_candidates)

@app.route('/workspaces/<int:workspace_id>/heartbeat',methods=['POST'])
@login_required
def workspace_heartbeat(workspace_id):
    c=get_db(); row=c.execute("SELECT * FROM tutor_workspaces WHERE id=? AND status='active'",(workspace_id,)).fetchone()
    if not row: return jsonify({'ok':False,'closed':True}),410
    if row['tutor_id']==g.user['id']:
        c.execute('UPDATE tutor_workspaces SET tutor_seen_at=? WHERE id=?',(now(),workspace_id)); c.commit()
    elif not _workspace_member(c,workspace_id,g.user['id']): abort(403)
    return jsonify({'ok':True})

@app.route('/workspaces/<int:workspace_id>/messages')
@login_required
def workspace_messages_api(workspace_id):
    c=get_db(); cleanup_expired_workspaces(c)
    row=c.execute("SELECT * FROM tutor_workspaces WHERE id=? AND status='active'",(workspace_id,)).fetchone()
    if not row: return jsonify({'closed':True,'messages':[]}),410
    member=_workspace_member(c,workspace_id,g.user['id'])
    if row['tutor_id']!=g.user['id'] and (not member or member['status']=='left' or workspace_id not in session.get('vc_workspace_verified',[])): abort(403)
    try: after=max(0,int(request.args.get('after','0')))
    except ValueError: abort(400)
    rows=c.execute('SELECT m.id,m.sender_id,m.message,m.created_at,m.attachment_asset_id,u.display_name,u.role AS sender_role,a.original_name AS attachment_name,a.mime_type AS attachment_mime,a.status AS attachment_status,a.certification_label AS attachment_certification_label FROM tutor_workspace_messages m JOIN users u ON u.id=m.sender_id LEFT JOIN shared_media_assets a ON a.id=m.attachment_asset_id WHERE m.workspace_id=? AND m.id>? ORDER BY m.id ASC LIMIT 100',(workspace_id,after)).fetchall()
    return jsonify({'closed':False,'messages':[dict(r) for r in rows]})

@app.route('/workspaces/<int:workspace_id>/upload',methods=['POST'])
@login_required
def workspace_upload(workspace_id):
    c=get_db(); workspace=c.execute("SELECT * FROM tutor_workspaces WHERE id=? AND status='active'",(workspace_id,)).fetchone()
    if not workspace: abort(404)
    member=_workspace_member(c,workspace_id,g.user['id'])
    if workspace['tutor_id']!=g.user['id'] and (not member or member['status']=='left' or workspace_id not in session.get('vc_workspace_verified',[])): abort(403)
    file=request.files.get('file'); desc=request.form.get('description','').strip()[:300]
    if not file or not file.filename: flash('Choisis un fichier à partager.','danger'); return redirect(url_for('workspace_detail',workspace_id=workspace_id))
    original=secure_filename(file.filename); ext=Path(original).suffix.lower()
    if ext not in ALLOWED_UPLOADS: flash('Ce type de fichier n’est pas autorisé.','danger'); return redirect(url_for('workspace_detail',workspace_id=workspace_id))
    stored='ws_'+secrets.token_hex(16)+ext; file.save(UPLOADS/stored)
    cur=c.execute('INSERT INTO tutor_workspace_files(workspace_id,uploader_id,original_name,stored_name,description,created_at) VALUES(?,?,?,?,?,?)',(workspace_id,g.user['id'],original,stored,desc,now()))
    asset_id=register_existing_media_asset(c,'workspace_file',cur.lastrowid,g.user['id'],original,stored)
    c.execute('UPDATE tutor_workspace_files SET asset_id=? WHERE id=?',(asset_id,cur.lastrowid))
    notify_owner_action(c,f'workspace-file-review:{asset_id}','Fichier de salon à vérifier',f'Un fichier (« {original} ») a été partagé dans un salon tuteur–élèves.',url_for('owner_media_review'))
    recipients=[workspace['tutor_id']]+[r['user_id'] for r in c.execute("SELECT user_id FROM tutor_workspace_members WHERE workspace_id=? AND status='active' AND user_id<>?",(workspace_id,g.user['id'])).fetchall()]
    notify_user_ids(c,recipients,'workspace_file','Nouvelle ressource temporaire',f'{g.user["display_name"]} a partagé {original} dans {workspace["name"]}.',url_for('workspace_detail',workspace_id=workspace_id),f'workspace-file:{cur.lastrowid}')
    c.commit(); flash('Ressource partagée dans le salon privé. Elle sera supprimée à la fermeture du salon.','success'); return redirect(url_for('workspace_detail',workspace_id=workspace_id))

@app.route('/workspaces/<int:workspace_id>/files/<int:file_id>')
@login_required
def workspace_download(workspace_id,file_id):
    c=get_db(); cleanup_expired_workspaces(c)
    row=c.execute("SELECT f.*,w.tutor_id FROM tutor_workspace_files f JOIN tutor_workspaces w ON w.id=f.workspace_id WHERE f.id=? AND f.workspace_id=? AND w.status='active'",(file_id,workspace_id)).fetchone()
    if not row: abort(404)
    member=_workspace_member(c,workspace_id,g.user['id'])
    if row['tutor_id']!=g.user['id'] and (not member or member['status']=='left' or workspace_id not in session.get('vc_workspace_verified',[])): abort(403)
    path=UPLOADS/row['stored_name']
    if not path.is_file(): abort(404)
    return send_file(path,as_attachment=True,download_name=row['original_name'])


def _code_runner_base_url():
    """Return the configured HTTPS Judge0-compatible endpoint."""
    raw = os.environ.get('KALYTRON_CODE_RUNNER_URL', 'https://ce.judge0.com').strip().rstrip('/')
    parsed = urlsplit(raw)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise RuntimeError('Le service de compilation doit utiliser une URL HTTPS valide.')
    return raw


def _code_runner_request(path, method='GET', payload=None):
    base = _code_runner_base_url()
    headers = {'Accept': 'application/json', 'User-Agent': 'KALYTRON-Learning-CodeLab/2.5'}
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        headers['Content-Type'] = 'application/json'
    api_token = os.environ.get('KALYTRON_CODE_RUNNER_TOKEN', '').strip()
    if api_token:
        headers['X-Auth-Token'] = api_token
    req = Request(base + path, data=data, headers=headers, method=method)
    with urlopen(req, timeout=18 if method == 'POST' else 10) as response:
        raw = response.read(256 * 1024)
    try:
        result = json.loads(raw.decode('utf-8'))
    except (UnicodeDecodeError, ValueError) as exc:
        raise RuntimeError('Le compilateur a renvoyé une réponse illisible.') from exc
    if not isinstance(result, dict):
        raise RuntimeError('Le compilateur a renvoyé un format inattendu.')
    return result


@app.route('/api/code-run', methods=['POST'])
@login_required
def virtual_code_run_api():
    """Submit a bounded C program to a sandboxed Judge0-compatible runner."""
    data = request.get_json(silent=True) or {}
    language = str(data.get('language', '')).strip().lower()
    source = data.get('code', '')
    stdin_text = data.get('stdin', '')
    if language != 'c':
        return jsonify({'ok': False, 'error': 'Ce service compile uniquement le langage C. Python est exécuté localement dans ton navigateur.'}), 400
    if not isinstance(source, str) or not source.strip() or len(source.encode('utf-8')) > 12000:
        return jsonify({'ok': False, 'error': 'Le code C doit contenir entre 1 et 12 000 octets.'}), 413
    if not isinstance(stdin_text, str) or len(stdin_text.encode('utf-8')) > 2000:
        return jsonify({'ok': False, 'error': 'Les données d’entrée sont limitées à 2 000 octets.'}), 413
    last_run = float(session.get('code_runner_last_at', 0) or 0)
    if time.time() - last_run < 2.0:
        return jsonify({'ok': False, 'error': 'Patiente deux secondes avant une nouvelle compilation.'}), 429
    session['code_runner_last_at'] = time.time()
    try:
        language_id = int(os.environ.get('KALYTRON_C_LANGUAGE_ID', '50'))
        # Judge0 CE's current active C/GCC entry is 50. Older deployments may
        # still carry 4 from an obsolete sample configuration; migrate that
        # legacy value automatically only for the public CE endpoint.
        if language_id == 4 and _code_runner_base_url().rstrip('/') == 'https://ce.judge0.com':
            language_id = 50
        if language_id < 1 or language_id > 10000:
            raise ValueError
    except (TypeError, ValueError):
        return jsonify({'ok': False, 'error': 'La configuration du compilateur C est invalide.'}), 503
    payload = {
        'source_code': source,
        'language_id': language_id,
        'stdin': stdin_text,
        'cpu_time_limit': 1.0,
        'cpu_extra_time': 0.5,
        'wall_time_limit': 5.0,
        'memory_limit': 128000,
        'stack_limit': 64000,
        'max_processes_and_or_threads': 5,
        'max_file_size': 1024,
    }
    try:
        result = _code_runner_request('/submissions/?base64_encoded=false&wait=false', method='POST', payload=payload)
        token = str(result.get('token', '')).strip()
        if not re.fullmatch(r'[A-Za-z0-9-]{20,80}', token):
            raise RuntimeError('Le compilateur n’a pas renvoyé de référence de compilation valide.')
        tokens = session.get('code_runner_tokens', [])
        tokens = tokens if isinstance(tokens, list) else []
        tokens = [str(value) for value in tokens[-11:] if isinstance(value, str)]
        tokens.append(token)
        session['code_runner_tokens'] = tokens
        return jsonify({'ok': True, 'token': token, 'status': 'queued'}), 202
    except HTTPError as exc:
        try:
            detail = json.loads(exc.read(32 * 1024).decode('utf-8')).get('error', '')
        except Exception:
            detail = ''
        app.logger.warning('Code runner rejected a C submission user_id=%s status=%s', g.user['id'], exc.code)
        if exc.code == 503:
            message = 'Le compilateur est momentanément saturé. Réessaie plus tard.'
        else:
            message = 'Le compilateur a refusé cette demande. Vérifie le code et réessaie.'
        return jsonify({'ok': False, 'error': message, 'detail': str(detail)[:240]}), 502
    except (HTTPError, URLError, TimeoutError, OSError, ValueError, TypeError, RuntimeError) as exc:
        app.logger.warning('Code runner unavailable user_id=%s error=%s', g.user['id'], type(exc).__name__)
        return jsonify({'ok': False, 'error': 'Le service de compilation C est momentanément indisponible. Ton code reste enregistré dans ton navigateur.'}), 503


@app.route('/api/code-run/<token>', methods=['GET'])
@login_required
def virtual_code_run_status_api(token):
    tokens = session.get('code_runner_tokens', [])
    if not isinstance(tokens, list) or token not in tokens or not re.fullmatch(r'[A-Za-z0-9-]{20,80}', str(token)):
        abort(404)
    try:
        fields = 'stdout,stderr,compile_output,message,status,time,memory'
        result = _code_runner_request('/submissions/' + token + '?' + urlencode({'base64_encoded': 'false', 'fields': fields}))
        status = result.get('status') if isinstance(result.get('status'), dict) else {}
        return jsonify({
            'ok': True,
            'finished': int(status.get('id') or 0) not in (0, 1, 2),
            'status': str(status.get('description') or 'En cours')[:100],
            'status_id': int(status.get('id') or 0),
            'stdout': str(result.get('stdout') or '')[:12000],
            'stderr': str(result.get('stderr') or '')[:6000],
            'compile_output': str(result.get('compile_output') or '')[:6000],
            'message': str(result.get('message') or '')[:1000],
            'time': str(result.get('time') or '')[:30],
            'memory': str(result.get('memory') or '')[:30],
        })
    except (HTTPError, URLError, TimeoutError, OSError, ValueError, TypeError, RuntimeError) as exc:
        app.logger.warning('Code runner poll failed user_id=%s error=%s', g.user['id'], type(exc).__name__)
        return jsonify({'ok': False, 'error': 'Impossible de récupérer le résultat de la compilation. Réessaie dans quelques instants.'}), 503

# --- Laboratoire de chimie : simulation virtuelle, jamais une procédure réelle ---
@app.route('/labs/chemistry')
@login_required
def chemistry_lab():
    return render_template('chemistry_lab.html',lab_slug='chemistry',extra_experiments=LAB_LIBRARY['chemistry']['experiments'])

@app.route('/api/admin/action-queue')
@roles_required('owner','admin')
def admin_action_queue():
    c=get_db(); owner=g.user['role']=='owner'; actions=[]
    console_url = url_for('owner_advanced_console') if owner else url_for('admin')
    def add(key,label,count,url,allowed=True):
        if allowed and count:
            actions.append({'key':key,'label':label,'count':int(count),'url':url})
    add('users','Comptes à approuver',c.execute("SELECT COUNT(*) FROM users WHERE status='pending'").fetchone()[0],console_url+'#inscriptions',owner or admin_has_permission('approve_accounts') or admin_has_permission('reject_accounts'))
    add('courses','Cours à examiner',c.execute("SELECT COUNT(*) FROM courses WHERE status='pending_review'").fetchone()[0],console_url+'#soumissions',owner or admin_has_permission('review_courses') or admin_has_permission('manage_courses'))
    add('tutors','Profils de tuteurs à valider',c.execute("SELECT COUNT(*) FROM tutor_profiles WHERE status='pending_review'").fetchone()[0],url_for('admin_tutor_profiles'),owner or admin_has_permission('manage_tutor_profiles'))
    add('groups','Demandes de groupes',c.execute("SELECT COUNT(*) FROM group_requests WHERE status='pending'").fetchone()[0],url_for('admin_group_requests'),owner or admin_has_permission('manage_groups'))
    add('tokens','Demandes de jetons',c.execute("SELECT COUNT(*) FROM token_requests WHERE status='pending'").fetchone()[0],console_url+'#jetons',owner or admin_has_permission('manage_tokens'))
    add('reports','Signalements à examiner',c.execute("SELECT COUNT(*) FROM moderation_reports WHERE status='pending'").fetchone()[0],url_for('owner_reports') if owner else url_for('community_moderation'),owner or admin_has_permission('moderate_community'))
    if owner and bot_setting_enabled(c,'bot_prioritize_media',True):
        pending_media=int(c.execute("SELECT COUNT(*) FROM shared_media_assets WHERE status='pending'").fetchone()[0]) + int(c.execute("SELECT COUNT(*) FROM tutor_session_media WHERE status='pending'").fetchone()[0])
        add('media_review','Médias à certifier',pending_media,url_for('owner_media_review'),True)
    add('workspaces','Espaces privés actifs',c.execute("SELECT COUNT(*) FROM tutor_workspaces WHERE status='active'").fetchone()[0],url_for('workspaces_page'),owner or admin_has_permission('manage_workspaces'))
    add('payments','Paiements commerciaux à vérifier',c.execute("SELECT COUNT(*) FROM token_payment_requests WHERE status IN ('awaiting_proof','pending_review')").fetchone()[0],url_for('owner_commerce')+'#paiements',owner)
    add('access_requests','Demandes d’accès aux cours',c.execute("SELECT COUNT(*) FROM course_access_requests WHERE status='pending'").fetchone()[0],url_for('owner_commerce')+'#acces-cours',owner)
    add('cashouts','Conversions à payer',c.execute("SELECT COUNT(*) FROM cashout_requests WHERE status='pending'").fetchone()[0],url_for('owner_commerce')+'#retraits',owner)
    add('commerce_sessions','Séances commerciales à suivre',c.execute("SELECT COUNT(*) FROM tutor_sessions WHERE status IN ('requested','in_progress','awaiting_confirmation','disputed')").fetchone()[0],url_for('owner_commerce')+'#sessions',owner)
    return jsonify({'actions':actions,'total':sum(a['count'] for a in actions),'generated_at':now(),'refresh_seconds':5})


@app.route('/owner/governance')
@roles_required('owner')
def owner_governance():
    c=get_db(); query=request.args.get('q','').strip()[:80]; pattern='%'+query+'%'
    users=c.execute("""SELECT id,username,display_name,role,status,token_balance,wallet_frozen,wallet_frozen_reason,
        account_archived,account_archived_reason,created_at,last_login_at FROM users
        WHERE role<>'owner' AND (?='' OR username LIKE ? OR display_name LIKE ?)
        ORDER BY account_archived DESC,wallet_frozen DESC,CASE status WHEN 'pending' THEN 0 WHEN 'suspended' THEN 1 WHEN 'approved' THEN 2 ELSE 3 END,id DESC LIMIT 100""",(query,pattern,pattern)).fetchall()
    frozen_count=int(c.execute('SELECT COUNT(*) FROM users WHERE wallet_frozen=1').fetchone()[0])
    suspended_count=int(c.execute("SELECT COUNT(*) FROM users WHERE status='suspended' AND role<>'owner'").fetchone()[0])
    payments=c.execute("""SELECT p.id,p.user_id,p.status,p.amount_fcfa,p.requested_tokens,p.created_at,u.display_name,u.username
      FROM token_payment_requests p JOIN users u ON u.id=p.user_id WHERE p.status IN ('awaiting_proof','pending_review') ORDER BY p.created_at LIMIT 40""").fetchall()
    cashouts=c.execute("""SELECT x.id,x.user_id,x.status,x.net_fcfa,x.tokens,x.created_at,u.display_name,u.username
      FROM cashout_requests x JOIN users u ON u.id=x.user_id WHERE x.status='pending' ORDER BY x.created_at LIMIT 40""").fetchall()
    sessions=c.execute("""SELECT s.id,s.student_id,s.tutor_id,s.status,s.price_tokens,s.escrow_tokens,s.created_at,
      st.display_name AS student_name,tt.display_name AS tutor_name FROM tutor_sessions s
      JOIN users st ON st.id=s.student_id JOIN users tt ON tt.id=s.tutor_id
      WHERE s.status IN ('requested','in_progress','awaiting_confirmation','disputed') ORDER BY s.created_at LIMIT 40""").fetchall()
    holds={}
    for h in c.execute("SELECT entity_type,entity_id,status,reason,created_at FROM owner_transaction_controls ORDER BY created_at DESC LIMIT 400").fetchall():
        holds[(h['entity_type'],int(h['entity_id']))]=dict(h)
    audit=c.execute("""SELECT a.*,u.display_name AS actor_name,t.display_name AS target_name FROM owner_governance_audit a
      JOIN users u ON u.id=a.actor_id LEFT JOIN users t ON t.id=a.target_user_id ORDER BY a.id DESC LIMIT 40""").fetchall()
    return render_template('owner_governance.html',query=query,users=users,frozen_count=frozen_count,suspended_count=suspended_count,payments=payments,cashouts=cashouts,sessions=sessions,holds=holds,audit=audit)


@app.route('/owner/governance/users/<int:user_id>', methods=['POST'])
@roles_required('owner')
@owner_step_up_required
def owner_governance_user_action(user_id):
    c=get_db(); action=request.form.get('action','').strip(); reason=request.form.get('reason','').strip()[:700]
    if action not in {'suspend','reactivate','freeze_wallet','unfreeze_wallet','archive_account','restore_account'}: abort(400)
    if len(reason)<4:
        flash('Indique un motif précis (4 caractères minimum) pour auditer la décision.','danger')
        return redirect(url_for('owner_governance')+f'#user-{user_id}')
    try:
        c.execute('BEGIN IMMEDIATE')
        row=c.execute('SELECT id,role,status,account_archived,wallet_frozen FROM users WHERE id=?',(user_id,)).fetchone()
        if not row: c.rollback(); abort(404)
        if row['role']=='owner' or int(row['id'])==int(g.user['id']):
            c.rollback(); flash('Le compte propriétaire ne peut pas être suspendu depuis cette interface.','danger')
            return redirect(url_for('owner_governance')+f'#user-{user_id}')
        stamp=now()
        if action=='suspend':
            c.execute("UPDATE users SET status='suspended' WHERE id=?",(user_id,)); c.execute('DELETE FROM auth_sessions WHERE user_id=?',(user_id,))
        elif action=='reactivate':
            if int(row['account_archived'] or 0):
                c.rollback(); flash('Ce compte est archivé. Utilise « Restaurer le compte » après vérification.','warning')
                return redirect(url_for('owner_governance')+f'#user-{user_id}')
            c.execute("UPDATE users SET status='approved' WHERE id=? AND status='suspended'",(user_id,))
        elif action=='freeze_wallet':
            c.execute('UPDATE users SET wallet_frozen=1,wallet_frozen_reason=?,wallet_frozen_at=?,wallet_frozen_by=? WHERE id=?',(reason,stamp,g.user['id'],user_id))
        elif action=='unfreeze_wallet':
            c.execute("UPDATE users SET wallet_frozen=0,wallet_frozen_reason='',wallet_frozen_at='',wallet_frozen_by=NULL WHERE id=?",(user_id,))
        elif action=='archive_account':
            c.execute("UPDATE users SET account_archived=1,account_archived_at=?,account_archived_by=?,account_archived_reason=?,account_archived_previous_status=status,status='suspended' WHERE id=?",(stamp,g.user['id'],reason,user_id))
            c.execute('DELETE FROM auth_sessions WHERE user_id=?',(user_id,))
        elif action=='restore_account':
            previous=c.execute('SELECT account_archived_previous_status FROM users WHERE id=?',(user_id,)).fetchone()
            prior_status=(previous['account_archived_previous_status'] or 'approved') if previous else 'approved'
            if prior_status not in ('approved','pending','rejected','suspended'): prior_status='approved'
            c.execute("UPDATE users SET account_archived=0,account_archived_at='',account_archived_by=NULL,account_archived_reason='',account_archived_previous_status='',status=? WHERE id=?",(prior_status,user_id))
        owner_audit(c,action,user_id,'user',user_id,reason,{'previous_status':row['status'],'previous_wallet_frozen':row['wallet_frozen'],'previous_archived':row['account_archived']})
        notifications={
          'suspend':('Compte suspendu','Le propriétaire a suspendu ton compte.'),
          'reactivate':('Compte réactivé','Le propriétaire a réactivé ton compte.'),
          'freeze_wallet':('Portefeuille gelé','Ton portefeuille a été temporairement gelé.'),
          'unfreeze_wallet':('Portefeuille débloqué','Ton portefeuille est de nouveau disponible.'),
          'archive_account':('Compte archivé','Ton compte a été archivé et son accès suspendu.'),
          'restore_account':('Compte restauré','Ton compte a été restauré.')}
        title,body=notifications[action]
        create_notification(c,user_id,'owner_account_control',title,body+(f' Motif : {reason}' if reason else ''),url_for('wallet'),f'owner-account-control:{user_id}:{action}:{stamp}')
        c.commit(); flash('Action de gouvernance enregistrée dans le journal.','success')
    except sqlite3.Error:
        c.rollback(); app.logger.exception('Gouvernance compte échouée user_id=%s action=%s',user_id,action)
        flash('Action impossible. Consulte le diagnostic système et les journaux Render.','danger')
    return redirect(url_for('owner_governance')+f'#user-{user_id}')


@app.route('/owner/governance/transactions', methods=['POST'])
@roles_required('owner')
@owner_step_up_required
def owner_governance_transaction_action():
    c=get_db(); entity_type=request.form.get('entity_type','').strip(); action=request.form.get('action','hold').strip(); reason=request.form.get('reason','').strip()[:700]
    try: entity_id=int(request.form.get('entity_id','0'))
    except (TypeError,ValueError): abort(400)
    if entity_type not in {'token_payment','cashout','tutor_session'} or action not in {'hold','release'} or entity_id<1: abort(400)
    if len(reason)<4:
        flash('Un motif est obligatoire pour bloquer ou libérer une transaction.','danger'); return redirect(url_for('owner_governance')+'#transactions')
    table={'token_payment':'token_payment_requests','cashout':'cashout_requests','tutor_session':'tutor_sessions'}[entity_type]
    try:
        c.execute('BEGIN IMMEDIATE')
        found=c.execute(f'SELECT id,status FROM {table} WHERE id=?',(entity_id,)).fetchone()
        if not found: c.rollback(); abort(404)
        if action=='hold':
            active={'token_payment':('awaiting_proof','pending_review'),'cashout':('pending',),'tutor_session':('requested','in_progress','awaiting_confirmation','disputed')}[entity_type]
            if found['status'] not in active:
                c.rollback(); flash('Cette transaction est déjà terminée et ne peut pas être bloquée.','warning'); return redirect(url_for('owner_governance')+'#transactions')
            c.execute("""INSERT INTO owner_transaction_controls(entity_type,entity_id,status,reason,created_by,created_at)
              VALUES(?,?,'held',?,?,?) ON CONFLICT(entity_type,entity_id) DO UPDATE SET status='held',reason=excluded.reason,created_by=excluded.created_by,created_at=excluded.created_at,released_by=NULL,released_at=''""",(entity_type,entity_id,reason,g.user['id'],now()))
            owner_audit(c,'transaction_held',None,entity_type,entity_id,reason,{'status':found['status']})
        else:
            changed=c.execute("UPDATE owner_transaction_controls SET status='released',released_by=?,released_at=?,reason=? WHERE entity_type=? AND entity_id=? AND status='held'",(g.user['id'],now(),reason,entity_type,entity_id))
            if changed.rowcount!=1:
                c.rollback(); flash('Aucun blocage actif ne correspond à cette transaction.','warning'); return redirect(url_for('owner_governance')+'#transactions')
            owner_audit(c,'transaction_hold_released',None,entity_type,entity_id,reason,{'status':found['status']})
        c.commit(); flash('Contrôle de transaction enregistré.','success')
    except sqlite3.Error:
        c.rollback(); app.logger.exception('Contrôle transaction échoué entity=%s id=%s action=%s',entity_type,entity_id,action)
        flash('Impossible de modifier ce contrôle.','danger')
    return redirect(url_for('owner_governance')+'#transactions')


# Owner security/operations routes used for the cumulative operations upgrade.

@app.route('/owner/mfa-verify', methods=['GET', 'POST'])
def owner_mfa_verify():
    pending_id = session.get('pending_owner_mfa_user_id')
    expires = session.get('pending_owner_mfa_until', 0)
    try:
        valid_pending = bool(pending_id and float(expires) >= time.time())
    except (TypeError, ValueError):
        valid_pending = False
    if not valid_pending:
        session.clear()
        flash('La vérification de sécurité a expiré. Recommence la connexion.', 'warning')
        return redirect(url_for('login'))
    c = get_db()
    user = c.execute("SELECT id,username,display_name,role,status FROM users WHERE id=?", (int(pending_id),)).fetchone()
    security = owner_security_row(c, int(pending_id))
    if not user or user['role'] != 'owner' or user['status'] != 'approved' or not security or not security['enabled']:
        session.clear()
        flash('La vérification propriétaire n’est plus valide. Reconnecte-toi.', 'warning')
        return redirect(url_for('login'))
    try:
        blocked_until = float(security['mfa_blocked_until'] or 0)
    except (TypeError, ValueError):
        blocked_until = 0
    if blocked_until > time.time():
        session.clear()
        flash('La vérification MFA est temporairement verrouillée après plusieurs codes incorrects. Réessaie dans environ 15 minutes.', 'danger')
        response = make_response(redirect(url_for('login')))
        response.headers['Retry-After'] = str(max(1, int(blocked_until - time.time())))
        return response
    if request.method == 'POST':
        code = request.form.get('code', '').strip()
        ok, used_recovery = verify_owner_mfa_code(c, int(pending_id), code, allow_recovery=True)
        if not ok:
            failures = int(security['mfa_failed_attempts'] or 0) + 1
            blocked_until = time.time() + 900 if failures >= 5 else 0
            c.execute('UPDATE owner_security_settings SET mfa_failed_attempts=?,mfa_blocked_until=?,updated_at=? WHERE user_id=?',
                      (0 if blocked_until else failures, blocked_until, now(), int(pending_id)))
            session['pending_owner_mfa_failures'] = failures
            log_action('owner_mfa_failed', 'user', int(pending_id), f'Échec de vérification MFA; tentatives consécutives={failures}')
            c.commit()
            if blocked_until:
                session.clear()
                flash('Trop de codes invalides. La vérification est verrouillée pendant environ 15 minutes.', 'danger')
                response = make_response(redirect(url_for('login')))
                response.headers['Retry-After'] = '900'
                return response
            flash('Code invalide ou déjà utilisé. Vérifie l’heure de ton application d’authentification.', 'danger')
            return render_template('owner_mfa_verify.html', display_name=user['display_name'], remaining=5-failures), 401
        c.execute('UPDATE owner_security_settings SET mfa_failed_attempts=0,mfa_blocked_until=0,updated_at=? WHERE user_id=?', (now(), int(pending_id)))
        c.commit()  # Commit before activate_login_session opens its own write transaction.
        target = session.get('pending_owner_mfa_next') or url_for('owner_control_center')
        if target == url_for('dashboard'):
            target = url_for('owner_control_center')
        session.pop('pending_owner_mfa_tab_nonce', None)
        active_sid = activate_login_session(int(pending_id))
        # MFA protects each sign-in; it does not impose an exclusive device lock.
        # The new auth_sessions row is independent from every other device.
        session['owner_mfa_verified_at'] = time.time()
        c.execute('UPDATE users SET last_login_at=? WHERE id=?', (now(), int(pending_id)))
        log_action('login', 'user', int(pending_id), 'Connexion propriétaire réussie après vérification MFA' + (' avec code de secours à usage unique' if used_recovery else ''))
        c.commit()
        return redirect(safe_redirect_target(target))
    return render_template('owner_mfa_verify.html', display_name=user['display_name'], remaining=5)


@app.route('/owner/mfa-reverify', methods=['GET', 'POST'])
@roles_required('owner')
def owner_mfa_reverify():
    c = get_db()
    security = owner_security_row(c, int(g.user['id']))
    target = safe_redirect_target(request.args.get('next'))
    if target == url_for('dashboard'):
        target = url_for('owner_control_center')
    if not security or not security['enabled']:
        return redirect(target)
    try:
        blocked_until = float(security['mfa_blocked_until'] or 0)
    except (TypeError, ValueError):
        blocked_until = 0
    if blocked_until > time.time():
        sid = session.get('auth_session_id')
        if sid:
            c.execute('DELETE FROM auth_sessions WHERE user_id=? AND session_id=?', (int(g.user['id']), str(sid)))
            c.commit()
        session.clear()
        flash('La vérification MFA est temporairement verrouillée après plusieurs codes incorrects. Réessaie dans environ 15 minutes.', 'danger')
        response = make_response(redirect(url_for('login')))
        response.headers['Retry-After'] = str(max(1, int(blocked_until - time.time())))
        return response
    if request.method == 'POST':
        ok, used_recovery = verify_owner_mfa_code(c, int(g.user['id']), request.form.get('code', '').strip(), allow_recovery=True)
        if not ok:
            failures = int(security['mfa_failed_attempts'] or 0) + 1
            blocked_until = time.time() + 900 if failures >= 5 else 0
            c.execute('UPDATE owner_security_settings SET mfa_failed_attempts=?,mfa_blocked_until=?,updated_at=? WHERE user_id=?',
                      (0 if blocked_until else failures, blocked_until, now(), int(g.user['id'])))
            session['owner_stepup_failures'] = failures
            log_action('owner_mfa_stepup_failed', 'user', int(g.user['id']), f'Échec de revalidation MFA; tentatives consécutives={failures}')
            c.commit()
            if blocked_until:
                sid = session.get('auth_session_id')
                if sid:
                    c.execute('DELETE FROM auth_sessions WHERE user_id=? AND session_id=?', (int(g.user['id']), str(sid)))
                    c.commit()
                session.clear()
                flash('Trop de codes invalides : la session propriétaire a été fermée et la vérification est verrouillée pendant environ 15 minutes.', 'danger')
                response = make_response(redirect(url_for('login')))
                response.headers['Retry-After'] = '900'
                return response
            flash('Code invalide. Recommence.', 'danger')
            return render_template('owner_mfa_reverify.html', next_target=target), 401
        c.execute('UPDATE owner_security_settings SET mfa_failed_attempts=0,mfa_blocked_until=0,updated_at=? WHERE user_id=?', (now(), int(g.user['id'])))
        session['owner_mfa_verified_at'] = time.time()
        session.pop('owner_stepup_failures', None)
        log_action('owner_mfa_stepup_verified', 'user', int(g.user['id']), 'Revalidation MFA réussie' + (' avec code de secours à usage unique' if used_recovery else ''))
        c.commit()
        if request.args.get('repeat') == '1':
            flash('Vérification réussie. Pour éviter de conserver des données sensibles dans la session du navigateur, le formulaire précédent n’a pas été mémorisé : retourne au module et répète l’action.', 'info')
        return redirect(safe_redirect_target(target))
    return render_template('owner_mfa_reverify.html', next_target=target)


@app.route('/owner/security', methods=['GET', 'POST'])
@roles_required('owner')
@owner_step_up_required
def owner_security():
    c = get_db()
    uid = int(g.user['id'])
    security = owner_security_row(c, uid, create=True)
    if request.method == 'POST':
        action = request.form.get('action', '')
        if action == 'begin_setup':
            if security['enabled']:
                flash('La double authentification est déjà activée.', 'info')
            else:
                account = c.execute('SELECT password_hash,email,supabase_user_id FROM users WHERE id=?', (uid,)).fetchone()
                password_ok = bool(account and verify_account_password(account, request.form.get('password', '')))
                supplied_pin = request.form.get('owner_pin', '').strip()
                if not os.environ.get('VAGABOND_SECRET_KEY', '').strip():
                    flash('Configure d’abord VAGABOND_SECRET_KEY comme variable secrète stable dans Render, puis redéploie et reconnecte-toi avant l’enrôlement MFA.', 'danger')
                    return redirect(url_for('owner_security'))
                pin_blocked, _pin_failures = _owner_pin_status(c)
                if pin_blocked:
                    flash('Trop de tentatives pour le code propriétaire. Réessaie après environ 30 minutes.', 'danger')
                    return render_template('owner_security.html', security=security, pending_secret='', issuer_uri='', recovery_codes=None, remaining_recovery=0), 429
                if not owner_registration_pin_ready():
                    flash('Configure d’abord VAGABOND_OWNER_REGISTRATION_PIN dans les secrets Render avec un code long et privé, puis réessaie.', 'danger')
                    return redirect(url_for('owner_security'))
                if not password_ok or not secrets.compare_digest(supplied_pin, OWNER_REGISTRATION_PIN):
                    _record_owner_pin_failure(c)
                    flash('Mot de passe ou code propriétaire incorrect. La configuration MFA n’a pas commencé.', 'danger')
                    return redirect(url_for('owner_security'))
                _clear_owner_pin_failures(c)
                pending = generate_totp_secret()
                c.execute('UPDATE owner_security_settings SET pending_secret=?,updated_at=? WHERE user_id=?', (protect_totp_secret(pending, APP_SECRET), now(), uid))
                owner_audit(c, 'owner_mfa_setup_started', uid, 'owner_security', uid, 'Préparation MFA après contrôle mot de passe et code propriétaire')
                c.commit()
                flash('Scanne ou saisis la clé dans ton application d’authentification, puis confirme avec un code valide.', 'info')
            return redirect(url_for('owner_security'))
        if action == 'confirm_setup':
            stored_pending = str(security['pending_secret'] or '')
            pending = reveal_totp_secret(stored_pending, APP_SECRET)
            if not pending or not verify_totp(pending, request.form.get('code', '')):
                flash('Le code ne correspond pas à la clé en attente. Vérifie l’heure de ton téléphone et réessaie.', 'danger')
                return redirect(url_for('owner_security'))
            clear_codes, hashes = generate_recovery_codes(10, APP_SECRET)
            c.execute('UPDATE owner_security_settings SET totp_secret=?,pending_secret=?,enabled=1,recovery_hashes_json=?,recovery_display_once=?,mfa_failed_attempts=0,mfa_blocked_until=0,updated_at=? WHERE user_id=?',
                      (protect_totp_secret(pending, APP_SECRET), '', json.dumps(hashes), encrypt_owner_payload(json.dumps(clear_codes), APP_SECRET), now(), uid))
            owner_audit(c, 'owner_mfa_enabled', uid, 'owner_security', uid, 'Double authentification activée')
            c.commit()
            session['owner_mfa_verified_at'] = time.time()
            flash('Double authentification activée. Enregistre les codes de secours affichés une seule fois.', 'success')
            return redirect(url_for('owner_security', recovery='1'))
        if action in ('disable', 'regenerate_recovery'):
            account = c.execute('SELECT password_hash,email,supabase_user_id FROM users WHERE id=?', (uid,)).fetchone()
            password_ok = bool(account and verify_account_password(account, request.form.get('password', '')))
            if not password_ok:
                flash('Mot de passe actuel incorrect. Aucun code de secours n’a été consommé et aucune modification n’a été appliquée.', 'danger')
                return redirect(url_for('owner_security'))
            code_ok, used_recovery = verify_owner_mfa_code(c, uid, request.form.get('code', '').strip(), allow_recovery=True)
            if not code_ok:
                flash('Code de sécurité incorrect ou déjà utilisé. Aucune modification appliquée.', 'danger')
                return redirect(url_for('owner_security'))
            if action == 'disable':
                c.execute("UPDATE owner_security_settings SET totp_secret='',pending_secret='',enabled=0,recovery_hashes_json='[]',recovery_display_once='',mfa_failed_attempts=0,mfa_blocked_until=0,updated_at=? WHERE user_id=?", (now(), uid))
                owner_audit(c, 'owner_mfa_disabled', uid, 'owner_security', uid, 'Double authentification désactivée après revalidation')
                c.commit()
                session.pop('owner_mfa_verified_at', None)
                flash('Double authentification désactivée. Réactive-la si ce compte continue à gérer le site en production.', 'warning')
                return redirect(url_for('owner_security'))
            clear_codes, hashes = generate_recovery_codes(10, APP_SECRET)
            c.execute('UPDATE owner_security_settings SET recovery_hashes_json=?,recovery_display_once=?,updated_at=? WHERE user_id=?', (json.dumps(hashes), encrypt_owner_payload(json.dumps(clear_codes), APP_SECRET), now(), uid))
            owner_audit(c, 'owner_mfa_recovery_rotated', uid, 'owner_security', uid, 'Codes de secours renouvelés', {'previous_code_used': used_recovery})
            c.commit()
            flash('Les anciens codes de secours ont été remplacés. Conserve les nouveaux dans un endroit sûr.', 'success')
            return redirect(url_for('owner_security', recovery='1'))
        if action == 'cancel_setup':
            c.execute('UPDATE owner_security_settings SET pending_secret=?,updated_at=? WHERE user_id=?', ('', now(), uid))
            owner_audit(c, 'owner_mfa_setup_cancelled', uid, 'owner_security', uid, 'Configuration MFA annulée')
            c.commit()
            flash('Configuration en attente annulée.', 'info')
            return redirect(url_for('owner_security'))
        abort(400)
    security = owner_security_row(c, uid, create=True)
    recovery_codes = None
    if request.args.get('recovery') == '1':
        display_row = c.execute('SELECT recovery_display_once FROM owner_security_settings WHERE user_id=?', (uid,)).fetchone()
        try:
            parsed_codes = json.loads(decrypt_owner_payload(display_row['recovery_display_once'], APP_SECRET) or '[]') if display_row else []
            recovery_codes = parsed_codes if isinstance(parsed_codes, list) and parsed_codes else None
        except (ValueError, TypeError):
            recovery_codes = None
        # Erase the clear-text one-time display payload before returning the response.
        c.execute("UPDATE owner_security_settings SET recovery_display_once='',updated_at=? WHERE user_id=?", (now(), uid))
        c.commit()
    pending_secret = reveal_totp_secret(security['pending_secret'], APP_SECRET)
    issuer_uri = otpauth_uri(pending_secret, str(g.user['username'])) if pending_secret and not security['enabled'] else ''
    remaining_recovery = 0
    try:
        saved_hashes = json.loads(security['recovery_hashes_json'] or '[]')
        remaining_recovery = len(saved_hashes) if isinstance(saved_hashes, list) else 0
    except (ValueError, TypeError):
        pass
    return render_template('owner_security.html', security=security, pending_secret=pending_secret,
                           issuer_uri=issuer_uri, recovery_codes=recovery_codes,
                           remaining_recovery=remaining_recovery)


@app.route('/owner/trusted-tutors', methods=['GET', 'POST'])
@roles_required('owner')
@owner_step_up_required
def owner_trusted_tutors():
    """Manage explicitly trusted tutors; trust bypasses ordinary course review only."""
    c = get_db()
    if request.method == 'POST':
        action = (request.form.get('action') or '').strip()
        try:
            tutor_id = int(request.form.get('tutor_id', '0'))
        except (TypeError, ValueError):
            abort(400)
        if action not in {'trust', 'revoke'}:
            abort(400)
        tutor = c.execute("""SELECT u.id,u.username,u.display_name,u.role,u.status,p.status AS profile_status
            FROM users u LEFT JOIN tutor_profiles p ON p.user_id=u.id WHERE u.id=?""", (tutor_id,)).fetchone()
        if not tutor:
            abort(404)
        if action == 'trust' and (tutor['role'] != 'teacher' or tutor['status'] != 'approved' or tutor['profile_status'] != 'approved'):
            flash('Seuls les comptes tuteur approuvés avec un profil tuteur lui aussi approuvé peuvent être déclarés de confiance.', 'warning')
            return redirect(url_for('owner_trusted_tutors'))
        stamp = now()
        if action == 'trust':
            reason = request.form.get('reason', '').strip()[:500]
            if len(reason) < 5:
                flash('Indique un motif précis (au moins 5 caractères) pour garder une trace de cette décision.', 'warning')
                return redirect(url_for('owner_trusted_tutors'))
            c.execute("""INSERT INTO trusted_tutors(tutor_id,trusted_by,reason,active,created_at,revoked_at)
                VALUES(?,?,?,1,?,'') ON CONFLICT(tutor_id) DO UPDATE SET
                trusted_by=excluded.trusted_by,reason=excluded.reason,active=1,created_at=excluded.created_at,revoked_at=''""",
                (tutor_id, int(g.user['id']), reason, stamp))
            log_action('trusted_tutor_added', 'user', tutor_id, 'Exemption de revue manuelle des cours accordée; motif=' + reason)
            create_notification(c, tutor_id, 'trusted_tutor_status', 'Statut de tuteur de confiance',
                'Le propriétaire t’a accordé le statut de tuteur de confiance. Tes cours peuvent être publiés automatiquement après les contrôles techniques de base. Les règles financières et de sécurité restent actives.',
                url_for('my_courses'), f'trusted-tutor:{tutor_id}:active:{stamp}')
            c.commit()
            flash('Tuteur déclaré de confiance. Seule la revue manuelle ordinaire des cours est exemptée ; les contrôles techniques, financiers, de compte et de sécurité restent actifs.', 'success')
        elif action == 'revoke':
            active_trust = c.execute('SELECT tutor_id FROM trusted_tutors WHERE tutor_id=? AND active=1', (tutor_id,)).fetchone()
            if not active_trust:
                flash('Ce tuteur n’a pas de statut de confiance actif.', 'info')
                return redirect(url_for('owner_trusted_tutors'))
            c.execute("UPDATE trusted_tutors SET active=0,revoked_at=? WHERE tutor_id=? AND active=1", (stamp, tutor_id))
            log_action('trusted_tutor_revoked', 'user', tutor_id, 'Statut de confiance révoqué')
            create_notification(c, tutor_id, 'trusted_tutor_status', 'Statut de tuteur de confiance modifié',
                'Le propriétaire a retiré ton statut de tuteur de confiance. Les prochaines soumissions de cours repassent en revue manuelle.',
                url_for('my_courses'), f'trusted-tutor:{tutor_id}:revoked:{stamp}')
            c.commit()
            flash('Statut de confiance révoqué. Les prochaines soumissions seront examinées manuellement.', 'success')
        else:
            abort(400)
        return redirect(url_for('owner_trusted_tutors'))

    trusted = c.execute("""SELECT tt.*,u.username,u.display_name,u.status AS user_status,p.status AS profile_status
        FROM trusted_tutors tt JOIN users u ON u.id=tt.tutor_id
        LEFT JOIN tutor_profiles p ON p.user_id=u.id
        WHERE tt.active=1 ORDER BY tt.created_at DESC""").fetchall()
    eligible = c.execute("""SELECT u.id,u.username,u.display_name,p.headline,p.subjects,p.status AS profile_status
        FROM users u JOIN tutor_profiles p ON p.user_id=u.id
        WHERE u.role='teacher' AND u.status='approved' AND p.status='approved'
        AND NOT EXISTS (SELECT 1 FROM trusted_tutors tt WHERE tt.tutor_id=u.id AND tt.active=1)
        ORDER BY u.display_name COLLATE NOCASE LIMIT 500""").fetchall()
    return render_template('owner_trusted_tutors.html', trusted=trusted, eligible=eligible)


@app.route('/owner/operations')
@roles_required('owner')
def owner_operations():
    c = get_db()
    requested_days = request.args.get('days', '30')
    days = int(requested_days) if str(requested_days).isdigit() else 30
    if days not in (7, 30, 90, 365): days = 30
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec='seconds')
    online_cutoff = (datetime.now(timezone.utc) - timedelta(seconds=75)).isoformat(timespec='seconds')
    day_cutoff = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat(timespec='seconds')
    stats = {
        'users_total': int(c.execute('SELECT COUNT(*) FROM users').fetchone()[0]),
        'users_pending': int(c.execute("SELECT COUNT(*) FROM users WHERE status='pending'").fetchone()[0]),
        'users_suspended': int(c.execute("SELECT COUNT(*) FROM users WHERE status='suspended'").fetchone()[0]),
        'users_online': int(c.execute("SELECT COUNT(*) FROM user_presence p JOIN users u ON u.id=p.user_id WHERE u.status='approved' AND p.last_seen_at>=?", (online_cutoff,)).fetchone()[0]),
        'courses_pending': int(c.execute("SELECT COUNT(*) FROM courses WHERE status='pending_review'").fetchone()[0]),
        'courses_published': int(c.execute("SELECT COUNT(*) FROM courses WHERE status='published'").fetchone()[0]),
        'reports_open': int(c.execute("SELECT COUNT(*) FROM moderation_reports WHERE status='pending'").fetchone()[0]),
        'payments_pending': int(c.execute("SELECT COUNT(*) FROM token_payment_requests WHERE status IN ('awaiting_proof','pending_review')").fetchone()[0]),
        'cashouts_pending': int(c.execute("SELECT COUNT(*) FROM cashout_requests WHERE status='pending'").fetchone()[0]),
        'sessions_open': int(c.execute("SELECT COUNT(*) FROM tutor_sessions WHERE status IN ('requested','in_progress','awaiting_confirmation','disputed')").fetchone()[0]),
        'failed_logins_24h': int(c.execute("SELECT COUNT(*) FROM activity_log WHERE action='login_failed' AND created_at>=?", (day_cutoff,)).fetchone()[0]),
        'ledger_rows': int(c.execute('SELECT COUNT(*) FROM platform_ledger WHERE created_at>=?', (cutoff,)).fetchone()[0]),
        'token_flow': int(c.execute('SELECT COALESCE(SUM(tokens_delta),0) FROM platform_ledger WHERE created_at>=?', (cutoff,)).fetchone()[0]),
        'fcfa_flow': int(c.execute('SELECT COALESCE(SUM(fcfa_delta),0) FROM platform_ledger WHERE created_at>=?', (cutoff,)).fetchone()[0]),
        'platform_fee_fcfa': int(c.execute("SELECT COALESCE(SUM(fcfa_delta),0) FROM platform_ledger WHERE created_at>=? AND event_type IN ('platform_commission_tokens','permanent_publication_fee_tokens','cashout_fee')", (cutoff,)).fetchone()[0]),
        'platform_fee_tokens': int(c.execute("SELECT COALESCE(SUM(tokens_delta),0) FROM platform_ledger WHERE created_at>=? AND event_type IN ('platform_commission_tokens','permanent_publication_fee_tokens')", (cutoff,)).fetchone()[0]),
    }
    events = c.execute('''SELECT e.id,e.event_type,e.reference_type,e.reference_id,e.user_id,e.tokens_delta,e.fcfa_delta,e.description,e.created_at,
                                 COALESCE(u.display_name,'Compte indisponible') AS display_name,COALESCE(u.username,'') AS username
                          FROM platform_ledger e LEFT JOIN users u ON u.id=e.user_id
                          WHERE e.created_at>=? ORDER BY e.id DESC LIMIT 30''', (cutoff,)).fetchall()
    storage = _storage_durability_status()
    backups = sorted([p for p in DATA.glob('campus_numerique_backup_*') if p.is_file()], key=lambda p: p.stat().st_mtime, reverse=True)
    security = owner_security_row(c, int(g.user['id']), create=True)
    warnings = []
    if not storage['durable']:
        warnings.append(('Stockage à vérifier', storage['detail']))
    if not os.environ.get('VAGABOND_SECRET_KEY', '').strip():
        warnings.append(('Secret de déploiement', 'VAGABOND_SECRET_KEY n’est pas explicitement définie dans les secrets Render. Configure une clé longue et stable : elle protège les sessions, le chiffrement de la clé MFA et les condensats des codes de secours. Ne la change pas sans procédure de rotation et de récupération.'))
    if not security or not security['enabled']:
        warnings.append(('Double authentification (optionnelle)', 'Elle est désactivée par défaut et ne bloque pas les commandes du propriétaire. Son activation reste recommandée pour renforcer la protection lorsque la plateforme gère de vrais paiements.'))
    if not backups:
        warnings.append(('Sauvegarde', 'Aucune sauvegarde locale récente trouvée. Télécharge une sauvegarde et conserve-la hors du serveur.'))
    return render_template('owner_operations.html', stats=stats, events=events, days=days, storage=storage,
                           backups=backups[:5], warnings=warnings,
                           maintenance_mode=setting_int('maintenance_mode', 0) == 1,
                           commercial_mode=setting_int('commercial_mode', 0) == 1,
                           database_mode='PostgreSQL' if using_postgres() else 'SQLite local')


@app.route('/owner/operations/finance.csv')
@roles_required('owner')
@owner_step_up_required
def owner_finance_csv():
    c = get_db()
    requested_days = request.args.get('days', '30')
    days = int(requested_days) if str(requested_days).isdigit() else 30
    if days not in (7, 30, 90, 365): days = 30
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec='seconds')
    rows = c.execute('''SELECT e.id,e.created_at,e.event_type,e.reference_type,e.reference_id,
                               COALESCE(u.username,''),e.tokens_delta,e.fcfa_delta,e.description
                        FROM platform_ledger e LEFT JOIN users u ON u.id=e.user_id
                        WHERE e.created_at>=? ORDER BY e.id DESC''', (cutoff,)).fetchall()
    stream = io.StringIO()
    writer = csv.writer(stream)
    writer.writerow(['id','created_at_utc','event_type','reference_type','reference_id','username','tokens_delta','fcfa_delta','description'])
    for row in rows:
        writer.writerow(list(row))
    owner_audit(c, 'finance_report_exported', None, 'platform_ledger', None,
                f'Export comptable sur {days} jours', {'row_count': len(rows), 'days': days})
    c.commit()
    response = make_response('\ufeff' + stream.getvalue())
    response.headers['Content-Type'] = 'text/csv; charset=utf-8'
    response.headers['Content-Disposition'] = f'attachment; filename=campus_finances_{days}_jours.csv'
    response.headers['Cache-Control'] = 'no-store'
    return response


@app.route('/owner/operations/activity.csv')
@roles_required('owner')
@owner_step_up_required
def owner_activity_csv():
    c = get_db()
    rows = c.execute('''SELECT a.id,a.created_at,COALESCE(u.username,''),a.action,a.object_type,a.object_id,a.details
                        FROM activity_log a LEFT JOIN users u ON u.id=a.actor_id ORDER BY a.id DESC LIMIT 10000''').fetchall()
    stream = io.StringIO()
    writer = csv.writer(stream)
    writer.writerow(['id','created_at_utc','username','action','object_type','object_id','details'])
    for row in rows: writer.writerow(list(row))
    owner_audit(c, 'activity_report_exported', None, 'activity_log', None,
                'Export du journal d’activité', {'row_count': len(rows)})
    c.commit()
    response = make_response('\ufeff' + stream.getvalue())
    response.headers['Content-Type'] = 'text/csv; charset=utf-8'
    response.headers['Content-Disposition'] = 'attachment; filename=campus_journal_activite.csv'
    response.headers['Cache-Control'] = 'no-store'
    return response


@app.route('/owner/system-control', methods=['GET', 'POST'])
@roles_required('owner')
@owner_step_up_required
def owner_system_control():
    c = get_db()
    if request.method == 'POST':
        action = request.form.get('action', '')
        reason = request.form.get('reason', '').strip()[:500]
        if action == 'maintenance':
            enabled = 0 if setting_int('maintenance_mode', 0) else 1
            message = request.form.get('maintenance_message', '').strip()[:500]
            if not message: message = 'Le campus est temporairement en maintenance. Réessaie un peu plus tard.'
            set_setting(c, 'maintenance_mode', enabled)
            set_setting(c, 'maintenance_message', message)
            owner_audit(c, 'maintenance_mode_changed', None, 'system', None, reason or ('Mode maintenance activé' if enabled else 'Mode maintenance désactivé'), {'enabled': bool(enabled), 'message': message})
            c.commit()
            flash('Mode maintenance activé. Les comptes ordinaires verront la page de maintenance.' if enabled else 'Mode maintenance désactivé. Le campus est à nouveau accessible.', 'warning' if enabled else 'success')
        elif action == 'commercial':
            enabled = 0 if setting_int('commercial_mode', 0) else 1
            set_setting(c, 'commercial_mode', enabled)
            owner_audit(c, 'commercial_mode_emergency_changed', None, 'settings', None, reason or ('Mode commercial désactivé' if not enabled else 'Mode commercial réactivé'), {'enabled': bool(enabled)})
            c.commit()
            flash('Nouvelles opérations commerciales désactivées. Les historiques conservés restent consultables.' if not enabled else 'Mode commercial réactivé.', 'warning' if not enabled else 'success')
        else:
            abort(400)
        return redirect(url_for('owner_system_control'))
    maintenance = setting_int('maintenance_mode', 0) == 1
    commercial = setting_int('commercial_mode', 0) == 1
    return render_template('owner_system_control.html', maintenance=maintenance, commercial=commercial,
                           maintenance_message=setting_value('maintenance_message', 'Le campus est temporairement en maintenance. Réessaie un peu plus tard.'),
                           storage=_storage_durability_status())


@app.route('/maintenance')
def maintenance_page():
    return render_template('maintenance.html', message=setting_value('maintenance_message', 'Le campus est temporairement en maintenance. Réessaie un peu plus tard.')), 503


@app.route('/owner/system-check')
@roles_required('owner')
def owner_system_check():
    """Read-only diagnostic for common causes of Sessions/Commercial 500s."""
    c=get_db(); checks=[]
    required=[
      ('Comptes et portefeuilles','SELECT wallet_frozen,account_archived,account_archived_previous_status FROM users LIMIT 0'),
      ('Sessions — structure et horaire','SELECT id,student_id,tutor_id,status,scheduled_start_at,lesson_started_at,lesson_ends_at,student_room_expires_at,pedagogical_stage,subscription_id FROM tutor_sessions LIMIT 0'),
      ('Sessions — confirmations et séquestre','SELECT student_end_at,tutor_end_at,student_confirm,tutor_confirm,escrow_tokens,owner_decision,owner_note FROM tutor_sessions LIMIT 0'),
      ('Sessions — journal et messages','SELECT session_id,author_id,entry_type,created_at FROM tutor_session_journal LIMIT 0'),
      ('Sessions — préparation pédagogique','SELECT session_id,kind,slot_no,questions_json,status FROM tutor_session_assessment_items LIMIT 0'),
      ('Sessions — réponses pédagogiques','SELECT item_id,student_id,answers_json,submitted_at FROM tutor_session_assessment_item_submissions LIMIT 0'),
      ('Sessions — rapports','SELECT session_id,summary,details_json,owner_status,pedagogical_compliant FROM tutor_session_reports LIMIT 0'),
      ('Sessions — présence','SELECT session_id,user_id,first_seen_at,last_seen_at,last_page,last_visible,visible_seconds FROM tutor_session_presence LIMIT 0'),
      ('Sessions — médias','SELECT message_id,uploader_id,stored_name,mime_type,status FROM tutor_session_media LIMIT 0'),
      ('Programmes mensuels','SELECT id,student_id,tutor_id,status,monthly_escrow_tokens,term_end_date FROM tutor_monthly_subscriptions LIMIT 0'),
      ('Marché — demandes élèves','SELECT id,student_id,subject,status,selected_application_id,selected_session_id FROM student_tutor_requests LIMIT 0'),
      ('Marché — candidatures tuteurs','SELECT id,request_id,tutor_id,status,proposed_price_tokens,duration_hours,session_mode FROM tutor_request_applications LIMIT 0'),
      ('Abonnements — offres négociées','SELECT id,request_id,tutor_id,status,monthly_price_tokens,last_proposer_role FROM tutor_subscription_applications LIMIT 0'),
      ('Abonnements — historique des négociations','SELECT application_id,author_id,author_role,terms_json,created_at FROM tutor_subscription_negotiation_history LIMIT 0'),
      ('Contrôles de transactions','SELECT entity_type,entity_id,status,reason,created_by FROM owner_transaction_controls LIMIT 0'),
      ('Journal de gouvernance','SELECT actor_id,action,object_type,created_at FROM owner_governance_audit LIMIT 0'),
      ('Paiements entrants','SELECT id,user_id,status,proof_stored,external_payment_verified,reviewed_by FROM token_payment_requests LIMIT 0'),
      ('Retraits des tuteurs','SELECT id,user_id,tokens,net_fcfa,status,reviewed_by FROM cashout_requests LIMIT 0'),
      ('Grand livre de la plateforme','SELECT event_key,event_type,reference_type,reference_id,tokens_delta,fcfa_delta,created_at FROM platform_ledger LIMIT 0'),
      ('Demandes d’accès aux cours','SELECT id,student_id,status,requested_count FROM course_access_requests LIMIT 0'),
      ('Documents privés des tuteurs','SELECT tutor_id,status,submitted_at,reviewed_by FROM tutor_private_documents LIMIT 0'),
      ('Salons privés','SELECT id,tutor_id,status,tutor_session_id FROM tutor_workspaces LIMIT 0'),
      ('Appels audio/vidéo','SELECT id,context_type,context_id,status,created_at,ended_at,duration_seconds FROM live_calls LIMIT 0'),
      ('Participants aux appels','SELECT call_id,user_id,status,joined_at,left_at,duration_seconds FROM live_call_participants LIMIT 0'),
      ('Journal de supervision des appels','SELECT call_id,supervisor_id,status,reason,joined_at,ended_at FROM live_call_supervision LIMIT 0'),
    ]
    for label,sql in required:
        try:
            c.execute(sql).fetchall()
            checks.append({'label':label,'ok':True,'detail':'Structure accessible'})
        except sqlite3.Error as exc:
            # The owner sees the precise failing module/column, not credentials.
            checks.append({'label':label,'ok':False,'detail':f'{type(exc).__name__}: {str(exc)[:200]}'})
    storage=_storage_durability_status()
    checks.append({'label':'Durabilité des fichiers privés et médias','ok':storage['durable'],'detail':storage['detail']})
    cron_ready=len(os.environ.get('VAGABOND_CRON_SECRET','').strip())>=32
    checks.append({'label':'Rattrapage planifié des séances','ok':cron_ready,'detail':'Le secret du point de maintenance est configuré ; il reste à vérifier l’appel d’un ordonnanceur externe.' if cron_ready else 'Aucun secret de maintenance fort configuré : les séances échues sont rattrapées à la prochaine requête ou au réveil de l’instance.'})
    try:
        c.execute('SELECT 1').fetchone(); connection_ok=True; connection_detail='Connexion DB active'
    except sqlite3.Error as exc:
        connection_ok=False; connection_detail=f'{type(exc).__name__}: {str(exc)[:200]}'
    return render_template('owner_system_check.html',checks=checks,connection_ok=connection_ok,
        connection_detail=connection_detail,database_mode='PostgreSQL (DATABASE_URL)' if using_postgres() else 'SQLite (local)',
        generated_at=now(),failed=sum(not x['ok'] for x in checks))


def _owner_reset_database(c):
    """Remove operational data while retaining the owner identity and site settings."""
    preserved = {'users', 'app_settings', 'owner_security_settings'}
    if using_postgres():
        rows = c.execute("SELECT tablename FROM pg_tables WHERE schemaname = current_schema() AND tablename NOT LIKE 'pg_%' AND tablename NOT LIKE 'sql_%'").fetchall()
        tables = sorted({str(row['tablename']) for row in rows if str(row['tablename']) not in preserved})
        if tables:
            # All operational tables are truncated together so their internal foreign
            # keys are handled as a set; users and app_settings are deliberately absent.
            quoted = ', '.join('"' + name.replace('"', '""') + '"' for name in tables)
            c.execute('TRUNCATE TABLE ' + quoted + ' RESTART IDENTITY')
    else:
        c.commit()
        c.execute('PRAGMA foreign_keys=OFF')
        rows = c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()
        tables = sorted({str(row['name']) for row in rows if str(row['name']) not in preserved})
        try:
            for name in tables:
                safe_name = name.replace('"', '""')
                c.execute('DELETE FROM "' + safe_name + '"')
            sequence_exists = c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sqlite_sequence'").fetchone()
            if sequence_exists:
                c.execute("DELETE FROM sqlite_sequence")
            c.commit()
        finally:
            c.execute('PRAGMA foreign_keys=ON')
    c.commit()
    return len(tables)


def _purge_reset_media_files():
    """Delete uploaded content without deleting the configured storage directories."""
    removed = 0
    for root in (UPLOADS, PRIVATE_UPLOADS):
        try:
            root.mkdir(parents=True, exist_ok=True)
            for path in root.rglob('*'):
                if path.is_file() or path.is_symlink():
                    try:
                        path.unlink()
                        removed += 1
                    except OSError as exc:
                        app.logger.warning('Impossible de supprimer un média de réinitialisation (%s)', type(exc).__name__)
            for path in sorted((item for item in root.rglob('*') if item.is_dir()), key=lambda item: len(item.parts), reverse=True):
                try:
                    path.rmdir()
                except OSError:
                    pass
        except OSError as exc:
            app.logger.warning('Répertoire média inaccessible pendant la réinitialisation (%s)', type(exc).__name__)
    return removed


@app.route('/owner/reset-campus', methods=['GET', 'POST'])
@roles_required('owner')
@owner_step_up_required
def owner_reset_campus():
    if request.method == 'POST':
        configured_pin = os.environ.get('VAGABOND_OWNER_REGISTRATION_PIN', '').strip()
        supplied_pin = request.form.get('owner_code', '').strip()
        confirmation = request.form.get('confirmation', '').strip()
        if not configured_pin:
            flash('Réinitialisation bloquée : VAGABOND_OWNER_REGISTRATION_PIN doit être configuré dans les variables secrètes de l’hébergement.', 'danger')
            return redirect(url_for('owner_reset_campus'))
        if not supplied_pin or not secrets.compare_digest(supplied_pin, configured_pin):
            flash('Le code propriétaire est incorrect. Aucune donnée n’a été supprimée.', 'danger')
            return redirect(url_for('owner_reset_campus'))
        if confirmation != 'REINITIALISER LE CAMPUS':
            flash('Confirmation incorrecte. Recopie exactement « REINITIALISER LE CAMPUS » pour continuer.', 'warning')
            return redirect(url_for('owner_reset_campus'))
        c = get_db()
        owner_id = int(g.user['id'])
        # Ensure this is the unique, approved owner identity before destructive work.
        owner_count = int(c.execute("SELECT COUNT(*) FROM users WHERE role='owner' AND status='approved'").fetchone()[0])
        if owner_count != 1:
            flash('Réinitialisation annulée : le système doit avoir exactement un compte propriétaire approuvé.', 'danger')
            return redirect(url_for('owner_reset_campus'))
        try:
            c.commit()
            table_count = _owner_reset_database(c)
            files_removed = _purge_reset_media_files()
            # The owner row and app_settings remain intact; revoke all old sessions,
            # then create a minimal audit entry for the reset itself.
            try:
                c.execute("INSERT INTO activity_log(actor_id, action, object_type, object_id, details, created_at) VALUES(?, 'owner_campus_reset', 'system', 0, ?, ?)",
                          (owner_id, f'Reinitialisation globale; {table_count} tables opérationnelles vidées; {files_removed} fichiers média supprimés.', now()))
                c.commit()
            except Exception:
                c.rollback()
            session.clear()
            flash('Réinitialisation terminée. Le compte propriétaire et les paramètres du site ont été conservés. Reconnecte-toi pour repartir sur une base propre.', 'success')
            return redirect(url_for('login'))
        except Exception as exc:
            try: c.rollback()
            except Exception: pass
            app.logger.exception('Échec de la réinitialisation globale du campus')
            flash('La réinitialisation a échoué avant sa confirmation finale. Vérifie les journaux du serveur avant de recommencer.', 'danger')
            return redirect(url_for('owner_reset_campus'))
    return render_template('owner_reset_campus.html')


@app.route('/owner/control-center')
@roles_required('owner')
def owner_control_center():
    # A concise command center that links to owner operations without exposing private content.
    c = get_db()
    online_cutoff = (datetime.now(timezone.utc) - timedelta(seconds=75)).isoformat(timespec='seconds')
    day_cutoff = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat(timespec='seconds')
    stats = {
        'users_total': int(c.execute('SELECT COUNT(*) FROM users').fetchone()[0]),
        'users_approved': int(c.execute("SELECT COUNT(*) FROM users WHERE status='approved'").fetchone()[0]),
        'users_pending': int(c.execute("SELECT COUNT(*) FROM users WHERE status='pending'").fetchone()[0]),
        'online_users': int(c.execute("SELECT COUNT(*) FROM user_presence p JOIN users u ON u.id=p.user_id WHERE u.status='approved' AND p.last_seen_at>=?", (online_cutoff,)).fetchone()[0]),
        'courses_pending': int(c.execute("SELECT COUNT(*) FROM courses WHERE status='pending_review'").fetchone()[0]),
        'access_pending': int(c.execute("SELECT COUNT(*) FROM course_access_requests WHERE status='pending'").fetchone()[0]),
        'payments_pending': int(c.execute("SELECT COUNT(*) FROM token_payment_requests WHERE status IN ('awaiting_proof','pending_review')").fetchone()[0]),
        'media_pending': int(c.execute("SELECT COUNT(*) FROM shared_media_assets WHERE status='pending'").fetchone()[0]) + int(c.execute("SELECT COUNT(*) FROM tutor_session_media WHERE status='pending'").fetchone()[0]),
        'reports_open': int(c.execute("SELECT COUNT(*) FROM moderation_reports WHERE status='pending'").fetchone()[0]),
        'active_calls': int(c.execute("SELECT COUNT(*) FROM live_calls WHERE status IN ('ringing','active')").fetchone()[0]),
        'active_workspaces': int(c.execute("SELECT COUNT(*) FROM tutor_workspaces WHERE status='active'").fetchone()[0]),
        'failed_logins': int(c.execute("SELECT COUNT(*) FROM activity_log WHERE action='login_failed' AND created_at>=?", (day_cutoff,)).fetchone()[0]),
    }
    bot_status = {
        'notifications': bot_setting_enabled(c, 'bot_owner_notifications', True),
        'priority_queue': bot_setting_enabled(c, 'bot_prioritize_media', True),
        'suspicious_signals': bot_setting_enabled(c, 'bot_flag_suspicious_messages', True),
        'auto_media_validation': bot_setting_enabled(c, 'bot_auto_certify_community_media', False),
        'chat_cleanup': bot_setting_enabled(c, 'chat_media_cleanup_enabled', True),
    }
    return render_template('owner_control_center.html', stats=stats, bot_status=bot_status,
                           database_mode='PostgreSQL' if using_postgres() else 'SQLite (mode local)')


@app.route('/help', methods=['GET', 'POST'])
@login_required
def help_center():
    c = get_db()
    categories = {
        'technical': 'Problème technique', 'course_access': 'Accès à un cours',
        'payment': 'Paiement ou portefeuille', 'tutoring': 'Tutorat ou séance',
        'account': 'Compte et connexion', 'other': 'Autre question',
    }
    if request.method == 'POST':
        category = request.form.get('category', 'other').strip()
        subject = request.form.get('subject', '').strip()[:120]
        body = request.form.get('body', '').strip()[:4000]
        if category not in categories or len(subject) < 4 or len(body) < 10:
            flash('Choisis une catégorie, un objet précis (4 caractères minimum) et décris le problème en au moins 10 caractères.', 'warning')
            return redirect(url_for('help_center'))
        stamp = now()
        cur = c.execute("INSERT INTO support_tickets(user_id,category,subject,status,created_at,updated_at) VALUES(?,?,?,'open',?,?)",
                        (g.user['id'], category, subject, stamp, stamp))
        ticket_id = int(cur.lastrowid)
        c.execute('INSERT INTO support_ticket_messages(ticket_id,author_id,body,created_at) VALUES(?,?,?,?)',
                  (ticket_id, g.user['id'], body, stamp))
        notify_owner_action(c, f'support-ticket:{ticket_id}:new', 'Nouvelle demande d’assistance',
                            f"{g.user['display_name']} a ouvert une demande « {subject[:120]} » ({categories[category]}).",
                            url_for('owner_support_tickets'))
        log_action('support_ticket_created', 'support_ticket', ticket_id, f'category={category}')
        c.commit()
        flash('Ta demande a été envoyée. Tu peux suivre son statut et répondre depuis cette page.', 'success')
        return redirect(url_for('help_center') + f'#ticket-{ticket_id}')

    rows = c.execute('SELECT * FROM support_tickets WHERE user_id=? ORDER BY updated_at DESC,id DESC LIMIT 30',
                     (g.user['id'],)).fetchall()
    tickets = []
    for row in rows:
        item = dict(row)
        item['category_label'] = categories.get(item['category'], 'Autre question')
        item['messages'] = [dict(m) for m in c.execute('''SELECT m.id,m.body,m.created_at,m.author_id,u.display_name,u.role
            FROM support_ticket_messages m JOIN users u ON u.id=m.author_id
            WHERE m.ticket_id=? ORDER BY m.id ASC LIMIT 100''', (item['id'],)).fetchall()]
        tickets.append(item)
    return render_template('help_center.html', categories=categories, tickets=tickets)


@app.route('/help/tickets/<int:ticket_id>/reply', methods=['POST'])
@login_required
def help_ticket_reply(ticket_id):
    c = get_db()
    ticket = c.execute('SELECT * FROM support_tickets WHERE id=? AND user_id=?', (ticket_id, g.user['id'])).fetchone()
    if not ticket:
        abort(404)
    if ticket['status'] == 'closed':
        flash('Cette demande est clôturée. Ouvre une nouvelle demande si le problème revient.', 'warning')
        return redirect(url_for('help_center') + f'#ticket-{ticket_id}')
    body = request.form.get('body', '').strip()[:4000]
    if len(body) < 3:
        flash('Le message doit comporter au moins 3 caractères.', 'warning')
        return redirect(url_for('help_center') + f'#ticket-{ticket_id}')
    stamp = now()
    cur = c.execute('INSERT INTO support_ticket_messages(ticket_id,author_id,body,created_at) VALUES(?,?,?,?)',
                     (ticket_id, g.user['id'], body, stamp))
    c.execute("UPDATE support_tickets SET status='open',updated_at=?,resolved_at='' WHERE id=?", (stamp, ticket_id))
    notify_owner_action(c, f'support-ticket:{ticket_id}:reply:{cur.lastrowid}', 'Nouvelle réponse à une demande d’assistance',
                        f"{g.user['display_name']} a ajouté un message à la demande #{ticket_id}.",
                        url_for('owner_support_tickets') + f'#ticket-{ticket_id}')
    log_action('support_ticket_user_reply', 'support_ticket', ticket_id, 'Message ajouté par le demandeur')
    c.commit()
    flash('Ton message a été ajouté à la demande.', 'success')
    return redirect(url_for('help_center') + f'#ticket-{ticket_id}')


@app.route('/help/tickets/<int:ticket_id>/close', methods=['POST'])
@login_required
def help_ticket_close(ticket_id):
    c = get_db()
    ticket = c.execute('SELECT id,status FROM support_tickets WHERE id=? AND user_id=?', (ticket_id, g.user['id'])).fetchone()
    if not ticket:
        abort(404)
    if ticket['status'] != 'closed':
        stamp = now()
        c.execute("UPDATE support_tickets SET status='closed',updated_at=?,closed_at=? WHERE id=?", (stamp, stamp, ticket_id))
        log_action('support_ticket_closed_by_user', 'support_ticket', ticket_id, 'Clôture demandée par l’utilisateur')
        c.commit()
        flash('Demande clôturée. Merci de nous avoir contactés.', 'success')
    return redirect(url_for('help_center') + f'#ticket-{ticket_id}')


@app.route('/owner/support', methods=['GET'])
@roles_required('owner')
def owner_support_tickets():
    c = get_db()
    status_filter = request.args.get('status', 'active').strip()
    if status_filter not in ('active', 'open', 'in_progress', 'resolved', 'closed', 'all'):
        status_filter = 'active'
    where = ''
    args = []
    if status_filter == 'active':
        where = "WHERE t.status IN ('open','in_progress')"
    elif status_filter != 'all':
        where = 'WHERE t.status=?'
        args.append(status_filter)
    rows = c.execute(f'''SELECT t.*,u.display_name AS user_name,u.username,u.role AS user_role
        FROM support_tickets t JOIN users u ON u.id=t.user_id {where}
        ORDER BY CASE t.status WHEN 'open' THEN 0 WHEN 'in_progress' THEN 1 WHEN 'resolved' THEN 2 ELSE 3 END,
                 t.updated_at DESC,t.id DESC LIMIT 100''', tuple(args)).fetchall()
    labels = {'technical':'Problème technique','course_access':'Accès à un cours','payment':'Paiement ou portefeuille',
              'tutoring':'Tutorat ou séance','account':'Compte et connexion','other':'Autre question'}
    tickets = []
    for row in rows:
        item = dict(row)
        item['category_label'] = labels.get(item['category'], 'Autre question')
        item['messages'] = [dict(m) for m in c.execute('''SELECT m.id,m.body,m.created_at,m.author_id,u.display_name,u.role
            FROM support_ticket_messages m JOIN users u ON u.id=m.author_id
            WHERE m.ticket_id=? ORDER BY m.id ASC LIMIT 100''', (item['id'],)).fetchall()]
        tickets.append(item)
    counts = {key: int(c.execute('SELECT COUNT(*) FROM support_tickets WHERE status=?', (key,)).fetchone()[0])
              for key in ('open','in_progress','resolved','closed')}
    return render_template('owner_support.html', tickets=tickets, status_filter=status_filter, counts=counts)


@app.route('/owner/support/<int:ticket_id>', methods=['POST'])
@roles_required('owner')
def owner_support_update(ticket_id):
    c = get_db()
    ticket = c.execute('SELECT * FROM support_tickets WHERE id=?', (ticket_id,)).fetchone()
    if not ticket:
        abort(404)
    reply = request.form.get('reply', '').strip()[:4000]
    status = request.form.get('status', ticket['status']).strip()
    if status not in ('open','in_progress','resolved','closed'):
        abort(400)
    stamp = now()
    if reply:
        cur = c.execute('INSERT INTO support_ticket_messages(ticket_id,author_id,body,created_at) VALUES(?,?,?,?)',
                         (ticket_id, g.user['id'], reply, stamp))
        create_notification(c, ticket['user_id'], 'support_reply', 'Réponse à ta demande d’assistance',
                            f"Le propriétaire a répondu à la demande #{ticket_id}. Ouvre le Centre d’aide pour lire le message.",
                            url_for('help_center') + f'#ticket-{ticket_id}', f'support-ticket:{ticket_id}:owner-reply:{cur.lastrowid}')
    resolved_at = stamp if status == 'resolved' else ((ticket['resolved_at'] or '') if status == 'closed' else '')
    closed_at = stamp if status == 'closed' else ''
    if status != ticket['status'] and not reply:
        status_labels = {'open': 'ouverte', 'in_progress': 'en cours de traitement', 'resolved': 'marquée comme résolue', 'closed': 'clôturée'}
        create_notification(c, ticket['user_id'], 'support_status', 'Mise à jour de ta demande d’assistance',
                            f"La demande #{ticket_id} est maintenant {status_labels[status]}.",
                            url_for('help_center') + f'#ticket-{ticket_id}',
                            f'support-ticket:{ticket_id}:status:{stamp}:{status}')
    c.execute('UPDATE support_tickets SET status=?,updated_at=?,resolved_at=?,closed_at=? WHERE id=?',
              (status, stamp, resolved_at, closed_at, ticket_id))
    log_action('support_ticket_updated', 'support_ticket', ticket_id, f'status={status}; reply={bool(reply)}')
    c.commit()
    flash('Demande mise à jour et suivi enregistré.', 'success')
    return redirect(url_for('owner_support_tickets', status='all') + f'#ticket-{ticket_id}')


@app.route('/owner/retention')
@roles_required('owner')
def owner_retention():
    c = get_db()
    current = datetime.now(timezone.utc)
    seven_days = (current - timedelta(days=7)).isoformat(timespec='seconds')
    thirty_days = (current - timedelta(days=30)).isoformat(timespec='seconds')
    seven_date = (current.date() - timedelta(days=7)).isoformat()
    thirty_date = (current.date() - timedelta(days=30)).isoformat()
    metrics = {
        'approved_users': int(c.execute("SELECT COUNT(*) FROM users WHERE status='approved' AND role IN ('learner','teacher')").fetchone()[0]),
        'new_users_7d': int(c.execute("SELECT COUNT(*) FROM users WHERE created_at>=? AND role IN ('learner','teacher')", (seven_date,)).fetchone()[0]),
        'active_users_7d': int(c.execute("SELECT COUNT(DISTINCT p.user_id) FROM user_presence p JOIN users u ON u.id=p.user_id WHERE u.status='approved' AND u.role IN ('learner','teacher') AND p.last_seen_at>=?", (seven_days,)).fetchone()[0]),
        'active_users_30d': int(c.execute("SELECT COUNT(DISTINCT p.user_id) FROM user_presence p JOIN users u ON u.id=p.user_id WHERE u.status='approved' AND u.role IN ('learner','teacher') AND p.last_seen_at>=?", (thirty_days,)).fetchone()[0]),
        'onboarding_done': int(c.execute("SELECT COUNT(*) FROM users WHERE status='approved' AND role IN ('learner','teacher') AND onboarding_completed_at IS NOT NULL AND onboarding_completed_at<>''").fetchone()[0]),
        'learners_total': int(c.execute("SELECT COUNT(*) FROM users WHERE status='approved' AND role='learner'").fetchone()[0]),
        'learners_activated': int(c.execute("SELECT COUNT(DISTINCT u.id) FROM users u WHERE u.status='approved' AND u.role='learner' AND (EXISTS(SELECT 1 FROM lesson_progress lp WHERE lp.user_id=u.id) OR EXISTS(SELECT 1 FROM attempts a WHERE a.user_id=u.id AND a.status<>'in_progress'))").fetchone()[0]),
        'lessons_completed_7d': int(c.execute("SELECT COUNT(*) FROM lesson_progress WHERE completed_at>=?", (seven_days,)).fetchone()[0]),
        'learners_learning_7d': int(c.execute("SELECT COUNT(DISTINCT lp.user_id) FROM lesson_progress lp JOIN users u ON u.id=lp.user_id WHERE u.status='approved' AND u.role='learner' AND lp.completed_at>=?", (seven_days,)).fetchone()[0]),
        'open_tutor_requests': int(c.execute("SELECT COUNT(*) FROM tutor_sessions WHERE status IN ('requested','in_progress','awaiting_confirmation','disputed')").fetchone()[0]),
        'ungraded_submissions': int(c.execute("SELECT COUNT(*) FROM assignment_submissions WHERE score IS NULL").fetchone()[0]),
        'open_support_tickets': int(c.execute("SELECT COUNT(*) FROM support_tickets WHERE status IN ('open','in_progress')").fetchone()[0]),
    }
    metrics['onboarding_percent'] = int(round(metrics['onboarding_done'] * 100 / metrics['approved_users'])) if metrics['approved_users'] else 0
    metrics['learner_activation_percent'] = int(round(metrics['learners_activated'] * 100 / metrics['learners_total'])) if metrics['learners_total'] else 0
    subject_activity = c.execute('''SELECT co.subject,COUNT(*) AS completions
        FROM lesson_progress lp JOIN lessons l ON l.id=lp.lesson_id JOIN courses co ON co.id=l.course_id
        WHERE lp.completed_at>=? GROUP BY co.subject ORDER BY COUNT(*) DESC,co.subject LIMIT 8''', (seven_days,)).fetchall()
    daily_activity = []
    for days_ago in range(6, -1, -1):
        day = current.date() - timedelta(days=days_ago)
        day_start = day.isoformat() + 'T00:00:00+00:00'
        day_end = (day + timedelta(days=1)).isoformat() + 'T00:00:00+00:00'
        total = int(c.execute('SELECT COUNT(*) FROM lesson_progress WHERE completed_at>=? AND completed_at<?', (day_start, day_end)).fetchone()[0])
        daily_activity.append({'label': day.strftime('%d/%m'), 'completions': total})
    return render_template('owner_retention.html', metrics=metrics, subject_activity=subject_activity,
                           daily_activity=daily_activity, generated_at=now(),
                           period_start=seven_date, period_30_start=thirty_date)


@app.route('/api/owner/live-feed')
@roles_required('owner')
def owner_live_feed():
    # Operational feed only; never return private message bodies or call media.
    c = get_db()
    online_cutoff = (datetime.now(timezone.utc) - timedelta(seconds=75)).isoformat(timespec='seconds')
    rows = c.execute('''SELECT a.id,a.action,a.object_type,a.object_id,a.created_at,
                               COALESCE(u.display_name,'Bot Campus') AS actor_name
                        FROM activity_log a LEFT JOIN users u ON u.id=a.actor_id
                        ORDER BY a.id DESC LIMIT 10''').fetchall()
    labels = {
        'login_success': 'Connexion réussie', 'login_failed': 'Tentative de connexion refusée',
        'user_registered': 'Nouvelle inscription', 'user_approved': 'Compte approuvé',
        'user_rejected': 'Inscription refusée', 'user_role_changed': 'Rôle de compte modifié',
        'user_status_toggled': 'Statut de compte modifié', 'course_created': 'Cours créé',
        'course_submitted': 'Cours soumis pour examen', 'course_approved': 'Cours publié',
        'course_rejected': 'Cours refusé', 'course_access_request_created': 'Demande d’accès à un cours',
        'course_access_request_reviewed': 'Demande d’accès traitée', 'token_payment_requested': 'Demande de paiement reçue',
        'token_payment_proof_uploaded': 'Justificatif de paiement envoyé', 'token_payment_reviewed': 'Paiement traité',
        'shared_media_reviewed': 'Certification média traitée', 'bot_media_technical_validation': 'Bot Campus : média contrôlé',
        'bot_settings_updated': 'Paramètres du bot modifiés', 'chat_retention_cleanup': 'Nettoyage automatique des chats',
        'chat_retention_cleanup_manual': 'Nettoyage manuel des chats', 'live_call_created': 'Appel audio/vidéo lancé',
        'live_call_ended': 'Appel audio/vidéo terminé', 'owner_call_supervision_started': 'Supervision propriétaire démarrée',
        'owner_call_supervision_ended': 'Supervision propriétaire terminée', 'moderation_report_created': 'Nouveau signalement reçu',
        'direct_message_reported': 'Message signalé pour examen', 'tutor_profile_submitted': 'Profil tuteur soumis',
        'tutor_session_requested': 'Séance de tutorat demandée', 'page_area_changed': 'Activité de navigation',
    }
    object_labels = {'user':'compte', 'course':'cours', 'course_access_request':'demande d’accès',
                     'token_payment':'paiement', 'shared_media_asset':'média', 'live_call':'appel',
                     'settings':'paramètres', 'moderation_report':'signalement', 'tutor_session':'séance'}
    events = []
    for row in rows:
        action = str(row['action'] or '')
        raw_label = labels.get(action, action.replace('_', ' ').strip().capitalize() or 'Action enregistrée')
        object_type = str(row['object_type'] or '')
        # Do not send details, usernames, private message content, IPs or full page paths to this widget.
        events.append({'id': int(row['id']), 'action': action, 'actor': str(row['actor_name'] or 'Bot Campus')[:80],
                       'label': raw_label[:100], 'object': object_labels.get(object_type, object_type.replace('_',' ')[:40]),
                       'created_at': str(row['created_at'] or '')})
    online_areas = c.execute('''SELECT current_area,COUNT(*) AS total FROM user_presence p
        JOIN users u ON u.id=p.user_id WHERE u.status='approved' AND p.last_seen_at>=?
        GROUP BY current_area ORDER BY total DESC LIMIT 5''', (online_cutoff,)).fetchall()
    def area_name(path):
        path = str(path or '/')
        rules = [('/owner/','Gestion propriétaire'),('/admin','Administration'),('/community/dm','Chat privé'),
                 ('/community','Chat général'),('/messages','Messagerie'),('/courses','Cours'),('/lessons','Leçons'),
                 ('/workspaces','Salons de travail'),('/competitions','Compétitions'),('/duels','Duels'),
                 ('/wallet','Portefeuille'),('/tutor-sessions','Séances tuteur'),('/labs','Laboratoires')]
        for prefix, label in rules:
            if path.startswith(prefix): return label
        return 'Autres espaces'
    zone_counts = {}
    for row in online_areas:
        label = area_name(row['current_area'])
        zone_counts[label] = zone_counts.get(label, 0) + int(row['total'])
    online_count = int(c.execute("SELECT COUNT(*) FROM user_presence p JOIN users u ON u.id=p.user_id WHERE u.status='approved' AND p.last_seen_at>=?", (online_cutoff,)).fetchone()[0])
    active_calls = int(c.execute("SELECT COUNT(*) FROM live_calls WHERE status IN ('ringing','active')").fetchone()[0])
    pending_actions = int(c.execute("SELECT COUNT(*) FROM users WHERE status='pending'").fetchone()[0])
    pending_actions += int(c.execute("SELECT COUNT(*) FROM courses WHERE status='pending_review'").fetchone()[0])
    pending_actions += int(c.execute("SELECT COUNT(*) FROM tutor_profiles WHERE status='pending_review'").fetchone()[0])
    pending_actions += int(c.execute("SELECT COUNT(*) FROM group_requests WHERE status='pending'").fetchone()[0])
    pending_actions += int(c.execute("SELECT COUNT(*) FROM token_requests WHERE status='pending'").fetchone()[0])
    pending_actions += int(c.execute("SELECT COUNT(*) FROM moderation_reports WHERE status='pending'").fetchone()[0])
    pending_actions += int(c.execute("SELECT COUNT(*) FROM token_payment_requests WHERE status IN ('awaiting_proof','pending_review')").fetchone()[0])
    pending_actions += int(c.execute("SELECT COUNT(*) FROM course_access_requests WHERE status='pending'").fetchone()[0])
    pending_actions += int(c.execute("SELECT COUNT(*) FROM cashout_requests WHERE status='pending'").fetchone()[0])
    pending_actions += int(c.execute("SELECT COUNT(*) FROM tutor_sessions WHERE status IN ('requested','in_progress','awaiting_confirmation','disputed')").fetchone()[0])
    if bot_setting_enabled(c, 'bot_prioritize_media', True):
        pending_actions += int(c.execute("SELECT COUNT(*) FROM shared_media_assets WHERE status='pending'").fetchone()[0])
        pending_actions += int(c.execute("SELECT COUNT(*) FROM tutor_session_media WHERE status='pending'").fetchone()[0])
    pending_actions += int(c.execute("SELECT COUNT(*) FROM tutor_workspaces WHERE status='active'").fetchone()[0])
    return jsonify({'generated_at': now(), 'online_users': online_count, 'active_calls': active_calls,
                    'pending_actions': pending_actions,
                    'zones': [{'label': k, 'count': v} for k, v in list(zone_counts.items())[:4]],
                    'events': events, 'refresh_seconds': 5,
                    'privacy_note': 'Journal opérationnel uniquement : aucun contenu de message, audio ou vidéo n’est affiché.'})


@app.route('/owner/surveillance')
@roles_required('owner')
def owner_live_surveillance():
    return render_template('owner_live_surveillance.html')


def _owner_live_call_summary(c, row, viewer_id):
    call = _live_call_refresh(c, int(row['id']), touched_user_id=None)
    if not call or call['status'] not in ('ringing', 'active'):
        return None
    item = _live_call_dict(c, call, viewer_id)
    ctx = str(call['context_type'] or '')
    if ctx == 'community':
        title = 'Chat général'
    elif ctx == 'direct':
        title = 'Conversation individuelle'
    elif ctx == 'workspace':
        workspace = c.execute('SELECT name FROM tutor_workspaces WHERE id=?', (call['context_id'],)).fetchone()
        title = str(workspace['name'] if workspace else 'Salon de travail')
    elif ctx == 'tutor_session':
        session_row = c.execute('SELECT subject FROM tutor_sessions WHERE id=?', (call['context_id'],)).fetchone()
        title = 'Séance synchronisée' + (f' · {session_row["subject"]}' if session_row else '')
    else:
        title = 'Appel professionnel'
    item['context_title'] = title
    item['joined_count'] = sum(1 for p in item.get('participants', []) if p.get('status') == 'joined' and not p.get('is_supervisor'))
    item['supervised_by_owner'] = any(p.get('is_supervisor') and int(p.get('user_id', 0)) == int(viewer_id) and p.get('status') == 'joined' for p in item.get('participants', []))
    return item


@app.route('/api/owner/surveillance/calls')
@roles_required('owner')
def owner_surveillance_calls_api():
    c = get_db()
    rows = c.execute("SELECT * FROM live_calls WHERE status IN ('ringing','active') ORDER BY CASE WHEN status='active' THEN 0 ELSE 1 END,id DESC LIMIT 40").fetchall()
    calls = []
    for row in rows:
        item = _owner_live_call_summary(c, row, int(g.user['id']))
        if item:
            calls.append(item)
    c.commit()
    return jsonify({'ok': True, 'generated_at': now(), 'calls': calls, 'max_monitors': 3,
                    'privacy_note': 'L’aperçu audio/vidéo est uniquement activé lorsque le propriétaire rejoint explicitement une supervision. Cette présence est visible et notifiée. Aucun flux n’est enregistré.'})


@app.route('/api/owner/surveillance/calls/<int:call_id>/join', methods=['POST'])
@roles_required('owner')
def owner_surveillance_join_api(call_id):
    c = get_db()
    data = request.get_json(silent=True) or {}
    allowed_reasons = {
        'quality': 'Contrôle qualité', 'safety': 'Vérification de sécurité',
        'reported': 'Suite à un signalement', 'support': 'Assistance technique'
    }
    reason = str(data.get('reason', '')).strip().lower()
    if reason not in allowed_reasons:
        return jsonify({'ok': False, 'error': 'Choisis le motif de supervision avant de rejoindre.'}), 400
    owner_id = int(g.user['id'])
    call = c.execute("SELECT * FROM live_calls WHERE id=? AND status IN ('ringing','active')", (call_id,)).fetchone()
    if not call:
        return jsonify({'ok': False, 'error': 'Cet appel n’est plus actif.'}), 404
    call = _live_call_refresh(c, call_id, touched_user_id=owner_id)
    if not call or call['status'] not in ('ringing', 'active'):
        c.commit()
        return jsonify({'ok': False, 'error': 'Cet appel vient de se terminer.'}), 410
    existing_super = c.execute("SELECT id FROM live_call_supervision WHERE call_id=? AND supervisor_id=? AND status='active'", (call_id, owner_id)).fetchone()
    if not existing_super:
        active_monitors = c.execute("SELECT COUNT(*) FROM live_call_supervision WHERE supervisor_id=? AND status='active'", (owner_id,)).fetchone()[0]
        if int(active_monitors or 0) >= 3:
            return jsonify({'ok': False, 'error': 'Tu supervises déjà trois appels. Quitte une fenêtre avant d’en ajouter une autre.'}), 409
        # Preserve the existing 6-person limit, including invitations that can still be accepted.
        owner_part = c.execute('SELECT status FROM live_call_participants WHERE call_id=? AND user_id=?', (call_id, owner_id)).fetchone()
        counted = c.execute("SELECT COUNT(*) FROM live_call_participants WHERE call_id=? AND status IN ('joined','invited','postponed')", (call_id,)).fetchone()[0]
        if (not owner_part or owner_part['status'] == 'left') and int(counted or 0) >= 6:
            return jsonify({'ok': False, 'error': 'Cet appel a atteint sa capacité maximale de six personnes.'}), 409
        stamp = now()
        if owner_part:
            c.execute("UPDATE live_call_participants SET status='joined',responded_at=?,joined_at=?,last_seen_at=?,left_at='',duration_seconds=0 WHERE call_id=? AND user_id=?", (stamp, stamp, stamp, call_id, owner_id))
        else:
            c.execute("INSERT INTO live_call_participants(call_id,user_id,status,invited_at,responded_at,joined_at,last_seen_at,left_at,duration_seconds) VALUES(?,?,'joined',?,?,?,?, '',0)", (call_id, owner_id, stamp, stamp, stamp, stamp))
        c.execute("INSERT INTO live_call_supervision(call_id,supervisor_id,status,reason,joined_at,ended_at) VALUES(?,?,'active',?,?, '')", (call_id, owner_id, allowed_reasons[reason], stamp))
        participant_rows = c.execute("SELECT user_id FROM live_call_participants WHERE call_id=? AND user_id<>? AND status='joined'", (call_id, owner_id)).fetchall()
        for participant in participant_rows:
            create_notification(c, int(participant['user_id']), 'owner_call_supervision', 'Supervision propriétaire active',
                'Le propriétaire a rejoint cet appel en supervision professionnelle. Sa présence est visible dans la liste des participants. L’audio et la vidéo ne sont pas enregistrés.',
                url_for('notifications_page'), f'owner-call-supervision:{call_id}:{owner_id}:{participant["user_id"]}')
        log_action('owner_call_supervision_started', 'live_call', call_id, f'reason={allowed_reasons[reason]}; owner_visible=true; media_recording=false')
    c.commit()
    call = c.execute('SELECT * FROM live_calls WHERE id=?', (call_id,)).fetchone()
    return jsonify({'ok': True, 'call': _live_call_dict(c, call, owner_id), 'read_only_media': True,
                    'notice': 'Supervision visible; aucun média n’est enregistré.'})


@app.route('/api/owner/surveillance/calls/<int:call_id>/leave', methods=['POST'])
@roles_required('owner')
def owner_surveillance_leave_api(call_id):
    c = get_db(); owner_id = int(g.user['id']); stamp = now()
    supervision = c.execute("SELECT * FROM live_call_supervision WHERE call_id=? AND supervisor_id=? AND status='active' ORDER BY id DESC LIMIT 1", (call_id, owner_id)).fetchone()
    if not supervision:
        return jsonify({'ok': True, 'ended': True})
    call = c.execute('SELECT * FROM live_calls WHERE id=?', (call_id,)).fetchone()
    part = c.execute('SELECT * FROM live_call_participants WHERE call_id=? AND user_id=?', (call_id, owner_id)).fetchone()
    c.execute("UPDATE live_call_supervision SET status='ended',ended_at=? WHERE id=?", (stamp, supervision['id']))
    if part and part['status'] == 'joined':
        duration = _live_iso_seconds(max(str(call['started_at'] or ''), str(part['joined_at'] or '')) if call and call['started_at'] else part['joined_at'], stamp)
        c.execute("UPDATE live_call_participants SET status='left',left_at=?,duration_seconds=? WHERE call_id=? AND user_id=?", (stamp, duration, call_id, owner_id))
    c.execute('DELETE FROM live_call_signals WHERE call_id=? AND (sender_id=? OR recipient_id=?)', (call_id, owner_id, owner_id))
    log_action('owner_call_supervision_ended', 'live_call', call_id, 'owner_left_supervision=true; media_recording=false')
    joined = c.execute("""SELECT COUNT(*) FROM live_call_participants p WHERE p.call_id=? AND p.status='joined'
        AND NOT EXISTS (SELECT 1 FROM live_call_supervision s WHERE s.call_id=p.call_id AND s.supervisor_id=p.user_id AND s.status='active')""", (call_id,)).fetchone()[0]
    if int(joined or 0) == 0 and call and call['status'] in ('ringing','active'):
        _live_call_end(c, call_id, reason='Aucun participant de l’appel ne reste connecté.')
    c.commit()
    return jsonify({'ok': True, 'ended': True})


# -----------------------------------------------------------------------------
# KALYTRON LEARNING — gestion commerciale, portefeuille et contrôle des accès
# -----------------------------------------------------------------------------
@app.route('/owner/commerce', methods=['GET','POST'])
@roles_required('owner')
@owner_step_up_required
def owner_commerce():
    c=get_db()
    if request.method=='POST':
        try:
            token_price=int(request.form.get('token_price_fcfa','100'))
            student_fee=float(request.form.get('student_exchange_fee_percent','0'))
            tutor_fee=float(request.form.get('tutor_exchange_fee_percent','5'))
            commission=float(request.form.get('commercial_commission_percent','0'))
            publication_fee=int(request.form.get('permanent_course_publication_fee_tokens','10'))
            grant_count=int(request.form.get('default_course_grant_count','3'))
            submission_cost=int(request.form.get('course_submission_cost','10'))
            evaluation_min=int(request.form.get('tutor_session_evaluation_min_questions','5'))
            homework_min=int(request.form.get('tutor_session_homework_min_questions','10'))
            homework_weight=int(request.form.get('tutor_session_homework_missing_weight_percent','60'))
        except ValueError:
            flash('Les paramètres doivent être numériques.','danger'); return redirect(url_for('owner_commerce'))
        if not 1<=token_price<=1000000 or not 0<=student_fee<=100 or not 0<=tutor_fee<=100 or not 0<=commission<=50 or not 0<=publication_fee<=100000 or not 1<=grant_count<=100 or not 0<=submission_cost<=100000 or not 1<=evaluation_min<=20 or not 10<=homework_min<=50 or not 10<=homework_weight<=90:
            flash('Un paramètre est hors limites. Vérifie les valeurs.','danger'); return redirect(url_for('owner_commerce'))
        mobile=re.sub(r'[^0-9+]','',request.form.get('orange_money_number','54513398'))[:24]
        if len(re.sub(r'\D','',mobile))<8:
            flash('Le numéro Orange Money est invalide.','danger'); return redirect(url_for('owner_commerce'))
        mode='1' if request.form.get('commercial_mode')=='on' else '0'
        for key,value in [('commercial_mode',mode),('token_price_fcfa',token_price),('student_exchange_fee_percent',student_fee),('tutor_exchange_fee_percent',tutor_fee),('commercial_commission_percent',commission),('permanent_course_publication_fee_tokens',publication_fee),('default_course_grant_count',grant_count),('course_submission_cost',submission_cost),('tutor_session_evaluation_min_questions',evaluation_min),('tutor_session_homework_min_questions',homework_min),('tutor_session_homework_missing_weight_percent',homework_weight),('orange_money_number',mobile)]: set_setting(c,key,value)
        log_action('commerce_settings_updated','settings',None,f'mode={mode}; token_price={token_price}; OM number masked')
        c.commit(); flash('Paramètres commerciaux enregistrés. '+('Le mode commercial est ACTIVÉ : les interfaces commerciales sont maintenant visibles.' if mode=='1' else 'Le campus fonctionne maintenant en mode gratuit.'),'success')
        return redirect(url_for('owner_commerce'))
    stats={
      'payments':c.execute("SELECT COUNT(*) FROM token_payment_requests WHERE status IN ('awaiting_proof','pending_review')").fetchone()[0],
      'cashouts':c.execute("SELECT COUNT(*) FROM cashout_requests WHERE status='pending'").fetchone()[0],
      'sessions':c.execute("SELECT COUNT(*) FROM tutor_sessions WHERE status IN ('requested','in_progress','awaiting_confirmation','disputed')").fetchone()[0],
      'complaints':c.execute("SELECT COUNT(*) FROM complaints WHERE status IN ('pending','investigating')").fetchone()[0],
      'access_requests':c.execute("SELECT COUNT(*) FROM course_access_requests WHERE status='pending'").fetchone()[0],
      'documents':c.execute("SELECT COUNT(*) FROM tutor_private_documents WHERE status='pending'").fetchone()[0]
    }
    payments=c.execute("SELECT p.*,u.username,u.display_name FROM token_payment_requests p JOIN users u ON u.id=p.user_id WHERE p.status IN ('awaiting_proof','pending_review') ORDER BY p.created_at").fetchall()
    cashouts=c.execute("SELECT x.*,u.username,u.display_name FROM cashout_requests x JOIN users u ON u.id=x.user_id WHERE x.status='pending' ORDER BY x.created_at").fetchall()
    # Refresh active rooms before presenting owner actions, so deadlines are enforced even if no participant is online.
    for active_row in c.execute("SELECT id FROM tutor_sessions WHERE status='in_progress'").fetchall():
        refresh_session_lifecycle(c, active_row['id'])
    c.commit()
    pending_sessions=c.execute("SELECT s.*,st.display_name AS student_name,tt.display_name AS tutor_name FROM tutor_sessions s JOIN users st ON st.id=s.student_id JOIN users tt ON tt.id=s.tutor_id WHERE s.status IN ('requested','in_progress','awaiting_confirmation','disputed') ORDER BY s.created_at").fetchall()
    session_quality={row['id']:session_pedagogy_check(c,row['id']) for row in pending_sessions}
    session_settlement={row['id']:calculate_session_settlement_recommendation(c,row['id']) for row in pending_sessions}
    session_checklist_status={}
    for pending in pending_sessions:
        answers=_session_checklist_answers(c,pending['id'])
        session_checklist_status[pending['id']]={
            'tutor_submitted':bool(answers.get(int(pending['tutor_id']))),
            'student_submitted':bool(answers.get(int(pending['student_id']))),
        }
    session_reports={r['session_id']:r for r in c.execute("SELECT * FROM tutor_session_reports WHERE owner_status='pending'").fetchall()}
    session_report_details={}
    for report_sid,report_row in session_reports.items():
        try: session_report_details[report_sid]=json.loads(report_row['details_json'])
        except (TypeError,ValueError): session_report_details[report_sid]={}
    access_requests=c.execute("SELECT r.*,u.username,u.display_name FROM course_access_requests r JOIN users u ON u.id=r.student_id WHERE r.status='pending' ORDER BY r.created_at").fetchall()
    return render_template('owner_commerce.html',settings={k:setting_value(k,v) for k,v in {'commercial_mode':'0','token_price_fcfa':'100','orange_money_number':'54513398','student_exchange_fee_percent':'0','tutor_exchange_fee_percent':'5','commercial_commission_percent':'0','permanent_course_publication_fee_tokens':'10','default_course_grant_count':'3','course_submission_cost':'10','tutor_session_evaluation_min_questions':'5','tutor_session_homework_min_questions':'10','tutor_session_homework_missing_weight_percent':'60'}.items()},stats=stats,payments=payments,cashouts=cashouts,pending_sessions=pending_sessions,session_quality=session_quality,session_settlement=session_settlement,session_checklist_status=session_checklist_status,session_reports=session_reports,session_report_details=session_report_details,access_requests=access_requests)

@app.route('/owner/commerce/suivi')
@roles_required('owner')
def owner_commerce_tracking():
    c=get_db()
    query=request.args.get('q','').strip()[:80]
    like=f'%{query}%'
    balances=c.execute("SELECT u.id,u.username,u.display_name,u.role,u.token_balance,u.status FROM users u WHERE (?='' OR u.username LIKE ? OR u.display_name LIKE ?) ORDER BY u.display_name LIMIT 300",(query,like,like)).fetchall()
    sessions=c.execute("SELECT s.*,st.username AS student_username,st.display_name AS student_name,tt.username AS tutor_username,tt.display_name AS tutor_name FROM tutor_sessions s JOIN users st ON st.id=s.student_id JOIN users tt ON tt.id=s.tutor_id WHERE (?='' OR st.username LIKE ? OR st.display_name LIKE ? OR tt.username LIKE ? OR tt.display_name LIKE ?) ORDER BY s.id DESC LIMIT 300",(query,like,like,like,like)).fetchall()
    sales=c.execute("SELECT x.*,co.title AS course_title,st.username AS student_username,st.display_name AS student_name,tt.username AS tutor_username,tt.display_name AS tutor_name FROM permanent_course_sales x JOIN courses co ON co.id=x.course_id JOIN users st ON st.id=x.student_id JOIN users tt ON tt.id=x.tutor_id WHERE (?='' OR st.username LIKE ? OR st.display_name LIKE ? OR tt.username LIKE ? OR tt.display_name LIKE ? OR co.title LIKE ?) ORDER BY x.id DESC LIMIT 300",(query,like,like,like,like,like)).fetchall()
    payments=c.execute("SELECT p.*,u.username,u.display_name FROM token_payment_requests p JOIN users u ON u.id=p.user_id WHERE (?='' OR u.username LIKE ? OR u.display_name LIKE ?) ORDER BY p.id DESC LIMIT 300",(query,like,like)).fetchall()
    cashouts=c.execute("SELECT x.*,u.username,u.display_name FROM cashout_requests x JOIN users u ON u.id=x.user_id WHERE (?='' OR u.username LIKE ? OR u.display_name LIKE ?) ORDER BY x.id DESC LIMIT 300",(query,like,like)).fetchall()
    platform_events=c.execute("SELECT e.*,u.username,u.display_name FROM platform_ledger e LEFT JOIN users u ON u.id=e.user_id WHERE (?='' OR u.username LIKE ? OR u.display_name LIKE ? OR e.description LIKE ?) ORDER BY e.id DESC LIMIT 400",(query,like,like,like)).fetchall()
    totals={
      'platform_fee_tokens':c.execute("SELECT COALESCE(SUM(tokens_delta),0) FROM platform_ledger WHERE event_type IN ('platform_commission_tokens','permanent_publication_fee_tokens')").fetchone()[0],
      'platform_fee_fcfa':c.execute("SELECT COALESCE(SUM(fcfa_delta),0) FROM platform_ledger WHERE event_type IN ('platform_commission_tokens','permanent_publication_fee_tokens','cashout_fee')").fetchone()[0],
      'session_tokens':c.execute("SELECT COALESCE(SUM(price_tokens),0) FROM tutor_sessions WHERE status IN ('settled','disputed','awaiting_confirmation','in_progress','requested')").fetchone()[0],
      'sales_tokens':c.execute('SELECT COALESCE(SUM(price_tokens),0) FROM permanent_course_sales').fetchone()[0],
      'payments_fcfa':c.execute("SELECT COALESCE(SUM(confirmed_amount_fcfa),0) FROM token_payment_requests WHERE status='approved'").fetchone()[0],
      'cashouts_fcfa':c.execute("SELECT COALESCE(SUM(net_fcfa),0) FROM cashout_requests WHERE status='paid'").fetchone()[0],
      'open_complaints':c.execute("SELECT COUNT(*) FROM complaints WHERE status IN ('pending','investigating')").fetchone()[0],
    }
    return render_template('owner_commerce_tracking.html',query=query,balances=balances,sessions=sessions,sales=sales,payments=payments,cashouts=cashouts,platform_events=platform_events,totals=totals)

@app.route('/wallet', methods=['GET'])
@login_required
def wallet():
    c=get_db()
    payments=c.execute('SELECT * FROM token_payment_requests WHERE user_id=? ORDER BY id DESC LIMIT 40',(g.user['id'],)).fetchall()
    cashouts=c.execute('SELECT * FROM cashout_requests WHERE user_id=? ORDER BY id DESC LIMIT 40',(g.user['id'],)).fetchall()
    ledger=c.execute('SELECT * FROM token_ledger WHERE user_id=? ORDER BY id DESC LIMIT 50',(g.user['id'],)).fetchall()
    transfers=c.execute('''SELECT t.*,su.username AS sender_username,su.display_name AS sender_name,
        ru.username AS recipient_username,ru.display_name AS recipient_name
        FROM token_transfers t JOIN users su ON su.id=t.sender_id JOIN users ru ON ru.id=t.recipient_id
        WHERE t.sender_id=? OR t.recipient_id=? ORDER BY t.id DESC LIMIT 50''',(g.user['id'],g.user['id'])).fetchall()
    fee=float(setting_value('student_exchange_fee_percent','0') if g.user['role']=='learner' else setting_value('tutor_exchange_fee_percent','5'))
    offers=[]
    return render_template('wallet.html',payments=payments,cashouts=cashouts,ledger=ledger,exchange_fee=fee,transfers=transfers)

@app.route('/wallet/transfer', methods=['POST'])
@commerce_required
def transfer_tokens():
    if g.user['role'] not in ('learner','teacher'):
        abort(403)
    c=get_db()
    recipient_name=request.form.get('recipient_username','').strip()[:80]
    note=request.form.get('note','').strip()[:240]
    try:
        amount=int(request.form.get('tokens','0'))
    except (TypeError,ValueError):
        abort(400)
    if not 1 <= amount <= 1000000:
        flash('Le transfert doit être compris entre 1 et 1 000 000 jetons.','danger')
        return redirect(url_for('wallet'))
    if not recipient_name:
        flash('Indique le nom d’utilisateur exact du destinataire.','danger')
        return redirect(url_for('wallet'))
    try:
        c.execute('BEGIN IMMEDIATE')
        sender=c.execute('SELECT id,token_balance,wallet_frozen,account_archived FROM users WHERE id=?',(g.user['id'],)).fetchone()
        recipient=c.execute("SELECT id,username,display_name,role,status,account_archived FROM users WHERE lower(username)=lower(?)",(recipient_name,)).fetchone()
        if not sender or not recipient or recipient['id']==g.user['id'] or recipient['role'] not in ('learner','teacher') or recipient['status']!='approved' or int(recipient['account_archived'] or 0):
            c.rollback(); flash('Destinataire introuvable, indisponible ou non autorisé. Vérifie son nom d’utilisateur.','danger'); return redirect(url_for('wallet'))
        restriction=wallet_restriction(c,g.user['id'])
        if restriction:
            c.rollback(); flash(restriction,'danger'); return redirect(url_for('wallet'))
        if int(sender['token_balance'] or 0)<amount:
            c.rollback(); flash('Solde insuffisant pour effectuer ce transfert.','danger'); return redirect(url_for('wallet'))
        # Every balance mutation, transfer record, ledger entry and notification is committed atomically.
        debit=c.execute('UPDATE users SET token_balance=token_balance-? WHERE id=? AND token_balance>=?',(amount,g.user['id'],amount))
        if debit.rowcount != 1:
            c.rollback(); flash('Le solde a changé. Recharge le portefeuille puis réessaie.','warning'); return redirect(url_for('wallet'))
        c.execute('UPDATE users SET token_balance=token_balance+? WHERE id=?',(amount,recipient['id']))
        cur=c.execute('INSERT INTO token_transfers(sender_id,recipient_id,amount,note,status,created_at) VALUES(?,?,?,?,?,?)',(g.user['id'],recipient['id'],amount,note,'completed',now()))
        transfer_id=cur.lastrowid
        c.execute('INSERT INTO token_ledger(user_id,amount,reason,reference_type,reference_id,created_at) VALUES(?,?,?,?,?,?)',(g.user['id'],-amount,'token_transfer_sent','token_transfer',transfer_id,now()))
        c.execute('INSERT INTO token_ledger(user_id,amount,reason,reference_type,reference_id,created_at) VALUES(?,?,?,?,?,?)',(recipient['id'],amount,'token_transfer_received','token_transfer',transfer_id,now()))
        create_notification(c,recipient['id'],'wallet_transfer_received','Jetons reçus',f'{g.user["display_name"]} t’a transféré {amount} jeton(s).',url_for('wallet'),f'token-transfer-received:{transfer_id}')
        create_notification(c,g.user['id'],'wallet_transfer_sent','Transfert effectué',f'Tu as transféré {amount} jeton(s) à {recipient["display_name"]}.',url_for('wallet'),f'token-transfer-sent:{transfer_id}')
        log_action('token_transfer_completed','token_transfer',transfer_id,f'destinataire={recipient["username"]}; montant={amount}')
        c.commit()
        flash(f'Transfert confirmé : {amount} jeton(s) envoyé(s) à {recipient["display_name"]}.','success')
    except sqlite3.Error:
        c.rollback(); flash('Le transfert a échoué sans validation. Vérifie le solde et réessaie.','danger')
    return redirect(url_for('wallet'))

@app.route('/wallet/token-order', methods=['POST'])
@commerce_required
def create_token_order():
    c=get_db()
    if g.user['role'] not in ('learner','teacher'):
        abort(403)
    try: amount=max(1,min(1000000,int(request.form.get('tokens','0'))))
    except ValueError: abort(400)
    method=request.form.get('method','guided')
    if method not in ('guided','proof_now'): abort(400)
    fcfa=amount*setting_int('token_price_fcfa',100)
    try: submitted_fcfa=int(request.form.get('amount_fcfa','0'))
    except ValueError: abort(400)
    if submitted_fcfa!=fcfa:
        flash(f'Le montant doit être exactement {fcfa} FCFA pour {amount} jeton(s).','danger'); return redirect(url_for('wallet'))
    proof=request.files.get('proof')
    stored=''; original=''
    if method=='proof_now':
        if not proof or not proof.filename:
            flash('Pour la méthode avec justificatif immédiat, joins la capture ou le reçu PDF.','danger'); return redirect(url_for('wallet'))
        try:
            proof.stream.seek(0,2)
            if proof.stream.tell()>10*1024*1024: raise ValueError('La preuve ne doit pas dépasser 10 Mo.')
            proof.stream.seek(0); stored,original=secure_private_filename('payment',proof); proof.save(PRIVATE_UPLOADS/stored)
        except ValueError as e: flash(str(e),'danger'); return redirect(url_for('wallet'))
    c.execute('INSERT INTO token_payment_requests(user_id,requested_tokens,amount_fcfa,method,status,payment_reference,proof_stored,proof_original,created_at) VALUES(?,?,?,?,?,?,?,?,?)',
      (g.user['id'],amount,fcfa,method,'pending_review' if stored else 'awaiting_proof',request.form.get('payment_reference','').strip()[:120],stored,original,now()))
    rid=c.execute('SELECT last_insert_rowid()').fetchone()[0]
    notify_owner_action(c,f'token-payment:{rid}','Paiement de jetons à vérifier',f'{g.user["display_name"]} demande {amount} jeton(s) soit {fcfa:,} FCFA.'.replace(',',' '),url_for('owner_commerce')+'#paiements')
    log_action('token_payment_requested','token_payment',rid,f'tokens={amount}; fcfa={fcfa}; method={method}')
    c.commit()
    flash(f'Demande créée : {amount} jeton(s) = {fcfa} FCFA. Aucun jeton ne sera crédité avant contrôle du transfert par le propriétaire.','success')
    return redirect(url_for('wallet'))

@app.route('/wallet/token-order/<int:request_id>/proof', methods=['POST'])
@commerce_required
def upload_token_payment_proof(request_id):
    c=get_db(); row=c.execute("SELECT * FROM token_payment_requests WHERE id=? AND user_id=? AND status='awaiting_proof'",(request_id,g.user['id'])).fetchone()
    if not row: abort(404)
    proof=request.files.get('proof')
    if not proof or not proof.filename: flash('Ajoute une capture de preuve ou un reçu PDF.','danger'); return redirect(url_for('wallet'))
    try:
        proof.stream.seek(0,2)
        if proof.stream.tell()>10*1024*1024: raise ValueError('La preuve ne doit pas dépasser 10 Mo.')
        proof.stream.seek(0); stored,original=secure_private_filename('payment',proof); proof.save(PRIVATE_UPLOADS/stored)
    except ValueError as e: flash(str(e),'danger'); return redirect(url_for('wallet'))
    c.execute("UPDATE token_payment_requests SET proof_stored=?,proof_original=?,payment_reference=?,status='pending_review' WHERE id=?",(stored,original,request.form.get('payment_reference','').strip()[:120],request_id))
    notify_owner_action(c,f'token-payment-proof:{request_id}','Justificatif Orange Money reçu',f'Le dossier de paiement #{request_id} est prêt pour vérification.',url_for('owner_commerce')+'#paiements')
    log_action('token_payment_proof_uploaded','token_payment',request_id,original); c.commit(); flash('Justificatif transmis. La demande attend le contrôle réel du transfert.','success'); return redirect(url_for('wallet'))

@app.route('/wallet/exchange', methods=['POST'])
@commerce_required
def request_cashout():
    c=get_db()
    try: amount=max(1,min(1000000,int(request.form.get('tokens','0'))))
    except ValueError: abort(400)
    phone=re.sub(r'[^0-9+]','',request.form.get('receiver_phone',''))[:24]
    if len(re.sub(r'\D','',phone))<8: flash('Indique un numéro de réception valide.','danger'); return redirect(url_for('wallet'))
    if g.user['role'] not in ('learner','teacher'): abort(403)
    fee_pct=float(setting_value('student_exchange_fee_percent','0') if g.user['role']=='learner' else setting_value('tutor_exchange_fee_percent','5'))
    gross=amount*setting_int('token_price_fcfa',100); fee=int(round(gross*fee_pct/100)); net=gross-fee
    try:
        c.execute('BEGIN IMMEDIATE')
        user=c.execute('SELECT token_balance FROM users WHERE id=?',(g.user['id'],)).fetchone()
        if not user or user['token_balance']<amount:
            c.rollback(); flash('Solde insuffisant pour cette conversion.','danger'); return redirect(url_for('wallet'))
        if amount>0:
            restriction=wallet_restriction(c,g.user['id'])
            if restriction:
                c.rollback(); flash(restriction,'danger'); return redirect(url_for('wallet'))
        c.execute('UPDATE users SET token_balance=token_balance-? WHERE id=?',(amount,g.user['id']))
        cur=c.execute('INSERT INTO cashout_requests(user_id,role_at_request,tokens,gross_fcfa,fee_fcfa,net_fcfa,receiver_phone,created_at) VALUES(?,?,?,?,?,?,?,?)',(g.user['id'],g.user['role'],amount,gross,fee,net,phone,now()))
        rid=cur.lastrowid
        c.execute('INSERT INTO token_ledger(user_id,amount,reason,reference_type,reference_id,created_at) VALUES(?,?,?,?,?,?)',(g.user['id'],-amount,'cashout_reserved','cashout',rid,now()))
        notify_owner_action(c,f'cashout:{rid}','Conversion de jetons à payer',f'{g.user["display_name"]} demande {net} FCFA pour {amount} jetons.',url_for('owner_commerce')+'#retraits')
        log_action('cashout_requested','cashout',rid,f'tokens={amount}; net_fcfa={net}; fee_fcfa={fee}')
        c.commit(); flash(f'Demande enregistrée : {gross} FCFA, frais {fee} FCFA, montant net {net} FCFA. Les jetons sont réservés jusqu’à décision.','success')
    except sqlite3.Error:
        c.rollback(); flash('La demande n’a pas pu être créée. Réessaie.','danger')
    return redirect(url_for('wallet'))

@app.route('/owner/commerce/payments/<int:request_id>/proof')
@roles_required('owner')
def owner_payment_proof(request_id):
    row=get_db().execute('SELECT proof_stored,proof_original FROM token_payment_requests WHERE id=? AND proof_stored<>\'\'',(request_id,)).fetchone()
    if not row: abort(404)
    path=PRIVATE_UPLOADS/row['proof_stored']
    if not path.is_file(): abort(404)
    return send_file(path,as_attachment=True,download_name=row['proof_original'],conditional=False)

@app.route('/owner/commerce/payments/<int:request_id>', methods=['POST'])
@roles_required('owner')
@owner_step_up_required
def review_token_payment(request_id):
    c=get_db(); decision=request.form.get('decision'); note=request.form.get('note','').strip()[:500]
    if decision not in ('approve','reject'): abort(400)
    try:
        c.execute('BEGIN IMMEDIATE')
        # Laisser le propriétaire traiter les demandes incomplètes (sans preuve) :
        # le refus doit être possible même si la demande est encore awaiting_proof.
        row=c.execute("SELECT * FROM token_payment_requests WHERE id=? AND status IN ('awaiting_proof','pending_review')",(request_id,)).fetchone()
        if not row:
            c.rollback(); flash('Demande indisponible ou déjà traitée.','warning'); return redirect(url_for('owner_commerce')+'#paiements')
        if transaction_is_held(c,'token_payment',request_id):
            c.rollback(); flash('Cette demande est bloquée dans Gouvernance & sécurité. Libère le blocage avant de la traiter.','warning'); return redirect(url_for('owner_governance')+'#transactions')
        if decision=='approve':
            # Une demande sans preuve ne peut jamais être approuvée ni créditée.
            if row['status'] != 'pending_review' or not row['proof_stored']:
                c.rollback(); flash('Impossible d’approuver cette demande : le justificatif doit d’abord être transmis et examiné.','danger'); return redirect(url_for('owner_commerce')+'#paiements')
            if request.form.get('receipt_verified') != '1':
                c.rollback(); flash('Coche la confirmation après avoir vérifié le crédit réel dans l’historique Orange Money.','danger'); return redirect(url_for('owner_commerce')+'#paiements')
            try: grant=max(1,min(1000000,int(request.form.get('granted_tokens',row['requested_tokens'])))); verified_fcfa=max(1,int(request.form.get('confirmed_amount_fcfa',row['amount_fcfa'])))
            except ValueError: c.rollback(); flash('Montant confirmé et jetons doivent être numériques.','danger'); return redirect(url_for('owner_commerce')+'#paiements')
            unit_price=max(1,row['amount_fcfa']//row['requested_tokens'])
            if verified_fcfa != grant*unit_price:
                c.rollback(); flash(f'Incohérence : pour {grant} jeton(s), le montant confirmé doit être exactement {grant*unit_price} FCFA.','danger'); return redirect(url_for('owner_commerce')+'#paiements')
            c.execute('UPDATE users SET token_balance=token_balance+? WHERE id=?',(grant,row['user_id']))
            c.execute('INSERT INTO token_ledger(user_id,amount,reason,reference_type,reference_id,created_at) VALUES(?,?,?,?,?,?)',(row['user_id'],grant,'orange_money_payment','token_payment',request_id,now()))
            record_platform_event(c,f'token-recharge:{request_id}','token_recharge_received','token_payment',request_id,row['user_id'],0,verified_fcfa,f'Transfert Orange Money vérifié manuellement ; attribution de {grant} jetons.')
            status='approved'; note=(note+' · ' if note else '')+f'Transfert confirmé : {verified_fcfa} FCFA ; crédit : {grant} jetons.'; body=f'{grant} jeton(s) ont été crédités après contrôle du transfert de {verified_fcfa} FCFA.'
        else:
            grant=0; verified_fcfa=0; status='rejected'
            if not note:
                note=('Demande refusée : aucun justificatif de paiement n’a été fourni.' if not row['proof_stored'] else 'Demande refusée après examen par le propriétaire.')
            body=note
        external_verified=1 if decision=='approve' and request.form.get('receipt_verified')=='1' else 0
        c.execute('UPDATE token_payment_requests SET status=?,granted_tokens=?,confirmed_amount_fcfa=?,external_payment_verified=?,external_payment_verified_at=?,external_payment_verified_by=?,review_note=?,reviewed_by=?,reviewed_at=? WHERE id=?',(status,grant,verified_fcfa,external_verified,now() if external_verified else '',g.user['id'] if external_verified else None,note,g.user['id'],now(),request_id))
        title='Bot Campus : paiement de jetons validé' if decision=='approve' else 'Bot Campus : paiement de jetons refusé'
        create_notification(c,row['user_id'],'token_payment_decision',title,body,url_for('wallet'),f'token-payment-result:{request_id}')
        log_action('token_payment_reviewed','token_payment',request_id,f'{status}; note={note}')
        c.commit()
        if decision=='approve':
            flash('Paiement validé. Les jetons ont été crédités après vérification manuelle.','success')
        else:
            flash('Demande de paiement refusée. Le demandeur a été notifié et aucun jeton n’a été crédité.','warning')
    except sqlite3.Error:
        c.rollback(); flash('Erreur de traitement du paiement.','danger')
    return redirect(url_for('owner_commerce')+'#paiements')

@app.route('/owner/commerce/cashouts/<int:request_id>', methods=['POST'])
@roles_required('owner')
@owner_step_up_required
def review_cashout(request_id):
    c=get_db(); decision=request.form.get('decision'); note=request.form.get('note','').strip()[:500]; ref=request.form.get('payment_reference','').strip()[:120]
    if decision not in ('paid','reject'): abort(400)
    try:
        c.execute('BEGIN IMMEDIATE')
        row=c.execute("SELECT * FROM cashout_requests WHERE id=? AND status='pending'",(request_id,)).fetchone()
        if not row: c.rollback(); flash('Demande déjà traitée.','warning'); return redirect(url_for('owner_commerce')+'#retraits')
        if transaction_is_held(c,'cashout',request_id):
            c.rollback(); flash('Ce retrait est bloqué dans Gouvernance & sécurité. Libère le blocage avant de le traiter.','warning'); return redirect(url_for('owner_governance')+'#transactions')
        if decision=='paid':
            restriction=wallet_restriction(c,row['user_id'])
            if restriction: c.rollback(); flash('Paiement sortant interdit : '+restriction,'danger'); return redirect(url_for('owner_governance')+'#transactions')
        if decision=='reject':
            c.execute('UPDATE users SET token_balance=token_balance+? WHERE id=?',(row['tokens'],row['user_id']))
            c.execute('INSERT INTO token_ledger(user_id,amount,reason,reference_type,reference_id,created_at) VALUES(?,?,?,?,?,?)',(row['user_id'],row['tokens'],'cashout_refund','cashout',request_id,now()))
            status='rejected'; body='La conversion a été refusée. Les jetons réservés ont été restitués. '+note
        else:
            if not ref: c.rollback(); flash('Ajoute la référence du transfert sortant avant de marquer payé.','danger'); return redirect(url_for('owner_commerce')+'#retraits')
            status='paid'; body=f'La demande de conversion a été marquée payée pour {row["net_fcfa"]} FCFA. Référence : {ref}.'
            record_platform_event(c,f'cashout-paid:{request_id}','cashout_paid','cashout',request_id,row['user_id'],-row['tokens'],-row['net_fcfa'],f'Paiement sortant confirmé par le propriétaire ; référence {ref}.')
            if row['fee_fcfa']:
                record_platform_event(c,f'cashout-fee:{request_id}','cashout_fee','cashout',request_id,row['user_id'],0,row['fee_fcfa'],f'Frais de conversion du retrait #{request_id}.')
        c.execute('UPDATE cashout_requests SET status=?,payment_reference=?,admin_note=?,reviewed_by=?,reviewed_at=? WHERE id=?',(status,ref,note,g.user['id'],now(),request_id))
        create_notification(c,row['user_id'],'cashout_decision','Demande de conversion traitée',body,url_for('wallet'),f'cashout-result:{request_id}')
        log_action('cashout_reviewed','cashout',request_id,f'{status}; net_fcfa={row["net_fcfa"]}; ref={ref}')
        c.commit(); flash('Demande de conversion mise à jour. Vérifie réellement le paiement Orange Money avant de confirmer « payé ».','success')
    except sqlite3.Error:
        c.rollback(); flash('Erreur lors du traitement.','danger')
    return redirect(url_for('owner_commerce')+'#retraits')

@app.route('/course-access', methods=['GET','POST'])
@roles_required('learner')
def course_access():
    c=get_db()
    if request.method=='POST':
        try: count=max(1,min(100,int(request.form.get('requested_count',setting_int('default_course_grant_count',3)))))
        except ValueError: abort(400)
        pending=c.execute("SELECT 1 FROM course_access_requests WHERE student_id=? AND status='pending'",(g.user['id'],)).fetchone()
        if pending: flash('Tu as déjà une demande d’accès en attente.','info')
        else:
            cur=c.execute('INSERT INTO course_access_requests(student_id,requested_count,created_at) VALUES(?,?,?)',(g.user['id'],count,now()))
            notify_owner_action(c,f'course-access:{cur.lastrowid}','Bot Campus : demande d’accès reçue',f'{g.user["display_name"]} demande {count} cours de base. La demande est ajoutée aux actions prioritaires.',url_for('admin')+'#owner-action-priority')
            create_notification(c,g.user['id'],'bot_action','Bot Campus : demande enregistrée',f'J’ai enregistré ta demande pour {count} cours. Le propriétaire a été averti et la demande est placée dans les priorités.',url_for('course_access'),f'course-access-submitted:{cur.lastrowid}')
            log_action('course_access_request_created','course_access_request',cur.lastrowid,f'requested={count}; bot notification sent to owner and student'); c.commit(); flash('Demande envoyée. Elle est visible dans les priorités du propriétaire.','success')
        return redirect(url_for('course_access'))
    rows=c.execute('SELECT * FROM course_access_requests WHERE student_id=? ORDER BY id DESC LIMIT 20',(g.user['id'],)).fetchall()
    grants=c.execute("SELECT c.title,c.subject,e.created_at FROM enrollments e JOIN courses c ON c.id=e.course_id WHERE e.user_id=? AND e.source='owner_random_grant' ORDER BY e.created_at DESC",(g.user['id'],)).fetchall()
    return render_template('course_access.html',requests=rows,grants=grants,default_count=setting_int('default_course_grant_count',3))

@app.route('/owner/commerce/course-access/<int:request_id>', methods=['POST'])
@roles_required('owner')
@owner_step_up_required
def review_course_access_request(request_id):
    c=get_db(); decision=request.form.get('decision'); note=request.form.get('note','').strip()[:500]
    try: count=max(1,min(100,int(request.form.get('grant_count',setting_int('default_course_grant_count',3)))))
    except ValueError: abort(400)
    if decision not in ('approve','reject'): abort(400)
    try:
        c.execute('BEGIN IMMEDIATE')
        row=c.execute("SELECT * FROM course_access_requests WHERE id=? AND status='pending'",(request_id,)).fetchone()
        if not row: c.rollback(); flash('Cette demande a déjà été traitée.','warning'); return redirect(url_for('owner_commerce')+'#acces-cours')
        selected=[]
        if decision=='approve':
            available=c.execute("SELECT id FROM courses WHERE status='published' AND teacher_id=? AND COALESCE(is_hidden,0)=0 AND access_type<>'tokens' AND id NOT IN (SELECT course_id FROM permanent_course_listings WHERE active=1) ORDER BY id",(g.user['id'],)).fetchall()
            ids=[r['id'] for r in available]
            if not ids: c.rollback(); flash('Aucun cours de base publié n’est disponible pour une attribution aléatoire.','danger'); return redirect(url_for('owner_commerce')+'#acces-cours')
            actual=min(count,len(ids)); selected=random.sample(ids,actual)
            for cid in selected: c.execute('INSERT OR IGNORE INTO enrollments(user_id,course_id,source,granted_by,created_at) VALUES(?,?,?,?,?)',(row['student_id'],cid,'owner_random_grant',g.user['id'],now()))
            status='approved'; body=f'Le propriétaire a ouvert {len(selected)} cours au hasard dans ton espace.'
        else: status='rejected'; body=note or 'La demande d’accès aux cours de base a été refusée.'
        c.execute('UPDATE course_access_requests SET status=?,reviewed_by=?,reviewed_at=?,granted_course_ids=?,note=? WHERE id=?',(status,g.user['id'],now(),json.dumps(selected),note,request_id))
        create_notification(c,row['student_id'],'bot_action','Bot Campus : demande d’accès traitée',body,url_for('course_access'),f'course-access-result:{request_id}')
        log_action('course_access_request_reviewed','course_access_request',request_id,f'{status}; selected={selected}')
        c.commit(); flash(f'Demande traitée. {len(selected)} accès attribués.' if selected else 'Demande refusée.','success')
    except sqlite3.Error:
        c.rollback(); flash('Erreur de traitement de la demande.','danger')
    return redirect(url_for('owner_commerce')+'#acces-cours')

@app.route('/marketplace')
@commerce_required
def marketplace():
    c=get_db()
    courses=c.execute("SELECT l.*,c.title,c.subject,c.level,c.summary,c.teacher_id,u.display_name AS tutor_name,(SELECT COUNT(*) FROM permanent_course_sales s WHERE s.course_id=l.course_id) AS sales_count FROM permanent_course_listings l JOIN courses c ON c.id=l.course_id JOIN users u ON u.id=l.tutor_id JOIN tutor_profiles p ON p.user_id=u.id JOIN tutor_private_documents d ON d.tutor_id=u.id WHERE l.active=1 AND c.status='published' AND u.status='approved' AND p.status='approved' AND d.status='approved' AND COALESCE(c.is_hidden,0)=0 ORDER BY l.created_at DESC").fetchall()
    offers=c.execute("SELECT o.*,u.display_name AS tutor_name FROM tutor_service_offers o JOIN users u ON u.id=o.tutor_id JOIN tutor_profiles p ON p.user_id=u.id JOIN tutor_private_documents d ON d.tutor_id=u.id WHERE o.active=1 AND u.status='approved' AND u.role='teacher' AND p.status='approved' AND d.status='approved' ORDER BY o.subject,o.price_tokens").fetchall()
    return render_template('marketplace.html',courses=courses,offers=offers)

@app.route('/tutor/offers', methods=['GET','POST'])
@roles_required('teacher')
@commerce_required
def tutor_offers():
    c=get_db()
    if request.method=='POST':
        subject=request.form.get('subject','').strip()[:80]; title=request.form.get('title','').strip()[:120]; desc=request.form.get('description','').strip()[:1000]
        session_mode=request.form.get('session_mode','video').strip()
        if session_mode not in {'video','audio','private_room','video_private_room','audio_private_room'}: abort(400)
        availability_text=request.form.get('availability_text','').strip()[:240]
        try: hours=max(1,min(12,int(request.form.get('duration_hours','3')))); price=max(1,min(100000,int(request.form.get('price_tokens','10'))))
        except ValueError: abort(400)
        profile=c.execute("SELECT status FROM tutor_profiles WHERE user_id=?",(g.user['id'],)).fetchone()
        docs=c.execute("SELECT status FROM tutor_private_documents WHERE tutor_id=?",(g.user['id'],)).fetchone()
        if not profile or profile['status']!='approved' or not docs or docs['status']!='approved':
            flash('Pour proposer des séances commerciales, fais valider ton profil, ton diplôme et ta CNIB par le propriétaire.','warning'); return redirect(url_for('tutor_profile'))
        if not subject or not title: flash('Le titre et la matière sont obligatoires.','danger')
        else:
            cur=c.execute('INSERT INTO tutor_service_offers(tutor_id,subject,title,description,duration_hours,price_tokens,session_mode,availability_text,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)',(g.user['id'],subject,title,desc,hours,price,session_mode,availability_text,now(),now()))
            log_action('tutor_offer_created','tutor_offer',cur.lastrowid,title); c.commit(); flash('Offre de tutorat publiée.','success'); return redirect(url_for('tutor_offers'))
    offers=c.execute('SELECT * FROM tutor_service_offers WHERE tutor_id=? ORDER BY id DESC',(g.user['id'],)).fetchall()
    return render_template('tutor_offers.html',offers=offers)

@app.route('/tutor/offers/<int:offer_id>/toggle', methods=['POST'])
@roles_required('teacher')
@commerce_required
def toggle_tutor_offer(offer_id):
    c=get_db(); row=c.execute('SELECT * FROM tutor_service_offers WHERE id=? AND tutor_id=?',(offer_id,g.user['id'])).fetchone()
    if not row: abort(404)
    c.execute('UPDATE tutor_service_offers SET active=? ,updated_at=? WHERE id=?',(0 if row['active'] else 1,now(),offer_id)); c.commit(); flash('Offre mise à jour.','success'); return redirect(url_for('tutor_offers'))

@app.route('/marketplace/offers/<int:offer_id>/engage', methods=['POST'])
@roles_required('learner')
@commerce_required
def engage_tutor(offer_id):
    c=get_db()
    try:
        required_evaluations=int(request.form.get('required_evaluations','1'))
        required_homeworks=int(request.form.get('required_homeworks','1'))
        required_presence_percent=int(request.form.get('required_presence_percent','30'))
    except ValueError: abort(400)
    additional_criteria=request.form.get('additional_criteria','').strip()[:1500]
    if required_evaluations not in (0,1,2) or required_homeworks not in (0,1,2) or not 0<=required_presence_percent<=100: abort(400)
    try:
        c.execute('BEGIN IMMEDIATE')
        offer=c.execute("SELECT o.*,u.status AS tutor_status,u.role,p.status AS profile_status,d.status AS document_status FROM tutor_service_offers o JOIN users u ON u.id=o.tutor_id JOIN tutor_profiles p ON p.user_id=u.id JOIN tutor_private_documents d ON d.tutor_id=u.id WHERE o.id=? AND o.active=1",(offer_id,)).fetchone()
        if not offer or offer['role']!='teacher' or offer['tutor_status']!='approved' or offer['profile_status']!='approved' or offer['document_status']!='approved': c.rollback(); abort(404)
        if offer['tutor_id']==g.user['id']: c.rollback(); abort(400)
        if True:
            restriction=wallet_restriction(c,g.user['id'])
            if restriction:
                c.rollback(); flash(restriction,'danger'); return redirect(url_for('wallet'))
        debit=c.execute('UPDATE users SET token_balance=token_balance-? WHERE id=? AND token_balance>=?',(offer['price_tokens'],g.user['id'],offer['price_tokens']))
        if debit.rowcount!=1:
            c.rollback(); flash('Solde de jetons insuffisant. Achète des jetons dans ton portefeuille.','warning'); return redirect(url_for('wallet'))
        cur=c.execute('''INSERT INTO tutor_sessions(student_id,tutor_id,offer_id,subject,duration_hours,price_tokens,status,escrow_tokens,session_mode,required_evaluations,required_homeworks,required_presence_percent,additional_criteria,checklist_flow,created_at)
            VALUES(?,?,?,?,?,?,'requested',?,?,?,?,?,?,'modern',?)''',(g.user['id'],offer['tutor_id'],offer_id,offer['subject'],offer['duration_hours'],offer['price_tokens'],offer['price_tokens'],offer['session_mode'] or 'video',required_evaluations,required_homeworks,required_presence_percent,additional_criteria,now()))
        sid=cur.lastrowid
        append_session_journal(c,sid,None,'system','Demande de séance créée',f"Sujet : {offer['subject']} ; durée prévue : {offer['duration_hours']} h ; tarif réservé : {offer['price_tokens']} jetons. Les jetons sont placés en caisse jusqu’à la confirmation conjointe.")
        c.execute('INSERT INTO token_ledger(user_id,amount,reason,reference_type,reference_id,created_at) VALUES(?,?,?,?,?,?)',(g.user['id'],-offer['price_tokens'],'tutor_session_escrow','tutor_session',sid,now()))
        create_notification(c,offer['tutor_id'],'tutor_session_request','Nouvelle demande de tutorat',f'{g.user["display_name"]} demande une session de {offer["duration_hours"]} h en {offer["subject"]}. Accepte ou refuse dans tes sessions.',url_for('tutor_sessions'),f'tutor-session-request:{sid}')
        log_action('tutor_session_requested','tutor_session',sid,f'price_tokens={offer["price_tokens"]}; duration={offer["duration_hours"]}')
        c.commit(); flash('Demande envoyée. Les jetons sont conservés en caisse jusqu’à la confirmation de fin de séance.','success')
    except sqlite3.Error:
        c.rollback(); flash('La session n’a pas pu être créée.','danger')
    return redirect(url_for('tutor_sessions'))

# --- Marketplace des demandes d'élèves : candidatures, choix et paiement sous séquestre ---
TUTOR_SESSION_MODES = {
    'video': 'Appel vidéo en direct',
    'audio': 'Appel audio en direct',
    'private_room': 'Salon privé avec appel audio/vidéo',
    'video_private_room': 'Appel vidéo + salon privé',
    'audio_private_room': 'Appel audio + salon privé',
}

def _tutor_mode_matches(desired, offered):
    if desired in ('', 'any', None): return True
    if desired == 'video': return offered in ('video','video_private_room')
    if desired == 'audio': return offered in ('audio','audio_private_room')
    if desired == 'private_room': return offered in ('private_room','video_private_room','audio_private_room')
    return desired == offered

def _tutor_is_commercially_verified(c, tutor_id):
    return bool(c.execute("""SELECT 1 FROM users u JOIN tutor_profiles p ON p.user_id=u.id
        JOIN tutor_private_documents d ON d.tutor_id=u.id
        WHERE u.id=? AND u.role='teacher' AND u.status='approved'
        AND p.status='approved' AND d.status='approved'""", (tutor_id,)).fetchone())

def _month_offset(iso_date, months=1):
    import calendar
    base=datetime.fromisoformat(str(iso_date)[:10]).date()
    total=base.year*12+(base.month-1)+int(months)
    year=total//12; month=total%12+1
    day=min(base.day,calendar.monthrange(year,month)[1])
    return f'{year:04d}-{month:02d}-{day:02d}'


def _subscription_is_verified_tutor(c, tutor_id):
    return _tutor_is_commercially_verified(c,tutor_id)


@app.route('/tutor-subscriptions', methods=['GET','POST'])
@roles_required('learner','teacher')
@commerce_required
def tutor_subscriptions():
    c=get_db(); role=g.user['role']
    if request.method=='POST':
        if role!='learner': abort(403)
        title=request.form.get('title','').strip()[:140]; subject=request.form.get('subject','').strip()[:80]; level=request.form.get('level','').strip()[:80]
        goals=request.form.get('goals','').strip()[:3000]; mode=request.form.get('desired_mode','video').strip(); days=request.form.get('preferred_days','').strip()[:240]
        preferred_time=request.form.get('preferred_time','').strip()[:240]; timezone_name=request.form.get('timezone','Africa/Ouagadougou').strip()[:80] or 'Africa/Ouagadougou'
        start_date=request.form.get('start_date','').strip(); additional=request.form.get('additional_requirements','').strip()[:2000]
        try:
            sessions_per_week=max(1,min(14,int(request.form.get('sessions_per_week','2'))))
            hours=max(1,min(8,int(request.form.get('hours_per_session','1'))))
            duration_months=max(1,min(12,int(request.form.get('duration_months','1'))))
            budget=max(1,min(1000000,int(request.form.get('max_monthly_budget_tokens','100'))))
            required_evaluations=int(request.form.get('required_evaluations','1'))
            required_homeworks=int(request.form.get('required_homeworks','1'))
            required_presence_percent=int(request.form.get('required_presence_percent','30'))
            parsed_start=datetime.fromisoformat(start_date).date()
        except (ValueError,TypeError): abort(400)
        if mode not in {'any','video','audio','private_room','video_private_room','audio_private_room'}: abort(400)
        if required_evaluations not in (0,1,2) or required_homeworks not in (0,1,2) or not 0<=required_presence_percent<=100: abort(400)
        if not title or len(subject)<2 or len(goals)<20:
            flash('Renseigne le titre, la matière et des objectifs détaillés (20 caractères minimum).','danger'); return redirect(url_for('tutor_subscriptions'))
        current_date=datetime.now(timezone.utc).date()
        if parsed_start < current_date or (parsed_start-current_date).days>365:
            flash('La date de début doit se trouver entre aujourd’hui et les 12 prochains mois.','danger'); return redirect(url_for('tutor_subscriptions'))
        existing=c.execute("SELECT COUNT(*) FROM tutor_subscription_requests WHERE student_id=? AND status IN ('open','negotiating')",(g.user['id'],)).fetchone()[0]
        if existing>=5:
            flash('Tu as déjà cinq propositions de programme ouvertes. Traite-en une avant d’en publier une autre.','warning'); return redirect(url_for('tutor_subscriptions'))
        cur=c.execute('''INSERT INTO tutor_subscription_requests(student_id,title,subject,level,goals,sessions_per_week,hours_per_session,desired_mode,preferred_days,preferred_time,timezone,start_date,duration_months,max_monthly_budget_tokens,additional_requirements,required_evaluations,required_homeworks,required_presence_percent,status,created_at,updated_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'open',?,?)''',(g.user['id'],title,subject,level,goals,sessions_per_week,hours,mode,days,preferred_time,timezone_name,start_date,duration_months,budget,additional,required_evaluations,required_homeworks,required_presence_percent,now(),now()))
        rid=cur.lastrowid
        tutors=c.execute("SELECT u.id FROM users u JOIN tutor_profiles p ON p.user_id=u.id JOIN tutor_private_documents d ON d.tutor_id=u.id WHERE u.role='teacher' AND u.status='approved' AND p.status='approved' AND d.status='approved' ORDER BY p.updated_at DESC LIMIT 100").fetchall()
        for tutor in tutors:
            create_notification(c,tutor['id'],'tutor_subscription_request','Nouveau programme mensuel à négocier',f'{g.user["display_name"]} cherche un programme {subject}, {sessions_per_week} séance(s) par semaine. Budget indicatif : {budget} jetons par mois.',url_for('tutor_subscriptions')+f'#request-{rid}',f'tutor-subscription-request:{rid}:{tutor["id"]}')
        create_notification(c,g.user['id'],'bot_action','Bot Campus : programme publié','Ta proposition de tutorat mensuel est publiée. Les tuteurs peuvent répondre avec une proposition ajustée ; rien ne sera débité avant ton choix.',url_for('tutor_subscriptions')+f'#request-{rid}',f'tutor-subscription-posted:{rid}')
        log_action('tutor_subscription_request_created','tutor_subscription_request',rid,f'subject={subject}; sessions_per_week={sessions_per_week}; duration_months={duration_months}')
        c.commit(); flash('Proposition de programme mensuel publiée. Aucun jeton n’a été débité ; tu choisis la proposition avant tout paiement.','success'); return redirect(url_for('tutor_subscriptions')+f'#request-{rid}')

    # Mark expired monthly cycles for explicit student renewal; nothing auto-charges the wallet.
    today=datetime.now(timezone.utc).date().isoformat()
    due=c.execute("SELECT id,student_id,tutor_id FROM tutor_monthly_subscriptions WHERE status='active' AND period_end<=?",(today,)).fetchall()
    for sub in due:
        c.execute("UPDATE tutor_monthly_subscriptions SET status='renewal_due',updated_at=? WHERE id=? AND status='active'",(now(),sub['id']))
        create_notification(c,sub['student_id'],'tutor_subscription_renewal_due','Renouvellement du tutorat à confirmer','Ton mois de tutorat est terminé. Vérifie le bilan puis renouvelle ou termine le programme.',url_for('tutor_subscriptions')+f'#subscription-{sub["id"]}',f'tutor-subscription-renew:{sub["id"]}:student')
        create_notification(c,sub['tutor_id'],'tutor_subscription_renewal_due','Mois de tutorat terminé','Le cycle mensuel est arrivé à échéance. L’élève doit confirmer la suite du programme.',url_for('tutor_subscriptions')+f'#subscription-{sub["id"]}',f'tutor-subscription-renew:{sub["id"]}:tutor')
    c.commit()
    own_requests=[]; open_requests=[]; my_applications=[]; contracts=[]
    verified=_subscription_is_verified_tutor(c,g.user['id']) if role=='teacher' else False
    if role=='learner':
        own_requests=[dict(r) for r in c.execute("SELECT * FROM tutor_subscription_requests WHERE student_id=? ORDER BY id DESC LIMIT 50",(g.user['id'],)).fetchall()]
        for item in own_requests:
            applications=[]
            for app_row in c.execute("SELECT a.*,u.display_name AS tutor_name,p.headline,COALESCE(rt.avg_rating,0) AS avg_rating,COALESCE(rt.rating_count,0) AS rating_count FROM tutor_subscription_applications a JOIN users u ON u.id=a.tutor_id LEFT JOIN tutor_profiles p ON p.user_id=u.id LEFT JOIN (SELECT tutor_id,AVG(rating) AS avg_rating,COUNT(*) AS rating_count FROM tutor_ratings GROUP BY tutor_id) rt ON rt.tutor_id=a.tutor_id WHERE a.request_id=? ORDER BY CASE a.status WHEN 'pending' THEN 0 WHEN 'selected' THEN 1 ELSE 2 END,a.created_at DESC",(item['id'],)).fetchall():
                app_data=dict(app_row)
                app_data['history']=c.execute("SELECT h.*,u.display_name AS author_name FROM tutor_subscription_negotiation_history h JOIN users u ON u.id=h.author_id WHERE h.application_id=? ORDER BY h.id",(app_data['id'],)).fetchall()
                applications.append(app_data)
            item['applications']=applications
        contracts=c.execute("SELECT s.*,u.display_name AS tutor_name FROM tutor_monthly_subscriptions s JOIN users u ON u.id=s.tutor_id WHERE s.student_id=? ORDER BY s.id DESC LIMIT 50",(g.user['id'],)).fetchall()
    else:
        if verified:
            open_requests=c.execute("SELECT r.*,u.display_name AS student_name, EXISTS(SELECT 1 FROM tutor_subscription_applications a WHERE a.request_id=r.id AND a.tutor_id=?) AS already_applied FROM tutor_subscription_requests r JOIN users u ON u.id=r.student_id WHERE r.status IN ('open','negotiating') AND r.student_id<>? ORDER BY r.created_at DESC LIMIT 100",(g.user['id'],g.user['id'])).fetchall()
        applications=[]
        for app_row in c.execute("SELECT a.*,r.title AS request_title,r.subject,r.student_id,r.status AS request_status,r.max_monthly_budget_tokens,u.display_name AS student_name FROM tutor_subscription_applications a JOIN tutor_subscription_requests r ON r.id=a.request_id JOIN users u ON u.id=r.student_id WHERE a.tutor_id=? ORDER BY a.id DESC LIMIT 100",(g.user['id'],)).fetchall():
            app_data=dict(app_row)
            app_data['history']=c.execute("SELECT h.*,u.display_name AS author_name FROM tutor_subscription_negotiation_history h JOIN users u ON u.id=h.author_id WHERE h.application_id=? ORDER BY h.id",(app_data['id'],)).fetchall()
            applications.append(app_data)
        my_applications=applications
        contracts=c.execute("SELECT s.*,u.display_name AS student_name FROM tutor_monthly_subscriptions s JOIN users u ON u.id=s.student_id WHERE s.tutor_id=? ORDER BY s.id DESC LIMIT 50",(g.user['id'],)).fetchall()
    return render_template('tutor_subscriptions.html',role=role,own_requests=own_requests,open_requests=open_requests,my_applications=my_applications,contracts=contracts,tutor_verified=verified,mode_labels=TUTOR_SESSION_MODES,token_price_fcfa=setting_int('token_price_fcfa',100),today=today)


@app.route('/tutor-subscriptions/requests/<int:request_id>/apply', methods=['POST'])
@roles_required('teacher')
@commerce_required
def tutor_subscription_apply(request_id):
    c=get_db()
    if not _subscription_is_verified_tutor(c,g.user['id']):
        flash('Pour répondre, fais d’abord valider ton profil de tuteur, ton diplôme et ta CNIB.','warning'); return redirect(url_for('tutor_profile'))
    req=c.execute("SELECT * FROM tutor_subscription_requests WHERE id=? AND status IN ('open','negotiating')",(request_id,)).fetchone()
    if not req: abort(404)
    if int(req['student_id'])==int(g.user['id']): abort(403)
    message=request.form.get('message','').strip()[:1800]; days=request.form.get('preferred_days','').strip()[:240]; preferred_time=request.form.get('preferred_time','').strip()[:240]
    timezone_name=request.form.get('timezone','Africa/Ouagadougou').strip()[:80] or 'Africa/Ouagadougou'; start_date=request.form.get('start_date',req['start_date']).strip(); mode=request.form.get('session_mode',('video' if req['desired_mode']=='any' else req['desired_mode'])).strip()
    try:
        sessions_per_week=max(1,min(14,int(request.form.get('sessions_per_week',str(req['sessions_per_week'])))))
        hours=max(1,min(8,int(request.form.get('hours_per_session',str(req['hours_per_session'])))))
        months=max(1,min(12,int(request.form.get('duration_months',str(req['duration_months'])))))
        price=max(1,min(1000000,int(request.form.get('monthly_price_tokens','1'))))
        parsed_start=datetime.fromisoformat(start_date).date()
    except (ValueError,TypeError): abort(400)
    if mode not in TUTOR_SESSION_MODES or len(message)<20:
        flash('Indique un format valide et explique ta proposition en 20 caractères minimum.','danger'); return redirect(url_for('tutor_subscriptions')+f'#request-{request_id}')
    if price > int(req['max_monthly_budget_tokens']):
        flash(f'Le tarif proposé dépasse le budget de l’élève ({req["max_monthly_budget_tokens"]} jetons/mois). Envoie une proposition compatible.','danger'); return redirect(url_for('tutor_subscriptions')+f'#request-{request_id}')
    if parsed_start < datetime.now(timezone.utc).date() or (parsed_start-datetime.now(timezone.utc).date()).days>365:
        flash('La date proposée doit se trouver entre aujourd’hui et les 12 prochains mois.','danger'); return redirect(url_for('tutor_subscriptions')+f'#request-{request_id}')
    try:
        c.execute("INSERT INTO tutor_subscription_applications(request_id,tutor_id,message,sessions_per_week,hours_per_session,session_mode,preferred_days,preferred_time,timezone,start_date,duration_months,monthly_price_tokens,status,last_proposer_role,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'pending','teacher',?,?) ON CONFLICT(request_id,tutor_id) DO UPDATE SET message=excluded.message,sessions_per_week=excluded.sessions_per_week,hours_per_session=excluded.hours_per_session,session_mode=excluded.session_mode,preferred_days=excluded.preferred_days,preferred_time=excluded.preferred_time,timezone=excluded.timezone,start_date=excluded.start_date,duration_months=excluded.duration_months,monthly_price_tokens=excluded.monthly_price_tokens,status='pending',last_proposer_role='teacher',updated_at=excluded.updated_at",
          (request_id,g.user['id'],message,sessions_per_week,hours,mode,days,preferred_time,timezone_name,start_date,months,price,now(),now()))
    except sqlite3.Error:
        c.rollback(); flash('Impossible d’enregistrer la négociation. Réessaie.','danger'); return redirect(url_for('tutor_subscriptions')+f'#request-{request_id}')
    application=c.execute("SELECT id FROM tutor_subscription_applications WHERE request_id=? AND tutor_id=?",(request_id,g.user['id'])).fetchone(); app_id=application['id']
    terms_json=json.dumps({'sessions_per_week':sessions_per_week,'hours_per_session':hours,'session_mode':mode,'preferred_days':days,'preferred_time':preferred_time,'timezone':timezone_name,'start_date':start_date,'duration_months':months,'monthly_price_tokens':price},ensure_ascii=False)
    c.execute('INSERT INTO tutor_subscription_negotiation_history(application_id,author_id,author_role,message,terms_json,created_at) VALUES(?,?,?,?,?,?)',(app_id,g.user['id'],'teacher',message,terms_json,now()))
    c.execute("UPDATE tutor_subscription_requests SET status='negotiating',updated_at=? WHERE id=? AND status IN ('open','negotiating')",(now(),request_id))
    create_notification(c,req['student_id'],'tutor_subscription_application','Nouvelle proposition pour ton abonnement',f'{g.user["display_name"]} propose {price} jetons par mois, {sessions_per_week} séance(s)/semaine pendant {months} mois. Compare les paramètres et accepte ou poursuis la négociation.',url_for('tutor_subscriptions')+f'#request-{request_id}',f'tutor-subscription-app:{app_id}')
    log_action('tutor_subscription_application_created','tutor_subscription_application',app_id,f'request={request_id}; price={price}; sessions_per_week={sessions_per_week}')
    c.commit(); flash('Proposition mensuelle envoyée. L’élève peut l’accepter ou poursuivre la négociation.','success'); return redirect(url_for('tutor_subscriptions')+f'#request-{request_id}')


@app.route('/tutor-subscriptions/applications/<int:application_id>/counter', methods=['POST'])
@roles_required('learner')
@commerce_required
def tutor_subscription_counter(application_id):
    c=get_db()
    approw=c.execute("SELECT a.*,r.student_id,r.status AS request_status,r.max_monthly_budget_tokens FROM tutor_subscription_applications a JOIN tutor_subscription_requests r ON r.id=a.request_id WHERE a.id=?",(application_id,)).fetchone()
    if not approw or int(approw['student_id'])!=int(g.user['id']): abort(404)
    if approw['request_status'] not in ('open','negotiating') or approw['status']!='pending' or approw['last_proposer_role']!='teacher':
        flash('Tu peux répondre lorsque le tuteur a envoyé sa dernière proposition.','warning'); return redirect(url_for('tutor_subscriptions')+f'#request-{approw["request_id"]}')
    message=request.form.get('message','').strip()[:1800]
    days=request.form.get('preferred_days','').strip()[:240]; preferred_time=request.form.get('preferred_time','').strip()[:240]
    timezone_name=request.form.get('timezone','Africa/Ouagadougou').strip()[:80] or 'Africa/Ouagadougou'; mode=request.form.get('session_mode','video').strip(); start_date=request.form.get('start_date','').strip()
    try:
        sessions_per_week=max(1,min(14,int(request.form.get('sessions_per_week','2')))); hours=max(1,min(8,int(request.form.get('hours_per_session','1')))); months=max(1,min(12,int(request.form.get('duration_months','1')))); price=max(1,min(1000000,int(request.form.get('monthly_price_tokens','1')))); parsed_start=datetime.fromisoformat(start_date).date()
    except (ValueError,TypeError): abort(400)
    if len(message)<10 or mode not in TUTOR_SESSION_MODES or price>int(approw['max_monthly_budget_tokens']):
        flash('Vérifie le message, le format et le budget maximal.','danger'); return redirect(url_for('tutor_subscriptions')+f'#request-{approw["request_id"]}')
    today=datetime.now(timezone.utc).date()
    if parsed_start<today or (parsed_start-today).days>365:
        flash('La date de début doit être entre aujourd’hui et les 12 prochains mois.','danger'); return redirect(url_for('tutor_subscriptions')+f'#request-{approw["request_id"]}')
    terms={'sessions_per_week':sessions_per_week,'hours_per_session':hours,'session_mode':mode,'preferred_days':days,'preferred_time':preferred_time,'timezone':timezone_name,'start_date':start_date,'duration_months':months,'monthly_price_tokens':price}
    try:
        c.execute("UPDATE tutor_subscription_applications SET message=?,sessions_per_week=?,hours_per_session=?,session_mode=?,preferred_days=?,preferred_time=?,timezone=?,start_date=?,duration_months=?,monthly_price_tokens=?,last_proposer_role='learner',updated_at=? WHERE id=? AND last_proposer_role='teacher'",(message,sessions_per_week,hours,mode,days,preferred_time,timezone_name,start_date,months,price,now(),application_id))
        c.execute('INSERT INTO tutor_subscription_negotiation_history(application_id,author_id,author_role,message,terms_json,created_at) VALUES(?,?,?,?,?,?)',(application_id,g.user['id'],'learner',message,json.dumps(terms,ensure_ascii=False),now()))
        c.execute("UPDATE tutor_subscription_requests SET status='negotiating',updated_at=? WHERE id=?",(now(),approw['request_id']))
        create_notification(c,approw['tutor_id'],'tutor_subscription_counter','Contre-proposition de l’élève',f'L’élève a proposé {price} jetons/mois, {sessions_per_week} séance(s) par semaine. Tu peux accepter ses paramètres ou envoyer une nouvelle proposition.',url_for('tutor_subscriptions')+f'#application-{application_id}',f'tutor-subscription-counter:{application_id}:{now()}')
        c.commit(); flash('Contre-proposition envoyée. Le tuteur doit répondre avant que tu puisses l’accepter.','success')
    except sqlite3.Error:
        c.rollback(); flash('Impossible d’envoyer la contre-proposition.','danger')
    return redirect(url_for('tutor_subscriptions')+f'#request-{approw["request_id"]}')


@app.route('/tutor-subscriptions/applications/<int:application_id>/accept-counter', methods=['POST'])
@roles_required('teacher')
@commerce_required
def tutor_subscription_accept_counter(application_id):
    c=get_db()
    approw=c.execute("SELECT a.*,r.student_id,r.status AS request_status FROM tutor_subscription_applications a JOIN tutor_subscription_requests r ON r.id=a.request_id WHERE a.id=? AND a.tutor_id=?",(application_id,g.user['id'])).fetchone()
    if not approw: abort(404)
    if approw['request_status'] not in ('open','negotiating') or approw['status']!='pending' or approw['last_proposer_role']!='learner':
        flash('Il n’y a pas de contre-proposition élève à accepter.','warning'); return redirect(url_for('tutor_subscriptions')+f'#application-{application_id}')
    message='Le tuteur accepte les paramètres proposés par l’élève. L’élève peut maintenant accepter le programme.'
    terms={k:approw[k] for k in ('sessions_per_week','hours_per_session','session_mode','preferred_days','preferred_time','timezone','start_date','duration_months','monthly_price_tokens')}
    c.execute("UPDATE tutor_subscription_applications SET last_proposer_role='teacher',message=?,updated_at=? WHERE id=? AND last_proposer_role='learner'",(message,now(),application_id))
    c.execute('INSERT INTO tutor_subscription_negotiation_history(application_id,author_id,author_role,message,terms_json,created_at) VALUES(?,?,?,?,?,?)',(application_id,g.user['id'],'teacher',message,json.dumps(terms,ensure_ascii=False),now()))
    create_notification(c,approw['student_id'],'tutor_subscription_counter_accepted','Le tuteur accepte ta contre-proposition','Le tuteur accepte tes derniers paramètres. Tu peux désormais accepter le programme ou continuer à négocier.',url_for('tutor_subscriptions')+f'#request-{approw["request_id"]}',f'tutor-subscription-counter-accepted:{application_id}:{now()}')
    c.commit(); flash('Contre-proposition acceptée par le tuteur. L’élève peut maintenant démarrer le programme.','success')
    return redirect(url_for('tutor_subscriptions')+f'#application-{application_id}')


@app.route('/tutor-subscriptions/requests/<int:request_id>/cancel', methods=['POST'])
@roles_required('learner')
@commerce_required
def tutor_subscription_request_cancel(request_id):
    c=get_db(); req=c.execute("SELECT * FROM tutor_subscription_requests WHERE id=? AND student_id=? AND status IN ('open','negotiating')",(request_id,g.user['id'])).fetchone()
    if not req: abort(404)
    c.execute("UPDATE tutor_subscription_requests SET status='cancelled',updated_at=? WHERE id=?",(now(),request_id))
    c.execute("UPDATE tutor_subscription_applications SET status='withdrawn',updated_at=? WHERE request_id=? AND status='pending'",(now(),request_id))
    c.commit(); flash('Annonce annulée. Aucune somme n’a été débitée, car aucun programme n’avait été accepté.','info')
    return redirect(url_for('tutor_subscriptions')+f'#request-{request_id}')


@app.route('/tutor-subscriptions/applications/<int:application_id>/choose', methods=['POST'])
@roles_required('learner')
@commerce_required
def tutor_subscription_choose(application_id):
    c=get_db()
    try:
        c.execute('BEGIN IMMEDIATE')
        approw=c.execute("SELECT a.*,r.student_id,r.id AS request_id,r.subject,r.level,r.goals,r.status AS request_status,r.required_evaluations,r.required_homeworks,r.required_presence_percent,u.status AS tutor_account_status FROM tutor_subscription_applications a JOIN tutor_subscription_requests r ON r.id=a.request_id JOIN users u ON u.id=a.tutor_id WHERE a.id=?",(application_id,)).fetchone()
        if not approw or int(approw['student_id'])!=int(g.user['id']): c.rollback(); abort(404)
        if approw['request_status'] not in ('open','negotiating') or approw['status']!='pending' or approw['last_proposer_role']!='teacher': c.rollback(); flash('Le tuteur doit encore répondre à ta dernière contre-proposition avant que tu puisses accepter.','warning'); return redirect(url_for('tutor_subscriptions'))
        start_date=approw['start_date']; period_end=_month_offset(start_date,1); term_end=_month_offset(start_date,int(approw['duration_months'])); price=int(approw['monthly_price_tokens'])
        budget=c.execute('SELECT max_monthly_budget_tokens FROM tutor_subscription_requests WHERE id=?',(approw['request_id'],)).fetchone()['max_monthly_budget_tokens']
        if price>int(budget): c.rollback(); flash('La proposition dépasse le budget maximal défini dans ton annonce.','danger'); return redirect(url_for('tutor_subscriptions'))
        balance=c.execute('SELECT token_balance FROM users WHERE id=?',(g.user['id'],)).fetchone()['token_balance']
        if int(balance)<price: c.rollback(); flash(f'Le premier mois coûte {price} jetons. Recharge ton portefeuille avant d’accepter.','warning'); return redirect(url_for('wallet'))
        if True:
            restriction=wallet_restriction(c,g.user['id'])
            if restriction:
                c.rollback(); flash(restriction,'danger'); return redirect(url_for('wallet'))
        debit=c.execute('UPDATE users SET token_balance=token_balance-? WHERE id=? AND token_balance>=?',(price,g.user['id'],price))
        if debit.rowcount!=1: c.rollback(); flash('Le solde vient de changer. Recharge la page puis réessaie.','warning'); return redirect(url_for('wallet'))
        c.execute("INSERT INTO token_ledger(user_id,amount,reason,reference_type,reference_id,created_at) VALUES(?,?,?,?,?,?)",(g.user['id'],-price,'tutor_monthly_subscription_escrow','tutor_subscription_request',approw['request_id'],now()))
        cur=c.execute("INSERT INTO tutor_monthly_subscriptions(request_id,application_id,student_id,tutor_id,subject,level,goals,sessions_per_week,hours_per_session,session_mode,preferred_days,preferred_time,timezone,start_date,duration_months,monthly_price_tokens,monthly_escrow_tokens,period_start,period_end,term_end_date,required_evaluations,required_homeworks,required_presence_percent,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'active',?,?)",(approw['request_id'],application_id,g.user['id'],approw['tutor_id'],approw['subject'],approw['level'],approw['goals'],approw['sessions_per_week'],approw['hours_per_session'],approw['session_mode'],approw['preferred_days'],approw['preferred_time'],approw['timezone'],start_date,approw['duration_months'],price,price,start_date,period_end,term_end,approw['required_evaluations'],approw['required_homeworks'],approw['required_presence_percent'],now(),now()))
        sub_id=cur.lastrowid
        c.execute("UPDATE tutor_subscription_requests SET status='accepted',selected_application_id=?,subscription_id=?,updated_at=? WHERE id=?",(application_id,sub_id,now(),approw['request_id']))
        c.execute("UPDATE tutor_subscription_applications SET status=CASE WHEN id=? THEN 'selected' ELSE 'rejected' END,updated_at=? WHERE request_id=?",(application_id,now(),approw['request_id']))
        accepted_terms={k:approw[k] for k in ('sessions_per_week','hours_per_session','session_mode','preferred_days','preferred_time','timezone','start_date','duration_months','monthly_price_tokens')}
        c.execute('INSERT INTO tutor_subscription_negotiation_history(application_id,author_id,author_role,message,terms_json,created_at) VALUES(?,?,?,?,?,?)',(application_id,g.user['id'],'learner','L’élève accepte cette proposition ; le programme mensuel est activé et le premier mois mis en caisse.',json.dumps(accepted_terms,ensure_ascii=False),now()))
        create_notification(c,approw['tutor_id'],'tutor_subscription_started','Programme mensuel accepté',f'L’élève a accepté ta proposition de {price} jetons/mois. Le premier mois est placé en caisse. Le paiement des séances reste soumis aux confirmations et à la décision du propriétaire.',url_for('tutor_subscriptions')+f'#subscription-{sub_id}',f'tutor-subscription-started:{sub_id}:tutor')
        create_notification(c,g.user['id'],'tutor_subscription_started','Programme mensuel activé',f'Le premier mois ({price} jetons) est réservé en caisse. Tu peux planifier les séances prévues au contrat.',url_for('tutor_subscriptions')+f'#subscription-{sub_id}',f'tutor-subscription-started:{sub_id}:student')
        log_action('tutor_monthly_subscription_accepted','tutor_monthly_subscription',sub_id,f'request={approw["request_id"]}; tutor={approw["tutor_id"]}; monthly_tokens={price}')
        c.commit(); flash('Programme mensuel accepté. Le premier mois est placé en caisse et les séances peuvent être planifiées.','success')
    except sqlite3.Error:
        c.rollback(); flash('Impossible de démarrer le programme. Vérifie le solde et réessaie.','danger')
    return redirect(url_for('tutor_subscriptions'))


@app.route('/tutor-subscriptions/<int:subscription_id>/sessions', methods=['POST'])
@roles_required('learner')
@commerce_required
def tutor_subscription_book_session(subscription_id):
    c=get_db()
    try:
        c.execute('BEGIN IMMEDIATE')
        sub=c.execute("SELECT * FROM tutor_monthly_subscriptions WHERE id=? AND student_id=? AND status='active'",(subscription_id,g.user['id'])).fetchone()
        if not sub: c.rollback(); abort(404)
        scheduled_raw=request.form.get('scheduled_start_at','').strip()
        try:
            scheduled=datetime.fromisoformat(scheduled_raw)
            if scheduled.tzinfo is None: scheduled=scheduled.replace(tzinfo=timezone.utc)
            scheduled=scheduled.astimezone(timezone.utc)
        except ValueError: c.rollback(); flash('Choisis une date et une heure valides.','danger'); return redirect(url_for('tutor_subscriptions')+f'#subscription-{subscription_id}')
        period_start=datetime.fromisoformat(str(sub['period_start'])[:10]).date(); period_end=datetime.fromisoformat(str(sub['period_end'])[:10]).date(); term_end=datetime.fromisoformat(str(sub['term_end_date'])[:10]).date()
        if scheduled.date()<period_start or scheduled.date()>=period_end or scheduled.date()>term_end:
            c.rollback(); flash('La séance doit se dérouler dans la période du programme.','danger'); return redirect(url_for('tutor_subscriptions')+f'#subscription-{subscription_id}')
        per_session=max(1,int(sub['monthly_price_tokens'])//max(1,int(sub['sessions_per_week'])*4))
        booked=c.execute("SELECT COUNT(*) FROM tutor_sessions WHERE subscription_id=? AND scheduled_start_at>=? AND scheduled_start_at<? AND status NOT IN ('cancelled','refunded')",(subscription_id,str(sub['period_start']),str(sub['period_end']))).fetchone()[0]
        if int(booked)>=int(sub['sessions_per_week'])*4: c.rollback(); flash('Le nombre de séances prévu pour ce mois est déjà réservé.','warning'); return redirect(url_for('tutor_subscriptions')+f'#subscription-{subscription_id}')
        if int(sub['monthly_escrow_tokens'])<per_session: c.rollback(); flash('La caisse mensuelle ne dispose plus de suffisamment de jetons. Renouvelle ou contacte le propriétaire.','warning'); return redirect(url_for('tutor_subscriptions')+f'#subscription-{subscription_id}')
        dec=c.execute('UPDATE tutor_monthly_subscriptions SET monthly_escrow_tokens=monthly_escrow_tokens-?,updated_at=? WHERE id=? AND monthly_escrow_tokens>=?',(per_session,now(),subscription_id,per_session))
        if dec.rowcount!=1: c.rollback(); flash('Le solde du programme a changé. Réessaie.','warning'); return redirect(url_for('tutor_subscriptions')+f'#subscription-{subscription_id}')
        cur=c.execute("INSERT INTO tutor_sessions(student_id,tutor_id,offer_id,subject,duration_hours,price_tokens,status,escrow_tokens,session_mode,subscription_id,scheduled_start_at,required_evaluations,required_homeworks,required_presence_percent,checklist_flow,created_at) VALUES(?,?,NULL,?,?,?,'requested',?,?,?,?,?,?,?,'modern',?)",(sub['student_id'],sub['tutor_id'],sub['subject'],sub['hours_per_session'],per_session,per_session,sub['session_mode'],subscription_id,scheduled.isoformat(timespec='seconds'),sub['required_evaluations'],sub['required_homeworks'],sub['required_presence_percent'],now()))
        sid=cur.lastrowid
        create_notification(c,sub['tutor_id'],'tutor_subscription_session_booked','Nouvelle séance du programme mensuel',f'Une séance de {sub["subject"]} est réservée le {scheduled.isoformat(timespec="minutes")}. Accepte, prépare le mini-cours, {int(sub["required_evaluations"] or 0)} évaluation(s) et {int(sub["required_homeworks"] or 0)} devoir(s), puis lance-la à l’heure prévue.',url_for('tutor_sessions')+f'#session-{sid}',f'tutor-subscription-booked:{sid}')
        create_notification(c,sub['student_id'],'tutor_subscription_session_booked','Séance réservée',f'Ta séance est réservée le {scheduled.isoformat(timespec="minutes")}. Le tuteur doit l’accepter avant de la démarrer.',url_for('tutor_sessions')+f'#session-{sid}',f'tutor-subscription-booked-student:{sid}')
        append_session_journal(c,sid,None,'system','Séance réservée via abonnement mensuel',f'Programme #{subscription_id}; coût alloué depuis la caisse mensuelle : {per_session} jetons.')
        log_action('tutor_subscription_session_booked','tutor_session',sid,f'subscription={subscription_id}; tokens={per_session}')
        c.commit(); flash('Séance réservée sur le solde du programme mensuel. Le tuteur doit l’accepter.','success')
    except sqlite3.Error:
        c.rollback(); flash('Impossible de réserver cette séance. Réessaie.','danger')
    return redirect(url_for('tutor_subscriptions')+f'#subscription-{subscription_id}')


@app.route('/tutor-subscriptions/<int:subscription_id>/renew', methods=['POST'])
@roles_required('learner')
@commerce_required
def tutor_subscription_renew(subscription_id):
    c=get_db()
    try:
        c.execute('BEGIN IMMEDIATE')
        sub=c.execute("SELECT * FROM tutor_monthly_subscriptions WHERE id=? AND student_id=? AND status='renewal_due'",(subscription_id,g.user['id'])).fetchone()
        if not sub: c.rollback(); flash('Ce programme n’est pas en attente de renouvellement.','warning'); return redirect(url_for('tutor_subscriptions'))
        period_start=str(sub['period_end'])[:10]
        if period_start>=str(sub['term_end_date'])[:10]:
            unused=int(sub['monthly_escrow_tokens'] or 0)
            if unused:
                c.execute('UPDATE users SET token_balance=token_balance+? WHERE id=?',(unused,g.user['id']))
                c.execute("INSERT INTO token_ledger(user_id,amount,reason,reference_type,reference_id,created_at) VALUES(?,?,?,?,?,?)",(g.user['id'],unused,'tutor_subscription_term_end_refund','tutor_monthly_subscription',subscription_id,now()))
            c.execute("UPDATE tutor_monthly_subscriptions SET monthly_escrow_tokens=0,status='completed',updated_at=? WHERE id=?",(now(),subscription_id)); c.commit(); flash('La durée convenue du programme est terminée. Le solde mensuel non utilisé a été restitué.','info'); return redirect(url_for('tutor_subscriptions'))
        balance=c.execute('SELECT token_balance FROM users WHERE id=?',(g.user['id'],)).fetchone()['token_balance']; price=int(sub['monthly_price_tokens'])
        if int(balance)<price: c.rollback(); flash(f'Il faut {price} jetons pour réserver le mois suivant.','warning'); return redirect(url_for('wallet'))
        unused=int(sub['monthly_escrow_tokens'] or 0)
        if unused:
            c.execute('UPDATE users SET token_balance=token_balance+? WHERE id=?',(unused,g.user['id']))
            c.execute("INSERT INTO token_ledger(user_id,amount,reason,reference_type,reference_id,created_at) VALUES(?,?,?,?,?,?)",(g.user['id'],unused,'tutor_subscription_unused_refund','tutor_monthly_subscription',subscription_id,now()))
        if price>0:
            restriction=wallet_restriction(c,g.user['id'])
            if restriction:
                c.rollback(); flash(restriction,'danger'); return redirect(url_for('wallet'))
        c.execute('UPDATE users SET token_balance=token_balance-? WHERE id=?',(price,g.user['id']))
        c.execute("INSERT INTO token_ledger(user_id,amount,reason,reference_type,reference_id,created_at) VALUES(?,?,?,?,?,?)",(g.user['id'],-price,'tutor_monthly_subscription_renewal','tutor_monthly_subscription',subscription_id,now()))
        period_end=_month_offset(period_start,1)
        c.execute("UPDATE tutor_monthly_subscriptions SET monthly_escrow_tokens=?,period_start=?,period_end=?,status='active',updated_at=? WHERE id=?",(price,period_start,period_end,now(),subscription_id))
        for uid in (sub['student_id'],sub['tutor_id']): create_notification(c,uid,'tutor_subscription_renewed','Programme mensuel renouvelé',f'Le nouveau cycle du programme #{subscription_id} va du {period_start} au {period_end}.',url_for('tutor_subscriptions')+f'#subscription-{subscription_id}',f'tutor-subscription-renewed:{subscription_id}:{period_start}:{uid}')
        c.commit(); flash('Programme renouvelé pour un mois. Le solde non utilisé de l’ancien cycle a été rendu à ton portefeuille.','success')
    except sqlite3.Error:
        c.rollback(); flash('Le renouvellement n’a pas pu être effectué.','danger')
    return redirect(url_for('tutor_subscriptions')+f'#subscription-{subscription_id}')


@app.route('/tutor-subscriptions/<int:subscription_id>/cancel', methods=['POST'])
@roles_required('learner')
@commerce_required
def tutor_subscription_cancel(subscription_id):
    c=get_db()
    try:
        c.execute('BEGIN IMMEDIATE')
        sub=c.execute("SELECT * FROM tutor_monthly_subscriptions WHERE id=? AND student_id=? AND status IN ('active','renewal_due')",(subscription_id,g.user['id'])).fetchone()
        if not sub: c.rollback(); abort(404)
        open_sessions=c.execute("SELECT COUNT(*) FROM tutor_sessions WHERE subscription_id=? AND status IN ('requested','in_progress','awaiting_confirmation','disputed')",(subscription_id,)).fetchone()[0]
        if open_sessions: c.rollback(); flash('Termine ou règle les séances en cours avant d’annuler le programme.','warning'); return redirect(url_for('tutor_subscriptions')+f'#subscription-{subscription_id}')
        unused=int(sub['monthly_escrow_tokens'] or 0)
        if unused:
            c.execute('UPDATE users SET token_balance=token_balance+? WHERE id=?',(unused,g.user['id']))
            c.execute("INSERT INTO token_ledger(user_id,amount,reason,reference_type,reference_id,created_at) VALUES(?,?,?,?,?,?)",(g.user['id'],unused,'tutor_subscription_cancel_refund','tutor_monthly_subscription',subscription_id,now()))
        c.execute("UPDATE tutor_monthly_subscriptions SET monthly_escrow_tokens=0,status='cancelled',cancelled_at=?,updated_at=? WHERE id=?",(now(),now(),subscription_id))
        c.execute("UPDATE tutor_subscription_requests SET status='cancelled',updated_at=? WHERE id=?",(now(),sub['request_id']))
        create_notification(c,sub['tutor_id'],'tutor_subscription_cancelled','Programme mensuel annulé',f'L’élève a annulé le programme #{subscription_id}.',url_for('tutor_subscriptions'),f'tutor-subscription-cancelled:{subscription_id}:tutor')
        c.commit(); flash('Programme annulé. Le solde mensuel non utilisé a été restitué.','success')
    except sqlite3.Error:
        c.rollback(); flash('Impossible d’annuler le programme.','danger')
    return redirect(url_for('tutor_subscriptions')+f'#subscription-{subscription_id}')


@app.route('/api/tutor-sessions/<int:session_id>/presence', methods=['POST'])
@roles_required('learner','teacher')
def tutor_session_presence_api(session_id):
    c=get_db(); row=c.execute("SELECT * FROM tutor_sessions WHERE id=? AND (student_id=? OR tutor_id=?)",(session_id,g.user['id'],g.user['id'])).fetchone()
    if not row: abort(404)
    row=refresh_session_lifecycle(c,session_id)
    if not row or row['status']!='in_progress' or row['pedagogical_stage']!='live' or row['student_end_at' if int(g.user['id'])==int(row['student_id']) else 'tutor_end_at']:
        c.commit(); return jsonify({'ok':True,'active':False})
    data=request.get_json(silent=True) or {}
    page=str(data.get('page',''))[:160]; visible=1 if data.get('visible') is True and page.startswith('/tutor-sessions') else 0
    stamp=datetime.now(timezone.utc); stamp_text=stamp.isoformat(timespec='seconds')
    prev=c.execute('SELECT * FROM tutor_session_presence WHERE session_id=? AND user_id=?',(session_id,g.user['id'])).fetchone()
    visible_seconds=int(prev['visible_seconds'] or 0) if prev else 0; hidden_seconds=int(prev['hidden_seconds'] or 0) if prev else 0
    count=int(prev['heartbeat_count'] or 0)+1 if prev else 1; first_seen=prev['first_seen_at'] if prev else stamp_text
    if prev:
        last=_utc_dt(prev['last_seen_at']); elapsed=(stamp-last).total_seconds() if last else 0
        if 0<=elapsed<=35:
            if int(prev['last_visible'] or 0) and str(prev['last_page'] or '').startswith('/tutor-sessions'): visible_seconds+=int(elapsed)
            else: hidden_seconds+=int(elapsed)
        c.execute('UPDATE tutor_session_presence SET last_seen_at=?,last_page=?,last_visible=?,heartbeat_count=?,visible_seconds=?,hidden_seconds=? WHERE session_id=? AND user_id=?',(stamp_text,page,visible,count,visible_seconds,hidden_seconds,session_id,g.user['id']))
    else:
        c.execute('INSERT INTO tutor_session_presence(session_id,user_id,first_seen_at,last_seen_at,last_page,last_visible,heartbeat_count,visible_seconds,hidden_seconds) VALUES(?,?,?,?,?,?,?,?,?)',(session_id,g.user['id'],first_seen,stamp_text,page,visible,count,0,0))
    c.commit(); return jsonify({'ok':True,'active':True,'visible':bool(visible),'page':'session' if visible else 'elsewhere_or_hidden'})


@app.route('/tutor-market/requests', methods=['GET','POST'])
@roles_required('learner','teacher')
@commerce_required
def tutor_market_requests():
    c=get_db(); role=g.user['role']
    if request.method=='POST':
        if role!='learner': abort(403)
        title=request.form.get('title','').strip()[:140]
        subject=request.form.get('subject','').strip()[:80]
        level=request.form.get('level','').strip()[:80]
        description=request.form.get('description','').strip()[:3000]
        desired_mode=request.form.get('desired_mode','any').strip()
        preferred_time=request.form.get('preferred_time','').strip()[:240]
        try:
            duration_hours=max(1,min(12,int(request.form.get('duration_hours','1'))))
            budget=max(1,min(100000,int(request.form.get('max_budget_tokens','10'))))
            required_evaluations=int(request.form.get('required_evaluations','1'))
            required_homeworks=int(request.form.get('required_homeworks','1'))
            required_presence_percent=int(request.form.get('required_presence_percent','30'))
        except ValueError: abort(400)
        additional_criteria=request.form.get('additional_criteria','').strip()[:1500]
        if required_evaluations not in (0,1,2) or required_homeworks not in (0,1,2) or not 0<=required_presence_percent<=100: abort(400)
        if desired_mode not in {'any','video','audio','private_room','video_private_room','audio_private_room'}: abort(400)
        if len(title)<4 or len(subject)<2 or len(description)<20:
            flash('Indique un titre, une matière et une description suffisamment précise (20 caractères minimum).','danger')
            return redirect(url_for('tutor_market_requests'))
        open_count=c.execute("SELECT COUNT(*) FROM student_tutor_requests WHERE student_id=? AND status='open'",(g.user['id'],)).fetchone()[0]
        if open_count>=8:
            flash('Tu as déjà huit demandes ouvertes. Ferme une demande ancienne avant d’en publier une nouvelle.','warning')
            return redirect(url_for('tutor_market_requests'))
        cur=c.execute('''INSERT INTO student_tutor_requests(student_id,title,subject,level,description,desired_mode,duration_hours,max_budget_tokens,preferred_time,required_evaluations,required_homeworks,required_presence_percent,additional_criteria,status,created_at,updated_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,'open',?,?)''',(g.user['id'],title,subject,level,description,desired_mode,duration_hours,budget,preferred_time,required_evaluations,required_homeworks,required_presence_percent,additional_criteria,now(),now()))
        request_id=cur.lastrowid
        tutors=c.execute("""SELECT u.id FROM users u JOIN tutor_profiles p ON p.user_id=u.id
            JOIN tutor_private_documents d ON d.tutor_id=u.id WHERE u.role='teacher' AND u.status='approved'
            AND p.status='approved' AND d.status='approved' ORDER BY p.updated_at DESC LIMIT 100""").fetchall()
        for tutor in tutors:
            create_notification(c,tutor['id'],'tutor_request_open','Nouvelle demande d’accompagnement',f'{g.user["display_name"]} recherche un tuteur en {subject}. Budget maximal : {budget} jetons.',url_for('tutor_market_requests'),f'tutor-request-open:{request_id}:{tutor["id"]}')
        create_notification(c,g.user['id'],'bot_action','Bot Campus : demande publiée','Ta demande est visible par les tuteurs vérifiés. Tu pourras comparer leurs propositions avant de choisir.',url_for('tutor_market_requests'),f'tutor-request-published:{request_id}')
        log_action('student_tutor_request_created','student_tutor_request',request_id,f'subject={subject}; desired_mode={desired_mode}; budget={budget}')
        c.commit(); flash('Demande publiée. Les tuteurs pourront proposer un prix et un créneau.','success')
        return redirect(url_for('tutor_market_requests')+f'#request-{request_id}')

    own_requests=[]; open_requests=[]; my_applications=[]
    tutor_verified=_tutor_is_commercially_verified(c,g.user['id']) if role=='teacher' else False
    if role=='learner':
        rows=c.execute('''SELECT r.*,u.display_name AS chosen_tutor_name
            FROM student_tutor_requests r LEFT JOIN tutor_request_applications a ON a.id=r.selected_application_id
            LEFT JOIN users u ON u.id=a.tutor_id WHERE r.student_id=? ORDER BY r.id DESC LIMIT 50''',(g.user['id'],)).fetchall()
        for row in rows:
            item=dict(row)
            item['applications']=c.execute('''SELECT a.*,u.display_name AS tutor_name,p.headline,p.subjects,
                COALESCE(rt.avg_rating,0) AS avg_rating,COALESCE(rt.rating_count,0) AS rating_count
                FROM tutor_request_applications a JOIN users u ON u.id=a.tutor_id
                LEFT JOIN tutor_profiles p ON p.user_id=u.id
                LEFT JOIN (SELECT tutor_id,AVG(rating) AS avg_rating,COUNT(*) AS rating_count FROM tutor_ratings GROUP BY tutor_id) rt ON rt.tutor_id=a.tutor_id
                WHERE a.request_id=? ORDER BY CASE a.status WHEN 'pending' THEN 0 WHEN 'selected' THEN 1 ELSE 2 END,a.created_at DESC''',(row['id'],)).fetchall()
            own_requests.append(item)
    else:
        # Detailed student requests are only visible to commercially verified tutors.
        # Unverified teacher accounts can see their own past applications but cannot
        # browse individual student needs before their identity documents are approved.
        if tutor_verified:
            open_requests=c.execute('''SELECT r.*,u.display_name AS student_name, u.username AS student_username,
                EXISTS(SELECT 1 FROM tutor_request_applications a WHERE a.request_id=r.id AND a.tutor_id=?) AS already_applied
                FROM student_tutor_requests r JOIN users u ON u.id=r.student_id
                WHERE r.status='open' AND r.student_id<>? ORDER BY r.created_at DESC LIMIT 100''',(g.user['id'],g.user['id'])).fetchall()
        my_applications=c.execute('''SELECT a.*,r.title AS request_title,r.subject,r.student_id AS student_id,r.status AS request_status,r.max_budget_tokens,u.display_name AS student_name
            FROM tutor_request_applications a JOIN student_tutor_requests r ON r.id=a.request_id JOIN users u ON u.id=r.student_id
            WHERE a.tutor_id=? ORDER BY a.id DESC LIMIT 100''',(g.user['id'],)).fetchall()
    return render_template('tutor_market_requests.html',role=role,own_requests=own_requests,open_requests=open_requests,
        my_applications=my_applications,tutor_verified=tutor_verified,mode_labels=TUTOR_SESSION_MODES,token_price_fcfa=setting_int('token_price_fcfa',100))

@app.route('/tutor-market/requests/<int:request_id>/apply', methods=['POST'])
@roles_required('teacher')
@commerce_required
def tutor_market_apply(request_id):
    c=get_db()
    if not _tutor_is_commercially_verified(c,g.user['id']):
        flash('Pour postuler, fais d’abord valider ton profil de tuteur, ton diplôme et ta CNIB.','warning')
        return redirect(url_for('tutor_profile'))
    req=c.execute("SELECT * FROM student_tutor_requests WHERE id=? AND status='open'",(request_id,)).fetchone()
    if not req: abort(404)
    if int(req['student_id'])==int(g.user['id']): abort(403)
    message=request.form.get('message','').strip()[:1600]
    availability=request.form.get('availability_text','').strip()[:240]
    mode=request.form.get('session_mode','video').strip()
    try:
        price=max(1,min(100000,int(request.form.get('proposed_price_tokens','1'))))
        hours=max(1,min(12,int(request.form.get('duration_hours',str(req['duration_hours'])))))
    except ValueError: abort(400)
    if mode not in TUTOR_SESSION_MODES or not _tutor_mode_matches(req['desired_mode'],mode):
        flash('Le format de cette proposition ne correspond pas au besoin de l’élève.','danger')
        return redirect(url_for('tutor_market_requests')+f'#request-{request_id}')
    if price>int(req['max_budget_tokens']):
        flash('Ton prix dépasse le budget maximal indiqué par l’élève.','danger')
        return redirect(url_for('tutor_market_requests')+f'#request-{request_id}')
    if len(message)<20:
        flash('Présente ta méthode et ce que tu proposes en 20 caractères minimum.','danger')
        return redirect(url_for('tutor_market_requests')+f'#request-{request_id}')
    try:
        cur=c.execute('''INSERT INTO tutor_request_applications(request_id,tutor_id,message,proposed_price_tokens,duration_hours,session_mode,availability_text,status,created_at,updated_at)
            VALUES(?,?,?,?,?,?,?,'pending',?,?)''',(request_id,g.user['id'],message,price,hours,mode,availability,now(),now()))
    except sqlite3.IntegrityError:
        c.rollback(); flash('Tu as déjà postulé à cette demande. Tu ne peux envoyer qu’une proposition par demande.','warning')
        return redirect(url_for('tutor_market_requests')+f'#request-{request_id}')
    create_notification(c,req['student_id'],'tutor_request_application','Nouvelle proposition de tutorat',f'{g.user["display_name"]} propose {price} jetons pour {hours} h en {req["subject"]}. Compare la proposition dans ton marché de tutorat.',url_for('tutor_market_requests')+f'#request-{request_id}',f'tutor-application:{cur.lastrowid}')
    log_action('tutor_request_application_created','tutor_request_application',cur.lastrowid,f'request={request_id}; price={price}; mode={mode}')
    c.commit(); flash('Proposition envoyée à l’élève.','success')
    return redirect(url_for('tutor_market_requests')+f'#request-{request_id}')

@app.route('/tutor-market/applications/<int:application_id>/choose', methods=['POST'])
@roles_required('learner')
@commerce_required
def tutor_market_choose_application(application_id):
    c=get_db()
    try:
        c.execute('BEGIN IMMEDIATE')
        approw=c.execute('''SELECT a.*,r.student_id,r.title AS request_title,r.subject AS request_subject,r.status AS request_status,
            r.desired_mode,r.max_budget_tokens,r.duration_hours AS requested_duration_hours,r.required_evaluations,r.required_homeworks,
            r.required_presence_percent,r.additional_criteria,r.id AS request_id,u.status AS tutor_status,u.role AS tutor_role
            FROM tutor_request_applications a JOIN student_tutor_requests r ON r.id=a.request_id
            JOIN users u ON u.id=a.tutor_id WHERE a.id=?''',(application_id,)).fetchone()
        if not approw or int(approw['student_id'])!=int(g.user['id']):
            c.rollback(); abort(404)
        if approw['request_status']!='open' or approw['status']!='pending':
            c.rollback(); flash('Cette demande ou cette proposition a déjà été traitée.','warning')
            return redirect(url_for('tutor_market_requests')+f'#request-{approw["request_id"]}')
        if approw['tutor_status']!='approved' or approw['tutor_role']!='teacher' or not _tutor_is_commercially_verified(c,approw['tutor_id']):
            c.rollback(); flash('Ce profil tuteur n’est plus validé. Choisis une autre proposition.','warning')
            return redirect(url_for('tutor_market_requests')+f'#request-{approw["request_id"]}')
        if int(approw['proposed_price_tokens'])>int(approw['max_budget_tokens']) or not _tutor_mode_matches(approw['desired_mode'],approw['session_mode']):
            c.rollback(); flash('La proposition ne respecte plus les paramètres de la demande.','danger')
            return redirect(url_for('tutor_market_requests')+f'#request-{approw["request_id"]}')
        price=int(approw['proposed_price_tokens'])
        # Claim the request in the same transaction before reserving funds, so two
        # near-simultaneous clicks cannot create two paid sessions for one request.
        claimed=c.execute("UPDATE student_tutor_requests SET status='selected',selected_application_id=?,updated_at=? WHERE id=? AND status='open'",(application_id,now(),approw['request_id']))
        if claimed.rowcount!=1:
            c.rollback(); flash('Une autre action vient de traiter cette demande. Recharge la page pour voir son état.','warning')
            return redirect(url_for('tutor_market_requests')+f'#request-{approw["request_id"]}')
        if True:
            restriction=wallet_restriction(c,g.user['id'])
            if restriction:
                c.rollback(); flash(restriction,'danger'); return redirect(url_for('wallet'))
        updated=c.execute('UPDATE users SET token_balance=token_balance-? WHERE id=? AND token_balance>=?',(price,g.user['id'],price))
        if updated.rowcount!=1:
            c.rollback(); flash('Solde insuffisant. Ajoute des jetons à ton portefeuille avant de choisir cette proposition.','warning')
            return redirect(url_for('wallet'))
        cur=c.execute('''INSERT INTO tutor_sessions(student_id,tutor_id,offer_id,subject,duration_hours,price_tokens,status,escrow_tokens,session_mode,student_request_id,application_id,required_evaluations,required_homeworks,required_presence_percent,additional_criteria,checklist_flow,created_at)
            VALUES(?,?,NULL,?,?,?,'requested',?,?,?,?,?,?,?,?,'modern',?)''',(g.user['id'],approw['tutor_id'],approw['request_subject'],approw['duration_hours'],price,price,approw['session_mode'],approw['request_id'],application_id,approw['required_evaluations'],approw['required_homeworks'],approw['required_presence_percent'],approw['additional_criteria'],now()))
        sid=cur.lastrowid
        c.execute('INSERT INTO token_ledger(user_id,amount,reason,reference_type,reference_id,created_at) VALUES(?,?,?,?,?,?)',(g.user['id'],-price,'tutor_session_escrow','tutor_session',sid,now()))
        c.execute("UPDATE student_tutor_requests SET selected_session_id=?,updated_at=? WHERE id=? AND selected_application_id=? AND status='selected'",(sid,now(),approw['request_id'],application_id))
        c.execute("UPDATE tutor_request_applications SET status='selected',updated_at=? WHERE id=? AND status='pending'",(now(),application_id))
        append_session_journal(c,sid,None,'system','Demande de séance sélectionnée',f"L’élève a choisi une proposition dans le marché. Matière : {approw['request_subject']} ; format : {TUTOR_SESSION_MODES[approw['session_mode']]} ; durée : {approw['duration_hours']} h ; tarif placé en caisse : {price} jetons.")
        create_notification(c,approw['tutor_id'],'tutor_session_request','Ta proposition a été choisie',f'{g.user["display_name"]} a choisi ta proposition pour {approw["request_subject"]}. Les {price} jetons sont réservés en caisse ; ouvre tes sessions pour accepter ou refuser.',url_for('tutor_sessions')+f'#session-{sid}',f'tutor-market-chosen:{sid}')
        create_notification(c,g.user['id'],'bot_action','Bot Campus : tuteur choisi','Les jetons sont réservés. La séance sera lancée quand le tuteur l’acceptera ; un refus déclenchera le remboursement.',url_for('tutor_sessions')+f'#session-{sid}',f'tutor-market-session:{sid}')
        log_action('student_tutor_application_selected','tutor_request_application',application_id,f'session={sid}; price={price}; request={approw["request_id"]}')
        c.commit(); flash('Tuteur choisi. Le paiement est réservé en caisse et le tuteur doit maintenant accepter la séance.','success')
    except sqlite3.Error:
        c.rollback(); flash('Impossible de finaliser le choix. Vérifie ton portefeuille et réessaie.','danger')
    return redirect(url_for('tutor_sessions'))

@app.route('/tutor-market/requests/<int:request_id>/close', methods=['POST'])
@roles_required('learner')
@commerce_required
def tutor_market_close_request(request_id):
    c=get_db(); req=c.execute("SELECT * FROM student_tutor_requests WHERE id=? AND student_id=? AND status='open'",(request_id,g.user['id'])).fetchone()
    if not req: abort(404)
    c.execute("UPDATE student_tutor_requests SET status='closed',updated_at=? WHERE id=?",(now(),request_id))
    c.execute("UPDATE tutor_request_applications SET status='rejected',updated_at=? WHERE request_id=? AND status='pending'",(now(),request_id))
    c.commit(); flash('Demande fermée. Aucune nouvelle proposition ne peut être envoyée.','success')
    return redirect(url_for('tutor_market_requests')+f'#request-{request_id}')

@app.route('/tutor-sessions')
@roles_required('learner','teacher','owner')
def tutor_sessions():
    c=get_db()
    active_ids=[r['id'] for r in c.execute("SELECT id FROM tutor_sessions WHERE status IN ('in_progress','awaiting_confirmation','disputed','settled','refunded') AND (lesson_ends_at<>'' OR student_room_expires_at<>'')").fetchall()]
    for session_id in active_ids: refresh_session_lifecycle(c,session_id)
    c.commit()
    if g.user['role']=='owner':
        rows=c.execute('SELECT s.*,st.display_name AS student_name,tt.display_name AS tutor_name FROM tutor_sessions s JOIN users st ON st.id=s.student_id JOIN users tt ON tt.id=s.tutor_id ORDER BY s.id DESC LIMIT 250').fetchall()
    else:
        rows=c.execute('SELECT s.*,st.display_name AS student_name,tt.display_name AS tutor_name FROM tutor_sessions s JOIN users st ON st.id=s.student_id JOIN users tt ON tt.id=s.tutor_id WHERE s.student_id=? OR s.tutor_id=? ORDER BY s.id DESC LIMIT 100',(g.user['id'],g.user['id'])).fetchall()
    rows=[dict(r) for r in rows]
    journals={}; session_messages={}; pedagogy={}
    for session_row in rows:
        lesson=c.execute('SELECT * FROM tutor_session_lessons WHERE session_id=?',(session_row['id'],)).fetchone()
        raw_assessments=c.execute('SELECT * FROM tutor_session_assessment_items WHERE session_id=? ORDER BY kind,slot_no',(session_row['id'],)).fetchall()
        assessments={}
        for assessment in raw_assessments:
            item=dict(assessment)
            try: item['questions']=json.loads(item['questions_json'])
            except (TypeError,ValueError): item['questions']=[]
            item['submission']=c.execute('SELECT * FROM tutor_session_assessment_item_submissions WHERE item_id=? AND student_id=?',(item['id'],session_row['student_id'])).fetchone()
            if item['submission']:
                sub=dict(item['submission'])
                try: sub['answers']=json.loads(sub['answers_json'])
                except (TypeError,ValueError): sub['answers']={}
                item['submission']=sub
            item_key=f"{item['kind']}_{int(item.get('slot_no') or 1)}"
            assessments[item_key]=item
            # Keep a fallback alias for legacy templates while all views migrate to numbered tasks.
            assessments.setdefault(item['kind'],item)
        session_dict=dict(session_row)
        planned=_utc_dt(session_dict.get('scheduled_start_at'))
        session_dict['can_start']=bool(planned and datetime.now(timezone.utc)>=planned)
        session_dict['scheduled_start_label']=planned.astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M UTC') if planned else ''
        checklist_role='teacher' if int(session_row['tutor_id'])==int(g.user['id']) else 'learner'
        checklist_questions=session_checklist_questions(session_row,checklist_role) if g.user['id'] in (session_row['student_id'],session_row['tutor_id']) else []
        checklist_answers=_session_checklist_answers(c,session_row['id'])
        my_answers=checklist_answers.get(int(g.user['id']),{}) if g.user['id'] in (session_row['student_id'],session_row['tutor_id']) else {}
        my_checklist_submitted=bool(checklist_questions) and all(key in my_answers for key,_ in checklist_questions)
        checklist_status={'tutor_submitted':bool(checklist_answers.get(int(session_row['tutor_id']))),'student_submitted':bool(checklist_answers.get(int(session_row['student_id'])))}
        pedagogy[session_row['id']]={'lesson':lesson,'assessments':assessments,'missing':session_pedagogy_check(c,session_row['id']),'session_end_timestamp':int((_utc_dt(session_row['lesson_ends_at']) or datetime.now(timezone.utc)).timestamp()) if session_row['lesson_ends_at'] else None,'resources_expire_timestamp':int((_utc_dt(session_row['student_room_expires_at']) or datetime.now(timezone.utc)).timestamp()) if session_row['student_room_expires_at'] else None,'presence':_session_presence_summary(c,session_row['id']),'checklist_questions':checklist_questions,'my_checklist':my_answers,'my_checklist_submitted':my_checklist_submitted,'checklist_status':checklist_status}
        journals[session_row['id']]=c.execute('SELECT j.*,u.display_name AS author_name,u.role AS author_role FROM tutor_session_journal j LEFT JOIN users u ON u.id=j.author_id WHERE j.session_id=? ORDER BY j.id',(session_row['id'],)).fetchall()
        session_messages[session_row['id']]=c.execute('''SELECT m.*,u.display_name AS sender_name,u.role AS sender_role,
          a.id AS attachment_id,a.original_name AS attachment_name,a.mime_type AS attachment_mime,
          a.status AS attachment_status,a.certification_label AS attachment_certification_label,
          a.review_note AS attachment_review_note,a.uploader_id AS attachment_uploader_id
          FROM tutor_session_messages m JOIN users u ON u.id=m.sender_id
          LEFT JOIN tutor_session_media a ON a.message_id=m.id
          WHERE m.session_id=? ORDER BY m.id LIMIT 200''',(session_row['id'],)).fetchall()
    default_session_start=(datetime.now(timezone.utc)+timedelta(minutes=15)).strftime('%Y-%m-%dT%H:%M')
    return render_template('tutor_sessions.html',sessions=rows,journals=journals,session_messages=session_messages,pedagogy=pedagogy,default_session_start=default_session_start)

@app.route('/tutor-sessions/<int:session_id>/journal', methods=['POST'])
@roles_required('learner','teacher')
def tutor_session_journal_add(session_id):
    c=get_db(); row=c.execute('SELECT * FROM tutor_sessions WHERE id=? AND (student_id=? OR tutor_id=?)',(session_id,g.user['id'],g.user['id'])).fetchone()
    if not row: abort(404)
    row=refresh_session_lifecycle(c,session_id); c.commit()
    own_end_col='student_end_at' if int(g.user['id'])==int(row['student_id']) else 'tutor_end_at'
    if row[own_end_col]:
        flash('Tu as terminé cette séance ; le journal est désormais en lecture seule pour toi.','warning'); return redirect(url_for('tutor_sessions')+f'#session-{session_id}')
    if row['status']!='in_progress' or row['pedagogical_stage']!='live':
        flash('Le journal est fermé aux modifications après la fin du créneau en direct.','warning'); return redirect(url_for('tutor_sessions')+f'#session-{session_id}')
    entry_type=request.form.get('entry_type','progress')
    if entry_type not in ('progress','exercise','homework','feedback','incident'): entry_type='progress'
    topic=request.form.get('topic','').strip()[:180]
    activities=request.form.get('activities','').strip()[:5000]
    skills=request.form.get('acquired_skills','').strip()[:2000]
    homework=request.form.get('homework','').strip()[:2000]
    next_steps=request.form.get('next_steps','').strip()[:2000]
    if len(topic)<3 or len(activities)<10:
        flash('Indique un sujet et décris les activités réalisées (10 caractères minimum).','danger'); return redirect(url_for('tutor_sessions')+f'#session-{session_id}')
    append_session_journal(c,session_id,g.user['id'],entry_type,topic,activities,skills,homework,next_steps)
    other=row['tutor_id'] if row['student_id']==g.user['id'] else row['student_id']
    create_notification(c,other,'tutor_session_journal','Journal de séance mis à jour',f'{g.user["display_name"]} a ajouté une entrée au journal de la séance #{session_id}.',url_for('tutor_sessions')+f'#session-{session_id}',f'session-journal:{session_id}:{g.user["id"]}:{int(time.time())}')
    log_action('tutor_session_journal_added','tutor_session',session_id,f'author={g.user["id"]}; type={entry_type}; content omitted')
    c.commit(); flash('Entrée ajoutée au journal permanent de la séance.','success'); return redirect(url_for('tutor_sessions')+f'#session-{session_id}')

@app.route('/api/tutor-sessions/<int:session_id>/messages')
@roles_required('learner','teacher','owner')
def tutor_session_messages_api(session_id):
    c=get_db(); row=c.execute('SELECT * FROM tutor_sessions WHERE id=?',(session_id,)).fetchone()
    if not row: abort(404)
    if g.user['role']!='owner' and g.user['id'] not in (row['student_id'],row['tutor_id']): abort(403)
    row=refresh_session_lifecycle(c,session_id); c.commit()
    current=datetime.now(timezone.utc); expiry=_utc_dt(row['student_room_expires_at']); due=_utc_dt(row['lesson_ends_at'])
    if g.user['role']=='owner': allowed=True
    elif g.user['id']==row['tutor_id']:
        allowed=row['status']=='requested' or (not row['tutor_end_at'] and row['status']=='in_progress' and row['pedagogical_stage']=='live' and due and current<due)
    else:
        allowed=row['status']=='requested' or (not row['student_end_at'] and expiry and current<expiry and row['pedagogical_stage'] in ('live','assessment','review'))
    if not allowed: return jsonify({'ok':False,'closed':True,'messages':[]}),410
    try: after=max(0,int(request.args.get('after_id','0')))
    except ValueError: after=0
    rows=c.execute('''SELECT m.id,m.sender_id,m.message,m.created_at,u.display_name AS sender_name,u.role AS sender_role,
      a.id AS attachment_id,a.original_name AS attachment_name,a.mime_type AS attachment_mime,a.status AS attachment_status,
      a.certification_label AS attachment_certification_label,a.review_note AS attachment_review_note,a.uploader_id AS attachment_uploader_id
      FROM tutor_session_messages m JOIN users u ON u.id=m.sender_id LEFT JOIN tutor_session_media a ON a.message_id=m.id
      WHERE m.session_id=? AND m.id>? ORDER BY m.id LIMIT 100''',(session_id,after)).fetchall()
    items=[]
    for r in rows:
        item=dict(r)
        if item['attachment_id'] and item['attachment_status']=='rejected' and g.user['role']!='owner' and item['attachment_uploader_id']!=g.user['id']:
            item['attachment_id']=None; item['attachment_name']='Média masqué après contrôle.'
        elif item['attachment_id']:
            item['attachment_url']=url_for('tutor_session_media_view',media_id=item['attachment_id'])
        items.append(item)
    return jsonify({'ok':True,'closed':False,'messages':items,'next_id':max([after]+[item['id'] for item in items])})


@app.route('/tutor-sessions/<int:session_id>/messages', methods=['POST'])
@roles_required('learner','teacher')
def tutor_session_message_send(session_id):
    c=get_db(); row=c.execute('SELECT * FROM tutor_sessions WHERE id=? AND (student_id=? OR tutor_id=?)',(session_id,g.user['id'],g.user['id'])).fetchone()
    if not row: abort(404)
    row=refresh_session_lifecycle(c,session_id); c.commit()
    own_end_col='student_end_at' if int(g.user['id'])==int(row['student_id']) else 'tutor_end_at'
    if row[own_end_col]:
        flash('Tu as terminé cette séance ; le salon est en lecture seule pour toi.','info'); return redirect(url_for('tutor_sessions')+f'#session-{session_id}')
    if row['status']=='requested':
        conversation_open=True
    else:
        is_tutor=(g.user['id']==row['tutor_id'])
        due=_utc_dt(row['lesson_ends_at'])
        expiry=_utc_dt(row['student_room_expires_at'])
        now_dt=datetime.now(timezone.utc)
        conversation_open=(row['status']=='in_progress' and row['pedagogical_stage']=='live' and due and now_dt<due)
    if not conversation_open:
        flash('Le salon de discussion est fermé pour ce compte ou ce créneau. Les ressources de l’élève restent accessibles pendant la période prévue.','warning')
        return redirect(url_for('tutor_sessions')+f'#session-{session_id}')
    msg=request.form.get('message','').strip()[:2000]
    upload=request.files.get('attachment'); has_media=bool(upload and upload.filename)
    if not msg and not has_media:
        flash('Écris un message ou joins une photo/vidéo.','danger')
        return redirect(url_for('tutor_sessions')+f'#session-{session_id}')
    stored_path=None
    try:
        c.execute('BEGIN IMMEDIATE')
        cur=c.execute('INSERT INTO tutor_session_messages(session_id,sender_id,message,created_at) VALUES(?,?,?,?)',(session_id,g.user['id'],msg or 'Média partagé',now()))
        message_id=cur.lastrowid
        if has_media:
            original,ext,size,mime_type=_allowed_media_upload(upload,'chat')
            stored='session_'+secrets.token_hex(20)+ext; stored_path=UPLOADS/stored
            upload.save(stored_path)
            actual=stored_path.stat().st_size if stored_path.exists() else 0
            if actual<=0 or actual> (CHAT_IMAGE_MAX_BYTES if ext in CHAT_IMAGE_EXTS else CHAT_VIDEO_MAX_BYTES):
                stored_path.unlink(missing_ok=True); c.rollback(); flash('Le fichier reçu dépasse la limite autorisée.','danger')
                return redirect(url_for('tutor_sessions')+f'#session-{session_id}')
            c.execute('INSERT INTO tutor_session_media(message_id,uploader_id,original_name,stored_name,mime_type,size_bytes,created_at) VALUES(?,?,?,?,?,?,?)',(message_id,g.user['id'],original,stored,mime_type,actual,now()))
        other=row['tutor_id'] if g.user['id']==row['student_id'] else row['student_id']
        create_notification(c,other,'tutor_session_message','Nouveau message de séance',f'{g.user["display_name"]} a envoyé un message ou un média dans la séance #{session_id}.',url_for('tutor_sessions')+f'#session-{session_id}',f'tutor-session-message:{message_id}:{other}')
        append_session_journal(c,session_id,g.user['id'],'system','Échange dans le salon de séance',f'{g.user["display_name"]} a publié un message ou un média dans le salon associé à la séance. Le contenu complet est conservé dans le fil de discussion.')
        log_action('tutor_session_message_sent','tutor_session',session_id,f'message_id={message_id}; attachment={bool(has_media)}; body omitted')
        c.commit(); flash('Message envoyé dans le salon de la séance.','success')
    except ValueError as exc:
        c.rollback()
        if stored_path: stored_path.unlink(missing_ok=True)
        flash(str(exc),'danger')
    except sqlite3.Error:
        c.rollback()
        if stored_path: stored_path.unlink(missing_ok=True)
        flash('Le message n’a pas pu être enregistré. Réessaie.','danger')
    return redirect(url_for('tutor_sessions')+f'#session-{session_id}')

@app.route('/tutor-session-media/<int:media_id>')
@login_required
def tutor_session_media_view(media_id):
    c=get_db(); row=c.execute('''SELECT a.*,m.session_id,s.student_id,s.tutor_id FROM tutor_session_media a
      JOIN tutor_session_messages m ON m.id=a.message_id JOIN tutor_sessions s ON s.id=m.session_id WHERE a.id=?''',(media_id,)).fetchone()
    if not row: abort(404)
    sess=refresh_session_lifecycle(c,row['session_id']); c.commit()
    allowed=(g.user['role']=='owner' or g.user['id'] in (row['student_id'],row['tutor_id']))
    if g.user['role']!='owner':
        if g.user['id']==row['tutor_id'] and (sess['pedagogical_stage']!='live' or sess['status']!='in_progress'): allowed=False
        if g.user['id']==row['student_id']:
            expiry=_utc_dt(sess['student_room_expires_at'])
            if not expiry or datetime.now(timezone.utc)>=expiry or sess['pedagogical_stage']=='expired': allowed=False
    if not allowed or (row['status']=='rejected' and g.user['role']!='owner' and row['uploader_id']!=g.user['id']): abort(404)
    path=UPLOADS/row['stored_name']
    if not path.is_file(): abort(404)
    as_download = request.args.get('download') == '1'
    response=send_file(path,as_attachment=as_download,download_name=row['original_name'],mimetype=row['mime_type'],conditional=True, max_age=0)
    response.headers['X-Content-Type-Options']='nosniff'
    response.headers['Cache-Control']='private, no-store, max-age=0'
    response.headers.setdefault('Accept-Ranges','bytes')
    return response

@app.route('/tutor-sessions/<int:session_id>/journal.csv')
@login_required
def tutor_session_journal_export(session_id):
    c=get_db(); sess=c.execute('SELECT s.*,st.display_name AS student_name,tt.display_name AS tutor_name FROM tutor_sessions s JOIN users st ON st.id=s.student_id JOIN users tt ON tt.id=s.tutor_id WHERE s.id=?',(session_id,)).fetchone()
    if not sess: abort(404)
    if g.user['role']!='owner' and g.user['id'] not in (sess['student_id'],sess['tutor_id']): abort(403)
    out=io.StringIO(newline=''); writer=csv.writer(out)
    writer.writerow(['KALYTRON Learning — Journal de séance',f'#{session_id}'])
    writer.writerow(['Matière',sess['subject']]); writer.writerow(['Élève',sess['student_name']]); writer.writerow(['Tuteur',sess['tutor_name']]); writer.writerow(['Durée prévue (h)',sess['duration_hours']]); writer.writerow(['Tarif (jetons)',sess['price_tokens']]); writer.writerow(['Statut',sess['status']]); writer.writerow([])
    writer.writerow(['Type','Date UTC','Auteur','Sujet / fichier','Détail','Acquis','Travail à faire','Étapes suivantes'])
    for j in c.execute('SELECT j.*,u.display_name FROM tutor_session_journal j LEFT JOIN users u ON u.id=j.author_id WHERE j.session_id=? ORDER BY j.id',(session_id,)).fetchall():
        writer.writerow(['Journal',j['created_at'],j['display_name'] or 'Système',j['topic'],j['activities'],j['acquired_skills'],j['homework'],j['next_steps']])
    for m in c.execute('SELECT m.*,u.display_name,a.original_name,a.certification_label FROM tutor_session_messages m JOIN users u ON u.id=m.sender_id LEFT JOIN tutor_session_media a ON a.message_id=m.id WHERE m.session_id=? ORDER BY m.id',(session_id,)).fetchall():
        detail=m['message'] + (f' [Média: {m["original_name"]}; certification: {m["certification_label"] or "non certifié"}]' if m['original_name'] else '')
        writer.writerow(['Discussion',m['created_at'],m['display_name'],'Message / média',detail,'','',''])
    payload=io.BytesIO(out.getvalue().encode('utf-8-sig')); payload.seek(0)
    log_action('tutor_session_journal_exported','tutor_session',session_id,'Export du journal et fil de discussion.'); c.commit()
    return send_file(payload,mimetype='text/csv; charset=utf-8',as_attachment=True,download_name=f'journal_seance_{session_id}.csv')

@app.route('/owner/tutor-session-media/<int:media_id>', methods=['POST'])
@roles_required('owner')
def owner_review_tutor_session_media(media_id):
    c=get_db(); asset=c.execute('''SELECT a.*,m.session_id,m.sender_id,s.student_id,s.tutor_id
      FROM tutor_session_media a JOIN tutor_session_messages m ON m.id=a.message_id
      JOIN tutor_sessions s ON s.id=m.session_id WHERE a.id=?''',(media_id,)).fetchone()
    if not asset: abort(404)
    decision=request.form.get('decision',''); label=request.form.get('certification_label','').strip()[:180]; note=request.form.get('review_note','').strip()[:1000]
    if decision not in ('certify','reject'): abort(400)
    if decision=='certify' and len(label)<5:
        flash('Indique un motif de certification précis (5 caractères minimum).','danger'); return redirect(url_for('owner_media_review')+'#session-media')
    if decision=='reject' and len(note)<5:
        flash('Indique pourquoi le fichier ne peut pas être certifié.','danger'); return redirect(url_for('owner_media_review')+'#session-media')
    status='certified' if decision=='certify' else 'rejected'
    c.execute('UPDATE tutor_session_media SET status=?,certification_label=?,review_note=?,reviewed_by=?,reviewed_at=? WHERE id=?',(status,label if status=='certified' else '',note,g.user['id'],now(),media_id))
    if bot_setting_enabled(c,'bot_notify_uploaders',True):
        create_notification(c,asset['uploader_id'],'session_media_review','Contrôle de média de séance',f'Le média « {asset["original_name"]} » a été {"certifié" if status=="certified" else "refusé"}. {label if status=="certified" else note}',url_for('tutor_sessions')+f'#session-{asset["session_id"]}',f'session-media-review:{media_id}:{status}')
    log_action('tutor_session_media_reviewed','tutor_session_media',media_id,f'{status}; label={label}; note={note}'); c.commit()
    flash('Certification enregistrée.' if status=='certified' else 'Média refusé et masqué aux autres participants.', 'success')
    return redirect(url_for('owner_media_review')+'#session-media')

@app.route('/tutor-sessions/<int:session_id>/lesson', methods=['POST'])
@roles_required('teacher')
def tutor_session_lesson_save(session_id):
    c=get_db(); row=c.execute('SELECT * FROM tutor_sessions WHERE id=? AND tutor_id=?',(session_id,g.user['id'])).fetchone()
    if not row: abort(404)
    row=refresh_session_lifecycle(c,session_id); c.commit()
    can_prepare_live=(row['status']=='in_progress' and row['pedagogical_stage']=='live' and not row['tutor_end_at'])
    can_prepare_early=(row['status']=='requested' and bool(row['accepted_at']) and row['pedagogical_stage']=='preparation' and not row['tutor_end_at'])
    if not (can_prepare_live or can_prepare_early):
        flash('Le mini-cours peut être préparé avant le démarrage après acceptation du tuteur, ou ajusté pendant la séance. Après avoir terminé la séance, le dossier est en lecture seule.','danger'); return redirect(url_for('tutor_sessions')+f'#session-{session_id}')
    title=request.form.get('title','').strip()[:180]; objectives=request.form.get('objectives','').strip()[:2000]; content=request.form.get('content','').strip()[:20000]; examples=request.form.get('examples','').strip()[:12000]
    if len(title)<4 or len(objectives)<10 or len(content)<120:
        flash('Le mini-cours doit comporter un titre, des objectifs précis et au moins 120 caractères de contenu.','danger'); return redirect(url_for('tutor_sessions')+f'#session-{session_id}')
    stamp=now()
    c.execute('INSERT INTO tutor_session_lessons(session_id,author_id,title,objectives,content,examples,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(session_id) DO UPDATE SET author_id=excluded.author_id,title=excluded.title,objectives=excluded.objectives,content=excluded.content,examples=excluded.examples,updated_at=excluded.updated_at',(session_id,g.user['id'],title,objectives,content,examples,stamp,stamp))
    append_session_journal(c,session_id,g.user['id'],'progress',f'Mini-cours : {title}',content[:5000],objectives,examples,'Réviser les objectifs et effectuer le devoir après la séance.')
    other=row['student_id']; create_notification(c,other,'session_lesson_prepared','Cours de séance préparé','Le tuteur a ajouté ou mis à jour le mini-cours de ta séance. Il sera visible à la fin du créneau.',url_for('tutor_sessions')+f'#session-{session_id}',f'session-lesson:{session_id}:{int(time.time())}')
    log_action('tutor_session_lesson_saved','tutor_session',session_id,f'tutor={g.user["id"]}; chars={len(content)}'); c.commit()
    flash('Cours de séance enregistré. Il sera présenté à l’élève après le créneau en direct.','success'); return redirect(url_for('tutor_sessions')+f'#session-{session_id}')


@app.route('/tutor-sessions/<int:session_id>/assessments', methods=['POST'])
@roles_required('teacher')
def tutor_session_assessment_save(session_id):
    c=get_db(); row=c.execute('SELECT * FROM tutor_sessions WHERE id=? AND tutor_id=?',(session_id,g.user['id'])).fetchone()
    if not row: abort(404)
    row=refresh_session_lifecycle(c,session_id); c.commit()
    can_prepare_live=(row['status']=='in_progress' and row['pedagogical_stage']=='live' and not row['tutor_end_at'])
    can_prepare_early=(row['status']=='requested' and bool(row['accepted_at']) and row['pedagogical_stage']=='preparation' and not row['tutor_end_at'])
    if not (can_prepare_live or can_prepare_early):
        flash('Les ressources doivent être préparées avant la fin du créneau. Après la séance, le tuteur peut uniquement corriger les copies remises.','danger'); return redirect(url_for('tutor_sessions')+f'#session-{session_id}')
    kind=request.form.get('kind','')
    try: slot_no=int(request.form.get('slot_no','1'))
    except ValueError: abort(400)
    if kind not in ('evaluation','homework') or slot_no not in (1,2): abort(400)
    required_slots=int(row['required_evaluations'] if kind=='evaluation' else row['required_homeworks'])
    if slot_no>required_slots:
        flash(f"Cette séance exige {required_slots} ressource(s) de type {'évaluation' if kind=='evaluation' else 'devoir'} selon les critères définis par l’élève.",'warning')
        return redirect(url_for('tutor_sessions')+f'#session-{session_id}')
    minimum=setting_int('tutor_session_evaluation_min_questions',5) if kind=='evaluation' else setting_int('tutor_session_homework_min_questions',10)
    title=request.form.get('title','').strip()[:180]; instructions=request.form.get('instructions','').strip()[:2000]
    if len(title)<4 or len(instructions)<10:
        flash('Ajoute un titre et des consignes suffisamment précises.','danger'); return redirect(url_for('tutor_sessions')+f'#session-{session_id}')
    previous=c.execute('SELECT * FROM tutor_session_assessment_items WHERE session_id=? AND kind=? AND slot_no=?',(session_id,kind,slot_no)).fetchone()
    old_stored=(previous['attachment_stored'] or '') if previous else ''
    upload=request.files.get('attachment')
    has_upload=bool(upload and upload.filename)
    remove_attachment=request.form.get('remove_attachment')=='1'
    if kind=='evaluation' and (has_upload or remove_attachment):
        flash('Les évaluations utilisent uniquement des questions interactives. Le téléversement PDF/image est réservé aux devoirs.','danger'); return redirect(url_for('tutor_sessions')+f'#session-{session_id}')
    attachment_stored=''; attachment_original=''; attachment_mime=''; attachment_size=0
    if has_upload:
        try: attachment_stored,attachment_original,attachment_mime,attachment_size=_save_session_homework_upload(upload,f'session_homework_{session_id}_{slot_no}')
        except ValueError as exc:
            flash(str(exc),'danger'); return redirect(url_for('tutor_sessions')+f'#session-{session_id}')
    elif old_stored and not remove_attachment:
        attachment_stored=old_stored; attachment_original=previous['attachment_original'] or ''; attachment_mime=previous['attachment_mime'] or ''; attachment_size=int(previous['attachment_size'] or 0)
    raw_questions=request.form.get('questions_text','').strip()
    questions=[]
    if raw_questions:
        try: questions=parse_assessment_questions(raw_questions,minimum)
        except ValueError as exc:
            if not (kind=='homework' and attachment_stored and not raw_questions):
                flash(str(exc),'danger'); return redirect(url_for('tutor_sessions')+f'#session-{session_id}')
    elif not (kind=='homework' and attachment_stored):
        flash(f'Ajoute au moins {minimum} questions interactives ou joins un PDF/image pour ce devoir.','danger'); return redirect(url_for('tutor_sessions')+f'#session-{session_id}')
    stamp=now(); payload=json.dumps(questions,ensure_ascii=False)
    c.execute("""INSERT INTO tutor_session_assessment_items(session_id,kind,slot_no,title,instructions,questions_json,status,created_at,updated_at,attachment_stored,attachment_original,attachment_mime,attachment_size)
        VALUES(?,?,?,?,?,?, 'published',?,?,?,?,?,?)
        ON CONFLICT(session_id,kind,slot_no) DO UPDATE SET title=excluded.title,instructions=excluded.instructions,questions_json=excluded.questions_json,status='published',updated_at=excluded.updated_at,attachment_stored=excluded.attachment_stored,attachment_original=excluded.attachment_original,attachment_mime=excluded.attachment_mime,attachment_size=excluded.attachment_size""",
        (session_id,kind,slot_no,title,instructions,payload,stamp,stamp,attachment_stored,attachment_original,attachment_mime,attachment_size))
    label=('évaluation '+str(slot_no)) if kind=='evaluation' else ('devoir '+str(slot_no))
    artifact=f'{len(questions)} question(s) interactives' if questions else 'document PDF/image'
    append_session_journal(c,session_id,g.user['id'],'exercise' if kind=='evaluation' else 'homework',title,f'{label.capitalize()} enregistré : {artifact}. Les réponses attendues et explications restent cachées avant la fin du créneau.',instructions,'','À réaliser à partir de la fin de séance.')
    create_notification(c,row['student_id'],'session_assessment_prepared','Ressource pédagogique en préparation',f'Le tuteur a préparé {label} ({artifact}). Elle sera disponible dans le dossier après le créneau.',url_for('tutor_sessions')+f'#session-{session_id}',f'session-assessment:{session_id}:{kind}:{slot_no}:{int(time.time())}')
    log_action('tutor_session_assessment_saved','tutor_session',session_id,f'kind={kind}; slot={slot_no}; questions={len(questions)}; attachment={bool(attachment_stored)}'); c.commit()
    if old_stored and old_stored!=attachment_stored:
        try: (PRIVATE_UPLOADS/old_stored).unlink(missing_ok=True)
        except OSError: pass
    flash(f'{label.capitalize()} enregistré : {artifact}.','success'); return redirect(url_for('tutor_sessions')+f'#session-{session_id}')


@app.route('/tutor-sessions/<int:session_id>/assessments/<int:assessment_id>/submit', methods=['POST'])
@roles_required('learner')
def tutor_session_assessment_submit(session_id,assessment_id):
    c=get_db(); row=c.execute('SELECT * FROM tutor_sessions WHERE id=? AND student_id=?',(session_id,g.user['id'])).fetchone()
    if not row: abort(404)
    row=refresh_session_lifecycle(c,session_id); c.commit()
    expiry=_utc_dt(row['student_room_expires_at'])
    if row['pedagogical_stage'] not in ('assessment','review') or row['status'] not in ('in_progress','awaiting_confirmation','disputed') or not expiry or datetime.now(timezone.utc)>=expiry:
        flash('Cette ressource n’est pas ouverte ou la période de remise a expiré.','warning'); return redirect(url_for('tutor_sessions')+f'#session-{session_id}')
    assessment=c.execute("SELECT * FROM tutor_session_assessment_items WHERE id=? AND session_id=? AND status='published'",(assessment_id,session_id)).fetchone()
    if not assessment: abort(404)
    existing=c.execute('SELECT id FROM tutor_session_assessment_item_submissions WHERE item_id=? AND student_id=?',(assessment_id,g.user['id'])).fetchone()
    if existing:
        flash('Ta copie/réponse a déjà été enregistrée ; une seconde soumission n’est pas autorisée.','info'); return redirect(url_for('tutor_sessions')+f'#session-{session_id}')
    try: questions=json.loads(assessment['questions_json'] or '[]')
    except (TypeError,ValueError): questions=[]
    upload=request.files.get('attachment'); has_upload=bool(upload and upload.filename)
    if has_upload and assessment['kind']!='homework':
        flash('Seuls les devoirs acceptent une copie PDF/image.','danger'); return redirect(url_for('tutor_sessions')+f'#session-{session_id}')
    attachment_stored=''; attachment_original=''; attachment_mime=''; attachment_size=0
    if has_upload:
        try: attachment_stored,attachment_original,attachment_mime,attachment_size=_save_session_homework_upload(upload,f'session_submission_{session_id}_{assessment_id}')
        except ValueError as exc:
            flash(str(exc),'danger'); return redirect(url_for('tutor_sessions')+f'#session-{session_id}')
    answers={}
    if not has_upload:
        if not questions:
            flash('Pour ce devoir transmis en PDF/image, joins ta copie en PDF, PNG, JPG ou WEBP.','danger'); return redirect(url_for('tutor_sessions')+f'#session-{session_id}')
        for idx,q in enumerate(questions):
            answer=request.form.get(f'answer_{idx}','').strip()[:3000]
            if not answer:
                flash('Réponds à toutes les questions ou joins la copie PDF/image du devoir.','danger'); return redirect(url_for('tutor_sessions')+f'#session-{session_id}')
            qtype=q.get('type','short_answer')
            if qtype=='qcm' and not any(answer.casefold()==str(option).casefold() for option in q.get('options',[])):
                flash(f'Choisis une option valide pour la question {idx+1}.','danger'); return redirect(url_for('tutor_sessions')+f'#session-{session_id}')
            if qtype=='drag_drop':
                answer_parts=[part.strip() for part in answer.split(';') if part.strip()]
                if sorted(part.casefold() for part in answer_parts)!=sorted(str(option).casefold() for option in q.get('options',[])):
                    flash(f'L’ordre de la question {idx+1} est incomplet. Replace tous les éléments.','danger'); return redirect(url_for('tutor_sessions')+f'#session-{session_id}')
            answers[str(idx)]={'prompt':q['prompt'],'answer':answer,'type':qtype}
    stamp=now()
    c.execute('INSERT INTO tutor_session_assessment_item_submissions(item_id,student_id,answers_json,submitted_at,attachment_stored,attachment_original,attachment_mime,attachment_size) VALUES(?,?,?,?,?,?,?,?)',
      (assessment_id,g.user['id'],json.dumps(answers,ensure_ascii=False),stamp,attachment_stored,attachment_original,attachment_mime,attachment_size))
    append_session_journal(c,session_id,g.user['id'],'feedback',f'Soumission : {assessment["title"]}',f'L’élève a remis la ressource #{assessment_id} ({"copie PDF/image" if attachment_stored else str(len(answers))+" réponse(s)"}).')
    log_action('tutor_session_assessment_submitted','tutor_session_assessment',assessment_id,f'student={g.user["id"]}; answers={len(answers)}; attachment={bool(attachment_stored)}')
    create_notification(c,row['tutor_id'],'session_homework_submission','Copie ou réponses reçues',f'L’élève a remis sa copie/réponse pour « {assessment["title"]} ». Ouvre la séance pour consulter ou corriger le devoir.',url_for('tutor_sessions')+f'#session-{session_id}',f'session-submission:{assessment_id}:{g.user["id"]}')
    # Rebuild a pending report after each new educational artifact; the owner gets a fresh audit trail.
    if row['status'] in ('awaiting_confirmation','disputed'):
        report=generate_tutor_session_report(c,session_id)
        if report:
            notify_owner_action(c,f'session-report-update-submission:{assessment_id}','Copie de devoir reçue — recommandation actualisée',f'La séance #{session_id} a reçu un nouveau travail élève. Recommandation Bot Campus : {report["details"]["settlement_recommendation"]["percent"]} % ({report["details"]["settlement_recommendation"]["recommended_tokens"]} jetons bruts).',url_for('owner_commerce')+'#sessions')
    c.commit(); flash('Copie/réponses enregistrées. Si tu as rendu un fichier, le tuteur devra le corriger et saisir la note avec ses explications.','success'); return redirect(url_for('tutor_sessions')+f'#session-{session_id}')


@app.route('/tutor-sessions/<int:session_id>/assessments/<int:assessment_id>/grade', methods=['POST'])
@roles_required('teacher')
def tutor_session_homework_grade(session_id,assessment_id):
    c=get_db(); row=c.execute('SELECT * FROM tutor_sessions WHERE id=? AND tutor_id=?',(session_id,g.user['id'])).fetchone()
    if not row: abort(404)
    item=c.execute("SELECT * FROM tutor_session_assessment_items WHERE id=? AND session_id=? AND kind='homework'",(assessment_id,session_id)).fetchone()
    if not item: abort(404)
    sub=c.execute('SELECT * FROM tutor_session_assessment_item_submissions WHERE item_id=? AND student_id=?',(assessment_id,row['student_id'])).fetchone()
    if not sub or not sub['attachment_stored']:
        flash('Seule une copie PDF/image remise par l’élève nécessite cette correction manuelle.','warning'); return redirect(url_for('tutor_sessions')+f'#session-{session_id}')
    if row['status'] in ('settled','refunded','cancelled'):
        flash('Le règlement est déjà clôturé ; la copie ne peut plus modifier le montant décidé.','warning'); return redirect(url_for('tutor_sessions')+f'#session-{session_id}')
    try: score=float(request.form.get('score',''))
    except ValueError: score=-1
    feedback=request.form.get('feedback','').strip()[:2500]
    if not 0<=score<=100 or len(feedback)<10:
        flash('Saisis une note entre 0 et 100 et des explications de correction (10 caractères minimum).','danger'); return redirect(url_for('tutor_sessions')+f'#session-{session_id}')
    stamp=now()
    c.execute('UPDATE tutor_session_assessment_item_submissions SET score=?,feedback=?,graded_by=?,graded_at=? WHERE item_id=? AND student_id=?',(score,feedback,g.user['id'],stamp,assessment_id,row['student_id']))
    append_session_journal(c,session_id,g.user['id'],'feedback',f'Correction du devoir : {item["title"]}',f'Note : {score:g}/100. Explications de correction enregistrées et envoyées à l’élève.')
    create_notification(c,row['student_id'],'session_homework_graded','Ton devoir a été corrigé',f'Le tuteur a corrigé « {item["title"]} » : {score:g}/100. Ouvre ta séance pour voir les explications détaillées.',url_for('tutor_sessions')+f'#session-{session_id}',f'session-homework-graded:{assessment_id}:{stamp}')
    if row['status'] in ('awaiting_confirmation','disputed'):
        report=generate_tutor_session_report(c,session_id)
        if report:
            notify_owner_action(c,f'session-report-update-grade:{assessment_id}:{stamp}','Devoir corrigé — recommandation actualisée',f'La copie du devoir #{assessment_id} de la séance #{session_id} a été notée {score:g}/100. Recommandation Bot Campus actualisée : {report["details"]["settlement_recommendation"]["percent"]} %.',url_for('owner_commerce')+'#sessions')
    log_action('tutor_session_homework_graded','tutor_session_assessment',assessment_id,f'score={score:g}; student={row["student_id"]}')
    c.commit(); flash('Note et explications enregistrées. L’élève a reçu une notification.','success'); return redirect(url_for('tutor_sessions')+f'#session-{session_id}')


@app.route('/tutor-sessions/<int:session_id>/assessments/<int:assessment_id>/file/<file_kind>')
@roles_required('learner','teacher','owner')
def tutor_session_assessment_file(session_id,assessment_id,file_kind):
    c=get_db(); row=c.execute('SELECT * FROM tutor_sessions WHERE id=?',(session_id,)).fetchone()
    if not row: abort(404)
    if g.user['role']!='owner' and g.user['id'] not in (row['student_id'],row['tutor_id']): abort(403)
    item=c.execute('SELECT * FROM tutor_session_assessment_items WHERE id=? AND session_id=?',(assessment_id,session_id)).fetchone()
    if not item: abort(404)
    if file_kind=='assignment': stored=item['attachment_stored']; original=item['attachment_original']; mime=item['attachment_mime']
    elif file_kind=='submission':
        sub=c.execute('SELECT * FROM tutor_session_assessment_item_submissions WHERE item_id=? AND student_id=?',(assessment_id,row['student_id'])).fetchone()
        if not sub: abort(404)
        stored=sub['attachment_stored']; original=sub['attachment_original']; mime=sub['attachment_mime']
    else: abort(404)
    if not stored: abort(404)
    path=PRIVATE_UPLOADS/stored
    if not path.is_file(): abort(404)
    response=send_file(path,mimetype=mime or 'application/octet-stream',as_attachment=request.args.get('download')=='1',download_name=original or 'devoir',conditional=True)
    response.headers['X-Content-Type-Options']='nosniff'
    response.headers['Cache-Control']='private, no-store'
    return response


@app.route('/api/tutor-sessions/<int:session_id>/status')
@roles_required('learner','teacher','owner')
def tutor_session_status_api(session_id):
    c=get_db(); row=c.execute('SELECT * FROM tutor_sessions WHERE id=?',(session_id,)).fetchone()
    if not row: abort(404)
    if g.user['role']!='owner' and g.user['id'] not in (row['student_id'],row['tutor_id']): abort(403)
    row=refresh_session_lifecycle(c,session_id); c.commit()
    due=_utc_dt(row['lesson_ends_at']); expiry=_utc_dt(row['student_room_expires_at']); current=datetime.now(timezone.utc)
    is_tutor=g.user['id']==row['tutor_id']; is_student=g.user['id']==row['student_id']
    own_end=(row['tutor_end_at'] if is_tutor else row['student_end_at'] if is_student else '')
    room_access=(not own_end and row['status']=='in_progress' and row['pedagogical_stage']=='live' and due and current<due) if is_tutor else ((not own_end and row['pedagogical_stage'] in ('live','assessment','review') and expiry and current<expiry) if is_student else g.user['role']=='owner')
    return jsonify({'ok':True,'status':row['status'],'stage':row['pedagogical_stage'],'room_access':bool(room_access),'lesson_end':row['lesson_ends_at'],'resources_expire':row['student_room_expires_at'],'missing_requirements':session_pedagogy_check(c,session_id)})


# --- Appels audio/vidéo WebRTC : aucune piste média n'est envoyée ou stockée côté serveur. ---
def _live_call_context(context_type, context_id, user_id, include_candidates=True):
    """Authorize a call context and return its allowed invitees and navigation target."""
    c = get_db()
    context_type = str(context_type or '').strip().lower()
    try:
        context_id = int(context_id or 0)
    except (TypeError, ValueError):
        abort(400, 'Contexte d’appel invalide.')
    me = c.execute("SELECT id,display_name,role,status FROM users WHERE id=?", (user_id,)).fetchone()
    if not me or me['status'] != 'approved':
        abort(403)
    if context_type == 'community':
        if context_id not in (0,):
            abort(400, 'Contexte communautaire invalide.')
        key = 'community'
        candidates = c.execute("SELECT id,display_name,role FROM users WHERE status='approved' AND id<>? ORDER BY display_name LIMIT 200", (user_id,)).fetchall() if include_candidates else []
        return {'type': context_type, 'id': 0, 'key': key, 'title': 'Chat général', 'candidates': candidates,
                'notification_url': url_for('community')}
    if context_type == 'direct':
        target = c.execute("SELECT id,display_name,role FROM users WHERE id=? AND status='approved'", (context_id,)).fetchone()
        if not target or context_id == user_id:
            abort(404)
        low, high = sorted((int(user_id), int(context_id)))
        key = f'direct:{low}:{high}'
        return {'type': context_type, 'id': context_id, 'key': key, 'title': f'Conversation avec {target["display_name"]}',
                'candidates': [target], 'notification_url': url_for('direct_chat', user_id=context_id), 'target': target}
    if context_type == 'workspace':
        # Workspace id 0 is a reserved public practice room. Real tutor_workspaces use
        # positive auto-increment IDs, so this reuses the existing live_calls constraint
        # without a schema migration or a synthetic tutor/paid session.
        if context_id == 0:
            candidates = c.execute("SELECT id,display_name,role FROM users WHERE status='approved' AND id<>? ORDER BY display_name LIMIT 200", (user_id,)).fetchall() if include_candidates else []
            return {'type': 'workspace', 'id': 0, 'key': 'workspace:0', 'title': 'Salle de session test',
                    'candidates': candidates, 'notification_url': url_for('session_test_room')}
        workspace = c.execute("SELECT w.*,u.display_name AS tutor_name FROM tutor_workspaces w JOIN users u ON u.id=w.tutor_id WHERE w.id=? AND w.status='active'", (context_id,)).fetchone()
        if not workspace:
            abort(404)
        is_tutor = int(workspace['tutor_id']) == int(user_id)
        member = _workspace_member(c, context_id, user_id)
        verified = context_id in session.get('vc_workspace_verified', [])
        if not is_tutor and (not member or member['status'] != 'active' or not verified):
            abort(403)
        candidates = c.execute("SELECT id,display_name,role FROM users WHERE status='approved' AND (id=? OR id IN (SELECT user_id FROM tutor_workspace_members WHERE workspace_id=? AND status='active')) ORDER BY display_name", (workspace['tutor_id'], context_id)).fetchall() if include_candidates else []
        return {'type': context_type, 'id': context_id, 'key': f'workspace:{context_id}', 'title': workspace['name'],
                'candidates': [r for r in candidates if int(r['id']) != int(user_id)],
                'notification_url': url_for('workspace_detail', workspace_id=context_id)}
    if context_type == 'tutor_session':
        row = c.execute('SELECT * FROM tutor_sessions WHERE id=?', (context_id,)).fetchone()
        if not row or int(user_id) not in (int(row['student_id']), int(row['tutor_id'])):
            abort(404)
        due = _utc_dt(row['lesson_ends_at']) if row['lesson_ends_at'] else None
        own_end = row['student_end_at'] if int(user_id)==int(row['student_id']) else row['tutor_end_at']
        if own_end or row['status'] != 'in_progress' or row['pedagogical_stage'] != 'live' or not due or datetime.now(timezone.utc) >= due:
            abort(410, 'Les appels sont disponibles uniquement pendant une séance en direct.')
        other_id = int(row['tutor_id'] if int(user_id) == int(row['student_id']) else row['student_id'])
        other = c.execute("SELECT id,display_name,role FROM users WHERE id=? AND status='approved'", (other_id,)).fetchone() if include_candidates else None
        return {'type': context_type, 'id': context_id, 'key': f'tutor_session:{context_id}', 'title': f'Séance : {row["subject"]}',
                'candidates': [other] if other else [], 'notification_url': url_for('tutor_sessions') + f'#session-{context_id}',
                'session': row}
    abort(400, 'Type de contexte d’appel inconnu.')


def _live_iso_seconds(raw_start, raw_end=None):
    start = utc_datetime(raw_start)
    if not start:
        return 0
    end = utc_datetime(raw_end, datetime.now(timezone.utc))
    return max(0, int((end - start).total_seconds()))


def _live_call_dict(c, call, viewer_id):
    if not call:
        return None
    item = {key: call[key] for key in call.keys()}
    rows = c.execute('''SELECT p.call_id,p.user_id,p.status,p.invited_at,p.responded_at,p.joined_at,p.last_seen_at,p.left_at,p.duration_seconds,
                               u.display_name,u.role,u.is_verified,EXISTS(SELECT 1 FROM user_profile_photos ph WHERE ph.user_id=u.id) AS has_profile_photo
                        FROM live_call_participants p JOIN users u ON u.id=p.user_id
                        WHERE p.call_id=? ORDER BY CASE WHEN p.user_id=? THEN 0 ELSE 1 END,u.display_name''',
                     (call['id'], viewer_id)).fetchall()
    active_supervisors = {int(r['supervisor_id']) for r in c.execute(
        "SELECT supervisor_id FROM live_call_supervision WHERE call_id=? AND status='active'", (call['id'],)).fetchall()}
    roster = []
    now_text = now()
    for p in rows:
        person = {key: p[key] for key in p.keys()}
        person['is_supervisor'] = int(person['user_id']) in active_supervisors
        if person['status'] == 'joined' and call['started_at']:
            person['live_duration_seconds'] = _live_iso_seconds(max(str(call['started_at'] or ''), str(person['joined_at'] or '')), now_text)
        elif person['status'] == 'joined':
            person['live_duration_seconds'] = 0
        else:
            person['live_duration_seconds'] = int(person['duration_seconds'] or 0)
        roster.append(person)
    item['participants'] = roster
    item['duration_seconds'] = int(call['duration_seconds'] or 0) if call['status'] == 'ended' else _live_iso_seconds(call['started_at'], now_text) if call['started_at'] else 0
    mine = next((p for p in roster if int(p['user_id']) == int(viewer_id)), None)
    item['my_status'] = mine['status'] if mine else None
    return item


def _live_call_refresh(c, call_id, touched_user_id=None):
    """Expire unanswered invitations and disconnect participants whose browser vanished."""
    call = c.execute('SELECT * FROM live_calls WHERE id=?', (call_id,)).fetchone()
    if not call or call['status'] == 'ended':
        return call
    current = datetime.now(timezone.utc)
    stamp = current.isoformat(timespec='seconds')
    if call['status'] == 'ringing' and _live_iso_seconds(call['created_at'], stamp) >= 600:
        _live_call_end(c, call_id, reason='Invitation sans réponse (10 minutes).')
        return c.execute('SELECT * FROM live_calls WHERE id=?', (call_id,)).fetchone()
    if call['status'] == 'active':
        stale_cutoff = (current - timedelta(minutes=5)).isoformat(timespec='seconds')
        stale = c.execute("SELECT * FROM live_call_participants WHERE call_id=? AND status='joined' AND user_id<>? AND (last_seen_at='' OR last_seen_at<?)",
                          (call_id, touched_user_id or -1, stale_cutoff)).fetchall()
        for participant in stale:
            duration = _live_iso_seconds(max(str(call['started_at'] or ''), str(participant['joined_at'] or '')) if call['started_at'] else participant['joined_at'], stamp)
            c.execute("UPDATE live_call_participants SET status='left',left_at=?,duration_seconds=? WHERE call_id=? AND user_id=? AND status='joined'",
                      (stamp, duration, call_id, participant['user_id']))
            c.execute("UPDATE live_call_supervision SET status='ended',ended_at=? WHERE call_id=? AND supervisor_id=? AND status='active'",
                      (stamp, call_id, participant['user_id']))
        joined = c.execute("""SELECT COUNT(*) FROM live_call_participants p WHERE p.call_id=? AND p.status='joined'
            AND NOT EXISTS (SELECT 1 FROM live_call_supervision s WHERE s.call_id=p.call_id AND s.supervisor_id=p.user_id AND s.status='active')""", (call_id,)).fetchone()[0]
        if int(joined or 0) == 0:
            _live_call_end(c, call_id, reason='Tous les participants ont quitté l’appel.')
    return c.execute('SELECT * FROM live_calls WHERE id=?', (call_id,)).fetchone()


def _live_call_end(c, call_id, reason='Appel terminé.'):
    call = c.execute('SELECT * FROM live_calls WHERE id=?', (call_id,)).fetchone()
    if not call or call['status'] == 'ended':
        return
    stamp = now()
    overall_duration = _live_iso_seconds(call['started_at'], stamp) if call['started_at'] else 0
    rows = c.execute("SELECT * FROM live_call_participants WHERE call_id=? AND status IN ('joined','invited','postponed')", (call_id,)).fetchall()
    for p in rows:
        # Invited/postponed attendees remain identifiable as such in the history. Only a
        # participant who actually joined becomes 'left'; an unanswered invite is not a leave.
        duration = (_live_iso_seconds(max(str(call['started_at'] or ''), str(p['joined_at'] or '')), stamp)
                    if p['status'] == 'joined' and call['started_at'] else
                    (int(p['duration_seconds'] or 0) if p['status'] != 'joined' else 0))
        final_status = 'left' if p['status'] == 'joined' else p['status']
        left_at = stamp if p['status'] == 'joined' else (p['left_at'] or '')
        c.execute("UPDATE live_call_participants SET status=?,left_at=?,duration_seconds=? WHERE call_id=? AND user_id=?", (final_status, left_at, duration, call_id, p['user_id']))
    c.execute("UPDATE live_calls SET status='ended',ended_at=?,duration_seconds=? WHERE id=?", (stamp, overall_duration, call_id))
    c.execute("UPDATE live_call_supervision SET status='ended',ended_at=? WHERE call_id=? AND status='active'", (stamp, call_id))
    # Signalling packets contain connection metadata, not recordings. Delete them when the call is over.
    c.execute('DELETE FROM live_call_signals WHERE call_id=?', (call_id,))
    c.execute('DELETE FROM live_call_annotations WHERE call_id=?', (call_id,))
    c.execute('DELETE FROM live_call_chat_messages WHERE call_id=?', (call_id,))
    log_action('live_call_ended', 'live_call', call_id, f'mode={call["media_mode"]}; duration_seconds={overall_duration}; reason={reason[:160]}')


def _live_call_context_history(c, context, viewer_id):
    if context['type'] == 'direct':
        rows = c.execute('''SELECT * FROM live_calls WHERE context_type='direct' AND context_key=?
                            AND EXISTS(SELECT 1 FROM live_call_participants p WHERE p.call_id=live_calls.id AND p.user_id=?)
                            ORDER BY id DESC LIMIT 8''', (context['key'], viewer_id)).fetchall()
    elif context['type'] == 'community':
        rows = c.execute('''SELECT * FROM live_calls WHERE context_type='community'
                            AND EXISTS(SELECT 1 FROM live_call_participants p WHERE p.call_id=live_calls.id AND p.user_id=?)
                            ORDER BY id DESC LIMIT 8''', (viewer_id,)).fetchall()
    else:
        rows = c.execute('''SELECT * FROM live_calls WHERE context_type=? AND context_id=?
                            AND EXISTS(SELECT 1 FROM live_call_participants p WHERE p.call_id=live_calls.id AND p.user_id=?)
                            ORDER BY id DESC LIMIT 8''', (context['type'], context['id'], viewer_id)).fetchall()
    history = []
    for row in rows:
        item = _live_call_dict(c, row, viewer_id)
        if item:
            item['participants_summary'] = ', '.join(p['display_name'] for p in item['participants'])
            history.append(item)
    return history


def _live_call_get_active(c, context, viewer_id):
    if context['type'] == 'direct':
        row = c.execute('''SELECT lc.* FROM live_calls lc JOIN live_call_participants p ON p.call_id=lc.id
                           WHERE lc.context_type='direct' AND lc.context_key=? AND lc.status IN ('ringing','active') AND p.user_id=?
                           ORDER BY lc.id DESC LIMIT 1''', (context['key'], viewer_id)).fetchone()
    elif context['type'] == 'community':
        row = c.execute('''SELECT lc.* FROM live_calls lc JOIN live_call_participants p ON p.call_id=lc.id
                           WHERE lc.context_type='community' AND lc.status IN ('ringing','active') AND p.user_id=?
                           ORDER BY lc.id DESC LIMIT 1''', (viewer_id,)).fetchone()
    else:
        row = c.execute('''SELECT lc.* FROM live_calls lc JOIN live_call_participants p ON p.call_id=lc.id
                           WHERE lc.context_type=? AND lc.context_id=? AND lc.status IN ('ringing','active') AND p.user_id=?
                           ORDER BY lc.id DESC LIMIT 1''', (context['type'], context['id'], viewer_id)).fetchone()
    if row:
        row = _live_call_refresh(c, row['id'], touched_user_id=viewer_id)
        if row and row['status'] in ('ringing', 'active'):
            part = c.execute('SELECT status FROM live_call_participants WHERE call_id=? AND user_id=?', (row['id'], viewer_id)).fetchone()
            if part and part['status'] in ('invited','postponed','joined'):
                return row
    return None


def _fallback_ice_servers():
    return [
        {'urls': ['stun:stun.cloudflare.com:3478']},
        {'urls': ['stun:stun.l.google.com:19302', 'stun:stun1.l.google.com:19302']},
    ]


def _metered_openrelay_ice_servers(user_id):
    """Fetch Metered Open Relay ICE servers; keep the API key on the server."""
    if not METERED_APP_NAME or not METERED_TURN_API_KEY:
        return None
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]{1,61}[a-z0-9]', METERED_APP_NAME):
        raise RuntimeError('Le nom d’application Metered est invalide.')
    cache_key = int(user_id)
    now_ts = time.time()
    with _TURN_ICE_CACHE_LOCK:
        cached = _TURN_ICE_CACHE.get(cache_key)
        if cached and cached[0] > now_ts + 30:
            return cached[1]
    query = urlencode({'apiKey': METERED_TURN_API_KEY})
    endpoint = f'https://{METERED_APP_NAME}.metered.live/api/v1/turn/credentials?{query}'
    req = Request(endpoint, headers={'Accept': 'application/json'}, method='GET')
    with urlopen(req, timeout=10) as response:
        result = json.loads(response.read(256 * 1024).decode('utf-8'))
    servers = result if isinstance(result, list) else (result.get('iceServers') if isinstance(result, dict) else None)
    if not isinstance(servers, list) or not servers:
        raise RuntimeError('Metered Open Relay a renvoyé une liste ICE invalide.')
    normalized = []
    has_turn = False
    for item in servers:
        if not isinstance(item, dict) or 'urls' not in item:
            continue
        urls = item['urls'] if isinstance(item['urls'], list) else [item['urls']]
        urls = [str(value) for value in urls if isinstance(value, str)]
        if not urls:
            continue
        entry = {'urls': urls if isinstance(item['urls'], list) else urls[0]}
        if item.get('username') is not None:
            entry['username'] = str(item['username'])
        credential = item.get('credential', item.get('password'))
        if credential is not None:
            entry['credential'] = str(credential)
        if any(value.startswith(('turn:', 'turns:')) for value in urls):
            has_turn = has_turn or bool(entry.get('username') and entry.get('credential'))
        normalized.append(entry)
    if not normalized or not has_turn:
        raise RuntimeError('Metered Open Relay n’a pas fourni de relais TURN avec identifiants utilisables.')
    with _TURN_ICE_CACHE_LOCK:
        _TURN_ICE_CACHE[cache_key] = (now_ts + 600, normalized)
        if len(_TURN_ICE_CACHE) > 5000:
            for key, value in list(_TURN_ICE_CACHE.items()):
                if value[0] <= now_ts:
                    _TURN_ICE_CACHE.pop(key, None)
    return normalized


def _expressturn_ice_servers():
    """Build ExpressTURN ICE configuration from server-side long-term credentials.

    These credentials must be considered public to authenticated app users because
    WebRTC clients need them. Use only with trusted/approved campus accounts and
    rotate them if exposed. The Premium shared-secret mode would allow short-lived
    credentials, but is not available in the user's free-plan screenshot.
    """
    if not (EXPRESSTURN_USERNAME and EXPRESSTURN_PASSWORD):
        return None
    # Accept only host:port values; do not allow arbitrary URLs or query strings.
    if not re.fullmatch(r'[A-Za-z0-9.-]{1,253}:\d{2,5}', EXPRESSTURN_SERVER):
        raise RuntimeError('EXPRESSTURN_SERVER doit être au format hôte:port.')
    host, port = EXPRESSTURN_SERVER.rsplit(':', 1)
    if not host or not (1 <= int(port) <= 65535):
        raise RuntimeError('Adresse ExpressTURN invalide.')
    endpoint = f'{host}:{port}'
    return _fallback_ice_servers() + [
        {
            'urls': [
                f'turn:{endpoint}?transport=udp',
                f'turn:{endpoint}?transport=tcp',
            ],
            'username': EXPRESSTURN_USERNAME,
            'credential': EXPRESSTURN_PASSWORD,
        }
    ]


@app.route('/meeting/<int:call_id>')
@login_required
def meeting_room(call_id):
    'Dedicated, participant-only meeting view, separated from chat/course chrome.'
    c = get_db()
    call = c.execute('SELECT * FROM live_calls WHERE id=?', (call_id,)).fetchone()
    member = c.execute('SELECT status FROM live_call_participants WHERE call_id=? AND user_id=?',
                       (call_id, int(g.user['id']))).fetchone()
    if not call:
        flash('Cette réunion n’est plus disponible. Tu as été redirigé vers le tableau de bord.', 'info')
        return redirect(url_for('dashboard'))
    if not member or member['status'] not in ('invited', 'postponed', 'joined'):
        flash('Tu as quitté cette réunion ou ton invitation n’est plus active.', 'info')
        return redirect(url_for('dashboard'))
    if call['status'] == 'ended':
        flash('Cette réunion est terminée.', 'info')
        return redirect(url_for('dashboard'))
    if call['context_type'] == 'direct':
        other = c.execute('SELECT user_id FROM live_call_participants WHERE call_id=? AND user_id<>? ORDER BY user_id LIMIT 1',
                          (call_id, int(g.user['id']))).fetchone()
        if not other:
            abort(404)
        context_id = int(other['user_id'])
    else:
        context_id = int(call['context_id'] or 0)
    context = _live_call_context(call['context_type'], context_id, g.user['id'], include_candidates=True)
    c.commit()
    return render_template('meeting_room.html',
                           meeting_call_id=call_id,
                           context_return_url=url_for('dashboard'),
                           meeting_title=context.get('title', 'Réunion KALYTRON'),
                           live_call_context_type=context['type'],
                           live_call_context_id=context['id'],
                           live_call_candidates=context.get('candidates', []),
                           meeting_page=True)


@app.route('/api/live-calls/ice-servers')
@login_required
def live_call_ice_servers_api():
    """Issue TURN ICE configuration only to an authenticated campus account."""
    response_data = {
        'ok': True,
        'provider': 'stun-fallback',
        'iceServers': _fallback_ice_servers(),
        'turn_configured': False,
    }
    if EXPRESSTURN_USERNAME or EXPRESSTURN_PASSWORD:
        try:
            servers = _expressturn_ice_servers()
            if servers:
                response_data.update({
                    'provider': 'expressturn',
                    'iceServers': servers,
                    'turn_configured': True,
                })
            else:
                response_data['turn_error'] = 'Configure EXPRESSTURN_USERNAME et EXPRESSTURN_PASSWORD dans Render.'
        except (ValueError, TypeError, RuntimeError) as exc:
            app.logger.warning('ExpressTURN configuration rejected (%s)', type(exc).__name__)
            response_data['turn_error'] = 'La configuration ExpressTURN est incomplète ou invalide.'
    elif METERED_APP_NAME and METERED_TURN_API_KEY:
        try:
            servers = _metered_openrelay_ice_servers(g.user['id'])
            if servers:
                response_data.update({
                    'provider': 'metered-openrelay',
                    'iceServers': servers,
                    'turn_configured': True,
                })
        except (HTTPError, URLError, TimeoutError, OSError, ValueError, TypeError, RuntimeError) as exc:
            app.logger.warning('Metered Open Relay credential fetch failed (%s)', type(exc).__name__)
            response_data['turn_error'] = 'Le relais TURN Metered est temporairement indisponible.'
    else:
        response_data['turn_error'] = 'Configure ExpressTURN ou Metered dans les variables d’environnement de Render.'
    response = jsonify(response_data)
    response.headers['Cache-Control'] = 'no-store, private'
    response.headers['Pragma'] = 'no-cache'
    return response


@app.route('/api/live-calls/context', methods=['GET', 'POST'])
@login_required
def live_call_context_api():
    c = get_db()
    data = request.get_json(silent=True) or {} if request.method == 'POST' else {}
    context_type = data.get('context_type') if request.method == 'POST' else request.args.get('context_type')
    context_id = data.get('context_id') if request.method == 'POST' else request.args.get('context_id', '0')
    context = _live_call_context(context_type, context_id, g.user['id'], include_candidates=(request.method == 'POST'))
    if request.method == 'GET':
        active = _live_call_get_active(c, context, g.user['id'])
        c.commit()
        history = _live_call_context_history(c, context, g.user['id'])
        return jsonify({'ok': True, 'call': _live_call_dict(c, active, g.user['id']) if active else None, 'history': history})

    mode = str(data.get('media_mode', 'audio')).lower()
    if mode not in ('audio','video'):
        return jsonify({'ok': False, 'error': 'Choisis un appel audio ou vidéo.'}), 400
    requested = data.get('invite_user_ids', [])
    if not isinstance(requested, list):
        return jsonify({'ok': False, 'error': 'La liste des participants est invalide.'}), 400
    try:
        invite_ids = sorted(set(int(x) for x in requested))
    except (TypeError, ValueError):
        return jsonify({'ok': False, 'error': 'Un identifiant de participant est invalide.'}), 400
    invite_ids = [x for x in invite_ids if x != int(g.user['id'])]
    if not invite_ids:
        return jsonify({'ok': False, 'error': 'Choisis au moins une personne à inviter.'}), 400
    if len(invite_ids) > 5:
        return jsonify({'ok': False, 'error': 'Un appel peut réunir au maximum 6 personnes, toi compris.'}), 400
    allowed = {int(r['id']) for r in context['candidates']}
    if not set(invite_ids).issubset(allowed):
        return jsonify({'ok': False, 'error': 'Une personne sélectionnée n’a pas accès à ce salon.'}), 403

    # Avoid overlapping calls for the same users; this also keeps mesh WebRTC resources manageable.
    all_user_ids = [int(g.user['id'])] + invite_ids
    for uid in all_user_ids:
        busy = c.execute('''SELECT lc.id FROM live_call_participants lp JOIN live_calls lc ON lc.id=lp.call_id
                            WHERE lp.user_id=? AND lp.status IN ('invited','postponed','joined') AND lc.status IN ('ringing','active') LIMIT 1''', (uid,)).fetchone()
        if busy:
            active = c.execute('SELECT * FROM live_calls WHERE id=?', (busy['id'],)).fetchone()
            if uid == int(g.user['id']):
                same_context = bool(active and active['context_type'] == context['type'] and (
                    (context['type'] == 'direct' and active['context_key'] == context['key']) or
                    (context['type'] != 'direct' and int(active['context_id']) == int(context['id']))))
                if same_context:
                    return jsonify({'ok': True, 'call': _live_call_dict(c, active, g.user['id']), 'already_active': True})
                return jsonify({'ok': False, 'error': 'Tu es déjà dans un autre appel ou tu as une invitation en attente. Termine-le avant d’en lancer un nouveau.'}), 409
            person = c.execute('SELECT display_name FROM users WHERE id=?', (uid,)).fetchone()
            return jsonify({'ok': False, 'error': f'{person["display_name"] if person else "Un participant"} participe déjà à un appel ou a une invitation en attente.'}), 409

    stamp = now()
    cur = c.execute('''INSERT INTO live_calls(context_type,context_id,context_key,initiator_id,media_mode,status,created_at,started_at,ended_at,duration_seconds)
                        VALUES(?,?,?,?,?,'ringing',?,'','',0)''',
                    (context['type'], context['id'], context['key'], g.user['id'], mode, stamp))
    call_id = cur.lastrowid
    if context['type'] in ('community','workspace','tutor_session'):
        c.execute('UPDATE live_calls SET context_key=? WHERE id=?', (f'{context["type"]}:{context["id"]}:call:{call_id}', call_id))
    c.execute('''INSERT INTO live_call_participants(call_id,user_id,status,invited_at,responded_at,joined_at,last_seen_at,left_at,duration_seconds)
                 VALUES(?,?,'joined',?,?,? ,?,'',0)''', (call_id, g.user['id'], stamp, stamp, stamp, stamp))
    for uid in invite_ids:
        c.execute("INSERT INTO live_call_participants(call_id,user_id,status,invited_at,responded_at,joined_at,last_seen_at,left_at,duration_seconds) VALUES(?,?,'invited',?,'','','','',0)", (call_id, uid, stamp))
        create_notification(c, uid, 'live_call_invite', 'Appel audio/vidéo entrant',
                            f'{g.user["display_name"]} t’invite à un appel {"vidéo" if mode == "video" else "audio"}. Choisis de participer ou de remettre à plus tard.',
                            context['notification_url'], f'live-call:{call_id}:{uid}')
    log_action('live_call_created', 'live_call', call_id, f'context={context["type"]}; mode={mode}; invitations={len(invite_ids)}')
    c.commit()
    call = c.execute('SELECT * FROM live_calls WHERE id=?', (call_id,)).fetchone()
    return jsonify({'ok': True, 'call': _live_call_dict(c, call, g.user['id']), 'already_active': False}), 201


@app.route('/api/live-calls/<int:call_id>/respond', methods=['POST'])
@login_required
def live_call_respond_api(call_id):
    c = get_db(); data = request.get_json(silent=True) or {}; action = str(data.get('action','')).lower()
    if action not in ('join','later'):
        return jsonify({'ok': False, 'error': 'Choix de réponse invalide.'}), 400
    call = c.execute('SELECT * FROM live_calls WHERE id=?', (call_id,)).fetchone()
    participant = c.execute('SELECT * FROM live_call_participants WHERE call_id=? AND user_id=?', (call_id, g.user['id'])).fetchone()
    if not call or not participant: abort(404)
    call = _live_call_refresh(c, call_id, touched_user_id=g.user['id'])
    if not call or call['status'] not in ('ringing','active'):
        c.commit(); return jsonify({'ok': False, 'error': 'Cet appel est déjà terminé.'}), 410
    if participant['status'] not in ('invited','postponed','joined'):
        return jsonify({'ok': False, 'error': 'Cette invitation n’est plus disponible.'}), 403
    stamp = now()
    if action == 'later':
        if participant['status'] != 'joined':
            c.execute("UPDATE live_call_participants SET status='postponed',responded_at=?,last_seen_at=? WHERE call_id=? AND user_id=?", (stamp, stamp, call_id, g.user['id']))
        c.commit()
        return jsonify({'ok': True, 'action': 'later', 'call': _live_call_dict(c, c.execute('SELECT * FROM live_calls WHERE id=?',(call_id,)).fetchone(), g.user['id'])})
    if participant['status'] != 'joined':
        c.execute("UPDATE live_call_participants SET status='joined',responded_at=?,joined_at=?,last_seen_at=?,left_at='',duration_seconds=0 WHERE call_id=? AND user_id=?", (stamp, stamp, stamp, call_id, g.user['id']))
    joined_count = c.execute("""SELECT COUNT(*) FROM live_call_participants p WHERE p.call_id=? AND p.status='joined'
        AND NOT EXISTS (SELECT 1 FROM live_call_supervision s WHERE s.call_id=p.call_id AND s.supervisor_id=p.user_id AND s.status='active')""", (call_id,)).fetchone()[0]
    if int(joined_count or 0) >= 2:
        c.execute("UPDATE live_calls SET status='active',started_at=CASE WHEN started_at='' THEN ? ELSE started_at END WHERE id=?", (stamp, call_id))
    c.commit()
    return jsonify({'ok': True, 'action': 'join', 'call': _live_call_dict(c, c.execute('SELECT * FROM live_calls WHERE id=?',(call_id,)).fetchone(), g.user['id'])})


@app.route('/api/live-calls/<int:call_id>/signals', methods=['GET','POST'])
@login_required
def live_call_signals_api(call_id):
    c = get_db()
    call = c.execute('SELECT * FROM live_calls WHERE id=?', (call_id,)).fetchone()
    participant = c.execute('SELECT * FROM live_call_participants WHERE call_id=? AND user_id=?', (call_id, g.user['id'])).fetchone()
    if not call or not participant: abort(404)
    call = _live_call_refresh(c, call_id, touched_user_id=g.user['id'])
    if not call or call['status'] == 'ended':
        c.commit(); return jsonify({'ok': True, 'ended': True, 'call': _live_call_dict(c, call, g.user['id']), 'signals': [], 'next_id': 0})
    if participant['status'] != 'joined':
        return jsonify({'ok': False, 'error': 'Rejoins l’appel avant d’accéder à sa signalisation.'}), 403
    stamp = now()
    # A signalling poll doubles as a lightweight heartbeat, but one write per
    # second is unnecessary. Ten-second heartbeats are comfortably below the
    # five-minute stale-participant threshold and reduce database/notification
    # load substantially during active calls.
    heartbeat_cutoff = (datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat(timespec='seconds')
    c.execute("""UPDATE live_call_participants SET last_seen_at=?
                 WHERE call_id=? AND user_id=? AND status='joined'
                   AND (last_seen_at='' OR last_seen_at<?)""",
              (stamp, call_id, g.user['id'], heartbeat_cutoff))
    if request.method == 'POST':
        data = request.get_json(silent=True) or {}; kind = str(data.get('type','')).lower(); recipient_id = data.get('recipient_id')
        if kind not in ('offer','answer','candidate'):
            return jsonify({'ok': False, 'error': 'Signal de connexion invalide.'}), 400
        try: recipient_id = int(recipient_id)
        except (TypeError, ValueError): return jsonify({'ok': False, 'error': 'Destinataire invalide.'}), 400
        target = c.execute("SELECT status FROM live_call_participants WHERE call_id=? AND user_id=?", (call_id, recipient_id)).fetchone()
        if not target or target['status'] != 'joined' or recipient_id == int(g.user['id']):
            return jsonify({'ok': False, 'error': 'Ce participant n’est pas connecté à l’appel.'}), 403
        payload = data.get('payload', {})
        if not isinstance(payload, dict): return jsonify({'ok': False, 'error': 'Signal incomplet.'}), 400
        encoded = json.dumps(payload, separators=(',',':'))
        if len(encoded) > 65000: return jsonify({'ok': False, 'error': 'Signal WebRTC trop volumineux.'}), 413
        cur = c.execute('INSERT INTO live_call_signals(call_id,sender_id,recipient_id,signal_type,payload_json,created_at) VALUES(?,?,?,?,?,?)',
                        (call_id, g.user['id'], recipient_id, kind, encoded, stamp))
        c.commit()
        return jsonify({'ok': True, 'id': cur.lastrowid}), 201
    try: after_id = max(0, int(request.args.get('after_id','0')))
    except ValueError: after_id = 0
    rows = c.execute('''SELECT id,sender_id,recipient_id,signal_type,payload_json,created_at FROM live_call_signals
                        WHERE call_id=? AND recipient_id=? AND id>? ORDER BY id LIMIT 120''',
                     (call_id, g.user['id'], after_id)).fetchall()
    signals = []
    for row in rows:
        try: payload = json.loads(row['payload_json'])
        except (TypeError, ValueError): payload = {}
        signals.append({'id': row['id'], 'sender_id': row['sender_id'], 'type': row['signal_type'], 'payload': payload})
    c.commit()
    current = c.execute('SELECT * FROM live_calls WHERE id=?', (call_id,)).fetchone()
    return jsonify({'ok': True, 'ended': False, 'call': _live_call_dict(c, current, g.user['id']), 'signals': signals,
                    'next_id': max([after_id] + [r['id'] for r in rows])})


@app.route('/api/live-calls/<int:call_id>/annotations', methods=['GET', 'POST'])
@login_required
def live_call_annotations_api(call_id):
    """Exchange short-lived whiteboard strokes between participants in a live call."""
    c = get_db()
    call = c.execute('SELECT * FROM live_calls WHERE id=?', (call_id,)).fetchone()
    participant = c.execute("SELECT status FROM live_call_participants WHERE call_id=? AND user_id=?", (call_id, g.user['id'])).fetchone()
    if not call or not participant:
        abort(404)
    call = _live_call_refresh(c, call_id, touched_user_id=g.user['id'])
    if not call or call['status'] == 'ended':
        c.commit()
        return jsonify({'ok': True, 'ended': True, 'annotations': [], 'next_id': 0})
    if participant['status'] != 'joined':
        return jsonify({'ok': False, 'error': 'Rejoins la session avant d’utiliser le tableau d’annotation.'}), 403

    if request.method == 'POST':
        data = request.get_json(silent=True) or {}
        kind = str(data.get('kind', '')).lower()
        payload = data.get('payload', {})
        if not isinstance(payload, dict):
            return jsonify({'ok': False, 'error': 'Données d’annotation invalides.'}), 400
        if kind == 'stroke':
            tool = str(payload.get('tool', 'pen')).lower()
            color = str(payload.get('color', '#e63946'))
            points = payload.get('points')
            try:
                width = float(payload.get('width', 3))
            except (TypeError, ValueError):
                width = 3
            if tool not in {'pen', 'marker', 'eraser', 'line', 'arrow'} or not re.fullmatch(r'#[0-9a-fA-F]{6}', color) or not (1 <= width <= 18):
                return jsonify({'ok': False, 'error': 'Outil ou paramètres de tracé non valides.'}), 400
            if not isinstance(points, list) or len(points) < 2 or len(points) > 500:
                return jsonify({'ok': False, 'error': 'Le tracé doit contenir entre 2 et 500 points.'}), 400
            clean_points = []
            for point in points:
                if not isinstance(point, dict):
                    return jsonify({'ok': False, 'error': 'Coordonnées de tracé invalides.'}), 400
                try:
                    x, y = float(point.get('x')), float(point.get('y'))
                except (TypeError, ValueError):
                    return jsonify({'ok': False, 'error': 'Coordonnées de tracé invalides.'}), 400
                if not (math.isfinite(x) and math.isfinite(y) and 0 <= x <= 1 and 0 <= y <= 1):
                    return jsonify({'ok': False, 'error': 'Coordonnées hors de la zone de présentation.'}), 400
                clean_points.append({'x': x, 'y': y})
            safe_payload = {'tool': tool, 'color': color, 'width': width, 'points': clean_points}
            annotation_type = 'stroke'
        elif kind == 'text':
            text_value = str(payload.get('text', '')).strip()[:180]
            color = str(payload.get('color', '#e63946'))
            try:
                x, y = float(payload.get('x')), float(payload.get('y'))
                size = float(payload.get('size', 22))
            except (TypeError, ValueError):
                return jsonify({'ok': False, 'error': 'Texte ou position non valide.'}), 400
            if (not text_value or not re.fullmatch(r'#[0-9a-fA-F]{6}', color) or
                    not (math.isfinite(x) and math.isfinite(y) and 0 <= x <= 1 and 0 <= y <= 1) or
                    not (12 <= size <= 64)):
                return jsonify({'ok': False, 'error': 'Texte, couleur ou position hors limites.'}), 400
            safe_payload = {'text': text_value, 'color': color, 'x': x, 'y': y, 'size': size}
            annotation_type = 'text'
        elif kind in {'clear', 'undo', 'share_start', 'share_stop'}:
            if kind in {'share_start', 'share_stop'}:
                is_public_test_room = call['context_type'] == 'workspace' and int(call['context_id']) == 0
                is_authorized_tutor_session = call['context_type'] == 'tutor_session' and g.user['role'] in {'teacher', 'admin', 'owner'}
                if not (is_public_test_room or is_authorized_tutor_session):
                    return jsonify({'ok': False, 'error': 'Le partage d’écran n’est pas autorisé dans ce contexte.'}), 403
            safe_payload = {}
            annotation_type = kind
        else:
            return jsonify({'ok': False, 'error': 'Type d’annotation inconnu.'}), 400

        encoded = json.dumps(safe_payload, separators=(',', ':'))
        if len(encoded) > 55000:
            return jsonify({'ok': False, 'error': 'Le tracé est trop volumineux.'}), 413
        stamp = now()
        recipients = c.execute("SELECT COUNT(*) FROM live_call_participants WHERE call_id=? AND status='joined' AND user_id<>?", (call_id, g.user['id'])).fetchone()[0]
        inserted = c.execute('INSERT INTO live_call_annotations(call_id,sender_id,annotation_type,payload_json,created_at) VALUES(?,?,?,?,?)',
                              (call_id, g.user['id'], annotation_type, encoded, stamp))
        event_id = int(inserted.lastrowid or 0)
        c.commit()
        return jsonify({'ok': True, 'id': event_id, 'sent_to': int(recipients or 0)}), 201

    try:
        after_id = max(0, int(request.args.get('after_id', '0')))
    except (TypeError, ValueError):
        after_id = 0
    rows = c.execute("SELECT id,sender_id,annotation_type,payload_json,created_at FROM live_call_annotations WHERE call_id=? AND id>? ORDER BY id LIMIT 300",
                     (call_id, after_id)).fetchall()
    items = []
    for row in rows:
        try:
            payload = json.loads(row['payload_json'] or '{}')
        except (TypeError, ValueError):
            payload = {}
        items.append({'id': int(row['id']), 'sender_id': int(row['sender_id']), 'kind': row['annotation_type'], 'payload': payload})
    c.commit()
    return jsonify({'ok': True, 'ended': False, 'annotations': items, 'next_id': max([after_id] + [int(row['id']) for row in rows])})


@app.route('/api/live-calls/<int:call_id>/chat', methods=['GET', 'POST'])
@login_required
def live_call_chat_api(call_id):
    """Ephemeral text chat available only to joined meeting participants."""
    c = get_db()
    call = c.execute('SELECT * FROM live_calls WHERE id=?', (call_id,)).fetchone()
    participant = c.execute("SELECT status FROM live_call_participants WHERE call_id=? AND user_id=?", (call_id, g.user['id'])).fetchone()
    if not call or not participant:
        abort(404)
    call = _live_call_refresh(c, call_id, touched_user_id=g.user['id'])
    if not call or call['status'] == 'ended':
        c.commit()
        return jsonify({'ok': True, 'ended': True, 'messages': [], 'next_id': 0})
    if participant['status'] != 'joined':
        return jsonify({'ok': False, 'error': 'Rejoins la réunion pour accéder au chat.'}), 403
    if request.method == 'POST':
        data = request.get_json(silent=True) or {}
        message = str(data.get('message', '')).strip()
        if not message:
            return jsonify({'ok': False, 'error': 'Écris un message avant de l’envoyer.'}), 400
        if len(message) > 2000:
            return jsonify({'ok': False, 'error': 'Le message est limité à 2 000 caractères.'}), 413
        stamp = now()
        cur = c.execute('INSERT INTO live_call_chat_messages(call_id,sender_id,message,created_at) VALUES(?,?,?,?)',
                        (call_id, g.user['id'], message, stamp))
        c.commit()
        sender = c.execute("""SELECT u.display_name,u.is_verified,
            EXISTS(SELECT 1 FROM user_profile_photos ph WHERE ph.user_id=u.id) AS has_profile_photo
            FROM users u WHERE u.id=?""", (g.user['id'],)).fetchone()
        return jsonify({'ok': True, 'message': {'id': int(cur.lastrowid), 'sender_id': int(g.user['id']),
            'display_name': sender['display_name'] if sender else g.user['display_name'],
            'is_verified': bool(sender['is_verified']) if sender else False,
            'has_profile_photo': bool(sender['has_profile_photo']) if sender else False,
            'message': message, 'created_at': stamp}}), 201
    try:
        after_id = max(0, int(request.args.get('after_id', '0')))
    except (TypeError, ValueError):
        after_id = 0
    rows = c.execute("""SELECT m.id,m.sender_id,m.message,m.created_at,u.display_name,u.is_verified,
        EXISTS(SELECT 1 FROM user_profile_photos ph WHERE ph.user_id=u.id) AS has_profile_photo
        FROM live_call_chat_messages m JOIN users u ON u.id=m.sender_id
        WHERE m.call_id=? AND m.id>? ORDER BY m.id LIMIT 100""", (call_id, after_id)).fetchall()
    messages = [{key: row[key] for key in row.keys()} for row in rows]
    return jsonify({'ok': True, 'ended': False, 'messages': messages,
                    'next_id': max([after_id] + [int(row['id']) for row in rows])})


@app.route('/api/live-calls/<int:call_id>/leave', methods=['POST'])
@login_required
def live_call_leave_api(call_id):
    c = get_db(); data = request.get_json(silent=True) or {}; call = c.execute('SELECT * FROM live_calls WHERE id=?',(call_id,)).fetchone()
    participant = c.execute('SELECT * FROM live_call_participants WHERE call_id=? AND user_id=?',(call_id,g.user['id'])).fetchone()
    # Idempotent leave: stale tabs, double-clicks and already-closed calls must not
    # turn a successful local exit into an HTTP 404.
    if not call: return jsonify({'ok': True, 'ended': True, 'already_closed': True})
    if not participant: return jsonify({'ok': True, 'ended': call['status'] == 'ended', 'already_left': True})
    if call['status'] == 'ended': return jsonify({'ok': True, 'ended': True})
    stamp = now()
    end_call = bool(data.get('end_call')) and int(call['initiator_id']) == int(g.user['id'])
    if end_call:
        _live_call_end(c, call_id, reason='Fin explicite par la personne ayant lancé l’appel.')
    else:
        duration = (_live_iso_seconds(max(str(call['started_at'] or ''), str(participant['joined_at'] or '')), stamp)
                    if participant['status'] == 'joined' and call['started_at'] else
                    (0 if participant['status'] == 'joined' else int(participant['duration_seconds'] or 0)))
        c.execute("UPDATE live_call_participants SET status='left',left_at=?,duration_seconds=? WHERE call_id=? AND user_id=?", (stamp, duration, call_id, g.user['id']))
        c.execute("DELETE FROM live_call_signals WHERE call_id=? AND (sender_id=? OR recipient_id=?)", (call_id,g.user['id'],g.user['id']))
        left = c.execute("SELECT COUNT(*) FROM live_call_participants WHERE call_id=? AND status='joined'",(call_id,)).fetchone()[0]
        if int(left or 0) == 0:
            _live_call_end(c, call_id, reason='Le dernier participant a quitté l’appel.')
    c.commit()
    return jsonify({'ok': True, 'ended': bool(end_call or not c.execute("SELECT 1 FROM live_calls WHERE id=? AND status IN ('ringing','active')",(call_id,)).fetchone())})


@app.route('/api/tutor-sessions/<int:session_id>/voice-signals', methods=['GET','POST'])
@roles_required('learner','teacher')
def tutor_session_voice_signals(session_id):
    c=get_db(); row=c.execute('SELECT * FROM tutor_sessions WHERE id=? AND (student_id=? OR tutor_id=?)',(session_id,g.user['id'],g.user['id'])).fetchone()
    if not row: abort(404)
    row=refresh_session_lifecycle(c,session_id); c.commit()
    due=_utc_dt(row['lesson_ends_at'])
    own_end=row['student_end_at'] if int(g.user['id'])==int(row['student_id']) else row['tutor_end_at']
    if own_end or row['status']!='in_progress' or row['pedagogical_stage']!='live' or not due or datetime.now(timezone.utc)>=due:
        return jsonify({'ok':False,'error':'L’appel vocal est fermé : le créneau en direct est terminé.','closed':True}),410
    if request.method=='POST':
        data=request.get_json(silent=True) or {}; kind=str(data.get('type',''))
        if kind not in ('offer','answer','candidate','hangup'): return jsonify({'ok':False,'error':'Signal vocal invalide.'}),400
        if kind=='offer' and g.user['id']!=row['student_id']:
            return jsonify({'ok':False,'error':'Seul l’élève peut initier l’appel vocal; le tuteur rejoint ensuite.'}),403
        if kind=='answer' and g.user['id']!=row['tutor_id']:
            return jsonify({'ok':False,'error':'Seul le tuteur peut répondre à l’offre vocale.'}),403
        payload=data.get('payload',{})
        if not isinstance(payload,dict): return jsonify({'ok':False,'error':'Contenu du signal vocal invalide.'}),400
        encoded=json.dumps(payload,separators=(',',':'))
        if len(encoded)>60000: return jsonify({'ok':False,'error':'Signal trop volumineux.'}),413
        c.execute('INSERT INTO tutor_session_voice_signals(session_id,sender_id,signal_type,payload_json,created_at) VALUES(?,?,?,?,?)',(session_id,g.user['id'],kind,encoded,now())); signal_id=c.execute('SELECT last_insert_rowid()').fetchone()[0]; c.commit()
        return jsonify({'ok':True,'id':signal_id}),201
    try: after_id=max(0,int(request.args.get('after_id','0')))
    except ValueError: after_id=0
    rows=c.execute('SELECT id,sender_id,signal_type,payload_json,created_at FROM tutor_session_voice_signals WHERE session_id=? AND sender_id<>? AND id>? ORDER BY id LIMIT 100',(session_id,g.user['id'],after_id)).fetchall()
    out=[]
    for signal in rows:
        try: payload=json.loads(signal['payload_json'])
        except ValueError: payload={}
        out.append({'id':signal['id'],'sender_id':signal['sender_id'],'type':signal['signal_type'],'payload':payload})
    return jsonify({'ok':True,'closed':False,'signals':out,'next_id':max([after_id]+[r['id'] for r in rows])})


def _return_session_amount(c, row, amount, reason):
    """Return a precise, non-earned token amount to the active monthly pot or student's wallet."""
    amount=max(0,int(amount or 0))
    subscription_id=row['subscription_id'] if 'subscription_id' in row.keys() else None
    if subscription_id:
        sub=c.execute("SELECT id,status FROM tutor_monthly_subscriptions WHERE id=? AND student_id=?",(subscription_id,row['student_id'])).fetchone()
        if sub and sub['status']=='active':
            if amount:
                c.execute('UPDATE tutor_monthly_subscriptions SET monthly_escrow_tokens=monthly_escrow_tokens+?,updated_at=? WHERE id=?',(amount,now(),subscription_id))
            append_session_journal(c,row['id'],None,'system','Montant rendu à la caisse mensuelle',f'{amount} jetons réalloués au programme #{subscription_id}. Motif : {reason}.')
            return 'subscription'
    if amount:
        c.execute('UPDATE users SET token_balance=token_balance+? WHERE id=?',(amount,row['student_id']))
        c.execute('INSERT INTO token_ledger(user_id,amount,reason,reference_type,reference_id,created_at) VALUES(?,?,?,?,?,?)',(row['student_id'],amount,'tutor_session_partial_refund' if amount<int(row['escrow_tokens'] or 0) else 'tutor_session_refund','tutor_session',row['id'],now()))
    return 'wallet'


def _return_session_escrow(c, row, reason):
    """Return the entire unearned escrow; kept as a compatibility wrapper for older paths."""
    return _return_session_amount(c,row,max(0,int(row['escrow_tokens'] or 0)),reason)


@app.route('/tutor-sessions/<int:session_id>/action', methods=['POST'])
@roles_required('learner','teacher')
def tutor_session_action(session_id):
    c=get_db(); action=request.form.get('action')
    try:
        c.execute('BEGIN IMMEDIATE')
        row=c.execute('SELECT * FROM tutor_sessions WHERE id=? AND (student_id=? OR tutor_id=?)',(session_id,g.user['id'],g.user['id'])).fetchone()
        if not row: c.rollback(); abort(404)
        if transaction_is_held(c,'tutor_session',session_id):
            c.rollback(); flash('Cette séance est temporairement bloquée par le propriétaire.','warning'); return redirect(url_for('tutor_sessions')+f'#session-{session_id}')
        row=refresh_session_lifecycle(c,session_id) or row
        other=row['tutor_id'] if row['student_id']==g.user['id'] else row['student_id']
        if action=='accept' and g.user['id']==row['tutor_id'] and row['status']=='requested' and not row['accepted_at']:
            raw_start=(request.form.get('scheduled_start_at') or row['scheduled_start_at'] or '').strip()
            try:
                planned=datetime.fromisoformat(raw_start) if raw_start else None
                if planned and planned.tzinfo is None: planned=planned.replace(tzinfo=timezone.utc)
                if not planned: raise ValueError('missing start')
            except ValueError:
                c.rollback(); flash('Choisis une date et une heure de début valides pour la séance.','danger'); return redirect(url_for('tutor_sessions')+f'#session-{session_id}')
            current=datetime.now(timezone.utc); planned=planned.astimezone(timezone.utc)
            if planned < current-timedelta(minutes=1) or planned > current+timedelta(days=365):
                c.rollback(); flash('L’heure de début doit se trouver maintenant ou dans les 12 prochains mois.','danger'); return redirect(url_for('tutor_sessions')+f'#session-{session_id}')
            planned_text=planned.isoformat(timespec='seconds'); accepted_text=now()
            changed=c.execute("UPDATE tutor_sessions SET accepted_at=?,scheduled_start_at=?,pedagogical_stage='preparation' WHERE id=? AND status='requested' AND COALESCE(accepted_at,'')=''",(accepted_text,planned_text,session_id))
            if changed.rowcount!=1:
                c.rollback(); flash('Cette séance a déjà été acceptée. Recharge la page.','warning'); return redirect(url_for('tutor_sessions')+f'#session-{session_id}')
            append_session_journal(c,session_id,g.user['id'],'system','Séance acceptée et planifiée',f'Le tuteur a accepté la séance et l’a planifiée pour le {planned_text}. Le mini-cours, {int(row["required_evaluations"] or 0)} évaluation(s) et {int(row["required_homeworks"] or 0)} devoir(s) peuvent être préparés à l’avance. Le chronomètre démarrera seulement lorsque le tuteur lancera la séance à l’heure prévue.')
            create_notification(c,row['student_id'],'tutor_session_accepted','Séance acceptée et programmée',f'Le tuteur a accepté la séance de {row["duration_hours"]} h pour le {planned_text}. La préparation pédagogique est en cours ; le salon synchrone s’ouvrira au lancement.',url_for('tutor_sessions')+f'#session-{session_id}',f'tutor-session-accepted:{session_id}')
        elif action=='start' and g.user['id']==row['tutor_id'] and row['status']=='requested' and row['accepted_at']:
            planned=_utc_dt(row['scheduled_start_at']); current=datetime.now(timezone.utc)
            if not planned or current < planned:
                c.rollback(); flash('Le démarrage sera autorisé à l’heure prévue : '+(row['scheduled_start_at'] or 'non définie')+'.','warning'); return redirect(url_for('tutor_sessions')+f'#session-{session_id}')
            prep_missing=session_preparation_check(c,session_id)
            if prep_missing:
                c.rollback(); flash('Bot Campus bloque START : termine la préparation pédagogique avant de lancer la séance. À compléter : '+ '; '.join(prep_missing),'danger'); return redirect(url_for('tutor_sessions')+f'#session-{session_id}')
            started=current; ends=started+timedelta(hours=int(row['duration_hours'])); expires=ends+timedelta(hours=max(1,min(168,setting_int('tutor_session_room_retention_hours',72))))
            started_text=started.isoformat(timespec='seconds'); ends_text=ends.isoformat(timespec='seconds'); expires_text=expires.isoformat(timespec='seconds')
            changed=c.execute("UPDATE tutor_sessions SET status='in_progress',lesson_started_at=?,lesson_ends_at=?,student_room_expires_at=?,pedagogical_stage='live' WHERE id=? AND status='requested' AND accepted_at<>''",(started_text,ends_text,expires_text,session_id))
            if changed.rowcount!=1:
                c.rollback(); flash('Cette séance n’est plus en attente de démarrage. Recharge la page.','warning'); return redirect(url_for('tutor_sessions')+f'#session-{session_id}')
            append_session_journal(c,session_id,g.user['id'],'system','Séance synchrone démarrée',f'Le tuteur a lancé le salon synchrone à {started_text}. Le créneau se termine à {ends_text}.')
            for uid in (row['student_id'],row['tutor_id']): create_notification(c,uid,'tutor_session_started','Séance synchrone démarrée',f'La séance #{session_id} est lancée. Le chronomètre officiel est démarré et le salon audio/vidéo devient accessible.',url_for('tutor_sessions')+f'#session-{session_id}',f'tutor-session-started:{session_id}:{uid}')
        elif action=='reject' and g.user['id']==row['tutor_id'] and row['status']=='requested':
            refund_target=_return_session_escrow(c,row,'le tuteur a refusé la réservation')
            c.execute("UPDATE tutor_sessions SET status='refunded',closed_at=?,owner_decision='tutor_rejected' WHERE id=?",(now(),session_id)); append_session_journal(c,session_id,g.user['id'],'system','Séance refusée',"Le tuteur a refusé la demande. Le montant non gagné a été rendu à la caisse du programme mensuel ou au portefeuille de l’élève."); create_notification(c,row['student_id'],'tutor_session_refund','Séance refusée','La séance a été refusée. Les jetons ont été rendus à la caisse de ton programme mensuel si elle reste active, sinon à ton portefeuille.',url_for('tutor_subscriptions') if refund_target=='subscription' else url_for('wallet'),f'tutor-session-refund:{session_id}')
            if row['student_request_id']:
                c.execute("UPDATE tutor_request_applications SET status='rejected',updated_at=? WHERE id=? AND status='selected'",(now(),row['application_id']))
                c.execute("UPDATE student_tutor_requests SET status='open',selected_application_id=NULL,selected_session_id=NULL,updated_at=? WHERE id=? AND selected_session_id=?",(now(),row['student_request_id'],session_id))
                create_notification(c,row['student_id'],'tutor_market_reopened','Ta demande de tutorat est de nouveau ouverte','Le tuteur choisi a refusé. Tes jetons ont été rendus et tu peux choisir une autre proposition dans le marché.',url_for('tutor_market_requests')+f'#request-{row["student_request_id"]}',f'tutor-market-reopened:{session_id}')
        elif action=='cancel' and g.user['id']==row['student_id'] and row['status']=='requested':
            refund_target=_return_session_escrow(c,row,'l’élève a annulé avant le début')
            c.execute("UPDATE tutor_sessions SET status='cancelled',closed_at=? WHERE id=?",(now(),session_id)); append_session_journal(c,session_id,g.user['id'],'system','Séance annulée',"L’élève a annulé avant le début. Le montant a été rendu à la caisse du programme mensuel ou au portefeuille selon son statut.")
            if row['student_request_id']:
                c.execute("UPDATE tutor_request_applications SET status='pending',updated_at=? WHERE id=? AND status='selected'",(now(),row['application_id']))
                c.execute("UPDATE student_tutor_requests SET status='open',selected_application_id=NULL,selected_session_id=NULL,updated_at=? WHERE id=? AND selected_session_id=?",(now(),row['student_request_id'],session_id))
                create_notification(c,row['tutor_id'],'tutor_market_reopened','L’élève a annulé la réservation','La séance a été annulée et l’élève remboursé. La demande est rouverte dans le marché.',url_for('tutor_market_requests')+f'#request-{row["student_request_id"]}',f'tutor-market-cancelled:{session_id}')
        elif action=='end':
            # Legacy/stale forms must not roll back an automatic deadline transition just performed above.
            if row['status']=='awaiting_confirmation': c.commit()
            else: c.rollback()
            flash('La fin de séance est désormais automatique : le salon se ferme lorsque le temps imparti est écoulé. Aucun clic « Terminer » n’est nécessaire.','info'); return redirect(url_for('tutor_sessions')+f'#session-{session_id}')
        elif action=='submit_checklist' and row['status']=='awaiting_confirmation' and row['checklist_flow']=='modern':
            # Independent yes/no questionnaire. Never include the other participant's answers in the response.
            existing=c.execute('SELECT COUNT(*) FROM tutor_session_checklist_answers WHERE session_id=? AND user_id=?',(session_id,g.user['id'])).fetchone()[0]
            if existing:
                c.rollback(); flash('Ton questionnaire a déjà été envoyé. Les réponses restent privées vis-à-vis de l’autre participant.','info'); return redirect(url_for('tutor_sessions')+f'#session-{session_id}')
            role='teacher' if int(g.user['id'])==int(row['tutor_id']) else 'learner'
            questions=session_checklist_questions(row,role)
            answers={}
            for key,label in questions:
                raw=request.form.get('check_'+key,'')
                if raw not in ('yes','no'):
                    c.rollback(); flash('Réponds par Oui ou Non à chaque question avant de transmettre le questionnaire.','danger'); return redirect(url_for('tutor_sessions')+f'#session-{session_id}')
                answers[key]=1 if raw=='yes' else 0
            stamp=now()
            c.executemany('INSERT INTO tutor_session_checklist_answers(session_id,user_id,criterion_key,answer,answered_at) VALUES(?,?,?,?,?)',
                [(session_id,g.user['id'],key,value,stamp) for key,value in answers.items()])
            overall=answers.get('session_happened',0)
            confirm_col='tutor_confirm' if role=='teacher' else 'student_confirm'
            c.execute(f'UPDATE tutor_sessions SET {confirm_col}=? WHERE id=?',(overall,session_id))
            append_session_journal(c,session_id,None,'system','Questionnaire individuel enregistré',f'Le questionnaire privé du participant {"tuteur" if role=="teacher" else "élève"} a été enregistré. Les réponses détaillées sont masquées à l’autre participant et accessibles au propriétaire dans le rapport de contrôle.')
            refreshed=c.execute('SELECT * FROM tutor_sessions WHERE id=?',(session_id,)).fetchone()
            answer_map=_session_checklist_answers(c,session_id)
            tutor_keys={key for key,_ in session_checklist_questions(refreshed,'teacher')}
            student_keys={key for key,_ in session_checklist_questions(refreshed,'learner')}
            tutor_complete=tutor_keys.issubset(set(answer_map.get(int(row['tutor_id']),{})))
            student_complete=student_keys.issubset(set(answer_map.get(int(row['student_id']),{})))
            create_notification(c,other,'tutor_session_checklist','Questionnaire de fin de séance enregistré',f'L’autre participant a transmis son questionnaire privé pour la séance #{session_id}. Tes réponses restent indépendantes et ne sont pas affichées à l’autre personne.',url_for('tutor_sessions')+f'#session-{session_id}',f'tutor-session-checklist:{session_id}:{other}:{g.user["id"]}')
            if tutor_complete and student_complete:
                report=generate_tutor_session_report(c,session_id)
                refreshed=c.execute('SELECT * FROM tutor_sessions WHERE id=?',(session_id,)).fetchone()
                both_happened=(refreshed['student_confirm']==1 and refreshed['tutor_confirm']==1)
                decision='awaiting_owner_release' if both_happened and not report['missing'] else 'needs_owner_review'
                title='Rapport de séance prêt — décision du propriétaire requise'
                body=f'Les questionnaires indépendants des deux participants sont enregistrés pour la séance #{session_id}. Rapport Bot Campus : {report["summary"]}'
                note=report['summary'] + (' Contrôles à examiner : ' + '; '.join(report['missing']) if report['missing'] else '')
                c.execute("UPDATE tutor_sessions SET status='disputed',owner_decision=?,owner_note=? WHERE id=?",(decision,note,session_id))
                c.execute("UPDATE tutor_session_reports SET owner_status='pending' WHERE session_id=?",(session_id,))
                notify_owner_action(c,f'tutor-session-owner-review:{session_id}',title,body,url_for('owner_commerce')+'#sessions')
                for uid in (refreshed['student_id'],refreshed['tutor_id']):
                    create_notification(c,uid,'tutor_session_owner_review','Rapport transmis au propriétaire','Les deux questionnaires ont été enregistrés. Bot Campus a transmis le dossier au propriétaire ; tu ne peux pas consulter les réponses privées de l’autre participant.',url_for('tutor_sessions')+f'#session-{session_id}',f'tutor-session-owner-review:{session_id}:{uid}')
            else:
                create_notification(c,other,'tutor_session_checklist_waiting','Questionnaire en attente de la seconde réponse','Ton questionnaire individuel est enregistré. La vérification complète sera transmise au propriétaire lorsque l’autre participant aura aussi répondu.',url_for('tutor_sessions')+f'#session-{session_id}',f'tutor-session-checklist-waiting:{session_id}:{other}')
        elif action in ('confirm_yes','confirm_no') and row['status']=='awaiting_confirmation' and row['checklist_flow']!='modern':
            val=1 if action=='confirm_yes' else 0; col='student_confirm' if g.user['id']==row['student_id'] else 'tutor_confirm'
            if row[col] is not None: c.rollback(); flash('Ta réponse est déjà enregistrée.','info'); return redirect(url_for('tutor_sessions'))
            c.execute(f'UPDATE tutor_sessions SET {col}=? WHERE id=?',(val,session_id))
            answer_label='Oui' if val==1 else 'Non'
            confirm_note=request.form.get('note','').strip()[:500]
            journal_text=f'{g.user["display_name"]} a répondu « {answer_label} » à la demande de confirmation de fin de séance.' + (f' Note fournie : {confirm_note}' if confirm_note else '')
            append_session_journal(c,session_id,g.user['id'],'system','Confirmation de fin enregistrée',journal_text)
            refreshed=c.execute('SELECT * FROM tutor_sessions WHERE id=?',(session_id,)).fetchone()
            if refreshed['student_confirm'] is not None and refreshed['tutor_confirm'] is not None:
                report=generate_tutor_session_report(c,session_id)
                both_yes=refreshed['student_confirm']==1 and refreshed['tutor_confirm']==1
                if both_yes and not report['missing']:
                    decision='awaiting_owner_release'
                    title='Séance confirmée — paiement à débloquer'
                    body=f'Les deux participants ont confirmé la séance #{session_id}. Le rapport Bot Campus est prêt. Les jetons restent en caisse jusqu’à ta décision de paiement ou remboursement.'
                    participant_body='Les deux confirmations sont positives. Le paiement n’est pas encore envoyé au tuteur : le propriétaire doit examiner le rapport et débloquer le règlement.'
                else:
                    decision='needs_owner_review'
                    title='Séance à examiner — remboursement requis ou recommandé'
                    body=f'La séance #{session_id} nécessite une décision. Confirmations élève/tuteur = {refreshed["student_confirm"]}/{refreshed["tutor_confirm"]}. Rapport Bot Campus : {report["summary"]}'
                    participant_body='Bot Campus a transmis son rapport au propriétaire. Aucun paiement n’est débloqué automatiquement ; le dossier sera examiné.'
                note=report['summary'] + (' Contrôles manquants : ' + '; '.join(report['missing']) if report['missing'] else '')
                c.execute("UPDATE tutor_sessions SET status='disputed',owner_decision=?,owner_note=? WHERE id=?",(decision,note,session_id))
                append_session_journal(c,session_id,None,'system','Rapport Bot Campus généré',report['summary'])
                c.execute("UPDATE tutor_session_reports SET owner_status='pending' WHERE session_id=?",(session_id,))
                notify_owner_action(c,f'tutor-session-owner-review:{session_id}',title,body,url_for('owner_commerce')+'#sessions')
                for uid in (refreshed['student_id'],refreshed['tutor_id']): create_notification(c,uid,'tutor_session_owner_review','Rapport transmis au propriétaire',participant_body,url_for('tutor_sessions')+f'#session-{session_id}',f'tutor-session-owner-review:{session_id}:{uid}')
            else:
                create_notification(c,other,'tutor_session_confirmation','Confirmation enregistrée','L’autre participant a répondu. Enregistre ta réponse pour transmettre le rapport Bot Campus au propriétaire.',url_for('tutor_sessions')+f'#session-{session_id}',f'tutor-session-confirm-response:{session_id}:{other}')
        else:
            c.rollback(); abort(400)
        log_action('tutor_session_action','tutor_session',session_id,action); c.commit(); flash('Action enregistrée.','success')
    except sqlite3.Error:
        c.rollback(); flash('Erreur pendant la mise à jour de la séance.','danger')
    return redirect(url_for('tutor_sessions'))

@app.route('/owner/commerce/sessions/<int:session_id>', methods=['POST'])
@roles_required('owner')
@owner_step_up_required
def owner_resolve_tutor_session(session_id):
    c=get_db(); decision=request.form.get('decision'); note=request.form.get('note','').strip()[:500]
    verify_custom=request.form.get('additional_criteria_verified')=='1'
    override_requested=request.form.get('override_conditions')=='1'
    open_statuses=('requested','in_progress','awaiting_confirmation','disputed')
    if decision not in ('cancel_session','pay_tutor','partial_payout','refund_student'): abort(400)
    try:
        c.execute('BEGIN IMMEDIATE')
        lock_suffix=' FOR UPDATE' if using_postgres() else ''
        row=c.execute("SELECT * FROM tutor_sessions WHERE id=? AND status IN ('requested','in_progress','awaiting_confirmation','disputed')"+lock_suffix,(session_id,)).fetchone()
        if not row:
            c.rollback(); flash('Cette séance est déjà clôturée ou ne possède plus de fonds en attente. Aucun second règlement n’est possible.','warning')
            return redirect(url_for('owner_commerce')+'#sessions')
        # A request arriving at the deadline must enforce the time boundary before the owner decides.
        row=refresh_session_lifecycle(c,session_id) or row
        row=c.execute("SELECT * FROM tutor_sessions WHERE id=? AND status IN ('requested','in_progress','awaiting_confirmation','disputed')"+lock_suffix,(session_id,)).fetchone()
        if not row:
            c.rollback(); flash('La séance a déjà été clôturée pendant la vérification.','warning')
            return redirect(url_for('owner_commerce')+'#sessions')
        if decision!='cancel_session' and transaction_is_held(c,'tutor_session',session_id):
            c.rollback(); flash('Cette séance est bloquée dans Gouvernance & sécurité. Libère le blocage avant un paiement ou un remboursement ordinaire. L’annulation du propriétaire avec restitution intégrale reste disponible.','warning')
            return redirect(url_for('owner_governance')+'#transactions')
        if decision=='cancel_session':
            cancellation_note=note or 'Annulation décidée par le propriétaire ; remboursement intégral de la caisse non réglée.'
            amount=max(0,int(row['escrow_tokens'] or 0))
            if amount <= 0:
                c.rollback(); flash('Aucun jeton n’est encore en caisse pour cette séance. Vérifie son historique au lieu de créer un remboursement supplémentaire.','danger')
                return redirect(url_for('owner_commerce')+'#sessions')
            refund_target=_return_session_amount(c,row,amount,'annulation par le propriétaire : '+cancellation_note)
            stamp=now()
            cancelled=c.execute("UPDATE tutor_sessions SET status='cancelled',closed_at=?,owner_decision='owner_cancelled',owner_note=?,owner_override=1,owner_override_reason=?,escrow_tokens=0,tutor_payout_tokens=0,student_refund_tokens=?,settlement_ratio=0 WHERE id=? AND status IN ('requested','in_progress','awaiting_confirmation','disputed')",
                (stamp,cancellation_note,cancellation_note,amount,session_id))
            if cancelled.rowcount != 1:
                c.rollback(); flash('La séance a changé d’état avant l’annulation. Aucun remboursement supplémentaire n’a été appliqué. Recharge le dossier.','warning')
                return redirect(url_for('owner_commerce')+'#sessions')
            c.execute("UPDATE tutor_session_reports SET owner_status='refunded',reviewed_by=?,reviewed_at=?,owner_note=? WHERE session_id=? AND owner_status='pending'",(g.user['id'],stamp,cancellation_note,session_id))
            c.execute('DELETE FROM tutor_session_voice_signals WHERE session_id=?',(session_id,))
            for live_call in c.execute("SELECT id FROM live_calls WHERE context_type='tutor_session' AND context_id=? AND status IN ('ringing','active')",(session_id,)).fetchall():
                _live_call_end(c,live_call['id'],reason='Séance annulée par le propriétaire.')
            append_session_journal(c,session_id,None,'system','Séance annulée par le propriétaire',f'Le propriétaire a annulé la séance à {stamp}. {amount} jeton(s) ont été restitués à l’élève ({"caisse du programme mensuel" if refund_target=="subscription" else "portefeuille"}). Motif : {cancellation_note}')
            if row['student_request_id']:
                if row['application_id']:
                    c.execute("UPDATE tutor_request_applications SET status='pending',updated_at=? WHERE id=? AND status='selected'",(stamp,row['application_id']))
                c.execute("UPDATE student_tutor_requests SET status='open',selected_application_id=NULL,selected_session_id=NULL,updated_at=? WHERE id=? AND selected_session_id=?",(stamp,row['student_request_id'],session_id))
            create_notification(c,row['student_id'],'tutor_session_owner_cancelled','Séance annulée — remboursement intégral',f'Le propriétaire a annulé la séance #{session_id}. Les {amount} jeton(s) en caisse ont été rendus à {("la caisse de ton programme mensuel" if refund_target=="subscription" else "ton portefeuille")}. Motif : {cancellation_note}',url_for('tutor_sessions')+f'#session-{session_id}',f'tutor-session-owner-cancelled:{session_id}:student')
            create_notification(c,row['tutor_id'],'tutor_session_owner_cancelled','Séance annulée par le propriétaire',f'La séance #{session_id} a été annulée par le propriétaire. Aucun paiement ne sera effectué pour cette séance. Motif : {cancellation_note}',url_for('tutor_sessions')+f'#session-{session_id}',f'tutor-session-owner-cancelled:{session_id}:tutor')
            record_platform_event(c,f'tutor-session-owner-cancel:{session_id}','tutor_session_owner_cancel','tutor_session',session_id,row['student_id'],tokens_delta=amount,description=f'Remboursement intégral {amount}; destination={refund_target}; raison={cancellation_note}')
            log_action('tutor_session_owner_cancel','tutor_session',session_id,f'refund={amount}; destination={refund_target}; note={cancellation_note}')
            c.commit(); flash(f'Séance #{session_id} annulée. {amount} jeton(s) ont été rendus à l’élève.','success')
            return redirect(url_for('owner_commerce')+'#sessions')
        if len(note)<5 or (decision=='partial_payout' and len(note)<10):
            c.rollback(); flash('Ajoute un motif précis : 5 caractères minimum, et 10 pour confirmer le paiement partiel recommandé par Bot Campus.','danger')
            return redirect(url_for('owner_commerce')+'#sessions')
        checklists_complete=True
        if row['checklist_flow']=='modern':
            answers=_session_checklist_answers(c,session_id)
            expected_t={key for key,_ in session_checklist_questions(row,'teacher')}
            expected_s={key for key,_ in session_checklist_questions(row,'learner')}
            checklists_complete = expected_t.issubset(set(answers.get(int(row['tutor_id']),{}))) and expected_s.issubset(set(answers.get(int(row['student_id']),{})))
            if not checklists_complete and decision=='pay_tutor' and not override_requested:
                c.rollback(); flash('Les deux questionnaires privés ne sont pas complets. Pour payer malgré cette absence, coche la dérogation explicite et indique un motif détaillé ; le remboursement reste possible.','danger')
                return redirect(url_for('owner_commerce')+'#sessions')
        if verify_custom and (row['additional_criteria'] or '').strip():
            c.execute('UPDATE tutor_sessions SET additional_criteria_verified=1 WHERE id=?',(session_id,))
        missing_requirements=session_pedagogy_check(c,session_id)
        confirmations_ok=True
        if row['student_confirm'] != 1 or row['tutor_confirm'] != 1:
            confirmations_ok=False
        override_used=bool(missing_requirements or not confirmations_ok)
        recommendation=calculate_session_settlement_recommendation(c,session_id)
        escrow=max(0,int(row['escrow_tokens'] or 0))
        if decision=='partial_payout':
            premature=row['status'] in ('requested','in_progress')
            if (premature or not checklists_complete) and (not override_requested or len(note)<10):
                c.rollback(); flash('Un paiement partiel avant la fin du créneau ou sans les deux questionnaires reste possible, mais exige une dérogation cochée et un motif détaillé de 10 caractères minimum. Le calcul Bot Campus sera conservé dans l’audit.','danger')
                return redirect(url_for('owner_commerce')+'#sessions')
            if not 0 < int(recommendation['percent']) < 100 or not 0 < int(recommendation['recommended_tokens']) < escrow:
                c.rollback(); flash('Le bot ne propose pas de montant partiel significatif pour cette séance. Examine le rapport, puis choisis un paiement complet justifié ou le remboursement.','warning')
                return redirect(url_for('owner_commerce')+'#sessions')
            gross_earned=int(recommendation['recommended_tokens'])
            pct=float(setting_value('commercial_commission_percent','0'))
            commission=min(gross_earned,int(round(gross_earned*pct/100)))
            net_tutor=gross_earned-commission
            refund_amount=escrow-gross_earned
            refund_target=_return_session_amount(c,row,refund_amount,'solde non gagné après paiement partiel recommandé par Bot Campus')
            status='settled'
            title_tutor='Paiement partiel de séance confirmé'
            body_tutor=f'Le propriétaire a confirmé le paiement partiel recommandé par Bot Campus : {recommendation["percent"]} % de la caisse, soit {gross_earned} jetons bruts, commission {commission}, montant net crédité {net_tutor} jeton(s). Motif : {note}'
            title_student='Remboursement partiel de ta séance confirmé'
            returned_to='la caisse de ton programme mensuel' if refund_target=='subscription' else 'ton portefeuille'
            body_student=f'Bot Campus a proposé et le propriétaire a confirmé un paiement partiel du tuteur de {recommendation["percent"]} % ({gross_earned} jetons bruts sur {escrow}). Le solde de {refund_amount} jeton(s) a été automatiquement rendu à {returned_to}. Motif : {note}'
        elif decision=='pay_tutor':
            restriction=wallet_restriction(c,row['tutor_id'])
            if restriction:
                c.rollback(); flash('Paiement au tuteur interdit : '+restriction,'danger')
                return redirect(url_for('owner_governance')+'#transactions')
            if override_used and not override_requested:
                c.rollback()
                why=[]
                if not confirmations_ok: why.append('les confirmations globales ne sont pas toutes positives')
                if missing_requirements: why.append('des critères pédagogiques restent incomplets')
                flash('Pour payer la totalité malgré les exceptions, coche la dérogation explicite et explique le motif (au moins 10 caractères). État : '+ '; '.join(why)+'.','danger')
                return redirect(url_for('owner_commerce')+'#sessions')
            if override_used and len(note)<10:
                c.rollback(); flash('Le motif d’une dérogation de paiement doit contenir au moins 10 caractères.','danger')
                return redirect(url_for('owner_commerce')+'#sessions')
            gross_earned=escrow
            pct=float(setting_value('commercial_commission_percent','0'))
            commission=min(gross_earned,int(round(gross_earned*pct/100)))
            net_tutor=gross_earned-commission
            refund_amount=0; refund_target='none'; status='settled'
            title_tutor='Paiement de séance autorisé par le propriétaire'
            body_tutor=f'Le propriétaire a autorisé le paiement complet : {gross_earned} jetons bruts, commission {commission}, montant net crédité {net_tutor} jeton(s). {note}'
            title_student='Décision de règlement de ta séance'
            body_student=f'Le propriétaire a autorisé le paiement complet du tuteur pour la séance #{session_id}. Aucun remboursement n’est dû sur cette décision. Motif : {note}'
        else:
            gross_earned=0; commission=0; net_tutor=0; refund_amount=escrow
            refund_target=_return_session_amount(c,row,refund_amount,'décision de remboursement par le propriétaire')
            status='refunded'
            title_tutor='Décision de remboursement de la séance'
            body_tutor=f'Le propriétaire a décidé le remboursement de la caisse de la séance #{session_id} à l’élève. Aucun jeton n’a été versé au tuteur. Motif : {note}'
            title_student='Remboursement de la séance décidé par le propriétaire'
            returned_to='la caisse de ton programme mensuel' if refund_target=='subscription' else 'ton portefeuille'
            body_student=f'Le propriétaire a décidé le remboursement de {refund_amount} jeton(s). Les jetons ont été rendus à {returned_to}. Motif : {note}'
        if net_tutor:
            restriction=wallet_restriction(c,row['tutor_id'])
            if restriction:
                c.rollback(); flash('Paiement au tuteur interdit : '+restriction,'danger')
                return redirect(url_for('owner_governance')+'#transactions')
            c.execute('UPDATE users SET token_balance=token_balance+? WHERE id=?',(net_tutor,row['tutor_id']))
            c.execute('INSERT INTO token_ledger(user_id,amount,reason,reference_type,reference_id,created_at) VALUES(?,?,?,?,?,?)',(row['tutor_id'],net_tutor,'tutor_session_partial_award' if decision=='partial_payout' else 'tutor_session_owner_award','tutor_session',session_id,now()))
        if commission:
            record_platform_event(c,f'session-commission:{session_id}','platform_commission_tokens','tutor_session',session_id,row['tutor_id'],commission,commission*setting_int('token_price_fcfa',100),f'Commission sur le montant gagné {gross_earned} jetons de la séance #{session_id}.')
        if verify_custom and (row['additional_criteria'] or '').strip():
            c.execute('UPDATE tutor_sessions SET additional_criteria_verified=1 WHERE id=?',(session_id,))
        settlement_ratio=(gross_earned/escrow) if escrow else 0.0
        settlement_stamp=now()
        # Any owner settlement terminates the session and live calls atomically, including an early decision.
        c.execute('DELETE FROM tutor_session_voice_signals WHERE session_id=?',(session_id,))
        for live_call in c.execute("SELECT id FROM live_calls WHERE context_type='tutor_session' AND context_id=? AND status IN ('ringing','active')",(session_id,)).fetchall():
            _live_call_end(c,live_call['id'],reason='Règlement de la séance par le propriétaire.')
        settled=c.execute("UPDATE tutor_sessions SET status=?,closed_at=?,owner_decision=?,owner_note=?,owner_override=?,owner_override_reason=?,escrow_tokens=0,tutor_payout_tokens=?,student_refund_tokens=?,settlement_ratio=?,pedagogical_stage=CASE WHEN pedagogical_stage='live' THEN 'assessment' ELSE pedagogical_stage END,tutor_room_ended_at=CASE WHEN tutor_room_ended_at='' OR tutor_room_ended_at IS NULL THEN ? ELSE tutor_room_ended_at END,assessment_released_at=CASE WHEN assessment_released_at='' OR assessment_released_at IS NULL THEN ? ELSE assessment_released_at END WHERE id=? AND status IN ('requested','in_progress','awaiting_confirmation','disputed')",
            (status,settlement_stamp,decision,note,int(override_used or decision=='partial_payout' or row['status'] in ('requested','in_progress')),note if (override_used or decision=='partial_payout' or row['status'] in ('requested','in_progress')) else '',gross_earned,refund_amount,settlement_ratio,settlement_stamp,settlement_stamp,session_id))
        if settled.rowcount != 1:
            c.rollback(); flash('La séance a changé d’état avant le règlement. Aucun versement ou remboursement supplémentaire n’a été conservé. Recharge le dossier.','warning')
            return redirect(url_for('owner_commerce')+'#sessions')
        c.execute("UPDATE tutor_session_reports SET owner_status=?,reviewed_by=?,reviewed_at=?,owner_note=? WHERE session_id=?",('paid' if decision in ('pay_tutor','partial_payout') else 'refunded',g.user['id'],now(),note,session_id))
        append_session_journal(c,session_id,None,'system','Décision de règlement par le propriétaire',
            f'Décision : {decision}. Bot Campus : recommandation {recommendation["percent"]} %, montant brut gagné {gross_earned}/{escrow}, commission {commission}, net tuteur {net_tutor}, remboursement automatique {refund_amount}. Critères manquants : {"; ".join(missing_requirements) if missing_requirements else "aucun"}. Motif : {note}')
        if net_tutor:
            record_platform_event(c,f'tutor-session-owner-payout:{session_id}','tutor_session_'+('partial_payout' if decision=='partial_payout' else 'payout'),'tutor_session',session_id,row['tutor_id'],tokens_delta=net_tutor,description=f'{title_tutor}; gross={gross_earned}; commission={commission}; net={net_tutor}; note={note}')
        if refund_amount:
            record_platform_event(c,f'tutor-session-owner-refund:{session_id}','tutor_session_partial_refund' if decision=='partial_payout' else 'tutor_session_refund','tutor_session',session_id,row['student_id'],tokens_delta=refund_amount,description=f'{title_student}; refund={refund_amount}; destination={refund_target}; note={note}')
        create_notification(c,row['tutor_id'],'tutor_session_owner_decision',title_tutor,body_tutor,url_for('tutor_sessions')+f'#session-{session_id}',f'tutor-session-owner-decision:{session_id}:{row["tutor_id"]}')
        create_notification(c,row['student_id'],'tutor_session_owner_decision',title_student,body_student,url_for('tutor_sessions')+f'#session-{session_id}',f'tutor-session-owner-decision:{session_id}:{row["student_id"]}')
        log_action('tutor_session_owner_settlement','tutor_session',session_id,f'{decision}; recommendation={recommendation["percent"]}%; gross={gross_earned}; net={net_tutor}; refund={refund_amount}; override={int(override_used)}; missing={" | ".join(missing_requirements)}; note={note}')
        c.commit(); flash(f'Décision enregistrée : {net_tutor} jeton(s) net(s) pour le tuteur et {refund_amount} jeton(s) rendus à l’élève.' if decision!='refund_student' else f'Remboursement de {refund_amount} jeton(s) enregistré.', 'success')
    except sqlite3.Error:
        c.rollback(); flash('Erreur de règlement du dossier. Aucun changement n’a été confirmé.','danger')
    return redirect(url_for('owner_commerce')+'#sessions')

@app.route('/teacher/courses/<int:course_id>/permanent-listing', methods=['POST'])
@roles_required('teacher')
@commerce_required
def list_permanent_course(course_id):
    c=get_db()
    course=c.execute("SELECT * FROM courses WHERE id=? AND teacher_id=? AND status='published'",(course_id,g.user['id'])).fetchone()
    if not course: abort(404)
    exists=c.execute('SELECT 1 FROM permanent_course_listings WHERE course_id=?',(course_id,)).fetchone()
    if exists: flash('Ce cours possède déjà une fiche permanente. Utilise le formulaire de modification du prix.','info'); return redirect(url_for('my_courses'))
    profile=c.execute("SELECT status FROM tutor_profiles WHERE user_id=?",(g.user['id'],)).fetchone(); docs=c.execute("SELECT status FROM tutor_private_documents WHERE tutor_id=?",(g.user['id'],)).fetchone()
    if not profile or profile['status']!='approved' or not docs or docs['status']!='approved': flash('Profil, diplôme et CNIB doivent être validés avant une publication commerciale.','danger'); return redirect(url_for('tutor_profile'))
    try: price=max(1,min(100000,int(request.form.get('price_tokens','1'))))
    except ValueError: abort(400)
    fee=setting_int('permanent_course_publication_fee_tokens',10)
    try:
        c.execute('BEGIN IMMEDIATE'); balance=c.execute('SELECT token_balance FROM users WHERE id=?',(g.user['id'],)).fetchone()['token_balance']
        if balance<fee: c.rollback(); flash(f'Publication : il faut {fee} jetons.','warning'); return redirect(url_for('wallet'))
        if fee:
            if fee>0:
                restriction=wallet_restriction(c,g.user['id'])
                if restriction:
                    c.rollback(); flash(restriction,'danger'); return redirect(url_for('wallet'))
            c.execute('UPDATE users SET token_balance=token_balance-? WHERE id=?',(fee,g.user['id']))
            c.execute('INSERT INTO token_ledger(user_id,amount,reason,reference_type,reference_id,created_at) VALUES(?,?,?,?,?,?)',(g.user['id'],-fee,'permanent_course_publication_fee','course',course_id,now()))
            record_platform_event(c,f'course-publication-fee:{course_id}','permanent_publication_fee_tokens','course',course_id,g.user['id'],fee,fee*setting_int('token_price_fcfa',100),f'Frais de publication permanente du cours #{course_id}.')
        c.execute('INSERT INTO permanent_course_listings(course_id,tutor_id,price_tokens,publication_fee_tokens,active,published_at,price_changed_at,created_at) VALUES(?,?,?,?,1,?,?,?)',(course_id,g.user['id'],price,fee,now(),now(),now()))
        log_action('permanent_course_listed','course',course_id,f'price={price}; fee={fee}'); c.commit(); flash('Cours permanent publié dans la boutique commerciale. Il ne peut pas être supprimé ; son prix est modifiable une fois tous les trois jours.','success')
    except sqlite3.IntegrityError: c.rollback(); flash('Ce cours est déjà en vente.','warning')
    return redirect(url_for('my_courses'))

@app.route('/teacher/courses/<int:course_id>/permanent-price', methods=['POST'])
@roles_required('teacher')
@commerce_required
def change_permanent_course_price(course_id):
    c=get_db(); listing=c.execute('SELECT * FROM permanent_course_listings WHERE course_id=? AND tutor_id=? AND active=1',(course_id,g.user['id'])).fetchone()
    if not listing: abort(404)
    if now() < (datetime.fromisoformat(listing['price_changed_at'])+timedelta(days=3)).isoformat(timespec='seconds'):
        eligible=(datetime.fromisoformat(listing['price_changed_at'])+timedelta(days=3)).strftime('%Y-%m-%d %H:%M UTC'); flash(f'Le prix pourra être modifié à partir du {eligible}.','warning'); return redirect(url_for('my_courses'))
    try: price=max(1,min(100000,int(request.form.get('price_tokens','1'))))
    except ValueError: abort(400)
    c.execute('UPDATE permanent_course_listings SET price_tokens=?,price_changed_at=? WHERE course_id=?',(price,now(),course_id)); log_action('permanent_course_price_changed','course',course_id,f'price={price}'); c.commit(); flash('Prix mis à jour.','success'); return redirect(url_for('my_courses'))

@app.route('/marketplace/courses/<int:course_id>/buy', methods=['POST'])
@roles_required('learner')
@commerce_required
def buy_permanent_course(course_id):
    c=get_db()
    try:
        c.execute('BEGIN IMMEDIATE')
        item=c.execute("SELECT l.*,c.title,c.status AS course_status,u.status AS tutor_status,p.status AS profile_status,d.status AS document_status FROM permanent_course_listings l JOIN courses c ON c.id=l.course_id JOIN users u ON u.id=l.tutor_id JOIN tutor_profiles p ON p.user_id=u.id JOIN tutor_private_documents d ON d.tutor_id=u.id WHERE l.course_id=? AND l.active=1",(course_id,)).fetchone()
        if setting_int('commercial_mode',0)!=1:
            c.rollback(); flash('Les achats de cours sont temporairement désactivés par le propriétaire.', 'warning'); return redirect(url_for('course_detail',course_id=course_id))
        if not item or item['course_status']!='published' or item['tutor_status']!='approved' or item['profile_status']!='approved' or item['document_status']!='approved': c.rollback(); abort(404)
        if item['tutor_id']==g.user['id']: c.rollback(); abort(400)
        if c.execute('SELECT 1 FROM permanent_course_sales WHERE course_id=? AND student_id=?',(course_id,g.user['id'])).fetchone(): c.rollback(); flash('Ce cours est déjà dans ton espace.','info'); return redirect(url_for('courses'))
        balance=c.execute('SELECT token_balance FROM users WHERE id=?',(g.user['id'],)).fetchone()['token_balance']
        price=item['price_tokens']
        if balance<price: c.rollback(); flash('Solde insuffisant. Achète des jetons pour poursuivre.','warning'); return redirect(url_for('wallet'))
        commission=min(price,int(round(price*float(setting_value('commercial_commission_percent','0'))/100))); gain=price-commission
        if price>0:
            restriction=wallet_restriction(c,g.user['id'])
            if restriction:
                c.rollback(); flash(restriction,'danger'); return redirect(url_for('wallet'))
        c.execute('UPDATE users SET token_balance=token_balance-? WHERE id=?',(price,g.user['id']))
        c.execute('UPDATE users SET token_balance=token_balance+? WHERE id=?',(gain,item['tutor_id']))
        sale=c.execute('INSERT INTO permanent_course_sales(course_id,student_id,tutor_id,price_tokens,commission_tokens,created_at) VALUES(?,?,?,?,?,?)',(course_id,g.user['id'],item['tutor_id'],price,commission,now())).lastrowid
        c.execute('INSERT OR IGNORE INTO enrollments(user_id,course_id,source,granted_by,created_at) VALUES(?,?,?,?,?)',(g.user['id'],course_id,'permanent_course_purchase',None,now()))
        c.execute('INSERT INTO token_ledger(user_id,amount,reason,reference_type,reference_id,created_at) VALUES(?,?,?,?,?,?)',(g.user['id'],-price,'permanent_course_purchase','sale',sale,now()))
        if gain: c.execute('INSERT INTO token_ledger(user_id,amount,reason,reference_type,reference_id,created_at) VALUES(?,?,?,?,?,?)',(item['tutor_id'],gain,'permanent_course_sale','sale',sale,now()))
        if commission: record_platform_event(c,f'course-sale-commission:{sale}','platform_commission_tokens','sale',sale,item['tutor_id'],commission,commission*setting_int('token_price_fcfa',100),f'Commission sur la vente du cours #{course_id}.')
        create_notification(c,item['tutor_id'],'permanent_course_sold','Cours vendu',f'Un étudiant a acheté « {item["title"]} ». {gain} jetons crédités.',url_for('my_courses'),f'permanent-course-sale:{sale}')
        log_action('permanent_course_sold','sale',sale,f'course={course_id}; price={price}; tutor_gain={gain}'); c.commit(); flash('Achat validé. Le cours est maintenant disponible dans ton espace.','success')
    except sqlite3.IntegrityError: c.rollback(); flash('L’achat semble déjà avoir été traité.','info')
    return redirect(url_for('course_detail',course_id=course_id))

@app.route('/tutor/verification-documents', methods=['POST'])
@roles_required('teacher')
def upload_tutor_verification_documents():
    c=get_db(); diploma=request.files.get('diploma_file'); cnib=request.files.get('cnib_file')
    if not diploma or not diploma.filename or not cnib or not cnib.filename:
        flash('Les deux documents scannés sont requis : dernier diplôme et CNIB valide.','danger'); return redirect(url_for('tutor_profile'))
    try:
        for f in (diploma,cnib):
            f.stream.seek(0,2)
            if f.stream.tell()>10*1024*1024: raise ValueError('Chaque document doit peser 10 Mo maximum.')
            f.stream.seek(0)
        d_stored,d_original=secure_private_filename('tutor_diploma',diploma); n_stored,n_original=secure_private_filename('tutor_cnib',cnib)
        diploma.save(PRIVATE_UPLOADS/d_stored); cnib.save(PRIVATE_UPLOADS/n_stored)
    except ValueError as e: flash(str(e),'danger'); return redirect(url_for('tutor_profile'))
    old=c.execute('SELECT diploma_stored,cnib_stored FROM tutor_private_documents WHERE tutor_id=?',(g.user['id'],)).fetchone()
    c.execute("""INSERT INTO tutor_private_documents(tutor_id,diploma_stored,diploma_original,cnib_stored,cnib_original,status,submitted_at) VALUES(?,?,?,?,?,?,?) ON CONFLICT(tutor_id) DO UPDATE SET diploma_stored=excluded.diploma_stored,diploma_original=excluded.diploma_original,cnib_stored=excluded.cnib_stored,cnib_original=excluded.cnib_original,status=excluded.status,submitted_at=excluded.submitted_at,reviewed_by=NULL,reviewed_at='',review_note=''""",(g.user['id'],d_stored,d_original,n_stored,n_original,'pending',now()))
    for oldfile in old or []:
        try: (PRIVATE_UPLOADS/oldfile).unlink(missing_ok=True)
        except (OSError,TypeError): pass
    notify_owner_action(c,f'tutor-documents:{g.user["id"]}:{int(time.time())}','Dossier tuteur à vérifier',f'{g.user["display_name"]} a déposé son diplôme et sa CNIB.',url_for('owner_tutor_documents'))
    log_action('tutor_documents_submitted','tutor_documents',g.user['id'],'Deux pièces privées soumises'); c.commit(); flash('Documents transmis. Seul le propriétaire peut les consulter et statuer.','success'); return redirect(url_for('tutor_profile'))

@app.route('/owner/tutor-documents')
@roles_required('owner')
def owner_tutor_documents():
    rows=get_db().execute('SELECT d.*,u.username,u.display_name,u.status AS account_status FROM tutor_private_documents d JOIN users u ON u.id=d.tutor_id ORDER BY CASE d.status WHEN \'pending\' THEN 0 ELSE 1 END,d.submitted_at DESC').fetchall()
    return render_template('owner_tutor_documents.html',documents=rows)

@app.route('/owner/tutor-documents/<int:tutor_id>/<kind>')
@roles_required('owner')
def owner_tutor_document_file(tutor_id,kind):
    if kind not in ('diploma','cnib'): abort(404)
    col='diploma_stored' if kind=='diploma' else 'cnib_stored'; name_col='diploma_original' if kind=='diploma' else 'cnib_original'
    row=get_db().execute(f'SELECT {col} AS stored,{name_col} AS original FROM tutor_private_documents WHERE tutor_id=?',(tutor_id,)).fetchone()
    if not row: abort(404)
    path=PRIVATE_UPLOADS/row['stored']
    if not path.is_file(): abort(404)
    return send_file(path,as_attachment=True,download_name=row['original'],conditional=False)

@app.route('/owner/tutor-documents/<int:tutor_id>/decision', methods=['POST'])
@roles_required('owner')
def review_tutor_documents(tutor_id):
    c=get_db(); decision=request.form.get('decision'); note=request.form.get('note','').strip()[:500]
    if decision not in ('approve','reject'): abort(400)
    row=c.execute('SELECT * FROM tutor_private_documents WHERE tutor_id=?',(tutor_id,)).fetchone()
    if not row: abort(404)
    c.execute('UPDATE tutor_private_documents SET status=?,reviewed_by=?,reviewed_at=?,review_note=? WHERE tutor_id=?',('approved' if decision=='approve' else 'rejected',g.user['id'],now(),note,tutor_id))
    if decision=='approve':
        c.execute("UPDATE tutor_profiles SET status='approved' WHERE user_id=? AND status IN ('pending_review','draft')",(tutor_id,))
        body='Ton diplôme et ta CNIB ont été vérifiés. Ton dossier est validé.'
    else: body='Tes documents ont été refusés. Consulte la note du propriétaire puis dépose de nouveaux scans.'
    create_notification(c,tutor_id,'tutor_documents_decision','Vérification du dossier tuteur',body,url_for('tutor_profile'),f'tutor-docs-result:{tutor_id}:{now()}')
    log_action('tutor_documents_reviewed','tutor_documents',tutor_id,f'{decision}; note={note}'); c.commit(); flash('Dossier traité.','success'); return redirect(url_for('owner_tutor_documents'))

@app.route('/complaints', methods=['GET','POST'])
@roles_required('learner','teacher')
def complaints_page():
    c=get_db()
    if request.method=='POST':
        try: target_id=int(request.form.get('target_user_id','0'))
        except ValueError: abort(400)
        category=request.form.get('category','other').strip()[:80]; subject=request.form.get('subject','').strip()[:160]; details=request.form.get('details','').strip()[:5000]
        target=c.execute("SELECT id,role FROM users WHERE id=? AND status='approved'",(target_id,)).fetchone()
        if not target or target['role']=='owner' or target_id==g.user['id']:
            flash('Choisis un autre membre approuvé. Le formulaire ne transmet pas de réclamation contre le compte propriétaire.','danger'); return redirect(url_for('complaints_page'))
        if not subject or len(details)<20: flash('Le sujet et un motif détaillé d’au moins 20 caractères sont requis.','danger'); return redirect(url_for('complaints_page'))
        cur=c.execute('INSERT INTO complaints(complainant_id,target_user_id,category,subject,details,created_at) VALUES(?,?,?,?,?,?)',(g.user['id'],target_id,category,subject,details,now()))
        notify_owner_action(c,f'complaint:{cur.lastrowid}','Nouvelle réclamation',f'{g.user["display_name"]} a soumis une réclamation nécessitant examen.',url_for('owner_complaints'))
        create_notification(c,target_id,'complaint_received','Réclamation reçue','Une réclamation te concernant a été enregistrée. Le propriétaire l’examinera de façon confidentielle.',url_for('complaints_page'),f'complaint-target:{cur.lastrowid}')
        log_action('complaint_created','complaint',cur.lastrowid,f'target={target_id}; category={category}'); c.commit(); flash('Réclamation enregistrée. Le propriétaire est alerté.','success'); return redirect(url_for('complaints_page'))
    targets=c.execute("SELECT id,username,display_name,role FROM users WHERE status='approved' AND id<>? AND role<>'owner' ORDER BY display_name",(g.user['id'],)).fetchall()
    rows=c.execute('SELECT cp.*,u.display_name AS target_name FROM complaints cp JOIN users u ON u.id=cp.target_user_id WHERE cp.complainant_id=? ORDER BY cp.id DESC LIMIT 50',(g.user['id'],)).fetchall()
    return render_template('complaints.html',targets=targets,complaints=rows,roles=ROLES)

@app.route('/owner/complaints')
@roles_required('owner')
def owner_complaints():
    rows=get_db().execute('SELECT cp.*,a.display_name AS complainant_name,a.username AS complainant_username,t.display_name AS target_name,t.username AS target_username FROM complaints cp JOIN users a ON a.id=cp.complainant_id JOIN users t ON t.id=cp.target_user_id ORDER BY CASE cp.status WHEN \'pending\' THEN 0 WHEN \'investigating\' THEN 1 ELSE 2 END,cp.id DESC LIMIT 300').fetchall()
    return render_template('owner_complaints.html',complaints=rows)

@app.route('/owner/complaints/<int:complaint_id>/decision', methods=['POST'])
@roles_required('owner')
def owner_complaint_decision(complaint_id):
    c=get_db(); decision=request.form.get('decision'); note=request.form.get('owner_response','').strip()[:2000]
    if decision not in ('investigating','resolved','dismissed'): abort(400)
    row=c.execute('SELECT * FROM complaints WHERE id=?',(complaint_id,)).fetchone()
    if not row: abort(404)
    c.execute('UPDATE complaints SET status=?,owner_response=?,reviewed_by=?,reviewed_at=? WHERE id=?',(decision,note,g.user['id'],now(),complaint_id))
    for uid in {row['complainant_id'],row['target_user_id']}:
        create_notification(c,uid,'complaint_decision','Mise à jour d’une réclamation',f'Le statut de la réclamation #{complaint_id} est désormais : {decision}. {note}',url_for('complaints_page'),f'complaint-status:{complaint_id}:{decision}:{uid}')
    log_action('complaint_decision','complaint',complaint_id,f'{decision}; {note}'); c.commit(); flash('Réclamation mise à jour.','success'); return redirect(url_for('owner_complaints'))

def _chat_retention_worker_loop():
    """Background periodic cleanup; per-database lease coordinates multiple WSGI workers."""
    while True:
        time.sleep(60)
        try:
            with app.app_context():
                _run_chat_retention_cleanup(force=True)
        except Exception as exc:
            app.logger.warning('Worker de rétention des chats en échec (%s)', type(exc).__name__)


# Automatic retention should not require a browser to keep requesting pages. Each WSGI
# process may have this daemon, but the DB lease ensures only one does the work per pass.
# Unit tests can turn it off before importing this module.
if os.environ.get('CAMPUS_DISABLE_CHAT_RETENTION_WORKER', '').strip().lower() not in {'1', 'true', 'yes'}:
    threading.Thread(target=_chat_retention_worker_loop, name='campus-chat-retention', daemon=True).start()


def _session_lifecycle_worker_loop():
    """Poll only due tutoring sessions while the web process is alive."""
    while True:
        time.sleep(5)
        try:
            # Internal context supplies URL/audit helpers but no authenticated identity.
            with app.test_request_context('/_internal/session-lifecycle'):
                result=_process_due_tutor_sessions(100)
                if result['checked']:
                    app.logger.info('Worker d’échéances : %s dossiers, %s transitions.',result['checked'],result['transitioned'])
        except Exception as exc:
            app.logger.warning('Worker de fin automatique des séances en échec (%s)',type(exc).__name__)


# This daemon runs while the web process is alive. The request-triggered lifecycle hook
# also catches overdue sessions after a sleeping Render free instance wakes up.
if os.environ.get('CAMPUS_DISABLE_SESSION_LIFECYCLE_WORKER', '').strip().lower() not in {'1', 'true', 'yes'}:
    threading.Thread(target=_session_lifecycle_worker_loop, name='campus-session-lifecycle', daemon=True).start()


if __name__=='__main__':
    if os.environ.get('VAGABOND_PRODUCTION')=='1':
        raise SystemExit('Ne lance pas le serveur de développement en production. Configure un serveur WSGI dédié.')
    app.run(host=os.environ.get('VAGABOND_HOST','127.0.0.1'),port=int(os.environ.get('VAGABOND_PORT','5000')),debug=False)


