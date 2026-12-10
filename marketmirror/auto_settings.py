# /marketmirror/auto_settings.py
"""Run the standalone search in an isolated process and persist qualified settings only."""
import json
import os
import re
import sys
from dataclasses import asdict
from pathlib import Path
from datetime import datetime, timezone
from filelock import FileLock
from sqlalchemy import select, insert, update
from . import automation
from .config import ROOT, database_url
from .repository import Repository
from .sql.schema import automation_settings
from .training_settings import TrainingSettings

KEY='manual_training'
TARGETS={'home','home_lower','home_upper','rent','stock'}
from .five_series import OPTIONAL as FORECAST_OPTIONAL
OPTIONAL=set(FORECAST_OPTIONAL)


def save_status(path, **data):
    tmp=path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data,indent=2),encoding='utf8');tmp.replace(path)


def qualified_settings(folder):
    final=json.loads((folder/'FinalTest.json').read_text(encoding='utf8'))
    best=json.loads((folder/'BestSettings.json').read_text(encoding='utf8'))
    winner=best['winner'];comp=final['compatibility']
    available=set(comp['available']) & TARGETS
    qualified={k for k in available if final['series'].get(k,{}).get('method') in ('lstm','statistical')}
    if not final.get('diagnostic_pass') or not final.get('downturn') or not qualified:return None
    if winner!=final['winner']:raise ValueError('Final test does not match the frozen settings')
    settings=TrainingSettings(**winner['settings']);epochs=winner['epochs'];optional=list(winner['configuration']['optional'])
    if type(epochs) is not int or not 100<=epochs<=2000 or settings.min_epochs<100 or winner.get('training',{}).get('epochs_completed',0)<settings.min_epochs or not set(optional)<=OPTIONAL or not settings.bias:raise ValueError('Invalid winning settings')
    return {'epochs':epochs,**asdict(settings),'optional':optional}


def apply_if_unchanged(repo, before, settings):
    # Prevent a search from silently overwriting edits made during its run.
    with repo.engine.begin() as c:
        row=c.execute(select(automation_settings.c.payload).where(automation_settings.c.key==KEY).with_for_update()).first()
        if (row[0] if row else {})!=before:return False
        if row:c.execute(update(automation_settings).where(automation_settings.c.key==KEY).values(payload=settings))
        else:c.execute(insert(automation_settings).values(key=KEY,payload=settings))
    return True


def main(run_id, workers, threads):
    if not re.fullmatch(r'admin_[0-9a-f]{32}',run_id):raise ValueError('Invalid run ID')
    tuning=ROOT/'runtime'/'tuning';tuning.mkdir(parents=True,exist_ok=True)
    folder=tuning/run_id;status=tuning/'admin-status.json'
    repo=None
    try:
        with FileLock(str(ROOT/'runtime'/'model-pipeline.lock'),timeout=0):
            repo=Repository.connect(database_url());before=automation.load(repo,KEY)
            save_status(status,run=run_id,state='running',message='Searching configurations')
            from .gap_engine import observed_maps,tune_gap_settings
            from . import gap_policy
            print('Gap Engine: searching settings on verified short gaps',flush=True)
            _,rows=repo.snapshot();gap_before=automation.load(repo,'gap_training_settings')
            gap_choices,gap_report=tune_gap_settings(observed_maps(rows),gap_policy.load(repo),lambda msg:print(msg,flush=True))
            (tuning/(run_id+'-GapSettings.json')).write_text(json.dumps(gap_report,indent=2),encoding='utf8')
            if gap_choices and automation.load(repo,'gap_training_settings')==gap_before:automation.save(repo,'gap_training_settings',gap_before|gap_choices)
            print(f'Gap Engine: {len(gap_choices)} qualified settings; unqualified or absent shapes keep prior settings',flush=True)
            from TuneMarketMirror import main as search
            code=search(['--run-id',run_id,'--workers',str(workers),'--threads-per-worker',str(threads),'--screen-epochs','100','--epochs','300','--finalists','3'])
            if code:raise RuntimeError(f'Search returned {code}')
            (folder/'GapSettings.json').write_text(json.dumps(gap_report,indent=2),encoding='utf8')
            proposed=qualified_settings(folder)
            if proposed is None:state='not qualified';message='Independent checks did not qualify a predictive output. Existing predictive settings preserved.'
            elif not apply_if_unchanged(repo,before,proposed):state='not applied';message='Settings were edited during the search. Existing settings preserved.'
            else:state='applied';message='Qualified settings saved. No model was deployed. Train and test a new candidate before deployment.'
            save_status(status,run=run_id,state=state,message=message,settings=proposed);print(message,flush=True)
    except Exception as exc:
        save_status(status,run=run_id,state='failed',message=f'{type(exc).__name__}: {exc}');raise
    finally:
        if repo:repo.engine.dispose()


def progress_from_log(text):
    # Progress is measured in completed experiments; final testing is a separate stage.
    counts=re.findall(r'\[(\d+)/(\d+)\] (screen|finalist)-',text)
    screen=next(((int(n),int(t)) for n,t,p in reversed(counts) if p=='screen'),(0,0))
    final=next(((int(n),int(t)) for n,t,p in reversed(counts) if p=='finalist'),(0,0))
    if 'Validation winner frozen.' in text:return 95,'Independent final testing'
    if final[1]:return 70+int(25*final[0]/final[1]),f'Finalists: {final[0]}/{final[1]}'
    if screen[1]:return int(70*screen[0]/screen[1]),f'Screening: {screen[0]}/{screen[1]}'
    return 0,'Preparing verified data and experiment plan'

if __name__=='__main__':
    import multiprocessing
    multiprocessing.freeze_support()
    main(sys.argv[1],int(sys.argv[2]),int(sys.argv[3]))
