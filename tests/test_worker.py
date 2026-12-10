# /tests/test_worker.py
"""Scheduler tests use isolated SQLite and controlled time; no network downloads."""
from datetime import datetime, timezone, timedelta
from unittest.mock import Mock
from sqlalchemy import create_engine
import pytest
from marketmirror import automation, worker
from marketmirror.repository import Repository

NOW=datetime(2026,12,4,12,tzinfo=timezone.utc)

@pytest.fixture
def repo():
    r=Repository(create_engine('sqlite://')); r.initialize()
    yield r
    r.engine.dispose()


def test_persistent_policy_and_due(repo,monkeypatch):
    monkeypatch.setattr(automation,'utcnow',lambda:NOW)
    assert automation.policy(repo)==automation.DEFAULTS
    assert automation.due_at(automation.policy(repo),{},NOW)==NOW.replace(day=20,hour=0)
    automation.save_policy(repo,{'download':'1','train':'1','month_day':'4'})
    assert automation.policy(repo)==(automation.DEFAULTS|{'month_day':4})
    assert automation.due_at(automation.policy(repo),{'checked_at':NOW.isoformat()},NOW)==NOW.replace(year=2027,month=1,hour=0)
    automation.save_policy(repo,{'month_day':'4'})
    assert automation.due_at(automation.policy(repo),{},NOW) is None
    with pytest.raises(ValueError): automation.save_policy(repo,{'month_day':'invalid'})


def test_no_training_on_startup_or_unchanged_data(repo, monkeypatch):
    monkeypatch.setattr(automation,'utcnow',lambda:NOW)
    automation.save_policy(repo,{'download':'1','train':'1','month_day':'4'})
    cycle=Mock();monkeypatch.setattr(worker,'cycle',cycle)
    assert worker.tick(repo,NOW,Mock()) is False
    cycle.assert_not_called()
    assert worker.tick(repo,NOW-timedelta(minutes=16),Mock()) is True
    assert cycle.call_count==1 and cycle.call_args.kwargs['action']=='refresh'
    assert worker.tick(repo,NOW-timedelta(minutes=16),Mock()) is False
    assert automation.load(repo,'state')['checked_at']==NOW.isoformat()


def test_training_only_on_changed_selected_verified_data(repo,monkeypatch,tmp_path):
    monkeypatch.setattr(automation,'utcnow',lambda:NOW)
    automation.save_policy(repo,{'download':'1','train':'1','month_day':'4'})
    monkeypatch.setenv('MM_TRAIN_EPOCHS','5');monkeypatch.setenv('MM_TRAIN_HIDDEN','64');monkeypatch.setenv('MM_TRAIN_FEATURES','rate15,cpi')
    def cycle(repo,action,**kwargs):
        if action=='refresh':
            repo.replace(dict(key='home',url='https://example.com',retrieved_at=NOW.replace(tzinfo=None),sha256='a'*64),[dict(source='home',region='San Diego, CA',month='2020-01',value=120.)])
        else: return 'candidate'
    mocked=Mock(side_effect=cycle);monkeypatch.setattr(worker,'cycle',mocked)
    trainer=Mock(return_value='candidate');monkeypatch.setattr('marketmirror.five_series.train_candidate',trainer);monkeypatch.setattr(worker,'ROOT',tmp_path)
    assert worker.tick(repo,NOW-timedelta(minutes=16),Mock())
    assert [c.kwargs['action'] for c in mocked.call_args_list]==['refresh']
    assert trainer.call_args.args[3].hidden==64 and trainer.call_args.args[1]==5
    assert trainer.call_args.args[2]==('rate15','cpi')
    assert automation.load(repo,'state')['trained_at']==NOW.isoformat()
    monkeypatch.setattr(automation,'utcnow',lambda:NOW.replace(year=2027,month=1));mocked.reset_mock()
    assert worker.tick(repo,NOW,Mock());assert mocked.call_count==1


def test_worker_readiness_and_failure(tmp_path,monkeypatch):
    from filelock import Timeout
    class StopWorker(Exception): pass
    r=Mock();monkeypatch.setattr(worker,'ROOT',tmp_path)
    monkeypatch.setattr(worker,'website_ready',Mock(side_effect=[False,True,True,True,True]))
    monkeypatch.setattr(worker.Repository,'connect',Mock(return_value=r));monkeypatch.setattr(worker,'database_url',lambda:'test-only')
    monkeypatch.setattr(worker,'tick',Mock(side_effect=[Timeout('locked'),ValueError('failed'),None]))
    monkeypatch.setattr(worker.time,'sleep',Mock(side_effect=[None,None,None,StopWorker]))
    with pytest.raises(StopWorker):worker.run()
    assert worker.tick.call_count==3 and r.event.call_count==1
    assert 'retry later' in (tmp_path/'runtime/quality/pipeline.log').read_text()
    r.engine.dispose.assert_called_once()


def test_website_health_and_invalid_settings(monkeypatch):
    from urllib.error import URLError
    response=Mock();response.__enter__=Mock(return_value=Mock(status=200));response.__exit__=Mock(return_value=False)
    monkeypatch.setattr(worker,'urlopen',Mock(return_value=response));assert worker.website_ready()
    worker.urlopen.side_effect=URLError('offline');assert not worker.website_ready()
    monkeypatch.setenv('MM_TRAIN_EPOCHS','0')
    with pytest.raises(ValueError):worker.training_options()


@pytest.mark.parametrize('disabled_during, result', [(True,None),(False,None)])
def test_schedule_no_candidate_and_policy_changed(repo,monkeypatch,disabled_during,result,tmp_path):
    monkeypatch.setattr(automation,'utcnow',lambda:NOW)
    automation.save_policy(repo,{'download':'1','train':'1','month_day':'4'})
    def cycle(repo,action,**kwargs):
        if action=='refresh':
            repo.replace(dict(key='home',url='https://example.com',retrieved_at=NOW.replace(tzinfo=None),sha256='a'*64),[dict(source='home',region='San Diego, CA',month='2020-01',value=120.)])
            if disabled_during:automation.save_policy(repo,{'download':'1','month_day':'4'})
        return result
    mock=Mock(side_effect=cycle);monkeypatch.setattr(worker,'cycle',mock)
    trainer=Mock(return_value=result);monkeypatch.setattr('marketmirror.five_series.train_candidate',trainer);monkeypatch.setattr(worker,'ROOT',tmp_path)
    assert worker.tick(repo,NOW-timedelta(minutes=16),Mock())
    assert mock.call_count==1
    assert trainer.call_count==(0 if disabled_during else 1)
    assert 'trained_at' not in automation.load(repo,'state')


def test_worker_entry_point_and_unhealthy_after_launch(tmp_path,monkeypatch):
    import runpy
    from unittest.mock import patch
    class StopWorker(Exception): pass
    r=Mock();monkeypatch.setenv('MM_BACKUP_DIR','')
    response=Mock();response.__enter__=Mock(side_effect=[Mock(status=200),Mock(status=503)]);response.__exit__=Mock(return_value=False)
    with patch('marketmirror.repository.Repository.connect',return_value=r),patch('marketmirror.config.database_url',return_value='test-db'),patch('marketmirror.config.ROOT',tmp_path),patch('urllib.request.urlopen',return_value=response),patch('time.sleep',side_effect=StopWorker):
        with pytest.raises(StopWorker):runpy.run_module('marketmirror.worker',run_name='__main__')
    assert r.event.call_count==0
    assert r.engine.dispose.call_count==1
