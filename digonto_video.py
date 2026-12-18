"""Digonto Video - easy video editor for content creators (YouTube, Shorts, TikTok, Instagram, Facebook).

Clips and pictures on a timeline, cut and trim, titles, background music, speed and fades; export in the right size
for each site with the private ffmpeg, then open the site's upload page. Works offline."""
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from PySide6.QtCore import QObject, QRectF, QSettings, QSize, Qt, QTimer, QUrl, Signal  # noqa: E402
from PySide6.QtGui import QAction, QColor, QDesktopServices, QIcon, QKeySequence, QPixmap  # noqa: E402
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer  # noqa: E402
from PySide6.QtMultimediaWidgets import QGraphicsVideoItem  # noqa: E402
from PySide6.QtWidgets import (QApplication, QCheckBox, QColorDialog, QComboBox, QDialog, QDoubleSpinBox,  # noqa: E402
                               QFileDialog, QFormLayout, QFrame, QGraphicsPixmapItem, QGraphicsScene, QGraphicsView,
                               QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMessageBox,
                               QPlainTextEdit, QProgressBar, QPushButton, QSlider, QSplitter, QStackedWidget,
                               QToolButton, QVBoxLayout, QWidget)

import digonto_ui as ui  # noqa: E402
from videokit import media, model, render  # noqa: E402
from videokit.timeline import Timeline, tc  # noqa: E402

APP_NAME = "Digonto Video"
SLUG = "digonto-video"
VERSION = "1.0.0"
PROJECT_EXT = ".dvid"
MEDIA_FILTER = ("Media (" + " ".join("*" + e for e in model.VIDEO_EXT + model.IMAGE_EXT + model.AUDIO_EXT) + ")"
                ";;Videos (" + " ".join("*" + e for e in model.VIDEO_EXT) + ")"
                ";;Pictures (" + " ".join("*" + e for e in model.IMAGE_EXT) + ")"
                ";;Music and sound (" + " ".join("*" + e for e in model.AUDIO_EXT) + ")")
STILL_SECONDS = 4.0                     # a picture lasts this long when added


class Bridge(QObject):
    """results from background threads, delivered in the window's thread"""
    thumb = Signal(str, bytes)
    wave = Signal(str, list)
    progress = Signal(float)
    done = Signal(bool, str)


def kind_of(path):
    e = os.path.splitext(path)[1].lower()
    if e in model.IMAGE_EXT:
        return "image"
    if e in model.AUDIO_EXT:
        return "audio"
    return "video"


# ------------------------------------------------------------------------------------------------- export --
class ExportDialog(QDialog):
    def __init__(self, win):
        super().__init__(win)
        self.win, self.p = win, win.p
        self.setWindowTitle("Export video")
        self.setMinimumSize(560, 470)
        self.stop = False
        self.br = Bridge()
        self.br.progress.connect(self._progress)
        self.br.done.connect(self._done)
        v = QVBoxLayout(self)
        v.addWidget(QLabel("<b>Where is the video going?</b>  The size and shape are set for that site."))
        self.list = QListWidget()
        for name, (w, h, fps, _crf, url, hint) in render.PRESETS.items():
            it = QListWidgetItem(f"{name}    {w}×{h}  ·  {hint}")
            it.setData(Qt.UserRole, name)
            self.list.addItem(it)
            if name == self.p.preset:
                self.list.setCurrentItem(it)
        if self.list.currentRow() < 0:
            self.list.setCurrentRow(0)
        v.addWidget(self.list, 1)
        row = QHBoxLayout()
        self.path = QLineEdit(self._default_path())
        b = QPushButton("Choose …")
        b.clicked.connect(self._choose)
        row.addWidget(QLabel("Save as"))
        row.addWidget(self.path, 1)
        row.addWidget(b)
        v.addLayout(row)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.hide()
        v.addWidget(self.bar)
        self.msg = QLabel("")
        self.msg.setWordWrap(True)
        v.addWidget(self.msg)
        btns = QHBoxLayout()
        self.folder_btn = QPushButton("Show file")
        self.folder_btn.clicked.connect(lambda: ui.open_external(os.path.dirname(self.out)))
        self.upload_btn = QPushButton("Upload …")
        self.upload_btn.clicked.connect(self._upload)
        for x in (self.folder_btn, self.upload_btn):
            x.hide()
            btns.addWidget(x)
        btns.addStretch(1)
        self.cancel_btn = QPushButton("Close")
        self.cancel_btn.clicked.connect(self._cancel)
        self.go_btn = QPushButton("Export")
        self.go_btn.setDefault(True)
        ui.primary(self.go_btn)
        self.go_btn.clicked.connect(self.start)
        btns.addWidget(self.cancel_btn)
        btns.addWidget(self.go_btn)
        v.addLayout(btns)
        self.out = ""
        self.busy = False

    def _default_path(self):
        base = os.path.splitext(os.path.basename(self.p.path))[0] if self.p.path else "My video"
        folder = QSettings("Digonto", "Video").value("export_dir", os.path.join(os.path.expanduser("~"), "Videos"))
        if not os.path.isdir(folder):
            folder = os.path.expanduser("~")
        return os.path.join(folder, base + ".mp4")

    def _choose(self):
        f, _ = QFileDialog.getSaveFileName(self, "Save video as", self.path.text(), "MP4 video (*.mp4)")
        if f:
            self.path.setText(f if f.lower().endswith(".mp4") else f + ".mp4")

    def _preset(self):
        it = self.list.currentItem()
        return it.data(Qt.UserRole) if it else "YouTube (1080p)"

    def start(self):
        out = self.path.text().strip()
        if not out:
            return
        if not out.lower().endswith(".mp4"):
            out += ".mp4"
        if os.path.exists(out) and QMessageBox.question(self, "Export", f"{os.path.basename(out)} already exists. "
                                                        "Replace it?") != QMessageBox.Yes:
            return
        name = self._preset()
        w, h, fps = render.PRESETS[name][:3]
        self.p.preset, self.p.width, self.p.height, self.p.fps = name, w, h, fps
        self.win.preview_shape()
        miss = self.p.missing_files()
        if miss:
            QMessageBox.warning(self, "Export", "These files are missing:\n" + "\n".join(miss))
            return
        QSettings("Digonto", "Video").setValue("export_dir", os.path.dirname(out))
        self.out, self.stop, self.busy = out, False, True
        self.bar.setValue(0)
        self.bar.show()
        self.go_btn.setEnabled(False)
        self.cancel_btn.setText("Stop")
        self.msg.setText(f"Making {os.path.basename(out)} for {name} …")
        for x in (self.folder_btn, self.upload_btn):
            x.hide()

        def work():
            try:
                ok, m = render.export(self.p, out, progress=self.br.progress.emit, cancel=lambda: self.stop)
            except Exception as e:  # noqa: BLE001
                ok, m = False, str(e)
            self.br.done.emit(ok, m)
        threading.Thread(target=work, daemon=True).start()

    def _progress(self, f):
        self.bar.setValue(int(f * 1000))

    def _done(self, ok, m):
        self.busy = False
        self.go_btn.setEnabled(True)
        self.cancel_btn.setText("Close")
        if ok:
            size = os.path.getsize(self.out) / 1048576
            url = render.PRESETS[self.p.preset][4]
            self.msg.setText(f"Ready: {self.out}  ({size:.1f} MB)." + (
                "  Press Upload: the site's upload page opens - pick this file there." if url else ""))
            self.folder_btn.show()
            self.upload_btn.setVisible(bool(url))
            self.win.toast("Export finished")
        else:
            self.bar.hide()
            self.msg.setText(m)

    def _upload(self):
        url = render.PRESETS[self.p.preset][4]
        if url:
            QDesktopServices.openUrl(QUrl(url))
            ui.open_external(os.path.dirname(self.out))         # the file is ready to drag into the page

    def _cancel(self):
        if self.busy:
            self.stop = True
        else:
            self.accept()

    def closeEvent(self, e):
        if self.busy:
            self.stop = True
        super().closeEvent(e)


