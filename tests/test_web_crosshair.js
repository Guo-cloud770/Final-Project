// Run offline with Node 22.12+ from the project root: node --test tests/test_web_crosshair.js
import { test } from 'node:test'
import assert from 'node:assert/strict'

const noop = () => {}
const node = () => ({
  classList: {add:noop, remove:noop, toggle:noop},
  style: {setProperty(name, value) { this[name] = value }},
  getAttribute:noop, setAttribute:noop, addEventListener:noop, replaceChildren:noop,
  querySelectorAll:() => [], insertAdjacentHTML:noop, remove:noop
})
globalThis.document = {querySelector:node, addEventListener:noop, removeEventListener:noop}
globalThis.window = {devicePixelRatio:1.25}
globalThis.ResizeObserver = class {observe() {} disconnect() {}}
const {mountDetail} = await import('../static/detail.js')

// Exercise the real event handlers and drawing code with a recording canvas.
async function plot(t, bars, timeAxis, market = 'CN', symbol = 'sh600000', payload = {}) {
  const elements = {}
  const get = name => elements[name] ??= node()
  const root = document.createElement = () => get('root')
  root().querySelector = get
  const canvas = get('canvas'), marker = get('.dt-marker')
  const ink = {labels:[], prices:[]}
  const context = new Proxy({
    measureText: text => ({width:text.length * 6}),
    createLinearGradient: () => ({addColorStop:noop}),
    clearRect(x,y,w,h) {
      if (y < 215) { ink.prices = []; ink.priceBox = null }
      if (y + h > 298) { ink.labels = []; ink.box = null }
    },
    roundRect(x,y,w,h,r) {
      ink[y < 215 ? 'priceBox' : 'box'] = {x,y,w,h,r}
    },
    fillText(value,x,y) {
      if (y >= 298) ink.labels.push({value, x, half:this.measureText(value).width / 2})
      if (x <= 100 && y < 215) ink.prices.push({value, x, y, color:this.fillStyle})
    }
  }, {get:(obj, key) => obj[key] ?? noop})
  Object.assign(canvas, {
    clientWidth:338, clientHeight:320, getContext:() => context,
    getBoundingClientRect:() => ({left:10, top:0, bottom:320}), setPointerCapture:noop
  })
  const quote = {symbol, market, price:10, prev:10, asof:bars.at(-1)?.time}
  let quoteTick, refresh
  document.addEventListener = (name, callback) => { if (name === 'visibilitychange') quoteTick = callback }
  const tick = q => { refresh = q; return quoteTick() }
  const api = async url => url.startsWith('/api/quotes?') ? {[symbol]:refresh} : {quote,bars,timeAxis,...payload}
  t.after(mountDetail(node(), symbol, {api, icon:noop, isWatched:() => false}))
  const click = async dataset => root().onclick({target:{closest:() => ({dataset})}})
  const event = (x, pointerType = 'mouse') => ({clientX:x+10, clientY:80, pointerType})
  function expect(label, price = '10.00') {
    assert.equal(marker.hidden, false)
    const {x, w, y, h} = ink.box
    assert.equal(h, 16)
    assert.ok(x >= 0 && x + w <= canvas.clientWidth && y + h <= canvas.clientHeight)
    assert.ok(parseFloat(marker.style['--x']) >= x && parseFloat(marker.style['--x']) <= x+w)
    assert.equal(ink.labels[0].value, label)
    for (const other of ink.labels.slice(1)) {
      assert.ok(other.x + other.half <= x || other.x - other.half >= x + w)
    }
    const box = ink.priceBox
    assert.equal(box.h, 16)
    assert.ok(box.x >= 0 && box.w >= context.measureText(price).width + 8)
    assert.equal(box.x + box.w, parseFloat(marker.style['--price-edge']))
    assert.equal(box.y + box.h / 2, parseFloat(marker.style['--y']))
    assert.equal(ink.prices[0].value, price)
    assert.equal(ink.prices[0].color, '#1756ad')
    for (const tick of ink.prices.slice(1)) assert.ok(Math.abs(tick.y - ink.prices[0].y) >= 16)
  }
  return {get,canvas,marker,ink,event,click,expect,tick}
}

const bar = time => ({time, close:10, open:9, high:11, low:9, volume:80})

