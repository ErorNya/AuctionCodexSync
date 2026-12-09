"""Small desktop front end. Tk owns the UI; one worker owns each sync operation.

The look is Auction Codex: a flat ink-black (Absolute Error) or bone-white (Porcelain) window, the
wordmark and the overall status on the right, and one list of settings rows between hairlines. The
widgets draw themselves on canvases in the palette (the old kit pictures in sync/assets are only used
for the app icon). The hand-drawn widgets keep the ttk-style state()/instate() calls.
"""

from __future__ import annotations

import math
import os
import pathlib
import queue
import sys
import threading
import time
import tkinter as tk
import webbrowser
from tkinter import filedialog, font as tkfont, messagebox, ttk

import addon_update
import autostart
import github_login
import single_instance
import smooth
import profiles
import self_update
import tray
from game_location import AmbiguousGame, GameNotFound, normalize_game

SOURCES = {'helper': '', 'gh': ' (GitHub CLI)', 'environment': ' (FF_GITHUB_TOKEN)', 'config': ' (config.json)'}

# The kit's images; PyInstaller unpacks them under sys._MEIPASS/assets.
ASSETS = pathlib.Path(getattr(sys, '_MEIPASS', pathlib.Path(__file__).resolve().parent))/'assets'

# The Auction Codex look: flat ink-black (Absolute Error) or bone-white (Porcelain) panels, hairlines in
# place of cards, one blue accent. The theme follows Windows' app mode unless FF_SYNC_THEME says
# "dark" or "light". The kit's rounded light-blue pictures (sync/assets) are no longer used: the
# widgets draw themselves, so they fit either palette.
PALETTES = {
    'dark': dict(
        TOP=(13, 13, 13), BOTTOM=(13, 13, 13), WAVE='#0D0D0D', WAVE2='#0D0D0D', CARD='#0D0D0D',
        CARD_LINE='#2A2A2E', SHADOW='#0D0D0D', DIVIDER='#2A2A2E', TEXT='#E9E7DF', NAVY='#FFFFFF',
        HINT='#9A9A94', MUTED='#9A9A94', FAINT='#6E6E6A', ACCENT='#5264FF', ACCENT_DARK='#2924EB',
        TILE='#1A1A1D', BUTTON='#1A1A1D', BUTTON_HOVER='#26262B', BUTTON_LINE='#3A3A40', TRACK_OFF='#3A3A40',
        DISABLED_FILL='#141416', DISABLED_LINE='#26262A', FIELD='#141416', FIELD_DISABLED='#101012',
        PILL='#26262B', TRACK_ON_DISABLED='#2A3070', TRACK_OFF_DISABLED='#26262A', KNOB='#FFFFFF',
        ON_ACCENT='#FFFFFF', OK='#4ADE80', WARN='#FFA040', ERROR='#FF4938'),
    'light': dict(
        TOP=(233, 231, 223), BOTTOM=(233, 231, 223), WAVE='#E9E7DF', WAVE2='#E9E7DF', CARD='#E9E7DF',
        CARD_LINE='#C9C6BB', SHADOW='#E9E7DF', DIVIDER='#C9C6BB', TEXT='#24252B', NAVY='#0D0D0D',
        HINT='#5E5E5A', MUTED='#5E5E5A', FAINT='#8A8A84', ACCENT='#2924EB', ACCENT_DARK='#1B17B8',
        TILE='#DAD7CC', BUTTON='#F3F1EB', BUTTON_HOVER='#FFFFFF', BUTTON_LINE='#B8B5AA', TRACK_OFF='#B8B5AA',
        DISABLED_FILL='#E2DFD6', DISABLED_LINE='#CFCCC2', FIELD='#F3F1EB', FIELD_DISABLED='#E2DFD6',
        PILL='#DAD7CC', TRACK_ON_DISABLED='#9EA3F0', TRACK_OFF_DISABLED='#D3D0C6', KNOB='#FFFFFF',
        ON_ACCENT='#FFFFFF', OK='#16A34A', WARN='#D97706', ERROR='#F34432'),
}


def system_theme():
    choice = os.environ.get('FF_SYNC_THEME', '').lower()
    if choice in PALETTES:
        return choice
    try:  # Windows: the app mode, 1 = light
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r'Software\Microsoft\Windows\CurrentVersion\Themes\Personalize') as key:
            return 'light' if winreg.QueryValueEx(key, 'AppsUseLightTheme')[0] else 'dark'
    except (ImportError, OSError):
        return 'dark'


THEME = system_theme()
_P = PALETTES[THEME]
TOP = _P['TOP']
BOTTOM = _P['BOTTOM']
WAVE = _P['WAVE']
WAVE2 = _P['WAVE2']
CARD = _P['CARD']
CARD_LINE = _P['CARD_LINE']
SHADOW = _P['SHADOW']
DIVIDER = _P['DIVIDER']
TEXT = _P['TEXT']
NAVY = _P['NAVY']
HINT = _P['HINT']
MUTED = _P['MUTED']
FAINT = _P['FAINT']
ACCENT = _P['ACCENT']
ACCENT_DARK = _P['ACCENT_DARK']
TILE = _P['TILE']
BUTTON = _P['BUTTON']
BUTTON_HOVER = _P['BUTTON_HOVER']
BUTTON_LINE = _P['BUTTON_LINE']
TRACK_OFF = _P['TRACK_OFF']
DISABLED_FILL = _P['DISABLED_FILL']
DISABLED_LINE = _P['DISABLED_LINE']
FIELD = _P['FIELD']
FIELD_DISABLED = _P['FIELD_DISABLED']
PILL = _P['PILL']
TRACK_ON_DISABLED = _P['TRACK_ON_DISABLED']
TRACK_OFF_DISABLED = _P['TRACK_OFF_DISABLED']
KNOB = _P['KNOB']
ON_ACCENT = _P['ON_ACCENT']
OK = _P['OK']
WARN = _P['WARN']
ERROR = _P['ERROR']
DISCORD = 'https://discord.gg/6MqMFwWHwx'  # the addon's community
SUBTITLE = 'Community prices and updates for WoW Forever'
BRAND = 'Auction Codex'
TONES = {'ok': OK, 'busy': ACCENT, 'warn': WARN, 'error': ERROR, 'idle': FAINT}


WORDMARK = 'AUCTION CODEX / SYNC'


def spaced(text):
    """Capitals with a hair of room between the letters, as in the concept's taglines."""
    return '\u200a'.join(text)


def hexcolor(rgb):
    return '#%02X%02X%02X' % tuple(int(round(c)) for c in rgb)


def blend(a, b, t):
    return tuple(a[i] + (b[i] - a[i]) * t for i in range(3))


class Scale:
    """Pixel sizes of the mock-up (at 96 dpi) for this screen."""

    def __init__(self, root):
        self.k = max(1.0, root.winfo_fpixels('1i') / 96.0)

    def __call__(self, n):
        return int(round(n * self.k))


