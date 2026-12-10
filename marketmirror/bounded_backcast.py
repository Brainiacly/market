# /marketmirror/bounded_backcast.py
"""Offline bounded leading-gap reconstruction using observed proxy changes only.
A model must pass a chronological validation and untouched test block at each horizon.
No reconstructed observations enter fitting. Proxy is not a substitute for raw rent.
"""
import hashlib,json
import numpy as np
import pandas as pd
import torch
from torch import nn
from .initialization import random_initial_parameters

MAX_BACK_MONTHS=60
HORIZONS=(12,24,36,48,60)
MAX_RELATIVE_MAE=.05
PROXY={'rent':'rent_cpi','home':'fhfa','home_lower':'fhfa','home_upper':'fhfa'}

class BackcastNet(nn.Module):
    def __init__(self):
        super().__init__();self.lstm=nn.LSTM(1,8,batch_first=True,dtype=torch.float64);self.head=nn.Linear(8,1,dtype=torch.float64)
    def forward(self,x):return self.head(self.lstm(x)[0][:,-1]).squeeze(-1)

def reconstruct_leading(data,key,maximum=60,progress=print):
    target=data.get(key,{});proxy=data.get(PROXY.get(key),{});maximum=min(maximum,MAX_BACK_MONTHS)
    if not target or not proxy or maximum<12:return {},{'reason':'No verified overlapping proxy or extension disabled'}
    # Each feature is a window of actual proxy changes; no generated rent is fed back.
    def feature(month):
        p=pd.Period(month,'M');dates=[str(p+i) for i in range(-3,1)]
        if any(m not in proxy or proxy[m]<=0 for m in dates):return None
        return np.diff(np.log([proxy[m] for m in dates]))
    months=list(pd.period_range(min(target),max(target),freq='M').astype(str))
    rows=[]
    for m in months:
        prev=str(pd.Period(m,'M')-1);x=feature(m)
        if x is not None and m in target and prev in target and min(target[m],target[prev])>0:rows.append((m,x,np.log(target[m]/target[prev])))
    if len(rows)<60:return {},{'reason':'Insufficient verified overlapping monthly changes','pairs':len(rows)}
    n=len(months);train_end=months[int(n*.6)];val_end=months[int(n*.8)];fit=[r for r in rows if r[0]<train_end]
    if len(fit)<24:return {},{'reason':'Insufficient verified fitting pairs'}
    x=np.array([r[1] for r in fit]);y=np.array([r[2] for r in fit]);mu=x.mean();sd=max(x.std(),1e-6);ym=y.mean();ys=max(y.std(),1e-6)
    torch.set_num_threads(1);net=BackcastNet();seed=int(hashlib.sha256(json.dumps([key,target,proxy],sort_keys=True).encode()).hexdigest()[:15],16);random_initial_parameters(net,seed);opt=torch.optim.Adam(net.parameters(),lr=.003)
    xx=torch.tensor(((x-mu)/sd)[...,None]);yy=torch.tensor((y-ym)/ys)
    for _ in range(100):
        opt.zero_grad();loss=(net(xx)-yy).square().mean();loss.backward();torch.nn.utils.clip_grad_norm_(net.parameters(),1.);opt.step()
    net.eval()
    # Statistical proxy reference: training-only mean offset from observed proxy changes.
    offset=float(np.mean(y-x[:,-1]))
    def predict(anchor,h,method):
        value=target[anchor];out={};p=pd.Period(anchor,'M')
        for i in range(h):
            f=feature(str(p-i))
            if f is None:return None
            if method=='lstm':
                with torch.no_grad():change=float(net(torch.tensor(((f-mu)/sd)[None,:,None]))[0])*ys+ym
            else:change=float(f[-1])+offset
            if not np.isfinite(change) or abs(change)>0.3:return None
            value*=float(np.exp(-change));out[str(p-i-1)]=value
        return out
    def score(lo,hi,h,method):
        # One non-overlapping full block per split for each horizon; use all available disjoint blocks.
        indices=[i for i,m in enumerate(months) if lo<=m<hi];errors=[];flat=[]
        for j in range(h,len(indices),h+1):
            anchor=months[indices[j]]
            if anchor not in target:continue
            p=predict(anchor,h,method)
            if p is None or any(m not in target or not lo<=m<hi for m in p):continue
            errors.extend(abs(v/target[m]-1) for m,v in p.items());flat.extend(abs(target[anchor]/target[m]-1) for m in p)
        return {'mae':float(np.mean(errors)) if errors else None,'flat_mae':float(np.mean(flat)) if flat else None,'months':len(errors)}
    results=[];best={};chosen=None
    for h in HORIZONS:
        if h>maximum:break
        candidates={m:score(train_end,val_end,h,m) for m in ('lstm','proxy')}
        eligible=[m for m,v in candidates.items() if v['months']>=h and v['mae']<=min(MAX_RELATIVE_MAE,v['flat_mae'])]
        if not eligible:break
        method=min(eligible,key=lambda m:candidates[m]['mae']);test=score(val_end,'9999-12',h,method)
        passed=test['months']>=h and test['mae']<=min(MAX_RELATIVE_MAE,test['flat_mae'])
        results.append({'horizon':h,'method':method,'validation':candidates,'test':test,'passed':passed})
        if not passed:break
        values=predict(min(target),h,method)
        if values is None:break
        chosen=method;best={m:{'value':v,'source':key,'method':'LSTM proxy historical reconstruction' if method=='lstm' else 'Calibrated statistical proxy reconstruction','model':f'backcast-v1:{seed}' if method=='lstm' else 'proxy-v1','proxy':PROXY[key],'kind':'leading','gap_length':h,'independent_relative_mae':test['mae']} for m,v in values.items() if m not in target}
    progress(f'Leading {key}: {len(best)} qualified months; method={chosen or "none"}')
    return best,{'series':key,'kind':'leading','count':len(best),'proxy':PROXY[key],'seed':seed,'pairs':len(rows),'evaluation':results,'reason':'Qualified bounded reconstruction' if best else 'No extension passed validation and independent test'}
