"""Gap Finder - desktop app (Qt / PySide6).

    pip install -r requirements.txt -r requirements-app.txt
    python gap_finder_gui.py            (or GapFinder.exe built with build_exe.bat)

Three pages: Scan (key, quota, one big button), Topics (the results) and Search (what to look for).
The API key lives in a local .env next to the program; config.toml, sources.toml, the cache and the
results live in the same folder.
"""
import csv
import io
import os
import re
import shutil
import sys
import time
import tomllib
import traceback
import webbrowser
from argparse import Namespace
from pathlib import Path

from PySide6.QtCore import (QAbstractTableModel, QModelIndex, QObject, QPoint, QRect, QSize,
                            QSortFilterProxyModel, Qt, QThread, QTimer, Signal)
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QComboBox, QFileDialog, QFrame,
                               QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLayout, QLineEdit, QMainWindow,
                               QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QSizePolicy,
                               QStackedWidget, QStyle, QTableView, QVBoxLayout, QWidget, QWidgetItem)

import gap_finder as gf

FROZEN = getattr(sys, "frozen", False)
HOME = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent
BUNDLE = Path(getattr(sys, "_MEIPASS", HOME))
CONFIG = HOME / "config.toml"
SOURCES = HOME / "sources.toml"
ENV_FILE = HOME / ".env"
STARS_FILE = HOME / "starred.txt"
CACHE = HOME / "gapfinder_cache.sqlite"
DAILY_QUOTA = 10_000
UNITS_PER_TOPIC = 101

# ------------------------------------------------------------------ colours

BG = "#0b1426"
SIDEBAR = "#08101f"
SURFACE = "#12203b"
SURFACE_2 = "#182a4b"
BORDER = "#24385f"
TEXT = "#e8edf7"
MUTED = "#8fa0c0"
ACCENT = "#4f8cff"
ACCENT_HOVER = "#6a9dff"
GOOD = "#1d4a45"
GOOD_TEXT = "#6ee7d4"
WARN = "#f5b942"

QSS = f"""
* {{ font-size: 10pt; color: {TEXT}; }}
QMainWindow, QWidget#page {{ background: {BG}; }}
QWidget#sidebar {{ background: {SIDEBAR}; border-right: 1px solid {BORDER}; }}
QLabel {{ background: transparent; }}
QLabel#h1 {{ font-size: 24pt; font-weight: 700; }}
QLabel#h2 {{ font-size: 15pt; font-weight: 700; }}
QLabel#muted {{ color: {MUTED}; }}
QLabel#small {{ color: {MUTED}; font-size: 9pt; }}
QLabel#warn {{ color: {WARN}; }}
QLabel#ok {{ color: {GOOD_TEXT}; }}
QLabel#logo {{ font-size: 13pt; font-weight: 700; padding: 4px 6px 14px 6px; }}
QFrame#card {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 14px; }}
QPushButton {{ background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: 9px; padding: 8px 16px; }}
QPushButton:hover {{ background: #20345c; }}
QPushButton:disabled {{ color: #5d6e8f; background: {SURFACE}; }}
QPushButton#primary {{ background: {ACCENT}; border: none; color: white; font-weight: 600; }}
QPushButton#primary:hover {{ background: {ACCENT_HOVER}; }}
QPushButton#primary:disabled {{ background: #2b4370; color: #9fb3d6; }}
QPushButton#big {{ background: {ACCENT}; border: none; color: white; font-size: 13pt; font-weight: 700;
                   padding: 14px 34px; border-radius: 12px; }}
QPushButton#big:hover {{ background: {ACCENT_HOVER}; }}
QPushButton#big:disabled {{ background: #2b4370; color: #9fb3d6; }}
QPushButton#link {{ background: transparent; border: none; color: {MUTED}; padding: 4px 6px; }}
QPushButton#link:hover {{ color: {TEXT}; }}
QPushButton#nav {{ background: transparent; border: none; border-radius: 9px; padding: 10px 14px; text-align: left;
                   color: {MUTED}; font-size: 10.5pt; }}
QPushButton#nav:hover {{ background: {SURFACE}; color: {TEXT}; }}
QPushButton#nav:checked {{ background: {SURFACE_2}; color: {TEXT}; font-weight: 600; }}
QPushButton#chip {{ background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: 15px; padding: 5px 14px; }}
QPushButton#chip:hover {{ border-color: {ACCENT}; }}
QPushButton#chip:checked {{ background: {ACCENT}; border-color: {ACCENT}; color: white; }}
QFrame#tag {{ background: {ACCENT}; border-radius: 13px; }}
QFrame#tag QLabel {{ color: white; font-weight: 600; }}
QPushButton#tagx {{ background: transparent; border: none; color: white; padding: 0 2px; font-weight: 700; }}
QFrame#tagbox {{ background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: 10px; }}
QFrame#tagbox[focus="true"] {{ border-color: {ACCENT}; }}
QLineEdit {{ background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: 9px; padding: 8px 10px;
             selection-background-color: {ACCENT}; }}
QLineEdit:focus {{ border-color: {ACCENT}; }}
QLineEdit#bare {{ background: transparent; border: none; padding: 4px; }}
QProgressBar {{ background: {SURFACE_2}; border: none; border-radius: 4px; height: 8px; text-align: center; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 4px; }}
QProgressBar#quota::chunk {{ background: {GOOD_TEXT}; }}
QProgressBar#quotaout::chunk {{ background: {WARN}; }}
QTableView {{ background: {SURFACE}; alternate-background-color: #142443; border: 1px solid {BORDER};
              border-radius: 12px; gridline-color: transparent; selection-background-color: #2a4a86;
              selection-color: white; outline: 0; }}
QTableView::item {{ padding: 4px 8px; border: none; }}
QHeaderView::section {{ background: {SURFACE}; color: {MUTED}; border: none; border-bottom: 1px solid {BORDER};
                        padding: 8px; font-weight: 600; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 4px; }}
QScrollBar::handle:vertical {{ background: {BORDER}; border-radius: 4px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
QScrollBar:horizontal {{ height: 0; }}
QPlainTextEdit {{ background: {SIDEBAR}; border: 1px solid {BORDER}; border-radius: 10px;
                  font-family: Consolas, monospace; font-size: 9pt; }}
QScrollArea {{ background: transparent; border: none; }}
QComboBox {{ background: {SURFACE_2}; border: 1px solid {BORDER}; border-radius: 9px; padding: 7px 10px; }}
QComboBox:hover {{ border-color: {ACCENT}; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox QAbstractItemView {{ background: {SURFACE_2}; border: 1px solid {BORDER}; selection-background-color: {ACCENT};
                               outline: 0; padding: 4px; }}
QMessageBox {{ background: {SURFACE}; }}
"""


