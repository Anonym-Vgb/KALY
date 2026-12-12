from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_dark_theme_declares_complete_surface_tokens():
    css = (ROOT / "static" / "style.css").read_text(encoding="utf-8")
    for token in ("--surface:", "--surface-soft:", "--panel:", "--card:", "--text:", "--muted:", "--border:", "--line:"):
        assert token in css
    assert ':root[data-theme="dark"]' in css


def test_form_labels_and_navigation_are_high_contrast_in_dark_mode():
    css = (ROOT / "static" / "style.css").read_text(encoding="utf-8")
    for selector in ("form label", ".nav-group > summary", ".nav-menu > a", ".nav-menu small", ".qcm-options label"):
        assert selector in css
    assert "color: #d8e2f1 !important" in css
    assert "color: #edf2fb !important" in css


def test_cards_and_management_surfaces_have_dark_overrides():
    css = (ROOT / "static" / "style.css").read_text(encoding="utf-8")
    for selector in (".ops-panel", ".gov-panel", ".help-ticket-card", ".owner-action-card", ".assignment-card"):
        assert selector in css
    assert "background-color: #182335 !important" in css
    assert "border-color: #36445b !important" in css


def test_base_template_busts_old_css_cache():
    base = (ROOT / "templates" / "base.html").read_text(encoding="utf-8")
    assert "release_271_polish.css" in base and "v=3.0.0" in base
    assert "kalytron_300_refinement.css" in base and "v=3.0.0" in base
    assert "v=1.6.1-fidelisation-assistance" not in base


def test_external_object_storage_integration_was_not_carried_forward():
    app = (ROOT / "app.py").read_text(encoding="utf-8")
    requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    for marker in ("CAMPUS_R2_", "CAMPUS_STORAGE_ENDPOINT_URL", "Filebase"):
        assert marker not in app
    assert "boto3" not in requirements.lower()
    assert 'os.environ.get("DATABASE_URL"' in app or "os.environ.get('DATABASE_URL'" in app
