(()=>{
  if(location.protocol==='file:')return
  const control=document.querySelector('#web-install')
  let deferred
  const note=message=>{const text=document.querySelector('#web-tip');if(text)text.textContent=message}
  const installed=()=>{
    if(!control)return
    control.hidden=true
    note('正在使用独立窗口。使用时请保持本机服务运行。')
  }
  if(control){
    if(matchMedia('(display-mode: standalone)').matches||navigator.standalone)installed()
    window.addEventListener('beforeinstallprompt',event=>{
      event.preventDefault()
      deferred=event
      control.querySelector('span').textContent='安装网页应用'
    })
    window.addEventListener('appinstalled',()=>{
      installed()
      note('网页应用已添加。下次使用前请启动本机服务。')
    })
    control.addEventListener('click',async()=>{
      if(!deferred){
        const guide=document.querySelector('#web-guide')
        guide.open=true
        guide.scrollIntoView({block:'center'})
        return
      }
      const action=deferred
      deferred=null
      try{
        await action.prompt()
        const {outcome}=await action.userChoice
        if(outcome==='dismissed')note('已取消。可以继续在浏览器中使用。')
      }catch{
        note('未能打开安装提示，请查看下方浏览器安装说明。')
      }
      control.querySelector('span').textContent='网页安装说明'
    })
  }
  if('serviceWorker' in navigator && window.isSecureContext){
    navigator.serviceWorker.register('/sw.js',{scope:'/',updateViaCache:'none'})
      .catch(()=>note('当前浏览器未启用网页应用服务，仍可下载桌面版。'))
  }
})()
