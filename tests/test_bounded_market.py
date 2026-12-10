# /tests/test_bounded_market.py
import pandas as pd
from marketmirror import gap_engine as ge, gap_policy, forecast_policy as fp, public_data, bounded_backcast as bc

def test_proxy_backcast_uses_verified_overlap_and_capped_history():
    dates=list(pd.period_range('2000-01',periods=240,freq='M').astype(str))
    proxy={m:100*1.003**i for i,m in enumerate(dates)}
    rent={m:2*proxy[m] for m in dates[60:]}
    data={'rent':rent,'rent_cpi':proxy};out,report=bc.reconstruct_leading(data,'rent',60,lambda _:None)
    assert 12<=len(out)<=60 and not set(out)&set(rent)
    assert max(out)=='2004-12' and all(abs(e['value']/2/proxy[m]-1)<.05 for m,e in out.items())
    assert report['evaluation'][0]['passed']
    assert bc.reconstruct_leading({'rent':rent},'rent')[0]=={}

def test_interpolation_only_after_evidence_and_only_missing():
    dates=list(pd.period_range('2000-01',periods=240,freq='M').astype(str));v={m:100+i for i,m in enumerate(dates)};missing=dates[80];del v[missing]
    out=ge.qualified_interpolation({'cpi':v},'cpi',[missing]);assert out[missing]['value']==180 and 'linear' in out[missing]['method']
    assert not ge.qualified_interpolation({'stock':v},'stock',[missing])

def test_limits_and_coverage():
    d={k:{m:100. for m in pd.period_range('2000-01',periods=144,freq='M').astype(str)} for k in fp.REQUIRED_SERIES};p=fp.publication_policy(d)
    assert p['shared_through']=='2026-12' and fp.operational_endpoint(p)=='2013-12'
    assert fp.allowed_projection(p,'rent','2013-12') and not fp.allowed_projection(p,'rent','2014-01')
    assert '144 months' in public_data.shared_coverage({'verified':d})
    assert 'Statistical historical estimates: 1 months' in public_data.coverage_detail({}, {'2000-01':{'method':'linear'}}, {})
    assert gap_policy.GapPolicy().backfill_years==5


def test_joint_historical_preparation_and_future_comparison(tmp_path,monkeypatch):
    from sqlalchemy import create_engine
    from marketmirror.repository import Repository,now
    from marketmirror import prepared_market as pm,automation,service
    from marketmirror.api import Scenario
    monkeypatch.setattr(pm,'ROOT',tmp_path)
    dates=list(pd.period_range('2000-01',periods=240,freq='M').astype(str))
    data={k:{m:.005 if k=='stock' else (10000 if k.startswith('home') else 5 if k.startswith('rate') else 100)*1.003**i for i,m in enumerate(dates)} for k in fp.REQUIRED_SERIES}
    data['rent_cpi']={m:100*1.003**i for i,m in enumerate(dates)}
    data['rent']={m:20*data['rent_cpi'][m] for m in dates[60:]};del data['cpi']['2010-06']
    repo=Repository(create_engine('sqlite://'));repo.initialize()
    for k,values in data.items():repo.replace(dict(key=k,url='https://example.com',retrieved_at=now(),sha256='x'*64),[dict(source=k,region=ge.CITY if k in ge.LOCAL else 'US',month=m,value=v) for m,v in values.items()])
    original=repo.snapshot();p=pm.prepare(repo,progress=lambda _:None)
    assert repo.snapshot()==original and p['estimates']['rent'] and '2010-06' in p['estimates']['cpi']
    # Controlled future fixture, not evidence of actual market accuracy.
    for k in fp.REQUIRED_SERIES:p['forecasts'][k]={m:{'value':v,'method':'fixture','model':'fixture'} for m,v in zip(pd.period_range('2020-01',periods=24,freq='M').astype(str),[data[k]['2019-12']]*24)}
    p['model_id']='fixture';automation.save(repo,'market_'+p['version'],p)
    first=min(p['estimates']['rent']);year=int(first[:4])+(first[5:]!='01')
    result=service.compare(repo,Scenario(city=ge.CITY,year=year,years=2021-year,cash=100000))
    assert result['estimates'] and result['forecast_values'] and repo.snapshot()==original
    limits=service.comparison_month_options(repo)[ge.CITY]['middle']['30']
    assert first in limits and limits['2021-11']==1
    end=pd.Period('2021-12','M'); start=pd.Period(first,'M'); n=end.ordinal-start.ordinal
    partial=service.compare(repo,Scenario(city=ge.CITY,year=start.year,start_month=start.month,years=(n+11)//12,duration_months=n,cash=100000))
    assert partial['data_through']=='2021-12' and partial['final']==partial['monthly'][-1]
    assert all(partial['coverage_counts'][k]>0 for k in ('Historical','Estimated','Forecast'))

    repo.engine.dispose()
