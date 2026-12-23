# -*- coding: utf-8 -*-
"""
信号台账: 每次推荐落一条可复核记录, 之后按真实日线回填触发/止损/目标与 MFE/MAE。
目的不是增加预测, 而是让评分接受市场检验。
"""
from __future__ import annotations

import json
import os
import threading
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional

from . import data

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data")
SIGNALS_FILE = os.path.join(DATA_DIR, "signals.json")
_LOCK = threading.Lock()
HORIZON = 10


def _load() -> List[Dict]:
    try:
        with open(SIGNALS_FILE, "r", encoding="utf-8") as f:
            obj = json.load(f)
            return obj if isinstance(obj, list) else []
    except Exception:
        return []


def _save(rows: List[Dict]):
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = SIGNALS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=2)
    os.replace(tmp, SIGNALS_FILE)


def _bar_date(b: Dict) -> str:
    return str(b.get("time", ""))[:10]


def _sid(created_date: str, x: Dict) -> str:
    return f"{created_date}|{x.get('symbol')}|{x.get('tag_key')}|{x.get('direction')}"


def record_recommendations(items: List[Dict]) -> Dict:
    """把推荐写入台账; 同日同品种同类型同方向只记一次, 刷新不重复。"""
    today = date.today().isoformat()
    added = 0
    skipped = 0
    with _LOCK:
        rows = _load()
        existing = {r.get("id") for r in rows}
        for x in items:
            sid = _sid(today, x)
            if sid in existing:
                skipped += 1
                continue
            # 去重复记账: 同一品种+标签+方向若已有活跃记录(等待/持有),
            # 说明上一笔交易还没闭合, 不再重复落新记录; 闭合后才开启下一轮。
            active = any(
                r.get("symbol") == x.get("symbol")
                and r.get("tag_key") == x.get("tag_key")
                and r.get("direction") == x.get("direction")
                and r.get("status") in ("waiting", "active")
                for r in rows
            )
            if active:
                skipped += 1
                continue
            entry = x.get("entry_price")
            if entry is None:
                continue
            rows.append({
                "id": sid,
                "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "created_date": today,
                "symbol": x.get("symbol"),
                "name": x.get("name"),
                "sector": x.get("sector"),
                "tag": x.get("tag"),
                "tag_key": x.get("tag_key"),
                "direction": x.get("direction"),
                "score": x.get("score"),
                "reference_price": x.get("price"),
                "entry_price": round(float(entry), 4),
                "stop_price": x.get("stop_price"),
                "target_price": x.get("target_price"),
                "trigger_type": x.get("trigger_type", "immediate"),
                "option_check": x.get("option_check"),
                "ext_check": x.get("ext_check"),
                "status": "waiting",
                "status_cn": "等待触发",
                "triggered_date": None,
                "trigger_price": None,
                "closed_date": None,
                "closed_reason": None,
                "last_eval": None,
                "days_held": 0,
                "daily_returns": [],
                "mfe_pct": None,
                "mae_pct": None,
                "return_pct": None,
            })
            existing.add(sid)
            added += 1
        if added:
            _save(rows)
    return {"added": added, "skipped": skipped, "total": len(rows)}


def _trigger_condition(r: Dict) -> str:
    """等待触发时给人看的触发条件文案。"""
    kind = r.get("trigger_type") or "immediate"
    direction = "做多" if r.get("direction") == "up" else "做空"
    entry = r.get("entry_price")
    if kind == "breakout":
        return f"突破价 {entry} {direction}（挂条件单，触及才入场）" if entry is not None else f"突破触发{direction}"
    if kind == "pullback":
        return f"回踩挂单价 {entry} {direction}（到价成交，不到不追）" if entry is not None else f"回踩挂单{direction}"
    return f"次日开盘直接{direction}（参考价 {entry}）" if entry is not None else f"次日开盘直接{direction}"


