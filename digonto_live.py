"""Digonto Video - Live studio: record yourself and your screen (or one window), and/or stream it live to YouTube,
Twitch, Facebook, Instagram, TikTok, Kick, X, LinkedIn or any RTMP server, all at once.

Your camera picture can have its background removed by the offline AI (just you, in any corner, over the game or the
screen), or sit in a circle / rounded box. A second window shows exactly what the viewers get.
"""
try:
    from digonto_i18n import tr as _t
except ImportError:  # pragma: no cover
    def _t(s):
        return s

import os
import struct
import sys
import threading
import time

from PySide6.QtCore import QObject, QProcess, QRectF, QStandardPaths, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QGuiApplication, QImage, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtMultimedia import (QAudioFormat, QAudioSource, QCamera, QMediaCaptureSession,
                                  QMediaDevices, QScreenCapture, QVideoSink, QWindowCapture)
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QDialog, QFileDialog, QFormLayout, QGridLayout,
                               QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMessageBox, QProgressBar, QPushButton, QScrollArea,
                               QSlider, QToolButton, QVBoxLayout, QWidget)

import digonto_ui as ui
from videokit import live, matting, voice

try:
    import digonto_frame as F
    _SUN, _PINK, _SOLID = F.theme_colour(F.SUN), F.theme_colour(F.PINK), F.SOLID
except Exception:  # noqa: BLE001
    _SUN, _PINK, _SOLID = "#D8456A", "#7B2A74", "#15102F"

SHAPES = ["Cut-out (just me)", "Circle", "Rounded box", "Box"]
MAX_CAMS = 6
SYSTEM_PYTHON = "/usr/bin/python3"
HERE = os.path.dirname(os.path.abspath(__file__))


def portal_available():
    """Wayland (DigontoOS, GNOME, KDE): apps cannot list windows; the desktop's share chooser can"""
    return (sys.platform.startswith("linux") and bool(os.environ.get("WAYLAND_DISPLAY"))
            and os.path.exists(SYSTEM_PYTHON) and os.path.exists(os.path.join(HERE, "portal_capture.py")))
CORNERS = {"Top left": (0, 0), "Top right": (1, 0), "Bottom left": (0, 1), "Bottom right": (1, 1)}


def recordings_dir():
    base = QStandardPaths.writableLocation(QStandardPaths.MoviesLocation) or os.path.expanduser("~/Videos")
    d = os.path.join(base, "Digonto Live")
    os.makedirs(d, exist_ok=True)
    return d


def _qimage_rgb(img, side):
    """QImage -> (uint8 HxWx3 array, the scaled RGB888 QImage) with the long side at most `side`"""
    import numpy as np
    if max(img.width(), img.height()) > side:
        img = img.scaled(side, side, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    img = img.convertToFormat(QImage.Format_RGB888)
    w, h, bpl = img.width(), img.height(), img.bytesPerLine()
    arr = np.frombuffer(img.constBits(), np.uint8, count=bpl * h).reshape(h, bpl)[:, :w * 3].reshape(h, w, 3)
    return arr, img


# ------------------------------------------------------------------------------------------------ engine --

class AreaPicker(QWidget):
    """a see-through layer over one screen: drag a box around the window you want to show live. Esc cancels."""
    picked = Signal(object)

    def __init__(self, screen):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setGeometry(screen.geometry())
        self.setCursor(Qt.CrossCursor)
        self.a = self.b = None
        self._sent = False

    def _send(self, r):
        if not self._sent:
            self._sent = True
            self.picked.emit(r)
        self.close()

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(0, 0, 0, 110))
        if self.a and self.b:
            from PySide6.QtCore import QRect
            r = QRect(self.a, self.b).normalized()
            p.setCompositionMode(QPainter.CompositionMode_Clear)
            p.fillRect(r, Qt.transparent)
            p.setCompositionMode(QPainter.CompositionMode_SourceOver)
            p.setPen(QPen(QColor("#FF6F8E"), 3))
            p.drawRect(r)
        p.setPen(Qt.white)
        f = p.font()
        f.setPixelSize(20)
        f.setBold(True)
        p.setFont(f)
        p.drawText(QRectF(0, 40, self.width(), 40), Qt.AlignHCenter,
                   _t("Drag a box around the window you want to show. Esc cancels."))

    def mousePressEvent(self, e):
        self.a = self.b = e.position().toPoint()
        self.update()

    def mouseMoveEvent(self, e):
        if self.a:
            self.b = e.position().toPoint()
            self.update()

    def mouseReleaseEvent(self, e):
        from PySide6.QtCore import QRect
        if not self.a:
            return
        r = QRect(self.a, e.position().toPoint()).normalized()
        if r.width() > 40 and r.height() > 40:
            self._send((r.x(), r.y(), r.width(), r.height()))
        else:
            self.a = self.b = None
            self.update()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self._send(None)

    def closeEvent(self, e):
        if not self._sent:
            self._sent = True
            self.picked.emit(None)
        super().closeEvent(e)

class Cam(QObject):
    """one camera on the picture: its device, look and place; background removal in its own thread"""
    note = Signal(str)

    def __init__(self, studio, pos, size):
        super().__init__(studio)
        self.studio = studio
        self.on = False
        self.remove_bg = True
        self.shape = 0
        self.size = size                    # part of the picture height
        self.pos = pos                      # centre, 0..1
        self.mirror = True
        self.dev_id = b""
        self.voice = None                   # (sound device id, input number or None = all): who talks here
        self.disp = None                    # what is shown now: (x, y, size, opacity) - moves smoothly
        self.lock = threading.Lock()
        self.frame = None                   # newest QVideoFrame / QImage
        self.image = None                   # ready to draw (background removed if wanted)
        self.seq = 0
        self.matter = None
        self.matter_error = ""
        self.session = QMediaCaptureSession(self)
        self.sink = QVideoSink(self)
        self.session.setVideoSink(self.sink)
        self.sink.videoFrameChanged.connect(self._in)
        self.camera = None
        threading.Thread(target=self._loop, daemon=True).start()

    def set_device(self, dev):
        if self.camera is not None:
            self.camera.stop()
            self.camera.deleteLater()
            self.camera = None
        with self.lock:
            self.frame = None
            self.image = None
        if self.matter:
            self.matter.reset()
        if dev is None or dev.isNull():
            self.on = False
            self.dev_id = b""
            return
        self.on = True
        self.dev_id = bytes(dev.id())
        self.camera = QCamera(dev, self)
        best = None
        for f in dev.videoFormats():                 # about 720p at 30 frames a second is plenty
            r = f.resolution()
            score = abs(r.height() - 720) + (0 if f.maxFrameRate() >= 29 else 500)
            if best is None or score < best[0]:
                best = (score, f)
        if best:
            self.camera.setCameraFormat(best[1])
        cam = self.camera
        cam.errorOccurred.connect(lambda *_a: self.note.emit("Camera: " + cam.errorString()))
        self.session.setCamera(cam)
        cam.start()

    def _in(self, f):
        with self.lock:
            self.frame = f
            self.seq += 1

    def set_test_frame(self, img):
        with self.lock:
            self.frame = img
            self.seq += 1
        self.on = True

    def _loop(self):
        seen = -1
        while self.studio.running:
            with self.lock:
                f, seq = self.frame, self.seq
            if f is None or seq == seen or not self.on:
                time.sleep(0.005)
                continue
            seen = seq
            img = Studio._to_image(f)
            if img is None:
                continue
            if self.mirror:
                img = img.mirrored(True, False)
            if self.remove_bg:
                try:
                    if self.matter is None:
                        self.matter = live.LiveMatter()
                    arr, small = _qimage_rgb(img, live.LiveMatter.SIDE)
                    a = self.matter.alpha(arr)
                    alpha = QImage(a.tobytes(), a.shape[1], a.shape[0], a.shape[1], QImage.Format_Grayscale8).copy()
                    out = small.convertToFormat(QImage.Format_ARGB32)
                    out.setAlphaChannel(alpha)
                    img = out
                except Exception as e:  # noqa: BLE001
                    if not self.matter_error:
                        self.matter_error = str(e)
                        self.note.emit("Background removal: " + str(e))
                    self.remove_bg = False
            elif max(img.width(), img.height()) > 1280:
                img = img.scaled(1280, 1280, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            with self.lock:
                self.image = img

    def rect(self, W, H, img=None, shown=False):
        """where this camera goes on a W x H picture (shown: where it is right now, while it moves)"""
        if img is None:
            with self.lock:
                img = self.image
        ar = (img.width() / max(1, img.height())) if img is not None else 16 / 9
        if self.shape == 1:
            ar = 1.0
        size, pos = self.size, self.pos
        if shown and self.disp is not None:
            pos, size = (self.disp[0], self.disp[1]), self.disp[2]
        h = H * size
        w = h * ar
        if w > W * 0.98:
            w = W * 0.98
            h = w / ar
        cx, cy = pos
        x = min(max(0.0, cx * W - w / 2), W - w)
        y = min(max(0.0, cy * H - h / 2), H - h)
        return QRectF(x, y, w, h)

    def draw(self, p, W, H):
        with self.lock:
            cam = self.image
        if not self.on or cam is None:
            return
        op = self.disp[3] if self.disp is not None else 1.0
        if op < 0.02:
            return
        p.setOpacity(op)
        try:
            self._draw(p, W, H, cam)
        finally:
            p.setOpacity(1.0)

    def _draw(self, p, W, H, cam):
        r = self.rect(W, H, cam, shown=True)
        src = QRectF(0, 0, cam.width(), cam.height())
        if self.shape == 1:                                 # circle: the middle square of the camera
            s = min(cam.width(), cam.height())
            src = QRectF((cam.width() - s) / 2, (cam.height() - s) / 2, s, s)
        if self.shape == 0:
            p.drawImage(r, cam, src)
            return
        path = QPainterPath()
        if self.shape == 1:
            path.addEllipse(r)
        elif self.shape == 2:
            path.addRoundedRect(r, r.height() * 0.08, r.height() * 0.08)
        else:
            path.addRect(r)
        p.save()
        p.setClipPath(path)
        if self.remove_bg:                                  # a soft brand gradient behind you
            g = QLinearGradient(r.topLeft(), r.bottomRight())
            g.setColorAt(0, QColor(_PINK))
            g.setColorAt(1, QColor(_SUN))
            p.fillRect(r, g)
        p.drawImage(r, cam, src)
        p.restore()
        p.setPen(QPen(QColor(255, 255, 255, 220), max(2.0, H / 270)))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)

    def stop(self):
        if self.camera:
            self.camera.stop()


