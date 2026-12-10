"""Draws the design system's SVG icons (assets/icons) with Pillow.

Tk 8.6 cannot read SVG, and the icons are one small family: 24x24 line drawings of paths, circles and
ellipses with round caps. This reads that subset (M L H V C A Z, absolute and relative) and draws it
four times larger, then shrinks it, at any pixel size the screen's scale asks for. Without Pillow
`render` returns None and the caller leaves the place empty.
"""

from __future__ import annotations

import math
import pathlib
import re
import sys
from xml.etree import ElementTree

try:
    from PIL import Image, ImageDraw
except ImportError:  # a run from the sources without Pillow
    Image = ImageDraw = None

ASSETS = pathlib.Path(getattr(sys, '_MEIPASS', pathlib.Path(__file__).resolve().parent))/'assets'
SUPER = 4
TOKEN = re.compile(r'[MmLlHhVvCcAaZz]|-?(?:\d+\.?\d*|\.\d+)(?:e-?\d+)?')
ARGS = {'M': 2, 'L': 2, 'H': 1, 'V': 1, 'C': 6, 'A': 7, 'Z': 0}


def available() -> bool:
    return Image is not None


def _arc(p0, rx, ry, rotation, large, sweep, p1, steps=24):
    """Points along an SVG elliptical arc (endpoint form, as in the SVG specification's appendix)."""
    (x1, y1), (x2, y2) = p0, p1
    if (x1, y1) == (x2, y2):
        return []
    rx, ry = abs(rx), abs(ry)
    if not rx or not ry:
        return [p1]
    phi = math.radians(rotation)
    cp, sp = math.cos(phi), math.sin(phi)
    dx, dy = (x1 - x2) / 2, (y1 - y2) / 2
    x1p, y1p = cp * dx + sp * dy, -sp * dx + cp * dy
    scale = x1p ** 2 / rx ** 2 + y1p ** 2 / ry ** 2
    if scale > 1:
        rx, ry = rx * math.sqrt(scale), ry * math.sqrt(scale)
    num = rx ** 2 * ry ** 2 - rx ** 2 * y1p ** 2 - ry ** 2 * x1p ** 2
    den = rx ** 2 * y1p ** 2 + ry ** 2 * x1p ** 2
    coef = math.sqrt(max(0.0, num / den)) * (-1 if large == sweep else 1)
    cxp, cyp = coef * rx * y1p / ry, -coef * ry * x1p / rx
    cx, cy = cp * cxp - sp * cyp + (x1 + x2) / 2, sp * cxp + cp * cyp + (y1 + y2) / 2

    def angle(ux, uy, vx, vy):
        a = math.atan2(ux * vy - uy * vx, ux * vx + uy * vy)
        return a

    start = angle(1, 0, (x1p - cxp) / rx, (y1p - cyp) / ry)
    extent = angle((x1p - cxp) / rx, (y1p - cyp) / ry, (-x1p - cxp) / rx, (-y1p - cyp) / ry)
    if not sweep and extent > 0:
        extent -= 2 * math.pi
    elif sweep and extent < 0:
        extent += 2 * math.pi
    out = []
    for i in range(1, steps + 1):
        t = start + extent * i / steps
        x, y = rx * math.cos(t), ry * math.sin(t)
        out.append((cp * x - sp * y + cx, sp * x + cp * y + cy))
    return out


