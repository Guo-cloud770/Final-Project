import { app, api, esc, icon, num, price, pct, color, toast, marketName, statusText } from './ui.js'
import { multiplierText } from './detail.js'
import { executionTerms, sizeOrder } from './funds.js'

// Use the same protected, fee-inclusive sizing as a one-times buy. The Agent
// applies a stricter 1% protection band even on options.
export function agentBuyEstimate(config, quote, cap) {
  const costs = { ...config.costs, protectBps: 100 }
  const { basis } = executionTerms(costs, 'buy', 'market', quote.price)
  return sizeOrder(cap, basis, quote.multiplier || 1, 1, config.lot, 'qty', config.lot, config.costs)
}

const providers = {
  demo: '内置策略 · 免密钥',
  local: '本机接口 · 免密钥',
  harness: 'DeepSeek Harness · 本机桥接',
  trae: 'TRAE CN · 本机桥接',
  openai: 'ChatGPT · OpenAI API',
  claude: 'Claude · Anthropic API',
  deepseek: 'DeepSeek API',
  doubao: '豆包 · 火山方舟',
  kimi: 'Kimi · 月之暗面'
}
const kind = { info: '任务', suggest: '信号', filled: '成交', pending: '委托', queued: '委托', error: '异常' }
const isLocal = provider => ['local','harness','trae'].includes(provider)

function connectionFields(provider) {
  if (provider === 'demo') return `<p class="auto-hint">无需密钥。现价高于昨收且空仓时买入，低于昨收且有可卖持仓时卖出，其他情况观望。</p>`
  if (isLocal(provider)) {
    const inbox = provider === 'local'
      ? '默认执行内置的涨跌幅阈值策略，可以在 bridge.py 中更换本机策略。'
      : `还需让 ${provider === 'harness' ? 'DeepSeek Harness' : 'TRAE CN'} 读取 <code>local/bridge/${provider}/</code> 下的请求，并在 70 秒内写入指定应答文件。详见 AGENT.md。`
    return `<div class="auto-endpoint">
      <label>本机端口<input name="port" type="number" min="1024" max="65535" required value="8766"></label>
      <p class="auto-hint">先双击项目中的 <code>start-agent.cmd</code> 启动本机接口。${inbox}</p>
    </div>`
  }
  const modelLabel = provider === 'doubao' ? '模型或接入点 ID' : '模型 ID'
  return `<div class="auto-fields">
    <label>${modelLabel}<input name="model" required autocomplete="off" spellcheck="false" maxlength="120" placeholder="填写服务商提供的 ID"></label>
    <label>API Key<input name="key" type="password" required minlength="8" maxlength="1024" autocomplete="off" spellcheck="false" placeholder="本次任务使用"></label>
  </div>
  <p class="auto-hint">调用 ${providers[provider]} 可能产生费用。服务商将收到标的、报价和模拟持仓数量。密钥仅在本机服务内存中临时使用，任务结束即清除。</p>`
}

function runPanel(status) {
  const { symbol, market, steps, remaining, provider, running, nextIn, busy, mode, trades } = status
  if (!symbol) return `<div class="auto-intro">
    ${icon('bot',37)}<strong>先试一次，无需密钥</strong>
    <p>选择内置策略和「仅建议」，选好标的后点击「运行一次」，这里会显示买入、卖出或观望信号。</p>
  </div>`
  const progress = running ? `第 ${steps - remaining + (busy ? 1 : 0)} / ${steps} 轮` : `计划 ${steps} 轮`
  return `<div class="auto-summary">
    <div class="between"><strong>${esc(marketName(market))} · ${esc(symbol)}</strong><b>${mode === 'auto' ? '自动模拟' : '仅建议'}</b></div>
    <p>${esc(providers[provider])} · 每 ${num(status.interval,0)} 秒 · 预算 ${num(status.budget,0)} ${esc(app.config[market]?.currency)}</p>
    <div class="between"><span>${progress} · 委托 ${num(trades,0)} 笔</span>
      <b>${running ? (busy ? '分析中…' : `${num(nextIn,0)} 秒后继续`) : '已结束'}</b>
    </div>
  </div>`
}