test('行情刷新、触摸和切换周期时重绘本标的成交点，移除过期标记',async t=>{
  const symbol='sh600000'
  const payload={trades:[{symbol,side:'buy',price:10.02,qty:100,time:'2026-12-21 09:30:20',
    tradingDay:'2026-12-21',kind:'买入开仓',orderId:28}]}
  const {canvas,event,get,click}=await plot(t,[bar('2026-12-21 09:30')],null,'CN',symbol,payload)
  assert.match(get('.tm-records').innerHTML,/B 买 1.*10.02 × 100/)
  canvas.onpointerdown(event(150,'touch'))
  assert.equal(get('.tm-tip').hidden,false)
  assert.match(get('.tm-tip').innerHTML,/B 买入开仓/)
  canvas.onlostpointercapture()
  for(const period of ['5d','day','week','month']){
    await click({period})
    assert.match(get('.tm-records').innerHTML,/09:30:20/)
  }
  payload.trades=[]
  await click({action:'refresh'})
  assert.equal(get('.tm-records').hidden,true)
  assert.equal(get('.tm-tip').hidden,true)
})

test('美股北京时间横轴、十字线、逐笔与成交日期跨午夜，五日均价仍按交易日累计', async t => {
  const quote = {market:'US', symbol:'usAAPL', asof:'2026-12-21 11:01:00', beijingAsOf:'2026-12-22 00:01:00',
    session:{zone:'美东时间',local:'2026-12-21 11:01:02',nextOpen:'2026-12-21 20:00'},
    beijingSession:{zone:'北京时间',local:'2026-12-22 00:01:02',state:'closed',label:'已收盘',verified:true,nextOpen:'2026-12-22 09:00'},
    price:12,prev:10,source:'行情 · 美东时间',stale:true}
  const bars = [
    {...bar('2026-12-21 23:59'),exchangeTime:'2026-12-21 10:59',tradeDay:'2026-12-21'},
    {...bar('2026-12-22 00:01'),exchangeTime:'2026-12-21 11:01',tradeDay:'2026-12-21',close:12}
  ]
  const axis = {zone:'北京时间',date:'2026-12-21',minutes:1440,offsets:[899,901],start:'2026-12-21 09:00',end:'2026-12-22 09:00',
    segments:[{name:'常规',start:810,end:1200}],ticks:[[0,'09:00'],[900,'次日00:00'],[1440,'次日09:00']]}
  const ticks = bars.map(b=>({price:b.close,time:b.time+':00',volume:25000})).reverse()
  const {canvas,event,get,expect,click,ink} = await plot(t,bars,axis,quote.market,quote.symbol,
    {quote,source:quote.source,ticks,bids:[[9,10]],asks:[[12,35]]})
  assert.match(get('.dt-summary').innerHTML,/2026-12-22 00:01:00/)
  assert.match(get('.dt-summary').innerHTML,/2026-12-22 09:00/)
  assert.match(get('.dt-main-source').innerHTML,/美股交易日 2026-12-21 · 北京时间 09:00 至次日 09:00/)
  assert.doesNotMatch(get('.dt-main-source').innerHTML,/最新分时价|美东/)
  assert.match(get('.dt-book').innerHTML,/2026-12-22 00:01:00/)
  assert.ok(ink.labels.some(l=>l.value==='次日00:00'))
  canvas.onpointermove(event(330))
  expect('12-22 00:01','12.00')
  assert.match(get('.dt-ohlc').innerHTML,/北京时间 2026-12-22 00:01/)
  for (const book of ['ticks','big']) {
    await click({book})
    assert.match(get('.dt-book').innerHTML,/2026-12-22.*00:01:00.*2026-12-21.*23:59:00/s)
  }
  await click({period:'5d'})
  assert.match(get('.dt-legend').innerHTML,/11\.00/)
  assert.deepEqual(ink.labels.map(l=>l.value),['12-21'])
  canvas.onpointermove(event(330))
  expect('12-22 00:01','12.00')
  assert.doesNotMatch(get('.dt-summary').innerHTML,/美东|11:01:00/)
})

