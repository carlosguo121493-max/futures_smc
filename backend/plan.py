# -*- coding: utf-8 -*-
"""
明日规划评估 (Plan Evaluator)

用户先给出明天的操作意图: 品种 + 方向(做多/做空) + 计划交易的时段(30分钟槽)。
本模块把已有分析口径合成一份可执行评估, 回答三件事:
  1. 这个方向与当前日线趋势、当前位置是否匹配(顺势 / 位置空间 / 波动);
  2. 选定的时段对该方向是顺风还是逆风(复用 session 的时段规律与趋势趋同数据);
  3. 给出参考的触发、止损、目标与放弃条件, 以及需要警惕的风险点。

结论只是把历史统计与当前结构摆在一起, 不是买卖指令; 仓位与执行仍由用户自己决定。
"""
from __future__ import annotations

import re
from datetime import date as _date
from typing import Dict, List, Optional

from . import data, session

# 方向匹配 / 位置 / 波动 的权重(合计 100)
W_TREND = 30
W_SESSION = 30
W_POSITION = 20
W_VOLATILITY = 20


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _continuous_of(symbol: str) -> str:
    """把具体合约(如 CU2702)映射回品种主力连续代码(如 CU0)。"""
    sym = (symbol or "").strip().upper()
    if not sym:
        return sym
    try:
        from . import macro
        vs = macro.data.list_varieties()
    except Exception:
        vs = []
    if any(str(v.get("symbol", "")).upper() == sym for v in vs):
        return sym
    base = re.sub(r"\d+$", "", sym)
    if not base:
        return sym
    for v in vs:
        vsym = str(v.get("symbol", "")).upper()
        if re.sub(r"\d+$", "", vsym) == base:
            return vsym
    return sym


def _date_gap(a: str, b: str) -> int:
    try:
        return abs((_date.fromisoformat(a) - _date.fromisoformat(b)).days)
    except Exception:
        return 999


def _daily_stats(symbol: str) -> Optional[Dict]:
    """日线结构指标: 均线、ATR、20/60日位置、量能、近5/20日涨跌。"""
    try:
        bars = data.get_bars(symbol, "daily", 260)
    except Exception:
        bars = []
    bars = [b for b in bars if float(b.get("close", 0) or 0) > 0]
    if len(bars) < 30:
        return None
    closes = [float(b["close"]) for b in bars]
    highs = [float(b.get("high", b["close"]) or b["close"]) for b in bars]
    lows = [float(b.get("low", b["close"]) or b["close"]) for b in bars]
    vols = [float(b.get("volume", 0) or 0) for b in bars]

    c = closes[-1]
    ma5 = sum(closes[-5:]) / 5
    ma10 = sum(closes[-10:]) / 10
    ma20 = sum(closes[-20:]) / 20
    # 当前趋势口径与 session.analyze_trend_sync 一致(MA5/MA10)
    if c > ma5 and ma5 >= ma10:
        tdir = "up"
    elif c < ma5 and ma5 <= ma10:
        tdir = "down"
    else:
        tdir = "range"
    pct5 = (c / closes[-6] - 1) * 100 if closes[-6] else 0.0
    pct20 = (c / closes[-21] - 1) * 100 if len(closes) >= 21 and closes[-21] else 0.0
    ma20_slope = 0.0
    if len(closes) >= 31 and closes[-31]:
        ma20_prev = sum(closes[-30:-10]) / 20
        ma20_slope = (ma20 / ma20_prev - 1) * 100 if ma20_prev else 0.0

    # ATR14
    trs = []
    for i in range(max(1, len(bars) - 14), len(bars)):
        h, l, pc = highs[i], lows[i], closes[i - 1]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    atr = sum(trs) / len(trs) if trs else (highs[-1] - lows[-1])
    atr_pct = atr / c * 100 if c else 0.0

    def _pos(n: int) -> float:
        seg_h = max(highs[-n:])
        seg_l = min(lows[-n:])
        return round((c - seg_l) / (seg_h - seg_l) * 100, 1) if seg_h > seg_l else 50.0

    h20, l20 = max(highs[-20:]), min(lows[-20:])
    h60, l60 = max(highs[-60:]), min(lows[-60:])
    v5 = sum(vols[-5:]) / 5 if any(vols[-5:]) else 0.0
    v20 = sum(vols[-20:]) / 20 if any(vols[-20:]) else 0.0

    return {
        "date": str(bars[-1].get("time", ""))[:10],
        "rows": len(bars),
        "price": round(c, 4),
        "ma5": round(ma5, 4), "ma10": round(ma10, 4), "ma20": round(ma20, 4),
        "ma20_slope": round(ma20_slope, 2),
        "trend": tdir,
        "trend_label": {"up": "上涨", "down": "下跌", "range": "震荡"}[tdir],
        "basis": f"收盘{'＞' if c > ma5 else '≤'}MA5、MA5{'≥' if ma5 >= ma10 else '＜'}MA10，近5日{pct5:+.2f}%",
        "pct5": round(pct5, 2), "pct20": round(pct20, 2),
        "atr": round(atr, 4), "atr_pct": round(atr_pct, 2),
        "pos20": _pos(20), "pos60": _pos(60),
        "high20": round(h20, 4), "low20": round(l20, 4),
        "high60": round(h60, 4), "low60": round(l60, 4),
        "high5": round(max(highs[-5:]), 4), "low5": round(min(lows[-5:]), 4),
        "vol_ratio": round(v5 / v20, 2) if v20 > 0 else None,
        "dist_high20_pct": round((c / h20 - 1) * 100, 2) if h20 else None,
        "dist_low20_pct": round((c / l20 - 1) * 100, 2) if l20 else None,
        "space_up_pct": round((h20 / c - 1) * 100, 2) if (h20 and c) else None,
        "space_down_pct": round((1 - l20 / c) * 100, 2) if (l20 and c) else None,
    }


