// /frontend/ui.mjs
import {currency, scenario, csv, plot, request, displayDates} from './core.mjs';

const fields = {
  price_override:'Home price ($)', down_payment_override:'Down payment ($)', rate_override:'Interest rate (%)', rent_override:'Monthly rent ($)',
  closing:'Closing costs (%)', selling:'Selling costs (%)', tax:'Annual property tax (%)',
  maintenance:'Annual upkeep (%)', insurance:'Annual insurance ($)', renter_insurance:'Annual insurance ($)'
};

export async function initialize(env, api = request) {
  const {document, window, FormData, URL, Blob} = env;
  const $ = id => document.getElementById(id);
  const form = $('scenario');
  let result;
  let pinned;
  let comparisonOptions;
  let monthlyDates=false;
  let comparing=false;
  const storageKey = 'marketmirror.comparison.v3';
  const storage = () => env.window.sessionStorage;
  let saved = {};
  try { saved = JSON.parse(storage()?.getItem(storageKey) || '{}') || {}; } catch { saved = {}; }
  let currentView = 'Overview';
  function persist() {
    try { storage()?.setItem(storageKey, JSON.stringify({inputs:Object.fromEntries(new FormData(form)),result,view:currentView,monthlyDates})); } catch { /* storage unavailable */ }
  }

  function text(id, value) {
    $(id).textContent = displayDates(value);
  }
  function el(tag, value) {
    const node = document.createElement(tag);
    node.textContent = displayDates(value);
    return node;
  }
  for (const [name, label] of Object.entries(fields)) {
    const container = el('label', label);
    const input = document.createElement('input');
    Object.assign(input, {name, type:'number', min:'0', step:'any'});
    container.append(input);
    ($((name==='rent_override'||name==='renter_insurance')?'rentingDetails':'buyingDetails') || $('assumptions')).append(container);
  }
  for (const [name,value] of Object.entries(saved.inputs || {})) {
    if (form.elements[name]) form.elements[name].value = value;
  }
  form.addEventListener('input', persist);
  form.addEventListener('change', persist);
  const percentFields=['closing','selling','tax','maintenance'];
  const payload = () => {const values=scenario(new FormData(form));if(monthlyDates){const [year,month]=form.elements.year.value.split('-').map(Number);values.year=year;values.start_month=month;values.duration_months=Number(form.elements.years.value);values.years=Math.ceil(values.duration_months/12);}for(const key of percentFields)if(Object.hasOwn(values,key))values[key]/=100;return values;};

  const dateInfo=$('dateAvailability');
  function limitsForSelection(){
    const f=form.elements;
    return comparisonOptions?.[f.city.value]?.middle?.[String(f.term.value || '30')] || {};
  }
  function durationLabel(n){const y=Math.floor(n/12),m=n%12;return [y?`${y} ${y===1?'year':'years'}`:'',m?`${m} ${m===1?'month':'months'}`:''].filter(Boolean).join(', ');}
  function endDate(start,n){const [y,m]=start.split('-').map(Number),index=y*12+m-1+n;return `${Math.floor(index/12)}-${String(index%12+1).padStart(2,'0')}`;}
  function updateDateOptions(preferred,preferredDuration){
    if(!dateInfo || !comparisonOptions)return;
    const f=form.elements, limits=limitsForSelection(), years=Object.keys(limits);
    let old=String(preferred || f.year.value || (monthlyDates?'2016-01':'2016'));
    if(monthlyDates && /^\d{4}$/.test(old))old+='-01';
    const oldDuration=Number(preferredDuration || f.years.value)||(monthlyDates?12:1);
    f.year.replaceChildren();
    for(const y of years){const option=el('option',y);option.value=y;f.year.append(option);}
    const enabled=years.length>0;
    f.year.disabled=!enabled;f.years.disabled=!enabled;
    if($('defaults'))$('defaults').disabled=!enabled;
    if($('runComparison'))$('runComparison').disabled=!enabled || comparing;
    if(!enabled){const option=el('option','No supported date');option.value='';f.year.append(option);dateInfo.textContent='No continuous comparison period is available for this loan term. Check Model & data.';return;}
    const selected=years.includes(old)?old:years[0];
    f.year.value=selected; f.years.max=String(limits[selected]);
    if(f.years.tagName==='SELECT' || f.years.tag==='select'){f.years.replaceChildren();for(let n=1;n<=limits[selected];n++){const option=el('option',monthlyDates?durationLabel(n):String(n));option.value=String(n);f.years.append(option);}}
    f.years.value=String(Math.max(1,Math.min(oldDuration,limits[selected])));
    const changed=old!==selected || oldDuration!==Number(f.years.value);
    if(monthlyDates){const end=years.reduce((max,y)=>{const e=endDate(y,limits[y]);return e>max?e:max;},'');dateInfo.textContent=displayDates(`${changed?'Dates adjusted to available data. ':''}Earliest start: ${years[0]}. Latest possible end: ${end}. Selected end: ${endDate(selected,Number(f.years.value))}. Up to ${durationLabel(limits[selected])} from this start. Includes verified history, qualified estimates and published forecasts; gaps are not crossed.`);}
    else dateInfo.textContent=`${changed?'Dates adjusted to available data. ':''}Available January starts: ${years[0]}–${years.at(-1)}. For January ${selected}, compare up to ${limits[selected]} ${limits[selected]===1?'year':'years'}. Only continuous published data are used.`;
    persist();
  }
  if(dateInfo){
    for(const key of ['city','term','year'])form.elements[key]?.addEventListener('change',()=>updateDateOptions());
    form.elements.years.addEventListener('change',()=>updateDateOptions());
  }
  function validDates(){
    if(!dateInfo)return true;
    const f=form.elements, limit=limitsForSelection()[f.year.value], n=Number(f.years.value);
    return Number.isInteger(n) && n>=1 && n<=limit;
  }

  // Dedicated in-tab report view: no recalculation, no downloads, no lost inputs.
  const reportPage = $('backToComparison');
  function showPage(report, focus=false) {
    if (!reportPage) return;
    const open=Boolean(report && result);
    for (const id of ['compare','learn','data','feedbackPanel']) if ($(id)) $(id).hidden=open;
    const intro=document.querySelector?.('.comparison-intro'); if(intro) intro.hidden=open;
    $('results').hidden=!open;
    $('openReport').hidden=!result;
    if(focus){const target=$(open?'reportHeading':'runComparison');target?.focus?.();window.scrollTo?.(0,0);}
  }
  function navigateReport(open){
    if(open&&!result)return;
    if(window.location)window.location.hash=open?'results':'compare';
    showPage(open,true);
  }
  $('openReport')?.addEventListener('click',()=>navigateReport(true));
  reportPage?.addEventListener('click',()=>navigateReport(false));
  window.addEventListener?.('hashchange',()=>showPage(window.location.hash==='#results',true));
  const views = ['Overview','Graphs','Monthly','Annual','Costs','Download'];
  function selectView(name) {
    currentView = name;
    for (const view of views) {
      $('report'+view).hidden = view !== name;
      $('view'+view).setAttribute('aria-pressed', String(view === name));
    }
    persist();
  }
  for (const view of views) $('view'+view).addEventListener('click', () => selectView(view));

  function renderGraph(id, rows, description, legend) {
    const p = plot(rows);
    $(id).replaceChildren();
    $(id).innerHTML = `<svg viewBox="0 0 630 260" role="img" aria-label="${description}"><path d="M36 35V225H600" fill="none" stroke="#9ca3af"/><text x="40" y="25" fill="currentColor" font-size="12">${currency(p.hi)}</text><text x="40" y="245" fill="currentColor" font-size="12">${currency(p.lo)}</text><polyline points="${p.buy}" fill="none" stroke="#175ca7" stroke-width="4"/><polyline points="${p.rent}" fill="none" stroke="#137257" stroke-width="4" stroke-dasharray="9 5"/></svg>`;
    $(id).append(el('p', legend));
    $(id).append(el('p', `First month: ${rows[0].month} • Last month: ${rows.at(-1).month}`));
  }

  function renderPinned() {
    const target=$('sideComparison'); if(!target)return;
    target.replaceChildren();target.hidden=!pinned||!result;if(target.hidden)return;
    const t=el('table','');const header=el('tr','');for(const h of ['Scenario','First','Current']){const th=el('th',h);th.scope='col';header.append(th);}t.append(header);
    for(const [key,a,b] of [['Ending buy wealth',currency(pinned.final.buy),currency(result.final.buy)],['Ending rent wealth',currency(pinned.final.rent),currency(result.final.rent)],...Object.keys({...pinned.scenario,...result.scenario}).map(k=>[k,String(pinned.scenario[k]??'Default'),String(result.scenario[k]??'Default')])]){
      const tr=el('tr','');for(const v of [key,a,b])tr.append(el('td',v));if(a!==b)tr.style.fontWeight='bold';t.append(tr);
    }target.append(el('h3','Compare two scenarios'));target.append(t);
  }
  $('pinComparison')?.addEventListener('click',()=>{if(result){pinned=result;renderPinned();}});
  $('unpinComparison')?.addEventListener('click',()=>{pinned=undefined;renderPinned();});
  function render(r) {
    result = r;
    renderPinned();
    text('summary', r.summary);
    text('reportContext', `${r.scenario.city} • Starting ${r.comparison_start || 'January '+r.scenario.year} • ${r.comparison_months?durationLabel(r.comparison_months):r.scenario.years+' years'} • Starting cash ${currency(r.scenario.cash)} • ${r.scenario.loan.toUpperCase()} loan, ${r.scenario.term} years`);
    if(r.coverage_counts){const c=r.coverage_counts;const context=$('reportContext');context.textContent+=` • Market dates (including start): ${c.Historical} historical, ${c.Estimated} estimated, ${c.Forecast} forecast`; }
    text('notice', r.notice);
    const metrics = $('metrics');
    metrics.replaceChildren();
    for (const [label,value] of [['Buying: total ending wealth',r.final.buy],['Renting: ending portfolio',r.final.rent],['Buying: net sale equity',r.final.equity],['Buying: remaining mortgage debt',r.final.loan]]) {
      const article = el('article', label);
      article.append(el('strong', currency(value)));
      metrics.append(article);
    }
    renderGraph('chart', r.monthly, 'Monthly accumulated wealth for buying and renting; exact values in monthly table', 'Solid line: buying • dashed line: renting and investing. '+r.summary);
    renderGraph('expenseChart', r.monthly.map(row => ({month:row.month,buy:row.owner_cost,rent:row.rent_cost})), 'Monthly housing costs for buying and renting; exact values in monthly table', 'Solid line: ownership cost • dashed line: renting cost.');
    const count = (key, predicate) => r.monthly.filter(row => predicate(row[key])).length;
    const cheapBuy = count('expense_difference', v => v < 0), cheapRent = count('expense_difference', v => v > 0);
    const buyAhead = count('wealth_difference', v => v > 0), rentAhead = count('wealth_difference', v => v < 0);
    text('monthlySummary', `Housing cost: buying was lower in ${cheapBuy} months; renting was lower in ${cheapRent}; equal in ${r.monthly.length-cheapBuy-cheapRent}. Accumulated wealth: buying led in ${buyAhead} months; renting led in ${rentAhead}; tied in ${r.monthly.length-buyAhead-rentAhead}.`);
    text('costs', `Mortgage payment: ${currency(r.mortgage_payment)} per month | Closing costs: ${currency(r.closing_cost)} | Down payment: ${currency(r.down_payment)} | Total interest paid: ${currency(r.interest)} | Financed upfront loan fee: ${currency(r.upfront_fee)}`);
    const lead = (difference, positive, negative) => difference > 0 ? `${positive} by ${currency(difference)}` : difference < 0 ? `${negative} by ${currency(-difference)}` : 'Equal';
    function table(id, headings, rows) {
      const table = el('table', '');
      const head = el('tr', '');
      for (const value of headings) {
        const cell = el('th', value);
        cell.scope = 'col';
        head.append(cell);
      }
      table.append(head);
      for (const values of rows) {
        const tr = el('tr', '');
        for (const value of values) tr.append(el('td', value));
        table.append(tr);
      }
      $(id).replaceChildren(table);
    }
    const money = values => values.map(currency);
    if($('tierPrices')){const fmt=v=>v?`${currency(v.value)} (${v.classification})`:'Unavailable';table('tierPrices',['Market price level','Starting price','Ending price'],(r.market_price_levels||[]).map(t=>[t.label,fmt(t.start),fmt(t.end)]));}
    table('annual', ['Year / ending month','Buying wealth','Renting wealth','Wealth leader','Home equity before sale costs','Mortgage balance','Owner cost / mo','Renter cost / mo','Data type'], r.yearly.map(row => [`${row.year} / ${row.month}`, ...money([row.buy,row.rent]),lead(row.wealth_difference,'Buying','Renting'),...money([row.home_equity ?? row.home-row.loan,row.loan,row.owner_cost,row.rent_cost]),row.label]));
    table('monthly', ['Month ending','Owner cost','Renter cost','Lower housing cost','Shared spending','Buyer invests','Renter invests','Buying wealth','Renting wealth','Wealth leader','Data type (cumulative)','Opening renter portfolio','Stock return (%)','Renter gain/loss','Opening buyer portfolio','Buyer gain/loss','This month data','Input provenance'], r.monthly.map(row => [row.month,...money([row.owner_cost,row.rent_cost]),lead(row.expense_difference,'Renting','Buying'),...money([row.shared_spending,row.owner_contribution,row.renter_contribution,row.buy,row.rent]),lead(row.wealth_difference,'Buying','Renting'),row.label, ...money([row.renter_opening]), (row.stock_return*100).toFixed(4), ...money([row.renter_gain,row.buyer_opening,row.buyer_gain]), row.month_data_type, Object.entries(row.market_provenance || {}).map(([k,v])=>`${k}: ${v.classification}${v.method ? ' ('+v.method+')' : ''}`).join('; ')]));
    $('csv').disabled = false;
    $('monthlyCsv').disabled = false;
    $('print').disabled = false;
    $('results').hidden = false;
    $('resultsLink').hidden = false;
    selectView('Overview');
    showPage(window.location?.hash==='#results');
  }

  form.addEventListener('submit', async e => {
    e.preventDefault();
    if(comparing)return;
    if(!validDates()){text('status','Choose a supported starting month and comparison length.');return;}
    comparing=true;
    const run=$('runComparison');if(run){run.disabled=true;run.textContent='Calculating…';}
    if($('openReport'))$('openReport').hidden=true;
    result = undefined;
    persist();
    $('results').hidden = true;
    $('resultsLink').hidden = true;
    $('csv').disabled = true;
    $('monthlyCsv').disabled = true;
    $('print').disabled = true;
    text('status', 'Calculating…');
    try {
      render(await api('/api/compare', payload()));
      text('status', 'Comparison complete.');
      if(reportPage)navigateReport(true);
    } catch (err) {
      text('status', err.message+' Your inputs are still here.');
    } finally {comparing=false;if(run){run.disabled=!validDates();run.textContent='Run comparison';}}
  });
  $('defaults').addEventListener('click', async () => {
    try {
      const defaults = await api('/api/defaults', payload());
      for (const [key,value] of Object.entries({...defaults,price_override:defaults.home,rent_override:defaults.rent,rate_override:defaults.rate})) {
        if (form.elements[key]) form.elements[key].value = percentFields.includes(key)?value*100:value;
      }
      persist();
      text('status', 'Defaults loaded; values may be edited.');
    } catch (err) {
      text('status', err.message);
    }
  });
  $('reset').addEventListener('click', () => {
    for (const key of [...Object.keys(fields),'loan','term']) form.elements[key].value = '';
    updateDateOptions();persist();
  });
  function download(rows, filename) {
    const url = URL.createObjectURL(new Blob([csv(rows)], {type:'text/csv'}));
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = filename;
    anchor.click();
    URL.revokeObjectURL(url);
  }
  $('csv').addEventListener('click', () => download(result.yearly, 'market-mirror.csv'));
  $('monthlyCsv').addEventListener('click', () => download(result.monthly, 'market-mirror-monthly.csv'));
  $('print').addEventListener('click', async () => {
    if (!result) return;
    try {
      const response = await fetch('/api/report.pdf',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(result.scenario)});
      if(!response.ok)throw Error('PDF generation failed');
      const url=URL.createObjectURL(await response.blob());const a=document.createElement('a');a.href=url;a.download='MarketMirror.pdf';a.click();URL.revokeObjectURL(url);
    } catch(err){text('status',err.message);if(reportPage)text('reportStatus',err.message);}
  });
  $('feedback').addEventListener('submit', async e => {
    e.preventDefault();
    try {
      await api('/api/feedback', Object.fromEntries(new FormData(e.target)));
      text('feedbackStatus', 'Thank you for your feedback.');
    } catch (err) {
      text('feedbackStatus', err.message);
    }
  });
  const clear = $('clearComparison');
  if (clear) clear.addEventListener('click', () => {
    try { storage()?.removeItem(storageKey); } catch { /* storage unavailable */ }
    result = undefined; pinned=undefined;renderPinned();
    if(reportPage)navigateReport(false);
    form.reset();
    for (const key of Object.keys(fields)) form.elements[key].value = '';
    $('results').hidden = true; $('resultsLink').hidden = true;
    for (const id of ['csv','monthlyCsv','print']) $(id).disabled = true;
    updateDateOptions(monthlyDates?'2016-01':'2016',monthlyDates?60:5);
    text('status','Comparison cleared. Enter a new scenario.');
  });
  if (saved.result) {
    try { render(saved.result); selectView(views.includes(saved.view) ? saved.view : 'Overview'); text('status','Previous comparison restored. Run again to refresh market data.'); }
    catch { result = undefined; $('results').hidden = true; $('resultsLink').hidden = true; persist(); }
  }
  // Refresh date choices on returning to the tab after administrative preparation.
  let refreshingDates=false;
  window.addEventListener?.('focus', async()=>{
    if(!dateInfo || !comparisonOptions || comparing || refreshingDates)return;
    refreshingDates=true;
    try{
      const data=await api('/api/data');
      if(data.comparison_month_options && !comparing){monthlyDates=true;comparisonOptions=data.comparison_month_options;updateDateOptions();}
    }catch{ /* keep the last loaded choices; the server still checks every request */ }
    finally{refreshingDates=false;}
  });
  try {
    const data = await api('/api/data');
    monthlyDates=Boolean(data.comparison_month_options);
    comparisonOptions=monthlyDates?data.comparison_month_options:data.comparison_options;
    const savedDuration=saved.inputs?.years;
    updateDateOptions(saved.inputs?.year || (monthlyDates?'2016-01':'2016'),monthlyDates?(savedDuration?(saved.monthlyDates?Number(savedDuration):Number(savedDuration)*12):60):savedDuration);
    if(dateInfo && !comparisonOptions)dateInfo.textContent='Date availability is unavailable. Refresh after updating the server.';
    text('coverage', Object.entries(data.coverage).filter(([city]) => !city.startsWith('Los Angeles')).map(([city,months]) => `${city}: ${months.length?months[0]+' to '+months.at(-1):'No complete data yet'}`).join(' | '));
    $('sources').replaceChildren();
    const names = {home:'Home values — Zillow',home_lower:'Lower-tier home values — Zillow',home_upper:'Upper-tier home values — Zillow',rent:'Rental prices — Zillow',rate30:'30-year mortgage rate — Freddie Mac / FRED',rate15:'15-year mortgage rate — Freddie Mac / FRED',cpi:'Consumer Price Index — BLS / FRED',stock:'Stock returns — Robert Shiller',fhfa:'House Price Index — FHFA / FRED',gas:'Gasoline prices — EIA / FRED',dollar:'Broad U.S. dollar index — Federal Reserve',treasury10:'10-year Treasury yield — Federal Reserve',rent_cpi:'U.S. rent CPI — BLS / FRED'};
    for (const source of data.sources) {
      const item=el('article', '');
      item.append(el('h3', names[source.key] ?? source.key));
      item.append(el('p', `Data retrieved: ${source.retrieved_at}`));
      const view=el('a','View collected values');view.href='/data/view?source='+encodeURIComponent(source.key);view.className='viewer-link';item.append(view); const link=el('a', 'Original provider');link.href=source.url;link.target='_blank';link.rel='noopener';item.append(el('span',' · '));item.append(link);
      $('sources').append(item);
    }
    if (!result) text('status', Object.entries(data.coverage).some(([city,months])=>!city.startsWith('Los Angeles') && months.length) ? 'Ready to check a scenario.' : 'No complete prepared comparison data yet. Automatic downloads are running or need review; refresh this page to check again.');
  } catch (err) {
    if(dateInfo)dateInfo.textContent='Could not load supported dates. Refresh the page to retry.';
    if (!result) text('status', 'Market data is unavailable. '+err.message);
  }
}
