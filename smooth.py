"""Smooth edges for the window's drawings.

Tk's canvas draws curves without anti-aliasing: round corners, circles and icons came out as steps.
Here the same canvas calls are drawn by Pillow four times larger and shrunk, and the picture is put
on the canvas. Text is left to Tk, which smooths it itself. Without Pillow (a run from the sources
without it) nothing changes: the caller draws on the canvas as before.
"""

from __future__ import annotations

import collections
import math

try:
    from PIL import Image, ImageDraw, ImageTk
except ImportError:  # the packaged helper has Pillow; a source run may not
    Image = ImageDraw = ImageTk = None

SCALE = 4
PAD = 3  # room around a drawing for its outline
KEEP = 160  # pictures kept for drawings made again (hover, resize, the spinner's turn)


def available() -> bool:
    return ImageTk is not None


def _flat(coords) -> list:
    if len(coords) == 1 and isinstance(coords[0], (list, tuple)):
        coords = coords[0]
    return [float(v) for v in coords]


def _spline(points, closed, steps=12):
    """Tk's smooth=True: a quadratic curve round each point, from midpoint to midpoint."""
    if len(points) < 3:
        return points
    mid = lambda a, b: ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)  # noqa: E731
    n = len(points)
    out = []
    for i in range(n) if closed else range(1, n - 1):
        control = points[i]
        start = mid(points[i - 1], control) if closed or i > 1 else points[0]
        end = mid(control, points[(i + 1) % n]) if closed or i < n - 2 else points[-1]
        for k in range(steps + 1):
            t = k / steps
            out.append(tuple((1 - t) ** 2 * start[a] + 2 * (1 - t) * t * control[a] + t ** 2 * end[a]
                             for a in (0, 1)))
    return out


