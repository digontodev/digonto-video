"""Live studio engine: send the composed picture + sound to ffmpeg, which records it to a file and/or streams it
to YouTube, Twitch, Facebook, Kick, TikTok, Instagram, X, LinkedIn or any RTMP(S) server - all at the same time
(one encode, ffmpeg's "tee" muxer). No Qt widgets in here, so it can be tested without a screen.

Picture: raw frames (bgr0) on ffmpeg's stdin, written at a steady rate by our own clock (a frame is repeated when the
screen did not change, so the video never runs slower than the sound). Sound: each microphone / sound device sends
raw PCM to ffmpeg over a local TCP socket (works the same on Linux, macOS and Windows); several are mixed.
"""
import json
import os
import queue
import re
import socket
import subprocess
import sys
import threading
import time

from .media import find_ffmpeg

NOWIN = {"creationflags": 0x08000000} if sys.platform == "win32" else {}

# server addresses: YouTube, Twitch, Facebook from OBS Studio's service list (obsproject/obs-studio,
# plugins/rtmp-services/data/services.json). The others give a new server address in their own dashboard.
PLATFORMS = [
    {"id": "youtube", "name": "YouTube", "url": "rtmps://a.rtmps.youtube.com:443/live2",
     "page": "https://studio.youtube.com", "help": "YouTube Studio > Create > Go live > Stream: copy the stream key."},
    {"id": "twitch", "name": "Twitch", "url": "rtmp://euc10.contribute.live-video.net/app/",
     "page": "https://dashboard.twitch.tv/settings/stream",
     "help": "Creator dashboard > Settings > Stream: copy the primary stream key. (Server: Europe, Frankfurt.)"},
    {"id": "facebook", "name": "Facebook", "url": "rtmps://rtmp-api.facebook.com:443/rtmp/",
     "page": "https://www.facebook.com/live/producer",
     "help": "Live Producer > Go live > Streaming software: copy the stream key."},
    {"id": "instagram", "name": "Instagram", "url": "", "page": "https://www.instagram.com/",
     "help": "Instagram on a computer (professional account): Create > Live video: copy the stream URL and key. "
             "They change each time you go live."},
    {"id": "tiktok", "name": "TikTok", "url": "", "page": "https://livecenter.tiktok.com/producer",
     "help": "TikTok LIVE Center > Producer: set a title, click Go LIVE, copy the server URL and stream key. They "
             "change each time, and only accounts with streaming-software access get them."},
    {"id": "kick", "name": "Kick", "url": "", "page": "https://kick.com/",
     "help": "Creator dashboard > Channel > Stream URL and Key: copy both."},
    {"id": "x", "name": "X (Twitter)", "url": "", "page": "https://studio.x.com/producer",
     "help": "Media Studio > Producer > Sources: create a source and copy its RTMP URL and key."},
    {"id": "linkedin", "name": "LinkedIn", "url": "", "page": "https://www.linkedin.com/",
     "help": "Create a Live event with 'Streaming tool', then copy the stream URL and key."},
    {"id": "custom", "name": "Other (RTMP)", "url": "", "page": "",
     "help": "Any RTMP or RTMPS server: paste its address and key (for example your own server)."},
]
PLATFORM = {p["id"]: p for p in PLATFORMS}

SIZES = {"1080p (1920×1080)": (1920, 1080), "720p (1280×720)": (1280, 720),
         "Upright 1080×1920 (TikTok, Reels, Shorts)": (1080, 1920), "Upright 720×1280": (720, 1280)}
BITRATE = {(1920, 1080): 6000, (1280, 720): 3500, (1080, 1920): 6000, (720, 1280): 3500}


# ---------------------------------------------------------------- connections (server + key per platform)
def config_dir():
    if sys.platform == "win32":
        base = os.environ.get("APPDATA", os.path.expanduser("~"))
    elif sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Application Support")
    else:
        base = os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config"))
    d = os.path.join(base, "digonto", "video")
    os.makedirs(d, exist_ok=True)
    return d


def connections_file():
    return os.path.join(config_dir(), "live-connections.json")


