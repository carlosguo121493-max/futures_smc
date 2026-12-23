# -*- coding: utf-8 -*-
"""
历史相似走势 (Historical Analogs)

回答用户的问题: "今天这样的走势, 历史上出现过吗? 当时是什么原因? 之后三天怎么走?"

方法(形态类比 / analog forecasting):
  1) 把"今天"的走势(夜盘+日盘分钟线)合成一根"今日日线"(开高低收量), 抽取一组
     尺度无关(scale-free)的形态特征 —— 涨跌幅、实体比、上/下影线比、振幅、量比、
     收盘在区间内的位置、MA20 偏离、近5日动量。全部是比例/倍数, 不同价位品种可比。
  2) 在近 8 年(约2000根)历史日线上, 对每一根计算同样特征, 用加权欧氏距离找与"今天"
     最相似的 N 天。为让样本分散、避免某一段连续行情霸榜, 命中日之间设最小间隔。
  3) 对每个相似日, 统计其后 1/2/3 个交易日的收益(相对相似日收盘), 汇总成上涨概率、
     平均/中位收益、最好/最坏, 并给出可核对的相似日清单(日期/相似度/形态/后续表现)。
  4) 归因: 结合"今日形态类型"(如放量大阳/长下影反转/冲高回落)给出该类形态的通用解读,
     并统计相似日中"外盘同向/消息驱动的放量"占比, 说明这类走势历史上多由什么因素造成。

重要免责: 历史类比是"条件概率的经验统计", 不是预测。样本有限、市场体制会变, .results
只作理解参考, 不构成交易依据。
"""
from __future__ import annotations

import math as _math
import statistics
from datetime import date as _date, timedelta as _td
from typing import Dict, List, Optional, Tuple

from . import data, external

# 特征权重(加权欧氏距离): 涨跌方向与幅度最重要, 其次趋势背景与影线形态
FEATURE_W = {
    "chg": 1.6,        # 当日涨跌幅(%)
    "body": 0.8,       # 实体占振幅比(趋势力度)
    "upper": 0.7,      # 上影线比(冲高回落)
    "lower": 0.8,      # 下影线比(探底回升)
    "range": 0.9,      # 振幅(%)
    "volr": 0.4,       # 量比(盘中未收盘, 权重降低避免主导匹配)
    "clv": 0.8,        # 收盘在日内区间的位置[-1,1]
    "ma20dev": 0.8,    # 收盘相对MA20偏离(%)
    "mom5": 0.8,       # 近5日动量(%)
    "ma20_slope": 1.0, # 均线斜率(近10日MA5变化%, 中期趋势方向)
    "ma5_ma20": 0.7,   # MA5相对MA20偏离(短期均线排列)
    "pos20": 0.6,      # 收盘在近20日高低区间的分位(0~100, 趋势位置)
    "trend20": 0.9,    # 近20日累计涨跌%(中期趋势强弱)
}
MIN_GAP = 4           # 相似日之间的最小间隔(交易日), 让样本分散
TOP_N = 12            # 保留的相似日数量
HIST_BARS = 2000      # 历史回溯根数(~8年)


def _features(bars: List[Dict], i: int) -> Optional[Dict]:
    """计算第 i 根相对其历史的形态+趋势特征(尺度无关)。"""
    if i < 20 or i >= len(bars):
        return None
    b = bars[i]
    o, h, l, c = float(b.get("open", 0)), float(b.get("high", 0)), float(b.get("low", 0)), float(b.get("close", 0))
    if not (o > 0 and h > 0 and l > 0 and c > 0) or h <= l:
        return None
    pc = float(bars[i - 1].get("close", 0)) or o
    chg = (c - pc) / pc * 100
    rng = (h - l) / pc * 100
    body = abs(c - o) / (h - l)
    upper = (h - max(o, c)) / (h - l)
    lower = (min(o, c) - l) / (h - l)
    clv = ((c - l) - (h - c)) / (h - l)  # -1 收在最低, +1 收在最高
    vol = float(b.get("volume", 0) or 0)
    avg_vol = sum(float(bars[j].get("volume", 0) or 0) for j in range(i - 20, i)) / 20
    volr = vol / avg_vol if avg_vol > 0 else 1.0
    closes = [float(bars[j].get("close", 0) or 0) for j in range(i - 20, i + 1)]
    ma20 = sum(closes[:20]) / 20
    ma5 = sum(closes[-5:]) / 5
    ma5_prev = sum(closes[5:10]) / 5  # 10日前MA5(需 i>=20, 索引 5..9 对应 i-15..i-11)
    ma20dev = (c - ma20) / ma20 * 100 if ma20 else 0
    mom5 = (c / float(bars[i - 5].get("close", 0)) - 1) * 100 if float(bars[i - 5].get("close", 0)) else 0
    ma20_slope = (ma5 / ma5_prev - 1) * 100 if ma5_prev else 0
    ma5_ma20 = (ma5 - ma20) / ma20 * 100 if ma20 else 0
    hi20 = max(float(bars[j].get("high", 0) or c) for j in range(i - 20, i + 1))
    lo20 = min(float(bars[j].get("low", 0) or c) for j in range(i - 20, i + 1))
    pos20 = (c - lo20) / (hi20 - lo20) * 100 if hi20 > lo20 else 50.0
    trend20 = (c / closes[0] - 1) * 100 if closes[0] else 0
    return {"chg": chg, "body": body, "upper": upper, "lower": lower,
            "range": rng, "volr": volr, "clv": clv, "ma20dev": ma20dev, "mom5": mom5,
            "ma20_slope": ma20_slope, "ma5_ma20": ma5_ma20, "pos20": pos20, "trend20": trend20}


