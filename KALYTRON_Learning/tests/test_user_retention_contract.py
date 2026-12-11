from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app.py").read_text(encoding="utf-8")
DASH = (ROOT / "templates" / "dashboard.html").read_text(encoding="utf-8")
OWNER = (ROOT / "templates" / "owner_retention.html").read_text(encoding="utf-8")
BASE = (ROOT / "templates" / "base.html").read_text(encoding="utf-8")
CSS = (ROOT / "static" / "style.css").read_text(encoding="utf-8")

def test_weekly_goal_table_and_validation_exist():
    assert "CREATE TABLE IF NOT EXISTS learner_weekly_goals" in APP
    assert "UNIQUE(user_id,week_start)" in APP
    assert "@app.route('/learning-goal', methods=['POST'])" in APP
    assert "if target not in (1, 2, 3, 5, 7, 10, 14)" in APP

def test_dashboard_uses_actual_learning_data():
    assert "_learner_dashboard_context" in APP
    assert "lesson_progress" in APP and "assignment_submissions" in APP
    assert "continue_course" in DASH and "open_assignments" in DASH
    assert "set_learning_goal" in DASH and "csrf_token()" in DASH

def test_recommendations_use_courses_not_already_enrolled():
    assert "NOT EXISTS (SELECT 1 FROM enrollments e WHERE e.course_id=c.id AND e.user_id=?)" in APP
    assert "preferred_subjects" in APP and "learning_suggestions" in DASH

def test_owner_analytics_are_owner_only_and_aggregate():
    assert "@app.route('/owner/retention')" in APP
    assert "@roles_required('owner')\ndef owner_retention" in APP
    assert "active_users_7d" in APP and "learners_activated" in APP
    assert "conversations privées" in OWNER.lower()
    assert "owner_retention" in BASE

def test_accessible_responsive_styles_exist():
    assert "role=\"progressbar\"" in DASH
    assert "@media(max-width:760px)" in CSS
    assert ':root[data-theme="dark"] .learner-weekly-goal' in CSS
