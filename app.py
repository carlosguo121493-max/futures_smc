# -*- coding: utf-8 -*-
"""期货 SMC + 缠论分析系统 - FastAPI 后端入口"""
from __future__ import annotations
import os
import sys
import shutil
from fastapi import FastAPI, HTTPException, UploadFile, File, Form
from fastapi.staticfiles import StaticFiles
from fastapi.responses import JSONResponse, FileResponse
from pydantic import BaseModel
from typing import List, Optional, Dict, Any

sys.path.insert(0, os.path.dirname(__file__))
from backend import data, smc, chan, review, macro, gap, burst, readiness, entry, recommend, fundamentals, signals, options, daycache, session, plan, external, intraday, history, mastery

BASE_DIR = os.path.dirname(__file__)
STATIC_DIR = os.path.join(BASE_DIR, "static")

app = FastAPI(title="期货 SMC + 缠论分析与复盘系统", version="1.0")


@app.middleware("http")
async def _api_no_store(request, call_next):
    """接口响应禁止浏览器/WebView 缓存, 避免旧 JSON(如空的扫描/温度结果)命中本地缓存。"""
    resp = await call_next(request)
    if request.url.path.startswith("/api/"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


def _panel(key: str, fn, refresh: bool = False, accept=None):
    """面板级日缓存: 同一收盘时段内直接复用, 刷新参数可强制重算。"""
    value = daycache.day_cached(key, fn, force=refresh, accept=accept)
    if isinstance(value, dict):
        value = dict(value)
        value["cache_info"] = daycache.info(key)
    return value


# ---------------- 请求模型 ----------------
class AnalyzeRequest(BaseModel):
    symbol: str
    period: str = "daily"
    limit: int = 240
    use_smc: bool = True
    use_chan: bool = True


class TradeRequest(BaseModel):
    id: Optional[str] = None
    symbol: str = ""
    direction: str = "long"
    open_time: str = ""
    close_time: str = ""
    open_price: float = 0
    close_price: float = 0
    qty: int = 1
    fee: float = 0
    multiplier: float = 1
    image: str = ""
    note: str = ""
    tags: List[str] = []
    pnl: Optional[float] = None        # 流水模式: 直接记录盈亏
    pnl_market: Optional[float] = None  # 流水模式: 盯市盈亏


class BatchTradesRequest(BaseModel):
    trades: List[TradeRequest]
    note: str = ""
    image: str = ""


class EntryCheckRequest(BaseModel):
    direction: str                      # long / short
    symbol: str = ""
    price: float = 0
    smc: Optional[Dict[str, Any]] = None
    chan: Optional[Dict[str, Any]] = None
    combined: Optional[Dict[str, Any]] = None
    macro: Optional[Dict[str, Any]] = None
    readiness: Optional[Dict[str, Any]] = None
    options: Optional[Dict[str, Any]] = None
    gap: Optional[Dict[str, Any]] = None
    bars: Optional[List[Dict[str, Any]]] = None


# ---------------- 数据接口 ----------------
MARKET_VARIETY = {
    "symbol": "MARKET", "name": "大盘", "exchange": "指数",
    "continuous": "MARKET", "is_index": True,
    "search": "大盘|大盘指数|商品大盘|商品指数|中证商品期货指数|MARKET|CCI|指数",
}


def _is_market(symbol: str) -> bool:
    return (symbol or "").strip().upper() == "MARKET"


@app.get("/api/varieties")
def api_varieties():
    # 虚拟品种「大盘」置顶: 选中后走与品种相同的走势分析/SMC/缠论流程
    return {"varieties": [MARKET_VARIETY] + data.list_varieties()}


@app.get("/api/contracts")
def api_contracts(symbol: str, name: str = ""):
    if _is_market(symbol):
        bars = data.get_market_index_bars(5)
        return {"contracts": [{"symbol": "MARKET", "name": "大盘", "price": bars[-1]["close"] if bars else 0}]}
    return {"contracts": data.list_contracts(symbol, name)}


@app.get("/api/bars")
def api_bars(symbol: str, period: str = "daily", limit: int = 240):
    if _is_market(symbol):
        if period not in ("daily", "日线", "d"):
            raise HTTPException(400, "大盘指数仅支持日线分析")
        bars = data.get_market_index_bars(limit)
    else:
        bars = data.get_bars(symbol, period, limit)
    if not bars:
        raise HTTPException(404, "未获取到该合约的K线数据, 请检查代码是否正确")
    return {"symbol": symbol, "period": period, "bars": bars, "count": len(bars)}


@app.get("/api/quote")
def api_quote(symbol: str):
    if _is_market(symbol):
        bars = data.get_market_index_bars(5)
        if not bars:
            return {}
        last, prev = bars[-1], (bars[-2] if len(bars) > 1 else bars[-1])
        chg = last["close"] - prev["close"]
        return {"symbol": "MARKET", "time": last["time"], "price": last["close"],
                "open": last["open"], "high": last["high"], "low": last["low"],
                "change": round(chg, 4), "pct": round(chg / prev["close"] * 100 if prev["close"] else 0, 2)}
    return data.get_quote(symbol)


# ---------------- 缝隙动能(休市变盘 / 开盘诱骗) ----------------
@app.get("/api/gap")
def api_gap(symbol: str, name: str = ""):
    if _is_market(symbol):
        return {"available": False, "reason": "大盘指数仅支持日线趋势分析，不适用分钟级缝隙动能"}
    return gap.analyze_gap_energy(symbol, name)


# ---------------- 交易突变时段(量/价/仓异常放大) ----------------
@app.get("/api/burst")
def api_burst(symbol: str, name: str = "", period: str = "daily", limit: int = 240):
    if _is_market(symbol):
        return {"available": False, "reason": "大盘指数无成交量/持仓，不参与交易突变识别"}
    return burst.analyze_burst(symbol, name, period, limit)


@app.get("/api/burst-multi")
def api_burst_multi(symbol: str, name: str = "", limit: int = 240):
    """多周期共振: 5/15/30/60分钟+日线 同一时间段同时出现突变 -> 共振等级。按日缓存。"""
    if _is_market(symbol):
        return {"available": False, "reason": "大盘指数仅日线，无分钟级多周期共振"}
    return _panel(f"burstmulti:{symbol}:{limit}",
                  lambda: burst.analyze_burst_multi(symbol, name, limit))


@app.get("/api/plan-eval")
def api_plan_eval(symbol: str, name: str = "", direction: str = "long", slots: str = ""):
    """明日规划评估: 品种 + 方向 + 时段 -> 趋势/时段/位置/波动四维评分与参考方案。按日缓存。"""
    sl = [x.strip() for x in slots.split(",") if x.strip()]
    key = f"planeval:{symbol}:{direction}:{','.join(sorted(sl))}"
    return _panel(key, lambda: plan.evaluate_plan(symbol, name, direction, sl))


@app.get("/api/session-rhythm")
def api_session_rhythm(symbol: str, name: str = "", period: str = "5", days: int = 7):
    """7日时段规律(异变/盘整高发窗口) + 异变后POC回归/反向吞没概率。按日缓存。"""
    if _is_market(symbol):
        return {"available": False, "reason": "大盘指数仅支持日线，不适用分钟级时段规律"}
    return _panel(f"session:{symbol}:{period}:{days}",
                  lambda: session.analyze_session(symbol, name, period, days))


@app.get("/api/session-trend-summary")
def api_session_trend_summary(symbol: str, name: str = "", period: str = "5", days: int = 7,
                              slots: str = ""):
    """多选时段: 只按所选时段重算「趋势趋同」总结(复用已缓存的时段分析, 不重复拉数据)。"""
    full = _panel(f"session:{symbol}:{period}:{days}",
                  lambda: session.analyze_session(symbol, name, period, days))
    if not isinstance(full, dict) or not full.get("available"):
        return {"available": False, "reason": (full or {}).get("reason", "暂无时段数据")}
    keys = [k.strip() for k in slots.split(",") if k.strip() in session.SLOT_LABEL]
    ts = full.get("trend_sync") or {}
    hot = set(full.get("hot_slots") or [])
    out = session.summarize_trend_sync(ts, keys or None, hot)
    out["available"] = True
    return out


# ---------------- 蓄势度(波动压缩 / 筹码集中 / 试探 / 能量 / 期权确认) ----------------
@app.get("/api/readiness")
def api_readiness(symbol: str, limit: int = 240, with_options: bool = True, refresh: bool = False):
    """统一用该合约的日线计算蓄势结构, 保证触发价与K线价格体系一致。"""
    if _is_market(symbol):
        return {"symbol": symbol, "readiness": {
            "available": False, "score": 0, "state": "none", "state_cn": "不适用",
            "reason": "大盘指数仅做日线趋势分析，不参与蓄势/期权评估", "sub": {}, "source_period": "daily",
            "efficiency": {"available": False, "note": "大盘指数不参与趋势效率评估"},
            "options": {"available": False, "has_option": False, "reason": "指数无场内期权"}}}
    def build():
        bars = data.get_bars(symbol, "daily", max(240, limit))
        opt = None
        if with_options:
            try:
                opt = options.analyze_options(symbol, price=(bars[-1]["close"] if bars else None))
            except Exception:
                opt = None
        rd = readiness.analyze_readiness(bars, options=opt)
        rd["source_period"] = "daily"
        rd["as_of"] = bars[-1]["time"][:10] if bars else ""
        try:
            rd["efficiency"] = readiness.analyze_efficiency(bars)
        except Exception:
            rd["efficiency"] = {"available": False, "note": "趋势效率暂不可用"}
        if opt and opt.get("available"):
            keep = ("iv_near", "iv_far", "near_series", "far_series", "slope", "hv20", "vrp",
                    "walls", "structure", "structure_read", "expiry", "days_to_expiry",
                    "summary", "confirm", "term", "method", "opt_name", "exchange",
                    "atm_strike", "note", "vrp_note", "hedge_note", "price", "strategy_advice")
            rd["options"] = {k: opt.get(k) for k in keep}
            rd["options"]["available"] = True
        else:
            rd["options"] = opt or {"available": False, "reason": "未取到期权数据"}
        return {"symbol": symbol, "readiness": rd}

    def accept(v):
        # 缓存里的日线日期落后于最新日线(如当日实时补齐刚生效) -> 视为坏缓存重算
        try:
            lb = data.get_bars(symbol, "daily", 2)
            latest = lb[-1]["time"][:10] if lb else ""
            return bool(v and v.get("readiness", {}).get("as_of") == latest)
        except Exception:
            return True

    return _panel(f"readiness:{symbol}:{limit}:{with_options}", build, refresh, accept=accept)


# ---------------- 期权定价(IV 期限结构 / IV-HV 溢价 / 持仓墙 / 到期) ----------------
@app.get("/api/options")
def api_options(symbol: str, name: str = "", price: Optional[float] = None, refresh: bool = False):
    # price 不进缓存键: 盘中报价每次都变, 期权面板按收盘时段更新即可
    return _panel(f"options:{symbol}:{name}",
                  lambda: options.analyze_options(symbol, name=name, price=price), refresh)


@app.get("/api/options-history")
def api_options_history(symbol: str, days: int = 30):
    """期权持仓结构(PCR/净Delta) → 期货后续 1/3/5 日表现的历史统计。"""
    return options.analyze_options_history(symbol, days=days)


# ---------------- 分析接口 ----------------
@app.post("/api/analyze")
def api_analyze(req: AnalyzeRequest):
    if _is_market(req.symbol):
        if req.period not in ("daily", "日线", "d"):
            raise HTTPException(400, "大盘指数仅支持日线分析")
        bars = data.get_market_index_bars(req.limit)
    else:
        bars = data.get_bars(req.symbol, req.period, req.limit)
    if not bars:
        raise HTTPException(404, "未获取到K线数据")
    result = {"symbol": req.symbol, "period": req.period, "bars": bars, "count": len(bars)}
    if req.use_smc:
        result["smc"] = smc.analyze(bars)
    if req.use_chan:
        result["chan"] = chan.analyze(bars)
    # 综合研判
    if req.use_smc and req.use_chan:
        s_score = result["smc"].get("score", 0)
        c_score = result["chan"].get("score", 0)
        combined = round((s_score + c_score) / 2)
        if combined > 20:
            bias, advice = "偏多", "两套体系共振偏多, 可关注回踩支撑的做多机会, 严格止损。"
        elif combined < -20:
            bias, advice = "偏空", "两套体系共振偏空, 可关注反弹阻力的做空机会, 严格止损。"
        else:
            bias, advice = "震荡", "两套体系信号不一致或均呈中性, 建议观望等待明确信号。"
        result["combined"] = {
            "score": combined, "bias": bias, "advice": advice,
            "smc_bias": result["smc"].get("bias"), "chan_bias": result["chan"].get("bias"),
            "smc_summary": result["smc"].get("summary"),
            "chan_summary": result["chan"].get("summary"),
            "key_levels": result["smc"].get("key_levels", {}),
        }
    return result


# ---------------- 入场体检: 做多/做空综合评估 ----------------
@app.post("/api/entry-check")
def api_entry_check(req: EntryCheckRequest):
    return entry.evaluate_entry(req.model_dump())


@app.get("/api/quick-eval")
def api_quick_eval(symbol: str, direction: str = "long", name: str = ""):
    """同花顺悬浮辅助一键评估: 按品种+方向给出精简体检结论, 供悬浮小窗快速展示。
    复用日线缓存与 SMC/缠论/入场体检同一套模型, 不新造预测、不触发下单。"""
    sym = (symbol or "").strip()
    d = "short" if str(direction).lower() in ("short", "做空", "down") else "long"
    if not sym or _is_market(sym):
        return {"available": False, "reason": "请输入有效的期货品种代码"}
    bars = data.get_bars(sym, "daily", 240)
    if not bars or len(bars) < 60:
        return {"available": False, "reason": "未获取到足够日线数据，请稍后再试"}
    try:
        s = smc.analyze(bars)
        c = chan.analyze(bars)
        combined = round((s.get("score", 0) + c.get("score", 0)) / 2)
        req = {
            "direction": d, "symbol": sym, "price": bars[-1]["close"],
            "smc": s, "chan": c,
            "combined": {"score": combined,
                         "bias": "偏多" if combined > 20 else "偏空" if combined < -20 else "震荡"},
            "bars": bars[-30:],
        }
        ev = entry.evaluate_entry(req)
        if not ev.get("available"):
            return {"available": False, "reason": ev.get("reason", "评估暂不可用")}
        pl = ev.get("plan") or {}
        top = sorted(ev.get("dims") or [], key=lambda x: x.get("score", 0) or 0, reverse=True)[:1]
        vn = next((v["name"] for v in data.list_varieties() if v["symbol"] == sym), name or sym)
        return {
            "available": True, "symbol": sym, "name": vn,
            "direction": d, "direction_cn": "做多" if d == "long" else "做空",
            "price": bars[-1]["close"], "time": bars[-1].get("time", ""),
            "score": ev.get("score"), "verdict": ev.get("verdict"),
            "verdict_cn": ev.get("verdict_cn"), "risk": ev.get("risk"),
            "entry": pl.get("entry"), "stop": pl.get("stop"),
            "target1": pl.get("target1"), "target2": pl.get("target2"), "rr": pl.get("rr"),
            "strongest_dim": (top[0].get("label") if top else ""),
            "summary": ev.get("summary", ""),
            "disclaimer": "历史数据体检，非涨跌预测，不构成投资建议；不涉及自动下单。",
        }
    except Exception as e:
        return {"available": False, "reason": f"评估失败：{e}"[:80]}


# ---------------- 宏观分析接口 ----------------
@app.get("/api/macro")
def api_macro(symbol: str, name: str = "", refresh: bool = False):
    if _is_market(symbol):
        return {"available": False, "reason": "大盘指数无持仓/库存等品种基本面数据"}
    return _panel(f"macro:{symbol}:{name}", lambda: macro.analyze_macro(symbol, name), refresh)


# 历史相似走势: 盘中随今日形态变化, 用短 TTL 缓存
_HISTORY_CACHE: Dict[str, tuple] = {}

@app.get("/api/history-analog")
def api_history_analog(symbol: str, name: str = "", refresh: bool = False):
    import time as _time
    if _is_market(symbol):
        return {"available": False, "reason": "大盘指数暂不参与历史相似走势统计", "symbol": "MARKET", "name": name}
    key = symbol.upper()
    now = _time.time()
    hit = _HISTORY_CACHE.get(key)
    if hit and not refresh and now - hit[0] < 120:
        return {**hit[1], "cache_info": {"cached": True, "ttl_sec": 120}}
    val = history.analyze_history(symbol, name)
    _HISTORY_CACHE[key] = (now, val)
    return {**val, "cache_info": {"cached": False, "ttl_sec": 120}}


# 今日走势复盘: 盘中实时, 用短 TTL 缓存(分钟线自身也缓存120秒)
_INTRADAY_CACHE: Dict[str, tuple] = {}

@app.get("/api/intraday-review")
def api_intraday_review(symbol: str, name: str = "", refresh: bool = False):
    import time as _time
    if _is_market(symbol):
        return {"available": False, "reason": "大盘指数仅支持日线，不适用当日分时复盘", "symbol": "MARKET", "name": name}
    key = symbol.upper()
    now = _time.time()
    hit = _INTRADAY_CACHE.get(key)
    if hit and not refresh and now - hit[0] < 120:
        return {**hit[1], "cache_info": {"cached": True, "ttl_sec": 120}}
    val = intraday.analyze_intraday(symbol, name)
    _INTRADAY_CACHE[key] = (now, val)
    return {**val, "cache_info": {"cached": False, "ttl_sec": 120}}


# 外盘联动: 用短 TTL 缓存(盘中外盘实时变动, 不按收盘时段缓存)
_EXT_CACHE: Dict[str, tuple] = {}

# 相似日K线弹窗: 取某历史日前后日线, 历史数据按日缓存
@app.get("/api/history-bars")
def api_history_bars(symbol: str, date: str, before: int = 25, after: int = 6):
    key = f"histbars:{symbol.upper()}:{date}:{before}:{after}"
    return _panel(key, lambda: history.get_similar_day_bars(symbol, date, before, after))


# 大盘指数/宽基 的历史相似走势: 指数日线按日缓存
@app.get("/api/index-history-analog")
def api_index_history_analog(key: str, name: str = "", refresh: bool = False):
    return _panel(f"indexhist:{key}", lambda: history.analyze_index_history(key, name), refresh)


@app.get("/api/external")
def api_external(symbol: str, name: str = "", refresh: bool = False):
    import time as _time
    key = symbol.upper()
    now = _time.time()
    hit = _EXT_CACHE.get(key)
    if hit and not refresh and now - hit[0] < 90:
        return {**hit[1], "cache_info": {"cached": True, "ttl_sec": 90}}
    val = external.analyze_external(symbol, name)
    _EXT_CACHE[key] = (now, val)
    return {**val, "cache_info": {"cached": False, "ttl_sec": 90}}


@app.get("/api/scan")
def api_scan(min_adx: float = 0, limit: int = 30, refresh: bool = False):
    # 扫描结果为空(通常上游品种列表偶发失败)时不写入日缓存, 允许下次重试而不是锁死整个收盘时段;
    # refresh=True 同时跳过 macro 内部缓存, 真正清掉坏缓存重新扫描
    return _panel(f"scan:{min_adx}:{limit}", lambda: macro.scan_market(min_adx, limit, force=refresh), refresh,
                  accept=lambda v: bool(v and v.get("total_scanned") and v.get("breadth", {}).get("available")))


@app.get("/api/market-overview")
def api_market_overview(refresh: bool = False):
    # 概览主体走日缓存; 广度/情绪每次按当前扫描缓存实时补齐(否则先打开概览后扫描会一直停在"暂无")
    v = _panel("market:overview", lambda: macro.get_market_overview(include_breadth=False), refresh)
    return macro.refresh_overview_breadth(dict(v)) if isinstance(v, dict) else v


@app.get("/api/index-chart")
def api_index_chart(key: str, refresh: bool = False):
    """大盘概览指数详情K线: cci/broad/IF0/IH0/IC0/IM0 (固定180条, 与缓存key一致)"""
    return _panel("index:chart:" + key, lambda: macro.get_index_chart(key), refresh)


# ---------------- 复盘接口 ----------------
@app.post("/api/trades")
def api_add_trade(trade: TradeRequest):
    result = review.add_trade(trade.model_dump())
    daycache.invalidate("recommend:")   # 熟悉度依赖交易记录, 立即失效
    return result


@app.post("/api/trades/batch")
def api_batch_add_trades(req: BatchTradesRequest):
    items = []
    for t in req.trades:
        d = t.model_dump()
        if req.note and not d.get("note"):
            d["note"] = req.note
        if req.image and not d.get("image"):
            d["image"] = req.image
        items.append(d)
    result = review.batch_add_trades(items)
    if result.get("imported"):
        daycache.invalidate("recommend:")
    return result


@app.put("/api/trades/{trade_id}")
def api_update_trade(trade_id: str, trade: TradeRequest):
    result = review.update_trade(trade_id, trade.model_dump())
    if not result:
        raise HTTPException(404, "交易记录不存在")
    daycache.invalidate("recommend:")
    return result


@app.delete("/api/trades/{trade_id}")
def api_delete_trade(trade_id: str):
    if not review.delete_trade(trade_id):
        raise HTTPException(404, "交易记录不存在")
    daycache.invalidate("recommend:")
    return {"success": True}


@app.get("/api/trades")
def api_list_trades():
    return {"trades": review.list_trades()}


@app.get("/api/performance")
def api_performance():
    return review.analyze_performance()


@app.get("/api/report")
def api_report():
    return {"report": review.generate_report(include_diag=False), "diagnosis": review.diagnose_errors()}


# ---------------- 交易者作战台(7 个特点: 全局布局/量化建模/果断拍板/逆向推演/逐笔复盘/严控仓位/拆解盘口) ----------------
class DecisionRequest(BaseModel):
    symbol: str
    name: str = ""
    period: str = "daily"
    limit: int = 240
    votes: Optional[Dict[str, Any]] = None


@app.get("/api/sector-panorama")
def api_sector_panorama():
    return mastery.sector_panorama()


@app.get("/api/best-pick")
def api_best_pick(limit: int = 5):
    return mastery.best_pick(max(1, min(limit, 10)))


@app.post("/api/decision")
def api_decision(req: DecisionRequest):
    return mastery.decision(req.symbol, req.name, req.period, req.limit, req.votes)


@app.get("/api/tape")
def api_tape(symbol: str, name: str = "", period: str = "daily", limit: int = 240):
    d = mastery.tape_structure(symbol, name, period, limit)
    try:
        # 推进效率 / 吸收预警: 用 5 分钟线做估算代理，与日线盘口结构互补
        d["absorption"] = mastery.absorption_proxy(data.get_bars(symbol, "5", 120))
    except Exception:
        d["absorption"] = {"available": False, "note": "分钟线数据暂不可用"}
    return d


@app.get("/api/trade-audit")
def api_trade_audit():
    return mastery.trade_audit()


@app.get("/api/watch-recommend")
def api_watch_recommend(limit: int = 6, refresh: bool = False):
    n = max(3, min(limit, 10))
    key = f"recommend:{n}"
    # 内存缓存最多保留 1 天: 周末/节假日沿用同一收盘桶时也不会超过 24h 不更新
    age = daycache.age_seconds(key)
    if not refresh and age is not None and age > 86400:
        refresh = True
    return _panel(key, lambda: recommend.build_recommendations(limit=n), refresh)


@app.get("/api/signal-stats")
def api_signal_stats(refresh: bool = True, limit: int = 30):
    # 台账随推荐/交易实时变化, 不做日缓存
    return signals.get_stats(refresh=refresh, limit=max(5, min(limit, 100)))


@app.get("/api/fundamentals")
def api_fundamentals(symbol: str, name: str = "", exchange: str = "", sector: str = "",
                     contract: str = "", refresh: bool = False):
    if _is_market(symbol):
        return {"available": False, "reason": "大盘指数无库存/现货/仓单等品种基本面"}
    sec = sector or recommend._sector(symbol)
    return _panel(f"fundamentals:{symbol}:{exchange}:{sec}:{contract}",
                  lambda: fundamentals.analyze_fundamentals(
                      symbol, name, exchange, sec, contract=contract), refresh)


# ---------------- 图片上传 ----------------
@app.post("/api/upload")
async def api_upload(file: UploadFile = File(...)):
    ext = os.path.splitext(file.filename)[1].lower() or ".png"
    if ext not in [".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"]:
        raise HTTPException(400, "不支持的图片格式")
    fname = f"{os.urandom(8).hex()}{ext}"
    path = os.path.join(review.UPLOAD_DIR, fname)
    with open(path, "wb") as f:
        shutil.copyfileobj(file.file, f)
    return {"filename": fname, "url": f"/uploads/{fname}"}


# ---------------- 服务端 OCR: 平仓流水识别 ----------------
@app.post("/api/ocr")
async def api_ocr(file: UploadFile = File(...)):
    """RapidOCR 识别成交/平仓流水截图, 按坐标重建表格行"""
    import tempfile
    ext = os.path.splitext(file.filename)[1].lower() or ".png"
    tmp = tempfile.NamedTemporaryFile(suffix=ext, delete=False)
    try:
        with open(tmp.name, "wb") as f:
            shutil.copyfileobj(file.file, f)
        from backend import ocr as ocr_mod
        return ocr_mod.extract_statement(tmp.name)
    except ImportError:
        raise HTTPException(501, "服务端OCR未安装")
    except Exception as e:
        raise HTTPException(500, f"识别失败: {str(e)[:120]}")
    finally:
        try:
            os.unlink(tmp.name)
        except Exception:
            pass


app.mount("/uploads", StaticFiles(directory=review.UPLOAD_DIR), name="uploads")


# ---------------- 静态前端 ----------------
@app.get("/")
def index():
    return FileResponse(os.path.join(STATIC_DIR, "index.html"))


@app.get("/download")
def android_download_page():
    """Android 安装包下载页(手机浏览器打开)"""
    return FileResponse(
        os.path.join(STATIC_DIR, "download.html"),
        headers={"Cache-Control": "no-store, max-age=0"},
    )


@app.api_route("/download/app.apk", methods=["GET", "HEAD"])
def android_apk_file():
    apk = os.path.join(STATIC_DIR, "FuturesPlanner.apk")
    if not os.path.exists(apk):
        return JSONResponse({"error": "安装包不存在，请重新发布"}, status_code=404)
    return FileResponse(
        apk,
        media_type="application/vnd.android.package-archive",
        headers={
            "Content-Disposition": 'attachment; filename="FuturesPlanner.apk"',
            "Cache-Control": "no-cache",
        },
    )


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("PORT", 8000))
    uvicorn.run(app, host="0.0.0.0", port=port)