def _score_trend(st: Dict, direction: str) -> Dict:
    """趋势匹配分: 方向与日线 MA5/MA10 趋势一致 + 趋势斜率。"""
    sign = 1 if direction == "long" else -1
    tdir = st["trend"]
    same = (tdir == "up" and sign > 0) or (tdir == "down" and sign < 0)
    opposite = (tdir == "up" and sign < 0) or (tdir == "down" and sign > 0)
    if same:
        base, tag = 24.0, "同向"
    elif opposite:
        base, tag = 4.0, "逆势"
    else:
        base, tag = 13.0, "震荡中性"
    slope = st.get("ma20_slope") or 0.0
    slope_ok = (slope > 0 and sign > 0) or (slope < 0 and sign < 0)
    bonus = 0.0
    if slope_ok:
        bonus = _clamp(abs(slope) * 3, 0, 6)
    score = round(_clamp(base + bonus, 0, W_TREND), 1)
    dir_cn = "做多" if direction == "long" else "做空"
    if same:
        text = f"日线趋势{st['trend_label']}（{st['basis']}），与{dir_cn}同向；MA20 斜率 {slope:+.2f}%"
        if slope_ok:
            text += "，中期方向也在配合。"
        else:
            text += "，但中期斜率走平，注意趋势只是一段反弹/回抽。"
    elif opposite:
        text = f"日线趋势为{st['trend_label']}（{st['basis']}），{dir_cn}属于逆势操作，要求更严格的确认与更小的仓位。"
    else:
        text = f"日线处于震荡（{st['basis']}），无趋势保护，{dir_cn}更依赖区间边界与止损纪律。"
    return {"key": "trend", "label": "趋势匹配", "score": score, "max": W_TREND,
            "tag": tag, "text": text}


