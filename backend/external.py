# -*- coding: utf-8 -*-
"""外盘联动: 把国内期货与其对应的外盘基准(原油/马棕/美豆/伦金属等)对照。

用途:
  1) 走势分析「宏观分析」里展示对应外盘的最新价、1/5/10日动量、均线位置与拐点提示;
  2) 推荐清单/信号台账做方向校验: 内盘结构偏空但外盘已转强 -> 提示反向风险并降权,
     内盘与外盘同向 -> 小幅加分; 无对应外盘或取数失败不参与评分。

数据源: 新浪外盘期货实时(hf_*) + AKShare futures_foreign_hist(日线历史)。
"""
from __future__ import annotations

import re
import time
import threading
from typing import Dict, List, Optional, Tuple

try:
    import requests as _req
except Exception:  # pragma: no cover
    _req = None

try:
    import akshare as ak
except Exception:  # pragma: no cover
    ak = None

_cache: Dict[str, tuple] = {}
_lock = threading.Lock()


def _cached(key: str, ttl: int, fn):
    now = time.time()
    with _lock:
        if key in _cache and now - _cache[key][0] < ttl:
            return _cache[key][1]
    value = fn()
    with _lock:
        _cache[key] = (now, value)
    return value


# 国内品种 -> 对应外盘基准列表: (新浪代码, 中文名, 权重)
# 只保留基本面传导明确、市场普遍用作定价锚的组合; 没有直接外盘的品种返回未映射。
_MAP: Dict[str, List[Tuple[str, str, float]]] = {
    "FU": [("hf_CL", "美原油 WTI", 1.0), ("hf_OIL", "布伦特原油", 0.6)],
    "LU": [("hf_OIL", "布伦特原油", 1.0), ("hf_CL", "美原油 WTI", 0.5)],
    "SC": [("hf_CL", "美原油 WTI", 1.0), ("hf_OIL", "布伦特原油", 0.8)],
    "BU": [("hf_CL", "美原油 WTI", 1.0)],
    "PG": [("hf_CL", "美原油 WTI", 0.7)],
    "P":  [("hf_FCPO", "马棕榈油 BMD", 1.0)],
    "Y":  [("hf_BO", "美豆油 CBOT", 1.0)],
    "OI": [("hf_BO", "美豆油 CBOT", 0.6)],
    "M":  [("hf_S", "美豆 CBOT", 1.0)],
    "A":  [("hf_S", "美豆 CBOT", 1.0)],
    "B":  [("hf_S", "美豆 CBOT", 1.0)],
    "C":  [("hf_C", "美玉米 CBOT", 1.0)],
    "CS": [("hf_C", "美玉米 CBOT", 0.8)],
    "CF": [("hf_CT", "美棉 ICE", 1.0)],
    "CU": [("hf_CAD", "伦铜 LME", 1.0), ("hf_HG", "美铜 COMEX", 0.6)],
    "BC": [("hf_CAD", "伦铜 LME", 1.0), ("hf_HG", "美铜 COMEX", 0.6)],
    "AL": [("hf_AHD", "伦铝 LME", 1.0)],
    "ZN": [("hf_ZSD", "伦锌 LME", 1.0)],
    "PB": [("hf_PBD", "伦铅 LME", 1.0)],
    "NI": [("hf_NID", "伦镍 LME", 1.0)],
    "SN": [("hf_SND", "伦锡 LME", 1.0)],
    "AU": [("hf_GC", "美黄金 COMEX", 1.0)],
    "AG": [("hf_SI", "美白银 COMEX", 1.0)],
    "RU": [("hf_RSS3", "日橡胶 TOCOM", 1.0)],
    "TA": [("hf_CL", "美原油 WTI", 0.8)],
    "EG": [("hf_CL", "美原油 WTI", 0.7)],
    "PF": [("hf_CL", "美原油 WTI", 0.7)],
    "PR": [("hf_CL", "美原油 WTI", 0.6)],
}

_CN_NAME: Dict[str, str] = {
    "FU": "燃料油", "LU": "低硫燃料油", "SC": "原油", "BU": "沥青", "PG": "液化气",
    "P": "棕榈油", "Y": "豆油", "OI": "菜油", "M": "豆粕", "A": "豆一", "B": "豆二",
    "C": "玉米", "CS": "淀粉", "CF": "棉花", "CU": "铜", "AL": "铝", "ZN": "锌",
    "PB": "铅", "NI": "镍", "SN": "锡", "AU": "黄金", "AG": "白银", "RU": "橡胶", "BC": "国际铜",
    "TA": "PTA", "EG": "乙二醇", "PF": "短纤", "PR": "瓶片",
}

