# /tests/test_providers.py
from unittest.mock import Mock,patch
import pytest
from marketmirror.providers import ZillowAdapter,FredAdapter,Adapter,adapters,validate
from marketmirror.maintenance import refresh

def test_zillow():
    a=ZillowAdapter('home','https://example.com'); raw=b'RegionName,2020-01-31,2020-02-29\n"San Diego, CA",300,301\nOther,100,200\n'; rows=a.parse(raw); validate(rows,'home'); assert len(rows)==2; assert len(a.record(raw)['sha256'])==64

def test_fred():
    a=FredAdapter('rate30','https://example.com'); rows=a.parse(b'DATE,RATE\n2020-01-01,3\n2020-01-08,5\n2020-02-01,4\n'); assert rows[0]['value']==4;validate(rows,'rate30')
@pytest.mark.parametrize('rows',[[],[dict(source='home',region='US',month='2020-01',value=-1)],[dict(source='home',region='US',month=m,value=1) for m in ['2020-01','2020-03']],[dict(source='home',region='US',month='2020-01',value=1)]*2])
def test_bad_rows(rows):
    with pytest.raises(ValueError):validate(rows,'home')
def test_download():
    response=Mock(content=b'data');
    with patch('marketmirror.providers.requests.get',return_value=response): assert Adapter('a','https://example.com').download()==b'data'
    response.raise_for_status.assert_called_once()
    assert len(adapters())==13
    assert {'gas','dollar','treasury10'} <= {a.key for a in adapters()}

def test_refresh_failure():
    a=Mock(key='home'); a.download.side_effect=OSError; repo=Mock(); backup=Mock();refresh(repo,[a],backup);repo.replace.assert_not_called();backup.assert_not_called();assert repo.event.call_args.args[0]=='failed'

def test_refresh_success(tmp_path,monkeypatch):
    monkeypatch.setattr('marketmirror.maintenance.ROOT',tmp_path)
    a=FredAdapter('rate30','https://example.com'); repo=Mock();repo.snapshot.return_value=([],[]); backup=Mock()
    with patch.object(FredAdapter,'download',return_value=b'DATE,RATE\n2020-01-01,3\n'):
        refresh(repo,[a],backup)
    backup.assert_called_once();repo.replace.assert_called_once();assert repo.event.call_args.args[0]=='loaded'

def test_shiller_parse(monkeypatch):
    import pandas as pd
    from marketmirror.providers import ShillerAdapter
    monkeypatch.setattr(pd,'read_excel',lambda *args,**kwargs:pd.DataFrame([[2020.01,100,12],[2020.02,110,12],[2020.04,120,12],['bad',1,1],[2020.05,-1,1],[2020.06,0,0],[2020.07,125,12],[2020.08,125,12]]))
    a=ShillerAdapter('stock','https://example.com');out=a.parse(b'fixture');assert out[0]['value']==pytest.approx(.11);assert out[1]['value']==pytest.approx(.008)

def test_revisions_and_missing(monkeypatch,tmp_path):
    monkeypatch.setattr('marketmirror.maintenance.ROOT',tmp_path)
    a=FredAdapter('rate30','https://example.com');repo=Mock();backup=Mock();raw=b'DATE,RATE\n2020-01-01,3\n';row=a.parse(raw)[0]
    with patch.object(FredAdapter,'download',return_value=raw):
        repo.snapshot.return_value=([a.record(raw)],[row]);refresh(repo,[a],backup);assert repo.event.call_args.args[0]=='unchanged'
        repo.snapshot.return_value=([dict(key='rate30',sha256='x')],[row|dict(value=4)]);refresh(repo,[a],backup);assert repo.event.call_args.args[0]=='loaded'
        repo.snapshot.return_value=([dict(key='rate30',sha256='x')],[row|dict(month='2019-12')]);refresh(repo,[a],backup);assert repo.event.call_args.args[0]=='loaded'
        assert {r['month'] for r in repo.replace.call_args.args[1]}=={'2019-12','2020-01'}
    assert backup.call_count==2 and repo.replace.call_count==2