def _score_position(st: Dict, direction: str) -> Dict:
    """位置空间分: 做多低位有利/高位追多风险, 做空相反; 同时提示前方空间。"""
    sign = 1 if direction == "long" else -1
    pos20 = st.get("pos20", 50.0)
    # 有利端: 做多希望位置低, 做空希望位置高
    favor = (100 - pos20) if sign > 0 else pos20
    score = round(_clamp(2 + favor / 100 * 18, 0, W_POSITION), 1)
    if sign > 0:
        up = st.get("space_up_pct")
        if pos20 >= 80:
            tag, t = "追高", f"近20日区间位置 {pos20}%（偏顶部），上方仅剩 {up}% 空间到20日高点，追多空间有限"
        elif pos20 <= 35:
            tag, t = "低位", f"近20日区间位置 {pos20}%（偏底部），上方距20日高点还有 {up}% 空间，做多位置占优"
        else:
            tag, t = "中位", f"近20日区间位置 {pos20}%，距20日高点 {up}%（上方）、距20日低点 {st.get('space_down_pct')}%（下方）"
    else:
        dn = st.get("space_down_pct")
        if pos20 <= 20:
            tag, t = "追低", f"近20日区间位置 {pos20}%（偏底部），下方仅剩 {dn}% 空间到20日低点，追空空间有限"
        elif pos20 >= 65:
            tag, t = "高位", f"近20日区间位置 {pos20}%（偏顶部），下方距20日低点还有 {dn}% 空间，做空位置占优"
        else:
            tag, t = "中位", f"近20日区间位置 {pos20}%，距20日低点 {dn}%（下方）、距20日高点 {st.get('space_up_pct')}%（上方）"
    return {"key": "position", "label": "位置空间", "score": score, "max": W_POSITION,
            "tag": tag, "text": t}


def _score_volatility(st: Dict, direction: str) -> Dict:
    """波动与执行分: ATR% 适中最好, 过小没空间, 过大风险高; 量能配合加分。"""
    atr_pct = st.get("atr_pct") or 0.0
    if 1.0 <= atr_pct <= 4.5:
        s = 17.0
        tag = "适中"
        t = f"ATR14 {atr_pct:.2f}%，日内波动适中，止损与目标都好安放"
    elif atr_pct < 1.0:
        s = round(_clamp(6 + atr_pct * 6, 4, 14), 1)
        tag = "偏小"
        t = f"ATR14 仅 {atr_pct:.2f}%，波动偏小，短线空间有限，容易被手续费与滑点吃掉"
    elif atr_pct <= 6.0:
        s = 12.0
        tag = "偏大"
        t = f"ATR14 {atr_pct:.2f}%，波动偏大，需缩小仓位并放宽止损"
    else:
        s = 6.0
        tag = "剧烈"
        t = f"ATR14 高达 {atr_pct:.2f}%，波动剧烈，跳空与滑点风险大，轻仓或观望"
    vr = st.get("vol_ratio")
    if vr is not None:
        if vr >= 1.15:
            s += 3.0
            t += f"；近5日量能为20日均量的 {vr} 倍，资金参与度提升"
        elif vr < 0.75:
            s -= 3.0
            t += f"；近5日量能仅20日均量的 {vr} 倍，量能萎缩"
    return {"key": "volatility", "label": "波动与执行", "score": round(_clamp(s, 0, W_VOLATILITY), 1),
            "max": W_VOLATILITY, "tag": tag, "text": t + "。"}


