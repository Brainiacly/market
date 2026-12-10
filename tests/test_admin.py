# /tests/test_admin.py
from auth_fixture import fresh_code
# /tests/test_admin.py
import re
from unittest.mock import Mock
from sqlalchemy import create_engine,select
from sqlalchemy.pool import StaticPool
from fastapi import FastAPI
from fastapi.testclient import TestClient
from marketmirror.admin import admin_router
from marketmirror.repository import Repository
from marketmirror.sql.schema import admins,admin_sessions
from marketmirror import auth


def test_database_admin(tmp_path,monkeypatch):
    repo=Repository(create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool));repo.initialize()
    auth.bootstrap(repo,'FixtureOnlyPassword2026!');auth.bootstrap(repo,'DoNotOverwrite')
    account=repo.rows(select(admins))[0];assert account['password_hash']!='FixtureOnlyPassword2026!' and auth.password_matches('FixtureOnlyPassword2026!',account['password_hash'])
    app=FastAPI();app.state.repo=repo;app.include_router(admin_router(tmp_path));client=TestClient(app)
    assert client.get('/admin',follow_redirects=False).status_code==303
    assert client.get('/admin/logs/tests').status_code==401
    assert client.get('/admin/automatic-settings').status_code==401
    assert client.get('/admin/login').status_code==200
    assert client.post('/admin/login',data={'username':'admin','password':'wrong','code':fresh_code()}).status_code==401
    assert client.post('/admin/login',data={'username':'admin','password':'FixtureOnlyPassword2026!','code':fresh_code()},follow_redirects=False).status_code==303
    response=client.get('/admin');assert response.status_code==200 and 'Not started' in response.text and 'Continue selected model' not in response.text and 'Train new model' in response.text
    search=client.get('/admin/automatic-settings')
    assert search.status_code==200 and 'Automatic Set Settings' in search.text and '<progress' in search.text
    # Data and training status must precede their advanced configuration.
    assert response.text.index('class="training-monitor data-monitor"') < response.text.index('class="gap-settings"')
    assert response.text.index('class="training-monitor run-monitor"') < response.text.index('id="manual-training-form"')
    assert 'class="admin-log-links"' in response.text
    token=re.search(r'name="token" value="([^"]+)"',response.text).group(1)
    assert client.get('/admin/logs/tests').text=='No report yet.'
    assert client.get('/admin/logs/nope').status_code==404
    assert client.post('/admin/run-all',data={'token':'wrong'}).status_code==403
    assert client.post('/admin/run-all',content='x'*8193).status_code==400
    process=Mock();process.poll.return_value=None;process.returncode=0
    popen=Mock(return_value=process);monkeypatch.setattr('marketmirror.admin.subprocess.Popen',popen)
    assert client.post('/admin/run-all',data={'token':token},follow_redirects=False).status_code==303
    assert popen.call_args.kwargs['env']['MM_TEST_MODE']=='full'
    assert client.post('/admin/run-all',data={'token':token}).status_code==409
    assert client.post('/admin/train',data={'token':token,'epochs':'2'},follow_redirects=False).status_code==303
    assert 'marketmirror.pipeline_cli' in popen.call_args.args[0]
    import json
    assert json.loads(popen.call_args.args[0][-1])['hidden']==32
    assert 'name="learning_rate"' in response.text and 'name="feature_cpi"' in response.text
    assert client.post('/admin/train',data={'token':token,'learning_rate':'NaN'}).status_code==422
    assert client.post('/admin/train',data={'token':token,'feature_bad':'1'}).status_code==422
    assert client.get('/admin/logs/tests',headers={'accept':'text/html'}).text.count('aria-label="Main"')==1
    assert client.get('/admin/progress/pipeline').status_code==200
    assert client.get('/admin/progress/pipeline?embedded=true').status_code==200
    assert client.get('/admin/progress/unknown').status_code==404
    (tmp_path/'runtime/quality/pipeline.log').write_text('Pipeline started: all\nChecking cpi\nTraining inputs: home, rent, stock\nEpoch 1/10: training loss 0.5; validation loss 0.7\nEpoch 2/10: training loss 0.4; validation loss 0.8\nEarly stopping at epoch 2; best epoch 1; best validation loss 0.700000')
    assert 'best epoch 1' in client.get('/admin/progress/pipeline').text
    assert client.post('/admin/train',data={'token':token,'epochs':'-1'}).status_code==422
    reports=tmp_path/'runtime'/'quality';(reports/'requirements-history.log').write_text('Requirement history')
    assert client.get('/admin/logs/requirements').text=='Requirement history'
    assert client.post('/admin/password',data={'token':token,'old':'FixtureOnlyPassword2026!','new':'DifferentPassword!'},follow_redirects=False).status_code==303
    assert repo.rows(select(admin_sessions))==[]
    assert client.post('/admin/login',data={'username':'admin','password':'DifferentPassword!','code':fresh_code()},follow_redirects=False).status_code==303
    token=re.search(r'name="token" value="([^"]+)"',client.get('/admin').text).group(1)
    assert client.post('/admin/logout',data={'token':token},follow_redirects=False).status_code==303
    assert client.get('/admin/logs/tests').status_code==401
    repo.engine.dispose()


