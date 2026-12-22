# -*- coding: utf-8 -*-
"""
期权定价信息: 用「别人怎么想」给技术面做确认层, 不预测方向。

三件事(都与现有价格行为正交):
  1. IV 期限结构: 近月 IV 显著高于远月 = 近期风险已被定价, 别在事件前抢跑
  2. IV - HV 溢价: IV 低于实际波动 = 市场自满, 压缩一旦释放容易「超预期」
  3. 行权价持仓墙 + 到期天数: 目标位参考; 到期前后标的易被钉住或到期后释放

数据来源(实测 2026-12-08 可用):
  SHFE/INE  option_vol_shfe(系列级 IV) + option_hist_shfe(逐合约持仓)
  CZCE      option_hist_czce(逐合约 IV, 但 C/P 同值, 只能取水平, 无法算 skew)
  GFEX      option_vol_gfex(系列级 IV)
  DCE       交易所反爬(HTTP 412), 明确标注不可用, 不编造

只展示真实取到的数据; 取不到返回 available=False 并说明原因。
"""
from __future__ import annotations

import re
import time
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional

import numpy as np

try:
    import akshare as ak
except ImportError:
    ak = None

from . import data

# 品种代码 -> (期权品种名, 交易所)
_OPT: Dict[str, tuple] = {
    # 上期所 / 能源中心: 有官方系列级 IV, 可做期限结构 + 逐合约持仓墙
    "CU": ("铜期权", "SHFE"), "AL": ("铝期权", "SHFE"), "ZN": ("锌期权", "SHFE"),
    "PB": ("铅期权", "SHFE"), "NI": ("镍期权", "SHFE"), "SN": ("锡期权", "SHFE"),
    "AU": ("黄金期权", "SHFE"), "AG": ("白银期权", "SHFE"), "RB": ("螺纹钢期权", "SHFE"),
    "RU": ("天胶期权", "SHFE"), "AO": ("氧化铝期权", "SHFE"), "BR": ("丁二烯橡胶期权", "SHFE"),
    "SC": ("原油期权", "INE"),
    # 郑商所: 逐合约 IV 可用但不区分看涨看跌
    "SR": ("白糖期权", "CZCE"), "CF": ("棉花期权", "CZCE"), "MA": ("甲醇期权", "CZCE"),
    "TA": ("PTA期权", "CZCE"), "ZC": ("动力煤期权", "CZCE"), "RM": ("菜籽粕期权", "CZCE"),
    "OI": ("菜籽油期权", "CZCE"), "PK": ("花生期权", "CZCE"), "PX": ("对二甲苯期权", "CZCE"),
    "SH": ("烧碱期权", "CZCE"), "SA": ("纯碱期权", "CZCE"), "PF": ("短纤期权", "CZCE"),
    "SM": ("锰硅期权", "CZCE"), "SF": ("硅铁期权", "CZCE"), "UR": ("尿素期权", "CZCE"),
    "AP": ("苹果期权", "CZCE"), "CJ": ("红枣期权", "CZCE"), "FG": ("玻璃期权", "CZCE"),
    "PR": ("瓶片期权", "CZCE"),
    # 广期所
    "SI": ("工业硅", "GFEX"), "LC": ("碳酸锂", "GFEX"),
}

# 有期权但数据源被反爬拦截的品种(用于给出准确原因, 避免误报「无期权」)
_DCE_OPT = {
    "M": "豆粕", "Y": "豆油", "P": "棕榈油", "C": "玉米", "CS": "玉米淀粉", "A": "豆一",
    "B": "豆二", "I": "铁矿石", "L": "聚乙烯", "V": "PVC", "PP": "聚丙烯", "J": "焦炭",
    "JM": "焦煤", "EG": "乙二醇", "EB": "苯乙烯", "PG": "液化石油气", "LH": "生猪", "JD": "鸡蛋",
}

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


def _recent_dates(n: int = 6) -> List[str]:
    """从今天往前的工作日列表(交易所节假日失败会自动跳到下一天)。"""
    out: List[str] = []
    d = date.today()
    for _ in range(n + 4):
        if d.weekday() < 5:
            out.append(d.strftime("%Y%m%d"))
        if len(out) >= n:
            break
        d -= timedelta(days=1)
    return out


def _to_pct(v) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if f <= 0:
        return None
    p = f * 100 if f <= 3 else f          # 上期所给小数, 郑商所/广期所给百分数
    if not 1 <= p <= 300:                  # 超出合理 IV 范围视为脏数据
        return None
    return round(p, 2)


def _num(v) -> float:
    try:
        return float(str(v).replace(",", "") or 0)
    except (TypeError, ValueError):
        return 0.0


def _parse_contracts(df, code_col: str, oi_col: str, chg_col: Optional[str] = None,
                     vol_col: Optional[str] = None, delta_col: Optional[str] = None) -> List[Dict]:
    """从合约代码解析 月份/看涨看跌/行权价, 聚合到逐合约(持仓/增减仓/成交/Delta)。"""
    rows: List[Dict] = []
    if df is None or code_col not in getattr(df, "columns", []):
        return rows
    for _, r in df.iterrows():
        code = str(r.get(code_col, "")).strip().upper().replace(" ", "")
        m = re.match(r"^([A-Z]{1,2})(\d{3,4})([CP])(\d+)$", code)
        if not m:
            continue
        oi = _num(r.get(oi_col, 0))
        rows.append({
            "code": code, "month": m.group(2), "cp": m.group(3),
            "strike": float(m.group(4)), "oi": oi, "raw": r,
            "chg": _num(r.get(chg_col, 0)) if chg_col else 0.0,
            "vol": _num(r.get(vol_col, 0)) if vol_col else 0.0,
            "delta": _num(r.get(delta_col, 0)) if delta_col else 0.0,
        })
    return rows


