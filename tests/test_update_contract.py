# /tests/test_update_contract.py
import numpy as np
import pandas as pd
import pytest
from marketmirror.rate_limit import RateLimiter
from marketmirror.expenses import validate
from marketmirror.five_series import prepare,fit_model,score,all_forecasts,TARGETS,FiveOutputNet
from marketmirror.training_settings import TrainingSettings
from marketmirror.sql.schema import metadata
from scripts.testplan import plan,advance

def test_no_comparison_storage():
    assert not any('scenario' in k or 'comparison' in k for k in metadata.tables)

def test_rate_limit():
    limiter=RateLimiter(limit=2,window=10);assert limiter.allow('a',0);assert limiter.allow('a',1);assert not limiter.allow('a',2);assert limiter.allow('a',10)

def test_expense_units():
    row=dict(market='California',item='insurance',year=2020,value=1000,unit='USD/year',source_url='https://example.com')
    assert validate(row)['value']==1000
    with pytest.raises(ValueError):validate(row|{'unit':'fraction'})

def test_random_rotation(tmp_path,monkeypatch):
    monkeypatch.setenv('MM_TEST_MODE','rotating');seen=[]
    for _ in range(10):
        g=plan(tmp_path);assert g not in seen;seen.append(g);advance(tmp_path,g)
    assert sorted(seen)==list(range(1,11));assert 1<=plan(tmp_path)<=10

def test_five_output_mask_and_separate_predictions():
    months=pd.period_range('2000-01',periods=180,freq='M').astype(str).tolist();rows=[]
    for j,k in enumerate(TARGETS):
        for i,m in enumerate(months):
            if k=='home_upper' and i==80:continue
            v=.005 if k=='stock' else (1000+100*j)*1.003**i
            rows.append(dict(source=k,region='US' if k=='stock' else 'San Diego, CA',month=m,value=v))
    dates,a,series,features=prepare(rows);assert np.isnan(a[80,4]) and np.isnan(a[81,4]);assert len(features)==5
    settings=TrainingSettings(hidden=8,lookback=6,min_epochs=1);net,mean,sd,_=fit_model(a,settings,2,108,144)
    assert isinstance(net,FiveOutputNet) and net.head.out_features==5
    methods,base=score(net,a,settings,mean,sd,108,144,series);assert set(methods)==set(TARGETS)
    fs=all_forecasts(net,dates,a,series,settings,mean,sd,methods,base,'candidate');assert fs and all(r['low']<=r['value']<=r['high'] for r in fs)
