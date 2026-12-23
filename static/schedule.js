import {esc,icon,modal,marketName,api,dialog,loading,empty,num,sign,pct,color,valid} from './ui.js'
import {feedName,isUS,marketZone,sessionOf,stampOf} from './clock.js'

const weekdays='日一二三四五六'
const localDay=stamp=>stamp?.slice(0,10)||''
function when(stamp){
  if(!stamp)return ''
  const date=localDay(stamp)
  const day=weekdays[new Date(date+'T00:00:00Z').getUTCDay()]
  return esc(date.slice(5))+' 周'+day+' '+esc(stamp.slice(11,16))
}
function statusLabel(s){
  if(!s)return '日历待核实'
  const holiday=s.state==='holiday'&&s.reason&&!s.label.includes(s.reason)
  if(holiday)return s.reason+' · '+s.label
  return s.halfDay&&!s.label.includes('半日')?'半日市 · '+s.label:s.label
}
function opening(s){
  if(!s)return ''
  if(s.state==='open'){
    if(!s.close)return ''
    return '收盘 '+(localDay(s.close)===localDay(s.local)?esc(s.close.slice(11,16)):when(s.close))
  }
  if(s.nextOpen)return (s.state==='break'?'复市 ':s.state==='pre'?'开盘 ':'下次开盘 ')+when(s.nextOpen)
  return s.state==='unknown'?'交易时段待核实':'下次开盘待确认'
}
export function sessionBadge(s){
  if(!s)return ''
  return `<span class="market-badge state-${esc(s.state)}">${esc(statusLabel(s))}</span>`
}
export function sessionButton(market,s){
  if(!s)return ''
  return `<button class="session-button" data-calendar="${esc(market)}" title="查看${marketName(market)}交易日历">${sessionBadge(s)}<span>${opening(s)}</span>${icon('chevron',13)}</button>`
}
export function timeStamp(q){
  const stamp=stampOf(q)
  return stamp?esc(marketZone(q)+' '+stamp):'时间未提供'
}
export function activity(q,includeSession=false){
  if(!q?.asof)return '暂无有效报价'
  const s=sessionOf(q)
  const status=includeSession&&s?esc(statusLabel(s))+' · ':''
  return `<span class="price-time">${status}${timeStamp(q)}${q.snapshot?' · 快照':q.stale&&s?.state==='open'?' · 延迟':''}</span>`
}
export function calendarStrip(market,s){
  return s?`<div class="session-strip between">${sessionButton(market,s)}<span class="caption">${esc(s.zone)} ${esc(s.local.slice(0,10))}</span></div>`:''
}
export async function showCalendar(market){
  modal(marketName(market)+'交易日历',loading())
  const target=dialog.querySelector('.loading')
  try{
    const calendar=await api('/api/calendar?market='+encodeURIComponent(market))
    const s=sessionOf(calendar), days=calendar.days, us=isUS({market})
    if(!target.isConnected||!dialog.open)return
    const today=s.date||localDay(s.local)
    modal(marketName(market)+'交易日历',`<div class="session-summary">
      <div class="between">${sessionBadge(s)}<span>${esc(s.zone)} ${esc(s.local)}</span></div>
      <b>${opening(s)}</b>
      ${s.reason&&!statusLabel(s).includes(s.reason)?`<p>${esc(s.reason)}</p>`:''}
    </div>
    ${days.length?`<div class="cal-days">
      <div class="cal-day caption"><span>${us?'美股交易日':'日期'}</span><span>交易安排</span><span>时段 · ${esc(s.zone)}</span></div>
      ${days.map(d=>`<div class="cal-day cal-${esc(d.state)} ${d.date===today?'cal-today':''}">
        <span>${when(d.date)}</span><b>${esc(d.label)}${d.reason&&!d.label.includes(d.reason)?`<small>${esc(d.reason)}</small>`:''}</b>
        <span class="cal-hours">${((us?d.beijingHours:d.hours)||'—').split(' / ').map(part=>`<i>${esc(part)}</i>`).join('')}</span>
      </div>`).join('')}</div>`:''}
      <p class="caption calendar-note">${us?'日期为所属交易日，时段按北京时间显示，次日指北京时间的下一天。':'按交易所当地日期显示。'}节假日、周末和半日市按已公布的安排标记，临时停市和个别合约时段请以交易所公告为准。超出日历覆盖范围时显示待核实。</p>`,'wide')
  }catch(e){if(target.isConnected)target.outerHTML=empty(e.message)}
}

