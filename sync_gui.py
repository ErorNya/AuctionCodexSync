"""Small desktop front end. Tk owns the UI; one worker owns each sync operation.

The look is the Quiet Terminal design system (assets/theme/tokens.json): a graphite (dark) or silver
(light) window with grain, plates with cut corners, hairlines and one violet accent. The theme follows
Windows' app mode and changes while the window is open. The widgets draw themselves on canvases from the
palette (theme.py); icons are the design system's SVGs drawn by svgicon.py; the window and tray icons
are its PNGs. The hand-drawn widgets keep the ttk-style state()/instate() calls.
"""

from __future__ import annotations


import copy
import os
import pathlib
import queue
import threading
import time
import tkinter as tk
import webbrowser
from tkinter import filedialog, font as tkfont, messagebox

import addon_update
import autostart
import github_login
import site_link
import single_instance
import smooth
import svgicon
import profiles
import self_update
import theme
import tray
from game_location import AmbiguousGame, GameNotFound, MovedGame, moved_candidates, normalize_game

SOURCES = {'helper': '', 'gh': ' (GitHub CLI)', 'environment': ' (ACX_GITHUB_TOKEN)', 'config': ' (config.json)'}

# The design system's pictures; PyInstaller unpacks them under sys._MEIPASS/assets.
ASSETS = theme.ASSETS

C = theme.Palette()  # the colours of the current theme: C.panel, C.text, ...
DISCORD = 'https://discord.gg/6MqMFwWHwx'  # the addon's community
PRODUCT = 'Auction Codex Sync'
TAGLINE = 'The code of value'
WINDOW_WIDTH = 780  # DIPs: one column of sections, as compact as the content allows
STACK_BELOW = 820  # DIPs: a narrower window puts each section's head above its content
HEADER_NAME = 'Sync'  # beside the Auction Codex wordmark, which already names the rest
SUBTITLE = 'Community prices and updates'

# What the status line shows for each tone: the icon of assets/icons and the token that colours the text.
TONE_ICONS = {'ok': 'success', 'warn': 'warning', 'error': 'error', 'idle': 'info', 'busy': 'activity'}
TRAY_STATES = {'ok': 'synced', 'busy': 'syncing', 'warn': 'warning', 'error': 'error', 'idle': 'idle'}


def rgb(colour):
    colour = colour.lstrip('#')
    return tuple(int(colour[i:i + 2], 16) for i in (0, 2, 4))


def hexcolor(value):
    return '#%02X%02X%02X' % tuple(int(round(c)) for c in value)


def blend(a, b, t):
    return tuple(a[i] + (b[i] - a[i]) * t for i in range(3))


def mix(a, b, t):
    """Colour `a` with `t` of colour `b` mixed in (both '#rrggbb'): a half-transparent `a` over `b`."""
    return hexcolor(blend(rgb(a), rgb(b), t))


def faded(colour, background=None):
    """A disabled control: the design draws it at half strength."""
    return mix(colour, background or C.panel, 0.5)


class Scale:
    """Pixel sizes of the design (in DIPs, 1/96 inch) for this screen."""

    def __init__(self, root):
        self.k = max(1.0, root.winfo_fpixels('1i') / 96.0)

    def __call__(self, n):
        return int(round(n * self.k))


class Images:
    """The design system's pictures at this screen's scale, each made once.

    Icons are SVGs drawn by svgicon (Pillow); the window icon and the page texture are PNGs of the
    current theme. Every getter returns None when a picture is missing, so the callers draw without it.
    """

    SIZES = (16, 20, 24, 32, 48, 64, 128)  # the PNG sizes of the window icon

    def __init__(self, root, scale, folder=ASSETS):
        self.root, self.scale, self.folder = root, scale, folder
        self.cache = {}

    def icon(self, name, size, color=None):
        """The icon `name` `size` DIPs wide, in the current theme (or `color`), as a Tk image."""
        px = max(1, self.scale(size))
        key = ('icon', C.name, name, px, color)
        if key not in self.cache:
            image = svgicon.render(C.name, name, px, color, self.folder) if smooth.available() else None
            self.cache[key] = smooth.ImageTk.PhotoImage(image, master=self.root) if image is not None else None
        return self.cache[key]

    def app_icon(self, size):
        """The window icon of the current theme: a PNG file of the design system."""
        key = ('app', C.name, size)
        if key not in self.cache:
            path = self.folder/'app'/f'{C.name}-{size}.png'
            try:
                self.cache[key] = tk.PhotoImage(master=self.root, file=str(path)) if path.is_file() else None
            except tk.TclError:
                self.cache[key] = None
        return self.cache[key]

    def texture(self):
        """The grain tile of the page, at this screen's scale (its pixels are DIPs)."""
        key = ('texture', C.name, self.scale.k)
        if key not in self.cache:
            path = self.folder/'textures'/f'background-{C.name}.png'
            image = None
            try:
                if path.is_file():
                    if smooth.available() and abs(self.scale.k - 1) > 0.01:
                        from PIL import Image
                        tile = Image.open(path).convert('RGB')
                        side = max(1, self.scale(tile.width))
                        image = smooth.ImageTk.PhotoImage(tile.resize((side, side), Image.LANCZOS), master=self.root)
                    else:
                        image = tk.PhotoImage(master=self.root, file=str(path))
            except (OSError, tk.TclError):
                image = None
            self.cache[key] = image
        return self.cache[key]


def window_icons(root, images):
    """Keep Tk on its PNG path: Tk 8.6's ICO reader expects DIB frames, not PNG frames."""
    icons = tuple(i for i in (images.app_icon(size) for size in Images.SIZES) if i is not None)
    if icons:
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


def fonts(root, s):
    """The type of the design in pixels: Segoe UI, 11-13 DIP for labels and text, 23 for the wordmark."""
    families = set(tkfont.families(root))
    base = 'Segoe UI' if 'Segoe UI' in families else 'TkDefaultFont'
    semi = 'Segoe UI Semibold' if 'Segoe UI Semibold' in families else base
    mono = 'Consolas' if 'Consolas' in families else 'TkFixedFont'

    def px(n):
        return -max(1, s(n))
    return {
        'wordmark': (base, px(23), 'bold'), 'tag': (base, px(10)),
        'product': (base, px(15), 'bold'), 'caption': (base, px(10)),
        'status': (semi, px(11)), 'heading': (base, px(13), 'bold'),
        'body': (base, px(13)), 'bold': (semi, px(13)), 'hint': (base, px(12)),
        'button': (semi, px(11)), 'switch': (base, px(11)), 'link': (semi, px(11)),
        'version': (base, px(13)), 'scanhead': (semi, px(14)), 'scanrows': (mono, px(12)),
        'foot': (base, px(12)), 'code': (mono, px(22), 'bold'), 'log': (mono, px(12)),
        'strong': (base, px(13), 'bold'), 'small': (base, px(10)),
    }


def tracked_width(font, text, tracking):
    """Width of `text` with `tracking` pixels between its letters (Tk has no letter spacing)."""
    if not text:
        return 0
    return sum(measure(font, ch) for ch in text) + tracking * (len(text) - 1)


def tracked(canvas, x, y, text, font, fill, tracking, anchor='w', tags=()):
    """Draws `text` letter by letter with `tracking` pixels between them; returns its width.

    `anchor` is "w" (x is the left end), "e" (the right end) or "center"; `y` is the middle of the line;
    "nw" puts y at the top. Kerning is lost, which uppercase text with wide spacing does not show.
    """
    width = tracked_width(font, text, tracking)
    left = x - width if anchor == 'e' else x - width / 2 if anchor == 'center' else x
    vertical = 'nw' if anchor == 'nw' else 'w'
    for ch in text:
        step = measure(font, ch)
        if ch != ' ':
            canvas.create_text(left, y, text=ch, font=font, fill=fill, anchor=vertical, tags=tags)
        left += step + tracking
    return width


