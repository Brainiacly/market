# /marketmirror/pipeline.py
"""Verified observations -> chronological training -> versioned candidate and forecasts."""
import hashlib
import json
import os
from uuid import uuid4
from datetime import datetime, timezone
from filelock import FileLock
import numpy as np
import pandas as pd
import torch
from .config import ROOT
from .forecast import train,predict,window_indices,ForecastNet,evaluate_holdout,split_indices,horizon_diagnostics
from .maintenance import refresh
from .sql import read
from .training_settings import TrainingSettings
from .checkpoints import CheckpointStore, atomic_write
from . import training_sessions, gap_policy
from .initialization import new_seed

CITY='San Diego, CA'
REQUIRED_FEATURES=('home','rent','stock')
from .indicators import INDICATORS
OPTIONAL_FEATURES={'rate30':'30-year mortgage rate','rate15':'15-year mortgage rate','cpi':'Consumer Price Index',**{k:v[0] for k,v in INDICATORS.items()}}

def select_features(optional=()):
    if any(key not in OPTIONAL_FEATURES for key in optional): raise ValueError('Unknown training feature')
    return REQUIRED_FEATURES+tuple(key for key in OPTIONAL_FEATURES if key in optional)


def selected_series(rows,optional=()):
    return {key:{r['month']:r['value'] for r in rows if r['source']==key and r['region']==(CITY if key in ('home','rent') else 'US')} for key in select_features(optional)}

def prepare(repo,optional=()):
    sources,rows=repo.snapshot()
    features=select_features(optional)
    series=selected_series(rows,optional)
    common=sorted(set.intersection(*(set(v) for v in series.values())))
    pairs=[(a,b) for a,b in zip(common,common[1:]) if pd.Period(b,'M').ordinal-pd.Period(a,'M').ordinal==1]
    if not pairs:
        counts=', '.join(f'{k}: {len(v)} months' for k,v in series.items())
        raise ValueError(f'Only {len(common)} common months and no adjacent monthly pairs. {counts}')
    months=[pairs[0][0]]+[b for a,b in pairs]
    values=np.asarray([[series[key][b] if key=='stock' else series[key][b]/series[key][a]-1 for key in features] for a,b in pairs],dtype=np.float32)
    return months,values,series,{s['key']:s['sha256'] for s in sources}


def evaluation_policy(series):
    """Use required published target dates only, not selected optional inputs or memory."""
    common=sorted(set.intersection(*(set(series[k]) for k in REQUIRED_FEATURES)))
    dates=[b for a,b in zip(common,common[1:]) if pd.Period(b,'M').ordinal-pd.Period(a,'M').ordinal==1]
    if len(dates)<5:raise ValueError('Not enough verified required observations for independent testing')
    tr=int(len(dates)*.6);va=int(len(dates)*.8)
    declines=[]
    for i in range(60,va-5):
        block=dates[i:i+6];prev=str(pd.Period(block[0],'M')-1)
        if pd.Period(block[-1],'M').ordinal-pd.Period(prev,'M').ordinal!=6 or prev not in series['home']:continue
        change=series['home'][block[-1]]/series['home'][prev]-1
        if change<0:declines.append((change,block))
    downturn=min(declines,key=lambda x:x[0])[1] if declines else []
    return {'version':2,'downturn_months':downturn,'train_through':dates[tr-1],'validation_through':dates[va-1],
            'test_months':dates[va:],'stock_baseline':float(np.mean([series['stock'][m] for m in dates[:tr]]))}


