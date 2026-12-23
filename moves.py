"""Describe observable price and volume changes only. No I/O or forecast."""
from datetime import datetime, timedelta
from math import isfinite

import sessions
from freshness import beijing_stamp

_MONEY = {"CN":"亿元", "HK":"亿港元", "US":"亿美元"}
_REGION = {"sh000001":"CN", "sh000300":"CN", "sz399001":"CN", "sz399006":"CN",
           "idxHSI":"HK", "idxHSCEI":"HK", "idxHSTECH":"HK",
           "idxSPX":"US", "idxDJI":"US", "idxIXIC":"US"}


def _num(x):
    return type(x) in (int,float) and isfinite(x)


def _positive(x):
    return _num(x) and x > 0


def _stamp(s):
    try:
        if isinstance(s,str) and len(s)>=16:
            return datetime.fromisoformat(s)
    except ValueError:
        pass


def _tone(x):
    return "up" if x > 0 else "down" if x < 0 else "flat"


def _item(label,text,x=0,clock=""):
    return dict(label=label,text=text,tone=_tone(x),time=clock)


def _clock(stamp,region):
    if region in ("US", "USFUT"):
        return beijing_stamp(stamp.isoformat(" ",timespec="minutes"))[5:]
    return stamp.strftime("%H:%M")


def _result(title,stamp,items,rules,region=None,epoch=None):
    if not items:
        items = [_item("数据不足","缺少可核对的同期数据，暂时无法判断异动。")]
    result = dict(title=title,asof=stamp.strftime("%Y-%m-%d %H:%M:%S") if stamp else "",
                  tone=items[0]["tone"],items=items[:5],rules=rules)
    if region in ("US", "USFUT"):
        result.update(asof=beijing_stamp(result["asof"],epoch), zone="北京时间")
    return result


def _aligned(stamp,other,region):
    if not stamp or not other or stamp.date()!=other.date():
        return False
    # Vendors stamp identical cash-market closes at different publication times.
    close = sessions.equity_close(region,stamp.date())
    return abs((stamp-other).total_seconds())<=60 or (close is not None and min(stamp,other)>=close)


def _spread(rows,stamp,region,label,threshold):
    candidates = [r for r in rows if _num(r.get("pct")) and r.get("name") and
                  not r.get("simulated") and _aligned(stamp,_stamp(r.get("asof")),region)]
    if len(candidates)<2:
        return
    ordered = sorted(candidates,key=lambda r:r["pct"])
    a,b = ordered[-1],ordered[0]
    diff = a["pct"]-b["pct"]
    if diff >= threshold:
        return _item(label,f'{a["name"]} {a["pct"]:+.2f}%，{b["name"]} {b["pct"]:+.2f}%，'
                           f'相差 {diff:.2f} 个百分点。')


def _turnover(c,stamp,region):
    if region not in _MONEY:
        return
    ref = _stamp(c.get("asof"))
    if not ref or c.get("date")!=ref.date().isoformat() or not _aligned(stamp,ref,region):
        return
    if not (c.get("prevDate") and c["prevDate"]<c["date"]):
        return
    clock = ref.strftime("%H:%M")
    if c.get("intraday"):
        if region!="CN" or not ("09:30"<=clock<="11:30" or "13:00"<=clock<"15:00"):
            return
    else:
        close = sessions.equity_close(region,stamp.date())
        if not close or min(ref,stamp)<close:
            return
    parts = []
    change = 0
    for key,unit in (("amount",_MONEY[region]),("volume","亿股")):
        delta = c.get(key+"Delta")
        if _num(delta) and abs(delta)>=1e6:
            verb = "增加" if delta>0 else "减少"
            parts.append(f'{"成交额" if key=="amount" else "成交量"}{verb} {abs(delta)/1e8:,.2f} {unit}')
            change = change or delta
    if parts:
        name = {"CN":"沪深两市","US":"美股共同样本","HK":"港股共同样本"}[region]
        text = name+"较前一交易日同期，"+"，".join(parts)+"。"
        values = [c.get(k) for k in ("amount","volume","prevAmount","prevVolume")]
        if all(_positive(v) for v in values):
            amount, volume, prev_amount, prev_volume = values
            if (amount-prev_amount)*(volume-prev_volume)<0:
                unit = _MONEY[region][1:]
                text += (f"成交额与股数方向相反，每股平均成交金额从 {prev_amount/prev_volume:.2f} "
                         f"{unit}变为 {amount/volume:.2f} {unit}。这个均值也受成交股票构成影响。")
        return _item("同期对比",text,change,_clock(ref,region))