def _trend_of(f: Dict) -> str:
    """趋势方向: 均线斜率+均线排列+近20日强弱合成, 用于保证相似日趋势也相似。"""
    score = f["ma20_slope"] + 0.6 * f["ma5_ma20"] + 0.3 * f["trend20"]
    if score >= 1.2:
        return "up"
    if score <= -1.2:
        return "down"
    return "flat"


def _trend_cn(t: str) -> str:
    return {"up": "上升趋势", "down": "下降趋势", "flat": "震荡趋势"}.get(t, "震荡趋势")


def _zscore_params(bars: List[Dict]) -> Dict[str, Tuple[float, float]]:
    """用历史全体算各特征的均值/标准差, 供标准化(去掉量纲差异)。"""
    feats = [_features(bars, i) for i in range(20, len(bars))]
    feats = [f for f in feats if f]
    out = {}
    for k in FEATURE_W:
        vals = [f[k] for f in feats]
        if not vals:
            out[k] = (0.0, 1.0)
            continue
        mu = sum(vals) / len(vals)
        sd = statistics.pstdev(vals) or 1.0
        out[k] = (mu, sd)
    return out


def _dist(f1: Dict, f2: Dict, z: Dict) -> float:
    d2 = 0.0
    for k, w in FEATURE_W.items():
        mu, sd = z[k]
        a = (f1.get(k, 0) - mu) / sd
        b = (f2.get(k, 0) - mu) / sd
        d2 += w * (a - b) ** 2
    return d2 ** 0.5


def _pattern_cn(f: Dict) -> str:
    """给形态起个可读的名字。"""
    chg, body, upper, lower, volr, clv = (f["chg"], f["body"], f["upper"], f["lower"], f["volr"], f["clv"])
    if volr >= 1.8 and chg >= 2 and body >= 0.6:
        return "放量大阳"
    if volr >= 1.8 and chg <= -2 and body >= 0.6:
        return "放量大阴"
    if lower >= 0.35 and clv >= 0.2:
        return "探底回升/长下影"
    if upper >= 0.35 and clv <= -0.1:
        return "冲高回落/长上影"
    if abs(chg) < 0.6:
        return "窄幅整理"
    if chg >= 1.5:
        return "中阳上行"
    if chg <= -1.5:
        return "中阴下行"
    return "小幅震荡"


def _pattern_explain(pat: str) -> str:
    return {
        "放量大阳": "放量长阳通常对应资金集中流入或利好消息刺激，趋势动能强，但连续大涨后短期易有获利回吐。",
        "放量大阴": "放量长阴多是利空或集中止损离场，恐慌释放后常有技术性反抽，但弱势延续概率也不低。",
        "探底回升/长下影": "长下影显示低位有承接、空头未能守住跌幅，往往是探底确认或超跌反弹信号。",
        "冲高回落/长上影": "长上影说明上方抛压重、多头冲高失败，短期常见回落或震荡消化。",
        "窄幅整理": "窄幅震荡多是无方向的多空僵持，往往是变盘前的蓄势，需等放量选择方向。",
        "中阳上行": "温和放量上行反映买盘逐步占优，若量能延续多为震荡偏强格局。",
        "中阴下行": "温和下行反映卖压渐强，若无量能放大，多为震荡偏弱而非趋势性下跌。",
        "小幅震荡": "小幅波动缺乏方向信息，历史上对后市的指示意义有限。",
    }.get(pat, "该类形态的历史指示意义有限，仅供参考。")


def _futures_of(day_date: str, ext_hist: Dict[str, Dict], ext_code: Optional[str]) -> Optional[float]:
    """某历史日对应外盘的当日涨跌(%)。ext_hist: code -> {date: close}。"""
    if not ext_code or ext_code not in ext_hist:
        return None
    m = ext_hist[ext_code]
    dates = sorted(m.keys())
    if day_date not in dates:
        # 外盘与内盘交易日可能因时区/假期错位, 取不晚于该日的最近一个
        prev = [d for d in dates if d <= day_date]
        if not prev:
            return None
        idx = dates.index(prev[-1])
        if idx <= 0:
            return None
        d0, d1 = dates[idx - 1], dates[idx]
        return round((m[d1] / m[d0] - 1) * 100, 2) if m[d0] else None
    idx = dates.index(day_date)
    if idx <= 0:
        return None
    return round((m[dates[idx]] / m[dates[idx - 1]] - 1) * 100, 2) if m[dates[idx - 1]] else None


