"""Gap Finder - desktop window.

    python gap_finder_gui.py            (or the GapFinder.exe built with build_exe.bat)

Uses only the Python standard library on top of gap_finder.py. The API key is kept in a local
.env file next to the program (git-ignored); config.toml, the cache and results live there too.
"""
import csv
import io
import os
import queue
import shutil
import sys
import threading
import tkinter as tk
import tomllib
import traceback
import webbrowser
from argparse import Namespace
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import gap_finder as gf

FROZEN = getattr(sys, "frozen", False)
HOME = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent
BUNDLE = Path(getattr(sys, "_MEIPASS", HOME))
CONFIG = HOME / "config.toml"
ENV_FILE = HOME / ".env"
STARS_FILE = HOME / "starred.txt"
DAILY_QUOTA = 10_000

COLUMNS = [  # (csv field or computed key, heading, width, anchor)
    ("star", "★", 34, "center"),
    ("rank", "Score", 64, "e"),
    ("source_title", "Topic", 300, "w"),
    ("en_title", "English article", 200, "w"),
    ("source_wiki", "Wiki", 44, "center"),
    ("demand", "Views / year", 96, "e"),
    ("yt_long", "Long videos", 84, "e"),
    ("yt_long_views_sum", "Their views", 96, "e"),
    ("yt_newest_long_year", "Newest", 64, "center"),
    ("yt_top_title", "Strongest competitor", 300, "w"),
]


# ------------------------------------------------------------------ small helpers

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


class QueueWriter(io.TextIOBase):
    def __init__(self, q: queue.Queue):
        self.q = q

    def write(self, s):
        if s:
            self.q.put(s)
        return len(s)

    def flush(self):
        pass


