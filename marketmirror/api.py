# /marketmirror/api.py
import mimetypes
import os
from .auth import bootstrap, session
from contextlib import asynccontextmanager
from typing import Literal
from fastapi import FastAPI,HTTPException,Request
from fastapi.responses import FileResponse,HTMLResponse,Response
from html import escape
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel,Field,ConfigDict
from .config import ROOT,database_url
from .repository import Repository
from . import service, public_data
from .sql import read
from .admin import admin_router, admin_menu, COOKIE

class Scenario(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    city:Literal['San Diego, CA']; year:int=Field(ge=1900,le=2100); cash:float=Field(ge=0,le=100_000_000); years:int=Field(ge=1,le=50)
    start_month:int=Field(default=1,ge=1,le=12)
    duration_months:int|None=Field(default=None,ge=1,le=600)
    down_payment_override:float|None=Field(default=None,ge=0,le=100_000_000)
    years_in_home:int|None=Field(default=None,ge=1,le=50)
    price_tier:Literal['lower','middle','upper']='middle'
    loan:Literal['conventional','fha','va']='conventional'; term:Literal[15,30]=30
    closing:float|None=Field(default=None,ge=0,le=.2); selling:float|None=Field(default=None,ge=0,le=.2); tax:float|None=Field(default=None,ge=0,le=.1); maintenance:float|None=Field(default=None,ge=0,le=.1)
    insurance:float|None=Field(default=None,ge=0,le=100000); renter_insurance:float|None=Field(default=None,ge=0,le=100000)
    price_override:float|None=Field(default=None,gt=0,le=100_000_000); rent_override:float|None=Field(default=None,gt=0,le=100000); rate_override:float|None=Field(default=None,ge=0,le=30)
class Problem(BaseModel):
    model_config=ConfigDict(extra="forbid")
    category:Literal["general","calculation","data","accessibility"]="general"
    message:str=Field(min_length=1,max_length=2000)

class Feedback(BaseModel):
    model_config=ConfigDict(extra='forbid')
    answer:Literal['yes','no','partly']

def create_app(repo=None):
    @asynccontextmanager
    async def lifespan(app):
        if repo is None:
            app.state.repo=Repository.connect(database_url()); app.state.repo.initialize()
            bootstrap(app.state.repo,os.getenv("MM_ADMIN_PASSWORD",""))
        else: app.state.repo=repo
        yield
        if repo is None: app.state.repo.engine.dispose()
    app=FastAPI(title='Market Mirror',lifespan=lifespan)
    from .rate_limit import RateLimiter
    limiter=RateLimiter(limit=60)
    @app.middleware('http')
    async def protect_public_requests(request,call_next):
        if request.method=='POST' and request.url.path in {'/api/compare','/api/defaults','/api/report.pdf','/api/problem','/api/feedback'}:
            from fastapi.responses import JSONResponse
            if not limiter.allow((request.client.host if request.client else 'unknown',request.url.path)):
                return JSONResponse({'detail':'Too many requests. Please try again in a minute.'},status_code=429,headers={'Retry-After':'60','Cache-Control':'no-store'})
        response=await call_next(request)
        if request.url.path.startswith('/api/') or request.url.path.startswith('/admin'):
            response.headers['Cache-Control']='no-store'
        return response
    mimetypes.add_type('text/javascript', '.mjs', strict=True)
    mimetypes.add_type('text/javascript', '.js', strict=True)
    app.include_router(admin_router(ROOT))
    app.mount('/static',StaticFiles(directory=ROOT/'frontend'),name='static')
    def public_page(request, filename):
        row=session(app.state.repo,request.cookies.get(COOKIE))
        if not row:
            return FileResponse(ROOT/'frontend'/filename)
        content=(ROOT/'frontend'/filename).read_text(encoding='utf-8')
        return HTMLResponse(content.replace('<a href="/admin">Admin</a>',admin_menu(row)),headers={'Cache-Control':'no-store'})
    @app.get('/')
    def home(request:Request): return public_page(request,'index.html')
    @app.get('/learn')
    def learn(request:Request): return public_page(request,'learn.html')
    @app.get('/help')
    def help_page(request:Request): return public_page(request,'help.html')
    @app.get('/model')
    def model(request:Request):
        row=session(app.state.repo,request.cookies.get(COOKIE))
        models=app.state.repo.rows(read.model_rows())
        approved=next((m for m in models if m['state']=='approved'),None)
        content='No approved forecasting model. Historical comparisons remain available when verified data is present.'
        if approved:
            content=f"Approved version: {escape(approved['id'])}. See the training and forecast coverage below."
        return HTMLResponse(f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Model and data | Market Mirror</title><link rel="stylesheet" href="/static/style.css"></head><body><header><a class="brand" href="/"><img class="brand-symbol" src="/static/hero.png" alt="" width="48" height="48"> MARKET MIRROR</a><nav aria-label="Main"><a href="/">Compare</a><a href="/learn">Learn</a><a href="/model">Model &amp; data</a><a href="/help">Help</a>{admin_menu(row)}</nav></header><main class="content-shell"><h1>Behind the numbers</h1><section class="panel"><img class="section-emblem" src="/static/brand.png" width="60" height="60" alt=""><h2>Current model</h2><p>{content}</p><h2>How the model is evaluated</h2><p>Forecasts are estimates, tested against historical holdout data and simple baselines. Unapproved candidates cannot supply comparison results.</p><a href="#data-coverage">View historical coverage by source</a> · <a href="/data/view">View collected monthly data</a></section>{public_data.inventory(app.state.repo, models)}</main></body></html>')
    @app.get('/calculations')
    def calculation_guide():
        from .calculations import html
        return HTMLResponse('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Calculation guide</title><link rel="stylesheet" href="/static/style.css"><main class="content-shell data-viewer"><h1>How Market Mirror calculates values</h1><p>Read the formulas and the assumptions used by the current prototype.</p>'+html()+'</main></html>',headers={'X-Frame-Options':'SAMEORIGIN'})
    @app.get('/data/view')
    def collected_data(year:int|None=None,source:str|None=None):
        from .data_viewer import render
        return HTMLResponse('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Collected market data</title><link rel="stylesheet" href="/static/style.css"></head><body><main class="content-shell data-viewer">'+render(app.state.repo,year,source)+'</main></body></html>',headers={'Cache-Control':'no-store','X-Frame-Options':'SAMEORIGIN'})
    @app.get('/api/health')
    def health():
        app.state.repo.rows(read.source_rows()); return {'status':'ok'}
    @app.get('/api/data')
    def data():
        monthly=service.comparison_month_options(app.state.repo)
        return dict(coverage=service.coverage(app.state.repo),comparison_options=service.comparison_options(app.state.repo,monthly),comparison_month_options=monthly,sources=app.state.repo.rows(read.source_rows()))
    @app.post('/api/defaults')
    def defaults(s:Scenario):
        try: return service.defaults(app.state.repo,s.city,s.year,s.term,s.price_tier,s.start_month)
        except ValueError as e: raise HTTPException(422,str(e)) from e
    @app.post('/api/compare')
    def compare(s:Scenario):
        try:
            return service.compare(app.state.repo,s)
        except ValueError as e: raise HTTPException(422,str(e)) from e
    @app.post('/api/report.pdf')
    def pdf(s:Scenario):
        from .report_pdf import render
        try: result=service.compare(app.state.repo,s)
        except ValueError as e: raise HTTPException(422,str(e)) from e
        return Response(render(result),media_type='application/pdf',headers={'Content-Disposition':'attachment; filename=MarketMirror.pdf','Cache-Control':'no-store'})
    @app.get('/problem')
    def problem_page():
        return FileResponse(ROOT/'frontend'/'problem.html')
    @app.post('/api/problem',status_code=201)
    def problem(s:Problem):
        from .notify import notify
        notify(app.state.repo,'problem',s.category+': '+s.message,email_body='A new problem report is available in the admin Alerts section.')
        return {'saved':True}
    @app.get('/status')
    def status():
        return HTMLResponse('<!doctype html><html lang="en"><title>System status</title><link rel="stylesheet" href="/static/style.css"><main class="content-shell"><a href="/">Compare</a><h1>System status</h1><p>This page shows data coverage and approved model information. It is not independent outage monitoring.</p>'+public_data.inventory(app.state.repo,app.state.repo.rows(read.model_rows()))+'</main></html>')
    @app.post('/api/feedback',status_code=201)
    def feedback(s:Feedback): app.state.repo.survey(s.answer); return {'saved':True}
    return app

app=create_app()