def _structure(rows: List[Dict], month: Optional[str] = None) -> Optional[Dict]:
    """期权多空持仓结构(主月): 看涨/看跌持仓、成交、增减仓、PCR 与 Delta 净暴露。

    注意: 期权持仓是买卖双方共同形成的, 持仓量本身只代表"下注规模"而非单边方向;
    Delta 净暴露 = Σ(合约 Delta × 持仓量), 正=整体偏多、负=整体偏空。
    """
    if not rows:
        return None
    sub = [r for r in rows if (month is None or r["month"] == month) and r.get("oi", 0) > 0]
    if not sub:
        return None
    call = [r for r in sub if r["cp"] == "C"]
    put = [r for r in sub if r["cp"] == "P"]
    call_oi = sum(r["oi"] for r in call)
    put_oi = sum(r["oi"] for r in put)
    if call_oi <= 0 and put_oi <= 0:
        return None
    call_chg = sum(r.get("chg", 0) for r in call)
    put_chg = sum(r.get("chg", 0) for r in put)
    call_vol = sum(r.get("vol", 0) for r in call)
    put_vol = sum(r.get("vol", 0) for r in put)
    net_delta = sum(r.get("delta", 0) * r["oi"] for r in sub)
    tot_oi = call_oi + put_oi
    pcr = round(put_oi / call_oi, 3) if call_oi > 0 else None
    pcr_vol = round(put_vol / call_vol, 3) if call_vol > 0 else None
    delta_ratio = round(net_delta / tot_oi, 3) if tot_oi > 0 else None
    # 净Delta敞口(按持仓手数折算, 未乘合约乘数, 用于看方向与相对强弱)
    return {
        "month": month, "call_oi": int(call_oi), "put_oi": int(put_oi),
        "call_chg": int(round(call_chg)), "put_chg": int(round(put_chg)),
        "call_vol": int(call_vol), "put_vol": int(put_vol),
        "pcr_oi": pcr, "pcr_vol": pcr_vol,
        "net_delta": round(net_delta, 0), "delta_ratio": delta_ratio,
        "put_share": round(put_oi / tot_oi * 100, 1) if tot_oi > 0 else None,
    }


def _structure_read(st: Dict) -> Dict:
    """把当前持仓结构翻译成一句人话 + 偏向标签。"""
    if not st:
        return {"tone": "neutral", "label": "结构数据不足", "text": ""}
    pcr = st.get("pcr_oi")
    dr = st.get("delta_ratio")
    cchg, pchg = st.get("call_chg", 0), st.get("put_chg", 0)
    if pcr is None:
        side, tone = "多空结构缺失", "neutral"
    elif pcr >= 1.2:
        side, tone = "看跌期权持仓明显偏重（避险/对冲盘多）", "bear"
    elif pcr >= 1.05:
        side, tone = "看跌期权持仓略偏重（防护需求偏强）", "bear"
    elif pcr <= 0.8:
        side, tone = "看涨期权持仓明显偏重（方向性看多资金多）", "bull"
    elif pcr <= 0.95:
        side, tone = "看涨期权持仓略偏重（看多情绪偏暖）", "bull"
    else:
        side, tone = "看涨/看跌持仓大体均衡", "neutral"
    parts = [f"主月 PCR(看跌/看涨持仓) {pcr:.2f}，{side}"] if pcr is not None else []
    if cchg or pchg:
        if pchg < 0 and abs(pchg) >= abs(cchg):
            parts.append(f"今日看跌减仓 {abs(pchg):d} 手、看涨 {cchg:+d} 手：对冲/避险盘在撤退，防护需求下降")
        elif cchg < 0 and abs(cchg) > abs(pchg):
            parts.append(f"今日看涨减仓 {abs(cchg):d} 手、看跌 {pchg:+d} 手：看多资金在撤退")
        elif pchg > 0 and pchg >= cchg:
            parts.append(f"今日看跌增仓 {pchg:+d} 手、看涨 {cchg:+d} 手：避险/对冲需求上升")
        elif cchg > 0:
            parts.append(f"今日看涨增仓 {cchg:+d} 手、看跌 {pchg:+d} 手：博多/看涨资金增加")
        else:
            parts.append(f"今日看涨 {cchg:+d} 手、看跌 {pchg:+d} 手：增减仓方向不一致，暂不指向单边")
    if dr is not None:
        if dr >= 0.15:
            parts.append(f"持仓按 Delta 折算净偏多({dr:+.2f})")
        elif dr <= -0.15:
            parts.append(f"持仓按 Delta 折算净偏空({dr:+.2f})")
        else:
            parts.append(f"Delta 净暴露接近中性({dr:+.2f})")
    tone2 = tone
    if dr is not None:
        if dr >= 0.15 and tone == "bear":
            tone2 = "neutral"   # 持仓偏空但 Delta 偏多 → 冲突, 标中性
        elif dr <= -0.15 and tone == "bull":
            tone2 = "neutral"
    label = {"bull": "期权结构偏多", "bear": "期权结构偏空", "neutral": "期权结构中性"}[tone2]
    return {"tone": tone2, "label": label, "text": "；".join(parts) + "。",
            "side": side, "conflict": tone2 == "neutral" and tone != "neutral"}


def _expiry_shfe(series: str) -> Optional[date]:
    """上期所/能源中心规则: 标的期货交割月前一个月的倒数第 5 个交易日。
    只按工作日近似(不含法定节假日), 界面上标注「约」。"""
    m = re.match(r"^([a-z]+)(\d{2})(\d{2})$", (series or "").lower())
    if not m:
        return None
    yy, mm = 2000 + int(m.group(2)), int(m.group(3))
    if not 1 <= mm <= 12:
        return None
    try:
        first_of_delivery = date(yy, mm, 1)
    except ValueError:
        return None
    prev_month_end = first_of_delivery - timedelta(days=1)
    d, got = prev_month_end, 0
    while got < 5 and (date.today() - d).days < 400:
        if d.weekday() < 5:
            got += 1
        if got < 5:
            d -= timedelta(days=1)
    return d


def _hv(symbol: str, win: int = 20) -> Optional[float]:
    try:
        bars = data.get_bars(symbol, "daily", win + 25)
    except Exception:
        return None
    if not bars or len(bars) < win + 2:
        return None
    cl = np.array([float(b["close"]) for b in bars], dtype=float)
    if len(cl) < win + 2 or np.any(cl <= 0):
        return None
    ret = np.diff(np.log(cl))[-(win + 1):]
    return round(float(np.std(ret, ddof=1) * np.sqrt(244) * 100), 2)


def _spot(symbol: str, given=None) -> Optional[float]:
    if given:
        try:
            return float(given)
        except (TypeError, ValueError):
            pass
    try:
        bars = data.get_bars(symbol, "daily", 3)
        return float(bars[-1]["close"]) if bars else None
    except Exception:
        return None


def _walls(rows: List[Dict], price: float, month: Optional[str] = None) -> List[Dict]:
    """行权价持仓墙: 同月份内按行权价聚合看涨/看跌持仓, 取离现价 0.5%~8% 内最大的几档。"""
    if not rows or not price:
        return []
    sub = [r for r in rows if (month is None or r["month"] == month)]
    if not sub:
        return []
    agg: Dict[tuple, float] = {}
    for r in sub:
        k = (r["strike"], r["cp"])
        agg[k] = agg.get(k, 0.0) + r["oi"]
    out = []
    for (k, cp), oi in agg.items():
        dist = (k / price - 1) * 100
        if oi <= 0 or abs(dist) < 0.5 or abs(dist) > 8:
            continue
        out.append({
            "strike": round(k, 2), "side": "call" if cp == "C" else "put",
            "oi": int(oi), "distance_pct": round(dist, 2),
        })
    out.sort(key=lambda x: -x["oi"])
    return out[:4]