def _load_ext_hist(symbol: str) -> Tuple[Optional[str], Dict[str, Dict]]:
    """取主外盘基准的历史日线, 返回 (akshare_code, {code: {date: close}})。"""
    base = external._base_symbol(symbol)
    refs = external._MAP.get(base) or []
    if not refs:
        return None, {}
    hf_code = refs[0][0]
    ak_code = external._HIST_CODE.get(hf_code)
    if not ak_code or external.ak is None:
        return ak_code, {}
    try:
        df = external.ak.futures_foreign_hist(symbol=ak_code)
        m: Dict[str, float] = {}
        for _, r in df.iterrows():
            d = str(r["date"])[:10]
            try:
                c = float(r["close"])
                if c > 0:
                    m[d] = c
            except Exception:
                continue
        return ak_code, {ak_code: m}
    except Exception:
        return ak_code, {}


def _fallback_trade_window(m5: List[Dict], today: _date):
    """找最近一个完整/进行中的交易日(周末/未开盘时回退上一交易日)。
    周末凌晨的周五夜盘归属下周一, 不算周六走势; 需当天有日盘K线或工作日凌晨夜盘进行中。"""
    from datetime import datetime as _dtnow
    now = _dtnow.now()
    for back in range(0, 8):
        d = today - _td(days=back)
        if d.weekday() >= 5:
            continue
        yest = (d - _td(days=1)).isoformat()
        tdy = d.isoformat()
        win = [b for b in m5 if (str(b["time"])[:10] == tdy and str(b["time"])[11:16] < "20:55")
               or (str(b["time"])[:10] == yest and str(b["time"])[11:13] >= "20")]
        if len(win) < 6:
            continue
        has_day = any(str(b["time"])[:10] == tdy for b in win)
        has_prev_night = any(str(b["time"])[:10] == yest for b in win)
        in_early_night = (d == today and now.hour < 3 and has_prev_night)
        if has_day or in_early_night:
            return d, win, (d != today)
    return today, [], False


