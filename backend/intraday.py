# -*- coding: utf-8 -*-
"""
今日走势复盘 (Intraday Review)

目标: 回答"今天这段涨跌是怎么来的" —— 把当前交易日(前一自然日20:55夜盘 + 今日日盘)
的分钟线切成若干变化时段, 对每个时段给出方向/幅度/量价仓特征, 并归因到:
  1) 消息面(品种快讯, 按时间吻合度匹配)
  2) 宏观数据/事件(今日财经日历高影响事件)
  3) 外盘带动(外盘定价品种, 外盘方向一致时)
  4) 技术性突破(突破昨收/日内新高/新低/整数关口)
  5) 资金推动(放量/增仓但无明确消息)
  6) 正常波动/盘整

归因原则: 基于"时间关联 + 方向吻合 + 多证据交叉"的推断, 不做因果确证, 每条结论都附带
可核对的证据(快讯原文/外盘涨跌/突破价位/量仓倍数)与置信度, 明确告知是推断而非定论。

数据源全部复用现有模块: data.get_bars(分钟线), macro._fetch_news_pool/_variety_keywords
(品种快讯), akshare.macro_info_ws(财经日历), external.analyze_external(外盘),
burst.compute_series(量价仓突变)。
"""
from __future__ import annotations

import re
from datetime import date as _date, datetime as _dt, timedelta as _td
from typing import Dict, List, Optional, Tuple

from . import data, macro, external, burst

try:
    import akshare as ak
except Exception:  # pragma: no cover
    ak = None


# ---------- 时间工具 ----------
def _parse_dt(t: str) -> Optional[_dt]:
    """解析快讯/日历时间为 datetime, 兼容 +08:00 后缀。失败返回 None。"""
    t = str(t or "").strip()
    if not t:
        return None
    core = t[:19]
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S", "%m-%d %H:%M:%S"):
        try:
            d = _dt.strptime(core, fmt)
            if fmt.startswith("%m"):  # 补全年份
                d = d.replace(year=_date.today().year)
            return d
        except Exception:
            pass
    try:
        return _dt.fromisoformat(t)
    except Exception:
        return None


def _hm(dt: Optional[_dt]) -> str:
    return dt.strftime("%H:%M") if dt else ""


# ---------- 交易日窗口 ----------
def _trade_window(bars: List[Dict], today: _date) -> Tuple[int, int, List[Dict]]:
    """定位某个交易日在 bars 中的区间: 前一自然日20:55夜盘 + 当日日盘。
    返回 (start_idx, end_idx, window_bars)。"""
    if not bars:
        return 0, 0, []
    yest = (today - _td(days=1)).isoformat()
    tdy = today.isoformat()
    start, end = None, None
    for i, b in enumerate(bars):
        ts = str(b.get("time", ""))
        d, hm = ts[:10], ts[11:16]
        in_night = d == yest and hm >= "20:55"
        # 当日 20:55 之后开始的夜盘归属下一交易日, 不计入当日走势
        in_day = d == tdy and hm < "20:55"
        if in_night or in_day:
            if start is None:
                start = i
            end = i
    if start is None or end is None:
        return 0, 0, []
    return start, end, bars[start:end + 1]


def latest_trade_day(bars: List[Dict], today: Optional[_date] = None, max_back: int = 7):
    """找最近一个完整/进行中的交易日: 今天是周末、节假日或尚未开盘时回退到上一交易日。
    周末凌晨的"周五夜盘"归属下周一交易日, 不能误当成周六当天的走势;
    只有当天出现日盘K线, 或当天是工作日且在凌晨夜盘时段(00:00-03:00 前一晚夜盘延续)才算当天。
    返回 (trade_day, start, end, window_bars, is_fallback)。"""
    today = today or _date.today()
    now = _dt.now()
    for back in range(0, max_back + 1):
        d = today - _td(days=back)
        if d.weekday() >= 5:  # 周六/周日: A股期货无日盘, 直接跳过
            continue
        st, en, win = _trade_window(bars, d)
        if len(win) < 6:
            continue
        day_iso = d.isoformat()
        has_day = any(str(b.get("time", ""))[:10] == day_iso for b in win)
        has_prev_night = any(str(b.get("time", ""))[:10] == (d - _td(days=1)).isoformat() for b in win)
        in_early_night = (d == today and now.hour < 3 and has_prev_night)
        if has_day or in_early_night:
            return d, st, en, win, (d != today)
    return today, 0, 0, [], False


