import { movePanel } from './moves.js'
import { feedName, isUS, marketZone, sessionOf, stampOf } from './clock.js'
import { pollQuotes, quoteInterval } from './quote-poll.js'
import { chartTrades, paintTrades, hitTrade, tradeList, tradeTip } from './trade-marks.js'

// Quote detail is a self-contained view. All values from the feed are escaped
// before insertion into HTML. Canvas draws the two panes on the same time axis.
const periods = { time: '分时', '5d': '五日', day: '日K', week: '周K', month: '月K' }
const markets = { CN: 'A股', HK: '港股', US: '美股', CNOPT: 'A股期权', CNFUT: 'A股期货', USOPT: '美股期权', USFUT: '美股期货', INDEX: '指数' }
const maWindows = [5, 10, 20, 30, 60, 120, 250]
const maColors = ['#3065ef', '#d38912', '#9552cc', '#008787', '#da528e', '#dd6425', '#58688f']
const blue = '#315efb', gold = '#efae19', red = '#e74252', green = '#08a578', gray = '#8793a9'
const esc = x => String(x ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c])
const valid = x => x != null && x !== '' && Number.isFinite(+x)
const n = x => valid(x) ? +x : 0
const fmt = (x, digits = 2) => valid(x) ? (+x).toFixed(digits) : '—'
const signed = (x, digits = 2) => valid(x) ? (+x > 0 ? '+' : '') + fmt(x, digits) : '—'
const pct = x => valid(x) ? signed(x) + '%' : '—'
const tone = x => x > 0 ? red : x < 0 ? green : '#66748a'
const clip = (x, min, max) => Math.max(min, Math.min(max, x))
const short = (x, digits = 0) => {
  if (!valid(x)) return '—'
  for (const [unit, text] of [[1e12,'万亿'], [1e8,'亿'], [1e4,'万']]) {
    if (Math.abs(x) >= unit) return fmt(x / unit, 2) + text
  }
  return fmt(x, digits)
}
const line = (label, color, values) => ({ label, color, values })

const contractUnits = { USFUT_GC: ' 金衡盎司', USFUT_BTC: ' BTC', USFUT_MBT: ' BTC' }
export function multiplierText(q) {
  const value = Number(q.multiplier)
  if (!Number.isFinite(value) || value <= 0) return '—'
  return value.toLocaleString('en-US', {maximumFractionDigits: 8}) + (contractUnits[q.symbol] || '')
}

export const isBitcoin = q => q?.market === 'USFUT' && ['USFUT_BTC', 'USFUT_MBT'].includes(q.symbol)
function crosshairTime(bar, intraday) {
  // Server timestamps already use the chart's wall clock or last trading day.
  return intraday ? bar.time.slice(5, 16).replace('T', ' ') : bar.time.slice(0, 10)
}

// Calendar arithmetic only. All chart timestamps are already Beijing wall
// times from the server, regardless of the browser's local time zone.
function bitcoinWindow(day) {
  const date = Date.parse(day + 'T00:00:00Z')
  if (!Number.isFinite(date)) return null
  const next = new Date(date + 86400000).toISOString().slice(0, 10)
  return {start: day + ' 07:00', end: next + ' 06:00:00', rollover: next + ' 07:00'}
}

function chartData(result, period) {
  const intraday = period === 'time' || period === '5d'
  const rows = !result.simulated && Array.isArray(result.bars) ? result.bars : []
  const axis = period === 'time' && result.timeAxis
  const cryptoDate = isBitcoin(result.quote) && axis?.cryptoDate
  const window = cryptoDate && axis.minutes === 1380 ? bitcoinWindow(cryptoDate) : null
  const rawBreaks = cryptoDate && Array.isArray(axis.breaks) ? new Set(axis.breaks) : null
  const breaks = rawBreaks ? new Set() : null
  const bars = [], offsets = []
  // Position each observation by its original exchange minute. Removing a
  // missing print must not shift later observations towards the opening bell.
  rows.forEach((b, i) => {
    // A break precedes the next retained print, even if its source row is invalid.
    if (rawBreaks?.has(i)) breaks.add(bars.length)
    if (!b?.time || !valid(b.close) || b.close <= 0) return
    if (window && (b.time < window.start || b.time > window.end)) return
    if (cryptoDate && axis.minutes === 1440 && String(b.time).slice(0, 10) !== cryptoDate) return
    if (!intraday && ![b.open, b.high, b.low].every(v => valid(v) && v > 0)) return
    bars.push({
      time: String(b.time), volume: valid(b.volume) ? +b.volume : null, close: +b.close,
      forming: !intraday && i === rows.length - 1 && b.forming === true, quoteAsOf:b.quoteAsOf,
      reportedMean:b.reportedMean, quoteOnly:!!b.quoteOnly, exchangeTime:b.exchangeTime,
      tradeDay:b.tradeDay || (b.exchangeTime||b.time).slice(0,10),
      open: b.open, high: b.high, low: b.low, amount: valid(b.amount) ? +b.amount : null,
      flow: result.flows?.[b.time], bs: result.ratios?.[b.time]
    })
    if (axis) offsets.push(axis.offsets?.[i])
  })
  const { minutes, ticks } = axis || {}
  const inSession = m => Number.isFinite(m) && m >= 0 && m <= minutes
  const fixed = Number.isFinite(minutes) && minutes > 0 &&
    Array.isArray(axis.offsets) && axis.offsets.length === rows.length &&
    offsets.every((m, i) => inSession(m) && (!i || m >= offsets[i - 1])) &&
    Array.isArray(ticks) && ticks.length >= 2 && ticks[0]?.[0] === 0 && ticks.at(-1)?.[0] === minutes &&
    ticks.every((t, i) => Array.isArray(t) && inSession(t[0]) && (!i || t[0] > ticks[i - 1][0]) &&
      typeof t[1] === 'string' && t[1].length)
  const timeAxis = fixed ? {minutes, offsets, ticks, zone:axis.zone, start:axis.start, end:axis.end, date:axis.date} : null
  if (fixed && !breaks && Number.isFinite(axis.maxGap) && axis.maxGap > 0) timeAxis.maxGap = axis.maxGap
  if (fixed && cryptoDate) {
    timeAxis.date = cryptoDate
    timeAxis.cryptoDate = cryptoDate
    timeAxis.zone = axis.zone || (window ? '北京时间' : marketZone(result.quote))
    timeAxis.window = window
    timeAxis.breaks = breaks
  }
  if (fixed && Array.isArray(axis.segments) && result.quote?.market === 'US') {
    const {date, segments} = axis
    timeAxis.extended = true
    timeAxis.date = date
    timeAxis.maxGap ??= 2
    // On an early close, the last band can end before the 24-hour clock.
    if (Array.isArray(segments) && segments.length &&
        segments.every((s, i) => s && typeof s.name === 'string' && inSession(s.start) && inSession(s.end) &&
          (!i || s.start >= segments[i - 1].end) && s.end > s.start)) {
      timeAxis.segments = segments
    }
  }
  return {bars, intraday, timeAxis}
}

function mean(series, width) {
  let sum = 0
  return series.map((x, i) => {
    sum += x - (i >= width ? series[i - width] : 0)
    return i + 1 < width ? null : sum / width
  })
}

function ema(series, width) {
  let last = series[0]
  return series.map(value => (last += (value - last) * 2 / (width + 1)))
}

function priceLines(bars, intraday, singleSession = false) {
  const closes = bars.map(b => b.close)
  if (!intraday) return maWindows.map((w, i) => line('MA' + w, maColors[i], mean(closes, w)))
  let value = 0, volume = 0, missing = false
  const avg = bars.map((bar, i) => {
    if (!singleSession && bar.tradeDay !== bars[i - 1]?.tradeDay) {
      value = volume = 0
      missing = false
    }
    if (!valid(bar.volume)) missing = true
    if (missing) return null
    value += bar.close * bar.volume
    volume += bar.volume
    return bar.reportedMean || (volume ? value / volume : null)
  })
  return [line('价格', blue, closes), line('分时收盘价加权均线', gold, avg)]
}