def analyze_history(symbol: str, name: str = "") -> Dict:
    """历史相似走势主入口。形态来自分钟线合成日线(今天不够则回退上一交易日), 历史来自日线。"""
    today = _date.today()

    # 1) 最近交易日合成日线(夜盘+日盘分钟线)
    m5 = data.get_bars(symbol, "5", 600)
    trade_day, win, is_fallback = _fallback_trade_window(m5, today)
    if len(win) < 6:
        return {"available": False, "reason": "近期暂无足够分钟线合成走势（可能尚未开盘）",
                "symbol": symbol, "name": name}
    tdy = trade_day.isoformat()
    synth_bar = {
        "time": tdy,
        "open": float(win[0].get("open", win[0]["close"])),
        "high": max(float(b["high"]) for b in win),
        "low": min(float(b["low"]) for b in win),
        "close": float(win[-1]["close"]),
        "volume": sum(float(b.get("volume", 0) or 0) for b in win),
    }

    # 2) 历史日线: 预留给该交易日之前的日线; 若为上一交易日且日线已入库则直接用真实日线
    hist = data.get_bars(symbol, "daily", HIST_BARS)
    hist = [b for b in hist if str(b["time"])[:10] < tdy]  # 排除查询日(避免重复/未收盘日线)
    if len(hist) < 120:
        return {"available": False, "reason": "历史日线不足（<120根），无法做形态类比",
                "symbol": symbol, "name": name}
    real_today = None
    if is_fallback:
        try:
            all_daily = data.get_bars(symbol, "daily", HIST_BARS + 3)
            real_today = next((b for b in reversed(all_daily) if str(b.get("time", ""))[:10] == tdy), None)
        except Exception:
            real_today = None
    today_bar = dict(real_today) if real_today else dict(synth_bar)
    today_bar["time"] = tdy
    # 盘中合成线量能是半日, 按已采分钟数折算到全日(5分钟线一整日约 84 根)
    full_day_bars = 84
    vol_scale = full_day_bars / max(len(win), 1)
    today_feat_src = dict(today_bar)
    all_bars = hist + [today_feat_src]
    qi = len(all_bars) - 1

    z = _zscore_params(hist)  # 标准化参数只用历史, 不含查询日, 避免污染
    qf = _features(all_bars, qi)
    if not qf:
        return {"available": False, "reason": "走势形态特征计算失败", "symbol": symbol, "name": name}
    # 盘中量能折算到全日后, 向中性收缩: 盘中量能不可靠, 避免其主导形态距离
    # (收缩系数 0.5: volr=2 -> 1.5, volr=0.5 -> 0.75); 已收盘的上一交易日用真实量能, 不收缩
    avg_vol20 = sum(float(hist[j].get("volume", 0)) for j in range(len(hist) - 20, len(hist))) / 20
    if avg_vol20 > 0:
        if real_today:
            raw_volr = float(today_bar.get("volume", 0) or 0) / avg_vol20
            qf["volr"] = raw_volr
        else:
            raw_volr = today_bar["volume"] * vol_scale / avg_vol20
            qf["volr"] = (1.0 + (raw_volr - 1.0) * 0.5) if not is_fallback else raw_volr

    # 3) 找相似日: 形态特征 + 趋势背景一起匹配, 趋势方向一致的优先(不足才放宽)
    qt = _trend_of(qf)
    cands, cands_soft = [], []
    for i in range(20, len(hist)):
        f = _features(hist, i)
        if not f:
            continue
        d = _dist(qf, f, z)
        (cands if _trend_of(f) == qt else cands_soft).append((d, i, f))
    cands.sort(key=lambda x: x[0])
    cands_soft.sort(key=lambda x: x[0])

    picked: List[Tuple[float, int, Dict]] = []
    for d, i, f in cands:
        if all(abs(i - p[1]) >= MIN_GAP for p in picked):
            picked.append((d, i, f))
        if len(picked) >= TOP_N:
            break
    # 趋势一致样本太少(<4)才放宽补不同趋势, 保证「趋势也相似」
    if len(picked) < 4:
        for d, i, f in cands_soft:
            if all(abs(i - p[1]) >= MIN_GAP for p in picked):
                picked.append((d, i, f))
            if len(picked) >= TOP_N:
                break
    if not picked:
        return {"available": False, "reason": "未找到相似历史走势", "symbol": symbol, "name": name}

    # 4) 外盘历史(用于归因)
    ak_code, ext_hist = _load_ext_hist(symbol)

    # 5) 统计相似日后续表现
    def ret_after(i: int, n: int) -> Optional[float]:
        j = i + n
        if j >= len(hist):
            return None
        c0 = float(hist[i]["close"])
        c1 = float(hist[j]["close"])
        return round((c1 / c0 - 1) * 100, 2) if c0 else None

    similar = []
    for d, i, f in picked:
        b = hist[i]
        r1, r2, r3 = ret_after(i, 1), ret_after(i, 2), ret_after(i, 3)
        ext_chg = _futures_of(str(b["time"])[:10], ext_hist, ak_code)
        ft = _trend_of(f)
        similar.append({
            "date": str(b["time"])[:10],
            "similarity": round(max(0, 100 - d * 12), 1),
            "distance": round(d, 2),
            "chg": round(f["chg"], 2),
            "volr": round(f["volr"], 2),
            "pattern": _pattern_cn(f),
            "trend": ft,
            "trend_cn": _trend_cn(ft),
            "trend_match": ft == qt,
            "ext_chg": ext_chg,
            "r1": r1, "r2": r2, "r3": r3,
        })

    def stat(key: str) -> Dict:
        vals = [s[key] for s in similar if s[key] is not None]
        if not vals:
            return {"count": 0, "reliable": False}
        up = sum(1 for v in vals if v > 0)
        return {
            "count": len(vals),
            "up_prob": round(up / len(vals) * 100),
            "avg": round(sum(vals) / len(vals), 2),
            "median": round(statistics.median(vals), 2),
            "best": round(max(vals), 2),
            "worst": round(min(vals), 2),
            "reliable": len(vals) >= 8,  # 样本<8时概率波动大, 前端标注"样本少"
        }

    s1, s2, s3 = stat("r1"), stat("r2"), stat("r3")

    # 6) 归因: 形态解读 + 外盘同向占比 + 放量占比
    today_pat = _pattern_cn(qf)
    ext_note = ""
    if ak_code:
        ext_vals = [s["ext_chg"] for s in similar if s["ext_chg"] is not None]
        if ext_vals:
            same_dir = sum(1 for v in ext_vals if (v > 0) == (qf["chg"] > 0))
            ratio = same_dir / len(ext_vals)
            if ratio >= 0.6:
                ext_note = f"相似日中约 {same_dir}/{len(ext_vals)} 天外盘同向，说明这类走势多数时候受外盘联动驱动。"
            elif ratio <= 0.4:
                ext_note = f"相似日中仅 {same_dir}/{len(ext_vals)} 天外盘同向，说明这类走势更多由内盘自身因素主导，而非外盘。"
            else:
                ext_note = f"相似日中约 {same_dir}/{len(ext_vals)} 天外盘同向，外盘联动与内盘因素各占一部分。"
    vol_up = sum(1 for s in similar if s["volr"] >= 1.5)
    cause_bits = [_pattern_explain(today_pat)]
    if ext_note:
        cause_bits.append(ext_note)
    if vol_up >= len(similar) / 2:
        cause_bits.append(f"多数相似日伴随放量（{vol_up}/{len(similar)}），显示资金集中进出是共同特征。")
    cause = "".join(cause_bits)

    # 7) 综合叙述
    s3_txt = ""
    if s3.get("count"):
        bias = "偏强" if s3["up_prob"] >= 60 else "偏弱" if s3["up_prob"] <= 40 else "方向不明"
        s3_txt = (f"历史上这 {s3['count']} 个相似日之后第3天，{s3['up_prob']}% 概率收涨、"
                  f"平均 {s3['avg']:+.2f}%（中位 {s3['median']:+.2f}%），整体{bias}")
    day_word = "今天" if not is_fallback else f"{trade_day.month}月{trade_day.day}日（上一交易日）"
    trend_same = sum(1 for s in similar if s["trend_match"])
    narrative = (
        f"{day_word}呈「{today_pat}」形态、处于{_trend_cn(qt)}（涨跌 {qf['chg']:+.2f}%、振幅 {qf['range']:.2f}%、量比 {qf['volr']:.2f}）。"
        f"在近 {len(hist)} 个交易日里找到 {len(similar)} 个形态与趋势均相近的日子（趋势一致 {trend_same}/{len(similar)}）。{s3_txt}。"
    )

    return {
        "available": True,
        "symbol": symbol, "name": name,
        "as_of": tdy,
        "is_fallback": is_fallback,
        "hist_bars": len(hist),
        "query": {
            "pattern": today_pat,
            "trend": qt, "trend_cn": _trend_cn(qt),
            "chg": round(qf["chg"], 2), "range": round(qf["range"], 2),
            "volr": round(qf["volr"], 2), "clv": round(qf["clv"], 2),
            "body": round(qf["body"], 2), "ma20dev": round(qf["ma20dev"], 2),
            "mom5": round(qf["mom5"], 2),
            "ma20_slope": round(qf["ma20_slope"], 2),
            "ma5_ma20": round(qf["ma5_ma20"], 2),
            "pos20": round(qf["pos20"], 1),
            "trend20": round(qf["trend20"], 2),
        },
        "trend_same": trend_same,
        "similar": similar,
        "forward": {"d1": s1, "d2": s2, "d3": s3},
        "cause": cause,
        "pattern_explain": _pattern_explain(today_pat),
        "narrative": narrative,
        "note": "历史类比是条件概率的经验统计，非预测；样本有限、市场体制会变，相似形态不代表相同结果。仅供理解参考，不构成交易依据。",
    }


