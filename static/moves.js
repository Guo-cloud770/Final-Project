import {api,dialog,esc,icon,marketName,modal} from './ui.js'
import {feedName,marketZone,stampOf} from './clock.js'

const panels = new Map()
function entry(item){
  const tone=['up','down'].includes(item.tone)?item.tone:''
  return `<div class="move-line">
    <div><b class="tag ${tone}">${esc(item.label)}</b>${item.time?`<time>${esc(item.time)}</time>`:''}</div>
    <p>${esc(item.text)}</p>
  </div>`
}
export function movePanel(report,q){
  if(!report||!q)return ''
  const single=!!q.symbol, key=single?'symbol':'market'
  const title=single?'异动解读':'大盘异动解读'
  const name=single?q.name:marketName(q.market)
  const stamp=[report.zone||marketZone(q),report.asof||stampOf(q)].filter(Boolean).join(' ')
  const items=report.items||[]
  panels.set(key,{report,stamp,name,subject:q.symbol||q.market,market:q.market,source:feedName(q.source)})
  return `<section class="card panel move-panel">
    <div class="move-head">
      <h2>${icon('pulse',21)}${title}</h2>
      <span class="caption">${esc(stamp)}</span>
      <button data-moves="${key}" class="link">全部解读 ${icon('chevron',15)}</button>
    </div>
    <h3>${esc(report.title)}</h3>
    ${items.length?`<div class="move-highlights">${items.slice(0,2).map(entry).join('')}</div>`:''}
  </section>`
}
export async function showMoves(key){
  const panel=panels.get(key)
  if(!panel)return
  const {report,stamp,name,source,subject,market}=panel
  modal(name+' · 异动解读',`<article class="move-detail">
    <div class="move-summary"><h3>${esc(report.title)}</h3>
      <p class="caption">${esc(stamp)} · ${esc(source)}</p>
    </div>
    <div class="move-list">${(report.items||[]).map(entry).join('')}</div>
    <h3>判断依据</h3>
    <p class="move-explain">${esc(report.rules)} 行情只能说明价格、成交量和市场表现的变化，具体原因仍需核实。</p>
    <section class="move-context"></section>
  </article>`,'wide')
  const host=dialog.querySelector('.move-context')
  const cnIndex=market==='INDEX'&&/^(sh|sz)/.test(subject)
  if(!report.asof || (market!=='CN'&&!cnIndex))return
  const date=report.asof.slice(0,10)
  const query=new URLSearchParams({subject:cnIndex?'CN':subject,date})
  host.innerHTML='<p class="caption">正在核对公开信息…</p>'
  try{
    const result=await api('/api/context?'+query)
    if(!dialog.open||!host.isConnected)return
    const rows=result.items||[]
    host.innerHTML=`<h3>${key==='symbol'&&!cnIndex?'截至行情日的近 7 日公告':'同日市场资讯'}</h3>
      <p class="caption">${esc(result.source)} · 仅提供发布日，无法确认与异动的先后顺序</p>
      ${rows.length?rows.map(item=>`<a class="move-story" href="${esc(item.url)}" target="_blank" rel="noreferrer noopener"><span>${esc(item.title)}</span><time>${esc(item.time)}</time>${icon('external',15)}</a>`).join(''):`<p class="move-explain">${esc(result.status||'暂未找到可核实的对应记录。')}</p>`}`
  }catch{
    if(host.isConnected)host.innerHTML='<p class="caption">同日公开信息暂时无法获取。</p>'
  }
}
