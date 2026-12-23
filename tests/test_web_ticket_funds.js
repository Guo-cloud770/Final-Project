// Offline integration tests for the ticket, including background refresh and submission.
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {ticket,get,costs,dialog} from './web_ticket_fixture.js'
import {sizeOrder,executionTerms,costPreview,feeFor} from '../static/funds.js'
import {agentBuyEstimate} from '../static/automation.js'
import {tradeClick} from '../static/trade.js'

const cn={market:'CN',currency:'CNY',price:10,available:10000,lot:100}

test('A 股手输资金保留预算，按整手向下取整并单独显示实际冻结金额',async t=>{
  const {el,edit,submit,send,html}=await ticket(t,'sh600000',cn)
  assert.match(html,/资金预算.*name="budget".*CNY.*name="fundsSlider"/s)
  edit('budget','2345.67')
  assert.equal(el.qty.value,'200')
  assert.equal(el.fundsSlider.value,'2346')
  assert.equal(submit.disabled,false)
  assert.match(get('#estimate').innerHTML,/2,005\.00 CNY/)
  edit('limitPrice','13')
  assert.equal(el.budget.value,'2345.67')
  assert.equal(el.qty.value,'100')
  assert.match(get('#estimate').innerHTML,/1,305\.00 CNY/)
  const order=await send()
  assert.equal(order.qty,100)
  assert.equal('protectionPrice' in order,false)
  assert.equal(order.fundBudget,'2345.670000000000')
})

test('金额必须为正数，最多两位小数，不能超出余额或不足一个交易单位',async t=>{
  const {el,edit,send,submit}=await ticket(t,'sh600000',cn)
  for(const [amount,expected] of [['-1',/金额/],['1.111',/两位/],['10000.01',/超过/],
    ['1004.99',/不足/],['0',/增加/],['1e3',/金额/],['',/金额/]]){
    edit('budget',amount)
    assert.equal(el.budget.value,amount)
    assert.equal(submit.disabled,true)
    assert.match(get('#funds-note').textContent,expected)
    assert.equal(await send(),undefined)
  }
  edit('budget','1005.')
  assert.equal(el.qty.value,'100')
  assert.equal(el.budget.error,'')
  assert.equal(submit.disabled,false)
})

test('比例按可用资金计算，价格与余额变化后保留比例，提交精确预算',async t=>{
  const {el,edit,fraction,state,refresh,send,submit}=await ticket(t,'sh600000',{...cn,available:9500})
  edit('fundsSlider',0)
  assert.equal(submit.disabled,true)
  fraction(.5)
  assert.equal(el.fundsSlider.value,'5000')
  assert.equal(el.budget.value,'4750.00')
  assert.equal(el.qty.value,'400')
  edit('limitPrice','9.5')
  assert.equal(el.qty.value,'400')
  edit('limitPrice','9.49')
  assert.equal(el.qty.value,'500')
  state.wallets.CN.availableExact='19000.000000000002'
  state.wallets.CN.available=19000
  await refresh()
  assert.equal(el.budget.value,'9500.00')
  assert.equal(el.qty.value,'1000')
  assert.equal(el.fundsSlider.value,'5000')
  assert.equal((await send()).fundBudget,'9500.000000000001')
})

test('数量优先时反推资金和滑条，改价不改数量，提交不携带旧预算',async t=>{
  const {el,edit,send,refresh}=await ticket(t,'sh600000',cn)
  edit('budget','9500.00')
  edit('qty',300)
  assert.equal(el.budget.value,'3005.00')
  assert.equal(el.fundsSlider.value,'3005')
  edit('type','market')
  await refresh(22)
  assert.equal(el.qty.value,'300')
  assert.equal(el.budget.value,'6671.00')
  assert.equal(el.fundsSlider.value,'6671')
  const order=await send()
  assert.equal(order.qty,300)
  assert.equal(order.protectionPrice,'22.22000000')
  assert.equal('limitPrice' in order,false)
  assert.equal('fundBudget' in order,false)
})

