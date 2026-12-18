"""The timeline (like Premiere): V3 / V2 overlay tracks, V1 main track, titles, A1 music and A2 voice, with a
playhead, markers and snapping.

Mouse: click = select / move the playhead; drag a V1 clip = change the order; drag a clip's left or right edge =
trim; drag an overlay, title or sound block = move it in time (and up/down to another track of its kind), its right
edge = longer or shorter. Edges snap to the playhead, cuts and markers. Ctrl + wheel = zoom, wheel = scroll."""
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from . import model

RULER, GAP, LEFT, EDGE, SNAP_PX = 26, 4, 74, 7, 8
LANES = [("ov", 1, "V3", 34), ("ov", 0, "V2", 34), ("clip", 0, "V1", 60), ("text", 0, "Titles", 28),
         ("music", 0, "A1", 36), ("music", 1, "A2", 36)]

C_BG = QColor("#120C2A")
C_TRACK = QColor("#1B1340")
C_LINE = QColor("#3B2F6B")
C_TEXT = QColor("#F3EAF7")
C_SOFT = QColor("#9F8BB5")
COLORS = {"clip": (QColor("#4A2C8A"), QColor("#7B2A74")), "ov": (QColor("#6B3A1E"), QColor("#C77A2E")),
          "text": (QColor("#B0397A"), QColor("#D8456A")), "music": (QColor("#1D5FA8"), QColor("#2BB8C9"))}
C_SEL = QColor("#FFB05A")
C_HEAD = QColor("#FF6F8E")
C_MARK = QColor("#FFD36B")


def tc(t):
    t = max(0.0, t)
    m, s = divmod(t, 60)
    return f"{int(m)}:{s:04.1f}"


