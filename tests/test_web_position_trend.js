// Exercise only the dialog in memory, without opening or modifying any account.
import {test} from 'node:test'
import assert from 'node:assert/strict'

const noop=()=>{}
let ui={},closed,visible
const node=key=>ui[key]??={isConnected:true,querySelector:node,querySelectorAll:()=>[],dataset:{},
  classList:{toggle:noop},setAttribute:noop,addEventListener:(name,fn)=>{if(name==='close')closed=fn},
  removeEventListener:noop,showModal(){this.open=true}}
globalThis.document={hidden:false,querySelector:node,addEventListener:(name,fn)=>{visible=fn},removeEventListener:noop}
globalThis.ResizeObserver=class {observe(){} disconnect(){}}
const {app,dialog}=await import('../static/ui.js')
const {trendData,nearest,eventRows,settlement,showPositionTrend}=await import('../static/position-trend.js')
const {tradeClick}=await import('../static/trade.js')
const base={symbol:'sh600000',code:'600000',market:'CN',side:'long',cycle:'123',name:'甲',
  qty:1000,avg:10,price:11,margin:10000,pnl:1000,pct:10,asof:'2026-12-23 10:00:10'}
const old={...base,cycle:'121',closed:true,closedAt:'2026-12-23 11:00:10',closeReason:'爆仓强平',
  finalNet:-1870,feesPaid:10,settlementAdjustment:140}
const event={kind:'爆仓强平',time:old.closedAt,asof:base.asof,qty:1000,price:8,rawPrice:8.01,fee:5,realized:-2005,remainingQty:0}
const point={time:base.asof,revision:1,qty:base.qty,avg:10,price:11,pnl:1000,pct:10,margin:10000}
const data={positions:[base],closedPositions:[old],position:base,events:[],points:[point]}
const active={market:'CN',name:'A股',currency:'CNY',run:'208',initial:50000,started:'2026-12-23 09:30:00',
  ended:'',reason:'',asof:base.asof,equity:50995,pnl:995,pct:1.99,realized:-5,unrealized:1000}
const forced={...active,market:'USFUT',name:'美股期货',currency:'USD',run:'169',started:'2026-10-02 09:00:00',
  ended:'2026-10-09 19:48:22',reason:'爆仓强平',liquidated:true,asof:'2026-10-09 19:48:22',
  equity:0,realized:-50000,unrealized:0,pnl:-50000,pct:-100,incomplete:true}
const accountData=a=>({scope:'account',account:a,accounts:[active,forced],
  points:[{time:a.started,equity:a.initial,pnl:0,pct:0,kind:'初始资金'},
    {time:a.asof,equity:a.equity,pnl:a.pnl,pct:a.pct,backfilled:true,kind:a.reason||'估值',source:'历史分钟行情'}]})
const flush=()=>new Promise(resolve=>setImmediate(resolve))
const manual=dataset=>node('.position-trend').onclick({target:{closest:()=>({dataset})},stopPropagation:noop})

function mock(t,fetch){
  ui={'#dialog':dialog}
  app.config={CN:{name:'A股',maxLeverage:1,currency:'CNY'}}
  app.user={guest:true}
  app.sessionId='test'
  app.wallet='CN'
  app.state={positions:[{...base,symbol:'usX',market:'US'},base]}
  const timers=new Set()
  t.mock.method(globalThis,'setTimeout',(fn,ms)=>{assert.equal(ms,5000);timers.add(fn);return fn})
  t.mock.method(globalThis,'clearTimeout',fn=>timers.delete(fn))
  t.mock.method(globalThis,'fetch',async(url,opt)=>{
    assert.ok(url.startsWith('/api/position-trend?'))
    assert.equal(opt.headers['X-Paper-Session'],'test')
    const answer=await fetch(Object.fromEntries(new URLSearchParams(url.split('?')[1])))
    return {ok:true,json:async()=>answer}
  })
  t.after(()=>{dialog.open=false;closed?.();document.hidden=false})
  return {timers,tick(){
    assert.equal(timers.size,1)
    const [fn]=timers
    timers.delete(fn)
    return fn()
  }}
}

