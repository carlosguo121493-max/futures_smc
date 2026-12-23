# -*- coding: utf-8 -*-
"""
宏观分析引擎: 从库存、持仓、价格趋势、波动率、基差等维度分析品种基本面与技术面状态。
并提供全市场扫描, 按"趋势明确度"筛选品种。
"""
from __future__ import annotations
import json
import os
import re
import time
import threading
from typing import Dict, List, Optional
import numpy as np
import pandas as pd

try:
    import akshare as ak
except ImportError:
    ak = None

from . import data
from . import external, readiness, smc, chan, entry, fundflow

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data")

# 库存接口品种名映射: 主力代码前缀 -> 东财库存品种名
_INV_MAP_PATH = os.path.join(DATA_DIR, "inventory_name_map.json")
try:
    with open(_INV_MAP_PATH, "r", encoding="utf-8") as _f:
        _INV_DICT = json.load(_f)  # 中文名 -> 代码
except Exception:
    _INV_DICT = {}

# 常见别名 -> 库存品种中文名
_INV_ALIAS = {
    "燃料油": "燃油", "低硫燃料油": "低硫燃料油", "铜": "沪铜", "铝": "沪铝",
    "锌": "沪锌", "铅": "沪铅", "锡": "锡", "镍": "镍", "黄金": "沪金", "白银": "沪银",
    "棉花": "郑棉", "天然橡胶": "橡胶", "塑料": "聚乙烯", "聚丙烯": "聚丙烯",
    "棕榈油": "棕榈", "菜籽油": "菜油", "葵花籽油": "葵油", "热轧卷板": "热卷",
    "20号胶": "20号胶", "集运指数欧线期货": "", "沪深300指数期货": "沪深300",
    "上证50指数期货": "上证50", "中证500指数期货": "中证500", "中证指数期货": "中证1000",
    "5年期国债期货": "5年期国债", "2年期国债期货": "2年期国债",
    "10年期国债期货": "10年期国债", "对二甲苯": "对二甲苯", "瓶片": "瓶片",
    "胶版印刷纸": "胶版印刷纸", "铸造铝合金": "铸造铝合金", "工业硅": "工业硅",
    "碳酸锂": "碳酸锂", "多晶硅": "多晶硅", "氢氧化锂": "氢氧化锂",
}

# ---------------- 缓存 ----------------
_cache: Dict[str, tuple] = {}
_lock = threading.Lock()

def _cached(key: str, ttl: int, fn, accept=None, force: bool = False):
    now = time.time()
    with _lock:
        hit = _cache.get(key)
        if hit and not force and now - hit[0] < ttl:
            if accept is None or accept(hit[1]):
                return hit[1]
            _cache.pop(key, None)            # 命中的缓存内容不完整/为空 -> 清掉重新计算
    value = fn()
    if accept is None or accept(value):
        with _lock:
            _cache[key] = (time.time(), value)
    return value


# ============ 库存数据 ============
def _find_inventory_name(symbol: str, variety_name: str = "") -> Optional[str]:
    """根据主力代码或品种名找到库存接口使用的品种名"""
    s = (symbol or "").upper()
    # 用主力代码查映射表的代码值
    for cn, code in _INV_DICT.items():
        if code.upper() == s:
            return cn
    # 用品种名/别名
    nm = (variety_name or "").strip()
    for cand in [nm, _INV_ALIAS.get(nm, "")]:
        if cand in _INV_DICT:
            return cand
    return None


def get_inventory(symbol: str, variety_name: str = "") -> Dict:
    """获取库存数据与趋势分析"""
    inv_name = _find_inventory_name(symbol, variety_name)
    if not inv_name or ak is None:
        return {"available": False, "name": "", "reason": "该品种暂无库存数据"}
    def fetch():
        try:
            df = ak.futures_inventory_em(symbol=inv_name)
            if df is None or df.empty:
                return {"available": False, "name": inv_name, "reason": "库存数据为空"}
            # 标准化
            df = df.copy()
            date_col = "日期" if "日期" in df.columns else df.columns[0]
            inv_col = "库存" if "库存" in df.columns else df.columns[1]
            df[date_col] = pd.to_datetime(df[date_col])
            df = df.sort_values(date_col)
            df[inv_col] = pd.to_numeric(df[inv_col], errors="coerce")
            df = df.dropna(subset=[inv_col])
            if df.empty:
                return {"available": False, "name": inv_name, "reason": "库存数据无效"}
            vals = df[inv_col].values
            cur = float(vals[-1])
            prev = float(vals[-2]) if len(vals) > 1 else cur
            week_ago = float(vals[-6]) if len(vals) > 5 else float(vals[0])
            month_ago = float(vals[-22]) if len(vals) > 21 else float(vals[0])
            # 历史分位
            pct = float(np.mean(vals <= cur) * 100)
            # 趋势判定: 结合近期斜率
            recent = vals[-8:] if len(vals) >= 8 else vals
            slope = np.polyfit(range(len(recent)), recent, 1)[0] if len(recent) > 1 else 0
            scale = max(1, np.mean(np.abs(np.diff(recent))))
            if slope > scale * 0.5:
                trend = "累库"
                bias = "bear"
            elif slope < -scale * 0.5:
                trend = "去库"
                bias = "bull"
            else:
                trend = "库存持平"
                bias = "neutral"
            return {
                "available": True,
                "name": inv_name,
                "date": str(df[date_col].iloc[-1].date()),
                "current": round(cur, 2),
                "change_1d": round(cur - prev, 2),
                "change_1w": round(cur - week_ago, 2),
                "change_1m": round(cur - month_ago, 2),
                "pct_1w": round((cur - week_ago) / max(1, abs(week_ago)) * 100, 2),
                "pct_1m": round((cur - month_ago) / max(1, abs(month_ago)) * 100, 2),
                "percentile": round(pct, 1),  # 当前库存在历史中的分位
                "trend": trend,
                "bias": bias,
                "history": [
                    {"date": str(r[date_col].date()), "value": round(float(r[inv_col]), 2)}
                    for _, r in df.tail(60).iterrows()
                ],
                "summary": _inventory_summary(trend, pct, cur, prev),
            }
        except Exception as e:
            return {"available": False, "name": inv_name, "reason": f"获取失败: {str(e)[:60]}"}
    return _cached(f"inv:{symbol}", 1800, fetch)


def _inventory_summary(trend: str, pct: float, cur: float, prev: float) -> str:
    parts = [f"当前库存 {cur:.0f}, 较上期{('增加' if cur > prev else '减少')}{abs(cur-prev):.0f}。"]
    parts.append(f"近8期呈{trend}趋势, 库存处于历史 {pct:.0f}% 分位")
    if pct > 75:
        parts.append("(高位), 供应压力偏大, 对价格偏空。")
    elif pct < 25:
        parts.append("(低位), 供应偏紧, 对价格偏多。")
    else:
        parts.append("(中性区间)。")
    return " ".join(parts)


# ============ 价格趋势强度 ============
def calc_trend_metrics(bars: List[Dict]) -> Dict:
    """计算价格趋势强度: ADX, 均线排列, 多周期动能, 波动率"""
    if len(bars) < 30:
        return {"available": False}
    closes = np.array([b["close"] for b in bars], dtype=float)
    highs = np.array([b["high"] for b in bars], dtype=float)
    lows = np.array([b["low"] for b in bars], dtype=float)
    holds = np.array([b.get("volume", 0) or 0 for b in bars], dtype=float)  # 用volume近似

    # 均线系统
    ma5 = np.mean(closes[-5:])
    ma20 = np.mean(closes[-20:])
    ma60 = np.mean(closes[-60:]) if len(closes) >= 60 else np.mean(closes)
    if closes[-1] > ma5 > ma20 > ma60:
        ma_align = "多头排列"
        ma_score = 2
    elif closes[-1] < ma5 < ma20 < ma60:
        ma_align = "空头排列"
        ma_score = -2
    elif closes[-1] > ma20:
        ma_align = "偏多震荡"
        ma_score = 1
    elif closes[-1] < ma20:
        ma_align = "偏空震荡"
        ma_score = -1
    else:
        ma_align = "均线纠缠"
        ma_score = 0

    # ADX 趋势强度
    adx = _calc_adx(highs, lows, closes, 14)
    if adx is not None and len(adx) and not np.isnan(adx[-1]):
        trend_strength = adx[-1]
    else:
        trend_strength = 0
    if trend_strength > 40:
        strength_label = "趋势强劲"
    elif trend_strength > 25:
        strength_label = "趋势明确"
    elif trend_strength > 20:
        strength_label = "趋势初现"
    else:
        strength_label = "震荡无明显趋势"

    # 多周期动能
    r1 = (closes[-1] / closes[-6] - 1) * 100 if len(closes) > 5 else 0
    r2 = (closes[-1] / closes[-21] - 1) * 100 if len(closes) > 20 else 0
    r3 = (closes[-1] / closes[-61] - 1) * 100 if len(closes) > 60 else 0

    # 方向: 综合短中长期
    dir_score = (1 if r1 > 0 else -1) + (1 if r2 > 0 else -1) + (1 if r3 > 0 else -1)
    direction = "up" if dir_score > 0 else ("down" if dir_score < 0 else "sideways")

    # 波动率(ATR%)
    atr = _calc_atr(highs, lows, closes, 14)
    atr_pct = atr / closes[-1] * 100 if closes[-1] else 0
    ret = np.diff(closes) / closes[:-1]
    vol_annual = np.std(ret) * np.sqrt(252) * 100 if len(ret) > 20 else 0

    # 近20日高低点位置
    hi20 = np.max(highs[-20:])
    lo20 = np.min(lows[-20:])
    pos20 = (closes[-1] - lo20) / max(1e-9, hi20 - lo20) * 100

    return {
        "available": True,
        "last_price": round(float(closes[-1]), 2),
        "ma5": round(float(ma5), 2), "ma20": round(float(ma20), 2), "ma60": round(float(ma60), 2),
        "ma_align": ma_align, "ma_score": ma_score,
        "adx": round(float(trend_strength), 1), "strength_label": strength_label,
        "ret_1w": round(float(r1), 2), "ret_1m": round(float(r2), 2), "ret_3m": round(float(r3), 2),
        "direction": direction, "dir_score": dir_score,
        "atr": round(float(atr), 2), "atr_pct": round(float(atr_pct), 2),
        "vol_annual": round(float(vol_annual), 1),
        "pos_20d": round(float(pos20), 1),
        "high_20d": round(float(hi20), 2), "low_20d": round(float(lo20), 2),
    }


