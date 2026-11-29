"""Konfiguracja Backtape (JSON w ~/.config/backtape/config.json)."""
import copy
import json
import os
import tempfile
from pathlib import Path

APP_NAME = "Backtape"
CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "backtape"
CONFIG_FILE = CONFIG_DIR / "config.json"
CACHE_DIR = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "backtape"
STATE_DIR = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "backtape"

# Jednorazowa migracja z dawnej nazwy aplikacji (Klipiarka): ustawienia, miniatury i logi przechodzą do backtape.
for _new in (CONFIG_DIR, CACHE_DIR, STATE_DIR):
    _old = _new.with_name("klipiarka")
    if _old.is_dir() and not _new.exists():
        _old.rename(_new)
RUNTIME_DIR = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
if not RUNTIME_DIR.is_dir():
    # bez systemd-logind/elogind (np. część Gentoo z OpenRC) nie ma /run/user/<uid> – prywatny katalog w /tmp
    RUNTIME_DIR = Path(tempfile.gettempdir()) / f"backtape-{os.getuid()}"
    RUNTIME_DIR.mkdir(mode=0o700, exist_ok=True)
    _st = RUNTIME_DIR.lstat()
    if _st.st_uid != os.getuid() or _st.st_mode & 0o077 or RUNTIME_DIR.is_symlink():
        raise SystemExit(f"{RUNTIME_DIR} is not a private directory owned by you – refusing to use it")
CONTROL_SOCKET = RUNTIME_DIR / "backtape.sock"
GSR_SOCKET = RUNTIME_DIR / "backtape-gsr.sock"


def _videos_dir():
    try:
        import subprocess
        out = subprocess.run(["xdg-user-dir", "VIDEOS"], capture_output=True, text=True, timeout=2).stdout.strip()
        if out and out != str(Path.home()):
            return Path(out)
    except Exception:
        pass
    return Path.home() / "Videos"


# Specjalne źródła audio rozwijane przez usługę:
#   @gra    – aplikacje wykrytej gry (Steam/Proton/Wine), dobierane automatycznie
#   @reszta – wszystkie aplikacje, które nie trafiły do innych ścieżek
SRC_GAME = "@gra"
SRC_REST = "@reszta"

DEFAULTS = {
    "language": "en",
    "output_dir": str(_videos_dir() / "Backtape"),
    "capture": "screen",
    "max_height": 1080,           # 0 = natywna; 1080 na monitorze 3440x1440 daje 2580x1080
    "fps": 60,
    "codec": "h264",
    "quality": "high",            # low / medium / high / very_high / ultra
    "quality_mode": "cbr",        # cbr (przewidywalny RAM) / qp (stała jakość)
    "replay_seconds": 180,
    "replay_storage": "ram",
    "cursor": True,
    "hotkey_mods": ["alt"],
    "hotkey_key": "F8",
    "sound_on_save": True,
    "notify_on_save": True,
    "mix_track": True,
    "auto_game_track": True,
    # korekta synchronizacji: ujemna = dźwięk wcześniej (zmierzone opóźnienie przechwytywania ~+65 ms)
    "audio_offset_ms": -65,
    "tracks": [
        {"name": "Gra", "sources": [SRC_GAME]},
        {"name": "Discord", "sources": ["app:WEBRTC VoiceEngine", "app:Discord", "app:vesktop"]},
        {"name": "Przeglądarka", "sources": ["app:Firefox", "app:Chromium"]},
        {"name": "Pozostałe", "sources": [SRC_REST]},
        {"name": "Mikrofon", "sources": ["default_input"]},
    ],
}

QUALITY_LABELS = {
    "low": "Niska",
    "medium": "Średnia",
    "high": "Wysoka",
    "very_high": "Bardzo wysoka",
    "ultra": "Ultra",
}
# Mb/s dla 1920x1080@60 (H.264 NVENC), skalowane do wybranej rozdzielczości i FPS.
# Zmierzone na klipie z gry (2580x1080@60): 6 Mb/s -> VMAF 95, 8 -> 97, 10 -> 98, 12 -> 98.7.
_QUALITY_MBPS_1080P60 = {"low": 4, "medium": 6, "high": 8, "very_high": 12, "ultra": 18}
AUDIO_KBPS = 128
_QUALITY_QP = {"low": "medium", "medium": "medium", "high": "high", "very_high": "very_high", "ultra": "ultra"}


def load():
    cfg = copy.deepcopy(DEFAULTS)
    try:
        with open(CONFIG_FILE, encoding="utf-8") as f:
            user = json.load(f)
        cfg.update({k: v for k, v in user.items() if k in DEFAULTS})
    except FileNotFoundError:
        pass
    except Exception as e:  # uszkodzony plik – zostajemy przy domyślnych
        print(f"[backtape] Błąd wczytywania konfiguracji: {e}")
    return cfg


def save(cfg):
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_FILE.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
    tmp.replace(CONFIG_FILE)


def hotkey_label(cfg):
    names = {"alt": "Alt", "ctrl": "Ctrl", "shift": "Shift", "super": "Super"}
    parts = [names.get(m, m) for m in cfg["hotkey_mods"]]
    return "+".join(parts + [cfg["hotkey_key"]])


def output_size(native_w, native_h, max_height):
    if not max_height or not native_h or max_height >= native_h:
        return native_w, native_h
    return round(native_w * max_height / native_h / 2) * 2, max_height


def video_kbps(w, h, fps, quality):
    base = _QUALITY_MBPS_1080P60.get(quality, 8)
    scale = ((w * h * fps) / (1920 * 1080 * 60)) ** 0.75
    return int(max(1.5, base * scale) * 1000)


def bitrate_kbps(cfg, native_w=1920, native_h=1080):
    w, h = output_size(native_w, native_h, cfg["max_height"])
    return video_kbps(w, h, cfg["fps"], cfg["quality"])


def qp_quality(cfg):
    return _QUALITY_QP.get(cfg["quality"], "high")


def audio_tracks_count(cfg):
    return len(cfg["tracks"]) + (1 if cfg["mix_track"] else 0)


def mb_per_minute(cfg, native_w=1920, native_h=1080):
    """Rozmiar minuty klipu w MB (dla CBR dokładny, dla stałej jakości orientacyjny)."""
    kbps = bitrate_kbps(cfg, native_w, native_h) + AUDIO_KBPS * audio_tracks_count(cfg)
    return kbps * 60 / 8 / 1000


def buffer_estimate_mb(cfg, native_w=1920, native_h=1080):
    return int(mb_per_minute(cfg, native_w, native_h) * cfg["replay_seconds"] / 60)


def fmt_duration(seconds):
    seconds = int(round(seconds or 0))
    m, s = divmod(seconds, 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"
