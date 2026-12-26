# Vidora

A small desktop window for downloading video and audio with yt-dlp. Paste a link, pick the quality, press Start. It works with any site yt-dlp supports, not only YouTube.

Vidora is written in Python with Tkinter and uses only the standard library, so there is nothing to `pip install`. The one optional extra is the system tray (see below). It does not need ytget-rs or any other program of mine; it only runs yt-dlp.

## What you need

- Python 3.9 or newer, with Tkinter. I tested it on Python 3.12 under Linux.
- yt-dlp.
- ffmpeg. yt-dlp needs it to merge video with audio, convert audio, and embed thumbnails or metadata.
- Deno (recommended). yt-dlp uses a JavaScript runtime to read YouTube pages, and Deno is the one it uses by default. Without it some videos offer fewer formats. Vidora warns at startup if Deno is missing, and the warning can be turned off in Settings.

On Debian, Ubuntu, Mint and Zorin:

```
sudo apt install python3-tk ffmpeg unzip pipx
pipx ensurepath
pipx install yt-dlp
curl -fsSL https://deno.land/install.sh | sh
```

The Deno installer offers to edit your shell profile. You can say no: Vidora also looks in `~/.deno/bin` and hands that folder to yt-dlp, so Deno works right after installing. The bottom right of the window shows a tick or a cross for yt-dlp, ffmpeg and Deno.

On macOS: `brew install python-tk yt-dlp ffmpeg deno`. On Windows, Tkinter comes with the python.org installer, and `winget install yt-dlp.yt-dlp Gyan.FFmpeg DenoLand.Deno` covers the rest. I have not run Vidora on macOS or Windows.

Keep yt-dlp current, because YouTube changes often: `pipx upgrade yt-dlp`, or `yt-dlp -U` for the standalone download.

The system tray is optional and needs two more packages. On Debian, Ubuntu, Mint and Zorin: `sudo apt install python3-pystray python3-pil`. Anywhere else: `python3 -m pip install --user pystray pillow`. Without them everything else works the same.

## Running it

```
python3 vidora.py
python3 vidora.py "https://www.youtube.com/watch?v=..."
```

With a link, Vidora opens and starts that download using your saved defaults. Several links separated by spaces become several downloads.

### Launchers

Each launcher checks for Python 3.9 or newer and for Tkinter first, and says what is missing instead of failing quietly. Links you pass are handed on to Vidora.

| System | Launcher | How |
| --- | --- | --- |
| Linux | `run.sh` | `./run.sh` (run `chmod +x run.sh` once if the file is not executable) |
| macOS | `run.command` | Double-click it in Finder, or `./run.command` in a terminal |
| Windows | `run.bat` | Double-click it. It opens the window without a console behind it |

I ran `run.sh` and `run.command` on Linux. I have not run `run.bat` on Windows.

## Installing it (Linux)

The launchers run Vidora from the folder you extracted. To install it for good, so you can delete that folder, run this once from inside it:

```
sh install.sh
```

It copies Vidora to `~/.local/share/vidora`, adds a `vidora` command in `~/.local/bin` and an entry in your applications menu. It needs no sudo and changes nothing outside your home folder. Start it from the menu, or run `vidora` or `vidora "https://..."` in a terminal. If the command is not found, open a new terminal; the first time, you may need to log out and in so `~/.local/bin` is on your PATH.

**Updating Vidora.** Extract the new version and run `sh install.sh` again from its folder. It replaces the program files and keeps your settings. The last line it prints tells you what changed, for example `Updated: Vidora 0.2.1 -> Vidora 0.3.0`. It also fixes things up if you move to a different Python. Delete the new folder afterwards.

**Updating yt-dlp.** This is separate from Vidora, and the one you need most often: `pipx upgrade yt-dlp`.

**Uninstalling.** The installer keeps a copy of itself, so you do not need the original folder:

```
sh ~/.local/share/vidora/install.sh --uninstall
```

That removes the program, the `vidora` command and the menu entry. Your settings stay in `~/.config/vidora`, so a later reinstall picks up where you left off. To delete those too, use `--purge` instead of `--uninstall`.

