"""Small desktop front end. Tk owns the UI; one worker owns each sync operation.

The look is the Quiet Terminal design system (assets/theme/tokens.json): a graphite (dark) or silver
(light) window with grain, plates with cut corners, hairlines and one violet accent. The theme follows
Windows' app mode and changes while the window is open. The widgets draw themselves on canvases from the
palette (theme.py). The optional classic appearance uses the original blue and white card and PNG
artwork with the same controls, account state and workers. Both modes use the same Windows tray.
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

SOURCES = {'helper': '', 'gh': ' (GitHub CLI)', 'environment': ' (environment)', 'config': ' (config.json)'}

# The design system's pictures; PyInstaller unpacks them under sys._MEIPASS/assets.
ASSETS = theme.ASSETS

C = theme.Palette()  # the colours of the current theme: C.panel, C.text, ...
DISCORD = 'https://discord.gg/6MqMFwWHwx'  # the addon's community
PRODUCT = 'Forever Flip Sync'
WINDOW_WIDTH = 780  # DIPs: one column of sections, as compact as the content allows
ACTION_WIDTH = 138  # DIPs, shared by the primary action and each section's right column
HEADER_NAME = 'Sync'  # beside the Forever Flip wordmark, which already names the rest
SUBTITLE = 'Prices and updates'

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
        if C.classic and name == 'chevron-right':
            return self.classic(name, px)
        key = ('icon', C.name, name, px, color)
        if key not in self.cache:
            mode = 'light' if C.classic else C.name
            image = svgicon.render(mode, name, px, color, self.folder) if smooth.available() else None
            self.cache[key] = smooth.ImageTk.PhotoImage(image, master=self.root) if image is not None else None
        return self.cache[key]

    def classic(self, name, width=None):
        """Fit the original 4x masters to this DPI. Stretch only a button's flat middle."""
        key = ('classic', name, width)
        if key not in self.cache:
            result = None
            if smooth.available():
                from PIL import Image
                try:
                    with Image.open(self.folder/'classic'/f'{name}.png') as source:
                        w, h = self.scale(source.width / 4), self.scale(source.height / 4)
                        image = source.convert('RGBA').resize((w, h), Image.LANCZOS)
                        if width and name.startswith('button-') and width != w:
                            cap = min(self.scale(12), width // 2, w // 2)
                            strip = image.crop((cap, 0, cap + 1, h)).resize((width, h))
                            strip.paste(image.crop((0, 0, cap, h)), (0, 0))
                            strip.paste(image.crop((w - cap, 0, w, h)), (width - cap, 0))
                            image = strip
                        elif width and width != w:
                            image = source.resize((width, round(width * source.height / source.width)), Image.LANCZOS)
                        result = smooth.ImageTk.PhotoImage(image, master=self.root)
                except (OSError, tk.TclError):
                    pass
            self.cache[key] = result
        return self.cache[key]

    def app_icon(self, size):
        """The window icon of the current theme: a PNG file of the design system."""
        if C.classic:
            return self.classic('app-icon', size)
        key = ('app', C.name, size)
        if key not in self.cache:
            path = self.folder/'app'/f'{C.name}-{size}.png'
            try:
                self.cache[key] = tk.PhotoImage(master=self.root, file=str(path)) if path.is_file() else None
            except tk.TclError:
                self.cache[key] = None
        return self.cache[key]

    def wordmark(self):
        """Render the project's lettering at this display's scale from the 4x master."""
        key = ('wordmark', C.name, self.scale.k)
        if key not in self.cache:
            image = None
            if smooth.available():
                from PIL import Image
                try:
                    with Image.open(self.folder/'app'/f'wordmark-{C.name}.png') as source:
                        size = (self.scale(178), self.scale(18))
                        image = smooth.ImageTk.PhotoImage(source.resize(size, Image.LANCZOS), master=self.root)
                except (OSError, tk.TclError):
                    pass
            self.cache[key] = image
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
        'wordmark': (base, px(23), 'bold'),
        'classic_title': (base, px(21), 'bold'), 'join': (base, px(15), 'bold'),
        'product': (base, px(15), 'bold'), 'caption': (base, px(10)),
        'status': (semi, px(12)), 'heading': (base, px(13), 'bold'),
        'body': (base, px(13)), 'bold': (semi, px(13)), 'hint': (base, px(12)),
        'button': (semi, px(13)), 'switch': (base, px(13)), 'link': (semi, px(13)),
        'source': (semi, px(14)), 'column': (semi, px(12)),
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
    """Fixed action column, with a solid accent for the main action."""

    def __init__(self, master, text, command, font, scale, accent=False, bg=None, width=None, images=None,
                 primary=False):
        self.text, self.command, self.font, self.s = text, command, font, scale
        self.primary, self.fixed = primary, width
        self.images = images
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
        w = max(self.fixed or s(122 if C.classic else ACTION_WIDTH), measure(self.font, self.text) + s(20))
        h = s(31 if C.classic else 34)
        active = (self.hover or self.pressed) and not self.disabled
        fill = C.accent_soft if active else C.surface
        line = C.accent if active else mix(C.control_edge, C.surface, 0.26)
        ink = C.accent_text if active else C.text
        if C.classic:
            ink = C.accent_text if self.primary or active else C.text
        elif self.primary:
            fill = mix(C.primary_fill, C.accent, 0.38) if active else C.primary_fill
            line, ink = C.accent, C.primary_ink
        if self.pressed:
            fill = mix(fill, '#000000', 0.15)
        if self.disabled:
            fill, line, ink = faded(fill, bg), faded(line, bg), C.disabled_text
        tk.Canvas.configure(self, width=w, height=h)
        self.delete('all')
        edge = 2 if self.focused else 1
        state = 'disabled' if self.disabled else 'pressed' if self.pressed else 'hover' if self.hover else 'default'
        image = self.images.classic(f'button-{state}', w) if C.classic and self.images else None
        if image:
            self.create_image(0, 0, image=image, anchor='nw')
        if not image or self.focused:
            rounded(self, edge / 2, edge / 2, w - edge / 2, h - edge / 2, s(7 if C.classic else 4),
                    fill='' if image else fill, outline=C.focus if self.focused else line, width=edge)
        self.create_text(w / 2, h / 2, text=self.text, font=self.font, fill=ink)
        tk.Canvas.configure(self, cursor='arrow' if self.disabled else 'hand2')


class SignInCode(tk.Frame):
    def __init__(self, win, parent, code, instruction, before=None):
        s, f = win.s, win.f
        super().__init__(parent, bg=C.surface, padx=s(10), pady=s(8))
        self.win, self.before, self.code, self.instruction = win, before, code, instruction
        self.reset_job = None
        row = tk.Frame(self, bg=C.surface)
        row.pack(fill='x')
        self.label = tk.Label(row, textvariable=code, font=f['code'], bg=C.surface, fg=C.accent_text)
        self.label.pack(side='left')
        self.button = RoundButton(row, 'Copy code', self.copy, f['button'], s, primary=True, bg=C.surface,
                                  width=s(110), images=win.img)
        self.button.pack(side='left', padx=(s(18), 0))
        self.hint = tk.Label(self, text=instruction, font=f['hint'], bg=C.surface, fg=C.muted, anchor='w',
                             justify='left', wraplength=s(260))
        self.hint.pack(fill='x', pady=(s(3), 0))
        self.hint.bind('<Configure>', lambda e: self.hint.configure(wraplength=max(s(70), e.width - s(6))))
        self.bind('<Destroy>', self.cancel_reset)
        if code.get():
            self.show()

    def show(self):
        self.pack(fill='x', pady=(self.win.s(8), 0), before=self.before)

    def cancel_reset(self, _event=None):
        if self.reset_job is not None:
            self.after_cancel(self.reset_job)
            self.reset_job = None

    def reset(self):
        self.reset_job = None
        self.button.configure(text='Copy code')
        self.hint.configure(text=self.instruction)

    def clear(self):
        self.cancel_reset()
        self.code.set('')
        self.pack_forget()
        self.reset()

    def present(self, code):
        self.code.set(code)
        self.show()
        self.copy(automatic=True)

    def copy(self, automatic=False):
        code = self.code.get()
        if not code or self.win.closing:
            return
        self.cancel_reset()
        try:
            self.win.root.clipboard_clear()
            self.win.root.clipboard_append(code)
        except tk.TclError:
            self.button.configure(text='Copy code')
            self.hint.configure(text='Clipboard unavailable. Try again or type the code.')
            return
        self.button.configure(text='Copy code' if automatic else 'Copied')
        self.hint.configure(text='Copied. ' + self.instruction if automatic else self.instruction)
        self.reset_job = self.after(2500, self.reset)


class Switch(Widget, tk.Canvas):
    """Switch and label share one click target and a BooleanVar."""

    def __init__(self, master, text, variable, command, font, scale, bg=None, images=None):
        self.variable, self.command, self.font, self.s = variable, command, font, scale
        self.images, self.hover, self.pressed = images, False, False
        self.text = text
        self.pad = scale(3)
        s = scale
        self.tw, self.th = (s(40), s(21)) if C.classic else (s(34), s(18))
        self.W = 2 * self.pad + self.tw + s(10) + measure(font, self.text) + 2
        self.H = s(28 if C.classic else 26)
        tk.Canvas.__init__(self, master, width=self.W, height=self.H, bg=bg or C.panel, highlightthickness=0,
                           bd=0, cursor='hand2', takefocus=1)
        self.bind('<ButtonRelease-1>', self.release)
        self.bind('<ButtonPress-1>', lambda _: self.focus_set() if not self.disabled else None)
        if C.classic:
            self.bind('<Enter>', lambda _: self.point(True))
            self.bind('<Leave>', lambda _: self.point(False))
            self.bind('<ButtonPress-1>', lambda _: self.point(True, True), add='+')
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

    def point(self, hover, pressed=False):
        self.hover, self.pressed = hover, pressed
        self.redraw()

    def release(self, event):
        self.pressed = False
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
        x, cy, tw, th, kn = self.pad, self.H / 2, self.tw, self.th, s(12)
        track = C.switch_fill if on else C.switch_off
        knob = '#FFFFFF' if on else '#EEEEEE'
        ink = C.text
        if self.disabled:
            track, knob, ink = faded(track, bg), faded(knob, bg), faded(ink, bg)
        if self.focused:
            rounded(self, x - s(3), cy - th / 2 - s(3), x + tw + s(3), cy + th / 2 + s(3), th / 2 + s(3),
                    outline=C.focus, width=2)
        state = 'disabled' if self.disabled else 'pressed' if self.pressed else 'hover' if self.hover else 'default'
        image = self.images.classic(f'switch-{"on" if on else "off"}-{state}') if C.classic and self.images else None
        if image:
            self.create_image(x, cy, image=image, anchor='w')
        else:
            rounded(self, x, cy - th / 2, x + tw, cy + th / 2, th / 2, fill=track, outline=track)
            kx = x + (th - kn) / 2 + (tw - th if on else 0)
            rounded(self, kx, cy - kn / 2, kx + kn, cy + kn / 2, kn / 2, fill=knob, outline=knob)
        self.create_text(x + tw + s(10), cy, text=self.text, font=self.font, fill=ink, anchor='w')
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
        rounded(self, edge / 2, edge / 2, w - edge / 2, h - edge / 2, s(8 if C.classic else 4),
                fill=C.surface, outline=line, width=edge)
        chevron = self.images.icon('chevron-down', 20, C.accent_text if not self.disabled else C.disabled_text) \
            if self.images else None
        if chevron:
            self.create_image(w - s(11), h / 2, image=chevron, anchor='e')
        right = w - s(36)
        if self.badge:
            bw = measure(self.detail_font, self.badge)
            if C.classic:
                rounded(self, right - bw - s(16), h / 2 - s(10), right, h / 2 + s(10), s(10), fill=C.accent_soft)
                right -= s(8)
            self.create_text(right, h / 2, text=self.badge, font=self.detail_font, fill=quiet, anchor='e')
            right -= bw + s(14)
        x = s(12)
        self.create_text(x, h / 2, text=fit(self.font, self.text, right - x), font=self.font, fill=ink, anchor='w')
        x += measure(self.font, self.text) + s(16)
        if self.detail and right - x > s(60):
            self.create_text(x, h / 2, text=fit(self.detail_font, self.detail, right - x), font=self.detail_font,
                             fill=quiet, anchor='w')
        tk.Canvas.configure(self, cursor='arrow' if self.disabled else 'hand2')


class LinkButton(Widget, tk.Canvas):
    """A keyboard-accessible text link with an optional icon after it."""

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
        colour = self.fg or C.brand_on_page
        if self.hover and not self.disabled:
            colour = C.text
        if self.disabled:
            colour = faded(colour, bg)
        glyph = self.images.icon(self.glyph, 18, colour) if self.images and self.glyph else None
        w = measure(self.font, self.text) + 4 + (s(20) if glyph else 0)
        h = s(27)
        tk.Canvas.configure(self, width=w, height=h)
        self.delete('all')
        self.create_text(2, h / 2, text=self.text, font=self.font, fill=colour, anchor='w')
        if glyph:
            self.create_image(w, h / 2, image=glyph, anchor='e')
        if self.focused:
            self.create_rectangle(0, h - 2, w, h, fill=C.focus, outline='')
        tk.Canvas.configure(self, cursor='arrow' if self.disabled else 'hand2')


class DiscordBanner(LinkButton):
    """The way to the community, in Discord's colour: a speech bubble, what is there and a Join
    button. The whole strip is the link."""

    HEIGHT = 58
    COLOUR, HOVER = '#5865F2', '#4752C4'
    SOFT = '#E0E3FF'  # the second line on the colour
    TITLE = 'Join our Discord'
    TEXT_LINE = 'Questions, trading tips and bug reports'

    def __init__(self, win):
        self.f = win.f
        super().__init__(win.bg, self.TITLE, win.open_discord, win.f['join'], bg=C.bg, scale=win.s)
        self.configure(height=win.s(self.HEIGHT))
        self.bind('<Configure>', lambda _: self.redraw())

    def redraw(self):
        s, f = self.s, self.f
        w, h = self.winfo_width(), s(self.HEIGHT)
        self.delete('all')
        if w <= 1:
            return
        colour = self.HOVER if self.hover or self.focused else self.COLOUR
        rounded(self, 0, 0, w - 1, h - 1, s(11), fill=colour, outline=colour)
        # a speech bubble with three dots
        x, y = s(16), s(15)

        def bubble(c):
            _rounded(c, x, y, x + s(32), y + s(23), s(9), '#FFFFFF', '', 1, ())
            c.create_polygon(x + s(7), y + s(20), x + s(7), y + s(30), x + s(17), y + s(22), fill='#FFFFFF',
                             outline='')
            for i in range(3):
                cx, cy, r = x + s(9 + 7 * i), y + s(11.5), s(2.2)
                c.create_oval(cx - r, cy - r, cx + r, cy + r, fill=colour, outline='')
        smooth.draw(self, (x, y, x + s(32), y + s(30)), bubble)
        tx = x + s(46)
        self.create_text(tx, s(19), text=self.TITLE, font=f['join'], fill='#FFFFFF', anchor='w')
        detail = self.TEXT_LINE if w >= s(430) else 'Tips and support'
        self.create_text(tx, s(39), text=detail, font=f['hint'], fill=self.SOFT, anchor='w')
        bw, bh = measure(f['join'], 'Join') + s(40), s(32)
        bx, by = w - bw - s(14), (h - bh) / 2
        rounded(self, bx, by, bx + bw, by + bh, bh / 2, fill=self.SOFT if self.hover else '#FFFFFF')
        self.create_text(bx + bw / 2, by + bh / 2, text='Join', font=f['join'], fill=colour)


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


def capital(text):
    return text[:1].upper() + text[1:]


def market_rows(report, linked):
    """Match the two feeds by house, including the addon's ' (HC)' spelling for Hardcore."""
    rows = {}
    missing = 'No snapshot' if linked else 'Not linked'
    if linked and report.get('website_notice') == 'unavailable on this account':
        missing = 'Unavailable'
    for scope, market in report.get('markets', {}).items():
        key = site_link.site_scope(scope) or scope
        row = rows.setdefault(key, [market['name'], missing, '', 'No scan data'])
        if market['price_time']:
            count = market['prices']
            prices = f'{count:,} {"price" if count == 1 else "prices"}' if count else 'Snapshot'
            row[0] = market['name']
            row[1] = prices if linked else 'Saved · ' + prices
            row[2] = market['price_time']
        if market['scans']:
            row[3] = capital(market['scans'])
    return list(rows.values())


# The words that give a state its tone, the most urgent first.
TONE_WORDS = (
    ('danger', ('error', 'refused', 'could not', 'failed', 'unavailable')),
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
    """Every section uses the same icon, text baseline and gutter."""

    def __init__(self, master, win, glyph, title):
        s = win.s
        if C.classic:
            font = win.f['hint'] + ('bold',)
            super().__init__(master, bg=C.panel, highlightthickness=0, bd=0, height=s(32),
                             width=s(44) + measure(font, title.upper()) + 2)
            tile = win.img.classic(f'badge-{glyph}') if glyph in ('game', 'sharing', 'prices') else None
            if tile:
                self.create_image(0, 0, image=tile, anchor='nw')
            else:
                rounded(self, 0, 0, s(32), s(32), s(8), fill=C.accent_soft)
                icon = win.img.icon(glyph, 22, C.accent)
                if icon:
                    self.create_image(s(16), s(16), image=icon)
            self.create_text(s(44), s(16), text=title.upper(), font=font, anchor='w', fill=C.text)
            return
        font, track = win.f['heading'], s(1.25)
        width = s(32) + tracked_width(font, title.upper(), track) + 2
        super().__init__(master, bg=C.panel, highlightthickness=0, bd=0, height=s(24), width=width)
        icon = win.img.icon(glyph, 21, C.accent_text)
        if icon:
            self.create_image(0, s(12), image=icon, anchor='w')
        tracked(self, s(32), s(12), title.upper(), font, C.text, track)


class CheckGrid(tk.Frame):
    """Keep the switches on common column stops, collapsing as their measured widths require."""

    def __init__(self, master, scale):
        super().__init__(master, bg=C.panel)
        self.s, self.items, self.cols = scale, [], 0

    def add(self, widget):
        self.items.append(widget)

    def fit(self, width):
        need = max(item.winfo_reqwidth() for item in self.items) + self.s(12)
        cols = max(1, min(3, width // need))
        if self.cols == cols:
            return
        self.cols = cols
        for i in range(3):
            self.grid_columnconfigure(i, weight=int(i < cols), uniform='switches' if i < cols else '')
        for i, widget in enumerate(self.items):
            row, col = divmod(i, cols)
            widget.grid(row=row, column=col, sticky='w', pady=(self.s(4) if row else 0, 0))


class Panel:
    """One plate with a title, optional right action and a full-width body."""

    def __init__(self, win, glyph, title):
        self.win, s = win, win.s
        self.frame = tk.Frame(win.bg, bg=C.panel, padx=s(5), pady=s(8 if C.classic else 10))
        self.item = win.bg.create_window(0, 0, anchor='nw', window=self.frame)
        self.frame.grid_columnconfigure(1, weight=1)
        self.head = SectionHead(self.frame, win, glyph, title)
        self.head.grid(row=0, column=0, sticky='w')
        self.content = tk.Frame(self.frame, bg=C.panel)
        self.content.grid(row=1, column=0, columnspan=3, sticky='ew', pady=(s(4 if C.classic else 8), 0))
        self.action = None
        self.wrapping, self.adaptive = [], []
        self.inline = False
        self.frame.bind('<Configure>', lambda _: win.request_layout())

    def button(self, text, command, primary=False):
        self.action = RoundButton(self.frame, text, command, self.win.f['button'], self.win.s, primary=primary,
                                  images=self.win.img)
        self.action.grid(row=0, column=2, sticky='e')
        return self.action

    def line(self):
        line = tk.Frame(self.content, bg=mix(C.control_edge, C.panel, 0.55), height=1)
        line.pack(fill='x', pady=self.win.s(8))
        return line

    def checks(self, top=0):
        grid = CheckGrid(self.content, self.win.s)
        grid.pack(fill='x', pady=(top, 0))
        self.adaptive.append(grid.fit)
        return grid

    def note(self, variable, font, pady=0):
        """A wrapped note that takes space only while it has something to say."""
        label = tk.Label(self.content, textvariable=variable, font=font, bg=C.panel, fg=C.muted, anchor='w',
                         justify='left')

        def show(*_):
            if variable.get():
                label.pack(anchor='w', pady=pady)
            else:
                label.pack_forget()
        self.win.bind_var(label, variable, show)
        self.wrapping.append(label)
        show()

    def fit(self, width):
        s = self.win.s
        width -= 2 * s(5)
        if C.classic:
            inset = s(44) if width >= s(500) else 0
            self.content.grid_configure(padx=(inset, 0))
            width -= inset
        elif self is self.win.game_panel:
            inline = width >= s(510)
            if inline != self.inline:
                self.inline = inline
                if inline:
                    self.content.grid_configure(row=0, column=1, columnspan=1, padx=s(16), pady=0)
                else:
                    self.content.grid_configure(row=1, column=0, columnspan=3, padx=0, pady=(s(8), 0))
            if inline:
                width -= self.head.winfo_reqwidth() + self.action.winfo_reqwidth() + 2 * s(16)
        for label in self.wrapping:
            label.configure(wraplength=max(s(100), width - s(6)))
        for resize in self.adaptive:
            resize(width)


class ExchangeView(tk.Frame):
    """One row per auction house and separate transfer results for each source."""

    def __init__(self, panel):
        super().__init__(panel.content, bg=C.panel)
        self.win = panel.win
        self.pack(fill='x')
        panel.adaptive.append(self.fit)
        self.drawn = None
        for var in (self.win.last_sync, self.win.price_result):
            self.win.bind_var(self, var, lambda *_: self.win.request_layout())

    def fit(self, width):
        win, s, f = self.win, self.win.s, self.win.f
        report, linked = win.report, win.site_linked
        state = (width, report, linked, win.last_sync.get(), win.price_result.get())
        if self.drawn == state:
            return
        self.drawn = state
        for child in self.winfo_children():
            child.destroy()
        rows = market_rows(report, linked)
        if rows:
            self.table(rows, width)
            tk.Frame(self, height=1, bg=mix(C.control_edge, C.panel, 0.55)).pack(fill='x', pady=s(6))

        summary = tk.Frame(self, bg=C.panel)
        summary.pack(fill='x')
        left = s(110) if width < s(560) else width // 4
        summary.grid_columnconfigure(0, minsize=left)
        summary.grid_columnconfigure(1, weight=1)

        def result(source, message, alert=''):
            row = summary.grid_size()[1]
            tk.Label(summary, text=source, font=f['column'], fg=C.text, bg=C.panel).grid(row=row, column=0, sticky='nw')
            cell = tk.Frame(summary, bg=C.panel)
            cell.grid(row=row, column=1, sticky='w')
            extra = measure(f['column'], alert) + s(12) if alert else 0
            stack = width - left - extra < s(160)
            room = width - left - (0 if stack else extra)
            if message:
                tk.Label(cell, text=capital(message), font=f['hint'], bg=C.panel, fg=status_colour(message),
                         wraplength=room - s(8), justify='left').grid(row=0, column=0, sticky='w')
            if alert:
                tk.Label(cell, text=alert, font=f['column'], fg=status_colour(alert), bg=C.panel).grid(
                    row=int(stack), column=0 if stack else 1, sticky='w', padx=(s(8) if message and not stack else 0, 0))

        notice = report.get('website_notice', '')
        website = report.get('website', '')
        if win.price_result.get():
            result('Website', win.price_result.get())
        elif not linked:
            result('Website', 'Sign in for hourly prices and history')
        elif website or notice:
            result('Website', website if website.startswith('error') else notice or website)
        else:
            result('Website', 'No prices downloaded yet')
        result('GitHub', report.get('github_error') or win.last_sync.get())
        uploads = report.get('uploads', [])
        if uploads:
            refused = uploads[-1] if uploads[-1].endswith(' refused') else ''
            result('GitHub uploads', ' · '.join(uploads[:-1] if refused else uploads), refused)

    def table(self, rows, width):
        s, f = self.win.s, self.win.f
        compact = width < s(560)
        grid = tk.Frame(self, bg=C.panel)
        grid.pack(fill='x')
        pad = s(4)
        if compact:
            sizes = (s(110), width - s(110))
        else:
            house = width // 4
            prices = width * 2 // 3 - house
            sizes = (house, prices // 2, prices - prices // 2, width - house - prices)
        for col, size in enumerate(sizes):
            grid.grid_columnconfigure(col, minsize=size)

        def cell(r, col, text, font, colour, header=False, span=1):
            wrap = sum(sizes[col:col + span]) - 2 * pad - 4
            tk.Label(grid, text=text, font=f[font], anchor='w', justify='left', wraplength=wrap,
                     fg=colour, bg=C.surface if header else C.panel, padx=pad, pady=s(4), bd=0).grid(
                row=r, column=col, columnspan=span, sticky='nsew')

        if not compact:
            cell(0, 0, 'Auction house', 'column', C.muted, True)
            cell(0, 1, 'Website · Hourly prices', 'column', C.accent_text, True, 2)
            cell(0, 3, 'GitHub · Community scans', 'column', C.accent_text, True)
        for index, (house, price, snapshot, scans) in enumerate(rows):
            ink = C.text if snapshot else status_colour(price)
            if compact:
                row = index * 3
                cell(row, 0, house, 'bold', C.text, True, 2)
                cell(row + 1, 0, 'Website', 'column', C.accent_text)
                cell(row + 1, 1, price + (' · ' + snapshot if snapshot else ''), 'body', ink)
                cell(row + 2, 0, 'GitHub', 'column', C.accent_text)
                cell(row + 2, 1, scans, 'body', status_colour(scans))
            else:
                row = index + 1
                cell(row, 0, house, 'body', C.text)
                cell(row, 1, price, 'body', ink)
                cell(row, 2, snapshot, 'hint', C.muted)
                cell(row, 3, scans, 'body', status_colour(scans))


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
        self.helper_release = None  # a newer Forever Flip Sync for this channel
        self.helper_text = tk.StringVar(value='Checking for updates…')
        self.helper_running = self.helper_cancel = False
        self.game = self.session = None
        self.busy = self.closing = False
        self.next_check = 0.0
        self.account = None  # (login, source) once signed in to GitHub
        self.login_running = self.login_cancel = False
        self.account_text = tk.StringVar(value='Checking the GitHub sign-in…')
        self.site_running = self.site_cancel = False
        self.site_text = tk.StringVar(value='')
        self.site_code = tk.StringVar(value='')
        self.price_result = tk.StringVar(value='')
        self.site_linked = False
        self.updating = False
        self.next_update = 0.0
        self.addon_release = None  # a newer release found and not installed
        self.addon_text = tk.StringVar(value='Checking for updates…')
        self.update_auto = tk.BooleanVar(value=config.get('update_addon', True))
        self.beta = tk.BooleanVar(value=config.get('beta', False))
        self.auto = tk.BooleanVar(value=not args.paused and config.get('automatic', True))
        self.classic = tk.BooleanVar(value=config.get('classic_ui') is True)
        if self.classic.get():
            C.use('classic')
        elif C.classic:
            C.use(theme.system_theme())
        self.share = tk.BooleanVar(value=not args.download_only and (args.upload or bool(config.get('upload', False))))
        self.status = tk.StringVar(value='Finding your WoW installation…')
        self.last_sync = tk.StringVar(value='Not synced yet')
        self.path_text = tk.StringVar(value='')
        self.share_hint = tk.StringVar()
        self.code_text = tk.StringVar()
        self.report = {}
        self.log_open = False
        self.tone_name = 'idle'
        # On unless the player switched it off (a saved False is kept).
        self.tray_on = tk.BooleanVar(value=bool(config.get('tray', True)))
        self.tray_key = ('idle', theme.taskbar_theme())
        self.tray = tray.Tray(tray_icons(*self.tray_key), lambda what: self.events.put(('tray', what)))
        self.quitting = False  # Quit from the tray: the window closes for good
        self.spin_angle, self.spinning = 90, False
        self.layout_job = None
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
        self.width = min(s(720 if C.classic else WINDOW_WIDTH), max(s(520), root.winfo_screenwidth() - s(60)))
        root.geometry(f'{self.width}x{min(s(840), root.winfo_screenheight() - s(90))}')
        root.minsize(s(380), s(320))
        self.window_style()
        root.after(100, self.window_style)  # once the window exists for Windows, the title bar follows the theme
        root.bind_all('<MouseWheel>', self.wheel)
        root.bind('<Destroy>', self.cancel_layout, add='+')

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

    def source(self, panel, name, status, command, incoming, outgoing=None):
        """One account, its transfer directions and its own sign-in button."""
        s, f = self.s, self.f
        row = tk.Frame(panel.content, bg=C.panel)
        row.pack(fill='x')
        row.grid_columnconfigure(1, weight=1)
        identity = tk.Frame(row, bg=C.panel)
        identity.grid(row=0, column=0, sticky='w')
        tk.Label(identity, text=name, font=f['source'], fg=C.text, bg=C.panel).pack(anchor='w')
        state = tk.Label(identity, textvariable=status, font=f['hint'], fg=C.muted, bg=C.panel, justify='left')
        state.pack(anchor='w')
        action = RoundButton(row, 'Sign in', command, f['button'], s, images=self.img)
        action.grid(row=0, column=2, sticky='e')
        details = tk.Frame(row, bg=C.panel)
        labels = []
        for glyph, text in (('download', incoming), ('upload', outgoing)):
            if not text:
                continue
            icon = self.img.icon(glyph, 16, C.accent_text)
            tk.Label(details, image=icon, bg=C.panel, bd=0).grid(row=len(labels), column=0, sticky='nw',
                                                                padx=(s(2), s(6)), pady=s(2))
            label = tk.Label(details, text=text, font=f['body'], fg=C.text, bg=C.panel, justify='left')
            label.grid(row=len(labels), column=1, sticky='w')
            labels.append(label)
        if not outgoing:
            self.share_button = Switch(details, 'Share my full scans publicly', self.share, self.options_changed,
                                       f['switch'], s, images=self.img)
            self.share_button.grid(row=1, column=0, columnspan=2, sticky='w', pady=(s(2), 0))

        def fit_source(width):
            compact = width < s(580 if C.classic else 640)
            available = width - action.winfo_reqwidth() - s(14)
            start = 0 if compact else width // 4
            row.grid_columnconfigure(0, minsize=start)
            state.configure(wraplength=(available if compact else start) - s(14))
            if compact:
                details.grid(row=1, column=0, columnspan=3, sticky='w', pady=(s(4), 0))
            else:
                details.grid(row=0, column=1, columnspan=1, sticky='w', pady=0)
            for label in labels:
                label.configure(wraplength=(width if compact else available - start) - s(32))
        panel.adaptive.append(fit_source)
        return action

    def versions(self, panel):
        """Version and update status in aligned columns, with a manual download for Sync."""
        s, f = self.s, self.f
        versions = tk.Frame(panel.content, bg=C.panel)
        versions.pack(fill='x')
        versions.grid_columnconfigure(0, minsize=s(90))
        versions.grid_columnconfigure(2, weight=1)

        def fit_columns(width):
            versions.grid_columnconfigure(1, minsize=max(s(130), width // 3 - s(90)))
        panel.adaptive.append(fit_columns)
        for r, (name, var) in enumerate((('Addon', self.addon_text), ('Sync app', self.helper_text))):
            pad = (s(4) if r else 0, 0)
            tk.Label(versions, text=name, font=f['bold'], bg=C.panel, fg=C.text).grid(
                row=r * 2, column=0, sticky='nw', pady=pad)
            value = tk.Label(versions, font=f['body'], bg=C.panel, fg=C.muted, anchor='w', justify='left',
                             wraplength=s(120))
            value.grid(row=r * 2, column=1, sticky='nw', pady=pad)
            cell = tk.Frame(versions, bg=C.panel)
            cell.grid(row=r * 2, column=2, sticky='w', pady=pad)
            said = tk.Label(cell, font=f['body'], bg=C.panel, fg=C.muted, anchor='w', justify='left')
            said.pack(side='left')
            if r == 1:
                self.helper_link = LinkButton(cell, '', self.helper_action, f['link'], fg=C.accent_text, scale=s)

            def show_version(*_, var=var, value=value, said=said):
                version, sep, message = var.get().partition(' — ')
                if not sep:
                    version, message = '', version
                value.configure(text=version)
                said.configure(text=capital(message), fg=status_colour(message))
                self.request_layout()

            def fit_version(width, r=r, value=value, cell=cell, said=said):
                compact = width < s(470)
                reserve = s(94) if r and self.helper_link.winfo_manager() else 0
                remaining = width - s(90)
                if compact:
                    value.grid_configure(columnspan=2)
                    value.configure(wraplength=remaining - s(8))
                    cell.grid_configure(row=r * 2 + 1, column=1, columnspan=2, pady=0)
                else:
                    value.grid_configure(columnspan=1)
                    value.configure(wraplength=s(120))
                    cell.grid_configure(row=r * 2, column=2, columnspan=1, pady=(s(4) if r else 0, 0))
                    remaining -= max(s(130), width // 3 - s(90))
                said.configure(wraplength=remaining - reserve - s(8))
            self.bind_var(value, var, show_version)
            show_version()
            panel.adaptive.append(fit_version)

    def build(self):
        """Rebuild the controls in the current theme, keeping state in the window variables."""
        s, f, img, root = self.s, self.f, self.img, self.root
        root.configure(bg=C.bg)
        self.bg = tk.Canvas(root, highlightthickness=0, bd=0, bg=C.bg, yscrollincrement=s(24))
        self.bg.pack(fill='both', expand=True)
        self.bg.bind('<Configure>', lambda _: self.request_layout())
        self.drawn_size = self.header_width = None
        self.panels = []

        # Game: one picker for every installation (each its own profile: market, state, addon backups).
        game = self.game_panel = self.add_panel('game', 'Game')
        self.candidates = getattr(self, 'candidates', [])  # several installations found and none chosen yet
        self.picker = Picker(game.content, f['body'], f['hint'], s, self.open_game_menu, images=img)
        self.picker.pack(fill='x')
        self.picker.set(*self.picker_state)
        self.sync_button = game.button('Sync now', lambda: self.start_sync(force=True), primary=True)
        self.sync_button.state(['disabled'])
        game.note(self.path_text, f['hint'], pady=(s(5), 0))
        self.game_menu = tk.Menu(self.bg, tearoff=0, font=f['body'], bg=C.panel, fg=C.text, activebackground=C.accent_soft,
                                 activeforeground=C.accent_text, bd=0, relief='flat')

        prices = self.add_panel('prices', 'Auction prices')
        self.prices_button = prices.button('Get site prices', self.download_site_prices)
        self.exchange = ExchangeView(prices)

        sources = self.add_panel('sharing', 'Data sources')
        outgoing = ('Uploads disabled for this session' if self.args.download_only else
                    'Private journal and, if enabled, your listings')
        self.site_button = self.source(sources, 'Website', self.site_text, self.site_in_or_out,
                                       'Hourly prices, 30-day history and trade plans', outgoing)
        divider = sources.line()
        self.site_code_box = SignInCode(self, sources.content, self.site_code,
                                       'Paste into “Code from Sync” and choose Link.', before=divider)
        self.login_button = self.source(sources, 'GitHub', self.account_text, self.sign_in_or_out,
                                        'Community scans, addon and Sync updates')
        self.code_box = SignInCode(self, sources.content, self.code_text, 'Paste on GitHub and approve Forever Flip Sync.')
        sources.note(self.share_hint, f['hint'], pady=(s(3), 0))
        self.refresh_site_state()

        updater = self.add_panel('updater', 'GitHub updates')
        self.update_button = updater.button('Check now', self.update_pressed)
        self.update_button.state(['disabled'])
        self.versions(updater)
        updater.line()
        checks = updater.checks()
        checks.add(Switch(checks, 'Auto-update addon', self.update_auto, self.addon_options_changed, f['switch'], s,
                          images=img))
        checks.add(Switch(checks, 'Beta versions', self.beta, self.beta_changed, f['switch'], s, images=img))

        settings = self.add_panel('settings', 'Settings')
        self.classic_button = Switch(settings.frame, 'Classic appearance', self.classic, self.appearance_changed,
                                     f['switch'], s, images=img)
        self.classic_button.grid(row=0, column=2, sticky='e')
        checks = settings.checks()
        self.auto_button = Switch(checks, 'Sync automatically', self.auto, self.options_changed, f['switch'], s,
                                  images=img)
        self.tray_button = Switch(checks, 'Keep in tray on close', self.tray_on, self.tray_changed, f['switch'], s,
                                  images=img)
        # Start with Windows: the registry entry is the setting (autostart), so it is read, not saved.
        self.autostart_on = getattr(self, 'autostart_on', None) or tk.BooleanVar(value=autostart.enabled())
        self.autostart_button = Switch(checks, 'Start in tray with Windows', self.autostart_on,
                                       self.autostart_changed, f['switch'], s, images=img)
        for button in (self.auto_button, self.tray_button, self.autostart_button):
            checks.add(button)
        if not tray.available():
            self.tray_button.state(['disabled'])
        if not autostart.available():
            self.autostart_button.state(['disabled'])
        elif self.autostart_on.get() and not getattr(self, 'built', False) and autostart.refresh():
            self.core.log('Start with Windows now starts this copy of the helper.')  # moved or updated: point here
        self.built = True

        if C.classic:
            # The original card reads Game, Sharing, Updater, Prices, then preferences.
            self.panels = [game, sources, updater, prices, settings]
            self.discord = DiscordBanner(self)
            self.discord_item = self.bg.create_window(0, 0, anchor='nw', window=self.discord)
            footer = self.footer = tk.Frame(self.bg, bg=C.bg)
            self.footer_item = self.bg.create_window(0, 0, anchor='nw', window=footer)
            info = img.classic('info', s(22))
            if info:
                tk.Label(footer, image=info, bg=C.bg, bd=0).pack(side='left', padx=(0, s(6)))
        else:
            settings.line()
            footer = tk.Frame(settings.content, bg=C.panel)
            footer.pack(fill='x')
        bg = footer.cget('bg')
        hint = tk.Label(footer, font=f['foot'], bg=bg, fg=C.muted, justify='left', anchor='w')
        hint.pack(side='left', fill='x', expand=True)
        self.activity = LinkButton(footer, 'Show activity', self.toggle_log, f['link'], fg=C.accent_text,
                                   images=img, icon='chevron-right', scale=s, bg=bg)
        self.refresh_activity()
        self.activity.pack(side='right')
        if not C.classic:
            self.discord = LinkButton(footer, 'Discord', self.open_discord, f['link'], fg=C.accent_text,
                                      images=img, icon='external', scale=s)
            self.discord.pack(side='right', padx=(0, s(18)))

        def fit_footer(width):
            reserved = 0 if C.classic else self.discord.winfo_reqwidth()
            hint.configure(text='/reload in game' if width < s(490) else 'Use /reload in game to refresh prices',
                           wraplength=width - reserved - self.activity.winfo_reqwidth() - s(26))
        settings.adaptive.append(fit_footer)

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

    def appearance_changed(self):
        """Only change the presentation. Keep the active session and the user's sync options intact."""
        selected = self.classic.get()
        try:
            self.core.save_json(self.folder/'config.json', dict(self.config, classic_ui=selected))
        except OSError as error:
            self.classic.set(C.classic)
            self.status.set(f'Could not save appearance: {error}')
            self.tone('warn')
            return
        self.config['classic_ui'] = selected
        self.apply_theme('classic' if selected else theme.system_theme())
        self.classic_button.focus_set()

    def watch_theme(self):
        """Once a second: has Windows switched its mode (or the taskbar's)? Nothing is restarted."""
        self.theme_job = self.root.after(1000, self.watch_theme)
        try:
            name = theme.system_theme()
            if not self.classic.get() and name != C.name and not self.closing:
                self.apply_theme(name)
            self.refresh_tray_icon()
        except tk.TclError:
            pass

    def snapshot(self):
        """What the widgets hold that no variable does, kept across a rebuild."""
        names = ('picker', 'login_button', 'site_button', 'update_button', 'sync_button', 'prices_button', 'share_button', 'auto_button',
                 'tray_button', 'autostart_button')
        first, last = self.bg.yview()
        return {
            'picker': (self.picker.text, self.picker.detail, self.picker.badge),
            'disabled': {name: getattr(self, name).disabled for name in names},
            'login': self.login_button.text, 'update': self.update_button.text,
            'link': (self.helper_link.text, bool(self.helper_link.winfo_manager())),
            'log': self.output.get('1.0', 'end-1c'),
            'scroll': 1 if first and last >= .999 else first,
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
        if snap['log']:
            self.output.configure(state='normal')
            self.output.insert('end', snap['log'])
            self.output.see('end')
            self.output.configure(state='disabled')
        self.window_style()
        self.layout()
        self.draw_status()
        self.bg.yview_moveto(snap['scroll'])

    def refresh_tray_icon(self):
        """The tray icon shows the status, in the colours that suit the taskbar."""
        key = (TRAY_STATES.get(self.tone_name, 'idle'), theme.taskbar_theme())
        if key != self.tray_key:
            self.tray_key = key
            self.tray.set_icon(tray_icons(*key))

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
        if C.classic:
            bands = 48
            for i in range(bands):
                colour = mix('#F5F8FF', C.bg, i / (bands - 1))
                c.create_rectangle(0, h * i / bands, w, h * (i + 1) / bands + 1, fill=colour, outline='',
                                   tags='backdrop')
            waves = self.img.classic('header-waves')
            if waves:
                c.create_image(w, -self.s(34), image=waves, anchor='ne', tags='backdrop')
            c.tag_lower('backdrop')
            return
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
        """The coin and wordmark, the product name and the current sync status."""
        c, s, f = self.bg, self.s, self.f
        c.delete('header')
        if C.classic:
            self.classic_header(w)
            return
        margin, stacked = self.margins(w)
        left = margin + (0 if stacked else s(10))
        right = w - margin - (0 if stacked else s(17))
        cy = s(88 if stacked else 40)
        tags = ('header',)
        x, y = left, s(36 if stacked else 40)
        coin = self.img.app_icon(min((40, 48, 64, 96, 128), key=lambda size: abs(size - s(40))))
        if coin:
            c.create_image(x, y, image=coin, anchor='w', tags=tags + ('coin',))
            x += coin.width() + s(8)
        wordmark = self.img.wordmark()
        if wordmark:
            c.create_image(x, y, image=wordmark, anchor='w', tags=tags + ('wordmark',))
            x += wordmark.width()
        else:
            x += tracked(c, x, y, 'FOREVER', f['wordmark'], C.text, s(1.5), tags=tags)
            x += s(10)
            x += tracked(c, x, y, 'FLIP', f['wordmark'], C.gold, s(1.5), tags=tags)
        block = x - left

        # The status, at the right: the tone's icon (a turning ring while busy) and the text.
        text, tone = self.status.get(), self.tone_name
        track = s(1.5)
        inner = s(26) + s(19) + s(8) + 2
        top_room = right - left - (s(80) if stacked else block + s(125))
        label_width = top_room - inner
        short = tracked_width(f['status'], text.upper(), track) <= label_width and len(text) <= 16
        if short:
            shown = text.upper()
            bw, bh = int(tracked_width(f['status'], shown, track)) + inner, s(34)
        else:
            shown = text
            bw = min(top_room, measure(f['status'], shown) + inner + s(2))
            bh = s(34)
            if measure(f['status'], shown) > label_width:
                bh = s(46)
                shown = tracked_fit(f['status'], text, 0, int(label_width * 1.65))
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
        if short:
            tracked(c, ix + s(27), cy, shown, f['status'], C.text, track, tags=tags)
        else:
            c.create_text(ix + s(27), cy, text=shown, font=f['status'], fill=C.text, width=bw - inner,
                          anchor='w', tags=tags)

        # The product: its name and what it does.
        if stacked:
            px, room, ty, cap = left, bx - left - s(12), s(78), s(98)
            self.header_bottom = s(118)
        else:
            rule = left + block + s(24)
            c.create_line(rule, s(21), rule, s(61), fill=C.page_line, tags=tags)
            px, room, ty, cap = rule + 1 + s(24), bx - s(16) - (rule + 1 + s(24)), s(31), s(52)
            self.header_bottom = s(78)
        caption = tracked_width(f['caption'], SUBTITLE.upper(), s(1.8)) <= room
        tracked(c, px, ty if caption else cy, HEADER_NAME.upper(), f['product'], C.text, s(3), tags=tags)
        if caption:
            tracked(c, px, cap, SUBTITLE.upper(), f['caption'], C.page_muted, s(1.8), tags=tags)
        c.tag_raise('header')

    def classic_header(self, w):
        """Blue feather, title and status. Move the status down before it can touch the subtitle."""
        c, s, f = self.bg, self.s, self.f
        x, cy = s(22), s(40)
        logo = self.img.classic('app-icon')
        if logo:
            c.create_image(x, cy, image=logo, anchor='w', tags=('header', 'coin'))
            x += s(62)
        title, subtitle = 'ForeverFlip Sync', 'Community prices and updates for WoW Forever'
        c.create_text(x, s(15), text=title, font=f['classic_title'], fill=C.text, anchor='nw', tags='header')
        c.create_text(x, s(45), text=subtitle, font=f['hint'], fill=C.muted, anchor='nw', tags='header')
        end = x + max(measure(f['hint'], subtitle), measure(f['classic_title'], title))
        room = w - end - s(90)
        stacked = room < s(145)
        if stacked:
            room, cy = w - s(86), s(85)
        message = self.status.get()
        width = max(1, min(room, measure(f['body'], message) + s(4)))
        tx = s(56) if stacked else w - s(22) - width
        ix = tx - s(20)
        item = c.create_text(tx, cy, text=message, font=f['body'], fill=C.text, anchor='w',
                             width=width, tags='header')
        if message:
            cy += max(0, s(68 if stacked else 10) - c.bbox(item)[1])
            c.coords(item, tx, cy)
        if not stacked:
            c.create_line(ix - s(24), cy - s(18), ix - s(24), cy + s(18), fill=C.line, tags='header')
        if self.tone_name == 'busy':
            r = s(9)
            self.spin_at, self.spin_shown = (ix, cy, r, C.accent), None
            if smooth.available():
                c.create_image(0, 0, anchor='nw', tags=('header', 'spinner'))
                self.show_spinner()
            else:
                c.create_arc(ix - r, cy - r, ix + r, cy + r, start=self.spin_angle, extent=110, style='arc',
                             outline=C.accent, width=s(2), tags=('header', 'spinner'))
        else:
            colour = {'ok': '#16A34A', 'error': '#DC2626', 'warn': '#EA8519'}.get(self.tone_name, C.accent)
            image = self.img.icon(TONE_ICONS.get(self.tone_name, 'info'), 22, colour)
            if image:
                c.create_image(ix, cy, image=image, tags='header')
        self.header_bottom = max(s(110 if stacked else 82), c.bbox(item)[3] + s(10) if message else 0)
        c.tag_raise('header')

    def draw_status(self):
        w = self.bg.winfo_width()
        previous = self.header_bottom
        self.draw_header(w if w > 1 else self.width)
        if previous != self.header_bottom:
            self.request_layout()
        text = self.status.get()
        if text != getattr(self, 'tray_text', None):
            self.tray_text = text
            self.tray.title(text)

    def request_layout(self):
        """Lays the window out once the current events are handled: a resize sends Configure from the
        canvas and the plates both, and each layout moved items that sent more of them."""
        if self.layout_job is None:
            self.layout_job = self.root.after_idle(self.layout_now)

    def cancel_layout(self, event):
        if event.widget is self.root and self.layout_job is not None:
            self.root.after_cancel(self.layout_job)
            self.layout_job = None

    def layout_now(self):
        self.layout_job = None
        self.layout()

    def classic_card(self, w, margin):
        """One rounded card with dividers, the original Discord banner and activity link."""
        c, s = self.bg, self.s
        top, left = self.header_bottom, margin + s(11)
        y, width = top + s(4), w - 2 * left
        dividers = []
        for panel in self.panels:
            panel.fit(width)
            panel.frame.update_idletasks()
            c.coords(panel.item, left, y)
            c.itemconfigure(panel.item, width=width)
            y += panel.frame.winfo_reqheight()
            dividers.append(y)
            y += 1
        bottom, right = y + s(3), w - margin
        # Draw small rounded ends so the antialiaser never allocates a bitmap as tall as the market list.
        radius = s(11)
        for edge in (top, bottom - 2 * radius):
            rounded(c, margin, edge, right, edge + 2 * radius, radius, fill=C.panel, outline=C.panel_edge, tags='plate')
        c.create_rectangle(margin, top + radius, right, bottom - radius, fill=C.panel, outline='', tags='plate')
        for x in (margin, right):
            c.create_line(x, top + radius, x, bottom - radius, fill=C.panel_edge, tags='plate')
        for dy in dividers[:-1]:
            c.create_line(left + s(5), dy, w - left - s(5), dy, fill=C.line, tags='plate')
        banner_y = bottom + s(14)
        c.coords(self.discord_item, margin, banner_y)
        c.itemconfigure(self.discord_item, width=right - margin)
        footer_y = banner_y + s(DiscordBanner.HEIGHT) + s(10)
        c.coords(self.footer_item, left, footer_y)
        c.itemconfigure(self.footer_item, width=width)
        return footer_y + self.footer.winfo_reqheight()

    def layout(self):
        c, s, root = self.bg, self.s, self.root
        if c is None:
            return
        cw = c.winfo_width()
        w = cw if cw > 1 else self.width
        margin, _ = self.margins(w)
        pw, cut, gap = w - 2 * margin, s(C.cut), s(10)
        if self.header_width != (w, C.name):
            self.header_width = (w, C.name)
            self.draw_header(w)
        c.delete('plate')
        if C.classic:
            bottom = self.classic_card(w, margin)
        else:
            y = self.header_bottom
            for panel in self.panels:
                panel.fit(pw - 2 * cut)
                panel.frame.update_idletasks()
                h = panel.frame.winfo_reqheight() + 2
                chamfered(c, margin + 0.5, y + 0.5, pw - 1, h - 1, cut, C.panel, C.panel_edge, tags='plate')
                c.coords(panel.item, margin + cut, y + 1)
                c.itemconfigure(panel.item, width=pw - 2 * cut)
                y += h + gap
            bottom = y - gap
        if self.log_open:
            if self.log_item is None:
                self.log_item = c.create_window(0, 0, anchor='nw', window=self.log_frame)
            # never taller than the screen: the log gives way first
            room = root.winfo_screenheight() - s(110) - (bottom + s(12) + s(28))
            log_h = max(s(76), min(s(190), room))
            top = bottom + s(8)
            if C.classic:
                rounded(c, margin, top, w - margin, top + log_h, s(11), fill=C.panel, outline=C.panel_edge, tags='plate')
            else:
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
        self.refresh_activity()
        self.layout()

    def refresh_activity(self):
        self.activity.configure(text='Hide activity' if self.log_open else 'Show activity',
                                icon='chevron-down' if self.log_open else 'chevron-right')

    def set_busy(self, value):
        self.busy = value
        self.picker.state(['disabled'] if value or self.updating else ['!disabled'])
        self.refresh_share_state()
        self.sync_button.state(['disabled'] if value or not self.game else ['!disabled'])
        self.price_button_state()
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
            self.core.log('The installed Forever Flip is a beta, so the beta channel is on. Switch '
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

    # Forever Flip Sync's own updates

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
        agent = f'ForeverFlipSync/{self.core.VERSION}'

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
        self.report = self.core.community_report(state if isinstance(state, dict) else {})
        self.request_layout()

    # GitHub sign-in

    def refresh_share_state(self):
        """Sharing needs a GitHub sign-in: the switch is usable only then."""
        usable = self.account is not None and not self.busy and not self.args.download_only
        self.share_button.state(['!disabled'] if usable else ['disabled'])
        if self.args.download_only:
            self.share_hint.set('Sharing is off for this run (--download-only).')
        elif self.account is None:
            self.share_hint.set('Signing in enables public scan sharing. Downloads need no GitHub account.')
        else:
            self.share_hint.set('')  # signed in: the switch says it all
        if self.login_running:
            self.login_button.configure(text='Cancel')
        elif self.account and self.account[1] == 'helper':
            self.login_button.configure(text='Sign out')
        elif self.account and self.account[1] == 'environment':
            self.login_button.configure(text='External token')
        else:
            self.login_button.configure(text='Switch account' if self.account else 'Sign in')
        external = self.account and self.account[1] == 'environment'
        self.login_button.state(['disabled'] if external and not self.login_running else ['!disabled'])
        if not self.login_running and self.code_text.get():
            self.code_box.clear()
        if self.account and not self.login_running:
            self.account_text.set(f'{self.account[0]}{SOURCES.get(self.account[1], "")}')
        elif not self.login_running:
            self.account_text.set('Not signed in')

    def check_account(self):
        def work():
            token, source = self.core.token_source(self.config)
            if not token:
                self.events.put(('account', None))
                return
            try:
                login = github_login.whoami(token, f'ForeverFlipSync/{self.core.VERSION}')
            except Exception:
                login = 'GitHub'  # offline: the sign-in is kept, its name is read later
            self.events.put(('account', (login, source)))
        threading.Thread(target=work, daemon=True).start()

    def sign_in_or_out(self):
        if self.login_running:
            self.login_cancel = True
            self.code_box.clear()
            self.account_text.set('Cancelling GitHub sign-in…')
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
        agent = f'ForeverFlipSync/{self.core.VERSION}'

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

    def price_button_state(self):
        ready = self.game and self.site_linked and not self.busy and not self.site_running
        self.prices_button.state(['!disabled'] if ready else ['disabled'])

    def refresh_site_state(self):
        if self.site_running:
            self.site_button.configure(text='Cancel')
            self.price_button_state()
            return
        linked = site_link.load_token(self.folder) is not None
        if linked != self.site_linked:
            self.site_linked = linked
            self.request_layout()
        self.price_button_state()
        self.site_button.configure(text='Sign out' if linked else 'Sign in')
        self.site_text.set('Linked' if linked else 'Not linked')

    def site_in_or_out(self):
        site, agent = site_link.site_url(self.config), f'ForeverFlipSync/{self.core.VERSION}'
        if self.site_running:
            self.site_cancel = True
            self.site_code_box.clear()
            self.site_text.set('Cancelling site sign-in…')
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
                self.events.put(('site_code', {k: device[k] for k in ('user_code', 'verification_uri')}))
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
                explicit = self.args.game or os.environ.get('FF_GAME')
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
            self.price_result.set('')
        self.refresh_installs()
        self.show_community()
        self.candidates = []
        self.path_text.set('')
        self.refresh_update_button()
        self.status.set('Ready' if self.auto.get() else 'Automatic sync paused')
        self.tone('ok' if self.auto.get() else 'idle')
        self.sync_button.state(['!disabled'])
        self.price_button_state()

    def choose_game(self):
        chosen = filedialog.askdirectory(title='Choose WoW Forever or its parent installation folder',
                                        initialdir=str(self.game.parent) if self.game else None, parent=self.root)
        if chosen:
            self.select_game(chosen)

    def autostart_changed(self):
        try:
            if self.autostart_on.get():
                autostart.enable()
                self.core.log('Forever Flip Sync starts with Windows, hidden in the tray.')
                if not self.tray_on.get() and tray.available():
                    # started in the tray, closing the window must keep it there
                    self.tray_on.set(True)
                    self.tray_changed()
            else:
                autostart.disable()
                self.core.log('Forever Flip Sync no longer starts with Windows.')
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

    def download_site_prices(self):
        if self.busy or self.site_running or not self.game or self.closing:
            return
        if not site_link.load_token(self.folder):
            self.refresh_site_state()
            self.status.set('Sign in to the site under Data sources to download prices')
            self.tone('warn')
            return
        self.set_busy(True)
        self.price_result.set('')
        self.status.set('Checking hourly site prices…')
        game = self.game
        session = self.session

        def work():
            try:
                current = session
                if current is None:
                    path = self.state_file(game)
                    state = self.core.load_json(path, {})
                    current = self.core.SyncSession(game, self.core.DEFAULT_REPO, state if isinstance(state, dict) else {},
                                                    path, None, False, self.config, download_only=True)
                try:
                    result = current.download_site_prices()
                finally:
                    self.events.put(('community', self.core.community_report(current.state)))
                self.events.put(('prices_done', result))
            except Exception as error:
                self.events.put(('prices_error', str(error)))
        threading.Thread(target=work, daemon=True).start()

    def start_sync(self, force=False):
        if self.busy or not self.game or self.closing:
            return
        self.set_busy(True)
        share = self.share.get() and self.account is not None
        self.status.set('Syncing prices and sharing scans…' if share else 'Syncing auction data…')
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
                    self.core.log('No saved Forever Flip scan yet. Make a full scan in game, then /reload.')
                try:
                    count = session.sync(force=force)
                finally:
                    self.events.put(('community', self.core.community_report(session.state)))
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
                self.report = value
                self.request_layout()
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
                self.core.log(f'Forever Flip Sync {addon_update.sync_brand(value["version"])} was downloaded and matches its published SHA-256. '
                              'It runs from the next start; your settings stay as they are.')
            elif kind == 'helper_error':
                self.helper_running = False
                if self.helper_release:
                    self.helper_link.configure(text='Download')
                    self.helper_text.set(f'{addon_update.sync_brand(self.helper_release["version"])} available'
                                         + (' (download cancelled)' if value == 'cancelled' else ' (download failed)'))
                else:
                    self.helper_text.set('Could not check for updates')
                if value != 'cancelled':
                    self.core.log(f'Forever Flip Sync update: {value}.')
            elif kind == 'account':
                self.account = value
                self.refresh_share_state()
            elif kind == 'login_code':
                if not self.login_running or self.login_cancel or self.closing:
                    continue
                code, url = value['user_code'], value['verification_uri']
                self.refresh_share_state()
                self.code_box.present(code)
                self.account_text.set('Waiting for your approval on GitHub…')
                self.core.log(f'Enter the GitHub code shown in Data sources at {url} and approve.')
                webbrowser.open(url)
            elif kind == 'signed_in':
                self.account, self.session = (value, 'helper'), None
                self.core.log(f'Signed in to GitHub as {value}. Your scans are shared from now on.')
                if not self.args.download_only and not self.share.get():
                    self.share.set(True)
                    self.options_changed()
                self.login_finished()
            elif kind == 'site_code':
                if not self.site_running or self.site_cancel or self.closing:
                    continue
                code, url = value['user_code'], value['verification_uri']
                self.site_code_box.present(code)
                self.site_text.set('Waiting for approval on the site…')
                self.core.log('Sign in to the Forever Flip site and enter the code shown in Data sources.')
                webbrowser.open(url)
            elif kind in ('site_left', 'site_leave_error'):
                self.set_busy(False)
                self.price_result.set('')
                self.refresh_site_state()
                self.status.set(value)
                self.tone('ok' if kind == 'site_left' else 'error')
                self.core.log(value)
            elif kind == 'site_done':
                self.site_running = False
                self.site_code_box.clear()
                self.site_button.state(['disabled'] if self.busy else ['!disabled'])
                self.core.log(value)
                self.refresh_site_state()
                if 'Linked' in value:
                    self.start_sync(force=True)
            elif kind == 'login_error':
                self.core.log(f'Not signed in: {value}.')
                self.login_finished()
            elif kind in ('prices_done', 'prices_error'):
                self.set_busy(False)
                self.refresh_site_state()
                self.price_result.set(value)
                self.status.set('Site prices ready' if kind == 'prices_done' else 'Site price error')
                self.tone('ok' if kind == 'prices_done' else 'error')
                self.core.log(f'Site prices: {value}')
            elif kind in ('synced', 'error'):
                self.set_busy(False)
                self.refresh_site_state()
                self.price_result.set('')
                if kind == 'synced':
                    if value is not None:  # an upload follow-up does not check the community index
                        scans = f'{value:,} {"scan" if value == 1 else "scans"}' if value else 'No scans yet'
                        self.last_sync.set(scans + ' · checked ' + time.strftime('%H:%M'))
                    self.status.set('Up to date')
                    self.tone('ok')
                    if self.site_linked and self.report.get('website_notice'):
                        self.status.set('Website prices unavailable')
                        self.tone('warn')
                    elif self.share.get() and self.account is None:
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
        # With "Keep in tray on close" the window only hides: syncing and sharing go on.
        if self.tray_on.get() and tray.available() and not self.quitting:
            # Hide only with the icon there: a hidden window without an icon could not come back.
            if self.tray.show('Forever Flip Sync keeps syncing here. Right-click the icon to open it or quit.') \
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
