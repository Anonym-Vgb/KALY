from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app.py").read_text(encoding="utf-8")
PANEL = (ROOT / "templates" / "_live_call_panel.html").read_text(encoding="utf-8")
SCRIPT = (ROOT / "templates" / "_live_call_script.html").read_text(encoding="utf-8")


def test_supabase_signup_rejections_are_actionable():
    for marker in (
        "signup_disabled",
        "email_provider_disabled",
        "redirect_url_not_allowed",
        "over_email_send_rate_limit",
        "SUPABASE_PUBLISHABLE_KEY",
        "SUPABASE_REDIRECT_URL",
    ):
        assert marker in APP


def test_turn_credentials_are_issued_only_through_authenticated_route():
    route = APP[APP.index("def live_call_ice_servers_api():"):APP.index("@app.route('/api/live-calls/context'")]
    assert "@login_required" in APP[APP.index("@app.route('/api/live-calls/ice-servers'"):APP.index("def live_call_ice_servers_api():")]
    assert "METERED_TURN_API_KEY" in route
    assert "/api/v1/turn/credentials" in APP
    assert "METERED_APP_NAME" in APP
    assert "Cache-Control" in route
    assert "turn_configured" in route


def test_browser_never_receives_long_lived_turn_secret():
    assert "METERED_TURN_API_KEY" not in SCRIPT
    assert "METERED_TURN_API_KEY" not in PANEL
    assert "data-ice-servers-api" in PANEL
    assert "loadIceServers" in SCRIPT


def test_live_call_uses_turn_when_available_and_reports_missing_turn():
    assert "iceServers:getIceServers()" in SCRIPT
    assert "Relais TURN gratuit non configuré" in SCRIPT
    assert "data.provider==='expressturn'?'ExpressTURN'" in SCRIPT
    assert "Relais ${providerName} configuré" in SCRIPT


def test_remote_audio_and_video_tracks_use_separate_media_elements():
    assert "tile.__videoStream=new MediaStream()" in SCRIPT
    assert "tile.__audioStream=new MediaStream()" in SCRIPT
    assert "stream.addTrack(track)" in SCRIPT
    assert "document.createElement('audio')" in SCRIPT
    assert "Activer le son des participants" in SCRIPT


def test_muted_video_autoplay_cannot_hide_blocked_remote_audio_control():
    assert "if(track.kind==='audio')playRemoteAudio(media);" in SCRIPT
    assert "else if(media?.play)media.play().catch(()=>{});" in SCRIPT
    assert "function playRemoteAudio(audio)" in SCRIPT
