import {$,app,main,dialog,api,esc,icon,price,color,num,pct,sign,label,toast,modal,loading,empty,tabs,active,getState,pending,marketName,source,action,hasMargin,marginName} from './ui.js'
import {mountAutomation} from './automation.js'
import {showPositionTrend} from './position-trend.js'
import {ageQuote,isBitcoin,manualMatchNote,multiplierText} from './detail.js'
import {calendarStrip} from './schedule.js'
import {pollQuotes} from './quote-poll.js'
import {costPreview,executionTerms,sizeOrder} from './funds.js'
const sides={buy:'买入',sell:'卖出',short:'卖出开空',cover:'买入平空'}
const statuses={filled:'已成交',pending:'待成交',cancelled:'已撤单',rejected:'已拒绝'}
const sideColor=side=>['buy','cover'].includes(side)?'up':'down'
const selected=()=>app.state.wallets[app.wallet]
const current=list=>list.filter(x=>x.market===app.wallet)
const portfolio=()=>current(app.state.positions)
const orders=()=>current(app.state.orders)
const statusName=o=>o.status==='pending'&&o.filledQty?'部分成交':statuses[o.status]
const closingSide=side=>side==='sell'||side==='cover'
const mixedPosition=p=>isBitcoin(p)&&p.mixedLeverage&&p.effectiveLeverage>0
const positionLeverage=p=>mixedPosition(p)?Number(Number(p.effectiveLeverage).toFixed(2)):p.leverage
const closingBitcoin=o=>isBitcoin(o)&&closingSide(o.side)
const matching='按后续逐笔成交模拟撮合，无逐笔时按报价和新增成交量估算。'
const amount=(title,value,css='')=>`<div><span>${title}</span><b class="${css}">${value}</b></div>`
let hidden=false

const modeOf=w=>w.marginMode==='isolated'?'isolated':'cross'
const canSwitch=(market,state)=>state.wallets[market].canChangeMarginMode??(
  !state.positions.some(p=>p.market===market)&&!state.orders.some(o=>o.market===market&&o.status==='pending'))
const changingModes=new Set()
let modeRevision=0

function marginPicker(market,state,busy=false){
  if(!hasMargin(market))return ''
  const w=state.wallets[market],selected=modeOf(w),free=canSwitch(market,state)
  const saving=changingModes.has(market)
  const help=selected==='isolated'
    ?'同一合约合并计算保证金，亏损以该保证金为限。开仓费另计，强平只撤该合约挂单。'
    :'本账户所有合约共用账户权益，权益归零时全部强平。'
  const hint=saving?'正在保存…':!free?'请先清空本账户持仓并撤销所有挂单。':w.locked?'今日已锁定，可预选明日模式。':''
  return `<div class="margin-picker">
    <div class="margin-choice"><b>保证金模式</b>
      <div class="segments" role="group" aria-label="${esc(marketName(market))}保证金模式">
        ${['cross','isolated'].map(m=>`<button type="button" data-margin-mode="${m}" data-mode-market="${market}"
          class="${active(m===selected)}" aria-pressed="${m===selected}" ${!free||saving||busy?'disabled':''}>${marginName({marginMode:m})}</button>`).join('')}
      </div>
    </div>
    <div class="caption" role="status">${help}${hint?` <b>${hint}</b>`:''}</div>
  </div>`
}

// Mode changes apply to one wallet. Never replace the returned mode with the
// result of a balance poll that was already running before the change.
async function saveMode(market,marginMode){
  const {user,sessionId}=app
  changingModes.add(market)
  modeRevision++
  try{
    const {state}=await api('/api/trade',{action:'marginMode',market,marginMode})
    if(user!==app.user||sessionId!==app.sessionId)return
    if(state?.wallets?.[market]?.marginMode!==marginMode)throw Error('未能确认保证金模式，请刷新后重试。')
    app.state=state
    toast(marketName(market)+'已切换至'+marginName(state.wallets[market]))
    return state
  }finally{
    changingModes.delete(market)
    modeRevision++
  }
}

