# -*- coding: utf-8 -*-
"""
时段规律与异变后概率 (Session Rhythm)

解决两个问题:
1. 一天当中"什么时候容易异变、什么时候多是盘整" —— 把最近 N 个交易日的分钟线
   按小时内时段槽(30分钟)聚合，统计每个槽的异变频率与盘整频率，输出"盯盘时间表"，
   让用户把精力集中在高发窗口，其余时段不必一直盯。
2. 异变发生之后通常会怎样 —— 对每个突变点统计:
   - 回归 POC 概率: 后续若干根内价格是否回到突变前的成交量密集价(POC)。
   - 反向吞没概率: 后续若干根内是否出现反向实体吞没突变K线(动量衰竭信号)。
   两者分方向(顺突变 / 逆突变)给出，并标注样本量，样本少时明确提示不足以下结论。

突变强度直接复用 burst.compute_series，保证与"交易突变时段"面板口径一致。
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date as _date, timedelta as _td
from typing import Dict, List, Optional, Tuple

from . import data, burst

# 7 个交易日的分钟数据(5分钟线约每日 130~200 根, 1200 根足够覆盖)
DEFAULT_DAYS = 7
LOOKAHEAD = 12       # 异变后观察窗口(根), 5分钟线=1小时
POC_LOOKBACK = 48    # 计算 POC 的回看根数
POC_TOL = 0.0015     # POC 价区容差(±0.15%)
BURST_TH = burst.THRESHOLD
CALM_TH = 12         # 强度低于此值视为"盘整/无动作"
TREND_RANGE_PCT = 0.15   # 当日净涨跌 < 0.15% 视为震荡日(不计入趋同样本)
SLOT_FLAT_PCT = 0.05     # 时段净涨跌 < 0.05% 视为走平(不计入趋同样本)
DAILY_BURST_TH = 40      # 日线口径异变阈值(日线量价分布比分钟线平滑, 阈值相应低于 58)
REC_LOOKBACK = 400       # 异变复发/7日动能使用的日线根数(~19个月)

# 时段槽(30分钟)。国内商品期货交易时段覆盖; 股指9:30开盘也兼容(9:00槽样本自然少)。
SLOTS = [
    ("09:00", "早盘开盘", "day"),
    ("09:30", "早盘前段", "day"),
    ("10:00", "早盘中段", "day"),
    ("10:30", "早盘尾段", "day"),
    ("11:00", "上午收盘前", "day"),
    ("13:30", "午盘开盘", "day"),
    ("14:00", "午盘中段", "day"),
    ("14:30", "尾盘", "day"),
    ("21:00", "夜盘开盘", "night"),
    ("21:30", "夜盘中段", "night"),
    ("22:00", "夜盘后段", "night"),
    ("22:30", "夜盘尾段", "night"),
    ("23:00", "夜盘深夜", "night"),
]
SLOT_LABEL = {s[0]: s[1] for s in SLOTS}
SLOT_SESSION = {s[0]: s[2] for s in SLOTS}


def _slot_of(t: str) -> Optional[str]:
    """把 'YYYY-MM-DD HH:MM:SS' 归入最近的30分钟槽起点。"""
    hhmm = str(t)[11:16]
    if not hhmm or len(hhmm) < 5:
        return None
    try:
        h, m = int(hhmm[:2]), int(hhmm[3:5])
    except ValueError:
        return None
    minute = h * 60 + m
    # 归到 <= 该时刻的30分钟边界
    bucket = (minute // 30) * 30
    # 只为已知槽归集; 午休 11:30-13:30 不归入任何槽
    key = f"{bucket // 60:02d}:{bucket % 60:02d}"
    return key if key in SLOT_LABEL else None


def _poc_of(bars: List[Dict]) -> Optional[float]:
    """简化成交量分布 POC: 价格分 24 桶, 取成交量最大的桶中价。"""
    if not bars:
        return None
    lo = min(float(b.get("low", 0)) for b in bars)
    hi = max(float(b.get("high", 0)) for b in bars)
    if hi <= lo:
        return None
    bins = 24
    step = (hi - lo) / bins
    vals = [0.0] * bins
    for b in bars:
        l, h = float(b.get("low", 0)), float(b.get("high", 0))
        v = float(b.get("volume", 0) or 0)
        if v <= 0:
            continue
        k1 = max(0, int((l - lo) / step))
        k2 = min(bins - 1, int((h - lo) / step))
        vals[k1:k2 + 1] = [x + v / (k2 - k1 + 1) for x in vals[k1:k2 + 1]]
    k = max(range(bins), key=lambda i: vals[i])
    return lo + (k + 0.5) * step


def _is_bearish_engulf(burst_bar: Dict, later: Dict) -> bool:
    """看跌吞没: 后一根阴线实体完全包住(突变)前一根阳线实体。"""
    bo, bc = float(burst_bar.get("open", 0)), float(burst_bar.get("close", 0))
    lo_, lc = float(later.get("open", 0)), float(later.get("close", 0))
    if bc <= bo:      # 突变本身不是阳线, 不适用看跌吞没
        return False
    return lo_ >= bc and lc <= bo and lc < lo_


def _is_bullish_engulf(burst_bar: Dict, later: Dict) -> bool:
    """看涨吞没: 后一根阳线实体完全包住突变阴线实体。"""
    bo, bc = float(burst_bar.get("open", 0)), float(burst_bar.get("close", 0))
    lo_, lc = float(later.get("open", 0)), float(later.get("close", 0))
    if bc >= bo:
        return False
    return lo_ <= bc and lc >= bo and lc > lo_


def _trading_day(t: str) -> str:
    """把时间归入交易日: 夜盘(18点后)归属下一个自然日, 与日盘连成一个交易日。"""
    d = str(t)[:10]
    hh = str(t)[11:13]
    try:
        h = int(hh)
    except ValueError:
        return d
    if h >= 18:
        try:
            return (_date.fromisoformat(d) + _td(days=1)).isoformat()
        except Exception:
            return d
    return d


def analyze_trend_sync(symbol: str, bars: List[Dict], first_day: str, days: int = DEFAULT_DAYS,
                       dbars: Optional[List[Dict]] = None) -> Dict:
    """时段与趋势的趋同度: 每个时段在"当日趋势日"里有多大概率与当日净方向一致。

    当日趋势 = 该交易日第一根开盘到最后一根收盘的净涨跌(夜盘归入次日交易日)。
    对每个时段统计: 同向天数/有效天数(顺势率)、上涨日/下跌日拆分、顺势贡献度(占当日净波幅)。
    再用日线 MA5/MA10 判断当前趋势方向, 给出"当前趋势下该时段是顺势推进还是逆势回抽"。
    """
    # ---------- 当前日线趋势(MA5/MA10 + 近5日涨跌) ----------
    cur = {"dir": "range", "label": "震荡", "strength": 0.0, "pct5": 0.0,
           "close": None, "ma5": None, "ma10": None, "basis": "日线数据不足"}
    if dbars is None:
        try:
            dbars = data.get_bars(symbol, "daily", 40)
        except Exception:
            dbars = []
    closes = [float(b.get("close", 0)) for b in dbars if float(b.get("close", 0) or 0) > 0]
    if len(closes) >= 10:
        c = closes[-1]
        ma5 = sum(closes[-5:]) / 5
        ma10 = sum(closes[-10:]) / 10
        pct5 = (closes[-1] / closes[-6] - 1) * 100 if closes[-6] else 0.0
        if c > ma5 and ma5 >= ma10:
            d = "up"
        elif c < ma5 and ma5 <= ma10:
            d = "down"
        else:
            d = "range"
        cur = {
            "dir": d, "label": {"up": "上涨", "down": "下跌", "range": "震荡"}[d],
            "strength": round(abs(pct5), 2), "pct5": round(pct5, 2),
            "close": round(c, 4), "ma5": round(ma5, 4), "ma10": round(ma10, 4),
            "basis": f"收盘{'＞' if c > ma5 else '≤'}MA5、MA5{'≥' if ma5 >= ma10 else '＜'}MA10，近5日{pct5:+.2f}%",
        }

    # ---------- 按交易日聚合每日净方向与各时段净涨跌 ----------
    day_map: Dict[str, List[Dict]] = defaultdict(list)
    for b in bars:
        t = str(b.get("time", ""))
        if t[:10] < first_day:
            continue
        day_map[_trading_day(t)].append(b)
    day_keys = sorted(day_map)[-days:]

    day_info: Dict[str, Dict] = {}
    for dk in day_keys:
        bs = day_map[dk]
        if len(bs) < 2:
            continue
        do = float(bs[0].get("open", 0) or 0)
        dc = float(bs[-1].get("close", 0) or 0)
        if do <= 0:
            continue
        dmove = (dc - do) / do * 100
        if abs(dmove) < TREND_RANGE_PCT:
            ddir = "range"
        elif dmove > 0:
            ddir = "up"
        else:
            ddir = "down"
        # 该交易日每个时段的净涨跌(该时段首根开盘 -> 末根收盘)
        slot_agg: Dict[str, Dict] = {}
        for b in bs:
            sk = _slot_of(b.get("time", ""))
            if not sk:
                continue
            o = float(b.get("open", 0) or 0)
            c2 = float(b.get("close", 0) or 0)
            if o <= 0:
                continue
            a = slot_agg.setdefault(sk, {"open": o, "close": c2})
            a["close"] = c2
        smoves = {sk: (a["close"] - a["open"]) / a["open"] * 100 for sk, a in slot_agg.items()}
        day_info[dk] = {"dir": ddir, "move": dmove, "slots": smoves}

    # ---------- 逐时段统计趋同度 ----------
    # 分母统一口径: 所有时段共用"窗口内趋势日数"(上涨日+下跌日, 剔除震荡日)。
    # 这样每行顺势率都是 "顺势天数 / 同一个N", 分母一致、可横向比较, 与表头说明吻合。
    stat: Dict[str, Dict] = {
        k: {"agree": 0, "up_ok": 0, "down_ok": 0,
            "num": 0.0, "den": 0.0, "moves": []}
        for k in SLOT_LABEL
    }
    for dk, di in day_info.items():
        ddir, dmove = di["dir"], di["move"]
        if ddir == "range":
            continue  # 震荡日无方向, 所有时段都不计入分母
        for sk, sm in di["slots"].items():
            if abs(sm) < SLOT_FLAT_PCT:
                continue  # 走平: 该时段该天不判方向, 也不计入分母
            sdir = "up" if sm > 0 else "down"
            st = stat[sk]
            st["moves"].append(sm)
            if sdir == ddir:
                st["agree"] += 1
            # 顺势贡献: 该时段朝当日趋势方向的净波幅 / 当日净波幅
            st["num"] += sm if ddir == "up" else -sm
            st["den"] += abs(dmove)
            if ddir == "up" and sdir == "up":
                st["up_ok"] += 1
            elif ddir == "down" and sdir == "down":
                st["down_ok"] += 1

    # 统一分母 N = 窗口内趋势日数(上涨日+下跌日)
    day_dirs = [di["dir"] for di in day_info.values()]
    d_up, d_dn, d_rg = day_dirs.count("up"), day_dirs.count("down"), day_dirs.count("range")
    N = d_up + d_dn

    out_slots: List[Dict] = []
    for key in SLOT_LABEL:
        st = stat[key]
        if not st["moves"]:
            continue
        n = N  # 所有时段共用同一分母
        rate = round(st["agree"] / n * 100, 1) if n else None
        up_rate = round(st["up_ok"] / d_up * 100, 1) if d_up else None
        down_rate = round(st["down_ok"] / d_dn * 100, 1) if d_dn else None
        contrib = round(st["num"] / st["den"] * 100, 1) if st["den"] > 0 else 0.0
        avg_move = round(sum(st["moves"]) / len(st["moves"]), 2) if st["moves"] else 0.0
        # 统一口径: 顺势率=顺势天数/趋势日数, 不再按当前趋势方向取涨跌日子集
        align_n, align_rate, base = n, rate, "all"
        if not align_n or align_rate is None:
            role, role_cn = "na", "样本不足"
        elif align_n < 3:
            role, role_cn = "na", "样本少"
        elif align_rate >= 65:
            role, role_cn = "follow", "顺势推进"
        elif align_rate <= 35:
            role, role_cn = "counter", "逆势回抽"
        else:
            role, role_cn = "neutral", "中性"
        out_slots.append({
            "key": key, "label": SLOT_LABEL[key], "session": SLOT_SESSION[key],
            "sample": n, "agree": st["agree"], "agree_rate": rate,
            "up_days": d_up, "up_agree": st["up_ok"], "up_rate": up_rate,
            "down_days": d_dn, "down_agree": st["down_ok"], "down_rate": down_rate,
            "contrib": contrib, "avg_move": avg_move,
            "align_n": align_n, "align_rate": align_rate, "align_base": base,
            "role": role, "role_cn": role_cn, "small_sample": bool(align_n and align_n < 3),
        })

    base = {
        "current": cur,
        "denom": N,  # 统一分母: 窗口内趋势日数
        "days": {"total": len(day_info), "up": d_up,
                 "down": d_dn, "range": d_rg,
                 "range_pct": TREND_RANGE_PCT, "flat_pct": SLOT_FLAT_PCT},
        "slots": out_slots,
    }
    sub = summarize_trend_sync(base)
    return {
        **base,
        "follow_slots": sub["follow_slots"],
        "counter_slots": sub["counter_slots"],
        "overlap_slots": [],
        "summary": sub["summary"],
        "note": (f"趋同度=该时段净方向与当日净方向一致的天数占比(仅统计当日净涨跌≥{TREND_RANGE_PCT}%的趋势日、"
                 f"且该时段净涨跌≥{SLOT_FLAT_PCT}%的样本)；顺势贡献=该时段沿趋势方向的波幅占当日净波幅比例；"
                 f"夜盘归入次一交易日计算。"),
    }


def summarize_trend_sync(ts: Dict, keys: Optional[List[str]] = None,
                         hot_keys: Optional[set] = None) -> Dict:
    """生成「趋势趋同」总结文案。

    keys 为 None 时汇总全部时段；传入时段 key 列表时只统计所选时段（用于前端"多选时段"，
    各时段的顺势率本身不随选择变化，仅重新圈定顺势/逆势/其余时段的结论范围）。
    """
    cur = ts.get("current") or {}
    dd = ts.get("days") or {}
    d_up, d_dn, d_rg = dd.get("up", 0), dd.get("down", 0), dd.get("range", 0)
    total_days = dd.get("total", 0)
    N = ts.get("denom", 0)
    keyset = set(keys) if keys is not None else None
    sel = [s for s in (ts.get("slots") or []) if keyset is None or s["key"] in keyset]
    follows = sorted([s for s in sel if s.get("role") == "follow"],
                     key=lambda x: (-(x.get("align_rate") or 0), x["key"]))
    counters = sorted([s for s in sel if s.get("role") == "counter"],
                      key=lambda x: ((x.get("align_rate") or 0), x["key"]))

    def brief(lst, k=3):
        return "、".join(f"{s['label']}({s['key']} {int(s['align_rate'])}%)" for s in lst[:k])

    cond_txt = "上涨日" if cur.get("dir") == "up" else ("下跌日" if cur.get("dir") == "down" else "趋势日")
    if keyset is None:
        f_clause = f"倾向顺势推进的是 {brief(follows) or '暂未识别出明显顺势时段'}"
        c_clause = f"倾向逆势回抽的是 {brief(counters, 3) or '暂未识别出明显逆势时段'}"
        scope = f"在{cond_txt}里，"
        rest = "其余时段"
    else:
        sel_txt = "、".join(s["key"] for s in sel) or "—"
        f_clause = (f"倾向顺势推进的是 {brief(follows)}" if follows else "未见明显顺势推进的时段")
        c_clause = (f"倾向逆势回抽的是 {brief(counters, 3)}" if counters else "未见明显逆势回抽的时段")
        scope = f"在{cond_txt}里，所选 {len(sel)} 个时段（{sel_txt}）中，"
        rest = "其余所选时段"
    summary = (f"当前日线趋势：{cur.get('label', '震荡')}（{cur.get('basis', '')}）。近{total_days}个交易日中"
               f"上涨{d_up}天/下跌{d_dn}天" + (f"/震荡{d_rg}天" if d_rg else "") + f"，{scope}"
               f"{f_clause}；{c_clause}；"
               f"{rest}方向跟随不明显（顺势率≥65%记为顺势、≤35%记为逆势，至少3天样本）。"
               f"各时段顺势率统一以 {N} 个趋势日为分母（分子=该时段与当日趋势同向的天数），可比。")
    overlap = []
    if hot_keys:
        overlap = [s for s in sel if s["key"] in hot_keys and s.get("role") == "follow"]
        if overlap:
            ov_txt = "、".join(f"{s['label']}({s['key']})" for s in overlap[:3])
            summary += f" 其中与异变高发叠加的是 {ov_txt}——既易出异动又偏顺势，最值得盯。"
    return {
        "summary": summary,
        "follow_slots": [s["key"] for s in follows],
        "counter_slots": [s["key"] for s in counters],
        "overlap_slots": [s["key"] for s in overlap],
        "selected": [s["key"] for s in sel],
        "denom": N,
    }


def _median(arr: List[float]) -> Optional[float]:
    if not arr:
        return None
    s = sorted(arr)
    m = len(s) // 2
    return float(s[m]) if len(s) % 2 else round((s[m - 1] + s[m]) / 2, 1)


def analyze_recurrence(dbars: Optional[List[Dict]]) -> Dict:
    """异变后多久会再次异变(日线口径)。

    用日线运行同一套量/幅/仓强度算法(阈值 40, 因日线分布比分钟线平滑)，
    把连续异变日合并成"一轮异变"，统计:
      - 每轮通常持续几天(episode duration)
      - 上一轮结束 -> 下一轮开始的冷却天数(中位/平均)
      - 结束后 1/3/5/7/10 个交易日内再次异变的概率
      - 下一轮与本轮同向的概率
    """
    bars = [b for b in (dbars or []) if str(b.get("time", ""))]
    n = len(bars)
    if n < 80:
        return {"available": False, "reason": f"日线样本不足（{n} 根）"}
    series = burst.compute_series(bars)
    idx = [i for i, s in enumerate(series) if s.get("score", 0) >= DAILY_BURST_TH]
    if len(idx) < 4:
        return {"available": False,
                "reason": f"近 {n} 个交易日仅识别 {len(idx)} 次日线异变，样本不足（阈值 {DAILY_BURST_TH}）"}
    # 连续异变日合并为一轮
    eps: List[List[int]] = []
    for i in idx:
        if eps and i == eps[-1][1] + 1:
            eps[-1][1] = i
        else:
            eps.append([i, i])
    starts = [a for a, _ in eps]
    ends = [b for _, b in eps]
    durs = [b - a + 1 for a, b in eps]
    s2s = [starts[k + 1] - starts[k] for k in range(len(eps) - 1)]
    cool = [starts[k + 1] - ends[k] for k in range(len(eps) - 1)]

    # 每轮方向(该轮首日开盘 -> 末日收盘)
    e_dir = []
    for a, b in eps:
        o = float(bars[a].get("open", 0) or 0)
        c = float(bars[b].get("close", 0) or 0)
        e_dir.append(1 if c >= o else -1)
    same = sum(1 for k in range(len(e_dir) - 1) if e_dir[k] == e_dir[k + 1])
    same_rate = round(same / (len(e_dir) - 1) * 100, 1) if len(e_dir) > 1 else None

    idx_set = set(idx)
    probs: Dict[str, Dict] = {}
    for h in (1, 3, 5, 7, 10):
        elig = [e for _, e in eps if e + h <= n - 1]
        hit = sum(1 for e in elig if any((e + k) in idx_set for k in range(1, h + 1)))
        probs[str(h)] = {"hit": hit, "total": len(elig),
                         "rate": round(hit / len(elig) * 100, 1) if elig else None}

    # 最近几轮异变的日期(供前端展示"最近异变日期")
    recent_eps = []
    for k in range(max(0, len(eps) - 6), len(eps)):
        a, b = eps[k]
        recent_eps.append({
            "start": str(bars[a].get("time", ""))[:10],
            "end": str(bars[b].get("time", ""))[:10],
            "days": b - a + 1,
            "dir": "up" if e_dir[k] > 0 else "down",
            "ago_days": (n - 1) - b,
            "active": b == n - 1,
        })
    last_ep = recent_eps[-1] if recent_eps else None
    rec = {
        "available": True, "lookback_days": n, "threshold": DAILY_BURST_TH,
        "range": [str(bars[0].get("time", ""))[:10], str(bars[-1].get("time", ""))[:10]],
        "events": len(idx), "episodes": len(eps),
        "last_episode": last_ep, "recent_episodes": recent_eps[-4:],
        "episode_median": _median(durs),
        "episode_mean": round(sum(durs) / len(durs), 1) if durs else None,
        "start_median": _median(s2s), "start_mean": round(sum(s2s) / len(s2s), 1) if s2s else None,
        "cool_median": _median(cool), "cool_mean": round(sum(cool) / len(cool), 1) if cool else None,
        "same_dir_rate": same_rate, "probs": probs,
    }
    p7 = probs.get("7", {}).get("rate")
    parts = [f"近 {n} 个交易日共识别 {len(eps)} 轮日线异变（{len(idx)} 天，强度≥{DAILY_BURST_TH}），"
             f"每轮通常持续 {rec['episode_median']} 个交易日。"]
    if rec["cool_median"] is not None:
        parts.append(f"上一轮结束到下一轮开始，中位间隔 {rec['cool_median']} 个交易日（平均 {rec['cool_mean']} 天）；")
    if p7 is not None:
        parts.append(f"结束后 7 个交易日内再异变的概率约 {p7}%；")
    if same_rate is not None:
        parts.append(f"下一轮与本轮同向概率 {same_rate}%。")
    parts.append("异变结束后可先降低盯盘频率，临近常见间隔窗口再提高关注。")
    rec["summary"] = "".join(parts)
    rec["note"] = ("日线口径：量/幅/仓相对前20日异常放大合成强度，日线波动较分钟线平滑，阈值取 "
                   f"{DAILY_BURST_TH}（分钟线为 {BURST_TH}）；连续异变日合并为一轮；概率按每轮结束后 "
                   "N 个交易日内是否出现新异变统计。")
    return rec


def analyze_momentum7(dbars: Optional[List[Dict]], days: int = 7) -> Dict:
    """7日平均动能: 区分"带方向的动能"与"不带方向的能量"。

    - 带方向(动能): 7日累计涨跌 / ATR%、7日平均日涨跌、上涨天数、7日持仓变化。
    - 不带方向(能量): 7日平均异变强度、7日量比 —— 只说明波动大不大, 不代表涨跌方向。
    7日累计涨跌用 ATR 归一化(多少倍 ATR)以消除品种波动差异。
    """
    bars = [b for b in (dbars or []) if str(b.get("time", ""))]
    if len(bars) < days + 25:
        return {"available": False, "reason": "日线样本不足"}
    closes = [float(b.get("close", 0) or 0) for b in bars]
    vols = [float(b.get("volume", 0) or 0) for b in bars]
    holds = [float(b.get("hold", 0) or 0) for b in bars]
    if any(c <= 0 for c in closes[-days - 1:]):
        return {"available": False, "reason": "价格数据异常"}
    rets = [(closes[i] / closes[i - 1] - 1) * 100
            for i in range(len(closes) - days, len(closes))]
    cum = (closes[-1] / closes[-days - 1] - 1) * 100
    avg_ret = sum(rets) / len(rets)
    up_days = sum(1 for r in rets if r > 0)

    # ATR14 相对现价
    trs = []
    for i in range(len(bars) - 14, len(bars)):
        h, l, pc = float(bars[i].get("high", 0) or 0), float(bars[i].get("low", 0) or 0), float(bars[i - 1].get("close", 0) or 0)
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    atr = sum(trs) / len(trs) if trs else 0
    atr_pct = atr / closes[-1] * 100 if closes[-1] else 0
    norm = round(cum / atr_pct, 2) if atr_pct > 0 else None

    series = burst.compute_series(bars)
    avg_score = round(sum(s["score"] for s in series[-days:]) / days, 1) if len(series) >= days else None

    prev = vols[-days - 20:-days] if len(vols) >= days + 20 else vols[:-days]
    pv = sum(prev) / len(prev) if prev else 0
    tv = sum(vols[-days:]) / days
    vol_ratio7 = round(tv / pv, 2) if pv > 0 else None
    hold_chg7 = None
    if len(holds) > days and holds[-days - 1] > 0:
        hold_chg7 = round((holds[-1] / holds[-days - 1] - 1) * 100, 2)

    if norm is not None and norm >= 0.8 and up_days >= 4:
        d, label = "up", "动能偏多"
    elif norm is not None and norm <= -0.8 and up_days <= days // 2:
        d, label = "down", "动能偏空"
    else:
        d, label = "flat", "震荡/无明确方向"
    energy = "高" if (avg_score or 0) >= 40 else ("中" if (avg_score or 0) >= 25 else "低")

    energy_txt = ("带方向的 7 日平均（累计涨跌/ATR、上涨天数、持仓变化）才是趋势动能；"
                  "7 日平均异变强度只代表能量大小，不分多空。")
    summary = (f"近 {days} 个交易日累计 {cum:+.2f}%，波动调整后为 {norm if norm is not None else '—'}×ATR，"
               f"上涨 {up_days}/{days} 天，日均 {avg_ret:+.2f}%；"
               f"7 日平均异变强度 {avg_score if avg_score is not None else '—'}（能量{energy}），"
               f"量比 {vol_ratio7 if vol_ratio7 is not None else '—'}，"
               f"持仓变化 {hold_chg7 if hold_chg7 is not None else '—'}%。结论：{label}。")
    return {
        "available": True, "days": days,
        "cum_pct": round(cum, 2), "avg_daily_pct": round(avg_ret, 2),
        "atr_pct": round(atr_pct, 2), "norm_atr": norm,
        "up_days": up_days, "avg_burst_score": avg_score, "energy": energy,
        "vol_ratio7": vol_ratio7, "hold_chg7": hold_chg7,
        "dir": d, "label": label, "summary": summary, "note": energy_txt,
    }


def analyze_session(symbol: str, name: str = "", period: str = "5", days: int = DEFAULT_DAYS) -> Dict:
    """7日时段规律 + 异变后概率。period 建议用分钟线(5/15)。"""
    per = str(period).lower()
    if per == "daily" or per not in ("1", "5", "15", "30", "60"):
        per = "5"   # 时段分析必须分钟线
    # 多取一些以覆盖 days 个交易日(分钟线每日根数因品种而异)
    bars = data.get_bars(symbol, per, 1600)
    if not bars:
        return {"available": False, "reason": "未获取到分钟数据"}
    series = burst.compute_series(bars)

    # 只保留最近 days 个交易日
    days_set = sorted({str(b.get("time", ""))[:10] for b in bars} - {""})
    if not days_set:
        return {"available": False, "reason": "数据缺少日期"}
    recent_days = days_set[-days:]
    first_day = recent_days[0]

    # ---------- 1. 时段规律 ----------
    # slot -> {bars, burst, calm, score_sum, days:set}
    slot_stat: Dict[str, Dict] = {k: {"bars": 0, "burst": 0, "calm": 0,
                                      "score_sum": 0.0, "days": set()} for k in SLOT_LABEL}
    # 按日 -> 每个时段的异变次数(用于"高发日"判断)
    day_slot_burst: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))

    for b, s in zip(bars, series):
        d = str(b.get("time", ""))[:10]
        if d < first_day:
            continue
        slot = _slot_of(b.get("time", ""))
        if not slot:
            continue
        st = slot_stat[slot]
        st["bars"] += 1
        st["score_sum"] += s["score"]
        st["days"].add(d)
        if s["score"] >= BURST_TH:
            st["burst"] += 1
            day_slot_burst[d][slot] += 1
        elif s["score"] < CALM_TH:
            st["calm"] += 1

    slots = []
    for key in SLOT_LABEL:
        st = slot_stat[key]
        nb = st["bars"]
        if nb == 0:
            continue
        obs_days = len(st["days"])
        # 该时段在 observed days 中有多少天出现过异变
        active_days = sum(1 for d in st["days"] if day_slot_burst[d].get(key, 0) > 0)
        freq = round(st["burst"] / nb * 100, 1)
        calm_freq = round(st["calm"] / nb * 100, 1)
        active_rate = round(active_days / obs_days * 100, 1) if obs_days else 0.0
        avg_score = round(st["score_sum"] / nb, 1)
        slots.append({
            "key": key, "label": SLOT_LABEL[key], "session": SLOT_SESSION[key],
            "obs_days": obs_days, "active_days": active_days,
            "burst_freq": freq, "calm_freq": calm_freq,
            "active_rate": active_rate, "avg_score": avg_score, "bars": nb,
        })
    # 排序: 按开始时间
    slots.sort(key=lambda x: x["key"])

    # 盯盘建议: 异变频率高 / 出现天数多的时段为重点; 盘整频率高的可离线
    hot = sorted([s for s in slots if s["bars"] >= 8],
                 key=lambda x: (x["active_rate"], x["burst_freq"]), reverse=True)
    hot_slots = [s for s in hot if s["active_rate"] >= 40][:4] or hot[:2]
    quiet = sorted([s for s in slots if s["bars"] >= 8],
                   key=lambda x: (x["calm_freq"], -x["burst_freq"]), reverse=True)
    quiet_slots = [s for s in quiet if s["calm_freq"] >= 50][:4]
    hot_txt = "、".join(f"{s['label']}({s['key']} 出现率{int(s['active_rate'])}%)" for s in hot_slots) or "样本不足"
    quiet_txt = "、".join(f"{s['label']}({s['key']} 盘整{int(s['calm_freq'])}%)" for s in quiet_slots) or "无明显盘整窗口"
    advice = (f"把盯盘精力集中在 {hot_txt}；{quiet_txt}，这些时段多为窄幅整理，"
              f"不必长时间盯，可设好价位提醒后离开。")

    # ---------- 1.5 时段与趋势的趋同度 ----------
    try:
        dbars = data.get_bars(symbol, "daily", REC_LOOKBACK)
    except Exception:
        dbars = []
    trend_sync = analyze_trend_sync(symbol, bars, first_day, days, dbars=dbars)
    recurrence = analyze_recurrence(dbars)
    momentum7 = analyze_momentum7(dbars)
    hot_keys = {s["key"] for s in hot_slots}
    ov = summarize_trend_sync(trend_sync, hot_keys=hot_keys)
    trend_sync["summary"] = ov["summary"]
    trend_sync["overlap_slots"] = ov["overlap_slots"]

    # ---------- 2. 异变后概率 ----------
    prob = {"poc": {"up": [0, 0], "down": [0, 0]},
            "engulf": {"up": [0, 0], "down": [0, 0]}}
    detail: List[Dict] = []
    for i, s in enumerate(series):
        if not s["burst"]:
            continue
        d = str(bars[i].get("time", ""))[:10]
        if d < first_day:
            continue
        # 计算突变前 POC
        pre = bars[max(0, i - POC_LOOKBACK):i]
        poc = _poc_of(pre)
        if poc is None:
            continue
        direction = "up" if float(bars[i].get("close", 0)) >= float(bars[i].get("open", 0)) else "down"
        later = bars[i + 1:i + 1 + LOOKAHEAD]
        # POC 回归: 后续任一根的高低区间触及 POC 容差带
        touched = any(float(x.get("low", 1e9)) <= poc * (1 + POC_TOL)
                      and float(x.get("high", 0)) >= poc * (1 - POC_TOL) for x in later)
        # 反向吞没: 任意后续根出现反向吞没
        engulfed = any((_is_bearish_engulf(bars[i], x) if direction == "up"
                        else _is_bullish_engulf(bars[i], x)) for x in later)
        prob["poc"][direction][1] += 1
        prob["engulf"][direction][1] += 1
        if touched:
            prob["poc"][direction][0] += 1
        if engulfed:
            prob["engulf"][direction][0] += 1
        if len(detail) < 40:
            detail.append({"time": str(bars[i].get("time", ""))[:16],
                           "dir": direction, "poc": round(poc, 2),
                           "poc_back": touched, "engulf": engulfed})

    def rate(pair):
        hit, tot = pair
        return {"hit": hit, "total": tot,
                "rate": round(hit / tot * 100, 1) if tot else None}

    # 当前价格与当前 POC(近 POC_LOOKBACK 根分钟线的成交量密集价, 与概率口径一致)
    cur_poc_raw = _poc_of(bars[-POC_LOOKBACK:])
    cur_price = float(bars[-1].get("close", 0) or 0)
    cur_block = {
        "price": round(cur_price, 2) if cur_price else None,
        "poc": round(cur_poc_raw, 2) if cur_poc_raw else None,
        "dist_pct": round((cur_price / cur_poc_raw - 1) * 100, 2) if (cur_poc_raw and cur_price) else None,
        "asof": str(bars[-1].get("time", ""))[:16],
        "lookback": POC_LOOKBACK,
    }
    prob_out = {
        "poc": {"up": rate(prob["poc"]["up"]), "down": rate(prob["poc"]["down"])},
        "engulf": {"up": rate(prob["engulf"]["up"]), "down": rate(prob["engulf"]["down"])},
    }
    tot_all = sum(v[1] for v in prob["poc"].values())
    reliable = tot_all >= 20

    return {
        "available": True,
        "symbol": symbol, "name": name, "period": per,
        "days": len(recent_days), "day_range": [recent_days[0], recent_days[-1]],
        "bars_used": len([b for b in bars if str(b.get("time", ""))[:10] >= first_day]),
        "params": {"days": days, "slot_min": 30, "burst_th": BURST_TH,
                   "calm_th": CALM_TH, "lookahead": LOOKAHEAD,
                   "poc_lookback": POC_LOOKBACK, "poc_tol_pct": round(POC_TOL * 100, 2)},
        "slots": slots, "hot_slots": [s["key"] for s in hot_slots],
        "quiet_slots": [s["key"] for s in quiet_slots], "advice": advice,
        "trend_sync": trend_sync,
        "recurrence": recurrence,
        "momentum7": momentum7,
        "prob": prob_out, "prob_current": cur_block, "prob_detail": detail, "prob_reliable": reliable,
        "note": (f"时段按30分钟槽聚合最近{len(recent_days)}个交易日分钟线；异变=强度≥{BURST_TH}，"
                 f"盘整=强度<{CALM_TH}；概率按突变后{LOOKAHEAD}根内是否触及POC价区/出现反向吞没统计，"
                 f"样本<20笔时仅供参考。"),
    }
