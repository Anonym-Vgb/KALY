from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

def test_radar_live_controls_exist():
    html = (ROOT / "templates" / "base.html").read_text(encoding="utf-8")
    for marker in ("owner-radar-search", "owner-radar-refresh", "owner-radar-pause", "owner-radar-updated"):
        assert marker in html

def test_radar_refresh_uses_live_events_and_slow_fallback():
    html = (ROOT / "templates" / "base.html").read_text(encoding="utf-8")
    assert "CampusLive?.subscribe" in html
    assert "setInterval(()=>{if(!window.CampusLive?.connected)safeRefresh()},30000)" in html
