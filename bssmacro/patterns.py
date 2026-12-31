"""Gather patterns.

A pattern is a list of strokes (dx, dy) in tiles: +x is right, +y is forward, as seen by
the camera. Every pattern ends where it began, so it can repeat without drifting.
The shapes below are drawn at their own scale from L (long strokes), W (spacing) and n (passes);
build() then stretches the whole path to the size asked for in studs.
"""
import math


def _close(s):
    x, y = sum(a for a, _ in s), sum(b for _, b in s)
    return s if abs(x) + abs(y) < 1e-6 else s + [(-x, -y)]


def snake(L, W, n):
    s, side = [(-L / 2, 0), (0, -n * W)], 1
    for i in range(2 * n):
        s += [(side * L, 0), (0, W)]
        side = -side
    return _close(s)


def lines(L, W, n):
    s, up = [(-n * W, -L / 2)], 1
    for i in range(2 * n):
        s += [(0, up * L), (W, 0)]
        up = -up
    return _close(s)


def corner_snake(L, W, n):
    """Works out from a corner with a diagonal cut through the middle."""
    a, b = L * 0.75, 2 * W
    s = [(-a / 2, 0)]
    for i in range(n):
        s += [(0, b), (a, 0), (0, b), (-a, 0)]
    s += [(a, -2 * b * n), (-a, 0)]
    for i in range(n):
        s += [(0, b), (a, 0), (0, b), (-a, 0)]
    s += [(a / 2, -b * n), (0, -b * n)]
    return _close(s)


def x_snake(L, W, n):
    a = L * 0.75
    s = []
    for i in range(n):
        s += [(-a / 2, -a / 2), (a, a), (-a, 0), (0, -W), (a, 0), (0, -W), (-a, 0), (a, -(a - 2 * W)), (-a / 2, a / 2)]
    return _close(s)


def squares(L, W, n):
    s = []
    for i in range(n):
        a = L * 0.45 + i * W
        s += [(0, a), (-a, 0), (0, -a), (a, 0)]
    return s


def diamonds(L, W, n):
    s = []
    for i in range(n):
        a = L * 0.32 + i * W
        s += [(-a, a), (a, a), (a, -a), (-a, -a)]
    return s


def spiral(L, W, n):
    s, step, d = [], max(W, 0.5), 0
    dirs = [(1, 0), (0, 1), (-1, 0), (0, -1)]
    for i in range(4 * (n + 1)):
        k = step * (i // 2 + 1)
        s.append((dirs[d][0] * k, dirs[d][1] * k))
        d = (d + 1) % 4
    back = [(-x, -y) for x, y in reversed(s)]
    return s + back


def fork(L, W, n):
    s = [(-(n * W + W / 2), -L * 0.2)]
    for i in range(n):
        s += [(0, L * 0.7), (W, 0), (0, -L * 0.7), (W, 0)]
    s += [(0, L * 0.7), (W / 2, 0), (0, -L * 0.7)]
    return _close(s)


def super_cat(L, W, n):
    s, g = [], W * 1.25
    for side in (-1, 1):
        for i in range(n):
            s += [(side * g, 0), (0, L * 0.64), (side * g, 0), (0, -L * 0.61)] * 2
    return _close(s)


def slimline(L, W, n):
    return [(-L * 0.36, 0), (L * 0.72, 0), (-L * 0.36, 0)] * n


def figure_eight(L, W, n):
    s, r = [], L * 0.28
    for i in range(n):
        for side in (1, -1):
            pts = [(side * r * (1 - math.cos(t * math.pi / 4)), r * math.sin(t * math.pi / 4)) for t in range(9)]
            s += [(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:])]
    return _close(s)


def stationary(L, W, n):
    return []


PATTERNS = {
    "Corner Snake": (corner_snake, "Covers a corner, then cuts through the middle. Best all-rounder."),
    "Snake": (snake, "Side to side while stepping forward and back."),
    "Lines": (lines, "Forward and back while stepping sideways."),
    "X Snake": (x_snake, "Diagonal sweeps joined by short rows."),
    "Squares": (squares, "Boxes that grow with each pass."),
    "Diamonds": (diamonds, "Diagonal boxes that grow with each pass."),
    "Spiral": (spiral, "Winds out from the centre and back in."),
    "Figure Eight": (figure_eight, "Smooth loops that keep crossing the centre."),
    "Fork": (fork, "Tight parallel lanes."),
    "Super Cat": (super_cat, "Long lanes to the left, then to the right."),
    "Slimline": (slimline, "One short side to side line. Good for tiny fields."),
    "Stationary": (stationary, "Stands still. Good for tall fields and guiding stars."),
}


STUDS = 4  # one tile, which is one flower, is 4 studs


def extent(strokes):
    """(sideways, forward) size of a path in tiles."""
    x = y = 0.0
    xs, ys = [0.0], [0.0]
    for dx, dy in strokes:
        x, y = x + dx, y + dy
        xs.append(x)
        ys.append(y)
    return max(xs) - min(xs), max(ys) - min(ys)


def shape(name, length=100, width=100, reps=1):
    """A pattern at its own scale, stretched by percentages. Only old settings are still in percent."""
    return PATTERNS.get(name, PATTERNS["Snake"])[0](11 * length / 100, 1.0 * width / 100, max(1, int(reps)))


def build(name, length=40, width=40, reps=1, invert_lr=False, invert_fb=False):
    """A path that is length studs from front to back and width studs from side to side."""
    s = shape(name, reps=reps)
    ex, ey = extent(s)
    fx = (width / STUDS / ex if ex > 1e-6 else 1) * (-1 if invert_lr else 1)
    fy = (length / STUDS / ey if ey > 1e-6 else 1) * (-1 if invert_fb else 1)
    return [(fx * x, fy * y) for x, y in s if abs(x) + abs(y) > 1e-6]


def to_keys(strokes):
    """Strokes -> [(tiles, [keys])]. Slanted strokes become a diagonal plus a straight part."""
    out, cx, cy = [], 0.0, 0.0
    for dx, dy in strokes:
        dx, dy = dx + cx, dy + cy  # what was too small to walk is made up for in the next stroke
        cx, cy = dx, dy
        h, v = "right" if dx > 0 else "left", "forward" if dy > 0 else "back"
        ax, ay = abs(dx), abs(dy)
        d = min(ax, ay)
        if d > 0.05:
            out.append((d * math.sqrt(2), [v, h]))
            cx, cy = cx - math.copysign(d, dx), cy - math.copysign(d, dy)
        rest, key = (ax - d, h) if ax > ay else (ay - d, v)
        if rest > 0.05:
            out.append((rest, [key]))
            if ax > ay:
                cx -= math.copysign(rest, dx)
            else:
                cy -= math.copysign(rest, dy)
    return out
