"""The edit: the main video track (clips in a row, with transitions), overlay tracks (picture in picture, logo),
titles, two sound tracks (music, voice) and markers. Plain data, saved as JSON (.dvid)."""
import copy
import json
import os
import re
import uuid

IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff")
VIDEO_EXT = (".mp4", ".m4v", ".mov", ".mkv", ".webm", ".avi", ".wmv", ".mpg", ".mpeg", ".ts", ".m2ts", ".3gp", ".flv",
             ".ogv")
AUDIO_EXT = (".mp3", ".wav", ".flac", ".ogg", ".oga", ".opus", ".m4a", ".aac", ".aiff", ".aif", ".wma")
FORMAT = "digonto-video/1"

# transition name -> ffmpeg xfade name
TRANSITIONS = {"None": "", "Cross dissolve": "fade", "Dip to black": "fadeblack", "Dip to white": "fadewhite",
               "Wipe": "wipeleft", "Slide": "slideleft", "Circle": "circleopen", "Push": "smoothleft"}
MOTIONS = ["None", "Zoom in", "Zoom out", "Pan left", "Pan right"]
EFFECTS = {"brightness": 0.0,      # -0.5 .. 0.5
           "contrast": 1.0,        # 0.5 .. 2
           "saturation": 1.0,      # 0 .. 3
           "temperature": 6500,    # 2000 (warm) .. 12000 (cool)
           "vignette": 0.0,        # 0 .. 1
           "bw": False,
           "blur": 0.0,            # 0 .. 30
           "sharpen": 0.0,         # 0 .. 2
           "reverse": False,
           "motion": "None",
           "focus": 0.5,           # Fill: which part of a wide picture stays (0 left .. 1 right) - auto reframe
           "denoise": False}       # clean the voice: less hiss and hum


def new_id():
    return uuid.uuid4().hex[:10]


def has_effects(c):
    e = c.effects
    return any(e.get(k, v) != v for k, v in EFFECTS.items() if k != "focus") or \
        (c.fit == "fill" and abs(e.get("focus", 0.5) - 0.5) > 1e-3)


class Clip:
    """one piece of a video or picture on the main video track"""

    def __init__(self, src, src_in=0.0, src_out=5.0, kind="video", has_audio=True, size=(1920, 1080)):
        self.id = new_id()
        self.src = src
        self.kind = kind                 # "video" | "image"
        self.src_in = float(src_in)      # seconds in the source
        self.src_out = float(src_out)
        self.speed = 1.0
        self.volume = 1.0
        self.muted = False
        self.fade_in = 0.0               # seconds (picture and sound)
        self.fade_out = 0.0
        self.fit = "fit"                 # "fit" (black bars) | "fill" (crop to fill)
        self.has_audio = bool(has_audio) and kind == "video"
        self.size = tuple(size)
        self.src_len = None              # full length of the source file (limit for trimming)
        self.effects = dict(EFFECTS)
        self.transition = "None"         # into the next clip
        self.trans_dur = 0.8
        self.bg = None                   # background removed (AI): {"kind": blur|color|image|video, "value": ...}
        self.src_fps = 0.0               # frames per second of the source (set when the matte is made)
        self.matte = None                # {"path", "in", "out"}: the AI matte and the part of the file it covers

    @property
    def length(self):
        """seconds this clip lasts on the timeline"""
        return max(0.04, (self.src_out - self.src_in) / max(self.speed, 0.01))

    def to_dict(self):
        d = copy.deepcopy(self.__dict__)
        d["size"] = list(self.size)
        return d

    def _fill(self, d):
        for k, v in d.items():
            if k not in ("size", "effects"):
                setattr(self, k, v)
        self.effects = dict(EFFECTS)
        self.effects.update(d.get("effects", {}))
        return self

    @classmethod
    def from_dict(cls, d):
        return cls(d["src"], d.get("src_in", 0), d.get("src_out", 5), d.get("kind", "video"), d.get("has_audio", True),
                   d.get("size", (1920, 1080)))._fill(d)


class Overlay(Clip):
    """a video or picture on an overlay track: picture in picture, a logo, a green-screen video"""

    def __init__(self, src, src_in=0.0, src_out=5.0, kind="video", has_audio=True, size=(1920, 1080)):
        super().__init__(src, src_in, src_out, kind, has_audio, size)
        self.start = 0.0
        self.track = 0                   # 0 = V2, 1 = V3 (higher is on top)
        self.x, self.y = 0.75, 0.27      # centre, 0..1 of the frame
        self.scale = 0.35                # width, part of the frame width
        self.rotation = 0.0
        self.opacity = 1.0
        self.key_green = False           # remove a green background
        self.muted = True                # overlays are silent unless switched on


