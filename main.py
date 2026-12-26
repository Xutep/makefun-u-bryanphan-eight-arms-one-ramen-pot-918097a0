#!/usr/bin/env python3
"""Eight Arms, One Ramen Pot.

A deterministic, standard-library-only program that draws one square
illustration of a focused octopus chef running a busy ramen kitchen and
writes it to /output/entry.png (1024x1024).

The picture is painted on a 2x supersampled canvas with scanline
primitives (ellipses, polygons, tapered tentacle strokes, alpha glows)
and box-downsampled, which gives clean anti-aliased cartoon edges
without any third-party imaging library.
"""

import math
import os
import struct
import zlib

SS = 2                      # supersampling factor
SIZE = 1024                 # final image is SIZE x SIZE
W = SIZE * SS
H = SIZE * SS
PIX = bytearray(W * H * 3)


def C(hexstr):
    """'#rrggbb' -> (r, g, b)."""
    h = hexstr.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def mix(a, b, t):
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


# ---------------------------------------------------------------- palette
INK = C("#3a1f2e")          # warm dark outline
WALL_TOP = C("#40263a")
WALL_MID = C("#7a3b3f")
WALL_LOW = C("#a85a3c")
CREAM = C("#ffe9c4")
PAPER = C("#fff6e3")
RED = C("#d64541")
RED_DK = C("#a92e35")
ORANGE = C("#f28c38")
AMBER = C("#ffc65c")
WOOD = C("#8a5632")
WOOD_DK = C("#5f3a22")
WOOD_LT = C("#b07a45")
INDIGO = C("#2e4370")
INDIGO_DK = C("#22335a")
TEAL = C("#2f7f7a")
SKIN = C("#ef7d9b")         # octopus pink
SKIN_LT = C("#ffb3c2")
SKIN_DK = C("#d6567e")
SKIN_SH = C("#c94a72")
WHITE = C("#ffffff")
BROTH = C("#f6b352")
NOODLE = C("#ffd98a")
GREEN = C("#5da653")
GREEN_DK = C("#3c7a3e")
STEEL = C("#cfd6dd")
STEEL_DK = C("#8d99a6")
BLACK = C("#241722")


# ------------------------------------------------------------ raster core
def span(y, x0, x1, col, alpha=255):
    """Fill one horizontal run on supersampled row y."""
    if y < 0 or y >= H:
        return
    x0 = max(0, int(round(x0)))
    x1 = min(W - 1, int(round(x1)))
    if x1 < x0:
        return
    base = (y * W + x0) * 3
    n = x1 - x0 + 1
    if alpha >= 255:
        PIX[base:base + n * 3] = bytes(col) * n
    else:
        a = alpha / 255.0
        ia = 1.0 - a
        r, g, b = col
        for i in range(base, base + n * 3, 3):
            PIX[i] = int(PIX[i] * ia + r * a)
            PIX[i + 1] = int(PIX[i + 1] * ia + g * a)
            PIX[i + 2] = int(PIX[i + 2] * ia + b * a)


def rect(x0, y0, x1, y1, col, alpha=255):
    for y in range(int(y0 * SS), int(y1 * SS) + 1):
        span(y, x0 * SS, x1 * SS, col, alpha)


def ellipse(cx, cy, rx, ry, col, alpha=255, y_lo=None, y_hi=None):
    cx, cy, rx, ry = cx * SS, cy * SS, rx * SS, ry * SS
    y0 = int(cy - ry)
    y1 = int(cy + ry)
    if y_lo is not None:
        y0 = max(y0, int(y_lo * SS))
    if y_hi is not None:
        y1 = min(y1, int(y_hi * SS))
    for y in range(y0, y1 + 1):
        t = (y - cy) / ry if ry else 0.0
        if abs(t) > 1.0:
            continue
        dx = rx * math.sqrt(max(0.0, 1.0 - t * t))
        span(y, cx - dx, cx + dx, col, alpha)


def circle(cx, cy, r, col, alpha=255):
    ellipse(cx, cy, r, r, col, alpha)


def rrect(x0, y0, x1, y1, rad, col, alpha=255):
    """Rounded rectangle via per-row inset."""
    for yy in range(int(y0 * SS), int(y1 * SS) + 1):
        y = yy / SS
        inset = 0.0
        if y < y0 + rad:
            d = (y0 + rad) - y
            inset = rad - math.sqrt(max(0.0, rad * rad - d * d))
        elif y > y1 - rad:
            d = y - (y1 - rad)
            inset = rad - math.sqrt(max(0.0, rad * rad - d * d))
        span(yy, (x0 + inset) * SS, (x1 - inset) * SS, col, alpha)


