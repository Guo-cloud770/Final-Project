import {app,main,$,dialog,api,esc,icon,price,color,compact,num,pct,sign,star,label,toast,modal,loading,empty,tabs,refreshButton,toggleWatch,isWatched,marketName,statusText,active,getState,pending} from './ui.js'
import {mountHome,changeHeat,showSectors,showBoard,switchBoards,showRanking,turnoverDetails} from './home.js'
import {showCalendar,activity,sessionBadge} from './schedule.js'
import {sessionOf} from './clock.js'
import {mergeQuote,pollQuotes} from './quote-poll.js'
import {showMoves} from './moves.js'
import {mountDetail} from './detail.js'
import {startAlerts,hasAlerts,openAlerts} from './alerts.js'
import {renderTrade,openOrder,showCards,chooseTier,tradeClick,refreshTrade} from './trade.js'
import {renderAccount,openAuth,accountClick} from './account.js'
const pages={home:'首页',watch:'行情',trade:'交易',me:'我的'}
const icons={home:'home',watch:'chart',trade:'trade',me:'user'}
let dispose, stopAlerts, alertSession, searchTimer, sortKey='',direction=1

function endSession(deleted=false){
  dispose?.()
  stopAlerts?.()
  // Alert rules are the only account-specific browser storage. Keep them
  // for ordinary sign-out, and never touch another account's rules.
  if(deleted&&app.sessionId){
    try{localStorage.removeItem('tide.alerts.v1.'+app.sessionId)}catch{}
  }
  if(dialog.open)dialog.close()
  dialog.replaceChildren()
  Object.assign(app,{user:null,sessionId:null,remembered:false,state:null,watch:[],version:app.version+1})
  for(const node of [main,$('#header'),$('#nav'),$('#toast')])node.replaceChildren()
  location.replace(location.pathname+'?logout='+Date.now()+'#home')
}

function shell(){
  const u=app.user
  $('#header').innerHTML=`<div class="header-inner between">
    <button class="brand row" data-route="home"><img src="/static/logo.svg" alt="">潮汐模拟盘</button>
    <div class="row tools">
      <button class="row search-tool" data-search aria-label="搜索">${icon('search',18)}<span>搜索名称、代码或拼音首字母</span><kbd>/</kbd></button>
      <a class="square install-center" href="/install" title="下载与安装" aria-label="下载与安装">${icon('download',21)}</a>
      <button class="square ${app.state?.claimed?'':'dot'}" data-cards title="每日领取重置卡" aria-label="重置卡">${icon('gift',22)}</button>
      ${u.guest?`<button class="btn primary login-btn" data-auth="login">登录 / 注册</button>`:`<button class="avatar" data-route="me" title="${esc(u.name)}">${esc(Array.from(u.name)[0])}</button>`}
    </div>
  </div>`
  $('#nav').innerHTML=Object.entries(pages).map(([k,name])=>`<button class="${active(k===app.route)}" data-route="${k}">${icon(icons[k],23)}${name}</button>`).join('')
}
async function render(silent=false){
  dispose?.()
  dispose=null
  if(alertSession!==app.sessionId){
    stopAlerts?.()
    alertSession=app.sessionId
    stopAlerts=startAlerts()
  }
  const version=++app.version
  const [name,symbol]=location.hash.slice(1).split('/')
  app.route=Object.hasOwn(pages,name)||name==='detail'&&symbol?name:'home'
  document.body.classList.toggle('detail-mode',app.route==='detail')
  document.title=(pages[app.route]||'证券详情')+' · 潮汐模拟盘'
  shell()
  try{
    if(app.route==='detail'){
      main.innerHTML=''
      const session=app.sessionId,user=app.user
      dispose=mountDetail(main,symbol,{api,icon,toast,search,sameUser:()=>app.sessionId===session&&app.user===user,
        paused:()=>dialog.open,back:()=>history.state?.inside?history.back():go('home'),isWatched,toggleWatch,trade:openOrder})
    }else if(app.route==='home'){
      dispose=mountHome(silent)
    }else if(app.route==='watch')await renderWatch(silent)
    else{
      if(!silent)main.innerHTML=loading()
      await getState()
      if(version!==app.version)return
      shell()
      if(app.route==='trade')dispose=renderTrade()
      else dispose=renderAccount()
    }
  }catch(e){
    if(version===app.version)main.innerHTML=empty(e.message,'<button class="btn" data-refresh>重试</button>','info')
  }
}
function go(route){
  if(dialog.open)dialog.close()
  if(location.hash!=='#'+route){
    history.replaceState({...history.state,scroll:window.scrollY},'')
    history.pushState({inside:true},'','#'+route)
  }
  window.scrollTo(0,0)
  render()
}
window.addEventListener('popstate',async ()=>{
  if(dialog.open)dialog.close()
  await render()
  window.scrollTo(0,history.state?.scroll||0)
})
history.scrollRestoration='manual'

