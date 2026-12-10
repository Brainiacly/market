# /tests/test_ultimate_update.py
from auth_fixture import fresh_code
# /tests/test_ultimate_update.py
"""Regression checks for the new evaluation protocol and simplified admin workflow."""
import numpy as np
import pandas as pd
import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from fastapi.testclient import TestClient
from marketmirror.forecast import split_indices,train,evaluate_holdout,horizon_diagnostics
from marketmirror.pipeline import evaluation_policy
from marketmirror.training_settings import TrainingSettings
from marketmirror import auth,training_monitor
from marketmirror.repository import Repository
from marketmirror.api import create_app


def fixture_data():
    months=list(pd.period_range('2013-01',periods=157,freq='M').astype(str))
    rng=np.random.default_rng(81);a=rng.normal(.003,.012,(156,3)).astype(np.float32)
    series={k:dict(zip(months,[1.]+list(a[:,i]))) for i,k in enumerate(('home','rent','stock'))}
    return months,a,series


def test_same_calendar_cutoffs_and_test_targets_with_different_memory():
    months,a,series=fixture_data();policy=evaluation_policy(series);ctx={'months':months,'evaluation_policy':policy}
    for memory in (6,12,24,60):
        indices,tr,va=split_indices(a,memory,ctx)
        assert months[indices[tr-1]+1]==policy['train_through']
        assert months[indices[va-1]+1]==policy['validation_through']
        assert [months[i+1] for i in indices[va:]]==policy['test_months']
    assert evaluation_policy({**series,'cpi':{months[-1]:123}})==policy


def test_automatic_validation_recovery_and_heldout_coverage():
    months,a,series=fixture_data();policy=evaluation_policy(series);ctx={'months':months,'evaluation_policy':policy}
    # Holdout target omitted: missing test sequences cannot silently count as a pass.
    keep=np.ones(len(a),dtype=bool);keep[-10]=False
    dates=[months[0]]+[m for i,m in enumerate(months[1:]) if keep[i]];a=a[keep];ctx['months']=dates
    net,meta=train(a,epochs=3,min_months=1,lookback=6,automatic=True,context=ctx,patience=1,recovery_attempts=2,learning_rate=.0001)
    assert meta['automatic'] and len(meta['validation_metrics'])==3
    assert meta['validation_objective']=='balanced absolute error'
    assert meta['missing_test_months'] and not meta['beats_baseline']
    assert evaluate_holdout(net,meta,a,{'months':dates})['test_months']==meta['test_months']
    diagnostics=horizon_diagnostics(net,meta,a,{'months':dates});assert [d['months'] for d in diagnostics]==[1,3,6,12]
    assert diagnostics[0]['origins']==len(meta['test_months'])
    assert diagnostics[0]['invalid']==0
    assert TrainingSettings.from_form({'automatic':'true'},2).train_kwargs(2)['automatic']
    with pytest.raises(ValueError):TrainingSettings.from_form({'automatic':'bad'},2)


def test_admin_tabs_and_model_test_status():
    repo=Repository(create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool));repo.initialize();auth.bootstrap(repo,'FixtureOnlyPassword2026!')
    with TestClient(create_app(repo)) as client:
        assert client.post('/admin/login',data={'username':'admin','password':'FixtureOnlyPassword2026!','code':fresh_code()},follow_redirects=False).status_code==303
        page=client.get('/admin').text
        for section in ('data','training','deployment','deploy','checkpoints','automation','testing','security'):
            assert f'href="#admin-{section}"' in page and f'id="admin-{section}"' in page
        assert 'Train new model' in page and 'Train legacy model' not in page and '3. Model tests' in page and '4. Deploy the model' in page
        for view in ('test','software'):
            result=client.get(f'/admin/progress/{view}?embedded=true');assert result.status_code==200 and 'SAMEORIGIN'==result.headers['x-frame-options']
        assert 'How accurate are the forecasts?' in client.get('/model').text
    assert 'Not tested yet' in training_monitor.test_body(None)
    assert 'Testing complete' in training_monitor.test_body({'text':'Model tests complete: Passed'})
    assert 'Testing stopped' in training_monitor.test_body({'text':'Model testing failed: example'})
    repo.engine.dispose()


def test_provider_gaps_retained_without_invented_data(tmp_path,monkeypatch):
    from marketmirror.providers import FredAdapter
    from marketmirror.maintenance import refresh
    from unittest.mock import Mock
    monkeypatch.setattr('marketmirror.maintenance.ROOT',tmp_path)
    monkeypatch.setattr(FredAdapter,'download',lambda self:b'DATE,RATE\n2020-01-01,3\n2020-03-01,4\n')
    repo=Mock();repo.snapshot.return_value=([],[]);messages=[]
    refresh(repo,[FredAdapter('rate30','https://example.com')],Mock(),messages.append)
    assert [r['month'] for r in repo.replace.call_args.args[1]]==['2020-01','2020-03']
    assert any('2020-02' in x for x in messages)


def test_cooperative_stop_saves_best_checkpoint(tmp_path):
    from marketmirror.checkpoints import CheckpointStore
    months,a,series=fixture_data();policy=evaluation_policy(series)
    store=CheckpointStore(tmp_path,'a'*32);calls=[]
    def stop():
        calls.append(True);return len(calls)>2
    _,meta=train(a,epochs=20,lookback=6,automatic=True,context={'months':months,'evaluation_policy':policy},checkpoint=store,stop_requested=stop)
    assert meta['stopped_by_admin'] and meta['epochs_completed']==2
    assert CheckpointStore.load(tmp_path,'a'*32,meta['best_epoch'])['epoch']==meta['best_epoch']
    with pytest.raises(ValueError,match='Stopped before'):
        train(a,epochs=20,lookback=6,stop_requested=lambda:True)


def test_bounded_search_uses_validation_only():
    from marketmirror.pipeline import search_training_settings
    months,a,series=fixture_data();ctx={'months':months,'evaluation_policy':evaluation_policy(series)}
    settings=TrainingSettings(lookback=6,min_epochs=1)
    messages=[];selected,left,trials=search_training_settings(a,ctx,settings,20,42,messages.append)
    assert selected.automatic and selected.lookback==settings.lookback
    assert sum(t['epochs'] for t in trials)+left==20 and left>0
    best=min(trials,key=lambda t:t['score'])
    assert (selected.hidden,selected.layers,selected.learning_rate)==(best['hidden'],best['layers'],best['learning_rate'])
    assert all(set(t)=={'hidden','layers','learning_rate','epochs','seed','score'} for t in trials)
    assert len({t['seed'] for t in trials})==len(trials)
    assert any('validation only' in m for m in messages)
    assert search_training_settings(a,ctx,settings,2,42,messages.append)[1:]==(2,[])
    with pytest.raises(ValueError,match='search stopped'):
        search_training_settings(a,ctx,settings,20,42,messages.append,lambda:True)


def test_automatic_input_availability_drops_only_problematic_optional_series():
    from marketmirror.pipeline import choose_covered_inputs,CITY
    months=list(pd.period_range('2015-01',periods=145,freq='M').astype(str))
    class Repo:
        def snapshot(self):
            return [],[dict(source=k,region=CITY if k in ('home','rent') else 'US',month=m,value=1.) for k in ('home','rent','stock','cpi','rate15') for m in months if not (k=='cpi' and m==months[-12])]
    messages=[]
    assert choose_covered_inputs(Repo(),('cpi','rate15'),12,messages.append)==('rate15',)
    assert any('Consumer Price Index omitted' in m for m in messages)
