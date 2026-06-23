from __future__ import annotations

"""Desktop Siemens S7 PLC simulator and monitor built with PyQt5."""

import json
import math
import os
import socket
import struct
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Tuple

from PyQt5.QtCore import QEvent, QPoint, QRect, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QPainter, QPen
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

try:
    import snap7
    from snap7.server import Server, SrvArea
    from snap7.type import Area
except Exception:  # pragma: no cover - optional runtime dependency
    snap7 = None
    Server = None
    SrvArea = None
    Area = None


APP_DIR = Path(__file__).resolve().parent
MEMORY_FILE = APP_DIR / "sim_memory.json"
STATE_FILE = APP_DIR / "sim_state.json"
COL_NOTE = 0
COL_ADDR = 1
COL_TYPE = 2
COL_SIZE = 3
COL_VALUE = 4


TYPE_ITEMS = [
    ("DB BOOL 开关量", "DB", "BOOL"),
    ("DB BYTE 字节", "DB", "BYTE"),
    ("DB SINT 有符号字节", "DB", "SINT"),
    ("DB USINT 无符号字节", "DB", "USINT"),
    ("DB CHAR 字符", "DB", "CHAR"),
    ("DB INT 整数", "DB", "INT"),
    ("DB UINT 无符号整数", "DB", "UINT"),
    ("DB WORD 字", "DB", "WORD"),
    ("DB DINT 双整数", "DB", "DINT"),
    ("DB UDINT 无符号双整数", "DB", "UDINT"),
    ("DB DWORD 双字", "DB", "DWORD"),
    ("DB REAL 实数", "DB", "REAL"),
    ("DB STRING 字符串", "DB", "STRING"),
    ("M BOOL 开关量", "M", "BOOL"),
    ("M BYTE 字节", "M", "BYTE"),
    ("M WORD 字", "M", "WORD"),
    ("M DWORD 双字", "M", "DWORD"),
    ("I BOOL 开关量", "I", "BOOL"),
    ("I BYTE 字节", "I", "BYTE"),
    ("I WORD 字", "I", "WORD"),
    ("I DWORD 双字", "I", "DWORD"),
    ("Q BOOL 开关量", "Q", "BOOL"),
    ("Q BYTE 字节", "Q", "BYTE"),
    ("Q WORD 字", "Q", "WORD"),
    ("Q DWORD 双字", "Q", "DWORD"),
]


def type_label(area: str, dtype: str) -> str:
    for label, item_area, item_dtype in TYPE_ITEMS:
        if item_area == area and item_dtype == dtype:
            return label
    return f"{area} {dtype}"


def now_text() -> str:
    return time.strftime("%H:%M:%S")


def dtype_size(dtype: str, string_len: int = 20) -> int:
    return {
        "BOOL": 1,
        "BYTE": 1,
        "SINT": 1,
        "USINT": 1,
        "CHAR": 1,
        "INT": 2,
        "UINT": 2,
        "WORD": 2,
        "DINT": 4,
        "UDINT": 4,
        "DWORD": 4,
        "REAL": 4,
        "STRING": max(2, string_len + 2),
    }[dtype]


@dataclass(frozen=True)
class AddressSpec:
    area: str
    dtype: str
    db: int
    byte: int
    bit: int
    length: int
    address: str
    display_type: str
    size_bytes: int

    @property
    def key(self) -> str:
        return f"{self.address}|{self.dtype}|{self.length}"


def format_address(area: str, dtype: str, db: int, byte: int, bit: int, length: int) -> str:
    if area == "DB":
        if dtype == "BOOL":
            return f"DB{db}.DBX{byte}.{bit}"
        if dtype in {"BYTE", "SINT", "USINT", "CHAR", "STRING"}:
            return f"DB{db}.DBB{byte}"
        if dtype in {"INT", "UINT", "WORD"}:
            return f"DB{db}.DBW{byte}"
        return f"DB{db}.DBD{byte}"
    prefix = {"M": "M", "I": "I", "Q": "Q"}[area]
    if dtype == "BOOL":
        return f"{prefix}{byte}.{bit}"
    if dtype in {"BYTE", "SINT", "USINT", "CHAR"}:
        return f"{prefix}B{byte}"
    if dtype in {"INT", "UINT", "WORD"}:
        return f"{prefix}W{byte}"
    return f"{prefix}D{byte}"


def make_spec(area: str, dtype: str, db: int, byte: int, bit: int, length: int, label: str) -> AddressSpec:
    size = dtype_size(dtype, length)
    address = format_address(area, dtype, db, byte, bit, length)
    return AddressSpec(area, dtype, db, byte, bit, length, address, label, size)


class PlcMemory:
    def __init__(self, size: int = 4096) -> None:
        self.size = size
        self.db: Dict[int, bytearray] = {}
        self.m = bytearray(size)
        self.i = bytearray(size)
        self.q = bytearray(size)

    def ensure_db(self, db: int, size: Optional[int] = None) -> bytearray:
        target = max(size or self.size, self.size)
        if db not in self.db:
            self.db[db] = bytearray(target)
        elif len(self.db[db]) < target:
            self.db[db].extend(b"\x00" * (target - len(self.db[db])))
        return self.db[db]

    def area_bytes(self, spec: AddressSpec) -> bytearray:
        if spec.area == "DB":
            return self.ensure_db(spec.db, spec.byte + spec.size_bytes + 8)
        if spec.area == "M":
            return self.m
        if spec.area == "I":
            return self.i
        if spec.area == "Q":
            return self.q
        raise ValueError(f"未知区域: {spec.area}")

    def read(self, spec: AddressSpec):
        data = self.area_bytes(spec)
        b = spec.byte
        dt = spec.dtype
        if b + spec.size_bytes > len(data):
            raise ValueError("地址超出内存范围")
        if dt == "BOOL":
            return 1 if data[b] & (1 << spec.bit) else 0
        if dt == "BYTE":
            return int(data[b])
        if dt == "SINT":
            return struct.unpack(">b", data[b : b + 1])[0]
        if dt == "USINT":
            return struct.unpack(">B", data[b : b + 1])[0]
        if dt == "CHAR":
            return chr(data[b] or 32)
        if dt == "INT":
            return struct.unpack(">h", data[b : b + 2])[0]
        if dt in {"UINT", "WORD"}:
            return struct.unpack(">H", data[b : b + 2])[0]
        if dt == "DINT":
            return struct.unpack(">i", data[b : b + 4])[0]
        if dt in {"UDINT", "DWORD"}:
            return struct.unpack(">I", data[b : b + 4])[0]
        if dt == "REAL":
            return round(struct.unpack(">f", data[b : b + 4])[0], 4)
        if dt == "STRING":
            max_len = data[b] or spec.length
            used = min(data[b + 1], max_len, spec.length)
            raw = bytes(data[b + 2 : b + 2 + used])
            return raw.decode("utf-8", errors="ignore")
        raise ValueError(f"不支持类型: {dt}")

    def write(self, spec: AddressSpec, value) -> None:
        data = self.area_bytes(spec)
        b = spec.byte
        dt = spec.dtype
        if b + spec.size_bytes > len(data):
            raise ValueError("地址超出内存范围")
        if dt == "BOOL":
            enabled = str(value).strip().lower() in {"1", "true", "on", "yes", "开", "打开"}
            if enabled:
                data[b] |= 1 << spec.bit
            else:
                data[b] &= ~(1 << spec.bit)
            return
        if dt == "BYTE":
            data[b] = int(value) & 0xFF
            return
        if dt == "SINT":
            data[b : b + 1] = struct.pack(">b", int(value))
            return
        if dt == "USINT":
            data[b : b + 1] = struct.pack(">B", int(value))
            return
        if dt == "CHAR":
            text = str(value)[:1] or " "
            data[b] = ord(text)
            return
        if dt == "INT":
            data[b : b + 2] = struct.pack(">h", int(value))
            return
        if dt in {"UINT", "WORD"}:
            data[b : b + 2] = struct.pack(">H", int(value) & 0xFFFF)
            return
        if dt == "DINT":
            data[b : b + 4] = struct.pack(">i", int(value))
            return
        if dt in {"UDINT", "DWORD"}:
            data[b : b + 4] = struct.pack(">I", int(value) & 0xFFFFFFFF)
            return
        if dt == "REAL":
            data[b : b + 4] = struct.pack(">f", float(value))
            return
        if dt == "STRING":
            raw = str(value).encode("utf-8")[: spec.length]
            data[b] = spec.length
            data[b + 1] = len(raw)
            data[b + 2 : b + 2 + spec.length] = b"\x00" * spec.length
            data[b + 2 : b + 2 + len(raw)] = raw
            return
        raise ValueError(f"不支持类型: {dt}")

    def to_json(self) -> dict:
        return {
            "db": {str(k): list(v) for k, v in self.db.items()},
            "m": list(self.m),
            "i": list(self.i),
            "q": list(self.q),
        }

    def load_json(self, payload: dict) -> None:
        self.db = {int(k): bytearray(v) for k, v in payload.get("db", {}).items()}
        self.m = bytearray(payload.get("m", [0] * self.size))
        self.i = bytearray(payload.get("i", [0] * self.size))
        self.q = bytearray(payload.get("q", [0] * self.size))


