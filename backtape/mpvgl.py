"""Minimalne powiązanie libmpv (ctypes) + widżet GTK4 renderujący wideo przez OpenGL."""
import ctypes
import ctypes.util
import locale

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

_lib = ctypes.CDLL(ctypes.util.find_library("mpv") or "libmpv.so.2")
_egl = ctypes.CDLL("libEGL.so.1")

MPV_FORMAT_STRING = 1
MPV_FORMAT_FLAG = 3
MPV_FORMAT_INT64 = 4
MPV_FORMAT_DOUBLE = 5

MPV_EVENT_NONE = 0
MPV_EVENT_SHUTDOWN = 1
MPV_EVENT_END_FILE = 7
MPV_EVENT_FILE_LOADED = 8
MPV_EVENT_PROPERTY_CHANGE = 22

MPV_RENDER_PARAM_API_TYPE = 1
MPV_RENDER_PARAM_OPENGL_INIT_PARAMS = 2
MPV_RENDER_PARAM_OPENGL_FBO = 3
MPV_RENDER_PARAM_FLIP_Y = 4
MPV_RENDER_PARAM_BLOCK_FOR_TARGET_TIME = 12

GL_VIEWPORT = 0x0BA2
GL_DRAW_FRAMEBUFFER_BINDING = 0x8CA6


class _Event(ctypes.Structure):
    _fields_ = [("event_id", ctypes.c_int), ("error", ctypes.c_int),
                ("reply_userdata", ctypes.c_uint64), ("data", ctypes.c_void_p)]


class _EventProperty(ctypes.Structure):
    _fields_ = [("name", ctypes.c_char_p), ("format", ctypes.c_int), ("data", ctypes.c_void_p)]


class _RenderParam(ctypes.Structure):
    _fields_ = [("type", ctypes.c_int), ("data", ctypes.c_void_p)]


_GetProcAddr = ctypes.CFUNCTYPE(ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p)


class _GLInitParams(ctypes.Structure):
    _fields_ = [("get_proc_address", _GetProcAddr), ("get_proc_address_ctx", ctypes.c_void_p)]


class _FBO(ctypes.Structure):
    _fields_ = [("fbo", ctypes.c_int), ("w", ctypes.c_int), ("h", ctypes.c_int),
                ("internal_format", ctypes.c_int)]


_UpdateCb = ctypes.CFUNCTYPE(None, ctypes.c_void_p)

_lib.mpv_create.restype = ctypes.c_void_p
_lib.mpv_initialize.argtypes = [ctypes.c_void_p]
_lib.mpv_set_option_string.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p]
_lib.mpv_set_property_string.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p]
_lib.mpv_set_property.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p]
_lib.mpv_get_property.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_void_p]
_lib.mpv_command.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_char_p)]
_lib.mpv_command_async.argtypes = [ctypes.c_void_p, ctypes.c_uint64, ctypes.POINTER(ctypes.c_char_p)]
_lib.mpv_set_property_async.argtypes = [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_char_p, ctypes.c_int,
                                        ctypes.c_void_p]
_lib.mpv_observe_property.argtypes = [ctypes.c_void_p, ctypes.c_uint64, ctypes.c_char_p, ctypes.c_int]
_lib.mpv_wait_event.argtypes = [ctypes.c_void_p, ctypes.c_double]
_lib.mpv_wait_event.restype = ctypes.POINTER(_Event)
_lib.mpv_set_wakeup_callback.argtypes = [ctypes.c_void_p, _UpdateCb, ctypes.c_void_p]
_lib.mpv_terminate_destroy.argtypes = [ctypes.c_void_p]
_lib.mpv_free.argtypes = [ctypes.c_void_p]
_lib.mpv_render_context_create.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p,
                                           ctypes.POINTER(_RenderParam)]
