import { $,app,main,dialog,api,icon,esc,modal,num,compact,pct,color,tabs,toast,pending,marketName,hasMargin,marginName } from './ui.js'

const demo='00000000001'
const titles={login:'登录模拟盘',register:'注册模拟账户',recover:'重设登录密码',password:'修改登录密码',bind:'绑定验证方式'}
const rememberDays=()=>Number.isSafeInteger(app.rememberDays)&&app.rememberDays>0?app.rememberDays:30
let changingSession=false

function syncSettings(){
  const toggle=$('[data-remember]',main)
  if(!toggle)return
  toggle.setAttribute('aria-checked',String(app.remembered===true))
  $('#remember-tip',main).textContent=app.remembered
    ?`此浏览器 ${rememberDays()} 天内免登录。退出登录后自动清除。`
    :'仅保留当前登录。公共电脑用完后请退出登录。'
  for(const b of main.querySelectorAll('[data-remember],[data-auth],[data-logout],[data-delete-account]'))b.disabled=changingSession
}
async function changeSession(task){
  if(changingSession)return
  changingSession=true
  syncSettings()
  try{await task()}finally{changingSession=false;syncSettings()}
}

function tierFields(){
  return `<details><summary>选择七个账户的初始资金</summary><div class="tier-list">${Object.entries(app.config).map(([key,c])=>`
   <label class="between">${c.name}<select name="${key}">${c.tiers.map(n=>`<option value="${n}">${num(n,0)} ${c.currency}</option>`).join('')}</select></label>`).join('')}</div></details>`
}
function showRecovery(key,reset){
  modal('请保存登录凭据',`<div class="stack">
   <div class="note">请单独记下资金账号和恢复密钥。密钥只在这里显示一次，重设密码会使原密钥失效。</div>
   <label class="field">资金账号<input readonly value="${esc(app.user.account)}"></label>
   <label class="field">一次性恢复密钥<input readonly autocomplete="off" value="${esc(key)}"></label>
   ${reset?'<p class="caption">密码已更新，「记住我」已关闭。可在「我的」重新开启，或下次登录时勾选。</p>':''}
   <button class="btn primary large" data-close>我已保存</button>
  </div>`)
}
const passwordField=(label,name,placeholder,make=false)=>`<label class="field">${label}<input type="password" name="${name}" autocomplete="${make?'new':'current'}-password" placeholder="${placeholder}" ${make?'minlength="8"':''} maxlength="128" required></label>`
export function openAuth(page='login',mode){
  if(changingSession)return
  const login=page==='login',reg=page==='register',recover=page==='recover',bind=page==='bind',change=page==='password'
  const remember=dialog.open?$('#auth-form [name=remember]',dialog)?.checked??true:true
  const p=app.providers
  let options=login?{password:'账号密码',code:'验证码'}:reg?{email:'Gmail / QQ 邮箱',phone:'手机号'}:recover?{recovery:'恢复密钥',code:'验证码'}:{}
  mode=mode||(bind?(app.user.phone?'email':'phone'):Object.keys(options)[0])
  const phone=mode==='phone',otp=mode==='code'||phone||((reg||bind)&&p.email)
  const allowDemo=(phone||mode==='code')&&p.demo
  const addr=reg||bind?'contact':'login'
  const tel=phone||mode==='code'&&!p.email
  const hint=tel?'手机号':mode==='code'?'手机号或邮箱':reg||bind?'Gmail 或 QQ 邮箱':'资金账号、邮箱或手机号'
  const tips=tel&&!p.phone?'未接入真实短信。测试号仅供本机演示，验证码会在电脑上独立弹窗显示。请勿与他人共用测试号。':
    reg&&!phone&&!p.email?'本机课堂版将邮箱用作登录名，暂不验证归属。请使用模拟盘专用密码，切勿输入邮箱原密码。':
    reg?'请为模拟盘设置独立密码，切勿输入邮箱原密码。':bind&&!p.email&&!phone?'还未配置邮件发送服务，暂时无法绑定邮箱。':''
  modal(titles[page],`<form class="stack" id="auth-form" method="post" autocomplete="on">
    ${Object.keys(options).length?tabs(options,mode,'authmode','segments full'):''}
    ${change||bind?`<input type="text" id="auth-user" autocomplete="username" value="${esc(app.user.account)}" readonly hidden>`:''}
    ${!change?`<label class="field">${hint}<input name="${addr}" type="${tel?'tel':reg||bind?'email':'text'}" autocomplete="${bind?(tel?'tel':'email'):'username'}" autocapitalize="none" spellcheck="false" required maxlength="100" placeholder="请输入${hint}"></label>`:''}
    ${allowDemo?`<div class="between caption"><span>演示号码 0000000 + 任意四位数字</span><button type="button" class="link" id="demo-phone">填入测试号</button></div>`:''}
    ${tips?`<p class="note">${tips}</p>`:''}
    ${otp?`<div class="row gap"><input name="code" aria-label="验证码" inputmode="numeric" autocomplete="one-time-code" maxlength="6" pattern="[0-9]{6}" required placeholder="六位验证码"><button type="button" id="get-code" class="btn pale">获取验证码</button></div><div class="caption" id="code-tip" hidden></div>`:''}
    ${reg?'<label class="field">用户名<input name="name" autocomplete="nickname" minlength="2" maxlength="18" placeholder="2 至 18 个字符" required></label>':''}
    ${recover&&mode==='recovery'?'<label class="field">一次性恢复密钥<input name="recovery" type="password" autocomplete="off" placeholder="注册或修改密码时生成的 24 位密钥" required></label>':''}
    ${change?passwordField('当前密码','oldPassword','输入当前密码'):''}
    ${login&&mode==='code'?'':passwordField(reg?'设置独立密码':change||recover?'新密码':'模拟盘密码','password',login||bind?'输入模拟盘密码':'至少 8 位',reg||recover||change)}
    ${reg?tierFields():''}
    ${login||reg?`<label class="auth-remember">
      <input type="checkbox" name="remember" autocomplete="off" ${remember?'checked':''}>
      <span>在此浏览器记住我<small class="caption">${rememberDays()} 天内再次打开可免登录。使用公共电脑请取消勾选。</small></span>
    </label>`:''}
    <div class="form-error" role="alert"></div>
    <button type="submit" class="btn primary large">${login?'登录':reg?'创建资金账号':bind?'确认绑定':'确认修改'}</button>
    ${login?'<div class="between"><button type="button" class="link" data-auth="register">注册新账号</button><button type="button" class="muted" data-auth="recover">忘记密码？</button></div><p class="caption">未登录时可直接体验。登录或注册后会切换到独立账户，体验资金和委托不转入。</p>':reg||recover?'<button type="button" class="link" data-auth="login">返回登录</button>':''}
  </form>`)
  const form=$('#auth-form')
  form.querySelectorAll('[data-authmode]').forEach(b=>{
    b.type='button'
    b.onclick=()=>openAuth(page,b.dataset.authmode)
  })
  if(allowDemo)$('#demo-phone').onclick=()=>{form.elements[addr].value=demo;form.elements[addr].focus()}
  if(otp)$('#get-code').onclick=async e=>{
    const b=e.currentTarget,v=form.elements[addr].value.trim()
    b.disabled=true
    try{
      $('.form-error',form).textContent=''
      await api('/api/code',{contact:v})
      if(!form.isConnected)return
      $('#code-tip').hidden=false
      $('#code-tip').textContent=v.startsWith('0000000')?'请查看本机弹窗，验证码 5 分钟有效。':'已发送验证码，5 分钟内有效。'
      let seconds=60
      b.textContent=seconds+'s'
      const timer=setInterval(()=>{
        if(!b.isConnected||!--seconds){clearInterval(timer);b.textContent='重新获取';b.disabled=false}
        else b.textContent=seconds+'s'
      },1000)
    }catch(err){$('.form-error',form).textContent=err.message;b.disabled=false}
  }
  form.onsubmit=e=>{
    e.preventDefault()
    pending($('[type=submit]',form),()=>changeSession(async()=>{
      const data=Object.fromEntries(new FormData(form))
      data.mode=mode
      if(login||reg)data.remember=form.elements.remember.checked
      if(reg){
        data.tiers={}
        for(const key of Object.keys(app.config)){data.tiers[key]=Number(data[key]);delete data[key]}
        if(mode==='email'&&!/@(gmail|qq)\.com$/i.test(data.contact))throw Error('请输入 Gmail 或 QQ 邮箱')
      }
      const {recovery,...profile}=await api('/api/'+page,data)
      if(change||recover)profile.remembered=false
      Object.assign(app,profile,{state:null,section:'positions',wallet:'CN',group:''})
      app.go('me')
      if(recovery)showRecovery(recovery,change||recover)
      else toast(bind?'已更新验证方式':'登录成功')
    }))
  }
}
function confirmDeletion(){
  const {account}=app.user, session=app.sessionId
  if(app.user.guest||!session||!/^\d{8}$/.test(account))return toast('请先登录要注销的资金账户')
  // No form or submit button here. Typing a password and pressing Enter
  // must never start an irreversible operation.
  modal('注销账户',`<div class="stack" id="account-removal">
    <div class="account-warning">
      <h3>永久删除资金账号 ${esc(account)}</h3>
      <p>将从本机永久删除此模拟账户的全部资金、持仓、订单和自选，并清除该账号的登录状态及此浏览器中的到价提醒。其他账号不受影响。</p>
      <strong>操作无法撤销。独立备份和行情授权不受影响。</strong>
    </div>
    <label class="field">当前模拟盘密码<input id="removal-password" type="password" autocomplete="off" maxlength="128" required placeholder="请输入当前模拟盘密码"></label>
    <div class="form-error" role="alert"></div>
    <div class="lb-confirm"><button type="button" class="btn" data-close>取消</button>
      <button type="button" class="btn account-danger" id="confirm-removal" disabled>确认注销</button></div>
  </div>`)
  const root=$('#account-removal',dialog),password=$('#removal-password',root)
  const confirm=$('#confirm-removal',root),error=$('.form-error',root)
  root.onkeydown=e=>{if(e.key==='Enter')e.preventDefault()}
  password.oninput=()=>{
    confirm.disabled=changingSession||!password.value
    error.textContent=''
  }
  confirm.onclick=()=>changeSession(async()=>{
    if(confirm.disabled||!password.value||!dialog.open||!root.isConnected)return
    if(session!==app.sessionId||account!==app.user.account)return dialog.close()
    const preventClose=e=>{e.preventDefault();e.stopImmediatePropagation()}
    dialog.addEventListener('cancel',preventClose)
    dialog.addEventListener('click',preventClose,true)
    confirm.disabled=password.disabled=true
    confirm.textContent='正在注销…'
    try{
      await api('/api/delete-account',{password:password.value,account,confirm:true})
      password.value=''
      if(session===app.sessionId)app.endSession(true)
    }catch(e){
      password.value=''
      password.disabled=false
      confirm.textContent='确认注销'
      if(root.isConnected){
        error.textContent=e.message
        password.focus()
      }else toast(e.message)
    }finally{
      dialog.removeEventListener('click',preventClose,true)
      dialog.removeEventListener('cancel',preventClose)
    }
  })
}
function mountLongbridge(root){
  const session=app.sessionId
  const badge=$('.lb-badge',root),message=$('.lb-message',root)
  const start=$('.lb-bind',root),remove=$('.lb-unlink',root),retry=$('.lb-retry',root)
  const labels={connected:'已连接',waiting:'等待授权',unbound:'未绑定',offline:'离线模式',error:'连接异常'}
  let stopped=false,busy=false,confirming=false,timer,status
  const active=()=>!stopped&&session===app.sessionId&&root.isConnected
  async function update(action){
    if(!active()||busy||confirming)return
    clearTimeout(timer)
    busy=true
    start.disabled=remove.disabled=retry.disabled=true
    try{
      status=await api('/api/longbridge',action?{action}:undefined)
      if(!active())return
      const {state,bound}=status,waiting=state==='waiting'
      badge.textContent=labels[state]
      badge.dataset.state=state
      message.textContent=status.message
      start.hidden=false
      start.textContent=waiting?'授权中…':bound?'重新授权':'绑定长桥'
      start.disabled=waiting||state==='offline'
      remove.hidden=!waiting&&!bound
      remove.disabled=false
      remove.textContent=waiting?(bound?'取消并解绑':'取消等待'):'解绑'
      retry.hidden=state!=='offline'&&state!=='error'
      if(waiting&&!document.hidden)timer=setTimeout(()=>update(),1500)
    }catch(error){
      if(!active())return
      badge.dataset.state='error'
      badge.textContent='不可用'
      message.textContent=error.message
      start.hidden=remove.hidden=true
      retry.hidden=false
    }finally{
      retry.disabled=false
      busy=false
    }
  }
  start.onclick=()=>update('start')
  retry.onclick=()=>update()
  remove.onclick=()=>{
    const waiting=status.state==='waiting'
    clearTimeout(timer)
    confirming=true
    let confirmed=false
    modal(waiting?'取消长桥授权':'解除长桥绑定',`<div class="stack">
      <p>${waiting?'将取消正在等待的授权，并移除本机已保存的长桥授权。':'将移除本机的长桥授权。'}桌面版和网页版仍可使用其他已连接的行情源及公开行情。模拟账户不受影响。</p>
      <div class="lb-confirm"><button class="btn" data-close>返回</button>
        <button class="btn primary" id="lb-confirm">${waiting?'确认取消':'确认解绑'}</button></div></div>`)
    dialog.addEventListener('close',()=>{
      confirming=false
      update(confirmed?'disconnect':undefined)
    },{once:true})
    $('#lb-confirm',dialog).onclick=()=>{
      confirmed=true
      dialog.close()
    }
  }
  function visibility(){
    clearTimeout(timer)
    if(!document.hidden)update()
  }
  document.addEventListener('visibilitychange',visibility)
  update()
  return ()=>{
    stopped=true
    clearTimeout(timer)
    document.removeEventListener('visibilitychange',visibility)
  }
}

