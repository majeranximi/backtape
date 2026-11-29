"""Okno Backtape: galeria klipów, edytor (przycinanie + ścieżki audio) i ustawienia."""
import copy
import os
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib, Gtk  # noqa: E402

from . import config as C  # noqa: E402
from . import control, media  # noqa: E402
from .hotkey import KEYS  # noqa: E402
from .i18n import _, set_language, translate_track_names  # noqa: E402

APP_ID = "io.github.majeranximi.Backtape"
POOL = ThreadPoolExecutor(max_workers=3)
_PROBE_CACHE = {}

CSS = """
/* Backtape – magnetofon: grafit obudowy, papier, bursztyn podświetlenia VU; czerwień tylko jako lampka nagrywania.
   Jedna rodzina: Open Sans – szeroka i pełna (wąskie kroje użytkownik odrzucił). */
@define-color deck #1b1a18;
@define-color panel #24221f;
@define-color groove #33302c;
@define-color label #9c958b;
@define-color paper #f1ece4;
@define-color amber #f3a73b;
@define-color tally #e2412e;
@define-color accent_bg_color @amber;
@define-color accent_color @amber;
@define-color accent_fg_color #1b1a18;
@define-color window_bg_color @deck;
@define-color window_fg_color @paper;
@define-color view_bg_color @deck;
@define-color view_fg_color @paper;
@define-color headerbar_bg_color @deck;
@define-color headerbar_fg_color @paper;
@define-color headerbar_shade_color @groove;
@define-color card_bg_color @panel;
@define-color card_fg_color @paper;
@define-color popover_bg_color @panel;
@define-color dialog_bg_color @panel;
window { font-family: "Open Sans"; }
.heading { font-family: "Open Sans"; font-weight: 700; font-size: 1.05em; }
.headline { font-family: "Open Sans"; font-weight: 600; font-size: 20px; }
.counter { font-family: "Open Sans"; font-weight: 700; font-size: 20px; font-feature-settings: "tnum"; }
.counter-total { color: @label; font-size: 13px; font-feature-settings: "tnum"; }
.fog { color: @label; }
.status-bar { padding: 4px 0 12px 0; border-bottom: 1px solid @groove; }
.dot-on { color: @tally; }
.dot-off { color: #4a4641; }
.thumb { border-radius: 3px; background: @panel; }
.clip:hover .thumb { outline: 2px solid @amber; outline-offset: -2px; }
.clip-title { font-weight: 500; }
.clip-sub { color: @label; font-size: 0.85em; font-feature-settings: "tnum"; }
.badge { background: rgba(27,26,24,0.85); color: @paper; border-radius: 2px; padding: 0 5px;
         font-size: 0.8em; margin: 6px; font-feature-settings: "tnum"; }
.video-frame { background: #000; }
.editor-panel { padding: 12px 0 0 0; border-top: 1px solid @groove; }
.muted-row { opacity: 0.4; }
.timecode { font-feature-settings: "tnum"; }
.playhead-time { font-weight: 700; font-size: 1.35em; font-feature-settings: "tnum"; }
.duration { color: @label;
            font-feature-settings: "tnum"; }
shortcut label { font-size: 1.08em; }
/* ustawienia: boczna nawigacja */
.settings-nav { background: @deck; border-right: 1px solid @groove; padding-top: 12px; }
.settings-nav row { padding: 9px 18px; border-radius: 0; margin: 0; color: @label; }
.settings-nav row:selected { background: transparent; color: @paper; box-shadow: inset 3px 0 @amber; }
.settings-nav row:hover { color: @paper; }
.track-block { padding: 12px 14px 14px 14px; border-radius: 6px; background: @panel; }
.track-name { font-weight: 600; font-size: 1.1em; }
button.source { border-radius: 3px; padding: 3px 10px; background: transparent; box-shadow: inset 0 0 0 1px @groove;
                      color: @label; font-weight: 400; }
button.source:checked { box-shadow: inset 0 0 0 1px @amber; color: @paper; background: alpha(@amber, 0.12); }
"""


def human_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024


def fmt_time(t, tenths=True):
    t = max(0.0, t or 0.0)
    m, s = divmod(t, 60)
    return f"{int(m)}:{s:04.1f}" if tenths else f"{int(m)}:{int(s):02d}"


def cached_probe(path: Path):
    st = path.stat()
    key = (str(path), st.st_mtime, st.st_size)
    if key not in _PROBE_CACHE:
        _PROBE_CACHE[key] = media.probe(path)
    return _PROBE_CACHE[key]


def service_request(cmd, **kw):
    try:
        return control.request(cmd, **kw)
    except OSError:
        return None


# Bez systemd (OpenRC, runit, s6 – np. większość Gentoo) usługa startuje przez autostart XDG przy logowaniu.
AUTOSTART = C.CONFIG_DIR.parent / "autostart" / "backtape-recorder.desktop"


def systemd_user():
    """Czy działa menedżer usług użytkownika systemd i zna backtape.service."""
    return bool(shutil.which("systemctl")) and subprocess.run(
        ["systemctl", "--user", "cat", "backtape.service"], capture_output=True).returncode == 0


def daemon_command():
    exe = shutil.which("backtape")
    if exe:
        return [exe, "daemon"]
    return ["env", f"PYTHONPATH={Path(__file__).resolve().parent.parent}", sys.executable, "-m", "backtape", "daemon"]


def set_xdg_autostart(on):
    if on:
        AUTOSTART.parent.mkdir(parents=True, exist_ok=True)
        AUTOSTART.write_text("[Desktop Entry]\nType=Application\nName=Backtape recorder\n"
                             f"Exec={' '.join(daemon_command())}\nNoDisplay=true\n")
    else:
        AUTOSTART.unlink(missing_ok=True)


def start_service():
    if systemd_user():
        subprocess.Popen(["systemctl", "--user", "start", "backtape.service"])
    else:
        subprocess.Popen(daemon_command(), start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def clip_title(path: Path, meta: dict):
    """Nazwa gry zamiast automatycznej nazwy pliku ("Gra 2026-11-28 21-03-21") – datę pokazuje galeria."""
    game = meta.get("game")
    if meta.get("title"):
        return meta["title"]
    if game and path.stem.startswith(game + " 20"):
        return game
    return path.stem


MONTHS = ["stycznia", "lutego", "marca", "kwietnia", "maja", "czerwca", "lipca", "sierpnia", "września",
          "października", "listopada", "grudnia"]


_GDK_KEYS = {"PageUp": "Page_Up", "PageDown": "Page_Down", "PrintScreen": "Print", "ScrollLock": "Scroll_Lock"}
_GDK_MODS = {"alt": "<Alt>", "ctrl": "<Control>", "shift": "<Shift>", "super": "<Super>"}


def accelerator(cfg):
    """Skrót z konfiguracji w formacie GTK (np. "<Alt>F8") – do wyświetlenia jako klawisze."""
    return "".join(_GDK_MODS[m] for m in cfg["hotkey_mods"]) + _GDK_KEYS.get(cfg["hotkey_key"], cfg["hotkey_key"])


def day_label(d):
    today = datetime.now().date()
    if d == today:
        return _("Dzisiaj")
    if (today - d).days == 1:
        return _("Wczoraj")
    return f"{d.day} {_(MONTHS[d.month - 1])} {d.year}"


# =====================================================================
#  GALERIA
# =====================================================================

def cover_pixbuf(path, w, h):
    """Obraz w rozmiarze w×h bez zniekształceń: skalowanie z zachowaniem proporcji i przycięcie środka."""
    info = GdkPixbuf.Pixbuf.get_file_info(path)
    sw, sh = info[1], info[2]
    if sw * h >= sh * w:  # szerszy niż kafelek – dopasuj wysokość, przytnij boki
        pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, -1, h, True)
    else:  # węższy – dopasuj szerokość, przytnij górę i dół
        pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, w, -1, True)
    x, y = max(0, (pb.get_width() - w) // 2), max(0, (pb.get_height() - h) // 2)
    return pb.new_subpixbuf(x, y, min(w, pb.get_width()), min(h, pb.get_height()))


class ClipCard(Gtk.Box):
    def __init__(self, gallery, path: Path, show_date=True):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.gallery, self.path = gallery, path
        self.meta = media.read_meta(path)
        self.add_css_class("clip")
        self.set_cursor(Gdk.Cursor.new_from_name("pointer"))

        overlay = Gtk.Overlay()
        self.picture = Gtk.Picture(content_fit=Gtk.ContentFit.COVER, can_shrink=True)

        self.picture.set_size_request(288, 162)
        overlay.set_child(self.picture)
        self.dur_label = Gtk.Label(label="…", halign=Gtk.Align.END, valign=Gtk.Align.END)
        self.dur_label.add_css_class("badge")
        overlay.add_overlay(self.dur_label)
        overlay.add_css_class("thumb")
        overlay.set_overflow(Gtk.Overflow.HIDDEN)
        self.append(overlay)

        info = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4, margin_top=6, margin_bottom=4)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        # max_width_chars=1: długi tytuł się skraca, zamiast poszerzać kartę ponad miniaturę
        self.title = Gtk.Label(label=clip_title(path, self.meta), xalign=0, ellipsize=3, max_width_chars=1,
                               tooltip_text=path.name)
        self.title.add_css_class("clip-title")
        st = path.stat()
        when = datetime.fromtimestamp(st.st_mtime).strftime("%d.%m.%Y %H:%M" if show_date else "%H:%M")
        parts = [when, human_size(st.st_size)] + ([_("edytowany")] if self.meta.get("edited_from") else [])
        self.sub = Gtk.Label(label=", ".join(parts), xalign=0, ellipsize=3, max_width_chars=1)
        self.sub.add_css_class("clip-sub")
        texts.append(self.title)
        texts.append(self.sub)
        info.append(texts)

        menu = Gio.Menu()
        menu.append(_("Edytuj"), "clip.edit")
        menu.append(_("Odtwórz w odtwarzaczu"), "clip.play")
        menu.append(_("Pokaż w folderze"), "clip.folder")
        menu.append(_("Zmień nazwę"), "clip.rename")
        menu.append(_("Usuń"), "clip.delete")
        mb = Gtk.MenuButton(icon_name="view-more-symbolic", menu_model=menu, valign=Gtk.Align.CENTER)
        mb.add_css_class("flat")
        info.append(mb)
        self.append(info)

        group = Gio.SimpleActionGroup()
        for name, cb in (("edit", self.open_editor), ("play", self.play_external),
                         ("folder", self.show_in_folder), ("rename", self.rename), ("delete", self.delete)):
            act = Gio.SimpleAction.new(name, None)
            act.connect("activate", lambda _a, _p, cb=cb: cb())
            group.add_action(act)
        self.insert_action_group("clip", group)

        click = Gtk.GestureClick()
        click.connect("released", lambda *a: self.open_editor())
        overlay.add_controller(click)
        # menu pod prawym przyciskiem – to samo co pod "…"
        self._popover = Gtk.PopoverMenu.new_from_model(menu)
        self._popover.set_parent(self)
        self._popover.set_has_arrow(False)
        rclick = Gtk.GestureClick(button=Gdk.BUTTON_SECONDARY)
        rclick.connect("pressed", self._context_menu)
        self.add_controller(rclick)

        POOL.submit(self._load)

    def _context_menu(self, _g, _n, x, y):
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        self._popover.set_pointing_to(rect)
        self._popover.popup()

    def _load(self):
        try:
            info = cached_probe(self.path)
            thumb = media.thumbnail(self.path)
        except Exception:
            return
        GLib.idle_add(self._loaded, info, thumb)

    def _loaded(self, info, thumb):
        self.dur_label.set_label(C.fmt_duration(info["duration"]))
        if thumb:
            try:
                # miniatura w rozmiarze kafelka (inaczej rozpycha kartę), bez ściskania: skalujemy
                # z zachowaniem proporcji i przycinamy środek, np. 21:9 z monitora ultrawide do 16:9
                self.picture.set_paintable(Gdk.Texture.new_for_pixbuf(cover_pixbuf(str(thumb), 288, 162)))
            except GLib.Error:
                pass
        return False

    def open_editor(self):
        self.gallery.window.open_editor(self.path)

    def play_external(self):
        Gtk.FileLauncher.new(Gio.File.new_for_path(str(self.path))).launch(self.gallery.window, None, None)

    def show_in_folder(self):
        Gtk.FileLauncher.new(Gio.File.new_for_path(str(self.path))).open_containing_folder(
            self.gallery.window, None, None)

    def rename(self):
        dlg = Adw.AlertDialog(heading=_("Zmień nazwę klipu"))
        entry = Gtk.Entry(text=self.path.stem, activates_default=True)
        dlg.set_extra_child(entry)
        dlg.add_response("cancel", _("Anuluj"))
        dlg.add_response("ok", _("Zmień nazwę"))
        dlg.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("ok")

        def on_resp(_d, resp):
            if resp != "ok":
                return
            name = media.safe_filename(entry.get_text())
            new = self.path.with_name(name + self.path.suffix)
            if new == self.path:
                return
            if new.exists():
                self.gallery.window.toast(_("Klip o takiej nazwie już istnieje"))
                return
            self.path.rename(new)
            media.move_meta(self.path, new)
            meta = media.read_meta(new)
            meta.pop("title", None)
            media.write_meta(new, meta)
            self.gallery.refresh()

        dlg.connect("response", on_resp)
        dlg.present(self.gallery.window)

    def delete(self):
        # Zamiast pytania "na pewno?": karta znika od razu, a plik trafia do kosza dopiero po zniknięciu
        # komunikatu z "Cofnij" (zamknięcie aplikacji w tym czasie zostawia plik – bezpieczniej).
        child = self.get_parent()
        child.set_visible(False)
        undone = [False]
        toast = Adw.Toast(title=_("Przeniesiono do kosza"), button_label=_("Cofnij"), timeout=5)

        def undo(*a):
            undone[0] = True
            child.set_visible(True)

        def dismissed(*a):
            if not undone[0]:
                trash_clip(self.path)
                self.gallery.refresh()

        toast.connect("button-clicked", undo)
        toast.connect("dismissed", dismissed)
        self.gallery.window.toasts.add_toast(toast)


