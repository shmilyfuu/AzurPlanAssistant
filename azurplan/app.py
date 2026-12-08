import logging
from pathlib import Path
import time
from datetime import datetime
from threading import Thread

from PySide6.QtCore import Qt, QTimer, Signal, QPoint, QSettings
from PySide6.QtGui import QImage, QPixmap, QPainter, QPen, QColor
from PySide6.QtWidgets import (
    QApplication, QWidget, QLabel, QPushButton, QComboBox, QVBoxLayout,
    QHBoxLayout, QPlainTextEdit, QMessageBox, QSpinBox, QLineEdit, QCheckBox, QInputDialog,
)

from . import __version__
from .capture import WGCCapture, MSSCapture
from .windows import game_windows, validate_window, foreground, click
from .maa_input import MaaSession
from .adb_input import ADBCapture, find_adb, connect_device, list_displays
from .adb_server import AdbServer
from .local_settings import load_settings, save_settings, choose_display
from .adb_discovery import discover_devices, query_game_displays
from .nemu_ipc import NemuCapture
from .input_diagnostics import collect_input_state
from .mill_dialog import MillDialog

ROOT = Path(__file__).resolve().parents[1]


class Preview(QWidget):
    picked = Signal(int, int)

    def __init__(self):
        super().__init__()
        self.setMinimumSize(480, 270)
        self.image = QPixmap()
        self.point = None
        self.selection = None
        self.area = None

    def set_pixels(self, pixels):
        h, w = pixels.shape[:2]
        image = QImage(pixels.data, w, h, pixels.strides[0], QImage.Format.Format_BGR888)
        self.image = QPixmap.fromImage(image.copy())
        self.update()

    def clear(self):
        self.image = QPixmap()
        self.point = None
        self.selection = None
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
        if self.selection is not None:
            x0, y0, x1, y1 = self.selection
            sx = scaled.width()/self.image.width()
            sy = scaled.height()/self.image.height()
            p.setPen(QPen(QColor("#ffda55"), 2))
            p.drawRect(ox+round(x0*sx), oy+round(y0*sy),
                       max(1, round((x1-x0)*sx)), max(1, round((y1-y0)*sy)))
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
    diagnostic_done = Signal(str, str)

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
        self.last_test_metadata = None
        self.diagnostic_busy = False
        self.diagnostic_done.connect(self.finish_input_diagnostics)
        self.after_test = None
        self.last_status = None
        self.adb_response = None
        self.last_capture_format = None
        self.preview = Preview()
        self.preview.picked.connect(self.pick)
        self.windows = QComboBox()
        self.backend = QComboBox()
        self.backend.addItems(["ADB", "MuMu IPC", "WGC", "MSS"])
        self.legacy_settings = QSettings("AzurPlanAssistant", "AzurPlanAssistant")
        self.settings_error = None
        try:
            self.settings = load_settings()
        except (OSError, ValueError) as exc:
            self.settings = {}
            self.settings_error = str(exc)
        self.adb_session = None
        self.adb_server = None
        address = self.settings.get("adb_address") or self.legacy_settings.value(
            "adb/address", "127.0.0.1:16384", type=str)
        self.adb_address = QLineEdit(str(address))
        self.adb_auto = QCheckBox("自动查找")
        self.adb_auto.setChecked(bool(self.settings.get("adb_auto", True)))
        self.adb_address.setEnabled(not self.adb_auto.isChecked())
        self.adb_path = QLineEdit(str(self.settings.get("adb_path", "")))
        self.adb_path.setPlaceholderText("adb.exe 完整路径（留空使用内置 ADB）")
        self.adb_display = QComboBox()
        self.adb_display.setPlaceholderText("连接后选择显示器")
        self.adb_display.setEnabled(False)
        self.mode = QComboBox()
        self.delay = QSpinBox()
        self.delay.setRange(0, 15)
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
        self.mill_button = QPushButton("磨坊")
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
        self.mill_button.clicked.connect(self.open_mill)
        self.windows.currentIndexChanged.connect(self.disconnect_capture)
        self.backend.currentIndexChanged.connect(self.backend_changed)
        self.adb_address.textEdited.connect(self.disconnect_capture)
        self.adb_auto.toggled.connect(self.adb_auto_changed)
        self.adb_path.textEdited.connect(self.disconnect_capture)
        self.adb_display.currentIndexChanged.connect(self.select_adb_display)
        self.mode.currentIndexChanged.connect(self.mode_changed)
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        for widget in (self.windows, self.refresh_button, self.backend, self.connect_button, self.mill_button):
            top.addWidget(widget, 1 if widget is self.windows else 0)
        layout.addLayout(top)
        adb_row = QHBoxLayout()
        adb_row.addWidget(self.adb_auto)
        adb_row.addWidget(self.adb_address)
        adb_row.addWidget(self.adb_path, 2)
        adb_row.addWidget(self.adb_display, 2)
        self.adb_fields = QWidget()
        adb_row.setContentsMargins(0, 0, 0, 0)
        self.adb_fields.setLayout(adb_row)
        layout.addWidget(self.adb_fields)
        layout.addWidget(self.status)
        layout.addWidget(self.preview, 1)
        layout.addWidget(self.coords)
        options = QHBoxLayout()
        self.hold_label = QLabel("按下")
        for widget in (self.mode, QLabel("延时"), self.delay, self.hold_label, self.hold,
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
        self.backend_changed()
        if self.settings_error:
            self.log(f"读取本地设置失败：{self.settings_error}")

    def log(self, message):
        self.logs.appendPlainText(f"{datetime.now():%H:%M:%S}  {message}")
        logging.info(message)

    def backend_changed(self, *_):
        self.disconnect_capture()
        android = self.backend.currentText() in ("ADB", "MuMu IPC")
        self.timer.setInterval(50 if android else 250)
        self.windows.setVisible(not android)
        self.refresh_button.setVisible(not android)
        self.adb_fields.setVisible(android)
        self.hold.setVisible(not android)
        self.hold_label.setVisible(not android)
        self.mode.clear()
        if android:
            if self.backend.currentText() == "MuMu IPC":
                self.mode.addItem("IPC finger touch", "ipc")
                self.mode.addItem("ADB tap（对照）", "adb")
            else:
                self.mode.addItem("ADB tap", "adb")
        else:
            self.mode.addItem("PostMessage（纯窗口消息）", "post")
            self.mode.addItem("混合点击（真实鼠标 + 消息）", "hybrid")
            self.mode.addItem("前台点击（真实鼠标事件）", "foreground")
            self.mode.addItem("Maa AnchoredTouch（合成触控）", "maa_touch")
            self.mode.addItem("Maa PostMessageWithWindowPos", "maa_post_window")
            self.mode.addItem("Maa SendMessageWithWindowPos", "maa_send_window")
            self.mode.addItem("Maa SendMessage", "maa_send")
            self.refresh()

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

    def disconnect_capture(self, *_, keep_adb=False):
        self.cancel()
        self.maa.close()
        self.after_test = None
        self.adb_response = None
        self.last_capture_format = None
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
        self.last_status = None
        if not keep_adb:
            self.adb_session = None
            self.close_adb_server()
            self.adb_display.blockSignals(True)
            self.adb_display.clear()
            self.adb_display.setEnabled(False)
            self.adb_display.blockSignals(False)

    def close_adb_server(self):
        if self.adb_server is not None:
            server, self.adb_server = self.adb_server, None
            try:
                server.close()
                self.log(f"独立 ADB 服务已关闭：{server.socket_spec}")
            except Exception as exc:
                self.log(f"关闭独立 ADB 服务失败：{exc}")
                logging.exception("ADB 服务清理异常")

    def adb_auto_changed(self, enabled):
        self.disconnect_capture()
        self.adb_address.setEnabled(not enabled)
        self.settings["adb_auto"] = enabled
        try:
            save_settings(self.settings)
        except (OSError, ValueError) as exc:
            self.log(f"保存本地设置失败：{exc}")

    def resolve_adb_device(self, adb):
        if not self.adb_auto.isChecked():
            serial = connect_device(adb, self.adb_address.text())
            try:
                game = query_game_displays(adb, serial)
            except RuntimeError as exc:
                self.log(f"游戏显示器查询失败：{exc}")
                game = set()
            return serial, game
        self.log("自动查找本机 ADB 设备")
        devices = discover_devices(adb, self.adb_address.text().strip())
        if not devices:
            raise RuntimeError("未发现可连接的本机 ADB 设备，请确认 MuMu 已启动并开启 ADB")
        running_game = [item for item in devices if item[2]]
        candidates = running_game or devices
        if len(candidates) == 1:
            serial, name, game = candidates[0]
        else:
            labels = [f"{name} | {serial}" for serial, name, _ in candidates]
            default = next((i for i, item in enumerate(candidates)
                            if item[0] == self.adb_address.text()), 0)
            label, ok = QInputDialog.getItem(self, "选择 ADB 设备", "发现多个可用设备",
                                            labels, default, False)
            if not ok:
                return None
            serial, name, game = candidates[labels.index(label)]
        self.adb_address.setText(serial)
        self.log(f"自动选择 ADB：{name} | {serial}")
        return serial, game

    def select_adb_display(self, *_):
        display = self.adb_display.currentData()
        if self.adb_session is None or display is None:
            return
        adb, serial = self.adb_session
        self.disconnect_capture(keep_adb=True)
        try:
            cls = NemuCapture if self.backend.currentText() == "MuMu IPC" else ADBCapture
            self.capture = cls(adb, serial, display)
            if isinstance(self.capture, NemuCapture):
                self.log(f"MuMu IPC：{self.capture.description}")
            self.target = (serial, display.physical_id, display.logical_id)
            self.settings["adb_address"] = serial
            self.settings["adb_auto"] = self.adb_auto.isChecked()
            self.settings["adb_path"] = self.adb_path.text().strip()
            remembered = self.settings.get("adb_displays")
            if not isinstance(remembered, dict):
                remembered = {}
                self.settings["adb_displays"] = remembered
            remembered[serial] = {"physical_id": display.physical_id, "name": display.name,
                                  "logical_id": display.logical_id}
            try:
                save_settings(self.settings)
            except (OSError, ValueError) as exc:
                self.log(f"保存本地设置失败：{exc}")
            self.log(f"ADB 显示器：{display.name} | 逻辑 ID={display.logical_id} | 物理 ID={display.physical_id}")
        except Exception as exc:
            self.log(f"ADB 显示器连接失败：{exc}")
            logging.exception("ADB 显示器连接异常")

    def connect_capture(self):
        self.disconnect_capture()
        if self.backend.currentText() in ("ADB", "MuMu IPC"):
            try:
                self.adb_server = AdbServer(find_adb(self.adb_path.text()))
                adb = self.adb_server
                self.log(f"独立 ADB 服务：PID={adb.server.pid} | {adb.socket_spec}")
                resolved = self.resolve_adb_device(adb)
                if resolved is None:
                    self.close_adb_server()
                    return
                serial, game = resolved
                displays = list_displays(adb, serial)
                self.adb_session = (adb, serial)
                self.log(f"连接 ADB：{serial} | {adb}")
                self.adb_display.blockSignals(True)
                try:
                    for display in displays:
                        self.adb_display.addItem(display.label, display)
                        self.log(f"发现显示器：{display.name} | 逻辑 ID={display.logical_id} | 物理 ID={display.physical_id}")
                    game_indices = [i for i, item in enumerate(displays)
                                    if item.logical_id in game]
                    if len(game_indices) == 1:
                        index = game_indices[0]
                        self.log(f"已识别蓝色星原所在显示器：{displays[index].label}")
                    elif len(displays) == 1:
                        index = 0
                    else:
                        preferences = self.settings.get("adb_displays")
                        remembered = preferences.get(serial) if isinstance(preferences, dict) else None
                        index = choose_display(displays, remembered)
                        self.log("无法唯一识别游戏显示器，已恢复首选显示器，请确认预览画面")
                    self.adb_display.setCurrentIndex(index)
                    self.adb_display.setEnabled(True)
                finally:
                    self.adb_display.blockSignals(False)
                self.select_adb_display()
                if self.capture is None:
                    self.disconnect_capture()
            except Exception as exc:
                self.log(f"ADB 连接失败：{exc}")
                logging.exception("ADB 连接异常")
                self.disconnect_capture()
            return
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
                android = isinstance(self.capture, ADBCapture)
                if not android:
                    hwnd, pid = self.target
                    validate_window(hwnd, pid)
                snap = self.capture.snapshot()
                if snap is None:
                    self.status.setText("等待第一帧")
                else:
                    h, w = snap.pixels.shape[:2]
                    if snap is not self.snapshot:
                        if android and (self.snapshot is None or
                                        self.last_capture_format != self.capture.capture_format):
                            self.last_capture_format = self.capture.capture_format
                            self.log(f"{self.backend.currentText()} 截图：{self.last_capture_format} | {w} × {h} | 耗时={self.capture.last_capture_ms:.0f}ms")
                        if self.point_size is not None and self.point_size != (w, h):
                            self.cancel()
                            self.point = self.point_size = None
                            self.preview.point = None
                            self.coords.setText("窗口尺寸变化，请重新取点")
                        self.preview.set_pixels(snap.pixels)
                        self.snapshot = snap
                        if android and self.adb_response is not None:
                            test_id, sent, input_label = self.adb_response
                            if snap.timestamp > sent:
                                self.log(f"测试 {test_id}：{input_label} 命令完成至首张新预览 "
                                         f"{(time.monotonic()-sent)*1000:.0f}ms")
                                self.adb_response = None
                    age = time.monotonic()-snap.timestamp
                    focus = (f"{self.target[0]} | 显示器 {self.target[2]} | "
                             f"{self.capture.capture_format} | {self.capture.last_capture_ms:.0f}ms" if android else
                             ("前台" if foreground(hwnd) else "后台"))
                    self.status.setText(f"{self.backend.currentText()} | {w} × {h} | {focus} | 帧龄 {age:.1f}s")
                self.last_status = None
            except Exception as exc:
                message = str(exc)
                self.status.setText(message)
                if isinstance(self.capture, ADBCapture):
                    self.cancel()
                    self.snapshot = self.point = self.point_size = None
                    self.preview.clear()
                    self.coords.setText("等待有效安卓截图后重新取点")
                if self.last_status != message:
                    self.log(message)
                    self.last_status = message
        if self.after_test is not None:
            test_id, deadline, sent = self.after_test
            if time.monotonic() >= deadline:
                self.after_test = None
                if self.adb_response is not None:
                    self.log(f"测试 {test_id}：诊断等待期内未收到新的安卓预览")
                    self.adb_response = None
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
                android_input = mode in ("adb", "ipc")
                input_label = "MuMu IPC" if mode == "ipc" else "ADB"
                duration = "" if android_input else f" 按下={hold*1000:.0f}ms"
                self.log(f"测试 {test_id}：{mode} 坐标={point}{duration}")
                self.last_test_metadata = None
                if android_input and isinstance(self.capture, ADBCapture):
                    self.last_test_metadata = {
                        "test_id": test_id, "backend": self.backend.currentText(),
                        "input_mode": mode, "serial": self.capture.serial,
                        "display": {"name": self.capture.display.name,
                                    "logical_id": self.capture.display.logical_id,
                                    "physical_id": self.capture.display.physical_id},
                        "point": list(point), "size": list(size),
                        "ipc": getattr(self.capture, "description", None),
                        "sent_at": datetime.now().isoformat(timespec="milliseconds"),
                    }
                before_snap = self.snapshot
                if not android_input:
                    self.save_test_frame(test_id, "before")
                sent = None
                try:
                    if android_input:
                        if not isinstance(self.capture, ADBCapture) or self.target != target:
                            raise RuntimeError("安卓设备已变化，请重新取点")
                        dispatch = time.monotonic()
                        if mode == "ipc":
                            if not isinstance(self.capture, NemuCapture):
                                raise RuntimeError("IPC 连接已变化，请重新连接")
                            detail = self.capture.tap(point, size)
                        else:
                            detail = ADBCapture.tap(self.capture, point, size)
                        sent = time.monotonic()
                        self.adb_response = (test_id, sent, input_label)
                        if self.last_test_metadata is not None:
                            self.last_test_metadata.update(command_ok=True, command_detail=detail)
                        self.log(f"测试 {test_id}：调度延迟={max(0, dispatch-deadline)*1000:.0f}ms | {detail}")
                        self.log(f"测试 {test_id}：{input_label} 输入已完成，等待标记实际结果")
                    else:
                        before = foreground(target[0])
                        if mode.startswith("maa_"):
                            detail = self.maa.click(*target, point, size, mode, hold)
                        else:
                            detail = click(*target, point, size, mode, hold)
                        self.log(detail)
                        self.log(f"测试 {test_id}：输入已完成，前台 {before} → {foreground(target[0])}，等待标记实际结果")
                except Exception as exc:
                    if self.last_test_metadata is not None:
                        self.last_test_metadata.update(command_ok=False, command_error=str(exc))
                    self.log(f"测试 {test_id}：输入失败：{exc}")
                    logging.exception("输入测试异常")
                finally:
                    if sent is None:
                        sent = time.monotonic()
                    if android_input and before_snap is not None:
                        self.save_test_frame(test_id, "before", frame=before_snap)
                    self.after_test = (test_id, sent+1.0, sent)

    def pick(self, x, y):
        if self.snapshot is None:
            return
        self.cancel()
        h, w = self.snapshot.pixels.shape[:2]
        self.point, self.point_size = (x, y), (w, h)
        self.preview.point = self.point
        self.preview.update()
        space = "安卓画面" if isinstance(self.capture, ADBCapture) else "客户区"
        self.coords.setText(f"{space}坐标：{x}, {y} | {w} × {h}")
        self.log(f"取点 {x}, {y}")

    def schedule(self):
        if self.diagnostic_busy:
            self.log("正在保存输入诊断，请完成后再测试")
            return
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
        if self.delay.value() == 0:
            self.poll()

    def cancel(self):
        if self.pending is not None:
            self.pending = None
            self.test_button.setText("延时点击一次")
            self.log("已取消待执行点击")

    def clear_result(self):
        if self.last_test is not None:
            self.log(f"测试 {self.last_test}：未标记实际结果")
            self.last_test = None
        self.last_test_metadata = None
        self.success_button.setEnabled(False)
        self.failure_button.setEnabled(False)

    def mark_result(self, result):
        if self.last_test is None:
            return
        test_id = self.last_test
        metadata = self.last_test_metadata
        self.log(f"测试 {test_id}：实际结果={result}")
        self.last_test = None
        self.last_test_metadata = None
        self.success_button.setEnabled(False)
        self.failure_button.setEnabled(False)
        if metadata is not None and isinstance(self.capture, ADBCapture):
            metadata = dict(metadata, result=result,
                            marked_at=datetime.now().isoformat(timespec="milliseconds"))
            folder = ROOT / "diagnostics" / "tests" / test_id / "input-state"
            adb, serial = self.capture.adb, self.capture.serial
            self.diagnostic_busy = True
            self.test_button.setEnabled(False)
            self.log(f"测试 {test_id}：正在保存输入现场，完成前请保持游戏状态")
            Thread(target=self.collect_input_diagnostics,
                   args=(test_id, folder, adb, serial, metadata),
                   name="Android input diagnostics", daemon=True).start()

    def collect_input_diagnostics(self, test_id, folder, adb, serial, metadata):
        try:
            ok, total = collect_input_state(folder, adb, serial, metadata)
            message = f"输入诊断已保存（{ok}/{total}）：{folder}"
        except Exception as exc:
            logging.exception("Android 输入诊断异常")
            message = f"输入诊断保存失败：{exc}"
        self.diagnostic_done.emit(test_id, message)

    def finish_input_diagnostics(self, test_id, message):
        self.diagnostic_busy = False
        self.test_button.setEnabled(True)
        self.log(f"测试 {test_id}：{message}")

    def save_test_frame(self, test_id, phase, newer_than=None, frame=None):
        snap = self.snapshot if frame is None else frame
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

    def open_mill(self):
        if self.capture is None or self.snapshot is None:
            self.log("请先连接游戏并获取有效画面")
            return
        if self.diagnostic_busy or self.after_test is not None:
            self.log("请完成当前交互测试")
            return
        self.cancel()
        dialog = MillDialog(self, Preview, self.capture)
        dialog.exec()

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
    try:
        return app.exec()
    finally:
        window.disconnect_capture()