function providerLink(p){
  const hosts={ifind:'quantapi.10jqka.com.cn',qmt:'knowledge.thinktrader.net',sina:'zyhub.finance.sina.cn'}
  if(!p.url?.startsWith('https://'+hosts[p.id]+'/'))return ''
  return `<a class="link" href="${esc(p.url)}" target="_blank" rel="noopener noreferrer">${esc(p.link)} ${icon('external',14)}</a>`
}

function sinaRow(p){
  const offline=p.state==='offline',enabled=p.bound&&p.daily===50
  const badge=offline?'不可用':!p.bound?'未绑定':p.state==='connected'?'已检测':
    p.state==='error'?'连接异常':'已保存 · 未验证'
  const used=Number.isInteger(p.used)&&p.used>=0?p.used:null
  const details=['connected','error','offline'].includes(p.state)?p.message||'':''
  return `<div class="provider-row sina-source" data-provider="sina">
    <div class="between">
      <div class="row gap"><b>${esc(p.name)}</b><span class="tag lb-badge" data-state="${esc(p.state)}">${badge}</span></div>
      <div class="row gap provider-actions">
        <button class="btn pale" data-grant="save">${p.bound?'更换密钥':'保存密钥'}</button>
        ${p.bound&&!offline?'<button class="btn" data-grant="check">单次检测</button>':''}
        ${p.bound?'<button class="muted" data-grant="disconnect">解绑</button>':''}
      </div>
    </div>
    ${details?`<p class="caption">${esc(details)}</p>`:''}
    ${p.bound?`<div class="sina-usage between">
      <div>
        ${details.includes('/50 次')?'':`<b>自动取数${enabled?'已开启':'已暂停'}</b> · 今日已用 ${used??'—'} / 50 次`}
        <p class="caption">每只证券每次 0.02 元，检测计入用量。桌面版和网页版共享额度。</p>
      </div>
      ${enabled?'<button class="btn" data-grant="pause">暂停新浪</button>':
        offline?'':'<button class="btn pale" data-grant="enable">开启自动取数</button>'}
    </div>`:'<p class="caption">仅保存密钥不收费，默认暂停自动取数。每只证券每次查询 0.02 元。</p>'}
  </div>`
}

