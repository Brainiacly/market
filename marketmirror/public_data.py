# /marketmirror/public_data.py
"""Public, read-only inventory of stored observations and model evidence."""
from html import escape
from collections import defaultdict
import pandas as pd
from .prepared_market import published
from . import gap_policy
from .forecast_policy import series_limit, publication_policy, allowed_projection, REQUIRED_SERIES, operational_endpoint
from .display_dates import display_dates
from .sql import read

CITY = 'San Diego, CA'
SERIES = (
    ('home', 'Home values', CITY, 'Zillow ZHVI', 'Earlier months may be reconstructed by independently qualified reconstruction methods. Unsupported gaps restrict comparisons.'),
    ('home_lower', 'Lower-tier home values', CITY, 'Zillow ZHVI', 'Typical value of lower-priced homes, not a listing price.'),
    ('home_upper', 'Upper-tier home values', CITY, 'Zillow ZHVI', 'Typical value of higher-priced homes, not a listing price.'),
    ('rent', 'Rental prices', CITY, 'Zillow ZORI', 'Earlier months may be reconstructed by independently qualified reconstruction methods. Unsupported gaps restrict comparisons.'),
    ('rate30', '30-year mortgage rates', 'US', 'Freddie Mac / FRED', 'Published weekly rates are averaged by month. Short gaps may be reconstructed in advance using approved LSTM gap models under the current limits.'),
    ('rate15', '15-year mortgage rates', 'US', 'Freddie Mac / FRED', 'Published weekly rates are averaged by month. Short gaps may be reconstructed in advance using approved LSTM gap models under the current limits.'),
    ('cpi', 'Consumer Price Index (CPI)', 'US', 'BLS / FRED', 'Historical gaps may be reconstructed by a validated LSTM. Future CPI assumptions are prepared from the newest complete ten-year annual CPI interval. Estimated values are excluded from training.'),
    ('stock', 'Stock market returns', 'US', 'Robert Shiller', 'Monthly returns are derived from prices and dividends. Short historical gaps are only estimated within configured limits; estimates are not used for model fitting.'),
    ('rent_cpi','U.S. rent CPI','US','BLS / FRED CUSR0000SEHA','Monthly national rent index; historical reconstruction proxy, not local Zillow rent.'),
    ('gas', 'U.S. regular gasoline prices', 'US', 'EIA / FRED GASREGW', 'Optional historical market input; monthly price change, not an added housing expense.'),
    ('dollar', 'Broad U.S. dollar index', 'US', 'Federal Reserve / FRED DTWEXBGS', 'Optional monthly exchange-rate index change; not a trading recommendation.'),
    ('treasury10', '10-year Treasury yield', 'US', 'Federal Reserve / FRED GS10', 'Optional monthly yield change in percentage points; not a mortgage-rate quote.'),
    ('fhfa', 'FHFA house price index', CITY, 'FHFA / FRED', 'Quarterly observations are repeated for their three constituent months, not independently measured each month. The verified index is a potential supporting input for independently tested gap models.'),
)


def h(value):
    return escape(str(value))


def coverage_detail(observed,estimates,forecasts):
    def ranges(values):
        blocks=[]
        for m in sorted(values):
            if not blocks or pd.Period(m,'M').ordinal-pd.Period(blocks[-1][-1],'M').ordinal!=1:blocks.append([])
            blocks[-1].append(m)
        return '; '.join(display_dates(b[0] if len(b)==1 else b[0]+' to '+b[-1]) for b in blocks) or 'None'
    groups={'Verified':observed,'LSTM historical estimates':{m:e for m,e in estimates.items() if 'lstm' in e.get('method','').lower()},'Statistical historical estimates':{m:e for m,e in estimates.items() if 'lstm' not in e.get('method','').lower()},'Forecasts / future assumptions':forecasts}
    return '<dl>'+''.join(f'<dt>{h(k)}: {len(v)} months</dt><dd>{h(ranges(v))}</dd>' for k,v in groups.items())+'</dl>'


