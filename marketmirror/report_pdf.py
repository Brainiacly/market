# /marketmirror/report_pdf.py
"""Generate a fresh PDF without persisting the PDF or providing a saved URL."""
from io import BytesIO
from xml.sax.saxutils import escape
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter

def render(result):
    buffer=BytesIO(); styles=getSampleStyleSheet(); story=[]
    def para(s,style='BodyText'):story.append(Paragraph(escape(str(s)),styles[style]))
    def money(v):return f'${v:,.2f}'
    para('Market Mirror | Comparison report','Title');para(result['summary']);para(result['notice']);para('Inputs and assumptions','Heading2')
    if result.get('comparison_start'):para(f"Period: {result['comparison_start']} to {result['data_through']} ({result['comparison_months']} months)")
    for k,v in result['scenario'].items():
        if k in ('year','start_month','years','duration_months') and result.get('comparison_start'):continue
        if v is not None:para(f'{k.replace("_"," ")}: {v}')
    para('Ending financial position','Heading2');para('Buying: '+money(result['final']['buy']));para('Renting: '+money(result['final']['rent']));para('Starting funding shortage: '+money(result['initial_shortfall']))
    para('Home prices in this area','Heading2');para('Market reference prices, separate from any user-entered home price. Missing values are unavailable.')
    def price(v):return money(v['value'])+' ('+v['classification']+')' if v else 'Unavailable'
    for t in result.get('market_price_levels',[]):para(t['label']+': start '+price(t['start'])+'; end '+price(t['end']))
    para('Annual and final partial-year results','Heading2');data=[['Month','Buying','Renting','Classification']]+[[r['month'],money(r['buy']),money(r['rent']),r['label']] for r in result['yearly']];table=Table(data,repeatRows=1);table.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),colors.lightgrey),('GRID',(0,0),(-1,-1),.3,colors.grey),('VALIGN',(0,0),(-1,-1),'TOP')]));story.append(table)
    para('Data and model','Heading2');para('Model version: '+str(result.get('model_version') or 'Not used'));para('Comparison through: '+result['data_through'])
    for source in result['sources']:para(f"{source['key']}: {source['url']} | retrieved {source['retrieved_at']}")
    for k,v in result['defaults'].items():
        if k!='expense_provenance':para(f'Default {k}: {v}')
    for k,v in result['defaults'].get('expense_provenance',{}).items():para(f'{k}: {v["label"]}; {v.get("source") or "User input"}; year {v.get("year")}')
    ranges=result.get('forecast_ranges',[])
    if ranges:
        para('Underlying market forecast ranges (illustrative)','Heading2')
        para('These ranges describe market series, not a confidence interval for your final wealth.')
        for r in ranges:
            if r['month'].endswith('-01') or r['month']==result['data_through']:para(f'{r["month"]} {r["series"]}: {r["low"]:.4g} to {r["high"]:.4g} ({r["method"]}; data through {r["as_of"]})')
    from .calculations import FORMULAS
    para('Calculation guide','Heading2')
    for name,formula,meaning in FORMULAS:
        para(name,'Heading3');para(formula);para(meaning)
    def watermark(canvas,doc):
        canvas.saveState();canvas.setFillColor(colors.HexColor('#dddddd'));canvas.setFont('Helvetica-Bold',30);canvas.translate(306,396);canvas.rotate(40);canvas.drawCentredString(0,0,'ESTIMATES, NOT ADVICE');canvas.restoreState();canvas.setFont('Helvetica',9);canvas.drawRightString(560,30,f'Page {doc.page}')
    SimpleDocTemplate(buffer,pagesize=letter).build(story,onFirstPage=watermark,onLaterPages=watermark)
    return buffer.getvalue()