const indicators = {
  VOL: '成交量按当前周期汇总。红绿柱表示本周期价格上涨或下跌。',
  MACD: 'DIF 为 12、26 周期指数均值之差，DEA 为 DIF 的 9 周期指数均值，柱高为两线差的 2 倍。',
  '量比': '该周期成交量与之前 5 个周期平均成交量之比。报价区量比单独来自行情源。',
  DDX: '缺少按订单规模划分的买卖量及流通盘数据。',
  DDY: '缺少完整的逐单买卖笔数。',
  DDZ: '缺少完整的大单买卖笔数和总笔数。',
  BBD: '东方财富主力净流入（元），即大单和超大单净流入合计。分时为日内累计，日 K 为当日值。',
  ratioBS: '腾讯公开成交明细中每个完整分钟的主动买入量除以主动卖出量。仅含当前可查的最近记录，分母为零时留空。',
  capitalGame: '东方财富按超大单、大单、中单和小单公布的净流入（元）。分时为日内累计，日 K 为当日值。'
}

function study(bars, key) {
  const volume = bars.map(b => b.volume)
  if (key === 'VOL') return volume.some(valid) ? {hist: volume, lines: []} : {unavailable:'行情源未提供成交量。', lines:[]}
  if (key === 'MACD') {
    const closes = bars.map(b => b.close)
    const slow = ema(closes, 26)
    const dif = ema(closes, 12).map((v, i) => v - slow[i])
    const dea = ema(dif, 9)
    return { hist: dif.map((v, i) => 2 * (v - dea[i])), lines: [line('DIF', blue, dif), line('DEA', gold, dea)] }
  }
  if (key === '量比') {
    const avg = mean(volume, 5)
    const ratio = volume.map((v, i) => avg[i - 1] > 0 && volume.slice(i - 5, i + 1).every(valid) ? v / avg[i - 1] : null)
    if (!ratio.some(valid)) return {unavailable:'缺少连续六个周期的有效成交量。', lines:[]}
    return { lines: [line('量比', blue, ratio)], reference: 1 }
  }
  if (key === 'BBD' || key === 'capitalGame') {
    if (!bars.some(b => valid(b.flow?.[0]))) return {unavailable:'当前周期缺少分档资金流。可查看已披露的 A 股分时或日 K。', lines:[]}
    if (key === 'BBD') return {hist:bars.map(b => b.flow?.[0]), lines:[]}
    const groups = [['超大单', red], ['大单', '#e39717'], ['中单', blue], ['小单', green]]
    return {lines:groups.map(([name, color], i) => line(name, color, bars.map(b => b.flow?.[4-i])))}
  }
  if (key === 'ratioBS') {
    const ratio = bars.map(b => b.bs)
    if (!ratio.some(valid)) return {unavailable:'缺少完整分钟的主动买卖记录。可查看有成交明细的 A 股分时。', lines:[]}
    return {lines:[line('买卖量比', blue, ratio)], reference:1}
  }
  return { unavailable: indicators[key], lines: [] }
}

