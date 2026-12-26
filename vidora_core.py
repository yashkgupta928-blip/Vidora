"""Vidora core: everything that is not a window.

Options, yt-dlp arguments, output parsing, the config file, and the download workers. Nothing in
here imports Tk, so all of it can be tested without a display.
"""

from __future__ import annotations

import json
import os
import queue
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field, fields
from typing import Optional

APP_NAME = "Vidora"
APP_DIR = "vidora"
__version__ = "0.2.1"

# ---------------------------------------------------------------------------------------
# Choices shown in the drop-downs
# ---------------------------------------------------------------------------------------

MODES = ("Video + audio", "Audio only")
VIDEO_QUALITIES = ("Best", "2160p", "1440p", "1080p", "720p", "480p", "360p")
VIDEO_CODECS = ("Any", "H.264", "H.265", "VP9", "AV1")
AUDIO_QUALITIES = (
    "Best",
    "AAC 128 kbps",
    "AAC 192 kbps",
    "AAC 256 kbps",
    "AAC 320 kbps",
    "Opus 160 kbps",
    "MP3 192 kbps",
    "MP3 320 kbps",
)
CONTAINERS = ("MKV", "MP4", "WebM")
PLAYLIST_MODES = ("Single video only", "Whole playlist")
THEMES = ("Light", "Dark")

MAX_CONCURRENT_LIMIT = 8
DEFAULT_YTDLP = "yt-dlp"
DEFAULT_FFMPEG = "ffmpeg"

PROGRESS_TEMPLATE = (
    "download:PROG|%(progress.downloaded_bytes)s|%(progress.total_bytes)s|"
    "%(progress.total_bytes_estimate)s|%(progress.speed)s|%(progress.eta)s|%(info.title)s"
)
PRINT_FINAL = "after_move:FINAL|%(filepath)s"
OUTPUT_TEMPLATE = "%(title)s [%(id)s].%(ext)s"

_HEIGHTS = {"2160p": 2160, "1440p": 1440, "1080p": 1080, "720p": 720, "480p": 480, "360p": 360}
_VCODEC_FILTERS = {
    "H.264": "[vcodec^=avc1]",
    "H.265": "[vcodec~='^(hev1|hvc1|hevc)']",
    "VP9": "[vcodec~='^(vp09|vp9)']",
    "AV1": "[vcodec^=av01]",
}
_AUDIO_EXTRACT = {  # label -> (--audio-format, --audio-quality)
    "Best": ("best", "0"),
    "AAC 128 kbps": ("aac", "128K"),
    "AAC 192 kbps": ("aac", "192K"),
    "AAC 256 kbps": ("aac", "256K"),
    "AAC 320 kbps": ("aac", "320K"),
    "Opus 160 kbps": ("opus", "160K"),
    "MP3 192 kbps": ("mp3", "192K"),
    "MP3 320 kbps": ("mp3", "320K"),
}


def _is_aac(label: str) -> bool:
    return label.startswith("AAC")


def _is_mp3(label: str) -> bool:
    return label.startswith("MP3")


def audio_stream_filter(label: str) -> str:
    """Format filter used in video mode to prefer a matching audio stream."""
    if _is_aac(label):
        return "[acodec^=mp4a]"
    if label.startswith("Opus"):
        return "[acodec=opus]"
    if _is_mp3(label):
        return "[acodec=mp3]"
    return ""


# ---------------------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Selection:
    """The five drop-downs on the Download tab."""

    mode: str = MODES[0]
    video_quality: str = "1080p"
    video_codec: str = "H.264"
    audio_quality: str = "AAC 192 kbps"
    container: str = "MKV"


def _default_output_dir() -> str:
    return str(os.path.join(os.path.expanduser("~"), "Downloads"))


