# -*- coding: utf-8 -*-
"""中国期货交易日历（特殊日 / 制度日）—— 供交易突变面板的「遮罩层」使用。

设计原则
--------
1. 不硬编码会过期的节假日表。长假一律用「日线序列里相邻交易日的自然日间隔」识别：
   间隔 >= 4 天视为长假（前面休市 >= 3 天），据此推出「节前 1~2 个交易日」和「节后首日」。
   这样任何年份、任何品种都自动适配，不会因假期表没更新而漏判。
2. 交割月「制度日」按各交易所规则，用合约年月 + 交易日序号计算：
   - 郑商所（CZCE，如甲醇 MA）：交割月前一月的第 15 个交易日起保证金上调（10%/20%），
     自然人持仓归零 → 纯制度性被动减仓，与多空判断无关。
   - 大商所 / 上期所 / 能源中心 / 广期所 / 中金所：给出各自的通用规则（保证金梯度/限仓），
     因缺少「最后交易日」权威日历，仅做保守近似，取不到就留空、不估算。
3. 主力连续（如 MA0）没有具体月份，无法判断制度日 → 明确留空（delivery 相关字段为空），
   只在返回里说明「主力连续无交割月，制度日遮罩留空」。

本模块只做「日历层」判断，不产生买卖信号；输出用于给突变信号打折（可信度 = 强度 × 遮罩系数）。
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Dict, List, Optional

# 相邻交易日自然日间隔 >= 该值视为长假（休市 >= 3 天）
LONG_BREAK_DAYS = 4
# 节前打折覆盖的交易日数（节前 1~2 日）
PRE_HOLIDAY_SESSIONS = 2

# 各交易所交割月前一月制度日的「起始交易日序号」（近似规则，以交易所公告为准）
# 郑商所：交割月前一月第 15 个交易日起保证金上调；进入交割月进一步上调、自然人限仓
EXCHANGE_RULE = {
    "CZCE": {"start_day": 15, "name": "郑商所"},
    "DCE": {"start_day": 10, "name": "大商所"},
    "SHFE": {"start_day": 15, "name": "上期所"},
    "INE": {"start_day": 15, "name": "能源中心"},
    "GFEX": {"start_day": 10, "name": "广期所"},
    "CFFEX": {"start_day": 10, "name": "中金所"},
}
# 品种前缀 -> 交易所（用于从合约代码推断适用规则）
PREFIX_EXCHANGE = {
    "MA": "CZCE", "TA": "CZCE", "FG": "CZCE", "SA": "CZCE", "SR": "CZCE",
    "CF": "CZCE", "CY": "CZCE", "RM": "CZCE", "OI": "CZCE", "PK": "CZCE",
    "AP": "CZCE", "CJ": "CZCE", "UR": "CZCE", "PF": "CZCE", "SH": "CZCE",
    "ZC": "CZCE", "RS": "CZCE", "WH": "CZCE", "PM": "CZCE", "JR": "CZCE",
    "RI": "CZCE", "LR": "CZCE", "SN": "CZCE", "SF": "CZCE", "SM": "CZCE",
    "I": "DCE", "J": "DCE", "JM": "DCE", "M": "DCE", "Y": "DCE", "P": "DCE",
    "C": "DCE", "CS": "DCE", "A": "DCE", "B": "DCE", "L": "DCE", "V": "DCE",
    "PP": "DCE", "EG": "DCE", "EB": "DCE", "PG": "DCE", "FB": "DCE", "BB": "DCE",
    "RR": "DCE", "JD": "DCE", "LH": "DCE",
    "RB": "SHFE", "HC": "SHFE", "CU": "SHFE", "AL": "SHFE", "ZN": "SHFE",
    "PB": "SHFE", "NI": "SHFE", "SN": "SHFE", "AU": "SHFE", "AG": "SHFE",
    "RU": "SHFE", "BU": "SHFE", "FU": "SHFE", "WR": "SHFE", "SP": "SHFE",
    "SS": "SHFE", "SC": "INE", "LU": "INE", "NR": "INE", "BC": "INE",
    "SI": "GFEX", "LM": "GFEX", "LC": "GFEX", "PC": "GFEX",
    "IF": "CFFEX", "IH": "CFFEX", "IC": "CFFEX", "IM": "CFFEX",
    "TS": "CFFEX", "TF": "CFFEX", "T": "CFFEX", "TL": "CFFEX",
}


def _day(s: str) -> Optional[datetime]:
    try:
        return datetime.strptime(str(s or "")[:10], "%Y-%m-%d")
    except (ValueError, TypeError):
        return None


def _contract_ym(symbol: str) -> Optional[tuple]:
    """从合约代码解析 (交割年, 交割月)。主力连续 / 指数（末尾 0）返回 None。"""
    s = str(symbol or "").strip().upper()
    m = re.match(r"^([A-Za-z]+)(\d{3,4})$", s)
    if not m:
        return None
    digits = m.group(2)
    if len(digits) == 4:          # MA2701
        yy, mm = int(digits[:2]), int(digits[2:])
    else:                          # MA701
        yy, mm = int(digits[0]), int(digits[1:])
    if not (1 <= mm <= 12) or yy >= 90:   # 主力连续 0 / 指数 99 等排除
        return None
    return 2000 + yy, mm


def exchange_of(symbol: str) -> str:
    s = str(symbol or "").strip().upper()
    m = re.match(r"^([A-Za-z]+)", s)
    return PREFIX_EXCHANGE.get(m.group(1), "") if m else ""


def analyze_calendar(symbol: str, daily_bars: List[Dict]) -> Dict:
    """基于日线序列生成日历层标记，全部为「日期集合 / 空」，不估算缺失数据。

    返回：
      long_breaks: [{gap_days, before:[节前日期...], after:节后首日}]
      pre_holiday_days: set(节前1~2交易日)
      holiday_open_days: set(长假后首日)
      delivery: {applicable, exchange, rule, delivery_month_days, txt} 或 applicable=False
    """
    dates = [str(b.get("time", ""))[:10] for b in (daily_bars or [])]
    n = len(dates)
    long_breaks: List[Dict] = []
    pre_holiday: set = set()
    holiday_open: set = set()

    for i in range(1, n):
        d0, d1 = _day(dates[i - 1]), _day(dates[i])
        if not d0 or not d1:
            continue
        gap_days = (d1 - d0).days
        if gap_days >= LONG_BREAK_DAYS:
            before = dates[max(0, i - PRE_HOLIDAY_SESSIONS):i]
            long_breaks.append({
                "gap_days": gap_days,
                "before": before,
                "after": dates[i],
            })
            pre_holiday.update(before)
            holiday_open.add(dates[i])

    # ---- 交割月制度日 ----
    ym = _contract_ym(symbol)
    delivery: Dict = {"applicable": False, "exchange": "", "rule": "",
                      "delivery_month_days": set(), "txt": ""}
    if ym:
        ex = exchange_of(symbol)
        rule = EXCHANGE_RULE.get(ex)
        yy, mm = ym
        rule_txt = (f"{rule['name']}交割月前一月第 {rule['start_day']} 个交易日起保证金上调、"
                    f"进交割月进一步上调并限仓" if rule else
                    "交割月前一月保证金上调（交易所规则以公告为准）")
        # 逐日归月：交割月前一月 = mm-1，统计其中的交易日序号
        prev_month = (yy, mm - 1) if mm > 1 else (yy - 1, 12)
        prev_dates = [d for d in dates if _day(d) and (_day(d).year, _day(d).month) == prev_month]
        start_day = rule["start_day"] if rule else 15
        if len(prev_dates) >= start_day:
            delivery = {
                "applicable": True,
                "exchange": ex,
                "rule": f"前一月第{start_day}交易日起",
                "delivery_month_days": set(prev_dates[start_day - 1:]) | {
                    d for d in dates if _day(d) and (_day(d).year, _day(d).month) == (yy, mm)
                },
                "txt": rule_txt,
            }
        else:
            # 日历数据不足（日线窗口没覆盖到前一月那段）→ 留空，不估算
            delivery = {
                "applicable": False, "exchange": ex, "rule": "",
                "delivery_month_days": set(),
                "txt": f"{rule_txt}；当前日线窗口未覆盖交割月前一月第{start_day}交易日，制度日遮罩留空",
            }
    else:
        delivery["txt"] = "主力连续/指数合约无具体交割月，制度日遮罩留空（如需判断请查看具体月份合约）"

    return {
        "long_breaks": long_breaks,
        "pre_holiday_days": pre_holiday,
        "holiday_open_days": holiday_open,
        "delivery": delivery,
    }
