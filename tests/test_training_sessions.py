# /tests/test_training_sessions.py
from datetime import datetime
import numpy as np
import pandas as pd
import pytest
from sqlalchemy import create_engine
from marketmirror.repository import Repository,now
from marketmirror import pipeline,training_sessions
from marketmirror.checkpoints import CheckpointStore
from marketmirror.sql import read
from marketmirror.training_settings import TrainingSettings


def test_selected_model_continues_and_cleanup_is_selective(tmp_path,monkeypatch):
    monkeypatch.setattr(pipeline,'ROOT',tmp_path)
    repo=Repository(create_engine('sqlite://'));repo.initialize()
    for key,region,start in [('home',pipeline.CITY,300000),('rent',pipeline.CITY,1500),('stock','US',.005)]:
        repo.replace(dict(key=key,url='https://example.com',retrieved_at=now(),sha256='a'*64),[dict(source=key,region=region,month=str(month),value=start*(1.002**i) if key!='stock' else start) for i,month in enumerate(pd.period_range('2015-01',periods=135,freq='M'))])
    settings=TrainingSettings(min_epochs=1)
    a=pipeline.train_candidate(repo,epochs=2,force=True,progress=lambda _:None,managed=True,new=True,settings=settings)
    b=pipeline.train_candidate(repo,epochs=2,force=True,progress=lambda _:None,managed=True,settings=settings)
    records={m['id']:m for m in repo.rows(read.model_rows())}
    assert records[b]['metadata_json']['training_session']==a
    assert records[b]['metadata_json']['checkpoint_parent'][0]==a
    assert records[b]['metadata_json']['resumed_from_epoch']>0
    assert training_sessions.selected(repo)=={'run':b,'session':a}
    with pytest.raises(ValueError,match='selected'):training_sessions.cleanup(tmp_path,repo,[b])
    assert training_sessions.cleanup(tmp_path,repo,[a])==1
    assert not (tmp_path/'runtime/checkpoints'/a).exists()
    assert (tmp_path/'runtime/checkpoints'/b).exists()
    assert [m['id'] for m in repo.rows(read.model_rows())]==[b]
    assert len(repo.rows(read.forecast_rows(),{'version':b,'city':pipeline.CITY}))==120
    repo.engine.dispose()


def test_append_only_data_preserves_optimizer_and_normalization(tmp_path):
    from marketmirror.forecast import train
    data=np.random.default_rng(9).normal(.002,.004,(135,3))
    months=[str(m) for m in pd.period_range('2010-01',periods=136,freq='M')]
    ctx={'features':['home','rent','stock'],'months':months,'sources':{'home':'old'}}
    store=CheckpointStore(tmp_path,'a'*32)
    train(data,epochs=2,checkpoint=store,context=ctx)
    cp=CheckpointStore.load(tmp_path,'a'*32,2)
    more=np.vstack([data,[[.001,.002,.003]]]);ctx2={**ctx,'months':months+['2021-05'],'sources':{'home':'new'}}
    target=CheckpointStore(tmp_path,'b'*32)
    _,meta=train(more,epochs=1,resume=cp,context=ctx2,checkpoint=target)
    assert meta['resumed_from_epoch']==2 and meta['mean']==cp['identity']['mean']
    cp2=CheckpointStore.load(tmp_path,'b'*32,3)
    _,meta2=train(more,epochs=1,resume=cp2,context=ctx2)
    assert meta2['resumed_from_epoch']==3