def _entry_time_of(r: Dict, bars_5m: List[Dict]) -> Optional[str]:
    """用5分钟K线定位实际入场时刻(精确到分)。
    期货一个交易日含夜盘: 夜盘属于下一交易日, 开盘可为前一日21:00或当日09:00。
    因此取 [触发日前一日 20:55, 触发日 15:05] 这一完整交易日窗口:
    - immediate 取窗口内第一根K线(即真实开盘);
    - breakout 取窗口内第一根向上突破/向下跌破触发价的K线;
    - pullback 取窗口内第一根回踩/反抽到挂单价的K线。
    无分钟数据则回退 ~09:00(标注为估算)。
    """
    td = r.get("triggered_date")
    if not td:
        return None
    try:
        d0 = datetime.strptime(td, "%Y-%m-%d")
        prev = (d0 - timedelta(days=1)).strftime("%Y-%m-%d")
    except Exception:
        prev = td
    sign = 1 if r.get("direction") == "up" else -1
    trig = float(r.get("trigger_price") or r.get("entry_price") or 0)
    kind = r.get("trigger_type") or "immediate"
    lo, hi = prev + " 20:55", td + " 15:05"
    # 数据源偶尔给出 00:00 占位K线(非真实成交时刻), 过滤掉
    cand = [b for b in (bars_5m or []) if lo <= str(b.get("time", ""))[:19] <= hi
            and str(b.get("time", ""))[11:16] != "00:00"]
    cand.sort(key=lambda b: str(b.get("time", "")))
    if cand:
        if kind == "immediate":
            b = cand[0]
        elif kind == "pullback":
            # 回踩挂单: 做多等回踩(low<=挂单价), 做空等反抽(high>=挂单价)
            b = next((x for x in cand if
                      (sign > 0 and float(x.get("low", 0)) <= trig) or
                      (sign < 0 and float(x.get("high", 0)) >= trig)), cand[0])
        else:
            b = next((x for x in cand if
                      (sign > 0 and float(x.get("high", 0)) >= trig) or
                      (sign < 0 and float(x.get("low", 0)) <= trig)), cand[0])
        t = str(b.get("time", ""))[11:16]
        if t:
            return t
    return "~09:00"


def _atr_of(bars: List[Dict], upto_date: str, n: int = 14) -> float:
    """取 upto_date(含)之前最近 n 根日线的 ATR, 用于止损下限与追踪幅度。
    只看触发日及之前的数据, 不偷看未来。"""
    seg = [b for b in bars if _bar_date(b) <= upto_date][-n - 1:]
    if len(seg) < 3:
        return 0.0
    trs = []
    for i in range(1, len(seg)):
        h, l = float(seg[i].get("high", 0)), float(seg[i].get("low", 0))
        pc = float(seg[i - 1].get("close", 0)) or float(seg[i].get("close", 0))
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    return sum(trs) / len(trs) if trs else 0.0