On Windows and macOS there is no installer. Keep the folder where it is and use `run.bat` or `run.command`.

## Using it

1. On the Download tab, paste a link. The Paste button reads your clipboard.
2. Pick the quality, or leave the defaults: MKV, 1080p, H.264, AAC 192 kbps.
3. Press Start download, or press Enter in the link box.
4. Watch it on the Downloads tab.

The box at the bottom of the Download tab shows the exact yt-dlp command your picks produce. If a combination will not behave the way it looks (WebM with H.264, for example), a yellow note says what yt-dlp will do instead.

On the Downloads tab each row has a progress bar and Stop, Retry and Remove buttons. Click a row to see its details and log below; double-click a finished row to open the file. Open file, Show in folder, Copy link and Copy command sit under the details.

Reading a row:

- `Downloading 1/2`, `Downloading 2/2`: video and audio come as two streams, so the bar fills twice.
- `[3/10]`: position in a playlist. The bar restarts for each item.
- `Merging`, `Moving files`: work yt-dlp does with ffmpeg after the download itself.
- A bar that sweeps back and forth means the site did not say how big the file is.

When a download finishes or fails, the bar at the bottom of the window says so, whichever tab is open. If Vidora is in the background it can also send a desktop notification (`notify-send` on Linux).

## Keys

| Key | Action |
| --- | --- |
| Enter or Ctrl+Enter | Start the download (Ctrl+Enter also works when the link box is not focused) |
| Ctrl+1 to Ctrl+4 | Download, Downloads, Settings, Help |
| F1, F2, F3 | Help, Downloads, Settings |
| Ctrl+L or Ctrl+N | Jump to the link box |
| Ctrl+M | Minimize to the system tray |
| Esc | Take the focus out of the box you are typing in |
| Delete (Downloads tab) | Remove the selected download |
| Ctrl+Q | Quit |
| Right-click the link box | Cut, copy, paste |

Closing the window while downloads are running asks first. If you say yes, they are stopped, including the ffmpeg processes yt-dlp started.

## System tray

Press Ctrl+M and the window disappears into the tray. Downloads keep running, and the desktop notification still appears when one finishes. Click the tray icon, or choose Open Vidora from its menu, to bring the window back. Quit in the same menu closes Vidora and asks first if downloads are running.

To make the close button do this too, turn on "The close button minimizes Vidora to the system tray" in Settings. Ctrl+Q always quits. If pystray or Pillow is missing, the close button quits as it always did, and Ctrl+M tells you what to install.

If the tray icon cannot start, or stops later because the desktop has no tray host, the window comes back and the status bar says why. Some desktops need an AppIndicator extension before tray icons show up at all. I tested the tray logic with stand-ins for pystray and Pillow, not against a real tray.

## How your picks become yt-dlp options

| Pick | Option |
| --- | --- |
| Video + audio | `-f <selector> --merge-output-format <mkv, mp4 or webm>` |
| Audio only | `-x --audio-format <aac, opus, mp3 or best> --audio-quality <128K, 160K, 192K, 256K, 320K or 0>` |
| Video quality | `[height<=N]` in the selector. Best adds no limit |
| Video codec | H.264 `avc1`, H.265 `hev1`/`hvc1`, VP9 `vp09`, AV1 `av01`. Any adds no filter |
| Audio quality, video mode | Prefers a matching audio stream (`mp4a`, `opus` or `mp3`), then falls back to any audio |
| Container | Ignored in audio-only mode. WebM cannot hold a thumbnail, so the thumbnail option is left out for WebM |
| Folder | `-P <folder> -o '%(title)s [%(id)s].%(ext)s'` |
| Embed thumbnail | `--embed-thumbnail` |
| Embed metadata | `--embed-metadata` |
| Subtitles | `--write-subs --sub-langs en.*,en` |
| Playlists | `--no-playlist` or `--yes-playlist` |
| Cookies from browser | `--cookies-from-browser <value>` |
| ffmpeg | `--ffmpeg-location <path>`, only when it is not plain `ffmpeg` |
| Extra options | Added last, just before `--` and the link, so they override anything above |

