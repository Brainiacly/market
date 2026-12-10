# /marketmirror/forecast.py
"""One multivariate LSTM; chronological split and conservative eligibility checks."""
import numpy as np
import hashlib
import copy
import torch
from torch import nn
from .initialization import resolve_seed, random_initial_parameters, parameter_checksum

class ForecastNet(nn.Module):
    def __init__(self,hidden=16,features=3,layers=1,bias=True,bias_init=None,dtype=torch.float64,seed=None,initialize=True):
        super().__init__()
        self.lstm=nn.LSTM(features,hidden,num_layers=layers,bias=bias,batch_first=True,dtype=dtype)
        self.head=nn.Linear(hidden,features,bias=bias,dtype=dtype)
        # bias_init is accepted for old configuration compatibility, not applied.
        self.initialization_seed=random_initial_parameters(self,seed) if initialize else None
    def forward(self,x): return self.head(self.lstm(x)[0][:,-1,:])

def windows(values,lookback=12):
    a=np.asarray(values,dtype=np.float32)
    if a.ndim!=2 or a.shape[1]<3 or len(a)<lookback+1 or not np.isfinite(a).all(): raise ValueError('Invalid LSTM dataset')
    return np.stack([a[i-lookback:i] for i in range(lookback,len(a))]),a[lookback:]

def window_indices(values,lookback,context=None):
    """A sequence may never jump over an unobserved calendar month."""
    n=len(values)
    months=(context or {}).get('months')
    if not months:return np.arange(lookback,n)
    if len(months)!=n+1:raise ValueError('Training dates do not match observations')
    dates=np.asarray(months[1:],dtype='datetime64[M]').astype('int64')
    if np.any(np.diff(dates)<=0):raise ValueError('Training dates must increase')
    return np.asarray([i for i in range(lookback,n) if dates[i]-dates[i-lookback]==lookback],dtype=int)

def split_indices(values,lookback,context=None):
    """New candidates use calendar cutoffs fixed before optional inputs/window selection.
    Old checkpoints keep their original split to prevent test leakage.
    """
    indices=window_indices(values,lookback,context)
    policy=(context or {}).get('evaluation_policy')
    if policy:
        dates=np.asarray(context['months'][1:])[indices]
        keep=(dates<=policy['validation_through']) | np.isin(dates,policy['test_months'])
        indices=indices[keep];dates=dates[keep]
        tr=int(np.sum(dates<=policy['train_through']))
        va=int(np.sum(dates<=policy['validation_through']))
    else:
        tr=int(len(indices)*.6);va=int(len(indices)*.8)
    if tr<1 or va<=tr or len(indices)<=va:
        raise ValueError('Not enough verified sequences in each training, validation and test period. Choose shorter memory or fewer optional inputs.')
    return indices,tr,va


def validation_objective(pred,actual,mean,sd,baseline,automatic):
    """Validation only: measure all three target errors against simple forecasts.
    Never access final test targets for selection or recovery.
    """
    if not automatic:return nn.functional.mse_loss(pred,actual)
    p=pred[:,:3]*sd[:3]+mean[:3];y=actual[:,:3]*sd[:3]+mean[:3]
    denom=torch.cat(((1+y[:,:2]).clamp_min(1e-6),torch.ones_like(y[:,2:3])),dim=1)
    errors=((p-y).abs()/denom).mean(0)
    reference=((baseline-y).abs()/denom).mean(0).clamp_min(1e-5)
    ratios=errors/reference
    return ratios.mean()+ratios.max()


def automatic_training_loss(pred, actual):
    """Keep all output series learnable; prioritize the three required targets.

    Operates on normalized fitting rows only, so no test or validation targets
    enter the optimizer. Auxiliary predictors are useful but must not dominate.
    """
    primary=nn.functional.smooth_l1_loss(pred[:,:3],actual[:,:3])
    if pred.shape[1]==3:return primary
    auxiliary=nn.functional.smooth_l1_loss(pred[:,3:],actual[:,3:])
    return primary+.25*auxiliary


