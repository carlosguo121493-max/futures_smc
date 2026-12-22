# -*- coding: utf-8 -*-
"""
品种自身基本面: 库存 / 基差 / 期限结构 / 仓单 / 明日事件 / 换月风险。
只展示真实取得的数据; 取不到就返回 available=False, 不用估算值冒充。
"""
from __future__ import annotations

import re
import time
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional

import numpy as np
import pandas as pd

try:
    import akshare as ak
except ImportError:
    ak = None

from . import data, macro

_cache: Dict[str, tuple] = {}


def _cached(key: str, ttl: int, fn):
    now = time.time()
    if key in _cache and now - _cache[key][0] < ttl:
        return _cache[key][1]
    val = fn()
    _cache[key] = (now, val)
    return val


def _root(symbol: str) -> str:
    return re.sub(r"\d+$", "", (symbol or "").upper())


def _next_weekday(d: date) -> date:
    d += timedelta(days=1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


# 品名与现货源口径不一致时的别名
_SPOT_ALIAS = {
    "PVC": "聚氯乙烯", "塑料": "聚乙烯", "PP": "聚丙烯", "PTA": "PTA",
    "豆一": "豆一", "豆二": "豆二", "天胶": "天然橡胶", "橡胶": "天然橡胶",
    "燃油": "燃料油", "低硫燃料油": "低硫燃料油", "国际铜": "铜(BC)",
    "铸造铝合金": "铸造铝合金", "多晶硅": "多晶硅",
}


def get_basis(symbol: str, name: str = "") -> Dict:
    """现货基差: 用 99 期货「期现走势」现货报价(含长历史, 可算分位)。
    现货源不稳定时明确标注不可用, 不用过期值或估算值冒充。"""
    root = _root(symbol)
    if not root or ak is None:
        return {"available": False, "reason": "无基差数据"}
    vname = (name or "").strip()
    if not vname:
        for v in data.list_varieties():
            if v["symbol"].upper() == symbol.upper():
                vname = v.get("name", "")
                break

    def fetch():
        candidates = list(dict.fromkeys([_SPOT_ALIAS.get(vname, vname), vname]))
        for nm in [c for c in candidates if c]:
            try:
                df = ak.spot_price_qh(symbol=nm)
            except Exception:
                continue
            if df is None or not hasattr(df, "columns") or len(df) == 0:
                continue
            try:
                df = df.dropna(subset=["现货价格", "期货收盘价"])
                if len(df) == 0:
                    continue
                r = df.iloc[-1]
                d = str(r.get("日期"))[:10]
                try:
                    age = (date.today() - datetime.strptime(d, "%Y-%m-%d").date()).days
                except Exception:
                    age = 999
                if age > 7:                      # 现货报价滞后超过一周不参与判断
                    continue
                spot, fut = float(r["现货价格"]), float(r["期货收盘价"])
                if spot <= 0 or fut <= 0:
                    continue
                rate = (spot - fut) / fut * 100
                # 近半年基差率分位: 判断当前升贴水是历史偏高还是偏低
                hist = ((df["现货价格"] - df["期货收盘价"]) / df["期货收盘价"] * 100)[-120:]
                hist = hist.dropna()
                pct = float((hist <= rate).sum() / len(hist) * 100) if len(hist) >= 20 else None
                bias = "bull" if rate > 1 else ("bear" if rate < -1 else "neutral")
                extra = f"，处于近半年 {pct:.0f}% 分位" if pct is not None else ""
                return {
                    "available": True, "date": d, "spot": round(spot, 2),
                    "futures": round(fut, 2), "basis": round(spot - fut, 2),
                    "basis_rate": round(rate, 2), "percentile": (round(pct, 1) if pct is not None else None),
                    "bias": bias, "source": "99期货期现",
                    "summary": f"现货{'升水' if rate > 0 else '贴水'} {abs(rate):.2f}%{extra}",
                }
            except Exception:
                continue
        return {"available": False,
                "reason": "现货报价源暂不可用，基差不参与评分，可改看期限结构"}

    return _cached(f"basis:{root}:{vname}", 1800, fetch)


def get_term_structure(symbol: str, name: str = "") -> Dict:
    """近远月价差: 近月相对远月更强=back(近强远弱), 反之 contango。"""
    try:
        contracts = data.list_contracts(symbol, name)
    except Exception:
        contracts = []
    rows = []
    all_c = [c for c in (contracts or []) if not c.get("is_continuous")]
    max_vol = max([float(c.get("volume", 0) or 0) for c in all_c] or [0])
    vol_floor = max(100, max_vol * 0.02)
    for c in all_c:
        m = re.search(r"(\d{4})$", str(c.get("symbol", "")))
        price = float(c.get("price", 0) or 0)
        vol = float(c.get("volume", 0) or 0)
        if not m or price <= 0 or vol < vol_floor:
            continue
        ym = m.group(1)
        try:
            y, mo = 2000 + int(ym[:2]), int(ym[2:])
            if not 1 <= mo <= 12:
                continue
        except Exception:
            continue
        rows.append({"symbol": c["symbol"], "name": c.get("name", c["symbol"]),
                     "price": price, "ym": y * 100 + mo})
    rows.sort(key=lambda x: x["ym"])
    if len(rows) < 2:
        return {"available": False, "reason": "可交易合约不足, 无法比较近远月"}
    near, far = rows[0], rows[-1]
    spread = (near["price"] - far["price"]) / far["price"] * 100 if far["price"] else 0
    structure = "back" if spread > 0.4 else ("contango" if spread < -0.4 else "flat")
    label = {"back": "近强远弱", "contango": "近弱远强", "flat": "近远持平"}[structure]
    return {
        "available": True, "near_symbol": near["symbol"], "near_price": round(near["price"], 2),
        "far_symbol": far["symbol"], "far_price": round(far["price"], 2),
        "spread_pct": round(spread, 2), "structure": structure, "label": label,
        "bias": "bull" if structure == "back" else ("bear" if structure == "contango" else "neutral"),
        "summary": f"{label}：{near['symbol']} 较 {far['symbol']} {'高' if spread > 0 else '低'} {abs(spread):.2f}%",
    }


# 上期所仓单接口的品种键名与本站品种名不一致时的映射
_SHFE_ALIAS = {
    "沪铜": "铜", "沪铝": "铝", "沪锌": "锌", "沪铅": "铅", "沪镍": "镍", "沪锡": "锡",
    "沪金": "黄金", "沪银": "白银", "上海原油": "中质含硫原油", "原油": "中质含硫原油",
    "沥青": "石油沥青", "国际铜": "铜(BC)", "天胶": "天然橡胶",
}


def _f(v, default: float = 0.0) -> float:
    try:
        f = float(v)
        return default if f != f else f          # NaN -> default
    except (TypeError, ValueError):
        return default


def _num_sum(df, col: str) -> Optional[float]:
    if not hasattr(df, "columns") or col not in df.columns:
        return None
    s = pd.to_numeric(df[col], errors="coerce")
    if not s.notna().any():
        return None
    return float(s.fillna(0).sum())


def _receipt_result(dstr: str, cur: float, chg: float, src: str, basis: str) -> Dict:
    return {
        "available": True, "date": dstr, "source": src, "basis": basis,
        "current": round(cur, 0), "change": round(chg, 0),
        "bias": "bear" if chg > 0 else ("bull" if chg < 0 else "neutral"),
        "summary": f"仓单 {cur:,.0f}，较上日{'增加' if chg > 0 else ('减少' if chg < 0 else '持平')} {abs(chg):,.0f}",
    }


def get_receipt(symbol: str, name: str = "", exchange: str = "") -> Dict:
    """注册仓单: 上期所/能源中心、郑商所、广期所用交易所官方口径, 大商所用东财库存。
    东财「库存」已验证与交易所注册仓单一致(铜/铝/螺纹逐值相同), 可跨所使用。"""
    if ak is None:
        return {"available": False, "reason": "无仓单数据"}
    ex = (exchange or "").upper()
    if ex in ("上海期货交易所", "上期所"):
        ex = "SHFE"
    elif ex == "上海国际能源交易中心":
        ex = "INE"
    root = _root(symbol)
    vname = name or ""
    for v in data.list_varieties():
        if v["symbol"].upper() == symbol.upper():
            vname = v.get("name", vname)
            break

    def fetch():
        # 大商所走东财库存(单次请求, 无需按日回溯)
        if ex == "DCE":
            try:
                inv = ak.futures_inventory_em(symbol=root.lower())
                if inv is None or len(inv) == 0:
                    return {"available": False, "reason": "东财库存暂无该品种"}
                r = inv.iloc[-1]
                return _receipt_result(str(r.get("日期")), _f(r.get("库存")),
                                       _f(r.get("增减")), "东方财富", "交易所库存")
            except Exception:
                return {"available": False, "reason": "东财暂无该品种库存"}

        for back in range(0, 8):
            d = date.today() - timedelta(days=back)
            if d.weekday() >= 5:
                continue
            ds, dstr = d.strftime("%Y%m%d"), d.strftime("%Y-%m-%d")
            try:
                if ex == "CZCE":
                    obj = ak.futures_warehouse_receipt_czce(date=ds) or {}
                    df = obj.get(root)
                    if df is None:               # 郑商所部分品种键名与代码不同(PTA 而非 TA)
                        df = obj.get(vname)
                    if df is None:
                        df = obj.get(root.upper())
                    if df is None:
                        continue
                    # 各品种第一列名不同(仓库/机构/厂库编号), 统一用第一列过滤小计行
                    first = df.columns[0]
                    body = df[~df[first].astype(str).str.contains("小计|总计|合计", na=False)]
                    cur = _num_sum(body, "仓单数量")
                    if cur is None:              # 甲醇等分完税/保税两列
                        a, b = _num_sum(body, "仓单数量(完税)"), _num_sum(body, "仓单数量(保税)")
                        if a is not None or b is not None:
                            cur = (a or 0) + (b or 0)
                    if cur is None:              # 苹果等只有预报数量
                        cur = _num_sum(body, "预报数量")
                    chg = _num_sum(body, "当日增减")
                    if cur is None:
                        continue
                    return _receipt_result(dstr, cur, chg or 0, "郑商所", "注册仓单")
                if ex == "GFEX":
                    obj = ak.futures_gfex_warehouse_receipt(date=ds)
                    df = (obj or {}).get(root)
                    if df is None:
                        continue
                    body = df[~df["仓库/分库"].astype(str).str.contains("总计|合计", na=False)]
                    cur, chg = _num_sum(body, "今日仓单量"), _num_sum(body, "增减")
                    if cur is None:
                        continue
                    return _receipt_result(dstr, cur, chg or 0, "广期所", "注册仓单")

                # SHFE / INE
                obj = ak.futures_shfe_warehouse_receipt(date=ds)
                if not isinstance(obj, dict) or not obj:
                    continue
                keys = [k for k in obj if k == _SHFE_ALIAS.get(vname, vname)]
                if not keys:                     # 品种名可能带「仓库/分库」后缀, 但优先精确匹配
                    base = _SHFE_ALIAS.get(vname, vname)
                    keys = [k for k in obj if k.startswith(base) and len(k) <= len(base) + 2]
                if not keys:
                    continue
                frames = [obj[k] for k in keys if hasattr(obj[k], "columns")]
                if not frames:
                    continue
                df = pd.concat(frames, ignore_index=True)
                if "ROWSTATUS" not in df.columns:
                    continue
                st = pd.to_numeric(df["ROWSTATUS"], errors="coerce")
                total = df[st == 2]
                if not total.empty:
                    row = total.iloc[-1]
                    cur, chg = _f(row.get("WRTWGHTS")), _f(row.get("WRTCHANGE"))
                else:
                    # 部分品种(如黄金)只给明细行, 没有总计行, 直接汇总
                    detail = df[st == 0]
                    if detail.empty:
                        continue
                    cur, chg = _f(_num_sum(detail, "WRTWGHTS")), _f(_num_sum(detail, "WRTCHANGE"))
                return _receipt_result(dstr, cur, chg, "上期所", "注册仓单")
            except Exception:
                continue
        return {"available": False, "reason": f"{ex or '该交易所'}仓单近 8 日未取到"}

    return _cached(f"receipt:{symbol}:{vname}:{ex}", 1800, fetch)


def _sector_keywords(sector: str) -> List[str]:
    common = ["中国", "美国", "美联储", "CPI", "PPI", "GDP", "PMI", "利率", "非农",
              "失业", "零售", "社融", "央行", "LPR", "MLF", "关税"]
    extra = {
        "energy": ["原油", "石油", "EIA", "OPEC", "天然气", "能源", "库存"],
        "ferrous": ["钢铁", "铁矿", "煤炭", "焦炭", "房地产", "基建", "粗钢"],
        "base": ["铜", "铝", "锌", "铅", "镍", "锡", "LME", "有色金属", "制造业"],
        "precious": ["黄金", "白银", "美元", "实际利率", "美联储", "避险"],
        "agri": ["大豆", "玉米", "小麦", "棉花", "白糖", "油脂", "USDA", "出口", "天气", "生猪"],
        "financial": ["中国", "央行", "GDP", "CPI", "PMI", "社融", "LPR", "国债", "A股"],
    }
    return list(dict.fromkeys(common + extra.get(sector, [])))


# ---- 昨日事件结果 / 对本次的影响 ----
_EV_REGIONS = ("中国", "美国", "欧元区", "全球")
_EV_TOPICS = [
    ("就业", ["失业", "就业", "非农", "申请", "初请", "职位"]),
    ("通胀", ["CPI", "PPI", "通胀", "物价", "价格指数"]),
    ("增长", ["GDP", "工业产出", "零售", "投资", "房地产", "PMI", "制造业", "消费者信心"]),
    ("货币", ["利率", "央行", "存款便利", "再融资", "记者会", "LPR", "MLF", "政策声明", "会议纪要"]),
    ("贸易", ["出口", "进口", "贸易", "进出口"]),
    ("信贷", ["社融", "信贷", "货币供应", "M2"]),
]


def _prev_weekday(d: date) -> date:
    d -= timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def _ev_topics(text: str) -> set:
    t = str(text or "")
    return {g for g, kws in _EV_TOPICS if any(k and k in t for k in kws)}


def _evnum(x):
    """从 今值/预期/前值 提取数值, 解析失败返回 None。"""
    if x is None or (isinstance(x, float) and pd.isna(x)):
        return None
    if isinstance(x, (int, float)):
        return float(x)
    m = re.search(r"-?\d+(?:\.\d+)?", str(x).replace(",", ""))
    return float(m.group(0)) if m else None


def _ev_result(actual, forecast, previous):
    """纯数值比较(不判断好坏): 返回 (结果标签, 色调 strong/weak/flat)。"""
    av, fv, pv = _evnum(actual), _evnum(forecast), _evnum(previous)
    if av is None:
        return "已公布", "flat"
    if fv is not None:
        diff = av - fv
        tol = max(0.05, abs(fv) * 0.02)
        if abs(diff) <= tol:
            return "符合预期", "flat"
        return ("高于预期", "strong") if diff > 0 else ("低于预期", "weak")
    if pv is not None:
        diff = av - pv
        tol = max(0.05, abs(pv) * 0.02)
        if abs(diff) <= tol:
            return "持平前值", "flat"
        return ("高于前值", "strong") if diff > 0 else ("低于前值", "weak")
    return "已公布", "flat"


def _ev_impact(y: Dict, tomorrow: List[Dict]) -> str:
    """依据与明日事件的关联度生成"对本次影响"文字。"""
    yt, yr, res = y.get("_topics", set()), y.get("region", ""), y.get("result", "")
    same = [t for t in tomorrow if t.get("region") == yr and (t.get("_topics", set()) & yt)]
    region = [t for t in tomorrow if t.get("region") == yr]
    if same:
        names = "、".join(x["event"] for x in same[:1])
        return f"明日同地区同类「{names}」将公布；昨夜{res}已成新的预期锚，关注本次是否延续或修正。"
    if region:
        return f"明日{yr}另有 {len(region)} 条高影响事件；昨夜「{y['event']}」{res}，关注{yr}数据整体强弱对市场情绪的传导。"
    return f"昨夜「{y['event']}」{res}，为本交易日开盘提供宏观背景参照。"


def _fetch_yesterday(kws: List[str], yds: str, yday: date, tomorrow_events: List[Dict]) -> Dict:
    """上一交易日已公布的相关事件结果 + 对本次影响。"""
    base = {"date": yday.isoformat(), "available": False, "events": []}
    try:
        ydf = ak.macro_info_ws(date=yds)
        if ydf is None or ydf.empty:
            return base
        ylist = []
        for _, r in ydf.iterrows():
            try:
                imp = int(float(r.get("重要性", 0) or 0))
            except Exception:
                imp = 0
            if imp < 2:
                continue
            text = str(r.get("事件", ""))
            region = str(r.get("地区", ""))
            if region not in _EV_REGIONS:
                continue
            if not any(k and k in text for k in kws):
                continue
            actual = r.get("今值", None)
            if actual is None or pd.isna(actual):
                continue  # 只看已公布结果
            forecast = r.get("预期", None)
            previous = r.get("前值", None)
            result, tone = _ev_result(actual, forecast, previous)
            ylist.append({
                "time": str(r.get("时间", ""))[11:16],
                "region": region, "event": text, "importance": imp,
                "actual": "" if pd.isna(actual) else str(actual),
                "forecast": "" if forecast is None or pd.isna(forecast) else str(forecast),
                "previous": "" if previous is None or pd.isna(previous) else str(previous),
                "result": result, "tone": tone, "_topics": _ev_topics(text),
            })
        if not ylist:
            return base
        def rel(e):
            if any(t.get("region") == e["region"] and (t.get("_topics", set()) & e["_topics"]) for t in tomorrow_events):
                return 2
            return 1 if any(t.get("region") == e["region"] for t in tomorrow_events) else 0
        ylist.sort(key=lambda e: (-rel(e), -e["importance"], e["time"]))
        top = ylist[:4]
        for e in top:
            e["impact"] = _ev_impact(e, tomorrow_events)
            e.pop("_topics", None)
        return {"date": yday.isoformat(), "available": True, "events": top,
                "reason": ""}
    except Exception as e:
        base["reason"] = f"昨日日历获取失败: {str(e)[:40]}"
        return base


def get_events(symbol: str, name: str = "", sector: str = "") -> Dict:
    """明日财经日历: 只保留重要性 >=2 且与品种板块相关的条目。"""
    if ak is None:
        return {"available": False, "reason": "无日历数据"}
    tomorrow = _next_weekday(date.today())
    yday = _prev_weekday(date.today())
    ds = tomorrow.strftime("%Y%m%d")
    yds = yday.strftime("%Y%m%d")
    def fetch():
        try:
            df = ak.macro_info_ws(date=ds)
            if df is None or df.empty:
                return {"available": False, "date": tomorrow.isoformat(), "events": []}
            kws = _sector_keywords(sector) + ([name] if name else [])
            out = []
            for _, r in df.iterrows():
                try:
                    imp = int(float(r.get("重要性", 0) or 0))
                except Exception:
                    imp = 0
                if imp < 2:
                    continue
                text = str(r.get("事件", ""))
                region = str(r.get("地区", ""))
                if region not in ("中国", "美国", "欧元区", "全球"):
                    continue
                relevant = any(k and k in text for k in kws)
                if not relevant:
                    continue
                out.append({
                    "time": str(r.get("时间", ""))[11:16],
                    "region": region, "event": text, "importance": imp,
                    "relevant": relevant,
                    "forecast": str(r.get("预期", "")) if pd.notna(r.get("预期", None)) else "",
                    "previous": str(r.get("前值", "")) if pd.notna(r.get("前值", None)) else "",
                })
            out.sort(key=lambda x: (-x["importance"], x["time"]))
            top = out[:5]
            # 给明日事件补主题标签, 供昨日事件匹配"同地区同类"用(不暴露给前端判断)
            for x in top:
                x["_topics"] = _ev_topics(x["event"])
            yest = _fetch_yesterday(kws, yds, yday, top)
            for x in top:
                x.pop("_topics", None)
            return {"available": True, "date": tomorrow.isoformat(), "events": top,
                    "high_count": sum(1 for x in out if x["importance"] >= 3),
                    "yesterday": yest}
        except Exception as e:
            return {"available": False, "date": tomorrow.isoformat(), "events": [],
                    "reason": f"日历获取失败: {str(e)[:50]}",
                    "yesterday": {"date": yday.isoformat(), "available": False, "events": []}}
    return _cached(f"events:{ds}:{sector}", 1800, fetch)


def delivery_risk(symbol: str) -> Dict:
    """临近交割/换月风险: 按合约年月粗算, 不假设具体最后交易日。"""
    s = (symbol or "").upper()
    m = re.search(r"(\d{4})$", s)
    if not m:
        return {"risk": False, "reason": "主力连续合约，无具体交割月"}
    try:
        y, mo = 2000 + int(m.group(1)[:2]), int(m.group(1)[2:])
        first = date(y, mo, 1)
        days = (first - date.today()).days
    except Exception:
        return {"risk": False, "reason": ""}
    if days <= 35:
        return {"risk": True, "days_to_month": days,
                "reason": f"距交割月仅 {max(0, days)} 天，流动性与保证金可能变化，优先看下一主力"}
    return {"risk": False, "days_to_month": days, "reason": ""}


def analyze_fundamentals(symbol: str, name: str = "", exchange: str = "", sector: str = "",
                         contract: str = "") -> Dict:
    def fetch():
        inv = macro.get_inventory(symbol, name)
        basis = get_basis(symbol, name)
        term = get_term_structure(symbol, name)
        receipt = get_receipt(symbol, name, exchange)
        events = get_events(symbol, name, sector)
        dl = delivery_risk(contract or symbol)
        score = 0
        reasons: List[str] = []
        if inv.get("available"):
            b = {"bull": 8, "bear": -8, "neutral": 0}.get(inv.get("bias"), 0)
            score += b
            trend_txt = str(inv.get("trend") or "库存未知")
            reasons.append(f"{trend_txt}，历史 {inv.get('percentile')}% 分位")
        if basis.get("available"):
            score += 8 if basis.get("bias") == "bull" else (-8 if basis.get("bias") == "bear" else 0)
            reasons.append(basis["summary"])
        if term.get("available"):
            score += 6 if term.get("bias") == "bull" else (-6 if term.get("bias") == "bear" else 0)
            reasons.append(term["summary"])
        if receipt.get("available"):
            score += -4 if receipt.get("bias") == "bear" else (4 if receipt.get("bias") == "bull" else 0)
            reasons.append(receipt["summary"])
        flags = []
        if events.get("available"):
            hs = events.get("high_count", 0)
            if hs:
                names = "、".join(x["event"] for x in events["events"] if x["importance"] >= 3)[:80]
                flags.append(f"明日 {hs} 条高影响事件：{names}")
        if dl.get("risk"):
            flags.append(dl["reason"])
        return {
            "available": True, "inventory": inv, "basis": basis, "term": term,
            "receipt": receipt, "events": events, "delivery": dl,
            "score": max(-25, min(25, score)), "reasons": reasons, "flags": flags,
        }
    return _cached(f"fund:{symbol}:{name}:{exchange}:{sector}:{contract}", 1200, fetch)