def tracked_fit(font, text, tracking, room):
    """`text` cut with an ellipsis until it takes no more than `room` pixels with its spacing."""
    if tracked_width(font, text, tracking) <= room:
        return text
    while len(text) > 1 and tracked_width(font, text + '…', tracking) > room:
        text = text[:-1].rstrip()
    return text + '…'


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


def chamfered(canvas, x, y, w, h, cut, fill, outline, corners='all', tags=()):
    """A rectangle with its corners cut at 45 degrees, as the design's plates and status mark;
    `corners` "all" or "nw+se" (the top left and the bottom right, as the status mark)."""
    c = cut
    if corners == 'nw+se':
        pts = [x + c, y, x + w, y, x + w, y + h - c, x + w - c, y + h, x, y + h, x, y + c]
    else:
        pts = [x + c, y, x + w - c, y, x + w, y + c, x + w, y + h - c, x + w - c, y + h,
               x + c, y + h, x, y + h - c, x, y + c]
    return canvas.create_polygon(pts, fill=fill, outline=outline, width=1, tags=tags)


# Hand-drawn widgets

class Widget:
    """The ttk-style state()/instate() pair for the hand-drawn widgets (only "disabled"), and the
    keyboard focus every one of them shows as a 2 DIP line in the focus colour."""

    disabled = False
    focused = False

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

    def watch_focus(self):
        self.bind('<FocusIn>', lambda _: self.set_focus(True))
        self.bind('<FocusOut>', lambda _: self.set_focus(False))

    def set_focus(self, value):
        self.focused = value
        self.redraw()

    def press_keys(self, action):
        """Space and Enter do what a click does."""
        for key in ('<space>', '<Return>'):
            self.bind(key, lambda _e: action() or 'break')


class RoundButton(Widget, tk.Canvas):
    """A button of the design: a flat plate with a 1 DIP edge and spaced capitals. The primary one
    (Sync now, Join) has the violet edge; the rest the neutral one."""

    def __init__(self, master, text, command, font, scale, accent=False, bg=None, width=None, images=None,
                 primary=False):
        self.text, self.command, self.font, self.s = text, command, font, scale
        self.primary, self.fixed = primary, width
        self.hover = self.pressed = False
        tk.Canvas.__init__(self, master, bg=bg or C.panel, highlightthickness=0, bd=0, cursor='hand2', takefocus=1)
        self.bind('<Enter>', lambda _: self.set_hover(True))
        self.bind('<Leave>', lambda _: self.set_hover(False))
        self.bind('<ButtonPress-1>', self.press)
        self.bind('<ButtonRelease-1>', self.click)
        self.watch_focus()
        self.press_keys(self.click)
        self.redraw()

    def set_hover(self, value):
        self.hover = value
        if not value:
            self.pressed = False
        self.redraw()

    def press(self, _event=None):
        self.pressed = not self.disabled
        if not self.disabled:
            self.focus_set()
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
        s, bg = self.s, tk.Canvas.cget(self, 'bg')
        shown, track = self.text.upper(), s(1.6)
        w = max(self.fixed or 0, int(tracked_width(self.font, shown, track)) + s(28) + 2)
        h = s(29)
        active = (self.hover or self.pressed) and not self.disabled
        fill = C.accent_soft if self.primary or active else C.surface
        line = C.accent if self.primary else C.control_edge
        ink = C.accent_text if active else C.text
        if self.disabled:
            fill, line, ink = faded(fill, bg), faded(line, bg), faded(C.disabled_text, bg)
        tk.Canvas.configure(self, width=w, height=h)
        self.delete('all')
        edge = 2 if self.focused else 1
        rounded(self, edge / 2, edge / 2, w - edge / 2, h - edge / 2, s(2), fill=fill,
                outline=C.focus if self.focused else line, width=edge)
        tracked(self, w / 2, h / 2, shown, self.font, ink, track, anchor='center')
        tk.Canvas.configure(self, cursor='arrow' if self.disabled else 'hand2')


class Switch(Widget, tk.Canvas):
    """The design's switch: a round knob on a pill, then its label in spaced capitals; bound to a
    BooleanVar. It is one canvas, so a click anywhere on it flips it."""

    def __init__(self, master, text, variable, command, font, scale, bg=None, images=None):
        self.variable, self.command, self.font, self.s = variable, command, font, scale
        self.text = text.upper()
        self.pad = scale(3)
        s = scale
        self.W = 2 * self.pad + s(42) + s(14) + int(tracked_width(font, self.text, s(1.25))) + 2
        self.H = max(s(26), s(22) + 2 * self.pad)
        tk.Canvas.__init__(self, master, width=self.W, height=self.H, bg=bg or C.panel, highlightthickness=0,
                           bd=0, cursor='hand2', takefocus=1)
        self.bind('<ButtonRelease-1>', self.release)
        self.bind('<ButtonPress-1>', lambda _: self.focus_set() if not self.disabled else None)
        self.watch_focus()
        self.press_keys(self.toggle)
        self.trace = variable.trace_add('write', lambda *_: self.redraw())
        self.bind('<Destroy>', self.forget)
        self.redraw()

    def forget(self, event):
        if event.widget is self:  # a rebuilt window must not leave a trace that draws on a dead canvas
            try:
                self.variable.trace_remove('write', self.trace)
            except tk.TclError:
                pass

    def release(self, event):
        if 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height():
            self.toggle()

    def toggle(self, _event=None):
        if self.disabled:
            return
        self.variable.set(not self.variable.get())
        if self.command:
            self.command()

    def redraw(self):
        on, s, bg = bool(self.variable.get()), self.s, tk.Canvas.cget(self, 'bg')
        self.delete('all')
        x, cy, tw, th, kn = self.pad, self.H / 2, s(42), s(22), s(16)
        track = C.switch_fill if on else C.switch_off
        knob = '#FFFFFF' if on else '#EEEEEE'
        ink = C.text
        if self.disabled:
            track, knob, ink = faded(track, bg), faded(knob, bg), faded(ink, bg)
        if self.focused:
            rounded(self, x - s(3), cy - th / 2 - s(3), x + tw + s(3), cy + th / 2 + s(3), th / 2 + s(3),
                    outline=C.focus, width=2)
        rounded(self, x, cy - th / 2, x + tw, cy + th / 2, th / 2, fill=track, outline=track)
        kx = x + s(3) + (s(20) if on else 0)
        rounded(self, kx, cy - kn / 2, kx + kn, cy + kn / 2, kn / 2, fill=knob, outline=knob)
        tracked(self, x + tw + s(14), cy, self.text, self.font, ink, s(1.25))
        tk.Canvas.configure(self, cursor='arrow' if self.disabled else 'hand2')