def _price_chg(symbol: str) -> Optional[float]:
    """标的最近两个交易日收盘涨跌幅(%)，用于反推期权增仓的交易动机。"""
    try:
        bars = data.get_bars(symbol, "daily", 3)
        if bars and len(bars) >= 2:
            a, b = float(bars[-2].get("close") or 0), float(bars[-1].get("close") or 0)
            if a > 0 and b > 0:
                return round((b / a - 1) * 100, 2)
    except Exception:
        pass
    return None


def _strike_flow(rows: List[Dict], price: float, month: Optional[str] = None, half: int = 3) -> Optional[Dict]:
    """逐行权价增仓柱: 主月现价上下各 half 档的看跌/看涨持仓、今日增减仓与差值。

    差值 = 看跌增仓 − 看涨增仓（正=看跌端增仓更多，偏防护；负=看涨端增仓更多）。
    持仓由买卖双方共同形成，只描述盘面变化，不代表单边方向。
    """
    if not rows or not price:
        return None
    sub = [r for r in rows if month is None or r["month"] == month]
    if not sub:
        return None
    agg: Dict[tuple, Dict] = {}
    for r in sub:
        k = (r["strike"], r["cp"])
        a = agg.setdefault(k, {"oi": 0.0, "chg": 0.0, "vol": 0.0})
        a["oi"] += r.get("oi", 0.0)
        a["chg"] += r.get("chg", 0.0)
        a["vol"] += r.get("vol", 0.0)
    strikes = sorted({r["strike"] for r in sub})
    if not strikes:
        return None
    atm = min(strikes, key=lambda k: abs(k - price))
    i = strikes.index(atm)
    win = strikes[max(0, i - half): i + half + 1]
    out: List[Dict] = []
    max_abs = 0.0
    for k in win:
        c = agg.get((k, "C"), {})
        p = agg.get((k, "P"), {})
        cc, pc = int(round(c.get("chg", 0))), int(round(p.get("chg", 0)))
        max_abs = max(max_abs, abs(cc), abs(pc))
        out.append({
            "strike": round(k, 2), "dist_pct": round((k / price - 1) * 100, 2),
            "call_oi": int(round(c.get("oi", 0))), "put_oi": int(round(p.get("oi", 0))),
            "call_chg": cc, "put_chg": pc, "flow_diff": pc - cc,
            "is_atm": k == atm,
        })
    return {
        "month": month, "atm": round(atm, 2), "price": round(price, 2),
        "strikes": out, "max_abs": int(max_abs),
        "put_chg": int(round(sum(x["put_chg"] for x in out))),
        "call_chg": int(round(sum(x["call_chg"] for x in out))),
        "flow_diff": int(round(sum(x["flow_diff"] for x in out))),
    }


def _smile_proxy(rows: List[Dict], price: float, month: Optional[str] = None, half: int = 2) -> Dict:
    """郑商所逐合约 IV 代理: 左翼(低行权价)IV − 右翼(高行权价)IV。

    同一行权价看涨/看跌 IV 相同，只能看微笑两翼，不能当真实认沽/认购偏度。
    """
    if not rows or not price:
        return {"available": False, "reason": "缺少逐档 IV 数据"}
    ivs: Dict[float, List[float]] = {}
    for r in rows:
        if month is not None and r["month"] != month:
            continue
        if r.get("oi", 0) <= 0:
            continue
        iv = _to_pct(r["raw"].get("隐含波动率"))
        if iv and 2 <= iv <= 150:
            ivs.setdefault(r["strike"], []).append(iv)
    if len(ivs) < 3:
        return {"available": False, "reason": "逐档 IV 档位不足，无法计算微笑代理"}
    ks = sorted(ivs)
    k_atm = min(ks, key=lambda k: abs(k - price))
    i = ks.index(k_atm)
    left, right = ks[max(0, i - half):i], ks[i + 1:i + 1 + half]
    if not left or not right:
        return {"available": False, "reason": "现价一侧缺少行权价，无法计算微笑代理"}
    l_iv = round(sum(sum(ivs[k]) / len(ivs[k]) for k in left) / len(left), 2)
    r_iv = round(sum(sum(ivs[k]) / len(ivs[k]) for k in right) / len(right), 2)
    return {
        "available": True, "proxy": True, "month": month, "atm": round(k_atm, 2),
        "left_iv": l_iv, "right_iv": r_iv, "diff": round(l_iv - r_iv, 2),
        "note": "左翼(低行权价)IV − 右翼(高行权价)IV；郑商所同档看涨/看跌 IV 相同，这是波动率微笑形态代理，不等于真实偏度",
    }