_lib.mpv_render_context_set_update_callback.argtypes = [ctypes.c_void_p, _UpdateCb, ctypes.c_void_p]
_lib.mpv_render_context_render.argtypes = [ctypes.c_void_p, ctypes.POINTER(_RenderParam)]
_lib.mpv_render_context_free.argtypes = [ctypes.c_void_p]
_egl.eglGetProcAddress.argtypes = [ctypes.c_char_p]
_egl.eglGetProcAddress.restype = ctypes.c_void_p


@_GetProcAddr
def _get_proc_address(_ctx, name):
    return _egl.eglGetProcAddress(name)


_glGetIntegerv = None


def _gl_get_int(pname, count=1):
    global _glGetIntegerv
    if _glGetIntegerv is None:
        addr = _egl.eglGetProcAddress(b"glGetIntegerv")
        _glGetIntegerv = ctypes.CFUNCTYPE(None, ctypes.c_uint, ctypes.POINTER(ctypes.c_int))(addr)
    buf = (ctypes.c_int * count)()
    _glGetIntegerv(pname, buf)
    return list(buf)


class MPV:
    """Uchwyt mpv sterowany WYŁĄCZNIE asynchronicznie.

    Wątek GTK jest jednocześnie wątkiem renderującym, a rdzeń mpv potrafi czekać na renderer
    (np. przy starcie dekodowania sprzętowego). Synchroniczne mpv_command/mpv_get_property
    wołane z wątku GTK prowadzą wtedy do zakleszczenia, więc komendy idą przez *_async,
    a wartości właściwości przychodzą zdarzeniami (mpv_observe_property) do pamięci podręcznej.
    """

    OBSERVED = (("time-pos", MPV_FORMAT_DOUBLE), ("duration", MPV_FORMAT_DOUBLE),
                ("pause", MPV_FORMAT_FLAG), ("eof-reached", MPV_FORMAT_FLAG))

    def __init__(self, **opts):
        # libmpv wymaga locale LC_NUMERIC=C (inaczej "0,5" psuje parsowanie liczb)
        locale.setlocale(locale.LC_NUMERIC, "C")
        self.handle = _lib.mpv_create()
        if not self.handle:
            raise RuntimeError("mpv_create nie powiodło się")
        for k, v in opts.items():
            _lib.mpv_set_option_string(self.handle, k.replace("_", "-").encode(), str(v).encode())
        if _lib.mpv_initialize(self.handle) < 0:
            raise RuntimeError("mpv_initialize nie powiodło się")
        self.on_event = None
        self.props = {}
        for i, (name, fmt) in enumerate(self.OBSERVED, start=1):
            _lib.mpv_observe_property(self.handle, i, name.encode(), fmt)
        self._wakeup = _UpdateCb(lambda _d: GLib.idle_add(self._drain_events))
        _lib.mpv_set_wakeup_callback(self.handle, self._wakeup, None)

    def _drain_events(self):
        if not self.handle:
            return False
        while True:
            ev = _lib.mpv_wait_event(self.handle, 0).contents
            if ev.event_id == MPV_EVENT_NONE:
                break
            if ev.event_id == MPV_EVENT_PROPERTY_CHANGE and ev.data:
                prop = ctypes.cast(ev.data, ctypes.POINTER(_EventProperty)).contents
                name = prop.name.decode()
                if not prop.data:
                    self.props[name] = None
                elif prop.format == MPV_FORMAT_DOUBLE:
                    self.props[name] = ctypes.cast(prop.data, ctypes.POINTER(ctypes.c_double)).contents.value
                elif prop.format == MPV_FORMAT_FLAG:
                    self.props[name] = bool(ctypes.cast(prop.data, ctypes.POINTER(ctypes.c_int)).contents.value)
            if self.on_event:
                self.on_event(ev.event_id)
        return False

    def command(self, *args):
        if not self.handle:
            return -1
        arr = (ctypes.c_char_p * (len(args) + 1))(*[str(a).encode() for a in args], None)
        return _lib.mpv_command_async(self.handle, 0, arr)

    def set(self, name, value):
        if not self.handle:
            return -1
        if isinstance(value, bool):
            value = "yes" if value else "no"
        val = ctypes.c_char_p(str(value).encode())
        return _lib.mpv_set_property_async(self.handle, 0, name.encode(), MPV_FORMAT_STRING,
                                           ctypes.cast(ctypes.byref(val), ctypes.c_void_p))

    def get_double(self, name):
        v = self.props.get(name)
        return v if isinstance(v, float) else None

    def get_flag(self, name):
        v = self.props.get(name)
        return v if isinstance(v, bool) else None

    def destroy(self):
        if self.handle:
            h, self.handle = self.handle, None
            _lib.mpv_terminate_destroy(h)


