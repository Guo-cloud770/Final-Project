import {app,icon,esc,color,num,price,sign,pct,compact,valid,star,label,tabs,refreshButton,modal,api,main,dialog,loading,empty} from './ui.js'
import {mergeQuote,pollQuotes} from './quote-poll.js'
import {turnover,sessionButton,showTurnover,timeStamp} from './schedule.js'
import {movePanel} from './moves.js'
import {conceptPanel,showConcept} from './concepts.js'
import {feedName,isUS,marketZone,sessionOf,stampOf} from './clock.js'

let mode='flow', boardGroup='concept', overview, overviewVersion
const groups={CN:'A股',HK:'港股',US:'美股'}
const waiting=d=>d.liveStatus==='loading'||d.liveStatus==='retry'
const bins=['≤-9%','-9~-7','-7~-5','-5~-3','-3~0','平盘','0~3','3~5','5~7','7~9','≥9%']
function spark(q,i){
  const values=Array.isArray(q.spark)?q.spark:[], positions=q.sparkPositions
  const timed=Array.isArray(positions)&&positions.length===values.length&&
    positions.every((t,j)=>Number.isFinite(t)&&t>=0&&t<=1&&(!j||t>=positions[j-1]))
  const indices=values.map((_,j)=>j).filter(j=>valid(values[j])&&typeof values[j]!=='boolean')
  if(!indices.length)return `<span class="spark spark-range"><small>最高　${price(q.high)}</small><small>最低　${price(q.low)}</small></span>`
  const list=indices.map(j=>+values[j]),lo=Math.min(...list),hi=Math.max(...list)
  const xs=indices.map((k,j)=>(172*(timed?positions[k]:j/Math.max(1,list.length-1))).toFixed(1))
  const scale=v=>hi===lo?40:69-((v-lo)/(hi-lo))*58
  const points=list.map((v,j)=>`${xs[j]} ${scale(v).toFixed(1)}`).join(' L')
  const x=xs.at(-1),y=scale(list.at(-1)).toFixed(1),ref=valid(q.prev)?Math.min(79,Math.max(4,scale(q.prev))):43
  return `<svg class="spark" viewBox="-8 0 188 82" preserveAspectRatio="none" aria-hidden="true">
  <defs><linearGradient id="s${i}" x1="0" y1="0" x2="0" y2="1"><stop stop-color="currentColor" stop-opacity=".22"/><stop offset="1" stop-color="currentColor" stop-opacity=".01"/></linearGradient></defs>
  <path d="M0 ${ref}H172" stroke="currentColor" opacity=".35" stroke-dasharray="3 4" fill="none"/>
  <path d="M${points} V82 H${xs[0]} Z" fill="url(#s${i})"/>
  <path d="M${points}" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"/>
  <circle cx="${x}" cy="${y}" r="7" fill="#1664e8" opacity=".19"/>
  <circle cx="${x}" cy="${y}" r="3.6" fill="#1664e8" stroke="#fff" stroke-width="1.4"/></svg>`
}
function indexCard(q,i){
  return `<button class="card index-card ${color(q.pct)}" data-symbol="${esc(q.symbol)}" title="${esc(feedName(q.source))} · ${timeStamp(q)}">
    <span class="idx-name row">${esc(q.name)} ${icon('chevron',14)}<small>${esc(stampOf(q)?.slice(5,16))}</small></span>
    <strong>${price(q.price)}</strong>
    <span class="delta">${sign(q.change)} <b>${pct(q.pct)}</b></span>
    ${spark(q,i)}
  </button>`
}
function breadth(d){
  const total=d.up+d.down+d.flat,distribution=d.distribution||[],peak=Math.max(...distribution,1)
  return `<section class="card panel breadth">
    <div class="between panel-title"><h2>${icon('bars')}涨跌分布</h2><span class="caption">${d.market==='CN'?'沪深京':'交易'}样本 · ${num(total,0)} 只</span></div>
    <div class="between counts"><span class="up">上涨 <b>${num(d.up,0)}</b></span><span class="flat">平盘 <b>${num(d.flat,0)}</b></span><span class="down">下跌 <b>${num(d.down,0)}</b></span></div>
    <div class="ratio">${['up','flat','down'].map(k=>`<i class="${k}" style="flex:${d[k]}"></i>`).join('')}</div>
    <div class="dist">${distribution.map((count,i)=>`<div class="bin ${i>5?'up':i===5?'flat':'down'}" title="${bins[i]} · ${count} 只"><span>${count}</span><i style="height:${Math.max(count?2:0,70*count/peak)}%"></i><small>${bins[i]}</small></div>`).join('')}</div>
    ${turnover(d)}
  </section>`
}
function pendingSummary(d){
  const retry=d.liveStatus==='retry'
  const message=d.liveMessage||(retry?'行情暂未返回，正在重试…':'正在联网获取'+groups[d.market]+'行情…')
  return `<section class="card panel overview-pending${d.sectors.length?'':' wide-row'}">
    <div class="row" role="status"><span class="spinner" aria-hidden="true"></span><span>${esc(message)}</span>
      ${retry?'<button class="link" data-refresh>立即刷新</button>':''}</div>
    ${d.comparison?turnover(d):''}
  </section>`
}
export function turnoverDetails(){showTurnover(overview)}
export function showBoard(id){return showConcept(overview?.concepts,id)}
export function switchBoards(group){
  boardGroup=group
  main.querySelector('.concept-panel').outerHTML=conceptPanel(overview.concepts,group)
}
function sectorTime(d){
  if(d.sectorAsOf)return '样本最晚报价 '+timeStamp({market:d.market,session:d.session,asof:d.sectorAsOf,beijingAsOf:d.sectorBeijingAsOf})
  if(d.sectorFetchedAt)return '发布时刻未提供 · 北京时间 '+esc(d.sectorFetchedAt)+' 采集'
  return '数据时间未提供'
}
function sectors(d){
  const list=d.sectors.filter(s=>valid(s[mode]))
  const sorted=list.slice().sort((a,b)=>b[mode]-a[mode])
  // Include both ends of the range so the map exposes leaders and laggards.
  const shown=sorted.length>9?[...sorted.slice(0,5),...sorted.slice(-4)]:sorted
  const max=Math.max(.001,...shown.map(s=>Math.abs(s[mode])))
  return `<div class="between panel-title"><h2>${icon('grid',19)}板块热力图</h2>${tabs({pct:'涨跌幅',flow:'资金流向'},mode,'heat','segments mini')}</div>
   ${shown.length?`<div class="heat h-${shown.length}">${shown.map((s,i)=>{
     const v=s[mode], alpha=.6+.4*Math.sqrt(Math.abs(v)/max)
     const fill=v>0?'227,59,76':v<0?'0,158,114':'112,128,152'
     return `<button data-sector="${d.sectors.indexOf(s)}" title="${esc(s.name)} · ${pct(s.pct)} · 净流入 ${compact(s.flow)}" style="background:rgba(${fill},${alpha})"><b>${esc(s.name)}</b><span>${mode==='pct'?pct(v):(v>0?'+':'')+compact(v,1)}</span></button>`
   }).join('')}</div>`:empty(mode==='flow'?'当前市场未提供可核验的板块资金流':'暂无板块数据')}
   <div class="between heat-foot"><span class="caption">${esc(d.sectorSource)}<br>${sectorTime(d)}</span><button class="link" data-sectors>全部板块 ${icon('chevron',14)}</button></div>`
}
export function showSectors(i){
  const d=overview
  if(d.concepts){
    const id=i!=null?d.concepts.industries.find(code=>d.concepts.names[code]===d.sectors[i]?.name):null
    if(id||i==null)return showBoard(id)
  }
  const rows=i!=null?[d.sectors[i]]:d.sectors.slice().sort((a,b)=>b[mode]-a[mode])
  modal(i!=null?rows[0].name:'板块行情',`<div class="caption">${esc(d.sectorSource)}<br>${sectorTime(d)}</div>
    <div class="sector-row caption"><span>板块</span><span>涨跌幅</span><span>资金净流入 (${app.config[d.market]?.currency||''})</span></div>
    ${rows.map(s=>`<div class="sector-row"><b>${esc(s.name)}</b><b class="${color(s.pct)}">${pct(s.pct)}</b><b class="${color(s.flow)}">${s.flow>0?'+':''}${compact(s.flow)}</b></div>`).join('')}
    ${i!=null?'<button class="btn full" data-sectors>查看全部板块</button>':''}`)
}
export function changeHeat(value){
  mode=value
  document.querySelector('.sector-panel').innerHTML=sectors(overview)
}
function ranking(d,isUp,full=false){
  const list=d[isUp?'gainers':'losers']
  return `<section class="${full?'':'card panel'} ranking">
    ${full?'':`<div class="between panel-title"><h2 class="${isUp?'rise':'fall'}">${icon(isUp?'rise':'fall',21)}${isUp?'涨幅榜':'跌幅榜'}</h2>${list.length>5?`<button class="muted row" data-rank="${isUp?1:0}">更多 ${icon('chevron',15)}</button>`:`<span class="caption">TOP ${list.length}</span>`}</div>`}
    <div class="caption rank-time">${esc(feedName(d.source))} · 样本最晚报价 ${timeStamp(d)}</div>
    <div class="rank-row caption"><span>名称 / 代码</span><span>最新价</span><span>涨跌幅</span><span>成交额</span><span>自选</span></div>
    ${list.slice(0,full?list.length:5).map((q,i)=>`<div class="rank-row"><button class="row" data-symbol="${esc(q.symbol)}"><i>${String(i+1).padStart(2,'0')}</i>${label(q)}</button><span class="${color(q.pct)}">${price(q.price)}</span><b class="${color(q.pct)}">${pct(q.pct)}</b><span>${compact(q.amount)}</span>${star(q.symbol)}</div>`).join('')}
  </section>`
}
export function showRanking(up){modal(groups[overview.market]+(up?'涨幅榜':'跌幅榜'),ranking(overview,up,true),'wide')}
function globalIndices(d){
  return `<section class="card panel globals"><div class="between"><h2>${icon('globe')}全球指数</h2><span class="caption">美国指数按北京时间显示</span></div><div class="global-list">${d.globalIndices.map(q=>{
    const s=sessionOf(q)
    const state=s?esc(s.state==='holiday'?s.reason+'休市':s.label)+' · ':''
    return `<button data-symbol="${esc(q.symbol)}" title="${esc(feedName(q.source))} · ${timeStamp(q)}"><span>${esc(q.name)}</span><span class="${color(q.pct)}">${price(q.price)}</span><b class="${color(q.pct)}">${pct(q.pct)}</b><small>${state}${isUS(q)?timeStamp(q):esc(stampOf(q))}</small></button>`
  }).join('')}</div></section>`
}
function header(d){
  const old=d?.asof&&d.session?.lastSession&&d.asof.slice(0,10)<d.session.lastSession
  return `<div class="page-head between home-head"><div class="row head-group"><h1>市场总览</h1>${tabs(groups,app.market,'market','market-tabs')}</div>
    <div class="row update">${d?`<div class="market-time">${sessionButton(app.market,sessionOf(d))}
      ${d.asof?`<span class="caption ${old?'old-data':''}">${old?'较早快照':'行情日期'}　${esc(stampOf(d)?.slice(0,10))} · ${esc(marketZone(d))} · ${esc(feedName(d.source))}</span>`:''}</div>`:''}${refreshButton()}</div></div>`
}
// Retain overview-only fields (including the sampled sparkline). The quote
// endpoint updates index values, never the breadth or turnover totals.
function syncIndices(d,updates){
  let changed=false
  for(const list of [d.indices,d.globalIndices]){
    for(const [i,q] of list.entries()){
      if(d.liveStatus&&updates[q.symbol]?.snapshot)continue
      const next=mergeQuote(q,updates[q.symbol])
      if(next===q)continue
      if(next.asof!==q.asof||next.price!==q.price||next.pct!==q.pct||
          sessionOf(q)?.label!==sessionOf(next)?.label)changed=true
      list[i]={...q,...next,spark:q.spark,sparkPositions:q.sparkPositions}
    }
  }
  return changed
}

