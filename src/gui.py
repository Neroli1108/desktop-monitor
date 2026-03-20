"""
Desktop Monitor GUI — tkinter-based dashboard interface.
Dark-themed, real-time monitoring dashboard with 6 tabs:
Dashboard, Processes, Alerts, Reports, AI Analysis, Settings.
"""

import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk, messagebox
import threading
import time
import os
import signal
import subprocess
import sys
import colorsys
import math
from datetime import datetime, timedelta
from pathlib import Path

import psutil

from .config import Config
from .storage import Storage
from .collector import get_running_pid
from .analyzer import Analyzer
from .reporter import save_report
from .idle_detector import IdleDetector
from .llm_analyzer import (
    LLMAnalyzer, PROVIDERS, get_provider_names, get_models_for_provider,
    get_default_model, resolve_api_key,
)

# ─── Color Palette (matches HTML report dark theme) ─────────────────────────

COLORS = {
    "bg":       "#0f172a",
    "surface":  "#1e293b",
    "surface2": "#334155",
    "border":   "#475569",
    "text":     "#e2e8f0",
    "dim":      "#94a3b8",
    "accent":   "#3b82f6",
    "green":    "#22c55e",
    "yellow":   "#f59e0b",
    "red":      "#ef4444",
    "purple":   "#8b5cf6",
    "cyan":     "#06b6d4",
}


# ─── Custom Widgets ─────────────────────────────────────────────────────────

class GaugeWidget(tk.Canvas):
    """Semi-circular arc gauge displaying a percentage value."""

    def __init__(self, parent, label="CPU", color=COLORS["accent"], size=140, **kw):
        super().__init__(parent, width=size, height=size + 30,
                         bg=COLORS["bg"], highlightthickness=0, **kw)
        self.label = label
        self.color = color
        self.size = size
        self.value = 0.0
        self.extra_text = ""
        self._draw()

    def set_value(self, value, extra_text=""):
        self.value = max(0.0, min(100.0, value))
        self.extra_text = extra_text
        self._draw()

    def _draw(self):
        self.delete("all")
        s = self.size
        pad = 14
        cx, cy = s // 2, s // 2

        # Background arc: 270° sweep from bottom-left clockwise to bottom-right
        self.create_arc(
            pad, pad, s - pad, s - pad,
            start=225, extent=-270,
            style="arc", outline=COLORS["surface2"], width=10
        )

        # Value arc
        sweep = 270 * (self.value / 100)
        if sweep > 0.5:
            color = self.color
            if self.value > 90:
                color = COLORS["red"]
            elif self.value > 75:
                color = COLORS["yellow"]

            self.create_arc(
                pad, pad, s - pad, s - pad,
                start=225, extent=-sweep,
                style="arc", outline=color, width=10
            )

        # Center value
        self.create_text(
            cx, cy - 2, text=f"{self.value:.1f}%",
            fill=COLORS["text"], font=("Segoe UI", 18, "bold")
        )

        # Extra text (e.g. "25.6 / 128 GB")
        if self.extra_text:
            self.create_text(
                cx, cy + 20, text=self.extra_text,
                fill=COLORS["dim"], font=("Segoe UI", 8)
            )

        # Label below gauge
        self.create_text(
            cx, s + 12, text=self.label,
            fill=COLORS["dim"], font=("Segoe UI", 10)
        )


class SparklineWidget(tk.Canvas):
    """Multi-series line chart that auto-scales to container width."""

    def __init__(self, parent, height=100, **kw):
        super().__init__(parent, height=height,
                         bg=COLORS["surface"], highlightthickness=0, **kw)
        self.chart_height = height
        self.series = {}  # name -> (color, values_list)
        self.bind("<Configure>", lambda e: self._draw())

    def set_data(self, name, color, values):
        self.series[name] = (color, list(values))
        self._draw()

    def _draw(self):
        self.delete("all")
        w = self.winfo_width()
        h = self.chart_height
        if w < 20:
            return

        pad_x, pad_y = 10, 14

        if not self.series or all(len(v) < 2 for _, (_, v) in self.series.items()):
            self.create_text(w // 2, h // 2, text="Collecting data...",
                             fill=COLORS["dim"], font=("Segoe UI", 9))
            return

        # Grid lines at 25%, 50%, 75%
        for pct in (25, 50, 75):
            y = pad_y + (h - 2 * pad_y) * (1 - pct / 100)
            self.create_line(pad_x, y, w - pad_x, y,
                             fill=COLORS["surface2"], dash=(2, 4))
            self.create_text(pad_x - 2, y, text=f"{pct}", anchor="e",
                             fill=COLORS["surface2"], font=("Segoe UI", 7))

        # Draw each series
        for name, (color, values) in self.series.items():
            if len(values) < 2:
                continue
            max_val = 100  # Always percentage-based
            n = len(values)
            points = []
            for i, v in enumerate(values):
                x = pad_x + (w - 2 * pad_x) * i / (n - 1)
                y = pad_y + (h - 2 * pad_y) * (1 - min(v, max_val) / max_val)
                points.append(x)
                points.append(y)
            if len(points) >= 4:
                self.create_line(*points, fill=color, width=1.5, smooth=True)

        # Legend
        lx = pad_x + 8
        for name, (color, _) in self.series.items():
            self.create_rectangle(lx, 4, lx + 10, 10, fill=color, outline="")
            lx += 14
            self.create_text(lx, 7, text=name, anchor="w",
                             fill=COLORS["dim"], font=("Segoe UI", 7))
            lx += len(name) * 5 + 14


# ─── Main Application ───────────────────────────────────────────────────────

class PillButton(tk.Canvas):
    """Apple-style rounded button with hover and press effects."""

    STYLES = {
        "primary": {
            "bg": "#3b82f6", "fg": "#ffffff",
            "hover": "#4b93ff", "press": "#2563eb",
            "border": "", "bold": True,
        },
        "secondary": {
            "bg": "#263040", "fg": "#e2e8f0",
            "hover": "#334155", "press": "#1e293b",
            "border": "#475569", "bold": False,
        },
        "danger": {
            "bg": "#dc2626", "fg": "#ffffff",
            "hover": "#ef4444", "press": "#b91c1c",
            "border": "", "bold": True,
        },
        "ghost": {
            "bg": "", "fg": "#94a3b8",
            "hover": "#1e293b", "press": "#263040",
            "border": "#334155", "bold": False,
        },
    }

    def __init__(self, parent, text="", command=None, style="secondary",
                 font_size=10, padx=20, pady=7, radius=8, **kw):
        self._text = text
        self._command = command
        self._disabled = False
        self._hovered = False
        self._pressed = False
        self._radius = radius
        self._s = self.STYLES.get(style, self.STYLES["secondary"])

        weight = "bold" if self._s["bold"] else "normal"
        self._font = tkfont.Font(family="Segoe UI", size=font_size, weight=weight)

        tw = self._font.measure(text)
        th = self._font.metrics("linespace")
        w = tw + padx * 2
        h = th + pady * 2

        # Match parent background so rounded corners look clean
        self._parent_bg = COLORS["bg"]
        try:
            self._parent_bg = parent.cget("bg")
        except Exception:
            pass

        super().__init__(parent, width=w, height=h,
                         bg=self._parent_bg, highlightthickness=0, **kw)

        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self._redraw()

    def _redraw(self):
        self.delete("all")
        w = self.winfo_reqwidth()
        h = self.winfo_reqheight()
        s = self._s
        r = self._radius

        if self._disabled:
            bg = self._parent_bg
            fg = "#4a5568"
            border = s.get("border") or ""
        elif self._pressed and self._hovered:
            bg = s["press"]
            fg = s["fg"]
            border = s.get("border") or ""
        elif self._hovered:
            bg = s["hover"]
            fg = s["fg"]
            border = s.get("border") or ""
        else:
            bg = s.get("bg") or self._parent_bg
            fg = s["fg"]
            border = s.get("border") or ""

        # Rounded rectangle
        bw = 1 if border else 0
        self._draw_rounded_rect(1, 1, w - 1, h - 1, r,
                                fill=bg, outline=border, width=bw)
        # Text
        self.create_text(w // 2, h // 2, text=self._text,
                         fill=fg, font=self._font)

    def _draw_rounded_rect(self, x1, y1, x2, y2, r, **kw):
        """Draw a rounded rectangle using a smooth polygon."""
        points = [
            x1 + r, y1,   x2 - r, y1,     # top edge
            x2, y1,       x2, y1 + r,      # top-right corner
            x2, y2 - r,   x2, y2,          # bottom-right corner
            x2 - r, y2,   x1 + r, y2,      # bottom edge
            x1, y2,       x1, y2 - r,      # bottom-left corner
            x1, y1 + r,   x1, y1,          # top-left corner
        ]
        return self.create_polygon(points, smooth=True, **kw)

    def _on_enter(self, event):
        self._hovered = True
        if not self._disabled:
            self._redraw()
            self.configure(cursor="hand2")

    def _on_leave(self, event):
        self._hovered = False
        self._pressed = False
        if not self._disabled:
            self._redraw()
            self.configure(cursor="")

    def _on_press(self, event):
        if not self._disabled:
            self._pressed = True
            self._redraw()

    def _on_release(self, event):
        was_pressed = self._pressed
        self._pressed = False
        if not self._disabled:
            self._redraw()
            if was_pressed and self._hovered and self._command:
                self._command()

    def config(self, **kwargs):
        """Handle state and command changes like ttk.Button."""
        if "state" in kwargs:
            self._disabled = (kwargs.pop("state") == "disabled")
            self._redraw()
        if "command" in kwargs:
            self._command = kwargs.pop("command")
        if kwargs:
            super().configure(**kwargs)

    configure = config


