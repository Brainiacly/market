# /tests/test_training_settings.py
import json
import numpy as np
import pytest
import torch
from marketmirror.training_settings import TrainingSettings
from marketmirror.forecast import ForecastNet,train,predict
from marketmirror.gaps import cpi_estimates


@pytest.mark.parametrize('patch',[{'learning_rate':float('nan')},{'learning_rate':.2},{'hidden':7},{'layers':5},{'lookback':1},{'patience':0},{'min_epochs':2001},{'hidden':16.5},{'bias':'yes'},{'bias_init':float('inf')},{'bias_init':-2}])
def test_invalid_training_settings(patch):
    with pytest.raises(ValueError):TrainingSettings(**patch)


def test_training_options():
    s=TrainingSettings.from_form({'learning_rate':'.005','hidden':'48','layers':'2','lookback':'18','bias':'false','bias_init':'-.25','patience':'8','min_epochs':'10'},20)
    assert s.train_kwargs(4)==dict(learning_rate=.005,hidden=48,layers=2,lookback=18,bias=False,bias_init=-.25,patience=8,min_epochs=4)
    assert TrainingSettings.from_form({},2).min_epochs==2
    with pytest.raises(ValueError):TrainingSettings.from_form({'bias':'invalid'},20)
    with pytest.raises(ValueError):TrainingSettings.from_form({'hidden':'abc'},20)


def test_bias_and_architecture():
    net=ForecastNet(hidden=32,features=4,layers=2,bias=True,bias_init=.25)
    assert net.lstm.num_layers==2 and net.lstm.hidden_size==32
    for name,param in net.named_parameters():
        assert torch.all(param.abs()<=1)
        assert torch.allclose(param*100000,(param*100000).round(),atol=1e-8,rtol=0)
        assert torch.unique(param).numel()>1
    assert net.head.bias.dtype==torch.float64
    assert all('bias' not in name for name,_ in ForecastNet(bias=False).named_parameters())
    data=np.random.default_rng(1).normal(.002,.005,(130,4))
    net,meta=train(data,epochs=2,**TrainingSettings(hidden=24,layers=2,lookback=18,bias=False,learning_rate=.002).train_kwargs(2))
    assert meta['lookback']==18 and meta['learning_rate']==.002 and meta['hidden']==24 and meta['layers']==2 and not meta['bias']
    assert len(meta['metrics'])==3 and np.array(predict(net,meta,data,2)).shape==(2,4)


def test_early_stopping_and_restore(monkeypatch):
    monkeypatch.setattr(torch.optim.Adam,'step',lambda *args,**kwargs:None)
    data=np.random.default_rng(2).normal(.002,.005,(130,3)); messages=[]
    net,meta=train(data,epochs=9,progress=messages.append,patience=2,min_epochs=4)
    assert meta['best_epoch']==1 and meta['epochs_completed']==4
    assert any('Early stopping at epoch 4' in m for m in messages)
    _,restored=train(data,epochs=1,initial_state=net.state_dict())
    assert restored['epochs_completed']==1
    with pytest.raises(ValueError):train(data,lookback=128)


def test_cpi_bounded_estimates():
    original={'2020-01':100,'2020-04':106,'2020-10':120};result=cpi_estimates(original)
    assert set(result)=={'2020-02','2020-03'} and result['2020-02']['value']==102
    assert result['2020-03']['value']==104 and result['2020-03']['left']=='2020-01'
    assert len(original)==3


def test_cli_training_options(monkeypatch,tmp_path):
    from unittest.mock import Mock
    from marketmirror import pipeline_cli
    repo=Mock();run=Mock();monkeypatch.setattr(pipeline_cli.Repository,'connect',lambda _:repo)
    monkeypatch.setattr(pipeline_cli,'database_url',lambda:'test');monkeypatch.setattr('marketmirror.five_series.train_candidate',run);monkeypatch.setattr('marketmirror.config.ROOT',tmp_path)
    monkeypatch.setattr(pipeline_cli.sys,'argv',['pipeline_cli','train','3','cpi,rate15',json.dumps({'hidden':64,'lookback':36})])
    pipeline_cli.main()
    assert run.call_args.args[2]==['cpi','rate15'] and run.call_args.args[3].hidden==64


def test_nonfinite_validation_rejected(monkeypatch):
    class InvalidLoss(torch.nn.Module):
        def forward(self,pred,actual):return (pred*0).sum()+float('nan')
    monkeypatch.setattr(torch.nn,'MSELoss',InvalidLoss)
    with pytest.raises(ValueError,match='valid candidate'):
        train(np.zeros((130,3)),epochs=1)
