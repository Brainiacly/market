# /marketmirror/sql/schema.py
from sqlalchemy import MetaData, Table, Column, String, Double, DateTime, Integer, Text, ForeignKey, JSON, CheckConstraint, UniqueConstraint

metadata = MetaData()
sources = Table('sources',metadata,Column('key',String(40),primary_key=True),Column('url',String(1024),nullable=False),Column('retrieved_at',DateTime,nullable=False),Column('sha256',String(64),nullable=False))
observations = Table('observations',metadata,Column('source',String(40),ForeignKey('sources.key'),primary_key=True),Column('region',String(100),primary_key=True),Column('month',String(7),primary_key=True),Column('value',Double,nullable=False))
models = Table('models',metadata,Column('id',String(64),primary_key=True),Column('state',String(20),nullable=False),Column('metadata_json',JSON,nullable=False),Column('artifact',String(255),nullable=False))
forecasts = Table('forecasts',metadata,Column('model_id',String(64),ForeignKey('models.id'),primary_key=True),Column('region',String(100),primary_key=True),Column('month',String(7),primary_key=True),Column('home',Double,nullable=False),Column('rent',Double,nullable=False),Column('stock',Double,nullable=False))
surveys = Table('surveys',metadata,Column('id',Integer,primary_key=True,autoincrement=True),Column('answer',String(10),nullable=False),Column('created_at',DateTime,nullable=False),CheckConstraint("answer IN ('yes','no','partly')",name='valid_answer'))
events = Table('events',metadata,Column('id',Integer,primary_key=True,autoincrement=True),Column('created_at',DateTime,nullable=False),Column('status',String(20),nullable=False),Column('message',Text,nullable=False))

# Explicit transactional engine and consistent encoding for both installed schemas.
for table in metadata.tables.values():
    table.dialect_options['mysql']['engine'] = 'InnoDB'
    table.dialect_options['mysql']['charset'] = 'utf8mb4'
    table.dialect_options['mysql']['collate'] = 'utf8mb4_0900_ai_ci'

# Non-destructive additions for administrator authentication and sessions.
admins = Table('admins', metadata, Column('username', String(64), primary_key=True), Column('password_hash', String(255), nullable=False), Column('failures', Integer, nullable=False, default=0), Column('locked_until', DateTime), Column('created_at', DateTime, nullable=False))
admin_sessions = Table('admin_sessions', metadata, Column('token_hash', String(64), primary_key=True), Column('username', String(64), ForeignKey('admins.username', ondelete='CASCADE'), nullable=False), Column('expires_at', DateTime, nullable=False), Column('csrf', String(64), nullable=False))
for table in (admins, admin_sessions):
    table.dialect_options['mysql']['engine']='InnoDB'
    table.dialect_options['mysql']['charset']='utf8mb4'
    table.dialect_options['mysql']['collate']='utf8mb4_0900_ai_ci'

# Durable administrator-controlled scheduler settings and last run state.
automation_settings = Table('automation_settings', metadata, Column('key', String(40), primary_key=True), Column('payload', JSON, nullable=False))
automation_settings.dialect_options['mysql']['engine']='InnoDB'
automation_settings.dialect_options['mysql']['charset']='utf8mb4'
automation_settings.dialect_options['mysql']['collate']='utf8mb4_0900_ai_ci'

# Operational records for the prototype update. Existing table contracts remain intact.
notifications = Table('notifications', metadata, Column('id',Integer,primary_key=True), Column('created_at',DateTime,nullable=False), Column('category',String(40),nullable=False), Column('message',Text,nullable=False), Column('email_status',String(20),nullable=False), Column('acknowledged',DateTime))
observation_revisions = Table('observation_revisions',metadata,Column('id',Integer,primary_key=True),Column('source',String(40),nullable=False),Column('region',String(100),nullable=False),Column('month',String(7),nullable=False),Column('old_value',Double,nullable=False),Column('new_value',Double,nullable=False),Column('recorded_at',DateTime,nullable=False))
expense_rates = Table('expense_rates',metadata,Column('market',String(100),primary_key=True),Column('item',String(40),primary_key=True),Column('year',Integer,primary_key=True),Column('value',Double,nullable=False),Column('unit',String(40),nullable=False),Column('source_url',String(1024),nullable=False))
for table in metadata.tables.values():
    table.dialect_options['mysql']['engine']='InnoDB'
    table.dialect_options['mysql']['charset']='utf8mb4'
    table.dialect_options['mysql']['collate']='utf8mb4_0900_ai_ci'

# Append-only series-specific candidate forecasts; never store user comparisons.
series_forecasts=Table('series_forecasts',metadata,Column('model_id',String(64),ForeignKey('models.id'),primary_key=True),Column('series',String(40),primary_key=True),Column('region',String(100),primary_key=True),Column('month',String(7),primary_key=True),Column('generated_at',DateTime,nullable=False),Column('as_of',String(7),nullable=False),Column('method',String(20),primary_key=True),Column('value',Double,nullable=False),Column('low',Double,nullable=False),Column('high',Double,nullable=False))
for table in (series_forecasts,):
    table.dialect_options['mysql']['engine']='InnoDB';table.dialect_options['mysql']['charset']='utf8mb4';table.dialect_options['mysql']['collate']='utf8mb4_0900_ai_ci'

forecast_evaluations=Table('forecast_evaluations',metadata,Column('id',Integer,primary_key=True),Column('model_id',String(64),ForeignKey('models.id'),nullable=False),Column('series',String(40),nullable=False),Column('month',String(7),nullable=False),Column('method',String(20),nullable=False),Column('forecast',Double,nullable=False),Column('actual',Double,nullable=False),Column('error',Double,nullable=False),Column('observed_at',DateTime,nullable=False),UniqueConstraint('model_id','series','month','method','actual',name='uq_forecast_actual'))
forecast_evaluations.dialect_options['mysql']['engine']='InnoDB';forecast_evaluations.dialect_options['mysql']['charset']='utf8mb4';forecast_evaluations.dialect_options['mysql']['collate']='utf8mb4_0900_ai_ci'
