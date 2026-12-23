// Offline tests. All time, visibility changes and HTTP responses are local fakes.
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {mergeQuote,pollQuotes,quoteInterval} from '../static/quote-poll.js'

const us={symbol:'usAAPL',market:'US'}, cn={symbol:'sh600000',market:'CN'}
const hk={symbol:'hk00700',market:'HK'}
const closed={symbol:'idxSPX',market:'INDEX',refreshMs:30000}

function clock(t) {
  let now=0, tick, visible
  globalThis.document={
    hidden:false,
    addEventListener(type,fn){ assert.equal(type,'visibilitychange'); visible=fn },
    removeEventListener(type,fn){ assert.equal(fn,visible); visible=null }
  }
  t.mock.method(Date,'now',()=>now)
  t.mock.method(globalThis,'setInterval',(fn,ms)=>{
    assert.equal(ms,1000)
    tick=fn
    return 123
  })
  t.mock.method(globalThis,'clearInterval',id=>{ assert.equal(id,123); tick=null })
  return {
    second(){ now+=1000; return tick() },
    visible(state){ document.hidden=!state; return visible() },
    cleared(){ assert.equal(tick,null); assert.equal(visible,null) }
  }
}

test('exchange clock covers pre/post/overnight and leaves unrelated markets unchanged',()=>{
  for(const phase of ['overnight','pre','regular','post']){
    assert.equal(quoteInterval({...us,session:{verified:true,state:'open',phase}}),1000)
  }
  assert.equal(quoteInterval({...us,refreshMs:30000}),30000)
  assert.equal(quoteInterval({...cn,session:{verified:true,state:'break'}}),30000)
  assert.equal(quoteInterval({...cn,market:'INDEX'}),2000)
  assert.equal(quoteInterval({market:'INDEX',symbol:'idxDJI'}),1000)
  assert.equal(quoteInterval({market:'USOPT',symbol:'USOPT_X'}),5000)
  assert.equal(quoteInterval(hk),5000)
})

test('mixed watchlist batches only due quotes and keeps ordinary providers at five seconds or slower',async t=>{
  const c=clock(t), calls=[]
  let second=0
  const api=async url=>{
    const {pathname,searchParams}=new URL(url,'http://local.invalid')
    assert.equal(pathname,'/api/quotes')
    calls.push({second,fast:searchParams.get('fast')==='1',list:searchParams.get('symbols').split(',')})
    return {}
  }
  const stop=pollQuotes({api,items:()=>[us,cn,hk,closed],receive:()=>{}})
  for(second=1;second<=30;second++)await c.second()
  const times=(q,ordinary=false)=>calls.filter(x=>(!ordinary||!x.fast)&&x.list.includes(q.symbol)).map(x=>x.second)
  assert.deepEqual(times(us),Array.from({length:30},(_,i)=>i+1))
  assert.deepEqual(times(cn),Array.from({length:15},(_,i)=>2*i+2))
  assert.deepEqual(times(closed),[30])
  assert.deepEqual(times(hk),[5,10,15,20,25,30])
  assert.deepEqual(times(us,true),times(hk))
  assert.deepEqual(times(cn,true),[6,12,18,24,30])
  assert.deepEqual(calls[1].list,[us.symbol,cn.symbol])
  stop()
  c.cleared()
})

test('pending calls do not overlap, hidden or covered pages pause, teardown discards late results',async t=>{
  const c=clock(t), paths=[]
  let resolve, paused=false, updates=0
  const api=path=>{ paths.push(path); return new Promise(done=>{resolve=done}) }
  const stop=pollQuotes({api,items:()=>[us],receive:()=>updates++,paused:()=>paused,fastOnly:()=>true})
  const pending=c.second()
  await c.second()
  await c.visible(false)
  resolve({})
  await pending
  assert.equal(updates,0)
  await c.second()
  assert.equal(paths.length,1)
  const resume=c.visible(true)
  resolve({})
  await resume
  assert.equal(updates,1)
  paused=true
  await c.second()
  assert.equal(paths.length,2)
  paused=false
  const late=c.second()
  stop()
  resolve({})
  await late
  assert.equal(updates,1)
  assert.equal(paths.length,3)
  assert.ok(paths.every(path=>path.startsWith('/api/quotes?fast=1&')))
  c.cleared()
})

test('a delayed response cannot rewind an index or a watchlist price',()=>{
  const fresh={...us,price:11,asof:'2026-12-21 10:01:02'}
  const old={...us,price:9,asof:'2026-12-21 10:01:01',refreshMs:30000}
  assert.equal(mergeQuote(fresh,old).price,11)
  assert.equal(mergeQuote(fresh,old).refreshMs,30000)
  assert.equal(mergeQuote(fresh,{...fresh,price:17}).price,11)
  assert.equal(mergeQuote(old,fresh),fresh)
  assert.equal(mergeQuote(fresh,undefined),fresh)
})

test('ticket prices update without touching typed limits, quantities or the five-second balance cadence',async t=>{
  const c=clock(t), elements={}, requests=[]
  const get=key=>elements[key]??={isConnected:true,querySelector:get,querySelectorAll:()=>[],setAttribute(){}}
  document.querySelector=get
  const dialog=get('#dialog')
  let close,pollBalance
  dialog.open=true
  dialog.addEventListener=(name,fn)=>{if(name==='close')close=fn}
  const form=get('#ticket')
  form.elements={side:{value:'buy'},type:{value:'limit'},qty:{value:'1'},
    budget:{value:'',setCustomValidity(){},setAttribute(){}},fundsSlider:{value:0,setAttribute(){},style:{setProperty(){}}},
    limitPrice:{value:'10.00',setCustomValidity(){}},protectionPrice:{value:'',setCustomValidity(){}}}
  const {app}=await import('../static/ui.js')
  const {openOrder}=await import('../static/trade.js')
  app.config.US={name:'美股',lot:1,maxLeverage:1,currency:'USD'}
  t.mock.method(globalThis,'setTimeout',(fn,ms)=>{assert.equal(ms,5000);pollBalance=fn})
  let tick=0
  t.mock.method(globalThis,'fetch',async path=>{
    requests.push(path)
    const state={wallets:{US:{available:100000}},positions:[],orders:[]}
    const quote={...us,price:10+tick,asof:'2026-12-21 10:00:0'+tick++}
    return {ok:true,json:async()=>path==='/api/state'?{state}:{[us.symbol]:quote}}
  })
  await openOrder(us)
  form.elements.limitPrice.value='24.75'
  form.elements.qty.value='76'
  form.oninput({})
  for(let i=0;i<5;i++)await c.second()
  assert.equal(requests.filter(x=>x==='/api/state').length,1)
  assert.equal(requests.filter(x=>x.includes('fast=1')).length,4)
  assert.match(get('#ticket-quote').innerHTML,/16\.00/)
  await pollBalance()
  assert.equal(requests.filter(x=>x==='/api/state').length,2)
  assert.equal(form.elements.limitPrice.value,'24.75')
  assert.equal(form.elements.qty.value,'76')
  close()
  c.cleared()
})
