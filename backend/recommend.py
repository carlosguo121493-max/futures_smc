# -*- coding: utf-8 -*-
"""
明日观察推荐: 把「蓄势待发 / 趋势延续 / 历史极值 / 个人复盘」四类线索合成一张清单。
不预测涨跌, 只回答: 明天为什么值得看、看什么条件、什么情况放弃。
"""
from __future__ import annotations

import re
import time
from typing import Dict, List, Optional, Tuple

from . import macro, review, fundamentals, signals, data, smc, chan, entry, options, external

_CACHE: Dict[str, tuple] = {}
_TTL = 600  # 扫描较重, 10 分钟内复用

# 活跃度门槛(全市场分位 0-100): 低于此值的品种看盘价值低、滑点大, 不进明日清单。
ACTIVITY_FLOOR = 30
ACTIVITY_FLOOR_FILL = 45   # 候补位要求更高, 避免为了凑数塞冷门品种

# 剩余空间门槛: 趋势延续/极值/入场等"顺势挂单"策略, 当现价贴近近3年极值(剩余空间很小)时,
# 收益天花板已被压缩, 盈亏比差, 这类品种不进明日清单。空间=N(上涨距历史高/下跌距历史低的剩余%),
# 震荡品种 hist_space=None 不参与此过滤(它们靠蓄势/箱体, 不靠趋势空间)。
SPACE_FLOOR = 5.0

# 风险簇: 同簇同向视为一个宏观押注, 页面上要提示重复暴露
_SECTOR = {
    "RB": "黑色", "HC": "黑色", "I": "黑色", "J": "黑色", "JM": "黑色",
    "SF": "黑色", "SM": "黑色", "SS": "黑色", "WR": "黑色",
    "CU": "有色", "AL": "有色", "ZN": "有色", "PB": "有色", "NI": "有色",
    "SN": "有色", "AD": "有色", "AO": "有色", "BC": "有色",
    "AU": "贵金属", "AG": "贵金属",
    "SC": "能化", "LU": "能化", "FU": "能化", "BU": "能化", "TA": "能化",
    "EG": "能化", "PP": "能化", "L": "能化", "V": "能化", "EB": "能化",
    "PG": "能化", "MA": "能化", "UR": "能化", "SA": "能化", "FG": "能化",
    "PF": "能化", "PX": "能化", "SH": "能化", "PR": "能化", "BR": "能化",
    "RU": "能化", "NR": "能化", "SP": "能化", "OP": "能化", "BZ": "能化",
    "C": "农产品", "CS": "农产品", "A": "农产品", "B": "农产品", "M": "农产品",
    "Y": "农产品", "P": "农产品", "OI": "农产品", "RM": "农产品", "CF": "农产品",
    "SR": "农产品", "AP": "农产品", "CJ": "农产品", "PK": "农产品", "LH": "农产品",
    "JD": "农产品", "WH": "农产品", "PM": "农产品", "RI": "农产品", "RS": "农产品",
    "LG": "农产品", "FB": "农产品", "BB": "农产品",
    "SI": "新能源", "LC": "新能源", "PS": "新能源",
    "IF": "金融", "IH": "金融", "IC": "金融", "IM": "金融",
    "T": "金融", "TF": "金融", "TS": "金融", "TL": "金融",
    "EC": "航运",
}


def _sector(symbol: str) -> str:
    base = re.sub(r"\d+$", "", (symbol or "").upper())
    # 两字母代码优先, 避免 T/TF/TS 等金融品种误判
    for n in (2, 1):
        if len(base) >= n and base[:n] in _SECTOR:
            return _SECTOR[base[:n]]
    return "其他"


def _scan() -> Dict:
    now = time.time()
    if "scan" in _CACHE and now - _CACHE["scan"][0] < _TTL:
        return _CACHE["scan"][1]
    data = macro.scan_market(0, 100)
    _CACHE["scan"] = (now, data)
    return data