def _calc_adx(highs, lows, closes, period=14):
    n = len(closes)
    if n < period + 1:
        return None
    tr = np.zeros(n)
    pdm = np.zeros(n)
    mdm = np.zeros(n)
    for i in range(1, n):
        tr[i] = max(highs[i] - lows[i], abs(highs[i] - closes[i-1]), abs(lows[i] - closes[i-1]))
        up = highs[i] - highs[i-1]
        dn = lows[i-1] - lows[i]
        pdm[i] = up if (up > dn and up > 0) else 0
        mdm[i] = dn if (dn > up and dn > 0) else 0
    atr = np.zeros(n)
    adx = np.zeros(n)
    atr[period] = np.mean(tr[1:period+1])
    for i in range(period+1, n):
        atr[i] = (atr[i-1] * (period-1) + tr[i]) / period
    # 简化 DX 计算
    for i in range(period, n):
        if atr[i] == 0:
            continue
        pdi = 100 * np.mean(pdm[i-period+1:i+1]) / atr[i]
        mdi = 100 * np.mean(mdm[i-period+1:i+1]) / atr[i]
        dx = 100 * abs(pdi - mdi) / max(1e-9, pdi + mdi)
        adx[i] = dx
    # ADX 平滑
    out = np.full(n, np.nan)
    if n > 2 * period:
        out[2*period-1] = np.mean(adx[period:2*period])
        for i in range(2*period, n):
            out[i] = (out[i-1] * (period-1) + adx[i]) / period
    return out


def _calc_atr(highs, lows, closes, period=14):
    n = len(closes)
    if n < 2:
        return 0
    tr = []
    for i in range(1, n):
        tr.append(max(highs[i] - lows[i], abs(highs[i] - closes[i-1]), abs(lows[i] - closes[i-1])))
    return float(np.mean(tr[-period:])) if tr else 0


def _calc_rsi(closes, period=14):
    """RSI 相对强弱指标, 返回最新值"""
    if len(closes) < period + 1:
        return 50.0
    arr = np.asarray(closes, dtype=float)
    diff = np.diff(arr)
    gain = np.where(diff > 0, diff, 0.0)
    loss = np.where(diff < 0, -diff, 0.0)
    avg_gain = float(np.mean(gain[:period]))
    avg_loss = float(np.mean(loss[:period]))
    for i in range(period, len(diff)):
        avg_gain = (avg_gain * (period - 1) + gain[i]) / period
        avg_loss = (avg_loss * (period - 1) + loss[i]) / period
    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return float(100 - 100 / (1 + rs))


# ============ 历史价格区间 ============
def analyze_price_position(bars: List[Dict]) -> Dict:
    """当前价在近1年(或现有数据)历史价格区间中的位置与分位"""
    if len(bars) < 20:
        return {"available": False}
    closes = np.array([b["close"] for b in bars], dtype=float)
    highs = np.array([b["high"] for b in bars], dtype=float)
    lows = np.array([b["low"] for b in bars], dtype=float)
    last = float(closes[-1])
    hi = float(np.max(highs)), float(np.argmax(highs))
    lo = float(np.min(lows)), float(np.argmin(lows))
    hi_val, hi_idx = hi
    lo_val, lo_idx = lo
    span = hi_val - lo_val
    pos = (last - lo_val) / span * 100 if span > 0 else 50.0
    # 百分位: 历史收盘价中低于当前价的比例
    pct = float(np.sum(closes <= last)) / len(closes) * 100
    if pos >= 80:
        zone = "历史高位区"
    elif pos >= 60:
        zone = "偏上区间"
    elif pos >= 40:
        zone = "中位区间"
    elif pos >= 20:
        zone = "偏下区间"
    else:
        zone = "历史低位区"
    return {
        "available": True,
        "current": round(last, 2),
        "high": round(hi_val, 2), "low": round(lo_val, 2),
        "high_date": bars[int(hi_idx)].get("time", ""),
        "low_date": bars[int(lo_idx)].get("time", ""),
        "position_pct": round(pos, 1),   # 在最高-最低区间中的位置 0-100
        "percentile": round(pct, 1),     # 历史分位(低于现价的比例)
        "zone": zone,
        "bars_used": len(bars),
    }


# ============ 市场情绪: 超买超卖 ============
def analyze_sentiment(bars: List[Dict]) -> Dict:
    """用 RSI + 近期涨跌速度判断超买超卖情绪"""
    if len(bars) < 20:
        return {"available": False}
    closes = np.array([b["close"] for b in bars], dtype=float)
    rsi = _calc_rsi(closes, 14)
    rsi6 = _calc_rsi(closes, 6)
    ret5 = (closes[-1] / closes[-6] - 1) * 100 if len(closes) > 5 else 0
    if rsi >= 80:
        state, label = "overbought", "严重超买"
    elif rsi >= 70:
        state, label = "overbought", "超买"
    elif rsi <= 20:
        state, label = "oversold", "严重超卖"
    elif rsi <= 30:
        state, label = "oversold", "超卖"
    else:
        state, label = "neutral", "中性"
    return {
        "available": True,
        "rsi14": round(rsi, 1), "rsi6": round(rsi6, 1),
        "state": state, "label": label,
        "ret_5d": round(float(ret5), 2),
        "note": f"RSI14={rsi:.0f} {label}; 短线{'涨' if ret5 >= 0 else '跌'}{abs(ret5):.1f}%",
    }


# ============ 趋势延续性 ============
def analyze_continuity(bars: List[Dict]) -> Dict:
    """评估趋势能否延续: ADX强度 + 均线排列 + 量能配合 + 动能一致性"""
    if len(bars) < 60:
        return {"available": False}
    closes = np.array([b["close"] for b in bars], dtype=float)
    highs = np.array([b["high"] for b in bars], dtype=float)
    lows = np.array([b["low"] for b in bars], dtype=float)
    vols = np.array([b.get("volume", 0) or 0 for b in bars], dtype=float)
    adx = _calc_adx(highs, lows, closes, 14)
    adx_val = float(adx[-1]) if adx is not None and len(adx) and not np.isnan(adx[-1]) else 0
    ma5, ma20, ma60 = np.mean(closes[-5:]), np.mean(closes[-20:]), np.mean(closes[-60:])
    if closes[-1] > ma5 > ma20 > ma60:
        align, sign = "多头排列", 1
    elif closes[-1] < ma5 < ma20 < ma60:
        align, sign = "空头排列", -1
    else:
        align, sign = "均线纠缠", 0
    # 量能配合: 近5日均量 vs 近20日均量
    v5, v20 = np.mean(vols[-5:]), np.mean(vols[-20:])
    vol_ratio = v5 / v20 if v20 > 0 else 1
    vol_ok = (sign != 0 and vol_ratio > 1.05) or (sign == 0)
    # ADX 上升说明趋势增强
    adx_rising = bool(adx is not None and len(adx) > 5 and adx[-1] > adx[-6])
    # 综合延续性评分 0-100
    score = 0
    score += min(40, adx_val) * 0.8                      # ADX 贡献最高40
    score += 20 if sign != 0 else 0                       # 均线排列
    score += 15 if vol_ok and sign != 0 else 0            # 量能配合
    score += 15 if adx_rising and sign != 0 else 0        # ADX上升
    score += 10 if sign != 0 else 5                       # 基础分
    score = round(min(100, max(0, score)))
    if score >= 75:
        level, label = "high", "延续性强"
    elif score >= 55:
        level, label = "mid", "延续性中等"
    else:
        level, label = "low", "延续性弱/易反复"
    direction = "向上" if sign > 0 else ("向下" if sign < 0 else "无明确方向")
    return {
        "available": True,
        "score": score, "level": level, "label": label,
        "adx": round(adx_val, 1), "ma_align": align,
        "vol_ratio": round(float(vol_ratio), 2),
        "vol_confirm": bool(vol_ok and sign != 0),
        "adx_rising": adx_rising,
        "direction": direction,
        "note": f"{align}, ADX {adx_val:.0f}{'↑' if adx_rising else ''}, 量比 {vol_ratio:.2f} → {label}",
    }


# ============ 持仓分析 ============
def analyze_holdings(bars: List[Dict]) -> Dict:
    """从K线的持仓量字段分析持仓趋势"""
    if len(bars) < 20:
        return {"available": False}
    # 日线数据有 hold 字段, 分钟线也是
    holds = [b.get("hold", 0) or 0 for b in bars]
    holds = [h for h in holds if h > 0]
    if len(holds) < 20:
        return {"available": False, "reason": "无持仓量数据"}
    cur = holds[-1]
    prev = holds[-2]
    week = holds[-6] if len(holds) > 5 else holds[0]
    month = holds[-21] if len(holds) > 20 else holds[0]
    pct_1w = (cur - week) / max(1, week) * 100
    pct_1m = (cur - month) / max(1, month) * 100
    # 价仓配合
    closes = [b["close"] for b in bars[-len(holds):]]
    price_up = closes[-1] > closes[-6] if len(closes) > 5 else False
    hold_up = pct_1w > 0
    if price_up and hold_up:
        relation = "价涨仓增(多头增仓, 趋势延续概率大)"
    elif price_up and not hold_up:
        relation = "价涨仓减(空头减仓, 反弹或近尾声)"
    elif not price_up and hold_up:
        relation = "价跌仓增(空头增仓, 下跌趋势延续概率大)"
    else:
        relation = "价跌仓减(多头减仓, 下跌或近尾声)"
    return {
        "available": True,
        "current": int(cur),
        "change_1w_pct": round(pct_1w, 2),
        "change_1m_pct": round(pct_1m, 2),
        "relation": relation,
    }


