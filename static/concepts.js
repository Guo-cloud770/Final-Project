import {api, color, compact, dialog, empty, esc, icon, loading, modal, num, pct, price, star, tabs, valid} from './ui.js'

function source(report) {
  const stamp=report.fetchedAt ? '北京时间 '+esc(report.fetchedAt)+' 采集' : '采集时间未知'
  return '<div class="caption concept-source">同花顺 · '+(report.snapshot?'历史快照 · ':'')+stamp+' · 未提供行情发布时间</div>'
}

const net=value=>valid(value)?(value>0?'+':'')+num(value/1e8)+'亿':'—'
const types={concept:'概念',industry:'行业'}

export function flowRanks(rows,direction) {
  return rows.filter(r=>valid(r.flow)&&direction*r.flow>0).sort((a,b)=>direction*(b.flow-a.flow))
}

export function conceptPanel(report,group='concept') {
  if(!report)return ''
  const selected=group==='industry'?report.industryReport:report
  const side=direction=>{
    const list=flowRanks(selected.rows,direction)
    return `<div class="fund-side">
      <div class="between"><h3 class="${direction>0?'up':'down'}">${direction>0?'净流入':'净流出'}榜</h3><small>${list.length} 个板块</small></div>
      ${list.slice(0,3).map((r,i)=>`<button data-concept="${esc(r.id)}">
        <i>0${i+1}</i><b title="${esc(r.name)}">${esc(r.name)}</b>
        <span class="${color(r.pct)}">${pct(r.pct)}</span>
        <strong class="${color(r.flow)}">${net(r.flow)}</strong></button>`).join('')||'<div class="caption">暂无对应数据</div>'}
    </div>`
  }
  return `<section class="card panel concept-panel">
    <div class="between panel-title"><h2>${icon('grid',19)}板块资金榜</h2>
      ${tabs(types,group,'boardgroup','segments mini')}
      <button class="link" data-concepts>${icon('search',15)} 全部板块 ${icon('chevron',14)}</button></div>
    <div class="concept-ranks">${side(1)}${side(-1)}</div>
    <div class="caption">按当日资金净额排名 · ${selected.rows.length} 个${types[group]}板块有数据</div>
    ${source(selected)}
  </section>`
}

export function conceptResults(report,query='',sort='in',group='all') {
  const text=query.trim().toLowerCase()
  const ranked=new Map([...report.rows,...report.industryReport.rows].map(r=>[r.id,r]))
  const industries=new Set(report.industries)
  const rows=Object.entries(report.names).filter(([id,name])=>
    (group==='all'||(group==='industry')===industries.has(id))&&
    (id.includes(text)||name.toLowerCase().includes(text))
  ).map(([id,name])=>ranked.get(id)??{id,name})
  const field=sort==='pct'?'pct':'flow'
  rows.sort((a,b)=>Number(valid(b[field]))-Number(valid(a[field]))||
    (sort==='out'?-1:1)*((b[field]??0)-(a[field]??0))||a.name.localeCompare(b.name,'zh-CN'))
  if(!rows.length)return empty('没有匹配的板块')
  const amount=value=>valid(value)?num(value/1e8):'—'
  return `<div class="caption">共 ${rows.length} 个板块 · 金额单位为亿元 · 缺报项排在最后</div>
    <div class="concept-grid caption"><span>板块 / 代码</span><span>涨跌幅</span><span>净额</span><span>流入</span><span>流出</span></div>
    ${rows.map(r=>`<button class="concept-grid" data-concept="${esc(r.id)}">
      <span><b>${esc(r.name)}</b><small>${industries.has(r.id)?'行业':'概念'} · ${esc(r.id)}</small></span>
      <span class="${color(r.pct)}">${pct(r.pct)}</span>
      <b class="${color(r.flow)}">${amount(r.flow)}</b>
      <span>${amount(r.inflow)}</span><span>${amount(r.outflow)}</span>
    </button>`).join('')}`
}

