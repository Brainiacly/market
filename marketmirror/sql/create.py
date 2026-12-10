# /marketmirror/sql/create.py
from sqlalchemy import insert
from .schema import sources, observations, surveys, events, models, forecasts

def add_source(): return insert(sources)
def add_observations(): return insert(observations)
def add_survey(): return insert(surveys)
def add_event(): return insert(events)
def add_model(): return insert(models)
def add_forecasts(): return insert(forecasts)
