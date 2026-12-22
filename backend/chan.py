# -*- coding: utf-8 -*-
"""
缠论分析引擎 (简化但忠于核心逻辑)
处理流程: K线包含处理 → 分型识别 → 笔 → 中枢 → 背驰(MACD) → 买卖点研判
输入: 标准 OHLCV K线列表, 输出: 结构化信号与综合研判。
"""
from __future__ import annotations
from dataclasses import dataclass, asdict
from typing import List, Dict, Optional
import numpy as np


@dataclass
class ChanSignal:
    kind: str         # 分型/笔/中枢/背驰/买卖点
    direction: str    # bull/bear/neutral
    time: str
    price: float
    price2: float = 0.0
    label: str = ""
    detail: str = ""
    strength: int = 1
    idx: int = 0      # 对应合并K线索引, 用于笔的间隔过滤


@dataclass
class MergedBar:
    time: str
    high: float
    low: float
    idx: int  # 原始K线索引


def merge_contains(bars: List[Dict]) -> List[MergedBar]:
    """处理K线包含关系: 按最高/最低点方向合并"""
    if not bars:
        return []
    merged: List[MergedBar] = []
    direction = 1  # 1向上 -1向下
    for i, b in enumerate(bars):
        cur = MergedBar(time=str(b["time"]), high=float(b["high"]), low=float(b["low"]), idx=i)
        if not merged:
            merged.append(cur)
            continue
        prev = merged[-1]
        # 判断包含关系
        contain = (cur.high >= prev.high and cur.low <= prev.low) or (cur.high <= prev.high and cur.low >= prev.low)
        if contain:
            if direction == 1:
                # 向上: 取高高、高低
                new_high, new_low = max(prev.high, cur.high), max(prev.low, cur.low)
            else:
                # 向下: 取低高、低低
                new_high, new_low = min(prev.high, cur.high), min(prev.low, cur.low)
            # 保留时间: 向上取高点时间, 向下取低点时间
            prev.high, prev.low = new_high, new_low
            if (direction == 1 and cur.high > prev.high) or (direction == -1 and cur.low < prev.low):
                prev.time = cur.time
                prev.idx = cur.idx
        else:
            # 无包含: 判断方向
            if cur.high > prev.high and cur.low > prev.low:
                direction = 1
            elif cur.high < prev.high and cur.low < prev.low:
                direction = -1
            merged.append(cur)
    return merged


def find_fractals(merged: List[MergedBar]) -> List[ChanSignal]:
    """识别顶分型与底分型"""
    signals = []
    for i in range(1, len(merged) - 1):
        a, b, c = merged[i-1], merged[i], merged[i+1]
        if b.high > a.high and b.high > c.high and b.low > a.low and b.low > c.low:
            signals.append(ChanSignal(
                kind="分型", direction="bear", time=b.time, price=b.high,
                label="顶分型", detail="三根合并K线中中间高点最高, 潜在见顶信号", strength=2, idx=b.idx,
            ))
        elif b.low < a.low and b.low < c.low and b.high < a.high and b.high < c.high:
            signals.append(ChanSignal(
                kind="分型", direction="bull", time=b.time, price=b.low,
                label="底分型", detail="三根合并K线中中间低点最低, 潜在见底信号", strength=2, idx=b.idx,
            ))
    return signals


def find_strokes(fractals: List[ChanSignal], min_gap: int = 4) -> List[Dict]:
    """由分型成笔: 相邻顶底分型之间需满足独立K线数要求"""
    strokes = []
    # 先按时间顺序整理分型序列, 相邻的顶底交替
    seq = []
    for f in fractals:
        if seq and seq[-1].direction == f.direction:
            # 同类分型取更极端者
            if (f.direction == "bull" and f.price < seq[-1].price) or (f.direction == "bear" and f.price > seq[-1].price):
                seq[-1] = f
        else:
            seq.append(f)
    # 间隔过滤: 相邻分型需满足独立K线数 >= min_gap (缠论成笔要求)
    gap_seq = []
    for f in seq:
        if not gap_seq or (f.idx - gap_seq[-1].idx) >= min_gap:
            gap_seq.append(f)
    seq = gap_seq
    for i in range(len(seq) - 1):
        f1, f2 = seq[i], seq[i+1]
        if f1.direction == f2.direction:
            continue
        strokes.append({
            "start": f1.time, "end": f2.time,
            "start_price": f1.price, "end_price": f2.price,
            "direction": "up" if f2.direction == "bull" else "down",
        })
    return strokes


