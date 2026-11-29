"""Pomocnicze funkcje: ffprobe/ffmpeg, miniatury, przebiegi audio, eksport, metadane klipów, wykrywanie gier."""
import array
import json
import os
import re
import subprocess
from pathlib import Path

from .config import CACHE_DIR

VIDEO_EXT = {".mp4", ".mkv", ".mov", ".webm"}
THUMBS = CACHE_DIR / "thumbs"
STRIPS = CACHE_DIR / "strips"


# ---------- metadane (plik .meta/<nazwa>.json obok klipów) ----------

def meta_path(clip: Path) -> Path:
    return clip.parent / ".meta" / (clip.name + ".json")


def read_meta(clip: Path) -> dict:
    try:
        with open(meta_path(clip), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def write_meta(clip: Path, meta: dict):
    p = meta_path(clip)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2, ensure_ascii=False)


def move_meta(old: Path, new: Path):
    try:
        meta_path(new).parent.mkdir(parents=True, exist_ok=True)
        meta_path(old).replace(meta_path(new))
    except FileNotFoundError:
        pass


def shift_audio(clip: Path, ms: int) -> bool:
    """Przesuwa wszystkie ścieżki audio względem obrazu o `ms` (ujemne = dźwięk wcześniej).
    Samo przepakowanie (-c copy), bez kodowania – trwa chwilę nawet dla 3-minutowego klipu."""
    if not ms:
        return True
    tmp = clip.with_name("." + clip.name + ".sync.mp4")
    sec = f"{abs(ms) / 1000:.3f}"
    video_in = ["-itsoffset", sec, "-i", str(clip)] if ms < 0 else ["-i", str(clip)]
    audio_in = ["-itsoffset", sec, "-i", str(clip)] if ms > 0 else ["-i", str(clip)]
    cmd = (["ffmpeg", "-v", "error", "-y"] + video_in + audio_in +
           ["-map", "0:v:0", "-map", "1:a?", "-map_metadata", "0", "-c", "copy",
            "-movflags", "+faststart", str(tmp)])
    ok = subprocess.run(cmd, timeout=300).returncode == 0 and tmp.exists() and tmp.stat().st_size > 0
    if ok:
        tmp.replace(clip)
    else:
        tmp.unlink(missing_ok=True)
    return ok


# ---------- ffprobe ----------

def probe(path: Path) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "format=duration,size,bit_rate:stream=index,codec_type,codec_name,width,height,channels,"
         "bit_rate,avg_frame_rate:stream_tags=title",
         "-of", "json", str(path)],
        capture_output=True, text=True, timeout=20).stdout
    data = json.loads(out or "{}")
    streams = data.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"), {})
    audio = [s for s in streams if s.get("codec_type") == "audio"]
    fmt = data.get("format", {})
    try:
        num, den = (v.get("avg_frame_rate") or "60/1").split("/")
        fps = float(num) / float(den) if float(den) else 60.0
    except ValueError:
        fps = 60.0
    vkbps = int(v.get("bit_rate") or 0) // 1000
    if not vkbps:  # brak bitrate strumienia – szacujemy z całego pliku minus audio
        vkbps = max(0, int(fmt.get("bit_rate") or 0) // 1000 - 160 * len(audio))
    return {
        "duration": float(data.get("format", {}).get("duration") or 0),
        "size": int(data.get("format", {}).get("size") or 0),
        "width": v.get("width", 0), "height": v.get("height", 0), "vcodec": v.get("codec_name"),
        "fps": round(fps, 2), "video_kbps": vkbps,
        "audio_count": len(audio),
        "audio_titles": [s.get("tags", {}).get("title", "") for s in audio],
    }


def track_names(clip: Path, info: dict) -> list:
    """Lista [(nazwa, czy_mix)] dla każdej ścieżki audio w pliku."""
    tracks = read_meta(clip).get("tracks") or []
    result = []
    for i in range(info["audio_count"]):
        if i < len(tracks):
            result.append((tracks[i].get("name") or f"Ścieżka {i + 1}", bool(tracks[i].get("mix"))))
        else:
            result.append((info["audio_titles"][i] or f"Ścieżka {i + 1}", False))
    return result


# ---------- miniatury / pasek klatek / przebieg ----------

def _cache_key(clip: Path) -> str:
    st = clip.stat()
    return f"{clip.stem}-{int(st.st_mtime)}-{st.st_size}"


def thumbnail(clip: Path) -> Path | None:
    THUMBS.mkdir(parents=True, exist_ok=True)
    out = THUMBS / (_cache_key(clip) + ".jpg")
    if out.exists():
        return out
    for ss in ("2", "0"):
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", ss, "-i", str(clip), "-frames:v", "1",
                        "-vf", "scale=480:-2", "-q:v", "4", str(out)], timeout=30)
        if out.exists() and out.stat().st_size:
            return out
    return None