# ─── Main Application ───────────────────────────────────────────────────────

class MonitorApp:
    """Desktop Monitor GUI application."""

    REFRESH_MS = 2000  # 2 second refresh cycle

    def __init__(self):
        # DPI awareness (Windows only)
        if sys.platform == "win32":
            try:
                import ctypes
                ctypes.windll.shcore.SetProcessDpiAwareness(1)
            except Exception:
                pass

        self.root = tk.Tk()
        self.root.title("Desktop Monitor")
        self.root.geometry("1120x740")
        self.root.configure(bg=COLORS["bg"])
        self.root.minsize(900, 600)

        self.config = Config()
        self.storage = Storage(self.config.db_path)
        self.idle_detector = IdleDetector()

        # Prime psutil CPU counter (first call always returns 0)
        psutil.cpu_percent(interval=0)
        for proc in psutil.process_iter(['pid']):
            try:
                proc.cpu_percent(interval=None)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass

        # Live data history (for sparklines)
        self._cpu_history = []
        self._ram_history = []
        self._disk_history = []
        self._max_history = 120

        # I/O rate tracking
        self._prev_disk_io = psutil.disk_io_counters()
        self._prev_net_io = psutil.net_io_counters()
        self._prev_time = time.time()

        # Refresh counter for tiered updates
        self._tick = 0

        # Report generation lock
        self._generating_report = False

        # Memory map state
        self._memmap_items = []
        self._memmap_chunk_data = {}
        self._memmap_color_cache = {}
        self._memmap_cols = 0
        self._memmap_total_chunks = 0
        self._memmap_refreshing = False
        self._memmap_last_hover_item = None
        self._memmap_tooltip = None
        self._memmap_chunk_mb = 16

        self._setup_styles()
        self._build_ui()
        self._schedule_refresh()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def run(self):
        self.root.mainloop()

    # ─── Theme & Styles ──────────────────────────────────────────────────

    def _setup_styles(self):
        style = ttk.Style()
        style.theme_use("clam")

        style.configure(".", background=COLORS["bg"], foreground=COLORS["text"],
                         borderwidth=0)
        style.configure("TFrame", background=COLORS["bg"])
        style.configure("TLabel", background=COLORS["bg"], foreground=COLORS["text"],
                         font=("Segoe UI", 10))
        style.configure("Dim.TLabel", foreground=COLORS["dim"], font=("Segoe UI", 9))
        style.configure("Header.TLabel", font=("Segoe UI", 13, "bold"))

        # Buttons
        style.configure("Accent.TButton", background=COLORS["accent"],
                         foreground="white", font=("Segoe UI", 10, "bold"),
                         padding=(16, 6))
        style.map("Accent.TButton",
                  background=[("active", "#2563eb"), ("pressed", "#1d4ed8")])

        style.configure("Danger.TButton", background=COLORS["red"],
                         foreground="white", font=("Segoe UI", 10, "bold"),
                         padding=(16, 6))
        style.map("Danger.TButton",
                  background=[("active", "#dc2626")])

        style.configure("TButton", background=COLORS["surface2"],
                         foreground=COLORS["text"], font=("Segoe UI", 10),
                         padding=(12, 6))
        style.map("TButton", background=[("active", COLORS["border"])])

        # Notebook tabs
        style.configure("TNotebook", background=COLORS["bg"], borderwidth=0)
        style.configure("TNotebook.Tab", background=COLORS["surface"],
                         foreground=COLORS["dim"], padding=(20, 8),
                         font=("Segoe UI", 10))
        style.map("TNotebook.Tab",
                  background=[("selected", COLORS["surface2"])],
                  foreground=[("selected", COLORS["text"])])

        # Treeview
        style.configure("Treeview",
                         background=COLORS["surface"],
                         foreground=COLORS["text"],
                         fieldbackground=COLORS["surface"],
                         rowheight=28,
                         font=("Segoe UI", 9))
        style.configure("Treeview.Heading",
                         background=COLORS["surface2"],
                         foreground=COLORS["dim"],
                         font=("Segoe UI", 9, "bold"))
        style.map("Treeview",
                  background=[("selected", COLORS["accent"])],
                  foreground=[("selected", "white")])

        # Entry
        style.configure("TEntry", fieldbackground=COLORS["surface"],
                         foreground=COLORS["text"], insertcolor=COLORS["text"])

        # Scrollbar
        style.configure("TScrollbar", background=COLORS["surface2"],
                         troughcolor=COLORS["surface"])

        # Combobox
        style.configure("TCombobox", fieldbackground=COLORS["surface"],
                         foreground=COLORS["text"], selectbackground=COLORS["accent"])

    # ─── Build UI ────────────────────────────────────────────────────────

    def _build_ui(self):
        self._build_status_bar()

        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.notebook.bind("<<NotebookTabChanged>>", self._on_tab_changed)

        self._build_dashboard_tab()
        self._build_processes_tab()
        self._build_memory_map_tab()
        self._build_alerts_tab()
        self._build_reports_tab()
        self._build_ai_tab()
        self._build_settings_tab()

    def _build_status_bar(self):
        bar = tk.Frame(self.root, bg=COLORS["bg"])
        bar.pack(fill="x", padx=10, pady=(10, 4))

        self._status_dot = tk.Label(bar, text="\u25cf", bg=COLORS["bg"],
                                     fg=COLORS["dim"], font=("Segoe UI", 14))
        self._status_dot.pack(side="left")
        self._status_label = tk.Label(bar, text="STOPPED", bg=COLORS["bg"],
                                       fg=COLORS["dim"], font=("Segoe UI", 11, "bold"))
        self._status_label.pack(side="left", padx=(4, 0))

        self._stop_btn = PillButton(bar, text="Stop", style="danger",
                                     command=self._stop_monitor)
        self._stop_btn.pack(side="right", padx=(6, 0))

        self._start_btn = PillButton(bar, text="Start Monitor", style="primary",
                                      command=self._start_monitor)
        self._start_btn.pack(side="right")

        self._info_label = tk.Label(bar, text="", bg=COLORS["bg"],
                                     fg=COLORS["dim"], font=("Segoe UI", 9))
        self._info_label.pack(side="right", padx=20)

    # ─── Dashboard Tab ───────────────────────────────────────────────────

    def _build_dashboard_tab(self):
        tab = tk.Frame(self.notebook, bg=COLORS["bg"])
        self.notebook.add(tab, text="  Dashboard  ")

        # Row 1: Gauges + Network card
        row1 = tk.Frame(tab, bg=COLORS["bg"])
        row1.pack(fill="x", padx=12, pady=(12, 4))

        self._cpu_gauge = GaugeWidget(row1, label="CPU", color=COLORS["accent"])
        self._cpu_gauge.pack(side="left", padx=(8, 16))

        self._ram_gauge = GaugeWidget(row1, label="RAM", color=COLORS["green"])
        self._ram_gauge.pack(side="left", padx=16)

        self._disk_gauge = GaugeWidget(row1, label="Disk", color=COLORS["yellow"])
        self._disk_gauge.pack(side="left", padx=16)

        # Network + Idle card
        card = tk.Frame(row1, bg=COLORS["surface"], padx=20, pady=14)
        card.pack(side="left", padx=20, fill="y")

        tk.Label(card, text="Network", bg=COLORS["surface"],
                 fg=COLORS["dim"], font=("Segoe UI", 9)).pack(anchor="w")
        self._net_up_label = tk.Label(card, text="\u2191 0 B/s", bg=COLORS["surface"],
                                       fg=COLORS["cyan"], font=("Segoe UI", 13, "bold"))
        self._net_up_label.pack(anchor="w", pady=(6, 0))
        self._net_down_label = tk.Label(card, text="\u2193 0 B/s", bg=COLORS["surface"],
                                         fg=COLORS["green"], font=("Segoe UI", 13, "bold"))
        self._net_down_label.pack(anchor="w", pady=(2, 0))

        sep = tk.Frame(card, bg=COLORS["surface2"], height=1)
        sep.pack(fill="x", pady=10)

        self._idle_label = tk.Label(card, text="\u25cf Active", bg=COLORS["surface"],
                                     fg=COLORS["green"], font=("Segoe UI", 10))
        self._idle_label.pack(anchor="w")

        # Row 2: Sparkline
        row2 = tk.Frame(tab, bg=COLORS["bg"])
        row2.pack(fill="x", padx=12, pady=(4, 4))

        tk.Label(row2, text="Resource History", bg=COLORS["bg"],
                 fg=COLORS["dim"], font=("Segoe UI", 9)).pack(anchor="w", padx=4)
        self._sparkline = SparklineWidget(row2, height=100)
        self._sparkline.pack(fill="x", padx=4, pady=(2, 0))

        # Row 3: Top Processes | Recent Alerts (side by side)
        row3 = tk.Frame(tab, bg=COLORS["bg"])
        row3.pack(fill="both", expand=True, padx=12, pady=(8, 4))

        # Left: Top processes
        left = tk.Frame(row3, bg=COLORS["bg"])
        left.pack(side="left", fill="both", expand=True, padx=(0, 6))

        tk.Label(left, text="Top Processes (CPU)", bg=COLORS["bg"],
                 fg=COLORS["dim"], font=("Segoe UI", 9)).pack(anchor="w")

        cols = ("name", "cpu", "ram")
        self._dash_proc_tree = ttk.Treeview(left, columns=cols, show="headings", height=8)
        self._dash_proc_tree.heading("name", text="Process",
                                      command=lambda: self._sort_dash_proc("name"))
        self._dash_proc_tree.heading("cpu", text="CPU %",
                                      command=lambda: self._sort_dash_proc("cpu"))
        self._dash_proc_tree.heading("ram", text="RAM (MB)",
                                      command=lambda: self._sort_dash_proc("ram"))
        self._dash_proc_tree.column("name", width=220)
        self._dash_proc_tree.column("cpu", width=80, anchor="e")
        self._dash_proc_tree.column("ram", width=100, anchor="e")
        self._dash_proc_tree.pack(fill="both", expand=True, pady=4)

        self._dash_sort_col = "cpu"
        self._dash_sort_reverse = True

        # Right: Recent alerts
        right = tk.Frame(row3, bg=COLORS["bg"])
        right.pack(side="right", fill="both", expand=True, padx=(6, 0))

        tk.Label(right, text="Recent Alerts", bg=COLORS["bg"],
                 fg=COLORS["dim"], font=("Segoe UI", 9)).pack(anchor="w")

        cols = ("time", "sev", "desc")
        self._dash_alert_tree = ttk.Treeview(right, columns=cols, show="headings", height=8)
        self._dash_alert_tree.heading("time", text="Time")
        self._dash_alert_tree.heading("sev", text="Level")
        self._dash_alert_tree.heading("desc", text="Description")
        self._dash_alert_tree.column("time", width=70)
        self._dash_alert_tree.column("sev", width=70)
        self._dash_alert_tree.column("desc", width=320)
        self._dash_alert_tree.pack(fill="both", expand=True, pady=4)

        for tree in (self._dash_alert_tree,):
            tree.tag_configure("critical", foreground=COLORS["red"])
            tree.tag_configure("warning", foreground=COLORS["yellow"])
            tree.tag_configure("info", foreground=COLORS["accent"])

    # ─── Processes Tab ───────────────────────────────────────────────────

    def _build_processes_tab(self):
        tab = tk.Frame(self.notebook, bg=COLORS["bg"])
        self.notebook.add(tab, text="  Processes  ")

        toolbar = tk.Frame(tab, bg=COLORS["bg"])
        toolbar.pack(fill="x", padx=12, pady=(10, 4))

        tk.Label(toolbar, text="Filter:", bg=COLORS["bg"],
                 fg=COLORS["dim"], font=("Segoe UI", 10)).pack(side="left")
        self._proc_filter_var = tk.StringVar()
        self._proc_filter_var.trace_add("write", lambda *_: self._refresh_processes())
        ttk.Entry(toolbar, textvariable=self._proc_filter_var, width=30).pack(side="left", padx=8)

        self._proc_count_label = tk.Label(toolbar, text="", bg=COLORS["bg"],
                                           fg=COLORS["dim"], font=("Segoe UI", 9))
        self._proc_count_label.pack(side="right")

        # Table
        cols = ("pid", "name", "cpu", "ram", "threads", "status")
        tree_frame = tk.Frame(tab, bg=COLORS["bg"])
        tree_frame.pack(fill="both", expand=True, padx=12, pady=4)

        self._proc_tree = ttk.Treeview(tree_frame, columns=cols, show="headings")
        headings = {
            "pid": ("PID", 70, "e"),
            "name": ("Name", 240, "w"),
            "cpu": ("CPU %", 90, "e"),
            "ram": ("RAM (MB)", 110, "e"),
            "threads": ("Threads", 80, "e"),
            "status": ("Status", 90, "w"),
        }
        for col, (text, width, anchor) in headings.items():
            self._proc_tree.heading(col, text=text,
                                     command=lambda c=col: self._sort_proc_tree(c))
            self._proc_tree.column(col, width=width, anchor=anchor)

        scrollbar = ttk.Scrollbar(tree_frame, orient="vertical",
                                   command=self._proc_tree.yview)
        self._proc_tree.configure(yscrollcommand=scrollbar.set)
        self._proc_tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        self._proc_sort_col = "cpu"
        self._proc_sort_reverse = True

    # ─── Memory Map Tab ─────────────────────────────────────────────────

    def _build_memory_map_tab(self):
        tab = tk.Frame(self.notebook, bg=COLORS["bg"])
        self.notebook.add(tab, text="  Memory Map  ")

        # ── Top summary bar ──
        top = tk.Frame(tab, bg=COLORS["surface"], padx=16, pady=10)
        top.pack(fill="x", padx=12, pady=(10, 4))

        self._memmap_summary = tk.Label(
            top, text="Scanning memory...", bg=COLORS["surface"],
            fg=COLORS["text"], font=("Segoe UI", 10), anchor="w")
        self._memmap_summary.pack(side="left")

        PillButton(top, text="Refresh", style="ghost",
                   command=self._refresh_memory_map).pack(side="right")

        self._memmap_info = tk.Label(
            top, text="", bg=COLORS["surface"],
            fg=COLORS["dim"], font=("Segoe UI", 8), anchor="e")
        self._memmap_info.pack(side="right", padx=16)

        # ── Canvas area ──
        canvas_frame = tk.Frame(tab, bg=COLORS["bg"])
        canvas_frame.pack(fill="both", expand=True, padx=12, pady=(4, 2))

        self._memmap_canvas = tk.Canvas(
            canvas_frame, bg=COLORS["bg"], highlightthickness=0)
        self._memmap_scrollbar = ttk.Scrollbar(
            canvas_frame, orient="vertical", command=self._memmap_canvas.yview)
        self._memmap_canvas.configure(yscrollcommand=self._memmap_scrollbar.set)
        self._memmap_canvas.pack(side="left", fill="both", expand=True)
        self._memmap_scrollbar.pack(side="right", fill="y")

        self._memmap_canvas.bind("<Configure>", self._on_memmap_resize)
        self._memmap_canvas.bind("<Motion>", self._on_memmap_hover)
        self._memmap_canvas.bind("<Leave>", self._on_memmap_leave)
        self._memmap_canvas.bind("<MouseWheel>",
                                  lambda e: self._memmap_canvas.yview_scroll(
                                      int(-1 * (e.delta / 120)), "units"))

        # ── Legend bar ──
        legend_outer = tk.Frame(tab, bg=COLORS["surface"], padx=12, pady=8)
        legend_outer.pack(fill="x", padx=12, pady=(2, 8))

        tk.Label(legend_outer, text="Legend:", bg=COLORS["surface"],
                 fg=COLORS["dim"], font=("Segoe UI", 9)).pack(side="left", padx=(0, 8))

        self._memmap_legend_frame = tk.Frame(legend_outer, bg=COLORS["surface"])
        self._memmap_legend_frame.pack(side="left", fill="x", expand=True)

        # Tooltip toplevel
        self._memmap_tooltip = tk.Toplevel(self.root)
        self._memmap_tooltip.overrideredirect(True)
        self._memmap_tooltip.wm_attributes("-topmost", True)
        self._memmap_tooltip.withdraw()
        self._memmap_tooltip_label = tk.Label(
            self._memmap_tooltip, bg=COLORS["surface2"], fg=COLORS["text"],
            font=("Segoe UI", 9), padx=10, pady=6, justify="left", anchor="w",
            wraplength=300)
        self._memmap_tooltip_label.pack()

    def _get_process_color(self, name: str) -> str:
        """Return a deterministic color for a process name."""
        if name in self._memmap_color_cache:
            return self._memmap_color_cache[name]
        if name == "Free":
            color = COLORS["surface2"]
        elif name == "Kernel / Other":
            color = COLORS["purple"]
        else:
            h = (hash(name) % 360) / 360.0
            r, g, b = colorsys.hls_to_rgb(h, 0.50, 0.65)
            color = f"#{int(r*255):02x}{int(g*255):02x}{int(b*255):02x}"
        self._memmap_color_cache[name] = color
        return color

    def _collect_memory_map_data(self):
        """Collect per-process RSS and build chunk allocation list."""
        mem = psutil.virtual_memory()
        total_mb = mem.total / (1024 * 1024)
        used_mb = mem.used / (1024 * 1024)
        free_mb = mem.available / (1024 * 1024)
        chunk_mb = self._memmap_chunk_mb
        total_chunks = max(1, int(math.ceil(total_mb / chunk_mb)))

        # Gather per-process RSS, grouped by name
        proc_groups = {}
        for proc in psutil.process_iter(['pid', 'name', 'memory_info']):
            try:
                info = proc.info
                name = info.get('name', '') or 'Unknown'
                pid = info.get('pid', 0)
                mi = info.get('memory_info')
                rss_mb = mi.rss / (1024 * 1024) if mi else 0
                if rss_mb < 0.1:
                    continue
                if name not in proc_groups:
                    proc_groups[name] = {'rss_mb': 0, 'pids': [], 'count': 0}
                proc_groups[name]['rss_mb'] += rss_mb
                proc_groups[name]['pids'].append(pid)
                proc_groups[name]['count'] += 1
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue

        # Sort by RSS descending
        sorted_procs = sorted(proc_groups.items(), key=lambda x: x[1]['rss_mb'], reverse=True)

        # Build chunk array
        chunks = []
        process_rss_total = 0
        for name, data in sorted_procs:
            n_chunks = max(1, int(math.ceil(data['rss_mb'] / chunk_mb)))
            color = self._get_process_color(name)
            for _ in range(n_chunks):
                if len(chunks) >= total_chunks:
                    break
                chunks.append({
                    'name': name, 'color': color,
                    'rss_mb': data['rss_mb'], 'pids': data['pids'],
                    'count': data['count'], 'n_chunks': n_chunks,
                })
            process_rss_total += data['rss_mb']

        # Kernel / other (used memory not accounted by process RSS)
        kernel_mb = max(0, used_mb - process_rss_total)
        kernel_chunks = int(math.ceil(kernel_mb / chunk_mb)) if kernel_mb > chunk_mb else 0
        kernel_color = self._get_process_color("Kernel / Other")
        for _ in range(kernel_chunks):
            if len(chunks) >= total_chunks:
                break
            chunks.append({
                'name': 'Kernel / Other', 'color': kernel_color,
                'rss_mb': kernel_mb, 'pids': [], 'count': 0,
                'n_chunks': kernel_chunks,
            })

        # Free memory
        free_color = self._get_process_color("Free")
        while len(chunks) < total_chunks:
            chunks.append({
                'name': 'Free', 'color': free_color,
                'rss_mb': free_mb, 'pids': [], 'count': 0,
                'n_chunks': total_chunks - len([c for c in chunks if c['name'] != 'Free']) - 1,
            })

        summary = {
            'total_mb': total_mb, 'used_mb': used_mb, 'free_mb': free_mb,
            'proc_count': sum(d['count'] for _, d in sorted_procs),
            'total_chunks': total_chunks,
        }

        # Top processes for legend (top 10 + kernel + free)
        legend = []
        for name, data in sorted_procs[:10]:
            legend.append((name, self._get_process_color(name),
                           f"{data['rss_mb']:.0f} MB"))
        if kernel_chunks > 0:
            legend.append(("Kernel / Other", kernel_color, f"{kernel_mb:.0f} MB"))
        legend.append(("Free", free_color, f"{free_mb:.0f} MB"))

        return chunks, summary, legend

    def _refresh_memory_map(self):
        """Refresh memory map data (runs collection in background thread)."""
        if self._memmap_refreshing:
            return
        self._memmap_refreshing = True

        def _work():
            try:
                data = self._collect_memory_map_data()
                self.root.after(0, lambda d=data: self._apply_memory_map(d))
            except Exception:
                self.root.after(0, lambda: setattr(self, '_memmap_refreshing', False))

        threading.Thread(target=_work, daemon=True).start()

    def _apply_memory_map(self, data):
        """Apply collected data to the canvas (main thread)."""
        chunks, summary, legend = data
        self._memmap_refreshing = False

        # Update summary
        total_gb = summary['total_mb'] / 1024
        used_gb = summary['used_mb'] / 1024
        free_gb = summary['free_mb'] / 1024
        pct = summary['used_mb'] / summary['total_mb'] * 100
        self._memmap_summary.config(
            text=f"RAM: {used_gb:.1f} / {total_gb:.0f} GB  ({pct:.1f}% used)  "
                 f"|  {summary['proc_count']} processes")
        self._memmap_info.config(
            text=f"Each square = {self._memmap_chunk_mb} MB  |  "
                 f"{summary['total_chunks']} chunks total")

        # Render grid
        self._render_memory_grid(chunks, summary['total_chunks'])

        # Update legend
        self._update_memmap_legend(legend)

    def _render_memory_grid(self, chunks, total_chunks):
        """Draw or update the grid of memory squares on the canvas."""
        canvas = self._memmap_canvas
        w = canvas.winfo_width()
        if w < 50:
            return

        sq = 9  # square size in pixels
        gap = 1
        stride = sq + gap
        pad = 8
        cols = max(1, (w - 2 * pad) // stride)

        needs_rebuild = (
            len(self._memmap_items) != total_chunks or
            self._memmap_cols != cols
        )

        if needs_rebuild:
            canvas.delete("all")
            self._memmap_items = []
            self._memmap_chunk_data = {}
            self._memmap_cols = cols

            rows = math.ceil(total_chunks / cols)
            canvas_height = rows * stride + 2 * pad

            for i in range(total_chunks):
                row = i // cols
                col_idx = i % cols
                x1 = pad + col_idx * stride
                y1 = pad + row * stride
                x2 = x1 + sq
                y2 = y1 + sq

                chunk = chunks[i] if i < len(chunks) else {
                    'name': 'Free', 'color': COLORS["surface2"],
                    'rss_mb': 0, 'pids': [], 'count': 0, 'n_chunks': 0}

                item = canvas.create_rectangle(
                    x1, y1, x2, y2,
                    fill=chunk['color'], outline="", width=0,
                    tags=(f"chunk_{i}",))
                self._memmap_items.append(item)
                self._memmap_chunk_data[item] = chunk

            canvas.configure(scrollregion=(0, 0, w, canvas_height))
        else:
            # Fast path: just update colors
            for i, item in enumerate(self._memmap_items):
                chunk = chunks[i] if i < len(chunks) else {
                    'name': 'Free', 'color': COLORS["surface2"],
                    'rss_mb': 0, 'pids': [], 'count': 0, 'n_chunks': 0}
                canvas.itemconfig(item, fill=chunk['color'])
                self._memmap_chunk_data[item] = chunk

    def _update_memmap_legend(self, legend):
        """Update the legend bar with process colors and names."""
        for child in self._memmap_legend_frame.winfo_children():
            child.destroy()

        for name, color, size_text in legend:
            swatch = tk.Canvas(self._memmap_legend_frame, width=12, height=12,
                               bg=COLORS["surface"], highlightthickness=0)
            swatch.create_rectangle(1, 1, 11, 11, fill=color, outline="")
            swatch.pack(side="left", padx=(4, 2))

            display = name if len(name) <= 18 else name[:16] + ".."
            tk.Label(self._memmap_legend_frame, text=f"{display} ({size_text})",
                     bg=COLORS["surface"], fg=COLORS["dim"],
                     font=("Segoe UI", 8)).pack(side="left", padx=(0, 8))

    def _on_memmap_resize(self, event):
        """Recalculate grid on canvas resize."""
        canvas = self._memmap_canvas
        w = canvas.winfo_width()
        stride = 10  # sq + gap
        pad = 8
        new_cols = max(1, (w - 2 * pad) // stride)
        if new_cols != self._memmap_cols and self._memmap_items:
            # Trigger a re-render with current data
            self._memmap_cols = 0  # Force rebuild
            self._refresh_memory_map()

    def _on_memmap_hover(self, event):
        """Show tooltip on hover over a memory chunk."""
        canvas = self._memmap_canvas
        # Convert to canvas coords (account for scroll)
        cx = canvas.canvasx(event.x)
        cy = canvas.canvasy(event.y)
        items = canvas.find_overlapping(cx, cy, cx, cy)
        if not items:
            self._memmap_tooltip.withdraw()
            self._memmap_last_hover_item = None
            return

        item = items[0]
        if item == self._memmap_last_hover_item:
            # Just reposition
            self._memmap_tooltip.geometry(
                f"+{event.x_root + 15}+{event.y_root + 10}")
            return

        self._memmap_last_hover_item = item
        chunk = self._memmap_chunk_data.get(item)
        if not chunk:
            self._memmap_tooltip.withdraw()
            return

        name = chunk['name']
        if name == "Free":
            text = f"Free Memory\n{chunk['rss_mb']:.0f} MB available"
        elif name == "Kernel / Other":
            text = f"Kernel / Other\n{chunk['rss_mb']:.0f} MB\n(OS kernel, drivers, caches)"
        else:
            n = chunk['n_chunks']
            text = f"{name}\nRSS: {chunk['rss_mb']:,.1f} MB ({n} chunks)"
            pids = chunk['pids']
            if len(pids) <= 5:
                text += f"\nPIDs: {', '.join(str(p) for p in pids)}"
            else:
                shown = ', '.join(str(p) for p in pids[:5])
                text += f"\nPIDs: {shown} (+{len(pids)-5} more)"
            if chunk['count'] > 1:
                text += f"\nInstances: {chunk['count']}"

        self._memmap_tooltip_label.config(text=text)
        self._memmap_tooltip.geometry(
            f"+{event.x_root + 15}+{event.y_root + 10}")
        self._memmap_tooltip.deiconify()

    def _on_memmap_leave(self, event):
        """Hide tooltip when mouse leaves canvas."""
        self._memmap_tooltip.withdraw()
        self._memmap_last_hover_item = None

    # ─── Alerts Tab ──────────────────────────────────────────────────────

    def _build_alerts_tab(self):
        tab = tk.Frame(self.notebook, bg=COLORS["bg"])
        self.notebook.add(tab, text="  Alerts  ")

        toolbar = tk.Frame(tab, bg=COLORS["bg"])
        toolbar.pack(fill="x", padx=12, pady=(10, 4))

        tk.Label(toolbar, text="Show last", bg=COLORS["bg"],
                 fg=COLORS["dim"], font=("Segoe UI", 10)).pack(side="left")
        self._alert_hours_var = tk.StringVar(value="4")
        ttk.Combobox(toolbar, textvariable=self._alert_hours_var,
                     values=["1", "2", "4", "8", "12", "24"], width=5,
                     state="readonly").pack(side="left", padx=4)
        tk.Label(toolbar, text="hours", bg=COLORS["bg"],
                 fg=COLORS["dim"], font=("Segoe UI", 10)).pack(side="left", padx=(0, 12))

        PillButton(toolbar, text="Refresh", command=self._refresh_alerts).pack(side="left")

        self._alert_count_label = tk.Label(toolbar, text="", bg=COLORS["bg"],
                                            fg=COLORS["dim"], font=("Segoe UI", 9))
        self._alert_count_label.pack(side="right")

        # Table
        cols = ("time", "severity", "type", "process", "description")
        tree_frame = tk.Frame(tab, bg=COLORS["bg"])
        tree_frame.pack(fill="both", expand=True, padx=12, pady=4)

        self._alert_tree = ttk.Treeview(tree_frame, columns=cols, show="headings")
        self._alert_tree.heading("time", text="Time")
        self._alert_tree.heading("severity", text="Severity")
        self._alert_tree.heading("type", text="Type")
        self._alert_tree.heading("process", text="Process")
        self._alert_tree.heading("description", text="Description")
        self._alert_tree.column("time", width=145)
        self._alert_tree.column("severity", width=80)
        self._alert_tree.column("type", width=150)
        self._alert_tree.column("process", width=160)
        self._alert_tree.column("description", width=420)

        scrollbar = ttk.Scrollbar(tree_frame, orient="vertical",
                                   command=self._alert_tree.yview)
        self._alert_tree.configure(yscrollcommand=scrollbar.set)
        self._alert_tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        self._alert_tree.tag_configure("critical", foreground=COLORS["red"])
        self._alert_tree.tag_configure("warning", foreground=COLORS["yellow"])
        self._alert_tree.tag_configure("info", foreground=COLORS["accent"])

    # ─── Reports Tab ─────────────────────────────────────────────────────

    def _build_reports_tab(self):
        tab = tk.Frame(self.notebook, bg=COLORS["bg"])
        self.notebook.add(tab, text="  Reports  ")

        # Generate section
        gen_card = tk.Frame(tab, bg=COLORS["surface"], padx=20, pady=16)
        gen_card.pack(fill="x", padx=12, pady=(10, 4))

        tk.Label(gen_card, text="Generate Report", bg=COLORS["surface"],
                 fg=COLORS["text"], font=("Segoe UI", 12, "bold")).pack(anchor="w")

        row = tk.Frame(gen_card, bg=COLORS["surface"])
        row.pack(fill="x", pady=(10, 0))

        tk.Label(row, text="Analyze last", bg=COLORS["surface"],
                 fg=COLORS["dim"], font=("Segoe UI", 10)).pack(side="left")
        self._report_hours_var = tk.StringVar(value="4")
        ttk.Combobox(row, textvariable=self._report_hours_var,
                     values=["1", "2", "4", "8", "12", "24"], width=5,
                     state="readonly").pack(side="left", padx=6)
        tk.Label(row, text="hours", bg=COLORS["surface"],
                 fg=COLORS["dim"], font=("Segoe UI", 10)).pack(side="left", padx=(0, 16))

        self._gen_report_btn = PillButton(row, text="Generate Report",
                                           style="primary",
                                           command=self._generate_report)
        self._gen_report_btn.pack(side="left", padx=(0, 8))

        PillButton(row, text="Analyze Last Idle",
                   command=self._generate_idle_report).pack(side="left")

        self._report_status = tk.Label(gen_card, text="", bg=COLORS["surface"],
                                        fg=COLORS["green"], font=("Segoe UI", 9))
        self._report_status.pack(anchor="w", pady=(8, 0))

        # Past reports list
        tk.Label(tab, text="Saved Reports", bg=COLORS["bg"],
                 fg=COLORS["dim"], font=("Segoe UI", 10)).pack(anchor="w", padx=16, pady=(12, 2))

        list_frame = tk.Frame(tab, bg=COLORS["bg"])
        list_frame.pack(fill="both", expand=True, padx=12, pady=4)

        cols = ("file", "date", "size")
        self._report_tree = ttk.Treeview(list_frame, columns=cols, show="headings", height=12)
        self._report_tree.heading("file", text="Filename")
        self._report_tree.heading("date", text="Created")
        self._report_tree.heading("size", text="Size")
        self._report_tree.column("file", width=420)
        self._report_tree.column("date", width=180)
        self._report_tree.column("size", width=100)
        self._report_tree.pack(side="left", fill="both", expand=True)
        self._report_tree.bind("<Double-1>", lambda e: self._open_report())

        scrollbar = ttk.Scrollbar(list_frame, orient="vertical",
                                   command=self._report_tree.yview)
        self._report_tree.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")

        btn_row = tk.Frame(tab, bg=COLORS["bg"])
        btn_row.pack(fill="x", padx=12, pady=(4, 8))
        PillButton(btn_row, text="Open Selected", command=self._open_report).pack(side="left")
        PillButton(btn_row, text="Refresh List", style="ghost",
                   command=self._refresh_report_list).pack(side="left", padx=8)

        self._refresh_report_list()

    # ─── AI Analysis Tab ─────────────────────────────────────────────────

    def _build_ai_tab(self):
        tab = tk.Frame(self.notebook, bg=COLORS["bg"])
        self.notebook.add(tab, text="  AI Analysis  ")

        # ── Top controls ──
        ctrl = tk.Frame(tab, bg=COLORS["surface"], padx=16, pady=12)
        ctrl.pack(fill="x", padx=12, pady=(10, 4))

        # Row 1: Provider + Model
        row1 = tk.Frame(ctrl, bg=COLORS["surface"])
        row1.pack(fill="x")

        tk.Label(row1, text="Provider:", bg=COLORS["surface"],
                 fg=COLORS["dim"], font=("Segoe UI", 10)).pack(side="left")

        self._ai_provider_var = tk.StringVar(value=self.config.get("llm_provider"))
        provider_display = {pid: name for pid, name in get_provider_names()}
        self._ai_provider_combo = ttk.Combobox(
            row1, textvariable=self._ai_provider_var,
            values=list(provider_display.keys()), width=12, state="readonly")
        self._ai_provider_combo.pack(side="left", padx=(6, 16))
        self._ai_provider_combo.bind("<<ComboboxSelected>>", self._on_ai_provider_changed)

        tk.Label(row1, text="Model:", bg=COLORS["surface"],
                 fg=COLORS["dim"], font=("Segoe UI", 10)).pack(side="left")

        self._ai_model_var = tk.StringVar()
        self._ai_model_combo = ttk.Combobox(
            row1, textvariable=self._ai_model_var, width=30)
        self._ai_model_combo.pack(side="left", padx=(6, 16))

        # Provider display name label
        self._ai_provider_label = tk.Label(row1, text="", bg=COLORS["surface"],
                                            fg=COLORS["accent"], font=("Segoe UI", 9))
        self._ai_provider_label.pack(side="right")

        # Row 2: Report selector + Analyze buttons
        row2 = tk.Frame(ctrl, bg=COLORS["surface"])
        row2.pack(fill="x", pady=(10, 0))

        tk.Label(row2, text="Report:", bg=COLORS["surface"],
                 fg=COLORS["dim"], font=("Segoe UI", 10)).pack(side="left")

        self._ai_report_var = tk.StringVar()
        self._ai_report_combo = ttk.Combobox(
            row2, textvariable=self._ai_report_var, width=50, state="readonly")
        self._ai_report_combo.pack(side="left", padx=(6, 12))

        self._ai_analyze_btn = PillButton(
            row2, text="Analyze with AI", style="primary",
            command=self._run_ai_analysis)
        self._ai_analyze_btn.pack(side="left", padx=(0, 8))

        PillButton(row2, text="Analyze Latest",
                   command=self._run_ai_analysis_latest).pack(side="left")

        PillButton(row2, text="Refresh Reports", style="ghost",
                   command=self._refresh_ai_reports).pack(side="left", padx=8)

        # ── Status bar ──
        self._ai_status = tk.Label(tab, text="Select a report and provider, then click Analyze.",
                                    bg=COLORS["bg"], fg=COLORS["dim"],
                                    font=("Segoe UI", 9), anchor="w")
        self._ai_status.pack(fill="x", padx=16, pady=(4, 2))

        # ── Output text area ──
        output_frame = tk.Frame(tab, bg=COLORS["bg"])
        output_frame.pack(fill="both", expand=True, padx=12, pady=(2, 8))

        self._ai_output = tk.Text(
            output_frame, bg=COLORS["surface"], fg=COLORS["text"],
            font=("Consolas", 10), wrap="word", padx=16, pady=12,
            insertbackground=COLORS["text"], selectbackground=COLORS["accent"],
            relief="flat", borderwidth=0, state="disabled")

        ai_scrollbar = ttk.Scrollbar(output_frame, orient="vertical",
                                      command=self._ai_output.yview)
        self._ai_output.configure(yscrollcommand=ai_scrollbar.set)
        self._ai_output.pack(side="left", fill="both", expand=True)
        ai_scrollbar.pack(side="right", fill="y")

        # Text tags for styled output
        self._ai_output.tag_configure("heading",
                                       foreground=COLORS["accent"],
                                       font=("Consolas", 11, "bold"))
        self._ai_output.tag_configure("error",
                                       foreground=COLORS["red"],
                                       font=("Consolas", 10, "bold"))

        # Initialize provider/model combos
        self._on_ai_provider_changed()
        self._refresh_ai_reports()

        # State
        self._ai_analyzing = False

    def _on_ai_provider_changed(self, event=None):
        """Update model list and label when provider changes."""
        provider = self._ai_provider_var.get()
        models = get_models_for_provider(provider)
        self._ai_model_combo["values"] = models

        # Load saved model for this provider
        key = f"llm_{provider}_model"
        saved_model = self.config.get(key) if key in self.config._config else ""
        if saved_model and saved_model in models:
            self._ai_model_var.set(saved_model)
        elif models:
            self._ai_model_var.set(models[0])
        else:
            self._ai_model_var.set("")

        # Allow free-text for custom provider
        if provider == "custom":
            self._ai_model_combo.config(state="normal")
        else:
            self._ai_model_combo.config(state="readonly")

        # Update display name
        display = PROVIDERS.get(provider, {}).get("name", provider)
        self._ai_provider_label.config(text=display)

    def _refresh_ai_reports(self):
        """Populate the report dropdown with available .txt reports."""
        reports_dir = self.config.get("reports_dir")
        try:
            files = sorted(Path(reports_dir).glob("report_*.txt"), reverse=True)
            names = [f.name for f in files]
            self._ai_report_combo["values"] = names
            if names:
                self._ai_report_var.set(names[0])
        except Exception:
            self._ai_report_combo["values"] = []

    def _get_ai_report_text(self, filename: str) -> str:
        """Read a report file and return its text content."""
        filepath = os.path.join(self.config.get("reports_dir"), filename)
        with open(filepath, "r", encoding="utf-8") as f:
            return f.read()

    def _get_ai_analyzer(self) -> LLMAnalyzer:
        """Build an LLMAnalyzer from the current GUI selections and config."""
        provider = self._ai_provider_var.get()
        model = self._ai_model_var.get()

        # Resolve API key: config first, then env
        config_key = self.config.get(f"llm_{provider}_key") if f"llm_{provider}_key" in self.config._config else ""
        api_key = resolve_api_key(provider, config_key)

        base_url = ""
        if provider == "custom":
            base_url = self.config.get("llm_custom_url") if "llm_custom_url" in self.config._config else ""

        return LLMAnalyzer(provider, api_key, model, base_url)

    def _run_ai_analysis(self):
        """Analyze the selected report."""
        filename = self._ai_report_var.get()
        if not filename:
            self._ai_status.config(text="No report selected.", fg=COLORS["red"])
            return
        try:
            report_text = self._get_ai_report_text(filename)
        except Exception as e:
            self._ai_status.config(text=f"Cannot read report: {e}", fg=COLORS["red"])
            return
        self._start_ai_analysis(report_text, filename)

    def _run_ai_analysis_latest(self):
        """Find and analyze the most recent report."""
        reports_dir = self.config.get("reports_dir")
        try:
            files = sorted(Path(reports_dir).glob("report_*.txt"), reverse=True)
            if not files:
                self._ai_status.config(text="No reports found. Generate one first.",
                                        fg=COLORS["red"])
                return
            filename = files[0].name
            report_text = self._get_ai_report_text(filename)
            self._ai_report_var.set(filename)
            self._start_ai_analysis(report_text, filename)
        except Exception as e:
            self._ai_status.config(text=f"Error: {e}", fg=COLORS["red"])

    def _start_ai_analysis(self, report_text: str, filename: str):
        """Kick off the LLM analysis in a background thread with streaming."""
        if self._ai_analyzing:
            return

        try:
            analyzer = self._get_ai_analyzer()
        except Exception as e:
            self._ai_status.config(text=f"Config error: {e}", fg=COLORS["red"])
            return

        self._ai_analyzing = True
        self._ai_analyze_btn.config(state="disabled")

        # Clear output
        self._ai_output.config(state="normal")
        self._ai_output.delete("1.0", "end")
        self._ai_output.config(state="disabled")

        provider_name = PROVIDERS.get(self._ai_provider_var.get(), {}).get("name", "LLM")
        model = self._ai_model_var.get()
        self._ai_status.config(
            text=f"Analyzing {filename} with {provider_name} ({model})...",
            fg=COLORS["yellow"])

        # Save current provider/model choice
        provider = self._ai_provider_var.get()
        self.config.set("llm_provider", provider)
        self.config.set(f"llm_{provider}_model", model)
        self.config.save()

        def _on_chunk(text):
            self.root.after(0, lambda t=text: self._ai_append_text(t))

        def _on_done():
            def _finish():
                self._ai_analyzing = False
                self._ai_analyze_btn.config(state="normal")
                self._ai_status.config(text="Analysis complete.", fg=COLORS["green"])
            self.root.after(0, _finish)

        def _on_error(msg):
            def _show_err():
                self._ai_analyzing = False
                self._ai_analyze_btn.config(state="normal")
                self._ai_status.config(text=f"Error: {msg}", fg=COLORS["red"])
                self._ai_output.config(state="normal")
                self._ai_output.insert("end", f"\n\nError: {msg}", "error")
                self._ai_output.config(state="disabled")
            self.root.after(0, _show_err)

        def _work():
            analyzer.analyze_stream(report_text, _on_chunk, _on_done, _on_error)

        threading.Thread(target=_work, daemon=True).start()

    def _ai_append_text(self, text: str):
        """Append text to the AI output widget (main thread only)."""
        self._ai_output.config(state="normal")
        self._ai_output.insert("end", text)
        self._ai_output.see("end")
        self._ai_output.config(state="disabled")

    # ─── Settings Tab ────────────────────────────────────────────────────

    def _build_settings_tab(self):
        tab = tk.Frame(self.notebook, bg=COLORS["bg"])
        self.notebook.add(tab, text="  Settings  ")

        # Scrollable canvas for all settings
        canvas = tk.Canvas(tab, bg=COLORS["bg"], highlightthickness=0)
        scrollbar = ttk.Scrollbar(tab, orient="vertical", command=canvas.yview)
        scroll_frame = tk.Frame(canvas, bg=COLORS["bg"])

        scroll_frame.bind("<Configure>",
                          lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=scroll_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)

        canvas.pack(side="left", fill="both", expand=True, padx=(12, 0), pady=8)
        scrollbar.pack(side="right", fill="y", pady=8)

        # Enable mouse wheel scrolling
        def _on_mousewheel(event):
            canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
        canvas.bind_all("<MouseWheel>", _on_mousewheel)

        # ── Monitor Settings Card ──
        card = tk.Frame(scroll_frame, bg=COLORS["surface"], padx=24, pady=20)
        card.pack(fill="x", padx=4, pady=(0, 12))

        tk.Label(card, text="Monitor Configuration", bg=COLORS["surface"],
                 fg=COLORS["text"], font=("Segoe UI", 13, "bold")).grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 16))

        settings_spec = [
            ("snapshot_interval_sec", "Snapshot Interval (sec)"),
            ("spike_interval_sec", "Spike Mode Interval (sec)"),
            ("cpu_spike_threshold", "CPU Spike Threshold (%)"),
            ("ram_spike_threshold", "RAM Spike Threshold (%)"),
            ("alert_cpu_hog_percent", "CPU Hog Alert (%)"),
            ("alert_cpu_hog_duration_sec", "CPU Hog Duration (sec)"),
            ("alert_memory_hog_mb", "Memory Hog Alert (MB)"),
            ("alert_ram_system_percent", "System RAM Alert (%)"),
            ("alert_runaway_threads", "Runaway Threads Threshold"),
            ("alert_hung_process_min", "Hung Process Timeout (min)"),
            ("retention_days", "Data Retention (days)"),
        ]

        self._setting_vars = {}
        for i, (key, label) in enumerate(settings_spec):
            row = i + 1
            tk.Label(card, text=label, bg=COLORS["surface"],
                     fg=COLORS["dim"], font=("Segoe UI", 10)).grid(
                row=row, column=0, sticky="w", pady=3, padx=(0, 20))

            var = tk.StringVar(value=str(self.config.get(key)))
            self._setting_vars[key] = var
            ttk.Entry(card, textvariable=var, width=12).grid(
                row=row, column=1, sticky="w", pady=3)

        note_row = len(settings_spec) + 1
        tk.Label(card, text="Changes to intervals/thresholds take effect after restarting the monitor.",
                 bg=COLORS["surface"], fg=COLORS["border"],
                 font=("Segoe UI", 8)).grid(
            row=note_row, column=0, columnspan=2, sticky="w", pady=(8, 0))

        # ── LLM API Keys Card ──
        llm_card = tk.Frame(scroll_frame, bg=COLORS["surface"], padx=24, pady=20)
        llm_card.pack(fill="x", padx=4, pady=(0, 12))

        tk.Label(llm_card, text="AI Analysis — API Keys", bg=COLORS["surface"],
                 fg=COLORS["text"], font=("Segoe UI", 13, "bold")).grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 12))

        tk.Label(llm_card, text="Keys are stored locally in config.json. "
                 "You can also set environment variables (OPENAI_API_KEY, ANTHROPIC_API_KEY, GEMINI_API_KEY).",
                 bg=COLORS["surface"], fg=COLORS["border"], font=("Segoe UI", 8),
                 wraplength=500, justify="left").grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(0, 12))

        llm_settings = [
            ("llm_openai_key", "OpenAI API Key"),
            ("llm_openai_model", "OpenAI Model"),
            ("llm_anthropic_key", "Anthropic API Key"),
            ("llm_anthropic_model", "Anthropic Model"),
            ("llm_gemini_key", "Gemini API Key"),
            ("llm_gemini_model", "Gemini Model"),
            ("llm_custom_key", "Custom API Key"),
            ("llm_custom_model", "Custom Model"),
            ("llm_custom_url", "Custom Base URL"),
        ]

        for i, (key, label) in enumerate(llm_settings):
            row = i + 2
            tk.Label(llm_card, text=label, bg=COLORS["surface"],
                     fg=COLORS["dim"], font=("Segoe UI", 10)).grid(
                row=row, column=0, sticky="w", pady=3, padx=(0, 20))

            val = self.config.get(key) if key in self.config._config else ""
            var = tk.StringVar(value=str(val))
            self._setting_vars[key] = var

            entry = ttk.Entry(llm_card, textvariable=var, width=40)
            # Mask API key fields
            if "key" in key and "model" not in key and "url" not in key:
                entry.config(show="\u2022")
            entry.grid(row=row, column=1, sticky="w", pady=3)

        # ── Save button (saves both sections) ──
        btn_frame = tk.Frame(scroll_frame, bg=COLORS["bg"])
        btn_frame.pack(fill="x", padx=4, pady=(4, 12))

        PillButton(btn_frame, text="Save All Settings", style="primary",
                   command=self._save_settings).pack(side="left")

        self._settings_status = tk.Label(btn_frame, text="", bg=COLORS["bg"],
                                          fg=COLORS["green"], font=("Segoe UI", 9))
        self._settings_status.pack(side="left", padx=16)

    # ─── Refresh Loop ────────────────────────────────────────────────────

    def _schedule_refresh(self):
        try:
            self._refresh_tick()
        except Exception:
            pass
        self.root.after(self.REFRESH_MS, self._schedule_refresh)

    def _refresh_tick(self):
        self._tick += 1
        active_tab = self.notebook.index(self.notebook.select())

        # Always update: monitor status
        self._update_monitor_status()

        if active_tab == 0:  # Dashboard
            self._update_gauges()
            self._update_dashboard_processes()
            if self._tick % 5 == 0:  # Every ~10s
                self._update_dashboard_alerts()
        elif active_tab == 1:  # Processes
            self._refresh_processes()
        elif active_tab == 2:  # Memory Map
            if self._tick % 5 == 0:  # Every ~10s
                self._refresh_memory_map()

    def _on_tab_changed(self, event):
        idx = self.notebook.index(self.notebook.select())
        if idx == 1:
            self._refresh_processes()
        elif idx == 2:
            self._refresh_memory_map()
        elif idx == 3:
            self._refresh_alerts()

    # ─── Update Methods ──────────────────────────────────────────────────

    def _update_monitor_status(self):
        pid = get_running_pid()
        if pid:
            self._status_dot.config(fg=COLORS["green"])
            self._status_label.config(text=f"RUNNING  (PID {pid})", fg=COLORS["green"])
            self._start_btn.config(state="disabled")
            self._stop_btn.config(state="normal")
        else:
            self._status_dot.config(fg=COLORS["dim"])
            self._status_label.config(text="STOPPED", fg=COLORS["dim"])
            self._start_btn.config(state="normal")
            self._stop_btn.config(state="disabled")

        # Snapshot count
        try:
            with self.storage.connection() as conn:
                count = conn.execute("SELECT COUNT(*) FROM system_snapshots").fetchone()[0]
            self._info_label.config(text=f"{count} snapshots collected")
        except Exception:
            pass

    def _update_gauges(self):
        now = time.time()
        elapsed = now - self._prev_time if self._prev_time else 1.0
        self._prev_time = now

        # CPU
        cpu = psutil.cpu_percent(interval=0)
        self._cpu_gauge.set_value(cpu)

        # RAM
        mem = psutil.virtual_memory()
        ram_used_gb = mem.used / (1024 ** 3)
        ram_total_gb = mem.total / (1024 ** 3)
        self._ram_gauge.set_value(mem.percent, f"{ram_used_gb:.1f} / {ram_total_gb:.0f} GB")

        # Disk throughput estimate
        disk_io = psutil.disk_io_counters()
        disk_pct = 0.0
        if self._prev_disk_io and elapsed > 0:
            dr = (disk_io.read_bytes - self._prev_disk_io.read_bytes) / elapsed
            dw = (disk_io.write_bytes - self._prev_disk_io.write_bytes) / elapsed
            # Rough busy estimate against typical SSD bandwidth (~500 MB/s)
            disk_pct = min(100.0, (dr + dw) / (500 * 1024 * 1024) * 100)
        self._prev_disk_io = disk_io

        # Try to get actual disk_busy_percent from latest DB snapshot
        try:
            with self.storage.connection() as conn:
                row = conn.execute(
                    "SELECT disk_busy_percent FROM system_snapshots ORDER BY id DESC LIMIT 1"
                ).fetchone()
                if row and row[0] is not None and row[0] > 0:
                    disk_pct = row[0]
        except Exception:
            pass

        self._disk_gauge.set_value(disk_pct)

        # Network
        net_io = psutil.net_io_counters()
        net_up = 0.0
        net_down = 0.0
        if self._prev_net_io and elapsed > 0:
            net_up = (net_io.bytes_sent - self._prev_net_io.bytes_sent) / elapsed
            net_down = (net_io.bytes_recv - self._prev_net_io.bytes_recv) / elapsed
        self._prev_net_io = net_io

        self._net_up_label.config(text=f"\u2191 {self._fmt_rate(net_up)}")
        self._net_down_label.config(text=f"\u2193 {self._fmt_rate(net_down)}")

        # Idle
        try:
            idle_sec = self.idle_detector.get_idle_duration_sec()
            if idle_sec > 120:
                mins = int(idle_sec // 60)
                self._idle_label.config(text=f"\u25cf Idle ({mins}m)", fg=COLORS["yellow"])
            else:
                self._idle_label.config(text="\u25cf Active", fg=COLORS["green"])
        except Exception:
            pass

        # Sparkline history
        self._cpu_history.append(cpu)
        self._ram_history.append(mem.percent)
        self._disk_history.append(disk_pct)
        for hist in (self._cpu_history, self._ram_history, self._disk_history):
            while len(hist) > self._max_history:
                hist.pop(0)

        self._sparkline.set_data("CPU", COLORS["accent"], self._cpu_history)
        self._sparkline.set_data("RAM", COLORS["green"], self._ram_history)
        self._sparkline.set_data("Disk", COLORS["yellow"], self._disk_history)

    def _update_dashboard_processes(self):
        """Top processes mini-table on dashboard."""
        try:
            num_cores = psutil.cpu_count(logical=True) or 1
            procs = []
            for proc in psutil.process_iter(['pid', 'name', 'cpu_percent', 'memory_info']):
                try:
                    info = proc.info
                    name = info.get('name', '')
                    pid = info.get('pid', 0)
                    # Skip System Idle Process (reports aggregate idle across all cores)
                    if pid == 0 or name.lower() == 'system idle process':
                        continue
                    cpu_raw = info.get('cpu_percent', 0) or 0
                    # Normalize: psutil reports per-core %, divide by cores for total %
                    cpu = cpu_raw / num_cores
                    mem = info.get('memory_info')
                    ram = mem.rss / (1024 * 1024) if mem else 0
                    if name and (cpu > 0.1 or ram > 50):
                        procs.append({'name': name, 'cpu': cpu, 'ram': ram})
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue

            col = self._dash_sort_col
            if col in ('cpu', 'ram'):
                procs.sort(key=lambda x: x[col], reverse=self._dash_sort_reverse)
            else:
                procs.sort(key=lambda x: x.get('name', '').lower(),
                           reverse=self._dash_sort_reverse)

            self._dash_proc_tree.delete(*self._dash_proc_tree.get_children())
            for p in procs[:12]:
                self._dash_proc_tree.insert("", "end", values=(
                    p['name'], f"{p['cpu']:.1f}", f"{p['ram']:.0f}"
                ))
        except Exception:
            pass

    def _sort_dash_proc(self, col):
        """Sort the dashboard process mini-table by the clicked column."""
        if col == self._dash_sort_col:
            self._dash_sort_reverse = not self._dash_sort_reverse
        else:
            self._dash_sort_col = col
            self._dash_sort_reverse = col in ('cpu', 'ram')
        self._update_dashboard_processes()

    def _update_dashboard_alerts(self):
        """Recent alerts mini-table on dashboard."""
        try:
            from_ts = (datetime.now() - timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S")
            to_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            alerts = self.storage.get_alerts(from_ts, to_ts)

            self._dash_alert_tree.delete(*self._dash_alert_tree.get_children())

            # Show most recent, deduplicated
            seen = set()
            shown = 0
            for a in reversed(alerts):
                key = f"{a['alert_type']}|{a.get('process_name', '')}"
                if key in seen:
                    continue
                seen.add(key)
                sev = a["severity"]
                tag = sev if sev in ("critical", "warning", "info") else ""
                ts = a["timestamp"][11:19] if len(a["timestamp"]) > 11 else a["timestamp"]
                self._dash_alert_tree.insert("", "end", values=(
                    ts, sev.upper(), a["description"][:80]
                ), tags=(tag,))
                shown += 1
                if shown >= 12:
                    break
        except Exception:
            pass

    def _refresh_processes(self):
        """Full process table for Processes tab."""
        try:
            num_cores = psutil.cpu_count(logical=True) or 1
            filter_text = self._proc_filter_var.get().lower()
            procs = []
            for proc in psutil.process_iter([
                'pid', 'name', 'cpu_percent', 'memory_info', 'num_threads', 'status'
            ]):
                try:
                    info = proc.info
                    name = info.get('name', '')
                    pid = info.get('pid', 0)
                    # Skip System Idle Process (reports aggregate idle across all cores)
                    if pid == 0 or name.lower() == 'system idle process':
                        continue
                    if filter_text and filter_text not in name.lower():
                        continue
                    cpu_raw = info.get('cpu_percent', 0) or 0
                    # Normalize: psutil reports per-core %, divide by cores for total %
                    cpu = cpu_raw / num_cores
                    mem = info.get('memory_info')
                    ram = mem.rss / (1024 * 1024) if mem else 0
                    threads = info.get('num_threads', 0) or 0
                    status = info.get('status', '')
                    procs.append({
                        'pid': pid,
                        'name': name,
                        'cpu': cpu,
                        'ram': ram,
                        'threads': threads,
                        'status': status,
                    })
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue

            # Sort
            col = self._proc_sort_col
            if col in ('cpu', 'ram', 'threads', 'pid'):
                procs.sort(key=lambda x: x.get(col, 0), reverse=self._proc_sort_reverse)
            else:
                procs.sort(key=lambda x: str(x.get(col, '')).lower(),
                           reverse=self._proc_sort_reverse)

            self._proc_tree.delete(*self._proc_tree.get_children())
            for p in procs:
                self._proc_tree.insert("", "end", values=(
                    p['pid'], p['name'], f"{p['cpu']:.1f}",
                    f"{p['ram']:.0f}", p['threads'], p['status']
                ))

            self._proc_count_label.config(text=f"{len(procs)} processes")
        except Exception:
            pass

    def _sort_proc_tree(self, col):
        if col == self._proc_sort_col:
            self._proc_sort_reverse = not self._proc_sort_reverse
        else:
            self._proc_sort_col = col
            self._proc_sort_reverse = col in ('cpu', 'ram', 'threads')
        self._refresh_processes()

    def _refresh_alerts(self):
        """Full alert table for Alerts tab."""
        try:
            hours = float(self._alert_hours_var.get())
        except ValueError:
            hours = 4
        try:
            from_ts = (datetime.now() - timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")
            to_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            alerts = self.storage.get_alerts(from_ts, to_ts)

            self._alert_tree.delete(*self._alert_tree.get_children())
            for a in reversed(alerts):
                sev = a["severity"]
                tag = sev if sev in ("critical", "warning", "info") else ""
                self._alert_tree.insert("", "end", values=(
                    a["timestamp"], sev.upper(), a["alert_type"],
                    a.get("process_name", ""), a["description"]
                ), tags=(tag,))

            self._alert_count_label.config(text=f"{len(alerts)} alerts")
        except Exception as e:
            self._alert_count_label.config(text=f"Error: {e}")

    def _refresh_report_list(self):
        """Scan reports directory and populate list."""
        try:
            reports_dir = self.config.get("reports_dir")
            self._report_tree.delete(*self._report_tree.get_children())

            if not os.path.exists(reports_dir):
                return

            files = sorted(Path(reports_dir).glob("report_*.*"), reverse=True)
            for f in files:
                stat = f.stat()
                sz = stat.st_size
                if sz > 1024 * 1024:
                    size_str = f"{sz / (1024 * 1024):.1f} MB"
                elif sz > 1024:
                    size_str = f"{sz / 1024:.1f} KB"
                else:
                    size_str = f"{sz} B"
                created = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
                self._report_tree.insert("", "end", values=(f.name, created, size_str))
        except Exception:
            pass

    # ─── Actions ─────────────────────────────────────────────────────────

    def _start_monitor(self):
        if get_running_pid():
            return
        script = str(Path(__file__).parent.parent / "monitor.py")
        try:
            popen_kwargs = dict(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if sys.platform == "win32":
                popen_kwargs["creationflags"] = (
                    subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS)
            else:
                popen_kwargs["start_new_session"] = True
            subprocess.Popen([sys.executable, script, "start"], **popen_kwargs)
            self._status_label.config(text="STARTING...", fg=COLORS["yellow"])
        except Exception as e:
            messagebox.showerror("Error", f"Failed to start monitor:\n{e}")

    def _stop_monitor(self):
        pid = get_running_pid()
        if not pid:
            return
        try:
            os.kill(pid, signal.SIGTERM)
            self._status_label.config(text="STOPPING...", fg=COLORS["yellow"])
        except OSError as e:
            messagebox.showerror("Error", f"Failed to stop monitor:\n{e}")

    def _generate_report(self):
        if self._generating_report:
            return
        self._generating_report = True
        self._gen_report_btn.config(state="disabled")
        self._report_status.config(text="Generating report...", fg=COLORS["yellow"])
        self.root.update_idletasks()

        def _work():
            try:
                hours = float(self._report_hours_var.get())
                analyzer = Analyzer(self.config, self.storage)
                result = analyzer.analyze_last_hours(hours)
                saved = save_report(result, self.config.get("reports_dir"), fmt="both")

                def _done():
                    self._generating_report = False
                    self._gen_report_btn.config(state="normal")
                    names = ", ".join(os.path.basename(s) for s in saved)
                    self._report_status.config(text=f"Saved: {names}", fg=COLORS["green"])
                    self._refresh_report_list()
                    # Auto-open HTML report
                    html = [s for s in saved if s.endswith('.html')]
                    if html:
                        try:
                            self._open_file(html[0])
                        except Exception:
                            pass

                self.root.after(0, _done)
            except Exception as e:
                self.root.after(0, lambda: self._on_report_error(str(e)))

        threading.Thread(target=_work, daemon=True).start()

    def _generate_idle_report(self):
        if self._generating_report:
            return
        self._generating_report = True
        self._report_status.config(text="Analyzing last idle period...", fg=COLORS["yellow"])
        self.root.update_idletasks()

        def _work():
            try:
                analyzer = Analyzer(self.config, self.storage)
                result = analyzer.analyze_last_idle()
                saved = save_report(result, self.config.get("reports_dir"), fmt="both")

                def _done():
                    self._generating_report = False
                    names = ", ".join(os.path.basename(s) for s in saved)
                    self._report_status.config(text=f"Saved: {names}", fg=COLORS["green"])
                    self._refresh_report_list()
                    html = [s for s in saved if s.endswith('.html')]
                    if html:
                        try:
                            self._open_file(html[0])
                        except Exception:
                            pass

                self.root.after(0, _done)
            except Exception as e:
                self.root.after(0, lambda: self._on_report_error(str(e)))

        threading.Thread(target=_work, daemon=True).start()

    def _on_report_error(self, msg):
        self._generating_report = False
        self._gen_report_btn.config(state="normal")
        self._report_status.config(text=f"Error: {msg}", fg=COLORS["red"])

    def _open_report(self):
        sel = self._report_tree.selection()
        if not sel:
            return
        filename = self._report_tree.item(sel[0])["values"][0]
        filepath = os.path.join(self.config.get("reports_dir"), filename)
        if os.path.exists(filepath):
            try:
                self._open_file(filepath)
            except Exception as e:
                messagebox.showerror("Error", f"Cannot open file:\n{e}")

    def _save_settings(self):
        try:
            for key, var in self._setting_vars.items():
                val = var.get()
                current = self.config._config.get(key)
                if current is None or isinstance(current, str):
                    self.config.set(key, val)
                elif isinstance(current, float):
                    self.config.set(key, float(val))
                elif isinstance(current, int):
                    self.config.set(key, int(val))
                else:
                    self.config.set(key, val)

            self.config.save()
            self._settings_status.config(text="Settings saved!", fg=COLORS["green"])
        except Exception as e:
            self._settings_status.config(text=f"Error: {e}", fg=COLORS["red"])

    # ─── Helpers ─────────────────────────────────────────────────────────

    @staticmethod
    def _open_file(filepath):
        """Open a file with the OS default application (cross-platform)."""
        if sys.platform == "win32":
            os.startfile(filepath)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", filepath])
        else:
            subprocess.Popen(["xdg-open", filepath])

    @staticmethod
    def _fmt_rate(bytes_per_sec):
        if bytes_per_sec >= 1024 * 1024:
            return f"{bytes_per_sec / (1024 * 1024):.1f} MB/s"
        elif bytes_per_sec >= 1024:
            return f"{bytes_per_sec / 1024:.1f} KB/s"
        else:
            return f"{bytes_per_sec:.0f} B/s"

    def _on_close(self):
        self.root.destroy()


def main():
    app = MonitorApp()
    app.run()


if __name__ == "__main__":
    main()
