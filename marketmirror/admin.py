# /marketmirror/admin.py
"""Database-backed administration; explicit state-changing POST actions with CSRF."""
import os
import json
from dataclasses import asdict
import subprocess
import sys
import re
from html import escape
from threading import Lock
from urllib.parse import parse_qs
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, JSONResponse
from .config import ROOT
from .display_dates import display_dates
from . import auth, automation, training_monitor, gap_policy
from .sql import read
from .pipeline import OPTIONAL_FEATURES
from .training_settings import TrainingSettings, OUTPUT_HEADS
from .auto_settings import progress_from_log, save_status
from .checkpoints import CheckpointStore
from . import training_sessions
from filelock import FileLock, Timeout

COOKIE='mm_admin'
MANUAL_SETTINGS_KEY='manual_training'


def admin_menu(row=None):
    if not row:
        return '<a href="/admin">Admin</a>'
    token=escape(row['csrf'])
    return f'<details class="account-menu"><summary>Admin ▾</summary><div class="account-options"><span class="menu-group-label">Model work</span><a href="/admin#admin-data">Prepare data</a><a href="/admin#admin-training">Train model</a><a href="/admin#admin-deployment">Model tests</a><a href="/admin#admin-deploy">Deploy</a><span class="menu-group-label">Manage</span><a href="/admin#admin-checkpoints">Saved models</a><a href="/admin#admin-automation">Automation</a><span class="menu-group-label">Website</span><a href="/admin/notifications">Alerts</a><a href="/admin#admin-testing">Website checks</a><a href="/admin#admin-security">Account security</a><form method="post" action="/admin/logout"><input type="hidden" name="token" value="{token}"><button type="submit">Sign out</button></form></div></details>'


def help_tip(title, message):
    return (f'<details class="page-help"><summary><span class="help-question" aria-hidden="true">?</span> '
            f'Help: {escape(title)}</summary><p>{escape(message)}</p></details>')


