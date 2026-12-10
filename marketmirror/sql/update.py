# /marketmirror/sql/update.py
from sqlalchemy import update,bindparam
from .schema import sources, models

def update_source(): return update(sources).where(sources.c.key==bindparam('source_key')).values(url=bindparam('new_url'),retrieved_at=bindparam('new_date'),sha256=bindparam('new_sha'))
def set_model_state(): return update(models).where(models.c.id==bindparam('version')).values(state=bindparam('new_state'))

def set_model_metadata(): return update(models).where(models.c.id==bindparam('version')).values(metadata_json=bindparam('new_metadata'))