// The crosshair is a DOM overlay. Only its two axis strips repaint on hover.
function paint(canvas, series, offset, count) {
  const { bars, intraday, lines, indicator, key, digits, period, prev, timeAxis } = series
  const w = canvas.clientWidth, h = canvas.clientHeight
  if (!w || !h || (!bars.length && !timeAxis?.extended && !timeAxis?.cryptoDate)) return
  const dpr = window.devicePixelRatio || 1
  canvas.width = Math.round(w * dpr)
  canvas.height = Math.round(h * dpr)
  const c = canvas.getContext('2d')
  c.scale(dpr, dpr)
  c.font = '11px Arial, sans-serif'
  c.textBaseline = 'middle'
  const end = bars.length - offset
  const start = Math.max(0, end - count)
  const windowBars = bars.slice(start, end)
  const cut = values => values.slice(start, end).filter(valid)
  const values = lines.flatMap(l => cut(l.values))
  if (!intraday) values.push(...windowBars.flatMap(b => [b.high, b.low]))
  const trades = chartTrades(series.trades, series.symbol, bars, period, start, end)
  const baseline = period === 'time' && prev > 0 ? prev : bars[0]?.close
  let high, low
  if (bars.length) {
    high = Math.max(...values)
    low = Math.min(...values)
    for (const {v} of trades) {
      high = Math.max(high, v)
      low = Math.min(low, v)
    }
    const padding = Math.max(10 ** (-digits), (high - low) * 0.08)
    high += padding
    low -= padding
    if (intraday && baseline > 0) {
      const swing = Math.max(high - baseline, baseline - low)
      high = baseline + swing
      low = baseline - swing
    }
  }

  // Leave the opening print and its 8px glow outside the price label strip.
  const priceWidth = bars.length ? Math.ceil(Math.max(...[low, high].map(v => c.measureText(fmt(v, digits)).width))) : 0
  const left = bars.length ? Math.max(49, priceWidth + 17) : 24
  const right = !bars.length ? w - 24 : w - (intraday ? Math.max(49, c.measureText(pct((high / baseline - 1) * 100)).width + 5) : 4)
  const top = timeAxis?.segments ? 32 : 10, bottom = bars.length ? Math.round(h * 0.64) : h - 24
  const subTop = bottom + 37, subBottom = h - 30
  const step = (right - left) / (timeAxis ? timeAxis.minutes : windowBars.length)
  const segmented = timeAxis?.breaks || timeAxis?.maxGap
  const X = i => left + (timeAxis ? timeAxis.offsets[i] : i - start + 0.5) * step
  const Y = v => top + (high - v) * (bottom - top) / (high - low)
  const indexAt = x => {
    if (!intraday && (x < left || x > right)) return null
    if (!timeAxis) return clip(start + Math.floor((x - left) / step), start, end - 1)
    if (x < left || !windowBars.length) return null
    // A future minute snaps to the latest real price, never into the blank
    // session. Keep historical gaps subject to the tolerance below.
    if (x >= X(end - 1)) return end - 1
    // Find the closest actual print, including on a sparse or halted tape.
    let lo = start, hi = end - 1
    while (lo < hi) {
      const mid = Math.ceil((lo + hi) / 2)
      if (X(mid) <= x) lo = mid
      else hi = mid - 1
    }
    if (lo + 1 < end && X(lo + 1) - x < x - X(lo)) lo++
    const tolerance = segmented ? step / 2 : Math.max(1, step / 2)
    return Math.abs(X(lo) - x) <= tolerance ? lo : null
  }
  const text = (value, x, y, color = gray, align = 'right') => {
    c.textAlign = align
    c.fillStyle = color
    c.fillText(value, x, y)
  }
  const priceLabels = [], clockLabels = []
  const tagWidth = value => Math.min(w, Math.ceil(c.measureText(value).width) + 8)
  const tag = (value, x, y, width) => {
    c.beginPath()
    if (c.roundRect) c.roundRect(x, y - 8, width, 16, 2)
    else c.rect(x, y - 8, width, 16)
    c.fillStyle = '#e8f1ff'
    c.fill()
    text(value, x + width / 2, y, '#1756ad', 'center')
  }
  const axisRight = left - 9
  const drawLabels = i => {
    if (bars.length) {
      c.clearRect(0, top - 9, axisRight, bottom - top + 18)
      const y = i != null ? Y(bars[i].close) : null
      if (y != null) {
        const value = fmt(bars[i].close, digits), width = tagWidth(value)
        tag(value, axisRight - width, y, width)
      }
      for (const tick of priceLabels) {
        if (y != null && Math.abs(tick.y - y) < 16) continue
        text(tick.label, axisRight - 4, tick.y, tick.color)
      }
    }
    c.clearRect(0, h - 23, w + 1, 24)
    let before, after
    if (i != null) {
      const value = crosshairTime(bars[i], intraday)
      const width = tagWidth(value)
      before = clip(X(i) - width / 2, 0, w - width)
      after = before + width
      tag(value, before, h - 10, width)
    }
    for (const {label, x, half} of clockLabels) {
      if (i != null && x + half + 4 > before && x - half - 4 < after) continue
      text(label, x, h - 10, gray, 'center')
    }
  }
  const view = { X, Y, left, right, start, end, step, bottom, indexAt, drawLabels, axisRight }
  const rule = (x1, y1, x2, y2, color = '#edf0f6', dashed = false) => {
    c.beginPath()
    c.strokeStyle = color
    c.lineWidth = 1
    if (dashed) c.setLineDash([4, 4])
    c.moveTo(x1, y1)
    c.lineTo(x2, y2)
    c.stroke()
    if (dashed) c.setLineDash([])
  }
  // Every pane uses the same breaks. Close each shaded price path against
  // its own endpoints, so unreported hours stay completely unpainted.
  const ranges = []
  let from = start
  if (segmented) {
    for (let i = start + 1; i < end; i++) {
      const split = timeAxis.breaks ? timeAxis.breaks.has(i)
        : timeAxis.offsets[i] - timeAxis.offsets[i - 1] > timeAxis.maxGap
      if (split) {
        ranges.push([from, i])
        from = i
      }
    }
  }
  if (from < end) ranges.push([from, end])
  const path = (l, axis, thickness, fill = false) => ranges.forEach(([first, stop]) => {
    if (segmented && first + 1 === stop) {
      if (fill && stop !== end) {
        // A single isolated observation has no line or area of its own.
        c.beginPath()
        c.arc(X(first), axis(l.values[first]), 1.8, 0, 2 * Math.PI)
        c.fillStyle = l.color
        c.fill()
      }
      return
    }
    c.beginPath()
    c.strokeStyle = l.color
    c.lineWidth = thickness
    c.lineJoin = 'round'
    let connected = false
    for (let i = first; i < stop; i++) {
      const v = l.values[i]
      if (!valid(v)) { connected = false; continue }
      if (connected) c.lineTo(X(i), axis(v))
      else c.moveTo(X(i), axis(v))
      connected = true
    }
    c.stroke()
    if (fill) {
      const gradient = c.createLinearGradient(0, top, 0, bottom)
      gradient.addColorStop(0, 'rgba(49,94,251,0.21)')
      gradient.addColorStop(1, 'rgba(49,94,251,0.01)')
      c.lineTo(X(stop - 1), bottom)
      c.lineTo(X(first), bottom)
      c.closePath()
      c.fillStyle = gradient
      c.fill()
    }
  })

  if (timeAxis?.segments) {
    const palette = [['#eeedfa','#6655aa'], ['#fff3df','#935c16'], ['#e7efff','#2c5bbd'], ['#e3f5f4','#16766e']]
    timeAxis.segments.forEach(({name, start, end}, i) => {
      const x = left + start * step, width = (end - start) * step
      const [bg, fg] = palette[i] || ['#eff2f6', '#68758a']
      c.fillStyle = bg
      c.fillRect(x, 1, width, 21)
      c.fillStyle = fg
      c.textAlign = 'center'
      c.fillText(name, x + width / 2, 12, Math.max(1, width - 3))
    })
  }
  for (let j = 0; j <= 4; j++) {
    if (!bars.length) {
      const y = top + j * (bottom - top) / 4
      rule(left, y, right, y)
      continue
    }
    const v = high - j * (high - low) / 4
    const middle = intraday && j === 2
    const color = intraday && !middle ? tone(v - baseline) : gray
    rule(left, Y(v), right, Y(v), middle ? '#aebbd1' : undefined, middle)
    priceLabels.push({label:fmt(v, digits), y:Y(v), color})
    if (intraday && baseline > 0) text(pct(middle ? 0 : 100 * (v / baseline - 1)), w, Y(v), color)
  }
  if (timeAxis) {
    // Keep the opening and closing times, then the lunch boundary, when
    // the phone is too narrow to fit every label. Grid lines stay put.
    const occupied = []
    const marks = timeAxis.ticks.map(([minute, label]) => {
      const x = left + minute * step
      const edge = minute === 0 || minute === timeAxis.minutes
      const boundary = timeAxis.segments?.some(s => s.start === minute)
      if (!edge) {
        const color = boundary ? '#d6dff1' : undefined
        rule(x, boundary ? 22 : top, x, bottom, color)
        if (bars.length && !indicator.unavailable) rule(x, subTop, x, subBottom, color)
      }
      return {x, label, priority: edge ? 0 : boundary || label.includes('/') || label.includes('次日') ? 1 : 2}
    })
    for (const {x, label} of marks.sort((a, b) => a.priority - b.priority)) {
      const half = c.measureText(label).width / 2
      const pos = clip(x, half, w - half)
      if (occupied.some(([a, b]) => pos + half + 5 > a && pos - half - 5 < b)) continue
      clockLabels.push({label, x:pos, half})
      occupied.push([pos - half, pos + half])
    }
  } else {
    const ticks = period === '5d'
      ? windowBars.flatMap((b, j) => b.tradeDay === windowBars[j - 1]?.tradeDay ? [] : [start + j])
      : Array.from({length: Math.min(windowBars.length, Math.max(2, Math.floor((right - left) / (intraday ? 65 : 95)) + 1))}, (_, i) => i)
    if (period !== '5d') {
      const last = Math.max(1, ticks.length - 1)
      ticks.forEach((_, j) => ticks[j] = Math.round(start + (end - start - 1) * j / last))
    }
    let labelEdge = -1
    ticks.forEach((i, j) => {
      const t = bars[i].time
      const label = period === 'time' ? t.slice(11, 16) : period === '5d' ? bars[i].tradeDay.slice(5, 10) : t.slice(0, 10)
      const x = period === '5d' ? (X(i) + X(ticks[j + 1] ?? end) - step) / 2 : X(i)
      const width = c.measureText(label).width
      if (j && (period === '5d' || j !== ticks.length - 1)) {
        const boundary = X(i) - (period === '5d' ? step / 2 : 0)
        rule(boundary, top, boundary, bottom)
        if (!indicator.unavailable) rule(boundary, subTop, boundary, subBottom)
      }
      const pos = clip(x, width / 2, w - width / 2)
      if (pos - width / 2 > labelEdge) {
        clockLabels.push({label, x:pos, half:width / 2})
        labelEdge = pos + width / 2 + 5
      }
    })
  }
  drawLabels()
  if (!bars.length) return
  const thickness = Math.max(1, step * 0.67)
  const rising = i => bars[i].close - (intraday ? bars[i - 1]?.close ?? baseline : bars[i].open)
  if (!intraday) {
    for (let i = start; i < end; i++) {
      const bar = bars[i], x = X(i), color = tone(rising(i))
      const y = Math.min(Y(bar.open), Y(bar.close))
      const height = Math.max(1, Math.abs(Y(bar.open) - Y(bar.close)))
      rule(x, Y(bar.high), x, Y(bar.low), color)
      const hollow = rising(i) > 0 && thickness >= 3
      c.fillStyle = hollow ? 'white' : color
      c.fillRect(x - thickness / 2, y, thickness, height)
      if (hollow) c.strokeRect(x - thickness / 2, y, thickness, height)
    }
  }
  lines.forEach((l, i) => path(l, Y, intraday ? (i === 0 ? 1.8 : 1.6) : 1.25, intraday && i === 0))
  if (intraday) {
    const x = X(end - 1), y = Y(bars[end - 1].close)
    if (timeAxis) {
      c.beginPath()
      c.arc(x, y, 6, 0, 2 * Math.PI)
      c.fillStyle = 'rgba(49,94,251,0.18)'
      c.fill()
    }
    c.beginPath()
    c.arc(x, y, timeAxis ? 3.5 : 2.25, 0, 2 * Math.PI)
    c.fillStyle = blue
    c.fill()
    if (timeAxis) {
      c.lineWidth = 1.25
      c.strokeStyle = '#fff'
      c.stroke()
    }
  }

  view.trades = trades
  view.badges = paintTrades(c, trades, X, Y, {left,right,top,bottom})
  if (indicator.unavailable) return view
  const subValues = [0, ...indicator.lines.flatMap(l => cut(l.values))]
  if (indicator.hist) subValues.push(...cut(indicator.hist))
  if (indicator.reference) subValues.push(indicator.reference)
  const lower = Math.min(...subValues)
  const upper = Math.max(...subValues) || (lower === 0 ? 1 : 0)
  const subY = v => subTop + (upper - v) / (upper - lower) * (subBottom - subTop)
  for (const v of [upper, lower]) {
    rule(left, subY(v), right, subY(v))
    const label = short(v, Math.abs(v) < 0.01 && v !== 0 ? 4 : 2)
    c.fillStyle = gray
    c.textAlign = 'right'
    c.fillText(label, left - 6, subY(v), left - 6)
  }
  if (indicator.reference || lower < 0) rule(left, subY(indicator.reference || 0), right, subY(indicator.reference || 0), '#c0cade', true)
  if (indicator.hist) {
    c.globalAlpha = 0.85
    for (let i = start; i < end; i++) {
      const v = indicator.hist[i]
      if (!valid(v)) continue
      c.fillStyle = tone(key === 'VOL' ? rising(i) : v)
      c.fillRect(X(i) - thickness / 2, subY(0), thickness, subY(v) - subY(0))
    }
    c.globalAlpha = 1
  }
  indicator.lines.forEach(l => {
    path(l, subY, 1.5)
    if (key === 'ratioBS') {
      c.fillStyle = l.color
      for (let i = start; i < end; i++) if (valid(l.values[i])) {
        c.beginPath()
        c.arc(X(i), subY(l.values[i]), 2.3, 0, 2 * Math.PI)
        c.fill()
      }
    }
  })
  return view
}

