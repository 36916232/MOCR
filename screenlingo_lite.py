import ctypes
import ctypes.wintypes
import base64
import hashlib
import hmac
import io
import json
import logging
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from PIL import Image, ImageFilter, ImageOps
from PyQt6.QtCore import (
    QAbstractNativeEventFilter,
    QEvent,
    QPoint,
    QRect,
    QThread,
    Qt,
    QTimer,
    pyqtSignal,
)
from PyQt6.QtGui import QAction, QColor, QFont, QFontMetrics, QIcon, QPainter, QPen, QPixmap, QKeySequence
from PyQt6.QtWidgets import QGraphicsDropShadowEffect
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMenu,
    QPushButton,
    QKeySequenceEdit,
    QSystemTrayIcon,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)
from mss import mss
import pytesseract


APP_NAME = "MOCR"
APP_VERSION = "V1.0"
HOTKEY_ID = 0x534C
WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000
KEY_MAP = {
    "F1": 0x70,
    "F2": 0x71,
    "F3": 0x72,
    "F4": 0x73,
    "F5": 0x74,
    "F6": 0x75,
    "F7": 0x76,
    "F8": 0x77,
    "F9": 0x78,
    "F10": 0x79,
    "F11": 0x7A,
    "F12": 0x7B,
    "0": 0x30,
    "1": 0x31,
    "2": 0x32,
    "3": 0x33,
    "4": 0x34,
    "5": 0x35,
    "6": 0x36,
    "7": 0x37,
    "8": 0x38,
    "9": 0x39,
    "A": 0x41,
    "B": 0x42,
    "C": 0x43,
    "D": 0x44,
    "E": 0x45,
    "F": 0x46,
    "G": 0x47,
    "H": 0x48,
    "I": 0x49,
    "J": 0x4A,
    "K": 0x4B,
    "L": 0x4C,
    "M": 0x4D,
    "N": 0x4E,
    "O": 0x4F,
    "P": 0x50,
    "Q": 0x51,
    "R": 0x52,
    "S": 0x53,
    "T": 0x54,
    "U": 0x55,
    "V": 0x56,
    "W": 0x57,
    "X": 0x58,
    "Y": 0x59,
    "Z": 0x5A,
}


DEFAULT_CONFIG = {
    "hotkey": "F3",
    "hotkey_modifiers": [],
    "fallback_hotkeys": ["F4", "F2", "F8"],
    "mode": "ocr",
    "border_color": "#9ca3af",
    "target_lang": "zh",
    "ocr_lang": "eng+chi_sim",
    "ocr_engine": "tesseract",
    "tencent_accounts": [],
    "tencent_ocr_keys": [],
    "tesseract_path": "",
    "tencent_secret_id": "",
    "tencent_secret_key": "",
    "tencent_region": "ap-guangzhou",
    "auto_copy_translation": False,
    "auto_start": False,
    "preprocess_ocr": True,
}


def setup_dpi_awareness():
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass


def app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def resource_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return app_dir()


def candidate_base_dirs():
    base = app_dir()
    dirs = [user_config_dir(), base, base / "_internal", resource_dir()]
    seen = set()
    for item in dirs:
        key = str(item).lower()
        if key not in seen:
            seen.add(key)
            yield item


def load_config() -> dict:
    cfg = DEFAULT_CONFIG.copy()
    config_path = None
    for base in candidate_base_dirs():
        path = base / "config.json"
        if path.exists():
            config_path = path
            break
    if config_path:
        try:
            data = json.loads(config_path.read_text(encoding="utf-8"))
            cfg.update({k: v for k, v in data.items() if k in cfg})
        except Exception as exc:
            logging.warning("Failed to read config.json: %s", exc)
    return cfg


def config_path_for_write() -> Path:
    path = user_config_dir()
    path.mkdir(parents=True, exist_ok=True)
    return path / "config.json"


def user_config_dir() -> Path:
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / APP_NAME
    return Path.home() / f".{APP_NAME.lower()}"


def save_config(config: dict):
    data = DEFAULT_CONFIG.copy()
    data.update({k: v for k, v in config.items() if k in DEFAULT_CONFIG})
    config_path_for_write().write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def cjk_ratio(text: str) -> float:
    meaningful = [ch for ch in text if not ch.isspace()]
    if not meaningful:
        return 0.0
    cjk = [ch for ch in meaningful if "\u4e00" <= ch <= "\u9fff"]
    return len(cjk) / len(meaningful)


def has_cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in text)


def parse_credential_lines(raw: str):
    keys = []
    for line in (raw or "").splitlines():
        item = line.strip()
        if not item:
            continue
        if "|" in item:
            sid, skey = item.split("|", 1)
        elif "," in item:
            sid, skey = item.split(",", 1)
        else:
            continue
        sid = sid.strip()
        skey = skey.strip()
        if sid and skey:
            keys.append({"secret_id": sid, "secret_key": skey})
    return keys


def normalize_tencent_accounts(config: dict):
    accounts = []
    for item in config.get("tencent_accounts") or []:
        sid = str(item.get("secret_id", "")).strip()
        skey = str(item.get("secret_key", "")).strip()
        if not sid or not skey:
            continue
        accounts.append(
            {
                "name": str(item.get("name") or f"账号 {len(accounts) + 1}").strip(),
                "secret_id": sid,
                "secret_key": skey,
                "enabled": bool(item.get("enabled", True)),
            }
        )
    old_sid = str(config.get("tencent_secret_id", "")).strip()
    old_skey = str(config.get("tencent_secret_key", "")).strip()
    if old_sid and old_skey and not any(item["secret_id"] == old_sid for item in accounts):
        accounts.append({"name": "默认账号", "secret_id": old_sid, "secret_key": old_skey, "enabled": True})
    return accounts


def first_enabled_tencent_account(config: dict) -> dict:
    accounts = normalize_tencent_accounts(config)
    for account in accounts:
        if account.get("enabled", True):
            return account
    return {}


