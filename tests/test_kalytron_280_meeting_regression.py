from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = (ROOT / 'templates' / '_live_call_script.html').read_text(encoding='utf-8')
PANEL = (ROOT / 'templates' / '_live_call_panel.html').read_text(encoding='utf-8')
MEETING = (ROOT / 'templates' / 'meeting_room.html').read_text(encoding='utf-8')
APP = (ROOT / 'app.py').read_text(encoding='utf-8')
CSS = (ROOT / 'static' / 'meeting.css').read_text(encoding='utf-8')


def test_remote_audio_uses_dedicated_audio_element():
    assert "document.createElement('audio')" in SCRIPT
    assert "track.kind==='audio'?tile.__audioStream:tile.__videoStream" in SCRIPT
    assert "audio.volume=1" in SCRIPT
    assert 'data-meeting-audio-unlock' in PANEL


def test_local_microphone_track_is_required_and_live():
    assert "localStream.getAudioTracks().filter(track=>track.readyState==='live')" in SCRIPT
    assert "pc.addTrack(track,localStream)" in SCRIPT


def test_browser_audio_autoplay_has_user_gesture_fallback():
    assert "meetingAudioUnlock?.addEventListener('click'" in SCRIPT
    assert 'audio.play()' in SCRIPT


def test_meeting_exit_is_a_leave_action_not_a_plain_return_link():
    assert 'data-meeting-leave' in MEETING
    assert "[data-meeting-leave]" in SCRIPT
    assert "window.location.replace('/dashboard')" in SCRIPT


def test_leave_endpoint_is_idempotent_for_stale_tabs():
    block = APP[APP.index('def live_call_leave_api(call_id):'):APP.index("@app.route('/api/tutor-sessions", APP.index('def live_call_leave_api(call_id):'))]
    assert "'already_closed': True" in block
    assert "'already_left': True" in block


def test_left_or_ended_meeting_does_not_render_a_404_page():
    block = APP[APP.index('def meeting_room(call_id):'):APP.index("@app.route('/api/live-calls/ice-servers')")]
    assert "redirect(url_for('dashboard'))" in block


def test_mobile_meeting_layout_has_compact_controls_and_safe_area():
    assert '@media(max-width:760px)' in CSS
    assert 'env(safe-area-inset-bottom)' in CSS
    assert 'overflow-x:auto' in CSS
    assert 'min-height:220px' in CSS
