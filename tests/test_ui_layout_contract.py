"""Static UI contracts for long descriptions, homework files and responsive cards."""
from pathlib import Path
from jinja2 import Environment, FileSystemLoader

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / 'templates'
CSS = ROOT / 'static' / 'style.css'


def test_all_templates_parse_after_display_refactor():
    env = Environment(loader=FileSystemLoader(str(TEMPLATES)))
    templates = sorted(TEMPLATES.glob('*.html'))
    assert len(templates) >= 90
    for template in templates:
        env.parse(template.read_text(encoding='utf-8'))


def test_tutor_directory_has_wrapped_and_expandable_biographies():
    source = (TEMPLATES / 'tutors.html').read_text(encoding='utf-8')
    assert 'tutor-directory-card' in source
    assert 'tutor-bio-preview' in source
    assert 'Lire la présentation complète' in source
    assert 'tutor-qualifications' in source
    css = CSS.read_text(encoding='utf-8')
    assert '.tutor-directory-grid' in css
    assert 'overflow-wrap: anywhere' in css
    assert '-webkit-line-clamp: 4' in css


def test_assignment_cards_show_clear_metadata_and_long_instructions_safely():
    source = (TEMPLATES / 'assignments.html').read_text(encoding='utf-8')
    assert 'assignment-instructions-preview' in source
    assert 'Lire toutes les consignes' in source
    assert 'assignment-meta-grid' in source
    assert 'assignment-main-action' in source
    css = CSS.read_text(encoding='utf-8')
    assert '.assignment-grid' in css
    assert '.assignment-meta-grid' in css
    assert '.assignment-management-table' in css


def test_session_homework_files_are_visually_distinct_and_wrap_long_names():
    source = (TEMPLATES / 'tutor_sessions.html').read_text(encoding='utf-8')
    assert 'session-homework-card' in source
    assert 'assessment-file-tile' in source
    assert 'Copie remise par l’élève' in source
    assert 'Enregistrer la note et les explications' in source
    css = CSS.read_text(encoding='utf-8')
    assert '.assessment-file-tile' in css
    assert '.session-assessment-instructions' in css
    assert '.session-assessment-submit input[type="file"]' in css


def test_tutor_review_console_uses_responsive_cards_and_wrapped_copy():
    source = (TEMPLATES / 'admin_tutor_profiles.html').read_text(encoding='utf-8')
    assert 'tutor-profile-review-grid' in source
    assert 'Afficher les diplômes et qualifications' in source
    css = CSS.read_text(encoding='utf-8')
    assert '.tutor-profile-review-grid' in css
    assert '.tutor-review-long-copy' in css


def test_stylesheet_cache_key_is_bumped_for_the_new_layout():
    source = (TEMPLATES / 'base.html').read_text(encoding='utf-8')
    assert "filename='style.css') }}?v=2.3.0-studio-redesign" in source


def test_public_tutor_profile_displays_approved_description_without_private_files():
    app_source = (ROOT / 'app.py').read_text(encoding='utf-8')
    template = (TEMPLATES / 'profile.html').read_text(encoding='utf-8')
    assert "SELECT headline,subjects,bio,qualifications FROM tutor_profiles WHERE user_id=? AND status='approved'" in app_source
    assert 'tutor_details=tutor_details' in app_source
    assert 'public-tutor-profile-copy' in template
    assert 'Voir les diplômes et qualifications déclarés' in template
    assert 'tutor_private_documents' not in template