# ---------------- 大盘指数 / 宽基 的历史相似走势 ----------------
# 大盘弹窗(/api/index-chart)给的 key: cci(中证商品期货指数,有OHLC) / broad(大宗商品价格指数,仅收盘)
# / IF0,IH0,IC0,IM0(股指期货,有OHLC)。历史形态类比只认开高低收, 故 broad(仅收盘序列)降级为不可用。
_INDEX_KIND = {
    "cci": "candle", "IF0": "candle", "IH0": "candle", "IC0": "candle", "IM0": "candle",
    "broad": "line",
}
_INDEX_NAME = {
    "cci": "中证商品期货指数", "broad": "大宗商品价格指数",
    "IF0": "沪深300股指期货", "IH0": "上证50股指期货",
    "IC0": "中证500股指期货", "IM0": "中证1000股指期货",
}


def _index_daily_bars(key: str, limit: int = HIST_BARS) -> List[Dict]:
    """取大盘指数的日线 OHLC(尽量长), 供形态类比。line 型(仅收盘)返回空。"""
    try:
        if key in ("IF0", "IH0", "IC0", "IM0"):
            return data.get_bars(key, "daily", limit)
        if key == "cci":
            ak = external.ak
            if ak is None:
                return []
            df = ak.futures_index_ccidx(symbol="中证商品期货指数")
            if df is None or df.empty:
                return []
            df = df.sort_values("日期")
            out = []
            for _, row in df.iterrows():
                t = str(row["日期"])[:10]
                try:
                    o = float(row["openingPrice"]); h = float(row["highPrice"])
                    l = float(row["lowPrice"]); c = float(row["收盘点位"])
                except (ValueError, TypeError, KeyError):
                    continue
                if not all(_math.isfinite(x) for x in (o, h, l, c)) or c <= 0 or h <= l:
                    continue
                out.append({"time": t, "open": o, "high": h, "low": l, "close": c, "volume": 0})
            return out[-limit:] if len(out) > limit else out
    except Exception:
        return []
    return []


def _line_close_series(key: str, limit: int = HIST_BARS) -> List[Dict]:
    """取仅收盘序列的指数(大宗商品价格指数)历史, 供"形态+位置"类比。"""
    try:
        if key == "broad":
            ak = external.ak
            if ak is None:
                return []
            df = ak.macro_china_commodity_price_index()
            if df is None or df.empty:
                return []
            df = df.dropna(subset=["最新值"]).copy()
            out = []
            for _, row in df.iterrows():
                t = str(row["日期"])[:10]
                try:
                    v = float(row["最新值"])
                except (ValueError, TypeError):
                    continue
                if _math.isfinite(v) and v > 0:
                    out.append({"time": t, "close": v, "open": v, "high": v, "low": v, "volume": 0})
            return out[-limit:] if len(out) > limit else out
    except Exception:
        return []
    return []


# 仅收盘序列用的"形态+位置"特征权重: 不引用实体/影线/量比(无OHLC/量能)
# 形态: 近1日涨跌、近5日动量、近20日趋势斜率; 位置: 当前在近一年区间百分位、MA乖离
LINE_W = {
    "chg": 1.4,       # 近1日涨跌(%)
    "mom5": 1.0,      # 近5日动量(%)
    "slope20": 1.0,   # 近20日趋势斜率(归一化%/日)
    "pos": 1.2,       # 近250日价格区间百分位[0,1]→缩放
    "ma60dev": 0.8,   # 相对MA60乖离(%)
    "drawdown": 0.6,  # 距近250日高点回撤(%)
}