def train(values,epochs=40,lookback=12,seed=None,progress=None,initial_state=None,min_months=120,patience=100,learning_rate=.003,hidden=16,layers=1,bias=True,bias_init=None,min_epochs=1,checkpoint=None,resume=None,context=None,recovery_attempts=0,recovery_factor=.5,evaluate=True,automatic=False,stop_requested=None):
    """Values are verified monthly home/rent changes and stock total returns. No test-set tuning."""
    state=resume['model'] if resume is not None else initial_state
    dtype=state['lstm.weight_ih_l0'].dtype if state is not None else torch.float64
    np_dtype=np.float32 if dtype==torch.float32 else np.float64
    seed=resume.get('settings',{}).get('seed') if resume is not None else (resolve_seed(seed) if state is None else seed)
    a=np.asarray(values,dtype=np_dtype)
    if len(a)<min_months: raise ValueError(f'At least {min_months} complete months required')
    if epochs<1 or lookback<2 or len(a)-lookback<5: raise ValueError("Insufficient epochs or chronological windows")
    torch.set_num_threads(1)
    if a.ndim!=2 or a.shape[1]<3:raise ValueError('Invalid LSTM dataset')
    indices=window_indices(a,lookback,context); n=len(indices)
    if n<5:raise ValueError(f'Only {n} usable training sequences; choose a shorter memory or fewer optional inputs (at least 5 sequences needed).')
    if not np.isfinite(a).all():raise ValueError('Invalid LSTM dataset')
    indices,tr,va=split_indices(a,lookback,context);n=len(indices)
    x=np.stack([a[i-lookback:i] for i in indices]);y=a[indices]
    training_rows=np.unique(np.concatenate([np.arange(i-lookback,i+1) for i in indices[:tr]]))
    mean=a[training_rows].mean(0); sd=np.maximum(a[training_rows].std(0),1e-6)
    X=torch.tensor((x-mean)/sd); Y=torch.tensor((y-mean)/sd); net=ForecastNet(hidden=hidden,features=a.shape[1],layers=layers,bias=bias,bias_init=bias_init,dtype=dtype,seed=seed,initialize=state is None);
    if state is not None: net.load_state_dict(state)
    initial_checksum=parameter_checksum(net)
    if progress is not None:progress(f"Starting {'restored' if state is not None else 'new'} model; seed={seed}; initial parameter SHA256={initial_checksum}")
    optim=torch.optim.Adam(net.parameters(),lr=learning_rate); loss=automatic_training_loss if automatic else nn.MSELoss(); best=None; best_loss=float('inf'); best_epoch=0
    identity=dict(data=hashlib.sha256(a.tobytes()).hexdigest(),shape=list(a.shape),lookback=lookback,hidden=hidden,layers=layers,bias=bias,context=context,mean=mean.tolist(),sd=sd.tolist())
    reference=torch.tensor([0.,0.,float((context or {}).get('evaluation_policy',{}).get('stock_baseline',a[training_rows,2].mean()))],dtype=dtype)
    def validation():
        return float(validation_objective(net(X[tr:va]),Y[tr:va],torch.as_tensor(mean),torch.as_tensor(sd),reference,automatic))
    def snapshot(epoch,score,training_loss):
        return dict(epoch=epoch,score=score,loss=training_loss,model=copy.deepcopy(net.state_dict()),optimizer=copy.deepcopy(optim.state_dict()),rng=torch.get_rng_state().clone(),identity=identity,settings=dict(lookback=lookback,hidden=hidden,layers=layers,bias=bias,bias_init=bias_init,learning_rate=learning_rate,patience=patience,min_epochs=min_epochs,seed=seed,recovery_attempts=recovery_attempts,recovery_factor=recovery_factor,features=(context or {}).get('features',[]),automatic=automatic))
    def restore(state):
        net.load_state_dict(state['model']);optim.load_state_dict(copy.deepcopy(state['optimizer']));torch.set_rng_state(state['rng'])
    start=0;recoveries=0;last_improvement=0
    if resume is not None:
        previous=resume['identity']
        def comparable(item):
            return {k:v for k,v in {**item,'context':{k:v for k,v in (item.get('context') or {}).items() if k!='sources'}}.items() if k not in ('mean','sd')}
        if comparable(previous)!=comparable(identity):
            # Permit an append-only verified data update, retaining the original normalization.
            old_count=previous['shape'][0];old_context=previous.get('context') or {};new_context=context or {}
            old_months=old_context.get('months',[]);new_months=new_context.get('months',[])
            # Revised source observations can still train the same model, provided the time split
            # cannot expose a new holdout month to any previous fitting or validation.
            old_indices,old_tr,old_va=split_indices(np.empty((old_count,0)),lookback,old_context)
            old_validation=int(old_indices[old_va-1])+1
            old_training=int(old_indices[old_tr-1])+1
            compatible=(bool(old_months) and bool(new_months) and len(old_months)==old_count+1 and len(new_months)==len(a)+1 and old_months[old_training]<=new_months[int(indices[tr-1])+1] and old_months[old_validation]<=new_months[int(indices[va-1])+1] and old_context.get('features')==new_context.get('features') and all(previous[k]==identity[k] for k in ('lookback','hidden','layers','bias')))
            if not compatible:raise ValueError('Checkpoint data, input order or architecture changed incompatibly; select a compatible model or explicitly start a new model instead')
            if progress is not None:progress('Continuing saved model with updated verified observations; validation loss recalculated on the new time split.')
            mean=np.asarray(previous['mean'],dtype=np_dtype);sd=np.asarray(previous['sd'],dtype=np_dtype)
            X=torch.tensor((x-mean)/sd);Y=torch.tensor((y-mean)/sd)
            identity.update(mean=mean.tolist(),sd=sd.tolist())
            restore(resume);net.eval()
            with torch.no_grad():new_score=validation()
            resume=snapshot(resume['epoch'],new_score,resume['loss'])
        mean=np.asarray(resume['identity']['mean'],dtype=np_dtype);sd=np.asarray(resume['identity']['sd'],dtype=np_dtype)
        X=torch.tensor((x-mean)/sd);Y=torch.tensor((y-mean)/sd);identity.update(mean=mean.tolist(),sd=sd.tolist())
        restore(resume);start=resume['epoch'];best_epoch=start;last_improvement=start
        net.eval()
        with torch.no_grad():best_loss=validation()
        best=snapshot(start,best_loss,resume['loss'])
        for group in optim.param_groups:group['lr']=learning_rate
        if checkpoint is not None:checkpoint.save(snapshot(start,best_loss,resume['loss']))
        if progress is not None:progress(f'Resumed checkpoint epoch {start}; alpha {learning_rate:.6g}')
    stopped=False;epoch=start
    for next_epoch in range(start+1,start+epochs+1):
        if stop_requested is not None and stop_requested():
            stopped=True
            if progress is not None:progress("Stop requested. Saving the best available checkpoint.")
            break
        epoch=next_epoch
        net.train(); optim.zero_grad(); l=loss(net(X[:tr]),Y[:tr]); l.backward(); nn.utils.clip_grad_norm_(net.parameters(),1); optim.step()
        net.eval()
        with torch.no_grad(): score=validation()
        training_loss=float(l.detach())
        if progress is not None: progress(f"Epoch {epoch}/{start+epochs}: training loss {training_loss:.6f}; validation loss {score:.6f}")
        if np.isfinite(score) and np.isfinite(training_loss):
            state=snapshot(epoch,score,training_loss)
            if checkpoint is not None:checkpoint.save(state)
            if score<best_loss:
                best_loss=score; best_epoch=epoch; best=state;last_improvement=epoch
        if best is not None and epoch-start>=min_epochs and epoch-last_improvement>=patience:
            alpha=optim.param_groups[0]['lr']*recovery_factor
            # First explore a higher rate for very slow automatic learning; later recoveries reduce it.
            if automatic and recoveries==0 and optim.param_groups[0]['lr']<.001:
                alpha=min(.001,optim.param_groups[0]['lr']/recovery_factor)
            if recoveries<recovery_attempts and alpha>=.000001 and epoch<start+epochs:
                restore(best)
                for group in optim.param_groups:group['lr']=alpha
                recoveries+=1;last_improvement=epoch
                if progress is not None:progress(f'Checkpoint recovery {recoveries}/{recovery_attempts}: restored epoch {best_epoch}; alpha {alpha:.6g}; continuing at epoch {epoch+1}')
            else:
                if progress is not None: progress(f'Early stopping at epoch {epoch}; best epoch {best_epoch}; best validation loss {best_loss:.6f}')
                break
    if best is None: raise ValueError('Stopped before a checkpoint was available' if stopped else 'Training did not yield a valid candidate')
    net.load_state_dict(best['model']); net.eval()
    meta=dict(stopped_by_admin=stopped,automatic=automatic,evaluation_policy=(context or {}).get("evaluation_policy"),mean=mean.tolist(),sd=sd.tolist(),lookback=lookback,hidden=hidden,layers=layers,bias=bias,bias_init=bias_init,learning_rate=learning_rate,patience=patience,min_epochs=min_epochs,seed=seed,initial_parameter_sha256=initial_checksum,precision=str(dtype),epochs=epochs,epochs_completed=epoch-start,recoveries=recoveries,resumed_from_epoch=start,final_learning_rate=optim.param_groups[0]['lr'],best_epoch=best_epoch,best_validation_loss=best_loss,train_windows=tr,validation_windows=va-tr,test_windows=n-va,train_end_index=int(indices[tr-1])+1,validation_end_index=int(indices[va-1])+1,eligible=False,reason='Independent multi-period downturn, recursive horizon and compatibility validation required')
    with torch.no_grad():
        pred=(net(X[tr:va]).numpy()*sd+mean)[:,:3];actual=a[indices[tr:va],:3]
    denominator=np.column_stack((np.maximum(1+actual[:,:2],1e-6),np.ones(len(actual))))
    meta['validation_metrics']=(np.abs(pred-actual)/denominator).mean(0).astype(float).tolist()
    meta['validation_metrics']=[v*100 for v in meta['validation_metrics']]
    meta['validation_baseline']=(np.abs(reference.numpy()-actual)/denominator).mean(0).astype(float).tolist()
    meta['validation_baseline']=[v*100 for v in meta['validation_baseline']]
    meta['validation_objective']='balanced absolute error' if automatic else 'normalized mean squared error'
    meta['fitting_objective']='target-prioritized Huber loss' if automatic else 'normalized mean squared error'
    if evaluate:meta.update(evaluate_holdout(net,meta,a,context))
    return net,meta