# ============ 近期影响事件 (财经快讯) ============
def _variety_keywords(symbol: str, variety_name: str = "") -> List[str]:
    """构造品种关键词: 中文名/别名/代码前缀, 用于新闻匹配"""
    kws = set()
    name = (variety_name or "").strip()
    if name:
        kws.add(name)
        # 去掉"期货"字样
        base = name.replace("期货", "").strip()
        if base:
            kws.add(base)
    # 用 data.ALIASES 补全别名 (别名->标准名 与 标准名->别名 双向)
    aliases = getattr(data, "ALIASES", {}) or {}
    for k, v in aliases.items():
        if name and (k == name or v == name or k in name or v in name or name in k or name in v):
            kws.add(k); kws.add(v)
    # 代码前缀(如 FU) 仅作弱匹配, 长度>=2
    prefix = "".join(ch for ch in symbol.upper() if ch.isalpha())
    if len(prefix) >= 2:
        kws.add(prefix)
    # 产业链/板块扩展词: 让细分品种能匹配到板块级快讯
    SECTOR_KW = {
        # 黑色系
        "螺纹钢": ["钢材", "钢铁", "黑色系", "建筑钢材", "钢厂"], "铁矿石": ["铁矿", "钢铁", "黑色系", "钢厂"],
        "焦煤": ["煤炭", "焦炭", "黑色系"], "焦炭": ["煤炭", "焦煤", "黑色系", "钢厂"],
        "热卷": ["钢材", "热轧", "钢铁"], "不锈钢": ["钢铁", "镍"],
        # 有色
        "铜": ["有色金属", "伦铜", "铜价"], "铝": ["有色金属", "伦铝", "电解铝"],
        "锌": ["有色金属", "伦锌"], "镍": ["有色金属", "伦镍"], "锡": ["有色金属", "伦锡"],
        "铅": ["有色金属", "伦铅"], "黄金": ["贵金属", "金价", "黄金"], "白银": ["贵金属", "银价", "白银", "期银", "沪银"],
        "碳酸锂": ["锂价", "锂矿", "新能源"], "工业硅": ["硅料", "光伏"],
        # 能源化工
        "燃料油": ["原油", "油价", "燃油"], "原油": ["油价", "原油", "OPEC"],
        "沥青": ["原油", "油价"], "橡胶": ["轮胎", "汽车"], "甲醇": ["煤化工"],
        "PTA": ["原油", "聚酯", "纺织"], "PVC": ["地产", "建材"], "塑料": ["聚烯烃", "石化"],
        "棕榈油": ["油脂", "豆油"], "豆油": ["油脂", "棕榈油"], "豆粕": ["大豆", "养殖", "饲料"],
        "玉米": ["粮食", "饲料"], "白糖": ["食糖", "甘蔗"], "棉花": ["纺织", "棉纺"],
        "集运指数欧线期货": ["航运", "集运", "红海", "海运"],
    }
    for k, extra in SECTOR_KW.items():
        # 直接用中文名匹配, 或通过别名归一化后再匹配(解决"燃油"↔"燃料油"等别名不成对问题)
        matched = (k == name or k in name or name in k)
        if not matched:
            for a_kw in list(kws):
                if a_kw and (a_kw == k or a_kw in k or k in a_kw):
                    matched = True
                    break
        if matched:
            kws.add(k)       # 板块键本身(如"铜"/"白银")也是有效关键词
            kws.update(extra)
    # 特定品种: 上海期货简称映射, 保证"沪铜"能匹配"铜价"快讯
    for short, full in [("沪铜", "铜"), ("沪银", "白银"), ("沪金", "黄金"),
                        ("沪铝", "铝"), ("沪锌", "锌"), ("沪镍", "镍"),
                        ("螺纹钢", "钢材"), ("热卷", "热轧")]:
        if short in kws or short == name:
            kws.add(full)
    # 过滤: 保留长度>=2 的词, 以及有意义的单字品种词(铜/铝/锌/镍/银/金等)
    single_ok = {"铜", "铝", "锌", "镍", "锡", "铅", "油", "煤", "钢", "锂", "豆", "糖", "棉"}
    return [k for k in kws if len(k) >= 2 or (len(k) == 1 and k in single_ok)]


def _fetch_news_pool() -> List[Dict]:
    """拉取财经快讯池(财联社+东财), 缓存15分钟"""
    def fetch():
        pool = []
        if ak is None:
            return pool
        # 财联社电报: 标题/内容/发布日期/发布时间
        try:
            df = ak.stock_info_global_cls()
            for _, r in df.iterrows():
                title = str(r.get("标题", "") or "")
                content = str(r.get("内容", "") or "")
                d = str(r.get("发布日期", "") or "")
                t = str(r.get("发布时间", "") or "")
                pool.append({
                    "title": title or content[:30],
                    "content": content,
                    "time": (d + " " + t).strip(),
                    "source": "财联社",
                })
        except Exception as e:
            print("news cls error:", str(e)[:80])
        # 东财全球资讯: 标题/摘要/发布时间
        try:
            df = ak.stock_info_global_em()
            for _, r in df.iterrows():
                title = str(r.get("标题", "") or "")
                summary = str(r.get("摘要", "") or "")
                t = str(r.get("发布时间", "") or "")
                pool.append({
                    "title": title,
                    "content": summary,
                    "time": t,
                    "source": "东财资讯",
                })
        except Exception as e:
            print("news em error:", str(e)[:80])
        # 同花顺全球快讯
        try:
            df = ak.stock_info_global_ths()
            for _, r in df.iterrows():
                title = str(r.get("标题", "") or "")
                content = str(r.get("内容", "") or "")
                t = str(r.get("发布时间", "") or "")
                pool.append({"title": title or content[:30], "content": content, "time": t, "source": "同花顺"})
        except Exception as e:
            print("news ths error:", str(e)[:80])
        # SHMET 上海有色网快讯(覆盖有色金属/黑色产业链)
        try:
            df = ak.futures_news_shmet()
            for _, r in df.iterrows():
                content = str(r.get("内容", "") or "")
                t = str(r.get("发布时间", "") or "")
                pool.append({"title": content[:40], "content": content, "time": t, "source": "SHMET"})
        except Exception as e:
            print("news shmet error:", str(e)[:80])
        # 按时间倒序, 保证最新在前
        def _tk(e):
            t = str(e.get("time", "") or "")
            return t
        pool.sort(key=_tk, reverse=True)
        return pool
    return _cached("news_pool", 900, fetch)


def get_variety_events(symbol: str, variety_name: str = "", limit: int = 3) -> Dict:
    """筛选与该品种最相关的最近事件(带发布时间)"""
    kws = _variety_keywords(symbol, variety_name)
    if not kws:
        return {"available": False, "reason": "无匹配关键词"}
    pool = _fetch_news_pool()
    if not pool:
        return {"available": False, "reason": "快讯源暂不可用"}
    import datetime as _dt

    def _parse_time(t):
        """把快讯时间转成可比较的时间戳, 失败返回0(视为最旧)"""
        t = str(t or "").strip()
        if not t:
            return 0
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M:%S", "%m-%d %H:%M:%S"):
            try:
                return _dt.datetime.strptime(t[:19], fmt).timestamp()
            except Exception:
                pass
        try:
            return _dt.datetime.fromisoformat(t[:19]).timestamp()
        except Exception:
            return 0

    now = _dt.datetime.now().timestamp()
    matched = []
    for ev in pool:
        title = ev.get("title", "") or ""
        content = ev.get("content", "") or ""
        text = title + " " + content
        # 纯英文代码(如CU/AG/FU)用词边界匹配, 避免"TAG"误命中"AG", "CASH"误命中"CU"等
        def _kw_hit(k):
            if k.isascii() and k.isalpha():
                return bool(re.search(r"\b" + re.escape(k) + r"\b", text, re.IGNORECASE))
            return k in text
        hits = [k for k in kws if k and _kw_hit(k)]
        if not hits:
            continue
        # 相关度: 命中词长度之和 + 标题命中加权
        rel = sum(len(k) for k in hits)
        if any(k in title for k in hits):
            rel += 5
        ts = _parse_time(ev.get("time", ""))
        age_h = max(0, (now - ts) / 3600) if ts else 999
        # 时效分: 24小时内满分为主, 越旧越低; 相关度作次要权重
        recency = max(0, 1 - age_h / 72)
        score = recency * 10 + rel * 0.3
        matched.append({**ev, "relevance": rel, "matched": hits[:3], "ts": ts, "score": score})
    # 时效优先(近期在前), 相关度作次要
    matched.sort(key=lambda e: (-e["score"], -e["ts"]))
    events = []
    seen_titles = set()
    for ev in matched:
        if len(events) >= limit:
            break
        key = ev.get("title", "")[:24]
        if key in seen_titles:
            continue
        seen_titles.add(key)
        content = re.sub(r"^【[^】]*】", "", ev.get("content", "")).strip()
        events.append({
            "title": ev.get("title", ""),
            "summary": content[:160],
            "time": ev.get("time", ""),
            "source": ev.get("source", ""),
            "keywords": ev.get("matched", []),
            "relevance": ev.get("relevance", 0),
        })
    if not events:
        return {"available": False, "reason": "近期无相关快讯", "keywords": kws}
    return {"available": True, "events": events, "keywords": kws, "pool_size": len(pool)}


# ============ 单品种宏观分析 ============
def _relative_momentum(trend: Dict, variety_name: str = "") -> Dict:
    """标的动量 - 大盘动量(中证商品期货指数1周%). 衡量"相对强弱", 不是绝对涨跌。

    大盘动能取商品指数 ret_1w(商品市场系统性方向); 标的动量取该品种日线 ret_1w。
    差值>0 = 标的跑赢大盘(相对强), <0 = 跑输(相对弱)。同时给出股指方向作参考。
    """
    sym_mom = trend.get("ret_1w") if trend and trend.get("available") else None
    try:
        ci = get_commodity_index()
    except Exception:
        ci = {}
    mkt_mom = ci.get("ret_1w") if ci.get("available") else None
    sym_mom = round(float(sym_mom), 2) if sym_mom is not None else None
    mkt_mom = round(float(mkt_mom), 2) if mkt_mom is not None else None
    gap = (round(sym_mom - mkt_mom, 2)
           if sym_mom is not None and mkt_mom is not None else None)
    if gap is None:
        label, tone = "暂不可用", "flat"
        note = "标的或商品指数1周动能数据不足，相对强弱暂不可比。"
    elif gap >= 3:
        label, tone = "显著跑赢大盘", "up"
        note = f"标的1周{sym_mom:+.2f}% vs 商品指数{mkt_mom:+.2f}%，相对强 {gap:+.2f}个百分点：涨时更抗跌、更能领涨，回调后顺着标的自身强势找机会。"
    elif gap >= 0.8:
        label, tone = "略强于大盘", "up"
        note = f"标的1周{sym_mom:+.2f}% vs 商品指数{mkt_mom:+.2f}%，相对强 {gap:+.2f}个百分点：略跑赢，但优势有限，仍需看自身结构。"
    elif gap <= -3:
        label, tone = "显著跑输大盘", "down"
        note = f"标的1周{sym_mom:+.2f}% vs 商品指数{mkt_mom:+.2f}%，相对弱 {gap:+.2f}个百分点：即便大盘偏强也带不动，谨慎追多、留意补跌。"
    elif gap <= -0.8:
        label, tone = "略弱于大盘", "down"
        note = f"标的1周{sym_mom:+.2f}% vs 商品指数{mkt_mom:+.2f}%，相对弱 {gap:+.2f}个百分点：跟涨乏力/跌得更多，别把它当板块领头。"
    else:
        label, tone = "与大盘同步", "flat"
        note = f"标的1周{sym_mom:+.2f}% vs 商品指数{mkt_mom:+.2f}%，差值仅 {gap:+.2f}个百分点：基本跟随商品大势，无明显相对强弱。"
    return {
        "available": gap is not None,
        "symbol": variety_name or "标的",
        "symbol_mom": sym_mom, "market_mom": mkt_mom, "gap": gap,
        "market_name": ci.get("name", "中证商品期货指数"),
        "market_dir": ci.get("direction_cn", ""),
        "label": label, "tone": tone, "note": note,
    }


