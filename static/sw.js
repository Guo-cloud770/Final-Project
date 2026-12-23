// Deliberately cache only a public restart notice. No accounts, APIs, charts or orders.
const fallback='tide-restart-v1'
self.addEventListener('install',event=>{
  event.waitUntil((async()=>{
    const res=await fetch('/restart',{credentials:'omit',cache:'no-store'})
    if(!res.ok||!res.headers.get('Content-Type')?.includes('text/html'))throw Error('No restart page')
    await (await caches.open(fallback)).put('/restart',res)
    await self.skipWaiting()
  })())
})
self.addEventListener('activate',event=>{
  event.waitUntil((async()=>{
    for (const key of await caches.keys()) {
      if(key.startsWith('tide-restart-')&&key!==fallback)await caches.delete(key)
    }
    await self.clients.claim()
  })())
})
self.addEventListener('fetch',event=>{
  const request=event.request
  if(request.method!=='GET'||request.mode!=='navigate')return
  const url=new URL(request.url)
  if(url.origin!==location.origin||!['/','/install','/install/'].includes(url.pathname))return
  event.respondWith(fetch(request).catch(async()=>{
    const cache=await caches.open(fallback)
    return await cache.match('/restart')||Response.error()
  }))
})
