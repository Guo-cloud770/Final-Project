// Personal fills only. Clock values are already Beijing times; candle keys use
// the exchange trading day supplied by the ledger, including overnight fills.
const colors={B:'#d62e47',S:'#00845f'}
const sides={buy:'B',cover:'B',short:'S',sell:'S'}
const names={buy:'买入开仓',cover:'买入平空',short:'卖出开空',sell:'卖出平仓'}
const escape=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[c])
const decimal=new Intl.NumberFormat('en-US',{minimumFractionDigits:2,maximumFractionDigits:8})
const clock=time=>Date.parse(time.replace(' ','T')+'Z')
const valid=(t,symbol)=>t&&Object.hasOwn(sides,t.side)&&t.symbol&&(!symbol||t.symbol===symbol)&&
  Number.isFinite(t.price)&&t.price>0&&Number.isFinite(t.qty)&&t.qty>0&&
  typeof t.time==='string'&&t.time.length>=16&&Number.isFinite(clock(t.time))

function candleKey(day,period){
  if(!day||!/^\d{4}-\d\d-\d\d$/.test(day))return null
  if(period==='month')return day.slice(0,7)
  // Monday is the first day of an exchange week, also across a year boundary.
  if(period==='week')return Math.floor((Date.parse(day+'T00:00:00Z')/86400000+3)/7)
  return day
}

export function chartTrades(trades,symbol,bars,period,start=0,end=bars.length){
  const fills=(trades||[]).filter(t=>valid(t,symbol))
  if(!fills.length||end<=start)return []
  const intraday=period==='time'||period==='5d'
  const keys=new Map(),out=[]
  for(let i=start;i<end;i++){
    const time=bars[i].time
    const k=intraday?time.slice(0,16):candleKey(time.slice(0,10),period)
    if(k!=null)keys.set(k,i)
  }
  for(const t of fills){
    const k=intraday?t.time.slice(0,16):candleKey(t.tradingDay,period)
    const i=keys.get(k)
    if(i!=null){
      if(!intraday&&t.tradingDay>bars[i].time.slice(0,10))continue
      out.push({trade:t,i,v:t.price})
      continue
    }
    // Five-day feeds may only carry a point every five minutes. Keep the
    // actual fill between those prints, never move it to a different day.
    if(!intraday||t.time<bars[start].time||t.time>=bars[end-1].time)continue
    let a=start,b=end-1
    while(b-a>1){
      const m=(a+b)>>1
      if(bars[m].time<t.time)a=m
      else b=m
    }
    const left=clock(bars[a].time),right=clock(bars[b].time)
    if(right<=left||right-left>5*60000)continue
    const ratio=(clock(t.time)-left)/(right-left)
    if(ratio>=0&&ratio<=1)out.push({trade:t,i:ratio<.5?a:b,v:t.price,a,b,ratio})
  }
  return out
}

export function trendTrades(rows,trades,symbol,metric){
  const out=[]
  if(!symbol){
    rows.forEach((r,i)=>{
      for(const trade of r.point.trades||[]){
        if(valid(trade))out.push({trade,i,v:r.v})
      }
    })
  }else if(trades?.length){
    const fills=trades.filter(t=>valid(t,symbol))
    const minutes=new Set(fills.map(t=>t.time.slice(0,16)))
    const index=new Map()
    rows.forEach((r,i)=>{
      const {time,qty}=r.point
      if(!minutes.has(time.slice(0,16)))return
      index.set(time,i)
      if(qty)index.set(time+'|'+qty,i)
    })
    for(const trade of fills){
      // Several partial fills can share a second but act on different sizes.
      // A full exit still belongs to the final mark before quantity became 0.
      const qty=trade.remainingQty===0?trade.qty:trade.remainingQty
      const i=index.get(trade.time+'|'+qty)??index.get(trade.time)??index.get(trade.time.slice(0,16))
      if(i!=null)out.push({trade,i,v:metric==='price'?trade.price:rows[i].v})
    }
  }
  return out
}

const clip=(x,a,b)=>Math.max(a,Math.min(b,x))

