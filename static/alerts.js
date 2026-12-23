import { app, api, dialog, modal, esc, icon, price, pct, color, statusText, marketName, tabs } from './ui.js'
import {feedName, isUS, stampOf} from './clock.js'

function alertTime(r) {
  const stamp = stampOf(r)
  return esc(feedName(r.source)) + ' · ' + (stamp ? (isUS(r) ? '北京时间 ' : '') + esc(stamp) : '时间未提供')
}

const keyForAccount = () => app.sessionId ? 'tide.alerts.v1.' + app.sessionId : null
const comparator = rule => rule.direction === 'above' ? '≥' : '≤'
const formatPrice = x => x.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 4 })
const notify = () => window.dispatchEvent(new CustomEvent('alerts-change'))
const storageMessage = '无法保存提醒，请检查浏览器是否允许此页面使用本地存储。'
let poll, panel, banner, dismissTimer

function read(key = keyForAccount()) {
  if (!key) return []
  try {
    const data = JSON.parse(localStorage.getItem(key) || '[]')
    if (!Array.isArray(data)) return []
    return data.filter(r => r && /^[a-zA-Z0-9._^:-]{2,42}$/.test(r.symbol) &&
      ['above','below'].includes(r.direction) && Number.isFinite(r.target) && r.target > 0)
  } catch {
    return []
  }
}

function save(key, rules) {
  if (!key || key !== keyForAccount()) throw Error('账户已切换，请重新打开到价提醒')
  try {
    localStorage.setItem(key, JSON.stringify(rules))
  } catch {
    throw Error(storageMessage)
  }
}

export function hasAlerts() {
  return read().some(r => r.triggered && !r.read)
}

function dismiss() {
  clearTimeout(dismissTimer)
  banner?.remove()
  banner = null
}

function announce(hits, key) {
  dismiss()
  if (dialog.open) return
  const first = hits[0]
  banner = document.createElement('div')
  banner.className = 'al-banner'
  banner.setAttribute('role', 'status')
  banner.innerHTML = `<button class="al-view">
    ${icon('clock',21)}
    <span><strong>${esc(first.name)} ${formatPrice(first.observed)}${hits.length > 1 ? ' 等 ' + hits.length + ' 条到价提醒' : ' 已满足提醒条件'}</strong>
      <small>${alertTime(first)}　查看提醒</small></span>
    ${icon('chevron',16)}</button>
    <button class="square" aria-label="关闭到价通知">${icon('close',16)}</button>`
  banner.querySelector('.al-view').onclick = () => {
    if (key === keyForAccount()) openAlerts()
    dismiss()
  }
  banner.querySelector('.square').onclick = dismiss
  document.body.append(banner)
  dismissTimer = setTimeout(dismiss, 8500)
}

function check(key, quotes) {
  if (key !== keyForAccount() || document.hidden) return
  const rules = read(key)
  const hits = []
  for (const r of rules) {
    const q = quotes[r.symbol]
    if (r.triggered || !q || q.simulated || q.snapshot || q.stale !== false || !(q.price > 0)) continue
    if (r.direction === 'above' ? q.price >= r.target : q.price <= r.target) {
      Object.assign(r, {triggered: Date.now(), observed: +q.price, read: false,
        source: q.source, market:q.market, asof: q.asof, beijingAsOf:q.beijingAsOf, name: q.name || r.name})
      hits.push(r)
    }
  }
  if (hits.length) {
    save(key, rules)
    announce(hits, key)
    notify()
  }
  panel?.update(key, quotes, hits.length)
}

// The timer follows the active profile. No polling for empty or hidden pages.
// Re-read rules after a network request so a deleted alert cannot be revived.
export function startAlerts() {
  let busy = false, closed = false, last = 0
  const tick = async () => {
    const key = keyForAccount()
    if (!key || document.hidden || busy || closed) return
    const symbols = [...new Set(read(key).filter(r => !r.triggered).map(r => r.symbol))]
    if (!symbols.length) return
    busy = true
    last = Date.now()
    try {
      for (let i = 0; i < symbols.length; i += 100) {
        const quotes = await api('/api/quotes?symbols=' + encodeURIComponent(symbols.slice(i,i+100).join(',')))
        if (closed || key !== keyForAccount() || document.hidden) return
        check(key, quotes)
      }
    } catch (error) {
      if (!closed && key === keyForAccount()) panel?.error(error.message)
    } finally {
      busy = false
    }
  }
  const visible = () => { if (!document.hidden && Date.now() - last > 15000) tick() }
  const sync = event => {
    if (event.key === keyForAccount() || event.key === null) {
      panel?.update(keyForAccount(), {}, 0)
      notify()
    }
  }
  poll = tick
  const interval = setInterval(tick, 45000)
  document.addEventListener('visibilitychange', visible)
  window.addEventListener('storage', sync)
  tick()
  return () => {
    closed = true
    clearInterval(interval)
    document.removeEventListener('visibilitychange', visible)
    window.removeEventListener('storage', sync)
    if (poll === tick) poll = null
    dismiss()
  }
}

