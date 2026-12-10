# /marketmirror/prepared_market.py
"""Sequential offline gap reconstruction and versioned, shared market projections."""
from datetime import datetime,timezone
from pathlib import Path
import hashlib,json,math,uuid
import numpy as np
import pandas as pd
import torch
from sqlalchemy import select,insert,update
from . import automation,gap_policy,gap_engine,five_series as five
from .config import ROOT
from .gaps import inflation_basis
from .sql import read
from .sql.schema import automation_settings
from .training_settings import TrainingSettings
from .forecast_policy import publication_policy, operational_endpoint
from .indicators import INDICATORS, change

ACTIVE='prepared_market_active'

def active(repo):
    if not hasattr(repo,'engine'):return {}
    return automation.load(repo,ACTIVE)

def snapshot_hash(data):return hashlib.sha256(json.dumps(data,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()

def market_rows(data):
    return [{'source':k,'region':gap_engine.CITY if k in gap_engine.LOCAL else 'US','month':m,'value':v} for k,s in data.items() for m,v in s.items()]

def read_projection_model(record):
    meta=record['metadata_json'];root=(ROOT/'runtime'/'models').resolve();w=(ROOT/record['artifact']).resolve();f=(ROOT/meta['training_data_path']).resolve()
    if not all(p.is_relative_to(root) and p.is_file() for p in (w,f)) or five.sha(w)!=meta.get('artifact_sha256') or five.sha(f)!=meta.get('training_data_sha256'):raise ValueError('Approved forecast model artifacts do not match frozen checksums')
    frozen=json.loads(f.read_text(encoding='utf8'));settings=TrainingSettings(**frozen['settings']);net=five.restore_net(len(frozen['features']),settings,torch.load(w,map_location='cpu',weights_only=True))
    _,a,_,_=five.prepare(market_rows(frozen['series']),frozen['features'][5:]);tr,va=frozen['split'];mean=np.array(meta['mean']);sd=np.array(meta['sd']);base=five.baseline(a,tr,meta.get('baseline_policy','legacy-zero-growth'))
    return net,settings,frozen,a,tr,va,mean,sd,base

def recursive(net,history,settings,mean,sd,methods,base,steps,actual=None):
    """One joint trajectory. Every next input uses the *selected* output for every series."""
    history=list(np.asarray(history,np.float64));out=[]
    if len(history)<settings.lookback:raise ValueError('Insufficient forecast context')
    with torch.no_grad():
        for i in range(steps):
            x=np.asarray(history[-settings.lookback:]);present=np.isfinite(x);inp=np.concatenate((np.where(present,(x-mean)/sd,0),present.astype(float)),axis=1)
            p=net(five.tensor_for(net,inp[None])).numpy()[0]*sd[:5]+mean[:5]
            chosen=np.array([p[j] if methods[k]=='lstm' else base[j] if methods[k]=='statistical' else np.nan for j,k in enumerate(five.TARGETS)])
            row=np.concatenate((chosen,np.full(len(mean)-5,np.nan)))
            if actual is not None:
                given=actual[i];row=np.where(np.isfinite(given),given,row)
            row[:5]=np.where(np.isfinite(row[:5]) & (row[:5]>-1),row[:5],np.nan)
            out.append(row[:5].copy());history.append(row)
    return np.asarray(out)

def qualified_methods(meta):
    out={};allowed={}
    for k in five.TARGETS:
        r=meta.get('methods',{}).get(k,{});d=(meta.get('downturn_evaluation') or {}).get('series',{}).get(k,{})
        limit=r.get('error_limit');allowed[k]=[]
        for name,flag in [('lstm','lstm_eligible'),('statistical','baseline_eligible')]:
            if r.get(flag) and d.get('coverage_passed') and d.get(name) is not None and limit is not None and d[name]<=limit:allowed[k].append(name)
        out[k]=r.get('method') if r.get('method') in allowed[k] else 'none'
    return out,allowed

def cumulative_backtest(net,a,settings,mean,sd,methods,base,va):
    evidence={}
    for h in (12,24):
        origins=list(range(max(va,settings.lookback),len(a)-h+1));errors={k:[] for k in five.TARGETS};refs={k:[] for k in five.TARGETS};invalid={k:0 for k in five.TARGETS}
        for i in origins:
            try:p=recursive(net,a[i-settings.lookback:i],settings,mean,sd,methods,base,h)
            except ValueError:continue
            predicted=np.prod(1+p,axis=0)-1;actual=np.prod(1+a[i:i+h,:5],axis=0)-1;reference=(1+base)**h-1
            for j,k in enumerate(five.TARGETS):
                if np.isfinite(actual[j]):
                    if np.isfinite(predicted[j]) and np.isfinite(reference[j]):errors[k].append(abs(predicted[j]-actual[j]));refs[k].append(abs(reference[j]-actual[j]))
                    else:invalid[k]+=1
        evidence[str(h)]={k:{'origins':len(errors[k]),'invalid_origins':invalid[k],'selected_error':float(np.mean(errors[k])) if errors[k] else None,'baseline_error':float(np.mean(refs[k])) if refs[k] else None} for k in five.TARGETS}
    return evidence

def path_check(path,a):
    """Reject recursive paths that repeatedly exceed observed annual stress bounds.
    Historical extremes are a screening guard, not a calibrated prediction interval.
    """
    bad=set();evidence={}
    for j,k in enumerate(five.TARGETS):
        hist=np.array([np.prod(1+a[i:i+12,j])-1 for i in range(len(a)-11) if np.isfinite(a[i:i+12,j]).all()]);annual=np.array([np.prod(1+path[i:i+12,j])-1 for i in range(0,len(path)-11,12)])
        if len(hist)<12 or not len(annual) or not np.isfinite(path[:,j]).all() or not np.isfinite(annual).all():bad.add(k);continue
        # Annual extremes plus a small tolerance; negative returns are not clipped.
        lo,hi=float(hist.min()),float(hist.max());margin=max(.02,(hi-lo)*.1)
        # Long-run annualized growth must remain within observed ten-year rolling CAGR envelope (when available).
        long=np.array([np.prod(1+a[i:i+120,j])**.1-1 for i in range(len(a)-119) if np.isfinite(a[i:i+120,j]).all()]);cagr=float(np.exp(np.log1p(path[:,j]).mean()*12)-1)
        failed=bool((annual<lo-margin).any() or (annual>hi+margin).any())
        if len(long):failed|=cagr<float(long.min())-.03 or cagr>float(long.max())+.03
        if failed:bad.add(k)
        evidence[k]={'historical_annual_min':lo,'historical_annual_max':hi,'projection_annual_min':float(annual.min()),'projection_annual_max':float(annual.max()),'projection_annualized':cagr,'annual_tolerance':margin,'historical_ten_year_cagr_min':float(long.min()) if len(long) else None,'historical_ten_year_cagr_max':float(long.max()) if len(long) else None,'ten_year_cagr_tolerance':.03,'passed':not failed}
    return bad,evidence

def forecast(data,estimates,record,progress=print,horizon=None):
    meta=record['metadata_json'];
    if meta.get('baseline_policy')!=five.BASELINE_POLICY:raise ValueError('Legacy zero-growth model must be retrained and independently tested under the new baseline policy')
    methods,allowed=qualified_methods(meta);net,settings,frozen,a,tr,va,mean,sd,base=read_projection_model(record)
    context={k:dict(data[k])|{m:e['value'] for m,e in estimates.get(k,{}).items() if m not in data[k]} for k in data}
    # Anchor at the earliest last observation. Where a series has already published
    # later months, keep its actual values in the shared trajectory rather than overwrite them.
    policy=publication_policy(data)
    if not policy['shared_through']:raise ValueError('Verified history is missing for one or more required series')
    ends={k:max(data[k]) for k in five.TARGETS};anchor=min(ends.values());latest=max(ends.values());start=pd.Period(anchor,'M');last=pd.Period(latest,'M')
    # Use calendar-period arithmetic for the common endpoint; an explicit smaller request is allowed.
    # Select the largest initial horizon for which every target has a complete held-out window.
    qualified_by_series={k:next((h for h in (24,12) if any(np.isfinite(a[i:i+h,j]).all() for i in range(va,len(a)-h+1))),0) for j,k in enumerate(five.TARGETS)}
    for k in methods:
        if not qualified_by_series[k]:methods[k]='none'
    if all(v=='none' for v in methods.values()):raise ValueError('No independently qualified forecast output has 12-month evidence')
    qualified=min(qualified_by_series[k] for k,v in methods.items() if v!='none')
    available=pd.Period(operational_endpoint(policy,qualified),'M').ordinal-last.ordinal
    horizon=available if horizon is None else min(horizon,available)
    if horizon<1 or horizon+last.ordinal-start.ordinal<12:raise ValueError('Shared forecast coverage is shorter than the existing 12-month stress screen; no projection published')
    dates=pd.period_range(start+1,last+horizon,freq='M').astype(str).tolist();features=frozen['features'];levels={k:context[k][anchor] for k in five.TARGETS if k!='stock' and anchor in context[k]}
    for k in five.TARGETS:
        if k!='stock' and k not in levels:methods[k]='none'
    def vector(m):
        prev=str(pd.Period(m,'M')-1);out=[]
        for k in features:
            v=context.get(k,{}).get(m,np.nan)
            if k in INDICATORS:
                before=context.get(k,{}).get(prev,np.nan);v=change(k,v,before) if np.isfinite(v) and np.isfinite(before) else np.nan
            elif k in five.TARGETS and k!='stock':
                before=context[k].get(prev,np.nan);v=v/before-1 if np.isfinite(before) and before>0 else np.nan
            out.append(v)
        return out
    history=np.array([vector(str(m)) for m in pd.period_range(start-settings.lookback+1,start,freq='M')]);actual=np.array([vector(m) for m in dates])
    # Require actual or explicitly reconstructed required seed inputs; no implicit zero fills.
    for j,k in enumerate(five.TARGETS):
        if not np.isfinite(history[:,j]).all():methods[k]='none'
    # Method qualification is frozen before generation; a failing long-range path may use
    # only a separately qualified baseline. Re-evaluate the entire trajectory after switching.
    switches=[];failed={k:'Missing qualification, coverage or verified seed' for k,v in methods.items() if v=='none'}
    for _ in range(12):
        if all(v=='none' for v in methods.values()):raise ValueError('No forecast output passed independent and trajectory checks')
        back=cumulative_backtest(net,a,settings,mean,sd,methods,base,va)
        bad=set()
        for h,records in back.items():
            for k,r in records.items():
                if methods[k]=='none':continue
                if int(h)<=qualified and (r['origins']<1 or r.get('invalid_origins',0)):bad.add(k)
                elif methods[k]=='lstm' and r['origins'] and r['selected_error']>r['baseline_error']:bad.add(k)
        try:
            path=recursive(net,history,settings,mean,sd,methods,base,len(dates),actual);stress_bad,stress=path_check(path,a);bad|={k for k in stress_bad if methods[k]!='none'}
        except ValueError:
            bad|={k for k,v in methods.items() if v=='lstm'};path=None;stress={}
        if not bad and path is not None:break
        for k in sorted(bad):
            progress(f'Forecast evidence {k}: method={methods[k]}, baseline monthly={base[five.TARGETS.index(k)]:.8g}, stress={stress.get(k)}, cumulative='+str({h:r[k] for h,r in back.items()}))
            if methods[k]=='lstm' and 'statistical' in allowed[k]:methods[k]='statistical';switches.append(k)
            else:failed[k]='Failed cumulative or stress checks';methods[k]='none'
    else:raise ValueError('No stable jointly qualified projection trajectory')
    projections={k:{} for k in data};stamp=datetime.now(timezone.utc).isoformat()
    for m,p in zip(dates,path):
        for j,k in enumerate(five.TARGETS):
            if methods[k]=='none':continue
            if k=='stock':v=float(p[j])
            else:
                v=context[k].get(m,levels[k]*(1+float(p[j])));levels[k]=v
            if m not in data[k] and m>ends[k]:
                if not math.isfinite(v) or (v<=0 and k!='stock'):raise ValueError('Invalid projection level')
                projections[k][m]={'value':v,'method':methods[k],'model':record['id'],'as_of':ends[k],'generated_at':stamp}
    # Explicit financial assumptions from verified data, prepared once, not presented as LSTM output.
    for k in ('rate15','rate30','cpi'):
        if not data[k]:continue
        end=max(data[k]);last_value=data[k][end];basis=inflation_basis(data[k]) if k=='cpi' else None
        if k=='cpi' and basis is None:raise ValueError('Insufficient verified CPI for inflation assumption')
        for m in pd.period_range(pd.Period(end,'M')+1,last+horizon,freq='M').astype(str):
            v=last_value*(1+basis[0])**((pd.Period(m,'M').ordinal-pd.Period(end,'M').ordinal)/12) if basis else last_value
            projections[k][m]={'value':v,'method':'Ten-year published CPI average assumption' if basis else 'Last published rate assumption','model':None,'as_of':end,'generated_at':stamp}
    progress(f'Prepared {horizon} months after {latest}; no user assumptions used')
    return projections,{'methods':methods,'fallbacks':switches,'unavailable_outputs':failed,'cumulative_holdout':back,'annual_stress_screen':stress,'horizon_months':horizon,'policy':policy,'published_through':str(last+horizon),'notice':'Ratio-limited projections, not validated long-range forecasts; only 12/24-month retrospective checks and historical stress bounds.'}

def preflight_candidate(repo,record,progress=print):
    """Read-only check of the actual publication pipeline before changing model state."""
    _,rows=repo.snapshot();data=gap_engine.observed_maps(rows)
    estimates,_=gap_engine.reconstruct(data,ROOT/'runtime'/'gap-models',gap_policy.load(repo),progress)
    projections,evidence=forecast(data,estimates,record,progress)
    if not any(projections.get(k) for k in five.TARGETS):raise ValueError('No qualified forecast outputs')
    return evidence

def prepare(repo,train_gaps=False,approve_gaps=False,epochs=1000,progress=print,reset_gaps=False,automatic_gaps=False,stop_requested=None):
    sources,rows=repo.snapshot();data=gap_engine.observed_maps(rows);policy=gap_policy.load(repo);folder=ROOT/'runtime'/'gap-models';results=[]
    if train_gaps or automatic_gaps:results=gap_engine.train_needed(data,folder,policy,300 if automatic_gaps else epochs,True if automatic_gaps else approve_gaps,progress,reset=reset_gaps,automatic=automatic_gaps,stop_requested=stop_requested,settings=automation.load(repo,"gap_training_settings"))
    estimates,gaps=gap_engine.reconstruct(data,folder,policy,progress);projections={k:{} for k in data};report={'gaps':gaps,'training':results,'forecast_policy':publication_policy(data)};model=next((m for m in repo.rows(read.model_rows()) if m['state']=='approved' and m['metadata_json'].get('protocol')=='five-v1' and m['metadata_json'].get('baseline_policy')==five.BASELINE_POLICY and m['metadata_json'].get('eligible') and m['metadata_json'].get('admin_tested')),None)
    if model:
        try:projections,report['forecast']=forecast(data,estimates,model,progress)
        except (ValueError,KeyError,OSError,RuntimeError) as exc:report['forecast']={'blocked':str(exc),**getattr(exc,'evidence',{})};progress('Forecast blocked: '+str(exc))
    else:report['forecast']={'blocked':'No independently tested approved five-output model'}
    previous=published(repo)
    report['new_actual_evaluation']=[{'series':k,'month':m,'previous_forecast':e['value'],'actual':data[k][m],'absolute_error':abs(data[k][m]-e['value'])} for k,values in previous.get('forecasts',{}).items() for m,e in values.items() if m in data[k] and m not in previous.get('verified',{}).get(k,{})]
    if model and report['forecast'].get('blocked'):
        repo.event('failed','Prepared market refresh blocked: '+report['forecast']['blocked'])
        if previous.get('model_id'):
            progress('Previous forecasts archived; publishing current verified and qualified reconstructed history only.')
    version=uuid.uuid4().hex;stamp=datetime.now(timezone.utc).isoformat();payload={'version':version,'created_at':stamp,'data_sha256':snapshot_hash(data),'verified':data,'estimates':estimates,'forecasts':projections,'model_id':model['id'] if model and any(projections.values()) else None,'report':report}
    # Single SQL transaction publishes the immutable version and active pointer together.
    # Store shared market values only; no personal inputs, financial results or network states.
    table=automation_settings
    with repo.engine.begin() as c:
        # Preserve versions for evaluation and rollback; update pointer only after successful write.
        c.execute(insert(table).values(key='market_'+version,payload=payload));found=c.execute(select(table.c.key).where(table.c.key==ACTIVE).with_for_update()).scalar_one_or_none()
        pointer={'version':version}
        if found:c.execute(update(table).where(table.c.key==ACTIVE).values(payload=pointer))
        else:c.execute(insert(table).values(key=ACTIVE,payload=pointer))
    report_dir=ROOT/'runtime'/'prepared'/version;report_dir.mkdir(parents=True,exist_ok=True);(report_dir/'PreparationSummary.json').write_text(json.dumps(report,indent=2,allow_nan=False),encoding='utf8');progress(f'Published market data version {version}');return payload

def published(repo):
    pointer=active(repo);version=pointer.get('version')
    if not version:return {}
    payload=automation.load(repo,'market_'+version)
    if payload.get('version')!=version:raise ValueError('Prepared market publication is incomplete')
    return payload
