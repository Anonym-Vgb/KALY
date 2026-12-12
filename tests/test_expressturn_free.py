from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app.py").read_text(encoding="utf-8")
RENDER = (ROOT / "render.yaml").read_text(encoding="utf-8")
ENV_EXAMPLE = (ROOT / ".env.example").read_text(encoding="utf-8")
SCRIPT = (ROOT / "templates" / "_live_call_script.html").read_text(encoding="utf-8")


def test_expressturn_free_uses_long_term_credentials_without_secret_key():
    assert "EXPRESSTURN_USERNAME = os.environ.get('EXPRESSTURN_USERNAME'" in APP
    assert "EXPRESSTURN_PASSWORD = os.environ.get('EXPRESSTURN_PASSWORD'" in APP
    assert "'username': EXPRESSTURN_USERNAME" in APP
    assert "'credential': EXPRESSTURN_PASSWORD" in APP
    assert "EXPRESSTURN_SECRET_KEY" not in APP


def test_expressturn_configuration_contains_udp_and_tcp_turn_urls():
    assert "free.expressturn.com:3478" in RENDER
    assert "turn:{endpoint}?transport=udp" in APP
    assert "turn:{endpoint}?transport=tcp" in APP
    assert "_fallback_ice_servers() +" in APP


def test_render_declares_expressturn_credentials_as_private_environment_values():
    assert "key: EXPRESSTURN_SERVER\n        value: free.expressturn.com:3478" in RENDER
    assert "key: EXPRESSTURN_USERNAME\n        sync: false" in RENDER
    assert "key: EXPRESSTURN_PASSWORD\n        sync: false" in RENDER
    assert "EXPRESSTURN_USERNAME=" in ENV_EXAMPLE
    assert "EXPRESSTURN_PASSWORD=" in ENV_EXAMPLE


def test_expressturn_ice_settings_are_only_sent_by_authenticated_no_store_route():
    route_start = APP.index("@app.route('/api/live-calls/ice-servers'")
    route_end = APP.index("@app.route('/api/live-calls/context'", route_start)
    route = APP[route_start:route_end]
    assert "@login_required" in route
    assert "if EXPRESSTURN_USERNAME or EXPRESSTURN_PASSWORD" in route
    assert "provider': 'expressturn'" in route
    assert "Cache-Control" in route
    assert "Cache-Control" in route and "no-store, private" in route


def test_browser_only_receives_ice_configuration_and_reports_provider_status():
    assert "METERED_TURN_API_KEY" not in SCRIPT
    assert "username:" not in SCRIPT and "credential:" not in SCRIPT
    assert "data.iceServers" in SCRIPT
    assert "data.provider==='expressturn'?'ExpressTURN'" in SCRIPT
    assert "Relais ${providerName} configuré" in SCRIPT
    assert "Relais TURN gratuit non configuré" in SCRIPT
