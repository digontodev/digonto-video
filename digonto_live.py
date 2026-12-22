"""Digonto Video - Live studio: record yourself and your screen (or one window), and/or stream it live to YouTube,
Twitch, Facebook, Instagram, TikTok, Kick, X, LinkedIn or any RTMP server, all at once.

Your camera picture can have its background removed by the offline AI (just you, in any corner, over the game or the
screen), or sit in a circle / rounded box. A second window shows exactly what the viewers get.
"""
import os
import sys
import threading
import time

from PySide6.QtCore import QObject, QRectF, QStandardPaths, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QGuiApplication, QImage, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtMultimedia import (QAudioFormat, QAudioSource, QCamera, QMediaCaptureSession,
                                  QMediaDevices, QScreenCapture, QVideoSink, QWindowCapture)
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QDialog, QFileDialog, QFormLayout, QGridLayout,
                               QHBoxLayout, QLabel, QLineEdit, QMessageBox, QProgressBar, QPushButton, QScrollArea,
                               QSlider, QToolButton, QVBoxLayout, QWidget)

import digonto_ui as ui
from videokit import live, matting

try:
    import digonto_frame as F
    _SUN, _PINK = F.theme_colour(F.SUN), F.theme_colour(F.PINK)
except Exception:  # noqa: BLE001
    _SUN, _PINK = "#D8456A", "#7B2A74"

SHAPES = ["Cut-out (just me)", "Circle", "Rounded box", "Box"]
MAX_CAMS = 6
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

    def rect(self, W, H, img=None):
        """where this camera goes on a W x H picture"""
        if img is None:
            with self.lock:
                img = self.image
        ar = (img.width() / max(1, img.height())) if img is not None else 16 / 9
        if self.shape == 1:
            ar = 1.0
        h = H * self.size
        w = h * ar
        if w > W * 0.95:
            w = W * 0.95
            h = w / ar
        cx, cy = self.pos
        x = min(max(0.0, cx * W - w / 2), W - w)
        y = min(max(0.0, cy * H - h / 2), H - h)
        return QRectF(x, y, w, h)

    def draw(self, p, W, H):
        with self.lock:
            cam = self.image
        if not self.on or cam is None:
            return
        r = self.rect(W, H, cam)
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
        self.bg_colour = QColor("#15102F")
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
        out.append(("Only my cameras", ("none", 0)))
        return out

    def set_source(self, src):
        self.source = src
        self.screen_cap.setActive(False)
        self.window_cap.setActive(False)
        self.scr_session.setScreenCapture(None)
        self.scr_session.setWindowCapture(None)
        with self.lock:
            self.screen_frame = None
        kind, k = src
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

    def compose(self):
        W, H = self.size
        canvas = QImage(W, H, QImage.Format_RGB32)
        with self.lock:
            sf = self.screen_frame
        p = QPainter(canvas)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.setRenderHint(QPainter.Antialiasing)
        scr = self._to_image(sf) if self.source[0] != "none" else None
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
            self.setToolTip("Drag your camera picture to where you want it")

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
                r = c.rect(a.width(), a.height())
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
            r = c.rect(a.width(), a.height())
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


class Viewer(QDialog):
    """what the viewers see (the exact picture that goes out), with the live status"""

    def __init__(self, studio, parent=None):
        super().__init__(parent)
        self.setWindowTitle("What viewers see")
        self.setWindowFlag(Qt.Window, True)
        self.resize(960, 600)
        v = QVBoxLayout(self)
        v.setContentsMargins(8, 8, 8, 8)
        self.canvas = Canvas(None, self)
        v.addWidget(self.canvas, 1)
        self.status = QLabel("Not on air")
        self.status.setWordWrap(True)
        v.addWidget(self.status)
        studio.frame.connect(self.canvas.show_image)


