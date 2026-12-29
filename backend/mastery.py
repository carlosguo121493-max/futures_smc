# -*- coding: utf-8 -*-
"""
交易者作战台: 把「顶级交易者的 7 个特点」落成可核对的模块, 不堆砌空卡片、不新造预测。

7 个特点 -> 落地接口:
  1. 全局布局   -> sector_panorama()  板块/产业链全景 + 大盘→板块→品种三级布局 + 风险簇提示
  2. 量化建模   -> decision() 里的证据强度评分(模块一致性/样本量/入场分), 显式标注非胜率预测
  3. 果断拍板   -> decision() 里的唯一动作 + "不做"清单 + 触发/证伪/目标
  4. 逆向推演   -> decision() 里的反向剧本(证伪价/反手方向/量度目标/认错信号) + 拥挤度警示
  5. 逐笔复盘   -> trade_audit()      每笔平仓匹配当日系统信号, 顺系统/逆系统/无信号对比
  6. 严控仓位   -> position_rules()   风控纪律(单笔风险预算/盈亏比门槛/连亏降档/单日熔断), 不算手数
  7. 拆解盘口   -> tape_structure()   成交量分布 POC/VAH/VAL + 筹码/止损带/期权墙/主动买卖代理

口径原则: 全部基于已拉取的日/分钟 K 线、期权持仓、交易与信号台账; 明确标注哪些是估算/代理,
不把统计当预测, 不编造真实盘口挂单或手数。
"""
from __future__ import annotations

import math
import re
import time
from typing import Dict, List, Optional

import numpy as np

from . import data, macro, recommend, review, signals, options, readiness


# ==================== 1. 全局布局: 板块全景 ====================
def sector_panorama() -> Dict:
    """大盘→板块→品种三级布局。复用 scan_market 的日缓存, 不重复拉行情。"""
    scan = macro.scan_market(0, 100)
    rows = scan.get("all_results") or []
    if not rows:
        return {"available": False, "reason": "扫描数据尚未就绪，请先执行一次市场扫描"}
    breadth = scan.get("breadth") or {}
    sectors: Dict[str, Dict] = {}
    for r in rows:
        sec = recommend._sector(r.get("symbol", ""))
        s = sectors.setdefault(sec, {
            "sector": sec, "count": 0, "up": 0, "down": 0, "sideways": 0,
            "ret_sum": 0.0, "money_sum": 0.0, "trending": 0, "rows": [],
        })
        d = r.get("direction", "sideways")
        s["count"] += 1
        s["up" if d == "up" else ("down" if d == "down" else "sideways")] += 1
        s["ret_sum"] += float(r.get("ret_1w") or 0)
        ff = (r.get("fundflow") or {}).get("d7") or {}
        s["money_sum"] += float(ff.get("net_yi") or 0)
        if (r.get("clarity") or 0) >= 55:
            s["trending"] += 1
        s["rows"].append({
            "symbol": r.get("symbol"), "name": r.get("name"), "direction": d,
            "clarity": r.get("clarity"), "ret_1w": r.get("ret_1w"),
            "money": float(ff.get("net_yi") or 0), "trade": r.get("trade"),
        })
    # 全市场平均趋势度(基准): 用于衡量各板块相对大盘的趋势强弱差
    all_clarity = [float(r.get("clarity") or 0) for r in rows]
    market_clarity = round(sum(all_clarity) / len(all_clarity), 1) if all_clarity else 0.0
    out = []
    for sec, s in sectors.items():
        rs = s["rows"]
        up, down = s["up"], s["down"]
        dir_cnt = up + down
        bias = "偏多" if up > down * 1.5 and up >= 2 else ("偏空" if down > up * 1.5 and down >= 2 else "分化/震荡")
        # 同向拥挤度: 板块内同向占比越高, 越是「一个宏观押注」, 需防集体回撤
        crowd = round(max(up, down) / dir_cnt * 100, 1) if dir_cnt else 0.0
        avg_ret = round(s["ret_sum"] / s["count"], 2)
        avg_clarity = round(sum(float(x["clarity"] or 0) for x in rs) / max(1, len(rs)), 1)
        # 趋势强度(0~100): 平均趋势度 40% + 方向一致性 35% + 1周涨跌幅度 25%(幅度越大趋势越有动能)
        strength = int(round(avg_clarity * 0.40 + crowd * 0.35 + min(100, abs(avg_ret) * 20) * 0.25))
        strength = max(0, min(100, strength))
        # 带符号的方向强度: 偏多为正、偏空为负、分化记 0, 用于「按方向和强度」排名
        dir_score = strength if bias == "偏多" else (-strength if bias == "偏空" else 0)
        rs_sorted = sorted(rs, key=lambda x: (x["clarity"] or 0), reverse=True)
        rs_ret = sorted(rs, key=lambda x: (x["ret_1w"] or 0), reverse=True)
        out.append({
            "sector": sec, "count": s["count"], "up": up, "down": down, "sideways": s["sideways"],
            "bias": bias, "crowd": crowd,
            "avg_ret_1w": avg_ret,
            "money_7d": round(s["money_sum"], 2),
            "trending": s["trending"],
            "avg_clarity": avg_clarity,
            "strength": strength,
            "dir_score": dir_score,
            "gap_market": round(avg_clarity - market_clarity, 1),
            # 板块内全部标的: 按趋势强度(clarity)降序, 供弹窗按方向/强度排名查看并点击跳转
            "members": [{"rank": i, "symbol": x["symbol"], "name": x["name"],
                         "direction": x["direction"], "clarity": x["clarity"],
                         "ret_1w": x["ret_1w"], "money": x["money"]}
                        for i, x in enumerate(sorted(rs, key=lambda y: (y["clarity"] or 0), reverse=True), 1)],
            "leaders": [{"name": x["name"], "symbol": x["symbol"], "ret_1w": x["ret_1w"],
                         "clarity": x["clarity"]} for x in rs_ret[:3]],
            "laggards": [{"name": x["name"], "symbol": x["symbol"], "ret_1w": x["ret_1w"]}
                         for x in rs_ret[-2:]],
            "strongest": [{"name": x["name"], "symbol": x["symbol"], "clarity": x["clarity"]}
                          for x in rs_sorted[:3]],
        })
    # 卡片轨道按趋势明确品种数 + 涨跌分化度排序, 把最值得看的板块放前面
    out.sort(key=lambda x: (x["trending"], abs(x["avg_ret_1w"]), x["count"]), reverse=True)
    # 排名面板: 按绝对趋势强度降序(方向由 bias / dir_score 标示), 便于一眼看出谁趋势最明确
    ranking = sorted(out, key=lambda x: (x["strength"], x["crowd"], abs(x["avg_ret_1w"])), reverse=True)
    for i, x in enumerate(ranking, 1):
        x["rank"] = i
    # 风险簇提示: 同板块同向集中度 ≥75% 且品种≥3
    clusters = [f"{x['sector']}（{x['bias']}·同向 {x['crowd']:.0f}%）"
                for x in out if x["crowd"] >= 75 and x["count"] >= 3 and x["bias"] != "分化/震荡"]
    macro_line = (f"大盘{breadth.get('mood_cn', '情绪中性')}，涨 {breadth.get('up', 0)} / 跌 {breadth.get('down', 0)}"
                  if breadth.get("available") else "大盘广度待扫描")
    return {
        "available": True, "macro_line": macro_line,
        "total": len(rows), "scan_time": scan.get("scan_time"),
        "market_clarity": market_clarity,
        "sectors": out, "ranking": ranking, "clusters": clusters,
        "note": "全局布局: 先看大盘情绪→再看板块资金与同向拥挤→最后落到品种。同板块同向高度集中视为一个宏观押注，"
                "并非分散持仓；趋势强度 = 平均趋势度40% + 方向一致性35% + 1周涨跌动能25%，"
                "与大盘差值为板块平均趋势度减全市场均值；均为历史统计，不是预测。",
    }