def filmstrip(clip: Path, duration: float, frames=16, height=72) -> Path | None:
    """Pasek klatek: `frames` szybkich seeków (po jednej klatce) sklejonych w poziomie."""
    STRIPS.mkdir(parents=True, exist_ok=True)
    out = STRIPS / (_cache_key(clip) + f"-{frames}.jpg")
    if out.exists():
        return out
    cmd = ["ffmpeg", "-v", "error", "-y"]
    for i in range(frames):
        t = duration * (i + 0.5) / frames
        cmd += ["-ss", f"{t:.3f}", "-i", str(clip)]
    chains = [f"[{i}:v:0]trim=end_frame=1,scale=-2:{height},setsar=1[f{i}]" for i in range(frames)]
    chains.append("".join(f"[f{i}]" for i in range(frames)) + f"hstack=inputs={frames}[out]")
    cmd += ["-filter_complex", ";".join(chains), "-map", "[out]", "-frames:v", "1", "-q:v", "5", str(out)]
    subprocess.run(cmd, timeout=120)
    return out if out.exists() else None


def waveform(clip: Path, track: int, buckets=800) -> list:
    """Szczyty głośności (0..1) ścieżki audio podzielone na `buckets` przedziałów."""
    proc = subprocess.run(["ffmpeg", "-v", "error", "-i", str(clip), "-map", f"0:a:{track}",
                           "-ac", "1", "-ar", "2000", "-f", "s16le", "-"],
                          capture_output=True, timeout=120)
    samples = array.array("h")
    samples.frombytes(proc.stdout[: len(proc.stdout) // 2 * 2])
    if not samples:
        return [0.0] * buckets
    step = max(1, len(samples) // buckets)
    peaks = []
    for i in range(0, len(samples), step):
        chunk = samples[i:i + step]
        peaks.append(max(max(chunk), -min(chunk)) / 32768)
    top = max(peaks) or 1
    return [min(1.0, p / top) for p in peaks[:buckets]]


# ---------- eksport (przycinanie + miksowanie) ----------

def build_export_cmd(src: Path, dst: Path, start: float, end: float, tracks: list,
                     mix=True, precise=True, encoder="h264_nvenc", video_kbps=10000, height=0):
    """tracks: lista dict {index, name, volume (0..2), muted} dla ścieżek, które edytor pokazuje.
    video_kbps – docelowy bitrate obrazu przy dokładnym cięciu; height – zmniejszenie (0 = bez zmian)."""
    active = [t for t in tracks if not t["muted"] and t["volume"] > 0]
    dur = max(0.1, end - start)
    cmd = ["ffmpeg", "-v", "error", "-y", "-progress", "pipe:1", "-nostats"]
    cmd += ["-ss", f"{start:.3f}", "-i", str(src), "-t", f"{dur:.3f}"]
    filters, maps, meta = [], ["-map", "0:v:0"], []
    if active:
        # Zawsze pierwsza ścieżka = miks (grają ją zwykłe odtwarzacze, Discord, przeglądarki).
        # W trybie "osobne ścieżki" dochodzą za nią niewyciszone ścieżki osobno.
        for t in active:
            i = t["index"]
            chain = f"[0:a:{i}]volume={t['volume']:.3f}"
            filters.append(f"{chain}[m{i}]" if mix else f"{chain},asplit=2[m{i}][s{i}]")
        mlabels = "".join(f"[m{t['index']}]" for t in active)
        if len(active) > 1:
            filters.append(f"{mlabels}amix=inputs={len(active)}:normalize=0:dropout_transition=0,"
                           f"alimiter=limit=0.97[mix]")
        else:
            filters.append(f"{mlabels}alimiter=limit=0.97[mix]")
        maps += ["-map", "[mix]"]
        meta += ["-metadata:s:a:0", "title=Miks"]
        if not mix:
            for n, t in enumerate(active, start=1):
                maps += ["-map", f"[s{t['index']}]"]
                meta += [f"-metadata:s:a:{n}", f"title={t['name']}"]
        cmd += ["-filter_complex", ";".join(filters)]
    cmd += maps
    if precise:
        if height:
            cmd += ["-vf", f"scale=-2:{height}:flags=lanczos"]
        rate = ["-b:v", f"{video_kbps}k", "-maxrate", f"{int(video_kbps * 1.5)}k",
                "-bufsize", f"{video_kbps * 2}k"]
        if encoder == "h264_nvenc":
            cmd += ["-c:v", "h264_nvenc", "-preset", "p5", "-tune", "hq", "-rc", "vbr", "-multipass", "qres"] + rate
        else:
            cmd += ["-c:v", "libx264", "-preset", "veryfast"] + rate
        cmd += ["-pix_fmt", "yuv420p"]
    else:
        cmd += ["-c:v", "copy"]
    if active:
        cmd += ["-c:a", "aac", "-b:a", "160k"]
    cmd += meta + ["-movflags", "+faststart", str(dst)]
    return cmd


def run_export(cmd, duration, on_progress=None):
    """Uruchamia ffmpeg, raportuje postęp 0..1. Zwraca (ok, komunikat_błędu)."""
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    for line in proc.stdout:
        if line.startswith("out_time_us=") and on_progress:
            try:
                on_progress(min(1.0, int(line.split("=")[1]) / 1e6 / max(duration, 0.1)))
            except ValueError:
                pass
    err = proc.stderr.read()
    proc.wait()
    return proc.returncode == 0, err.strip()


# ---------- wykrywanie gry ----------

_NOT_GAMES = {
    "steam.exe", "steamwebhelper.exe", "explorer.exe", "services.exe", "winedevice.exe", "plugplay.exe",
    "rpcss.exe", "svchost.exe", "tabtip.exe", "conhost.exe", "start.exe", "rundll32.exe", "wineboot.exe",
    "winemenubuilder.exe", "steamerrorreporter.exe", "crashpad_handler.exe", "easyanticheat.exe",
    "easyanticheat_eos_setup.exe", "unitycrashhandler64.exe", "unitycrashhandler32.exe", "cmd.exe",
    "iexplore.exe", "msiexec.exe", "regedit.exe", "wine64-preloader", "wine-preloader",
}


def _steam_libraries():
    roots = [Path.home() / ".local/share/Steam", Path.home() / ".steam/steam"]
    libs = []
    for root in roots:
        vdf = root / "steamapps/libraryfolders.vdf"
        if vdf.exists():
            for m in re.finditer(r'"path"\s+"([^"]+)"', vdf.read_text(errors="replace")):
                libs.append(Path(m.group(1)) / "steamapps")
        libs.append(root / "steamapps")
    return list(dict.fromkeys(p for p in libs if p.exists()))


def steam_game_name(appid: str) -> str | None:
    for lib in _steam_libraries():
        acf = lib / f"appmanifest_{appid}.acf"
        if acf.exists():
            m = re.search(r'"name"\s+"([^"]+)"', acf.read_text(errors="replace"))
            if m:
                return m.group(1)
    return None


def _proc_list():
    procs = {}
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            with open(f"/proc/{d}/cmdline", "rb") as f:
                args = f.read().split(b"\0")
            with open(f"/proc/{d}/stat", "rb") as f:
                ppid = int(f.read().rsplit(b")", 1)[1].split()[1])
        except (OSError, IndexError, ValueError):
            continue
        procs[int(d)] = (ppid, [a.decode(errors="replace") for a in args if a])
    return procs


def detect_game():
    """Zwraca dict {name, pids, exe_names} aktualnie uruchomionej gry albo None."""
    procs = _proc_list()
    children = {}
    for pid, (ppid, _a) in procs.items():
        children.setdefault(ppid, []).append(pid)

    def descendants(root):
        out, stack = set(), [root]
        while stack:
            p = stack.pop()
            if p in out:
                continue
            out.add(p)
            stack.extend(children.get(p, []))
        return out

    def exe_names(pids):
        names = set()
        for p in pids:
            args = procs.get(p, (0, []))[1]
            if args:
                base = re.split(r"[\\/]", args[0])[-1]
                if base.lower().endswith(".exe") and base.lower() not in _NOT_GAMES:
                    names.add(base)
        return names

    # 1) gra ze Steama (reaper SteamLaunch AppId=...)
    for pid, (_pp, args) in procs.items():
        joined = " ".join(args[:3])
        m = re.search(r"SteamLaunch AppId=(\d+)", joined)
        if m and m.group(1) not in ("0", "769"):
            pids = descendants(pid)
            name = steam_game_name(m.group(1))
            exes = exe_names(pids)
            if not name and exes:
                name = Path(sorted(exes)[0]).stem
            return {"name": name or f"Steam {m.group(1)}", "pids": pids, "exe_names": exes,
                    "appid": m.group(1)}
    # 2) inna gra przez Wine/Proton (Lutris, Heroic, ...)
    for pid, (_pp, args) in procs.items():
        if args:
            base = re.split(r"[\\/]", args[0])[-1]
            if base.lower().endswith(".exe") and base.lower() not in _NOT_GAMES:
                pids = descendants(pid)
                return {"name": Path(base).stem, "pids": pids, "exe_names": exe_names(pids) | {base}}
    return None


def audio_streams():
    """Lista aktywnych strumieni wyjściowych audio z PipeWire: [(nazwa_aplikacji, pid, binarka)]."""
    try:
        data = json.loads(subprocess.run(["pw-dump"], capture_output=True, text=True, timeout=5).stdout)
    except Exception:
        return []
    out = []
    for o in data:
        info = o.get("info")
        if not isinstance(info, dict):
            continue
        p = info.get("props") or {}
        if p.get("media.class") == "Stream/Output/Audio" and p.get("application.name"):
            try:
                pid = int(p.get("application.process.id") or 0)
            except ValueError:
                pid = 0
            out.append((p["application.name"], pid, p.get("application.process.binary", "")))
    return out


def game_audio_apps(game) -> list:
    if not game:
        return []
    names = set()
    exes = {e.lower() for e in game.get("exe_names", ())}
    for app, pid, binary in audio_streams():
        if pid in game["pids"] or app.lower() in exes or (binary and binary.lower() in exes):
            names.add(app)
    return sorted(names)


def safe_filename(name: str) -> str:
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "", name).strip().strip(".")
    return name[:80] or "Klip"
