"""The timeline: a video track (clips), a title track and a music track, with a playhead.

Mouse: click = select / move the playhead; drag a clip = move it to another place; drag a clip's left or right edge =
trim; drag a title or music block = move it in time, its right edge = make it longer or shorter. Ctrl + wheel = zoom."""
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QWidget

RULER, TRACK_V, TRACK_T, TRACK_M, GAP, LEFT = 26, 64, 30, 40, 6, 74
EDGE = 7

C_BG = QColor("#120C2A")
C_TRACK = QColor("#1B1340")
C_LINE = QColor("#3B2F6B")
C_TEXT = QColor("#F3EAF7")
C_SOFT = QColor("#9F8BB5")
C_CLIP = (QColor("#4A2C8A"), QColor("#7B2A74"))
C_TITLE = (QColor("#B0397A"), QColor("#D8456A"))
C_MUSIC = (QColor("#1D5FA8"), QColor("#2BB8C9"))
C_SEL = QColor("#FFB05A")
C_HEAD = QColor("#FF6F8E")


def tc(t):
    t = max(0.0, t)
    m, s = divmod(t, 60)
    return f"{int(m)}:{s:04.1f}"


class Timeline(QWidget):
    changed = Signal()                 # the edit changed (save / preview must follow)
    seek = Signal(float)               # the playhead moved by the user
    selected = Signal(str, int)        # ("clip"|"text"|"music"|"", index)
    edit_begin = Signal()              # an edit by mouse starts (for undo)

    def __init__(self, project):
        super().__init__()
        self.p = project
        self.pps = 60.0                # pixels per second
        self.head = 0.0
        self.sel = ("", -1)
        self.thumbs = {}               # clip id -> QPixmap
        self.waves = {}                # music id -> list of peaks
        self.drag = None
        self.scroll = 0.0              # seconds hidden at the left
        self.setMinimumHeight(RULER + TRACK_V + TRACK_T + TRACK_M + GAP * 4)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)

    # ---- geometry
    def y_of(self, track):
        return {"clip": RULER + GAP, "text": RULER + GAP * 2 + TRACK_V,
                "music": RULER + GAP * 3 + TRACK_V + TRACK_T}[track]

    def h_of(self, track):
        return {"clip": TRACK_V, "text": TRACK_T, "music": TRACK_M}[track]

    def x_of(self, t):
        return LEFT + (t - self.scroll) * self.pps

    def t_of(self, x):
        return max(0.0, (x - LEFT) / self.pps + self.scroll)

    def blocks(self):
        """(kind, index, start, length)"""
        out = []
        for i, (s, c) in enumerate(zip(self.p.clip_starts(), self.p.clips)):
            out.append(("clip", i, s, c.length))
        for i, t in enumerate(self.p.texts):
            out.append(("text", i, t.start, t.dur))
        for i, m in enumerate(self.p.music):
            out.append(("music", i, m.start, m.dur))
        return out

    def rect_of(self, kind, s, L):
        return QRectF(self.x_of(s), self.y_of(kind), max(4.0, L * self.pps), self.h_of(kind))

    def hit(self, pos):
        for kind, i, s, L in reversed(self.blocks()):
            r = self.rect_of(kind, s, L)
            if r.contains(pos):
                if pos.x() >= r.right() - EDGE:
                    return kind, i, "right"
                if pos.x() <= r.left() + EDGE and kind == "clip":
                    return kind, i, "left"
                return kind, i, "body"
        return None

    def fit_all(self):
        d = max(self.p.duration, max((t.start + t.dur for t in self.p.texts), default=0),
                max((m.start + m.dur for m in self.p.music), default=0), 5.0)
        self.scroll = 0.0
        self.pps = max(4.0, (self.width() - LEFT - 30) / d)
        self.update()

    # ---- drawing
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), C_BG)
        f = QFont(self.font())
        f.setPixelSize(11)
        p.setFont(f)
        # track names and lanes
        for kind, name in (("clip", "Video"), ("text", "Titles"), ("music", "Music")):
            y, h = self.y_of(kind), self.h_of(kind)
            p.fillRect(QRectF(LEFT, y, self.width() - LEFT, h), C_TRACK)
            p.setPen(C_SOFT)
            p.drawText(QRectF(6, y, LEFT - 10, h), Qt.AlignVCenter | Qt.AlignLeft, name)
        # ruler
        p.setPen(C_LINE)
        p.drawLine(LEFT, RULER - 1, self.width(), RULER - 1)
        step = next(s for s in (0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600) if s * self.pps >= 60)
        t = (int(self.scroll / step)) * step
        while self.x_of(t) < self.width():
            x = self.x_of(t)
            if x >= LEFT:
                p.setPen(C_LINE)
                p.drawLine(QPointF(x, RULER - 8), QPointF(x, RULER - 1))
                p.setPen(C_SOFT)
                p.drawText(QPointF(x + 3, RULER - 10), tc(t))
            t += step
        p.setClipRect(QRectF(LEFT, 0, self.width() - LEFT, self.height()))
        for kind, i, s, L in self.blocks():
            r = self.rect_of(kind, s, L).adjusted(1, 1, -1, -1)
            col = {"clip": C_CLIP, "text": C_TITLE, "music": C_MUSIC}[kind]
            g = QLinearGradient(r.topLeft(), r.bottomLeft())
            g.setColorAt(0, col[1])
            g.setColorAt(1, col[0])
            path = QPainterPath()
            path.addRoundedRect(r, 6, 6)
            p.fillPath(path, g)
            p.save()
            p.setClipPath(path, Qt.IntersectClip)
            if kind == "clip":
                c = self.p.clips[i]
                pm = self.thumbs.get(c.id)
                if pm is not None and not pm.isNull():
                    sp = pm.scaledToHeight(int(r.height()), Qt.SmoothTransformation)
                    x = r.left()
                    while x < r.right():                  # film strip: the frame repeated along the clip
                        p.drawPixmap(QPointF(x, r.top()), sp)
                        x += max(20, sp.width())
                label = c.src.replace("\\", "/").split("/")[-1]
                if c.speed != 1:
                    label += f"  {c.speed:g}×"
                p.fillRect(QRectF(r.left(), r.bottom() - 16, r.width(), 16), QColor(0, 0, 0, 120))
                p.setPen(C_TEXT)
                p.drawText(r.adjusted(6, 0, -4, -2), Qt.AlignBottom | Qt.AlignLeft, label)
            elif kind == "text":
                p.setPen(C_TEXT)
                p.drawText(r.adjusted(8, 0, -4, 0), Qt.AlignVCenter | Qt.AlignLeft,
                           "T  " + (self.p.texts[i].text or "").replace("\n", " "))
            else:
                m = self.p.music[i]
                w = self.waves.get(m.id)
                if w:
                    p.setPen(QPen(QColor(255, 255, 255, 120), 1))
                    mid = r.center().y()
                    n = len(w)
                    for k in range(int(r.width())):
                        v = w[min(n - 1, int(k / max(r.width(), 1) * n))] * r.height() * 0.42
                        p.drawLine(QPointF(r.left() + k, mid - v), QPointF(r.left() + k, mid + v))
                p.setPen(C_TEXT)
                p.drawText(r.adjusted(8, 0, -4, 0), Qt.AlignVCenter | Qt.AlignLeft,
                           "♪  " + m.src.replace("\\", "/").split("/")[-1])
            p.restore()
            if self.sel == (kind, i):
                p.setPen(QPen(C_SEL, 2))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(r, 6, 6)
        # playhead
        x = self.x_of(self.head)
        p.setPen(QPen(C_HEAD, 2))
        p.drawLine(QPointF(x, 4), QPointF(x, self.height()))
        tri = QPainterPath()
        tri.moveTo(x - 6, 2)
        tri.lineTo(x + 6, 2)
        tri.lineTo(x, 11)
        tri.closeSubpath()
        p.fillPath(tri, C_HEAD)
        p.end()

    # ---- mouse
    def mousePressEvent(self, e):
        pos = e.position()
        if e.button() != Qt.LeftButton:
            return
        if pos.y() < RULER or pos.x() < LEFT:
            self.set_head(self.t_of(pos.x()), user=True)
            self.drag = {"what": "head"}
            return
        h = self.hit(pos)
        if h is None:
            self.sel = ("", -1)
            self.selected.emit("", -1)
            self.set_head(self.t_of(pos.x()), user=True)
            self.drag = {"what": "head"}
            self.update()
            return
        kind, i, part = h
        self.sel = (kind, i)
        self.selected.emit(kind, i)
        self.drag = {"what": kind, "i": i, "part": part, "x0": pos.x(), "moved": False, "orig": self._orig(kind, i)}
        self.update()

    def _orig(self, kind, i):
        if kind == "clip":
            c = self.p.clips[i]
            return (c.src_in, c.src_out)
        it = self.p.texts[i] if kind == "text" else self.p.music[i]
        return (it.start, it.dur)

    def mouseMoveEvent(self, e):
        pos = e.position()
        d = self.drag
        if d is None:
            h = self.hit(pos)
            self.setCursor(Qt.SizeHorCursor if h and h[2] in ("left", "right") else
                           Qt.OpenHandCursor if h else Qt.ArrowCursor)
            return
        if d["what"] == "head":
            self.set_head(self.t_of(pos.x()), user=True)
            return
        dt = (pos.x() - d["x0"]) / self.pps
        if not d["moved"]:
            if abs(pos.x() - d["x0"]) < 3:
                return
            d["moved"] = True
            self.edit_begin.emit()
        kind, i, part = d["what"], d["i"], d["part"]
        if kind == "clip":
            c = self.p.clips[i]
            a, b = d["orig"]
            limit = getattr(c, "src_len", None)
            if part == "left":
                c.src_in = min(max(0.0, a + dt * c.speed), b - 0.1)
            elif part == "right":
                nb = max(a + 0.1, b + dt * c.speed)
                if c.kind == "video" and limit:
                    nb = min(nb, limit)
                c.src_out = nb
            else:                              # reorder: drop where the pointer is
                t = self.t_of(pos.x())
                starts = self.p.clip_starts()
                j = len(self.p.clips) - 1
                for k, s in enumerate(starts):
                    if t < s + self.p.clips[k].length / 2:
                        j = k
                        break
                if j != i:
                    self.p.clips.insert(j, self.p.clips.pop(i))
                    d["i"] = j
                    self.sel = ("clip", j)
        else:
            it = self.p.texts[i] if kind == "text" else self.p.music[i]
            a, L = d["orig"]
            if part == "right":
                it.dur = max(0.3, L + dt)
            else:
                it.start = max(0.0, a + dt)
        self.update()
        self.changed.emit()

    def mouseReleaseEvent(self, e):
        self.drag = None

    def wheelEvent(self, e):
        if e.modifiers() & (Qt.ControlModifier | Qt.MetaModifier):
            t = self.t_of(e.position().x())
            k = 1.15 if e.angleDelta().y() > 0 else 1 / 1.15
            self.pps = min(600.0, max(2.0, self.pps * k))
            self.scroll = max(0.0, t - (e.position().x() - LEFT) / self.pps)
        else:
            self.scroll = max(0.0, self.scroll - e.angleDelta().y() / 120 * 40 / self.pps
                              - e.angleDelta().x() / 120 * 40 / self.pps)
        self.update()

    def set_head(self, t, user=False):
        self.head = max(0.0, t)
        x = self.x_of(self.head)
        if x > self.width() - 20:                  # follow the playhead while playing
            self.scroll = self.head - (self.width() - LEFT) * 0.2 / self.pps
        elif x < LEFT:
            self.scroll = max(0.0, self.head - 1)
        self.update()
        if user:
            self.seek.emit(self.head)

    def set_thumb(self, cid, png):
        pm = QPixmap()
        pm.loadFromData(png)
        self.thumbs[cid] = pm
        self.update()
