# /marketmirror/sql/delete.py
from sqlalchemy import delete,bindparam
from .schema import observations,events,models,forecasts,series_forecasts,forecast_evaluations

def delete_source_observations(): return delete(observations).where(observations.c.source==bindparam('source_key'))
def purge_events(): return delete(events).where(events.c.created_at<bindparam('cutoff'))

def delete_model_forecasts(): return delete(forecasts).where(forecasts.c.model_id==bindparam("version"))
def delete_rejected_model(): return delete(models).where(models.c.id==bindparam("version"),models.c.state=="rejected")


def delete_unapproved_model(): return delete(models).where(models.c.id==bindparam("version"),models.c.state.in_(("candidate","rejected")))

def delete_series_forecasts():return delete(series_forecasts).where(series_forecasts.c.model_id==bindparam('version'))
def delete_forecast_evaluations():return delete(forecast_evaluations).where(forecast_evaluations.c.model_id==bindparam('version'))