test('只按真实时间排列，超过30分钟或持仓调整时分段，保留历史补录标签',()=>{
  const rows=[point,{...point,time:'2026-12-23 10:30:10',backfilled:true},
    {...point,time:'2026-12-23 11:00:11'},
    {...point,time:'2026-12-23 11:01:10',revision:2},
    {...point,time:'2026-12-23 11:01:15',revision:2,qty:2000}]
  for(const key of ['pnl','pct','price']){
    const series=trendData(rows.slice().reverse(),key)
    assert.equal(series.rows.length,rows.length)
    assert.deepEqual(series.groups.map(g=>g.length),[2,1,1,1])
    assert.equal(series.rows[1].point.backfilled,true)
    assert.equal(series.rows[0].v,point[key])
    assert.equal(series.rows[0].base,key==='price'?10:0)
    assert.equal(nearest(series.rows,series.rows[1].time-5),1)
    assert.equal(nearest(series.rows,Infinity),4)
  }
  assert.equal(trendData([{...point,pnl:null},{...point,time:''}],'pnl').rows.length,0)
  assert.equal(trendData([point],'pnl').groups[0].length,1)
})

test('默认当前市场，支持收益率和价格切换，按轮次查看已结束持仓及强平记录',async t=>{
  const calls=[]
  const {timers}=mock(t,q=>{
    calls.push(q)
    return q.cycle==='121'?{...data,position:old,events:[event]}:data
  })
  await tradeClick({dataset:{trend:''}})
  await flush()
  assert.equal(calls[0].symbol,base.symbol)
  assert.match(node('select').innerHTML,/已结束/)
  assert.match(node('.pt-note').textContent,/仅有一个/)
  manual({metric:'pct'})
  assert.match(node('.pt-reading').innerHTML,/收益率 \+10.00%/)
  manual({metric:'price'})
  assert.match(node('.pt-reading').innerHTML,/标的价格 11.00/)
  assert.equal(calls.length,1)
  node('select').value='1'
  node('select').onchange()
  await flush()
  assert.equal(calls.at(-1).cycle,'121')
  assert.match(node('.pt-closed').textContent,/爆仓强平/)
  assert.match(node('.pt-metrics').innerHTML,/最终净收益[\s\S]*-1,870.00[\s\S]*累计手续费[\s\S]*10.00/)
  assert.doesNotMatch(node('.pt-metrics').innerHTML,/1,000.00|收益率/)
  assert.match(node('.pt-history').innerHTML,/结束前波动[\s\S]*浮动盈亏[\s\S]*收益率/)
  assert.match(node('.pt-totals').innerHTML,/归零调整[\s\S]*\+140.00 CNY/)
  assert.match(node('.pt-event-list').innerHTML,/爆仓强平[\s\S]*成交价 8.00[\s\S]*手续费 5.00[\s\S]*-2,005.00/)
  manual({period:'30d'})
  await flush()
  assert.deepEqual(calls.at(-1),{symbol:base.symbol,cycle:'121',range:'30d'})
  assert.equal(timers.size,1)
  assert.doesNotMatch(eventRows([{...event,kind:'<script>'}]),/<script>/)
})

test('归零调整显示实际值，明细不足或重置不把浮盈或零填作最终收益',()=>{
  assert.equal(settlement(base),'')
  assert.match(settlement({...old,settlementAdjustment:0}),/归零调整[\s\S]*>0.00 CNY/)
  const missing=settlement({...old,closeReason:'账户重置',finalNet:null,feesPaid:null})
  assert.match(missing,/最终净收益[\s\S]*— CNY[\s\S]*无法计算/)
  assert.doesNotMatch(missing,/归零调整|0\.00 CNY/)
})