def training_coverage(series,months,values,lookback,policy=None):
    """Explain exactly which verified months can enter each chronological sequence."""
    features=list(series)
    if not all(series.values()):
        return {'missing_series':[k for k,v in series.items() if not v], 'missing':{}, 'excluded':{}, 'sequences':0,'changes':0,'split':{},'used':0}
    start=max(min(v) for v in series.values());end=min(max(v) for v in series.values())
    calendar=[str(m) for m in pd.period_range(start,end,freq='M')] if start<=end else []
    missing={k:[m for m in calendar if m not in v] for k,v in series.items()}
    indices=window_indices(values,lookback,{'months':months}) if months else np.array([],dtype=int)
    tr=int(len(indices)*.6);va=int(len(indices)*.8)
    if policy:
        dates=np.asarray(months[1:])[indices];keep=(dates<=policy['validation_through']) | np.isin(dates,policy['test_months']);indices=indices[keep];dates=dates[keep];tr=int(np.sum(dates<=policy['train_through']));va=int(np.sum(dates<=policy['validation_through']))
    used=set();split={}
    for name,group in [('Training',indices[:tr]),('Validation',indices[tr:va]),('Testing',indices[va:])]:
        if len(group):
            for i in group:
                dates=months[i-lookback+1:i+2]
                used.update(dates)
                used.add(str(pd.Period(dates[0],'M')-1))
            split[name]={'first':months[int(group[0])+1],'last':months[int(group[-1])+1],'sequences':len(group)}
    changes=set(months[1:]);excluded={}
    for m in calendar:
        if m in used:continue
        absent=[k for k in features if m not in series[k]]
        prev=str(pd.Period(m,'M')-1)
        prior=[k for k in features if prev not in series[k]]
        if absent:reason='Missing verified '+', '.join(absent)
        elif m not in changes:reason='No preceding verified month for '+', '.join(prior) if prior else 'First observation; no monthly change'
        else:reason='Too close to a gap or too short for the selected memory length'
        excluded[m]=reason
    return {'missing_series':[], 'missing':missing,'excluded':excluded,'sequences':len(indices),'changes':len(values),'split':split,'used':len(used),'first':start,'last':end}


def forecast_seed(series,months,values,lookback,policy=None):
    """Fill at most one interior month of optional predictors for inference only.

    Required home/rent/stock targets must be published. No estimated rows are
    passed to the optimizer or independent tests. Never extrapolate a missing tail.
    """
    policy=policy or gap_policy.GapPolicy()
    anchor,history=forecast_context(months,values,lookback)
    features=list(series);latest=min(max(s) for s in series.values())
    if latest<=anchor:return anchor,history,[]
    dates=[str(m) for m in pd.period_range(end=latest,periods=lookback+1,freq='M')]
    filled={k:dict(v) for k,v in series.items()};estimates=[]
    from .gaps import bounded_linear
    for key in features:
        if key in OPTIONAL_FEATURES:
            for m,e in bounded_linear(series[key],key,max_gap=policy.consecutive,policy=policy).items():
                if m in dates:filled[key][m]=e['value'];estimates.append(dict(month=m,**e))
    if any(m not in filled[k] for m in dates for k in features):return anchor,history,[]
    result=np.asarray([[filled[k][b] if k=='stock' else filled[k][b]/filled[k][a]-1 for k in features] for a,b in zip(dates,dates[1:])],dtype=np.float32)
    return latest,result,estimates


def forecast_context(months,values,lookback):
    """Use the newest complete memory block; no synthetic observations or gap bridging."""
    dates=np.asarray(months[1:],dtype='datetime64[M]').astype('int64')
    for end in range(len(dates)-1,lookback-2,-1):
        if dates[end]-dates[end-lookback+1]==lookback-1:
            return months[end+1],values[end-lookback+1:end+1]
    raise ValueError('No complete forecast memory block. Reduce memory or deselect optional inputs.')



