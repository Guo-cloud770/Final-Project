import {app,api,dialog,modal,icon,tabs,esc,marketName,num,pct,sign,color,hasMargin,marginName} from './ui.js'
import {trendTrades,paintTrades,hitTrade,tradeList,tradeTip} from './trade-marks.js'

const metrics={pnl:'浮动盈亏',pct:'收益率',price:'标的价格'}
const accountMetrics={equity:'账户权益',pnl:'累计盈亏',pct:'收益率'}
const periods={today:'今日','5d':'近 5 日','30d':'近 30 日'}
const stamp=t=>Date.parse(t.replace(' ','T')+'Z') // arithmetic on Beijing wall times only
const quote=v=>Number.isFinite(v)?v.toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:8}):'—'
const value=(n,metric)=>metric==='equity'?num(n):metric==='price'?quote(n):metric==='pct'?pct(n):sign(n)
const unit=market=>market.endsWith('OPT')?'张':market.endsWith('FUT')?'手':'股'
const closeText=(item,reason)=>item.marginMode==='isolated'&&reason==='爆仓强平'?'逐仓强平':reason
const gap=30*60*1000

// Individual positions split at cost changes. Account samples already use the
// quantities at each instant. The ledger flags gaps that cannot be reconstructed.
export function trendData(points,metric,initial=0){
  const rows=[],groups=[]
  let missing=false
  for(const point of points){
    const time=typeof point.time==='string'?stamp(point.time):NaN
    const v=point[metric],base=metric==='price'?point.avg:metric==='equity'?initial:0
    if(!Number.isFinite(time)||!Number.isFinite(v)||!Number.isFinite(base)){
      missing=true
      continue
    }
    rows.push({time,v,base,point,split:missing||point.breakBefore})
    missing=false
  }
  rows.sort((a,b)=>a.time-b.time)
  let prior
  for(const row of rows){
    if(!prior||row.split||(!('equity' in row.point)&&(row.time-prior.time>gap||
        ['revision','qty','avg','margin','side'].some(k=>prior.point[k]!==row.point[k])))){
      groups.push([])
    }
    groups.at(-1).push(row)
    prior=row
  }
  return {rows,groups}
}

export function nearest(rows,time){
  if(!rows.length)return -1
  let lo=0,hi=rows.length
  while(lo<hi){
    const mid=(lo+hi)>>1
    if(rows[mid].time<=time)lo=mid+1
    else hi=mid
  }
  return lo===rows.length||(lo&&time-rows[lo-1].time<=rows[lo].time-time)?lo-1:lo
}