def load_connections():
    """{platform id: {"on": bool, "url": str, "key": str}} - stream keys stay on this computer only"""
    try:
        with open(connections_file(), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    out = {}
    for p in PLATFORMS:
        x = d.get(p["id"], {})
        out[p["id"]] = {"on": bool(x.get("on")), "url": x.get("url") or p["url"], "key": x.get("key", "")}
    return out


def save_connections(d):
    path = connections_file()
    tmp = path + ".part"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)        # only this user can read the keys
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=1)
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def target_url(url, key):
    url = (url or "").strip()
    key = (key or "").strip()
    if not url:
        return ""
    if not key:
        return url
    return url.rstrip("/") + "/" + key


def ready_targets(conns):
    """[(platform id, full rtmp address)] of the connections that are switched on and complete"""
    out = []
    for pid, c in conns.items():
        if c.get("on") and c.get("url", "").strip().lower().startswith(("rtmp://", "rtmps://")) and c.get("key"):
            out.append((pid, target_url(c["url"], c["key"])))
    return out


def hide_key(text, conns):
    """never show a stream key in a message"""
    for c in conns.values():
        k = (c.get("key") or "").strip()
        if len(k) >= 4:
            text = text.replace(k, "••••")
    return text


# ---------------------------------------------------------------- video encoder (graphics chip if it works)
_ENC = None


def encoders():
    """[(ffmpeg name, label)] that really work on this computer, best first; libx264 is always last"""
    global _ENC
    if _ENC is not None:
        return _ENC
    ff = find_ffmpeg()
    cand = []
    if sys.platform == "darwin":
        cand = [("h264_videotoolbox", "Mac graphics chip (VideoToolbox)")]
    elif sys.platform == "win32":
        cand = [("h264_nvenc", "NVIDIA graphics (NVENC)"), ("h264_amf", "AMD graphics (AMF)"),
                ("h264_qsv", "Intel graphics (Quick Sync)")]
    else:
        cand = [("h264_nvenc", "NVIDIA graphics (NVENC)")]
    ok = []
    for name, label in cand:
        try:
            r = subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                                "color=black:s=256x144:r=30:d=0.5", "-c:v", name, "-f", "null", "-"],
                               capture_output=True, timeout=20, **NOWIN)
            if r.returncode == 0:
                ok.append((name, label))
        except (OSError, subprocess.SubprocessError):
            pass
    _ENC = ok + [("libx264", "Processor (x264)")]
    return _ENC


def video_args(enc, fps, kbps, record_only):
    g = str(int(fps * 2))                    # a key frame every 2 seconds (what every platform asks for)
    if enc == "libx264":
        a = ["-c:v", "libx264", "-preset", "veryfast", "-tune", "zerolatency"]
        a += ["-crf", "20", "-maxrate", f"{kbps * 2}k", "-bufsize", f"{kbps * 4}k"] if record_only else \
            ["-b:v", f"{kbps}k", "-maxrate", f"{kbps}k", "-bufsize", f"{kbps * 2}k", "-x264-params", "nal-hrd=cbr"]
    elif enc == "h264_videotoolbox":
        a = ["-c:v", enc, "-realtime", "1", "-b:v", f"{kbps * (2 if record_only else 1)}k"]
    else:
        a = ["-c:v", enc, "-b:v", f"{kbps * (2 if record_only else 1)}k", "-maxrate", f"{kbps * (2 if record_only else 1)}k"]
    return a + ["-g", g, "-keyint_min", g, "-sc_threshold", "0", "-pix_fmt", "yuv420p", "-profile:v", "high"]


def channel_choices(n):
    """what can be picked from a mixer / audio interface with n inputs: [(label, pick)]"""
    if n <= 2:
        return [("All", None)]
    out = [(f"All {n} mixed", None)]
    out += [(f"{k} + {k + 1} (stereo)", (k, k + 1)) for k in range(1, n, 2)]
    out += [(f"{k} only", (k,)) for k in range(1, n + 1)]
    return out


def pan_filter(channels, pick):
    """ffmpeg filter that takes the picked inputs (1-based) as stereo, or mixes all of a many-channel device"""
    if pick:
        a = pick[0] - 1
        b = (pick[1] if len(pick) > 1 else pick[0]) - 1
        return f"pan=stereo|c0=c{a}|c1=c{b}"
    if channels > 2:                         # all inputs: odd ones left, even ones right, not louder than one
        left = "+".join(f"c{k}" for k in range(0, channels, 2))
        right = "+".join(f"c{k}" for k in range(1, channels, 2))
        return f"pan=stereo|c0={left}|c1={right},volume={1 / ((channels + 1) // 2):.3f}"
    return ""