class TextItem:
    """a title or caption over the picture, from start for dur seconds"""

    def __init__(self, text="Your title", start=0.0, dur=3.0):
        self.id = new_id()
        self.text = text
        self.start = float(start)
        self.dur = float(dur)
        self.x = 0.5                     # 0..1 of the width (centre; left edge when align is "left")
        self.y = 0.85                    # centre, 0..1 of the height
        self.size = 0.07                 # letter height, part of the picture height
        self.color = "#FFFFFF"
        self.box = True                  # dark box behind the text (easy to read on any picture)
        self.bold = True
        self.fade = 0.3
        self.font = ""                   # font family ("" = the system's)
        self.anim = "Fade"               # "None" | "Fade" | "Slide up"
        self.align = "center"            # "center" | "left" (lower third)

    def to_dict(self):
        return dict(self.__dict__)

    @classmethod
    def from_dict(cls, d):
        t = cls()
        t.__dict__.update(d)
        return t


TITLE_TEMPLATES = {
    "Simple title": dict(x=0.5, y=0.85, size=0.07, box=True, bold=True, align="center", anim="Fade"),
    "Big title": dict(x=0.5, y=0.5, size=0.13, box=False, bold=True, align="center", anim="Slide up"),
    "Lower third": dict(x=0.06, y=0.8, size=0.055, box=True, bold=True, align="left", anim="Slide up"),
    "Subtitle": dict(x=0.5, y=0.88, size=0.05, box=True, bold=False, align="center", anim="None", fade=0.0),
    "Top banner": dict(x=0.5, y=0.1, size=0.06, box=True, bold=True, align="center", anim="Fade"),
}


class MusicItem:
    """background music or a voice-over, placed at start on a sound track"""

    def __init__(self, src, start=0.0, src_in=0.0, dur=30.0):
        self.id = new_id()
        self.src = src
        self.start = float(start)
        self.src_in = float(src_in)
        self.dur = float(dur)
        self.volume = 0.6
        self.fade_in = 1.0
        self.fade_out = 2.0
        self.duck = True                 # quieter while the clips have their own sound
        self.track = 0                   # 0 = A1 (music), 1 = A2 (voice)
        self.denoise = False
        self.src_len = None

    def to_dict(self):
        return dict(self.__dict__)

    @classmethod
    def from_dict(cls, d):
        m = cls(d["src"])
        m.__dict__.update(d)
        return m