def test_lockout():
    repo=Repository(create_engine('sqlite://'));repo.initialize();auth.bootstrap(repo,'FixtureOnlyPassword2026!')
    for _ in range(5):assert auth.login(repo,'admin','bad') is None
    assert auth.login(repo,'admin','FixtureOnlyPassword2026!',fresh_code()) is None
    assert repo.rows(select(admins))[0]['failures']==5
    repo.engine.dispose()


def test_account_errors_and_expiration():
    import pytest
    from datetime import timedelta
    from sqlalchemy import update
    from marketmirror.repository import now
    repo=Repository(create_engine('sqlite://'));repo.initialize()
    with pytest.raises(ValueError):auth.bootstrap(repo,'')
    auth.bootstrap(repo,'FixtureOnlyPassword2026!')
    assert auth.login(repo,'unknown','wrong') is None
    assert auth.session(repo,None) is None
    assert auth.password_matches('pass','unknown$600000$00$00') is False
    with pytest.raises(ValueError):auth.change_password(repo,'admin','FixtureOnlyPassword2026!','short')
    with pytest.raises(ValueError):auth.change_password(repo,'admin','bad','NewPassword123!')
    token=auth.login(repo,'admin','FixtureOnlyPassword2026!',fresh_code());assert auth.session(repo,token)
    with repo.engine.begin() as c:c.execute(update(admin_sessions).values(expires_at=now()-timedelta(seconds=1)))
    assert auth.session(repo,token) is None
    repo.engine.dispose()


def test_admin_version_actions_and_status(tmp_path,monkeypatch):
    monkeypatch.setattr('marketmirror.prepared_market.preflight_candidate',lambda *a,**kw: {})
    repo=Repository(create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool));repo.initialize();auth.bootstrap(repo,'FixtureOnlyPassword2026!')
    for name,state,eligible in [('old','retired',True),('live','approved',True),('good','candidate',True),('bad','candidate',False)]:
        repo.candidate(dict(id=name,state=state,metadata_json={'eligible':eligible,'admin_tested':True,'protocol':'five-v1','baseline_policy':'training-geometric-drift-v1','methods':{}},artifact='unused'))
    app=FastAPI();app.state.repo=repo;app.include_router(admin_router(tmp_path));client=TestClient(app)
    client.post('/admin/login',data={'username':'admin','password':'FixtureOnlyPassword2026!','code':fresh_code()},follow_redirects=False)
    response=client.get('/admin');assert 'good' in response.text and 'bad' in response.text and 'Rollback' in response.text
    token=re.search(r'name="token" value="([^"]+)"',response.text).group(1)
    assert client.post('/admin/transition',data={'token':token,'version':'bad','action':'approve'}).status_code==422
    assert client.post('/admin/transition',data={'token':token,'version':'good','action':'approve'},follow_redirects=False).status_code==303
    assert client.post('/admin/transition',data={'token':token,'version':'old','action':'rollback'},follow_redirects=False).status_code==303
    assert client.post('/admin/password',data={'token':token,'old':'wrong','new':'GoodPassword123!'}).status_code==400
    assert client.post('/admin/unknown',data={'token':token}).status_code==404
    assert client.post('/admin/train',data={'token':token,'epochs':'bad'}).status_code==422
    proc=Mock(returncode=0);proc.poll.return_value=0;popen=Mock(return_value=proc);monkeypatch.setattr('marketmirror.admin.subprocess.Popen',popen)
    for _ in range(2):assert client.post('/admin/refresh',data={'token':token},follow_redirects=False).status_code==303
    assert 'Finished (exit 0)' in client.get('/admin').text
    repo.engine.dispose()