def find_centers(strokes: List[Dict], min_strokes: int = 3) -> List[Dict]:
    """识别中枢: 至少三笔(次级别走势)的价格重叠区间"""
    centers = []
    if len(strokes) < min_strokes:
        return centers
    i = 0
    while i <= len(strokes) - min_strokes:
        window = strokes[i:i+min_strokes]
        # 计算重叠区间: ZG = 各笔高点最小值, ZD = 各笔低点最大值
        highs = [max(s["start_price"], s["end_price"]) for s in window]
        lows = [min(s["start_price"], s["end_price"]) for s in window]
        zg, zd = min(highs), max(lows)
        if zg > zd:
            centers.append({
                "start": window[0]["start"], "end": window[-1]["end"],
                "zg": round(zg, 4), "zd": round(zd, 4),
                "count": min_strokes,
            })
            i += min_strokes
        else:
            i += 1
    return centers


def calc_macd(closes: List[float], fast=12, slow=26, signal=9):
    """计算 MACD"""
    if len(closes) < slow + signal:
        return None
    arr = np.array(closes, dtype=float)
    ema_fast = _ema(arr, fast)
    ema_slow = _ema(arr, slow)
    dif = ema_fast - ema_slow
    dea = _ema(dif, signal)
    macd = (dif - dea) * 2
    return {"dif": dif, "dea": dea, "macd": macd}


def _ema(arr: np.ndarray, period: int) -> np.ndarray:
    alpha = 2.0 / (period + 1)
    ema = np.zeros_like(arr)
    ema[0] = arr[0]
    for i in range(1, len(arr)):
        ema[i] = alpha * arr[i] + (1 - alpha) * ema[i-1]
    return ema


def detect_divergence(bars: List[Dict], strokes: List[Dict]) -> List[ChanSignal]:
    """背驰检测: 比较创新高/新低段的MACD力度与前一段"""
    signals = []
    closes = [float(b["close"]) for b in bars]
    macd = calc_macd(closes)
    if not macd or len(strokes) < 2:
        return signals
    dif, macd_hist = macd["dif"], macd["macd"]
    # 取最后两段同向笔比较力度
    up_strokes = [s for s in strokes if s["direction"] == "up"]
    down_strokes = [s for s in strokes if s["direction"] == "down"]
    if len(up_strokes) >= 2:
        prev, cur = up_strokes[-2], up_strokes[-1]
        if cur["end_price"] > prev["end_price"]:  # 创新高
            p_strength = abs(prev["end_price"] - prev["start_price"])
            c_strength = abs(cur["end_price"] - cur["start_price"])
            if c_strength < p_strength:
                signals.append(ChanSignal(
                    kind="背驰", direction="bear", time=cur["end"], price=cur["end_price"],
                    label="上涨趋势背驰", detail="价格创新高但力度弱于前段, 上涨动能衰竭, 警惕回调", strength=3,
                ))
    if len(down_strokes) >= 2:
        prev, cur = down_strokes[-2], down_strokes[-1]
        if cur["end_price"] < prev["end_price"]:  # 创新低
            p_strength = abs(prev["end_price"] - prev["start_price"])
            c_strength = abs(cur["end_price"] - cur["start_price"])
            if c_strength < p_strength:
                signals.append(ChanSignal(
                    kind="背驰", direction="bull", time=cur["end"], price=cur["end_price"],
                    label="下跌趋势背驰", detail="价格创新低但力度弱于前段, 下跌动能衰竭, 警惕反弹", strength=3,
                ))
    return signals


