# /tests/test_settings_search.py
import itertools
import math
import json
import numpy as np
import pandas as pd
from sqlalchemy import create_engine, select
from marketmirror import five_series as five
from marketmirror.repository import Repository
from marketmirror.sql import schema
from marketmirror.training_settings import TrainingSettings
from TuneMarketMirror import grid, pairwise, search_design, ALPHAS, HEADS, settings_for, run_tasks, atomic_json, final_evaluation, LOOKBACKS, memory_readiness


def sample_rows():
    dates=pd.period_range('2000-01',periods=264,freq='M').astype(str).tolist();rows=[]
    rng=np.random.default_rng(8)
    for j,k in enumerate(five.TARGETS+five.OPTIONAL):
        level=1000.+j*100
        for i,m in enumerate(dates):
            if k=='rent' and i<120:continue
            if k=='stock':v=float(rng.normal(.007,.025))
            elif k in five.OPTIONAL:v=100+i*.2 if k=='cpi' else 4+i*.001
            else:
                level*=1+(-.015 if 209<=i<221 and k.startswith('home') else .003+float(rng.normal(0,.002)))
                v=level
            rows.append(dict(source=k,region='US' if k=='stock' or k in five.OPTIONAL else five.CITY,month=m,value=v))
    return rows


def test_pairwise_covers_every_pair():
    factors=grid(five.OPTIONAL);design,n,full=pairwise(factors)
    assert full==math.prod(len(v) for v in factors.values())
    complete,_,full=search_design(five.OPTIONAL)
    assert full==math.prod(len(v) for k,v in factors.items() if k!='learning_rate')*len(ALPHAS)
    assert {c["lookback"] for c in complete}==set(LOOKBACKS)
    assert len(complete)<500
    assert all((k,) in factors['optional'] for k in five.OPTIONAL)
    assert tuple(five.OPTIONAL) in factors['optional']
    assert {c["learning_rate"] for c in complete}==set(ALPHAS)
    assert {c["output_head"] for c in complete}==set(HEADS)
    assert {c["output_head"] for c in complete if c["learning_rate"]==.003 and c["hidden"]==32 and c["layers"]==1 and c["lookback"]==24 and not c["optional"] and not c["automatic"] and c["patience"]==100}==set(HEADS)
    for a,b in itertools.combinations(factors,2):
        assert {(r[a],r[b]) for r in design}==set(itertools.product(factors[a],factors[b]))
    assert settings_for(design[0],2000).min_epochs==100


def test_five_report_and_deferred_holdout(tmp_path,monkeypatch):
    monkeypatch.setattr(five,'ROOT',tmp_path)
    repo=Repository(create_engine('sqlite://'));repo.initialize();rows=sample_rows();monkeypatch.setattr(repo,'snapshot',lambda:([],rows))
    settings=TrainingSettings(hidden=8,lookback=6,min_epochs=1,output_head="gelu")
    five.train_candidate(repo,1,settings=settings,progress=lambda _:None)
    record=repo.rows(select(schema.models))[0];folder=(tmp_path/record['artifact']).parent
    assert record['metadata_json']['admin_tested'] is False and not repo.rows(select(schema.series_forecasts))
    assert all(v['lstm_error'] is None for v in record['metadata_json']['methods'].values())
    assert (folder/'TrainingSummary.txt').is_file() and (folder/'TrainingEpochs.csv').is_file()
    assert not (folder/'TestingSummary.txt').exists()
    result=five.test_candidate(repo,record,progress=lambda _:None)
    assert result['admin_tested'] is True and (folder/'TestingSummary.txt').is_file()
    content=json.loads((folder/'TestingSummary.txt').read_text().split('\n',1)[1]);assert set(content['horizon_diagnostics'])=={'1','3','6','12'}
    assert set(content['methods'])==set(five.TARGETS) and content['data']['rent']['fit']['usable']>24
    repo.engine.dispose()


def test_parallel_worker_and_final_holdout(tmp_path):
    rows=sample_rows();months,a,series,features=five.prepare(rows,five.OPTIONAL);tr,va=five.split(a,36)
    assert tr==len(months)-48 and va==len(months)-24
    (tmp_path/'trials').mkdir();np.savez_compressed(tmp_path/'validation-only.npz',values=a[:va]);manifest={'split':[tr,va],'months':months};atomic_json(tmp_path/'SearchPlan.json',manifest)
    config=pairwise(grid(five.OPTIONAL))[0][0];config=dict(config,hidden=8,lookback=6)
    tasks=[('finalist',0,config,s,100) for s in (42,73)]
    results=run_tasks(tasks,tmp_path,2,1);assert len(results)==2 and all(r['status']=='ok' for r in results)
    for r in results:
        assert r['training']['epochs_completed']==100
        assert all(v['months']==24 for v in r['validation'].values())
    first=next(r for r in results if r['seed']==42)
    final=final_evaluation(tmp_path,manifest,first, sum(r['rank'] for r in results)/2,{'rows':rows},1)
    assert len(final['final_test_months'])==24 and set(final['series'])==set(five.TARGETS) and final['downturn'] is not None
    assert final['downturn']['last']<final['final_test_months'][0]


def test_long_memory_readiness():
    a=np.ones((320,5));a[:180,1]=np.nan
    readiness=memory_readiness(a,272,296)
    assert readiness['120']['status']=='scheduled'
    assert readiness['240']['targets']['rent']['fit']==32
    assert readiness['240']['status']=='scheduled'
    for m in (360,480,600):assert readiness[str(m)]['status'].startswith('skipped')
    extended=np.ones((720,5));extended[696:]=np.nan
    assert all(v['status']=='scheduled' for v in memory_readiness(extended,672,696).values())
    assert TrainingSettings(lookback=600).lookback==600
    import pytest
    with pytest.raises(ValueError):TrainingSettings(lookback=601)
    available=tuple(int(k) for k,v in readiness.items() if v['status']=='scheduled')
    design,_,_=search_design((),available)
    assert {v['lookback'] for v in design}==set(available)