export function pollIndices(){
  if(!['CN','US'].includes(app.market))return
  return pollQuotes({api,fastOnly:()=>true,paused:()=>dialog.open,
    items:()=>overview.indices.filter(q=>q.symbol).map(q=>({...q,market:'INDEX',
      session:q.session||overview.session,beijingSession:q.beijingSession||overview.beijingSession})),
    receive:updates=>{
      if(!syncIndices(overview,updates))return
      if(overview.indices.length)main.querySelector('.index-grid').innerHTML=overview.indices.map(indexCard).join('')
      if(overview.globalIndices.length)main.querySelector('.globals').outerHTML=globalIndices(overview)
    }})
}

// The two rankings may arrive separately on the first online refresh.
function boards(report){
  const rows=report?.rows||[],industry=report?.industryReport?.rows||[]
  if(!rows.length&&!industry.length)return null
  const names=report.names||Object.fromEntries([...rows,...industry].map(r=>[r.id,r.name]))
  return {...report,rows,names,industries:report.industries||industry.map(r=>r.id),
    industryReport:{...report.industryReport,rows:industry}}
}

export async function renderHome(quiet=false,active=()=>true){
  const id=app.version,group=app.market
  if(!quiet) main.innerHTML=header()+loading('正在获取市场数据…')
  const d=await api('/api/overview?market='+group)
  if(!active()||id!==app.version||app.route!=='home'||group!==app.market)return
  d.indices??=[]
  d.globalIndices??=[]
  d.sectors??=[]
  d.concepts=boards(d.concepts)
  if(overviewVersion===id&&overview?.market===group){
    const newer=overview.indices.filter(q=>d.indices.some(row=>row.symbol===q.symbol&&row.asof<q.asof))
    syncIndices(d,Object.fromEntries(newer.map(q=>[q.symbol,q])))
  }
  overviewVersion=id
  if(overview?.market!==group)mode=group==='CN'?'flow':'pct'
  overview=d
  const pending=waiting(d)
  const selected=d.concepts?.rows.length===0?'industry':!d.concepts?.industryReport.rows.length?'concept':boardGroup
  main.innerHTML=header(d)+`
  ${d.indices.length?`<div class="index-grid">${d.indices.map(indexCard).join('')}</div>`:''}
  <div class="two-grid">${pending?pendingSummary(d):breadth(d)}
    ${!pending||d.sectors.length?`<section class="card panel sector-panel">${sectors(d)}</section>`:''}
    ${group==='CN'?conceptPanel(d.concepts,selected):''}
    ${pending?'':movePanel(d.moves,d)+ranking(d,true)+ranking(d,false)}
  </div>${d.globalIndices.length?globalIndices(d):''}
  ${pending?'':`<p class="caption foot-note">美股报价按北京时间显示，其他市场按当地时间显示 · 统计分批更新，可能延迟 · ${esc(d.volumeSource)} · 金额以当地货币计</p>`}`
  return d
}

// One timer per mounted overview. Schedule only after the last request has
// settled, and discard responses from an abandoned market or route.
export function mountHome(quiet=false){
  const id=app.version,group=app.market
  let stopped=false,loaded=false,timer,stopIndices,backoff=0
  const active=()=>!stopped&&id===app.version&&app.route==='home'&&app.market===group
  async function refresh(){
    if(!active())return
    if(document.hidden||dialog.open){
      timer=setTimeout(refresh,2000)
      return
    }
    try{
      const data=await renderHome(quiet||loaded,active)
      if(!active()||!data)return
      if(!loaded)stopIndices=pollIndices()
      loaded=true
      backoff=0
      timer=setTimeout(refresh,waiting(data)?2000:10000)
    }catch(error){
      if(!active())return
      if(!loaded)main.innerHTML=header()+empty(error.message,'<button class="btn" data-refresh>重试</button>','info')
      backoff=Math.min(30000,backoff*2||2000)
      timer=setTimeout(refresh,backoff)
    }
  }
  refresh()
  return ()=>{
    stopped=true
    clearTimeout(timer)
    stopIndices?.()
  }
}