function mountQuoteProviders(root){
  const session=app.sessionId,list=$('.provider-list',root),refresh=$('.provider-refresh',root)
  const error=$('.form-error',root),labels={connected:'已连接',saved:'已保存',unbound:'未连接',offline:'不可用',error:'连接异常'}
  let providers=[],busy=false,stopped=false
  const active=()=>!stopped&&root.isConnected&&session===app.sessionId&&!app.user?.guest
  function render(){
    list.innerHTML=providers.map(p=>{
      if(p.id==='sina')return sinaRow(p)
      const badge=labels[p.state]||'未知状态',offline=p.state==='offline'
      return `<div class="provider-row between" data-provider="${esc(p.id)}">
        <div><div class="row gap"><b>${esc(p.name)}</b><span class="tag lb-badge" data-state="${esc(p.state)}">${badge}</span></div>
          ${p.message&&p.message!==badge?`<p class="caption">${esc(p.message)}</p>`:''}
        </div>
        <div class="row gap provider-actions">
          ${offline?providerLink(p):`<button class="btn pale" data-grant="bind">${p.bound?'重新连接':'绑定'}</button>`}
          ${p.bound&&!offline?'<button class="btn" data-grant="check">检测</button>':''}
          ${p.bound?'<button class="muted" data-grant="disconnect">解绑</button>':''}
        </div>
      </div>`
    }).join('')
  }
  function open(p,bind){
    const qmt=p.id==='qmt',save=bind&&p.id==='sina'
    modal(save?'保存新浪财经密钥':(bind?(p.bound?'重新连接':'绑定'):'解绑')+p.name,`<div class="stack provider-dialog">
      ${bind?`<div class="note">${esc(p.help)} ${providerLink(p)}</div>
        <label class="field">${esc(p.field)}
          <input autocomplete="off" autocapitalize="none" spellcheck="false" data-1p-ignore data-lpignore="true"
            ${qmt?'type="text" inputmode="numeric" maxlength="5" value="58610"':'type="password" maxlength="8192" placeholder="请粘贴接口凭据，勿输入登录密码"'}>
        </label>
        <p class="caption">${save?'仅在本机保存密钥，不验证、不计费。保存后暂停新浪自动取数。单次检测和自动取数均需另行确认。':
          `将用浦发银行（600000）验证行情，成功后在本机保存${qmt?'端口':'接口凭据'}。${p.bound?'验证成功后才会替换原连接。':''}`}</p>`
        :`<p>确认移除本机的${esc(p.name)}行情授权？同一系统用户的桌面版和网页版将同时断开此来源，其他行情源和模拟账户不受影响。</p>`}
      <div class="form-error" role="alert"></div>
      <div class="lb-confirm"><button type="button" class="btn" data-close>取消</button>
        <button type="button" class="btn primary">${save?'仅保存密钥':bind?'验证并保存':'确认解绑'}</button></div></div>`)
    const box=$('.provider-dialog',dialog),input=$('input',box)
    if(input){
      dialog.addEventListener('close',()=>{input.value=''},{once:true})
      input.focus()
      if(qmt)input.select()
    }
    $('.primary',box).onclick=()=>update(p,save?'save':bind?'bind':'disconnect',box)
  }
  function confirmSina(p,check){
    modal(check?'单次检测新浪行情':'开启新浪自动取数',`<div class="stack provider-dialog sina-cost">
      ${check?`<p>将查询一次浦发银行（600000）行情，费用为 <strong>0.02 元</strong>。本次检测不会更改自动取数设置。</p>`:
        `<p>开启后将自动查询新浪行情。每只证券每次 <strong>0.02 元</strong>，每天最多 <strong>50 次，约 1 元</strong>。批量查询按证券数量计次。</p>
        <p>可随时点击「暂停新浪」，其他行情来源继续工作。</p>`}
      <div class="note">检测和自动查询共用每日 50 次额度，同一系统用户的桌面版和网页版共享。费用由新浪计收，模拟盘不会自动充值。</div>
      <div class="form-error" role="alert"></div>
      <div class="lb-confirm"><button type="button" class="btn" data-close>取消</button>
        <button type="button" class="btn primary">${check?'确认检测 0.02 元':'确认开启'}</button></div></div>`)
    const box=$('.provider-dialog',dialog)
    $('.primary',box).onclick=()=>check?update(p,'check',box):update(p,'limit',box,50)
  }
  async function update(p,action,box,daily){
    const current=()=>box?.isConnected&&dialog.open
    if(!active()||busy||(box&&!current()))return
    const input=box&&$('input',box),confirm=box&&$('.primary',box)
    const issue=box?$('.form-error',box):error
    if(input&&p.id!=='qmt'&&!input.value.trim()){
      issue.textContent='请填写接口凭据'
      return input.focus()
    }
    error.textContent=issue.textContent=''
    busy=refresh.disabled=true
    const button=confirm||(action==='check'&&$(`[data-provider="${p.id}"] [data-grant="check"]`,root))
    const label=button?.textContent
    if(button)button.textContent=action==='disconnect'?'解绑中…':action==='save'||action==='limit'?'保存中…':'检测中…'
    if(confirm)confirm.disabled=true
    if(input)input.disabled=true
    for(const b of list.querySelectorAll('button'))b.disabled=true
    try{
      const request=api('/api/quote-providers',input?{provider:p.id,action,key:input.value.trim()}:
        action==='limit'?{provider:p.id,action,daily}:p?{provider:p.id,action}:undefined)
      // api serializes the POST synchronously. Do not retain the entry while waiting.
      if(input)input.value=''
      const result=await request
      if(!active())return
      providers=result.providers.filter(row=>['ifind','qmt','sina'].includes(row.id))
      render()
      if(current())dialog.close()
    }catch(e){
      if(!active())return
      if(!providers.length)list.replaceChildren()
      if(p?.id==='sina'&&action==='check'){
        // A failed request may count against the quota. Never retry a paid query.
        if(current())dialog.close()
        try{
          const result=await api('/api/quote-providers')
          if(active()){
            providers=result.providers.filter(row=>['ifind','qmt','sina'].includes(row.id))
            render()
          }
        }catch{}
        if(active())error.textContent=e.message
      }else if(action==='check'){
        p.state='error'
        p.message=e.message
        render()
      }else if(current()){
        issue.textContent=e.message
        if(input){input.disabled=false;input.focus()}
      }else error.textContent=e.message
    }finally{
      if(input)input.value=''
      if(button)button.textContent=label
      if(confirm)confirm.disabled=false
      busy=refresh.disabled=false
      for(const b of list.querySelectorAll('button'))b.disabled=false
    }
  }
  list.onclick=e=>{
    const button=e.target.closest('[data-grant]')
    if(!button||busy||!active())return
    const p=providers.find(item=>item.id===button.closest('[data-provider]').dataset.provider)
    if(!p)return
    const action=button.dataset.grant
    if(p.id==='sina'){
      if(action==='save'||action==='disconnect')open(p,action==='save')
      else if(p.bound&&action==='pause')update(p,'limit',null,0)
      else if(p.bound&&(action==='check'||action==='enable'))confirmSina(p,action==='check')
      return
    }
    if(action==='check')update(p,action)
    else if(action==='bind'||action==='disconnect')open(p,action==='bind')
  }
  refresh.onclick=()=>update()
  function visibility(){if(!document.hidden&&!dialog.open)update()}
  document.addEventListener('visibilitychange',visibility)
  update()
  return ()=>{
    stopped=true
    document.removeEventListener('visibilitychange',visibility)
    const input=$('.provider-dialog input',dialog)
    if(input)input.value=''
  }
}