export function mountAutomation(container, onFill = () => {}) {
  const market = app.wallet
  const config = app.config[market]
  const wallet = () => app.state?.wallets?.[market]
  const root = document.createElement('div')
  root.className = 'auto-layout'
  root.innerHTML = `
    <form class="auto-settings card" autocomplete="off">
      <div class="between auto-heading">
        <h2>${icon('bot',21)} Agent 自动交易</h2><span>仅模拟交易</span>
      </div>
      <fieldset>
        <div class="auto-fields">
          <label>接入方式<select name="provider">
            ${Object.entries(providers).map(([id, name]) => `<option value="${id}">${name}</option>`).join('')}
          </select></label>
          <label>运行模式<select name="mode">
            <option value="suggest">仅建议 · 不执行</option>
            <option value="auto">自动模拟下单</option>
          </select></label>
        </div>
        <div class="auto-connection"></div>
        <div class="auto-instrument">
          <span>${esc(config.name)}标的</span>
          <button class="auto-pick" type="button"><span>正在获取报价…</span> ${icon('search',18)}</button>
          <div class="auto-quote"></div>
        </div>
        <div class="auto-fields auto-parameters">
          <label>单笔预算 · ${esc(config.currency)}<input name="budget" type="number" min="1" max="50000" value="5000" required></label>
          <label>间隔 / 秒<input name="interval" type="number" min="30" max="600" value="60" required></label>
          <label>运行轮数<input name="steps" type="number" min="1" max="20" value="5" required></label>
        </div>
        <div class="auto-limit auto-hint"></div>
        <p class="auto-warning"></p>
        <div class="auto-controls">
          <button type="submit" class="btn" value="once">运行一次</button>
          <button type="submit" class="btn primary" value="start">启动任务</button>
        </div>
      </fieldset>
      <p class="auto-foot">只做多，杠杆 1 倍。每次任务最多 30 分钟或 3 笔委托。离开页面后继续运行，退出登录或重置账户会停止任务。</p>
    </form>
    <section class="auto-monitor card">
      <div class="between auto-heading">
        <h2>${icon('clock',19)} 运行记录 <span class="caption">北京时间</span></h2>
        <div class="row"><span class="auto-status">连接中</span>
          <button type="button" class="square auto-refresh" title="刷新任务" aria-label="刷新任务">${icon('refresh',17)}</button>
        </div>
      </div>
      <div class="auto-run" aria-live="polite"></div>
      <button type="button" class="btn auto-stop" hidden>停止任务</button>
      <p class="auto-hint auto-cancel-note">停止任务后，已提交的委托仍可成交。可在交易页撤销未成交的部分。</p>
      <p class="auto-issue" role="alert"></p>
      <div class="auto-events"></div>
    </section>`
  container.replaceChildren(root)
  const $ = sel => root.querySelector(sel)
  const fields = $('form').elements
  const stop = $('.auto-stop')
  let closed = false, posting = false, polling = false, sequence = 0, timer
  let status, quote
  function showLimit() {
    const max = Math.min(50000, (wallet()?.initial ?? 500000) * 0.1)
    const cap = Math.min(max, +fields.budget.value)
    const estimate = quote && agentBuyEstimate(config, quote, cap)
    const unit = config.maxLeverage > 1 && quote?.multiplier
      ? `合约乘数 ${multiplierText(quote)}，每 ${config.lot} 份合约` : `每 ${config.lot} 股`
    const min = estimate ? `${unit}买入需 ${num(estimate.frozen)} ${esc(config.currency)}（含手续费，按 1% 保护幅度估算）。` : ''
    $('.auto-limit').innerHTML = `单笔不超过初始资金的 10%，本账户上限 ${num(max, 0)}。${min}`
    const stale = quote?.stale || quote?.snapshot
    const budget = !estimate || estimate.maximum ? ''
      : !agentBuyEstimate(config, quote, max).maximum ? '一倍杠杆下买入成本超过预算上限，请更换标的。'
      : '当前预算不足买入一个交易单位，可提高预算或更换标的。'
    const timing = stale ? '报价已过期，Agent 仅使用 60 秒内的公开报价。请等待行情更新。' : ''
    $('.auto-warning').textContent = wallet()?.locked ? '当前账户已爆仓，次日重置后可用。'
      : budget + timing || (fields.mode.value === 'auto' ? '信号可提交模拟市价委托，需有公开行情的新增成交量才能撮合。' : '')
    const start = $('button[value="start"]')
    start.textContent = fields.mode.value === 'auto' ? '启动自动模拟' : '启动定时建议'
    $('button[value="once"]').textContent = fields.mode.value === 'auto' ? '自动模拟一次' : '运行一次'
  }
  function selectQuote(q) {
    if (closed || q?.market !== market) return
    if (q.simulated || !(q.price > 0)) return toast('请选择有公开报价的标的')
    quote = q
    $('.auto-pick').innerHTML = `<span><strong>${esc(q.name)}</strong> ${esc(q.code)}</span>
      <span><b class="${color(q.pct)}">${price(q.price)}　${pct(q.pct)}</b> ${icon('search',17)}</span>`
    $('.auto-quote').innerHTML = statusText(q)
    showLimit()
  }
  function setFields() {
    $('.auto-connection').innerHTML = connectionFields(fields.provider.value)
    showLimit()
  }
  setFields()
  fields.provider.onchange = setFields
  fields.mode.onchange = fields.budget.oninput = showLimit
  $('.auto-pick').onclick = () => app.search({ market, onSelect: selectQuote })
  api('/api/search?market=' + encodeURIComponent(market)).then(list => {
    if (closed || quote) return
    const choices = list.filter(q => !q.simulated && q.price > 0 && q.market === market)
    const affordable = choices.filter(q => agentBuyEstimate(config, q, +fields.budget.value).maximum > 0)
    const live = affordable.filter(q => !q.stale && !q.snapshot)
    const selected = live.find(q => q.pct > 0) || live[0] || choices.find(q => !q.stale && !q.snapshot) || affordable[0] || choices[0]
    if (selected) selectQuote(selected)
    else throw Error()
  }).catch(() => {
    if (!closed && !quote) $('.auto-pick span').textContent = '点击搜索标的'
  })

  function controls() {
    $('fieldset').disabled = !status || !!status.running || posting || !!wallet()?.locked
    stop.hidden = !status?.running
    stop.disabled = posting
    root.classList.toggle('auto-running', !!status?.running)
  }
  function update(next) {
    if (closed) return
    const filled = status && next.trades > status.trades
    status = next
    controls()
    $('.auto-status').textContent = status.running ? '运行中' : '空闲'
    $('.auto-run').innerHTML = runPanel(status)
    const list = $('.auto-events')
    const logs = status.logs.map(log => `<div class="auto-log">
      <time>${esc(log.time)}</time><b class="auto-${esc(log.kind)}">${esc(kind[log.kind])}</b><span>${esc(log.message)}</span>
    </div>`).join('')
    if (list.innerHTML !== logs) list.innerHTML = logs
    if (filled) Promise.resolve(onFill()).catch(e => toast(e.message))
  }
  function nextPoll() {
    clearTimeout(timer)
    if (!closed) timer = setTimeout(read, status?.running ? 1800 : 9000)
  }
  async function read() {
    if (closed || polling || posting) return
    const current = sequence
    polling = true
    try {
      const result = await api('/api/agent')
      if (!closed && current === sequence) {
        $('.auto-issue').textContent = ''
        update(result)
      }
    } catch (e) {
      if (!closed && current === sequence) $('.auto-issue').textContent = e.message
    } finally {
      polling = false
      nextPoll()
    }
  }
  async function send(payload) {
    if (posting || closed) return
    posting = true
    sequence++
    controls()
    $('.auto-issue').textContent = ''
    try {
      const result = await api('/api/agent', payload)
      if (!closed) {
        update(result)
        toast(payload.action === 'stop' ? '任务已停止' : '已启动模拟任务')
      }
    } catch (e) {
      if (!closed) {
        $('.auto-issue').textContent = e.message
        toast(e.message)
      }
    } finally {
      posting = false
      controls()
      nextPoll()
    }
  }
  $('form').onsubmit = event => {
    event.preventDefault()
    if (!quote?.price || quote.simulated) return toast('请选择有公开报价的标的')
    const payload = {
      action: event.submitter?.value || 'once', provider: fields.provider.value, mode: fields.mode.value,
      market, symbol: quote.symbol, simulated: false,
      budget: +fields.budget.value, interval: +fields.interval.value, steps: +fields.steps.value
    }
    if (fields.key) {
      payload.key = fields.key.value.trim()
      payload.model = fields.model.value.trim()
      fields.key.value = ''
    }
    if (fields.port) payload.port = +fields.port.value
    send(payload)
  }
  stop.onclick = () => send({action:'stop'})
  $('.auto-refresh').onclick = read
  controls()
  read()
  let quotePending = false
  const quoteTimer = setInterval(async () => {
    if (document.hidden || !quote || closed || quotePending) return
    const symbol = quote.symbol
    quotePending = true
    try {
      const values = await api('/api/quotes?symbols=' + encodeURIComponent(symbol))
      if (closed || symbol !== quote.symbol) return
      const latest = values[symbol]
      if (latest && latest.asof >= quote.asof) selectQuote(latest)
      else selectQuote({...quote, stale:true})
    } catch {
      if (!closed && symbol === quote.symbol) selectQuote({...quote, stale:true})
    } finally {
      quotePending = false
    }
  }, 15000)
  return () => {
    closed = true
    clearInterval(quoteTimer)
    clearTimeout(timer)
    if (fields.key) fields.key.value = ''
    root.remove()
  }
}
