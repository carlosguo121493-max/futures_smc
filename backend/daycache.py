# -*- coding: utf-8 -*-
"""按收盘时段共享的面板级缓存。

设计目标: 除走势分析(实时K线/报价)外, 宏观 / 扫描 / 蓄势 / 期权 / 基本面 /
明日推荐等面板都只依赖日线数据, 盘中反复请求没有意义。缓存以「上一次收盘时段」
为版本键: 收盘后第一次请求自然换桶重算, 之后的请求直接返回内存结果。

时段划分(北京时间):
  00:00–15:00  → 上一交易日夜盘收盘(23:00)
  15:00–23:00  → 当日日盘收盘(15:00)
  23:00–24:00  → 当日夜盘收盘(23:00)
  周末/节假日   → 沿用最近交易日的最后一个收盘时段
"""
from __future__ import annotations

import threading
from datetime import date, datetime, timedelta
from typing import Any, Callable, Dict, Optional
from zoneinfo import ZoneInfo

_TZ = ZoneInfo("Asia/Shanghai")
_DAY: Dict[str, tuple] = {}          # key -> (bucket, value, written_at)
_LOCKS: Dict[str, threading.Lock] = {}
_GUARD = threading.RLock()


def close_moment(now: Optional[datetime] = None) -> datetime:
    """返回当前所处时段对应的「上一次收盘时刻」(北京时间, naive)。"""
    t = now.astimezone(_TZ) if now else datetime.now(_TZ)
    d = t.date()
    wd = d.weekday()
    if wd >= 5:                                   # 周六/周日 → 上周五夜盘
        d = d - timedelta(days=wd - 4)
        return datetime(d.year, d.month, d.day, 23, 0)
    if t.hour >= 23:
        return datetime(d.year, d.month, d.day, 23, 0)
    if t.hour >= 15:
        return datetime(d.year, d.month, d.day, 15, 0)
    prev = d - timedelta(days=1)
    while prev.weekday() >= 5:                    # 周一凌晨 → 上周五夜盘
        prev = prev - timedelta(days=1)
    return datetime(prev.year, prev.month, prev.day, 23, 0)


def session_bucket(now: Optional[datetime] = None) -> str:
    """缓存版本键, 例如 2026-12-09T15:00。"""
    return close_moment(now).strftime("%Y-%m-%dT%H:%M")


def session_label(now: Optional[datetime] = None) -> str:
    m = close_moment(now)
    return f"{m.strftime('%m-%d %H:%M')} 收盘"


def day_cached(key: str, fn: Callable[[], Any], *, force: bool = False,
               accept: Optional[Callable[[Any], bool]] = None) -> Any:
    """同一收盘时段内复用结果; force=True 跳过缓存立即重算。
    accept: 结果是否可写入缓存(如扫描空结果不缓存, 避免上游/品种列表偶发失败被锁一整个时段)。"""
    bucket = session_bucket()
    with _GUARD:
        hit = _DAY.get(key)
        # 命中也要校验: 旧版本/异常写入的空结果或残缺结果视为坏缓存, 丢弃重算
        if hit and hit[0] == bucket and not force and (accept is None or accept(hit[1])):
            return hit[1]
        lock = _LOCKS.setdefault(key, threading.Lock())
    with lock:                                    # 同一 key 只算一次, 不同 key 并行
        with _GUARD:
            hit = _DAY.get(key)
            if hit and hit[0] == bucket and not force and (accept is None or accept(hit[1])):
                return hit[1]
            if hit and hit[0] == bucket and not force:
                _DAY.pop(key, None)          # 命中但校验不通过 -> 清掉坏缓存
        value = fn()
        if accept is None or accept(value):
            with _GUARD:
                _DAY[key] = (bucket, value, datetime.now(_TZ))
        return value


def invalidate(prefix: Optional[str] = None) -> int:
    """交易记录变更等场景主动失效, 返回清除的条目数。"""
    with _GUARD:
        keys = [k for k in _DAY if prefix is None or k.startswith(prefix)]
        for k in keys:
            _DAY.pop(k, None)
        return len(keys)


def age_seconds(key: str) -> Optional[float]:
    """当前有效缓存条目已存在的秒数; 未命中返回 None。"""
    with _GUARD:
        hit = _DAY.get(key)
        bucket = session_bucket()
        if not (hit and hit[0] == bucket):
            return None
        try:
            written = hit[2] if len(hit) > 2 else datetime.fromisoformat(hit[0]).replace(tzinfo=_TZ)
            return (datetime.now(_TZ) - written).total_seconds()
        except Exception:
            return None


def info(key: Optional[str] = None) -> Dict[str, Any]:
    with _GUARD:
        if key:
            hit = _DAY.get(key)
            return {
                "bucket": session_bucket(),
                "as_of": session_label(),
                "cached": bool(hit and hit[0] == session_bucket()),
                "cached_at": hit[0] if hit else None,
            }
        return {"bucket": session_bucket(), "as_of": session_label(), "entries": len(_DAY)}
