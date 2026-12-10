# /marketmirror/expenses.py
"""Validated, reviewed published expense aggregates. No individual loan/household records."""
import csv, math
from urllib.parse import urlparse
from sqlalchemy import select,insert,delete
from .sql.schema import expense_rates
DEFAULTS={'closing':(.03,'fraction'),'selling':(.06,'fraction'),'tax':(.012,'fraction'),'maintenance':(.01,'fraction'),'insurance':(1800.,'USD/year'),'renter_insurance':(240.,'USD/year')}
def validate(row):
    item=row['item'];market=row['market'];year=int(row['year']);value=float(row['value']);unit=row['unit'];url=row['source_url']
    if item not in DEFAULTS or market not in ('San Diego, CA','California','US') or not 1900<=year<=2100:raise ValueError('Invalid expense key, market or year')
    if unit!=DEFAULTS[item][1] or not math.isfinite(value) or value<0 or (unit=='fraction' and value>.2) or (unit=='USD/year' and value>100000):raise ValueError('Invalid expense value or unit')
    if urlparse(url).scheme!='https' or not urlparse(url).hostname:raise ValueError('Published source HTTPS URL is required')
    return dict(market=market,item=item,year=year,value=value,unit=unit,source_url=url)
def import_csv(repo,path):
    with open(path,encoding='utf-8-sig',newline='') as f:rows=[validate(r) for r in csv.DictReader(f)]
    keys={(r['market'],r['item'],r['year']) for r in rows}
    if not rows or len(keys)!=len(rows):raise ValueError('Empty or duplicate expense records')
    from .backup_tools import backup
    backup()
    with repo.engine.begin() as c:
        for r in rows:
            c.execute(delete(expense_rates).where(expense_rates.c.market==r['market'],expense_rates.c.item==r['item'],expense_rates.c.year==r['year']))
            c.execute(insert(expense_rates).values(**r))
    return len(rows)
def defaults(repo,market,year):
    values={k:v[0] for k,v in DEFAULTS.items()}; provenance={k:{'label':'Assumption','source':'Illustrative prototype default','year':None,'unit':v[1]} for k,v in DEFAULTS.items()}
    if hasattr(repo,'engine'):
        rows=repo.rows(select(expense_rates).where(expense_rates.c.year==year,expense_rates.c.market.in_((market,'California','US'))))
        for r in sorted(rows,key=lambda r:('US','California',market).index(r['market'])):
            r=validate(r);k=r['item'];values[k]=r['value'];provenance[k]={'label':'Published aggregate','source':r['source_url'],'year':year,'market':r['market'],'unit':r['unit']}
    return values,provenance