def evaluate_holdout(net,settings,values,context=None):
    """Score the frozen model on chronological targets never used for fitting or validation."""
    np_dtype=np.float32 if next(net.parameters()).dtype==torch.float32 else np.float64
    a=np.asarray(values,dtype=np_dtype);lookback=settings['lookback']
    context=dict(context or {})
    if settings.get('evaluation_policy'):context['evaluation_policy']=settings['evaluation_policy']
    indices,tr,va=split_indices(a,lookback,context);n=len(indices)
    if n<5:raise ValueError('Not enough independent test sequences')
    if (tr,va-tr,n-va)!=(settings['train_windows'],settings['validation_windows'],settings['test_windows']):
        raise ValueError('Stored data no longer matches the training split')
    mean=np.asarray(settings['mean'],dtype=np_dtype);sd=np.asarray(settings['sd'],dtype=np_dtype)
    training_rows=np.unique(np.concatenate([np.arange(i-lookback,i+1) for i in indices[:tr]]))
    x=np.stack([a[i-lookback:i] for i in indices[va:]])
    actual=a[indices[va:],:3];net.eval()
    with torch.no_grad():pred=(net(torch.tensor((x-mean)/sd)).numpy()*sd+mean)[:,:3]
    baseline=np.array([0.,0.,float(context.get("evaluation_policy",{}).get("stock_baseline",a[training_rows,2].mean()))])
    errors=np.abs(pred-actual);baseline_errors=np.abs(baseline-actual)
    errors[:,:2]/=np.maximum(1+actual[:,:2],1e-6);baseline_errors[:,:2]/=np.maximum(1+actual[:,:2],1e-6)
    metrics=errors.mean(0)*100;base=baseline_errors.mean(0)*100
    dates=[context['months'][int(i)+1] for i in indices[va:]] if context.get('months') else []
    expected=context.get('evaluation_policy',{}).get('test_months',dates)
    missing=sorted(set(expected)-set(dates))
    return dict(error_quantiles=np.quantile(np.abs(pred-actual),.9,axis=0).tolist(),metrics=metrics.tolist(),baseline=base.tolist(),accuracy_beats_baseline=bool(np.all(metrics<base)),test_coverage_complete=not missing,beats_baseline=bool(np.all(metrics<base) and not missing),test_months=dates,missing_test_months=missing)

