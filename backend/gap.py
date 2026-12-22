"""
缝隙动能 (Gap Energy) —— 休市后的重新定价力度

为什么这样做
-----------
原始想法是"休市期间跳空幅度 vs 前一段幅度, 方向不一致取负, 再做 7 日平滑"。
思路方向是对的, 但有 4 个必须在数学上修正的地方:

1. 量纲不可比: 15 分钟的小节休息与 75 分钟的前段, 幅度天然不同。必须用前段自身的
   波动幅度(5 分钟收益标准差 x sqrt(根数))做分母, 得到无量纲的"相对幅度"。
2. 硬性正负号会产生大量噪声: 前段横盘时"方向"没有意义。改用连续方向强度
   tanh(pre_ret / 前段应有波动), 横盘自然趋近 0, 平滑过渡。
3. 只看跳空会失效: 螺纹钢等连续交易品种, 夜盘/午休开盘价经常等于前收(跳空 0.000%),
   信号恒为 0。所以主指标改为"缝隙后首根 5 分钟 K 的净位移", 既包含跳空, 也包含
   开盘第一波冲刺 —— 这正是"跟进力度/诱骗"真正发生的地方。跳空值单独保留。
4. 平滑不能消灭力度: 7 日平均会让 +20 与 -20 相抵为 0, 但那是"反复拉锯", 力度很大。
   因此同时输出 net(带符号, 反映持续倾向) 与 power(|值| 的平滑, 反映力度), 用四象限判读:
        power 低            -> 无信息
        power 高 + net 正   -> 盘后跟进强
        power 高 + net 负   -> 持续反向, 变盘
        power 高 + net 近 0 -> 反复拉锯 = 典型"开盘诱骗"

5. 量能必须参与: 缝隙后是否放量, 决定这个位移有没有资金背书。基准用前段均量, 避免
   夜盘量与日盘量量级差异。
"""

import math
import time
from typing import Dict, List, Optional

import akshare as ak
import pandas as pd

_cache: Dict[str, tuple] = {}


def _cached(key: str, ttl: int, fn):
    now = time.time()
    if key in _cache:
        ts, val = _cache[key]
        if now - ts < ttl:
            return val
    val = fn()
    _cache[key] = (now, val)
    return val


def _load_5m(symbol: str) -> Optional[pd.DataFrame]:
    def fetch():
        df = ak.futures_zh_minute_sina(symbol=symbol, period="5")
        if df is None or len(df) == 0:
            return None
        df = df.copy()
        df["datetime"] = pd.to_datetime(df["datetime"])
        for c in ("open", "high", "low", "close", "volume"):
            df[c] = pd.to_numeric(df[c], errors="coerce")
        df = df.dropna(subset=["close"]).sort_values("datetime").reset_index(drop=True)
        return df if len(df) >= 60 else None

    try:
        return _cached(f"5m_{symbol}", 300, fetch)
    except Exception:
        return None


def _classify(prev_ts, next_ts) -> Optional[str]:
    if next_ts.date() != prev_ts.date():
        return "early"                                   # 隔夜
    if prev_ts.hour <= 8 and next_ts.hour >= 9:
        return "early"                                   # 凌晨盘(黄金/原油) -> 早盘, 同一日历日
    if prev_ts.hour == 10 and prev_ts.minute <= 20:
        return "mid"                                     # 10:15-10:30 小节休息
    if prev_ts.hour == 11:
        return "mid"                                     # 11:30-13:30 午休
    if prev_ts.hour == 15:
        return "late"                                    # 15:00 -> 21:00 夜盘
    if prev_ts.hour == 14 and prev_ts.minute >= 50:
        return "late"
    return None