def polygon(pts, col, alpha=255):
    """Scanline polygon fill; pts are (x, y) in final-image space."""
    ys = [p[1] for p in pts]
    y0, y1 = int(min(ys) * SS), int(max(ys) * SS)
    n = len(pts)
    for yy in range(y0, y1 + 1):
        y = yy / SS
        xs = []
        for i in range(n):
            ax, ay = pts[i]
            bx, by = pts[(i + 1) % n]
            if (ay <= y < by) or (by <= y < ay):
                xs.append(ax + (y - ay) * (bx - ax) / (by - ay))
        xs.sort()
        for i in range(0, len(xs) - 1, 2):
            span(yy, xs[i] * SS, xs[i + 1] * SS, col, alpha)


def capsule(p1, p2, r, col, alpha=255):
    """Thick line segment with round caps."""
    (x1, y1), (x2, y2) = p1, p2
    dx, dy = x2 - x1, y2 - y1
    ln = math.hypot(dx, dy) or 1.0
    nx, ny = -dy / ln * r, dx / ln * r
    polygon([(x1 + nx, y1 + ny), (x2 + nx, y2 + ny),
             (x2 - nx, y2 - ny), (x1 - nx, y1 - ny)], col, alpha)
    circle(x1, y1, r, col, alpha)
    circle(x2, y2, r, col, alpha)


def stroke(pts, r, col, alpha=255):
    for a, b in zip(pts, pts[1:]):
        capsule(a, b, r, col, alpha)


def smooth(pts, rounds=3):
    """Chaikin corner cutting for flowing curves."""
    pts = list(pts)
    for _ in range(rounds):
        out = [pts[0]]
        for a, b in zip(pts, pts[1:]):
            out.append((a[0] * 0.75 + b[0] * 0.25, a[1] * 0.75 + b[1] * 0.25))
            out.append((a[0] * 0.25 + b[0] * 0.75, a[1] * 0.25 + b[1] * 0.75))
        out.append(pts[-1])
        pts = out
    return pts


def arc_pts(cx, cy, rx, ry, a0, a1, n=40):
    return [(cx + rx * math.cos(a0 + (a1 - a0) * i / n),
             cy + ry * math.sin(a0 + (a1 - a0) * i / n)) for i in range(n + 1)]


def tentacle(pts, r0, r1, col=SKIN, outline=True, suckers=True):
    """A tapered, outlined octopus arm following a smoothed path."""
    path = smooth(pts, 3)
    total = len(path) - 1
    if outline:
        for i, (a, b) in enumerate(zip(path, path[1:])):
            r = r0 + (r1 - r0) * (i / total)
            capsule(a, b, r + 4.5, INK)
    for i, (a, b) in enumerate(zip(path, path[1:])):
        r = r0 + (r1 - r0) * (i / total)
        capsule(a, b, r, col)
    # glossy highlight along the upper edge
    for i, (a, b) in enumerate(zip(path, path[1:])):
        r = r0 + (r1 - r0) * (i / total)
        capsule((a[0], a[1] - r * 0.42), (b[0], b[1] - r * 0.42),
                max(2.0, r * 0.30), SKIN_LT, 150)
    if suckers:
        for i in range(4, len(path) - 2, 6):
            x, y = path[i]
            r = r0 + (r1 - r0) * (i / total)
            circle(x, y + r * 0.45, max(2.5, r * 0.26), SKIN_LT, 200)
            circle(x, y + r * 0.45, max(1.2, r * 0.13), SKIN_DK, 200)
    return path[-1]


def steam(cx, cy, scale=1.0, alpha=120):
    """One curling wisp of steam."""
    pts = [(cx, cy), (cx - 16 * scale, cy - 42 * scale),
           (cx + 14 * scale, cy - 84 * scale),
           (cx - 10 * scale, cy - 126 * scale),
           (cx + 8 * scale, cy - 164 * scale)]
    path = smooth(pts, 3)
    for i, (a, b) in enumerate(zip(path, path[1:])):
        r = (4.5 + 6 * i / len(path)) * scale
        capsule(a, b, r, WHITE, max(28, alpha - i * 3))


def sparkle(cx, cy, r, col=AMBER):
    polygon([(cx, cy - r), (cx + r * 0.22, cy - r * 0.22), (cx + r, cy),
             (cx + r * 0.22, cy + r * 0.22), (cx, cy + r),
             (cx - r * 0.22, cy + r * 0.22), (cx - r, cy),
             (cx - r * 0.22, cy - r * 0.22)], col)