def analyze_macro(symbol: str, variety_name: str = "", period: str = "daily") -> Dict:
    """单品种宏观综合分析"""
    bars = data.get_bars(symbol, "daily", 120)  # 宏观用日线
    if not bars:
        return {"available": False, "reason": "无K线数据"}
    # 未传品种名时自动查找
    if not variety_name:
        for v in data.list_varieties():
            if v["symbol"].upper() == symbol.upper():
                variety_name = v["name"]
                break
    trend = calc_trend_metrics(bars)
    inventory = get_inventory(symbol, variety_name)
    holdings = analyze_holdings(bars)
    fundflow_data = fundflow.analyze_fundflow(bars)
    # 历史价格区间: 取更多日线(近1年约250根)
    long_bars = data.get_bars(symbol, "daily", 250) or bars
    price_pos = analyze_price_position(long_bars)
    sentiment = analyze_sentiment(bars)
    continuity = analyze_continuity(bars)
    events = get_variety_events(symbol, variety_name, 3)
    ext = external.analyze_external(symbol, variety_name)
    # 相对动量: 标的自身1周动能 - 大盘(中证商品指数)1周动能。
    # 正值=标的跑赢大盘(相对强势), 负值=跑输(相对弱势)。用于区分"绝对涨"与"相对强"。
    momentum_gap = _relative_momentum(trend, variety_name)
    # 综合宏观评分 (趋势 + 库存 + 持仓)
    score = 0.0
    reasons = []
    if trend.get("available"):
        score += trend["ma_score"] * 10
        score += (1 if trend["direction"] == "up" else -1 if trend["direction"] == "down" else 0) * trend["dir_score"] * 4
        score += min(20, trend["adx"] / 2) * (1 if trend["direction"] == "up" else -1 if trend["direction"] == "down" else 0)
        reasons.append(f"价格{trend['ma_align']}, ADX {trend['adx']} ({trend['strength_label']})")
    if inventory.get("available"):
        score += {"bull": 15, "bear": -15, "neutral": 0}.get(inventory["bias"], 0)
        reasons.append(f"{inventory['trend']}, 库存历史{inventory['percentile']}%分位")
    if holdings.get("available"):
        pct = holdings.get("change_1w_pct", 0)
        if abs(pct) > 5:
            score += (10 if pct > 0 else -10) if trend.get("direction") == "down" else (-10 if pct > 0 else 10)
        reasons.append(holdings["relation"])
    # 趋势延续性: 延续性强则强化方向判断, 弱则打折
    if continuity.get("available") and trend.get("available"):
        cdir = 1 if trend["direction"] == "up" else (-1 if trend["direction"] == "down" else 0)
        cont_bonus = {"high": 8, "mid": 3, "low": -4}.get(continuity["level"], 0)
        score += cont_bonus * cdir
        reasons.append(f"趋势{continuity['label']}({continuity['note']})")
    # 超买超卖: 极端情绪反向修正
    if sentiment.get("available"):
        if sentiment["state"] == "overbought":
            score -= 6
        elif sentiment["state"] == "oversold":
            score += 6
        reasons.append(f"情绪{sentiment['label']}(RSI {sentiment['rsi14']})")
    # 外盘联动: 外盘与内盘结构相反(尤其外盘转强/转弱)时修正评分, 不覆盖结构但提示跟随风险
    if ext.get("available") and trend.get("available"):
        ext_dir = "bull" if ext.get("turn") == "转强" else ("bear" if ext.get("turn") == "转弱" else ext.get("direction"))
        tdir = trend.get("direction")  # up / down / flat
        main = (ext.get("primary") or {})
        mname = main.get("name", "外盘")
        mchg = main.get("chg_1d")
        mchg_txt = f"{mchg:+.2f}%" if isinstance(mchg, (int, float)) else ""
        turn_txt = f"外盘{ext.get('turn')}" if ext.get("turn") else "外盘走弱" if ext_dir == "bear" else "外盘走强" if ext_dir == "bull" else "外盘震荡"
        if tdir == "down" and ext_dir == "bull":
            score += 12
            reasons.append(f"{turn_txt}({mname} 当日{mchg_txt})，与内盘空头结构相反，警惕被外盘带起反抽")
        elif tdir == "up" and ext_dir == "bear":
            score -= 12
            reasons.append(f"{turn_txt}({mname} 当日{mchg_txt})，与内盘多头结构相反，警惕外盘拖累回落")
        elif (tdir == "down" and ext_dir == "bear") or (tdir == "up" and ext_dir == "bull"):
            reasons.append(f"外盘同向({mname} {ext.get('direction_cn')})")
    score = round(max(-100, min(100, score)))
    bias = "偏多" if score > 25 else ("偏空" if score < -25 else "中性")
    return {
        "available": True,
        "symbol": symbol,
        "name": variety_name,
        "trend": trend,
        "inventory": inventory,
        "holdings": holdings,
        "fundflow": fundflow_data,
        "price_position": price_pos,
        "sentiment": sentiment,
        "continuity": continuity,
        "events": events,
        "external": ext,
        "momentum_gap": momentum_gap,
        "score": score,
        "bias": bias,
        "reasons": reasons,
    }


# ============ 全市场扫描筛选 ============
def _inertia_forecast(trend: Dict, clarity: float) -> float:
    """惯性预期下周涨跌幅(%): 短期动量为主, 趋势强度/方向一致性决定延续系数,
    用 ATR 约束幅度避免极端外推。正=预期涨, 负=预期跌。"""
    r1 = trend.get("ret_1w", 0) or 0
    r2 = trend.get("ret_1m", 0) or 0
    adx = trend.get("adx", 0) or 0
    dir_score = trend.get("dir_score", 0) or 0
    ma_score = trend.get("ma_score", 0) or 0
    atr_pct = trend.get("atr_pct", 0) or 0
    # 惯性延续系数: 趋势越强越可能延续(0.25~0.75)
    persistence = 0.25 + min(50, adx) / 50 * 0.35 + clarity / 100 * 0.15
    # 基准动量: 近1周为主, 近1月折算为周均做平滑
    base = r1 * 0.65 + (r2 / 4) * 0.35
    # 方向一致性(均线分±2 + 方向分±3 → -1~1); 动量与结构矛盾时衰减
    align = (ma_score + dir_score) / 5
    if base * align < 0:
        persistence *= 0.4
    forecast = base * persistence
    # ATR 约束: 单周预期不超过约2倍ATR%, 避免极端外推
    cap = max(0.5, atr_pct * 2)
    return round(float(max(-cap, min(cap, forecast))), 2)


def _normalize_activity(results: List[Dict]) -> None:
    """把成交额/持仓量/量比在全市场内归一化, 生成主力合约活跃度评分 0-100。
    各品种成交量跨数个数量级(螺纹百万手 vs 冷门几千手), 故先取对数再 min-max。
    活跃度以全市场相对分位为主, 但加一道「绝对成交额下限」——相对分位只说明
    比最冷品种稍好, 不能反映真实可交易性(粳米日成交千手级仍可能拿到中等分位),
    故对日成交额过低的品种直接按绝对量压制, 避免冷门合约混进榜单。"""
    import math
    if not results:
        return
    tv = [math.log10(max(1.0, r.get("_turnover", 0) or 0)) for r in results]
    hv = [math.log10(max(1.0, r.get("_avg_hold", 0) or 0)) for r in results]
    tmin, tmax = min(tv), max(tv)
    hmin, hmax = min(hv), max(hv)
    # 绝对成交额下限(量×价近似): 低于 2 亿视为流动性差, 8 亿以上不打折。
    # 粳米约 0.06 亿→基本归零; 螺纹/棕榈数十亿→不受影响。
    TURNOVER_FLOOR = 2e8
    TURNOVER_FULL = 8e8
    for i, r in enumerate(results):
        tn = (tv[i] - tmin) / (tmax - tmin) * 100 if tmax > tmin else 50.0
        hn = (hv[i] - hmin) / (hmax - hmin) * 100 if hmax > hmin else 50.0
        vr = r.get("_vol_ratio", 1) or 1
        mn = min(100.0, max(0.0, vr * 55))  # 量比1→55, ≥1.8→100
        act = round(0.55 * tn + 0.25 * hn + 0.20 * mn)
        # 绝对成交额折扣: 线性压到 [0,1], 直接乘在分位分上
        turnover = float(r.get("_turnover", 0) or 0)
        if turnover <= TURNOVER_FLOOR:
            abs_factor = 0.15
        elif turnover >= TURNOVER_FULL:
            abs_factor = 1.0
        else:
            abs_factor = 0.15 + 0.85 * (turnover - TURNOVER_FLOOR) / (TURNOVER_FULL - TURNOVER_FLOOR)
        act = round(act * abs_factor)
        r["activity"] = act
        r["activity_label"] = "高活跃" if act >= 68 else ("中活跃" if act >= 38 else "低活跃")
        r["activity_note"] = (
            f"主力20日均量 {int(r.get('_avg_vol', 0)):,} 手, 均持仓 {int(r.get('_avg_hold', 0)):,} 手, "
            f"5日/20日量比 {vr:.2f}, 日均成交额约 {turnover/1e8:.2f} 亿"
            + ("（成交额过低，活跃度已打折）" if abs_factor < 1.0 else "")
        )
        # 综合最优分: 六维加权(交易分与趋势确定性为主, 合计60%)
        #   交易分32% + 趋势确定性28% + 活跃度13% + 惯性幅度10% + 历史空间10% + 蓄势度7%
        # 幅度按6%封顶、空间按60%封顶归一化; 突破极值(负空间)按0计。
        # 交易分(冷门/震荡品种可能未算)与历史空间(震荡为None)缺失时, 按可用项权重重新归一化,
        # 避免把"没算"当成 0 分误伤——缺失项不拉低、也不额外加分。
        fn = min(100.0, abs(r.get("forecast_1w", 0) or 0) / 6.0 * 100)
        hs = r.get("hist_space")
        sn = (min(100.0, max(0.0, hs) / 60.0 * 100) if hs is not None else None)
        t = r.get("trade") or {}
        ts = t.get("score") if t else None
        parts = [
            (ts, 0.32),                                    # 交易分(日线入场评估)
            (float(r.get("clarity", 0) or 0), 0.28),        # 趋势确定性
            (act, 0.13),                                   # 活跃度
            (fn, 0.10),                                    # 惯性幅度
            (sn, 0.10),                                    # 历史空间
            (float(r.get("readiness_score", 0) or 0), 0.07),  # 蓄势度
        ]
        usable = [(v, w) for v, w in parts if v is not None]
        wsum = sum(w for _, w in usable)
        score = sum(v * w for v, w in usable) / wsum if wsum else 0.0
        # 空间天花板折扣: 剩余空间是收益上限, 快耗尽时再强的信号也没多少可走, 追进去盈亏比差。
        # 直接对综合分打折(非仅空间项), 让"强弩之末"的品种整体降档。
        #   <2% → 0.62, <5% → 0.72, <10% → 0.88, >=10% 不打折; 震荡(None)不 penalize。
        ceiling = 1.0
        if hs is not None:
            if hs < 2:
                ceiling = 0.62
            elif hs < 5:
                ceiling = 0.72
            elif hs < 10:
                ceiling = 0.88
        score *= ceiling
        r["best_score"] = round(score, 1)
        r["space_ceiling"] = round(ceiling, 2)  # 供前端标注"空间受限"
        for k in ("_turnover", "_avg_hold", "_avg_vol", "_vol_ratio"):
            r.pop(k, None)