def _extract_gaps(df: pd.DataFrame) -> List[Dict]:
    out: List[Dict] = []
    start = 0
    ts = df["datetime"]

    for i in range(1, len(df)):
        if (ts.iloc[i] - ts.iloc[i - 1]).total_seconds() / 60 <= 20:
            continue
        kind = _classify(ts.iloc[i - 1], ts.iloc[i])
        seg = df.iloc[start:i]
        if kind is None or len(seg) < 3:
            start = i
            continue
        if i + 1 >= len(df):
            break

        pre_close = float(df.iloc[i - 1]["close"])
        post_open = float(df.iloc[i]["open"]) or float(df.iloc[i]["close"])
        first_close = float(df.iloc[i]["close"])
        if pre_close <= 0 or first_close <= 0:
            start = i
            continue

        open_gap = (post_open / pre_close - 1) * 100        # 纯跳空
        repricing = (first_close / pre_close - 1) * 100     # 首 5 分钟净位移(主指标)
        pre_ret = (pre_close / float(seg.iloc[0]["open"]) - 1) * 100

        seg_ret = seg["close"].pct_change().dropna() * 100
        sigma5 = float(seg_ret.std()) if len(seg_ret) >= 3 else 0.0
        if not math.isfinite(sigma5) or sigma5 <= 0:
            sigma5 = 0.05
        sigma_seg = max(sigma5 * math.sqrt(max(1, len(seg))), 1e-6)

        dir_score = math.tanh(pre_ret / sigma_seg)          # 连续方向强度 -1..1
        base = max(abs(pre_ret), sigma_seg * 0.35, 0.03)
        amp = min(abs(repricing) / base, 2.0)

        # 量能: 缝隙后 3 根 vs 前段均量(同量级可比)
        post_vol = float(df.iloc[i:i + 3]["volume"].sum())
        base_vol = float(seg["volume"].mean() or 0) * 3
        vr = post_vol / base_vol if base_vol > 0 else 1.0
        vr = max(0.3, min(vr, 3.0))
        vol_factor = 0.6 + 0.4 * min(vr, 2.2)

        energy = dir_score * (1 if repricing >= 0 else -1) * amp * vol_factor * 20
        energy = max(-50.0, min(50.0, energy))

        same_dir = None if abs(dir_score) < 0.15 else ((repricing >= 0) == (pre_ret >= 0))

        after = df.iloc[i:i + 6]
        filled = None
        if abs(open_gap) >= 0.02:
            filled = bool((after["low"] <= pre_close).any()) if open_gap > 0 else bool((after["high"] >= pre_close).any())

        out.append({
            "date": ts.iloc[i].strftime("%Y-%m-%d"),
            "time": ts.iloc[i - 1].strftime("%H:%M") + "→" + ts.iloc[i].strftime("%H:%M"),
            "kind": kind,
            "open_gap": round(open_gap, 3),
            "repricing": round(repricing, 3),
            "pre_ret": round(pre_ret, 3),
            "seg_min": int(len(seg) * 5),
            "dir_score": round(dir_score, 2),
            "amp": round(amp, 2),
            "vol_ratio": round(vr, 2),
            "energy": round(energy, 1),
            "same_dir": same_dir,
            "filled": filled,
        })
        start = i
    return out


def _sma(vals: List[Optional[float]], win: int = 7) -> List[Optional[float]]:
    res, buf = [], []
    for v in vals:
        if v is None:
            res.append(None)
            continue
        buf.append(v)
        if len(buf) > win:
            buf.pop(0)
        res.append(round(sum(buf) / len(buf), 1))
    return res


