# /marketmirror/model_reset.py
"""Archive only model-related records and files, never market data or credentials."""
import argparse, json, shutil, uuid, os
from datetime import datetime, timezone
from pathlib import Path
from sqlalchemy import select, delete, update
from filelock import FileLock
from .config import ROOT, database_url
from .repository import Repository
from .sql import schema
from . import automation

TABLES=(schema.forecast_evaluations,schema.series_forecasts,schema.forecasts,schema.models)
SETTINGS=('selected_training','state','manual_training','prepared_market_active')

def archive_rows(c,folder,ids=None):
    folder.mkdir(parents=True,exist_ok=False)
    data={}
    for t in TABLES:
        query=select(t)
        if ids is not None:query=query.where((t.c.id if t is schema.models else t.c.model_id).in_(ids))
        data[t.name]=[dict(r) for r in c.execute(query).mappings()]
    if ids is None:
        data['automation_settings']=[dict(r) for r in c.execute(select(schema.automation_settings).where(schema.automation_settings.c.key.in_((*SETTINGS,'policy')))).mappings()]
    p=folder/'records.json'
    with p.open('w',encoding='utf8') as f:json.dump(data,f,default=str,indent=2,allow_nan=False);f.flush();os.fsync(f.fileno())
    return data

def reset(repo,root=ROOT,apply=False):
    root=Path(root);runtime=root/'runtime';runtime.mkdir(parents=True,exist_ok=True)
    with FileLock(str(runtime/'model-pipeline.lock'),timeout=0):
        counts={t.name:len(repo.rows(select(t))) for t in TABLES}
        if not apply:return counts,None
        folder=runtime/'model-archive'/('reset-'+datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8])
        with repo.engine.begin() as c:
            archive_rows(c,folder)
            # Copy and verify recovery material before changing the database. No .env or raw data.
            for name in ('models','checkpoints'):
                src=runtime/name
                if src.exists():
                    if src.is_symlink():raise ValueError('Refusing linked model directory')
                    shutil.copytree(src,folder/name)
                    import hashlib
                    for p in src.rglob('*'):
                        if p.is_file() and hashlib.sha256(p.read_bytes()).digest()!=hashlib.sha256((folder/name/p.relative_to(src)).read_bytes()).digest():raise IOError('Archive verification failed')
            for name in ('manual-pipeline.log','pipeline.log'):
                p=runtime/'quality'/name
                if p.is_file():shutil.copy2(p,folder/name)
            for t in TABLES:c.execute(delete(t))
            c.execute(delete(schema.automation_settings).where(schema.automation_settings.c.key.in_(SETTINGS)))
            policy=automation.DEFAULTS.copy()
            existing=c.execute(select(schema.automation_settings.c.payload).where(schema.automation_settings.c.key=='policy')).scalar_one_or_none()
            policy.update(existing or {});policy['train']=False
            if existing is None:c.execute(schema.automation_settings.insert().values(key='policy',payload=policy))
            else:c.execute(update(schema.automation_settings).where(schema.automation_settings.c.key=='policy').values(payload=policy))
        # Move rather than erase original model directories after successful DB commit.
        for name in ('models','checkpoints'):
            src=runtime/name
            if src.exists():src.rename(folder/(name+'-original'))
        for name in ('manual-pipeline.log','pipeline.log'):
            p=runtime/'quality'/name
            if p.is_file():p.rename(folder/(name+'.original'))
        return counts,folder

def main():
    p=argparse.ArgumentParser();p.add_argument('--apply',action='store_true');args=p.parse_args();repo=Repository.connect(database_url())
    try:
        counts,folder=reset(repo,apply=args.apply);print('Model records: '+str(counts))
        print('Archive: '+str(folder) if folder else 'Preview only. No records removed.')
    finally:repo.engine.dispose()
if __name__=='__main__':main()
