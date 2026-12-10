# /tests/test_browser.py
"""Chromium end-to-end test with isolated, test-only market observations."""
import os
import shutil
import socket
import threading
import time
from pathlib import Path
import pytest
import uvicorn
from playwright.sync_api import sync_playwright
from marketmirror.api import create_app
from test_api import FixtureRepo

@pytest.fixture
def browser_server():
    repo=FixtureRepo()
    sock=socket.socket();sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    server=uvicorn.Server(uvicorn.Config(create_app(repo),log_level='error',access_log=False))
    thread=threading.Thread(target=server.run,kwargs={'sockets':[sock]},daemon=True);thread.start()
    for _ in range(100):
        if server.started:break
        time.sleep(.05)
    else:raise RuntimeError('Test API did not start')
    try:yield f'http://127.0.0.1:{port}',repo
    finally:server.should_exit=True;thread.join(10);sock.close()

@pytest.mark.parametrize("engine", ["chromium", "firefox", "webkit"])
def test_browser_flow(browser_server, engine):
    base,repo=browser_server
    with sync_playwright() as p:
        exe=(os.getenv('MM_CHROMIUM_PATH') or shutil.which('chromium')) if engine=='chromium' else None
        b=getattr(p,engine).launch(executable_path=exe,headless=True)
        page=b.new_page(viewport={'width':1366,'height':900});errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
        console_errors=[];network_errors=[]
        page.on('console',lambda message: console_errors.append(message.text) if message.type=='error' else None)
        page.on('requestfailed',lambda request: network_errors.append(f'{request.url}: {request.failure}'))
        page.on('response',lambda response: network_errors.append(f'{response.status} {response.url}') if response.status>=400 else None)
        try:
            response=page.goto(base)
            assert response is not None and response.ok
            page.get_by_text('Ready to check a scenario.',exact=True).wait_for(timeout=10000)
        except Exception as exc:
            pytest.fail(f'{engine} initialization: {exc}; JavaScript={errors}; console={console_errors}; network={network_errors}',pytrace=False)
        assert page.get_by_role('heading',level=1).count()==1
        assert page.locator('header h1').inner_text()=='Buy a home or rent and invest?'
        assert page.locator('.compact-steps li').count()==3
        # Real layout checks, not merely text matching: centered form and one-topic navigation.
        page.goto(base+'/admin/login')
        assert page.locator('.signin-shell').bounding_box()['width']<=460
        page.goto(base+'/learn')
        assert page.locator('.learning-group').count()==4
        assert page.locator('.lesson-detail:visible').count()==0
        page.locator('.topic-card[href="#topic-mortgage"]').click()
        assert page.locator('#topic-mortgage').is_visible()
        assert page.locator('#learn').is_visible()
        page.locator('#topic-mortgage .lesson-close').click()
        assert page.locator('.lesson-detail:visible').count()==0
        page.locator('.topic-card[href="#topic-mortgage"]').click()
        page.mouse.click(2,2)
        assert page.locator('.lesson-detail:visible').count()==0
        page.locator('.topic-card[href="#topic-mortgage"]').click()
        page.locator('#topic-mortgage a[href="#topic-equity"]').click()
        assert page.locator('#topic-equity').is_visible()
        assert page.locator('.lesson-detail:visible').count()==1
        page.keyboard.press('Escape')
        assert page.locator('.lesson-detail:visible').count()==0
        page.locator('.topic-card[href="#topic-mortgage"]').click()
        page.locator('#topic-mortgage a[href="/learn#learn"]').first.click()
        assert page.locator('.lesson-detail:visible').count()==0
        assert page.locator('#learn').is_visible()
        page.goto(base+'/model')
        assert page.locator('.coverage-item').count()==9
        assert page.get_by_text('Historical data availability by source',exact=True).is_visible()
        page.locator('.coverage-item').first.locator('summary').click()
        assert page.locator('.coverage-item').first.get_by_role('table').is_visible()
        assert '12/12' in page.locator('.coverage-item').first.inner_text()
        page.goto(base)
        page.get_by_text('Ready to check a scenario.',exact=True).wait_for(timeout=10000)
        assert page.get_by_role('navigation',name='Main').count()==1
        assert page.locator('#csv').is_disabled()
        assert not page.locator('#results').is_visible()
        assert not page.locator('#resultsLink').is_visible()
        assert page.locator('select[name=city] option').all_text_contents()==['San Diego, CA']
        page.keyboard.press('Tab');assert page.evaluate('document.activeElement !== document.body')
        assert page.locator('.layout').evaluate("e=>getComputedStyle(e).gridTemplateColumns.split(' ').length")==1
        page.locator('input[name=year]').fill('2020');page.locator('input[name=years]').fill('2')
        page.get_by_text('More details (optional)',exact=True).click();page.locator('#defaults').click();page.get_by_text('Defaults loaded; values may be edited.').wait_for();assert page.locator('input[name=price_override]').input_value()=='300000'
        page.locator('#reset').click();assert page.locator('input[name=price_override]').input_value()==''
        page.locator('button[type=submit]').first.click();page.get_by_text('Comparison complete.').wait_for();assert page.locator('#annual tr').count()==3;assert page.locator('#monthly tr').count()==25;assert page.locator('#chart svg').count()==1;assert page.locator('#results').is_visible();assert page.locator('#resultsLink').is_visible()
        assert page.locator('#reportOverview').is_visible() and not page.locator('#reportGraphs').is_visible()
        for view in ('Graphs','Monthly','Annual','Costs','Download'):
            page.locator('#view'+view).click();assert page.locator('#report'+view).is_visible()
            assert not page.locator('#reportOverview').is_visible()
        with page.expect_download() as download:page.locator('#csv').click()
        assert download.value.suggested_filename=='market-mirror.csv'
        with page.expect_download() as pdf_download:page.locator('#print').click()
        assert pdf_download.value.suggested_filename=='MarketMirror.pdf'
        assert Path(pdf_download.value.path()).read_bytes().startswith(b'%PDF')
        page.locator('input[name=year]').fill('2000');page.locator('#scenario button[type=submit]').click();page.get_by_text('Your inputs are still here.',exact=False).wait_for();assert page.locator('input[name=year]').input_value()=='2000'
        page.locator('#feedback button').click();page.get_by_text('Thank you for your feedback.').wait_for();assert repo.answers==['yes']
        page.route('**/api/compare', lambda route: route.abort())
        page.locator('input[name=year]').fill('2020');page.locator('#scenario button[type=submit]').click()
        page.get_by_text('Your inputs are still here.',exact=False).wait_for()
        assert page.locator('input[name=year]').input_value()=='2020';page.unroute('**/api/compare')
        assert not page.locator('#results').is_visible()
        page.locator('#scenario button[type=submit]').click();page.get_by_text('Comparison complete.').wait_for()
        page.add_script_tag(path=str(Path(__file__).resolve().parents[1]/'node_modules'/'axe-core'/'axe.min.js'))
        audit=page.evaluate("async()=>await axe.run({runOnly:{type:'tag',values:['wcag2a','wcag2aa','wcag21a','wcag21aa']}})")
        assert not audit['violations'], [(x['id'],x['description']) for x in audit['violations']]
        for width in (390,320):
            page.set_viewport_size({'width':width,'height':844});assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            assert page.locator('.layout').evaluate("e=>getComputedStyle(e).gridTemplateColumns.split(' ').length")==1
        page.emulate_media(media='print');assert not page.locator('#compare').is_visible();assert page.locator('#results').is_visible();assert page.locator('#reportMonthly').is_visible() and page.locator('#reportGraphs').is_visible()
        assert not errors
        b.close()
