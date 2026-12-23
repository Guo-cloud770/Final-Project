import {feedName,marketZone,sessionOf,stampOf} from './clock.js'

const paths = {
  download:'M12 3v12m-5-5 5 5 5-5M4 15v4a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-4',
  pulse:'M2 12h5l3-8 4 16 3-8h5',
  external:'M14 4h6v6m0-6-9 9M9 5H5a1 1 0 0 0-1 1v13a1 1 0 0 0 1 1h13a1 1 0 0 0 1-1v-4',
  home:'M3 10 12 3l9 7v10a1 1 0 0 1-1 1h-5v-7H9v7H4a1 1 0 0 1-1-1Z',
  chart:'M3 19V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Zm4-3v-4m5 4V7m5 9V9',
  trade:'M3 7h17l-4-4m5 14H4l4 4M3 7v3m18 7v-3',
  user:'M16 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0ZM4 21a8 7 0 0 1 16 0Z',
  search:'M19 10.5a8 8 0 1 1-16 0 8 8 0 0 1 16 0ZM16.5 16.5 22 22',
  gift:'M3 8h18v4H3zM5 12v9h14v-9m-7-4v13m0-13C9 8 4 7 6 4c2-3 5 0 6 4Zm0 0c3 0 8-1 6-4-2-3-5 0-6 4Z',
  globe:'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0ZM2 12h20M12 2q-10 10 0 20 10-10 0-20Z',
  back:'M15 5l-7 7 7 7',chevron:'m9 5 7 7-7 7',down:'m5 9 7 7 7-7',
  check:'M4 12l5 5L20 6',close:'M6 6l12 12M6 18 18 6',
  refresh:'M20 10a8 8 0 1 0-2 7M20 4v6h-6',
  star:'m12 2 3.1 6.4 7 1-5 4.9 1.2 7-6.3-3.4-6.3 3.4 1.2-7-5-4.9 7-1Z',
  plus:'M12 5v14M5 12h14',minus:'M5 12h14',
  arrowUp:'M12 20V4m-6 6 6-6 6 6',arrowDown:'M12 4v16m-6-6 6 6 6-6',
  rise:'M2 18l7-7 4 4 9-10m-7 0h7v7',fall:'M2 6l7 7 4-4 9 10m-7 0h7v-7',
  trash:'M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7m4-7v7',
  clock:'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0ZM12 6v6l4 2',
  info:'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0ZM12 11v6M12 7v.2',
  eye:'M2 12q10-16 20 0-10 16-20 0ZM15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z',
  eyeOff:'M2 2l20 20M5 7l-3 5q6 10 15 6M9 5q7-3 13 7l-2 3',
  grid:'M3 3h8v10H3zM3 16h8v5H3ZM14 3h7v6h-7Zm0 9h7v9h-7z',
  bars:'M4 20v-6m5 6V4m5 16V9m5 11v-8',
  wallet:'M20 8V5a2 2 0 0 0-2-2H5a2 2 0 0 0 0 4h16v14H5a2 2 0 0 1-2-2V5m18 7h-6v4h6',
  shield:'M12 2 3 6v5q0 7 9 11 9-4 9-11V6ZM8 12l3 3 5-6',
  bot:'M7 7h10a4 4 0 0 1 4 4v5a4 4 0 0 1-4 4H7a4 4 0 0 1-4-4v-5a4 4 0 0 1 4-4ZM12 7V3m-1 0h2M8 12v3m8-3v3M1 12v3m22-3v3',
  sliders:'M3 6h6m4 0h8M3 18h10m4 0h4M9 4h4v4H9Zm4 12h4v4h-4Z',
  logout:'M10 3H4v18h6M9 12h12m-5-5 5 5-5 5',
  expand:'M4 9V4h5m6 0h5v5M4 15v5h5m6 0h5v-5',
  key:'M13 9a5 5 0 1 1-10 0 5 5 0 0 1 10 0ZM12 12l9 9m-4-4 3-3'
}
export const $ = (s, root=document) => root.querySelector(s)
export const app = {watch:[],config:{},market:'CN',wallet:'CN',section:'positions',route:'home',group:'',filter:'',version:0}
export const main=$('#main'), dialog=$('#dialog')
export function icon(name,size=20) {
  return `<svg class="ico i-${name}" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="${name==='bars'?3:1.9}" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${paths[name]||paths.info}"/></svg>`
}
export const esc = x => String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[c])
export const color = x => x>0?'up':x<0?'down':'flat'
export const valid = x => x!=null && x!=='' && isFinite(+x)
export const num = (x,d=2) => valid(x)?(+x).toLocaleString('en-US',{minimumFractionDigits:d,maximumFractionDigits:d}):'—'
export const price = x => valid(x)?num(x,Math.abs(x)<1||Math.round(x*1000)/1000!==+x?4:Math.round(x*100)/100!==+x?3:2):'—'
export const sign = (x,d=2) => (x>0?'+':'')+num(x,d)
export const pct = x => valid(x)?sign(x)+'%':'—'
export function compact(x,d=2){
  if(!valid(x)) return '—'
  for(const [v,s] of [[1e12,'万亿'],[1e8,'亿'],[1e4,'万']]) if(Math.abs(x)>=v) return num(x/v,d)+s
  return num(x,0)
}
export const active = b => b?'active':''
export const marketName = m => app.config[m]?.name || '指数'
export const hasMargin = market => /^(CN|US)(FUT|OPT)$/.test(market)
export const marginName = item => item?.marginMode==='isolated'?'逐仓':'全仓'
export const isWatched = sym => app.watch.includes(sym)
export const star = sym => `<button class="square star ${active(isWatched(sym))}" data-star="${esc(sym)}" aria-label="${isWatched(sym)?'移出自选':'加自选'}">${icon('star',19)}</button>`
export const loading = (label='正在加载…') => `<div class="loading"><span class="spinner"></span>${label}</div>`
export const empty = (msg, extra='',img='chart') => `<div class="empty">${icon(img,36)}<span>${esc(msg)}</span>${extra}</div>`
export const tabs = (obj,val,key,cls='segments') => `<div class="${cls}">${Object.entries(obj).map(([m,label])=>`<button class="${active(m===val)}" data-${key}="${esc(m)}">${esc(label)}</button>`).join('')}</div>`
export function statusText(q) {
  const s=sessionOf(q), stamp=stampOf(q)
  return [s?.state==='holiday'?s.reason+'休市':s?.label, q.lagLabel, feedName(q.source),
    stamp && marketZone(q)+' '+stamp].filter(Boolean).map(esc).join(' · ')
}
export const label = (q) => `<span class="symbol-name"><b>${esc(q.name)}</b><small>${esc(q.code)}${q.snapshot?' · 快照':q.stale&&(!q.session||q.session.state==='open')?' · 待更新':''}</small></span>`
let timer
export function toast(message){
  const t=$('#toast')
  t.textContent=message
  t.classList.add('visible')
  clearTimeout(timer)
  timer=setTimeout(()=>t.classList.remove('visible'),3000)
}
export async function api(url,data){
  const opts={headers:{'X-Paper':'1'},signal:AbortSignal.timeout(25000)}
  if(app.sessionId)opts.headers['X-Paper-Session']=app.sessionId
  if(data) Object.assign(opts,{method:'POST',headers:{...opts.headers,'Content-Type':'application/json'},body:JSON.stringify(data)})
  let res
  try{res=await fetch(url,opts)}catch{throw Error('本地服务未连接或响应超时，请检查服务后重试')}
  const result=await res.json()
  if(!res.ok) throw Error(result.error||'请求失败')
  return result
}
export async function toggleWatch(sym){
  const add=!isWatched(sym)
  app.watch=(await api('/api/watch',{symbol:sym,add})).watch
  document.querySelectorAll('[data-star]').forEach(b=>{
    if(b.dataset.star===sym) b.outerHTML=star(sym)
  })
  toast(add?'已加入自选':'已移出自选')
  return add
}
export function modal(title,body,cls=''){
  dialog.className=cls
  dialog.innerHTML=`<div class="modal-h"><h2 id="modal-title">${esc(title)}</h2><button class="square" data-close aria-label="关闭">${icon('close',21)}</button></div><div class="modal-body">${body}</div>`
  if(!dialog.open) dialog.showModal()
  dialog.scrollTop=0
}
dialog.addEventListener('close',()=>{if(!dialog.open)dialog.replaceChildren()})
dialog.addEventListener('click',e=>{
  if(e.target.closest('[data-close]')) dialog.close()
  if(e.target===dialog){
    const r=dialog.getBoundingClientRect()
    if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)dialog.close()
  }
})
export function errorIn(root,error) {
  const target=$('.form-error',root)
  if(target) target.textContent=error.message
  else toast(error.message)
}
export async function pending(button, task){
  if(button.disabled)return
  button.disabled=true
  try{await task()}catch(e){errorIn(button.closest('form')||dialog,e)}
  finally{button.disabled=false}
}
export async function getState(){
  return app.state=(await api('/api/state')).state
}
export async function action(payload){
  const result=await api('/api/trade',payload)
  app.state=result.state
  toast(result.message)
  return result
}
export function source(q){
  return `<span class="stream ${q.stale||q.snapshot||q.source?.includes('快照')?'sim':''}" title="${statusText(q)}">${q.stale&&!q.snapshot&&!q.lagLabel&&q.session?.state==='open'?'等待更新 · ':''}${statusText(q)}</span>`
}
export function refreshButton(){
  return `<button class="square" data-refresh aria-label="刷新行情">${icon('refresh',17)}</button>`
}