def assess_downturn(values,months,epochs,progress,settings=None,policy=None,seed=None):
    """Independent chronological backtest on a past declining six-month housing period.
    The separate backtest model sees only months before the evaluation window.
    """
    options=(settings or TrainingSettings()).train_kwargs(epochs)
    if seed is not None:options['seed']=seed
    fixed=(policy or {}).get("downturn_months")
    if fixed is not None:
        starts=[months.index(fixed[0])-1] if fixed and fixed[0] in months else []
    else:starts=range(len(values)-6,max(60,options["lookback"]+5),-1)
    for start in starts:
        if start<options["lookback"] or start+6>=len(months):continue
        if fixed is not None and months[start+1:start+7]!=fixed:continue
        actual=values[start:start+6]
        # A six-month test and the forecast seed must be consecutive.
        span=months[start-options['lookback']+1:start+7]
        if pd.Period(span[-1],'M').ordinal-pd.Period(span[0],'M').ordinal!=len(span)-1:continue
        if np.prod(1+actual[:,0])>=1:continue
        past=values[:start]
        if len(window_indices(past,options['lookback'],{'months':months[:start+1]}))<5:continue
        net,backtest_settings=train(past,epochs=epochs,min_months=60,context={'months':months[:start+1]},recovery_attempts=(settings or TrainingSettings()).recovery_attempts,recovery_factor=(settings or TrainingSettings()).recovery_factor,**options)
        predicted=np.asarray(predict(net,backtest_settings,past,6))
        actual_levels=np.cumprod(1+actual[:,:2],axis=0);forecast_levels=np.cumprod(1+predicted[:,:2],axis=0)
        model_errors=np.r_[np.mean(np.abs(forecast_levels/actual_levels-1),axis=0)*100,np.mean(np.abs(predicted[:,2]-actual[:,2]))*100]
        baseline_errors=np.r_[np.mean(np.abs(1/actual_levels-1),axis=0)*100,np.mean(np.abs(past[:,2].mean()-actual[:,2]))*100]
        result={'seed':backtest_settings.get('seed'),'start':months[start+1],'end':months[start+6],'training_through':months[start],'metrics':model_errors.tolist(),'baseline':baseline_errors.tolist(),'beats_baseline':bool(np.all(model_errors<baseline_errors))}
        progress(f'Independent downturn evaluation: {result}');return result
    return None