def trash_clip(path: Path):
    try:
        Gio.File.new_for_path(str(path)).trash(None)
    except GLib.Error:
        path.unlink(missing_ok=True)
    mp = media.meta_path(path)
    if mp.exists():
        try:
            Gio.File.new_for_path(str(mp)).trash(None)
        except GLib.Error:
            mp.unlink(missing_ok=True)


class BufferStrip(Gtk.DrawingArea):
    """Taśma bufora: wypełnia się do pełnej długości klipu."""

    def __init__(self):
        super().__init__(hexpand=True, valign=Gtk.Align.CENTER)
        self.set_content_height(11)
        self.fraction, self.active, self.total = 0.0, False, 180
        self.set_draw_func(self._draw)

    def set(self, fraction, active, total):
        self.fraction, self.active, self.total = max(0.0, min(1.0, fraction)), active, total
        self.queue_draw()

    def _draw(self, _a, cr, w, h):
        cr.set_source_rgb(0.2, 0.188, 0.172)
        cr.rectangle(0, 1, w, 1)
        cr.fill()
        cr.set_source_rgb(*((0.953, 0.655, 0.231) if self.active else (0.36, 0.34, 0.31)))
        cr.rectangle(0, 0, w * self.fraction, 3)
        cr.fill()
        # podziałka czasu pod taśmą: co 30 s (co minutę przy dłuższym buforze)
        step = 30 if self.total <= 300 else 60
        cr.set_source_rgb(0.36, 0.34, 0.31)
        for i in range(0, int(self.total) + 1, step):
            x = min(w - 1, round(w * i / self.total))
            cr.rectangle(x, 6, 1, h - 6 if i % 60 == 0 else (h - 6) / 2)
        cr.fill()


class GalleryPage(Gtk.Box):
    def __init__(self, window):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_start=18, margin_end=18,
                         margin_top=12)
        self.window = window
        self.monitor = None
        self._refresh_pending = False

        # --- pasek stanu: licznik jak w kamerze + taśma bufora ---
        status = Gtk.Box(spacing=16)
        status.add_css_class("status-bar")
        self.dot = Gtk.Label(label="●", valign=Gtk.Align.CENTER)
        self.dot.add_css_class("dot-off")
        status.append(self.dot)
        counter = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER)
        self.status_title = Gtk.Label(xalign=0)
        self.status_title.add_css_class("fog")
        counter.append(self.status_title)
        nums = Gtk.Box(spacing=6)
        self.counter = Gtk.Label(label="0:00", xalign=0)
        self.counter.add_css_class("counter")
        nums.append(self.counter)
        self.counter_total = Gtk.Label(valign=Gtk.Align.BASELINE)
        self.counter_total.add_css_class("counter-total")
        nums.append(self.counter_total)
        counter.append(nums)
        status.append(counter)
        mid = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, hexpand=True, valign=Gtk.Align.CENTER)
        self.strip = BufferStrip()
        mid.append(self.strip)
        self.status_sub = Gtk.Label(xalign=0, wrap=True)
        self.status_sub.add_css_class("fog")
        mid.append(self.status_sub)
        status.append(mid)
        self.hotkey_lbl = Gtk.ShortcutLabel(accelerator=accelerator(window.cfg), valign=Gtk.Align.CENTER)
        status.append(self.hotkey_lbl)
        self.save_btn = Gtk.Button(label=_("Zapisz klip"), valign=Gtk.Align.CENTER)
        self.save_btn.add_css_class("suggested-action")
        self.save_btn.connect("clicked", self._on_save_now)
        status.append(self.save_btn)
        self.rec_switch = Gtk.Switch(valign=Gtk.Align.CENTER, tooltip_text=_("Wstrzymaj / wznów nagrywanie"))
        self.rec_switch_handler = self.rec_switch.connect("state-set", self._on_rec_switch)
        status.append(self.rec_switch)
        self.service_btn = Gtk.Button(label=_("Uruchom usługę"), valign=Gtk.Align.CENTER)
        self.service_btn.connect("clicked", lambda *a: (start_service(), GLib.timeout_add(1500, self.poll)))
        status.append(self.service_btn)
        self.append(status)

        # --- pasek narzędzi ---
        tools = Gtk.Box(spacing=8)
        self.search = Gtk.SearchEntry(placeholder_text=_("Szukaj"), hexpand=True)
        self.search.connect("search-changed", lambda *a: self.refresh())
        tools.append(self.search)
        self.sort = Gtk.DropDown.new_from_strings([_("Najnowsze"), _("Najstarsze"), _("Największe"), _("Nazwa")])
        self.sort.connect("notify::selected", lambda *_: self.refresh())
        tools.append(self.sort)
        folder_btn = Gtk.Button(icon_name="folder-open-symbolic", tooltip_text=_("Otwórz folder z klipami"))
        folder_btn.connect("clicked", self._open_folder)
        tools.append(folder_btn)
        self.count = Gtk.Label()
        self.count.add_css_class("dim-label")
        tools.append(self.count)
        self.append(tools)

        # --- siatka (sekcje po dniach) ---
        self.sections = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_bottom=18)
        self.scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.scroll.set_child(self.sections)
        self.empty = Adw.StatusPage(icon_name="backtape", title=_("Brak klipów"), vexpand=True)
        self.stack = Gtk.Stack()
        self.stack.add_named(self.scroll, "grid")
        self.stack.add_named(self.empty, "empty")
        self.append(self.stack)

        self.refresh()
        self.poll()
        GLib.timeout_add_seconds(1, self.poll)

    # --- stan usługi ---
    def poll(self):
        st = service_request("status")
        cfg = self.window.cfg
        self.empty.set_description(_("Naciśnij {hotkey} w grze.").format(hotkey=C.hotkey_label(cfg)))
        self.hotkey_lbl.set_accelerator(accelerator(cfg))
        self.rec_switch.handler_block(self.rec_switch_handler)
        total = (st or {}).get("buffer_seconds") or cfg["replay_seconds"]
        self.counter_total.set_label(f"/ {C.fmt_duration(total)}")
        filled, lines = 0.0, []
        if st is None:
            self.dot.set_css_classes(["dot-off"])
            self.status_title.set_label(_("Usługa nie działa"))
            lines = [_("Skrót nie zapisze klipu, dopóki usługa nie działa.")]
            self.service_btn.set_visible(True)
            self.rec_switch.set_visible(False)
            self.save_btn.set_sensitive(False)
        else:
            self.service_btn.set_visible(False)
            self.rec_switch.set_visible(True)
            self.rec_switch.set_active(not st["paused"])
            running = st["running"] and not st["paused"]
            self.dot.set_css_classes(["dot-on" if running else "dot-off"])
            self.save_btn.set_sensitive(running and not st["saving"])
            if st["paused"]:
                self.status_title.set_label(_("Wstrzymano"))
            elif running:
                filled = min(total, time.time() - (st["started_at"] or time.time()))
                self.status_title.set_label(_("Zapisywanie…") if st.get("saving") else _("Nagrywanie"))
                if st.get("game"):
                    lines.append(st["game"])
            else:
                self.status_title.set_label(_("Nagrywanie nie działa"))
                lines.append(st.get("error") or _("Uruchamianie…"))
            lines += [e for e in (st.get("hotkey_error"), st.get("error") if running else None) if e]
        self.counter.set_label(C.fmt_duration(filled))
        self.strip.set(filled / total if total else 0, st is not None and st["running"] and not st["paused"], total)
        self.status_sub.set_label("\n".join(lines))
        self.status_sub.set_visible(bool(lines))
        self.rec_switch.handler_unblock(self.rec_switch_handler)
        return True

    def _on_rec_switch(self, _sw, state):
        service_request("pause", value=not state)
        GLib.timeout_add(1200, lambda: (self.poll(), False)[1])
        return False

    def _on_save_now(self, _btn):
        self.save_btn.set_sensitive(False)

        def work():
            res = service_request("save", timeout=70)
            GLib.idle_add(done, res)

        def done(res):
            if res and res.get("ok"):
                self.window.toast(_("Klip zapisany"))
                self.refresh()
            else:
                self.window.toast(_("Błąd: {err}").format(err=(res or {}).get("error", _("usługa nie odpowiada"))))
            self.poll()

        threading.Thread(target=work, daemon=True).start()

    def _open_folder(self, _b):
        d = Path(self.window.cfg["output_dir"]).expanduser()
        d.mkdir(parents=True, exist_ok=True)
        Gtk.FileLauncher.new(Gio.File.new_for_path(str(d))).launch(self.window, None, None)

    # --- lista klipów ---
    def clips_dir(self):
        return Path(self.window.cfg["output_dir"]).expanduser()

    def watch_dir(self):
        d = self.clips_dir()
        d.mkdir(parents=True, exist_ok=True)
        if self.monitor:
            self.monitor.cancel()
        self.monitor = Gio.File.new_for_path(str(d)).monitor_directory(Gio.FileMonitorFlags.WATCH_MOVES, None)
        self.monitor.connect("changed", self._on_dir_changed)

    def _on_dir_changed(self, _m, f, _o, event):
        if f.get_basename().startswith("Replay_"):
            return  # surowy plik, za chwilę zostanie przemianowany
        if event in (Gio.FileMonitorEvent.CHANGES_DONE_HINT, Gio.FileMonitorEvent.DELETED,
                     Gio.FileMonitorEvent.MOVED_IN, Gio.FileMonitorEvent.MOVED_OUT,
                     Gio.FileMonitorEvent.RENAMED):
            if not self._refresh_pending:
                self._refresh_pending = True
                GLib.timeout_add(700, self._deferred_refresh)

    def _deferred_refresh(self):
        self._refresh_pending = False
        self.refresh()
        return False

    def refresh(self):
        if self.monitor is None:
            self.watch_dir()
        d = self.clips_dir()
        clips = [p for p in d.glob("*") if p.suffix.lower() in media.VIDEO_EXT and not p.name.startswith(".")]
        total = sum(p.stat().st_size for p in clips)
        q = self.search.get_text().strip().lower()
        if q:
            clips = [p for p in clips if q in p.name.lower() or q in (media.read_meta(p).get("game") or "").lower()]
        mode = self.sort.get_selected()
        if mode == 0:
            clips.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        elif mode == 1:
            clips.sort(key=lambda p: p.stat().st_mtime)
        elif mode == 2:
            clips.sort(key=lambda p: p.stat().st_size, reverse=True)
        else:
            clips.sort(key=lambda p: p.name.lower())
        while (child := self.sections.get_first_child()) is not None:
            self.sections.remove(child)
        by_day = mode in (0, 1)  # przy sortowaniu po dacie klipy są podzielone na dni
        groups = {}
        for p in clips:
            key = datetime.fromtimestamp(p.stat().st_mtime).date() if by_day else None
            groups.setdefault(key, []).append(p)
        for day, items in groups.items():
            if day is not None:
                head = Gtk.Label(label=day_label(day), xalign=0, margin_top=10)
                head.add_css_class("heading")
                self.sections.append(head)
            flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                               min_children_per_line=1, max_children_per_line=12,
                               column_spacing=12, row_spacing=12, halign=Gtk.Align.START)
            for p in items:
                try:
                    flow.append(ClipCard(self, p, show_date=not by_day))
                except OSError:
                    pass
            self.sections.append(flow)
        n = len(clips)
        # odmiana: 1 klip / 2–4 klipy / 5+ klipów (po angielsku tylko 1 vs reszta)
        form = "{n} klip, {size}" if n == 1 else ("{n} klipy, {size}" if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14
                                                   else "{n} klipów, {size}")
        self.count.set_label(_(form).format(n=n, size=human_size(total)))
        self.stack.set_visible_child_name("grid" if clips or q else "empty")