def _evaluate_one(r: Dict, bars: List[Dict]) -> Dict:
    created = r.get("created_date") or str(r.get("created_at", ""))[:10]
    after = [b for b in bars if _bar_date(b) > created]
    # 观察天数: 创建日之后经过的交易日数(含未触发的等待期), 让"等待触发"也能看出持续了多久
    watch_days = len(after)
    if not after:
        r.update({"status": "waiting", "status_cn": "等待触发", "daily_returns": [],
                  "closed_date": None, "closed_reason": None,
                  "watch_days": 0, "last_eval": datetime.now().strftime("%Y-%m-%d %H:%M")})
        return r

    sign = 1 if r.get("direction") == "up" else -1
    entry_th = float(r.get("entry_price") or 0)
    stop = float(r.get("stop_price") or 0)
    target = float(r.get("target_price") or 0)
    kind = r.get("trigger_type") or "immediate"
    trig_i = None
    actual_entry = None

    if r.get("triggered_date"):
        # 已触发: 找到触发日位置, 用历史记录, 不重算
        trig_i = next((i for i, b in enumerate(after) if _bar_date(b) == r["triggered_date"]), 0)
        actual_entry = float(r.get("trigger_price") or entry_th)
    elif kind == "immediate":
        b = after[0]
        trig_i, actual_entry = 0, float(b.get("open") or b.get("close") or entry_th)
    else:
        # pullback: 做多回踩挂单价(low<=entry)/做空反抽挂单价(high>=entry)
        # breakout: 做多突破挂单价 / 做空跌破挂单价。
        # 突破/极值类必须"收盘确认"(收盘站上/跌破才入场, 按确认日收盘价成交),
        # 避免盘中上影线/下影线刺破触发价就进场, 实测假突破容易被反向扫损。
        for i, b in enumerate(after):
            hi, lo = float(b.get("high", 0)), float(b.get("low", 0))
            cl = float(b.get("close") or 0)
            if kind == "pullback":
                hit = (lo <= entry_th) if sign > 0 else (hi >= entry_th)
                px = entry_th
            else:
                hit = (cl >= entry_th) if sign > 0 else (cl <= entry_th)
                px = cl if cl > 0 else entry_th
            if hit:
                trig_i, actual_entry = i, px
                break
        if trig_i is None:
            if len(after) >= HORIZON:
                r.update({"status": "expired", "status_cn": "未触发失效",
                          "closed_date": _bar_date(after[HORIZON - 1]),
                          "closed_reason": f"{HORIZON} 个交易日内未触发"})
            else:
                r.update({"status": "waiting", "status_cn": "等待触发",
                          "closed_date": None, "closed_reason": None})
            r.update({"daily_returns": [], "watch_days": watch_days,
                      "last_eval": datetime.now().strftime("%Y-%m-%d %H:%M")})
            return r

    # ---- 跳空修正(immediate 专用) ----
    # 问题: 止损/目标按"推荐日价"算, 实际入场却是"次日开盘价"。若开盘价已越过
    # 推荐日的止损位, 沿用旧止损会算出"止损却盈利"的自相矛盾结果。
    # 处理: ① 开盘击穿原止损 -> 判 skipped(跳空放弃, 不入场, 不计胜率);
    #       ② 否则按实际开盘价等比重算止损/目标, 保持原风险距离百分比。
    # 已触发记录(triggered_date 存在)同样走此逻辑, 保证历史记录被重算纠偏。
    if kind == "immediate" and stop and entry_th > 0:
        gap_through = (sign > 0 and actual_entry <= stop) or (sign < 0 and actual_entry >= stop)
        if gap_through:
            r.update({
                "status": "skipped", "status_cn": "跳空放弃",
                "trigger_price": round(actual_entry, 4),
                "triggered_date": _bar_date(after[trig_i]),
                "closed_date": _bar_date(after[trig_i]),
                "closed_reason": f"开盘 {actual_entry:g} 已越过止损 {stop:g}，跳空放弃入场",
                "return_pct": 0.0, "daily_returns": [], "days_held": 0,
                "watch_days": watch_days,
                "last_eval": datetime.now().strftime("%Y-%m-%d %H:%M"),
            })
            return r
        scale = actual_entry / entry_th
        stop = round(stop * scale, 4)
        if target:
            target = round(target * scale, 4)

    run = after[trig_i:]
    # ---- 改良出场(不缩减任何信号, 只改止损/止盈/追踪规则) ----
    # 旧版固定窄止损(常见 0.8%) + 1.5% 固定目标, 易被日内噪声扫损; 现改为:
    #   ① 止损至少留 1.0ATR 呼吸空间(原止损更宽则保留), 避免被噪声扫掉;
    #   ② 目标至少给 3.0ATR 空间, 让盈利奔跑(原目标更远则保留);
    #   ③ 浮盈达 1R(初始风险)后止损移到成本价(保本), 不再让盈利变亏损;
    #   ④ 浮盈继续扩大后改用「峰值回撤 1.2ATR」追踪止盈, 锁定利润同时保留大幅行情。
    # 追踪只用「前一日及之前」的峰值更新止损(不偷看当根高低), 止损仍优先于目标(保守)。
    atr = _atr_of(bars, _bar_date(run[0])) or actual_entry * 0.012
    if atr > 0:
        if sign > 0:
            stop = min(stop, actual_entry - 1.0 * atr) if stop else actual_entry - 1.0 * atr
            target = max(target, actual_entry + 3.0 * atr) if target else actual_entry + 3.0 * atr
        else:
            stop = max(stop, actual_entry + 1.0 * atr) if stop else actual_entry + 1.0 * atr
            target = min(target, actual_entry - 3.0 * atr) if target else actual_entry - 3.0 * atr
    risk = abs(actual_entry - stop) or actual_entry * 0.012
    peak = actual_entry
    cur_stop = stop
    mfe = mae = 0.0
    exit_price = None
    closed_reason = None
    close_date = None
    daily = []
    for b in run:
        hi, lo = float(b.get("high", 0)), float(b.get("low", 0))
        cl = float(b.get("close") or actual_entry)
        # 用截至前一根的峰值动态上移止损(不偷看当根)
        adv = (peak - actual_entry) * sign
        if adv >= risk * 1.0:
            cur_stop = max(cur_stop, actual_entry) if sign > 0 else min(cur_stop, actual_entry)
        if adv >= max(risk, atr * 1.2):
            ts = peak - sign * 1.2 * atr
            cur_stop = max(cur_stop, ts) if sign > 0 else min(cur_stop, ts)
        day_px = cl
        closed_this = False
        if sign > 0:
            mfe = max(mfe, (hi - actual_entry) / actual_entry * 100)
            mae = max(mae, (actual_entry - lo) / actual_entry * 100)
            if cur_stop and lo <= cur_stop:
                exit_price, closed_reason = cur_stop, "追踪止盈" if cur_stop > actual_entry else "止损"
                day_px, closed_this = exit_price, True
            elif target and hi >= target:
                exit_price, closed_reason = target, "达到目标"
                day_px, closed_this = target, True
        else:
            mfe = max(mfe, (actual_entry - lo) / actual_entry * 100)
            mae = max(mae, (hi - actual_entry) / actual_entry * 100)
            if cur_stop and hi >= cur_stop:
                exit_price, closed_reason = cur_stop, "追踪止盈" if cur_stop < actual_entry else "止损"
                day_px, closed_this = exit_price, True
            elif target and lo <= target:
                exit_price, closed_reason = target, "达到目标"
                day_px, closed_this = target, True
        # 逐日收益: 当日收盘(闭合日按结算价)相对实际入场的收益%, 带方向
        daily.append({
            "date": _bar_date(b),
            "close": round(day_px, 4),
            "ret": round((day_px - actual_entry) / actual_entry * 100 * sign, 2),
        })
        if closed_this:
            close_date = _bar_date(b)
            break
        peak = max(peak, hi) if sign > 0 else min(peak, lo)

    last = run[-1]
    if exit_price is not None:
        ret = (exit_price - actual_entry) / actual_entry * 100 * sign
        status = "success" if ret > 0 else "failed"
        r.update({"status": status,
                  "status_cn": "已达目标" if status == "success" else "已止损",
                  "closed_date": close_date or _bar_date(last), "closed_reason": closed_reason,
                  "return_pct": round(ret, 2)})
    else:
        cur = float(last.get("close") or actual_entry)
        ret = (cur - actual_entry) / actual_entry * 100 * sign
        r.update({"status": "active", "status_cn": "持有中", "return_pct": round(ret, 2),
                  # 清掉可能残留的闭合信息(旧版本评估遗留), 避免"持有中却有闭合日/闭合原因"
                  "closed_date": None, "closed_reason": None})
    r.update({
        "triggered_date": _bar_date(run[0]), "trigger_price": round(actual_entry, 4),
        "days_held": len(daily), "mfe_pct": round(mfe, 2), "mae_pct": round(mae, 2),
        "daily_returns": daily, "watch_days": watch_days,
        "last_eval": datetime.now().strftime("%Y-%m-%d %H:%M"),
    })
    return r


