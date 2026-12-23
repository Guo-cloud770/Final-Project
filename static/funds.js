// Match funds.py. Cash uses 12 decimal places, quote prices use 8. Keep the
// division by leverage until after multiplying by the full order quantity.
const MAX_QTY = 1000000000000n
const SCALE = 1000000000000n
const CENT = 10000000000n
const pctScale = 10000n
const PRICE_SCALE = 100000000n
const MAX_PRICE = 1000000000n*PRICE_SCALE
const min = (a,b) => a < b ? a : b
const max = (a,b) => a > b ? a : b
const nearest = (a,b) => (a + b/2n) / b
const buying = side => side==='buy'||side==='cover'

function integer(value, max) {
  if (!/^[0-9]{1,13}$/.test(String(value))) return 0n
  const n = BigInt(value)
  return n<=max ? n : 0n
}

// A numeric JSON price can arrive as e.g. 1e-8. Never use the JS binary
// approximation to decide whether one more whole lot is affordable.
function scaled(value, digits, round=false) {
  const match = /^(\d{1,30})(?:\.(\d{0,30}))?(?:e([+-]?\d{1,2}))?$/i.exec(String(value))
  if (!match) return -1n
  const decimals = match[2] || ''
  const units = BigInt(match[1]+decimals)
  const places = digits + Number(match[3] || 0) - decimals.length
  if (places>=0) return units * 10n**BigInt(places)
  const denominator = 10n**BigInt(-places)
  return round ? nearest(units,denominator) : units/denominator
}
function fixed(n, digits) {
  const text = String(n).padStart(digits+1,'0')
  return text.slice(0,-digits)+'.'+text.slice(-digits)
}
const display = (units, divisor=1n) => fixed(nearest(units, CENT*divisor), 2)

function priceInput(value,label) {
  if (typeof value==='number'&&value>0||/^[0-9]{1,10}(?:\.[0-9]{1,8})?$/.test(String(value))) {
    const price=scaled(value,8)
    if (price>0n&&price<=MAX_PRICE&&(typeof value!=='number'||Number(fixed(price,8))===value)) return price
  }
  throw Error(label+'须大于 0 且不超过 10 亿，最多 8 位小数。')
}

function slipped(costs,side,price) {
  const slip=BigInt(costs?.slipBps??0)
  const adjusted=nearest(price*(buying(side)?pctScale+slip:pctScale-slip),pctScale)
  return max(1n,min(adjusted,MAX_PRICE))
}

export function executionTerms(costs,side,kind,quote,limit=null,protection=null) {
  if (!['buy','sell','short','cover'].includes(side)||!['market','limit'].includes(kind))
    throw Error('请选择有效的交易方向和委托方式')
  const px=scaled(quote,8,true),buy=buying(side)
  if (px<=0n||px>MAX_PRICE) throw Error('参考价无效')
  let guard
  if (kind==='limit') guard=priceInput(limit,'限价')
  else if (protection==null||protection==='') {
    // Round towards the reference so precision never widens the price band.
    const distance=px*BigInt(costs?.protectBps??0)/pctScale
    guard=buy?min(MAX_PRICE,px+distance):max(1n,px-distance)
  } else {
    guard=priceInput(protection,'保护价')
    if (buy?guard<px:guard>px) throw Error(buy?'买入保护价不能低于参考价':'卖出保护价不能高于参考价')
  }
  const adjusted=slipped(costs,side,px)
  return {basis:fixed(side==='short'?max(guard,px):guard,8),protection:fixed(guard,8),
    estimated:fixed(buy?min(guard,adjusted):max(guard,adjusted),8)}
}

// All fees use the unleveraged order notional. Apply the minimum once per
// order and round the result to cents, independently of margin precision.
function feeUnits(costs,side,notional,qty) {
  if (!costs||!qty) return 0n
  const rate=BigInt(costs.feeBps)+(buying(side)?0n:BigInt(costs.sellBps))
  const commission=nearest(notional*rate,CENT*pctScale)+qty*BigInt(costs.unitCents)
  return max(commission,BigInt(costs.minCents))*CENT
}