# 新浪 hf_* -> akshare 外盘期货历史代码
_HIST_CODE: Dict[str, str] = {
    "hf_CL": "CL", "hf_OIL": "OIL", "hf_FCPO": "FCPO", "hf_BO": "BO",
    "hf_S": "S", "hf_C": "C", "hf_CT": "CT", "hf_CAD": "CAD", "hf_HG": "HG",
    "hf_AHD": "AHD", "hf_ZSD": "ZSD", "hf_PBD": "PBD", "hf_NID": "NID",
    "hf_SND": "SND", "hf_GC": "GC", "hf_SI": "SI", "hf_RSS3": "RSS3",
}


def _base_symbol(symbol: str) -> str:
    """FU2605 / FU0 / fu -> FU"""
    s = (symbol or "").upper().strip()
    s = re.sub(r"\d+$", "", s)
    return s


def _fetch_quotes(codes: List[str], _retry: int = 3) -> Dict[str, Dict]:
    """新浪外盘实时报价: hf_* 格式 [0]现价 [4]最高 [5]最低 [7]昨收 [8]今开 [12]日期 [13]名称"""
    if not codes or _req is None:
        return {}
    out = _fetch_quotes_once(codes)
    missing = [c for c in codes if c not in out]
    if missing and _retry > 1:
        time.sleep(0.5)
        out.update(_fetch_quotes(missing, _retry - 1))
    return out


def _fetch_quotes_once(codes: List[str]) -> Dict[str, Dict]:
    out: Dict[str, Dict] = {}
    try:
        url = "https://hq.sinajs.cn/list=" + ",".join(codes)
        r = _req.get(url, headers={"Referer": "https://finance.sina.com.cn",
                                   "User-Agent": "Mozilla/5.0"}, timeout=8)
        r.encoding = "gbk"
        for line in r.text.splitlines():
            if "=" not in line:
                continue
            left, _, right = line.partition("=")
            # line 形如 var hq_str_hf_CL="..." -> 取 hf_CL
            m = re.search(r"hq_str_([A-Za-z0-9_]+)$", left.strip())
            full = m.group(1) if m else left.strip().split()[-1].replace("hq_str_", "")
            val = right.strip().strip(";").strip('"')
            if not val:
                continue
            p = val.split(",")
            if len(p) < 13:
                continue
            try:
                price = float(p[0])
                prev = float(p[7]) if p[7] else 0.0
                op = float(p[8]) if p[8] else 0.0
                hi = float(p[4]) if p[4] else price
                lo = float(p[5]) if p[5] else price
                if price <= 0:
                    continue
                out[full] = {
                    "code": full, "price": price, "prev_close": prev or None,
                    "open": op or None, "high": hi, "low": lo,
                    "time": p[6] if len(p) > 6 else "",
                    "date": p[12] if len(p) > 12 else "",
                    "name": p[13] if len(p) > 13 and p[13] else full,
                }
            except Exception:
                continue
    except Exception:
        return out
    return out


def _fetch_history(code: str, limit: int = 40) -> List[Dict]:
    """外盘日线历史 (AKShare), 返回升序 [{date,close,high,low}]"""
    ak_code = _HIST_CODE.get(code)
    if not ak_code or ak is None:
        return []
    def fetch():
        try:
            df = ak.futures_foreign_hist(symbol=ak_code)
            if df is None or df.empty:
                return []
            rows = []
            for _, r in df.tail(limit).iterrows():
                try:
                    rows.append({
                        "date": str(r["date"])[:10],
                        "close": float(r["close"]),
                        "high": float(r.get("high", r["close"])),
                        "low": float(r.get("low", r["close"])),
                    })
                except Exception:
                    continue
            rows.sort(key=lambda x: x["date"])
            return rows
        except Exception:
            return []
    return _cached(f"ext:hist:{code}", 1800, fetch)


