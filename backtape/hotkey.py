"""Globalny skrót klawiszowy czytany bezpośrednio z /dev/input (działa też w grach pełnoekranowych
na Waylandzie). Wymaga, żeby użytkownik był w grupie `input`."""
import os
import re
import select
import struct
import threading
import time

from .i18n import _

EV_KEY = 1
_EVENT = struct.Struct("llHHi")  # struct input_event (64-bit)

KEYS = {f"F{i}": c for i, c in zip(range(1, 11), range(59, 69))}
KEYS.update({"F11": 87, "F12": 88, "Insert": 110, "Home": 102, "End": 107, "PageUp": 104,
             "PageDown": 109, "Delete": 111, "Pause": 119, "ScrollLock": 70, "PrintScreen": 99})
MODS = {"alt": (56, 100), "ctrl": (29, 97), "shift": (42, 54), "super": (125, 126)}


def _keyboards():
    """Ścieżki urządzeń, które mają handler kbd i zgłaszają klawisze F1–F12."""
    try:
        text = open("/proc/bus/input/devices", encoding="utf-8", errors="replace").read()
    except OSError:
        return []
    found = []
    for block in text.split("\n\n"):
        handlers = re.search(r"^H: Handlers=(.*)$", block, re.M)
        keybits = re.search(r"^B: KEY=(.*)$", block, re.M)
        if not handlers or not keybits or "kbd" not in handlers.group(1):
            continue
        ev = re.search(r"\bevent(\d+)\b", handlers.group(1))
        if not ev:
            continue
        words = keybits.group(1).split()
        bits = 0
        for w in words:
            bits = (bits << 64) | int(w, 16)
        if bits >> KEYS["F8"] & 1 and bits >> 30 & 1:  # F8 i litera A – prawdziwa klawiatura
            found.append(f"/dev/input/event{ev.group(1)}")
    return found


class HotkeyListener(threading.Thread):
    def __init__(self, callback, mods=("alt",), key="F8"):
        super().__init__(daemon=True, name="hotkey")
        self.callback = callback
        self.set_combo(mods, key)
        self.fds = {}
        self.pressed = set()
        self.error = None
        self._stop = threading.Event()

    def set_combo(self, mods, key):
        self.mods = [MODS[m] for m in mods if m in MODS]
        self.key = KEYS.get(key, KEYS["F8"])

    def _rescan(self):
        paths = set(_keyboards())
        for path in list(self.fds):
            if path not in paths:
                os.close(self.fds.pop(path))
        denied = 0
        for path in paths - set(self.fds):
            try:
                self.fds[path] = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
            except PermissionError:
                denied += 1
            except OSError:
                pass
        if denied and not self.fds:
            self.error = _("Brak dostępu do /dev/input (dodaj użytkownika do grupy input)")
        else:
            self.error = None if self.fds else _("Nie znaleziono klawiatury")

    def run(self):
        last_scan = 0
        last_fire = 0
        while not self._stop.is_set():
            if time.monotonic() - last_scan > 5:
                self._rescan()
                last_scan = time.monotonic()
            if not self.fds:
                time.sleep(1)
                continue
            by_fd = {fd: p for p, fd in self.fds.items()}
            try:
                ready, _, _ = select.select(list(by_fd), [], [], 1.0)
            except (OSError, ValueError):
                last_scan = 0
                continue
            for fd in ready:
                try:
                    data = os.read(fd, _EVENT.size * 64)
                except BlockingIOError:
                    continue
                except OSError:  # odłączone urządzenie
                    path = by_fd[fd]
                    self.fds.pop(path, None)
                    try:
                        os.close(fd)
                    except OSError:
                        pass
                    continue
                for off in range(0, len(data) - _EVENT.size + 1, _EVENT.size):
                    _s, _us, typ, code, value = _EVENT.unpack_from(data, off)
                    if typ != EV_KEY:
                        continue
                    if value == 0:
                        self.pressed.discard(code)
                    elif value == 1:
                        self.pressed.add(code)
                        if code == self.key and all(self.pressed & set(m) for m in self.mods):
                            now = time.monotonic()
                            if now - last_fire > 1.5:
                                last_fire = now
                                try:
                                    self.callback()
                                except Exception as e:
                                    print(f"[backtape] Błąd obsługi skrótu: {e}")

    def stop(self):
        self._stop.set()