With the defaults, the selector is:

```
bestvideo[height<=1080][vcodec^=avc1]+bestaudio[acodec^=mp4a]/bestvideo[height<=1080][vcodec^=avc1]+bestaudio/best[height<=1080]
```

Progress and the final file name are read from lines that Vidora asks yt-dlp to print:

```
--newline --no-quiet --progress
--progress-template "download:PROG|%(progress.downloaded_bytes)s|%(progress.total_bytes)s|%(progress.total_bytes_estimate)s|%(progress.speed)s|%(progress.eta)s|%(info.title)s"
--print "after_move:FINAL|%(filepath)s" --no-simulate --no-colors
```

## Settings

Settings are saved as you change them, a moment after the last change and again when you quit.

| System | Settings file |
| --- | --- |
| Linux | `$XDG_CONFIG_HOME/vidora/config.json`, usually `~/.config/vidora/config.json` |
| macOS | `~/Library/Application Support/vidora/config.json` |
| Windows | `%APPDATA%\vidora\config.json` |

Set `VIDORA_CONFIG_DIR` to keep the file somewhere else. The Help tab shows the exact path. If the file cannot be read as JSON, Vidora renames it to `config.json.bad`, starts with defaults, and says so in the status bar.

The Defaults section sets what the Download tab starts with each time. Changing a pick on the Download tab affects only that download.

## Notes on how it works

- `vidora_tray.py` is the optional tray. The tray icon runs on its own thread and only puts "open", "quit" or "failed" on a queue. The same timer that handles downloads reads the queue, so Tk is still only touched from the main thread.
- `vidora_core.py` holds everything that is not a window: building the yt-dlp command, reading its output, the settings file, and the download workers. It does not import Tk.
- Each download runs yt-dlp on its own thread. The threads put messages on a queue, and a timer on the main thread empties it ten times a second and updates only the rows that changed. Tkinter widgets are never touched from a worker thread.
- Up to "Downloads at once" run together (2 by default); the rest wait as Queued.
- Stopping a download stops yt-dlp and everything it started. On Linux and macOS each download runs in its own process group; on Windows `taskkill /T` is used. A retry waits until the stopped run is really gone, so two yt-dlp processes never write the same files.
- SIGTERM, SIGHUP (the terminal was closed) and SIGINT make Vidora close the same way the window's close button does.
- On a modest machine it uses about 30 MiB of memory and under 1% of one CPU core while idle. Four downloads each reporting 20 updates a second took under 4%.

## Tests

```
python3 -m unittest discover -s tests -p "test_core.py"
python3 -m unittest discover -s tests -p "test_tray.py"
python3 -m unittest discover -s tests -p "test_install.py"
xvfb-run -a python3 -m unittest discover -s tests -p "test_gui.py"
```

The core tests run real subprocesses against small fake yt-dlp scripts, including cancelling one that has started a child process. The GUI tests need a display; `xvfb-run` (package `xvfb`) gives them a virtual one. They drive the real window: they press the buttons and keys, check the progress bars and labels, switch themes, send the window to the tray and back, and close with downloads running. The tray tests need no display. I have not tested against live YouTube.

## Troubleshooting

- "Vidora needs Tkinter": `sudo apt install python3-tk`.
- "Vidora could not open a window": there is no desktop session. Run it from a desktop, not over plain SSH.
- "yt-dlp not found": install it, or give the full path in Settings, Tools.
- "Deno not found": install it with the command above, or turn the warning off in Settings if you would rather not. Without Deno, yt-dlp may offer fewer YouTube formats.
- "The tray needs two optional packages": install them with the command under "What you need", then restart Vidora.
- Age-restricted or members-only videos: set "Cookies from browser" in Settings to the browser you are signed in with, for example `firefox`.
- A download fails with "Requested format is not available": the quality or codec you chose does not exist for that video. Try Best, or Any codec.
