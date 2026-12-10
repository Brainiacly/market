# /tests/test_report_alignment.py
from datetime import datetime,timezone,timedelta
from unittest.mock import Mock
from sqlalchemy import create_engine,insert,select
from marketmirror import auth,totp,automation,scheduled_tests
from marketmirror.repository import Repository,now
from marketmirror.sql import schema
from marketmirror.notify import notify
from marketmirror.api import create_app
from fastapi.testclient import TestClient
from auth_fixture import SECRET,fresh_code
import hashlib,re


def make_repo():
    r=Repository(create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=__import__('sqlalchemy').pool.StaticPool));r.initialize();return r


def test_authenticator_rejects_legacy_session_and_replay(monkeypatch):
    r=make_repo();auth.bootstrap(r,'ExamplePassword12!')
    monkeypatch.setattr(totp,'counter_now',lambda:123456)
    with r.engine.begin() as c:c.execute(insert(schema.admin_sessions).values(username='admin',token_hash=hashlib.sha256(b'old').hexdigest(),csrf='old',expires_at=now()+timedelta(hours=1)))
    assert auth.session(r,'old') is None
    assert auth.login(r,'admin','ExamplePassword12!') is None
    token=auth.login(r,'admin','ExamplePassword12!',totp.code_at(SECRET,123456));assert token and auth.session(r,token)
    assert auth.login(r,'admin','ExamplePassword12!',totp.code_at(SECRET,123456)) is None
    assert totp.code_at(SECRET,1)=='287082'
    r.engine.dispose()


def test_alerts_persist_and_clear_separately(monkeypatch):
    r=make_repo();auth.bootstrap(r,'ExamplePassword12!');monkeypatch.setenv('MM_EMAIL_ENABLED','false');monkeypatch.setenv('MM_EMAIL_ALERTS','false')
    a=notify(r,'failure','First');b=notify(r,'failure','Second')
    with TestClient(create_app(r)) as c:
        assert c.get('/admin/notifications').status_code==401
        assert c.post('/admin/login',data={'username':'admin','password':'ExamplePassword12!','code':fresh_code()},follow_redirects=False).status_code==303
        html=c.get('/admin/notifications').text;assert 'First' in html and 'Second' in html
        token=re.search(r'name="token" value="([^"]+)"',html).group(1)
        assert c.post('/admin/clear-alerts',data={'token':token,'id':a},follow_redirects=False).status_code==303
        html=c.get('/admin/notifications').text;assert 'First' not in html and 'Second' in html
        assert c.post('/admin/clear-alerts',data={'token':token},follow_redirects=False).status_code==303
        assert 'No outstanding alerts' in c.get('/admin/notifications').text
    assert len(r.rows(select(schema.notifications)))==2
    r.engine.dispose()


def test_weekly_full_suite_once_per_slot(monkeypatch,tmp_path):
    r=make_repo();monkeypatch.setattr(scheduled_tests,'ROOT',tmp_path);runner=Mock(return_value=Mock(returncode=1));date=datetime(2026,12,6,0,tzinfo=timezone.utc)
    assert scheduled_tests.tick(r,date,runner);assert not scheduled_tests.tick(r,date+timedelta(hours=2),runner)
    assert runner.call_count==1 and runner.call_args.kwargs['env']['MM_TEST_MODE']=='full'
    assert len(r.rows(select(schema.notifications)))==1
    assert scheduled_tests.tick(r,date+timedelta(days=7),runner);assert runner.call_count==2
    r.engine.dispose()


def test_actuals_preserve_error_history():
    r=make_repo();r.candidate(dict(id='v',state='approved',metadata_json={},artifact='none'))
    with r.engine.begin() as c:c.execute(insert(schema.series_forecasts).values(model_id='v',series='home',region='San Diego, CA',month='2020-02',generated_at=now(),as_of='2020-01',method='statistical',value=100,low=90,high=110))
    src=dict(key='home',url='https://example.com',retrieved_at=now(),sha256='a'*64);row=dict(source='home',region='San Diego, CA',month='2020-02',value=125.)
    r.replace(src,[row]);r.replace(src,[row]);r.replace(src,[row|{'value':100.}]);out=r.rows(select(schema.forecast_evaluations));assert len(out)==2 and {x['error'] for x in out}=={0.,abs(100/125-1)*100}
    r.engine.dispose()


def test_local_authenticator_off_then_enforced(monkeypatch):
    r=make_repo();auth.bootstrap(r,'ExamplePassword12!')
    monkeypatch.setenv('MM_ADMIN_TOTP_ENABLED','false');monkeypatch.setenv('MM_ADMIN_TOTP_SECRET','')
    with TestClient(create_app(r)) as c:
        assert 'name="code"' not in c.get('/admin/login').text
        assert c.post('/admin/login',data={'username':'admin','password':'ExamplePassword12!'},follow_redirects=False).status_code==303
        token=c.cookies.get('mm_admin');assert auth.session(r,token)
        assert c.get('/admin/instructions/Authenticator.txt').status_code==200
        assert c.get('/admin/instructions/Email.txt').status_code==200
        assert c.get('/admin/instructions/ServerSetup.txt').status_code==200
        assert c.get('/admin/instructions/Installation.txt').status_code==200
        assert c.get('/admin/instructions/.env').status_code==404
        monkeypatch.setenv('MM_DEPLOYMENT','production')
        assert auth.session(r,token) is None
        assert c.post('/admin/login',data={'username':'admin','password':'ExamplePassword12!'},follow_redirects=False).status_code==503
        monkeypatch.setenv('MM_ADMIN_TOTP_SECRET',SECRET)
        assert 'name="code"' in c.get('/admin/login').text
        assert c.post('/admin/login',data={'username':'admin','password':'ExamplePassword12!','code':fresh_code()},follow_redirects=False).status_code==303
    r.engine.dispose()


def test_email_delivery_is_optional_and_test_action_is_protected(monkeypatch):
    r=make_repo();auth.bootstrap(r,'ExamplePassword12!')
    monkeypatch.setenv('MM_ADMIN_TOTP_ENABLED','false')
    monkeypatch.setenv('MM_EMAIL_ENABLED','false');monkeypatch.setenv('MM_EMAIL_ALERTS','false')
    with TestClient(create_app(r)) as c:
        assert c.post('/admin/test-email').status_code==401
        assert c.post('/admin/login',data={'username':'admin','password':'ExamplePassword12!'},follow_redirects=False).status_code==303
        token=re.search(r'name="token" value="([^"]+)"',c.get('/admin/notifications').text).group(1)
        assert c.post('/admin/test-email',data={'token':token}).status_code==422
        for key,value in {'MM_EMAIL_ADDRESS':'sender@example.test','MM_EMAIL_APP_PASSWORD':'test-only','MM_ADMIN_EMAILS':'admin@example.test'}.items():monkeypatch.setenv(key,value)
        from marketmirror import notify as transport
        sender=Mock(return_value='sent');monkeypatch.setattr(transport,'send_email',sender)
        assert c.post('/admin/email-settings',data={'token':token,'enabled':'1','alerts':'1'},follow_redirects=False).status_code==303
        assert c.post('/admin/test-email',data={'token':token},follow_redirects=False).status_code==303
        sender.assert_called_once();assert 'Email: sent' in c.get('/admin/notifications').text
        assert c.post('/admin/email-settings',data={'token':token},follow_redirects=False).status_code==303
        assert c.post('/admin/test-email',data={'token':token}).status_code==422
    r.engine.dispose()
