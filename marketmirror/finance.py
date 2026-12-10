# /marketmirror/finance.py
from math import isfinite
from .loans import strategy,payment

def simulate(rows,cash,loan_type='conventional',term=30,closing=.03,selling=.06,tax=.012,maintenance=.01,insurance=1800,renter_insurance=240,price_override=None,rent_override=None,rate_override=None,down_payment_override=None,years_in_home=None):
    if len(rows)<2: raise ValueError('At least one month plus the starting observation is required')
    if any(not all(isfinite(r[k]) and r[k]>0 for k in ('home','rent','cpi')) or not isfinite(r['stock']) or r['stock']<=-1 for r in rows):raise ValueError('Invalid market observation: positive levels and fractional stock return above -1 required')
    start=rows[0]; price=price_override if price_override is not None else start['home']; rate=rate_override if rate_override is not None else start['rate']; rent=rent_override if rent_override is not None else start['rent']
    vals=[price,rate,rent,cash,closing,selling,tax,maintenance,insurance,renter_insurance]
    if not all(isfinite(v) and v>=0 for v in vals) or price<=0 or rent<=0 or closing>=1 or selling>=1: raise ValueError('Invalid financial assumption')
    closing_cost=price*closing
    minimum_down=price*strategy(loan_type).build(price,0,term).minimum_down
    available=max(0,cash-closing_cost)
    requested=min(available,price) if down_payment_override is None else down_payment_override
    if not isfinite(requested) or not 0<=requested<=price: raise ValueError('Invalid down payment')
    down=max(requested,minimum_down)
    initial_shortfall=max(0,down+closing_cost-cash)
    if years_in_home is not None and not 1<=years_in_home<=(len(rows)-1)//12: raise ValueError('Years in home must be within comparison period')
    if years_in_home is not None: rows=rows[:years_in_home*12+1]
    loan=strategy(loan_type).build(price,max(0,down),term)
    balance=loan.principal; monthly=payment(balance,rate,term*12); buyer=max(0,cash-closing_cost-down); renter=cash
    assessed=price; inflation_scale=1.; buy_spend=rent_spend=interest_total=0.; mi_active=True; yearly=[]; monthly_rows=[]; used_forecast=start.get('label')=='Forecast'; used_estimate=start.get('label')=='Estimated'
    for i,row in enumerate(rows[1:],1):
        if i>1 and (i-1)%12==0:
            cpi=rows[i-1]['cpi']/rows[i-13]['cpi']; assessed*=1+min(.02,cpi-1); inflation_scale*=cpi
            rent=(rent_override if rent_override is not None else start['rent'])*rows[i-1]['rent']/start['rent']
        interest=balance*rate/1200; paid=min(monthly,balance+interest); balance=max(0,balance+interest-paid)
        if loan_type=='conventional' and (balance<=price*.78 or i>=term*6): mi_active=False
        mi=loan.insurance(balance,price,i) if mi_active else 0
        own=paid+assessed*tax/12+(insurance+price*maintenance)*inflation_scale/12+mi
        rental=rent+renter_insurance*inflation_scale/12
        buy_spend+=own; rent_spend+=rental; interest_total+=interest
        shared_spending=max(own,rental)
        owner_contribution=max(0,rental-own); renter_contribution=max(0,own-rental)
        buyer_opening,renter_opening=buyer,renter
        buyer_gain=buyer_opening*row['stock'];renter_gain=renter_opening*row['stock']
        buyer=buyer_opening+buyer_gain+owner_contribution;renter=renter_opening+renter_gain+renter_contribution
        if not all(isfinite(v) for v in (buyer,renter,balance)):raise ValueError('Nonfinite financial result')
        used_forecast = used_forecast or row.get('label')=='Forecast'
        used_estimate = used_estimate or row.get('label')=='Estimated'
        home=price*row['home']/start['home']; equity=home*(1-selling)-balance
        snapshot=dict(buyer_opening=buyer_opening,renter_opening=renter_opening,stock_return=row['stock'],buyer_gain=buyer_gain,renter_gain=renter_gain,market_provenance=row.get('provenance',{}),month_data_type=row.get('label','Historical'),year=(i+11)//12,month=row['month'],buy=equity+buyer,rent=renter,equity=equity,home_equity=home-balance,selling_cost=home*selling,home=home,loan=balance,buyer_investment=buyer,owner_cost=own,rent_cost=rental,owner_contribution=owner_contribution,renter_contribution=renter_contribution,shared_spending=shared_spending,wealth_difference=equity+buyer-renter,expense_difference=own-rental,label='Forecast' if used_forecast else 'Estimated' if used_estimate else 'Calculated')
        monthly_rows.append(snapshot)
        if i%12==0 or i==len(rows)-1: yearly.append(snapshot.copy())
    return dict(initial_renter_investment=cash,initial_buyer_investment=max(0,cash-closing_cost-down),initial_shortfall=initial_shortfall,requested_down_payment=requested,years_in_home=years_in_home,underfunded=bool(initial_shortfall),monthly=monthly_rows,yearly=yearly,final=yearly[-1],closing_cost=closing_cost,down_payment=down,upfront_fee=loan.upfront_fee,mortgage_payment=monthly,buy_spend=buy_spend,rent_spend=rent_spend,interest=interest_total)
