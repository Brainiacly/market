# /marketmirror/providers.py
from io import BytesIO
from dataclasses import dataclass
from datetime import datetime,timezone
import hashlib, re, math
from urllib.parse import urljoin, urlparse
import pandas as pd
import requests
from .indicators import INDICATORS

ZILLOW='https://files.zillowstatic.com/research/public_csvs/'
CITIES=('San Diego, CA',)
@dataclass(frozen=True)
class Adapter:
    key:str
    url:str
    def download(self):
        response=requests.get(self.url,timeout=(10,90),headers={'User-Agent':'MarketMirror educational capstone/1.0'})
        response.raise_for_status(); return response.content
    def record(self,raw):
        return dict(key=self.key,url=self.url,retrieved_at=datetime.now(timezone.utc).replace(tzinfo=None),sha256=hashlib.sha256(raw).hexdigest())
    def row(self,region,month,value): return dict(source=self.key,region=region,month=month,value=float(value))
class ZillowAdapter(Adapter):
    def parse(self,raw):
        df=pd.read_csv(BytesIO(raw)); out=[]
        if 'RegionName' not in df.columns:raise ValueError('Zillow CSV missing RegionName column (unexpected file format)')
        selected=df[df.RegionName.isin(CITIES)]
        if selected.empty:raise ValueError('Zillow CSV missing configured metro: '+', '.join(CITIES))
        if not any(re.fullmatch(r'\d{4}-\d{2}-\d{2}',str(col)) for col in df.columns):raise ValueError('Zillow CSV has no monthly date columns')
        for _,row in selected.iterrows():
            for col in df.columns:
                if re.fullmatch(r'\d{4}-\d{2}-\d{2}',col) and pd.notna(row[col]): out.append(self.row(row.RegionName,col[:7],row[col]))
        return out
class FredAdapter(Adapter):
    def parse(self,raw):
        df=pd.read_csv(BytesIO(raw)); dates=pd.to_datetime(df.iloc[:,0],errors='raise'); values=pd.to_numeric(df.iloc[:,1],errors='coerce')
        series=values.groupby(dates.dt.strftime('%Y-%m')).mean().dropna()
        return [self.row('US',m,v) for m,v in series.items()]
class GasAdapter(FredAdapter):
    def parse(self,raw):
        # FRED is the live mirror of EIA. Older Market Mirror archives used the EIA XLS.
        if raw.startswith(b'\xd0\xcf\x11\xe0') or raw.startswith(b'PK'):
            book=pd.ExcelFile(BytesIO(raw));frame=pd.read_excel(book,sheet_name='Data 1',header=2)
            candidates=[c for c in frame.columns[1:] if 'U.S.' in str(c) and 'Regular' in str(c) and 'All Formulations' in str(c)]
            if len(candidates)!=1:raise ValueError('Archived gasoline workbook does not identify exactly one national regular all-formulations series')
            d=pd.to_datetime(frame.iloc[:,0],errors='coerce');v=pd.to_numeric(frame[candidates[0]],errors='coerce')
            return [self.row('US',m,x) for m,x in v.groupby(d.dt.strftime('%Y-%m')).mean().dropna().items()]
        return super().parse(raw)
class FhfaAdapter(FredAdapter):
    def parse(self,raw):
        df=pd.read_csv(BytesIO(raw)); dates=pd.to_datetime(df.iloc[:,0],errors='raise'); values=pd.to_numeric(df.iloc[:,1],errors='coerce')
        out=[]
        for date,value in zip(dates,values):
            if pd.notna(value):
                for i in range(3):out.append(self.row('San Diego, CA',str(pd.Period(date,'M')+i),value))
        return out

class ShillerAdapter(Adapter):
    def download(self):
        # The supplied LSTM discovers the current workbook at the author's official site.
        if self.url != 'https://shillerdata.com/': return super().download()
        page=requests.get(self.url,timeout=(10,90));page.raise_for_status()
        links=[urljoin(page.url,x.replace('&amp;','&')) for x in re.findall(r'href=[\'"]([^\'"]+)[\'"]',page.text,re.I)]
        url=next((x for x in links if 'ie_data' in x.lower() and ('.xls' in x.lower() or 'download' in x.lower()) and urlparse(x).scheme=='https'),None)
        if url is None:
            url=next((x for x in links if urlparse(x).scheme=='https' and urlparse(x).hostname=='img1.wsimg.com' and '.xls' in x.lower()),None)
        if url is None: raise ValueError('Official Shiller workbook link not found')
        response=requests.get(url,timeout=(10,90));response.raise_for_status()
        object.__setattr__(self,'url',url)
        return response.content
    def parse(self,raw):
        df=pd.read_excel(BytesIO(raw),sheet_name='Data',skiprows=7,header=None,usecols=[0,1,2]); out=[]; previous=None
        for date,price,div in df.itertuples(index=False,name=None):
            try:
                d=float(date); p=float(price); dividend=float(div); year=int(d); month=round((d-year)*100)
                if not 1800<=year<=2100 or not 1<=month<=12 or not math.isfinite(p+dividend) or p<=0 or dividend<0: continue
            except (TypeError,ValueError,OverflowError): continue
            period=f'{year:04}-{month:02}'
            if previous and pd.Period(period,'M')-pd.Period(previous[0],'M')==pd.offsets.MonthEnd(1): out.append(self.row('US',period,(p+dividend/12)/previous[1]-1))
            previous=(period,p)
        return out

def adapters():
    return [ZillowAdapter('home',ZILLOW+'zhvi/Metro_zhvi_uc_sfrcondo_tier_0.33_0.67_sm_sa_month.csv'),ZillowAdapter('home_lower',ZILLOW+'zhvi/Metro_zhvi_uc_sfrcondo_tier_0.0_0.33_sm_sa_month.csv'),ZillowAdapter('home_upper',ZILLOW+'zhvi/Metro_zhvi_uc_sfrcondo_tier_0.67_1.0_sm_sa_month.csv'),ZillowAdapter('rent',ZILLOW+'zori/Metro_zori_uc_sfrcondomfr_sm_month.csv'),*[FredAdapter(key,'https://fred.stlouisfed.org/graph/fredgraph.csv?id='+series) for key,series in [('rate30','MORTGAGE30US'),('rate15','MORTGAGE15US'),('cpi','CPIAUCNS'),('rent_cpi','CUSR0000SEHA'),*((key, spec[1]) for key,spec in INDICATORS.items() if key!='gas')]],GasAdapter('gas','https://fred.stlouisfed.org/graph/fredgraph.csv?id=GASREGW'),ShillerAdapter('stock','https://shillerdata.com/'),FhfaAdapter('fhfa','https://fred.stlouisfed.org/graph/fredgraph.csv?id=ATNHPIUS41740Q')]

def validate(rows,key,allow_gaps=False):
    if not rows: raise ValueError('Empty provider dataset')
    seen=set()
    for r in rows:
        ident=(r['region'],r['month']); value=r['value']; pd.Period(r['month'],'M')
        if r['source']!=key or ident in seen or not math.isfinite(value) or (value<=-1 if key=='stock' else value<=0): raise ValueError('Invalid or duplicate observation')
        seen.add(ident)
    for region in {r['region'] for r in rows}:
        months=sorted(r['month'] for r in rows if r['region']==region)
        if not allow_gaps and key!='cpi' and len(months)!=len(pd.period_range(months[0],months[-1],freq='M')): raise ValueError('Provider has missing internal months')