def _line_features(series: List[Dict], i: int) -> Optional[Dict]:
    """收盘序列第 i 点的形态+位置特征(尺度无关)。"""
    if i < 60 or i >= len(series):
        return None
    vals = [float(series[j]["close"]) for j in range(len(series))]
    c = vals[i]
    if c <= 0:
        return None
    chg = (c / vals[i - 1] - 1) * 100 if vals[i - 1] else 0
    mom5 = (c / vals[i - 5] - 1) * 100 if vals[i - 5] else 0
    slope20 = (c / vals[i - 20] - 1) * 100 / 20 if vals[i - 20] else 0
    ma60 = sum(vals[i - 60:i]) / 60
    ma60dev = (c / ma60 - 1) * 100 if ma60 else 0
    win = vals[max(0, i - 249):i + 1]
    hi, lo = max(win), min(win)
    pos = (c - lo) / (hi - lo) if hi > lo else 0.5
    drawdown = (hi - c) / hi * 100 if hi else 0
    return {"chg": chg, "mom5": mom5, "slope20": slope20,
            "pos": pos * 100, "ma60dev": ma60dev, "drawdown": drawdown}


def _line_pattern_cn(f: Dict) -> str:
    """给收盘序列形态+位置起可读名字。"""
    chg, mom5, slope20, pos = f["chg"], f["mom5"], f["slope20"], f["pos"]
    zone = "高位" if pos >= 75 else "低位" if pos <= 25 else "中位"
    if slope20 > 0.5 and mom5 > 0:
        return f"{zone}·上行趋势"
    if slope20 < -0.5 and mom5 < 0:
        return f"{zone}·下行趋势"
    if abs(chg) < 0.4:
        return f"{zone}·横盘蓄势"
    if mom5 > 1.5:
        return f"{zone}·加速冲高"
    if mom5 < -1.5:
        return f"{zone}·快速回落"
    return f"{zone}·震荡"


def _line_pattern_explain(pat: str) -> str:
    if "高位" in pat and "上行" in pat:
        return "价格处于近一年高位且维持上行，宏观商品景气偏强，但高位追多需防政策/需求拐点带来的回撤。"
    if "高位" in pat and "横盘" in pat:
        return "高位横盘多为多空在高位重新平衡，方向待宏观数据或政策打破，追涨需谨慎。"
    if "低位" in pat and "上行" in pat:
        return "低位转上行常对应宏观预期改善或补库启动，是赔率较好的观察窗口，需量能/基本面确认。"
    if "低位" in pat and ("下行" in pat or "回落" in pat):
        return "低位仍下行反映需求或宏观压制未解，虽有超跌反弹可能，但趋势反转信号不足。"
    if "下行" in pat:
        return "下行趋势中商品整体承压，反弹多为技术性修复，需关注宏观与库存拐点。"
    if "横盘" in pat:
        return "窄幅横盘是方向待选的蓄势状态，历史上需等宏观变量打破平衡。"
    return "该形态的历史指示意义有限，仅供参考。"


def analyze_line_history(key: str, name: str = "") -> Dict:
    """仅收盘序列指数(大宗商品价格指数)的"形态+位置"历史类比。
    无开高低收/成交量, 故只用形态(涨跌/动量/斜率)与位置(区间百分位/乖离/回撤)匹配。"""
    label = name or _INDEX_NAME.get(key, key)
    series = _line_close_series(key)
    if len(series) < 120:
        return {"available": False, "reason": "收盘序列历史不足（<120），无法做形态位置类比",
                "symbol": key, "name": label}
    hist = series[:-1]
    query_bar = series[-1]
    qi = len(series) - 1
    qf = _line_features(series, qi)
    if not qf:
        return {"available": False, "reason": "今日形态特征计算失败", "symbol": key, "name": label}
    # 用历史各点特征做标准化参数
    feats = [f for i in range(60, len(hist)) if (f := _line_features(hist, i))]
    z = {}
    for k in LINE_W:
        vals = [f[k] for f in feats]
        mu = sum(vals) / len(vals) if vals else 0.0
        sd = statistics.pstdev(vals) if len(vals) > 1 else 1.0
        z[k] = (mu, sd or 1.0)

    def dist(a, b):
        d2 = 0.0
        for k, w in LINE_W.items():
            mu, sd = z[k]
            d2 += w * (((a[k] - mu) / sd) - ((b[k] - mu) / sd)) ** 2
        return d2 ** 0.5

    cands = []
    for i in range(60, len(hist)):
        f = _line_features(hist, i)
        if f:
            cands.append((dist(qf, f), i, f))
    cands.sort(key=lambda x: x[0])
    picked = []
    last_i = 10 ** 9
    for d, i, f in cands:
        if last_i - i >= MIN_GAP:
            picked.append((d, i, f))
            last_i = i
        if len(picked) >= TOP_N:
            break
    if not picked:
        return {"available": False, "reason": "未找到相似历史走势", "symbol": key, "name": label}

    def ret_after(i, n):
        j = i + n
        if j >= len(hist):
            return None
        c0, c1 = float(hist[i]["close"]), float(hist[j]["close"])
        return round((c1 / c0 - 1) * 100, 2) if c0 else None

    similar = []
    for d, i, f in picked:
        bar = hist[i]
        similar.append({
            "date": str(bar["time"])[:10],
            "similarity": round(max(0, 100 - d * 12), 1),
            "distance": round(d, 2),
            "chg": round(f["chg"], 2),
            "volr": 1.0,
            "pattern": _line_pattern_cn(f),
            "ext_chg": None,
            "r1": ret_after(i, 1), "r2": ret_after(i, 2), "r3": ret_after(i, 3),
        })

    def stat(k):
        vals = [s[k] for s in similar if s[k] is not None]
        if not vals:
            return {"count": 0, "reliable": False}
        up = sum(1 for v in vals if v > 0)
        return {"count": len(vals), "up_prob": round(up / len(vals) * 100),
                "avg": round(sum(vals) / len(vals), 2), "median": round(statistics.median(vals), 2),
                "best": round(max(vals), 2), "worst": round(min(vals), 2),
                "reliable": len(vals) >= 8}

    s1, s2, s3 = stat("r1"), stat("r2"), stat("r3")
    today_pat = _line_pattern_cn(qf)
    cause = _line_pattern_explain(today_pat)
    s3_txt = ""
    if s3.get("count"):
        bias = "偏强" if s3["up_prob"] >= 60 else "偏弱" if s3["up_prob"] <= 40 else "方向不明"
        s3_txt = (f"历史上这 {s3['count']} 个相似形态/位置日之后第3天，{s3['up_prob']}% 概率收涨、"
                  f"平均 {s3['avg']:+.2f}%（中位 {s3['median']:+.2f}%），整体{bias}")
    narrative = (
        f"{label}最新处于「{today_pat}」状态（近1日 {qf['chg']:+.2f}% · 近5日 {qf['mom5']:+.2f}% · "
        f"近20日斜率 {qf['slope20']:+.2f}%/日 · 近一年区间位置 {qf['pos']:.0f}%）。"
        f"在近 {len(hist)} 期里找到 {len(similar)} 个形态与位置相近的时点。{s3_txt}。"
    )
    return {
        "available": True,
        "symbol": key, "name": label,
        "as_of": str(query_bar["time"])[:10],
        "hist_bars": len(hist),
        "query": {
            "pattern": today_pat,
            "chg": round(qf["chg"], 2), "range": round(abs(qf["mom5"]), 2),
            "volr": 1.0, "clv": round(qf["pos"] / 50 - 1, 2),
            "body": 0.0, "ma20dev": round(qf["ma60dev"], 2), "mom5": round(qf["mom5"], 2),
            "pos": round(qf["pos"], 0), "drawdown": round(qf["drawdown"], 2),
        },
        "similar": similar,
        "forward": {"d1": s1, "d2": s2, "d3": s3},
        "cause": cause,
        "pattern_explain": _line_pattern_explain(today_pat),
        "narrative": narrative,
        "note": "大宗商品指数历史类比只用「形态（涨跌/动量/斜率）+ 位置（区间百分位/乖离/回撤）」匹配，不涉及K线实体与量能；是条件概率的经验统计，非预测，仅供参考，不构成交易依据。",
    }


