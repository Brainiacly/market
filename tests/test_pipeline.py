# /tests/test_pipeline.py
from sqlalchemy import create_engine
import pandas as pd
import pytest
from marketmirror.repository import Repository,now
from marketmirror import pipeline
from marketmirror.sql import read


def test_training_persists_candidate_and_forecasts(tmp_path,monkeypatch):
    monkeypatch.setattr(pipeline,'ROOT',tmp_path)
    repo=Repository(create_engine('sqlite://'));repo.initialize()
    with pytest.raises(ValueError,match='common months'):pipeline.prepare(repo)
    # Artificial fixture confined to test DB, never used by production pipeline.
    months=pd.period_range('2015-01',periods=135,freq='M')
    for key,region,start in [('home',pipeline.CITY,300000),('rent',pipeline.CITY,1500),('stock','US',.005)]:
        repo.replace(dict(key=key,url='https://example.com',retrieved_at=now(),sha256='a'*64),[dict(source=key,region=region,month=str(month),value=start*(1.002**i) if key!='stock' else start) for i,month in enumerate(months)])
    messages=[];v=pipeline.train_candidate(repo,epochs=2,progress=messages.append)
    row=repo.rows(read.model_rows())[0];assert row['id']==v and row['state']=='candidate' and row['metadata_json']['eligible'] is False
    assert (tmp_path/row['artifact']).is_file();assert len(repo.rows(read.forecast_rows(),dict(version=v,city=pipeline.CITY)))==120
    assert any('Epoch 2/2' in m for m in messages)
    assert pipeline.train_candidate(repo,epochs=2,progress=messages.append) is None
    with pytest.raises(ValueError):repo.transition(v,'approve')
    repo.engine.dispose()


def test_downturn_and_pipeline_actions(monkeypatch,tmp_path):
    from unittest.mock import Mock
    import numpy as np
    monkeypatch.setattr(pipeline,'ROOT',tmp_path)
    values=np.tile([.002,.001,.004],(100,1));values[-12:,-3]=-.01
    months=[str(m) for m in pd.period_range('2015-01',periods=101,freq='M')]
    result=pipeline.assess_downturn(values,months,2,lambda _:None)
    assert result and result['training_through']<result['start']<=result['end']
    refresh=Mock();train=Mock(return_value='version');monkeypatch.setattr(pipeline,'refresh',refresh);monkeypatch.setattr(pipeline,'train_candidate',train)
    prepare=Mock();monkeypatch.setattr('marketmirror.prepared_market.prepare',prepare)
    repo=Mock();assert pipeline.cycle(repo,'refresh') is None;refresh.assert_called_once();train.assert_not_called()
    assert pipeline.cycle(repo,'train')=='version';assert pipeline.cycle(repo,'all')=='version'


def test_candidate_copy_and_invalid_gap(tmp_path,monkeypatch):
    import numpy as np
    import torch
    from marketmirror.forecast import ForecastNet
    from unittest.mock import Mock
    monkeypatch.setattr(pipeline,'ROOT',tmp_path)
    repo=Repository(create_engine('sqlite://'));repo.initialize()
    months=pd.period_range('2015-01',periods=135,freq='M')
    for key,region,start in [('home',pipeline.CITY,300000),('rent',pipeline.CITY,1500),('stock','US',.005),('cpi','US',100),('rate30','US',5)]:
        values=[dict(source=key,region=region,month=str(month),value=start*(1.002**i) if key in ('home','rent','cpi') else start) for i,month in enumerate(months)]
        repo.replace(dict(key=key,url='https://example.com',retrieved_at=now(),sha256='b'*64),values)
    repo.candidate(dict(id='badpath',state='approved',metadata_json={'eligible':True},artifact='../outside.pt'))
    with pytest.raises(ValueError,match='artifact path'):pipeline.train_candidate(repo,epochs=2,force=True)
    from sqlalchemy import delete
    from marketmirror.sql.schema import models
    with repo.engine.begin() as c:c.execute(delete(models))
    folder=tmp_path/'runtime/models';folder.mkdir(parents=True);torch.save(ForecastNet().state_dict(),folder/'approved.pt')
    repo.candidate(dict(id='approved',state='approved',metadata_json={'eligible':True,'train_through':'2017-01','validation_through':'2018-01'},artifact='runtime/models/approved.pt'))
    from marketmirror.training_settings import TrainingSettings
    new=pipeline.train_candidate(repo,epochs=2,force=True,progress=lambda _:None,settings=TrainingSettings(hidden=16,lookback=12))
    assert next(r for r in repo.rows(read.model_rows()) if r['id']==new)['metadata_json']['warm_started']
    assert any(r['id']==new and r['metadata_json']['parent_model']=='approved' and r['metadata_json']['compatibility_passed'] for r in repo.rows(read.model_rows()))
    assert next(r for r in repo.rows(read.model_rows()) if r['id']=='approved')['state']=='approved'
    def bad_simulate(*args,**kwargs):raise ValueError('invalid candidate comparison')
    monkeypatch.setattr('marketmirror.finance.simulate',bad_simulate)
    failed=pipeline.train_candidate(repo,epochs=2,force=True,progress=lambda _:None)
    assert next(r for r in repo.rows(read.model_rows()) if r['id']==failed)['metadata_json']['compatibility_passed'] is False
    sources,rows=repo.snapshot();mock=Mock();mock.snapshot.return_value=(sources,[r for r in rows if r['month']!='2020-05'])
    gap_months,gap_values,gap_series,_=pipeline.prepare(mock)
    assert '2020-05' not in gap_months and '2020-06' not in gap_months
    assert gap_months[0]=='2015-01' and gap_months[-1]=='2026-03'
    assert len(pipeline.window_indices(gap_values,12,{'months':gap_months}))>5
    repo.engine.dispose()


def test_pipeline_cli(monkeypatch,tmp_path):
    import runpy
    from unittest.mock import Mock
    import sys
    repo=Mock();monkeypatch.delenv('MM_BACKUP_DIR',raising=False)
    monkeypatch.setattr('marketmirror.repository.Repository.connect',lambda _:repo)
    monkeypatch.setattr('marketmirror.config.database_url',lambda:'test')
    def run(repo,action,progress):
        assert action=='refresh';progress('test run')
    train_five=Mock(return_value='candidate');monkeypatch.setattr('marketmirror.five_series.train_candidate',train_five);monkeypatch.setattr('marketmirror.config.ROOT',tmp_path)
    monkeypatch.setattr(pipeline,'cycle',run);monkeypatch.setattr(sys,'argv',['pipeline_cli','all','2'])
    runpy.run_module('marketmirror.pipeline_cli',run_name='__main__');repo.engine.dispose.assert_called_once();assert train_five.call_args.args[1]==2


def test_feature_selection_and_pipeline_failure(monkeypatch,tmp_path):
    from unittest.mock import Mock
    assert pipeline.select_features(['rate15','cpi'])==('home','rent','stock','rate15','cpi')
    with pytest.raises(ValueError,match='Unknown training feature'):pipeline.select_features(['unknown'])
    monkeypatch.setattr(pipeline,'ROOT',tmp_path)
    monkeypatch.setattr(pipeline,'train_candidate',Mock(side_effect=ValueError('missing observations')))
    messages=[]
    with pytest.raises(ValueError,match='missing observations'):pipeline.cycle(Mock(),'train',progress=messages.append)
    assert any('Pipeline failed' in m for m in messages)
