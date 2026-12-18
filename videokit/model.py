"""The edit: clips on the video track, text on top, music below. Plain data, saved as JSON (.dvid)."""
import copy
import json
import os
import uuid

IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff")
VIDEO_EXT = (".mp4", ".m4v", ".mov", ".mkv", ".webm", ".avi", ".wmv", ".mpg", ".mpeg", ".ts", ".m2ts", ".3gp", ".flv",
             ".ogv")
AUDIO_EXT = (".mp3", ".wav", ".flac", ".ogg", ".oga", ".opus", ".m4a", ".aac", ".aiff", ".aif", ".wma")
FORMAT = "digonto-video/1"


def new_id():
    return uuid.uuid4().hex[:10]


class Clip:
    """one piece of a video or picture on the video track"""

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

    @property
    def length(self):
        """seconds this clip lasts on the timeline"""
        return max(0.04, (self.src_out - self.src_in) / max(self.speed, 0.01))

    def to_dict(self):
        d = dict(self.__dict__)
        d["size"] = list(self.size)
        return d

    @classmethod
    def from_dict(cls, d):
        c = cls(d["src"], d.get("src_in", 0), d.get("src_out", 5), d.get("kind", "video"), d.get("has_audio", True),
                d.get("size", (1920, 1080)))
        for k, v in d.items():
            if k != "size":
                setattr(c, k, v)
        return c


class TextItem:
    """a title or caption over the picture, from start for dur seconds"""

    def __init__(self, text="Your title", start=0.0, dur=3.0):
        self.id = new_id()
        self.text = text
        self.start = float(start)
        self.dur = float(dur)
        self.x = 0.5                     # centre, 0..1 of the width
        self.y = 0.85                    # centre, 0..1 of the height
        self.size = 0.07                 # letter height, part of the picture height
        self.color = "#FFFFFF"
        self.box = True                  # dark box behind the text (easy to read on any picture)
        self.bold = True
        self.fade = 0.3

    def to_dict(self):
        return dict(self.__dict__)

    @classmethod
    def from_dict(cls, d):
        t = cls()
        t.__dict__.update(d)
        return t


class MusicItem:
    """background music or a voice-over, placed at start on the timeline"""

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
        self.texts = []
        self.music = []
        self.width, self.height, self.fps = 1920, 1080, 30
        self.preset = "YouTube (1080p)"
        self.path = ""
        self._undo, self._redo = [], []

    # ---- time
    @property
    def duration(self):
        return sum(c.length for c in self.clips)

    def clip_starts(self):
        t, out = 0.0, []
        for c in self.clips:
            out.append(t)
            t += c.length
        return out

    def clip_at(self, t):
        """(index, clip, seconds into that clip) at timeline time t"""
        for i, (s, c) in enumerate(zip(self.clip_starts(), self.clips)):
            if s <= t < s + c.length:
                return i, c, t - s
        if self.clips and abs(t - self.duration) < 1e-6:
            return len(self.clips) - 1, self.clips[-1], self.clips[-1].length
        return -1, None, 0.0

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

    def split(self, t):
        """cut the clip under the playhead in two at timeline time t"""
        i, c, into = self.clip_at(t)
        if c is None or into <= 0.05 or into >= c.length - 0.05:
            return False
        self.snapshot()
        cut = c.src_in + into * c.speed
        b = Clip.from_dict(copy.deepcopy(c.to_dict()))
        b.id = new_id()
        c.src_out, b.src_in = cut, cut
        c.fade_out, b.fade_in = 0.0, 0.0
        self.clips.insert(i + 1, b)
        return True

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

    # ---- file
    def to_json(self):
        return json.dumps({"format": FORMAT, "width": self.width, "height": self.height, "fps": self.fps,
                           "preset": self.preset, "clips": [c.to_dict() for c in self.clips],
                           "texts": [t.to_dict() for t in self.texts],
                           "music": [m.to_dict() for m in self.music]}, indent=1)

    def _load(self, d):
        self.width, self.height = int(d.get("width", 1920)), int(d.get("height", 1080))
        self.fps = int(d.get("fps", 30))
        self.preset = d.get("preset", self.preset)
        self.clips = [Clip.from_dict(x) for x in d.get("clips", [])]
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
        return sorted({x.src for x in self.clips + self.music if not os.path.exists(x.src)})