def _score_slots(sess: Dict, direction: str, chosen: List[str]) -> Dict:
    """所选时段对计划方向的适配度: 复用时序规律(异变率/盘整率)与趋势趋同(上涨日/下跌日同向率)。"""
    sign = 1 if direction == "long" else -1
    s_slots = {s["key"]: s for s in (sess.get("slots") or [])}
    t_slots = {s["key"]: s for s in ((sess.get("trend_sync") or {}).get("slots") or [])}
    evals: List[Dict] = []
    for key in chosen:
        ss = s_slots.get(key) or {}
        ts = t_slots.get(key) or {}
        label = ss.get("label") or session.SLOT_LABEL.get(key, key)
        active_rate = ss.get("active_rate")
        burst_freq = ss.get("burst_freq")
        calm_freq = ss.get("calm_freq")
        # 方向顺势率: 做多看上涨日该时段同向比例, 做空看下跌日
        dir_rate = ts.get("up_rate") if sign > 0 else ts.get("down_rate")
        dir_n = ts.get("up_days") if sign > 0 else ts.get("down_days")
        base = 50.0
        reasons: List[str] = []
        tag, tag_cn = "neutral", "中性"
        overall_rate = ts.get("agree_rate")
        overall_n = ts.get("sample")
        used_rate, used_n, fallback = dir_rate, (dir_n or 0), ""
        if used_rate is None or used_n < 3:
            if overall_rate is not None and (overall_n or 0) >= 3:
                used_rate, used_n = overall_rate, overall_n
                fallback = f"该方向样本仅 {dir_n or 0} 天，参考全部趋势日（{overall_n}天）"
            else:
                used_rate, used_n = None, 0
        if used_rate is not None and used_n >= 3:
            if used_rate >= 65:
                base += 28 if not fallback else 14
                tag, tag_cn = "tailwind", "顺风"
                reasons.append(f"{fallback or ('%s日里该时段同向占 %s%%（%d天样本）' % ('上涨' if sign > 0 else '下跌', used_rate, used_n))}，方向跟随度 {used_rate}%，顺着计划方向更容易推进")
            elif used_rate <= 35:
                base -= 26 if not fallback else 13
                tag, tag_cn = "headwind", "逆风"
                reasons.append(f"{fallback or ('%s日里该时段同向仅 %s%%（%d天样本）' % ('上涨' if sign > 0 else '下跌', used_rate, used_n))}，方向跟随度仅 {used_rate}%，该时段常反向回抽，追单易被打")
            else:
                reasons.append(f"{fallback + '，' if fallback else ''}该时段方向跟随度 {used_rate}%（{used_n}天），没有明显倾向")
                if fallback:
                    tag, tag_cn = "na", "样本少·参考"
        else:
            reasons.append("该时段历史样本不足，无法判断方向趋同")
            tag, tag_cn = "na", "样本少"
        # 异变率 / 盘整率
        if active_rate is not None:
            if active_rate >= 40:
                base += 8
                reasons.append(f"异变出现率 {active_rate}%（{int(burst_freq or 0)}% 的K线达突变强度），是容易出波动的窗口")
            elif calm_freq is not None and calm_freq >= 60:
                base -= 12
                if tag == "neutral":
                    tag, tag_cn = "quiet", "盘整为主"
                reasons.append(f"盘整占比 {calm_freq}%、异变出现率仅 {active_rate}%，多为窄幅整理，突破/追单容易假动作")
            elif active_rate <= 20:
                base -= 6
                reasons.append(f"异变出现率 {active_rate}%，波动偏低，需要耐心等价位")
        if key == "23:00":
            base -= 6
            reasons.append("夜盘深夜时段流动性下降、跳空风险上升，尽量轻仓或不做")
        score = round(_clamp(base, 0, 100), 1)
        evals.append({
            "key": key, "label": label, "session": ss.get("session") or ts.get("session") or "",
            "active_rate": active_rate, "burst_freq": burst_freq, "calm_freq": calm_freq,
            "dir_rate": dir_rate, "dir_days": dir_n, "role": ts.get("role"),
            "tag": tag, "tag_cn": tag_cn, "score": score, "text": "；".join(reasons) + "。",
        })
    if not evals:
        return {"key": "session", "label": "时段适配", "score": 15.0, "max": W_SESSION,
                "tag": "未选时段", "text": "尚未选择交易时段。", "slots": [], "avg": None}
    # 取所选时段的平均分映射到 30 分制
    avg = sum(e["score"] for e in evals) / len(evals)
    score = round(avg / 100 * W_SESSION, 1)
    best = max(evals, key=lambda e: e["score"])
    worst = min(evals, key=lambda e: e["score"])
    if len(evals) == 1:
        tag, text = best["tag_cn"], f"{best['label']}（{best['key']}）{best['tag_cn']}，适配度 {best['score']}。"
    else:
        tag = "混合"
        text = (f"所选 {len(evals)} 个时段平均适配度 {round(avg)}：最好 {best['label']}({best['key']}) {best['tag_cn']}，"
                f"最弱 {worst['label']}({worst['key']}) {worst['tag_cn']}。建议把主要执行放在顺风时段。")
    return {"key": "session", "label": "时段适配", "score": score, "max": W_SESSION,
            "tag": tag, "text": text, "slots": evals, "avg": round(avg, 1)}