@dataclass
class Config:
    output_dir: str = field(default_factory=_default_output_dir)
    mode: str = MODES[0]
    video_quality: str = "1080p"
    video_codec: str = "H.264"
    audio_quality: str = "AAC 192 kbps"
    container: str = "MKV"
    max_concurrent: int = 2
    embed_thumbnail: bool = False
    embed_metadata: bool = True
    write_subs: bool = False
    playlist: str = PLAYLIST_MODES[0]
    cookies_from_browser: str = ""
    extra_args: str = ""
    ytdlp_path: str = DEFAULT_YTDLP
    ffmpeg_path: str = DEFAULT_FFMPEG
    warn_missing_deno: bool = True
    jump_to_queue: bool = True
    notify: bool = True
    close_to_tray: bool = False
    theme: str = THEMES[0]
    geometry: str = ""

    def selection(self) -> Selection:
        return Selection(self.mode, self.video_quality, self.video_codec, self.audio_quality, self.container)

    def sanitize(self) -> None:
        """Replace anything that is not a valid value with the default, so a hand-edited or
        older file can never put the app in a state it cannot draw."""
        defaults = Config()
        choices = {
            "mode": MODES,
            "video_quality": VIDEO_QUALITIES,
            "video_codec": VIDEO_CODECS,
            "audio_quality": AUDIO_QUALITIES,
            "container": CONTAINERS,
            "playlist": PLAYLIST_MODES,
            "theme": THEMES,
        }
        for name, allowed in choices.items():
            if getattr(self, name) not in allowed:
                setattr(self, name, getattr(defaults, name))
        for f in fields(self):
            default = getattr(defaults, f.name)
            value = getattr(self, f.name)
            if isinstance(default, bool) and not isinstance(value, bool):
                setattr(self, f.name, default)
            elif isinstance(default, str) and not isinstance(value, str):
                setattr(self, f.name, default)
        if isinstance(self.max_concurrent, bool) or not isinstance(self.max_concurrent, int):
            self.max_concurrent = defaults.max_concurrent
        self.max_concurrent = max(1, min(MAX_CONCURRENT_LIMIT, self.max_concurrent))
        for name, fallback in (
            ("ytdlp_path", DEFAULT_YTDLP),
            ("ffmpeg_path", DEFAULT_FFMPEG),
            ("output_dir", defaults.output_dir),
        ):
            if not getattr(self, name).strip():
                setattr(self, name, fallback)

    # ----- file handling -----------------------------------------------------------------

    @staticmethod
    def path() -> str:
        return os.path.join(config_dir(), "config.json")

    @classmethod
    def load(cls) -> tuple["Config", Optional[str]]:
        """Read the config file. Missing file: defaults, no message. Unreadable file: defaults
        plus a message; a file that is not valid JSON is moved aside, not deleted."""
        path = cls.path()
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if not isinstance(data, dict):
                raise ValueError("the top level must be an object")
        except FileNotFoundError:
            return cls(), None
        except (OSError, ValueError) as exc:
            note = ""
            try:
                bad = path + ".bad"
                os.replace(path, bad)
                note = f" The old file is kept as {bad}."
            except OSError:
                pass
            return cls(), f"Settings file was not valid ({exc}); using defaults.{note}"
        cfg = cls()
        known = {f.name for f in fields(cls)}
        for key, value in data.items():
            if key in known:
                setattr(cfg, key, value)
        cfg.sanitize()
        return cfg, None

    def save(self) -> None:
        path = self.path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({f.name: getattr(self, f.name) for f in fields(self)}, fh, indent=2)
            fh.write("\n")
        os.replace(tmp, path)


def config_dir() -> str:
    override = os.environ.get("VIDORA_CONFIG_DIR")
    if override:
        return override
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    elif sys.platform == "darwin":
        base = os.path.join(os.path.expanduser("~"), "Library", "Application Support")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, APP_DIR)


# ---------------------------------------------------------------------------------------
# yt-dlp command line
# ---------------------------------------------------------------------------------------


@dataclass
class Options:
    """Everything that decides what one download looks like. A copy is stored on each job, so
    changing Settings later does not alter jobs that are already queued."""

    sel: Selection
    output_dir: str
    embed_thumbnail: bool = False
    embed_metadata: bool = True
    write_subs: bool = False
    playlist: str = PLAYLIST_MODES[0]
    cookies_from_browser: str = ""
    extra_args: str = ""
    ffmpeg_path: str = DEFAULT_FFMPEG

    @classmethod
    def from_config(cls, sel: Selection, cfg: Config) -> "Options":
        return cls(
            sel=sel,
            output_dir=cfg.output_dir,
            embed_thumbnail=cfg.embed_thumbnail,
            embed_metadata=cfg.embed_metadata,
            write_subs=cfg.write_subs,
            playlist=cfg.playlist,
            cookies_from_browser=cfg.cookies_from_browser,
            extra_args=cfg.extra_args,
            ffmpeg_path=cfg.ffmpeg_path,
        )

    def summary(self) -> str:
        s = self.sel
        if s.mode == MODES[0]:
            return f"{s.mode} | {s.video_quality} | {s.video_codec} | audio {s.audio_quality} | {s.container}"
        return f"{s.mode} | {s.audio_quality}"