class MpvArea(Gtk.GLArea):
    """GLArea, w którym libmpv renderuje obraz."""

    def __init__(self, mpv: MPV):
        super().__init__()
        self.mpv = mpv
        self.ctx = None
        self._on_ready = []
        self.set_auto_render(False)
        self.set_has_depth_buffer(False)
        self.set_has_stencil_buffer(False)
        self.connect("realize", self._on_realize)
        self.connect("unrealize", self._on_unrealize)
        self.connect("render", self._on_render)
        self._update_cb = _UpdateCb(lambda _d: GLib.idle_add(self._queue))

    def _queue(self):
        self.queue_render()
        return False

    def _on_realize(self, _w):
        self.make_current()
        if self.get_error():
            return
        self._init_params = _GLInitParams(_get_proc_address, None)
        api = ctypes.c_char_p(b"opengl")
        params = (_RenderParam * 3)(
            _RenderParam(MPV_RENDER_PARAM_API_TYPE, ctypes.cast(api, ctypes.c_void_p)),
            _RenderParam(MPV_RENDER_PARAM_OPENGL_INIT_PARAMS,
                         ctypes.cast(ctypes.pointer(self._init_params), ctypes.c_void_p)),
            _RenderParam(0, None),
        )
        ctx = ctypes.c_void_p()
        if _lib.mpv_render_context_create(ctypes.byref(ctx), self.mpv.handle, params) < 0:
            raise RuntimeError("Nie udało się utworzyć kontekstu renderowania mpv")
        self.ctx = ctx
        _lib.mpv_render_context_set_update_callback(self.ctx, self._update_cb, None)
        callbacks, self._on_ready = self._on_ready, []
        for cb in callbacks:
            cb()

    def when_ready(self, cb):
        """Wywołuje cb, gdy kontekst renderowania istnieje. Plik trzeba ładować dopiero wtedy –
        loadfile przed utworzeniem kontekstu zostawia mpv bez renderera i obraz staje po 2 klatkach."""
        if self.ctx:
            cb()
        else:
            self._on_ready.append(cb)

    def _on_unrealize(self, _w):
        if self.ctx:
            self.make_current()
            _lib.mpv_render_context_free(self.ctx)
            self.ctx = None

    def _on_render(self, _area, _glctx):
        if not self.ctx:
            return True
        self.attach_buffers()
        vp = _gl_get_int(GL_VIEWPORT, 4)
        fbo_id = _gl_get_int(GL_DRAW_FRAMEBUFFER_BINDING)[0]
        fbo = _FBO(fbo_id, vp[2], vp[3], 0)
        flip = ctypes.c_int(1)
        no_block = ctypes.c_int(0)  # nie blokuj wątku GTK w oczekiwaniu na czas wyświetlenia klatki
        params = (_RenderParam * 4)(
            _RenderParam(MPV_RENDER_PARAM_OPENGL_FBO, ctypes.cast(ctypes.pointer(fbo), ctypes.c_void_p)),
            _RenderParam(MPV_RENDER_PARAM_FLIP_Y, ctypes.cast(ctypes.pointer(flip), ctypes.c_void_p)),
            _RenderParam(MPV_RENDER_PARAM_BLOCK_FOR_TARGET_TIME, ctypes.cast(ctypes.pointer(no_block), ctypes.c_void_p)),
            _RenderParam(0, None),
        )
        _lib.mpv_render_context_render(self.ctx, params)
        return True