def _root(trade_symbol: str, varieties: List[Dict]) -> Optional[Dict]:
    """把 RB2610 / 燃油2703 / PVC2701 映射回主力连续品种"""
    s = (trade_symbol or "").strip().upper()
    if not s:
        return None
    # 中文名优先: 取最长的命中品种名, 避免「油」这类过短误配
    cn = re.sub(r"[0-9A-Za-z]+$", "", trade_symbol or "").strip()
    best = None
    for v in varieties:
        name = str(v.get("name", ""))
        tokens = [name] + str(v.get("search", "")).split("|")
        if cn and any(t and (t in cn or cn in t) for t in tokens):
            # 「燃油」同时命中燃料油/低硫燃料油时, 取名称最贴近的
            if best is None or (name in cn and name not in str(best.get("name", ""))):
                best = v
    if best:
        return best
    # 英文代码: 去掉月份数字, 与连续代码前缀对齐
    code = re.sub(r"\d+$", "", s)
    if not code:
        return None
    for v in varieties:
        sym = str(v.get("symbol", "")).upper()
        base = re.sub(r"\d+$", "", sym)
        if code == base:
            return v
    return None


def _trades_profile() -> Tuple[Dict[str, Dict], List[Dict]]:
    """盈利且交易过的品种, 作为「熟悉度」加分项"""
    trades = review.list_trades()
    if not trades:
        return {}, []
    varieties = macro.data.list_varieties()
    profile: Dict[str, Dict] = {}
    for t in trades:
        v = _root(str(t.get("symbol", "")), varieties)
        if not v:
            continue
        cur = profile.setdefault(v["symbol"], {
            "symbol": v["symbol"], "name": v["name"], "pnl": 0.0, "count": 0, "win": 0,
        })
        pnl = float(t.get("pnl", 0) or 0)
        cur["pnl"] += pnl
        cur["count"] += 1
        cur["win"] += int(pnl > 0)
    for p in profile.values():
        p["win_rate"] = round(p["win"] / p["count"] * 100, 1) if p["count"] else 0
    return profile, trades


def _critical_item(w: Dict) -> Dict:
    direction = "up" if w.get("probe_dir") == "上沿" else "down"
    dir_cn = "向上" if direction == "up" else "向下"
    trigger = w.get("trigger_up") if direction == "up" else w.get("trigger_down")
    invalid = w.get("stop_up") if direction == "up" else w.get("stop_down")
    target = w.get("target_up") if direction == "up" else w.get("target_down")
    reasons = [
        f"波动压缩至近250日 {w.get('width_pctile')} 分位，箱体仅 {w.get('range_width_pct')}%",
        f"{w.get('peak_shape')}，峰区量占 {w.get('peak_ratio')}%，POC {w.get('poc')}",
        f"边界试探 {w.get('probe_count')} 次（{w.get('probe_dir')}），收回率 {w.get('probe_recover')}%",
    ]
    return {
        "symbol": w["symbol"], "name": w["name"], "exchange": w.get("exchange", ""),
        "sector": _sector(w["symbol"]),
        "tag": "蓄势待发", "tag_key": "ready",
        "direction": direction, "direction_cn": dir_cn,
        "state": "armed", "state_cn": "已武装 · 等突破",
        "state_action": "只许挂条件单，未触发不进场",
        "score": round(float(w.get("score", 0)), 1),
        "activity": w.get("activity"), "activity_label": w.get("activity_label"),
        "price": w.get("price"),
        "entry_price": trigger, "stop_price": invalid, "target_price": target,
        "trigger_type": "breakout", "atr_pct": w.get("range_width_pct", 2),
        "reasons": reasons,
        "trigger": f"{'上破' if direction == 'up' else '下破'} {trigger} 后等 1 根K线站稳，量能同步放大",
        "invalid": f"反向破 {invalid} 放弃；突破前不提前埋伏",
        "target": f"量度目标 {target}（约 {w.get('measured_pct')}%）· {w.get('space_cn', '')}",
        "metrics": [
            ["蓄势度", w.get("score")], ["活跃度", w.get("activity")],
            ["压缩天数", w.get("compress_days")], ["量比", w.get("vol_ratio")],
        ],
        "risk": "临界状态最怕假突破：必须等收盘/下一根确认，不在箱体内追单。",
    }


