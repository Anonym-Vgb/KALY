from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / 'app.py').read_text(encoding='utf-8')
BASE = (ROOT / 'templates' / 'base.html').read_text(encoding='utf-8')
MEETING = (ROOT / 'templates' / 'meeting_room.html').read_text(encoding='utf-8')
SCRIPT = (ROOT / 'templates' / '_live_call_script.html').read_text(encoding='utf-8')
CSS = (ROOT / 'static' / 'kalytron_300_refinement.css').read_text(encoding='utf-8')


def test_release_version_and_cache_busting_are_aligned():
    assert (ROOT / 'VERSION.txt').read_text(encoding='utf-8').strip() == '3.0.0'
    assert "filename='style.css') }}?v=3.0.0" in BASE
    assert "filename='kalytron_300_refinement.css') }}?v=3.0.0" in BASE
    assert "filename='meeting.css') }}?v=3.0.0" in BASE


def test_mobile_viewport_supports_safe_areas_and_responsive_controls():
    assert 'viewport-fit=cover' in BASE
    assert 'env(safe-area-inset-bottom)' in (ROOT / 'static' / 'meeting.css').read_text(encoding='utf-8')
    assert '@media(max-width:560px)' in CSS
    assert 'overflow-x:auto' in CSS
    assert ':focus-visible' in CSS


def test_meeting_audio_unlock_only_tracks_audio_playback():
    assert "if(track.kind==='audio')playRemoteAudio(media);" in SCRIPT
    assert 'showRemoteAudioUnlock()' in SCRIPT
    assert 'hideRemoteAudioUnlock()' in SCRIPT
    assert 'refreshRemoteAudioUnlock();' in SCRIPT


def test_deleted_meeting_id_returns_to_dashboard():
    block = APP[APP.index('def meeting_room(call_id):'):APP.index("@app.route('/api/live-calls/ice-servers')")]
    assert 'if not call:' in block
    assert "redirect(url_for('dashboard'))" in block
    assert 'Cette réunion n’est plus disponible' in block


def test_display_capture_is_permitted_only_for_same_origin():
    assert 'display-capture=(self)' in APP


def test_meeting_exit_is_still_an_explicit_action():
    assert 'data-meeting-leave' in MEETING
    assert "window.location.replace('/dashboard')" in SCRIPT


def test_security_headers_keep_web_rtc_features_available():
    assert 'Referrer-Policy' in APP
    assert 'X-Content-Type-Options' in APP
    assert 'X-Frame-Options' in APP
    assert 'camera=(self), microphone=(self), display-capture=(self)' in APP


def test_standalone_security_pages_receive_current_mobile_styles():
    for name in ('owner_mfa_verify.html', 'maintenance.html'):
        source = (ROOT / 'templates' / name).read_text(encoding='utf-8')
        assert 'viewport-fit=cover' in source
        assert 'v=3.0.0' in source
        assert 'kalytron_300_refinement.css' in source