test('逐仓强平只标记相关合约，账户仍有权益时不显示归零，普通平仓也显示逐仓限亏调整',async t=>{
  const pos={...old,market:'USFUT',marginMode:'isolated'}
  mock(t,q=>{
    if(q.scope!=='account')return {...data,position:pos,closedPositions:[pos]}
    const state=accountData({...active,market:'USFUT'})
    state.points[1].kind='逐仓强平'
    return state
  })
  app.config.USFUT={currency:'USD',name:'美股期货'}
  showPositionTrend('','account')
  await flush()
  assert.match(node('.pt-closed').textContent,/逐仓强平.*只平相关合约/)
  assert.doesNotMatch(node('.pt-closed').textContent,/归零/)
  manual({scope:'position'})
  await flush()
  assert.match(node('.pt-facts').innerHTML,/逐仓/)
  assert.match(node('.pt-totals').innerHTML,/逐仓限亏调整.*\+140.00 USD/s)
  assert.doesNotMatch(node('.pt-totals').innerHTML,/归零/)
  assert.match(settlement({...pos,closeReason:'平仓'}),/逐仓限亏调整/)
  assert.match(eventRows([{...event,marginMode:'isolated',settlementAdjustment:140}]),/逐仓强平.*调整前盈亏.*逐仓限亏调整 \+140.00/s)
})

test('断线保留最后采样点和北京报价时刻，手动重试成功，弹窗关闭后停止请求',async t=>{
  let calls=0
  const {tick,timers}=mock(t,()=>{
    if(++calls===2)throw Error('offline')
    return {...data,position:{...base,stale:calls===1}}
  })
  showPositionTrend()
  await flush()
  assert.match(node('.pt-status').textContent,/待更新/)
  const reading=node('.pt-reading').innerHTML
  await tick()
  assert.match(node('.pt-status').textContent,/连接中断.*北京时间 2026-12-23 10:00:10/)
  assert.equal(node('.pt-reading').innerHTML,reading)
  manual({reload:''})
  await flush()
  assert.equal(node('.pt-status').dataset.stale,'false')
  document.hidden=true
  await tick()
  assert.equal(calls,3)
  document.hidden=false
  visible()
  await flush()
  assert.equal(calls,4)
  dialog.open=false
  closed()
  assert.equal(timers.size,0)
})

test('空仓提示，切换记录丢弃过期请求，换账号后不再显示旧响应或重试',async t=>{
  let release
  const {tick,timers}=mock(t,()=>new Promise(resolve=>{release=resolve}))
  showPositionTrend()
  release({positions:[],closedPositions:[],position:null,points:[]})
  await flush()
  assert.match(node('.pt-empty').textContent,/暂无持仓/)
  const late=tick()
  assert.equal(timers.size,0)
  app.sessionId='changed'
  release(data)
  await late
  assert.equal(node('.pt-content').hidden,true)
  assert.equal(timers.size,0)
})

test('初始资金以来保留同一秒的多笔记录，按实际缺口分段，强平显示归零',()=>{
  const points=accountData(forced).points
  points.splice(1,0,
    {time:'2026-10-02 09:00:14',equity:49995,pnl:-5,pct:-.01,kind:'成交'},
    {time:forced.asof,equity:210,pnl:-49790,pct:-99.58,kind:'估值',breakBefore:true})
  for(const key of ['equity','pnl','pct']){
    const {rows,groups}=trendData(points,key,forced.initial)
    assert.deepEqual(groups.map(g=>g.length),[2,2])
    assert.equal(rows[0].base,key==='equity'?50000:0)
    assert.equal(rows.at(-1).point.kind,'爆仓强平')
    assert.equal(nearest(rows,rows.at(-1).time),3)
    assert.equal(rows.at(-1).v,forced[key])
  }
  const unknown=[points[0],{...points[1],equity:null},points[3]]
  assert.equal(trendData(unknown,'equity',forced.initial).groups.length,2)
})