# tiny stroke font, letters on a 0..1 grid (y down)
GLYPHS = {
    "R": [[(0, 1), (0, 0), (0.62, 0), (0.78, 0.22), (0.62, 0.46), (0, 0.46)],
          [(0.42, 0.46), (0.8, 1)]],
    "A": [[(0, 1), (0.42, 0), (0.84, 1)], [(0.2, 0.62), (0.64, 0.62)]],
    "M": [[(0, 1), (0, 0), (0.42, 0.55), (0.84, 0), (0.84, 1)]],
    "E": [[(0.72, 0), (0, 0), (0, 1), (0.72, 1)], [(0, 0.5), (0.58, 0.5)]],
    "N": [[(0, 1), (0, 0), (0.84, 1), (0.84, 0)]],
    "8": [[(0.42, 0), (0.74, 0.14), (0.7, 0.4), (0.42, 0.52), (0.14, 0.4),
           (0.1, 0.14), (0.42, 0)],
          [(0.42, 0.52), (0.78, 0.66), (0.74, 0.94), (0.42, 1), (0.1, 0.94),
           (0.06, 0.66), (0.42, 0.52)]],
    "!": [[(0.4, 0), (0.4, 0.68)]],
}


def text(s, cx, cy, size, col, weight=None):
    weight = weight or size * 0.13
    adv = size * 0.98
    x = cx - adv * len(s) / 2
    for ch in s:
        if ch == "!":
            circle(x + size * 0.4, cy + size * 0.92, weight * 0.75, col)
        for line in GLYPHS.get(ch, []):
            stroke([(x + px * size, cy + py * size) for px, py in line],
                   weight / 2, col)
        x += adv


# ------------------------------------------------------------------- props
def bowl(cx, cy, s=1.0, shell=RED, broth=BROTH, toppings=True):
    """A ramen bowl seen slightly from above; (cx, cy) is the rim centre."""
    # foot + body
    ellipse(cx, cy + 52 * s, 34 * s, 10 * s, INK)
    body = [(cx - 92 * s, cy), (cx + 92 * s, cy)]
    body += arc_pts(cx, cy, 92 * s, 62 * s, 0, math.pi, 36)[::-1]
    polygon([(x, y + 5 * s) for x, y in body], INK)
    polygon(body, shell)
    # decorative stripe + white dots on the shell
    stripe = arc_pts(cx, cy + 6 * s, 84 * s, 52 * s, 0.25, math.pi - 0.25, 30)
    stroke(stripe, 5 * s, PAPER)
    for ang in (0.7, 1.15, 1.57, 1.99, 2.44):
        circle(cx + 66 * s * math.cos(ang), cy + 40 * s * math.sin(ang) + 8 * s,
               6 * s, PAPER, 220)
    # rim + broth
    ellipse(cx, cy, 94 * s, 30 * s, INK)
    ellipse(cx, cy - 2 * s, 90 * s, 27 * s, PAPER)
    ellipse(cx, cy - 2 * s, 80 * s, 22 * s, broth)
    # noodle swirls
    for dx, dy, rr in ((-38, -4, 20), (2, 3, 24), (40, -5, 18)):
        pts = arc_pts(cx + dx * s, cy + dy * s, rr * s, rr * 0.42 * s,
                      0.2, math.pi * 1.75, 26)
        stroke(pts, 4.2 * s, NOODLE)
    if toppings:
        # halved egg
        ellipse(cx - 52 * s, cy - 10 * s, 20 * s, 13 * s, INK)
        ellipse(cx - 52 * s, cy - 11 * s, 18 * s, 11.5 * s, WHITE)
        circle(cx - 52 * s, cy - 12 * s, 7.5 * s, ORANGE)
        # narutomaki swirl slice
        circle(cx + 56 * s, cy - 9 * s, 13 * s, INK)
        circle(cx + 56 * s, cy - 10 * s, 11.5 * s, WHITE)
        pts = [(cx + 56 * s + 8 * s * math.cos(t) * (1 - t / 14),
                cy - 10 * s + 8 * s * math.sin(t) * (1 - t / 14))
               for t in [i * 0.55 for i in range(12)]]
        stroke(pts, 2.6 * s, SKIN_DK)
        # chopped spring onions
        for dx, dy in ((-14, -13), (8, -15), (26, -8), (-30, 2), (16, 6)):
            circle(cx + dx * s, cy + dy * s, 4.6 * s, GREEN)
            circle(cx + dx * s, cy + dy * s, 2.2 * s, PAPER)
        # nori sheet standing at the back
        polygon([(cx + 30 * s, cy - 16 * s), (cx + 58 * s, cy - 58 * s),
                 (cx + 82 * s, cy - 48 * s), (cx + 58 * s, cy - 10 * s)],
                C("#20392e"))