def search_training_settings(values,context,settings,epochs,seed,progress,stop_requested=None):
    """A bounded, validation-only search for a new model, never a resumed model.

    Keep memory and input sources constant so every trial sees the same dates.
    Total trial + final epoch budget cannot exceed the administrator's limit.
    """
    from dataclasses import replace
    if epochs<20:
        return replace(settings,automatic=True),epochs,[]
    per_trial=min(50,max(2,epochs//10));remaining=epochs;trials=[];winner=None
    configs=[(settings.hidden,settings.layers,settings.learning_rate),(8,1,.001),(16,1,.003),(32,1,.001)]
    for hidden,layers,alpha in dict.fromkeys(configs):
        if stop_requested is not None and stop_requested():raise ValueError('Automatic setting search stopped before creating a new model')
        tuning=replace(settings,hidden=hidden,layers=layers,learning_rate=alpha,automatic=True,min_epochs=min(settings.min_epochs,per_trial))
        progress(f'Setting search: {hidden} hidden units, {layers} layers, learning rate {alpha:g}; up to {per_trial} epochs')
        options=tuning.train_kwargs(per_trial);options['seed']=new_seed()
        _,meta=train(values,epochs=per_trial,context=context,min_months=1,evaluate=False,stop_requested=stop_requested,**options)
        if meta.get('stopped_by_admin'):raise ValueError('Automatic setting search stopped before creating a new model')
        used=meta['epochs_completed'];remaining-=used
        entry=dict(hidden=hidden,layers=layers,learning_rate=alpha,epochs=used,seed=meta['seed'],score=meta['best_validation_loss'])
        trials.append(entry)
        if winner is None or entry['score']<winner[0]:winner=(entry['score'],tuning)
    chosen=replace(winner[1],min_epochs=settings.min_epochs)
    progress(f'Settings chosen using validation only: {chosen.hidden} hidden units, {chosen.layers} layers, learning rate {chosen.learning_rate:g}; {remaining} epochs left for final training.')
    return chosen,remaining,trials


def training_preflight(repo,optional,lookback):
    """Read-only fixed-date availability audit; choose inputs without using test scores."""
    from itertools import combinations
    _,rows=repo.snapshot();required=selected_series(rows,());policy=evaluation_policy(required)
    selected=selected_series(rows,optional);keys=tuple(k for k in OPTIONAL_FEATURES if k in optional)
    required_dates=sorted(set.intersection(*(set(required[k]) for k in REQUIRED_FEATURES)))
    expected=set(policy['test_months'])
    def assess(subset):
        common=set.intersection(*(set(selected[k]) for k in REQUIRED_FEATURES+tuple(subset)))
        covered={m for m in required_dates if all(str(p) in common for p in pd.period_range(end=m,periods=lookback+2,freq='M'))}
        tr=sum(m<=policy['train_through'] for m in covered);va=sum(policy['train_through']<m<=policy['validation_through'] for m in covered)
        missing={k:[m for m in required_dates if m not in selected[k]] for k in subset}
        return dict(optional=list(subset),train=tr,validation=va,test=len(covered&expected),missing_test_months=sorted(expected-covered),missing_inputs={k:v for k,v in missing.items() if v},ready=bool(tr and va and covered&expected))
    requested=assess(keys);choices=[assess(subset) for count in range(len(keys),-1,-1) for subset in combinations(keys,count)]
    viable=[r for r in choices if r['ready']]
    recommended=max(viable,key=lambda r:(r['test'],len(r['optional']),r['train']+r['validation'])) if viable else requested
    return dict(expected=len(expected),requested=requested,recommended=recommended,excluded=[k for k in keys if k not in recommended['optional']])


def choose_covered_inputs(repo,optional,lookback,progress):
    report=training_preflight(repo,optional,lookback)
    best=report['recommended']
    if not best['ready']:raise ValueError('Not enough verified training and validation dates; reduce memory or update data.')
    for k in report['excluded']:progress(f'Automatic data readiness: {OPTIONAL_FEATURES[k]} omitted from this new model because verified dates reduce test coverage. Original records unchanged.')
    progress(f'Automatic data readiness: {best["test"]} of {report["expected"]} fixed test months have complete input sequences.')
    return tuple(best['optional'])


def train_candidate(repo,epochs=40,force=False,progress=print,optional=(),settings=None,resume=None,managed=False,new=False,stop_requested=None,auto_search=False):
    settings=settings or TrainingSettings()
    options=settings.train_kwargs(epochs)
    preflight=None
    if auto_search and managed and new and resume is None and optional:
        select_features(optional)
        preflight=training_preflight(repo,optional,settings.lookback)
        optional=choose_covered_inputs(repo,optional,settings.lookback,progress)
    features=select_features(optional)
    months,values,series,hashes=prepare(repo,optional)
    indices=window_indices(values,settings.lookback,{'months':months})
    if len(indices)<5:
        raise ValueError(f'Only {len(indices)} usable training sequences with {settings.lookback}-month memory. Choose fewer optional inputs or shorter memory. '+', '.join(f'{k}: {len(v)} months' for k,v in series.items()))
    anchor,history,seed_estimates=forecast_seed(series,months,values,settings.lookback,gap_policy.load(repo))
    report=training_coverage(series,months,values,settings.lookback)
    for m,reason in report['excluded'].items():progress(f'Training data: {m} excluded — {reason}')
    for e in seed_estimates:progress(f'Forecast input only: {e["month"]} {e["source"]} estimated by linear interpolation; not used for training or test targets.')
    progress(f'Data ready: {months[0]} to {months[-1]}; {len(values)} verified monthly changes; {len(indices)} usable sequences; forecast starts after {anchor}.')
    fingerprint=hashlib.sha256(json.dumps({"sources":hashes,"features":features,"settings":dict(options,recovery_attempts=settings.recovery_attempts,recovery_factor=settings.recovery_factor),"epochs":epochs},sort_keys=True).encode()).hexdigest()
    models=repo.rows(read.model_rows())
    if not force and any(m['metadata_json'].get('data_fingerprint')==fingerprint for m in models):
        progress('Unchanged training data; retained existing candidate'); return None
    version=uuid4().hex
    session_id=version
    if managed and not new:
        if resume is None:
            row=training_sessions.choose(ROOT,repo)
            if row:
                cp=training_sessions.best_checkpoint(row);resume=(row['run'],cp['epoch']);session_id=row['session']
        else:
            row=next((r for r in training_sessions.grouped(ROOT,repo) if r['run']==resume[0]),None)
            if row is None:raise ValueError('Selected checkpoint run no longer exists')
            session_id=row['session']
    if managed and resume is None:
        options['seed']=new_seed()
    progress(f'Training inputs: {", ".join(features)}')
    progress(f"Training settings: alpha={settings.learning_rate}; hidden={settings.hidden}; layers={settings.layers}; memory={settings.lookback} months; bias={settings.bias}; initial bias={settings.bias_init}; patience={settings.patience}; minimum epochs={options['min_epochs']}")
    progress(f'Training {version[:8]}: {len(values)} monthly rows; {epochs} epochs')
    approved=next((m for m in models if m['state']=='approved'),None)
    initial=None
    if approved and resume is None and not managed:
        artifact=(ROOT/approved['artifact']).resolve()
        if not artifact.is_relative_to((ROOT/'runtime'/'models').resolve()):raise ValueError('Approved artifact path is invalid')
        prior=approved['metadata_json']; cutoff=months[int(indices[int(len(indices)*.6)-1])+1]
        if tuple(prior.get('features',REQUIRED_FEATURES))==features and (prior.get('hidden',16),prior.get('layers',1),prior.get('bias',True),prior.get('lookback',12))==(settings.hidden,settings.layers,settings.bias,settings.lookback) and prior.get('train_through') and prior.get('validation_through','9999-12')<=cutoff:
            initial=torch.load(artifact,map_location='cpu',weights_only=True)
    checkpoints=CheckpointStore(ROOT,version,settings.checkpoint_recent,settings.checkpoint_best)
    context=dict(features=list(features),months=months,sources={key:hashes.get(key) for key in features})
    saved=CheckpointStore.load(ROOT,*resume) if resume is not None else None
    if managed:
        # Keep legacy checkpoints on their original protocol; new models use stable calendar cutoffs.
        policy=(saved['identity'].get('context') or {}).get('evaluation_policy') if saved else evaluation_policy(series)
        if policy and saved:
            current_policy=evaluation_policy(series)
            if current_policy['train_through']>=policy['train_through'] and current_policy['validation_through']>=policy['validation_through']:policy=current_policy
        if policy:
            context['evaluation_policy']=policy
            usable,_,validation_end=split_indices(values,settings.lookback,context)
            missing=sorted(set(policy['test_months'])-{months[int(i)+1] for i in usable[validation_end:]})
            if missing:progress(f'Data readiness warning: {len(missing)} test months lack complete verified input sequences. This model cannot pass full coverage until resolved. Consider fewer optional inputs or shorter memory. Missing test targets: '+', '.join(missing))
            report=training_coverage(series,months,values,settings.lookback,policy)
            progress(f'Fixed evaluation dates: training through {policy["train_through"]}; validation through {policy["validation_through"]}; {len(policy["test_months"])} required test months.')
    if managed and saved is not None:
        # Keep original architecture and feature order; a different configuration requires an explicit new model.
        prior=saved['settings'];options['seed']=prior.get('seed')
        if tuple(prior.get('features',[]))!=features or any(prior[k]!=options[k] for k in ('hidden','layers','lookback','bias')):
            raise ValueError('Selected model architecture or input series differs. Restore its settings or choose Train new model explicitly.')
    search_trials=[];requested_epochs=epochs
    if auto_search:
        if not managed or not new or saved is not None:raise ValueError('Automatic setting search requires an explicitly new model')
        settings,epochs,search_trials=search_training_settings(values,context,settings,epochs,options['seed'],progress,stop_requested)
        options=settings.train_kwargs(epochs);options['seed']=new_seed()
        from dataclasses import asdict
        from . import automation
        automation.save(repo,'manual_training',{'epochs':requested_epochs,**asdict(settings),'optional':list(optional)})
    previous_selection=training_sessions.selected(repo) if managed else None
    if managed:
        atomic_write(checkpoints.folder/'session.json',lambda path:path.write_text(json.dumps({'session':session_id}),encoding='utf-8'))
        progress(f'Training session {session_id[:8]}; attempt {version[:8]}')
        training_sessions.select(repo,version,session_id,fallback=resume[0] if resume else None)
    try:
        net,meta=train(values,epochs=epochs,progress=progress,initial_state=initial,checkpoint=checkpoints,resume=saved,context=context,min_months=1,evaluate=not managed,recovery_attempts=settings.recovery_attempts,recovery_factor=settings.recovery_factor,**({"stop_requested":stop_requested} if stop_requested is not None else {}),**options)
    except Exception:
        if managed and not checkpoints.entries():
            from . import automation
            automation.save(repo,training_sessions.KEY,previous_selection)
        raise
    if preflight is not None:meta['input_preflight']=preflight
    meta.update(checkpoint_run=version,checkpoint_parent=list(resume) if resume else None,training_session=session_id,settings_search=search_trials,requested_epochs=requested_epochs,checkpoint_recent=settings.checkpoint_recent,checkpoint_best=settings.checkpoint_best,recovery_attempts=settings.recovery_attempts,recovery_factor=settings.recovery_factor)
    downturn=None if managed else assess_downturn(values,months,epochs,progress,settings)
    meta['warm_started']=initial is not None or saved is not None; meta['features']=list(features); meta['downturn_evaluation']=downturn;meta['parent_model']=approved['id'] if approved else None
    meta.update(training_coverage=report,forecast_seed_estimates=seed_estimates,data_fingerprint=fingerprint,source_hashes=hashes,first_month=months[0],last_month=anchor,observation_through=months[-1],home_history_months=len(series['home']),train_through=months[meta['train_end_index']],validation_through=months[meta['validation_end_index']],city=CITY,trained_at=datetime.now(timezone.utc).isoformat())
    folder=ROOT/'runtime'/'models';folder.mkdir(parents=True,exist_ok=True)
    artifact=folder/(version+'.pt'); torch.save(net.state_dict(),artifact)
    (folder/(version+'-training.json')).write_text(json.dumps({'months':months[1:],'first_month':months[0],'values':values.tolist(),'features':list(features),'sources':hashes,'forecast_seed':history.tolist(),'forecast_anchor':anchor,'forecast_seed_estimates':seed_estimates},indent=2),encoding='utf-8')
    home=series['home'][anchor];rent=series['rent'][anchor];forecast=[]
    try: predictions=predict(net,meta,history,120)
    except ValueError as exc:
        predictions=[];progress(f'Forecast not ready: {exc}. Training weights are saved for further improvement.')
    for month,changes in zip(pd.period_range(pd.Period(anchor,'M')+1,periods=120,freq='M'),predictions):
        home*=1+changes[0];rent*=1+changes[1]
        forecast.append(dict(model_id=version,region=CITY,month=str(month),home=float(home),rent=float(rent),stock=float(changes[2])))
    # Verify the persisted forecast shape and positive levels, and exercise the same financial engine.
    from .finance import simulate
    from .gaps import inflation_rate,inflation_value
    from .sql import read as queries
    compatibility=False
    try:
        cpi={r['month']:r['value'] for r in repo.rows(queries.series(),dict(key='cpi',region='US'))}
        rates={r['month']:r['value'] for r in repo.rows(queries.series(),dict(key='rate30',region='US'))}
        month=anchor
        inflation=inflation_rate(cpi);start_cpi=inflation_value(cpi,month,inflation)
        available_rates=[m for m in rates if m<=month]
        if start_cpi is not None and available_rates and len(forecast)==120:
            rate=rates[max(available_rates)]
            rows=[dict(month=month,home=series['home'][month],rent=series['rent'][month],stock=series['stock'][month],rate=rate,cpi=start_cpi)]
            rows.extend(dict(r,rate=rate,cpi=inflation_value(cpi,r['month'],inflation),label='Forecast') for r in forecast[:12])
            compatibility=bool(all(r['cpi'] is not None for r in rows) and np.isfinite(simulate(rows,rows[0]['home']*.30)['final']['buy']))
    except (ValueError,KeyError,OverflowError):compatibility=False
    meta['compatibility_passed']=compatibility
    meta['eligible']=bool(not managed and len(series['home'])>=120 and meta['beats_baseline'] and downturn and downturn['beats_baseline'] and compatibility)
    if managed:meta['admin_tested']=False
    meta['reason']='Passed recent holdout, independent downturn backtest and comparison compatibility checks; administrator review required' if meta['eligible'] else 'Not eligible: recent holdout, independent downturn and compatibility checks must all pass'
    meta['training_data_sha256']=hashlib.sha256((folder/(version+'-training.json')).read_bytes()).hexdigest()
    meta['artifact_sha256']=hashlib.sha256(artifact.read_bytes()).hexdigest()
    if managed:meta['reason']='Training stopped safely. Best available weights saved. Run model tests before deployment.' if meta.get('stopped_by_admin') else 'Training complete. Run model tests before deployment.'
    (folder/(version+'.json')).write_text(json.dumps(meta,indent=2),encoding='utf-8')
    # Commit metadata and forecasts together; never publish an unevaluated candidate.
    from .sql import create
    with repo.engine.begin() as c:
        c.execute(create.add_model(),dict(id=version,state='candidate',metadata_json=meta,artifact=str(artifact.relative_to(ROOT))))
        if forecast:c.execute(create.add_forecasts(),forecast)
    if managed:training_sessions.select(repo,version,session_id)
    progress(f'Candidate {version} saved. Training complete. {meta["reason"]}')
    return version


def cycle(repo,action='all',epochs=40,force=False,progress=print,optional=(),settings=None,resume=None,managed=False,new=False,stop_requested=None,auto_search=False):
    folder=ROOT/'runtime';folder.mkdir(parents=True,exist_ok=True)
    with FileLock(str(folder/'model-pipeline.lock'),timeout=0):
        progress(f'Pipeline started: {action}; {datetime.now(timezone.utc).isoformat()}')
        try:
            if action in ('all','refresh'):
                progress('Downloading and validating real market data')
                refresh(repo,progress=progress)
                from .prepared_market import prepare as prepare_market
                prepare_market(repo,progress=progress,automatic_gaps=True)
            result=None
            if action in ('all','train'):
                result=train_candidate(repo,epochs,force,progress,optional=optional,settings=settings,**({"resume":resume} if resume else {}),**({"managed":True,"new":new} if managed else {}),**({"stop_requested":stop_requested} if stop_requested is not None else {}),**({"auto_search":True} if auto_search else {}))
            progress('Pipeline finished: '+('candidate saved' if result else 'no new candidate'))
            return result
        except Exception as exc:
            progress(f'Pipeline failed: {type(exc).__name__}: {exc}')
            raise


def test_candidate(repo,version,progress=print):
    """Re-open a frozen saved model and test it; never fit the deployed model or activate it."""
    import re
    from .sql import update
    from .gaps import inflation_rate,inflation_value
    from .finance import simulate
    if not re.fullmatch(r'[0-9a-f]{32}',version):raise ValueError('Invalid model version')
    row=next((m for m in repo.rows(read.model_rows()) if m['id']==version and m['state']=='candidate'),None)
    if row is None:raise ValueError('Choose a saved, undeployed model to test')
    meta=dict(row['metadata_json'])
    if meta.get('protocol')=='five-v1':
        from .five_series import test_candidate as test_five
        return test_five(repo,row,progress)
    folder=(ROOT/'runtime'/'models').resolve()
    artifact=(ROOT/row['artifact']).resolve();data_path=folder/(version+'-training.json')
    if not artifact.is_relative_to(folder) or not artifact.is_file() or not data_path.is_file():
        raise ValueError('Model weights or training data are missing. Select another model or train again.')
    for path,key in ((artifact,'artifact_sha256'),(data_path,'training_data_sha256')):
        if not meta.get(key) or hashlib.sha256(path.read_bytes()).hexdigest()!=meta[key]:
            raise ValueError('Saved model or training data changed. Train a fresh candidate before testing.')
    stored=json.loads(data_path.read_text(encoding='utf-8'))
    values=np.asarray(stored['values'],dtype=np.float32)
    months=[stored.get('first_month',meta['first_month'])]+stored['months']
    if stored['features']!=meta['features']:raise ValueError('Saved model and data input order differ')
    state=torch.load(artifact,map_location='cpu',weights_only=True)
    net=ForecastNet(hidden=meta['hidden'],features=len(stored['features']),layers=meta['layers'],bias=meta['bias'],dtype=state['lstm.weight_ih_l0'].dtype,initialize=False)
    net.load_state_dict(state)
    progress('Testing saved weights against the separate recent test period.')
    meta.update(evaluate_holdout(net,meta,values,{'months':months}))
    progress('Checking one, three, six and twelve month recursive forecasts.')
    meta['horizon_diagnostics']=horizon_diagnostics(net,meta,values,{'months':months})
    from dataclasses import fields
    tuning=TrainingSettings(**{f.name:meta[f.name] for f in fields(TrainingSettings) if f.name in meta and meta[f.name] is not None})
    progress('Testing a separate model on an earlier falling-home-price period.')
    downturn=assess_downturn(values,months,meta['epochs'],progress,tuning,meta.get('evaluation_policy'),seed=(meta.get('downturn_evaluation') or {}).get('seed'))
    meta['downturn_evaluation']=downturn
    # Verify stored forecast shape, calendar, finite values and comparison compatibility.
    forecasts=repo.rows(read.forecast_rows(),dict(version=version,city=CITY))
    forecasts=sorted(forecasts,key=lambda v:v['month'])
    expected=[str(m) for m in pd.period_range(pd.Period(meta['last_month'],'M')+1,periods=120,freq='M')]
    compatible=False
    if [f['month'] for f in forecasts]==expected and all(f['home']>0 and f['rent']>0 and f['stock']>-1 and np.isfinite([f['home'],f['rent'],f['stock']]).all() for f in forecasts):
        try:
            if 'forecast_seed' in stored:
                if stored['forecast_anchor']!=meta['last_month']:raise ValueError('Forecast seed date mismatch')
                history=np.asarray(stored['forecast_seed'],dtype=np.float32)
            else:_,history=forecast_context(months,values,meta['lookback'])
            generated=np.asarray(predict(net,meta,history,120))
            if not np.allclose(generated[:,2],[f['stock'] for f in forecasts],rtol=1e-5,atol=1e-7):raise ValueError('Stored forecasts do not match saved weights')
            snapshot=repo.snapshot()[1]
            def series(key,region):return {v['month']:v['value'] for v in snapshot if v['source']==key and v['region']==region}
            cpi=series('cpi','US');rates=series('rate30','US');anchor=meta['last_month']
            # Derive exact anchor levels from forecast and saved weights, not revised historical figures.
            home=forecasts[0]['home']/(1+generated[0,0]);rent=forecasts[0]['rent']/(1+generated[0,1])
            if not np.allclose(np.cumprod(1+generated[:,:2],axis=0)*[home,rent],[[f['home'],f['rent']] for f in forecasts],rtol=1e-5):raise ValueError('Forecast levels do not match saved weights')
            rate=rates[max(m for m in rates if m<=anchor)];inflation=inflation_rate(cpi)
            comparison=[dict(month=anchor,home=home,rent=rent,stock=0.,rate=rate,cpi=inflation_value(cpi,anchor,inflation))]
            comparison.extend(dict(f,rate=rate,cpi=inflation_value(cpi,f['month'],inflation),label='Forecast') for f in forecasts[:12])
            compatible=bool(all(f['cpi'] is not None for f in comparison) and np.isfinite(simulate(comparison,home*.30)['final']['buy']))
        except (ValueError,KeyError,OverflowError,IndexError):compatible=False
    meta['compatibility_passed']=compatible
    # Older candidate metadata lacks verified coverage evidence: retrain rather than infer eligibility.
    enough=meta.get('home_history_months',0)>=120
    meta['admin_tested']=True
    meta['tested_at']=datetime.now(timezone.utc).isoformat()
    meta['eligible']=bool(enough and meta['beats_baseline'] and downturn and downturn['beats_baseline'] and compatible)
    failures=[]
    if not enough:failures.append('Ten years of verified home history not established')
    if meta.get('missing_test_months'):failures.append('Missing verified test sequences for '+', '.join(meta['missing_test_months']))
    if not meta['beats_baseline']:failures.append('Recent test did not beat all three simple forecasts')
    if not downturn or not downturn['beats_baseline']:failures.append('Falling-market test did not pass')
    if not compatible:failures.append('Forecast or comparison check did not pass')
    meta['reason']='All model tests passed. Ready to deploy.' if meta['eligible'] else '; '.join(failures)+'. Continue training or select another model.'
    with repo.engine.begin() as connection:
        current=next((m for m in connection.execute(read.model_rows().with_for_update()).mappings() if m['id']==version),None)
        if not current or current['state']!='candidate':raise ValueError('Model changed during testing')
        connection.execute(update.set_model_metadata(),dict(version=version,new_metadata=meta))
    (folder/(version+'.json')).write_text(json.dumps(meta,indent=2),encoding='utf-8')
    progress('Model tests complete: '+meta['reason'])
    return meta