def credential_lines(keys) -> str:
    return "\n".join(f"{item.get('secret_id','')}|{item.get('secret_key','')}" for item in keys or [])


def tencent_api_request(service: str, action: str, version: str, region: str, secret_id: str, secret_key: str, payload: dict) -> dict:
    host = f"{service}.tencentcloudapi.com"
    endpoint = f"https://{host}"
    timestamp = int(time.time())
    date = time.strftime("%Y-%m-%d", time.gmtime(timestamp))
    payload_json = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    hashed_payload = hashlib.sha256(payload_json.encode("utf-8")).hexdigest()
    canonical_request = "\n".join(
        [
            "POST",
            "/",
            "",
            f"content-type:application/json; charset=utf-8\nhost:{host}\n",
            "content-type;host",
            hashed_payload,
        ]
    )
    algorithm = "TC3-HMAC-SHA256"
    credential_scope = f"{date}/{service}/tc3_request"
    string_to_sign = "\n".join(
        [
            algorithm,
            str(timestamp),
            credential_scope,
            hashlib.sha256(canonical_request.encode("utf-8")).hexdigest(),
        ]
    )

    def sign(key, msg):
        return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()

    secret_date = sign(("TC3" + secret_key).encode("utf-8"), date)
    secret_service = sign(secret_date, service)
    secret_signing = sign(secret_service, "tc3_request")
    signature = hmac.new(secret_signing, string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
    authorization = (
        f"{algorithm} Credential={secret_id}/{credential_scope}, "
        f"SignedHeaders=content-type;host, Signature={signature}"
    )
    headers = {
        "Authorization": authorization,
        "Content-Type": "application/json; charset=utf-8",
        "Host": host,
        "X-TC-Action": action,
        "X-TC-Timestamp": str(timestamp),
        "X-TC-Version": version,
        "X-TC-Region": region,
    }
    request = urllib.request.Request(endpoint, data=payload_json.encode("utf-8"), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=8) as resp:
            data = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        data = exc.read().decode("utf-8", errors="replace")
    result = json.loads(data)
    response = result.get("Response", result)
    if "Error" in response:
        error = response["Error"]
        raise RuntimeError(f"{error.get('Code', 'Error')}: {error.get('Message', '')}")
    return response


def normalize_modifiers(modifiers) -> int:
    mods = MOD_NOREPEAT
    for item in modifiers or []:
        name = str(item).strip().upper()
        if name == "CTRL":
            mods |= MOD_CONTROL
        elif name == "ALT":
            mods |= MOD_ALT
        elif name == "SHIFT":
            mods |= MOD_SHIFT
        elif name == "WIN":
            mods |= MOD_WIN
    return mods


def hotkey_text(key: str, modifiers) -> str:
    parts = [str(m).strip().title() for m in modifiers or [] if str(m).strip()]
    parts.append(key.upper())
    return "+".join(parts)


def parse_hotkey_sequence(text: str):
    if not text:
        return "F3", []
    parts = [part.strip() for part in text.replace(" ", "").split("+") if part.strip()]
    if not parts:
        return "F3", []
    key = parts[-1].upper()
    modifier_names = []
    for item in parts[:-1]:
        upper = item.upper()
        if upper in ("CTRL", "CONTROL"):
            modifier_names.append("Ctrl")
        elif upper == "ALT":
            modifier_names.append("Alt")
        elif upper == "SHIFT":
            modifier_names.append("Shift")
        elif upper in ("META", "WIN", "WINDOWS"):
            modifier_names.append("Win")
    return key, modifier_names


def hotkey_to_sequence(key: str, modifiers) -> str:
    return hotkey_text(key, modifiers)


def parse_color(value: str, fallback="#9ca3af") -> QColor:
    color = QColor(value or fallback)
    if not color.isValid():
        color = QColor(fallback)
    return color


class HotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, callback):
        super().__init__()
        self._callback = callback

    def nativeEventFilter(self, event_type, message):
        if event_type in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            msg = ctypes.wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                self._callback()
                return True, 0
        return False, 0


class HotkeyManager:
    def __init__(self, app: QApplication, callback):
        self._app = app
        self._filter = HotkeyFilter(callback)
        self._app.installNativeEventFilter(self._filter)
        self.current_display = ""
        self.current_key = ""
        self.current_modifiers = []
        self._registered = False

    def register_first_available(self, key: str, modifiers, fallbacks) -> str:
        candidates = [(key, modifiers)] + [(candidate, []) for candidate in fallbacks or []]
        errors = []
        for candidate_key, candidate_modifiers in candidates:
            try:
                self.register(candidate_key, candidate_modifiers)
                return self.current_display
            except RuntimeError as exc:
                errors.append(str(exc))
        raise RuntimeError("\n".join(errors) or "没有可用快捷键。")

    def register(self, key: str, modifiers):
        self.unregister()
        vk = KEY_MAP.get(str(key).upper())
        if vk is None:
            raise RuntimeError(f"不支持这个快捷键：{key}")

        mods = normalize_modifiers(modifiers)
        if not ctypes.windll.user32.RegisterHotKey(None, HOTKEY_ID, mods, vk):
            err = ctypes.get_last_error()
            raise RuntimeError(f"快捷键 {hotkey_text(key, modifiers)} 已被占用。Windows 错误码：{err}")

        self._registered = True
        self.current_key = str(key).upper()
        self.current_modifiers = list(modifiers or [])
        self.current_display = hotkey_text(key, modifiers)

    def unregister(self):
        if self._registered:
            ctypes.windll.user32.UnregisterHotKey(None, HOTKEY_ID)
            self._registered = False


class HotkeySequenceEdit(QKeySequenceEdit):
    focused = pyqtSignal()
    blurred = pyqtSignal()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.focused.emit()

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.blurred.emit()