# ------------------------------------------------------------------ small helpers

def read_env(name: str) -> str:
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            if line.startswith(name + "="):
                return line.split("=", 1)[1].strip().strip('"')
    return os.environ.get(name, "")


def write_env(name: str, value: str) -> None:
    keep = [ln for ln in (ENV_FILE.read_text(encoding="utf-8").splitlines() if ENV_FILE.exists() else [])
            if not ln.startswith(name + "=")]
    if value:
        keep.append(f"{name}={value}")
    ENV_FILE.write_text("\n".join(keep) + ("\n" if keep else ""), encoding="utf-8")
    if value:
        os.environ[name] = value
    else:
        os.environ.pop(name, None)


def read_key() -> str:
    return read_env("YOUTUBE_API_KEY")


def load_config() -> dict:
    if not CONFIG.exists() and (BUNDLE / "config.toml").exists():
        shutil.copy(BUNDLE / "config.toml", CONFIG)
    try:
        return tomllib.loads(CONFIG.read_text(encoding="utf-8"))
    except Exception:
        return {}


def quota_used() -> int:
    try:
        return gf.Cache(CACHE).units_today()
    except Exception:
        return 0


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def open_path(p: Path) -> None:
    if os.name == "nt":
        os.startfile(p)
    else:
        webbrowser.open(p.as_uri())


def label(text="", kind=None, wrap=False) -> QLabel:
    lb = QLabel(text)
    if kind:
        lb.setObjectName(kind)
    lb.setWordWrap(wrap)
    return lb


def button(text, kind=None, slot=None) -> QPushButton:
    b = QPushButton(text)
    if kind:
        b.setObjectName(kind)
    b.setCursor(Qt.PointingHandCursor)
    if slot:
        b.clicked.connect(slot)
    return b


def card(margins=(24, 22, 24, 22), spacing=10) -> tuple[QFrame, QVBoxLayout]:
    f = QFrame()
    f.setObjectName("card")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(*margins)
    lay.setSpacing(spacing)
    return f, lay


def page() -> tuple[QWidget, QVBoxLayout]:
    w = QWidget()
    w.setObjectName("page")
    lay = QVBoxLayout(w)
    lay.setContentsMargins(32, 26, 32, 26)
    lay.setSpacing(16)
    return w, lay