def pot(cx, cy, s=1.0):
    """The big stock pot; (cx, cy) is the rim centre."""
    ellipse(cx, cy + 128 * s, 108 * s, 16 * s, BLACK, 90)      # shadow
    rrect(cx - 104 * s, cy - 6 * s, cx + 104 * s, cy + 122 * s, 26 * s, INK)
    rrect(cx - 98 * s, cy, cx + 98 * s, cy + 116 * s, 22 * s, STEEL_DK)
    rrect(cx - 98 * s, cy, cx - 30 * s, cy + 116 * s, 22 * s, STEEL)
    rect(cx - 98 * s, cy + 66 * s, cx + 98 * s, cy + 78 * s, RED_DK)
    text("8", cx, cy + 34 * s, 34 * s, PAPER)
    # side handles
    stroke(arc_pts(cx - 104 * s, cy + 42 * s, 26 * s, 20 * s,
                   math.pi * 0.5, math.pi * 1.5, 20), 7 * s, INK)
    stroke(arc_pts(cx + 104 * s, cy + 42 * s, 26 * s, 20 * s,
                   -math.pi * 0.5, math.pi * 0.5, 20), 7 * s, INK)
    # rim + bubbling broth
    ellipse(cx, cy, 106 * s, 30 * s, INK)
    ellipse(cx, cy - 3 * s, 100 * s, 26 * s, STEEL)
    ellipse(cx, cy - 3 * s, 90 * s, 21 * s, C("#e8893a"))
    for dx, dy, r in ((-52, -6, 13), (-8, 2, 17), (38, -8, 12), (64, 3, 9),
                      (-30, 6, 8)):
        circle(cx + dx * s, cy + dy * s, r * s, C("#f7c873"))
        circle(cx + (dx - r * 0.3) * s, cy + (dy - r * 0.35) * s,
               r * 0.32 * s, PAPER, 200)
    for dx, dy in ((-64, 2), (12, -10), (52, 6), (-18, -12)):
        circle(cx + dx * s, cy + dy * s, 4.5 * s, GREEN)


def lantern(cx, cy, s=1.0, col=ORANGE):
    """Hanging paper lantern with a warm halo."""
    for r, a in ((120, 26), (88, 40), (60, 60)):
        circle(cx, cy, r * s, AMBER, a)
    capsule((cx, cy - 150 * s), (cx, cy - 52 * s), 3, INK)
    ellipse(cx, cy, 52 * s, 58 * s, INK)
    ellipse(cx, cy, 47 * s, 53 * s, col)
    for t in (-0.66, -0.33, 0.0, 0.33, 0.66):
        pts = [(cx + 47 * s * math.sin(t) * math.cos(a),
                cy + 53 * s * math.sin(a))
               for a in [i * math.pi / 16 - math.pi / 2 for i in range(17)]]
        stroke(pts, 2.2 * s, mix(col, RED_DK, 0.45), 170)
    ellipse(cx, cy - 8 * s, 30 * s, 36 * s, AMBER, 150)
    rrect(cx - 20 * s, cy - 64 * s, cx + 20 * s, cy - 50 * s, 4 * s, INK)
    rrect(cx - 20 * s, cy + 50 * s, cx + 20 * s, cy + 64 * s, 4 * s, INK)
    capsule((cx, cy + 64 * s), (cx, cy + 92 * s), 3, RED)
    polygon([(cx - 9 * s, cy + 92 * s), (cx + 9 * s, cy + 92 * s),
             (cx + 4 * s, cy + 128 * s), (cx - 4 * s, cy + 128 * s)], RED)


def jar(cx, cy, s, col):
    rrect(cx - 20 * s, cy - 34 * s, cx + 20 * s, cy, 8 * s, INK)
    rrect(cx - 16 * s, cy - 30 * s, cx + 16 * s, cy - 3 * s, 6 * s, col)
    rrect(cx - 22 * s, cy - 44 * s, cx + 22 * s, cy - 32 * s, 5 * s, WOOD_DK)
    rect(cx - 16 * s, cy - 20 * s, cx + 16 * s, cy - 10 * s, PAPER, 190)


def shelf(x0, x1, y):
    rect(x0, y, x1, y + 12, WOOD_DK)
    rect(x0, y, x1, y + 5, WOOD_LT)
    polygon([(x0 + 14, y + 12), (x0 + 34, y + 12), (x0 + 14, y + 34)], WOOD_DK)
    polygon([(x1 - 14, y + 12), (x1 - 34, y + 12), (x1 - 14, y + 34)], WOOD_DK)


def menu_tag(cx, cy, s=1.0):
    capsule((cx, cy - 46 * s), (cx, cy - 24 * s), 2.5, INK)
    rrect(cx - 26 * s, cy - 26 * s, cx + 26 * s, cy + 62 * s, 6 * s, INK)
    rrect(cx - 22 * s, cy - 22 * s, cx + 22 * s, cy + 58 * s, 5 * s, PAPER)
    circle(cx, cy - 12 * s, 9 * s, RED)
    for i, wdt in enumerate((30, 36, 26)):
        rect(cx - wdt * s / 2, cy + (6 + i * 15) * s,
             cx + wdt * s / 2, cy + (11 + i * 15) * s, C("#8a6a4a"))