def _make_plan(st: Dict, direction: str, slots: List[Dict]) -> Dict:
    """参考执行方案: 触发区 / 止损 / 目标 / 盈亏比 / 放弃条件。"""
    sign = 1 if direction == "long" else -1
    price = float(st["price"])
    atr = float(st["atr"] or 0) or price * 0.01
    pos20 = st.get("pos20", 50.0)

    # 入场: 位置偏高做多 / 偏低做空时建议等回踩(反抽), 否则可在开盘确认后按现价附近
    if sign > 0:
        chase = pos20 >= 78
        entry = round(min(price, st["ma5"]) if chase else price, 4)
        entry_txt = (f"等回踩 {entry}（MA5 附近）企稳再接，不追高" if chase
                     else f"{entry} 附近分批；开盘先看是否反向跳空，站稳再动")
    else:
        chase = pos20 <= 22
        entry = round(max(price, st["ma5"]) if chase else price, 4)
        entry_txt = (f"等反抽 {entry}（MA5 附近）受阻再空，不追低" if chase
                     else f"{entry} 附近分批；开盘先看是否反向跳空，站不稳再动")

    # 止损: 结构位(近5日低/高) 与 1.5ATR 取较近者, 且不超过 3%
    lows5, highs5 = st.get("low5") or st["low20"], st.get("high5") or st["high20"]
    if sign > 0:
        stop_struct = lows5 * 0.998
        stop_atr = entry - 1.5 * atr
        stop = round(min(stop_struct, stop_atr), 4)
        if (entry - stop) / entry > 0.035:
            stop = round(entry * 0.965, 4)
    else:
        stop_struct = highs5 * 1.002
        stop_atr = entry + 1.5 * atr
        stop = round(max(stop_struct, stop_atr), 4)
        if (stop - entry) / entry > 0.035:
            stop = round(entry * 1.035, 4)

    # 目标: 2.2ATR 与 20日极值中较保守者(至少 1.4ATR)
    if sign > 0:
        t_atr = entry + 2.2 * atr
        t_struct = st["high20"] if st["high20"] > entry + 0.8 * atr else t_atr
        target = round(min(t_atr, t_struct) if t_struct > entry else t_atr, 4)
        target_txt = f"第一目标 {target}（20日高点 {st['high20']} 附近/2.2ATR），到位先减仓，余仓看趋势延续"
    else:
        t_atr = entry - 2.2 * atr
        t_struct = st["low20"] if st["low20"] < entry - 0.8 * atr else t_atr
        target = round(max(t_atr, t_struct) if t_struct < entry else t_atr, 4)
        target_txt = f"第一目标 {target}（20日低点 {st['low20']} 附近/2.2ATR），到位先减仓，余仓看趋势延续"
    risk = abs(entry - stop)
    reward = abs(target - entry)
    rr = round(reward / risk, 2) if risk > 0 else None
    slot_txt = "、".join(f"{s['label']}({s['key']})" for s in slots[:3]) or "所选时段"
    trigger = f"计划在 {slot_txt} 执行：{entry_txt}。"
    invalid = (f"触及止损 {stop} 无条件离场；开盘反向跳空超过 0.8% 当日放弃；"
               f"未到所选时段不提前进场。")
    return {
        "entry": entry, "stop": stop, "target": target, "rr": rr,
        "entry_text": entry_txt, "stop_text": f"止损 {stop}（{'近5日低点下方/1.5ATR' if sign > 0 else '近5日高点上方/1.5ATR'}，约 {abs(entry - stop) / entry * 100:.2f}%）",
        "target_text": target_txt, "trigger": trigger, "invalid": invalid,
    }


