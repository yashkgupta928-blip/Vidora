#!/usr/bin/env python3
"""Vidora: a simple window for downloading video and audio with yt-dlp.

Worker threads run yt-dlp and put messages on a queue. Only the main thread touches widgets: a
timer empties the queue ten times a second and updates just the rows that changed.
"""

from __future__ import annotations

import os
import re
import signal
import sys
import time
from typing import Optional

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except ImportError:  # pragma: no cover
    sys.stderr.write("Vidora needs Tkinter. On Debian, Ubuntu, Mint or Zorin install it with:\n  sudo apt install python3-tk\n")
    raise SystemExit(1)

import vidora_core as core
import vidora_tray
from vidora_core import (
    AUDIO_QUALITIES, CANCELLED, CONTAINERS, FAILED, FINISHED, MODES, PLAYLIST_MODES, QUEUED, RUNNING, THEMES,
    VIDEO_CODECS, VIDEO_QUALITIES, Config, DownloadManager, Job, Options, Selection,
)  # fmt: skip
from vidora_theme import apply_theme, setup_fonts, style_popdown, style_text

HERE = os.path.dirname(os.path.abspath(__file__))
TICK_MS = 100
SAVE_DELAY_MS = 400
STATUS_SECONDS = 7.0
USAGE = """Vidora: download video and audio with yt-dlp.

Usage: python3 vidora.py [LINK ...]
       python3 vidora.py --version | --help

With one or more links, Vidora opens and starts downloading them with your saved defaults.

Settings are kept in {cfg}
"""


def short_path(path: str) -> str:
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if home != "~" and path.startswith(home) else path


# ---------------------------------------------------------------------------------------
# A vertical scroll area
# ---------------------------------------------------------------------------------------


class ScrollFrame(ttk.Frame):
    """Put widgets in `.inner`. The scroll bar hides itself when everything fits."""

    def __init__(self, parent, bg: str):
        super().__init__(parent)
        self.canvas = tk.Canvas(self, highlightthickness=0, bd=0, bg=bg)
        self.bar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.inner = tk.Frame(self.canvas, bg=bg)
        self._window = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.configure(yscrollcommand=self._on_scroll)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self._window, width=e.width))
        self._bar_shown = False

    def _on_scroll(self, lo, hi):
        self.bar.set(lo, hi)
        needed = float(lo) > 0.0 or float(hi) < 1.0
        if needed and not self._bar_shown:
            self.bar.pack(side="right", fill="y")
            self._bar_shown = True
        elif not needed and self._bar_shown:
            self.bar.pack_forget()
            self._bar_shown = False

    def set_bg(self, bg: str) -> None:
        self.canvas.configure(bg=bg)
        self.inner.configure(bg=bg)

    def scroll(self, units: int) -> None:
        lo, hi = self.canvas.yview()
        if lo > 0.0 or hi < 1.0:
            self.canvas.yview_scroll(units, "units")


# ---------------------------------------------------------------------------------------
# One row of the download list
# ---------------------------------------------------------------------------------------

STATE_COLOUR = {QUEUED: "muted", RUNNING: "accent", FINISHED: "ok", FAILED: "error", CANCELLED: "warn"}
STATE_BAR = {QUEUED: "Idle", RUNNING: "Run", FINISHED: "Ok", FAILED: "Err", CANCELLED: "Idle"}


class JobRow:
    def __init__(self, app: "VidoraApp", parent: tk.Misc, job: Job):
        self.app, self.job_id = app, job.id
        self.cache: dict = {}
        self.selected = False
        self.hovered = False
        pal = app.palette
        self.frame = tk.Frame(parent, bg=pal["row"], highlightthickness=1, highlightbackground=pal["border"], padx=12, pady=9)
        f = self.frame
        f.columnconfigure(1, weight=1)
        self.icon = ttk.Label(f, text="●", width=2, anchor="center")
        self.title = ttk.Label(f, anchor="w", font=app.fonts["bold"])
        self.state = ttk.Label(f, anchor="e", width=-13)
        self.bar = ttk.Progressbar(f, mode="determinate", maximum=100, style="Idle.Horizontal.TProgressbar")
        self.stats = ttk.Label(f, anchor="w", font=app.fonts["small"])
        self.buttons = tk.Frame(f, bg=pal["row"])
        self.stop = ttk.Button(self.buttons, text="Stop", style="Small.TButton", width=6, command=lambda: app.cancel_job(self.job_id))
        self.retry = ttk.Button(self.buttons, text="Retry", style="Small.TButton", width=6, command=lambda: app.retry_job(self.job_id))
        self.remove = ttk.Button(self.buttons, text="Remove", style="Small.TButton", width=8, command=lambda: app.remove_job(self.job_id))
        self.icon.grid(row=0, column=0, rowspan=3, padx=(0, 8))
        self.title.grid(row=0, column=1, sticky="ew")
        self.state.grid(row=0, column=2, sticky="e", padx=(12, 0))
        self.bar.grid(row=1, column=1, columnspan=2, sticky="ew", pady=(6, 0))
        self.stats.grid(row=2, column=1, columnspan=2, sticky="ew", pady=(4, 0))
        self.buttons.grid(row=0, column=3, rowspan=3, padx=(14, 0))
        for b in (self.stop, self.retry, self.remove):
            b.pack(side="left", padx=(4, 0))
        for w in (self.frame, self.icon, self.title, self.state, self.stats):
            w.bind("<Button-1>", lambda e: app.select_job(self.job_id))
            w.bind("<Double-Button-1>", lambda e: app.open_output(self.job_id))
            w.bind("<Enter>", self._enter)
            w.bind("<Leave>", self._leave)
        self.restyle()
        self.update(job)

    # ----- look ------------------------------------------------------------------------

    def _bg(self) -> str:
        pal = self.app.palette
        return pal["row_sel"] if self.selected else pal["row_hover"] if self.hovered else pal["row"]

    def restyle(self) -> None:
        pal, bg = self.app.palette, self._bg()
        self.frame.configure(bg=bg, highlightbackground=pal["accent"] if self.selected else pal["border"])
        self.buttons.configure(bg=bg)
        for lab in (self.icon, self.title, self.state, self.stats):
            lab.configure(background=bg)
        self.title.configure(foreground=pal["text"])
        for key in ("icon", "state", "stats"):  # colours that depend on the state are set again below
            self.cache.pop(key, None)
        job = self.app.mgr.get(self.job_id)
        if job:
            self.update(job)

    def destroy(self) -> None:
        self.bar.stop()  # an indeterminate bar keeps a Tcl timer running until it is stopped
        self.frame.destroy()

    def set_selected(self, value: bool) -> None:
        if value != self.selected:
            self.selected = value
            self.restyle()

    def _enter(self, _e) -> None:
        if not self.hovered:
            self.hovered = True
            self.restyle()

    def _leave(self, _e) -> None:
        x, y = self.frame.winfo_pointerxy()
        under = self.frame.winfo_containing(x, y)
        inside = under is not None and str(under).startswith(str(self.frame))
        if not inside and self.hovered:
            self.hovered = False
            self.restyle()

    # ----- content ---------------------------------------------------------------------

    def _set(self, widget, key: str, **options) -> None:
        sig = tuple(sorted(options.items()))
        if self.cache.get(key) != sig:
            self.cache[key] = sig
            widget.configure(**options)

    def update(self, job: Job) -> None:
        pal = self.app.palette
        colour = pal[STATE_COLOUR[job.state]]
        self._set(self.icon, "icon", foreground=colour)
        self._set(self.title, "title", text=core.truncate(job.display_title(), 110))
        self._set(self.state, "state", text=job.status_label(), foreground=colour)
        pct = job.percent()
        if job.state == RUNNING and pct is None:
            if self.cache.get("mode") != "indeterminate":
                self.cache["mode"] = "indeterminate"
                self.bar.configure(mode="indeterminate")
                self.bar.start(18)
        else:
            if self.cache.get("mode") != "determinate":
                self.cache["mode"] = "determinate"
                self.bar.stop()
                self.bar.configure(mode="determinate")
            value = 0.0 if pct is None else pct
            if self.cache.get("value") != round(value, 1):
                self.cache["value"] = round(value, 1)
                self.bar.configure(value=value)
        self._set(self.bar, "bar", style=f"{STATE_BAR[job.state]}.Horizontal.TProgressbar")
        self._set(self.stats, "stats", text=self._stats_text(job),
                  foreground=pal["error"] if job.state == FAILED else pal["muted"])
        active = job.is_active()
        self._set(self.stop, "stop", state="normal" if active else "disabled")
        self._set(self.retry, "retry", state="disabled" if active else "normal")

    @staticmethod
    def _stats_text(job: Job) -> str:
        if job.state == QUEUED:
            return "Waiting for a free slot"
        if job.state == FAILED:
            return core.truncate(job.error or "Failed", 160)
        if job.state == CANCELLED:
            return "Cancelled"
        if job.state == FINISHED:
            secs = job.elapsed_secs()
            return "Done" if secs is None else f"Done in {core.human_eta(secs)}"
        parts = []
        pct = job.percent()
        if pct is not None:
            parts.append(f"{pct:.1f}%")
        if job.speed:
            parts.append(f"{core.human_bytes(job.speed)}/s")
        if job.eta is not None:
            parts.append(f"ETA {core.human_eta(job.eta)}")
        return "  ·  ".join(parts) if parts else "Starting…"


