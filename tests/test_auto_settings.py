# /tests/test_auto_settings.py
import json
from dataclasses import asdict
import torch
from sqlalchemy import create_engine
from marketmirror import automation
from marketmirror.auto_settings import qualified_settings, apply_if_unchanged, progress_from_log, TARGETS
from marketmirror.five_series import FiveOutputNet, random_initial_parameters
from marketmirror.repository import Repository
from marketmirror.training_settings import TrainingSettings


def test_random_initialization():
    first=FiveOutputNet(5,8,2,True);second=FiveOutputNet(5,8,2,True)
    random_initial_parameters(first,17);random_initial_parameters(second,17)
    for (name,a),(_,b) in zip(first.named_parameters(),second.named_parameters()):
        assert torch.equal(a,b),name
        assert a.abs().max()<=1 and torch.allclose(a*100000,(a*100000).round(),atol=.01,rtol=0)
        assert torch.unique(a).numel()>1
    random_initial_parameters(second,18)
    assert not torch.equal(first.head.weight,second.head.weight)
    assert not torch.equal(first.head.bias,second.head.bias)


def test_apply_qualified_only_and_compare_and_swap(tmp_path):
    settings=asdict(TrainingSettings(hidden=16,min_epochs=1000,output_head="relu"));winner={'settings':settings,'epochs':2000,'configuration':{'optional':['cpi']},'training':{'epochs_completed':1000}}
    final={'winner':winner,'diagnostic_pass':True,'downturn':{'first':'2022-01'},'compatibility':{'passed':True,'available':sorted(TARGETS),'details':{k:'Pass' for k in ('home','home_lower','home_upper')}},'series':{k:{'method':'lstm'} for k in TARGETS}}
    (tmp_path/'BestSettings.json').write_text(json.dumps({'winner':winner}));path=tmp_path/'FinalTest.json';path.write_text(json.dumps(final))
    proposed=qualified_settings(tmp_path);assert proposed['hidden']==16 and proposed['optional']==['cpi']
    repo=Repository(create_engine('sqlite://'));repo.initialize()
    assert apply_if_unchanged(repo,{},proposed)
    assert automation.load(repo,'manual_training')==proposed
    assert not apply_if_unchanged(repo,{},dict(proposed,hidden=32))
    assert automation.load(repo,'manual_training')==proposed
    final['series']['rent']['method']='none';path.write_text(json.dumps(final));assert qualified_settings(tmp_path)==proposed
    for v in final['series'].values():v['method']='none'
    path.write_text(json.dumps(final));assert qualified_settings(tmp_path) is None
    repo.engine.dispose()


def test_progress():
    assert progress_from_log('')[0]==0
    assert progress_from_log('[18/36] screen-001-seed42: score')[0]==35
    assert progress_from_log('[36/36] screen-001-seed42: score\n[6/12] finalist-001-seed42: score')[0]==82
    assert progress_from_log('Validation winner frozen. Running independent final test')[0]==95


def test_all_output_heads_checkpoint_roundtrip():
    from marketmirror.training_settings import OUTPUT_HEADS
    from marketmirror.five_series import restore_net
    for head in OUTPUT_HEADS:
        settings=TrainingSettings(hidden=8,output_head=head)
        net=FiveOutputNet(5,8,output_head=head)
        random_initial_parameters(net,42)
        x=torch.randn(2,6,10,dtype=torch.float64)
        y=net(x);y.sum().backward()
        assert y.shape==(2,5) and y.dtype==torch.float64
        assert all(p.grad is not None and torch.isfinite(p.grad).all() for p in net.parameters())
        restored=restore_net(5,settings,net.state_dict())
        assert torch.equal(y,restored(x))
        with torch.no_grad():
            net.head.weight.zero_();net.head.bias.fill_(-1.)
        assert torch.all(net(x)==-1) # negative predictions remain possible
    old=FiveOutputNet(5,8,dtype=torch.float32)
    assert next(restore_net(5,TrainingSettings(hidden=8),old.state_dict()).parameters()).dtype==torch.float32
