# /marketmirror/five_series.py
"""Five-output experimental candidate. Observations are never imputed into training targets.

Fit chronological sequences with explicit missingness masks; choose each method on
validation only and qualify it on a later holdout. A candidate is not published by
training. The old pipeline remains available for rollback/checkpoint compatibility.
"""
import copy, hashlib, json, math, uuid, time, csv
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
import numpy as np
import pandas as pd
import torch
from torch import nn
from sqlalchemy import insert, select, update
from .config import ROOT
from .sql.schema import models, series_forecasts
from .training_settings import TrainingSettings
from .initialization import new_seed, resolve_seed, random_initial_parameters, parameter_checksum
from .indicators import INDICATORS, change

TARGETS=('home','rent','stock','home_lower','home_upper')
OPTIONAL=('rate15','rate30','cpi',*INDICATORS)
BASELINE_POLICY='training-geometric-drift-v1'
CITY='San Diego, CA'

class FiveOutputNet(nn.Module):
    def __init__(self,features,hidden=16,layers=1,bias=True,bias_init=0.,output_head='linear',dtype=torch.float64,seed=None,initialize=True):
        super().__init__()
        self.lstm=nn.LSTM(2*features,hidden,num_layers=layers,bias=bias,batch_first=True,dtype=dtype)
        activations={'relu':nn.ReLU,'leaky_relu':lambda:nn.LeakyReLU(.01),'tanh':nn.Tanh,'gelu':nn.GELU}
        if output_head=='linear':self.projection=nn.Identity()
        elif output_head in activations:self.projection=nn.Sequential(nn.Linear(hidden,hidden,bias=bias,dtype=dtype),activations[output_head]())
        else:raise ValueError('Unknown output head activation')
        self.head=nn.Linear(hidden,5,bias=bias,dtype=dtype)
        self.output_head=output_head
        self.initialization_seed=random_initial_parameters(self,seed) if initialize else None
    def forward(self,x):return self.head(self.projection(self.lstm(x)[0][:,-1,:]))


def restore_net(features,settings,state):
    # Old direct-linear float32 weights retain their original architecture and precision.
    dtype=state['lstm.weight_ih_l0'].dtype
    net=FiveOutputNet(features,settings.hidden,settings.layers,settings.bias,settings.bias_init,settings.output_head,dtype=dtype,initialize=False)
    net.load_state_dict(state);net.eval();return net


def tensor_for(net,values):
    return torch.as_tensor(values,dtype=next(net.parameters()).dtype)

def prepare(rows,optional=()):
    features=TARGETS+tuple(dict.fromkeys(optional))
    if any(k not in OPTIONAL for k in features[5:]):raise ValueError('Unknown optional feature')
    series={k:{} for k in features}
    for row in rows:
        k=row['source'];m=row['month'];v=float(row['value'])
        if k in series and row['region']==(CITY if k in ('home','home_lower','home_upper','rent') else 'US') and math.isfinite(v) and (v>-1 if k=='stock' else v>0):series[k][m]=v
    dates=[m for k in ('home','home_lower','home_upper','rent') for m in series[k]]
    if not dates:raise ValueError('No published housing data available')
    end=max(m for k in TARGETS for m in series[k]);months=pd.period_range(min(dates),end,freq='M').astype(str).tolist()
    a=np.full((len(months),len(features)),np.nan,np.float64)
    for j,k in enumerate(features):
        for i,m in enumerate(months):
            if m not in series[k]:continue
            if k in INDICATORS:
                if i and months[i-1] in series[k]:a[i,j]=change(k,series[k][m],series[k][months[i-1]])
            elif k=='stock' or j>=5:a[i,j]=series[k][m]
            elif i and months[i-1] in series[k]:a[i,j]=series[k][m]/series[k][months[i-1]]-1
    return months,a,series,features

def split(a,lookback):
    # Fixed calendar cutoffs shared across all configurations. Keep 24 months each
    # for validation and the recent holdout rather than splitting long housing history
    # so early that rental history is excluded from fitting.
    n=len(a);tr=n-48;va=n-24
    if tr-lookback<24 or va-tr<12 or n-va<12:raise ValueError('Insufficient calendar history for fitting, validation and independent testing')
    return tr,va

def split_report(a,months,features,lookback,tr,va):
    ix=np.arange(len(a));out={}
    for j,k in enumerate(features):
        present=np.isfinite(a[:,j]);out[k]={}
        for name,lo,hi in [('fit',lookback,tr),('validation',tr,va),('holdout',va,len(a))]:
            mask=(ix>=lo)&(ix<hi);ids=np.flatnonzero(mask&present)
            out[k][name]={'first':months[lo] if lo<hi else None,'last':months[hi-1] if lo<hi else None,'usable':len(ids),'missing':int((mask&~present).sum()),'missing_months':[months[i] for i in np.flatnonzero(mask&~present)]}
    return out