def _hedge_read(price_chg: Optional[float], iv_chg: Optional[float],
                st: Optional[Dict], flow: Optional[Dict]) -> Dict:
    """按「期货涨跌 × 看跌/看涨增仓 × IV 变化」反推可能的对冲动机（只写“更像”，不写结论）。"""
    tags: List[Dict] = []
    pchg = st.get("put_chg", 0) if st else (flow or {}).get("put_chg", 0)
    cchg = st.get("call_chg", 0) if st else (flow or {}).get("call_chg", 0)
    diff = pchg - cchg
    iv_up = iv_chg is not None and iv_chg >= 0.3
    iv_dn = iv_chg is not None and iv_chg <= -0.3
    iv_word = "" if iv_chg is None else f"、IV {iv_chg:+.2f} 个点"
    if price_chg is None or (pchg == 0 and cchg == 0):
        tags.append({"tone": "flat", "label": "线索不足",
                     "text": "缺少当日期货涨跌或期权增减仓变化，暂不做动机猜测"})
    elif price_chg <= -0.3 and pchg > 0 and pchg >= cchg:
        if iv_up:
            tags.append({"tone": "down", "label": "更像买保护 / 避险对冲",
                         "text": f"价格跌 {price_chg:.2f}%、看跌增仓 {pchg:+d} 手{iv_word}：下跌中买看跌或囤保护，避险需求升温"})
        elif iv_dn:
            tags.append({"tone": "up", "label": "更像卖看跌收权利金",
                         "text": f"价格跌 {price_chg:.2f}%、看跌增仓 {pchg:+d} 手{iv_word}：跌时 IV 反而回落，更像卖方收权利金、看不跌"})
        else:
            tags.append({"tone": "warn", "label": "避险需求上升（IV 未确认）",
                         "text": f"价格跌 {price_chg:.2f}%、看跌增仓 {pchg:+d} 手（看涨 {cchg:+d} 手）：偏买保护，但缺前一日 IV 对比"})
    elif price_chg >= 0.3 and cchg > 0 and cchg >= pchg:
        if iv_up:
            tags.append({"tone": "up", "label": "更像追多买看涨",
                         "text": f"价格涨 {price_chg:.2f}%、看涨增仓 {cchg:+d} 手{iv_word}：上涨中买看涨，偏方向性追多"})
        elif iv_dn:
            tags.append({"tone": "warn", "label": "更像卖看涨 / 备兑",
                         "text": f"价格涨 {price_chg:.2f}%、看涨增仓 {cchg:+d} 手{iv_word}：涨时 IV 回落，更像持多者卖看涨收租或资金看不涨"})
        else:
            tags.append({"tone": "warn", "label": "看涨增仓偏多（IV 未确认）",
                         "text": f"价格涨 {price_chg:.2f}%、看涨增仓 {cchg:+d} 手（看跌 {pchg:+d} 手）：偏追多，但缺前一日 IV 对比"})
    elif price_chg <= -0.3 and pchg > 0 and cchg > 0 and diff < 0:
        tags.append({"tone": "warn", "label": "多空同时加仓，动机混杂",
                     "text": f"价格跌 {price_chg:.2f}%，看跌增仓 {pchg:+d} 手但看涨增仓 {cchg:+d} 手更多：既有抄底也有保护，不单边解读"})
    elif price_chg >= 0.3 and pchg > 0 and diff > 0:
        tags.append({"tone": "warn", "label": "上涨中仍在加保护",
                     "text": f"价格涨 {price_chg:.2f}% 但看跌增仓 {pchg:+d} 手 > 看涨 {cchg:+d} 手：或有资金逢高买看跌对冲/锁盈"})
    elif diff > 0 and pchg > 0:
        tags.append({"tone": "down", "label": "看跌增仓多于看涨",
                     "text": f"看跌增仓 {pchg:+d} 手 > 看涨 {cchg:+d} 手：防护需求偏强，但价格变动不足以确认动机"})
    elif diff < 0 and cchg > 0:
        tags.append({"tone": "up", "label": "看涨增仓多于看跌",
                     "text": f"看涨增仓 {cchg:+d} 手 > 看跌 {pchg:+d} 手：看多资金偏活跃"})
    else:
        tags.append({"tone": "flat", "label": "增仓未指向单边",
                     "text": f"今日看跌 {pchg:+d} 手、看涨 {cchg:+d} 手，变化有限"})
    if flow and flow.get("strikes"):
        peak = max(flow["strikes"], key=lambda x: max(abs(x["call_chg"]), abs(x["put_chg"])))
        mx = max(abs(peak["call_chg"]), abs(peak["put_chg"]))
        if mx >= 20:
            if abs(peak["put_chg"]) >= abs(peak["call_chg"]):
                tags.append({"tone": "down" if peak["put_chg"] > 0 else "up",
                             "label": f"关键档 {peak['strike']} 看跌{'增仓' if peak['put_chg'] > 0 else '减仓'} {peak['put_chg']:+d} 手",
                             "text": f"距现价 {peak['dist_pct']:+.2f}%，是现价上下 {len(flow['strikes'])} 档里变化最大的一档"})
            else:
                tags.append({"tone": "up" if peak["call_chg"] > 0 else "warn",
                             "label": f"关键档 {peak['strike']} 看涨{'增仓' if peak['call_chg'] > 0 else '减仓'} {peak['call_chg']:+d} 手",
                             "text": f"距现价 {peak['dist_pct']:+.2f}%，是现价上下 {len(flow['strikes'])} 档里变化最大的一档"})
    return {"tags": tags,
            "note": "仅按「期货涨跌 × 看跌/看涨增仓 × IV 变化」反推可能的交易动机；期权持仓由买卖双方共同形成，无法确认谁是买方，也不能直接等同“聪明钱做空”。"}


def _confirm(iv_near: Optional[float], iv_far: Optional[float],
             vrp: Optional[float], slope: Optional[float]) -> Dict:
    """把期权信息压成对「蓄势待发」的一条修正(不预测方向)。"""
    if iv_near is None or vrp is None:
        return {"score": 0, "label": "中性", "text": "期权数据不完整，不做修正"}
    if vrp <= -3 and (slope is None or slope <= 3):
        return {"score": 7, "label": "真压缩",
                "text": f"IV 低于实波 {abs(vrp):.1f} 个点、曲线平坦，市场未定价波动，压缩可信"}
    if slope is not None and slope >= 6:
        return {"score": -3, "label": "近月已定价",
                "text": f"近月 IV 高出次近月 {slope:.1f} 个点，近期风险已被定价，勿在消息前抢跑"}
    if vrp >= 6:
        return {"score": -4, "label": "期权偏贵",
                "text": f"IV 高出实波 {vrp:.1f} 个点：权利金(保险费)偏贵，与看多/看空无关；市场已充分警惕，方向性交易成本高"}
    if vrp >= 3:
        return {"score": -1, "label": "略偏贵",
                "text": f"IV 比实波高 {vrp:.1f} 个点：期权权利金(保险费)略贵，不代表看多或看空；突破买入期权需要更大力度才划算"}
    if vrp <= -1.5:
        return {"score": 3, "label": "偏便宜",
                "text": f"IV 比实波低 {abs(vrp):.1f} 个点，市场对波动定价不足"}
    return {"score": 0, "label": "定价中性",
            "text": f"IV 与实波基本贴合（差 {vrp:+.1f}），期权未提供额外信息"}


# ── 方向 × 速度 → 期权单腿策略(五步法第 2/3 步) ──────────────────────────
# 方向: 期货日线的客观技术方向(近5/10日收益 + 均线排列), 不依赖用户手动体检
# 速度: 趋势效率 ER = |区间净位移| / Σ|逐日变化|, 越高越"义无反顾"(快), 越低越"反复犹豫"(慢)
# 映射: 快涨→买看涨 / 慢涨→卖看跌 / 快跌→买看跌 / 慢跌→卖看涨; 方向不明→观望
_QUADRANT = {
    "bull_fast": {
        "leg": "buy_call", "leg_cn": "买入看涨", "view": "看大涨 / 快速上涨",
        "side": "buyer", "max_profit": "理论上无限", "max_loss": "限于权利金",
    },
    "bull_slow": {
        "leg": "sell_put", "leg_cn": "卖出看跌", "view": "看不跌 / 慢涨或跌后企稳",
        "side": "seller", "max_profit": "收取的权利金", "max_loss": "标的暴跌需接货、亏损可能很大",
    },
    "bear_fast": {
        "leg": "buy_put", "leg_cn": "买入看跌", "view": "看大跌 / 快速下跌",
        "side": "buyer", "max_profit": "标的跌得越多赚得越多", "max_loss": "限于权利金",
    },
    "bear_slow": {
        "leg": "sell_call", "leg_cn": "卖出看涨", "view": "看不涨 / 慢跌或涨不动",
        "side": "seller", "max_profit": "收取的权利金", "max_loss": "标的大涨时理论亏损无限",
    },
}


