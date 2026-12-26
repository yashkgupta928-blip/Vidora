#!/bin/sh
# Installs Vidora for your user (Linux). After it finishes you can delete this folder.
#
#   sh install.sh              install, or update an existing install
#   sh install.sh --uninstall  remove Vidora (your settings stay)
#   sh install.sh --purge      remove Vidora and your settings
#
# What it does:
#   copies the program to   ~/.local/share/vidora
#   adds a command         ~/.local/bin/vidora
#   adds a menu entry      ~/.local/share/applications/vidora.desktop
# It never uses sudo and never touches system files.
set -eu

here=$(cd "$(dirname "$0")" && pwd)
data="${XDG_DATA_HOME:-$HOME/.local/share}"
app="$data/vidora"
bin="$HOME/.local/bin"
cmd="$bin/vidora"
entry="$data/applications/vidora.desktop"
settings="${VIDORA_CONFIG_DIR:-${XDG_CONFIG_HOME:-$HOME/.config}/vidora}"
files="vidora.py vidora_core.py vidora_theme.py vidora_tray.py vidora.png README.md install.sh"

remove() {
    rm -rf "$app"
    rm -f "$entry"
    # Only delete the command if it is ours, in case you have another program called vidora.
    if [ -f "$cmd" ] && grep -q "vidora.py" "$cmd" 2>/dev/null; then
        rm -f "$cmd"
    fi
    echo "Removed Vidora from $app, $cmd and the applications menu."
}

case "${1:-}" in
    --uninstall)
        remove
        echo "Your settings are still in $settings (use --purge to delete them too)."
        exit 0
        ;;
    --purge)
        remove
        rm -rf "$settings"
        echo "Deleted your settings in $settings."
        exit 0
        ;;
    "") ;;
    *)
        echo "Unknown option: $1" >&2
        echo "Use: sh install.sh [--uninstall | --purge]" >&2
        exit 2
        ;;
esac

python=$(command -v python3 || true)
if [ -z "$python" ]; then
    echo "python3 was not found. On Debian, Ubuntu, Mint or Zorin: sudo apt install python3 python3-tk" >&2
    exit 1
fi
if ! "$python" -c "import sys; sys.exit(sys.version_info < (3, 9))" >/dev/null 2>&1; then
    echo "Vidora needs Python 3.9 or newer." >&2
    exit 1
fi
if ! "$python" -c "import tkinter" >/dev/null 2>&1; then
    echo "Tkinter is missing. Install it first: sudo apt install python3-tk" >&2
    exit 1
fi
for f in $files; do
    if [ ! -f "$here/$f" ]; then
        echo "$f is missing from $here. Run install.sh from the extracted Vidora folder." >&2
        exit 1
    fi
done

old=""
if [ -f "$app/vidora.py" ]; then
    old=$("$python" "$app/vidora.py" --version 2>/dev/null || true)
fi

# Copy into a fresh folder next to the old one, then swap, so a failed copy never leaves half an install.
mkdir -p "$data" "$bin" "$data/applications"
stage="$app.new.$$"
rm -rf "$stage"
mkdir -p "$stage"
for f in $files; do
    cp "$here/$f" "$stage/$f"
done
chmod 644 "$stage"/*
chmod 755 "$stage/install.sh"
rm -rf "$app"
mv "$stage" "$app"

cat > "$cmd" <<COMMAND
#!/bin/sh
exec "$python" "$app/vidora.py" "\$@"
COMMAND
chmod 755 "$cmd"

cat > "$entry" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Vidora
Comment=Download video and audio with yt-dlp
Exec="$python" "$app/vidora.py"
Icon=$app/vidora.png
Terminal=false
Categories=AudioVideo;Video;
StartupWMClass=vidora
DESKTOP
chmod 644 "$entry"

new=$("$python" "$app/vidora.py" --version 2>/dev/null || echo "Vidora")
if [ -z "$old" ]; then
    echo "Installed $new."
elif [ "$old" = "$new" ]; then
    echo "Reinstalled $new (same version as before)."
else
    echo "Updated: $old -> $new."
fi
echo "You can delete this folder now. Your settings are kept in $settings."
echo "Start Vidora from the applications menu, or run: vidora"
echo "Remove it later with: sh $app/install.sh --uninstall"
case ":$PATH:" in
    *":$bin:"*) ;;
    *) echo "Note: $bin is not on your PATH yet. Open a new terminal, or log out and in, for the vidora command." ;;
esac
