# -*- coding: utf-8 -*-
"""
行情数据层: 基于 AKShare 获取国内期货品种、合约与 K 线数据。
带内存缓存, 避免对上游接口的重复请求。
"""
from __future__ import annotations
import math
import time
import json
import os
import threading
from typing import Dict, List, Optional
import pandas as pd

try:
    import akshare as ak
except ImportError:
    ak = None

# 主力连续代码 -> 新浪品种中文名 (用于实时合约接口)
_REALTIME_MAP_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "realtime_name_map.json")
try:
    with open(_REALTIME_MAP_PATH, "r", encoding="utf-8") as _f:
        REALTIME_NAME = json.load(_f)
except Exception:
    REALTIME_NAME = {}

# 品种别名: 支持用户常用简称搜索 (如"燃油" -> "燃料油")
ALIASES = {
    "燃油": "燃料油", "燃料油": "燃油", "原油": "上海原油", "上海原油": "原油",
    "低硫燃油": "低硫燃料油", "棕榈": "棕榈油", "PP": "聚丙烯", "聚丙烯": "PP",
    "塑料": "塑料", "LLDPE": "塑料", "玉米淀粉": "淀粉", "郑醇": "甲醇", "甲醇": "郑醇",
    "苹果": "苹果", "沪铝": "铝", "铝": "沪铝", "沪铜": "铜", "铜": "沪铜",
    "沪锌": "锌", "沪铅": "铅", "沪锡": "锡", "沪镍": "镍", "橡胶": "天然橡胶",
    "天然橡胶": "橡胶", "20号胶": "20号胶", "二甲苯": "对二甲苯", "对二甲苯": "二甲苯",
    "瓶片": "瓶片", "欧线": "集运指数欧线期货", "集运": "集运指数欧线期货",
    "股指": "沪深300指数期货", "国债": "5年期国债期货",
}

# ---------------- 缓存 ----------------
# key -> (写入时间, 有效期秒, 值)
_cache: Dict[str, tuple] = {}
_lock = threading.Lock()

def _cached(key: str, ttl: int, fn, retries: int = 0):
    now = time.time()
    with _lock:
        hit = _cache.get(key)
        if hit and hit[2] is not None and now - hit[0] < hit[1]:
            return hit[2]
    value = fn()
    tries = 0
    while (value is None or value == [] or value == {}) and tries < retries:
        tries += 1
        time.sleep(0.35)
        value = fn()
    with _lock:
        if value is not None and value != [] and value != {}:
            _cache[key] = (time.time(), ttl, value)
            return value
        # 失败/空结果不覆盖已有旧值; 无旧值时只做 15 秒短缓存, 避免把空列表锁死一整个 TTL
        old = _cache.get(key)
        if old and old[2] not in (None, [], {}):
            _cache[key] = (time.time(), min(30, ttl), old[2])
            return old[2]
        _cache[key] = (time.time(), min(15, ttl), value if value is not None else [])
        return value if value is not None else []


# ---------------- 品种列表 ----------------
def list_varieties() -> List[Dict]:
    """返回主力连续品种列表: [{symbol, name, exchange}]"""
    def fetch():
        if ak is None:
            return []
        try:
            df = ak.futures_display_main_sina()
            out = []
            for _, r in df.iterrows():
                name = str(r["name"]).replace("连续", "")
                # 收集别名用于搜索
                names = {name}
                base = name.replace("期货", "")
                names.add(base)
                for k, v in ALIASES.items():
                    if k == name or v == name:
                        names.add(k)
                        names.add(v)
                out.append({
                    "symbol": str(r["symbol"]),
                    "name": name,
                    "exchange": str(r["exchange"]).upper(),
                    "continuous": str(r["symbol"]),  # 如 RB0
                    "search": "|".join(names),  # 供前端搜索匹配
                })
            return out
        except Exception as e:
            print("list_varieties error:", e)
            return []
    return _cached("varieties", 3600, fetch, retries=2)


# ---------------- 具体月份合约 ----------------
def _contracts_from_realtime(s: str) -> List[Dict]:
    """首选: 新浪实时行情接口, 一次拿到该品种当前所有可交易合约(覆盖全部交易所)"""
    name = REALTIME_NAME.get(s)
    if not name or ak is None:
        return []
    try:
        df = ak.futures_zh_realtime(symbol=name)
        if df is None or df.empty:
            return []
        out = []
        for _, r in df.iterrows():
            code = str(r["symbol"]).upper()
            cname = str(r.get("name", code))
            out.append({
                "symbol": code,
                "name": cname,
                "price": float(r["trade"]) if r.get("trade") else 0,
                "volume": int(r["volume"]) if r.get("volume") else 0,
                "is_continuous": code.endswith("0"),
            })
        return out
    except Exception as e:
        print("realtime contracts", s, name, "error:", str(e)[:100])
        return []


