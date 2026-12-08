"""Dark / light theme in the DABcast colours (GTK 3 CSS on top of the dark or light variant
of the system theme), chosen with the ☀ / ☾ button of the title bar (config key Theme).

Colours used by code (Pango markup, cell renderers) come from COLORS so the whole window
stays consistent; never hard-code black / white text there (unreadable on one of the themes).
COLORS is updated in place when the theme changes: modules keep their reference to it.
"""

from gi.repository import Gdk, Gtk

THEMES = ("dark", "light")

DARK = {
    "bg": "#111318",
    "bg_soft": "#0d0f14",
    "card": "#181b22",
    "surface2": "#1f232e",
    "surface3": "#262c3a",
    "text": "#d8dff0",
    "muted": "#8892b0",
    "faint": "#5c6680",
    "border": "#2a3045",
    "green": "#2ecc71",
    "green_dark": "#1e8449",
    "red": "#e74c3c",
    "orange": "#f39c12",
    "blue": "#3498db",
    "blue_dark": "#21618c",
    "accent": "#4fc3f7",
    "strong": "#ffffff",
}

LIGHT = {
    "bg": "#f3f5f9",
    "bg_soft": "#e8ecf3",
    "card": "#ffffff",
    "surface2": "#eef1f6",
    "surface3": "#dde3ed",
    "text": "#1c2333",
    "muted": "#5a6478",
    "faint": "#9aa3b5",
    "border": "#cfd6e3",
    "green": "#1e9e57",
    "green_dark": "#27ae60",
    "red": "#c0392b",
    "orange": "#d35400",
    "blue": "#2b7bbf",
    "blue_dark": "#3a83c4",
    "accent": "#1f78b4",
    "strong": "#0d1220",
}

COLORS = dict(DARK)
_state = {"provider": None, "mode": None}

CSS = """
window, .background {{ background-color: {bg}; color: {text}; }}
label {{ color: {text}; }}
label:disabled, checkbutton:disabled label {{ color: {faint}; }}

headerbar {{
  background: {bg_soft}; border-bottom: 1px solid {border}; box-shadow: none;
  min-height: 34px;
}}
headerbar .title {{ color: {text}; font-weight: 700; letter-spacing: 0.5px; }}

notebook {{ background-color: {bg}; border: none; }}
notebook > header {{ background-color: {bg_soft}; border-bottom: 1px solid {border}; }}
notebook > header tab {{ padding: 4px 16px; color: {muted}; border: none; background: none; }}
notebook > header tab:hover {{ color: {text}; }}
notebook > header tab:checked {{ color: {text}; box-shadow: inset 0 -3px {accent}; }}
notebook > header tab label {{ color: inherit; font-weight: 600; }}
notebook > stack {{ background-color: {bg}; }}

frame > border {{ border: 1px solid {border}; border-radius: 8px; background-color: {card}; }}
frame > label {{ color: {accent}; font-weight: 700; margin: 0 6px; }}

button {{
  background-image: none; background-color: {surface2}; color: {text};
  border: 1px solid {border}; border-radius: 6px; box-shadow: none; text-shadow: none;
  padding: 2px 10px;
}}
button:hover {{ background-color: {surface3}; }}
button:active, button:checked {{ background-color: {blue_dark}; }}
button:disabled {{ background-color: {bg_soft}; color: {faint}; border-color: {surface2}; }}
button:disabled label {{ color: {faint}; }}
button.suggested-action {{ background-color: {blue}; border-color: {blue}; color: #ffffff; }}
button.suggested-action:hover {{ background-color: #5dade2; }}
button.omp-start {{ background-color: {green_dark}; border-color: {green}; color: #ffffff; }}
button.omp-start:hover {{ background-color: #239b56; }}
button.omp-stop {{ background-color: #7b241c; border-color: {red}; color: #ffffff; }}
button.omp-stop:hover {{ background-color: #922b21; }}
button.omp-start:disabled, button.omp-stop:disabled {{
  background-color: {bg_soft}; border-color: {surface2}; color: {faint};
}}
headerbar button.titlebutton {{ background: none; border: none; }}

entry, spinbutton, combobox button.combo {{
  background-color: {bg_soft}; color: {text}; border: 1px solid {border};
  border-radius: 6px; box-shadow: none;
}}
entry:focus, spinbutton:focus {{ border-color: {blue}; }}
spinbutton button {{ background-color: transparent; border: none; border-left: 1px solid {border}; border-radius: 0; }}
entry selection {{ background-color: {blue_dark}; }}

checkbutton check, radiobutton radio {{
  background-color: {bg_soft}; border: 1px solid {border}; color: #ffffff;
}}
checkbutton check:checked, radiobutton radio:checked {{ background-color: {blue}; border-color: {blue}; }}

treeview.view {{ background-color: {card}; color: {text}; }}
treeview.view:hover {{ background-color: {surface2}; }}
treeview.view:selected {{ background-color: {blue_dark}; color: #ffffff; }}
treeview.view header button {{ background-color: {bg_soft}; border-radius: 0; }}
scrolledwindow {{ background-color: {card}; }}

scale trough {{ background-color: {surface3}; border: none; border-radius: 4px; min-height: 6px; }}
scale highlight {{ background-color: {accent}; border-radius: 4px; }}
scale slider {{ background-color: {text}; border: none; min-width: 14px; min-height: 14px; }}
scale:disabled slider {{ background-color: {faint}; }}

popover, popover.background {{ background-color: {surface2}; border: 1px solid {border}; }}
modelbutton {{ color: {text}; }}
modelbutton:hover {{ background-color: {surface3}; }}
tooltip, tooltip.background {{ background-color: {surface3}; color: {text}; border: 1px solid {border}; }}
messagedialog .dialog-action-area button {{ border-radius: 0; }}
separator {{ background-color: {border}; }}

label.omp-now-title {{ font-size: 13pt; font-weight: 700; color: {strong}; }}
button.omp-theme {{ padding: 2px 8px; font-size: 12pt; }}
label.omp-countdown {{ color: {muted}; font-family: monospace; }}
.omp-now-strip > border {{ border-color: {surface3}; background-color: {bg_soft}; }}
"""


def normalize_mode(mode):
    return mode if mode in THEMES else "dark"


def current_mode():
    return _state["mode"] or "dark"


def apply_theme(mode="dark"):
    mode = normalize_mode(mode)
    COLORS.clear()
    COLORS.update(DARK if mode == "dark" else LIGHT)
    settings = Gtk.Settings.get_default()
    if settings is not None:
        settings.set_property("gtk-application-prefer-dark-theme", mode == "dark")
    provider = _state["provider"]
    if provider is None:
        provider = Gtk.CssProvider()
        screen = Gdk.Screen.get_default()
        if screen is not None:
            Gtk.StyleContext.add_provider_for_screen(
                screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )
        _state["provider"] = provider
    provider.load_from_data(CSS.format(**COLORS).encode("utf-8"))
    _state["mode"] = mode
    return mode


def toggle_label(mode):
    # the button shows what a click gives
    return "☀" if normalize_mode(mode) == "dark" else "☾"


def toggle_tooltip(mode):
    return "Light theme" if normalize_mode(mode) == "dark" else "Dark theme"


def add_class(widget, *names):
    ctx = widget.get_style_context()
    for name in names:
        ctx.add_class(name)
