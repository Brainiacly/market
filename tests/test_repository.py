# /tests/test_repository.py
"""Repository unit contracts. No SQLite and no production database writes."""
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch
import pytest
from sqlalchemy.exc import OperationalError, IntegrityError
from marketmirror.repository import Repository, now
from marketmirror.sql import schema, read

@pytest.fixture
def db():
    engine = MagicMock()
    connection = engine.begin.return_value.__enter__.return_value
    engine.connect.return_value.__enter__.return_value = connection
    return Repository(engine), connection

def statement_table(call):
    return call.args[0].table.name

def test_connect_initialize_and_read(db):
    repo, c = db
    with patch('marketmirror.repository.create_engine', return_value=repo.engine) as factory:
        assert Repository.connect('mysql+pymysql://test').engine is repo.engine
        factory.assert_called_once_with('mysql+pymysql://test', pool_pre_ping=True, pool_recycle=1800)
    with patch.object(schema.metadata, 'create_all') as create_all:
        repo.initialize()
        create_all.assert_called_once_with(repo.engine)
    statement = read.series()
    c.execute.return_value.mappings.return_value = [{'month':'2020-01','value':1}]
    assert repo.rows(statement, {'key':'home','region':'city'}) == [{'month':'2020-01','value':1}]
    c.execute.assert_called_once_with(statement, {'key':'home','region':'city'})
    assert repo.rows(statement) == [{'month':'2020-01','value':1}]
    c.execute.assert_called_with(statement, {})
    c.execute.side_effect = OperationalError('read', {}, Exception('connection lost'))
    with pytest.raises(OperationalError): repo.rows(statement)

def test_snapshot(db):
    repo,c=db
    a,b=MagicMock(),MagicMock()
    a.mappings.return_value=[{'key':'home'}]
    b.mappings.return_value=[{'source':'home','value':12}]
    c.execute.side_effect=[a,b]
    assert repo.snapshot()==([{'key':'home'}],[{'source':'home','value':12}])
    repo.engine.begin.assert_called_once()

@pytest.mark.parametrize('existing', [False, True])
def test_replace(db,existing):
    repo,c=db
    source=dict(key='home',url='https://example.com',retrieved_at=now(),sha256='a'*64)
    rows=[dict(source='home',region='city',month='2020-01',value=123.)]
    c.execute.return_value.mappings.return_value.all.return_value=[{'key':'other'}]+([{'key':'home'}] if existing else [])
    repo.replace(source,rows)
    calls=c.execute.call_args_list
    assert all(call.args[0].is_select for call in calls[-2:])  # Forecast evaluation lookup after observation insert.
    calls=calls[:-2]
    if existing:
        assert calls[1].args[0].is_select
        assert [statement_table(x) for x in calls[2:]]==['sources','observations','observations']
        assert calls[2].args[1]==dict(source_key='home',new_url=source['url'],new_date=source['retrieved_at'],new_sha=source['sha256'])
        assert calls[3].args[1]=={'source_key':'home'}
    else:
        assert [statement_table(x) for x in calls[1:]]==['sources','observations']
        assert calls[1].args[1]==source
    assert calls[-1].args[1]==rows

def test_write_failure_propagates_to_transaction_manager(db):
    repo,c=db
    failure=IntegrityError('insert',{},Exception('duplicate'))
    c.execute.return_value.mappings.return_value.all.return_value=[]
    c.execute.side_effect=[c.execute.return_value,None,failure]
    with pytest.raises(IntegrityError):repo.replace(dict(key='home'),[{}])
    assert repo.engine.begin.return_value.__exit__.call_args.args[0] is IntegrityError

def test_event_survey_model_forecast(db):
    repo,c=db
    repo.event('ok','updated')
    a,b=c.execute.call_args_list
    assert statement_table(a)=='events' and a.args[1]['status']=='ok'
    assert statement_table(b)=='events'
    assert abs((a.args[1]['created_at']-b.args[1]['cutoff'])-timedelta(days=90))<timedelta(seconds=1)
    assert isinstance(now(),datetime) and now().tzinfo is None
    c.execute.reset_mock()
    repo.survey('yes')
    assert statement_table(c.execute.call_args)=='surveys'
    assert c.execute.call_args.args[1]['answer']=='yes'
    record={'id':'candidate'};repo.candidate(record)
    assert statement_table(c.execute.call_args)=='models' and c.execute.call_args.args[1]==record
    rows=[{'model_id':'candidate'}];repo.store_forecast(rows)
    assert statement_table(c.execute.call_args)=='forecasts' and c.execute.call_args.args[1]==rows

@pytest.mark.parametrize('state,action,eligible,expected',[
    ('candidate','approve',True,'approved'),('retired','rollback',True,'approved'),('candidate','reject',False,'rejected'),
    ('candidate','approve',False,None),('approved','approve',True,None),('candidate','rollback',True,None),
    ('retired','reject',True,None),('candidate','unknown',True,None),
])
def test_transitions(db,state,action,eligible,expected):
    repo,c=db
    c.execute.return_value.mappings.return_value=[{'id':'other','state':'approved','metadata_json':{'eligible':True}}, {'id':'target','state':state,'metadata_json':{'eligible':eligible}}]
    if expected is None:
        with pytest.raises(ValueError,match='Invalid model transition'):repo.transition('target',action)
        assert c.execute.call_count==1
    else:
        repo.transition('target',action)
        writes=[x.args[1] for x in c.execute.call_args_list[1:]]
        assert writes[-1]==dict(version='target',new_state=expected)
        if expected=='approved':assert writes[0]==dict(version='other',new_state='retired')
        else:assert len(writes)==1

def test_unknown_version(db):
    repo,c=db;c.execute.return_value.mappings.return_value=[]
    with pytest.raises(ValueError,match='Unknown model'):repo.transition('missing','approve')
    assert c.execute.call_count==1

@pytest.mark.parametrize('kind',['healthy','missing','warning','disabled'])
def test_integrity_contract(db,kind):
    repo,c=db
    checks=[{'Table':'marketmirror.'+t.name,'Msg_type':'status','Msg_text':'OK'} for t in schema.metadata.sorted_tables]
    if kind=='missing':checks.pop()
    if kind=='warning':checks.append({'Table':'marketmirror.models','Msg_type':'warning','Msg_text':'check failed'})
    with patch.object(repo,'rows',side_effect=[checks,[{'enabled':0 if kind=='disabled' else 1}]]) as rows:
        if kind=='healthy':repo.verify_integrity();assert rows.call_count==2
        else:
            with pytest.raises(RuntimeError):repo.verify_integrity()
            assert rows.call_count==(2 if kind=='disabled' else 1)
    assert 'CHECK TABLE' in str(read.integrity_checks())
    assert str(read.foreign_key_checks())=='SELECT @@foreign_key_checks AS enabled'


def test_remove_rejected_model_only(db):
    repo,c=db;c.execute.return_value.mappings.return_value=[{'id':'r','state':'rejected'},{'id':'a','state':'approved'}]
    repo.remove_rejected('r')
    assert [statement_table(call) for call in c.execute.call_args_list[1:]]==['forecasts','models']
    with pytest.raises(ValueError,match='Only rejected'):repo.remove_rejected('a')