export function renderAccount(){
  const u=app.user,s=app.state
  main.innerHTML=`<div class="page-head between"><h1>我的</h1>${!u.guest?'<button class="muted row gap" data-logout>'+icon('logout',17)+'退出登录</button>':''}</div>
    <div class="two-grid profile">
      <section class="card panel between">
        <div class="row gap"><div class="avatar">${u.guest?icon('user',26):esc(Array.from(u.name)[0])}</div><div><h2>${esc(u.name)}</h2><p class="muted">${u.guest?'当前使用本机体验账户':'资金账号　'+esc(u.account)}</p></div></div>
        ${u.guest?'<button class="btn primary" data-auth="login">登录 / 注册</button>':'<button class="btn" data-auth="password">修改密码</button>'}
      </section>
      <section class="card panel between"><div><h2>${icon('gift')}资金重置卡　${s.cards} 张</h2><p class="muted">每日领取 1 张，集齐 3 张可重置一个账户</p></div><button class="btn pale" data-cards>${s.claimed?'今日已领':'立即领取'}</button></section>
    </div>
    <section class="card panel lb-account between">
      <div>
        <div class="row gap"><h2>${icon('pulse')}长桥行情</h2><span class="tag lb-badge">${u.guest?'个人只读':'查询中'}</span></div>
        <p class="lb-message" role="status">${u.guest?'登录本机资金账户后可绑定长桥。':'正在读取本机授权状态…'}</p>
        <p class="caption">个人只读授权，请在长桥官方页面仅勾选「基础行情」。权限由长桥决定，换设备后需重新授权。</p>
      </div>
      <div class="row gap lb-actions">
        ${u.guest?'<button class="btn pale" data-auth="login">登录后绑定</button>':`
          <button class="btn lb-retry" hidden>刷新状态</button>
          <button class="btn lb-unlink" hidden>解绑</button>
          <button class="btn primary lb-bind" hidden>绑定长桥</button>`}
      </div>
    </section>
    <section class="card panel provider-account">
      <div class="between"><h2>${icon('key')}个人行情授权</h2>
        ${u.guest?'<button class="btn pale" data-auth="login">登录后绑定</button>':`<button class="link provider-refresh">${icon('refresh',15)}刷新状态</button>`}
      </div>
      ${u.guest?'<p class="caption">登录本机资金账户后可连接同花顺、兴业证券或新浪财经。</p>':`
        <p class="caption">四个行情源可同时连接。授权后可查询多只沪深股票，按每只证券的原始时间与公开行情比较，显示较新的有效报价。新浪逐只计费。</p>
        <div class="provider-list" aria-live="polite">正在读取授权状态…</div>
        <div class="form-error" role="alert"></div>
        <p class="caption">同一系统用户的桌面版与网页版共享授权。仅查询行情，不读取交易账户。检测和自动查询会使用接口额度。</p>`}
    </section>
    <section class="card panel portfolio">
      <div class="between"><h2>${icon('wallet')}模拟资金账户</h2><span class="caption">各市场独立结算</span></div>
      <div class="port-row caption"><span>交易账户</span><span>初始资金</span><span>账户权益</span><span>总盈亏</span><span>收益率</span><span>资金管理</span></div>
      ${Object.entries(s.wallets).map(([m,w])=>`<div class="port-row">
        <button data-wallet="${m}">${marketName(m)} <small>${app.config[m].currency}${hasMargin(m)?' · '+marginName(w):''}</small></button><span>${num(w.initial,0)}</span><b>${num(w.equity)}</b>
        <span class="${color(w.pnl)}">${num(w.pnl)}</span><b class="${color(w.pct)}">${pct(w.pct)}</b>
        <button data-tier="${m}" class="link" ${w.locked?'disabled':''}>${w.locked?'爆仓锁定':w.canConfigure?'选择档位':'重置资金'}</button>
      </div>`).join('')}
    </section>
    <div class="two-grid profile lower">
      <section class="card panel"><h2>${icon('shield')}登录与隐私</h2>
        ${u.guest?'<p class="muted">体验账户依赖本机浏览器会话，清除 Cookie 后无法找回。注册后可通过资金账号和密码登录。</p><button data-auth="register" class="link">创建本地账号</button>':
          `<div class="between"><span>邮箱登录</span>${u.email?'已设置': '<button class="link" data-auth="bind">绑定邮箱</button>'}</div>
          <div class="between"><span>手机验证</span>${u.phone?'已设置':'<button class="link" data-auth="bind">绑定手机</button>'}</div>
          <div class="between"><div><span id="remember-label">在此浏览器记住我</span><small id="remember-tip" class="caption"></small></div>
            <button class="remember-switch" type="button" role="switch" aria-labelledby="remember-label" aria-describedby="remember-tip" data-remember></button></div>
          <button type="button" class="between account-remove" data-delete-account>注销账户 ${icon('chevron',16)}</button>`}
      </section>
      <section class="card panel"><h2>${icon('info')}课堂模拟规则</h2><p class="muted">手动委托要求行情延迟 ≤ 20 分钟，超时等待新成交，旧快照不参与。所有资金均为模拟，不向券商提交委托。</p><button class="link" data-rules>查看交易与重置规则</button></section>
    </div>`
  if(!u.guest){
    syncSettings()
    const stopLongbridge=mountLongbridge($('.lb-account',main))
    const stopProviders=mountQuoteProviders($('.provider-account',main))
    return ()=>{stopLongbridge();stopProviders()}
  }
}
export async function accountClick(b){
  if('remember'in b.dataset&&!app.user.guest)return changeSession(async()=>{
    const profile=await api('/api/remember',{remember:!app.remembered})
    Object.assign(app,profile)
    toast(app.remembered?`已开启，${rememberDays()} 天内可免登录`:'已关闭「记住我」，当前登录不受影响')
  })
  if('deleteAccount'in b.dataset&&!changingSession)return confirmDeletion()
  if('logout'in b.dataset)return changeSession(async()=>{
    await api('/api/logout',{})
    app.endSession()
  })
  if('rules'in b.dataset)modal('模拟盘规则',`<div class="stack">
    <h3>独立账户与重置</h3><p>首次委托前可免费调档。每个账户独立计算盈亏。权益降到零或以下会清仓并锁定至北京时间次日，自动恢复当前初始资金。每天可领一张重置卡，手动重置消耗三张。</p>
    <h3>委托与成交</h3><p>买入或平空时，撮合价不高于限价才可成交。卖出或开空时，撮合价不低于限价才可成交。部分成交后仅可撤销余量。A 股步长 100 股，港美股 1 股，允许当日回转。</p>
    <p>手动委托仅使用带时间戳、延迟不超过 20 分钟（含 1200 秒）的行情。超时等待新成交，旧快照不参与。按下单后收到的逐笔成交价和数量撮合，缺少逐笔时按报价和新增成交量估算。Agent 和到价提醒仍只使用 60 秒内的有效报价。</p>
    <h3>滑点与保护价</h3><p>模拟买入价上调，卖出价下调。限价单的滑点止于限价。市价单可手填保护价，留空时默认按参考价向不利方向偏移 1%（期权 3%），下单时固定。计入滑点后超出市价保护价会撤销未成交部分。Agent 的市价保护幅度最多为 1%。</p>
    <h3>资金冻结与手续费</h3><p>开仓预算包含预留手续费。买入按保护价冻结，开空按保护价与下单参考价中的较高者冻结。合约按乘数和杠杆计算保证金，平仓只冻结可平数量。模拟手续费按同一委托的累计成交额或份数收取，最低收费只计一次。滑点已计入成交价，手续费计入已实现盈亏。各市场采用教学模拟费率，可在委托窗口查看。</p>
    <h3>合约与杠杆</h3><p>期货、期权可以做多或做空。保证金为报价乘以合约乘数和数量，再除以杠杆。高杠杆可能快速耗尽权益。杠杆为课堂实验设置，未模拟行权、换月和到期交割。请提前平仓。</p>
    <h3>全仓与逐仓</h3><p>各期货、期权账户可在空仓且没有挂单时独立切换。全仓由该账户的全部权益共同承担盈亏，归零时全部强平。逐仓按同一合约合并后的保证金限制亏损，开仓手续费另计。逐仓强平只平该合约、撤销该合约的挂单。账户仍有权益时，其他合约可继续交易。</p>
    <h3>行情与隐私</h3><p>默认使用公开数据和带时间的快照。可在本机连接长桥、同花顺 iFinD、兴业证券 QMT 和新浪财经智研的只读行情，缺失字段留空。账户保存在本机。演示号码仅供本机测试，同一电脑上的其他人可能看到弹窗。云端 Agent 需自行配置并可能产生费用。</p>
  </div>`)
}