def _build_insights(results: List[Dict], near_pct: float = 5.0, limit: int = 40) -> Dict:
    """品种洞察: 从扫描结果筛出「已突破历史极值」与「距极值 ≤near_pct%」的品种。
    上涨看距历史高点, 下跌看距历史低点。dev=|hist_space| 为偏离程度(相对现价 %), 越小越贴近极值。"""
    near, beyond = [], []
    for r in results:
        s = r.get("hist_space")
        if s is None:
            continue
        up = r["direction"] == "up"
        item = {
            "symbol": r["symbol"], "name": r["name"], "exchange": r.get("exchange", ""),
            "direction": r["direction"], "direction_cn": "上涨" if up else "下跌",
            "price": r["price"],
            "extreme": r.get("hist_high") if up else r.get("hist_low"),
            "extreme_cn": "历史高点" if up else "历史低点",
            "hist_high": r.get("hist_high"), "hist_low": r.get("hist_low"),
            "hist_pos": r.get("hist_pos"),
            "clarity": r.get("clarity"), "activity": r.get("activity"),
            "forecast_1w": r.get("forecast_1w"),
            "dev": round(abs(s), 2), "is_beyond": s < 0,
        }
        if s < 0:
            beyond.append(item)
        elif s <= near_pct:
            near.append(item)
    near.sort(key=lambda x: x["dev"])     # 越接近极值越靠前
    beyond.sort(key=lambda x: x["dev"])   # 刚突破的越靠前
    return {
        "near": near[:limit], "beyond": beyond[:limit],
        "near_count": len(near), "beyond_count": len(beyond),
        "near_pct": near_pct,
    }


def _build_watchlist(results: List[Dict], limit: int = 15) -> Dict:
    """临界观察清单: 蓄势度达标品种 + 双向触发价/失效价/量度目标 + 历史空间校验。
    过滤活跃度过低的冷门合约, 避免「长期不动」的僵尸品种占据观察位。"""
    items = []
    for r in results:
        rd = r.get("readiness") or {}
        if not rd.get("available") or rd.get("state") not in ("critical", "coiling"):
            continue
        if (r.get("activity") or 0) < 20:
            continue
        tu, td = rd.get("target_up"), rd.get("target_down")
        hh, hl = r.get("hist_high"), r.get("hist_low")
        space_up = bool(tu is not None and hh and tu <= hh * 1.02)
        space_down = bool(td is not None and hl and td >= hl * 0.98)
        if space_up and space_down:
            space_cn = "双向均有空间"
        elif space_up:
            space_cn = "上行有空间"
        elif space_down:
            space_cn = "下行有空间"
        else:
            space_cn = "目标受历史极值压制"
        items.append({
            "symbol": r["symbol"], "name": r["name"], "exchange": r.get("exchange", ""),
            "price": r["price"], "direction": r["direction"], "direction_cn": r["direction_cn"],
            "score": rd["score"], "state": rd["state"], "state_cn": rd["state_cn"],
            "sub": rd.get("sub", {}),
            "range_low": rd.get("range_low"), "range_high": rd.get("range_high"),
            "range_width_pct": rd.get("range_width_pct"),
            "poc": rd.get("poc"), "peak_shape": rd.get("peak_shape"),
            "peak_ratio": rd.get("peak_ratio"),
            "probe_count": rd.get("probe_count"), "probe_dir": rd.get("probe_dir"),
            "probe_recover": rd.get("probe_recover"),
            "compress_days": rd.get("compress_days"), "width_pctile": rd.get("width_pctile"),
            "vol_ratio": rd.get("vol_ratio"), "hold_chg": rd.get("hold_chg"),
            "trigger_up": rd.get("trigger_up"), "trigger_down": rd.get("trigger_down"),
            "stop_up": rd.get("stop_up"), "stop_down": rd.get("stop_down"),
            "target_up": tu, "target_down": td, "measured_pct": rd.get("measured_pct"),
            "space_up": space_up, "space_down": space_down, "space_cn": space_cn,
            "activity": r.get("activity"), "clarity": r.get("clarity"),
            "hist_space": r.get("hist_space"), "note": rd.get("note", ""),
        })
    items.sort(key=lambda x: x["score"], reverse=True)
    crit = [x for x in items if x["state"] == "critical"]
    return {
        "items": items[:limit], "total": len(items),
        "critical_count": len(crit), "critical": crit[:4], "activity_floor": 20,
    }


def _scan_one(v: Dict) -> Optional[Dict]:
    """扫描单个品种(供并发调用)"""
    try:
        # 拉取全历史(新浪接口本就返回全部, limit 仅本地截取); 主指标仍用近120根
        bars = data.get_bars(v["symbol"], "daily", 5000)
        if not bars or len(bars) < 60:
            return None
        recent = bars[-120:]
        trend = calc_trend_metrics(recent)
        if not trend.get("available"):
            return None
        # 蓄势度: 与趋势明确度正交, 挑「波动压缩待发」的品种(用全历史日线)
        rd = readiness.analyze_readiness(bars)
        # 资金流向: 持仓量变化×价格, 1/3/7日资金净额与多空方向(复用已拉取日线)
        ff = fundflow.analyze_fundflow(bars[-120:])
        adx = trend["adx"]
        # 趋势明确度评分
        adx_component = min(50, adx)
        align_component = trend["ma_score"] * 12
        dir_component = abs(trend["dir_score"]) * 6
        sign = 1 if trend["direction"] == "up" else (-1 if trend["direction"] == "down" else 0)
        vol_component = 10 if 1.5 <= trend["atr_pct"] <= 5 else 3
        clarity = max(0, min(100, round(adx_component + align_component * sign + dir_component + vol_component)))
        # 趋势延续性(ADX + 均线排列 + 量能配合)
        cont = analyze_continuity(recent)
        # 主力合约活跃度原始指标: 近20日均量/均持仓、成交额量级、5日/20日量比
        vols = [b.get("volume", 0) or 0 for b in bars[-20:]]
        holds = [b.get("hold", 0) or 0 for b in bars[-20:]]
        avg_vol = sum(vols) / len(vols) if vols else 0
        avg_hold = sum(holds) / len(holds) if holds else 0
        v5 = sum(vols[-5:]) / 5 if len(vols) >= 5 else avg_vol
        vol_ratio = v5 / avg_vol if avg_vol > 0 else 1
        turnover = avg_vol * trend["last_price"]  # 成交额量级近似(量×价)
        # 历史空间: 上涨趋势 = 距历史最高价的剩余上行空间; 下跌趋势 = 距历史最低价的剩余下行空间
        # 取近3年(750交易日): 主力连续合约早年拼接存在异常极值(如淀粉历史低点7元), 用全历史会失真
        hist_bars = bars[-750:] if len(bars) > 750 else bars
        valid = [b for b in hist_bars if (b.get("high", 0) or 0) > 0 and (b.get("low", 0) or 0) > 0]
        price = trend["last_price"]
        if valid:
            hist_high = max(b["high"] for b in valid)
            hist_low = min(b["low"] for b in valid)
        else:
            hist_high = hist_low = price
        hist_pos = (price - hist_low) / (hist_high - hist_low) * 100 if hist_high > hist_low else 50.0
        if trend["direction"] == "up" and price:
            hist_space = (hist_high - price) / price * 100
        elif trend["direction"] == "down" and price:
            hist_space = (price - hist_low) / price * 100
        else:
            hist_space = None  # 震荡无明显方向, 不参与空间排序
        # 交易分: 用日线做一次轻量入场评估(复用趋势分析同一套 entry 六维评分),
        # 方向取扫描判定方向(涨→做多/跌→做空)。只对有方向且成交额达标的品种算,
        # 避免冷门品种拖慢扫描; bars 已拉好, 不重复请求网络。
        trade = None
        if trend["direction"] != "sideways" and turnover >= 2e8:
            try:
                d240 = bars[-240:]
                s = smc.analyze(d240)
                c = chan.analyze(d240)
                sc, cc = s.get("score", 0), c.get("score", 0)
                combined = round((sc + cc) / 2)
                tdir = "long" if trend["direction"] == "up" else "short"
                req = {
                    "direction": tdir, "symbol": v["symbol"], "price": trend["last_price"],
                    "smc": s, "chan": c,
                    "combined": {"score": combined,
                                 "bias": "偏多" if combined > 20 else "偏空" if combined < -20 else "震荡"},
                    "bars": d240[-30:],
                }
                ev = entry.evaluate_entry(req)
                if ev.get("available"):
                    pl = ev.get("plan") or {}
                    trade = {
                        "score": ev.get("score", 0),
                        "verdict": ev.get("verdict"),
                        "verdict_cn": ev.get("verdict_cn"),
                        "direction": tdir,
                        "risk": ev.get("risk"),
                        "rr": pl.get("rr"),
                    }
            except Exception:
                trade = None
        return {
            "symbol": v["symbol"], "name": v["name"], "exchange": v["exchange"],
            "price": trend["last_price"], "direction": trend["direction"],
            "direction_cn": "上涨" if trend["direction"] == "up" else "下跌" if trend["direction"] == "down" else "震荡",
            "adx": adx, "strength": trend["strength_label"], "ma_align": trend["ma_align"],
            "ret_1w": trend["ret_1w"], "ret_1m": trend["ret_1m"],
            "atr_pct": trend["atr_pct"], "pos_20d": trend["pos_20d"], "clarity": clarity,
            "forecast_1w": _inertia_forecast(trend, clarity),
            "continuity": cont.get("score", 0),
            "continuity_label": cont.get("label", ""),
            "hist_high": round(hist_high, 2), "hist_low": round(hist_low, 2),
            "hist_pos": round(max(0.0, min(100.0, hist_pos)), 1),
            "hist_space": (round(hist_space, 1) if hist_space is not None else None),
            "readiness_score": rd.get("score", 0),
            "readiness_state": rd.get("state", "none"),
            "readiness_state_cn": rd.get("state_cn", "暂无蓄势"),
            "readiness": rd,
            "fundflow": ff,
            "trade": trade,
            "_avg_vol": avg_vol, "_avg_hold": avg_hold,
            "_turnover": turnover, "_vol_ratio": vol_ratio,
            "signal": "趋势做多" if trend["direction"] == "up" and clarity > 55 else
                     ("趋势做空" if trend["direction"] == "down" and clarity > 55 else "观望"),
        }
    except Exception:
        return None


