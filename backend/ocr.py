"""服务端 OCR: RapidOCR 识别成交/平仓流水截图, 按坐标重建表格行."""
import re
from typing import Dict, List, Optional

_engine = None


def _get_engine():
    global _engine
    if _engine is None:
        from rapidocr_onnxruntime import RapidOCR
        _engine = RapidOCR()
    return _engine


# 合约+时长 合并token: "燃油27035:47" → 燃油2703 / 5:47
# 规则: 中文/字母后跟3-4位合约月份, 再跟 时:分
_MERGED = re.compile(r'^(.+?[\u4e00-\u9fa5A-Za-z])\s*(\d{3,4})\s*(\d{1,2}):(\d{2})$')
# 普通流水行: 合约 时长 盈亏1 盈亏2
_ROW = re.compile(
    r'^([^\s]{1,14})\s+(\d{1,2})[:：.](\d{1,2})\s+([+-]?\d[\d,\.]*)\s+([+-]?\d[\d,\.]*)\s*$')
# 合计行
_TOTAL = re.compile(r'(?:合|台|全|仝)\s*计\s*[（(]?(\d+)?[）)]?')


def _norm_num(s: str) -> Optional[float]:
    """归一化数字: 处理OCR丢负号/错位(如 '06-' → -6, '060' → 60)"""
    s = str(s).replace(',', '').replace('，', '').strip()
    if not s:
        return None
    neg = '-' in s
    digits = re.sub(r'[^0-9]', '', s)
    if not digits:
        return None
    v = float(digits)
    return -v if neg else v


def _is_num(s: str) -> bool:
    return bool(re.match(r'^[+-]?[\d,\.]+[\d-]$', s.strip())) and bool(re.search(r'\d', s))


def _split_symtime(tok: str):
    """拆分 '燃油27035:47' → ('燃油2703','5:47'); 已分离则原样返回"""
    tok = tok.strip()
    m = _MERGED.match(tok)
    if m:
        return m.group(1) + m.group(2), f"{m.group(3)}:{m.group(4)}"
    return tok, None


def extract_statement(image_path: str) -> Dict:
    """识别截图 → 结构化流水行"""
    engine = _get_engine()
    result, _ = engine(image_path)
    if not result:
        return {"rows": [], "total": None, "lines": []}

    items = []
    for box, text, conf in result:
        text = str(text).strip()
        if not text:
            continue
        ys = [p[1] for p in box]
        xs = [p[0] for p in box]
        items.append({
            "y": sum(ys) / len(ys),
            "x": min(xs),
            "h": max(ys) - min(ys),
            "text": text,
        })
    if not items:
        return {"rows": [], "total": None, "lines": []}

    # 按 y 坐标聚类成行(容差 = 行高60% 或 14px)
    items.sort(key=lambda it: it["y"])
    bands, cur = [], [items[0]]
    for it in items[1:]:
        tol = max(14, (cur[-1]["h"] + it["h"]) / 2 * 0.6)
        if it["y"] - cur[-1]["y"] <= tol:
            cur.append(it)
        else:
            bands.append(cur)
            cur = [it]
    bands.append(cur)

    # 每行按 x 排序拼接
    lines = []
    for band in bands:
        band.sort(key=lambda it: it["x"])
        lines.append(" ".join(it["text"] for it in band))

    # 解析
    rows: List[Dict] = []
    total = None
    for line in lines:
        if _TOTAL.search(line) and re.search(r'\d', line):
            nums = re.findall(r'[+-]?[\d,]+', line)
            total = {
                "count": int(nums[0]) if nums else None,
                "pnl": _norm_num(nums[1]) if len(nums) > 1 else None,
                "market": _norm_num(nums[2]) if len(nums) > 2 else None,
            }
            continue
        m = _ROW.match(line)
        if m:
            sym = m.group(1)
            if '.' not in sym:
                rows.append({
                    "symbol": sym,
                    "duration": f"{m.group(2)}:{m.group(3).zfill(2)}",
                    "pnl": _norm_num(m.group(4)),
                    "pnl_market": _norm_num(m.group(5)),
                    "has_pnl": True,
                })
            continue
        # 列式输出: "燃油27035:47 -500 -500" / "燃油27035:47" / "-500"
        toks = line.split()
        nums = [t for t in toks if _is_num(t)]
        texts = [t for t in toks if not _is_num(t)]
        if texts and len(nums) >= 2:
            sym, dur = _split_symtime(texts[0])
            if ('.' not in sym) and (dur or len(texts) >= 2):
                if not dur and len(texts) >= 2:
                    dur = texts[1]
                rows.append({
                    "symbol": sym,
                    "duration": dur or "",
                    "pnl": _norm_num(nums[0]),
                    "pnl_market": _norm_num(nums[1]),
                    "has_pnl": True,
                })
            continue
        if texts and not nums:
            sym, dur = _split_symtime(texts[0])
            if dur and '.' not in sym:
                rows.append({
                    "symbol": sym, "duration": dur,
                    "pnl": None, "pnl_market": None, "has_pnl": False,
                })
    return {"rows": rows, "total": total, "lines": lines}
