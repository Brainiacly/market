# /tests/test_readiness_update.py
"""Regression checks for missing optional observations and honest test reporting."""
import numpy as np
import pandas as pd
import torch
from sqlalchemy import create_engine
from marketmirror import pipeline, training_monitor, automation
from marketmirror.forecast import automatic_training_loss, train
from marketmirror.repository import Repository, now
from marketmirror.training_settings import TrainingSettings
from marketmirror.sql import read


def fixture_repo():
    repo=Repository(create_engine('sqlite://'));repo.initialize()
    months=pd.period_range('2015-01',periods=141,freq='M').astype(str).tolist()
    rng=np.random.default_rng(81)
    for key,region,start in [('home',pipeline.CITY,300000),('rent',pipeline.CITY,1500),('stock','US',.005),('rate30','US',5),('cpi','US',100),('rate15','US',3)]:
        values=np.cumprod(1+rng.normal(.003,.005,len(months)))*start if key!='stock' else rng.normal(.005,.02,len(months))
        repo.replace(dict(key=key,url='https://example.com',retrieved_at=now(),sha256='a'*64),[dict(source=key,region=region,month=m,value=float(v)) for m,v in zip(months,values) if not (key=='cpi' and m==months[-12])])
    return repo,months


def test_one_optional_gap_does_not_block_automatic_new_model(tmp_path,monkeypatch):
    monkeypatch.setattr(pipeline,'ROOT',tmp_path)
    repo,months=fixture_repo();before=repo.snapshot()
    report=pipeline.training_preflight(repo,['rate30','cpi','rate15'],12)
    assert report['expected']==28
    assert report['requested']['test']==16
    assert report['requested']['missing_inputs']['cpi']==[months[-12]]
    assert report['requested']['missing_test_months']==months[-12:]
    assert report['recommended']['optional']==['rate30','rate15'] and report['recommended']['test']==28
    assert '28' in training_monitor.readiness_body(repo,{},['rate30','cpi','rate15'],12,policy_version=1)
    messages=[]
    settings=TrainingSettings(hidden=8,lookback=12,min_epochs=1,automatic=True)
    version=pipeline.train_candidate(repo,epochs=2,force=True,progress=messages.append,optional=['rate30','cpi','rate15'],settings=settings,managed=True,new=True,auto_search=True)
    meta=next(m['metadata_json'] for m in repo.rows(read.model_rows()) if m['id']==version)
    assert meta['features']==['home','rent','stock','rate30','rate15']
    assert meta['input_preflight']['excluded']==['cpi'] and meta['test_windows']==28
    assert meta['admin_tested'] is False and meta['eligible'] is False
    assert automation.load(repo,'manual_training')['optional']==['rate30','rate15']
    assert before==repo.snapshot()
    assert any('Consumer Price Index' in msg for msg in messages)
    tested=pipeline.test_candidate(repo,version,progress=messages.append)
    assert tested['test_coverage_complete'] and tested['missing_test_months']==[]
    assert tested['admin_tested'] is True
    repo.engine.dispose()


def test_preflight_keeps_ready_requested_features_and_never_changes_raw_data():
    repo,_=fixture_repo();snapshot=repo.snapshot()
    report=pipeline.training_preflight(repo,['rate30','rate15'],12)
    assert report['requested']==report['recommended']
    assert report['requested']['ready']
    assert snapshot==repo.snapshot()
    repo.engine.dispose()


def test_target_prioritized_loss_and_normal_failure_not_software_error():
    predicted=torch.ones((5,5));actual=torch.zeros((5,5))
    assert torch.isclose(automatic_training_loss(predicted,actual),torch.tensor(.625))
    assert torch.isclose(automatic_training_loss(predicted[:,:3],actual[:,:3]),torch.tensor(.5))
    report=training_monitor.test_body({'text':'Model tests complete: Missing verified test sequences for October 2025'})
    assert 'not ready to deploy' in report and 'Error log' not in report and 'October 2025' not in report
    assert 'Error log' in training_monitor.test_body({'text':'Model testing failed: broken artifact'})


def test_downturn_dates_are_fixed_before_recent_holdout():
    repo,months=fixture_repo()
    series=pipeline.selected_series(repo.snapshot()[1],())
    # A verified historical decline, with enough earlier observations for a backtest.
    for i,m in enumerate(months[78:84]):series['home'][m]=series['home'][months[77]]*(.98**(i+1))
    policy=pipeline.evaluation_policy(series)
    assert policy['version']==2 and len(policy['downturn_months'])==6
    assert policy['downturn_months'][-1]<policy['test_months'][0]
    assert pipeline.evaluation_policy({**series,'cpi':{months[-1]:100}})==policy
    repo.engine.dispose()