# ------------------------------------------------------------------- scene
def background():
    # warm vertical gradient wall
    for yy in range(H):
        t = yy / H
        if t < 0.45:
            col = mix(WALL_TOP, WALL_MID, t / 0.45)
        else:
            col = mix(WALL_MID, WALL_LOW, (t - 0.45) / 0.55)
        span(yy, 0, W - 1, col)
    # vertical wall planks
    for x in range(64, 1024, 86):
        rect(x, 0, x + 3, 720, BLACK, 46)
    # big warm glow behind the chef
    for r, a in ((470, 30), (380, 38), (300, 46), (225, 52)):
        ellipse(512, 440, r, r * 0.92, AMBER, a)
    # noren curtains in the top corners
    for x0 in (0, 844):
        rect(x0, 0, x0 + 180, 158, INDIGO_DK)
        for i in range(3):
            px = x0 + i * 60
            rect(px + 3, 0, px + 57, 150, INDIGO)
            circle(px + 30, 74, 19, PAPER, 235)
            circle(px + 30, 74, 10, INDIGO)
            ellipse(px + 30, 152, 28, 12, INDIGO)
        rect(x0, 0, x0 + 180, 12, WOOD_DK)
    # wooden sign
    rrect(322, 26, 702, 126, 16, INK)
    rrect(330, 34, 694, 118, 12, WOOD)
    rrect(342, 44, 682, 108, 9, C("#6e4526"))
    text("RAMEN", 512, 52, 58, CREAM, 9)
    circle(372, 76, 7, RED)
    circle(652, 76, 7, RED)
    # string lights swooping from the sign
    for side in (-1, 1):
        pts = [(512 + side * (190 + i * 26), 60 + 46 * math.sin(i / 9 * math.pi)
                - i * 2) for i in range(11)]
        stroke(smooth(pts, 2), 2.5, INK)
        for i, (x, y) in enumerate(pts[1:-1]):
            col = (AMBER, RED, TEAL, ORANGE)[i % 4]
            circle(x, y + 13, 17, col, 70)
            circle(x, y + 13, 9, col)
            circle(x - 3, y + 9, 3, PAPER, 220)
    lantern(148, 318, 0.92, ORANGE)
    lantern(876, 318, 0.92, RED)
    # shelves with jars and stacked bowls
    shelf(30, 272, 486)
    jar(72, 486, 1.0, TEAL)
    jar(128, 486, 0.85, RED)
    jar(180, 486, 1.05, AMBER)
    for i in range(3):
        ellipse(238, 472 - i * 17, 30, 13, INK)
        ellipse(238, 470 - i * 17, 27, 11, PAPER if i % 2 else INDIGO)
    shelf(752, 994, 486)
    jar(796, 486, 0.9, GREEN)
    jar(850, 486, 1.05, C("#e8e0cc"))
    jar(906, 486, 0.85, ORANGE)
    for i in range(3):
        ellipse(958, 472 - i * 17, 30, 13, INK)
        ellipse(958, 470 - i * 17, 27, 11, RED if i % 2 else PAPER)
    # hanging menu tags + a string of chillies
    menu_tag(92, 590, 0.9)
    menu_tag(936, 592, 0.9)
    pts = [(700 + 8 * math.sin(i), 150 + i * 30) for i in range(6)]
    stroke(smooth(pts, 2), 2.5, GREEN_DK)
    for x, y in pts[1:]:
        ellipse(x + 8, y + 8, 8, 17, RED)
        ellipse(x - 8, y + 14, 8, 17, RED_DK)
    # round wall clock, nearly dinner rush
    circle(300, 208, 40, INK)
    circle(300, 208, 35, PAPER)
    capsule((300, 208), (300, 184), 4, INK)
    capsule((300, 208), (320, 218), 4, INK)
    circle(300, 208, 5, RED)