class Surface:
    """Takes the canvas drawing calls and keeps them, in the picture's own large coordinates."""

    def __init__(self, x, y):
        self.x, self.y, self.ops = x, y, []

    def _points(self, coords):
        flat = _flat(coords)
        return [((flat[i] - self.x) * SCALE, (flat[i + 1] - self.y) * SCALE) for i in range(0, len(flat), 2)]

    def _add(self, kind, *args):
        self.ops.append((kind,) + args)

    def create_rectangle(self, *coords, fill='', outline='', width=1, tags=()):
        (x1, y1), (x2, y2) = self._points(coords)
        self._add('rectangle', (x1, y1, x2, y2), fill, outline, width * SCALE)

    def create_oval(self, *coords, fill='', outline='', width=1, tags=()):
        (x1, y1), (x2, y2) = self._points(coords)
        self._add('oval', (x1, y1, x2, y2), fill, outline, width * SCALE)

    def create_arc(self, *coords, start=0, extent=90, style='arc', outline='black', width=1, fill='', tags=()):
        (x1, y1), (x2, y2) = self._points(coords)
        self._add('arc', (x1, y1, x2, y2), float(start), float(extent), outline, width * SCALE)

    def create_line(self, *coords, fill='black', width=1, smooth=False, capstyle='butt', joinstyle='round',
                    arrow=None, arrowshape=(8, 10, 3), splinesteps=12, tags=()):
        points = self._points(coords)
        if smooth:
            points = _spline(points, False, splinesteps)
        head = tuple(v * SCALE for v in arrowshape) if arrow == 'last' else None
        self._add('line', tuple(points), fill, width * SCALE, capstyle == 'round', head)

    def create_polygon(self, *coords, fill='black', outline='', width=1, smooth=False, splinesteps=12,
                       joinstyle='round', tags=()):
        points = self._points(coords)
        if smooth:
            points = _spline(points, True, splinesteps)
        self._add('polygon', tuple(points), fill, outline, width * SCALE)

    def render(self, size):
        image = Image.new('RGBA', (size[0] * SCALE, size[1] * SCALE), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        for op in self.ops:
            getattr(self, '_draw_' + op[0])(draw, *op[1:])
        return image.resize(size, Image.LANCZOS)

    @staticmethod
    def _stroke(draw, points, colour, width, round_ends):
        width = max(1, int(round(width)))
        draw.line(points, fill=colour, width=width, joint='curve')
        if round_ends:
            r = width / 2
            for x, y in (points[0], points[-1]):
                draw.ellipse((x - r, y - r, x + r, y + r), fill=colour)

    def _draw_rectangle(self, draw, box, fill, outline, width):
        x1, y1, x2, y2 = box
        if fill and x2 - x1 >= 1 and y2 - y1 >= 1:
            draw.rectangle((x1, y1, x2 - 1, y2 - 1), fill=fill)
        if outline and outline != fill:
            self._stroke(draw, [(x1, y1), (x2, y1), (x2, y2), (x1, y2), (x1, y1)], outline, width, False)

    def _draw_oval(self, draw, box, fill, outline, width):
        x1, y1, x2, y2 = box
        grow = width / 2 if outline else 0  # Tk centres the outline on the box
        line = int(round(width)) if outline and outline != fill else 0
        draw.ellipse((x1 - grow, y1 - grow, x2 + grow, y2 + grow), fill=fill or (outline if not line else None),
                     outline=outline if line else None, width=line or 1)

    @staticmethod
    def _crisp(width):
        """A one-pixel line sits on a pixel's middle, else it is spread faintly over two."""
        return SCALE / 2 if width == SCALE else 0

    def _draw_arc(self, draw, box, start, extent, outline, width):
        x1, y1, x2, y2 = (v + self._crisp(width) for v in box)
        grow = width / 2
        # Tk turns anticlockwise from three o'clock, Pillow clockwise
        draw.arc((x1 - grow, y1 - grow, x2 + grow, y2 + grow), -(start + extent), -start, fill=outline,
                 width=max(1, int(round(width))))

    def _draw_line(self, draw, points, colour, width, round_ends, head):
        half = self._crisp(width)
        points = [(x + half, y + half) for x, y in points]
        self._stroke(draw, points, colour, width, round_ends)
        if head and len(points) > 1:
            (ax, ay), (bx, by) = points[-2], points[-1]
            angle = math.atan2(by - ay, bx - ax)
            ux, uy = math.cos(angle), math.sin(angle)
            back, side = head[1], head[2] + width / 2
            base = (bx - ux * back, by - uy * back)
            draw.polygon([(bx, by), (base[0] - uy * side, base[1] + ux * side),
                          (bx - ux * head[0], by - uy * head[0]),
                          (base[0] + uy * side, base[1] - ux * side)], fill=colour)

    def _draw_polygon(self, draw, points, fill, outline, width):
        if fill:
            draw.polygon(points, fill=fill)
        if outline and outline != fill:
            self._stroke(draw, list(points) + [points[0]], outline, width, True)


_cache: collections.OrderedDict = collections.OrderedDict()


def picture(canvas, box, paint):
    """The drawing `paint(surface)` makes inside `box`, as a PhotoImage and where it goes."""
    x1, y1 = math.floor(box[0]) - PAD, math.floor(box[1]) - PAD
    size = (math.ceil(box[2]) + PAD - x1, math.ceil(box[3]) + PAD - y1)
    surface = Surface(x1, y1)
    paint(surface)
    key = (canvas.winfo_toplevel(), size, tuple(surface.ops))
    image = _cache.pop(key, None) or ImageTk.PhotoImage(surface.render(size), master=canvas)
    _cache[key] = image
    while len(_cache) > KEEP:
        _cache.popitem(last=False)
    return image, x1, y1


def hold(canvas, item, image):
    """Tk shows a PhotoImage only while Python keeps it; those of deleted items are let go."""
    held = canvas.__dict__.setdefault('_pictures', {})
    for old in [i for i in held if not canvas.type(i)]:
        del held[old]
    held[item] = image


def draw(canvas, box, paint, tags=()):
    """Puts the smoothed drawing on the canvas; returns its item, or None after drawing it plainly."""
    if not available() or not hasattr(canvas, 'create_image'):
        paint(canvas)
        return None
    image, x, y = picture(canvas, box, paint)
    item = canvas.create_image(x, y, image=image, anchor='nw', tags=tags)
    hold(canvas, item, image)
    return item