def test_recovery_and_archive_actions(tmp_path,monkeypatch):
    import numpy as np
    import json
    from marketmirror.forecast import train
    from marketmirror.checkpoints import CheckpointStore
    from marketmirror.sql import read
    repo=Repository(create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool));repo.initialize();auth.bootstrap(repo,'FixtureOnlyPassword2026!')
    for name,state in [('active','approved'),('candidate','candidate'),('archived','rejected')]:
        repo.candidate(dict(id=name,state=state,metadata_json={'eligible':False,'metrics':[1,2,3],'baseline':[2,1,3],'beats_baseline':False},artifact='unused'))
    repo.store_forecast([dict(model_id='archived',region='US',month='2026-01',home=1.,rent=1.,stock=.01)])
    app=FastAPI();app.state.repo=repo;app.include_router(admin_router(tmp_path));client=TestClient(app)
    client.post('/admin/login',data={'username':'admin','password':'FixtureOnlyPassword2026!','code':fresh_code()},follow_redirects=False)
    run='a'*32;store=CheckpointStore(tmp_path,run)
    train(np.random.default_rng(5).normal(.001,.002,(130,3)),epochs=2,checkpoint=store,context={'features':['home','rent','stock']})
    page=client.get('/admin').text
    for text in ['Legacy model. Not eligible for new deployment','Active forecast model','Active, previous, archived and legacy models','Home values: 1.0000 vs 2.0000 baseline']:
        assert text in page
    token=re.search(r'name="token" value="([^"]+)"',page).group(1)
    for name in ['active','candidate','unknown']:
        assert client.post('/admin/remove-rejected',data={'token':token,'version':name,'confirm':'1'}).status_code==422
    assert client.post('/admin/remove-rejected',data={'token':token,'version':'archived'}).status_code==422
    assert client.post('/admin/remove-rejected',data={'token':token,'version':'archived','confirm':'1'},follow_redirects=False).status_code==303
    assert not repo.rows(read.forecast_rows(),dict(version='archived',city='US'))
    assert 'archived' not in [r['id'] for r in repo.rows(read.model_rows())]
    assert client.post('/admin/resume',data={'token':token,'run':run,'epoch':'99','epochs':'3'}).status_code==422
    process=Mock();process.poll.return_value=None;popen=Mock(return_value=process);monkeypatch.setattr('marketmirror.admin.subprocess.Popen',popen)
    assert client.post('/admin/resume',data={'token':token,'run':run,'epoch':'2','epochs':'3','learning_rate':'.001'},follow_redirects=False).status_code==422
    popen.assert_not_called()
    assert CheckpointStore.load(tmp_path,run,2)['epoch']==2
    repo.engine.dispose()