const hundredMillion=x=>valid(x)?num(x/1e8):'—'
const delta=x=>valid(x)?sign(x/1e8):'—'
const samples={CN:'沪深京样本',HK:'港股样本',US:'美股样本'}
const currency={CN:'元',HK:'港元',US:'美元'}
function changeText(diff,unit){
  if(!valid(diff))return ''
  if(diff===0)return '与上日持平'
  const magnitude=Math.abs(diff)
  const size=magnitude<1e6?'不足 0.01':hundredMillion(magnitude)
  return (diff>0?'放量 ':'缩量 ')+size+' '+unit
}
function compare(d){
  const c=d.comparison
  // Index totals can arrive before the full-market breadth sample. Keep
  // their own timestamp and don't assign it to the still-loading sample.
  const stamp=d.asof||(['loading','retry'].includes(d.liveStatus)?c?.asof:null)
  if(!c||c.date!==localDay(stamp)||c.date<=c.prevDate)return null
  if(!isUS(d))return c
  return {...c,
    asof:stampOf({market:d.market,asof:c.asof,beijingAsOf:c.beijingAsOf}),
    prevAsOf:stampOf({market:d.market,asof:c.prevAsOf,beijingAsOf:c.beijingPrevAsOf})}
}
export function turnover(d){
  const c=compare(d), metrics=c||d
  const scope=c?(c.sampleCount?c.sampleCount+' 只同样本':'沪深两市'):samples[d.market]
  const title=c?`${scope} · ${isUS(d)?'交易日 ':''}${c.date.slice(5)} 较 ${c.prevDate.slice(5)} ${c.intraday?c.asof.slice(11,16)+' 同期':'收盘'}`:`${scope} · ${stampOf(d)?.slice(5,16)||'时间未提供'}`
  function item(label,key,unit){
    const value=metrics[key], diff=c?.[key+'Delta'], change=c?.[key+'Pct']
    return `<span class="turnover-item">
      <span>${label}</span><strong>${valid(value)?hundredMillion(value)+' '+unit:'—'}</strong>
      ${valid(diff)?`<b class="${color(diff)}">${changeText(diff,unit)}</b>`:''}
      ${valid(change)?`<em class="${color(diff)}">${pct(change)}</em>`:''}
    </span>`
  }
  return `<button class="turnover" data-turnover>
    <span class="between"><span>${esc(title)}</span><span class="link">计算明细 ${icon('chevron',13)}</span></span>
    <span class="turnover-metrics">
      ${item('成交额','amount','亿'+currency[d.market])}
      ${item('成交量','volume','亿股')}
    </span></button>`
}
export function showTurnover(d){
  const c=compare(d)
  const sameStocks=c?.sampleCount
  const comparisonTimes=sameStocks?
    `两日均有收盘数据的 ${num(sameStocks,0)} 只股票。<br>最晚报价　${esc(c.asof)} 和 ${esc(c.prevAsOf)}`:
    c?`${esc(c.date)} 对比 ${esc(c.prevDate)}，均取 ${esc(c.asof.slice(11,16))} ${c.intraday?'盘中':'收盘'}累计值。`:''
  function table(key,title,unit){
    const prev='prev'+key[0].toUpperCase()+key.slice(1)
    return `<section class="calc-section">
      <h3>${title}<small>（${unit}）</small><span class="${color(c[key+'Delta'])}">${changeText(c[key+'Delta'],unit)}</span></h3>
      <div class="calc-row caption"><span>${sameStocks?'样本':'市场'}</span><span>${c.prevDate.slice(5)}</span><span>${c.date.slice(5)}</span><span>变化</span><span>增减幅</span></div>
      ${[...c.parts,c].map(row=>`<div class="calc-row"><span>${esc(row.name||'合计')}</span>
        <span>${hundredMillion(row[prev])}</span><span>${hundredMillion(row[key])}</span>
        <span class="${color(row[key+'Delta'])}">${delta(row[key+'Delta'])}</span>
        <span class="${color(row[key+'Pct'])}">${pct(row[key+'Pct'])}</span></div>`).join('')}
    </section>`
  }
  modal('成交统计明细',`<div class="stack calc-body">
    ${c?`<div class="note"><strong>${esc(c.scope)}</strong><br>${comparisonTimes}<br>来源　${esc(feedName(c.source))} · ${esc(marketZone(d))}${isUS(d)?' · 表中日期为美股交易日':''}</div>
      ${table('amount','成交额','亿'+currency[d.market])}${table('volume','成交量','亿股')}
      <p class="caption">增减幅 =（本日数值 − 上一交易日数值）÷ 上一交易日数值 × 100%。按原始精度计算，显示值四舍五入。成交股数和成交金额的方向可能不同。</p>`:''}
    ${d.asof?`<section class="sample-note">
      <h3>${samples[d.market]} · 涨跌分布与排行榜</h3>
      <p>${num(d.up+d.flat+d.down,0)} 只当日有成交的股票，成交额${valid(d.amount)?' '+hundredMillion(d.amount)+' 亿'+currency[d.market]:'暂缺'}，成交量 ${hundredMillion(d.volume)} 亿股。</p>
      <p>${sameStocks?'上方只比较两日均有收盘数据的相同股票，样本与当日有成交的股票可能不同。':c?'样本包含北交所股票，统计范围与上方沪深两市不同。':d.market==='CN'?'缺少相同市场范围、相同时刻的上一交易日数据，暂不显示放量或缩量。':'需连续两个交易日的收盘记录，共同股票须覆盖两日各自样本的 90% 以上，数据不足时暂不显示放量或缩量。'}</p>
      <p class="caption">${esc(feedName(d.source))} · 样本最晚报价 ${timeStamp(d)}</p>
    </section>`:''}
  </div>`,'wide')
}