def admin_router(root=ROOT):
    router=APIRouter();lock=Lock();jobs={};stop_markers={};reports=root/'runtime'/'quality'
    names={'tests':'test-history.log','requirements':'requirements-history.log','latest':'startup-summary.txt','run':'admin-run.txt','pipeline':'pipeline.log','manual':'manual-pipeline.log','errors':'pipeline-errors.log','gaps':'gap-training.log'}
    def page(title,body,status=200,refresh=False,row=None):
        shell='signin-shell' if title=='Administrator sign-in' else 'admin-shell'
        refresh_tag=''
        navigation='' if not row or title=='Model management' else '<nav class="operation-nav" aria-label="Administration sections"><a href="/admin#admin-data">Prepare</a><a href="/admin#admin-training">Train</a><a href="/admin#admin-deployment">Test</a><a href="/admin#admin-deploy">Deploy</a><a href="/admin#admin-checkpoints">Saved models</a><a href="/admin/automatic-settings">Automatic settings</a><a href="/admin/operations">Operations logs</a></nav>' 
        return HTMLResponse(f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{escape(title)} | Market Mirror</title>{refresh_tag}<link rel="stylesheet" href="/static/style.css?v=ultimate1"><script type="module" src="/static/admin-settings.mjs?v=2"></script><script type="module" src="/static/admin-live.mjs"></script></head><body><header><a class="brand" href="/"><img class="brand-symbol" src="/static/hero.png" alt="" width="48" height="48"> MARKET MIRROR</a><nav aria-label="Main"><a href="/">Compare</a><a href="/learn">Learn</a><a href="/model">Model &amp; data</a><a href="/help">Help</a>{admin_menu(row)}</nav></header><main class="{shell}"><h1>{escape(title)}</h1>{navigation}{body}</main></body></html>',status_code=status,headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff','X-Frame-Options':'DENY'})
    def session(request):
        return auth.session(request.app.state.repo,request.cookies.get(COOKIE))
    def require(request):
        row=session(request)
        if not row: raise HTTPException(401,'Administrator sign-in required')
        return row
    async def fields(request):
        raw=await request.body()
        if len(raw)>8192: raise HTTPException(400,'Request too large')
        return {k:v[0] for k,v in parse_qs(raw.decode('utf-8',errors='replace'),keep_blank_values=True).items()}
    async def protected(request):
        row=require(request); data=await fields(request)
        import secrets
        if not secrets.compare_digest(data.get('token',''),row['csrf']): raise HTTPException(403,'Invalid request token')
        return row,data
    def form(action,token,button,extra=''):
        return f'<form method="post" action="/admin/{action}"><input type="hidden" name="token" value="{escape(token)}">{extra}<button>{escape(button)}</button></form>'
    @router.get('/admin/login')
    def signin():
        from .totp import required
        field='<label>Authenticator code<input name="code" inputmode="numeric" autocomplete="one-time-code" pattern="[0-9]{6}" maxlength="6" required></label>' if required() else ''
        return page('Administrator sign-in',help_tip('Sign in','Enter your administrator credentials. An authenticator code is required after enrollment.')+'<section class="panel"><p>Sign in to manage verified data, training and system maintenance.</p><form method="post" action="/admin/login"><label>Username<input name="username" autocomplete="username" required></label><label>Password<input name="password" type="password" autocomplete="current-password" required></label>'+field+'<button class="primary">Sign in</button></form></section>')
    @router.post('/admin/login')
    async def login(request:Request):
        from .totp import configured,required
        data=await fields(request)
        if required() and not configured():return page('Administrator sign-in','<p>Authenticator setup required. Run the local provisioning command in the installation guide.</p>',503)
        token=auth.login(request.app.state.repo,data.get('username',''),data.get('password',''),data.get('code',''))
        if not token:return page('Administrator sign-in','<p>Sign-in failed or temporarily locked. <a href="/admin/login">Try again</a>.</p>',401)
        response=RedirectResponse('/admin',303);response.set_cookie(COOKIE,token,httponly=True,samesite='strict',secure=request.url.scheme=='https',max_age=28800);return response
    @router.get('/admin/instructions/{name}')
    def instructions(name:str, request:Request):
        row=require(request)
        if name not in ('Authenticator.txt','Email.txt','ServerSetup.txt','Installation.txt','ModelReset.txt','SettingsSearch.txt','PreparedMarket.txt'):
            raise HTTPException(404,'Instructions not found')
        path=root/'docs'/name
        if not path.is_file():raise HTTPException(404,'Instructions not found')
        return page(name,'<p><a href="/admin#admin-security">Back to admin</a></p><pre style="white-space:pre-wrap;overflow-wrap:anywhere">'+escape(path.read_text(encoding='utf-8'))+'</pre>',row=row)
    def diagnostic_path(model,name):
        if name not in ('TrainingSummary.txt','TestingSummary.txt','TrainingEpochs.csv'):
            return None
        artifact=(root/model.get('artifact','')).resolve()
        folder=(root/'runtime'/'models').resolve()
        path=(artifact.parent/name).resolve()
        if not artifact.is_relative_to(folder) or artifact.parent==folder or model['id'] not in artifact.parent.name or path.parent!=artifact.parent or not path.is_file():return None
        return path

    @router.get('/admin/model-report/{version}/{name}')
    def model_report(version:str,name:str,request:Request):
        row=require(request);repo=request.app.state.repo
        if not re.fullmatch(r'[0-9a-f]{32}',version):raise HTTPException(404,'Report not found')
        model=next((m for m in repo.rows(read.model_rows()) if m['id']==version),None)
        path=diagnostic_path(model,name) if model else None
        if path is None:raise HTTPException(404,'Report not available; train or test this model first')
        return page(name,'<p><a href="/admin#admin-checkpoints">Return to saved models</a></p><pre style="white-space:pre-wrap;overflow-wrap:anywhere">'+escape(path.read_text(encoding='utf-8'))+'</pre>',row=row)

    @router.get('/admin/automatic-settings')
    def automatic_settings_page(request:Request):
        row=require(request);folder=root/'runtime'/'tuning';path=folder/'admin-status.json'
        try:state=json.loads(path.read_text(encoding='utf8'))
        except (OSError,ValueError):state={}
        run=state.get('run','');valid=bool(re.fullmatch(r'admin_[0-9a-f]{32}',run))
        log=(folder/(run+'.log')).read_text(encoding='utf8',errors='replace') if valid and (folder/(run+'.log')).is_file() else ''
        pct,phase=progress_from_log(log);active=state.get('state') in ('starting','running')
        if active and 'tuning' in jobs and jobs['tuning'].poll() is not None:
            active=False;state.update(state='failed',message='Search process exited without recording a result. Existing settings were not intentionally changed.')
        elif active and 'tuning' not in jobs:
            try:
                with FileLock(str(root/'runtime'/'model-pipeline.lock'),timeout=0):active=False;state.update(state='interrupted',message='Search interrupted; inspect the log before starting again.')
            except Timeout:pass
        if not active and state.get('state') in ('applied','not qualified','not applied'):pct=100;phase='Final evaluation completed'
        report=f'<p><a href="/admin/automatic-settings/report/{run}">Search summary</a></p>' if valid and (folder/run/'SearchSummary.txt').is_file() else ''
        controls='' if active else form('automatic-settings',row['csrf'],'Automatic Set Settings')
        body=f'<section class="panel"><p>Searches both engines: short-gap settings first, then predictive settings. Screens at 100 epochs; finalists up to 300. Validation selects settings; independent checks determine whether settings can be saved. Does not deploy a model.</p><p><a href="/admin#admin-training">Return to training</a> · <a href="/admin/instructions/SettingsSearch.txt">Instructions</a></p><progress max="100" value="{pct}" style="width:100%" aria-label="Settings search progress"></progress><p>{pct}% · {escape(phase)}</p><p>{escape(state.get("state","Not started"))}: {escape(state.get("message","Start a search when ready."))}</p>{controls}{report}<details><summary>Search log</summary><pre style="white-space:pre-wrap;overflow-wrap:anywhere">{escape(log[-18000:])}</pre></details></section>'
        return page('Automatic Set Settings','<div class="live-region" data-live="'+('/admin/automatic-settings' if active else '')+'">'+body+'</div>',row=row)

    @router.get('/admin/automatic-settings/report/{run}')
    def automatic_settings_report(run:str,request:Request):
        row=require(request)
        if not re.fullmatch(r'admin_[0-9a-f]{32}',run):raise HTTPException(404,'Report not found')
        path=root/'runtime'/'tuning'/run/'SearchSummary.txt'
        if not path.is_file():raise HTTPException(404,'Report not found')
        return page('Settings search summary','<p><a href="/admin/automatic-settings">Back to search</a></p><pre style="white-space:pre-wrap;overflow-wrap:anywhere">'+escape(path.read_text(encoding='utf8'))+'</pre>',row=row)

    @router.get('/admin/notifications')
    def notification_log(request:Request):
        row=require(request);repo=request.app.state.repo
        from sqlalchemy import select
        from .sql.schema import notifications
        from .notify import settings
        entries=repo.rows(select(notifications).where(notifications.c.acknowledged.is_(None)).order_by(notifications.c.id.desc()))
        policy=settings(repo);t=row['csrf']
        controls=''.join(f'<label><input type="checkbox" name="{key}" value="1" {"checked" if policy[key] else ""}> {label}</label>' for key,label in [('enabled','Enable email service'),('alerts','Send alert emails')])
        body='<a href="/admin">Back to admin</a><h2>Outstanding alerts</h2>'+form('clear-alerts',t,'Clear all alerts')
        body+=''.join('<article><p>'+escape(str(n['created_at']))+' | '+escape(n['category'])+' | '+escape(n['message'])+' | Email: '+escape(n['email_status'])+'</p>'+form('clear-alerts',t,'Clear alert',f'<input type="hidden" name="id" value="{n["id"]}">')+'</article>' for n in entries) or ''
        if not entries:body+='<p>No outstanding alerts.</p>'
        body+='<h2>Email settings</h2><p><a href="/admin/instructions/Email.txt">Email.txt</a></p><p>These settings affect alert delivery only, never authenticator sign-in.</p>'+form('email-settings',t,'Save email settings',controls)+form('test-email',t,'Send test email')
        return page('Alerts',body,row=row)
    @router.post('/admin/clear-alerts')
    async def clear_alerts(request:Request):
        row,data=await protected(request);repo=request.app.state.repo
        from sqlalchemy import update
        from .sql.schema import notifications
        from .repository import now
        stmt=update(notifications).where(notifications.c.acknowledged.is_(None))
        if 'id' in data:
            if not data['id'].isdigit():raise HTTPException(422,'Invalid alert ID')
            stmt=stmt.where(notifications.c.id==int(data['id']))
        with repo.engine.begin() as c:c.execute(stmt.values(acknowledged=now()))
        repo.event('admin','Alert cleared' if 'id' in data else 'All alerts cleared')
        return RedirectResponse('/admin/notifications',303)
    @router.post('/admin/email-settings')
    async def email_settings(request:Request):
        row,data=await protected(request);repo=request.app.state.repo
        value={key:data.get(key)=='1' for key in ('enabled','alerts')}
        if value['enabled'] and not all(os.getenv(k,'').strip() for k in ('MM_EMAIL_ADDRESS','MM_EMAIL_APP_PASSWORD','MM_ADMIN_EMAILS')):
            raise HTTPException(422,'Configure email credentials and administrative inbox first.')
        automation.save(repo,'email_alerts',value);repo.event('admin','Email alert settings changed')
        return RedirectResponse('/admin/notifications',303)
    @router.post('/admin/test-email')
    async def test_email(request:Request):
        row,data=await protected(request);repo=request.app.state.repo
        from .notify import notify,settings
        policy=settings(repo)
        if not (policy['enabled'] and policy['alerts']):raise HTTPException(422,'Enable email service and alert delivery first.')
        notify(repo,'test','Administrator email delivery test')
        return RedirectResponse('/admin/notifications',303)
    @router.get('/admin')
    def panel(request:Request):
        row=session(request)
        if not row: return RedirectResponse('/admin/login',303)
        t=row['csrf'];repo=request.app.state.repo
        from .totp import required
        security_info='<p>Authenticator: '+('Enabled / required' if required() else 'Disabled for local development')+'</p><p><a href="/admin/instructions/Authenticator.txt">Authenticator.txt</a> · <a href="/admin/instructions/Email.txt">Email.txt</a> · <a href="/admin/instructions/ServerSetup.txt">ServerSetup.txt</a> · <a href="/admin/instructions/Installation.txt">Installation.txt</a></p>'
        with lock:
            state=' | '.join(f'{"Website checks" if key=="tests" else "Model operation"}: '+('Started — see live status in its tab' if job.poll() is None else 'Finished (exit 0)' if job.returncode==0 else 'Stopped — open error log') for key,job in jobs.items()) or 'Not started in this server session'
            job=jobs.get('pipeline')
            stop_control=form('stop-training',t,'Stop training safely') if 'pipeline' in stop_markers and job is not None and job.poll() is None else ''
        from .prepared_market import published
        from .forecast_policy import publication_policy, allowed_projection
        prepared=published(repo);prep_status='<p>No prepared market dataset. Use Download and prepare data or the Historical Gap Engine controls below.</p>'
        if prepared:
            gap_count=sum(len(v) for v in prepared['estimates'].values());policy=publication_policy(prepared['verified']);projection_count=sum(allowed_projection(policy,k,m) for k,v in prepared['forecasts'].items() for m in v);prep_status=f'<p>Published dataset: {escape(prepared["version"])} · {gap_count} historical estimates · {projection_count} projected values. Forecast model: {escape(prepared.get("model_id") or "None")}. {escape(prepared.get("report",{}).get("forecast",{}).get("blocked",""))}</p>'
        if prepared:
            prep_status+='<p>Forecast policy: 12:15 verified-history ratio, at most 180 future months per series. Absolute potential common endpoint: '+escape(policy['shared_through'] or 'Unavailable')+'. Initial operational horizon: 24 months; subject to model qualification and publication.</p><ul>'+''.join(f'<li>{escape(k)}: {v["continuous_months"]} continuous verified months; {v["limit_months"]} potential future months; through {escape(v["through"] or "Unavailable")}</li>' for k,v in policy['series'].items())+'</ul>'
        else:
            prep_status+='<p>Forecast policy: 12:15 verified-history ratio, maximum 180 future months per series; model qualification required.</p>'
        from .public_data import shared_coverage
        prep_status+=shared_coverage(prepared)
        versions=''; archived='';deploy_cards='';models=repo.rows(read.model_rows())
        def model_order(m):
            meta=m['metadata_json']; return (0 if meta.get('eligible') and meta.get('protocol')=='five-v1' else 1 if not meta.get('admin_tested') else 2, -len(meta.get('methods',{})))
        sort=request.query_params.get('model_sort','status')
        if sort not in ('status','newest','oldest','data'):sort='status'
        models=sorted(models,key=lambda m:(m['metadata_json'].get('trained_at',''),m['id']),reverse=sort!='oldest')
        if sort=='status':models=sorted(models,key=model_order)
        if sort=='data':models=sorted(models,key=lambda m:m['metadata_json'].get('last_month',''),reverse=True)
        test_choices=[];deploy_choices=[];rollback_choices=[]
        active=next((m for m in models if m['state']=='approved'),None)
        status=f'Active forecast model: {escape(active["id"][:8])}' if active else 'No approved model is active. Historical comparisons remain available; model forecasts require an approved candidate.'
        def metrics(meta):
            if meta.get('protocol')=='five-v1':
                def fmt(v):return f'{v:.3f}' if v is not None else 'Not available'
                return '<ul>'+''.join('<li>'+escape({'home':'Middle-tier home','home_lower':'Lower-tier home','home_upper':'Upper-tier home','rent':'Rent','stock':'Stock total returns'}.get(k,k))+': LSTM '+fmt(v['lstm_error'])+' | statistical '+fmt(v['baseline_error'])+' | selected '+escape(v['method'])+' | '+escape(v['reason'])+'</li>' for k,v in meta.get('methods',{}).items())+'</ul>'
            rows=[]
            for label,i in [('Home values',0),('Rent',1),('Stock returns',2)]:
                if len(meta.get('metrics',[]))>i and len(meta.get('baseline',[]))>i:
                    error=meta['metrics'][i];base=meta['baseline'][i]
                    rows.append(f'<li>{label}: {error:.4f} vs {base:.4f} baseline — <strong class="{"test-pass" if error<base else "test-fail"}">{"Pass" if error<base else "Fail"}</strong></li>')
            return '<ul>'+''.join(rows)+'</ul>' if rows else '<p>Named baseline results unavailable for this older model.</p>'
        for m in models:
            v=escape(m['id']);meta=m['metadata_json'];actions='';model_state=m['state']
            status_name={'candidate':'Ready to deploy' if meta.get('eligible') else 'Awaiting testing' if meta.get('admin_tested') is False else 'Not eligible for deployment','approved':'Active forecast model','retired':'Retired — rollback available','rejected':'Rejected — archived'}[model_state]
            if model_state=='candidate' and meta.get('protocol')=='five-v1':
                test_choices.append((v,status_name+' | '+meta.get('trained_at','Time not recorded')+' | Data through '+meta.get('last_month','Unknown')))
                if meta.get('eligible') and meta.get('admin_tested') and meta.get('baseline_policy')=='training-geometric-drift-v1':deploy_choices.append((v,status_name+' | '+meta.get('trained_at','Time not recorded')))
                actions=form('transition',t,'Archive model',f'<input type="hidden" name="version" value="{v}"><input type="hidden" name="action" value="reject">')+f'<p><a href="/admin/forecast-preview/{v}">Preview forecasts</a></p>'
            elif model_state=='retired':
                if meta.get('protocol')=='five-v1' and meta.get('eligible') and meta.get('baseline_policy')=='training-geometric-drift-v1':rollback_choices.append((v,'Previously approved'))
                actions='<p>Previous approved version.</p>'
            elif model_state=='rejected':actions='<p>Archived. Kept for review.</p>'
            elif model_state=='approved':actions='<p>Currently in use. Protected from rejection and removal.</p>'
            else:actions='<p>Legacy model. Not eligible for new deployment. Train a five-output model.</p>'
            downturn=meta.get('downturn_evaluation') or {}
            def outcome(value):return 'Pass' if value is True else 'Fail' if value is False else 'Not recorded'
            if meta.get('protocol')=='five-v1':
                checks=f'<ul><li>Independent evaluation: {outcome(meta.get("eligible") if meta.get("admin_tested") else None)}</li><li>Downturn evidence: {outcome(bool(downturn) if meta.get("admin_tested") else None)}</li><li>Comparison compatibility: {outcome(meta.get("compatibility_passed"))}</li></ul>'
            else:checks=f'<ul><li>Recent holdout: {outcome(meta.get("beats_baseline"))}</li><li>Independent downturn: {outcome(downturn.get("beats_baseline"))}</li><li>Comparison compatibility: {outcome(meta.get("compatibility_passed"))}</li></ul>'
            details=''.join(f'<dt>{escape(label)}</dt><dd>{escape(str(meta[key]))}</dd>' for key,label in [('learning_rate','Learning rate'),('hidden','Hidden units'),('layers','Layers'),('lookback','Memory months'),('output_head','Output activation'),('precision','Numeric precision'),('best_epoch','Best epoch'),('recoveries','Recoveries')] if key in meta)
            policy=meta.get('evaluation_policy') or {}
            dates=f'<p>Test dates: {escape(display_dates(policy["test_months"][0]))} – {escape(display_dates(policy["test_months"][-1]))}</p>' if policy.get('test_months') else '<p>Older evaluation method; results may use different test dates.</p>'
            missing=meta.get('missing_test_months') or []
            if missing:dates+=f'<p>Missing test months: {escape(display_dates(", ".join(missing)))}</p>'
            val=meta.get('validation_metrics') or [];ref=meta.get('validation_baseline') or []
            if len(val)>=3 and len(ref)>=3:
                dates+='<details><summary>How the model learned (validation only)</summary><p>These numbers were used to choose the best checkpoint, not to approve the model.</p>'+metrics({'metrics':val,'baseline':ref})+'</details>'
            trials=meta.get('settings_search') or []
            if trials:
                dates+='<details><summary>Automatic setting search</summary><p>Only validation data selected the settings. Lower score is better.</p><ul>'+''.join(f'<li>{int(trial["hidden"])} units · {int(trial["layers"])} layers · learning rate {float(trial["learning_rate"]):g} · {float(trial["score"]):.5f}</li>' for trial in trials)+'</ul></details>'
            horizons=meta.get('horizon_diagnostics') or []
            if horizons:
                dates+='<details><summary>Longer forecast checks</summary><p>Diagnostic results for recursive forecasts. These do not replace the required approval tests.</p>'
                for h in horizons:
                    dates+=f'<h4>{int(h["months"])} month forecast — {int(h["origins"])} starting points; {int(h["invalid"])} invalid forecasts</h4>'+metrics(h)
                dates+='</details>'
            dates+=f'<dl><dt>Training started (UTC)</dt><dd>{escape(display_dates(meta.get("started_at","Not recorded")))}</dd><dt>Training completed (UTC)</dt><dd>{escape(display_dates(meta.get("trained_at","Not recorded")))}</dd><dt>Data snapshot</dt><dd>{escape(str(meta.get("first_month","Unknown")))} to {escape(str(meta.get("last_month","Unknown")))}</dd><dt>Fitting data through</dt><dd>{escape(str(meta.get("train_through","Not recorded")))}</dd><dt>Validation through</dt><dd>{escape(str(meta.get("validation_through","Not recorded")))}</dd><dt>Model file</dt><dd>{escape(str(m.get("artifact","Unknown")))}</dd></dl>'
            coverage=meta.get('data_coverage',{})
            if coverage:dates+='<details><summary>Data by source</summary><ul>'+''.join(f'<li>{escape(k)}: {escape(str(c["first"] or "Unavailable"))} to {escape(str(c["last"] or "Unavailable"))} ({c["verified_months"]} verified months)</li>' for k,c in coverage.items())+'</ul></details>'
            diagnostic_links=[f'<a href="/admin/model-report/{v}/{name}">{label}</a>' for name,label in [('TrainingSummary.txt','Training summary'),('TestingSummary.txt','Testing summary'),('TrainingEpochs.csv','Epoch-by-epoch log')] if diagnostic_path(m,name)]
            if diagnostic_links:dates+='<p class="model-reports">'+' · '.join(diagnostic_links)+'</p>'
            diagnostic=meta.get('training_summary') or {}
            if diagnostic:
                dates+=f'<p>Training: {escape(str(diagnostic.get("epochs_completed","Unknown")))} / {escape(str(diagnostic.get("maximum_epochs","Unknown")))} epochs. {escape(str(diagnostic.get("stop_reason","")))}</p>'
            entry=f'<article class="model-test-card"><h3>Model {v[:8]} — {status_name}</h3><p>{escape(display_dates(meta.get("reason","")))}</p><p><a href="/admin/model-details/{v}">View full model details</a></p><div class="test-result-grid"><div><h4>Prediction accuracy</h4><p>Lower error is better.</p>{metrics(meta)}</div><div><h4>Required checks</h4>{checks}</div></div>{dates}<div class="model-test-actions">{actions}</div><details><summary>Full version and settings</summary><p>{v}</p><dl>{details}</dl></details></article>'
            summary=(f'Model {v[:8]} — {status_name}' if meta.get('protocol')=='five-v1' else f'Model {v[:8]} — Legacy / {model_state}')+' | '+escape(display_dates(meta.get('trained_at','Time not recorded')))+' | Data through '+escape(str(meta.get('last_month','Unknown')))
            card=f'<details class="model-test-card"><summary>{summary}</summary>{entry}</details>'
            if model_state=='candidate' and meta.get('protocol')=='five-v1':versions+=card
            else:archived+=card
        def picker(choices):
            return '<label>Choose model<select name="version" required>'+''.join(f'<option value="{v}">{v[:8]} — {escape(label)}</option>' for v,label in choices)+'</select></label>'
        test_picker=form('test-model',t,'Test selected model',picker(test_choices)) if test_choices else ''
        if deploy_choices:deploy_cards+=form('transition',t,'Deploy selected model',picker(deploy_choices)+'<input type="hidden" name="action" value="approve">')
        if rollback_choices:deploy_cards+='<details><summary>Restore previous approved model</summary>'+form('transition',t,'Rollback',picker(rollback_choices)+'<input type="hidden" name="action" value="rollback">')+'</details>'
        deploy_section=f'<section id="admin-deploy" class="panel"><h2>4. Deploy the model</h2>{help_tip("Deploy","Select any eligible candidate. Only one version serves public forecasts at a time. The former approved model stays available for rollback.")}<p class="admin-active">{status}</p>{deploy_cards or "<p>No candidate is ready. Run model tests first.</p>"}</section>'
        sort_links=' · '.join(f'<a href="/admin?model_sort={key}#admin-checkpoints">{label}{" (selected)" if sort==key else ""}</a>' for key,label in [('status','Eligibility'),('newest','Newest'),('oldest','Oldest'),('data','Latest data')])
        checkpoint_section=f'<section class="panel" id="admin-checkpoints"><h2>Saved models</h2><p>Each candidate has its own saved weights and exact data snapshot. Expand any model to inspect its dates, settings and tests. <a href="/admin/instructions/ModelReset.txt">ModelReset.txt</a> · <a href="/admin/instructions/SettingsSearch.txt">SettingsSearch.txt</a></p><p>Sort: {sort_links}</p><h3>Trained candidates</h3>{versions or "<p>No saved candidates.</p>"}<details><summary>Active, previous, archived and legacy models</summary>{archived or "<p>No historical versions.</p>"}</details></section>'
        links=' · '.join(f'<a href="/admin/logs/{key}">{escape(key.title())}</a>' for key in names)
        saved={'epochs':500, **asdict(TrainingSettings()), 'optional':[]} | automation.load(repo,MANUAL_SETTINGS_KEY)
        def setting(key):return escape(str(saved[key]),quote=True)
        epochs=f'<label>Maximum epochs<input name="epochs" type="number" min="1" max="2000" value="{setting("epochs")}" required></label>'
        features='<fieldset class="training-features"><legend>Training series</legend><p>Required prediction targets</p>'+''.join(f'<label><input type="checkbox" checked disabled> {label} (required)</label>' for label in ('Lower-tier home values','Middle-tier home values','Upper-tier home values','Rental prices','Stock total returns'))+'<p>Optional historical predictors (future unknown values are masked). Missing months are listed in Data readiness. Only verified targets enter the training loss; missing inputs are explicitly masked. CPI is not required for LSTM training; the comparison engine handles inflation separately.</p>'+''.join(f'<label><input type="checkbox" name="feature_{key}" value="1" {"checked" if key in saved["optional"] else ""}> {escape(label)}</label>' for key,label in OPTIONAL_FEATURES.items())+'</fieldset>'
        head_options=''.join(f'<option value="{key}" {"selected" if saved["output_head"]==key else ""}>{label}</option>' for key,label in OUTPUT_HEADS.items())
        tuning=f'<fieldset class="training-features training-settings"><legend>Training settings</legend><label>Alpha (learning rate)<input type="number" name="learning_rate" min="0.000001" max="0.1" step="any" value="{setting("learning_rate")}" required></label><label>Hidden units (cell capacity)<input type="number" name="hidden" min="8" max="256" value="{setting("hidden")}" required></label><label>LSTM layers<input type="number" name="layers" min="1" max="4" value="{setting("layers")}" required></label><label>Memory (lookback months)<input type="number" name="lookback" min="2" max="600" value="{setting("lookback")}" required></label><label>Output activation<select name="output_head">{head_options}</select></label><label><input type="checkbox" name="automatic" value="true" {"checked" if saved["automatic"] else ""}> Reduce alpha automatically when validation stalls</label><label>Early stopping patience<input type="number" name="patience" min="1" max="2000" value="{setting("patience")}" required></label><label>Minimum epochs before early stopping (capped at maximum)<input type="number" name="min_epochs" min="1" max="2000" value="{setting("min_epochs")}" required></label><p>New weights and biases are independently randomized from -1 to 1 at five decimal places. Training uses float64. The LSTM gates and final linear predictions remain unchanged. Nonlinear heads insert one hidden layer. Automatic Set Settings runs at least 100 epochs per trial and checks 6, 12, 24, 36 months and 10, 20, 30, 40, 50 years of memory. Lengths without enough verified fitting and validation data are reported and skipped. <a href="/admin/instructions/SettingsSearch.txt">Settings search instructions</a>.</p></fieldset>'
        recovery=f'<fieldset class="training-features training-settings"><legend>Checkpoint and recovery settings</legend><label>Recent epochs to keep<input name="checkpoint_recent" type="number" min="5" max="50" value="{setting("checkpoint_recent")}" required></label><label>Best validation epochs to keep<input name="checkpoint_best" type="number" min="5" max="50" value="{setting("checkpoint_best")}" required></label><label>Automatic recovery attempts (0 disables)<input name="recovery_attempts" type="number" min="0" max="10" value="{setting("recovery_attempts")}" required></label><label>Alpha multiplier after recovery<input name="recovery_factor" type="number" min="0.1" max="0.9" step="any" value="{setting("recovery_factor")}" required></label><p>The five-output trainer saves recent and best checkpoints and uses early stopping. Resume a saved candidate from its best checkpoint below; optimizer state is restored and the learning-rate scheduler starts a new continuation cycle.</p></fieldset>'
        epochs+='<details class="advanced-training"><summary>Advanced training settings</summary>'+tuning+features+recovery+'</details>'
        training_form=form("train",t,"Train new model",epochs).replace('<form ','<form id="manual-training-form" ',1)+'<p id="training-save-status" role="status">Settings save automatically. Each successful run saves a separate candidate. Existing models are not replaced or rejected.</p>'
        
        limits=gap_policy.load(repo)
        gap_fields=''.join(f'<label>{label}<input type="number" name="{key}" min="0" max="{maximum}" value="{getattr(limits,key)}" required></label>' for key,label,maximum in [('consecutive','Missing months in a row',120),('rolling','Missing months in any 12-month period',12),('calendar','Missing months in the same calendar year',12),('full_years','Completely missing calendar years',10),('backfill_years','Years of earlier home/rent estimates',5)])
        gap_section=f'<details class="gap-settings"><summary>Missing data limits</summary><p>These limits apply per data source when estimating missing history during analysis. Zero means none allowed for that limit. Earlier home and rent estimates have a separate limit. Actual records never change, and estimates never train the model.</p>{form("gap-limits",t,"Save missing data limits",gap_fields)}<p>For example, 2 missing months in a row means a gap of 3 months is too long. All four gap limits must pass. Earlier home and rent estimates use their own limit and method. These starting limits are not a promise of accuracy.</p></details>'
        gap_epochs='<label>Maximum total epochs<input name="epochs" type="number" min="1" max="20000" value="500" required></label>'
        gap_section+='<section class="gap-settings"><h3>Historical Gap Engine</h3><p>Download automatically prepares gaps. Resume uses a matching checkpoint; reset starts a new attempt, without deleting approved artifacts. Only qualified estimates are published.</p>'+form('gap-train',t,'Train / resume gaps',gap_epochs)+form('gap-reset',t,'Start fresh gap attempt',gap_epochs+'<label><input type="checkbox" name="confirm_reset" value="1" required>Confirm fresh initialization</label>')+form('gap-rebuild',t,'Rebuild prepared data (no short-gap retraining)')+stop_control+'<iframe class="training-monitor" title="Gap Engine progress" src="/admin/progress/gaps?embedded=true" loading="lazy"></iframe></section>'
        resume_choices=[(escape(m['id']),m['metadata_json'].get('trained_at','Saved candidate')) for m in models if m['state']=='candidate' and m['metadata_json'].get('baseline_policy')=='training-geometric-drift-v1' and m['metadata_json'].get('protocol')=='five-v1' and re.fullmatch(r'[0-9a-f]{32}',m['id'])]
        if resume_choices:training_form+=form('predict-resume',t,'Resume best predictive checkpoint',picker(resume_choices)+'<label>Additional epochs<input type="number" name="epochs" min="1" max="20000" value="300" required></label>')
        preferences=automation.policy(repo); schedule=automation.load(repo,'state')
        download_checked='checked' if preferences['download'] else ''
        train_checked='checked' if preferences['train'] else ''
        last_check=escape(display_dates(schedule.get('checked_at','Not yet checked')))
        last_train=escape(display_dates(schedule.get('trained_at','Not yet trained automatically')))
        next_due=automation.due_at(preferences,schedule,automation.utcnow())
        next_due=next_due.isoformat() if next_due else 'Disabled'
        schedule_fields=f'<label class="check-line"><input type="checkbox" name="download" value="1" {download_checked}> Automatically check and download verified data</label><label>Monthly refresh day (UTC)<input name="month_day" type="number" min="1" max="28" value="{preferences["month_day"]}"></label><label>Refresh hour (UTC)<input name="refresh_hour" type="number" min="0" max="23" value="{preferences["refresh_hour"]}"></label><label>Weekly test day (Monday=0, Sunday=6)<input name="test_weekday" type="number" min="0" max="6" value="{preferences["test_weekday"]}"></label><label>Weekly test hour (UTC)<input name="test_hour" type="number" min="0" max="23" value="{preferences["test_hour"]}"></label><label class="check-line"><input type="checkbox" name="train" value="1" {train_checked}> Automatically train only when selected verified training data changes</label>'
        automation_section=f'<section id="admin-automation" class="panel orange-panel"><h2>Automation &amp; scheduling</h2>{help_tip("Automatic updates","Choose the fixed monthly refresh date and weekly test time. Turn on automatic training to create a new candidate when data changes. Nothing goes live until you test and deploy it.")}<p>Scheduled work begins only after the website is healthy, with a 15-minute startup grace period. Manual training is available immediately. No model is approved automatically.</p>{form("automation",t,"Save automation settings",schedule_fields)}<dl class="schedule-status"><dt>Last scheduled check (UTC)</dt><dd>{last_check}</dd><dt>Last automatic candidate (UTC)</dt><dd>{last_train}</dd><dt>Next scheduled check (subject to startup delay)</dt><dd>{escape(display_dates(next_due))}</dd></dl><p>Automatic training uses saved manual settings when present; otherwise it uses .env defaults. Each successful run saves a separate candidate. Turn off automatic training to use only manual training.</p></section>'
        from .training_monitor import SOURCES
        retry_options=''.join(f'<option value="{key}">{escape(label)}</option>' for key,label in SOURCES.items())
        retry_form=form('retry-source',t,'Retry selected source',f'<label>Data source<select name="source">{retry_options}</select></label>')
        return page('Model management',f'{help_tip("How to use this page","Prepare the data. Train the model. Test it on separate past data. If it passes, deploy it. Open the question mark beside any section for help.")}<div class="admin-command"><div><span class="command-eyebrow">MODEL OPERATIONS</span><strong>Prepare → Train → Test → Deploy</strong><p>Signed in as {escape(row["username"])}</p></div><div class="command-state"><span class="command-eyebrow">LAST ACTION (AT PAGE LOAD)</span><strong>{escape(state)}</strong></div></div><nav class="admin-section-nav modular-nav" aria-label="Administration sections"><div class="admin-nav-group"><strong>Build a model</strong><div><a href="#admin-data">1. Prepare</a><a href="#admin-training">2. Train</a><a href="#admin-deployment">3. Model tests</a><a href="#admin-deploy">4. Deploy</a></div></div><div class="admin-nav-group"><strong>Manage models</strong><div><a href="#admin-checkpoints">Saved models</a><a href="#admin-automation">Automation</a></div></div><div class="admin-nav-group"><strong>Manage website</strong><div><a href="#admin-testing">Website checks</a><a href="/admin/notifications">Alerts</a><a href="/admin/operations">Operations logs</a><a href="#admin-security">Account security</a></div></div></nav><div class="admin-grid"><section id="admin-data" class="panel blue-panel"><h2>1. Prepare data</h2>{help_tip("Prepare data","Click Download and prepare data to get new numbers. See which dates we have and what is missing. Open Missing data limits to set how many missing months can be estimated for comparisons. Training uses real records only.")}<p>Get the latest numbers and check which months are ready to use. <a href="/admin/instructions/PreparedMarket.txt">Gap and forecast preparation instructions</a>.</p>{form("refresh",t,"Download and prepare data")}{retry_form}<iframe class="training-monitor data-monitor" title="Verified data readiness" src="/admin/progress/data?embedded=true" loading="lazy"></iframe>{gap_section}</section><section id="admin-training" class="panel green-panel"><h2>2. Train the model</h2>{help_tip("Train the model","Train a new candidate using all five required outputs. Training preserves all saved candidates. The status tells you when training is done. Open the error log if something goes wrong.")}<p>Train the five-output model using verified past data. Your live model will not change.</p><iframe class="training-monitor run-monitor" title="Training and model test activity" src="/admin/progress/activity?embedded=true" loading="lazy"></iframe>{stop_control}<p><a href="/admin/automatic-settings">Automatic Set Settings</a></p>{training_form}</section><section id="admin-deployment" class="panel"><h2>3. Model tests</h2>{help_tip("Test and deploy","Test the candidate on independent data. Each output is evaluated against its own baseline. Deploy only after mandatory tests pass. If a test fails, read its diagnostic report before training again. The old live model stays available.")}<p class="admin-active">{status}</p><p>Choose any saved candidate and test it on separate past data. If it passes, open Deploy. <a href="/admin?refresh=results#admin-deployment">Refresh test results</a> · <a href="/admin/logs/errors">Error log</a>.</p><p><a href="#admin-training">View live training and testing activity</a></p>{test_picker}<p><a href="#admin-checkpoints">View saved models, training dates and test results</a>.</p></section>{deploy_section}{checkpoint_section}{automation_section}<section id="admin-testing" class="panel orange-panel"><h2>Website checks</h2>{help_tip("Website checks","Run all tests to check the website code. These are not prediction tests. Open the logs to see what passed or failed.")}<p>These check the website and its code, not forecasting accuracy.</p>{form("run-all",t,"Run all tests")}<iframe class="training-monitor test-monitor" title="Website test status" src="/admin/progress/software?embedded=true" loading="lazy"></iframe><details class="admin-log-links"><summary>View logs</summary><p>{links}</p></details></section><section id="admin-security" class="panel"><h2>Account security</h2>{security_info}{help_tip("Account security","Change your password here. Sign out when you finish.")}{form("password",t,"Change password",'<label>Current password<input type="password" name="old" required></label><label>New password<input type="password" name="new" minlength="12" required></label>')}{form("logout",t,"Sign out")}</section></div>',row=row)
    def read_log(name):
        if name=="errors":return training_monitor.error_history({key:read_log(key) for key in ("manual","pipeline","gaps")})
        path=reports/names[name]
        if not path.is_file():return 'No report yet.'
        with path.open('rb') as f:
            f.seek(max(0,path.stat().st_size-1_000_000))
            return f.read().decode('utf-8',errors='replace')
    @router.get('/admin/model-details/{version}')
    def model_details(version:str,request:Request):
        row=require(request);repo=request.app.state.repo
        model=next((m for m in repo.rows(read.model_rows()) if m['id']==version),None)
        if not model:raise HTTPException(404,'Unknown model')
        meta=model['metadata_json'];experiment=automation.load(repo,'experimental_model').get('version')==version
        fields=''.join(f'<tr><th scope="row">{escape(k.replace("_"," "))}</th><td>{escape(json.dumps(v,ensure_ascii=False) if isinstance(v,(list,dict)) else str(v))}</td></tr>' for k,v in meta.items())
        control=form('experimental-model',row['csrf'],'Select for experimental review',f'<input type="hidden" name="version" value="{escape(version)}"><label class="check-line"><input type="checkbox" name="confirm" value="1" required> I understand failed tests remain failed and public results are unchanged.</label>') if meta.get('admin_tested') and not meta.get('eligible') else ''
        return page('Model details',f'<p>Model {escape(version)} · {escape(model["state"])} · {"Experimental selection" if experiment else "Standard review"}</p><p><a href="/admin/forecast-preview/{escape(version)}">View saved forecast values</a></p>{control}<div class="table-scroll"><table class="formula-table">{fields}</table></div>',row=row)
    @router.get('/admin/forecast-preview/{version}')
    def forecast_preview(version:str,request:Request):
        row=require(request);repo=request.app.state.repo
        model=next((m for m in repo.rows(read.model_rows()) if m['id']==version),None)
        if model is None:raise HTTPException(404,'Unknown model')
        if model['metadata_json'].get('protocol')=='five-v1':
            from sqlalchemy import select
            from .sql.schema import series_forecasts
            rows=repo.rows(select(series_forecasts).where(series_forecasts.c.model_id==version).order_by(series_forecasts.c.series,series_forecasts.c.month,series_forecasts.c.method))
            cells=''.join(f'<tr><td>{escape(r["series"])}</td><td>{escape(display_dates(r["month"]))}</td><td>{escape(r["method"])}</td><td>{r["value"]:.4f}</td><td>{r["low"]:.4f}</td><td>{r["high"]:.4f}</td></tr>' for r in rows)
            return page('Forecast preview',f'<section class="panel"><p><a href="/admin#admin-deployment">Return to model tests</a></p><p>Model {escape(version)}. Stock returns are fractions; other values are dollars. Ranges are illustrative.</p><div class="table-scroll"><table><tr><th>Series</th><th>Month</th><th>Method</th><th>Value</th><th>Low</th><th>High</th></tr>{cells or "<tr><td colspan=6>No stored forecasts.</td></tr>"}</table></div></section>',row=row)
        records=repo.rows(read.forecast_rows(),dict(version=version,city='San Diego, CA'))
        data=''.join(f'<tr><td>{escape(display_dates(r["month"]))}</td><td>${r["home"]:,.0f}</td><td>${r["rent"]:,.0f}</td><td>{r["stock"]*100:.2f}%</td></tr>' for r in records)
        return page('Forecast preview',help_tip('Forecast preview','Look at the model’s predictions by month. These numbers are estimates, not promises. Visitors cannot use a candidate until it passes tests and you deploy it.')+f'<section class="panel"><p><a href="/admin#admin-deployment">Return to model management</a></p><p><strong>Experimental model output — not approved for public comparison unless explicitly activated.</strong></p><p>Model {escape(version)} · {escape(model["state"])}</p><div class="table-scroll"><table><tr><th>Month</th><th>Home value</th><th>Monthly rent</th><th>Monthly stock return</th></tr>{data or "<tr><td colspan=4>No stored forecasts.</td></tr>"}</table></div></section>',row=row)
    @router.get('/admin/operations')
    def operations(request:Request):
        row=require(request);items=[]
        for key,filename in names.items():
            path=reports/filename;size=path.stat().st_size if path.is_file() else 0
            clear='' if key=='errors' or not size else form('archive-log',row['csrf'],'Archive and clear',f'<input type="hidden" name="log" value="{key}"><label class="check-line"><input type="checkbox" name="confirm" value="1" required> Confirm</label>')
            items.append(f'<tr><th scope="row">{escape(key.title())}</th><td>{size:,} bytes</td><td><a href="/admin/logs/{key}">View log</a> · <a href="/admin/logs/{key}?raw=1" download>Save copy</a></td><td>{clear}</td></tr>')
        return page('Operations logs','<p>Review downloads, gap training, predictive training, model tests and website checks. Archived logs remain in runtime/quality/archive. Stop active jobs before clearing a log.</p><div class="table-scroll"><table><thead><tr><th>Log</th><th>Size</th><th>Review</th><th>Archive</th></tr></thead><tbody>'+''.join(items)+'</tbody></table></div><p><a href="/admin/automatic-settings">Automatic settings search log</a> · <a href="/admin/notifications">Database alerts</a></p>',row=row)
    @router.get('/admin/logs/{name}')
    def logs(name:str,request:Request):
        row=require(request)
        if name not in names: raise HTTPException(404,'Unknown log')
        content=read_log(name)
        if 'text/html' in request.headers.get('accept',''):
            return page(f'{name.title()} log',help_tip('Read this log','This is a record of what happened. Look for errors or failed checks. Use Download log to keep a copy for troubleshooting.')+f'<section class="panel"><p><a href="/admin">Return to administration</a></p><pre class="training-log">{escape(display_dates(content))}</pre><p><a href="/admin/logs/{name}?raw=1" download>Download log</a></p></section>',row=row) if request.query_params.get('raw')!='1' else PlainTextResponse(content,headers={'Cache-Control':'no-store','Content-Disposition':f'attachment; filename="{names[name]}"'})
        return PlainTextResponse(content,headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'})
    @router.get('/admin/progress/{name}')
    def progress_page(name:str,request:Request,embedded:bool=False):
        row=require(request)
        if name not in ('pipeline','manual','current','data','test','software','gaps','activity'):raise HTTPException(404,'Unknown training log')
        logs={key:read_log(key) for key in ('manual','pipeline')}
        if name=='data':
            title='Data readiness'
            saved=automation.load(request.app.state.repo,MANUAL_SETTINGS_KEY)
            body=training_monitor.readiness_body(request.app.state.repo,logs,saved.get('optional',[]),saved.get('lookback',24),policy_version=1,five=True)
        elif name=='gaps':
            title='Gap Engine progress';content=read_log('gaps')
            body='<p>Latest manual gap operation (automatic download preparation also appears in the pipeline log).</p><pre class="monitor-tail">'+escape(display_dates('\n'.join(content.splitlines()[-35:])))+'</pre><p><a href="/admin/logs/gaps" target="_blank" rel="noopener">Full gap log</a></p>'
        elif name=='software':
            title='Website test status'
            job=jobs.get('tests');content=read_log('run')
            if job is not None and job.poll() is None:label='Website checks running'
            elif job is not None:label='Website checks passed' if job.returncode==0 else 'Website checks did not pass'
            else:label='No website check started in this server session'
            body=f'<p class="monitor-state">{label}</p><p><a href="/admin/logs/run" target="_blank" rel="noopener">Read the website test report</a></p>'
            if content!='No report yet.':body+='<p>Latest log:</p><pre class="monitor-tail">'+escape(display_dates('\n'.join(content.splitlines()[-8:])))+'</pre>'
        elif name in ('test','activity'):
            title='Training and testing activity' if name=='activity' else 'Model test status'
            run=training_monitor.latest(logs,('test','train','all') if name=='activity' else ('test',))
            job=jobs.get('pipeline');active=bool(job is not None and job.poll() is None)
            if run and run['action']=='test':body=training_monitor.test_body(run)
            elif name=='activity':body=training_monitor.training_body(run,active=active)
            else:body=training_monitor.test_body(None)
            if run:body+='<h3>Latest details</h3><pre class="monitor-tail">'+escape(display_dates('\n'.join(run['text'].splitlines()[-18:])))+'</pre>'
            if active:body='<p role="status">Operation running. Live updates appear here.</p>'+body
        else:
            title='Training status'
            selected=logs if name=='current' else {name:logs[name]}
            run=training_monitor.latest(selected,('train','all','unknown'))
            (root/'runtime').mkdir(parents=True,exist_ok=True)
            try:
                with FileLock(str(root/'runtime'/'model-pipeline.lock'),timeout=0):active=False
            except Timeout:active=True
            body=training_monitor.training_body(run,active=active)
            if name!='current' and run:
                data_lines=[line.removeprefix('Training data: ') for line in run['text'].splitlines() if line.startswith('Training data: ')]
                if data_lines:body+='<details><summary>Verified training data coverage</summary><ul>'+''.join(f'<li>{escape(display_dates(line))}</li>' for line in data_lines)+'</ul></details>'
        body=f'<section class="monitor-content live-region" data-live="/admin/progress/{name}?embedded=true"><h2>{title}</h2>{body}</section>'
        if embedded:
            interval=15 if name=='data' else 3
            return HTMLResponse(f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><link rel="stylesheet" href="/static/style.css?v=ultimate1"><script type="module" src="/static/admin-live.mjs"></script><title>{title}</title></head><body class="monitor-page">{body}</body></html>',headers={'Cache-Control':'no-store','X-Frame-Options':'SAMEORIGIN'})
        return page(title,body+'<p><a href="/admin">Return to administration</a></p>',refresh=True,row=row)
    @router.post('/admin/{action}')
    async def action(action:str,request:Request):
        row,data=await protected(request);repo=request.app.state.repo
        if action=='logout':
            auth.logout(repo,request.cookies[COOKIE]);response=RedirectResponse('/admin/login',303);response.delete_cookie(COOKIE);return response
        if action=='experimental-model':
            version=data.get('version','');target=next((m for m in repo.rows(read.model_rows()) if m['id']==version),None)
            if data.get('confirm')!='1' or not target or not target['metadata_json'].get('admin_tested') or target['metadata_json'].get('eligible'):raise HTTPException(422,'Choose a failed tested candidate and confirm experimental review')
            automation.save(repo,'experimental_model',{'version':version,'selected_by':row['username']});repo.event('review','Experimental model selected for administrator review: '+version)
            return RedirectResponse('/admin/model-details/'+version,303)
        if action=='archive-log':
            from datetime import datetime,timezone
            from uuid import uuid4
            key=data.get('log','')
            if key not in names or key=='errors' or data.get('confirm')!='1':raise HTTPException(422,'Choose an individual log and confirm')
            with lock:
                if any(j.poll() is None for j in jobs.values()):raise HTTPException(409,'Wait for active operations before clearing logs')
                (root/'runtime').mkdir(parents=True,exist_ok=True)
                try:
                    with FileLock(str(root/'runtime'/'model-pipeline.lock'),timeout=0):
                        path=reports/names[key];archive=reports/'archive';archive.mkdir(parents=True,exist_ok=True)
                        if path.is_file():path.replace(archive/(datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')+'-'+uuid4().hex[:8]+'-'+path.name))
                except Timeout as exc:raise HTTPException(409,'Maintenance running; try again after it stops') from exc
            return RedirectResponse('/admin/operations',303)
        if action=='automatic-settings':
            from uuid import uuid4
            with lock:
                if any(jobs[k].poll() is None for k in ('pipeline','tuning') if k in jobs):raise HTTPException(409,'Another model operation is running')
                folder=root/'runtime'/'tuning';folder.mkdir(parents=True,exist_ok=True)
                try:
                    with FileLock(str(root/'runtime'/'model-pipeline.lock'),timeout=0):
                        run='admin_'+uuid4().hex
                        save_status(folder/'admin-status.json',run=run,state='starting',message='Starting parallel search')
                        workers=min(4,max(1,(os.cpu_count() or 2)//2));threads=min(2,max(1,(os.cpu_count() or 2)//workers))
                        with (folder/(run+'.log')).open('w',encoding='utf8') as output:
                            jobs['tuning']=subprocess.Popen([sys.executable,'-u','-m','marketmirror.auto_settings',run,str(workers),str(threads)],cwd=root,env=dict(os.environ,PYTHONUNBUFFERED='1',PYTHONIOENCODING='utf-8'),stdout=output,stderr=subprocess.STDOUT)
                except Timeout as exc:raise HTTPException(409,'Model maintenance or settings search is running') from exc
            return RedirectResponse('/admin/automatic-settings',303)
        if action in ('train','new','auto-new','train-five','all','save-training','reset-training','test-model','refresh','gap-train','gap-reset','gap-rebuild','predict-resume','transition','select-training','clear-selection','cleanup-models') and 'tuning' in jobs and jobs['tuning'].poll() is None:
            raise HTTPException(409,'Automatic settings search is running; wait until it completes')
        if action=='retry-source':
            from .providers import adapters
            key=data.get('source','')
            if key not in {a.key for a in adapters()}:raise HTTPException(422,'Unknown market data source')
            with lock:
                if any(jobs[k].poll() is None for k in ('pipeline','tuning') if k in jobs):raise HTTPException(409,'Another model operation is running')
                reports.mkdir(parents=True,exist_ok=True)
                with (reports/'manual-pipeline.log').open('a',encoding='utf8') as output:
                    jobs['pipeline']=subprocess.Popen([sys.executable,'-u','-m','marketmirror.pipeline_cli','retry-source',key],cwd=root,env=dict(os.environ,PYTHONUNBUFFERED='1',PYTHONIOENCODING='utf-8'),stdout=output,stderr=subprocess.STDOUT)
            return RedirectResponse('/admin#admin-data',303)
        if action in ('gap-train','gap-reset','gap-rebuild','predict-resume'):
            try:
                epochs=int(data.get('epochs','500'))
                if not 1<=epochs<=20000:raise ValueError('Epochs must be 1–20000')
                if action=='gap-reset' and data.get('confirm_reset')!='1':raise ValueError('Confirm fresh initialization')
                if action=='predict-resume' and not re.fullmatch(r'[0-9a-f]{32}',data.get('version','')):raise ValueError('Choose a current predictive candidate')
            except ValueError as exc:raise HTTPException(422,str(exc)) from exc
            with lock:
                if any(jobs[k].poll() is None for k in ('pipeline','tuning') if k in jobs):raise HTTPException(409,'Another model operation is running')
                reports.mkdir(parents=True,exist_ok=True)
                env=dict(os.environ,PYTHONUNBUFFERED='1',PYTHONIOENCODING='utf-8')
                stop_markers.pop('pipeline',None)
                command=[sys.executable,'-u','-m','marketmirror.pipeline_cli',action,str(epochs)]
                if action in ('predict-resume','gap-train','gap-reset'):
                    from uuid import uuid4
                    marker=reports/('stop-'+uuid4().hex+'.flag');stop_markers['pipeline']=marker;env['MM_TRAIN_STOP_FILE']=str(marker.resolve())
                    if action=='predict-resume':command.append(data['version'])
                with (reports/('gap-training.log' if action.startswith('gap-') else 'manual-pipeline.log')).open('a',encoding='utf8') as output:
                    jobs['pipeline']=subprocess.Popen(command,cwd=root,env=env,stdout=output,stderr=subprocess.STDOUT)
            return RedirectResponse('/admin#admin-data' if action.startswith('gap-') else '/admin#admin-training',303)
        if action=='gap-limits':
            try:gap_policy.save(repo,data)
            except ValueError as exc:raise HTTPException(422,str(exc)) from exc
            return RedirectResponse('/admin#admin-data',303)
        if action=='automation':
            try: automation.save_policy(repo,data)
            except ValueError as exc: raise HTTPException(422,str(exc)) from exc
            return RedirectResponse('/admin#admin-automation',303)
        if action=='password':
            try:auth.change_password(repo,row['username'],data.get('old',''),data.get('new',''))
            except ValueError as exc:return page('Password not changed',f'<p>{escape(str(exc))}</p><a href="/admin">Back</a>',400,row=row)
            response=RedirectResponse('/admin/login',303);response.delete_cookie(COOKIE);return response
        if action=='stop-training':
            with lock:
                marker=stop_markers.get('pipeline');job=jobs.get('pipeline')
                if marker is None or job is None or job.poll() is not None:raise HTTPException(409,'No manual training job is running')
                marker.touch()
            return RedirectResponse('/admin#admin-training',303)
        if action=='test-model':
            version=data.get('version','')
            if not re.fullmatch(r'[0-9a-f]{32}',version) or not any(m['id']==version and m['state']=='candidate' and m['metadata_json'].get('protocol')=='five-v1' for m in repo.rows(read.model_rows())):
                raise HTTPException(422,'Choose a saved model that has not been deployed')
            with lock:
                if 'pipeline' in jobs and jobs['pipeline'].poll() is None:raise HTTPException(409,'Another operation is running')
                reports.mkdir(parents=True,exist_ok=True)
                env=dict(os.environ,PYTHONUNBUFFERED='1',PYTHONIOENCODING='utf-8')
                stop_markers.pop('pipeline',None)
                with (reports/'manual-pipeline.log').open('a',encoding='utf-8') as output:
                    jobs['pipeline']=subprocess.Popen([sys.executable,'-u','-m','marketmirror.pipeline_cli','test',version],cwd=root,env=env,stdout=output,stderr=subprocess.STDOUT)
            return RedirectResponse('/admin#admin-deployment',303)
        if action=='transition':
            try:
                if 'pipeline' in jobs and jobs['pipeline'].poll() is None:raise HTTPException(409,'Wait for the current job to finish')
                (root/'runtime').mkdir(parents=True,exist_ok=True)
                with FileLock(str(root/'runtime'/'model-pipeline.lock'),timeout=0):
                    if data.get('action') in ('approve','rollback'):
                        target=next((m for m in repo.rows(read.model_rows()) if m['id']==data.get('version')),None)
                        if not target or target['metadata_json'].get('protocol')!='five-v1' or target['metadata_json'].get('baseline_policy')!='training-geometric-drift-v1' or not target['metadata_json'].get('admin_tested') or not target['metadata_json'].get('eligible'):raise ValueError('Only independently tested five-output models may be deployed')
                        from .prepared_market import preflight_candidate
                        preflight_candidate(repo,target,progress=lambda message: repo.event('prepared',message))
                    repo.transition(data.get('version',''),data.get('action',''))
                    if data.get('action') in ('approve','rollback'):
                        from .prepared_market import prepare as prepare_market
                        prepare_market(repo,progress=lambda message: repo.event('prepared',message))
            except Timeout as exc:raise HTTPException(409,'Wait for the current job to finish') from exc
            except ValueError as exc:raise HTTPException(422,str(exc)) from exc
            return RedirectResponse('/admin#admin-deploy',303)
        if action=='remove-rejected':
            if data.get('version')==training_sessions.selected(repo).get('run'):raise HTTPException(422,'Selected training model is protected')
            if data.get('confirm')!='1':raise HTTPException(422,'Explicit confirmation required')
            try:repo.remove_rejected(data.get('version',''))
            except ValueError as exc:raise HTTPException(422,str(exc)) from exc
            return RedirectResponse('/admin#admin-deployment',303)
        if action in ('select-training','clear-selection','cleanup-models'):
            try:
                if action=='cleanup-models':
                    if data.get('confirm')!='1':raise ValueError('Explicit confirmation required')
                    if 'pipeline' in jobs and jobs['pipeline'].poll() is None:raise HTTPException(409,'Training is running; wait until it stops before deleting')
                    training_sessions.cleanup(root,repo,[k[7:] for k,v in data.items() if k.startswith('delete_') and v=='1'],purge=data.get('purge')=='1')
                else:
                    folder=root/'runtime';folder.mkdir(parents=True,exist_ok=True)
                    if 'pipeline' in jobs and jobs['pipeline'].poll() is None:raise HTTPException(409,'Training is running')
                    with FileLock(str(folder/'model-pipeline.lock'),timeout=0):
                        if action=='clear-selection':automation.save(repo,training_sessions.KEY,{})
                        else:
                            chosen=next((r for r in training_sessions.grouped(root,repo) if r['run']==data.get('run') and r['checkpoints']),None)
                            if not chosen:raise ValueError('No retained checkpoint for that run')
                            cp=training_sessions.best_checkpoint(chosen);prior=cp['settings']
                            saved=automation.load(repo,MANUAL_SETTINGS_KEY)
                            saved.update({k:prior[k] for k in ('hidden','layers','lookback','bias','bias_init','automatic') if k in prior and prior[k] is not None})
                            saved.update(learning_rate=cp['alpha'],optional=[k for k in prior.get('features',[]) if k in OPTIONAL_FEATURES])
                            automation.save(repo,MANUAL_SETTINGS_KEY,saved)
                            training_sessions.select(repo,chosen['run'],chosen['session'])
            except Timeout as exc:raise HTTPException(409,'Training or maintenance is running') from exc
            except (ValueError,OSError) as exc:raise HTTPException(422,str(exc)) from exc
            return RedirectResponse('/admin#admin-checkpoints',303)
        if action=='reset-training':
            automation.save(repo,MANUAL_SETTINGS_KEY,{})
            return RedirectResponse('/admin#admin-training',303)
        if action=='resume':raise HTTPException(422,'Legacy checkpoints cannot be used for five-output training')
        if action not in ('run-all','all','refresh','train','new','resume','save-training','auto-new','train-five'):raise HTTPException(404,'Unknown action')
        try:epochs=int(data.get('epochs','40'))
        except ValueError:raise HTTPException(422,'Invalid epochs')
        if not 1<=epochs<=2000:raise HTTPException(422,'Epochs must be 1–2000')
        try: settings=TrainingSettings.from_form({**data,"bias":"true","bias_init":"0"},epochs)
        except (ValueError,TypeError,OverflowError) as exc: raise HTTPException(422,str(exc)) from exc
        optional=[key for key in OPTIONAL_FEATURES if data.get('feature_'+key)=='1']
        if any(k.startswith('feature_') and k[8:] not in OPTIONAL_FEATURES for k in data):raise HTTPException(422,'Unknown training feature')
        if action=='save-training':
            automation.save(repo,MANUAL_SETTINGS_KEY,{'epochs':epochs,**asdict(settings),'optional':optional})
            if request.headers.get('x-mm-autosave')=='1':return JSONResponse({'saved':True},headers={'Cache-Control':'no-store'})
            return RedirectResponse('/admin#admin-training',303)
        resume=None
        if action=='resume':
            try:
                resume=(data.get('run',''),int(data.get('epoch','0')))
                saved=CheckpointStore.load(root,*resume)
                prior=saved['settings'];optional=[key for key in prior['features'] if key in OPTIONAL_FEATURES]
                values={key:prior[key] for key in asdict(settings) if key in prior and prior[key] is not None}
                values.update(learning_rate=float(data.get('learning_rate',saved['optimizer']['param_groups'][0]['lr'])),min_epochs=min(prior['min_epochs'],epochs))
                settings=TrainingSettings(**values)
            except (ValueError,TypeError,KeyError,OSError,RuntimeError) as exc:raise HTTPException(422,str(exc)) from exc
        if action in ('train','all','new','resume','auto-new','train-five'):
            automation.save(repo,MANUAL_SETTINGS_KEY,{'epochs':epochs,**asdict(settings),'optional':optional})
        key='tests' if action=='run-all' else 'pipeline' 
        with lock:
            busy=key in jobs and jobs[key].poll() is None
            if not busy:
                reports.mkdir(parents=True,exist_ok=True)
                env=dict(os.environ,PYTHONUNBUFFERED='1',PYTHONIOENCODING='utf-8')
                if key=='tests':
                    env.update(MM_TEST_MODE='full',MM_DISABLED_TESTS='',MM_DISABLED_JS_TESTS='',MM_ENFORCE_PYTHON_COVERAGE='false',MM_ENFORCE_JS_COVERAGE='false',MM_REQUIRE_ACCEPTANCE='false')
                    command=[sys.executable,'-u',str(root/'start.py'),'--test-only'];filename='admin-run.txt'
                else:
                    command=[sys.executable,'-u','-m','marketmirror.pipeline_cli','train-five' if action in ('train','new','auto-new','train-five') else action,str(epochs),','.join(optional),json.dumps(asdict(settings))];filename='manual-pipeline.log'
                    if resume:command.append(json.dumps(resume))
                    stop_markers.pop('pipeline',None)
                    if action in ('train','all','new','resume','auto-new','train-five'):
                        from uuid import uuid4
                        marker=reports/('stop-'+uuid4().hex+'.flag')
                        stop_markers['pipeline']=marker
                        env['MM_TRAIN_STOP_FILE']=str(marker.resolve())
                with (reports/filename).open('a',encoding='utf-8') as output:jobs[key]=subprocess.Popen(command,cwd=root,env=env,stdout=output,stderr=subprocess.STDOUT)
        if busy:raise HTTPException(409,'Operation already running')
        return RedirectResponse('/admin#admin-training' if action in ('train','all','new','resume','auto-new','train-five') else '/admin#admin-testing' if action=='run-all' else '/admin#admin-data',303)
    return router
