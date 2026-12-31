"""Where the player is in a field, read from the edges of the field in the usual view.

Steps alone drift, and a sprinkler can be out of sight. The ground around the player is laid out as a map: field, or clearly
not field. Then the field, whose size is known, is slid over that map to where it fits best, near where the player should be.
"""
import math

import cv2
import numpy as np

W, CELL, REACH = 480, 0.5, 20  # width of the small picture, tiles to a cell of the map, tiles around the player


class Edges:
    def __init__(self):
        self.maps = {}

    def cells(self, size, tilt, far, aside, screen):
        """For every cell of the map around the player: which pixel shows it, and whether it can be seen."""
        key = size, round(tilt, 1), far, aside
        if key not in self.maps:
            r = np.arange(-REACH + CELL / 2, REACH, CELL)
            h = round(W * size[1] / size[0])
            u, v, ok = (np.zeros((len(r), len(r)), t) for t in (np.int32, np.int32, bool))
            for i, ahead in enumerate(r):
                for j, side in enumerate(r):
                    p = screen(side - aside, ahead, (W, h), tilt, far)
                    if p is None or p[2] < 5 * W / 640:  # so far off that a tile is hardly there
                        continue
                    x, y = p[0] / W, p[1] / h
                    u[i, j], v[i, j] = min(W - 1, max(0, int(p[0]))), min(h - 1, max(0, int(p[1])))
                    ok[i, j] = 0.01 < x < 0.99 and 0.13 < y < 0.98 and not (y > 0.86 and 0.38 < x < 0.67) and not (x > 0.92 and 0.38 < y < 0.58)
            if len(self.maps) > 40:
                self.maps.clear()
            self.maps[key] = u, v, ok, r
        return self.maps[key]

    @staticmethod
    def ground(frame, things=False):
        """A small picture of what is field (1), clearly something else (-1) or cannot be told (0).
        things: palms, coconuts and crates stand on this field, and its flowers turn white, so brown and white say nothing."""
        h = round(W * frame.shape[0] / frame.shape[1])
        f = cv2.resize(frame, (W, h), interpolation=cv2.INTER_AREA)
        hue, sat, val = cv2.split(cv2.cvtColor(f, cv2.COLOR_BGR2HSV))
        green = (hue > 40) & (hue < 84) & (sat > 80) & (val > 22)
        low = green[int(h * 0.35):]
        ref = float(np.percentile(val[int(h * 0.35):][low], 60)) if low.sum() > 300 else 110.0  # darker at night
        grass = (green & (val > 0.62 * ref)).astype(np.float32)
        near = cv2.boxFilter(grass, -1, (11, 11))
        wide = cv2.boxFilter(grass, -1, (21, 21))
        tree = green & (val <= 0.62 * ref) | (hue > 40) & (hue < 90) & (sat > 45) & (val < 0.62 * ref)  # leaves hang over the edge
        dark = cv2.boxFilter((val < 0.3 * ref).astype(np.float32), -1, (9, 9)) > 0.5  # deep shadow, which can lie on the field too
        glass = (hue > 84) & (hue < 126) & (sat > 60)  # bubbles, balloons and water say nothing
        pink = (hue > 126) & (hue < 168) & (sat > 50)  # neither does corruption
        wall = (hue > 95) & (hue < 118) & (sat < 130) & (val > 60) & (wide < 0.02)  # or a wall in the shade, or the sky
        v = val.astype(np.float32)
        mean = cv2.blur(v, (13, 13))
        flat = (cv2.blur(v * v, (13, 13)) - mean * mean < 9) & (near > 0.9)  # a gate or a wall that is painted green: no flowers on it
        near[flat] = 0.1
        wide[flat] = 1.0
        out = np.where(near > 0.16, 1.0, np.where((wide < 0.05) & ~tree & ~glass & ~pink & ~dark, -1.0, np.where(wall, -0.4, 0.0)))
        if things:
            no = ((hue < 24) & (sat > 45) | (hue > 170) & (sat > 120) | (sat < 45) & (val > 150)).astype(np.uint8)
            out[(out < 0) & (cv2.dilate(no, np.ones((5, 5), np.uint8)) > 0)] = 0
        return out.astype(np.float32), ref

    BLOCKED = 0.12  # with less field than this in view, the camera is behind a wall

    def look(self, frame, yaw, tilt, far, aside, screen, things=False):
        """What one picture says about the ground around the player: (tiles right, tiles up, how much it counts), in the field's directions."""
        u, v, ok, r = self.cells((frame.shape[1], frame.shape[0]), tilt, far, aside, screen)
        g = np.where(ok, self.ground(frame, things)[0][v, u], 0.0)
        side, ahead = np.meshgrid(r, r)
        a = math.radians(-45 * yaw)
        use = ok & (g != 0)
        if (g == 1).sum() < self.BLOCKED * ok.sum():
            use[:] = False  # it says nothing about where the player is
        x, y = side * math.cos(a) - ahead * math.sin(a), side * math.sin(a) + ahead * math.cos(a)
        return x[use], y[use], (g * np.clip(1.5 - np.hypot(side, ahead) / 20, 0.4, 1.0))[use]

    @staticmethod
    def solve(looks, here, half, window=5.0, mid=(0.0, 0.0), rough=False):
        """looks: from the same spot. here: where the player should be, in tiles from the middle. half: half the depth and width of the field.
        rough: be content with the middle of several places that fit nearly as well.
        Returns what to add to the position, (dx or None, dy or None). None: the field could slide that way."""
        x, y, g = (np.concatenate([q[i] for q in looks]) for i in range(3))
        if len(g) < 150:
            return None, None
        n = int(window * 2 + 2)
        steps = np.arange(-n, n + 1) * CELL
        X, Y = here[0] - mid[0] + x, here[1] - mid[1] + y  # mid: where the middle of what can be seen lies
        # all shifts at once: a map in field coordinates, then sums over the rectangle
        lim = int((max(half) + window + 4) / CELL)
        i, j = np.floor(Y / CELL).astype(int) + lim, np.floor(X / CELL).astype(int) + lim
        near = (i >= 0) & (i < 2 * lim) & (j >= 0) & (j < 2 * lim)
        m = np.zeros((2 * lim, 2 * lim), np.float32)
        np.add.at(m, (i[near], j[near]), g[near])
        s = np.pad(m.cumsum(0).cumsum(1), ((1, 0), (1, 0)))
        hy, hx = round(half[0] / CELL), round(half[1] / CELL)

        def box(cy, cx):
            y0, y1, x0, x1 = (np.clip(q, 0, 2 * lim) for q in (lim + cy - hy, lim + cy + hy, lim + cx - hx, lim + cx + hx))
            return s[y1, x1] - s[y0, x1] - s[y1, x0] + s[y0, x0]
        k = np.arange(-n, n + 1)
        fit = box(k[:, None], k[None, :])  # the field's middle lies k cells away from where it should
        best = float(fit.max())
        if best < 60:
            return None, None
        out = []
        for line in (fit.max(0), fit.max(1)):
            top = np.flatnonzero(line > best - (0.004 * best if rough else max(6.0, 0.012 * best)))
            at = int(line.argmax())
            sure = top[-1] - top[0] <= (9 if rough else 4) and 0 < at < len(line) - 1
            out.append(-float(steps[top].mean()) if sure else None)
        return tuple(out)
