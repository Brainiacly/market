# /tests/test_api.py
from fastapi.testclient import TestClient
from marketmirror.api import create_app
from marketmirror.sql import schema
from sqlalchemy.dialects import mysql
from datetime import datetime

class FixtureRepo:
    def __init__(self): self.answers=[]
    def rows(self,statement,params=None):
        if params is None:return []
        k=params['key']; values={'home':300000,'home_lower':240000,'home_upper':420000,'rent':1800,'rate30':5,'rate15':4,'cpi':100,'stock':.003,'fhfa':100,'gas':3,'dollar':100,'treasury10':4,'rent_cpi':100}; return [dict(month=f'{2020+i//12}-{i%12+1:02}',value=values[k]) for i in range(25)]
    def survey(self,answer):self.answers.append(answer)

def test_api():
    repo=FixtureRepo()
    with TestClient(create_app(repo)) as c:
        s=dict(city='San Diego, CA',year=2020,years=2,cash=80000)
        assert c.get('/').status_code==200
        assert c.get('/learn').status_code==200
        assert 'Why we built Market Mirror' in c.get('/help').text
        assert c.get('/model').status_code==200
        for module in ('app.mjs','core.mjs','ui.mjs'):
            asset=c.get('/static/'+module);assert asset.status_code==200
            assert asset.headers['content-type'].split(';')[0]=='text/javascript'
        assert c.get('/api/health').json()['status']=='ok'
        assert c.get('/api/data').json()['coverage']['San Diego, CA'][0]=='2020-01'
        assert c.post('/api/defaults',json=s).json()['home']==300000
        r=c.post('/api/compare',json=s); assert r.status_code==200, r.text;assert len(r.json()['yearly'])==2;assert len(r.json()['monthly'])==24
        for patch in [dict(cash=-1),dict(city='invalid'),dict(year=1800),dict(years=0),dict(loan='foo'),dict(term=20),dict(unknown=True),dict(year=2022),dict(years=3)]:assert c.post('/api/compare',json=s|patch).status_code==422
        assert c.post('/api/defaults',json=s|dict(year=2000)).status_code==422
        assert c.post('/api/feedback',json={'answer':'yes'}).status_code==201
        assert c.post('/api/feedback',json={'answer':'yes','email':'x'}).status_code==422
    assert repo.answers==['yes']

def test_real_lifespan_wiring(monkeypatch):
    from unittest.mock import MagicMock
    repo=MagicMock();repo.rows.return_value=[]
    monkeypatch.setattr('marketmirror.api.database_url',lambda:'test-only')
    monkeypatch.setattr('marketmirror.api.Repository.connect',lambda url:repo)
    monkeypatch.setattr('marketmirror.api.bootstrap',lambda *args:None)
    with TestClient(create_app()) as c: assert c.get('/api/health').json()=={'status':'ok'}
    repo.initialize.assert_called_once();repo.engine.dispose.assert_called_once()


def test_forecast_comparison_and_public_model():
    import pandas as pd
    from sqlalchemy import create_engine
    from sqlalchemy.pool import StaticPool
    from marketmirror.repository import Repository,now
    from marketmirror.sql.schema import observations
    from sqlalchemy import delete
    repo=Repository(create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool));repo.initialize()
    for key,region,value in [('home','San Diego, CA',300000),('rent','San Diego, CA',1500),('stock','US',.005),('cpi','US',100),('rate30','US',5),('rate15','US',4)]:
        months=pd.period_range('2009-01',periods=145,freq='M')
        repo.replace(dict(key=key,url='https://example.com',retrieved_at=now(),sha256='a'*64),[dict(source=key,region=region,month=str(m),value=value*(1.002**i) if key=='cpi' else value) for i,m in enumerate(months)])
    repo.candidate(dict(id='approved',state='approved',metadata_json={'eligible':True,'metrics':[.1,.2,.3],'last_month':'2021-01'},artifact='unused'))
    repo.store_forecast([dict(model_id='approved',region='San Diego, CA',month=str(m),home=310000,rent=1600,stock=.005) for m in pd.period_range('2021-02',periods=12,freq='M')])
    with TestClient(create_app(repo)) as client:
        assert 'Approved version: approved' in client.get('/model').text
        s=dict(city='San Diego, CA',year=2020,years=2,cash=80000)
        assert client.post('/api/compare',json=s).status_code==422  # legacy forecasts cannot publish
        assert client.post('/api/compare',json=s|{'years':1}).status_code==200
        with repo.engine.begin() as c:c.execute(delete(observations).where(observations.c.source=='cpi',observations.c.month=='2020-06'))
        r=client.post('/api/compare',json=s|{'years':1});assert r.status_code==422
        assert 'qualified reconstruction' in r.json()['detail']
    repo.engine.dispose()