def analyze_gap_energy(symbol: str, name: str = "", days: int = 16) -> Dict:
    df = _load_5m(symbol)
    if df is None and symbol and symbol[-1].isdigit():
        prod = "".join(ch for ch in symbol if ch.isalpha())
        if prod:
            df = _load_5m(prod + "0")
    if df is None:
        return {"available": False, "reason": "暂无 5 分钟数据(新浪分钟线仅覆盖近期约 3 周)"}

    gaps = _extract_gaps(df)
    if len(gaps) < 10:
        return {"available": False, "reason": "有效缝隙样本不足"}

    by_day: Dict[str, Dict[str, List[Dict]]] = {}
    for g in gaps:
        by_day.setdefault(g["date"], {}).setdefault(g["kind"], []).append(g)

    series: List[Dict] = []
    for date in sorted(by_day):
        row: Dict = {"date": date}
        detail = {}
        for k in ("early", "mid", "late"):
            items = by_day[date].get(k) or []
            row[k] = round(sum(x["energy"] for x in items) / len(items), 1) if items else None
            if items:
                detail[k] = [{"time": x["time"], "gap": x["open_gap"], "rep": x["repricing"],
                              "pre": x["pre_ret"], "e": x["energy"], "vr": x["vol_ratio"],
                              "fill": x["filled"]} for x in items]
        row["detail"] = detail
        w = {"early": 0.4, "mid": 0.2, "late": 0.4}
        tot = sum(w[k] for k in w if row[k] is not None)
        row["composite"] = (round(sum(w[k] * row[k] for k in w if row[k] is not None) / tot, 1)
                            if tot else None)

        day_gaps = [g for k in ("early", "mid", "late") for g in by_day[date].get(k, [])]
        valid = [g for g in day_gaps if g["same_dir"] is not None]
        rev = [g for g in valid if g["same_dir"] is False]
        filled = [g for g in valid if g["filled"]]
        row["reverse_ratio"] = round(len(rev) / len(valid) * 100, 1) if valid else None
        row["fill_rate"] = round(len(filled) / len(valid) * 100, 1) if valid else None
        series.append(row)

    series = series[-days:]
    fields = ("early", "mid", "late")
    for k in fields:
        sm = _sma([r[k] for r in series], 7)
        for i, r in enumerate(series):
            r[k + "_smooth"] = sm[i]
    net = _sma([r["composite"] for r in series], 7)
    power = _sma([abs(r["composite"]) if r["composite"] is not None else None for r in series], 7)
    for i, r in enumerate(series):
        r["net_smooth"] = net[i]
        r["power_smooth"] = power[i]

    complete = [r for r in series if r.get("mid") is not None and r.get("late") is not None]
    last = complete[-1] if complete else series[-1]
    net_v = last.get("net_smooth")
    pw_v = last.get("power_smooth") or 0

    if pw_v < 8:
        label, tone = "无信息", "neutral"
        reading = ("休市缝隙的方向与力度都很弱, 盘后没有明显的资金表态。"
                   "这种状态下开盘缺口参考价值低, 应以盘中结构(结构突破/背驰)为主。")
    elif net_v is not None and net_v >= max(5, pw_v * 0.4):
        label, tone = "盘后跟进强", "bull"
        reading = ("缝隙后的重新定价多数与前段同向, 且有量能配合, 说明盘后资金在延续日内方向。"
                   "这种状态下开盘缺口多为真突破, 顺势胜率更高; 但缺口过大时不宜追第一笔。")
    elif net_v is not None and net_v <= -max(5, pw_v * 0.4):
        label, tone = "持续反向·变盘", "bear"
        reading = ("缝隙后的重新定价持续与前段反向, 且回补比例偏高, 是典型的\"开盘诱骗\":"
                   "缺口多由情绪或流动性驱动, 开盘后容易被反向打回。"
                   "宜等缺口回补、或前 30 分钟区间确立后再动, 不做开盘第一波。")
    else:
        label, tone = "反复拉锯·诱骗", "warn"
        reading = ("力度不小但方向来回抵消: 今天同向、明天反向。这是最典型的诱骗环境——"
                   "任何开盘缺口都缺乏持续性, 追单容易两头挨打。"
                   "此时只做\"缺口失败后的反向\"或干脆等盘中结构, 不要预判盘后方向。")

    recent = series[-7:]
    valid_c = [r["composite"] for r in recent if r.get("composite") is not None]
    avg_abs = round(sum(abs(x) for x in valid_c) / len(valid_c), 1) if valid_c else 0
    rr = [r["reverse_ratio"] for r in recent if r.get("reverse_ratio") is not None]
    fr = [r["fill_rate"] for r in recent if r.get("fill_rate") is not None]
    trap = round((sum(rr) / len(rr)) * (0.5 + 0.5 * (sum(fr) / len(fr) / 100)), 0) if rr and fr else None

    return {
        "available": True,
        "symbol": symbol,
        "name": name,
        "series": series,
        "latest": {
            "date": last["date"],
            "early": last.get("early_smooth"),
            "mid": last.get("mid_smooth"),
            "late": last.get("late_smooth"),
            "net": net_v,
            "power": pw_v,
        },
        "label": label,
        "tone": tone,
        "reading": reading,
        "stats": {
            "days": len(series),
            "avg_abs": avg_abs,
            "trap": trap,
            "reverse_ratio": round(sum(rr) / len(rr), 1) if rr else None,
            "fill_rate": round(sum(fr) / len(fr), 1) if fr else None,
            "last_date": last["date"],
        },
        "note": "5分钟线(新浪仅近约3周); 能量 -50~+50, 正=休市后延续前段方向, 负=反向(变盘); power=|能量|平滑, 衡量力度",
    }
