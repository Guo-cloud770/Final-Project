// Run offline with node --test tests/test_web_bitcoin_leverage.js
import {test} from 'node:test'
import assert from 'node:assert/strict'

import {ticket,get,app,renderTrade} from './web_ticket_fixture.js'

test('MBT 多仓有待卖平仓单时仍能按新倍率加仓，报价和余额刷新保留输入',async t=>{
  const {el,state,edit,submit,refresh,send}=await ticket(t,'USFUT_MBT',{
    position:{side:'long',leverage:50,margin:800},orders:[{side:'sell',leverage:50}]})
  const saved=structuredClone(state)
  assert.equal(el.slider.disabled,false)
  assert.equal(el.leverage.disabled,false)
  edit('slider',2500)
  assert.equal(el.leverage.value,'10')
  edit('leverage',125)
  edit('qty',2)
  assert.match(get('#estimate').innerHTML,/163\.00 USD/)
  await refresh()
  assert.equal(el.leverage.value,'125')
  assert.equal(el.qty.value,'2')
  assert.equal(submit.disabled,false)
  assert.deepEqual(state,saved)
  assert.equal((await send()).leverage,125)
})

test('BTC 挂单保留原倍率，新单可改；反向开仓不可提交，待成交单转持仓不重置',async t=>{
  const {el,state,edit,submit,refresh}=await ticket(t,'USFUT_BTC',{orders:[{side:'buy',leverage:20}]})
  edit('leverage',77)
  edit('side','short')
  assert.equal(submit.disabled,true)
  assert.match(get('#leverage-note').textContent,/撤销反向/)
  edit('side','buy')
  assert.equal(el.leverage.disabled,false)
  state.positions.push({...state.orders[0],side:'long',available:1})
  state.orders=[]
  await refresh()
  assert.equal(el.leverage.value,'77')
  edit('side','short')
  assert.equal(submit.disabled,true)
  assert.match(get('#leverage-note').textContent,/反向持仓/)
  edit('side','buy')
  edit('leverage',1251)
  assert.equal(submit.disabled,true)
  edit('leverage',1250)
  assert.equal(submit.disabled,false)
  state.wallets.USFUT.locked=true
  await refresh()
  assert.equal(el.leverage.disabled,true)
  assert.equal(el.slider.disabled,true)
  assert.equal(submit.disabled,true)
})

test('BTC 同向开空允许调整，混合持仓平仓显示综合倍率，提交仍用整数参数',async t=>{
  const {el,edit,submit,send}=await ticket(t,'USFUT_BTC',{side:'short',
    position:{side:'short',leverage:40,mixedLeverage:true,effectiveLeverage:26.66667},
    orders:[{side:'short',leverage:30},{side:'cover',leverage:40}]})
  assert.equal(el.leverage.disabled,false)
  edit('leverage',61)
  edit('side','cover')
  assert.equal(el.slider.disabled,true)
  assert.equal(el.leverage.disabled,true)
  assert.equal(el.leverage.value,'26.67')
  assert.equal(submit.disabled,false)
  edit('side','short')
  assert.equal(el.leverage.value,'61')
  edit('side','cover')
  assert.equal((await send()).leverage,40)
  get('.wallet-list .active').parentElement={}
  app.section='positions'
  renderTrade()
  assert.match(get('#ledgers').innerHTML,/综合 26\.67×/)
  app.section='pending'
  renderTrade()
  assert.match(get('#ledgers').innerHTML,/平空 · 平仓/)
  assert.doesNotMatch(get('#ledgers').innerHTML,/平空 · 40×/)
})

test('非比特币合约保持原有持仓倍率锁定',async t=>{
  const {el,edit,refresh}=await ticket(t,'USFUT_GC',{position:{side:'long',leverage:10}})
  edit('leverage',25)
  await refresh()
  assert.equal(el.slider.disabled,true)
  assert.equal(el.leverage.disabled,true)
  assert.equal(el.leverage.value,'10')
})
