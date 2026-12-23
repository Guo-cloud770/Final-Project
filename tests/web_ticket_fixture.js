// Exercise the real ticket event handlers with scripted local quotes and no HTTP.
import assert from 'node:assert/strict'
const noop=()=>{}
let elements={},visible,close
const get=selector=>elements[selector]??={
  isConnected:true,querySelector:get,querySelectorAll:()=>[],setAttribute:noop,classList:{add:noop,remove:noop},
  addEventListener(name,fn){if(name==='close')close=fn}
}
globalThis.document={
  querySelector:get,addEventListener(name,fn){if(name==='visibilitychange')visible=fn},
  removeEventListener:noop
}
const {app,main,dialog}=await import('../static/ui.js')
const {openOrder,renderTrade}=await import('../static/trade.js')
Object.assign(app,{user:{guest:true},go:noop})

function input(value){
  return {get value(){return String(value)},set value(v){value=v},setAttribute:noop,
    focus:noop,setCustomValidity(msg){this.error=msg},style:{setProperty:noop}}
}

function schedule(slipBps,protectBps,feeBps=0,sellBps=0,minCents=0,unitCents=0) {
  return {slipBps,protectBps,feeBps,sellBps,minCents,unitCents}
}
const costs={
  CN:schedule(1,100,3,5,500),US:schedule(1,100,1,0,50),HK:schedule(2,100,8,0,300),
  CNOPT:schedule(5,300,0,0,0,200),CNFUT:schedule(1,100,0,0,0,300),
  USOPT:schedule(5,300,0,0,0,65),USFUT:schedule(1,100,0,0,0,150)
}

async function ticket(t,symbol,{side='buy',position,orders=[],market='USFUT',lot=1,wallet={},onPost,
    currency='USD',price=100000,available=200000,multiplier=market!=='USFUT'?1:symbol==='USFUT_MBT'?0.1:5}={}){
  app.wallet=market
  const maxLeverage={CNOPT:500,CNFUT:9,USOPT:1250,USFUT:1250}[market]||1
  app.config={[market]:{name:market,lot,maxLeverage,currency,costs:costs[market]}}
  elements={'#main':main,'#dialog':dialog}
  const form=get('#ticket'),submit=get('[type=submit]')
  const el=form.elements={type:input('limit'),limitPrice:input(price),protectionPrice:input(''),qty:input(lot),budget:input(''),fundsSlider:input(0)}
  const quote={symbol,market,price,multiplier}
  const state={wallets:{[market]:{available,locked:false,...wallet}},
    positions:position?[{...quote,qty:4,available:3,...position}]:[],
    orders:orders.map(o=>({...quote,status:'pending',time:'2026-12-22 09:00:00',...o}))}
  dialog.open=true
  dialog.close=()=>{dialog.open=false;close?.()}
  Object.defineProperty(dialog,'innerHTML',{configurable:true,set(html){
    if(!html.includes('id="ticket"')){dialog.record=html;return}
    form.html=html
    const presets=[...html.matchAll(/data-fraction="([\d.]+)"/g)].map(([,fraction])=>({dataset:{fraction},setAttribute:noop}))
    form.querySelectorAll=()=>presets
    el.side=input(html.match(/<option value="(\w+)" selected/)[1])
    if(html.includes('name="leverage"')){
      el.leverage=input(html.match(/name="leverage"[^>]*value="(\d+)"/)[1])
      el.slider=input(html.match(/name="slider"[^>]*value="(\d+)"/)[1])
    }
  }})
  let balance,posted,second=0
  t.mock.method(globalThis,'setTimeout',(fn,ms)=>{if(ms===5000)balance=fn})
  t.mock.method(globalThis,'setInterval',noop)
  t.mock.method(globalThis,'fetch',async(path,opts)=>{
    let data
    if(path==='/api/state')data={state}
    else if(path.startsWith('/api/quotes?')){
      data={[symbol]:{...quote,asof:'2026-12-21 20:00:'+String(second++).padStart(2,'0')}}
    }else{
      assert.equal(path,'/api/trade')
      posted=JSON.parse(opts.body)
      if(onPost)await onPost(posted,state)
      if(posted.action==='marginMode')state.wallets[market].marginMode=posted.marginMode
      data={state,order:{status:'pending'}}
    }
    return {ok:true,json:async()=>data}
  })
  await openOrder(quote,side)
  assert.equal(typeof form.oninput,'function')
  t.after(()=>{if(dialog.open)dialog.close()})
  return {el,state,submit,html:form.html,
    switchMode:marginMode=>form.onclick({target:{dataset:{marginMode}},stopPropagation:noop}),
    fraction(value){form.onclick({target:form.querySelectorAll().find(b=>+b.dataset.fraction===value)})},
    edit(name,value){el[name].value=value;form.oninput({target:el[name]})},
    refresh:async(next=quote.price+1)=>{quote.price=next;await visible();await balance()},
    send:async()=>{form.onsubmit({preventDefault:noop});await new Promise(setImmediate);return posted}}
}
export {ticket,get,app,renderTrade,costs,dialog}