def _pullback_level(symbol: str, direction: str, price: float, atr_pct: float) -> Tuple[float, str]:
    """顺势回踩挂单价: 做多等回踩 MA20/近5日低点上方, 做空等反抽 MA20/近5日高点下方。
    取两者中更靠近现价的一个作为挂单点(更容易成交), 并保证挂在顺趋势有利的一侧。"""
    sign = 1 if direction == "up" else -1
    try:
        bars = data.get_bars(symbol, "daily", 30) or []
    except Exception:
        bars = []
    closes = [float(b.get("close") or 0) for b in bars if b.get("close")]
    highs = [float(b.get("high") or 0) for b in bars if b.get("high")]
    lows = [float(b.get("low") or 0) for b in bars if b.get("low")]
    ma20 = sum(closes[-20:]) / len(closes[-20:]) if len(closes) >= 20 else None
    low5 = min(lows[-5:]) if len(lows) >= 5 else None
    high5 = max(highs[-5:]) if len(highs) >= 5 else None
    if sign > 0:
        cands = [x for x in (ma20, low5) if x and x < price]
        lvl = max(cands) if cands else price * (1 - max(0.6, min(atr_pct, 2.0)) / 100)
        basis = "MA20/近5日低点"
    else:
        cands = [x for x in (ma20, high5) if x and x > price]
        lvl = min(cands) if cands else price * (1 + max(0.6, min(atr_pct, 2.0)) / 100)
        basis = "MA20/近5日高点"
    return round(float(lvl), 4), basis


def _trend_item(r: Dict) -> Dict:
    direction = r.get("direction", "up")
    dir_cn = r.get("direction_cn", "上涨" if direction == "up" else "下跌")
    sign = 1 if direction == "up" else -1
    forecast = float(r.get("forecast_1w", 0) or 0)
    atr = float(r.get("atr_pct", 0) or 0)
    price = float(r.get("price", 0) or 0)
    # 顺势回踩挂单价(不再"只观察"), 挂在该价位才进场, 避免开盘追高
    entry, pb_basis = _pullback_level(r["symbol"], direction, price, atr)
    reasons = [
        f"ADX {r.get('adx')} · {r.get('strength')} · {r.get('ma_align')}",
        f"周惯性预期 {forecast:+.2f}%，延续性 {r.get('continuity')}/100（{r.get('continuity_label')}）",
        f"近1月 {float(r.get('ret_1m', 0) or 0):+.2f}%，活跃度 {r.get('activity')}（{r.get('activity_label')}）",
    ]
    # 改良风控: 止损至少 1.2%(不被低波动品种的窄 ATR 扫损), 目标放大到 2~10%
    # 与台账「1R 保本 + 1.2ATR 追踪」出场配套, 提高胜率与盈利幅度
    risk_pct = max(1.2, min(4.5, atr * 1.2))
    reward_pct = max(2.5, min(10.0, atr * 2.5))
    return {
        "symbol": r["symbol"], "name": r["name"], "exchange": r.get("exchange", ""),
        "sector": _sector(r["symbol"]),
        "tag": "趋势延续", "tag_key": "trend",
        "direction": direction, "direction_cn": dir_cn,
        "state": "armed", "state_cn": "回踩挂单 · 到价才进",
        "state_action": f"在 {entry} 挂顺势回踩单（{pb_basis}），未到价不追",
        "score": round(float(r.get("clarity", 0)) * 0.55
                       + float(r.get("continuity", 0)) * 0.3
                       + float(r.get("activity", 0)) * 0.15, 1),
        "activity": r.get("activity"), "activity_label": r.get("activity_label"),
        "price": price,
        "entry_price": entry,
        "stop_price": round(entry * (1 - sign * risk_pct / 100), 4),
        "target_price": round(entry * (1 + sign * reward_pct / 100), 4),
        "trigger_type": "pullback", "atr_pct": atr,
        "reasons": reasons,
        "trigger": (f"等回踩 {entry}（{pb_basis}）挂单做多，到价成交；不追高" if sign > 0
                    else f"等反抽 {entry}（{pb_basis}）挂单做空，到价成交；不追空"),
        "invalid": f"未到挂单价不进场；到价后跌破/站回近20日结构位或单日反向超 {max(1.0, atr):.1f}% 离场",
        "target": f"近3年历史空间还剩 {r.get('hist_space')}%（位置 {r.get('hist_pos')}%）",
        "metrics": [
            ["明确度", r.get("clarity")], ["延续性", r.get("continuity")],
            ["活跃度", r.get("activity")], ["周预期", f"{forecast:+.2f}%"],
        ],
        "risk": "延续策略怕追在末段：只在回踩到价时进，周预期明显收敛或活跃度掉档则放弃。",
    }