def test_automation_admin_menu_and_persistence():
    from marketmirror.api import create_app
    from marketmirror import automation
    repo=Repository(create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool));repo.initialize();auth.bootstrap(repo,'FixtureOnlyPassword2026!')
    with TestClient(create_app(repo)) as client:
        assert 'signin-shell' in client.get('/admin/login').text
        assert client.post('/admin/login',data={'username':'admin','password':'FixtureOnlyPassword2026!','code':fresh_code()},follow_redirects=False).status_code==303
        page=client.get('/admin').text
        assert 'account-menu' in page and 'Sign out' in page and 'admin-automation' in page
        token=re.search(r'name="token" value="([^"]+)"',page).group(1)
        assert client.post('/admin/automation',data={'token':'bad','month_day':'20'}).status_code==403
        assert client.post('/admin/automation',data={'token':token,'month_day':'bad'}).status_code==422
        assert client.post('/admin/automation',data={'token':token,'month_day':'20','download':'1','train':'1'},follow_redirects=False).status_code==303
        assert automation.policy(repo)==automation.DEFAULTS
        for url in ('/','/learn','/model','/admin/logs/tests'):
            assert 'account-menu' in client.get(url,headers={'accept':'text/html'}).text
        assert client.post('/admin/logout',data={'token':token},follow_redirects=False).status_code==303
        assert 'account-menu' not in client.get('/').text
    repo.engine.dispose()


def test_manual_training_settings_persist(tmp_path,monkeypatch):
    import json
    from html.parser import HTMLParser
    from marketmirror import automation
    from marketmirror.admin import MANUAL_SETTINGS_KEY
    from marketmirror.training_settings import TrainingSettings
    from dataclasses import asdict
    from marketmirror.pipeline import OPTIONAL_FEATURES

    class TrainingForm(HTMLParser):
        def __init__(self,html):
            super().__init__();self.fields={};self.in_form=False;self.feed(html)
        def handle_starttag(self,tag,attrs):
            a=dict(attrs)
            if tag=='form':self.in_form=a.get('action')=='/admin/train'
            if self.in_form and tag=='input' and 'name' in a:
                if a.get('type')!='checkbox' or 'checked' in a:self.fields[a['name']]=a.get('value','')
            if self.in_form and tag=='option' and 'selected' in a:self.fields['output_head']=a['value']
        def handle_endtag(self,tag):
            if tag=='form':self.in_form=False

    db=tmp_path/'training.db'
    repo=Repository(create_engine(f'sqlite:///{db}'));repo.initialize();auth.bootstrap(repo,'FixtureOnlyPassword2026!')
    def connect(repo):
        app=FastAPI();app.state.repo=repo;app.include_router(admin_router(tmp_path));client=TestClient(app)
        assert client.post('/admin/login',data={'username':'admin','password':'FixtureOnlyPassword2026!','code':fresh_code()},follow_redirects=False).status_code==303
        return client
    client=connect(repo)
    original=TrainingForm(client.get('/admin').text).fields
    token=original['token'];assert original['epochs']=='500' and original['output_head']=='linear'
    custom=dict(epochs='731',learning_rate='.0017',hidden='48',layers='2',lookback='18',output_head='leaky_relu',automatic='true',patience='23',min_epochs='17',checkpoint_recent='8',checkpoint_best='7',recovery_attempts='0',recovery_factor='.4',feature_cpi='1')
    assert client.post('/admin/save-training',data={'token':'bad',**custom}).status_code==403
    proc=Mock(returncode=0);proc.poll.return_value=0
    popen=Mock(return_value=proc);monkeypatch.setattr('marketmirror.admin.subprocess.Popen',popen)
    assert client.post('/admin/save-training',data={'token':token,**custom},follow_redirects=False).status_code==303
    assert not popen.called
    expected={'epochs':731,**asdict(TrainingSettings.from_form(custom,731)),'optional':['cpi']}
    assert automation.load(repo,MANUAL_SETTINGS_KEY)==expected
    def verify_saved(client):
        f=TrainingForm(client.get('/admin').text).fields
        for key in custom:
            if key in ('output_head','automatic') or key.startswith('feature_'):assert f[key]==custom[key]
            else:assert float(f[key])==float(custom[key])
        for key in OPTIONAL_FEATURES:
            if key!='cpi':assert 'feature_'+key not in f
        return f
    verify_saved(client)
    assert client.post('/admin/save-training',data={'token':token,**custom,'learning_rate':'NaN'}).status_code==422
    assert automation.load(repo,MANUAL_SETTINGS_KEY)==expected
    repo.engine.dispose();repo=Repository(create_engine(f'sqlite:///{db}'));client=connect(repo)
    f=verify_saved(client)
    for action,epochs,hidden in (('train','811','64'),('all','925','80')):
        custom.update(epochs=epochs,hidden=hidden)
        f.update(epochs=epochs,hidden=hidden)
        response=client.post('/admin/'+action,data=f,follow_redirects=False)
        assert response.status_code==303 and response.headers['location']=='/admin#admin-training'
        args=popen.call_args.args[0];assert args[-3]==epochs and args[-2]=='cpi'
        assert json.loads(args[-1])==asdict(TrainingSettings.from_form(custom,int(epochs)))
        f=verify_saved(client)
    assert client.post('/admin/refresh',data={'token':f['token']},follow_redirects=False).status_code==303
    verify_saved(client)
    assert automation.policy(repo)==automation.DEFAULTS
    assert client.post('/admin/reset-training',data={'token':f['token']},follow_redirects=False).status_code==303
    reset=TrainingForm(client.get('/admin').text).fields
    assert {k:v for k,v in reset.items() if k!='token'}=={k:v for k,v in original.items() if k!='token'}
    repo.engine.dispose()