def _quote_ref(code: str, name: str, weight: float) -> Dict:
    def _get_q():
        r = _fetch_quotes([code])
        if not r:
            # 偶发空返回只缓存 10 秒, 避免一次抖动占住整段 TTL
            with _lock:
                _cache[f"ext:quote:{code}"] = (time.time() - 80, {})
        return r
    quotes = _cached(f"ext:quote:{code}", 90, _get_q)
    q = quotes.get(code) if quotes else None
    bars = _fetch_history(code)
    series: List[float] = [b["close"] for b in bars if b["close"] > 0]
    dates: List[str] = [b["date"] for b in bars]
    stale = False
    if q:
        qd = (q.get("date") or "")[:10]
        px = q["price"]
        prev = q.get("prev_close") or (series[-1] if series else 0)
        if qd and dates:
            if qd == dates[-1]:
                series[-1] = px
            elif qd > dates[-1]:
                series.append(px); dates.append(qd)
        elif not dates:
            series = [px]; dates = [qd]
    elif series:
        px = series[-1]
        prev = series[-2] if len(series) > 1 else px
        qd = dates[-1] if dates else ""
        stale = True
    else:
        return {"available": False, "code": code, "name": name, "reason": "外盘行情不可用"}

    def chg(n: int) -> Optional[float]:
        if len(series) > n and series[-1 - n] > 0:
            return round((series[-1] / series[-1 - n] - 1) * 100, 2)
        return None

    chg_1d = round((px / prev - 1) * 100, 2) if prev else None
    chg_3d, chg_5d, chg_10d = chg(3), chg(5), chg(10)
    ma5 = sum(series[-5:]) / min(5, len(series)) if series else px
    ma20 = sum(series[-20:]) / min(20, len(series)) if series else px
    ma5_prev = sum(series[-8:-3]) / 5 if len(series) >= 8 else ma5
    ma20_dist = round((px / ma20 - 1) * 100, 2) if ma20 else None
    ma5_slope = round((ma5 / ma5_prev - 1) * 100, 2) if ma5_prev else 0.0

    # 综合评分: 3日动量抓拐点 + 10日动量看主趋势 + 均线位置/斜率
    def clamp(v, lo, hi):
        return max(lo, min(hi, v))

    score = 0.0
    if chg_3d is not None:
        score += clamp(chg_3d * 8, -26, 26)
    if chg_10d is not None:
        score += clamp(chg_10d * 4, -20, 20)
    if chg_1d is not None:
        score += clamp(chg_1d * 6, -15, 15)
    if ma20_dist is not None:
        score += 12 if ma20_dist >= 0 else -12
    score += 8 if ma5_slope > 0 else (-8 if ma5_slope < 0 else 0)
    score = round(clamp(score, -80, 80), 1)

    # 拐点判定: 近端(3日/1日)走强而中期(10日/均线)仍弱 -> 转强; 反之转弱
    turn = ""
    turn_score = 0.0
    if chg_3d is not None and chg_10d is not None:
        if chg_3d >= 0.8 and chg_10d <= 0.5 and (chg_1d or 0) > 0:
            turn = "转强"; turn_score = min(3.0, chg_3d)
        elif chg_3d <= -0.8 and chg_10d >= -0.5 and (chg_1d or 0) < 0:
            turn = "转弱"; turn_score = max(-3.0, chg_3d)
    if not turn and chg_1d is not None and abs(chg_1d) >= 1.2 and len(series) >= 6:
        prev_bias = series[-3] / series[-6] - 1 if series[-6] else 0
        if chg_1d > 0 and prev_bias < -0.005:
            turn = "转强"; turn_score = 1.5
        elif chg_1d < 0 and prev_bias > 0.005:
            turn = "转弱"; turn_score = -1.5

    direction = "bull" if score >= 12 else ("bear" if score <= -12 else "neutral")
    direction_cn = {"bull": "偏多", "bear": "偏空", "neutral": "震荡"}[direction]
    if abs(score) < 12 and chg_1d is not None:
        # 历史不足时用当日涨跌补一个方向提示
        if chg_1d >= 0.8:
            direction_cn = "当日走强"
        elif chg_1d <= -0.8:
            direction_cn = "当日走弱"

    return {
        "available": True, "code": code, "name": name, "weight": weight,
        "price": round(px, 2), "chg_1d": chg_1d, "chg_3d": chg_3d,
        "chg_5d": chg_5d, "chg_10d": chg_10d,
        "ma5": round(ma5, 2), "ma20": round(ma20, 2),
        "ma5_slope": ma5_slope, "ma20_dist": ma20_dist,
        "score": score, "direction": direction, "direction_cn": direction_cn,
        "turn": turn, "turn_score": turn_score,
        "date": qd or (dates[-1] if dates else ""),
        "stale": stale, "history_bars": len(bars),
    }