def _extreme_item(e: Dict) -> Dict:
    direction = e.get("direction", "up")
    dir_cn = e.get("direction_cn", "上涨")
    dev = float(e.get("dev", 0) or 0)
    beyond = bool(e.get("is_beyond"))
    reasons = [
        f"{'已突破' if beyond else '距离'}{e.get('extreme_cn', '历史极值')}仅 {dev:.1f}%",
        f"趋势 {dir_cn} · 明确度 {e.get('clarity')} · 活跃度 {e.get('activity')}",
        f"历史区间位置 {e.get('hist_pos')}%，周惯性 {float(e.get('forecast_1w', 0) or 0):+.2f}%",
    ]
    sign = 1 if direction == "up" else -1
    price = float(e.get("price") or 0)
    extreme = float(e.get("extreme") or price)
    entry = price if beyond else extreme
    atr = 2.0
    # 放宽止损至 1.2ATR、目标至 2.8ATR, 避免极值假突破被窄止损扫掉
    stop = entry * (1 - sign * 1.2 * atr / 100)
    target = entry * (1 + sign * 2.8 * atr / 100)
    return {
        "symbol": e["symbol"], "name": e["name"], "exchange": e.get("exchange", ""),
        "sector": _sector(e["symbol"]),
        "tag": "极值突破" if beyond else "逼近极值", "tag_key": "extreme",
        "direction": direction, "direction_cn": dir_cn,
        "state": "observing", "state_cn": "观察中 · 等极值确认",
        "state_action": "只观察，不猜顶底；等极值突破确认",
        "score": round(min(100.0, 48 + (12 if beyond else 8)
                            + max(0.0, 6 - dev) * 2
                            + min(abs(float(e.get("forecast_1w", 0) or 0)) * 3, 24)), 1),
        "activity": e.get("activity"), "activity_label": e.get("activity_label"),
        "price": price,
        "entry_price": round(entry, 4), "stop_price": round(stop, 4),
        "target_price": round(target, 4),
        "trigger_type": "immediate" if beyond else "breakout", "atr_pct": atr,
        "reasons": reasons,
        "trigger": ("已破极值：等回踩极值位不破再跟随，不追第一根" if beyond
                    else "只做放量突破极值后的跟随；未破前不猜顶底"),
        "invalid": f"重新收回 {e.get('extreme')} 内侧则突破失败，立即离场观察",
        "target": "无上方/下方历史参照，改用 1.5~2 倍 ATR 分批止盈",
        "metrics": [
            ["偏离极值", f"{dev:.1f}%"], ["历史位置", e.get("hist_pos")],
            ["明确度", e.get("clarity")], ["活跃度", e.get("activity")],
        ],
        "risk": "极值附近波动大、假突破多；不抄底摸顶，只跟确认后的方向。",
    }


def _entry_timing_candidates(scan: Dict, exclude: set, top: int = 20) -> List[Dict]:
    """入场时机候补: 只从「顺势」品种里预筛, 不再逆势摸顶抄底。

    旧版用 pos_edge 奖励"高位做空/低位做多", 本质是猜顶底——实测这类信号全被止损。
    新版与趋势延续同源: 要趋势明确(clarity)、延续性好(continuity)、方向有周惯性,
    再由 _quick_entry_score 体检质量把关。给的是"顺大势等回踩"的挂单点, 不是反转博弈。"""
    def pre_score(r: Dict) -> float:
        clarity = float(r.get("clarity", 0) or 0)
        cont = float(r.get("continuity", 0) or 0)
        act = float(r.get("activity", 0) or 0)
        fc = float(r.get("forecast_1w", 0) or 0)
        # 顺势: 做多且周预期向上 / 做空且周预期向下 才加分(逆惯性直接 0 分)
        align = max(0.0, fc) if r.get("direction") == "up" else max(0.0, -fc)
        return clarity * 0.35 + cont * 0.35 + act * 0.15 + min(align, 5) * 3
    pool = [r for r in scan.get("results", [])
            if r.get("symbol") not in exclude
            and r.get("direction") in ("up", "down")
            and (r.get("activity") or 0) >= ACTIVITY_FLOOR_FILL
            and (r.get("continuity") or 0) >= 55   # 顺势延续门槛, 与趋势延续同源
            and float(r.get("clarity") or 0) >= 58]
    pool.sort(key=pre_score, reverse=True)
    return pool[:top]