function balance(){
  const w=selected(),cfg=app.config[app.wallet]
  const fmt=v=>hidden?'••••••':num(v)
  return `${calendarStrip(app.wallet,app.state.sessions?.[app.wallet])}<div class="balance-head between">
    <div class="total"><span class="row">账户权益 (${cfg.currency})<button class="square" data-hide aria-label="切换资金可见性">${icon(hidden?'eyeOff':'eye',17)}</button></span>
      <strong>${fmt(w.equity)}</strong>
      <p class="${color(w.pnl)}">总盈亏　${hidden?'••••••':sign(w.pnl)+'　'+pct(w.pct)}</p>
    </div>
    <div class="stats">${amount('可用资金',fmt(w.available))}${amount('持仓占用',fmt(w.margin))}${amount('委托冻结',fmt(w.frozen))}
    ${amount('初始资金',fmt(w.initial))}${amount('浮动盈亏',fmt(w.unrealized),color(w.unrealized))}${amount('已实现盈亏',fmt(w.realized),color(w.realized))}</div>
  </div>
  ${marginPicker(app.wallet,app.state)}
  <div class="between balance-bottom">
    <div class="row gap"><button class="link" data-tier="${app.wallet}" ${w.locked?'disabled':''}>${icon('sliders',16)}${w.canConfigure?'选择资金档位':'重置资金'}</button><button class="muted row gap" data-cards>${icon('gift',17)}重置卡 ${app.state.cards}</button></div>
    ${w.locked?'<b class="up">爆仓锁定 · 明日自动重置</b>':`<button class="btn primary" data-neworder>${icon('plus',17)}模拟下单</button>`}
  </div>`
}
function positionsView(){
  const list=portfolio()
  if(!list.length)return empty('当前账户暂无持仓','<button class="btn pale" data-neworder>选择交易标的</button>','wallet')
  return `<div class="ledger-row caption"><span>持仓标的</span><span>持有 / 可用</span><span>现价 / 均价</span><span>持仓占用</span><span>浮盈 / 收益率</span><span>操作</span></div>`+
    list.map(p=>`<div class="ledger-row">
    <button data-symbol="${esc(p.symbol)}">${label(p)}<small>${hasMargin(p.market)?marginName(p)+' · ':''}${p.side==='long'?'多':'空'} · ${mixedPosition(p)?'综合 ':''}${positionLeverage(p)}× ${p.stale?' · 报价待更新':''}</small></button>
    <span>${num(p.qty,0)}<small>${num(p.available,0)}</small></span>
    <span>${price(p.price)}<small>${price(p.avg)}</small></span>
    <span>${num(p.margin)}</span>
    <button class="position-return ${color(p.pnl)}" data-trend="${esc(p.symbol)}" title="查看${esc(p.name)}的持仓波动"><b>${sign(p.pnl)}</b><small>${pct(p.pct)}</small></button>
    <button class="link" data-sell="${esc(p.symbol)}" ${p.available?'':'disabled'}>${p.side==='long'?'卖出':'平空'}</button></div>`).join('')
}
function ordersView(){
  const open=app.section==='pending', list=orders().filter(o=>(o.status==='pending')===open)
  if(!list.length)return empty(open?'当前账户暂无待成交委托':'当前账户暂无历史委托','','clock')
  return `<div class="ledger-row caption"><span>标的 / 方向</span><span>委托价 / 均价</span><span>已成 / 总量</span><span>委托时间</span><span>状态</span><span>操作</span></div>`+
  list.map(o=>`<div class="ledger-row">
    <button data-symbol="${esc(o.symbol)}">${label(o)}<small class="${sideColor(o.side)}">${hasMargin(o.market)?marginName(o)+' · ':''}${sides[o.side]} · ${closingBitcoin(o)?'平仓':o.leverage+'×'}</small></button>
    <span>${o.type==='market'?'市价':orderPrice(o.limitPrice)}<small>${price(o.price)}</small></span>
    <span>${num(o.filledQty,0)}<small>${num(o.qty,0)}</small></span>
    <span>${esc(o.time.slice(0,10))}<small>${esc(o.time.slice(-8))}</small></span>
    <button class="order-status" data-record="${o.id}">${statusName(o)}<small>${open?'余 '+num(o.remainingQty,0):esc(o.reason||'')}</small></button>
    ${open?`<button class="link" data-cancel="${o.id}">撤单</button>`:`<button class="link" data-record="${o.id}">详情</button>`}</div>`).join('')
}
function showRecord(id){
  const o=app.state.orders.find(o=>o.id==id)
  if(!o)return
  const currency=app.config[o.market].currency
  const adjusted=!!Number(o.settlementAdjustment)
  const rows=[
    ['委托编号',o.id],['下单时间',o.time],['状态更新时间',o.updated],
    ['委托价',o.limitPrice||'市价'],['参考价',o.referencePrice],
    ...(o.costVersion?[['保护价',o.protectionPrice],['滑点前均价',o.rawPrice]]:[]),
    ['成交均价',o.price],['最后成交价',o.lastPrice],['已成 / 委托量',o.filledQty+' / '+o.qty],
    ...(o.costVersion?[
      ['累计滑点（已计入成交价）',executionAmount(o.slippage)+' '+currency],
      ['已扣手续费',num(o.fee)+' '+currency],[adjusted?'调整前净盈亏':'本单净盈亏',sign(o.realized)+' '+currency]
    ]:[['已实现盈亏',sign(o.realized)],['计费规则','沿用升级前规则']]),
    ...(adjusted?[[o.marginMode==='isolated'?'逐仓限亏调整':'归零调整',sign(o.settlementAdjustment)+' '+currency],
      ['实际结算净盈亏',sign(o.settledRealized)+' '+currency]]:[]),
    ...(hasMargin(o.market)?[['保证金模式',marginName(o)]]:[]),
    ['杠杆',o.leverage+'×'],['说明',o.reason||(o.volumeGated?matching:'—')]
  ]
  modal('委托详情 · 北京时间',`<div class="stack order-record">
    <div class="between">${label(o)}<b class="${sideColor(o.side)}">${sides[o.side]} · ${statusName(o)}</b></div>
    ${rows.map(([k,v])=>`<div class="between"><span class="muted">${k}</span><b>${esc(v??'—')}</b></div>`).join('')}
    ${o.costVersion?'<p class="caption">开仓手续费在开仓时扣除。平仓净盈亏按价差扣本单手续费计算。</p>':''}
  </div>`)
}
function ledgers(){
  const head=$('#ledgers')
  if(!head)return
  head.innerHTML=`<div class="between ledgers-title"><div class="row gap"><h2>${({positions:'当前持仓',pending:'可撤委托',history:'历史委托'})[app.section]}</h2>
      ${app.section==='positions'?`<button class="btn pale trend-entry" data-trend data-scope="account">${icon('pulse',16)}持仓波动</button>`:''}</div>
      <button class="link" data-export>${icon('arrowDown',16)}导出全部记录</button></div>
    ${app.section==='positions'?positionsView():ordersView()}
    <p class="caption">${app.section==='positions'?'':'委托记录按北京时间显示。'}${app.section==='pending'?matching+'可部分成交，撤单仅影响未成交部分。':app.section==='history'?'显示全部账户最近 100 条已结束委托中属于此账户的记录。点击详情可查滑点和手续费。导出包含全部账户的完整委托。':'持仓浮盈按最近报价与成交均价的价差计算。已扣手续费计入已实现盈亏。'}</p>`
}
function sections(){
  const count=orders().filter(o=>o.status==='pending').length
  return tabs({positions:'持仓',pending:'委托'+(count?' ('+count+')':''),history:'历史记录',agent:'Agent 自动交易'},app.section,'section','trade-tabs')
}
export function renderTrade(){
  main.innerHTML=`<div class="page-head between"><div class="row gap"><h1>模拟交易</h1><span class="tag">${app.user.guest?'体验账户':esc(app.user.account)}</span></div><button class="link" data-rules>${icon('info',16)}交易规则</button></div>
   <div class="card trade-summary">
     ${tabs(Object.fromEntries(Object.entries(app.config).map(([key,c])=>[key,c.name])),app.wallet,'wallet','scroll-row wallet-list')}
     <div id="balance">${balance()}</div>
   </div>
   <div id="section-tabs">${sections()}</div>
   ${app.section==='agent'?'<div id="automation"></div>':'<section class="card panel" id="ledgers"></section>'}`
  const activeWallet=$('.wallet-list .active')
  activeWallet.parentElement.scrollLeft=activeWallet.offsetLeft-activeWallet.parentElement.offsetLeft-32
  if(app.section==='agent')return mountAutomation($('#automation'),refreshTrade)
  ledgers()
}
export async function refreshTrade(){
  if(changingModes.size)return
  const {version,sessionId}=app,revision=modeRevision
  const {state}=await api('/api/state')
  if(version!==app.version||sessionId!==app.sessionId||revision!==modeRevision||app.route!=='trade'||!$('#balance'))return
  app.state=state
  $('#balance').innerHTML=balance()
  $('#section-tabs').innerHTML=sections()
  ledgers()
  app.shell()
}
export async function showCards(){
  const s=await getState()
  modal('资金重置卡',`<div class="stack">
    <div class="card-reward"><div>${icon('gift',42)}</div><b>${s.cards} 张</b><span>可重置 ${Math.floor(s.cards/3)} 个模拟账户</span></div>
    <div class="note">每天可领 1 张，每次重置一个资金账户需要 3 张。爆仓账户当天无法交易和手动重置，北京时间次日自动恢复。</div>
    <div class="form-error"></div>
    <button class="btn primary large" id="claim" ${s.claimed?'disabled':''}>${s.claimed?'今日已领取':'领取今日重置卡'}</button>
    <button class="link" data-route="me">管理资金账户</button></div>`)
  $('#claim').onclick=e=>pending(e.currentTarget,async()=>{
    await action({action:'claim'})
    dialog.close()
    app.shell()
    if(app.route==='trade')await refreshTrade()
    if(app.route==='me')app.render(true)
  })
}
export async function chooseTier(m){
  const w=(await getState()).wallets[m],c=app.config[m],free=w.canConfigure
  modal(c.name+(free?' · 选择初始资金':' · 重置模拟账户'),`<form class="stack" id="funds">
    <div class="tier-picker">${c.tiers.map(n=>`<label><input type="radio" name="amount" value="${n}" ${n===w.initial?'checked':''}><b>${num(n,0)}</b>${c.currency}</label>`).join('')}</div>
    <div class="note">${free?'首次委托前可免费调整，提交过委托后需要 3 张重置卡。':'将清除该账户的持仓和未成交委托，盈亏归零。其他账户资金不受影响。当前有 '+app.state.cards+' 张重置卡。'} 调整资金会停止当前 Agent 任务。</div>
    <div class="form-error"></div>
    <button class="btn primary large" ${w.locked||!free&&app.state.cards<3?'disabled':''}>${w.locked?'明日自动恢复':free?'确认档位':app.state.cards<3?'重置卡不足':'使用 3 张卡并重置'}</button>
    ${!free?'<button type="button" class="link" data-cards>查看重置卡</button>':''}</form>`)
  $('#funds').onsubmit=e=>{
    e.preventDefault()
    const form=e.currentTarget
    pending($('.btn',form),async()=>{
      await action({action:free?'configure':'reset',market:m,initial:Number(form.elements.amount.value)})
      dialog.close()
      app.render(true)
    })
  }
}
const orderUnit=m=>app.config[m].maxLeverage>1?'份合约':'股'
const orderPrice=v=>Number(v).toFixed(8).replace(/\.?0+$/,'')
const exactPrice=v=>String(v).replace(/(\.\d*?)0+$/,'$1').replace(/\.$/,'')
const executionAmount=v=>Number(v).toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:8})
function costRule(cfg,side){
  const c=cfg.costs
  if(!c)return ''
  const rate=c.feeBps+(['sell','short'].includes(side)?c.sellBps:0)
  const terms=[rate?'成交额的 '+rate/100+'%':'',c.unitCents?num(c.unitCents/100)+' '+cfg.currency+' / 份':'',
    c.minCents?'每单最低 '+num(c.minCents/100)+' '+cfg.currency:''].filter(Boolean)
  return '模拟滑点 '+c.slipBps/100+'% · 手续费 '+terms.join('，')
}