def _efficiency(closes: List[float], win: int) -> Optional[float]:
    """趋势效率 ER: 区间净位移 / 逐日绝对变化之和。0~1, 越高越单边干脆。"""
    seg = closes[-(win + 1):]
    if len(seg) < win + 1:
        return None
    path = sum(abs(seg[i] - seg[i - 1]) for i in range(1, len(seg)))
    if path <= 0:
        return None
    return round(abs(seg[-1] - seg[0]) / path, 3)


def _strategy_advice(symbol: str, vrp: Optional[float]) -> Dict:
    """从期货日线客观算出 方向×速度 → 期权单腿策略建议(仅供参考, 非交易指令)。

    方向分: 近5日/10日收益符号 + MA5/MA20/MA60 排列, ±2 以上才算明确方向。
    速度: 20日趋势效率 ER, >=0.32 视为"有速度(快)", 否则"磨蹭(慢)"。
    再叠加 VRP(权利金贵贱)给出买方成本/卖方收益提示, 卖方必带风险不对称警示。
    """
    na = {"available": False, "text": "日线样本不足，无法给出策略建议"}
    try:
        bars = data.get_bars(symbol, "daily", 90)
    except Exception:
        return na
    closes = []
    for b in bars or []:
        try:
            c = float(b["close"])
        except (TypeError, ValueError, KeyError):
            continue
        if c > 0:
            closes.append(c)
    if len(closes) < 60:
        return na

    ret5 = (closes[-1] / closes[-6] - 1) * 100
    ret10 = (closes[-1] / closes[-11] - 1) * 100
    ma5 = sum(closes[-5:]) / 5
    ma20 = sum(closes[-20:]) / 20
    ma60 = sum(closes[-60:]) / 60

    score = 0
    if ret5 > 0.5 and ma5 > ma20:
        score += 1
    elif ret5 < -0.5 and ma5 < ma20:
        score -= 1
    if ret10 > 1.0:
        score += 1
    elif ret10 < -1.0:
        score -= 1
    if ma5 > ma20 > ma60:
        score += 1
    elif ma5 < ma20 < ma60:
        score -= 1

    if score >= 2:
        direction, direction_cn = "bull", "偏多"
    elif score <= -2:
        direction, direction_cn = "bear", "偏空"
    else:
        direction, direction_cn = "neutral", "方向不清"

    er = _efficiency(closes, 20) or 0.0
    if direction == "neutral":
        speed, speed_cn = "na", "方向未定，速度无意义"
    else:
        speed, speed_cn = ("fast", "干脆有速度") if er >= 0.32 else ("slow", "反复磨蹭、走得费力")

    if direction == "neutral":
        strategy = {
            "leg": "wait", "leg_cn": "观望 / 不做单边", "view": "方向不清，先等信号明确",
            "side": "none", "max_profit": "—", "max_loss": "—",
        }
    else:
        strategy = dict(_QUADRANT[f"{direction}_{speed}"])

    # VRP 叠加: 权利金贵贱对买方(成本)/卖方(收益)的含义相反
    is_buyer = strategy["side"] == "buyer"
    is_seller = strategy["side"] == "seller"
    if vrp is None:
        vrp_advice, vrp_tone = "缺少期权定价数据，无法判断权利金贵贱", "mid"
    elif vrp >= 6:
        vrp_advice = ("权利金明显偏贵：买方成本高，需更大行情才划算，可考虑价差组合或等回落"
                      if is_buyer else "权利金偏贵对卖方有利、收得更多，但仍要防尾部风险并设止损")
        vrp_tone = "warn" if is_buyer else "good"
    elif vrp >= 3:
        vrp_advice = ("权利金略贵：买方成本偏高，突破需要更大力度"
                      if is_buyer else "权利金略贵，卖方收取的权利金相对划算")
        vrp_tone = "warn" if is_buyer else "good"
    elif vrp <= -1.5:
        vrp_advice = ("权利金偏便宜：买方成本低，适合博方向"
                      if is_buyer else "权利金偏便宜，卖方收得少、性价比下降")
        vrp_tone = "good" if is_buyer else "warn"
    else:
        vrp_advice, vrp_tone = "定价中性，贵贱未提供额外信息", "mid"

    if is_seller:
        risk_note = ("⚠ 卖方风险不对称：最大亏损可能远超收到的权利金"
                     "（卖看涨理论亏损无限 / 卖看跌暴跌需接货），必须有保证金与止损纪律，不宜裸卖。")
    elif is_buyer:
        risk_note = "买方最大亏损限于权利金，风险可控；但时间价值会衰减，方向对了也要看兑现节奏。"
    else:
        risk_note = "方向未明时任何单边腿都是猜，等信号更清晰再表达观点更稳妥。"

    rationale = (f"近5日 {ret5:+.1f}%、近10日 {ret10:+.1f}%，均线呈"
                 f"{'多头' if score > 0 else '空头' if score < 0 else '缠绕'}排列 → {direction_cn}；"
                 + (f"20日趋势效率 ER {er:.2f}（{speed_cn}）→ 建议 {strategy['leg_cn']}。"
                    if direction != "neutral" else "方向信号不足，暂不给方向性建议。"))

    return {
        "available": True,
        "direction": direction, "direction_cn": direction_cn,
        "speed": speed, "speed_cn": speed_cn, "er": er,
        "ret5": round(ret5, 2), "ret10": round(ret10, 2), "score": score,
        "strategy": strategy,
        "vrp_advice": vrp_advice, "vrp_tone": vrp_tone,
        "risk_note": risk_note, "rationale": rationale,
        "quadrants": [
            {"key": "bull_fast", "label": "快涨 → 买看涨", "active": direction == "bull" and speed == "fast"},
            {"key": "bull_slow", "label": "慢涨 → 卖看跌", "active": direction == "bull" and speed == "slow"},
            {"key": "bear_fast", "label": "快跌 → 买看跌", "active": direction == "bear" and speed == "fast"},
            {"key": "bear_slow", "label": "慢跌 → 卖看涨", "active": direction == "bear" and speed == "slow"},
        ],
        "note": ("方向来自期货日线的客观技术判断（近5/10日收益 + 均线排列），非你的手动体检方向；"
                 "速度用趋势效率 ER 衡量走势是否干脆。仅供参考，不构成交易指令。"),
    }