class Selector(QWidget):
    selected = pyqtSignal(QRect)
    cancelled = pyqtSignal()

    MIN_SIZE = 10

    def __init__(self):
        super().__init__()
        self._start = QPoint()
        self._end = QPoint()
        self._dragging = False
        self._rect = QRect()
        self._desktop_geometry = QApplication.primaryScreen().virtualGeometry()
        self._setup()

    def _setup(self):
        self.setGeometry(self._desktop_geometry)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setMouseTracking(True)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 92))

        if self._rect.isNull():
            self._draw_center_hint(painter)
            return

        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
        painter.fillRect(self._rect, Qt.GlobalColor.transparent)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)

        painter.setPen(QPen(QColor(34, 132, 255), 2))
        painter.drawRect(self._rect.adjusted(0, 0, -1, -1))

        label = f"{self._rect.width()} x {self._rect.height()}"
        self._draw_badge(painter, label, self._rect.right() - 92, self._rect.bottom() + 8)

    def _draw_center_hint(self, painter: QPainter):
        text = "拖动框选要识别的文字  |  Esc 取消"
        painter.setFont(QFont("Microsoft YaHei", 13))
        metrics = QFontMetrics(painter.font())
        w = metrics.horizontalAdvance(text) + 34
        h = metrics.height() + 20
        x = (self.width() - w) // 2
        y = (self.height() - h) // 2
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(20, 22, 28, 185))
        painter.drawRoundedRect(x, y, w, h, 8, 8)
        painter.setPen(QColor(245, 247, 250))
        painter.drawText(x, y, w, h, Qt.AlignmentFlag.AlignCenter, text)

    def _draw_badge(self, painter: QPainter, text: str, x: int, y: int):
        painter.setFont(QFont("Segoe UI", 10))
        metrics = QFontMetrics(painter.font())
        w = max(84, metrics.horizontalAdvance(text) + 18)
        h = metrics.height() + 10
        x = max(8, min(x, self.width() - w - 8))
        if y + h > self.height() - 8:
            y = self._rect.top() - h - 8
        y = max(8, y)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(20, 22, 28, 205))
        painter.drawRoundedRect(x, y, w, h, 6, 6)
        painter.setPen(QColor(255, 255, 255))
        painter.drawText(x, y, w, h, Qt.AlignmentFlag.AlignCenter, text)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._start = event.position().toPoint()
            self._end = self._start
            self._update_rect()
            self.update()
        elif event.button() == Qt.MouseButton.RightButton:
            self.cancelled.emit()

    def mouseMoveEvent(self, event):
        if self._dragging:
            self._end = event.position().toPoint()
            self._update_rect()
            self.update()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or not self._dragging:
            return
        self._dragging = False
        self._end = event.position().toPoint()
        self._update_rect()
        if self._rect.width() < self.MIN_SIZE or self._rect.height() < self.MIN_SIZE:
            self._rect = QRect()
            self.update()
            return

        global_rect = QRect(
            self._rect.left() + self._desktop_geometry.left(),
            self._rect.top() + self._desktop_geometry.top(),
            self._rect.width(),
            self._rect.height(),
        )
        self.hide()
        QApplication.processEvents()
        self.selected.emit(global_rect)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.cancelled.emit()

    def _update_rect(self):
        self._rect = QRect(self._start, self._end).normalized()