// Four equal spans leave room to adjust small multiples on high-limit markets.
// The number field is authoritative. Slider coordinates never enter an order.
function leverageScale(max){
  const marks=max===9?[1,3,5,7,9]:[1,10,50,100,max]
  const span=2500
  return {
    marks,
    position(value){
      const i=Math.max(0,marks.findIndex(mark=>value<=mark)-1)
      return Math.round(span*(i+(value-marks[i])/(marks[i+1]-marks[i])))
    },
    value(position){
      const i=Math.min(3,Math.floor(position/span))
      return Math.round(marks[i]+(position/span-i)*(marks[i+1]-marks[i]))
    }
  }
}

function leveragePanel(scale,max,value,picker){
  return `<div class="leverage">
    <div id="ticket-mode">${picker}</div>
    <div class="between">
      <label for="ticket-leverage">杠杆倍数</label>
      <div class="leverage-entry">
        <input id="ticket-leverage" name="leverage" type="number" inputmode="numeric" min="1" max="${max}"
          step="1" value="${value}" required aria-describedby="leverage-note"><span>倍</span>
      </div>
    </div>
    <input type="range" class="leverage-slider order-slider" name="slider" aria-label="拖动调整杠杆倍数"
      min="0" max="10000" step="1" value="${scale.position(value)}" aria-describedby="leverage-note">
    <div class="leverage-marks caption" aria-hidden="true">${scale.marks.map(n=>`<span>${n}×</span>`).join('')}</div>
    <p id="leverage-note" class="caption" role="status"></p>
  </div>`
}

