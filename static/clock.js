// Display timestamps only. Keep asof, session.date and raw trade days for
// quote ordering and daily comparisons, even after Beijing midnight.
export const isUS = q => /^US(?:OPT|FUT)?$/.test(q?.market) || /^(?:us|US(?:OPT|FUT)_|idx(?:DJI|IXIC|SPX)$)/.test(q?.symbol)
export const sessionOf = q => q?.beijingSession || q?.session
export const marketZone = q => isUS(q) ? '北京时间' : sessionOf(q)?.zone || q?.zone ||
  (q?.market === 'HK' ? '香港时间' : q?.market?.startsWith('CN') ? '北京时间' : '市场当地时间')

// Legacy alerts in the browser have only an exchange wall time. Verify the
// candidate UTC offsets against the zone database, never the browser clock.
let eastern
function legacyStamp(raw) {
  if (typeof raw !== 'string' || !/^\d{4}-\d\d-\d\d \d\d:\d\d(:\d\d)?$/.test(raw)) return ''
  const wall = Date.parse(raw.replace(' ', 'T') + 'Z')
  if (!Number.isFinite(wall)) return ''
  eastern ??= new Intl.DateTimeFormat('en-US', {timeZone:'America/New_York', hour:'2-digit', hourCycle:'h23'})
  const candidates = [4,5].map(h => wall + h * 3600000)
    .filter(t => eastern.format(t) === raw.slice(11,13))
  if (candidates.length !== 1) return ''
  return new Date(candidates[0] + 8 * 3600000).toISOString().slice(0, raw.length).replace('T', ' ')
}

export const stampOf = q => isUS(q)
  ? (q.beijingAsOf ?? legacyStamp(q.asof))
  : q?.asof
export const feedName = source => String(source || '').replace(' · 美东时间', '')
