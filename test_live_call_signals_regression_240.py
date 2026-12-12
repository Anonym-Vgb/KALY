from pathlib import Path
import sqlite3

ROOT = Path(__file__).resolve().parent
APP = (ROOT / "app.py").read_text(encoding="utf-8")
SCRIPT = (ROOT / "templates" / "_live_call_script.html").read_text(encoding="utf-8")
BASE = (ROOT / "templates" / "base.html").read_text(encoding="utf-8")
OWNER_CSS = (ROOT / "static" / "owner_suite.css").read_text(encoding="utf-8")

def _signals_route():
    start = APP.index("def live_call_signals_api(call_id):")
    end = APP.index("@app.route('/api/live-calls/<int:call_id>/annotations'", start)
    return APP[start:end]

def test_signals_query_binds_call_recipient_and_cursor():
    route = _signals_route()
    assert "WHERE call_id=? AND recipient_id=? AND id>? ORDER BY id LIMIT 120" in route
    assert "(call_id, g.user['id'], after_id)).fetchall()" in route
    assert "(call_id, after_id)).fetchall()" not in route

def test_signals_query_returns_only_the_current_receivers_messages():
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE live_call_signals (id INTEGER, call_id INTEGER, sender_id INTEGER, recipient_id INTEGER, signal_type TEXT, payload_json TEXT, created_at TEXT)")
    db.executemany("INSERT INTO live_call_signals VALUES(?,?,?,?,?,?,?)", [
        (1, 9, 10, 11, "offer", "{}", "now"),
        (2, 9, 11, 10, "answer", "{}", "now"),
        (3, 9, 10, 12, "candidate", "{}", "now"),
    ])
    sql = "SELECT id,sender_id,recipient_id,signal_type,payload_json,created_at FROM live_call_signals WHERE call_id=? AND recipient_id=? AND id>? ORDER BY id LIMIT 120"
    rows = db.execute(sql, (9, 11, 0)).fetchall()
    assert [row[0] for row in rows] == [1]

def test_client_shows_one_error_per_failure_type_not_one_per_server_reference():
    assert "__lastSignalFingerprint" in SCRIPT
    assert "__lastSignalNotifiedAt" in SCRIPT
    assert ">20000" in SCRIPT

def test_turn_is_loaded_before_invitee_joins_media():
    join = SCRIPT[SCRIPT.index("async function joinCall()") : SCRIPT.index("async function resumeCall()") ]
    resume = SCRIPT[SCRIPT.index("async function resumeCall()") : SCRIPT.index("async function laterCall()") ]
    assert "await loadIceServers()" in join
    assert "await loadIceServers()" in resume

def test_owner_pages_use_the_unified_editorial_theme():
    assert "owner_suite.css" in BASE
    assert "owner_hacker.css" not in BASE
    assert "owner-suite-theme" in BASE
    for color in ("#302330", "#b94f3d", "#557c68", "#f6f1ed"):
        assert color in OWNER_CSS

def test_owner_radar_is_collapsed_by_default():
    assert 'class="owner-surveillance is-collapsed"' in BASE
    assert 'id="owner-surveillance-body" hidden' in BASE
    assert "setOpen(pref==='1')" in BASE
