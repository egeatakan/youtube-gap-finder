"""Gap Finder - desktop app.

    python gap_finder_gui.py            (or GapFinder.exe built with build_exe.bat)

Two screens: a start screen (API key, quota, one big Scan button) and the results list.
The API key is kept in a local .env file next to the program (git-ignored); config.toml, the
cache and the results live in the same folder.
"""
import csv
import io
import os
import queue
import re
import shutil
import sys
import threading
import tkinter as tk
import tkinter.font as tkfont
import tomllib
import traceback
import webbrowser
from argparse import Namespace
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import gap_finder as gf

try:
    import sv_ttk  # Windows 11 style theme
except ImportError:
    sv_ttk = None

if sys.platform == "win32":  # sharp text on high-DPI screens
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass

FROZEN = getattr(sys, "frozen", False)
HOME = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent
BUNDLE = Path(getattr(sys, "_MEIPASS", HOME))
CONFIG = HOME / "config.toml"
ENV_FILE = HOME / ".env"
STARS_FILE = HOME / "starred.txt"
SOURCES = HOME / "sources.toml"
DAILY_QUOTA = 10_000
UNITS_PER_TOPIC = 101

# navy theme
BG = "#0f1b33"        # window
PANEL = "#15264a"     # table rows
PANEL_ALT = "#122243"
FG = "#e6ebf5"
MUTED = "#93a3c0"
GOOD_BG = "#173f3a"   # score 4+ rows: dark teal
SELECT = "#2b4f8f"
OK_FG = "#5eead4"
WARN_FG = "#fbbf24"

COLUMNS = [  # key, heading, width, anchor, stretch
    ("star", "★", 36, "center", False),
    ("rank", "Score", 70, "center", False),
    ("title", "Topic", 320, "w", True),
    ("demand", "Views / year", 110, "e", False),
    ("yt_long", "Competing videos", 130, "center", False),
]


# ------------------------------------------------------------------ helpers

def read_key() -> str:
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            if line.startswith("YOUTUBE_API_KEY="):
                return line.split("=", 1)[1].strip().strip('"')
    return os.environ.get("YOUTUBE_API_KEY", "")


def write_key(key: str) -> None:
    keep = [ln for ln in (ENV_FILE.read_text(encoding="utf-8").splitlines() if ENV_FILE.exists() else [])
            if not ln.startswith("YOUTUBE_API_KEY=")]
    if key:
        keep.append(f"YOUTUBE_API_KEY={key}")
    ENV_FILE.write_text("\n".join(keep) + ("\n" if keep else ""), encoding="utf-8")


def ensure_config() -> None:
    if not CONFIG.exists() and (BUNDLE / "config.toml").exists():
        shutil.copy(BUNDLE / "config.toml", CONFIG)


def load_config() -> dict:
    try:
        return tomllib.loads(CONFIG.read_text(encoding="utf-8"))
    except Exception:
        return {}


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def fmt_int(v) -> str:
    n = num(v)
    return "" if n is None else f"{int(n):,}"


def open_path(p: Path) -> None:
    if os.name == "nt":
        os.startfile(p)
    else:
        webbrowser.open(p.as_uri())


class QueueWriter(io.TextIOBase):
    def __init__(self, q: queue.Queue):
        self.q = q

    def write(self, s):
        if s:
            self.q.put(s)
        return len(s)

    def flush(self):
        pass