class Images:
    """The kit's PNGs at the density nearest this screen's scale, loaded once each.

    Tk cannot resample images, so the kit is kept at each common Windows scale: 1x-4x as delivered,
    1.25x/1.5x/1.75x/2.5x reduced from 4x. get() returns None when an image is missing or Tk cannot
    read it, so callers draw instead.
    """

    DENSITIES = (1, 1.25, 1.5, 1.75, 2, 2.5, 3, 4)

    def __init__(self, root, scale, folder=ASSETS):
        self.root, self.folder = root, folder
        self.density = min(self.DENSITIES, key=lambda d: (abs(d - scale.k), -d))
        self.cache = {}

    def get(self, name, density=None):
        if name != 'app-icon':
            return None  # drawn by hand, in the palette
        key = (name, density or self.density)
        if key not in self.cache:
            path = self.folder/f'{key[1]:g}x'/f'{name}.png'
            try:
                self.cache[key] = tk.PhotoImage(master=self.root, file=str(path)) if path.is_file() else None
            except tk.TclError:
                self.cache[key] = None
        return self.cache[key]

    def stretched(self, name, width):
        """A button background widened to `width`: both rounded ends kept, the middle column repeated."""
        key = (name, 'w', width)
        if key in self.cache:
            return self.cache[key]
        src = self.get(name)
        result = None
        if src is not None:
            sw, h = src.width(), src.height()
            cap = min(int(12 * self.density), sw // 2 - 1)
            width = max(width, 2 * cap + 1)
            result = tk.PhotoImage(master=self.root, width=width, height=h)
            copy = lambda *a: result.tk.call(result, 'copy', src, *a)  # noqa: E731 (tk's region copy)
            copy('-from', 0, 0, cap, h, '-to', 0, 0)
            copy('-from', cap, 0, cap + 1, h, '-to', cap, 0, width - cap, h)
            copy('-from', sw - cap, 0, sw, h, '-to', width - cap, 0)
        self.cache[key] = result
        return result


def window_icons(root, images):
    """Keep Tk on its PNG path: Tk 8.6's ICO reader expects DIB frames, not PNG frames."""
    icons = tuple(i for i in (images.get('app-icon', 1), images.get('app-icon', 2)) if i is not None)
    if not icons:
        icons = (app_icon_image(root, 32),)
    root.iconphoto(True, *icons)
    return icons


_FONTS = {}


def measure(font, text):
    """Width of `text` in `font`. Font objects are made once each: making one for every redraw (a
    button on each mouse move, the status on each change) was a large part of the window's work."""
    key = tuple(font) if isinstance(font, (list, tuple)) else font
    f = _FONTS.get(key)
    if f is not None:
        try:
            return f.measure(text)
        except tk.TclError:  # made for a window that is gone (a new Tk root since)
            pass
    f = _FONTS[key] = tkfont.Font(font=font)
    return f.measure(text)


def fonts(root):
    families = set(tkfont.families(root))
    base = 'Segoe UI' if 'Segoe UI' in families else 'TkDefaultFont'
    return {
        'title': (base, 17, 'bold'),
        'subtitle': (base, 9),
        'status': (base, 10),
        'label': (base, 9, 'bold'),
        'join': (base, 11, 'bold'),
        'body': (base, 10),
        'hint': (base, 9),
        'button': (base, 10),
        'switch': (base, 10),
        'foot': (base, 9),
        'code': ('Consolas', 18, 'bold'),
        'log': ('Consolas', 9),
    }


def rounded(canvas, x1, y1, x2, y2, r, fill='', outline='', width=1, tags=()):
    """A rounded rectangle, with smooth corners on a canvas."""
    smooth.draw(canvas, (x1, y1, x2, y2), lambda c: _rounded(c, x1, y1, x2, y2, r, fill, outline, width, tags), tags)


def _rounded(canvas, x1, y1, x2, y2, r, fill, outline, width, tags):
    """A filled body from true quarter circles, then its outline if any."""
    r = max(0.0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    d = 2 * r
    if fill:
        canvas.create_rectangle(x1 + r, y1, x2 - r, y2, fill=fill, outline='', tags=tags)
        canvas.create_rectangle(x1, y1 + r, x2, y2 - r, fill=fill, outline='', tags=tags)
        for ax, ay in ((x1, y1), (x2 - d, y1), (x1, y2 - d), (x2 - d, y2 - d)):
            canvas.create_oval(ax, ay, ax + d, ay + d, fill=fill, outline='', tags=tags)
    if outline and outline != fill:
        for ax, ay, start in ((x1, y1, 90), (x2 - d, y1, 0), (x1, y2 - d, 180), (x2 - d, y2 - d, 270)):
            canvas.create_arc(ax, ay, ax + d, ay + d, start=start, extent=90, style='arc', outline=outline,
                              width=width, tags=tags)
        for a, b, c, e in ((x1 + r, y1, x2 - r, y1), (x1 + r, y2, x2 - r, y2), (x1, y1 + r, x1, y2 - r),
                           (x2, y1 + r, x2, y2 - r)):
            canvas.create_line(a, b, c, e, fill=outline, width=width, tags=tags)


# --- Icons: drawn around (cx, cy) in a box of size s ---------------------------------------------------

def icon(canvas, name, cx, cy, s, color, bg=TILE):
    box = (cx - s * 0.6, cy - s * 0.6, cx + s * 0.6, cy + s * 0.6)
    smooth.draw(canvas, box, lambda c: _icon(c, name, cx, cy, s, color, bg))


def _icon(canvas, name, cx, cy, s, color, bg):
    w = max(1.5, s / 13)
    u = s / 24.0

    def P(x, y):
        return cx + (x - 12) * u, cy + (y - 12) * u

    if name == 'game':
        body = [P(7, 6.5), P(17, 6.5), P(20, 7.5), P(21.6, 11.5), P(22.2, 16.5), P(20.6, 18.8), P(18, 18.2),
                P(16, 15.4), P(8, 15.4), P(6, 18.2), P(3.4, 18.8), P(1.8, 16.5), P(2.4, 11.5), P(4, 7.5)]
        canvas.create_polygon([c for p in body for c in p], smooth=True, splinesteps=12, outline=color, fill=bg,
                              width=w)
        canvas.create_line(*P(7.5, 9.2), *P(7.5, 13.6), fill=color, width=w, capstyle='round')
        canvas.create_line(*P(5.3, 11.4), *P(9.7, 11.4), fill=color, width=w, capstyle='round')
        for x, y in ((15.8, 10.2), (18, 12.4)):
            canvas.create_oval(*P(x - 1.1, y - 1.1), *P(x + 1.1, y + 1.1), fill=color, outline=color)
    elif name == 'github':
        canvas.create_oval(*P(2, 2), *P(22, 22), fill=color, outline=color)
        # the cat: head with ears, a narrow body down to the bottom edge
        head = [P(7, 9.4), P(6.6, 6.2), P(9.2, 7.5), P(12, 7.1), P(14.8, 7.5), P(17.4, 6.2), P(17, 9.4),
                P(17.8, 11.4), P(16.6, 14.2), P(14.2, 15.2), P(14.5, 21.5), P(9.5, 21.5), P(9.8, 15.2),
                P(7.4, 14.2), P(6.2, 11.4)]
        canvas.create_polygon([c for p in head for c in p], smooth=True, splinesteps=12, fill=bg, outline=bg)
        canvas.create_line(*P(9.8, 17.2), *P(7.6, 16.6), *P(6.6, 15.6), fill=bg, width=w * 0.9, smooth=True)
    elif name == 'share':
        a, b, c = P(17.5, 5.5), P(6.5, 12), P(17.5, 18.5)
        canvas.create_line(*a, *b, fill=color, width=w)
        canvas.create_line(*b, *c, fill=color, width=w)
        for x, y in (a, b, c):
            canvas.create_oval(x - 3 * u, y - 3 * u, x + 3 * u, y + 3 * u, outline=color, fill=bg, width=w)
    elif name == 'puzzle':
        body = [P(4, 8), P(8.5, 8), P(8.5, 6.6), P(9, 5), P(10.5, 4), P(12, 4), P(13.5, 5), P(14, 6.6),
                P(14, 8), P(18, 8), P(18, 12), P(19.4, 12), P(21, 12.6), P(21.6, 14.2), P(21, 15.8),
                P(19.4, 16.4), P(18, 16.4), P(18, 20.5), P(13.6, 20.5), P(13.6, 19), P(12.8, 17.6), P(11, 17.2),
                P(9.2, 17.6), P(8.4, 19), P(8.4, 20.5), P(4, 20.5)]
        canvas.create_polygon([c for p in body for c in p], outline=color, fill=bg, width=w, joinstyle='round')
    elif name == 'database':
        canvas.create_oval(*P(4.5, 3.5), *P(19.5, 8.5), outline=color, width=w)
        canvas.create_line(*P(4.5, 6), *P(4.5, 18), fill=color, width=w)
        canvas.create_line(*P(19.5, 6), *P(19.5, 18), fill=color, width=w)
        for y in (12, 18):
            canvas.create_arc(*P(4.5, y - 2.5), *P(19.5, y + 2.5), start=180, extent=180, style='arc',
                              outline=color, width=w)
    elif name == 'info':
        canvas.create_oval(*P(2.5, 2.5), *P(21.5, 21.5), outline=color, width=w)
        canvas.create_line(*P(12, 10.5), *P(12, 17), fill=color, width=w * 1.2, capstyle='round')
        canvas.create_oval(*P(11, 6.4), *P(13, 8.4), fill=color, outline=color)
    elif name == 'update':
        # two arrows chasing each other round a circle
        for start in (20, 200):
            pts = []
            for i in range(9):
                a = math.radians(start + 130 * i / 8)
                pts += [cx + 7.5 * u * math.cos(a), cy - 7.5 * u * math.sin(a)]
            canvas.create_line(*pts, fill=color, width=w, smooth=True, capstyle='round', arrow='last',
                               arrowshape=(4 * u, 4.5 * u, 2.6 * u))
    elif name == 'caret':
        canvas.create_line(*P(6, 9), *P(12, 15), *P(18, 9), fill=color, width=w * 1.2, capstyle='round',
                           joinstyle='round')
    elif name == 'chevron':
        canvas.create_line(*P(9, 5), *P(16, 12), *P(9, 19), fill=color, width=w * 1.2, capstyle='round',
                           joinstyle='round')
    elif name == 'check':
        canvas.create_oval(*P(2.5, 2.5), *P(21.5, 21.5), fill=color, outline=color)
        canvas.create_line(*P(7.5, 12.5), *P(10.5, 15.5), *P(16.5, 9), fill='#FFFFFF', width=w * 1.3,
                           capstyle='round', joinstyle='round')
    elif name == 'alert':
        canvas.create_oval(*P(2.5, 2.5), *P(21.5, 21.5), fill=color, outline=color)
        canvas.create_line(*P(12, 7), *P(12, 13.5), fill='#FFFFFF', width=w * 1.3, capstyle='round')
        canvas.create_oval(*P(11, 16), *P(13, 18), fill='#FFFFFF', outline='#FFFFFF')
    elif name == 'ring':
        canvas.create_oval(*P(4, 4), *P(20, 20), outline=color, width=w * 1.3)
        canvas.create_arc(*P(4, 4), *P(20, 20), start=90, extent=110, style='arc', outline=bg, width=w * 1.6)
    elif name == 'feather':
        # a white quill leaning right: a broad vane, a blue spine, a white stem
        vane = [P(21, 1.8), P(14, 3.6), P(9, 7.6), P(6.2, 12.6), P(5.4, 18.4), P(9.6, 16.8), P(14.6, 13.8),
                P(18.4, 9.4), P(20.6, 4.8)]
        canvas.create_polygon([c for p in vane for c in p], smooth=True, splinesteps=16, fill='#FFFFFF',
                              outline='#FFFFFF')
        canvas.create_line(*P(19.6, 3.4), *P(12.5, 10.5), *P(6.4, 17.6), fill=color, width=w * 0.8, smooth=True,
                           capstyle='round')
        canvas.create_line(*P(6.8, 17.2), *P(3, 21.6), fill='#FFFFFF', width=w * 1.3, capstyle='round')


def app_icon_image(root, size=32):
    """The window icon: a blue rounded square with a white quill, rasterised pixel by pixel."""
    img = tk.PhotoImage(width=size, height=size)
    r = size * 0.22
    rows = []
    for y in range(size):
        row = []
        for x in range(size):
            px, py = x + 0.5, y + 0.5
            dx = max(r - px, 0, px - (size - r))
            dy = max(r - py, 0, py - (size - r))
            if dx * dx + dy * dy > r * r:
                row.append('#F6F9FE')  # PhotoImage.put has no transparency: the window's colour
                continue
            colour = hexcolor(blend((54, 135, 255), (24, 92, 214), (px + py) / (2 * size)))
            # the quill: a leaf along the diagonal, as an ellipse in rotated coordinates
            u, v = (px - size * 0.52) / size, (py - size * 0.48) / size
            a = math.radians(45)
            ru, rv = u * math.cos(a) - v * math.sin(a), u * math.sin(a) + v * math.cos(a)
            if (rv / 0.36) ** 2 + (ru / 0.13) ** 2 <= 1 and rv < 0.32:
                colour = '#FFFFFF'
            row.append(colour)
        rows.append('{' + ' '.join(row) + '}')
    img.put(' '.join(rows))
    return img


# --- Hand-drawn widgets ---------------------------------------------------------------------------

class Widget:
    """The ttk-style state()/instate() pair for the hand-drawn widgets (only "disabled")."""

    disabled = False

    def state(self, flags=None):
        if flags:
            for flag in flags:
                if flag == 'disabled':
                    self.disabled = True
                elif flag == '!disabled':
                    self.disabled = False
            self.redraw()
        return ('disabled',) if self.disabled else ()

    def instate(self, flags):
        return all(self.disabled if f == 'disabled' else not self.disabled for f in flags if f in ('disabled', '!disabled'))


class RoundButton(Widget, tk.Canvas):
    """A rounded button: light blue fill, blue outline; "accent" text is blue (Change)."""

    def __init__(self, master, text, command, font, scale, accent=False, bg=CARD, width=None, images=None,
                 primary=False):
        self.text, self.command, self.font, self.accent, self.s = text, command, font, accent, scale
        self.primary = primary
        self.images = images
        self.hover = self.pressed = False
        self.fixed = width
        tk.Canvas.__init__(self, master, bg=bg, highlightthickness=0, bd=0, cursor='hand2')
        self.bind('<Enter>', lambda _: self.set_hover(True))
        self.bind('<Leave>', lambda _: self.set_hover(False))
        self.bind('<ButtonPress-1>', self.press)
        self.bind('<ButtonRelease-1>', self.click)
        self.redraw()

    def set_hover(self, value):
        self.hover = value
        if not value:
            self.pressed = False
        self.redraw()

    def press(self, _event=None):
        self.pressed = not self.disabled
        self.redraw()

    def click(self, event=None):
        """A mouse release counts only over the button that was pressed; a direct call always does."""
        was_pressed, self.pressed = self.pressed, False
        self.redraw()
        if (event is None or (was_pressed and self.hover)) and not self.disabled and self.command:
            self.command()

    def configure(self, cnf=None, **kw):
        if 'text' in kw:
            self.text = kw.pop('text')
            self.redraw()
        if kw or cnf:
            return tk.Canvas.configure(self, cnf, **kw)

    config = configure

    def cget(self, key):
        return self.text if key == 'text' else tk.Canvas.cget(self, key)

    def redraw(self):
        s = self.s
        shown = spaced(self.text.upper())
        w = max(self.fixed or s(106), measure(self.font, shown) + s(36))
        state = 'disabled' if self.disabled else 'pressed' if self.pressed else 'hover' if self.hover else 'default'
        image = self.images.stretched(f'button-{state}', w) if self.images else None
        h = image.height() if image else s(32)
        tk.Canvas.configure(self, width=w, height=h)
        self.delete('all')
        if image:
            self.create_image(0, 0, image=image, anchor='nw')
        else:
            if self.disabled:
                fill, line = DISABLED_FILL, DISABLED_LINE
            elif self.primary:
                fill = line = ACCENT_DARK if self.hover else ACCENT
            else:
                fill = BUTTON_HOVER if self.hover else BUTTON
                line = ACCENT if self.hover else TEXT
            rounded(self, 1, 1, w - 1, h - 1, s(1), fill=fill, outline=line, width=1)
        colour = FAINT if self.disabled else ON_ACCENT if self.primary else ACCENT if self.accent else TEXT
        self.create_text(w / 2, h / 2, text=shown, font=self.font, fill=colour)
        tk.Canvas.configure(self, cursor='arrow' if self.disabled else 'hand2')


class Switch(Widget, tk.Frame):
    """A pill switch with its label, bound to a BooleanVar."""

    def __init__(self, master, text, variable, command, font, scale, bg=CARD, images=None):
        tk.Frame.__init__(self, master, bg=bg)
        self.variable, self.command, self.s, self.images = variable, command, scale, images
        self.hover = self.pressed = False
        sample = images.get('switch-off-default') if images else None
        self.W, self.H = (sample.width(), sample.height()) if sample else (scale(40), scale(21))
        self.canvas = tk.Canvas(self, width=self.W, height=self.H, bg=bg, highlightthickness=0, bd=0, cursor='hand2')
        self.canvas.pack(side='left')
        self.label = tk.Label(self, text=spaced(text.upper()), bg=bg, fg=TEXT, font=(font[0], 8, 'bold'),
                              cursor='hand2', padx=scale(10))
        self.label.pack(side='left')
        for widget in (self.canvas, self.label):
            widget.bind('<ButtonPress-1>', self.press)
            widget.bind('<ButtonRelease-1>', self.toggle)
            widget.bind('<Enter>', lambda _: self.set_hover(True))
            widget.bind('<Leave>', lambda _: self.set_hover(False))
        variable.trace_add('write', lambda *_: self.redraw())
        self.redraw()

    def set_hover(self, value):
        self.hover = value
        self.redraw()

    def press(self, _event=None):
        self.pressed = not self.disabled
        self.redraw()

    def toggle(self, _event=None):
        self.pressed = False
        if self.disabled:
            self.redraw()
            return
        self.variable.set(not self.variable.get())
        if self.command:
            self.command()

    def redraw(self):
        on = bool(self.variable.get())
        c, w, h = self.canvas, self.W, self.H
        c.delete('all')
        state = 'disabled' if self.disabled else 'pressed' if self.pressed else 'hover' if self.hover else 'default'
        image = self.images.get(f'switch-{"on" if on else "off"}-{state}') if self.images else None
        if image:
            c.create_image(0, 0, image=image, anchor='nw')
        else:
            track = ((TRACK_ON_DISABLED if on else TRACK_OFF_DISABLED) if self.disabled else (ACCENT if on else TRACK_OFF))
            rounded(c, 0, 0, w, h, h / 2, fill=track, outline=track)
            knob = h - self.s(5)
            x = w - knob - self.s(2.5) if on else self.s(2.5)
            c.create_oval(x, self.s(2.5), x + knob, self.s(2.5) + knob, fill=KNOB, outline=KNOB)
        self.label.configure(fg=FAINT if self.disabled else TEXT)
        cursor = 'arrow' if self.disabled else 'hand2'
        c.configure(cursor=cursor)
        self.label.configure(cursor=cursor)


class Picker(Widget, tk.Canvas):
    """A rounded field with a caret, on one line: the choice, a grey detail (the folder, shortened in
    the middle to fit) and a small count badge. A click calls `open(self)`, which posts a menu under it."""

    def __init__(self, master, font, detail_font, scale, open, bg=CARD):
        self.text, self.detail, self.badge = '', '', ''
        self.font, self.detail_font, self.s, self.open = font, detail_font, scale, open
        self.hover = False
        tk.Canvas.__init__(self, master, bg=bg, highlightthickness=0, bd=0, height=scale(34), cursor='hand2')
        self.bind('<Enter>', lambda _: self.set_hover(True))
        self.bind('<Leave>', lambda _: self.set_hover(False))
        self.bind('<ButtonRelease-1>', lambda _: not self.disabled and self.open(self))
        self.bind('<Configure>', lambda _: self.redraw())

    def set_hover(self, value):
        self.hover = value
        self.redraw()

    def set(self, text, detail='', badge=''):
        self.text, self.detail, self.badge = text, detail, badge
        self.redraw()

    def redraw(self):
        s, w, h = self.s, max(self.winfo_width(), self.s(200)), self.s(34)
        self.delete('all')
        line = DISABLED_LINE if self.disabled else ACCENT if self.hover else BUTTON_LINE
        rounded(self, 1, 1, w - 1, h - 1, s(1), fill=FIELD if not self.disabled else FIELD_DISABLED, outline=line)
        icon(self, 'caret', w - s(18), h / 2, s(16), FAINT if self.disabled else ACCENT)
        right = w - s(34)
        if self.badge:
            bw = measure(self.detail_font, self.badge) + s(16)
            rounded(self, right - bw, h / 2 - s(10), right, h / 2 + s(10), s(10), fill=PILL)
            self.create_text(right - bw / 2, h / 2, text=self.badge, font=self.detail_font,
                             fill=FAINT if self.disabled else ACCENT)
            right -= bw + s(10)
        x = s(12)
        self.create_text(x, h / 2, text=fit(self.font, self.text, right - x), font=self.font,
                         fill=FAINT if self.disabled else TEXT, anchor='w')
        x += measure(self.font, self.text) + s(10)
        if self.detail and right - x > s(60):
            self.create_text(x, h / 2, text=fit(self.detail_font, self.detail, right - x), font=self.detail_font,
                             fill=FAINT, anchor='w')
        tk.Canvas.configure(self, cursor='arrow' if self.disabled else 'hand2')


class LinkButton(Widget, tk.Label):
    def __init__(self, master, text, command, font, bg):
        tk.Label.__init__(self, master, text=spaced(text.upper()), font=(font[0], 8, 'bold'), bg=bg, fg=ACCENT,
                          cursor='hand2', bd=0)
        self.command = command
        self.bind('<ButtonRelease-1>', lambda _: (not self.disabled and self.command and self.command()))
        self.bind('<Enter>', lambda _: self.configure(fg=ACCENT_DARK if not self.disabled else FAINT))
        self.bind('<Leave>', lambda _: self.redraw())

    def configure(self, cnf=None, **kw):
        if 'text' in kw:
            kw['text'] = spaced(str(kw['text']).upper())
        return tk.Label.configure(self, cnf, **kw)

    config = configure

    def redraw(self):
        self.configure(fg=FAINT if self.disabled else ACCENT, cursor='arrow' if self.disabled else 'hand2')


class DiscordBanner(tk.Canvas):
    """The way to the community, in Discord's colour: a speech bubble, what is there and a Join
    button. The whole strip is the link."""

    HEIGHT = 58
    COLOUR, HOVER = ACCENT, ACCENT_DARK
    SOFT = '#DADEFF'  # the second line on the colour
    TITLE = 'Join our Discord'
    TEXT_LINE = 'Questions, trading tips and bug reports'

    def __init__(self, master, command, fonts, s, bg):
        super().__init__(master, height=s(self.HEIGHT), bg=bg, highlightthickness=0, bd=0, cursor='hand2')
        self.command, self.f, self.s, self.hover = command, fonts, s, False
        self.bind('<ButtonRelease-1>', lambda _: self.command())
        self.bind('<Enter>', lambda _: self.set_hover(True))
        self.bind('<Leave>', lambda _: self.set_hover(False))
        self.bind('<Configure>', lambda _: self.draw())

    def set_hover(self, value):
        self.hover = value
        self.draw()

    def draw(self):
        s, f = self.s, self.f
        w, h = self.winfo_width(), s(self.HEIGHT)
        self.delete('all')
        if w <= 1:
            return
        dark = THEME == 'dark'
        colour = self.HOVER if self.hover else self.COLOUR
        # Dark: an ink strip with a blue outline; porcelain: a solid blue strip.
        plate = (TILE if self.hover else CARD) if dark else colour
        rounded(self, 0, 0, w - 1, h - 1, s(1), fill=plate, outline=ACCENT, width=1)
        head, sub_line = (TEXT, HINT) if dark else ('#FFFFFF', self.SOFT)
        # a speech bubble with three dots
        x, y = s(16), s(15)

        def bubble(c):
            _rounded(c, x, y, x + s(32), y + s(23), s(9), '#FFFFFF', '', 1, ())
            c.create_polygon(x + s(7), y + s(20), x + s(7), y + s(30), x + s(17), y + s(22), fill='#FFFFFF',
                             outline='')
            for i in range(3):
                cx, cy, r = x + s(9 + 7 * i), y + s(11.5), s(2.2)
                c.create_oval(cx - r, cy - r, cx + r, cy + r, fill=plate, outline='')
        smooth.draw(self, (x, y, x + s(32), y + s(30)), bubble)
        tx = x + s(46)
        self.create_text(tx, s(19), text=spaced(self.TITLE.upper()), font=f['join'], fill=head, anchor='w')
        self.create_text(tx, s(39), text=spaced(self.TEXT_LINE.upper()), font=f['hint'], fill=sub_line, anchor='w')
        bw, bh = measure(f['join'], 'Join') + s(40), s(32)
        bx, by = w - bw - s(14), (h - bh) / 2
        button, ink = (colour, '#FFFFFF') if dark else (self.SOFT if self.hover else '#FFFFFF', ACCENT)
        rounded(self, bx, by, bx + bw, by + bh, s(1), fill=button)
        self.create_text(bx + bw / 2, by + bh / 2, text=spaced('JOIN'), font=f['join'], fill=ink)


class ActivityBar(tk.Canvas):
    """A thin moving bar while something runs; empty otherwise."""

    SPEED = 320  # pixels a second
    FRAME = 16  # ms: about 60 frames a second

    def __init__(self, master, bg):
        super().__init__(master, height=3, bg=bg, highlightthickness=0, bd=0)
        self.running, self.bar, self.began, self.job = False, None, 0.0, None

    def start(self):
        if not self.running:
            self.running = True
            self.began = time.perf_counter()
            self.bar = self.create_rectangle(-160, 0, 0, 3, fill=ACCENT, outline='')
            self.tick()

    def stop(self):
        self.running = False
        if self.job:
            self.after_cancel(self.job)
            self.job = None
        self.delete('all')
        self.bar = None

    def tick(self):
        self.job = None
        if not self.running:
            return
        # Placed by the time gone, not moved a step per frame: a late frame does not slow the bar.
        # Hidden (closed to the tray): nothing to draw, look again later.
        if self.winfo_ismapped():
            span = max(self.winfo_width(), 1) + 160
            x = (time.perf_counter() - self.began) * self.SPEED % span
            self.coords(self.bar, x - 160, 0, x, 3)
            self.job = self.after(self.FRAME, self.tick)
        else:
            self.job = self.after(250, self.tick)


def tray_icons(folder=ASSETS):
    """The tray icon's image files, best first (the kit has no app-icon.png at its root)."""
    return [folder/'app-icon.ico', folder/'2x'/'app-icon.png', folder/'1x'/'app-icon.png']


def community_lines(lines):
    """The exchange's lines for the window."""
    return '\n'.join(lines)


def fit(font, text: str, width: int) -> str:
    """`text` cut in the middle ("C:\\…\\World of Warcraft\\_retail_") until it fits `width` in `font`:
    the start says the drive, the end says which client."""
    if measure(font, text) <= width:
        return text
    head, tail = text[:3], text[3:]
    while tail and measure(font, head + '…' + tail) > width:
        tail = tail[1:]
    return head + '…' + tail


def shorten(path: str, limit: int = 46) -> str:
    return path if len(path) <= limit else path[:16] + '…' + path[-(limit - 17):]


class SyncWindow:
    instance = None  # launch(): another start asks it to show this window
    failures = 0

    def __init__(self, root, args, config, folder, core):
        self.root, self.args, self.config, self.folder, self.core = root, args, config, folder, core
        self.events = queue.Queue()
        if profiles.migrate(config):  # a single "game" becomes the first of the installations
            try:
                core.save_json(folder/'config.json', config)
            except OSError:
                pass
        self.helper_release = None  # a newer Auction Codex Sync for this channel
        self.helper_text = tk.StringVar(value='')
        self.helper_running = self.helper_cancel = False
        self.game = self.session = None
        self.busy = self.closing = False
        self.next_check = 0.0
        self.account = None  # (login, source) once signed in to GitHub
        self.login_running = self.login_cancel = False
        self.account_text = tk.StringVar(value='Checking the GitHub sign-in…')
        self.updating = False
        self.next_update = 0.0
        self.addon_release = None  # a newer release found and not installed
        self.addon_text = tk.StringVar(value='Checking for updates…')
        self.update_auto = tk.BooleanVar(value=config.get('update_addon', True))
        self.beta = tk.BooleanVar(value=config.get('beta', False))
        self.auto = tk.BooleanVar(value=not args.paused and config.get('automatic', True))
        self.share = tk.BooleanVar(value=not args.download_only and (args.upload or bool(config.get('upload', False))))
        self.status = tk.StringVar(value='Finding your WoW installation…')
        self.last_sync = tk.StringVar(value='Not synced yet')
        self.path_text = tk.StringVar(value='')
        self.share_hint = tk.StringVar()
        self.code_text = tk.StringVar()
        self.log_open = False
        self.tone_name = 'idle'
        # On unless the player switched it off (a saved False is kept).
        self.tray_on = tk.BooleanVar(value=bool(config.get('tray', True)))
        self.tray = tray.Tray(tray_icons(), lambda what: self.events.put(('tray', what)))
        self.quitting = False  # Quit from the tray: the window closes for good
        self.spin_angle, self.spinning = 90, False
        self.layout_pending = False
        self.drawn_size = self.header_width = None
        s = self.s = Scale(root)
        f = self.f = fonts(root)
        img = self.img = Images(root, s)

        root.title(f'{BRAND} Sync')
        root.configure(bg=hexcolor(BOTTOM))
        root.protocol('WM_DELETE_WINDOW', self.close)
        try:
            self.icon_images = window_icons(root, img)
            self.icon_image = self.icon_images[0]
        except tk.TclError:
            pass
        self.width = s(560)
        root.geometry(f'{self.width}x{s(560)}')
        root.minsize(s(520), s(400))

        # The background: gradient and waves; the header and the card are drawn on it.
        self.bg = tk.Canvas(root, highlightthickness=0, bd=0)
        self.bg.pack(fill='both', expand=True)
        self.bg.bind('<Configure>', lambda _: self.request_layout())

        self.progress = ActivityBar(self.bg, hexcolor(TOP))
        self.progress_item = self.bg.create_window(0, 0, anchor='nw', window=self.progress)

        # The card's content: a white frame inside the rounded card, one section after another.
        self.inner = tk.Frame(self.bg, bg=CARD)
        self.inner_item = self.bg.create_window(0, 0, anchor='nw', window=self.inner)
        self.last_row = False
        self.inner.bind('<Configure>', lambda _: self.request_layout())
        self.row_count = 0
        wrap = s(330)

        # Game: one picker for every installation (each its own profile: market, state, addon backups).
        game = self.row('game', 'Game')
        self.candidates = []  # several installations found and none chosen yet
        self.picker = Picker(game, f['body'], f['hint'], s, self.open_game_menu)
        self.picker.pack(fill='x')
        self.picker.set('Looking for WoW Forever…')
        self.hint(game, self.path_text, wrap)
        self.game_menu = tk.Menu(root, tearoff=0, font=f['body'])

        # Sharing: the GitHub account and the switch that needs it.
        sharing = self.row('share', 'Sharing')
        self.login_button = RoundButton(self.actions, 'Sign in with GitHub', self.sign_in_or_out, f['button'], s,
                                        width=s(150), images=img)
        self.login_button.pack(side='right')
        tk.Label(sharing, textvariable=self.account_text, font=f['body'], bg=CARD, fg=TEXT, anchor='w').pack(anchor='w')
        self.code_box = tk.Frame(sharing, bg=TILE, padx=s(14), pady=s(8))
        tk.Label(self.code_box, textvariable=self.code_text, font=f['code'], bg=TILE, fg=ACCENT).pack(anchor='w')
        tk.Label(self.code_box, text='Copied. Paste it on the page that opened and approve Auction Codex Sync.',
                 font=f['hint'], bg=TILE, fg=HINT, justify='left', wraplength=wrap - s(28)).pack(anchor='w')
        self.share_button = Switch(sharing, 'Share my full scans', self.share, self.options_changed, f['switch'], s,
                                   images=img)
        self.share_button.pack(anchor='w', pady=(s(8), 0))
        self.hint(sharing, self.share_hint, wrap)

        # Updater: the addon and this app, side by side, and how they are kept current.
        updater = self.row('update', 'Updater')
        self.update_button = RoundButton(self.actions, 'Check now', self.update_pressed, f['button'], s,
                                         width=s(110), images=img, primary=True)
        self.update_button.pack(side='right')
        self.update_button.state(['disabled'])
        versions = tk.Frame(updater, bg=CARD)
        versions.pack(anchor='w', fill='x')
        for r, (name, var) in enumerate((('Addon', self.addon_text), ('Sync app', self.helper_text))):
            gap = (0 if r == 0 else s(2), 0)
            tk.Label(versions, text=name, font=f['hint'], bg=CARD, fg=FAINT, anchor='w').grid(
                row=r, column=0, sticky='w', padx=(0, s(12)), pady=gap)
            cell = tk.Frame(versions, bg=CARD)
            cell.grid(row=r, column=1, sticky='w', pady=gap)
            tk.Label(cell, textvariable=var, font=f['body'], bg=CARD, fg=TEXT, anchor='w').pack(side='left')
            if r == 1:
                self.helper_link = LinkButton(cell, '', self.helper_action, f['body'], CARD)
        toggles = tk.Frame(updater, bg=CARD)
        toggles.pack(anchor='w', pady=(s(8), 0))
        Switch(toggles, 'Install automatically', self.update_auto, self.addon_options_changed, f['switch'], s,
               images=img).pack(side='left')
        Switch(toggles, 'Beta versions', self.beta, self.beta_changed, f['switch'], s, images=img).pack(
            side='left', padx=(s(20), 0))

        # Prices: the community exchange.
        prices = self.row('database', 'Prices', last=True)
        self.sync_button = RoundButton(self.actions, 'Sync now', lambda: self.start_sync(force=True), f['button'], s,
                                       width=s(110), images=img, primary=True)
        self.sync_button.pack(side='right')
        self.sync_button.state(['disabled'])
        tk.Label(prices, textvariable=self.last_sync, font=f['body'], bg=CARD, fg=TEXT, anchor='w').pack(anchor='w')
        self.community_text = tk.StringVar(value='')
        toggles = tk.Frame(prices, bg=CARD)
        toggles.pack(anchor='w', pady=(s(8), 0))
        self.hint(prices, self.community_text, wrap, before=toggles)
        self.auto_button = Switch(toggles, 'Sync automatically', self.auto, self.options_changed, f['switch'], s,
                                  images=img)
        self.auto_button.pack(side='left')
        self.tray_button = Switch(toggles, 'Keep running in the tray', self.tray_on, self.tray_changed,
                                  f['switch'], s, images=img)
        self.tray_button.pack(side='left', padx=(s(20), 0))
        if not tray.available():
            self.tray_button.state(['disabled'])
        # Start with Windows: the registry entry is the setting (autostart), so it is read, not saved.
        self.autostart_on = tk.BooleanVar(value=autostart.enabled())
        startup = tk.Frame(prices, bg=CARD)
        startup.pack(anchor='w', pady=(s(8), 0))
        self.autostart_button = Switch(startup, 'Start with Windows in the tray', self.autostart_on,
                                       self.autostart_changed, f['switch'], s, images=img)
        self.autostart_button.pack(side='left')
        if not autostart.available():
            self.autostart_button.state(['disabled'])
        elif self.autostart_on.get() and autostart.refresh():  # moved or updated: point at this copy
            core.log('Start with Windows now starts this copy of the helper.')

        # The community, between the settings and the footer.
        self.discord = DiscordBanner(self.bg, self.open_discord, f, s, hexcolor(BOTTOM))
        self.discord_item = self.bg.create_window(0, 0, anchor='nw', window=self.discord)

        # Footer: the in-game step, and the activity log behind a link.
        self.foot = tk.Frame(self.bg, bg=hexcolor(BOTTOM))
        self.foot_item = self.bg.create_window(0, 0, anchor='nw', window=self.foot)
        tk.Label(self.foot, text=spaced('/ RELOAD IN GAME TO READ NEW PRICES'), font=(f['foot'][0], 7),
                 bg=hexcolor(BOTTOM), fg=HINT).pack(side='left')
        self.chevron = self.picture(self.foot, 'chevron-right', s(16), hexcolor(BOTTOM),
                                    lambda c, n: icon(c, 'chevron', n / 2, n / 2, n, ACCENT, hexcolor(BOTTOM)),
                                    cursor='hand2')
        self.chevron.pack(side='right', padx=(s(2), 0))
        self.chevron.bind('<ButtonRelease-1>', lambda _: self.toggle_log())
        self.log_button = LinkButton(self.foot, 'Show activity', self.toggle_log, f['foot'], hexcolor(BOTTOM))
        self.log_button.pack(side='right')

        self.log_frame = tk.Frame(self.bg, bg=CARD, highlightthickness=1, highlightbackground=CARD_LINE)
        self.output = tk.Text(self.log_frame, width=1, height=8, wrap='word', state='disabled', font=f['log'],
                              relief='flat', bg=CARD, fg=MUTED, bd=0, padx=s(14), pady=s(10), highlightthickness=0)
        scroll = ttk.Scrollbar(self.log_frame, command=self.output.yview)
        self.output.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y')
        self.output.pack(side='left', fill='both', expand=True)
        self.log_item = None

        self.refresh_share_state()
        self.refresh_installs()
        core.LOG_SINK = lambda line: self.events.put(('log', line))
        self.set_busy(True)
        self.status.trace_add('write', lambda *_: self.draw_status())
        self.layout()
        root.after(50, self.discover)
        root.after(60, self.check_account)
        root.after(2000, self.check_helper)
        root.after(100, self.poll)
        if getattr(args, 'tray', False):
            self.start_hidden()

    # --- Drawing ----------------------------------------------------------------------------------

    LABEL_WIDTH = 96

    def row(self, glyph, title, last=False):
        """A section as in the concept: the name in capitals in a column at the left, a hairline, the
        content in the middle (returned) and the action button (self.actions) at the right; a
        hairline across the window above the section."""
        s, f = self.s, self.f
        self.row_count += 1
        tk.Frame(self.inner, bg=DIVIDER, height=1).pack(fill='x', padx=(s(20), s(20)))
        section = tk.Frame(self.inner, bg=CARD)
        section.pack(fill='x', padx=(s(20), s(20)), pady=(s(14), s(14)))
        section.columnconfigure(2, weight=1)
        name = tk.Label(section, text=spaced(title.upper()), font=f['label'], bg=CARD, fg=NAVY, anchor='nw',
                        width=0)
        name.grid(row=0, column=0, sticky='nw', ipadx=0)
        section.grid_columnconfigure(0, minsize=s(self.LABEL_WIDTH))
        tk.Frame(section, bg=DIVIDER, width=1).grid(row=0, column=1, sticky='ns', padx=(0, s(16)))
        content = tk.Frame(section, bg=CARD)
        content.grid(row=0, column=2, sticky='ew')
        self.actions = tk.Frame(section, bg=CARD)
        self.actions.grid(row=0, column=3, sticky='ne', padx=(s(12), 0))
        if last:
            self.last_row = True
        return content

    def hint(self, parent, variable, wrap, before=None):
        """A small grey note that takes room only while it has something to say."""
        label = tk.Label(parent, textvariable=variable, font=self.f['hint'], bg=CARD, fg=HINT, anchor='w',
                         justify='left', wraplength=wrap)
        place = dict(anchor='w', pady=(self.s(3), 0), **({'before': before} if before else {}))

        def show(*_):
            if variable.get():
                label.pack(**place)
            else:
                label.pack_forget()
        variable.trace_add('write', show)
        show()
        return label

    def picture(self, parent, name, size, bg, draw, cursor=''):
        """A canvas showing one of the kit's images, or `draw(canvas, size)` when the image is missing."""
        image = self.img.get(name) if name else None
        w, h = (image.width(), image.height()) if image else (size, size)
        canvas = tk.Canvas(parent, width=w, height=h, bg=bg, highlightthickness=0, bd=0, cursor=cursor)
        if image:
            canvas.create_image(0, 0, image=image, anchor='nw')
        else:
            draw(canvas, size)
        return canvas

    def draw_background(self, w, h):
        c, s = self.bg, self.s
        c.delete('backdrop')
        bands = 48
        for i in range(bands):
            y1, y2 = h * i / bands, h * (i + 1) / bands + 1
            c.create_rectangle(0, y1, w, y2, fill=hexcolor(blend(TOP, BOTTOM, i / bands)), outline='', tags='backdrop')
        # soft waves in the top right corner: the kit's layer (drawn under a 34 px title bar in the kit)
        waves = self.img.get('header-waves')
        if waves:
            c.create_image(w, -s(34), image=waves, anchor='ne', tags='backdrop')
        else:
            for colour, dy in ((WAVE2, s(10)), (WAVE, s(0))):
                pts = [w * 0.48, 0, w * 0.6, s(28) + dy, w * 0.72, s(46) + dy, w * 0.86, s(30) + dy, w, s(70) + dy,
                       w, 0]
                c.create_polygon(pts, smooth=True, splinesteps=24, fill=colour, outline='', tags='backdrop')
            pts = [w * 0.62, s(150), w * 0.78, s(118), w * 0.9, s(150), w, s(126), w, s(170), w * 0.6, s(176)]
            c.create_polygon(pts, smooth=True, splinesteps=24, fill=WAVE2, outline='', tags='backdrop')
        c.tag_lower('backdrop')

    # The header: the kit's 48 px app icon, the title 14 px to its right.
    HEADER_X, HEADER_Y, HEADER_ICON, HEADER_GAP = 24, 18, 0, 0

    def title_end(self):
        s, f = self.s, self.f
        return s(self.HEADER_X + self.HEADER_ICON + self.HEADER_GAP) + max(
            measure(f['title'], WORDMARK),
            measure((f['subtitle'][0], 7), spaced(SUBTITLE.upper())))

    def draw_header(self, w):
        c, s, f = self.bg, self.s, self.f
        c.delete('header')
        x, y = s(self.HEADER_X), s(self.HEADER_Y)
        size = s(self.HEADER_ICON)
        tx = x + size + s(self.HEADER_GAP)
        self.draw_wordmark(tx, y + s(1))
        c.create_text(tx, y + s(32), text=spaced(SUBTITLE.upper()), font=(f['subtitle'][0], 7),
                      fill=MUTED, anchor='nw', tags='header')
        self.draw_status()

    def draw_wordmark(self, x, y):
        """AUCTION in the text colour, CODEX in the accent, / SYNC small after them."""
        c, s, f = self.bg, self.s, self.f
        first = 'AUCTION '
        c.create_text(x, y, text=first, font=f['title'], fill=NAVY, anchor='nw', tags='header')
        x2 = x + measure(f['title'], first)
        c.create_text(x2, y, text='CODEX', font=f['title'], fill=ACCENT, anchor='nw', tags='header')
        x3 = x2 + measure(f['title'], 'CODEX ')
        c.create_text(x3, y + s(5), text='/ SYNC', font=f['subtitle'], fill=MUTED, anchor='nw', tags='header')

    def draw_app_icon(self, x, y, size):
        """The app icon drawn by hand, for when the kit's image is missing."""
        c = self.bg
        r = round(size * 0.22)
        rounded(c, x, y, x + size, y + size, r, fill='#2675F1', tags='header')
        for i in range(size - 2 * r):  # the gradient between the rounded ends
            colour = hexcolor(blend((58, 140, 255), (26, 98, 222), i / max(1, size - 2 * r)))
            c.create_line(x, y + r + i, x + size, y + r + i, fill=colour, tags='header')
        c.create_rectangle(x + r, y, x + size - r, y + r, fill='#3A8CFF', outline='', tags='header')
        c.create_oval(x, y, x + 2 * r, y + 2 * r, fill='#3A8CFF', outline='', tags='header')
        c.create_oval(x + size - 2 * r, y, x + size, y + 2 * r, fill='#3A8CFF', outline='', tags='header')
        c.create_rectangle(x + r, y + size - r, x + size - r, y + size, fill='#1A62DE', outline='', tags='header')
        c.create_oval(x, y + size - 2 * r, x + 2 * r, y + size, fill='#1A62DE', outline='', tags='header')
        c.create_oval(x + size - 2 * r, y + size - 2 * r, x + size, y + size, fill='#1A62DE', outline='',
                      tags='header')
        before = set(c.find_all())
        icon(c, 'feather', x + size / 2, y + size / 2, size * 0.69, '#2675F1', '#2675F1')
        for item in set(c.find_all()) - before:
            c.addtag_withtag('header', item)

    def draw_status(self):
        c, s, f = self.bg, self.s, self.f
        w = max(self.bg.winfo_width(), self.width)
        c.delete('status')
        text = self.status.get()
        room = max(s(90), w - s(22) - self.title_end() - s(46))  # never over the subtitle
        width = min(measure(f['status'], text), s(240), room)
        right = w - s(22)
        tx = right - width
        cy = s(self.HEADER_Y + self.HEADER_ICON / 2)
        icon_x = tx - s(20)
        rule_x = icon_x - s(26)
        if rule_x > self.title_end() + s(12):
            c.create_line(rule_x, cy - s(18), rule_x, cy + s(18), fill=DIVIDER, tags='status')
        tone = TONES.get(self.tone_name, FAINT)
        if self.tone_name == 'busy':
            # A ring with a turning arc (self.spin): the work goes on.
            r = s(9)
            self.spin_at = (icon_x, cy, r, tone)
            self.spin_shown = None
            if smooth.available():
                c.create_image(0, 0, anchor='nw', tags=('status', 'spinner'))
                self.show_spinner()
            else:
                c.create_oval(icon_x - r, cy - r, icon_x + r, cy + r, outline=TILE, width=s(3), tags='status')
                c.create_arc(icon_x - r, cy - r, icon_x + r, cy + r, start=self.spin_angle, extent=110,
                             style='arc', outline=tone, width=s(3), tags=('status', 'spinner'))
        else:
            before = set(c.find_all())
            glyph = {'ok': 'check', 'error': 'alert', 'idle': 'ring'}.get(self.tone_name, 'alert')
            if self.tone_name == 'warn' and 'GitHub' in text:
                glyph = 'github'
            icon(c, glyph, icon_x, cy, s(24), tone, hexcolor(TOP))
            for item in set(c.find_all()) - before:
                c.addtag_withtag('status', item)
        c.create_text(tx, cy, text=text, font=f['status'], fill=TEXT, anchor='w', width=width + 1, tags='status')
        if text != getattr(self, 'tray_text', None):
            self.tray_text = text
            self.tray.title(text)

    def request_layout(self):
        """Lays the window out once the current events are handled: a resize sends Configure from the
        canvas and the card both, and each layout moved items that sent more of them."""
        if not self.layout_pending:
            self.layout_pending = True
            self.root.after_idle(self.layout_now)

    def layout_now(self):
        self.layout_pending = False
        self.layout()

    def layout(self):
        c, s = self.bg, self.s
        self.inner.update_idletasks()
        margin = s(18)
        need = self.inner.winfo_reqwidth() + 2 * margin + s(12)
        w = max(c.winfo_width(), need)
        card_top = s(76)
        card_w = w - 2 * margin
        inner_pad = s(2)
        inner_h = self.inner.winfo_reqheight()
        card_h = inner_h + 2 * inner_pad
        c.delete('card')
        rounded(c, margin + 1, card_top + s(3), margin + card_w + 1, card_top + card_h + s(4), s(1), fill=SHADOW,
                outline=SHADOW, tags='card')
        rounded(c, margin, card_top, margin + card_w, card_top + card_h, s(1), fill=CARD, outline=CARD,
                tags='card')
        c.coords(self.inner_item, margin + inner_pad, card_top + inner_pad)
        c.itemconfigure(self.inner_item, width=card_w - 2 * inner_pad)
        c.coords(self.progress_item, margin + s(16), card_top - s(10))
        c.itemconfigure(self.progress_item, width=card_w - s(32))
        banner_y = card_top + card_h + s(14)
        c.coords(self.discord_item, margin, banner_y)
        c.itemconfigure(self.discord_item, width=card_w)
        foot_y = banner_y + s(DiscordBanner.HEIGHT) + s(12)
        c.coords(self.foot_item, margin + s(14), foot_y)
        c.itemconfigure(self.foot_item, width=card_w - s(24))
        bottom = foot_y + self.foot.winfo_reqheight()
        if self.log_open:
            if self.log_item is None:
                self.log_item = c.create_window(0, 0, anchor='nw', window=self.log_frame)
            # never taller than the screen: the log gives way first
            room = self.root.winfo_screenheight() - s(110) - (bottom + s(14) + s(28))
            log_h = max(s(56), min(s(170), room))
            c.coords(self.log_item, margin, bottom + s(14))
            c.itemconfigure(self.log_item, width=card_w, height=log_h)
            bottom += s(14) + log_h
        elif self.log_item is not None:
            c.delete(self.log_item)
            self.log_item = None
        height = bottom + s(16)
        h = max(c.winfo_height(), height)
        # The backdrop (48 bands and the waves) and the header change only with the size.
        if self.drawn_size != (w, h):
            self.drawn_size = (w, h)
            self.draw_background(w, h)
        if self.header_width != w:
            self.header_width = w
            self.draw_header(w)
        c.tag_raise('card')
        c.tag_raise('header')
        c.tag_raise('status')
        width = max(self.root.winfo_width() if self.root.winfo_ismapped() else self.width, need)
        if abs(self.root.winfo_height() - height) > 2 or self.root.winfo_width() < need or \
                not self.root.winfo_ismapped():
            self.root.geometry(f'{width}x{height}')
        self.root.minsize(need, height)

    def tone(self, name):
        self.tone_name = name
        self.draw_status()
        if name == 'busy' and not self.spinning:
            self.spinning = True
            self.spin()

    SPIN_STEP = 6  # degrees between the spinner's pictures

    def show_spinner(self):
        """The ring and its arc at the current angle, as one smooth picture."""
        c, (x, y, r, tone), s = self.bg, self.spin_at, self.s
        angle = int(self.spin_angle // self.SPIN_STEP) * self.SPIN_STEP % 360
        if angle == self.spin_shown:
            return
        box = (x - r - s(2), y - r - s(2), x + r + s(2), y + r + s(2))

        def paint(p):
            p.create_oval(x - r, y - r, x + r, y + r, outline=TILE, width=s(3))
            p.create_arc(x - r, y - r, x + r, y + r, start=angle, extent=110, outline=tone, width=s(3))
        image, left, top = smooth.picture(c, box, paint)
        c.coords('spinner', left, top)
        c.itemconfigure('spinner', image=image)
        self.spin_image, self.spin_shown = image, angle

    def spin(self):
        """Turns the status ring while busy; only its picture changes, nothing else is drawn again."""
        if self.tone_name != 'busy':
            self.spinning = False
            return
        if self.root.winfo_viewable():
            # by the clock (a turn in about a second), so a late frame does not make it stutter
            self.spin_angle = -(time.perf_counter() * 360) % 360
            if smooth.available():
                if self.bg.find_withtag('spinner'):
                    self.show_spinner()
            else:
                self.bg.itemconfigure('spinner', start=self.spin_angle)
            self.root.after(16, self.spin)
        else:
            self.root.after(250, self.spin)

    def open_discord(self):
        webbrowser.open(DISCORD)

    def toggle_log(self):
        self.log_open = not self.log_open
        self.log_button.configure(text='Hide activity' if self.log_open else 'Show activity')
        self.layout()

    def set_busy(self, value):
        self.busy = value
        self.picker.state(['disabled'] if value else ['!disabled'])
        self.refresh_share_state()
        self.sync_button.state(['disabled'] if value or not self.game else ['!disabled'])
        if value:
            self.progress.start()
            self.tone('busy')
        else:
            self.progress.stop()

    # --- Addon updates ----------------------------------------------------------------------------

    def beta_changed(self):
        """The player chose the channel: from now on the installed build no longer chooses it."""
        self.config['beta_by_user'] = True
        self.addon_options_changed()
        self.helper_release = None
        self.check_helper()

    def addon_options_changed(self):
        self.config['update_addon'], self.config['beta'] = self.update_auto.get(), self.beta.get()
        try:
            self.core.save_json(self.folder/'config.json', self.config)
        except OSError as error:
            self.status.set(f'Could not save options: {error}')
        self.next_update = 0.0  # look again at once: the beta choice changes what is offered

    def start_update(self, install=None):
        """Looks for a newer release; installs it when asked or when updates are automatic."""
        if self.updating or not self.game or self.closing:
            return
        self.updating = True
        self.next_update = time.monotonic() + self.core.UPDATE_EVERY
        self.update_button.state(['disabled'])
        game, config = self.game, dict(self.config)
        if install and self.addon_release:
            self.addon_text.set(f'Installing {addon_update.brand(self.addon_release["version"])}…')

        def work():
            try:
                self.events.put(('addon', self.core.addon_pass(game, config, install=install)))
            except Exception as error:
                self.events.put(('addon_error', self.core.describe(error)))
        threading.Thread(target=work, daemon=True).start()

    def show_addon(self, status):
        if self.core.apply_beta_choice(self.config, status):  # a beta build is installed: offer betas
            self.beta.set(True)
            self.core.log('The installed Auction Codex is a beta, so the beta channel is on. Switch '
                          '"Beta versions" off to stay on stable releases.')
            try:
                self.core.save_json(self.folder/'config.json', self.config)
            except OSError as error:
                self.status.set(f'Could not save options: {error}')
        version = status.get('installed')
        installed = addon_update.brand(version) if version else 'Not installed'
        release = status.get('release')
        named = addon_update.brand(release['version']) if release else ''
        self.addon_release = None if status.get('development') else release
        beta = ' (beta)' if addon_update.is_beta(version) else ''
        if status.get('result'):
            restart = status['result']['restart']
            self.addon_text.set(f'{installed}{beta} — updated, ' + ('restart the game' if restart else '/reload in game'))
        elif release and status.get('development'):
            self.addon_text.set(f'{installed} — development copy ({named} is out)')
        elif release:
            self.addon_text.set(f'{installed}{beta} — {named}{" (beta)" if release["beta"] else ""} available')
        else:
            self.addon_text.set(f'{installed}{beta} — up to date')
        self.refresh_update_button()

    def refresh_update_button(self):
        """One button: Install update when there is one, Check now otherwise (also for the app)."""
        self.update_button.configure(text='Install update' if self.addon_release else 'Check now')
        self.update_button.state(['disabled'] if self.updating or not (self.game or self.addon_release) else ['!disabled'])

    def update_pressed(self):
        if self.addon_release:
            self.start_update(install=True)
        else:
            self.addon_text.set('Checking…')
            self.start_update()
            self.check_helper()

    # --- Auction Codex Sync's own updates -----------------------------------------------------------

    def check_helper(self):
        if self.helper_running or self.closing:
            return
        self.helper_running = True
        config = dict(self.config)

        def work():
            try:
                self.events.put(('helper', self.core.check_helper(config)))
            except Exception as error:
                self.events.put(('helper_error', self.core.describe(error)))
        threading.Thread(target=work, daemon=True).start()

    def show_helper(self, status):
        release = status.get('release')
        current = addon_update.sync_brand(status.get('current'))
        self.helper_link.pack_forget()
        if not release:
            self.helper_release = None
            self.helper_text.set(f'{current} — up to date')
            return
        self.helper_release = release
        beta = ' (beta)' if release.get('beta') else ''
        named = addon_update.sync_brand(release['version'])
        if status.get('frozen'):
            self.helper_text.set(f'{current} — {named}{beta} available')
            self.helper_link.configure(text='Download')
            self.helper_link.pack(side='left', padx=(self.s(8), 0))
        else:
            self.helper_text.set(f'{current} (sources) — {named}{beta} is out')

    def helper_action(self):
        if self.helper_running:
            self.helper_cancel = True  # Cancel while it downloads
            return
        release, exe = self.helper_release, self_update.running_executable()
        if not release or exe is None:
            return
        self.helper_running, self.helper_cancel = True, False
        self.helper_text.set(f'Downloading {addon_update.sync_brand(release["version"])}…')
        self.helper_link.configure(text='Cancel')
        agent = f'AuctionCodexSync/{self.core.VERSION}'

        def progress(done, total):
            self.events.put(('helper_progress', (done, total)))

        def work():
            try:
                result = self_update.update(release, exe, agent, cancelled=lambda: self.helper_cancel or self.closing,
                                            progress=progress)
                self.events.put(('helper_done', result))
            except self_update.Cancelled:
                self.events.put(('helper_error', 'cancelled'))
            except Exception as error:
                self.events.put(('helper_error', self.core.describe(error)))
        threading.Thread(target=work, daemon=True).start()

    # --- Installations ----------------------------------------------------------------------------

    NAMES: dict = {}

    @classmethod
    def install_name(cls, game):
        """"WoW Forever 1.60.1.70938" / "WoW Retail 12.0.5…", else the folder's name and its version."""
        marks = []
        for path in (pathlib.Path(str(game)) / '.build.info', pathlib.Path(str(game)).parent / '.build.info'):
            try:
                marks.append(path.stat().st_mtime_ns)
            except OSError:
                marks.append(None)
        key = (str(game), tuple(marks))
        if key not in cls.NAMES:
            cls.NAMES[key] = cls.read_install_name(game)
        return cls.NAMES[key]

    @staticmethod
    def read_install_name(game):
        info = profiles.client_info(game)
        name = {'wowf': 'WoW Forever', 'wow': 'WoW Retail'}.get(info['product']) or info['flavor']
        return f'{name} {info["version"]}' if info['version'] else name

    def refresh_installs(self):
        active = profiles.active_install(self.config)
        if active and self.game:
            count = len(self.config.get('installs') or [])
            self.picker.set(self.install_name(active['game']), str(active['game']),
                            f'{count} games' if count > 1 else '')

    def open_game_menu(self, widget):
        """The picker's menu: the installations (or the ones found), then adding, opening, removing."""
        if self.busy:
            return
        menu = self.game_menu
        menu.delete(0, 'end')
        if self.candidates:
            for path in self.candidates:
                menu.add_command(label=f'{self.install_name(path)}  —  {shorten(path, 56)}',
                                 command=lambda p=path: self.select_game(p))
        else:
            installs = self.config.get('installs') or []
            active = self.config.get('active')
            for install in installs:
                mark = '✓  ' if install['id'] == active and self.game else '     '
                menu.add_command(label=f'{mark}{self.install_name(install["game"])}  —  {shorten(install["game"], 56)}',
                                 command=lambda g=install['game']: self.select_game(g))
        if menu.index('end') is not None:
            menu.add_separator()
        menu.add_command(label='Add a game folder…', command=self.choose_game)
        if self.game:
            if hasattr(os, 'startfile'):
                menu.add_command(label='Open the game folder', command=lambda: os.startfile(str(self.game)))
            many = len(self.config.get('installs') or []) > 1
            menu.add_command(label='Remove from the list', command=self.remove_install,
                             state='normal' if many else 'disabled')
        try:
            menu.tk_popup(widget.winfo_rootx(), widget.winfo_rooty() + widget.winfo_height() + self.s(2))
        finally:
            menu.grab_release()

    def remove_install(self, ask=True):
        active = profiles.active_install(self.config)
        if self.busy or not active or len(self.config.get('installs') or []) <= 1:
            return
        if ask and not messagebox.askyesno('Remove installation', f'Stop syncing {active["game"]}?\n\nThe game '
                                           'folder and its files stay; you can add it again from this list.', parent=self.root):
            return
        profiles.remove_install(self.config, active['id'])
        self.select_game(self.config['game'])

    def state_file(self, game=None):
        """The active installation's sync state (what was shared, the community exchange)."""
        return profiles.state_path(self.folder, profiles.find_install(self.config, game or self.game))

    def show_community(self, state=None):
        if state is None:
            try:
                state = self.core.load_json(self.state_file(), {}) if self.game else {}
            except OSError:
                state = {}
        self.community_text.set(community_lines(self.core.community_status(state if isinstance(state, dict) else {})))

    # --- GitHub sign-in ---------------------------------------------------------------------------

    def refresh_share_state(self):
        """Sharing needs a GitHub sign-in: the switch is usable only then."""
        usable = self.account is not None and not self.busy and not self.args.download_only
        self.share_button.state(['!disabled'] if usable else ['disabled'])
        if self.args.download_only:
            self.share_hint.set('Sharing is off for this run (--download-only).')
        elif self.account is None:
            self.share_hint.set('Sign in to GitHub first.')
        else:
            self.share_hint.set('')  # signed in: the switch says it all
        if self.login_running:
            self.login_button.configure(text='Cancel')
        elif self.account and self.account[1] == 'helper':
            self.login_button.configure(text='Sign out')
        else:
            self.login_button.configure(text='Sign in with GitHub')
        self.login_button.state(['!disabled'])  # a sign-in here replaces one of the GitHub CLI
        if not self.login_running:
            self.code_box.pack_forget()
        if self.account:
            self.account_text.set(f'Signed in as {self.account[0]}{SOURCES.get(self.account[1], "")}')
        elif not self.login_running:
            self.account_text.set('Not signed in')

    def check_account(self):
        def work():
            token, source = self.core.token_source(self.config)
            if not token:
                self.events.put(('account', None))
                return
            try:
                login = github_login.whoami(token, f'AuctionCodexSync/{self.core.VERSION}')
            except Exception:
                login = 'GitHub'  # offline: the sign-in is kept, its name is read later
            self.events.put(('account', (login, source)))
        threading.Thread(target=work, daemon=True).start()

    def sign_in_or_out(self):
        if self.login_running:
            self.login_cancel = True
            return
        if self.account and self.account[1] == 'helper':
            github_login.forget(self.folder)
            self.account, self.session = None, None
            self.core.log('Signed out of GitHub. To revoke the access on GitHub too: Settings > Applications > '
                          'Authorized GitHub Apps.')
            self.check_account()  # another sign-in (the GitHub CLI) may still be there
            self.refresh_share_state()
            return
        cid = github_login.client_id(self.config)
        if not cid:
            messagebox.showinfo('Sign in with GitHub', 'Signing in from the helper is not set up in this build yet.',
                                parent=self.root)
            return
        self.login_running, self.login_cancel = True, False
        self.account_text.set('Asking GitHub for a code…')
        self.refresh_share_state()
        self.progress.start()
        agent = f'AuctionCodexSync/{self.core.VERSION}'

        def work():
            try:
                device = github_login.start(cid, agent)
                self.events.put(('login_code', device))
                token = github_login.wait_for_token(cid, device, cancelled=lambda: self.login_cancel or self.closing,
                                                    agent=agent)
                github_login.save_token(self.folder, token)
                try:
                    login = github_login.whoami(token, agent)
                except Exception:
                    login = 'GitHub'
                self.events.put(('signed_in', login))
            except Exception as error:
                self.events.put(('login_error', self.core.describe(error)))
        threading.Thread(target=work, daemon=True).start()

    def login_finished(self):
        self.login_running = False
        if not self.busy:
            self.progress.stop()
        self.refresh_share_state()

    # --- Game and sync ----------------------------------------------------------------------------

    def discover(self):
        def work():
            try:
                given = self.args.game or os.environ.get('FF_GAME') or self.config.get('game')
                self.events.put(('game', self.core.find_game(given)))
            except (GameNotFound, AmbiguousGame) as error:
                self.events.put(('setup', error))
            except Exception as error:
                self.events.put(('setup', GameNotFound(str(error))))
        threading.Thread(target=work, daemon=True).start()

    def select_game(self, value):
        game = normalize_game(value)
        if game is None:
            messagebox.showerror('Choose WoW Forever', 'Choose the Forever game folder or its parent installation folder.', parent=self.root)
            return
        changed = self.game is None or not profiles.same_path(self.game, game)
        try:
            profiles.add_install(self.config, game)  # its own profile, made the active one
            self.core.save_json(self.folder/'config.json', self.config)
        except OSError as error:
            self.status.set(f'Could not save this folder: {error}')
            return
        self.game, self.session = game, None
        if changed:  # another installation: its own addon, prices and state
            self.addon_release, self.next_update, self.next_check = None, 0.0, 0.0
            self.addon_text.set('Checking for updates…')
            self.last_sync.set('Not synced yet')
        self.refresh_installs()
        self.show_community()
        self.candidates = []
        self.path_text.set('')
        self.refresh_update_button()
        self.status.set('Ready' if self.auto.get() else 'Automatic sync paused')
        self.tone('ok' if self.auto.get() else 'idle')
        self.sync_button.state(['!disabled'])

    def choose_game(self):
        chosen = filedialog.askdirectory(title='Choose WoW Forever or its parent installation folder',
                                        initialdir=str(self.game.parent) if self.game else None, parent=self.root)
        if chosen:
            self.select_game(chosen)

    def autostart_changed(self):
        try:
            if self.autostart_on.get():
                autostart.enable()
                self.core.log('Auction Codex Sync starts with Windows, hidden in the tray.')
                if not self.tray_on.get() and tray.available():
                    # started in the tray, closing the window must keep it there
                    self.tray_on.set(True)
                    self.tray_changed()
            else:
                autostart.disable()
                self.core.log('Auction Codex Sync no longer starts with Windows.')
        except OSError as error:
            self.status.set(f'Could not change starting with Windows: {error}')
            self.tone('error')
        self.autostart_on.set(autostart.enabled())

    def start_hidden(self):
        """Started by Windows at sign-in: only the tray icon shows; without one, a minimized window."""
        if self.tray.show() is not False:
            self.root.withdraw()
            self.core.log('Started with Windows: syncing in the tray (right-click its icon to open it).')
        else:
            self.root.iconify()

    def tray_changed(self):
        self.config['tray'] = self.tray_on.get()
        if not self.tray_on.get() and getattr(self, 'autostart_on', None) is not None and self.autostart_on.get():
            # without the tray, a start at sign-in would leave a window open: the two go together
            self.autostart_on.set(False)
            self.autostart_changed()
        try:
            self.core.save_json(self.folder/'config.json', self.config)
        except OSError as error:
            self.status.set(f'Could not save options: {error}')

    def show_window(self):
        """Back from the tray."""
        self.tray.hide()
        self.root.deiconify()
        self.root.lift()
        try:
            self.root.focus_force()
        except tk.TclError:
            pass
        self.request_layout()

    def options_changed(self):
        self.config['automatic'], self.config['upload'] = self.auto.get(), self.share.get()
        try:
            self.core.save_json(self.folder/'config.json', self.config)
        except OSError as error:
            self.status.set(f'Could not save options: {error}')
        if not self.busy:
            self.session = None
            self.status.set('Ready' if self.auto.get() else 'Automatic sync paused')
            self.tone('ok' if self.auto.get() else 'idle')

    def start_sync(self, force=False):
        if self.busy or not self.game or self.closing:
            return
        self.set_busy(True)
        share = self.share.get() and self.account is not None
        self.status.set('Sharing scans and getting prices…' if share else 'Getting community prices…')
        game = self.game

        def work():
            try:
                # Held here: signing in or out while this runs replaces self.session.
                session = self.session
                if session is None:
                    state_path = self.state_file(game)
                    state = self.core.load_json(state_path, {})
                    if not isinstance(state, dict):
                        state = {}
                    session = self.session = self.core.SyncSession(
                        game, self.args.repo or self.config.get('repo') or self.core.DEFAULT_REPO,
                        state, state_path, None, share, self.config)
                if session.upload != share:
                    # Account discovery and the sharing switch can finish during an earlier download.
                    # Reconsider unchanged saves when the effective sharing mode changes.
                    session.upload = share
                    session.last_seen = {}
                    session.retry_at = 0
                session.refresh_credentials(self.config, force=force)
                if not self.core.saved_variable_files(game):
                    self.core.log('No saved Auction Codex scan yet. Make a full scan in game, then /reload.')
                try:
                    count = session.sync(force=force)
                finally:
                    self.events.put(('community', self.core.community_status(session.state)))
                self.events.put(('synced', count))
            except Exception as error:
                self.events.put(('error', str(error)))
        threading.Thread(target=work, daemon=True).start()

    def flush_log(self, lines):
        self.output.configure(state='normal')
        self.output.insert('end', '\n'.join(lines) + '\n')
        total = int(self.output.index('end-1c').split('.')[0])
        if total > 400:
            self.output.delete('1.0', f'{total - 350}.0')
        self.output.see('end')
        self.output.configure(state='disabled')

    def poll(self):
        # The next look is arranged first: an error while showing an answer once ended the polling,
        # and the window stood still until it was closed.
        self.poll_job = self.root.after(250, self.poll)
        if getattr(self, 'instance', None) and self.instance.asked():
            self.show_window()
        handled, log_lines = 0, []
        while True:
            try:
                kind, value = self.events.get_nowait()
            except queue.Empty:
                break
            handled += 1
            if kind != 'log' and log_lines:
                self.flush_log(log_lines)  # in order with what the other events show
                log_lines = []
            if kind == 'tray':
                if value == 'open':
                    self.show_window()
                elif value == 'sync':
                    self.start_sync(force=True)
                elif value == 'discord':
                    self.open_discord()
                elif value == 'quit':
                    self.quitting = True
                    self.tray.hide()
                    self.root.deiconify()
                    self.close()
                continue
            if kind == 'log':
                log_lines.append(str(value))
            elif kind == 'game':
                self.set_busy(False)
                self.select_game(value)
            elif kind == 'setup':
                self.set_busy(False)
                self.status.set(str(value))
                self.tone('warn')
                self.candidates = []
                self.picker.set('Choose the game folder…')
                self.path_text.set('')
                self.addon_text.set('Waiting for the game folder')
                if isinstance(value, AmbiguousGame):
                    self.candidates = [str(p) for p in value.candidates]
                    self.picker.set('Choose an installation…')
                    self.path_text.set(f'{len(self.candidates)} installations found')
            elif kind == 'addon':
                self.updating = False
                self.show_addon(value)
            elif kind == 'community':
                self.community_text.set(community_lines(value))
            elif kind == 'helper':
                self.helper_running = False
                self.show_helper(value)
            elif kind == 'helper_progress':
                done, total = value
                if total:
                    self.helper_text.set(f'Downloading… {100 * done // total}%')
            elif kind == 'helper_done':
                self.helper_running, self.helper_release = False, None
                self.helper_link.pack_forget()
                self.helper_text.set(f'{addon_update.sync_brand(value["version"])} downloaded — restart the app to use it')
                self.core.log(f'Auction Codex Sync {addon_update.sync_brand(value["version"])} was downloaded and matches its published SHA-256. '
                              'It runs from the next start; your settings stay as they are.')
            elif kind == 'helper_error':
                self.helper_running = False
                if self.helper_release:
                    self.helper_link.configure(text='Download')
                    self.helper_text.set(f'{addon_update.sync_brand(self.helper_release["version"])} available'
                                         + (' (download cancelled)' if value == 'cancelled' else ' (download failed)'))
                else:
                    self.helper_text.set('')
                if value != 'cancelled':
                    self.core.log(f'Auction Codex Sync update: {value}.')
            elif kind == 'addon_error':
                self.updating = False
                self.addon_text.set('Could not check for updates')
                self.core.log(f'Addon update: {value}.')
                self.refresh_update_button()
            elif kind == 'account':
                self.account = value
                self.refresh_share_state()
            elif kind == 'login_code':
                code, url = value['user_code'], value['verification_uri']
                self.refresh_share_state()
                try:
                    self.root.clipboard_clear()
                    self.root.clipboard_append(code)
                except tk.TclError:
                    pass
                self.code_text.set(code)
                self.code_box.pack(anchor='w', fill='x', pady=(self.s(10), 0))
                self.account_text.set('Waiting for your approval on GitHub…')
                self.core.log(f'Sign in: enter the code {code} at {url} (copied; the page is opening) and approve.')
                webbrowser.open(url)
            elif kind == 'signed_in':
                self.account, self.session = (value, 'helper'), None
                self.core.log(f'Signed in to GitHub as {value}. Your scans are shared from now on.')
                if not self.args.download_only and not self.share.get():
                    self.share.set(True)
                    self.options_changed()
                self.login_finished()
            elif kind == 'login_error':
                self.core.log(f'Not signed in: {value}.')
                self.login_finished()
            elif kind in ('synced', 'error'):
                self.set_busy(False)
                if kind == 'synced':
                    self.last_sync.set((f'{value} community scans' if value else 'No community prices yet')
                                       + ' · checked ' + time.strftime('%H:%M'))
                    self.status.set('Up to date')
                    self.tone('ok')
                    if self.share.get() and self.account is None:
                        self.status.set('Sign in to GitHub to share your scans')
                        self.tone('warn')
                    if not self.auto.get():
                        self.status.set(self.status.get()+' · automatic sync paused')
                else:
                    self.status.set('Could not finish — will try again' if self.auto.get() else 'Could not finish — press Sync now')
                    self.tone('error')
                    self.core.log(value)
                if self.closing:
                    self.destroy()
                    return
        if log_lines:
            self.flush_log(log_lines)
        if not self.updating and not self.closing and self.game and time.monotonic() >= self.next_update:
            self.start_update()
        if not self.busy and not self.closing and self.auto.get() and self.game and time.monotonic() >= self.next_check:
            self.next_check = time.monotonic() + 5
            try:
                share = self.share.get() and self.account is not None
                if self.session is None or self.session.upload != share or self.session.due():
                    self.start_sync()
            except OSError as error:
                self.status.set(str(error))
        if self.closing and not self.busy:
            self.destroy()
            return
        # A worker's answer is shown within 30 ms while something runs; idle, four looks a second do.
        if handled or self.busy or self.updating:
            self.root.after_cancel(self.poll_job)
            self.poll_job = self.root.after(30, self.poll)

    def close(self):
        # With "Keep running in the tray" the window only hides: syncing and sharing go on.
        if self.tray_on.get() and tray.available() and not self.quitting:
            # Hide only with the icon there: a hidden window without an icon could not come back.
            if self.tray.show('Auction Codex Sync keeps syncing here. Right-click the icon to open it or quit.') \
                    is not False:
                self.root.withdraw()
                self.core.log('The window is closed: syncing goes on in the tray (right-click its icon to quit).')
                return
            self.core.log('The tray icon could not be shown, so the helper closes.')
        if self.busy:
            self.closing = True
            self.auto.set(False)
            self.status.set('Finishing the current operation before closing…')
        else:
            self.destroy()

    def destroy(self):
        if getattr(self, 'poll_job', None):
            self.root.after_cancel(self.poll_job)
        self.progress.stop()
        self.tray.hide()
        self.root.destroy()


def launch(args, config, folder, core):
    if os.name == 'nt':
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass
    instance = single_instance.Instance()
    if not instance.first:
        if not getattr(args, 'tray', False):  # a start at sign-in stays quiet
            instance.ask_to_show()
        instance.close()
        return 0
    self_update.cleanup(self_update.running_executable())  # what a finished self-update left behind
    root = tk.Tk()
    window = SyncWindow(root, args, config, pathlib.Path(folder), core)
    window.instance = instance
    try:
        root.mainloop()
    finally:
        instance.close()
        core.LOG_SINK = None
    return 0