function plot(canvas,{rows,groups,trades},metric){
  if(!rows.length||!canvas.clientWidth)return
  const ctx=canvas.getContext('2d'),scale=window.devicePixelRatio||1
  const w=canvas.clientWidth,h=canvas.clientHeight
  canvas.width=Math.round(w*scale)
  canvas.height=Math.round(h*scale)
  ctx.scale(scale,scale)
  ctx.font='12px Arial,"Microsoft YaHei UI",sans-serif'
  let min=Infinity,max=-Infinity
  for(const {v,base} of rows){
    min=Math.min(min,v,base)
    max=Math.max(max,v,base)
  }
  for(const {v} of trades){
    min=Math.min(min,v)
    max=Math.max(max,v)
  }
  const pad=(max-min)*.12||(metric==='price'?Math.max(1e-8,Math.abs(max)*.0001):
    metric==='equity'?Math.max(.01,Math.abs(max)*.001):.01)
  min=metric==='equity'&&min>=0?Math.max(0,min-pad):min-pad
  max+=pad
  const digits=metric==='price'?Math.min(8,Math.max(2,Math.ceil(-Math.log10((max-min)/4)))):2
  const axis=n=>num(n,digits)+(metric==='pct'?'%':'')
  const left=Math.min(w*.38,Math.max(ctx.measureText(axis(max)).width,ctx.measureText(axis(min)).width)+10)
  const right=w-9,top=11,bottom=h-28
  const start=rows[0].time,span=rows.at(-1).time-start
  const x=t=>left+(right-left)*(span?(t-start)/span:.5)
  const y=v=>top+(max-v)/(max-min)*(bottom-top)
  function line(x1,y1,x2,y2,ink){
    ctx.strokeStyle=ink
    ctx.beginPath()
    ctx.moveTo(x1,y1);ctx.lineTo(x2,y2);ctx.stroke()
  }
  function dot(a,r,ink){
    ctx.fillStyle=ink
    ctx.beginPath();ctx.arc(x(a.time),y(a.v),r,0,Math.PI*2);ctx.fill()
  }
  ctx.textAlign='right'
  ctx.textBaseline='middle'
  ctx.fillStyle='#657690'
  for(let i=0;i<=4;i++){
    const v=max-(max-min)*i/4
    line(left,y(v),right,y(v),'#edf1f7')
    ctx.fillText(axis(v),left-7,y(v),left-8)
  }
  const sameDay=rows[0].point.time.slice(0,10)===rows.at(-1).point.time.slice(0,10)
  const long=span>6*86400000,year=span>180*86400000
  const mark=t=>new Date(t).toISOString().slice(sameDay?11:year?0:5,long?10:16).replace('T',' ')
  const ticks=span?Math.max(1,Math.floor((right-left)/(sameDay||long&&!year?75:130))):0
  for(let i=0;i<=ticks;i++){
    const t=start+span*i/(ticks||1)
    ctx.textAlign=!ticks?'center':!i?'left':i===ticks?'right':'center'
    ctx.fillText(mark(t),x(t),h-9)
  }
  const up='#e63d50',down='#00996f'
  const constant=groups.every(group=>group[0].base===rows[0].base)
  function reference(a,b,v){
    ctx.setLineDash([4,4])
    line(a,y(v),b,y(v),'#869bb8')
    ctx.setLineDash([])
  }
  if(constant)reference(left,right,rows[0].base)
  for(const group of groups){
    const first=group[0],last=group.at(-1)
    if(!constant)reference(x(first.time)-3,x(last.time)+3,first.base)
    if(group.length===1){
      dot(first,2,first.v>=first.base?up:down)
      continue
    }
    const split=(y(first.base)-top)/(bottom-top)
    const gradient=ctx.createLinearGradient(0,top,0,bottom)
    gradient.addColorStop(split,up)
    gradient.addColorStop(split,down)
    ctx.lineWidth=1.8
    ctx.strokeStyle=gradient
    ctx.lineJoin='round'
    ctx.beginPath()
    for(const row of group)ctx.lineTo(x(row.time),y(row.v))
    ctx.stroke()
    ctx.lineWidth=1
  }
  const last=rows.at(-1)
  dot(last,7,'#2563eb28');dot(last,4.5,'white');dot(last,3.3,'#2563eb')
  const forced=rows.findLast(r=>['爆仓强平','逐仓强平'].includes(r.point.kind))
  if(forced&&!forced.point.trades?.length){
    const fx=x(forced.time),fy=y(forced.v)
    dot(forced,6,'#b62537');dot(forced,3,'white')
    ctx.fillStyle='#b62537'
    ctx.textAlign=fx>right-64?'right':'left'
    ctx.fillText(forced.point.kind,fx+(ctx.textAlign==='right'?-8:8),fy)
  }
  const badges=paintTrades(ctx,trades,i=>x(rows[i].time),y,{left,right,top,bottom})
  return {x,y,badges,index:px=>nearest(rows,start+(px-left)*span/(right-left))}
}

function summary(p,metric){
  const currency=app.config[p.market]?.currency||''
  if(p.closed){
    return `<div><span>最终净收益 · ${esc(currency)}</span><b class="${color(p.finalNet)}">${sign(p.finalNet)}</b></div>
      <div><span>累计手续费</span><b>${num(p.feesPaid)}</b></div>
      <div><span>结束前估值</span><b>${quote(p.price)}</b></div>`
  }
  return Object.entries(metrics).map(([key,title])=>{
    const tone=key==='price'?color(p.price-p.avg):color(p[key])
    return `<button data-metric="${key}" aria-pressed="${key===metric}">
      <span>${title}${key==='pnl'?' · '+esc(currency):''}</span>
      <b class="${tone}">${value(p[key],key)}</b></button>`
  }).join('')
}

function accountSummary(p,metric){
  return Object.entries(accountMetrics).map(([key,title])=>{
    const tone=color(key==='equity'?p.pnl:p[key])
    return `<button data-metric="${key}" aria-pressed="${key===metric}">
      <span>${title}${key==='equity'?' · '+esc(p.currency):''}</span>
      <b class="${tone}">${value(p[key],key)}</b></button>`
  }).join('')
}