def market_moves(d):
    """Market breadth, aligned index/sector spreads and published matched-session totals."""
    rules = "样本涨跌占比达 60% 时提示方向，指数差达 1 个百分点时提示分化。仅比较同期数据。"
    stamp = _stamp(d.get("asof"))
    if not stamp or d.get("simulated"):
        return _result("缺少有效的大盘时间",None,[],rules)
    group = d.get("market")
    items = []
    title = ""
    up,down,flat = (d.get(k) for k in ("up","down","flat"))
    total = up+down+flat if all(type(n) is int and n>=0 for n in (up,down,flat)) else 0
    if total:
        lead = max(up,down)/total*100
        direction = "上涨" if up>down else "下跌"
        title = f"{lead:.1f}% 的样本股{direction}" if lead>=60 else "上涨和下跌的股票占比均不足六成"
        main_symbol = {"CN":"sh000001","HK":"idxHSI","US":"idxSPX"}.get(group)
        main = next((i for i in d.get("indices") or [] if i.get("symbol")==main_symbol),None)
        if (lead>=60 and main and main.get("name") and not main.get("simulated")
                and _num(main.get("pct")) and main["pct"]*(up-down)<0
                and _aligned(stamp,_stamp(main.get("asof")),group)):
            title = f'{main["name"]} {main["pct"]:+.2f}%，但{title}'
        items.append(_item("涨跌分布",f"{total:,} 只样本中，{up:,} 只上涨，{down:,} 只下跌，{flat:,} 只平盘。",
                           up-down if lead>=60 else 0))
    for item in (_spread(d.get("indices") or [],stamp,group,"指数分化",1),
                 _turnover(d.get("comparison") or {},stamp,group),
                 _spread(d.get("sectors") or [],stamp,group,"样本板块",2)):
        if item:
            items.append(item)
    bins = d.get("distribution") or []
    if len(bins)==11 and all(type(n) is int and n>=0 for n in bins) and bins[0]+bins[-1]:
        if not total or sum(bins)==total:
            items.append(_item("大幅波动",f"涨幅达到 9% 的有 {bins[-1]} 只，跌幅达到 9% 的有 {bins[0]} 只。",
                               bins[-1]-bins[0]))
    return _result(title or ("市场出现"+items[0]["label"] if items else "大盘数据不足"),stamp,items,rules,group)


def _session_minute(t,region):
    h = t.strftime("%H:%M")
    if region=="CN":
        return "09:30"<=h<="11:30" or "13:00"<=h<="15:00"
    if region=="HK":
        return "09:30"<=h<="12:00" or "13:00"<=h<="16:00"
    if region=="US":
        return "09:30"<=h<="16:00"
    return True


def _minute_events(bars,stamp,region,threshold):
    # Explicitly require all intervening minutes and positive traded volume.
    points = {}
    close = sessions.equity_close(region,stamp.date())
    for b in bars:
        t = _stamp(b.get("time"))
        if (not t or t.date()!=stamp.date() or t>stamp or (close and t>close)
                or not _session_minute(t,region)):
            continue
        if _positive(b.get("close")) and _positive(b.get("volume")):
            points[t] = b
    run,move,surge = [],None,None
    for t,b in sorted(points.items()):
        if run and t-run[-1][0]!=timedelta(minutes=1):
            run.clear()
        run.append((t,b))
        if len(run)>=6:
            start,prior = run[-6]
            pct = (b["close"]/prior["close"]-1)*100
            if abs(pct)>=threshold-1e-9 and (move is None or abs(pct)>abs(move[0])):
                move = (pct,start,t)
        # The close print can include an auction, unlike the reference minutes.
        if len(run)>=21 and t!=close:
            mean = sum(row["volume"] for _,row in run[-21:-1])/20
            multiple = b["volume"]/mean
            if multiple>=3 and (surge is None or multiple>surge[0]):
                surge = (multiple,t)
    events = []
    if move:
        pct,start,t = move
        label = "5 分钟急涨" if pct>0 else "5 分钟急跌"
        first, last = _clock(start,region), _clock(t,region)
        text = (f'{first} 至 {last}，价格从 {points[start]["close"]:,} 变为 '
                f'{points[t]["close"]:,}，{"上涨" if pct>0 else "下跌"} {abs(pct):.2f}%。')
        events.append(_item(label,text,pct,last))
    if surge:
        multiple,t = surge
        price_move = (points[t]["close"]/points[t-timedelta(minutes=1)]["close"]-1)*100
        price_text = f"价格较前一分钟变动 {price_move:+.2f}%" if price_move else "价格与前一分钟持平"
        events.append(_item("单分钟放量",f"成交量为此前连续 20 分钟均量的 {multiple:.2f} 倍，{price_text}。",
                            price_move,_clock(t,region)))
    return events