def path_points(data: str) -> list:
    """The subpaths of an SVG path as lists of points; a closed one repeats its first point."""
    tokens, i = TOKEN.findall(data), 0
    paths, current, pos, start, command = [], [], (0.0, 0.0), (0.0, 0.0), None
    while i < len(tokens):
        if tokens[i].isalpha():
            command, i = tokens[i], i + 1
            if command in 'Zz':
                if current:
                    current.append(start)
                    paths.append(current)
                    current, pos = [], start
                continue
        upper, relative = command.upper(), command.islower()
        n = ARGS[upper]
        args = [float(t) for t in tokens[i:i + n]]
        i += n
        ox, oy = pos if relative else (0.0, 0.0)
        if upper == 'M':
            if current:
                paths.append(current)
            pos = start = (args[0] + ox, args[1] + oy)
            current = [pos]
            command = 'l' if relative else 'L'  # further pairs are line-tos
        elif upper == 'L':
            pos = (args[0] + ox, args[1] + oy)
            current.append(pos)
        elif upper == 'H':
            pos = (args[0] + (pos[0] if relative else 0), pos[1])
            current.append(pos)
        elif upper == 'V':
            pos = (pos[0], args[0] + (pos[1] if relative else 0))
            current.append(pos)
        elif upper == 'C':
            p1, p2, p3 = (args[0] + ox, args[1] + oy), (args[2] + ox, args[3] + oy), (args[4] + ox, args[5] + oy)
            for k in range(1, 17):
                t = k / 16
                a, b, c, d = (1 - t) ** 3, 3 * (1 - t) ** 2 * t, 3 * (1 - t) * t ** 2, t ** 3
                current.append((a * pos[0] + b * p1[0] + c * p2[0] + d * p3[0],
                                a * pos[1] + b * p1[1] + c * p2[1] + d * p3[1]))
            pos = p3
        elif upper == 'A':
            end = (args[5] + ox, args[6] + oy)
            current.extend(_arc(pos, args[0], args[1], args[2], int(args[3]), int(args[4]), end))
            pos = end
    if current:
        paths.append(current)
    return paths


def _read(path: pathlib.Path):
    """(view box size, stroke colour, stroke width, shapes) of one icon file."""
    root = ElementTree.parse(path).getroot()
    box = [float(v) for v in root.get('viewBox', '0 0 24 24').split()]
    width = float(root.get('stroke-width', 1.65))
    shapes = []
    for node in root.iter():
        tag = node.tag.rsplit('}', 1)[-1]
        if tag == 'path':
            shapes.append(('path', path_points(node.get('d', ''))))
        elif tag in ('circle', 'ellipse'):
            rx = float(node.get('rx', node.get('r', 0)))
            ry = float(node.get('ry', node.get('r', 0)))
            shapes.append(('ellipse', (float(node.get('cx', 0)), float(node.get('cy', 0)), rx, ry)))
        elif tag == 'rect':
            x, y = float(node.get('x', 0)), float(node.get('y', 0))
            w, h = float(node.get('width', 0)), float(node.get('height', 0))
            shapes.append(('path', [[(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)]]))
    return box[2], root.get('stroke', '#ffffff'), width, shapes


_CACHE: dict = {}


def render(theme: str, name: str, size: int, color: str | None = None, folder: pathlib.Path = ASSETS):
    """The icon `name` of `theme` ("dark" or "light") as a square RGBA Pillow image `size` pixels
    wide, in `color` instead of the file's own when given; None without Pillow or when the file is
    missing or unreadable."""
    if not available() or size < 1:
        return None
    key = (str(folder), theme, name, size, color)
    if key in _CACHE:
        return _CACHE[key]
    try:
        view, colour, stroke, shapes = _read(folder/'icons'/theme/f'{name}.svg')
        colour = color or colour
    except (OSError, ElementTree.ParseError, ValueError, KeyError, IndexError):
        _CACHE[key] = None
        return None
    big = size * SUPER
    k = big / view
    image = Image.new('RGBA', (big, big), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    width = max(1, round(stroke * k))
    r = width / 2

    def dot(x, y):
        draw.ellipse((x - r, y - r, x + r, y + r), fill=colour)

    for kind, data in shapes:
        if kind == 'ellipse':
            cx, cy, rx, ry = data
            draw.ellipse(((cx - rx) * k, (cy - ry) * k, (cx + rx) * k, (cy + ry) * k), outline=colour, width=width)
            continue
        for points in data:
            pts = [(x * k, y * k) for x, y in points]
            if len(pts) == 1 or max(abs(pts[0][0] - p[0]) + abs(pts[0][1] - p[1]) for p in pts) < 0.01 * k:
                dot(*pts[0])  # "h.01": a round dot
                continue
            draw.line(pts, fill=colour, width=width, joint='curve')
            dot(*pts[0])
            dot(*pts[-1])  # round caps
    result = image.resize((size, size), Image.LANCZOS)
    _CACHE[key] = result
    return result