class Timeline(QWidget):
    changed = Signal()                 # the edit changed (save / preview must follow)
    seek = Signal(float)               # the playhead moved by the user
    selected = Signal(str, int)        # ("clip"|"ov"|"text"|"music"|"", index)
    edit_begin = Signal()              # an edit by mouse starts (for undo)

    def __init__(self, project):
        super().__init__()
        self.p = project
        self.pps = 60.0                # pixels per second
        self.head = 0.0
        self.sel = ("", -1)
        self.thumbs = {}               # clip id -> QPixmap
        self.waves = {}                # sound id -> list of peaks
        self.drag = None
        self.scroll = 0.0              # seconds hidden at the left
        self.snapping = True
        self.setMinimumHeight(RULER + sum(x[3] for x in LANES) + GAP * (len(LANES) + 1))
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)

    # ---- geometry
    def lane_rect(self, kind, track):
        y = RULER + GAP
        for k, tr, _name, h in LANES:
            if k == kind and tr == track:
                return y, h
            y += h + GAP
        return y, 30

    def lane_at(self, ypos, kind):
        y = RULER + GAP
        for k, tr, _name, h in LANES:
            if k == kind and y - GAP <= ypos < y + h + GAP:
                return tr
            y += h + GAP
        return None

    def x_of(self, t):
        return LEFT + (t - self.scroll) * self.pps

    def t_of(self, x):
        return max(0.0, (x - LEFT) / self.pps + self.scroll)

    def items(self, kind):
        return {"clip": self.p.clips, "ov": self.p.overlays, "text": self.p.texts, "music": self.p.music}[kind]

    def blocks(self):
        """(kind, index, track, start, length)"""
        out = []
        for i, (s, c) in enumerate(zip(self.p.clip_starts(), self.p.clips)):
            out.append(("clip", i, 0, s, c.length))
        for i, o in enumerate(self.p.overlays):
            out.append(("ov", i, o.track, o.start, o.length))
        for i, t in enumerate(self.p.texts):
            out.append(("text", i, 0, t.start, t.dur))
        for i, m in enumerate(self.p.music):
            out.append(("music", i, m.track, m.start, m.dur))
        return out

    def rect_of(self, kind, track, s, L):
        y, h = self.lane_rect(kind, track)
        return QRectF(self.x_of(s), y, max(4.0, L * self.pps), h)

    def hit(self, pos):
        for kind, i, tr, s, L in reversed(self.blocks()):
            r = self.rect_of(kind, tr, s, L)
            if r.contains(pos):
                if pos.x() >= r.right() - EDGE:
                    return kind, i, "right"
                if pos.x() <= r.left() + EDGE and kind in ("clip", "ov"):
                    return kind, i, "left"
                return kind, i, "body"
        return None

    def end_time(self):
        return max([self.p.duration] + [t.start + t.dur for t in self.p.texts] + [m.start + m.dur for m in self.p.music]
                   + [o.start + o.length for o in self.p.overlays] + [5.0])

    def fit_all(self):
        self.scroll = 0.0
        self.pps = max(4.0, (max(self.width(), 400) - LEFT - 30) / self.end_time())
        self.update()

    def snap(self, t, exclude=None):
        """move t onto the playhead, a cut or a marker when it is within a few pixels"""
        if not self.snapping:
            return t
        best, bd = t, SNAP_PX / self.pps
        for x in self.p.snap_points() + [self.head]:
            if exclude is not None and abs(x - exclude) < 1e-6:
                continue
            if abs(x - t) < bd:
                best, bd = x, abs(x - t)
        return best

    # ---- drawing
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), C_BG)
        f = QFont(self.font())
        f.setPixelSize(11)
        p.setFont(f)
        for kind, tr, name, h in LANES:
            y, h = self.lane_rect(kind, tr)
            p.fillRect(QRectF(LEFT, y, self.width() - LEFT, h), C_TRACK)
            p.setPen(C_SOFT)
            p.drawText(QRectF(8, y, LEFT - 12, h), Qt.AlignVCenter | Qt.AlignLeft, name)
        # ruler
        p.setPen(C_LINE)
        p.drawLine(LEFT, RULER - 1, self.width(), RULER - 1)
        step = next(s for s in (0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1200) if s * self.pps >= 60)
        t = int(self.scroll / step) * step
        while self.x_of(t) < self.width():
            x = self.x_of(t)
            if x >= LEFT:
                p.setPen(C_LINE)
                p.drawLine(QPointF(x, RULER - 8), QPointF(x, RULER - 1))
                p.setPen(C_SOFT)
                p.drawText(QPointF(x + 3, RULER - 10), tc(t))
            t += step
        p.setClipRect(QRectF(LEFT, 0, self.width() - LEFT, self.height()))
        starts = self.p.clip_starts()
        for kind, i, tr, s, L in self.blocks():
            r = self.rect_of(kind, tr, s, L).adjusted(1, 1, -1, -1)
            col = COLORS[kind]
            g = QLinearGradient(r.topLeft(), r.bottomLeft())
            g.setColorAt(0, col[1])
            g.setColorAt(1, col[0])
            path = QPainterPath()
            path.addRoundedRect(r, 6, 6)
            p.fillPath(path, g)
            p.save()
            p.setClipPath(path, Qt.IntersectClip)
            if kind in ("clip", "ov"):
                c = self.items(kind)[i]
                pm = self.thumbs.get(c.id)
                if pm is not None and not pm.isNull():
                    sp = pm.scaledToHeight(int(r.height()), Qt.SmoothTransformation)
                    x = r.left()
                    while x < r.right():                  # film strip: the frame repeated along the clip
                        p.drawPixmap(QPointF(x, r.top()), sp)
                        x += max(20, sp.width())
                label = c.src.replace("\\", "/").split("/")[-1]
                tags = []
                if c.speed != 1:
                    tags.append(f"{c.speed:g}×")
                if c.effects.get("reverse"):
                    tags.append("◀")
                if model.has_effects(c):
                    tags.append("fx")
                if tags:
                    label += "  " + " ".join(tags)
                p.fillRect(QRectF(r.left(), r.bottom() - 15, r.width(), 15), QColor(0, 0, 0, 130))
                p.setPen(C_TEXT)
                p.drawText(r.adjusted(6, 0, -4, -1), Qt.AlignBottom | Qt.AlignLeft, label)
            elif kind == "text":
                p.setPen(C_TEXT)
                p.drawText(r.adjusted(8, 0, -4, 0), Qt.AlignVCenter | Qt.AlignLeft,
                           "T  " + (self.p.texts[i].text or "").replace("\n", " "))
            else:
                m = self.p.music[i]
                w = self.waves.get(m.id)
                if w:
                    p.setPen(QPen(QColor(255, 255, 255, 110), 1))
                    mid = r.center().y()
                    n = len(w)
                    for k in range(int(r.width())):
                        v = w[min(n - 1, int(k / max(r.width(), 1) * n))] * r.height() * 0.42
                        p.drawLine(QPointF(r.left() + k, mid - v), QPointF(r.left() + k, mid + v))
                p.setPen(C_TEXT)
                p.drawText(r.adjusted(8, 0, -4, 0), Qt.AlignVCenter | Qt.AlignLeft,
                           ("♪  " if m.track == 0 else "Voice  ") + m.src.replace("\\", "/").split("/")[-1])
            p.restore()
            if self.sel == (kind, i):
                p.setPen(QPen(C_SEL, 2))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(r, 6, 6)
        # transitions: a bow-tie over the overlap of two V1 clips
        for i in range(len(self.p.clips) - 1):
            td = self.p.trans_len(i)
            if td > 0:
                y, h = self.lane_rect("clip", 0)
                x0, x1 = self.x_of(starts[i + 1]), self.x_of(starts[i + 1] + td)
                tri = QPainterPath()
                tri.moveTo(x0, y + 2)
                tri.lineTo(x1, y + h - 2)
                tri.lineTo(x1, y + 2)
                tri.lineTo(x0, y + h - 2)
                tri.closeSubpath()
                p.fillPath(tri, QColor(255, 255, 255, 70))
                p.setPen(QPen(QColor(255, 255, 255, 160), 1))
                p.drawRect(QRectF(x0, y + 2, max(2.0, x1 - x0), h - 4))
        # markers
        for mk in self.p.markers:
            x = self.x_of(mk)
            p.setPen(QPen(C_MARK, 1, Qt.DashLine))
            p.drawLine(QPointF(x, RULER), QPointF(x, self.height()))
            d = QPainterPath()
            d.moveTo(x, RULER - 12)
            d.lineTo(x + 5, RULER - 6)
            d.lineTo(x, RULER)
            d.lineTo(x - 5, RULER - 6)
            d.closeSubpath()
            p.fillPath(d, C_MARK)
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
        self.setFocus()
        if pos.y() < RULER or pos.x() < LEFT:
            self.set_head(self.snap(self.t_of(pos.x())), user=True)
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
        it = self.items(kind)[i]
        if kind in ("clip", "ov"):
            return (it.src_in, it.src_out, getattr(it, "start", 0.0))
        return (it.start, it.dur, 0.0)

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
        it = self.items(kind)[i]
        if kind in ("clip", "ov"):
            a, b, st = d["orig"]
            limit = it.src_len if it.kind == "video" else None
            if part == "left":
                na = min(max(0.0, a + dt * it.speed), b - 0.1)
                if kind == "ov":                               # the block's left edge moves with the trim
                    it.start = self.snap(max(0.0, st + (na - a) / it.speed))
                    na = a + (it.start - st) * it.speed
                it.src_in = min(max(0.0, na), b - 0.1)
            elif part == "right":
                nb = max(a + 0.1, b + dt * it.speed)
                if limit:
                    nb = min(nb, limit)
                if kind == "ov":
                    end = self.snap(it.start + (nb - a) / it.speed)
                    nb = a + (end - it.start) * it.speed
                it.src_out = max(a + 0.1, nb)
            elif kind == "clip":                               # V1: reorder, drop where the pointer is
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
            else:                                              # overlay: move in time and between V2 / V3
                ns = max(0.0, st + dt)
                s2 = self.snap(ns, exclude=st)
                e2 = self.snap(ns + it.length, exclude=st + it.length)
                it.start = s2 if abs(s2 - ns) <= abs(e2 - ns - it.length) else max(0.0, e2 - it.length)
                tr = self.lane_at(pos.y(), "ov")
                if tr is not None:
                    it.track = tr
        else:
            a, L, _ = d["orig"]
            if part == "right":
                it.dur = max(0.3, self.snap(a + L + dt) - it.start)
            else:
                ns = max(0.0, a + dt)
                s2 = self.snap(ns, exclude=a)
                e2 = self.snap(ns + it.dur, exclude=a + L)
                it.start = s2 if abs(s2 - ns) <= abs(e2 - ns - it.dur) else max(0.0, e2 - it.dur)
                if kind == "music":
                    tr = self.lane_at(pos.y(), "music")
                    if tr is not None:
                        it.track = tr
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