def shared_coverage(prepared):
    policy=publication_policy(prepared.get('verified',{}));sets=[]
    for k in REQUIRED_SERIES:
        actual=prepared.get('verified',{}).get(k,{})
        estimates=prepared.get('estimates',{}).get(k,{})
        forecasts={m:e for m,e in prepared.get('forecasts',{}).get(k,{}).items() if allowed_projection(policy,k,m)}
        sets.append(set(actual)|set(estimates)|set(forecasts))
    common=sorted(set.intersection(*sets));blocks=[]
    for m in common:
        if not blocks or pd.Period(m,'M').ordinal-pd.Period(blocks[-1][-1],'M').ordinal!=1:blocks.append([])
        blocks[-1].append(m)
    return '<p><strong>Common prepared coverage (all required sources):</strong> '+h('; '.join(display_dates(b[0]+' to '+b[-1])+f' ({len(b)} months)' for b in blocks) or 'No complete shared months')+'. Dates are not a guarantee of a full comparison; selected loan and tier may differ.</p>'


def training_use(model, key):
    if model is None:
        return 'No model'
    features = model['metadata_json'].get('features')
    if features is None:
        return 'Inputs not recorded'
    return 'Used' if key in features else 'Not used'


def series_html(repo, spec, approved, latest, models, policy=None):
    key, name, region, provider, description = spec
    prepared=published(repo)
    observed = prepared['verified'].get(key,{}) if prepared else {r['month']: r['value'] for r in repo.rows(read.series(), dict(key=key, region=region))}
    policy = policy or gap_policy.load(repo)
    gaps = gap_policy.audit(observed,policy)
    estimates = prepared.get("estimates",{}).get(key,{})
    forecast_cap=publication_policy(prepared.get("verified",{}))
    forecasts={m:e for m,e in prepared.get("forecasts",{}).get(key,{}).items() if allowed_projection(forecast_cap,key,m) and m not in observed}
    estimates={m:e for m,e in estimates.items() if m not in observed}
    detail=coverage_detail(observed,estimates,forecasts)
    summary = 'No stored observations'
    years = '<p>No historical years are available from this series.</p>'
    if observed:
        first, last = min(observed), max(observed)
        summary = f'{first} to {last} · {len(observed):,} stored months'
        by_year = defaultdict(list)
        for month in pd.period_range(min(set(observed)|set(estimates))[:4]+'-01', last[:4]+'-12', freq='M').astype(str):
            by_year[month[:4]].append(month)
        rows = []
        for year, months in by_year.items():
            missing = [m for m in months if m not in observed]
            estimated = [m for m in missing if m in estimates]
            unavailable = [m for m in missing if m not in estimates]
            count = 12-len(missing)
            status = 'Complete' if count == 12 else 'Partial' if count else 'No stored data'
            rows.append(f'<tr><th scope="row">{year}</th><td>{count}/12 · {status}</td><td>{h(display_dates(", ".join(estimated) or "—"))}</td><td>{h(display_dates(", ".join(unavailable) or "—"))}</td></tr>')
        blocked = ''.join(f'<li>{h(display_dates(m))}: {h("; ".join(reasons))}</li>' for m,reasons in gaps.items() if reasons)
        years = f'<p>Months before {h(display_dates(first))} or after {h(display_dates(last))} are outside this stored range. The first and last calendar years may be incomplete.</p><div class="coverage-table-wrap"><table><thead><tr><th>Year</th><th>Stored months</th><th>Prepared historical estimates</th><th>Unavailable months</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>'
        if blocked:years+='<details><summary>Why some gaps cannot be estimated</summary><ul>'+blocked+'</ul></details>'
    if key in REQUIRED_SERIES:
        limit=series_limit(observed,key)
        summary+=f' · {limit["continuous_months"]} continuous verified months; potential future limit {limit["limit_months"]} months (before shared limit and testing)'
    trained_count = sum(training_use(m,key)=='Used' for m in models)
    return f'<article class="coverage-item"><h3>{h(name)}</h3><p class="coverage-provider">{h(provider)} · {h(region)}</p><p><strong>{h(display_dates(summary))}</strong></p><p>Active model: {training_use(approved,key)} · Latest dated training: {training_use(latest,key)} · Saved runs with recorded use: {trained_count}</p><p>{h(description)}</p>{detail}<details><summary>View available years and missing months</summary>{years}</details></article>'


