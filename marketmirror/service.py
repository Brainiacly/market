# /marketmirror/service.py
"""Read prepared shared market values; never run a neural network in public requests."""
import pandas as pd
from .sql import read
from .finance import simulate
from .providers import CITIES
from .forecast_policy import publication_policy, allowed_projection

TARGETS=('home','rent','stock')

def keymap(city,term,price_tier):
    return {'home':('home' if price_tier=='middle' else 'home_'+price_tier,city),'rent':('rent',city),'stock':('stock','US'),'rate':('rate'+str(term),'US'),'cpi':('cpi','US')}

def market(repo,city,term,price_tier='middle'):
    return {k:{r['month']:r['value'] for r in repo.rows(read.series(),dict(key=s,region=region))} for k,(s,region) in keymap(city,term,price_tier).items()}

def context(repo,city,term,price_tier='middle'):
    from .prepared_market import published
    p=published(repo)
    keys=keymap(city,term,price_tier)
    if not p:return market(repo,city,term,price_tier),{k:{} for k in keys},{},None,p
    data={k:p['verified'].get(s,{}) for k,(s,_) in keys.items()}
    gaps={k:p['estimates'].get(s,{}) for k,(s,_) in keys.items()}
    forecasts={}
    policy=publication_policy(p['verified'])
    for k,(s,_) in keys.items():
        for m,e in p['forecasts'].get(s,{}).items():
            if allowed_projection(policy,s,m) and m not in data[k] and m not in gaps[k]:forecasts.setdefault(m,{})[k]=e['value'];forecasts[m][k+'_info']=e
    model={'id':p['model_id']} if p.get('model_id') else None
    return data,gaps,forecasts,model,p

def coverage(repo):
    out={}
    for city in CITIES:
        data,gaps,forecasts,_,_=context(repo,city,30);out[city]=sorted(set.intersection(*(set(data[k])|set(gaps[k])|{m for m,row in forecasts.items() if k in row} for k in data)))
    return out

def comparison_month_limits(data,gaps,forecasts):
    """Every start with at least one month plus the ending observation.

    Mortgage data are required only at origination, not throughout a fixed loan.
    Stop at the first unsupported month, never bridge gaps or use policy ceilings.
    """
    def available(key):
        last=max(data[key],default=None)
        return set(data[key]) | set(gaps[key]) | {m for m,row in forecasts.items() if row.get(key) is not None and last and m>last}
    months=set.intersection(*(available(k) for k in (*TARGETS,'cpi')))
    rates=available('rate')
    limits={}; run=0; following=None
    for month in sorted(months,reverse=True):
        period=pd.Period(month,'M')
        run=run+1 if following is not None and period.ordinal+1==following else 1
        following=period.ordinal
        if 1900<=period.year<=2100 and month in rates and run>=2:
            limits[month]=min(600,run-1)
    return dict(sorted(limits.items()))