def analyze_external(symbol: str, name: str = "") -> Dict:
    """品种外盘联动分析。返回映射到的外盘基准及综合方向。"""
    base = _base_symbol(symbol)
    refs_map = _MAP.get(base)
    if not refs_map:
        return {
            "available": False, "mapped": False, "symbol": symbol,
            "name": name or _CN_NAME.get(base, ""),
            "reason": "该品种无直接对应的外盘基准（如苹果/红枣/鸡蛋等国内定价品种）",
        }
    refs = []
    for code, ename, w in refs_map:
        try:
            r = _quote_ref(code, ename, w)
        except Exception as e:
            r = {"available": False, "code": code, "name": ename, "reason": str(e)[:50]}
        if r.get("available"):
            refs.append(r)
    if not refs:
        return {
            "available": False, "mapped": True, "symbol": symbol, "base": base,
            "name": name or _CN_NAME.get(base, ""),
            "reason": "外盘行情暂不可用",
        }
    tot_w = sum(r["weight"] for r in refs) or 1.0
    net_score = round(sum(r["score"] * r["weight"] for r in refs) / tot_w, 1)
    turn_score = max(refs, key=lambda r: abs(r.get("turn_score") or 0)).get("turn_score", 0)
    direction = "bull" if net_score >= 12 else ("bear" if net_score <= -12 else "neutral")
    direction_cn = {"bull": "偏多", "bear": "偏空", "neutral": "震荡"}[direction]
    turns = [r["turn"] for r in refs if r.get("turn")]
    turn = ""
    if turns:
        # 以主要权重品种的拐点为准
        primary_turn = refs[0].get("turn") or ""
        turn = primary_turn or turns[0]
    primary = refs[0]
    parts = []
    for r in refs:
        c5 = f"近5日 {r['chg_5d']:+.2f}%" if r.get("chg_5d") is not None else ""
        c1 = f"当日 {r['chg_1d']:+.2f}%" if r.get("chg_1d") is not None else ""
        parts.append(f"{r['name']} {r['direction_cn']}（{c1}，{c5}）")
    summary = "；".join(parts)
    if turn:
        summary = f"外盘{turn}：" + summary
    return {
        "available": True, "mapped": True, "symbol": symbol, "base": base,
        "name": name or _CN_NAME.get(base, ""),
        "refs": refs, "primary": primary,
        "score": net_score, "direction": direction, "direction_cn": direction_cn,
        "turn": turn, "turn_score": turn_score,
        "summary": summary,
    }


def check_direction(symbol: str, direction: str) -> Dict:
    """把外盘方向与信号方向对照。
    direction: up/long(看涨) 或 down/short(看跌)。
    返回 {available, mapped, conflict, aligned, tone, penalty, note, ...}
    """
    ext = analyze_external(symbol)
    if not ext.get("available"):
        return {"available": False, "mapped": bool(ext.get("mapped")),
                "reason": ext.get("reason") or "无外盘数据"}
    want = "bull" if str(direction).lower() in ("up", "long", "做多", "多") else "bear"
    d = ext["direction"]
    turn = ext.get("turn") or ""
    # 拐点优先: 外盘转强/转弱本身就是方向反转信号
    if turn == "转强":
        ext_bias = "bull"
    elif turn == "转弱":
        ext_bias = "bear"
    else:
        ext_bias = d
    conflict = ext_bias in ("bull", "bear") and ext_bias != want
    aligned = ext_bias == want and abs(ext.get("score", 0)) >= 12
    p = ext.get("primary", {})
    p_name = p.get("name", "外盘")
    c5 = f"{p.get('chg_5d'):+.2f}%" if p.get("chg_5d") is not None else ""
    c1 = f"{p.get('chg_1d'):+.2f}%" if p.get("chg_1d") is not None else ""
    detail = f"{p_name} {ext.get('direction_cn')}" + (f"、{turn}" if turn else "") + f"（当日 {c1}，近5日 {c5}）"
    if conflict:
        note = f"外盘反向：{detail}，与本次{'做多' if want == 'bull' else '做空'}方向相反，已降权；等外盘转弱/转强确认后再进"
    elif aligned:
        note = f"外盘同向：{detail}，支持本次{'做多' if want == 'bull' else '做空'}方向"
    else:
        note = f"外盘中性：{detail}，不构成方向确认"
    return {
        "available": True, "mapped": True,
        "direction": ext.get("direction"), "direction_cn": ext.get("direction_cn"),
        "turn": turn, "score": ext.get("score"),
        "label": p_name, "refs": ext.get("refs", []),
        "conflict": conflict, "aligned": aligned,
        "tone": "bad" if conflict else ("good" if aligned else "neutral"),
        "note": note,
        "summary": ext.get("summary", ""),
    }
