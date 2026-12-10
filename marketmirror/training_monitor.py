# /marketmirror/training_monitor.py
"""Read-only status summaries for the two independent admin panels."""
import re
from html import escape
import pandas as pd
from .display_dates import display_dates
from .pipeline import CITY, REQUIRED_FEATURES, OPTIONAL_FEATURES, prepare, training_coverage, evaluation_policy, training_preflight
from . import gap_policy
from .forecast import split_indices

SOURCES={'home':'Middle-tier home values','home_lower':'Lower-tier home values','home_upper':'Upper-tier home values','rent':'Rental prices','stock':'Stock total returns','rate30':'30-year mortgage rate','rate15':'15-year mortgage rate','cpi':'Consumer Price Index','fhfa':'FHFA house price index','rent_cpi':'U.S. rent CPI (historical proxy)','gas':'Gasoline prices','dollar':'Broad U.S. dollar index','treasury10':'10-year Treasury yield'}
STAMP=r'\d{4}-\d{2}-\d{2}T\S+'
START=re.compile(r'(?m)^(?:'+STAMP+r' )?Pipeline started: (\w+)(?:; ('+STAMP+r'))?[^\n]*')
PREFIX=re.compile(r'(?m)^'+STAMP+r' ')
EPOCH=re.compile(r'Epoch (\d+)/(\d+): training loss ([\d.]+); validation loss ([\d.]+)')
DATA=re.compile(r'^(Checking|LOADED|UNCHANGED|FAILED|REVIEW) (\w+)(?:: (.*))?$')

def readable(value):return escape(display_dates(value))

def runs(content,channel):
    markers=list(START.finditer(content))
    if not markers:return [] if not content.strip() or content=='No report yet.' else [dict(channel=channel,action='unknown',stamp='',text=PREFIX.sub('',content))]
    return [dict(channel=channel,action=m[1],stamp=m[2] or '',text=PREFIX.sub('',content[m.end():markers[i+1].start() if i+1<len(markers) else len(content)])) for i,m in enumerate(markers)]

def latest(logs,actions):
    choices=[r for channel,content in logs.items() for r in runs(content,channel) if r['action'] in actions]
    return max(reversed(choices),key=lambda r:r['stamp'],default=None)

def failures(text):return [line.strip() for line in text.splitlines() if line.strip().startswith(('Pipeline failed:','Pipeline incomplete:','Model testing failed:','FAILED '))]

def error_history(logs):
    entries=[]
    for channel,content in logs.items():
        for run in runs(content,channel):
            if failures(run['text']) or 'Traceback (most recent call last)' in run['text']:
                lines=[line for line in run['text'].splitlines() if not EPOCH.search(line)]
                entries.append((run['stamp'],f'{channel.title()} · {run["action"]} · {run["stamp"] or "Time not recorded"}\n'+'\n'.join(lines)))
    return '\n\n'.join(entry for _,entry in sorted(entries,reverse=True)) or 'No pipeline errors recorded.'

def training_body(run,active=False):
    if not run:return '<p class="monitor-state">Not started</p><p>Train a new model to see its progress here.</p>'
    text=run['text'];matches=list(EPOCH.finditer(text));lines=text.splitlines()
    errors=[e for e in failures(text) if e.startswith(('Pipeline failed:','Pipeline incomplete:'))]
    candidate=next((l for l in reversed(lines) if l.startswith('Candidate ') and ' saved.' in l),'')
    finish=next((l for l in reversed(lines) if l.startswith('Pipeline finished:')),'')
    failed=bool(errors or ('Traceback (most recent call last)' in text and not finish))
    if failed:
        label='Training failed';detail=errors[-1] if errors else 'Process failed. See error log.'
        if not matches:detail='Training stopped before the first epoch. '+detail
    elif finish:
        label='Training stopped safely' if 'Stop requested.' in text else 'Training complete' if candidate or 'candidate saved' in finish else 'Training skipped';detail=candidate or finish
    elif active:
        label='Training in progress' if matches else 'Preparing training data';detail='Evaluating or saving the candidate…' if matches and (int(matches[-1][1])>=int(matches[-1][2]) or 'Early stopping' in text) else 'The selected model is being processed.'
    else:label='Training interrupted or awaiting status';detail='No completion record or active process was confirmed.'
    origin='Manual' if run['channel']=='manual' else 'Automatic'
    body=f'<p class="monitor-state">{label}</p><p>{origin} · {readable(run["stamp"] or "Start time unavailable")}</p><p>{readable(detail)}</p>'
    if matches:
        current=matches[-1];best=min(matches,key=lambda m:float(m[4]));epoch,total=int(current[1]),int(current[2])
        body+=f'<progress max="{total}" value="{epoch}" aria-label="Epoch budget"></progress><dl class="monitor-metrics"><dt>Epoch</dt><dd>{epoch:,} / {total:,}</dd><dt>Training loss</dt><dd>{current[3]}</dd><dt>Validation loss</dt><dd>{current[4]}</dd><dt>Best observed validation</dt><dd>best epoch {best[1]} · {best[4]}</dd></dl>'
    for prefix in ('Training session ','Checkpoint recovery ','Early stopping','Resumed checkpoint'):
        line=next((l for l in reversed(lines) if l.startswith(prefix)),None)
        if line:body+=f'<p>{readable(line)}</p>'
    if finish and candidate:body+='<p><a href="/admin?refresh=results#admin-deployment" target="_parent">Go to model tests</a></p>'
    if failed:body+='<p><a class="monitor-error" href="/admin/logs/errors" target="_blank" rel="noopener">Open error log ↗</a></p>'
    return body+f'<p><a href="/admin/logs/{run["channel"]}" target="_blank" rel="noopener">Full training log ↗</a></p>'

