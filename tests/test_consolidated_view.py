# /tests/test_consolidated_view.py
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from marketmirror.repository import Repository, now
from marketmirror.api import create_app
from marketmirror.data_viewer import dataset,render
from marketmirror import data_viewer,training_monitor
from fastapi.testclient import TestClient


def test_monthly_viewer_uses_verified_values_and_labels(monkeypatch):
    repo=Repository(create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool));repo.initialize()
    for key,region,value in [('home','San Diego, CA',300000),('rent','San Diego, CA',1800),('stock','US',.005)]:
        repo.replace(dict(key=key,url='https://example.com',retrieved_at=now(),sha256='a'*64),[dict(source=key,region=region,month='2020-01',value=value)])
    monkeypatch.setattr(data_viewer,'published',lambda _: {'estimates':{'rent':{'2020-01':{'value':999,'method':'lstm'},'2020-02':{'value':1850,'method':'lstm'}}}})
    result=dataset(repo);assert result['rent']['2020-01']==(1800.,'Verified');assert result['rent']['2020-02']==(1850.,'LSTM estimate')
    html=render(repo,2020,None);assert 'January 2020' in html and '1,850.00' in html and 'LSTM estimate' in html and '0.50' in html and 'USD/month' in html
    with TestClient(create_app(repo)) as client:
        page=client.get('/data/view?year=2020&source=rent');assert page.status_code==200 and 'Column guide' in page.text
        assert '1,850.00' in page.text and 'Monthly values stored' in page.text
        guide=client.get('/calculations');assert guide.status_code==200 and 'Portfolio growth' in guide.text and 'LSTM forecast' in guide.text
    repo.engine.dispose()


def test_update_status_reports_actual_reason_and_nonzero_history():
    repo=Repository(create_engine('sqlite://'));repo.initialize()
    repo.replace(dict(key='home',url='https://example.com',retrieved_at=now(),sha256='a'*64),[dict(source='home',region='San Diego, CA',month='2020-01',value=300000)])
    log='Pipeline started: refresh; 2026-12-09T22:00:00+00:00\nFAILED home: ValueError: Missing date columns\n'
    html=training_monitor.readiness_body(repo,{'manual':log},[],12,five=True)
    assert 'Missing date columns' in html and '1 months' in html and 'January 2020' in html
    assert 'Verified: 0 months' not in html
    repo.engine.dispose()
