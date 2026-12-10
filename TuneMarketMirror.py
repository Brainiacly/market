# /TuneMarketMirror.py
"""Standalone, read-only Market Mirror five-output hyperparameter experiment.
Run from the project root with the project's virtual environment. No DB/model writes.
"""
from __future__ import annotations
import argparse
import csv
from dataclasses import asdict
from datetime import datetime, timezone
from itertools import combinations, product
import hashlib
import json
import math
import multiprocessing as mp
import os
from pathlib import Path
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed

ROOT = Path(__file__).resolve().parent
TARGETS = ('home', 'rent', 'stock', 'home_lower', 'home_upper')
from marketmirror.indicators import INDICATORS
OPTIONAL = ('rate15', 'rate30', 'cpi', *INDICATORS)
FINALIST_REPEATS = 2
ALPHAS=(.000010,.000025,.000050,.000075,.000100,.000150,.000200,.000250,.000300,.000400,.000500,.000750,.001000,.001500,.002000,.002500,.003000,.004000,.005000,.010000)
HEADS=('linear','relu','leaky_relu','tanh','gelu')
MIN_EPOCHS=100
LOOKBACKS=(6,12,24,36,120,240,360,480,600)
DATA = None
MANIFEST = None
OUT = None
THREADS = 1


def atomic_json(path, value):
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(value, indent=2, allow_nan=False, default=str) + '\n', encoding='utf-8')
    tmp.replace(path)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def grid(optional, lookbacks=LOOKBACKS):
    # Small feature sets use every subset. Larger sets use ablation: no inputs,
    # each individual input, all inputs, and leave-one-out. Avoid exponential trials.
    optional=tuple(optional)
    subsets = ([tuple(c) for n in range(len(optional)+1) for c in combinations(optional, n)]
               if len(optional)<=3 else list(dict.fromkeys([(), *((k,) for k in optional), optional, *(tuple(k for k in optional if k!=drop) for drop in optional)])))
    return {'learning_rate': (.00001, .0003, .003, .01), 'hidden': (8, 16, 32, 64),
            'layers': (1, 2, 3), 'lookback': tuple(lookbacks),
            'output_head': HEADS, 'optional': tuple(subsets),
            'automatic': (False, True), 'patience': (100, 250)}


def pairwise(factors):
    """Greedy deterministic covering array; verifies all unordered two-factor pairs."""
    keys = list(factors)
    levels = [list(factors[k]) for k in keys]
    pairs = [(i, j, a, b) for i, j in combinations(range(len(keys)), 2)
             for a in range(len(levels[i])) for b in range(len(levels[j]))]
    full=math.prod(map(len,levels));result=[]
    # Construct a covering array without allocating the full Cartesian product.
    remaining=set(pairs)
    reference = {'learning_rate': .003, 'hidden': 32, 'layers': 1, 'lookback': 24,
                 'output_head': 'linear', 'optional': (), 'automatic': False, 'patience': 100}
    def record(c):
        result.append({k:levels[i][c[i]] for i,k in enumerate(keys)})
        remaining.difference_update((i,j,c[i],c[j]) for i,j in combinations(range(len(keys)),2))
    if all(reference.get(k) in levels[i] for i,k in enumerate(keys)):
        record({i:levels[i].index(reference[k]) for i,k in enumerate(keys)})
    while remaining:
        i,j,a,b=min(remaining);c={i:a,j:b}
        for k in sorted((k for k in range(len(keys)) if k not in c),key=lambda k:-len(levels[k])):
            def coverage(v):
                return sum((l,k,w,v) in remaining if l<k else (k,l,v,w) in remaining for l,w in c.items())
            c[k]=max(range(len(levels[k])),key=coverage)
        record(c)
    return result,len(pairs),full