def readiness_body(repo,logs,optional,lookback=24,policy_version=None,five=False):
    sources,rows=repo.snapshot();source_map={r['key']:r for r in sources};observed={key:set() for key in SOURCES}
    for row in rows:
        key=row['source'];region=CITY if key in ('home','home_lower','home_upper','rent','fhfa') else 'US'
        if key in observed and row['region']==region:observed[key].add(row['month'])
    run=latest(logs,('all','refresh'));states={}
    for attempt in sorted([item for channel,content in logs.items() for item in runs(content,channel) if item['action'] in ('all','refresh')],key=lambda item:item['stamp']):
        for line in attempt['text'].splitlines():
            match=DATA.match(line)
            if match:states[match[2]]=(match[1],match[3] or '')
    labels={'Checking':'Checking…','LOADED':'Updated','UNCHANGED':'Already current','FAILED':'Update failed; prior data retained','REVIEW':'Review required; prior data retained'}
    from .prepared_market import published
    from .public_data import coverage_detail,shared_coverage
    from .forecast_policy import publication_policy,allowed_projection
    prepared=published(repo);cap=publication_policy(prepared.get('verified',{}))
    table=''
    for key,label in SOURCES.items():
        dates=sorted(observed[key]);record=source_map.get(key);interval=f'{readable(dates[0])} to {readable(dates[-1])}' if dates else 'No verified observations'
        gaps=len(pd.period_range(dates[0],dates[-1],freq='M'))-len(dates) if dates else 0
        code,reason=states.get(key,('', ''));state=labels.get(code,'Stored' if dates else 'Unavailable')
        estimates={m:e for m,e in prepared.get('estimates',{}).get(key,{}).items() if m not in observed[key]}
        forecasts={m:e for m,e in prepared.get('forecasts',{}).get(key,{}).items() if m not in observed[key] and allowed_projection(cap,key,m)}
        def span(v):
            return f'{len(v)} months · {readable(min(v))} to {readable(max(v))}' if v else 'None'
        lstm={m:e for m,e in estimates.items() if 'lstm' in e.get('method','').lower()};stat={m:e for m,e in estimates.items() if m not in lstm}
        error=f'<small class="download-error">{escape(reason)}</small>' if code in ('FAILED','REVIEW') and reason else ''
        checked=readable(record['retrieved_at']) if record else 'Not downloaded'
        table+=f'<tr><th scope="row">{label}</th><td><strong>{escape(state)}</strong>{error}<small>Last verified: {checked}</small></td><td><strong>{len(dates)} months</strong><small>{interval}</small>{f"<small>{gaps} missing</small>" if gaps else ""}</td><td>LSTM: {span(lstm)}<small>Statistical: {span(stat)}</small></td><td>{span(forecasts)}</td></tr>' 
    selected=(('home','home_lower','home_upper','rent','stock') if five else REQUIRED_FEATURES)+tuple(key for key in OPTIONAL_FEATURES if key in optional)
    policy=gap_policy.load(repo)
    details=''
    try:
        if five:
            from .five_series import prepare as prepare_five,split,TARGETS
            import numpy as np
            months,a,series,features=prepare_five(rows,optional);tr,va=split(a,lookback)
            summary=f'Five-output data readiness: {len(months)} calendar months; {lookback}-month memory. Approval still requires independent tests.'
            details='<p>Fitting through '+readable(months[tr-1])+'; validation through '+readable(months[va-1])+'; independent test through '+readable(months[-1])+'.</p><ul>'+''.join(f'<li>{SOURCES[k]}: {len(series[k])} verified observations; {int(np.isfinite(a[lookback:tr,j]).sum())} fitting targets; {int(np.isfinite(a[va:,j]).sum())} test targets</li>' for j,k in enumerate(TARGETS))+'</ul>'
        else:
            months,values,series,_=prepare(repo,optional)
            protocol=evaluation_policy(series) if policy_version else None
            coverage=training_coverage(series,months,values,lookback,protocol)
            ready=coverage['sequences']>=5
            if ready:
                try:split_indices(values,lookback,{'months':months,**({'evaluation_policy':protocol} if protocol else {})})
                except ValueError:ready=False
            summary=f'{"Ready to train" if ready else "Not enough training sequences"}: {coverage["sequences"]} usable sequences; {coverage["changes"]} verified monthly changes; {lookback}-month memory.'
            details='<details><summary>Months missing or excluded from training</summary><ul>'+''.join(f'<li>{readable(m)}: {escape(reason)}</li>' for m,reason in coverage['excluded'].items())+'</ul></details>'
            if protocol:
                audit=training_preflight(repo,optional,lookback)
                details+=f'<p>Fixed test coverage: {audit["requested"]["test"]} of {audit["expected"]} months; recommended inputs support {audit["recommended"]["test"]} months.</p>'
                details+='<p>New-model test dates are fixed before memory or optional inputs are chosen. Older saved models retain their original evaluation rules.</p>'
            details+='<p>Training / validation / test periods: '+ '; '.join(f'{name}: {readable(info["first"])} to {readable(info["last"])} ({info["sequences"]} sequences)' for name,info in coverage['split'].items())+'</p>'
    except ValueError as exc:summary='Not ready: '+str(exc)
    details+='<p>Analysis-only estimation limits: '+escape(policy.text())+'</p>'
    for key in selected:
        missing=gap_policy.audit(observed[key],policy)
        if missing:details+=f'<details><summary>{SOURCES[key]}: {len(missing)} missing months</summary><ul>'+''.join(f'<li>{readable(m)}: {escape("; ".join(reasons) or "Within gap limits; estimation requires a supported method")}</li>' for m,reasons in missing.items())+'</ul></details>'
    body=f'<p class="monitor-state">{escape(summary)}</p><p>Saved training inputs: {escape(", ".join(SOURCES[k] for k in selected))}. Readiness checks data coverage, not model approval or architecture compatibility.</p>'
    if run:body+=f'<p>Last download attempt: {readable(run["stamp"] or "Time not recorded")}.</p>'
    body+='<div class="table-scroll"><table class="readiness-table"><thead><tr><th>Source</th><th>Update status (UTC)</th><th>Verified history</th><th>Historical estimates</th><th>Future values</th></tr></thead><tbody>'+table+'</tbody></table></div>'
    if prepared:
        count=sum(len(v) for v in prepared.get('estimates',{}).values())
        future=sum(allowed_projection(cap,k,m) for k,v in prepared.get('forecasts',{}).items() for m in v)
        body+=f'<p>Published dataset {escape(prepared.get("version", "")[:8])}: {count} historical estimates · {future} future values across all series. Forecast model: {escape(str(prepared.get("model_id") or "None")[:8])}.</p>'
    body+=shared_coverage(prepared)+details
    if any(code=='FAILED' for code,_ in states.values()) or (run and failures(run['text'])):body+='<p><a class="monitor-error" href="/admin/logs/errors" target="_blank" rel="noopener">Open error log ↗</a></p>'
    return body


