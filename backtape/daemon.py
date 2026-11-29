"""Usługa w tle: trzyma bufor powtórki w gpu-screen-recorder i zapisuje klip po skrócie klawiszowym."""
import json
import os
import shutil
import signal
import socket
import socketserver
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from . import config as C
from . import media
from .hotkey import HotkeyListener
from .i18n import _, set_language

SAVE_SOUND = "/usr/share/sounds/freedesktop/stereo/camera-shutter.oga"
DONE_SOUND = "/usr/share/sounds/freedesktop/stereo/complete.oga"
ERROR_SOUND = "/usr/share/sounds/freedesktop/stereo/dialog-error.oga"
SILENT_APP = "app:backtape-none"
# Wszystkie aplikacje, niezależnie od urządzenia wyjściowego (default_output jest ustalane raz przy
# starcie gpu-screen-recorder i po przełączeniu wyjścia, np. HDMI -> analogowe, nagrywa ciszę).
ALL_APPS = "app-inverse:backtape-none"


def default_devices():
    """(domyślne wyjście, domyślne wejście) z PipeWire – do wykrywania przełączenia urządzeń."""
    out = []
    for what in ("get-default-sink", "get-default-source"):
        try:
            out.append(subprocess.run(["pactl", what], capture_output=True, text=True, timeout=3).stdout.strip())
        except Exception:
            out.append("")
    return tuple(out)


def log(*a):
    print("[backtape]", *a, flush=True)


