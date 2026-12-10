# /tests/test_initialization.py
import numpy as np
import torch
from concurrent.futures import ThreadPoolExecutor
from marketmirror.initialization import seed_plan, new_seed, parameter_checksum
from marketmirror.five_series import FiveOutputNet, fit_model, restore_net
from marketmirror.gap_engine import GapNet, fit_gap, SERIES
from marketmirror.forecast import ForecastNet, train
from marketmirror.training_settings import TrainingSettings


def test_new_instances_independent_and_explicit_reproduction():
    for factory in (lambda **kw:FiveOutputNet(5,8,**kw),lambda **kw:GapNet(9,8,**kw),lambda **kw:ForecastNet(8,**kw)):
        first,second=factory(),factory()
        assert first.initialization_seed!=second.initialization_seed
        assert parameter_checksum(first)!=parameter_checksum(second)
        clone=factory(seed=first.initialization_seed)
        assert parameter_checksum(first)==parameter_checksum(clone)
        for p in first.parameters():
            assert p.dtype==torch.float64 and p.abs().max()<=1
            assert torch.allclose(p*100000,(p*100000).round(),atol=1e-8,rtol=0)
            if p.numel()>1:assert torch.unique(p).numel()>1


def test_seed_plan_and_concurrent_generation():
    a=seed_plan(300);b=seed_plan(300)
    with ThreadPoolExecutor(max_workers=8) as pool:c=list(pool.map(lambda _:new_seed(),range(300)))
    assert len(set(a+b+c))==900


def test_five_fit_and_restore(monkeypatch):
    a=np.random.default_rng(9).normal(0,.01,(80,5));s=TrainingSettings(hidden=8,lookback=6,min_epochs=1)
    monkeypatch.setattr(torch.optim.Adam,'step',lambda *args,**kwargs:None)
    d1={};d2={};d3={}
    net,*_=fit_model(a,s,1,50,65,diagnostics=d1)
    fit_model(a,s,1,50,65,diagnostics=d2)
    fit_model(a,s,1,50,65,initial=net.state_dict(),diagnostics=d3)
    assert d1['initialization_seed']!=d2['initialization_seed']
    assert d1['initial_parameter_sha256']!=d2['initial_parameter_sha256']
    assert d1['initial_parameter_sha256']==d3['initial_parameter_sha256']==parameter_checksum(restore_net(5,s,net.state_dict()))


def test_gap_fit_independent():
    import pandas as pd
    dates=pd.period_range('2000-01',periods=150,freq='M').astype(str)
    data={k:{m:100+i*.1+j for i,m in enumerate(dates)} for j,k in enumerate(SERIES)}
    _,a=fit_gap(data,'cpi','internal',1,epochs=1,hidden=8,progress=lambda _:None)
    _,b=fit_gap(data,'cpi','internal',1,epochs=1,hidden=8,progress=lambda _:None)
    assert a['seed']!=b['seed'] and a['initial_parameter_sha256']!=b['initial_parameter_sha256']


def test_legacy_fresh_and_warm_start(monkeypatch):
    a=np.random.default_rng(10).normal(0,.01,(130,3));monkeypatch.setattr(torch.optim.Adam,'step',lambda *args,**kwargs:None)
    net,x=train(a,epochs=1,hidden=8);_,y=train(a,epochs=1,hidden=8)
    _,z=train(a,epochs=1,hidden=8,initial_state=net.state_dict())
    assert x['seed']!=y['seed'] and x['initial_parameter_sha256']!=y['initial_parameter_sha256']
    assert x['initial_parameter_sha256']==z['initial_parameter_sha256']