# ---------- ZigZag 时段切分 ----------
def _avg_bar_range_pct(bars: List[Dict]) -> float:
    vals = []
    for b in bars:
        c = float(b.get("close", 0)) or 1
        vals.append((float(b.get("high", 0)) - float(b.get("low", 0))) / c * 100)
    vals = [v for v in vals if v > 0]
    return sum(vals) / len(vals) if vals else 0.35


def _swing_segments(bars: List[Dict], rev_pct: float) -> List[Dict]:
    """把分钟线切成方向交替的变化段。反转阈值 rev_pct(%)。"""
    n = len(bars)
    if n < 2:
        return []
    closes = [float(b.get("close", 0)) for b in bars]
    segs: List[Dict] = []

    def _gap_minutes2(a: str, b: str) -> float:
        da, db = _parse_dt(a), _parse_dt(b)
        if not da or not db:
            return 0
        return (db - da).total_seconds() / 60

    def close_seg(s: int, e: int, direction: str):
        if e <= s:
            return
        # 段起点价用前一根收盘(更贴近实际转折价); 首段或跨休市重开用当根开盘(避免把跳空算进段内)
        cross_gap = s > 0 and _gap_minutes2(str(bars[s - 1].get("time", "")), str(bars[s].get("time", ""))) > 45
        so = (closes[s - 1] if (s > 0 and not cross_gap) else float(bars[s].get("open", closes[s]))) or closes[s]
        ec = closes[e]
        pct = (ec - so) / so * 100 if so else 0
        hi = max(float(bars[i].get("high", 0)) for i in range(s, e + 1))
        lo = min(float(bars[i].get("low", 0)) for i in range(s, e + 1))
        segs.append({
            "s": s, "e": e,
            "start_time": str(bars[s].get("time", ""))[11:16],
            "end_time": str(bars[e].get("time", ""))[11:16],
            "start_full": str(bars[s].get("time", "")),
            "end_full": str(bars[e].get("time", "")),
            "start_price": round(so, 4), "end_price": round(ec, 4),
            "high": round(hi, 4), "low": round(lo, 4),
            "pct": round(pct, 2), "bars": e - s + 1,
            "direction": direction,
        })

    # 初始方向由前两根决定
    direction = 1 if closes[1] >= closes[0] else -1
    seg_start = 0
    if direction == 1:
        hi_i, hi_p = 1, closes[1]
        lo_i, lo_p = 0, closes[0]
    else:
        lo_i, lo_p = 1, closes[1]
        hi_i, hi_p = 0, closes[0]

    def _gap_minutes(a: str, b: str) -> float:
        """相邻两根K线的时间间隔(分钟), 用于识别休市空档(夜盘结束/隔夜跳空)。"""
        da, db = _parse_dt(a), _parse_dt(b)
        if not da or not db:
            return 0
        return (db - da).total_seconds() / 60

    for i in range(2, n):
        c = closes[i]
        # 休市空档(>45分钟): 强制在上一根闭合当前段, 从本根重开, 避免跨隔夜跳空算作一段连续走势
        if _gap_minutes(str(bars[i - 1].get("time", "")), str(bars[i].get("time", ""))) > 45:
            if i - 1 > seg_start:
                d = "up" if closes[i - 1] >= closes[seg_start] else "down"
                close_seg(seg_start, i - 1, d)
            seg_start = i
            direction = 1 if (i + 1 < n and closes[i + 1] >= c) else -1
            if direction == 1:
                hi_i, hi_p = i, c
                lo_i, lo_p = i, c
            else:
                lo_i, lo_p = i, c
                hi_i, hi_p = i, c
            continue
        if direction == 1:
            if c >= hi_p:
                hi_p, hi_i = c, i
            if hi_i > seg_start and (hi_p - c) / hi_p * 100 >= rev_pct:
                close_seg(seg_start, hi_i, "up")
                seg_start = hi_i
                direction = -1
                lo_i, lo_p = i, c
        else:
            if c <= lo_p:
                lo_p, lo_i = c, i
            if lo_i > seg_start and (c - lo_p) / lo_p * 100 >= rev_pct:
                close_seg(seg_start, lo_i, "down")
                seg_start = lo_i
                direction = 1
                hi_i, hi_p = i, c

    # 收尾未闭合段
    if seg_start <= n - 2:
        d = "up" if closes[-1] >= closes[seg_start] else "down"
        close_seg(seg_start, n - 1, d)
    return segs