def model_html(model, label):
    if model is None:
        return f'<article><h3>{h(label)}</h3><p>No model available.</p></article>'
    meta = model['metadata_json']
    features = meta.get('features') or []
    names = [name for key,name,*_ in SERIES if key in features]
    coverage=meta.get('training_coverage') or {}
    excluded=coverage.get('excluded',{})
    missing=coverage.get('missing',{})
    if coverage:
        details=f'<p>{coverage.get("sequences",0)} usable sequences; {coverage.get("used",0)} verified observation months used across training, validation and testing.</p><details><summary>Months missing or excluded from this model ({len(excluded)})</summary><p>These months were not used in any usable sequence. Missing values are not added to historical records.</p><ul>'+''.join(f'<li>{h(display_dates(m))}: {h(reason)}</li>' for m,reason in sorted(excluded.items()))+'</ul><p>Missing by selected source:</p><ul>'+''.join(f'<li>{h(key)}: {h(display_dates(", ".join(dates) or "None"))}</li>' for key,dates in missing.items())+'</ul></details>'
    else:details='<p>Exact excluded months were not recorded for this older model.</p>'
    preflight=meta.get('input_preflight') or {}
    if preflight.get('excluded'):
        details+='<p>Optional inputs left out to keep verified training and testing coverage: '+h(', '.join(next((name for key,name,*_ in SERIES if key==k),k) for k in preflight['excluded']))+'. Published data is still available for comparisons.</p>'
    if meta.get('missing_test_months'):
        details+='<details><summary>Test months without usable inputs ('+str(len(meta['missing_test_months']))+')</summary><p>'+h(display_dates(', '.join(meta['missing_test_months'])))+'</p></details>'

    return f'<article><h3>{h(label)}</h3><p>{h(model["id"])} · {h(model["state"])}</p><dl><dt>Input data period</dt><dd>{h(display_dates(meta.get("first_month","Not recorded")))} to {h(display_dates(meta.get("last_month","Not recorded")))}</dd><dt>Training (weight fitting) through</dt><dd>{h(display_dates(meta.get("train_through","Not recorded")))}</dd><dt>Validation through</dt><dd>{h(display_dates(meta.get("validation_through","Not recorded")))}</dd><dt>Input series</dt><dd>{h(", ".join(names) or "Not recorded")}</dd></dl>{details}</article>'


def model_performance(repo,approved):
    if approved is None:return '<section class="panel"><h2>How accurate are the forecasts?</h2><p>No model has been deployed yet. Test results will appear here after a model is approved.</p></section>'
    meta=approved['metadata_json']
    if meta.get('protocol')=='five-v1':
        def num(v):return f'{v:.3f}' if v is not None else 'Unavailable'
        return '<section class="panel"><h2>How accurate are the forecasts?</h2><p>Both methods use the same held-out period. Lower error is better.</p><table><tr><th>Series</th><th>LSTM error</th><th>Statistical error</th><th>Selected</th></tr>'+''.join(f'<tr><td>{h(k)}</td><td>{num(v["lstm_error"])}</td><td>{num(v["baseline_error"])}</td><td>{h(v["method"])}</td></tr>' for k,v in meta['methods'].items())+'</table><p>'+h(meta.get('range_note',''))+'</p></section>'
    metrics=meta.get('metrics') or [];baseline=meta.get('baseline') or []
    labels=('Home prices','Rent','Stock returns')
    rows=''.join(f'<tr><th scope="row">{label}</th><td>{metrics[i]:.3f}</td><td>{baseline[i]:.3f}</td><td>{"Pass" if metrics[i]<baseline[i] else "Fail"}</td></tr>' for i,label in enumerate(labels) if len(metrics)>i and len(baseline)>i)
    test='<div class="coverage-table-wrap"><table><thead><tr><th>Prediction</th><th>Model error</th><th>Simple forecast error</th><th>Result</th></tr></thead><tbody>'+rows+'</tbody></table></div>' if rows else '<p>Test errors were not recorded for this older model.</p>'
    actual={key:{r['month']:r['value'] for r in repo.rows(read.series(),dict(key=key,region=CITY if key in ('home','rent') else 'US'))} for key in ('home','rent','stock')}
    forecast=sorted(repo.rows(read.forecast_rows(),dict(version=approved['id'],city=CITY)),key=lambda r:r['month'])
    matches=[]
    for r in forecast:
        m=r['month'];cells=[];any_actual=False
        for key in ('home','rent','stock'):
            if m not in actual[key]:cells.append('<td>Not published</td>');continue
            any_actual=True;v=actual[key][m]
            if key=='stock':cells.append(f'<td>{r[key]*100:.2f}% / {v*100:.2f}%</td>')
            else:cells.append(f'<td>${r[key]:,.0f} / ${v:,.0f}</td>')
        if any_actual:matches.append('<tr><th scope="row">'+h(display_dates(m))+'</th>'+''.join(cells)+'</tr>')
    monitoring='<p>No published actual values have arrived for this model’s forecast months yet.</p>' if not matches else '<p>Each cell shows the saved forecast first and the published result second. A missing actual value is not estimated for this check.</p><div class="coverage-table-wrap"><table><thead><tr><th>Month</th><th>Home: forecast / actual</th><th>Rent: forecast / actual</th><th>Stocks: forecast / actual</th></tr></thead><tbody>'+''.join(matches)+'</tbody></table></div>'
    return '<section class="panel"><h2>How accurate are the forecasts?</h2><p>Lower error is better. Home and rent errors are percentages of actual values. Stock errors are percentage points. These are past tests, not a promise about the future.</p>'+test+'<h3>Predictions compared with published results</h3>'+monitoring+'</section>'


