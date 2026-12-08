"""Inventory recognition and batch calculation for the mill."""
from dataclasses import dataclass
import math
import re
import time

MIN_CONFIDENCE = 0.90


def batch_quantity(stock, reserve, capacity):
    if any(type(n) is not int or n < 0 for n in (stock, reserve, capacity)):
        raise ValueError("库存、保留数量及单批上限必须为非负整数")
    if capacity == 0:
        raise ValueError("请填写实际单批上限")
    return min(capacity, max(0, stock-reserve))


def parse_stock(text, confidence):
    if not math.isfinite(confidence) or not MIN_CONFIDENCE <= confidence <= 1:
        return None
    text = text.strip()
    if not re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)", text):
        return None
    digits = text.replace(",", "")
    if len(digits) > 10:
        return None
    return int(digits)


@dataclass(frozen=True)
class StockReading:
    text: str
    confidence: float
    stock: int | None
    elapsed_ms: float


class StockOCR:
    def __init__(self):
        self.engine = None

    def read(self, pixels):
        start = time.perf_counter()
        if self.engine is None:
            from rapidocr_onnxruntime import RapidOCR
            self.engine = RapidOCR()
        result, _ = self.engine(pixels, use_det=False, use_cls=False, use_rec=True)
        if not result or len(result) != 1:
            return StockReading("", 0.0, None, (time.perf_counter()-start)*1000)
        text, confidence = result[0]
        text, confidence = str(text), float(confidence)
        stock = parse_stock(text, confidence)
        return StockReading(text, confidence, stock, (time.perf_counter()-start)*1000)
