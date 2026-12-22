# -*- coding: utf-8 -*-
"""
SMC (Smart Money Concepts) 分析引擎
识别市场结构、订单块、公允价值缺口、流动性区域等关键信号。
输入: 标准 OHLCV K线列表, 输出: 结构化信号与关键点位。
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import List, Dict, Optional, Literal
import numpy as np


@dataclass
class Candle:
    time: str
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0

    @property
    def is_bull(self) -> bool:
        return self.close >= self.open

    @property
    def body(self) -> float:
        return abs(self.close - self.open)

    @property
    def range(self) -> float:
        return self.high - self.low


@dataclass
class Signal:
    """统一信号结构, 前端可直接渲染到图表标注"""
    kind: str          # 信号类型: BOS/CHoCH/OB/FVG/LIQUIDITY/SWEEP/买卖点
    direction: str     # bull/bear
    time: str          # 信号时间
    price: float       # 主标注价位
    price2: float = 0.0  # 区间第二价位(FVG/OB/流动性区间用)
    label: str = ""    # 中文标签
    detail: str = ""   # 详细说明
    strength: int = 1  # 强度 1-3
    stop: float = 0.0  # 买卖点止损位(结构位), 0 表示前端用 ATR 兜底
    target: float = 0.0  # 买卖点止盈位, 0 表示前端用 ATR 兜底


def _to_candles(bars: List[Dict]) -> List[Candle]:
    result = []
    for b in bars:
        try:
            result.append(Candle(
                time=str(b.get("time", "")),
                open=float(b["open"]), high=float(b["high"]),
                low=float(b["low"]), close=float(b["close"]),
                volume=float(b.get("volume", 0) or 0),
            ))
        except (KeyError, ValueError, TypeError):
            continue
    return result


def _swing_points(candles: List[Candle], left: int = 2, right: int = 2):
    """识别摆动高低点 (Swing High / Swing Low)"""
    highs, lows = [], []
    n = len(candles)
    for i in range(left, n - right):
        window = candles[i - left: i + right + 1]
        if candles[i].high == max(c.high for c in window):
            highs.append((i, candles[i].high))
        if candles[i].low == min(c.low for c in window):
            lows.append((i, candles[i].low))
    return highs, lows


def detect_market_structure(candles: List[Candle]) -> List[Signal]:
    """识别 BOS(结构突破) 与 CHoCH(性格转变)"""
    signals: List[Signal] = []
    swing_highs, swing_lows = _swing_points(candles)
    if len(swing_highs) < 2 and len(swing_lows) < 2:
        return signals

    # 趋势初始判定: 用最近两个摆动点
    trend = "bull"
    if len(swing_highs) >= 2 and len(swing_lows) >= 2:
        last_hh = swing_highs[-1][1] > swing_highs[-2][1]
        last_hl = swing_lows[-1][1] > swing_lows[-2][1]
        trend = "bull" if last_hh and last_hl else ("bear" if not last_hh and not last_hl else trend)

    # 遍历所有摆动点, 检测突破
    for idx, price in swing_highs[1:]:
        prev = swing_highs[max(0, swing_highs.index((idx, price)) - 1)][1]
        # 找突破该前高的K线
        for j in range(idx + 1, len(candles)):
            if candles[j].close > prev:
                is_choch = trend == "bear"
                signals.append(Signal(
                    kind="CHoCH" if is_choch else "BOS",
                    direction="bull", time=candles[j].time, price=prev,
                    label="性格转变(转多)" if is_choch else "结构突破(向上)",
                    detail=("空头结构被破坏, 市场性格可能由空转多" if is_choch
                            else "价格突破前高, 多头结构延续"),
                    strength=3 if is_choch else 2,
                ))
                trend = "bull"
                break
    for idx, price in swing_lows[1:]:
        pos = swing_lows.index((idx, price))
        prev = swing_lows[max(0, pos - 1)][1]
        for j in range(idx + 1, len(candles)):
            if candles[j].close < prev:
                is_choch = trend == "bull"
                signals.append(Signal(
                    kind="CHoCH" if is_choch else "BOS",
                    direction="bear", time=candles[j].time, price=prev,
                    label="性格转变(转空)" if is_choch else "结构突破(向下)",
                    detail=("多头结构被破坏, 市场性格可能由多转空" if is_choch
                            else "价格跌破前低, 空头结构延续"),
                    strength=3 if is_choch else 2,
                ))
                trend = "bear"
                break
    # 去重并按时间排序, 只保留最近若干
    seen = set()
    uniq = []
    for s in signals:
        key = (s.kind, s.direction, s.time, round(s.price, 4))
        if key not in seen:
            seen.add(key)
            uniq.append(s)
    return sorted(uniq, key=lambda s: s.time)[-12:]


def detect_order_blocks(candles: List[Candle]) -> List[Signal]:
    """识别订单块 (Order Block): 结构突破前的最后一根反向K线"""
    signals: List[Signal] = []
    swing_highs, swing_lows = _swing_points(candles)
    # 看涨订单块: 突破前高前的最后一根阴线
    for idx, price in swing_highs:
        for j in range(idx + 1, min(idx + 6, len(candles))):
            if candles[j].close > price:
                # 向前找最后一根阴线
                for k in range(j - 1, max(-1, j - 5), -1):
                    if not candles[k].is_bull:
                        signals.append(Signal(
                            kind="OB", direction="bull", time=candles[k].time,
                            price=candles[k].high, price2=candles[k].low,
                            label="看涨订单块",
                            detail="机构吸筹区域, 价格回踩此区间可能获得支撑反弹",
                            strength=3,
                        ))
                        break
                break
    # 看跌订单块: 跌破前低前的最后一根阳线
    for idx, price in swing_lows:
        for j in range(idx + 1, min(idx + 6, len(candles))):
            if candles[j].close < price:
                for k in range(j - 1, max(-1, j - 5), -1):
                    if candles[k].is_bull:
                        signals.append(Signal(
                            kind="OB", direction="bear", time=candles[k].time,
                            price=candles[k].low, price2=candles[k].high,
                            label="看跌订单块",
                            detail="机构派发区域, 价格反弹至此区间可能承压回落",
                            strength=3,
                        ))
                        break
                break
    return sorted(signals, key=lambda s: s.time)[-8:]


def detect_fvg(candles: List[Candle]) -> List[Signal]:
    """识别公允价值缺口 (Fair Value Gap)"""
    signals: List[Signal] = []
    for i in range(1, len(candles) - 1):
        c0, c1, c2 = candles[i - 1], candles[i], candles[i + 1]
        # 看涨FVG: 前一根高点 < 后一根低点
        if c2.low > c0.high:
            signals.append(Signal(
                kind="FVG", direction="bull", time=c1.time,
                price=c2.low, price2=c0.high,
                label="公允价值缺口(看涨)",
                detail="三根K线间形成的价格缺口, 多头动能强, 缺口常被回补后延续",
                strength=2,
            ))
        # 看跌FVG: 前一根低点 > 后一根高点
        if c2.high < c0.low:
            signals.append(Signal(
                kind="FVG", direction="bear", time=c1.time,
                price=c0.low, price2=c2.high,
                label="公允价值缺口(看跌)",
                detail="三根K线间形成的价格缺口, 空头动能强, 缺口常被回补后延续",
                strength=2,
            ))
    return sorted(signals, key=lambda s: s.time)[-8:]


def detect_liquidity(candles: List[Candle]) -> List[Signal]:
    """识别流动性区域 (前高/前低聚集的止损单) 及扫单(Sweep)"""
    signals: List[Signal] = []
    swing_highs, swing_lows = _swing_points(candles, left=3, right=3)
    # 买方流动性: 前高 (止损单在其上方)
    for idx, price in swing_highs[-6:]:
        signals.append(Signal(
            kind="LIQUIDITY", direction="bull", time=candles[idx].time,
            price=price, label="买方流动性",
            detail="前高上方聚集止损买单, 价格常先扫单再反转",
            strength=1,
        ))
    # 卖方流动性: 前低
    for idx, price in swing_lows[-6:]:
        signals.append(Signal(
            kind="LIQUIDITY", direction="bear", time=candles[idx].time,
            price=price, label="卖方流动性",
            detail="前低下方聚集止损卖单, 价格常先扫单再反转",
            strength=1,
        ))
    # 扫单检测: 价格突破前高/前低但收盘收回
    for idx, price in swing_highs[-4:]:
        for j in range(idx + 1, min(idx + 4, len(candles))):
            if candles[j].high > price and candles[j].close < price:
                signals.append(Signal(
                    kind="SWEEP", direction="bear", time=candles[j].time,
                    price=price, label="流动性扫单(诱多)",
                    detail="上冲突破前高后收回, 清洗多头止损, 常见于反转前",
                    strength=3,
                ))
                break
    for idx, price in swing_lows[-4:]:
        for j in range(idx + 1, min(idx + 4, len(candles))):
            if candles[j].low < price and candles[j].close > price:
                signals.append(Signal(
                    kind="SWEEP", direction="bull", time=candles[j].time,
                    price=price, label="流动性扫单(诱空)",
                    detail="下破前低后收回, 清洗空头止损, 常见于反转前",
                    strength=3,
                ))
                break
    return sorted(signals, key=lambda s: s.time)[-10:]


def detect_trade_points(candles: List[Candle], structure: List[Signal],
                        ob: List[Signal], fvg: List[Signal]) -> List[Signal]:
    """SMC 买卖点: 结构转变(CHoCH/BOS)后回踩需求/供给区入场。
    买点: 转多结构 + 回踩看涨OB/FVG 或前结构低点, 止损在前低下方;
    卖点: 转空结构 + 反弹至看跌OB/FVG 或前结构高点, 止损在前高上方。
    """
    trades: List[Signal] = []
    n = len(candles)
    if n < 15:
        return trades
    time_to_idx = {c.time: i for i, c in enumerate(candles)}
    swing_highs, swing_lows = _swing_points(candles)
    last_close = candles[-1].close

    # 近期结构转变信号(转多/转空), 按时间倒序取最近6个
    struct_recent = [s for s in structure if s.kind in ("CHoCH", "BOS")]
    struct_recent = sorted(struct_recent, key=lambda s: s.time, reverse=True)[:6]

    for sig in struct_recent:
        si = time_to_idx.get(sig.time)
        if si is None or si > n - 3:
            continue  # 太晚没后续回踩
        is_bull = sig.direction == "bull"
        # 回踩区间: 看涨用 demand(OB/FVG bull), 看跌用 supply(OB/FVG bear)
        zone = [z for z in (ob + fvg)
                if z.direction == ("bull" if is_bull else "bear")
                and time_to_idx.get(z.time, -1) <= si + 3]
        # 入场参考: 最近的需求/供给区边界, 否则用结构位
        if zone:
            zone = sorted(zone, key=lambda z: time_to_idx.get(z.time, 0), reverse=True)
            entry = zone[0].price2 if zone[0].price2 else zone[0].price
        else:
            entry = sig.price  # 突破位回踩
        # 止损: 最近 swing low(买)/swing high(卖), 在结构之后、当前之前
        if is_bull:
            lows_after = [p for idx, p in swing_lows if si <= idx < n]
            stop = min(lows_after) if lows_after else entry * 0.985
            stop = min(stop, entry * 0.995)
            target = max(entry + (entry - stop) * 2.2, last_close * 1.01)
        else:
            highs_after = [p for idx, p in swing_highs if si <= idx < n]
            stop = max(highs_after) if highs_after else entry * 1.015
            stop = max(stop, entry * 1.005)
            target = min(entry - (stop - entry) * 2.2, last_close * 0.99)
        # 只有当入场价与现价方向一致(买点现价在附近上方, 卖点现价在下方)才保留
        if is_bull and last_close < entry * 0.94:
            continue
        if not is_bull and last_close > entry * 1.06:
            continue
        label = "SMC买点" if is_bull else "SMC卖点"
        detail = (
            f"{'市场由空转多' if sig.kind == 'CHoCH' else '多头结构突破'}后回踩需求区 "
            f"{entry:.2f}, 止损 {stop:.2f}(前结构低点下方), 目标 {target:.2f}"
            if is_bull else
            f"{'市场由多转空' if sig.kind == 'CHoCH' else '空头结构跌破'}后反弹至供给区 "
            f"{entry:.2f}, 止损 {stop:.2f}(前结构高点上方), 目标 {target:.2f}"
        )
        trades.append(Signal(
            kind="买卖点", direction=sig.direction, time=candles[min(si + 1, n - 1)].time,
            price=round(entry, 4), label=label, detail=detail,
            strength=3 if sig.kind == "CHoCH" else 2,
            stop=round(stop, 4), target=round(target, 4),
        ))
    # 去重: 同方向相近价位只保留一个
    uniq, seen = [], set()
    for t in sorted(trades, key=lambda s: time_to_idx.get(s.time, 0), reverse=True):
        key = (t.direction, round(t.price / max(1.0, t.price * 0.01)))
        if key in seen:
            continue
        seen.add(key)
        uniq.append(t)
    return uniq[:3]


def analyze(bars: List[Dict]) -> Dict:
    """
    SMC 综合分析入口
    返回: 信号列表 + 多空评分 + 关键位 + 文字研判
    """
    candles = _to_candles(bars)
    if len(candles) < 10:
        return {"signals": [], "score": 0, "bias": "数据不足", "key_levels": {},
                "summary": "K线数量不足, 至少需要10根以上数据", "counts": {}}

    structure = detect_market_structure(candles)
    ob = detect_order_blocks(candles)
    fvg = detect_fvg(candles)
    liquidity = detect_liquidity(candles)
    trades = detect_trade_points(candles, structure, ob, fvg)
    all_signals = structure + ob + fvg + liquidity + trades
    all_signals.sort(key=lambda s: s.time)

    # 多空评分: 各信号按方向和强度加权, 近期信号权重更高
    n = len(candles)
    bull_score = bear_score = 0.0
    for s in all_signals:
        # 越靠近当前权重越高
        try:
            recency = 0.5 + 0.5 * (list(c.time for c in candles).index(s.time) / max(1, n - 1))
        except ValueError:
            recency = 0.5
        w = s.strength * (0.6 + 0.8 * recency)
        if s.kind == "买卖点":
            w *= 0.5  # 买卖点派生自结构信号, 降权避免重复放大
        if s.direction == "bull":
            bull_score += w
        else:
            bear_score += w

    total = bull_score + bear_score
    if total == 0:
        bias, score = "中性", 0
    else:
        score = round((bull_score - bear_score) / total * 100)
        if score > 20:
            bias = "偏多"
        elif score < -20:
            bias = "偏空"
        else:
            bias = "震荡"

    # 关键位: 最近的订单块/流动性/结构位
    last = candles[-1]
    key = {
        "last_price": round(last.close, 4),
        "nearest_support": None, "nearest_resistance": None,
        "demand_zones": [], "supply_zones": [],
    }
    bull_zones = sorted([s for s in (ob + fvg) if s.direction == "bull" and s.price <= last.close],
                        key=lambda s: s.price, reverse=True)
    bear_zones = sorted([s for s in (ob + fvg) if s.direction == "bear" and s.price >= last.close],
                        key=lambda s: s.price)
    if bull_zones:
        key["nearest_support"] = round(bull_zones[0].price2 if bull_zones[0].price2 else bull_zones[0].price, 4)
        key["demand_zones"] = [[round(s.price, 4), round(s.price2, 4)] for s in bull_zones[:3]]
    if bear_zones:
        key["nearest_resistance"] = round(bear_zones[0].price2 if bear_zones[0].price2 else bear_zones[0].price, 4)
        key["supply_zones"] = [[round(s.price, 4), round(s.price2, 4)] for s in bear_zones[:3]]

    counts = {
        "BOS": len([s for s in all_signals if s.kind == "BOS"]),
        "CHoCH": len([s for s in all_signals if s.kind == "CHoCH"]),
        "订单块": len(ob), "公允价值缺口": len(fvg),
        "流动性": len([s for s in liquidity if s.kind == "LIQUIDITY"]),
        "扫单": len([s for s in liquidity if s.kind == "SWEEP"]),
        "买卖点": len(trades),
    }
    summary = _build_summary(bias, score, counts, key, last.close)

    return {
        "signals": [asdict(s) for s in all_signals],
        "score": score, "bias": bias, "key_levels": key,
        "summary": summary, "counts": counts,
        "bull_score": round(bull_score, 1), "bear_score": round(bear_score, 1),
    }


def _build_summary(bias, score, counts, key, price) -> str:
    parts = []
    if bias == "偏多":
        parts.append(f"SMC 结构整体偏多(多头评分 {score}), 价格运行于需求区上方, 关注回踩做多机会。")
    elif bias == "偏空":
        parts.append(f"SMC 结构整体偏空(空头评分 {-score}), 价格受 supply 区压制, 关注反弹做空机会。")
    else:
        parts.append(f"SMC 结构呈中性震荡(净评分 {score}), 多空力量均衡, 等待明确的结构突破信号。")
    if counts.get("CHoCH", 0) > 0:
        parts.append(f"检测到 {counts['CHoCH']} 次市场性格转变(CHoCH), 需警惕趋势反转。")
    if counts.get("扫单", 0) > 0:
        parts.append(f"出现 {counts['扫单']} 次流动性扫单, 主力有清洗止损意图。")
    if counts.get("买卖点", 0) > 0:
        parts.append(f"识别到 {counts['买卖点']} 个 SMC 买卖点(结构转变后回踩需求/供给区), 点击K线标注可查看止损止盈方案。")
    if key.get("nearest_support"):
        parts.append(f"最近支撑参考 {key['nearest_support']}, 阻力参考 {key.get('nearest_resistance') or '上方 uninhabited'}。")
    return " ".join(parts)