def test_body(run):
    if not run:return '<p class="monitor-state">Not tested yet</p><p>Choose a saved model below to start its tests.</p>'
    lines=run['text'].splitlines()
    done=next((l for l in reversed(lines) if l.startswith('Model tests complete:')),None)
    failed=next((l for l in reversed(lines) if l.startswith('Model testing failed:')),None)
    stage=next((l for l in reversed(lines) if l.startswith('Testing ')),None)
    if failed:label='Testing stopped';detail=failed
    elif done:label='Testing complete';detail='All required model checks passed.' if 'All model tests passed' in done else 'The checks finished, but this model is not ready to deploy. Refresh model results below to see what needs improvement.'
    elif 'Pipeline finished:' in run['text']:label='Testing complete';detail='Refresh results.'
    else:label='Test started — check latest progress';detail=stage or 'Opening the saved model.'
    error_link=' · <a href="/admin/logs/errors" target="_blank" rel="noopener">Error log</a>' if failed else ''
    match=re.search(r'Testing (\d+)/(\d+):',stage or '')
    bar=f'<progress max="{match[2]}" value="{match[1]}" aria-label="Test stage"></progress>' if match and not (done or failed) else ''
    return f'<p class="monitor-state">{label}</p>{bar}<p>{readable(detail)}</p><p><form method="get" action="/admin#admin-deployment" target="_parent"><input type="hidden" name="refresh" value="results"><button type="submit">Refresh model results</button></form>{error_link}</p>'