test('卖平按可平数量的比例计算，忽略可用现金，切回买入不带入旧预算',async t=>{
  const {el,edit,fraction,send,submit}=await ticket(t,'sh600000',{
    ...cn,position:{side:'long',available:700,qty:1000}})
  edit('budget','6500')
  edit('side','sell')
  assert.equal(get('#budget-row').hidden,true)
  assert.equal(el.budget.disabled,true)
  fraction(.75)
  assert.equal(el.qty.value,'500')
  assert.match(get('#estimate').innerHTML,/500 股/)
  edit('qty',800)
  assert.equal(submit.disabled,true)
  edit('side','buy')
  assert.equal(el.qty.value,'100')
  assert.equal(el.budget.value,'1005.00')
  assert.equal(el.budget.disabled,false)
  assert.equal('fundBudget' in await send(),false)
})

test('微型比特币合约按保证金和合约乘数计算，改杠杆或最新价不修改预算',async t=>{
  const {el,edit,send,refresh,html,submit}=await ticket(t,'USFUT_MBT')
  assert.match(html,/保证金预算.*name="fundsSlider".*name="slider"/s)
  edit('budget','2280.00')
  edit('slider',2500)
  assert.equal(el.leverage.value,'10')
  assert.equal(el.qty.value,'2')
  edit('leverage','')
  assert.equal(submit.disabled,true)
  edit('leverage',20)
  assert.equal(el.qty.value,'4')
  edit('type','market')
  await refresh(90000)
  assert.equal(el.budget.value,'2280.00')
  assert.equal(el.qty.value,'5')
  assert.match(get('#funds-note').textContent,/实际以成交价为准/)
  const order=await send()
  assert.equal(order.fundBudget,'2280.000000000000')
  assert.equal(order.leverage,20)
})

test('卖开按限价与当前价中的高价估算，买平仅按持仓数量提交',async t=>{
  const {el,edit,fraction,refresh,send}=await ticket(t,'USFUT_MBT',{
    side:'short',position:{side:'short',leverage:10,available:3}})
  edit('limitPrice',80000)
  edit('budget','4006.00')
  assert.equal(el.qty.value,'4')
  await refresh(125000)
  assert.equal(el.qty.value,'3')
  assert.match(get('#estimate').innerHTML,/3,754\.50 USD/)
  edit('side','cover')
  fraction(.5)
  assert.equal(el.qty.value,'1')
  const order=await send()
  assert.equal(order.side,'cover')
  assert.equal('fundBudget' in order,false)
})

test('七个市场按未加杠杆的成交额或合约数计费，最低费和卖出加收不叠加',()=>{
  const expectations={
    CN:['6.00','16.00'],US:['2.00','2.00'],HK:['16.00','16.00'],
    CNOPT:['4.00','4.00'],CNFUT:['6.00','6.00'],USOPT:['1.30','1.30'],USFUT:['3.00','3.00']
  }
  for(const [market,[buy,sell]] of Object.entries(expectations)){
    const c=costs[market]
    assert.equal(feeFor(c,'buy',20000,2),buy)
    assert.equal(feeFor(c,'sell',20000,2),sell)
    assert.equal(feeFor(c,'short',20000,2),sell)
    assert.equal(feeFor(c,'cover',20000,2),buy)
    assert.equal(feeFor(c,'buy',0,0),'0.00')
  }
  assert.equal(feeFor(costs.US,'buy','5050',1),'0.51')
  assert.equal(feeFor(costs.CN,'sell','100',100),'5.00')
  const before=sizeOrder('304.99',10,100,10,1,'percent',10000,costs.CNOPT,'short')
  assert.deepEqual([before.qty,before.frozen,before.fee],[2,'204.00','4.00'])
  const at=sizeOrder('306.00',10,100,10,1,'percent',10000,costs.CNOPT,'short')
  assert.deepEqual([at.qty,at.frozen,at.fee],[3,'306.00','6.00'])
})

test('市价保护向参考价收窄到八位，限价滑点不越界，未触价只按限价估算',()=>{
  assert.deepEqual(executionTerms(costs.USOPT,'buy','market','1.00000001'),
    {basis:'1.03000001',protection:'1.03000001',estimated:'1.00050001'})
  assert.deepEqual(executionTerms(costs.USOPT,'short','market','1.00000001'),
    {basis:'1.00000001',protection:'0.97000001',estimated:'0.99950001'})
  assert.equal(executionTerms(costs.US,'buy','market',1e9).protection,'1000000000.00000000')
  assert.equal(executionTerms(costs.US,'sell','market',1e-8).protection,'0.00000001')
  for(const [side,limit,impact] of [['buy',10.001,'0.10'],['cover',9,'0.00'],['short',9.999,'0.10'],['sell',11,'0.00']]){
    const terms=executionTerms(costs.HK,side,'limit',10,limit)
    assert.equal(terms.estimated,limit.toFixed(8))
    assert.equal(costPreview(costs.HK,side,'limit',10,terms,1,100).slippage,Number(impact).toFixed(8))
  }
  const terms=executionTerms(costs.US,'buy','market',1)
  assert.equal(costPreview(costs.US,'buy','market',1,terms,1,1).slippage,'0.00010000')
})