// Each execution retains its exact anchor. Nearby same-side badges may share
// a count; the hit target keeps every fill, even at the same price and second.
export function paintTrades(ctx,entries,X,Y,{left,right,top,bottom}){
  if(!entries.length||right-left<26||bottom-top<24)return []
  const columns=Math.max(1,Math.floor((right-left)/26)),width=(right-left)/columns
  const occupied=new Map(),groups=new Map()
  for(const entry of entries){
    const {trade:t,i,a,b,ratio}=entry
    const x=a==null?X(i):X(a)+(X(b)-X(a))*ratio
    const y=Y(entry.v)
    if(!Number.isFinite(x)||!Number.isFinite(y))continue
    const column=clip(Math.floor((x-left)/width),0,columns-1)
    const letter=sides[t.side],summary=!!t.aggregate
    const key=[column,letter,summary].join('-')
    if(!groups.has(key))groups.set(key,{column,letter,summary,items:[]})
    groups.get(key).items.push({...entry,x,y})
  }
  const badges=[...groups.values()]
  ctx.save()
  ctx.textAlign='center'
  ctx.textBaseline='middle'
  for(const badge of badges){
    const {column,letter,summary,items}=badge
    const anchor=items[0],dir=letter==='B'?1:-1
    const cx=left+(column+.5)*width
    const x=clip(anchor.x,cx-width/2+12,cx+width/2-12)
    const taken=occupied.get(column)||[]
    const target=anchor.y+dir*20
    let y=clip(target,top+10,bottom-10)
    if(taken.some(v=>Math.abs(v-y)<20)){
      let distance=Infinity
      for(let p=top+10;p<=bottom-10;p+=2){
        if(taken.every(v=>Math.abs(p-v)>=20)&&Math.abs(p-target)<distance){
          y=p
          distance=Math.abs(p-target)
        }
      }
    }
    taken.push(y)
    occupied.set(column,taken)
    Object.assign(badge,{x,y})
    const color=colors[letter]
    ctx.lineWidth=1
    ctx.strokeStyle=color
    ctx.fillStyle=color
    ctx.globalAlpha=.65
    for(const p of items){
      ctx.beginPath()
      ctx.moveTo(x,y)
      ctx.lineTo(p.x,p.y)
      ctx.stroke()
      ctx.beginPath()
      ctx.arc(p.x,p.y,2.2,0,2*Math.PI)
      ctx.fill()
    }
    ctx.globalAlpha=1
  }
  for(const {x,y,letter,summary,items} of badges){
    const color=colors[letter]
    const label=letter+(items.length>1?(items.length>9?'+':items.length):'')
    ctx.beginPath()
    ctx.arc(x,y,items.length>1?10:8.5,0,2*Math.PI)
    ctx.fillStyle=summary?'white':color
    ctx.fill()
    ctx.lineWidth=1.5
    ctx.strokeStyle=summary?color:'white'
    ctx.stroke()
    ctx.fillStyle=summary?color:'white'
    ctx.font='bold '+(items.length>1?10:11)+'px Arial,sans-serif'
    ctx.fillText(label,x,y+.5)
  }
  ctx.restore()
  return badges
}

export function hitTrade(badges,x,y,touch){
  let hit,distance=touch?18:11
  for(const badge of badges||[]){
    const d=Math.hypot(badge.x-x,badge.y-y)
    if(d<=distance){hit=badge;distance=d}
  }
  return hit
}

function line(t){
  const side=sides[t.side]
  const title=t.kind&&t.kind!=='历史汇总'?t.kind:names[t.side]
  return '<div><b class="tm-'+side+'">'+side+' '+escape(title)+(t.backfilled?' · 补录':'')+'</b> '+
    escape(t.symbol)+'　'+escape(t.time)+'<br>'+
    (t.aggregate?'历史汇总 · 委托记录时间 · 均价 ':'成交价 ')+decimal.format(t.price)+
    ' × '+t.qty.toLocaleString('en-US')+(t.orderId!=null?'　#'+escape(t.orderId):'')+'</div>'
}

export function tradeList(el,entries){
  el.hidden=!entries.length
  if(!entries.length){el.innerHTML='';return}
  const buys=entries.filter(e=>sides[e.trade.side]==='B').length
  const aggregate=entries.some(e=>e.trade.aggregate)
  const html='<summary>本图成交　<b class="tm-B">B 买 '+buys+'</b>　<b class="tm-S">S 卖 '+
    (entries.length-buys)+'</b>　明细'+(aggregate?' · 空心为历史汇总':'')+'</summary><div><small>北京时间'+
    (aggregate?' · 空心标记使用委托记录时间':'')+'</small>'+
    entries.slice().sort((a,b)=>b.trade.time.localeCompare(a.trade.time)).map(e=>line(e.trade)).join('')+'</div>'
  if(el.innerHTML!==html)el.innerHTML=html
}

export function tradeTip(el,badges,i,hit){
  const items=hit?.items||((i==null||!badges?.length)?[]:
    badges.flatMap(b=>b.items.filter(e=>e.i===i)))
  el.hidden=!items.length
  if(!items.length){
    if(el.innerHTML)el.innerHTML=''
    return
  }
  const x=hit?.x??items[0].x
  el.classList.toggle('tm-left',x>(el.parentElement?.clientWidth||0)/2)
  el.innerHTML=items.slice(0,3).map(e=>line(e.trade)).join('')+
    (items.length>3?'<small>另有 '+(items.length-3)+' 条，展开本图成交查看</small>':'')
}
