# /marketmirror/gap_engine.py
"""Offline, series-specific LSTM reconstruction. Never writes raw observations."""
from pathlib import Path
import copy, json, hashlib, math
import numpy as np
import pandas as pd
import torch
from torch import nn
from .initialization import resolve_seed, random_initial_parameters, parameter_checksum
from .gap_policy import audit
from .indicators import INDICATORS

SERIES=('home','home_lower','home_upper','rent','stock','rate30','rate15','cpi','fhfa')
CITY='San Diego, CA'
LOCAL={'home','home_lower','home_upper','rent','fhfa'}

def observed_maps(rows):
    out={k:{} for k in (*SERIES,*INDICATORS,'rent_cpi')}
    for r in rows:
        k=r['source'];v=float(r['value'])
        if k in out and r['region']==(CITY if k in LOCAL else 'US') and math.isfinite(v) and (v>-1 if k=='stock' else v>0):out[k][r['month']]=v
    return out

class GapNet(nn.Module):
    def __init__(self,features,hidden=16,seed=None,initialize=True):
        super().__init__();self.lstm=nn.LSTM(features*2,hidden,batch_first=True,bidirectional=True,dtype=torch.float64);self.head=nn.Linear(hidden*2,1,dtype=torch.float64);self.initialization_seed=random_initial_parameters(self,seed) if initialize else None
    def forward(self,x):return self.head(self.lstm(x)[0]).squeeze(-1)

def gap_blocks(data,key,policy):
    values=data[key]
    if not values:return []
    permitted=[m for m,reasons in audit(values,policy).items() if not reasons]
    blocks=[]
    for m in sorted(permitted):
        if not blocks or pd.Period(m,'M')-1!=pd.Period(blocks[-1][-1],'M'):blocks.append([])
        blocks[-1].append(m)
    out=[('internal',b) for b in blocks]
    if key in {'home','home_lower','home_upper','rent'} and policy.backfill_years:
        # Only earlier dates with at least one contemporaneous verified supporting input.
        support=sorted({m for k in ('home','home_lower','home_upper','fhfa') if k!=key for m in data[k] if m<min(values)})
        if support:
            start=max(pd.Period(min(support),'M'),pd.Period(min(values),'M')-min(policy.backfill_years*12,60))
            dates=pd.period_range(start,pd.Period(min(values),'M')-1,freq='M').astype(str).tolist()
            if dates:out.append(('leading',dates))
    return out

def make_example(data,key,first,length,kind,context,mean,sd,available=None):
    first=pd.Period(first,'M');left=context if kind=='internal' else 0;right=context
    months=pd.period_range(first-left,periods=left+length+right,freq='M').astype(str)
    features=(key,)+tuple(k for k in SERIES if k!=key)
    raw=np.array([[data[k].get(m,np.nan) for k in features] for m in months],dtype=np.float64)
    if available is not None:raw[:,~np.asarray(available,dtype=bool)]=np.nan
    if kind=='leading' and not np.isfinite(raw[left:left+length,1:]).any(axis=1).all():return None
    # All target values in the hidden block are removed, even in training.
    y=raw[left:left+length,0].copy();raw[left:left+length,0]=np.nan
    if not np.isfinite(raw[left+length:,0]).all() or (left and not np.isfinite(raw[:left,0]).all()):return None
    present=np.isfinite(raw)
    x=np.concatenate((np.where(present,(raw-mean)/sd,0),present.astype(np.float64)),axis=1)
    baseline=np.linspace(raw[left-1,0],raw[left+length,0],length+2)[1:-1] if left else np.full(length,raw[left+length,0])
    return x,y,baseline,left

def local_example(ex):
    """Relative local coordinates; the hidden target is never used as an input."""
    x,y,baseline,left=ex
    x=x.copy();features=x.shape[1]//2
    # Inputs are already normalized globally; subtract the observed local anchor
    # and scale each channel using only visible context, not the hidden target.
    for j in range(features):
        present=x[:,features+j]>0
        if present.any():
            anchor=x[present,j][0];scale=max(1.,float(np.max(np.abs(x[present,j]-anchor))))
            x[present,j]=(x[present,j]-anchor)/scale
    scale=np.maximum(np.abs(baseline),1.)
    # Learn a relative deviation from the interpolation, not an absolute price level.
    return x,y,baseline,left,scale