class Picker(Widget, tk.Canvas):
    """The game field: the choice, a grey detail (the folder, shortened in the middle to fit), the
    count of games and a chevron, on one line. A click calls `open(self)`, which posts a menu under it."""

    def __init__(self, master, font, detail_font, scale, open, bg=None, images=None):
        self.text, self.detail, self.badge = '', '', ''
        self.font, self.detail_font, self.s, self.open, self.images = font, detail_font, scale, open, images
        self.hover = False
        tk.Canvas.__init__(self, master, bg=bg or C.panel, highlightthickness=0, bd=0, height=scale(34),
                           cursor='hand2', takefocus=1)
        self.bind('<ButtonRelease-1>', lambda e: self.open_menu() if 0 <= e.y < self.winfo_height() else None)
        self.bind('<ButtonPress-1>', lambda _: self.focus_set() if not self.disabled else None)
        self.watch_focus()
        self.press_keys(self.open_menu)
        self.bind('<Configure>', lambda _: self.redraw())

    def open_menu(self):
        if not self.disabled:
            self.open(self)

    def set(self, text, detail='', badge=''):
        self.text, self.detail, self.badge = text, detail, badge
        self.redraw()

    def redraw(self):
        s = self.s
        w, h = max(self.winfo_width(), s(200)), s(34)
        bg = tk.Canvas.cget(self, 'bg')
        self.delete('all')
        edge = 2 if self.focused else 1
        line = C.focus if self.focused else C.control_edge
        ink, quiet = C.text, C.muted
        if self.disabled:
            line, ink, quiet = faded(line, bg), faded(C.disabled_text, bg), faded(C.disabled_text, bg)
        rounded(self, edge / 2, edge / 2, w - edge / 2, h - edge / 2, s(2), fill=C.panel, outline=line, width=edge)
        chevron = self.images.icon('chevron-down', 20, C.accent_text if not self.disabled else C.disabled_text) \
            if self.images else None
        if chevron:
            self.create_image(w - s(11), h / 2, image=chevron, anchor='e')
        right = w - s(36)
        if self.badge:
            bw = measure(self.detail_font, self.badge)
            self.create_text(right, h / 2, text=self.badge, font=self.detail_font, fill=quiet, anchor='e')
            right -= bw + s(14)
        x = s(12)
        self.create_text(x, h / 2, text=fit(self.font, self.text, right - x), font=self.font, fill=ink, anchor='w')
        x += measure(self.font, self.text) + s(24)
        if self.detail and right - x > s(60):
            self.create_text(x, h / 2, text=fit(self.detail_font, self.detail, right - x), font=self.detail_font,
                             fill=quiet, anchor='w')
        tk.Canvas.configure(self, cursor='arrow' if self.disabled else 'hand2')


class LinkButton(Widget, tk.Canvas):
    """A text link in spaced capitals (Show activity, Download), with an optional icon after it."""

    def __init__(self, master, text, command, font, bg=None, fg=None, images=None, icon=None, scale=None):
        self.text, self.command, self.font, self.fg = text, command, font, fg
        self.images, self.glyph, self.s = images, icon, scale
        self.hover = False
        tk.Canvas.__init__(self, master, bg=bg or C.panel, highlightthickness=0, bd=0, cursor='hand2', takefocus=1)
        self.bind('<ButtonRelease-1>', lambda e: self.run() if 0 <= e.x < self.winfo_width() else None)
        self.bind('<Enter>', lambda _: self.set_hover(True))
        self.bind('<Leave>', lambda _: self.set_hover(False))
        self.watch_focus()
        self.press_keys(self.run)
        self.redraw()

    def run(self):
        if not self.disabled and self.command:
            self.command()

    def set_hover(self, value):
        self.hover = value
        self.redraw()

    def configure(self, cnf=None, **kw):
        if 'text' in kw:
            self.text = str(kw.pop('text'))
            self.redraw()
        if 'icon' in kw:
            self.glyph = kw.pop('icon')
            self.redraw()
        if kw or cnf:
            return tk.Canvas.configure(self, cnf, **kw)

    config = configure

    def cget(self, key):
        return self.text if key == 'text' else tk.Canvas.cget(self, key)

    def redraw(self):
        s = self.s or Scale(self)
        self.s = s
        bg = tk.Canvas.cget(self, 'bg')
        shown, track = self.text.upper(), s(1.5)
        colour = self.fg or C.brand_on_page
        if self.hover and not self.disabled:
            colour = C.text
        if self.disabled:
            colour = faded(colour, bg)
        glyph = self.images.icon(self.glyph, 18, colour) if self.images and self.glyph else None
        w = int(tracked_width(self.font, shown, track)) + 2 + (s(18) + s(2) if glyph else 0)
        h = s(27)
        tk.Canvas.configure(self, width=w, height=h)
        self.delete('all')
        tracked(self, 0, h / 2, shown, self.font, colour, track)
        if glyph:
            self.create_image(w, h / 2, image=glyph, anchor='e')
        if self.focused:
            self.create_rectangle(0, h - 2, w, h, fill=C.focus, outline='')
        tk.Canvas.configure(self, cursor='arrow' if self.disabled else 'hand2')


class ThinScroll(tk.Canvas):
    """A slim scrollbar for the activity log: a thumb in the edge colour, no arrows."""

    def __init__(self, master, command, scale, bg=None):
        self.command, self.s, self.first, self.last = command, scale, 0.0, 1.0
        tk.Canvas.__init__(self, master, width=scale(8), bg=bg or C.panel, highlightthickness=0, bd=0)
        self.bind('<Configure>', lambda _: self.redraw())
        self.bind('<ButtonPress-1>', self.drag)
        self.bind('<B1-Motion>', self.drag)

    def set(self, first, last):
        self.first, self.last = float(first), float(last)
        self.redraw()

    def drag(self, event):
        height = max(self.winfo_height(), 1)
        self.command('moveto', max(0.0, min(1.0, event.y / height - (self.last - self.first) / 2)))

    def redraw(self):
        self.delete('all')
        h, s = self.winfo_height(), self.s
        if self.last - self.first >= 1:
            return
        rounded(self, s(2), h * self.first, s(6), max(h * self.last, h * self.first + s(12)), s(2),
                fill=C.control_edge, outline=C.control_edge)


def community_lines(lines):
    """The exchange's lines for the window."""
    return '\n'.join(lines)


def capital(text):
    return text[:1].upper() + text[1:]


def community_row(line):
    """A line of the exchange as (what, [its states]): "EU Normal (Neutral): nothing published yet"
    is ("EU Normal (Neutral)", ["Nothing published yet"]), "Your scans: sent 09.12 06:28, 5 refused"
    is ("Your scans", ["Sent 09.12 06:28", "5 refused"])."""
    if line.startswith('Error '):
        return 'Error', [line[len('Error '):]]
    name, sep, said = line.partition(': ')
    if not sep:
        return line, []
    return name, [capital(part) for part in said.replace(' · ', ', ').split(', ') if part]


# The words that give a state its tone, the most urgent first.
TONE_WORDS = (
    ('danger', ('error', 'refused', 'could not', 'failed')),
    ('warning', ('older than', 'restart', '/reload', 'available', 'is out', 'awaiting', 'yours not published',
                 'development copy')),
    ('success', ('up to date', 'downloaded', 'updated')),
)


def status_tone(text):
    """The palette's name for the tone of a state: danger, warning, success, or muted."""
    low = text.lower()
    for tone, words in TONE_WORDS:
        if any(word in low for word in words):
            return tone
    return 'muted'


def status_colour(text):
    return getattr(C, status_tone(text))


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


def tray_icons(state='idle', mode=None, folder=ASSETS):
    """The tray icon's image files for a status, best first. `mode` is the taskbar's theme: "dark"
    is the light mark for a dark taskbar. The ICO is the last resort."""
    mode = mode or theme.taskbar_theme()
    base = folder/'tray'
    return [base/f'{mode}-{state}-64.png', base/f'{mode}-{state}-48.png', base/f'{mode}-{state}-32.png',
            base/f'{mode}-{state}.ico']


class SectionHead(tk.Canvas):
    """The left part of a section: its icon and name in spaced capitals, and the vertical hairline (the
    horizontal one when the sections are stacked)."""

    def __init__(self, master, win, glyph, title):
        self.win, self.glyph, self.title, self.stacked = win, glyph, title, False
        tk.Canvas.__init__(self, master, bg=C.panel, highlightthickness=0, bd=0, height=win.s(30))
        self.bind('<Configure>', lambda _: self.redraw())

    def redraw(self):
        s, f = self.win.s, self.win.f
        self.delete('all')
        w, h = max(self.winfo_width(), 2), max(self.winfo_height(), s(30))
        if self.stacked:
            size = 22
            image = self.win.img.icon(self.glyph, size)
            if image:
                self.create_image(0, h / 2, image=image, anchor='w')
            tracked(self, s(size + 12), h / 2, self.title.upper(), f['heading'], C.text, s(C.heading_tracking))
            return
        image = self.win.img.icon(self.glyph, 28)
        if image:
            self.create_image(s(10), s(15), image=image, anchor='w')
        tracked(self, s(10 + 28 + 18), s(15), self.title.upper(), f['heading'], C.text, s(C.heading_tracking))
        self.create_line(w - 1, 0, w - 1, h, fill=C.control_edge)