class Connections(QDialog):
    """your social media: the server address and stream key of each (stored only on this computer)"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Live connections")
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
            url.setPlaceholderText("Server (rtmp:// or rtmps://)")
            key = QLineEdit(c["key"])
            key.setPlaceholderText("Stream key")
            key.setEchoMode(QLineEdit.Password)
            eye = QToolButton()
            eye.setText("👁")
            eye.setCheckable(True)
            eye.setToolTip("Show the key")
            eye.toggled.connect(lambda s, k=key: k.setEchoMode(QLineEdit.Normal if s else QLineEdit.Password))
            get = QPushButton("Get key")
            get.setToolTip(pf["help"])
            get.setEnabled(bool(pf["page"]))
            get.clicked.connect(lambda _c=False, u=pf["page"]: QDesktopServices.openUrl(QUrl(u)))
            state = QLabel("")
            help_ = QLabel(pf["help"])
            help_.setWordWrap(True)
            help_.setStyleSheet("color:#9F8BB5; font-size:11px;")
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
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        ok = QPushButton("Save")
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
                st.setText("⚠ server")
            elif not key.text().strip():
                st.setText("⚠ key")
            else:
                st.setText("✓ ready")

    def _save(self):
        self.data = self._collect()
        try:
            live.save_connections(self.data)
        except OSError as e:
            QMessageBox.warning(self, "Live connections", f"Could not save: {e}")
            return
        self.accept()


class LiveWindow(QDialog):
    """the Live studio window (File > Live studio)"""

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("Live studio - record or go live")
        self.setWindowFlag(Qt.Window, True)
        self.resize(1180, 720)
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
        root = QHBoxLayout(self)
        # ---- left: settings
        side = QScrollArea()
        side.setWidgetResizable(True)
        side.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        side.setFixedWidth(360)
        sw = QWidget()
        sv = QVBoxLayout(sw)
        sv.setContentsMargins(4, 4, 8, 4)

        def section(title):
            lab = QLabel(title.upper())
            lab.setStyleSheet("color:#9F8BB5; font-size:11px; font-weight:700; margin-top:8px;")
            sv.addWidget(lab)
            f = QFormLayout()
            sv.addLayout(f)
            return f
        f = section("What to show")
        self.src = QComboBox()
        self.src.currentIndexChanged.connect(self._src_changed)
        again = QToolButton()
        again.setText("⟳")
        again.setToolTip("Look again for screens and windows")
        again.clicked.connect(self._fill_sources)
        r = QHBoxLayout()
        r.addWidget(self.src, 1)
        r.addWidget(again)
        f.addRow(r)
        self.bg_btn = QPushButton("Background colour …")
        self.bg_btn.clicked.connect(self._bg_colour)
        f.addRow(self.bg_btn)
        f = section("Cameras (up to 6)")
        self.which = QComboBox()
        self.which.setToolTip("The camera you are setting up. Click a camera on the picture to pick it too.")
        self.which.currentIndexChanged.connect(self._which_changed)
        f.addRow("Set up", self.which)
        self.cam = QComboBox()
        self.cam.currentIndexChanged.connect(self._cam_changed)
        f.addRow("Device", self.cam)
        self.rm_bg = QCheckBox("Remove the background (AI, offline)")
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
        self.mirror = QCheckBox("Mirror (like a mirror)")
        self.mirror.setChecked(True)
        self.mirror.toggled.connect(self._cam_look)
        f.addRow(self.mirror)
        pr = QHBoxLayout()
        for label, mode in (("Podcast: side by side", "row"), ("Podcast: grid", "grid")):
            b = QPushButton(label)
            b.setToolTip("Put all cameras that are on next to each other (pick 'Only my cameras' above for a "
                         "podcast without a screen)")
            b.clicked.connect(lambda _c=False, m=mode: self._arrange(m))
            pr.addWidget(b)
        f.addRow(pr)
        f = section("Sound")
        self.mic = QComboBox()
        f.addRow("Microphone / mixer", self.mic)
        self.mic_ch = QComboBox()
        self.mic_ch.setToolTip("A mixer or audio interface with many inputs: choose which inputs to use")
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
        f = section("Video")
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
        self.enc_cb.setToolTip("The graphics chip makes the video with less work for the processor (faster games).")
        f.addRow("Made by", self.enc_cb)
        self.also_rec = QCheckBox("Also record to a file while live")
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
        bar = QHBoxLayout()
        b = QPushButton("Connections …")
        b.setToolTip("Your YouTube, Twitch, Facebook, Instagram, TikTok, Kick, X, LinkedIn …")
        b.clicked.connect(self.connections)
        bar.addWidget(b)
        b = QPushButton("Viewer window")
        b.setToolTip("A second window with exactly what the viewers see")
        b.clicked.connect(self.show_viewer)
        bar.addWidget(b)
        self.state = QLabel("")
        bar.addWidget(self.state, 1)
        self.rec_btn = QPushButton("●  Record")
        self.rec_btn.clicked.connect(lambda: self.toggle("record"))
        bar.addWidget(self.rec_btn)
        self.live_btn = QPushButton("◉  Go live")
        ui.primary(self.live_btn)
        self.live_btn.clicked.connect(lambda: self.toggle("live"))
        bar.addWidget(self.live_btn)
        rv.addLayout(bar)
        root.addLayout(rv, 1)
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
        cur = self.src.currentData()
        self.src.blockSignals(True)
        self.src.clear()
        for label, data in self.studio.list_sources():
            self.src.addItem(label, data)
        k = self.src.findData(cur) if cur else 0
        self.src.setCurrentIndex(max(0, k))
        self.src.blockSignals(False)
        self._src_changed()

    def _src_changed(self, *_):
        data = self.src.currentData() or ("none", 0)
        self.studio.set_source(tuple(data))
        self.bg_btn.setVisible(data[0] == "none")
        c = self.studio.cams[0]
        if data[0] == "none" and c.size < 0.6 and sum(1 for x in self.studio.cams if x.on) <= 1:
            c.size, c.pos = 0.85, (0.5, 0.55)
            self._which_changed(self.studio.selected)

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

    def _sound_changed(self, *_):
        if self.on_air:
            return
        for s in self.sounds:
            s.stop()
        self.sounds = []
        for cb, ch, bar in ((self.mic, self.mic_ch, self.mic_level), (self.sys, self.sys_ch, self.sys_level)):
            bar.setValue(0)
            ch.blockSignals(True)
            ch.clear()
            ch.blockSignals(False)
            self._show_row(ch, False)
            did = cb.currentData()
            dev = next((d for d in self.mic_devs if bytes(d.id()) == did), None) if did else None
            if dev is None:
                continue
            try:
                s = Sound(dev, self)
            except Exception as e:  # noqa: BLE001
                self._note(f"Sound: {e}")
                continue
            s.level.connect(lambda v, b=bar: b.setValue(int(v * 100)))
            n = s.fmt.channelCount()
            if n > 2:                                    # a mixer / interface with many inputs
                for label, pick in live.channel_choices(n):
                    ch.addItem(label, pick)
                ch.currentIndexChanged.connect(lambda _i, snd=s, c=ch: setattr(snd, "pick", c.currentData()))
                self._show_row(ch, True)
            self.sounds.append(s)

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
        d = QFileDialog.getExistingDirectory(self, "Save recordings in", self.rec_dir)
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
            QMessageBox.information(self, "Live", "Stop the live stream first to change the connections.")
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
                QMessageBox.warning(self, "Record", f"Cannot use the folder: {e}")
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
            QMessageBox.warning(self, "Live studio", live.hide_key(str(e), live.load_connections()))
            return
        self.studio.encoder = enc
        self.on_air = what
        self.started = time.monotonic()
        for w in (self.size_cb, self.fps_cb, self.enc_cb, self.mic, self.sys, self.also_rec, self.mic_ch,
                  self.sys_ch):
            w.setEnabled(False)
        (self.live_btn if what == "live" else self.rec_btn).setText("■  Stop")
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
            QMessageBox.warning(self, "Live studio", "The stream / recording stopped:\n\n" + (err or "unknown"))
        elif enc.targets and len(st["failed"]) == len(enc.targets) and not self.rec_path:
            self.stop()
            QMessageBox.warning(self, "Live studio", "No platform accepted the stream. Check the server address and "
                                "stream key in Connections, and that the platform is ready to receive it.")

    def stop(self):
        enc = self.studio.encoder
        if enc is None:
            return
        self.timer.stop()
        self.studio.encoder = None
        self.busy = True
        self.state.setText("Finishing …")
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
        self.live_btn.setText("◉  Go live")
        self.rec_btn.setText("●  Record")
        if getattr(self, "sound_dirty", False):
            self._fill_sound()
        self._update_targets()
        if out and os.path.exists(out):
            self.last_recording = out
            r = QMessageBox.question(self, "Recording saved", f"Saved:\n{out}\n\nPut it into your project to edit it?")
            if r == QMessageBox.Yes:
                self.win.add_files([out])

    def closeEvent(self, e):
        if self.on_air:
            if QMessageBox.question(self, "Live studio", "Stop the recording / live stream and close?") \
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