def tcp_port_is_listening(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.35)
        return sock.connect_ex((host, int(port))) == 0


def describe_port_owner(port: int) -> str:
    try:
        output = subprocess.check_output(["netstat", "-ano"], text=True, encoding="mbcs", errors="ignore")
        pids = []
        marker = f":{int(port)}"
        for line in output.splitlines():
            parts = line.split()
            if len(parts) >= 5 and parts[0].upper().startswith("TCP") and marker in parts[1] and parts[3].upper() == "LISTENING":
                pid = parts[-1]
                if pid not in pids:
                    pids.append(pid)
        names = []
        for pid in pids[:6]:
            try:
                task = subprocess.check_output(
                    ["tasklist", "/fi", f"PID eq {pid}", "/fo", "csv", "/nh"],
                    text=True,
                    encoding="mbcs",
                    errors="ignore",
                    stderr=subprocess.DEVNULL,
                ).strip()
                proc_name = task.split('","')[0].strip('"') if task and "INFO:" not in task else "未知进程"
            except Exception:
                proc_name = "未知进程"
            names.append(f"{proc_name}(PID {pid})")
        return "，".join(names) if names else "未知进程"
    except Exception:
        return "未知进程"


def local_ipv4_hint() -> str:
    addresses = []
    try:
        for item in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = item[4][0]
            if ip != "127.0.0.1" and not ip.startswith("169.254") and ip not in addresses:
                addresses.append(ip)
    except Exception:
        pass
    if addresses:
        return " / ".join(addresses[:4])
    return "请用 ipconfig 查看本机局域网 IP"


def preferred_sim_port() -> int:
    for port in [102, 1102, 1103, 1502, 2102, 3102]:
        if not tcp_port_is_listening(port):
            return port
    return 1102


class Snap7VirtualServer:
    def __init__(self, memory: PlcMemory) -> None:
        self.memory = memory
        self.server = None
        self.buffers = []

    def start(self, port: int) -> None:
        if snap7 is None or Server is None:
            raise RuntimeError("python-snap7 不可用，无法启动虚拟 PLC 服务")
        from snap7.type import WordLen
        from ctypes import c_uint8

        self.stop()
        if tcp_port_is_listening(port):
            owner = describe_port_owner(port)
            raise RuntimeError(
                f"端口 {port} 已被占用：{owner}。\n"
                f"请换一个端口，例如 1102，并让外部软件也连接同一个端口；"
                f"如果外部软件只能用 102，需要先关闭占用 102 的程序。"
            )
        self.server = Server(log=False)
        self.buffers = []
        for area, index, data in [
            (SrvArea.MK, 0, self.memory.m),
            (SrvArea.PE, 0, self.memory.i),
            (SrvArea.PA, 0, self.memory.q),
        ]:
            buf_type = c_uint8 * len(data)
            buf = buf_type.from_buffer(data)
            self.server.register_area(area, index, buf)
            self.buffers.append(buf)
        for db_num in range(1, 33):
            db = self.memory.ensure_db(db_num)
            buf_type = c_uint8 * len(db)
            buf = buf_type.from_buffer(db)
            self.server.register_area(SrvArea.DB, db_num, buf)
            self.buffers.append(buf)
        self.server.start(port)
        time.sleep(0.15)
        probe = snap7.client.Client()
        try:
            try:
                probe.connect("127.0.0.1", 0, 1, tcp_port=port)
            except TypeError:
                probe.connect("127.0.0.1", 0, 1, port)
            if not probe.get_connected():
                raise RuntimeError("自连接验证失败，snap7 未返回已连接状态")
        finally:
            try:
                probe.disconnect()
            except Exception:
                pass

    def stop(self) -> None:
        if self.server is not None:
            try:
                self.server.stop()
            finally:
                self.server.destroy()
        self.server = None
        self.buffers = []

    def running(self) -> bool:
        return self.server is not None


class RealPlcClient:
    def __init__(self) -> None:
        self.client = None

    def connect(self, ip: str, rack: int, slot: int, port: int) -> None:
        if snap7 is None:
            raise RuntimeError("python-snap7 不可用，无法连接真实 PLC")
        self.disconnect()
        client = snap7.client.Client()
        try:
            client.connect(ip, rack, slot, tcp_port=port)
        except TypeError:
            try:
                client.connect(ip, rack, slot, tcpport=port)
            except TypeError:
                client.connect(ip, rack, slot, port)
        if not client.get_connected():
            raise RuntimeError("连接失败，snap7 未返回已连接状态")
        self.client = client

    def disconnect(self) -> None:
        if self.client is not None:
            try:
                self.client.disconnect()
            except Exception:
                pass
        self.client = None

    def connected(self) -> bool:
        return bool(self.client and self.client.get_connected())

    def read_raw(self, spec: AddressSpec) -> bytes:
        if not self.connected():
            raise RuntimeError("请先连接 PLC")
        size = spec.size_bytes
        if spec.area == "DB":
            return bytes(self.client.db_read(spec.db, spec.byte, size))
        area_map = {"M": Area.MK, "I": Area.PE, "Q": Area.PA}
        return bytes(self.client.read_area(area_map[spec.area], 0, spec.byte, size))

    def read(self, spec: AddressSpec):
        raw = bytearray(self.read_raw(spec))
        temp = PlcMemory(size=max(4096, spec.byte + spec.size_bytes + 8))
        shadow = make_spec(spec.area if spec.area != "DB" else "DB", spec.dtype, spec.db, 0, spec.bit, spec.length, spec.display_type)
        if spec.area == "DB":
            temp.db[spec.db] = bytearray(max(4096, len(raw) + 8))
            temp.db[spec.db][: len(raw)] = raw
        elif spec.area == "M":
            temp.m[: len(raw)] = raw
        elif spec.area == "I":
            temp.i[: len(raw)] = raw
        else:
            temp.q[: len(raw)] = raw
        return temp.read(shadow)


class AddressBuilder(QWidget):
    specChanged = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        self.type_combo = QComboBox()
        for label, _, _ in TYPE_ITEMS:
            self.type_combo.addItem(label)
        self.db_spin = QSpinBox()
        self.db_spin.setRange(1, 65535)
        self.db_spin.setValue(1)
        self.byte_spin = QSpinBox()
        self.byte_spin.setRange(0, 65535)
        self.bit_spin = QSpinBox()
        self.bit_spin.setRange(0, 7)
        self.length_spin = QSpinBox()
        self.length_spin.setRange(1, 254)
        self.length_spin.setValue(20)

        self.db_label = QLabel("DB")
        self.byte_label = QLabel("字节")
        self.bit_label = QLabel("位")
        self.length_label = QLabel("长度")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(self.type_combo, 2)
        layout.addWidget(self.db_label)
        layout.addWidget(self.db_spin)
        layout.addWidget(self.byte_label)
        layout.addWidget(self.byte_spin)
        layout.addWidget(self.bit_label)
        layout.addWidget(self.bit_spin)
        layout.addWidget(self.length_label)
        layout.addWidget(self.length_spin)
        layout.addStretch(1)

        for widget in [self.type_combo, self.db_spin, self.byte_spin, self.bit_spin, self.length_spin]:
            if isinstance(widget, QComboBox):
                widget.currentIndexChanged.connect(self.update_visibility)
                widget.currentIndexChanged.connect(self.specChanged)
            else:
                widget.valueChanged.connect(self.specChanged)
        self.update_visibility()

    def current_tuple(self) -> Tuple[str, str, str]:
        label, area, dtype = TYPE_ITEMS[self.type_combo.currentIndex()]
        return label, area, dtype

    def update_visibility(self) -> None:
        _, area, dtype = self.current_tuple()
        is_db = area == "DB"
        is_bool = dtype == "BOOL"
        is_string = dtype == "STRING"
        self.db_label.setVisible(is_db)
        self.db_spin.setVisible(is_db)
        self.bit_label.setVisible(is_bool)
        self.bit_spin.setVisible(is_bool)
        self.length_label.setVisible(is_string)
        self.length_spin.setVisible(is_string)

    def spec(self) -> AddressSpec:
        label, area, dtype = self.current_tuple()
        return make_spec(
            area=area,
            dtype=dtype,
            db=self.db_spin.value(),
            byte=self.byte_spin.value(),
            bit=self.bit_spin.value(),
            length=self.length_spin.value(),
            label=label,
        )

    def set_spec(self, spec: AddressSpec) -> None:
        for index, (_, area, dtype) in enumerate(TYPE_ITEMS):
            if area == spec.area and dtype == spec.dtype:
                self.type_combo.setCurrentIndex(index)
                break
        self.db_spin.setValue(max(self.db_spin.minimum(), min(self.db_spin.maximum(), spec.db)))
        self.byte_spin.setValue(max(self.byte_spin.minimum(), min(self.byte_spin.maximum(), spec.byte)))
        self.bit_spin.setValue(max(self.bit_spin.minimum(), min(self.bit_spin.maximum(), spec.bit)))
        self.length_spin.setValue(max(self.length_spin.minimum(), min(self.length_spin.maximum(), spec.length)))
        self.update_visibility()