def octopus_head():
    # body behind the counter
    ellipse(512, 668, 238, 178, INK)
    ellipse(512, 662, 230, 170, SKIN)
    # white chef coat / apron front
    polygon([(392, 612), (632, 612), (676, 760), (348, 760)], PAPER)
    polygon([(392, 612), (632, 612), (644, 664), (380, 664)], C("#f3e3cb"))
    capsule((512, 640), (512, 752), 4, C("#d9c4a3"))
    for y in (676, 712):
        circle(488, y, 7, INK)
        circle(536, y, 7, INK)
    # red neckerchief
    polygon([(452, 596), (572, 596), (512, 668)], INK)
    polygon([(460, 600), (564, 600), (512, 656)], RED)
    circle(512, 604, 15, RED_DK)
    # head dome
    ellipse(512, 438, 212, 202, INK)
    ellipse(512, 432, 204, 194, SKIN)
    ellipse(428, 330, 96, 66, SKIN_LT, 110)          # sheen
    for x, y, r in ((356, 452, 13), (382, 512, 9), (668, 452, 13),
                    (642, 516, 9), (404, 300, 8), (624, 296, 10)):
        circle(x, y, r, SKIN_DK, 130)                # spots
    # headband (hachimaki) with knot tails
    stroke(smooth([(686, 340), (736, 322), (762, 348)], 2), 15, INK)
    stroke(smooth([(686, 340), (736, 322), (762, 348)], 2), 10, PAPER)
    stroke(smooth([(684, 358), (728, 390), (738, 432)], 2), 14, INK)
    stroke(smooth([(684, 358), (728, 390), (738, 432)], 2), 9, PAPER)
    circle(688, 348, 14, PAPER)
    band = smooth([(330, 372), (400, 316), (512, 296), (624, 316),
                   (694, 372)], 3)
    stroke(band, 37, INK)
    stroke(band, 31, PAPER)
    circle(512, 322, 27, INK)
    circle(512, 322, 23, RED)
    circle(504, 314, 7, C("#ff9d8a"))
    # determined brows
    capsule((378, 414), (478, 440), 11, INK)
    capsule((646, 414), (546, 440), 11, INK)
    # eyes, pupils locked on the pot to the left
    for cx in (438, 586):
        ellipse(cx, 482, 45, 52, INK)
        ellipse(cx, 480, 40, 47, WHITE)
        circle(cx - 13, 488, 21, BLACK)
        circle(cx - 20, 478, 7, WHITE)
        circle(cx - 4, 498, 3.5, WHITE)
        pts = arc_pts(cx, 474, 42, 48, math.pi * 1.08, math.pi * 1.92, 24)
        stroke(pts, 6, INK)
    # little nose, open focused mouth, blush
    pts = arc_pts(512, 522, 9, 7, 0.15, math.pi - 0.15, 14)
    stroke(pts, 4, SKIN_SH)
    ellipse(512, 560, 21, 27, INK)
    ellipse(512, 562, 16, 22, C("#7c2438"))
    ellipse(512, 574, 11, 9, C("#e56b7f"))
    ellipse(392, 548, 34, 17, C("#ff8fab"), 150)
    ellipse(632, 548, 34, 17, C("#ff8fab"), 150)
    # flying sweat drops: the dinner rush is real
    for x, y, s in ((316, 300, 1.0), (706, 252, 0.8), (268, 392, 0.7)):
        polygon([(x, y - 20 * s), (x + 11 * s, y + 8 * s),
                 (x - 11 * s, y + 8 * s)], C("#9fd8ef"))
        circle(x, y + 8 * s, 11 * s, C("#9fd8ef"))
        circle(x - 4 * s, y + 4 * s, 3.5 * s, WHITE, 220)


def back_arms():
    """Arms 1-2, painted behind the head so their bases tuck away."""
    # 1 (back left): proudly holding a finished bowl up for service
    tentacle([(368, 580), (282, 566), (214, 536), (196, 500), (216, 486)],
             31, 15, SKIN_SH)
    bowl(228, 452, 0.74, INDIGO)
    steam(214, 424, 0.62, 105)
    steam(248, 428, 0.5, 90)

    # 2 (back right): fanning the steam with a round uchiwa fan
    tentacle([(640, 580), (722, 486), (764, 396), (782, 336)],
             31, 14, SKIN_SH)
    capsule((782, 336), (802, 286), 7, WOOD_DK)
    circle(814, 240, 56, INK)
    circle(814, 240, 50, PAPER)
    for ang in (-2.6, -2.1, -1.57, -1.05, -0.55):
        capsule((806, 288), (814 + 46 * math.cos(ang), 240 + 46 * math.sin(ang)),
                2.5, C("#d9c4a3"))
    circle(814, 240, 23, RED)
    text("8", 814, 223, 36, PAPER, 6)
    sparkle(724, 206, 12)