# ------------------------------------------------------------------ the window

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        ensure_config()
        self.title("Gap Finder")
        self.geometry("1400x800")
        self.minsize(1000, 560)
        self.cfg = load_config()
        self.delim = self.cfg.get("general", {}).get("csv_delimiter", ";")
        self.rows: list[dict] = []
        self.view: list[dict] = []
        self.stars = self.load_stars()
        self.sort_key, self.sort_desc = "rank", True
        self.log_q: queue.Queue = queue.Queue()
        self.scanning = False
        self.scan_result = None

        style = ttk.Style(self)
        if "vista" in style.theme_names():
            style.theme_use("vista")
        style.configure("Treeview", rowheight=24)
        style.configure("Big.TButton", font=("Segoe UI", 11, "bold"), padding=8)

        self.build_sidebar()
        self.build_main()
        self.refresh_quota()
        self.refresh_files()
        self.after(100, self.pump_log)

    # ---------------- layout

    def build_sidebar(self):
        side = ttk.Frame(self, padding=12)
        side.pack(side="left", fill="y")

        ttk.Label(side, text="Gap Finder", font=("Segoe UI", 16, "bold")).pack(anchor="w")
        ttk.Label(side, text="High demand on Wikipedia,\nlittle on YouTube.", foreground="#666").pack(anchor="w",
                                                                                                    pady=(0, 12))

        box = ttk.LabelFrame(side, text="YouTube API key", padding=8)
        box.pack(fill="x")
        self.key_var = tk.StringVar(value=read_key())
        self.key_entry = ttk.Entry(box, textvariable=self.key_var, show="•", width=30)
        self.key_entry.pack(fill="x")
        row = ttk.Frame(box)
        row.pack(fill="x", pady=(6, 0))
        self.show_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(row, text="Show", variable=self.show_var,
                        command=lambda: self.key_entry.config(show="" if self.show_var.get() else "•")).pack(side="left")
        ttk.Button(row, text="Save", command=self.save_key).pack(side="right")

        box = ttk.LabelFrame(side, text="Today's YouTube quota", padding=8)
        box.pack(fill="x", pady=10)
        self.quota_bar = ttk.Progressbar(box, maximum=DAILY_QUOTA, length=220)
        self.quota_bar.pack(fill="x")
        self.quota_lbl = ttk.Label(box, text="")
        self.quota_lbl.pack(anchor="w", pady=(4, 0))
        ttk.Label(box, text="Resets at 09:00 Italian time.", foreground="#666").pack(anchor="w")

        box = ttk.LabelFrame(side, text="Scan", padding=8)
        box.pack(fill="x")
        self.demand_only = tk.BooleanVar(value=not self.key_var.get())
        ttk.Checkbutton(box, text="Demand only (no quota used)", variable=self.demand_only).pack(anchor="w")
        ttk.Label(box, text="Seed groups (none ticked = all):").pack(anchor="w", pady=(8, 2))
        self.tag_vars: dict[str, tk.BooleanVar] = {}
        for tag in sorted({s.get("tag", "") for s in self.cfg.get("seeds", []) if s.get("tag")}):
            v = tk.BooleanVar(value=False)
            ttk.Checkbutton(box, text=tag, variable=v).pack(anchor="w", padx=8)
            self.tag_vars[tag] = v
        ttk.Label(box, text="Save results as:").pack(anchor="w", pady=(8, 2))
        self.out_var = tk.StringVar(value="results.csv")
        ttk.Entry(box, textvariable=self.out_var).pack(fill="x")
        self.start_btn = ttk.Button(side, text="▶  Start scan", style="Big.TButton", command=self.start_scan)
        self.start_btn.pack(fill="x", pady=12)
        self.busy = ttk.Progressbar(side, mode="indeterminate")

        ttk.Button(side, text="Open folder", command=lambda: os.startfile(HOME) if os.name == "nt"
                   else webbrowser.open(HOME.as_uri())).pack(side="bottom", fill="x")
        ttk.Button(side, text="Edit config.toml", command=self.open_config).pack(side="bottom", fill="x", pady=4)

    def build_main(self):
        main = ttk.Frame(self, padding=(0, 12, 12, 12))
        main.pack(side="left", fill="both", expand=True)
        self.tabs = ttk.Notebook(main)
        self.tabs.pack(fill="both", expand=True)

        # results tab
        res = ttk.Frame(self.tabs, padding=8)
        self.tabs.add(res, text="  Results  ")
        top = ttk.Frame(res)
        top.pack(fill="x")
        ttk.Label(top, text="File:").pack(side="left")
        self.file_var = tk.StringVar()
        self.file_box = ttk.Combobox(top, textvariable=self.file_var, state="readonly", width=28)
        self.file_box.pack(side="left", padx=(4, 16))
        self.file_box.bind("<<ComboboxSelected>>", lambda e: self.load_file())
        ttk.Label(top, text="Search:").pack(side="left")
        self.search_var = tk.StringVar()
        ttk.Entry(top, textvariable=self.search_var, width=24).pack(side="left", padx=(4, 16))
        ttk.Label(top, text="Min score:").pack(side="left")
        self.min_var = tk.StringVar(value="0")
        ttk.Spinbox(top, from_=0, to=10, increment=0.5, textvariable=self.min_var, width=5).pack(side="left",
                                                                                                padx=(4, 16))
        ttk.Label(top, text="Max long videos:").pack(side="left")
        self.max_var = tk.StringVar(value="25")
        ttk.Spinbox(top, from_=0, to=25, increment=1, textvariable=self.max_var, width=4).pack(side="left",
                                                                                              padx=(4, 16))
        ttk.Label(top, text="Wiki:").pack(side="left")
        self.wiki_var = tk.StringVar(value="all")
        self.wiki_box = ttk.Combobox(top, textvariable=self.wiki_var, state="readonly", width=5,
                                     values=["all"])
        self.wiki_box.pack(side="left", padx=4)

        flt = ttk.Frame(res)
        flt.pack(fill="x", pady=6)
        self.untold_var = tk.BooleanVar(value=False)
        self.checked_var = tk.BooleanVar(value=True)
        self.starred_var = tk.BooleanVar(value=False)
        for text, var in [("No English article only", self.untold_var), ("YouTube-checked only", self.checked_var),
                          ("★ starred only", self.starred_var)]:
            ttk.Checkbutton(flt, text=text, variable=var, command=self.apply_filters).pack(side="left", padx=(0, 16))
        ttk.Button(flt, text="Export view…", command=self.export).pack(side="right")
        self.count_lbl = ttk.Label(flt, text="", foreground="#666")
        self.count_lbl.pack(side="right", padx=12)
        for v in (self.search_var, self.min_var, self.max_var, self.wiki_var):
            v.trace_add("write", lambda *a: self.apply_filters())

        frame = ttk.Frame(res)
        frame.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(frame, columns=[c[0] for c in COLUMNS], show="headings", selectmode="browse")
        for key, head, width, anchor in COLUMNS:
            self.tree.heading(key, text=head, command=lambda k=key: self.sort_by(k))
            self.tree.column(key, width=width, anchor=anchor, stretch=key in ("source_title", "yt_top_title"))
        ys = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        xs = ttk.Scrollbar(frame, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        xs.grid(row=1, column=0, sticky="ew")
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        self.tree.tag_configure("good", background="#e8f5e9")
        self.tree.tag_configure("star", foreground="#b23a2e")
        self.tree.bind("<Double-1>", self.on_double)
        self.tree.bind("<Button-1>", self.on_click)
        self.tree.bind("<space>", lambda e: self.toggle_star())
        self.tree.bind("<Button-3>", self.on_menu)
        self.menu = tk.Menu(self, tearoff=0)
        self.menu.add_command(label="Open Wikipedia page", command=lambda: self.open_link("wiki_url"))
        self.menu.add_command(label="Open strongest competing video", command=lambda: self.open_link("yt_top_url"))
        self.menu.add_command(label="Star / unstar", command=self.toggle_star)
        ttk.Label(res, text="Double-click: Wikipedia · Right-click: more · Click ★ or press Space to star · "
                            "Green rows: score ≥ 4", foreground="#666").pack(anchor="w", pady=(6, 0))

        # log tab
        logf = ttk.Frame(self.tabs, padding=8)
        self.tabs.add(logf, text="  Scan log  ")
        self.log = tk.Text(logf, wrap="none", font=("Consolas", 10), state="disabled", bg="#1e1e1e", fg="#ddd")
        self.log.pack(fill="both", expand=True)

    # ---------------- key, quota, config

    def save_key(self):
        write_key(self.key_var.get().strip())
        if self.key_var.get().strip():
            self.demand_only.set(False)
        messagebox.showinfo("Gap Finder", "API key saved on this computer (.env).")

    def refresh_quota(self):
        try:
            used = gf.Cache(HOME / "gapfinder_cache.sqlite").units_today()
        except Exception:
            used = 0
        self.quota_bar["value"] = min(used, DAILY_QUOTA)
        left = max(0, DAILY_QUOTA - used)
        self.quota_lbl.config(text=f"{used:,} / {DAILY_QUOTA:,} used  (≈ {left // 101} topics left)")

    def open_config(self):
        if os.name == "nt":
            os.startfile(CONFIG)
        else:
            webbrowser.open(CONFIG.as_uri())

    # ---------------- scan

    def start_scan(self):
        if self.scanning:
            return
        key = self.key_var.get().strip()
        if not self.demand_only.get() and not key:
            messagebox.showwarning("Gap Finder", "Enter a YouTube API key, or tick 'Demand only'.")
            return
        self.scanning = True
        self.start_btn.config(state="disabled", text="Scanning…")
        self.busy.pack(fill="x", after=self.start_btn)
        self.busy.start(12)
        self.log.config(state="normal")
        self.log.delete("1.0", "end")
        self.log.config(state="disabled")
        self.tabs.select(1)
        tags = ",".join(t for t, v in self.tag_vars.items() if v.get())
        out = self.out_var.get().strip() or "results.csv"
        if not out.lower().endswith(".csv"):
            out += ".csv"
        args = Namespace(cmd="scan", no_youtube=self.demand_only.get(), out=str(HOME / out), tags=tags)
        threading.Thread(target=self.run_scan, args=(args, key, out), daemon=True).start()

    def run_scan(self, args, key, out):
        old_out, old_err = sys.stdout, sys.stderr
        sys.stdout = sys.stderr = QueueWriter(self.log_q)
        ok = False
        try:
            if key and not args.no_youtube:
                os.environ["YOUTUBE_API_KEY"] = key
            cfg = load_config()
            cache = gf.Cache(HOME / "gapfinder_cache.sqlite")
            g = cfg.get("general", {})
            http = gf.Http(cache, g.get("user_agent", "GapFinder/0.1"), float(g.get("requests_per_second", 4)))
            gf.cmd_scan(args, cfg, http, cache)
            ok = True
        except Exception:
            self.log_q.put("\n" + traceback.format_exc())
        finally:
            sys.stdout, sys.stderr = old_out, old_err
            self.scan_result = (ok, out)

    def scan_done(self, ok, out):
        self.scanning = False
        self.busy.stop()
        self.busy.pack_forget()
        self.start_btn.config(state="normal", text="▶  Start scan")
        self.refresh_quota()
        if ok:
            self.refresh_files(select=out)
            self.tabs.select(0)
        else:
            messagebox.showerror("Gap Finder", "The scan stopped with an error. See the Scan log tab.")

    def pump_log(self):
        chunks = []
        while not self.log_q.empty():
            chunks.append(self.log_q.get_nowait())
        if chunks:
            self.log.config(state="normal")
            self.log.insert("end", "".join(chunks))
            self.log.see("end")
            self.log.config(state="disabled")
        if self.scan_result is not None:
            ok, out = self.scan_result
            self.scan_result = None
            self.scan_done(ok, out)
        self.after(150, self.pump_log)

    # ---------------- results

    def refresh_files(self, select=None):
        files = sorted(HOME.glob("*.csv"), key=lambda p: p.stat().st_mtime, reverse=True)
        names = [p.name for p in files]
        self.file_box.config(values=names)
        if select in names:
            self.file_var.set(select)
        elif names and self.file_var.get() not in names:
            self.file_var.set(names[0])
        if names:
            self.load_file()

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
        self.rows = rows
        self.checked_var.set(any(r["checked"] for r in rows))
        wikis = sorted({r.get("source_wiki", "") for r in rows if r.get("source_wiki")})
        self.wiki_box.config(values=["all"] + wikis)
        self.apply_filters()

    def apply_filters(self):
        text = self.search_var.get().strip().lower()
        min_s = num(self.min_var.get()) or 0
        max_l = num(self.max_var.get())
        wiki = self.wiki_var.get()
        out = []
        for r in self.rows:
            if (r["rank"] or 0) < min_s:
                continue
            yl = num(r.get("yt_long"))
            if max_l is not None and yl is not None and yl > max_l:
                continue
            if text and text not in r.get("source_title", "").lower() and text not in r.get("en_title", "").lower():
                continue
            if wiki not in ("", "all") and r.get("source_wiki") != wiki:
                continue
            if self.untold_var.get() and r.get("en_title"):
                continue
            if self.checked_var.get() and not r["checked"]:
                continue
            if self.starred_var.get() and r.get("source_title") not in self.stars:
                continue
            out.append(r)
        self.view = out
        self.sort_rows()

    def sort_by(self, key):
        self.sort_desc = not self.sort_desc if key == self.sort_key else key not in ("source_title", "en_title",
                                                                                   "source_wiki", "yt_top_title")
        self.sort_key = key
        self.sort_rows()

    def sort_rows(self):
        k = self.sort_key
        if k == "star":
            keyf = lambda r: r.get("source_title") in self.stars
        elif k in ("source_title", "en_title", "source_wiki", "yt_top_title"):
            keyf = lambda r: (r.get(k) or "").lower()
        else:
            keyf = lambda r: (num(r.get(k)) is not None, num(r.get(k)) or 0)
        self.view.sort(key=keyf, reverse=self.sort_desc)
        for key, head, _, _ in COLUMNS:
            arrow = (" ▼" if self.sort_desc else " ▲") if key == k else ""
            self.tree.heading(key, text=head + arrow)
        self.redraw()

    def redraw(self):
        self.tree.delete(*self.tree.get_children())
        for i, r in enumerate(self.view):
            starred = r.get("source_title") in self.stars
            tags = []
            if (r["rank"] or 0) >= 4 and r["checked"]:
                tags.append("good")
            if starred:
                tags.append("star")
            title = r.get("source_title", "")
            if r.get("source_wiki") != "en":
                title = f"[{r.get('source_wiki')}] {title}"
            self.tree.insert("", "end", iid=str(i), tags=tags, values=[
                "★" if starred else "☆", "" if r["rank"] is None else f"{r['rank']:.2f}", title,
                r.get("en_title", ""), r.get("source_wiki", ""), fmt_int(r.get("demand")), fmt_int(r.get("yt_long")),
                fmt_int(r.get("yt_long_views_sum")), (r.get("yt_newest_long_year") or "").split(".")[0],
                r.get("yt_top_title", "")])
        self.count_lbl.config(text=f"{len(self.view):,} of {len(self.rows):,} topics")

    def current(self):
        sel = self.tree.selection()
        return self.view[int(sel[0])] if sel else None

    def on_click(self, e):
        if self.tree.identify_region(e.x, e.y) == "cell" and self.tree.identify_column(e.x) == "#1":
            row = self.tree.identify_row(e.y)
            if row:
                self.tree.selection_set(row)
                self.toggle_star()
                return "break"

    def on_double(self, e):
        if self.tree.identify_region(e.x, e.y) == "cell" and self.tree.identify_column(e.x) != "#1":
            self.open_link("wiki_url")

    def on_menu(self, e):
        row = self.tree.identify_row(e.y)
        if row:
            self.tree.selection_set(row)
            self.menu.tk_popup(e.x_root, e.y_root)

    def open_link(self, field):
        r = self.current()
        if r and r.get(field):
            webbrowser.open(r[field])
        elif r:
            messagebox.showinfo("Gap Finder", "No link for this topic.")

    def toggle_star(self):
        r = self.current()
        if not r:
            return
        t = r.get("source_title")
        self.stars.symmetric_difference_update({t})
        self.save_stars()
        sel = self.tree.selection()
        self.redraw()
        if sel and self.tree.exists(sel[0]):
            self.tree.selection_set(sel[0])
            self.tree.see(sel[0])

    def load_stars(self) -> set[str]:
        if STARS_FILE.exists():
            return {ln for ln in STARS_FILE.read_text(encoding="utf-8").splitlines() if ln.strip()}
        return set()

    def save_stars(self):
        STARS_FILE.write_text("\n".join(sorted(self.stars)) + "\n", encoding="utf-8")

    def export(self):
        if not self.view:
            return
        path = filedialog.asksaveasfilename(initialdir=HOME, initialfile="gap_finder_view.csv",
                                            defaultextension=".csv", filetypes=[("CSV", "*.csv")])
        if not path:
            return
        fields = [k for k in self.rows[0] if k not in ("checked", "rank")]
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fields, delimiter=self.delim, extrasaction="ignore")
            w.writeheader()
            w.writerows(self.view)


if __name__ == "__main__":
    App().mainloop()
