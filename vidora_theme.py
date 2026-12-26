"""Colours and ttk styles for Vidora. A palette is a plain dict, so widgets that ttk styles do
not reach (Canvas, Text, the job rows) can read their colours from it."""

from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk

PALETTES = {
    "Light": {
        "bg": "#f1f3f6", "surface": "#ffffff", "text": "#1d2330", "muted": "#667085",
        "accent": "#2563eb", "accent_hover": "#1d4ed8", "accent_text": "#ffffff",
        "border": "#d3d8e0", "button": "#eef0f4", "button_hover": "#e1e5ec",
        "input_bg": "#ffffff", "trough": "#e2e6ec",
        "ok": "#15803d", "warn": "#b45309", "error": "#b91c1c",
        "row": "#ffffff", "row_hover": "#f4f6fa", "row_sel": "#e4edff",
    },
    "Dark": {
        "bg": "#13161b", "surface": "#1b1f26", "text": "#e7e9ee", "muted": "#8d95a3",
        "accent": "#5b94ff", "accent_hover": "#7aa8ff", "accent_text": "#0b1220",
        "border": "#2c323c", "button": "#262b34", "button_hover": "#303743",
        "input_bg": "#14181e", "trough": "#2a303a",
        "ok": "#4ade80", "warn": "#fbbf24", "error": "#f87171",
        "row": "#1b1f26", "row_hover": "#222731", "row_sel": "#22314d",
    },
}  # fmt: skip


def setup_fonts(root: tk.Misc) -> dict:
    """Tune the named fonts once. Everything else refers to these by name."""
    base = tkfont.nametofont("TkDefaultFont")
    base.configure(size=10)
    for name in ("TkTextFont", "TkMenuFont", "TkHeadingFont"):
        try:
            tkfont.nametofont(name).configure(size=10)
        except tk.TclError:
            pass
    mono = tkfont.nametofont("TkFixedFont")
    mono.configure(size=9)
    family = base.actual("family")
    # Font(font=...) ignores weight and size, so name the family and build each font outright.
    return {
        "base": base,
        "bold": tkfont.Font(root=root, family=family, size=10, weight="bold"),
        "title": tkfont.Font(root=root, family=family, size=15, weight="bold"),
        "small": tkfont.Font(root=root, family=family, size=9),
        "mono": mono,
    }