function fundsPanel(cfg){
  return `<div class="funds-panel">
    <div class="between" id="budget-row">
      <label for="ticket-budget">${cfg.maxLeverage>1?'保证金预算':'资金预算'}</label>
      <div class="budget-entry">
        <input id="ticket-budget" name="budget" type="text" inputmode="decimal" autocomplete="off"
          maxlength="27" placeholder="0.00" aria-describedby="budget-unit funds-note">
        <span id="budget-unit">${esc(cfg.currency)}</span>
      </div>
    </div>
    <div class="between caption funds-summary">
      <label for="ticket-funds"><span id="funds-caption"></span> <b id="funds-percent"></b></label>
      <span id="max-qty"></span>
    </div>
    <input type="range" class="funds-slider order-slider" id="ticket-funds" name="fundsSlider"
      min="0" max="10000" step="1" value="0" aria-describedby="funds-note">
    <div class="funds-presets">${[.25,.5,.75,1].map(x=>`<button type="button" class="tag" data-fraction="${x}">${x*100}%</button>`).join('')}</div>
    <p id="funds-note" class="caption" role="status"></p>
  </div>`
}

// Calculate closing orders from available lots. Keep the selected
// percentage even if a fractional lot has to be dropped.
function sizeClose(available,lot,mode,value,unit){
  const lots=Math.max(0,Math.floor((available??0)/lot)),maximum=lots*lot
  const byPercent=mode==='percent'
  const qty=byPercent?Number(BigInt(lots)*BigInt(value)/10000n)*lot:Number(value)
  const slider=byPercent?value:maximum&&qty>0?Math.min(10000,Math.round(qty*10000/maximum)):0
  const error=!maximum?'该方向暂无可平数量。':
    byPercent&&!qty?`所选比例不足 ${lot} ${unit}，请提高比例。`:
    !Number.isSafeInteger(qty)||qty<=0||qty%lot?`平仓数量须为 ${lot} 的正整数倍。`:
    qty>maximum?'委托数量超过当前可平数量。':''
  return {maximum,qty,slider,amount:'',error}
}

