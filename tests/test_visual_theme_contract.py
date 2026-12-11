from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

def test_theme_has_dark_surface_and_light_contrast_rules():
    css = (ROOT / "static" / "style.css").read_text(encoding="utf-8")
    assert ':root[data-theme="dark"] .learning-objectives' in css
    assert ':root:not([data-theme="dark"]) body' in css
    assert 'prefers-reduced-motion:reduce' in css

def test_radar_controls_have_styling():
    css = (ROOT / "static" / "style.css").read_text(encoding="utf-8")
    assert '.owner-radar-tools' in css
    assert '.owner-radar-tool-actions' in css