test('分时拖至未来停在真实报价，内部空档保持空白，动态刷新继续跟随', async t => {
  const bars = [bar('2026-12-21 09:30'), {...bar('2026-12-21 10:00:45'), quoteOnly:true}]
  const axis = {minutes:240, offsets:[0,30.75], ticks:[[0,'09:30'],[120,'11:30/13:00'],[240,'15:00']]}
  const {canvas, event, marker, expect, click, ink} = await plot(t,bars,axis)
  canvas.onpointerdown(event(49))
  expect('12-21 09:30')
  canvas.onpointermove(event(60))
  assert.ok(marker.hidden)
  assert.equal(ink.priceBox, null)
  assert.equal(ink.prices.length, 5)
  canvas.onpointermove(event(280))
  expect('12-21 10:00')
  assert.equal(marker.style['--x'], '79.75px')
  canvas.onlostpointercapture()
  bars.push(bar('2026-12-21 10:01'))
  axis.offsets.push(31)
  await click({action:'refresh'})
  expect('12-21 10:01')
  canvas.onpointerleave(event(360))
  assert.ok(marker.hidden)
  assert.equal(ink.box, null)
  assert.equal(ink.priceBox, null)
  assert.equal(ink.prices.length, 5)
  assert.deepEqual(ink.labels.map(v => v.value).sort(), axis.ticks.map(v => v[1]))
})

test('跨午夜使用图表时钟，触摸拖动和五日线键盘选择均精确到分钟', async t => {
  const bars = [bar('2026-12-21 23:58'), {...bar('2026-12-22 00:01:23'), exchangeTime:'2026-12-21 11:01:23'}]
  const axis = {minutes:1380, offsets:[1018,1021], cryptoDate:'2026-12-21', breaks:[],
    ticks:[[0,'07:00'],[1020,'次日00:00'],[1380,'次日06:00']]}
  const {canvas,event,expect,click} = await plot(t,bars,axis,'USFUT','USFUT_BTC')
  canvas.onpointerdown(event(335,'touch'))
  expect('12-22 00:01')
  canvas.onlostpointercapture()
  await click({period:'5d'})
  canvas.onpointermove(event(70))
  expect('12-21 23:58')
  canvas.onkeydown({key:'ArrowRight', preventDefault:noop})
  expect('12-22 00:01')
})

for (const period of ['day','week','month']) {
  test(period + ' uses the supplied trading day in the header and label after zoom and drag', async t => {
    const bars = Array.from({length:24}, (_,i) => bar('2026-12-'+String(i+1).padStart(2, '0')))
    const {canvas,expect,click,event,get} = await plot(t,bars)
    await click({period})
    await click({action:'in'})
    canvas.onpointermove(event(50))
    expect('2026-12-09')
    canvas.onpointerdown(event(330))
    canvas.onpointermove(event(336))
    expect('2026-12-24')
    assert.match(get('.dt-values').innerHTML, /2026-12-24/)
    assert.match(get('.dt-values').innerHTML, /10\.00<\/strong>.*收盘价/s)
  })

  test(period + ' updates only the forming candle with a newer quote from the same trading day', async t => {
    const quote = {market:'CN',symbol:'sh600000',price:10,prev:9,asof:'2026-12-21 10:00:00',
      candleDay:'2026-12-21',livePeriods:[period]}
    const bars = [bar('2026-12-11'),{...bar(quote.candleDay),forming:true,quoteAsOf:quote.asof}]
    const {canvas,marker,expect,click,event,get,tick} = await plot(t,bars,null,quote.market,quote.symbol,{quote})
    await click({period})
    canvas.onpointermove(event(280))
    expect(quote.candleDay)
    const before = parseFloat(marker.style['--y'])
    const newer = {...quote,price:12.345,asof:'2026-12-21 10:00:02'}
    await tick(newer)
    expect(quote.candleDay,'12.345')
    assert.ok(parseFloat(marker.style['--y']) < before)
    assert.match(get('.dt-values').innerHTML, /12\.345<\/strong>.*最新价/s)
    assert.match(get('.dt-ohlc').innerHTML, /高 .*12\.345.*最新 .*12\.345.*\+2\.345/s)
    assert.equal(bars[1].close,10)
    await click({action:'refresh'}) // slower detail response must not undo the live print
    expect(quote.candleDay,'12.345')
    await tick({...quote,price:11,asof:'2026-12-21 10:00:01'})
    await tick({...quote,price:13,asof:'2026-12-21 10:00:03',livePeriods:[]})
    await tick({...quote,price:14,asof:'2026-12-22 10:00:00',candleDay:'2026-12-22'})
    expect(quote.candleDay,'12.345')
    canvas.onpointermove(event(95))
    expect('2026-12-11','10.000')
    assert.match(get('.dt-values').innerHTML, /10\.000<\/strong>.*收盘价/s)
  })
}

