(()=>{
  const $=selector=>document.querySelector(selector)
  const localFile=location.protocol==='file:'
  let packages={}
  try{packages=JSON.parse(document.body.dataset.packages)}catch{}
  const os=navigator.userAgentData?.platform||navigator.platform
  const device=/win/i.test(os)?'windows':/mac/i.test(os)&&navigator.maxTouchPoints<2?'mac':/linux/i.test(os)&&!/android/i.test(navigator.userAgent)?'linux':''
  const systems=[
    ['windows','Windows',[['x64','x64 · 安装程序']]],
    ['mac','macOS',[['arm64','Apple 芯片'],['x64','Intel 芯片']]],
    ['linux','Linux',[['x64','x64 · Intel / AMD'],['arm64','ARM64']]]
  ]
  const recommended=$('#recommended')
  const cards=$('#cards')
  const control=document.body.dataset.control
  if(!localFile&&control){
    $('#stop-guide').hidden=false
    $('#stop-service').onclick=async event=>{
      if(!confirm('停止当前本机服务？所有模拟盘页面会断开，撮合和自动交易会暂停。'))return
      const button=event.currentTarget
      button.disabled=true
      try{
        const response=await fetch('/api/stop-service',{method:'POST',headers:{'Content-Type':'application/json','X-Paper':'1'},body:JSON.stringify({control})})
        if(!response.ok||!(await response.json()).ok)throw Error()
        document.body.innerHTML='<main class="wrap intro"><h2>正在关闭本次服务</h2><p>稍后即可从桌面打开安装版，或运行原来的模拟盘重启服务。安装文件仍保留在本机。</p></main>'
      }catch{
        button.disabled=false
        $('#stop-status').textContent='暂时无法确认服务状态，请刷新安装页。'
      }
    }
  }
  const items=[]
  function link(element,data){
    element.href=(localFile?'packages/':'/download/')+data.file
    element.download=data.file
  }
  for(const [id,title,versions] of systems){
    const valid=versions.filter(([arch])=>packages[id+'-'+arch])
    if(!valid.length)continue
    const card=document.createElement('article')
    const current=id===device
    card.className=current?'platform selected':'platform'
    card.innerHTML=`<div class="platform-head"><svg class="os ${id}"><use href="#${id}"/></svg><h3>${title}</h3>${current?'<span>当前系统</span>':''}</div>
      <div class="variants"></div>`
    for(const [arch,label] of valid){
      const data=packages[id+'-'+arch]
      const a=document.createElement('a')
      link(a,data)
      a.innerHTML=`<span>${label}</span><small>${(data.size/1048576).toFixed(1)} MB</small><svg><use href="#down"/></svg>`
      a.setAttribute('aria-label','下载 '+title+' '+label)
      card.querySelector('.variants').append(a)
      items.push(a)
    }
    if(current){
      if(valid.length===1){
        link(recommended,packages[id+'-'+valid[0][0]])
        recommended.querySelector('span').textContent=id==='windows'?'下载 Windows 桌面版':'下载 '+title+' 版'
      }else{
        card.id='current'
        recommended.href='#current'
        recommended.querySelector('span').textContent='选择 '+title+' 版本'
      }
    }
    cards.append(card)
  }
  if(!items.length){
    $('#platforms').hidden=true
    recommended.href=localFile?'http://127.0.0.1:8765/':'/'
    recommended.querySelector('span').textContent='打开模拟盘'
    recommended.querySelector('use').setAttribute('href','#link')
    $('#web-tip').textContent='本机未附带分发包。如需在其他电脑安装，请使用原始安装中心。'
  }
  if(localFile){
    $('#web-install').hidden=true
    $('#web-tip').textContent='Windows 原生客户端独立运行。macOS 和 Linux 包使用本机网页界面。'
  }
  for(const a of [...items,recommended]){
    if(a.download)a.addEventListener('click',()=>{$('#desktop-guide').open=true})
  }
})()