# ---------- 消息面: 今日相关快讯 ----------
def _today_news(symbol: str, name: str, win_start: _dt, win_end: _dt, limit: int = 40) -> List[Dict]:
    try:
        kws = macro._variety_keywords(symbol, name)
        pool = macro._fetch_news_pool()
    except Exception:
        return []
    out = []
    for ev in pool or []:
        dt = _parse_dt(ev.get("time", ""))
        if not dt or dt < win_start - _td(minutes=10) or dt > win_end + _td(minutes=5):
            continue
        text = str(ev.get("title", "")) + " " + str(ev.get("content", ""))
        hits = []
        for k in kws:
            if not k:
                continue
            if k.isascii() and k.isalpha():
                if re.search(r"\b" + re.escape(k) + r"\b", text, re.IGNORECASE):
                    hits.append(k)
            elif k in text:
                hits.append(k)
        if not hits:
            continue
        title = re.sub(r"^【[^】]*】", "", str(ev.get("title", ""))).strip()
        out.append({
            "time": _hm(dt), "dt": dt,
            "title": title[:40], "source": ev.get("source", ""),
            "hits": hits[:3],
        })
    out.sort(key=lambda x: x["dt"])
    # 去重(近似标题)并限量
    seen, uniq = set(), []
    for x in out:
        k = x["title"][:20]
        if k in seen:
            continue
        seen.add(k)
        uniq.append(x)
        if len(uniq) >= limit:
            break
    return uniq


# ---------- 宏观日历: 今日高影响事件 ----------
def _today_calendar(win_start: _dt, win_end: _dt, ref_day: Optional[_date] = None) -> List[Dict]:
    if ak is None:
        return []
    try:
        df = ak.macro_info_ws(date=(ref_day or _date.today()).strftime("%Y%m%d"))
    except Exception:
        return []
    if df is None or df.empty:
        return []
    out = []
    for _, r in df.iterrows():
        try:
            imp = int(float(r.get("重要性", 0) or 0))
        except Exception:
            imp = 0
        if imp < 4:
            continue
        dt = _parse_dt(str(r.get("时间", "")))
        if not dt or dt < win_start - _td(minutes=10) or dt > win_end + _td(minutes=5):
            continue
        out.append({
            "time": _hm(dt), "dt": dt,
            "event": str(r.get("事件", ""))[:40],
            "region": str(r.get("地区", "")), "importance": imp,
        })
    out.sort(key=lambda x: x["dt"])
    return out


# ---------- 外盘背景 ----------
def _external_bg(symbol: str, name: str) -> Dict:
    try:
        ext = external.analyze_external(symbol, name)
    except Exception:
        return {"available": False}
    if not ext.get("available"):
        return {"available": False, "reason": ext.get("reason", "")}
    p = ext.get("primary") or {}
    return {
        "available": True,
        "label": p.get("name", "外盘"),
        "direction": ext.get("direction"), "direction_cn": ext.get("direction_cn"),
        "turn": ext.get("turn", ""), "score": ext.get("score", 0),
        "chg_1d": p.get("chg_1d"), "chg_5d": p.get("chg_5d"),
        "summary": ext.get("summary", ""),
    }


