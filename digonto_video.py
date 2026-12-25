"""Digonto Video - easy video editor for content creators (YouTube, Shorts, TikTok, Instagram, Facebook).

Premiere-like basics, kept simple: V1 main track with cuts and transitions, V2/V3 overlays (picture in picture,
logo, green screen), titles with templates and animation, A1 music and A2 voice with ducking, colour and effects,
Ken Burns motion, speed and reverse, freeze frame, markers, auto captions (offline Whisper), and export presets
for every big site with the private ffmpeg, then the site's upload page. Works offline."""
try:
    from digonto_i18n import tr as _t
except ImportError:  # pragma: no cover
    def _t(s):
        return s

import os
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from PySide6.QtCore import QObject, QRectF, QSettings, QSize, Qt, QTimer, QUrl, Signal  # noqa: E402
from PySide6.QtGui import QAction, QColor, QDesktopServices, QFont, QIcon, QKeySequence, QPixmap  # noqa: E402
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer  # noqa: E402
from PySide6.QtMultimediaWidgets import QGraphicsVideoItem  # noqa: E402
from PySide6.QtWidgets import (QApplication, QCheckBox, QColorDialog, QComboBox, QDialog, QDoubleSpinBox,  # noqa: E402
                               QFileDialog, QFontComboBox, QFormLayout, QFrame, QGraphicsPixmapItem, QGraphicsScene,
                               QGraphicsView, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
                               QScrollArea, QSlider, QSplitter, QStackedWidget, QToolButton, QVBoxLayout, QWidget)

import digonto_ui as ui  # noqa: E402
from videokit import captions, matting, media, model, render  # noqa: E402
from videokit.timeline import Timeline, tc  # noqa: E402

APP_NAME = "Digonto Video"
SLUG = "digonto-video"
VERSION = "1.3.2"
PROJECT_EXT = ".dvid"
MEDIA_FILTER = ("Media (" + " ".join("*" + e for e in model.VIDEO_EXT + model.IMAGE_EXT + model.AUDIO_EXT) + ")"
                ";;Videos (" + " ".join("*" + e for e in model.VIDEO_EXT) + ")"
                ";;Pictures (" + " ".join("*" + e for e in model.IMAGE_EXT) + ")"
                ";;Music and sound (" + " ".join("*" + e for e in model.AUDIO_EXT) + ")")
VISUAL_FILTER = "Videos and pictures (" + " ".join("*" + e for e in model.VIDEO_EXT + model.IMAGE_EXT) + ")"
SOUND_FILTER = "Music and sound (" + " ".join("*" + e for e in model.AUDIO_EXT + model.VIDEO_EXT) + ")"
STILL_SECONDS = 4.0                     # a picture lasts this long when added
FREEZE_SECONDS = 2.0


class Bridge(QObject):
    """results from background threads, delivered in the window's thread"""
    thumb = Signal(str, bytes)
    wave = Signal(str, list)
    progress = Signal(float)
    done = Signal(bool, str)
    frame = Signal(int, str)
    status = Signal(str)
    matte = Signal(str, float, str)          # clip id, 0..1 (or -1 done / -2 failed), message
    proxy = Signal(str)                      # a cut-out preview video is ready


def kind_of(path):
    e = os.path.splitext(path)[1].lower()
    if e in model.IMAGE_EXT:
        return "image"
    if e in model.AUDIO_EXT:
        return "audio"
    return "video"


def settings():
    return QSettings("Digonto", "Video")


def frames_dir():
    d = os.path.join(os.path.expanduser("~"), "Videos", "Digonto Video", "Frames")
    os.makedirs(d, exist_ok=True)
    return d


# ------------------------------------------------------------------------------------------------- export --
class ExportDialog(QDialog):
    def __init__(self, win):
        super().__init__(win)
        self.win, self.p = win, win.p
        self.setWindowTitle(_t("Export video"))
        self.setMinimumSize(600, 540)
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
        form = QFormLayout()
        self.quality = QComboBox()
        self.quality.addItems(list(render.QUALITY))
        self.quality.setCurrentText(settings().value("quality", "Standard"))
        self.quality.setToolTip(_t("High and Best look a little better and take longer"))
        self.rate = QComboBox()
        self.rate.addItems(["As the site wants (30)", "24 (film)", "25", "30", "50", "60 (smooth, games, sport)"])
        self.loud = QCheckBox(_t("Even loudness for YouTube, TikTok and Instagram (-14 LUFS)"))
        self.loud.setChecked(self.p.loudness)
        self.sound_only = QCheckBox(_t("Sound only (.m4a) - for a podcast or to check the mix"))
        form.addRow("Quality", self.quality)
        form.addRow("Frames a second", self.rate)
        form.addRow("", self.loud)
        form.addRow("", self.sound_only)
        v.addLayout(form)
        row = QHBoxLayout()
        self.path = QLineEdit(self._default_path())
        b = QPushButton(_t("Choose …"))
        b.clicked.connect(self._choose)
        row.addWidget(QLabel(_t("Save as")))
        row.addWidget(self.path, 1)
        row.addWidget(b)
        v.addLayout(row)
        self.sound_only.toggled.connect(self._ext)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.hide()
        v.addWidget(self.bar)
        self.msg = QLabel("")
        self.msg.setWordWrap(True)
        v.addWidget(self.msg)
        btns = QHBoxLayout()
        self.folder_btn = QPushButton(_t("Show file"))
        self.folder_btn.clicked.connect(lambda: ui.open_external(os.path.dirname(self.out)))
        self.upload_btn = QPushButton(_t("Upload …"))
        self.upload_btn.clicked.connect(self._upload)
        for x in (self.folder_btn, self.upload_btn):
            x.hide()
            btns.addWidget(x)
        btns.addStretch(1)
        self.cancel_btn = QPushButton(_t("Close"))
        self.cancel_btn.clicked.connect(self._cancel)
        self.go_btn = QPushButton(_t("Export"))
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
        folder = settings().value("export_dir", os.path.join(os.path.expanduser("~"), "Videos"))
        if not os.path.isdir(folder):
            folder = os.path.expanduser("~")
        return os.path.join(folder, base + ".mp4")

    def _ext(self, sound):
        p = self.path.text()
        root = os.path.splitext(p)[0]
        self.path.setText(root + (".m4a" if sound else ".mp4"))

    def _choose(self):
        sound = self.sound_only.isChecked()
        f, _ = QFileDialog.getSaveFileName(self, _t("Save as"), self.path.text(),
                                           "Sound (*.m4a)" if sound else "MP4 video (*.mp4)")
        if f:
            ext = ".m4a" if sound else ".mp4"
            self.path.setText(f if f.lower().endswith(ext) else f + ext)

    def _preset(self):
        it = self.list.currentItem()
        return it.data(Qt.UserRole) if it else "YouTube (1080p)"

    def start(self):
        out = self.path.text().strip()
        if not out:
            return
        sound = self.sound_only.isChecked()
        ext = ".m4a" if sound else ".mp4"
        if not out.lower().endswith(ext):
            out = os.path.splitext(out)[0] + ext
        if os.path.exists(out) and QMessageBox.question(self, _t("Export"), f"{os.path.basename(out)} already exists. "
                                                        "Replace it?") != QMessageBox.Yes:
            return
        name = self._preset()
        w, h, fps = render.PRESETS[name][:3]
        r = self.rate.currentIndex()
        if r > 0:
            fps = (24, 25, 30, 50, 60)[r - 1]
        self.p.preset, self.p.width, self.p.height, self.p.fps = name, w, h, fps
        self.p.loudness = self.loud.isChecked()
        self.win.preview_shape()
        miss = self.p.missing_files()
        if miss:
            QMessageBox.warning(self, _t("Export"), "These files are missing:\n" + "\n".join(miss))
            return
        settings().setValue("export_dir", os.path.dirname(out))
        settings().setValue("quality", self.quality.currentText())
        self.out, self.stop, self.busy = out, False, True
        self.bar.setValue(0)
        self.bar.show()
        self.go_btn.setEnabled(False)
        self.cancel_btn.setText(_t("Stop"))
        self.msg.setText(f"Making {os.path.basename(out)} for {name} …")
        for x in (self.folder_btn, self.upload_btn):
            x.hide()
        q = self.quality.currentText()

        def work():
            try:
                ok, m = render.export(self.p, out, progress=self.br.progress.emit, cancel=lambda: self.stop,
                                      quality=q, audio_only=sound)
            except Exception as e:  # noqa: BLE001
                ok, m = False, str(e)
            self.br.done.emit(ok, m)
        threading.Thread(target=work, daemon=True).start()

    def _progress(self, f):
        self.bar.setValue(int(f * 1000))

    def _done(self, ok, m):
        self.busy = False
        self.go_btn.setEnabled(True)
        self.cancel_btn.setText(_t("Close"))
        if ok:
            size = os.path.getsize(self.out) / 1048576
            url = render.PRESETS[self.p.preset][4] if not self.out.endswith(".m4a") else ""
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