# ==================== 通用: 关键价位与 ATR ====================
def _atr(bars: List[Dict], n: int = 14) -> float:
    if len(bars) < 2:
        return 0.0
    seg = bars[-(n + 1):]
    trs = []
    for i in range(1, len(seg)):
        h, l, pc = seg[i]["high"], seg[i]["low"], seg[i - 1]["close"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    return float(np.mean(trs)) if trs else 0.0


def _pivots(bars: List[Dict], lookback: int = 60) -> Dict:
    """近期摆动高低点 + 整数关口, 供证伪价/量度目标/止损带参考。"""
    seg = bars[-lookback:] if len(bars) > lookback else bars
    if not seg:
        return {"high": 0.0, "low": 0.0, "poc": 0.0}
    hi = max(b["high"] for b in seg)
    lo = min(b["low"] for b in seg)
    vp = readiness._volume_profile(bars)
    return {"high": float(hi), "low": float(lo), "poc": float(vp["poc"]) if vp else 0.0}


# ==================== 2/3/4/6. 拍板 · 量化建模 · 逆向推演 · 风控纪律 ====================
def _risk_rules(perf: Dict) -> Dict:
    """严控仓位: 只给风险预算与纪律档位, 不代算手数(仓位自行按资金管理)。"""
    total = perf.get("total", 0)
    win_rate = float(perf.get("win_rate") or 0)
    payoff = float(perf.get("payoff_ratio") or 0)
    avg_loss = abs(float(perf.get("avg_loss") or 0))
    max_dd = abs(float(perf.get("max_drawdown") or 0))
    cum = perf.get("cumulative") or []
    # 当前连亏
    streak = 0
    for p in reversed(cum):
        if p < 0:
            streak += 1
        else:
            break
    # 盈亏平衡所需最低胜率: 1/(1+盈亏比)
    be_wr = round(100 / (1 + payoff), 1) if payoff > 0 else None
    # 当前胜率下不亏钱所需最低盈亏比: (1-win_rate)/win_rate
    need_rr = round((100 - win_rate) / win_rate, 2) if 0 < win_rate < 100 else None
    # 单笔风险预算: 以近期平均亏损为 1R 参照, 单笔最大亏损不超过 1R
    one_r = round(avg_loss, 2) if avg_loss > 0 else None
    # 档位: 连亏≥3 或 回撤≥2R → 暂停/减半
    if total == 0:
        tier, tier_cn, apply_cn = "none", "无交易样本", "先按固定小风险试单，累计 20 笔后再用历史绩效校准"
    elif streak >= 3 or (one_r and max_dd >= 3 * one_r):
        tier, tier_cn, apply_cn = "halt", "暂停/休整", f"当前连亏 {streak} 笔、累计回撤 {max_dd:.0f}，先停手复盘，不急于翻本"
    elif streak >= 2 or (one_r and max_dd >= 2 * one_r):
        tier, tier_cn, apply_cn = "half", "风险减半", f"连亏 {streak} 笔或回撤偏大，单笔风险预算减半，等一笔符合纪律的赢单再恢复"
    else:
        tier, tier_cn, apply_cn = "normal", "正常档", "按单笔风险预算执行，止损先设、盈亏比不达标不做"
    return {
        "available": True, "tier": tier, "tier_cn": tier_cn, "apply": apply_cn,
        "total": total, "win_rate": win_rate, "payoff_ratio": payoff,
        "max_drawdown": round(max_dd, 2), "loss_streak": streak,
        "break_even_win_rate": be_wr, "needed_rr": need_rr, "one_r": one_r,
        "rules": [
            "单笔最大亏损 ≤ 1R（近期平均亏损）为上限，止损先设好再进场",
            f"盈亏平衡需胜率 {be_wr}%（按当前盈亏比 {payoff}）" if be_wr else "样本不足，暂不估算盈亏平衡胜率",
            f"按当前胜率 {win_rate}%，盈亏比须 ≥ {need_rr} 才不亏" if need_rr else "样本不足，暂不估算最低盈亏比",
            "单日累计亏损达 2R 当日停手，不连续加仓摊平",
            "手数自行按账户资金与合约乘数换算，本模块只给风险预算与纪律，不代算手数",
        ],
    }


def decision(symbol: str, name: str = "", period: str = "daily", limit: int = 240,
             votes: Optional[Dict] = None) -> Dict:
    """
    果断拍板 + 量化建模(证据强度) + 逆向推演(反向剧本/拥挤度) + 严控仓位。
    votes: 前端总闸 12 模块的方向投票 {key: {text, tone}}, 用于证据强度与一致性; 可省略。
    """
    if (symbol or "").strip().upper() == "MARKET":
        return {"available": False, "reason": "大盘指数仅做日线趋势分析，不适用单笔拍板与仓位纪律"}
    bars = data.get_bars(symbol, period, limit)
    if not bars or len(bars) < 30:
        return {"available": False, "reason": "K线不足，暂无法生成拍板"}
    last = float(bars[-1]["close"])
    atr = _atr(bars)
    piv = _pivots(bars)
    # 直接复用入场体检(同套六维), 取得客观方向/入场/止损/目标/盈亏比
    s = None
    c = None
    try:
        from . import smc as _smc, chan as _chan, entry as _entry
        d240 = bars[-240:]
        s = _smc.analyze(d240)
        c = _chan.analyze(d240)
        combined = round((s.get("score", 0) + c.get("score", 0)) / 2)
        bias = "偏多" if combined > 20 else ("偏空" if combined < -20 else "震荡")
        ev_long = _entry.evaluate_entry({
            "direction": "long", "symbol": symbol, "price": last, "smc": s, "chan": c,
            "combined": {"score": combined, "bias": bias}, "bars": d240[-30:],
        })
        ev_short = _entry.evaluate_entry({
            "direction": "short", "symbol": symbol, "price": last, "smc": s, "chan": c,
            "combined": {"score": combined, "bias": bias}, "bars": d240[-30:],
        })
    except Exception as e:
        return {"available": False, "reason": f"入场评估失败: {str(e)[:60]}"}
    cand = []
    for d, ev in (("做多", ev_long), ("做空", ev_short)):
        if ev.get("available") and (ev.get("plan") or {}).get("rr"):
            cand.append((d, ev))
    # 拍板: 只有一侧 go/caution 且盈亏比≥1.5 才给方向, 否则观望/等回调; 两侧都达标也观望
    good = [(d, ev) for d, ev in cand
            if ev.get("verdict") in ("go", "caution") and float((ev.get("plan") or {}).get("rr") or 0) >= 1.5]
    no_do = []
    if not good:
        action, action_cn = "wait", "观望 · 等确认"
        no_do.append("入场体检未同时满足质量与盈亏比 ≥1.5，不站队")
    elif len(good) == 2:
        action, action_cn = "wait", "观望 · 多空都达标但方向冲突"
        no_do.append("多空两侧体检均达标，说明位置尴尬，不强行选边")
    else:
        d, ev = good[0]
        action = "long" if d == "做多" else "short"
        action_cn = f"{d} · {'可入' if ev.get('verdict') == 'go' else '轻仓/严止损'}"
        no_do.append(f"跌破/突破证伪价立即认错，不扛单、不摊平")
    plan = (good[0][1].get("plan") if len(good) == 1 else None) or {}
    direction_cn = "做多" if action == "long" else ("做空" if action == "short" else "观望")
    # 证伪价 / 目标: 优先用入场体检方案, 否则用 ATR 围绕现价给参考
    entry_p = float(plan.get("entry") or last)
    stop_p = float(plan.get("stop") or 0)
    target_p = float(plan.get("target") or 0)
    if not stop_p:
        stop_p = round(entry_p - 1.5 * atr, 2) if action == "long" else (round(entry_p + 1.5 * atr, 2) if action == "short" else round(piv["low"], 2))
    if not target_p:
        target_p = round(entry_p + 2.5 * atr, 2) if action == "long" else (round(entry_p - 2.5 * atr, 2) if action == "short" else round(piv["high"], 2))
    rr = round(abs(target_p - entry_p) / abs(entry_p - stop_p), 2) if abs(entry_p - stop_p) > 0 else 0

    # --- 量化建模: 证据强度(0-100), 是"证据充分度/一致性"不是胜率预测 ---
    v = votes or {}
    dirs = []
    for k, item in v.items():
        if not isinstance(item, dict) or not item.get("text"):
            continue
        if k in ("readiness", "opt"):
            dirs.append("unclear")
        elif item.get("tone") == "up":
            dirs.append("up")
        elif item.get("tone") == "down":
            dirs.append("down")
        elif item.get("tone") == "warn":
            dirs.append("unclear")
        else:
            dirs.append("flat")
    loaded = len(dirs)
    ups, downs = dirs.count("up"), dirs.count("down")
    unclears = dirs.count("unclear")
    agree = max(ups, downs)
    # 证据强度 = 加载覆盖(40) + 方向一致性(35) + 方向明确度(25)
    coverage = min(40, loaded / 12 * 40)
    consistency = (agree / loaded * 35) if loaded else 0
    clarity_pt = 25 if (ups and not downs) or (downs and not ups) else (10 if agree else 0)
    evidence = int(round(coverage + consistency + clarity_pt))
    if loaded == 0:
        evidence, evidence_cn = 0, "总闸未加载"
    elif evidence >= 75:
        evidence_cn = "证据较充分"
    elif evidence >= 50:
        evidence_cn = "证据中等"
    else:
        evidence_cn = "证据偏薄"

    # --- 逆向推演: 拥挤度警示 + 反向剧本 ---
    rsi = None
    try:
        closes = np.array([b["close"] for b in bars[-100:]], dtype=float)
        diff = np.diff(closes)
        up_ = np.where(diff > 0, diff, 0.0)
        dn_ = np.where(diff < 0, -diff, 0.0)
        ru = float(np.mean(up_[-14:])) if len(up_) >= 14 else 0.0
        rd = float(np.mean(dn_[-14:])) if len(dn_) >= 14 else 0.0
        rsi = round(100 * ru / (ru + rd), 1) if (ru + rd) > 0 else 50.0
    except Exception:
        pass
    hist_hi = float(max(b["high"] for b in bars[-750:])) if bars else last
    hist_lo = float(min(b["low"] for b in bars[-750:])) if bars else last
    hist_pos = round((last - hist_lo) / (hist_hi - hist_lo) * 100, 1) if hist_hi > hist_lo else 50.0
    crowd_flags = []
    if loaded >= 6 and agree / loaded >= 0.75 and unclears <= 2:
        crowd_flags.append(f"总闸 {loaded} 模块中 {agree} 个同向、冲突少，观点高度一致")
    if rsi is not None and (rsi >= 75 or rsi <= 25):
        crowd_flags.append(f"RSI14 = {rsi}，处于{'超买' if rsi >= 75 else '超卖'}极值")
    if hist_pos >= 90 or hist_pos <= 10:
        crowd_flags.append(f"价格位于近 3 年区间 {hist_pos:.0f}% 分位，贴近{'高位' if hist_pos >= 90 else '低位'}")
    crowd_level = "高" if len(crowd_flags) >= 2 else ("中" if crowd_flags else "低")
    crowd_tip = ("一致性越高越要反着想：先问「如果被扫，止损堆在谁那一侧」"
                 "（见盘口拆解的止损带），方向一致不等于不会反向挤压。"
                 if crowd_level != "低" else "未见明显拥挤信号，仍须先设证伪价。")

    # 反向剧本: 主判断被证伪后的反手方向、量度目标、认错信号
    if action == "long":
        reverse_dir, reverse_target = "转做空/离场", round(stop_p - abs(entry_p - stop_p), 2)
        invalidation = f"跌破证伪价 {stop_p}（入场体检止损 / 结构支撑）"
    elif action == "short":
        reverse_dir, reverse_target = "转做多/离场", round(stop_p + abs(entry_p - stop_p), 2)
        invalidation = f"上破证伪价 {stop_p}（入场体检止损 / 结构阻力）"
    else:
        reverse_dir, reverse_target = "维持观望", None
        invalidation = f"下破 {piv['low']} 转空、上破 {piv['high']} 转多（现价 {last}）"
    wrong_signals = [
        "放量反向吞没（触发突变板块的反向吞没历史概率）",
        f"价格反向脱离 POC {piv['poc']} 且持仓不跟",
    ]
    no_do.append("逆势加仓、亏损后摊平成本、无止损不止盈")
    # 与总闸多数方向对照: 总闸=唯一结论, 拍板来自入场体检; 方向相反时必须真正降级为观望
    gate_bias = "偏多" if ups > downs else ("偏空" if downs > ups else "震荡/不清")
    conflict = None
    alt = None
    if action in ("long", "short") and loaded >= 4:
        # 总闸明确反向, 或总闸本身多空对撞(观望), 都不允许拍板顶层直接站队
        opposite = (action == "long" and (gate_bias == "偏空" or (ups and downs))) or \
                   (action == "short" and (gate_bias == "偏多" or (ups and downs)))
        if opposite:
            alt = {
                "direction_cn": direction_cn, "action_cn": action_cn,
                "score": good[0][1].get("score"), "quality_cn": good[0][1].get("verdict_cn"),
                "entry": round(entry_p, 2), "stop": round(stop_p, 2),
                "target": round(target_p, 2), "rr": rr,
            }
            gate_clash = ("总闸观望（多空对撞）" if (ups and downs)
                          else f"总闸{gate_bias}（{ups}多/{downs}空）")
            conflict = (f"拍板{alt['direction_cn']}与{gate_clash}不一致 → "
                        "按「总闸=唯一结论」已降级为观望，仅保留该方向作备选")
            action, action_cn = "wait", "观望 · 与总闸方向冲突"
            direction_cn = "观望"
            no_do.append(f"{gate_clash}时不做{alt['direction_cn']}，等总闸转向或回到同向再考虑")
    return {
        "available": True, "symbol": symbol, "name": name, "price": last, "atr": round(atr, 2),
        "decision": {
            "action": action, "action_cn": action_cn, "direction_cn": direction_cn,
            "entry": round(entry_p, 2), "stop": round(stop_p, 2), "target": round(target_p, 2),
            "rr": rr, "quality": (good[0][1].get("score") if len(good) == 1 else None),
            "quality_cn": (good[0][1].get("verdict_cn") if len(good) == 1 else None),
            "alt": alt,
            "no_do": no_do,
            "reason": (f"入场体检{alt['direction_cn']} {alt['score']} 分（{alt['quality_cn']}），盈亏比 {alt['rr']}；"
                       f"但{gate_clash if alt else ''}，按纪律降级为观望，仅保留为备选" if alt else
                       (f"入场体检 {good[0][1].get('score')} 分（{good[0][1].get('verdict_cn')}），"
                        f"盈亏比 {rr}，{action_cn}" if len(good) == 1 else
                        "入场质量或盈亏比未同时达标，按纪律不站队，等结构/位置更清晰")),
        },
        # 弹窗 K 线价位标注用的结构化价位(均为历史统计参考, 非预测)
        "levels": {
            "current": round(last, 2), "entry": round(entry_p, 2),
            "stop": round(stop_p, 2), "target": round(target_p, 2),
            "poc": round(float(piv["poc"]), 2) if piv.get("poc") else None,
            "swing_high": round(float(piv["high"]), 2) if piv.get("high") else None,
            "swing_low": round(float(piv["low"]), 2) if piv.get("low") else None,
            "reverse_target": round(float(reverse_target), 2) if reverse_target is not None else None,
            "hist_high": round(hist_hi, 2), "hist_low": round(hist_lo, 2), "hist_pos": hist_pos,
        },
        "evidence": {
            "score": evidence, "label": evidence_cn, "loaded": loaded, "gate_bias": gate_bias, "conflict": conflict,
            "agree": agree, "unclear": unclears,
            "note": "证据强度=模块覆盖×40 + 方向一致性×35 + 方向明确度×25，衡量证据充分与一致程度，不是胜率预测。",
        },
        "contrarian": {
            "crowd_level": crowd_level, "flags": crowd_flags, "tip": crowd_tip,
            "invalidation": invalidation, "reverse_dir": reverse_dir,
            "reverse_target": reverse_target, "wrong_signals": wrong_signals,
            "note": "逆向推演: 先想清楚「主判断错了怎么办」，再决定要不要进；反向剧本是纪律预案，不是反向预测。",
        },
        "risk": _risk_rules(review.analyze_performance()),
        "note": "本模块把全局/量化/拍板/逆向/仓位纪律收成一份执行清单；所有结论均为历史统计与规则，不构成投资建议。",
    }


# ==================== 7. 拆解盘口(代理视图) ====================
def _oi_zone(vals, oik, driftk, idxs) -> Dict:
    """单个价位区间的换手性质: 每100手换手对应的净增仓手数 → 建仓/出清/换手。"""
    ks = [k for k in idxs if 0 <= k < len(vals)]
    v = float(sum(vals[k] for k in ks))
    o = float(sum(oik[k] for k in ks))
    d = float(sum(driftk[k] for k in ks))
    ratio = (o / v * 100.0) if v > 0 else 0.0   # 每100手换手里净增(减)仓手数
    if ratio >= 0.5:
        kind, tag = "build", "建仓"
        side = "多头增仓" if d > 0 else ("空头增仓" if d < 0 else "双向增仓")
    elif ratio <= -0.5:
        kind, tag = "clear", "出清"
        side = "空头回补" if d > 0 else ("多头平仓" if d < 0 else "双向减仓")
    else:
        kind, tag = "churn", "换手"
        side = "多空换手 / 移仓"
    return {"oi": int(round(o)), "ratio": round(ratio, 2), "kind": kind, "tag": tag, "side": side}


def _oi_positioning(vals, oik, driftk, va_bins, poc_i, poc, val, vah, window, net_oi, net_pct, base_ratio) -> Dict:
    """用K线持仓量变化(ΔOI)估算高换手区是建仓还是出清(非逐笔持仓)。"""
    v = float(vals.sum())
    if v <= 0:
        return {"available": False, "note": "无成交量数据，无法估算建仓/出清"}
    poc_zone = _oi_zone(vals, oik, driftk, range(poc_i - 2, poc_i + 3))
    va_zone = _oi_zone(vals, oik, driftk, va_bins or range(poc_i - 2, poc_i + 3))
    return {
        "available": True,
        "window": window,
        "net_oi": int(round(net_oi)),
        "net_oi_pct": round(net_pct, 2),
        "base_ratio": round(base_ratio, 2),
        "poc": {**poc_zone, "price": poc},
        "va": {**va_zone, "val": val, "vah": vah},
        "note": "建仓/出清按每根K线持仓变化ΔOI按价格区间摊分到换手柱估算：每100手换手净增仓≥0.5手记建仓、≤-0.5手记出清，其余记换手；同一根K线内开仓平仓无法拆分，仅为代理。",
    }


def _short_trend(bars: List[Dict], n: int = 5) -> Dict:
    """近 n 根收盘方向, 给路况图的小车加方向性。"""
    if not bars or len(bars) <= n:
        return {"dir": "flat", "chg_pct": 0.0, "bars": n, "arrow": "→", "text": "数据不足"}
    a = float(bars[-n - 1].get("close") or 0)
    b = float(bars[-1].get("close") or 0)
    chg = ((b - a) / a * 100.0) if a else 0.0
    d = "up" if chg > 0.05 else ("down" if chg < -0.05 else "flat")
    word = "向上" if d == "up" else ("向下" if d == "down" else "横盘")
    arrow = "▲" if d == "up" else ("▼" if d == "down" else "→")
    return {"dir": d, "chg_pct": round(chg, 2), "bars": n, "arrow": arrow,
            "word": word, "text": f"近{n}根 {chg:+.2f}%（{word}）"}

def tape_structure(symbol: str, name: str = "", period: str = "daily", limit: int = 240) -> Dict:
    """盘口结构代理: 明确标注非真实五档/逐笔挂单, 全部为 K 线与期权持仓估算。"""
    if (symbol or "").strip().upper() == "MARKET":
        return {"available": False, "reason": "大盘指数无成交量/持仓/盘口数据"}
    bars = data.get_bars(symbol, period, limit)
    if not bars or len(bars) < 20:
        return {"available": False, "reason": "K线不足，暂无法拆解盘口结构"}
    last = float(bars[-1]["close"])
    atr = _atr(bars)
    # 成交量分布 POC / VAH / VAL (70% 成交量区间)
    seg = bars[-60:]
    lo = min(b["low"] for b in seg)
    hi = max(b["high"] for b in seg)
    bins = 40
    step = (hi - lo) / bins if hi > lo else 1.0
    vals = np.zeros(bins, dtype=float)
    volk = np.zeros(bins, dtype=float)     # 不加固权系数的原始换手, 与持仓变化同口径
    oik = np.zeros(bins, dtype=float)      # 按价位摊分的净持仓变化(ΔOI), 用于区分建仓/出清
    driftk = np.zeros(bins, dtype=float)   # 同位价上的价格漂移(只取符号), 判断多空方向
    prev_hold = float(bars[-61].get("hold") or 0) if len(bars) > 60 else 0.0
    prev_close = float(bars[-61].get("close") or 0) if len(bars) > 60 else 0.0
    for i, b in enumerate(seg):
        vol = float(b.get("volume") or 0)
        hold = float(b.get("hold") or 0)
        close_i = float(b.get("close") or 0)
        do = (hold - prev_hold) if (hold > 0 and prev_hold > 0) else 0.0
        dp = (close_i - prev_close) if (close_i > 0 and prev_close > 0) else 0.0
        if hold > 0:
            prev_hold = hold
        if close_i > 0:
            prev_close = close_i
        if vol <= 0:
            continue
        k1 = max(0, int((b["low"] - lo) / step))
        k2 = min(bins - 1, int((b["high"] - lo) / step))
        w = 0.4 + 0.6 * (i / max(1, len(seg) - 1))
        share = vol * w / (k2 - k1 + 1)
        raw_share = vol / (k2 - k1 + 1)
        do_share = do / (k2 - k1 + 1)
        dp_share = dp / (k2 - k1 + 1)
        for k in range(k1, k2 + 1):
            vals[k] += share
            volk[k] += raw_share
            oik[k] += do_share
            driftk[k] += dp_share
    tot = float(vals.sum())
    profile = []
    pick = []
    if tot > 0:
        sm = np.convolve(vals, np.ones(3) / 3, mode="same")
        poc_i = int(np.argmax(sm))
        poc = lo + (poc_i + 0.5) * step
        order = np.argsort(sm)[::-1]
        acc, pick = 0.0, []
        for idx in order:
            pick.append(int(idx))
            acc += sm[idx]
            if acc >= 0.7 * float(sm.sum()):
                break
        vah = lo + (max(pick) + 0.5) * step
        val = lo + (min(pick) + 0.5) * step
        profit = float(vals[:poc_i + 1].sum() / tot * 100)
        for k in range(bins):
            profile.append({"price": round(lo + (k + 0.5) * step, 2), "vol": round(float(sm[k]) / float(sm.max()) * 100, 1)})
    else:
        poc = vah = val = last
        profit = 50.0
    # 换手性质(估算): 把每根K线的持仓变化ΔOI按价格区间摊到换手柱上, 区分建仓/出清/换手
    hold0 = float(bars[-61].get("hold") or 0) if len(bars) > 60 else float(seg[0].get("hold") or 0)
    hold1 = float(seg[-1].get("hold") or 0)
    net_oi = float(oik.sum())
    raw_tot = float(volk.sum())
    positioning = _oi_positioning(
        volk, oik, driftk, pick, int(np.argmax(np.convolve(vals, np.ones(3) / 3, mode="same"))) if tot > 0 else bins // 2,
        poc=poc, val=val, vah=vah, window=len(seg), net_oi=net_oi,
        net_pct=((hold1 - hold0) / hold0 * 100.0) if (hold0 > 0 and hold1 > 0) else 0.0,
        base_ratio=(net_oi / raw_tot * 100.0) if raw_tot > 0 else 0.0,
    )
    trend = _short_trend(bars, 5)
    # 止损单聚集带(估算): 近20根摆动高低 + 0.4ATR, 并以现价 ±2.5ATR 限幅, 避免远期极值把带子拉得过远
    piv = _pivots(bars, 20)
    cap = 2.5 * atr
    stop_up = round(min(piv["high"] + 0.4 * atr, last + cap), 2)
    stop_dn = round(max(piv["low"] - 0.4 * atr, last - cap), 2)
    step_int = 10 ** max(0, int(math.log10(max(last, 1))) - 1)
    round_up = math.ceil((stop_up + 0.2 * atr) / step_int) * step_int
    round_dn = math.floor((stop_dn - 0.2 * atr) / step_int) * step_int
    # 主动买卖压力代理: 近20根收盘位置加权
    recent = bars[-20:]
    buy = sell = 0.0
    for b in recent:
        rng = b["high"] - b["low"]
        pos = (b["close"] - b["low"]) / rng if rng > 0 else 0.5
        w = float(b.get("volume") or 1) or 1
        buy += pos * w
        sell += (1 - pos) * w
    buy_pct = round(buy / (buy + sell) * 100, 1) if (buy + sell) > 0 else 50.0
    # 期权持仓墙(若有)
    walls = {"available": False, "reason": "无期权数据"}
    try:
        o = options.analyze_options(symbol, name, price=last)
        if o.get("available"):
            ws = o.get("walls") or []
            walls = {"available": True, "call": [x for x in ws if "call" in str(x).lower() or x.get("type") == "call"][:3],
                     "put": [x for x in ws if "put" in str(x).lower() or x.get("type") == "put"][:3],
                     "raw": ws[:6]}
    except Exception:
        pass
    val, vah, poc = round(val, 2), round(vah, 2), round(poc, 2)
    lines = [
        f"现价 {last} 相对价值区下沿 {val} / 上沿 {vah}："
        + ("位于价值区上方，远离密集成本" if last > vah else ("位于价值区下方" if last < val else "处于价值区内部，多空成本交织")),
        f"近60根筹码约 {profit:.0f}% 位于现价下方（获利盘），{100 - profit:.0f}% 在上方（套牢盘）",
        f"主动买卖代理 {buy_pct:.0f}% 偏{'买' if buy_pct >= 50 else '卖'}（近20根收盘位置×成交量加权）",
        f"上方空头止损估算带 {stop_up}（整数关口 {round_up}）、下方多头止损估算带 {stop_dn}（关口 {round_dn}），基于近20根摆动高低±0.4ATR并以现价±2.5ATR限幅，突破易触发挤压",
    ]
    return {
        "available": True, "symbol": symbol, "name": name, "price": last,
        "profile": profile,
        "value_area": {"poc": round(poc, 2), "vah": round(vah, 2), "val": round(val, 2)},
        "chips": {"profit_pct": round(profit, 1), "trap_pct": round(100 - profit, 1)},
        "stops": {"up": stop_up, "down": stop_dn, "round_up": round_up, "round_dn": round_dn},
        "pressure": {"buy_pct": buy_pct, "sell_pct": round(100 - buy_pct, 1)},
        "walls": walls, "lines": lines,
        "positioning": positioning, "trend": trend,
        "disclaimer": "盘口结构代理: 基于日/分钟K线成交量分布、摆动高低点、整数关口与期权持仓估算，"
                      "不是交易所真实五档/逐笔挂单，仅作成本区与止损拥挤度参考，不构成投资建议。",
    }


def absorption_proxy(bars: List[Dict]) -> Dict:
    """推进效率 / 吸收预警（分钟线估算代理，非逐笔订单流）。

    借鉴订单流「同样时间里主动买量变大、价格却推不动」的思路：
      · 近 12 根分前后两半，比较单位成交量推进幅度 Σ|开收差| / Σ成交量，
        量能未降而推进效率明显衰减 → 前进方向被对面吸收；
      · 近 10 根中「放量(≥1.2×均量)但实体推进 ≤0.3×ATR」的滞涨 K 计数，
        分阳线（上方抛压吸收）与阴线（下方买盘承接）。
    """
    if not bars or len(bars) < 16:
        return {"available": False, "note": "分钟线数据不足，无法计算推进效率"}
    o = [float(b.get("open") or 0) for b in bars]
    c = [float(b.get("close") or 0) for b in bars]
    h = [float(b.get("high") or 0) for b in bars]
    l = [float(b.get("low") or 0) for b in bars]
    v = [float(b.get("volume") or 0) for b in bars]
    tr = [max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])) for i in range(1, len(bars))]
    atr = sum(tr[-20:]) / len(tr[-20:]) if tr else 0.0
    vol_ma = sum(v[-24:]) / len(v[-24:]) if len(v) >= 24 else sum(v) / len(v)
    a, b = bars[-12:-6], bars[-6:]
    va = sum(v[-12:-6]); vb = sum(v[-6:])
    pa = sum(abs(c[i] - o[i]) for i in range(len(bars) - 12, len(bars) - 6))
    pb = sum(abs(c[i] - o[i]) for i in range(len(bars) - 6, len(bars)))
    if va <= 0 or vb <= 0 or atr <= 0:
        return {"available": False, "note": "成交量/波动数据不足，无法计算推进效率"}
    eff_a, eff_b = pa / va, pb / vb
    eff_ratio = round(eff_b / eff_a, 2)
    vol_ratio = round(vb / va, 2)
    stall_up = stall_dn = 0
    for i in range(len(bars) - 10, len(bars)):
        if v[i] >= 1.2 * vol_ma and abs(c[i] - o[i]) <= 0.3 * atr:
            if c[i] >= o[i]:
                stall_up += 1
            else:
                stall_dn += 1
    stall = stall_up + stall_dn
    absorbed = eff_ratio < 0.7 and (vol_ratio >= 0.9 or stall >= 2)
    level = "strong" if (eff_ratio < 0.5 and stall >= 3) else ("mild" if absorbed else "none")
    side = "上方抛压吸收" if stall_up > stall_dn else "下方买盘承接" if stall_dn > stall_up else "双向胶着"
    eff_cn = "推进效率衰减" if eff_ratio < 1 else "推进效率提升"
    note = (
        f"近12根分钟K：后6根量能为前6根的 {vol_ratio:.2f}×，单位量推进为前段的 {eff_ratio:.2f}×（{eff_cn}）；"
        f"放量滞涨 {stall}/10 根（阳 {stall_up} / 阴 {stall_dn}）→ "
        + (f"{side}，买/卖盘被对面承接，价格越来越难推进，突破/吞没类确认易失真"
           if absorbed else "量价推进基本同步，未见明显吸收")
    )
    return {
        "available": True,
        "eff_ratio": eff_ratio, "vol_ratio": vol_ratio,
        "stall_up": stall_up, "stall_dn": stall_dn, "stall_count": stall,
        "level": level, "side": side, "absorbed": absorbed, "note": note,
        "method": "推进效率=Σ|开收差|÷Σ成交量；放量滞涨=量≥1.2×均量且实体≤0.3×ATR。"
                  "基于分钟K线估算，非真实逐笔主动买卖/挂单，仅作信号降噪解读，不构成买卖建议。",
    }