def analyze_index_history(key: str, name: str = "") -> Dict:
    """大盘指数/宽基的历史相似走势。今日 = 最新一根已完结日线(指数无当日分钟合成)。
    复用与商品期货一致的形态特征/距离/归因口径, 但无外盘映射(指数本身即宏观综合)。"""
    label = name or _INDEX_NAME.get(key, key)
    if _INDEX_KIND.get(key) == "line":
        # 仅收盘序列(大宗商品价格指数): 走"形态+位置"类比
        return analyze_line_history(key, label)

    bars = _index_daily_bars(key)
    if len(bars) < 120:
        return {"available": False, "reason": "指数历史日线不足（<120根），无法做形态类比",
                "symbol": key, "name": label}
    # 最后一根作为"今日查询", 其余为历史(与商品口径一致: qf 不污染 z)
    hist = bars[:-1]
    query_bar = bars[-1]
    all_bars = hist + [query_bar]
    qi = len(all_bars) - 1
    z = _zscore_params(hist)
    qf = _features(all_bars, qi)
    if not qf:
        return {"available": False, "reason": "今日形态特征计算失败", "symbol": key, "name": label}
    # 指数量能普遍不可比(cci volume=0), 把量比向中性收缩, 避免其干扰距离
    qf["volr"] = 1.0

    cands = []
    for i in range(20, len(hist)):
        f = _features(hist, i)
        if not f:
            continue
        cands.append((_dist(qf, f, z), i, f))
    cands.sort(key=lambda x: x[0])
    picked: List[Tuple[float, int, Dict]] = []
    last_i = 10 ** 9
    for d, i, f in cands:
        if last_i - i >= MIN_GAP:
            picked.append((d, i, f))
            last_i = i
        if len(picked) >= TOP_N:
            break
    if not picked:
        return {"available": False, "reason": "未找到相似历史走势", "symbol": key, "name": label}

    def ret_after(i: int, n: int) -> Optional[float]:
        j = i + n
        if j >= len(hist):
            return None
        c0, c1 = float(hist[i]["close"]), float(hist[j]["close"])
        return round((c1 / c0 - 1) * 100, 2) if c0 else None

    similar = []
    for d, i, f in picked:
        similar.append({
            "date": str(hist[i]["time"])[:10],
            "similarity": round(max(0, 100 - d * 12), 1),
            "distance": round(d, 2),
            "chg": round(f["chg"], 2),
            "volr": round(f["volr"], 2),
            "pattern": _pattern_cn(f),
            "ext_chg": None,
            "r1": ret_after(i, 1), "r2": ret_after(i, 2), "r3": ret_after(i, 3),
        })

    def stat(k: str) -> Dict:
        vals = [s[k] for s in similar if s[k] is not None]
        if not vals:
            return {"count": 0, "reliable": False}
        up = sum(1 for v in vals if v > 0)
        return {"count": len(vals), "up_prob": round(up / len(vals) * 100),
                "avg": round(sum(vals) / len(vals), 2), "median": round(statistics.median(vals), 2),
                "best": round(max(vals), 2), "worst": round(min(vals), 2),
                "reliable": len(vals) >= 8}

    s1, s2, s3 = stat("r1"), stat("r2"), stat("r3")
    today_pat = _pattern_cn(qf)
    cause = _pattern_explain(today_pat)
    s3_txt = ""
    if s3.get("count"):
        bias = "偏强" if s3["up_prob"] >= 60 else "偏弱" if s3["up_prob"] <= 40 else "方向不明"
        s3_txt = (f"历史上这 {s3['count']} 个相似日之后第3天，{s3['up_prob']}% 概率收涨、"
                  f"平均 {s3['avg']:+.2f}%（中位 {s3['median']:+.2f}%），整体{bias}")
    narrative = (
        f"{label}最新一日呈「{today_pat}」形态（涨跌 {qf['chg']:+.2f}%、振幅 {qf['range']:.2f}%、"
        f"收盘位置 {qf['clv']:+.2f}）。在近 {len(hist)} 个交易日里找到 {len(similar)} 个形态相近的日子。{s3_txt}。"
    )
    return {
        "available": True,
        "symbol": key, "name": label,
        "as_of": str(query_bar["time"])[:10],
        "hist_bars": len(hist),
        "query": {
            "pattern": today_pat,
            "chg": round(qf["chg"], 2), "range": round(qf["range"], 2),
            "volr": round(qf["volr"], 2), "clv": round(qf["clv"], 2),
            "body": round(qf["body"], 2), "ma20dev": round(qf["ma20dev"], 2),
            "mom5": round(qf["mom5"], 2),
        },
        "similar": similar,
        "forward": {"d1": s1, "d2": s2, "d3": s3},
        "cause": cause,
        "pattern_explain": _pattern_explain(today_pat),
        "narrative": narrative,
        "note": "大盘指数历史类比是条件概率的经验统计，非预测；样本有限、市场体制会变，相似形态不代表相同结果。仅供理解参考，不构成交易依据。",
    }


