from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app.py").read_text(encoding="utf-8")
PANEL = (ROOT / "templates" / "_live_call_panel.html").read_text(encoding="utf-8")
SCRIPT = (ROOT / "templates" / "_live_call_script.html").read_text(encoding="utf-8")
CSS = (ROOT / "static" / "style.css").read_text(encoding="utf-8")

def test_screen_sharing_is_video_only_and_limited_in_tutor_ui():
    assert "getDisplayMedia" in SCRIPT
    assert "replaceTrack(track)" in SCRIPT
    assert "live_call_context_type in ['tutor_session','workspace']" in PANEL
    assert "current_user.role in ['teacher','admin','owner']" in PANEL

def test_shared_annotation_tools_and_text_are_present():
    for marker in ("value=\"pen\"", "value=\"marker\"", "value=\"line\"", "value=\"arrow\"", "value=\"eraser\"", "value=\"text\""):
        assert marker in PANEL
    assert "data-live-call-undo" in PANEL
    assert "data-live-call-clear" in PANEL
    assert "sendAnnotation('text'" in SCRIPT
    assert "sendAnnotation('undo'" in SCRIPT
    assert ".live-call-annotation-canvas.is-embedded" in CSS

def test_annotation_api_checks_joined_participation_and_share_permission():
    route = APP[APP.index("def live_call_annotations_api(call_id):"):APP.index("@app.route('/api/live-calls/<int:call_id>/leave'")]
    assert "participant['status'] != 'joined'" in route
    assert "is_public_test_room = call['context_type'] == 'workspace' and int(call['context_id']) == 0" in route
    assert "is_authorized_tutor_session = call['context_type'] == 'tutor_session' and g.user['role'] in {'teacher', 'admin', 'owner'}" in route
    assert "kind == 'text'" in route
    assert "kind in {'clear', 'undo', 'share_start', 'share_stop'}" in route

def test_annotation_events_are_removed_when_call_ends():
    assert "DELETE FROM live_call_annotations WHERE call_id=?" in APP

def test_each_user_can_have_multiple_device_sessions():
    assert "CREATE TABLE IF NOT EXISTS auth_sessions(" in APP
    assert "SESSION_TTL_DAYS * 24 * 60 * 60" in APP
    assert "Le compte propriétaire est déjà actif dans un autre onglet" not in APP
    assert "Multiple tabs and multiple devices are permitted." in APP


def test_signalling_heartbeats_are_throttled_and_server_error_reference_is_visible():
    route = APP[APP.index("def live_call_signals_api(call_id):"):APP.index("@app.route('/api/live-calls/<int:call_id>/annotations'")]
    assert "timedelta(seconds=10)" in route
    assert "last_seen_at<?" in route
    assert "error.reference=d.reference||null" in SCRIPT
    assert "Référence serveur" in SCRIPT
