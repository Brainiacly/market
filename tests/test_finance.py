# /tests/test_finance.py
import pytest
from marketmirror.loans import payment,strategy
from marketmirror.finance import simulate

def rows(years=2,home=300000,rent=1800,stock=.005,rate=5):
    return [dict(month=f'{2020+i//12:04}-{i%12+1:02}',home=home*(1.002**i),rent=rent*(1.002**i),rate=rate,cpi=100*(1.002**i),stock=stock) for i in range(years*12+1)]

def test_payment():
    assert payment(100000,0,120)==pytest.approx(833.333333)
    assert payment(300000,6,360)==pytest.approx(1798.651575)
    assert payment(0,6,360)==0
@pytest.mark.parametrize('kind,down,fee', [('conventional',.1,0),('fha',.05,.0175),('va',0,.0215),('va',.05,.015),('va',.1,.0125)])
def test_loan(kind,down,fee):
    l=strategy(kind).build(100000,100000*down,30)
    assert l.upfront_fee==pytest.approx(100000*(1-down)*fee)
    assert l.insurance(0,100000,1)==0
    assert l.insurance(100000,100000,361)==0
@pytest.mark.parametrize('kind', ['conventional','fha','va'])
@pytest.mark.parametrize('term',[15,30])
def test_simulation(kind,term):
    r=simulate(rows(),70000,kind,term)
    assert len(r['yearly'])==2
    assert r['final']['buy']==pytest.approx(r['final']['equity']+r['final']['buyer_investment'])
    assert r['final']['equity']==pytest.approx(r['final']['home']*.94-r['final']['loan'])
    assert r['final']['home_equity']==pytest.approx(r['final']['home']-r['final']['loan'])
    assert r['final']['selling_cost']==pytest.approx(r['final']['home']*.06)
    assert r['down_payment']==61000
@pytest.mark.parametrize('cash',[0,5000])
def test_insufficient_cash(cash):
    assert simulate(rows(),cash)["initial_shortfall"]>0
def test_invalid():
    with pytest.raises(ValueError):simulate(rows()[:1],20000)
    with pytest.raises(ValueError):simulate(rows(),50000,closing=1)
    with pytest.raises(ValueError):simulate(rows(),50000,price_override=-1)
def test_equal_spending():
    a=rows(1,home=120000,rent=1000,stock=0,rate=0)
    r=simulate(a,120000,closing=0,selling=0,tax=0,maintenance=0,insurance=0,renter_insurance=0)
    assert r['final']['buyer_investment']==12000 and r['final']['rent']==120000
    r=simulate(a,0,'va',15,closing=0,selling=0,tax=.12,maintenance=0,insurance=0,renter_insurance=0)
    assert r['final']['rent']>0 and r['final']['buyer_investment']==0


def test_monthly_spending_and_wealth_report():
    data=rows(1,home=120000,rent=1000,stock=0,rate=0)
    data[2]['label']='Estimated';data[5]['label']='Forecast'
    result=simulate(data,120000,closing=0,selling=0,tax=0,maintenance=0,insurance=0,renter_insurance=0)
    monthly=result['monthly'];assert len(monthly)==12
    assert monthly[-1]==result['final']
    assert monthly[0]['label']=='Calculated' and monthly[1]['label']=='Estimated' and monthly[4]['label']=='Forecast'
    for row in monthly:
        assert row['owner_cost']+row['owner_contribution']==pytest.approx(row['shared_spending'])
        assert row['rent_cost']+row['renter_contribution']==pytest.approx(row['shared_spending'])
        assert row['wealth_difference']==pytest.approx(row['buy']-row['rent'])
        assert row['expense_difference']==pytest.approx(row['owner_cost']-row['rent_cost'])


def test_custom_down_payment_and_equal_spending():
    r=simulate(rows(1,home=120000,rent=1000,stock=0,rate=0),60000,closing=0,selling=0,tax=0,maintenance=0,insurance=0,renter_insurance=0,down_payment_override=30000)
    assert r['down_payment']==30000
    assert r['monthly'][0]['owner_contribution']>0
    assert r['monthly'][0]['renter_contribution']==0
    assert r['monthly'][0]['owner_cost']+r['monthly'][0]['owner_contribution']==pytest.approx(r['monthly'][0]['rent_cost'])
    assert simulate(rows(1),80000,down_payment_override=90000)['initial_shortfall']>0

def test_shorter_stay_ends_both_paths():
    r=simulate(rows(2),80000,years_in_home=1)
    assert len(r['yearly'])==1 and len(r['monthly'])==12
    assert r['final']['home']>0


def test_partial_year_final_and_annual_rows():
    r=simulate(rows(2)[:19],80000)
    assert len(r['monthly'])==18 and len(r['yearly'])==2
    assert r['final']==r['monthly'][-1]==r['yearly'][-1]
    assert r['final']['month']=='2021-07'
    r=simulate(rows(1)[:2],80000)
    assert len(r['monthly'])==1 and r['final']==r['monthly'][0]
