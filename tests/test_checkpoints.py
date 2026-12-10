# /tests/test_checkpoints.py
import numpy as np
import pytest
import torch
from marketmirror.checkpoints import CheckpointStore
from marketmirror.forecast import train
from marketmirror.training_settings import TrainingSettings


def test_retention_and_exact_resume(tmp_path):
    data=np.random.default_rng(42).normal(.003,.004,(130,3))
    context={'features':['home','rent','stock']};run='a'*32
    store=CheckpointStore(tmp_path,run)
    _,meta=train(data,epochs=12,checkpoint=store,context=context)
    rows=store.entries();assert len([r for r in rows if r['recent']])==5
    assert len([r for r in rows if r['best']])==5
    assert {r['epoch'] for r in rows if r['recent']}==set(range(8,13))
    assert len(list(store.folder.glob('*.pt')))==len(rows)
    ignored=store.root/"not-a-run";ignored.mkdir();(ignored/"index.json").write_text("[]")
    assert len(CheckpointStore.inventory(tmp_path))==len(rows)
    saved=CheckpointStore.load(tmp_path,run,12)
    assert saved['optimizer']['state'] and any('bias' in k for k in saved['model'])
    target=CheckpointStore(tmp_path,'b'*32)
    _,meta=train(data,epochs=3,checkpoint=target,resume=saved,context=context)
    direct=CheckpointStore(tmp_path,'c'*32);train(data,epochs=15,checkpoint=direct,context=context,seed=saved['settings']['seed'])
    resumed=CheckpointStore.load(tmp_path,'b'*32,15);continuous=CheckpointStore.load(tmp_path,'c'*32,15)
    assert all(torch.equal(v,continuous['model'][k]) for k,v in resumed['model'].items())
    assert meta['resumed_from_epoch']==12 and meta['epochs_completed']==3
    with pytest.raises(ValueError,match='architecture changed'):train(data,epochs=1,resume=saved,lookback=13,context=context)
    with pytest.raises(ValueError,match='architecture changed'):train(data+.001,epochs=1,resume=saved,context=context)
    with pytest.raises(ValueError,match='not retained'):CheckpointStore.load(tmp_path,run,999)
    with pytest.raises(ValueError,match='Invalid'):CheckpointStore.load(tmp_path,'../outside',1)
    with pytest.raises(ValueError,match='Invalid'):CheckpointStore(tmp_path,'../outside')


def test_automatic_recovery(tmp_path,monkeypatch):
    monkeypatch.setattr(torch.optim.Adam,'step',lambda *args,**kwargs:None)
    data=np.random.default_rng(2).normal(.002,.005,(130,3)); messages=[]
    store=CheckpointStore(tmp_path,'d'*32)
    _,meta=train(data,epochs=12,patience=2,min_epochs=1,recovery_attempts=2,recovery_factor=.5,checkpoint=store,progress=messages.append)
    assert meta['best_epoch']==1 and meta['recoveries']==2 and meta['epochs_completed']==7
    assert meta['final_learning_rate']==pytest.approx(.00075)
    assert sum('Checkpoint recovery' in s for s in messages)==2
    assert any('Early stopping at epoch 7' in s for s in messages)
    assert CheckpointStore.load(tmp_path,'d'*32,1)['score']==meta['best_validation_loss']


def test_settings_bounds():
    for options in ({'checkpoint_recent':4},{'checkpoint_best':51},{'recovery_attempts':11},{'recovery_factor':1.1}):
        with pytest.raises(ValueError):TrainingSettings(**options)
    config=TrainingSettings.from_form({'checkpoint_recent':'7','checkpoint_best':'8','recovery_attempts':'0','recovery_factor':'.3'},20)
    assert (config.checkpoint_recent,config.checkpoint_best,config.recovery_attempts,config.recovery_factor)==(7,8,0,.3)


def test_atomic_checkpoint_replace_retries_and_preserves_old_index(tmp_path,monkeypatch):
    from marketmirror import checkpoints
    path=tmp_path/'index.json';path.write_text('old')
    stale=tmp_path/'index.json.tmp';stale.write_text('unrelated')
    real=checkpoints.os.replace;attempts=[];delays=[]
    def locked(source,dest):
        attempts.append(source)
        assert source!=stale and source.parent==path.parent
        assert path.read_text()=='old'
        if len(attempts)<=3:raise PermissionError(13,'simulated Windows sharing violation')
        real(source,dest)
    monkeypatch.setattr(checkpoints.os,'replace',locked)
    monkeypatch.setattr(checkpoints.time,'sleep',delays.append)
    checkpoints.atomic_write(path,lambda p:p.write_text('new'))
    assert path.read_text()=='new' and len(attempts)==4
    assert delays==[.05,.1,.2] and stale.read_text()=='unrelated'
    assert list(tmp_path.glob('index.json.*.tmp'))==[]


def test_atomic_checkpoint_permanent_lock_preserves_index(tmp_path,monkeypatch):
    from marketmirror import checkpoints
    path=tmp_path/'index.json';path.write_text('previous')
    def locked(*args):raise PermissionError(13,'persistent lock')
    monkeypatch.setattr(checkpoints.os,'replace',locked)
    monkeypatch.setattr(checkpoints.time,'sleep',lambda _:None)
    with pytest.raises(PermissionError,match='persistent lock'):
        checkpoints.atomic_write(path,lambda p:p.write_text('new'))
    assert path.read_text()=='previous' and list(tmp_path.glob('*.tmp'))==[]


def test_training_survives_transient_index_lock(tmp_path,monkeypatch):
    from marketmirror import checkpoints
    store=CheckpointStore(tmp_path,'e'*32)
    real=checkpoints.os.replace;blocked=[]
    def locked(source,dest):
        if dest==store.index and store.index.exists() and len(blocked)<3:
            blocked.append(str(source));raise PermissionError(13,'simulated Windows lock')
        real(source,dest)
    monkeypatch.setattr(checkpoints.os,'replace',locked)
    monkeypatch.setattr(checkpoints.time,'sleep',lambda _:None)
    data=np.random.default_rng(17).normal(.002,.005,(130,3))
    _,meta=train(data,epochs=8,checkpoint=store)
    assert blocked and meta['epochs_completed']==8
    assert CheckpointStore.load(tmp_path,'e'*32,8)['epoch']==8


def test_checkpoint_prune_lock_does_not_stop_training(tmp_path,monkeypatch,caplog):
    from marketmirror import checkpoints
    store=CheckpointStore(tmp_path,'f'*32)
    original=checkpoints.Path.unlink
    def locked(path,*args,**kwargs):
        if path.suffix=='.pt':raise PermissionError(13,'locked old checkpoint')
        return original(path,*args,**kwargs)
    monkeypatch.setattr(checkpoints.Path,'unlink',locked)
    monkeypatch.setattr(checkpoints.time,'sleep',lambda _:None)
    for epoch in range(1,12):
        store.save({'epoch':epoch,'score':float(epoch),'loss':float(epoch),'optimizer':{'param_groups':[{'lr':.003}]},'settings':{}})
    assert len(store.entries())==10 and CheckpointStore.load(tmp_path,'f'*32,11)['epoch']==11
    assert 'Could not prune obsolete checkpoint' in caplog.text