# =====================================================================
#  EDYTOR
# =====================================================================

class Timeline(Gtk.DrawingArea):
    PAD = 12

    def __init__(self, editor):
        super().__init__(hexpand=True)
        self.editor = editor
        self.set_content_height(96)
        self.strip = None
        self.drag_target = None
        self._grab_t = None
        self.set_draw_func(self._draw)
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._begin)
        drag.connect("drag-update", self._update)
        drag.connect("drag-end", self._end)
        self.add_controller(drag)
        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._motion)
        self.add_controller(motion)
        self.v0, self.v1 = 0.0, None  # widoczny zakres osi czasu (przybliżenie)
        self._mx = None
        scroll = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.BOTH_AXES)
        scroll.connect("scroll", self._on_scroll)
        self.add_controller(scroll)

    # ---------- zakres widoku ----------
    def view(self):
        d = self.editor.duration or 1
        v1 = d if self.v1 is None else self.v1
        return self.v0, v1

    def x_of(self, t, w):
        v0, v1 = self.view()
        return self.PAD + (w - 2 * self.PAD) * ((t - v0) / max(1e-6, v1 - v0))

    def t_of(self, x, w):
        d = self.editor.duration or 1
        v0, v1 = self.view()
        return min(d, max(0.0, v0 + (x - self.PAD) / max(1, (w - 2 * self.PAD)) * (v1 - v0)))

    def set_view(self, v0, v1):
        d = self.editor.duration or 1
        span = min(d, max(min(1.0, d), v1 - v0))
        v0 = min(max(0.0, v0), d - span)
        self.v0, self.v1 = v0, v0 + span
        if span >= d - 1e-6:
            self.v0, self.v1 = 0.0, None
        self.editor._on_view_changed()

    def zoom(self, factor, anchor=None):
        v0, v1 = self.view()
        if anchor is None:
            anchor = self.editor.position if v0 <= self.editor.position <= v1 else (v0 + v1) / 2
        span = (v1 - v0) * factor
        frac = (anchor - v0) / max(1e-6, v1 - v0)
        self.set_view(anchor - frac * span, anchor - frac * span + span)

    def pan(self, dt):
        v0, v1 = self.view()
        self.set_view(v0 + dt, v1 + dt)

    def zoom_label(self):
        v0, v1 = self.view()
        d = self.editor.duration or 1
        return _("cały klip") if self.v1 is None else f"×{d / (v1 - v0):.0f}"

    def _on_scroll(self, ctl, dx, dy):
        state = ctl.get_current_event_state()
        v0, v1 = self.view()
        if dx or state & Gdk.ModifierType.SHIFT_MASK:  # przewijanie w bok
            self.pan((dx or dy) * (v1 - v0) * 0.1)
        elif dy:
            anchor = self.t_of(self._mx, self.get_width()) if self._mx is not None else None
            self.zoom(0.8 if dy < 0 else 1.25, anchor)
        return True

    def _draw(self, _a, cr, w, h):
        ed = self.editor
        top, bot = 6, h - 18
        bw = w - 2 * self.PAD
        d = ed.duration or 1
        # tło / pasek klatek (rozciągnięty na cały klip i przycięty do widoku)
        cr.set_source_rgb(0.141, 0.133, 0.122)
        cr.rectangle(self.PAD, top, bw, bot - top)
        cr.fill()
        cr.save()
        cr.rectangle(self.PAD - 12, 0, bw + 24, h)
        cr.clip()
        if self.strip:
            cr.save()
            cr.rectangle(self.PAD, top, bw, bot - top)
            cr.clip()
            x0, x1 = self.x_of(0, w), self.x_of(d, w)
            cr.translate(x0, top)
            cr.scale((x1 - x0) / self.strip.get_width(), (bot - top) / self.strip.get_height())
            Gdk.cairo_set_source_pixbuf(cr, self.strip, 0, 0)
            cr.paint()
            cr.restore()
        self._draw_ruler(cr, w, bot)
        xs, xe = self.x_of(ed.trim_start, w), self.x_of(ed.trim_end, w)
        # przyciemnienie poza zaznaczeniem
        cr.set_source_rgba(0, 0, 0, 0.68)
        cr.rectangle(self.PAD, top, xs - self.PAD, bot - top)
        cr.rectangle(xe, top, (w - self.PAD) - xe, bot - top)
        cr.fill()
        # ramka zaznaczenia
        cr.set_source_rgb(0.953, 0.655, 0.231)
        cr.set_line_width(2)
        cr.rectangle(xs, top + 1.5, xe - xs, bot - top - 3)
        cr.stroke()
        for x, sign in ((xs, -1), (xe, 1)):
            hx = x - 10 if sign < 0 else x
            cr.set_source_rgb(0.953, 0.655, 0.231)
            cr.rectangle(hx, top - 2, 10, bot - top + 4)
            cr.fill()
            cr.set_source_rgba(0.106, 0.102, 0.094, 0.9)
            cr.set_line_width(1.5)
            for dx in (3.5, 6.5):
                cr.move_to(hx + dx, h / 2 - 9)
                cr.line_to(hx + dx, h / 2 + 9)
            cr.stroke()
        # głowica odtwarzania
        xp = self.x_of(ed.position, w)
        cr.set_source_rgb(1, 1, 1)
        cr.rectangle(xp - 1, 0, 2, bot + 2)
        cr.fill()
        cr.arc(xp, 4, 5, 0, 6.283)
        cr.fill()
        cr.restore()

    def _draw_ruler(self, cr, w, y):
        """Podziałka czasu pod paskiem klatek – gęstsza po przybliżeniu."""
        v0, v1 = self.view()
        px_per_s = (w - 2 * self.PAD) / max(1e-6, v1 - v0)
        step = next((st for st in (0.1, 0.25, 0.5, 1, 2, 5, 10, 15, 30, 60) if st * px_per_s >= 70), 120)
        cr.select_font_face("Open Sans")
        cr.set_font_size(10)
        t = (int(v0 / step)) * step
        while t <= v1 + 1e-6:
            if t >= v0 - 1e-6:
                x = self.x_of(t, w)
                cr.set_source_rgba(1, 1, 1, 0.35)
                cr.rectangle(x - 0.5, y + 1, 1, 4)
                cr.fill()
                cr.set_source_rgba(1, 1, 1, 0.55)
                label = fmt_time(t, tenths=step < 1)
                ext = cr.text_extents(label)
                cr.move_to(min(max(self.PAD, x - ext.width / 2), w - self.PAD - ext.width), y + 14)
                cr.show_text(label)
            t += step

    def _hit(self, x, w):
        xs, xe = self.x_of(self.editor.trim_start, self.get_width()), self.x_of(self.editor.trim_end, w)
        if abs(x - (xs - 5)) <= 10:
            return "start"
        if abs(x - (xe + 5)) <= 10:
            return "end"
        return "seek"

    def _motion(self, _c, x, _y):
        self._mx = x
        hit = self._hit(x, self.get_width())
        self.set_cursor(Gdk.Cursor.new_from_name("ew-resize" if hit != "seek" else "pointer"))

    def _begin(self, g, x, _y):
        # Uchwyty są rysowane obok krawędzi zaznaczenia, więc nie ustawiamy cięcia tam, gdzie kliknięto
        # (to przesuwało punkt o ~5 px, czyli ~0,7 s na 3-minutowym klipie), tylko przesuwamy względnie.
        ed = self.editor
        self.drag_target = self._hit(x, self.get_width())
        self._grab_t = {"start": ed.trim_start, "end": ed.trim_end}.get(self.drag_target)
        self._was_paused = bool(ed.mpv.get_flag("pause"))
        ed.mpv.set("pause", True)  # podczas przeciągania stoi; rusza dopiero po puszczeniu myszy
        if self._grab_t is None:
            ed.seek(self.t_of(x, self.get_width()), True)
        else:
            ed.seek(self._grab_t, True)

    def _update(self, g, dx, _dy):
        self._drag(g, dx)

    def _end(self, g, dx, _dy):
        self._drag(g, dx)
        ed = self.editor
        if self.drag_target == "end":  # pokaż końcówkę cięcia zamiast od razu wracać pętlą na początek
            ed.seek(max(ed.trim_start, ed.trim_end - 2), True)
        if self._grab_t is not None or not self._was_paused:
            ed.mpv.set("pause", False)
        self.drag_target = None

    def _drag(self, g, dx):
        ed = self.editor
        if self._grab_t is None:
            ok, sx, _sy = g.get_start_point()
            if ok:
                ed.seek(self.t_of(sx + dx, self.get_width()), True)
            return
        v0, v1 = self.view()
        per_px = (v1 - v0) / max(1, self.get_width() - 2 * self.PAD)
        t = min(ed.duration, max(0.0, self._grab_t + dx * per_px))
        if self.drag_target == "start":
            ed.set_trim(min(t, ed.trim_end - 0.5), ed.trim_end)
            ed.seek(ed.trim_start, True)  # dokładna klatka – podgląd = to, co trafi do pliku
        else:
            ed.set_trim(ed.trim_start, max(t, ed.trim_start + 0.5))
            ed.seek(ed.trim_end, True)