def write_report(folder,name,data):
    path=folder/name;tmp=path.with_suffix('.tmp')
    tmp.write_text(name.replace('.txt','')+'\n'+json.dumps(data,indent=2,allow_nan=False,default=str)+'\n',encoding='utf8');tmp.replace(path)

def fitting_data(a,lookback,train_end,validation_end):
    a=np.asarray(a,dtype=np.float64);fit=a[:train_end];mask=np.isfinite(fit);count=mask.sum(0);mean=np.divide(np.nansum(fit,0),count,out=np.zeros(a.shape[1],np.float64),where=count>0)
    sq=np.where(mask,(fit-mean)**2,0).sum(0);sd=np.maximum(np.sqrt(np.divide(sq,count,out=np.zeros_like(mean),where=count>0)),1e-6)
    present=np.isfinite(a);normal=np.where(present,(a-mean)/sd,0).astype(np.float64)
    inputs=np.concatenate((normal,present.astype(np.float64)),axis=1)
    ix=np.arange(lookback,len(a));x=torch.tensor(np.stack([inputs[i-lookback:i] for i in ix]));y=torch.tensor(normal[ix,:5]);mask=torch.tensor(present[ix,:5]);return x,y,mask,mean,sd,ix

def balanced_loss(pred,target,mask):
    squared=(pred-target).square();counts=mask.sum(dim=0);totals=torch.where(mask,squared,torch.zeros_like(squared)).sum(dim=0)
    return (totals[counts>0]/counts[counts>0]).mean()

