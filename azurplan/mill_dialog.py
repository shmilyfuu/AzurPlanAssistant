"""Mill inventory recognition diagnostic panel."""
from dataclasses import asdict
from datetime import datetime
import json
from pathlib import Path
from threading import Thread
import time

from PySide6.QtCore import Signal
from PySide6.QtGui import QImage
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QPushButton, QSpinBox, QVBoxLayout,
)

from .mill import StockOCR, batch_quantity


ROOT = Path(__file__).resolve().parents[1]


def save_pixels(pixels, path):
    h, w = pixels.shape[:2]
    image = QImage(pixels.data, w, h, pixels.strides[0], QImage.Format.Format_BGR888)
    if not image.save(str(path)):
        raise RuntimeError(f"截图保存失败：{path}")


class MillDialog(QDialog):
    finished_reading = Signal(object, str)

    def __init__(self, parent, preview_class, capture):
        super().__init__(parent)
        self.setWindowTitle("磨坊 · 库存识别")
        self.resize(940, 680)
        self.capture = capture
        self.ocr = StockOCR()
        self.frame = None
        self.first_corner = None
        self.roi = None
        self.reading = None
        self.busy = False
        self.preview = preview_class()
        self.preview.picked.connect(self.pick_corner)
        self.region_label = QLabel("点击库存数字区域的两个对角")
        self.result_label = QLabel("库存：—")
        self.batch_label = QLabel("本批加工量：—")
        self.reserve = QSpinBox()
        self.reserve.setRange(0, 2_147_483_647)
        self.capacity = QSpinBox()
        self.capacity.setRange(0, 2_147_483_647)
        self.capacity.setSpecialValueText("待填写")
        self.refresh_button = QPushButton("刷新画面")
        self.reset_button = QPushButton("重新选区")
        self.read_button = QPushButton("识别库存")
        self.read_button.setEnabled(False)
        self.refresh_button.clicked.connect(self.refresh)
        self.reset_button.clicked.connect(self.reset_region)
        self.read_button.clicked.connect(self.read_stock)
        self.reserve.valueChanged.connect(self.update_batch)
        self.capacity.valueChanged.connect(self.update_batch)
        self.finished_reading.connect(self.finish_reading)
        layout = QVBoxLayout(self)
        layout.addWidget(self.preview, 1)
        layout.addWidget(self.region_label)
        controls = QHBoxLayout()
        for widget in (self.refresh_button, self.reset_button, self.read_button,
                       QLabel("保留原料"), self.reserve, QLabel("单批上限"), self.capacity):
            controls.addWidget(widget)
        layout.addLayout(controls)
        layout.addWidget(self.result_label)
        layout.addWidget(self.batch_label)
        self.refresh()

    def refresh(self):
        if self.busy:
            return
        try:
            snap = self.capture.snapshot()
            if snap is None or time.monotonic()-snap.timestamp > 3:
                raise RuntimeError("请等待有效游戏画面")
            pixels = snap.pixels.copy()
        except Exception as exc:
            self.frame = None
            self.reset_region()
            self.preview.clear()
            self.region_label.setText(str(exc))
            return
        changed = self.frame is None or self.frame.shape != pixels.shape
        self.frame = pixels
        self.preview.set_pixels(pixels)
        self.reading = None
        self.result_label.setText("库存：—")
        self.update_batch()
        if changed:
            self.reset_region()

    def reset_region(self):
        if self.busy:
            return
        self.first_corner = None
        self.roi = None
        self.reading = None
        self.preview.point = None
        self.preview.selection = None
        self.preview.update()
        self.region_label.setText("点击库存数字区域的两个对角")
        self.result_label.setText("库存：—")
        self.read_button.setEnabled(False)
        self.update_batch()

    def pick_corner(self, x, y):
        if self.busy or self.frame is None:
            return
        if self.first_corner is None:
            self.reset_region()
            self.first_corner = (x, y)
            self.preview.point = (x, y)
            self.preview.update()
            self.region_label.setText("请选择另一个对角")
            return
        ax, ay = self.first_corner
        self.first_corner = None
        x0, x1 = sorted((ax, x))
        y0, y1 = sorted((ay, y))
        x1 += 1
        y1 += 1
        if x1-x0 < 4 or y1-y0 < 4:
            self.reset_region()
            self.region_label.setText("选区过小，请重新选择")
            return
        self.roi = (x0, y0, x1, y1)
        self.preview.point = None
        self.preview.selection = self.roi
        self.preview.update()
        self.region_label.setText(f"库存选区：({x0}, {y0}) — ({x1}, {y1})")
        self.read_button.setEnabled(True)

    def read_stock(self):
        if self.busy or self.roi is None or self.frame is None:
            return
        x0, y0, x1, y1 = self.roi
        frame = self.frame
        crop = frame[y0:y1, x0:x1].copy()
        folder = ROOT / "diagnostics" / "mill" / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        try:
            folder.mkdir(parents=True, exist_ok=False)
            save_pixels(frame, folder / "frame.png")
            save_pixels(crop, folder / "stock.png")
        except Exception as exc:
            self.result_label.setText(str(exc))
            return
        self.busy = True
        self.reading = None
        self.update_batch()
        for widget in (self.refresh_button, self.reset_button, self.read_button,
                       self.reserve, self.capacity):
            widget.setEnabled(False)
        self.result_label.setText("正在识别库存…")
        metadata = {"roi": list(self.roi), "frame_size": [frame.shape[1], frame.shape[0]],
                    "reserve": self.reserve.value(), "capacity": self.capacity.value()}
        Thread(target=self._read, args=(crop, folder, metadata),
               name="Mill OCR", daemon=True).start()

    def _read(self, crop, folder, metadata):
        reading = None
        error = ""
        try:
            reading = self.ocr.read(crop)
            metadata["reading"] = asdict(reading)
            if reading.stock is not None and metadata["capacity"] > 0:
                metadata["batch"] = batch_quantity(reading.stock, metadata["reserve"], metadata["capacity"])
        except Exception as exc:
            error = str(exc)
            metadata["error"] = error
        try:
            (folder / "result.json").write_text(
                json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError as exc:
            error = f"{error}; {exc}" if error else str(exc)
        self.finished_reading.emit(reading, f"{error} | {folder}" if error else str(folder))

    def finish_reading(self, reading, detail):
        self.busy = False
        for widget in (self.refresh_button, self.reset_button, self.read_button,
                       self.reserve, self.capacity):
            widget.setEnabled(True)
        self.reading = reading
        if reading is None:
            self.result_label.setText("库存识别失败")
        elif reading.stock is None:
            self.result_label.setText(f"库存待确认：{reading.text!r} | 置信度 {reading.confidence:.1%} | {reading.elapsed_ms:.0f}ms")
        else:
            self.result_label.setText(f"库存：{reading.stock} | OCR {reading.confidence:.1%} | {reading.elapsed_ms:.0f}ms")
        self.parent().log(f"磨坊识别：{self.result_label.text()} | {detail}")
        self.update_batch()

    def update_batch(self, *_):
        if self.reading is None or self.reading.stock is None or self.capacity.value() == 0:
            self.batch_label.setText("本批加工量：—")
            return
        quantity = batch_quantity(self.reading.stock, self.reserve.value(), self.capacity.value())
        self.batch_label.setText(f"本批加工量：{quantity} | 预计剩余：{self.reading.stock-quantity}")

    def reject(self):
        if not self.busy:
            super().reject()

    def closeEvent(self, event):
        if self.busy:
            event.ignore()
        else:
            super().closeEvent(event)
