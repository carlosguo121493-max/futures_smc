# -*- coding: utf-8 -*-
"""
蓄势度 (Breakout Readiness): 描述品种「还没走、但快要走出幅度」的临界状态。

与既有扫描体系正交: clarity / continuity / forecast_1w 挑的是「已经在走的趋势」,
本模块挑的是「波动压缩待发、需要紧跟观察」的品种。

四维度加权 (0-100):
  压缩分 30%  20日箱体宽度在近250日的分位(越低越压缩) + 压缩持续天数
  集中分 25%  筹码峰集中度(峰区量占比 + 现价贴近POC) × 峰型系数(单峰/宽峰/双峰)
  试探分 25%  边界刺探次数(倒U型: 1~2次最优, ≥4次降级) + 收回确认
  能量分 20%  量比回升 + 增仓 + 波动率离底微抬(静态压缩不足以说明「即将」)

不预判方向, 只给双向触发价/失效价/量度目标; 已放量突破则标记「已释放」移出观察清单。
"""
from __future__ import annotations
from typing import Dict, List, Optional
import numpy as np
import pandas as pd

WIN = 20          # 盘整区间窗口
PROFILE_LOOKBACK = 60
PROFILE_BINS = 48


def _clamp(v: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return float(max(lo, min(hi, v)))


def analyze_readiness(bars: List[Dict], options: Optional[Dict] = None) -> Dict:
    """输入日线 bars(list of dict: time/open/high/low/close/volume/hold), 输出蓄势结构。
    options: 可选, options.analyze_options() 的结果, 用于「期权确认」修正(±8分)。"""
    unavailable = {
        "available": False, "score": 0, "state": "none", "state_cn": "数据不足",
        "reason": "日线数据不足(需≥60根)", "sub": {},
    }
    if not bars or len(bars) < 60:
        return unavailable
    try:
        return _compute(bars, options)
    except Exception as e:                       # 单品种失败不影响全市场扫描
        return {**unavailable, "reason": f"计算失败: {str(e)[:80]}"}


def _volume_profile(bars: List[Dict]) -> Optional[Dict]:
    """近60根按价格分桶的成交量分布(近端加权), 返回 POC / 峰区占比 / 峰型。"""
    seg = bars[-PROFILE_LOOKBACK:]
    lo = min(b["low"] for b in seg)
    hi = max(b["high"] for b in seg)
    if hi <= lo:
        return None
    step = (hi - lo) / PROFILE_BINS
    vals = np.zeros(PROFILE_BINS, dtype=float)
    m = len(seg)
    for i, b in enumerate(seg):
        v = (b.get("volume") or 0) * (0.4 + 0.6 * (i / max(1, m - 1)))
        if v <= 0:
            continue
        k1 = max(0, int((b["low"] - lo) / step))
        k2 = min(PROFILE_BINS - 1, int((b["high"] - lo) / step))
        if k2 < k1:
            k2 = k1
        vals[k1:k2 + 1] += v / (k2 - k1 + 1)
    sm = np.convolve(vals, np.ones(3) / 3, mode="same")
    total = float(sm.sum())
    if total <= 0:
        return None
    k = int(np.argmax(sm))
    poc = lo + (k + 0.5) * step
    # 峰区 = POC ±1.5% 价格(至少1桶); 峰区量占比越高 = 成本越集中
    half = max(1, int(0.015 * poc / step))
    a, z = max(0, k - half), min(PROFILE_BINS, k + half + 1)
    peak_ratio = float(sm[a:z].sum() / total)
    # 峰型: 统计 ≥55% 峰值的连通块, 区分单峰密集 / 宽峰分散 / 双峰分歧
    above = sm >= sm[k] * 0.55
    blocks, st = [], None
    for j in range(PROFILE_BINS + 1):
        on = j < PROFILE_BINS and bool(above[j])
        if on and st is None:
            st = j
        if not on and st is not None:
            blocks.append((st, j))
            st = None
    widths = [e - s for s, e in blocks]
    maxw = max(widths) if widths else 0
    if len(blocks) >= 2 and sum(widths) >= 3:
        shape, coef = "双峰分歧", 0.62
    elif maxw / PROFILE_BINS > 0.32:
        shape, coef = "宽峰分散", 0.68
    else:
        shape, coef = "单峰密集", 1.0
    return {"poc": float(poc), "peak_ratio": peak_ratio,
            "peak_shape": shape, "shape_coef": coef}


def _probe_stats(bars: List[Dict], range_high: float, range_low: float, atr: float) -> Dict:
    """边界刺探: 长影线触及区间边界但收盘收回。次数呈倒U型(反复试探多为派发)。"""
    seg = bars[-WIN:]
    rng = max(1e-9, range_high - range_low)
    up = dn = rec = tot = 0
    for b in seg:
        o, c = float(b["open"]), float(b["close"])
        h, l = float(b["high"]), float(b["low"])
        body = abs(c - o)
        uw, lw = h - max(o, c), min(o, c) - l
        thr = max(1.0 * body, 0.45 * atr)
        hit_up = uw > thr and h >= range_high - 0.15 * rng and c < range_high - 0.02 * rng
        hit_dn = lw > thr and l <= range_low + 0.15 * rng and c > range_low + 0.02 * rng
        # 收回需退回箱体内至少 1/4, 仅贴着边界不算有效收回
        if hit_up:
            up += 1
            tot += 1
            rec += int(c < range_high - 0.25 * rng)
        if hit_dn:
            dn += 1
            tot += 1
            rec += int(c > range_low + 0.25 * rng)
    cnt = up + dn
    if cnt == 0:
        u = 18.0
    elif cnt == 1:
        u = 72.0
    elif cnt == 2:
        u = 100.0
    elif cnt == 3:
        u = 58.0
    else:
        u = 22.0
    recover = rec / tot * 100 if tot else 50.0
    if up and dn:
        d = "双向"
    elif up:
        d = "上沿"
    elif dn:
        d = "下沿"
    else:
        d = "无"
    return {"count": cnt, "up": up, "down": dn, "dir": d,
            "recover": recover, "score": 0.6 * u + 0.4 * recover}


def _compute(bars: List[Dict], options: Optional[Dict] = None) -> Dict:
    closes = np.array([b["close"] for b in bars], dtype=float)
    highs = np.array([b["high"] for b in bars], dtype=float)
    lows = np.array([b["low"] for b in bars], dtype=float)
    vols = np.array([b.get("volume", 0) or 0 for b in bars], dtype=float)
    holds = np.array([b.get("hold", 0) or 0 for b in bars], dtype=float)
    price = float(closes[-1])
    if price <= 0:
        raise ValueError("最新价异常")

    # ---- 1. 波动压缩: 20日箱体宽度的历史分位 + 连续压缩天数 ----
    roll_hi = pd.Series(highs).rolling(WIN).max().to_numpy()
    roll_lo = pd.Series(lows).rolling(WIN).min().to_numpy()
    width = (roll_hi - roll_lo) / closes * 100
    width[:WIN - 1] = np.nan
    hist = width[-250:]
    hist = hist[~np.isnan(hist)]
    w_now = float(width[-1]) if not np.isnan(width[-1]) else float(np.nanmean(hist))
    pctile = float((hist <= w_now).sum() / len(hist) * 100) if len(hist) else 50.0
    q35 = float(np.percentile(hist, 35)) if len(hist) else w_now
    days = 0
    for v in width[::-1]:
        if np.isnan(v):
            break
        if float(v) <= q35 * 1.02:
            days += 1
        else:
            break
    compress = 0.6 * (100 - pctile) + 0.4 * min(days / 10, 1) * 100

    # ---- ATR(用于影线阈值与触发价缓冲) ----
    prev_c = np.concatenate(([closes[0]], closes[:-1]))
    tr = np.maximum.reduce([highs - lows, np.abs(highs - prev_c), np.abs(lows - prev_c)])
    # 用近20根 TR 的中位数, 避免单根极端影线把阈值整体抬高而漏检试探
    atr = float(np.median(tr[-20:]))
    if atr <= 0:
        atr = price * 0.01

    # ---- 盘整区间与「已释放」判定 ----
    seg = bars[-WIN:]
    range_high = float(max(b["high"] for b in seg))
    range_low = float(min(b["low"] for b in seg))
    rng = max(1e-9, range_high - range_low)
    prev_high = float(max(b["high"] for b in bars[-WIN - 1:-1]))
    prev_low = float(min(b["low"] for b in bars[-WIN - 1:-1]))
    # 释放需「价格越界 + 放量」双重确认, 避免普通日波动误判为已启动
    breakout = price > prev_high + 0.008 * price or price < prev_low - 0.008 * price
    v20_all = float(np.mean(vols[-20:])) if len(vols) >= 20 else 0.0
    volume_confirm = v20_all > 0 and float(vols[-1]) / v20_all > 1.25
    released = bool(breakout and volume_confirm)

    # ---- 2. 筹码集中度 ----
    vp = _volume_profile(bars)
    if vp:
        dist = abs(price - vp["poc"]) / rng
        concentrate = (0.6 * _clamp(vp["peak_ratio"] / 0.35 * 100)
                       + 0.4 * (1 - min(1.0, dist)) * 100) * vp["shape_coef"]
    else:
        vp = {"poc": price, "peak_ratio": 0.0, "peak_shape": "无分布", "shape_coef": 1.0}
        concentrate = 40.0

    # ---- 3. 边界试探 ----
    probe = _probe_stats(bars, range_high, range_low, atr)

    # ---- 4. 能量边际: 量比回升 / 增仓 / 波动率离底微抬 ----
    v5, v20 = float(np.mean(vols[-5:])), float(np.mean(vols[-20:]))
    vr = v5 / v20 if v20 > 0 else 1.0
    h5, h20 = float(np.mean(holds[-5:])), float(np.mean(holds[-20:]))
    hold_chg = (h5 / h20 - 1) * 100 if h20 > 0 else 0.0
    w_prev = float(width[-6]) if len(width) > 6 and not np.isnan(width[-6]) else w_now
    lift = (w_now / w_prev - 1) * 100 if w_prev > 0 else 0.0
    vol_score = _clamp((vr - 0.6) / 0.7 * 100)        # 量比1.0→57, 1.3+→满
    hold_score = _clamp((hold_chg + 2) / 5 * 100)     # 连续合约持仓变化小, 用±2~3%标定
    lift_score = _clamp(100 - abs(lift - 8) * 2.2)    # 箱体宽度温和松动最理想
    if pctile > 75:                                   # 波动已放大 = 已释放
        lift_score *= 0.2
    energy = 0.35 * vol_score + 0.25 * hold_score + 0.40 * lift_score
    if pctile < 35 and lift > 0:                      # 刚从压缩低位松动 = 临界加成
        energy = min(100.0, energy + 12)

    # ---- 合成 / 状态机 ----
    score = 0.30 * compress + 0.25 * concentrate + 0.25 * probe["score"] + 0.20 * energy
    if days > 25 and energy < 45:        # 时间衰减: 压缩太久且无量能 = 僵尸横盘
        score *= 0.85
    if released:                         # 已走出区间, 不再是「待发」
        score *= 0.55
    score_base = round(_clamp(score), 1)

    # ---- 期权确认(单独一层, 最多 ±8 分): 只在未释放时修正 ----
    # 期权反映「别人怎么想」, 与技术面正交: 只用于确认/否决, 不预测方向。
    opt_confirm, opt_adj = None, 0.0
    if options and options.get("available") and options.get("confirm"):
        opt_confirm = options["confirm"]
        if not released:
            try:
                opt_adj = max(-8.0, min(8.0, float(opt_confirm.get("score") or 0)))
            except (TypeError, ValueError):
                opt_adj = 0.0
    score = round(_clamp(score_base + opt_adj), 1)

    if released:
        state, state_cn = "released", "已释放·移出观察"
    elif score >= 70 and energy >= 48:
        state, state_cn = "critical", "临界·重点盯"
    elif score >= 50:
        state, state_cn = "coiling", "压缩蓄势"
    else:
        state, state_cn = "none", "暂无蓄势"

    buf = 0.15 * atr
    trigger_up, trigger_down = range_high + buf, range_low - buf
    stop_up, stop_down = range_low - buf, range_high + buf
    target_up, target_down = trigger_up + rng, trigger_down - rng
    measured_pct = rng / price * 100

    note = (
        f"近{WIN}日箱体 {range_low:.2f}~{range_high:.2f}(宽 {measured_pct:.2f}%)，"
        f"波动压缩至近250日 {pctile:.0f} 分位并持续 {days} 天；"
        f"筹码{vp['peak_shape']}（POC {vp['poc']:.2f}，峰区量占 {vp['peak_ratio'] * 100:.0f}%）；"
        f"边界试探 {probe['count']} 次（{probe['dir']}，收回率 {probe['recover']:.0f}%）；"
        f"5/20日量比 {vr:.2f}，持仓变化 {hold_chg:+.1f}%。"
    )
    return {
        "available": True, "score": score, "state": state, "state_cn": state_cn,
        "score_base": score_base, "option_adj": round(opt_adj, 1),
        "option_confirm": opt_confirm,
        "sub": {
            "compress": round(compress, 1), "concentrate": round(concentrate, 1),
            "probe": round(probe["score"], 1), "energy": round(energy, 1),
        },
        "price": round(price, 2),
        "range_high": round(range_high, 2), "range_low": round(range_low, 2),
        "range_width_pct": round(rng / price * 100, 2),
        "poc": round(vp["poc"], 2), "peak_ratio": round(vp["peak_ratio"] * 100, 1),
        "peak_shape": vp["peak_shape"],
        "probe_count": probe["count"], "probe_up": probe["up"], "probe_down": probe["down"],
        "probe_dir": probe["dir"], "probe_recover": round(probe["recover"], 1),
        "probe_trichotomy": probe_trichotomy(bars, range_high, range_low, atr),
        "accumulation": accumulation_zone(bars),
        "compress_days": days, "width_pctile": round(pctile, 1),
        "atr_pct": round(atr / price * 100, 2),
        "vol_ratio": round(vr, 2), "hold_chg": round(hold_chg, 2),
        "trigger_up": round(trigger_up, 2), "trigger_down": round(trigger_down, 2),
        "stop_up": round(stop_up, 2), "stop_down": round(stop_down, 2),
        "target_up": round(target_up, 2), "target_down": round(target_down, 2),
        "measured_pct": round(measured_pct, 2),
        "note": note,
    }


def accumulation_zone(bars: List[Dict]) -> Dict:
    """主力建仓段（日线估算代理）。

    近 60 根里找「增仓上涨」波段（8~20 根、收盘涨≥3%、净持仓增加），取评分最高一段:
      · 成本 = 段内成交量加权均价(VWAP), 区间 = 段内高低点;
      · 现价相对成本 / 高点的位置, 对应视频里的「10 块买入后被套 -8%」;
      · 套牢盘 = 近 60 根换手分布在现价上方的占比。
    只描述结构, 不判断主力身份, 不产生买卖信号。
    """
    na = {"available": False, "note": "日线数据不足（需≥60根）"}
    if not bars or len(bars) < 60:
        return na
    tail = bars[-60:]
    if sum(1 for b in tail if (b.get("hold") or 0) > 0) < 5:
        return {"available": False, "note": "该品种日线缺持仓量，无法估算建仓段"}
    last_i = len(tail) - 1
    best = None
    for e in range(last_i, max(-1, last_i - 22), -1):
        for s in range(e - 7, e - 20, -1):
            if s <= 0:
                break
            seg = tail[s:e + 1]
            p0 = float(seg[0].get("close") or 0)
            p1 = float(seg[-1].get("close") or 0)
            if p0 <= 0 or p1 <= p0 * 1.03:
                continue
            h0 = float(tail[s - 1].get("hold") or 0)
            h1 = float(seg[-1].get("hold") or 0)
            if h0 <= 0 or h1 <= h0:
                continue
            oi_pct = (h1 - h0) / h0 * 100.0
            gain = (p1 / p0 - 1.0) * 100.0
            score = gain + oi_pct * 0.5 + len(seg) * 0.1 - (last_i - e) * 0.05
            if best is None or score > best[0]:
                best = (score, s, e, gain, oi_pct)
    if not best:
        return {"available": False, "note": "近 60 根日线未见「增仓 + 上涨」的建仓波段"}
    _, s, e, gain, oi_pct = best
    seg = tail[s:e + 1]
    vols = [float(b.get("volume") or 0) for b in seg]
    tv = sum(vols) or 1.0
    cost = sum(((float(b["high"]) + float(b["low"]) + float(b["close"])) / 3.0) * v
               for b, v in zip(seg, vols)) / tv
    low = float(min(b["low"] for b in seg))
    high = float(max(b["high"] for b in seg))
    price = float(bars[-1].get("close") or 0)
    if price <= 0 or cost <= 0:
        return na
    # 量能: 段内均量 / 段前20日均量
    prior = bars[max(0, len(bars) - 60 + s - 20):len(bars) - 60 + s] if len(bars) > 60 else []
    base_v = float(np.mean([float(b.get("volume") or 0) for b in prior])) if prior else 0.0
    vol_ratio = (float(np.mean(vols)) / base_v) if base_v > 0 else 0.0
    # 套牢盘: 近60根换手分布在现价上方的占比 (与 _volume_profile 同口径, 不加近端权重)
    lo60 = float(min(b["low"] for b in tail))
    hi60 = float(max(b["high"] for b in tail))
    trap = 0.0
    if hi60 > lo60:
        step = (hi60 - lo60) / PROFILE_BINS
        bins = np.zeros(PROFILE_BINS, dtype=float)
        for b in tail:
            v = float(b.get("volume") or 0)
            if v <= 0:
                continue
            k1 = max(0, int((float(b["low"]) - lo60) / step))
            k2 = min(PROFILE_BINS - 1, int((float(b["high"]) - lo60) / step))
            bins[k1:k2 + 1] += v / max(1, k2 - k1 + 1)
        tot = float(bins.sum()) or 1.0
        kp = int(np.clip((price - lo60) / step, 0, PROFILE_BINS))
        trap = float(bins[kp:].sum()) / tot * 100.0
    vs_cost = (price / cost - 1.0) * 100.0
    from_high = (price / high - 1.0) * 100.0
    if price > high:
        status, status_cn = "above", "已冲出建仓区高点"
    elif price >= cost:
        status, status_cn = "inside", "在建仓区成本上方"
    elif price >= low:
        status, status_cn = "below_cost", "跌破建仓成本（仍在区间内）"
    else:
        status, status_cn = "broken", "跌破建仓区低点"
    return {
        "available": True,
        "start": str(seg[0].get("time") or "")[:10],
        "end": str(seg[-1].get("time") or "")[:10],
        "bars": len(seg), "gain_pct": round(gain, 1), "oi_pct": round(oi_pct, 1),
        "cost": round(cost, 2), "low": round(low, 2), "high": round(high, 2),
        "price": round(price, 2), "vs_cost_pct": round(vs_cost, 1),
        "from_high_pct": round(from_high, 1), "trap_pct": round(trap, 1),
        "vol_ratio": round(vol_ratio, 2), "status": status, "status_cn": status_cn,
        "note": ("建仓段按日线「连续上涨 + 净增仓」识别（8~20 根、涨≥3%），成本取段内成交量加权均价；"
                 "套牢盘=近 60 根换手分布在现价上方的占比。看不到主力身份与逐笔开平，"
                 "连续合约换月持仓会跳变，仅为估算代理，不参与打分。"),
    }


def analyze_efficiency(bars: List[Dict]) -> Dict:
    """趋势效率 / 噪音度（考夫曼效率比 ER，10 日 / 20 日两档）。

    ER = |区间净位移| / Σ|逐日变化|，0~1：
      · 越高越「真走远了」（单边干脆），均线穿越/突破信号可信度高；
      · 越低越「铃响半天还在原地」（来回磨蹭），穿越/突破信号易反复打脸。

    与 options._efficiency 同口径，此处提炼为通用降噪解读指标：
    不参与蓄势度打分、不产生新买卖信号，只解释「为什么某个信号没被采纳」。
    """
    closes = [float(b["close"]) for b in (bars or []) if b.get("close") is not None]

    def _one(win: int) -> Dict:
        seg = closes[-(win + 1):]
        if len(seg) < win + 1:
            return {"er": None, "noise": None, "net_pct": None, "path_pct": None, "tag": "数据不足"}
        path = sum(abs(seg[i] - seg[i - 1]) for i in range(1, len(seg)))
        if path <= 0:
            return {"er": None, "noise": None, "net_pct": None, "path_pct": None, "tag": "数据不足"}
        net = seg[-1] - seg[0]
        er = round(abs(net) / path, 3)
        noise = round((1 - er) * 100, 1)
        tag = "单边干脆" if er >= 0.45 else "方向较顺" if er >= 0.28 else "来回磨蹭" if er >= 0.15 else "原地打转"
        return {
            "er": er,
            "noise": noise,
            "net_pct": round(net / seg[0] * 100, 2),
            "path_pct": round(path / seg[0] * 100, 2),
            "tag": tag,
        }

    e10, e20 = _one(10), _one(20)
    available = e10["er"] is not None or e20["er"] is not None
    main = e10 if e10["er"] is not None else e20
    if not available:
        note = "日线数据不足，无法计算趋势效率"
    else:
        pct = int(round(main["er"] * 100))
        net = main["net_pct"]
        dir_cn = "净涨" if net > 0 else "净跌" if net < 0 else "净平"
        note = (f"近 {10 if e10['er'] is not None else 20} 日{dir_cn} {abs(net):.1f}%，"
                f"却累计走了 {main['path_pct']:.1f}% 路程 → 趋势效率 {pct}%（噪音度 {main['noise']:.0f}%），"
                + ("方向一致、穿越/突破信号较可信" if main["er"] >= 0.28
                   else "来回磨蹭、铃响半天还在原地，穿越/突破信号易失真，宜等方向一致"))
    return {
        "available": available,
        "d10": e10,
        "d20": e20,
        "note": note,
        "method": "效率比 ER = |区间净位移| / Σ|逐日变化|；噪音度 = 1 − ER。数值越高越单边，越低越震荡；仅作信号降噪解读，不构成买卖建议。",
    }


def probe_trichotomy(bars: List[Dict], range_high: float, range_low: float,
                     atr: float, lookback: int = WIN) -> Dict:
    """边界试探「吃掉 / 撤掉 / 挡住」三分法（日线 OHLCV 估算代理）。

    借鉴挂单热力图的三种结局，用可得的成交量与收盘位置做近似：
      吃掉：收盘有效越过箱体边界（阻力/支撑被击穿）；
      挡住：长影线触及边界后收盘退回箱体内 ≥25%，且量不低于均量 0.85×（有量承接/压制）；
      撤掉：同样影线触及后收回，但量明显低于均量 0.85×（无量假碰，疑似挂单撤掉/无效试探）。
    不参与蓄势度打分、不新增买卖信号，仅解释「这次触碰到底算不算数」。
    """
    seg = bars[-lookback:] if bars else []
    if len(seg) < 5 or atr <= 0:
        return {"available": False, "note": "数据不足，无法做边界三分法"}
    vol_ma = sum(float(b.get("volume") or 0) for b in seg) / len(seg)
    rng = max(1e-9, range_high - range_low)
    eaten = blocked = pulled = 0
    eaten_up = eaten_dn = blocked_up = blocked_dn = pulled_up = pulled_dn = 0
    for b in seg:
        o, c = float(b["open"]), float(b["close"])
        h, l = float(b["high"]), float(b["low"])
        body = abs(c - o)
        uw, lw = h - max(o, c), min(o, c) - l
        thr = max(1.0 * body, 0.45 * atr)
        vr = (float(b.get("volume") or 0) / vol_ma) if vol_ma > 0 else 1.0
        if c >= range_high + 0.02 * rng:
            eaten += 1; eaten_up += 1
        elif c <= range_low - 0.02 * rng:
            eaten += 1; eaten_dn += 1
        elif (h >= range_high - 0.15 * rng and uw > thr) or (l <= range_low + 0.15 * rng and lw > thr):
            is_up = h >= range_high - 0.15 * rng and uw > thr
            if vr >= 0.85:
                blocked += 1
                if is_up: blocked_up += 1
                else: blocked_dn += 1
            else:
                pulled += 1
                if is_up: pulled_up += 1
                else: pulled_dn += 1
    total = eaten + blocked + pulled
    if not total:
        return {"available": True, "total": 0, "eaten": 0, "blocked": 0, "pulled": 0,
                "dominant": "none", "note": f"近{lookback}日未出现明显边界触碰"} 
    dominant = "eaten" if eaten >= blocked and eaten >= pulled else ("blocked" if blocked >= pulled else "pulled")
    verdict = {
        "eaten": "边界正被击穿，阻力/支撑有被吃掉的迹象，突破后跟进意愿较强",
        "blocked": "边界有量挡回，承接/压制仍在，勿把影线当有效突破",
        "pulled": "多为无量假碰，挂单稳定性差，突破/确认信号易失真",
    }[dominant]
    label = {"eaten": "吃掉", "blocked": "挡住", "pulled": "撤掉"}
    note = (f"近{lookback}日边界共 {total} 次：吃掉（收盘击穿）{eaten} 次、"
            f"挡住（有量挡回）{blocked} 次、撤掉（无量假碰）{pulled} 次 → {verdict}。"
            f"主导：{label[dominant]}。")
    return {
        "available": True, "total": total,
        "eaten": eaten, "blocked": blocked, "pulled": pulled,
        "eaten_up": eaten_up, "eaten_dn": eaten_dn,
        "blocked_up": blocked_up, "blocked_dn": blocked_dn,
        "pulled_up": pulled_up, "pulled_dn": pulled_dn,
        "dominant": dominant, "note": note,
        "method": "基于日线OHLCV与相对成交量估算：收盘越界=吃掉；有量影线收回=挡住；无量影线收回=撤掉。"
                  "非真实逐笔挂单/撤单数据，不参与打分、不产生买卖信号。",
    }
