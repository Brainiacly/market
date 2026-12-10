# /tests/test_gap_policy_help.py
from auth_fixture import fresh_code
# /tests/test_gap_policy_help.py
from dataclasses import asdict
from pathlib import Path
import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from fastapi.testclient import TestClient
from marketmirror import gap_policy, auth, pipeline, training_monitor
from marketmirror.gaps import bounded_linear
from marketmirror.repository import Repository
from marketmirror.api import create_app


def series(missing=()):
    return {str(m):100+i for i,m in enumerate(pd.period_range('2020-01','2022-12',freq='M')) if str(m) not in missing}


def test_gap_limits_are_independent_and_conservative():
    p=gap_policy.GapPolicy()
    actual=series(['2020-03','2020-04'])
    assert set(bounded_linear(actual,'cpi',p.consecutive,p))=={'2020-03','2020-04'}
    assert '2020-03' not in actual
    assert gap_policy.audit(actual,p)['2020-03']==[]
    assert gap_policy.audit(series(['2020-03','2020-04','2020-05']),p)['2020-03']
    rolling=gap_policy.audit(series(['2020-09','2020-11','2021-01','2021-03']),p)
    assert any('Rolling' in x for x in rolling['2021-03'])
    calendar=gap_policy.audit(series(['2020-02','2020-04','2020-08','2020-10']),gap_policy.GapPolicy(rolling=12))
    assert any('2020' in x for x in calendar['2020-02'])
    missing_year=[f'2021-{i:02}' for i in range(1,13)]
    assert gap_policy.audit(series(missing_year),gap_policy.GapPolicy(consecutive=12,rolling=12,calendar=12))['2021-01']
    assert not gap_policy.audit(series(missing_year),gap_policy.GapPolicy(consecutive=12,rolling=12,calendar=12,full_years=1))['2021-01']
    with pytest.raises(ValueError):gap_policy.GapPolicy(rolling=13)


def test_help_and_gap_settings_persist():
    repo=Repository(create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool));repo.initialize();auth.bootstrap(repo,'FixtureOnlyPassword2026!')
    with TestClient(create_app(repo)) as c:
        for route in ['/','/learn','/model','/help','/admin/login']:
            r=c.get(route);assert r.status_code==200 and 'href="/help"' in r.text
        assert 'Why we built Market Mirror' in c.get('/help').text
        assert 'href="/#compare"' in c.get('/help').text
        assert c.get('/admin/progress/data').status_code==401
        assert c.post('/admin/login',data={'username':'admin','password':'FixtureOnlyPassword2026!','code':fresh_code()},follow_redirects=False).status_code==303
        page=c.get('/admin').text
        assert page.count('class="help-question"')>=8
        import re
        token=re.search(r'name="token" value="([^"]+)"',page)[1]
        limits=asdict(gap_policy.GapPolicy(consecutive=1,rolling=2,calendar=2))
        assert c.post('/admin/gap-limits',data={'token':'wrong',**limits}).status_code==403
        assert c.post('/admin/gap-limits',data={'token':token,**limits},follow_redirects=False).status_code==303
        assert gap_policy.load(repo).consecutive==1
        assert '1 consecutive missing months' in c.get('/model').text
        assert c.post('/admin/gap-limits',data={'token':token,**limits,'rolling':13}).status_code==422
        assert 'Data readiness' in c.get('/admin/progress/data').text
        assert 'Training status' in c.get('/admin/progress/current').text
    repo.engine.dispose()


def test_model_error_log_and_gap_windows():
    log='Pipeline started: test; 2026-12-04T10:00:00+00:00\nModel testing failed: ValueError: missing file\n'
    assert 'missing file' in training_monitor.error_history({'manual':log})
    import numpy as np
    dates=['2019-12']+[str(m) for m in pd.period_range('2020-01','2020-12',freq='M') if str(m) not in ('2020-05','2020-06')]
    values=np.ones((len(dates)-1,3));indices=pipeline.window_indices(values,2,{'months':dates})
    assert len(indices)>0
    for i in indices:
        assert pd.Period(dates[i+1],'M').ordinal-pd.Period(dates[i-1],'M').ordinal==2


def test_training_and_testing_are_separate(tmp_path,monkeypatch):
    from marketmirror.repository import now
    from marketmirror.training_settings import TrainingSettings
    from marketmirror.sql import read
    import math
    monkeypatch.setattr(pipeline,'ROOT',tmp_path)
    repo=Repository(create_engine('sqlite://'));repo.initialize()
    dates=pd.period_range('2009-01','2026-09',freq='M')
    for key,region in [('home',pipeline.CITY),('rent',pipeline.CITY),('stock','US'),('cpi','US'),('rate30','US')]:
        rows=[]
        for i,m in enumerate(dates):
            # Deliberately synthetic test fixture, never production data.
            value={'home':300000*(1.001**i)*(1+.06*math.sin(i/9)), 'rent':1500*1.002**i, 'stock':.005+.01*math.sin(i/4), 'cpi':100*1.002**i, 'rate30':5}[key]
            if key=='cpi' and str(m)=='2025-10':continue
            rows.append(dict(source=key,region=region,month=str(m),value=value))
        repo.replace(dict(key=key,url='https://example.com',retrieved_at=now(),sha256='a'*64),rows)
    settings=TrainingSettings(lookback=12,min_epochs=1)
    events=[];v=pipeline.train_candidate(repo,epochs=2,force=True,progress=events.append,optional=('cpi',),settings=settings,managed=True,new=True)
    record=next(r for r in repo.rows(read.model_rows()) if r['id']==v)
    meta=record['metadata_json']
    assert meta['admin_tested'] is False and meta['eligible'] is False and 'metrics' not in meta
    assert '2025-10' in meta['training_coverage']['excluded']
    assert all(r['month']!='2025-10' for r in repo.snapshot()[1] if r['source']=='cpi')
    with pytest.raises(ValueError):repo.transition(v,'approve')
    results=pipeline.test_candidate(repo,v,progress=events.append)
    assert results['admin_tested'] and len(results['metrics'])==3 and len(results['baseline'])==3
    assert next(r for r in repo.rows(read.model_rows()) if r['id']==v)['state']=='candidate'
    assert any('Model tests complete' in s for s in events)
    with pytest.raises(ValueError,match='Invalid model version'):pipeline.test_candidate(repo,'bad')
    with pytest.raises(ValueError,match='saved, undeployed'):pipeline.test_candidate(repo,'0'*32)
    artifact=tmp_path/record['artifact'];original=artifact.read_bytes();artifact.write_bytes(b'changed')
    with pytest.raises(ValueError,match='changed'):pipeline.test_candidate(repo,v)
    artifact.write_bytes(original);artifact.unlink()
    with pytest.raises(ValueError,match='missing'):pipeline.test_candidate(repo,v)
    repo.engine.dispose()
