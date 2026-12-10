# /tests/test_sql.py
from sqlalchemy.schema import CreateTable
from sqlalchemy.dialects.mysql import dialect
from marketmirror.sql import schema,create,read,update,delete
from marketmirror.config import database_url
import pytest

@pytest.mark.parametrize('module,functions',[(create,['add_source','add_observations','add_survey','add_event','add_model','add_forecasts']),(read,['source_rows','all_observations','series','recent_events','model_rows','forecast_rows','survey_count']),(update,['update_source','set_model_state']),(delete,['delete_source_observations','purge_events'])])
def test_sql_compiles(module,functions):
    for name in functions: assert str(getattr(module,name)().compile(dialect=dialect()))
def test_mysql_ddl():
    for table in schema.metadata.sorted_tables:assert 'CREATE TABLE' in str(CreateTable(table).compile(dialect=dialect()))
def test_config(monkeypatch):
    for prefix in ['MM_DB_','MM_TEST_DB_']:
        monkeypatch.setenv(prefix+'USER',prefix+'user');monkeypatch.setenv(prefix+'PASSWORD','secret')
    monkeypatch.setenv('MM_TEST_DB_NAME','safe_test'); assert database_url(True).database=='safe_test'; assert database_url().drivername=='mysql+pymysql'
    monkeypatch.setenv('MM_TEST_DB_NAME','production');
    with pytest.raises(ValueError):database_url(True)


def test_install_sql_matches_sqlalchemy():
    """Both bootstrap databases must have precisely the SQLAlchemy table definitions."""
    from pathlib import Path
    root=Path(__file__).resolve().parents[1]/'db'
    for filename in ('bootstrap.sql','schema.sql'):
        legacy=root.parent/'marketmirror'/'sql'/filename
        assert (root/filename).read_text().splitlines()[1:]==legacy.read_text().splitlines()[1:]
    import re
    def normalized(s):
        # SQLAlchemy may emit equivalent table options in different orders across processes.
        s=' '.join(s.split())
        return re.sub(r'(?<=\))((?:(?:ENGINE=InnoDB|CHARSET=utf8mb4|COLLATE utf8mb4_0900_ai_ci) ?){3})',lambda m:' '.join(sorted(re.findall(r'ENGINE=InnoDB|CHARSET=utf8mb4|COLLATE utf8mb4_0900_ai_ci',m[1]))),s)
    ddl=' '.join(normalized(str(CreateTable(t,if_not_exists=True).compile(dialect=dialect())))+';' for t in schema.metadata.sorted_tables)
    standalone=normalized('\n'.join(line for line in (root/'schema.sql').read_text().splitlines() if not line.startswith('--')))
    assert standalone==ddl
    bootstrap=normalized('\n'.join(line for line in (root/'bootstrap.sql').read_text().splitlines() if not line.startswith('--')))
    assert bootstrap.endswith('USE marketmirror; '+ddl+' USE marketmirror_test; '+ddl)
    assert bootstrap.count('IDENTIFIED BY RANDOM PASSWORD')==2
    assert 'GRANT ALL PRIVILEGES ON marketmirror_test.*' in bootstrap
    assert 'GRANT ALL PRIVILEGES ON marketmirror.*' not in bootstrap
    assert 'DROP TABLE' not in bootstrap and 'TRUNCATE TABLE' not in bootstrap
    assert all(t.dialect_options['mysql']['engine']=='InnoDB' for t in schema.metadata.sorted_tables)


@pytest.mark.parametrize('key,value', [('MM_DB_USER',''),('MM_DB_USER','root'),('MM_DB_PASSWORD',''),('MM_DB_PORT','0'),('MM_DB_PORT','65536'),('MM_DB_PORT','invalid')])
def test_invalid_connection_settings(monkeypatch,key,value):
    monkeypatch.setenv('MM_DB_USER','app');monkeypatch.setenv('MM_DB_PASSWORD','literal${secret}:@/#');monkeypatch.setenv('MM_DB_PORT','3306')
    monkeypatch.setenv(key,value)
    with pytest.raises(ValueError):database_url()


def test_literal_password_and_test_isolation(monkeypatch):
    for key,value in {'MM_DB_USER':'app','MM_DB_PASSWORD':'literal${secret}:@/#','MM_DB_NAME':'production','MM_DB_PORT':'3306','MM_TEST_DB_USER':'test','MM_TEST_DB_PASSWORD':'other','MM_TEST_DB_NAME':'production_test','MM_TEST_DB_PORT':'3307'}.items():
        monkeypatch.setenv(key,value)
    assert database_url().password=='literal${secret}:@/#'
    assert database_url(True).port==3307
    monkeypatch.setenv('MM_TEST_DB_USER','APP')
    with pytest.raises(ValueError,match='separate'):database_url(True)
    monkeypatch.setenv('MM_TEST_DB_USER','test');monkeypatch.setenv('MM_DB_NAME','PRODUCTION_TEST')
    with pytest.raises(ValueError,match='separate'):database_url(True)