function search({market='',onSelect=null}={}){
  const locked=Boolean(market)
  modal(onSelect?'选择'+marketName(market)+'标的':'搜索证券',`<div class="search-box">${icon('search')}<input id="find" autocomplete="off" autofocus maxlength="48" type="search" placeholder="输入名称、证券代码或拼音首字母"></div>
  ${locked?'':tabs({'':'全部',...Object.fromEntries(Object.keys(app.config).map(k=>[k,marketName(k)])),INDEX:'指数'},market,'filter','scroll-row search-filters')}
  <div class="search-title caption"></div><div id="results"></div>`,'wide')
  const input=$('#find'),list=$('#results'),heading=$('.search-title')
  let seq=0, items=[]
  const update=async()=>{
    const id=++seq
    items=[]
    list.innerHTML=loading()
    const query=input.value.trim()
    heading.textContent=query?'搜索结果':'常用标的'
    try{
      const rows=await api('/api/search?q='+encodeURIComponent(query)+'&market='+market)
      if(id!==seq||!list.isConnected)return
      items=rows
      list.innerHTML=items.length?items.map((q,i)=>`<div class="result-row">
        <button data-pick="${i}" title="${statusText(q)}"><span class="tag">${marketName(q.market)}</span>${label(q)}
        <span class="${color(q.pct)}">${price(q.price)}</span><b class="${color(q.pct)}">${pct(q.pct)}</b></button>
        ${onSelect?'':star(q.symbol)}<div class="search-stamp">${activity(q,true)}</div></div>`).join(''):empty('没有找到匹配的证券','','search')
      list.scrollTop=0
    }catch(e){if(id===seq)list.innerHTML=empty(e.message)}
  }
  const pick=async q=>{
    if(!q)return
    if(onSelect){
      if(!q.price)return toast('当前暂无报价')
      dialog.close()
      await onSelect(q)
    }else go('detail/'+q.symbol)
  }
  input.oninput=()=>{seq++;items=[];clearTimeout(searchTimer);searchTimer=setTimeout(update,180)}
  input.onkeydown=e=>{if(e.key==='Enter')pick(items[0])}
  list.onclick=e=>{
    const btn=e.target.closest('[data-pick]')
    if(btn)pick(items[+btn.dataset.pick])
  }
  const filters=$('.search-filters')
  if(filters)filters.onclick=e=>{
    const b=e.target.closest('[data-filter]')
    if(b){
      market=b.dataset.filter
      filters.querySelectorAll('button').forEach(el=>el.classList.toggle('active',el===b))
      input.focus()
      update()
    }
  }
  input.focus()
  update()
}
async function renderWatch(quiet=false){
  const version=app.version
  if(!quiet)main.innerHTML=loading('正在更新自选股…')
  const quotes=await api('/api/quotes?symbols='+encodeURIComponent(app.watch.join(',')))
  if(version!==app.version)return
  const scroll=$('.scroll-row',main)?.scrollLeft||0
  const rows=app.watch.map(s=>quotes[s]||{name:'暂无报价',code:s,symbol:s})
  const filtered=rows.filter(q=>!app.group||q.market===app.group)
  const drawRows=()=>{
    if(sortKey)filtered.sort((a,b)=>((a[sortKey]??0)-(b[sortKey]??0))*direction)
    return filtered.map(q=>`<div class="watch-row" title="${statusText(q)}">
        <button class="row gap" data-symbol="${esc(q.symbol)}">${q.market?`<span class="tag">${marketName(q.market)}</span>`:''}${label(q)}</button>
        <b class="${color(q.pct)}">${price(q.price)}</b><b class="${color(q.pct)}">${pct(q.pct)}</b><span class="${color(q.pct)}">${sign(q.change)}</span>
        <span>${compact(q.volume)}</span><span>${compact(q.amount)}</span>
        <span class="caption watch-stamp">${sessionBadge(sessionOf(q))}${activity(q)}</span>${star(q.symbol)}</div>`).join('')
  }
  let html=drawRows()
  const sort=(k,n)=>`<button data-sort="${k}">${n} ${icon(sortKey===k&&direction===1?'arrowUp':'arrowDown',13)}</button>`
  const entries=Object.fromEntries(Object.keys(app.config).map(k=>[k,marketName(k)]))
  main.innerHTML=`<div class="page-head between"><h1>自选行情 <small class="muted">${app.watch.length}</small></h1>
    <div class="row gap">${refreshButton()}<button class="btn" data-alerts>${icon('clock',16)}到价提醒<i class="al-indicator" ${hasAlerts()?'':'hidden'}></i></button><button class="btn primary" data-search>${icon('plus',17)}添加自选</button></div></div>
    <div class="card panel">
    ${tabs({'':'全部',...entries,INDEX:'指数'},app.group,'group','scroll-row')}
    ${filtered.length?`<div class="watch-row caption"><span>名称 / 代码</span>${sort('price','最新价')}${sort('pct','涨跌幅')}${sort('change','涨跌额')}${sort('volume','成交量')}${sort('amount','成交额')}<span>行情时间</span><span>自选</span></div>
      <div class="watch-live">${html}</div>`:empty('暂无自选，搜索后点击星标即可添加','<button class="btn" data-search>查找证券</button>','star')}
    </div><p class="caption foot-note"><span class="watch-warning" hidden>连接中断，暂时保留上次报价 · </span>交易时前台检查报价 · A 股约每 2 秒，美股约每 1 秒 · 行情可能延迟，快照仅供查看</p>`
  $('.scroll-row',main).scrollLeft=scroll
  if(!filtered.length)return
  const live=$('.watch-live',main),warning=$('.watch-warning',main)
  dispose=pollQuotes({api,items:()=>filtered,paused:()=>dialog.open,receive:updates=>{
    warning.hidden=true
    for(const [i,q] of filtered.entries())filtered[i]=mergeQuote(q,updates[q.symbol])
    const next=drawRows()
    if(html!==next)live.innerHTML=html=next
  },failed:()=>{warning.hidden=false}})
}
document.addEventListener('click',async e=>{
  const b=e.target.closest('button')||e.target.closest('.rank-row,.watch-row')?.querySelector('[data-symbol]')
  if(!b)return
  const d=b.dataset
  try{
    if(d.route)go(d.route)
    else if(d.symbol)go('detail/'+d.symbol)
    else if(d.star)await pending(b,async()=>{await toggleWatch(d.star);if(app.route==='watch')await render(true)})
    else if('search'in d)search()
    else if('alerts'in d)openAlerts()
    else if(d.market){app.market=d.market;render()}
    else if('turnover'in d)turnoverDetails()
    else if('moves'in d)showMoves(d.moves)
    else if(d.calendar)await showCalendar(d.calendar)
    else if(d.heat)changeHeat(d.heat)
    else if(d.boardgroup)switchBoards(d.boardgroup)
    else if(d.concept||'concepts'in d)await showBoard(d.concept)
    else if(d.sector!=null||'sectors'in d)showSectors(d.sector)
    else if(d.rank)showRanking(+d.rank)
    else if(d.group!=null){app.group=d.group;render(true)}
    else if(d.sort){direction=sortKey===d.sort?-direction:-1;sortKey=d.sort;render(true)}
    else if(d.auth)openAuth(d.auth)
    else if('refresh'in d){b.classList.add('rotating');await render(true);b.classList.remove('rotating')}
    else if('cards'in d)await showCards()
    else if(d.tier)await chooseTier(d.tier)
    else if(Object.keys(d).length){
      if(!await tradeClick(b))await accountClick(b)
    }
  }catch(e){toast(e.message)}
})
document.addEventListener('keydown',e=>{
  if(e.key==='/'&&!dialog.open&&!e.ctrlKey&&!e.metaKey&&!['INPUT','TEXTAREA'].includes(e.target.tagName)){e.preventDefault();search()}
})
let refreshing=false
setInterval(async()=>{
  if(app.route!=='trade'||document.hidden||dialog.open||!app.user||refreshing)return
  try{
    refreshing=true
    await refreshTrade()
  }catch(e){toast(e.message)}finally{refreshing=false}
},5000)
Object.assign(app,{render,shell,go,search,endSession})
async function init(){
  try{
    Object.assign(app,await api('/api/start',{}))
    await render()
    if(!app.state)await getState()
    shell()
  }catch(e){main.innerHTML=empty(e.message,'<button class="btn" id="retry">重新连接</button>');$('#retry').onclick=init}
}
window.addEventListener('alerts-change',()=>{if($('.al-indicator'))$('.al-indicator').hidden=!hasAlerts()})
init()
