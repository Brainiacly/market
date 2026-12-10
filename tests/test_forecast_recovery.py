# /tests/test_forecast_recovery.py
# Regression: qualified references must use fitting data only; no optional indicator changes required comparison coverage.
import numpy as np
import pandas as pd
import pytest
import torch
from marketmirror import five_series as five, prepared_market as pm, gap_engine as ge
from marketmirror.forecast_policy import publication_policy
from marketmirror.indicators import INDICATORS
from marketmirror.providers import adapters


def test_training_only_drift_and_legacy_reference():
    a=np.tile([.003,.004,.005,.003,.003],(240,1));a[180:]=.1
    b=five.baseline(a,180)
    assert b==pytest.approx([.003,.004,.005,.003,.003])
    assert five.baseline(a,180,'legacy-zero-growth')[1]==0
    old=np.tile([.003,0,.005,.003,.003],(180,1))
    bad,_=pm.path_check(old,a[:180]);assert 'rent' in bad
    new=np.tile(b,(180,1));bad,_=pm.path_check(new,a[:180]);assert not bad


def test_optional_indicator_transform_and_no_horizon_restriction():
    dates=pd.period_range('2000-01',periods=144,freq='M').astype(str)
    data={k:{m: .005 if k=='stock' else 100+i for i,m in enumerate(dates)} for k in ge.SERIES}
    before=publication_policy(data)
    data.update(gas={dates[0]:3.,dates[1]:3.3},dollar={dates[0]:100.,dates[1]:102.},treasury10={dates[0]:4.,dates[1]:4.25})
    assert publication_policy(data)==before
    _,a,_,features=five.prepare(pm.market_rows(data),tuple(INDICATORS))
    assert a[1,5:]==pytest.approx([.1,.02,.25]);assert np.isnan(a[2,5:]).all()
    assert set(INDICATORS)<= {a.key for a in adapters()}


def test_gap_resume_retains_seed_and_optimizer(tmp_path):
    dates=pd.period_range('2000-01',periods=180,freq='M').astype(str)
    data={k:{m: .005 if k=='stock' else 100.+i*.1 for i,m in enumerate(dates)} for k in ge.SERIES}
    cp=tmp_path/'resume.pt'; common=dict(context=3,hidden=8,progress=lambda _:None)
    _,first=ge.fit_gap(data,'cpi','internal',1,epochs=2,checkpoint=cp,seed=12,**common)
    resumed,second=ge.fit_gap(data,'cpi','internal',1,epochs=4,checkpoint=cp,**common)
    straight,third=ge.fit_gap(data,'cpi','internal',1,epochs=4,seed=12,**common)
    assert second['epochs']==4 and second['seed']==first['seed']==12
    assert second['initial_parameter_sha256']==first['initial_parameter_sha256']
    assert all(torch.equal(resumed[k],straight[k]) for k in straight)
    _,reset=ge.fit_gap(data,'cpi','internal',1,epochs=2,checkpoint=cp,reset=True,seed=13,**common)
    assert reset['seed']==13 and reset['initial_parameter_sha256']!=first['initial_parameter_sha256']
    data['cpi'][dates[0]]+=1
    with pytest.raises(ValueError,match='checkpoint data/settings changed'):
        ge.fit_gap(data,'cpi','internal',1,epochs=4,checkpoint=cp,**common)


def test_resume_predictive_best_checkpoint(tmp_path,monkeypatch):
    from sqlalchemy import create_engine
    from marketmirror.repository import Repository,now
    from marketmirror.sql import read
    from marketmirror.training_settings import TrainingSettings
    monkeypatch.setattr(five,'ROOT',tmp_path)
    repo=Repository(create_engine('sqlite://'));repo.initialize()
    dates=pd.period_range('2000-01',periods=180,freq='M').astype(str)
    for k in five.TARGETS:
        repo.replace(dict(key=k,url='https://example.com',retrieved_at=now(),sha256='x'*64),[dict(source=k,region='US' if k=='stock' else five.CITY,month=m,value=.005 if k=='stock' else 1000*(1+.002)**i) for i,m in enumerate(dates)])
    v=five.train_candidate(repo,epochs=2,settings=TrainingSettings(lookback=6,hidden=8),progress=lambda _:None)
    w=five.resume_candidate(repo,v,epochs=2,progress=lambda _:None)
    rows={m['id']:m for m in repo.rows(read.model_rows())};assert v!=w and len(rows)==2
    before=rows[v]['metadata_json'];after=rows[w]['metadata_json']
    assert after['training_summary']['resumed_from']==v and after['seed']==before['seed']
    assert after['training_summary']['best_validation_loss']<=before['training_summary']['best_validation_loss']+1e-10
    assert not after['admin_tested'];repo.engine.dispose()
