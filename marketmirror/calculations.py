# /marketmirror/calculations.py
"""Human-readable description of the implemented calculations; no alternate simulator."""
FORMULAS=(
('Observed price change','g = current value / previous value - 1','Monthly observed home, rent, CPI or price-index change; missing observations are not treated as zero.'),
('Stock total return','r = (current price + annual dividend / 12) / previous price - 1','Shiller monthly average price and dividend data; approximate reinvestment.'),
('Historical short-gap interpolation','v(j) = left + j × (right - left) / (n + 1)','A separately qualified statistical fallback for small internal gaps. j runs from 1 to n.'),
('Historical LSTM short-gap estimate','estimate = reference + network output × max(|reference|, 1) / 100','For local-relative internal-gap models, the reference is interpolation. Network outputs learn percentage deviations from the reference. Other trained transforms use their recorded mean and scale.'),
('Earlier proxy reconstruction','previous value = known value × exp(-predicted log change)','The LSTM or statistical proxy method estimates monthly log growth from verified proxy history, then works backward from the earliest verified target value. Up to 60 months if qualified.'),
('LSTM forecast','z = (x - training mean) / training scale; predicted change = output × scale + mean','The network receives normalized monthly changes plus observation masks. Selected outputs are recursively fed into the next window. Optional indicator values are not invented; unavailable inputs are masked.'),
('LSTM memory gates','f = sigmoid(Wf·[h,x] + bf); i = sigmoid(Wi·[h,x] + bi); u = tanh(Wu·[h,x] + bu); o = sigmoid(Wo·[h,x] + bo); c = f·c_prev + i·u; h = o·tanh(c)','Standard PyTorch LSTM equations. The products in the cell update are elementwise. A linear head maps the final hidden state (or optional projected activation) to the five predicted monthly changes.'),
('Forecast level','level(t) = level(t-1) × (1 + predicted change)','For home and rent series. Stock output is already a fractional monthly return.'),
('Statistical drift','g = exp(mean(log(1 + observed growth))) - 1','Training-only geometric monthly growth for housing/rent. Stock baseline uses arithmetic mean of training returns. Independently qualified fallback only.'),
('Future CPI / mortgage assumptions','CPI = last CPI × (1 + annual CPI growth)^(months/12); rate = last verified rate','CPI annual growth is calculated over the most recent complete ten-year interval. Mortgage rate is held constant for future assumptions, not predicted by the LSTM.'),
('Closing and down payment','closing = price × closing rate; down = max(requested down, minimum down)','Default requested down payment is available starting cash after closing costs, capped at price. Any starting funding shortfall is reported.'),
('Loan and monthly payment','L = price - down + financed fee; M = L × i / (1 - (1 + i)^(-N))','i = annual percentage rate / 1200; N = term × 12. For zero interest M = L/N. FHA/VA fee assumptions are simplified.'),
('Mortgage balance','interest = balance × i; payment = min(M, balance + interest); next balance = balance + interest - payment','Fixed rate is selected at origination; monthly interest and principal reduce the loan until paid off.'),
('Mortgage insurance and funding fees','monthly MI = outstanding balance × annual MI rate / 12; financed fee = base loan × applicable fee rate','Prototype schedules: conventional 0.5% annual MI for down payments below 20%; FHA upfront 1.75% and modeled annual MI; VA modeled funding fee 1.25%, 1.5% or 2.15% based on down payment. Actual fees and eligibility vary.'),
('Monthly ownership costs','owner = payment + assessed value × tax rate / 12 + (insurance + purchase price × upkeep rate) × inflation scale / 12 + mortgage insurance','Assessed value changes annually with CPI, capped at 2% upward. Insurance and upkeep follow the annual CPI ratio.'),
('Monthly rental costs','renter = starting rent × current annual review rent index / starting rent index + renters insurance × inflation scale / 12','Rent changes at annual review; the first comparison year uses the starting rental value.'),
('Equal-spending rule','owner deposit = max(renter cost - owner cost, 0); renter deposit = max(owner cost - renter cost, 0)','Both paths allocate the higher monthly housing cost; the lower-cost path invests the difference.'),
('Portfolio growth','ending portfolio = opening portfolio × (1 + stock return) + monthly deposit','Monthly growth applies to the opening balance before the new contribution. Buyer starts with leftover cash after closing and down payment; renter starts with full cash.'),
('Home value and net sale equity','home = purchase price × current home index / starting home index; net equity = home × (1 - selling rate) - outstanding loan','The home-price series scales the purchase price. Selling costs reduce the amount realized.'),
('Ending wealth','buy = net sale equity + buyer portfolio; rent = renter portfolio; difference = buy - rent','The report compares wealth under the same assumptions. It does not determine mortgage eligibility or advise an investment.'),
('Forecast coverage ceiling','months = min(180, floor(verified continuous months × 15/12))','The operational period is further limited by independent qualification and the required common data. A mathematical ceiling is not evidence of accuracy.'),
)

def html():
    from html import escape
    return '<div class="table-scroll"><table class="formula-table"><thead><tr><th>Calculation</th><th>Formula</th><th>Meaning</th></tr></thead><tbody>'+''.join(f'<tr><th scope="row">{escape(name)}</th><td><code>{escape(eq)}</code></td><td>{escape(detail)}</td></tr>' for name,eq,detail in FORMULAS)+'</tbody></table></div>'