def test_model_inventory_cleanup_autosave_and_preview(tmp_path,monkeypatch):
    import numpy as np
    from filelock import FileLock
    from marketmirror import automation,training_sessions
    from marketmirror.checkpoints import CheckpointStore
    from marketmirror.forecast import train
    from marketmirror.sql import read
    repo=Repository(create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool));repo.initialize();auth.bootstrap(repo,'FixtureOnlyPassword2026!')
    app=FastAPI();app.state.repo=repo;app.include_router(admin_router(tmp_path));client=TestClient(app)
    assert client.get('/admin/forecast-preview/unknown').status_code==401
    client.post('/admin/login',data={'username':'admin','password':'FixtureOnlyPassword2026!','code':fresh_code()},follow_redirects=False)
    ids=[c*32 for c in 'abcde'];active,rollback,chosen,unused,interrupted=ids
    for version,state in zip(ids[:4],('approved','retired','candidate','rejected')):
        repo.candidate(dict(id=version,state=state,metadata_json={'eligible':state=='approved'},artifact='unused'))
    store=CheckpointStore(tmp_path,chosen)
    train(np.random.default_rng(7).normal(.001,.002,(130,3)),epochs=2,checkpoint=store,context={'features':['home','rent','stock']})
    CheckpointStore(tmp_path,interrupted)
    repo.store_forecast([dict(model_id=chosen,region='San Diego, CA',month='2027-01',home=300000.,rent=1500.,stock=.01)])
    page=client.get('/admin').text;token=re.search(r'name="token" value="([^"]+)"',page).group(1)
    def post(action,**data):return client.post('/admin/'+action,data={'token':token,**data},follow_redirects=False)
    assert 'Saved models' in page and 'View checkpoints / advanced resume' not in page
    assert client.get('/admin/forecast-preview/unknown').status_code==404
    assert 'January 2027' in client.get('/admin/forecast-preview/'+chosen).text
    assert 'No stored forecasts' in client.get('/admin/forecast-preview/'+unused).text
    assert client.post('/admin/save-training',data={'token':token,'epochs':'501','hidden':'48'},headers={'X-MM-Autosave':'1'}).json()=={'saved':True}
    assert automation.load(repo,'manual_training')['epochs']==501
    assert post('select-training',run=unused).status_code==422
    assert post('select-training',run=chosen).status_code==303
    assert training_sessions.selected(repo)['run']==chosen
    assert automation.load(repo,'manual_training')['hidden']==16
    assert post('cleanup-models',**{'delete_'+unused:'1'}).status_code==422
    for version in (active,rollback,chosen):
        assert post('cleanup-models',confirm='1',**{'delete_'+version:'1'}).status_code==422
    with FileLock(str(tmp_path/'runtime/model-pipeline.lock')):
        assert post('cleanup-models',confirm='1',purge='1').status_code==409
        assert post('clear-selection').status_code==409
    assert post('cleanup-models',confirm='1',**{'delete_'+unused:'1'}).status_code==303
    assert post('cleanup-models',confirm='1',purge='1').status_code==303
    assert not (tmp_path/'runtime/checkpoints'/interrupted).exists()
    assert {m['id'] for m in repo.rows(read.model_rows())}=={active,rollback,chosen}
    assert post('clear-selection').status_code==303
    assert post('cleanup-models',confirm='1',purge='1').status_code==303
    assert {m['id'] for m in repo.rows(read.model_rows())}=={active,rollback}
    repo.engine.dispose()