class Waveform(Gtk.DrawingArea):
    def __init__(self, editor, track):
        super().__init__(hexpand=True)
        self.editor, self.track = editor, track
        self.peaks = None
        self.set_content_height(40)
        self.set_draw_func(self._draw)
        click = Gtk.GestureClick()
        click.connect("pressed", lambda _g, _n, x, _y: editor.seek(editor.timeline.t_of(x, self.get_width()), True))
        self.add_controller(click)

    def _render_wave(self, w, h):
        """Przebieg dla bieżącego widoku – max z próbek przypadających na każdy piksel (buforowany)."""
        import cairo
        tl = self.editor.timeline
        v0, v1 = tl.view()
        muted = self.track["muted"] or self.track["volume"] == 0
        key = (w, h, round(v0, 4), round(v1, 4), muted, self.track["volume"], id(self.peaks))
        if getattr(self, "_cache_key", None) == key:
            return self._cache
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
        cr = cairo.Context(surf)
        pad = Timeline.PAD
        n, d = len(self.peaks), self.editor.duration or 1
        gain, mid = min(2.0, self.track["volume"]), h / 2
        cr.set_source_rgba(*((0.95, 0.93, 0.89, 0.13) if muted else (0.81, 0.78, 0.74, 1)))
        width = w - 2 * pad
        for px in range(0, width, 2):
            a0 = v0 + (v1 - v0) * px / width
            a1 = v0 + (v1 - v0) * (px + 2) / width
            i0, i1 = int(a0 / d * n), max(int(a0 / d * n) + 1, int(a1 / d * n))
            seg = self.peaks[max(0, i0):min(n, i1)]
            if not seg:
                continue
            a = max(0.5, min(1.0, max(seg) * gain) * (h / 2 - 2))
            cr.rectangle(pad + px, mid - a, 1.6, 2 * a)
        cr.fill()
        self._cache_key, self._cache = key, surf
        return surf

    def _draw(self, _a, cr, w, h):
        ed, tl = self.editor, self.editor.timeline
        pad = Timeline.PAD
        cr.set_source_rgba(1, 1, 1, 0.04)
        cr.rectangle(pad, 0, w - 2 * pad, h)
        cr.fill()
        if self.peaks:
            cr.set_source_surface(self._render_wave(w, h), 0, 0)
            cr.paint()
        else:
            cr.set_source_rgba(1, 1, 1, 0.3)
            cr.move_to(pad + 8, h / 2 + 4)
            cr.show_text(_("Analiza dźwięku…"))
        cr.rectangle(pad, 0, w - 2 * pad, h)
        cr.clip()
        xs, xe = tl.x_of(ed.trim_start, w), tl.x_of(ed.trim_end, w)
        cr.set_source_rgba(0, 0, 0, 0.55)
        cr.rectangle(pad, 0, xs - pad, h)
        cr.rectangle(xe, 0, (w - pad) - xe, h)
        cr.fill()
        xp = tl.x_of(ed.position, w)
        cr.set_source_rgba(1, 1, 1, 0.85)
        cr.rectangle(xp - 0.75, 0, 1.5, h)
        cr.fill()