# --------------------------------------------------------------------------------------------- inspector --
def spin(lo, hi, step, dec, suffix=""):
    s = QDoubleSpinBox()
    s.setRange(lo, hi)
    s.setSingleStep(step)
    s.setDecimals(dec)
    s.setSuffix(suffix)
    s.setKeyboardTracking(False)
    return s


class Inspector(QStackedWidget):
    """settings of the selected clip, title or music (or of the whole video when nothing is selected)"""

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.loading = False
        self.setMinimumWidth(250)
        self.addWidget(self._project_page())
        self.addWidget(self._clip_page())
        self.addWidget(self._text_page())
        self.addWidget(self._music_page())

    def _page(self, title):
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(12, 10, 12, 10)
        h = QLabel(f"<b>{title}</b>")
        v.addWidget(h)
        f = QFormLayout()
        f.setLabelAlignment(Qt.AlignRight)
        v.addLayout(f)
        return w, v, f

    def _project_page(self):
        w, v, f = self._page("Video")
        self.preset = QComboBox()
        self.preset.addItems(list(render.PRESETS))
        self.preset.currentTextChanged.connect(self._set_preset)
        f.addRow("Made for", self.preset)
        self.info = QLabel("")
        self.info.setWordWrap(True)
        v.addWidget(self.info)
        tip = QLabel("Tips: drop videos, pictures and music on the window. Click the timeline to move the "
                     "playhead, S cuts there. Select an item to change it here.")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#9F8BB5;")
        v.addWidget(tip)
        v.addStretch(1)
        return w

    def _clip_page(self):
        w, v, f = self._page("Clip")
        self.c_name = QLabel("")
        self.c_name.setWordWrap(True)
        v.insertWidget(1, self.c_name)
        self.c_in = spin(0, 86400, 0.1, 2, " s")
        self.c_out = spin(0, 86400, 0.1, 2, " s")
        self.c_speed = spin(0.25, 4.0, 0.25, 2, "×")
        self.c_vol = spin(0, 300, 10, 0, " %")
        self.c_mute = QCheckBox("No sound")
        self.c_fin = spin(0, 10, 0.25, 2, " s")
        self.c_fout = spin(0, 10, 0.25, 2, " s")
        self.c_fit = QComboBox()
        self.c_fit.addItems(["Fit (black bars)", "Fill (crop the edges)"])
        for label, wd in (("Start in file", self.c_in), ("End in file", self.c_out), ("Speed", self.c_speed),
                          ("Volume", self.c_vol), ("", self.c_mute), ("Fade in", self.c_fin), ("Fade out", self.c_fout),
                          ("Frame", self.c_fit)):
            f.addRow(label, wd)
        for s in (self.c_in, self.c_out, self.c_speed, self.c_vol, self.c_fin, self.c_fout):
            s.valueChanged.connect(self._clip_changed)
        self.c_mute.toggled.connect(self._clip_changed)
        self.c_fit.currentIndexChanged.connect(self._clip_changed)
        row = QHBoxLayout()
        for text, fn in (("Cut here (S)", self.win.split), ("Duplicate", self.win.duplicate), ("Remove", self.win.delete)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        v.addLayout(row)
        v.addStretch(1)
        return w

    def _text_page(self):
        w, v, f = self._page("Title")
        self.t_text = QPlainTextEdit()
        self.t_text.setMaximumHeight(80)
        self.t_text.textChanged.connect(self._text_changed)
        v.insertWidget(1, self.t_text)
        self.t_start = spin(0, 86400, 0.1, 2, " s")
        self.t_dur = spin(0.3, 86400, 0.1, 2, " s")
        self.t_size = spin(2, 30, 0.5, 1, " %")
        self.t_pos = QComboBox()
        self.t_pos.addItems(["Bottom", "Middle", "Top"])
        self.t_box = QCheckBox("Dark box behind")
        self.t_bold = QCheckBox("Bold")
        self.t_color = QPushButton("Colour …")
        self.t_color.clicked.connect(self._pick_color)
        for label, wd in (("Starts at", self.t_start), ("Shows for", self.t_dur), ("Letter size", self.t_size),
                          ("Place", self.t_pos), ("", self.t_box), ("", self.t_bold), ("", self.t_color)):
            f.addRow(label, wd)
        for s in (self.t_start, self.t_dur, self.t_size):
            s.valueChanged.connect(self._text_changed)
        self.t_pos.currentIndexChanged.connect(self._text_changed)
        self.t_box.toggled.connect(self._text_changed)
        self.t_bold.toggled.connect(self._text_changed)
        b = QPushButton("Remove title")
        b.clicked.connect(self.win.delete)
        v.addWidget(b)
        v.addStretch(1)
        return w

    def _music_page(self):
        w, v, f = self._page("Music")
        self.m_name = QLabel("")
        self.m_name.setWordWrap(True)
        v.insertWidget(1, self.m_name)
        self.m_start = spin(0, 86400, 0.1, 2, " s")
        self.m_in = spin(0, 86400, 0.1, 2, " s")
        self.m_dur = spin(0.3, 86400, 0.1, 2, " s")
        self.m_vol = spin(0, 200, 5, 0, " %")
        self.m_fin = spin(0, 20, 0.5, 1, " s")
        self.m_fout = spin(0, 20, 0.5, 1, " s")
        self.m_duck = QCheckBox("Quieter while the clips have sound")
        for label, wd in (("Starts at", self.m_start), ("Start in file", self.m_in), ("Length", self.m_dur),
                          ("Volume", self.m_vol), ("Fade in", self.m_fin), ("Fade out", self.m_fout), ("", self.m_duck)):
            f.addRow(label, wd)
        for s in (self.m_start, self.m_in, self.m_dur, self.m_vol, self.m_fin, self.m_fout):
            s.valueChanged.connect(self._music_changed)
        self.m_duck.toggled.connect(self._music_changed)
        b = QPushButton("Remove music")
        b.clicked.connect(self.win.delete)
        v.addWidget(b)
        v.addStretch(1)
        return w

    # ---- show
    def show_for(self, kind, i):
        p = self.win.p
        self.loading = True
        try:
            if kind == "clip" and 0 <= i < len(p.clips):
                c = p.clips[i]
                self.c_name.setText(os.path.basename(c.src) + ("  (picture)" if c.kind == "image" else ""))
                self.c_in.setEnabled(c.kind == "video")
                self.c_speed.setEnabled(c.kind == "video")
                self.c_vol.setEnabled(c.has_audio)
                self.c_mute.setEnabled(c.has_audio)
                self.c_in.setValue(c.src_in)
                self.c_out.setValue(c.src_out)
                self.c_speed.setValue(c.speed)
                self.c_vol.setValue(c.volume * 100)
                self.c_mute.setChecked(c.muted)
                self.c_fin.setValue(c.fade_in)
                self.c_fout.setValue(c.fade_out)
                self.c_fit.setCurrentIndex(1 if c.fit == "fill" else 0)
                self.setCurrentIndex(1)
            elif kind == "text" and 0 <= i < len(p.texts):
                t = p.texts[i]
                self.t_text.setPlainText(t.text)
                self.t_start.setValue(t.start)
                self.t_dur.setValue(t.dur)
                self.t_size.setValue(t.size * 100)
                self.t_pos.setCurrentIndex(0 if t.y > 0.66 else 2 if t.y < 0.34 else 1)
                self.t_box.setChecked(t.box)
                self.t_bold.setChecked(t.bold)
                self.setCurrentIndex(2)
            elif kind == "music" and 0 <= i < len(p.music):
                m = p.music[i]
                self.m_name.setText(os.path.basename(m.src))
                self.m_start.setValue(m.start)
                self.m_in.setValue(m.src_in)
                self.m_dur.setValue(m.dur)
                self.m_vol.setValue(m.volume * 100)
                self.m_fin.setValue(m.fade_in)
                self.m_fout.setValue(m.fade_out)
                self.m_duck.setChecked(m.duck)
                self.setCurrentIndex(3)
            else:
                self.preset.setCurrentText(p.preset)
                self.info.setText(f"{p.width} × {p.height}, {p.fps} frames a second · length {tc(p.duration)} · "
                                  f"{len(p.clips)} clips, {len(p.texts)} titles, {len(p.music)} music")
                self.setCurrentIndex(0)
        finally:
            self.loading = False

    # ---- changes
    def _set_preset(self, name):
        if self.loading or name not in render.PRESETS:
            return
        self.win.snap(("preset",))
        p = self.win.p
        p.preset = name
        p.width, p.height, p.fps = render.PRESETS[name][:3]
        self.win.preview_shape()
        self.win.edited()

    def _clip_changed(self, *_):
        if self.loading:
            return
        kind, i = self.win.tl.sel
        if kind != "clip":
            return
        self.win.snap(("clip", i))
        c = self.win.p.clips[i]
        c.src_in = min(self.c_in.value(), self.c_out.value() - 0.1)
        c.src_out = max(self.c_out.value(), c.src_in + 0.1)
        if c.kind == "video" and c.src_len:
            c.src_out = min(c.src_out, c.src_len)
        c.speed = self.c_speed.value()
        c.volume = self.c_vol.value() / 100
        c.muted = self.c_mute.isChecked()
        c.fade_in, c.fade_out = self.c_fin.value(), self.c_fout.value()
        c.fit = "fill" if self.c_fit.currentIndex() == 1 else "fit"
        self.win.edited()

    def _text_changed(self, *_):
        if self.loading:
            return
        kind, i = self.win.tl.sel
        if kind != "text":
            return
        self.win.snap(("text", i))
        t = self.win.p.texts[i]
        t.text = self.t_text.toPlainText()
        t.start, t.dur = self.t_start.value(), self.t_dur.value()
        t.size = self.t_size.value() / 100
        t.y = (0.85, 0.5, 0.15)[self.t_pos.currentIndex()]
        t.box, t.bold = self.t_box.isChecked(), self.t_bold.isChecked()
        self.win.edited()

    def _pick_color(self):
        kind, i = self.win.tl.sel
        if kind != "text":
            return
        t = self.win.p.texts[i]
        c = QColorDialog.getColor(QColor(t.color), self, "Title colour")
        if c.isValid():
            self.win.snap(("text-color", i))
            t.color = c.name()
            self.win.edited()

    def _music_changed(self, *_):
        if self.loading:
            return
        kind, i = self.win.tl.sel
        if kind != "music":
            return
        self.win.snap(("music", i))
        m = self.win.p.music[i]
        m.start, m.src_in, m.dur = self.m_start.value(), self.m_in.value(), self.m_dur.value()
        m.volume = self.m_vol.value() / 100
        m.fade_in, m.fade_out = self.m_fin.value(), self.m_fout.value()
        m.duck = self.m_duck.isChecked()
        self.win.edited()


# ------------------------------------------------------------------------------------------------ preview --
class Preview(QGraphicsView):
    """the picture at the playhead: the video (Qt Multimedia), a picture clip, and the titles on top"""

    def __init__(self):
        super().__init__()
        self.scene_ = QGraphicsScene(self)
        self.setScene(self.scene_)
        self.setBackgroundBrush(QColor("#000000"))
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.frame = self.scene_.addRect(0, 0, 1920, 1080, Qt.NoPen, QColor("#000000"))
        self.video = QGraphicsVideoItem()
        self.scene_.addItem(self.video)
        self.still = QGraphicsPixmapItem()
        self.still.setTransformationMode(Qt.SmoothTransformation)
        self.scene_.addItem(self.still)
        self.titles = QGraphicsPixmapItem()
        self.titles.setZValue(10)
        self.scene_.addItem(self.titles)
        self.set_shape(1920, 1080)

    def set_shape(self, w, h):
        self.W, self.H = w, h
        self.scene_.setSceneRect(0, 0, w, h)
        self.frame.setRect(0, 0, w, h)
        self.video.setSize(QRectF(0, 0, w, h).size())
        self.video.setAspectRatioMode(Qt.KeepAspectRatio)
        self.fit()

    def set_fill(self, fill):
        self.video.setAspectRatioMode(Qt.KeepAspectRatioByExpanding if fill else Qt.KeepAspectRatio)

    def show_still(self, path, fill):
        pm = QPixmap(path)
        if pm.isNull():
            self.still.hide()
            return
        mode = Qt.KeepAspectRatioByExpanding if fill else Qt.KeepAspectRatio
        pm = pm.scaled(self.W, self.H, mode, Qt.SmoothTransformation)
        self.still.setPixmap(pm)
        self.still.setPos((self.W - pm.width()) / 2, (self.H - pm.height()) / 2)
        self.still.show()
        self.video.hide()

    def show_video(self):
        self.still.hide()
        self.video.show()

    def fit(self):
        self.fitInView(self.scene_.sceneRect(), Qt.KeepAspectRatio)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.fit()


# --------------------------------------------------------------------------------------------------- main --
class Main(QMainWindow):
    def __init__(self, files=None):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.icon = ui.app_icon(HERE, SLUG)
        self.setWindowIcon(self.icon)
        ui.fit_window(self, 1320, 820)
        self.setMinimumSize(820, 560)
        self.setAcceptDrops(True)
        self.p = model.Project()
        self.saved_json = self.p.to_json()
        self._snap_key = None
        self.playing = False
        self.cur_clip = None              # id of the clip loaded in the player
        self.cur_music = None
        self.title_key = None
        self.br = Bridge()
        self.br.thumb.connect(self._got_thumb)
        self.br.wave.connect(self._got_wave)

        self.player = QMediaPlayer(self)
        self.music_player = QMediaPlayer(self)
        if os.environ.get("DIGONTO_TEST"):
            self.audio = self.music_audio = None
        else:
            self.audio = QAudioOutput(self)
            self.player.setAudioOutput(self.audio)
            self.music_audio = QAudioOutput(self)
            self.music_player.setAudioOutput(self.music_audio)
        self.preview = Preview()
        self.player.setVideoOutput(self.preview.video)

        self.tl = Timeline(self.p)
        self.tl.seek.connect(self.seek)
        self.tl.selected.connect(self._selected)
        self.tl.changed.connect(self.edited)
        self.tl.edit_begin.connect(lambda: self.snap(("drag", time.time())))

        self.inspector = Inspector(self)
        self.bin = QListWidget()
        self.bin.setIconSize(QSize(96, 54))
        self.bin.setToolTip("Your media. Double-click to add it at the playhead.")
        self.bin.itemDoubleClicked.connect(lambda it: self.add_files([it.data(Qt.UserRole)]))

        # ---- layout: media | preview + transport | settings ; timeline below
        self.start = ui.StartScreen("Edit videos for YouTube, TikTok, Instagram and Facebook",
                                    [("Import media …", "open", self.import_media, True),
                                     ("Open project …", "folder", self.open_project, False)],
                                    "or drop videos, pictures and music here", lambda: ui.recent_paths(SLUG),
                                    self.open_path)
        self.stage = QStackedWidget()
        self.stage.addWidget(self.start)
        self.stage.addWidget(self.preview)
        transport = QHBoxLayout()
        transport.setContentsMargins(8, 4, 8, 4)
        self.play_btn = QToolButton()
        self.play_btn.setText("▶")
        self.play_btn.setToolTip("Play / pause (Space)")
        self.play_btn.clicked.connect(self.toggle)
        self.time_lbl = QLabel("0:00.0 / 0:00.0")
        self.time_lbl.setMinimumWidth(130)
        for text, tip, fn in (("⏮", "To the start (Home)", lambda: self.seek(0)),
                              ("⏭", "To the end (End)", lambda: self.seek(self.p.duration))):
            b = QToolButton()
            b.setText(text)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            transport.addWidget(b)
            if text == "⏮":
                transport.addWidget(self.play_btn)
        transport.addWidget(self.time_lbl)
        transport.addStretch(1)
        self.zoom = QSlider(Qt.Horizontal)
        self.zoom.setRange(2, 400)
        self.zoom.setValue(60)
        self.zoom.setMaximumWidth(140)
        self.zoom.setToolTip("Zoom the timeline (Ctrl + wheel)")
        self.zoom.valueChanged.connect(self._zoom)
        transport.addWidget(QLabel("Zoom"))
        transport.addWidget(self.zoom)
        mid = QWidget()
        mv = QVBoxLayout(mid)
        mv.setContentsMargins(0, 0, 0, 0)
        mv.setSpacing(0)
        mv.addWidget(self.stage, 1)
        mv.addLayout(transport)

        tools = QHBoxLayout()
        tools.setContentsMargins(8, 6, 8, 6)
        for text, tip, fn in (("Import", "Add videos, pictures or music (Ctrl+I)", self.import_media),
                              ("Title", "Add a title at the playhead (T)", self.add_title),
                              ("Music", "Add background music at the playhead", self.add_music),
                              ("Cut", "Cut the clip at the playhead (S)", self.split),
                              ("Remove", "Remove the selected item (Delete)", self.delete),
                              ("Undo", "Undo (Ctrl+Z)", self.undo), ("Redo", "Redo (Ctrl+Y)", self.redo)):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            tools.addWidget(b)
        tools.addStretch(1)
        self.export_btn = QPushButton("Export …")
        self.export_btn.setToolTip("Make the video file for YouTube, TikTok, Instagram … (Ctrl+E)")
        ui.primary(self.export_btn)
        self.export_btn.clicked.connect(self.export)
        tools.addWidget(self.export_btn)

        top = QSplitter(Qt.Horizontal)
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(8, 8, 0, 8)
        lv.addWidget(QLabel("<b>MEDIA</b>"))
        lv.addWidget(self.bin, 1)
        top.addWidget(left)
        top.addWidget(mid)
        top.addWidget(self.inspector)
        top.setStretchFactor(1, 1)
        top.setSizes([200, 800, 280])
        vsplit = QSplitter(Qt.Vertical)
        vsplit.addWidget(top)
        tlw = QWidget()
        tv = QVBoxLayout(tlw)
        tv.setContentsMargins(0, 0, 0, 0)
        tv.setSpacing(0)
        tv.addLayout(tools)
        tv.addWidget(self.tl, 1)
        vsplit.addWidget(tlw)
        vsplit.setStretchFactor(0, 3)
        vsplit.setStretchFactor(1, 1)
        central = QWidget()
        cl = QVBoxLayout(central)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        self.header = ui.make_header(APP_NAME, "Edit videos for YouTube, TikTok and Instagram", self.icon, self.about)
        cl.addWidget(self.header)
        cl.addWidget(vsplit, 1)
        self.setCentralWidget(central)
        self.statusBar().hide()
        self._toast = None
        self.build_menu()

        self.tick = QTimer(self, interval=33, timeout=self._tick)
        self.inspector.show_for("", -1)
        self.preview_shape()
        geo = QSettings("Digonto", "Video").value("geometry")
        if geo:
            try:
                self.restoreGeometry(geo)
            except Exception:  # noqa: BLE001
                pass
        if files:
            QTimer.singleShot(0, lambda: self.open_paths(files))

    # ---- menus
    def build_menu(self):
        mb = self.menuBar()

        def act(menu, text, fn, sc=None):
            a = QAction(text, self)
            if sc:
                a.setShortcut(QKeySequence(sc))
            a.triggered.connect(fn)
            menu.addAction(a)
            return a
        fm = mb.addMenu("File")
        act(fm, "New project", self.new_project, "Ctrl+N")
        act(fm, "Open project …", self.open_project, "Ctrl+O")
        act(fm, "Save project", self.save, "Ctrl+S")
        act(fm, "Save project as …", self.save_as, "Ctrl+Shift+S")
        fm.addSeparator()
        act(fm, "Import media …", self.import_media, "Ctrl+I")
        act(fm, "Export video …", self.export, "Ctrl+E")
        fm.addSeparator()
        act(fm, "Exit", self.close, "Ctrl+Q")
        em = mb.addMenu("Edit")
        act(em, "Undo", self.undo, "Ctrl+Z")
        act(em, "Redo", self.redo, "Ctrl+Y")
        em.addSeparator()
        act(em, "Cut clip at playhead", self.split, "S")
        act(em, "Duplicate", self.duplicate, "Ctrl+D")
        act(em, "Remove", self.delete, "Delete")
        em.addSeparator()
        act(em, "Add title", self.add_title, "T")
        act(em, "Add music …", self.add_music)
        vm = mb.addMenu("View")
        act(vm, "Play / pause", self.toggle, "Space")
        act(vm, "To the start", lambda: self.seek(0), "Home")
        act(vm, "To the end", lambda: self.seek(self.p.duration), "End")
        act(vm, "Next frame", lambda: self.step(1), "Right")
        act(vm, "Previous frame", lambda: self.step(-1), "Left")
        vm.addSeparator()
        act(vm, "Show the whole timeline", self.tl.fit_all, "Ctrl+0")
        act(vm, "Zoom in", lambda: self.zoom.setValue(int(self.zoom.value() * 1.3) + 1), "Ctrl+=")
        act(vm, "Zoom out", lambda: self.zoom.setValue(int(self.zoom.value() / 1.3)), "Ctrl+-")
        ui.install_help_menu(self, APP_NAME, self.about)

    def about(self):
        html = ("<p>Easy video editing for content creators: clips and pictures on a timeline, cut and trim, titles, "
                "background music that gets quieter while people talk, speed and fades.</p>"
                "<p>Export in the right size for YouTube, Shorts, TikTok, Instagram, Facebook and X, then open the "
                "upload page. Works offline; the video is made with ffmpeg on your computer.</p>")
        fr = getattr(ui, "_dg_frame", None)
        if fr is not None and hasattr(fr, "about_window"):
            fr.about_window(self, APP_NAME, VERSION, html, self.icon)
        else:
            QMessageBox.about(self, f"About {APP_NAME}", f"<h3>{APP_NAME} {VERSION}</h3>" + html)

    def toast(self, text, ms=3500):
        if self._toast is None:
            self._toast = QLabel(self)
            self._toast.setStyleSheet("background:rgba(20,12,45,220); color:white; padding:8px 14px; border-radius:8px;")
        self._toast.setText(text)
        self._toast.adjustSize()
        self._toast.move(16, self.height() - self._toast.height() - 16)
        self._toast.show()
        self._toast.raise_()
        QTimer.singleShot(ms, self._toast.hide)

    # ---- editing helpers
    def snap(self, key):
        """one undo step per kind of change (not one per spin-box click)"""
        if key != self._snap_key:
            self.p.snapshot()
            self._snap_key = key

    def edited(self):
        self.tl.update()
        self.update_title()
        self.stage.setCurrentIndex(1 if (self.p.clips or self.p.music) else 0)
        if not self.playing:
            self.cur_clip = None
            self.show_at(self.tl.head)

    def update_title(self):
        name = os.path.basename(self.p.path) if self.p.path else "New video"
        dirty = self.p.to_json() != self.saved_json
        self.setWindowTitle(f"{name}{' •' if dirty else ''} - {APP_NAME}")
        self.time_lbl.setText(f"{tc(self.tl.head)} / {tc(self.p.duration)}")

    def preview_shape(self):
        self.preview.set_shape(self.p.width, self.p.height)
        self.title_key = None
        self.show_at(self.tl.head)

    def _selected(self, kind, i):
        self._snap_key = None
        self.inspector.show_for(kind, i)

    # ---- media in
    def import_media(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Import media", QSettings("Digonto", "Video").value(
            "import_dir", os.path.expanduser("~")), MEDIA_FILTER)
        if files:
            QSettings("Digonto", "Video").setValue("import_dir", os.path.dirname(files[0]))
            self.add_files(files)

    def open_paths(self, paths):
        projects = [x for x in paths if x.lower().endswith(PROJECT_EXT)]
        if projects:
            self.open_path(projects[0])
        rest = [x for x in paths if not x.lower().endswith(PROJECT_EXT)]
        if rest:
            self.add_files(rest)

    def open_path(self, path):
        if path.lower().endswith(PROJECT_EXT):
            self.load_project(path)
        else:
            self.add_files([path])

    def add_files(self, files):
        bad = []
        added = 0
        kind, i = self.tl.sel
        pos = i + 1 if kind == "clip" and i >= 0 else len(self.p.clips)
        for f in files:
            try:
                info = media.probe(f)
            except Exception as e:  # noqa: BLE001
                bad.append(f"{os.path.basename(f)}: {e}")
                continue
            self._to_bin(f, info)
            k = kind_of(f)
            if k == "audio" or (not info.has_video and info.has_audio):
                self.snap(("add", time.time()))
                m = model.MusicItem(f, start=self.tl.head, src_in=0.0,
                                    dur=max(1.0, min(info.duration, max(self.p.duration - self.tl.head, 5.0))
                                            if self.p.clips else info.duration))
                self.p.music.append(m)
                self._load_wave(m)
            else:
                self.snap(("add", time.time()))
                if k == "image" or info.duration < 0.2:
                    c = model.Clip(f, 0.0, STILL_SECONDS, "image", False, (info.width, info.height))
                else:
                    c = model.Clip(f, 0.0, info.duration, "video", info.has_audio, (info.width, info.height))
                    c.src_len = info.duration
                self.p.clips.insert(pos, c)
                pos += 1
                if len(self.p.clips) == 1 and not self.p.path:          # first clip decides the shape
                    self._shape_from(info)
                self._load_thumb(c)
            added += 1
            ui.add_recent(SLUG, f)
        if added:
            self.tl.fit_all() if len(self.p.clips) <= 1 else self.tl.update()
            self.edited()
            self.inspector.show_for(*self.tl.sel)
        if bad:
            QMessageBox.warning(self, "Import", "Some files could not be added:\n\n" + "\n".join(bad))

    def _shape_from(self, info):
        """a phone video held upright starts an upright project (Shorts / TikTok / Reels)"""
        if info.height > info.width:
            name = "YouTube Shorts"
        else:
            name = "YouTube (1080p)"
        self.p.preset = name
        self.p.width, self.p.height, self.p.fps = render.PRESETS[name][:3]
        self.preview_shape()

    def _to_bin(self, f, info):
        for k in range(self.bin.count()):
            if self.bin.item(k).data(Qt.UserRole) == f:
                return
        it = QListWidgetItem(os.path.basename(f) + (f"\n{tc(info.duration)}" if info.duration else ""))
        it.setData(Qt.UserRole, f)
        it.setToolTip(f)
        self.bin.addItem(it)

        def work():
            png = media.thumbnail(f, min(1.0, info.duration / 3), 54) if info.has_video else None
            if png:
                self.br.thumb.emit("bin:" + f, png)
        threading.Thread(target=work, daemon=True).start()

    def _load_thumb(self, c):
        def work():
            png = media.thumbnail(c.src, c.src_in + 0.5 if c.kind == "video" else 0, 64)
            if png:
                self.br.thumb.emit(c.id, png)
        threading.Thread(target=work, daemon=True).start()

    def _load_wave(self, m):
        def work():
            self.br.wave.emit(m.id, media.peaks(m.src, 600, m.src_in, m.dur))
        threading.Thread(target=work, daemon=True).start()

    def _got_thumb(self, key, png):
        if key.startswith("bin:"):
            f = key[4:]
            pm = QPixmap()
            pm.loadFromData(png)
            for k in range(self.bin.count()):
                if self.bin.item(k).data(Qt.UserRole) == f:
                    self.bin.item(k).setIcon(QIcon(pm))
        else:
            self.tl.set_thumb(key, png)

    def _got_wave(self, mid, peaks):
        self.tl.waves[mid] = peaks
        self.tl.update()

    # ---- edits
    def add_title(self):
        self.snap(("add", time.time()))
        t = model.TextItem("Your title", self.tl.head, 3.0)
        self.p.texts.append(t)
        self.tl.sel = ("text", len(self.p.texts) - 1)
        self.edited()
        self.inspector.show_for(*self.tl.sel)
        self.inspector.t_text.setFocus()
        self.inspector.t_text.selectAll()

    def add_music(self):
        f, _ = QFileDialog.getOpenFileName(self, "Add music", QSettings("Digonto", "Video").value(
            "import_dir", os.path.expanduser("~")), "Music and sound (" + " ".join("*" + e for e in model.AUDIO_EXT) + ")")
        if f:
            self.add_files([f])

    def split(self):
        if self.p.split(self.tl.head):
            self._snap_key = None
            i, c, _ = self.p.clip_at(self.tl.head)
            if c is not None:
                self._load_thumb(c)
            self.edited()
        else:
            self.toast("Move the playhead onto a clip first (not at its very start or end).")

    def duplicate(self):
        kind, i = self.tl.sel
        import copy
        if kind == "clip":
            self.p.snapshot()
            d = copy.deepcopy(self.p.clips[i].to_dict())
            c = model.Clip.from_dict(d)
            c.id = model.new_id()
            self.p.clips.insert(i + 1, c)
            self.tl.thumbs[c.id] = self.tl.thumbs.get(self.p.clips[i].id)
        elif kind == "text":
            self.p.snapshot()
            t = model.TextItem.from_dict(copy.deepcopy(self.p.texts[i].to_dict()))
            t.id, t.start = model.new_id(), t.start + t.dur
            self.p.texts.append(t)
        else:
            return
        self._snap_key = None
        self.edited()

    def delete(self):
        kind, i = self.tl.sel
        if kind == "clip":
            self.p.delete_clip(i)
        elif kind == "text" and 0 <= i < len(self.p.texts):
            self.p.snapshot()
            del self.p.texts[i]
        elif kind == "music" and 0 <= i < len(self.p.music):
            self.p.snapshot()
            del self.p.music[i]
        else:
            return
        self._snap_key = None
        self.tl.sel = ("", -1)
        self.inspector.show_for("", -1)
        self.edited()

    def undo(self):
        if self.p.undo():
            self._after_history()

    def redo(self):
        if self.p.redo():
            self._after_history()

    def _after_history(self):
        self._snap_key = None
        self.tl.sel = ("", -1)
        for c in self.p.clips:
            if c.id not in self.tl.thumbs:
                self._load_thumb(c)
        self.inspector.show_for("", -1)
        self.preview_shape()
        self.edited()

    # ---- playback
    def _zoom(self, v):
        self.tl.pps = float(v)
        self.tl.update()

    def toggle(self):
        if self.playing:
            self.pause()
        elif self.p.clips:
            if self.tl.head >= self.p.duration - 0.05:
                self.seek(0)
            self.playing = True
            self.play_btn.setText("⏸")
            self._t0, self._h0 = time.monotonic(), self.tl.head
            self.cur_clip = None
            self.cur_music = None
            self._tick()
            self.tick.start()

    def pause(self):
        self.playing = False
        self.play_btn.setText("▶")
        self.tick.stop()
        self.player.pause()
        self.music_player.pause()

    def step(self, n):
        self.pause()
        self.seek(self.tl.head + n / max(self.p.fps, 1))

    def seek(self, t):
        t = max(0.0, min(t, self.p.duration))
        self.tl.set_head(t)
        if self.playing:
            self._t0, self._h0 = time.monotonic(), t
            self.cur_clip = None
            self.cur_music = None
        else:
            self.cur_clip = None
            self.show_at(t)
        self.update_title()

    def _tick(self):
        t = self._h0 + (time.monotonic() - self._t0)
        if t >= self.p.duration:
            self.tl.set_head(self.p.duration)
            self.pause()
            self.update_title()
            return
        self.tl.set_head(t)
        self.show_at(t, live=True)
        self.update_title()

    def show_at(self, t, live=False):
        """put the right clip, music and titles on the preview for time t"""
        i, c, into = self.p.clip_at(t)
        if c is None:
            self.player.stop()
            self.preview.still.hide()
            self.preview.video.hide()
        elif c.kind == "image":
            if self.cur_clip != c.id:
                self.player.stop()
                self.preview.show_still(c.src, c.fit == "fill")
                self.cur_clip = c.id
        else:
            src_t = c.src_in + into * c.speed
            if self.cur_clip != c.id:
                self.preview.show_video()
                self.preview.set_fill(c.fit == "fill")
                self.player.setSource(QUrl.fromLocalFile(c.src))
                self.player.setPlaybackRate(c.speed)
                if self.audio is not None:
                    self.audio.setVolume(0 if c.muted else min(1.0, c.volume))
                self.cur_clip = c.id
                self.player.setPosition(int(src_t * 1000))
                (self.player.play if live else self.player.pause)()
            elif not live:
                self.player.setPosition(int(src_t * 1000))
            elif abs(self.player.position() / 1000 - src_t) > 0.4:         # drifted (slow disk): catch up
                self.player.setPosition(int(src_t * 1000))
        # music (only while playing)
        if live:
            m = next((m for m in self.p.music if m.start <= t < m.start + m.dur), None)
            if m is None:
                if self.cur_music:
                    self.music_player.stop()
                    self.cur_music = None
            elif self.cur_music != m.id:
                self.music_player.setSource(QUrl.fromLocalFile(m.src))
                self.music_player.setPosition(int((m.src_in + t - m.start) * 1000))
                if self.music_audio is not None:
                    self.music_audio.setVolume(min(1.0, m.volume))
                self.music_player.play()
                self.cur_music = m.id
        # titles
        on = tuple((k, x.text, x.size, x.y, x.color, x.box, x.bold) for k, x in enumerate(self.p.texts)
                   if x.start <= t < x.start + x.dur and x.text.strip())
        key = (on, self.p.width, self.p.height)
        if key != self.title_key:
            self.title_key = key
            self._draw_titles([self.p.texts[k[0]] for k in on])

    def _draw_titles(self, items):
        if not items:
            self.preview.titles.hide()
            return
        import tempfile
        from PySide6.QtGui import QPainter
        W, H = self.p.width // 2, self.p.height // 2           # half size is plenty for the preview
        img = QPixmap(W, H)
        img.fill(Qt.transparent)
        p = QPainter(img)
        for it in items:
            with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
                path = f.name
            render.text_png(it, W, H, path)
            p.drawPixmap(0, 0, QPixmap(path))
            os.remove(path)
        p.end()
        self.preview.titles.setPixmap(img)
        self.preview.titles.setScale(2.0)
        self.preview.titles.show()

    # ---- projects
    def maybe_save(self):
        if self.p.to_json() == self.saved_json or not (self.p.clips or self.p.texts or self.p.music):
            return True
        r = QMessageBox.question(self, APP_NAME, "Save the changes to this project first?",
                                 QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        if r == QMessageBox.Save:
            return self.save()
        return r == QMessageBox.Discard

    def new_project(self):
        if not self.maybe_save():
            return
        self.pause()
        self._set_project(model.Project())

    def _set_project(self, p):
        self.p = p
        self.tl.p = p
        self.tl.sel = ("", -1)
        self.tl.thumbs.clear()
        self.tl.waves.clear()
        self.tl.head = 0.0
        self.saved_json = p.to_json()
        for c in p.clips:
            self._load_thumb(c)
        for m in p.music:
            self._load_wave(m)
        self.inspector.show_for("", -1)
        self.preview_shape()
        self.tl.fit_all()
        self.edited()

    def open_project(self):
        f, _ = QFileDialog.getOpenFileName(self, "Open project", os.path.expanduser("~"),
                                           f"Digonto Video project (*{PROJECT_EXT})")
        if f:
            self.load_project(f)

    def load_project(self, f):
        if not self.maybe_save():
            return
        try:
            p = model.Project.load(f)
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, APP_NAME, f"This project could not be opened:\n{e}")
            return
        self.pause()
        self._set_project(p)
        ui.add_recent(SLUG, f)
        miss = p.missing_files()
        if miss:
            QMessageBox.warning(self, APP_NAME, "These files of the project are missing (moved or deleted):\n\n"
                                + "\n".join(miss))

    def save(self):
        if not self.p.path:
            return self.save_as()
        try:
            self.p.save(self.p.path)
        except OSError as e:
            QMessageBox.warning(self, APP_NAME, f"Could not save:\n{e}")
            return False
        self.saved_json = self.p.to_json()
        self.update_title()
        self.toast("Saved")
        return True

    def save_as(self):
        f, _ = QFileDialog.getSaveFileName(self, "Save project", os.path.join(os.path.expanduser("~"), "My video"
                                                                              + PROJECT_EXT),
                                           f"Digonto Video project (*{PROJECT_EXT})")
        if not f:
            return False
        if not f.lower().endswith(PROJECT_EXT):
            f += PROJECT_EXT
        self.p.path = f
        ui.add_recent(SLUG, f)
        return self.save()

    def export(self):
        if not self.p.clips:
            QMessageBox.information(self, "Export", "The timeline is empty. Import a video or picture first.")
            return
        self.pause()
        ExportDialog(self).exec()

    # ---- window
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        files = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if files:
            self.open_paths(files)

    def closeEvent(self, e):
        if not self.maybe_save():
            e.ignore()
            return
        QSettings("Digonto", "Video").setValue("geometry", self.saveGeometry())
        self.pause()
        super().closeEvent(e)


def main():
    if "--version" in sys.argv:
        print(VERSION)
        return
    ui.mac_app_name(APP_NAME)
    app = QApplication(sys.argv)
    if ui.forward_to_running(SLUG, sys.argv[1:]):
        os._exit(0)
    ui.setup_app(app, APP_NAME, SLUG, ui.app_icon(HERE, SLUG), theme=True)
    from PySide6.QtCore import QEvent

    class _Opener(QObject):          # macOS hands files to a program through an event
        win = None
        pending = []

        def eventFilter(self, o, e):
            if e.type() == QEvent.FileOpen:
                if self.win is None:
                    self.pending.append(e.file())
                else:
                    self.win.open_paths([e.file()])
                return True
            return False
    opener = _Opener()
    app.installEventFilter(opener)
    files = [a for a in sys.argv[1:] if os.path.exists(a)]
    w = Main(files)
    opener.win = w
    w.show()
    if opener.pending:
        w.open_paths(opener.pending)
    ui.serve_single(SLUG, w, w.open_path)
    rc = app.exec()
    os._exit(rc)


if __name__ == "__main__":
    main()