# ---------------------------------------------------------------- the running encoder
def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class AudioFeed:
    """one sound source -> ffmpeg (raw PCM over a local socket). push(bytes) from any thread."""

    def __init__(self, rate=48000, channels=2, fmt="s16le", pick=None):
        self.rate, self.channels, self.fmt = rate, channels, fmt
        self.pick = pick                     # mixer inputs to use, e.g. (3, 4) or (1,); None = all, mixed to stereo
        self.port = _free_port()
        self.q = queue.Queue(maxsize=400)
        self.alive = True

    def args(self):
        return ["-thread_queue_size", "4096", "-f", self.fmt, "-ar", str(self.rate), "-ac", str(self.channels),
                "-i", f"tcp://127.0.0.1:{self.port}?listen=1"]

    def push(self, data):
        if self.alive and data:
            try:
                self.q.put_nowait(bytes(data))
            except queue.Full:
                pass

    def run(self):
        s = None
        for _ in range(200):                 # ffmpeg opens the socket a moment after it starts
            if not self.alive:
                return
            try:
                s = socket.create_connection(("127.0.0.1", self.port), timeout=2)
                break
            except OSError:
                time.sleep(0.05)
        if s is None:
            return
        with s:
            while self.alive:
                try:
                    data = self.q.get(timeout=0.2)
                except queue.Empty:
                    continue
                try:
                    s.sendall(data)
                except OSError:
                    return

    def stop(self):
        self.alive = False


class Encoder:
    """start(); feed(frame_bytes) with the newest picture as often as you like; stop(). Status in .stats"""

    def __init__(self, size, fps, targets, record=None, audio=(), enc="libx264", kbps=None, log=None):
        self.W, self.H = size
        self.fps = fps
        self.targets = list(targets)         # [(platform id, rtmp address)]
        self.record = record                 # .mkv path or None
        self.audio = list(audio)             # [AudioFeed]
        self.enc = enc
        self.kbps = kbps or BITRATE.get((self.W, self.H), 4500)
        self.log = log or (lambda s: None)
        self.frame = bytes(self.W * self.H * 4)
        self.lock = threading.Lock()
        self.proc = None
        self.running = False
        self.t0 = 0.0
        self.written = 0
        self.dropped = 0
        self.stats = {"time": 0.0, "fps": 0.0, "speed": 0.0, "failed": [], "error": ""}

    def command(self):
        ff = find_ffmpeg()
        if not ff:
            raise RuntimeError("ffmpeg is missing - reinstall Digonto Video.")
        if not self.targets and not self.record:
            raise ValueError("Nothing to do: switch on a connection or recording.")
        a = [ff, "-hide_banner", "-loglevel", "warning", "-stats", "-stats_period", "1", "-y",
             "-thread_queue_size", "64", "-f", "rawvideo", "-pix_fmt", "bgr0", "-s", f"{self.W}x{self.H}",
             "-framerate", str(self.fps), "-i", "pipe:0"]
        for f in self.audio:
            a += f.args()
        fl = ""
        if not self.audio:
            a += ["-re", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]  # platforms want a sound track (-re:
            #                                                                         silence at real-time speed)
            amap = "1:a"
        else:
            parts, names = [], []
            for k, f in enumerate(self.audio):
                pan = pan_filter(f.channels, f.pick)
                if pan:
                    parts.append(f"[{k + 1}:a]{pan}[ap{k}]")
                    names.append(f"[ap{k}]")
                else:
                    names.append(f"[{k + 1}:a]")
            if len(self.audio) > 1:
                parts.append(f"{''.join(names)}amix=inputs={len(self.audio)}:duration=longest:normalize=0[aout]")
                amap = "[aout]"
            elif parts:
                amap = names[0]
            else:
                amap = "1:a"
            fl = ";".join(parts)
        if fl:
            a += ["-filter_complex", fl]
        a += ["-map", "0:v", "-map", amap]
        if not self.audio:
            a += ["-shortest"]                # the silence never ends by itself
        a += video_args(self.enc, self.fps, self.kbps, record_only=not self.targets)
        a += ["-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2", "-flags", "+global_header"]
        outs = [f"[f=flv:onfail=ignore:flvflags=no_duration_filesize]{u}" for _pid, u in self.targets]
        if self.record:
            outs.append(f"[f=matroska]{self.record}")
        a += ["-f", "tee", "|".join(x.replace("|", "\\|") for x in outs)]
        return a

    def start(self):
        cmd = self.command()
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, **NOWIN)
        self.running = True
        self.t0 = time.monotonic()
        for f in self.audio:
            threading.Thread(target=f.run, daemon=True).start()
        threading.Thread(target=self._write, daemon=True).start()
        threading.Thread(target=self._read_log, daemon=True).start()

    def feed(self, data):
        with self.lock:
            self.frame = data

    def _write(self):
        period = 1.0 / self.fps
        while self.running:
            due = int((time.monotonic() - self.t0) * self.fps) + 1
            behind = due - self.written
            if behind > self.fps:            # more than a second behind (slow computer): skip ahead
                self.dropped += behind - 1
                self.written = due - 1
                behind = 1
            for _ in range(max(0, behind)):
                with self.lock:
                    data = self.frame
                try:
                    self.proc.stdin.write(data)
                except (OSError, ValueError):
                    self.running = False
                    return
                self.written += 1
            nxt = self.t0 + self.written * period
            time.sleep(max(0.0, min(period, nxt - time.monotonic())))

    def _read_log(self):
        buf = b""
        tail = []
        while True:
            ch = self.proc.stderr.read(1) if self.proc else b""
            if not ch:
                break
            if ch not in (b"\r", b"\n"):
                buf += ch
                continue
            line = buf.decode(errors="replace").strip()
            buf = b""
            if not line:
                continue
            m = re.search(r"fps=\s*([\d.]+).*?time=(\d+):(\d+):([\d.]+).*?speed=\s*([\d.]+)x", line)
            if m:
                fp, h, mi, s, sp = m.groups()
                self.stats.update(time=int(h) * 3600 + int(mi) * 60 + float(s), fps=float(fp), speed=float(sp))
                continue
            if line.startswith("frame="):
                continue
            tail = (tail + [line])[-20:]
            m = re.search(r"[Ss]lave muxer #(\d+) failed", line)
            if m:
                k = int(m.group(1))
                if k < len(self.targets) and self.targets[k][0] not in self.stats["failed"]:
                    self.stats["failed"].append(self.targets[k][0])
            self.log(line)
        self.stats["error"] = "\n".join(tail[-6:])

    def stop(self, wait=15):
        self.running = False
        for f in self.audio:
            f.stop()
        if self.proc:
            try:
                self.proc.stdin.close()
            except OSError:
                pass
            try:
                self.proc.wait(timeout=wait)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        return self.proc.returncode if self.proc else None

    @property
    def alive(self):
        return self.running and self.proc is not None and self.proc.poll() is None


