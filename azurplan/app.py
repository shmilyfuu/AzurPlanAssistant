import logging
from pathlib import Path
import time
from datetime import datetime

from PySide6.QtCore import Qt, QTimer, Signal, QPoint
from PySide6.QtGui import QImage, QPixmap, QPainter, QPen, QColor
from PySide6.QtWidgets import (
    QApplication, QWidget, QLabel, QPushButton, QComboBox, QVBoxLayout,
    QHBoxLayout, QPlainTextEdit, QMessageBox, QSpinBox,
)

from . import __version__
from .capture import WGCCapture, MSSCapture
from .windows import game_windows, validate_window, foreground, click
from .maa_input import MaaSession

ROOT = Path(__file__).resolve().parents[1]


class Preview(QWidget):
    picked = Signal(int, int)

    def __init__(self):
        super().__init__()
        self.setMinimumSize(480, 270)
        self.image = QPixmap()
        self.point = None
        self.area = None

    def set_pixels(self, pixels):
        h, w = pixels.shape[:2]
        image = QImage(pixels.data, w, h, pixels.strides[0], QImage.Format.Format_BGR888)
        self.image = QPixmap.fromImage(image.copy())
        self.update()

    def clear(self):
        self.image = QPixmap()
        self.point = None
        self.area = None
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#17191d"))
        self.area = None
        if self.image.isNull():
            p.setPen(QColor("#aab0ba"))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "连接游戏窗口后显示截图")
            return
        scaled = self.image.scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                   Qt.TransformationMode.SmoothTransformation)
        ox = (self.width() - scaled.width()) // 2
        oy = (self.height() - scaled.height()) // 2
        self.area = (ox, oy, scaled.width(), scaled.height())
        p.drawPixmap(ox, oy, scaled)
        if self.point is not None:
            x = ox + round(self.point[0] * scaled.width() / self.image.width())
            y = oy + round(self.point[1] * scaled.height() / self.image.height())
            p.setPen(QPen(QColor("#ffda55"), 2))
            p.drawLine(x-10, y, x+10, y)
            p.drawLine(x, y-10, x, y+10)

    def mousePressEvent(self, event):
        if self.area is None or event.button() != Qt.MouseButton.LeftButton:
            return
        ox, oy, w, h = self.area
        px, py = event.position().x()-ox, event.position().y()-oy
        if 0 <= px < w and 0 <= py < h:
            self.picked.emit(int(px*self.image.width()/w), int(py*self.image.height()/h))