def test_database_admin_automatic_settings_launch(tmp_path,monkeypatch):
    repo=Repository(create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool));repo.initialize()
    auth.bootstrap(repo,'FixtureOnlyPassword2026!')
    app=FastAPI();app.state.repo=repo;app.include_router(admin_router(tmp_path));client=TestClient(app)
    assert client.post('/admin/login',data={'username':'admin','password':'FixtureOnlyPassword2026!','code':fresh_code()},follow_redirects=False).status_code==303
    response=client.get('/admin/automatic-settings');assert response.status_code==200
    token=re.search(r'name="token" value="([^"]+)"',response.text).group(1)
    process=Mock();process.poll.return_value=None
    popen=Mock(return_value=process);monkeypatch.setattr('marketmirror.admin.subprocess.Popen',popen)
    assert client.post('/admin/automatic-settings',data={'token':'wrong'}).status_code==403
    assert client.post('/admin/automatic-settings',data={'token':token},follow_redirects=False).status_code==303
    assert 'marketmirror.auto_settings' in popen.call_args.args[0]
    import json
    folder=tmp_path/'runtime'/'tuning';status=json.loads((folder/'admin-status.json').read_text())
    (folder/(status['run']+'.log')).write_text('[5/10] screen-001-seed42: validation score 0.8')
    progress=client.get('/admin/automatic-settings');assert progress.status_code==200 and '35%' in progress.text and 'Screening: 5/10' in progress.text
    assert client.post('/admin/automatic-settings',data={'token':token}).status_code==409
    repo.engine.dispose()


def test_browser_gap_controls(tmp_path,monkeypatch):
    repo=Repository(create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool));repo.initialize();auth.bootstrap(repo,'FixtureOnlyPassword2026!')
    app=FastAPI();app.state.repo=repo;app.include_router(admin_router(tmp_path));client=TestClient(app)
    assert client.post('/admin/gap-train',data={'epochs':'100'}).status_code==401
    client.post('/admin/login',data={'username':'admin','password':'FixtureOnlyPassword2026!','code':fresh_code()},follow_redirects=False)
    html=client.get('/admin').text;token=re.search(r'name="token" value="([^"]+)"',html).group(1)
    assert 'Train / resume gaps' in html and 'Start fresh gap attempt' in html
    proc=Mock(returncode=0);proc.poll.return_value=0;popen=Mock(return_value=proc);monkeypatch.setattr('marketmirror.admin.subprocess.Popen',popen)
    assert client.post('/admin/gap-reset',data={'token':token,'epochs':'100'}).status_code==422
    assert client.post('/admin/gap-train',data={'token':token,'epochs':'100'},follow_redirects=False).status_code==303
    assert popen.call_args.args[0][-2:]==['gap-train','100']
    assert client.post('/admin/gap-reset',data={'token':token,'epochs':'100','confirm_reset':'1'},follow_redirects=False).status_code==303
    assert popen.call_args.args[0][-2:]==['gap-reset','100']
    assert client.get('/admin/progress/gaps?embedded=true').status_code==200
    assert client.post('/admin/predict-resume',data={'token':token,'version':'a'*32,'epochs':'50'},follow_redirects=False).status_code==303
    assert popen.call_args.args[0][-3:]==['predict-resume','50','a'*32]
    repo.engine.dispose()