def search_design(optional, lookbacks=LOOKBACKS):
    # Controlled 20-alpha sweep, plus a covering array over the other factors and
    # four anchor alphas. Not a claim of all 20-alpha interactions or a global optimum.
    design,pairs,_=pairwise(grid(optional, lookbacks))
    reference={'hidden':32,'layers':1,'lookback':24 if 24 in lookbacks else lookbacks[0],'output_head':'linear','optional':(), 'automatic':False,'patience':100}
    sweep=[dict(reference,learning_rate=alpha) for alpha in ALPHAS]
    for head in HEADS:
        config=dict(reference,learning_rate=.003,output_head=head)
        if config not in sweep:sweep.append(config)
    for memory in lookbacks:
        config=dict(reference,learning_rate=.003,lookback=memory)
        if config not in sweep:sweep.append(config)
    for config in design:
        if config not in sweep:sweep.append(config)
    full=math.prod(len(v) for k,v in grid(optional, lookbacks).items() if k!='learning_rate')*len(ALPHAS)
    return sweep,pairs,full


def memory_readiness(a, tr, va):
    """Check only fitting/validation availability; never use holdout outcomes."""
    import numpy as np
    from marketmirror.five_series import downturn_window
    results={}
    for memory in LOOKBACKS:
        counts={k:{'fit':int(np.isfinite(a[memory:tr,j]).sum()),
                   'validation':int(np.isfinite(a[max(memory,tr):va,j]).sum())}
                for j,k in enumerate(TARGETS)}
        insufficient=[k for k,v in counts.items() if v['fit']<24 or v['validation']<12]
        reasons=[]
        if tr-memory<24:reasons.append(f'Need at least {memory+24} calendar months before validation; have {tr}')
        if insufficient:reasons.append('Insufficient verified targets (24 fit, 12 validation minimum): '+', '.join(insufficient))
        # An earlier downturn must itself have sufficient pre-event history.
        # This is a diagnostic, not an error score or a holdout-based filter.
        downturn=None if reasons else downturn_window(a[:va],memory,va)
        stress_counts={} if downturn is None else {k:{'fit':int(np.isfinite(a[memory:downturn-12,j]).sum()),'validation':int(np.isfinite(a[downturn-12:downturn,j]).sum()),'test':int(np.isfinite(a[downturn:downturn+12,j]).sum())} for j,k in enumerate(TARGETS)}
        stress_ready=bool(stress_counts) and all(v['fit']>=24 and v['validation']>=6 and v['test']>=6 for v in stress_counts.values())
        results[str(memory)]={'months':memory,'years':memory/12,'status':'skipped: insufficient data' if reasons else 'scheduled',
                              'reason':'; '.join(reasons) if reasons else 'Fitting and validation coverage sufficient',
                              'targets':counts,'downturn_window_available':downturn is not None,'all_output_downturn_coverage':stress_ready,'downturn_targets':stress_counts}
    return results


def settings_for(config, epochs):
    from marketmirror.training_settings import TrainingSettings
    return TrainingSettings(learning_rate=config['learning_rate'], hidden=config['hidden'],
        layers=config['layers'], lookback=config['lookback'], bias=True,
        bias_init=0., output_head=config['output_head'], automatic=config['automatic'],
        patience=config['patience'], min_epochs=MIN_EPOCHS,
        recovery_attempts=0)


def snapshot_from_database():
    from marketmirror.config import database_url
    from marketmirror.repository import Repository
    repo=Repository.connect(database_url())
    try:
        sources,rows=repo.snapshot()  # SELECT only; intentionally no initialize(), replace() or training API.
    finally: repo.engine.dispose()
    rows=[{'source':str(r['source']),'region':str(r['region']),'month':str(r['month']),'value':float(r['value'])}
          for r in rows if r['source'] in TARGETS+OPTIONAL and r['region']==('San Diego, CA' if r['source'] in ('home','home_lower','home_upper','rent') else 'US')]
    return {'rows':sorted(rows,key=lambda r:(r['source'],r['region'],r['month'])),
            'sources':[{'key':s['key'],'retrieved_at':str(s.get('retrieved_at','')),'sha256':s.get('sha256')} for s in sources if s['key'] in TARGETS+OPTIONAL]}