class AddressEditDialog(QDialog):
    def __init__(self, parent: QWidget, title: str, spec: AddressSpec) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.builder = AddressBuilder()
        self.builder.set_spec(spec)
        layout = QVBoxLayout(self)
        layout.addWidget(self.builder)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        ok_btn = QPushButton("确定")
        cancel_btn = QPushButton("取消")
        ok_btn.clicked.connect(self.accept)
        cancel_btn.clicked.connect(self.reject)
        buttons.addWidget(ok_btn)
        buttons.addWidget(cancel_btn)
        layout.addLayout(buttons)

    def spec(self) -> AddressSpec:
        return self.builder.spec()


class CardParamDialog(QDialog):
    def __init__(self, parent: QWidget, spec: AddressSpec, value: str, can_write_value: bool, note: str = "") -> None:
        super().__init__(parent)
        self.setWindowTitle("修改模块参数")
        self.can_write_value = can_write_value
        self.builder = AddressBuilder()
        self.builder.set_spec(spec)
        self.note_edit = QLineEdit(note)
        self.value_edit = QLineEdit(str(value))
        self.value_edit.setReadOnly(not can_write_value)

        layout = QVBoxLayout(self)
        form = QFormLayout()
        form.addRow("备注", self.note_edit)
        form.addRow("地址参数", self.builder)
        form.addRow("当前值", self.value_edit)
        layout.addLayout(form)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        ok_btn = QPushButton("确定")
        cancel_btn = QPushButton("取消")
        ok_btn.clicked.connect(self.accept)
        cancel_btn.clicked.connect(self.reject)
        buttons.addWidget(ok_btn)
        buttons.addWidget(cancel_btn)
        layout.addLayout(buttons)

    def spec(self) -> AddressSpec:
        return self.builder.spec()

    def value_text(self) -> str:
        return self.value_edit.text()

    def note_text(self) -> str:
        return self.note_edit.text().strip()


class MonitorCard(QFrame):
    selected = pyqtSignal(object)
    activated = pyqtSignal(object)
    valueRequested = pyqtSignal(object)
    valueSubmitted = pyqtSignal(object, str)
    contextRequested = pyqtSignal(object, QPoint)
    movedOrResized = pyqtSignal(object)

    def __init__(self, spec: AddressSpec, value: str, note: str = "") -> None:
        super().__init__()
        self.spec = spec
        self.setObjectName("monitorCard")
        self.setMinimumSize(150, 68)
        self.resize(180, 72)
        self.setMouseTracking(True)
        self.setCursor(Qt.OpenHandCursor)
        self.dragging = False
        self.resizing = False
        self.drag_pos = QPoint()
        self.last_good_geometry = QRect()
        self.flash_until = 0.0

        self.note = QLabel(note, self)
        self.note.setAlignment(Qt.AlignCenter)
        self.note.setObjectName("cardNote")
        self.note.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.note.setVisible(bool(note.strip()))
        self.title = QLabel(spec.address, self)
        self.title.setAlignment(Qt.AlignCenter)
        self.title.setObjectName("cardTitle")
        self.title.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.value = QLabel(str(value), self)
        self.value.setAlignment(Qt.AlignCenter)
        self.value.setObjectName("cardValue")
        self.value.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.editor = QLineEdit(self)
        self.editor.setAlignment(Qt.AlignCenter)
        self.editor.setObjectName("cardEditor")
        self.editor.hide()
        self.editor.returnPressed.connect(self.commit_inline_edit)
        self.editor.editingFinished.connect(self.commit_inline_edit)
        self.editor.installEventFilter(self)
        self.set_note(note)

    def set_value(self, value, flash: bool = True) -> None:
        self.value.setText(str(value))
        if flash:
            self.flash_until = time.time() + 0.12
            self.update()
            QTimer.singleShot(140, self.update)

    def set_spec(self, spec: AddressSpec) -> None:
        self.spec = spec
        self.title.setText(spec.address)

    def set_note(self, note: str) -> None:
        self.note.setText(note)
        has_note = bool(note.strip())
        self.note.setVisible(has_note)
        min_height = 90 if has_note else 68
        self.setMinimumHeight(min_height)
        if self.height() < min_height:
            self.resize(self.width(), min_height)
        self.update_layout()

    def update_layout(self) -> None:
        has_note = bool(self.note.text().strip())
        if has_note:
            self.note.setGeometry(18, 4, self.width() - 28, 18)
            self.title.setGeometry(18, 24, self.width() - 28, 24)
            self.value.setGeometry(20, 54, self.width() - 32, max(28, self.height() - 60))
        else:
            self.title.setGeometry(18, 4, self.width() - 28, 24)
            self.value.setGeometry(20, 32, self.width() - 32, max(28, self.height() - 38))
        self.editor.setGeometry(self.value.geometry())

    def begin_inline_edit(self) -> None:
        self.editor.setText(self.value.text())
        self.value.hide()
        self.editor.show()
        self.editor.raise_()
        QTimer.singleShot(0, self.focus_inline_editor)

    def focus_inline_editor(self) -> None:
        if not self.editor.isVisible():
            return
        self.editor.setFocus(Qt.MouseFocusReason)
        self.editor.selectAll()

    def commit_inline_edit(self) -> None:
        if not self.editor.isVisible():
            return
        text = self.editor.text().strip()
        self.editor.hide()
        self.value.show()
        self.valueSubmitted.emit(self, text)

    def cancel_inline_edit(self) -> None:
        if not self.editor.isVisible():
            return
        self.editor.hide()
        self.value.show()

    def eventFilter(self, watched, event) -> bool:
        if watched is self.editor and event.type() == QEvent.KeyPress and event.key() == Qt.Key_Escape:
            self.cancel_inline_edit()
            return True
        return super().eventFilter(watched, event)

    def update_hover_cursor(self, pos: QPoint) -> None:
        if self.editor.isVisible():
            return
        if pos.x() >= self.width() - 18 and pos.y() >= self.height() - 18:
            self.setCursor(Qt.SizeFDiagCursor)
        else:
            self.setCursor(Qt.OpenHandCursor)

    def reset_interaction_state(self) -> None:
        self.dragging = False
        self.resizing = False
        if not self.editor.isVisible():
            self.setCursor(Qt.OpenHandCursor)

    def resizeEvent(self, event) -> None:
        self.update_layout()
        super().resizeEvent(event)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        lit = time.time() < self.flash_until
        painter.setPen(QPen(QColor("#65b7cf"), 1))
        painter.setBrush(QColor("#00e676" if lit else "#152d3a"))
        painter.drawEllipse(8, 9, 9, 9)
        painter.setPen(QPen(QColor("#77b8e8"), 1))
        painter.setBrush(QColor("#274e68"))
        painter.drawRect(self.width() - 14, self.height() - 14, 9, 9)

    def mousePressEvent(self, event) -> None:
        self.selected.emit(self)
        self.raise_()
        self.last_good_geometry = self.geometry()
        if event.button() == Qt.LeftButton:
            if self.editor.isVisible():
                event.accept()
                return
            if self.value.geometry().contains(event.pos()):
                self.valueRequested.emit(self)
                event.accept()
                return
            if event.x() >= self.width() - 18 and event.y() >= self.height() - 18:
                self.resizing = True
                self.setCursor(Qt.SizeFDiagCursor)
            else:
                self.dragging = True
                self.setCursor(Qt.ClosedHandCursor)
            self.drag_pos = event.pos()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self.dragging:
            parent = self.parentWidget()
            new_pos = parent.mapFromGlobal(event.globalPos()) - self.drag_pos
            if hasattr(parent, "try_move_card"):
                parent.try_move_card(self, new_pos)
            else:
                new_pos.setX(max(8, min(new_pos.x(), parent.width() - self.width() - 8)))
                new_pos.setY(max(8, min(new_pos.y(), parent.height() - self.height() - 8)))
                self.move(new_pos)
            event.accept()
            return
        elif self.resizing:
            pos = self.mapFromGlobal(event.globalPos())
            parent = self.parentWidget()
            new_size = QSize(max(self.minimumWidth(), pos.x()), max(self.minimumHeight(), pos.y()))
            if parent and hasattr(parent, "try_resize_card"):
                parent.try_resize_card(self, new_size)
            elif parent:
                self.resize(
                    min(new_size.width(), parent.width() - self.x() - 8),
                    min(new_size.height(), parent.height() - self.y() - 8),
                )
            event.accept()
            return
        self.update_hover_cursor(event.pos())
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self.reset_interaction_state()
        self.movedOrResized.emit(self)
        event.accept()

    def leaveEvent(self, event) -> None:
        if not self.dragging and not self.resizing and not self.editor.isVisible():
            self.setCursor(Qt.OpenHandCursor)
        super().leaveEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        self.reset_interaction_state()
        self.selected.emit(self)
        self.activated.emit(self)
        event.accept()

    def contextMenuEvent(self, event) -> None:
        self.reset_interaction_state()
        self.selected.emit(self)
        self.contextRequested.emit(self, event.globalPos())
        event.accept()


