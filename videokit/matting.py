"""Remove the background of a video clip - offline, with the small AI model that comes with Digonto Video.

Model: Robust Video Matting (MobileNetV3, ~15 MB, GPL-3.0, github.com/PeterL1n/RobustVideoMatting). It remembers
the frames before, so the edge around a person does not flicker. Engine: ONNX Runtime (MIT).

The result is a "matte": a grey video (white = keep, black = background) for exactly the part of the source file the
clip uses. It is made once and kept in a cache; the export puts the clip over its new background with it
(image, video, a colour or the clip itself blurred), so changing the background needs no new AI run.
"""
import hashlib
import os
import subprocess
import sys

from .media import find_ffmpeg, probe

HERE = os.path.dirname(os.path.abspath(__file__))
MODEL = os.path.join(os.path.dirname(HERE), "assets", "ai", "rvm_mobilenetv3_fp32.onnx")
MODEL_SHA256 = "88d4531297118f595bf2fd60f6f566aec2e559393802d1f436c380f0cbbd2828"
MAX_SIDE = 1920                         # the AI looks at the picture up to this size (the matte is scaled after)
BG_KINDS = ("blur", "color", "image", "video")


def cache_dir():
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA", os.path.expanduser("~"))
    elif sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Caches")
    else:
        base = os.environ.get("XDG_CACHE_HOME", os.path.expanduser("~/.cache"))
    d = os.path.join(base, "digonto-video", "mattes")
    os.makedirs(d, exist_ok=True)
    return d


def available():
    """'' when background removal works here, else the reason"""
    if not os.path.isfile(MODEL):
        return "The AI model is missing - reinstall Digonto Video."
    try:
        import onnxruntime  # noqa: F401
    except ImportError:
        return "The AI engine (ONNX Runtime) is missing - reinstall Digonto Video."
    return ""


def matte_path(c):
    """where the matte of this clip's part of its source file is kept"""
    try:
        st = os.stat(c.src)
        stamp = f"{st.st_size}:{int(st.st_mtime)}"
    except OSError:
        stamp = "?"
    key = f"{os.path.abspath(c.src)}|{stamp}|{c.src_in:.3f}|{c.src_out:.3f}|v1"
    return os.path.join(cache_dir(), hashlib.sha1(key.encode()).hexdigest()[:20] + ".mkv")


def matte_for(c):
    """(file, seconds into it) of the matte that covers this clip, or None. A clip that was cut or trimmed inside
    the part the AI already did keeps its matte (and so does the paused preview's one-frame copy)."""
    m = getattr(c, "matte", None)
    if m and os.path.isfile(m.get("path", "")) and c.src_in >= m["in"] - 0.05 and c.src_out <= m["out"] + 0.05:
        return m["path"], max(0.0, c.src_in - m["in"])
    p = matte_path(c)
    return (p, 0.0) if os.path.isfile(p) else None


def remember(c):
    """a matte from the cache (made earlier for this exact part): link it to the clip"""
    if not getattr(c, "matte", None) and os.path.isfile(matte_path(c)):
        c.matte = {"path": matte_path(c), "in": c.src_in, "out": c.src_out}
        if not getattr(c, "src_fps", 0):
            c.src_fps = probe(c.src).fps or 0.0
    return bool(getattr(c, "matte", None))


def has_matte(c):
    return matte_for(c) is not None


def _providers():
    import onnxruntime as ort
    have = ort.get_available_providers()
    use = [p for p in ("CoreMLExecutionProvider", "DmlExecutionProvider", "CUDAExecutionProvider") if p in have]
    return use + ["CPUExecutionProvider"]


def make_matte(c, progress=None, cancel=None):
    """run the AI over the clip's part of its source file. progress(0..1); cancel() -> True stops. Returns the path."""
    why = available()
    if why:
        raise RuntimeError(why)
    import numpy as np
    import onnxruntime as ort
    ff = find_ffmpeg()
    info = probe(c.src)
    sw, sh = (info.width or c.size[0]), (info.height or c.size[1])
    fps = info.fps or 30.0
    k = min(1.0, MAX_SIDE / max(sw, sh))
    w, h = max(2, int(sw * k) // 2 * 2), max(2, int(sh * k) // 2 * 2)
    dur = max(0.04, c.src_out - c.src_in)
    total = max(1, int(dur * fps + 0.5))
    ratio = min(1.0, 512.0 / max(w, h))                  # the model's own advice: ~512 px for its coarse pass
    so = ort.SessionOptions()
    so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    sess = ort.InferenceSession(MODEL, so, providers=_providers())
    out = matte_path(c)
    tmp = out + ".part.mkv"
    flags = 0x08000000 if sys.platform == "win32" else 0
    dec = subprocess.Popen([ff, "-hide_banner", "-loglevel", "error", "-ss", f"{c.src_in:.3f}", "-t", f"{dur:.3f}",
                            "-i", c.src, "-an", "-vf", f"fps={fps:.4f},scale={w}:{h}", "-pix_fmt", "rgb24",
                            "-f", "rawvideo", "-"], stdout=subprocess.PIPE, creationflags=flags)
    enc = subprocess.Popen([ff, "-hide_banner", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray",
                            "-s", f"{w}x{h}", "-r", f"{fps:.4f}", "-i", "-", "-c:v", "ffv1", "-pix_fmt", "gray",
                            tmp], stdin=subprocess.PIPE, creationflags=flags)
    rec = [np.zeros([1, 1, 1, 1], np.float32)] * 4
    dr = np.array([ratio], np.float32)
    n = 0
    frame_bytes = w * h * 3
    try:
        while True:
            if cancel and cancel():
                raise InterruptedError("stopped")
            buf = dec.stdout.read(frame_bytes)
            if len(buf) < frame_bytes:
                break
            src = np.frombuffer(buf, np.uint8).reshape(h, w, 3).transpose(2, 0, 1)[None].astype(np.float32) / 255.0
            res = sess.run(None, {"src": src, "r1i": rec[0], "r2i": rec[1], "r3i": rec[2], "r4i": rec[3],
                                  "downsample_ratio": dr})
            rec = res[2:]
            pha = (np.clip(res[1][0, 0], 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)
            enc.stdin.write(pha.tobytes())
            n += 1
            if progress:
                progress(min(1.0, n / total))
    except BaseException:
        for pr in (dec, enc):
            pr.kill()
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
    dec.stdout.close()
    dec.wait()
    enc.stdin.close()
    if enc.wait() != 0 or n == 0:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise RuntimeError("Could not read the video for background removal.")
    os.replace(tmp, out)
    c.src_fps = fps
    c.matte = {"path": out, "in": c.src_in, "out": c.src_out}
    return out


def drop_matte(c):
    try:
        os.remove(matte_path(c))
    except OSError:
        pass