def test_future_start_and_forecast_horizon():
    import pandas as pd
    from sqlalchemy import create_engine
    from sqlalchemy.pool import StaticPool
    from marketmirror.repository import Repository,now
    repo=Repository(create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool));repo.initialize()
    for key,region,value in [('home','San Diego, CA',300000),('rent','San Diego, CA',1500),('stock','US',.005),('cpi','US',100),('rate30','US',5)]:
        months=pd.period_range('2010-01','2026-09',freq='M')
        repo.replace(dict(key=key,url='https://example.com',retrieved_at=now(),sha256='a'*64),[dict(source=key,region=region,month=str(m),value=value*(1.002**i) if key=='cpi' else value) for i,m in enumerate(months)])
    repo.candidate(dict(id='live',state='approved',metadata_json={'eligible':True,'last_month':'2026-09'},artifact='unused'))
    repo.store_forecast([dict(model_id='live',region='San Diego, CA',month=str(m),home=310000,rent=1600,stock=.005) for m in pd.period_range('2026-10',periods=121,freq='M')])
    with TestClient(create_app(repo)) as c:
        s=dict(city='San Diego, CA',year=2027,years=10,cash=80000)
        assert c.post('/api/defaults',json=s).status_code==422
        assert c.post('/api/compare',json=s).status_code==422
    repo.engine.dispose()


def test_historical_housing_estimates_are_comparison_only():
    from marketmirror.gaps import housing_estimates
    from marketmirror import pipeline, service
    from marketmirror.repository import Repository,now
    from sqlalchemy import create_engine
    from sqlalchemy.pool import StaticPool
    import pandas as pd
    import pytest
    e=housing_estimates({'2000-01':200000.,'2000-02':210000.},{'2000-02':2100.},{'1999-12':90.,'2000-01':100.})
    assert e['home']['1999-12']['value']==180000 and e['rent']['1999-12']['value']==1800
    assert housing_estimates({'2000-01':200000.},{'2000-02':2100.},{'1999-12':90.})=={'home':{},'rent':{}}
    repo=Repository(create_engine('sqlite://',connect_args={'check_same_thread':False},poolclass=StaticPool));repo.initialize()
    for key,region,start,first in [('home','San Diego, CA',300000,'2001-01'),('rent','San Diego, CA',1500,'2002-01'),('fhfa','San Diego, CA',100,'1999-01'),('stock','US',.005,'1999-01'),('cpi','US',100,'1999-01'),('rate30','US',5,'1999-01')]:
        repo.replace(dict(key=key,url='https://example.com',retrieved_at=now(),sha256='a'*64),[dict(source=key,region=region,month=str(m),value=start*(1.002**i) if key in ('home','rent','fhfa','cpi') else start) for i,m in enumerate(pd.period_range(first,'2013-01',freq='M'))])
    with TestClient(create_app(repo)) as c:
        scenario=dict(city='San Diego, CA',year=1999,years=2,cash=80000)
        result=c.post('/api/compare',json=scenario);assert result.status_code==422
        assert 'qualified reconstruction' in result.json()['detail']
        assert 'LSTM gap model' in c.get('/model').text
        assert c.get('/api/data').json()['coverage']['San Diego, CA'][0]=='2002-01'
    months,_,_,_=pipeline.prepare(repo);assert months[0]=='2002-01'
    repo.engine.dispose()


