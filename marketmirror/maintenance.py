# /marketmirror/maintenance.py
from pathlib import Path
import os, subprocess, shutil
from datetime import datetime,timezone
from .config import ROOT
from .providers import adapters,validate

from .backup_tools import backup

def refresh(repo,providers=None,backup_fn=backup,progress=None):
    for adapter in providers if providers is not None else adapters():
        try:
            if progress is not None: progress(f"Checking {adapter.key}")
            raw=adapter.download(); rows=adapter.parse(raw); validate(rows,adapter.key,allow_gaps=True); record=adapter.record(raw)
            if progress is not None:
                import pandas as pd
                for region in sorted({r["region"] for r in rows}):
                    dates={r["month"] for r in rows if r["region"]==region}
                    missing=sorted(set(pd.period_range(min(dates),max(dates),freq="M").astype(str))-dates)
                    if missing:progress(f"Coverage {adapter.key} ({region}): {len(missing)} missing months — "+", ".join(missing))
            archive=ROOT/'runtime'/'raw'; archive.mkdir(parents=True,exist_ok=True); (archive/(record['sha256']+'.bin')).write_bytes(raw)
            sources,old=repo.snapshot(); previous=[r for r in old if r['source']==adapter.key]
            current={(r['region'],r['month']):r['value'] for r in rows}
            missing=[(r['region'],r['month']) for r in previous if (r['region'],r['month']) not in current]
            if missing:
                # Retain individually verified observations; source hash describes the latest raw file, not the merged series.
                if progress is not None:progress(f"PRESERVED {adapter.key}: {len(missing)} previously verified observations omitted by provider")
                rows=rows+[{'source':adapter.key,'region':r['region'],'month':r['month'],'value':r['value']} for r in previous if (r['region'],r['month']) not in current]
            revisions=sum(current[(r['region'],r['month'])]!=r['value'] for r in previous if (r['region'],r['month']) in current)
            if any(s['key']==adapter.key and s['sha256']==record['sha256'] for s in sources):
                repo.event('unchanged',adapter.key)
                if progress is not None: progress(f'UNCHANGED {adapter.key}')
                continue
            if revisions:
                suspicious=[r for r in previous if (r['region'],r['month']) in current and abs(current[(r['region'],r['month'])]-r['value'])>max(abs(r['value'])*.5, .1 if adapter.key=='stock' else 0)]
                if suspicious:
                    repo.event('review',f'{adapter.key}: {len(suspicious)} unusually large revisions; retained verified data pending review')
                    if progress is not None:progress(f'REVIEW {adapter.key}: {len(suspicious)} unusually large revisions; retained verified data')
                    continue
            backup_fn(); repo.replace(record,rows); repo.event('loaded',adapter.key)
            if progress is not None: progress(f'LOADED {adapter.key}: {len(rows)} observations')
        except Exception as exc:
            detail=str(exc).replace('\r',' ').replace('\n',' ')[:300] or 'No additional details'
            repo.event('failed',f'{adapter.key}: {type(exc).__name__}: {detail}; retained verified data')
            if progress is not None: progress(f'FAILED {adapter.key}: {type(exc).__name__}: {str(exc)[:250]}; retained verified data')