def _contracts_from_exchange(s: str, prefix: str) -> List[Dict]:
    """备用: 各交易所合约信息接口"""
    ex_map = {"SHFE": "shfe", "INE": "ine", "DCE": "dce",
              "CZCE": "czce", "CFFEX": "cffex", "GFEX": "gfex"}
    exchange = ""
    for v in list_varieties():
        if v["symbol"].upper() == s:
            exchange = ex_map.get(v["exchange"], "")
            break
    date = time.strftime("%Y%m%d")
    out = []
    try:
        if exchange == "shfe":
            df = ak.futures_contract_info_shfe(date=date)
            col = "合约代码"
        elif exchange == "ine":
            df = ak.futures_contract_info_ine(date=date)
            col = "合约代码"
        elif exchange == "dce":
            df = ak.futures_contract_info_dce()
            col = df.columns[0]
        elif exchange == "czce":
            df = ak.futures_contract_info_czce(date=date)
            col = df.columns[0]
        elif exchange == "cffex":
            df = ak.futures_contract_info_cffex(date=date)
            col = df.columns[0]
        elif exchange == "gfex":
            df = ak.futures_contract_info_gfex()
            col = "合约代码" if "合约代码" in df.columns else df.columns[0]
        else:
            return []
        mask = df[col].astype(str).str.upper().str.startswith(prefix)
        for code in df.loc[mask, col]:
            out.append({"symbol": str(code).upper(), "name": str(code)})
    except Exception as e:
        print("exchange contracts", s, exchange, "error:", str(e)[:100])
    return out