test('账户归零点和单标的成交标签分别读取，按轮次切换不沿用上一张图的标记',async t=>{
  const trade={symbol:base.symbol,side:'buy',price:10,qty:50,time:point.time,kind:'买入开仓'}
  mock(t,q=>{
    if(q.scope==='account'){
      const state=accountData(forced)
      state.points[1].trades=[{...trade,side:'cover',kind:'爆仓强平',time:forced.asof}]
      return state
    }
    return {...data,trades:[trade]}
  })
  showPositionTrend(base.symbol)
  await flush()
  assert.match(node('.tm-records').innerHTML,/B 买入开仓/)
  manual({scope:'account'})
  await flush()
  assert.match(node('.tm-records').innerHTML,/B 爆仓强平/)
  assert.doesNotMatch(node('.tm-records').innerHTML,/买入开仓/)
})

test('空仓也能从交易页按账户查看初始资金以来，切换市场和已爆仓轮次后单独筛选周期',async t=>{
  const calls=[]
  mock(t,q=>{
    calls.push(q)
    return q.scope!=='account'?data:accountData(q.run==='169'?forced:active)
  })
  app.state.positions=[]
  await tradeClick({dataset:{trend:'',scope:'account'}})
  await flush()
  assert.deepEqual(calls[0],{scope:'account',market:'CN',range:'all'})
  assert.match(node('select').innerHTML,/美股期货 · 已爆仓 · 2026-10-02/)
  assert.match(node('.pt-metrics').innerHTML,/账户权益 · CNY[\s\S]*50,995.00[\s\S]*累计盈亏[\s\S]*\+995.00/)
  assert.match(node('.pt-facts').innerHTML,/初始资金[\s\S]*已实现盈亏[\s\S]*-5.00[\s\S]*浮动盈亏/)
  assert.match(node('.pt-reading').innerHTML,/补录[\s\S]*历史分钟行情/)
  assert.equal(node('[data-period="all"]').textContent,'初始资金以来')
  manual({metric:'pct'})
  assert.match(node('.pt-reading').innerHTML,/收益率 \+1.99%/)
  node('select').value='1'
  node('select').onchange()
  await flush()
  assert.deepEqual(calls.at(-1),{scope:'account',market:'USFUT',run:'169',range:'all'})
  assert.match(node('.pt-closed').textContent,/爆仓强平 · 2026-10-09 19:48:22 · 权益归零/)
  assert.match(node('.pt-status').textContent,/记录不完整/)
  assert.match(node('.pt-reading').innerHTML,/收益率 -100.00%/)
  manual({period:'5d'})
  await flush()
  assert.deepEqual(calls.at(-1),{scope:'account',market:'USFUT',run:'169',range:'5d'})
  manual({scope:'position'})
  await flush()
  assert.deepEqual(calls.at(-1),{range:'all'})
  assert.equal(node('[data-period="all"]').textContent,'持仓以来')
  assert.equal(node('.pt-closed').hidden,true)
  manual({scope:'account'})
  await flush()
  assert.deepEqual(calls.at(-1),{scope:'account',market:'USFUT',run:'169',range:'all'})
})

test('账户补查中断时保留上一次可读曲线，重新连通后显示补录的强平点',async t=>{
  const calls=[]
  const {tick}=mock(t,q=>{
    calls.push(q)
    if(calls.length===2)throw Error('offline')
    if(calls.length===1)return accountData({...active,pending:true})
    return accountData({...forced,run:active.run,market:active.market})
  })
  showPositionTrend('','account')
  await flush()
  assert.match(node('.pt-status').textContent,/补查历史行情/)
  manual({metric:'pnl'})
  const last=node('.pt-reading').innerHTML
  manual({scope:'position'})
  await flush()
  assert.match(node('.pt-status').textContent,/连接中断/)
  assert.equal(node('.pt-reading').innerHTML,last)
  await tick()
  assert.deepEqual(calls.at(-1),{range:'all',scope:'account',market:'CN',run:'208'})
  assert.match(node('.pt-reading').innerHTML,/爆仓强平 · 补录[\s\S]*累计盈亏 -50,000.00/)
  assert.doesNotMatch(node('.pt-status').textContent,/补查历史行情|连接中断/)
})
