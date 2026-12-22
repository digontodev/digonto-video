"""Who is talking? A small offline voice AI (Silero VAD, MIT licence, 2 MB) listens to each microphone or mixer
input that is paired with a camera, and the Director picks the camera to show - like a TV director.

Silero VAD: github.com/snakers4/silero-vad (v6.3). 16 kHz mono, 512 samples per step (+64 samples of context).
"""
import os
import queue
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
VAD_MODEL = os.path.join(os.path.dirname(HERE), "assets", "ai", "silero_vad.onnx")
VAD_SHA256 = "f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31"
SR = 16000
STEP = 512
CONTEXT = 64


def available():
    if not os.path.isfile(VAD_MODEL):
        return "The voice AI is missing - reinstall Digonto Video."
    try:
        import onnxruntime  # noqa: F401
    except ImportError:
        return "The AI engine (ONNX Runtime) is missing - reinstall Digonto Video."
    return ""


def to_float(data, fmt, channels):
    """raw PCM bytes -> float32 array (frames, channels) in -1..1"""
    import numpy as np
    dt = {"s16le": np.int16, "s32le": np.int32, "f32le": np.float32, "u8": np.uint8}[fmt]
    size = np.dtype(dt).itemsize * channels
    a = np.frombuffer(data[:len(data) // size * size], dt)
    if fmt == "s16le":
        f = a.astype(np.float32) / 32768.0
    elif fmt == "s32le":
        f = a.astype(np.float32) / 2147483648.0
    elif fmt == "u8":
        f = (a.astype(np.float32) - 128.0) / 128.0
    else:
        f = a.astype(np.float32)
    return f.reshape(-1, channels)


class _Track:
    """one listened input: resampling buffer + the model's memory"""

    def __init__(self, np):
        self.np = np
        self.buf = np.zeros(0, np.float32)
        self.state = np.zeros((2, 1, 128), np.float32)
        self.ctx = np.zeros(CONTEXT, np.float32)
        self.prob = 0.0                      # smoothed voice probability
        self.level = -90.0                   # dBFS, smoothed
        self.seen = 0.0


class VoiceDetector:
    """push(key, mono float32 samples, rate) from any thread; .status(key) -> (talking, level dB, probability)"""

    def __init__(self):
        why = available()
        if why:
            raise RuntimeError(why)
        import numpy as np
        import onnxruntime as ort
        self.np = np
        so = ort.SessionOptions()
        so.intra_op_num_threads = 1
        so.inter_op_num_threads = 1
        self.sess = ort.InferenceSession(VAD_MODEL, so, providers=["CPUExecutionProvider"])
        self.sr = np.array(SR, np.int64)
        self.tracks = {}
        self.lock = threading.Lock()
        self.q = queue.Queue(maxsize=500)
        self.alive = True
        threading.Thread(target=self._run, daemon=True).start()

    def push(self, key, mono, rate):
        try:
            self.q.put_nowait((key, mono, rate))
        except queue.Full:
            pass

    def _run(self):
        while self.alive:
            try:
                key, mono, rate = self.q.get(timeout=0.3)
            except queue.Empty:
                continue
            try:
                self._feed(key, mono, rate)
            except Exception:  # noqa: BLE001
                pass

    def _feed(self, key, mono, rate):
        np = self.np
        if rate != SR:                       # simple resampling (good enough to hear a voice)
            n = int(len(mono) * SR / rate)
            if n <= 0:
                return
            mono = np.interp(np.linspace(0, len(mono) - 1, n), np.arange(len(mono)), mono).astype(np.float32)
        with self.lock:
            t = self.tracks.get(key)
            if t is None:
                t = self.tracks[key] = _Track(np)
        t.buf = np.concatenate([t.buf, mono])
        while len(t.buf) >= STEP:
            chunk, t.buf = t.buf[:STEP], t.buf[STEP:]
            x = np.concatenate([t.ctx, chunk])[None, :]
            out, t.state = self.sess.run(None, {"input": x, "state": t.state, "sr": self.sr})
            t.ctx = x[0, -CONTEXT:]
            p = float(out[0][0])
            rms = float(np.sqrt(np.mean(chunk * chunk)) + 1e-9)
            db = 20 * np.log10(rms)
            t.prob = t.prob * 0.6 + p * 0.4
            t.level = max(db, t.level * 0.7 + db * 0.3)
            t.seen = time.monotonic()

    def status(self, key, min_db=-50.0):
        with self.lock:
            t = self.tracks.get(key)
        if t is None or time.monotonic() - t.seen > 1.0:
            return False, -90.0, 0.0
        return (t.prob > 0.5 and t.level > min_db), t.level, t.prob

    def keys(self):
        with self.lock:
            return list(self.tracks)

    def forget(self, keys=None):
        with self.lock:
            for k in (list(self.tracks) if keys is None else keys):
                self.tracks.pop(k, None)

    def stop(self):
        self.alive = False


class Director:
    """picks the camera to show from who is talking. update(now, {cam: (talking, level)}) -> cam or None (everyone)"""

    def __init__(self, switch_after=0.5, min_shot=2.0, wide_after=3.0):
        self.switch_after = switch_after     # someone must talk this long before we cut to them
        self.min_shot = min_shot             # a shot stays at least this long
        self.wide_after = wide_after         # silence this long: show everyone
        self.current = None
        self.since = -1e9                    # when the current shot started
        self.cand = None
        self.cand_since = 0.0
        self.last_voice = -1e9

    def update(self, now, act):
        talking = {k: lv for k, (on, lv) in act.items() if on}
        if talking:
            self.last_voice = now
            loud = max(talking, key=talking.get)
            # the one talking now keeps the shot while still talking, unless another is much louder
            if self.current in talking and talking[self.current] >= talking[loud] - 6:
                loud = self.current
            if loud != self.current:
                if self.cand != loud:
                    self.cand, self.cand_since = loud, now
                if now - self.cand_since >= self.switch_after and now - self.since >= self.min_shot:
                    self.current, self.since = loud, now
            else:
                self.cand = None
        else:
            self.cand = None
            if self.current is not None and now - self.last_voice >= self.wide_after \
                    and now - self.since >= self.min_shot:
                self.current, self.since = None, now
        return self.current

    def force(self, cam, now):
        self.current, self.since, self.cand = cam, now, None