def scan_market(min_adx: float = 0, limit: int = 30, force: bool = False) -> Dict:
    """
    扫描全部品种, 按趋势明确度排序, 筛出行情明确的品种。
    趋势明确度 = ADX强度 + 均线一致性 + 方向共振 + 波动率。
    并发拉取数据, 结果缓存10分钟。
    """
    def fetch():
        from concurrent.futures import ThreadPoolExecutor, as_completed
        varieties = data.list_varieties()
        # 去重: 数据源偶发返回重复条目(如同一主力合约 SN0 出现两次), 避免排行榜出现重复行
        _seen = set()
        _uniq = []
        for v in varieties:
            if v["symbol"] in _seen:
                continue
            _seen.add(v["symbol"])
            _uniq.append(v)
        varieties = _uniq
        results = []
        # 并发拉取(最多12线程), 大幅缩短扫描时间
        with ThreadPoolExecutor(max_workers=12) as executor:
            futures = {executor.submit(_scan_one, v): v for v in varieties}
            for f in as_completed(futures):
                r = f.result()
                if r and r["adx"] >= min_adx:
                    results.append(r)
        # 结果双保险去重(按 symbol)
        _seen2 = set()
        _uniq2 = []
        for r in results:
            if r["symbol"] in _seen2:
                continue
            _seen2.add(r["symbol"])
            _uniq2.append(r)
        results = _uniq2
        results.sort(key=lambda x: x["clarity"], reverse=True)
        # 活跃度需在全市场内做相对归一化, 故汇总后统一计算
        _normalize_activity(results)
        all_results = list(results)  # 全量结果, 供大盘广度复用
        watchlist = _build_watchlist(all_results)
        # 蓄势明细已在观察清单中, 排行榜只留分值与状态, 避免响应体过大
        for r in all_results:
            r.pop("readiness", None)
        trending = [r for r in results if r["clarity"] >= 55]
        return {
            "all_results": all_results,
            "breadth": _breadth_from_results(all_results),
            "total_scanned": len(results),
            "trending_count": len(trending),
            "bull_count": len([r for r in trending if r["direction"] == "up"]),
            "bear_count": len([r for r in trending if r["direction"] == "down"]),
            # 返回全量(前端自行筛选/排序, 保证按活跃度等指标排序时覆盖所有品种)
            "results": all_results,
            "insights": _build_insights(all_results),
            "watchlist": watchlist,
            "top_signals": [r for r in trending[:12]],
            "scan_time": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
    # 空扫描结果(品种列表为空等上游偶发失败)不缓存, 下次请求自动重试;
    # key 归一化: min_adx=0 时统一存 "scan:0" (原先 float 0.0 会变成 "scan:0.0", 导致广度读取总落空)
    _mk = int(min_adx) if float(min_adx).is_integer() else min_adx
    return _cached(f"scan:{_mk}", 600, fetch, accept=lambda v: bool(v and v.get("total_scanned")), force=force)


# ============ 大盘概览 ============
def _series_trend(values: List[float]) -> Dict:
    """根据净值序列判断趋势方向: 用MA5/MA20/MA60排列 + 近5/20日涨跌"""
    v = np.array([x for x in values if x is not None and not np.isnan(x)], dtype=float)
    if len(v) < 20:
        return {"direction": "unknown", "direction_cn": "数据不足", "ma_align": "—", "ret_1w": 0, "ret_1m": 0}
    ma5 = float(np.mean(v[-5:]))
    ma20 = float(np.mean(v[-20:]))
    ma60 = float(np.mean(v[-60:])) if len(v) >= 60 else float(np.mean(v))
    last = float(v[-1])
    if last > ma5 > ma20 > ma60:
        align, score = "多头排列", 2
    elif last < ma5 < ma20 < ma60:
        align, score = "空头排列", -2
    elif last > ma20:
        align, score = "偏多震荡", 1
    elif last < ma20:
        align, score = "偏空震荡", -1
    else:
        align, score = "均线纠缠", 0
    r1 = (last / v[-6] - 1) * 100 if len(v) > 5 else 0
    r2 = (last / v[-21] - 1) * 100 if len(v) > 20 else 0
    direction = "up" if score > 0 else ("down" if score < 0 else "sideways")
    return {
        "direction": direction,
        "direction_cn": "上涨趋势" if direction == "up" else ("下跌趋势" if direction == "down" else "震荡"),
        "ma_align": align,
        "ret_1w": round(r1, 2), "ret_1m": round(r2, 2),
    }


def get_commodity_index() -> Dict:
    """中证商品期货指数: 商品市场大盘"""
    def fetch():
        try:
            df = ak.futures_index_ccidx(symbol="中证商品期货指数")
            if df is None or df.empty:
                return {"available": False, "reason": "无数据"}
            df = df.sort_values("日期")
            closes = pd.to_numeric(df["收盘点位"], errors="coerce").tolist()
            dates = df["日期"].astype(str).tolist()
            last = float(closes[-1])
            prev = float(closes[-2]) if len(closes) > 1 else last
            chg = last - prev
            chg_pct = chg / prev * 100 if prev else 0
            tr = _series_trend(closes)
            return {
                "available": True,
                "name": "中证商品期货指数",
                "code": "CCI",
                "price": round(last, 2),
                "change": round(chg, 2),
                "change_pct": round(chg_pct, 2),
                "date": dates[-1],
                "direction": tr["direction"],
                "direction_cn": tr["direction_cn"],
                "ma_align": tr["ma_align"],
                "ret_1w": tr["ret_1w"], "ret_1m": tr["ret_1m"],
                # 官方提供的多周期涨跌幅(%)
                "ret_3m": float(df.iloc[-1].get("threeMonthChangePercentage", 0) or 0),
                "ret_ytd": float(df.iloc[-1].get("yearToDateChangePercentage", 0) or 0),
                "ret_1y": float(df.iloc[-1].get("oneYearAnnualizedReturnPercentage", 0) or 0),
                "sparkline": [round(float(x), 2) for x in closes[-40:]],
            }
        except Exception as e:
            return {"available": False, "reason": f"获取失败: {str(e)[:60]}"}
    return _cached("market:commodity_index", 1800, fetch)


def get_broad_commodity_index() -> Dict:
    """大宗商品价格指数(宏观商品)"""
    def fetch():
        try:
            df = ak.macro_china_commodity_price_index()
            if df is None or df.empty:
                return {"available": False, "reason": "无数据"}
            df = df.dropna(subset=["最新值"])
            last = float(df.iloc[-1]["最新值"])
            chg_pct = float(df.iloc[-1].get("涨跌幅", 0) or 0)
            tr = _series_trend(df["最新值"].tolist())
            return {
                "available": True,
                "name": "大宗商品价格指数",
                "price": round(last, 2),
                "change_pct": round(chg_pct, 2),
                "date": str(df.iloc[-1]["日期"]),
                "direction": tr["direction"],
                "direction_cn": tr["direction_cn"],
                "ma_align": tr["ma_align"],
                "ret_1w": tr["ret_1w"], "ret_1m": tr["ret_1m"],
                "ret_3m": float(df.iloc[-1].get("近3月涨跌幅", 0) or 0),
                "ret_6m": float(df.iloc[-1].get("近6月涨跌幅", 0) or 0),
                "ret_1y": float(df.iloc[-1].get("近1年涨跌幅", 0) or 0),
                "sparkline": [round(float(x), 2) for x in df["最新值"].tolist()[-40:]],
            }
        except Exception as e:
            return {"available": False, "reason": f"获取失败: {str(e)[:60]}"}
    return _cached("market:broad_index", 1800, fetch)


def get_stock_index_futures() -> List[Dict]:
    """股指期货大盘: 沪深300(IF)/上证50(IH)/中证500(IC)/中证1000(IM)"""
    def fetch():
        out = []
        for sym, name in [("IF0", "沪深300"), ("IH0", "上证50"), ("IC0", "中证500"), ("IM0", "中证1000")]:
            try:
                bars = data.get_bars(sym, "daily", 120)
                if not bars or len(bars) < 30:
                    continue
                tr = calc_trend_metrics(bars)
                if not tr.get("available"):
                    continue
                out.append({
                    "symbol": sym, "name": name,
                    "price": tr["last_price"],
                    "change_pct": tr["ret_1w"],
                    "direction": tr["direction"],
                    "direction_cn": "上涨" if tr["direction"] == "up" else ("下跌" if tr["direction"] == "down" else "震荡"),
                    "ma_align": tr["ma_align"],
                    "adx": tr["adx"], "strength": tr["strength_label"],
                    "ret_1w": tr["ret_1w"], "ret_1m": tr["ret_1m"], "ret_3m": tr["ret_3m"],
                })
            except Exception:
                continue
        return out
    return _cached("market:stock_index", 1800, fetch)


def _breadth_from_results(results: List[Dict]) -> Dict:
    """从扫描结果统计市场广度(复用扫描数据, 避免重复拉取)"""
    up = down = flat = 0
    strong_up = strong_down = 0
    for r in results:
        r1 = r.get("ret_1w", 0)
        if r1 > 0.5:
            up += 1
        elif r1 < -0.5:
            down += 1
        else:
            flat += 1
        if r["direction"] == "up" and r["clarity"] >= 55:
            strong_up += 1
        elif r["direction"] == "down" and r["clarity"] >= 55:
            strong_down += 1
    total = len(results)
    ratio = round(up / max(1, down) * 100)
    if up > down * 1.5:
        mood, mood_cn = "bull", "普涨偏强"
    elif down > up * 1.5:
        mood, mood_cn = "bear", "普跌偏弱"
    else:
        mood, mood_cn = "neutral", "涨跌互现"
    return {
        "available": total > 0,
        "total": total,
        "up": up, "down": down, "flat": flat,
        "up_ratio": round(up / max(1, total) * 100),
        "down_ratio": round(down / max(1, total) * 100),
        "up_down_ratio": ratio,
        "strong_up": strong_up, "strong_down": strong_down,
        "mood": mood, "mood_cn": mood_cn,
    }


def cached_breadth() -> Optional[Dict]:
    """只读已缓存的市场广度(扫描结果优先), 不触发新的全市场扫描。"""
    with _lock:
        for k in ("scan:0", "scan:0.0"):
            hit = _cache.get(k)
            if hit and isinstance(hit[1], dict):
                br = hit[1].get("breadth")
                if isinstance(br, dict) and br.get("available"):
                    return br
        hit = _cache.get("market:breadth")
        if hit and isinstance(hit[1], dict) and hit[1].get("available"):
            return hit[1]
    return None


def get_market_breadth(use_scan_cache: bool = True) -> Dict:
    """市场广度: 优先复用 scan_market 缓存的全品种数据, 避免重复拉取"""
    if use_scan_cache:
        scan = None
        with _lock:
            for k in ("scan:0", "scan:0.0"):
                hit = _cache.get(k)
                if hit and isinstance(hit[1], dict) and hit[1].get("all_results"):
                    scan = hit[1]
                    break
        if scan:
            # scan 结果被 min_adx 过滤过, 需用全部品种重算; 若缓存里有全量则用之
            return _breadth_from_results(scan["all_results"])
    def fetch():
        from concurrent.futures import ThreadPoolExecutor, as_completed
        varieties = data.list_varieties()
        results = []
        with ThreadPoolExecutor(max_workers=12) as executor:
            futures = [executor.submit(_scan_one, v) for v in varieties]
            for f in as_completed(futures):
                try:
                    r = f.result()
                except Exception:
                    continue
                if r:
                    results.append(r)
        return _breadth_from_results(results)
    return _cached("market:breadth", 600, fetch,
                   accept=lambda v: bool(v and v.get("available") and (v.get("total") or 0) > 0))


def _apply_overall(overview: Dict) -> Dict:
    """按商品指数方向 + 市场广度情绪 + 股指方向合成大盘综合判断。"""
    ci = overview.get("commodity_index") or {}
    br = overview.get("breadth") or {}
    score = 0
    if ci.get("available"):
        score += {"up": 2, "down": -2, "sideways": 0}.get(ci.get("direction"), 0)
    if br.get("available"):
        score += {"bull": 2, "bear": -2, "neutral": 0}.get(br.get("mood"), 0)
    si = overview.get("stock_indexes") or []
    if si:
        down_cnt = sum(1 for x in si if x.get("direction") == "down")
        up_cnt = sum(1 for x in si if x.get("direction") == "up")
        if down_cnt >= 3:
            score -= 1
        elif up_cnt >= 3:
            score += 1
    if score >= 2:
        overall, overall_cn = "bull", "大盘偏多"
    elif score <= -2:
        overall, overall_cn = "bear", "大盘偏空"
    else:
        overall, overall_cn = "neutral", "大盘震荡"
    overview["overall"] = overall
    overview["overall_cn"] = overall_cn
    return overview


def refresh_overview_breadth(overview: Dict) -> Dict:
    """广度/情绪每次按当前扫描缓存补齐: 概览可能在扫描前就被缓存, 不能把"暂无"锁死。"""
    if not isinstance(overview, dict):
        return overview
    br = cached_breadth()
    if br:
        overview["breadth"] = br
    overview.setdefault("breadth", {"available": False, "reason": "点击「开始扫描」后显示涨跌家数"})
    return _apply_overall(overview)


def get_market_overview(include_breadth: bool = True) -> Dict:
    """大盘概览总入口。市场广度优先复用扫描缓存, 未扫描过则不阻塞。"""
    overview = {
        "commodity_index": get_commodity_index(),
        "broad_index": get_broad_commodity_index(),
        "stock_indexes": get_stock_index_futures(),
        "update_time": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    if include_breadth:
        overview["breadth"] = cached_breadth() or {"available": False, "reason": "点击「开始扫描」后显示涨跌家数"}
    _apply_overall(overview)
    # 全球宏观变量(美元/美债/战争/油/金)位置与情景推演
    try:
        overview["macro_variables"] = get_macro_variables()
    except Exception as e:
        overview["macro_variables"] = {"available": False, "reason": str(e)[:60]}
    return overview


# ============ 全球宏观变量: 位置 + 情景推演 ============
# 数据源: 新浪财经实时(美元指数DINIW/黄金hf_GC/原油hf_CL/美股gb_$inx) + AKShare(美债)
#         + 财联社快讯(战争热度代理)。联动矩阵基于宏观经济学常识, 用于情景推演。

# 固定历史参考区间(用于位置条), 结合实时当日高低动态调整
_MACRO_VARS = [
    {"key": "dxy",     "name": "美元指数",     "unit": "",  "ref_low": 90,   "ref_high": 115},
    {"key": "ust10",   "name": "美债10年",     "unit": "%", "ref_low": 2.0,  "ref_high": 6.0},
    {"key": "war",     "name": "地缘冲突热度", "unit": "",  "ref_low": 0,    "ref_high": 100},
    {"key": "oil",     "name": "原油价格",     "unit": "$", "ref_low": 40,   "ref_high": 130},
    {"key": "gold",    "name": "黄金价格",     "unit": "$", "ref_low": 1800, "ref_high": 5600},
    {"key": "usstock", "name": "美股标普500",  "unit": "",  "ref_low": 3500, "ref_high": 8000},
]

# 驱动变量 -> 受影响变量: 系数(受影响方分位变化 / 驱动方分位变化)
_LINKAGE = {
    "dxy":     {"gold": -0.7, "oil": -0.55, "ust10": 0.35, "war": -0.25, "usstock": -0.3},
    "ust10":   {"gold": -0.45, "oil": -0.2, "dxy": 0.4, "war": -0.1, "usstock": -0.5},
    "war":     {"oil": 0.75, "gold": 0.65, "dxy": 0.3, "ust10": -0.15, "usstock": -0.4},
    "oil":     {"gold": 0.35, "dxy": 0.2, "ust10": 0.45, "war": 0.3, "usstock": -0.2},
    "gold":    {"dxy": -0.25, "war": 0.3, "oil": 0.2, "ust10": -0.15, "usstock": -0.3},
    "usstock": {"dxy": 0.2, "ust10": 0.2, "war": -0.1, "oil": 0.25, "gold": -0.3},
}

_OUTLOOK_RULES = {
    "dxy":     {0.8: "处于高位, 大概率震荡回落(若美联储转松则下行加速)", 0.2: "处于低位, 大概率震荡企稳或反弹", 0.5: "中位区间, 大概率维持区间震荡"},
    "ust10":   {0.8: "收益率高位, 大概率回落(降息预期升温)", 0.2: "收益率低位, 大概率上行修复", 0.5: "中位区间, 大概率窄幅波动"},
    "war":     {0.8: "冲突热度高企, 大概率降温回落", 0.2: "热度低迷, 突发地缘事件可能快速升温", 0.5: "热度中性, 关注突发事件驱动"},
    "oil":     {0.8: "油价高位, 大概率回落(需求担忧/增产)", 0.2: "油价低位, 大概率反弹(减产/需求修复)", 0.5: "中位区间, 大概率区间震荡"},
    "gold":    {0.8: "金价高位, 大概率高位震荡, 追多需谨慎", 0.2: "金价低位, 大概率企稳反弹", 0.5: "中位区间, 大概率维持震荡"},
    "usstock": {0.8: "美股高位, 估值偏高, 大概率高位震荡, 追高需谨慎", 0.2: "美股低位, 大概率企稳反弹(风险偏好修复)", 0.5: "中位区间, 大概率维持区间震荡"},
}

# 新浪外盘实时: DINIW=美元指数, hf_GC=纽约黄金, hf_CL=纽约原油, gb_$inx=标普500
_SINA_FIELDS = {
    "dxy":     ("DINIW", 1, 3, 6, 7),        # (symbol, 现价, 今开, 最高, 最低) DINIW: [1]现价 [3]今开 [5]最高 [6]最低 [7]昨收
    "gold":    ("hf_GC", 0, 2, 4, 5),        # hf: [0]现价 [2]买 [3]卖 [4]最高 [5]最低 [7]昨收 [8]今开
    "oil":     ("hf_CL", 0, 2, 4, 5),
    "usstock": ("gb_$inx", 1, 5, 6, 7),      # gb: [0]名称 [1]现价 [2]涨跌幅% [4]涨跌额 [5]今开 [6]最高 [7]最低 [8]52周高 [9]52周低
}


def _fetch_sina_quote(sym: str) -> Dict:
    """新浪实时报价, 偶发空返回时重试(避免单次抖动被30分钟缓存锁定)"""
    import requests as _req
    last_err = None
    for _ in range(3):
        try:
            r = _req.get(f"https://hq.sinajs.cn/list={sym}", headers={"Referer": "https://finance.sina.com.cn"}, timeout=8)
            r.encoding = "gbk"
            txt = r.text.strip()
            if '="' in txt:
                val = txt.split('"')[1]
                parts = val.split(",")
                if len(parts) > 2 and any(p.strip() for p in parts[:3]):
                    return {"parts": parts, "raw": val}
            last_err = ValueError("无数据")
        except Exception as e:
            last_err = e
        time.sleep(0.4)
    raise last_err or ValueError("无数据")


# ---- 近10年历史最高/最低区间(位置条基准), 缓存24小时 ----
_HIST_YEARS = 10

def _hist_range_all() -> Dict[str, Dict]:
    """拉取各变量近10年历史最高/最低价。失败品种回退到固定参考区间。"""
    import datetime as _dt
    import requests as _req
    out: Dict[str, Dict] = {}
    cutoff = str((_dt.datetime.now() - _dt.timedelta(days=365 * _HIST_YEARS)).date())
    hdr = {"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn"}

    def finish(lo, hi):
        lo, hi = float(lo), float(hi)
        if lo <= 0 or hi <= lo:
            raise ValueError("区间无效")
        # 上下各留 3% 余量, 避免顶格
        span = hi - lo
        return {"low": round(lo - span * 0.03, 2), "high": round(hi + span * 0.03, 2),
                "raw_low": round(lo, 2), "raw_high": round(hi, 2), "basis": "近10年历史"}

    # 美元指数: 新浪外汇日K (date,open,close,low,high,|...)
    try:
        u = "https://vip.stock.finance.sina.com.cn/forex/api/jsonp.php/var%20_t=/NewForexService.getDayKLine?symbol=DINIW"
        txt = _req.get(u, headers=hdr, timeout=15).text.split('=("')[1].split('")')[0]
        lows, highs = [], []
        for x in txt.split('|'):
            p = x.split(',')
            if len(p) >= 5 and p[0] >= cutoff:
                try:
                    lows.append(float(p[3])); highs.append(float(p[4]))
                except Exception:
                    pass
        if lows:
            out["dxy"] = finish(min(lows), max(highs))
    except Exception:
        pass

    # 黄金 / 原油: AKShare 外盘期货历史
    for key, sym in [("gold", "GC"), ("oil", "CL")]:
        try:
            df = ak.futures_foreign_hist(symbol=sym)
            lows, highs = [], []
            for _, row in df.iterrows():
                d = str(row["date"])[:10]
                if d >= cutoff:
                    lows.append(float(row["low"])); highs.append(float(row["high"]))
            if lows:
                out[key] = finish(min(lows), max(highs))
        except Exception:
            pass

    # 美股标普500: 新浪 .INX 历史
    try:
        df = ak.index_us_stock_sina(symbol=".INX")
        lows, highs = [], []
        for _, row in df.iterrows():
            d = str(row["date"])[:10]
            if d >= cutoff:
                lows.append(float(row["low"])); highs.append(float(row["high"]))
        if lows:
            out["usstock"] = finish(min(lows), max(highs))
    except Exception:
        pass

    # 美债10年: AKShare (收益率本身就是 %, 无余量)
    try:
        if ak is not None:
            df = ak.bond_zh_us_rate()
            col = "美国国债收益率10年"
            s = df[["日期", col]].dropna()
            vals = [float(row[col]) for _, row in s.iterrows() if str(row["日期"])[:10] >= cutoff]
            if vals:
                lo, hi = min(vals), max(vals)
                span = hi - lo
                out["ust10"] = {"low": round(lo - span * 0.03, 2), "high": round(hi + span * 0.03, 2),
                                "raw_low": round(lo, 2), "raw_high": round(hi, 2), "basis": "近10年历史"}
    except Exception:
        pass
    return out


def _get_hist_range(key: str) -> Dict:
    """取单个变量历史区间, 带24小时缓存; 失败回退固定区间"""
    allv = _cached("macro:hist_range", 86400, _hist_range_all)
    if key in allv:
        return allv[key]
    mv = next((x for x in _MACRO_VARS if x["key"] == key), None)
    return {"low": mv["ref_low"], "high": mv["ref_high"],
            "raw_low": mv["ref_low"], "raw_high": mv["ref_high"], "basis": "固定参考"} if mv else {}


def _war_heat() -> Dict:
    pool = _fetch_news_pool()
    if not pool:
        return {"available": False, "reason": "快讯源暂不可用"}
    kws = ["战争","冲突","军事","导弹","空袭","制裁","地缘","军演","开火","轰炸","袭击","伊朗","以色列","俄乌","台海","南海"]
    hit, samples = 0, []
    for ev in pool:
        text = ev.get("title","") + " " + ev.get("content","")
        if any(k in text for k in kws):
            hit += 1
            if len(samples) < 3:
                samples.append(ev.get("title","")[:40])
    ratio = hit / max(1, len(pool))
    heat = min(100, round(ratio * 400))
    return {"available": True, "value": heat, "hit": hit, "pool": len(pool), "sample": samples}


def _legacy_snapshot() -> Dict:
    """上一次成功快照(缓存兜底)"""
    v = _cache.get("macro:last_snapshot")
    return v[1] if v else {}


def get_macro_variables() -> Dict:
    """全球宏观变量位置 + 情景推演(缓存30分钟, 多源+快照兜底)"""
    def fetch():
        out = {"vars": {}, "linkage": _LINKAGE, "update_time": time.strftime("%Y-%m-%d %H:%M:%S")}
        last = _legacy_snapshot()
        # 新浪实时: 美元/黄金/原油/美股标普500
        for key, (sym, iCur, iOpen, iHigh, iLow) in _SINA_FIELDS.items():
            mv = next(x for x in _MACRO_VARS if x["key"] == key)
            try:
                q = _fetch_sina_quote(sym)
                parts = q["parts"]
                cur = float(parts[iCur])
                if cur <= 0: raise ValueError("无效报价")
                hi = float(parts[iHigh]) if len(parts) > iHigh and parts[iHigh] else cur
                lo = float(parts[iLow]) if len(parts) > iLow and parts[iLow] else cur
                hr = _get_hist_range(key)  # 近10年历史高低为位置条基准
                ref_lo, ref_hi = hr["low"], hr["high"]
                pos = (cur - ref_lo) / (ref_hi - ref_lo) * 100
                pos = max(0, min(100, pos))
                op = float(parts[iOpen]) if len(parts) > iOpen and parts[iOpen] else cur
                mom = (cur / op - 1) * 100 if op else 0
                if pos >= 70:
                    outlook, bias = _OUTLOOK_RULES[key][0.8], "偏空"
                elif pos <= 30:
                    outlook, bias = _OUTLOOK_RULES[key][0.2], "偏多"
                else:
                    outlook, bias = _OUTLOOK_RULES[key][0.5], "震荡"
                out["vars"][key] = {
                    "available": True, "key": key, "name": mv["name"], "unit": mv["unit"],
                    "value": round(cur, 2), "low": ref_lo, "high": ref_hi,
                    "raw_low": hr.get("raw_low"), "raw_high": hr.get("raw_high"),
                    "range_basis": hr.get("basis", "固定参考"),
                    "day_low": round(lo, 2), "day_high": round(hi, 2),
                    "position": round(pos, 1), "mom_1m": round(mom, 2), "mom_3m": 0,
                    "bias": bias, "outlook": outlook, "source": "新浪财经",
                }
            except Exception as e:
                if key in last and last[key].get("available"):
                    out["vars"][key] = {**last[key], "stale": True}
                else:
                    out["vars"][key] = {"available": False, "name": mv["name"], "reason": str(e)[:60]}
        # 美债10年: AKShare(有历史)
        try:
            if ak is None: raise ValueError("AKShare不可用")
            df = ak.bond_zh_us_rate()
            col = "美国国债收益率10年"
            series = [float(x) for x in df[col].dropna().tolist()]
            cur = series[-1]
            hr = _get_hist_range("ust10")  # 近10年历史区间
            disp_lo, disp_hi = hr["low"], hr["high"]
            pos = (cur - disp_lo) / max(0.01, disp_hi - disp_lo) * 100
            pos = max(0, min(100, pos))
            mom = (cur / series[-22] - 1) * 100 if len(series) > 22 else 0
            mom3 = (cur / series[-66] - 1) * 100 if len(series) > 66 else 0
            if pos >= 70:
                outlook, bias = _OUTLOOK_RULES["ust10"][0.8], "偏空"
            elif pos <= 30:
                outlook, bias = _OUTLOOK_RULES["ust10"][0.2], "偏多"
            else:
                outlook, bias = _OUTLOOK_RULES["ust10"][0.5], "震荡"
            out["vars"]["ust10"] = {
                "available": True, "key": "ust10", "name": "美债10年", "unit": "%",
                "value": round(cur, 2), "low": disp_lo, "high": disp_hi,
                "raw_low": hr.get("raw_low"), "raw_high": hr.get("raw_high"),
                "range_basis": hr.get("basis", "固定参考"),
                "position": round(pos, 1), "mom_1m": round(mom, 2), "mom_3m": round(mom3, 2),
                "bias": bias, "outlook": outlook, "source": "AKShare",
            }
        except Exception as e:
            if "ust10" in last and last["ust10"].get("available"):
                out["vars"]["ust10"] = {**last["ust10"], "stale": True}
            else:
                out["vars"]["ust10"] = {"available": False, "name": "美债10年", "reason": str(e)[:60]}
        # 战争热度
        wh = _war_heat()
        if wh.get("available"):
            heat = wh["value"]
            if heat >= 60:
                outlook, bias = "冲突热度较高, 大概率降温; 若升级则避险资产受益", "偏空"
            elif heat <= 20:
                outlook, bias = "热度较低, 突发事件可能快速升温, 利好黄金原油", "偏多"
            else:
                outlook, bias = "热度中性, 关注地缘突发事件", "震荡"
            out["vars"]["war"] = {
                "available": True, "key": "war", "name": "地缘冲突热度", "unit": "",
                "value": heat, "low": 0, "high": 100, "position": heat,
                "range_basis": "热度指数0-100",
                "mom_1m": 0, "mom_3m": 0, "bias": bias, "outlook": outlook,
                "source": "财联社快讯", "hit": wh["hit"], "pool": wh["pool"], "sample": wh["sample"],
            }
        else:
            if "war" in last and last["war"].get("available"):
                out["vars"]["war"] = {**last["war"], "stale": True}
            else:
                out["vars"]["war"] = {"available": False, "name": "地缘冲突热度", "reason": wh.get("reason", "无数据")}
        # 保存快照
        _cache["macro:last_snapshot"] = (time.time(), out["vars"])
        return out
    return _cached("macro:variables", 1800, fetch)


def get_index_chart(key: str, limit: int = 180) -> Dict:
    """大盘概览指数详情K线: 供点击卡片弹窗查看。
    key: cci(中证商品期货指数) / broad(大宗商品价格指数) / IF0,IH0,IC0,IM0(股指期货)
    有 OHLC 的返回 candles=[{time,open,high,low,close}]; 仅收盘序列返回 line=[{time,value}]。
    """
    def fetch():
        # 股指期货: 真实日K OHLC
        if key in ("IF0", "IH0", "IC0", "IM0"):
            names = {"IF0": "沪深300股指期货", "IH0": "上证50股指期货",
                     "IC0": "中证500股指期货", "IM0": "中证1000股指期货"}
            bars = data.get_bars(key, "daily", limit)
            if not bars:
                return {"available": False, "reason": "无K线数据", "key": key}
            candles = []
            for b in bars:
                t = str(b.get("time", ""))[:10]
                o, h, l, c = b.get("open"), b.get("high"), b.get("low"), b.get("close")
                if not all(isinstance(x, (int, float)) for x in (o, h, l, c)):
                    continue
                candles.append({"time": t, "open": float(o), "high": float(h),
                                "low": float(l), "close": float(c)})
            return {"available": True, "key": key, "name": names.get(key, key),
                    "kind": "candle", "candles": candles}
        # 中证商品期货指数: 有开高低收
        if key == "cci":
            try:
                df = ak.futures_index_ccidx(symbol="中证商品期货指数")
                if df is None or df.empty:
                    return {"available": False, "reason": "无数据", "key": key}
                df = df.sort_values("日期")
                candles = []
                for _, row in df.iterrows():
                    t = str(row["日期"])[:10]
                    try:
                        o = float(row["openingPrice"]); h = float(row["highPrice"])
                        l = float(row["lowPrice"]); c = float(row["收盘点位"])
                    except (ValueError, TypeError):
                        continue
                    if not all(np.isfinite(x) for x in (o, h, l, c)) or c <= 0:
                        continue
                    candles.append({"time": t, "open": o, "high": h, "low": l, "close": c})
                if not candles:
                    return {"available": False, "reason": "无有效K线", "key": key}
                return {"available": True, "key": key, "name": "中证商品期货指数",
                        "kind": "candle", "candles": candles[-limit:]}
            except Exception as e:
                return {"available": False, "reason": f"获取失败: {str(e)[:60]}", "key": key}
        # 大宗商品价格指数: 仅收盘序列(宏观月度/日度值)
        if key == "broad":
            try:
                df = ak.macro_china_commodity_price_index()
                if df is None or df.empty:
                    return {"available": False, "reason": "无数据", "key": key}
                df = df.dropna(subset=["最新值"]).copy()
                line = []
                for _, row in df.iterrows():
                    t = str(row["日期"])[:10]
                    try:
                        v = float(row["最新值"])
                    except (ValueError, TypeError):
                        continue
                    if np.isfinite(v):
                        line.append({"time": t, "value": v})
                if not line:
                    return {"available": False, "reason": "无有效数据", "key": key}
                return {"available": True, "key": key, "name": "大宗商品价格指数",
                        "kind": "line", "line": line[-limit:]}
            except Exception as e:
                return {"available": False, "reason": f"获取失败: {str(e)[:60]}", "key": key}
        return {"available": False, "reason": "未知指数", "key": key}
    return _cached("index:chart:" + key, 1800, fetch)
