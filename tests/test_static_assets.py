# /tests/test_static_assets.py
"""Static contracts complement, rather than replace, real browser/WCAG tests."""
from html.parser import HTMLParser
from pathlib import Path
import re

ROOT=Path(__file__).resolve().parents[1]

class Document(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tags=[]
    def handle_starttag(self, tag, attrs):
        self.tags.append((tag,dict(attrs)))
    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag,attrs)


def test_source_path_headers():
    paths=[ROOT/'start.py']
    for directory in ('marketmirror','scripts','frontend','tests'):
        paths.extend(p for p in (ROOT/directory).rglob('*') if p.suffix in ('.py','.js','.mjs','.cjs','.sql','.html','.css'))
    for path in paths:
        assert '/'+path.relative_to(ROOT).as_posix() in path.read_text(encoding='utf-8').splitlines()[0], str(path)


def test_html_routes_and_script_inventory():
    parser=Document();parser.feed((ROOT/'frontend'/'index.html').read_text(encoding='utf-8'))
    ids=[a['id'] for _,a in parser.tags if 'id' in a]
    assert len(ids)==len(set(ids))
    assert [a['lang'] for tag,a in parser.tags if tag=='html']==['en']
    assert len([1 for tag,_ in parser.tags if tag=='h1'])==1
    assert len([1 for tag,_ in parser.tags if tag=='main'])==1
    assert all(not name.startswith('on') for _,a in parser.tags for name in a)
    for tag,attrs in parser.tags:
        if tag=='a' and attrs.get('href','').startswith('#'):
            assert attrs['href'][1:] in ids
        if tag=='script':
            assert attrs.get('type')=='module' and attrs.get('src','').startswith('/static/'), 'No inline executable scripts'
            assert (ROOT/'frontend'/attrs['src'].removeprefix('/static/')).is_file()
        if tag=='link' and attrs.get('rel')=='stylesheet':
            assert attrs['href'].startswith('/static/')
            assert (ROOT/'frontend'/attrs['href'].removeprefix('/static/')).is_file()
    assert set(a['name'] for tag,a in parser.tags if tag in ('input','select'))=={'city','year','cash','years','loan','term','answer'}
    assert {a['id'] for tag,a in parser.tags if tag=='form'}=={'scenario','feedback'}
    assert {a['id'] for tag,a in parser.tags if a.get('role')=='status'}=={'status','feedbackStatus','dateAvailability'}


def test_css_has_responsive_focus_and_print_contracts():
    css=(ROOT/'frontend'/'style.css').read_text(encoding='utf-8')
    assert re.search(r'@media\s*\(max-width:\s*760px\)',css)
    assert re.search(r'@media\s+print',css)
    assert ':focus-visible' in css and 'outline:' in css
    assert 'clip-path:polygon' in css
    assert css.count('{')==css.count('}')


def test_modular_layout_and_learning_navigation():
    main=(ROOT/'frontend'/'index.html').read_text(encoding='utf-8')
    assert '<h1>Buy a home or rent and invest?</h1>' in main.split('</header>')[0]
    assert 'class="compact-steps"' in main and 'class="panel steps"' not in main
    lesson=(ROOT/'frontend'/'learn.html').read_text(encoding='utf-8')
    parser=Document();parser.feed(lesson)
    ids=[a['id'] for _,a in parser.tags if 'id' in a]
    assert len(ids)==len(set(ids))
    assert len([a for tag,a in parser.tags if tag=='a' and a.get('class')=='topic-card'])==12
    assert len([a for tag,a in parser.tags if tag=='dialog' and 'lesson-detail' in a.get('class','')])==12
    assert len([a for tag,a in parser.tags if tag=='button' and a.get('class')=='lesson-close'])==12
    assert any(tag=='script' and a.get('src')=='/static/learn.mjs' for tag,a in parser.tags)
    for tag,a in parser.tags:
        if tag=='a' and a.get('href','').startswith('#'):assert a['href'][1:] in ids


def test_original_comparison_first_layout():
    main=(ROOT/'frontend'/'index.html').read_text(encoding='utf-8')
    assert 'hero-statement' not in main and 'path-visual' not in main
    assert main.index('id="compare"') < main.index('id="results"') < main.index('id="learn"') < main.index('id="data"')
    assert main.index('id="data"') < main.index('id="coverage"')
    assert main.index('id="learn"') < main.index('class="comparison-method"') < main.index('id="data"')
    assert main.count('Same money. Two different paths.') == 1