class CheckGrid(tk.Frame):
    """The switches of a section: two columns (1 : 1.3), one when the section is narrow."""

    def __init__(self, master, scale):
        tk.Frame.__init__(self, master, bg=C.panel)
        self.s, self.items, self.cols = scale, [], 2
        self.grid_columnconfigure(0, weight=1, uniform='half')
        self.grid_columnconfigure(1, weight=1, uniform='half')

    def add(self, widget):
        self.items.append(widget)
        self.arrange()

    def set_columns(self, cols):
        if cols != self.cols:
            self.cols = cols
            self.arrange()

    def arrange(self):
        s = self.s
        half = 'half' if self.cols == 2 else ''  # equal halves line the second column up across sections
        self.grid_columnconfigure(0, weight=1, uniform=half)
        self.grid_columnconfigure(1, weight=1 if self.cols == 2 else 0, uniform=half)
        for i, widget in enumerate(self.items):
            row, col = divmod(i, self.cols)
            widget.grid(row=row, column=col, sticky='w', padx=(0, s(14) if self.cols == 2 and col == 0 else 0),
                        pady=(0 if row == 0 else s(4), 0))


class Panel:
    """A section of the window: a plate with cut corners (drawn on the page canvas by the window's
    layout) holding the head at the left and the content at the right."""

    def __init__(self, win, glyph, title):
        self.win = win
        self.frame = tk.Frame(win.bg, bg=C.panel)
        self.item = win.bg.create_window(0, 0, anchor='nw', window=self.frame)
        self.head = SectionHead(self.frame, win, glyph, title)
        self.content = tk.Frame(self.frame, bg=C.panel)
        self.grids, self.wrapping = [], []
        self.action = None
        self.narrow = self.single = None
        self.frame.bind('<Configure>', lambda _: win.request_layout())
        self.restack(False)

    def top(self):
        """The first line of a section and its action: the text goes in the content, the button in
        the head's row (at the right of the content while the head is beside it)."""
        left = tk.Frame(self.content, bg=C.panel)
        left.pack(fill='x')
        if self.action is None:
            self.action = tk.Frame(self.frame, bg=C.panel)
            self.place_action()
        return left, self.action

    def place_action(self):
        s = self.win.s
        if self.action is None:
            return
        if self.narrow:
            self.action.grid(row=0, column=2, sticky='e', padx=(s(14), s(4)), pady=(s(11), s(7)))
        else:
            self.action.grid(row=0, column=2, sticky='ne', padx=(s(14), s(4)), pady=s(11))

    def line(self):
        """A hairline across the content."""
        s = self.win.s
        tk.Frame(self.content, bg=mix(C.control_edge, C.panel, 0.45), height=1).pack(fill='x', pady=s(8))

    def checks(self, top=0):
        grid = CheckGrid(self.content, self.win.s)
        grid.pack(fill='x', pady=(top, 0))
        self.grids.append(grid)
        return grid

    def text(self, parent, variable, font, fg=None, reserve=0, pady=0, anchor='w'):
        """A label of the section that wraps at the content's width less `reserve` DIPs."""
        label = tk.Label(parent, textvariable=variable, font=font, bg=C.panel, fg=fg or C.text, anchor=anchor,
                         justify='left')
        label.pack(anchor='w', pady=pady)
        self.wrapping.append((label, reserve))
        return label

    def note(self, variable, font, fg=None, pady=0, before=None):
        """A note that takes room only while it has something to say."""
        label = tk.Label(self.content, textvariable=variable, font=font, bg=C.panel, fg=fg or C.muted, anchor='w',
                         justify='left')
        place = dict(anchor='w', pady=pady, **({'before': before} if before else {}))

        def show(*_):
            if variable.get():
                label.pack(**place)
            else:
                label.pack_forget()
        self.win.bind_var(label, variable, show)
        self.wrapping.append((label, 0))
        show()
        return label

    def restack(self, narrow, single=None):
        """The wide form puts the head left of the content; a narrower window puts the head (and the
        section's button) above it, and the smallest one has the switches in one column."""
        s = self.win.s
        single = narrow if single is None else single
        if single != self.single:
            self.single = single
            for grid in self.grids:
                grid.set_columns(1 if single else 2)
        if narrow == self.narrow:
            return
        self.narrow = narrow
        self.head.stacked = narrow
        for child in (self.head, self.content):
            child.grid_forget()
        self.frame.grid_columnconfigure(0, weight=0)
        self.frame.grid_columnconfigure(1, weight=1)
        if narrow:
            self.head.configure(height=s(30))
            self.head.grid(row=0, column=0, columnspan=2, sticky='ew', padx=s(4), pady=(s(11), s(7)))
            self.content.grid(row=1, column=0, columnspan=3, sticky='nsew', padx=s(4), pady=(0, s(12)))
        else:
            self.head.configure(width=s(C.label_width), height=s(30))
            self.head.grid(row=0, column=0, sticky='ns', padx=(s(4), 0), pady=s(11))
            self.content.grid(row=0, column=1, sticky='nsew', padx=(s(C.gap * 2), s(4)), pady=s(11))
        self.place_action()
        self.head.redraw()

    def fit(self, width):
        """Wraps the section's texts for a content `width` pixels wide."""
        s = self.win.s
        if self.action is not None and not self.narrow:  # the button's column is beside the content
            width -= self.action.winfo_reqwidth() + s(18)
        for label, reserve in self.wrapping:
            label.configure(wraplength=max(s(120), width - s(reserve) - (s(14) if reserve else 0)))


class StripText(tk.Canvas):
    """The two lines of the community strip: a name in capitals and a quieter line under it."""

    def __init__(self, master, win, title, line):
        self.win, self.title, self.line = win, title, line
        s, f = win.s, win.f
        width = max(tracked_width(f['strong'], title.upper(), s(2.5)), tracked_width(f['small'], line.upper(), s(1.7)))
        tk.Canvas.__init__(self, master, bg=C.panel, highlightthickness=0, bd=0, width=int(width) + 2, height=s(36))
        self.redraw()

    def redraw(self):
        s, f = self.win.s, self.win.f
        self.delete('all')
        tracked(self, 0, s(8), self.title.upper(), f['strong'], C.text, s(2.5))
        tracked(self, 0, s(28), self.line.upper(), f['small'], C.muted, s(1.7))