def _fetch_shfe(opt_name: str, price: Optional[float]) -> Dict:
    """上期所/能源中心: 官方系列级 IV + 逐合约持仓。"""
    term: List[Dict] = []
    used = None
    for ds in _recent_dates(5):
        try:
            df = ak.option_vol_shfe(symbol=opt_name, trade_date=ds)
        except Exception:
            continue
        if df is None or len(df) == 0:
            continue
        for _, r in df.iterrows():
            s = str(r.get("合约系列", "")).strip().lower()
            if not re.match(r"^[a-z]{1,2}\d{4}$", s):
                continue
            iv = _to_pct(r.get("隐含波动率"))
            try:
                oi = float(str(r.get("持仓量", 0)).replace(",", "") or 0)
            except (TypeError, ValueError):
                oi = 0.0
            if iv is None:
                continue
            term.append({"series": s, "iv": iv, "oi": int(oi)})
        if term:
            used = ds
            break
    if not term:
        return {"available": False, "reason": "上期所期权 IV 暂取不到"}
    term.sort(key=lambda x: x["series"])
    live = [t for t in term if t["oi"] > 0] or term
    near, far = live[0], live[1] if len(live) > 1 else live[0]
    # 远月取「次近月」而非最远月: 跨 8~10 个月的期限差主要反映期限溢价, 会稀释事件定价
    for t in live[1:]:
        if t["oi"] >= max(1.0, near["oi"] * 0.05):
            far = t
            break

    walls: List[Dict] = []
    struct = None
    flow = None
    main = max(live, key=lambda x: x["oi"])["series"]
    for ds in ([used] + [d for d in _recent_dates(4) if d != used]):
        try:
            hd = ak.option_hist_shfe(symbol=opt_name, trade_date=ds)
            rows = _parse_contracts(hd, "合约代码", "持仓量", "持仓量变化", "成交量", "德尔塔")
            if rows:
                walls = _walls(rows, price or 0, month=main[-4:])
                struct = _structure(rows, main[-4:])
                flow = _strike_flow(rows, price or 0, main[-4:])
                used = ds
                break
        except Exception:
            continue

    # 前一日同系列 IV → 单日 IV 变化（反推买保护 vs 卖权利金）
    iv_chg = None
    try:
        for pds in [d for d in _recent_dates(9) if d < used][:4]:
            try:
                pdf = ak.option_vol_shfe(symbol=opt_name, trade_date=pds)
            except Exception:
                continue
            if pdf is None or len(pdf) == 0:
                continue
            for _, pr in pdf.iterrows():
                if str(pr.get("合约系列", "")).strip().lower() == near["series"]:
                    piv = _to_pct(pr.get("隐含波动率"))
                    if piv is not None:
                        iv_chg = round(near["iv"] - piv, 2)
                    break
            if iv_chg is not None:
                break
    except Exception:
        iv_chg = None

    exp = _expiry_shfe(main)
    return {
        "available": True, "exchange": "SHFE", "date": used, "method": "官方系列 IV",
        "term": term[:8], "main_series": main,
        "iv_near": near["iv"], "iv_far": far["iv"],
        "near_series": near["series"], "far_series": far["series"],
        "walls": walls, "structure": struct, "strike_flow": flow, "iv_chg": iv_chg,
        "expiry": exp.isoformat() if exp else None,
        "days_to_expiry": (exp - date.today()).days if exp else None,
    }


def _fetch_czce(opt_name: str, code: str, price: Optional[float]) -> Dict:
    """郑商所: 逐合约 IV(不分 C/P), 只取 ATM 附近水平 + 持仓墙。"""
    for ds in _recent_dates(5):
        try:
            df = ak.option_hist_czce(symbol=opt_name, trade_date=ds)
        except Exception:
            continue
        rows = _parse_contracts(df, "合约代码", "持仓量", "增减量", "成交量(手)", "DELTA")
        rows = [r for r in rows if r["code"].startswith(code.upper())]
        if not rows:
            continue
        months: Dict[str, float] = {}
        for r in rows:
            months[r["month"]] = months.get(r["month"], 0.0) + r["oi"]
        live = [m for m, v in months.items() if v > 0]
        if not live:
            continue
        main = max(live, key=lambda m: months[m])
        sub = [r for r in rows if r["month"] == main]
        ivs = []
        for r in sub:
            iv = _to_pct(r["raw"].get("隐含波动率"))
            if iv and 2 <= iv <= 150 and r["oi"] > 0:
                ivs.append((r["strike"], iv))
        if not ivs:
            continue
        atm = min(ivs, key=lambda x: abs(x[0] - (price or x[0])))
        walls = _walls(rows, price or 0, month=main)
        # 前一日主月 ATM IV → 单日 IV 变化
        iv_chg = None
        try:
            for pds in [d for d in _recent_dates(9) if d < ds][:4]:
                try:
                    pdf = ak.option_hist_czce(symbol=opt_name, trade_date=pds)
                except Exception:
                    continue
                prows = _parse_contracts(pdf, "合约代码", "持仓量", "增减量", "成交量(手)", "DELTA")
                prows = [r for r in prows if r["code"].startswith(code.upper()) and r["month"] == main and r["oi"] > 0]
                pivs = []
                for r in prows:
                    piv = _to_pct(r["raw"].get("隐含波动率"))
                    if piv and 2 <= piv <= 150:
                        pivs.append((r["strike"], piv))
                if pivs:
                    patm = min(pivs, key=lambda x: abs(x[0] - (price or x[0])))
                    iv_chg = round(atm[1] - patm[1], 2)
                    break
        except Exception:
            iv_chg = None
        return {
            "available": True, "exchange": "CZCE", "date": ds, "method": "逐合约 IV(不分看涨看跌)",
            "term": [{"series": main, "iv": atm[1], "oi": int(months[main])}],
            "main_series": main, "iv_near": atm[1], "iv_far": None,
            "near_series": main, "far_series": None,
            "walls": walls, "structure": _structure(rows, main),
            "strike_flow": _strike_flow(rows, price or 0, main),
            "iv_chg": iv_chg, "smile": _smile_proxy(rows, price or 0, main),
            "expiry": None, "days_to_expiry": None,
            "atm_strike": atm[0],
        }
    return {"available": False, "reason": "郑商所期权行情暂取不到"}


def _fetch_gfex(opt_name: str, price: Optional[float]) -> Dict:
    for ds in _recent_dates(5):
        try:
            df = ak.option_vol_gfex(symbol=opt_name, trade_date=ds)
        except Exception:
            continue
        if df is None or len(df) == 0:
            continue
        term = []
        for _, r in df.iterrows():
            s = str(r.get("合约系列", "")).strip().lower()
            if not re.match(r"^[a-z]{1,2}\d{4}$", s):
                continue
            iv = _to_pct(r.get("隐含波动率"))
            if iv:
                term.append({"series": s, "iv": iv, "oi": 0})
        if not term:
            continue
        term.sort(key=lambda x: x["series"])
        n = len(term)
        far = term[1] if n > 1 else term[0]
        iv_chg = None
        try:
            for pds in [d for d in _recent_dates(9) if d < ds][:4]:
                try:
                    pdf = ak.option_vol_gfex(symbol=opt_name, trade_date=pds)
                except Exception:
                    continue
                if pdf is None or len(pdf) == 0:
                    continue
                for _, pr in pdf.iterrows():
                    if str(pr.get("合约系列", "")).strip().lower() == term[0]["series"]:
                        piv = _to_pct(pr.get("隐含波动率"))
                        if piv is not None:
                            iv_chg = round(term[0]["iv"] - piv, 2)
                        break
                if iv_chg is not None:
                    break
        except Exception:
            iv_chg = None
        return {
            "available": True, "exchange": "GFEX", "date": ds, "method": "官方系列 IV",
            "term": term[:8], "main_series": term[0]["series"],
            "iv_near": term[0]["iv"], "iv_far": far["iv"],
            "near_series": term[0]["series"], "far_series": far["series"],
            "walls": [], "structure": None, "strike_flow": None, "iv_chg": iv_chg,
            "expiry": None, "days_to_expiry": None,
        }
    return {"available": False, "reason": "广期所期权 IV 暂取不到"}