def _quick_entry_score(r: Dict) -> Optional[Dict]:
    """对单个候补跑轻量入场体检。复用 entry.evaluate_entry 保持口径一致,
    宏观/蓄势/缝隙面板数据用扫描已有信息近似填入, 避免重拉三套面板。"""
    symbol = r.get("symbol", "")
    bars = data.get_bars(symbol, "daily", 240)
    if not bars or len(bars) < 60:
        return None
    try:
        s = smc.analyze(bars)
        c = chan.analyze(bars)
    except Exception:
        return None
    sc, cc = s.get("score", 0), c.get("score", 0)
    combined = round((sc + cc) / 2)
    direction = "long" if r.get("direction") == "up" else "short"
    kl = s.get("key_levels") or {}
    price = float(kl.get("last_price") or r.get("price") or 0)
    if price <= 0:
        return None
    # 轻量面板: 宏观/缝隙不完整时 entry 会自动降权, 只用结构+位置+趋势做判断
    req = {
        "direction": direction, "symbol": symbol, "price": price,
        "smc": s, "chan": c,
        "combined": {"score": combined,
                     "bias": "偏多" if combined > 20 else "偏空" if combined < -20 else "震荡"},
        "bars": bars[-30:],
    }
    try:
        ev = entry.evaluate_entry(req)
    except Exception:
        return None
    if not ev.get("available") or ev.get("verdict") not in ("go", "caution"):
        return None
    plan = ev.get("plan") or {}
    rr = plan.get("rr")
    try:
        rr = float(rr)
    except (TypeError, ValueError):
        rr = 0.0
    # 入场时机要求: 体检结论为可入场/轻仓, 且盈亏比过得去
    if ev.get("score", 0) < 68 or rr < 1.0:
        return None
    return {"row": r, "symbol": symbol, "eval": ev, "score": ev.get("score", 0), "rr": rr}


def _entry_timing_item(q: Dict) -> Dict:
    r = q["row"]
    ev = q["eval"]
    direction = "up" if ev.get("direction") == "long" else "down"
    dir_cn = ev.get("direction_cn") or ("做多" if direction == "up" else "做空")
    plan = ev.get("plan") or {}
    price = float(r.get("price") or 0)
    sign = 1 if direction == "up" else -1
    entry_p = plan.get("entry") or price
    stop = plan.get("stop")
    t1 = plan.get("target1")
    reasons = [f"入场体检 {q['score']} 分：{ev.get('verdict_cn')}"]
    reasons += [f"{d['label']} {d['score']}" for d in (ev.get("dims") or [])[:3]]
    reasons.append(f"盈亏比 {q['rr']}（{plan.get('basis') or '按当前结构测算'}）")
    return {
        "symbol": r.get("symbol", ""), "name": r.get("name", ""),
        "exchange": r.get("exchange", ""), "sector": _sector(r.get("symbol", "")),
        "tag": "入场时机", "tag_key": "entry",
        "direction": direction, "direction_cn": dir_cn,
        "state": "armed", "state_cn": "顺势挂单 · 到价才进",
        "state_action": "体检通过，在入场区挂条件单；未到价不追，到价按止损执行",
        "score": round(float(q["score"]), 1),
        "activity": r.get("activity"), "activity_label": r.get("activity_label"),
        "price": price,
        "entry_price": entry_p, "stop_price": stop, "target_price": t1,
        "trigger_type": "pullback", "atr_pct": r.get("atr_pct"),
        "reasons": reasons,
        "trigger": (f"顺势回踩 {entry_p} 挂单入场（到价成交，不追高）· 止损 {stop} · 目标1 {t1}"
                    if direction == "up" else
                    f"顺势反抽 {entry_p} 挂单入场（到价成交，不追空）· 止损 {stop} · 目标1 {t1}"),
        "invalid": f"未到挂单价不追；到价后触及止损 {stop} 立即离场",
        "target": f"目标1 {t1}（盈亏比 {q['rr']}）· 到位先减仓",
        "metrics": [
            ["体检分", q["score"]], ["盈亏比", q["rr"]],
            ["明确度", r.get("clarity")], ["活跃度", r.get("activity")],
        ],
        "risk": "入场体检只评估当前信号质量，不等于一定盈利；务必按止损执行，跳空/滑点会放大亏损。",
    }


