"""Game giả cho bộ đọc ô SL: phiên Frida, agent và ô Số lượng trong một đối tượng. Không gắn vào tiến trình nào."""
from unittest.mock import Mock

SPOT = {"id": "A", "rect": [467, 296, 42, 18], "scale": 0.75}


def take(**changes):
    data = dict(calls=500, editHits=500, popupHits=10, spotHits=10, fresh=10, errors=0, blocked=None,
                mismatch=None, spot=SPOT, armed=False, samples=[], active=True)
    return data | changes


class FakeGame:
    """text: chữ đang hiện trong ô. script: dict ghi đè hoặc hàm(game) cho từng lần take, theo thứ tự."""

    def __init__(self, pid, path, text="1", spot=SPOT):
        self.pid, self.path, self.text, self.spot = pid, path, text, spot
        self.armed = None
        self.seq = self.takes = self.scripts = 0
        self.live = set()     # Script đang nằm trong game.
        self.overrides = {}   # Số thứ tự take -> dict hoặc ngoại lệ.
        self.sticky = {}      # Áp cho mọi take kể từ khi đặt.
        self.started = None
        self.stop = Mock()

    def create_script(self, _source):
        self.scripts += 1
        name = self.scripts
        return Mock(exports_sync=self, load=lambda: self.live.add(name), unload=lambda: self.live.discard(name))

    def info(self):
        return {"pid": self.pid, "path": str(self.path)}

    def start(self, digest, allowed):
        self.started, self.armed = (digest, allowed), None

    def reset(self):
        self.sticky.pop("blocked", None)
        return self.armed is None

    def arm(self, spot):
        self.armed = spot
        return True

    def take(self):
        self.takes += 1
        change = self.overrides.get(self.takes, {})
        if isinstance(change, BaseException):
            raise change
        rows = []
        if self.armed is not None:
            self.seq += 1
            rows = [dict(id=self.armed, seq=self.seq, text=self.text, focus=True)]
        return take(spot=self.spot, armed=self.armed is not None, samples=rows) | self.sticky | change