class FlowLayout(QLayout):
    """Wraps children onto new lines like words in a paragraph (Qt's classic example)."""

    def __init__(self, parent=None, spacing=8):
        super().__init__(parent)
        self.items = []
        self.setSpacing(spacing)
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self.items.append(item)

    def count(self):
        return len(self.items)

    def itemAt(self, i):
        return self.items[i] if 0 <= i < len(self.items) else None

    def takeAt(self, i):
        return self.items.pop(i) if 0 <= i < len(self.items) else None

    def insertWidget(self, i, w):
        self.addChildWidget(w)
        self.items.insert(i, QWidgetItem(w))
        self.invalidate()

    def expandingDirections(self):
        return Qt.Orientations(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, w):
        return self._do(QRect(0, 0, w, 0), True)

    def setGeometry(self, r):
        super().setGeometry(r)
        self._do(r, False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        s = QSize()
        for it in self.items:
            s = s.expandedTo(it.minimumSize())
        return s

    def _do(self, rect, test):
        x, y, line = rect.x(), rect.y(), 0
        sp = self.spacing()
        for it in self.items:
            if it.widget() and not it.widget().isVisible() and not test:
                pass
            hint = it.sizeHint()
            if x + hint.width() > rect.right() and line > 0:
                x, y, line = rect.x(), y + line + sp, 0
            if not test:
                it.setGeometry(QRect(QPoint(x, y), hint))
            x += hint.width() + sp
            line = max(line, hint.height())
        return y + line - rect.y()


class TagInput(QFrame):
    """YouTube-style tag box: type, press Enter or comma, and the text becomes a chip."""
    changed = Signal()

    def __init__(self, placeholder, prefix=lambda: ""):
        super().__init__()
        self.setObjectName("tagbox")
        self.prefix = prefix
        self.tags: list[str] = []
        self.flow = FlowLayout(self, spacing=6)
        self.flow.setContentsMargins(8, 6, 8, 6)
        self.edit = QLineEdit()
        self.edit.setObjectName("bare")
        self.edit.setPlaceholderText(placeholder)
        self.edit.setMinimumWidth(220)
        self.edit.returnPressed.connect(self.commit)
        self.edit.textEdited.connect(self.on_text)
        self.edit.installEventFilter(self)
        self.flow.addWidget(self.edit)
        self.setCursor(Qt.IBeamCursor)

    def mousePressEvent(self, e):
        self.edit.setFocus()

    def eventFilter(self, obj, ev):
        if obj is self.edit:
            if ev.type() == ev.Type.KeyPress and ev.key() == Qt.Key_Backspace and not self.edit.text() and self.tags:
                self.remove(self.tags[-1])
                return True
            if ev.type() in (ev.Type.FocusIn, ev.Type.FocusOut):
                self.setProperty("focus", ev.type() == ev.Type.FocusIn)
                self.style().unpolish(self)
                self.style().polish(self)
                if ev.type() == ev.Type.FocusOut:
                    self.commit()
        return False

    def on_text(self, t):
        if "," in t or ";" in t:
            for part in re.split(r"[,;]", t):
                part = part.strip()
                if part and not part.startswith("http") and not re.match(r"[a-z]{2,3}:", part):
                    part = self.prefix() + part
                self.add(part)
            self.edit.clear()

    def commit(self):
        text = self.edit.text().strip()
        if text and not text.startswith("http") and not re.match(r"[a-z]{2,3}:", text):
            text = self.prefix() + text
        self.add(text)
        self.edit.clear()

    @staticmethod
    def display(tag):
        p = gf.parse_tag(tag)
        lang = f"  · {p['wiki'].upper()}" if p["wiki"] else ""
        if p["kind"] == "category":
            return f"▤ {p['text'].split(':', 1)[1]}{lang}"
        if p["kind"] == "page":
            return f"↗ {p['text']}{lang}"
        return p["text"] + lang

    def add(self, text):
        text = text.strip()
        if not text or text.lower() in (t.lower() for t in self.tags):
            return
        self.tags.append(text)
        chip = QFrame()
        chip.setObjectName("tag")
        chip.setProperty("tagtext", text)
        h = QHBoxLayout(chip)
        h.setContentsMargins(12, 3, 6, 3)
        h.setSpacing(4)
        lb = QLabel(self.display(text))
        lb.setToolTip(text)
        h.addWidget(lb)
        x = button("×", "tagx", lambda: self.remove(text))
        h.addWidget(x)
        self.flow.insertWidget(self.flow.count() - 1, chip)
        self.changed.emit()

    def remove(self, text):
        if text not in self.tags:
            return
        self.tags.remove(text)
        for i in range(self.flow.count()):
            w = self.flow.itemAt(i).widget()
            if w is not None and w.property("tagtext") == text:
                self.flow.takeAt(i)
                w.deleteLater()
                break
        self.changed.emit()

    def set_tags(self, tags):
        for t in list(self.tags):
            self.remove(t)
        for t in tags:
            self.add(t)


def chip(text, checked=False, tip=None) -> QPushButton:
    b = button(text, "chip")
    b.setCheckable(True)
    b.setChecked(checked)
    if tip:
        b.setToolTip(tip)
    return b


# ------------------------------------------------------------------ scan worker

class Stream(io.TextIOBase):
    def __init__(self, emit):
        self.emit, self.buf = emit, ""

    def write(self, s):
        self.buf += s
        while "\n" in self.buf:
            line, self.buf = self.buf.split("\n", 1)
            self.emit(line)
        return len(s)

    def flush(self):
        if self.buf:
            self.emit(self.buf)
            self.buf = ""


class ScanWorker(QObject):
    line = Signal(str)
    finished = Signal(bool)

    def __init__(self, args, key):
        super().__init__()
        self.args, self.key = args, key

    def run(self):
        old = sys.stdout, sys.stderr
        sys.stdout = sys.stderr = Stream(self.line.emit)
        ok = False
        try:
            if self.key:
                os.environ["YOUTUBE_API_KEY"] = self.key
            cfg = gf.apply_sources(load_config(), CONFIG)
            cache = gf.Cache(CACHE)
            g = cfg.get("general", {})
            http = gf.Http(cache, gf.user_agent(g), float(g.get("requests_per_second", 4)))
            gf.cmd_scan(self.args, cfg, http, cache)
            ok = True
        except Exception:
            self.line.emit(traceback.format_exc())
        finally:
            sys.stdout.flush()
            sys.stdout, sys.stderr = old
            self.finished.emit(ok)


# ------------------------------------------------------------------ results model

HEAD = ["", "Score", "Topic", "Views / year", "EN rivals"]


class TopicModel(QAbstractTableModel):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.rows: list[dict] = []

    def set_rows(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return len(HEAD)

    def headerData(self, s, o, role=Qt.DisplayRole):
        if o == Qt.Horizontal and role == Qt.DisplayRole:
            return HEAD[s]
        if o == Qt.Horizontal and role == Qt.TextAlignmentRole:
            return int(Qt.AlignLeft | Qt.AlignVCenter) if s == 2 else int(Qt.AlignCenter)
        return None

    def data(self, idx, role=Qt.DisplayRole):
        r, c = self.rows[idx.row()], idx.column()
        if role == Qt.DisplayRole:
            if c == 0:
                return "★" if r["source_title"] in self.app.stars else "☆"
            if c == 1:
                return "" if r["rank"] is None else f"{r['rank']:.1f}"
            if c == 2:
                return r["title"]
            if c == 3:
                return "" if num(r.get("demand")) is None else f"{int(num(r['demand'])):,}"
            if c == 4:
                v = num(r.get("yt_long"))
                return "–" if v is None else str(int(v))
        if role == Qt.UserRole:  # sort key
            return [r["source_title"] in self.app.stars, r["rank"] or 0, r["title"].lower(),
                    num(r.get("demand")) or 0, num(r.get("yt_long")) if num(r.get("yt_long")) is not None else 99][c]
        if role == Qt.TextAlignmentRole:
            return int(Qt.AlignLeft | Qt.AlignVCenter) if c == 2 else int(Qt.AlignCenter)
        if role == Qt.ForegroundRole:
            if c == 0 and r["source_title"] in self.app.stars:
                return QColor(WARN)
            if c == 1 and (r["rank"] or 0) >= 4 and r["checked"]:
                return QColor(GOOD_TEXT)
            if c == 2:
                return None
            return QColor(MUTED) if c in (3, 4) else None
        if role == Qt.FontRole and c == 1:
            f = QFont()
            f.setBold(True)
            return f
        return None


class TopicFilter(QSortFilterProxyModel):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.setSortRole(Qt.UserRole)

    def filterAcceptsRow(self, row, parent):
        r = self.sourceModel().rows[row]
        a = self.app
        if a.any_checked and not r["checked"]:
            return False
        if a.f_best.isChecked() and (r["rank"] or 0) < 3:
            return False
        if a.f_untold.isChecked() and r.get("en_title"):
            return False
        if a.f_star.isChecked() and r["source_title"] not in a.stars:
            return False
        q = a.search.text().strip().lower()
        if q and q not in r["source_title"].lower() and q not in (r.get("en_title") or "").lower():
            return False
        return True


# ------------------------------------------------------------------ window

class Main(QMainWindow):
    def __init__(self):
        super().__init__()
        self.cfg = load_config()
        self.delim = self.cfg.get("general", {}).get("csv_delimiter", ";")
        self.max_searches = int(self.cfg.get("youtube", {}).get("max_searches_per_run", 80))
        self.budget = int(self.cfg.get("youtube", {}).get("daily_unit_budget", DAILY_QUOTA))
        self.stars = self.load_stars()
        self.rows: list[dict] = []
        self.any_checked = False
        self.log_lines: list[str] = []
        self.thread = None
        self.quota_hit = False

        self.setWindowTitle("Gap Finder")
        self.resize(1180, 720)
        self.setMinimumSize(900, 600)

        root = QWidget()
        h = QHBoxLayout(root)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        self.setCentralWidget(root)

        side = QWidget()
        side.setObjectName("sidebar")
        side.setFixedWidth(190)
        sv = QVBoxLayout(side)
        sv.setContentsMargins(12, 18, 12, 14)
        sv.setSpacing(4)
        sv.addWidget(label("◎  Gap Finder", "logo"))
        self.nav = QButtonGroup(self)
        self.stack = QStackedWidget()
        self.pages = {}
        for key, text, build in [("scan", "⌕   Scan", self.build_scan), ("topics", "☰   Topics", self.build_topics),
                                 ("search", "✎   What to look for", self.build_search),
                                 ("settings", "⚙   Settings", self.build_settings)]:
            b = button(text, "nav", lambda _=False, k=key: self.go(k))
            b.setCheckable(True)
            self.nav.addButton(b)
            sv.addWidget(b)
            w = build()
            self.pages[key] = (b, w)
            self.stack.addWidget(w)
        sv.addStretch(1)
        sv.addWidget(label("Topics people look up,\nthat YouTube barely covers.", "small"))
        h.addWidget(side)
        h.addWidget(self.stack, 1)

        self.refresh_scan()
        self.go("scan" if read_key() or not self.result_files() else "scan")
        self.timer = QTimer(self)
        self.timer.timeout.connect(lambda: self.show_quota(quota_used()) if self.thread else None)
        self.timer.start(2000)

    def go(self, key):
        b, w = self.pages[key]
        b.setChecked(True)
        if key == "topics":
            self.load_results()
        if key == "search":
            self.load_search()
        if key == "scan":
            self.refresh_scan()
        self.stack.setCurrentWidget(w)

    # ---------------- scan page

    def build_scan(self):
        w, lay = page()
        lay.addStretch(1)
        box, bl = card((40, 36, 40, 34), 14)
        box.setMaximumWidth(560)
        bl.addWidget(label("Find your next story", "h1"), alignment=Qt.AlignHCenter)
        bl.addWidget(label("Gap Finder looks for subjects many people read about on Wikipedia\n"
                           "but that almost nobody has covered on YouTube.", "muted"), alignment=Qt.AlignHCenter)
        bl.addSpacing(8)

        row = QHBoxLayout()
        row.addWidget(label("Looking for", "muted"))
        row.addStretch(1)
        row.addWidget(button("Change", "link", lambda: self.go("search")))
        bl.addLayout(row)
        self.look_lbl = label("", None, True)
        bl.addWidget(self.look_lbl)

        bl.addSpacing(4)
        qrow = QHBoxLayout()
        qrow.addWidget(label("Today's YouTube quota", "muted"))
        qrow.addStretch(1)
        self.quota_lbl = label("", "muted")
        qrow.addWidget(self.quota_lbl)
        bl.addLayout(qrow)
        self.quota_bar = QProgressBar()
        self.quota_bar.setObjectName("quota")
        self.quota_bar.setRange(0, self.budget)
        self.quota_bar.setTextVisible(False)
        self.quota_bar.setFixedHeight(8)
        bl.addWidget(self.quota_bar)

        self.key_warn = label("", "warn", True)
        bl.addWidget(self.key_warn)

        bl.addSpacing(10)
        brow = QHBoxLayout()
        brow.addStretch(1)
        self.scan_btn = button("Start scan", "big", self.start_scan)
        brow.addWidget(self.scan_btn)
        self.list_btn = button("Show list  →", None, lambda: self.go("topics"))
        self.list_btn.setMinimumHeight(48)
        brow.addWidget(self.list_btn)
        brow.addStretch(1)
        bl.addLayout(brow)

        self.prog = QProgressBar()
        self.prog.setRange(0, 1000)
        self.prog.setTextVisible(False)
        self.prog.setFixedHeight(8)
        self.prog.hide()
        bl.addWidget(self.prog)
        self.status = label("", "muted", True)
        self.status.setAlignment(Qt.AlignHCenter)
        bl.addWidget(self.status)
        self.eta_lbl = label("", "small")
        self.eta_lbl.setAlignment(Qt.AlignHCenter)
        self.eta_lbl.hide()
        bl.addWidget(self.eta_lbl)
        self.mini_log = QPlainTextEdit()
        self.mini_log.setReadOnly(True)
        self.mini_log.setFixedHeight(92)
        self.mini_log.setMaximumBlockCount(300)
        self.mini_log.hide()
        bl.addWidget(self.mini_log)
        self.tick = QTimer(self)
        self.tick.timeout.connect(self.on_tick)

        lay.addWidget(box, alignment=Qt.AlignHCenter)
        lay.addStretch(2)
        return w

    def show_quota(self, used):
        left = max(0, self.budget - used) // UNITS_PER_TOPIC
        self.quota_bar.setValue(min(used, self.budget))
        out = left == 0
        self.quota_bar.setObjectName("quotaout" if out else "quota")
        self.quota_bar.style().unpolish(self.quota_bar)
        self.quota_bar.style().polish(self.quota_bar)
        self.quota_lbl.setObjectName("warn" if out else "muted")
        self.quota_lbl.style().unpolish(self.quota_lbl)
        self.quota_lbl.style().polish(self.quota_lbl)
        self.quota_lbl.setText("used up · resets 09:00 (Italy)" if out else
                               f"about {left} topics left · resets 09:00 (Italy)")

    def refresh_scan(self):
        self.show_quota(quota_used())
        self.look_lbl.setText(self.sources_summary())
        has_key = bool(read_key())
        self.key_warn.setText("" if has_key else "Add your free YouTube API key in Settings to count competing "
                                                 "videos. Without it, only Wikipedia interest is measured.")
        self.key_warn.setVisible(not has_key)
        self.list_btn.setEnabled(bool(self.result_files()) and not self.thread)

    def start_scan(self):
        if self.thread:
            return
        key = read_key()
        if key and self.budget - quota_used() < UNITS_PER_TOPIC:
            r = QMessageBox.question(self, "Gap Finder", "Today's YouTube quota is used up (it resets at 09:00, "
                                                         "Italian time).\n\nScan anyway? New topics only get "
                                                         "Wikipedia numbers.")
            if r != QMessageBox.Yes:
                return
        self.log_lines, self.quota_hit, self.progress = [], False, 0.0
        self.t0, self.eta, self.seeds_done, self.n_seeds, self.step = time.monotonic(), None, 0, 0, 0
        used = quota_used()
        self.expected = min(self.max_searches, max(0, self.budget - used) // UNITS_PER_TOPIC) if key else 0
        self.mini_log.clear()
        self.mini_log.show()
        self.eta_lbl.setText("Elapsed 0:00")
        self.eta_lbl.show()
        self.tick.start(1000)
        self.scan_btn.setEnabled(False)
        self.scan_btn.setText("Scanning…")
        self.list_btn.setEnabled(False)
        self.prog.setValue(0)
        self.prog.show()
        self.status.setText("Starting…  You can leave this window open; it is working even when the bar "
                            "pauses.")
        args = Namespace(cmd="scan", no_youtube=not key, out=str(HOME / "results.csv"), tags="")
        self.thread = QThread(self)
        self.worker = ScanWorker(args, key)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.line.connect(self.on_line)
        self.worker.finished.connect(self.on_done)
        self.thread.start()

    STEP_TEXT = {1: "Step 1 of 4 · Collecting topics from Wikipedia", 2: "Step 2 of 4 · Checking topics",
                 3: "Step 3 of 4 · Measuring interest on Wikipedia", 4: "Step 4 of 4 · Counting YouTube videos"}

    def on_line(self, s):
        self.log_lines.append(s)
        if hasattr(self, "log_view"):
            self.log_view.appendPlainText(s)
        self.mini_log.appendPlainText(s)
        t = s.strip()
        detail = None
        if m := re.match(r"(\d)/4 ", t):
            self.step = int(m.group(1))
            self.progress = max(self.progress, {1: 0.0, 2: 0.10, 3: 0.25, 4: 0.60}[self.step])
            if "skipped" in t:
                self.progress = 0.97
        elif m := re.match(r"(\d+) sources$", t):
            self.n_seeds = int(m.group(1))
        elif re.match(r"(! )?[a-z]{2,3}: .* -> \d+ pages", t):
            self.seeds_done += 1
            if self.n_seeds:
                self.progress = 0.10 * self.seeds_done / self.n_seeds
                detail = f"{self.seeds_done} / {self.n_seeds} sources"
        elif m := re.match(r"resolving (\d+)/(\d+)", t):
            a, b = int(m.group(1)), int(m.group(2))
            self.progress = 0.10 + 0.12 * a / max(1, b)
            detail = f"{a:,} / {b:,} pages"
        elif m := re.match(r"english versions (\d+)/(\d+)", t):
            self.progress = 0.22 + 0.03 * int(m.group(1)) / max(1, int(m.group(2)))
            detail = "English versions"
        elif m := re.match(r"(\d+)/(\d+)$", t):
            a, b = int(m.group(1)), int(m.group(2))
            self.progress = 0.25 + 0.30 * a / max(1, b)
            detail = f"{a:,} / {b:,} topics"
        elif m := re.match(r"checking categories (\d+)/(\d+)", t):
            a, b = int(m.group(1)), int(m.group(2))
            self.progress = 0.55 + 0.03 * a / max(1, b)
            detail = "leaving out sports, music, elections…"
        elif m := re.match(r"checking what each topic is (\d+)/(\d+)", t):
            a, b = int(m.group(1)), int(m.group(2))
            self.progress = 0.58 + 0.02 * a / max(1, b)
            detail = "leaving out clubs, politicians and general concepts…"
        elif m := re.match(r"(\d+) new searches", t):
            n = int(m.group(1))
            if self.expected:
                self.progress = 0.60 + 0.38 * min(1, n / self.expected)
            detail = f"{n} topics checked"
        if self.step:
            self.status.setText(self.STEP_TEXT[self.step] + (f" · {detail}" if detail else "…"))
        if q := re.search(r"quota (?:used )?today:? (\d+)", t):
            self.show_quota(int(q.group(1)))
        if "quota exhausted" in t or "daily_unit_budget reached" in t:
            self.quota_hit = True
            self.show_quota(self.budget)
            self.status.setText("Today's YouTube quota ran out. Finishing with saved results…")
        self.prog.setValue(int(self.progress * 1000))

    def on_tick(self):
        el = time.monotonic() - self.t0
        text = f"Elapsed {int(el // 60)}:{int(el % 60):02d}"
        p = self.progress
        if p >= 0.03 and el > 15:
            rem = el * (1 - p) / p
            self.eta = rem if self.eta is None else 0.8 * self.eta + 0.2 * rem
            mins = round(self.eta / 60)
            text += " · " + ("less than a minute left" if self.eta < 60 else f"about {mins} min left")
        else:
            text += " · estimating time left…"
        self.eta_lbl.setText(text)

    def on_done(self, ok):
        self.tick.stop()
        self.eta_lbl.hide()
        self.thread.quit()
        self.thread.wait()
        self.thread = None
        self.scan_btn.setEnabled(True)
        self.scan_btn.setText("Start scan")
        self.prog.hide()
        self.refresh_scan()
        if ok:
            self.status.setText("")
            self.mini_log.hide()
            self.go("topics")
            self.notice.setVisible(self.quota_hit)
        else:
            self.status.setText("The scan stopped with an error (details below).")

    # ---------------- what to look for

    def sources_summary(self) -> str:
        src = gf.load_sources(SOURCES)
        if not src:
            return f"The default list from config.toml ({len(self.cfg.get('seeds', []))} sources)"
        kinds = [gf.THEMES[t][0] for t in src["themes"] if t in gf.THEMES]
        words = [TagInput.display(k) for k in src["keywords"] if isinstance(k, str)]
        langs = [gf.LANGUAGES[w] for w in src["languages"] if w in gf.LANGUAGES]
        what = ", ".join(kinds + words) or "nothing yet"
        return f"{what}  ·  in {', '.join(langs) or 'no language'}"

    def build_search(self):
        w, lay = page()
        lay.addWidget(label("What should Gap Finder look for?", "h2"))
        lay.addWidget(label("Type a topic and press Enter (or a comma). Pick a language next to the box to search "
                            "only that Wikipedia, or leave it on All.", "muted", True))

        box, bl = card()
        bl.addWidget(label("Topics"))
        trow = QHBoxLayout()
        self.tag_lang = QComboBox()
        self.tag_lang.addItem("All languages", "")
        for code, name in gf.LANGUAGES.items():
            self.tag_lang.addItem(f"Only {name}", code + ":")
        self.tag_in = TagInput("e.g. Parmalat, ponzi scheme, train crash", lambda: self.tag_lang.currentData())
        trow.addWidget(self.tag_in, 1)
        trow.addWidget(self.tag_lang, 0, Qt.AlignTop)
        bl.addLayout(trow)
        bl.addWidget(label("Tip: paste a Wikipedia link, to a page or to a category (e.g. it.wikipedia.org/wiki/"
                           "Categoria:…), to add exactly that.", "small", True))
        bl.addSpacing(6)
        bl.addWidget(label("Ready-made topics (translated for each language)", "small"))
        flow_w = QWidget()
        flow = FlowLayout(flow_w)
        self.theme_chips = {}
        for key, (name, desc, _) in gf.THEMES.items():
            c = chip(name.replace("&", "&&"), tip=desc)
            flow.addWidget(c)
            self.theme_chips[key] = c
        bl.addWidget(flow_w)
        lay.addWidget(box)

        box2, bl2 = card()
        bl2.addWidget(label("Languages"))
        bl2.addWidget(label("Which Wikipedias to search. Stories that exist only in other languages are the "
                            "best gaps.", "small", True))
        lw = QWidget()
        lf = FlowLayout(lw)
        self.lang_chips = {}
        for code, name in gf.LANGUAGES.items():
            c = chip(name)
            lf.addWidget(c)
            self.lang_chips[code] = c
        bl2.addWidget(lw)
        lay.addWidget(box2)

        row = QHBoxLayout()
        self.search_note = label("", "small", True)
        row.addWidget(self.search_note, 1)
        self.reset_btn = button("Use the default list", "link", self.reset_search)
        row.addWidget(self.reset_btn)
        row.addWidget(button("Save", "primary", self.save_search))
        lay.addLayout(row)
        lay.addStretch(1)
        return w

    def load_search(self):
        src = gf.load_sources(SOURCES) or {"themes": [], "languages": ["en"], "keywords": [], "topics": []}
        for k, c in self.theme_chips.items():
            c.setChecked(k in src["themes"])
        for k, c in self.lang_chips.items():
            c.setChecked(k in src["languages"])
        self.tag_in.set_tags([k for k in src["keywords"] if isinstance(k, str)] +
                             [t["title"] for t in src.get("topics", [])])
        self.reset_btn.setVisible(SOURCES.exists())
        self.search_note.setText("Now using your own list." if SOURCES.exists() else
                                 "Now using the default list from config.toml. Save to use your own instead.")

    def save_search(self):
        self.tag_in.commit()
        prof = {"themes": [k for k, c in self.theme_chips.items() if c.isChecked()],
                "languages": [k for k, c in self.lang_chips.items() if c.isChecked()],
                "keywords": list(self.tag_in.tags), "topics": []}
        if not prof["languages"]:
            QMessageBox.information(self, "Gap Finder", "Pick at least one language.")
            return
        if not prof["themes"] and not prof["keywords"]:
            QMessageBox.information(self, "Gap Finder", "Type at least one topic or pick a ready-made one.")
            return
        gf.save_sources(SOURCES, prof)
        self.go("scan")

    def reset_search(self):
        if QMessageBox.question(self, "Gap Finder", "Go back to the default list in config.toml?") == \
                QMessageBox.Yes:
            SOURCES.unlink(missing_ok=True)
            self.go("scan")

    # ---------------- topics page

    def build_topics(self):
        w, lay = page()
        top = QHBoxLayout()
        top.addWidget(label("Topics", "h2"))
        self.count_lbl = label("", "muted")
        top.addWidget(self.count_lbl)
        top.addStretch(1)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search topics…")
        self.search.setFixedWidth(240)
        top.addWidget(self.search)
        top.addWidget(button("Export…", None, self.export))
        lay.addLayout(top)

        frow = QHBoxLayout()
        self.f_best = chip("Best only (score 3+)", True)
        self.f_untold = chip("No English article")
        self.f_star = chip("★ Starred")
        for c in (self.f_best, self.f_untold, self.f_star):
            frow.addWidget(c)
            c.toggled.connect(self.refilter)
        frow.addStretch(1)
        lay.addLayout(frow)
        self.search.textChanged.connect(self.refilter)

        self.notice = label("Today's YouTube quota ran out during the scan. Topics checked before keep their "
                            "results; scan again after 09:00 (Italy) to check the rest.", "warn", True)
        self.notice.hide()
        lay.addWidget(self.notice)

        body = QHBoxLayout()
        body.setSpacing(16)
        self.model = TopicModel(self)
        self.proxy = TopicFilter(self)
        self.proxy.setSourceModel(self.model)
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(1, Qt.DescendingOrder)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(38)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setFocusPolicy(Qt.NoFocus)
        self.table.setTextElideMode(Qt.ElideRight)
        self.table.setToolTipDuration(4000)
        hh = self.table.horizontalHeader()
        hh.setHighlightSections(False)
        for i, (mode, width) in enumerate([(QHeaderView.Fixed, 36), (QHeaderView.Fixed, 64),
                                           (QHeaderView.Stretch, 0), (QHeaderView.Fixed, 104),
                                           (QHeaderView.Fixed, 70)]):
            hh.setSectionResizeMode(i, mode)
            if width:
                self.table.setColumnWidth(i, width)
        self.table.selectionModel().selectionChanged.connect(self.show_detail)
        self.table.clicked.connect(self.on_cell)
        self.table.doubleClicked.connect(lambda _: self.open_field("wiki_url"))
        body.addWidget(self.table, 1)

        det, dl = card((20, 18, 20, 18), 8)
        det.setFixedWidth(270)
        self.d_title = label("", "h2", True)
        self.d_sub = label("Select a topic to see details.", "muted", True)
        self.d_facts = QGridLayout()
        self.d_facts.setHorizontalSpacing(12)
        self.d_facts.setVerticalSpacing(6)
        self.d_comp = label("", "small", True)
        self.b_wiki = button("Open Wikipedia page", "primary", lambda: self.open_field("wiki_url"))
        self.b_vid = button("Watch strongest competitor", None, lambda: self.open_field("yt_top_url"))
        self.b_star = button("☆  Add to shortlist", None, self.toggle_star)
        dl.addWidget(self.d_title)
        dl.addWidget(self.d_sub)
        dl.addSpacing(6)
        dl.addLayout(self.d_facts)
        dl.addWidget(self.d_comp)
        dl.addStretch(1)
        for b in (self.b_wiki, self.b_vid, self.b_star):
            dl.addWidget(b)
        dl.addWidget(label("Score: higher is better. 4+ is very promising, under 2 is crowded.", "small", True))
        body.addWidget(det)
        lay.addLayout(body, 1)
        self.show_detail()
        return w

    def result_files(self):
        return sorted(HOME.glob("results*.csv"), key=lambda p: p.stat().st_mtime, reverse=True)

    def load_results(self):
        files = self.result_files()
        if not files:
            self.model.set_rows([])
            self.count_lbl.setText("no results yet, run a scan first")
            return
        try:
            with open(files[0], encoding="utf-8-sig", newline="") as f:
                rows = list(csv.DictReader(f, delimiter=self.delim))
        except Exception as e:
            QMessageBox.warning(self, "Gap Finder", f"Could not read {files[0].name}:\n{e}")
            return
        for r in rows:
            r["checked"] = str(r.get("yt_checked", "")).lower() == "true"
            r["rank"] = num(r.get("score")) if r["checked"] else num(r.get("pre_score"))
            t = r.get("source_title", "")
            r["title"] = t if r.get("source_wiki") == "en" else f"{t}   · {r.get('source_wiki', '').upper()}"
        self.any_checked = any(r["checked"] for r in rows)
        self.model.set_rows(rows)
        self.refilter()

    def refilter(self, *_):
        self.proxy.invalidateFilter()
        total = sum(1 for r in self.model.rows if r["checked"]) if self.any_checked else len(self.model.rows)
        self.count_lbl.setText(f"{self.proxy.rowCount()} of {total}")
        self.show_detail()

    def current(self):
        idx = self.table.selectionModel().selectedRows()
        if not idx:
            return None
        return self.model.rows[self.proxy.mapToSource(idx[0]).row()]

    def show_detail(self, *_):
        r = self.current()
        while self.d_facts.count():
            it = self.d_facts.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        for b in (self.b_wiki, self.b_vid, self.b_star):
            b.setEnabled(bool(r))
        if not r:
            self.d_title.setText("")
            self.d_sub.setText("Select a topic to see details.")
            self.d_comp.setText("")
            self.b_star.setText("☆  Add to shortlist")
            return
        self.d_title.setText(r["source_title"])
        lang = gf.LANGUAGES.get(r.get("source_wiki", ""), r.get("source_wiki", "").upper())
        self.d_sub.setText(f"{lang} Wikipedia · " + (f"English: {r['en_title']}" if r.get("en_title")
                                                    else "no English article"))
        facts = [("Score", "–" if r["rank"] is None else f"{r['rank']:.2f}"),
                 ("Views per year", f"{int(num(r.get('demand')) or 0):,}")]
        if r["checked"]:
            facts += [("Competing videos", str(int(num(r.get("yt_long")) or 0))),
                      ("Their views", f"{int(num(r.get('yt_long_views_sum')) or 0):,}")]
            if r.get("yt_newest_long_year"):
                facts.append(("Newest", r["yt_newest_long_year"].split(".")[0]))
            other = int(num(r.get("yt_other_long")) or 0)
            if other:
                langs = (r.get("yt_other_langs") or "").upper().replace(",", ", ")
                facts.append(("Other languages", f"{other} videos · {int(num(r.get('yt_other_views_sum')) or 0):,} views"
                                                 + (f" ({langs})" if langs else "")))
        for i, (k, v) in enumerate(facts):
            self.d_facts.addWidget(label(k, "muted"), i, 0)
            self.d_facts.addWidget(label(v, None, True), i, 1, alignment=Qt.AlignRight)
        comp = r.get("yt_top_title", "")
        self.d_comp.setText(f"Strongest competitor: “{comp}”" if comp else "No competing video found.")
        self.b_vid.setEnabled(bool(r.get("yt_top_url")))
        self.b_star.setText("★  On your shortlist" if r["source_title"] in self.stars else "☆  Add to shortlist")

    def on_cell(self, idx):
        if idx.column() == 0:
            self.toggle_star()

    def open_field(self, field):
        r = self.current()
        if r and r.get(field):
            webbrowser.open(r[field])

    def toggle_star(self):
        r = self.current()
        if not r:
            return
        self.stars.symmetric_difference_update({r["source_title"]})
        STARS_FILE.write_text("\n".join(sorted(self.stars)) + "\n", encoding="utf-8")
        self.model.dataChanged.emit(self.model.index(0, 0), self.model.index(len(self.model.rows) - 1, 0))
        self.show_detail()

    def load_stars(self):
        if STARS_FILE.exists():
            return {ln for ln in STARS_FILE.read_text(encoding="utf-8").splitlines() if ln.strip()}
        return set()

    def export(self):
        rows = [self.model.rows[self.proxy.mapToSource(self.proxy.index(i, 0)).row()]
                for i in range(self.proxy.rowCount())]
        if not rows:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export", str(HOME / "topics.csv"), "CSV (*.csv)")
        if not path:
            return
        fields = [k for k in rows[0] if k not in ("checked", "rank", "title")]
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            wr = csv.DictWriter(f, fieldnames=fields, delimiter=self.delim, extrasaction="ignore")
            wr.writeheader()
            wr.writerows(rows)

    # ---------------- settings

    def build_settings(self):
        w, lay = page()
        lay.addWidget(label("Settings", "h2"))
        box, bl = card()
        bl.addWidget(label("YouTube API key"))
        bl.addWidget(label("Free: Google Cloud → APIs & Services → enable YouTube Data API v3 → Credentials → "
                           "API key. It is stored only on this computer.", "small", True))
        row = QHBoxLayout()
        self.key_edit = QLineEdit(read_key())
        self.key_edit.setEchoMode(QLineEdit.Password)
        self.key_edit.setPlaceholderText("AIza…")
        row.addWidget(self.key_edit, 1)
        show = button("Show", None)
        show.setCheckable(True)
        show.toggled.connect(lambda on: self.key_edit.setEchoMode(QLineEdit.Normal if on else QLineEdit.Password))
        row.addWidget(show)
        row.addWidget(button("Save", "primary", self.save_key))
        bl.addLayout(row)
        self.key_ok = label("", "ok")
        bl.addWidget(self.key_ok)
        bl.addSpacing(8)
        bl.addWidget(label("Your e-mail (for Wikipedia)"))
        bl.addWidget(label("Wikipedia asks tools to include a contact address in their requests. It is only sent "
                           "to Wikipedia and stored on this computer.", "small", True))
        crow = QHBoxLayout()
        self.contact_edit = QLineEdit(read_env("GAPFINDER_CONTACT"))
        self.contact_edit.setPlaceholderText("you@example.com")
        crow.addWidget(self.contact_edit, 1)
        crow.addWidget(button("Save", "primary", lambda: (write_env("GAPFINDER_CONTACT",
                                                                    self.contact_edit.text().strip()),
                                                          self.key_ok.setText("✓ Saved"))))
        bl.addLayout(crow)
        lay.addWidget(box)

        box2, bl2 = card()
        bl2.addWidget(label("Files"))
        r2 = QHBoxLayout()
        r2.addWidget(button("Open folder", None, lambda: open_path(HOME)))
        r2.addWidget(button("Advanced settings (config.toml)", None, lambda: open_path(CONFIG)))
        r2.addStretch(1)
        bl2.addLayout(r2)
        lay.addWidget(box2)

        box3, bl3 = card()
        bl3.addWidget(label("Scan log"))
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setPlaceholderText("The output of the last scan appears here.")
        bl3.addWidget(self.log_view, 1)
        lay.addWidget(box3, 1)
        return w

    def save_key(self):
        write_env("YOUTUBE_API_KEY", self.key_edit.text().strip())
        self.key_ok.setText("✓ Saved" if self.key_edit.text().strip() else "Key removed")
        self.refresh_scan()


def dark_title_bar(win):
    if sys.platform != "win32":
        return
    try:
        import ctypes
        hwnd = int(win.winId())
        val = ctypes.c_int(1)
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (new, old)
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), 4) == 0:
                break
        col = ctypes.c_int(0x00261408)  # caption colour BGR of #08 14 26
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(col), 4)
    except Exception:
        pass


def app_font():
    fams = set(QFontDatabase.families())
    for f in ("Segoe UI Variable Text", "Segoe UI", "Inter", "Helvetica Neue", "Arial"):
        if f in fams:
            return QFont(f, 10)
    return QFont()


def main():
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName("Gap Finder")
    app.setFont(app_font())
    app.setStyle("Fusion")
    app.setStyleSheet(QSS)
    pm = QPixmap(64, 64)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor(ACCENT))
    p.setPen(Qt.NoPen)
    p.drawEllipse(4, 4, 56, 56)
    p.setBrush(QColor(BG))
    p.drawEllipse(18, 18, 28, 28)
    p.end()
    app.setWindowIcon(QIcon(pm))
    gf.load_dotenv(ENV_FILE)
    win = Main()
    win.show()
    dark_title_bar(win)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