def worker_init(folder, threads):
    global DATA, MANIFEST, OUT, THREADS
    # Each CPU process owns its model/RNG; PyTorch uses native threads within each worker.
    os.environ['OMP_NUM_THREADS']=str(threads);os.environ['MKL_NUM_THREADS']=str(threads)
    import numpy as np
    import torch
    torch.set_num_threads(threads)
    try: torch.set_num_interop_threads(1)
    except RuntimeError: pass
    OUT=Path(folder); THREADS=threads
    DATA=np.load(OUT/'validation-only.npz',allow_pickle=False)['values']
    MANIFEST=json.loads((OUT/'SearchPlan.json').read_text(encoding='utf-8'))


def trial(task):
    import numpy as np
    import torch
    from marketmirror.five_series import fit_model, validation_metrics
    phase,index,config,seed,epochs=task
    key=f'{phase}-{index:03d}-seed{seed}'
    dest=OUT/'trials'/f'{key}.json';weights=OUT/'trials'/f'{key}.pt'
    if dest.is_file():
        old=json.loads(dest.read_text(encoding='utf-8'))
        if old.get('status')=='ok' and weights.is_file() and sha(weights)==old.get('weights_sha256'):return old
    t=time.monotonic();settings=settings_for(config,epochs);diag={}
    result={'trial':key,'phase':phase,'index':index,'configuration':config,'seed':seed,'epochs':epochs,'settings':asdict(settings)}
    try:
        columns=list(range(5))+[5+OPTIONAL.index(k) for k in config['optional']]
        a=DATA[:,columns];tr=MANIFEST['split'][0];va=MANIFEST['split'][1]
        def report(message):
            if message.startswith('Starting '):print(f'{key}: {message}',flush=True)
            if message.startswith('Epoch '):
                number=int(message.split()[1].split('/')[0])
                if number==1 or number%100==0 or number==epochs:print(f'{key}: {message}',flush=True)
        net,mean,sd,best=fit_model(a,settings,epochs,tr,va,seed=seed,progress=report,diagnostics=diag,torch_threads=THREADS)
        if diag['epochs_completed']<settings.min_epochs:raise ValueError('Incomplete trial: below minimum epochs')
        values=validation_metrics(net,a,settings,mean,sd,tr,va)
        if any(v['months']<12 or v['lstm'] is None or v['statistical'] is None for v in values.values()):
            raise ValueError('Insufficient common validation evidence for one or more required outputs')
        # Equal weight to each output; small denominator floor avoids unstable ratios on near-zero errors.
        rank=sum(v['lstm']/max(.05,v['statistical']) for v in values.values())/5
        if not math.isfinite(rank):raise ValueError('Invalid validation ranking score')
        history=diag.pop('history'); result.update(status='ok',rank=rank,validation=values,training=diag)
        temp=weights.with_suffix('.tmp');torch.save(net.state_dict(),temp);temp.replace(weights)
        result.update(weights=weights.name,weights_sha256=sha(weights),mean=mean.tolist(),sd=sd.tolist())
        with (OUT/'trials'/f'{key}-epochs.csv').open('w',newline='',encoding='utf-8') as f:
            writer=csv.DictWriter(f,fieldnames=list(history[0]));writer.writeheader();writer.writerows(history)
    except Exception as exc:
        result.update(status='failed',error=f'{type(exc).__name__}: {exc}')
    result['seconds']=round(time.monotonic()-t,3);atomic_json(dest,result);return result