function accountOptions(accounts,current){
  const groups=new Map()
  for(const [i,p] of accounts.entries()){
    const title=p.name||marketName(p.market)
    if(!groups.has(title))groups.set(title,[])
    const match=p.market===current?.market&&p.run===current?.run
    const state=p.liquidated||p.reason?.includes('爆仓')?'已爆仓':p.ended?p.reason||'已结束':'当前'
    const start=p.started?` · ${p.started} 起`:` · 第 ${p.run} 轮`
    const label=`${title} · ${state}${start}`
    groups.get(title).push(`<option value="${i}" ${match?'selected':''}>${esc(label)}</option>`)
  }
  const placeholder=current?'':'<option value="" selected disabled>选择交易账户和资金轮次</option>'
  return placeholder+[...groups].map(([title,items])=>`<optgroup label="${esc(title)}">${items.join('')}</optgroup>`).join('')
}

export function settlement(p){
  if(!p.closed)return ''
  const currency=esc(app.config[p.market]?.currency)
  const forced=p.closeReason==='爆仓强平'
  const isolated=p.marginMode==='isolated'
  const adjusted=forced||p.closeReason!=='账户重置'&&!!p.settlementAdjustment
  const adjustment=isolated?'逐仓限亏调整':'归零调整'
  return `<div class="pt-settlement">
    <div class="between"><span>最终净收益</span><b class="${color(p.finalNet)}">${sign(p.finalNet)} ${currency}</b></div>
    <div class="between"><span>累计手续费</span><b>${num(p.feesPaid)} ${currency}</b></div>
    ${adjusted?`<div class="between"><span>${adjustment}</span><b>${sign(p.settlementAdjustment)} ${currency}</b></div>`:''}
    <p class="caption">${p.finalNet==null?'账户重置或记录不完整，无法计算最终净收益。':'最终净收益按本轮各次实际模拟成交价结算，已扣开仓和平仓手续费。'}${adjusted?adjustment+'计入最终净收益，不计入单笔成交盈亏。':''}${isolated?'同一合约的亏损以合并保证金为限，开仓手续费另计。':''}</p>
  </div>`
}

function options(positions,current){
  const groups=new Map()
  for(const [i,p] of positions.entries()){
    const group=(p.closed?'已结束':'当前持仓')+' · '+marketName(p.market)
    if(!groups.has(group))groups.set(group,[])
    const match=p.symbol===current?.symbol&&p.cycle===current?.cycle
    const suffix=p.closed?' · '+closeText(p,p.closeReason)+' '+p.closedAt.slice(5):''
    groups.get(group).push(`<option value="${i}" ${match?'selected':''}>${esc(p.name)} · ${esc(p.code)} · ${esc(marketName(p.market))}${esc(suffix)}</option>`)
  }
  const placeholder=current?'':'<option value="" selected disabled>选择当前或历史持仓</option>'
  return placeholder+[...groups].map(([title,items])=>`<optgroup label="${esc(title)}">${items.join('')}</optgroup>`).join('')
}

export function eventRows(events){
  return events.slice().reverse().map(e=>`<article>
    <div class="between"><b class="${e.kind==='爆仓强平'?'pt-force':''}">${esc(closeText(e,e.kind))}</b><time>${esc(e.time)}</time></div>
    <div>数量 ${num(e.qty,0)}　剩余 ${num(e.remainingQty,0)}${e.price!=null?'　成交价 '+quote(e.price):''}</div>
    ${e.price!=null?`<div>滑点前 ${quote(e.rawPrice)}　手续费 ${num(e.fee)}　${e.settlementAdjustment?'调整前盈亏':'本次盈亏'} <b class="${color(e.realized)}">${sign(e.realized)}</b></div>`:''}
    ${e.settlementAdjustment?`<div>${e.marginMode==='isolated'?'逐仓限亏调整':'归零调整'} ${sign(e.settlementAdjustment)}</div>`:''}
    ${e.asof?`<div class="caption">行情时间 ${esc(e.asof)}</div>`:''}
    ${e.backfilled?`<div class="caption">补记时间 ${esc(e.processedAt)} · ${esc(e.source)}</div>`:''}
  </article>`).join('')
}

