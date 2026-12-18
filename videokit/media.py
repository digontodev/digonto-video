"""Reading media files with the private ffmpeg: length, picture size, sound or not, thumbnails, waveforms."""
import os
import re
import shutil
import subprocess
import sys

NOWIN = {"creationflags": 0x08000000} if os.name == "nt" else {}


def find_ffmpeg():
    """the private ffmpeg that comes with the program (imageio-ffmpeg), else one installed on the computer"""
    try:
        import imageio_ffmpeg
        p = imageio_ffmpeg.get_ffmpeg_exe()
        if p and os.path.exists(p):
            return p
    except Exception:  # noqa: BLE001
        pass
    for name in ("ffmpeg", "ffmpeg.exe"):
        p = shutil.which(name)
        if p:
            return p
    for p in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg", "/usr/bin/ffmpeg"):
        if os.path.exists(p):
            return p
    return None


class Info:
    def __init__(self):
        self.duration = 0.0
        self.width = self.height = 0
        self.fps = 0.0
        self.has_video = False
        self.has_audio = False
        self.rotate = 0


def probe(path):
    """what is in a media file (ffmpeg -i prints it; no ffprobe needed)"""
    ff = find_ffmpeg()
    info = Info()
    if not ff:
        raise RuntimeError("ffmpeg is missing - reinstall Digonto Video.")
    r = subprocess.run([ff, "-hide_banner", "-i", path], capture_output=True, text=True, errors="replace", **NOWIN)
    err = r.stderr
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", err)
    if m:
        info.duration = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    for line in err.splitlines():
        if "Stream #" not in line:
            continue
        if "Video:" in line and "attached pic" not in line:
            info.has_video = True
            s = re.search(r",\s*(\d{2,5})x(\d{2,5})", line)
            if s and not info.width:
                info.width, info.height = int(s.group(1)), int(s.group(2))
            f = re.search(r"([\d.]+)\s*fps", line)
            if f and not info.fps:
                info.fps = float(f.group(1))
        elif "Audio:" in line:
            info.has_audio = True
    rot = re.search(r"rotation of (-?[\d.]+) degrees|rotate\s*:\s*(-?\d+)", err)
    if rot:
        info.rotate = int(float(rot.group(1) or rot.group(2))) % 360
        if info.rotate in (90, 270):
            info.width, info.height = info.height, info.width
    if not info.has_video and not info.has_audio:
        raise ValueError(f"Not a video, picture or sound file: {os.path.basename(path)}")
    return info


def thumbnail(path, t=0.0, height=90):
    """PNG bytes of one frame (or None)"""
    ff = find_ffmpeg()
    if not ff:
        return None
    cmd = [ff, "-hide_banner", "-loglevel", "error", "-ss", f"{max(t, 0):.3f}", "-i", path, "-frames:v", "1",
           "-vf", f"scale=-2:{height}", "-f", "image2pipe", "-vcodec", "png", "-"]
    r = subprocess.run(cmd, capture_output=True, **NOWIN)
    return r.stdout or None


def peaks(path, points=400, start=0.0, dur=None):
    """loudness outline of the sound (0..1 values) for drawing a waveform"""
    ff = find_ffmpeg()
    if not ff:
        return []
    cmd = [ff, "-hide_banner", "-loglevel", "error", "-ss", f"{start:.3f}"]
    if dur:
        cmd += ["-t", f"{dur:.3f}"]
    cmd += ["-i", path, "-vn", "-ac", "1", "-ar", "2000", "-f", "s16le", "-"]
    r = subprocess.run(cmd, capture_output=True, **NOWIN)
    raw = r.stdout
    n = len(raw) // 2
    if n == 0:
        return []
    import array
    a = array.array("h")
    a.frombytes(raw[: n * 2])
    if sys.byteorder == "big":
        a.byteswap()
    step = max(1, n // points)
    return [min(1.0, max(abs(v) for v in a[i:i + step]) / 32768.0) for i in range(0, n, step)]