# ------------------------------------------------------------------------------------------- auto captions --
class CaptionsDialog(QDialog):
    """speech -> subtitles on this computer (Whisper). The model is downloaded once (about 550 MB)."""

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setWindowTitle(_t("Auto captions"))
        self.setMinimumWidth(520)
        self.stop = False
        self.busy = False
        self.br = Bridge()
        self.br.progress.connect(lambda f: self.bar.setValue(int(f * 1000)))
        self.br.status.connect(lambda s: self.msg.setText(s))
        self.br.done.connect(self._done)
        v = QVBoxLayout(self)
        v.addWidget(QLabel("<b>Turn what people say into captions.</b><br>Everything happens on this computer - "
                           "nothing is uploaded."))
        f = QFormLayout()
        self.lang = QComboBox()
        self.lang.addItems(list(captions.LANGUAGES))
        self.lang.setCurrentText(settings().value("cap_lang", "Find out by itself"))
        self.translate = QCheckBox(_t("Write the captions in English (translate)"))
        self.style = QComboBox()
        self.style.addItems(list(model.TITLE_TEMPLATES))
        self.style.setCurrentText("Subtitle")
        self.replace = QCheckBox(_t("Remove the captions made before"))
        self.replace.setChecked(True)
        f.addRow("Spoken language", self.lang)
        f.addRow("", self.translate)
        f.addRow("Look", self.style)
        f.addRow("", self.replace)
        v.addLayout(f)
        size = captions.MODEL["size"] / 1048576
        self.info = QLabel("")
        self.info.setWordWrap(True)
        if not captions.engine_ok():
            self.info.setText("Auto captions are not available on this computer type (Intel Mac or Windows on ARM). "
                              "You can still import captions from a .srt file.")
        elif not captions.have_model():
            self.info.setText(f"The first time, the speech model is downloaded once ({size:.0f} MB). "
                              "After that captions work without internet.")
        else:
            self.info.setText(_t("Speech model ready."))
        v.addWidget(self.info)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.hide()
        v.addWidget(self.bar)
        self.msg = QLabel("")
        self.msg.setWordWrap(True)
        v.addWidget(self.msg)
        row = QHBoxLayout()
        row.addStretch(1)
        self.close_btn = QPushButton(_t("Close"))
        self.close_btn.clicked.connect(self._cancel)
        self.go = QPushButton(_t("Make captions"))
        ui.primary(self.go)
        self.go.setEnabled(captions.engine_ok())
        self.go.clicked.connect(self.start)
        row.addWidget(self.close_btn)
        row.addWidget(self.go)
        v.addLayout(row)
        self.result = []

    def start(self):
        p = self.win.p
        if not any(c.has_audio and not c.muted for c in p.clips + p.overlays):
            QMessageBox.information(self, _t("Auto captions"), "The clips on the timeline have no sound to listen to.")
            return
        settings().setValue("cap_lang", self.lang.currentText())
        self.busy, self.stop = True, False
        self.go.setEnabled(False)
        self.close_btn.setText(_t("Stop"))
        self.bar.setValue(0)
        self.bar.show()
        lang = captions.LANGUAGES[self.lang.currentText()]
        tr = self.translate.isChecked()

        def work():
            try:
                if not captions.have_model():
                    self.br.status.emit("Downloading the speech model (only once) …")
                    ok, m = captions.download(self.br.progress.emit, lambda: self.stop)
                    if not ok:
                        self.br.done.emit(False, m)
                        return
                self.br.status.emit("Getting the sound of the clips …")
                self.br.progress.emit(0.0)
                with tempfile.TemporaryDirectory(prefix="digonto-cap-") as d:
                    wav = render.speech_wav(p, os.path.join(d, "speech.wav"))
                    audio = captions.read_wav(wav)
                self.br.status.emit("Listening … (this can take a few minutes)")
                segs = captions.transcribe(audio, lang, tr, self.br.progress.emit, lambda: self.stop)
                if self.stop:
                    self.br.done.emit(False, "Stopped.")
                    return
                self.result = captions.tidy(segs)
                self.br.done.emit(True, f"{len(self.result)} captions made.")
            except Exception as e:  # noqa: BLE001
                self.br.done.emit(False, f"Auto captions did not work: {e}")
        threading.Thread(target=work, daemon=True).start()

    def _done(self, ok, m):
        self.busy = False
        self.go.setEnabled(True)
        self.close_btn.setText(_t("Close"))
        self.msg.setText(m)
        if not ok:
            self.bar.hide()
            return
        self.win.add_captions(self.result, self.style.currentText(), self.replace.isChecked())
        self.info.setText(_t("Speech model ready."))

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
    """settings of the selected clip, overlay, title or sound (or of the whole video when nothing is selected)"""

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.loading = False
        self.setMinimumWidth(280)
        self.addWidget(self._project_page())
        self.addWidget(self._scroll(self._clip_page()))
        self.addWidget(self._scroll(self._text_page()))
        self.addWidget(self._scroll(self._music_page()))

    def _scroll(self, w):
        s = QScrollArea()
        s.setWidgetResizable(True)
        s.setFrameShape(QFrame.NoFrame)
        s.setWidget(w)
        return s

    def _page(self, title):
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(12, 10, 12, 10)
        h = QLabel(f"<b>{title}</b>")
        v.addWidget(h)
        f = QFormLayout()
        f.setLabelAlignment(Qt.AlignRight)
        v.addLayout(f)
        return w, v, f, h

    def _section(self, v, title):
        lab = QLabel(title.upper())
        lab.setStyleSheet("color:#9F8BB5; font-size:11px; font-weight:700; margin-top:10px;")
        v.addWidget(lab)
        f = QFormLayout()
        f.setLabelAlignment(Qt.AlignRight)
        v.addLayout(f)
        return f

    def _project_page(self):
        w, v, f, _h = self._page("Video")
        self.preset = QComboBox()
        self.preset.addItems(list(render.PRESETS))
        self.preset.currentTextChanged.connect(self._set_preset)
        f.addRow("Made for", self.preset)
        self.loud = QCheckBox(_t("Even loudness (-14 LUFS)"))
        self.loud.toggled.connect(self._set_loud)
        f.addRow("", self.loud)
        self.info = QLabel("")
        self.info.setWordWrap(True)
        v.addWidget(self.info)
        tip = QLabel("Tips: drop videos, pictures and music on the window. Click the timeline to move the "
                     "playhead, S cuts there, M sets a marker. Select an item to change it here. When the video "
                     "is paused, the preview shows the exact picture of the export.")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#9F8BB5;")
        v.addWidget(tip)
        v.addStretch(1)
        return w

    def _clip_page(self):
        w, v, f, self.c_title = self._page("Clip")
        self.c_name = QLabel("")
        self.c_name.setWordWrap(True)
        v.insertWidget(1, self.c_name)
        self.c_in = spin(0, 86400, 0.1, 2, " s")
        self.c_out = spin(0, 86400, 0.1, 2, " s")
        self.c_speed = spin(0.25, 4.0, 0.25, 2, "×")
        self.c_rev = QCheckBox(_t("Play backwards"))
        for label, wd in (("Start in file", self.c_in), ("End in file", self.c_out), ("Speed", self.c_speed),
                          ("", self.c_rev)):
            f.addRow(label, wd)
        # overlay only
        self.ov_box = QWidget()
        ovl = QVBoxLayout(self.ov_box)
        ovl.setContentsMargins(0, 0, 0, 0)
        fo = self._section(ovl, "Position (overlay)")
        self.o_start = spin(0, 86400, 0.1, 2, " s")
        self.o_track = QComboBox()
        self.o_track.addItems(["V2", "V3 (on top)"])
        self.o_pos = QComboBox()
        self.o_pos.addItems(["Custom", "Top left", "Top right", "Bottom left", "Bottom right", "Centre", "Full frame"])
        self.o_x = spin(-0.5, 1.5, 0.02, 2)
        self.o_y = spin(-0.5, 1.5, 0.02, 2)
        self.o_scale = spin(2, 200, 5, 0, " %")
        self.o_rot = spin(-180, 180, 5, 0, "°")
        self.o_op = spin(0, 100, 5, 0, " %")
        self.o_key = QCheckBox(_t("Remove green background (green screen)"))
        for label, wd in (("Starts at", self.o_start), ("Track", self.o_track), ("Place", self.o_pos),
                          ("Across", self.o_x), ("Down", self.o_y), ("Size", self.o_scale), ("Turn", self.o_rot),
                          ("See-through", self.o_op), ("", self.o_key)):
            fo.addRow(label, wd)
        v.addWidget(self.ov_box)
        fr = self._section(v, "Frame and motion")
        self.c_fit = QComboBox()
        self.c_fit.addItems(["Fit (black bars)", "Fill (crop the edges)"])
        self.c_focus = QSlider(Qt.Horizontal)
        self.c_focus.setRange(0, 100)
        self.c_focus.setToolTip("Fill: which part stays in the picture - left, middle or right (auto reframe for "
                                "upright videos)")
        self.c_motion = QComboBox()
        self.c_motion.addItems(model.MOTIONS)
        self.c_fin = spin(0, 10, 0.25, 2, " s")
        self.c_fout = spin(0, 10, 0.25, 2, " s")
        for label, wd in (("Frame", self.c_fit), ("Keep", self.c_focus), ("Motion", self.c_motion),
                          ("Fade in", self.c_fin), ("Fade out", self.c_fout)):
            fr.addRow(label, wd)
        self.bg_box = QWidget()
        bgl = QVBoxLayout(self.bg_box)
        bgl.setContentsMargins(0, 0, 0, 0)
        fb = self.bg_form = self._section(bgl, "Background (AI, offline)")
        self.bg_kind = QComboBox()
        self.bg_kind.addItems(["Blur the old one", "Colour", "Picture", "Video"])
        self.bg_pick = QPushButton(_t("Choose …"))
        self.bg_pick.clicked.connect(self._bg_choose)
        self.bg_btn = QPushButton(_t("Remove background"))
        self.bg_btn.setToolTip("A small AI on this computer finds the people in the clip and takes away the rest. "
                               "Nothing is uploaded.")
        self.bg_btn.clicked.connect(self._bg_toggle)
        self.bg_note = QLabel("")
        self.bg_note.setWordWrap(True)
        for label, wd in (("New background", self.bg_kind), ("", self.bg_pick), ("", self.bg_btn), ("", self.bg_note)):
            fb.addRow(label, wd)
        self.bg_kind.currentIndexChanged.connect(self._bg_kind_changed)
        v.addWidget(self.bg_box)
        self.bg_job = None
        self.win.br.matte.connect(self._bg_progress)
        fc = self._section(v, "Colour")
        self.e_bright = spin(-0.5, 0.5, 0.02, 2)
        self.e_contrast = spin(0.5, 2.0, 0.05, 2)
        self.e_sat = spin(0.0, 3.0, 0.1, 2)
        self.e_temp = spin(2000, 12000, 250, 0, " K")
        self.e_temp.setToolTip(_t("Lower = warmer (orange), higher = cooler (blue). 6500 K = as filmed."))
        self.e_vig = spin(0, 1, 0.1, 2)
        self.e_bw = QCheckBox(_t("Black and white"))
        self.e_blur = spin(0, 30, 1, 1)
        self.e_sharp = spin(0, 1.5, 0.1, 2)
        for label, wd in (("Brightness", self.e_bright), ("Contrast", self.e_contrast), ("Saturation", self.e_sat),
                          ("Temperature", self.e_temp), ("Vignette", self.e_vig), ("", self.e_bw), ("Blur", self.e_blur),
                          ("Sharpen", self.e_sharp)):
            fc.addRow(label, wd)
        b = QPushButton(_t("Reset colour"))
        b.clicked.connect(self._reset_look)
        fc.addRow("", b)
        fa = self._section(v, "Sound")
        self.c_vol = spin(0, 300, 10, 0, " %")
        self.c_mute = QCheckBox(_t("No sound"))
        self.c_den = QCheckBox(_t("Clean the voice (less hiss and hum)"))
        for label, wd in (("Volume", self.c_vol), ("", self.c_mute), ("", self.c_den)):
            fa.addRow(label, wd)
        self.tr_box = QWidget()
        trl = QVBoxLayout(self.tr_box)
        trl.setContentsMargins(0, 0, 0, 0)
        ft = self._section(trl, "Transition to the next clip")
        self.c_trans = QComboBox()
        self.c_trans.addItems(list(model.TRANSITIONS))
        self.c_tdur = spin(0.1, 3.0, 0.1, 2, " s")
        ft.addRow("Type", self.c_trans)
        ft.addRow("Length", self.c_tdur)
        v.addWidget(self.tr_box)
        for s in (self.c_in, self.c_out, self.c_speed, self.c_vol, self.c_fin, self.c_fout, self.e_bright,
                  self.e_contrast, self.e_sat, self.e_temp, self.e_vig, self.e_blur, self.e_sharp, self.c_tdur,
                  self.o_start, self.o_x, self.o_y, self.o_scale, self.o_rot, self.o_op):
            s.valueChanged.connect(self._clip_changed)
        for c in (self.c_mute, self.c_rev, self.e_bw, self.c_den, self.o_key):
            c.toggled.connect(self._clip_changed)
        for c in (self.c_fit, self.c_motion, self.c_trans, self.o_track):
            c.currentIndexChanged.connect(self._clip_changed)
        self.c_focus.valueChanged.connect(self._clip_changed)
        self.o_pos.activated.connect(self._place)
        row = QHBoxLayout()
        for text, fn in (("Cut here (S)", self.win.split), ("Duplicate", self.win.duplicate), ("Remove", self.win.delete)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        v.addSpacing(8)
        v.addLayout(row)
        v.addStretch(1)
        return w

    def _text_page(self):
        w, v, f, _h = self._page("Title")
        self.t_text = QPlainTextEdit()
        self.t_text.setMaximumHeight(80)
        self.t_text.textChanged.connect(self._text_changed)
        v.insertWidget(1, self.t_text)
        self.t_tpl = QComboBox()
        self.t_tpl.addItems(["Choose a look …"] + list(model.TITLE_TEMPLATES))
        self.t_tpl.activated.connect(self._template)
        self.t_start = spin(0, 86400, 0.1, 2, " s")
        self.t_dur = spin(0.3, 86400, 0.1, 2, " s")
        self.t_font = QFontComboBox()
        self.t_size = spin(2, 30, 0.5, 1, " %")
        self.t_pos = QComboBox()
        self.t_pos.addItems(["Bottom", "Middle", "Top"])
        self.t_align = QComboBox()
        self.t_align.addItems(["Centred", "Left (lower third)"])
        self.t_anim = QComboBox()
        self.t_anim.addItems(["None", "Fade", "Slide up"])
        self.t_box = QCheckBox(_t("Dark box behind"))
        self.t_bold = QCheckBox(_t("Bold"))
        self.t_color = QPushButton(_t("Colour …"))
        self.t_color.clicked.connect(self._pick_color)
        for label, wd in (("Template", self.t_tpl), ("Starts at", self.t_start), ("Shows for", self.t_dur),
                          ("Font", self.t_font), ("Letter size", self.t_size), ("Place", self.t_pos),
                          ("Line up", self.t_align), ("Comes in", self.t_anim), ("", self.t_box), ("", self.t_bold),
                          ("", self.t_color)):
            f.addRow(label, wd)
        for s in (self.t_start, self.t_dur, self.t_size):
            s.valueChanged.connect(self._text_changed)
        for c in (self.t_pos, self.t_align, self.t_anim):
            c.currentIndexChanged.connect(self._text_changed)
        self.t_font.currentFontChanged.connect(self._text_changed)
        self.t_box.toggled.connect(self._text_changed)
        self.t_bold.toggled.connect(self._text_changed)
        b = QPushButton(_t("Remove title"))
        b.clicked.connect(self.win.delete)
        v.addWidget(b)
        v.addStretch(1)
        return w

    def _music_page(self):
        w, v, f, _h = self._page("Sound")
        self.m_name = QLabel("")
        self.m_name.setWordWrap(True)
        v.insertWidget(1, self.m_name)
        self.m_track = QComboBox()
        self.m_track.addItems(["A1 - music", "A2 - voice"])
        self.m_start = spin(0, 86400, 0.1, 2, " s")
        self.m_in = spin(0, 86400, 0.1, 2, " s")
        self.m_dur = spin(0.3, 86400, 0.1, 2, " s")
        self.m_vol = spin(0, 200, 5, 0, " %")
        self.m_fin = spin(0, 20, 0.5, 1, " s")
        self.m_fout = spin(0, 20, 0.5, 1, " s")
        self.m_duck = QCheckBox(_t("Quieter while the clips have sound"))
        self.m_den = QCheckBox(_t("Clean the voice (less hiss and hum)"))
        for label, wd in (("Track", self.m_track), ("Starts at", self.m_start), ("Start in file", self.m_in),
                          ("Length", self.m_dur), ("Volume", self.m_vol), ("Fade in", self.m_fin),
                          ("Fade out", self.m_fout), ("", self.m_duck), ("", self.m_den)):
            f.addRow(label, wd)
        for s in (self.m_start, self.m_in, self.m_dur, self.m_vol, self.m_fin, self.m_fout):
            s.valueChanged.connect(self._music_changed)
        self.m_duck.toggled.connect(self._music_changed)
        self.m_den.toggled.connect(self._music_changed)
        self.m_track.currentIndexChanged.connect(self._music_changed)
        b = QPushButton(_t("Remove"))
        b.clicked.connect(self.win.delete)
        v.addWidget(b)
        v.addStretch(1)
        return w

    # ---- show
    def item(self):
        kind, i = self.win.tl.sel
        if kind in ("clip", "ov", "text", "music"):
            items = self.win.tl.items(kind)
            if 0 <= i < len(items):
                return kind, items[i]
        return "", None

    def show_for(self, kind, i):
        p = self.win.p
        if (kind, i) != getattr(self, "_shown", None):
            self._bg_pending = None
        self._shown = (kind, i)
        self.loading = True
        try:
            k, it = self.item()
            if k in ("clip", "ov"):
                c, ov = it, k == "ov"
                self.c_title.setText("<b>Overlay</b>" if ov else "<b>Clip</b>")
                self.c_name.setText(os.path.basename(c.src) + ("  (picture)" if c.kind == "image" else ""))
                vid = c.kind == "video"
                for wdg in (self.c_in, self.c_speed, self.c_rev):
                    wdg.setEnabled(vid)
                for wdg in (self.c_vol, self.c_mute, self.c_den):
                    wdg.setEnabled(c.has_audio)
                self.c_in.setValue(c.src_in)
                self.c_out.setValue(c.src_out)
                self.c_speed.setValue(c.speed)
                e = c.effects
                self.c_rev.setChecked(bool(e.get("reverse")))
                self.c_vol.setValue(c.volume * 100)
                self.c_mute.setChecked(c.muted)
                self.c_den.setChecked(bool(e.get("denoise")))
                self.c_fin.setValue(c.fade_in)
                self.c_fout.setValue(c.fade_out)
                self.c_fit.setCurrentIndex(1 if c.fit == "fill" else 0)
                self.c_focus.setValue(int(float(e.get("focus", 0.5)) * 100))
                self.c_motion.setCurrentText(e.get("motion", "None"))
                self.e_bright.setValue(e["brightness"])
                self.e_contrast.setValue(e["contrast"])
                self.e_sat.setValue(e["saturation"])
                self.e_temp.setValue(e["temperature"])
                self.e_vig.setValue(e["vignette"])
                self.e_bw.setChecked(bool(e["bw"]))
                self.e_blur.setValue(e["blur"])
                self.e_sharp.setValue(e["sharpen"])
                self.ov_box.setVisible(ov)
                self._bg_show(c)
                self.tr_box.setVisible(not ov and i < len(p.clips) - 1)
                self.c_fit.setEnabled(not ov)
                self.c_focus.setEnabled(not ov)
                self.c_motion.setEnabled(not ov)
                if ov:
                    self.o_start.setValue(c.start)
                    self.o_track.setCurrentIndex(c.track)
                    self.o_x.setValue(c.x)
                    self.o_y.setValue(c.y)
                    self.o_scale.setValue(c.scale * 100)
                    self.o_rot.setValue(c.rotation)
                    self.o_op.setValue(c.opacity * 100)
                    self.o_key.setChecked(c.key_green)
                    self.o_pos.setCurrentIndex(0)
                else:
                    self.c_trans.setCurrentText(c.transition)
                    self.c_tdur.setValue(c.trans_dur)
                self.setCurrentIndex(1)
            elif k == "text":
                t = it
                self.t_text.setPlainText(t.text)
                self.t_tpl.setCurrentIndex(0)
                self.t_start.setValue(t.start)
                self.t_dur.setValue(t.dur)
                if t.font:
                    self.t_font.setCurrentFont(QFont(t.font))
                self.t_size.setValue(t.size * 100)
                self.t_pos.setCurrentIndex(0 if t.y > 0.66 else 2 if t.y < 0.34 else 1)
                self.t_align.setCurrentIndex(1 if t.align == "left" else 0)
                self.t_anim.setCurrentText(t.anim)
                self.t_box.setChecked(t.box)
                self.t_bold.setChecked(t.bold)
                self.setCurrentIndex(2)
            elif k == "music":
                m = it
                self.m_name.setText(os.path.basename(m.src))
                self.m_track.setCurrentIndex(m.track)
                self.m_start.setValue(m.start)
                self.m_in.setValue(m.src_in)
                self.m_dur.setValue(m.dur)
                self.m_vol.setValue(m.volume * 100)
                self.m_fin.setValue(m.fade_in)
                self.m_fout.setValue(m.fade_out)
                self.m_duck.setChecked(m.duck)
                self.m_den.setChecked(m.denoise)
                self.setCurrentIndex(3)
            else:
                self.preset.setCurrentText(p.preset)
                self.loud.setChecked(p.loudness)
                self.info.setText(f"{p.width} × {p.height}, {p.fps} frames a second · length {tc(p.duration)} · "
                                  f"{len(p.clips)} clips, {len(p.overlays)} overlays, {len(p.texts)} titles, "
                                  f"{len(p.music)} sounds, {len(p.markers)} markers")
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

    def _set_loud(self, on):
        if self.loading:
            return
        self.win.snap(("loud",))
        self.win.p.loudness = bool(on)
        self.win.edited()

    def _clip_changed(self, *_):
        if self.loading:
            return
        k, c = self.item()
        if k not in ("clip", "ov"):
            return
        self.win.snap((k, self.win.tl.sel[1]))
        c.src_in = min(self.c_in.value(), self.c_out.value() - 0.1)
        c.src_out = max(self.c_out.value(), c.src_in + 0.1)
        if c.kind == "video" and c.src_len:
            c.src_out = min(c.src_out, c.src_len)
        c.speed = self.c_speed.value()
        c.volume = self.c_vol.value() / 100
        c.muted = self.c_mute.isChecked()
        c.fade_in, c.fade_out = self.c_fin.value(), self.c_fout.value()
        e = c.effects
        e.update(reverse=self.c_rev.isChecked(), denoise=self.c_den.isChecked(), brightness=self.e_bright.value(),
                 contrast=self.e_contrast.value(), saturation=self.e_sat.value(), temperature=int(self.e_temp.value()),
                 vignette=self.e_vig.value(), bw=self.e_bw.isChecked(), blur=self.e_blur.value(),
                 sharpen=self.e_sharp.value())
        if k == "clip":
            c.fit = "fill" if self.c_fit.currentIndex() == 1 else "fit"
            e["focus"] = self.c_focus.value() / 100
            e["motion"] = self.c_motion.currentText()
            c.transition = self.c_trans.currentText()
            c.trans_dur = self.c_tdur.value()
        else:
            c.start = self.o_start.value()
            c.track = self.o_track.currentIndex()
            c.x, c.y = self.o_x.value(), self.o_y.value()
            c.scale = self.o_scale.value() / 100
            c.rotation = self.o_rot.value()
            c.opacity = self.o_op.value() / 100
            c.key_green = self.o_key.isChecked()
        self.win.edited()

    # ---- background removal (AI) ----
    BG = ("blur", "color", "image", "video")

    def _bg_show(self, c):
        vid = c.kind == "video"
        ov = self.item()[0] == "ov"                 # overlays: the video under it shows through
        self.bg_box.setVisible(vid)
        if not vid:
            return
        self.bg_kind.setVisible(not ov)
        lab = self.bg_form.labelForField(self.bg_kind)
        if lab:
            lab.setVisible(not ov)
        bg = c.bg or getattr(self, "_bg_pending", None) or {}
        self.bg_kind.blockSignals(True)
        self.bg_kind.setCurrentIndex(self.BG.index(bg.get("kind", "blur")) if bg.get("kind") in self.BG else 0)
        self.bg_kind.blockSignals(False)
        self.bg_pick.setVisible(self.bg_kind.currentIndex() > 0 and not ov)
        busy = self.bg_job is not None and self.bg_job[0] == c.id
        why = matting.available()
        on = bool(c.bg) and matting.has_matte(c)
        self.bg_btn.setText(_t("Stop") if busy else "Put the background back" if on else "Remove background")
        self.bg_btn.setEnabled(not why and (busy or self.bg_job is None))
        val = bg.get("value", "")
        self.bg_note.setText(why or ("Working …" if busy else "The video under it shows through." if ov and on else
                                     (os.path.basename(val) if val and self.bg_kind.currentIndex() > 1 and not ov
                                      else "")))

    def _bg_kind_changed(self, idx):
        k, c = self.item()
        if k not in ("clip", "ov"):
            return
        self.bg_pick.setVisible(idx > 0)
        bg = dict(c.bg or {"kind": "blur", "value": ""})
        if bg.get("kind") != self.BG[idx]:
            bg = {"kind": self.BG[idx], "value": "#00B140" if idx == 1 else ""}
        if c.bg:
            self.win.snap(("bg", time.time()))
            c.bg = bg
            self.win.edited()
        self._bg_pending = bg
        if idx > 1 and not bg.get("value"):
            self._bg_choose()
        else:
            self._bg_show(c)

    def _bg_choose(self):
        k, c = self.item()
        if k not in ("clip", "ov"):
            return
        idx = self.bg_kind.currentIndex()
        bg = dict(c.bg or getattr(self, "_bg_pending", None) or {"kind": self.BG[idx], "value": ""})
        bg["kind"] = self.BG[idx]
        if idx == 1:
            col = QColorDialog.getColor(QColor(bg.get("value") or "#00B140"), self, "Background colour")
            if not col.isValid():
                return
            bg["value"] = col.name()
        elif idx > 1:
            filt = ("Pictures (*.png *.jpg *.jpeg *.webp *.bmp)" if idx == 2 else
                    "Videos (*.mp4 *.mov *.mkv *.webm *.avi *.m4v)")
            f, _ = QFileDialog.getOpenFileName(self, _t("Background"), os.path.expanduser("~"), filt)
            if not f:
                return
            bg["value"] = f
        else:
            return
        self._bg_pending = bg
        if c.bg:
            self.win.snap(("bg", time.time()))
            c.bg = bg
            self.win.edited()
        self._bg_show(c)

    def _bg_toggle(self):
        k, c = self.item()
        if k not in ("clip", "ov"):
            return
        if self.bg_job is not None:
            self.bg_job[1].set()
            return
        if c.bg and matting.has_matte(c):
            self.win.snap(("bg-off", time.time()))
            c.bg = None
            self.win.edited()
            self._bg_show(c)
            return
        idx = self.bg_kind.currentIndex()
        bg = dict(getattr(self, "_bg_pending", None) or {})
        if bg.get("kind") != self.BG[idx]:
            bg = {"kind": self.BG[idx], "value": "#00B140" if idx == 1 else ""}
        if k == "ov":
            bg = {"kind": "under", "value": ""}
        if matting.has_matte(c):
            matting.remember(c)
            self.win.snap(("bg-on", time.time()))
            c.bg = bg
            self.win.edited()
            self._bg_show(c)
            return
        stop = threading.Event()
        self.bg_job = (c.id, stop, bg)
        br = self.win.br

        def work():
            try:
                matting.make_matte(c, lambda f: br.matte.emit(c.id, f, ""), stop.is_set)
                br.matte.emit(c.id, -1.0, "")
            except InterruptedError:
                br.matte.emit(c.id, -2.0, "")
            except Exception as e:                                   # noqa: BLE001
                br.matte.emit(c.id, -2.0, str(e))
        threading.Thread(target=work, daemon=True).start()
        self._bg_show(c)

    def _bg_progress(self, cid, f, msg):
        job = self.bg_job
        if f >= 0:
            k, c = self.item()
            if k in ("clip", "ov") and c.id == cid:
                self.bg_note.setText(f"Working … {int(f * 100)} %")
            return
        self.bg_job = None
        clip = next((x for x in list(self.win.p.clips) + list(getattr(self.win.p, "overlays", [])) if x.id == cid),
                    None)
        if f == -1.0 and clip is not None and job:
            self.win.snap(("bg-on", time.time()))
            clip.bg = job[2]
            self.win.edited()
        elif msg:
            QMessageBox.warning(self, _t("Background"), msg)
        k, c = self.item()
        if k in ("clip", "ov"):
            self._bg_show(c)

    def _place(self, idx):
        k, o = self.item()
        if k != "ov" or idx == 0:
            return
        spots = {1: (0.22, 0.22, 0.35), 2: (0.78, 0.22, 0.35), 3: (0.22, 0.78, 0.35), 4: (0.78, 0.78, 0.35),
                 5: (0.5, 0.5, 0.5), 6: (0.5, 0.5, 1.0)}
        x, y, s = spots[idx]
        self.win.snap(("place", time.time()))
        o.x, o.y, o.scale = x, y, s
        self.show_for("ov", self.win.tl.sel[1])
        self.win.edited()

    def _reset_look(self):
        k, c = self.item()
        if k not in ("clip", "ov"):
            return
        self.win.snap(("reset", time.time()))
        for key in ("brightness", "contrast", "saturation", "temperature", "vignette", "bw", "blur", "sharpen"):
            c.effects[key] = model.EFFECTS[key]
        self.show_for(k, self.win.tl.sel[1])
        self.win.edited()

    def _text_changed(self, *_):
        if self.loading:
            return
        k, t = self.item()
        if k != "text":
            return
        self.win.snap(("text", self.win.tl.sel[1]))
        t.text = self.t_text.toPlainText()
        t.start, t.dur = self.t_start.value(), self.t_dur.value()
        t.size = self.t_size.value() / 100
        t.y = (0.85, 0.5, 0.15)[self.t_pos.currentIndex()]
        t.align = "left" if self.t_align.currentIndex() == 1 else "center"
        if t.align == "left" and t.x > 0.3:
            t.x = 0.06
        elif t.align == "center":
            t.x = 0.5
        t.anim = self.t_anim.currentText()
        t.font = self.t_font.currentFont().family()
        t.box, t.bold = self.t_box.isChecked(), self.t_bold.isChecked()
        self.win.edited()

    def _template(self, idx):
        k, t = self.item()
        if k != "text" or idx == 0:
            return
        self.win.snap(("tpl", time.time()))
        t.__dict__.update(model.TITLE_TEMPLATES[self.t_tpl.currentText()])
        self.show_for("text", self.win.tl.sel[1])
        self.win.edited()

    def _pick_color(self):
        k, t = self.item()
        if k != "text":
            return
        c = QColorDialog.getColor(QColor(t.color), self, "Title colour")
        if c.isValid():
            self.win.snap(("text-color", time.time()))
            t.color = c.name()
            self.win.edited()

    def _music_changed(self, *_):
        if self.loading:
            return
        k, m = self.item()
        if k != "music":
            return
        self.win.snap(("music", self.win.tl.sel[1]))
        m.track = self.m_track.currentIndex()
        m.start, m.src_in, m.dur = self.m_start.value(), self.m_in.value(), self.m_dur.value()
        m.volume = self.m_vol.value() / 100
        m.fade_in, m.fade_out = self.m_fin.value(), self.m_fout.value()
        m.duck, m.denoise = self.m_duck.isChecked(), self.m_den.isChecked()
        self.win.edited()


# ------------------------------------------------------------------------------------------------ preview --
class Preview(QGraphicsView):
    """the picture at the playhead: the video (Qt Multimedia) while playing; the exact export picture when paused"""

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
        self.overlays = []
        self.titles = QGraphicsPixmapItem()
        self.titles.setZValue(30)                # over the exact paused picture too
        self.scene_.addItem(self.titles)
        self.exact = QGraphicsPixmapItem()
        self.exact.setZValue(20)
        self.exact.setTransformationMode(Qt.SmoothTransformation)
        self.scene_.addItem(self.exact)
        self.set_shape(1920, 1080)

    def set_shape(self, w, h):
        self.W, self.H = w, h
        self.scene_.setSceneRect(0, 0, w, h)
        self.frame.setRect(0, 0, w, h)
        self.video.setSize(QRectF(0, 0, w, h).size())
        self.video.setAspectRatioMode(Qt.KeepAspectRatio)
        self.exact.hide()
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

    def show_overlays(self, items, pixmap_of):
        """overlays while playing: their picture at the right place (the exact look shows when paused)"""
        for it in self.overlays:
            self.scene_.removeItem(it)
        self.overlays = []
        for o in sorted(items, key=lambda x: x.track):
            pm = pixmap_of(o)
            if pm is None or pm.isNull():
                continue
            w = self.W * o.scale
            pm = pm.scaledToWidth(max(2, int(w)), Qt.SmoothTransformation)
            gi = QGraphicsPixmapItem(pm)
            gi.setZValue(5 + o.track)
            gi.setOpacity(o.opacity)
            gi.setTransformOriginPoint(pm.width() / 2, pm.height() / 2)
            gi.setRotation(o.rotation)
            gi.setPos(self.W * o.x - pm.width() / 2, self.H * o.y - pm.height() / 2)
            self.scene_.addItem(gi)
            self.overlays.append(gi)

    def show_exact(self, png):
        pm = QPixmap(png)
        if pm.isNull():
            return
        self.exact.setPixmap(pm.scaled(self.W, self.H, Qt.IgnoreAspectRatio, Qt.SmoothTransformation))
        self.exact.show()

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
        ui.fit_window(self, 1360, 860)
        self.setMinimumSize(860, 600)
        self.setAcceptDrops(True)
        self.p = model.Project()
        self.saved_json = self.p.to_json()
        self._snap_key = None
        self.playing = False
        self.cur_clip = None              # id of the clip loaded in the player
        self.cur_music = None
        self.title_key = None
        self.ov_key = None
        self.frame_gen = 0
        self.ov_pix = {}                  # overlay id -> QPixmap for the playing preview
        self.proxy_jobs = set()           # cut-out preview videos being made
        self.br = Bridge()
        self.br.thumb.connect(self._got_thumb)
        self.br.wave.connect(self._got_wave)
        self.br.frame.connect(self._got_frame)
        self.br.proxy.connect(self._proxy_ready)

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
        self.exact_timer = QTimer(self, singleShot=True, interval=220, timeout=self._exact_frame)

        self.tl = Timeline(self.p)
        self.tl.seek.connect(self.seek)
        self.tl.selected.connect(self._selected)
        self.tl.changed.connect(self.edited)
        self.tl.edit_begin.connect(lambda: self.snap(("drag", time.time())))

        self.inspector = Inspector(self)
        self.bin = QListWidget()
        self.bin.setIconSize(QSize(96, 54))
        self.bin.setToolTip("Your media. Double-click to add it at the playhead; right-click for more.")
        self.bin.itemDoubleClicked.connect(lambda it: self.add_files([it.data(Qt.UserRole)]))
        self.bin.setContextMenuPolicy(Qt.CustomContextMenu)
        self.bin.customContextMenuRequested.connect(self._bin_menu)

        # ---- layout: media | preview + transport | settings ; tools + timeline below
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
        self.play_btn.setToolTip(_t("Play / pause (Space)"))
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
        self.snap_btn = QToolButton()
        self.snap_btn.setText(_t("Snap"))
        self.snap_btn.setCheckable(True)
        self.snap_btn.setChecked(True)
        self.snap_btn.setToolTip(_t("Edges snap to the playhead, cuts and markers"))
        self.snap_btn.toggled.connect(lambda on: setattr(self.tl, "snapping", on))
        transport.addWidget(self.snap_btn)
        self.zoom = QSlider(Qt.Horizontal)
        self.zoom.setRange(2, 400)
        self.zoom.setValue(60)
        self.zoom.setMaximumWidth(140)
        self.zoom.setToolTip(_t("Zoom the timeline (Ctrl + wheel)"))
        self.zoom.valueChanged.connect(self._zoom)
        transport.addWidget(QLabel(_t("Zoom")))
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
                              ("Overlay", "Picture in picture, logo or green-screen video on V2 (O)", self.add_overlay),
                              ("Title", "Add a title at the playhead (T)", self.add_title),
                              ("Music", "Background music on A1", self.add_music),
                              ("Voice", "A voice-over on A2", self.add_voice),
                              ("Captions", "Auto captions from what people say (offline)", self.auto_captions),
                              ("Cut", "Cut the clip at the playhead (S)", self.split),
                              ("Marker", "Set a marker at the playhead (M)", self.add_marker),
                              ("Remove", "Remove the selected item (Delete)", self.delete),
                              ("Undo", "Undo (Ctrl+Z)", self.undo), ("Redo", "Redo (Ctrl+Y)", self.redo)):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            tools.addWidget(b)
        tools.addStretch(1)
        live_btn = QPushButton(_t("●  Live"))
        live_btn.setToolTip("Live studio: record your screen and camera, or go live on YouTube, Twitch, TikTok … "
                            "(Ctrl+L)")
        live_btn.clicked.connect(self.open_live)
        tools.addWidget(live_btn)
        self.export_btn = QPushButton(_t("Export …"))
        self.export_btn.setToolTip(_t("Make the video file for YouTube, TikTok, Instagram … (Ctrl+E)"))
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
        top.setSizes([200, 820, 310])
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
        vsplit.setStretchFactor(1, 2)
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
        geo = settings().value("geometry")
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
        fm = mb.addMenu(_t("File"))
        act(fm, "New project", self.new_project, "Ctrl+N")
        act(fm, "Open project …", self.open_project, "Ctrl+O")
        act(fm, "Save project", self.save, "Ctrl+S")
        act(fm, "Save project as …", self.save_as, "Ctrl+Shift+S")
        fm.addSeparator()
        act(fm, "Import media …", self.import_media, "Ctrl+I")
        act(fm, "Export video …", self.export, "Ctrl+E")
        act(fm, "Save this frame as picture …", self.save_frame, "Ctrl+Shift+E")
        fm.addSeparator()
        act(fm, "Live studio: record or go live …", self.open_live, "Ctrl+L")
        act(fm, "Live connections (YouTube, Twitch, TikTok …) …", self.live_connections)
        fm.addSeparator()
        act(fm, "Exit", self.close, "Ctrl+Q")
        em = mb.addMenu(_t("Edit"))
        act(em, "Undo", self.undo, "Ctrl+Z")
        act(em, "Redo", self.redo, "Ctrl+Y")
        em.addSeparator()
        act(em, "Cut clip at playhead", self.split, "S")
        act(em, "Freeze frame here", self.freeze_frame, "Shift+F")
        act(em, "Duplicate", self.duplicate, "Ctrl+D")
        act(em, "Remove", self.delete, "Delete")
        em.addSeparator()
        act(em, "Add overlay (picture in picture, logo) …", self.add_overlay, "O")
        act(em, "Add title", self.add_title, "T")
        act(em, "Add music …", self.add_music)
        act(em, "Add voice-over …", self.add_voice)
        em.addSeparator()
        act(em, "Set marker", self.add_marker, "M")
        act(em, "Remove markers", self.clear_markers)
        cm = mb.addMenu(_t("Captions"))
        act(cm, "Auto captions (from speech) …", self.auto_captions, "Ctrl+Shift+C")
        act(cm, "Import captions (.srt) …", self.import_srt)
        act(cm, "Export captions (.srt) …", self.export_srt)
        cm.addSeparator()
        act(cm, "Speech model …", self.model_info)
        vm = mb.addMenu(_t("View"))
        act(vm, "Play / pause", self.toggle, "Space")
        act(vm, "To the start", lambda: self.seek(0), "Home")
        act(vm, "To the end", lambda: self.seek(self.p.duration), "End")
        act(vm, "Next frame", lambda: self.step(1), "Right")
        act(vm, "Previous frame", lambda: self.step(-1), "Left")
        act(vm, "Next marker or cut", lambda: self.jump(1), "Shift+Right")
        act(vm, "Previous marker or cut", lambda: self.jump(-1), "Shift+Left")
        vm.addSeparator()
        act(vm, "Show the whole timeline", self.tl.fit_all, "Ctrl+0")
        act(vm, "Zoom in", lambda: self.zoom.setValue(int(self.zoom.value() * 1.3) + 1), "Ctrl+=")
        act(vm, "Zoom out", lambda: self.zoom.setValue(int(self.zoom.value() / 1.3)), "Ctrl+-")
        ui.install_help_menu(self, APP_NAME, self.about)

    def open_live(self):
        if getattr(self, "live", None) is None:
            try:
                import digonto_live
                self.live = digonto_live.LiveWindow(self)
            except Exception as e:  # noqa: BLE001
                QMessageBox.warning(self, _t("Live studio"), f"The live studio cannot start here:\n{e}")
                return
        self.live.show()
        self.live.raise_()
        self.live.activateWindow()

    def live_connections(self):
        import digonto_live
        digonto_live.Connections(self).exec()
        if getattr(self, "live", None) is not None:
            self.live._update_targets()

    def about(self):
        html = ("<p>Easy video editing for content creators, like the basics of Premiere: main track with cuts and "
                "transitions, overlays (picture in picture, logo, green screen), titles with templates, music and "
                "voice-over that get quieter while people talk, colour, effects, motion, speed and reverse, "
                "markers, and auto captions made on your computer.</p>"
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
        self.ov_key = None
        self.show_at(self.tl.head)

    def _selected(self, kind, i):
        self._snap_key = None
        self.inspector.show_for(kind, i)

    # ---- media in
    def import_media(self):
        files, _ = QFileDialog.getOpenFileNames(self, _t("Import media"), settings().value(
            "import_dir", os.path.expanduser("~")), MEDIA_FILTER)
        if files:
            settings().setValue("import_dir", os.path.dirname(files[0]))
            self.add_files(files)

    def _bin_menu(self, pos):
        it = self.bin.itemAt(pos)
        if it is None:
            return
        f = it.data(Qt.UserRole)
        m = QMenu(self)
        m.addAction(_t("Add to the main track (V1)"), lambda: self.add_files([f]))
        if kind_of(f) != "audio":
            m.addAction(_t("Add as overlay (V2)"), lambda: self.add_files([f], where="overlay"))
        m.addAction(_t("Add its sound as music (A1)"), lambda: self.add_files([f], where="music"))
        m.addAction(_t("Add its sound as voice (A2)"), lambda: self.add_files([f], where="voice"))
        m.exec(self.bin.mapToGlobal(pos))

    def open_paths(self, paths):
        projects = [x for x in paths if x.lower().endswith(PROJECT_EXT)]
        if projects:
            self.open_path(projects[0])
        rest = [x for x in paths if not x.lower().endswith(PROJECT_EXT)]
        if rest:
            self.add_files(rest)

    def open_path(self, path):
        if os.path.basename(path).startswith("digonto-live-request"):     # the "Digonto Live" shortcut
            try:
                os.remove(path)
            except OSError:
                pass
            QTimer.singleShot(0, self.open_live)
            return self
        if path.lower().endswith(PROJECT_EXT):
            self.load_project(path)
        else:
            self.add_files([path])

    def add_files(self, files, where="auto"):
        """where: auto (pictures and videos to V1 at the playhead, sound to A1), overlay, music, voice"""
        bad = []
        added = 0
        for f in files:
            try:
                info = media.probe(f)
            except Exception as e:  # noqa: BLE001
                bad.append(f"{os.path.basename(f)}: {e}")
                continue
            self._to_bin(f, info)
            k = kind_of(f)
            still = k == "image" or (info.has_video and info.duration < 0.2)
            self.snap(("add", time.time()))
            if where in ("music", "voice") or (where == "auto" and (k == "audio" or not info.has_video)):
                if not info.has_audio:
                    bad.append(f"{os.path.basename(f)}: no sound in this file")
                    continue
                room = max(self.p.duration - self.tl.head, 5.0) if self.p.clips else info.duration
                m = model.MusicItem(f, start=self.tl.head, src_in=0.0, dur=max(1.0, min(info.duration, room)))
                m.src_len = info.duration
                if where == "voice":
                    m.track, m.volume, m.fade_in, m.fade_out, m.duck = 1, 1.0, 0.0, 0.3, False
                self.p.music.append(m)
                self._load_wave(m)
            elif where == "overlay":
                o = model.Overlay(f, 0.0, STILL_SECONDS if still else info.duration, "image" if still else "video",
                                  info.has_audio, (info.width, info.height))
                o.start = self.tl.head
                if not still:
                    o.src_len = info.duration
                    o.src_out = min(info.duration, max(1.0, (self.p.duration - self.tl.head) or info.duration))
                self.p.overlays.append(o)
                self._load_thumb(o)
                self.tl.sel = ("ov", len(self.p.overlays) - 1)
            else:
                if still:
                    c = model.Clip(f, 0.0, STILL_SECONDS, "image", False, (info.width, info.height))
                else:
                    c = model.Clip(f, 0.0, info.duration, "video", info.has_audio, (info.width, info.height))
                    c.src_len = info.duration
                at = self.tl.head if self.p.clips else 0.0
                if self.p.clips and self.tl.head >= self.p.duration - 0.05:
                    at = self.p.duration
                idx = self.p.insert_clip(at, c)
                if len(self.p.clips) == 1 and not self.p.path:          # first clip decides the shape
                    self._shape_from(info)
                self._load_thumb(c)
                for cc in self.p.clips:
                    if cc.id not in self.tl.thumbs:
                        self._load_thumb(cc)
                self.tl.set_head(self.p.clip_starts()[idx] + c.length)
            added += 1
            ui.add_recent(SLUG, f)
        if added:
            self.tl.fit_all() if len(self.p.clips) <= 1 else self.tl.update()
            self.edited()
            self.inspector.show_for(*self.tl.sel)
        if bad:
            QMessageBox.warning(self, _t("Import"), "Some files could not be added:\n\n" + "\n".join(bad))

    def _shape_from(self, info):
        """a phone video held upright starts an upright project (Shorts / TikTok / Reels)"""
        name = "YouTube Shorts" if info.height > info.width else "YouTube (1080p)"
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

    def add_overlay(self):
        f, _ = QFileDialog.getOpenFileName(self, _t("Add overlay (picture in picture, logo, green screen)"),
                                           settings().value("import_dir", os.path.expanduser("~")), VISUAL_FILTER)
        if f:
            self.add_files([f], where="overlay")

    def add_music(self):
        f, _ = QFileDialog.getOpenFileName(self, _t("Add music"), settings().value(
            "import_dir", os.path.expanduser("~")), SOUND_FILTER)
        if f:
            self.add_files([f], where="music")

    def add_voice(self):
        f, _ = QFileDialog.getOpenFileName(self, _t("Add a voice-over"), settings().value(
            "import_dir", os.path.expanduser("~")), SOUND_FILTER)
        if f:
            self.add_files([f], where="voice")

    def split(self):
        if self.p.split(self.tl.head):
            self._snap_key = None
            for c in self.p.clips:
                if c.id not in self.tl.thumbs:
                    self._load_thumb(c)
            self.edited()
        else:
            self.toast("Move the playhead onto a clip first (not at its very start or end).")

    def add_marker(self):
        if self.p.add_marker(self.tl.head):
            self._snap_key = None
            self.edited()

    def clear_markers(self):
        if self.p.markers:
            self.p.snapshot()
            self.p.markers = []
            self._snap_key = None
            self.edited()

    def jump(self, d):
        pts = sorted(set(self.p.markers + self.p.clip_starts() + [self.p.duration]))
        t = self.tl.head
        nxt = [x for x in pts if x > t + 1e-3] if d > 0 else [x for x in pts if x < t - 1e-3]
        if nxt:
            self.seek(nxt[0] if d > 0 else nxt[-1])

    def freeze_frame(self):
        """a still of the frame at the playhead, put in for 2 seconds (like Premiere's freeze frame)"""
        i, c, _ = self.p.clip_at(self.tl.head)
        if c is None:
            self.toast("Move the playhead onto a clip first.")
            return
        self.pause()
        png = os.path.join(frames_dir(), f"freeze-{time.strftime('%Y%m%d-%H%M%S')}.png")
        if not self._render_frame(png, full=True):
            self.toast("The frame could not be made.")
            return
        self.p.snapshot()
        self._snap_key = None
        still = model.Clip(png, 0.0, FREEZE_SECONDS, "image", False, (self.p.width, self.p.height))
        still.fit = "fill"
        idx = self.p.insert_clip(self.tl.head, still)
        self._load_thumb(still)
        for cc in self.p.clips:
            if cc.id not in self.tl.thumbs:
                self._load_thumb(cc)
        self.tl.sel = ("clip", idx)
        self.edited()
        self.toast(f"Freeze frame added ({FREEZE_SECONDS:g} s)")

    def _render_frame(self, png, full=False):
        """the exact picture at the playhead, made with the export engine (titles hidden from the frame)"""
        try:
            saved, self.p.texts = self.p.texts, []
            try:
                return render.frame(self.p, self.tl.head, png, half=not full)
            finally:
                self.p.texts = saved
        except Exception:  # noqa: BLE001
            return False

    def save_frame(self):
        if not self.p.clips:
            return
        self.pause()
        f, _ = QFileDialog.getSaveFileName(self, _t("Save this frame as picture"), os.path.join(
            frames_dir(), f"frame-{tc(self.tl.head).replace(':', '-')}.png"), "PNG picture (*.png);;JPEG (*.jpg)")
        if not f:
            return
        ok = render.frame(self.p, self.tl.head, f)
        self.toast("Frame saved" if ok else "The frame could not be saved.")

    def duplicate(self):
        kind, i = self.tl.sel
        if kind == "clip":
            self.p.snapshot()
            c = model.Clip.from_dict(self.p.clips[i].to_dict())
            c.id = model.new_id()
            self.p.clips.insert(i + 1, c)
            self.tl.thumbs[c.id] = self.tl.thumbs.get(self.p.clips[i].id)
        elif kind == "ov":
            self.p.snapshot()
            o = model.Overlay.from_dict(self.p.overlays[i].to_dict())
            o.id, o.start = model.new_id(), o.start + o.length
            self.p.overlays.append(o)
            self.tl.thumbs[o.id] = self.tl.thumbs.get(self.p.overlays[i].id)
        elif kind == "text":
            self.p.snapshot()
            t = model.TextItem.from_dict(dict(self.p.texts[i].to_dict()))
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
        elif kind in ("ov", "text", "music") and 0 <= i < len(self.tl.items(kind)):
            self.p.snapshot()
            del self.tl.items(kind)[i]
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
        for c in self.p.clips + self.p.overlays:
            if c.id not in self.tl.thumbs:
                self._load_thumb(c)
        for m in self.p.music:
            if m.id not in self.tl.waves:
                self._load_wave(m)
        self.inspector.show_for("", -1)
        self.preview_shape()
        self.edited()

    # ---- captions
    def auto_captions(self):
        if not self.p.clips:
            QMessageBox.information(self, _t("Auto captions"), "Add a video with people talking first.")
            return
        self.pause()
        CaptionsDialog(self).exec()

    def add_captions(self, segments, template="Subtitle", replace=True):
        self.p.snapshot()
        self._snap_key = None
        if replace:
            self.p.texts = [t for t in self.p.texts if not getattr(t, "caption", False)]
        for a, b, text in segments:
            t = self.p.add_caption(a, b, text, template)
            t.caption = True
        self.edited()
        self.toast(f"{len(segments)} captions added on the Titles track")

    def import_srt(self):
        f, _ = QFileDialog.getOpenFileName(self, _t("Import captions"), os.path.expanduser("~"), "Subtitles (*.srt)")
        if not f:
            return
        try:
            with open(f, encoding="utf-8-sig", errors="replace") as fh:
                text = fh.read()
        except OSError as e:
            QMessageBox.warning(self, APP_NAME, str(e))
            return
        self.p.snapshot()
        self._snap_key = None
        n = self.p.import_srt(text)
        self.edited()
        self.toast(f"{n} captions imported")

    def export_srt(self):
        if not self.p.texts:
            QMessageBox.information(self, APP_NAME, "There are no titles or captions to save.")
            return
        base = os.path.splitext(self.p.path)[0] if self.p.path else os.path.join(os.path.expanduser("~"), "captions")
        f, _ = QFileDialog.getSaveFileName(self, _t("Export captions"), base + ".srt", "Subtitles (*.srt)")
        if f:
            with open(f, "w", encoding="utf-8") as fh:
                fh.write(self.p.export_srt())
            self.toast("Captions saved - upload the .srt next to the video on YouTube")

    def model_info(self):
        p = captions.model_path()
        if not captions.engine_ok():
            QMessageBox.information(self, _t("Speech model"), "Auto captions are not available on this computer type.")
            return
        if captions.have_model():
            r = QMessageBox.question(self, _t("Speech model"), f"The speech model is installed ({captions.MODEL['size'] // 1048576} "
                                     f"MB):\n{p}\n\nRemove it to free the space? (It is downloaded again when needed.)")
            if r == QMessageBox.Yes:
                try:
                    os.remove(p)
                except OSError:
                    pass
        else:
            QMessageBox.information(self, _t("Speech model"), "The speech model is not downloaded yet. It is downloaded "
                                    f"once ({captions.MODEL['size'] // 1048576} MB) the first time you make auto captions.")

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
            self.preview.exact.hide()
            self.play_btn.setText("⏸")
            self._t0, self._h0 = time.monotonic(), self.tl.head
            self.cur_clip = None
            self.cur_music = None
            self._tick()
            self.tick.start()

    def pause(self):
        was = self.playing
        self.playing = False
        self.play_btn.setText("▶")
        self.tick.stop()
        self.player.pause()
        self.music_player.pause()
        if was:
            self.exact_timer.start()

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

    def _proxy_size(self):
        w, h = max(2, self.p.width), max(2, self.p.height)
        k = 640 / max(w, h)
        return max(2, int(w * k) // 2 * 2), max(2, int(h * k) // 2 * 2)

    def _proxy_for(self, c):
        """the ready cut-out preview video of a clip with its background removed ('' = not (yet) there)"""
        if not (c.kind == "video" and c.bg and c.matte and matting.has_matte(c)):
            return ""
        W, H = self._proxy_size()
        path = render.cutout_proxy_path(c, W, H)
        if os.path.isfile(path):
            return path
        if path not in self.proxy_jobs:
            self.proxy_jobs.add(path)
            one = model.Clip.from_dict(c.to_dict())

            def work():
                try:
                    render.cutout_proxy(one, W, H)
                finally:
                    self.br.proxy.emit(path)
            threading.Thread(target=work, daemon=True).start()
        return ""

    def _proxy_ready(self, path):
        self.proxy_jobs.discard(path)
        self.cur_clip = None                    # the next tick / show picks the new preview video
        self.ov_key = None
        if not self.playing:
            self.show_at(self.tl.head)

    def _ov_pixmap(self, o):
        key = o.id
        if o.kind == "video" and o.bg and matting.has_matte(o):
            key = f"{o.id}|cut|{matting.matte_for(o)[0]}|{o.src_in:.2f}"
        pm = self.ov_pix.get(key)
        if pm is None and key != o.id:
            png = os.path.join(matting.cache_dir(), f"s-{abs(hash(key))}.png")
            pm = QPixmap(png) if os.path.isfile(png) or render.cutout_still(o, o.src_in + 0.3, png) else QPixmap()
            self.ov_pix[key] = pm
        if pm is None:
            if o.kind == "image":
                pm = QPixmap(o.src)
            else:
                png = media.thumbnail(o.src, o.src_in + 0.3, 360)
                pm = QPixmap()
                if png:
                    pm.loadFromData(png)
            self.ov_pix[key] = pm
        return pm

    def show_at(self, t, live=False):
        """put the right clip, overlays, music and titles on the preview for time t"""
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
            src_t = (c.src_out - into * c.speed) if c.effects.get("reverse") else (c.src_in + into * c.speed)
            proxy = self._proxy_for(c)
            ckey = c.id + ("|" + proxy if proxy else "")
            if proxy:                                   # the AI cut-out on its new background (made once)
                src_t -= c.matte["in"]
            if self.cur_clip != ckey:
                self.preview.show_video()
                self.preview.set_fill(c.fit == "fill" and not proxy)
                self.player.setSource(QUrl.fromLocalFile(proxy or c.src))
                self.player.setPlaybackRate(c.speed)
                if self.audio is not None:
                    self.audio.setVolume(0 if c.muted else min(1.0, c.volume))
                self.cur_clip = ckey
                self.player.setPosition(int(src_t * 1000))
                (self.player.play if live and not c.effects.get("reverse") else self.player.pause)()
            elif not live or c.effects.get("reverse"):
                self.player.setPosition(int(src_t * 1000))
            elif abs(self.player.position() / 1000 - src_t) > 0.4:         # drifted (slow disk): catch up
                self.player.setPosition(int(src_t * 1000))
        # overlays
        on = [o for o in self.p.overlays if o.start <= t < o.start + o.length]
        key = tuple((o.id, o.x, o.y, o.scale, o.rotation, o.opacity, o.track, bool(o.bg)) for o in on) + \
            (self.p.width, self.p.height)
        if key != self.ov_key:
            self.ov_key = key
            self.preview.show_overlays(on, self._ov_pixmap)
        # music and voice (only while playing; one at a time in the preview, all of them in the export)
        if live:
            m = next((m for m in sorted(self.p.music, key=lambda x: -x.track) if m.start <= t < m.start + m.dur), None)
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
        on_t = tuple((k, x.text, x.size, x.x, x.y, x.color, x.box, x.bold, x.font, x.align)
                     for k, x in enumerate(self.p.texts) if x.start <= t < x.start + x.dur and x.text.strip())
        key = (on_t, self.p.width, self.p.height)
        if key != self.title_key:
            self.title_key = key
            self._draw_titles([self.p.texts[k[0]] for k in on_t])
        if not live:
            self.preview.exact.hide()
            self.exact_timer.start()

    def _exact_frame(self):
        """paused: replace the quick preview by the exact picture of the export (colour, effects, overlays)"""
        if self.playing or not self.p.clips:
            return
        self.frame_gen += 1
        gen, t = self.frame_gen, self.tl.head
        path = os.path.join(tempfile.gettempdir(), f"digonto-video-preview-{os.getpid()}-{gen % 4}.png")
        proj = model.Project()
        proj._load(__import__("json").loads(self.p.to_json()))
        proj.texts = []                      # the titles are drawn by the quick preview on top

        def work():
            try:
                ok = render.frame(proj, t, path, half=True)
            except Exception:  # noqa: BLE001
                ok = False
            if ok:
                self.br.frame.emit(gen, path)
        threading.Thread(target=work, daemon=True).start()

    def _got_frame(self, gen, path):
        if gen == self.frame_gen and not self.playing:
            self.preview.show_exact(path)

    def _draw_titles(self, items):
        if not items:
            self.preview.titles.hide()
            return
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
        self.ov_pix.clear()
        self.tl.head = 0.0
        self.saved_json = p.to_json()
        for c in p.clips + p.overlays:
            self._load_thumb(c)
        for m in p.music:
            self._load_wave(m)
        self.inspector.show_for("", -1)
        self.preview_shape()
        self.tl.fit_all()
        self.edited()

    def open_project(self):
        f, _ = QFileDialog.getOpenFileName(self, _t("Open project"), os.path.expanduser("~"),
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
        f, _ = QFileDialog.getSaveFileName(self, _t("Save project"), os.path.join(os.path.expanduser("~"), "My video"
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
            QMessageBox.information(self, _t("Export"), "The timeline is empty. Import a video or picture first.")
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
        settings().setValue("geometry", self.saveGeometry())
        self.pause()
        super().closeEvent(e)


def main():
    if "--version" in sys.argv:
        print(VERSION)
        return
    ui.mac_app_name(APP_NAME)
    app = QApplication(sys.argv)
    want_live = "--live" in sys.argv          # the "Digonto Live" shortcut: open the Live studio
    fwd = sys.argv[1:]
    if want_live:                             # an open copy gets a small request file and opens its Live studio
        req = os.path.join(tempfile.gettempdir(), f"digonto-live-request-{os.getpid()}")
        open(req, "w").close()
        fwd = [req]
    if ui.forward_to_running(SLUG, fwd):
        os._exit(0)
    if want_live:
        try:
            os.remove(fwd[0])
        except OSError:
            pass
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
    if sys.platform == "darwin":      # only macOS sends these; elsewhere a filter on every event costs speed
        app.installEventFilter(opener)
    files = [a for a in sys.argv[1:] if os.path.exists(a)]
    w = Main(files)
    opener.win = w
    w.show()
    if opener.pending:
        w.open_paths(opener.pending)
    if want_live:
        QTimer.singleShot(300, w.open_live)
    if sys.platform == "darwin":              # macOS: right-click the Dock icon > Live studio
        from PySide6.QtWidgets import QMenu as _QMenu
        dock = _QMenu(w)
        dock.addAction(_t("Live studio: record or go live"), w.open_live)
        dock.setAsDockMenu()
        w._dock_menu = dock
    ui.serve_single(SLUG, w, w.open_path)
    rc = app.exec()
    os._exit(rc)


if __name__ == "__main__":
    main()