def analyze_options(symbol: str, name: str = "", price=None) -> Dict:
    """品种期权定价概览。无期权/无数据时 available=False, 不参与任何评分。"""
    root = _root(symbol)
    if ak is None:
        return {"available": False, "has_option": False, "reason": "环境未安装数据依赖"}
    spec = _OPT.get(root)
    if not spec:
        if root in _DCE_OPT:
            return {"available": False, "has_option": True,
                    "reason": f"{_DCE_OPT[root]}期权有大商所接口反爬，暂不可用"}
        return {"available": False, "has_option": False, "reason": "该品种暂无场内期权"}

    opt_name, ex = spec
    spot = _spot(symbol, price)
    key = f"opt:{root}:{date.today().isoformat()}"
    cached = _cache.get(key)
    if cached and time.time() - cached[0] < 1800:
        base = cached[1]
    else:
        try:
            if ex in ("SHFE", "INE"):
                base = _fetch_shfe(opt_name, spot)
            elif ex == "CZCE":
                base = _fetch_czce(opt_name, root, spot)
            else:
                base = _fetch_gfex(opt_name, spot)
        except Exception as e:
            base = {"available": False, "reason": f"期权数据获取失败: {str(e)[:60]}"}
        _cache[key] = (time.time(), base)

    if not base.get("available"):
        return {"available": False, "has_option": True, "opt_name": opt_name,
                "reason": base.get("reason", "期权数据不可用")}

    hv = _hv(symbol)
    iv_near, iv_far = base["iv_near"], base["iv_far"]
    same_series = base.get("far_series") == base.get("near_series")
    slope = round(iv_near - iv_far, 2) if (iv_near is not None and iv_far is not None and not same_series) else None
    vrp = round(iv_near - hv, 2) if (iv_near is not None and hv) else None
    confirm = _confirm(iv_near, iv_far, vrp, slope)

    parts = [f"近月 {base['near_series']} IV {iv_near:.1f}%"]
    if iv_far is not None and slope is not None:
        parts.append(f"次近月 {base['far_series']} {iv_far:.1f}%（近端斜率 {slope:+.1f}）")
    if hv:
        parts.append(f"20日实波 {hv:.1f}%")
    if base.get("days_to_expiry") is not None:
        parts.append(f"距到期约 {base['days_to_expiry']} 天")
    summary = "，".join(parts) + "。"

    st = base.get("structure")
    sread = _structure_read(st) if st else None
    flow = base.get("strike_flow")
    price_chg = _price_chg(symbol)
    hedge = _hedge_read(price_chg, base.get("iv_chg"), st, flow)
    skew = base.get("smile") or {
        "available": False,
        "reason": ("该数据源仅提供系列级 IV，没有逐档看涨/看跌 IV，偏度（认沽 IV − 认购 IV）不可计算，不编造数值"
                   if ex != "CZCE" else "逐档 IV 档位不足，暂无法计算微笑代理"),
    }
    try:
        strategy_advice = _strategy_advice(symbol, vrp)
    except Exception:
        strategy_advice = {"available": False, "text": "策略建议计算失败"}
    out = dict(base)
    out.update({
        "has_option": True, "opt_name": opt_name, "root": root, "price": spot,
        "hv20": hv, "slope": slope, "vrp": vrp,
        "confirm": confirm, "summary": summary,
        "strategy_advice": strategy_advice,
        "structure": st, "structure_read": sread,
        "price_chg": price_chg, "iv_chg": base.get("iv_chg"),
        "strike_flow": flow, "hedge_read": hedge, "skew": skew,
        "skew_note": ("视频里的偏度、单日回补需要同一行权价同时有看涨/看跌 IV；当前交易所免费日频不提供该口径。"
                      "本卡片只用「逐档增仓 + 单日 IV 变化」做动机猜测，并明确标注不确定性。"),
        "note": "期权只做确认/否决，不预测方向；IV 高只代表市场怕，不代表会跌。",
        "vrp_note": ("IV−实波 = 隐含波动率 − 20日历史实波，衡量的是'期权保险费贵不贵'（波动率定价），"
                     "不是看多或看空的投票：为正=权利金偏贵，为负=偏便宜。"),
        "hedge_note": ("机构在期货上亏钱时，一般不是靠期权'赚回来'，而是用期权做风险管理/对冲："
                       "持有期货多单时买入看跌期权(保护性看跌)或卖出看涨期权(备兑)，持有空单时反向操作。"
                       "对冲会在期权盘面留下痕迹：看跌持仓与成交上升(PCR 走高)、看跌看涨持仓差扩大、"
                       "看跌持仓墙贴近现价。注意持仓是买卖双方共同形成的，PCR 高只说明'保险买得多'，"
                       "不等于价格一定跌，需结合期货价格位置、IV 与增仓方向一起看。"),
    })
    return out


def _flow_stats(recs: List[Dict]) -> Dict:
    """把若干交易日的 PCR / Delta 样本分组, 统计后续 1/3/5 日期货涨跌。"""
    out: Dict = {"n": len(recs)}
    for h in (1, 3, 5):
        vals = [r["fwd"].get(str(h)) for r in recs if r["fwd"].get(str(h)) is not None]
        out[f"ret{h}"] = round(sum(vals) / len(vals), 2) if vals else None
        out[f"up{h}"] = round(sum(1 for v in vals if v > 0) / len(vals) * 100, 1) if vals else None
        out[f"n{h}"] = len(vals)
    return out