class EditorPage(Adw.NavigationPage):
    def __init__(self, window, path: Path):
        super().__init__(title=path.stem, tag="editor")
        self.window, self.path = window, path
        self.meta = media.read_meta(path)
        self.info = cached_probe(path)
        self.duration = self.info["duration"]
        self.position = 0.0
        self.trim_start, self.trim_end = 0.0, self.duration
        self.loop_selection = True
        self._lavfi_pending = False
        self._seek_pending = None

        names = media.track_names(path, self.info)
        shown = [i for i, (_n, mix) in enumerate(names) if not mix] or list(range(len(names)))
        self.tracks = [{"index": i, "name": _(names[i][0]), "volume": 1.0, "muted": False} for i in shown]
        edit = self.meta.get("edit") or {}
        if edit:
            self.trim_start = max(0.0, min(edit.get("start", 0.0), self.duration))
            self.trim_end = min(self.duration, edit.get("end", self.duration)) or self.duration
            saved = {t["index"]: t for t in edit.get("tracks", [])}
            for t in self.tracks:
                if t["index"] in saved:
                    t["volume"] = saved[t["index"]].get("volume", 1.0)
                    t["muted"] = saved[t["index"]].get("muted", False)

        from .mpvgl import MPV, MpvArea
        self.mpv = MPV(vo="libmpv", hwdec="auto-safe", keep_open="yes", hr_seek="yes", idle="yes",
                       osc="no", input_default_bindings="no", input_vo_keyboard="no", audio_display="no",
                       terminal="no", ytdl="no", load_scripts="no",
                       ao="null" if os.environ.get("BACKTAPE_MUTE") else "pipewire,pulse,alsa")
        self.mpv.on_event = self._on_mpv_event
        self.video = MpvArea(self.mpv)
        self.video.set_vexpand(True)
        self.video.set_hexpand(True)
        self.video.set_size_request(-1, 280)
        self.video.connect("unrealize", lambda *_: GLib.idle_add(self._destroy_mpv))

        self._build()
        self.video.when_ready(lambda: (self.mpv.command("loadfile", str(path)), self._update_lavfi()))
        self._tick_id = GLib.timeout_add(40, self._tick)
        self.connect("hidden", self._on_hidden)
        POOL.submit(self._load_strip)
        for t in self.tracks:
            POOL.submit(self._load_wave, t)

    # ---------- budowa interfejsu ----------
    def _build(self):
        tv = Adw.ToolbarView()
        hb = Adw.HeaderBar()
        self.export_btn = Gtk.Button(label=_("Zapisz klip"))
        self.export_btn.add_css_class("suggested-action")
        self.export_btn.connect("clicked", lambda *_: self.open_export())
        hb.pack_end(self.export_btn)
        ext = Gtk.Button(icon_name="folder-open-symbolic", tooltip_text=_("Pokaż w folderze"))
        ext.connect("clicked", lambda *_: Gtk.FileLauncher.new(Gio.File.new_for_path(str(self.path)))
                    .open_containing_folder(self.window, None, None))
        hb.pack_end(ext)
        tv.add_top_bar(hb)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_start=16, margin_end=16,
                       margin_top=8, margin_bottom=16)
        frame = Gtk.Box()
        frame.add_css_class("video-frame")
        frame.set_overflow(Gtk.Overflow.HIDDEN)
        frame.append(self.video)
        root.append(frame)

        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        panel.add_css_class("editor-panel")

        # transport: [odtwarzanie | czas]  ·  [cięcie: początek, zakres, koniec, reset]  ·  [pętla]
        bar = Gtk.CenterBox()
        left = Gtk.Box(spacing=8)
        self.play_btn = Gtk.Button(icon_name="media-playback-pause-symbolic", tooltip_text=_("Odtwórz / pauza (Spacja)"))
        self.play_btn.connect("clicked", lambda *a: self.toggle_play())
        left.append(self.play_btn)
        # najważniejsza liczba w edytorze: w której sekundzie jest głowica
        self.time_label = Gtk.Label(label="0:00.0", width_chars=7, xalign=0)
        self.time_label.add_css_class("playhead-time")
        left.append(self.time_label)
        self.time_total = Gtk.Label(valign=Gtk.Align.BASELINE)
        self.time_total.add_css_class("fog")
        self.time_total.add_css_class("timecode")
        left.append(self.time_total)
        bar.set_start_widget(left)
        trim = Gtk.Box(spacing=8)
        b_in = Gtk.Button(label=_("Początek"), tooltip_text=_("Ustaw początek w miejscu głowicy (I)"))
        b_in.connect("clicked", lambda *a: self.set_trim(min(self.position, self.trim_end - 0.5), self.trim_end))
        trim.append(b_in)
        self.sel_label = Gtk.Label()
        self.sel_label.add_css_class("timecode")
        trim.append(self.sel_label)
        self.sel_dur = Gtk.Label()
        self.sel_dur.add_css_class("duration")
        trim.append(self.sel_dur)
        b_out = Gtk.Button(label=_("Koniec"), tooltip_text=_("Ustaw koniec w miejscu głowicy (O)"))
        b_out.connect("clicked", lambda *a: self.set_trim(self.trim_start, max(self.position, self.trim_start + 0.5)))
        trim.append(b_out)
        b_reset = Gtk.Button(icon_name="edit-undo-symbolic", tooltip_text=_("Przywróć cały klip"))
        b_reset.add_css_class("flat")
        b_reset.connect("clicked", lambda *a: self.set_trim(0.0, self.duration))
        trim.append(b_reset)
        bar.set_center_widget(trim)
        self.loop_btn = Gtk.ToggleButton(icon_name="media-playlist-repeat-symbolic", active=True,
                                         tooltip_text=_("Zapętl zaznaczenie"))
        self.loop_btn.connect("toggled", lambda b: self._set_loop(b.get_active()))
        bar.set_end_widget(self.loop_btn)
        panel.append(bar)

        # siatka: kolumna nagłówków (sterowanie) + oś czasu i przebiegi (wspólna skala)
        grid = Gtk.Grid(column_spacing=10, row_spacing=6)
        head = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, valign=Gtk.Align.CENTER)
        head.set_size_request(250, -1)
        head.append(Gtk.Label(label=_("Wideo"), xalign=0))
        zoomrow = Gtk.Box(spacing=8)
        zoombox = Gtk.Box()
        zoombox.add_css_class("linked")
        for icon, tip, cb in (("zoom-out-symbolic", _("Oddal (−)"), lambda *a: self.timeline.zoom(1.5)),
                              ("zoom-in-symbolic", _("Przybliż (+, kółko myszy)"), lambda *a: self.timeline.zoom(1 / 1.5)),
                              ("zoom-fit-best-symbolic", _("Cała oś (0)"), lambda *a: self.timeline.set_view(0, 1e9))):
            zb = Gtk.Button(icon_name=icon, tooltip_text=tip)
            zb.connect("clicked", cb)
            zoombox.append(zb)
        zoomrow.append(zoombox)
        self.zoom_lbl = Gtk.Label(label=_("cały klip"))
        self.zoom_lbl.add_css_class("dim-label")
        zoomrow.append(self.zoom_lbl)
        head.append(zoomrow)
        grid.attach(head, 0, 0, 1, 1)
        self.timeline = Timeline(self)
        grid.attach(self.timeline, 1, 0, 1, 1)

        self.wave_widgets = []
        if not self.tracks:
            grid.attach(Gtk.Label(label=_("Ten klip nie ma ścieżek audio"), xalign=0), 0, 1, 2, 1)
        for row, t in enumerate(self.tracks, start=1):
            # nagłówek ścieżki: wyciszenie, nazwa i głośność obok siebie
            hdr = Gtk.Box(spacing=6, hexpand=False)  # bez tego kolumna nagłówków zabiera pół szerokości
            mute = Gtk.ToggleButton(active=t["muted"], valign=Gtk.Align.CENTER, tooltip_text=_("Wycisz"))
            mute.add_css_class("flat")
            hdr.append(mute)
            name = Gtk.Label(label=t["name"], xalign=0, ellipsize=3, hexpand=True)
            hdr.append(name)
            scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 200, 5)
            scale.set_value(t["volume"] * 100)
            scale.set_size_request(110, -1)
            scale.set_draw_value(False)
            scale.add_mark(100, Gtk.PositionType.BOTTOM, None)
            scale.set_tooltip_text(f"{int(t['volume'] * 100)}%")
            hdr.append(scale)
            wave = Waveform(self, t)
            widgets = (name, wave, scale)

            def refresh_row(t=t, mute=mute, widgets=widgets):
                off = t["muted"] or t["volume"] == 0
                mute.set_icon_name("audio-volume-muted-symbolic" if off else "audio-volume-high-symbolic")
                for wdg in widgets:
                    if off:
                        wdg.add_css_class("muted-row")
                    else:
                        wdg.remove_css_class("muted-row")
                widgets[1].queue_draw()

            def on_mute(b, t=t, refresh_row=refresh_row):
                t["muted"] = b.get_active()
                refresh_row()
                self._update_lavfi()

            def on_vol(sc, t=t, refresh_row=refresh_row):
                t["volume"] = sc.get_value() / 100
                sc.set_tooltip_text(f"{int(sc.get_value())}%")
                refresh_row()
                self._update_lavfi()

            mute.connect("toggled", on_mute)
            scale.connect("value-changed", on_vol)
            refresh_row()
            grid.attach(hdr, 0, row, 1, 1)
            grid.attach(wave, 1, row, 1, 1)
            self.wave_widgets.append(wave)
        panel.append(grid)
        root.append(panel)

        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroll.set_child(root)
        tv.set_content(scroll)
        self.set_child(tv)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key)
        self.add_controller(keys)
        self._update_labels()

    # ---------- dane w tle ----------
    def _load_strip(self):
        try:
            p = media.filmstrip(self.path, self.duration)
            if p:
                pb = GdkPixbuf.Pixbuf.new_from_file(str(p))
                GLib.idle_add(self._set_strip, pb)
        except Exception:
            pass

    def _set_strip(self, pb):
        self.timeline.strip = pb
        self.timeline.queue_draw()
        return False

    def _load_wave(self, t):
        try:
            peaks = media.waveform(self.path, t["index"], buckets=max(800, int(self.duration * 50)))
        except Exception:
            peaks = []
        GLib.idle_add(self._set_wave, t, peaks)

    def _set_wave(self, t, peaks):
        for w in self.wave_widgets:
            if w.track is t:
                w.peaks = peaks
                w.queue_draw()
        return False

    # ---------- mpv ----------
    def _on_mpv_event(self, ev):
        from .mpvgl import MPV_EVENT_FILE_LOADED
        if ev == MPV_EVENT_FILE_LOADED:
            self._set_loop(self.loop_selection)
            if self.trim_start > 0:
                self.seek(self.trim_start, True)

    def _update_lavfi(self):
        if self._lavfi_pending:
            return
        self._lavfi_pending = True
        GLib.timeout_add(120, self._apply_lavfi)

    def _apply_lavfi(self):
        self._lavfi_pending = False
        if not self.mpv.handle:
            return False
        active = [t for t in self.tracks if not t["muted"] and t["volume"] > 0]
        if not active:
            self.mpv.set("mute", True)
            return False
        self.mpv.set("mute", False)
        parts = [f"[aid{t['index'] + 1}]volume={t['volume']:.3f}[a{n}]" for n, t in enumerate(active)]
        labels = "".join(f"[a{n}]" for n in range(len(active)))
        if len(active) > 1:
            parts.append(f"{labels}amix=inputs={len(active)}:normalize=0:dropout_transition=0[ao]")
        else:
            parts[-1] = parts[-1].replace("[a0]", "[ao]")
        self.mpv.set("lavfi-complex", ";".join(parts))
        return False

    def _set_loop(self, on):
        self.loop_selection = on
        if not self.mpv.handle:
            return
        if on:
            self.mpv.set("ab-loop-a", f"{self.trim_start:.3f}")
            self.mpv.set("ab-loop-b", f"{self.trim_end:.3f}")
        else:
            self.mpv.set("ab-loop-a", "no")
            self.mpv.set("ab-loop-b", "no")

    def seek(self, t, exact=True):
        self.position = t
        if self.mpv.handle:
            self.mpv.command("seek", f"{t:.3f}", "absolute+exact" if exact else "absolute+keyframes")
        self._redraw()

    def toggle_play(self):
        if not self.mpv.handle:
            return
        paused = bool(self.mpv.get_flag("pause"))
        eof = bool(self.mpv.get_flag("eof-reached"))
        if paused and (eof or self.position >= self.trim_end - 0.05 or self.position < self.trim_start - 0.05):
            self.seek(self.trim_start)
        self.mpv.set("pause", not paused)

    def set_trim(self, start, end):
        self.trim_start, self.trim_end = max(0.0, start), min(self.duration, end)
        if self.loop_selection:
            self._set_loop(True)
        self._update_labels()
        self._redraw()

    def _update_labels(self):
        self.sel_label.set_label(f"{fmt_time(self.trim_start)} – {fmt_time(self.trim_end)}")
        self.sel_dur.set_label(f"({fmt_time(self.trim_end - self.trim_start)})")

    def _on_view_changed(self):
        self.zoom_lbl.set_label(self.timeline.zoom_label())
        self._redraw()

    def _redraw(self):
        self.timeline.queue_draw()
        for w in self.wave_widgets:
            w.queue_draw()

    def _tick(self):
        if not self.mpv.handle:
            return False
        pos = self.mpv.get_double("time-pos")
        if pos is not None and self.timeline.drag_target is None:
            self.position = pos
        paused = self.mpv.get_flag("pause")
        tl = self.timeline
        if tl.v1 is not None and not paused and tl.drag_target is None:
            v0, v1 = tl.view()
            if not (v0 <= self.position <= v1):  # przy przybliżeniu oś podąża za odtwarzaniem
                tl.set_view(self.position - (v1 - v0) * 0.1, self.position + (v1 - v0) * 0.9)
        self.play_btn.set_icon_name("media-playback-start-symbolic" if paused else "media-playback-pause-symbolic")
        self.time_label.set_label(fmt_time(self.position))
        self.time_total.set_label(f"/ {fmt_time(self.duration)}")
        self._redraw()
        return True

    def _on_key(self, _c, keyval, _code, state):
        shift = bool(state & Gdk.ModifierType.SHIFT_MASK)
        name = Gdk.keyval_name(keyval) or ""
        if name == "space":
            self.toggle_play()
        elif name in ("i", "I"):
            self.set_trim(min(self.position, self.trim_end - 0.5), self.trim_end)
        elif name in ("o", "O"):
            self.set_trim(self.trim_start, max(self.position, self.trim_start + 0.5))
        elif name == "Left":
            self.seek(max(0, self.position - (5 if shift else 1)))
        elif name == "Right":
            self.seek(min(self.duration, self.position + (5 if shift else 1)))
        elif name == "comma":
            self.mpv.command("frame-back-step")
        elif name == "period":
            self.mpv.command("frame-step")
        elif name in ("plus", "equal", "KP_Add"):
            self.timeline.zoom(1 / 1.5)
        elif name in ("minus", "KP_Subtract"):
            self.timeline.zoom(1.5)
        elif name in ("0", "KP_0"):
            self.timeline.set_view(0, 1e9)
        else:
            return False
        return True

    # ---------- zapis stanu / sprzątanie ----------
    def edit_state(self):
        return {"start": round(self.trim_start, 3), "end": round(self.trim_end, 3),
                "tracks": [{"index": t["index"], "volume": t["volume"], "muted": t["muted"]} for t in self.tracks]}

    def _on_hidden(self, *_):
        if self.path.exists():
            meta = media.read_meta(self.path)
            meta["edit"] = self.edit_state()
            media.write_meta(self.path, meta)
        if self._tick_id:
            GLib.source_remove(self._tick_id)
            self._tick_id = None
        if self.mpv.handle:
            self.mpv.set("pause", True)
            self.mpv.command("stop")

    def _destroy_mpv(self):
        self.mpv.destroy()
        return False

    # ---------- eksport ----------
    def open_export(self):
        self.mpv.set("pause", True)
        ExportDialog(self).present(self.window)