def test_backup(monkeypatch,tmp_path):
    from marketmirror.maintenance import backup
    monkeypatch.setattr('marketmirror.backup_tools.ROOT',tmp_path);monkeypatch.setenv('MM_DB_USER','user');monkeypatch.setenv('MM_DB_PASSWORD','test');monkeypatch.setenv('MM_SECONDARY_BACKUP_ENABLED','false')
    with patch('marketmirror.backup_tools.subprocess.run',side_effect=lambda *a,**kw:kw['stdout'].write(b'dump')):
        dest=backup();assert dest.read_bytes()==b'dump'
    with patch('marketmirror.backup_tools.subprocess.run'):
        with pytest.raises(RuntimeError):backup()

@pytest.mark.parametrize('location',['','runtime','runtime/backups','runtime/secondary'])
def test_backup_requires_separate_path(tmp_path,monkeypatch,location):
    from marketmirror.maintenance import backup
    monkeypatch.setattr('marketmirror.backup_tools.ROOT',tmp_path);monkeypatch.setenv('MM_DB_USER','user');monkeypatch.setenv('MM_DB_PASSWORD','test')
    monkeypatch.setenv('MM_SECONDARY_BACKUP_ENABLED','false');monkeypatch.setenv('MM_BACKUP_DIR',str(tmp_path/location) if location else '')
    with patch('marketmirror.backup_tools.subprocess.run',side_effect=lambda *a,**kw:kw['stdout'].write(b'dump')) as run:
        assert backup().read_bytes()==b'dump';run.assert_called_once()


def test_fhfa_quarterly_and_scope():
    from marketmirror.providers import FhfaAdapter,adapters
    fhfa=FhfaAdapter('fhfa','https://example.com')
    rows=fhfa.parse(b'DATE,HPI\n2020-01-01,100\n2020-04-01,110\n2020-07-01,.\n')
    assert len(rows)==6 and rows[2]['month']=='2020-03' and rows[3]['value']==110
    assert {'gas','dollar','treasury10'} <= {a.key for a in adapters()}

def test_shiller_discovery():
    from marketmirror.providers import ShillerAdapter
    page=Mock(url='https://shillerdata.com/',text='<a href="https://shillerdata.com/ie_data.xls">Data</a>')
    workbook=Mock(content=b'xls')
    with patch('marketmirror.providers.requests.get',side_effect=[page,workbook]):
        a=ShillerAdapter('stock','https://shillerdata.com/');assert a.download()==b'xls';assert a.url.endswith('ie_data.xls')
    with patch('marketmirror.providers.requests.get',return_value=workbook):assert a.download()==b'xls'
    page.text='<a href="https://img1.wsimg.com/blobby/opaque.xlsx">Download workbook</a>'
    with patch('marketmirror.providers.requests.get',side_effect=[page,workbook]):
        a=ShillerAdapter('stock','https://shillerdata.com/');assert a.download()==b'xls';assert a.url.endswith('opaque.xlsx')
    page.text='<a href="http://img1.wsimg.com/bad.xls">Unsafe link</a><a href="https://elsewhere.example/opaque.xls">Other</a><a href="https://img1.wsimg.com/image.png">Image</a>'

    with patch('marketmirror.providers.requests.get',return_value=page):
        with pytest.raises(ValueError):ShillerAdapter('stock','https://shillerdata.com/').download()


def test_cpi_missing_observations_preserved(tmp_path,monkeypatch):
    monkeypatch.setattr('marketmirror.maintenance.ROOT',tmp_path)
    a=FredAdapter('cpi','https://example.com');repo=Mock();repo.snapshot.return_value=([],[]);messages=[]
    with patch.object(FredAdapter,'download',return_value=b'DATE,CPI\n2020-01-01,100\n2020-03-01,104\n'):
        refresh(repo,[a],Mock(),progress=messages.append)
    assert [r['month'] for r in repo.replace.call_args.args[1]]==['2020-01','2020-03']
    assert any('2020-02' in m for m in messages)