# ---------- 量价仓证据 ----------
def _flow_of(series: List[Dict], s: int, e: int) -> Dict:
    seg = series[s:e + 1] if series else []
    if not seg:
        return {}
    vol_r = max((x.get("vol_ratio") or 0) for x in seg)
    oi_r = max((x.get("oi_ratio") or 0) for x in seg)
    rng_r = max((x.get("range_ratio") or 0) for x in seg)
    burst_ct = sum(1 for x in seg if x.get("burst"))
    return {"vol_ratio": round(vol_r, 2), "oi_ratio": round(oi_r, 2),
            "range_ratio": round(rng_r, 2), "burst_bars": burst_ct}


def _intraday_bar_of(ts: str) -> str:
    hm = str(ts)[11:16]
    try:
        h = int(hm[:2])
    except Exception:
        return "day"
    return "night" if (h >= 20 or h < 3) else "day"


def _tech_evidence(seg: Dict, bars: List[Dict], prev_close: Optional[float],
                   prev_high: Optional[float], prev_low: Optional[float]) -> List[str]:
    """技术位证据: 段内是否突破昨收/日内前高前低/整数关口。"""
    out = []
    lo, hi = seg["low"], seg["high"]
    if prev_close:
        if seg["direction"] == "up" and seg["start_price"] <= prev_close < hi:
            out.append(f"上破昨收 {prev_close:g}")
        elif seg["direction"] == "down" and seg["start_price"] >= prev_close > lo:
            out.append(f"跌破昨收 {prev_close:g}")
    # 整数关口
    for lvl in _round_levels(seg["start_price"], seg["end_price"]):
        if seg["direction"] == "up" and seg["start_price"] <= lvl <= hi:
            out.append(f"上破整数关口 {lvl:g}")
        elif seg["direction"] == "down" and seg["start_price"] >= lvl >= lo:
            out.append(f"跌破整数关口 {lvl:g}")
    return out[:2]


