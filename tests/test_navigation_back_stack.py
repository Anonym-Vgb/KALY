from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_global_back_uses_per_tab_navigation_stack_before_home_fallback():
    source = (ROOT / 'templates' / 'base.html').read_text(encoding='utf-8')
    assert 'vc-navigation-stack-v1' in source
    assert "navType==='back_forward'" in source
    assert "if(cursor>0)target=stack[cursor-1]||''" in source
    assert 'const appHome=' in source


def test_back_stack_only_accepts_same_origin_local_paths():
    source = (ROOT / 'templates' / 'base.html').read_text(encoding='utf-8')
    assert "x.startsWith('/')&&!x.startsWith('//')" in source
    assert "u.origin!==window.location.origin" in source
    assert "u.pathname.startsWith('//')" in source


def test_back_button_does_not_inject_legacy_tab_token():
    source = (ROOT / 'templates' / 'base.html').read_text(encoding='utf-8')
    assert "u.searchParams.set('tab_session',activeTabToken)" not in source
    assert "u.searchParams.delete('tab_session')" in source