class Overlay(QWidget):
    def __init__(self):
        super().__init__()
        self._text = ""
        self._original = ""
        self._status = APP_NAME
        self._selection = QRect()
        self._border_color = QColor("#9ca3af")
        self._dragging = False
        self._drag_pos = QPoint()
        self._setup()

    def _setup(self):
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 8, 12, 8)
        root.setSpacing(7)

        self.title = QLabel("翻译结果")
        self.title.setStyleSheet('color: #2563eb; font: 600 14px "Microsoft YaHei"; margin: 0; padding: 0; background: transparent;')
        self.title.setFixedHeight(26)
        self.title.setCursor(Qt.CursorShape.SizeAllCursor)
        self.title.installEventFilter(self)
        root.addWidget(self.title)

        self.body_panel = QFrame()
        self.body_panel.setObjectName("bodyPanel")
        self.body_panel.setStyleSheet(
            """
            QFrame#bodyPanel {
                background: #f6f8fb;
                border: 1px solid #edf1f7;
                border-radius: 7px;
            }
            """
        )
        self.body_panel.installEventFilter(self)
        body_layout = QVBoxLayout(self.body_panel)
        body_layout.setContentsMargins(9, 7, 9, 7)
        body_layout.setSpacing(0)
        self.body = QLabel()
        self.body.setWordWrap(True)
        self.body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.body.setStyleSheet('color: #1f2937; font: 14px "Microsoft YaHei", "Segoe UI"; line-height: 1.5; background: transparent;')
        self.body.installEventFilter(self)
        body_layout.addWidget(self.body)
        root.addWidget(self.body_panel)

        self.action_bar = QWidget()
        self.action_bar.setStyleSheet("background: transparent;")
        self.action_bar.setCursor(Qt.CursorShape.SizeAllCursor)
        self.action_bar.installEventFilter(self)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        actions.setContentsMargins(0, 0, 0, 0)
        self.action_bar.setLayout(actions)
        self.copy_translation = self._button("复制译文")
        self.copy_original = self._button("复制原文")
        self.copy_translation.clicked.connect(lambda: self._copy(self._text, self.copy_translation))
        self.copy_original.clicked.connect(lambda: self._copy(self._original, self.copy_original))
        self.status_label = QLabel("@MOCR")
        self.status_label.setStyleSheet('color: #9ca3af; font: 11px "Segoe UI", "Microsoft YaHei";')
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.status_label.setCursor(Qt.CursorShape.SizeAllCursor)
        self.status_label.installEventFilter(self)
        actions.addWidget(self.copy_translation)
        actions.addWidget(self.copy_original)
        actions.addStretch()
        actions.addWidget(self.status_label)
        root.addWidget(self.action_bar)

        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(18)
        shadow.setOffset(0, 5)
        shadow.setColor(QColor(0, 0, 0, 70))
        self.setGraphicsEffect(shadow)

    def _button(self, text: str) -> QPushButton:
        btn = QPushButton(text)
        btn.setFixedHeight(28)
        btn.setMinimumWidth(72)
        btn.setFixedWidth(72)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setStyleSheet(
            """
            QPushButton {
                background: #ffffff;
                color: #111827;
                border: 1px solid #d1d5db;
                border-radius: 5px;
                padding: 2px 8px;
                font: 12px "Microsoft YaHei";
            }
            QPushButton:hover { background: #f3f4f6; }
            """
        )
        return btn

    def show_message(
        self,
        text: str,
        selection: QRect,
        title: str = "ScreenLingo",
        original: str = "",
        border_color="#9ca3af",
        status: str = "",
    ):
        self._text = text
        self._original = original
        self._status = status or self._status_for_title(title, original)
        self._selection = selection
        self._border_color = parse_color(border_color)
        self.title.setText(title)
        self.body.setText(text)
        self.copy_original.setVisible(bool(original))
        self._place()
        self._update_status_visibility()
        self.show()
        self.raise_()
        self.activateWindow()

    def _status_for_title(self, title: str, original: str = "") -> str:
        if title == "翻译结果":
            return "已翻译"
        if title == "已识别中文":
            return "未翻译"
        if title in ("OCR 结果", "已复制 OCR"):
            return "OCR"
        if title in ("快捷键注册失败", "快捷键设置失败"):
            return "错误"
        if "失败" in title or "未识别" in self._text:
            return "未识别"
        if self._text == "正在识别...":
            return "识别中"
        return APP_NAME

    def _place(self):
        screen = QApplication.screenAt(self._selection.center()) or QApplication.primaryScreen()
        geom = screen.availableGeometry()
        metrics = QFontMetrics(self.body.font())
        lines = [line.strip() for line in self._text.splitlines() if line.strip()] or [self._text]
        longest = max(metrics.horizontalAdvance(line) for line in lines)
        content_width = longest + 58
        min_width = max(140, min(self._selection.width(), 280))
        max_width = min(620, max(self._selection.width() + 120, geom.width() - 32))
        desired_width = int(max(min_width, min(max_width, content_width)))
        self.setFixedWidth(desired_width)
        self.adjustSize()

        x = self._selection.center().x() - self.width() // 2
        y = self._selection.center().y() - self.height() // 2
        if y < geom.top() + 4:
            y = geom.top() + 4
        if y + self.height() > geom.bottom() - 4:
            y = geom.bottom() - self.height() - 4
        x = max(geom.left() + 4, min(x, geom.right() - self.width() - 4))
        y = max(geom.top() + 4, y)
        self.move(x, y)

    def _update_status_visibility(self):
        self.status_label.setText("@MOCR")
        self.status_label.setVisible(self.width() >= 300)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        draw_rect = self.rect().adjusted(1, 1, -1, -1)
        painter.setPen(QPen(self._border_color, 1))
        painter.setBrush(QColor(255, 255, 255, 248))
        painter.drawRoundedRect(draw_rect, 7, 7)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.hide()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.hide()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._begin_drag(event)

    def mouseMoveEvent(self, event):
        if self._dragging and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False

    def eventFilter(self, obj, event):
        drag_widgets = (
            getattr(self, "title", None),
            getattr(self, "action_bar", None),
            getattr(self, "status_label", None),
            getattr(self, "body_panel", None),
        )
        if obj in drag_widgets:
            if event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                self._begin_drag(event)
                return True
            if event.type() == QEvent.Type.MouseMove and self._dragging and event.buttons() & Qt.MouseButton.LeftButton:
                self.move(event.globalPosition().toPoint() - self._drag_pos)
                return True
            if event.type() == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
                self._dragging = False
                return True
        if obj == getattr(self, "body", None) and self._body_allows_drag(event):
            if event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                self._begin_drag(event)
                return True
            if event.type() == QEvent.Type.MouseMove and self._dragging and event.buttons() & Qt.MouseButton.LeftButton:
                self.move(event.globalPosition().toPoint() - self._drag_pos)
                return True
            if event.type() == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
                self._dragging = False
                return True
        return super().eventFilter(obj, event)

    def _begin_drag(self, event):
        self._dragging = True
        self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
        event.accept()

    def _body_allows_drag(self, event=None) -> bool:
        text = (self._text or "").strip()
        if not text:
            return True
        if event and event.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseMove):
            return not self._point_hits_body_text(event.position().toPoint())
        return not self._original and (
            not text
            or text == "正在识别..."
            or text.startswith("未识别")
            or text.startswith("截图失败")
            or text.startswith("缺少")
            or text.startswith("未找到")
        )

    def _point_hits_body_text(self, point: QPoint) -> bool:
        text = self.body.text() or ""
        if not text.strip():
            return False
        metrics = QFontMetrics(self.body.font())
        line_height = metrics.lineSpacing()
        y = 0
        max_width = max(1, self.body.width())
        for paragraph in text.splitlines() or [text]:
            remaining = paragraph or " "
            while remaining:
                fit = len(remaining)
                while fit > 1 and metrics.horizontalAdvance(remaining[:fit]) > max_width:
                    fit -= 1
                line = remaining[:fit]
                line_width = min(max_width, metrics.horizontalAdvance(line))
                if y <= point.y() <= y + line_height and 0 <= point.x() <= line_width:
                    return True
                y += line_height
                remaining = remaining[fit:]
            if not paragraph:
                y += line_height
        return False

    def focusOutEvent(self, event):
        QTimer.singleShot(120, self._hide_if_inactive)

    def _hide_if_inactive(self):
        if not self.isActiveWindow():
            self.hide()

    def _copy(self, text: str, button: QPushButton):
        QApplication.clipboard().setText(text or "")
        old = button.text()
        button.setText("已复制")
        QTimer.singleShot(1200, lambda: button.setText(old))