class ExportDialog(Adw.Dialog):
    def __init__(self, editor: EditorPage):
        super().__init__(title=_("Zapisz klip"), content_width=480)
        self.editor = editor
        tv = Adw.ToolbarView()
        tv.add_top_bar(Adw.HeaderBar())
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14, margin_start=18, margin_end=18,
                      margin_top=6, margin_bottom=18)
        group = Adw.PreferencesGroup()
        base = editor.meta.get("title") or editor.path.stem
        self.name = Adw.EntryRow(title=_("Nazwa pliku"), text=f"{base} ({_('edytowany')})")
        group.add(self.name)
        self.audio = Adw.ComboRow(title=_("Dźwięk"), model=Gtk.StringList.new(
            [_("Jedna ścieżka (miks)"), _("Miks i osobne ścieżki")]))
        group.add(self.audio)
        self.mode = Adw.ComboRow(title=_("Cięcie"), model=Gtk.StringList.new(
            [_("Dokładne"), _("Szybkie (bez kodowania)")]))
        group.add(self.mode)
        info = editor.info
        sw, sh = info["width"] or 1920, info["height"] or 1080
        self.heights = [0] + [h for h in (1080, 720) if h < sh]
        labels = [f"{_('Oryginalna')} ({sw}×{sh})"]
        for h in self.heights[1:]:
            w = C.output_size(sw, sh, h)[0]
            labels.append(f"{h}p ({w}×{h})")
        self.res = Adw.ComboRow(title=_("Rozdzielczość"), model=Gtk.StringList.new(labels))
        group.add(self.res)
        for row in (self.audio, self.mode, self.res):
            row.connect("notify::selected", lambda *_: self._update_estimate())
        self.trash = Adw.SwitchRow(title=_("Usuń oryginał"))
        group.add(self.trash)
        box.append(group)
        muted = [t["name"] for t in editor.tracks if t["muted"] or t["volume"] == 0]
        dur = editor.trim_end - editor.trim_start
        summary = _("Fragment {start} – {end} ({dur})").format(
            start=fmt_time(editor.trim_start), end=fmt_time(editor.trim_end), dur=fmt_time(dur))
        if muted:
            summary += "\n" + _("Wyciszone: {names}").format(names=", ".join(muted))
        lab = Gtk.Label(label=summary, xalign=0, wrap=True)
        lab.add_css_class("dim-label")
        box.append(lab)
        self.estimate = Gtk.Label(xalign=0)
        self.estimate.add_css_class("dim-label")
        box.append(self.estimate)
        self._update_estimate()
        self.progress = Gtk.ProgressBar(visible=False, show_text=True)
        box.append(self.progress)
        self.btn = Gtk.Button(label=_("Zapisz"))
        self.btn.add_css_class("suggested-action")
        self.btn.set_halign(Gtk.Align.END)
        self.btn.connect("clicked", self._go)
        box.append(self.btn)
        tv.set_content(box)
        self.set_child(tv)

    def _target(self):
        """(wysokość, kbps obrazu) dla wybranych opcji – nie więcej niż ma źródło."""
        info = self.editor.info
        h = self.heights[self.res.get_selected()]
        sw, sh = info["width"] or 1920, info["height"] or 1080
        ow, oh = C.output_size(sw, sh, h) if h else (sw, sh)
        cap = C.video_kbps(ow, oh, info.get("fps") or 60, "high")
        src = info.get("video_kbps") or cap
        if h:
            src = int(src * (ow * oh) / (sw * sh) ** 1.0 * 1.15)
        return h, max(2000, min(cap, src))

    def _update_estimate(self):
        precise = self.mode.get_selected() == 0
        self.res.set_sensitive(precise)
        ed = self.editor
        dur = ed.trim_end - ed.trim_start
        if precise:
            _h, vk = self._target()
        else:
            vk = ed.info.get("video_kbps") or 10000
        n_audio = 1 if self.audio.get_selected() == 0 else 1 + len(
            [t for t in ed.tracks if not t["muted"] and t["volume"] > 0])
        mb = (vk + 160 * n_audio) * dur / 8 / 1000
        self.estimate.set_label(_("Około {mb} MB").format(mb=f"{mb:.0f}"))

    def _go(self, _b):
        ed = self.editor
        name = media.safe_filename(self.name.get_text())
        dst = ed.path.with_name(name + ".mp4")
        n = 2
        while dst.exists():
            dst = ed.path.with_name(f"{name} ({n}).mp4")
            n += 1
        mix = self.audio.get_selected() == 0
        precise = self.mode.get_selected() == 0
        trash = self.trash.get_active()
        tracks = copy.deepcopy(ed.tracks)
        start, end = ed.trim_start, ed.trim_end
        height, vkbps = self._target()
        self.btn.set_sensitive(False)
        self.set_can_close(False)
        self.progress.set_visible(True)
        self.progress.set_text(_("Zapisywanie…"))
        tmp = dst.with_name("." + dst.name + ".part.mp4")

        def progress(f):
            GLib.idle_add(lambda: (self.progress.set_fraction(f),
                                   self.progress.set_text(f"{int(f * 100)}%"), False)[2])

        def work():
            ok, err = False, ""
            for enc in (("h264_nvenc", "libx264") if precise else ("copy",)):
                cmd = media.build_export_cmd(ed.path, tmp, start, end, tracks, mix=mix, precise=precise,
                                             encoder=enc, video_kbps=vkbps, height=height)
                ok, err = media.run_export(cmd, end - start, progress)
                if ok:
                    break
            GLib.idle_add(done, ok, err)

        def done(ok, err):
            self.set_can_close(True)
            if not ok:
                tmp.unlink(missing_ok=True)
                self.btn.set_sensitive(True)
                self.progress.set_text(_("Błąd zapisu"))
                ed.window.toast(_("Błąd eksportu: {err}").format(err=err[-200:]))
                return False
            tmp.rename(dst)
            active = [t for t in tracks if not t["muted"] and t["volume"] > 0]
            new_tracks = [{"name": _("Miks"), "mix": True}]
            if not mix:
                new_tracks += [{"name": t["name"], "mix": False} for t in active]
            media.write_meta(dst, {"game": ed.meta.get("game"), "created": datetime.now().isoformat(timespec="seconds"),
                                   "tracks": new_tracks, "edited_from": ed.path.name})
            if trash:
                trash_clip(ed.path)
            self.close()
            ed.window.toast(_("Zapisano {name}").format(name=dst.name))
            if trash:
                ed.window.nav.pop()
            ed.window.gallery.refresh()
            return False

        threading.Thread(target=work, daemon=True).start()


# =====================================================================
#  USTAWIENIA
# =====================================================================

SOURCE_LABELS = {
    C.SRC_GAME: "Dźwięk gry",
    C.SRC_REST: "Pozostałe aplikacje",
    "default_output": "Całe wyjście audio",
    "default_input": "Mikrofon",
}