def front_arms():
    """Arms 3-8, painted over the body and counter so all eight read."""
    # 3 (left): ladling broth from the great pot
    tentacle([(378, 626), (318, 596), (284, 552), (288, 522)], 32, 15)
    capsule((286, 522), (238, 606), 6, WOOD_DK)          # ladle handle
    ellipse(232, 618, 27, 17, INK)
    ellipse(232, 615, 23, 14, STEEL)
    ellipse(232, 613, 17, 10, C("#e8893a"))

    # 4 (right): chopsticks lifting a glorious tangle of noodles
    tentacle([(668, 596), (736, 540), (772, 468), (796, 428)], 32, 15)
    capsule((796, 428), (858, 356), 5, WOOD_DK)
    capsule((806, 442), (872, 378), 5, WOOD_DK)
    for i in range(9):                                    # dangling noodles
        x = 836 + i * 5.5
        drop = 6 + (i % 3)
        pts = [(x + 9 * math.sin(t * 1.9 + i * 1.3), 372 + t * 24)
               for t in range(drop)]
        stroke(smooth(pts, 2), 3.4, NOODLE)
    circle(862, 398, 10, GREEN)                           # caught spring onion
    circle(862, 398, 5, PAPER)

    # 5 (left front): sprinkling spring onions over a waiting bowl
    tentacle([(392, 692), (368, 632), (388, 600), (420, 600)], 29, 14)
    for dx, dy in ((0, 0), (18, 16), (-14, 22), (8, 38), (-22, 44),
                   (24, 52), (-4, 64), (14, 78)):
        circle(430 + dx, 622 + dy, 6, GREEN)
        circle(430 + dx, 622 + dy, 2.8, PAPER)

    # 6 (right front): pouring tea from a squat teapot
    tentacle([(646, 668), (736, 652), (828, 642), (892, 644)], 29, 13)
    ellipse(930, 636, 44, 37, INK)
    ellipse(930, 632, 39, 32, TEAL)
    ellipse(917, 618, 19, 13, C("#57a8a0"), 160)
    polygon([(892, 624), (860, 598), (874, 582), (906, 606)], INK)   # spout
    polygon([(896, 620), (870, 600), (878, 592), (902, 608)], TEAL)
    stroke(arc_pts(968, 628, 19, 23, -1.2, 1.2, 20), 7, INK)         # handle
    circle(930, 596, 12, INK)
    circle(930, 594, 8, WOOD_DK)
    pts = [(866, 594), (882, 652), (892, 706)]                       # tea stream
    stroke(smooth(pts, 2), 4, C("#c97b2d"), 210)

    # 7 (far left): ringing the service bell, order up!
    tentacle([(360, 720), (258, 750), (150, 742), (92, 706)], 27, 13)
    ellipse(52, 714, 36, 11, INK)
    pts = arc_pts(52, 714, 32, 32, math.pi, 0, 26)
    polygon(pts + [(84, 714), (20, 714)], AMBER)
    circle(52, 676, 8, INK)
    for r in (42, 56):
        stroke(arc_pts(52, 702, r, r, -2.4, -0.75, 22), 5, AMBER, 190)
    text("!", 128, 648, 42, AMBER, 8)

    # 8 (far right): presenting a plate of gyoza on the counter
    tentacle([(640, 714), (700, 744), (742, 752), (766, 744)], 27, 13)
    ellipse(812, 748, 72, 21, INK)
    ellipse(812, 744, 67, 18, PAPER)
    ellipse(812, 743, 52, 12, C("#e8dcc4"))
    for dx in (-36, -12, 12, 36):
        pts = arc_pts(812 + dx, 740, 17, 21, math.pi, 0, 18)
        polygon(pts + [(812 + dx + 17, 740), (812 + dx - 17, 740)],
                C("#e8a558"))
        for k in (-8, 0, 8):
            capsule((812 + dx + k, 726), (812 + dx + k, 736), 2.4,
                    C("#c98a44"))
    circle(812, 754, 8, RED)                              # chilli dip dot


