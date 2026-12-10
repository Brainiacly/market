# /marketmirror/worker.py
"""Background maintenance only after the website is healthy and the grace period passes."""
import time
import os
from pathlib import Path
from urllib.request import urlopen
from urllib.error import URLError
from .config import database_url, ROOT
from .repository import Repository
from .pipeline import cycle, select_features
from .training_settings import TrainingSettings
from . import automation
from filelock import Timeout, FileLock


def website_ready():
    try:
        with urlopen('http://127.0.0.1:8000/api/health', timeout=3) as response:
            return response.status == 200
    except (URLError, OSError):
        return False


def training_options():
    epochs = int(os.getenv('MM_TRAIN_EPOCHS', '2000'))
    if not 1 <= epochs <= 2000:
        raise ValueError('MM_TRAIN_EPOCHS must be 1–2000')
    fields = {key: os.environ['MM_TRAIN_'+key.upper()] for key in ('learning_rate','hidden','layers','lookback','bias','bias_init','patience','min_epochs','checkpoint_recent','checkpoint_best','recovery_attempts','recovery_factor','automatic','output_head') if 'MM_TRAIN_'+key.upper() in os.environ}
    settings = TrainingSettings.from_form(fields, epochs)
    optional = tuple(filter(None, os.getenv('MM_TRAIN_FEATURES', '').split(',')))
    select_features(optional)
    return epochs, settings, optional


def tick(repo, ready_at, progress):
    settings = automation.policy(repo)
    state = automation.load(repo, 'state')
    due = automation.due_at(settings, state, ready_at)
    if due is None or automation.utcnow() < due:
        return False
    epochs, tuning, optional = training_options() if settings['train'] else (40, None, ())
    saved=automation.load(repo,'manual_training') if settings['train'] else {}
    if saved:
        from dataclasses import asdict
        epochs=int(saved.get('epochs',epochs));optional=tuple(saved.get('optional',optional))
        tuning=TrainingSettings(**{**asdict(tuning),**{k:saved[k] for k in asdict(tuning) if k in saved}})
    features = select_features(optional)
    five=True
    if five:
        from .five_series import TARGETS
        features=TARGETS+tuple(optional)
    before = automation.fingerprint(repo, features)
    cycle(repo, action='refresh', progress=progress)
    after = automation.fingerprint(repo, features)
    # Persist the prior fingerprint before training so failed training is not lost.
    prior = state.get('fingerprint', before) if state.get('features') == list(features) else before
    state = dict(state, checked_at=automation.utcnow().isoformat(), fingerprint=prior, features=list(features))
    automation.save(repo, 'state', state)
    if settings['train'] and after != prior:
        # Re-read administrator policy in case it was disabled during download.
        current = automation.policy(repo)
        if current['download'] and current['train']:
            if five:
                from .five_series import train_candidate
                (ROOT/'runtime').mkdir(parents=True,exist_ok=True)
                with FileLock(str(ROOT/'runtime'/'model-pipeline.lock'),timeout=0):
                    progress('Pipeline started: train; '+automation.utcnow().isoformat())
                    result=train_candidate(repo,epochs,optional,tuning,progress=progress)
                    progress('Pipeline finished: '+('candidate saved' if result else 'no new candidate'))
            else:result = cycle(repo, action='train', epochs=epochs, progress=progress, optional=optional, settings=tuning, managed=True)
            if result:
                state['trained_at'] = automation.utcnow().isoformat()
    else:
        progress('Scheduled training skipped: disabled or verified training observations unchanged.')
    state['fingerprint'] = after
    automation.save(repo, 'state', state)
    return True


def run():
    # Start.py may launch this process before Uvicorn. Never begin maintenance then.
    while not website_ready():
        time.sleep(15)
    ready_at = automation.utcnow()
    repo = Repository.connect(database_url()); repo.initialize()
    log = ROOT/'runtime'/'quality'/'pipeline.log'; log.parent.mkdir(parents=True,exist_ok=True)
    def progress(message):
        line = f'{automation.utcnow().isoformat()} {message}'
        # Automatic maintenance logs stay separate from the startup test console.
        with log.open('a',encoding='utf-8') as f:
            f.write(line+'\n')
    try:
        while True:
            try:
                if website_ready():
                    tick(repo, ready_at, progress)
            except Timeout:
                progress('Pipeline already running; retry later')
            except Exception as exc:
                progress(f'Pipeline incomplete: {type(exc).__name__}: {exc}')
                repo.event('failed','Training or refresh incomplete; see pipeline log')
            time.sleep(60)
    finally:
        repo.engine.dispose()


if __name__=='__main__':
    run()
