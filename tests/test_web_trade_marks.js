import {test} from 'node:test'
import assert from 'node:assert/strict'
import {chartTrades,trendTrades,paintTrades,hitTrade,tradeList,tradeTip} from '../static/trade-marks.js'

const symbol='usABC'
const buy={symbol,time:'2026-12-31 23:58:42',tradingDay:'2026-12-31',side:'buy',kind:'买入开仓',price:10.25,qty:75,orderId:7}
const close={...buy,time:'2027-01-01 00:04:00',side:'sell',kind:'爆仓强平',price:7,backfilled:true}
const bars=(...times)=>times.map(time=>({time}))

test('分时和五日按北京时间定位，K 线采用所属交易日且周线跨年',()=>{
  const trades=[buy,close,{...buy,symbol:'usXYZ'},{...buy,qty:0},{...buy,side:'invalid'}]
  const timeline=bars('2026-12-31 23:58','2027-01-01 00:04')
  for(const period of ['time','5d']){
    assert.deepEqual(chartTrades(trades,symbol,timeline,period).map(e=>e.i),[0,1])
    assert.deepEqual(chartTrades(trades,symbol,timeline,period,1,2).map(e=>e.v),[7])
  }
  for(const period of ['day','month']){
    assert.deepEqual(chartTrades(trades,symbol,bars('2026-12-31','2027-01-01'),period).map(e=>e.i),[0,0])
  }
  assert.deepEqual(chartTrades(trades,symbol,bars('2026-12-25','2027-01-01'),'week').map(e=>e.i),[1,1])
  assert.deepEqual(chartTrades(trades,symbol,bars('2026-12-29'),'week'),[])
  assert.deepEqual(chartTrades([close],symbol,bars('2027-01-01 00:00','2027-01-01 00:05'),'5d')[0].ratio,.8)
  assert.deepEqual(chartTrades([close],symbol,bars('2027-01-01 00:00','2027-01-01 09:30'),'time'),[])
})

test('持仓盈亏以对应采样值定位，价格使用实际成交价，账户同秒记录逐条对应',()=>{
  const rows=[{point:{time:buy.time},v:9},{point:{time:close.time},v:12}]
  assert.deepEqual(trendTrades(rows,[buy,close],symbol,'pnl').map(m=>m.v),[9,12])
  assert.deepEqual(trendTrades(rows,[buy,close],symbol,'price').map(m=>m.v),[10.25,7])
  assert.equal(trendTrades(rows,[buy,close],'wrong','price').length,0)
  const account=[{point:{time:buy.time,trades:[buy]},v:10},{point:{time:buy.time,trades:[close]},v:0}]
  assert.deepEqual(trendTrades(account,[],'','equity').map(m=>[m.i,m.v]),[[0,10],[1,0]])
  const sizes=[75,150,100].map(qty=>({point:{time:buy.time,qty},v:qty}))
  const fills=[{...buy,remainingQty:75},{...buy,remainingQty:150},
    {...close,time:buy.time,qty:50,remainingQty:100},{...close,time:buy.time,qty:100,remainingQty:0}]
  assert.deepEqual(trendTrades(sizes,fills,symbol,'pnl').map(m=>m.i),[0,1,2,2])
})

test('密集分批成交同侧合并，空单、平空、强平及旧版汇总独立显示，可用触控查看',()=>{
  const fill={...buy,time:close.time}
  const trades=[close,{...fill,kind:'卖出开空',side:'short'},fill,{...fill,kind:'买入平空',side:'cover'},
    {...fill,aggregate:true,kind:'历史汇总',orderId:'<script>'}]
  const entries=chartTrades(trades,symbol,bars(close.time),'time')
  const calls=[]
  const ctx=new Proxy({fillText:(...args)=>calls.push(args)},{get:(o,key)=>o[key]??(()=>{})})
  const badges=paintTrades(ctx,entries,()=>270,()=>198,{left:50,right:270,top:10,bottom:200})
  assert.deepEqual(calls.map(c=>c[0]),['S2','B2','B'])
  assert.equal(badges[2].summary,true)
  for(const b of badges){
    assert.ok(b.x<=260&&b.y<=190&&b.y>=20)
    assert.equal(hitTrade(badges,b.x-13,b.y,true),b)
    for(const other of badges)if(b!==other)assert.ok(Math.abs(b.y-other.y)>=20)
  }
  const el={classList:{toggle(){}}}
  tradeTip(el,badges,0,badges[0])
  assert.match(el.innerHTML,/S 爆仓强平 · 补录.*成交价 7.00 × 75.*S 卖出开空/)
  tradeTip(el,badges,0)
  assert.match(el.innerHTML,/另有 2 条/)
  tradeList(el,entries)
  assert.match(el.innerHTML,/B 买 3.*S 卖 2.*历史汇总 · 委托记录时间 · 均价 10.25/)
  assert.doesNotMatch(el.innerHTML,/<script>/)
  tradeList(el,[])
  assert.equal(el.hidden,true)
  assert.equal(el.innerHTML,'')
})