class Project:
    def __init__(self):
        self.clips = []
        self.overlays = []
        self.texts = []
        self.music = []
        self.markers = []
        self.width, self.height, self.fps = 1920, 1080, 30
        self.preset = "YouTube (1080p)"
        self.loudness = True             # level the sound to -14 LUFS (YouTube, TikTok, Instagram)
        self.path = ""
        self._undo, self._redo = [], []

    # ---- time
    def trans_len(self, i):
        """how long clip i blends into clip i+1"""
        if i < 0 or i >= len(self.clips) - 1:
            return 0.0
        c, n = self.clips[i], self.clips[i + 1]
        if not TRANSITIONS.get(c.transition):
            return 0.0
        return max(0.0, min(c.trans_dur, c.length / 2, n.length / 2))

    def clip_starts(self):
        t, out = 0.0, []
        for i, c in enumerate(self.clips):
            out.append(t)
            t += c.length - self.trans_len(i)
        return out

    @property
    def duration(self):
        if not self.clips:
            return 0.0
        return self.clip_starts()[-1] + self.clips[-1].length

    def clip_at(self, t):
        """(index, clip, seconds into that clip) at timeline time t (the later clip wins in a transition)"""
        found = (-1, None, 0.0)
        for i, (s, c) in enumerate(zip(self.clip_starts(), self.clips)):
            if s <= t < s + c.length:
                found = (i, c, t - s)
        if found[1] is None and self.clips and abs(t - self.duration) < 1e-6:
            return len(self.clips) - 1, self.clips[-1], self.clips[-1].length
        return found

    # ---- edits (each one can be undone)
    def snapshot(self):
        self._undo.append(self.to_json())
        self._undo = self._undo[-100:]
        self._redo.clear()

    def undo(self):
        if not self._undo:
            return False
        self._redo.append(self.to_json())
        self._load(json.loads(self._undo.pop()))
        return True

    def redo(self):
        if not self._redo:
            return False
        self._undo.append(self.to_json())
        self._load(json.loads(self._redo.pop()))
        return True

    def split(self, t, snap=True):
        """cut the clip under the playhead in two at timeline time t"""
        i, c, into = self.clip_at(t)
        if c is None or into <= 0.05 or into >= c.length - 0.05:
            return False
        if snap:
            self.snapshot()
        b = Clip.from_dict(c.to_dict())
        b.id = new_id()
        if c.effects.get("reverse"):            # played backwards: the first part is the end of the source
            cut = c.src_out - into * c.speed
            c.src_in, b.src_out = cut, cut
        else:
            cut = c.src_in + into * c.speed
            c.src_out, b.src_in = cut, cut
        c.fade_out, b.fade_in = 0.0, 0.0
        b.transition, b.trans_dur = c.transition, c.trans_dur
        c.transition = "None"
        self.clips.insert(i + 1, b)
        return True

    def insert_clip(self, t, clip):
        """put clip in at time t (cuts the clip there in two when t is in its middle). Returns its index."""
        i, c, into = self.clip_at(t)
        if c is None:
            self.clips.append(clip)
            return len(self.clips) - 1
        if 0.05 < into < c.length - 0.05:
            self.split(t, snap=False)
            i += 1
        elif into >= c.length - 0.05:
            i += 1
        self.clips.insert(i, clip)
        return i

    def delete_clip(self, i):
        if 0 <= i < len(self.clips):
            self.snapshot()
            del self.clips[i]
            return True
        return False

    def move_clip(self, i, j):
        if 0 <= i < len(self.clips) and 0 <= j < len(self.clips) and i != j:
            self.snapshot()
            self.clips.insert(j, self.clips.pop(i))
            return True
        return False

    def add_marker(self, t):
        t = round(t, 3)
        if t not in self.markers:
            self.snapshot()
            self.markers.append(t)
            self.markers.sort()
            return True
        return False

    def snap_points(self):
        pts = [0.0, self.duration] + self.clip_starts() + list(self.markers)
        pts += [x.start for x in self.texts + self.music + self.overlays]
        pts += [x.start + x.dur for x in self.texts + self.music]
        pts += [o.start + o.length for o in self.overlays]
        return pts

    # ---- captions
    def import_srt(self, text, template="Subtitle"):
        """subtitles from a .srt file become titles (one per caption). Returns how many."""
        n = 0
        for block in re.split(r"\n\s*\n", text.replace("\r", "").strip()):
            lines = block.strip().split("\n")
            for k, line in enumerate(lines):
                m = re.match(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)", line.strip())
                if m:
                    g = [int(x) for x in m.groups()]
                    a = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
                    b = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
                    body = re.sub(r"<[^>]+>", "", "\n".join(x for x in lines[k + 1:] if x.strip()))
                    if body and b > a:
                        self.add_caption(a, b, body, template)
                        n += 1
                    break
        return n

    def add_caption(self, a, b, text, template="Subtitle"):
        t = TextItem(text, a, b - a)
        t.__dict__.update(TITLE_TEMPLATES[template])
        t.text = text
        self.texts.append(t)
        return t

    def export_srt(self):
        def ts(x):
            ms = int(round(x * 1000))
            h, ms = divmod(ms, 3600000)
            m, ms = divmod(ms, 60000)
            s, ms = divmod(ms, 1000)
            return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"
        out = []
        for k, t in enumerate(sorted(self.texts, key=lambda x: x.start), 1):
            out.append(f"{k}\n{ts(t.start)} --> {ts(t.start + t.dur)}\n{t.text}\n")
        return "\n".join(out)

    # ---- file
    def to_json(self):
        return json.dumps({"format": FORMAT, "width": self.width, "height": self.height, "fps": self.fps,
                           "preset": self.preset, "loudness": self.loudness, "markers": self.markers,
                           "clips": [c.to_dict() for c in self.clips],
                           "overlays": [o.to_dict() for o in self.overlays],
                           "texts": [t.to_dict() for t in self.texts],
                           "music": [m.to_dict() for m in self.music]}, indent=1)

    def _load(self, d):
        self.width, self.height = int(d.get("width", 1920)), int(d.get("height", 1080))
        self.fps = int(d.get("fps", 30))
        self.preset = d.get("preset", self.preset)
        self.loudness = bool(d.get("loudness", True))
        self.markers = list(d.get("markers", []))
        self.clips = [Clip.from_dict(x) for x in d.get("clips", [])]
        self.overlays = [Overlay.from_dict(x) for x in d.get("overlays", [])]
        self.texts = [TextItem.from_dict(x) for x in d.get("texts", [])]
        self.music = [MusicItem.from_dict(x) for x in d.get("music", [])]

    def save(self, path):
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(self.to_json())
        os.replace(tmp, path)
        self.path = path

    @classmethod
    def load(cls, path):
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        if d.get("format") != FORMAT:
            raise ValueError("This is not a Digonto Video project.")
        p = cls()
        p._load(d)
        p.path = path
        return p

    def missing_files(self):
        return sorted({x.src for x in self.clips + self.overlays + self.music if not os.path.exists(x.src)})