class Strip:
    """The community strip: its icon, a hairline, the two lines and the Join button. It is laid out
    like a Panel (the window asks for restack and fit) but has no head."""

    def __init__(self, win, command):
        self.win, s, f = win, win.s, win.f
        self.frame = tk.Frame(win.bg, bg=C.panel)
        self.item = win.bg.create_window(0, 0, anchor='nw', window=self.frame)
        self.frame.bind('<Configure>', lambda _: win.request_layout())
        image = win.img.icon('community', 30)
        self.icon = tk.Label(self.frame, image=image, bg=C.panel, bd=0, width=s(30), height=s(30))
        self.icon.grid(row=0, column=0, padx=(s(13), 0), pady=s(10))
        tk.Frame(self.frame, bg=C.control_edge, width=1, height=s(34)).grid(row=0, column=1, padx=(s(19), s(19)))
        StripText(self.frame, win, 'Join our Discord', 'Questions, trading tips and bug reports').grid(
            row=0, column=2, sticky='w')
        self.frame.grid_columnconfigure(3, weight=1)
        self.button = RoundButton(self.frame, 'Join', command, f['button'], s, primary=True, width=s(95))
        self.button.grid(row=0, column=3, sticky='e', padx=(s(14), s(4)))
        self.image = image

    def restack(self, narrow, single=None):
        """The icon lines up with the sections' icons above it."""
        self.icon.grid_configure(padx=(0 if narrow else self.win.s(13), 0))

    def fit(self, width):
        pass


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
        self.site_running = self.site_cancel = False
        self.site_text = tk.StringVar(value='')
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
        self.community_text = tk.StringVar(value='')
        self.log_open = False
        self.tone_name = 'idle'
        # On unless the player switched it off (a saved False is kept).
        self.tray_on = tk.BooleanVar(value=bool(config.get('tray', True)))
        self.tray_key = ('idle', theme.taskbar_theme())
        self.tray = tray.Tray(tray_icons(*self.tray_key), lambda what: self.events.put(('tray', what)))
        self.quitting = False  # Quit from the tray: the window closes for good
        self.spin_angle, self.spinning = 90, False
        self.layout_pending = False
        self.drawn_size = self.header_width = None
        self.header_bottom = 0
        self.last_total = None
        self.bg = None
        self.picker_state = ('Looking for WoW Forever…', '', '')
        s = self.s = Scale(root)
        self.f = fonts(root, s)
        self.img = Images(root, s)

        root.title(PRODUCT)
        root.protocol('WM_DELETE_WINDOW', self.close)
        self.width = min(s(WINDOW_WIDTH), max(s(520), root.winfo_screenwidth() - s(60)))
        root.geometry(f'{self.width}x{min(s(840), root.winfo_screenheight() - s(90))}')
        root.minsize(s(380), s(320))
        self.window_style()
        root.after(100, self.window_style)  # once the window exists for Windows, the title bar follows the theme
        root.bind_all('<MouseWheel>', self.wheel)

        self.build()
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
        self.theme_job = root.after(1000, self.watch_theme)
        if getattr(args, 'tray', False):
            self.start_hidden()

    # Building

    def bind_var(self, widget, variable, callback):
        """Calls `callback` when `variable` changes, for as long as `widget` lives (a rebuilt window
        must not leave traces that draw on destroyed widgets)."""
        trace = variable.trace_add('write', callback)

        def forget(event):
            if event.widget is widget:
                try:
                    variable.trace_remove('write', trace)
                except tk.TclError:
                    pass
        widget.bind('<Destroy>', forget, add='+')

    def add_panel(self, glyph, title):
        panel = Panel(self, glyph, title)
        self.panels.append(panel)
        return panel

    def build(self):
        """All the widgets of the window in the current theme, on a new page canvas. A change of theme
        builds them again; what they show lives in the variables of this object, not in them."""
        s, f, img, root = self.s, self.f, self.img, self.root
        root.configure(bg=C.bg)
        self.bg = tk.Canvas(root, highlightthickness=0, bd=0, bg=C.bg, yscrollincrement=s(24))
        self.bg.pack(fill='both', expand=True)
        self.bg.bind('<Configure>', lambda _: self.request_layout())
        self.drawn_size = self.header_width = None
        self.panels = []

        # Game: one picker for every installation (each its own profile: market, state, addon backups).
        game = self.add_panel('game', 'Game')
        self.candidates = getattr(self, 'candidates', [])  # several installations found and none chosen yet
        self.picker = Picker(game.content, f['body'], f['body'], s, self.open_game_menu, images=img)
        self.picker.pack(fill='x')
        self.picker.set(*self.picker_state)
        game.note(self.path_text, f['hint'], pady=(s(5), 0))
        self.game_menu = tk.Menu(root, tearoff=0, font=f['body'], bg=C.panel, fg=C.text, activebackground=C.accent_soft,
                                 activeforeground=C.accent_text, bd=0, relief='flat')

        # Sharing: the GitHub account and the switch that needs it.
        sharing = self.add_panel('sharing', 'Sharing')
        left, right = sharing.top()
        self.login_button = RoundButton(right, 'Sign in with GitHub', self.sign_in_or_out, f['button'], s)
        self.login_button.pack()
        sharing.text(left, self.account_text, f['body'], pady=(s(4), 0))
        self.code_box = tk.Frame(sharing.content, bg=C.surface, padx=s(14), pady=s(8))
        tk.Label(self.code_box, textvariable=self.code_text, font=f['code'], bg=C.surface, fg=C.accent_text).pack(
            anchor='w')
        tk.Label(self.code_box, text='Copied. Paste it on the page that opened and approve Auction Codex Sync.',
                 font=f['hint'], bg=C.surface, fg=C.muted, justify='left', wraplength=s(330)).pack(anchor='w')
        self.code_before = checks = sharing.checks(top=s(8))
        site_row = tk.Frame(sharing.content, bg=C.panel)
        site_row.pack(fill='x', pady=(s(10), 0), before=checks)
        self.site_button = RoundButton(site_row, 'Sign in to the site', self.site_in_or_out, f['button'], s)
        self.site_button.pack(side='right')
        tk.Label(site_row, textvariable=self.site_text, font=f['body'], bg=C.panel, fg=C.text, justify='left',
                 wraplength=s(300)).pack(side='left', anchor='w')
        self.refresh_site_state()
        self.share_button = Switch(checks, 'Share my full scans', self.share, self.options_changed, f['switch'], s)
        checks.add(self.share_button)
        sharing.note(self.share_hint, f['hint'], pady=(s(5), 0))

        # Updater: the addon and this app, side by side, and how they are kept current.
        updater = self.add_panel('updater', 'Updater')
        left, right = updater.top()
        self.update_button = RoundButton(right, 'Check now', self.update_pressed, f['button'], s)
        self.update_button.pack()
        self.update_button.state(['disabled'])
        versions = tk.Frame(left, bg=C.panel)
        versions.pack(anchor='w', fill='x', pady=(s(2), 0))
        versions.grid_columnconfigure(0, minsize=s(76))
        for r, (name, var) in enumerate((('Addon', self.addon_text), ('Sync app', self.helper_text))):
            pad = (0 if r == 0 else s(3), 0)
            tk.Label(versions, text=name, font=f['version'], bg=C.panel, fg=C.muted, anchor='w').grid(
                row=r, column=0, sticky='w', pady=pad)
            cell = tk.Frame(versions, bg=C.panel)
            cell.grid(row=r, column=1, sticky='w', pady=pad)
            # "0x35b (beta) — updated, restart the game": the version, then its state in its tone
            value = tk.Label(cell, font=f['version'], bg=C.panel, fg=C.text, anchor='w')
            dot = tk.Label(cell, font=f['version'], bg=C.panel, fg=C.muted)
            said = tk.Label(cell, font=f['version'], bg=C.panel, fg=C.muted, anchor='w', justify='left')
            for label in (value, dot, said):
                label.pack(side='left')
            updater.wrapping.append((said, 76 + 120 + (90 if r == 1 else 0)))

            def show_version(*_, var=var, value=value, dot=dot, said=said):
                version, sep, state = var.get().partition(' — ')
                value.configure(text=version)
                dot.configure(text=' · ' if sep else '')
                said.configure(text=capital(state), fg=status_colour(state))
            self.bind_var(value, var, show_version)
            show_version()
            if r == 1:
                self.helper_link = LinkButton(cell, '', self.helper_action, f['link'], fg=C.accent_text, scale=s)
        updater.line()
        checks = updater.checks()
        checks.add(Switch(checks, 'Install automatically', self.update_auto, self.addon_options_changed, f['switch'], s))
        checks.add(Switch(checks, 'Beta versions', self.beta, self.beta_changed, f['switch'], s))

        # Prices: the community exchange.
        prices = self.add_panel('prices', 'Prices')
        left, right = prices.top()
        self.sync_button = RoundButton(right, 'Sync now', lambda: self.start_sync(force=True), f['button'], s,
                                       primary=True)
        self.sync_button.pack()
        self.sync_button.state(['disabled'])
        head = tk.Frame(left, bg=C.panel)
        head.pack(anchor='w', pady=(s(3), 0))
        main = tk.Label(head, font=f['scanhead'], bg=C.panel, fg=C.text)
        rest = tk.Label(head, font=f['body'], bg=C.panel, fg=C.muted)
        main.pack(side='left')
        rest.pack(side='left', padx=(s(6), 0))

        def show_last(*_):
            first, _sep, after = self.last_sync.get().partition(' · ')
            main.configure(text=first)
            rest.configure(text=('· ' + after) if after else '')
        self.bind_var(main, self.last_sync, show_last)
        show_last()
        block = tk.Frame(prices.content, bg=C.panel)
        block.pack(fill='x')
        rule = tk.Frame(block, bg=mix(C.control_edge, C.panel, 0.45), height=1)
        rows = tk.Frame(block, bg=C.panel)
        rows.grid_columnconfigure(0, weight=1)

        def show_rows(*_):
            """One row per line of the exchange: the house at the left, its state at the right."""
            for child in rows.winfo_children():
                child.destroy()
            lines = [line for line in self.community_text.get().split('\n') if line]
            if not lines:
                rule.pack_forget()
                rows.pack_forget()
                return
            rule.pack(fill='x', pady=s(8))
            rows.pack(fill='x')
            for r, line in enumerate(lines):
                name, parts = community_row(line)
                pad = (0 if r == 0 else s(4), 0)
                tk.Label(rows, text=name, font=f['hint'], bg=C.panel, fg=C.text, anchor='w').grid(
                    row=r, column=0, sticky='w', pady=pad)
                cell = tk.Frame(rows, bg=C.panel)
                cell.grid(row=r, column=1, sticky='e', padx=(s(14), 0), pady=pad)
                for i, part in enumerate(parts):
                    if i:
                        tk.Label(cell, text='·', font=f['hint'], bg=C.panel, fg=C.muted).pack(side='left', padx=s(4))
                    tk.Label(cell, text=part, font=f['hint'], bg=C.panel, fg=status_colour(part)).pack(side='left')
        self.bind_var(rows, self.community_text, show_rows)
        show_rows()
        prices.line()
        checks = prices.checks()
        self.auto_button = Switch(checks, 'Sync automatically', self.auto, self.options_changed, f['switch'], s)
        self.tray_button = Switch(checks, 'Keep running in the tray', self.tray_on, self.tray_changed, f['switch'], s)
        # Start with Windows: the registry entry is the setting (autostart), so it is read, not saved.
        self.autostart_on = getattr(self, 'autostart_on', None) or tk.BooleanVar(value=autostart.enabled())
        self.autostart_button = Switch(checks, 'Start with Windows in the tray', self.autostart_on,
                                       self.autostart_changed, f['switch'], s)
        for button in (self.auto_button, self.tray_button, self.autostart_button):
            checks.add(button)
        if not tray.available():
            self.tray_button.state(['disabled'])
        if not autostart.available():
            self.autostart_button.state(['disabled'])
        elif self.autostart_on.get() and not getattr(self, 'built', False) and autostart.refresh():
            self.core.log('Start with Windows now starts this copy of the helper.')  # moved or updated: point here
        self.built = True

        # The community, between the settings and the footer.
        self.discord = Strip(self, self.open_discord)
        self.panels.append(self.discord)

        # The activity log behind the footer's link.
        self.log_frame = tk.Frame(self.bg, bg=C.panel)
        self.output = tk.Text(self.log_frame, width=1, height=8, wrap='word', state='disabled', font=f['log'],
                              relief='flat', bg=C.panel, fg=C.muted, bd=0, padx=s(4), pady=s(14), highlightthickness=0,
                              insertbackground=C.text, selectbackground=C.accent_soft, selectforeground=C.text)
        scroll = ThinScroll(self.log_frame, self.output.yview, s)
        self.output.configure(yscrollcommand=scroll.set)
        scroll.pack(side='right', fill='y', padx=(0, s(4)), pady=s(6))
        self.output.pack(side='left', fill='both', expand=True)
        self.log_item = None
        self.picker_state = None

    def window_style(self):
        """The title bar and the window icon follow the theme (the icon is the design's emblem)."""
        try:
            self.icon_images = window_icons(self.root, self.img)
            self.icon_image = self.icon_images[0] if self.icon_images else None
        except tk.TclError:
            pass
        theme.set_title_bar(self.root, C.dark)

    def watch_theme(self):
        """Once a second: has Windows switched its mode (or the taskbar's)? Nothing is restarted."""
        self.theme_job = self.root.after(1000, self.watch_theme)
        try:
            name = theme.system_theme()
            if name != C.name and not self.closing:
                self.apply_theme(name)
            self.refresh_tray_icon()
        except tk.TclError:
            pass

    def snapshot(self):
        """What the widgets hold that no variable does, kept across a rebuild."""
        names = ('picker', 'login_button', 'site_button', 'update_button', 'sync_button', 'share_button', 'auto_button',
                 'tray_button', 'autostart_button')
        return {
            'picker': (self.picker.text, self.picker.detail, self.picker.badge),
            'disabled': {name: getattr(self, name).disabled for name in names},
            'login': self.login_button.text, 'update': self.update_button.text,
            'link': (self.helper_link.text, bool(self.helper_link.winfo_manager())),
            'code': bool(self.code_box.winfo_manager()),
            'log': self.output.get('1.0', 'end-1c'),
        }

    def apply_theme(self, name):
        """Switches to the theme `name` at once: the palette, every widget, the icons, the title bar."""
        snap = self.snapshot()
        if not C.use(name):
            return
        self.picker_state = snap['picker']
        old = self.bg
        self.bg = None
        old.destroy()
        self.build()
        for widget, disabled in snap['disabled'].items():
            getattr(self, widget).state(['disabled'] if disabled else ['!disabled'])
        self.login_button.configure(text=snap['login'])
        self.update_button.configure(text=snap['update'])
        text, shown = snap['link']
        if shown:
            self.helper_link.configure(text=text)
            self.helper_link.pack(side='left', padx=(self.s(8), 0))
        if snap['code']:
            self.show_code()
        if snap['log']:
            self.output.configure(state='normal')
            self.output.insert('end', snap['log'])
            self.output.see('end')
            self.output.configure(state='disabled')
        self.window_style()
        self.layout()
        self.draw_status()

    def refresh_tray_icon(self):
        """The tray icon shows the status, in the colours that suit the taskbar."""
        key = (TRAY_STATES.get(self.tone_name, 'idle'), theme.taskbar_theme())
        if key != self.tray_key:
            self.tray_key = key
            self.tray.set_icon(tray_icons(*key))

    def show_code(self):
        self.code_box.pack(anchor='w', fill='x', pady=(self.s(8), 0), before=self.code_before)

    def wheel(self, event):
        """The mouse wheel scrolls the page when the window is shorter than its content."""
        c = self.bg
        if c is None or isinstance(event.widget, tk.Text):
            return
        try:
            region = c.cget('scrollregion').split()
            if len(region) == 4 and float(region[3]) > c.winfo_height() + 1:
                c.yview_scroll(-int(event.delta / 120) * 3, 'units')
        except (tk.TclError, ValueError):
            pass

    # Drawing

    def draw_background(self, w, h):
        """The page: the design's grain tile over the whole canvas (flat colour without the file)."""
        c = self.bg
        c.delete('backdrop')
        tile = self.img.texture()
        if tile:
            tw, th = tile.width(), tile.height()
            for y in range(0, h, th):
                for x in range(0, w, tw):
                    c.create_image(x, y, image=tile, anchor='nw', tags='backdrop')
        else:
            c.create_rectangle(0, 0, w, h, fill=C.bg, outline='', tags='backdrop')
        c.tag_lower('backdrop')

    def margins(self, w):
        """(page margin, stacked?) at a window `w` pixels wide: 28 DIPs, 16 under 850, 12 under 600."""
        dips = w / self.s.k
        return self.s(28 if dips >= 850 else 16 if dips >= 600 else 12), dips < 600

    def draw_header(self, w):
        """The brand line: the wordmark and its tag, a hairline, the product's name and what it does,
        and the status at the right. The emblem is in the title bar only."""
        c, s, f = self.bg, self.s, self.f
        c.delete('header')
        margin, stacked = self.margins(w)
        left = margin + (0 if stacked else s(10))
        right = w - margin - (0 if stacked else s(10))
        cy = s(40)
        tags = ('header',)
        x = left
        x += tracked(c, x, s(32), 'AUCTION', f['wordmark'], C.text, s(1.5), tags=tags)
        x += s(1.5) + measure(f['wordmark'], ' ') + s(1.5)
        x += tracked(c, x, s(32), 'CODEX', f['wordmark'], C.brand_on_page, s(1.5), tags=tags)
        tag = tracked(c, left, s(54), TAGLINE.upper(), f['tag'], C.page_muted, s(3.4), tags=tags)
        block = max(x - left, tag)

        # The status, at the right: the tone's icon (a turning ring while busy) and the text.
        text, tone = self.status.get(), self.tone_name
        track = s(2)
        inner = s(26) + s(19) + s(8) + 2
        top_room = max(s(150), min(s(420), int((right - left) * (0.62 if stacked else 0.4))))
        shown = tracked_fit(f['status'], text.upper(), track, top_room - inner)
        bw, bh = int(tracked_width(f['status'], shown, track)) + inner, s(33)
        bx, by = right - bw, cy - bh / 2
        chamfered(c, bx + 0.5, by + 0.5, bw - 1, bh - 1, s(5), C.panel, C.control_edge, 'nw+se', tags=tags)
        ix = bx + 1 + s(13)
        if tone == 'busy':
            r = s(7.5)
            self.spin_at = (ix + s(9.5), cy, r, C.accent_text)
            self.spin_shown = None
            if smooth.available():
                c.create_image(0, 0, anchor='nw', tags=('header', 'spinner'))
                self.show_spinner()
            else:
                ox, oy = self.spin_at[0], cy
                c.create_oval(ox - r, oy - r, ox + r, oy + r, outline=C.control_edge, width=s(2), tags=tags)
                c.create_arc(ox - r, oy - r, ox + r, oy + r, start=self.spin_angle, extent=110, style='arc',
                             outline=C.accent_text, width=s(2), tags=('header', 'spinner'))
        else:
            image = self.img.icon(TONE_ICONS.get(tone, 'info'), 19)
            if image:
                c.create_image(ix, cy, image=image, anchor='w', tags=tags)
        tracked(c, ix + s(19) + s(8), cy, shown, f['status'], C.text, track, tags=tags)

        # The product: its name and what it does.
        if stacked:
            px, room, ty, cap = left, right - left, s(78), s(98)
            self.header_bottom = s(118)
        else:
            rule = left + block + s(24)
            c.create_line(rule, s(21), rule, s(61), fill=C.page_line, tags=tags)
            px, room, ty, cap = rule + 1 + s(24), bx - s(16) - (rule + 1 + s(24)), s(31), s(52)
            self.header_bottom = s(78)
        tracked(c, px, ty, tracked_fit(f['product'], HEADER_NAME.upper(), s(3), room), f['product'], C.text, s(3), tags=tags)
        tracked(c, px, cap, tracked_fit(f['caption'], SUBTITLE.upper(), s(1.8), room), f['caption'], C.page_muted,
                s(1.8), tags=tags)
        c.tag_raise('header')

    def draw_status(self):
        w = self.bg.winfo_width()
        self.draw_header(w if w > 1 else self.width)
        text = self.status.get()
        if text != getattr(self, 'tray_text', None):
            self.tray_text = text
            self.tray.title(text)

    def request_layout(self):
        """Lays the window out once the current events are handled: a resize sends Configure from the
        canvas and the plates both, and each layout moved items that sent more of them."""
        if not self.layout_pending:
            self.layout_pending = True
            self.root.after_idle(self.layout_now)

    def layout_now(self):
        self.layout_pending = False
        self.layout()

    def layout(self):
        c, s, root = self.bg, self.s, self.root
        if c is None:
            return
        cw = c.winfo_width()
        w = cw if cw > 1 else self.width
        margin, narrow = self.margins(w)
        pw, cut, gap = w - 2 * margin, s(C.cut), s(C.gap)
        if self.header_width != (w, C.name):
            self.header_width = (w, C.name)
            self.draw_header(w)
        y = self.header_bottom
        c.delete('plate')
        stacked = w / s.k < STACK_BELOW  # the sections' heads go above their content
        label = 0 if stacked else s(C.label_width) + 2 * gap
        for panel in self.panels:
            panel.restack(stacked, narrow)
            panel.fit(pw - 2 * cut - s(8) - label)
            panel.frame.update_idletasks()
            h = panel.frame.winfo_reqheight() + 2
            chamfered(c, margin + 0.5, y + 0.5, pw - 1, h - 1, cut, C.panel, C.panel_edge, tags='plate')
            c.coords(panel.item, margin + cut, y + 1)
            c.itemconfigure(panel.item, width=pw - 2 * cut)
            y += h + gap

        # The footer: a hairline, what to do in game, and the link to the activity log.
        c.delete('footer')
        tags = ('footer',)
        c.create_line(margin, y + 0.5, w - margin, y + 0.5, fill=C.page_line, tags=tags)
        mid = y + s(8) + s(13)
        info = self.img.icon('info', 20)
        x = margin + s(5)
        if info:
            c.create_image(x, mid, image=info, anchor='w', tags=tags)
        tracked(c, x + s(20) + s(13), mid, '/reload in game to read new prices', self.f['foot'], C.page_muted,
                s(0.5), tags=tags)
        word = 'Hide activity' if self.log_open else 'Show activity'
        chevron = self.img.icon('chevron-down' if self.log_open else 'chevron-right', 18, C.brand_on_page)
        edge = w - margin - s(5)
        if chevron:
            c.create_image(edge, mid, image=chevron, anchor='e', tags=tags + ('flink',))
            edge -= s(20)
        width = tracked(c, edge, mid, word.upper(), self.f['link'], C.brand_on_page, s(1.5), anchor='e',
                        tags=tags + ('flink',))
        c.create_rectangle(edge - width - s(4), mid - s(14), w - margin, mid + s(14), outline='', fill='',
                           tags=tags + ('flink',))
        c.tag_bind('flink', '<ButtonRelease-1>', lambda _: self.toggle_log())
        c.tag_bind('flink', '<Enter>', lambda _: c.configure(cursor='hand2'))
        c.tag_bind('flink', '<Leave>', lambda _: c.configure(cursor=''))
        bottom = y + s(8) + s(26)
        if self.log_open:
            if self.log_item is None:
                self.log_item = c.create_window(0, 0, anchor='nw', window=self.log_frame)
            # never taller than the screen: the log gives way first
            room = root.winfo_screenheight() - s(110) - (bottom + s(12) + s(28))
            log_h = max(s(76), min(s(190), room))
            top = bottom + s(8)
            chamfered(c, margin + 0.5, top + 0.5, pw - 1, log_h - 1, cut, C.panel, C.panel_edge, tags='plate')
            c.coords(self.log_item, margin + cut, top + 1)
            c.itemconfigure(self.log_item, width=pw - 2 * cut, height=log_h - 2)
            bottom = top + log_h
        elif self.log_item is not None:
            c.delete(self.log_item)
            self.log_item = None
        total = bottom + s(12)
        view = c.winfo_height()
        c.configure(scrollregion=(0, 0, w, max(total, view)))
        # The grain changes only with the size (and the theme, which builds a new canvas).
        if self.drawn_size != (w, max(total, view)):
            self.drawn_size = (w, max(total, view))
            self.draw_background(w, max(total, view))
        c.tag_raise('plate')
        c.tag_raise('header')
        target = min(total, max(s(320), root.winfo_screenheight() - s(90)))
        mapped = root.winfo_ismapped()
        if total != self.last_total or not mapped:
            self.last_total = total
            if abs(root.winfo_height() - target) > 2 or not mapped:
                root.geometry(f'{root.winfo_width() if mapped else self.width}x{target}')
        if total <= view:
            c.yview_moveto(0)
        root.minsize(s(380), target)

    def tone(self, name):
        self.tone_name = name
        self.draw_status()
        self.refresh_tray_icon()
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
            p.create_oval(x - r, y - r, x + r, y + r, outline=C.control_edge, width=s(2))
            p.create_arc(x - r, y - r, x + r, y + r, start=angle, extent=110, outline=tone, width=s(2))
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
        self.layout()

    def set_busy(self, value):
        self.busy = value
        self.picker.state(['disabled'] if value or self.updating else ['!disabled'])
        self.refresh_share_state()
        self.sync_button.state(['disabled'] if value or not self.game else ['!disabled'])
        self.site_button.state(['disabled'] if value and not self.site_running else ['!disabled'])
        if value:
            self.tone('busy')

    # Addon updates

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
        self.picker.state(['disabled'])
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

    # Auction Codex Sync's own updates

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

    # Installations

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
        if self.busy or self.updating or self.closing:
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
        if self.busy or self.updating or not active or len(self.config.get('installs') or []) <= 1:
            return
        if ask and not messagebox.askyesno('Remove installation', f'Stop syncing {active["game"]}?\n\nThe game '
                                           'folder and its files stay; you can add it again from this list.', parent=self.root):
            return
        config = copy.deepcopy(self.config)
        profiles.remove_install(config, active['id'])
        self.select_game(config['game'], config)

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

    # GitHub sign-in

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

    # Site sign-in: prices and plans into the game, the journal back

    def refresh_site_state(self):
        if self.site_running:
            self.site_button.configure(text='Cancel')
            return
        linked = site_link.load_token(self.folder) is not None
        self.site_button.configure(text='Sign out of the site' if linked else 'Sign in to the site')
        self.site_text.set('Site linked: hourly prices and your plans come into the game.' if linked
                           else 'Not linked to the site')

    def site_in_or_out(self):
        site, agent = site_link.site_url(self.config), f'AuctionCodexSync/{self.core.VERSION}'
        if self.site_running:
            self.site_cancel = True
            return
        if self.busy or self.closing:
            return
        if site_link.load_token(self.folder):
            # A transfer could otherwise put the old plans back after logout.
            self.set_busy(True)
            self.status.set('Signing out of the site…')
            game = self.game

            def leave():
                try:
                    ended = site_link.sign_out(self.folder, game, site, agent, self.config)
                    message = ('Signed out of the site. Use /reload to clear plans in game.' if ended else
                               'Signed out locally. Revoke the device on the site when back online.')
                    self.events.put(('site_left', message))
                except Exception as error:
                    self.events.put(('site_leave_error', self.core.describe(error)))
            threading.Thread(target=leave, daemon=True).start()
            return
        self.site_running, self.site_cancel = True, False
        self.site_text.set('Asking the site for a code…')
        self.refresh_site_state()

        def work():
            try:
                device = site_link.start(site, agent)
                self.events.put(('site_code', device))
                token = site_link.wait_for_token(site, device, cancelled=lambda: self.site_cancel or self.closing,
                                                 agent=agent)
                site_link.save_token(self.folder, token)
                self.events.put(('site_done', 'Linked to the site. Prices and plans come in at the next sync.'))
            except Exception as error:
                self.events.put(('site_done', f'Not linked to the site: {self.core.describe(error)}.'))
        threading.Thread(target=work, daemon=True).start()

    def login_finished(self):
        self.login_running = False
        self.refresh_share_state()

    # Game and sync

    def discover(self):
        def work():
            try:
                explicit = self.args.game or os.environ.get('ACX_GAME') or os.environ.get('FF_GAME')
                given = explicit or self.config.get('game')
                try:
                    game = self.core.find_game(given)
                except GameNotFound:
                    candidates = moved_candidates(given) if given and not explicit else []
                    if candidates:
                        raise MovedGame(candidates)
                    raise
                self.events.put(('game', game))
            except (GameNotFound, AmbiguousGame) as error:
                self.events.put(('setup', error))
            except Exception as error:
                self.events.put(('setup', GameNotFound(str(error))))
        threading.Thread(target=work, daemon=True).start()

    def select_game(self, value, config=None):
        if self.busy or self.updating or self.closing:
            return
        game = normalize_game(value)
        if game is None:
            messagebox.showerror('Choose WoW Forever', 'Choose the Forever game folder or its parent installation folder.', parent=self.root)
            return
        changed = self.game is None or not profiles.same_path(self.game, game)
        # Commit a switch or removal only after the new profile list is on disk.
        if config is None:
            config = copy.deepcopy(self.config)
        try:
            profiles.add_install(config, game)
            self.core.save_json(self.folder/'config.json', config)
        except OSError as error:
            self.status.set(f'Could not save this folder: {error}')
            return
        self.config.update(config)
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
        self.config['automatic'] = self.auto.get()
        if not self.args.download_only:
            self.config['upload'] = self.share.get()
        try:
            self.core.save_json(self.folder/'config.json', self.config)
        except OSError as error:
            self.status.set(f'Could not save options: {error}')
            self.tone('warn')
            return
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
                        state, state_path, None, share, self.config, download_only=self.args.download_only)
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
                if isinstance(value, (AmbiguousGame, MovedGame)):
                    self.candidates = [str(p) for p in value.candidates]
                    self.picker.set('Choose an installation…')
                    self.path_text.set('1 installation found' if len(self.candidates) == 1
                                       else f'{len(self.candidates)} installations found')
            elif kind in ('addon', 'addon_error'):
                self.updating = False
                self.picker.state(['disabled'] if self.busy else ['!disabled'])
                if kind == 'addon':
                    self.show_addon(value)
                else:
                    self.addon_text.set('Could not check for updates')
                    self.core.log(f'Addon update: {value}.')
                    self.refresh_update_button()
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
                self.show_code()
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
            elif kind == 'site_code':
                code, url = value['user_code'], value['verification_uri']
                try:
                    self.root.clipboard_clear()
                    self.root.clipboard_append(code)
                except tk.TclError:
                    pass
                self.site_text.set(f'Type {code} on the page that opened (copied).')
                self.core.log(f'Site: type the code {code} at {url} while signed in there (copied; the page is opening).')
                webbrowser.open(url)
            elif kind in ('site_left', 'site_leave_error'):
                self.set_busy(False)
                self.refresh_site_state()
                self.status.set(value)
                self.tone('ok' if kind == 'site_left' else 'error')
                self.core.log(value)
            elif kind == 'site_done':
                self.site_running = False
                self.site_button.state(['disabled'] if self.busy else ['!disabled'])
                self.core.log(value)
                self.refresh_site_state()
                if 'Linked' in value:
                    self.start_sync(force=True)
            elif kind == 'login_error':
                self.core.log(f'Not signed in: {value}.')
                self.login_finished()
            elif kind in ('synced', 'error'):
                self.set_busy(False)
                self.refresh_site_state()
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
        if self.closing and not (self.busy or self.updating or self.helper_running):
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
        if self.busy or self.updating or self.helper_running:
            self.closing = True
            self.auto.set(False)
            self.status.set('Finishing the current operation before closing…')
        else:
            self.destroy()

    def destroy(self):
        if getattr(self, 'poll_job', None):
            self.root.after_cancel(self.poll_job)
        if getattr(self, 'theme_job', None):
            self.root.after_cancel(self.theme_job)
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