def fit_model(a,settings,epochs,train_end,validation_end,seed=None,progress=lambda _:None,stop_requested=None,initial=None,checkpoint_folder=None,diagnostics=None,torch_threads=1,initial_optimizer=None):
    torch.set_num_threads(max(1,int(torch_threads)));seed=resolve_seed(seed) if initial is None else seed;x,y,mask,mean,sd,ix=fitting_data(a,settings.lookback,train_end,validation_end)
    dtype=initial['lstm.weight_ih_l0'].dtype if initial is not None else torch.float64
    x=x.to(dtype=dtype);y=y.to(dtype=dtype)
    net=FiveOutputNet(a.shape[1],settings.hidden,settings.layers,settings.bias,settings.bias_init,settings.output_head,dtype=dtype,seed=seed,initialize=initial is None)
    if initial is not None:net.load_state_dict(initial)
    initial_checksum=parameter_checksum(net)
    progress(f"Starting {'restored' if initial is not None else 'new'} model; seed={seed}; initial parameter SHA256={initial_checksum}")
    opt=torch.optim.Adam(net.parameters(),lr=settings.learning_rate)
    if initial_optimizer is not None:opt.load_state_dict(initial_optimizer)
    train=ix<train_end;valid=(ix>=train_end)&(ix<validation_end)
    if not mask[train].any() or not mask[valid].any():raise ValueError('No verified fitting or validation targets')
    best=None;best_score=float('inf');best_epoch=0;recent=[];ranked=[];history=[];started=time.monotonic();reason='Maximum epochs reached';scheduler=torch.optim.lr_scheduler.ReduceLROnPlateau(opt,factor=settings.recovery_factor,patience=max(5,settings.patience//3),min_lr=1e-6) if settings.automatic else None
    if initial_optimizer is not None:
        net.eval()
        with torch.no_grad():best_score=float(balanced_loss(net(x[valid]),y[valid],mask[valid]))
        best=copy.deepcopy(net.state_dict())
        if checkpoint_folder:
            checkpoint_folder.mkdir(parents=True,exist_ok=True);p=checkpoint_folder/'epoch-000000.pt';torch.save({'model':best,'optimizer':opt.state_dict(),'epoch':0,'validation':best_score},p);ranked=[(best_score,0,p)]
    for epoch in range(1,epochs+1):
        if stop_requested and stop_requested():reason='Administrator requested stop';break
        net.train();opt.zero_grad();pred=net(x[train]);loss=balanced_loss(pred,y[train],mask[train]);
        if not torch.isfinite(loss):raise ValueError('Nonfinite training loss')
        loss.backward();grad=float(torch.nn.utils.clip_grad_norm_(net.parameters(),1.));
        if not math.isfinite(grad):raise ValueError('Nonfinite gradient norm')
        opt.step();net.eval()
        with torch.no_grad():score=float(balanced_loss(net(x[valid]),y[valid],mask[valid]))
        if not math.isfinite(score):raise ValueError('Nonfinite validation loss')
        if score<best_score:best_score=score;best_epoch=epoch;best=copy.deepcopy(net.state_dict())
        lr=float(opt.param_groups[0]['lr']);history.append({'epoch':epoch,'training_loss':float(loss.detach()),'validation_loss':score,'gradient_norm_before_clip':grad,'alpha':lr})
        if scheduler:
            scheduler.step(score)
            if opt.param_groups[0]['lr']<lr:progress(f'Validation plateau: alpha reduced from {lr:g} to {opt.param_groups[0]["lr"]:g}')
        if checkpoint_folder:
            checkpoint_folder.mkdir(parents=True,exist_ok=True);p=checkpoint_folder/f'epoch-{epoch:06}.pt';tmp=p.with_suffix('.tmp');torch.save({'model':net.state_dict(),'optimizer':opt.state_dict(),'epoch':epoch,'validation':score},tmp);tmp.replace(p);recent.append((epoch,p));ranked.append((score,epoch,p));recent=recent[-settings.checkpoint_recent:];ranked=sorted(ranked)[:settings.checkpoint_best];keep={v[1] for v in recent}|{v[2] for v in ranked}
            for old in checkpoint_folder.glob('epoch-*.pt'):
                if old not in keep:old.unlink()
        progress(f'Epoch {epoch}/{epochs}: training loss {float(loss.detach()):.6f}; validation loss {score:.6f}')
        if epoch>=min(settings.min_epochs,epochs) and epoch-best_epoch>=settings.patience:
            reason=f'Early stopping: no validation improvement for {settings.patience} epochs';break
    if best is None:raise ValueError('Training stopped before any candidate could be saved')
    net.load_state_dict(best);net.eval()
    if diagnostics is not None:
        diagnostics.update(output_head=settings.output_head,precision=str(next(net.parameters()).dtype),initialization='restored weights' if initial is not None else 'independent uniform five-decimal grid [-1, 1]',initialization_seed=seed,initial_parameter_sha256=initial_checksum,epochs_completed=len(history),maximum_epochs=epochs,minimum_epochs=min(settings.min_epochs,epochs),best_epoch=best_epoch,best_validation_loss=best_score,stop_reason=reason,duration_seconds=time.monotonic()-started,weights=sum(p.numel() for n,p in net.named_parameters() if 'bias' not in n),biases=sum(p.numel() for n,p in net.named_parameters() if 'bias' in n),history=history)
    progress(f'{reason}; best epoch {best_epoch}; best validation loss {best_score:.6f}')
    return net,mean,sd,best_epoch

def predict_rows(net,a,lookback,mean,sd):
    dtype=np.float32 if next(net.parameters()).dtype==torch.float32 else np.float64
    present=np.isfinite(a);normal=np.where(present,(a-mean)/sd,0).astype(dtype);inputs=np.concatenate((normal,present.astype(dtype)),axis=1)
    output=np.full((len(a),5),np.nan)
    with torch.no_grad():output[lookback:]=net(tensor_for(net,np.stack([inputs[i-lookback:i] for i in range(lookback,len(a))]))).numpy()*sd[:5]+mean[:5]
    return output

def baseline(a,train_end,policy=BASELINE_POLICY):
    """Frozen training-only reference. Old approved artifacts retain legacy semantics."""
    stock=a[:train_end,2];stock=stock[np.isfinite(stock)];out=np.array([0.,0.,float(stock.mean()) if len(stock) else np.nan,0.,0.])
    if policy=='legacy-zero-growth':return out
    if policy!=BASELINE_POLICY:raise ValueError('Unknown baseline policy')
    for j in (0,1,3,4):
        v=a[:train_end,j];v=v[np.isfinite(v)&(v>-1)]
        out[j]=float(np.expm1(np.log1p(v).mean())) if len(v) else np.nan
    return out

def errors(pred,actual,j):
    result=np.abs(pred-actual)*100
    return result if j==2 else result/np.maximum(1+actual,1e-6)

def validation_metrics(net,a,settings,mean,sd,tr,va):
    pred=predict_rows(net,a[:va],settings.lookback,mean,sd);base=baseline(a,tr);out={}
    for j,k in enumerate(TARGETS):
        v=a[tr:va,j];p=pred[tr:va,j];mask=np.isfinite(v)&np.isfinite(p)
        out[k]={'months':int(mask.sum()),'lstm':float(errors(p[mask],v[mask],j).mean()) if mask.any() else None,'statistical':float(errors(base[j],v[mask],j).mean()) if mask.any() and np.isfinite(base[j]) else None}
    return out

def score(net,a,settings,mean,sd,train_end,val_end,series,legacy=False):
    pred=predict_rows(net,a,settings.lookback,mean,sd);base=baseline(a,train_end);results={}
    for j,key in enumerate(TARGETS):
        actual=a[:,j];val=(np.arange(len(a))>=train_end)&(np.arange(len(a))<val_end)&np.isfinite(actual)&np.isfinite(pred[:,j]);test=(np.arange(len(a))>=val_end)&np.isfinite(actual)&np.isfinite(pred[:,j]);fit=np.isfinite(actual[(0 if legacy else settings.lookback):train_end]).sum()
        def avg(values):return float(np.mean(values)) if len(values) else None
        ve=errors(pred[val,j],actual[val],j);vb=errors(base[j],actual[val],j);te=errors(pred[test,j],actual[test],j);tb=errors(base[j],actual[test],j)
        record={'lstm_validation':avg(ve),'baseline_validation':avg(vb),'lstm_error':avg(te),'baseline_error':avg(tb),'test_months':int(test.sum()),'validation_months':int(val.sum()),'training_targets':int(fit),'verified_months':len(series[key]),'method':'none','reason':'Insufficient verified data','error_limit':None,'residual_quantile':None,'lstm_residual_quantile':None,'baseline_residual_quantile':None,'lstm_eligible':False,'baseline_eligible':False}
        if fit>=24 and val.sum()>=12 and test.sum()>=12 and len(series[key])>=48 and np.isfinite(base[j]):
            # This is an explicit validation-derived experimental tolerance, not a universal accuracy guarantee.
            limit=max(.001,float(np.quantile(vb,.9)));record['error_limit']=limit
            lstm_ok=len(series[key])>=120 if key.startswith('home') else True
            record.update(lstm_residual_quantile=float(np.quantile(ve,.9)),baseline_residual_quantile=float(np.quantile(vb,.9)),lstm_eligible=bool(lstm_ok and record['lstm_error']<=limit and record['lstm_error']<record['baseline_error']),baseline_eligible=bool(record['baseline_error']<=limit))
            candidates=[('statistical',record['baseline_validation'],record['baseline_error'],vb)]
            if record['lstm_eligible']:candidates.append(('lstm',record['lstm_validation'],record['lstm_error'],ve))
            candidates=sorted(candidates,key=lambda x:x[1]);method,_,holdout,residual=candidates[0]
            # Do not select using holdout. If preferred method fails, validate other method's holdout independently; retain reason.
            if holdout>limit:
                candidates=[c for c in candidates if c[2]<=limit]
                if candidates:method,_,holdout,residual=candidates[0]
                else:method='none'
            if method!='none':record.update(method=method,reason='Passed validation-derived tolerance on independent holdout',residual_quantile=float(np.quantile(residual,.9)))
            else:record['reason']='Neither method passed validation-derived tolerance'
        results[key]=record
    return results,base

def horizon_diagnostics(net,a,settings,mean,sd,tr,va,horizons=(1,3,6,12)):
    """Rolling-origin recursive errors on the holdout; all intermediate actuals hidden."""
    base=baseline(a,tr);out={}
    with torch.no_grad():
        for h in horizons:
            origins=list(range(max(va,settings.lookback),len(a)-h+1));results={}
            if not origins:
                out[str(h)]={'origins':0,'series':{}};continue
            hist=np.stack([a[i-settings.lookback:i] for i in origins]);pred=[]
            for _ in range(h):
                present=np.isfinite(hist);inp=np.concatenate((np.where(present,(hist-mean)/sd,0),present.astype(hist.dtype)),axis=2)
                step=net(tensor_for(net,inp)).numpy()*sd[:5]+mean[:5]
                step=np.where(np.isfinite(step)&(step>-1),step,np.nan);pred.append(step)
                nextrow=np.concatenate((step,np.full((len(origins),a.shape[1]-5),np.nan)),axis=1)
                hist=np.concatenate((hist[:,1:,:],nextrow[:,None,:]),axis=1)
            predicted=np.prod(1+np.stack(pred,axis=1),axis=1)-1
            actual=np.prod(1+np.stack([a[i:i+h,:5] for i in origins]),axis=1)-1
            reference=(1+base)**h-1
            for j,k in enumerate(TARGETS):
                verified=np.isfinite(actual[:,j]);mask=verified&np.isfinite(predicted[:,j])&np.isfinite(reference[j]);n=int(mask.sum())
                results[k]={'verified_origins':int(verified.sum()),'compared_origins':n,'invalid_model_origins':int((verified&~np.isfinite(predicted[:,j])).sum()),'lstm':float(errors(predicted[mask,j],actual[mask,j],j).mean()) if n else None,'statistical':float(errors(reference[j],actual[mask,j],j).mean()) if n else None,'unit':'cumulative return error in percentage points' if j==2 else 'cumulative level MAPE (%)'}
            out[str(h)]={'origins':len(origins),'series':results}
    return out

def generate(net,months,a,series,settings,mean,sd,methods,base,version,horizon=120):
    rows=[];generated=datetime.now(timezone.utc).replace(tzinfo=None);idx={m:i for i,m in enumerate(months)}
    for j,key in enumerate(TARGETS):
        method=methods[key]['method']
        if method=='none' or not series[key]:continue
        anchor=max(series[key]);i=idx[anchor];level=series[key][anchor];history=[r.copy() for r in a[max(0,i-settings.lookback+1):i+1]]
        if len(history)<settings.lookback:continue
        for h in range(1,horizon+1):
            raw=np.asarray(history[-settings.lookback:]);present=np.isfinite(raw);x=np.concatenate((np.where(present,(raw-mean)/sd,0),present.astype(raw.dtype)),axis=1)
            with torch.no_grad():p=net(tensor_for(net,x[None])).numpy()[0]*sd[:5]+mean[:5]
            chosen=np.array([p[k] if methods[t]['method']=='lstm' else base[k] if methods[t]['method']=='statistical' else np.nan for k,t in enumerate(TARGETS)])
            chosen=np.where(np.isfinite(chosen)&(chosen>-1),chosen,np.nan);change=float(chosen[j]);history.append(np.concatenate((chosen,np.full(a.shape[1]-5,np.nan))).astype(a.dtype))
            if not math.isfinite(change):break
            level=change if key=='stock' else level*(1+change)
            if not math.isfinite(level) or (key!='stock' and level<=0):break
            # One-step residual-based uncertainty illustration; not a calibrated 120-month interval.
            width=methods[key]['residual_quantile']/100*math.sqrt(h)
            low=max(-.999,level-width) if key=='stock' else max(0.,level*(1-width));high=level+width if key=='stock' else level*(1+width)
            rows.append(dict(model_id=version,series=key,region='US' if key=='stock' else CITY,month=str(pd.Period(anchor,'M')+h),generated_at=generated,as_of=anchor,method=method,value=float(level),low=float(low),high=float(high)))
    return rows

def all_forecasts(net,months,a,series,settings,mean,sd,methods,base,version):
    out=[]
    for method,tag in [('lstm','lstm'),('statistical','baseline')]:
        selection={k:{**v,'method':method if v[tag+'_eligible'] else 'none','residual_quantile':v[tag+'_residual_quantile']} for k,v in methods.items()}
        out.extend(generate(net,months,a,series,settings,mean,sd,selection,base,version))
    return out

def downturn_window(a,lookback,validation_end):
    # Stress window is selected by actual housing decline and verified coverage only,
    # never by the model's test errors. Use a 12-month validation window immediately
    # before the stress test. Do not require rental history to exist in older downturns.
    eligible=[]
    for i in range(max(lookback+36,60),validation_end-11):
        window=a[i:i+12,0]
        if not np.isfinite(window).all() or np.prod(1+window)>=1:continue
        fit_end=i-12
        counts=[(int(np.isfinite(a[lookback:fit_end,j]).sum()),int(np.isfinite(a[fit_end:i,j]).sum()),int(np.isfinite(a[i:i+12,j]).sum())) for j in range(5)]
        covered=sum(f>=24 and v>=6 and t>=6 for f,v,t in counts)
        if counts[0][0]>=24 and counts[0][1]>=6:eligible.append((-covered,float(np.prod(1+window)),i))
    return min(eligible)[2] if eligible else None

def downturn_test(a,series,months,settings,epochs,progress,validation_end=None,seed=None):
    if validation_end is None:_,validation_end=split(a,settings.lookback)
    i=downturn_window(a,settings.lookback,validation_end)
    if i is None:return None
    fit_end=i-12
    # Separate refit uses ONLY pre-downturn data; same configured budget and policy.
    seed=resolve_seed(seed);progress(f"Downturn refit seed: {seed}")
    net,mean,sd,_=fit_model(a[:i],settings,epochs,fit_end,i,seed=seed,progress=lambda _:None)
    p=predict_rows(net,a[:i+12],settings.lookback,mean,sd);base=baseline(a,fit_end);result={}
    for j,key in enumerate(TARGETS):
        actual=a[i:i+12,j];mask=np.isfinite(actual)&np.isfinite(p[i:i+12,j]);count=int(mask.sum());fit=int(np.isfinite(a[settings.lookback:fit_end,j]).sum());val=int(np.isfinite(a[fit_end:i,j]).sum());ok=fit>=24 and val>=6 and count>=6
        result[key]={'months':count,'fit_months':fit,'validation_months':val,'lstm':float(errors(p[i:i+12,j][mask],actual[mask],j).mean()) if ok else None,'statistical':float(errors(base[j],actual[mask],j).mean()) if ok and np.isfinite(base[j]) else None,'coverage_passed':ok}
    progress('Independent downturn test: '+months[i]+' through '+months[i+11]);return {'seed':seed,'first':months[i],'last':months[i+11],'fit_through':months[fit_end-1],'validation_through':months[i-1],'series':result}

def qualify(methods,downturn):
    for key,record in methods.items():
        candidates=[]
        if downturn:
            d=downturn['series'][key]
            for method,tag in [('lstm','lstm'),('statistical','baseline')]:
                if record[tag+'_eligible'] and d['months']>=6 and d[method] is not None and d[method]<=record['error_limit']:candidates.append((record[tag+'_validation'],method,tag))
        if candidates:
            # Under the report's rule, LSTM must beat the recent baseline.
            _,method,tag=min(candidates,key=lambda x:(x[1]!='lstm',x[0]));record.update(method=method,residual_quantile=record[tag+'_residual_quantile'],reason='Passed recent holdout and independent downturn; selected by validation error among qualified methods')
        else:
            reasons=[]
            if not record['lstm_eligible'] and not record['baseline_eligible']:reasons.append('neither method met recent holdout accuracy/coverage limits')
            if not downturn:reasons.append('no qualifying independent 12-month housing downturn in verified history')
            else:
                d=downturn['series'][key]
                if not d.get('coverage_passed',d['months']>=6):reasons.append(f'insufficient downturn coverage: fit {d.get("fit_months")}, validation {d.get("validation_months")}, test {d["months"]} months')
                else:reasons.append(f'downturn errors LSTM={d["lstm"]}, statistical={d["statistical"]}; limit={record["error_limit"]}')
            record.update(method='none',reason='; '.join(reasons))
    return methods

def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()

def train_candidate(repo,epochs=40,optional=(),settings=None,progress=print,stop_requested=None,resume=None):
    settings=replace(settings or TrainingSettings(),bias=True,bias_init=0.)
    if resume is None:
        _,rows=repo.snapshot();months,a,series,features=prepare(rows,optional);tr,va=split(a,settings.lookback)
    else:
        frozen,checkpoint,parent=resume;settings=TrainingSettings(**frozen['settings']);rows=[{'source':k,'region':CITY if k in ('home','home_lower','home_upper','rent') else 'US','month':m,'value':v} for k,values in frozen['series'].items() for m,v in values.items()];months,a,series,features=prepare(rows,frozen['features'][5:]);tr,va=frozen['split']
    version=uuid.uuid4().hex;started=datetime.now(timezone.utc);folder=ROOT/'runtime'/'models'/ (started.strftime('%Y-%m-%d_%H-%M-%S_UTC')+'_'+version);folder.mkdir(parents=True,exist_ok=False)
    progress('Training five-output candidate '+version[:8]+'; no historical estimates are training targets.')
    seed=new_seed() if resume is None else frozen['seed'];progress(f'Training seed: {seed}')
    diag={}
    try:
        net,mean,sd,best=fit_model(a[:va],settings,epochs,tr,va,seed=seed,progress=progress,stop_requested=stop_requested,checkpoint_folder=folder/'checkpoints',diagnostics=diag,initial=checkpoint['model'] if resume is not None else None,initial_optimizer=checkpoint['optimizer'] if resume is not None else None)
    except Exception as exc:
        write_report(folder,'TrainingSummary.txt',{'error':f'{type(exc).__name__}: {exc}','settings':str(settings),'data':split_report(a,months,features,settings.lookback,tr,va)});raise
    if not diag['history']:
        write_report(folder,'TrainingSummary.txt',{'incomplete':True,**diag});raise ValueError('Training stopped before any new epoch completed')
    if resume is not None:diag.update(resumed_from=parent,resumed_epoch=checkpoint['epoch'])
    history=diag.pop('history');diag.update(started_at=started.isoformat(),finished_at=datetime.now(timezone.utc).isoformat(),settings=__import__('dataclasses').asdict(settings),seed=seed,validation=validation_metrics(net,a,settings,mean,sd,tr,va),data=split_report(a,months,features,settings.lookback,tr,va),notice='No holdout metrics used to fit or rank checkpoints.')
    write_report(folder,'TrainingSummary.txt',diag)
    with (folder/'TrainingEpochs.csv').open('w',newline='',encoding='utf8') as f:
        writer=csv.DictWriter(f,fieldnames=list(history[0]));writer.writeheader();writer.writerows(history)
    methods={k:{'lstm_error':None,'baseline_error':None,'method':'none','reason':'Awaiting independent testing','lstm_validation':v['lstm'],'baseline_validation':v['statistical']} for k,v in diag['validation'].items()};predictions=[]
    from dataclasses import asdict
    frozen=folder/'training-data.json';weights=folder/'weights.pt';frozen.write_text(json.dumps({'months':months,'series':series,'features':list(features),'settings':asdict(settings),'epochs':epochs,'seed':seed,'split':[tr,va]},allow_nan=False),encoding='utf8');torch.save(net.state_dict(),weights)
    meta={'protocol':'five-v1','baseline_policy':BASELINE_POLICY,'diagnostic_version':4,'output_head':settings.output_head,'precision':'float64','training_summary':{k:v for k,v in diag.items() if k!='data'},'evaluation_policy':{'test_months':months[va:]},'features':list(features),'first_month':months[0],'last_month':months[-1],'train_through':months[tr-1],'validation_through':months[va-1],'started_at':started.isoformat(),'trained_at':datetime.now(timezone.utc).isoformat(),'data_coverage':{k:{'first':min(v) if v else None,'last':max(v) if v else None,'verified_months':len(v)} for k,v in series.items()},'training_data_path':str(frozen.relative_to(ROOT)),'best_epoch':best,'epochs':epochs,'seed':seed,'learning_rate':settings.learning_rate,'hidden':settings.hidden,'layers':settings.layers,'lookback':settings.lookback,'mean':mean.tolist(),'sd':sd.tolist(),'methods':methods,'admin_tested':False,'eligible':False,'reason':'Five-output candidate saved; independent testing and approval required.','artifact_sha256':sha(weights),'training_data_sha256':sha(frozen),'range_note':'Illustrative one-step residual ranges, widened by square root of horizon; not calibrated ten-year prediction intervals.'}
    (folder/'metadata.json').write_text(json.dumps(meta,indent=2,allow_nan=False),encoding='utf8')
    with repo.engine.begin() as c:
        # Every completed candidate is independently retained until explicitly archived.
        c.execute(insert(models).values(id=version,state='candidate',metadata_json=meta,artifact=str(weights.relative_to(ROOT))))
        if predictions:c.execute(insert(series_forecasts),predictions)
    progress('Candidate '+version+' saved. Independent testing required.');return version

def resume_candidate(repo,version,epochs,progress=print,stop_requested=None):
    from .sql import read
    record=next((m for m in repo.rows(read.model_rows()) if m['id']==version and m['state']=='candidate'),None)
    if record is None:raise ValueError('Select a saved candidate, not the active or archived model')
    meta=record['metadata_json'];root=(ROOT/'runtime'/'models').resolve()
    if meta.get('baseline_policy')!=BASELINE_POLICY or meta.get('protocol')!='five-v1':raise ValueError('Old model format: train a new candidate')
    f=(ROOT/meta['training_data_path']).resolve();w=(ROOT/record['artifact']).resolve()
    if not f.is_relative_to(root) or not w.is_relative_to(root) or sha(f)!=meta['training_data_sha256'] or sha(w)!=meta['artifact_sha256']:raise ValueError('Frozen model checksum mismatch')
    cp=(w.parent/'checkpoints'/f"epoch-{int(meta['best_epoch']):06}.pt").resolve()
    if not cp.is_relative_to(w.parent) or not cp.is_file():raise ValueError('Best checkpoint not available; train a new candidate')
    saved=torch.load(cp,map_location='cpu',weights_only=True);best=torch.load(w,map_location='cpu',weights_only=True)
    if saved['epoch']!=meta['best_epoch'] or set(best)!=set(saved['model']) or not all(torch.equal(best[k],saved['model'][k]) for k in best):raise ValueError('Checkpoint does not match the saved best weights')
    frozen=json.loads(f.read_text(encoding='utf8'));progress(f"Resuming {version[:8]} from best epoch {saved['epoch']}; frozen verified data retained")
    return train_candidate(repo,epochs,progress=progress,stop_requested=stop_requested,resume=(frozen,saved,version))


def compatibility_check(series,methods,stored,published):
    available={k for k,v in methods.items() if v['method']!='none' and sum(r['series']==k and r['method']==v['method'] for r in stored)>=12}
    compatible=False;compatibility_details={}
    if {'rent','stock'}<=available and available.intersection(('home','home_lower','home_upper')):
        from .finance import simulate
        from .gaps import inflation_rate,inflation_value
        cpi={r['month']:r['value'] for r in published if r['source']=='cpi' and r['region']=='US'};rates={r['month']:r['value'] for r in published if r['source']=='rate30' and r['region']=='US'}
        for home in ('home','home_lower','home_upper'):
            if home not in available:continue
            maps={k:dict(series[k])|{r['month']:r['value'] for r in stored if r['series']==k and r['method']==methods[k]['method'] and r['month'] not in series[k]} for k in (home,'rent','stock')}
            anchor=max(max(series[k]) for k in (home,'rent','stock'));dates=pd.period_range(anchor,periods=13,freq='M').astype(str)
            try:
                rate=rates[max(m for m in rates if m<=anchor)];inflation=inflation_rate(cpi);rows=[dict(month=m,home=maps[home][m],rent=maps['rent'][m],stock=maps['stock'][m],cpi=inflation_value(cpi,m,inflation),rate=rate) for m in dates]
                ok=all(r['cpi'] is not None for r in rows) and math.isfinite(simulate(rows,rows[0]['home']*.3)['final']['buy']);compatible|=ok;compatibility_details[home]='Pass' if ok else 'Missing CPI or nonfinite result'
            except (ValueError,KeyError,TypeError,OverflowError) as exc:compatibility_details[home]=f'{type(exc).__name__}: {exc}'
    return available,compatible,compatibility_details

def _test_candidate(repo,record,progress=print):
    version=record['id'];meta=dict(record['metadata_json']);
    if meta.get('baseline_policy')!=BASELINE_POLICY and meta.get('admin_tested'):
        raise ValueError('Previously tested legacy baseline candidate: train a new candidate for the revised baseline; existing artifacts preserved')
    meta['baseline_policy']=BASELINE_POLICY
    folder=(ROOT/'runtime'/'models').resolve();weights=(ROOT/record['artifact']).resolve();frozen=(ROOT/meta['training_data_path']).resolve() if meta.get('training_data_path') else folder/(version+'-five.json')
    if not weights.is_relative_to(folder) or not frozen.is_relative_to(folder) or sha(weights)!=meta['artifact_sha256'] or sha(frozen)!=meta['training_data_sha256']:raise ValueError('Frozen candidate files do not match recorded checksums')
    data=json.loads(frozen.read_text());rows=[{'source':k,'region':CITY if k in ('home','home_lower','home_upper','rent') else 'US','month':m,'value':v} for k,s in data['series'].items() for m,v in s.items()];months,a,series,features=prepare(rows,data['features'][5:]);settings=TrainingSettings(**data['settings']);tr,va=data.get('split',[int(len(a)*.6),int(len(a)*.8)]);mean=np.asarray(meta['mean'],np.float64);sd=np.asarray(meta['sd'],np.float64)
    torch.set_num_threads(1);net=restore_net(len(features),settings,torch.load(weights,map_location='cpu',weights_only=True));
    if next(net.parameters()).dtype==torch.float32:a=a.astype(np.float32);mean=mean.astype(np.float32);sd=sd.astype(np.float32)
    progress('Testing 1/5: scoring verified holdout observations and baselines')
    methods,base=score(net,a,settings,mean,sd,tr,va,series,legacy=meta.get('diagnostic_version',0)<3)
    progress('Testing 2/5: generating and reproducing frozen forecasts')
    expected=all_forecasts(net,months,a,series,settings,mean,sd,methods,base,version)
    stored=repo.rows(select(series_forecasts).where(series_forecasts.c.model_id==version))
    # On first independent test, replay a separately loaded copy of the exact frozen weights.
    # On later tests, also compare against the immutable stored forecast rows.
    first_test=meta.get('diagnostic_version',0)>=3 and not meta.get('admin_tested') and not stored
    if first_test:
        replay=restore_net(len(features),settings,torch.load(weights,map_location='cpu',weights_only=True))
        stored=all_forecasts(replay,months,a,series,settings,mean,sd,methods,base,version)
    actual={(r['series'],r['month'],r['method']):r for r in stored}
    reproduced=bool(expected) and len(expected)==len(actual) and all((r['series'],r['month'],r['method']) in actual and all(math.isclose(r[k],actual[(r['series'],r['month'],r['method'])][k],rel_tol=1e-6,abs_tol=1e-7) for k in ('value','low','high')) for r in expected)
    progress('Testing 3/5: independent downturn evaluation')
    downturn=downturn_test(a,series,months,settings,data['epochs'],progress,validation_end=va,seed=(meta.get('downturn_evaluation') or {}).get('seed'));qualify(methods,downturn)
    _,published=repo.snapshot()
    progress('Testing 4/5: current data and output compatibility')
    available,compatible,compatibility_details=compatibility_check(series,methods,stored,published)
    for k in TARGETS:
        if k not in available:methods[k]['method']='none'
    eligible=bool(reproduced and downturn and any(v['method']!='none' for v in methods.values()))
    progress('Testing 5/5: cumulative diagnostics and saving evidence')
    write_report(weights.parent,'TestingSummary.txt',{'model':version,'data':split_report(a,months,features,settings.lookback,tr,va),'methods':methods,'downturn':downturn,'downturn_note':'No qualifying earlier downturn window; missing evidence is not a pass' if downturn is None else 'Retrospective chronological refit on pre-downturn data only; configuration may have been selected using later validation data.','reproduction':{'passed':reproduced,'expected_rows':len(expected),'stored_rows':len(stored)},'available_outputs':sorted(available),'compatibility':{'passed':compatible,'details':compatibility_details,'reason':'Each output qualifies separately; complete comparisons require compatible home, rent and stock coverage'},'eligible':eligible,'horizon_diagnostics':horizon_diagnostics(net,a,settings,mean,sd,tr,va),'notice':'One-month errors; forecast ranges are illustrative, not calibrated long-range intervals.'})
    meta.update(methods=methods,admin_tested=True,artifact_reproduced=reproduced,downturn_evaluation=downturn,compatibility_passed=compatible,eligible=eligible,reason='Required prototype holdout, downturn and compatibility checks passed; administrator approval required.' if eligible else 'Candidate not eligible: no qualifying outputs or missing independent evidence / frozen forecast reproduction.',tested_at=datetime.now(timezone.utc).isoformat())
    with repo.engine.begin() as c:
        changed=c.execute(update(models).where(models.c.id==version,models.c.state=='candidate').values(metadata_json=meta))
        if changed.rowcount!=1:raise ValueError('Candidate state changed during testing')
        if first_test and reproduced and stored:c.execute(insert(series_forecasts),stored)
    if meta.get('training_data_path'):
        manifest=weights.parent/'metadata.json';tmp=manifest.with_suffix('.tmp');tmp.write_text(json.dumps(meta,indent=2,allow_nan=False),encoding='utf8');tmp.replace(manifest)
    progress(meta['reason']);return meta


def test_candidate(repo,record,progress=print):
    try:return _test_candidate(repo,record,progress)
    except Exception as exc:
        path=(ROOT/record['artifact']).resolve().parent
        if path.is_relative_to((ROOT/'runtime'/'models').resolve()) and path.is_dir() and record['id'] in path.name:
            write_report(path,'TestingSummary.txt',{'model':record['id'],'eligible':False,'error':f'{type(exc).__name__}: {exc}','tested_at':datetime.now(timezone.utc).isoformat()})
        raise