def run_tasks(tasks,folder,workers,threads):
    results=[]
    with ProcessPoolExecutor(max_workers=workers,mp_context=mp.get_context('spawn'),initializer=worker_init,initargs=(str(folder),threads)) as pool:
        futures={pool.submit(trial,t):t for t in tasks}
        try:
            for f in as_completed(futures):
                result=f.result();results.append(result)
                detail=f'validation score {result["rank"]:.5f}' if result['status']=='ok' else result['error']
                print(f'[{len(results)}/{len(tasks)}] {result["trial"]}: {detail} ({result["seconds"]:.1f}s)',flush=True)
        except KeyboardInterrupt:
            for f in futures:f.cancel()
            print('Stopping queued work; running trials may finish. Completed trials are saved.',flush=True)
            raise
    return results


def final_evaluation(folder,manifest,winner,aggregate,snapshot,threads):
    import numpy as np
    import torch
    from marketmirror import five_series as five
    torch.set_num_threads(threads)
    config=winner['configuration'];settings=settings_for(config,winner['epochs'])
    months,a,series,features=five.prepare(snapshot['rows'],config['optional']);tr,va=manifest['split']
    if months!=manifest['months']:raise ValueError('Frozen calendar mismatch')
    # The final test is run on the saved, preselected weights, not a test-selected seed.
    weights=folder/'trials'/winner['weights']
    if sha(weights)!=winner['weights_sha256']:raise ValueError('Finalist weights changed')
    net=five.restore_net(len(features),settings,torch.load(weights,map_location='cpu',weights_only=True))
    mean=np.asarray(winner['mean'],np.float64);sd=np.asarray(winner['sd'],np.float64)
    methods,base=five.score(net,a,settings,mean,sd,tr,va,series)
    forecasts=five.all_forecasts(net,months,a,series,settings,mean,sd,methods,base,'offline-tuning')
    downturn=five.downturn_test(a,series,months,settings,winner['epochs'],lambda msg:print(msg,flush=True),validation_end=va,seed=manifest.get("downturn_seed"))
    five.qualify(methods,downturn)
    available,compatible,details=five.compatibility_check(series,methods,forecasts,snapshot['rows'])
    for k in methods:
        if k not in available:
            if methods[k]['method']!='none':methods[k]['reason']+='; fewer than 120 valid generated forecasts'
            methods[k]['method']='none'
    return {'winner':winner,'average_validation_score_across_seeds':aggregate,'final_test_months':months[va:],
            'data':five.split_report(a,months,features,settings.lookback,tr,va),'series':methods,
            'downturn':downturn,'downturn_note':'Separate retrospective refit using only data before the downturn. Settings selected on the later validation period; this is stress evidence, not a second pristine tuning holdout.',
            'horizons':five.horizon_diagnostics(net,a,settings,mean,sd,tr,va),
            'compatibility':{'passed':compatible,'available':sorted(available),'details':details},
            'diagnostic_pass':bool(downturn and any(v['method']!='none' for v in methods.values())),'generated_forecast_rows':len(forecasts),
            'notice':'Offline diagnostic only. Does not create, approve or deploy a production model. No forecast-range calibration or deployed-database acceptance test is claimed.'}