def analyze_options_history(symbol: str, days: int = 30) -> Dict:
    """期权持仓结构(PCR / 净Delta) → 期货后续走势的历史检验。

    用本品种近 days 个交易日的逐日期权合约数据(主月)聚合出 PCR 与 Delta 净暴露,
    再与期货日线对齐, 统计: 高/低 PCR 日、净Delta 偏多/偏空日之后 1/3/5 日
    期货平均涨跌与上涨概率。样本仅约 30 个交易日, 明确标注仅供参考、不构成信号。
    """
    root = _root(symbol)
    spec = _OPT.get(root)
    if not spec:
        if root in _DCE_OPT:
            return {"available": False, "reason": f"{_DCE_OPT[root]}期权有大商所接口反爬，暂无法统计期权-期货联动"}
        return {"available": False, "reason": "该品种暂无场内期权"}
    opt_name, ex = spec
    if ex not in ("SHFE", "INE", "CZCE"):
        return {"available": False, "reason": "该交易所期权逐合约历史数据暂不可用"}
    key = f"opthist:{root}:{date.today().isoformat()}:{days}"
    cached = _cache.get(key)
    if cached and time.time() - cached[0] < 21600:
        return cached[1]

    try:
        dbars = data.get_bars(symbol, "daily", days + 25)
    except Exception:
        dbars = []
    dbars = [b for b in dbars if str(b.get("time", ""))]
    if len(dbars) < 15:
        res = {"available": False, "reason": "期货日线样本不足，无法对齐历史统计"}
        _cache[key] = (time.time(), res)
        return res
    dates = [str(b["time"])[:10] for b in dbars][-days:]
    idx_of = {str(b["time"])[:10]: i for i, b in enumerate(dbars)}
    closes = [float(b.get("close", 0) or 0) for b in dbars]

    recs: List[Dict] = []
    for dstr in dates:
        ds = dstr.replace("-", "")
        df = None
        for _try in range(2):   # 偶发单日接口失败重试一次
            try:
                df = (ak.option_hist_shfe(symbol=opt_name, trade_date=ds) if ex in ("SHFE", "INE")
                      else ak.option_hist_czce(symbol=opt_name, trade_date=ds))
                if df is not None and len(df) > 0:
                    break
            except Exception:
                df = None
        if df is None or len(df) == 0:
            continue
        if ex in ("SHFE", "INE"):
            rows = _parse_contracts(df, "合约代码", "持仓量", "持仓量变化", "成交量", "德尔塔")
        else:
            rows = _parse_contracts(df, "合约代码", "持仓量", "增减量", "成交量(手)", "DELTA")
            rows = [r for r in rows if r["code"].startswith(root.upper())]
        if not rows:
            continue
        months: Dict[str, float] = {}
        for r in rows:
            months[r["month"]] = months.get(r["month"], 0.0) + r["oi"]
        live = [m for m, v in months.items() if v > 0]
        if not live:
            continue
        main = max(live, key=lambda m: months[m])
        st = _structure(rows, main)
        if not st or st.get("pcr_oi") is None:
            continue
        i = idx_of.get(dstr)
        fwd: Dict[str, Optional[float]] = {}
        if i is not None and closes[i] > 0:
            for h in (1, 3, 5):
                if i + h < len(dbars) and closes[i + h] > 0:
                    fwd[str(h)] = round((closes[i + h] / closes[i] - 1) * 100, 2)
        recs.append({
            "date": dstr, "pcr": st["pcr_oi"], "pcr_vol": st.get("pcr_vol"),
            "delta_ratio": st.get("delta_ratio"), "call_chg": st.get("call_chg"),
            "put_chg": st.get("put_chg"), "fwd": fwd,
        })

    if len(recs) < 8:
        res = {"available": False,
               "reason": f"仅取到 {len(recs)} 个交易日的期权持仓样本（需≥8天），暂不做历史统计"}
        _cache[key] = (time.time(), res)
        return res

    # PCR 三分位: 低 PCR(看涨持仓重) / 高 PCR(看跌持仓重)
    pcr_vals = sorted(r["pcr"] for r in recs)
    lo_cut = pcr_vals[max(0, len(pcr_vals) // 3 - 1)]
    hi_cut = pcr_vals[min(len(pcr_vals) - 1, len(pcr_vals) * 2 // 3)]
    low_recs = [r for r in recs if r["pcr"] <= lo_cut]
    high_recs = [r for r in recs if r["pcr"] >= hi_cut]
    # 净Delta: 用中位数分上半区/下半区(避免某品种长期全为负导致一组为空)
    dvals = sorted((r.get("delta_ratio") or 0) for r in recs)
    d_med = dvals[len(dvals) // 2]
    pos_recs = [r for r in recs if (r.get("delta_ratio") or 0) > d_med]
    neg_recs = [r for r in recs if (r.get("delta_ratio") or 0) <= d_med]
    # 看跌增仓差 = 看跌增仓 − 看涨增仓: >0 偏防护/对冲，≤0 偏看涨
    put_add = [r for r in recs if (r.get("put_chg", 0) - r.get("call_chg", 0)) > 0]
    call_add = [r for r in recs if (r.get("put_chg", 0) - r.get("call_chg", 0)) <= 0]

    res = {
        "available": True, "days": len(recs), "range": [recs[0]["date"], recs[-1]["date"]],
        "pcr_buckets": {
            "low": {"label": f"低 PCR（≤{lo_cut:.2f}，看涨持仓偏重）",
                    "range": [min(r["pcr"] for r in low_recs), max(r["pcr"] for r in low_recs)],
                    **(_flow_stats(low_recs))},
            "high": {"label": f"高 PCR（≥{hi_cut:.2f}，看跌持仓偏重）",
                     "range": [min(r["pcr"] for r in high_recs), max(r["pcr"] for r in high_recs)],
                     **(_flow_stats(high_recs))},
        },
        "delta_buckets": {
            "pos": {"label": f"净 Delta 高于中位（>{d_med:+.2f}，相对偏多）",
                    **(_flow_stats(pos_recs))},
            "neg": {"label": f"净 Delta 低于中位（≤{d_med:+.2f}，相对偏空）",
                    **(_flow_stats(neg_recs))},
        },
        "flow_buckets": {
            "put_add": {"label": f"看跌增仓 > 看涨增仓（偏买保护/对冲，{len(put_add)}天）",
                        **(_flow_stats(put_add))},
            "call_add": {"label": f"看跌增仓 ≤ 看涨增仓（偏追多/卖看跌，{len(call_add)}天）",
                         **(_flow_stats(call_add))},
        },
        "baseline": {"label": "全部样本", **(_flow_stats(recs))},
        "series": [{"date": r["date"], "pcr": r["pcr"], "delta_ratio": r["delta_ratio"]} for r in recs],
        "note": (f"用本品种近 {len(recs)} 个交易日（{recs[0]['date'][5:]}~{recs[-1]['date'][5:]}）主月期权逐日持仓聚合；"
                 "PCR=看跌持仓/看涨持仓，净Delta=Σ(Delta×持仓)/总持仓。样本有限，"
                 "只用于理解'期权持仓结构变化后期货通常怎么走'，不构成交易信号。"),
    }
    _cache[key] = (time.time(), res)
    return res