def format_selector(sel: Selection) -> str:
    """The -f selector for video + audio mode. With the defaults this is exactly
    bestvideo[height<=1080][vcodec^=avc1]+bestaudio[acodec^=mp4a]/bestvideo[height<=1080][vcodec^=avc1]+bestaudio/best[height<=1080]
    """
    height = f"[height<={_HEIGHTS[sel.video_quality]}]" if sel.video_quality in _HEIGHTS else ""
    vcodec = _VCODEC_FILTERS.get(sel.video_codec, "")
    acodec = audio_stream_filter(sel.audio_quality)
    video = f"bestvideo{height}{vcodec}"
    alternatives = []
    if acodec:
        alternatives.append(f"{video}+bestaudio{acodec}")
    alternatives.append(f"{video}+bestaudio")
    alternatives.append(f"best{height}")
    return "/".join(alternatives)


def thumbnail_blocked(o: Options) -> bool:
    """yt-dlp cannot embed a thumbnail in a WebM file and then reports the whole download as
    failed, so the flag is left out in that case."""
    return o.sel.mode == MODES[0] and o.sel.container == "WebM"


def build_args(o: Options, url: str) -> list[str]:
    a: list[str] = [
        "--newline", "--no-quiet", "--progress", "--progress-template", PROGRESS_TEMPLATE,
        "--print", PRINT_FINAL, "--no-simulate", "--no-colors",
    ]  # fmt: skip
    out_dir = os.path.expanduser(o.output_dir.strip())
    if out_dir:
        a += ["-P", out_dir]
    a += ["-o", OUTPUT_TEMPLATE]
    a.append("--yes-playlist" if o.playlist == PLAYLIST_MODES[1] else "--no-playlist")

    if o.sel.mode == MODES[0]:
        a += ["-f", format_selector(o.sel), "--merge-output-format", o.sel.container.lower()]
    else:
        fmt, quality = _AUDIO_EXTRACT[o.sel.audio_quality]
        a += ["-x", "--audio-format", fmt, "--audio-quality", quality]

    if o.embed_thumbnail and not thumbnail_blocked(o):
        a.append("--embed-thumbnail")
    if o.embed_metadata:
        a.append("--embed-metadata")
    if o.write_subs:
        a += ["--write-subs", "--sub-langs", "en.*,en"]
    cookies = o.cookies_from_browser.strip()
    if cookies:
        a += ["--cookies-from-browser", cookies]
    ffmpeg = o.ffmpeg_path.strip()
    if ffmpeg and ffmpeg != DEFAULT_FFMPEG:
        a += ["--ffmpeg-location", os.path.expanduser(ffmpeg)]
    # Extra arguments come last so they can override anything above.
    a += split_args(o.extra_args)
    a += ["--", url]
    return a


def shell_quote(s: str) -> str:
    return shlex.quote(s) if s else "''"


def command_preview(program: str, o: Options, url: str) -> str:
    """What you would paste into a POSIX shell to get the same download."""
    return " ".join(shell_quote(p) for p in [program, *build_args(o, url)])


def compat_warnings(o: Options) -> list[str]:
    """Hints for picks that will not behave the way they look."""
    sel = o.sel
    out: list[str] = []
    if sel.mode == MODES[0]:
        aq = sel.audio_quality
        if sel.container == "WebM" and (sel.video_codec in ("H.264", "H.265") or _is_aac(aq) or _is_mp3(aq)):
            out.append("WebM only holds VP9/AV1 video with Opus audio. With these picks yt-dlp will merge into MKV instead.")
        elif sel.container == "MP4" and (sel.video_codec == "VP9" or aq.startswith("Opus")):
            out.append("MP4 does not take VP9 or Opus streams from YouTube. With these picks yt-dlp will merge into MKV instead.")
    if o.embed_thumbnail and thumbnail_blocked(o):
        out.append("yt-dlp cannot embed thumbnails in WebM files, so --embed-thumbnail is left out.")
    return out