# ------------------------------------------------------------------ app

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        ensure_config()
        self.cfg = load_config()
        self.delim = self.cfg.get("general", {}).get("csv_delimiter", ";")
        self.max_searches = int(self.cfg.get("youtube", {}).get("max_searches_per_run", 80))
        self.rows: list[dict] = []
        self.view: list[dict] = []
        self.stars = self.load_stars()
        self.sort_key, self.sort_desc = "rank", True
        self.log_q: queue.Queue = queue.Queue()
        self.log_lines: list[str] = []
        self.scanning = False
        self.scan_result = None
        self.progress = 0.0

        self.title("Gap Finder")
        self.setup_style()
        w, h = 980, 640
        self.geometry(f"{w}x{h}+{(self.winfo_screenwidth() - w) // 2}+{max(0, (self.winfo_screenheight() - h) // 3)}")
        self.minsize(820, 560)

        self.container = ttk.Frame(self)
        self.container.pack(fill="both", expand=True)
        self.home = self.build_home()
        self.listpage = self.build_list()
        self.srcpage = self.build_sources()
        self.refresh_home()
        self.show(self.home)
        self.after(120, self.pump)

    # ---------------- look

    def setup_style(self):
        fams = set(tkfont.families(self))
        self.ff = next((f for f in ("Segoe UI Variable Text", "Segoe UI", "Inter", "Helvetica") if f in fams),
                       "TkDefaultFont")
        self.ff_display = next((f for f in ("Segoe UI Variable Display", "Segoe UI Semibold", "Inter Display",
                                            "Inter") if f in fams), self.ff)
        if sv_ttk:
            sv_ttk.set_theme("dark")
        else:
            ttk.Style(self).theme_use("clam")
        s = ttk.Style(self)
        base = (self.ff, 10)
        self.configure(bg=BG)
        for w in ("TLabel", "TButton", "TCheckbutton", "TEntry", "TCombobox"):
            s.configure(w, font=base)
        for w in ("TFrame", "TLabel", "TCheckbutton"):
            s.configure(w, background=BG)
        s.configure("TLabel", foreground=FG)
        s.configure("TCheckbutton", foreground=FG)
        s.map("TCheckbutton", background=[("active", BG)])
        s.configure("Toolbutton", background=BG, foreground=FG)
        s.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=FG, borderwidth=0)
        s.map("Treeview", background=[("selected", SELECT)], foreground=[("selected", "#ffffff")])
        s.configure("Title.TLabel", font=(self.ff_display, 26, "bold"))
        s.configure("H2.TLabel", font=(self.ff_display, 15, "bold"))
        s.configure("Muted.TLabel", foreground=MUTED, font=(self.ff, 10))
        s.configure("Small.TLabel", foreground=MUTED, font=(self.ff, 9))
        s.configure("Ok.TLabel", foreground=OK_FG, font=(self.ff, 10))
        s.configure("Warn.TLabel", foreground=WARN_FG, font=(self.ff, 10))
        for name, fg in [("Title.TLabel", FG), ("H2.TLabel", FG), ("Muted.TLabel", MUTED), ("Small.TLabel", MUTED),
                         ("Ok.TLabel", OK_FG), ("Warn.TLabel", WARN_FG)]:
            s.configure(name, background=BG, foreground=fg)
            s.map(name, foreground=[("!disabled", fg)], background=[("!disabled", BG)])
        s.configure("Big.Accent.TButton", font=(self.ff, 13, "bold"), padding=(28, 12))
        s.configure("Accent.TButton", font=(self.ff, 10, "bold"))
        s.configure("Treeview", rowheight=32, font=(self.ff, 10))
        s.configure("Treeview.Heading", font=(self.ff, 10, "bold"))
        s.configure("Card.TFrame", relief="flat")
        s.configure("Quota.Horizontal.TProgressbar", thickness=6)
        s.configure("Scan.Horizontal.TProgressbar", thickness=8)

    def L(self, parent, text="", style="TLabel", **kw):
        """Label with explicit colours (the dark theme ignores colours set on derived styles)."""
        fg, font = {"TLabel": (FG, (self.ff, 10)), "Title.TLabel": (FG, (self.ff_display, 26, "bold")),
                    "H2.TLabel": (FG, (self.ff_display, 15, "bold")), "Muted.TLabel": (MUTED, (self.ff, 10)),
                    "Small.TLabel": (MUTED, (self.ff, 9)), "Ok.TLabel": (OK_FG, (self.ff, 10)),
                    "Warn.TLabel": (WARN_FG, (self.ff, 10))}[style]
        return ttk.Label(parent, text=text, background=BG, foreground=fg, font=font, **kw)

    def show(self, page):
        for child in self.container.winfo_children():
            child.pack_forget()
        page.pack(fill="both", expand=True)

    # ---------------- start screen

    def build_home(self):
        page = ttk.Frame(self.container)
        card = ttk.Frame(page, padding=36)
        card.place(relx=0.5, rely=0.47, anchor="center")

        self.L(card, text="Gap Finder", style="Title.TLabel").pack()
        self.L(card, text="Finds documentary topics people look up on Wikipedia\n"
                             "but that almost nobody covers on YouTube.",
                  style="Muted.TLabel", justify="center").pack(pady=(4, 24))

        # API key
        self.key_var = tk.StringVar(value=read_key())
        self.key_box = ttk.Frame(card)
        self.key_box.pack(fill="x")
        self.key_saved = ttk.Frame(self.key_box)
        self.L(self.key_saved, text="✓  YouTube API key saved", style="Ok.TLabel").pack(side="left")
        ttk.Button(self.key_saved, text="Change", command=self.edit_key).pack(side="right")
        self.key_edit = ttk.Frame(self.key_box)
        self.L(self.key_edit, text="YouTube API key").pack(anchor="w")
        row = ttk.Frame(self.key_edit)
        row.pack(fill="x", pady=(4, 0))
        self.key_entry = ttk.Entry(row, textvariable=self.key_var, show="•", width=40)
        self.key_entry.pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="Save", style="Accent.TButton", command=self.save_key).pack(side="left", padx=(8, 0))
        self.L(self.key_edit, text="Free: Google Cloud → YouTube Data API v3 → Credentials → API key",
                  style="Small.TLabel").pack(anchor="w", pady=(4, 0))

        # quota
        q = ttk.Frame(card)
        q.pack(fill="x", pady=(22, 0))
        top = ttk.Frame(q)
        top.pack(fill="x")
        self.L(top, text="Today's quota").pack(side="left")
        self.quota_lbl = self.L(top, text="", style="Muted.TLabel")
        self.quota_lbl.pack(side="right")
        self.quota_bar = ttk.Progressbar(q, maximum=DAILY_QUOTA)
        self.quota_bar.pack(fill="x", pady=(6, 0))

        # what to look for
        src = ttk.Frame(card)
        src.pack(fill="x", pady=(18, 0))
        self.L(src, text="Looking for").pack(side="left")
        ttk.Button(src, text="Change", command=self.open_sources).pack(side="right")
        self.src_lbl = self.L(src, text="", style="Muted.TLabel", wraplength=330, justify="right")
        self.src_lbl.pack(side="right", padx=(0, 10))

        # buttons
        btns = ttk.Frame(card)
        btns.pack(pady=(30, 0))
        self.scan_btn = ttk.Button(btns, text="Start scan", style="Big.Accent.TButton", command=self.start_scan)
        self.scan_btn.pack(side="left")
        self.list_btn = ttk.Button(btns, text="Show list  →", command=self.open_list, padding=(22, 12))
        self.list_btn.pack(side="left", padx=(12, 0))

        # progress (hidden until a scan runs)
        self.prog_box = ttk.Frame(card)
        self.prog_bar = ttk.Progressbar(self.prog_box, maximum=1000, length=420)
        self.prog_bar.pack(fill="x")
        self.prog_lbl = self.L(self.prog_box, text="", style="Muted.TLabel")
        self.prog_lbl.pack(pady=(6, 0))
        self.status_lbl = self.L(card, text="", style="Muted.TLabel", justify="center")
        self.status_lbl.pack(pady=(14, 0))

        # options, tucked away
        self.opts_open = tk.BooleanVar(value=False)
        self.opt_toggle = ttk.Button(card, text="Options ▾", command=self.toggle_opts, style="Toolbutton")
        self.opt_toggle.pack(pady=(8, 0))
        self.opts = ttk.Frame(card)
        self.demand_only = tk.BooleanVar(value=False)
        ttk.Checkbutton(self.opts, text="Demand only (uses no YouTube quota)",
                        variable=self.demand_only).pack(anchor="w")
        links = ttk.Frame(self.opts)
        links.pack(anchor="w", pady=(10, 0))
        ttk.Button(links, text="Edit settings (config.toml)", style="Toolbutton",
                   command=lambda: open_path(CONFIG)).pack(side="left")
        ttk.Button(links, text="Open folder", style="Toolbutton", command=lambda: open_path(HOME)).pack(side="left")
        ttk.Button(links, text="Scan log", style="Toolbutton", command=self.show_log).pack(side="left")
        return page

    def toggle_opts(self):
        if self.opts_open.get():
            self.opts.pack_forget()
            self.opt_toggle.config(text="Options ▾")
        else:
            self.opts.pack(pady=(6, 0), after=self.opt_toggle)
            self.opt_toggle.config(text="Options ▴")
        self.opts_open.set(not self.opts_open.get())

    def quota_used(self) -> int:
        try:
            return gf.Cache(HOME / "gapfinder_cache.sqlite").units_today()
        except Exception:
            return 0

    def show_quota(self, used: int):
        left = max(0, DAILY_QUOTA - used) // UNITS_PER_TOPIC
        self.quota_bar["value"] = min(used, DAILY_QUOTA)
        if left == 0:
            self.quota_lbl.config(text="used up for today · resets 09:00 (Italy)", foreground=WARN_FG)
        else:
            self.quota_lbl.config(text=f"about {left} topics left · resets 09:00 (Italy)", foreground=MUTED)

    def refresh_home(self):
        for w in (self.key_saved, self.key_edit):
            w.pack_forget()
        (self.key_saved if read_key() else self.key_edit).pack(fill="x")
        self.show_quota(self.quota_used())
        self.src_lbl.config(text=self.sources_summary())
        has_results = bool(self.result_files())
        self.list_btn.state(["!disabled"] if has_results else ["disabled"])
        if not self.scanning:
            self.status_lbl.config(text="" if has_results else "No results yet. Press Start scan.")

    def edit_key(self):
        self.key_saved.pack_forget()
        self.key_edit.pack(fill="x")
        self.key_entry.focus_set()

    def save_key(self):
        key = self.key_var.get().strip()
        if not key:
            return
        write_key(key)
        self.refresh_home()

    # ---------------- scan

    def start_scan(self):
        if self.scanning:
            return
        key = read_key() or self.key_var.get().strip()
        if not key and not self.demand_only.get():
            messagebox.showinfo("Gap Finder", "Paste your YouTube API key and press Save first.\n\n"
                                              "(Or open Options and tick 'Demand only'.)")
            self.edit_key()
            return
        no_yt = self.demand_only.get() or not key
        if not no_yt and DAILY_QUOTA - self.quota_used() < UNITS_PER_TOPIC:
            if not messagebox.askyesno("Gap Finder", "Today's YouTube quota is used up (it resets at 09:00, "
                                                     "Italian time).\n\nScan anyway? New topics will only get "
                                                     "Wikipedia numbers; topics checked before keep their "
                                                     "YouTube results."):
                return
        self.quota_hit = False
        self.scanning = True
        self.progress = 0.0
        self.log_lines = []
        self.scan_btn.state(["disabled"])
        self.list_btn.state(["disabled"])
        self.scan_btn.config(text="Scanning…")
        self.prog_bar["value"] = 0
        self.prog_box.pack(pady=(22, 0), before=self.status_lbl)
        self.prog_lbl.config(text="Starting…")
        self.status_lbl.config(text="This takes a few minutes. You can leave the window open.")
        tags = ""
        args = Namespace(cmd="scan", no_youtube=self.demand_only.get() or not key, out=str(HOME / "results.csv"),
                         tags=tags)
        threading.Thread(target=self.run_scan, args=(args, key), daemon=True).start()

    def run_scan(self, args, key):
        old = sys.stdout, sys.stderr
        sys.stdout = sys.stderr = QueueWriter(self.log_q)
        ok = False
        try:
            if key:
                os.environ["YOUTUBE_API_KEY"] = key
            cfg = gf.apply_sources(load_config(), CONFIG)
            cache = gf.Cache(HOME / "gapfinder_cache.sqlite")
            g = cfg.get("general", {})
            http = gf.Http(cache, g.get("user_agent", "GapFinder/0.1"), float(g.get("requests_per_second", 4)))
            gf.cmd_scan(args, cfg, http, cache)
            ok = True
        except Exception:
            self.log_q.put("\n" + traceback.format_exc())
        finally:
            sys.stdout, sys.stderr = old
            self.scan_result = ok

    def read_progress(self, line: str):
        """Turn the scanner's log lines into a progress fraction and a friendly status."""
        s = line.strip()
        q = re.search(r"quota (?:used )?today:? (\d+)", s)
        if q:
            self.show_quota(int(q.group(1)))
        if "quota exhausted" in s or "daily_unit_budget reached" in s:
            self.quota_hit = True
            self.show_quota(DAILY_QUOTA)
            self.prog_lbl.config(text="Today's YouTube quota ran out, finishing with saved results…")
        m = re.match(r"(\d)/4 (.*)", s)
        if m:
            step = int(m.group(1))
            self.progress = {1: 0.02, 2: 0.10, 3: 0.20, 4: 0.50}[step]
            self.prog_lbl.config(text={1: "Collecting topics from Wikipedia…", 2: "Checking topics…",
                                       3: "Measuring interest (Wikipedia views)…",
                                       4: "Counting existing YouTube videos…"}[step])
            if "skipped" in s:
                self.progress = 0.95
            return
        m = re.match(r"(\d+)/(\d+)$", s)
        if m:
            self.progress = 0.20 + 0.30 * int(m.group(1)) / max(1, int(m.group(2)))
            return
        m = re.match(r"(\d+) new searches", s)
        if m:
            self.progress = 0.50 + 0.48 * min(1, int(m.group(1)) / max(1, self.max_searches))

    def scan_done(self, ok):
        self.scanning = False
        self.scan_btn.state(["!disabled"])
        self.scan_btn.config(text="Start scan")
        self.prog_box.pack_forget()
        self.refresh_home()
        if ok:
            self.status_lbl.config(text="Done.")
            self.open_list(select="results.csv")
            if getattr(self, "quota_hit", False):
                self.notice.config(text="Today's YouTube quota ran out during the scan. Topics checked before keep "
                                        "their results; scan again after 09:00 (Italy) to check the rest.")
                self.notice.pack(fill="x", pady=(10, 0), after=self.filter_bar)
            else:
                self.notice.pack_forget()
        else:
            self.status_lbl.config(text="The scan stopped with an error.")
            self.show_log()

    def pump(self):
        new = []
        while not self.log_q.empty():
            new.append(self.log_q.get_nowait())
        if new:
            text = "".join(new)
            for ln in text.splitlines():
                self.log_lines.append(ln)
                if self.scanning:
                    self.read_progress(ln)
            self.prog_bar["value"] = int(self.progress * 1000)
        if self.scanning:
            self._tick = getattr(self, "_tick", 0) + 1
            if self._tick % 16 == 0:  # about every 2 s
                self.show_quota(self.quota_used())
        if self.scan_result is not None:
            ok, self.scan_result = self.scan_result, None
            self.scan_done(ok)
        self.after(120, self.pump)

    def show_log(self):
        win = tk.Toplevel(self)
        win.title("Scan log")
        win.geometry("760x420")
        win.configure(bg=BG)
        t = tk.Text(win, wrap="none", font=("Consolas", 10), relief="flat", padx=10, pady=10, bg=BG, fg=FG,
                    insertbackground=FG)
        t.pack(fill="both", expand=True)
        t.insert("1.0", "\n".join(self.log_lines) or "No scan has run in this session yet.")
        t.config(state="disabled")

    # ---------------- sources screen

    def current_profile(self) -> dict:
        src = gf.load_sources(SOURCES)
        if src:
            return src
        return {"themes": ["scandals", "collapses"], "languages": ["en"], "keywords": [], "topics": []}

    def sources_summary(self) -> str:
        src = gf.load_sources(SOURCES)
        if not src:
            n = len(self.cfg.get("seeds", []))
            return f"the default list in config.toml ({n} sources)"
        themes = [gf.THEMES[t][0] for t in src["themes"] if t in gf.THEMES]
        if src["keywords"] or src["topics"]:
            themes.append("your own keywords")
        langs = [gf.LANGUAGES[w] for w in src["languages"] if w in gf.LANGUAGES]
        return f"{', '.join(themes) or 'nothing yet'} · in {', '.join(langs) or 'no language'}"

    def build_sources(self):
        page = ttk.Frame(self.container, padding=(24, 16, 24, 16))
        bar = ttk.Frame(page)
        bar.pack(fill="x")
        ttk.Button(bar, text="←  Back", command=self.go_home).pack(side="left")
        self.L(bar, text="What should Gap Finder look for?", style="H2.TLabel").pack(side="left", padx=(16, 0))

        cols = ttk.Frame(page)
        cols.pack(fill="x", pady=(18, 0))
        left = ttk.Frame(cols)
        left.pack(side="left", fill="both", expand=True)
        right = ttk.Frame(cols)
        right.pack(side="left", fill="y", padx=(30, 0))

        self.L(left, text="Kinds of story").pack(anchor="w")
        self.theme_vars = {}
        for key, (label, desc, _) in gf.THEMES.items():
            row = ttk.Frame(left)
            row.pack(anchor="w", pady=2)
            v = tk.BooleanVar()
            ttk.Checkbutton(row, text=label, variable=v, width=20).pack(side="left")
            self.L(row, text=desc, style="Small.TLabel").pack(side="left")
            self.theme_vars[key] = v

        self.L(right, text="Search these Wikipedias").pack(anchor="w")
        self.lang_vars = {}
        for code, name in gf.LANGUAGES.items():
            v = tk.BooleanVar()
            ttk.Checkbutton(right, text=f"{name}  ({code})", variable=v).pack(anchor="w", pady=2)
            self.lang_vars[code] = v

        own = ttk.Frame(page)
        own.pack(fill="both", expand=True, pady=(18, 0))
        own.columnconfigure(0, weight=1)
        own.columnconfigure(1, weight=1)
        self.kw_list = self.item_box(own, 0, "Your own keywords",
                                     "Any word or phrase, searched on that Wikipedia (e.g. caso Parmalat)")
        self.tp_list = self.item_box(own, 1, "Specific topics",
                                     "Exact Wikipedia page titles you want checked (e.g. Felice Riva)")

        bottom = ttk.Frame(page)
        bottom.pack(fill="x", pady=(14, 0))
        ttk.Button(bottom, text="Save", style="Accent.TButton", command=self.save_sources).pack(side="right")
        self.reset_btn = ttk.Button(bottom, text="Use the default list (config.toml)", command=self.reset_sources)
        self.reset_btn.pack(side="right", padx=8)
        self.L(bottom, text="Every kind × language adds about 100 Wikipedia pages. YouTube is checked for the most "
                            "promising 80 per scan.", style="Small.TLabel", wraplength=520,
               justify="left").pack(side="left")
        return page

    def item_box(self, parent, col, title, hint):
        box = ttk.Frame(parent)
        box.grid(row=0, column=col, sticky="nsew", padx=(0, 16) if col == 0 else (16, 0))
        self.L(box, text=title).pack(anchor="w")
        self.L(box, text=hint, style="Small.TLabel").pack(anchor="w", pady=(0, 6))
        row = ttk.Frame(box)
        row.pack(fill="x")
        var = tk.StringVar()
        ent = ttk.Entry(row, textvariable=var)
        ent.pack(side="left", fill="x", expand=True)
        lang = tk.StringVar(value="en")
        ttk.Combobox(row, textvariable=lang, values=list(gf.LANGUAGES), state="readonly", width=4).pack(
            side="left", padx=6)
        lb = tk.Listbox(box, height=5, bg=PANEL, fg=FG, selectbackground=SELECT, relief="flat",
                        highlightthickness=0, font=(self.ff, 10), activestyle="none")

        def add(*_):
            text = var.get().strip()
            if text:
                lb.insert("end", f"[{lang.get()}] {text}")
                var.set("")

        ttk.Button(row, text="Add", command=add).pack(side="left")
        ent.bind("<Return>", add)
        lb.pack(fill="both", expand=True, pady=(6, 0))
        ttk.Button(box, text="Remove selected", style="Toolbutton",
                   command=lambda: [lb.delete(i) for i in reversed(lb.curselection())]).pack(anchor="e")
        return lb

    @staticmethod
    def list_items(lb):
        out = []
        for line in lb.get(0, "end"):
            m = re.match(r"\[(\w+)\] (.*)", line)
            if m:
                out.append((m.group(1), m.group(2)))
        return out

    def open_sources(self):
        prof = self.current_profile()
        for k, v in self.theme_vars.items():
            v.set(k in prof["themes"])
        for k, v in self.lang_vars.items():
            v.set(k in prof["languages"])
        self.kw_list.delete(0, "end")
        for kw in prof["keywords"]:
            self.kw_list.insert("end", f"[{kw['wiki']}] {kw['query']}")
        self.tp_list.delete(0, "end")
        for t in prof["topics"]:
            self.tp_list.insert("end", f"[{t['wiki']}] {t['title']}")
        self.reset_btn.state(["!disabled"] if SOURCES.exists() else ["disabled"])
        self.show(self.srcpage)

    def save_sources(self):
        prof = {"themes": [k for k, v in self.theme_vars.items() if v.get()],
                "languages": [k for k, v in self.lang_vars.items() if v.get()],
                "keywords": [{"wiki": w, "query": q} for w, q in self.list_items(self.kw_list)],
                "topics": [{"wiki": w, "title": t} for w, t in self.list_items(self.tp_list)]}
        if not gf.build_seeds(prof):
            messagebox.showinfo("Gap Finder", "Pick at least one kind of story and one Wikipedia,\n"
                                              "or add your own keywords or topics.")
            return
        gf.save_sources(SOURCES, prof)
        self.go_home()

    def reset_sources(self):
        if SOURCES.exists() and messagebox.askyesno("Gap Finder", "Go back to the default list in config.toml?"):
            SOURCES.unlink()
            self.go_home()

    # ---------------- list screen

    def build_list(self):
        page = ttk.Frame(self.container, padding=(20, 16, 20, 16))

        bar = ttk.Frame(page)
        bar.pack(fill="x")
        ttk.Button(bar, text="←  Back", command=self.go_home).pack(side="left")
        self.L(bar, text="Topics", style="H2.TLabel").pack(side="left", padx=(16, 0))
        self.count_lbl = self.L(bar, text="", style="Muted.TLabel")
        self.count_lbl.pack(side="left", padx=(10, 0), pady=(4, 0))
        ttk.Button(bar, text="Export…", command=self.export).pack(side="right")
        self.file_var = tk.StringVar()
        self.file_box = ttk.Combobox(bar, textvariable=self.file_var, state="readonly", width=18)
        self.file_box.pack(side="right", padx=8)
        self.file_box.bind("<<ComboboxSelected>>", lambda e: self.load_file())

        flt = ttk.Frame(page)
        flt.pack(fill="x", pady=(14, 10))
        self.filter_bar = flt
        self.notice = self.L(page, text="", style="Warn.TLabel", wraplength=900, justify="left")
        self.search_var = tk.StringVar()
        self.L(flt, text="Search").pack(side="left", padx=(0, 8))
        ttk.Entry(flt, textvariable=self.search_var, width=28).pack(side="left")
        self.best_var = tk.BooleanVar(value=True)
        self.untold_var = tk.BooleanVar(value=False)
        self.starred_var = tk.BooleanVar(value=False)
        for text, var in [("Best only (score 3+)", self.best_var), ("No English article", self.untold_var),
                          ("★ Starred", self.starred_var)]:
            ttk.Checkbutton(flt, text=text, variable=var, command=self.apply_filters,
                            style="Toggle.TButton" if sv_ttk else "TCheckbutton").pack(side="left", padx=(14, 0))
        self.search_var.trace_add("write", lambda *a: self.apply_filters())

        body = ttk.Frame(page)
        body.pack(fill="both", expand=True)
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)

        tf = ttk.Frame(body)
        tf.grid(row=0, column=0, sticky="nsew")
        self.tree = ttk.Treeview(tf, columns=[c[0] for c in COLUMNS], show="headings", selectmode="browse")
        for key, head, width, anchor, stretch in COLUMNS:
            self.tree.heading(key, text=head, command=lambda k=key: self.sort_by(k))
            self.tree.column(key, width=width, minwidth=30, anchor=anchor, stretch=stretch)
        ys = ttk.Scrollbar(tf, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=ys.set)
        self.tree.pack(side="left", fill="both", expand=True)
        ys.pack(side="left", fill="y")
        self.tree.tag_configure("good", background=GOOD_BG)
        self.tree.tag_configure("odd", background=PANEL_ALT)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.show_detail())
        self.tree.bind("<Double-1>", lambda e: self.open_link("wiki_url"))
        self.tree.bind("<Button-1>", self.on_click)
        self.tree.bind("<space>", lambda e: self.toggle_star())

        # detail panel
        d = ttk.Frame(body, padding=(18, 4, 0, 0), width=280)
        d.grid(row=0, column=1, sticky="ns")
        d.grid_propagate(False)
        self.d_title = self.L(d, text="", style="H2.TLabel", wraplength=260, justify="left")
        self.d_title.pack(anchor="w")
        self.d_sub = self.L(d, text="Select a topic to see details.", style="Muted.TLabel", wraplength=260,
                               justify="left")
        self.d_sub.pack(anchor="w", pady=(4, 14))
        self.d_facts = self.L(d, text="", wraplength=260, justify="left")
        self.d_facts.pack(anchor="w")
        self.d_comp = self.L(d, text="", style="Muted.TLabel", wraplength=260, justify="left")
        self.d_comp.pack(anchor="w", pady=(10, 16))
        self.b_wiki = ttk.Button(d, text="Open Wikipedia page", style="Accent.TButton",
                                 command=lambda: self.open_link("wiki_url"))
        self.b_video = ttk.Button(d, text="Watch strongest competitor", command=lambda: self.open_link("yt_top_url"))
        self.b_star = ttk.Button(d, text="☆  Add to shortlist", command=self.toggle_star)
        for b in (self.b_wiki, self.b_video, self.b_star):
            b.pack(fill="x", pady=3)
            b.state(["disabled"])
        self.L(d, text="Score: higher is better.\n4+ is very promising, under 2 is crowded.\n"
                          "Green rows: score 4+.", style="Small.TLabel", justify="left").pack(side="bottom",
                                                                                              anchor="w")
        return page

    def go_home(self):
        self.refresh_home()
        self.show(self.home)

    def result_files(self):
        return sorted(HOME.glob("*.csv"), key=lambda p: p.stat().st_mtime, reverse=True)

    def open_list(self, select=None):
        names = [p.name for p in self.result_files()]
        if not names:
            return
        self.file_box.config(values=names)
        self.file_var.set(select if select in names else (self.file_var.get() if self.file_var.get() in names
                                                          else names[0]))
        self.load_file()
        self.show(self.listpage)

    def load_file(self):
        path = HOME / self.file_var.get()
        try:
            with open(path, encoding="utf-8-sig", newline="") as f:
                rows = list(csv.DictReader(f, delimiter=self.delim))
        except Exception as e:
            messagebox.showerror("Gap Finder", f"Could not read {path.name}:\n{e}")
            return
        for r in rows:
            r["checked"] = str(r.get("yt_checked", "")).lower() == "true"
            r["rank"] = num(r.get("score")) if r["checked"] else num(r.get("pre_score"))
            t = r.get("source_title", "")
            r["title"] = t if r.get("source_wiki") == "en" else f"{t}  ({r.get('source_wiki', '').upper()})"
            r["untold"] = "missing" if not r.get("en_title") else "yes"
        self.rows = rows
        self.apply_filters()

    def apply_filters(self):
        text = self.search_var.get().strip().lower()
        any_checked = any(r["checked"] for r in self.rows)
        out = []
        for r in self.rows:
            if any_checked and not r["checked"]:
                continue
            if self.best_var.get() and (r["rank"] or 0) < 3:
                continue
            if text and text not in r.get("source_title", "").lower() and text not in r.get("en_title", "").lower():
                continue
            if self.untold_var.get() and r.get("en_title"):
                continue
            if self.starred_var.get() and r.get("source_title") not in self.stars:
                continue
            out.append(r)
        self.view = out
        self.sort_rows()

    def sort_by(self, key):
        text_cols = ("title", "untold")
        self.sort_desc = (not self.sort_desc) if key == self.sort_key else key not in text_cols
        self.sort_key = key
        self.sort_rows()

    def sort_rows(self):
        k = self.sort_key
        if k == "star":
            keyf = lambda r: r.get("source_title") in self.stars
        elif k in ("title", "untold"):
            keyf = lambda r: (r.get(k) or "").lower()
        else:
            keyf = lambda r: (num(r.get(k)) is not None, num(r.get(k)) or 0)
        self.view.sort(key=keyf, reverse=self.sort_desc)
        for key, head, *_ in COLUMNS:
            self.tree.heading(key, text=head + ((" ↓" if self.sort_desc else " ↑") if key == k else ""))
        self.redraw()

    def redraw(self, keep=None):
        self.tree.delete(*self.tree.get_children())
        for i, r in enumerate(self.view):
            tags = ["good"] if (r["rank"] or 0) >= 4 and r["checked"] else (["odd"] if i % 2 else [])
            yl = r.get("yt_long", "")
            self.tree.insert("", "end", iid=str(i), tags=tags, values=[
                "★" if r.get("source_title") in self.stars else "☆",
                "" if r["rank"] is None else f"{r['rank']:.1f}",
                r["title"], fmt_int(r.get("demand")),
                "–" if yl == "" else fmt_int(yl)])
        n_all = sum(1 for r in self.rows if r["checked"]) or len(self.rows)
        self.count_lbl.config(text=f"{len(self.view)} of {n_all}")
        if keep is not None and self.tree.exists(keep):
            self.tree.selection_set(keep)
            self.tree.see(keep)
        else:
            self.show_detail()

    def current(self):
        sel = self.tree.selection()
        return self.view[int(sel[0])] if sel else None

    def show_detail(self):
        r = self.current()
        if not r:
            self.d_title.config(text="")
            self.d_sub.config(text="Select a topic to see details.")
            self.d_facts.config(text="")
            self.d_comp.config(text="")
            for b in (self.b_wiki, self.b_video, self.b_star):
                b.state(["disabled"])
            return
        self.d_title.config(text=r.get("source_title", ""))
        sub = f"{r.get('source_wiki', '').upper()} Wikipedia"
        sub += (f" · English: {r['en_title']}" if r.get("en_title") else " · no English article")
        self.d_sub.config(text=sub)
        facts = [f"Score  {r['rank']:.2f}" if r["rank"] is not None else "Score  –",
                 f"Views per year  {fmt_int(r.get('demand'))}"]
        if r["checked"]:
            facts.append(f"Competing long videos  {fmt_int(r.get('yt_long')) or '0'}")
            facts.append(f"Their total views  {fmt_int(r.get('yt_long_views_sum')) or '0'}")
            if r.get("yt_newest_long_year"):
                facts.append(f"Newest one  {r['yt_newest_long_year'].split('.')[0]}")
        self.d_facts.config(text="\n".join(facts))
        comp = r.get("yt_top_title", "")
        self.d_comp.config(text=f"Strongest competitor:\n“{comp}”" if comp else "No competing video found.")
        self.b_wiki.state(["!disabled"])
        self.b_video.state(["!disabled"] if r.get("yt_top_url") else ["disabled"])
        self.b_star.state(["!disabled"])
        starred = r.get("source_title") in self.stars
        self.b_star.config(text="★  On your shortlist" if starred else "☆  Add to shortlist")

    def on_click(self, e):
        if self.tree.identify_region(e.x, e.y) == "cell" and self.tree.identify_column(e.x) == "#1":
            row = self.tree.identify_row(e.y)
            if row:
                self.tree.selection_set(row)
                self.toggle_star()
                return "break"

    def open_link(self, field):
        r = self.current()
        if r and r.get(field):
            webbrowser.open(r[field])

    def toggle_star(self):
        r = self.current()
        if not r:
            return
        self.stars.symmetric_difference_update({r.get("source_title")})
        STARS_FILE.write_text("\n".join(sorted(self.stars)) + "\n", encoding="utf-8")
        sel = self.tree.selection()
        self.redraw(keep=sel[0] if sel else None)
        self.show_detail()

    def load_stars(self) -> set[str]:
        if STARS_FILE.exists():
            return {ln for ln in STARS_FILE.read_text(encoding="utf-8").splitlines() if ln.strip()}
        return set()

    def export(self):
        if not self.view:
            return
        path = filedialog.asksaveasfilename(initialdir=HOME, initialfile="topics.csv", defaultextension=".csv",
                                            filetypes=[("CSV", "*.csv")])
        if not path:
            return
        skip = {"checked", "rank", "title", "untold"}
        fields = [k for k in self.rows[0] if k not in skip]
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fields, delimiter=self.delim, extrasaction="ignore")
            w.writeheader()
            w.writerows(self.view)


if __name__ == "__main__":
    App().mainloop()
