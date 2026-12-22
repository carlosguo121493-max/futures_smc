# -*- coding: utf-8 -*-
"""
复盘模块: 交易记录的持久化、统计分析与复盘报告生成。
数据存储为本地 JSON 文件, 图片存于 uploads 目录。
"""
from __future__ import annotations
import json
import os
import re
import uuid
from datetime import datetime
from typing import List, Dict, Optional
import numpy as np

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data")
UPLOAD_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "uploads")
TRADES_FILE = os.path.join(DATA_DIR, "trades.json")
os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(UPLOAD_DIR, exist_ok=True)


def _load_trades() -> List[Dict]:
    if not os.path.exists(TRADES_FILE):
        return []
    try:
        with open(TRADES_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []


def _save_trades(trades: List[Dict]):
    with open(TRADES_FILE, "w", encoding="utf-8") as f:
        json.dump(trades, f, ensure_ascii=False, indent=2)


def add_trade(data: Dict) -> Dict:
    """新增一笔交易记录。支持两种模式:
    - 完整模式: 有开/平仓价, 盈亏由价格差计算
    - 流水模式: 只带 pnl(APP平仓流水), 直接记录盈亏"""
    trades = _load_trades()
    trade = {
        "id": data.get("id") or uuid.uuid4().hex[:12],
        "symbol": data.get("symbol", ""),
        "direction": data.get("direction", "long"),  # long/short
        "open_time": data.get("open_time", ""),
        "close_time": data.get("close_time", ""),
        "open_price": float(data.get("open_price", 0) or 0),
        "close_price": float(data.get("close_price", 0) or 0),
        "qty": int(data.get("qty", 1) or 1),
        "fee": float(data.get("fee", 0) or 0),
        "image": data.get("image", ""),
        "note": data.get("note", ""),
        "tags": data.get("tags", []),
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    # 计算盈亏: 期货按点数*手数*合约乘数简化, 这里用价格差*数量, 乘数可在note标注
    multiplier = float(data.get("multiplier", 1) or 1)
    if data.get("pnl") is not None and not trade["close_price"] and not trade["open_price"]:
        # 流水模式: 直接用传入盈亏(逐笔), 可附盯市盈亏
        trade["mode"] = "pnl"
        trade["pnl"] = round(float(data["pnl"]), 2)
        if data.get("pnl_market") is not None:
            trade["pnl_market"] = round(float(data["pnl_market"]), 2)
        trade["return_pct"] = 0
    else:
        if trade["direction"] == "long":
            pnl = (trade["close_price"] - trade["open_price"]) * trade["qty"] * multiplier
        else:
            pnl = (trade["open_price"] - trade["close_price"]) * trade["qty"] * multiplier
        trade["pnl"] = round(pnl - trade["fee"], 2)
        trade["return_pct"] = round((pnl - trade["fee"]) / max(1, trade["open_price"] * trade["qty"] * multiplier) * 100, 2)
    trades.append(trade)
    _save_trades(trades)
    return trade


def batch_add_trades(items: List[Dict]) -> Dict:
    """批量导入(平仓流水等), 返回导入数量"""
    count = 0
    for data in items:
        add_trade(data)
        count += 1
    return {"imported": count}


def update_trade(trade_id: str, data: Dict) -> Optional[Dict]:
    trades = _load_trades()
    for i, t in enumerate(trades):
        if t["id"] == trade_id:
            merged = {**t, **data}
            merged["id"] = trade_id
            trades[i] = merged
            # 流水模式(无开平价): 保留原盈亏, 不按价格重算
            is_pnl_mode = t.get("mode") == "pnl" and not float(data.get("open_price") or 0) and not float(data.get("close_price") or 0)
            if is_pnl_mode:
                merged["mode"] = "pnl"
                new_pnl = data.get("pnl") if data.get("pnl") is not None else t.get("pnl", 0)
                merged["pnl"] = round(float(new_pnl), 2)
                if data.get("pnl_market") is not None:
                    merged["pnl_market"] = float(data["pnl_market"])
            else:
                # 重算盈亏
                multiplier = float(merged.get("multiplier", 1) or 1)
                if merged["direction"] == "long":
                    pnl = (float(merged["close_price"]) - float(merged["open_price"])) * int(merged["qty"]) * multiplier
                else:
                    pnl = (float(merged["open_price"]) - float(merged["close_price"])) * int(merged["qty"]) * multiplier
                merged["pnl"] = round(pnl - float(merged.get("fee", 0)), 2)
            trades[i] = merged
            _save_trades(trades)
            return merged
    return None


def delete_trade(trade_id: str) -> bool:
    trades = _load_trades()
    new = [t for t in trades if t["id"] != trade_id]
    if len(new) == len(trades):
        return False
    _save_trades(new)
    return True


def list_trades() -> List[Dict]:
    return _load_trades()


def analyze_performance(trades: List[Dict] = None) -> Dict:
    """交易绩效统计"""
    if trades is None:
        trades = _load_trades()
    if not trades:
        return {
            "total": 0, "win": 0, "loss": 0, "win_rate": 0,
            "total_pnl": 0, "avg_pnl": 0, "profit_factor": 0,
            "max_drawdown": 0, "avg_win": 0, "avg_loss": 0,
            "payoff_ratio": 0, "cumulative": [], "by_symbol": [],
        }
    pnls = [float(t.get("pnl", 0)) for t in trades]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p < 0]
    win_rate = len(wins) / len(pnls) * 100 if pnls else 0
    total_pnl = sum(pnls)
    gross_profit = sum(wins) if wins else 0
    gross_loss = abs(sum(losses)) if losses else 0
    profit_factor = gross_profit / gross_loss if gross_loss else (999 if gross_profit else 0)
    avg_win = sum(wins) / len(wins) if wins else 0
    avg_loss = abs(sum(losses) / len(losses)) if losses else 0
    payoff = avg_win / avg_loss if avg_loss else (999.0 if avg_win else 0)
    # 累计净值与最大回撤
    cum = np.cumsum(pnls)
    peak = np.maximum.accumulate(cum)
    dd = cum - peak
    max_dd = float(np.min(dd)) if len(dd) else 0
    # 按品种汇总
    by_symbol = {}
    for t in trades:
        sym = t.get("symbol", "未知")
        by_symbol.setdefault(sym, {"symbol": sym, "pnl": 0, "count": 0})
        by_symbol[sym]["pnl"] += float(t.get("pnl", 0))
        by_symbol[sym]["count"] += 1
    return {
        "total": len(trades),
        "win": len(wins), "loss": len(losses),
        "win_rate": round(win_rate, 1),
        "total_pnl": round(total_pnl, 2),
        "avg_pnl": round(np.mean(pnls), 2),
        "profit_factor": round(profit_factor, 2),
        "max_drawdown": round(max_dd, 2),
        "avg_win": round(avg_win, 2),
        "avg_loss": round(avg_loss, 2),
        "payoff_ratio": round(payoff, 2),
        "cumulative": [round(float(x), 2) for x in cum],
        "by_symbol": sorted(by_symbol.values(), key=lambda x: x["pnl"], reverse=True),
    }


def generate_report(trades: List[Dict] = None, include_diag: bool = True) -> str:
    """生成文字复盘报告"""
    perf = analyze_performance(trades)
    if perf["total"] == 0:
        return "暂无交易记录, 无法生成复盘报告。请先录入交易数据或上传成交记录。"
    lines = [
        f"# 交易复盘报告",
        f"",
        f"共记录 **{perf['total']}** 笔交易, 盈利 {perf['win']} 笔, 亏损 {perf['loss']} 笔, 胜率 **{perf['win_rate']}%**。",
        f"",
        f"## 核心指标",
        f"- 累计盈亏: **{perf['total_pnl']}**",
        f"- 平均每笔: {perf['avg_pnl']}",
        f"- 盈亏比: {perf['payoff_ratio']}",
        f"- 盈利因子: {perf['profit_factor']}",
        f"- 最大回撤: {perf['max_drawdown']}",
        f"",
        f"## 品种表现",
    ]
    for s in perf["by_symbol"]:
        lines.append(f"- {s['symbol']}: {s['pnl']} ({s['count']}笔)")
    lines += [
        f"",
        f"## 复盘建议",
    ]
    if perf["win_rate"] < 40:
        lines.append("- 胜率偏低, 建议提高入场信号质量, 减少无效交易。")
    if perf["loss"] > 0 and perf["payoff_ratio"] < 1:
        lines.append("- 盈亏比小于1, 建议让利润奔跑、及时止损, 避免小赚大亏。")
    if perf["max_drawdown"] < -perf["total_pnl"] * 0.5:
        lines.append("- 最大回撤较大, 建议控制单笔风险敞口, 严格设置止损。")
    if perf["profit_factor"] < 1:
        lines.append("- 盈利因子小于1, 整体策略处于亏损状态, 需要系统性地重新评估。")
    if len(lines) == len([l for l in lines if not l.startswith("- ")]) :
        lines.append("- 各项指标尚可, 继续保持纪律性, 并关注信号一致性。")
    # 错因诊断 + SMC/缠论改进建议
    diag = diagnose_errors(trades) if include_diag else {"available": False}
    if diag.get("available"):
        if diag.get("strengths"):
            lines += ["", "## 做得好的地方 · 请坚持"]
            for s in diag["strengths"]:
                lines.append(f"- ✅ **{s['title']}**：{s['detail']}")
                lines.append(f"  - 依据：{s['evidence']}")
        lines += ["", "## 错误诊断"]
        if diag["errors"]:
            for e in diag["errors"]:
                mark = "🔴" if e["severity"] == "high" else ("🟡" if e["severity"] == "medium" else "🔵")
                lines.append(f"- {mark} **{e['title']}**：{e['detail']}")
                lines.append(f"  - 证据：{e['evidence']}")
        else:
            lines.append("- 未发现明显错误模式, 保持当前纪律。")
        lines += ["", "## SMC / 缠论改进建议"]
        for a in diag["advice"]:
            lines.append(f"- {a}")
    return "\n".join(lines)


# ============ 错因诊断 + SMC/缠论改进建议 ============
def _fmt_time(t: str) -> str:
    return str(t or "")[:16]


def diagnose_errors(trades: List[Dict] = None) -> Dict:
    """从交易记录中诊断具体错误模式, 返回问题清单 + SMC/缠论改进建议"""
    if trades is None:
        trades = _load_trades()
    pnls = [(t, float(t.get("pnl", 0) or 0)) for t in trades]
    if not pnls:
        return {"available": False, "reason": "暂无交易记录"}
    wins = [p for _, p in pnls if p > 0]
    losses = [p for _, p in pnls if p < 0]
    total = len(pnls)
    win_rate = len(wins) / total * 100
    avg_win = sum(wins) / len(wins) if wins else 0
    avg_loss = abs(sum(losses) / len(losses)) if losses else 0
    payoff = avg_win / avg_loss if avg_loss else 999

    # 按品种聚合(用于优点识别)
    _sym: Dict[str, Dict] = {}
    for t, p in pnls:
        s = (t.get("symbol") or "未知")
        cur = _sym.setdefault(s, {"symbol": s, "pnl": 0.0, "count": 0})
        cur["pnl"] += p
        cur["count"] += 1
    perf_by_symbol = sorted(_sym.values(), key=lambda x: x["pnl"], reverse=True)

    errors: List[Dict] = []  # {type, severity, title, detail, evidence}

    # 1) 连续亏损
    max_streak = streak = 0
    streak_start = 0
    for i, (_, p) in enumerate(pnls):
        if p < 0:
            if streak == 0:
                streak_start = i
            streak += 1
            max_streak = max(max_streak, streak)
        else:
            streak = 0
    if max_streak >= 3:
        errors.append({
            "type": "连亏失控", "severity": "high",
            "title": f"出现 {max_streak} 笔连续亏损",
            "detail": "连续亏损通常意味着逆势扛单或在震荡/趋势转换期反复入场。SMC 视角: 价格未出现 CHoCH(市场结构转换)前不应反复赌反转; 缠论视角: 未在背驰确认的买卖点入场, 属于无结构交易。",
            "evidence": f"最大连亏 {max_streak} 笔, 起始于第 {streak_start + 1} 笔",
        })

    # 2) 大亏单笔(超过平均盈利2倍)
    if avg_win > 0:
        big_losses = [(t, p) for t, p in pnls if p < 0 and abs(p) > avg_win * 2]
        if big_losses:
            worst_t, worst_p = min(big_losses, key=lambda x: x[1])
            errors.append({
                "type": "单笔巨亏", "severity": "high",
                "title": f"存在 {len(big_losses)} 笔超过平均盈利2倍的亏损",
                "detail": f"最大单笔亏损 {worst_p}, 是平均盈利({avg_win:.0f})的 {abs(worst_p)/avg_win:.1f} 倍。说明止损缺失或不止损扛单。SMC 视角: 入场前应先确定订单块/结构性止损位(如最近摆动低点下方); 缠论视角: 买点应在底分型确认后, 止损放分型最低点, 破位即走。",
                "evidence": f"{_fmt_time(worst_t.get('close_time', ''))} {worst_t.get('symbol', '')} 亏损 {worst_p}",
            })

    # 3) 盈亏比失衡
    if payoff < 1 and losses:
        errors.append({
            "type": "盈亏比失衡", "severity": "high",
            "title": "盈亏比小于1(小赚大亏)",
            "detail": f"平均盈利 {avg_win:.0f} < 平均亏损 {avg_loss:.0f}, 即使胜率过半也难盈利。SMC 视角: 应让利润奔向下一个流动性目标(BOS后的买方/卖方流动性), 而非一有盈利就平; 缠论视角: 一笔至少持有到形成反向笔或背驰再走。",
            "evidence": f"盈亏比 {payoff:.2f}, 胜率 {win_rate:.1f}%",
        })

    # 4) 胜率过低
    if win_rate < 40 and total >= 5:
        errors.append({
            "type": "胜率偏低", "severity": "medium",
            "title": f"胜率仅 {win_rate:.1f}%",
            "detail": "低胜率+低盈亏比是亏损的根本原因。SMC 视角: 只在高质量信号(如 FVG 回踩 + OB 共振 + CHoCH 确认)入场, 放弃模糊机会; 缠论视角: 只在明确的三类买卖点入场, 盘整背驰不做。",
            "evidence": f"{len(wins)} 胜 / {len(losses)} 负, 共 {total} 笔",
        })

    # 5) 交易过频(按日期聚合)
    day_counts: Dict[str, int] = {}
    for t, _ in pnls:
        d = _fmt_time(t.get("close_time", ""))[:10]
        if d:
            day_counts[d] = day_counts.get(d, 0) + 1
    if day_counts:
        busiest = max(day_counts.values())
        if busiest >= 8:
            errors.append({
                "type": "交易过频", "severity": "medium",
                "title": f"单日最多 {busiest} 笔交易",
                "detail": "高频交易往往是情绪化追单。SMC/缠论都强调等待: 一个交易日的某级别结构通常只给出1-2个高质量入场点, 频繁进出多数是噪音。",
                "evidence": f"{max(day_counts, key=day_counts.get)} 当日 {busiest} 笔",
            })

    # 6) 时段分析(亏损集中在某些小时)
    hour_loss: Dict[int, float] = {}
    hour_cnt: Dict[int, int] = {}
    for t, p in pnls:
        ct = str(t.get("close_time", ""))
        m = re.search(r"\b(\d{1,2}):\d{2}", ct)
        if m:
            h = int(m.group(1))
            hour_loss[h] = hour_loss.get(h, 0) + p
            hour_cnt[h] = hour_cnt.get(h, 0) + 1
    loss_hours = [(h, v) for h, v in hour_loss.items() if v < 0 and hour_cnt.get(h, 0) >= 2]
    if loss_hours:
        h, v = min(loss_hours, key=lambda x: x[1])
        errors.append({
            "type": "时段亏损集中", "severity": "low",
            "title": f"{h:02d}点时段累计亏损 {v:.0f}",
            "detail": "特定时段持续亏损, 可能是该时段流动性和波动特征不适合你的策略。建议避开或降低该时段仓位。",
            "evidence": f"{h:02d}:00 附近 {hour_cnt[h]} 笔",
        })

    # 7) 盈利因子 < 1
    gp = sum(wins)
    gl = abs(sum(losses))
    if gl and gp / gl < 1:
        errors.append({
            "type": "整体亏损", "severity": "high",
            "title": "盈利因子小于1, 整体处于亏损",
            "detail": "需要系统性地重新评估入场逻辑。建议先只做一个品种、一个周期, 严格按 SMC 结构或缠论买卖点执行, 记录每笔入场理由, 复盘时对照信号是否成立。",
            "evidence": f"总盈利 {gp:.0f} vs 总亏损 {gl:.0f}",
        })

    # ===== 优点识别: 找出做得好的地方, 提示坚持 =====
    strengths: List[Dict] = []

    # 累计盈亏与最大回撤
    cum_v, peak_v, max_dd = 0.0, 0.0, 0.0
    for _, p in pnls:
        cum_v += p
        peak_v = max(peak_v, cum_v)
        max_dd = min(max_dd, cum_v - peak_v)
    best_trade = max(pnls, key=lambda x: x[1])[1]
    worst_trade = min(pnls, key=lambda x: x[1])[1]
    # 最大连胜
    max_win_streak = ws = 0
    for _, p in pnls:
        if p > 0:
            ws += 1
            max_win_streak = max(max_win_streak, ws)
        else:
            ws = 0
    # 小幅止损占比: 亏损幅度不超过平均盈利一半的亏损单
    small_losses = [p for _, p in pnls if p < 0 and avg_win > 0 and abs(p) <= avg_win * 0.5]
    small_ratio = len(small_losses) / len(losses) * 100 if losses else 0

    if total >= 5 and win_rate >= 55:
        strengths.append({
            "title": f"胜率 {win_rate:.1f}%, 选点准确",
            "detail": "高胜率说明入场点选择有效, 多数交易在结构确认后才进场。SMC 视角: 保持「只有 CHoCH/BOS 确认后才动手」的纪律; 缠论视角: 保持只在明确买卖点入场的习惯, 不因一时手痒去打无结构的单。",
            "evidence": f"{len(wins)} 胜 / {len(losses)} 负, 共 {total} 笔",
        })
    elif len(wins) >= 3:
        strengths.append({
            "title": f"已有 {len(wins)} 笔交易做对了方向",
            "detail": f"这 {len(wins)} 笔平均盈利 {avg_win:.0f}, 说明你具备识别正确方向的能力; 当前短板不在「看不准」, 而在错单处理与出手频率。把对单的持仓方式复制到更多交易上, 结果会明显不同。",
            "evidence": f"{len(wins)} 胜 / {total} 笔, 胜率 {win_rate:.1f}%",
        })
    if payoff >= 2 and wins and losses:
        strengths.append({
            "title": f"盈亏比 {payoff:.2f} : 1, 让利润跑得开",
            "detail": "平均盈利明显大于平均亏损, 说明止盈目标合理、没有一有浮盈就落袋。SMC 视角: 继续把止盈放在下一个流动性池(前高/前低/等低等高); 缠论视角: 继续持有到反向笔或背驰出现再离场。",
            "evidence": f"平均盈利 {avg_win:.0f} vs 平均亏损 {avg_loss:.0f}",
        })
    if gl and gp / gl >= 1.5:
        strengths.append({
            "title": f"盈利因子 {gp / gl:.2f}, 整体正期望",
            "detail": "总盈利显著高于总亏损, 策略具备正期望, 这是能长期做下去的根本。继续在同一套规则下重复有效动作, 不要因为连续盈利就随意放大仓位或更换周期。",
            "evidence": f"总盈利 {gp:.0f} / 总亏损 {gl:.0f}",
        })
    if total >= 5 and max_streak <= 2:
        strengths.append({
            "title": f"最大连亏仅 {max_streak} 笔, 风控纪律好",
            "detail": "连亏很少, 说明亏损时能及时收手、没有报复性交易。SMC/缠论都强调「结构不成立就休息」, 这个习惯要保留: 一旦连亏 2 笔就降仓或停手观察。",
            "evidence": f"最大连续亏损 {max_streak} 笔",
        })
    if total >= 5 and day_counts and max(day_counts.values()) <= 3:
        strengths.append({
            "title": "交易频率克制",
            "detail": "每天交易次数不多, 说明你在等待机会而不是追着行情跑。保持这个节奏: 一个结构周期通常只给 1-2 个高质量入场点, 宁可错过不可做错。",
            "evidence": f"单日最多 {max(day_counts.values())} 笔",
        })
    if best_trade > 0 and avg_win > 0 and best_trade >= avg_win * 2.5:
        strengths.append({
            "title": "抓到过一波好行情",
            "detail": f"最大单笔盈利 {best_trade:.0f}, 是平均盈利的 {best_trade / avg_win:.1f} 倍, 说明你有识别趋势并拿住单子的能力。复盘这一笔的入场理由与持仓过程, 把它的条件沉淀成标准动作。",
            "evidence": f"最大单笔盈利 {best_trade:.0f}",
        })
    win_syms = [s for s in perf_by_symbol if (s.get("pnl", 0) or 0) > 0]
    if len(perf_by_symbol) >= 2 and len(win_syms) / len(perf_by_symbol) >= 0.6:
        strengths.append({
            "title": f"{len(win_syms)}/{len(perf_by_symbol)} 个品种实现盈利",
            "detail": "多数品种都能做出正收益, 说明你的方法具备普适性而非运气。可以优先把盈利最多的 2-3 个品种做深, 形成主力作战品种。",
            "evidence": "盈利品种: " + ", ".join(f"{s['symbol']}({s['pnl']:.0f})" for s in win_syms[:5]),
        })
    # 盈利时段
    win_hours = [(h, v) for h, v in hour_loss.items() if v > 0 and hour_cnt.get(h, 0) >= 2]
    if win_hours:
        wh, wv = max(win_hours, key=lambda x: x[1])
        strengths.append({
            "title": f"{wh:02d} 点时段是你的优势时段",
            "detail": f"该时段累计盈利 {wv:.0f}, 说明你对这段时间的节奏更熟悉。可以把主要精力与仓位集中到这个时段, 其他时段降低操作频率。",
            "evidence": f"{wh:02d}:00 附近 {hour_cnt[wh]} 笔, 净 {wv:.0f}",
        })
    if max_win_streak >= 2:
        strengths.append({
            "title": f"打出过 {max_win_streak} 笔连续盈利",
            "detail": "连续盈利说明在市场给出顺畅结构时, 你能连续跟上节奏。复盘这几笔的共同点(时段、级别、入场形态), 把它们固化成一个可重复的「高分模板」, 只在这个模板出现时出手。",
            "evidence": f"最大连胜 {max_win_streak} 笔",
        })
    if len(losses) >= 3 and avg_loss > 0 and abs(worst_trade) <= avg_loss * 2.2:
        strengths.append({
            "title": "最差的一笔也没有失控",
            "detail": f"最大单笔亏损 {abs(worst_trade):.0f}, 只有平均亏损的 {abs(worst_trade) / avg_loss:.1f} 倍, 说明极端单子仍在可控范围。继续保持「每笔风险固定」的原则, 不要因为想扳回亏损而放大手数。",
            "evidence": f"最大单笔亏损 {abs(worst_trade):.0f} vs 平均亏损 {avg_loss:.0f}",
        })
    if len(losses) >= 4 and small_ratio >= 50:
        strengths.append({
            "title": f"{small_ratio:.0f}% 的亏损单控制在小幅止损",
            "detail": "多数亏损在很小幅度就被砍掉, 说明你没有普遍性的扛单习惯, 这是好底子。要解决的是少数几笔亏得大的单子——它们拉低了整体盈亏比。",
            "evidence": f"{len(small_losses)}/{len(losses)} 笔亏损 ≤ 平均盈利的一半",
        })
    if len(_sym) <= 2 and total >= 5 and (not day_counts or max(day_counts.values()) <= 5):
        sym0 = max(_sym.values(), key=lambda x: x["count"])
        strengths.append({
            "title": f"品种专注({sym0['symbol']}), 精力集中",
            "detail": "只盯少数品种, 更容易吃透它的结构节奏、库存与季节性规律。建议在这个基础上再固定一个主周期和一套入场规则, 把「专注」转化为可复用的优势。",
            "evidence": f"涉及 {len(_sym)} 个品种, {sym0['symbol']} 占 {sym0['count']} 笔",
        })
    if total >= 10 and cum_v > 0 and abs(max_dd) < max(1, abs(cum_v)) * 3:
        strengths.append({
            "title": "回撤相对可控",
            "detail": f"最大回撤 {max_dd:.0f}, 相对整体盈亏幅度不大, 说明资金曲线比较平滑。继续保持固定比例风险(如单笔不超过总资金 1%)的仓位方式。",
            "evidence": f"最大回撤 {max_dd:.0f}",
        })
    if not strengths:
        strengths.append({
            "title": "已经建立起交易记录与复盘习惯",
            "detail": "能完整记录成交并主动复盘, 本身就是多数交易者做不到的一步。当前样本里优势尚未显现, 先把上面列出的错误逐条改掉, 再积累 20-30 笔同规则交易, 优势会自然显现。",
            "evidence": f"共 {total} 笔有效记录",
        })

    # SMC/缠论改进建议(按问题类型映射, 去重)
    advice_map = {
        "连亏失控": [
            "【SMC】等待 CHoCH(收盘价突破前高/前低并改变市场结构)确认后再顺势入场, 不在结构未破时反复猜顶摸底。",
            "【缠论】只在背驰段后的第一类买卖点, 或回抽不破的第二/三类买卖点入场; 无背驰的盘整不做。",
        ],
        "单笔巨亏": [
            "【SMC】每笔入场前先标记结构性止损位: 多单放最近摆动低点(或订单块下沿)下方, 空单放摆动高点上方, 触发即离场。",
            "【缠论】买点止损置于底分型最低点下方, 卖点止损置于顶分型最高点上方; 分型被破坏说明判断失效。",
        ],
        "盈亏比失衡": [
            "【SMC】止盈目标看向下一个流动性池(前高/前低/等低等高), 至少 2:1 盈亏比才入场。",
            "【缠论】一笔持有至出现反向笔、背驰或跌破中枢下沿再离场, 避免赚小亏大。",
        ],
        "胜率偏低": [
            "【SMC】提高入场质量: FVG 回踩 + OB 订单块 + CHoCH 共振, 三者满足其二再做。",
            "【缠论】只做日线/30分钟级别的明确买卖点, 避开小级别噪音。",
        ],
        "交易过频": [
            "【SMC】一个结构周期(如一段上升波段)最多交易1-2次, 其余时间等待新的 BOS/CHoCH 信号。",
            "【缠论】严格按笔/中枢操作, 一笔未走完前不加仓、不重复开仓。",
        ],
        "时段亏损集中": [
            "【通用】结合自身统计数据, 避开亏损集中的时段, 或在该时段仅做信号极明确的机会。",
        ],
        "整体亏损": [
            "【SMC】回归基础: 先只做结构突破(BOS)后的回踩确认, 掌握一种模式后再扩展。",
            "【缠论】先精通一类买卖点(背驰转折), 再学二三类; 每次交易前在图上标出级别、笔、中枢。",
        ],
    }
    advice = []
    seen = set()
    for e in errors:
        for a in advice_map.get(e["type"], []):
            if a not in seen:
                seen.add(a)
                advice.append(a)
    if not advice:
        advice = [
            "【SMC】继续保持结构一致性: 入场有 BOS/CHoCH 依据, 止损有订单块/摆动点依据, 止盈有流动性目标。",
            "【缠论】持续标注级别、笔与中枢, 确保每笔交易都有明确的买卖点类型。",
        ]
    return {
        "available": True,
        "errors": errors,
        "strengths": strengths,
        "advice": advice,
        "summary": f"共发现 {len(errors)} 类问题" if errors else "未发现明显错误模式, 保持纪律",
        "metrics": {
            "win_rate": round(win_rate, 1),
            "payoff": round(payoff, 2),
            "max_streak": max_streak,
            "avg_win": round(avg_win, 2),
            "avg_loss": round(avg_loss, 2),
        },
    }
