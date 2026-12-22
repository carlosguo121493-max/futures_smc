# -*- coding: utf-8 -*-
"""
期货资金流向(近似): 用「持仓量变化 × 价格」衡量资金进出强度与多空方向。

口径说明(期货无股票那种主力净流入, 采用业内通用的价仓资金代理):
  - 增仓(Δhold>0)代表新资金进场, 减仓(Δhold<0)代表资金离场;
  - 当日价格上涨时增仓 = 多头资金流入(记正), 价格下跌时增仓 = 空头资金流入(记负);
    减仓则符号相反(多头平仓=资金流出计负, 空头平仓=回补计正);
  - 单日净额 = Δhold × 当日收盘价; N 日净额 = 各日求和(万元, 持仓手×价格, 未乘合约乘数,
    乘数为品种常数在跨日/跨品种强度排序中会约掉或等比, 作为相对资金强度代理足够);
  - 金额绝对值受合约价值量级影响, 因此另给「强度%」= 净额 / 当前持仓金额基数 × 100,
    供跨品种可比。

输出 1/3/7 日三个周期: net(净额,万元), strength(强度%), tag(流入/流出/平衡),
dir(多/空), label(中文解读)。
"""
from __future__ import annotations
from typing import Dict, List


def _money_wan(dhold: float, price: float) -> float:
    """单日资金净额(万元): 手数×价格 / 1e4。符号由 dhold×涨跌方向决定(见 analyze)。"""
    return dhold * price / 1e4


def _period_net(bars: List[Dict], days: int) -> float:
    """近 days 日资金净额(万元)。用相邻两日的持仓差 × 当日价格, 价格方向定多空符号。"""
    if len(bars) < 2:
        return 0.0
    seg = bars[-(days + 1):]           # days 个交易日需要 days+1 根做差分
    net = 0.0
    for i in range(1, len(seg)):
        prev, cur = seg[i - 1], seg[i]
        dhold = (cur.get("hold", 0) or 0) - (prev.get("hold", 0) or 0)
        price = cur.get("close", 0) or 0
        dpx = price - (prev.get("close", 0) or 0)
        if not price or not dhold:
            continue
        # 价格持平当天用前一日方向兜底(极少); 涨→多头侧, 跌→空头侧
        px_sign = 1 if dpx > 0 else (-1 if dpx < 0 else 1)
        # 增仓顺价格方向=资金顺势流入(正), 减仓=离场(负), 二者的净值符号即多空占优
        net += _money_wan(dhold, price) * px_sign
    return net


def _tag_of(net: float, base_money: float) -> (str, str, str):
    """返回 (tag, dir, label)。tag: inflow/outflow/flat; dir: long/short/flat。"""
    strength = net / base_money * 100 if base_money > 0 else 0.0
    # 阈值: 强度 1.5% 以上才算明显流入/流出, 避免噪音
    if strength >= 1.5:
        return "inflow", "long", "多头资金流入"
    if strength <= -1.5:
        return "inflow", "short", "空头资金流入"
    if strength >= 0.4:
        return "slight_in", "long", "资金小幅偏多"
    if strength <= -0.4:
        return "slight_in", "short", "资金小幅偏空"
    return "flat", "flat", "资金基本平衡"


def analyze_fundflow(bars: List[Dict]) -> Dict:
    """从日线计算 1/3/7 日资金流向。bars 需含 hold/close 字段, 按时间正序。"""
    valid = [b for b in bars if (b.get("close", 0) or 0) > 0]
    if len(valid) < 8:
        return {"available": False, "reason": "数据不足"}
    # 资金基数: 当前持仓金额(万元), 用于算强度% 做跨品种可比
    last = valid[-1]
    base_money = (last.get("hold", 0) or 0) * (last.get("close", 0) or 0) / 1e4
    if base_money <= 0:
        return {"available": False, "reason": "无持仓数据"}

    out = {"available": True, "base_money_wan": round(base_money, 1)}
    for d in (1, 3, 7):
        net = _period_net(valid, d)
        strength = net / base_money * 100
        tag, direction, label = _tag_of(net, base_money)
        out[f"d{d}"] = {
            "net_wan": round(net, 1),                       # 净额(万元), 正=多头占优, 负=空头占优
            "net_yi": round(net / 1e4, 3),                  # 净额(亿元)
            "strength": round(strength, 2),                  # 强度%(相对持仓金额), 跨品种可比
            "tag": tag, "direction": direction, "label": label,
        }
    # 7日为主周期的综合判断摘要
    d7 = out["d7"]
    out["summary"] = f"近7日{d7['label']}，净额 {d7['net_yi']:+.2f}亿（强度 {d7['strength']:+.1f}%）"
    return out


def fundflow_sort_value(ff: Dict, days: int = 7) -> float:
    """排序取值: 默认按 7 日净额(亿元); 用净额而非强度, 兼顾资金体量。"""
    if not ff or not ff.get("available"):
        return -999.0
    return ff.get(f"d{days}", {}).get("net_yi", 0.0) or 0.0