export function openAlerts() {
  dismiss()
  const key = keyForAccount()
  const watch = [...app.watch]
  let group = hasAlerts() ? 'past' : 'active'
  const quotes = {}
  modal('到价提醒', `<div class="al-panel">
    ${watch.length ? `<form autocomplete="off">
      <label>选择自选股<select name="ticker">${watch.map(symbol => `<option value="${esc(symbol)}">${esc(symbol)}</option>`).join('')}</select></label>
      <div class="al-price caption">正在更新报价…</div>
      <div class="al-inputs">
        <label>条件<select name="direction"><option value="above">达到或高于</option><option value="below">达到或低于</option></select></label>
        <label>目标价格<input name="target" type="number" min="0.0001" max="1000000000" step="0.0001" inputmode="decimal" required placeholder="输入价格"></label>
        <button class="btn primary">添加提醒</button>
      </div>
    </form>` : '<p class="al-none">先在行情页添加自选股，再设置提醒。</p>'}
    <p class="caption al-help">仅保存在此浏览器的当前账户。页面可见时约每 45 秒检查一次。仅当 60 秒内的公开报价满足条件时触发，历史快照不会触发。每条提醒仅通知一次。</p>
    <p class="form-error" role="alert"></p>
    <p class="al-message" role="status"></p>
    <div class="al-tabs"></div>
    <div class="al-list"></div>
  </div>`, 'wide')
  const root = dialog.querySelector('.al-panel')
  const $ = selector => root.querySelector(selector)
  const form = $('form')
  const fields = form?.elements
  const active = () => root.isConnected && dialog.open && key === keyForAccount()
  const error = text => { if (active()) $('.form-error').textContent = text }

  function display() {
    if (!active()) return
    const data = read(key)
    const pending = data.filter(r => !r.triggered)
    const past = data.filter(r => r.triggered).sort((a,b) => b.triggered - a.triggered)
    const unread = past.filter(r => !r.read)
    $('.al-tabs').innerHTML = tabs({active:'提醒中 ' + pending.length, past:'已触发 ' + past.length + (unread.length && group !== 'past' ? ' •' : '')}, group, 'algroup')
    const list = group === 'active' ? pending : past
    $('.al-list').innerHTML = list.map(r => {
      const q = quotes[r.symbol]
      const note = r.triggered
        ? alertTime(r)
        : q ? statusText(q) : '等待下次报价'
      const actual = r.triggered ? '触发价 ' + price(r.observed) : q?.stale || q?.snapshot ? '等待更新' : '现价 ' + price(q?.price)
      return `<div class="al-row">
        <button class="al-item" data-symbol="${esc(r.symbol)}">
          <strong>${esc(r.name)} <small>${esc(r.code)}</small></strong>
          <b class="${r.direction === 'above' ? 'up' : 'down'}">${comparator(r)} ${formatPrice(r.target)}</b>
          <span class="caption">${note}</span><span class="caption">${actual}</span>
        </button>
        <button class="square" data-alremove="${esc(r.id)}" aria-label="删除${esc(r.name)}的提醒">${icon('trash',16)}</button>
      </div>`
    }).join('') || `<p class="al-none">${group === 'active' ? '暂无进行中的提醒' : '还没有触发记录'}</p>`
    if (group === 'past' && unread.length) {
      unread.forEach(r => {r.read = true})
      try { save(key, data); notify() } catch (e) { error(e.message) }
    }
  }

  function selected() {
    if (!form) return
    const q = quotes[fields.ticker.value]
    $('.al-price').innerHTML = q ? `<strong class="${color(q.pct)}">${price(q.price)}　${pct(q.pct)}</strong>　${q.stale || q.snapshot ? '等待更新 · ' : ''}${statusText(q)}` : '暂无报价，将在后续更新时检查'
  }
  function update(scope, values, hitCount) {
    if (scope !== key || !active()) return
    for (const [symbol, q] of Object.entries(values)) {
      if (q && !q.simulated && q.price > 0) quotes[symbol] = q
    }
    if (fields) for (const option of fields.ticker.options) {
      const q = quotes[option.value]
      if (q) option.textContent = `${marketName(q.market)} · ${q.name}  ${q.code}`
    }
    if (hitCount) {
      group = 'past'
      $('.al-message').textContent = hitCount + ' 条提醒已触发，点击记录可查看行情。'
    }
    selected()
    display()
  }
  panel = { update, error }
  dialog.addEventListener('close', () => { if (panel?.update === update) panel = null }, {once:true})
  display()
  $('.al-tabs').onclick = event => {
    const tab = event.target.closest('[data-algroup]')
    if (!tab) return
    group = tab.dataset.algroup
    $('.al-message').textContent = ''
    display()
  }
  $('.al-list').onclick = event => {
    const button = event.target.closest('[data-alremove]')
    if (!button) return
    try {
      save(key, read(key).filter(r => r.id !== button.dataset.alremove))
      $('.al-message').textContent = '提醒已删除'
      display()
      notify()
    } catch (e) { error(e.message) }
  }
  if (form) {
    fields.ticker.onchange = () => {
      fields.target.value = ''
      $('.al-message').textContent = ''
      selected()
    }
    form.onsubmit = event => {
      event.preventDefault()
      error('')
      $('.al-message').textContent = ''
      const symbol = fields.ticker.value
      const target = +fields.target.value
      const direction = fields.direction.value
      const data = read(key)
      if (data.some(r => !r.triggered && r.symbol === symbol && r.target === target && r.direction === direction)) {
        error('同一条提醒已在进行中。')
        return
      }
      const q = quotes[symbol]
      const rule = {id:crypto.randomUUID(), symbol, code:q?.code || '', name:q?.name || symbol, target, direction}
      try {
        save(key, [rule, ...data])
        fields.target.value = ''
        group = 'active'
        $('.al-message').textContent = '提醒已添加'
        display()
        poll?.()
      } catch (e) { error(e.message) }
    }
  }
  const tracked = read(key).filter(r => !r.triggered).map(r => r.symbol)
  const symbols = [...new Set([...watch, ...tracked])]
  if (symbols.length) api('/api/quotes?symbols=' + encodeURIComponent(symbols.slice(0,100).join(',')))
    .then(values => { if (active()) check(key, values) })
    .catch(e => error(e.message))
}