def get_similar_day_bars(symbol: str, date_str: str, before: int = 25, after: int = 6) -> Dict:
    """取某个相似日前后一段日线，供前端弹窗画K线对比形态。

    date_str: 相似日(YYYY-MM-DD)。返回 [date_before ... date_after] 的日线,
    并标注目标日索引、当日涨跌与后续1/2/3日收益, 便于在图上打标记。
    """
    is_line = symbol in _INDEX_KIND and _INDEX_KIND[symbol] == "line"
    if symbol in _INDEX_KIND and _INDEX_KIND[symbol] == "candle":
        hist = _index_daily_bars(symbol)
    elif is_line:
        hist = _line_close_series(symbol)
    else:
        hist = data.get_bars(symbol, "daily", HIST_BARS)
    hist = [b for b in hist if str(b["time"])[:10] < _date.today().isoformat()]  # 排除今日未收盘日线
    if not hist:
        return {"available": False, "reason": "无日线数据"}
    idx = -1
    for i, b in enumerate(hist):
        if str(b["time"])[:10] == date_str:
            idx = i
            break
    if idx < 0:
        return {"available": False, "reason": "未找到该相似日的日线"}

    lo = max(0, idx - before)
    hi = min(len(hist), idx + after + 1)
    seg = hist[lo:hi]
    candles = []
    for b in seg:
        try:
            candles.append({
                "time": str(b["time"])[:10],
                "open": round(float(b["open"]), 3),
                "high": round(float(b["high"]), 3),
                "low": round(float(b["low"]), 3),
                "close": round(float(b["close"]), 3),
                "volume": round(float(b.get("volume", 0) or 0), 0),
            })
        except Exception:
            continue
    if not candles:
        return {"available": False, "reason": "该日K线数据无效"}

    def chg_of(i: int) -> Optional[float]:
        if i <= 0 or i >= len(hist):
            return None
        p = float(hist[i - 1]["close"])
        c = float(hist[i]["close"])
        return round((c / p - 1) * 100, 2) if p else None

    base_idx = lo
    target_pos = idx - lo
    fwd = {}
    for n in (1, 2, 3):
        j = idx + n
        c0 = float(hist[idx]["close"])
        fwd[f"r{n}"] = round((float(hist[j]["close"]) / c0 - 1) * 100, 2) if j < len(hist) and c0 else None
        fwd[f"date{n}"] = str(hist[j]["time"])[:10] if j < len(hist) else None

    return {
        "available": True,
        "symbol": symbol,
        "kind": "line" if is_line else "candle",
        "target_date": date_str,
        "target_time": candles[target_pos]["time"] if 0 <= target_pos < len(candles) else date_str,
        "chg": chg_of(idx),
        "volr": None,
        "candles": candles,
        "forward": fwd,
        "count": len(candles),
    }
