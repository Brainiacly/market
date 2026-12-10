# /marketmirror/training_sessions.py
"""Selected training lineage, checkpoint inventory and explicitly confirmed cleanup."""
import re
import json
import shutil
from pathlib import Path
from . import automation
from .checkpoints import CheckpointStore
from .sql import read, delete
from filelock import FileLock

KEY = 'selected_training'

def selected(repo):
    return automation.load(repo, KEY)

def select(repo, run, session=None, fallback=None):
    value={'run':run, 'session':session or run}
    if fallback:value['fallback']=fallback
    automation.save(repo, KEY, value)

def grouped(root, repo):
    records = repo.rows(read.model_rows())
    owners = {m['metadata_json'].get('checkpoint_run',m['id']):m for m in records}
    result = {}
    for cp in CheckpointStore.inventory(root):
        run=cp['run']; model=owners.get(run)
        row=result.setdefault(run, {'run':run,'model':model,'checkpoints':[], 'session':(model or {}).get('metadata_json',{}).get('training_session',run)})
        row['checkpoints'].append(cp)
    for model in records:
        run=model['metadata_json'].get('checkpoint_run',model['id'])
        result.setdefault(run, {'run':run,'model':model,'checkpoints':[], 'session':model['metadata_json'].get('training_session',run)})
    # Include interrupted attempts even when they failed before their first epoch.
    folder=Path(root)/'runtime'
    for path in (folder/'checkpoints').glob('*'):
        if path.is_dir() and not path.is_symlink() and re.fullmatch(r'[0-9a-f]{32}',path.name):
            row=result.setdefault(path.name,{'run':path.name,'model':None,'checkpoints':[],'session':path.name})
            marker=path/'session.json'
            if marker.is_file():
                try:
                    data=json.loads(marker.read_text(encoding='utf-8'));row['session']=data['session']
                except (OSError,ValueError,KeyError,TypeError):pass
    for path in (folder/'models').glob('*'):
        match=re.fullmatch(r'([0-9a-f]{32})(?:\.pt|\.json|-training\.json)',path.name)
        if match:
            run=match[1];result.setdefault(run,{'run':run,'model':None,'checkpoints':[],'session':run})
    for row in result.values():
        row['checkpoints'].sort(key=lambda cp:cp['epoch'])
    return list(result.values())

def best_checkpoint(row):
    return min(row['checkpoints'],key=lambda cp:(cp['score'],cp['epoch']))

def choose(root, repo):
    current=selected(repo)
    rows=grouped(root,repo)
    if current.get('run'):
        row=next((r for r in rows if r['run']==current['run'] and r['checkpoints']),None)
        if row is None and current.get('fallback'):
            row=next((r for r in rows if r['run']==current['fallback'] and r['checkpoints']),None)
        if row is None: raise ValueError('Selected training run has no retained checkpoint. Select another run or explicitly start a new model.')
        return row
    return next((r for r in rows if r['checkpoints']),None)

def cleanup(root,repo,ids,purge=False):
    """Delete only exact known unapproved candidate/rejected runs; protect selected and rollback models."""
    folder=Path(root)/'runtime';folder.mkdir(parents=True,exist_ok=True)
    with FileLock(str(folder/'model-pipeline.lock'),timeout=0):
        rows=grouped(root,repo);selection=selected(repo);protected={selection.get('run'),selection.get('fallback')}
        allowed={r['run']:r for r in rows if re.fullmatch(r'[0-9a-f]{32}',r['run']) and r['run'] not in protected and (r['model'] is None or r['model']['state'] in ('candidate','rejected'))}
        targets=list(allowed) if purge else list(dict.fromkeys(ids))
        if any(run not in allowed for run in targets):raise ValueError('Selection includes an active, rollback, selected or unknown run. Choose another training model before deleting its run.')
        # Database removal commits before unlinking; any failure leaves files visible as an orphan for retry.
        with repo.engine.begin() as c:
            records={r['id']:r for r in c.execute(read.model_rows().with_for_update()).mappings()}
            for run in targets:
                model=allowed[run]['model']
                if model:
                    version=model['id'];record=records.get(version)
                    if record is None or record['state'] not in ('candidate','rejected'):raise ValueError('Model changed during cleanup')
                    c.execute(delete.delete_model_forecasts(),{'version':version})
                    c.execute(delete.delete_unapproved_model(),{'version':version})
        for run in targets:
            path=folder/'checkpoints'/run
            if path.is_dir():shutil.rmtree(path)
            model=allowed[run]['model'];version=model['id'] if model else run
            if re.fullmatch(r'[0-9a-f]{32}',version):
                for suffix in ('.pt','.json','-training.json'):(folder/'models'/(version+suffix)).unlink(missing_ok=True)
        return len(targets)