test('市价保护随报价更新，手填后保留，越界阻止提交，恢复自动后提交页面的保护价',async t=>{
  const {el,edit,submit,send,refresh}=await ticket(t,'sh600000',cn)
  edit('limitPrice',15)
  edit('type','market')
  assert.equal(el.protectionPrice.placeholder,'10.1')
  assert.equal(el.limitPrice.disabled,true)
  assert.match(get('#cost-preview').innerHTML,/10\.001.*0\.10.*5\.00/)
  for(const raw of ['1e1','9.99','0','10.000000001','0.0','1000000001']){
    edit('protectionPrice',raw)
    assert.equal(submit.disabled,true)
    assert.equal(await send(),undefined)
  }
  edit('protectionPrice','10')
  assert.match(get('#price-condition').textContent,/越价/)
  edit('protectionPrice','10.2')
  await refresh(10.1)
  assert.equal(el.budget.value,'1025.00')
  assert.equal(el.protectionPrice.value,'10.2')
  edit('type','limit')
  assert.equal(el.limitPrice.value,'15')
  edit('type','market')
  await refresh(10.3)
  assert.equal(submit.disabled,true)
  get('#auto-protection').onclick()
  assert.equal(el.protectionPrice.placeholder,'10.403')
  assert.equal(submit.disabled,false)
  assert.equal((await send()).protectionPrice,'10.40300000')
})

test('卖出保护价和手续费独立校验，买入的保护价不沿用到卖出',async t=>{
  const {el,edit,submit,send}=await ticket(t,'sh600000',{...cn,
    position:{side:'long',available:1000,qty:1000}})
  edit('type','market')
  edit('protectionPrice','11')
  edit('side','sell')
  assert.equal(el.protectionPrice.value,'')
  assert.equal(el.protectionPrice.placeholder,'9.9')
  edit('protectionPrice','10.01')
  assert.equal(submit.disabled,true)
  edit('protectionPrice','9.997')
  edit('qty',1000)
  assert.match(get('#cost-preview').innerHTML,/9\.999.*1\.00.*8\.00/)
  assert.match(get('#cost-rule').textContent,/0\.08%/)
  assert.equal((await send()).protectionPrice,'9.99700000')
})

test('Agent 买入按照 1% 保护和 1 倍杠杆计算最小含费预算',()=>{
  const cfg={costs:costs.USOPT,lot:1}
  const quote={price:1.5,multiplier:100}
  const estimate=agentBuyEstimate(cfg,quote,'152.14')
  assert.deepEqual([estimate.maximum,estimate.frozen,estimate.fee],[0,'152.15','0.65'])
  assert.equal(agentBuyEstimate(cfg,quote,'152.15').maximum,1)
})

test('历史委托按本单实际数据展示累计滑点、手续费、保护价与净盈亏',async t=>{
  await ticket(t,'sh600000',{...cn,orders:[
    {id:4,status:'filled',side:'buy',costVersion:1,type:'market',protectionPrice:10.1,rawPrice:10,
      fee:5,slippage:.1,price:10.001,filledQty:100,qty:100,realized:-5,leverage:1},
    {id:3,status:'filled',side:'buy',costVersion:0,type:'limit',limitPrice:10,realized:0,leverage:1}]})
  await tradeClick({dataset:{record:'4'}})
  assert.match(dialog.record,/保护价.*10\.1.*滑点前均价.*10\.001.*累计滑点.*0\.10 CNY.*已扣手续费.*5\.00 CNY.*本单净盈亏.*-5\.00 CNY/s)
  await tradeClick({dataset:{record:'3'}})
  assert.match(dialog.record,/沿用升级前规则/)
  assert.doesNotMatch(dialog.record,/已扣手续费/)
})