class Studio(QObject):
    """captures, composes and hands the picture to the encoder. No widgets: testable without a screen."""
    frame = Signal(QImage)                  # the composed picture (small copy for the previews)
    note = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.size = (1920, 1080)
        self.fps = 30
        self.source = ("screen", 0)         # ("screen", n) | ("window", n) | ("none", 0)
        self.bg_colour = QColor(_SOLID)
        self.encoder = None
        self.lock = threading.Lock()
        self.screen_frame = None            # newest QVideoFrame / QImage of the screen or window
        self.running = True
        self.capturing = False
        # capture objects
        self.scr_session = QMediaCaptureSession(self)
        self.scr_sink = QVideoSink(self)
        self.scr_session.setVideoSink(self.scr_sink)
        self.scr_sink.videoFrameChanged.connect(self._screen_in)
        self.screen_cap = QScreenCapture(self)
        self.window_cap = QWindowCapture(self)
        self.screen_cap.errorOccurred.connect(lambda *_a: self.note.emit(self._cap_error()))
        self.window_cap.errorOccurred.connect(lambda *_a: self.note.emit(self._cap_error()))
        self.running = True
        spots = [(0.83, 0.74), (0.17, 0.74), (0.83, 0.26), (0.17, 0.26), (0.5, 0.74), (0.5, 0.26)]
        self.cams = [Cam(self, spots[k], 0.42 if k == 0 else 0.3) for k in range(MAX_CAMS)]   # up to 6 (podcast)
        for c in self.cams:
            c.note.connect(self.note.emit)
        self.windows = []
        self.selected = 0                   # the camera being set up
        self.featured = None                # the camera shown big now (None = everyone as placed)
        self.auto = False                   # switch by voice
        self.others = "small"               # the others while one talks: "small" | "hidden"
        self.voice = None                   # VoiceDetector (when cameras are paired with microphones)
        self.director = voice.Director()
        self.hold_until = 0.0               # a camera picked by hand wins over the voice until then
        self.logo = {"path": "", "corner": (1, 0), "size": 0.12, "opacity": 0.85}
        self._logo_cache = (None, None)     # (key, QImage)
        threading.Thread(target=self._compose_loop, daemon=True).start()

    # ---- sources
    def _cap_error(self):
        e = self.screen_cap.errorString() or self.window_cap.errorString()
        hint = ""
        if sys.platform == "darwin":
            hint = ("\nmacOS: allow Digonto Video in System Settings > Privacy & Security > Screen & System Audio "
                    "Recording, then open it again.")
        elif os.environ.get("WAYLAND_DISPLAY"):
            hint = "\nOn Wayland the system asks which screen or window to share."
        return f"Screen capture: {e or 'not possible here'}{hint}"

    def list_sources(self):
        out = [(f"Whole screen: {s.name() or 'Screen'} ({s.size().width()}×{s.size().height()})", ("screen", k))
               for k, s in enumerate(QGuiApplication.screens())]
        try:
            self.windows = [w for w in QWindowCapture.capturableWindows() if w.isValid()]
        except Exception:  # noqa: BLE001
            self.windows = []
        for k, w in enumerate(self.windows):
            name = (w.description() or "Window").strip()
            if "digonto video" in name.lower():
                continue
            out.append((f"Window: {name[:60]}", ("window", k)))
        if portal_available():
            out.append((_t("Window") + ": " + _t("Choose a window … (the system asks)"), ("portal", 2)))
        out.append(("Part of the screen: drag around a window …", ("pick", 0)))
        out.append(("Only my cameras", ("none", 0)))
        return out

    def set_source(self, src):
        self.source = src
        self._stop_portal()
        self.screen_cap.setActive(False)
        self.window_cap.setActive(False)
        self.scr_session.setScreenCapture(None)
        self.scr_session.setWindowCapture(None)
        with self.lock:
            self.screen_frame = None
        kind, k = src
        if kind == "area":                      # (screen index, x, y, w, h): that screen, cropped in compose()
            kind, k = "screen", k[0]
        if kind == "screen":
            screens = QGuiApplication.screens()
            if screens:
                self.screen_cap.setScreen(screens[min(k, len(screens) - 1)])
                self.scr_session.setScreenCapture(self.screen_cap)
                self.screen_cap.setActive(True)
        elif kind == "window" and k < len(self.windows):
            self.window_cap.setWindow(self.windows[k])
            self.scr_session.setWindowCapture(self.window_cap)
            self.window_cap.setActive(True)
        elif kind == "portal":
            self._start_portal({1: "screen", 2: "window", 3: "both"}.get(k, "window"))

    # ---- Wayland: the desktop's own "share a window" chooser (xdg-desktop-portal + PipeWire), like Zoom / OBS
    def _start_portal(self, what):
        self._pbuf = bytearray()
        pr = QProcess(self)
        pr.readyReadStandardOutput.connect(self._portal_data)
        pr.readyReadStandardError.connect(lambda: self._portal_msg(pr))
        pr.finished.connect(lambda code, _st, me=pr: self._portal_done(me, code))
        self._portal = pr
        pr.start(SYSTEM_PYTHON, [os.path.join(HERE, "portal_capture.py"), what])

    def _stop_portal(self):
        pr = getattr(self, "_portal", None)
        self._portal = None
        if pr is not None:
            try:
                pr.finished.disconnect()
            except (RuntimeError, TypeError):
                pass
            pr.kill()
            pr.waitForFinished(1000)

    def _portal_data(self):
        pr = self._portal
        if pr is None:
            return
        self._pbuf += bytes(pr.readAllStandardOutput())
        b = self._pbuf
        last = None
        while len(b) >= 16:
            if b[:4] != b"DGF1":
                k = b.find(b"DGF1", 1)
                del b[:k if k > 0 else len(b)]
                continue
            w, h, stride = struct.unpack("<III", bytes(b[4:16]))
            need = 16 + stride * h
            if len(b) < need:
                break
            last = (w, h, stride, bytes(b[16:need]))
            del b[:need]
        if last:
            w, h, stride, data = last
            img = QImage(data, w, h, stride, QImage.Format_ARGB32).copy()      # BGRA bytes = ARGB32 on PCs
            with self.lock:
                self.screen_frame = img

    def _portal_msg(self, pr):
        for line in bytes(pr.readAllStandardError()).decode("utf-8", "replace").splitlines():
            if line.startswith("#error"):
                self.note.emit(_t("Window sharing failed") + ": " + line[7:])

    def _portal_done(self, pr, code):
        if pr is not self._portal:
            return
        self._portal = None
        msg = {10: _t("Window sharing was cancelled."),
               11: _t("The system refused window sharing."),
               12: _t("No window was chosen.")}.get(code)
        if code and not msg:
            msg = _t("Window sharing stopped. Needed on Linux: sudo apt install python3-gi gir1.2-gstreamer-1.0 "
                     "gstreamer1.0-pipewire gstreamer1.0-plugins-base")
        if msg:
            self.note.emit(msg)

    def _screen_in(self, f):
        with self.lock:
            self.screen_frame = f

    def set_test_frames(self, screen=None, cam=None, cams=None):
        """tests: QImages instead of a real screen / cameras"""
        if screen is not None:
            with self.lock:
                self.screen_frame = screen
        if cam is not None:
            self.cams[0].set_test_frame(cam)
        for k, img in (cams or {}).items():
            self.cams[k].set_test_frame(img)

    def arrange(self, mode):
        """podcast layouts for the cameras that are on: 'row' (side by side) or 'grid'"""
        on = [c for c in self.cams if c.on]
        n = len(on)
        if not n:
            return
        W, H = self.size
        cols = n if mode == "row" else (1 if n == 1 else 2 if n <= 4 else 3)
        rows = (n + cols - 1) // cols
        cell_w, cell_h = 1.0 / cols, 1.0 / rows
        for k, c in enumerate(on):
            r, col = divmod(k, cols)
            left = (cols - min(cols, n - r * cols)) * cell_w / 2       # centre a last row that is not full
            c.pos = (left + (col + 0.5) * cell_w, (r + 0.5) * cell_h)
            if c.shape == 1:
                c.size = min(cell_h, cell_w * W / H) * 0.9
            else:
                ar = 16 / 9
                with c.lock:
                    if c.image is not None:
                        ar = c.image.width() / max(1, c.image.height())
                c.size = min(cell_h * (0.98 if c.shape else 1.0), cell_w * W / H / ar * 0.98)

    @staticmethod
    def _to_image(f):
        if f is None:
            return None
        if isinstance(f, QImage):
            return f
        try:
            img = f.toImage()
        except Exception:  # noqa: BLE001
            return None
        return img if not img.isNull() else None

    # ---- logo / watermark (PNG, SVG, WebP, JPG)
    def set_logo(self, path):
        self.logo["path"] = path if path and os.path.isfile(path) else ""
        self._logo_cache = (None, None)

    def _logo_image(self, h):
        path = self.logo["path"]
        if not path:
            return None
        key = (path, h)
        if self._logo_cache[0] == key:
            return self._logo_cache[1]
        img = None
        if path.lower().endswith(".svg"):
            try:
                from PySide6.QtSvg import QSvgRenderer
                r = QSvgRenderer(path)
                if r.isValid():
                    ds = r.defaultSize()
                    w = max(1, round(h * ds.width() / max(1, ds.height())))
                    img = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
                    img.fill(Qt.transparent)
                    p = QPainter(img)
                    r.render(p)
                    p.end()
            except Exception:  # noqa: BLE001
                img = None
        else:
            src = QImage(path)
            if not src.isNull():
                img = src.scaledToHeight(h, Qt.SmoothTransformation)
        self._logo_cache = (key, img)
        return img

    def _draw_logo(self, p, W, H):
        lg = self.logo
        img = self._logo_image(max(8, int(H * lg["size"])))
        if img is None:
            return
        m = int(H * 0.03)
        cx, cy = lg["corner"]
        x = m if cx == 0 else W - m - img.width()
        y = m if cy == 0 else H - m - img.height()
        p.setOpacity(lg["opacity"])
        p.drawImage(x, y, img)
        p.setOpacity(1.0)

    # ---- who is shown: by hand (keys 1-6, 0) or by voice
    def show_camera(self, k, by_hand=True):
        """k = camera index, or None for everyone"""
        if k is not None and not (0 <= k < len(self.cams) and self.cams[k].on):
            return
        self.featured = k
        now = time.monotonic()
        self.director.force(k, now)
        if by_hand and self.auto:
            self.hold_until = now + 8.0

    def _direct(self):
        if not self.auto or self.voice is None or time.monotonic() < self.hold_until:
            return
        act = {}
        for k, c in enumerate(self.cams):
            if c.on and c.voice:
                talking, level, _p = self.voice.status(c.voice)
                act[k] = (talking, level)
        if act:
            self.featured = self.director.update(time.monotonic(), act)

    def targets(self):
        """(x, y, size, opacity) for each camera, from who is featured"""
        out = [(c.pos[0], c.pos[1], c.size, 1.0) for c in self.cams]
        f = self.featured
        if f is None or not self.cams[f].on:
            return out
        others = [k for k, c in enumerate(self.cams) if c.on and k != f]
        if self.source[0] == "none":                    # only cameras (podcast): the speaker big
            if self.others == "hidden" or not others:
                out[f] = (0.5, 0.5, 0.96, 1.0)
            else:
                out[f] = (0.5, 0.40, 0.76, 1.0)
                n = len(others)
                for i, k in enumerate(others):
                    out[k] = ((i + 0.5) / n if n > 1 else 0.5, 0.885, 0.21, 1.0)
            for k in others if self.others == "hidden" else []:
                out[k] = (out[k][0], out[k][1], out[k][2], 0.0)
        else:                                           # over a screen / game: the speaker as placed
            for k in others:
                c = self.cams[k]
                out[k] = (c.pos[0], c.pos[1], c.size * 0.55, 0.0 if self.others == "hidden" else 0.85)
        return out

    def _animate(self):
        for c, (x, y, sz, op) in zip(self.cams, self.targets()):
            if c.disp is None:
                c.disp = (x, y, sz, op)
                continue
            a = 0.22                                    # about a quarter second at 30 frames a second
            d = c.disp
            c.disp = (d[0] + (x - d[0]) * a, d[1] + (y - d[1]) * a, d[2] + (sz - d[2]) * a, d[3] + (op - d[3]) * a)

    def compose(self):
        W, H = self.size
        canvas = QImage(W, H, QImage.Format_RGB32)
        with self.lock:
            sf = self.screen_frame
        p = QPainter(canvas)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.setRenderHint(QPainter.Antialiasing)
        scr = self._to_image(sf) if self.source[0] not in ("none", "pick") else None
        if scr is not None and self.source[0] == "area":
            n, ax, ay, aw, ah = self.source[1]
            screens = QGuiApplication.screens()
            if screens:
                g = screens[min(n, len(screens) - 1)].geometry()
                sx, sy = scr.width() / max(1, g.width()), scr.height() / max(1, g.height())
                scr = scr.copy(int(ax * sx), int(ay * sy), max(2, int(aw * sx)), max(2, int(ah * sy)))
        if scr is not None:
            p.fillRect(0, 0, W, H, Qt.black)
            k = min(W / scr.width(), H / scr.height())
            w, h = scr.width() * k, scr.height() * k
            p.drawImage(QRectF((W - w) / 2, (H - h) / 2, w, h), scr)
        else:
            g = QLinearGradient(0, 0, W, H)
            g.setColorAt(0, self.bg_colour)
            g.setColorAt(1, self.bg_colour.darker(160))
            p.fillRect(0, 0, W, H, g)
            if self.source[0] != "none":
                p.setPen(QColor(255, 255, 255, 120))
                f = p.font()
                f.setPixelSize(max(14, H // 30))
                p.setFont(f)
                p.drawText(QRectF(0, 0, W, H), Qt.AlignCenter, "Waiting for the screen …")
        for c in self.cams:
            c.draw(p, W, H)
        self._draw_logo(p, W, H)
        p.end()
        return canvas

    def _compose_loop(self):
        last_prev = 0.0
        while self.running:
            t = time.monotonic()
            if not self.capturing and self.encoder is None:
                time.sleep(0.05)
                continue
            try:
                self._direct()
                self._animate()
                img = self.compose()
            except Exception as e:  # noqa: BLE001
                self.note.emit(f"Picture: {e}")
                time.sleep(0.2)
                continue
            enc = self.encoder
            if enc is not None:
                enc.feed(bytes(img.constBits()))
            if t - last_prev > 1 / 20:                      # the previews: 20 times a second is smooth enough
                last_prev = t
                pv = img.scaled(960, 960, Qt.KeepAspectRatio, Qt.FastTransformation)
                self.frame.emit(pv)
            time.sleep(max(0.0, 1.0 / self.fps - (time.monotonic() - t)))

    def shutdown(self):
        self.running = False
        self.capturing = False
        self.screen_cap.setActive(False)
        self.window_cap.setActive(False)
        for c in self.cams:
            c.stop()


# ------------------------------------------------------------------------------------------------ sound --
class Sound(QObject):
    """one microphone or sound device -> level meter and (while on air) the encoder"""
    level = Signal(float)

    def __init__(self, dev, parent=None):
        super().__init__(parent)
        self.dev = dev
        fmt = QAudioFormat()
        fmt.setSampleRate(48000)
        fmt.setChannelCount(max(2, min(32, dev.maximumChannelCount())))   # a mixer: all its inputs
        fmt.setSampleFormat(QAudioFormat.Int16)
        if not dev.isFormatSupported(fmt):
            fmt.setChannelCount(2)
            if not dev.isFormatSupported(fmt):
                fmt = dev.preferredFormat()
        self.pick = None                    # mixer inputs to use (None = all)
        self.fmt = fmt
        self.ff_fmt = {QAudioFormat.Int16: "s16le", QAudioFormat.Int32: "s32le", QAudioFormat.Float: "f32le",
                       QAudioFormat.UInt8: "u8"}.get(fmt.sampleFormat(), "s16le")
        self.feed = None
        self.dev_id = bytes(dev.id())
        self.detector = None                # VoiceDetector
        self.listen = set()                 # inputs to listen to: None = all mixed, or 1-based input numbers
        self.src = QAudioSource(dev, fmt, self)
        self.io = self.src.start()
        if self.io is not None:
            self.io.readyRead.connect(self._read)

    def new_feed(self):
        self.feed = live.AudioFeed(self.fmt.sampleRate(), self.fmt.channelCount(), self.ff_fmt, self.pick)
        return self.feed

    def _read(self):
        data = bytes(self.io.readAll())
        if not data:
            return
        if self.feed is not None:
            self.feed.push(data)
        if self.detector is not None and self.listen:
            try:
                f = voice.to_float(data, self.ff_fmt, self.fmt.channelCount())
                rate = self.fmt.sampleRate()
                for ch in list(self.listen):
                    mono = f.mean(axis=1) if ch is None else f[:, min(ch, f.shape[1]) - 1]
                    self.detector.push((self.dev_id, ch), mono.copy(), rate)
            except Exception:  # noqa: BLE001
                pass
        try:
            import numpy as np
            dt = {"s16le": np.int16, "s32le": np.int32, "f32le": np.float32, "u8": np.uint8}[self.ff_fmt]
            a = np.frombuffer(data[:len(data) // np.dtype(dt).itemsize * np.dtype(dt).itemsize], dt)
            if a.size:
                full = {"s16le": 32768.0, "s32le": 2147483648.0, "f32le": 1.0, "u8": 128.0}[self.ff_fmt]
                pk = float(np.abs(a.astype(np.float32) - (128 if self.ff_fmt == "u8" else 0)).max()) / full
                self.level.emit(min(1.0, pk))
        except Exception:  # noqa: BLE001
            pass

    def stop(self):
        self.feed = None
        self.src.stop()


def _glass_window(win, title, body, owner=None):
    """our liquid-glass window (title bar, glass buttons, resize dots, theme colours) around body"""
    icon = getattr(owner, "icon", None) or win.windowIcon()
    try:
        header = ui.make_header(title, "", icon, getattr(owner, "about", None) or (lambda: None))
    except Exception:  # noqa: BLE001
        header = None
    central = QWidget()
    cl = QVBoxLayout(central)
    cl.setContentsMargins(0, 0, 0, 0)
    cl.setSpacing(0)
    if header is not None:
        cl.addWidget(header)
    cl.addWidget(body, 1)
    win.setWindowTitle(title)
    win.setCentralWidget(central)
    try:
        win.menuBar().setVisible(False)                 # no menu line: everything is on the window itself
        win.menuBar().setFixedHeight(0)
    except Exception:  # noqa: BLE001
        pass


def _themed(css):
    try:
        return F.theme_css(css)
    except Exception:  # noqa: BLE001
        return css


# ---------------------------------------------------------------------------------------------- widgets --
class Canvas(QWidget):
    """shows the composed picture; in the studio you can drag your camera picture anywhere"""
    moved = Signal()
    picked = Signal(int)

    def __init__(self, studio=None, parent=None):
        super().__init__(parent)
        self.studio = studio
        self.img = None
        self.drag = None
        self.setMinimumSize(320, 180)
        if studio is not None:
            self.setCursor(Qt.OpenHandCursor)
            self.setToolTip(_t("Drag your camera picture to where you want it"))

    def show_image(self, img):
        self.img = img
        self.update()

    def _area(self):
        W, H = self.studio.size if self.studio else ((self.img.width(), self.img.height()) if self.img else (16, 9))
        k = min(self.width() / W, self.height() / H)
        w, h = W * k, H * k
        return QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#000000"))
        if self.img is not None:
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.drawImage(self._area(), self.img)
        if self.studio is not None:
            a = self._area()
            for k, c in enumerate(self.studio.cams):
                if not c.on:
                    continue
                r = c.rect(a.width(), a.height(), shown=True)
                r.translate(a.topLeft())
                sel = k == self.studio.selected
                p.setPen(QPen(QColor(255, 255, 255, 200 if sel else 70), 2 if sel else 1, Qt.DashLine))
                p.setBrush(Qt.NoBrush)
                p.drawRect(r)
                p.drawText(r.adjusted(6, 4, 0, 0), Qt.AlignLeft | Qt.AlignTop, str(k + 1))
        p.end()

    def mousePressEvent(self, e):
        if self.studio is None:
            return
        a = self._area()
        for k in reversed(range(len(self.studio.cams))):          # the top one first
            c = self.studio.cams[k]
            if not c.on:
                continue
            if c.disp is not None and c.disp[3] < 0.1:
                continue
            r = c.rect(a.width(), a.height(), shown=True)
            r.translate(a.topLeft())
            if r.contains(e.position()):
                self.drag = (k, e.position() - r.center())
                self.studio.selected = k
                self.picked.emit(k)
                self.setCursor(Qt.ClosedHandCursor)
                return

    def mouseMoveEvent(self, e):
        if self.drag is None:
            return
        k, off = self.drag
        a = self._area()
        c = e.position() - off - a.topLeft()
        self.studio.cams[k].pos = (min(1.0, max(0.0, c.x() / a.width())), min(1.0, max(0.0, c.y() / a.height())))
        self.update()

    def mouseReleaseEvent(self, _e):
        if self.drag is not None:
            self.drag = None
            self.setCursor(Qt.OpenHandCursor)
            self.moved.emit()


class Viewer(QMainWindow):
    """what the viewers see (the exact picture that goes out), with the live status"""

    def __init__(self, studio, parent=None):
        super().__init__(parent)
        self.resize(960, 600)
        body = QWidget()
        v = QVBoxLayout(body)
        v.setContentsMargins(8, 8, 8, 8)
        self.canvas = Canvas(None, self)
        v.addWidget(self.canvas, 1)
        self.status = QLabel(_t("Not on air"))
        self.status.setWordWrap(True)
        v.addWidget(self.status)
        studio.frame.connect(self.canvas.show_image)
        _glass_window(self, "What viewers see", body, getattr(parent, "win", None))


class Connections(QDialog):
    """your social media: the server address and stream key of each (stored only on this computer)"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(_t("Live connections"))
        self.resize(820, 640)
        self.data = live.load_connections()
        v = QVBoxLayout(self)
        intro = QLabel("Switch on where you want to go live. Each platform gives you a <b>server address</b> and a "
                       "<b>stream key</b> on its website (button <i>Get key</i>). You can go live on several at the "
                       "same time. The keys are kept only on this computer - never show them on screen.")
        intro.setWordWrap(True)
        v.addWidget(intro)
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        inner = QWidget()
        g = QGridLayout(inner)
        g.setColumnStretch(1, 2)
        g.setColumnStretch(2, 2)
        self.rows = {}
        for r, pf in enumerate(live.PLATFORMS):
            c = self.data[pf["id"]]
            on = QCheckBox(pf["name"])
            on.setChecked(c["on"])
            on.setToolTip(pf["help"])
            url = QLineEdit(c["url"])
            url.setPlaceholderText(_t("Server (rtmp:// or rtmps://)"))
            key = QLineEdit(c["key"])
            key.setPlaceholderText(_t("Stream key"))
            key.setEchoMode(QLineEdit.Password)
            eye = QToolButton()
            eye.setText("👁")
            eye.setCheckable(True)
            eye.setToolTip(_t("Show the key"))
            eye.toggled.connect(lambda s, k=key: k.setEchoMode(QLineEdit.Normal if s else QLineEdit.Password))
            get = QPushButton(_t("Get key"))
            get.setToolTip(pf["help"])
            get.setEnabled(bool(pf["page"]))
            get.clicked.connect(lambda _c=False, u=pf["page"]: QDesktopServices.openUrl(QUrl(u)))
            state = QLabel("")
            help_ = QLabel(pf["help"])
            help_.setWordWrap(True)
            help_.setStyleSheet(_themed("color:#9F8BB5; font-size:11px;"))
            g.addWidget(on, 2 * r, 0)
            g.addWidget(url, 2 * r, 1)
            g.addWidget(key, 2 * r, 2)
            g.addWidget(eye, 2 * r, 3)
            g.addWidget(get, 2 * r, 4)
            g.addWidget(state, 2 * r, 5)
            g.addWidget(help_, 2 * r + 1, 1, 1, 5)
            self.rows[pf["id"]] = (on, url, key, state)
            for w in (url, key):
                w.textChanged.connect(self._states)
            on.toggled.connect(self._states)
        sa.setWidget(inner)
        v.addWidget(sa, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        cancel = QPushButton(_t("Cancel"))
        cancel.clicked.connect(self.reject)
        ok = QPushButton(_t("Save"))
        ui.primary(ok)
        ok.clicked.connect(self._save)
        row.addWidget(cancel)
        row.addWidget(ok)
        v.addLayout(row)
        self._states()

    def _collect(self):
        return {pid: {"on": on.isChecked(), "url": url.text().strip(), "key": key.text().strip()}
                for pid, (on, url, key, _s) in self.rows.items()}

    def _states(self):
        for pid, (on, url, key, st) in self.rows.items():
            u = url.text().strip().lower()
            if not on.isChecked():
                st.setText("")
            elif not u.startswith(("rtmp://", "rtmps://")):
                st.setText(_t("⚠ server"))
            elif not key.text().strip():
                st.setText(_t("⚠ key"))
            else:
                st.setText(_t("✓ ready"))

    def _save(self):
        self.data = self._collect()
        try:
            live.save_connections(self.data)
        except OSError as e:
            QMessageBox.warning(self, _t("Live connections"), f"Could not save: {e}")
            return
        self.accept()


class LiveWindow(QMainWindow):
    """the Live studio window (File > Live studio)"""

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.resize(1220, 780)
        self.studio = Studio(self)
        self.studio.note.connect(self._note)
        self.sounds = []
        self.mic_devs = []
        self.cam_devs = []
        self.sound_dirty = False
        self.viewer = None
        self.on_air = None                   # "live" | "record" | None
        self.started = 0.0
        self.rec_path = None
        self.busy = False
        body = QWidget()
        root = QHBoxLayout(body)
        # ---- left: settings
        side = QScrollArea()
        side.setWidgetResizable(True)
        side.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        side.setFrameShape(QScrollArea.NoFrame)
        side.setFixedWidth(360)
        sw = QWidget()
        sv = QVBoxLayout(sw)
        sv.setContentsMargins(4, 4, 8, 4)

        def section(title):
            lab = QLabel(title.upper())
            lab.setStyleSheet(_themed("color:#9F8BB5; font-size:11px; font-weight:700; margin-top:8px;"))
            sv.addWidget(lab)
            f = QFormLayout()
            sv.addLayout(f)
            return f
        f = section(_t("What to show"))
        # first what (full screen / one window / part of the screen / cameras), then which one
        self.kind = QComboBox()
        for label, key in ((_t("Full screen"), "screen"), (_t("Single window"), "window"),
                           (_t("Part of the screen"), "pick"), (_t("Cameras only"), "none")):
            self.kind.addItem(label, key)
        self.kind.currentIndexChanged.connect(self._kind_changed)
        f.addRow(self.kind)
        self._all_sources = []
        self.ncams = QComboBox()
        for n in range(1, MAX_CAMS + 1):
            self.ncams.addItem(f"{n} " + (_t("camera") if n == 1 else _t("cameras")), n)
        self.ncams.setToolTip(_t("How many cameras: they are placed side by side (2) or in a grid (3 to 6)"))
        self.ncams.currentIndexChanged.connect(self._ncams_changed)
        f.addRow(self.ncams)
        self.src = QComboBox()
        self.src.currentIndexChanged.connect(self._src_changed)
        again = QToolButton()
        again.setText("⟳")
        again.setToolTip(_t("Look again for screens and windows"))
        again.clicked.connect(self._fill_sources)
        r = QHBoxLayout()
        r.addWidget(self.src, 1)
        r.addWidget(again)
        f.addRow(r)
        self.bg_btn = QPushButton(_t("Background colour …"))
        self.bg_btn.clicked.connect(self._bg_colour)
        f.addRow(self.bg_btn)
        f = section(_t("Cameras (up to 6)"))
        self.which = QComboBox()
        self.which.setToolTip(_t("The camera you are setting up. Click a camera on the picture to pick it too."))
        self.which.currentIndexChanged.connect(self._which_changed)
        f.addRow("Set up", self.which)
        self.cam = QComboBox()
        self.cam.currentIndexChanged.connect(self._cam_changed)
        f.addRow("Device", self.cam)
        self.rm_bg = QCheckBox(_t("Remove the background (AI, offline)"))
        self.rm_bg.setChecked(True)
        why = matting.available()
        if why:
            self.rm_bg.setChecked(False)
            self.rm_bg.setEnabled(False)
            self.rm_bg.setToolTip(why)
        self.rm_bg.toggled.connect(self._cam_look)
        f.addRow(self.rm_bg)
        self.shape = QComboBox()
        self.shape.addItems(SHAPES)
        self.shape.currentIndexChanged.connect(self._cam_look)
        f.addRow("Look", self.shape)
        self.size_sl = QSlider(Qt.Horizontal)
        self.size_sl.setRange(10, 100)
        self.size_sl.setValue(42)
        self.size_sl.valueChanged.connect(self._cam_look)
        f.addRow("Size", self.size_sl)
        cg = QGridLayout()
        for name, (cx, cy) in CORNERS.items():
            b = QPushButton(name)
            b.clicked.connect(lambda _c=False, x=cx, y=cy: self._corner(x, y))
            cg.addWidget(b, cy, cx)
        f.addRow(cg)
        self.mirror = QCheckBox(_t("Mirror (like a mirror)"))
        self.mirror.setChecked(True)
        self.mirror.toggled.connect(self._cam_look)
        f.addRow(self.mirror)
        self.voice_cb = QComboBox()
        self.voice_cb.setToolTip("The microphone (or mixer input) of the person on this camera: when they talk, "
                                 "automatic switching shows this camera")
        self.voice_cb.currentIndexChanged.connect(self._voice_changed)
        f.addRow("Voice", self.voice_cb)
        self.find_btn = QPushButton(_t("Find it: the person on this camera speaks now"))
        self.find_btn.setToolTip("Listens to every microphone and mixer input for 4 seconds and pairs the one "
                                 "with this voice")
        self.find_btn.clicked.connect(self._find_voice)
        f.addRow(self.find_btn)
        pr = QHBoxLayout()
        for label, mode in (("Podcast: side by side", "row"), ("Podcast: grid", "grid")):
            b = QPushButton(label)
            b.setToolTip("Put all cameras that are on next to each other (pick 'Only my cameras' above for a "
                         "podcast without a screen)")
            b.clicked.connect(lambda _c=False, m=mode: self._arrange(m))
            pr.addWidget(b)
        f.addRow(pr)
        f = section(_t("Switching cameras"))
        self.sw_mode = QComboBox()
        self.sw_mode.addItems(["By hand (keys 1-6, 0 = everyone)", "Automatic: who talks (AI)"])
        self.sw_mode.setToolTip("Automatic: pair each camera with its microphone (Voice) - the camera of the person "
                                "who talks is shown. Keys 1-6 and 0 still work and win for 8 seconds.")
        self.sw_mode.currentIndexChanged.connect(self._switch_mode)
        f.addRow("Switch", self.sw_mode)
        self.sw_others = QComboBox()
        self.sw_others.addItems(["Others small", "Others hidden"])
        self.sw_others.currentIndexChanged.connect(
            lambda i: setattr(self.studio, "others", "hidden" if i == 1 else "small"))
        f.addRow("While one talks", self.sw_others)
        self.voice_note = QLabel("")
        self.voice_note.setWordWrap(True)
        self.voice_note.setStyleSheet(_themed("color:#9F8BB5; font-size:11px;"))
        f.addRow(self.voice_note)
        f = section(_t("Logo / watermark"))
        lr = QHBoxLayout()
        self.logo_btn = QPushButton(_t("Choose PNG or SVG …"))
        self.logo_btn.clicked.connect(self._choose_logo)
        lr.addWidget(self.logo_btn, 1)
        self.logo_rm = QToolButton()
        self.logo_rm.setText("✕")
        self.logo_rm.setToolTip(_t("No logo"))
        self.logo_rm.clicked.connect(lambda: self._set_logo(""))
        lr.addWidget(self.logo_rm)
        f.addRow(lr)
        self.logo_corner = QComboBox()
        self.logo_corner.addItems(list(CORNERS))
        self.logo_corner.setCurrentIndex(1)
        f.addRow("Place", self.logo_corner)
        self.logo_size = QSlider(Qt.Horizontal)
        self.logo_size.setRange(3, 40)
        self.logo_size.setValue(12)
        f.addRow("Size", self.logo_size)
        self.logo_op = QSlider(Qt.Horizontal)
        self.logo_op.setRange(10, 100)
        self.logo_op.setValue(85)
        f.addRow("Visible", self.logo_op)
        for w in (self.logo_corner,):
            w.currentIndexChanged.connect(self._logo_look)
        for w in (self.logo_size, self.logo_op):
            w.valueChanged.connect(self._logo_look)
        f = section(_t("Sound"))
        self.mic = QComboBox()
        f.addRow("Microphone / mixer", self.mic)
        self.mic_ch = QComboBox()
        self.mic_ch.setToolTip(_t("A mixer or audio interface with many inputs: choose which inputs to use"))
        f.addRow("Inputs", self.mic_ch)
        self.mic_level = QProgressBar()
        self.mic_level.setRange(0, 100)
        self.mic_level.setTextVisible(False)
        self.mic_level.setFixedHeight(6)
        f.addRow("", self.mic_level)
        self.sys = QComboBox()
        self.sys.setToolTip("The sound of the computer (game, video, call) or a second mixer. Linux: choose "
                            "'Monitor of …'. Windows: 'Stereo Mix' (switch it on in the sound settings). Mac: a "
                            "loopback device such as BlackHole.")
        f.addRow("Computer sound", self.sys)
        self.sys_ch = QComboBox()
        self.sys_ch.setToolTip(self.mic_ch.toolTip())
        f.addRow("Inputs", self.sys_ch)
        self.sys_level = QProgressBar()
        self.sys_level.setRange(0, 100)
        self.sys_level.setTextVisible(False)
        self.sys_level.setFixedHeight(6)
        f.addRow("", self.sys_level)
        self.ch_rows = ((self.mic_ch, f), (self.sys_ch, f))
        self.mic.currentIndexChanged.connect(self._sound_changed)
        self.sys.currentIndexChanged.connect(self._sound_changed)
        f = section(_t("Video"))
        self.size_cb = QComboBox()
        self.size_cb.addItems(list(live.SIZES))
        self.size_cb.currentIndexChanged.connect(self._size_changed)
        f.addRow("Size", self.size_cb)
        self.fps_cb = QComboBox()
        self.fps_cb.addItems(["30", "60"])
        self.fps_cb.currentIndexChanged.connect(lambda _i: setattr(self.studio, "fps", int(self.fps_cb.currentText())))
        f.addRow("Frames a second", self.fps_cb)
        self.enc_cb = QComboBox()
        self.enc_cb.addItem("Processor (x264)", "libx264")
        self.enc_cb.setToolTip(_t("The graphics chip makes the video with less work for the processor (faster games)."))
        f.addRow("Made by", self.enc_cb)
        self.also_rec = QCheckBox(_t("Also record to a file while live"))
        self.also_rec.setChecked(True)
        f.addRow(self.also_rec)
        self.folder = QPushButton()
        self._set_folder(recordings_dir())
        self.folder.clicked.connect(self._folder)
        f.addRow("Save in", self.folder)
        self.notes = QLabel("")
        self.notes.setWordWrap(True)
        self.notes.setStyleSheet("color:#F0B36A;")
        sv.addWidget(self.notes)
        sv.addStretch(1)
        for cb in sw.findChildren(QComboBox):       # long screen / window / device names must not widen the panel
            cb.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            cb.setMinimumContentsLength(8)
        side.setWidget(sw)
        root.addWidget(side)
        # ---- right: preview and buttons
        rv = QVBoxLayout()
        self.canvas = Canvas(self.studio, self)
        self.studio.frame.connect(self.canvas.show_image)
        rv.addWidget(self.canvas, 1)
        show = QHBoxLayout()
        show.addWidget(QLabel(_t("Show:")))
        self.show_btns = []
        for k, label in [(None, "Everyone (0)")] + [(i, str(i + 1)) for i in range(MAX_CAMS)]:
            b = QPushButton(label)
            b.setCheckable(True)
            b.setToolTip(_t("Show this camera big (key ") + ("0" if k is None else str(k + 1)) + ")")
            b.clicked.connect(lambda _c=False, kk=k: self.show_cam(kk))
            show.addWidget(b)
            self.show_btns.append((k, b))
        show.addStretch(1)
        rv.addLayout(show)
        self.show_timer = QTimer(self, interval=250, timeout=self._show_state)
        self.show_timer.start()
        bar = QHBoxLayout()
        b = QPushButton(_t("Connections …"))
        b.setToolTip(_t("Your YouTube, Twitch, Facebook, Instagram, TikTok, Kick, X, LinkedIn …"))
        b.clicked.connect(self.connections)
        bar.addWidget(b)
        b = QPushButton(_t("Viewer window"))
        b.setToolTip(_t("A second window with exactly what the viewers see"))
        b.clicked.connect(self.show_viewer)
        bar.addWidget(b)
        self.state = QLabel("")
        bar.addWidget(self.state, 1)
        self.rec_btn = QPushButton(_t("●  Record"))
        self.rec_btn.clicked.connect(lambda: self.toggle("record"))
        bar.addWidget(self.rec_btn)
        self.live_btn = QPushButton(_t("◉  Go live"))
        ui.primary(self.live_btn)
        self.live_btn.clicked.connect(lambda: self.toggle("live"))
        bar.addWidget(self.live_btn)
        rv.addLayout(bar)
        root.addLayout(rv, 1)
        _glass_window(self, "Digonto Live - record or go live", body, win)
        self.timer = QTimer(self, interval=500, timeout=self._watch)
        self._fill_sources()
        self._size_changed()
        self.mdev = QMediaDevices(self)                  # a camera / microphone plugged in or out: lists follow
        self.mdev.videoInputsChanged.connect(self._fill_cameras)
        self.mdev.audioInputsChanged.connect(self._fill_sound)
        self._fill_cameras(first=True)
        self._fill_sound(first=True)
        self.canvas.picked.connect(self.which.setCurrentIndex)
        self._update_targets()
        self.studio.capturing = True
        threading.Thread(target=self._find_encoders, daemon=True).start()

    # ---- settings
    def _note(self, text):
        self.notes.setText(text)

    def _fill_sources(self):
        keep = [x for x in self._all_sources if x[1][0] == "area"]       # parts of the screen picked before
        self._all_sources = [x for x in self.studio.list_sources() if x[1][0] not in ("pick",)] + keep
        self._kind_changed()

    def _kind_changed(self, *_):
        """fill the second list with the screens, the windows or the picked parts; cameras only: how many"""
        kind = self.kind.currentData() or "screen"
        cur = self.src.currentData()
        self.ncams.setVisible(kind == "none")
        self.src.setVisible(kind != "none")
        if kind == "none":
            self._src_changed()
            return
        want = {"screen": ("screen",), "window": ("window", "portal"), "pick": ("area",)}[kind]
        items = [(label, data) for label, data in self._all_sources if data[0] in want]
        self.src.blockSignals(True)
        self.src.clear()
        for label, data in items:
            self.src.addItem(label.split(": ", 1)[-1] if kind != "pick" else label, data)
        if kind == "pick":
            self.src.addItem(_t("Drag around a window or area …"), ("pick", 0))
        if kind == "window" and not items:
            self.src.addItem(_t("No windows to choose here"), None)
            self._note(_t("This system does not let apps list single windows (Wayland, or on a Mac without the Screen Recording "
                          "permission). Choose 'Part of the screen' and drag around the window instead."))
        k = self.src.findData(cur) if cur is not None else -1
        self.src.setCurrentIndex(max(0, k))
        self.src.blockSignals(False)
        if kind == "pick" and not items:
            self._pick_area()
            return
        self._src_changed()

    def _ncams_changed(self, *_):
        """cameras only, 1 to 6: switch that many cameras on (free devices in order), the rest off, then place them"""
        n = self.ncams.currentData() or 1
        cams = self.studio.cams
        used = {c.dev_id for c in cams[:n] if c.on}
        free = [d for d in self.cam_devs if bytes(d.id()) not in used]
        for k, c in enumerate(cams):
            if k < n and not c.on and free:
                c.set_device(free.pop(0))
            elif k >= n and c.on:
                c.set_device(None)
        on = sum(1 for c in cams if c.on)
        if on < n:
            self._note(f"{n} " + _t("cameras chosen but only") + f" {on} " + _t("found. Plug in more cameras and press ⟳."))
        if on == 1:
            c = next(c for c in cams if c.on)
            c.size, c.pos = 0.85, (0.5, 0.55)
        elif on > 1:
            self.studio.arrange("row" if on == 2 else "grid")
        self._fill_cameras()
        self._sound_changed()

    def _src_changed(self, *_):
        if self.kind.currentData() == "none":
            data = ("none", 0)
        else:
            data = self.src.currentData()
            if data is None:                     # "no windows here": keep showing nothing new
                return
        if data[0] == "pick":
            self._pick_area()
            return
        self.studio.set_source(tuple(data))
        self.bg_btn.setVisible(data[0] == "none")
        c = self.studio.cams[0]
        if data[0] == "none":
            self._ncams_changed()

    def _pick_area(self):
        """drag a box around the window (or any part of the screen) to show; works where only whole screens can be captured"""
        screen = QGuiApplication.screenAt(self.mapToGlobal(self.rect().center())) or QGuiApplication.primaryScreen()
        n = max(0, QGuiApplication.screens().index(screen)) if screen in QGuiApplication.screens() else 0
        self.hide()
        self._picker = AreaPicker(screen)

        def done(r):
            self.show()
            self.raise_()
            if not r:
                if not any(x[1][0] == "area" for x in self._all_sources):
                    self.kind.setCurrentIndex(0)             # nothing picked: back to the full screen
                return
            data = ("area", (n,) + tuple(r))
            label = _t("Part of the screen") + f" ({r[2]}×{r[3]})"
            if not any(x[1] == data for x in self._all_sources):
                self._all_sources.append((label, data))
            self.src.blockSignals(True)
            self.src.clear()
            for lb, d in self._all_sources:
                if d[0] == "area":
                    self.src.addItem(lb, d)
            self.src.addItem(_t("Drag around a window or area …"), ("pick", 0))
            self.src.setCurrentIndex(self.src.findData(data))
            self.src.blockSignals(False)
            self._src_changed()
        self._picker.picked.connect(done)
        QTimer.singleShot(250, self._picker.showFullScreen)

    def _bg_colour(self):
        c = QColorDialog.getColor(self.studio.bg_colour, self, "Background colour")
        if c.isValid():
            self.studio.bg_colour = c

    # ---- cameras
    def _cam_label(self, k):
        c = self.studio.cams[k]
        name = next((d.description() for d in self.cam_devs if bytes(d.id()) == c.dev_id), "") if c.on else ""
        return f"Camera {k + 1}" + (f" - {name}" if name else " (off)")

    def _fill_cameras(self, first=False):
        self.cam_devs = list(QMediaDevices.videoInputs())
        ids = {bytes(d.id()) for d in self.cam_devs}
        for k, c in enumerate(self.studio.cams):           # a camera that was unplugged goes off
            if c.on and c.dev_id and c.dev_id not in ids and not isinstance(c.frame, QImage):
                c.set_device(None)
                self._note(f"Camera {k + 1} was unplugged.")
        if first and self.cam_devs and not self.studio.cams[0].on:
            dc = QMediaDevices.defaultVideoInput()
            self.studio.cams[0].set_device(dc if not dc.isNull() else self.cam_devs[0])
        k = max(0, self.which.currentIndex())
        self.which.blockSignals(True)
        self.which.clear()
        for i in range(MAX_CAMS):
            self.which.addItem(self._cam_label(i))
        self.which.setCurrentIndex(k)
        self.which.blockSignals(False)
        self._which_changed(k)

    def _which_changed(self, k):
        if k < 0:
            return
        self.studio.selected = k
        c = self.studio.cams[k]
        widgets = (self.cam, self.rm_bg, self.shape, self.size_sl, self.mirror)
        for w in widgets:
            w.blockSignals(True)
        self.cam.clear()
        self.cam.addItem("Off", b"")
        used = {x.dev_id for i, x in enumerate(self.studio.cams) if i != k and x.on}
        for d in self.cam_devs:
            did = bytes(d.id())
            self.cam.addItem(d.description() + ("  (used by another camera)" if did in used else ""), did)
        self.cam.setCurrentIndex(max(0, self.cam.findData(c.dev_id)) if c.on else 0)
        self.rm_bg.setChecked(c.remove_bg and self.rm_bg.isEnabled())
        self.shape.setCurrentIndex(c.shape)
        self.size_sl.setValue(int(c.size * 100))
        self.mirror.setChecked(c.mirror)
        for w in widgets:
            w.blockSignals(False)
        self._fill_voice()
        self.canvas.update()

    def _cam_changed(self, idx):
        k = self.studio.selected
        did = self.cam.itemData(idx) or b""
        dev = next((d for d in self.cam_devs if bytes(d.id()) == did), None)
        if dev is not None and any(x.on and x.dev_id == did for i, x in enumerate(self.studio.cams) if i != k):
            self._note("That camera is already used - one device can be one camera only.")
            self._which_changed(k)
            return
        self.studio.cams[k].set_device(dev)
        self.which.setItemText(k, self._cam_label(k))
        self._sound_changed()
        on = sum(1 for c in self.studio.cams if c.on)
        if on >= 3 and self.rm_bg.isChecked():
            self._note(f"{on} cameras with background removal need a strong computer. If the picture stutters, "
                       "switch the removal off for some cameras.")

    def _cam_look(self, *_):
        c = self.studio.cams[self.studio.selected]
        c.remove_bg = self.rm_bg.isChecked()
        c.shape = self.shape.currentIndex()
        c.size = self.size_sl.value() / 100
        c.mirror = self.mirror.isChecked()
        if c.matter:
            c.matter.reset()
        self.canvas.update()

    def _corner(self, cx, cy):
        s = self.studio
        c = s.cams[s.selected]
        W, H = s.size
        r = c.rect(W, H)
        m = H * 0.03
        x = (m + r.width() / 2) / W if cx == 0 else (W - m - r.width() / 2) / W
        y = (m + r.height() / 2) / H if cy == 0 else (H - m - r.height() / 2) / H
        if c.shape == 0:                     # cut-out: stand on the bottom edge
            y = (r.height() / 2) / H if cy == 0 else (H - r.height() / 2) / H
        c.pos = (x, y)
        self.canvas.update()

    def _arrange(self, mode):
        if not any(c.on for c in self.studio.cams):
            self._note("Switch on at least one camera first.")
            return
        self.studio.arrange(mode)
        self._which_changed(self.studio.selected)

    def _size_changed(self, *_):
        if self.on_air:
            return
        self.studio.size = live.SIZES[self.size_cb.currentText()]
        self.canvas.update()

    # ---- switching and voices
    def show_cam(self, k):
        self.studio.show_camera(k)
        self._show_state()

    def keyPressEvent(self, e):
        if Qt.Key_0 <= e.key() <= Qt.Key_6 and not isinstance(self.focusWidget(), QLineEdit):
            k = e.key() - Qt.Key_0
            self.show_cam(None if k == 0 else k - 1)
            return
        super().keyPressEvent(e)

    def _show_state(self):
        for k, b in self.show_btns:
            b.setEnabled(k is None or self.studio.cams[k].on)
            b.setChecked(self.studio.featured == k)

    def _switch_mode(self, i):
        self.studio.auto = i == 1
        if self.studio.auto:
            self._listen()
            if not any(c.on and c.voice for c in self.studio.cams):
                self.voice_note.setText("Pair each camera with its microphone (Camera > Voice) or use 'Find it'.")
        else:
            self.voice_note.setText("")

    def _voice_items(self):
        items = [("Not paired", None)]
        for d in self.mic_devs:
            did = bytes(d.id())
            n = d.maximumChannelCount()
            items.append((f"{d.description()} (all inputs)" if n > 2 else d.description(), (did, None)))
            if n > 2:
                items += [(f"{d.description()} - input {k}", (did, k)) for k in range(1, min(n, 32) + 1)]
        return items

    def _fill_voice(self):
        c = self.studio.cams[self.studio.selected]
        self.voice_cb.blockSignals(True)
        self.voice_cb.clear()
        sel = 0
        for i, (label, key) in enumerate(self._voice_items()):
            self.voice_cb.addItem(label, key)
            if key == c.voice:
                sel = i
        self.voice_cb.setCurrentIndex(sel)
        self.voice_cb.blockSignals(False)

    def _voice_changed(self, _i):
        c = self.studio.cams[self.studio.selected]
        key = self.voice_cb.currentData()
        c.voice = tuple(key) if key else None
        if c.voice and not c.on:
            self._note("Choose a camera device first, then its voice.")
        if self.on_air and c.voice and c.voice[0] not in {sd.dev_id for sd in self.sounds}:
            self._note("This microphone is not part of the running stream: pair it before going live.")
        self._sound_changed()

    def _detector(self):
        if self.studio.voice is None:
            why = voice.available()
            if why:
                self.voice_note.setText(why)
                return None
            try:
                self.studio.voice = voice.VoiceDetector()
            except Exception as e:  # noqa: BLE001
                self.voice_note.setText(f"Voice AI: {e}")
                return None
        return self.studio.voice

    def _listen(self):
        """each open sound device listens (for the voice AI) to the inputs paired with a camera"""
        det = self._detector() if any(c.voice for c in self.studio.cams) else self.studio.voice
        for sd in self.sounds:
            sd.listen = {c.voice[1] for c in self.studio.cams if c.on and c.voice and c.voice[0] == sd.dev_id}
            sd.detector = det

    def _find_voice(self):
        if self.on_air:
            self._note("Pair the voices before going live.")
            return
        det = self._detector()
        if det is None:
            return
        k = self.studio.selected
        if not self.studio.cams[k].on:
            self._note("Choose a camera device first.")
            return
        extra = []                                  # listen to every input of every sound device
        open_ids = {sd.dev_id for sd in self.sounds}
        for d in self.mic_devs:
            if bytes(d.id()) not in open_ids:
                try:
                    extra.append(Sound(d, self))
                except Exception:  # noqa: BLE001
                    pass
        everyone = self.sounds + extra
        keys = []
        for sd in everyone:
            n = sd.fmt.channelCount()
            sd.listen = {None} if n <= 2 else set(range(1, n + 1))
            sd.detector = det
            keys += [(sd.dev_id, ch) for ch in sd.listen]
        det.forget(keys)
        score = {key: 0.0 for key in keys}
        self.find_btn.setEnabled(False)
        t0 = time.monotonic()

        def tick():
            left = 4.0 - (time.monotonic() - t0)
            for key in keys:
                talking, level, prob = det.status(key)
                if talking:
                    score[key] += prob * (level + 60)        # a clear, loud voice wins
            if left > 0:
                self.find_btn.setText(f"Listening … speak now ({int(left) + 1})")
                return
            timer.stop()
            for sd in extra:
                sd.stop()
                sd.deleteLater()
            self.find_btn.setEnabled(True)
            self.find_btn.setText(_t("Find it: the person on this camera speaks now"))
            best = max(score, key=score.get) if score else None
            if not best or score[best] <= 0:
                self._note("No voice heard. Speak closer to the microphone and try again.")
                self._listen()
                return
            self.studio.cams[k].voice = best
            self._fill_voice()
            self._note(f"Camera {k + 1} is paired with: {self.voice_cb.currentText()}")
            self._sound_changed()
        timer = QTimer(self, interval=100, timeout=tick)
        timer.start()

    # ---- logo
    def _choose_logo(self):
        f, _ = QFileDialog.getOpenFileName(self, _t("Logo"), os.path.expanduser("~"),
                                           "Logos (*.png *.svg *.webp *.jpg *.jpeg)")
        if f:
            self._set_logo(f)

    def _set_logo(self, path):
        self.studio.set_logo(path)
        self.logo_btn.setText(os.path.basename(path) if path else "Choose PNG or SVG …")
        self.logo_rm.setEnabled(bool(path))
        self._logo_look()
        try:
            from PySide6.QtCore import QSettings
            QSettings("Digonto", "Video").setValue("live/logo", path)
        except Exception:  # noqa: BLE001
            pass

    def _logo_look(self, *_):
        lg = self.studio.logo
        lg["corner"] = CORNERS[self.logo_corner.currentText()]
        lg["size"] = self.logo_size.value() / 100
        lg["opacity"] = self.logo_op.value() / 100

    # ---- sound
    def _fill_sound(self, first=False):
        if self.on_air:
            self._note("A sound device was plugged in or out. The lists update after this recording / stream.")
            self.sound_dirty = True
            return
        self.sound_dirty = False
        self.mic_devs = list(QMediaDevices.audioInputs())
        keep = [cb.currentData() for cb in (self.mic, self.sys)]
        for cb, none in ((self.mic, "No microphone"), (self.sys, "None")):
            cb.blockSignals(True)
            cb.clear()
            cb.addItem(none, b"")
            for d in self.mic_devs:
                cb.addItem(d.description(), bytes(d.id()))
        if first:
            dflt = bytes(QMediaDevices.defaultAudioInput().id())
            self.mic.setCurrentIndex(max(0, self.mic.findData(dflt)))
            for k, d in enumerate(self.mic_devs):
                low = d.description().lower()
                if "monitor" in low or "stereo mix" in low:
                    self.sys.setCurrentIndex(k + 1)
                    break
        else:
            for cb, did in zip((self.mic, self.sys), keep):
                k = cb.findData(did) if did else 0
                if did and k < 0:
                    self._note("A sound device was unplugged.")
                cb.setCurrentIndex(max(0, k))
        for cb in (self.mic, self.sys):
            cb.blockSignals(False)
        self._sound_changed()
        self._fill_voice()

    def _sound_changed(self, *_):
        if self.on_air:
            return
        for sd in self.sounds:
            sd.stop()
            sd.deleteLater()
        self.sounds = []
        opened = {}
        for cb, ch, bar in ((self.mic, self.mic_ch, self.mic_level), (self.sys, self.sys_ch, self.sys_level)):
            bar.setValue(0)
            ch.blockSignals(True)
            ch.clear()
            ch.blockSignals(False)
            self._show_row(ch, False)
            did = cb.currentData()
            if not did or did in opened:
                continue
            sd = self._open_sound(did)
            if sd is None:
                continue
            opened[did] = sd
            sd.level.connect(lambda v, b=bar: b.setValue(int(v * 100)))
            n = sd.fmt.channelCount()
            if n > 2:                                    # a mixer / interface with many inputs
                for label, pick in live.channel_choices(n):
                    ch.addItem(label, pick)
                ch.currentIndexChanged.connect(lambda _i, snd=sd, c=ch: setattr(snd, "pick", c.currentData()))
                self._show_row(ch, True)
        for c in self.studio.cams:                       # paired microphones are in the stream too (all inputs)
            if c.on and c.voice and c.voice[0] not in opened:
                sd = self._open_sound(c.voice[0])
                if sd is not None:
                    opened[c.voice[0]] = sd
        self._listen()

    def _open_sound(self, did):
        dev = next((d for d in self.mic_devs if bytes(d.id()) == did), None)
        if dev is None:
            return None
        try:
            sd = Sound(dev, self)
        except Exception as e:  # noqa: BLE001
            self._note(f"Sound: {e}")
            return None
        self.sounds.append(sd)
        return sd

    def _show_row(self, w, on):
        w.setVisible(on)
        for _w, form in self.ch_rows:
            lab = form.labelForField(w)
            if lab is not None:
                lab.setVisible(on)

    def _set_folder(self, d):
        self.rec_dir = d
        self.folder.setText(os.path.basename(d.rstrip("/\\")) or d)
        self.folder.setToolTip(f"Recordings are saved in {d} - click to change")

    def _folder(self):
        d = QFileDialog.getExistingDirectory(self, _t("Save recordings in"), self.rec_dir)
        if d:
            self._set_folder(d)

    def _find_encoders(self):
        encs = live.encoders()
        QTimer.singleShot(0, self, lambda: self._got_encoders(encs))

    def _got_encoders(self, encs):
        self.enc_cb.clear()
        for name, label in encs:
            self.enc_cb.addItem(label, name)

    def _update_targets(self):
        t = live.ready_targets(live.load_connections())
        names = ", ".join(live.PLATFORM[p]["name"] for p, _u in t)
        self.live_btn.setToolTip(f"Go live on: {names}" if names else "Set up your connections first")
        if not self.on_air:
            self.state.setText(f"Live on: {names}" if names else "No connection yet - click Connections …")

    def connections(self):
        if self.on_air == "live":
            QMessageBox.information(self, _t("Live"), "Stop the live stream first to change the connections.")
            return
        Connections(self).exec()
        self._update_targets()

    def show_viewer(self):
        if self.viewer is None:
            self.viewer = Viewer(self.studio, self)
        self.viewer.show()
        self.viewer.raise_()

    # ---- on air
    def toggle(self, what):
        if self.busy:
            return
        if self.on_air:
            self.stop()
            return
        targets = []
        if what == "live":
            conns = live.load_connections()
            targets = live.ready_targets(conns)
            if not targets:
                self.connections()
                targets = live.ready_targets(live.load_connections())
                if not targets:
                    return
        record = what == "record" or self.also_rec.isChecked()
        self.rec_path = None
        if record:
            stamp = time.strftime("%Y-%m-%d %H-%M-%S")
            folder = self.rec_dir
            try:
                os.makedirs(folder, exist_ok=True)
            except OSError as e:
                QMessageBox.warning(self, _t("Record"), f"Cannot use the folder: {e}")
                return
            self.rec_path = os.path.join(folder, f"Digonto Live {stamp}.mkv")
        feeds = [s.new_feed() for s in self.sounds]
        enc = live.Encoder(self.studio.size, self.studio.fps, targets, self.rec_path, feeds,
                           self.enc_cb.currentData() or "libx264")
        try:
            enc.start()
        except Exception as e:  # noqa: BLE001
            for s in self.sounds:
                s.feed = None
            QMessageBox.warning(self, _t("Live studio"), live.hide_key(str(e), live.load_connections()))
            return
        self.studio.encoder = enc
        self.on_air = what
        self.started = time.monotonic()
        for w in (self.size_cb, self.fps_cb, self.enc_cb, self.mic, self.sys, self.also_rec, self.mic_ch,
                  self.sys_ch):
            w.setEnabled(False)
        (self.live_btn if what == "live" else self.rec_btn).setText(_t("■  Stop"))
        (self.rec_btn if what == "live" else self.live_btn).setEnabled(False)
        if what == "live":
            self.show_viewer()
        self.timer.start()
        self._watch()

    def _watch(self):
        enc = self.studio.encoder
        if enc is None:
            return
        t = int(time.monotonic() - self.started)
        clock = f"{t // 3600:02d}:{t % 3600 // 60:02d}:{t % 60:02d}"
        st = enc.stats
        ok = [live.PLATFORM[p]["name"] for p, _u in enc.targets if p not in st["failed"]]
        bad = [live.PLATFORM[p]["name"] for p in st["failed"]]
        parts = [("🔴 LIVE " if self.on_air == "live" else "⏺ REC ") + clock]
        if ok:
            parts.append("on " + ", ".join(ok))
        if bad:
            parts.append("⚠ lost: " + ", ".join(bad) + " (check the key / internet)")
        if self.rec_path:
            parts.append("recording")
        if st.get("speed") and st["speed"] < 0.9 and t > 5:
            parts.append(f"⚠ the computer is too slow ({st['speed']:.2f}×): choose 720p or the graphics chip")
        text = "  ·  ".join(parts)
        self.state.setText(text)
        if self.viewer:
            self.viewer.status.setText(text)
        if not enc.alive and t > 1:
            err = live.hide_key(st.get("error") or "", live.load_connections())
            self.stop()
            QMessageBox.warning(self, _t("Live studio"), "The stream / recording stopped:\n\n" + (err or "unknown"))
        elif enc.targets and len(st["failed"]) == len(enc.targets) and not self.rec_path:
            self.stop()
            QMessageBox.warning(self, _t("Live studio"), "No platform accepted the stream. Check the server address and "
                                "stream key in Connections, and that the platform is ready to receive it.")

    def stop(self):
        enc = self.studio.encoder
        if enc is None:
            return
        self.timer.stop()
        self.studio.encoder = None
        self.busy = True
        self.state.setText(_t("Finishing …"))
        self.live_btn.setEnabled(False)
        self.rec_btn.setEnabled(False)
        rec = self.rec_path

        def work():
            enc.stop()
            out = live.finish_recording(rec, rec[:-4] + ".mp4") if rec and os.path.exists(rec) else ""
            QTimer.singleShot(0, self, lambda: self._stopped(out))
        threading.Thread(target=work, daemon=True).start()

    def _stopped(self, out):
        self.busy = False
        self.on_air = None
        for s in self.sounds:
            s.feed = None
        for w in (self.size_cb, self.fps_cb, self.enc_cb, self.mic, self.sys, self.also_rec, self.live_btn,
                  self.rec_btn, self.mic_ch, self.sys_ch):
            w.setEnabled(True)
        self.live_btn.setText(_t("◉  Go live"))
        self.rec_btn.setText(_t("●  Record"))
        if getattr(self, "sound_dirty", False):
            self._fill_sound()
        self._update_targets()
        if out and os.path.exists(out):
            self.last_recording = out
            r = QMessageBox.question(self, _t("Recording saved"), f"Saved:\n{out}\n\nPut it into your project to edit it?")
            if r == QMessageBox.Yes:
                self.win.add_files([out])

    def closeEvent(self, e):
        if self.on_air:
            if QMessageBox.question(self, _t("Live studio"), "Stop the recording / live stream and close?") \
                    != QMessageBox.Yes:
                e.ignore()
                return
            enc = self.studio.encoder
            self.studio.encoder = None
            if enc:
                enc.stop()
                if self.rec_path and os.path.exists(self.rec_path):
                    live.finish_recording(self.rec_path, self.rec_path[:-4] + ".mp4")
        for s in self.sounds:
            s.stop()
        self.studio.shutdown()
        if self.viewer:
            self.viewer.close()
        super().closeEvent(e)
        self.win.live = None