def _contracts_by_probe(s: str, prefix: str) -> List[Dict]:
    """末级降级: 逐月探测日线接口"""
    import datetime
    now = datetime.datetime.now()
    out = []
    for delta in range(0, 18):
        y = (now.year + (now.month - 1 + delta) // 12) % 100
        m = (now.month - 1 + delta) % 12 + 1
        code = f"{prefix.lower()}{y:02d}{m:02d}"
        try:
            df = ak.futures_zh_daily_sina(symbol=code)
            if df is not None and len(df) > 5:
                out.append({"symbol": code.upper(), "name": code.upper()})
        except Exception:
            pass
    return out


def list_contracts(symbol: str, variety_name: str = "") -> List[Dict]:
    """
    返回某品种的所有可交易月份合约 (覆盖全部交易所)。
    数据源优先级: 新浪实时接口 → 交易所合约接口 → 逐月探测。
    """
    s = (symbol or "").strip().upper()
    prefix = "".join(ch for ch in s if ch.isalpha())
    if not prefix:
        return []
    def fetch():
        contracts = _contracts_from_realtime(s)
        if not contracts:
            contracts = _contracts_from_exchange(s, prefix)
        if not contracts:
            contracts = _contracts_by_probe(s, prefix)
        # 去重并按合约代码排序
        seen = set()
        uniq = []
        for c in contracts:
            if c["symbol"] not in seen:
                seen.add(c["symbol"])
                uniq.append(c)
        uniq.sort(key=lambda x: x["symbol"])
        return uniq[:36]
    return _cached(f"contracts:{s}", 1800, fetch)


# ---------------- K线数据 ----------------
PERIOD_MAP = {
    "1": "1", "5": "5", "15": "15", "30": "30", "60": "60",
    "1m": "1", "5m": "5", "15m": "15", "30m": "30", "1h": "60",
    "日线": "daily", "daily": "daily", "d": "daily",
}

def _normalize_bars(df: pd.DataFrame) -> List[Dict]:
    bars = []
    for _, r in df.iterrows():
        bars.append({
            "time": str(r.get("date", r.get("datetime", ""))),
            "open": float(r.get("open", 0)),
            "high": float(r.get("high", 0)),
            "low": float(r.get("low", 0)),
            "close": float(r.get("close", 0)),
            "volume": float(r.get("volume", 0) or 0),
            "hold": float(r.get("hold", 0) or 0),  # 持仓量
        })
    return bars

def _today_realtime_bar(sym: str, last_date: str = "") -> Optional[Dict]:
    """用当日实时快照补齐尚未入库的最后一根日线。

    新浪日线接口(futures_zh_daily_sina)在收盘后常滞后数十分钟才更新当天,
    而实时行情已给出当日交易日的开高低收/成交/持仓。仅当快照交易日晚于
    日线最后日期、且属于今天(或夜盘收盘后的次日交易日)时补齐, 避免写入
    未完成的半截K线或重复追加。失败时安静返回 None, 不影响原日线。
    """
    if ak is None:
        return None
    s = (sym or "").strip().upper()
    prefix = "".join(ch for ch in s if ch.isalpha())
    name = REALTIME_NAME.get(s) or REALTIME_NAME.get(prefix + "0")
    if not name:
        return None

    def fetch():
        try:
            df = ak.futures_zh_realtime(symbol=name)
            if df is None or df.empty:
                return []
            return df.to_dict("records")
        except Exception as e:
            print("realtime fetch", s, "error:", str(e)[:100])
            return []

    try:
        rows = _cached(f"realtime:{name}", 90, fetch)
        row = None
        for r in (rows or []):
            if str(r.get("symbol", "")).strip().upper() == s:
                row = r
                break
        if row is None:
            return None
        td = str(row.get("tradedate") or "").strip().replace("-", "")
        if len(td) == 8 and td.isdigit():
            td = f"{td[:4]}-{td[4:6]}-{td[6:]}"
        if len(td) != 10 or td <= (last_date or "")[:10]:
            return None
        from datetime import datetime as _dt
        from zoneinfo import ZoneInfo
        now = _dt.now(ZoneInfo("Asia/Shanghai"))
        today = now.date().isoformat()
        # 夜盘的 tradedate 指向次日交易日: 只在夜盘收盘(23:00)后才允许写入, 避免半截K线
        if td > today and now.hour < 23:
            return None
        o = float(row.get("open")); h = float(row.get("high"))
        l = float(row.get("low")); c = float(row.get("trade") or row.get("close") or 0)
        v = float(row.get("volume") or 0); pos = float(row.get("position") or 0)
        if not all(math.isfinite(x) for x in (o, h, l, c, v, pos)) or c <= 0 or h < l:
            return None
        return {"time": td, "open": o, "high": h, "low": l, "close": c,
                "volume": v, "hold": pos}
    except Exception as e:
        print("_today_realtime_bar", s, "error:", str(e)[:100])
        return None


def get_bars(symbol: str, period: str = "daily", limit: int = 240) -> List[Dict]:
    """获取K线数据。period: daily 或 1/5/15/30/60 (分钟)"""
    sym = (symbol or "").strip()
    p = PERIOD_MAP.get(str(period).lower(), "daily")
    key = f"bars:{sym}:{p}:{limit}"

    def fetch():
        if ak is None:
            return []
        try:
            if p == "daily":
                df = ak.futures_zh_daily_sina(symbol=sym)
            else:
                df = ak.futures_zh_minute_sina(symbol=sym, period=p)
            if df is None or df.empty:
                return []
            bars = _normalize_bars(df)
            # 过滤"未来时间"K线: 新浪30/60分钟线偶发返回时间戳超前于当前时刻的
            # 未完成占位K线(如上午11点却标14:15), 这类K线会导致买卖点等信号时间异常。
            # K线代表已发生的成交, 时间戳晚于当前时刻的一律剔除(留5分钟容差)。
            if p != "daily":
                from datetime import datetime
                now = datetime.now()
                valid = []
                for b in bars:
                    t = b.get("time", "")
                    try:
                        bt = datetime.strptime(t[:19], "%Y-%m-%d %H:%M:%S")
                        if bt > now:
                            from datetime import timedelta
                            if bt - now > timedelta(minutes=5):
                                continue
                    except (ValueError, TypeError):
                        pass  # 时间格式异常则保留, 交由上层处理
                    valid.append(b)
                bars = valid
            bars = bars[-limit:] if len(bars) > limit else bars
            # 日线接口滞后时用实时快照补上当日这根, 保证蓄势/趋势等日线面板不落后一个交易日
            if p == "daily" and bars:
                live = _today_realtime_bar(sym, bars[-1]["time"][:10])
                if live:
                    bars = (bars + [live])[-limit:]
            return bars
        except Exception as e:
            print("get_bars error", sym, p, e)
            return []
    return _cached(key, 120, fetch)


MARKET_SYMBOL = "MARKET"


def get_market_index_bars(limit: int = 240) -> List[Dict]:
    """大盘指数(中证商品期货指数)日K: 供「走势分析」用同一套 SMC/缠论方法分析大盘。
    仅日线; 无成交量/持仓, 量仓类模块不适用。"""
    def fetch():
        if ak is None:
            return []
        try:
            df = ak.futures_index_ccidx(symbol="中证商品期货指数")
            if df is None or df.empty:
                return []
            df = df.sort_values("日期")
            bars = []
            for _, r in df.iterrows():
                try:
                    t = str(r["日期"])[:10]
                    o = float(r["openingPrice"]); h = float(r["highPrice"])
                    l = float(r["lowPrice"]); c = float(r["收盘点位"])
                except (ValueError, TypeError, KeyError):
                    continue
                if not all(math.isfinite(x) for x in (o, h, l, c)) or c <= 0 or h < l:
                    continue
                bars.append({"time": t, "open": o, "high": h, "low": l, "close": c,
                             "volume": 0.0, "hold": 0.0})
            return bars
        except Exception as e:
            print("get_market_index_bars error:", e)
            return []
    all_bars = _cached("bars:MARKET:daily", 1800, fetch)
    return all_bars[-limit:] if len(all_bars) > limit else list(all_bars)


def get_quote(symbol: str) -> Dict:
    """获取最新行情快照(基于日线最后一根)"""
    bars = get_bars(symbol, "daily", 5)
    if not bars:
        return {}
    last, prev = bars[-1], (bars[-2] if len(bars) > 1 else bars[-1])
    change = last["close"] - prev["close"]
    pct = change / prev["close"] * 100 if prev["close"] else 0
    return {
        "symbol": symbol, "time": last["time"], "price": last["close"],
        "open": last["open"], "high": last["high"], "low": last["low"],
        "change": round(change, 4), "pct": round(pct, 2),
    }