def inventory(repo, models):
    approved = next((m for m in models if m['state']=='approved'), None)
    dated = [m for m in models if m['metadata_json'].get('trained_at')]
    latest = max(dated, key=lambda m: str(m['metadata_json']['trained_at']), default=None)
    policy = gap_policy.load(repo)
    cards = ''.join(series_html(repo, spec, approved, latest, models, policy) for spec in SERIES)
    prepared=published(repo);limit=publication_policy(prepared.get('verified',{}));dates=sorted({m for k,values in prepared.get('forecasts',{}).items() for m in values if allowed_projection(limit,k,m)})
    forecast_text=f'{dates[0]} to {dates[-1]} ({len(dates)} policy-permitted stored forecast months)' if dates else 'No approved forecast months published under the prepared-market protocol.'
    history = ''.join(model_html(m,'Saved run') for m in sorted(models,key=lambda m: str(m['metadata_json'].get('trained_at','')),reverse=True))
    projection_info=prepared.get('report',{}).get('forecast',{});actual_methods=projection_info.get('methods',{});prepared_info=('<p>Published dataset: '+h(prepared['version'])+' · '+h(display_dates(prepared['created_at']))+'. Prepared projection methods: '+h(', '.join(k+': '+v for k,v in actual_methods.items()) or 'No published projection')+'.</p>') if prepared else '<p>No prepared dataset yet; legacy forecast rows are not used.</p>'
    return model_performance(repo,approved)+prepared_info+shared_coverage(prepared)+f'''<section class="panel" id="model-coverage"><h2>What has been trained?</h2><p>Historical input coverage, weight-fitting dates and forecast coverage are different. A new model must pass tests and be deployed before visitors can use it.</p><div class="coverage-models">{model_html(approved,'Active forecasting model')}{model_html(latest,'Latest dated training run')}</div><p><strong>Approved forecast coverage:</strong> {h(display_dates(forecast_text))}. Forecasts are estimates, not published history.</p><details><summary>All saved training runs ({len(models)})</summary><p>Older models may lack recorded input dates or feature lists.</p><div class="coverage-models">{history}</div></details></section>
<section class="panel" id="data-coverage"><h2>Historical data availability by source</h2><p>These ranges come from the observations currently stored in Market Mirror for the public comparison region. They are not the entire provider archive. Open a series to see each calendar year and the exact unavailable months. A stored month is not necessarily used for training.</p><div class="coverage-grid">{cards}</div></section>
<section class="panel"><h2>What happens when data is missing?</h2><p>Raw observations remain intact. Historical gaps are reconstructed in advance by independently tested LSTM or statistical reconstruction methods and stored separately; no estimated observations are used as training targets or inputs. Public comparisons never execute a neural network. Unsupported gaps are not fabricated. The current limits per source are {h(policy.text())} Training uses verified sequences from every usable period; sequences do not jump over missing months. The model needs ten years of published home values before it can go live. It can learn with less data. Long or unsupported gaps restrict only comparisons that require those missing values.</p><p>Historical comparisons require published or supported estimated home values, rent, stock returns, CPI and the selected starting mortgage rate. The stored-observation tables show verified source coverage, not estimated extensions. Future comparisons require published, versioned projections. Initial operational future limit is 24 months from the common verified endpoint. The absolute ceiling is 15 months per 12 continuous verified historical months, at most 180 future months per series and the earliest required-series endpoint. Estimates do not count. Model validation is still required; long-range accuracy has not been established. See <a href="/learn#topic-sources">data sources and limitations</a>.</p></section>'''