def play(sound):
    if shutil.which("paplay") and os.path.exists(sound):
        subprocess.Popen(["paplay", sound], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def notify(title, body="", icon="camera-video", urgency="normal"):
    if shutil.which("notify-send"):
        subprocess.Popen(["notify-send", "-a", C.APP_NAME, "-u", urgency, "-i", str(icon),
                          "-h", "string:desktop-entry:backtape", title, body],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def capture_sizes():
    """{nazwa_źródła: (w, h)} z gpu-screen-recorder --list-capture-options."""
    sizes = {}
    try:
        out = subprocess.run(["gpu-screen-recorder", "--list-capture-options"],
                             capture_output=True, text=True, timeout=10).stdout
    except Exception:
        return sizes
    for line in out.splitlines():
        parts = line.split("|")
        if len(parts) == 2 and "x" in parts[1] and not parts[0].startswith("/dev/"):
            try:
                w, h = parts[1].split("x")
                sizes[parts[0]] = (int(w), int(h))
            except ValueError:
                pass
    return sizes


def resolve_tracks(cfg, game_apps):
    """Zamienia ścieżki z konfiguracji na argumenty -a dla gpu-screen-recorder.
    Zwraca listę dict {name, mix, arg}."""
    tracks = []
    if cfg["mix_track"]:
        tracks.append({"name": _("Miks (wszystko)"), "mix": True, "arg": f"{ALL_APPS}|default_input"})

    def apps_of(t):
        apps = set()
        for s in t["sources"]:
            if s.startswith("app:"):
                apps.add(s[4:])
            elif s == C.SRC_GAME:
                apps.update(game_apps)
        return apps

    all_apps = set()
    for t in cfg["tracks"]:
        all_apps |= apps_of(t)
    for t in cfg["tracks"]:
        parts = []
        for s in t["sources"]:
            if s == C.SRC_GAME:
                parts += [f"app:{a}" for a in game_apps]
            elif s == C.SRC_REST:
                exclude = sorted(all_apps - apps_of(t))
                parts += [f"app-inverse:{a}" for a in exclude] if exclude else [ALL_APPS]
            else:
                parts.append(s)
        parts = list(dict.fromkeys(parts)) or [SILENT_APP]
        tracks.append({"name": t["name"], "mix": False, "arg": "|".join(parts)})
    return tracks


class Recorder:
    def __init__(self):
        self.proc = None
        self.cfg = None
        self.tracks = []
        self.game_apps = []
        self.started_at = None
        self.error = None
        self.log_path = C.STATE_DIR / "gpu-screen-recorder.log"

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    def build_cmd(self, cfg, game_apps):
        out_dir = Path(cfg["output_dir"]).expanduser()
        out_dir.mkdir(parents=True, exist_ok=True)
        sizes = capture_sizes()
        capture = cfg["capture"]
        if capture == "screen" and sizes:
            native = next(iter(sizes.values()))
        else:
            native = sizes.get(capture, (1920, 1080))
        cmd = ["gpu-screen-recorder", "-w", capture, "-c", "mp4", "-f", str(cfg["fps"]),
               "-k", cfg["codec"], "-r", str(int(cfg["replay_seconds"])),
               "-replay-storage", cfg["replay_storage"], "-o", str(out_dir),
               "-ac", "aac", "-ab", str(C.AUDIO_KBPS), "-keyint", "1",
               # -tune quality psuje synchronizację A/V (zmierzone: dźwięk -119 ms, rozrzut ±300 ms);
               # performance daje stałe ~+57 ms, które korygujemy przy zapisie klipu.
               "-tune", "performance",
               "-cursor", "yes" if cfg["cursor"] else "no",
               "-ipc", str(C.GSR_SOCKET), "-v", "no"]
        if capture == "portal":
            cmd += ["-restore-portal-session", "yes"]
        if cfg["max_height"]:
            w, h = C.output_size(native[0], native[1], cfg["max_height"])
            if (w, h) != tuple(native):
                cmd += ["-s", f"{w}x{h}"]
        if cfg["quality_mode"] == "cbr":
            cmd += ["-bm", "cbr", "-q", str(C.bitrate_kbps(cfg, *native))]
        else:
            cmd += ["-bm", "qp", "-q", C.qp_quality(cfg)]
        tracks = resolve_tracks(cfg, game_apps)
        for t in tracks:
            cmd += ["-a", t["arg"]]
        return cmd, tracks

    def start(self, cfg, game_apps):
        self.stop()
        cmd, tracks = self.build_cmd(cfg, game_apps)
        C.STATE_DIR.mkdir(parents=True, exist_ok=True)
        logf = open(self.log_path, "w")
        logf.write("$ " + " ".join(f"'{a}'" if " " in a else a for a in cmd) + "\n")
        logf.flush()
        log("Start:", " ".join(cmd))
        self.proc = subprocess.Popen(cmd, stdout=logf, stderr=subprocess.STDOUT, start_new_session=True)
        self.cfg, self.tracks, self.game_apps = cfg, tracks, list(game_apps)
        self.started_at = time.time()
        self.error = None

    def stop(self):
        if self.running():
            self.proc.send_signal(signal.SIGINT)
            try:
                self.proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        self.proc = None
        self.started_at = None

    def last_log_error(self):
        try:
            lines = self.log_path.read_text(errors="replace").splitlines()
        except OSError:
            return None
        errs = [line for line in lines if "error" in line.lower()]
        return (errs[-1] if errs else (lines[-1] if lines else None))

    def save_replay(self, timeout=60):
        """Wysyła save-replay przez IPC; zwraca ścieżkę zapisanego pliku."""
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout)
        s.connect(str(C.GSR_SOCKET))
        s.sendall(b'{"id":1,"name":"save-replay"}\n')
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(4096)
            if not chunk:
                break
            buf += chunk
        s.close()
        reply = json.loads(buf.decode() or "{}")
        if reply.get("result") != "ok":
            raise RuntimeError(reply.get("data") or _("gpu-screen-recorder odrzucił zapis"))
        return Path(reply["data"])


class Daemon:
    def __init__(self):
        self.cfg = C.load()
        set_language(self.cfg["language"])
        self.rec = Recorder()
        self.save_lock = threading.Lock()
        self.saving = False
        self.last_clip = None
        self.last_error = None
        self.game = None
        self.paused = False
        self.reload_requested = threading.Event()
        self.quit = threading.Event()
        self.restarts = 0
        self.hotkey = HotkeyListener(self.trigger_save, self.cfg["hotkey_mods"], self.cfg["hotkey_key"])

    # ---------- zapis klipu ----------
    def trigger_save(self):
        threading.Thread(target=self.save_clip, daemon=True).start()

    def save_clip(self):
        if not self.save_lock.acquire(blocking=False):
            return {"ok": False, "error": _("Zapis już trwa")}
        self.saving = True
        try:
            if not self.rec.running():
                raise RuntimeError(_("Bufor nie jest aktywny"))
            if self.cfg["sound_on_save"]:
                play(SAVE_SOUND)
            raw = self.rec.save_replay()
            game = self.game["name"] if self.game else "Pulpit"
            stamp = datetime.now().strftime("%Y-%m-%d %H-%M-%S")
            final = raw.with_name(f"{media.safe_filename(game)} {stamp}{raw.suffix}")
            n = 2
            while final.exists():
                final = raw.with_name(f"{media.safe_filename(game)} {stamp} ({n}){raw.suffix}")
                n += 1
            raw.rename(final)
            try:
                if not media.shift_audio(final, int(self.cfg.get("audio_offset_ms", 0))):
                    log("Korekta synchronizacji audio nie powiodła się – zostawiam klip bez zmian")
            except Exception as e:
                log("Błąd korekty synchronizacji:", e)
            media.write_meta(final, {
                "game": game,
                "created": datetime.now().isoformat(timespec="seconds"),
                "tracks": [{"name": t["name"], "mix": t["mix"], "sources": t["arg"]} for t in self.rec.tracks],
                "hotkey_saved": True,
            })
            thumb = None
            try:
                thumb = media.thumbnail(final)
            except Exception:
                pass
            try:
                dur = C.fmt_duration(media.probe(final)["duration"])
            except Exception:
                dur = "?"
            self.last_clip = str(final)
            self.last_error = None
            log("Zapisano klip:", final)
            if self.cfg["notify_on_save"]:
                notify(_("Klip zapisany"), f"{game}, {dur}", icon=thumb or "camera-video")
            return {"ok": True, "path": str(final)}
        except Exception as e:
            self.last_error = _("Nie udało się zapisać klipu: {err}").format(err=e)
            log(self.last_error)
            if self.cfg["sound_on_save"]:
                play(ERROR_SOUND)
            notify(_("Błąd zapisu klipu"), str(e), icon="dialog-error", urgency="critical")
            return {"ok": False, "error": str(e)}
        finally:
            self.saving = False
            self.save_lock.release()

    # ---------- status / sterowanie ----------
    def status(self):
        return {
            "running": self.rec.running(),
            "paused": self.paused,
            "saving": self.saving,
            "started_at": self.rec.started_at,
            "buffer_seconds": self.cfg["replay_seconds"],
            "hotkey": C.hotkey_label(self.cfg),
            "hotkey_error": self.hotkey.error,
            "game": self.game["name"] if self.game else None,
            "game_apps": self.rec.game_apps,
            "tracks": [t["name"] for t in self.rec.tracks],
            "last_clip": self.last_clip,
            "error": self.last_error or self.rec.error,
            "pid": os.getpid(),
        }

    def handle(self, req):
        cmd = req.get("cmd")
        if cmd == "status":
            return self.status()
        if cmd == "save":
            return self.save_clip()
        if cmd == "reload":
            self.reload_requested.set()
            return {"ok": True}
        if cmd == "pause":
            self.paused = bool(req.get("value", True))
            self.reload_requested.set()
            return {"ok": True}
        if cmd == "quit":
            self.quit.set()
            return {"ok": True}
        return {"ok": False, "error": f"Nieznane polecenie: {cmd}"}

    def serve_control(self):
        daemon = self

        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                for line in self.rfile:
                    try:
                        resp = daemon.handle(json.loads(line))
                    except Exception as e:
                        resp = {"ok": False, "error": str(e)}
                    self.wfile.write((json.dumps(resp) + "\n").encode())
                    self.wfile.flush()

        class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
            daemon_threads = True

        try:
            C.CONTROL_SOCKET.unlink()
        except FileNotFoundError:
            pass
        self.server = Server(str(C.CONTROL_SOCKET), Handler)
        os.chmod(C.CONTROL_SOCKET, 0o600)
        threading.Thread(target=self.server.serve_forever, daemon=True, name="control").start()

    # ---------- pętla główna ----------
    def wanted_game_apps(self):
        if not self.cfg["auto_game_track"]:
            return []
        return media.game_audio_apps(self.game)

    def restart_recorder(self, reason):
        log("Restart nagrywania:", reason)
        try:
            self.rec.start(self.cfg, self.wanted_game_apps())
        except Exception as e:
            self.rec.error = _("Nie udało się uruchomić gpu-screen-recorder: {err}").format(err=e)
            log(self.rec.error)

    def run(self):
        self.serve_control()
        self.hotkey.start()
        signal.signal(signal.SIGTERM, lambda *_: self.quit.set())
        signal.signal(signal.SIGINT, lambda *_: self.quit.set())
        signal.signal(signal.SIGHUP, lambda *_: self.reload_requested.set())
        signal.signal(signal.SIGUSR1, lambda *_: self.trigger_save())
        self.game = media.detect_game()
        self.restart_recorder("start usługi")
        devices = default_devices()
        last_game_check = 0
        backoff_until = 0
        while not self.quit.is_set():
            self.quit.wait(1)
            if self.reload_requested.is_set():
                self.reload_requested.clear()
                self.cfg = C.load()
                set_language(self.cfg["language"])
                self.hotkey.set_combo(self.cfg["hotkey_mods"], self.cfg["hotkey_key"])
                if self.paused:
                    self.rec.stop()
                    log("Nagrywanie wstrzymane")
                else:
                    self.restart_recorder("zmiana ustawień")
                self.restarts = 0
                continue
            if self.paused:
                continue
            now = time.monotonic()
            if now - last_game_check > 3 and not self.saving:
                last_game_check = now
                try:
                    self.game = media.detect_game()
                    wanted = self.wanted_game_apps()
                    # Nowa aplikacja audio gry -> restart, żeby dźwięk gry miał osobną ścieżkę.
                    if self.rec.running() and set(wanted) - set(self.rec.game_apps):
                        self.restart_recorder(f"wykryto dźwięk gry: {', '.join(wanted)}")
                except Exception as e:
                    log("Błąd wykrywania gry:", e)
                # Zmiana domyślnego mikrofonu/wyjścia -> restart, inaczej nagrywałby stare urządzenie.
                now_devices = default_devices()
                if now_devices != devices and all(now_devices):
                    devices = now_devices
                    if self.rec.running():
                        self.restart_recorder(f"zmiana urządzenia audio: {' / '.join(now_devices)}")
            if not self.rec.running() and not self.saving and now > backoff_until:
                if self.rec.proc is not None:
                    err = self.rec.last_log_error()
                    self.rec.error = _("gpu-screen-recorder zakończył się: {err}").format(err=err)
                    log(self.rec.error)
                    self.restarts += 1
                    backoff_until = now + min(60, 3 * self.restarts)
                    self.rec.proc = None
                    continue
                self.restart_recorder("ponowne uruchomienie po błędzie")
            elif self.rec.running() and self.rec.started_at and time.time() - self.rec.started_at > 30:
                self.restarts = 0
        log("Zamykanie…")
        self.hotkey.stop()
        self.rec.stop()
        try:
            C.CONTROL_SOCKET.unlink()
        except FileNotFoundError:
            pass


def main():
    if not shutil.which("gpu-screen-recorder"):
        log("Brak gpu-screen-recorder – zainstaluj: sudo pacman -S gpu-screen-recorder")
        sys.exit(1)
    # tylko jedna instancja
    try:
        s = socket.socket(socket.AF_UNIX)
        s.connect(str(C.CONTROL_SOCKET))
        s.close()
        log("Usługa już działa")
        sys.exit(0)
    except OSError:
        pass
    Daemon().run()


if __name__ == "__main__":
    main()
