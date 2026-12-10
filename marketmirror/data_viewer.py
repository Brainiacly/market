# /marketmirror/data_viewer.py
"""Read-only monthly market viewer; never downloads or generates data."""
from html import escape
from .public_data import SERIES
from .prepared_market import published
from .forecast_policy import publication_policy, allowed_projection
from .display_dates import display_dates

UNITS={'home':'USD','home_lower':'USD','home_upper':'USD','rent':'USD/month','stock':'% monthly return','rate30':'% annual rate','rate15':'% annual rate','cpi':'Index','fhfa':'Index','rent_cpi':'Index','gas':'USD/gallon','dollar':'Index','treasury10':'% annual yield'}
SHORT={'home':'Home (middle)','home_lower':'Home (lower)','home_upper':'Home (upper)','rent':'Rent','stock':'Stock return','rate30':'30-year rate','rate15':'15-year rate','cpi':'CPI','fhfa':'FHFA','rent_cpi':'Rent CPI','gas':'Gasoline','dollar':'Dollar index','treasury10':'Treasury yield'}

def dataset(repo):
    _,rows=repo.snapshot();actual={k:{} for k in SHORT}
    for row in rows:
        k=row['source']
        if k not in actual:continue
        region=next(spec[2] for spec in SERIES if spec[0]==k)
        if row['region']==region:actual[k][row['month']]=float(row['value'])
    prepared=published(repo);policy=publication_policy(prepared.get('verified',{}));result={k:{m:(v,'Verified') for m,v in values.items()} for k,values in actual.items()}
    for k in result:
        for m,e in prepared.get('estimates',{}).get(k,{}).items():
            result[k].setdefault(m,(float(e['value']),'LSTM estimate' if 'lstm' in e.get('method','').lower() else 'Statistical estimate'))
        for m,e in prepared.get('forecasts',{}).get(k,{}).items():
            if allowed_projection(policy,k,m):
                result[k].setdefault(m,(float(e['value']),'LSTM forecast' if 'lstm' in e.get('method','').lower() else 'Statistical forecast/assumption'))
    return result

def render(repo, year=None, focus=None):
    values=dataset(repo);keys=list(SHORT) if focus not in SHORT else [focus]
    years=sorted({int(m[:4]) for k in keys for m in values[k]},reverse=True)
    if year not in years:year=years[0] if years else None
    options=''.join(f'<option value="{y}"{" selected" if y==year else ""}>{y}</option>' for y in years)
    source_options='<option value="">All sources</option>'+''.join(f'<option value="{k}"{" selected" if k==focus else ""}>{escape(SHORT[k])}</option>' for k in SHORT)
    headings=''.join(f'<th scope="col">{escape(SHORT[k])}<small>{escape(UNITS[k])}</small></th>' for k in keys)
    body=[]
    for month in [f'{year}-{m:02}' for m in range(1,13)] if year else []:
        cells=[]
        for key in keys:
            item=values[key].get(month)
            if item is None:cells.append('<td class="missing-value">—</td>');continue
            value,kind=item;value=value*100 if key=='stock' else value
            label='Actual' if kind=='Verified' else kind
            cells.append(f'<td><strong>{value:,.2f}</strong><small class="data-kind">{escape(label)}</small></td>')
        body.append(f'<tr><th scope="row">{escape(display_dates(month))}</th>{"".join(cells)}</tr>')
    definitions=''.join(f'<tr><th scope="row">{escape(SHORT[k])}</th><td>{escape(UNITS[k])}</td><td>{escape(provider)}. {escape(description)}</td></tr>' for k,_,_,provider,description in SERIES if k in keys)
    return f'''<h1>Collected market data</h1><p>Monthly values stored by Market Mirror, not the original provider files. Actual values are preferred. A dash means unavailable. Estimates and forecasts are labeled.</p><form class="viewer-filters" method="get" action="/data/view"><label>Year<select name="year">{options}</select></label><label>Source<select name="source">{source_options}</select></label><button>View data</button></form><div class="table-scroll"><table class="market-viewer"><thead><tr><th scope="col">Month</th>{headings}</tr></thead><tbody>{''.join(body)}</tbody></table></div><h2>Column guide</h2><div class="table-scroll"><table><thead><tr><th>Column</th><th>Unit</th><th>Meaning</th></tr></thead><tbody>{definitions}</tbody></table></div><p>Verified observations are provider data processed into monthly values. Historical estimates reconstruct missing observations; forecasts project future values. Neither is a published actual.</p>'''