def _detect_trade_points(bars, fractals, strokes, centers, divergence):
    """缠论三类买卖点: 一买/一卖(背驰)、二买/二卖(回调确认)、三买/三卖(中枢突破)。
    仅用于图表展示与信号列表, 不重复参与方向评分(背驰已在评分中)。"""
    points = []
    # 一类买卖点: 直接来自背驰
    for d in divergence:
        if d.direction == "bull":
            points.append(ChanSignal(kind="买卖点", direction="bull", time=d.time, price=d.price,
                                     label="一买", detail="下跌趋势背驰, 空头动能衰竭, 潜在反转做多", strength=3))
        else:
            points.append(ChanSignal(kind="买卖点", direction="bear", time=d.time, price=d.price,
                                     label="一卖", detail="上涨趋势背驰, 多头动能衰竭, 潜在反转做空", strength=3))

    # 二类买卖点: 一类点之后首次不破前低/前高的同向分型
    for p in list(points):
        if p.label == "一买":
            later = [f for f in fractals if f.time > p.time and f.direction == "bull" and f.price > p.price]
            if later:
                f = min(later, key=lambda x: x.time)
                points.append(ChanSignal(kind="买卖点", direction="bull", time=f.time, price=f.price,
                                         label="二买", detail="一买后回调不破前低, 二次做多机会", strength=2))
        elif p.label == "一卖":
            later = [f for f in fractals if f.time > p.time and f.direction == "bear" and f.price < p.price]
            if later:
                f = min(later, key=lambda x: x.time)
                points.append(ChanSignal(kind="买卖点", direction="bear", time=f.time, price=f.price,
                                         label="二卖", detail="一卖后反弹不破前高, 二次做空机会", strength=2))

    # 三类买卖点: 价格离开中枢且不回
    if centers:
        c = centers[-1]
        last_price = float(bars[-1]["close"])
        if last_price > c["zg"]:
            points.append(ChanSignal(kind="买卖点", direction="bull", time=bars[-1]["time"], price=last_price,
                                     label="三买", detail=f"价格上破中枢上沿 {c['zg']}, 不回中枢则多头延续", strength=2))
        elif last_price < c["zd"]:
            points.append(ChanSignal(kind="买卖点", direction="bear", time=bars[-1]["time"], price=last_price,
                                     label="三卖", detail=f"价格跌破中枢下沿 {c['zd']}, 不回中枢则空头延续", strength=2))

    # 同类同方向仅保留最近一个, 控制画面密度
    latest = {}
    for p in points:
        latest[(p.label, p.direction)] = p
    return sorted(latest.values(), key=lambda s: s.time)


def analyze(bars: List[Dict]) -> Dict:
    """缠论综合分析入口"""
    if len(bars) < 15:
        return {"signals": [], "fractals": [], "strokes": [], "centers": [],
                "bias": "数据不足", "score": 0, "summary": "K线数量不足, 至少需要15根以上数据", "counts": {}}

    merged = merge_contains(bars)
    fractals = find_fractals(merged)
    # 分型信号映射到原始K线时间
    fractal_signals = fractals[-12:]
    strokes = find_strokes(fractals)
    centers = find_centers(strokes)
    divergence = detect_divergence(bars, strokes)

    # 买卖点研判: 一买/一卖(背驰)、二买/二卖(回调确认)、三买/三卖(中枢突破)
    trade_points = _detect_trade_points(bars, fractals, strokes, centers, divergence)
    signals: List[ChanSignal] = list(fractal_signals) + divergence + trade_points
    last_bar = bars[-1]
    last_price = float(last_bar["close"])

    signals.sort(key=lambda s: s.time)

    # 评分
    bull = sum(s.strength for s in signals if s.direction == "bull")
    bear = sum(s.strength for s in signals if s.direction == "bear")
    total = bull + bear
    if total == 0:
        score, bias = 0, "中性"
    else:
        score = round((bull - bear) / total * 100)
        bias = "偏多" if score > 20 else ("偏空" if score < -20 else "震荡")

    counts = {
        "分型": len(fractal_signals),
        "笔": len(strokes),
        "中枢": len(centers),
        "背驰": len(divergence),
        "买卖点": len(trade_points),
    }
    summary = _build_summary(bias, score, counts, centers, strokes, divergence)
    return {
        "signals": [asdict(s) for s in signals],
        "fractals": [asdict(s) for s in fractal_signals],
        "strokes": strokes[-20:],
        "centers": centers[-6:],
        "bias": bias, "score": score, "summary": summary, "counts": counts,
        "last_price": round(last_price, 4),
    }


def _build_summary(bias, score, counts, centers, strokes, divergence) -> str:
    parts = []
    if bias == "偏多":
        parts.append(f"缠论结构偏多(评分 {score}), 底分型与上涨笔占优, 关注中枢上沿突破。")
    elif bias == "偏空":
        parts.append(f"缠论结构偏空(评分 {score}), 顶分型与下跌笔占优, 关注中枢下沿支撑。")
    else:
        parts.append(f"缠论结构震荡(评分 {score}), 多空分型交替, 处于中枢整理阶段。")
    if counts.get("中枢", 0) > 0:
        c = centers[-1]
        parts.append(f"最新中枢区间 [{c['zd']}, {c['zg']}], 是判断买卖点的关键参考。")
    if counts.get("背驰", 0) > 0:
        parts.append(f"检测到 {counts['背驰']} 处背驰信号, 趋势动能可能衰竭。")
    else:
        parts.append("当前未出现明显背驰, 趋势力度与前段相当。")
    return " ".join(parts)