export function feeFor(costs,side,notional,qty) {
  return display(feeUnits(costs,side,scaled(notional,12,true),BigInt(qty)))
}

export function costPreview(costs,side,kind,quote,terms,multiplier,qty) {
  const px=scaled(quote,8,true),estimated=scaled(terms.estimated,8),guard=scaled(terms.protection,8)
  const units=scaled(multiplier,12)*BigInt(qty)/PRICE_SCALE
  const adjusted=slipped(costs,side,px)
  const outside=kind==='market'&&(buying(side)?adjusted>guard:adjusted<guard)
  // For an unmarketable limit, estimate a fill at the limit. The distance
  // between a resting order and the current quote is not slippage.
  const impact=max(0n,buying(side)?estimated-px:px-estimated)
  return {fee:display(feeUnits(costs,side,estimated*units,BigInt(qty))),
    slippage:fixed(nearest(impact*units,SCALE/PRICE_SCALE),8),outside}
}

export function sizeOrder(available,basis,multiplier,leverage,lot,mode,value,costs=null,side='buy') {
  const cash=scaled(available,12), price=scaled(basis,8,true)
  const mult=scaled(multiplier,12), lev=integer(leverage,1250n), step=integer(lot,MAX_QTY)
  let qty=mode==='qty'?integer(value,MAX_QTY):0n
  const slider=mode==='percent'?integer(value,pctScale):0n
  const result={maximum:0,qty:Number(qty),slider:Number(slider),amount:'0.00',frozen:'0.00',fee:'0.00',error:'',budget:null}
  const fail=error=>({...result,error,budget:null})
  if (cash<0n||cash>=10n**36n||price<=0n||price>MAX_PRICE||!lev||!step||
      !(mult===SCALE/10n||mult>=SCALE&&mult<=1000000n*SCALE&&mult%SCALE===0n)) {
    return fail('请先确认可用资金、价格和杠杆')
  }
  const unit=price*mult/PRICE_SCALE
  const fee=n=>feeUnits(costs,side,unit*n,n)
  const required=n=>unit*n+fee(n)*lev
  function affordable(budget) {
    const cap=budget*lev
    let low=0n,high=min(cap/(unit*step),MAX_QTY/step)
    while (low<high) {
      const mid=(low+high+1n)/2n
      if (required(mid*step)<=cap) low=mid
      else high=mid-1n
    }
    return low*step
  }
  result.maximum=Number(affordable(cash))
  let budget, divisor=1n
  if (mode==='amount') {
    if (!/^[0-9]{1,24}(?:\.[0-9]{0,2})?$/.test(String(value))) return fail('请输入资金金额，最多保留两位小数')
    budget=scaled(value,12)
    result.amount=display(budget)
    if (budget>cash&&budget>nearest(cash,CENT)*CENT) {
      result.slider=cash?10000:0
      return fail('输入资金超过可用资金')
    }
    budget=min(budget,cash)
  } else if (mode==='percent') {
    budget=cash*slider/pctScale
  } else if (mode==='qty') {
    budget=required(qty)
    divisor=lev
  } else return fail('无效的资金输入方式')
  if (mode!=='qty') {
    qty=affordable(budget)
    result.qty=Number(qty)
    result.budget=fixed(budget,12)
  }
  if (mode!=='percent'&&cash) result.slider=Number(min(pctScale,nearest(budget*pctScale,cash*divisor)))
  result.amount=display(budget,divisor)
  result.frozen=display(required(qty),lev)
  result.fee=display(fee(qty))
  if (mode==='qty'&&(!qty||qty%step!==0n)) return fail('数量须为 '+step+' 的正整数倍')
  if (!qty) return fail(budget?'资金不足一个交易单位':'请增加委托资金')
  if (qty>BigInt(result.maximum)) return fail('可用资金不足，请减少数量')
  return result
}