def predict(net,settings,history,count):
    if not 1<=count<=120: raise ValueError('Forecast limit is 120 months')
    dtype=next(net.parameters(),torch.empty(0)).dtype
    mean=np.array(settings['mean']); sd=np.array(settings['sd']); lookback=settings['lookback']; seq=list(np.asarray(history,dtype=np.float32 if dtype==torch.float32 else np.float64)); out=[]
    if len(seq)<lookback: raise ValueError('Not enough forecast context')
    net.eval()
    with torch.no_grad():
        for _ in range(count):
            x=torch.tensor((np.array(seq[-lookback:])-mean)/sd,dtype=dtype).unsqueeze(0); p=net(x).numpy()[0]*sd+mean
            if not np.isfinite(p).all() or np.any(p<=-1):
                raise ValueError('Invalid model output')
            out.append(p.tolist()); seq.append(p)
    return out


def horizon_diagnostics(net,settings,values,context,horizons=(1,3,6,12)):
    """Frozen model, recursive out-of-sample forecasts; diagnostics only.

    Use published targets and consecutive windows wholly within held-out target dates.
    Report unscorable origins rather than quietly dropping invalid model outputs.
    """
    a=np.asarray(values,dtype=np.float32 if next(net.parameters()).dtype==torch.float32 else np.float64);ctx=dict(context or {})
    if settings.get('evaluation_policy'):ctx['evaluation_policy']=settings['evaluation_policy']
    indices,tr,va=split_indices(a,settings['lookback'],ctx)
    test=set(indices[va:].tolist());lookback=settings['lookback'];out=[]
    train_rows=np.unique(np.concatenate([np.arange(i-lookback,i+1) for i in indices[:tr]]))
    stock=float(ctx.get('evaluation_policy',{}).get('stock_baseline',a[train_rows,2].mean()))
    for horizon in horizons:
        errors=[];baselines=[];invalid=0;origins=0
        for i in sorted(test):
            if not all(j in test for j in range(i,i+horizon)):continue
            # Every target has a valid consecutive input window; ensure the entire recursive horizon is contiguous.
            if ctx.get('months'):
                dates=np.asarray(ctx['months'][i+1:i+horizon+1],dtype='datetime64[M]').astype('int64')
                if dates[-1]-dates[0]!=horizon-1:continue
            origins+=1;actual=a[i:i+horizon,:3]
            try:p=np.asarray(predict(net,settings,a[i-lookback:i],horizon))[:,:3]
            except ValueError:invalid+=1;continue
            levels=np.cumprod(1+actual[:,:2],axis=0);estimated=np.cumprod(1+p[:,:2],axis=0)
            errors.append(np.r_[np.mean(np.abs(estimated/levels-1),axis=0),np.mean(np.abs(p[:,2]-actual[:,2]))]*100)
            baselines.append(np.r_[np.mean(np.abs(1/levels-1),axis=0),np.mean(np.abs(stock-actual[:,2]))]*100)
        out.append(dict(months=horizon,origins=origins,invalid=invalid,metrics=np.mean(errors,axis=0).tolist() if errors else [],baseline=np.mean(baselines,axis=0).tolist() if baselines else []))
    return out
