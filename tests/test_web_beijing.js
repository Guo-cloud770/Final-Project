// Offline UI fixtures. No requests to a local server or quote provider.
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {isUS,stampOf} from '../static/clock.js'

const dialog={open:true,querySelector:()=>({isConnected:true}),addEventListener(){}}
const main={}
globalThis.document={querySelector:q=>q==='#dialog'?dialog:main}
const {app,statusText}=await import('../static/ui.js')
const {activity,showCalendar,showTurnover,calendarStrip}=await import('../static/schedule.js')
const {renderHome,pollIndices}=await import('../static/home.js')
app.market='US'
app.config.US={name:'美股'}
const date='2026-12-21'
const asof=date+' 16:00:00', beijingAsOf='2026-12-22 05:00:00'
const session={zone:'美东时间',state:'closed',label:'收盘',local:asof,lastSession:date}
const beijingSession={...session,zone:'北京时间',local:beijingAsOf,nextOpen:'2026-12-22 22:30',date}
const sample={market:'US',session,beijingSession,asof,beijingAsOf,source:'演示 · 美东时间'}
function source(data) {
  globalThis.fetch=async()=>({ok:true,json:async()=>data})
}

test('美国报价按行情日期切换时区，旧提醒过滤歧义，其他市场保留原时间',()=>{
  assert.equal(stampOf({symbol:'usAAPL',asof}),beijingAsOf)
  assert.equal(stampOf({symbol:'idxDJI',asof:'2026-06-17 16:00:00'}),'2026-06-18 04:00:00')
  assert.equal(stampOf({symbol:'USFUT_MBT',asof:'2026-11-01 01:05:00'}),'')
  assert.equal(stampOf({symbol:'USFUT_MBT',asof:'2026-11-01 01:05:00',beijingAsOf:'2026-11-01 14:05:00'}),'2026-11-01 14:05:00')
  assert.equal(stampOf({symbol:'USOPT_AAPL',asof:'2026-03-08 02:05:00'}),'')
  assert.equal(stampOf({symbol:'hk00700',asof}),asof)
  assert.equal(isUS({market:'INDEX',symbol:'idxSPX'}),true)
  assert.equal(isUS({market:'INDEX',symbol:'idxN225'}),false)
  for (const html of [statusText(sample),activity(sample,true),activity(sample)]) {
    assert.match(html,/北京时间 2026-12-22 05:00:00/)
    assert.doesNotMatch(html,/美东|16:00:00/)
  }
})

test('美股大盘和成交对比沿用交易日，报价、指数、异动和板块用北京时间',async()=>{
  const index={...sample,market:'INDEX',symbol:'idxSPX',name:'标普500'}
  const comparison={date,prevDate:'2026-12-18',parts:[],asof,beijingAsOf,sampleCount:3,
    prevAsOf:'2026-12-18 16:00:00',beijingPrevAsOf:'2026-12-19 05:00:00'}
  const data={...sample,comparison,indices:[index],globalIndices:[index],gainers:[],losers:[],
    sectors:[{name:'样本',pct:1}],sectorAsOf:asof,sectorBeijingAsOf:beijingAsOf,
    moves:{asof:beijingAsOf,zone:'北京时间',items:[{label:'异动',time:'12-22 04:58'}]}}
  source(data)
  await renderHome()
  assert.match(main.innerHTML,/12-22 05:00/)
  assert.match(main.innerHTML,/12-22 04:58/)
  assert.match(main.innerHTML,/交易日 12-21 较 12-18/)
  assert.doesNotMatch(main.innerHTML,/美东|16:00:00/)
  showTurnover(data)
  assert.match(dialog.innerHTML,/2026-12-22 05:00:00 和 2026-12-19 05:00:00/)
  assert.equal(data.asof,asof)
  assert.equal(data.comparison.asof,asof)
})

test('日历按所属交易日高亮，同时显示北京时间的跨日开收盘安排',async()=>{
  source({session,beijingSession,days:[{date,state:'open',label:'正常交易',hours:'09:30–16:00',beijingHours:'22:30–次日05:00'}]})
  await showCalendar('US')
  assert.match(dialog.innerHTML,/cal-today/)
  assert.match(dialog.innerHTML,/22:30–次日05:00/)
  assert.doesNotMatch(dialog.innerHTML,/美东|09:30–16:00/)
  const now={...beijingSession,state:'open',local:'2026-12-21 22:35',close:beijingAsOf}
  assert.match(calendarStrip('US',now),/收盘 12-22 周二 05:00/)
})

test('首页快速更新仅查询指数，较慢总览保留较新的指数价和原有走势采样',async t=>{
  let visible
  document.addEventListener=(name,fn)=>{visible=fn}
  document.removeEventListener=()=>{}
  const grid={},globals={}
  main.querySelector=q=>q==='.index-grid'?grid:globals
  dialog.open=false
  t.after(()=>{dialog.open=true})
  const index={...sample,market:'INDEX',symbol:'idxSPX',name:'标普500',price:100,spark:[90,100]}
  const data={...sample,indices:[index],globalIndices:[index],gainers:[],losers:[],sectors:[]}
  const requests=[]
  globalThis.fetch=async path=>{
    requests.push(path)
    return {ok:true,json:async()=>path.includes('overview')?structuredClone(data):
      {idxSPX:{...index,spark:undefined,price:123,asof:date+' 16:00:01',beijingAsOf:'2026-12-22 05:00:01'}}}
  }
  app.version++
  await renderHome()
  const stop=pollIndices()
  t.after(stop)
  await visible()
  assert.deepEqual(requests,['/api/overview?market=US','/api/quotes?fast=1&symbols=idxSPX'])
  assert.match(grid.innerHTML,/123\.00/)
  assert.match(grid.innerHTML,/<svg class="spark"/)
  assert.match(globals.outerHTML,/123\.00.*北京时间 2026-12-22 05:00:01/)
  await renderHome(true)
  assert.match(main.innerHTML,/123\.00/)
})