def _minutes_to_daily_bars(min_bars: List[Dict], created: str, limit: int = 10) -> List[Dict]:
    """把5分钟线按期货交易日聚合成"虚拟日线bar"，用于当日日线未入库时提前结算。

    期货交易日规则：夜盘（前一日 20:55 之后，如 21:00-23:00、凌晨夜盘）
    归属下一交易日。故 time 时刻 >=20:55 的 K 线归入"日期+1"的交易日；
    凌晨（00:00-02:30）本身日期已是下一交易日，直接归入当日。
    每个交易日取 open=首根开盘、high=最高、low=最低、close=末根收盘。
    只保留 created 之后的交易日（即"次日及以后"）。
    """
    groups: Dict[str, List[Dict]] = {}
    for b in (min_bars or []):
        t = str(b.get("time", ""))[:16]
        if len(t) < 16:
            continue
        d, hm = t[:10], t[11:16]
        td = d
        if hm >= "20:55":  # 夜盘归属下一交易日
            try:
                td = (datetime.strptime(d, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
            except Exception:
                td = d
        groups.setdefault(td, []).append(b)
    out = []
    for td in sorted(groups):
        if td <= created:
            continue
        g = sorted(groups[td], key=lambda x: str(x.get("time", "")))
        try:
            op = float(g[0].get("open") or g[0].get("close"))
            cl = float(g[-1].get("close") or op)
            hi = max(float(x.get("high", 0)) for x in g)
            lo = min(float(x.get("low", 99999999)) for x in g)
            out.append({"time": td, "open": op, "high": hi, "low": lo, "close": cl})
        except Exception:
            continue
    return out[:limit]


def evaluate_signals() -> Dict:
    with _LOCK:
        rows = _load()
    if not rows:
        return {"evaluated": 0, "total": 0}
    bar_cache: Dict[str, List[Dict]] = {}
    min_cache: Dict[str, List[Dict]] = {}
    for sym in sorted({r.get("symbol", "") for r in rows if r.get("symbol")}):
        try:
            bar_cache[sym] = data.get_bars(sym, "daily", 120)
        except Exception:
            bar_cache[sym] = []

    # 判断哪些品种需要5分钟线：① 已有信号触发过(定位入场时刻)；
    # ② 当天日线未入库(created 之后无日线bar)——用分钟线提前结算, 不再干等日线。
    need_min = set()
    for r in rows:
        sym = r.get("symbol")
        if not sym:
            continue
        created = r.get("created_date") or ""
        has_after = any(_bar_date(b) > created for b in bar_cache.get(sym, []))
        if r.get("triggered_date") or not has_after:
            need_min.add(sym)
    for sym in sorted(need_min):
        try:
            min_cache[sym] = data.get_bars(sym, "5", 600)
        except Exception:
            min_cache[sym] = []

    n = 0
    for r in rows:
        sym = r.get("symbol", "")
        created = r.get("created_date") or ""
        daily = bar_cache.get(sym, [])
        has_after = any(_bar_date(b) > created for b in daily)
        if has_after:
            # 日线已入库：以真实日线为准结算（并清除此前的"分钟估算"标记）
            _evaluate_one(r, daily)
            r.pop("entry_basis", None)
            n += 1
        else:
            # 日线未入库：用分钟线聚合"虚拟日线"提前结算, 盘中即可看到状态
            proxy = _minutes_to_daily_bars(min_cache.get(sym, []), created)
            if proxy:
                _evaluate_one(r, proxy)
                r["entry_basis"] = "minute_est"
                n += 1
            else:
                _evaluate_one(r, [])
        # 触发条件文案(所有人都有) + 已触发的入场时刻(分钟级)
        r["trigger_condition"] = _trigger_condition(r)
        r["trigger_time"] = _entry_time_of(r, min_cache.get(sym, [])) if r.get("triggered_date") else None
    with _LOCK:
        _save(rows)
    return {"evaluated": n, "total": len(rows)}


def _dedup_cycles(rows: List[Dict]) -> List[Dict]:
    """把同一波行情的跨日重复推荐合并为一个持仓周期。
    按 品种/方向/标签 分组、按创建日排序: 上一笔真实闭合(有 closed_date)之后才开启新一轮,
    闭合日之前(含闭合日当天收盘后新发的除外)的重复推荐都并入当前周期。
    每个周期保留信息最完整的一条: 已闭合优先 > 持有中 > 等待触发, 同级取最早创建。
    原始台账不改动, 仅在统计/展示时合并, 保证可追溯。"""
    rank = {"success": 0, "failed": 0, "expired": 0, "skipped": 0, "active": 1, "waiting": 2}
    # skipped(跳空放弃)未真正入场，不代表这一波结束，不作为切分周期依据
    closed_states = ("success", "failed", "expired")
    groups: Dict[tuple, List[Dict]] = {}
    for r in rows:
        groups.setdefault((r.get("symbol"), r.get("direction"), r.get("tag_key")), []).append(r)
    out = []
    for xs in groups.values():
        xs.sort(key=lambda r: (str(r.get("created_date") or r.get("created_at") or ""),
                               str(r.get("created_at") or "")))
        cycles: List[List[Dict]] = []
        cur: List[Dict] = []
        for r in xs:
            if cur:
                cd = str(r.get("created_date") or "")
                done = any(c.get("status") in closed_states and c.get("closed_date")
                           and str(c.get("closed_date")) <= cd for c in cur)
                if done:
                    cycles.append(cur)
                    cur = []
            cur.append(r)
        if cur:
            cycles.append(cur)
        for cyc in cycles:
            cyc.sort(key=lambda r: (rank.get(r.get("status"), 3),
                                    str(r.get("created_date") or ""), str(r.get("created_at") or "")))
            out.append(cyc[0])
    out.sort(key=lambda r: r.get("created_at", ""), reverse=True)
    return out


def _stats_of(rows: List[Dict]) -> Dict:
    # skipped(跳空放弃)未真正入场, 既不算闭合也不算触发, 不进胜率与收益分母
    effective = [r for r in rows if r.get("status") != "skipped"]
    closed = [r for r in effective if r.get("status") in ("success", "failed")]
    trig = [r for r in effective if r.get("status") in ("success", "failed", "active")]
    active = [r for r in effective if r.get("status") == "active"]
    skipped = [r for r in rows if r.get("status") == "skipped"]
    win = sum(1 for r in closed if r.get("status") == "success")
    avg = lambda xs: round(sum(xs) / len(xs), 2) if xs else None
    win_rets = [float(r.get("return_pct") or 0) for r in closed if r.get("status") == "success"]
    loss_rets = [float(r.get("return_pct") or 0) for r in closed if r.get("status") == "failed"]
    avg_win = avg(win_rets)
    avg_loss = avg(loss_rets)
    # 盈亏比 = 平均盈利幅度 / |平均亏损幅度|；profit_factor = 总盈利 / |总亏损|
    payoff = round(avg_win / abs(avg_loss), 2) if (avg_win is not None and avg_loss not in (None, 0)) else None
    profit_factor = round(sum(win_rets) / abs(sum(loss_rets)), 2) if loss_rets and sum(loss_rets) != 0 else None
    return {
        "total": len(rows),
        "closed": len(closed), "wins": win,
        "win_rate": round(win / len(closed) * 100, 1) if closed else None,
        "avg_return": avg([float(r.get("return_pct") or 0) for r in closed]),
        "total_return": round(sum(float(r.get("return_pct") or 0) for r in closed), 2) if closed else None,
        "avg_win": avg_win, "avg_loss": avg_loss,
        "payoff": payoff, "profit_factor": profit_factor,
        "avg_mfe": avg([float(r.get("mfe_pct") or 0) for r in trig]),
        "avg_mae": avg([float(r.get("mae_pct") or 0) for r in trig]),
        "trigger_rate": round(len(trig) / len(effective) * 100, 1) if effective else None,
        "active_count": len(active),
        "skipped_count": len(skipped),
        "reliable": len(closed) >= 5,
    }


def _equity_curve(rows: List[Dict]) -> Dict:
    """收益率曲线(等权单利): 按闭合日期累计已闭合交易收益%, 每笔 1 份资金, 收益%直接相加。
    仅统计已闭合(success/failed)交易; 持有中浮盈单独列示, 不画进曲线。"""
    closed = [r for r in rows if r.get("status") in ("success", "failed")]
    closed.sort(key=lambda r: (str(r.get("closed_date") or ""), str(r.get("created_at") or "")))
    by_day: Dict[str, float] = {}
    order: List[str] = []
    for r in closed:
        dkey = str(r.get("closed_date") or r.get("created_date") or "")[:10]
        if dkey not in by_day:
            by_day[dkey] = 0.0
            order.append(dkey)
        by_day[dkey] += float(r.get("return_pct") or 0)
    points = []
    cum = 0.0
    peak_nav = 100.0
    mdd = 0.0
    for dkey in order:
        day_ret = round(by_day[dkey], 2)
        cum += day_ret
        nav = round(100.0 + cum, 2)
        if nav > peak_nav:
            peak_nav = nav
        dd = round((nav - peak_nav) / peak_nav * 100, 2) if peak_nav else 0.0
        if dd < mdd:
            mdd = dd
        points.append({"date": dkey, "day": day_ret, "cum": round(cum, 2), "nav": nav})
    active = [r for r in rows if r.get("status") == "active"]
    return {
        "label": "仅已闭合交易 · 等权单利累计（每笔 1 份资金，收益%直接累加）",
        "points": points,
        "total_return": round(cum, 2),
        "max_drawdown": round(mdd, 2),
        "active_count": len(active),
        "active_return": round(sum(float(r.get("return_pct") or 0) for r in active), 2) if active else 0.0,
        "best": round(max((float(r.get("return_pct") or 0) for r in closed), default=0), 2) if closed else None,
        "worst": round(min((float(r.get("return_pct") or 0) for r in closed), default=0), 2) if closed else None,
    }


def get_stats(refresh: bool = True, limit: int = 30) -> Dict:
    if refresh:
        evaluate_signals()
    raw_rows = _load()
    rows = _dedup_cycles(raw_rows)   # 按持仓周期合并跨日重复推荐, 避免同一笔交易被反复计数
    by_tag: Dict[str, Dict] = {}
    for r in rows:
        by_tag.setdefault(r.get("tag", "其他"), []).append(r)
    tags = []
    for tag, xs in by_tag.items():
        s = _stats_of(xs)
        # 该类别实际触发命中的标的(含持有中/已达目标/已止损)及对应收益, 供前端展开查看
        # skipped(跳空放弃)不算命中, 不计入
        hits = [r for r in xs if r.get("status") in ("success", "failed", "active")]
        hits.sort(key=lambda r: (r.get("closed_date") or r.get("triggered_date") or r.get("created_date") or ""), reverse=True)
        hits.sort(key=lambda r: 0 if r.get("status") in ("success", "failed") else 1)
        s["hit_list"] = [{
            "id": r.get("id"), "name": r.get("name"), "symbol": r.get("symbol"),
            "direction": r.get("direction"), "score": r.get("score"),
            "status": r.get("status"), "status_cn": r.get("status_cn"),
            "triggered_date": r.get("triggered_date"), "closed_date": r.get("closed_date"),
            "return_pct": r.get("return_pct"), "days_held": r.get("days_held"),
            "mfe_pct": r.get("mfe_pct"), "mae_pct": r.get("mae_pct"),
        } for r in hits]
        s.update({"tag": tag, "tag_key": xs[0].get("tag_key")})
        tags.append(s)
    tags.sort(key=lambda x: (-x["total"], x["tag"]))
    bands = [("80 分以上", 80, 101), ("70–79", 70, 80), ("60–69", 60, 70), ("60 以下", 0, 60)]
    by_score = []
    for label, lo, hi in bands:
        xs = [r for r in rows if lo <= float(r.get("score") or 0) < hi]
        if not xs:
            continue
        s = _stats_of(xs)
        s["band"] = label
        # 该档位的闭合记录明细(点开评分行可查看都有哪些)
        closed_rows = [r for r in xs if r.get("status") in ("success", "failed")]
        closed_rows.sort(key=lambda r: r.get("closed_date", "") or r.get("created_date", ""), reverse=True)
        s["closed_list"] = [{
            "id": r.get("id"), "name": r.get("name"), "symbol": r.get("symbol"),
            "direction": r.get("direction"), "score": r.get("score"),
            "status_cn": r.get("status_cn"), "return_pct": r.get("return_pct"),
            "closed_date": r.get("closed_date"), "days_held": r.get("days_held"),
            "tag": r.get("tag"),
        } for r in closed_rows]
        by_score.append(s)
    # 最近记录排序: 已触发(持有中/已达目标/已止损)优先展示, 等待触发/未触发失效排后;
    # 组内按创建时间倒序(最新在前)。让用户先看到有结果的样本, 便于核对前向验证。
    # 先按时间倒序, 再按状态分组稳定排序(相同状态保持时间倒序)。
    _time_desc = sorted(rows, key=lambda r: r.get("created_at", ""), reverse=True)
    _status_rank = {"active": 0, "success": 0, "failed": 0, "skipped": 0, "waiting": 1, "expired": 2}
    ordered = sorted(_time_desc, key=lambda r: _status_rank.get(r.get("status"), 1))
    # 下拉日期: 所有"有活动"的日期(创建/触发/闭合), 与前端筛选口径一致, 可回溯任意历史日
    date_set = set()
    for r in rows:
        for key in ("created_date", "triggered_date", "closed_date"):
            v = str(r.get(key) or "")[:10]
            if v:
                date_set.add(v)
    overall = _stats_of(rows)
    equity = _equity_curve(rows)
    # 自动诊断: 把"胜率低"拆成能看懂的原因(低胜率来自哪些类别 / 盈亏比是否补得回来 / 样本量)
    diagnosis = []
    if overall.get("closed"):
        pf = overall.get("profit_factor")
        tr = equity["total_return"]
        if tr > 0.5 and pf is not None and pf >= 1:
            verdict = "出场改良（1.0ATR 止损兜底 + 1R 保本 + 1.2ATR 追踪止盈）后，总盈利已覆盖总亏损，整体转正。"
        elif tr >= -2:
            verdict = "大盈利几乎覆盖了小亏损，整体基本打平；出场已改良为宽止损 + 保本 + 追踪止盈，继续积累样本即可。"
        else:
            verdict = "总盈利未能覆盖总亏损，整体为负；出场已改良（宽止损 + 保本 + 追踪），需更长样本验证。"
        diagnosis.append(
            f"已闭合 {overall['closed']} 笔：胜率 {overall['win_rate']}%，盈亏比 {overall.get('payoff') if overall.get('payoff') is not None else '—'}，"
            f"总盈利/总亏损 {pf if pf is not None else '—'}，累计收益 {tr:+.2f}%（等权单利）。{verdict}"
        )
        weak = [t for t in tags if (t.get("closed") or 0) >= 3 and t.get("win_rate") is not None and t["win_rate"] <= 35]
        good = [t for t in tags if (t.get("closed") or 0) >= 3 and t.get("win_rate") is not None and t["win_rate"] >= 50 and (t.get("avg_return") or 0) > 0]
        if weak:
            parts = []
            for t in weak:
                extra = ""
                if t.get("tag_key") == "entry":
                    extra = f"，平均亏损仅 {abs(t.get('avg_loss') or 0):.2f}%（止损偏窄，易被日内噪声扫损）"
                elif t.get("tag_key") == "extreme":
                    extra = "，突破确认前易遇假突破"
                elif t.get("tag_key") == "ready":
                    extra = "，箱体突破前易被上下沿反复扫损"
                parts.append(f"「{t['tag']}」{t['closed']} 笔闭合胜率 {t['win_rate']}%、平均 {t.get('avg_return')}%{extra}")
            diagnosis.append("相对偏弱的是：" + "；".join(parts) + "。这些类别已同样享受宽止损 + 保本 + 追踪出场改良，随样本积累继续观察，不删减信号。")
        if good:
            diagnosis.append("正贡献类别：" + "；".join(f"「{t['tag']}」胜率 {t['win_rate']}%、平均 {t.get('avg_return')}%" for t in good) + "。")
        if overall["closed"] < 30:
            diagnosis.append(f"样本仍偏少（{overall['closed']} 笔闭合，且多数集中在近两周），1~2 笔大额止盈/止损就能明显改变胜率与收益，需要更长样本验证。")
        diagnosis.append("出场规则：止损至少 1.0ATR 兜底、浮盈 1R 后保本、再以峰值回撤 1.2ATR 追踪止盈（目标至少 3ATR）；同一根日线同时触及止损与目标时按止损优先；跳空越过止损判为放弃入场（不计入胜率）。")
    return {
        "today": date.today().isoformat(),
        "date_list": sorted(date_set, reverse=True),
        "raw_total": len(raw_rows),
        "dedup_note": f"原始 {len(raw_rows)} 条，按持仓周期合并重复推荐后 {len(rows)} 笔",
        "overall": overall,
        "equity": equity,
        "diagnosis": diagnosis,
        "by_tag": tags,
        "by_score": by_score,
        "recent": ordered[:limit],
        "horizon": HORIZON,
        "note": "按推荐后真实日线回填；同时触及止损和目标时按止损优先，结果偏保守。",
    }
