// Only the home page controller is mounted. Use in-memory data and timers.
import {test} from 'node:test'
import assert from 'node:assert/strict'

const main={}, dialog={open:false,addEventListener(){}}
globalThis.document={querySelector:s=>s==='#main'?main:dialog,
  addEventListener(){},removeEventListener(){}}
const {app}=await import('../static/ui.js')
const {mountHome,renderHome,turnoverDetails}=await import('../static/home.js')
const asof='2026-12-23 10:00:00'
const session={lastSession:'2026-12-23',zone:'北京时间',label:'交易中',state:'open'}
const index={market:'INDEX',symbol:'sh000001',name:'上证指数',price:3456.78,asof,pct:1,change:12}
const pending={market:'CN',liveStatus:'loading',liveMessage:'正在联网获取行情',session,asof:'',
  up:null,down:null,flat:null,volume:null,amount:null,gainers:[],losers:[],distribution:[],
  sectors:[],concepts:null,indices:[],globalIndices:[]}
const ready={...pending,asof,liveStatus:'ready',up:1000,down:2050,flat:65,volume:1e9,amount:2e9,
  gainers:[{name:'领涨样本',symbol:'sh600000',price:21.5,pct:7}],losers:[]}
const response=data=>({ok:true,json:async()=>structuredClone(data)})
const flush=()=>new Promise(resolve=>setImmediate(resolve))

function fixture(t){
  app.version++
  app.route='home'
  app.market='CN'
  dialog.open=document.hidden=false
  main.innerHTML=''
  const queue=new Map(),intervals=new Set()
  t.mock.method(globalThis,'setTimeout',(fn,ms)=>{queue.set(fn,ms);return fn})
  t.mock.method(globalThis,'clearTimeout',fn=>queue.delete(fn))
  t.mock.method(globalThis,'setInterval',fn=>{intervals.add(fn);return fn})
  t.mock.method(globalThis,'clearInterval',fn=>intervals.delete(fn))
  const next=ms=>{
    assert.deepEqual([...queue.values()],[ms])
    const [fn]=queue.keys()
    queue.delete(fn)
    return fn()
  }
  const idle=()=>assert.equal(queue.size+intervals.size,0)
  return {queue,intervals,next,idle}
}

test('首次获取只显示已到达的联网指数、成交比较和板块，不显示空日期或虚假涨跌数',async t=>{
  fixture(t)
  const data={...pending,indices:[index],globalIndices:[index],
    comparison:{asof,date:'2026-12-23',prevDate:'2026-12-22',intraday:true,parts:[],
      prevAsOf:'2026-12-22 10:00:00',amount:1.23e9,volume:2e9,amountDelta:1.2e8},
    concepts:{rows:[{id:'301001',name:'概念样本',flow:1e9}],industryReport:null},
    sectors:[{name:'行业样本',flow:2e9}]}
  t.mock.method(globalThis,'fetch',async()=>response(data))
  await renderHome()
  for(const label of ['正在联网获取行情','上证指数','全球指数','3,456.78','12.30 亿元','放量 1.20 亿元','概念样本','行业样本']){
    assert.ok(main.innerHTML.includes(label),label)
  }
  assert.doesNotMatch(main.innerHTML,/行情日期|较早快照|涨跌分布|TOP 0|涨幅榜|跌幅榜|undefined|null/)
  dialog.open=true
  turnoverDetails()
  assert.match(dialog.innerHTML,/成交统计明细/)
  assert.doesNotMatch(dialog.innerHTML,/0 只当日|涨跌分布与排行榜/)
})

test('首次加载和重试每 2 秒查询一次，成功后恢复 10 秒，每个页面只保留一个计时器',async t=>{
  const c=fixture(t),calls=[]
  const data=[pending,{...pending,liveStatus:'retry',liveMessage:'上游超时，正在重试'},ready]
  t.mock.method(globalThis,'fetch',async path=>{
    calls.push(path)
    return response(data.shift())
  })
  const stop=mountHome()
  t.after(stop)
  await flush()
  assert.match(main.innerHTML,/正在联网获取行情/)
  assert.doesNotMatch(main.innerHTML,/全球指数|涨跌分布|行情日期|TOP 0|板块热力图/)
  await c.next(2000)
  assert.match(main.innerHTML,/正在重试/)
  assert.match(main.innerHTML,/立即刷新/)
  assert.doesNotMatch(main.innerHTML,/涨幅榜|跌幅榜/)
  await c.next(2000)
  assert.doesNotMatch(main.innerHTML,/正在重试/)
  assert.match(main.innerHTML,/涨跌分布[\s\S]*3,115 只[\s\S]*领涨样本/)
  assert.deepEqual(calls,Array(3).fill('/api/overview?market=CN'))
  assert.deepEqual([...c.queue.values()],[10000])
  assert.equal(c.intervals.size,1)
  stop()
  c.idle()
})

test('隐藏或弹窗时暂停，未结束请求不重叠，关闭页面时丢弃迟到响应',async t=>{
  const c=fixture(t)
  let calls=0,resolve
  t.mock.method(globalThis,'fetch',()=>++calls===1?response(pending):new Promise(fn=>{resolve=fn}))
  const stop=mountHome()
  t.after(stop)
  await flush()
  document.hidden=true
  await c.next(2000)
  document.hidden=false
  dialog.open=true
  await c.next(2000)
  assert.equal(calls,1)
  dialog.open=false
  const late=c.next(2000)
  assert.equal(calls,2)
  assert.equal(c.queue.size,0)
  stop()
  main.innerHTML='已离开'
  resolve(response(ready))
  await late
  c.idle()
  assert.equal(main.innerHTML,'已离开')
})

test('断线后退避重试，切换市场不会重绘旧行情，离线快照保持原有版面',async t=>{
  const c=fixture(t)
  let calls=0
  t.mock.method(globalThis,'fetch',()=>{
    if(++calls<=2)throw Error('offline')
    return response({...ready,liveStatus:undefined,asof:'2026-12-21 15:00:00',source:'历史快照'})
  })
  const stop=mountHome()
  t.after(stop)
  await flush()
  assert.match(main.innerHTML,/本地服务未连接/)
  await c.next(2000)
  await c.next(4000)
  assert.match(main.innerHTML,/较早快照/)
  assert.match(main.innerHTML,/涨跌分布/)
  app.market='HK'
  await c.next(10000)
  assert.equal(calls,3)
  stop()
  c.idle()
})
