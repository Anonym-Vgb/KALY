"""Static regression tests for KALYTRON 2.6.0 coding room.

Run without importing Flask: python -m unittest tests.test_virtual_coding_lab
"""
from pathlib import Path
import ast
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app.py").read_text(encoding="utf-8")


class VirtualCodingLabContractTests(unittest.TestCase):
    def test_public_test_room_requires_approved_login(self):
        self.assertRegex(APP, r"@app\.route\('/session-test'\)\s*@login_required\s*def session_test_room\(")
        self.assertIn("status='approved'", APP[APP.index("def session_test_room") : APP.index("@app.route('/workspaces/<int:workspace_id>'")])
        self.assertIn("live_call_context_id=0", APP[APP.index("def session_test_room") : APP.index("@app.route('/workspaces/<int:workspace_id>'")])

    def test_public_room_reuses_reserved_workspace_context(self):
        context = APP[APP.index("def _live_call_context") : APP.index("def _live_iso_seconds")]
        self.assertIn("if context_type == 'workspace':", context)
        self.assertIn("if context_id == 0:", context)
        self.assertIn("key': 'workspace:0'", context)
        self.assertIn("url_for('session_test_room')", context)
        self.assertRegex(APP, r"context_type TEXT NOT NULL CHECK\(context_type IN \('community','direct','workspace','tutor_session'\)\)")

    def test_public_test_room_can_share_screen(self):
        annotations = APP[APP.index("def live_call_annotations_api") : APP.index("def live_call_leave_api")]
        self.assertIn("is_public_test_room = call['context_type'] == 'workspace' and int(call['context_id']) == 0", annotations)
        self.assertIn("is_authorized_tutor_session", annotations)

    def test_c_runner_is_authenticated_bounded_and_asynchronous(self):
        route = APP[APP.index("def virtual_code_run_api") : APP.index("def virtual_code_run_status_api")]
        self.assertRegex(APP, r"@app\.route\('/api/code-run', methods=\['POST'\]\)\s*@login_required\s*def virtual_code_run_api")
        self.assertIn("len(source.encode('utf-8')) > 12000", route)
        self.assertIn("len(stdin_text.encode('utf-8')) > 2000", route)
        self.assertIn("'cpu_time_limit': 1.0", route)
        self.assertIn("'wall_time_limit': 5.0", route)
        self.assertIn("'memory_limit': 128000", route)
        self.assertIn("/submissions/?base64_encoded=false&wait=false", route)

    def test_c_result_token_is_bound_to_user_session(self):
        route = APP[APP.index("def virtual_code_run_status_api") : APP.index("# --- Laboratoire de chimie")]
        self.assertIn("token not in tokens", route)
        self.assertIn("@login_required", APP[APP.rfind("@app.route('/api/code-run/<token>'", 0, APP.index("def virtual_code_run_status_api")):APP.index("def virtual_code_run_status_api")])

    def test_virtual_lab_is_embedded_in_every_learning_context(self):
        for relative in (
            "templates/session_test_room.html",
            "templates/workspace_detail.html",
            "templates/tutor_sessions.html",
            "templates/lesson.html",
        ):
            with self.subTest(template=relative):
                self.assertIn("_virtual_coding_lab.html", (ROOT / relative).read_text(encoding="utf-8"))

    def test_all_approved_users_have_a_navigation_link(self):
        base = (ROOT / "templates/base.html").read_text(encoding="utf-8")
        self.assertIn("url_for('session_test_room')", base)
        self.assertIn("Salle de session test", base)

    def test_python_runs_in_a_worker_and_keeps_code_local(self):
        worker = (ROOT / "static/virtual_python_worker.js").read_text(encoding="utf-8")
        client = (ROOT / "static/virtual_coding_lab.js").read_text(encoding="utf-8")
        self.assertIn("pyodide.js", worker)
        self.assertIn("runPythonAsync", worker)
        self.assertIn("new Worker(workerUrl)", client)
        self.assertIn("localStorage.setItem(storageKey(language), editor.value)", client)
        self.assertIn("Le code Python n’est pas envoyé au serveur KALYTRON", client)

    def test_c_runner_uses_remote_sandbox_and_not_app_subprocess(self):
        client = (ROOT / "static/virtual_coding_lab.js").read_text(encoding="utf-8")
        self.assertIn("fetch(runUrl", client)
        self.assertIn("url_for('virtual_code_run_api')", (ROOT / "templates/_virtual_coding_lab.html").read_text(encoding="utf-8"))
        self.assertNotIn("subprocess.Popen", APP[APP.index("def virtual_code_run_api") : APP.index("def virtual_code_run_status_api")])

    def test_workspace_and_public_room_are_not_commercial_sessions(self):
        page = (ROOT / "templates/session_test_room.html").read_text(encoding="utf-8")
        self.assertIn("sans paiement", page.lower())
        self.assertIn("public-session-test", page)
        self.assertNotIn("tutor_session_id", page)

    def test_version_and_documentation_exist(self):
        self.assertEqual((ROOT / "VERSION.txt").read_text(encoding="utf-8").strip(), "2.6.0")
        self.assertTrue((ROOT / "FONCTION_ORDINATEUR_VIRTUEL_2.5.0.md").is_file())
        self.assertIn("Judge0", (ROOT / "FONCTION_ORDINATEUR_VIRTUEL_2.5.0.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