export function showPositionTrend(symbol='',scope='position'){
  modal('持仓波动',`<section class="position-trend">
    <div class="between pt-toolbar">
      ${tabs({account:'按账户',position:'按持仓'},scope,'scope')}
      <select aria-label="切换持仓"></select>
      <button class="link" data-reload>${icon('refresh',16)}<span>刷新</span></button>
    </div>
    <div class="pt-status" role="status"></div>
    <div class="pt-empty" hidden></div>
    <div class="pt-content" hidden>
      <div class="pt-closed" hidden></div>
      <div class="pt-metrics"></div>
      <div class="pt-facts"></div>
      <div class="pt-history" hidden></div>
      <div class="between pt-controls">
        ${tabs({all:'初始资金以来',...periods},'all','period')}
        <span class="caption pt-reference"></span>
      </div>
      <div class="pt-reading"></div>
      <div class="pt-chart">
        <canvas tabindex="0" aria-label="持仓波动图，使用方向键查看每个采样点"></canvas>
        <div class="pt-cursor" hidden></div>
        <div class="tm-tip" hidden></div>
        <div class="pt-placeholder"></div>
      </div>
      <div class="caption pt-note"></div>
      <details class="tm-records" hidden></details>
      <details class="pt-events">
        <summary></summary>
        <div class="pt-totals"></div>
        <div class="pt-event-list"></div>
      </details>
      <p class="caption pt-help"></p>
    </div>
  </section>`,'trend-dialog')
  const root=dialog.querySelector('.position-trend'),find=s=>root.querySelector(s)
  const select=find('select'),canvas=find('canvas'),cursor=find('.pt-cursor')
  const status=find('.pt-status'),button=find('[data-reload]'),panel=find('.pt-content')
  const session=app.sessionId,user=app.user
  let market=app.wallet,run='',cycle='',choices=[]
  let metric=scope==='account'?'equity':'pnl',range=scope==='account'?'all':'today'
  let selected=null
  let points=[],events=[],trades=[],series=trendData([],metric),view,inspected=null
  let listHTML='',lastRead
  let busy=false,failed=false,closed=false,timer,sequence=0
  const active=()=>!closed&&dialog.open&&root.isConnected&&app.sessionId===session&&app.user===user
  function inspect(i,hit){
    const row=series.rows[i]
    tradeTip(find('.tm-tip'),view?.badges,i,hit)
    inspected=row?{i,time:row.time}:null
    cursor.hidden=!row||!view
    if(!cursor.hidden){
      cursor.style.left=view.x(row.time)+'px'
      cursor.style.setProperty('--point-y',view.y(row.v)+'px')
    }
    const current=row||series.rows.at(-1)
    const output=find('.pt-reading')
    output.hidden=!current
    if(!current)return
    const p=current.point
    const label=scope==='account'?accountMetrics[metric]:metrics[metric]
    const event=p.kind&&p.kind!=='估值'
    const description=[!row&&!event&&'最新采样',p.time,event&&p.kind,p.backfilled&&'补录'].filter(Boolean).join(' · ')
    output.innerHTML=`<span>${esc(description)}</span>
      <b class="${color(current.v-current.base)}">${label} ${value(current.v,metric)}</b>
      ${p.source?`<small title="${esc(p.source)}">${esc(p.source)}</small>`:''}`
  }
  function draw(){
    view=plot(canvas,series,metric)
    if(!inspected)return inspect(-1)
    const {i,time}=inspected
    inspect(series.rows[i]?.time===time?i:nearest(series.rows,time))
  }
  function renderPosition(){
    const ended=find('.pt-closed')
    ended.hidden=!selected.closed
    if(selected.closed){
      ended.classList.toggle('pt-force',selected.closeReason==='爆仓强平')
      const closeLabel=closeText(selected,selected.closeReason)
      ended.textContent=closeLabel+' · '+selected.closedAt+(selected.finalNet==null?'　最终净收益暂不可计算':'　净收益已扣开平仓手续费')
    }
    const records=find('.pt-events')
    records.hidden=!events.length&&!selected.closed
    records.querySelector('summary').textContent='本轮模拟记录 · '+events.length+' 笔'+(events.length===100?'（最近 100 笔）':'')+' · 北京时间'
    find('.pt-totals').innerHTML=settlement(selected)
    find('.pt-event-list').innerHTML=eventRows(events)
    find('.pt-metrics').innerHTML=summary(selected,metric)
    find('.pt-history').hidden=!selected.closed
    find('.pt-history').innerHTML=selected.closed?
      '<span class="caption">结束前波动</span>'+tabs(metrics,metric,'metric'):''
    find('.pt-facts').innerHTML=`<span>${hasMargin(selected.market)?marginName(selected)+' · ':''}${selected.closed?'结束前':''}${selected.side==='short'?'空头':'多头'} <b>${num(selected.qty,0)} ${unit(selected.market)}</b></span>
      <span>成本均价 <b>${quote(selected.avg)}</b></span>
      <span>持仓占用 <b>${num(selected.margin)} ${esc(app.config[selected.market]?.currency)}</b></span>`
    find('.pt-reference').textContent=metric==='price'?'成本均价':'零线'
    find('.pt-help').textContent='保留实际收到的各时点报价。重连后用历史分钟行情补录。调仓或间隔超过 30 分钟时断线，浮动盈亏不含已扣手续费。'
  }
  function renderAccount(){
    const p=selected,ended=find('.pt-closed')
    const forced=points.findLast(point=>point.kind==='爆仓强平')
    const isolated=points.findLast(point=>point.kind==='逐仓强平')
    const liquidated=!!(p.liquidated||p.reason==='爆仓强平'||(forced&&p.equity===0))
    ended.hidden=!liquidated&&!p.ended&&!isolated
    ended.classList.toggle('pt-force',liquidated||!!isolated)
    ended.textContent=liquidated?['爆仓强平',forced?.time||p.asof,'权益归零'].filter(Boolean).join(' · '):
      isolated?['逐仓强平',isolated.time,'只平相关合约',p.ended&&'本轮已结束'].filter(Boolean).join(' · '):
      [p.reason||'本轮结束',p.ended].filter(Boolean).join(' · ')
    find('.pt-events').hidden=true
    find('.pt-history').hidden=true
    find('.pt-metrics').innerHTML=accountSummary(p,metric)
    find('.pt-facts').innerHTML=`<span>初始资金 <b>${num(p.initial)}</b></span>
      <span>已实现盈亏 <b>${sign(p.realized)}</b></span>
      <span>浮动盈亏 <b>${sign(p.unrealized)}</b></span>`
    find('.pt-reference').textContent=metric==='equity'?'初始资金':'零线'
    find('.pt-help').textContent='按各时点收到的报价和当时持仓计算权益，已扣手续费。断网时停在最后记录，重连后用历史分钟行情补算。资金重置后另起一轮。'
  }
  function render(){
    const account=scope==='account'
    for(const control of root.querySelectorAll('[data-scope]')){
      control.classList.toggle('active',control.dataset.scope===scope)
      control.setAttribute('aria-pressed',String(control.dataset.scope===scope))
    }
    const list=account?accountOptions(choices,selected):options(choices,selected)
    if(listHTML!==list){
      select.innerHTML=list
      listHTML=list
    }
    select.setAttribute('aria-label',account?'切换交易账户和资金轮次':'切换持仓')
    select.hidden=!choices.length
    button.disabled=busy
    const stale=selected?.stale&&!selected.closed
    button.querySelector('span').textContent=failed||stale?'重试':'刷新'
    const last=selected?.asof||points.at(-1)?.time
    status.dataset.stale=String(!!(failed||stale||selected?.incomplete))
    const message=failed?'连接中断，数据待更新':stale?'报价待更新':busy&&!last?'正在读取本机记录…':''
    status.textContent=[message,last?'最近估值 · 北京时间 '+last:'',
      !failed&&selected?.pending&&'正在补查历史行情',
      selected?.incomplete&&'记录不完整，缺失时段未连线',selected?.auditNote].filter(Boolean).join('　')
    status.hidden=!status.textContent
    panel.hidden=!selected
    const empty=find('.pt-empty')
    empty.hidden=!!selected
    if(!selected){
      empty.textContent=busy?'正在读取…':failed?'未能连接本机服务，请重试。':account?
        '请选择交易账户及资金轮次。':choices.length?'请从列表选择当前或历史持仓。':'暂无持仓记录。可切换至「按账户」查看资金波动。'
      return
    }
    if(account)renderAccount()
    else renderPosition()
    find('[data-period="all"]').textContent=account?'初始资金以来':'持仓以来'
    for(const control of root.querySelectorAll('[data-period]')){
      control.classList.toggle('active',control.dataset.period===range)
      control.setAttribute('aria-pressed',String(control.dataset.period===range))
    }
    series=trendData(points,metric,selected.initial)
    series.trades=trendTrades(series.rows,trades,account?'':selected.symbol,metric)
    tradeList(find('.tm-records'),series.trades)
    const count=series.rows.length
    canvas.hidden=!count
    find('.pt-placeholder').hidden=!!count
    find('.pt-placeholder').textContent=busy?'正在读取…':failed?'连接恢复后可继续查看记录。':
      range==='all'?'本轮暂无可核验的记录。':'所选时段暂无采样，试试更长的时间范围。'
    const note=count===1?'所选时段仅有一个采样点。':
      count?`${num(count,0)} 个采样点 · 北京时间 · 移动鼠标或触摸查看详情。`:''
    find('.pt-note').textContent=note+(points.some(p=>p.backfilled)?' 含历史行情补录。':'')
    draw()
  }
  function stop(){
    closed=true
    clearTimeout(timer)
    resize.disconnect()
    document.removeEventListener('visibilitychange',visible)
    dialog.removeEventListener('close',stop)
  }
  function receive(data,period){
    scope=data.scope==='account'?'account':'position'
    if(scope==='account'){
      choices=data.accounts||[]
      selected=data.account
      market=selected?.market||market
      run=selected?.run||''
    }else{
      choices=[...data.positions,...(data.closedPositions||[])]
      selected=data.position
      symbol=selected?.symbol||data.symbol||''
      cycle=selected?.cycle
    }
    points=selected?data.points||[]:[]
    trades=selected?data.trades||[]:[]
    events=selected?data.events||[]:[]
    range=period
  }
  function schedule(){
    clearTimeout(timer)
    if(active())timer=setTimeout(load,5000)
    else stop()
  }
  async function load(){
    if(!active())return stop()
    if(document.hidden)return schedule()
    clearTimeout(timer)
    const id=++sequence
    busy=true
    button.disabled=true
    const query=new URLSearchParams({range})
    if(scope==='account'){
      query.set('scope','account')
      if(market)query.set('market',market)
      if(run)query.set('run',run)
    }else{
      if(symbol)query.set('symbol',symbol)
      if(cycle)query.set('cycle',cycle)
    }
    try{
      const data=await api('/api/position-trend?'+query)
      if(id!==sequence||!active())return
      receive(data,range)
      lastRead={data,range,metric}
      failed=false
    }catch{
      if(id===sequence&&active()){
        // Keep the previous graph and its exact selector together when the
        // local service stops responding during a range or position switch.
        if(lastRead){
          receive(lastRead.data,lastRead.range)
          metric=lastRead.metric
        }
        failed=true
      }
    }finally{
      if(id===sequence){
        if(active()){
          busy=false
          render()
          schedule()
        }else stop()
      }
    }
  }
  function visible(){if(!document.hidden&&!busy)load()}
  function change(){
    points=[]
    trades=[]
    failed=false
    inspected=null
    load()
    render()
  }
  select.onchange=()=>{
    const chosen=choices[Number(select.value)]
    if(!chosen)return
    if(scope==='account'){
      market=chosen.market
      run=chosen.run
      range='all'
      selected=null
    }else{
      selected=chosen
      symbol=selected.symbol
      cycle=selected.cycle
      if(selected.closed)range='all'
    }
    events=[]
    find('.pt-events').open=false
    change()
  }
  root.onclick=e=>{
    const target=e.target.closest('button')
    if(!target)return
    e.stopPropagation()
    const d=target.dataset
    if('reload'in d)load()
    else if(d.scope&&scope!==d.scope){
      scope=d.scope
      selected=null
      choices=[]
      events=[]
      range='all'
      metric=scope==='account'?'equity':'pnl'
      find('.pt-events').open=false
      change()
    }
    else if(d.period&&range!==d.period){
      range=d.period
      change()
    }else if(d.metric&&metric!==d.metric){
      metric=d.metric
      if(lastRead)lastRead.metric=metric
      render()
    }
  }
  canvas.onpointerdown=canvas.onpointermove=e=>{
    if(!view)return
    const rect=canvas.getBoundingClientRect(),x=e.clientX-rect.left
    const hit=hitTrade(view.badges,x,e.clientY-rect.top,e.pointerType==='touch')
    inspect(hit?.items[0].i??view.index(x),hit)
  }
  canvas.onpointerleave=e=>{if(e.pointerType==='mouse')inspect(-1)}
  canvas.onblur=()=>inspect(-1)
  canvas.onkeydown=e=>{
    if(!['ArrowLeft','ArrowRight','Home','End'].includes(e.key)||!view)return
    e.preventDefault()
    const last=series.rows.length-1,i=inspected?.i??last
    inspect(e.key==='Home'?0:e.key==='End'?last:Math.min(last,Math.max(0,i+(e.key==='ArrowRight'?1:-1))))
  }
  const resize=new ResizeObserver(()=>{if(active()&&selected)draw()})
  resize.observe(canvas)
  dialog.addEventListener('close',stop,{once:true})
  document.addEventListener('visibilitychange',visible)
  change()
}