def counter_and_food():
    # counter top with perspective, then the wooden front
    polygon([(0, 706), (1024, 706), (1024, 782), (0, 782)], WOOD_LT)
    polygon([(0, 706), (1024, 706), (1024, 726), (0, 726)], C("#c98d54"))
    rect(0, 782, 1024, 1024, WOOD)
    for x in range(0, 1024, 128):
        rect(x, 782, x + 5, 1024, WOOD_DK, 170)
    rect(0, 782, 1024, 796, WOOD_DK)
    # red curtain strips under the counter lip
    for x in range(24, 1024, 128):
        rrect(x, 796, x + 84, 872, 10, RED_DK)
        circle(x + 42, 834, 15, PAPER, 200)
        circle(x + 42, 834, 8, RED_DK)
    # the great pot on its burner, front left
    ellipse(196, 758, 118, 18, BLACK, 90)
    rrect(112, 724, 280, 762, 10, INK)
    for x in (140, 176, 212, 248):
        polygon([(x - 10, 724), (x, 700), (x + 10, 724)], ORANGE)
        polygon([(x - 5, 724), (x, 710), (x + 5, 724)], AMBER)
    pot(196, 636, 0.92)
    steam(158, 600, 0.95, 125)
    steam(226, 604, 0.8, 110)
    # bowls lined up on the counter
    bowl(428, 726, 0.88, RED)
    steam(428, 700, 0.66, 105)
    bowl(618, 734, 0.94, TEAL)
    steam(618, 706, 0.7, 105)
    # noodle bowl under the chopsticks, on a little stand
    rect(806, 640, 906, 656, WOOD_DK)
    rect(822, 656, 838, 716, WOOD_DK)
    rect(874, 656, 890, 716, WOOD_DK)
    bowl(856, 566, 0.86, RED)
    # tea cup catching the pour, soy bottle, chopstick jar
    ellipse(892, 730, 30, 10, INK)
    polygon([(866, 706), (918, 706), (910, 732), (874, 732)], INDIGO)
    ellipse(892, 706, 27, 8, C("#c97b2d"))
    steam(892, 698, 0.42, 90)
    rrect(668, 668, 696, 730, 8, INK)
    rrect(672, 672, 692, 726, 6, C("#4a2c20"))
    rect(672, 692, 692, 712, RED)
    rrect(676, 650, 688, 670, 4, RED_DK)
    polygon([(330, 688), (366, 688), (360, 736), (336, 736)], TEAL)
    for dx, tilt in ((-8, -14), (0, -4), (8, 8)):
        capsule((348 + dx, 692), (348 + dx + tilt, 636), 4, WOOD_LT)
    # folded towel by the chopstick jar
    rrect(272, 742, 330, 764, 8, INDIGO)
    rect(272, 750, 330, 756, PAPER, 200)


def foreground():
    # backs of two delighted customers at the counter
    # cat customer, bottom left, paw raised for another bowl
    capsule((246, 1006), (302, 930), 25, C("#4a3049"))    # raised paw
    circle(308, 920, 29, C("#4a3049"))
    for dx in (-16, 0, 16):
        circle(308 + dx, 895, 10, C("#4a3049"))
    ellipse(308, 924, 14, 11, SKIN_DK)
    polygon([(52, 962), (66, 878), (126, 934)], C("#4a3049"))
    polygon([(248, 962), (234, 878), (174, 934)], C("#4a3049"))
    polygon([(68, 944), (78, 900), (110, 932)], SKIN_DK)
    polygon([(232, 944), (222, 900), (190, 932)], SKIN_DK)
    ellipse(150, 1018, 126, 112, C("#4a3049"))
    pts = arc_pts(150, 1006, 120, 104, math.pi * 1.18, math.pi * 1.82, 30)
    stroke(pts, 4, AMBER, 110)                            # warm rim light
    # kid customer with a cap, bottom right
    ellipse(884, 1046, 128, 104, C("#37455e"))            # shoulders
    circle(884, 962, 86, C("#5a3d33"))                    # back of the head
    pts = arc_pts(884, 962, 86, 86, math.pi * 1.15, math.pi * 1.85, 30)
    stroke(pts, 5, AMBER, 150)
    ellipse(884, 918, 88, 44, RED_DK)                     # cap
    ellipse(884, 936, 94, 18, RED)                       # brim
    circle(884, 878, 12, PAPER)
    # sparkles and warm vignette
    for x, y, r in ((292, 560, 15), (716, 560, 13), (512, 196, 14),
                    (150, 640, 11), (918, 452, 12), (640, 250, 10)):
        sparkle(x, y, r)
    for cx, cy in ((0, 0), (1024, 0), (0, 1024), (1024, 1024)):
        for r, a in ((430, 26), (340, 34), (255, 42)):
            circle(cx, cy, r, BLACK, a)


def write_png(path):
    """Box-downsample the supersampled canvas and encode a PNG."""
    raw = bytearray()
    for y in range(SIZE):
        raw.append(0)                                     # filter: none
        top = (2 * y) * W * 3
        bot = (2 * y + 1) * W * 3
        row = bytearray(SIZE * 3)
        for x in range(SIZE):
            i = top + 6 * x
            j = bot + 6 * x
            o = 3 * x
            row[o] = (PIX[i] + PIX[i + 3] + PIX[j] + PIX[j + 3]) >> 2
            row[o + 1] = (PIX[i + 1] + PIX[i + 4] + PIX[j + 1] + PIX[j + 4]) >> 2
            row[o + 2] = (PIX[i + 2] + PIX[i + 5] + PIX[j + 2] + PIX[j + 5]) >> 2
        raw += row

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", SIZE, SIZE, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
           + chunk(b"IEND", b""))
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(png)
    return len(png)


def main():
    background()
    back_arms()
    octopus_head()
    counter_and_food()
    front_arms()
    foreground()
    path = os.environ.get("ENTRY_PNG", "/output/entry.png")
    size = write_png(path)
    print(f"wrote {path}: {SIZE}x{SIZE}, {size} bytes")


if __name__ == "__main__":
    main()