def _round_levels(p1: float, p2: float) -> List[float]:
    lo, hi = min(p1, p2), max(p1, p2)
    if hi <= 0:
        return []
    span = max(hi - lo, hi * 0.005)
    step = 10 ** int(len(str(int(hi))) - 2) if hi >= 100 else (10 ** max(0, len(str(int(hi))) - 2))
    # 取覆盖 [lo,hi] 的整数关口(整百/整千视价格量级)
    cands = []
    k = int(lo // step) - 1
    while k * step <= hi + step:
        v = k * step
        if v > 0:
            cands.append(v)
        k += 1
        if len(cands) > 20:
            break
    return cands


# ---------- 归因 ----------
def _attribute(seg: Dict, bars: List[Dict], win_start: _dt, win_end: _dt,
               news: List[Dict], cal: List[Dict], ext: Dict, series: List[Dict],
               prev_close, prev_high, prev_low) -> Dict:
    s_dt = _parse_dt(seg["start_full"])
    e_dt = _parse_dt(seg["end_full"])
    up = seg["direction"] == "up"
    dir_cn = "上涨" if up else "下跌"

    # 时间窗(段起止前后各3分钟)
    lo = (s_dt - _td(minutes=3)) if s_dt else win_start
    hi = (e_dt + _td(minutes=3)) if e_dt else win_end
    seg_news = [n for n in news if lo <= n["dt"] <= hi]
    seg_cal = [c for c in cal if lo <= c["dt"] <= hi]
    flow = _flow_of(series, seg["s"], seg["e"])
    tech = _tech_evidence(seg, bars, prev_close, prev_high, prev_low)
    is_night = _intraday_bar_of(seg["start_full"]) == "night"

    evidence: List[Dict] = []
    for n in seg_news[:3]:
        evidence.append({"type": "news", "time": n["time"], "text": n["title"]})
    for c in seg_cal[:2]:
        evidence.append({"type": "macro", "time": c["time"], "text": f"[{c['region']}] {c['event']}"})
    if ext.get("available"):
        # 拐点优先: 转强视为偏多, 转弱视为偏空
        ext_dir = ext.get("direction")
        if ext.get("turn") == "转强":
            ext_dir = "bull"
        elif ext.get("turn") == "转弱":
            ext_dir = "bear"
        aligned = ((up and ext_dir == "bull") or (not up and ext_dir == "bear"))
        ev_txt = f"{ext['label']}{ext.get('direction_cn')}"
        if ext.get("chg_1d") is not None:
            ev_txt += f"（当日 {ext['chg_1d']:+.2f}%）"
        if ext.get("turn"):
            ev_txt += f"·{ext['turn']}"
        evidence.append({"type": "external", "text": ev_txt, "aligned": aligned})
    if tech:
        for t in tech:
            evidence.append({"type": "tech", "text": t})
    if flow.get("vol_ratio", 0) >= 1.6:
        evidence.append({"type": "flow", "text": f"量能放大至 {flow['vol_ratio']} 倍"})
    if flow.get("oi_ratio", 0) >= 1.6:
        evidence.append({"type": "flow", "text": f"持仓变化 {flow['oi_ratio']} 倍"})

    # 主因判定(优先级: 消息面 > 宏观事件 > 外盘 > 技术 > 资金 > 波动)
    cause, cause_type, conf, reason = "", "", "低", ""
    ext_aligned = any((e.get("type") == "external" and e.get("aligned")) for e in evidence)
    if seg_news:
        cause, cause_type, conf = "消息面", "news", "较高"
        titles = "、".join(f"「{n['title']}」" for n in seg_news[:2])
        reason = f"同期出现相关快讯 {titles}，发布时间与这段{dir_cn}高度吻合"
        if ext_aligned:
            reason += "，且外盘方向一致，进一步共振"
        reason += "。"
    elif seg_cal:
        cause, cause_type, conf = "宏观数据/事件", "macro", "中"
        ev0 = seg_cal[0]
        reason = f"这段{dir_cn}与高影响事件「{ev0['event']}」（{ev0['region']} {ev0['time']}）时间吻合，可能受宏观情绪扰动。"
    elif ext.get("available") and ext_aligned and (is_night or ext.get("turn") or (ext.get("score") or 0) >= 20):
        cause, cause_type, conf = "外盘带动", "external", "中"
        reason = f"这是外盘定价品种，{ext['label']}{ext.get('direction_cn')}"
        if ext.get("chg_1d") is not None:
            reason += f"（当日 {ext['chg_1d']:+.2f}%）"
        reason += f"，内盘这段{dir_cn}与外盘方向一致，夜盘/开盘阶段尤易跟随外盘。"
    elif tech:
        cause, cause_type, conf = "技术性突破", "tech", "中"
        reason = f"价格{'、'.join(tech)}，触发突破跟进或止损离场，推动这段{dir_cn}。"
    elif flow.get("vol_ratio", 0) >= 1.6 or flow.get("burst_bars", 0) >= 1:
        cause, cause_type, conf = "资金推动", "flow", "中"
        bits = []
        if flow.get("vol_ratio", 0) >= 1.6:
            bits.append(f"量能放大至 {flow['vol_ratio']} 倍")
        if flow.get("oi_ratio", 0) >= 1.6:
            bits.append(f"持仓变化 {flow['oi_ratio']} 倍")
        reason = f"未见明确消息，但{'、'.join(bits) if bits else '量价偏离常态'}，显示资金集中进出推动这段{dir_cn}。"
    else:
        cause, cause_type, conf = "正常波动/盘整", "none", "低"
        reason = f"这段{dir_cn}幅度有限，同期无显著消息或异动量仓，属日内正常波动。"

    return {
        "cause": cause, "cause_type": cause_type, "confidence": conf,
        "reason": reason, "evidence": evidence,
        "flow": flow, "session": "夜盘" if is_night else "日盘",
    }


def intraday_vwap(win: List[Dict]) -> Dict:
    """分时均价（白线=价格 / 黄线=当日成交量加权均价），并识别尾盘缩量拉抬。

    对应「涨了3%但十股七亏」里的白线黄线：黄线=当日所有买家的平均成本，
    白线在黄线上=当日买家平均赚，在下面=平均亏。
    尾盘 30 分钟若价格明显上抬而量能远低于平时、黄色均价几乎不动，
    标记为「缩量拉抬·收盘价需打问号」——只描述量价背离，不判定主力骗线、不产生信号。
    分钟线含夜盘时一并计入（与日内复盘窗口一致），并明确标注。
    """
    na = {"available": False, "note": "分钟线不足，暂无法计算分时均价"}
    if not win or len(win) < 8:
        return na
    vols = [float(b.get("volume") or 0) for b in win]
    tot = sum(vols)
    if tot <= 0:
        return na
    tp = [((float(b["high"]) + float(b["low"]) + float(b["close"])) / 3.0) for b in win]
    cum_v, cum_tv = 0.0, 0.0
    rv = []
    for p, v in zip(tp, vols):
        cum_v += v
        cum_tv += p * v
        rv.append(cum_tv / cum_v if cum_v > 0 else p)
    vwap = rv[-1]
    last = float(win[-1]["close"])
    hi = max(float(b["high"]) for b in win)
    lo = min(float(b["low"]) for b in win)
    n = len(win)
    start_dt = _parse_dt(win[0]["time"])
    end_dt = _parse_dt(win[-1]["time"])
    # 开盘首 30 分钟 / 尾盘 30 分钟（按分钟线时间切）
    first30_n = tail30_n = 0
    if start_dt and end_dt:
        for i, b in enumerate(win):
            dt = _parse_dt(b["time"])
            if dt is None:
                continue
            if (dt - start_dt).total_seconds() <= 1800:
                first30_n = i + 1
            if (end_dt - dt).total_seconds() <= 1800:
                tail30_n = max(tail30_n, n - i)   # 从末尾往回数的根数(取首次满足条件的那根)
    first30_n = min(n, max(1, first30_n or min(6, n)))
    tail30_n = min(n - 1, max(1, tail30_n or min(6, n - 1)))
    open_vol = sum(vols[:first30_n])
    tail_vol = sum(vols[-tail30_n:])
    tail_start = float(win[n - tail30_n - 1]["close"]) if n > tail30_n else float(win[0].get("open", win[0]["close"]))
    vwap_before_tail = rv[n - tail30_n - 1] if n > tail30_n else rv[0]
    vwap_after_open30 = rv[first30_n - 1]
    non_tail = vols[:n - tail30_n]
    rest_avg = sum(non_tail) / len(non_tail) if non_tail else 0.0
    tail_avg = tail_vol / tail30_n
    tail_ratio = (tail_avg / rest_avg) if rest_avg > 0 else 0.0
    tail_move = (last / tail_start - 1.0) * 100.0 if tail_start else 0.0
    vwap_shift = (vwap / vwap_before_tail - 1.0) * 100.0 if vwap_before_tail else 0.0
    vs_vwap = (last / vwap - 1.0) * 100.0 if vwap else 0.0
    above_ratio = sum(1 for c, v in zip([float(b["close"]) for b in win], rv) if c >= v) / n * 100.0
    open30_vol_pct = open_vol / tot * 100.0
    tail_vol_pct = tail_vol / tot * 100.0
    open30_vwap_gap = (vwap_after_open30 / vwap - 1.0) * 100.0 if vwap else 0.0
    crossed_up = last >= vwap and float(win[n - tail30_n - 1]["close"]) < vwap_before_tail if n > tail30_n else False
    # 量价背离分级: 尾盘明显上抬 + 量能明显低于平时 + 均价几乎没动
    if tail_move >= 0.30 and tail_ratio <= 0.60 and abs(vwap_shift) <= 0.10 and (crossed_up or last >= vwap):
        level, verdict = "suspicious", "尾盘缩量拉抬 · 收盘价需打问号"
    elif tail_move >= 0.20 and tail_ratio <= 0.80 and abs(vwap_shift) <= 0.15:
        level, verdict = "thin", "尾盘上抬量能偏轻"
    else:
        level, verdict = "normal", "尾盘量价无明显背离"
    note = (
        f"白线=现价 {last:g}，黄线=当日成交量加权均价 {vwap:.2f}（今日买家的平均成本），"
        f"现价{'高于' if vs_vwap >= 0 else '低于'}均价 {abs(vs_vwap):.2f}%，"
        f"全天 {above_ratio:.0f}% 的时间在均价上方；开盘首30分钟成交占 {open30_vol_pct:.0f}%，"
        f"此后黄线仅移动 {open30_vwap_gap:+.2f}%。尾盘30分钟价格 {tail_move:+.2f}%、"
        f"成交占全天 {tail_vol_pct:.1f}%（约为平时同时段 {tail_ratio:.2f} 倍），黄线移动 {vwap_shift:+.2f}%。"
        "仅描述当日量价背离与收盘价代表性，不判定主力意图、不产生买卖信号；含夜盘时一并计入，"
        "且只算今天，不记得前几日的高位套牢盘。"
    )
    return {
        "available": True, "level": level, "verdict": verdict,
        "last": round(last, 4), "vwap": round(vwap, 2), "high": round(hi, 4), "low": round(lo, 4),
        "vs_vwap_pct": round(vs_vwap, 2), "above_ratio": round(above_ratio, 1),
        "open30_vol_pct": round(open30_vol_pct, 1), "open30_vwap_gap": round(open30_vwap_gap, 2),
        "tail_start": round(tail_start, 4), "tail_move_pct": round(tail_move, 2),
        "tail_vol_pct": round(tail_vol_pct, 1), "tail_vol_ratio": round(tail_ratio, 2),
        "vwap_shift_pct": round(vwap_shift, 2), "crossed_up": bool(crossed_up),
        "note": note,
    }


def analyze_intraday(symbol: str, name: str = "") -> Dict:
    """今日走势复盘主入口。今天没有足够分钟线(周末/未开盘)时回退到最近交易日并标明日期。"""
    today = _date.today()
    bars = data.get_bars(symbol, "5", 600)
    trade_day, start, end, win, is_fallback = latest_trade_day(bars, today)
    if len(win) < 6:
        return {"available": False, "reason": "近期暂无足够分钟线数据（可能尚未开盘或停牌）",
                "symbol": symbol, "name": name}

    # 交易窗口起止时间(夜盘归属下一交易日)
    yest = (trade_day - _td(days=1)).isoformat()
    tdy = trade_day.isoformat()
    night = [b for b in win if str(b["time"])[:10] == yest and str(b["time"])[11:13] >= "20"]
    day = [b for b in win if str(b["time"])[:10] == tdy]
    win_start = _parse_dt(win[0]["time"]) or _dt.combine(trade_day, _dt.min.time())
    win_end = _parse_dt(win[-1]["time"]) or _dt.now()

    # 昨收: 日线里早于该交易日的最后一根
    prev_close = prev_high = prev_low = None
    try:
        dbars = data.get_bars(symbol, "daily", 10)
        prior = [b for b in dbars if str(b.get("time", ""))[:10] < tdy]
        if prior:
            prev_close = float(prior[-1]["close"])
            prev_high = float(prior[-1]["high"])
            prev_low = float(prior[-1]["low"])
    except Exception:
        pass

    # 各证据源(快讯/日历/外盘/量价仓)
    news = _today_news(symbol, name, win_start, win_end)
    cal = _today_calendar(win_start, win_end, trade_day)
    ext = _external_bg(symbol, name)
    series = burst.compute_series(win)

    # ZigZag 分段
    atr_pct = _avg_bar_range_pct(win)
    rev = max(0.22, atr_pct * 1.5)
    segs = _swing_segments(win, rev)
    if not segs:
        # 数据太少无法切段: 给一个整体段
        so = float(win[0].get("open", win[0]["close"]))
        ec = float(win[-1]["close"])
        segs = [{
            "s": 0, "e": len(win) - 1,
            "start_time": str(win[0]["time"])[11:16], "end_time": str(win[-1]["time"])[11:16],
            "start_full": str(win[0]["time"]), "end_full": str(win[-1]["time"]),
            "start_price": round(so, 4), "end_price": round(ec, 4),
            "high": round(max(float(b["high"]) for b in win), 4),
            "low": round(min(float(b["low"]) for b in win), 4),
            "pct": round((ec - so) / so * 100 if so else 0, 2),
            "bars": len(win), "direction": "up" if ec >= so else "down",
        }]

    out_segs = []
    for seg in segs:
        attr = _attribute(seg, win, win_start, win_end, news, cal, ext, series,
                          prev_close, prev_high, prev_low)
        out_segs.append({
            "start": seg["start_time"], "end": seg["end_time"],
            "session": attr["session"],
            "direction": seg["direction"],
            "pct": seg["pct"],
            "start_price": seg["start_price"], "end_price": seg["end_price"],
            "high": seg["high"], "low": seg["low"], "bars": seg["bars"],
            "cause": attr["cause"], "cause_type": attr["cause_type"],
            "confidence": attr["confidence"], "reason": attr["reason"],
            "evidence": attr["evidence"], "flow": attr["flow"],
        })

    # 概览
    op = float(win[0].get("open", win[0]["close"]))
    last = float(win[-1]["close"])
    hi = max(float(b["high"]) for b in win)
    lo = min(float(b["low"]) for b in win)
    base = prev_close or op
    chg_pct = (last - base) / base * 100 if base else 0
    night_pct = None
    day_pct = None
    if night:
        n_op = float(night[0].get("open", night[0]["close"]))
        n_cl = float(night[-1]["close"])
        night_pct = round((n_cl - n_op) / n_op * 100, 2) if n_op else None
    if day:
        d_op = float(day[0].get("open", day[0]["close"]))
        d_cl = float(day[-1]["close"])
        day_pct = round((d_cl - d_op) / d_op * 100, 2) if d_op else None

    # 主导归因统计
    from collections import Counter
    cause_count = Counter(s["cause"] for s in out_segs)
    dominant = cause_count.most_common(1)[0][0] if cause_count else "—"

    day_word = "今日" if not is_fallback else f"{trade_day.month}月{trade_day.day}日（上一交易日）"
    narrative = (
        f"{name or symbol}{day_word}{'震荡上行' if chg_pct > 0.5 else '震荡下行' if chg_pct < -0.5 else '窄幅震荡'}，"
        f"现价 {last:g}，较昨收 {chg_pct:+.2f}%"
    )
    if night_pct is not None:
        narrative += f"；夜盘 {night_pct:+.2f}%"
    if day_pct is not None:
        narrative += f"，日盘 {day_pct:+.2f}%"
    narrative += f"。全天 {len(out_segs)} 段明显变化，主导因素为「{dominant}」。"

    return {
        "available": True,
        "symbol": symbol, "name": name,
        "trade_date": tdy,
        "is_fallback": is_fallback,
        "as_of": _hm(win_end),
        "bars_used": len(win),
        "params": {"rev_pct": round(rev, 2), "bar_range_pct": round(atr_pct, 2)},
        "overview": {
            "open": round(op, 4), "last": round(last, 4),
            "high": round(hi, 4), "low": round(lo, 4),
            "prev_close": round(prev_close, 4) if prev_close else None,
            "change_pct": round(chg_pct, 2),
            "night_pct": night_pct, "day_pct": day_pct,
            "narrative": narrative,
        },
        "segments": out_segs,
        "vwap": intraday_vwap(win),
        "external": ext,
        "news": [{"time": n["time"], "title": n["title"], "source": n["source"]} for n in news[:8]],
        "calendar": [{"time": c["time"], "event": c["event"], "region": c["region"]} for c in cal[:6]],
        "cause_summary": dict(cause_count),
        "dominant": dominant,
        "note": "归因基于「时间吻合 + 方向一致 + 多证据交叉」推断，非因果确证；快讯/日历为同时段线索，外盘为当日背景，技术位与量仓为盘面佐证。仅供参考，不构成交易依据。",
    }
