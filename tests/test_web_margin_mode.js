import {test} from 'node:test'
import assert from 'node:assert/strict'
import {ticket,app,get,renderTrade,dialog} from './web_ticket_fixture.js'
import {tradeClick} from '../static/trade.js'

for(const market of ['USFUT','CNFUT','USOPT','CNOPT']){
  test(market+' 空仓切换逐仓后保留已填杠杆和预算，订单校验当前模式',async t=>{
    const calls=[]
    const fx=await ticket(t,market+'_TEST',{market,price:10,wallet:{canChangeMarginMode:true},
      onPost:msg=>calls.push(msg)})
    assert.match(fx.html,/保证金模式[\s\S]*全仓[\s\S]*逐仓[\s\S]*杠杆倍数/)
    assert.match(fx.submit.textContent,/全仓/)
    fx.edit('leverage',3)
    fx.edit('budget','1500')
    await fx.switchMode('isolated')
    assert.deepEqual(calls,[{action:'marginMode',market,marginMode:'isolated'}])
    assert.match(get('#ticket-mode').innerHTML,/亏损以该保证金为限。开仓费另计/)
    assert.match(fx.submit.textContent,/逐仓/)
    await fx.refresh()
    assert.equal(fx.el.budget.value,'1500')
    assert.equal(fx.el.leverage.value,'3')
    const order=await fx.send()
    assert.equal(order.action,'order')
    assert.equal(order.marginMode,'isolated')
  })
}

test('持仓和挂单锁定模式，已持有的逐仓平仓单带模式',async t=>{
  let posts=0
  const fx=await ticket(t,'USFUT_MBT',{side:'sell',position:{side:'long',leverage:2,marginMode:'isolated'},
    wallet:{marginMode:'isolated',canChangeMarginMode:false},onPost:()=>posts++})
  assert.match(get('#ticket-mode').innerHTML,/请先清空.*撤销所有挂单/)
  await fx.switchMode('cross')
  assert.equal(posts,0)
  assert.equal((await fx.send()).marginMode,'isolated')
  get('.wallet-list .active').parentElement={}
  app.section='positions'
  renderTrade()
  assert.match(get('#ledgers').innerHTML,/逐仓 · 多/)
})

test('另一合约有挂单也无法改模式，普通平仓报告调整后实扣',async t=>{
  const fx=await ticket(t,'USFUT_MBT',{orders:[
    {id:5,symbol:'USFUT_BTC',side:'sell',marginMode:'isolated',leverage:12},
    {id:4,symbol:'USFUT_GC',side:'sell',status:'filled',marginMode:'isolated',costVersion:1,leverage:5,
     realized:-5000,settlementAdjustment:1500,settledRealized:-3500,fee:10},
    {id:3,symbol:'USFUT_GC',side:'sell',status:'filled',leverage:4}]})
  await fx.switchMode('isolated')
  assert.equal(fx.state.wallets.USFUT.marginMode,undefined)
  await tradeClick({dataset:{record:'4'}})
  assert.match(dialog.record,/调整前净盈亏.*-5,000.00.*逐仓限亏调整.*\+1,500.00.*实际结算净盈亏.*-3,500.00.*保证金模式.*逐仓/s)
  await tradeClick({dataset:{record:'3'}})
  assert.match(dialog.record,/保证金模式.*全仓/s)
})

test('已归零账户可以预选模式，仍禁止提交订单',async t=>{
  const fx=await ticket(t,'USFUT_GC',{wallet:{locked:true,canChangeMarginMode:true},available:0})
  assert.match(get('#ticket-mode').innerHTML,/可预选/)
  await fx.switchMode('isolated')
  assert.equal(fx.state.wallets.USFUT.marginMode,'isolated')
  assert.equal(fx.submit.disabled,true)
  get('.wallet-list .active').parentElement={}
  app.section='positions'
  renderTrade()
  assert.match(get('#main').innerHTML,/保证金模式.*已锁定/s)
  await tradeClick({dataset:{marginMode:'cross',modeMarket:'USFUT'}})
  assert.equal(fx.state.wallets.USFUT.marginMode,'cross')
  assert.match(get('#balance').innerHTML,/所有合约共用账户权益/)
})

test('切换中禁止重复修改和下单，其他窗口改变模式后需重新打开',async t=>{
  let done,count=0
  const fx=await ticket(t,'USFUT_MBT',{onPost:()=>{count++;return new Promise(resolve=>{done=resolve})}})
  const saving=fx.switchMode('isolated')
  assert.equal(fx.submit.disabled,true)
  await fx.switchMode('isolated')
  await fx.send()
  assert.equal(count,1)
  done()
  await saving
  assert.equal(fx.submit.disabled,false)
  fx.state.wallets.USFUT.marginMode='cross'
  await fx.refresh()
  assert.equal(fx.submit.disabled,true)
  assert.match(get('.form-error').textContent,/模式已变为全仓/)
})

test('保存失败保持原模式，可以重新选择',async t=>{
  let fail=true
  const fx=await ticket(t,'USFUT_MBT',{onPost:()=>{if(fail)throw Error('offline')}})
  await fx.switchMode('isolated')
  assert.match(get('.form-error').textContent,/未连接/)
  assert.match(fx.submit.textContent,/全仓/)
  fail=false
  await fx.switchMode('isolated')
  assert.match(fx.submit.textContent,/逐仓/)
})

for(const market of ['CN','US','HK']){
  test(market+' 股票没有模式控件，订单不发保证金模式',async t=>{
    const fx=await ticket(t,market+'_TEST',{market,price:10})
    assert.doesNotMatch(fx.html,/保证金模式|逐仓|全仓/)
    assert.equal('marginMode' in (await fx.send()),false)
  })
}
