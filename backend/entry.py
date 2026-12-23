# -*- coding: utf-8 -*-
"""
入场体检 (Entry Check): 用户选定方向后, 综合已有分析结果判断
「现在进 / 再等等 / 方向可能有问题」。

六维打分(各 0-100, 表示对用户所选方向的支持度):
  趋势共振 25%  combined / SMC / 缠论 三方评分按方向对齐
  结构信号 20%  近端 CHoCH / BOS / 买卖点 / 背驰 的方向与质量
  位置盈亏 20%  现价在支撑-阻力区间的位置 + 量度盈亏比
  蓄势状态 15%  临界待发时只给触发价, 不鼓励提前摸底
  量能诱骗 10%  缝隙动能 net/power/trap, 识别开盘诱骗与变盘
  宏观基本面 10% 宏观评分 + 超买超卖情绪

不预测价格, 只做「当前信号是否支持这一笔交易」的条件评估, 并给出可执行的等待条件与风控方案。
"""
from __future__ import annotations
from typing import Dict, Any, List


def _num(v, default=0.0) -> float:
    try:
        return float(v) if v is not None else default
    except (TypeError, ValueError):
        return default


def _clamp(v: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return float(max(lo, min(hi, v)))


def _norm(v: float) -> float:
    return max(-1.0, min(1.0, v / 100.0))


def evaluate_entry(req: Dict[str, Any]) -> Dict:
    direction = req.get("direction") or "long"
    sign = 1 if direction == "long" else -1
    dir_cn = "做多" if sign == 1 else "做空"
    bull = "bull" if sign == 1 else "bear"

    smc = req.get("smc") or {}
    chan = req.get("chan") or {}
    combined = req.get("combined") or {}
    macro = req.get("macro") or {}
    rd = req.get("readiness") or {}
    gap = req.get("gap") or {}
    bars = req.get("bars") or []

    kl = smc.get("key_levels") or {}
    price = _num(req.get("price"), _num(kl.get("last_price"), _num(bars[-1].get("close") if bars else 0)))
    if price <= 0:
        return {"available": False, "reason": "缺少有效价格，请先完成一次分析"}

    coverage = {
        "smc": bool(smc), "chan": bool(chan), "combined": bool(combined),
        "readiness": bool(rd.get("available")), "gap": bool(gap.get("available")),
        "macro": bool(macro.get("available")),
    }

    dims: List[Dict] = []

    # ---- D1 趋势共振 ----
    cs, ss, hs = _num(combined.get("score")), _num(smc.get("score")), _num(chan.get("score"))
    if combined:
        align = 0.5 * _norm(cs * sign) + 0.3 * _norm(ss * sign) + 0.2 * _norm(hs * sign)
    else:
        align = 0.6 * _norm(ss * sign) + 0.4 * _norm(hs * sign)
    d1 = round(50 + 50 * align, 1)
    d1_note = ("三套体系共振支持" + dir_cn if align > 0.35 else
               "趋势信号与所选方向相反" if align < -0.35 else
               "趋势信号偏中性或互相矛盾")
    dims.append({"key": "trend", "label": "趋势共振", "score": d1, "weight": 25, "note": d1_note})

    # ---- D2 结构信号(近端 CHoCH / BOS / 买卖点 / 背驰) ----
    wts = {"CHoCH": 2.2, "BOS": 1.5, "买卖点": 1.2, "SWEEP": 1.0,
           "背驰": 1.6, "分型": 0.4, "中枢": 0.5, "流动性": 0.5, "FVG": 0.6, "OB": 0.6}
    raw = 0.0
    same_choch = False
    for src in (smc, chan):
        for s in (src.get("signals") or [])[-12:]:
            w = wts.get(s.get("kind"), 0.5)
            sd = s.get("direction")
            if sd == bull:
                raw += w
                if s.get("kind") == "CHoCH":
                    same_choch = True
            elif sd:
                raw -= w * 0.8
    d2 = _clamp(50 + 12 * raw)
    if same_choch:
        d2 = _clamp(d2 + 8)
    d2_note = ("近端结构信号同向，含性格转变确认" if same_choch else
               "近端结构信号偏向" + dir_cn if raw > 0.8 else
               "近端结构信号反向或缺乏确认" if raw < -0.8 else
               "结构信号不清晰")
    dims.append({"key": "structure", "label": "结构信号", "score": round(d2, 1), "weight": 20, "note": d2_note})

    # ---- D3 位置与盈亏比 ----
    sup, res = kl.get("nearest_support"), kl.get("nearest_resistance")
    if bars and (sup is None or res is None):
        hi20 = max(b.get("high", 0) for b in bars[-20:])
        lo20 = min(b.get("low", 0) or price for b in bars[-20:])
        if sup is None and lo20 > 0:
            sup = lo20
        if res is None and hi20 > 0:
            res = hi20
    rr = None
    if sup is not None and res is not None and float(res) > float(sup):
        sup, res = float(sup), float(res)
        pos = _clamp((price - sup) / (res - sup) * 100, 0, 100)
        d3 = 100 - pos if sign == 1 else pos
        upside = res - price if sign == 1 else price - sup
        downside = price - sup if sign == 1 else res - price
        rr = round(upside / downside, 2) if downside > 0 else None
        d3_note = (f"现价处于 {sup}~{res} 区间的 {pos:.0f}% 位置，"
                   f"到{'阻力' if sign == 1 else '支撑'}空间 {upside:.2f} / 反向风险 {downside:.2f}")
    else:
        d3, d3_note = 50.0, "关键支撑阻力缺失，位置无法评估"
    dims.append({"key": "location", "label": "位置盈亏", "score": round(d3, 1), "weight": 20, "note": d3_note})

    # ---- D4 蓄势状态 ----
    tu, td = rd.get("trigger_up"), rd.get("trigger_down")
    d4_note = "无蓄势数据"
    if rd.get("available"):
        st = rd.get("state")
        if st == "released":
            same = (sign == 1 and tu and price >= float(tu)) or (sign == -1 and td and price <= float(td))
            d4 = 88.0 if same else 28.0
            d4_note = "已放量走出箱体，方向确认" if same else "已突破方向与所选方向相反"
        elif st == "critical":
            trig = tu if sign == 1 else td
            if trig:
                trig = float(trig)
                gap_pct = (trig - price) / price * 100 if sign == 1 else (price - trig) / price * 100
                if gap_pct <= 0:
                    d4, d4_note = 90.0, "已越过触发价，可等回踩确认"
                elif gap_pct < 0.5:
                    d4, d4_note = 75.0, f"距触发价仅 {gap_pct:.2f}%，即将选择方向"
                elif gap_pct < 2:
                    d4, d4_note = 60.0, f"距触发价 {gap_pct:.2f}%，需等突破确认"
                else:
                    d4, d4_note = 35.0, f"距触发价尚有 {gap_pct:.2f}%，现在进属于抢跑"
            else:
                d4, d4_note = 55.0, "临界状态但缺触发价"
        elif st == "coiling":
            d4, d4_note = 55.0, "仍在压缩，尚未选择方向"
        else:
            d4, d4_note = 50.0, "未形成蓄势结构"
    else:
        d4 = 50.0
    dims.append({"key": "readiness", "label": "蓄势状态", "score": round(d4, 1), "weight": 15, "note": d4_note})

    # ---- D5 量能 / 诱骗 ----
    if gap.get("available"):
        latest = gap.get("latest") or {}
        net, power = _num(latest.get("net")), _num(latest.get("power"))
        trap = _num((gap.get("stats") or {}).get("trap"))
        if power > 20 and abs(net) < 2:
            d5 = 25.0
            d5_note = "盘后反复拉锯，典型开盘诱骗形态"
        else:
            agree = net * sign
            d5 = round(50 + 30 * max(-1.0, min(1.0, agree / 5)), 1)
            d5_note = "盘后动能同向延续" if agree > 1 else "盘后动能反向，警惕变盘" if agree < -1 else "盘后动能中性"
        if trap > 60:
            d5 = min(d5, 35.0)
            d5_note += f" · 诱骗指数 {trap:.0f} 偏高"
    else:
        d5, d5_note = 50.0, "未加载分钟级动能数据"
    dims.append({"key": "energy", "label": "量能诱骗", "score": round(d5, 1), "weight": 10, "note": d5_note})

    # ---- D6 宏观基本面 ----
    ms = _num(macro.get("score"))
    if macro.get("available"):
        d6 = round(50 + 50 * _norm(ms * sign), 1)
        st = (macro.get("sentiment") or {}).get("state")
        d6_note = "宏观基本面支持" + dir_cn if ms * sign > 20 else (
            "宏观与所选方向相反" if ms * sign < -20 else "宏观中性")
        if st == "overbought" and sign == 1:
            d6 = _clamp(d6 - 15)
            d6_note += " · 情绪超买"
        elif st == "oversold" and sign == -1:
            d6 = _clamp(d6 - 15)
            d6_note += " · 情绪超卖"
    else:
        d6, d6_note = 50.0, "未加载宏观数据"
    dims.append({"key": "macro", "label": "宏观基本面", "score": round(d6, 1), "weight": 10, "note": d6_note})

    # ---- 综合与硬性否决 ----
    total = round(sum(d["score"] * d["weight"] for d in dims) / 100, 1)
    veto = None
    if combined and smc and chan and cs * sign < -35 and ss * sign < -20 and hs * sign < -20:
        veto = "direction_wrong"
    elif rr is not None and rr < 0.8:
        veto = "wait"
    elif rd.get("available") and rd.get("state") == "critical" and d4 <= 35:
        veto = "wait"
    elif gap.get("available") and d5 <= 30:
        veto = "wait"
    elif macro.get("available") and ms * sign < -50:
        veto = "direction_wrong"

    if veto == "direction_wrong":
        verdict, verdict_cn = "direction_wrong", "× 方向可能有问题"
    elif veto == "wait":
        verdict, verdict_cn = "wait", "… 建议等待"
    elif total >= 72:
        verdict, verdict_cn = "go", "√ 当前适合入场"
    elif total >= 58:
        verdict, verdict_cn = "caution", "! 可轻仓，但需更严格止损"
    elif total >= 45:
        verdict, verdict_cn = "wait", "… 建议等待"
    else:
        verdict, verdict_cn = "direction_wrong", "× 方向可能有问题"

    reasons_for = [f"{d['label']}：{d['note']}" for d in dims if d["score"] >= 60]
    reasons_against = [f"{d['label']}：{d['note']}" for d in dims if d["score"] <= 45]

    # ---- 可执行的等待条件 ----
    waits: List[str] = []
    if d3 < 55 and sup is not None and res is not None:
        target = sup if sign == 1 else res
        waits.append(f"等价格回踩{'支撑' if sign == 1 else '阻力'} {target:.2f} 附近（当前盈亏比 {rr}）")
    if rd.get("available") and rd.get("state") in ("critical", "coiling"):
        trig = tu if sign == 1 else td
        if trig:
            waits.append(f"等{'上破' if sign == 1 else '下破'} {float(trig):.2f} 并站稳 1 根 K 线")
    if d5 <= 30:
        waits.append("盘后拉锯 / 诱骗明显，等开盘 30 分钟方向确认")
    if d1 < 40:
        waits.append("趋势与所选方向不符，等 CHoCH 或背驰确认后再考虑")
    if macro.get("available") and d6 < 40:
        waits.append("宏观或市场情绪不利，等数据 / 价格消化")
    if not waits:
        waits = ["当前无明显等待条件，按计划执行并严格止损"]

    # ---- 风控方案 ----
    atr_pct = _num(rd.get("atr_pct"), 1.0)
    atr = price * (atr_pct if atr_pct > 0 else 1.0) / 100
    if verdict in ("go", "caution"):
        entry_lo, entry_hi = price - 0.15 * atr, price + 0.15 * atr
    elif rd.get("available") and rd.get("state") == "critical" and (tu if sign == 1 else td):
        entry_lo = entry_hi = float(tu if sign == 1 else td)
    else:
        entry_lo = entry_hi = float(sup if sign == 1 and sup is not None else (res if res is not None else price))
    entry = (entry_lo + entry_hi) / 2
    stop = rd.get("stop_up") if sign == 1 else rd.get("stop_down")
    if not stop:
        stop = (float(sup) - 0.3 * atr) if sign == 1 and sup is not None else (
            float(res) + 0.3 * atr) if res is not None else price - sign * atr
    stop = float(stop)
    # 止损必须在入场价反向一侧, 且至少留 max(1.2ATR, 1.2%) 呼吸空间
    # (旧版 1.1ATR 在低波动品种上常落在 0.8% 附近, 被日内噪声扫损后行情又按原方向走;
    #  配合台账的「1R 保本 + 1.2ATR 追踪」出场, 用更宽止损换更高胜率与幅度), 最大不超过 4.5%
    stop_floor = max(1.2 * atr, entry * 0.012)
    if sign == 1:
        stop = min(stop, entry - stop_floor)
        if (entry - stop) / entry > 0.045:
            stop = entry * 0.955
    else:
        stop = max(stop, entry + stop_floor)
        if (stop - entry) / entry > 0.045:
            stop = entry * 1.045
    # 第一目标给足 2.5ATR 空间(配合追踪止盈让利润奔跑), 但不被遥远前高/前低绑架
    if sign == 1:
        t1 = min(float(res), entry + 2.5 * atr) if res is not None else entry + 2.5 * atr
        t1 = max(t1, entry + 2.0 * atr)  # 目标不低于 2ATR, 避免空间被近阻力压缩
    else:
        t1 = max(float(sup), entry - 2.5 * atr) if sup is not None else entry - 2.5 * atr
        t1 = min(t1, entry - 2.0 * atr)

    # ---- 期权持仓墙: 目标方向上的行权价密集区是最可能被「钉住」的磁吸位 ----
    opt = req.get("options") or req.get("opt") or {}
    opt_info: Dict[str, Any] = {}
    walls_hit: List[Dict] = []
    if opt.get("available"):
        target_side = "call" if sign == 1 else "put"
        walls_hit = [w for w in (opt.get("walls") or [])
                     if w.get("side") == target_side
                     and (float(w.get("strike", 0)) - entry) * sign > 0.8 * atr]
        if walls_hit:
            nearest = min(walls_hit, key=lambda w: abs(float(w["strike"]) - entry))
            # 只有明显近于技术目标时才替换, 避免把很远的大额持仓当目标
            if abs(float(nearest["strike"]) - entry) < abs(t1 - entry) * 0.95:
                t1 = float(nearest["strike"])
        dte = opt.get("days_to_expiry")
        opt_info = {
            "available": True, "days_to_expiry": dte, "expiry": opt.get("expiry"),
            "iv_near": opt.get("iv_near"), "vrp": opt.get("vrp"),
            "wall": (walls_hit[0] if walls_hit else (opt.get("walls") or [None])[0]),
            "target_from_wall": bool(walls_hit and abs(t1 - float(walls_hit[0]["strike"])) < 1e-6),
        }
        if dte is not None and dte <= 7:
            opt_info["warning"] = (f"期权 {dte} 天后到期，标的易被钉在持仓密集行权价附近，"
                                   "到期后波动可能放大")
            waits.append(f"注意 {dte} 天后期权到期，到期前后标的可能被钉住或突然释放")

    t2 = _num(rd.get("target_up") if sign == 1 else rd.get("target_down"), t1)
    # 目标2 必须比目标1 更远(放大 t1 后防止倒挂)
    if sign == 1:
        t2 = max(t2, entry + 3.5 * atr)
    else:
        t2 = min(t2, entry - 3.5 * atr)
    rr_plan = round((t1 - entry) / (entry - stop), 2) if sign == 1 and entry > stop else (
        round((entry - t1) / (stop - entry), 2) if stop > entry else None)

    risk = {"go": "低", "caution": "中", "wait": "中高", "direction_wrong": "高"}[verdict]
    fill = sum(coverage.values())
    confidence = "高" if fill >= 5 else ("中" if fill >= 3 else "低")
    summary = (
        f"你选择{dir_cn}。综合入场质量 {total} 分，结论：{verdict_cn}。"
        f"趋势 {dims[0]['score']} / 结构 {dims[1]['score']} / 位置 {dims[2]['score']} / "
        f"蓄势 {dims[3]['score']} / 动能 {dims[4]['score']} / 宏观 {dims[5]['score']}。"
        + ("主要顾虑：" + "；".join(reasons_against[:2]) if reasons_against else "各维度未见明显冲突。")
    )

    return {
        "available": True, "direction": direction, "direction_cn": dir_cn,
        "verdict": verdict, "verdict_cn": verdict_cn, "score": total,
        "confidence": confidence, "risk": risk,
        "dims": dims,
        "reasons_for": reasons_for, "reasons_against": reasons_against,
        "wait_for": waits,
        "plan": {
            "entry_zone": f"{entry_lo:.2f} ~ {entry_hi:.2f}",
            "entry": round(entry, 2), "stop": round(stop, 2),
            "target1": round(t1, 2), "target2": round(t2, 2),
            "rr": rr_plan,
            "target_basis": ("期权持仓墙" if opt_info.get("target_from_wall") else "技术关键位"),
        },
        "option": opt_info,
        "summary": summary,
        "coverage": coverage,
        "disclaimer": "基于当前已有信号的条件评估，不是价格预测。入场务必自行确认并严格止损。",
    }