test('long prices and four-decimal option prices fit beside the plot and match the header', async t => {
  const bars = [{...bar('2026-12-21'),close:123456.7891,high:123456.7891}]
  const quote = {symbol:'CNOPT_DEMO',market:'CNOPT',asof:'2026-12-21 10:00:00',price:123456.7891}
  const {canvas,event,click,expect,get} = await plot(t,bars,null,quote.market,quote.symbol,{quote})
  await click({period:'day'})
  canvas.onpointermove(event(270))
  expect('2026-12-21','123456.7891')
  assert.match(get('.dt-values').innerHTML, /123456\.7891<\/strong>/)
})

test('A 股快速报价只移动分时末点，跳过午休、快照和跨日数据', async t => {
  const date='2026-12-21', session={state:'open',verified:true,local:date+' 13:01:00'}
  const quote={market:'CN',symbol:'sh600000',price:10,prev:10,session,asof:date+' 11:29:00',refreshMs:2000}
  const bars=[bar(quote.asof)]
  const axis={minutes:240, offsets:[119], ticks:[[0,'09:30'],[120,'11:30/13:00'],[240,'15:00']]}
  const {canvas,event,get,tick,expect,marker,click}=await plot(t,bars,axis,quote.market,quote.symbol,{quote})
  assert.match(get('.dt-summary').innerHTML,/每 2 秒检查报价/)
  canvas.onpointermove(event(330))
  await tick({...quote,asof:date+' 11:29:30',price:10.5})
  expect('12-21 11:29','10.50')
  assert.equal(marker.style['--x'],'168.5px')
  assert.match(get('.dt-ohlc').innerHTML,/最新报价/)
  await tick({...quote,asof:date+' 12:30:00',price:11})
  expect('12-21 11:29','10.50')
  await tick({...quote,asof:date+' 13:00:30',price:11.5})
  expect('12-21 13:00','11.50')
  assert.equal(marker.style['--x'],'169.5px')
  await click({action:'refresh'})
  expect('12-21 13:00','11.50')
  await tick({...quote,asof:date+' 13:00:31',price:12,snapshot:true})
  await tick({...quote,asof:'2026-12-22 13:00:36',session:{...session,local:'2026-12-22 13:00:37'},price:13})
  expect('12-21 13:00','11.50')
  assert.equal(bars.length,1)
  assert.deepEqual(axis.offsets,[119])
})

test('美股夜盘快速报价使用北京时间和所属交易日，保持隔夜时间轴', async t => {
  const date='2026-12-21'
  const quote={market:'US',symbol:'usAAPL',price:10,prev:10,tradeDay:date,refreshMs:1000,
    asof:'2026-12-20 20:00:00',beijingAsOf:date+' 09:00:00',
    beijingSession:{date,phase:'overnight',verified:true,state:'open',local:date+' 09:00:37'}}
  const bars=[{...bar(quote.beijingAsOf),tradeDay:date,exchangeTime:quote.asof}]
  const axis={zone:'北京时间',date,minutes:1440,offsets:[0],start:date+' 09:00',end:'2026-12-22 09:00',
    segments:[{name:'夜盘',start:0,end:480}],ticks:[[0,'09:00'],[1440,'次日09:00']]}
  const {canvas,event,get,tick,expect}=await plot(t,bars,axis,quote.market,quote.symbol,{quote})
  assert.match(get('.dt-summary').innerHTML,/每 1 秒检查报价/)
  canvas.onpointermove(event(330))
  await tick({...quote,asof:'2026-12-20 20:00:35',beijingAsOf:date+' 09:00:35',price:10.1})
  expect('12-21 09:00','10.10')
  assert.match(get('.dt-ohlc').innerHTML,/北京时间 2026-12-21 09:00:35/)
  await tick({...quote,asof:date+' 11:01:02',beijingAsOf:'2026-12-22 00:01:02',price:11.2,
    beijingSession:{...quote.beijingSession,phase:'regular',local:'2026-12-22 00:01:03'}})
  expect('12-22 00:01','11.20')
})