class MonitorCanvas(QFrame):
    cardSelected = pyqtSignal(object)
    cardActivated = pyqtSignal(object)
    cardValueRequested = pyqtSignal(object)
    cardValueSubmitted = pyqtSignal(object, str)
    cardContextRequested = pyqtSignal(object, QPoint)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("monitorCanvas")
        self.cards: List[MonitorCard] = []
        self.setMinimumSize(360, 260)

    def usable_rect(self) -> QRect:
        return self.rect().adjusted(8, 8, -8, -8)

    def clamp_rect(self, rect: QRect) -> QRect:
        bounds = self.usable_rect()
        width = min(rect.width(), bounds.width())
        height = min(rect.height(), bounds.height())
        x = max(bounds.left(), min(rect.x(), bounds.right() - width))
        y = max(bounds.top(), min(rect.y(), bounds.bottom() - height))
        return QRect(x, y, width, height)

    def intersects_any(self, moving: Optional[MonitorCard], rect: QRect, padding: int = 6) -> bool:
        target = rect.adjusted(-padding, -padding, padding, padding)
        for card in self.cards:
            if moving is not None and card is moving:
                continue
            if target.intersects(card.geometry()):
                return True
        return False

    def can_place(self, moving: Optional[MonitorCard], rect: QRect) -> bool:
        clamped = self.clamp_rect(rect)
        if clamped != rect:
            return False
        return not self.intersects_any(moving, rect)

    def try_move_card(self, card: MonitorCard, pos: QPoint) -> bool:
        current = card.geometry()
        desired = self.clamp_rect(QRect(pos, current.size()))
        if self.can_place(card, desired):
            card.move(desired.topLeft())
            return True
        slide_x = QRect(desired.x(), current.y(), current.width(), current.height())
        if self.can_place(card, slide_x):
            card.move(slide_x.topLeft())
            return True
        slide_y = QRect(current.x(), desired.y(), current.width(), current.height())
        if self.can_place(card, slide_y):
            card.move(slide_y.topLeft())
            return True
        return False

    def try_resize_card(self, card: MonitorCard, size: QSize) -> bool:
        current = card.geometry()
        desired = self.clamp_rect(QRect(current.topLeft(), size))
        if self.can_place(card, desired):
            card.resize(desired.size())
            return True
        width_only = self.clamp_rect(QRect(current.topLeft(), QSize(size.width(), current.height())))
        if self.can_place(card, width_only):
            card.resize(width_only.size())
            return True
        height_only = self.clamp_rect(QRect(current.topLeft(), QSize(current.width(), size.height())))
        if self.can_place(card, height_only):
            card.resize(height_only.size())
            return True
        return False

    def add_card(self, spec: AddressSpec, value="", note: str = "") -> MonitorCard:
        existing = self.card_for(spec)
        if existing:
            existing.set_note(note)
            existing.set_value(value, flash=False)
            self.resolve_overlap(existing)
            existing.raise_()
            return existing
        card = MonitorCard(spec, value, note)
        card.setParent(self)
        card.selected.connect(self.cardSelected)
        card.activated.connect(self.cardActivated)
        card.valueRequested.connect(self.cardValueRequested)
        card.valueSubmitted.connect(self.cardValueSubmitted)
        card.contextRequested.connect(self.cardContextRequested)
        card.movedOrResized.connect(self.resolve_overlap)
        card.move(self.next_free_position(card.size()))
        card.show()
        self.cards.append(card)
        card.last_good_geometry = card.geometry()
        return card

    def card_for(self, spec: AddressSpec) -> Optional[MonitorCard]:
        for card in self.cards:
            if card.spec.key == spec.key:
                return card
        return None

    def next_free_position(self, size: QSize) -> QPoint:
        gap = 10
        bounds = self.usable_rect()
        max_y = max(bounds.top() + 1, bounds.bottom() - size.height() + 1)
        max_x = max(bounds.left() + 1, bounds.right() - size.width() + 1)
        for y in range(bounds.top(), max_y, size.height() + gap):
            for x in range(bounds.left(), max_x, size.width() + gap):
                rect = QRect(x, y, size.width(), size.height())
                if not self.intersects_any(None, rect, padding=4):
                    return QPoint(x, y)
        return bounds.topLeft()

    def resolve_overlap(self, moved: MonitorCard) -> None:
        geo = self.clamp_rect(moved.geometry())
        if self.can_place(moved, geo):
            moved.setGeometry(geo)
            moved.last_good_geometry = moved.geometry()
            return
        if moved.last_good_geometry.isValid() and self.can_place(moved, moved.last_good_geometry):
            moved.setGeometry(moved.last_good_geometry)
            return
        moved.move(self.next_free_position(moved.size()))
        moved.last_good_geometry = moved.geometry()

    def set_card_value(self, spec: AddressSpec, value, flash=True) -> None:
        card = self.card_for(spec)
        if card:
            card.set_value(value, flash=flash)

    def update_card_spec(self, old_spec: AddressSpec, new_spec: AddressSpec, value="", note: str = "") -> None:
        card = self.card_for(old_spec)
        if card:
            card.set_spec(new_spec)
            card.set_note(note)
            card.set_value(value, flash=False)
            self.resolve_overlap(card)
        else:
            self.add_card(new_spec, value, note)

    def set_card_note(self, spec: AddressSpec, note: str) -> None:
        card = self.card_for(spec)
        if card:
            card.set_note(note)
            self.resolve_overlap(card)

    def remove_card(self, spec: AddressSpec) -> None:
        card = self.card_for(spec)
        if not card:
            return
        self.cards.remove(card)
        card.setParent(None)
        card.deleteLater()


class LogBox(QTextEdit):
    def __init__(self) -> None:
        super().__init__()
        self.setReadOnly(True)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self.open_menu)

    def append_log(self, text: str) -> None:
        self.append(f"[{now_text()}] {text}")

    def open_menu(self, pos) -> None:
        menu = QMenu(self)
        clear = menu.addAction("清空日志")
        action = menu.exec_(self.mapToGlobal(pos))
        if action == clear:
            self.clear()