def finish_recording(mkv, mp4):
    """the safe .mkv (survives a crash) -> a normal .mp4 for editing, without re-encoding"""
    ff = find_ffmpeg()
    r = subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-y", "-i", mkv, "-c", "copy", "-movflags",
                        "+faststart", mp4], capture_output=True, **NOWIN)
    if r.returncode == 0 and os.path.exists(mp4) and os.path.getsize(mp4) > 0:
        try:
            os.remove(mkv)
        except OSError:
            pass
        return mp4
    return mkv


# ---------------------------------------------------------------- camera background removal in real time
class LiveMatter:
    """the background-removal AI for a camera, frame after frame (remembers the last frames: steady edges)"""
    SIDE = 512                               # the AI looks at the camera picture at this size (long side)

    def __init__(self):
        from . import matting
        why = matting.available()
        if why:
            raise RuntimeError(why)
        import numpy as np
        import onnxruntime as ort
        self.np = np
        so = ort.SessionOptions()
        so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        self.sess = ort.InferenceSession(matting.MODEL, so, providers=matting._providers())
        self.reset()

    def reset(self):
        self.rec = [self.np.zeros([1, 1, 1, 1], self.np.float32)] * 4

    def alpha(self, rgb):
        """rgb: uint8 array HxWx3 (already about SIDE px) -> uint8 alpha HxW"""
        np = self.np
        h, w = rgb.shape[:2]
        src = rgb.transpose(2, 0, 1)[None].astype(np.float32) * (1.0 / 255.0)
        ratio = np.array([min(1.0, 256.0 / max(h, w))], np.float32)
        res = self.sess.run(None, {"src": src, "r1i": self.rec[0], "r2i": self.rec[1], "r3i": self.rec[2],
                                   "r4i": self.rec[3], "downsample_ratio": ratio})
        self.rec = res[2:]
        return (np.clip(res[1][0, 0], 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)