class SettingsPage(Gtk.Box):
    FPS = [30, 60, 90, 120, 144, 165]
    HEIGHTS = [(0, "Natywna"), (1440, "1440p"), (1080, "1080p"), (900, "900p"), (720, "720p")]
    BUFFERS = [(30, "30 s"), (60, "1 min"), (120, "2 min"), (180, "3 min"), (300, "5 min"), (600, "10 min")]
    QUALITIES = ["low", "medium", "high", "very_high", "ultra"]

    def _page(self, name, title, with_headline=True):
        page = Adw.PreferencesPage()
        headline = None
        if with_headline:
            top = Adw.PreferencesGroup()
            headline = Gtk.Label(xalign=0, wrap=True, max_width_chars=48)
            headline.add_css_class("headline")
            top.add(headline)
            page.add(top)
        self.pages.add_titled(page, name, title)
        return page, headline

    def __init__(self, window):
        super().__init__()
        self.window = window
        self.cfg = copy.deepcopy(window.cfg)
        self.pages = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, hexpand=True)
        nav = Gtk.StackSidebar(stack=self.pages)
        nav.set_size_request(210, -1)
        nav.add_css_class("settings-nav")
        self.append(nav)
        self.append(self.pages)
        p_rec, self.h_rec = self._page("rec", _("Nagrywanie"))
        p_save, self.h_save = self._page("save", _("Zapisywanie"))
        p_audio, self.h_audio = self._page("audio", _("Ścieżki audio"))
        p_gen, _h = self._page("general", _("Ogólne"), with_headline=False)
        self.apps = set()
        self.devices = []
        self.sizes = {}
        self.expanded = set()
        self._loading = True

        g0 = Adw.PreferencesGroup()
        self.lang = Adw.ComboRow(title=_("Język"), model=Gtk.StringList.new(["Polski", "English"]))
        g0.add(self.lang)
        p_gen.add(g0)

        # najczęściej zmieniane na wierzchu, reszta zwinięta w "Zaawansowane"
        g = Adw.PreferencesGroup()
        self.buffer = Adw.ComboRow(title=_("Długość klipu"), model=Gtk.StringList.new([n for _s, n in self.BUFFERS]))
        g.add(self.buffer)
        self.res = Adw.ComboRow(title=_("Rozdzielczość"), model=Gtk.StringList.new([_(n) for _h, n in self.HEIGHTS]))
        g.add(self.res)
        self.fps = Adw.ComboRow(title=_("Klatki na sekundę"), model=Gtk.StringList.new([f"{f} FPS" for f in self.FPS]))
        g.add(self.fps)
        self.quality = Adw.ComboRow(title=_("Jakość"), model=Gtk.StringList.new([_(C.QUALITY_LABELS[q]) for q in self.QUALITIES]))
        g.add(self.quality)
        adv = Adw.ExpanderRow(title=_("Zaawansowane"))
        self.capture = Adw.ComboRow(title=_("Źródło obrazu"))
        self.qmode = Adw.ComboRow(title=_("Tryb jakości"), model=Gtk.StringList.new([_("Stały bitrate"), _("Stała jakość")]))
        self.codec = Adw.ComboRow(title=_("Kodek"), model=Gtk.StringList.new(["H.264", "HEVC"]))
        self.storage = Adw.ComboRow(title=_("Bufor"), model=Gtk.StringList.new(["RAM", _("Dysk")]))
        self.cursor = Adw.SwitchRow(title=_("Nagrywaj kursor"))
        self.offset = Adw.SpinRow.new_with_range(-500, 500, 5)
        self.offset.set_title(_("Przesunięcie dźwięku (ms)"))
        for row in (self.capture, self.qmode, self.codec, self.storage, self.cursor, self.offset):
            adv.add_row(row)
        g.add(adv)
        p_rec.add(g)

        # --- skrót i powiadomienia ---
        g2 = Adw.PreferencesGroup()
        hk = Adw.ActionRow(title=_("Skrót"))
        self.hotkey_lbl = Gtk.ShortcutLabel(accelerator=accelerator(self.cfg), valign=Gtk.Align.CENTER)
        hk.add_suffix(self.hotkey_lbl)
        hb = Gtk.Button(label=_("Zmień…"), valign=Gtk.Align.CENTER)
        hb.connect("clicked", self._record_hotkey)
        hk.add_suffix(hb)
        g2.add(hk)
        self.sound = Adw.SwitchRow(title=_("Dźwięk przy zapisie"))
        g2.add(self.sound)
        self.notif = Adw.SwitchRow(title=_("Powiadomienie"))
        g2.add(self.notif)
        self.folder = Adw.ActionRow(title=_("Folder klipów"))
        fb = Gtk.Button(label=_("Zmień…"), valign=Gtk.Align.CENTER)
        fb.connect("clicked", self._choose_folder)
        self.folder.add_suffix(fb)
        g2.add(self.folder)
        p_save.add(g2)

        # --- ścieżki audio ---
        g3 = Adw.PreferencesGroup()
        self.mix = Adw.SwitchRow(title=_("Ścieżka z pełnym miksem"))
        g3.add(self.mix)
        self.auto_game = Adw.SwitchRow(title=_("Osobna ścieżka gry"))
        g3.add(self.auto_game)
        p_audio.add(g3)
        g3b = Adw.PreferencesGroup(title=_("Ścieżki"))
        refresh = Gtk.Button(icon_name="view-refresh-symbolic", valign=Gtk.Align.CENTER,
                             tooltip_text=_("Odśwież listę aplikacji"))
        refresh.add_css_class("flat")
        refresh.connect("clicked", lambda *a: self._load_audio_sources())
        g3b.set_header_suffix(refresh)
        self.track_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        g3b.add(self.track_list)
        add = Gtk.Button(label=_("Dodaj ścieżkę"), margin_top=12, halign=Gtk.Align.START)
        add.connect("clicked", self._add_track)
        g3b.add(add)
        p_audio.add(g3b)

        # --- usługa ---
        g4 = Adw.PreferencesGroup(title=_("Usługa"))
        self.autostart = Adw.SwitchRow(title=_("Uruchamiaj po zalogowaniu"))
        g4.add(self.autostart)
        logrow = Adw.ActionRow(title=_("Log nagrywania"))
        lb = Gtk.Button(icon_name="text-x-generic-symbolic", valign=Gtk.Align.CENTER)
        lb.connect("clicked", lambda *_: Gtk.FileLauncher.new(
            Gio.File.new_for_path(str(C.STATE_DIR / "gpu-screen-recorder.log"))).launch(self.window, None, None))
        logrow.add_suffix(lb)
        g4.add(logrow)
        p_gen.add(g4)

        self._fill()
        for w, sig in ((self.capture, "notify::selected"), (self.res, "notify::selected"), (self.fps, "notify::selected"),
                       (self.quality, "notify::selected"), (self.qmode, "notify::selected"), (self.codec, "notify::selected"),
                       (self.buffer, "notify::selected"), (self.storage, "notify::selected"), (self.cursor, "notify::active"),
                       (self.offset, "notify::value"),
                       (self.sound, "notify::active"),
                       (self.notif, "notify::active"), (self.mix, "notify::active"), (self.auto_game, "notify::active")):
            w.connect(sig, self._changed)
        self.autostart.connect("notify::active", self._on_autostart)
        self.lang.connect("notify::selected", self._on_language)
        self._loading = False
        self._load_audio_sources()
        POOL.submit(self._load_capture)

    # ---------- wypełnianie ----------
    def _fill(self):
        c = self.cfg
        self.lang.set_selected(1 if c["language"] == "en" else 0)
        self._capture_items = [("screen", _("Pierwszy monitor")), ("portal", _("Portal (okno lub ekran)"))]
        self.capture.set_model(Gtk.StringList.new([n for _k, n in self._capture_items]))
        self._select_capture()
        self.res.set_selected(next((i for i, (h, _n) in enumerate(self.HEIGHTS) if h == c["max_height"]), 0))
        self.fps.set_selected(self.FPS.index(c["fps"]) if c["fps"] in self.FPS else 1)
        self.quality.set_selected(self.QUALITIES.index(c["quality"]) if c["quality"] in self.QUALITIES else 2)
        self.qmode.set_selected(0 if c["quality_mode"] == "cbr" else 1)
        self.codec.set_selected(1 if c["codec"] == "hevc" else 0)
        self.buffer.set_selected(next((i for i, (s, _n) in enumerate(self.BUFFERS) if s == c["replay_seconds"]), 3))
        self.storage.set_selected(1 if c["replay_storage"] == "disk" else 0)
        self.cursor.set_active(c["cursor"])
        self.offset.set_value(c["audio_offset_ms"])
        self.hotkey_lbl.set_accelerator(accelerator(c))
        self.sound.set_active(c["sound_on_save"])
        self.notif.set_active(c["notify_on_save"])
        self.folder.set_subtitle(c["output_dir"])
        self.mix.set_active(c["mix_track"])
        self.auto_game.set_active(c["auto_game_track"])
        if systemd_user():
            enabled = subprocess.run(["systemctl", "--user", "is-enabled", "backtape.service"],
                                     capture_output=True, text=True).stdout.strip() == "enabled"
        else:
            enabled = AUTOSTART.exists()
        self.autostart.set_active(enabled)
        self._update_estimate()
        self._build_tracks()

    def _select_capture(self):
        cur = self.cfg["capture"]
        if cur not in [k for k, _n in self._capture_items]:
            self._capture_items.append((cur, cur))
            self.capture.set_model(Gtk.StringList.new([n for _k, n in self._capture_items]))
        self.capture.set_selected([k for k, _n in self._capture_items].index(cur))

    def _load_capture(self):
        from .daemon import capture_sizes
        sizes = capture_sizes()
        GLib.idle_add(self._set_capture, sizes)

    def _set_capture(self, sizes):
        self.sizes = sizes
        was = self._loading
        self._loading = True
        self._capture_items = [(k, f"Monitor {k} ({w}×{h})") for k, (w, h) in sizes.items()]
        self._capture_items += [("screen", _("Pierwszy monitor")), ("portal", _("Portal (okno lub ekran)"))]
        self.capture.set_model(Gtk.StringList.new([n for _k, n in self._capture_items]))
        self._select_capture()
        self._loading = was
        self._update_estimate()
        return False

    def _native(self):
        cap = self.cfg["capture"]
        if cap in self.sizes:
            return self.sizes[cap]
        return next(iter(self.sizes.values()), (1920, 1080))

    def _update_estimate(self):
        w, h = self._native()
        ow, oh = C.output_size(w, h, self.cfg["max_height"])
        mbps = C.bitrate_kbps(self.cfg, w, h) / 1000
        per_min = f"{C.mb_per_minute(self.cfg, w, h):.0f}"
        if self.cfg["quality_mode"] == "cbr":
            self.quality.set_subtitle(_("{w}×{h}, {mbps} Mb/s, {per_min} MB/min").format(
                w=ow, h=oh, mbps=f"{mbps:.1f}", per_min=per_min))
        else:
            self.quality.set_subtitle(_("{w}×{h}, około {per_min} MB/min").format(w=ow, h=oh, per_min=per_min))
        self._update_headlines()

    def _update_headlines(self):
        """Każda strona zaczyna się zdaniem: co te ustawienia faktycznie dają."""
        c = self.cfg
        w, h = C.output_size(*self._native(), c["max_height"])
        mb = C.buffer_estimate_mb(c, *self._native())
        self.h_rec.set_label(_("Klip {dur} w {w}×{h}, {fps} kl./s zajmie około {mb} MB.").format(
            dur=C.fmt_duration(c["replay_seconds"]), w=w, h=h, fps=c["fps"], mb=mb))
        folder = c["output_dir"].replace(str(Path.home()), "~", 1)
        self.h_save.set_label(_("{hotkey} zapisuje ostatnie {dur} do {folder}.").format(
            hotkey=C.hotkey_label(c), dur=C.fmt_duration(c["replay_seconds"]), folder=folder))
        self.h_audio.set_label(_("Nagrywane ścieżki: {n}.").format(n=len(c["tracks"]) + (1 if c["mix_track"] else 0)))

    def _load_audio_sources(self):
        def work():
            apps, devices = set(), []
            try:
                out = subprocess.run(["gpu-screen-recorder", "--list-application-audio"],
                                     capture_output=True, text=True, timeout=10).stdout
                apps = {line.strip() for line in out.splitlines() if line.strip()}
                out = subprocess.run(["gpu-screen-recorder", "--list-audio-devices"],
                                     capture_output=True, text=True, timeout=10).stdout
                for line in out.splitlines():
                    if "|" in line:
                        dev, desc = line.split("|", 1)
                        if dev not in ("default_output", "default_input"):
                            devices.append((dev, desc))
            except Exception:
                pass
            GLib.idle_add(done, apps, devices)

        def done(apps, devices):
            self.apps |= apps
            self.devices = devices
            self._build_tracks()
            return False

        threading.Thread(target=work, daemon=True).start()

    # ---------- ścieżki ----------
    def _build_tracks(self):
        while (child := self.track_list.get_first_child()) is not None:
            self.track_list.remove(child)
        cfg_apps = {s[4:] for t in self.cfg["tracks"] for s in t["sources"] if s.startswith("app:")}
        all_apps = sorted(self.apps | cfg_apps, key=str.lower)
        options = [C.SRC_GAME, C.SRC_REST, "default_output", "default_input"]
        options += [f"app:{a}" for a in all_apps]
        for idx, t in enumerate(self.cfg["tracks"]):
            # urządzenia (monitory wyjść, wejścia) rzadko się przypisuje – widać tylko te już wybrane
            devices = [x for x in t["sources"] if x.startswith("device:")]
            block = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            block.add_css_class("track-block")
            head = Gtk.Box(spacing=4)
            # etykieta edytowana po kliknięciu – zwykłe pole tekstowe ucinało nazwę przy innej skali ekranu
            name = Gtk.EditableLabel(text=t["name"] or _("Ścieżka {n}").format(n=idx + 1), hexpand=True,
                                     tooltip_text=_("Nazwa ścieżki"))
            name.add_css_class("track-name")
            name.connect("notify::text", lambda e, _p, t=t: (t.__setitem__("name", e.get_text()), self._changed()))
            head.append(name)
            for icon, tip, cb in (("go-up-symbolic", _("Przesuń wyżej"), lambda b, i=idx: self._move_track(b, i, -1)),
                                  ("go-down-symbolic", _("Przesuń niżej"), lambda b, i=idx: self._move_track(b, i, 1)),
                                  ("user-trash-symbolic", _("Usuń ścieżkę"), lambda b, i=idx: self._remove_track(b, i))):
                b = Gtk.Button(icon_name=icon, tooltip_text=tip, valign=Gtk.Align.CENTER)
                b.add_css_class("flat")
                b.connect("clicked", cb)
                head.append(b)
            block.append(head)
            flow = (Adw.WrapBox(child_spacing=6, line_spacing=6) if hasattr(Adw, "WrapBox")
                    else Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, column_spacing=6, row_spacing=6))
            for src in options + devices:
                if src in SOURCE_LABELS:
                    title = _(SOURCE_LABELS[src])
                elif src.startswith("app:"):
                    title = src[4:]
                else:
                    title = dict(self.devices).get(src[7:], src[7:])
                tb = Gtk.ToggleButton(label=title, active=src in t["sources"])
                tb.add_css_class("source")
                tb.connect("toggled", self._toggle_source, t, src)
                flow.append(tb)
            add_app = Gtk.Entry(placeholder_text=_("Dodaj aplikację"), width_chars=14)
            add_app.connect("activate", self._add_app, t)
            flow.append(add_app)
            block.append(flow)
            self.track_list.append(block)
        self._update_headlines()

    def _summary(self, t):
        parts = []
        for s in t["sources"]:
            if s in SOURCE_LABELS:
                parts.append(_(SOURCE_LABELS[s]))
            elif s.startswith("app:"):
                parts.append(s[4:])
            elif s.startswith("device:"):
                parts.append(dict(self.devices).get(s[7:], s[7:]))
        return GLib.markup_escape_text(", ".join(parts) or _("Brak źródeł"))

    def _toggle_source(self, btn, t, src):
        if btn.get_active() and src not in t["sources"]:
            t["sources"].append(src)
        elif not btn.get_active() and src in t["sources"]:
            t["sources"].remove(src)
        self._changed()

    def _add_app(self, entry, t):
        name = entry.get_text().strip()
        if name and f"app:{name}" not in t["sources"]:
            t["sources"].append(f"app:{name}")
            self.apps.add(name)
            self._build_tracks()
            self._changed()

    def _add_track(self, _b):
        self.cfg["tracks"].append({"name": _("Ścieżka {n}").format(n=len(self.cfg["tracks"]) + 1), "sources": []})
        self.expanded = {len(self.cfg["tracks"]) - 1}
        self._build_tracks()
        self._changed()

    def _remove_track(self, _b, idx):
        del self.cfg["tracks"][idx]
        self.expanded = set()
        self._build_tracks()
        self._changed()

    def _move_track(self, _b, idx, delta):
        j = idx + delta
        tr = self.cfg["tracks"]
        if 0 <= j < len(tr):
            tr[idx], tr[j] = tr[j], tr[idx]
            self.expanded = {j}
            self._build_tracks()
            self._changed()

    # ---------- zmiany ----------
    def _choose_folder(self, _b):
        dlg = Gtk.FileDialog(title=_("Wybierz folder"))
        dlg.set_initial_folder(Gio.File.new_for_path(str(Path(self.cfg["output_dir"]).expanduser())))

        def done(d, res):
            try:
                f = d.select_folder_finish(res)
            except GLib.Error:
                return
            self.cfg["output_dir"] = f.get_path()
            self.folder.set_subtitle(self.cfg["output_dir"])
            self._changed()

        dlg.select_folder(self.window, None, done)

    def _changed(self, *_):
        if self._loading:
            return
        c = self.cfg
        c["capture"] = self._capture_items[self.capture.get_selected()][0]
        c["max_height"] = self.HEIGHTS[self.res.get_selected()][0]
        c["fps"] = self.FPS[self.fps.get_selected()]
        c["quality"] = self.QUALITIES[self.quality.get_selected()]
        c["quality_mode"] = "cbr" if self.qmode.get_selected() == 0 else "qp"
        c["codec"] = "hevc" if self.codec.get_selected() == 1 else "h264"
        c["replay_seconds"] = self.BUFFERS[self.buffer.get_selected()][0]
        c["replay_storage"] = "disk" if self.storage.get_selected() == 1 else "ram"
        c["cursor"] = self.cursor.get_active()
        c["audio_offset_ms"] = int(self.offset.get_value())
        c["sound_on_save"] = self.sound.get_active()
        c["notify_on_save"] = self.notif.get_active()
        c["mix_track"] = self.mix.get_active()
        c["auto_game_track"] = self.auto_game.get_active()
        self._update_estimate()
        self.window.set_dirty(c != self.window.cfg)

    def _record_hotkey(self, _b):
        """Skrót ustawia się naciśnięciem klawiszy – obsługiwane są tylko klawisze z hotkey.KEYS."""
        dlg = Adw.AlertDialog(heading=_("Naciśnij nowy skrót"))
        dlg.add_response("cancel", _("Anuluj"))
        masks = (("ctrl", Gdk.ModifierType.CONTROL_MASK), ("alt", Gdk.ModifierType.ALT_MASK),
                 ("shift", Gdk.ModifierType.SHIFT_MASK), ("super", Gdk.ModifierType.SUPER_MASK))
        names = {v: k for k, v in _GDK_KEYS.items()}

        def pressed(_c, keyval, _code, state):
            name = Gdk.keyval_name(keyval) or ""
            if name == "Escape" or name.endswith(("_L", "_R")):  # sam modyfikator – czekamy na klawisz
                return False
            key = names.get(name, name)
            if key not in KEYS:
                dlg.set_body(_("Ten klawisz nie jest obsługiwany. Użyj F1–F12, Insert, Home, End, "
                               "Page Up, Page Down, Delete, Pause albo Print Screen."))
                return True
            self.cfg["hotkey_mods"] = [m for m, mask in masks if state & mask]
            self.cfg["hotkey_key"] = key
            self.hotkey_lbl.set_accelerator(accelerator(self.cfg))
            dlg.close()
            self._changed()
            return True

        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", pressed)
        dlg.add_controller(keys)
        dlg.present(self.window)

    def _on_language(self, row, _p):
        if self._loading:
            return
        lang = "en" if row.get_selected() == 1 else "pl"
        if lang != self.cfg["language"]:
            self.cfg["language"] = lang
            translate_track_names(self.cfg["tracks"], lang)
            self._build_tracks()
            self.window.set_dirty(self.cfg != self.window.cfg)
            self.window.toast(_("Zmiana języka działa po ponownym uruchomieniu aplikacji"))

    def _on_autostart(self, row, _p):
        if self._loading:
            return
        if systemd_user():
            subprocess.Popen(["systemctl", "--user", "enable" if row.get_active() else "disable", "backtape.service"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            set_xdg_autostart(row.get_active())
            if row.get_active() and service_request("status") is None:
                start_service()

    def apply(self):
        old_dir = self.window.cfg["output_dir"]
        C.save(self.cfg)
        self.window.cfg = copy.deepcopy(self.cfg)
        self.window.set_dirty(False)
        if service_request("reload") is None:
            start_service()
        if old_dir != self.cfg["output_dir"]:
            self.window.gallery.monitor = None
        self.window.gallery.refresh()
        self.window.toast(_("Zapisano ustawienia"))

    def revert(self):
        self.cfg = copy.deepcopy(self.window.cfg)
        self._loading = True
        self._fill()
        self._loading = False
        self.window.set_dirty(False)


# =====================================================================
#  OKNO
# =====================================================================

class MainWindow(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title=C.APP_NAME, default_width=1280, default_height=860)
        self.set_size_request(760, 560)
        self.cfg = C.load()
        self.toasts = Adw.ToastOverlay()
        self.nav = Adw.NavigationView()
        self.toasts.set_child(self.nav)
        self.set_content(self.toasts)

        tv = Adw.ToolbarView()
        hb = Adw.HeaderBar()
        brand = Gtk.Box(spacing=8, margin_start=4)
        brand.append(Gtk.Image(icon_name="backtape", pixel_size=24))  # logo z motywu ikon (instaluje install.sh)
        name = Gtk.Label(label=C.APP_NAME)
        name.add_css_class("heading")
        brand.append(name)
        hb.pack_start(brand)
        self.stack = Adw.ViewStack()
        switcher = Adw.ViewSwitcher(stack=self.stack, policy=Adw.ViewSwitcherPolicy.WIDE)
        hb.set_title_widget(switcher)
        tv.add_top_bar(hb)
        self.banner = Adw.Banner(title=_("Niezapisane zmiany"), button_label=_("Zastosuj"))
        self.banner.connect("button-clicked", lambda *_: self.settings.apply())
        tv.add_top_bar(self.banner)

        self.gallery = GalleryPage(self)
        self.settings = SettingsPage(self)
        self.stack.add_titled_with_icon(self.gallery, "gallery", _("Galeria"), "view-grid-symbolic")
        self.stack.add_titled_with_icon(self.settings, "settings", _("Ustawienia"), "emblem-system-symbolic")
        tv.set_content(self.stack)
        self.nav.add(Adw.NavigationPage(child=tv, title=C.APP_NAME, tag="home"))

    def set_dirty(self, dirty):
        self.banner.set_revealed(dirty)

    def toast(self, text):
        self.toasts.add_toast(Adw.Toast(title=GLib.markup_escape_text(text), timeout=4))

    def do_map(self):
        Adw.ApplicationWindow.do_map(self)
        GLib.idle_add(lambda: (self.set_focus(None), False)[1])  # bez automatycznego fokusu na wyszukiwarce

    def open_editor(self, path: Path):
        try:
            page = EditorPage(self, path)
        except Exception as e:
            import traceback
            traceback.print_exc()
            self.toast(_("Nie udało się otworzyć edytora: {err}").format(err=e))
            return
        self.nav.push(page)
        page.video.grab_focus()


class App(Adw.Application):
    def __init__(self):
        flags = Gio.ApplicationFlags.HANDLES_OPEN
        if os.environ.get("BACKTAPE_SNAPSHOT"):  # tryb testowy nie łączy się z działającą instancją
            flags |= Gio.ApplicationFlags.NON_UNIQUE
        super().__init__(application_id=APP_ID, flags=flags)
        self.win = None

    def do_startup(self):
        Adw.Application.do_startup(self)
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        prov = Gtk.CssProvider()
        prov.load_from_string(CSS)
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), prov,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    def do_activate(self):
        if not self.win:
            self.win = MainWindow(self)
            snap = os.environ.get("BACKTAPE_SNAPSHOT")  # tryb testowy: zrzut okna do PNG i wyjście
            if snap:
                GLib.timeout_add(int(os.environ.get("BACKTAPE_SNAPSHOT_MS", "6000")), self._snapshot, snap)
        self.win.present()

    def _snapshot(self, path):
        win = self.win
        snap = Gtk.Snapshot()
        Gtk.WidgetPaintable.new(win).snapshot(snap, win.get_width(), win.get_height())
        node = snap.to_node()
        if node:
            win.get_native().get_renderer().render_texture(node, None).save_to_png(path)
        page = os.environ.get("BACKTAPE_SNAPSHOT_THEN")
        if page == "settings" and self.win.stack.get_visible_child_name() != "settings":
            self.win.stack.set_visible_child_name("settings")
            os.environ["BACKTAPE_SNAPSHOT_THEN"] = ""
            GLib.timeout_add(1500, self._snapshot, path.replace(".png", "-settings.png"))
            return False
        self.quit()
        return False

    def do_open(self, files, _n, _hint):
        self.do_activate()
        if files:
            self.win.open_editor(Path(files[0].get_path()))


def main():
    if not shutil.which("gpu-screen-recorder"):
        print("Uwaga: brak gpu-screen-recorder (sudo pacman -S gpu-screen-recorder)")
    set_language(C.load()["language"])
    App().run(sys.argv)


if __name__ == "__main__":
    main()