function directory(report,query='',sort='in',group='all') {
  modal('板块资金榜',`<div class="concept-list">
    <input type="search" placeholder="搜索板块名称或代码" aria-label="搜索板块" maxlength="50">
    <div class="concept-controls"></div>
    <div class="concept-dates"></div>
    <div class="concept-results"></div></div>`,'wide')
  const panel=dialog.querySelector('.concept-list')
  const input=panel.querySelector('input'), results=panel.querySelector('.concept-results')
  input.value=query
  const render=()=>{
    panel.querySelector('.concept-controls').innerHTML=
      tabs({all:'全部',...types},group,'kind','segments mini')+
      tabs({in:'净流入',out:'净流出',pct:'涨跌幅'},sort,'order','segments mini')
    panel.querySelector('.concept-dates').innerHTML=
      (group==='industry'?'':'<div>概念'+source(report)+'</div>')+
      (group==='concept'?'':'<div>行业'+source(report.industryReport)+'</div>')
    results.innerHTML=conceptResults(report,input.value,sort,group)
  }
  input.oninput=render
  panel.onclick=e=>{
    const target=e.target.closest('button')?.dataset
    if(!target)return
    e.stopPropagation()
    if(target.order||target.kind){sort=target.order||sort; group=target.kind||group; render()}
    else if(target.concept){
      const scroll=dialog.scrollTop
      openBoard(report,target.concept,()=>{
        directory(report,input.value,sort,group)
        dialog.scrollTop=scroll
      })
    }
  }
  render()
}

export function boardDetails(board,report) {
  const ranking=report.industries.includes(board.id)?report.industryReport:report
  const selected=ranking.rows.find(row=>row.id===board.id)
  return `<div class="concept-dates"><div>资金榜${source(ranking)}</div><div>成分股${source(board)}</div></div>
    <div class="board-metrics">
      <span>${esc(board.kind)}指数 · ${esc(board.index)}<b class="${color(board.pct)}">${pct(board.pct)}</b></span>
      <span>当日资金榜净额<b class="${color(selected?.flow)}">${net(selected?.flow)}</b></span>
      <span>成交额<b>${compact(board.amount)}</b></span>
    </div>
    <div class="between"><h3>成分股涨幅榜</h3><span class="caption"><b class="up">上涨 ${board.up??'—'}</b>　<b class="down">下跌 ${board.down??'—'}</b></span></div>
    <p class="caption">公开页展示 ${board.members.length} 只成分股，点击个股查看最新行情。</p>
    <div class="board-stock caption"><span>名称 / 代码</span><span>价格</span><span>涨跌幅</span><span>自选</span></div>
    ${board.members.map(m=>`<div class="board-stock">
      <button ${m.symbol?'data-symbol="'+esc(m.symbol)+'"':'disabled'}><span><b>${esc(m.name)}</b><small>${esc(m.code)}</small></span>
        <span class="${color(m.pct)}">${price(m.price)}</span><b class="${color(m.pct)}">${pct(m.pct)}</b></button>
      ${m.symbol?star(m.symbol):'<small>—</small>'}
    </div>`).join('')}`
}

async function openBoard(report,id,back=()=>directory(report)) {
  if(!Object.hasOwn(report.names,id))return
  modal(report.names[id],'<button class="link board-back">'+icon('back',15)+' 全部板块</button><div class="board-content">'+loading('正在获取成分股…')+'</div>','wide')
  const view=dialog.querySelector('.board-content')
  dialog.querySelector('.board-back').onclick=back
  try{
    const result=await api('/api/concept?id='+encodeURIComponent(id))
    if(view.isConnected&&dialog.open&&result.id===id)view.innerHTML=boardDetails(result,report)
  }catch(error){
    if(view.isConnected&&dialog.open)view.innerHTML=empty(error.message,'<button class="btn" data-concept="'+esc(id)+'">重试</button>')
  }
}

export function showConcept(report,id) {
  if(report)return id?openBoard(report,id):directory(report)
}