def split_args(s: str) -> list[str]:
    """Split on whitespace, honouring single and double quotes. Backslashes are left alone, so
    Windows paths survive."""
    out: list[str] = []
    cur: list[str] = []
    quote: Optional[str] = None
    started = False
    for c in s:
        if quote:
            if c == quote:
                quote = None
            else:
                cur.append(c)
        elif c in "\"'":
            quote = c
            started = True
        elif c.isspace():
            if started or cur:
                out.append("".join(cur))
                cur, started = [], False
        else:
            cur.append(c)
    if started or cur:
        out.append("".join(cur))
    return out


def split_urls(text: str) -> list[str]:
    """Several pasted links become several downloads. Anything else (a search such as
    "ytsearch:cats and dogs") is passed to yt-dlp as one argument."""
    text = text.strip()
    tokens = text.split()
    if len(tokens) > 1 and all("://" in t for t in tokens):
        return tokens
    return [text] if text else []


# ---------------------------------------------------------------------------------------
# Reading yt-dlp output
# ---------------------------------------------------------------------------------------

_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_ITEM = re.compile(r"^\[download\] Downloading (?:item|video) (\d+) of (\d+)")
_FORMATS = re.compile(r"^\[info\] .*?: Downloading (\d+) format\(s\)")
_DEST = re.compile(r"^\[download\] Destination: (.+)$")
_SIDECAR = (
    ".vtt", ".srt", ".ass", ".lrc", ".ttml", ".srv1", ".srv2", ".srv3", ".json", ".jpg", ".jpeg", ".png",
    ".webp", ".description", ".xml",
)  # fmt: skip
_PHASES = (
    ("[Merger]", "Merging"),
    ("[ExtractAudio]", "Extracting audio"),
    ("[VideoConvertor]", "Converting"),
    ("[EmbedThumbnail]", "Embedding thumbnail"),
    ("[ThumbnailsConvertor]", "Embedding thumbnail"),
    ("[Metadata]", "Writing metadata"),
    ("[EmbedSubtitle]", "Embedding subtitles"),
    ("[MoveFiles]", "Moving files"),
    ("[download] Destination", "Downloading"),
    ("[info]", "Fetching info"),
    ("[youtube]", "Fetching info"),
)


@dataclass
class Progress:
    downloaded: Optional[float] = None
    total: Optional[float] = None
    speed: Optional[float] = None
    eta: Optional[int] = None
    title: Optional[str] = None


def clean_line(s: str) -> str:
    """Strip ANSI escape sequences and control characters from a line of tool output."""
    return _CONTROL.sub("", _ANSI.sub("", s))


