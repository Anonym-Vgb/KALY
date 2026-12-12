"""Regression contracts for scheduling classroom video sessions."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app.py").read_text(encoding="utf-8")
BASE = (ROOT / "templates" / "base.html").read_text(encoding="utf-8")
DASH = (ROOT / "templates" / "dashboard.html").read_text(encoding="utf-8")
SESSIONS = (ROOT / "templates" / "class_sessions.html").read_text(encoding="utf-8")
DIRECT = (ROOT / "templates" / "direct_chat.html").read_text(encoding="utf-8")


def _route(start, end):
    return APP[APP.index(start):APP.index(end, APP.index(start))]


def test_teacher_and_owner_have_a_single_clear_schedule_entry():
    route = _route("def class_sessions_page():", "@app.route('/class-sessions/<int:session_id>/join')")
    assert "can_schedule = role in ('teacher', 'owner')" in route
    assert "url_for('class_sessions_page')" in BASE
    assert "＋ Programmer une séance" in BASE
    assert "＋ Programmer une séance visio" in DASH
    assert "class_sessions_page" in (ROOT / "templates" / "owner_control_center.html").read_text(encoding="utf-8")


def test_students_see_their_invites_in_the_same_hub():
    route = _route("def class_sessions_page():", "@app.route('/class-sessions/<int:session_id>/join')")
    assert "JOIN tutor_workspace_members m" in route
    assert "m.user_id=?" in route
    assert "Mes invitations" in SESSIONS


def test_scheduling_sends_private_message_and_notification_with_join_url():
    route = _route("def class_sessions_page():", "@app.route('/class-sessions/<int:session_id>/join')")
    assert "INSERT INTO direct_messages(sender_id,recipient_id,message,created_at,read_at)" in route
    assert "url_for('class_session_join', session_id=class_session_id)" in route
    assert "create_notification(c, uid, 'class_session_invite'" in route
    assert "Rejoindre la séance" in route
    assert "chat-session-invite-link" in DIRECT


def test_schedule_creation_is_non_commercial_and_access_is_controlled():
    route = _route("def class_sessions_page():", "@app.route('/class-sessions/<int:session_id>/join')")
    join_route = _route("def class_session_join(session_id):", "def class_session_cancel(session_id):")
    assert "INSERT INTO tutor_sessions" not in route
    assert "INSERT INTO token_ledger" not in route
    assert "if not invite_ids" in route
    assert "is_host or is_invited" in join_route
    assert "timedelta(minutes=30 if is_host else 10)" not in join_route
    assert "join-code" in APP
    assert "access_code" in APP[APP.index("def class_session_join_code") : APP.index("def class_session_join(session_id)")]


def test_schedule_form_explains_local_time_and_invitation_flow():
    assert "Date et heure (facultatif)" in SESSIONS
    assert "Laisse vide pour ouvrir la salle immédiatement" in SESSIONS
    assert "message privé" in SESSIONS.lower()
    assert "30 maximum" in SESSIONS
    assert "class-session-select-visible" in SESSIONS
    assert "class-session-clear-selection" in SESSIONS


def test_owner_and_tutor_nav_is_separate_from_paid_workspaces():
    assert "＋ Programmer une séance" in BASE
    assert "Salles privées payantes" in BASE
    workspace_route = _route("def workspaces_page():", "@app.route('/class-sessions', methods=['GET', 'POST'])")
    assert "NOT EXISTS(SELECT 1 FROM class_sessions" in workspace_route


def test_class_session_room_returns_to_the_schedule_not_paid_workspaces():
    room = (ROOT / "templates" / "workspace_detail.html").read_text(encoding="utf-8")
    assert "url_for('class_sessions_page') if planned_class_session else url_for('workspaces_page')" in room
    assert "SÉANCE DE COURS · SANS PAIEMENT" in room
    assert "Discussion de la séance" in room
    assert "Documents du cours" in room
    assert "Terminer la séance" in room
