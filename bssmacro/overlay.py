"""What the AI sees, drawn over the game. Click-through and hidden from screen capture."""
import threading
import time

from .ai import PLAYER, seen_at


class Live:
    """Latest detections, shared between the engine, the overlay and the interface."""

    def __init__(self, camera=None):
        self.lock, self.camera = threading.Lock(), camera  # camera() says where the player is right now, see ai.seen_at
        self.dets, self.target, self.size, self.at, self.n = [], None, (1, 1), 0.0, 0

    def show(self, dets, target, size):
        with self.lock:
            self.dets, self.n = [d.public() for d in dets], self.n + 1
            self.target, self.size, self.at = (target.id if target else None), size, time.time()

    def get(self, max_age=1.0):
        with self.lock:
            if time.time() - self.at > max_age:
                return [], None, self.size
            return list(self.dets), self.target, self.size


class Glide:
    """Keeps the boxes on what they mark between two looks. Everything lies still in the field, so where it is in the picture
    follows from the steps of the player. What a new look corrects is made up for in a moment instead of with a jump."""

    def __init__(self):
        self.n, self.last, self.slip = -1, {}, {}

    def place(self, dets, camera, size, n):
        """[(det, x, y, width, height)] for this very moment. n: the number of the look they are from."""
        new, self.n, out, last = n != self.n, n, [], {}
        for d in dets:
            x, y, k = d["x"], d["y"], 1.0
            if camera and d.get("at") and d.get("off"):
                ox, oy, scale, up = d["off"]
                p = seen_at(d["at"], camera, size, up)
                if p is None:
                    continue  # behind the camera
                x, y, k = p[0] + ox, p[1] + oy, max(0.3, min(3.0, p[2] / scale))
            i = d["id"]
            sx, sy = self.slip.get(i, (0.0, 0.0))
            if new and i in self.last:
                sx, sy = self.last[i][0] - x, self.last[i][1] - y
                if abs(sx) + abs(sy) > 90:  # the camera turned, or it is something else
                    sx = sy = 0.0
            sx, sy = sx * 0.6, sy * 0.6
            self.slip[i] = sx, sy
            last[i] = x + sx, y + sy
            out.append((d, x + sx, y + sy, d["w"] * k, d["h"] * k))
        self.last, self.slip = last, {i: self.slip[i] for i in last}
        return out


class Overlay(threading.Thread):
    def __init__(self, game, live, cfg, status):
        super().__init__(daemon=True, name="overlay")
        self.g, self.live, self.cfg, self.status = game, live, cfg, status
        self.on, self.error = True, ""
        self.glide, self.drawn = Glide(), None

    def run(self):
        try:
            from .canvas import Canvas
            c = Canvas()
        except Exception as e:
            self.error = f"Overlay unavailable: {e}"
            return
        shown = None  # the part of the screen it lies over, while it can be seen
        while True:
            pause = 150
            try:
                a = self.cfg()["ai"]
                st = self.status()
                r = self.g.rect() if self.on and a["overlay"] and st["running"] else None
                if not r or not self.g.focused():
                    if shown:
                        c.hide()
                        shown = None
                else:
                    if shown != r:
                        self.drawn = None
                        c.show(*r)
                        shown = r
                    self.draw(c, r, a, st)
                    pause = 33
                if self.cfg()["general"]["eco"]:
                    pause = 66
                self.error = ""
            except Exception as e:
                self.error = str(e)
            c.wait(pause)

    def draw(self, c, r, a, st):
        dets, target, (fw, fh) = self.live.get()
        camera = self.live.camera() if self.live.camera and dets else None
        text = f"  {st['task'] or 'Ready'}   {st['detail']}  "
        now = self.live.n, camera, target, len(dets), text, r[2:], a["overlay_labels"], a["overlay_ignored"], a["overlay_path"]
        if now == self.drawn and not any(abs(x) + abs(y) > 0.7 for x, y in self.glide.slip.values()):
            return  # nothing moved
        kx, ky, path, names = r[2] / max(1, fw), r[3] / max(1, fh), None, []
        c.clear()
        for d, x, y, w, h in self.glide.place(dets, camera, (fw, fh), self.live.n):
            if not d["wanted"] and not a["overlay_ignored"]:
                continue
            x, y, w, h = x * kx, y * ky, max(20, w * kx), max(20, h * ky)
            hot, lamp = d["id"] == target, d["label"] in ("sprinkler", "boss")
            col = "#ff5a4f" if d["label"] == "boss" else "#7ec8ff" if lamp else "#ff4fd8" if d["duped"] else "#ffc93c" if hot else "#7ce38b" if d["wanted"] else "#8a8a8a"
            box = (x - w / 2 - 3, y - h / 2 - 3, x + w / 2 + 3, y + h / 2 + 3)
            c.outline(*box, col, 3 if hot else 2, d["duped"])
            if a["overlay_labels"]:
                names.append((box[0], box[1] - 3, f" {d['name']} " if lamp else f" {d['name']} {d['conf']}% ", col))
            if hot and a["overlay_path"]:
                path = r[2] * PLAYER[0], r[3] * PLAYER[1], x, y + (h * 1.25 if d["duped"] else h * 0.45), col
        if path:
            c.dashes(*path)
        for x, y, name, col in names:  # after all boxes, so that none runs through a name
            w, h = c.measure(name, 10)
            c.fill(x, y - h, x + w, y, col)
            c.text(x, y - h, name, "#14110c", 10)
        c.apart()
        w, h = c.measure(text, 12)
        x, y = (r[2] - w) // 2, r[3] - 96 - h // 2
        c.fill(x - 5, y - 7, x + w + 5, y + h + 7, "#f5b731")
        c.fill(x - 4, y - 6, x + w + 4, y + h + 6, "#1c1914")
        c.text(x, y, text, "#f6efdf", 12)
        c.flip()
        self.drawn = now
