import {sessionOf} from './clock.js'

// Cadence describes checks of the local feed, never the age of the source.
export function quoteInterval(q) {
  if ([1000,2000,5000,30000].includes(q.refreshMs)) return q.refreshMs
  const market = q.market === 'INDEX'
    ? /^(sh|sz|bj)/.test(q.symbol) ? 'CN' : /^idx(DJI|IXIC|SPX)$/.test(q.symbol) ? 'US' : ''
    : q.market
  if (market !== 'CN' && market !== 'US') return 5000
  const session = sessionOf(q)
  if (session?.verified && session.state !== 'open') return 30000
  return market === 'CN' ? 2000 : 1000
}

// A slow overview or a snapshot must not rewind a price already on screen.
export function mergeQuote(previous, q) {
  if (!q || q.simulated || q.symbol !== previous.symbol) return previous
  if (previous.asof && (!q.asof || q.asof < previous.asof ||
      (q.asof === previous.asof && q.price !== previous.price))) {
    return {...previous, session:q.session ?? previous.session,
      beijingSession:q.beijingSession ?? previous.beijingSession, refreshMs:q.refreshMs ?? previous.refreshMs}
  }
  return q
}

// One batch per view, containing only due symbols. Measure from request
// start, so response latency does not accumulate on top of each interval.
export function pollQuotes({api, items, receive, fastOnly = () => false, paused = () => false, failed = () => {}}) {
  const started = Date.now(), last = new Map(), regular = new Map()
  let busy = false, stopped = false, retryAt = 0, delay = 0
  const blocked = () => stopped || document.hidden || paused()
  async function tick(force = false) {
    const now = Date.now()
    if (busy || blocked() || (!force && now < retryAt)) return
    const fast = [], normal = []
    for (const q of items()) {
      // Allow for a small variation in the browser's one-second timer.
      if (!force && now + 40 - (last.get(q.symbol) ?? started) < quoteInterval(q)) continue
      last.set(q.symbol, now)
      // Never accelerate the original provider path. It can include metered feeds.
      if (!fastOnly() && now - (regular.get(q.symbol) ?? started) >= 5000) {
        normal.push(q.symbol)
        regular.set(q.symbol, now)
      } else fast.push(q.symbol)
    }
    if (!fast.length && !normal.length) return
    busy = true
    try {
      const requests = []
      if (fast.length) requests.push(api('/api/quotes?fast=1&symbols=' + encodeURIComponent(fast.join(','))))
      if (normal.length) requests.push(api('/api/quotes?symbols=' + encodeURIComponent(normal.join(','))))
      const results = await Promise.allSettled(requests)
      const success = results.filter(r => r.status === 'fulfilled')
      if (!success.length) throw results[0].reason
      delay = retryAt = 0
      if (!blocked()) receive(Object.assign({}, ...success.map(r => r.value)))
    } catch (error) {
      delay = Math.min(15000, delay * 2 || 2000)
      retryAt = Date.now() + delay
      if (!blocked()) failed(error)
    } finally {
      busy = false
    }
  }
  const visible = () => tick(true)
  const timer = setInterval(tick, 1000)
  document.addEventListener('visibilitychange', visible)
  return () => {
    stopped = true
    clearInterval(timer)
    document.removeEventListener('visibilitychange', visible)
  }
}