def annual_limits(month_limits):
    return {month[:4]:n//12 for month,n in month_limits.items() if month.endswith('-01') and n>=12}

def comparison_year_limits(data,gaps,forecasts):
    return annual_limits(comparison_month_limits(data,gaps,forecasts))

def comparison_month_options(repo):
    return {city:{tier:{str(term):comparison_month_limits(*context(repo,city,term,tier)[:3]) for term in (15,30)} for tier in ('middle','lower','upper')} for city in CITIES}

def comparison_options(repo,monthly=None):
    monthly=comparison_month_options(repo) if monthly is None else monthly
    return {city:{tier:{term:annual_limits(limits) for term,limits in terms.items()} for tier,terms in tiers.items()} for city,tiers in monthly.items()}

def approved_forecasts(repo,city,price_tier='middle'):
    _,_,f,model,_=context(repo,city,30,price_tier);return model,f

def comparison_estimates(repo,city,data,forecasts=None,policy=None,term=30,price_tier='middle'):
    # Retained public API for callers; no legacy interpolation or rent-ratio calculation.
    return context(repo,city,term,price_tier)[1]

def target_value(data,forecasts,key,month,estimates=None):
    observed=data[key]
    if month in observed:return observed[month],'Historical'
    estimate=(estimates or {}).get(key,{}).get(month)
    if estimate:return estimate['value'],'Estimated'
    if observed and month>max(observed) and forecasts.get(month,{}).get(key) is not None:return forecasts[month][key],'Forecast'
    raise ValueError(f'No verified or prepared value for {key} in {month}. Historical gaps require a qualified reconstruction; future months require a published projection. Check Model & data or shorten the comparison.')

def scenario_defaults(data,forecasts,year,estimates=None,start_month=1):
    month=f'{year:04d}-{start_month:02d}';values={k:target_value(data,forecasts,k,month,estimates)[0] for k in TARGETS}
    rate,kind=target_value(data,forecasts,'rate',month,estimates);target_value(data,forecasts,'cpi',month,estimates)
    return dict(**values,rate=rate,closing=.03,selling=.06,tax=.012,maintenance=.01,insurance=1800,renter_insurance=240,rate_month=month,rate_estimated=kind!='Historical')

def defaults(repo,city,year,term,price_tier='middle',start_month=1):
    data,gaps,forecasts,_,_=context(repo,city,term,price_tier)
    from .expenses import defaults as expense_defaults
    result=scenario_defaults(data,forecasts,year,gaps,start_month);values,provenance=expense_defaults(repo,city,year);result.update(values);result['expense_provenance']=provenance;return result

def market_price_levels(repo, city, term, start, end):
    """Market reference values independent of a user's home-price override."""
    result=[]
    for tier in ('lower','middle','upper'):
        data,gaps,forecasts,_,_=context(repo,city,term,tier)
        def at(month):
            try:
                value,classification=target_value(data,forecasts,'home',str(month),gaps)
                return dict(value=value,classification=classification,month=str(month))
            except ValueError:return None
        result.append(dict(label=tier.capitalize(),start=at(start),end=at(end)))
    return result

def compare(repo,scenario):
    data,gaps,forecasts,approved,publication=context(repo,scenario.city,scenario.term,scenario.price_tier)
    requested=scenario.duration_months if scenario.duration_months is not None else scenario.years*12
    duration=min(requested,scenario.years_in_home*12 if scenario.years_in_home is not None else requested)
    start=pd.Period(f'{scenario.year:04d}-{scenario.start_month:02d}','M')
    limit=comparison_month_limits(data,gaps,forecasts).get(str(start),0)
    if duration>limit:raise ValueError(f'{start} supports {limit} comparison months with this loan term. Select a supported start and duration. Missing months require a qualified reconstruction or published forecast.')
    d=scenario_defaults(data,forecasts,scenario.year,gaps,scenario.start_month)
    from .expenses import defaults as expense_defaults
    expense_values,expense_provenance=expense_defaults(repo,scenario.city,scenario.year);d.update(expense_values);d['expense_provenance']=expense_provenance
    periods=pd.period_range(start,periods=duration+1,freq='M').astype(str);rows=[];used_estimates=[];used_forecasts=[]
    start_month=str(start)
    for m in periods:
        row={'month':m,'rate':d['rate'],'label':'Historical','provenance':{}}
        for key in (*TARGETS,'cpi'):
            v,classification=target_value(data,forecasts,key,m,gaps);row[key]=v
            info={'classification':classification,'value':v}
            if classification=='Estimated':
                info.update(gaps[key][m]);used_estimates.append(dict(month=m,**gaps[key][m]))
                if row['label']!='Forecast':row['label']='Estimated'
            elif classification=='Forecast':
                info.update(forecasts[m][key+'_info']);used_forecasts.append(dict(month=m,series=key,**forecasts[m][key+'_info']));row['label']='Forecast'
            row['provenance'][key]=info
        # A mortgage is fixed at the rate applicable on the starting date, not re-priced monthly.
        rate_kind='User-entered' if scenario.rate_override is not None else target_value(data,forecasts,'rate',start_month,gaps)[1]
        row['provenance']['rate']={'classification':rate_kind,'value':scenario.rate_override if scenario.rate_override is not None else d['rate'],'as_of':start_month}
        if rate_kind=='Estimated' and m==start_month:
            used_estimates.append(dict(month=m,**gaps['rate'][m]));row['label']='Estimated' if row['label']!='Forecast' else 'Forecast'
        if rate_kind=='Forecast' and m==start_month:
            used_forecasts.append(dict(month=m,series='rate',**forecasts[m]['rate_info']));row['label']='Forecast'
        rows.append(row)
    options={k:v for k,v in scenario.model_dump().items() if k in ['closing','selling','tax','maintenance','insurance','renter_insurance','price_override','rent_override','rate_override','down_payment_override'] and v is not None}
    for key,value in expense_values.items():
        if key in options:expense_provenance[key]={'label':'User-entered','source':None,'year':scenario.year,'unit':expense_provenance[key]['unit']}
        else:options[key]=value
    result=simulate(rows,scenario.cash,scenario.loan,scenario.term,**options);sources=repo.rows(read.source_rows());delta=result['final']['buy']-result['final']['rent'];notice=[]
    if result['initial_shortfall']:notice.append(f"Starting cash is short by ${result['initial_shortfall']:,.2f}. The simulation assumes additional funding; this is not a feasible financing plan as entered.")
    if duration<requested:notice.append(f'Requested {requested} months; comparison shortened to {duration} months ({periods[-1]}) due to selected stay.')
    counts={label:sum(row['label']==label for row in rows) for label in ('Historical','Estimated','Forecast')}
    notice.append(f'Market dates from {periods[0]} to {periods[-1]} (including the starting observation): {counts["Historical"]} historical, {counts["Estimated"]} estimated, {counts["Forecast"]} forecast months; mixed months use the least-certain classification.')
    if used_estimates:notice.append(f'{len(used_estimates)} historical observations were estimated using Market Mirror qualified reconstruction methods (LSTM or statistical). Estimates are identified by series and month, never treated as verified training observations.')
    if used_forecasts:notice.append('Future values are prepared long-range projections from approved forecasting methods, not guaranteed predictions. Only shorter retrospective checks and historical stress screens have been performed; The initial 24-month operational limit, 12:15 verified-history ratio and 15-year absolute cap limit future coverage; long-range accuracy is not established. Future CPI and mortgage rate assumptions are separately labeled.')
    if publication:notice.append('Prepared market dataset '+publication['version']+' published '+publication['created_at']+'.')
    notice.append('Educational estimates, not guarantees or recommendations. Excludes taxes on income and investment gains, HOA fees, moving costs, deposits and brokerage fees. Insurance, tax and fee defaults are illustrative estimates unless sourced or overridden. Shiller returns approximate dividend reinvestment from monthly average prices.')
    return dict(**result,market_price_levels=market_price_levels(repo,scenario.city,scenario.term,periods[0],periods[-1]),estimates=used_estimates,forecast_values=used_forecasts,forecast_ranges=[],scenario={**scenario.model_dump(),'years':(duration+11)//12,'duration_months':duration},requested_years=scenario.years,requested_months=requested,comparison_months=duration,comparison_start=periods[0],coverage_counts=counts,defaults=d,sources=sources,summary=f'{"Buying" if delta>0 else "Renting and investing" if delta<0 else "Neither path"} finished ahead by ${abs(delta):,.0f} under these assumptions.',notice=' '.join(notice),data_through=periods[-1],classification='Calculated using prepared projections and historical data' if used_forecasts else 'Calculated from historical observations and estimated or user-entered assumptions',model_version=approved['id'] if approved and used_forecasts else None,market_version=publication.get('version'))