class BaseWorkspace(QWidget):
    def __init__(self, title: str, subtitle: str, parent=None) -> None:
        super().__init__(parent)
        self.memory = PlcMemory()
        self.rows: List[AddressSpec] = []
        self.last_values: Dict[str, object] = {}
        self.notes: Dict[str, str] = {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 10, 10, 10)
        outer.setSpacing(8)

        header = QFrame()
        header.setObjectName("header")
        header_layout = QHBoxLayout(header)
        title_box = QVBoxLayout()
        title_label = QLabel(title)
        title_label.setObjectName("appTitle")
        subtitle_label = QLabel(subtitle)
        subtitle_label.setObjectName("subtitle")
        title_box.addWidget(title_label)
        title_box.addWidget(subtitle_label)
        header_layout.addLayout(title_box)
        header_layout.addStretch(1)
        self.status_label = QLabel("")
        self.status_label.setObjectName("statusPill")
        header_layout.addWidget(self.status_label)
        outer.addWidget(header)

        self.top_bar = QFrame()
        self.top_bar.setObjectName("topBar")
        outer.addWidget(self.top_bar)

        self.splitter = QSplitter(Qt.Horizontal)
        self.left_panel = QWidget()
        self.right_panel = QWidget()
        self.splitter.addWidget(self.left_panel)
        self.splitter.addWidget(self.right_panel)
        self.splitter.setSizes([760, 1220])
        outer.addWidget(self.splitter, 1)

        self.param_line = QLabel("当前参数：未选择")
        self.param_line.setObjectName("paramLine")
        self.param_line.setMinimumHeight(28)
        outer.addWidget(self.param_line)

        self.log = LogBox()
        self.log.setMaximumHeight(135)
        outer.addWidget(self.group("读取日志", self.log))

        self.poll_timer = QTimer(self)
        self.poll_timer.timeout.connect(self.poll_once)

    def group(self, title: str, widget: QWidget) -> QFrame:
        box = QFrame()
        box.setObjectName("groupBox")
        layout = QVBoxLayout(box)
        layout.setContentsMargins(10, 8, 10, 10)
        layout.setSpacing(6)
        label = QLabel(title)
        label.setObjectName("groupTitle")
        label.setFixedHeight(24)
        label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        layout.addWidget(label, 0)
        layout.addWidget(widget, 1)
        return box

    def setup_monitor_table(self) -> None:
        self.table.setHorizontalHeaderLabels(["备注", "地址", "类型", "字节占用", "当前值"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setAlternatingRowColors(False)
        self.table.horizontalHeader().setSectionResizeMode(COL_NOTE, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(COL_ADDR, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(COL_TYPE, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(COL_SIZE, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(COL_VALUE, QHeaderView.Stretch)

    def build_item_payload(self, spec: AddressSpec) -> dict:
        card = self.canvas.card_for(spec)
        geometry = None
        if card is not None:
            geo = card.geometry()
            geometry = {"x": geo.x(), "y": geo.y(), "w": geo.width(), "h": geo.height()}
        return {
            "area": spec.area,
            "dtype": spec.dtype,
            "db": spec.db,
            "byte": spec.byte,
            "bit": spec.bit,
            "length": spec.length,
            "note": self.notes.get(spec.key, ""),
            "geometry": geometry,
        }

    def export_monitor_config(self) -> dict:
        poll_ms = 200
        text = self.poll_combo.currentText() if hasattr(self, "poll_combo") else "200 ms"
        if text and text.split():
            poll_ms = int(text.split()[0])
        return {
            "poll_ms": poll_ms,
            "items": [self.build_item_payload(spec) for spec in self.rows],
        }

    def clear_addresses(self) -> None:
        while self.rows:
            self.delete_address(len(self.rows) - 1)

    def import_monitor_config(self, config: dict) -> None:
        self.clear_addresses()
        poll_ms = int(config.get("poll_ms", 200))
        if hasattr(self, "poll_combo"):
            self.poll_combo.setCurrentText(f"{poll_ms} ms")
        for item in config.get("items", []):
            spec = make_spec(
                area=item["area"],
                dtype=item["dtype"],
                db=int(item.get("db", 0)),
                byte=int(item.get("byte", 0)),
                bit=int(item.get("bit", 0)),
                length=int(item.get("length", 20)),
                label=type_label(item["area"], item["dtype"]),
            )
            note = item.get("note", "")
            value = self.safe_read_spec_value(spec)
            self.add_address(spec, value, note)
            geometry = item.get("geometry") or {}
            card = self.canvas.card_for(spec)
            if card and geometry:
                width = max(card.minimumWidth(), int(geometry.get("w", card.width())))
                height = max(card.minimumHeight(), int(geometry.get("h", card.height())))
                max_x = max(8, self.canvas.width() - width - 8)
                max_y = max(8, self.canvas.height() - height - 8)
                x = max(8, min(int(geometry.get("x", card.x())), max_x))
                y = max(8, min(int(geometry.get("y", card.y())), max_y))
                card.setGeometry(x, y, width, height)
                self.canvas.resolve_overlap(card)
        self.log.append_log(f"已恢复监控块 {len(self.rows)} 个")

    def shutdown(self) -> None:
        self.poll_timer.stop()

    def selected_row(self) -> Optional[int]:
        table = self.table
        row = table.currentRow()
        if row < 0 or row >= len(self.rows):
            return None
        return row

    def duplicate_spec_exists(self, spec: AddressSpec, skip_row: Optional[int] = None) -> bool:
        for index, item in enumerate(self.rows):
            if skip_row is not None and index == skip_row:
                continue
            if item.key == spec.key:
                return True
        return False

    def show_duplicate_spec_message(self, spec: AddressSpec) -> None:
        QMessageBox.information(self, "提示", f"{spec.address} 已经在监控地址中。")

    def current_value_text(self, row: int) -> str:
        item = self.table.item(row, COL_VALUE)
        return item.text() if item else ""

    def safe_read_spec_value(self, spec: AddressSpec):
        try:
            return self.read_spec_value(spec)
        except Exception as exc:
            return f"ERR {exc}"

    def update_row_display(self, row: int, spec: AddressSpec, note: str, value) -> None:
        self.table.item(row, COL_NOTE).setText(note)
        self.table.item(row, COL_ADDR).setText(spec.address)
        self.table.item(row, COL_TYPE).setText(spec.display_type)
        self.table.item(row, COL_SIZE).setText(str(spec.size_bytes))
        self.table.item(row, COL_VALUE).setText(str(value))

    def write_spec_and_refresh(self, row: int, value, action_name: str) -> bool:
        spec = self.rows[row]
        try:
            self.write_spec_value(spec, value)
            actual_value = self.read_spec_value(spec)
            self.refresh_table_value(row, actual_value, flash=True)
            self.log.append_log(f"{action_name} {spec.address} = {actual_value}")
            return True
        except Exception as exc:
            fallback_value = self.safe_read_spec_value(spec)
            if not (isinstance(fallback_value, str) and fallback_value.startswith("ERR ")):
                self.refresh_table_value(row, fallback_value, flash=False)
            self.log.append_log(f"{action_name}失败 {spec.address}: {exc}")
            return False

    def add_address(self, spec: AddressSpec, value="", note: str = "") -> None:
        if self.duplicate_spec_exists(spec):
            self.show_duplicate_spec_message(spec)
            return
        self.notes[spec.key] = note
        self.rows.append(spec)
        row = self.table.rowCount()
        self.table.insertRow(row)
        for col, text in enumerate([note, spec.address, spec.display_type, str(spec.size_bytes), str(value)]):
            item = QTableWidgetItem(text)
            if col == COL_VALUE:
                item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            self.table.setItem(row, col, item)
        self.canvas.add_card(spec, value, note)
        self.last_values[spec.key] = value
        self.log.append_log(f"加入监控 {spec.address} / {spec.display_type} / 占用 {spec.size_bytes} 字节")
        self.select_spec(spec)

    def refresh_table_value(self, row: int, value, flash: bool = True) -> None:
        if 0 <= row < self.table.rowCount():
            self.table.item(row, COL_VALUE).setText(str(value))
            spec = self.rows[row]
            self.canvas.set_card_value(spec, value, flash=flash)
            if self.table.currentRow() == row:
                self.update_param_line(spec, value)

    def set_poll_interval(self, text: str) -> None:
        ms = int(text.split()[0])
        self.poll_timer.start(ms)
        self.log.append_log(f"轮询周期设置为 {ms} ms")

    def configure_monitor_interactions(self, can_write_value: bool) -> None:
        self.can_write_value = can_write_value
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.open_table_menu)
        self.table.itemSelectionChanged.connect(self.update_selection_from_table)
        self.canvas.cardSelected.connect(self.select_card)
        self.canvas.cardActivated.connect(self.activate_card)
        self.canvas.cardValueRequested.connect(self.edit_card_value)
        self.canvas.cardValueSubmitted.connect(self.commit_card_value)
        self.canvas.cardContextRequested.connect(self.open_card_menu)

    def read_spec_value(self, spec: AddressSpec):
        raise NotImplementedError

    def write_spec_value(self, spec: AddressSpec, value) -> None:
        raise RuntimeError("当前模式不支持写入")

    def select_spec(self, spec: AddressSpec) -> None:
        for row, row_spec in enumerate(self.rows):
            if row_spec.key == spec.key:
                self.table.selectRow(row)
                value = self.current_value_text(row)
                self.update_param_line(row_spec, value)
                card = self.canvas.card_for(row_spec)
                if card:
                    card.raise_()
                return

    def select_card(self, card: MonitorCard) -> None:
        self.select_spec(card.spec)

    def activate_card(self, card: MonitorCard) -> None:
        self.select_spec(card.spec)
        row = self.row_for_spec(card.spec)
        if row is not None:
            self.edit_card_parameters(row)

    def edit_card_value(self, card: MonitorCard) -> None:
        self.select_spec(card.spec)
        if not self.can_write_value:
            return
        row = self.row_for_spec(card.spec)
        if row is not None:
            spec = self.rows[row]
            if spec.dtype == "BOOL":
                self.toggle_bool_value(row)
            else:
                card.begin_inline_edit()

    def commit_card_value(self, card: MonitorCard, text: str) -> None:
        if not self.can_write_value:
            return
        row = self.row_for_spec(card.spec)
        if row is None:
            return
        self.write_spec_and_refresh(row, text, "修改")

    def update_selection_from_table(self) -> None:
        row = self.selected_row()
        if row is None:
            self.param_line.setText("当前参数：未选择")
            return
        spec = self.rows[row]
        value = self.current_value_text(row)
        self.update_param_line(spec, value)

    def update_param_line(self, spec: AddressSpec, value="") -> None:
        note = self.notes.get(spec.key, "")
        note_part = f"备注 {note}    " if note else ""
        self.param_line.setText(
            f"当前参数：{note_part}地址 {spec.address}    类型 {spec.display_type}    字节占用 {spec.size_bytes}    当前值 {value}"
        )

    def open_table_menu(self, pos) -> None:
        row = self.table.rowAt(pos.y())
        if row < 0 or row >= len(self.rows):
            return
        self.table.selectRow(row)
        menu = QMenu(self)
        refresh_action = menu.addAction("刷新当前")
        edit_note_action = menu.addAction("修改备注")
        edit_addr_action = menu.addAction("修改地址/类型")
        edit_value_action = None
        if self.can_write_value:
            edit_value_action = menu.addAction("修改当前值")
        delete_action = menu.addAction("删除监控")
        action = menu.exec_(self.table.viewport().mapToGlobal(pos))
        if action == refresh_action:
            self.refresh_row(row)
        elif action == edit_note_action:
            self.edit_note(row)
        elif action == edit_addr_action:
            self.edit_address(row)
        elif edit_value_action is not None and action == edit_value_action:
            self.start_value_edit(row)
        elif action == delete_action:
            self.delete_address(row)

    def open_card_menu(self, card: MonitorCard, global_pos: QPoint) -> None:
        self.select_spec(card.spec)
        row = self.row_for_spec(card.spec)
        if row is None:
            return
        menu = QMenu(self)
        refresh_action = menu.addAction("刷新当前")
        edit_note_action = menu.addAction("修改备注")
        edit_addr_action = menu.addAction("修改地址/类型")
        edit_value_action = None
        if self.can_write_value:
            edit_value_action = menu.addAction("修改当前值")
        delete_action = menu.addAction("删除模块")
        action = menu.exec_(global_pos)
        if action == refresh_action:
            self.refresh_row(row)
        elif action == edit_note_action:
            self.edit_note(row)
        elif action == edit_addr_action:
            self.edit_address(row)
        elif edit_value_action is not None and action == edit_value_action:
            self.start_value_edit(row)
        elif action == delete_action:
            self.delete_address(row)

    def row_for_spec(self, spec: AddressSpec) -> Optional[int]:
        for row, row_spec in enumerate(self.rows):
            if row_spec.key == spec.key:
                return row
        return None

    def refresh_row(self, row: int) -> None:
        if row < 0 or row >= len(self.rows):
            return
        spec = self.rows[row]
        try:
            value = self.read_spec_value(spec)
            self.refresh_table_value(row, value, flash=True)
            self.log.append_log(f"刷新 {spec.address} = {value}")
        except Exception as exc:
            self.refresh_table_value(row, f"ERR {exc}", flash=False)
            self.log.append_log(f"刷新失败 {spec.address}: {exc}")

    def start_value_edit(self, row: int) -> None:
        if row < 0 or row >= len(self.rows):
            return
        spec = self.rows[row]
        if spec.dtype == "BOOL":
            self.toggle_bool_value(row)
            return
        card = self.canvas.card_for(spec)
        if card is not None:
            self.select_spec(spec)
            card.begin_inline_edit()

    def toggle_bool_value(self, row: int) -> None:
        if row < 0 or row >= len(self.rows):
            return
        spec = self.rows[row]
        current = self.safe_read_spec_value(spec)
        if isinstance(current, str) and current.startswith("ERR "):
            self.log.append_log(f"切换失败 {spec.address}: {current[4:]}")
            return
        current_on = str(current).strip().lower() in {"1", "true", "on", "yes"}
        self.write_spec_and_refresh(row, "0" if current_on else "1", "切换")

    def edit_address(self, row: int) -> None:
        if row < 0 or row >= len(self.rows):
            return
        old_spec = self.rows[row]
        dialog = AddressEditDialog(self, "修改地址/类型", old_spec)
        if dialog.exec_() != QDialog.Accepted:
            return
        new_spec = dialog.spec()
        if self.duplicate_spec_exists(new_spec, skip_row=row):
            self.show_duplicate_spec_message(new_spec)
            return
        value = self.safe_read_spec_value(new_spec)
        note = self.notes.pop(old_spec.key, "")
        self.notes[new_spec.key] = note
        self.rows[row] = new_spec
        self.update_row_display(row, new_spec, note, value)
        self.canvas.update_card_spec(old_spec, new_spec, value, note)
        self.select_spec(new_spec)
        self.log.append_log(f"修改监控 {old_spec.address} -> {new_spec.address} / {new_spec.display_type}")

    def edit_value(self, row: int) -> None:
        if row < 0 or row >= len(self.rows):
            return
        self.start_value_edit(row)

    def edit_card_parameters(self, row: int) -> None:
        if row < 0 or row >= len(self.rows):
            return
        old_spec = self.rows[row]
        old_value = self.current_value_text(row)
        old_note = self.notes.get(old_spec.key, "")
        dialog = CardParamDialog(self, old_spec, old_value, self.can_write_value, old_note)
        if dialog.exec_() != QDialog.Accepted:
            return

        new_spec = dialog.spec()
        new_note = dialog.note_text()
        if self.duplicate_spec_exists(new_spec, skip_row=row):
            self.show_duplicate_spec_message(new_spec)
            return

        if self.can_write_value:
            try:
                self.write_spec_value(new_spec, dialog.value_text())
            except Exception as exc:
                value = f"ERR {exc}"
            else:
                value = self.safe_read_spec_value(new_spec)
        else:
            value = self.safe_read_spec_value(new_spec)

        self.rows[row] = new_spec
        self.notes.pop(old_spec.key, None)
        self.notes[new_spec.key] = new_note
        self.update_row_display(row, new_spec, new_note, value)
        self.canvas.update_card_spec(old_spec, new_spec, value, new_note)
        self.last_values.pop(old_spec.key, None)
        self.last_values[new_spec.key] = value
        self.select_spec(new_spec)
        self.canvas.set_card_value(new_spec, value, flash=self.can_write_value)
        self.log.append_log(f"修改模块参数 {old_spec.address} -> {new_spec.address} / {new_spec.display_type} / {value}")

    def edit_note(self, row: int) -> None:
        if row < 0 or row >= len(self.rows):
            return
        spec = self.rows[row]
        old_note = self.notes.get(spec.key, "")
        text, ok = QInputDialog.getText(self, "修改备注", f"{spec.address} 备注", text=old_note)
        if not ok:
            return
        note = text.strip()
        self.notes[spec.key] = note
        self.table.item(row, COL_NOTE).setText(note)
        self.canvas.set_card_note(spec, note)
        value = self.current_value_text(row)
        self.update_param_line(spec, value)
        self.log.append_log(f"修改备注 {spec.address} = {note or '空'}")

    def delete_address(self, row: int) -> None:
        if row < 0 or row >= len(self.rows):
            return
        spec = self.rows.pop(row)
        self.table.removeRow(row)
        self.canvas.remove_card(spec)
        self.last_values.pop(spec.key, None)
        self.notes.pop(spec.key, None)
        self.param_line.setText("当前参数：未选择")
        self.log.append_log(f"删除监控 {spec.address}")

    def poll_once(self) -> None:
        raise NotImplementedError


class SimulatorWorkspace(BaseWorkspace):
    def __init__(self, back_callback: Callable[[], None]) -> None:
        super().__init__("SIEMENS S7 PLC SIMULATOR", "S7 / ISO-on-TCP virtual PLC")
        self.back_callback = back_callback
        self.server = Snap7VirtualServer(self.memory)
        self.build_top()
        self.build_body()
        self.status_label.setText("未启动")
        self.poll_timer.start(200)

    def build_top(self) -> None:
        layout = QHBoxLayout(self.top_bar)
        layout.setContentsMargins(10, 8, 10, 8)
        self.ip_edit = QLineEdit("127.0.0.1")
        self.port_spin = QSpinBox()
        self.port_spin.setRange(1, 65535)
        self.port_spin.setValue(preferred_sim_port())
        for w in [self.ip_edit, self.port_spin]:
            w.setFixedHeight(28)
        start_btn = QPushButton("启动 PLC")
        test_btn = QPushButton("连接测试")
        stop_btn = QPushButton("停止")
        save_btn = QPushButton("保存内存")
        load_btn = QPushButton("加载内存")
        back_btn = QPushButton("返回")
        start_btn.clicked.connect(self.start_server)
        test_btn.clicked.connect(self.test_sim_connection)
        stop_btn.clicked.connect(self.stop_server)
        save_btn.clicked.connect(self.save_memory)
        load_btn.clicked.connect(self.load_memory)
        back_btn.clicked.connect(self.back_callback)
        layout.addWidget(QLabel("PLC IP"))
        layout.addWidget(self.ip_edit)
        layout.addWidget(QLabel("端口"))
        layout.addWidget(self.port_spin)
        layout.addWidget(start_btn)
        layout.addWidget(test_btn)
        layout.addWidget(stop_btn)
        layout.addWidget(save_btn)
        layout.addWidget(load_btn)
        layout.addStretch(1)
        layout.addWidget(back_btn)

    def build_body(self) -> None:
        left = QVBoxLayout(self.left_panel)
        left.setContentsMargins(0, 0, 6, 0)
        form = QWidget()
        grid = QGridLayout(form)
        grid.setContentsMargins(8, 8, 8, 8)
        self.builder = AddressBuilder()
        self.value_edit = QLineEdit("0")
        add_btn = QPushButton("加地址")
        write_btn = QPushButton("写入")
        read_btn = QPushButton("读取")
        refresh_btn = QPushButton("刷新")
        add_btn.clicked.connect(self.add_current)
        write_btn.clicked.connect(self.write_current)
        read_btn.clicked.connect(self.read_current)
        refresh_btn.clicked.connect(self.refresh_all)
        grid.addWidget(QLabel("地址"), 0, 0)
        grid.addWidget(self.builder, 0, 1, 1, 4)
        grid.addWidget(add_btn, 0, 5)
        grid.addWidget(QLabel("值"), 1, 0)
        grid.addWidget(self.value_edit, 1, 1, 1, 4)
        grid.addWidget(write_btn, 1, 5)
        grid.addWidget(read_btn, 0, 6)
        grid.addWidget(refresh_btn, 1, 6)
        left.addWidget(self.group("PLC 内存", form))

        self.table = QTableWidget(0, 5)
        self.setup_monitor_table()
        self.table.itemDoubleClicked.connect(self.edit_table_value)
        left.addWidget(self.group("监控地址", self.table), 1)

        right = QVBoxLayout(self.right_panel)
        right.setContentsMargins(6, 0, 0, 0)
        toolbar = QWidget()
        row = QHBoxLayout(toolbar)
        row.setContentsMargins(0, 0, 0, 0)
        self.poll_combo = QComboBox()
        self.poll_combo.addItems(["50 ms", "100 ms", "200 ms", "500 ms", "1000 ms"])
        self.poll_combo.setCurrentText("200 ms")
        self.poll_combo.currentTextChanged.connect(self.set_poll_interval)
        row.addWidget(QLabel("轮询"))
        row.addWidget(self.poll_combo)
        row.addStretch(1)
        right.addWidget(toolbar)
        self.canvas = MonitorCanvas()
        right.addWidget(self.group("监控模块", self.canvas), 1)
        self.configure_monitor_interactions(can_write_value=True)

    def start_server(self) -> None:
        port = self.port_spin.value()
        try:
            self.server.start(port)
            lan_hint = local_ipv4_hint()
            self.status_label.setText(f"运行中 0.0.0.0:{port}")
            self.log.append_log(f"虚拟 PLC 已启动，监听端口 {port}")
            self.log.append_log(f"本机软件连接 127.0.0.1:{port}；其他电脑连接本机局域网 IP: {lan_hint}:{port}")
        except Exception as exc:
            self.status_label.setText("启动失败")
            QMessageBox.critical(self, "启动 PLC 失败", str(exc))
            self.log.append_log(f"启动 PLC 失败: {exc}")

    def test_sim_connection(self) -> None:
        port = self.port_spin.value()
        if not self.server.running():
            if tcp_port_is_listening(port):
                owner = describe_port_owner(port)
                QMessageBox.warning(self, "连接测试", f"端口 {port} 有服务在监听，但不是当前模拟 PLC：{owner}")
                self.log.append_log(f"模拟 PLC 连接测试：端口 {port} 被占用，{owner}")
            else:
                QMessageBox.information(self, "连接测试", f"端口 {port} 没有模拟 PLC 服务，请先点击“启动 PLC”。")
                self.log.append_log(f"模拟 PLC 连接测试：端口 {port} 未监听")
            return
        probe = RealPlcClient()
        try:
            probe.connect("127.0.0.1", 0, 1, port)
            QMessageBox.information(self, "连接测试成功", f"本机 127.0.0.1:{port} 可以连接模拟 PLC。")
            self.log.append_log(f"模拟 PLC 连接测试成功: 127.0.0.1:{port}")
        except Exception as exc:
            QMessageBox.critical(self, "连接测试失败", str(exc))
            self.log.append_log(f"模拟 PLC 连接测试失败: {exc}")
        finally:
            probe.disconnect()

    def stop_server(self, silent: bool = False) -> None:
        self.server.stop()
        self.status_label.setText("未启动")
        if not silent:
            self.log.append_log("虚拟 PLC 已停止")

    def save_memory(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "保存配置", str(STATE_FILE), "JSON (*.json)")
        if not path:
            return
        payload = {
            "kind": "s7-sim-state",
            "version": 1,
            "memory": self.memory.to_json(),
            "simulator": {
                "ip": self.ip_edit.text().strip(),
                "port": self.port_spin.value(),
                "monitor": self.export_monitor_config(),
            },
        }
        Path(path).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        self.log.append_log(f"配置已保存: {path}")

    def load_memory(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "加载配置", str(STATE_FILE), "JSON (*.json)")
        if not path:
            return
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        if {"db", "m", "i", "q"}.issubset(payload.keys()):
            self.memory.load_json(payload)
            self.refresh_all()
            self.log.append_log(f"已加载旧版内存文件: {path}")
            return
        memory_payload = payload.get("memory", {})
        sim_payload = payload.get("simulator", {})
        self.memory.load_json(memory_payload)
        if sim_payload.get("ip"):
            self.ip_edit.setText(str(sim_payload["ip"]))
        if sim_payload.get("port"):
            self.port_spin.setValue(int(sim_payload["port"]))
        self.import_monitor_config(sim_payload.get("monitor", {}))
        self.refresh_all()
        self.log.append_log(f"配置已加载: {path}")

    def add_current(self) -> None:
        spec = self.builder.spec()
        try:
            value = self.memory.read(spec)
        except Exception:
            value = ""
        self.add_address(spec, value)

    def read_spec_value(self, spec: AddressSpec):
        return self.memory.read(spec)

    def write_spec_value(self, spec: AddressSpec, value) -> None:
        self.memory.write(spec, value)

    def write_current(self) -> None:
        spec = self.builder.spec()
        try:
            self.memory.write(spec, self.value_edit.text())
            value = self.memory.read(spec)
            self.log.append_log(f"写入 {spec.address} = {value}")
            for i, row_spec in enumerate(self.rows):
                if row_spec.key == spec.key:
                    self.refresh_table_value(i, value)
        except Exception as exc:
            QMessageBox.critical(self, "写入失败", str(exc))
            self.log.append_log(f"写入失败 {spec.address}: {exc}")

    def read_current(self) -> None:
        spec = self.builder.spec()
        try:
            value = self.memory.read(spec)
            self.value_edit.setText(str(value))
            self.log.append_log(f"读取 {spec.address} = {value}")
        except Exception as exc:
            QMessageBox.critical(self, "读取失败", str(exc))
            self.log.append_log(f"读取失败 {spec.address}: {exc}")

    def refresh_all(self) -> None:
        for i, spec in enumerate(self.rows):
            try:
                self.refresh_table_value(i, self.memory.read(spec), flash=False)
            except Exception as exc:
                self.refresh_table_value(i, f"ERR {exc}", flash=False)

    def edit_table_value(self, item: QTableWidgetItem) -> None:
        if item.column() != COL_VALUE:
            return
        self.start_value_edit(item.row())

    def poll_once(self) -> None:
        for i, spec in enumerate(self.rows):
            try:
                value = self.memory.read(spec)
                old = self.last_values.get(spec.key, None)
                self.last_values[spec.key] = value
                changed = old is not None and old != value
                self.refresh_table_value(i, value, flash=changed)
                if changed:
                    self.log.append_log(f"{spec.address} 改变: {old} -> {value}")
            except Exception as exc:
                self.refresh_table_value(i, f"ERR {exc}", flash=False)

    def shutdown(self) -> None:
        super().shutdown()
        self.stop_server(silent=True)


class MonitorWorkspace(BaseWorkspace):
    def __init__(self, back_callback: Callable[[], None]) -> None:
        super().__init__("SIEMENS S7 I/O MONITOR", "Read-only monitor for real PLC DB/M/I/Q addresses")
        self.back_callback = back_callback
        self.client = RealPlcClient()
        self.build_top()
        self.build_body()
        self.status_label.setText("未连接真实 PLC")
        self.poll_timer.start(200)

    def build_top(self) -> None:
        layout = QHBoxLayout(self.top_bar)
        layout.setContentsMargins(10, 8, 10, 8)
        self.ip_edit = QLineEdit("127.0.0.1")
        self.port_spin = QSpinBox()
        self.port_spin.setRange(1, 65535)
        self.port_spin.setValue(102)
        self.rack_spin = QSpinBox()
        self.rack_spin.setRange(0, 16)
        self.slot_spin = QSpinBox()
        self.slot_spin.setRange(0, 16)
        self.slot_spin.setValue(1)
        test_btn = QPushButton("连接测试")
        connect_btn = QPushButton("连接PLC")
        disconnect_btn = QPushButton("断开")
        back_btn = QPushButton("返回")
        test_btn.setMinimumWidth(92)
        connect_btn.setMinimumWidth(92)
        test_btn.clicked.connect(self.test_plc_connection)
        connect_btn.clicked.connect(self.connect_plc)
        disconnect_btn.clicked.connect(self.disconnect_plc)
        back_btn.clicked.connect(self.back_callback)
        layout.addWidget(QLabel("真实PLC"))
        layout.addWidget(QLabel("IP"))
        layout.addWidget(self.ip_edit)
        layout.addWidget(QLabel("端口"))
        layout.addWidget(self.port_spin)
        layout.addWidget(QLabel("Rack"))
        layout.addWidget(self.rack_spin)
        layout.addWidget(QLabel("Slot"))
        layout.addWidget(self.slot_spin)
        layout.addWidget(test_btn)
        layout.addWidget(connect_btn)
        layout.addWidget(disconnect_btn)
        layout.addStretch(1)
        layout.addWidget(back_btn)

    def build_body(self) -> None:
        left = QVBoxLayout(self.left_panel)
        left.setContentsMargins(0, 0, 6, 0)
        form = QWidget()
        grid = QGridLayout(form)
        grid.setContentsMargins(8, 8, 8, 8)
        self.builder = AddressBuilder()
        read_btn = QPushButton("读取")
        add_btn = QPushButton("加入监控")
        read_btn.clicked.connect(self.read_current)
        add_btn.clicked.connect(self.add_current)
        grid.addWidget(QLabel("地址"), 0, 0)
        grid.addWidget(self.builder, 0, 1, 1, 4)
        grid.addWidget(read_btn, 0, 5)
        grid.addWidget(add_btn, 0, 6)
        left.addWidget(self.group("I/O 监控", form))
        self.table = QTableWidget(0, 5)
        self.setup_monitor_table()
        left.addWidget(self.group("监控地址", self.table), 1)

        right = QVBoxLayout(self.right_panel)
        right.setContentsMargins(6, 0, 0, 0)
        toolbar = QWidget()
        row = QHBoxLayout(toolbar)
        row.setContentsMargins(0, 0, 0, 0)
        self.poll_combo = QComboBox()
        self.poll_combo.addItems(["50 ms", "100 ms", "200 ms", "500 ms", "1000 ms"])
        self.poll_combo.setCurrentText("200 ms")
        self.poll_combo.currentTextChanged.connect(self.set_poll_interval)
        row.addWidget(QLabel("轮询"))
        row.addWidget(self.poll_combo)
        row.addStretch(1)
        right.addWidget(toolbar)
        self.canvas = MonitorCanvas()
        right.addWidget(self.group("监控模块", self.canvas), 1)
        self.configure_monitor_interactions(can_write_value=False)

    def connect_plc(self) -> None:
        try:
            self.client.connect(self.ip_edit.text().strip(), self.rack_spin.value(), self.slot_spin.value(), self.port_spin.value())
            self.status_label.setText(f"已连接 {self.ip_edit.text().strip()}")
            self.log.append_log(f"连接真实 PLC 成功: {self.ip_edit.text().strip()}:{self.port_spin.value()}")
        except Exception as exc:
            self.status_label.setText("连接失败")
            QMessageBox.critical(self, "连接 PLC 失败", str(exc))
            self.log.append_log(f"连接失败: {exc}")

    def test_plc_connection(self) -> None:
        ip = self.ip_edit.text().strip()
        port = self.port_spin.value()
        rack = self.rack_spin.value()
        slot = self.slot_spin.value()
        probe = RealPlcClient()
        try:
            probe.connect(ip, rack, slot, port)
            QMessageBox.information(self, "连接测试成功", f"{ip}:{port} Rack={rack} Slot={slot} 可以连接。")
            self.log.append_log(f"连接测试成功: {ip}:{port} Rack={rack} Slot={slot}")
        except Exception as exc:
            QMessageBox.critical(self, "连接测试失败", str(exc))
            self.log.append_log(f"连接测试失败: {ip}:{port} Rack={rack} Slot={slot} / {exc}")
        finally:
            probe.disconnect()

    def disconnect_plc(self, silent: bool = False) -> None:
        self.client.disconnect()
        self.status_label.setText("未连接真实 PLC")
        if not silent:
            self.log.append_log("已断开真实 PLC")

    def read_current(self) -> None:
        spec = self.builder.spec()
        try:
            value = self.client.read(spec)
            self.log.append_log(f"读取真实 PLC {spec.address} = {value}")
            QMessageBox.information(self, "读取结果", f"{spec.address} = {value}")
        except Exception as exc:
            QMessageBox.critical(self, "读取失败", str(exc))
            self.log.append_log(f"读取失败 {spec.address}: {exc}")

    def add_current(self) -> None:
        spec = self.builder.spec()
        value = ""
        try:
            value = self.client.read(spec)
        except Exception:
            value = "ERR 请先连接PLC"
        self.add_address(spec, value)

    def read_spec_value(self, spec: AddressSpec):
        return self.client.read(spec)

    def poll_once(self) -> None:
        for i, spec in enumerate(self.rows):
            try:
                value = self.client.read(spec)
                old = self.last_values.get(spec.key, None)
                self.last_values[spec.key] = value
                changed = old is not None and old != value
                self.refresh_table_value(i, value, flash=changed)
                if changed:
                    self.log.append_log(f"{spec.address} 改变: {old} -> {value}")
            except Exception as exc:
                self.refresh_table_value(i, f"ERR {exc}", flash=False)

    def shutdown(self) -> None:
        super().shutdown()
        self.disconnect_plc(silent=True)


class StartPage(QWidget):
    def __init__(self, open_sim: Callable[[], None], open_monitor: Callable[[], None]) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(60, 60, 60, 60)
        layout.setSpacing(20)
        title = QLabel("SIEMENS S7 工具")
        title.setObjectName("startTitle")
        subtitle = QLabel("选择启动模式")
        subtitle.setObjectName("subtitle")
        sim_btn = QPushButton("模拟 PLC")
        monitor_btn = QPushButton("I/O 监控")
        for btn in [sim_btn, monitor_btn]:
            btn.setMinimumHeight(72)
            btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        sim_btn.clicked.connect(open_sim)
        monitor_btn.clicked.connect(open_monitor)
        layout.addStretch(1)
        layout.addWidget(title)
        layout.addWidget(subtitle)
        layout.addWidget(sim_btn)
        layout.addWidget(monitor_btn)
        layout.addStretch(2)


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("西门子 S7 PLC 模拟 / I/O 监控")
        self.resize(1480, 900)
        self._shutdown_done = False
        self.stack = QStackedWidget()
        self.setCentralWidget(self.stack)
        self.start_page = StartPage(self.open_sim, self.open_monitor)
        self.sim_page = SimulatorWorkspace(self.open_start)
        self.monitor_page = MonitorWorkspace(self.open_start)
        self.stack.addWidget(self.start_page)
        self.stack.addWidget(self.sim_page)
        self.stack.addWidget(self.monitor_page)
        QApplication.instance().aboutToQuit.connect(self.shutdown)
        self.open_start()

    def open_start(self) -> None:
        self.stack.setCurrentWidget(self.start_page)

    def open_sim(self) -> None:
        self.stack.setCurrentWidget(self.sim_page)

    def open_monitor(self) -> None:
        self.stack.setCurrentWidget(self.monitor_page)

    def shutdown(self) -> None:
        if self._shutdown_done:
            return
        self._shutdown_done = True
        self.sim_page.shutdown()
        self.monitor_page.shutdown()

    def closeEvent(self, event) -> None:
        self.shutdown()
        super().closeEvent(event)


STYLE = """
QWidget {
    background: #101923;
    color: #f4f8ff;
    font-family: "Microsoft YaHei UI", "Segoe UI";
    font-size: 16px;
}
QPushButton {
    background: #31556d;
    border: 1px solid #5f88a6;
    border-radius: 4px;
    padding: 7px 14px;
    font-weight: 700;
    min-width: 72px;
}
QPushButton:hover { background: #3e6984; }
QPushButton:pressed { background: #263f51; }
QLineEdit, QSpinBox, QComboBox {
    background: #08111a;
    border: 1px solid #42647a;
    border-radius: 3px;
    padding: 4px 6px;
    min-height: 22px;
}
QTableWidget {
    background: #08111a;
    alternate-background-color: #08111a;
    color: #f4f8ff;
    selection-background-color: #347794;
    selection-color: #ffffff;
    gridline-color: #284559;
    border: 1px solid #34576d;
}
QTableWidget::item {
    background: #08111a;
    color: #f4f8ff;
    padding: 4px;
}
QTableWidget::item:selected {
    background: #347794;
    color: #ffffff;
}
QTableCornerButton::section {
    background: #263c4d;
    border: 1px solid #34576d;
}
QHeaderView::section {
    background: #263c4d;
    color: #f4f8ff;
    padding: 8px;
    border: 1px solid #34576d;
    font-weight: 700;
}
QTextEdit {
    background: #08111a;
    border: 1px solid #34576d;
}
#header, #topBar, #groupBox {
    background: #1a2a36;
    border: 1px solid #304c60;
    border-radius: 4px;
}
#appTitle {
    font-size: 26px;
    font-weight: 900;
    background: #152532;
}
#startTitle {
    font-size: 42px;
    font-weight: 900;
}
#subtitle {
    color: #a9c4dc;
    font-size: 17px;
}
#statusPill {
    color: #91c7ff;
    background: #132232;
    font-weight: 700;
    padding: 8px 10px;
}
#paramLine {
    color: #b9d4ea;
    background: #132330;
    border: 1px solid #304c60;
    border-radius: 4px;
    padding: 4px 8px;
}
#groupTitle {
    color: #ffd33d;
    background: transparent;
    padding: 0 4px 2px 4px;
    font-weight: 700;
    font-size: 15px;
}
#monitorCanvas {
    background: #08111a;
    border: 1px solid #34576d;
}
#monitorCard {
    background: #1a2c3a;
    border: 1px solid #5b82a0;
    border-radius: 3px;
}
#cardTitle {
    background: transparent;
    font-size: 18px;
    font-weight: 800;
}
#cardNote {
    background: transparent;
    color: #ffd33d;
    font-size: 13px;
    font-weight: 700;
}
#cardValue {
    background: #08111a;
    color: #95d6ff;
    font-size: 20px;
    font-weight: 900;
}
#cardEditor {
    background: #08111a;
    color: #95d6ff;
    font-size: 20px;
    font-weight: 900;
    border: 1px solid #5b82a0;
    padding: 0 4px;
}
"""


def run_app() -> int:
    app = QApplication(sys.argv)
    app.setStyleSheet(STYLE)
    window = MainWindow()
    window.show()
    return app.exec_()


main = run_app