def fit_gap(data,key,kind,length,epochs=1000,context=6,hidden=16,alpha=.003,seed=None,progress=print,checkpoint=None,reset=False,stop_requested=None,validation_only=False):
    if length<1 or kind not in ('internal','leading'):raise ValueError('Invalid gap shape')
    values=data[key];months=pd.period_range(min(values),max(values),freq='M').astype(str).tolist();n=len(months);cuts=(0,int(n*.6),int(n*.8),n)
    features=(key,)+tuple(k for k in SERIES if k!=key)
    raw=np.array([[data[k].get(m,np.nan) for k in features] for m in months[:cuts[1]]],np.float64)
    finite=np.isfinite(raw);count=finite.sum(0);mean=np.divide(np.nansum(raw,0),count,out=np.zeros(len(features)),where=count>0);sd=np.maximum(np.sqrt(np.divide(np.where(finite,(raw-mean)**2,0).sum(0),count,out=np.ones(len(features)),where=count>0)),1e-6)
    groups=[];left=context if kind=='internal' else 0
    for lo,hi in zip(cuts,cuts[1:]):
        # No overlap across splits. Evaluation uses non-overlapping hidden blocks.
        stride=1 if lo==0 else length
        examples=[make_example(data,key,months[i],length,kind,context,mean,sd,count>0) for i in range(lo+left,hi-length-context+1,stride)]
        examples=[e for e in examples if e is not None and np.isfinite(e[1]).all()]
        if len(examples)<(12 if lo==0 else 3):return None,{'passed':False,'reason':'Insufficient independent complete blocks for this exact gap length and shape','series':key,'kind':kind,'length':length,'split_counts':[len(g) for g in groups]+[len(examples)]}
        groups.append(examples)
    # Never teach the model from generated data; only the raw verified target is scored.
    relative=kind=='internal'
    def tensors(g):
        if relative:
            examples=[local_example(e) for e in g]
            return torch.tensor(np.stack([e[0] for e in examples])),torch.tensor(np.stack([(e[1]-e[2])/e[4]*100 for e in examples]))
        return torch.tensor(np.stack([e[0] for e in g])),torch.tensor(np.stack([(e[1]-mean[0])/sd[0] for e in g]))
    identity=hashlib.sha256(json.dumps({'protocol':'gap-local-v1','key':key,'kind':kind,'length':length,'context':context,'hidden':hidden,'alpha':alpha,'data':{k:data[k] for k in SERIES}},sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
    torch.set_num_threads(1);saved=None
    if checkpoint is not None and checkpoint.exists() and not reset:
        saved=torch.load(checkpoint,map_location='cpu',weights_only=True)
        if saved.get('identity')!=identity:
            raise ValueError(f'Gap {key} {kind}/{length}: checkpoint data/settings changed; select Start fresh gap attempt in Admin')
    seed=saved['seed'] if saved is not None else resolve_seed(seed)
    net=GapNet(len(features),hidden,seed=seed,initialize=saved is None)
    initial_checksum=saved['initial_checksum'] if saved is not None else parameter_checksum(net)
    opt=torch.optim.Adam(net.parameters(),lr=alpha)
    scheduler=torch.optim.lr_scheduler.ReduceLROnPlateau(opt,mode='min',factor=.5,patience=100,min_lr=1e-6)
    x,y=tensors(groups[0]);vx,vy=tensors(groups[1]);best=None;best_loss=math.inf;best_epoch=0;completed=0
    if saved is not None:
        net.load_state_dict(saved['model']);opt.load_state_dict(saved['optimizer']);scheduler.load_state_dict(saved['scheduler'])
        best=saved['best'];best_loss=saved['best_loss'];best_epoch=saved['best_epoch'];completed=saved['epoch']
        if saved.get('best_optimizer') is not None and epochs>completed:
            net.load_state_dict(best);opt.load_state_dict(saved['best_optimizer']);scheduler.load_state_dict(saved['best_scheduler'])
    best_optimizer=saved.get("best_optimizer") if saved else None;best_scheduler=saved.get("best_scheduler") if saved else None
    progress(f"Gap {key} {kind}/{length}: {'resuming from epoch '+str(completed) if saved is not None else 'new'} seed={seed}; initial parameter SHA256={initial_checksum}")
    def save_checkpoint():
        if checkpoint is None:return
        checkpoint.parent.mkdir(parents=True,exist_ok=True);tmp=checkpoint.with_suffix('.tmp')
        torch.save({'identity':identity,'seed':seed,'initial_checksum':initial_checksum,'epoch':completed,'model':net.state_dict(),'optimizer':opt.state_dict(),'scheduler':scheduler.state_dict(),'best':best,'best_loss':best_loss,'best_epoch':best_epoch,'best_optimizer':best_optimizer,'best_scheduler':best_scheduler},tmp);tmp.replace(checkpoint)
    resume_start=completed
    for epoch in range(completed+1,epochs+1):
        if stop_requested and stop_requested():
            if completed:save_checkpoint()
            raise ValueError("Gap training stopped by administrator; checkpoint retained")
        net.train();opt.zero_grad();loss=(net(x)[:,left:left+length]-y).square().mean()
        if not torch.isfinite(loss):raise ValueError('Nonfinite gap training loss')
        loss.backward();grad=torch.nn.utils.clip_grad_norm_(net.parameters(),1.)
        if not torch.isfinite(grad):raise ValueError('Nonfinite gap gradient')
        opt.step();net.eval()
        with torch.no_grad():val=float((net(vx)[:,left:left+length]-vy).square().mean())
        if not math.isfinite(val):raise ValueError('Nonfinite gap validation loss')
        if val<best_loss:best_loss=val;best=copy.deepcopy(net.state_dict());best_epoch=epoch;best_optimizer=copy.deepcopy(opt.state_dict());best_scheduler=copy.deepcopy(scheduler.state_dict())
        scheduler.step(val);completed=epoch
        if epoch==1 or epoch%100==0 or epoch==epochs:
            save_checkpoint();progress(f'Gap {key} {kind}/{length}: epoch {epoch}/{epochs}, validation {val:.8f}, best {best_loss:.8f} at {best_epoch}, alpha {opt.param_groups[0]["lr"]:g}')
        if epoch>=100 and epoch-max(best_epoch, resume_start)>=100:
            save_checkpoint();progress(f'Gap {key}: early stopping at {epoch}; best {best_epoch}');break
    if best is None:raise ValueError('No completed gap training epoch')
    progress(f'Gap {key} {kind}/{length}: best epoch {best_epoch}, validation {best_loss:.8f}')
    net.load_state_dict(best);net.eval()
    def evidence(g):
        xx,_=tensors(g)
        with torch.no_grad():p=net(xx)[:,left:left+length].numpy()
        if relative:
            reference=np.stack([e[2] for e in g]);p=reference+p*np.maximum(np.abs(reference),1.)/100
        else:p=p*sd[0]+mean[0]
        actual=np.stack([e[1] for e in g]);reference=np.stack([e[2] for e in g]);err=np.abs(p-actual);base=np.abs(reference-actual)
        physical=bool(np.isfinite(p).all() and (p>(-1 if key=='stock' else 0)).all())
        return {'lstm_mae':float(err.mean()),'baseline_mae':float(base.mean()),'baseline_p90':float(np.quantile(base,.9)),'blocks':len(g),'physical':physical}
    val=evidence(groups[1]);
    if validation_only:return best,{'validation':val,'best_epoch':best_epoch,'seed':seed,'hidden':hidden,'alpha':alpha,'context':context,'epochs':completed}
    test=evidence(groups[2]);limit=val['baseline_p90'];passed=val['physical'] and test['physical'] and val['lstm_mae']<=val['baseline_mae'] and test['lstm_mae']<=test['baseline_mae'] and test['lstm_mae']<=limit
    meta={'passed':bool(passed),'series':key,'kind':kind,'length':length,'context':context,'hidden':hidden,'alpha':alpha,'seed':seed,'initial_parameter_sha256':initial_checksum,'epochs':completed,'best_epoch':best_epoch,'best_validation_loss':best_loss,'transform':'local-relative-v1' if relative else 'absolute-v1','mean':mean.tolist(),'sd':sd.tolist(),'features':list(features),'available':(count>0).tolist(),'fit_through':months[cuts[1]-1],'validation_through':months[cuts[2]-1],'test_through':months[-1],'validation':val,'test':test,'error_limit':limit,'reason':'Passed independent exact-shape reconstruction' if passed else 'Did not beat validation and held-out reference or violated physical bounds'}
    progress(f"Gap {key} {kind}/{length}: {meta['reason']}; validation MAE {val['lstm_mae']:.6g} vs {val['baseline_mae']:.6g}; test MAE {test['lstm_mae']:.6g} vs {test['baseline_mae']:.6g}")
    return best,meta

def reconstruct(data,folder,policy,progress=print,backcast=True):
    estimates={k:{} for k in SERIES};report=[]
    for key in SERIES:
        for kind,block in gap_blocks(data,key,policy):
            if kind=='leading':continue
            p=folder/f'{key}-{kind}-{len(block)}.json'
            if not p.is_file():
                fallback=qualified_interpolation(data,key,block)
                if fallback:estimates[key].update(fallback);report.append({'series':key,'first':block[0],'count':len(fallback),'method':'Validated linear interpolation'});continue
                report.append({'series':key,'kind':kind,'length':len(block),'reason':'No qualified model or interpolation','first':block[0]});continue
            meta=json.loads(p.read_text(encoding='utf8'))
            w=folder/Path(meta.get('artifact','missing.pt')).name
            if not w.is_file() or not meta.get('passed') or not meta.get('approved') or meta.get('sha256')!=hashlib.sha256(w.read_bytes()).hexdigest() or (meta.get('series'),meta.get('kind'),meta.get('length'))!=(key,kind,len(block)):continue
            ex=make_example(data,key,block[0],len(block),kind,meta['context'],np.array(meta['mean']),np.array(meta['sd']),meta.get('available'))
            if ex is None:report.append({'series':key,'first':block[0],'reason':'Verified context unavailable'});continue
            net=GapNet(len(SERIES),meta['hidden'],initialize=False);net.load_state_dict(torch.load(w,map_location='cpu',weights_only=True));net.eval()
            relative=meta.get('transform')=='local-relative-v1'
            if relative:ex=local_example(ex)
            with torch.no_grad():values=net(torch.tensor(ex[0][None]))[0,ex[3]:ex[3]+len(block)].numpy()
            if relative:values=ex[2]+values*ex[4]/100
            else:values=values*meta['sd'][0]+meta['mean'][0]
            if not np.isfinite(values).all() or not (values>(-1 if key=='stock' else 0)).all():report.append({'series':key,'first':block[0],'reason':'Invalid model output'});continue
            for month,value in zip(block,values):
                estimates[key][month]={'value':float(value),'source':key,'method':'LSTM historical reconstruction','model':meta['sha256'],'kind':kind,'gap_length':len(block),'independent_mae':meta['test']['lstm_mae']}
            progress(f'Reconstructed {key}: {block[0]}–{block[-1]}');report.append({'series':key,'first':block[0],'last':block[-1],'count':len(block),'model':meta['sha256']})
    if backcast and policy.backfill_years:
        from .bounded_backcast import reconstruct_leading
        # Only extend the limiting shared history, not every individual source back unnecessarily.
        starts=[min(data[k]) for k in ('home','home_lower','home_upper','rent') if data.get(k)]
        if starts:
            earliest=str(pd.Period(max(starts),'M')-min(60,policy.backfill_years*12))
            for key in ('home','home_lower','home_upper','rent'):
                if not data.get(key):continue
                months=min(60,max(0,pd.Period(min(data[key]),'M').ordinal-pd.Period(earliest,'M').ordinal))
                if months>=12:
                    values,evidence=reconstruct_leading(data,key,months,progress);estimates[key].update(values);report.append(evidence)
    return estimates,report

def train_needed(data,folder,policy,epochs=1000,approve=False,progress=print,reset=False,automatic=False,stop_requested=None,settings=None):
    settings=settings or {}
    folder.mkdir(parents=True,exist_ok=True);results=[]
    for key in SERIES:
        for kind,length in sorted({(kind,len(block)) for kind,block in gap_blocks(data,key,policy) if kind=='internal'}):
            if automatic and length>3:continue
            cp=folder/'checkpoints'/f'{key}-{kind}-{length}.pt'
            config=settings.get(f'{key}-{kind}-{length}',{});config={k:config[k] for k in ('context','hidden','alpha') if k in config}
            try:
                weights,meta=fit_gap(data,key,kind,length,epochs=epochs,progress=progress,checkpoint=cp,reset=reset,stop_requested=stop_requested,**config)
            except ValueError as exc:
                if not automatic or 'checkpoint data/settings changed' not in str(exc):raise
                weights,meta=fit_gap(data,key,kind,length,epochs=epochs,progress=progress,checkpoint=cp,reset=True,stop_requested=stop_requested,**config)
            results.append(meta)
            if weights is None:continue
            # Keep earlier approved artifacts intact unless explicitly authorizing a new passing model.
            p=folder/f'{key}-{kind}-{length}.json';w=p.with_suffix('.pt');candidate=folder/f'{key}-{kind}-{length}-{__import__("uuid").uuid4().hex}'
            torch.save(weights,candidate.with_suffix('.pt'));meta['sha256']=hashlib.sha256(candidate.with_suffix('.pt').read_bytes()).hexdigest();meta['approved']=bool(approve and meta['passed']);meta['artifact']=candidate.with_suffix('.pt').name;candidate.with_suffix('.json').write_text(json.dumps(meta,indent=2),encoding='utf8')
            if meta['approved']:
                tmp=p.with_suffix('.tmp');tmp.write_text(json.dumps(meta,indent=2),encoding='utf8');tmp.replace(p)
    return results


def qualified_interpolation(data,key,block):
    """Validate a short internal interpolation against a left-value reference on disjoint splits."""
    if key=='stock' or len(block)>3:return {}
    v=data[key];months=list(pd.period_range(min(v),max(v),freq='M').astype(str));n=len(months);h=len(block)
    def errors(lo,hi):
        e=[];b=[];relative=[]
        for i in range(lo,hi-h-1,h+2):
            window=months[i:i+h+2]
            if len(window)!=h+2 or any(m not in v for m in window):continue
            a=np.array([v[m] for m in window[1:-1]]);p=np.linspace(v[window[0]],v[window[-1]],h+2)[1:-1]
            e.extend(abs(p-a));b.extend(abs(v[window[0]]-a));relative.extend(abs(p/a-1))
        return (float(np.mean(e)),float(np.mean(b)),float(np.mean(relative)),len(e)) if e else (0,0,0,0)
    val=errors(int(n*.6),int(n*.8));test=errors(int(n*.8),n)
    if any(r[3]<3*h or r[0]>r[1] or r[2]>.02 for r in (val,test)):return {}
    left=str(pd.Period(block[0],'M')-1);right=str(pd.Period(block[-1],'M')+1)
    if left not in v or right not in v:return {}
    return {m:{'value':float(x),'source':key,'method':'Validated linear interpolation','model':'linear-v1','kind':'internal','gap_length':h,'independent_mae':test[0]} for m,x in zip(block,np.linspace(v[left],v[right],h+2)[1:-1])}


def tune_gap_settings(data,policy,progress=print):
    """Small validation-only screen, then evaluate the frozen winner once per actual short-gap shape."""
    chosen={};report=[]
    for key in SERIES:
        for kind,length in sorted({(kind,len(block)) for kind,block in gap_blocks(data,key,policy) if kind=='internal' and len(block)<=3}):
            name=f'{key}-{kind}-{length}';trials=[]
            for hidden,alpha,context in ((8,.003,6),(16,.001,6),(16,.003,3)):
                config={'hidden':hidden,'alpha':alpha,'context':context};seed=resolve_seed(None)
                progress(f'Gap settings {name}: hidden {hidden}, alpha {alpha}, context {context}')
                _,meta=fit_gap(data,key,kind,length,epochs=100,seed=seed,progress=progress,validation_only=True,**config)
                if meta.get('validation'):
                    trials.append((meta['validation']['lstm_mae'],config,seed))
            if not trials:report.append({'gap':name,'reason':'Not enough verified training examples'});continue
            _,config,seed=min(trials,key=lambda item:item[0]);_,meta=fit_gap(data,key,kind,length,epochs=100,seed=seed,progress=progress,**config)
            report.append({'gap':name,'settings':config,'qualified':bool(meta.get('passed')),'validation':meta.get('validation'),'test':meta.get('test')})
            if meta.get('passed'):chosen[name]=config
    return chosen,report