def write_results(folder,results):
    fields=['trial','phase','index','seed','epochs','status','rank','seconds','configuration','settings','error']+ [f'{k}_{m}' for k in TARGETS for m in ('months','lstm','statistical')]
    with (folder/'AllTrials.csv').open('w',newline='',encoding='utf-8-sig') as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader()
        for r in sorted(results,key=lambda x:(x['phase'],x['index'],x['seed'])):
            row={k:r.get(k,'') for k in fields};row['configuration']=json.dumps(r['configuration']);row['settings']=json.dumps(r['settings'])
            for k,v in r.get('validation',{}).items():
                for metric in ('months','lstm','statistical'):row[f'{k}_{metric}']=v[metric]
            w.writerow(row)


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--workers',type=int,default=min(4,max(1,(os.cpu_count() or 2)-1)))
    p.add_argument('--threads-per-worker',type=int,default=0,help='0 auto; native PyTorch CPU threads')
    p.add_argument('--screen-epochs',type=int,default=200)
    p.add_argument('--epochs',type=int,default=2000,help='Maximum epochs for finalists and final downturn refit')
    p.add_argument('--finalists',type=int,default=6)
    p.add_argument('--run-id',help='Unique run folder name (admin integration)')
    p.add_argument('--resume',type=Path,help='Existing runtime/tuning run folder; reuses frozen data and settings')
    p.add_argument('--plan-only',action='store_true',help='Print full pairwise plan size without training or opening the database')
    args=p.parse_args(argv)
    if args.plan_only:
        design,pairs,full=search_design(OPTIONAL);print('Requested memory (months): '+', '.join(map(str,LOOKBACKS))+'; actual runs depend on verified data.');print(f'{len(design)} screening configurations include all 20 alpha values and all {pairs} anchor-grid pairs, out of {full} full-grid combinations. Default total fits: {len(design)+6*FINALIST_REPEATS} plus final downturn refit.');return 0
    if not 1<=args.workers<=16 or not MIN_EPOCHS<=args.screen_epochs<=args.epochs<=2000 or not 1<=args.finalists<=20 or not 0<=args.threads_per_worker<=16:p.error('Invalid worker or training budget (all search runs must allow at least 100 epochs)')
    threads=args.threads_per_worker or max(1,min(2,(os.cpu_count() or 2)//args.workers))
    # Set native library thread budgets BEFORE importing torch/numpy in this process.
    os.environ['OMP_NUM_THREADS']=str(threads);os.environ['MKL_NUM_THREADS']=str(threads)
    import numpy as np
    from marketmirror import five_series as five
    from marketmirror.initialization import seed_plan
    from filelock import FileLock, Timeout
    tuning=(ROOT/'runtime'/'tuning').resolve();tuning.mkdir(parents=True,exist_ok=True)
    if args.run_id and (args.resume or not __import__('re').fullmatch(r'[A-Za-z0-9_-]{1,100}',args.run_id)):p.error('Invalid run ID')
    folder=args.resume.resolve() if args.resume else tuning/(args.run_id or datetime.now(timezone.utc).strftime('%Y-%m-%d_%H-%M-%S_%f_UTC'))
    if not folder.is_relative_to(tuning) or folder==tuning:p.error('Resume path must be inside runtime/tuning')
    hashes={name:sha(ROOT/name) for name in ('TuneMarketMirror.py','marketmirror/five_series.py','marketmirror/training_settings.py','marketmirror/initialization.py','marketmirror/indicators.py')}
    with FileLock(str(tuning/'search.lock'),timeout=0):
        if args.resume:
            manifest=json.loads((folder/'SearchPlan.json').read_text(encoding='utf-8'))
            if manifest['code_sha256']!=hashes:raise ValueError('Search code changed; start a new run rather than mixing trials')
            if sha(folder/'VerifiedSnapshot.json')!=manifest['snapshot_sha256'] or sha(folder/'validation-only.npz')!=manifest['validation_sha256']:raise ValueError('Frozen search data changed')
            if (folder/'FinalTest.json').is_file():print('Final test already completed; see '+str(folder/'FinalTest.json'));return 0
            snapshot=json.loads((folder/'VerifiedSnapshot.json').read_text(encoding='utf-8'))
        else:
            folder.mkdir(parents=True,exist_ok=False);(folder/'trials').mkdir()
            snapshot=snapshot_from_database();atomic_json(folder/'VerifiedSnapshot.json',snapshot)
            months,a,series,features=five.prepare(snapshot['rows'],OPTIONAL);tr,va=len(a)-48,len(a)-24
            memory=memory_readiness(a,tr,va);atomic_json(folder/'MemoryReadiness.json',memory)
            lookbacks=tuple(m for m in LOOKBACKS if memory[str(m)]['status']=='scheduled')
            for info in memory.values():
                print(f'Memory {info["months"]} months ({info["years"]:g} years): {info["status"]}; {info["reason"]}'+ ('; incomplete earlier downturn coverage; screening only' if info['status']=='scheduled' and not info['all_output_downturn_coverage'] else ''),flush=True)
            if not lookbacks:raise ValueError('No memory length has sufficient verified fitting/validation data. See '+str(folder/'MemoryReadiness.json'))
            tr,va=five.split(a,min(lookbacks));coverage=five.split_report(a,months,features,min(lookbacks),tr,va)
            optional=[k for k in OPTIONAL if coverage[k]['fit']['usable']>=24 and coverage[k]['validation']['usable']>=12]
            design,pairs,full=search_design(optional,lookbacks);np.savez_compressed(folder/'validation-only.npz',values=a[:va])
            # Search workers receive only pre-holdout values. Coverage counts/dates are diagnostic, never ranking inputs.
            seeds=seed_plan(len(design)*(1+FINALIST_REPEATS)+1)
            manifest={'created_at':datetime.now(timezone.utc).isoformat(),'code_sha256':hashes,'months':months,'split':[tr,va],
                      'snapshot_sha256':sha(folder/'VerifiedSnapshot.json'),'validation_sha256':sha(folder/'validation-only.npz'),
                      'configurations':design,'requested_lookbacks':list(LOOKBACKS),'scheduled_lookbacks':list(lookbacks),'memory_readiness':memory,'pair_count':pairs,'full_grid_count':full,'screen_epochs':args.screen_epochs,
                      'epochs':args.epochs,'finalists':args.finalists,'screen_seeds':seeds[:len(design)],'finalist_seeds':[seeds[len(design)+i*FINALIST_REPEATS:len(design)+(i+1)*FINALIST_REPEATS] for i in range(len(design))],'downturn_seed':seeds[-1],'omitted_optional_sources':[k for k in OPTIONAL if k not in optional],
                      'fit_through':months[tr-1],'validation_through':months[va-1],'holdout_first':months[va],
                      'initialization':'Independent uniform grid [-1,1] with five decimal places, enabled random biases',
                      'precision':'float64','minimum_epochs':MIN_EPOCHS,'alpha_sweep':list(ALPHAS),'output_heads':list(HEADS),'selection_rule':'Mean across five LSTM / max(0.05, statistical) validation error ratios; equal output weights. Finalists require sufficient earlier downturn data coverage (not scores). Each trial receives an independently allocated seed. Finalists ranked by mean of two independent fits; first fit frozen before final testing.'}
            atomic_json(folder/'SearchPlan.json',manifest);atomic_json(folder/'DataReadiness.json',coverage)
        if (folder/'BestSettings.json').is_file():
            frozen=json.loads((folder/'BestSettings.json').read_text(encoding='utf-8'))
            winner=frozen['winner'];aggregate=frozen['average_validation_score']
            print('Using the previously frozen validation winner; settings will not be re-ranked.',flush=True)
        else:
            design=manifest['configurations'];print(f'Run folder: {folder}\n{len(design)} configurations include 20 alpha values and cover {manifest["pair_count"]} anchor-grid setting pairs; full grid {manifest["full_grid_count"]}. {args.workers} workers × {threads} native CPU threads.',flush=True)
            screen=run_tasks([('screen',i,c,manifest['screen_seeds'][i],manifest['screen_epochs']) for i,c in enumerate(design)],folder,args.workers,threads)
            valid=sorted((r for r in screen if r['status']=='ok'),key=lambda r:(r['rank'],r['index']))
            write_results(folder,screen)
            if not valid:raise ValueError('No screening trial succeeded; see AllTrials.csv')
            eligible=[r for r in valid if manifest['memory_readiness'][str(r['configuration']['lookback'])]['downturn_window_available']]
            if not eligible:raise ValueError('No successful configuration has an earlier downturn window. See MemoryReadiness.json and AllTrials.csv; settings not changed.')
            finalists=eligible[:manifest['finalists']]
            deep=run_tasks([('finalist',r['index'],r['configuration'],seed,manifest['epochs']) for r in finalists for seed in manifest['finalist_seeds'][r['index']]],folder,args.workers,threads)
            write_results(folder,screen+deep)
            groups=[]
            for r in finalists:
                rr=[v for v in deep if v['index']==r['index'] and v['status']=='ok']
                if len(rr)==FINALIST_REPEATS:groups.append((sum(v['rank'] for v in rr)/FINALIST_REPEATS,r['index'],next(v for v in rr if v['seed']==manifest['finalist_seeds'][r['index']][0])))
            if not groups:raise ValueError('No finalist completed both seeds; see AllTrials.csv')
            aggregate,_,winner=min(groups,key=lambda g:(g[0],g[1]))
            frozen={'winner':winner,'average_validation_score':aggregate,'ranked_finalists':[{'index':i,'score':score} for score,i,_ in sorted(groups,key=lambda g:(g[0],g[1]))]}
            frozen.update(screened=len(screen),finalist_fits=len(deep),failed=sum(r['status']!='ok' for r in screen+deep))
            atomic_json(folder/'BestSettings.json',frozen)
        print('Validation winner frozen. Running independent final test on reserved data.',flush=True)
        # A pre-existing frozen decision cannot be replaced using observed test results.
        try:result=final_evaluation(folder,manifest,winner,aggregate,snapshot,threads)
        except Exception as exc:
            atomic_json(folder/'FinalTestError.json',{'error':f'{type(exc).__name__}: {exc}','frozen_winner':winner['trial'],'notice':'Resume retries the same frozen winner only.'});raise
        atomic_json(folder/'FinalTest.json',result)
        lines=['MARKET MIRROR – AUTOMATED SETTINGS SEARCH',f'Run: {folder.name}',f'Screened: {frozen["screened"]}; finalist fits: {frozen["finalist_fits"]}; failed: {frozen["failed"]}',
               f'Pairwise coverage: {manifest["pair_count"]} anchor-grid pairs plus controlled 20-alpha and five-head sweeps; not an exhaustive full-factorial search.',f'Validation ranking score: {aggregate:.6f}',
               'Initialization: independent uniform grid [-1,1], five decimal places, random enabled biases.', 'Best settings (validation only):',json.dumps(winner['settings'],indent=2),f'Maximum epochs: {winner["epochs"]}',f'Optional inputs: {winner["configuration"]["optional"]}',
               f'Final holdout: {manifest["holdout_first"]} through {manifest["months"][-1]}','Final independent results:']
        lines.insert(4,'Memory readiness: '+ '; '.join(f'{m} months: {v["status"]}'+ (f' ({v["reason"]})' if v['status']!='scheduled' else '') for m,v in manifest.get('memory_readiness',{}).items()))
        lines.insert(5,'Screening-only memory lengths (incomplete downturn coverage): '+(', '.join(m for m,v in manifest.get('memory_readiness',{}).items() if v['status']=='scheduled' and not v['all_output_downturn_coverage']) or 'none'))
        for k,v in result['series'].items():lines.append(f'{k}: LSTM={v["lstm_error"]}, baseline={v["baseline_error"]}; {v["method"]}; {v["reason"]}')
        lines.extend([f'Downturn evidence: {result["downturn_note"] if result["downturn"] else "No qualifying window"}',f'Financial compatibility: {result["compatibility"]}',f'Offline diagnostic result: {"PASS" if result["diagnostic_pass"] else "NOT QUALIFIED"}',result['notice'],'See FinalTest.json, DataReadiness.json, MemoryReadiness.json, AllTrials.csv and trials/ for detailed evidence.'])
        (folder/'SearchSummary.txt').write_text('\n'.join(lines)+'\n',encoding='utf-8');print('\n'.join(lines),flush=True)
    return 0


if __name__=='__main__':
    mp.freeze_support()
    try: sys.exit(main())
    except KeyboardInterrupt:sys.exit(130)
    except Exception as exc:
        print(f'Search stopped: {type(exc).__name__}: {exc}',file=sys.stderr);sys.exit(1)