def build_recommendations(limit: int = 6) -> Dict:
    scan = _scan()
    varieties = macro.data.list_varieties()
    profile, trades = _trades_profile()
    by_symbol = {r["symbol"]: r for r in scan.get("results", [])}
    watch = scan.get("watchlist", {}).get("items", [])
    insights = scan.get("insights", {}) or {}
    extremes = (insights.get("near", []) or []) + (insights.get("beyond", []) or [])

    chosen: List[Dict] = []
    used = set()
    dropped: List[Dict] = []

    def _act(r: Dict) -> float:
        try:
            return float(r.get("activity") or 0)
        except (TypeError, ValueError):
            return 0.0

    def act_ok(r: Dict, floor: float = ACTIVITY_FLOOR, record: bool = False) -> bool:
        """活跃度低于门槛的品种直接剔除, 不参与明日清单。"""
        a = _act(r)
        if a < floor:
            if record:
                dropped.append({"symbol": r.get("symbol", ""), "name": r.get("name", ""),
                                "activity": round(a), "reason": "低活跃"})
            return False
        return True

    def space_ok(r: Dict, record: bool = False) -> bool:
        """顺势挂单策略: 现价距近3年极值剩余空间过小的品种剔除(收益天花板已压缩)。
        震荡品种 hist_space=None 不参与过滤。"""
        hs = r.get("hist_space")
        try:
            hs = float(hs) if hs is not None else None
        except (TypeError, ValueError):
            hs = None
        if hs is not None and hs < SPACE_FLOOR:
            if record:
                dropped.append({"symbol": r.get("symbol", ""), "name": r.get("name", ""),
                                "hist_space": round(hs, 1), "reason": "空间有限"})
            return False
        return True

    def add(item: Optional[Dict], force: bool = False):
        if not item or item["symbol"] in used:
            return
        # 空间过滤统一收口: 无论从哪个来源(趋势延续/极值/入场/复盘/候补)进入,
        # 剩余空间过小的品种都不进清单(收益天花板有限, 盈亏比差)。
        # 蓄势待发品种不在 scan results 里, src={} 不过滤。
        src = by_symbol.get(item["symbol"], {})
        if not force and not space_ok(src, record=True):
            return
        a = item.get("activity")
        if a is not None and not item.get("activity_label"):
            item["activity_label"] = "高活跃" if a >= 68 else ("中活跃" if a >= 38 else "低活跃")
        # 单板块最多 2 个, 避免 6 个推荐其实是同一笔宏观押注
        if sum(1 for x in chosen if x.get("sector") == item.get("sector")) >= 2:
            return
        used.add(item["symbol"])
        chosen.append(item)

    # 1) 蓄势临界: 只取真正临界, 最多 2 个
    crit_pool = [w for w in watch if w.get("state") == "critical"]
    crit = [w for w in crit_pool if act_ok(w, record=True)]
    for w in crit[:2]:
        add(_critical_item(w))
    if len([x for x in chosen if x["tag_key"] == "ready"]) < 2:
        for w in watch:
            if (w.get("state") == "coiling" and w.get("score", 0) >= 62
                    and act_ok(w, record=True)):
                add(_critical_item(w))
            if len([x for x in chosen if x["tag_key"] == "ready"]) >= 2:
                break

    # 1.5) 入场时机: 对活跃候补跑轻量体检, 取体检分最高的 1-2 个。
    # 先收集全部体检结果再排序——若按预筛顺序"先到先得", 会漏掉分数更高但
    # 预筛排名靠后的品种(如棕榈油体检74.1却排在IM/白银之后)。
    # 放在趋势延续之前, 避免候补位先占满名额。
    entry_passed = []
    for r in _entry_timing_candidates(scan, used, top=20):
        if not space_ok(r, record=True):
            continue
        q = _quick_entry_score(r)
        if q and q["symbol"] not in used:
            entry_passed.append(q)
    entry_passed.sort(key=lambda q: q["score"], reverse=True)
    for q in entry_passed[:2]:
        if len(chosen) >= limit:
            break
        add(_entry_timing_item(q))

    # 2) 趋势延续: 明确度/延续性/活跃度都要过关, 最多 2 个
    trend_pool = [r for r in scan.get("results", [])
                  if r.get("clarity", 0) >= 60
                  and r.get("continuity", 0) >= 55
                  and abs(float(r.get("forecast_1w", 0) or 0)) >= 0.8]
    trends = [r for r in trend_pool if act_ok(r, max(ACTIVITY_FLOOR, 35), record=True)
              and space_ok(r, record=True)]
    trends.sort(key=lambda r: (r.get("clarity", 0) * 0.5 + r.get("continuity", 0) * 0.3
                               + r.get("activity", 0) * 0.2
                               + min(abs(float(r.get("forecast_1w", 0) or 0)), 5) * 2), reverse=True)
    for r in trends[:2]:
        add(_trend_item(r))

    # 3) 历史极值: 取最贴近/已突破且有活跃度的 1 个
    extreme_pool = [e for e in extremes
                    if (e.get("is_beyond") or abs(float(e.get("forecast_1w", 0) or 0)) >= 0.5)]
    extremes = [e for e in extreme_pool if act_ok(e, ACTIVITY_FLOOR, record=True)]
    extremes.sort(key=lambda e: (bool(e.get("is_beyond")),
                                 min(abs(float(e.get("forecast_1w", 0) or 0)) * 3, 24)
                                 - abs(float(e.get("dev", 0) or 0)) * 2), reverse=True)
    if extremes:
        add(_extreme_item(extremes[0]))

    # 4) 个人复盘: 盈利且交易 >=2 次的熟悉品种, 当前有方向就补 1 个
    familiar = sorted(
        [p for p in profile.values() if p["count"] >= 2 and p["pnl"] > 0],
        key=lambda p: (p["pnl"], p["count"]), reverse=True,
    )
    for p in familiar:
        if len(chosen) >= limit:
            break
        r = by_symbol.get(p["symbol"])
        if not r or not act_ok(r, record=True) or not space_ok(r, record=True):
            continue
        item = _trend_item(r)
        item["tag"] = "熟悉优势"
        item["tag_key"] = "familiar"
        # 沿用趋势延续的回踩挂单(到价才进), 只是提醒不用历史盈利替代当前条件
        item["state_action"] = f"在 {item.get('entry_price')} 回踩挂单；不用历史盈利替代当前止损"
        item["familiar"] = p
        item["reasons"].insert(0, f"你在此品种 {p['count']} 笔盈利 {p['pnl']:.0f}，胜率 {p['win_rate']}%")
        item["risk"] = "熟悉不等于本次必赢：仍按当前结构执行，不用历史盈利替代止损。"
        add(item)

    # 5) 不足时用趋势候补, 但活跃度要求更高: 宁可少给, 不塞冷门品种凑数
    if len(chosen) < limit:
        for r in scan.get("results", []):
            if (r.get("best_score", 0) >= 55 and act_ok(r, ACTIVITY_FLOOR_FILL, record=True)
                    and space_ok(r, record=True)):
                add(_trend_item(r))
            if len(chosen) >= limit:
                break

    # 兜底: 任何来源的候补都不得低于活跃度门槛
    chosen = [x for x in chosen if _act(x) >= ACTIVITY_FLOOR]
    _chosen_syms = {x["symbol"] for x in chosen}
    _seen = set()
    all_low: List[Dict] = []
    low_space_items: List[Dict] = []
    for d in sorted(dropped, key=lambda d: d.get("activity", 0)):
        if d["symbol"] in _seen or d["symbol"] in _chosen_syms:
            continue
        _seen.add(d["symbol"])
        if d.get("reason") == "空间有限":
            low_space_items.append(d)
        else:
            all_low.append(d)
    low_act = all_low[:6]

    for x in chosen[:limit]:
        p = profile.get(x["symbol"])
        x["familiar"] = p if p and p["count"] else None
        try:
            fund = fundamentals.analyze_fundamentals(
                x["symbol"], x.get("name", ""), x.get("exchange", ""), x.get("sector", ""))
        except Exception as e:
            fund = {"available": False, "reason": str(e)[:50], "reasons": [], "flags": [], "score": 0}
        x["fundamentals"] = fund
        x["fund_score"] = fund.get("score", 0)
        x["fund_reasons"] = (fund.get("reasons") or [])[:2]
        x["risk_flags"] = fund.get("flags") or []
        if fund.get("score"):
            x["score"] = round(max(0, min(100, float(x.get("score", 0)) + fund["score"] * 0.25)), 1)
        # 期权方向确认/否决层：只作确认或否决，不单独预测方向。
        # 有期权数据且持仓结构方向与信号相反 -> 扣分 + 风险提示；同向 -> 小幅加分。
        # 无期权/数据源不可用(大商所反爬等) -> 不参与评分，仅记录原因。
        try:
            opt = options.analyze_options(x["symbol"], x.get("name", ""))
        except Exception as e:
            opt = {"available": False, "reason": f"期权数据获取失败: {str(e)[:50]}"}
        oc = {"available": bool(opt.get("available"))}
        if oc["available"]:
            st = opt.get("structure") or {}
            sread = opt.get("structure_read") or {}
            tone = sread.get("tone") or "neutral"
            want = "bull" if x.get("direction") == "up" else "bear"
            conflict = tone in ("bull", "bear") and tone != want
            aligned = tone == want
            pcr = st.get("pcr_oi")
            oc.update({
                "tone": tone, "label": sread.get("label") or "期权结构中性",
                "pcr": pcr, "conflict": conflict, "aligned": aligned,
                "text": (sread.get("text") or "")[:120],
                "note": ("期权结构方向与本次信号相反（" + (sread.get("label") or "")
                         + (f"，PCR {pcr}" if pcr is not None else "") + "），已降权，谨慎参与或等结构转向"
                         if conflict else
                         ("期权结构同向（" + (sread.get("label") or "")
                          + (f"，PCR {pcr}" if pcr is not None else "") + "）"
                          if aligned else "期权结构中性，不构成方向确认")),
            })
            if conflict:
                x["score"] = round(max(0, float(x.get("score", 0)) - 8), 1)
                x["risk_flags"] = ["⚠ " + oc["note"]] + list(x.get("risk_flags") or [])
            elif aligned:
                x["score"] = round(min(100, float(x.get("score", 0)) + 3), 1)
        else:
            oc["reason"] = opt.get("reason") or "无期权数据"
        x["option_check"] = oc
        # 外盘联动校验: 有对应外盘且方向与信号相反(尤其外盘转强/转弱) -> 扣分+风险提示；
        # 同向 -> 小幅加分；无对应外盘(苹果/红枣/鸡蛋等)不参与评分。
        try:
            ec = external.check_direction(x["symbol"], x.get("direction", "up"))
        except Exception as e:
            ec = {"available": False, "reason": f"外盘数据获取失败: {str(e)[:50]}"}
        x["ext_check"] = ec
        if ec.get("available"):
            if ec.get("conflict"):
                x["score"] = round(max(0, float(x.get("score", 0)) - 6), 1)
                x["risk_flags"] = ["⚠ " + (ec.get("note") or "外盘方向与本次信号相反")] + list(x.get("risk_flags") or [])
            elif ec.get("aligned"):
                x["score"] = round(min(100, float(x.get("score", 0)) + 2), 1)

    # 板块暴露: 同板块同向 >=2 个, 提示这只是同一个风险敞口
    exposure = {}
    for x in chosen[:limit]:
        s = exposure.setdefault(x.get("sector", "其他"), {"sector": x.get("sector", "其他"), "up": 0, "down": 0, "names": []})
        s[x.get("direction", "up")] = s.get(x.get("direction", "up"), 0) + 1
        s["names"].append(x["name"])
    exposure_list = []
    exposure_warnings = []
    for s in exposure.values():
        n = s["up"] + s["down"]
        exposure_list.append({"sector": s["sector"], "count": n, "up": s["up"], "down": s["down"], "names": s["names"]})
        if n >= 2 and (s["up"] == n or s["down"] == n):
            direction = "偏多" if s["up"] == n else "偏空"
            exposure_warnings.append(f"{s['sector']}有 {n} 个推荐同为{direction}（{'、'.join(s['names'])}），实际是一个风险敞口，注意总仓位。")
    exposure_list.sort(key=lambda s: -s["count"])

    ledger = {"added": 0, "skipped": 0, "total": 0}
    try:
        ledger = signals.record_recommendations(chosen[:limit])
    except Exception as e:
        ledger = {"added": 0, "skipped": 0, "total": 0, "error": str(e)[:80]}

    losers = sorted([p for p in profile.values() if p["count"] >= 3 and p["pnl"] < 0],
                     key=lambda p: p["pnl"])
    avoid = None
    if losers:
        p = losers[0]
        avoid = {
            "symbol": p["symbol"], "name": p["name"], "count": p["count"],
            "pnl": round(p["pnl"], 0), "win_rate": p["win_rate"],
            "text": f"你在此品种 {p['count']} 笔累计 {p['pnl']:.0f}、胜率 {p['win_rate']}%，明天不优先，先等结构重新确认。",
        }

    return {
        "items": chosen[:limit],
        "avoid": avoid,
        "exposure": exposure_list,
        "exposure_warnings": exposure_warnings,
        "ledger": ledger,
        "total_scanned": scan.get("total_scanned", 0),
        "scan_time": scan.get("scan_time", ""),
        "trade_count": len(trades),
        "activity_floor": ACTIVITY_FLOOR,
        "filtered_low_activity": len(all_low),
        "filtered_low_activity_items": low_act,
        "filtered_low_space": len(low_space_items),
        "filtered_low_space_items": low_space_items[:6],
        "space_floor": SPACE_FLOOR,
        "basis": "蓄势临界 + 趋势延续 + 入场时机 + 历史极值 + 个人复盘",
        "disclaimer": "观察清单不是买入信号：只按触发条件执行，条件不成立就放弃。",
    }
