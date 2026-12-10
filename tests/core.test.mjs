// /tests/core.test.mjs
import test from './select-test.mjs';import assert from 'node:assert/strict';import {currency,scenario,csv,plot,request,displayDates} from '../frontend/core.mjs';
test('currency and payload',()=>{assert.equal(currency(1234.5),'$1,235');assert.deepEqual(scenario([['cash','0'],['city','San Diego, CA'],['tax','']]),{cash:0,city:'San Diego, CA'});});
test('csv includes values and empty missing cells',()=>{const output=csv([{year:1,month:'2020-01',buy:20}]);assert.match(output,/1,2020-01,20,/);});
test('plot includes negative and single point',()=>{assert.equal(plot([{buy:-5,rent:5}]).lo,-5);assert.match(plot([{buy:1,rent:2},{buy:3,rent:4}]).buy,/596,/);});
test('api GET and POST',async()=>{const mock=async(path,opts)=>({ok:true,json:async()=>({path,opts})});assert.deepEqual((await request('/api/data',undefined,mock)).opts,{});assert.equal((await request('/api/compare',{x:1},mock)).opts.method,'POST');});
test('api errors',async()=>{for(const [detail,expected] of [['Missing','Missing'],[[], 'Please check']])await assert.rejects(()=>request('/x',{},async()=>({ok:false,json:async()=>({detail})})),new RegExp(expected));});

test('readable display dates preserve stored formats',()=>{assert.equal(displayDates('1975-10 to 2026-09'),'October 1975 to September 2026');assert.equal(displayDates('2026-12-04T05:52:37Z'),'December 4, 2026 at 5:52:37 AM UTC');assert.equal(displayDates('2026-12-04 20:48:21'),'December 4, 2026 at 8:48:21 PM');assert.equal(displayDates('2026-12-04T12:00+00:00'),'December 4, 2026 at 12:00 PM +00:00');assert.equal(displayDates('2026-12-04'),'December 4, 2026');assert.equal(displayDates(null),'Not recorded');assert.equal(displayDates('No data / abc-2020-01 / 2020-13'),'No data / abc-2020-01 / 2020-13');});