# ==================== 5. 逐笔复盘: 决策对账 ====================
def _norm_root(sym: str, varieties: List[Dict]) -> str:
    v = recommend._root(sym, varieties)
    if v:
        return v["symbol"]
    # 兜底: 交易流水里的 "PVC2701"/"FU2703" 等, 用字母前缀去匹配品种中文名或搜索别名
    s = (sym or "").strip().upper()
    alpha = re.match(r"([A-Z]+)", s)
    if alpha:
        code = alpha.group(1)
        for vv in varieties:
            tokens = [str(vv.get("name", "")).upper()] + [t.upper() for t in str(vv.get("search", "")).split("|")]
            if code in tokens:
                return vv["symbol"]
    return re.sub(r"\d+$", "", s)


def trade_audit() -> Dict:
    """把每笔平仓交易匹配当日(或最近邻)系统信号, 对比顺系统/逆系统/无信号的绩效。"""
    trades = review.list_trades()
    if not trades:
        return {"available": False, "reason": "暂无交易记录，录入或导入平仓流水后可做决策对账"}
    varieties = data.list_varieties()
    sig_rows = signals._load()
    # 按 品种根代码+方向 建索引
    sig_idx: Dict[tuple, List[Dict]] = {}
    for r in sig_rows:
        root = _norm_root(r.get("symbol", ""), varieties)
        d = "long" if r.get("direction") == "up" else ("short" if r.get("direction") == "down" else r.get("direction"))
        sig_idx.setdefault((root, d), []).append(r)
    buckets = {"align": [], "against": [], "none": []}
    detail = []
    for t in trades:
        root = _norm_root(t.get("symbol", ""), varieties)
        from datetime import date as _date
        tdir = t.get("direction", "long")
        pnl = float(t.get("pnl") or 0)
        cand = sig_idx.get((root, tdir), []) + sig_idx.get((root, "short" if tdir == "long" else "long"), [])
        # 候选日期: 开仓日/平仓日都算(平仓流水常只有 close_time), 取与信号日最近的一条(≤5天)
        tdates = [str(t.get(k) or "")[:10] for k in ("open_time", "close_time") if t.get(k)]
        best, best_gap = None, 9999
        for r in cand:
            sd = str(r.get("created_date") or r.get("triggered_date") or "")[:10]
            if not sd or not tdates:
                continue
            try:
                s_d = _date.fromisoformat(sd)
                gap = min(abs((_date.fromisoformat(td) - s_d).days) for td in tdates)
                # 信号应早于或接近平仓日, 晚于平仓日太多降权
                if any(s_d > _date.fromisoformat(td) for td in tdates):
                    gap += 2
            except Exception:
                continue
            if gap <= 5 and gap < best_gap:
                best, best_gap = r, gap
        td = (t.get("open_time") or t.get("close_time") or "")[:10]
        if best is None:
            tag, tag_cn = "none", "无系统信号"
        else:
            sig_dir = "long" if best.get("direction") == "up" else "short"
            tag, tag_cn = ("align", "顺系统") if sig_dir == tdir else ("against", "逆系统")
        buckets[tag].append(pnl)
        detail.append({
            "symbol": t.get("symbol"), "direction": tdir, "open_time": td, "pnl": round(pnl, 2),
            "tag": tag, "tag_cn": tag_cn,
            "signal": (f"{best.get('tag', '')} · {best.get('direction_cn') or ('做多' if best.get('direction') == 'up' else '做空')}"
                       f" · 评分 {best.get('score')}" if best else "—"),
            "signal_date": str(best.get("created_date") or "")[:10] if best else "",
            "note": t.get("note", ""),
        })
    def _stat(xs):
        if not xs:
            return {"count": 0, "win_rate": 0, "pnl": 0, "avg": 0}
        wins = sum(1 for x in xs if x > 0)
        return {"count": len(xs), "win_rate": round(wins / len(xs) * 100, 1),
                "pnl": round(sum(xs), 2), "avg": round(sum(xs) / len(xs), 2)}
    summary = {k: _stat(v) for k, v in buckets.items()}
    detail.sort(key=lambda x: x["open_time"] or "", reverse=True)
    align = summary["align"]
    against = summary["against"]
    diff = round(align["avg"] - against["avg"], 2) if align["count"] and against["count"] else None
    if align["count"] >= 3 and against["count"] >= 3:
        takeaway = (f"顺系统平均 {align['avg']} vs 逆系统平均 {against['avg']}，差 {diff:+.2f}；"
                    + ("按系统执行明显更优，减少临场逆系统单" if diff and diff > 0 else
                       "当前样本未体现顺系统优势，需结合止损与仓位纪律复核"))
    else:
        takeaway = "顺系统/逆系统样本均需 ≥3 笔才能比较；先积累对账样本，不急于下结论"
    return {
        "available": True, "total": len(trades), "summary": summary, "detail": detail[:60],
        "diff_avg": diff, "takeaway": takeaway,
        "note": "逐笔对账: 按「品种根代码 + 方向 + 开/平仓日前后5天」匹配信号台账；无系统信号不等于错，"
                "仅表示当时无推荐记录。统计为个人历史复盘，不构成投资建议。",
    }