class App(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"AzurPlanAssistant {__version__} | 交互测试（管理员）")
        self.resize(980, 800)
        self.capture = None
        self.target = None
        self.snapshot = None
        self.point = None
        self.point_size = None
        self.pending = None
        self.maa = MaaSession()
        self.last_test = None
        self.after_test = None
        self.last_status = None
        self.preview = Preview()
        self.preview.picked.connect(self.pick)
        self.windows = QComboBox()
        self.backend = QComboBox()
        self.backend.addItems(["WGC", "MSS"])
        self.mode = QComboBox()
        self.mode.addItem("PostMessage（纯窗口消息）", "post")
        self.mode.addItem("混合点击（真实鼠标 + 消息）", "hybrid")
        self.mode.addItem("前台点击（真实鼠标事件）", "foreground")
        self.mode.addItem("Maa AnchoredTouch（合成触控）", "maa_touch")
        self.mode.addItem("Maa PostMessageWithWindowPos", "maa_post_window")
        self.mode.addItem("Maa SendMessageWithWindowPos", "maa_send_window")
        self.mode.addItem("Maa SendMessage", "maa_send")
        self.delay = QSpinBox()
        self.delay.setRange(1, 15)
        self.delay.setValue(3)
        self.delay.setSuffix(" 秒")
        self.hold = QSpinBox()
        self.hold.setRange(1, 500)
        self.hold.setValue(50)
        self.hold.setSuffix(" ms")
        self.status = QLabel("等待连接")
        self.coords = QLabel("点击预览选择坐标")
        self.logs = QPlainTextEdit()
        self.logs.setReadOnly(True)
        self.logs.setMaximumHeight(180)
        self.logs.document().setMaximumBlockCount(500)
        self.refresh_button = QPushButton("刷新窗口")
        self.connect_button = QPushButton("连接")
        self.test_button = QPushButton("延时点击一次")
        self.cancel_button = QPushButton("取消")
        self.save_button = QPushButton("保存截图")
        self.success_button = QPushButton("本次成功")
        self.failure_button = QPushButton("本次失败")
        self.success_button.setEnabled(False)
        self.failure_button.setEnabled(False)
        self.success_button.clicked.connect(lambda: self.mark_result("成功"))
        self.failure_button.clicked.connect(lambda: self.mark_result("失败"))
        self.refresh_button.clicked.connect(self.refresh)
        self.connect_button.clicked.connect(self.connect_capture)
        self.test_button.clicked.connect(self.schedule)
        self.cancel_button.clicked.connect(self.cancel)
        self.save_button.clicked.connect(self.save)
        self.windows.currentIndexChanged.connect(self.disconnect_capture)
        self.backend.currentIndexChanged.connect(self.disconnect_capture)
        self.mode.currentIndexChanged.connect(self.mode_changed)
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        for widget in (self.windows, self.refresh_button, self.backend, self.connect_button):
            top.addWidget(widget, 1 if widget is self.windows else 0)
        layout.addLayout(top)
        layout.addWidget(self.status)
        layout.addWidget(self.preview, 1)
        layout.addWidget(self.coords)
        options = QHBoxLayout()
        for widget in (self.mode, QLabel("延时"), self.delay, QLabel("按下"), self.hold,
                       self.test_button, self.cancel_button, self.save_button):
            options.addWidget(widget)
        layout.addLayout(options)
        results = QHBoxLayout()
        results.addWidget(self.success_button)
        results.addWidget(self.failure_button)
        layout.addLayout(results)
        layout.addWidget(self.logs)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(250)
        self.refresh()

    def log(self, message):
        self.logs.appendPlainText(f"{datetime.now():%H:%M:%S}  {message}")
        logging.info(message)

    def refresh(self):
        self.disconnect_capture()
        self.windows.clear()
        for hwnd, pid, title in game_windows():
            self.windows.addItem(f"{title} | HWND {hwnd:#x} | PID {pid}", (hwnd, pid))
        if self.windows.count() == 0:
            self.log("未发现蓝色星原游戏窗口，请先进入游戏")
        else:
            self.log(f"找到 {self.windows.count()} 个游戏窗口")

    def mode_changed(self, *_):
        self.cancel()
        self.maa.close()

    def disconnect_capture(self, *_):
        self.cancel()
        self.maa.close()
        self.after_test = None
        self.clear_result()
        if self.capture is not None:
            try:
                self.capture.close()
            except Exception as exc:
                self.log(f"停止截图：{exc}")
        self.capture = None
        self.target = None
        self.snapshot = None
        self.point = None
        self.point_size = None
        self.preview.clear()
        self.coords.setText("点击预览选择坐标")
        self.status.setText("等待连接")

    def connect_capture(self):
        self.disconnect_capture()
        data = self.windows.currentData()
        if data is None:
            return
        hwnd, pid = data
        try:
            validate_window(hwnd, pid)
            cls = WGCCapture if self.backend.currentText() == "WGC" else MSSCapture
            self.capture = cls(hwnd, pid)
            self.target = hwnd, pid
            self.log(f"连接 {self.backend.currentText()}，HWND={hwnd:#x}")
            if isinstance(self.capture, WGCCapture):
                self.log(f"WGC 描边设置请求：{self.capture.border_request}（实际显示由 Windows 决定）")
        except Exception as exc:
            self.log(f"连接失败：{exc}")

    def poll(self):
        if self.capture is not None:
            try:
                hwnd, pid = self.target
                validate_window(hwnd, pid)
                snap = self.capture.snapshot()
                if snap is None:
                    self.status.setText("等待第一帧")
                else:
                    h, w = snap.pixels.shape[:2]
                    if snap is not self.snapshot:
                        if self.point_size is not None and self.point_size != (w, h):
                            self.cancel()
                            self.point = self.point_size = None
                            self.preview.point = None
                            self.coords.setText("窗口尺寸变化，请重新取点")
                        self.preview.set_pixels(snap.pixels)
                        self.snapshot = snap
                    age = time.monotonic()-snap.timestamp
                    focus = "前台" if foreground(hwnd) else "后台"
                    self.status.setText(f"{self.backend.currentText()} | {w} × {h} | {focus} | 帧龄 {age:.1f}s")
                self.last_status = None
            except Exception as exc:
                message = str(exc)
                self.status.setText(message)
                if self.last_status != message:
                    self.log(message)
                    self.last_status = message
        if self.after_test is not None:
            test_id, deadline, sent = self.after_test
            if time.monotonic() >= deadline:
                self.after_test = None
                self.save_test_frame(test_id, "after", newer_than=sent)
        if self.pending is not None:
            deadline, target, point, size, mode, hold = self.pending
            remaining = deadline - time.monotonic()
            if remaining > 0:
                self.test_button.setText(f"{remaining:.1f}s 后点击")
            else:
                self.pending = None
                self.test_button.setText("延时点击一次")
                test_id = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
                self.last_test = test_id
                self.success_button.setEnabled(True)
                self.failure_button.setEnabled(True)
                self.log(f"测试 {test_id}：{mode} 坐标={point} 按下={hold*1000:.0f}ms")
                self.save_test_frame(test_id, "before")
                try:
                    before = foreground(target[0])
                    if mode.startswith("maa_"):
                        detail = self.maa.click(*target, point, size, mode, hold)
                    else:
                        detail = click(*target, point, size, mode, hold)
                    self.log(detail)
                    self.log(f"测试 {test_id}：输入已完成，前台 {before} → {foreground(target[0])}，等待标记实际结果")
                except Exception as exc:
                    self.log(f"测试 {test_id}：输入失败：{exc}")
                    logging.exception("输入测试异常")
                finally:
                    sent = time.monotonic()
                    self.after_test = (test_id, sent+1.0, sent)

    def pick(self, x, y):
        if self.snapshot is None:
            return
        self.cancel()
        h, w = self.snapshot.pixels.shape[:2]
        self.point, self.point_size = (x, y), (w, h)
        self.preview.point = self.point
        self.preview.update()
        self.coords.setText(f"客户区坐标：{x}, {y} | {w} × {h}")
        self.log(f"取点 {x}, {y}")

    def schedule(self):
        if self.after_test is not None:
            self.log("等待本次点击后截图")
            return
        if self.target is None or self.point is None:
            self.log("请连接窗口并在截图上取点")
            return
        self.cancel()
        self.clear_result()
        self.pending = (time.monotonic()+self.delay.value(), self.target,
                        self.point, self.point_size, self.mode.currentData(),
                        self.hold.value()/1000)
        self.log(f"{self.mode.currentText()}：{self.delay.value()} 秒后执行一次，期间可切换前台")

    def cancel(self):
        if self.pending is not None:
            self.pending = None
            self.test_button.setText("延时点击一次")
            self.log("已取消待执行点击")

    def clear_result(self):
        if self.last_test is not None:
            self.log(f"测试 {self.last_test}：未标记实际结果")
            self.last_test = None
        self.success_button.setEnabled(False)
        self.failure_button.setEnabled(False)

    def mark_result(self, result):
        if self.last_test is None:
            return
        self.log(f"测试 {self.last_test}：实际结果={result}")
        self.last_test = None
        self.success_button.setEnabled(False)
        self.failure_button.setEnabled(False)

    def save_test_frame(self, test_id, phase, newer_than=None):
        snap = self.snapshot
        if snap is None or (newer_than is not None and snap.timestamp <= newer_than):
            self.log(f"测试 {test_id}：{phase} 无新截图")
            return
        folder = ROOT / "diagnostics" / "tests" / test_id
        folder.mkdir(parents=True, exist_ok=True)
        pixels = snap.pixels
        h, w = pixels.shape[:2]
        image = QImage(pixels.data, w, h, pixels.strides[0], QImage.Format.Format_BGR888)
        path = folder / f"{phase}.png"
        if image.save(str(path)):
            self.log(f"测试 {test_id}：{phase} 已保存，帧龄={time.monotonic()-snap.timestamp:.2f}s")
        else:
            self.log(f"测试 {test_id}：{phase} 保存失败")

    def save(self):
        if self.snapshot is None:
            self.log("暂无截图")
            return
        folder = ROOT / "diagnostics"
        folder.mkdir(exist_ok=True)
        path = folder / f"frame-{datetime.now():%Y%m%d-%H%M%S-%f}.png"
        pixels = self.snapshot.pixels
        h, w = pixels.shape[:2]
        image = QImage(pixels.data, w, h, pixels.strides[0], QImage.Format.Format_BGR888)
        if image.save(str(path)):
            self.log(f"截图已保存：{path}")
        else:
            self.log("截图保存失败")

    def closeEvent(self, event):
        self.disconnect_capture()
        event.accept()


def main():
    folder = ROOT / "diagnostics"
    folder.mkdir(exist_ok=True)
    logging.basicConfig(filename=folder / "interaction.log", encoding="utf-8",
                        level=logging.INFO, format="%(asctime)s %(message)s")
    app = QApplication([])
    window = App()
    window.log("当前进程以管理员权限运行")
    window.show()
    return app.exec()
