# -*- coding: utf-8 -*-
"""
交易突变时段 (Trading Burst) —— 量/价/仓相对近期基准的异常放大

为什么这样做
-----------
"突变"本质是"当前一根/一段的行为, 显著偏离它自己的近期常态"。绝对阈值(如成交量>10万手)
对不同品种、不同周期毫无意义, 所以全部用**相对自身近期基准的倍数**来度量:

1. 量能突变 vol_ratio = 当根成交量 / 前 W 根均量。放量 2~3 倍以上是资金集中进场的标志。
2. 波动突变 range_ratio = 当根振幅 / 前 W 根平均振幅。急涨急跌、长实体/长影线。
3. 持仓突变 oi_ratio = |当根持仓变化| / 前 W 根平均|持仓变化|。增仓/减仓骤变=新资金快速进出。

基准一律取"前 W 根"(不含当根), 避免自身把自己拉高而失真。三者取显著性的加权和,
映射成 0~100 的突变强度; 超过阈值即为突变点; 邻近的突变点合并成"突变时段"。

每个时段给出: 起止、方向、主导类型、强度、量价仓细节, 并补充:
- 四象限归因: 方向(涨/跌) × 持仓变动(增/减仓) -> 增仓上涨·多头推进 / 减仓上涨·空头回补 /
  增仓下跌·空头推进 / 减仓下跌·多头离场（衰竭住在减仓那两侧）;
- 价格位置: 收盘价在近 120 根区间中的分位 + 距 MA20 偏离, 解决"同一强度在低位是启动、在高位是派发";
- 污染遮罩: 跳空/周末缺口、夜盘首根(外盘联动)、疑似停板/单边收板、临近交割月(制度性减仓)、
  移仓换月(主力连续合约持仓台阶断层) 等可计算的特殊日, 以衰减系数给可信度打折
  （置信度 = 原始强度 × 各 flag 衰减乘积）。移仓换月按「持仓单根跳变≥12% 且价格联动明显更弱」
  识别, 只作用于主力连续合约(末尾0), 避免把价仓齐动的真实资金异动误当换月;
  逐笔多空开平、仓单/库存、装置/地缘等外部数据未接入, 对应遮罩留空不估算;
- 量价仓背离(衰竭): 价格新高/新低但窗口量能或持仓变动走弱, 由独立的 detect_divergence 计算。
  ⚠ 背离是动能减弱的"预警", 不是择时点, 可能先背离再冲高/再下跌。

数据来自新浪分钟/日线(volume/hold 齐全), 无额外数据源, 跟随用户当前查看的周期。
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Dict, List, Optional

from . import data

W = 20            # 近期基准窗口(根)
GAP = 2           # 相邻突变点合并为同一时段的间隔容忍(根)
THRESHOLD = 58    # 突变强度阈值(0~100)
MIN_BARS = 30     # 低于此根数不分析

# 遮罩衰减系数: 这些日子产生的是"真突变、假信号", 不进信号列表, 只给同日信号打折
DECAY = {
    "gap": 0.85,         # 普通隔夜/休市跳空
    "weekend_gap": 0.70, # 周末缺口(周五夜盘+周一跳空): 单列、不并入实体突变强度排名
    "night_open": 0.80,  # 夜盘开盘首根(跟随外盘重定价)
    "limit": 0.80,       # 疑似停板/单边收板
    "delivery": 0.50,    # 临近交割月(制度性减仓)
    "pre_holiday": 0.85, # 长假前1~2个交易日(节前避险/保证金上调→系统性减仓)
    "delivery_rule": 0.50,  # 交割月前一月第15交易日起制度日(保证金上调/限仓)
    "holiday_open": 0.85,  # 长假后首个交易日(情绪集中释放)
    "rollover": 0.45,      # 移仓换月(主力连续合约持仓台阶断层, 持仓维度失真、非真实资金异动)
}
PERIOD_LABELS = {"5": "5分钟", "15": "15分钟", "30": "30分钟", "60": "60分钟", "daily": "日线"}
PERIOD_MIN = {"1": 1, "5": 5, "15": 15, "30": 30, "60": 60, "daily": 1440}
# 突变后观察多少根K线来判定"这次异常有没有走出来"
PERIOD_FWD = {"1": 20, "5": 12, "15": 8, "30": 6, "60": 4, "daily": 5}
OUTCOME_CN = {
    "continue": "延续", "fade": "衰竭", "reverse": "反向",
    "sweep": "扫流动性后收回", "pending": "未确认",
}


def _sma_prev(vals: List[float], i: int, w: int) -> Optional[float]:
    """前 w 根(不含 i)的均值; 不足 w 根则用已有的前面几根, 至少 3 根才算有效。"""
    lo = max(0, i - w)
    seg = vals[lo:i]
    if len(seg) < 3:
        return None
    return sum(seg) / len(seg)


def _strength(ratio: Optional[float], k: float = 1.0) -> float:
    """把"倍数"映射成 0~100 的显著性: ratio=1->0, 越高越接近100, k 控制斜率。"""
    if ratio is None or ratio <= 1:
        return 0.0
    return round(100 * (1 - math.exp(-k * (ratio - 1))), 1)


def _dir_cn(seg: List[Dict]) -> str:
    if not seg:
        return "—"
    first, last = seg[0], seg[-1]
    o = first.get("open", first.get("close", 0))
    c = last.get("close", 0)
    return "上涨" if c >= o else "下跌"


def _fmt_hands(v: float) -> str:
    """持仓变动(手) 的紧凑显示: +8.5万 / -3466。"""
    try:
        v = float(v)
    except Exception:
        return "—"
    if abs(v) >= 10000:
        return f"{v / 10000:+.2f}万"
    return f"{v:+.0f}"


def compute_series(bars: List[Dict], threshold: float = THRESHOLD) -> List[Dict]:
    """对给定K线逐根计算突变强度序列(供突变面板与时段分析复用)。"""
    n = len(bars or [])
    if not n:
        return []
    closes = [float(b.get("close", 0)) for b in bars]
    volumes = [float(b.get("volume", 0) or 0) for b in bars]
    holds = [float(b.get("hold", 0) or 0) for b in bars]
    ranges = []
    for b in bars:
        c = float(b.get("close", 0)) or 1
        ranges.append((float(b.get("high", 0)) - float(b.get("low", 0))) / c * 100)
    dhold = [0.0] + [abs(holds[i] - holds[i - 1]) for i in range(1, n)]

    series: List[Dict] = []
    for i, b in enumerate(bars):
        vol_r = None
        avg_v = _sma_prev(volumes, i, W)
        if avg_v and avg_v > 0:
            vol_r = volumes[i] / avg_v
        rng_r = None
        avg_rng = _sma_prev(ranges, i, W)
        if avg_rng and avg_rng > 0:
            rng_r = ranges[i] / avg_rng
        oi_r = None
        avg_dh = _sma_prev(dhold, i, W)
        if avg_dh and avg_dh > 0:
            oi_r = dhold[i] / avg_dh

        sv = _strength(vol_r, 0.9)
        sr = _strength(rng_r, 1.0)
        so = _strength(oi_r, 0.85)
        score = round(0.45 * sv + 0.35 * sr + 0.20 * so, 1)
        c = closes[i]
        pc = closes[i - 1] if i > 0 else c
        chg = (c - pc) / pc * 100 if pc else 0
        hold_chg = (holds[i] - holds[i - 1]) if i > 0 else 0.0
        series.append({
            "time": str(b.get("time", ""))[:19],
            "score": score,
            "vol_ratio": round(vol_r, 2) if vol_r is not None else None,
            "range_ratio": round(rng_r, 2) if rng_r is not None else None,
            "oi_ratio": round(oi_r, 2) if oi_r is not None else None,
            "change": round(chg, 2),
            "close": round(c, 4),
            "volume": round(volumes[i], 0),
            "hold": round(holds[i], 0),
            "hold_chg": round(hold_chg, 0),
            "burst": score >= threshold,
        })
    return series


# ---------------- 污染遮罩: 特殊日识别 ----------------
def _parse_dt(t: str) -> Optional[datetime]:
    s = str(t or "")[:19]
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def _trading_day_str(t: str) -> str:
    """夜盘(18点后)归属次一交易日, 用于匹配日线级的特殊日。"""
    d = str(t or "")[:10]
    try:
        h = int(str(t or "")[11:13])
    except ValueError:
        return d
    if h >= 18:
        try:
            return (datetime.strptime(d, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
        except ValueError:
            return d
    return d


def _daily_context(symbol: str, period: str) -> Dict:
    """日线级的特殊日: 疑似停板/单边收板日、长假前/后、交割月制度日。仅用已有日线, 取不到就留空。"""
    ctx = {
        "extreme_days": set(), "holiday_open": set(), "pre_holiday_days": set(),
        "delivery_rule_days": set(), "delivery_rule_txt": "",
        "delivery": False, "delivery_txt": "", "calendar": None,
    }
    try:
        dbars = data.get_bars(symbol, "daily", 240)
    except Exception:
        dbars = []
    # 接入交易日历: 长假前1~2日 / 长假后首日 / 交割月制度日(用交易日间隔识别, 不依赖会过期的假期表)
    try:
        from . import trading_calendar
        cal = trading_calendar.analyze_calendar(symbol, dbars)
        ctx["calendar"] = cal
        ctx["pre_holiday_days"] = cal.get("pre_holiday_days", set())
        # 用日历的节后首日(更完整); 兼容保留原间隔识别结果
        ctx["holiday_open"] = set(cal.get("holiday_open_days", set())) | ctx["holiday_open"]
        dl = cal.get("delivery", {})
        if dl.get("applicable"):
            ctx["delivery_rule_days"] = dl.get("delivery_month_days", set())
            ctx["delivery_rule_txt"] = dl.get("txt", "")
    except Exception:
        pass
    for i in range(1, len(dbars)):
        # 相邻交易日间隔 >= 4 个自然日 -> 前面休市 >= 3 天(长假), 当天为长假后首日
        try:
            d0 = datetime.strptime(str(dbars[i - 1].get("time", ""))[:10], "%Y-%m-%d")
            d1 = datetime.strptime(str(dbars[i].get("time", ""))[:10], "%Y-%m-%d")
            if (d1 - d0).days >= 4:
                ctx["holiday_open"].add(d1.strftime("%Y-%m-%d"))
        except ValueError:
            pass
    for i in range(1, len(dbars)):
        b = dbars[i]
        pc = float(dbars[i - 1].get("close", 0) or 0)
        c = float(b.get("close", 0) or 0)
        h = float(b.get("high", 0) or 0)
        lo = float(b.get("low", 0) or 0)
        if pc <= 0 or c <= 0:
            continue
        chg = (c - pc) / pc * 100
        at_edge = (h <= lo) or (abs(c - h) < 1e-6) or (abs(c - lo) < 1e-6)
        if abs(chg) >= 6.5 or (at_edge and abs(chg) >= 4.5):
            ctx["extreme_days"].add(str(b.get("time", ""))[:10])
    # 具体月份合约: 临近交割月(交割月前一月) -> 制度性减仓, 持仓信号失真
    import re
    m = re.match(r"^([A-Za-z]+)(\d{2})(\d{2})$", str(symbol or "").strip())
    if m:
        yy, mm = 2000 + int(m.group(2)), int(m.group(3))
        now = datetime.now()
        # 当前日期已进入交割月或交割月前一月
        cur_idx = now.year * 12 + now.month
        expiry_idx = yy * 12 + mm
        if 0 <= expiry_idx - cur_idx <= 1:
            ctx["delivery"] = True
            ctx["delivery_txt"] = f"{yy}-{mm:02d} 合约临近交割月(保证金上调/自然人限仓→制度性减仓)"
    return ctx


def _rollover_jumps(bars: List[Dict], symbol: str = "") -> Dict[int, Dict]:
    """识别主力连续合约的移仓换月持仓断层。

    换月=主力席位从旧月份合约切到新月份合约, 连续行情的持仓量会出现单根台阶式跳变
    (整日/整根持仓骤增或骤减 ≥12%), 但价格是两合约连续报价、不会同步跳这么多。
    用「持仓单根跳变≥12% 且价格联动明显更弱」识别, 避免把价仓齐动的真实资金异动误判成换月。
    仅作用于主力连续合约(末尾0, 如 V0/MA0); 具体月份合约不会换月(其减仓由 delivery 遮罩覆盖)。
    返回 {bar_index: {"hp": 持仓跳变%, "cp": 价格变化%}}。
    """
    import re
    if not re.match(r"^[A-Za-z]+0$", str(symbol or "").strip()):
        return {}
    out: Dict[int, Dict] = {}
    for i in range(1, len(bars or [])):
        h0 = float(bars[i - 1].get("hold", 0) or 0)
        h1 = float(bars[i].get("hold", 0) or 0)
        c0 = float(bars[i - 1].get("close", 0) or 0)
        c1 = float(bars[i].get("close", 0) or 0)
        if h0 <= 0 or c0 <= 0:
            continue
        hp = (h1 - h0) / h0 * 100
        cp = (c1 - c0) / c0 * 100
        if abs(hp) >= 12 and abs(cp) <= max(1.5, abs(hp) * 0.2):
            out[i] = {"hp": round(hp, 1), "cp": round(cp, 2)}
    return out


def _weekend_gap_kind(dt: datetime, prev_dt: Optional[datetime]) -> str:
    """识别周末缺口的首根K线归属。

    国内商品期货: 周五夜盘(21:00~次日凌晨)与下周一开盘之间是最长的一次休市,
    这段跳空既不是普通隔夜也不是长假, 单列为「周末缺口」——因为周一开盘首根常因
    周末集中挂单而量能虚高、霸占强度榜首, 但它不代表品种自身的持续动能。

    返回: "weekend_open"(周一/周五夜盘的首根) / "friday_night"(周五夜盘首根) / ""。
    """
    if not dt:
        return ""
    wd = dt.weekday()  # 0=周一 ... 4=周五
    hour = dt.hour
    # 周五夜盘: 周五 20:00 之后开盘
    if wd == 4 and hour >= 20:
        return "friday_night"
    # 周一开盘首根: 周一 09:00 日盘 或 周一夜盘(部分品种周一无夜盘, 有则算)
    if wd == 0 and (hour == 9 or hour >= 20 or hour < 4):
        return "weekend_open"
    # 其它: 若上一根在周五夜盘之后(自然日间隔>=3天且跨周末), 也归周末缺口
    if prev_dt and wd == 0:
        return "weekend_open"
    return ""


def _session_opens(bars: List[Dict], period: str) -> Dict[int, Dict]:
    """标出每个交易时段的首根K线, 以及跳空幅度 / 夜盘首根 / 周末缺口。"""
    out: Dict[int, Dict] = {}
    per_min = PERIOD_MIN.get(str(period).lower(), 240)
    n = len(bars)
    prev_close = None
    prev_dt = None
    for i, b in enumerate(bars):
        t = str(b.get("time", ""))
        dt = _parse_dt(t)
        o = float(b.get("open", 0) or 0)
        c = float(b.get("close", 0) or 0)
        is_open = False
        if i == 0:
            is_open = False  # 首根没有前收, 不判跳空
        elif per_min >= 1440:
            is_open = True
            gap = (o / prev_close - 1) * 100 if prev_close else 0.0
            if abs(gap) >= 0.5:
                wk = _weekend_gap_kind(dt, prev_dt)
                out[i] = {"gap": round(gap, 2), "night_open": False,
                          "weekend_gap": wk, "gap_flag": not wk}
        elif dt and prev_dt:
            gap_min = (dt - prev_dt).total_seconds() / 60.0
            if gap_min > 90:  # 午休/收盘/隔夜/周末之后的首根
                is_open = True
                gap = (o / prev_close - 1) * 100 if prev_close else 0.0
                is_night = dt.hour >= 20 or dt.hour < 4
                if abs(gap) >= 0.3 or is_night:
                    wk = _weekend_gap_kind(dt, prev_dt)
                    out[i] = {
                        "gap": round(gap, 2),
                        "gap_flag": abs(gap) >= 0.3 and not wk,
                        "night_open": is_night and not wk,  # 周末缺口单列, 不再重复打夜盘首根
                        "weekend_gap": wk,
                    }
        if c > 0:
            prev_close = c
        if dt:
            prev_dt = dt
    return out


def _quadrant(direction: str, oi_dir: str) -> Dict:
    up = direction == "上涨"
    add = oi_dir == "增仓"
    if oi_dir == "持平":
        return {"quad": "flat", "quad_cn": f"{direction}·换手", "quad_note": "持仓净变动很小，多为换手/移仓"}
    if up and add:
        return {"quad": "long_push", "quad_cn": "增仓上涨", "quad_note": "多头推进：新资金进场推动上涨"}
    if up and not add:
        return {"quad": "short_cover", "quad_cn": "减仓上涨", "quad_note": "空头回补：平仓盘推动，动能易衰竭"}
    if (not up) and add:
        return {"quad": "short_push", "quad_cn": "增仓下跌", "quad_note": "空头推进：新资金进场打压"}
    return {"quad": "long_exit", "quad_cn": "减仓下跌", "quad_note": "多头离场：砍仓/止损推动，易接近尾声"}


def _calc_outcome(bars: List[Dict], s1: int, seg: Dict, fwd_n: int) -> Dict:
    """观察突变后 fwd_n 根K线: 顺向/逆向幅度、是否破极值、是否先扫反向再收回, 并算衰竭分。

    结果只是对"已经发生的后续K线"的客观描述, 用于校准"强≠一定延续/强≠一定反向", 不是预测。
    """
    n = len(bars)
    end = min(n, s1 + 1 + fwd_n)
    avail = max(0, end - (s1 + 1))
    entry = float(seg.get("end_close") or 0)
    base = {
        "fwd_horizon": fwd_n, "fwd_avail": avail,
        "fwd_fav": None, "fwd_adv": None, "fwd_broke": None, "fwd_final": None,
        "exhaustion": None, "exhaustion_level": "—",
        "outcome": "pending", "outcome_cn": OUTCOME_CN["pending"],
        "outcome_note": f"后续K线不足（{avail}/{fwd_n} 根），尚未确认",
    }
    if avail <= 0 or entry <= 0:
        return base
    up = seg.get("direction") == "上涨"
    fut = bars[s1 + 1:end]
    highs = [float(b.get("high", 0) or 0) for b in fut]
    lows = [float(b.get("low", 0) or 0) for b in fut]
    closes = [float(b.get("close", 0) or 0) for b in fut]
    seg_hi, seg_lo = float(seg.get("high") or entry), float(seg.get("low") or entry)
    rng = max(0.0, (seg_hi - seg_lo) / entry * 100)
    unit = max(0.25, rng)  # 以该段自身波幅为一个单位, 至少 0.25%
    if up:
        fav = (max(highs) - entry) / entry * 100
        adv = (entry - min(lows)) / entry * 100
        broke = max(highs) > seg_hi
        i_fav = highs.index(max(highs))
        i_adv = lows.index(min(lows))
    else:
        fav = (entry - min(lows)) / entry * 100
        adv = (max(highs) - entry) / entry * 100
        broke = min(lows) < seg_lo
        i_fav = lows.index(min(lows))
        i_adv = highs.index(max(highs))
    fav, adv = max(0.0, fav), max(0.0, adv)
    final = (closes[-1] - entry) / entry * 100 * (1 if up else -1)
    confirmed = avail >= min(fwd_n, 3)
    if not confirmed:
        oc = "pending"
    elif fav >= 0.8 * unit and broke and adv < 0.6 * unit:
        oc = "continue"
    elif adv >= 0.8 * unit and fav < 0.5 * unit:
        oc = "reverse"
    elif adv >= 0.6 * unit and fav >= 0.5 * unit:
        if i_adv < i_fav and final > 0:
            oc = "sweep"
        elif final < 0:
            oc = "reverse"
        else:
            oc = "fade"
    else:
        oc = "fade"
    # 衰竭分: 顺向没跟上(55) + 回撤吃掉顺向幅度(30) + 没创极值(10) + 本身是强突变(5)
    follow_ok = min(1.0, fav / max(0.8 * unit, 0.01))
    give_back = min(1.0, adv / max(fav, 0.3 * unit))
    ex = 55 * (1 - follow_ok) + 30 * give_back + (0 if broke else 10) + (5 if float(seg.get("score") or 0) >= 78 else 0)
    ex = round(max(0.0, min(100.0, ex)), 1)
    ex_lv = "高" if ex >= 65 else ("中" if ex >= 40 else "低")
    if oc == "continue":
        note = f"沿突变方向继续走并破出区间极值：顺向最大 {fav:.2f}%，逆向回撤 {adv:.2f}%"
    elif oc == "reverse":
        note = f"突变后反向运行：逆向 {adv:.2f}% 超过顺向 {fav:.2f}%，原方向被打断"
    elif oc == "sweep":
        note = f"先反向扫了一下（{adv:.2f}%）再收回，顺向最大 {fav:.2f}%"
    elif oc == "fade":
        note = f"突变后未走出：顺向仅 {fav:.2f}%、逆向 {adv:.2f}%" + ("，未破区间极值" if not broke else "")
    else:
        note = f"观察中：已走 {avail}/{fwd_n} 根，顺向 {fav:.2f}% / 逆向 {adv:.2f}%"
    base.update({
        "fwd_fav": round(fav, 2), "fwd_adv": round(adv, 2),
        "fwd_broke": bool(broke), "fwd_final": round(final, 2),
        "exhaustion": ex, "exhaustion_level": ex_lv,
        "outcome": oc, "outcome_cn": OUTCOME_CN[oc], "outcome_note": note,
    })
    return base


def _build_segments(bars: List[Dict], series: List[Dict], period: str,
                    symbol: str = "", daily_ctx: Optional[Dict] = None) -> List[Dict]:
    """把逐根突变点合并为时段, 并补齐四象限/价格位置/遮罩/可信度。"""
    n = len(bars)
    burst_idx = [i for i, s in enumerate(series) if s["burst"]]
    if not burst_idx:
        return []
    if daily_ctx is None:
        daily_ctx = _daily_context(symbol, period)
    opens = _session_opens(bars, period)
    rollover = _rollover_jumps(bars, symbol)   # 主力连续合约移仓换月持仓断层
    # 价格位置基准(按月滚动): 以该段末根往前 look 根为区间, 避免早期段落在最新区间之外
    closes = [float(b.get("close", 0) or 0) for b in bars]
    look = min(n, 120)

    groups: List[List[int]] = []
    cur = [burst_idx[0]]
    for idx in burst_idx[1:]:
        if idx - cur[-1] <= GAP:
            cur.append(idx)
        else:
            groups.append(cur)
            cur = [idx]
    groups.append(cur)

    segments: List[Dict] = []
    for g in groups:
        s0, s1 = g[0], g[-1]
        sg = series[s0:s1 + 1]
        peak = max(sg, key=lambda x: x["score"])
        peak_score = peak["score"]
        peak_i = next((i for i in range(s0, s1 + 1) if series[i] is peak), s0)
        parts = {
            "放量": peak.get("vol_ratio") or 0,
            "急波动": peak.get("range_ratio") or 0,
            "增/减仓": peak.get("oi_ratio") or 0,
        }
        main_raw = max(parts, key=parts.get)
        lo = min(float(bars[i].get("low", 0)) for i in g)
        hi = max(float(bars[i].get("high", 0)) for i in g)
        direction = _dir_cn([bars[i] for i in g])
        level = "强" if peak_score >= 78 else ("中" if peak_score >= 66 else "弱")
        seg_open = float(bars[s0].get("open", 0)) or float(bars[s0].get("close", 1))
        seg_close = float(bars[s1].get("close", 0))
        pct = (seg_close - seg_open) / seg_open * 100 if seg_open else 0.0

        # 持仓净变动(该段首根前一根 -> 末根)
        hold_before = float(bars[s0 - 1].get("hold", 0) or 0) if s0 > 0 else float(bars[s0].get("hold", 0) or 0)
        hold_end = float(bars[s1].get("hold", 0) or 0)
        oi_chg = hold_end - hold_before if hold_before > 0 else 0.0
        oi_chg_pct = (oi_chg / hold_before * 100) if hold_before > 0 else 0.0
        peak_hold_chg = float(series[peak_i].get("hold_chg", 0) or 0)
        oi_dir = "增仓" if oi_chg > 0 else ("减仓" if oi_chg < 0 else "持平")
        if abs(oi_chg_pct) < 0.005:
            oi_dir = "持平"
        quad = _quadrant(direction, oi_dir)
        main_type = oi_dir if main_raw == "增/减仓" else main_raw
        # 主导类型只看峰值K线偏离常态最大的维度(量/振幅/仓), 会掩盖"整段持仓净增"这类
        # 有意义的资金信号(如甲醇 放量但整段增7.5万)。当持仓净变动显著(≥3%)且主导维度
        # 不是持仓时, 合并显示"放量·增仓", 让两者都在一行看清, 不再自相矛盾。
        if main_type in ("放量", "急波动") and abs(oi_chg_pct) >= 3 and oi_dir != "持平":
            type_full = f"{main_type}·{oi_dir}"
        else:
            type_full = main_type

        # 价格位置(0=区间最低, 100=区间最高): 以该段末根往前 look 根的区间为准
        seg_slice = bars[max(0, s1 - look + 1):s1 + 1]
        win_lo = min((float(b.get("low", 0) or 0) for b in seg_slice), default=0.0)
        win_hi = max((float(b.get("high", 0) or 0) for b in seg_slice), default=0.0)
        c_now = float(bars[s1].get("close", 0) or 0)
        price_pos = round((c_now - win_lo) / (win_hi - win_lo) * 100, 1) if win_hi > win_lo else 50.0
        price_pos = max(0.0, min(100.0, price_pos))
        pos_cn = "低位" if price_pos < 25 else ("偏高" if price_pos >= 75 else ("中位" if 40 <= price_pos <= 60 else ("中低" if price_pos < 40 else "中高")))
        ma20 = sum(closes[max(0, s1 - 19):s1 + 1]) / max(1, len(closes[max(0, s1 - 19):s1 + 1]))
        ma20_dist = round((c_now / ma20 - 1) * 100, 2) if ma20 else None

        # 污染遮罩
        flags: List[Dict] = []
        seen = set()

        def add_flag(code: str, label: str, tip: str):
            if code in seen:
                return
            seen.add(code)
            flags.append({"code": code, "label": label, "decay": DECAY[code], "tip": tip})

        seg_gap = None
        seg_weekend = None  # 周末缺口: 单列为独立日历层, 不并入实体突变强度排名
        for i in range(s0, s1 + 1):
            op = opens.get(i)
            if not op:
                continue
            if op.get("gap_flag") and seg_gap is None:
                seg_gap = op.get("gap", 0)
            if op.get("weekend_gap") and seg_weekend is None:
                seg_weekend = {"kind": op.get("weekend_gap"), "gap": op.get("gap", 0)}
            if op.get("night_open"):
                add_flag("night_open", "夜盘首根", "夜盘开盘首根跟随外盘重定价，属输入型跳变，与品种自发信号分开看")
        if seg_gap is not None and seg_weekend is None:
            add_flag("gap", f"跳空{seg_gap:+.2f}%", "普通隔夜/休市后的开盘跳空，缺口不并入实体动能")
        if seg_weekend is not None:
            wk_name = "周五夜盘" if seg_weekend["kind"] == "friday_night" else "周一开盘"
            add_flag("weekend_gap", f"周末缺口{seg_weekend['gap']:+.2f}%",
                     f"周末最长休市后的{wk_name}跳空：周末集中挂单致量能虚高，已单列、不并入实体突变强度排名")
        seg_days = {_trading_day_str(bars[i].get("time", "")) for i in g}
        if any(d in daily_ctx.get("extreme_days", set()) for d in seg_days):
            add_flag("limit", "疑似停板", "收在最高/最低且幅度≥4.5%（或≥6.5%单边）：封板时放量≠主动成交意愿")
        if any(d in daily_ctx.get("pre_holiday_days", set()) for d in seg_days):
            add_flag("pre_holiday", "长假前1~2日", "长假前交易所上调保证金/停板幅度+节前避险减仓，全品种共振，属系统性而非品种信号")
        if any(d in daily_ctx.get("holiday_open", set()) for d in seg_days):
            add_flag("holiday_open", "长假后首日", "休市≥4天后的首个交易日：情绪集中释放/补涨补跌，属系统性而非品种自身信号")
        if any(d in daily_ctx.get("delivery_rule_days", set()) for d in seg_days):
            add_flag("delivery_rule", "交割月制度日", daily_ctx.get("delivery_rule_txt", "交割月前一月第15交易日起保证金上调/自然人限仓，制度性减仓"))
        elif daily_ctx.get("delivery"):
            add_flag("delivery", "临近交割月", daily_ctx.get("delivery_txt", "制度性减仓，持仓维度失真"))
        # 移仓换月: 段内(含段首前一根)持仓单根台阶跳变≥12%且价格不联动 -> 持仓口径断层, 非真实资金异动
        ro_hits = [rollover[i] for i in range(s0, s1 + 1) if i in rollover]
        if ro_hits:
            ro = max(ro_hits, key=lambda x: abs(x["hp"]))
            add_flag("rollover", f"移仓换月{ro['hp']:+.1f}%",
                     f"主力连续合约换月致持仓单根跳变 {ro['hp']:+.1f}%（同期价格仅 {ro['cp']:+.2f}%），属合约切换的持仓口径断层、非真实资金异动，持仓维度失真")
        decay = 1.0
        for f in flags:
            decay *= f["decay"]
        trust_score = round(peak_score * decay, 1)

        desc_bits = []
        if peak.get("vol_ratio"):
            desc_bits.append(f"量能放大至 {peak['vol_ratio']} 倍")
        if peak.get("range_ratio"):
            desc_bits.append(f"振幅 {peak['range_ratio']} 倍")
        if peak.get("oi_ratio"):
            desc_bits.append(f"持仓变化 {peak['oi_ratio']} 倍")
        reading = f"{'、'.join(desc_bits) if desc_bits else '行为偏离常态'}，{direction} {abs(pct):.2f}%；" \
                  f"{quad['quad_note']}；持仓净变动 {_fmt_hands(oi_chg)} 手。"
        if flags:
            reading += " ⚠ 存在特殊日遮罩（" + "、".join(f["label"] for f in flags) + "），可信度已打折。"
        # 周期内分位: 5分钟天然比日线易高分, 看分位比跨周期比绝对分更可靠
        sc_all = sorted(x["score"] for x in series)
        pctile = round(sum(1 for v in sc_all if v <= peak_score) / len(sc_all) * 100) if sc_all else 50

        seg_obj = {
            "start_time": series[s0]["time"],
            "end_time": series[s1]["time"],
            "peak_time": series[peak_i]["time"],
            "bars": len(g),
            "direction": direction,
            "main_type": main_type,
            "main_type_full": type_full,
            "main_type_raw": main_raw,
            "score": peak_score,
            "level": level,
            "low": round(lo, 4),
            "high": round(hi, 4),
            "start_close": series[s0]["close"],
            "end_close": series[s1]["close"],
            "pct": round(pct, 2),
            "peak_vol_ratio": peak.get("vol_ratio"),
            "peak_range_ratio": peak.get("range_ratio"),
            "peak_oi_ratio": peak.get("oi_ratio"),
            "hold_chg": round(oi_chg, 0),
            "hold_chg_pct": round(oi_chg_pct, 3),
            "peak_hold_chg": round(peak_hold_chg, 0),
            "oi_dir": oi_dir,
            "quad": quad["quad"],
            "quad_cn": quad["quad_cn"],
            "quad_note": quad["quad_note"],
            "price_pos": price_pos,
            "price_pos_cn": pos_cn,
            "ma20_dist": ma20_dist,
            "flags": flags,
            "weekend_gap": seg_weekend,  # 周末缺口单列信息(kind/gap), 否则 None
            "decay": round(decay, 3),
            "trust_score": trust_score,
            "score_pctile": pctile,
            "reading": reading,
        }
        seg_obj.update(_calc_outcome(bars, s1, seg_obj, PERIOD_FWD.get(str(period).lower(), 5)))
        segments.append(seg_obj)
    segments.sort(key=lambda x: x["start_time"])
    return segments


# ---------------- 派生端倪: 强度斜率 / 高潮后反向 / 强后无继 ----------------
def _hours_between(t1: str, t2: str) -> float:
    a, b = _parse_dt(t1), _parse_dt(t2)
    if not a or not b:
        return 1e9
    return (b - a).total_seconds() / 3600.0


def detect_signals(segments: List[Dict], period: str) -> List[Dict]:
    """从突变序列里提炼值得复核的形态(端倪, 不是买卖信号)。

    - 三鼓而竭: 同向连续 >=3 段且强度逐段递减、最新 <70 -> 动能一段比一段弱;
    - 高潮后反向: 曾出现 >=90 的极值, 随后较短时间窗口内出现反向 >=75;
    - 强后无继: 最近一段强度 >=78 但后续验证为"衰竭"(放量没走出)。
    """
    segs = segments or []
    if len(segs) < 2:
        return []
    gap_limit = 24 * 7 if str(period).lower() == "daily" else 48.0
    out: List[Dict] = []
    # 1) 三鼓而竭
    runs: List[List[Dict]] = []
    cur = [segs[0]]
    for x in segs[1:]:
        if x["direction"] == cur[-1]["direction"] and _hours_between(cur[-1]["start_time"], x["start_time"]) <= gap_limit:
            cur.append(x)
        else:
            runs.append(cur)
            cur = [x]
    runs.append(cur)
    for run in runs:
        if len(run) >= 3:
            last3 = run[-3:]
            sc = [float(x["score"]) for x in last3]
            if sc[0] > sc[1] > sc[2] and sc[2] < 70:
                out.append({
                    "type": "slope",
                    "title": "三鼓而竭",
                    "tone": "warn",
                    "time": last3[-1]["start_time"],
                    "direction": last3[-1]["direction"],
                    "desc": f"{last3[-1]['direction']}方向连续 {len(run)} 段突变，强度 {sc[0]:.0f}→{sc[1]:.0f}→{sc[2]:.0f} 逐段递减，"
                            f"最新已降到 {sc[2]:.0f}（<70）：同向动能一段比一段弱，追单需谨慎。",
                })
    # 2) 高潮后反向
    for i, a in enumerate(segs):
        if float(a["score"]) < 90:
            continue
        for b in segs[i + 1:]:
            if _hours_between(a["start_time"], b["start_time"]) > gap_limit:
                break
            if b["direction"] == a["direction"]:
                continue
            if float(b["score"]) >= 75:
                out.append({
                    "type": "climax",
                    "title": "高潮后反向",
                    "tone": "warn",
                    "time": b["start_time"],
                    "direction": b["direction"],
                    "desc": f"{a['start_time'][5:16]} 曾出现{a['direction']}强度 {a['score']:.0f} 的极值脉冲，随后 {b['start_time'][5:16]} "
                            f"紧接反向（{b['direction']}）强度 {b['score']:.0f}：属高潮后快速反向的端倪，需看是否破前高/前低确认，不能单凭一条追反向。",
                })
            break
    # 3) 强后无继(仅最近一段)
    last = segs[-1]
    if float(last["score"]) >= 78 and last.get("outcome") == "fade":
        out.append({
            "type": "no_follow",
            "title": "强后无继",
            "tone": "warn",
            "time": last["start_time"],
            "direction": last["direction"],
            "desc": f"最近一段强度 {last['score']:.0f}，但后续 {last.get('fwd_horizon', 5)} 根K线未延续"
                    f"（顺向 {last.get('fwd_fav', 0):.2f}% / 逆向 {last.get('fwd_adv', 0):.2f}%）："
                    f"资金用力但没走出来，衰竭分 {last.get('exhaustion', '—')}。",
        })
    out.sort(key=lambda x: x["time"], reverse=True)
    return out[:4]


def _outcome_stats(segments: List[Dict], fwd_n: int) -> Dict:
    """统计本周期历史突变的后续结果分布, 并按强度>=78 / <78 分组对照。"""
    keys = ("continue", "fade", "reverse", "sweep", "pending")

    def tally(lst):
        return {k: sum(1 for x in lst if x.get("outcome") == k) for k in keys}

    def brief(lst):
        c = tally(lst)
        n = sum(c[k] for k in keys if k != "pending")
        return {
            "n": len(lst), "confirmed": n, "counts": c,
            "continue_rate": round(c["continue"] / n * 100) if n else None,
            "reverse_rate": round(c["reverse"] / n * 100) if n else None,
            "fade_rate": round(c["fade"] / n * 100) if n else None,
            "avg_fav": (round(sum(float(x.get("fwd_fav") or 0) for x in lst if x.get("outcome") != "pending") /
                              n, 2) if n else None),
            "avg_adv": (round(sum(float(x.get("fwd_adv") or 0) for x in lst if x.get("outcome") != "pending") /
                              n, 2) if n else None),
        }

    strong = [x for x in segments if float(x.get("score") or 0) >= 78]
    weak = [x for x in segments if float(x.get("score") or 0) < 78]
    return {
        "horizon": fwd_n,
        "counts": tally(segments),
        "all": brief(segments),
        "strong": brief(strong),
        "weak": brief(weak),
    }


# ---------------- 量价仓背离(衰竭) ----------------
def detect_divergence(bars: List[Dict], series: List[Dict], period: str = "daily") -> Dict:
    """价格摆动新高/新低, 但窗口量能或持仓变动走弱 -> 顶/底背离(动能衰竭预警)。

    顶背离: P2 价格 > P1, 且 (V2 < V1×0.8 或 ΔOI2 < ΔOI1); ΔOI 由正转负升级为强衰竭。
    底背离: P2 价格 < P1, 且 (V2 < V1×0.8 或 ΔOI2 > ΔOI1); ΔOI 由负转正升级为强衰竭。
    ⚠ 背离是"动能减弱"的预警, 不是择时点, 常见背离后仍先冲高/再下探。
    """
    n = len(bars or [])
    if n < MIN_BARS:
        return {"available": False, "events": [], "count": 0,
                "note": "K线不足，无法检测背离"}
    k = 5 if str(period).lower() == "daily" else 4
    highs = [float(b.get("high", 0) or 0) for b in bars]
    lows = [float(b.get("low", 0) or 0) for b in bars]
    vols = [float(b.get("volume", 0) or 0) for b in bars]
    holds = [float(b.get("hold", 0) or 0) for b in bars]
    sh, sl = [], []
    for i in range(k, n - k):
        if highs[i] >= max(highs[i - k:i + k + 1]) and highs[i] > max(highs[i - k:i]):
            sh.append(i)
        if lows[i] <= min(lows[i - k:i + k + 1]) and lows[i] < min(lows[i - k:i]):
            sl.append(i)

    def feat(i: int):
        a, b = max(0, i - k), min(n, i + k + 1)
        v = max(vols[a:b]) if b > a else 0.0
        oi = holds[min(n - 1, i + k)] - holds[max(0, i - k)]
        return v, oi

    events: List[Dict] = []
    for arr, kind in ((sh, "top"), (sl, "bottom")):
        for j in range(1, len(arr)):
            i1, i2 = arr[j - 1], arr[j]
            p1, p2 = (highs[i1], highs[i2]) if kind == "top" else (lows[i1], lows[i2])
            if kind == "top" and not (p2 > p1):
                continue
            if kind == "bottom" and not (p2 < p1):
                continue
            v1, oi1 = feat(i1)
            v2, oi2 = feat(i2)
            vol_weak = v1 > 0 and v2 < v1 * 0.8
            if kind == "top":
                oi_weak = oi2 < oi1
                strong = oi1 > 0 and oi2 < 0
            else:
                oi_weak = oi2 > oi1
                strong = oi1 < 0 and oi2 > 0
            if not (vol_weak or oi_weak):
                continue
            reasons = []
            if vol_weak:
                reasons.append(f"窗口量能峰值 {v2 / v1 * 100:.0f}%（{v2 / 1e4:.1f}万 vs {v1 / 1e4:.1f}万，<80%）")
            if oi_weak:
                reasons.append(f"Δ持仓 {_fmt_hands(oi2)} 手 vs 前值 {_fmt_hands(oi1)} 手")
            if strong:
                reasons.append("持仓变动由" + ("正" if kind == "top" else "负") + "转" + ("负" if kind == "top" else "正"))
            events.append({
                "kind": kind,
                "kind_cn": "顶背离" if kind == "top" else "底背离",
                "strong": bool(strong),
                "level": "强衰竭" if strong else "背离",
                "p1_i": i1,
                "p2_i": i2,
                "p1_time": series[i1]["time"],
                "p2_time": series[i2]["time"],
                "p1_price": round(p1, 2),
                "p2_price": round(p2, 2),
                "p1_vol": round(v1, 0),
                "p2_vol": round(v2, 0),
                "p1_oi": round(oi1, 0),
                "p2_oi": round(oi2, 0),
                "reason": "；".join(reasons),
                "note": ("价格新高但量能/增仓跟不上：上涨动能在减弱，可能先背离再冲高，需等价格确认"
                         if kind == "top" else
                         "价格新低但量能/减仓幅度收敛：下跌动能衰减，可能先背离再下探，需等价格确认"),
            })
    events.sort(key=lambda x: x["p2_time"], reverse=True)
    recent = events[:5]
    return {
        "available": True,
        "events": recent,
        "count": len(events),
        "k": k,
        "note": "背离=动能减弱的预警，不是择时点；常见背离后仍先创新高/新低再转折，需等价格确认。",
    }


def _summary_note(period: str) -> str:
    fwd = PERIOD_FWD.get(str(period).lower(), 5)
    return (f"突变=量/价/仓相对前{W}根常态的异常放大；强度 0~100，≥{THRESHOLD} 记为突变；邻近点合并为时段；"
            f"主导=峰值那根三项倍数里最大的一项；置信度=强度×特殊日遮罩系数；跟随当前K线周期。"
            f"周末缺口（周五夜盘/周一开盘）已单列为独立日历层，不计入实体突变强度榜（避免周一开盘集中放量霸榜）。"
            f"长假前1~2日、长假后首日、交割月制度日（郑商所等前一月第15交易日起）由交易日历按交易日间隔自动识别。"
            f"主力连续合约（末尾0）的移仓换月按「持仓单根跳变≥12%且价格联动明显更弱」识别，属合约切换的持仓口径断层。"
            f"后续验证=每次突变后观察 {fwd} 根K线，按顺向/逆向幅度与是否破极值归为 延续/衰竭/反向/扫流动性后收回/未确认；"
            f"衰竭分=顺向没跟上×55+回撤吃掉顺向幅度×30+未破极值×10+强突变×5。"
            f"这些只是对已发生K线的客观描述，用于校准“强≠一定延续/强≠一定反向”，不是对下一次的预测。"
            f"移仓换月按「主力连续合约持仓单根跳变≥12%且价格联动明显更弱」识别，属合约切换的持仓口径断层、非真实资金异动；"
            f"未接入数据（逐笔多空开平、仓单/库存、装置/地缘）不做估算，对应遮罩留空；"
            f"制度日对主力连续合约无具体交割月，同样留空。")


def analyze_burst(symbol: str, name: str = "", period: str = "daily", limit: int = 240) -> Dict:
    bars = data.get_bars(symbol, period, limit)
    n = len(bars or [])
    if n < MIN_BARS:
        return {"available": False, "reason": f"有效K线不足 {MIN_BARS} 根（当前 {n} 根），无法识别突变"}
    series = compute_series(bars)
    daily_ctx = _daily_context(symbol, period)
    segments = _build_segments(bars, series, period, symbol=symbol, daily_ctx=daily_ctx)
    div = detect_divergence(bars, series, period)
    fwd_n = PERIOD_FWD.get(str(period).lower(), 5)
    signals = detect_signals(segments, period)
    validation = _outcome_stats(segments, fwd_n)
    # 滞后修正: 用最近 3 段的强度加权方向, 替代全窗口计数
    last3 = segments[-3:]
    w_up = sum(float(x["score"]) for x in last3 if x["direction"] == "上涨")
    w_dn = sum(float(x["score"]) for x in last3 if x["direction"] == "下跌")
    if not last3:
        recent_dir = ""
    elif w_up > w_dn * 1.2:
        recent_dir = "上涨"
    elif w_dn > w_up * 1.2:
        recent_dir = "下跌"
    else:
        recent_dir = "分歧"

    vals = [s["score"] for s in series]
    strong = [x for x in segments if x["level"] == "强"]
    latest_time = max((x["start_time"] for x in segments), default=None)
    quads = {k: sum(1 for x in segments if x["quad"] == k)
             for k in ("long_push", "short_cover", "short_push", "long_exit", "flat")}
    flagged = [x for x in segments if x.get("flags")]
    weekend_segs = [x for x in segments if x.get("weekend_gap")]
    # 实体突变强度榜: 剔除周末缺口段(避免周一开盘集中放量霸榜), 单列展示
    entity_segs = [x for x in segments if not x.get("weekend_gap")]
    entity_scores = [x["score"] for x in entity_segs]
    return {
        "available": True,
        "symbol": symbol,
        "name": name,
        "period": period,
        "period_label": PERIOD_LABELS.get(str(period).lower(), str(period)),
        "bars_used": n,
        "range": [str(bars[0].get("time", ""))[:16], str(bars[-1].get("time", ""))[:16]],
        "params": {"window": W, "gap": GAP, "threshold": THRESHOLD},
        "series": series,
        "segments": segments,
        "divergence": div,
        "signals": signals,
        "validation": validation,
        "calendar_ctx": {
            "pre_holiday": len(daily_ctx.get("pre_holiday_days", set())),
            "delivery_rule": len(daily_ctx.get("delivery_rule_days", set())),
            "delivery_txt": daily_ctx.get("delivery_rule_txt", "") or daily_ctx.get("delivery_txt", ""),
            "continuous_note": (daily_ctx.get("calendar", {}).get("delivery", {}).get("txt", "")
                                if not daily_ctx.get("delivery_rule_days") and not daily_ctx.get("delivery") else ""),
        },
        "summary": {
            "count": len(segments),
            "strong": len(strong),
            "max_score": max(entity_scores) if entity_scores else 0,  # 实体榜(剔除周末缺口)
            "max_score_raw": max(vals) if vals else 0,                # 含周末缺口的原始峰值
            "weekend_gap_count": len(weekend_segs),                   # 周末缺口单列数
            "avg_score": round(sum(vals) / len(vals), 1) if vals else 0,
            "latest": latest_time,
            "top_type": (max(
                {t: sum(1 for x in segments if x["main_type"] == t)
                 for t in ("放量", "急波动", "增仓", "减仓")}.items(),
                key=lambda kv: kv[1]
            )[0] if segments else "—"),
            "quads": quads,
            "flagged": len(flagged),
            "recent_dir": recent_dir,
            "divergence": div.get("count", 0),
        },
        "note": _summary_note(period),
    }


# ---------------- 多周期共振 ----------------
def _interval(seg: Dict, period: str):
    a = _parse_dt(seg.get("start_time", ""))
    b = _parse_dt(seg.get("end_time", ""))
    if not a or not b:
        return None
    per_min = PERIOD_MIN.get(str(period).lower(), 30)
    # 分钟周期适当放宽窗口, 让同一波行情里粒度不同的周期(如 5m 与 30m)能聚到一起; 日线保持半天
    pad = per_min * 60 * (0.5 if str(period).lower() == "daily" else 0.8)
    return (a.timestamp() - pad, b.timestamp() + pad)


def _current_form(bars: List[Dict], period: str, label: str) -> Optional[Dict]:
    """当前形态: 用该周期最新K线的均线排列 + ADX + 20根区间位置描述"现在长什么样"。
    与突变列表不同, 这里不看历史哪根放量, 只看此刻的结构。"""
    if len(bars or []) < MIN_BARS:
        return None
    try:
        from .macro import calc_trend_metrics
        tm = calc_trend_metrics(bars)
    except Exception:
        tm = None
    if not tm or not tm.get("available"):
        return None
    align = tm.get("ma_align") or "均线纠缠"
    adx = float(tm.get("adx") or 0)
    if align == "多头排列":
        form, direction, tone = ("多头趋势" if adx >= 25 else "多头排列"), "上涨", "up"
    elif align == "空头排列":
        form, direction, tone = ("空头趋势" if adx >= 25 else "空头排列"), "下跌", "down"
    elif align == "偏多震荡":
        form, direction, tone = "偏强震荡", "上涨", "up"
    elif align == "偏空震荡":
        form, direction, tone = "偏弱震荡", "下跌", "down"
    else:
        form, direction, tone = "震荡整理", "震荡", "flat"
    pos = float(tm.get("pos_20d") or 50)
    pos_cn = "高位" if pos >= 75 else ("低位" if pos <= 25 else "中位")
    return {
        "period": period, "label": ("日线" if str(period).lower() == "daily" else label),
        "form": form, "direction": direction, "tone": tone,
        "adx": round(adx, 1), "adx_label": tm.get("strength_label") or "",
        "pos": round(pos), "pos_cn": pos_cn,
        "ret": tm.get("ret_1m"), "align": align,
    }


def _form_verdict(forms: List[Dict]) -> Dict:
    """把各周期当前形态合成一句结论。"""
    fs = [f for f in forms if f]
    if not fs:
        return {"label": "当前形态数据不足", "tone": "flat"}
    ups = [f for f in fs if f["direction"] == "上涨"]
    dns = [f for f in fs if f["direction"] == "下跌"]
    nonflat = len(ups) + len(dns)
    tot = len(fs)
    if nonflat == 0:
        return {"label": "多周期震荡整理（方向不明）", "tone": "flat"}
    if len(ups) == nonflat or len(dns) == nonflat:
        maj = "上涨" if ups else "下跌"
        cn = "偏多" if maj == "上涨" else "偏空"
        tone = "up" if maj == "上涨" else "down"
        tail = "当前形态共振" if nonflat == tot else f"{tot - nonflat}个周期震荡"
        return {"label": f"{nonflat}个周期同向{cn}（{tail}）", "tone": tone}
    daily = next((f for f in fs if str(f.get("period")).lower() == "daily"), None)
    smalls = [f for f in fs if str(f.get("period")).lower() != "daily" and f["direction"] in ("上涨", "下跌")]
    if daily and daily["direction"] in ("上涨", "下跌") and smalls:
        ds = 1 if daily["direction"] == "上涨" else -1
        dcn = "偏多" if ds > 0 else "偏空"
        s_up = sum(1 for f in smalls if f["direction"] == "上涨")
        s_dn = sum(1 for f in smalls if f["direction"] == "下跌")
        same = s_up if ds > 0 else s_dn
        if same == 0:
            opp = "偏空" if ds > 0 else "偏多"
            move = "回调" if ds > 0 else "反弹"
            return {"label": f"日线{dcn}、小周期{opp}：顺大势{move}（等小周期转向）", "tone": "warn"}
        if same == len(smalls):
            return {"label": f"顺大势{dcn}（日线+{len(smalls)}个小周期同向）",
                    "tone": "up" if ds > 0 else "down"}
        return {"label": f"周期分歧（日线{dcn}，小周期{s_up}多{s_dn}空）", "tone": "warn"}
    if len(ups) > len(dns):
        return {"label": f"周期分歧偏多（{len(ups)}涨/{len(dns)}跌）", "tone": "warn"}
    if len(dns) > len(ups):
        return {"label": f"周期分歧偏空（{len(ups)}涨/{len(dns)}跌）", "tone": "warn"}
    return {"label": f"多空交错（{len(ups)}涨/{len(dns)}跌）", "tone": "warn"}


def analyze_burst_multi(symbol: str, name: str = "", limit: int = 240,
                        periods: List[str] = None) -> Dict:
    """一次算完 5 个周期的突变, 统一时间轴找"同时达峰"的共振事件。

    各周期窗口长度不同(5分钟只覆盖几天、日线跨小一年), 这里不比较绝对分数, 只比较
    "同一时间段内哪几个周期同时出现突变", 并如实给出每个周期的覆盖区间。
    """
    periods = periods or ["5", "15", "30", "60", "daily"]
    out_periods = []
    all_segs = []
    for p in periods:
        bars = data.get_bars(symbol, p, limit)
        label = PERIOD_LABELS.get(str(p).lower(), str(p))
        if len(bars or []) < MIN_BARS:
            out_periods.append({"period": p, "label": label, "available": False,
                                "reason": f"K线不足（{len(bars or [])} 根）"})
            continue
        series = compute_series(bars)
        ctx = _daily_context(symbol, p)
        segs = _build_segments(bars, series, p, symbol=symbol, daily_ctx=ctx)
        info = {
            "period": p, "label": label, "available": True,
            "bars_used": len(bars),
            "range": [str(bars[0].get("time", ""))[:16], str(bars[-1].get("time", ""))[:16]],
            "last_time": str(bars[-1].get("time", ""))[:19],
            "count": len(segs),
            "latest": None,
        }
        if segs:
            lt = segs[-1]
            info["latest"] = {
                "start_time": lt["start_time"], "direction": lt["direction"],
                "score": lt["score"], "level": lt["level"], "outcome": lt.get("outcome"),
            }
        if str(p).lower() == "daily" and len(bars) >= 20:
            cl = [float(b.get("close", 0) or 0) for b in bars[-20:]]
            ma20 = sum(cl) / len(cl)
            last_c = cl[-1]
            dev = (last_c / ma20 - 1) * 100 if ma20 else 0.0
            info["daily_bg"] = {
                "direction": "上涨" if last_c >= ma20 else "下跌",
                "text": f"收盘{'高于' if last_c >= ma20 else '低于'}MA20 {dev:+.2f}%",
            }
        form = _current_form(bars, p, label)
        if form:
            lt_i = info.get("latest")
            active = False
            if lt_i and info.get("last_time"):
                active = _hours_between(lt_i["start_time"], info["last_time"]) <= 72
            form["latest"] = {
                "direction": lt_i["direction"] if lt_i else None,
                "score": lt_i["score"] if lt_i else None,
                "time": lt_i["start_time"] if lt_i else "",
                "active": bool(active and lt_i),
            }
            info["form"] = form
        out_periods.append(info)
        for s in segs:
            iv = _interval(s, p)
            if not iv:
                continue
            all_segs.append({
                "period": p, "label": label, "start_time": s["start_time"], "end_time": s["end_time"],
                "direction": s["direction"], "score": s["score"], "level": s["level"],
                "quad_cn": s["quad_cn"], "pct": s["pct"], "_iv": iv,
            })
    # 按区间重叠把不同周期的突变归并成簇
    all_segs.sort(key=lambda x: x["_iv"][0])
    clusters: List[Dict] = []
    for seg in all_segs:
        if clusters and seg["_iv"][0] <= clusters[-1]["_end"]:
            c = clusters[-1]
            c["items"].append(seg)
            c["_end"] = max(c["_end"], seg["_iv"][1])
        else:
            clusters.append({"_start": seg["_iv"][0], "_end": seg["_iv"][1], "items": [seg]})
    out_clusters = []
    for c in clusters:
        items = c["items"]
        # 每个周期只保留该簇内分数最高的一条
        by_p = {}
        for it in items:
            if it["period"] not in by_p or it["score"] > by_p[it["period"]]["score"]:
                by_p[it["period"]] = it
        picked = sorted(by_p.values(), key=lambda x: x["start_time"])
        main = max(picked, key=lambda x: x["score"])
        up = sum(1 for x in picked if x["direction"] == "上涨")
        dn = sum(1 for x in picked if x["direction"] == "下跌")
        out_clusters.append({
            "start_time": min(x["start_time"] for x in picked),
            "end_time": max(x["end_time"] for x in picked),
            "direction": "上涨" if up >= dn else "下跌",
            "resonance": len(picked),
            "same_dir": max(up, dn),
            "mixed": bool(up and dn),
            "max_score": max(x["score"] for x in picked),
            "main_quad": main["quad_cn"],
            "items": [{
                "period": x["period"], "label": x["label"], "start_time": x["start_time"],
                "end_time": x["end_time"], "direction": x["direction"], "score": x["score"],
                "level": x["level"], "quad_cn": x["quad_cn"], "pct": x["pct"],
            } for x in picked],
        })
    # 只保留真正跨周期(≥2个周期)的共振簇; 同共振数时最近的排前面
    multi = [c for c in out_clusters if c["resonance"] >= 2]
    # 今日(数据最新交易日)若未形成跨周期共振, 补一条「当日各周期突变概览」(标 today_only),
    # 避免当天已收盘却看不到今天的内容。不伪造共振, 前端明确标「今日·未共振」。
    last_day = max((str(info.get("last_time") or "")[:10] for info in out_periods), default="")
    if last_day and not any(str(c["start_time"]).startswith(last_day) for c in multi):
        day_items = [it for c in out_clusters if c["resonance"] < 2 for it in c["items"]
                     if str(it["start_time"]).startswith(last_day)]
        if day_items:
            by_p = {}
            for it in day_items:
                if it["period"] not in by_p or it["score"] > by_p[it["period"]]["score"]:
                    by_p[it["period"]] = it
            picked = sorted(by_p.values(), key=lambda x: x["start_time"])
            up = sum(1 for x in picked if x["direction"] == "上涨")
            dn = len(picked) - up
            main = max(picked, key=lambda x: x["score"])
            multi.append({
                "start_time": min(x["start_time"] for x in picked),
                "end_time": max(x["end_time"] for x in picked),
                "direction": "上涨" if up >= dn else "下跌",
                "resonance": len(picked), "same_dir": max(up, dn), "mixed": bool(up and dn),
                "max_score": max(x["score"] for x in picked), "main_quad": main["quad_cn"],
                "items": picked, "today_only": True,
            })
    # 按日期倒序（最近发生的在最前）
    multi.sort(key=lambda x: x["start_time"], reverse=True)
    # ---- 当前形态: 每个周期此刻的均线排列 + ADX + 区间位置, 不看历史哪根放量 ----
    order = {"daily": 0, "60": 1, "30": 2, "15": 3, "5": 4}
    forms = [info["form"] for info in out_periods if info.get("form")]
    forms.sort(key=lambda f: order.get(str(f["period"]).lower(), 9))
    state = _form_verdict(forms)
    state["forms"] = forms
    return {
        "available": True,
        "symbol": symbol, "name": name,
        "periods": out_periods,
        "state": state,
        "clusters": multi[:60],
        "total_clusters": len(multi),
        "note": ("当前形态=各周期此刻的均线排列+ADX(趋势强度)+近20根区间位置，不看历史量能；"
                 "历史共振=同一时间段≥2个周期同时出现突变；当日若未形成跨周期共振，则单列「今日·未共振」展示当日各周期突变。"
                 "突变强度=量能45%+振幅35%+持仓20%相对前20根基准，综合≥58才算入选，不是单看量能大。"
                 "各周期窗口长度不同，强度只在本周期内可比。"),
    }