def apply_theme(root: tk.Tk, name: str, fonts: dict) -> dict:
    """Configure every ttk style for the named palette and return the palette."""
    pal = dict(PALETTES.get(name, PALETTES["Light"]))
    style = ttk.Style(root)
    if "clam" in style.theme_names():
        style.theme_use("clam")
    root.configure(bg=pal["bg"])
    root.option_add("*TCombobox*Listbox.font", fonts["base"])

    flat = {"lightcolor": pal["border"], "darkcolor": pal["border"], "bordercolor": pal["border"]}

    style.configure(".", background=pal["bg"], foreground=pal["text"], troughcolor=pal["trough"],
                    focuscolor=pal["accent"], selectbackground=pal["accent"],
                    selectforeground=pal["accent_text"], font=fonts["base"])  # fmt: skip
    style.configure("TFrame", background=pal["bg"])
    style.configure("Card.TFrame", background=pal["surface"])
    style.configure("TLabel", background=pal["bg"], foreground=pal["text"])
    style.configure("Card.TLabel", background=pal["surface"], foreground=pal["text"])
    style.configure("Muted.TLabel", background=pal["surface"], foreground=pal["muted"])
    style.configure("Title.TLabel", background=pal["surface"], foreground=pal["text"], font=fonts["title"])
    style.configure("Heading.TLabel", background=pal["surface"], foreground=pal["text"], font=fonts["bold"])
    style.configure("Status.TLabel", background=pal["bg"], foreground=pal["muted"], font=fonts["small"])

    style.configure("TSeparator", background=pal["border"])

    # Buttons: flat, with a clear hover and pressed state.
    style.configure("TButton", background=pal["button"], foreground=pal["text"], padding=(14, 6), relief="flat",
                    borderwidth=1, focusthickness=1, lightcolor=pal["button"], darkcolor=pal["button"],
                    bordercolor=pal["border"])  # fmt: skip
    style.map("TButton",
              background=[("disabled", pal["bg"]), ("pressed", pal["button_hover"]), ("active", pal["button_hover"])],
              foreground=[("disabled", pal["muted"])],
              bordercolor=[("focus", pal["accent"])])  # fmt: skip
    style.configure("Accent.TButton", background=pal["accent"], foreground=pal["accent_text"], font=fonts["bold"],
                    padding=(24, 9), lightcolor=pal["accent"], darkcolor=pal["accent"], bordercolor=pal["accent"])  # fmt: skip
    style.map("Accent.TButton",
              background=[("disabled", pal["trough"]), ("pressed", pal["accent_hover"]), ("active", pal["accent_hover"])],
              foreground=[("disabled", pal["muted"])],
              bordercolor=[("disabled", pal["trough"]), ("active", pal["accent_hover"])])  # fmt: skip
    style.configure("Small.TButton", padding=(10, 3))

    # Inputs.
    style.configure("TEntry", fieldbackground=pal["input_bg"], foreground=pal["text"], insertcolor=pal["text"],
                    padding=6, **flat)  # fmt: skip
    style.map("TEntry", bordercolor=[("focus", pal["accent"])], lightcolor=[("focus", pal["accent"])],
              darkcolor=[("focus", pal["accent"])])  # fmt: skip
    style.configure("TCombobox", fieldbackground=pal["input_bg"], background=pal["button"], foreground=pal["text"],
                    arrowcolor=pal["text"], padding=5, **flat)  # fmt: skip
    style.map("TCombobox",
              fieldbackground=[("readonly", pal["input_bg"]), ("disabled", pal["bg"])],
              foreground=[("disabled", pal["muted"]), ("readonly", pal["text"])],
              selectbackground=[("readonly", pal["input_bg"])], selectforeground=[("readonly", pal["text"])],
              arrowcolor=[("disabled", pal["muted"])], background=[("active", pal["button_hover"])],
              bordercolor=[("focus", pal["accent"])], lightcolor=[("focus", pal["accent"])],
              darkcolor=[("focus", pal["accent"])])  # fmt: skip
    style.configure("TSpinbox", fieldbackground=pal["input_bg"], foreground=pal["text"], arrowcolor=pal["text"],
                    background=pal["button"], padding=5, arrowsize=14, **flat)  # fmt: skip
    style.configure("TCheckbutton", background=pal["surface"], foreground=pal["text"], indicatorbackground=pal["input_bg"],
                    indicatorforeground=pal["input_bg"], upperbordercolor=pal["border"], lowerbordercolor=pal["border"],
                    indicatormargin=(0, 0, 6, 0), padding=3)  # fmt: skip
    style.map("TCheckbutton",
              indicatorbackground=[("selected", pal["accent"]), ("pressed", pal["accent_hover"])],
              indicatorforeground=[("selected", pal["accent_text"])],
              upperbordercolor=[("selected", pal["accent"])], lowerbordercolor=[("selected", pal["accent"])],
              background=[("active", pal["surface"])], foreground=[("disabled", pal["muted"])])  # fmt: skip

    style.configure("TLabelframe", background=pal["surface"], bordercolor=pal["border"], lightcolor=pal["border"],
                    darkcolor=pal["border"], relief="solid", borderwidth=1)  # fmt: skip
    style.configure("TLabelframe.Label", background=pal["surface"], foreground=pal["muted"], font=fonts["bold"])

    # Tabs.
    style.configure("TNotebook", background=pal["bg"], borderwidth=0, lightcolor=pal["bg"], darkcolor=pal["bg"],
                    bordercolor=pal["border"], tabmargins=(0, 0, 0, 0))  # fmt: skip
    style.configure("TNotebook.Tab", background=pal["bg"], foreground=pal["muted"], padding=(22, 9), borderwidth=0,
                    lightcolor=pal["bg"], darkcolor=pal["bg"], bordercolor=pal["bg"], font=fonts["base"])  # fmt: skip
    style.map("TNotebook.Tab",
              background=[("selected", pal["surface"]), ("active", pal["button"])],
              foreground=[("selected", pal["text"]), ("active", pal["text"])],
              lightcolor=[("selected", pal["surface"])], darkcolor=[("selected", pal["surface"])],
              bordercolor=[("selected", pal["border"])], expand=[("selected", [0, 0, 0, 0])])  # fmt: skip

    # Progress bars, one colour per job state.
    for tag, colour in (("Run", pal["accent"]), ("Ok", pal["ok"]), ("Err", pal["error"]), ("Idle", pal["muted"])):
        style.configure(f"{tag}.Horizontal.TProgressbar", background=colour, troughcolor=pal["trough"],
                        bordercolor=pal["trough"], lightcolor=colour, darkcolor=colour, thickness=8)  # fmt: skip

    style.configure("Vertical.TScrollbar", background=pal["button"], troughcolor=pal["surface"],
                    bordercolor=pal["surface"], lightcolor=pal["button"], darkcolor=pal["button"],
                    arrowcolor=pal["muted"], gripcount=0, arrowsize=13)  # fmt: skip
    style.map("Vertical.TScrollbar", background=[("active", pal["button_hover"]), ("pressed", pal["button_hover"])])
    style.configure("TPanedwindow", background=pal["bg"])
    style.configure("Sash", sashthickness=7, gripcount=0, background=pal["bg"])
    return pal


def style_popdown(combo: ttk.Combobox, pal: dict) -> None:
    """The drop-down list of a combobox is a plain Tk listbox that ttk styles do not reach."""
    try:
        popdown = str(combo.tk.call("ttk::combobox::PopdownWindow", str(combo)))
        combo.tk.call(
            f"{popdown}.f.l", "configure",
            "-background", pal["surface"], "-foreground", pal["text"],
            "-selectbackground", pal["accent"], "-selectforeground", pal["accent_text"],
            "-highlightthickness", 0, "-borderwidth", 0,
        )  # fmt: skip
    except tk.TclError:
        pass


def style_text(widget: tk.Text, pal: dict, font=None) -> None:
    widget.configure(background=pal["input_bg"], foreground=pal["text"], insertbackground=pal["text"],
                     selectbackground=pal["accent"], selectforeground=pal["accent_text"],
                     highlightthickness=1, highlightbackground=pal["border"], highlightcolor=pal["accent"],
                     borderwidth=0, relief="flat")  # fmt: skip
    if font is not None:
        widget.configure(font=font)