export async function openOrder(q,side='buy'){
  if(!app.config[q.market])return toast('指数仅供查看')
  if(['cancel','history'].includes(side)){
    app.wallet=q.market
    app.section=side==='cancel'?'pending':'history'
    return app.go('trade')
  }
  const cfg=app.config[q.market], deriv=cfg.maxLeverage>1
  const scale=deriv?leverageScale(cfg.maxLeverage):null
  modal('模拟委托',loading('正在读取最新报价…'))
  const token=$('.loading',dialog)
  try{
    const [s,prices]=await Promise.all([getState(),api('/api/quotes?symbols='+encodeURIComponent(q.symbol))])
    if(!token.isConnected||!dialog.open)return
    const current=prices[q.symbol]
    if(!current?.price||current.simulated)throw Error('暂无有效的公开报价')
    q=current
    const multiplier=q.multiplier||1
    const independent=isBitcoin(q)
    const pendingOrder=orders=>orders.find(x=>x.status==='pending'&&x.symbol===q.symbol&&
      (!independent||x.side==='buy'||x.side==='short'))
    let book=s,w=s.wallets[q.market],pos=s.positions.find(x=>x.symbol===q.symbol)
    let ticketMode=modeOf(w),savingMode=false
    let placed=pendingOrder(s.orders)
    if(w.locked&&!deriv)throw Error('该账户已爆仓，次日自动恢复')
    if(deriv&&side==='sell'&&pos?.side!=='long')side='short'
    if(side==='buy'&&pos?.side==='short')side='cover'
    modal('模拟委托 · '+cfg.name,`<form class="stack order-form" id="ticket">
      <div id="ticket-quote"></div>
      <div class="between"><span class="muted">可用资金</span><b id="ticket-cash"></b></div>
      <div class="ticket-grid">
        <label class="field">交易方向<select name="side">${Object.entries(deriv?sides:{buy:'买入',sell:'卖出'}).map(([k,v])=>`<option value="${k}" ${k===side?'selected':''}>${v}</option>`).join('')}</select></label>
        <label class="field">委托方式<select name="type"><option value="limit">限价</option><option value="market">市价</option></select></label>
        <div class="field" id="limit-field"><div class="between"><label for="ticket-price" id="price-label">委托限价</label><button class="link" type="button" id="use-price">现价</button></div>
          <input name="limitPrice" id="ticket-price" type="number" inputmode="decimal" step="any" required min="0.00000001" max="1000000000" value="${orderPrice(q.price)}"></div>
        <div class="field" id="protection-field" hidden><div class="between"><label for="ticket-protection" id="protection-label">市价保护价</label><button class="link" type="button" id="auto-protection" title="恢复自动保护价">自动</button></div>
          <input name="protectionPrice" id="ticket-protection" type="text" inputmode="decimal" autocomplete="off" maxlength="19" aria-describedby="price-condition"></div>
        <label class="field">数量 (${orderUnit(q.market)})<input name="qty" type="number" inputmode="numeric" step="${cfg.lot}" min="${cfg.lot}" max="1000000000000" value="${cfg.lot}" required aria-describedby="funds-note"></label>
      </div>
      <p class="caption" id="price-condition"></p>
      ${fundsPanel(cfg)}
      ${deriv?leveragePanel(scale,cfg.maxLeverage,pos?.leverage||placed?.leverage||1,marginPicker(q.market,book)):''}
      <div class="ticket-costs">
        <div class="between" id="estimate"></div>
        <div id="cost-preview"></div>
        <p class="caption" id="cost-rule"></p>
      </div>
      <details class="ticket-help"><summary>了解模拟撮合与费用</summary>
        <div class="note">滑点已计入预估成交价。未达限价时按触及限价测算。手续费按单累计，部分成交只计已成交份额，最低收费只算一次。市价单保护价留空时自动更新，下单时固定。<br>
        ${matching}手动撮合要求同一交易时段、行情延迟 ≤ 20 分钟。超时等待新成交，旧快照不参与。${deriv?'合约乘数 '+multiplierText(q)+'，最高 '+num(cfg.maxLeverage,0)+' 倍杠杆。高杠杆可能导致爆仓。':''}</div>
      </details>
      <div class="form-error"></div>
      <button type="submit" class="btn large full"></button>
    </form>`)
    const form=$('#ticket'),el=form.elements,submit=$('[type=submit]',form)
    let max=0,protectionPrice,receivedAt=Date.now(),expiry
    let placing=false,mustReopen=false,balanceStale=false
    let openingDraft=el.leverage?.value,wasClosing=false
    let sizing='qty',previousSide=el.side.value,edited=false,share=0,fundBudget
    const presets=form.querySelectorAll('[data-fraction]')
    let pickerHTML=''
    function syncWallet(state,local=false){
      book=state
      w=state.wallets[q.market]
      pos=state.positions.find(p=>p.symbol===q.symbol)
      placed=pendingOrder(state.orders)
      balanceStale=false
      if(local)ticketMode=modeOf(w)
      if(deriv&&ticketMode!==modeOf(w)){
        mustReopen=true
        $('.form-error',form).textContent='本账户的保证金模式已变为'+marginName(w)+'，请重新打开委托窗口。'
      }
    }
    function syncMode(){
      const html=marginPicker(q.market,book,placing||savingMode||mustReopen)
      if(html!==pickerHTML)$('#ticket-mode',form).innerHTML=pickerHTML=html
    }
    function syncLeverage(closing){
      const {leverage,slider,side}=el,locked=pos||placed
      const mixedClose=closing&&mixedPosition(pos)
      let conflict=''
      if(independent){
        // A position and its open orders keep their own margin. The editable
        // value belongs to the new order and survives polling and side changes.
        if(closing)leverage.value=pos?positionLeverage(pos):1
        else{
          if(wasClosing)leverage.value=openingDraft
          openingDraft=leverage.value
          if(pos&&pos.side!==(side.value==='buy'?'long':'short'))conflict='请先平掉反向持仓，再开仓。'
          else if(placed&&placed.side!==side.value)conflict='请先撤销反向开仓委托。'
        }
        wasClosing=closing
      }else if(locked)leverage.value=locked.leverage
      else if(closing)leverage.value=scale.value(+slider.value)
      leverage.disabled=slider.disabled=closing||(!independent&&!!locked)||!!conflict||w.locked
      const n=Number(leverage.value)
      const valid=(mixedClose||/^[0-9]+$/.test(leverage.value))&&n>=1&&n<=cfg.maxLeverage
      const problem=valid?'':`请输入 1 至 ${cfg.maxLeverage} 之间的整数倍率`
      leverage.setCustomValidity(problem)
      leverage.setAttribute('aria-invalid',String(!valid))
      $('#leverage-note',form).textContent=independent
        ? w.locked?'账户今日已爆仓，次日自动恢复。':conflict||problem||
          (mixedClose?'显示持仓综合倍率，平仓时不可调整。':closing?'平仓时不可调整倍率。':
            '本次倍率仅用于新委托，已有持仓和挂单的保证金不变。')
        : problem||(pos?'沿用当前持仓倍率':placed?'沿用待成交委托倍率':closing?'平仓时不可调整倍率':'')
      if(!valid)return null
      slider.value=scale.position(n)
      slider.setAttribute('aria-valuetext',n+' 倍')
      slider.style.setProperty('--fill',(+slider.value/100)+'%')
      return conflict?null:n
    }
    if(deriv)el.slider.onkeydown=e=>{
      const step={ArrowLeft:-1,ArrowDown:-1,ArrowRight:1,ArrowUp:1}[e.key]
      if(!step||el.slider.disabled)return
      e.preventDefault()
      el.leverage.value=Math.min(cfg.maxLeverage,Math.max(1,scale.value(+el.slider.value)+step))
      update()
    }
    $('#use-price').onclick=()=>{
      el.limitPrice.value=orderPrice(q.price)
      update()
      el.limitPrice.focus()
    }
    $('#auto-protection').onclick=()=>{
      el.protectionPrice.value=''
      update()
      el.protectionPrice.focus()
    }
    function quoteLine(){
      const visible=ageQuote(q,receivedAt)
      const note=manualMatchNote(visible)
      $('#ticket-quote').innerHTML=`<div class="between quote-title"><h3>${esc(q.name)} <small>${esc(q.code)}</small></h3><b class="${color(q.pct)}">${price(q.price)}　${pct(q.pct)}</b></div>${source(visible)}${note?'<p class="caption">'+esc(note)+'</p>':''}`
    }
    function observeQuote(){
      clearTimeout(expiry)
      receivedAt=Date.now()
      if(q.delayedMatch&&q.ageSeconds>60&&q.ageSeconds<=1200)
        expiry=setTimeout(()=>{if(form.isConnected&&dialog.open)quoteLine()},(1201-q.ageSeconds)*1000)
    }
    function syncFunds(side,basis,leverage){
      const closing=closingSide(side),unit=orderUnit(q.market)
      const {budget,fundsSlider,qty}=el
      if(previousSide!==side){
        previousSide=side
        sizing='qty'
        qty.value=cfg.lot
        share=0
        edited=false
      }
      const value=sizing==='amount'?budget.value:sizing==='percent'?share:qty.value
      const available=pos?.side===(side==='sell'?'long':'short')?pos.available:0
      const ready=!!(basis&&leverage)
      const result=closing?sizeClose(available,cfg.lot,sizing,value,unit):
        ready?sizeOrder(w.availableExact??w.available,basis,multiplier,leverage,cfg.lot,sizing,value,cfg.costs,side):
        {maximum:0,qty:'',amount:'',slider:sizing==='percent'?share:0,error:''}
      const {maximum,slider,amount,frozen,error}=result
      max=maximum
      fundBudget=!closing&&ready&&!error&&sizing!=='qty'?result.budget:undefined
      // Only write dependent fields. In particular, a refresh cannot destroy
      // a partially typed amount or replace a percentage with its rounded cost.
      if(sizing!=='qty')qty.value=result.qty
      if(sizing!=='amount')budget.value=amount
      $('#budget-row',form).hidden=closing
      budget.disabled=closing||w.locked
      const issue=sizing==='amount'?error:''
      budget.setCustomValidity(issue)
      budget.setAttribute('aria-invalid',String(!!issue))
      fundsSlider.disabled=w.locked
      fundsSlider.value=slider
      const pctLabel=slider/100+'%'
      fundsSlider.style.setProperty('--fill',pctLabel)
      fundsSlider.setAttribute('aria-valuetext',pctLabel)
      $('#funds-caption',form).textContent=closing?'可平数量比例':'可用资金比例'
      $('#funds-percent',form).textContent=pctLabel
      for(const button of presets){
        button.disabled=w.locked
        button.setAttribute('aria-pressed',String(sizing==='percent'&&+button.dataset.fraction*10000===slider))
      }
      $('#max-qty',form).textContent=(closing?'可平 ':'最多 ')+(ready||closing?num(max,0):'—')+' '+unit
      const note=$('#funds-note',form)
      const rounding=sizing==='qty'?'':`数量按 ${cfg.lot} ${unit}向下取整。`
      const variable=el.type.value==='market'||(side==='short'&&+el.limitPrice.value<=q.price)
      note.textContent=error||(ready?rounding+(!closing&&variable?'预算含手续费，实际以成交价为准。':''):'')
      note.setAttribute('data-error',String(edited&&!!error))
      return {error,qty:result.qty,fee:result.fee,estimate:!ready||error?'—':closing?num(result.qty,0)+' '+unit:num(frozen)+' '+cfg.currency}
    }
    function update(feed=false){
      quoteLine()
      $('#ticket-cash').textContent=num(w.available)+' '+cfg.currency+(balanceStale?' · 余额待刷新':'')
      const side=el.side.value,closing=closingSide(side)
      const limit=el.type.value==='limit',buying=side==='buy'||side==='cover'
      if(previousSide!==side)el.protectionPrice.value=''
      el.limitPrice.disabled=$('#limit-field').hidden=!limit
      el.protectionPrice.disabled=$('#protection-field').hidden=limit
      $('#price-label').textContent=buying?'最高买价':'最低卖价'
      $('#protection-label').textContent=buying?'买入保护价':'卖出保护价'
      let terms,priceError=''
      try {
        terms=executionTerms(cfg.costs,side,el.type.value,q.price,el.limitPrice.value,el.protectionPrice.value)
      } catch(e) {priceError=e.message}
      protectionPrice=limit?undefined:terms?.protection
      if(!limit&&!el.protectionPrice.value)el.protectionPrice.placeholder=protectionPrice?exactPrice(protectionPrice):''
      el.limitPrice.setCustomValidity(limit?priceError:'')
      el.protectionPrice.setCustomValidity(limit?'':priceError)
      const lev=deriv?syncLeverage(closing):1
      if(deriv)syncMode()
      const {error,qty,fee,estimate}=syncFunds(side,terms?.basis,lev)
      const preview=terms&&lev&&!error?costPreview(cfg.costs,side,el.type.value,q.price,terms,multiplier,qty):null
      const condition=$('#price-condition')
      const eligible=buying?q.price<=+el.limitPrice.value:q.price>=+el.limitPrice.value
      const guard=terms?exactPrice(terms.protection):'—'
      condition.textContent=priceError||(limit?
        (eligible?'参考价已达条件':'参考价未达条件')+' · 限价即保护价，计入滑点后'+(buying?'不高于':'不低于')+guard+'。':
        (el.protectionPrice.value?'手动保护价 ':'自动保护价 ')+guard+' · '+(preview?.outside?'当前报价计入滑点后越价，若撮合时仍越价将撤销余量。':'计入滑点后越价即撤销余量。'))
      condition.setAttribute('data-error',String(!!priceError||!!preview?.outside))
      const at=side==='short'&&terms&&terms.basis!==terms.protection?'参考价':limit?'限价':'保护价'
      const title=closing?'预计冻结数量':'按'+at+'预计冻结（含费）'
      $('#estimate').innerHTML=`<span class="muted">${title}</span><b>${esc(estimate)}</b>`
      const visible=preview&&!preview.outside
      $('#cost-preview').innerHTML=amount('预估成交价',visible?executionAmount(terms.estimated):'—')+
        amount('滑点金额',visible?executionAmount(preview.slippage):'—')+
        amount('预估手续费',visible?num(preview.fee):'—')
      const reserveNote=preview&&!closing&&fee!==preview.fee?' · 已预留手续费 '+num(fee):''
      $('#cost-rule').textContent=costRule(cfg,side)+reserveNote
      submit.className='btn large full submit-'+sideColor(side)
      submit.textContent=w.locked?'今日已锁定 · 明日恢复':'确认模拟'+sides[side]+(deriv?' · '+marginName(w):'')
      submit.disabled=mustReopen||placing||savingMode||w.locked||!lev||!!priceError||!!error
      if(!feed&&!mustReopen)$('.form-error',form).textContent=''
    }
    form.oninput=e=>{
      edited=true
      if(e.target===el.qty)sizing='qty'
      else if(e.target===el.budget)sizing='amount'
      else if(e.target===el.fundsSlider){
        sizing='percent'
        share=+el.fundsSlider.value
      }
      if(deriv&&e.target===el.slider)el.leverage.value=scale.value(+el.slider.value)
      update()
    }
    form.onclick=async e=>{
      const next=e.target.dataset.marginMode
      if(next){
        e.stopPropagation()
        if(!deriv||savingMode||placing||mustReopen||changingModes.has(q.market)||
          !canSwitch(q.market,book)||ticketMode===next)return
        savingMode=true
        const pendingMode=saveMode(q.market,next)
        update()
        try{
          const result=await pendingMode
          if(result&&active())syncWallet(result,true)
        }catch(error){
          if(active())$('.form-error',form).textContent=error.message
        }finally{
          savingMode=false
          if(active())update(true)
        }
        return
      }
      if(e.target.dataset.fraction){
        sizing='percent'
        share=Math.round(10000*e.target.dataset.fraction)
        edited=true
        update()
      }
    }
    form.onsubmit=e=>{
      e.preventDefault()
      if(submit.disabled)return
      placing=true
      if(deriv)syncMode()
      pending(submit,async()=>{
        if(w.locked)throw Error('该账户已爆仓，次日自动恢复')
        if(max<+el.qty.value)throw Error('可用资金或可平数量不足，当前最多 '+max+' '+orderUnit(q.market))
        // The displayed composite multiplier is not an order parameter.
        const leverage=independent&&closingSide(el.side.value)?pos?.leverage||1:deriv?+el.leverage.value:1
        const res=await action({action:'order',symbol:q.symbol,side:el.side.value,type:el.type.value,
          qty:+el.qty.value,leverage,simulated:false,
          ...(deriv?{marginMode:ticketMode}:{}),
          ...(el.type.value==='limit'?{limitPrice:el.limitPrice.value}:{protectionPrice}),
          ...(fundBudget===undefined?{}:{fundBudget})})
        dialog.close()
        app.wallet=q.market
        app.section=res.order.status==='pending'?'pending':'positions'
        app.go('trade')
      }).finally(()=>{
        placing=false
        if(form.isConnected&&dialog.open)update(true)
      })
    }
    observeQuote()
    update()
    const active=()=>form.isConnected&&dialog.open
    const stopQuotes=pollQuotes({api,items:()=>[q],paused:()=>!active()||mustReopen,
      receive:prices=>{
        const latest=prices[q.symbol]
        if(!latest?.price||latest.simulated||latest.symbol!==q.symbol||!latest.asof||
          latest.asof<q.asof||(latest.asof===q.asof&&latest.price!==q.price))return
        if((latest.multiplier||1)!==multiplier){
          mustReopen=submit.disabled=true
          $('.form-error',form).textContent='合约乘数已变更，请重新打开委托窗口。'
          return
        }
        q=latest
        observeQuote()
        update(true)
      },
      failed:()=>{
        q={...q,stale:true,delayedMatch:false}
        quoteLine()
        $('#ticket-quote .stream',form).textContent='行情暂时无法刷新，等待连接'
      }
    })
    // Account state can run matching. Keep its original five-second loop
    // independent of the faster read-only price requests.
    async function pollBalance(){
      if(!active())return stopQuotes()
      try{
        if(!document.hidden&&!savingMode){
          const revision=modeRevision
          const state=await api('/api/state')
          if(!active())return stopQuotes()
          if(modeRevision===revision){
            syncWallet(state.state)
            update(true)
          }
        }
      }catch{
        if(!active())return stopQuotes()
        balanceStale=true
        update(true)
      }
      if(active())balanceTimer=setTimeout(pollBalance,5000)
    }
    let balanceTimer=setTimeout(pollBalance,5000)
    dialog.addEventListener?.('close',()=>{
      stopQuotes()
      clearTimeout(expiry)
      clearTimeout(balanceTimer)
    },{once:true})
  }catch(e){if(token.isConnected)modal('无法提交',empty(e.message,'','info'))}
}
async function exportRecords(){
  const all=await api('/api/records')
  if(!all.length)return toast('还没有可导出的委托')
  const rows=[['委托编号','时间','市场','名称','代码','方向','杠杆','方式','限价','总量','已成交量','成交均价','状态','调整前净盈亏','币种','备注','保护价','滑点前均价','滑点金额','手续费','计费版本','保证金模式','结算调整','实际结算净盈亏'],
  ...all.map(o=>[o.id,o.time,marketName(o.market),o.name,o.code,sides[o.side],closingBitcoin(o)?'平仓':o.leverage,o.type==='market'?'市价':'限价',o.limitPrice,o.qty,o.filledQty,o.price,statusName(o),o.realized,app.config[o.market].currency,o.reason,o.protectionPrice,o.rawPrice,o.slippage,o.fee,o.costVersion,
    hasMargin(o.market)?marginName(o):'',o.settlementAdjustment??0,o.settledRealized??o.realized])]
  function field(v){
    let text=String(v??'')
    if(typeof v==='string'&&/^[\s]*[=+@-]/.test(v))text="'"+text
    return '"'+text.replaceAll('"','""')+'"'
  }
  const url=URL.createObjectURL(new Blob(['\ufeff'+rows.map(row=>row.map(field).join(',')).join('\r\n')],{type:'text/csv;charset=utf-8'}))
  const a=document.createElement('a')
  a.href=url;a.download='潮汐模拟委托-'+app.state.day+'.csv';a.click()
  setTimeout(()=>URL.revokeObjectURL(url),5000)
}
export async function tradeClick(b){
  const d=b.dataset
  if(d.marginMode){
    const market=d.modeMarket
    if(!hasMargin(market)||app.wallet!==market||changingModes.size||
      !canSwitch(market,app.state)||modeOf(selected())===d.marginMode)return true
    const pendingMode=saveMode(market,d.marginMode)
    $('#balance').innerHTML=balance()
    try{
      await pendingMode
    }finally{
      if(app.wallet===market&&app.state&&$('#balance'))$('#balance').innerHTML=balance()
    }
  }else if(d.wallet){
    app.wallet=d.wallet
    if(app.route==='me'){app.section='positions';app.go('trade')}
    else app.render(true)
  }else if(d.section){app.section=d.section;app.render(true)}
  else if('neworder'in d)app.search({market:app.wallet,onSelect:q=>openOrder(q)})
  else if('hide'in d){hidden=!hidden;$('#balance').innerHTML=balance()}
  else if('trend'in d)showPositionTrend(d.trend||portfolio()[0]?.symbol,d.scope)
  else if('export'in d)await exportRecords()
  else if(d.record)showRecord(d.record)
  else if(d.sell){
    const p=portfolio().find(x=>x.symbol===d.sell)
    if(p)await openOrder(p,p.side==='long'?'sell':'cover')
  }else if(d.cancel){
    const o=orders().find(o=>o.id==d.cancel)
    modal('确认撤单',`<div class="stack"><p>撤销 ${esc(o.name)} 剩余的 ${num(o.remainingQty,0)} ${orderUnit(o.market)}？已成交的部分将保留。</p><div class="form-error"></div><button class="btn primary" id="confirm-cancel">撤销未成交部分</button></div>`)
    $('#confirm-cancel').onclick=e=>pending(e.currentTarget,async()=>{
      await action({action:'cancel',id:o.id})
      dialog.close()
      await refreshTrade()
    })
  }else return false
  return true
}