# ==================== 8. 最佳推荐: 最确定性 × 利润最高 ====================
def best_pick(limit: int = 5) -> Dict:
    """从全市场扫描结果里挑「确定性高且利润空间足」的标的, 供点击跳到趋势分析看详情。
    复用 scan_market 的日缓存, 不额外请求网络。
    确定性 = 趋势明确度40% + 入场体检30% + 趋势延续15% + 活跃度15% (+资金同向±)
    利润   = 盈亏比45% + 历史剩余空间40% + 波动空间15%
    综合   = 确定性55% + 利润45%
    硬门槛过滤掉贴历史极值(空间<5%)、入场体检不足、盈亏比过低、流动性差的品种。
    全部为历史统计排序, 非预测、不构成投资建议。
    """
    scan = macro.scan_market(0, 100)
    rows = scan.get("all_results") or []
    if not rows:
        return {"available": False, "reason": "扫描数据尚未就绪，请先执行一次市场扫描"}
    cands = []
    for r in rows:
        t = r.get("trade") or {}
        if r.get("direction") not in ("up", "down"):
            continue
        if (r.get("activity") or 0) < 45:
            continue
        if (t.get("score") or 0) < 58:
            continue
        if (t.get("rr") or 0) < 1.5:
            continue
        space = r.get("hist_space")
        if space is None or float(space) < 5:
            continue
        clarity = float(r.get("clarity") or 0)
        entry = float(t.get("score") or 0)
        cont = float(r.get("continuity") or 0)
        act = float(r.get("activity") or 0)
        rr = float(t.get("rr") or 0)
        atr = float(r.get("atr_pct") or 0)
        d7 = (r.get("fundflow") or {}).get("d7") or {}
        want = "long" if r["direction"] == "up" else "short"
        align = 5 if d7.get("direction") == want else (-8 if d7.get("direction") else 0)
        cert = min(100.0, clarity * 0.40 + entry * 0.30 + cont * 0.15 + act * 0.15 + align)
        profit = (min(100.0, rr / 2.5 * 100) * 0.45
                  + min(100.0, float(space) / 25 * 100) * 0.40
                  + min(100.0, atr / 4 * 100) * 0.15)
        total = cert * 0.55 + profit * 0.45
        tags = []
        if clarity >= 75:
            tags.append("趋势明确")
        if rr >= 1.8:
            tags.append(f"盈亏比{rr:.2f}")
        if float(space) >= 20:
            tags.append(f"剩余空间{float(space):.0f}%")
        if align > 0:
            tags.append("资金同向")
        if act >= 75:
            tags.append("流动性好")
        cands.append({
            "symbol": r["symbol"], "name": r["name"], "exchange": r.get("exchange", ""),
            "direction": r["direction"], "direction_cn": r["direction_cn"],
            "price": r.get("price"), "score": round(total, 1),
            "certainty": round(cert, 1), "profit": round(profit, 1),
            "clarity": round(clarity, 1), "entry_score": round(entry, 1),
            "rr": rr, "hist_space": float(space), "activity": round(act, 1),
            "continuity": round(cont, 1), "atr_pct": round(atr, 2),
            "fund_dir": d7.get("direction"), "fund_align": align > 0,
            "tags": tags,
        })
    cands.sort(key=lambda x: (x["score"], x["certainty"]), reverse=True)
    n = max(1, min(limit, 10))
    picks = cands[:n]
    for i, x in enumerate(picks):
        x["rank"] = i + 1
    top = picks[0] if picks else None
    return {
        "available": True, "top": top, "picks": picks,
        "total": len(cands), "scan_time": scan.get("scan_time"),
        "criteria": "确定性(趋势明确40%+入场体检30%+延续15%+活跃15%+资金同向±) × 55% "
                    "+ 利润(盈亏比45%+历史剩余空间40%+波动15%) × 45%；"
                    "过滤入场体检<58、盈亏比<1.5、活跃度<45、距3年极值空间<5% 的品种",
        "note": "最佳推荐 = 当前扫描里「确定性 × 利润空间」综合分最高的标的，点击直达趋势分析看结构/拍板详情；"
                "均为历史统计排序，非涨跌预测，不构成投资建议。",
    }