def _daily_volume(bars,stamp,region,reported):
    # Only volumes from one daily series are compared. Never combine adjusted
    # daily prices with the quote or compare an incomplete day to full sessions.
    close = sessions.equity_close(region,stamp.date())
    if not close or stamp<close:
        return
    today = stamp.date().isoformat()
    rows = {b["time"]:b.get("volume") for b in bars if isinstance(b.get("time"),str) and b["time"]<=today}
    dates = sorted(rows)[-6:]
    if len(dates)!=6 or dates[-1]!=today or not all(_positive(rows[k]) for k in dates):
        return
    if _num(reported) and rows[today]!=reported:
        # The current daily candle can still be cached from just before close.
        return
    ratio = rows[today]*5/sum(rows[k] for k in dates[:-1])
    if ratio>=1.5 or ratio<=.6:
        return _item("全日放量" if ratio>=1.5 else "全日缩量",
                     f"当日成交量是此前 5 个交易日均量的 {ratio:.2f} 倍。")


def stock_moves(q,minute_bars,daily_bars,benchmark=None):
    """Events are ranked by type. An intraday record is never a suggested cause."""
    group,symbol = q.get("market",""),q.get("symbol","")
    region = _REGION.get(symbol) if group=="INDEX" else group[:2]
    limit = .6 if group=="INDEX" else 10 if group.endswith("OPT") else 1.5
    rules = f"连续 5 分钟涨跌达 {limit:g}% 或分钟量达此前 20 分钟均量的 3 倍时提示。单分钟放量不计收盘那一分钟。"
    stamp = _stamp(q.get("asof"))
    price,prev = q.get("price"),q.get("prev")
    if not stamp or not _positive(price) or q.get("simulated"):
        return _result("缺少有效的公开报价",stamp,[],rules,region,q.get("epoch"))
    if group=="USFUT":
        region = "USFUT"
    items = _minute_events(minute_bars or [],stamp,region,limit)
    pct = q.get("pct")
    high,opening = q.get("high"),q.get("open")
    if _positive(high) and price<=high and (drawdown:=(1-price/high)*100)>=max(limit,2)-1e-9:
        items.append(_item("高位回落",f"最新价较日内最高价回落 {drawdown:.2f}%。",-1))
    if group in ("CN","HK","US","INDEX") and _positive(prev) and _positive(opening):
        gap = (opening/prev-1)*100
        if abs(gap)>=2-1e-9:
            items.append(_item("高开" if gap>0 else "低开",f"开盘价较昨收参考价变动 {gap:+.2f}%。",gap))
    daily = _daily_volume(daily_bars or [],stamp,region,q.get("volume"))
    if daily and group in ("CN","HK","US","INDEX"):
        items.append(daily)
    b = benchmark or {}
    other = b.get("symbol")
    if (group in ("CN","HK","US","INDEX") and other!=symbol and b.get("name")
            and _REGION.get(other,b.get("market"))==region and not b.get("simulated")
            and _num(pct) and _num(b.get("pct")) and _aligned(stamp,_stamp(b.get("asof")),region)):
        diff = pct-b["pct"]
        if abs(diff)>=1:
            verb = "高于" if diff>0 else "低于"
            items.append(_item("相对表现",f'涨跌幅 {pct:+.2f}%，{verb}{b["name"]} {abs(diff):.2f} 个百分点。',diff))
    if items:
        title = items[0]["label"]
        if items[0]["time"]:
            title = "盘中出现"+(" "+title if title.startswith("5") else title)
        elif title=="相对表现":
            title = "与基准涨跌幅相差至少 1 个百分点"
        if _num(pct):
            title += f"，当日涨跌幅 {pct:+.2f}%"
    elif _num(pct):
        title = f"当日涨跌幅 {pct:+.2f}%"
        text = ("现有数据未触发其他提示。" if minute_bars else "分时缺报，无法核验分钟异动。")
        items.append(_item("当日表现",f"最新价较前值变动 {pct:+.2f}%。"+text,pct))
    else:
        title = "暂无足够的同期数据"
    return _result(title,stamp,items,rules,region,q.get("epoch"))