function timestamp(asof, zone) {
  if (!asof) return '时间未提供'
  return `<time>${esc(asof)}</time> <span>${esc(zone)}</span>`
}

function sourceText(source, asof, snapshot, zone, label) {
  snapshot ||= String(source).includes('快照')
  const feed = feedName(source).replace(' · ' + zone, '')
  return `<span class="dt-chip ${snapshot ? 'dt-archive' : ''}">${snapshot ? '历史快照' : '公开行情'}</span>
    <span>${esc(feed)}</span><span class="dt-asof">${esc(label)} ${timestamp(asof, zone)}</span>`
}

function bitcoinReference(bar, quote, window) {
  if (!bar) return {prev:null, newer:false}
  // The quote may be dated yesterday in New York. Compare Beijing with
  // Beijing, or use both original exchange timestamps on an older feed.
  const local = quote.beijingAsOf
  const quoted = local || quote.asof
  const observed = local ? bar.time : bar.exchangeTime
  if (!quoted || !observed) return {prev:null, newer:false}
  const sameWindow = local ? local >= window.start && local < window.rollover
    : observed.slice(0,10) === quoted.slice(0,10)
  return {prev:sameWindow ? quote.prev : null, newer:quote.stale && observed > quoted}
}

function sessionInfo(q) {
  const session = sessionOf(q) || {}
  const {state, verified, reason, nextOpen, local} = session
  const known = state && state !== 'unknown' && verified
  const label = session.label || '交易时段待核验'
  const style = !known ? 'unknown' : state === 'open' ? 'open' : 'closed'
  const date = local && isUS(q)
    ? marketZone(q) + ' ' + local.slice(0,10) : local?.slice(0,10)
  const description = [date, reason && reason !== label ? reason : '', !known && !label.includes('核验') ? '日历未核验' : ''].filter(Boolean)
  const next = state === 'break' ? '下次复市' : '下次开盘'
  return `<div class="dt-session dt-session-${style}">
    <div><b>${esc(label)}</b><span>${description.map(esc).join(' · ')}</span></div>
    ${known && state !== 'open' && nextOpen ? `<div class="dt-next">${next} ${timestamp(nextOpen, marketZone(q))}</div>` : ''}
  </div>`
}

// Only the server can grant delayed matching. During outages expire the
// last known eligibility locally, without extrapolating a price or trade.
export function ageQuote(q, receivedAt) {
  if (q.snapshot) return q
  const age = (q.ageSeconds ?? 0) + Math.floor(Math.max(0, Date.now() - receivedAt) / 1000)
  if (age > 1200 && (q.delayedMatch || (q.ageSeconds ?? 0) <= 1200)) {
    return {...q, stale:true, delayedMatch:false, ageSeconds:age, lagLabel:'报价超时'}
  }
  return age > 60 && !q.stale ? {...q, stale:true, ageSeconds:age} : q
}

export function manualMatchNote(q) {
  if (q.snapshot) return '旧快照仅供参考，不参与撮合。手动委托等待新成交。'
  if (q.ageSeconds > 1200) return '行情延迟超过 20 分钟，手动委托等待有效的新成交。'
  if (q.delayedMatch && q.asof) return '行情延迟 ≤ 20 分钟，手动委托可按随后收到的新成交模拟撮合。'
  return q.stale ? '可提交手动委托，等待有效的新成交。' : ''
}

// Only the server can start a candle. Between chart loads, fold newer
// observations into the chart copy for that same trading day and period.
function updateFormingBar(bars, period, q) {
  const tail = bars.at(-1)
  if (!tail?.forming || !tail.quoteAsOf || !(q.asof > tail.quoteAsOf) ||
      q.candleDay !== tail.time || !q.livePeriods?.includes(period) ||
      q.snapshot || q.simulated || !valid(q.price) || q.price <= 0) return false
  tail.quoteAsOf = q.asof
  tail.close = +q.price
  tail.high = Math.max(tail.high, tail.close)
  tail.low = Math.min(tail.low, tail.close)
  return true
}

// Keep just one unaggregated point after the published minutes. A full chart
// refresh supplies the volume and the official bar, including any missing gaps.
function updateMinuteTail(bars, axis, q) {
  const tail = bars.at(-1), session = sessionOf(q), time = stampOf(q)
  if (!axis || !tail || !session?.verified || !session.local || session.state !== 'open' ||
      !time || time <= tail.time || time > session.local || q.simulated || q.snapshot ||
      (q.stale && !q.delayedMatch) || !valid(q.price) || q.price <= 0) return false
  let position
  const date = time.slice(0,10)
  if (q.market === 'US' && axis.extended && axis.start && axis.date === session.date) {
    if (!q.beijingSession || !q.beijingAsOf || (q.tradeDay && q.tradeDay !== axis.date)) return false
    const wall = t => Date.parse(t.replace(' ', 'T') + 'Z')
    position = (wall(time) - wall(axis.start)) / 60000
    if (position >= axis.minutes) return false
  } else if ((q.market === 'CN' || (q.market === 'INDEX' && /^(sh|sz|bj)/.test(q.symbol))) &&
      axis.minutes === 240 && date === tail.time.slice(0,10) && date === session.local?.slice(0,10)) {
    const [h,m,s=0] = time.slice(11).split(':').map(Number)
    const minute = h*60 + m + s/60
    if (minute >= 570 && minute <= 690) position = minute - 570
    else if (minute >= 780 && minute <= 900) position = minute - 660
  }
  if (!Number.isFinite(position) || position <= axis.offsets.at(-1)) return false
  const i = bars.length - (tail.quoteOnly ? 1 : 0)
  bars[i] = {time, exchangeTime:q.asof, tradeDay:axis.date || date,
    close:+q.price, volume:null, amount:null, quoteOnly:true}
  axis.offsets[i] = position
  return true
}

// Use the complete series so the first visible candle also has a reference
// after panning. A candle never replaces the live quote used for orders.
function candleReading(series, i) {
  const bar = series.bars[i]
  const prev = series.bars[i - 1]?.close
  const change = prev > 0 ? bar.close - prev : null
  return {...bar, prev, price:bar.close, change, pct:prev > 0 ? 100 * change / prev : null,
    source:series.feed, snapshot:series.snapshot}
}