def test_scope_rejects_budget_and_allows_overrides():
    with TestClient(create_app(FixtureRepo())) as client:
        s=dict(city='San Diego, CA',year=2020,years=1,cash=80000)
        assert client.post('/api/defaults',json=s).status_code==200
        assert client.post('/api/compare',json=s).status_code==200
        low=client.post('/api/compare',json=s|{'monthly_budget':100})
        assert low.status_code==422
        good=client.post('/api/compare',json=s|{'price_override':250000,'down_payment_override':30000,'rent_override':1800,'rate_override':4})
        assert good.status_code==200,good.text
        assert good.json()['down_payment']==30000 and good.json()['monthly'][0]['shared_spending']==max(good.json()['monthly'][0]['owner_cost'],good.json()['monthly'][0]['rent_cost'])


def test_public_comparison_has_no_persistence_option(monkeypatch):
    # Even a stale configuration from an earlier build cannot enable retention.
    monkeypatch.setenv('MM_RETAIN_SCENARIOS','true')
    assert 'comparison_scenarios' not in schema.metadata.tables
    assert 'scenario_results' not in schema.metadata.tables
    repo=FixtureRepo()  # deliberately offers no database write API for comparisons
    with TestClient(create_app(repo)) as c:
        s=dict(city='San Diego, CA',year=2020,years=1,cash=80000)
        assert c.post('/api/compare',json=s).status_code==200
    assert not repo.answers


def test_comparison_options_respect_interior_gap_and_loan_origination():
    import pandas as pd
    from marketmirror.service import comparison_year_limits
    months=pd.period_range('2015-01','2027-09',freq='M').astype(str).tolist()
    data={k:dict.fromkeys(months,1.) for k in ('home','rent','stock','cpi','rate')}
    gaps={k:{} for k in data}
    assert comparison_year_limits(data,gaps,{})['2015']==12
    assert comparison_year_limits(data,gaps,{})['2020']==7
    assert '2027' not in comparison_year_limits(data,gaps,{})
    del data['cpi']['2025-10']
    assert comparison_year_limits(data,gaps,{})['2015']==10
    assert '2025' not in comparison_year_limits(data,gaps,{})
    gaps['cpi']['2025-10']={'value':1.}
    del data['rate']['2020-01']
    limits=comparison_year_limits(data,gaps,{})
    assert limits['2015']==12 and '2020' not in limits
    with TestClient(create_app(FixtureRepo())) as client:
        options=client.get('/api/data').json()['comparison_options']['San Diego, CA']
        assert options['lower']['15']=={'2020':2,'2021':1}


def test_default_loan_and_market_reference_prices():
    with TestClient(create_app(FixtureRepo())) as client:
        payload=dict(city='San Diego, CA',year=2020,cash=80000,years=2)
        response=client.post('/api/compare',json=payload|{'price_override':270000})
        assert response.status_code==200,response.text
        result=response.json()
        assert result['scenario']['loan']=='conventional' and result['scenario']['term']==30
        assert [t['start']['value'] for t in result['market_price_levels']]==[240000,300000,420000]
        assert all(t['end']['classification']=='Historical' for t in result['market_price_levels'])
        assert client.post('/api/compare',json=payload|{'year':2006}).status_code==422
        assert client.post('/api/compare',json=payload|{'years':3}).status_code==422
        assert client.post('/api/report.pdf',json=payload).status_code==200


def test_month_based_dates_and_partial_report():
    with TestClient(create_app(FixtureRepo())) as c:
        opts=c.get('/api/data').json()['comparison_month_options']['San Diego, CA']['middle']['30']
        assert opts['2020-01']==24 and opts['2021-12']==1 and '2022-01' not in opts
        s=dict(city='San Diego, CA',year=2021,start_month=10,years=1,duration_months=3,cash=80000)
        r=c.post('/api/compare',json=s);assert r.status_code==200,r.text
        data=r.json();assert data['comparison_start']=='2021-10' and data['data_through']=='2022-01'
        assert len(data['monthly'])==3 and data['final']==data['monthly'][-1]
        assert c.post('/api/defaults',json=s).json()['rate_month']=='2021-10'
        assert c.post('/api/report.pdf',json=data['scenario']).status_code==200
        assert c.post('/api/compare',json=s|{'duration_months':4}).status_code==422
        assert c.post('/api/compare',json=s|{'start_month':13}).status_code==422
        assert c.post('/api/compare',json=s|{'duration_months':0}).status_code==422
