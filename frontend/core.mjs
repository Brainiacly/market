// /frontend/core.mjs
export const currency = n => new Intl.NumberFormat('en-US', {
  style:'currency', currency:'USD', maximumFractionDigits:0
}).format(n);

export const numericFields = ['year','years_in_home','cash','down_payment_override','years','term','price_override','rent_override','rate_override','closing','selling','tax','maintenance','insurance','renter_insurance'];

export function scenario(entries) {
  return Object.fromEntries([...entries]
    .filter(([,value]) => value !== '')
    .map(([key,value]) => [key,numericFields.includes(key) ? Number(value) : value]));
}

export function csv(rows) {
  const fields = ['year','month','buy','rent','equity','home','loan','buyer_investment','owner_cost','rent_cost','owner_contribution','renter_contribution','shared_spending','expense_difference','wealth_difference','label','home_equity','selling_cost','buyer_opening','renter_opening','stock_return','buyer_gain','renter_gain','month_data_type'];
  return [fields.join(','), ...rows.map(row => fields.map(key => String(row[key] ?? '')).join(','))].join('\n');
}

export function plot(rows) {
  const values = rows.flatMap(row => [row.buy,row.rent]);
  const lo = Math.min(0,...values);
  const hi = Math.max(1,...values);
  const pos = (row,i,key) => `${36+i*(560/Math.max(1,rows.length-1))},${225-(row[key]-lo)/(hi-lo)*185}`;
  return {
    buy:rows.map((row,i) => pos(row,i,'buy')).join(' '),
    rent:rows.map((row,i) => pos(row,i,'rent')).join(' '),
    lo, hi
  };
}

export async function request(path,body,fetcher=fetch) {
  const options = body === undefined ? {} : {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)};
  const response = await fetcher(path,options);
  if (!response.ok) {
    const data = await response.json();
    throw new Error(typeof data.detail === 'string' ? data.detail : 'Please check the entered values.');
  }
  return response.json();
}

const monthNames = ['January','February','March','April','May','June','July','August','September','October','November','December'];
// Format ISO dates in visible text without applying browser timezone conversion.
export function displayDates(value) {
  return String(value ?? 'Not recorded').replace(/(?<![\w-])(\d{4})-(0[1-9]|1[0-2])(?:-(0[1-9]|[12]\d|3[01])(?:[T ]([01]\d|2[0-3]):([0-5]\d)(?::([0-5]\d)(?:\.\d+)?)?(Z|[+-]\d{2}:\d{2})?)?)?(?![\w-])/g,
    (_, year, month, day, hour, minute, second, zone) => {
      const date = monthNames[Number(month)-1] + (day ? ' '+Number(day)+',' : '') + ' '+year;
      if (!hour) return date;
      const h=Number(hour);
      return date+' at '+(h%12||12)+':'+minute+(second ? ':'+second : '')+(h<12?' AM':' PM')+(zone ? ' '+(zone==='Z'?'UTC':zone) : '');
    });
}
