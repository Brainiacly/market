# /marketmirror/automation.py
"""Persistent administrator policy and scheduler state, separate from training artifacts."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
from sqlalchemy import select, insert, update
from .sql.schema import automation_settings
from .sql import read

DEFAULTS = {'download': True, 'train': True, 'month_day': 20, 'refresh_hour': 0, 'test_weekday': 6, 'test_hour': 0}
STARTUP_DELAY = timedelta(minutes=15)


def utcnow():
    return datetime.now(timezone.utc)


def load(repo, key):
    with repo.engine.connect() as connection:
        return connection.execute(select(automation_settings.c.payload).where(automation_settings.c.key == key)).scalar_one_or_none() or {}


def save(repo, key, payload):
    with repo.engine.begin() as connection:
        found = connection.execute(select(automation_settings.c.key).where(automation_settings.c.key == key).with_for_update()).scalar_one_or_none()
        if found is None:
            connection.execute(insert(automation_settings).values(key=key, payload=payload))
        else:
            connection.execute(update(automation_settings).where(automation_settings.c.key == key).values(payload=payload))


def policy(repo):
    saved=load(repo,'policy')
    return DEFAULTS | {k:v for k,v in saved.items() if k in DEFAULTS}


def save_policy(repo, data):
    value={'download':data.get('download')=='1','train':data.get('train')=='1'}
    for key,lo,hi in [('month_day',1,28),('refresh_hour',0,23),('test_weekday',0,6),('test_hour',0,23)]:
        try:n=int(data.get(key,DEFAULTS[key]))
        except (TypeError,ValueError):raise ValueError('Invalid maintenance schedule') from None
        if not lo<=n<=hi:raise ValueError(f'{key} must be {lo}–{hi}')
        value[key]=n
    save(repo,'policy',value);return value


def due_at(settings,state,ready_at):
    if not settings['download']:return None
    current=utcnow(); slot=current.replace(day=settings['month_day'],hour=settings['refresh_hour'],minute=0,second=0,microsecond=0)
    checked=datetime.fromisoformat(state['checked_at']) if state.get('checked_at') else None
    if checked and checked>=slot:
        slot=slot.replace(year=slot.year+(slot.month==12),month=slot.month%12+1)
    return max(slot,ready_at+STARTUP_DELAY)


def weekly_slot(settings,current):
    slot=(current-timedelta(days=(current.weekday()-settings['test_weekday'])%7)).replace(hour=settings['test_hour'],minute=0,second=0,microsecond=0)
    return slot if current>=slot else slot-timedelta(days=7)

def fingerprint(repo, features):
    # Hash actual verified selected observations, not provider download timestamps.
    # A provider may change its raw file without changing any training observations.
    _, rows = repo.snapshot()
    selected = sorted((r['source'], r['region'], r['month'], r['value']) for r in rows
                      if r['source'] in features and r['region'] == ('San Diego, CA' if r['source'] in ('home', 'home_lower', 'home_upper', 'rent') else 'US'))
    return hashlib.sha256(json.dumps(selected, separators=(',', ':')).encode()).hexdigest()
