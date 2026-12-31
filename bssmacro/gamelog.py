"""What Roblox writes down about joining and leaving servers.

The game can move everyone to another server without closing its window or showing a message. Then the hive is gone, and
only the log of Roblox tells right away."""
import os
import re
import time
from pathlib import Path

from . import data as D

LINE = re.compile(rb"! Joining game '[^']*' place (\d+)|(has been disconnected with reason|returnToLuaApp: \(stage:UGCGame\))")
  # "Client:Disconnect" also comes seconds after joining another server, from the old one


class GameLog:
    def __init__(self, folder=None):
        self.dir = Path(folder or os.path.join(os.environ.get("LOCALAPPDATA", ""), "Roblox", "logs"))
        self.at = None  # {file: how far it was read}
        self.joins = 0  # servers of the game joined since Mirror was opened
        self.left = None  # when the player left a server without joining another one

    def poll(self):
        """Read what is new. Without a log nothing is ever reported, and the other checks have to do."""
        try:
            files = sorted((p for p in self.dir.iterdir() if "_Player_" in p.name and p.suffix == ".log" and "Crash" not in p.name), key=lambda p: p.name)[-4:]
        except OSError:
            return self
        first, self.at = self.at is None, self.at or {}
        for p in files:
            try:
                with open(p, "rb") as f:
                    size = f.seek(0, 2)
                    at = self.at.get(p.name, size if first else 0)  # what happened before Mirror was opened does not matter
                    if size <= at:
                        self.at[p.name] = at
                        continue
                    f.seek(at)
                    new = f.read(8 << 20)
            except OSError:
                continue
            new = new[:new.rfind(b"\n") + 1]  # half a line waits for its other half
            self.at[p.name] = at + len(new)
            for m in LINE.finditer(new):
                if m[2]:
                    self.left = self.left or time.time()
                elif int(m[1]) == D.PLACE_ID:
                    self.joins, self.left = self.joins + 1, None
        return self
