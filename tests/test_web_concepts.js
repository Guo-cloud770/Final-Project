import {test} from 'node:test'
import assert from 'node:assert/strict'
globalThis.document={querySelector:()=>({addEventListener(){}})}
const {flowRanks,conceptPanel,conceptResults,boardDetails}=await import('../static/concepts.js')

const row=(name,id,flow,pct)=>({id,name,flow,inflow:1.1e9,outflow:2.2e9,pct})
const report={rows:[row('乙','301002',-3e8,6),row('甲','301001',7e8,-4),row('丙','301003',0,1)],
  snapshot:true,fetchedAt:'12:34',names:{301001:'甲',301002:'乙',301003:'丙',301004:'丁',881123:'壹'},
  industries:['881123'],industryReport:{rows:[row('壹','881123',-8e8,5)],fetchedAt:'12:30'}}
test('按资金正负和净额分别排榜，不按涨幅、不补零，也不单独固定板块',()=>{
  assert.deepEqual(flowRanks(report.rows,1).map(r=>r.name),['甲'])
  assert.deepEqual(flowRanks(report.rows,-1).map(r=>r.name),['乙'])
  const panel=conceptPanel(report)
  assert.match(panel,/净流入榜[\s\S]*甲[\s\S]*\+7.00亿[\s\S]*净流出榜[\s\S]*乙[\s\S]*-3.00亿/)
  assert.doesNotMatch(panel,/丙|丁|机器人|半导体/)
  assert.match(conceptPanel(report,'industry'),/壹/)
})
test('切换类别、搜索和净流出优先，缺报置底',()=>{
  const results=conceptResults(report,'','out')
  assert.ok(results.indexOf('壹')<results.indexOf('乙') && results.indexOf('甲')<results.indexOf('丁'))
  assert.doesNotMatch(conceptResults(report,'','in','concept'),/壹/)
  assert.match(conceptResults(report,'1004'),/丁/)
  assert.doesNotMatch(conceptResults(report,'壹'),/甲/)
})
test('详情沿用资金榜净额，成分股能跳转独立行情',()=>{
  const html=boardDetails({id:'301001',flow:13e8,kind:'概念',index:'881001',up:5,down:3,
    members:[{code:'600519',symbol:'sh600519',name:'<A>',price:30,pct:2}]},report)
  assert.match(html,/7.00亿/)
  assert.doesNotMatch(html,/13.00亿|<A>/)
  assert.match(html,/data-symbol="sh600519"/)
  assert.match(html,/历史快照/)
})