function priceStats(quote, digits, period, candle) {
  const q = candle || quote
  const price = v => v > 0 ? fmt(v, digits) : '—'
  const quoteStat = (label, value, color = '') => `<div><dt>${label}</dt><dd style="color:${color}">${value}</dd></div>`
  const byPrev = value => valid(value) && q.prev ? tone(value - q.prev) : ''
  const derivative = /OPT|FUT/.test(quote.market)
  const showPrev = candle || derivative || quote.market === 'INDEX'
  const currency = quote.market === 'INDEX' ? '点' : quote.market === 'HK' ? 'HKD' : quote.market.startsWith('US') ? 'USD' : 'CNY'
  const spread = q.prev && valid(q.high) && valid(q.low) ? fmt(100 * (q.high - q.low) / q.prev) + '%' : '—'
  const source = candle
    ? `<span class="dt-chip dt-candle">${periods[period]} · ${isUS(quote)?'美股交易日 ':''}<time>${esc(q.time)}</time> · ${q.forming?'最新价':'收盘价'}</span>
       <span class="dt-asof">${q.snapshot ? '历史快照 · ' : ''}${esc(q.source)}</span>`
    : sourceText(q.source, stampOf(q), q.snapshot, marketZone(q), '报价时间')
  return `<div class="dt-price">
    <div><strong style="color:${tone(q.change)}">${price(q.price)}</strong> <small>${currency}</small></div>
    <div style="color:${tone(q.change)}"><b>${signed(q.change, digits)}</b><b>${pct(q.pct)}</b></div>
    <div class="dt-source">${source}</div></div>
    <dl class="dt-stats">
      ${quoteStat('最高', price(q.high), byPrev(q.high))}
      ${quoteStat(candle ? '前收' : showPrev ? '昨收' : '实时净值', showPrev ? price(q.prev) : fmt(q.nav, 4))}
      ${quoteStat('成交量', short(q.volume))}
      ${quoteStat('最低', price(q.low), byPrev(q.low))}
      ${quoteStat(showPrev ? '振幅' : '溢价', showPrev ? spread : pct(q.premium))}
      ${quoteStat('成交额', short(q.amount, 2))}
      ${quoteStat(candle ? '开盘' : '今开', price(q.open), byPrev(q.open))}
      ${candle ? quoteStat('涨跌额', signed(q.change, digits), tone(q.change)) : quoteStat('量比', fmt(q.ratio))}
      ${candle ? quoteStat('涨跌幅', pct(q.pct), tone(q.change)) : quoteStat(derivative ? '模拟杠杆上限' : '规模', derivative ? ({CNOPT:500,CNFUT:9,USOPT:1250,USFUT:1250}[q.market] + '×') : short(q.cap))}
    </dl>`
}

function quoteNote(candle, q) {
  if (!candle) return '前台约每 ' + quoteInterval(q) / 1000 + ' 秒检查报价，行情可能延迟'
  return candle.prev ? '涨跌与振幅均按前一根收盘价计算' : '缺少前收，涨跌与振幅暂缺'
}

function summary(q, digits, period, candle) {
  const derivative = /OPT|FUT/.test(q.market)
  const contract = derivative ? [
    q.underlying ? '标的 ' + esc(q.underlying) : '',
    valid(q.strike) ? '行权价 ' + esc(q.strike) : '',
    q.expiry ? '到期日 ' + esc(q.expiry) : '',
    q.multiplier ? '合约乘数 ' + multiplierText(q) : '',
    q.continuous ? '主连 · 连续合约' : ''
  ].filter(Boolean).join('　') : ''
  return `${sessionInfo(q)}
    <div class="dt-values">${priceStats(q, digits, period, candle)}</div>
    ${contract ? `<div class="dt-contract">${contract}</div>` : ''}
    ${q.stale || q.snapshot || q.delayedMatch ? `<div class="dt-stale">${esc(q.lagLabel || (q.snapshot ? '行情快照' : q.delayedMatch ? '延迟行情' : '等待更新'))} · ${q.market === 'INDEX' ? '仅展示最近一次可用的指数行情。' : manualMatchNote(q)}</div>` : ''}
    <div class="dt-rate"><i></i><span>${quoteNote(candle, q)}</span></div>`
}

function orderBook(data, digits, mode) {
  const { quote: q, bids = [], asks = [], ticks = [] } = data
  const color = p => valid(p) && q.prev ? tone(p - q.prev) : ''
  const heading = items => `<div class="dt-row dt-cols">${items.map(x => `<span>${x}</span>`).join('')}</div>`
  const absent = label => `<p class="dt-empty">${label}</p>`
  if (mode !== 'depth') {
    if (!ticks?.length || data.ticksSimulated) return absent('行情源暂无逐笔成交数据')
    const big = mode === 'big'
    const rows = big ? ticks.filter(t => t.price * t.volume >= 200000) : ticks
    const day = t => t?.time?.includes(' ') ? t.time.slice(0,10) : null
    const date = day(rows[0]||ticks[0]) || (q.market === 'CN' ? q.asof?.slice(0,10) : null)
    const detail = rows.slice(0, 30).map((t,i) => {
      const divider = i && day(t) && day(t) !== day(rows[i-1])
        ? `<div class="dt-feednote">${esc(day(t))}</div>` : ''
      return `${divider}<div class="dt-row">
        <span title="${esc(t.time)}">${esc(String(t.time).split(' ').at(-1))}</span><b style="color:${color(t.price)}">${fmt(t.price, digits)}</b>
        <b style="color:${t.side === 'buy' ? red : t.side === 'sell' ? green : gray}">${short(t.volume)} ${t.side === 'buy' ? '买' : t.side === 'sell' ? '卖' : '—'}</b></div>`
    }).join('')
    return `<div class="dt-feednote">公开成交 · ${big ? '价 × 量 ≥ 20 万' : '最近成交'}
      <span>成交日期 ${timestamp(date, marketZone(q))}</span></div>
      ${heading(['时间', '成交价', '成交量'])}<div class="dt-list">${detail || absent(big ? '暂无符合条件的大单' : '暂无成交明细')}</div>`
  }
  if (data.bookSimulated || !bids || !asks) return absent('行情源暂无五档报价')
  const total = arr => arr.reduce((sum, pair) => sum + n(pair[1]), 0)
  const buy = total(bids), sell = total(asks)
  if (buy + sell === 0) return absent('暂无可用的五档报价')
  const pressure = Math.round(100 * buy / (buy + sell))
  const maxVol = Math.max(...[...bids, ...asks].map(pair => n(pair[1])), 1)
  function depthRow(level, isBuy) {
    const [p, vol] = (isBuy ? bids : asks)[level - 1] || []
    return `<div class="dt-row">
      <span>${isBuy ? '买' : '卖'}${'一二三四五'[level - 1]}</span>
      <b style="color:${color(p)}">${fmt(p, digits)}</b>
      <b class="dt-size"><i style="width:${n(vol) / maxVol * 100}%;background:${isBuy ? red : green}"></i>${short(vol)}</b>
    </div>`
  }
  return `<div class="dt-feednote">公开盘口 · 五档委托量<span>报价时间 ${timestamp(stampOf(q), marketZone(q))}</span></div>
    <div class="dt-pressure"><b style="color:${red}">买 ${pressure}%</b><b style="color:${green}">${100 - pressure}% 卖</b></div>
    <div class="dt-meter"><i style="width:${pressure}%"></i></div>
    ${heading(['档位', '委托价', '委托量'])}
    ${[5,4,3,2,1].map(i => depthRow(i, false)).join('')}
    <div class="dt-mid"><span>最新价</span><b style="color:${tone(q.change)}">${fmt(q.price, digits)}</b><span>${pct(q.pct)}</span></div>
    ${[1,2,3,4,5].map(i => depthRow(i, true)).join('')}`
}

function tabButtons(group, choices, current) {
  return Object.entries(choices).map(([value, label]) =>
    `<button data-${group}="${value}" aria-pressed="${current === value}">${label}</button>`).join('')
}

function digitsFor(q) {
  if (q.market === 'CNOPT' || (q.price > 0 && q.price < 1)) return 4
  return q.market === 'HK' || (valid(q.price) && Math.abs(q.price * 100 - Math.round(q.price * 100)) > 0.001) ? 3 : 2
}