class SettingsDialog(QDialog):
    hotkey_capture_started = pyqtSignal()
    hotkey_capture_finished = pyqtSignal()

    def __init__(self, config: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("MOCR 设置")
        self.setMinimumWidth(620)
        self.config = config
        self.border_color_value = str(config.get("border_color", "#9ca3af"))
        self.tencent_accounts = normalize_tencent_accounts(config)

        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        basic_box = QGroupBox("基础")
        basic_form = QFormLayout(basic_box)
        self.hotkey = HotkeySequenceEdit(
            QKeySequence(hotkey_to_sequence(config.get("hotkey", "F3"), config.get("hotkey_modifiers", [])))
        )
        self.hotkey.focused.connect(self.hotkey_capture_started.emit)
        self.hotkey.blurred.connect(self.hotkey_capture_finished.emit)
        basic_form.addRow("快捷键", self.hotkey)

        self.mode = QComboBox()
        self.mode.addItem("截图翻译", "translate")
        self.mode.addItem("仅识别文字", "ocr")
        self.mode.addItem("识别后复制", "copy_ocr")
        self.mode.setCurrentIndex(max(0, self.mode.findData(config.get("mode", "translate"))))
        basic_form.addRow("模式", self.mode)

        color_row = QHBoxLayout()
        self.border_color_label = QLabel(self.border_color_value)
        self.border_color_label.setStyleSheet(
            f"padding:4px 8px; border:1px solid #ddd; background:{self.border_color_value};"
        )
        color_btn = QPushButton("选择颜色")
        color_btn.clicked.connect(self.choose_border_color)
        color_row.addWidget(self.border_color_label)
        color_row.addWidget(color_btn)
        basic_form.addRow("边框颜色", color_row)

        self.auto_copy = QCheckBox("翻译后自动复制译文")
        self.auto_copy.setChecked(bool(config.get("auto_copy_translation")))
        basic_form.addRow("", self.auto_copy)

        self.preprocess = QCheckBox("增强 OCR：小字放大、锐化、二值化")
        self.preprocess.setChecked(bool(config.get("preprocess_ocr", True)))
        basic_form.addRow("", self.preprocess)

        self.auto_start = QCheckBox("开机自启")
        self.auto_start.setChecked(bool(config.get("auto_start", False)))
        basic_form.addRow("", self.auto_start)
        layout.addWidget(basic_box)

        workflow_box = QGroupBox("识别与翻译")
        workflow_form = QFormLayout(workflow_box)
        self.ocr_engine = QComboBox()
        self.ocr_engine.addItem("本地 OCR + 腾讯翻译（推荐，截图不上传）", "tesseract")
        self.ocr_engine.addItem("腾讯 OCR + 腾讯翻译（需额外开通 OCR）", "tencent")
        self.ocr_engine.setCurrentIndex(max(0, self.ocr_engine.findData(config.get("ocr_engine", "tesseract"))))
        workflow_form.addRow("工作流", self.ocr_engine)
        workflow_hint = QLabel("不配置腾讯云时仍可使用“仅识别文字”；截图翻译需要添加腾讯云账号并开通机器翻译服务。")
        workflow_hint.setWordWrap(True)
        workflow_hint.setStyleSheet("color:#6b7280; font: 12px 'Microsoft YaHei';")
        workflow_form.addRow("", workflow_hint)
        layout.addWidget(workflow_box)

        account_box = QGroupBox("腾讯云账号")
        account_layout = QVBoxLayout(account_box)
        self.account_list = QListWidget()
        self.account_list.setFixedHeight(96)
        account_layout.addWidget(self.account_list)

        account_buttons = QHBoxLayout()
        add_btn = QPushButton("添加账号")
        edit_btn = QPushButton("编辑")
        remove_btn = QPushButton("删除")
        self.test_translate_btn = QPushButton("测试翻译")
        self.test_ocr_btn = QPushButton("测试 OCR")
        add_btn.clicked.connect(self.add_account)
        edit_btn.clicked.connect(self.edit_account)
        remove_btn.clicked.connect(self.remove_account)
        self.test_translate_btn.clicked.connect(self.test_translate_key)
        self.test_ocr_btn.clicked.connect(self.test_ocr_key)
        account_buttons.addWidget(add_btn)
        account_buttons.addWidget(edit_btn)
        account_buttons.addWidget(remove_btn)
        account_buttons.addStretch()
        account_buttons.addWidget(self.test_translate_btn)
        account_buttons.addWidget(self.test_ocr_btn)
        account_layout.addLayout(account_buttons)

        self.test_status = QLabel("")
        self.test_status.setStyleSheet("color:#6b7280;")
        account_layout.addWidget(self.test_status)
        account_hint = QLabel("同一组腾讯云 SecretId/SecretKey 可用于翻译，也可用于腾讯 OCR；腾讯 OCR 需要账号额外开通 OCR 服务。本地 OCR 不需要密钥。")
        account_hint.setWordWrap(True)
        account_hint.setStyleSheet("color:#6b7280; font: 12px 'Microsoft YaHei';")
        account_layout.addWidget(account_hint)
        layout.addWidget(account_box)
        self.refresh_account_list()

        hint_row = QHBoxLayout()
        hint = QLabel("默认识别英文+中文；识别到中文时不翻译，其它语言翻译成中文。")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#6b7280; font: 12px 'Microsoft YaHei';")
        version = QLabel(APP_VERSION)
        version.setStyleSheet("color:#9ca3af; font: 12px 'Segoe UI';")
        hint_row.addWidget(hint, 1)
        hint_row.addWidget(version, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom)
        layout.addLayout(hint_row)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("保存")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def choose_border_color(self):
        color = QColorDialog.getColor(parse_color(self.border_color_value), self, "选择边框颜色")
        if color.isValid():
            self.border_color_value = color.name()
            self.border_color_label.setText(self.border_color_value)
            self.border_color_label.setStyleSheet(
                f"padding:4px 8px; border:1px solid #ddd; background:{self.border_color_value};"
            )

    def refresh_account_list(self):
        self.account_list.clear()
        if not self.tencent_accounts:
            self.account_list.addItem("未添加腾讯云账号")
            return
        for index, account in enumerate(self.tencent_accounts, start=1):
            status = "启用" if account.get("enabled", True) else "停用"
            sid = account.get("secret_id", "")
            masked = sid[:8] + "..." if len(sid) > 8 else sid
            self.account_list.addItem(f"{index}. {account.get('name', '账号')}  |  {masked}  |  {status}")

    def selected_account_index(self) -> int:
        row = self.account_list.currentRow()
        if 0 <= row < len(self.tencent_accounts):
            return row
        return -1

    def add_account(self):
        account = self._account_dialog()
        if account:
            self.tencent_accounts.append(account)
            self.refresh_account_list()

    def edit_account(self):
        index = self.selected_account_index()
        if index < 0:
            self.test_status.setText("请先选择一个账号")
            return
        account = self._account_dialog(self.tencent_accounts[index])
        if account:
            self.tencent_accounts[index] = account
            self.refresh_account_list()

    def remove_account(self):
        index = self.selected_account_index()
        if index < 0:
            self.test_status.setText("请先选择一个账号")
            return
        self.tencent_accounts.pop(index)
        self.refresh_account_list()

    def _account_dialog(self, account=None):
        dialog = QDialog(self)
        dialog.setWindowTitle("腾讯云账号")
        dialog.setMinimumWidth(460)
        layout = QVBoxLayout(dialog)
        form = QFormLayout()
        name = QLineEdit(str((account or {}).get("name", "")))
        sid = QLineEdit(str((account or {}).get("secret_id", "")))
        skey = QLineEdit(str((account or {}).get("secret_key", "")))
        skey.setEchoMode(QLineEdit.EchoMode.Password)
        enabled = QCheckBox("启用这个账号")
        enabled.setChecked(bool((account or {}).get("enabled", True)))
        form.addRow("备注", name)
        form.addRow("SecretId", sid)
        form.addRow("SecretKey", skey)
        form.addRow("", enabled)
        layout.addLayout(form)
        hint = QLabel("用于腾讯云机器翻译；如果选择腾讯 OCR，也会使用这组密钥调用 OCR 服务。")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#6b7280; font: 12px 'Microsoft YaHei';")
        layout.addWidget(hint)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("保存")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        sid_text = sid.text().strip()
        skey_text = skey.text().strip()
        if not sid_text or not skey_text:
            self.test_status.setText("SecretId 和 SecretKey 不能为空")
            return None
        return {
            "name": name.text().strip() or f"账号 {len(self.tencent_accounts) + 1}",
            "secret_id": sid_text,
            "secret_key": skey_text,
            "enabled": enabled.isChecked(),
        }

    def current_or_first_account(self):
        index = self.selected_account_index()
        if index >= 0:
            return self.tencent_accounts[index]
        for account in self.tencent_accounts:
            if account.get("enabled", True):
                return account
        return {}

    def test_translate_key(self):
        account = self.current_or_first_account()
        sid = account.get("secret_id", "")
        skey = account.get("secret_key", "")
        if not sid or not skey:
            self.test_status.setText("请先添加腾讯云账号")
            return
        try:
            response = tencent_api_request(
                "tmt",
                "TextTranslate",
                "2018-03-21",
                self.config.get("tencent_region", "ap-guangzhou"),
                sid,
                skey,
                {"SourceText": "hello", "Source": "en", "Target": "zh", "ProjectId": 0},
            )
            self.test_status.setText("翻译 Key 正常：" + response.get("TargetText", "OK"))
        except Exception as exc:
            self.test_status.setText(f"翻译 Key 异常：{exc}")

    def test_ocr_key(self):
        account = self.current_or_first_account()
        if not account.get("secret_id") or not account.get("secret_key"):
            self.test_status.setText("请先添加腾讯云账号")
            return
        try:
            tiny = Image.new("RGB", (180, 48), "white")
            buf = io.BytesIO()
            tiny.save(buf, format="PNG")
            tencent_api_request(
                "ocr",
                "GeneralBasicOCR",
                "2018-11-19",
                self.config.get("tencent_region", "ap-guangzhou"),
                account["secret_id"],
                account["secret_key"],
                {"ImageBase64": base64.b64encode(buf.getvalue()).decode("ascii")},
            )
            self.test_status.setText("OCR Key 正常")
        except Exception as exc:
            self.test_status.setText(f"OCR Key 异常：{exc}")

    def values(self) -> dict:
        updates = self.config.copy()
        key, modifiers = parse_hotkey_sequence(self.hotkey.keySequence().toString(QKeySequence.SequenceFormat.PortableText))
        updates.update(
            {
                "hotkey": key,
                "hotkey_modifiers": modifiers,
                "mode": self.mode.currentData(),
                "ocr_engine": self.ocr_engine.currentData(),
                "border_color": self.border_color_value,
                "auto_copy_translation": self.auto_copy.isChecked(),
                "auto_start": self.auto_start.isChecked(),
                "preprocess_ocr": self.preprocess.isChecked(),
                "ocr_lang": "eng+chi_sim",
                "target_lang": "zh",
                "tencent_accounts": self.tencent_accounts,
                "tencent_secret_id": "",
                "tencent_secret_key": "",
                "tencent_ocr_keys": [],
            }
        )
        return updates

    def done(self, result):
        self.hotkey_capture_finished.emit()
        super().done(result)


class Worker(QThread):
    done = pyqtSignal(str, str)
    failed = pyqtSignal(str, str)

    def __init__(self, config: dict, image_bytes: bytes):
        super().__init__()
        self.config = config
        self.image_bytes = image_bytes

    def run(self):
        try:
            original = self._ocr()
            if not original.strip():
                self.failed.emit("未识别到文字，请框选更清晰的文字区域。", "")
                return
            mode = self.config.get("mode", "translate")
            if mode == "ocr":
                self.done.emit(original, original)
                return
            if mode == "copy_ocr":
                self.done.emit(original, original)
                return
            if cjk_ratio(original) >= 0.28:
                self.done.emit(original, original)
                return
            translated = self._translate(original)
            self.done.emit(translated, original)
        except Exception as exc:
            logging.exception("处理失败")
            self.failed.emit(str(exc), "")

    def _ocr(self) -> str:
        if self.config.get("ocr_engine") == "tencent":
            return self._ocr_tencent()
        return self._ocr_tesseract()

    def _ocr_tesseract(self) -> str:
        tesseract = resolve_tesseract_path(self.config)
        if not tesseract.exists():
            raise RuntimeError("未找到 OCR 引擎，请确认 resources/tesseract/tesseract.exe 存在。")
        pytesseract.pytesseract.tesseract_cmd = str(tesseract)
        tessdata = tesseract.parent / "tessdata"
        if tessdata.exists():
            os.environ["TESSDATA_PREFIX"] = str(tessdata)

        image = Image.open(io.BytesIO(self.image_bytes)).convert("RGB")
        if self.config.get("preprocess_ocr", True):
            image = self._preprocess_image(image)
        lang = self.config.get("ocr_lang") or "eng"
        return pytesseract.image_to_string(image, lang=lang, config="--psm 6 -c preserve_interword_spaces=1").strip()

    def _preprocess_image(self, image: Image.Image) -> Image.Image:
        scale = 2
        if image.width < 260 or image.height < 90:
            scale = 3
        image = image.resize((image.width * scale, image.height * scale), Image.Resampling.LANCZOS)
        gray = ImageOps.grayscale(image)
        gray = ImageOps.autocontrast(gray)
        gray = gray.filter(ImageFilter.SHARPEN)
        return gray.point(lambda p: 255 if p > 165 else 0)

    def _ocr_tencent(self) -> str:
        accounts = [item for item in normalize_tencent_accounts(self.config) if item.get("enabled", True)]
        if not accounts:
            raise RuntimeError("缺少腾讯云账号，请在设置里添加；或切换为本地 OCR。")
        payload = {"ImageBase64": base64.b64encode(self.image_bytes).decode("ascii")}
        errors = []
        for account in accounts:
            try:
                response = tencent_api_request(
                    "ocr",
                    "GeneralBasicOCR",
                    "2018-11-19",
                    self.config.get("tencent_region", "ap-guangzhou"),
                    account.get("secret_id", ""),
                    account.get("secret_key", ""),
                    payload,
                )
                detections = response.get("TextDetections", [])
                return "\n".join(item.get("DetectedText", "") for item in detections if item.get("DetectedText")).strip()
            except Exception as exc:
                errors.append(str(exc))
        raise RuntimeError("腾讯 OCR 调用失败：" + " | ".join(errors[-2:]))

    def _translate(self, text: str) -> str:
        account = first_enabled_tencent_account(self.config)
        secret_id = account.get("secret_id", "")
        secret_key = account.get("secret_key", "")
        if not secret_id or not secret_key:
            raise RuntimeError("缺少腾讯云账号。请在设置里添加 SecretId/SecretKey，或切换为“仅识别文字”。")

        from tencentcloud.common import credential
        from tencentcloud.tmt.v20180321 import models, tmt_client

        cred = credential.Credential(secret_id, secret_key)
        client = tmt_client.TmtClient(cred, self.config.get("tencent_region", "ap-guangzhou"))
        req = models.TextTranslateRequest()
        req.SourceText = text
        req.Source = "auto"
        req.Target = self.config.get("target_lang", "zh")
        req.ProjectId = 0
        resp = client.TextTranslate(req)
        result = json.loads(resp.to_json_string())
        return result.get("TargetText", "").strip() or "翻译结果为空。"


def resolve_tesseract_path(config: dict) -> Path:
    for base in candidate_base_dirs():
        local = base / "resources" / "tesseract" / "tesseract.exe"
        if local.exists():
            return local
    configured = str(config.get("tesseract_path") or "").strip()
    if configured:
        return Path(configured)
    return Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe")


def logo_path() -> Path | None:
    for base in candidate_base_dirs():
        path = base / "logo.png"
        if path.exists():
            return path
    return None


def app_icon() -> QIcon:
    path = logo_path()
    if path:
        return QIcon(str(path))
    pix = QPixmap(32, 32)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor(34, 132, 255))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawRoundedRect(4, 4, 24, 24, 6, 6)
    painter.setPen(QColor("white"))
    painter.setFont(QFont("Segoe UI", 13, QFont.Weight.Bold))
    painter.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, "M")
    painter.end()
    return QIcon(pix)


