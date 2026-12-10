# /marketmirror/pipeline_cli.py
"""Administrator-triggered data/training process."""
import json
import os
import sys
from pathlib import Path
from .config import database_url
from .repository import Repository
from .pipeline import cycle
from .training_settings import TrainingSettings


def main():
    repo=Repository.connect(database_url());repo.initialize()
    try:
        if sys.argv[1]=='retry-source':
            from .config import ROOT
            from .providers import adapters
            from .maintenance import refresh
            from .prepared_market import prepare
            from filelock import FileLock
            from datetime import datetime,timezone
            (ROOT/'runtime').mkdir(parents=True,exist_ok=True);selected=[a for a in adapters() if a.key==sys.argv[2]]
            if len(selected)!=1:raise ValueError('Unknown market source')
            with FileLock(str(ROOT/'runtime'/'model-pipeline.lock'),timeout=0):
                print('Pipeline started: refresh; '+datetime.now(timezone.utc).isoformat(),flush=True)
                refresh(repo,selected,progress=lambda s:print(s,flush=True))
                prepare(repo,automatic_gaps=True,progress=lambda s:print(s,flush=True))
                print('Pipeline finished: source retry',flush=True)
            return
        if sys.argv[1] in ('gap-train','gap-reset','gap-rebuild','predict-resume'):
            from .config import ROOT
            from filelock import FileLock
            from datetime import datetime,timezone
            from .prepared_market import prepare
            from .five_series import resume_candidate
            (ROOT/'runtime').mkdir(parents=True,exist_ok=True)
            with FileLock(str(ROOT/'runtime'/'model-pipeline.lock'),timeout=0):
                action=sys.argv[1];progress=lambda s:print(s,flush=True)
                progress('Pipeline started: '+('train' if action=='predict-resume' else 'refresh')+'; '+datetime.now(timezone.utc).isoformat())
                try:
                    if action=='predict-resume':
                        marker=os.getenv('MM_TRAIN_STOP_FILE','')
                        resume_candidate(repo,sys.argv[3],int(sys.argv[2]),progress=progress,stop_requested=Path(marker).exists if marker else None)
                    else:
                        marker=os.getenv('MM_TRAIN_STOP_FILE','')
                        prepare(repo,train_gaps=action!='gap-rebuild',approve_gaps=True,epochs=int(sys.argv[2]),progress=progress,reset_gaps=action=='gap-reset',stop_requested=Path(marker).exists if marker else None)
                    progress('Pipeline finished: '+action)
                except Exception as exc:
                    progress(f'Pipeline failed: {type(exc).__name__}: {exc}');raise
            return
        if sys.argv[1] in ('train-five','train','new','auto-new','all','all-new'):
            from .five_series import train_candidate
            from .config import ROOT
            from filelock import FileLock
            root=ROOT/'runtime';root.mkdir(parents=True,exist_ok=True)
            optional=sys.argv[3].split(',') if len(sys.argv)>3 and sys.argv[3] else []
            settings=TrainingSettings(**json.loads(sys.argv[4])) if len(sys.argv)>4 else TrainingSettings()
            marker=os.getenv('MM_TRAIN_STOP_FILE','')
            if sys.argv[1] in ('all','all-new'):cycle(repo,action='refresh',progress=lambda s:print(s,flush=True))
            with FileLock(str(root/'model-pipeline.lock'),timeout=0):
                from datetime import datetime,timezone
                print('Pipeline started: train; '+datetime.now(timezone.utc).isoformat(),flush=True)
                train_candidate(repo,int(sys.argv[2]),optional,settings,progress=lambda s:print(s,flush=True),stop_requested=Path(marker).exists if marker else None)
                print('Pipeline finished: candidate saved',flush=True)
            return
        if sys.argv[1]=='test':
            from .pipeline import test_candidate
            from .config import ROOT
            from filelock import FileLock
            with FileLock(str(ROOT/'runtime'/'model-pipeline.lock'),timeout=0):
                from datetime import datetime,timezone
                print('Pipeline started: test; '+datetime.now(timezone.utc).isoformat(),flush=True)
                print('Model testing started: '+sys.argv[2],flush=True)
                try:
                    result=test_candidate(repo,sys.argv[2],progress=lambda s:print(s,flush=True))
                    if result.get("protocol")=="five-v1":print("Model tests complete: "+("All model tests passed" if result.get("eligible") else result.get("reason","Not eligible")),flush=True)
                    print('Pipeline finished: model tested',flush=True)
                except Exception as exc:
                    print(f'Model testing failed: {type(exc).__name__}: {exc}',flush=True);raise
            return
        options={'optional':sys.argv[3].split(',')} if len(sys.argv)>3 and sys.argv[3] else {}
        if len(sys.argv)>4: options["settings"]=TrainingSettings(**json.loads(sys.argv[4]))
        if len(sys.argv)>5: options["resume"]=tuple(json.loads(sys.argv[5]))
        action=sys.argv[1]
        # Unique marker belongs to this manual run only. No subprocess is forcibly killed.
        stop_file=os.getenv('MM_TRAIN_STOP_FILE','')
        if stop_file and action in ('train','all','new','all-new','auto-new'):
            marker=Path(stop_file)
            options['stop_requested']=marker.exists
        if action in ('train','all','new','all-new','auto-new') and len(sys.argv)>4:
            options.update(managed=True,new=action in ('new','all-new','auto-new'))
            if action=='auto-new':options['auto_search']=True
        cycle(repo,{'new':'train','all-new':'all','auto-new':'train'}.get(action,action),int(sys.argv[2]),force=True,progress=lambda s:print(s,flush=True),**options)
    finally:
        stop_file=os.getenv('MM_TRAIN_STOP_FILE','')
        if stop_file:
            try:Path(stop_file).unlink(missing_ok=True)
            except OSError:pass
        repo.engine.dispose()

if __name__=='__main__':main()