def _slot_end(key: str) -> str:
    """30分钟槽的结束时刻(用于展示入场时间窗)。"""
    try:
        h, m = int(key[:2]), int(key[3:5])
        m2 = m + 30
        h2 = (h + m2 // 60) % 24
        m2 %= 60
        return f"{h2:02d}:{m2:02d}"
    except Exception:
        return ""


def _current_poc(symbol: str, cont: str, sess: Dict, price: float, direction: str) -> Optional[Dict]:
    """当前 POC(近48根5分钟成交量密集价): 优先所选合约自身分钟线, 回退品种连续。"""
    if not price:
        return None
    lookback = getattr(session, "POC_LOOKBACK", 48)
    candidates = [symbol] if (symbol or "").upper() == (cont or "").upper() else [symbol, cont]
    poc_raw: Optional[float] = None
    asof, src = "", symbol
    for sym in candidates:
        if not sym:
            continue
        try:
            bars = data.get_bars(sym, "5", max(120, lookback + 12))
        except Exception:
            bars = []
        bars = [b for b in (bars or []) if float(b.get("close", 0) or 0) > 0]
        if len(bars) >= 20:
            p = session._poc_of(bars[-lookback:])
            if p:
                poc_raw, asof, src = float(p), str(bars[-1].get("time", ""))[:16], sym
                break
    if poc_raw is None:
        pc = (sess or {}).get("prob_current") or {}
        if pc.get("poc"):
            poc_raw, asof, src = float(pc["poc"]), pc.get("asof") or "", cont
    if poc_raw is None:
        return None
    poc = round(poc_raw, 2)
    dist = round((price / poc - 1) * 100, 2) if poc else None
    above = (dist or 0) >= 0
    if direction == "long":
        if above:
            role = "支撑参考"
            text = (f"现价 {price} 在 POC {poc} 上方 +{dist}%，回踩 POC 附近是低吸观察位；"
                    "跌破且收不回则多单转弱。")
        else:
            role = "压力参考"
            text = (f"现价 {price} 在 POC {poc} 下方 {dist}%，POC 是上方第一压力，"
                    "放量站上才利于多单延续。")
    else:
        if above:
            role = "下方目标"
            text = (f"现价 {price} 在 POC {poc} 上方 +{dist}%，做空可把 POC 当第一回补目标/下方支撑，"
                    "跌破后空间打开；现价越高越不宜追空。")
        else:
            role = "上方压力"
            text = (f"现价 {price} 在 POC {poc} 下方 {dist}%，POC 是上方压力，"
                    "反抽到 POC 附近受阻是较理想的空点。")
    return {
        "poc": poc, "price": round(price, 4), "dist_pct": dist,
        "position": "above" if above else "below", "role": role, "text": text,
        "asof": asof, "lookback": lookback, "symbol": src,
    }


def _entry_timing(slot_evals: List[Dict], plan: Dict, direction: str, poc: Optional[Dict]) -> Optional[Dict]:
    """入场时机: 从所选时段里挑出最适配的窗口, 结合方向与 POC 给出执行时点建议。"""
    if not slot_evals:
        return None
    best = max(slot_evals, key=lambda e: e.get("score") or 0)
    worst = min(slot_evals, key=lambda e: e.get("score") or 0)
    end = _slot_end(best.get("key", ""))
    window = f"{best.get('key', '')}–{end}" if end else best.get("key", "")
    dir_cn = "做多" if direction == "long" else "做空"
    tag = best.get("tag")
    if tag == "tailwind":
        how = (f"该时段历史上顺着{dir_cn}方向推进的比例较高，时段开始后等价格进入入场区"
               "并出现确认K线再执行，不追第一根急拉急杀")
    elif tag == "headwind":
        how = (f"该时段历史方向跟随率仅 {best.get('dir_rate')}%，常反向回抽，"
               "尽量等回踩/反抽确认，或改用更顺的时段")
    elif tag == "quiet":
        how = "该时段以窄幅整理为主，等放量突破/确认K线后再动手，避免被假动作扫损"
    else:
        how = "按计划入场区挂条件单，价格到位并出现确认K线再执行"
    when = f"{window}（{best.get('label') or ''}）"
    text = f"首选 {when}：适配度 {best.get('score')} 分（{best.get('tag_cn') or '中性'}）。{how}。"
    if len(slot_evals) > 1 and worst.get("key") != best.get("key"):
        text += (f" 最弱为 {worst.get('key')} {worst.get('label') or ''}"
                 f"（{worst.get('tag_cn') or '中性'}，{worst.get('score')} 分），尽量把主要仓位放在首选时段。")
    if poc:
        dist = poc.get("dist_pct") or 0
        if direction == "long":
            if dist >= 0:
                text += f" 现价在 POC {poc['poc']} 上方 +{dist}%，回踩 POC 附近是低吸观察位，也是多单防守参考。"
            else:
                text += f" 现价在 POC {poc['poc']} 下方 {dist}%，POC 是上方第一压力，站上再顺势更稳。"
        else:
            if dist >= 0:
                text += f" 现价在 POC {poc['poc']} 上方 +{dist}%，做空可把 POC 当第一回补目标，跌破后空间打开。"
            else:
                text += f" 现价在 POC {poc['poc']} 下方 {dist}%，POC 是上方压力，反抽受阻是较理想的空点。"
    entry = plan.get("entry")
    if entry is not None:
        text += f" 入场区参考 {entry} 附近，未到价不提前进场。"
    return {
        "key": best.get("key"), "label": best.get("label") or "",
        "window": window, "when": f"{window} {best.get('label') or ''}".strip(),
        "score": best.get("score"), "tag": tag, "tag_cn": best.get("tag_cn") or "",
        "text": text,
    }


def evaluate_plan(symbol: str, name: str = "", direction: str = "long",
                  slots: Optional[List[str]] = None) -> Dict:
    direction = (direction or "long").lower()
    if direction in ("up", "buy", "多"):
        direction = "long"
    elif direction in ("down", "sell", "空"):
        direction = "short"
    if direction not in ("long", "short"):
        return {"available": False, "reason": "方向参数需为 long / short"}
    dir_cn = "做多" if direction == "long" else "做空"
    chosen = [s.strip() for s in (slots or []) if s and s.strip() in session.SLOT_LABEL]
    if not chosen:
        return {"available": False, "reason": "请至少选择一个交易时段"}

    # 名称兜底(具体合约也映射回品种名)
    cont = _continuous_of(symbol)
    if not name:
        try:
            from . import macro
            for v in macro.data.list_varieties():
                if str(v.get("symbol", "")).upper() in (symbol.upper(), cont.upper()):
                    name = v.get("name", "")
                    break
        except Exception:
            name = ""

    # 合约口径: 默认用所选合约自身日线(价格/ATR 对应所选合约);
    # 若所选合约历史不足或数据较旧(已到期等), 回退到品种连续口径并注明。
    analysis_symbol = symbol
    mode = "contract" if cont != symbol.upper() else "continuous"
    st = _daily_stats(symbol)
    st_cont = _daily_stats(cont) if cont != symbol.upper() else st
    fallback_note = ""
    if cont != symbol.upper():
        ok_contract = bool(st and st.get("rows", 0) >= 60 and st_cont
                           and _date_gap(st["date"], st_cont["date"]) <= 5)
        if not ok_contract and st_cont:
            st = st_cont
            analysis_symbol = cont
            mode = "continuous_fallback"
            fallback_note = (f"所选合约 {symbol} 日线样本不足或数据较旧，结构评估改用 {cont} 连续口径；"
                             "实际成交请对照所选合约价格与流动性。")
        elif ok_contract:
            mode = "contract"
    if not st:
        return {"available": False, "reason": "该品种日线数据不足，无法评估"}

    # 时段数据: 复用日缓存的 session.analyze_session(分钟线用品种连续最全)
    sess: Dict = {}
    try:
        from . import session as _sess
        sess = _sess.analyze_session(cont, name)
    except Exception:
        sess = {"available": False}

    d_trend = _score_trend(st, direction)
    d_pos = _score_position(st, direction)
    d_vol = _score_volatility(st, direction)
    if sess.get("available"):
        d_slot = _score_slots(sess, direction, chosen)
    else:
        avg = None
        d_slot = {"key": "session", "label": "时段适配", "score": 15.0, "max": W_SESSION,
                  "tag": "数据不足", "text": "该品种分钟线不足，时段规律无法参与评估，本项按中性计分。",
                  "slots": [{"key": k, "label": session.SLOT_LABEL.get(k, k), "tag": "na", "tag_cn": "无数据",
                             "score": 50.0, "text": "无分钟数据。"} for k in chosen], "avg": None}

    total = round(d_trend["score"] + d_slot["score"] + d_pos["score"] + d_vol["score"], 1)
    if total >= 75:
        verdict, verdict_cn = "go", "适合按计划执行"
    elif total >= 60:
        verdict, verdict_cn = "caution", "可执行，但需等确认"
    elif total >= 45:
        verdict, verdict_cn = "watch", "谨慎，只建议轻仓或观察"
    else:
        verdict, verdict_cn = "avoid", "不建议按当前条件执行"

    plan = _make_plan(st, direction, d_slot.get("slots") or [])
    poc = _current_poc(analysis_symbol, cont, sess, st["price"], direction)
    timing = _entry_timing(d_slot.get("slots") or [], plan, direction, poc)
    plan["poc"] = poc["poc"] if poc else None
    plan["timing"] = timing["when"] if timing else ""

    # 风险提示
    risks: List[str] = []
    if d_trend["tag"] == "逆势":
        risks.append(f"方向与日线趋势相反（{dir_cn} vs 趋势{st['trend_label']}），逆势单必须等明确反转信号并严格止损。")
    if d_trend["tag"] == "震荡中性":
        risks.append("日线在震荡区，方向没有趋势保护，假突破概率高，只做边界附近、不追中间。")
    for s in (d_slot.get("slots") or []):
        if s["tag"] == "headwind":
            risks.append(f"{s['label']}({s['key']}) 在该方向下属逆风时段，方向同向率仅 {s['dir_rate']}%，尽量换时段或轻仓。")
        if s["tag"] == "quiet":
            risks.append(f"{s['label']}({s['key']}) 以盘整为主（盘整占比 {s['calm_freq']}%），追单容易被假动作扫损。")
        if s["tag"] == "na":
            risks.append(f"{s['label']}({s['key']}) 历史样本不足，时段规律未经验证，仅作参考。")
    if d_pos["tag"] in ("追高", "追低"):
        risks.append(f"当前处于20日区间{'高位' if d_pos['tag'] == '追高' else '低位'}，追{'多' if direction == 'long' else '空'}容易被反抽，优先等回踩/反抽。")
    if d_vol["tag"] in ("剧烈", "偏小"):
        risks.append(f"当前波动{d_vol['tag']}（ATR14 {st['atr_pct']}%），注意调整仓位与止损距离。")
    if plan.get("rr") is not None and plan["rr"] < 1.2:
        risks.append(f"参考盈亏比仅 {plan['rr']}，赔率不划算，可等更好的入场点或缩小目标预期。")

    summary = (f"{name or symbol} {dir_cn}：综合 {total} 分，{verdict_cn}。"
               f"趋势{d_trend['tag']}（{st['trend_label']}）、时段{d_slot['tag']}、"
               f"位置{d_pos['tag']}（20日位置 {st['pos20']}%）、波动{d_vol['tag']}（ATR14 {st['atr_pct']}%）。")

    note = (f"评估基于 {st['date']} 收盘日线（{analysis_symbol}）+ 近{sess.get('days', 7) if sess.get('available') else '—'}个交易日5分钟时段统计（{cont}），"
            "为历史规律与当前位置的对照，不构成交易指令；时段规律样本有限，请结合盘面确认。")
    if fallback_note:
        note = fallback_note + " " + note
    return {
        "available": True,
        "symbol": symbol, "name": name, "direction": direction, "direction_cn": dir_cn,
        "contract_symbol": symbol, "analysis_symbol": analysis_symbol,
        "contract_mode": mode, "contract_fallback_note": fallback_note,
        "slots": chosen,
        "date": st["date"], "price": st["price"],
        "trend": {"dir": st["trend"], "label": st["trend_label"], "basis": st["basis"]},
        "quote": {
            "price": st["price"], "ma5": st["ma5"], "ma10": st["ma10"], "ma20": st["ma20"],
            "atr_pct": st["atr_pct"], "pos20": st["pos20"], "pos60": st["pos60"],
            "ret5": st["pct5"], "ret20": st["pct20"],
            "high20": st["high20"], "low20": st["low20"], "vol_ratio": st["vol_ratio"],
        },
        "score": total, "verdict": verdict, "verdict_cn": verdict_cn, "summary": summary,
        "dims": [d_trend, d_slot, d_pos, d_vol],
        "slot_eval": d_slot.get("slots") or [],
        "plan": plan, "poc": poc, "timing": timing,
        "risks": risks, "risk_limit": len(risks) >= 3,
        "note": note,
    }
