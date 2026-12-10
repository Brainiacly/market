# /tests/test_model_library.py
import json
from pathlib import Path
from unittest.mock import Mock
import pandas as pd
from sqlalchemy import create_engine,select
from marketmirror import five_series,model_reset,automation
from marketmirror.repository import Repository
from marketmirror.sql import schema
from marketmirror.training_settings import TrainingSettings

def test_multiple_models_have_separate_folders_and_frozen_data(tmp_path,monkeypatch):
    monkeypatch.setattr(five_series,'ROOT',tmp_path)
    repo=Repository(create_engine('sqlite://'));repo.initialize()
    months=pd.period_range('2000-01',periods=180,freq='M').astype(str)
    rows=[dict(source=k,region='US' if k=='stock' else five_series.CITY,month=m,value=.005 if k=='stock' else (1000+j*100)*1.003**i) for j,k in enumerate(five_series.TARGETS) for i,m in enumerate(months)]
    monkeypatch.setattr(repo,'snapshot',lambda:([],rows))
    settings=TrainingSettings(hidden=8,lookback=6,min_epochs=1)
    ids=[five_series.train_candidate(repo,1,settings=settings,progress=lambda _:None) for _ in range(2)]
    records=repo.rows(select(schema.models));assert len(records)==2 and {r['state'] for r in records}=={'candidate'}
    assert len(set(ids))==2
    for r in records:
        meta=r['metadata_json'];folder=(tmp_path/r['artifact']).parent
        assert folder.name.endswith(r['id']) and (folder/'weights.pt').is_file() and (folder/'checkpoints').is_dir()
        assert (folder/'training-data.json').is_file() and meta['data_coverage']['home']['verified_months']==180
        assert json.loads((folder/'metadata.json').read_text())['trained_at']==meta['trained_at']
        assert five_series.sha(folder/'training-data.json')==meta['training_data_sha256']
    counts,archive=model_reset.reset(repo,tmp_path,apply=False);assert counts['models']==2 and archive is None
    (tmp_path/'runtime/raw').mkdir();(tmp_path/'runtime/raw/source.bin').write_bytes(b'original')
    _,archive=model_reset.reset(repo,tmp_path,apply=True)
    assert len(json.loads((archive/'records.json').read_text())['models'])==2
    assert not repo.rows(select(schema.models)) and (archive/'models').is_dir()
    assert (tmp_path/'runtime/raw/source.bin').read_bytes()==b'original' and not automation.policy(repo)['train']
    repo.engine.dispose()
