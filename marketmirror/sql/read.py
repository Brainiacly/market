# /marketmirror/sql/read.py
from sqlalchemy import select, bindparam, func
from .schema import sources, observations, events, models, forecasts, surveys

def source_rows(): return select(sources).order_by(sources.c.key)
def all_observations(): return select(observations).order_by(observations.c.month)
def series(): return select(observations.c.month,observations.c.value).where(observations.c.source==bindparam('key'),observations.c.region==bindparam('region')).order_by(observations.c.month)
def recent_events(): return select(events).order_by(events.c.id.desc()).limit(30)
def model_rows(): return select(models)
def forecast_rows(): return select(forecasts).where(forecasts.c.model_id==bindparam('version'),forecasts.c.region==bindparam('city')).order_by(forecasts.c.month)
def survey_count(): return select(func.count()).select_from(surveys)

def integrity_checks():
    """Fixed trusted table identifiers; no user-supplied SQL."""
    from sqlalchemy import text
    from .schema import metadata
    return text('CHECK TABLE ' + ', '.join('`' + t.name + '`' for t in metadata.sorted_tables))

def foreign_key_checks():
    from sqlalchemy import text
    return text('SELECT @@foreign_key_checks AS enabled')