# ---------------------------------------------------------------------------------------
# The window
# ---------------------------------------------------------------------------------------


class VidoraApp:
    def __init__(self, root: tk.Tk, config: Optional[Config] = None, persist: bool = True):
        self.root = root
        self.persist = persist
        warning = None
        if config is None:
            config, warning = Config.load()
        self.cfg = config
        self.mgr = DownloadManager()
        self.fonts = setup_fonts(root)
        self.palette = apply_theme(root, self.cfg.theme, self.fonts)
        self.rows: dict[int, JobRow] = {}
        self.selected_id: Optional[int] = None
        self._rows_dirty = False
        self._summary_dirty = True
        self._save_after: Optional[str] = None
        self._tools_after: Optional[str] = None
        self._preview_after: Optional[str] = None
        self._tick_after: Optional[str] = None
        self._status_until = 0.0
        self._stop_requested = False
        self._closing = False
        self._details_sig = None
        self._log_shown: tuple = (None, 0)
        self._combos: list[ttk.Combobox] = []
        self._texts: list[tk.Text] = []
        self.resolved_ytdlp = self.resolved_ffmpeg = self.resolved_deno = None
        self._tray: Optional[vidora_tray.Tray] = None

        self._setup_window()
        self._make_vars()
        self._build()
        self.refresh_tools()
        self.update_preview()
        self._restyle_widgets()
        first = warning or self.tool_warning()
        if first:
            self.set_status(first, "warn")
        else:
            self.set_status("Ready. Paste a link and press Enter.", "info", ttl=0)
        self._bind_keys()
        self._tick_after = self.root.after(TICK_MS, self._tick)

    # ----- window ----------------------------------------------------------------------

    def _setup_window(self) -> None:
        r = self.root
        r.title("Vidora")
        match = re.fullmatch(r"(\d{3,4})x(\d{3,4})", self.cfg.geometry or "")
        r.geometry(f"{match.group(1)}x{match.group(2)}" if match else "1020x720")
        r.minsize(820, 600)
        icon = os.path.join(HERE, "vidora.png")
        if os.path.exists(icon):
            try:
                self._icon = tk.PhotoImage(file=icon)
                r.iconphoto(True, self._icon)
            except tk.TclError:
                pass
        r.protocol("WM_DELETE_WINDOW", self._on_window_close)

    def _make_vars(self) -> None:
        c = self.cfg
        self.v_url = tk.StringVar()
        self.v_mode = tk.StringVar(value=c.mode)
        self.v_vq = tk.StringVar(value=c.video_quality)
        self.v_vc = tk.StringVar(value=c.video_codec)
        self.v_aq = tk.StringVar(value=c.audio_quality)
        self.v_container = tk.StringVar(value=c.container)
        self.v_playlist = tk.StringVar(value=c.playlist)
        self.v_outdir = tk.StringVar(value=c.output_dir)
        self.v_status = tk.StringVar()
        self.v_summary = tk.StringVar(value="No downloads yet")
        for var in (self.v_url, self.v_mode, self.v_vq, self.v_vc, self.v_aq, self.v_container, self.v_playlist):
            var.trace_add("write", lambda *_: self._request_preview())
        self.v_mode.trace_add("write", lambda *_: self._sync_mode())

    def _build(self) -> None:
        outer = ttk.Frame(self.root)
        outer.pack(fill="both", expand=True)
        # The status bar is packed first, so it keeps its space when the window is small.
        bar = ttk.Frame(outer)
        bar.pack(side="bottom", fill="x", padx=14, pady=(6, 8))
        self.status_label = ttk.Label(bar, textvariable=self.v_status, style="Status.TLabel", anchor="w")
        self.status_label.pack(side="left", fill="x", expand=True)
        self.chips: dict[str, ttk.Label] = {}
        for key in ("Deno", "ffmpeg", "yt-dlp"):
            chip = ttk.Label(bar, style="Status.TLabel", cursor="hand2")
            chip.pack(side="right", padx=(12, 0))
            chip.bind("<Button-1>", lambda e: self.notebook.select(self.tab_help))
            self.chips[key] = chip

        self.notebook = ttk.Notebook(outer)
        self.notebook.pack(fill="both", expand=True, padx=14, pady=(14, 0))
        self.tab_download = ttk.Frame(self.notebook, style="Card.TFrame")
        self.tab_queue = ttk.Frame(self.notebook, style="Card.TFrame")
        self.tab_settings = ttk.Frame(self.notebook, style="Card.TFrame")
        self.tab_help = ttk.Frame(self.notebook, style="Card.TFrame")
        for tab, text in ((self.tab_download, "Download"), (self.tab_queue, "Downloads"), (self.tab_settings, "Settings"), (self.tab_help, "Help")):
            self.notebook.add(tab, text=text)
        self._build_download(self.tab_download)
        self._build_queue(self.tab_queue)
        self._build_settings(self.tab_settings)
        self._build_help(self.tab_help)
        self.notebook.bind("<<NotebookTabChanged>>", self._on_tab_changed)

    # ----- helpers to build widgets ----------------------------------------------------

    def _combo(self, parent, label: str, var: tk.StringVar, values, row: int, col: int, padx=(0, 14)) -> ttk.Combobox:
        cell = ttk.Frame(parent, style="Card.TFrame")
        cell.grid(row=row, column=col, sticky="ew", padx=padx, pady=(0, 10))
        cell.columnconfigure(0, weight=1)
        ttk.Label(cell, text=label, style="Muted.TLabel").grid(row=0, column=0, sticky="w", pady=(0, 3))
        combo = ttk.Combobox(cell, textvariable=var, values=list(values), state="readonly", width=18)
        combo.grid(row=1, column=0, sticky="ew")
        combo.bind("<<ComboboxSelected>>", lambda e: combo.selection_clear())
        self._combos.append(combo)
        return combo

    def _text(self, parent, height: int, mono: bool = False, **kw) -> tk.Text:
        t = tk.Text(parent, height=height, wrap="word", state="disabled", padx=10, pady=8, cursor="arrow", **kw)
        style_text(t, self.palette, self.fonts["mono"] if mono else self.fonts["base"])
        self._texts.append(t)
        return t

    @staticmethod
    def _set_text(widget: tk.Text, content: str) -> None:
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", content)
        widget.configure(state="disabled")

    def _entry_menu(self, entry: ttk.Entry) -> None:
        menu = tk.Menu(entry, tearoff=0)
        for label, event in (("Cut", "<<Cut>>"), ("Copy", "<<Copy>>"), ("Paste", "<<Paste>>")):
            menu.add_command(label=label, command=lambda ev=event: entry.event_generate(ev))
        menu.add_separator()
        menu.add_command(label="Select all", command=lambda: (entry.focus_set(), entry.selection_range(0, "end")))
        entry.bind("<Button-3>", lambda e: (entry.focus_set(), menu.tk_popup(e.x_root, e.y_root)))

    # ----- Download tab ----------------------------------------------------------------

    def _build_download(self, tab: ttk.Frame) -> None:
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(6, weight=1)
        ttk.Label(tab, text="Link", style="Heading.TLabel").grid(row=0, column=0, sticky="w", padx=26, pady=(22, 5))
        row = ttk.Frame(tab, style="Card.TFrame")
        row.grid(row=1, column=0, sticky="ew", padx=26)
        row.columnconfigure(0, weight=1)
        self.url_entry = ttk.Entry(row, textvariable=self.v_url)
        self.url_entry.grid(row=0, column=0, sticky="ew", ipady=3)
        self.url_entry.bind("<Return>", lambda e: self.start_download())
        self.url_entry.bind("<Control-Return>", lambda e: (self.start_download(), "break")[1])
        self._entry_menu(self.url_entry)
        ttk.Button(row, text="Paste", command=self.paste_link).grid(row=0, column=1, padx=(8, 0))
        ttk.Button(row, text="Clear", command=self.clear_link).grid(row=0, column=2, padx=(6, 0))
        ttk.Label(tab, text="Paste one link, or several separated by spaces. Playlists and many other sites work too.", style="Muted.TLabel").grid(
            row=2, column=0, sticky="w", padx=26, pady=(5, 0))

        group = ttk.LabelFrame(tab, text="Quality", padding=(16, 14, 2, 4))
        group.grid(row=3, column=0, sticky="ew", padx=26, pady=(18, 0))
        for c in range(3):
            group.columnconfigure(c, weight=1, uniform="opt")
        self._combo(group, "Mode", self.v_mode, MODES, 0, 0)
        self.cb_vq = self._combo(group, "Video quality", self.v_vq, VIDEO_QUALITIES, 0, 1)
        self.cb_vc = self._combo(group, "Video codec", self.v_vc, VIDEO_CODECS, 0, 2)
        self._combo(group, "Audio quality", self.v_aq, AUDIO_QUALITIES, 1, 0)
        self.cb_container = self._combo(group, "Container", self.v_container, CONTAINERS, 1, 1)
        self._combo(group, "Playlists", self.v_playlist, PLAYLIST_MODES, 1, 2)
        self.v_playlist.trace_add("write", lambda *_: self._set_cfg("playlist", self.v_playlist.get()))

        save = ttk.Frame(tab, style="Card.TFrame")
        save.grid(row=4, column=0, sticky="ew", padx=26, pady=(16, 0))
        save.columnconfigure(1, weight=1)
        ttk.Label(save, text="Save to", style="Muted.TLabel").grid(row=0, column=0, sticky="w")
        self.outdir_label = ttk.Label(save, style="Card.TLabel", anchor="w")
        self.outdir_label.grid(row=0, column=1, sticky="ew", padx=10)
        ttk.Button(save, text="Change…", command=self.choose_output_dir).grid(row=0, column=2)
        ttk.Button(save, text="Open folder", command=self.open_output_dir).grid(row=0, column=3, padx=(6, 0))
        self._update_outdir_label()

        go = ttk.Frame(tab, style="Card.TFrame")
        go.grid(row=5, column=0, sticky="ew", padx=26, pady=(18, 0))
        self.start_button = ttk.Button(go, text="Start download", style="Accent.TButton", command=self.start_download)
        self.start_button.pack(side="left")
        ttk.Label(go, text="Pressing Enter in the link box does the same.", style="Muted.TLabel").pack(side="left", padx=14)

        prev = ttk.LabelFrame(tab, text="Command Vidora will run", padding=(10, 10, 10, 8))
        prev.grid(row=6, column=0, sticky="nsew", padx=26, pady=(18, 22))
        prev.columnconfigure(0, weight=1)
        prev.rowconfigure(0, weight=1)
        self.preview = self._text(prev, 4, mono=True)
        self.preview.grid(row=0, column=0, sticky="nsew")
        self.warn_label = ttk.Label(prev, style="Card.TLabel", wraplength=860, justify="left")
        self.warn_label.grid(row=1, column=0, sticky="ew", pady=(8, 0))

    def _sync_mode(self) -> None:
        state = "disabled" if self.v_mode.get() == MODES[1] else "readonly"
        for cb in (self.cb_vq, self.cb_vc, self.cb_container):
            cb.configure(state=state)

    def current_selection(self) -> Selection:
        return Selection(self.v_mode.get(), self.v_vq.get(), self.v_vc.get(), self.v_aq.get(), self.v_container.get())

    def current_options(self) -> Options:
        return Options.from_config(self.current_selection(), self.cfg)

    def _request_preview(self) -> None:
        if self._preview_after is None:
            self._preview_after = self.root.after(40, self.update_preview)

    def update_preview(self) -> None:
        self._preview_after = None
        opts = self.current_options()
        url = (core.split_urls(self.v_url.get()) or ["<URL>"])[0]
        self._set_text(self.preview, core.command_preview(self.cfg.ytdlp_path, opts, url))
        warnings = core.compat_warnings(opts)
        self.warn_label.configure(text="\n".join(warnings), foreground=self.palette["warn"])
        self._sync_mode()

    def paste_link(self) -> None:
        try:
            text = self.root.clipboard_get()
        except tk.TclError:
            text = ""
        urls = core.split_urls(text)
        if urls and all("://" in u or ":" in u for u in urls):
            self.v_url.set(" ".join(urls) if len(urls) > 1 else urls[0])
            self.url_entry.focus_set()
            self.url_entry.icursor("end")
        else:
            self.set_status("The clipboard does not hold a link.", "warn")

    def clear_link(self) -> None:
        self.v_url.set("")
        self.url_entry.focus_set()

    def choose_output_dir(self) -> None:
        folder = filedialog.askdirectory(initialdir=os.path.expanduser(self.cfg.output_dir) if os.path.isdir(os.path.expanduser(self.cfg.output_dir)) else None, title="Save downloads to")
        if folder:
            self.v_outdir.set(folder)

    def _update_outdir_label(self) -> None:
        self.outdir_label.configure(text=short_path(self.cfg.output_dir))

    def open_output_dir(self) -> None:
        folder = os.path.expanduser(self.cfg.output_dir)
        if not os.path.isdir(folder):
            self.set_status("That folder does not exist yet. It is created with the first download.", "warn")
        elif not core.open_path(folder):
            self.set_status("Could not open the folder (no desktop opener found).", "warn")

    def start_download(self) -> None:
        urls = core.split_urls(self.v_url.get())
        if not urls:
            self.set_status("Paste a link first.", "error")
            self.url_entry.focus_set()
            return
        if not self.resolved_ytdlp:
            self.refresh_tools()
            if not self.resolved_ytdlp:
                self.set_status("yt-dlp was not found. Set its path in Settings.", "error")
                return
        opts = self.current_options()
        last = None
        for url in urls:
            last = self.mgr.enqueue(url, opts)
        self.v_url.set("")
        self._rows_dirty = self._summary_dirty = True
        self._schedule_jobs()
        self._sync_rows()
        if last:
            self.select_job(last.id)
        n = len(urls)
        self.set_status(f"Queued {n} download{'s' if n != 1 else ''}.", "ok")
        if self.cfg.jump_to_queue:
            self.notebook.select(self.tab_queue)

    # ----- Downloads tab ---------------------------------------------------------------

    def _build_queue(self, tab: ttk.Frame) -> None:
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(1, weight=1)
        top = ttk.Frame(tab, style="Card.TFrame")
        top.grid(row=0, column=0, sticky="ew", padx=20, pady=(16, 8))
        top.columnconfigure(0, weight=1)
        ttk.Label(top, textvariable=self.v_summary, style="Heading.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Button(top, text="Open folder", command=self.open_output_dir).grid(row=0, column=1, padx=(0, 6))
        self.clear_button = ttk.Button(top, text="Clear finished", command=self.clear_finished)
        self.clear_button.grid(row=0, column=2)

        panes = ttk.PanedWindow(tab, orient="vertical")
        panes.grid(row=1, column=0, sticky="nsew", padx=20, pady=(0, 16))
        self.list = ScrollFrame(panes, self.palette["surface"])
        self.list.inner.columnconfigure(0, weight=1)
        panes.add(self.list, weight=3)
        self.empty_label = ttk.Label(self.list.inner, text="Nothing here yet.\nPaste a link on the Download tab and press Start.", style="Muted.TLabel", justify="center")
        self.empty_label.configure(background=self.palette["surface"])

        details = ttk.Frame(panes, style="Card.TFrame")
        panes.add(details, weight=2)
        details.columnconfigure(0, weight=2, uniform="d")
        details.columnconfigure(1, weight=3, uniform="d")
        details.rowconfigure(1, weight=1)
        ttk.Label(details, text="Details", style="Heading.TLabel").grid(row=0, column=0, sticky="w", pady=(10, 4))
        ttk.Label(details, text="Log", style="Heading.TLabel").grid(row=0, column=1, sticky="w", padx=(10, 0), pady=(10, 4))
        self.info = self._text(details, 6)
        self.info.grid(row=1, column=0, sticky="nsew")
        self.info.tag_configure("k", font=self.fonts["small"], foreground=self.palette["muted"])
        self.info.tag_configure("v", spacing3=6)
        logbox = ttk.Frame(details, style="Card.TFrame")
        logbox.grid(row=1, column=1, sticky="nsew", padx=(10, 0))
        logbox.columnconfigure(0, weight=1)
        logbox.rowconfigure(0, weight=1)
        self.log = self._text(logbox, 6, mono=True)
        self.log.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(logbox, orient="vertical", command=self.log.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.log.configure(yscrollcommand=scroll.set)
        actions = ttk.Frame(details, style="Card.TFrame")
        actions.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(8, 10))
        self.btn_open_file = ttk.Button(actions, text="Open file", style="Small.TButton", command=lambda: self.open_output(self.selected_id))
        self.btn_open_dir = ttk.Button(actions, text="Show in folder", style="Small.TButton", command=lambda: self.open_output(self.selected_id, folder=True))
        self.btn_copy_link = ttk.Button(actions, text="Copy link", style="Small.TButton", command=lambda: self.copy_selected("url"))
        self.btn_copy_cmd = ttk.Button(actions, text="Copy command", style="Small.TButton", command=lambda: self.copy_selected("command"))
        for b in (self.btn_open_file, self.btn_open_dir, self.btn_copy_link, self.btn_copy_cmd):
            b.pack(side="left", padx=(0, 6))
        self._refresh_details(force=True)

    def _sync_rows(self) -> None:
        """Make the list of row widgets match the list of jobs."""
        self._rows_dirty = False
        wanted = {j.id for j in self.mgr.jobs}
        for job_id in [i for i in self.rows if i not in wanted]:
            self.rows.pop(job_id).destroy()
        for index, job in enumerate(self.mgr.jobs):
            row = self.rows.get(job.id)
            if row is None:
                row = self.rows[job.id] = JobRow(self, self.list.inner, job)
            row.frame.grid(row=index, column=0, sticky="ew", padx=(0, 4), pady=(0, 8))
            row.set_selected(job.id == self.selected_id)
        if self.mgr.jobs:
            self.empty_label.grid_forget()
        else:
            self.empty_label.grid(row=0, column=0, pady=60)
        if self.selected_id not in wanted:
            self.selected_id = self.mgr.jobs[-1].id if self.mgr.jobs else None
            for job_id, row in self.rows.items():
                row.set_selected(job_id == self.selected_id)
            self._refresh_details(force=True)

    def select_job(self, job_id: Optional[int]) -> None:
        if job_id is None or job_id == self.selected_id and self.rows.get(job_id) and self.rows[job_id].selected:
            return
        self.selected_id = job_id
        for i, row in self.rows.items():
            row.set_selected(i == job_id)
        self._refresh_details(force=True)

    def cancel_job(self, job_id: int) -> None:
        if self.mgr.cancel(job_id):
            self._touch(job_id)

    def retry_job(self, job_id: int) -> None:
        if self.mgr.retry(job_id):
            self._touch(job_id)
            self._schedule_jobs()

    def remove_job(self, job_id: int) -> None:
        if self.mgr.remove(job_id):
            self._rows_dirty = self._summary_dirty = True
            self._sync_rows()

    def clear_finished(self) -> None:
        n = self.mgr.clear_finished()
        self._rows_dirty = self._summary_dirty = True
        self._sync_rows()
        self.set_status(f"Cleared {n} finished download{'s' if n != 1 else ''}." if n else "No finished downloads to clear.", "info")

    def _touch(self, job_id: int) -> None:
        job, row = self.mgr.get(job_id), self.rows.get(job_id)
        if job and row:
            row.update(job)
        self._summary_dirty = True
        if job_id == self.selected_id:
            self._refresh_details(force=True)

    def open_output(self, job_id: Optional[int], folder: bool = False) -> None:
        job = self.mgr.get(job_id) if job_id is not None else None
        if job is None:
            return
        target = job.output if job.output and os.path.exists(job.output) else None
        if target is None:
            self.set_status("The file is not there yet." if job.state != FINISHED else "Could not find the finished file on disk.", "warn")
            return
        core.open_path(os.path.dirname(target) if folder else target)

    def copy_selected(self, what: str) -> None:
        job = self.mgr.get(self.selected_id) if self.selected_id is not None else None
        if job is None:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(job.url if what == "url" else job.command or core.command_preview(self.cfg.ytdlp_path, job.opts, job.url))
        self.set_status("Copied." , "ok")

    def _details_pairs(self, job: Job) -> list[tuple[str, str]]:
        state = job.status_label()
        if job.run > 1:
            state += f" (run {job.run})"
        pct = job.percent()
        progress = "unknown" if pct is None else f"{pct:.1f}%"
        if job.downloaded > 0:
            progress += f"   {core.human_bytes(job.downloaded)}" + (f" of {core.human_bytes(job.total)}" if job.total else "")
        if job.speed:
            progress += f"   {core.human_bytes(job.speed)}/s"
        if job.eta is not None:
            progress += f"   ETA {core.human_eta(job.eta)}"
        output = job.output or "(not reported yet)"
        if job.outputs > 1:
            output += f"   (last of {job.outputs} files)"
        pairs = [("Link", job.url), ("Title", job.title or "(not known yet)"), ("State", state)]
        if job.item:
            pairs.append(("Playlist", f"item {job.item[0]} of {job.item[1]}"))
        pairs += [("Options", job.opts.summary()), ("Progress", progress), ("File", output)]
        secs = job.elapsed_secs()
        if secs is not None:
            pairs.append(("Time", core.human_eta(secs)))
        if job.error:
            pairs.append(("Error", job.error))
        return pairs

    def _refresh_details(self, force: bool = False) -> None:
        job = self.mgr.get(self.selected_id) if self.selected_id is not None else None
        sig = (job.id, job.version) if job else None
        if force or sig != self._details_sig:
            self._details_sig = sig
            self.info.configure(state="normal")
            self.info.delete("1.0", "end")
            if job is None:
                self.info.insert("end", "Select a download to see its details.", "k")
            else:
                for key, value in self._details_pairs(job):
                    self.info.insert("end", key + "\n", "k")
                    self.info.insert("end", value + "\n", "v")
            self.info.configure(state="disabled")
            has_file = bool(job and job.output and os.path.exists(job.output))
            self.btn_open_file.configure(state="normal" if has_file else "disabled")
            self.btn_open_dir.configure(state="normal" if has_file else "disabled")
            for b in (self.btn_copy_link, self.btn_copy_cmd):
                b.configure(state="normal" if job else "disabled")
        # Log: append only what is new.
        if job is None:
            if self._log_shown != (None, 0):
                self._set_text(self.log, "")
                self._log_shown = (None, 0)
            return
        shown_id, shown = self._log_shown
        if shown_id != job.id or job.log_total < shown:
            self._set_text(self.log, "\n".join(job.log))
            self.log.see("end")
            self._log_shown = (job.id, job.log_total)
        elif job.log_total > shown:
            new = list(job.log)[-min(job.log_total - shown, len(job.log)):]
            at_end = self.log.yview()[1] >= 0.999
            self.log.configure(state="normal")
            self.log.insert("end", ("\n" if shown else "") + "\n".join(new))
            self.log.configure(state="disabled")
            if at_end:
                self.log.see("end")
            self._log_shown = (job.id, job.log_total)

    def _update_summary(self) -> None:
        self._summary_dirty = False
        jobs = self.mgr.jobs
        count = lambda s: sum(1 for j in jobs if j.state == s)  # noqa: E731
        if not jobs:
            self.v_summary.set("No downloads yet")
        else:
            bits = [f"{count(s)} {word}" for s, word in ((RUNNING, "running"), (QUEUED, "waiting"), (FAILED, "failed"), (FINISHED, "done")) if count(s)]
            speed = sum(j.speed or 0 for j in jobs if j.state == RUNNING)
            text = f"{len(jobs)} download{'s' if len(jobs) != 1 else ''}: " + ", ".join(bits)
            if speed:
                text += f"   ·   {core.human_bytes(speed)}/s"
            self.v_summary.set(text)
        active = self.mgr.active_count()
        self.notebook.tab(self.tab_queue, text=f"Downloads ({active})" if active else "Downloads")
        self.root.title(f"Vidora, {active} active" if active else "Vidora")

    # ----- Settings tab ----------------------------------------------------------------

    def _build_settings(self, tab: ttk.Frame) -> None:
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(0, weight=1)
        self.settings_scroll = ScrollFrame(tab, self.palette["surface"])
        self.settings_scroll.grid(row=0, column=0, sticky="nsew", padx=(10, 6), pady=10)
        body = self.settings_scroll.inner
        body.columnconfigure(0, weight=1)
        c = self.cfg

        def section(title: str) -> ttk.Frame:
            box = ttk.LabelFrame(body, text=title, padding=(16, 12, 16, 8))
            box.grid(sticky="ew", padx=16, pady=(12, 0))
            box.columnconfigure(1, weight=1)
            return box

        def label(box, text, row):
            ttk.Label(box, text=text, style="Card.TLabel").grid(row=row, column=0, sticky="w", padx=(0, 16), pady=5)

        def bind(var, attr, after=None, cast=None):
            def changed(*_):
                try:
                    value = var.get()
                    value = cast(value) if cast else value
                except (tk.TclError, ValueError):
                    return
                self._set_cfg(attr, value)
                if after:
                    after()
            var.trace_add("write", changed)

        # Saving
        box = section("Saving")
        label(box, "Folder", 0)
        entry = ttk.Entry(box, textvariable=self.v_outdir)
        entry.grid(row=0, column=1, sticky="ew", pady=5)
        ttk.Button(box, text="Browse…", command=self.choose_output_dir).grid(row=0, column=2, padx=(8, 0))
        bind(self.v_outdir, "output_dir", self._update_outdir_label_and_preview)
        label(box, "Downloads at once", 1)
        self.v_conc = tk.IntVar(value=c.max_concurrent)
        ttk.Spinbox(box, from_=1, to=core.MAX_CONCURRENT_LIMIT, width=5, textvariable=self.v_conc, command=lambda: None).grid(row=1, column=1, sticky="w", pady=5)
        bind(self.v_conc, "max_concurrent", cast=lambda v: max(1, min(core.MAX_CONCURRENT_LIMIT, int(v))))
        self.v_jump = tk.BooleanVar(value=c.jump_to_queue)
        ttk.Checkbutton(box, text="Switch to the Downloads tab after pressing Start", variable=self.v_jump).grid(row=2, column=0, columnspan=3, sticky="w", pady=2)
        bind(self.v_jump, "jump_to_queue")
        self.v_notify = tk.BooleanVar(value=c.notify)
        ttk.Checkbutton(box, text="Show a desktop notification when a download finishes (if Vidora is in the background)", variable=self.v_notify).grid(row=3, column=0, columnspan=3, sticky="w", pady=2)
        bind(self.v_notify, "notify")
        self.v_tray = tk.BooleanVar(value=c.close_to_tray)
        ttk.Checkbutton(box, text="The close button minimizes Vidora to the system tray (Ctrl+M does it any time)", variable=self.v_tray).grid(row=4, column=0, columnspan=3, sticky="w", pady=2)
        bind(self.v_tray, "close_to_tray")
        if not vidora_tray.Tray.available():
            ttk.Label(box, text="The tray needs pystray and Pillow, which are not installed. See the Help tab.", style="Muted.TLabel").grid(row=5, column=0, columnspan=3, sticky="w", padx=(24, 0))

        # Defaults
        box = section("Defaults for new downloads")
        defaults = [
            ("Mode", "mode", MODES, self.v_mode), ("Video quality", "video_quality", VIDEO_QUALITIES, self.v_vq),
            ("Video codec", "video_codec", VIDEO_CODECS, self.v_vc), ("Audio quality", "audio_quality", AUDIO_QUALITIES, self.v_aq),
            ("Container", "container", CONTAINERS, self.v_container),
        ]  # fmt: skip
        self.default_vars: dict[str, tk.StringVar] = {}
        for i, (text, attr, values, target) in enumerate(defaults):
            label(box, text, i)
            var = tk.StringVar(value=getattr(c, attr))
            self.default_vars[attr] = var
            combo = ttk.Combobox(box, textvariable=var, values=list(values), state="readonly", width=22)
            combo.grid(row=i, column=1, sticky="w", pady=5)
            self._combos.append(combo)
            bind(var, attr, after=(lambda t=target, v=var: t.set(v.get())))

        # Extras
        box = section("Extras")
        for i, (text, attr) in enumerate((("Embed the thumbnail in the file", "embed_thumbnail"), ("Embed title, uploader and date (metadata)", "embed_metadata"), ("Save English subtitles next to the video", "write_subs"))):
            var = tk.BooleanVar(value=getattr(c, attr))
            setattr(self, f"v_{attr}", var)
            ttk.Checkbutton(box, text=text, variable=var).grid(row=i, column=0, columnspan=3, sticky="w", pady=2)
            bind(var, attr, after=self._request_preview)

        # Tools
        box = section("Tools")
        self.v_cookies = tk.StringVar(value=c.cookies_from_browser)
        self.v_extra = tk.StringVar(value=c.extra_args)
        self.v_ytdlp = tk.StringVar(value=c.ytdlp_path)
        self.v_ffmpeg = tk.StringVar(value=c.ffmpeg_path)
        rows = [("Cookies from browser", self.v_cookies, "cookies_from_browser", "for example firefox or chrome (helps with age-restricted videos)", None),
                ("Extra yt-dlp options", self.v_extra, "extra_args", "added at the end, so they win. For example --limit-rate 2M", None),
                ("yt-dlp", self.v_ytdlp, "ytdlp_path", "a name on PATH or a full path", "file"),
                ("ffmpeg", self.v_ffmpeg, "ffmpeg_path", "a name on PATH, or a path to ffmpeg or its folder", "file")]  # fmt: skip
        for i, (text, var, attr, hint, browse) in enumerate(rows):
            label(box, text, i * 2)
            ttk.Entry(box, textvariable=var).grid(row=i * 2, column=1, sticky="ew", pady=(5, 0))
            if browse:
                ttk.Button(box, text="Browse…", command=lambda v=var: self._browse_file(v)).grid(row=i * 2, column=2, padx=(8, 0))
            ttk.Label(box, text=hint, style="Muted.TLabel").grid(row=i * 2 + 1, column=1, sticky="w", pady=(0, 3))
            bind(var, attr, after=(self._tools_changed if attr in ("ytdlp_path", "ffmpeg_path") else self._request_preview))
        self.v_deno = tk.BooleanVar(value=c.warn_missing_deno)
        ttk.Checkbutton(box, text="Warn me at startup if Deno is missing", variable=self.v_deno).grid(row=8, column=0, columnspan=3, sticky="w", pady=(8, 2))
        bind(self.v_deno, "warn_missing_deno")

        # Look
        box = section("Look")
        label(box, "Theme", 0)
        self.v_theme = tk.StringVar(value=c.theme)
        theme = ttk.Combobox(box, textvariable=self.v_theme, values=list(THEMES), state="readonly", width=12)
        theme.grid(row=0, column=1, sticky="w", pady=5)
        self._combos.append(theme)
        bind(self.v_theme, "theme", after=self._theme_changed)
        ttk.Label(body, text=f"Settings are saved as you change them, in {core.Config.path()}", style="Muted.TLabel", wraplength=860).grid(sticky="w", padx=18, pady=(14, 18))

    def _browse_file(self, var: tk.StringVar) -> None:
        path = filedialog.askopenfilename(title="Choose a program")
        if path:
            var.set(path)

    def _update_outdir_label_and_preview(self) -> None:
        self._update_outdir_label()
        self._request_preview()

    def _set_cfg(self, attr: str, value) -> None:
        if getattr(self.cfg, attr) != value:
            setattr(self.cfg, attr, value)
            self.schedule_save()

    def _tools_changed(self) -> None:
        if self._tools_after:
            self.root.after_cancel(self._tools_after)
        self._tools_after = self.root.after(600, self._refresh_tools_later)

    def _refresh_tools_later(self) -> None:
        self._tools_after = None
        self.refresh_tools()
        self.update_preview()

    def _theme_changed(self) -> None:
        self.palette = apply_theme(self.root, self.cfg.theme, self.fonts)
        self._restyle_widgets()
        self.update_preview()

    def _restyle_widgets(self) -> None:
        pal = self.palette
        for t in self._texts:
            style_text(t, pal)
        self.info.tag_configure("k", foreground=pal["muted"])
        self.list.set_bg(pal["surface"])
        self.settings_scroll.set_bg(pal["surface"])
        self.empty_label.configure(background=pal["surface"])
        for cb in self._combos:
            style_popdown(cb, pal)
        for row in self.rows.values():
            row.restyle()
        self._refresh_chips()

    # ----- Help tab --------------------------------------------------------------------

    def _build_help(self, tab: ttk.Frame) -> None:
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(0, weight=1)
        self.help_text = self._text(tab, 10)
        self.help_text.grid(row=0, column=0, sticky="nsew", padx=(16, 0), pady=16)
        scroll = ttk.Scrollbar(tab, orient="vertical", command=self.help_text.yview)
        scroll.grid(row=0, column=1, sticky="ns", pady=16, padx=(0, 10))
        self.help_text.configure(yscrollcommand=scroll.set, padx=16, pady=12, cursor="arrow")
        self._fill_help()

    def _fill_help(self) -> None:
        t, pal = self.help_text, self.palette
        t.configure(state="normal")
        t.delete("1.0", "end")
        t.tag_configure("h", font=self.fonts["title"], spacing1=14, spacing3=6, foreground=pal["text"])
        t.tag_configure("key", font=self.fonts["bold"], lmargin1=8, lmargin2=190, tabs=("190",), spacing3=3)
        t.tag_configure("val", lmargin1=8, lmargin2=190, tabs=("190",), spacing3=3)
        t.tag_configure("plain", lmargin1=8, lmargin2=8, spacing3=4)

        def heading(text):
            t.insert("end", text + "\n", "h")

        def item(key, text):
            t.insert("end", key, "key")
            t.insert("end", "\t" + text + "\n", "val")

        def plain(text):
            t.insert("end", text + "\n", "plain")

        heading("Getting started")
        plain("1. Paste a link on the Download tab.")
        plain("2. Pick the quality, or leave the defaults (MKV, 1080p, H.264, AAC 192 kbps).")
        plain("3. Press Start download (or Enter in the link box), then watch it on the Downloads tab.")

        heading("Keys and mouse")
        item("Enter", "In the link box: start the download.")
        item("Ctrl+1 to Ctrl+4", "Download, Downloads, Settings, Help.")
        item("Ctrl+Enter", "Start the download from anywhere on the Download tab.")
        item("F1, F2, F3", "Help, Downloads, Settings.")
        item("Ctrl+L or Ctrl+N", "Jump to the link box.")
        item("Ctrl+M", "Minimize to the system tray (needs pystray and Pillow).")
        item("Esc", "Take the focus out of the box you are typing in.")
        item("Delete", "On the Downloads tab: remove the selected download.")
        item("Ctrl+Q", "Quit.")
        item("Click a row", "Select it. Double-click a finished row to open the file.")
        item("Right-click link box", "Cut, copy, paste.")

        heading("Reading the list")
        item("Downloading 1/2", "Video and audio come as two streams, so the bar fills twice. 1/2 is the video, 2/2 the audio.")
        item("[3/10]", "Position in a playlist. The bar restarts for each item.")
        item("Merging, Moving files", "Work yt-dlp does with ffmpeg after the download itself.")
        item("Notices", "When a download finishes or fails, the bar at the bottom says so on every tab.")

        heading("How your picks become yt-dlp options")
        item("Video + audio", "-f <selector> --merge-output-format <container>")
        item("Audio only", "-x --audio-format <aac, opus, mp3 or best> --audio-quality <rate>")
        item("Video quality", "[height<=N] in the selector. Best adds no limit.")
        item("Video codec", "H.264 avc1, H.265 hev1/hvc1, VP9 vp09, AV1 av01. Any adds no filter.")
        item("Audio quality", "Audio only: sets the output codec and bitrate. Video mode: prefers a matching audio stream (mp4a, opus or mp3), then falls back to any audio.")
        item("Container", "MKV, MP4 or WebM. Ignored in audio-only mode. WebM cannot hold a thumbnail, so that option is left out for WebM.")
        item("Folder", "-P <folder> -o '%(title)s [%(id)s].%(ext)s'")
        item("Extras", "--embed-thumbnail, --embed-metadata, --write-subs --sub-langs en.*,en")
        item("Playlists", "--no-playlist or --yes-playlist")
        item("Cookies", "--cookies-from-browser <value>")
        item("Always added", "--newline --no-quiet --progress --progress-template ... --print after_move:FINAL|%(filepath)s --no-simulate --no-colors")

        heading("What you need installed")
        item("yt-dlp", "Required.")
        item("ffmpeg", "Needed to merge video with audio, convert audio and embed thumbnails or metadata.")
        item("Deno", "Recommended. yt-dlp uses it to read YouTube pages, and without it some formats go missing. Turn the startup warning off in Settings if you do not want Deno.")
        item("System tray", "Optional. Linux: sudo apt install python3-pystray python3-pil. Elsewhere: python3 -m pip install --user pystray pillow. Downloads keep running while Vidora sits in the tray.")
        item("Linux", "sudo apt install ffmpeg unzip pipx, then pipx install yt-dlp, then curl -fsSL https://deno.land/install.sh | sh")
        item("macOS", "brew install yt-dlp ffmpeg deno")
        item("Windows", "winget install yt-dlp.yt-dlp Gyan.FFmpeg DenoLand.Deno")
        item("Updating", "pipx upgrade yt-dlp (or yt-dlp -U for the standalone download). Do it often, because YouTube changes.")

        heading("What Vidora found")
        found = lambda p: p or "NOT FOUND"  # noqa: E731
        item("yt-dlp", found(self.resolved_ytdlp))
        item("ffmpeg", found(self.resolved_ffmpeg))
        deno = found(self.resolved_deno)
        if self.resolved_deno and core.path_with_dir(os.path.dirname(self.resolved_deno)):
            deno += "   (not on PATH; Vidora passes it to yt-dlp)"
        item("Deno", deno)
        item("Settings file", core.Config.path())
        item("Save folder", self.cfg.output_dir)
        item("Version", core.__version__)
        t.configure(state="disabled")

    def _on_tab_changed(self, _e=None) -> None:
        if self.notebook.select() == str(self.tab_help):
            self._fill_help()

    # ----- tools -----------------------------------------------------------------------

    def refresh_tools(self) -> None:
        self.resolved_ytdlp = core.resolve_binary(self.cfg.ytdlp_path, core.DEFAULT_YTDLP)
        self.resolved_ffmpeg = core.resolve_binary(self.cfg.ffmpeg_path, core.DEFAULT_FFMPEG)
        self.resolved_deno = core.resolve_deno()
        self._refresh_chips()

    def tool_warning(self) -> Optional[str]:
        if not self.resolved_ytdlp and not self.resolved_ffmpeg:
            return "yt-dlp and ffmpeg not found. Install them or set paths in Settings."
        if not self.resolved_ytdlp:
            return "yt-dlp not found. Install it or set its path in Settings."
        if not self.resolved_ffmpeg:
            return "ffmpeg not found. Merging and audio conversion need it. See Help."
        if not self.resolved_deno and self.cfg.warn_missing_deno:
            return "Deno not found: some YouTube formats may be missing. See Help."
        return None

    def _refresh_chips(self) -> None:
        pal = self.palette
        for key, path, missing_colour in (("yt-dlp", self.resolved_ytdlp, "error"), ("ffmpeg", self.resolved_ffmpeg, "error"), ("Deno", self.resolved_deno, "warn")):
            ok = bool(path)
            self.chips[key].configure(text=f"{'✓' if ok else '✗'} {key}", foreground=pal["ok"] if ok else pal[missing_colour])

    def _deno_path_env(self) -> Optional[str]:
        return core.path_with_dir(os.path.dirname(self.resolved_deno)) if self.resolved_deno else None

    # ----- status bar ------------------------------------------------------------------

    def set_status(self, text: str, level: str = "info", ttl: float = STATUS_SECONDS) -> None:
        colour = {"info": "muted", "ok": "ok", "warn": "warn", "error": "error"}[level]
        self.v_status.set(text)
        self.status_label.configure(foreground=self.palette[colour])
        self._status_until = time.monotonic() + ttl if ttl else 0.0
        self.status_level = level

    def _expire_status(self) -> None:
        if self._status_until and time.monotonic() > self._status_until:
            self._status_until = 0.0
            self.set_status("Ready.", "info", ttl=0)

    # ----- keys ------------------------------------------------------------------------

    def _bind_keys(self) -> None:
        r = self.root
        for n, tab in enumerate((self.tab_download, self.tab_queue, self.tab_settings, self.tab_help), start=1):
            r.bind(f"<Control-Key-{n}>", lambda e, t=tab: self.notebook.select(t))
        r.bind("<Control-l>", lambda e: (self.notebook.select(self.tab_download), self.url_entry.focus_set(), self.url_entry.selection_range(0, "end")))
        r.bind("<Control-n>", lambda e: (self.notebook.select(self.tab_download), self.url_entry.focus_set(), self.url_entry.selection_range(0, "end")))
        r.bind("<Control-Return>", lambda e: self.start_download())
        r.bind("<Control-m>", lambda e: self.minimize_to_tray())
        r.bind("<F1>", lambda e: self.notebook.select(self.tab_help))
        r.bind("<F2>", lambda e: self.notebook.select(self.tab_queue))
        r.bind("<F3>", lambda e: self.notebook.select(self.tab_settings))
        r.bind("<Escape>", lambda e: self.root.focus_set())
        r.bind("<Control-q>", lambda e: self.on_close())
        r.bind("<Delete>", self._on_delete)
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            r.bind_all(seq, self._on_wheel, add="+")

    def _on_delete(self, e) -> None:
        if isinstance(e.widget, (tk.Entry, ttk.Entry, tk.Text, ttk.Combobox, ttk.Spinbox)):
            return
        if self.notebook.select() == str(self.tab_queue) and self.selected_id is not None:
            self.remove_job(self.selected_id)

    def _on_wheel(self, e) -> None:
        widget = self.root.winfo_containing(e.x_root, e.y_root)
        units = -1 if (getattr(e, "num", 0) == 4 or getattr(e, "delta", 0) > 0) else 1
        while widget is not None:
            if isinstance(widget, (tk.Text, tk.Listbox)):
                return  # these scroll themselves
            if isinstance(widget, ttk.Scrollbar):
                return
            for sf in (self.list, self.settings_scroll):
                if str(widget).startswith(str(sf)):
                    sf.scroll(units * 2)
                    return
            widget = widget.master

    # ----- the timer -------------------------------------------------------------------

    def _schedule_jobs(self) -> None:
        if not any(j.state == QUEUED for j in self.mgr.jobs):
            return
        program = self.resolved_ytdlp or self.cfg.ytdlp_path
        started = self.mgr.schedule(program, self._deno_path_env(), self.cfg.max_concurrent)
        for job in started:
            self._touch(job.id)

    def _tick(self) -> None:
        self._tick_after = None
        if self._closing:
            return
        if self._stop_requested:
            self.on_close(force=True)
            return
        changed, notices = self.mgr.drain()
        for text, level in notices:
            self.set_status(text, level)
            self._notify(text)
        self._poll_tray()
        if self._closing:
            return
        self._schedule_jobs()
        if self._rows_dirty:
            self._sync_rows()
        for job_id in changed:
            job, row = self.mgr.get(job_id), self.rows.get(job_id)
            if job and row:
                row.update(job)
        if changed:
            self._summary_dirty = True
        if self._summary_dirty or self.mgr.running_count():
            self._update_summary()
        if self.selected_id is not None:
            self._refresh_details()
        self._expire_status()
        self._tick_after = self.root.after(TICK_MS, self._tick)

    # ----- system tray -----------------------------------------------------------------

    def minimize_to_tray(self, quiet: bool = False) -> bool:
        """Hide the window and show a tray icon. Downloads keep running. Returns True if hidden."""
        if self._tray is not None or self._closing:
            return self._tray is not None
        if not vidora_tray.Tray.available():
            if not quiet:
                messagebox.showinfo("System tray unavailable", "The tray needs two optional packages, pystray and Pillow.\n\nInstall them with:\n" + vidora_tray.INSTALL_HINT, parent=self.root)
            return False
        tray = vidora_tray.Tray("Vidora", os.path.join(HERE, "vidora.png"), self.palette)
        if not tray.start():
            self.set_status(f"Could not start the tray icon: {tray.error}", "error")
            return False
        self._tray = tray
        self.root.withdraw()
        self.set_status("Vidora is in the system tray. Downloads keep running.", "info", ttl=0)
        return True

    def restore_from_tray(self) -> None:
        tray, self._tray = self._tray, None
        if tray is not None:
            tray.stop()
        if not self._closing:
            self.root.deiconify()
            self.root.lift()
            self.root.focus_force()

    def _poll_tray(self) -> None:
        if self._tray is None:
            return
        for event in self._tray.poll():
            if event == vidora_tray.OPEN:
                self.restore_from_tray()
                self.set_status("Ready.", "info", ttl=0)
            elif event == vidora_tray.QUIT:
                self.restore_from_tray()
                self.on_close()
                return
            elif event == vidora_tray.FAILED:
                reason = self._tray.error
                self.restore_from_tray()
                self.set_status(f"The tray icon stopped ({reason}), so the window is back.", "error")

    def _on_window_close(self) -> None:
        """The window's close button. Goes to the tray first when that is switched on."""
        if self.cfg.close_to_tray and self._tray is None and self.minimize_to_tray(quiet=True):
            return
        self.on_close()

    def _notify(self, text: str) -> None:
        if self.cfg.notify and self.root.focus_displayof() is None:
            core.notify_desktop("Vidora", text)

    def request_stop(self) -> None:
        """Called from a signal handler: ask the timer to close the window cleanly."""
        self._stop_requested = True

    # ----- saving and closing ----------------------------------------------------------

    def schedule_save(self) -> None:
        if not self.persist:
            return
        if self._save_after:
            self.root.after_cancel(self._save_after)
        self._save_after = self.root.after(SAVE_DELAY_MS, self.flush_config)

    def flush_config(self) -> None:
        self._save_after = None
        if not self.persist:
            return
        try:
            self.cfg.save()
        except OSError as exc:
            self.set_status(f"Could not save settings: {exc}", "error")

    def on_close(self, force: bool = False) -> None:
        if self._closing:
            return
        active = self.mgr.active_count()
        if active and not force:
            if not messagebox.askyesno("Quit Vidora?", f"{active} download{'s are' if active != 1 else ' is'} still running.\n\nCancel {'them' if active != 1 else 'it'} and quit?"):
                return
        self._closing = True
        if self._tray is not None:
            self._tray.stop()
            self._tray = None
        for row in self.rows.values():
            row.bar.stop()
        for handle in (self._tick_after, self._preview_after, self._tools_after):
            if handle:
                self.root.after_cancel(handle)
        self._tick_after = self._preview_after = self._tools_after = None
        try:
            size = re.match(r"\d+x\d+", self.root.geometry())
            if size:
                self.cfg.geometry = size.group(0)
        except tk.TclError:
            pass
        self.mgr.shutdown()
        if self._save_after:
            self.root.after_cancel(self._save_after)
        self.flush_config() if self.persist else None
        self.root.destroy()


def main(argv: Optional[list[str]] = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if "--version" in argv or "-V" in argv:
        print(f"Vidora {core.__version__}")
        return 0
    if "--help" in argv or "-h" in argv:
        print(USAGE.format(cfg=core.Config.path()))
        return 0
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        sys.stderr.write(f"Vidora could not open a window ({exc}).\nRun it from a desktop session, not over plain SSH.\n")
        return 1
    app = VidoraApp(root)
    links = [a for a in argv if not a.startswith("-")]
    if links:
        app.v_url.set(" ".join(links))
        root.after(300, app.start_download)
    for name in ("SIGTERM", "SIGHUP", "SIGINT"):
        sig = getattr(signal, name, None)
        if sig is not None:
            signal.signal(sig, lambda *_: app.request_stop())
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