def set_auto_start(enabled: bool):
    if not getattr(sys, "frozen", False):
        return
    import winreg
    key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, f'"{sys.executable}"')
        else:
            try:
                winreg.DeleteValue(key, APP_NAME)
            except FileNotFoundError:
                pass


def capture_rect(rect: QRect) -> bytes:
    with mss() as sct:
        shot = sct.grab(
            {
                "left": int(rect.left()),
                "top": int(rect.top()),
                "width": int(rect.width()),
                "height": int(rect.height()),
            }
        )
    image = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


class App:
    def __init__(self):
        self.config = load_config()
        self.selector = None
        self.overlay = Overlay()
        self.worker = None
        self.settings_dialog = None
        self.last_selection = QRect(80, 80, 360, 160)
        self.tray = self._create_tray()
        self.hotkeys = HotkeyManager(QApplication.instance(), self.start_selection)

    def start(self):
        try:
            display = self.hotkeys.register_first_available(
                self.config.get("hotkey", "F3"),
                self.config.get("hotkey_modifiers", []),
                self.config.get("fallback_hotkeys", []),
            )
        except RuntimeError as exc:
            self.overlay.show_message(str(exc), self.last_selection, "快捷键注册失败", border_color=self.config.get("border_color"))
            return
        self.tray.show()
        self.tray.showMessage(APP_NAME, f"已启动，按 {display} 框选翻译。", QSystemTrayIcon.MessageIcon.Information, 2500)

    def _create_tray(self) -> QSystemTrayIcon:
        tray = QSystemTrayIcon(app_icon())
        tray.setToolTip(APP_NAME)
        self.tray_menu = QMenu()
        self.translate_action = QAction("开始框选", self.tray_menu)
        self.translate_action.triggered.connect(lambda _checked=False: QTimer.singleShot(80, self.start_selection))
        self.settings_action = QAction("设置", self.tray_menu)
        self.settings_action.triggered.connect(lambda _checked=False: QTimer.singleShot(120, self.show_settings))
        self.quit_action = QAction("退出", self.tray_menu)
        self.quit_action.triggered.connect(self.quit)
        self.tray_menu.addAction(self.translate_action)
        self.tray_menu.addAction(self.settings_action)
        self.tray_menu.addSeparator()
        self.tray_menu.addAction(self.quit_action)
        tray.setContextMenu(self.tray_menu)
        tray.activated.connect(lambda reason: self.start_selection() if reason == QSystemTrayIcon.ActivationReason.DoubleClick else None)
        return tray

    def start_selection(self):
        if self.worker and self.worker.isRunning():
            return
        self.overlay.hide()
        self.selector = Selector()
        self.selector.selected.connect(self.on_selected)
        self.selector.cancelled.connect(self.on_cancelled)
        self.selector.show()
        self.selector.raise_()
        self.selector.activateWindow()

    def on_cancelled(self):
        if self.selector:
            self.selector.close()
            self.selector = None

    def on_selected(self, rect: QRect):
        self.last_selection = rect
        if self.selector:
            self.selector.close()
            self.selector = None
        try:
            image_bytes = capture_rect(rect)
        except Exception as exc:
            self.overlay.show_message(f"截图失败：{exc}", rect, APP_NAME, border_color=self.config.get("border_color"))
            return

        self.overlay.show_message("正在识别...", rect, "正在识别...", border_color=self.config.get("border_color"), status="识别中")
        self.worker = Worker(self.config, image_bytes)
        self.worker.done.connect(self.on_done)
        self.worker.failed.connect(self.on_failed)
        self.worker.start()

    def on_done(self, translated: str, original: str):
        mode = self.config.get("mode", "translate")
        if mode == "copy_ocr":
            QApplication.clipboard().setText(original)
            title = "已复制 OCR"
        elif mode == "ocr":
            title = "OCR 结果"
        else:
            title = "已识别中文" if translated == original and has_cjk(original) else "翻译结果"
        status = "OCR" if mode in ("ocr", "copy_ocr") else ("未翻译" if title == "已识别中文" else "已翻译")
        self.overlay.show_message(translated, self.last_selection, title, original, self.config.get("border_color"), status=status)
        if self.config.get("auto_copy_translation") and mode == "translate":
            QApplication.clipboard().setText(translated)

    def on_failed(self, message: str, original: str):
        self.overlay.show_message(message, self.last_selection, "未识别到文字", original, self.config.get("border_color"), status="未识别")

    def show_settings(self):
        if self.settings_dialog and self.settings_dialog.isVisible():
            self.overlay.hide()
            self.settings_dialog.showNormal()
            self.settings_dialog.raise_()
            self.settings_dialog.activateWindow()
            QTimer.singleShot(80, self._raise_settings)
            return
        self.overlay.hide()
        dialog = SettingsDialog(self.config)
        self.settings_dialog = dialog
        dialog.hotkey_capture_started.connect(self._pause_hotkey_for_capture)
        dialog.hotkey_capture_finished.connect(self._restore_hotkey_after_capture)
        dialog.accepted.connect(lambda: self._apply_settings(dialog))
        dialog.finished.connect(lambda _result: self._settings_closed(dialog))
        dialog.showNormal()
        dialog.raise_()
        dialog.activateWindow()
        QTimer.singleShot(80, self._raise_settings)

    def _raise_settings(self):
        if self.settings_dialog and self.settings_dialog.isVisible():
            self.settings_dialog.raise_()
            self.settings_dialog.activateWindow()

    def _apply_settings(self, dialog: SettingsDialog):
        self._restore_hotkey_after_capture()
        self.config = dialog.values()
        save_config(self.config)
        set_auto_start(bool(self.config.get("auto_start")))
        try:
            display = self.hotkeys.register_first_available(
                self.config.get("hotkey", "F3"),
                self.config.get("hotkey_modifiers", []),
                self.config.get("fallback_hotkeys", []),
            )
            self.tray.showMessage(APP_NAME, f"设置已保存，当前快捷键：{display}", QSystemTrayIcon.MessageIcon.Information, 2200)
        except RuntimeError as exc:
            self.overlay.show_message(str(exc), self.last_selection, "快捷键设置失败", border_color=self.config.get("border_color"))

    def _settings_closed(self, dialog: SettingsDialog):
        self._restore_hotkey_after_capture()
        if self.settings_dialog is dialog:
            self.settings_dialog = None

    def _pause_hotkey_for_capture(self):
        self.hotkeys.unregister()

    def _restore_hotkey_after_capture(self):
        if self.hotkeys.current_key:
            try:
                self.hotkeys.register(
                    self.hotkeys.current_key,
                    self.hotkeys.current_modifiers,
                )
            except RuntimeError:
                pass

    def quit(self):
        self.hotkeys.unregister()
        if self.worker and self.worker.isRunning():
            self.worker.quit()
            self.worker.wait(1200)
        QApplication.quit()


def main():
    setup_dpi_awareness()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName(APP_NAME)
    app.setWindowIcon(app_icon())
    controller = App()
    controller.start()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