export function mountDetail(container, symbol, ctx) {
  const { icon, api, toast } = ctx
  let period = 'time', key = 'VOL', book = 'depth'
  let offset = 0, count = 0, requestId = 0, busy = false, closed = false
  let data, series, view, drag, cursor, nextChart = 0, receivedAt = 0
  let selectedCandle = null, pointerX = null, pointerY = null
  const button = (action, glyph, label) => `<button data-action="${action}" aria-label="${label}" title="${label}">${icon(glyph, 20)}</button>`
  const el = document.createElement('div')
  el.className = 'dt-view'
  el.innerHTML = `<div class="dt-head">
    ${button('back', 'back', '返回')}
    <div class="dt-title"><strong>${esc(symbol)}</strong></div>
    <div>${button('refresh','refresh','刷新行情')}${button('search','search','搜索')}</div>
  </div>
  <div class="dt-summary dt-card"></div>
  <div class="dt-grid">
    <section class="dt-card dt-chart">
      <div class="dt-control">
        <div class="dt-tabs">${tabButtons('period', periods, period)}</div>
        <div class="dt-zoom">${button('out','minus','缩小')}${button('in','plus','放大')}<button data-action="latest">最新</button></div>
      </div>
      <div class="dt-main-source dt-source"></div>
      <div class="dt-ohlc"></div>
      <div class="dt-legend"></div>
      <div class="dt-plot">
        <canvas tabindex="0" role="img" aria-label="行情图，可用左右方向键查看数据，拖动查看历史，按加减号缩放"></canvas>
        <div class="dt-readout"></div>
        <div class="dt-marker" hidden><i></i><i></i><b></b></div>
        <div class="tm-tip" hidden></div>
        <div class="dt-state" role="status">正在加载行情…</div>
      </div>
      <details class="tm-records" hidden></details>
      <div class="dt-choices" aria-label="选择一个副图指标">${tabButtons('study', Object.fromEntries(Object.keys(indicators).map(x => [x, x])), key)}</div>
      <div class="dt-note"></div>
    </section>
    <aside class="dt-card dt-side">
      <div class="dt-tabs">${tabButtons('book', {depth:'五档', ticks:'明细', big:'大单'}, book)}</div>
      <div class="dt-book"></div>
    </aside>
    <div class="dt-moves" id="dt-moves" tabindex="-1" hidden></div>
  </div>
  <div class="dt-dock">
    <button data-action="buy" class="dt-deal" disabled>买入</button>
    <button data-action="sell" class="dt-deal" disabled>卖出</button>
    <button data-action="cancel">${icon('close')}撤单</button>
    <button data-action="history">${icon('clock')}查询</button>
    <button data-action="watch"></button>
  </div>`
  container.replaceChildren(el)
  const $ = selector => el.querySelector(selector)
  const canvas = $('canvas')
  const chartLabel = canvas.getAttribute('aria-label')
  const marker = $('.dt-marker')
  const state = $('.dt-state')
  const control = action => $(`[data-action="${action}"]`)
  const moves = $('.dt-moves')
  let movesTime = '', movesHTML = ''
  function refreshMoves(result) {
    if (!result.moves || result.quote.symbol !== symbol) return
    const stamp = result.moves.asof || stampOf(result.quote)
    if (stamp && stamp < movesTime) return
    // Keep the analysis paired with its own quote, even as the tape advances.
    const html = movePanel(result.moves, result.quote)
    if (html !== movesHTML) {
      const focused = moves.contains(document.activeElement)
      moves.innerHTML = html
      movesHTML = html
      moves.hidden = !html
      if (focused) moves.querySelector('[data-moves]')?.focus({preventScroll:true})
    }
    movesTime = stamp || movesTime
    control('explain').hidden = moves.hidden
  }
  function select(group, value) {
    el.querySelectorAll(`[data-${group}]`).forEach(b => b.setAttribute('aria-pressed', b.dataset[group] === value))
  }
  function watchState() {
    const watched = ctx.isWatched(symbol)
    control('watch').innerHTML = watched ? icon('check') + '已自选' : icon('star') + '加自选'
    control('watch').setAttribute('aria-pressed', watched)
  }
  watchState()
  function message(text, retry = false, waiting = false) {
    state.hidden = !text
    state.classList.toggle('dt-wait', waiting)
    $('.dt-plot').classList.toggle('dt-blank', retry)
    state.innerHTML = (retry ? icon('chart',31) : '') + esc(text) +
      (retry ? '<button data-action="refresh">重新加载</button>' : '')
  }
  function showCandle(candle) {
    if (!selectedCandle && !candle) return
    selectedCandle = candle
    $('.dt-values').innerHTML = priceStats(data.quote, candle ? series.digits : digitsFor(data.quote), period, candle)
    $('.dt-rate span').textContent = quoteNote(candle, data.quote)
  }
  function refreshQuote() {
    const q = data.quote, digits = digitsFor(q)
    const focusJump = document.activeElement === control('explain')
    $('.dt-title').innerHTML = `<strong>${esc(q.name || symbol)}</strong>
      <span>${esc(markets[q.market])} · ${esc(q.code || symbol)}</span>`
    $('.dt-summary').innerHTML = summary(q, selectedCandle ? series.digits : digits, period, selectedCandle)
    $('.dt-rate').insertAdjacentHTML('beforeend', `<button data-action="explain" aria-controls="dt-moves" class="dt-explain"${moves.hidden ? ' hidden' : ''}>异动解读 ${icon('down',15)}</button>`)
    if (focusJump) control('explain').focus({preventScroll:true})
    const index = q.market === 'INDEX'
    $('.dt-side').hidden = index
    $('.dt-grid').classList.toggle('dt-index', index)
    $('.dt-dock').hidden = index
    if (!index) {
      const scroll = $('.dt-list')?.scrollTop
      $('.dt-book').innerHTML = orderBook(data, digits, book)
      if (scroll && $('.dt-list')) $('.dt-list').scrollTop = scroll
    }
    for (const name of ['buy', 'sell']) control(name).disabled = !(q.price > 0)
    watchState()
  }

  function expire() {
    if (!data) return
    const aged = ageQuote(data.quote, receivedAt)
    if (aged === data.quote) return
    data.quote = aged
    receivedAt = Date.now()
    refreshQuote()
  }

  function acceptQuote(q, detail) {
    if (!q || q.simulated || q.symbol !== symbol || !(q.price > 0)) return
    const previous = data?.quote
    if (previous) {
      // The slower chart response can carry an older exchange clock.
      if (sessionOf(q)?.local < sessionOf(previous)?.local) return
      // Exchanges may close, reopen or enter a holiday with no new print.
      if (sessionInfo(previous) !== sessionInfo(q) || quoteInterval(previous) !== quoteInterval(q)) {
        if (quoteInterval(previous) === 30000 && quoteInterval(q) !== 30000) nextChart = 0
        data.quote = {...previous, session:q.session, beijingSession:q.beijingSession, refreshMs:q.refreshMs}
        $('.dt-session').outerHTML = sessionInfo(q)
        $('.dt-rate span').textContent = quoteNote(selectedCandle, q)
      }
      if (!q.asof || q.asof < previous.asof) return
      if (q.asof === previous.asof && q.price !== previous.price) return
      if (q.asof !== previous.asof && (q.snapshot || (q.stale && !q.delayedMatch)) && !previous.stale) return
      if (q.asof === previous.asof && !!q.stale === !!previous.stale &&
          !!q.snapshot === !!previous.snapshot && !!q.delayedMatch === !!previous.delayedMatch && !detail) return
    }
    receivedAt = Date.now()
    const sameDay = (previous?.tradeDay || previous?.asof?.slice(0,10)) === (q.tradeDay || q.asof?.slice(0,10))
    data = {
      quote:q, bids:detail?.bids ?? q.bids ?? [], asks:detail?.asks ?? q.asks ?? [],
      ticks:detail?.ticks ?? (sameDay ? data?.ticks : []) ?? [],
      ticksSimulated:detail?.ticksSimulated, bookSimulated:detail?.bookSimulated
    }
    if (!detail && series && (series.intraday
      ? period === 'time' && !series.snapshot && updateMinuteTail(series.bars, series.timeAxis, q)
      : updateFormingBar(series.bars, period, q))) {
      if (series.intraday) {
        series.stamp = series.bars.at(-1).time
        $('.dt-main-source').innerHTML = series.source + '<span>最新报价 ' + esc(series.stamp) + '</span>'
      }
      series.lines = priceLines(series.bars, series.intraday, period === 'time')
      series.digits = digitsFor(q)
      renderStudy(cursor)
    }
    refreshQuote()
  }

  function inspect(i, hit) {
    if (!view) return
    tradeTip($('.tm-tip'), view.badges, i, hit)
    marker.hidden = i == null
    cursor = i
    view.drawLabels(i)
    i ??= view.end - 1
    const { lines, bars, digits, indicator } = series
    const bar = bars[i]
    if (!marker.hidden) {
      marker.style.setProperty('--x', view.X(i) + 'px')
      marker.style.setProperty('--y', view.Y(bar.close) + 'px')
      marker.style.setProperty('--price-edge', view.axisRight + 'px')
    }
    const row = [['开', bar.open], ['高', bar.high], ['低', bar.low], [bar.forming?'最新':'收', bar.close]]
    const candle = series.intraday ? null : candleReading(series, i)
    showCandle(marker.hidden ? null : candle)
    const ref = series.intraday ? bars[i - 1]?.close ?? (period === 'time' ? series.prev : bar.open) : candle.prev
    const zone = series.zone ? series.zone + ' ' : ''
    $('.dt-ohlc').innerHTML = `<span>${esc(zone + bar.time)}</span>` + (series.intraday
      ? bar.quoteOnly ? '<span>最新报价</span>' : `<span>成交量 <b>${short(bar.volume)}</b></span>`
      : row.map(([label, price]) =>
      `<span>${label} <b style="color:${tone(price - ref)}">${fmt(price, digits)}</b></span>`).join('') +
      `<span>涨跌 <b style="color:${tone(candle.change)}">${signed(candle.change, digits)}　${pct(candle.pct)}</b></span>`)
    const label = (name, value, color) => `<span><i style="background:${color}"></i>${name} <b>${value}</b></span>`
    $('.dt-legend').innerHTML = lines.map((l,j) => label(l.label, fmt(l.values[j && bar.quoteOnly && i>0 ? i-1 : i], digits), l.color)).join('')
    let info = ''
    if (((cursor == null && ['BBD','capitalGame','ratioBS'].includes(key)) ||
        (bar.quoteOnly && ['VOL','量比'].includes(key))) && !indicator.unavailable) {
      const field = key === 'ratioBS' ? b => b.bs : ['VOL','量比'].includes(key) ? b => b.volume : b => b.flow?.[0]
      let last = i
      while (last >= view.start && !valid(field(bars[last]))) last--
      if (last >= view.start && last !== i) {
        i = last
        info = '<span>' + esc(zone + bars[i].time) + '</span>'
      }
    }
    if (indicator.hist) {
      const v = indicator.hist[i]
      info += label(key, short(v, key === 'VOL' ? 0 : 3), key === 'VOL' ? tone(bar.close - (series.intraday ? ref : bar.open)) : tone(v))
    }
    if (indicator.unavailable) info = `<b>${key} 暂无数据</b><span>${indicator.unavailable}</span>`
    $('.dt-readout').innerHTML = info + indicator.lines.map(l => label(l.label, short(l.values[i], 3), l.color)).join('')
  }

  function draw(i) {
    if (!series) return
    const length = series.bars.length
    const defaultCount = series.intraday ? length : Math.min(length, Math.max(32, Math.floor(canvas.clientWidth / 8)))
    if (!count || series.timeAxis) count = defaultCount
    count = Math.min(count, length)
    offset = clip(offset, 0, length - count)
    view = paint(canvas, series, offset, count)
    tradeList($('.tm-records'), view?.trades||[])
    const title = series.timeAxis?.extended
      ? series.timeAxis.minutes === 1440 ? '美股 24 小时分时图' : '美股提前收市分时图'
      : series.timeAxis?.window ? '比特币期货分时图，北京时间 07:00 至次日 06:00' : '全日分时图'
    if (!length) {
      $('.dt-zoom').hidden = true
      canvas.setAttribute('aria-label', title + '，等待公开行情')
      return
    }
    if (!view) return
    $('.dt-zoom').hidden = !!series.timeAxis
    canvas.setAttribute('aria-label', series.timeAxis ? title + '，可用左右方向键查看已公布的行情' : chartLabel)
    control('out').disabled = count >= length
    control('in').disabled = !!series.timeAxis || count <= 12
    control('latest').disabled = !offset && count === defaultCount
    canvas.classList.toggle('dt-pan', count < length)
    if (pointerX != null) {
      const rect=canvas.getBoundingClientRect()
      const hit=hitTrade(view.badges,pointerX-rect.left,pointerY-rect.top)
      inspect(hit?.items[0].i??view.indexAt(pointerX-rect.left), hit)
    }
    else inspect(i == null ? null : clip(i, view.start, view.end - 1))
  }

  function renderStudy(i) {
    if (!series) {
      $('.dt-note').textContent = key + ' 暂无数据。' + (['VOL', '量比', 'MACD'].includes(key) ? '请选择有完整行情的周期。' : indicators[key])
      return
    }
    series.key = key
    series.indicator = study(series.bars, key)
    $('.dt-readout').classList.toggle('dt-unavailable', !!series.indicator.unavailable)
    $('.dt-note').textContent = !series.bars.length
      ? (series.timeAxis?.cryptoDate ? '收到本时段公开行情后，图表和指标会自动更新。' : '收到该交易日的公开行情后，图表和指标会自动更新。')
      : series.indicator.unavailable ? '仅展示可从公开行情直接获取或计算的指标。' : indicators[key]
    draw(i)
  }

  function clearPlot() {
    showCandle(null)
    series = view = drag = cursor = pointerX = null
    marker.hidden = true
    tradeTip($('.tm-tip'), [], null)
    tradeList($('.tm-records'), [])
    $('.dt-zoom').hidden = false
    canvas.setAttribute('aria-label', chartLabel)
    for (const cls of ['.dt-main-source', '.dt-ohlc', '.dt-legend', '.dt-readout', '.dt-note']) $(cls).replaceChildren()
    canvas.getContext('2d').clearRect(0, 0, canvas.width, canvas.height)
    for (const name of ['out', 'in', 'latest']) control(name).disabled = true
  }

  async function load() {
    if (ctx.sameUser?.() === false) return clearPlot()
    const seq = ++requestId
    busy = true
    const started = Date.now()
    const chartDelay = period === 'time' ? 5000 : period === '5d' ? 12000 : 30000
    nextChart = started + chartDelay
    control('refresh').classList.add('dt-busy')
    try {
      const result = await api(`/api/detail?symbol=${encodeURIComponent(symbol)}&period=${period}`)
      if (closed || seq !== requestId) return
      if (ctx.sameUser?.() === false) return clearPlot()
      if (!result?.quote || result.quote.symbol !== symbol || result.quote.simulated) throw Error('未找到公开行情')
      acceptQuote(result.quote, result)
      if (!data) throw Error('未找到公开行情')
      if (quoteInterval(data.quote) === 30000) nextChart = started + 30000
      refreshMoves(result)
      const {bars, intraday, timeAxis} = chartData(result, period)
      if (!intraday) updateFormingBar(bars, period, data.quote)
      if (period === 'time' && !result.snapshot && !result.bars?.[0]?.snapshot)
        updateMinuteTail(bars, timeAxis, data.quote)
      const stamp = bars.at(-1)?.time
      const waiting = !stamp && !!(timeAxis?.extended || timeAxis?.cryptoDate)
      if (series && ((!stamp && (!waiting || series.stamp && timeAxis.date === series.timeAxis?.date)) || stamp < series.stamp || timeAxis?.date < series.timeAxis?.date)) {
        throw Error('未获得新的历史数据')
      }
      if (!stamp) {
        clearPlot()
        if (!waiting) {
          message('行情源暂无该周期的数据，可切换周期查看。', true)
          return
        }
      }
      if (count === series?.bars.length) count = bars.length
      const latest = bars.at(-1)
      const sameDay = latest && (data.quote.tradeDay && timeAxis?.date
        ? timeAxis.date === data.quote.tradeDay
        : (latest.exchangeTime||latest.time).slice(0,10) === data.quote.asof?.slice(0,10))
      const {prev, newer} = timeAxis?.window ? bitcoinReference(latest, data.quote, timeAxis.window) : {
        prev:sameDay ? data.quote.prev : null,
        newer:timeAxis && data.quote.stale && stamp > stampOf(data.quote)
      }
      const timeLabel = periods[period] + (intraday ? '截至' : '最新日期')
      const priceTag = newer
        ? `<span>最新分时价 ${fmt(bars.at(-1).close, digitsFor(result.quote))}（仅展示）</span>` : ''
      const us = isUS(result.quote)
      const zone = timeAxis?.zone || (us ? intraday ? '北京时间' : '美股交易日' : '')
      const hours = timeAxis?.start && timeAxis.end
        ? ' · 北京时间 ' + esc(timeAxis.start.slice(11,16)) + ' 至' +
          (timeAxis.start.slice(0,10)===timeAxis.end.slice(0,10)?' ':'次日 ') + esc(timeAxis.end.slice(11,16)) : ''
      const extent = timeAxis?.window
        ? '<span class="dt-extent">北京时间 ' + esc(timeAxis.window.start) + ' 至次日 06:00 · 每天 07:00 切换，休市期间保留上个时段</span>'
        : us && timeAxis?.date
        ? '<span class="dt-extent">美股交易日 ' + esc(timeAxis.date) + hours + (timeAxis.extended && timeAxis.minutes < 1440?' · 提前收市':'') + ' · 无公开行情的时段留空</span>'
        : us && period === '5d' ? '<span class="dt-extent">按美股交易日分组，十字线显示北京时间。</span>' : ''
      const quoteZone = marketZone(result.quote)
      const chartSource = feedName(result.source)
      const snapshot = result.snapshot || result.bars?.[0]?.snapshot
      const feed = waiting ? '' : sourceText(chartSource, stamp, snapshot, zone || quoteZone, timeLabel)
      const source = feed + priceTag + extent
      if (cursor != null) {
        // A refresh may backfill missing minutes or switch trading days.
        const inspected = series?.bars[cursor]?.time
        const index = bars.findIndex(bar => bar.time === inspected)
        cursor = index < 0 ? null : index
      }
      series = { bars, stamp, source, feed:chartSource, snapshot, intraday, period, timeAxis, zone,
        symbol, trades:result.trades||[], lines: priceLines(bars, intraday, period === 'time'), prev, digits: digitsFor(data.quote) }
      message(waiting ? (timeAxis.cryptoDate ? '等待本时段公开分时行情（' + timeAxis.zone + '）' : '等待该交易日的公开分时行情') : '', false, waiting)
      $('.dt-main-source').innerHTML = source
      renderStudy(cursor)
    } catch (err) {
      if (closed || seq !== requestId) return
      if (!series) message(err.message || '行情加载失败', true)
      else $('.dt-main-source').innerHTML = '<em>刷新失败，保留上次数据</em> ' + series.source
    } finally {
      if (!closed && seq === requestId) {
        busy = false
        control('refresh').classList.remove('dt-busy')
      }
    }
  }

  function zoom(factor) {
    if (!view || series.timeAxis) return
    count = clip(Math.round(count * factor), 12, series.bars.length)
    draw(cursor)
  }
  function panTo(event) {
    if (!view) return
    const rect = canvas.getBoundingClientRect()
    const outside = !series.intraday && (event.clientY < rect.top || event.clientY > rect.bottom)
    const x = event.clientX - rect.left
    const hit = hitTrade(view.badges, x, event.clientY-rect.top, event.pointerType==='touch')
    const i = outside ? null : hit?.items[0].i??view.indexAt(drag ? Math.min(view.right, x) : x)
    pointerX = i != null && event.pointerType !== 'touch' ? event.clientX : null
    pointerY = event.clientY
    if (i !== cursor) inspect(i, hit)
    else if (view.badges.length) tradeTip($('.tm-tip'), view.badges, i, hit)
  }
  function clearInspection() {
    pointerX = null
    inspect()
  }
  canvas.onpointerdown = event => {
    if (!view) return
    canvas.setPointerCapture(event.pointerId)
    drag = { x: event.clientX, offset }
    panTo(event)
  }
  canvas.onpointermove = event => {
    if (!view) return
    if (drag && count < series.bars.length) {
      const next = clip(drag.offset + Math.round((event.clientX - drag.x) / view.step), 0, series.bars.length - count)
      if (next !== offset) {
        offset = next
        pointerX = null
        draw()
      }
    }
    panTo(event)
  }
  canvas.onlostpointercapture = () => { drag = null }
  canvas.onpointerleave = event => { if (!drag && event.pointerType !== 'touch') clearInspection() }
  canvas.onpointercancel = clearInspection
  canvas.onblur = () => { if (selectedCandle && pointerX == null) clearInspection() }
  canvas.onkeydown = event => {
    if (!view) return
    if (['ArrowRight', 'ArrowLeft'].includes(event.key)) {
      pointerX = null
      const i = clip((cursor ?? view.end - 1) + (event.key === 'ArrowRight' ? 1 : -1), 0, series.bars.length - 1)
      if (i < view.start || i >= view.end) {
        offset += i < view.start ? 1 : -1
        draw(i)
      } else inspect(i)
    } else if (event.key === '-' || event.key === '+') zoom(event.key === '-' ? 1.5 : 1 / 1.5)
    else if (event.key === 'Escape') clearInspection()
    else return
    event.preventDefault()
  }
  el.onclick = async event => {
    const button = event.target.closest('button')
    if (!button || button.disabled) return
    const next = button.dataset
    if (next.period && next.period !== period) {
      period = next.period
      if (isBitcoin(data?.quote)) refreshQuote()
      select('period', period)
      offset = count = 0
      clearPlot()
      message('正在加载' + periods[period] + '…')
      load()
    } else if (next.book) {
      book = next.book
      select('book', book)
      if (data) $('.dt-book').innerHTML = orderBook(data, digitsFor(data.quote), book)
    } else if (next.study) {
      key = next.study
      select('study', key)
      renderStudy(cursor)
    }
    switch (next.action) {
      case 'back': return ctx.back()
      case 'explain':
        moves.focus({preventScroll:true})
        moves.scrollIntoView({block:'start', behavior:matchMedia('(prefers-reduced-motion:reduce)').matches ? 'auto' : 'smooth'})
        return
      case 'search': return ctx.search()
      case 'refresh': return load()
      case 'in': return zoom(1 / 1.5)
      case 'out': return zoom(1.5)
      case 'latest':
        offset = count = 0
        return draw()
      case 'watch':
        button.disabled = true
        try {
          await ctx.toggleWatch(symbol)
          watchState()
        } catch (e) { toast(e.message || '更新自选失败') }
        finally { button.disabled = false }
        break
      case 'buy': case 'sell': case 'cancel': case 'history':
        if (data?.quote && data.quote.market !== 'INDEX') ctx.trade(data.quote, next.action)
        else toast('暂无可交易的报价')
    }
  }

  const resize = new ResizeObserver(() => draw(cursor))
  resize.observe(canvas)
  function chartTick() {
    if (!closed && ctx.sameUser?.() === false) return dispose()
    if (closed || document.hidden || ctx.paused?.()) return
    expire()
    if (busy || drag) return
    if (Date.now() >= nextChart) load()
  }
  const timer = setInterval(chartTick, 1000)
  const stopQuotes = pollQuotes({api, items:() => data ? [data.quote] : [],
    receive:quotes => acceptQuote(quotes[symbol]), paused:ctx.paused, failed:expire,
    fastOnly:() => period === 'time' && [1000,2000].includes(quoteInterval(data.quote))})
  clearPlot()
  load()
  function dispose() {
    closed = true
    clearInterval(timer)
    stopQuotes()
    resize.disconnect()
    el.remove()
  }
  return dispose
}