def _num(s: str) -> Optional[float]:
    s = s.strip()
    if not s or s in ("NA", "None"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def parse_line(raw: str) -> tuple:
    """Returns ("progress", Progress), ("final", path) or ("text", line, phase_or_None)."""
    line = clean_line(raw)
    if line.startswith("PROG|"):
        parts = line[5:].split("|", 5)
        parts += [""] * (6 - len(parts))
        downloaded, total, estimate, speed, eta, title = parts
        eta_n = _num(eta)
        title = title.strip()
        return (
            "progress",
            Progress(
                downloaded=_num(downloaded),
                total=_num(total) if _num(total) is not None else _num(estimate),
                speed=_num(speed),
                eta=None if eta_n is None else max(0, int(eta_n)),
                title=None if not title or title == "NA" else title,
            ),
        )
    if line.startswith("FINAL|"):
        return ("final", line[6:].strip())
    phase = next((p for prefix, p in _PHASES if line.startswith(prefix)), None)
    return ("text", line, phase)


def log_hint(line: str) -> Optional[tuple]:
    """Facts that can be read off a log line: ("item", i, n), ("formats", n) or ("stream",)."""
    m = _ITEM.match(line)
    if m:
        return ("item", int(m.group(1)), int(m.group(2)))
    m = _FORMATS.match(line)
    if m:
        return ("formats", int(m.group(1)))
    m = _DEST.match(line)
    if m and not m.group(1).strip().lower().endswith(_SIDECAR):
        return ("stream",)
    return None


# ---------------------------------------------------------------------------------------
# Finding programs
# ---------------------------------------------------------------------------------------


def _search_dir(directory: str, name: str) -> Optional[str]:
    names = [name]
    if os.name == "nt":
        exts = os.environ.get("PATHEXT", ".EXE;.CMD;.BAT").split(";")
        names += [name + e for e in exts if e]
    for n in names:
        candidate = os.path.join(directory, n)
        if os.path.isfile(candidate) and (os.name == "nt" or os.access(candidate, os.X_OK)):
            return candidate
    return None


def resolve_binary(configured: str, fallback_name: str) -> Optional[str]:
    """Find an executable the way a shell would. A folder is accepted if it contains one called
    `fallback_name`."""
    configured = os.path.expanduser(configured.strip())
    if not configured:
        return None
    if os.path.isdir(configured):
        return _search_dir(configured, fallback_name)
    if os.sep in configured or (os.altsep and os.altsep in configured) or os.path.isabs(configured):
        return configured if os.path.isfile(configured) else None
    return shutil.which(configured)


def resolve_deno() -> Optional[str]:
    """Find Deno, which yt-dlp uses to run YouTube's scripts. Deno's installer puts it in
    ~/.deno/bin and edits the shell profile, so a program started before the install does not
    have it on PATH. Looking there too makes the warning go away right after installing."""
    found = resolve_binary("deno", "deno")
    if found:
        return found
    candidates = []
    root = os.environ.get("DENO_INSTALL")
    if root:
        candidates.append(os.path.join(root, "bin"))
    candidates.append(os.path.join(os.path.expanduser("~"), ".deno", "bin"))
    for directory in candidates:
        hit = _search_dir(directory, "deno")
        if hit:
            return hit
    return None


def path_with_dir(directory: str) -> Optional[str]:
    """A PATH value with `directory` added at the front, or None when it is already there."""
    current = os.environ.get("PATH", "")
    parts = [p for p in current.split(os.pathsep) if p]
    if directory in parts:
        return None
    return os.pathsep.join([directory, *parts])


def open_path(path: str) -> bool:
    """Open a file or folder with the desktop's default program."""
    try:
        if sys.platform.startswith("win"):
            os.startfile(path)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            opener = shutil.which("xdg-open")
            if not opener:
                return False
            subprocess.Popen([opener, path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return True
    except OSError:
        return False


def notify_desktop(title: str, body: str) -> bool:
    """A desktop notification where one is easy to send. Returns whether one was sent."""
    try:
        if sys.platform == "darwin":
            script = f"display notification {json.dumps(body)} with title {json.dumps(title)}"
            subprocess.Popen(["osascript", "-e", script], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        tool = None if sys.platform.startswith("win") else shutil.which("notify-send")
        if tool:
            subprocess.Popen([tool, "-a", APP_NAME, title, body], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
    except OSError:
        pass
    return False


# ---------------------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------------------


def human_bytes(b: float) -> str:
    v = max(0.0, float(b))
    for unit in ("B", "KiB", "MiB", "GiB"):
        if v < 1024 or unit == "GiB":
            return f"{v:.0f} {unit}" if unit == "B" else f"{v:.1f} {unit}"
        v /= 1024
    return f"{v:.1f} TiB"  # pragma: no cover


def human_eta(secs: int) -> str:
    h, rem = divmod(int(secs), 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def truncate(s: str, n: int) -> str:
    return s if len(s) <= n else s[: max(0, n - 1)] + "…"


# ---------------------------------------------------------------------------------------
# Jobs and the download manager
# ---------------------------------------------------------------------------------------

QUEUED, RUNNING, FINISHED, FAILED, CANCELLED = "Queued", "Running", "Finished", "Failed", "Cancelled"
LOG_LIMIT = 300


@dataclass
class Job:
    id: int
    url: str
    opts: Options
    state: str = QUEUED
    run: int = 0
    title: Optional[str] = None
    downloaded: float = 0.0
    total: Optional[float] = None
    speed: Optional[float] = None
    eta: Optional[int] = None
    phase: str = ""
    output: Optional[str] = None
    outputs: int = 0
    error: Optional[str] = None
    exit_code: Optional[int] = None
    command: str = ""
    item: Optional[tuple[int, int]] = None
    parts: int = 1
    part: int = 0
    started_at: Optional[float] = None
    elapsed: Optional[float] = None
    worker_alive: bool = False
    log: deque = field(default_factory=lambda: deque(maxlen=LOG_LIMIT))
    log_total: int = 0  # lines ever logged; lets the UI append only what is new
    cancel: threading.Event = field(default_factory=threading.Event)
    version: int = 0  # bumped on every visible change; lets the UI redraw only what changed

    def touch(self) -> None:
        self.version += 1

    def is_active(self) -> bool:
        return self.state in (QUEUED, RUNNING)

    def percent(self) -> Optional[float]:
        if self.state == FINISHED:
            return 100.0
        if self.total and self.total > 0:
            return max(0.0, min(100.0, self.downloaded / self.total * 100.0))
        return None

    def reset_progress(self) -> None:
        self.downloaded, self.total, self.speed, self.eta = 0.0, None, None, None
        self.phase, self.error, self.exit_code = "", None, None
        self.item, self.parts, self.part, self.outputs, self.elapsed = None, 1, 0, 0, None

    def push_log(self, line: str) -> None:
        self.log.append(line)
        self.log_total += 1

    def observe(self, line: str) -> None:
        """Pick up playlist position and stream count from yt-dlp's log lines."""
        hint = log_hint(line)
        if not hint:
            return
        if hint[0] == "formats":
            self.parts, self.part = max(1, hint[1]), 0
        elif hint[0] == "item":
            self.item, self.parts, self.part = (hint[1], hint[2]), 1, 0
        elif hint[0] == "stream":
            self.part += 1

    def display_title(self) -> str:
        if self.title:
            return self.title
        if self.output:
            stem = os.path.splitext(os.path.basename(self.output))[0]
            if stem:
                return stem
        return self.url

    def status_label(self) -> str:
        """Short text for the state column: "Downloading 2/2", "[3/10] Merging", "Finished"."""
        if self.state != RUNNING:
            return self.state
        phase = self.phase or "Running"
        if phase == "Downloading" and self.parts > 1 and self.part >= 1:
            phase = f"Downloading {min(self.part, self.parts)}/{self.parts}"
        if self.item:
            return f"[{self.item[0]}/{self.item[1]}] {phase}"
        return phase

    def elapsed_secs(self) -> Optional[int]:
        if self.elapsed is not None:
            return int(self.elapsed)
        if self.state == RUNNING and self.started_at is not None:
            return int(time.monotonic() - self.started_at)
        return None


# Worker threads that have started and not yet finished, including ones whose job was removed
# from the list. `DownloadManager.shutdown` waits for this to reach zero.
_live_lock = threading.Lock()
_live = 0


def live_workers() -> int:
    with _live_lock:
        return _live


def kill_tree(proc: subprocess.Popen) -> None:
    """Stop the process and everything it started."""
    if os.name == "posix":
        # The worker starts yt-dlp in its own session, so its pid is also its process group id.
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            proc.wait(timeout=1.5)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
    else:
        subprocess.run(
            ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
            capture_output=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    try:
        proc.kill()
    except OSError:
        pass


def spawn_download(tag, program, args, path_env, events: queue.Queue, cancel: threading.Event) -> None:
    """Start a download on a new thread. Setting `cancel` makes the worker kill yt-dlp.
    `tag` is (job id, run number); every message carries it, so late messages from an older
    run can be told apart from the current one."""
    global _live
    with _live_lock:
        _live += 1
    thread = threading.Thread(
        target=_worker_main, args=(tag, program, args, path_env, events, cancel), name=f"download-{tag[0]}", daemon=True
    )
    try:
        thread.start()
    except RuntimeError as exc:
        with _live_lock:
            _live -= 1
        events.put(("done", tag, ("spawn_failed", f"could not start worker thread: {exc}")))


def _worker_main(tag, program, args, path_env, events, cancel) -> None:
    global _live
    try:
        _run(tag, program, args, path_env, events, cancel)
    except Exception as exc:  # a bug here must not leave its job on "Running" forever
        events.put(("done", tag, ("spawn_failed", f"internal error in the download worker: {exc}")))
    finally:
        with _live_lock:
            _live -= 1


def _run(tag, program, args, path_env, events, cancel) -> None:
    env = None
    if path_env is not None:
        env = dict(os.environ, PATH=path_env)
    extra: dict = {}
    if os.name == "posix":
        extra["start_new_session"] = True  # own process group, so cancel can stop ffmpeg too
    else:
        extra["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.Popen(
            [program, *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=env,
            **extra,
        )
    except FileNotFoundError:
        events.put(("done", tag, ("spawn_failed", f"could not start '{program}': not found. Install yt-dlp or set its path in Settings.")))
        return
    except OSError as exc:
        events.put(("done", tag, ("spawn_failed", f"could not start '{program}': {exc}")))
        return

    reader = threading.Thread(target=_reader, args=(tag, proc.stdout, events), daemon=True)
    reader.start()

    while True:
        if cancel.is_set():
            kill_tree(proc)
            proc.wait()
            result = ("cancelled",)
            break
        try:
            code = proc.wait(timeout=0.05)
        except subprocess.TimeoutExpired:
            continue
        result = ("success",) if code == 0 else ("failed", code)
        break

    # After a normal exit the pipe is closed, so the reader finishes on its own and every log
    # line is sent before "done". If a leftover process still holds the pipe, give up after two
    # seconds instead of leaving the job stuck. After a cancel there is no point waiting long.
    reader.join(timeout=0.5 if result[0] == "cancelled" else 2.0)
    if not reader.is_alive():
        proc.stdout.close()
    events.put(("done", tag, result))


def _reader(tag, stream, events) -> None:
    try:
        for raw in iter(stream.readline, b""):
            # ffmpeg separates its status updates with \r, so split on both.
            for piece in re.split(r"[\r\n]", raw.decode("utf-8", "replace")):
                if not piece.strip():
                    continue
                parsed = parse_line(piece)
                if parsed[0] == "progress":
                    events.put(("progress", tag, parsed[1]))
                elif parsed[0] == "final":
                    events.put(("final", tag, parsed[1]))
                else:
                    if parsed[2]:
                        events.put(("phase", tag, parsed[2]))
                    events.put(("log", tag, parsed[1]))
    except (OSError, ValueError):
        pass


class DownloadManager:
    """The queue. All of its methods run on the UI thread; only the workers run elsewhere, and
    they talk to it through `events`."""

    def __init__(self) -> None:
        self.jobs: list[Job] = []
        self.events: queue.Queue = queue.Queue()
        self._next_id = 1

    # ----- lookups ---------------------------------------------------------------------

    def get(self, job_id: int) -> Optional[Job]:
        return next((j for j in self.jobs if j.id == job_id), None)

    def active_count(self) -> int:
        return sum(1 for j in self.jobs if j.is_active())

    def running_count(self) -> int:
        return sum(1 for j in self.jobs if j.state == RUNNING)

    # ----- changes ---------------------------------------------------------------------

    def enqueue(self, url: str, opts: Options) -> Job:
        job = Job(id=self._next_id, url=url, opts=opts)
        self._next_id += 1
        self.jobs.append(job)
        return job

    def schedule(self, program: str, path_env: Optional[str], limit: int) -> list[Job]:
        """Start queued jobs until the concurrency limit is reached."""
        started: list[Job] = []
        limit = max(1, min(MAX_CONCURRENT_LIMIT, limit))
        while self.running_count() < limit:
            # A job whose previous run is still being killed waits, so two yt-dlp processes
            # never write the same files at once.
            job = next((j for j in self.jobs if j.state == QUEUED and not j.worker_alive), None)
            if job is None:
                break
            self._start(job, program, path_env)
            started.append(job)
        return started

    def _start(self, job: Job, program: str, path_env: Optional[str]) -> None:
        job.run += 1
        job.state = RUNNING
        job.reset_progress()
        job.phase = "Starting"
        job.cancel = threading.Event()
        job.worker_alive = True
        job.started_at = time.monotonic()
        job.command = command_preview(program, job.opts, job.url)
        job.touch()
        spawn_download((job.id, job.run), program, build_args(job.opts, job.url), path_env, self.events, job.cancel)

    def cancel(self, job_id: int) -> bool:
        job = self.get(job_id)
        if job is None:
            return False
        if job.state == QUEUED:
            job.state = CANCELLED
            job.push_log("Cancelled before it started.")
        elif job.state == RUNNING:
            job.cancel.set()
            job.state = CANCELLED
            job.speed = job.eta = None
            job.phase = ""
            job.push_log("Cancelled by user.")
        else:
            return False
        job.touch()
        return True

    def retry(self, job_id: int) -> bool:
        job = self.get(job_id)
        if job is None or job.is_active():
            return False
        job.state = QUEUED
        job.reset_progress()
        job.push_log("--- retry ---")
        job.touch()
        return True

    def remove(self, job_id: int) -> Optional[Job]:
        job = self.get(job_id)
        if job is None:
            return None
        job.cancel.set()  # stops it if it is running; the worker kills the process
        self.jobs.remove(job)
        return job

    def clear_finished(self) -> int:
        before = len(self.jobs)
        self.jobs = [j for j in self.jobs if j.state != FINISHED]
        return before - len(self.jobs)

    # ----- messages from the workers -----------------------------------------------------

    def drain(self) -> tuple[set[int], list[tuple[str, str]]]:
        """Apply every waiting message. Returns the ids of jobs that changed and a list of
        (text, level) notices for the status bar."""
        changed: set[int] = set()
        notices: list[tuple[str, str]] = []
        while True:
            try:
                msg = self.events.get_nowait()
            except queue.Empty:
                break
            notice = self._apply(msg, changed)
            if notice:
                notices.append(notice)
        return changed, notices

    def _apply(self, msg: tuple, changed: set[int]) -> Optional[tuple[str, str]]:
        kind, (job_id, run) = msg[0], msg[1]
        job = self.get(job_id)
        if job is None or job.run != run:
            return None  # a removed job, or a late message from an earlier run
        if kind == "progress":
            p: Progress = msg[2]
            if job.state != RUNNING:
                return None
            if p.downloaded is not None:
                job.downloaded = p.downloaded
            if p.total is not None:
                job.total = p.total
            job.speed, job.eta = p.speed, p.eta
            if p.title:
                job.title = p.title
            job.phase = "Downloading"
        elif kind == "final":
            job.output = msg[2]
            job.outputs += 1
        elif kind == "phase":
            if job.state == RUNNING:
                job.phase = msg[2]
        elif kind == "log":
            line = msg[2]
            if line.startswith("ERROR"):
                job.error = line
            job.observe(line)
            job.push_log(line)
        elif kind == "done":
            return self._finish(job, msg[2], changed)
        job.touch()
        changed.add(job.id)
        return None

    def _finish(self, job: Job, result: tuple, changed: set[int]) -> Optional[tuple[str, str]]:
        job.worker_alive = False
        changed.add(job.id)
        if job.state != RUNNING:
            job.touch()
            return None  # already cancelled by the user
        job.speed = job.eta = None
        job.phase = ""
        if job.started_at is not None:
            job.elapsed = time.monotonic() - job.started_at
        notice: Optional[tuple[str, str]] = None
        kind = result[0]
        if kind == "success":
            job.state, job.exit_code = FINISHED, 0
            notice = (f"Finished: {job.display_title()}", "ok")
        elif kind == "failed":
            code = result[1]
            job.state, job.exit_code = FAILED, code
            if job.error is None:
                job.error = f"yt-dlp exited with code {code}"
            notice = (f"Failed: {job.display_title()} ({job.error})", "error")
        elif kind == "cancelled":
            job.state = CANCELLED
        else:  # spawn_failed
            job.state, job.error = FAILED, result[1]
            notice = (f"Failed: {result[1]}", "error")
        job.touch()
        return notice

    def shutdown(self, timeout: float = 2.5) -> None:
        """Cancel everything and give the workers a moment to kill their child processes.
        Workers of jobs that were already removed from the list are waited for too."""
        for j in self.jobs:
            j.cancel.set()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and live_workers() > 0:
            time.sleep(0.025)
