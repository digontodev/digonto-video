"""Auto captions: speech to text on this computer (whisper.cpp through pywhispercpp), no account, no upload.

The speech model (Whisper large-v3 turbo, compressed, about 550 MB) is downloaded once on first use, checked against
its published SHA-256, and kept in the user's Digonto folder. After that captions work offline."""
import hashlib
import os
import shutil
import ssl
import subprocess
import sys
import urllib.request
import wave

MODEL = {"name": "ggml-large-v3-turbo-q5_0.bin",
         "url": "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-large-v3-turbo-q5_0.bin",
         "size": 574041195,
         "sha256": "394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2"}

# shown in the menu: name -> whisper language code ("auto" = find out by itself)
LANGUAGES = {"Find out by itself": "auto", "English": "en", "German": "de", "Italian": "it", "Bengali": "bn",
             "Hindi": "hi", "Urdu": "ur", "Arabic": "ar", "Spanish": "es", "French": "fr", "Portuguese": "pt",
             "Turkish": "tr", "Russian": "ru", "Chinese": "zh", "Japanese": "ja", "Korean": "ko", "Dutch": "nl",
             "Polish": "pl"}


def user_dir():
    base = os.environ.get("DIGONTO_BASE")
    if not base:
        if sys.platform == "win32":
            base = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Digonto")
        elif sys.platform == "darwin":
            base = os.path.expanduser("~/Library/Application Support/Digonto")
        else:
            base = os.path.join(os.environ.get("XDG_DATA_HOME", os.path.expanduser("~/.local/share")), "digonto")
    d = os.path.join(base, "digonto-video", "models")
    os.makedirs(d, exist_ok=True)
    return d


def model_path():
    return os.path.join(user_dir(), MODEL["name"])


def engine_ok():
    """the speech engine is part of this installation (not on Intel Macs and Windows on ARM: no builds)"""
    try:
        import _pywhispercpp  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def have_model():
    p = model_path()
    return os.path.isfile(p) and os.path.getsize(p) == MODEL["size"]


def _context():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:  # noqa: BLE001
        pass
    for f in ("/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt", "/etc/ssl/cert.pem"):
        if os.path.isfile(f):
            return ssl.create_default_context(cafile=f)
    return ssl.create_default_context()


def download(progress=None, cancel=None):
    """fetch the speech model once. Returns (ok, message)."""
    dest = model_path()
    part = dest + ".part"
    h = hashlib.sha256()
    got = 0
    try:
        if os.name != "nt" and shutil.which("curl") and progress is None:
            subprocess.run(["curl", "-fL", "-s", "-o", part, MODEL["url"]], check=True)
            with open(part, "rb") as f:
                for b in iter(lambda: f.read(1 << 20), b""):
                    h.update(b)
        else:
            req = urllib.request.Request(MODEL["url"], headers={"User-Agent": "Digonto-Video"})
            with urllib.request.urlopen(req, timeout=60, context=_context()) as r, open(part, "wb") as f:
                while True:
                    if cancel and cancel():
                        raise InterruptedError
                    b = r.read(1 << 20)
                    if not b:
                        break
                    f.write(b)
                    h.update(b)
                    got += len(b)
                    if progress:
                        progress(got / MODEL["size"])
    except InterruptedError:
        _rm(part)
        return False, "Download stopped."
    except Exception as e:  # noqa: BLE001
        _rm(part)
        return False, f"The speech model could not be downloaded: {e}"
    if h.hexdigest() != MODEL["sha256"]:
        _rm(part)
        return False, "The download is damaged (SHA-256 does not match). Nothing was kept - please try again."
    os.replace(part, dest)
    return True, dest


def read_wav(path):
    """16 kHz mono 16-bit wav -> float32 numbers -1..1"""
    import numpy as np
    with wave.open(path, "rb") as w:
        if w.getframerate() != 16000 or w.getnchannels() != 1 or w.getsampwidth() != 2:
            raise ValueError("expected 16 kHz mono 16-bit sound")
        raw = w.readframes(w.getnframes())
    return np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0


def transcribe(audio, language="auto", translate=False, progress=None, cancel=None, max_chars=42):
    """speech -> [(start s, end s, text)]; short lines that fit on a phone screen"""
    import _pywhispercpp as pw
    ctx = pw.whisper_init_from_file_with_params(model_path(), pw.whisper_context_default_params())
    if ctx is None:
        raise RuntimeError("The speech model could not be loaded. Delete it in Captions > Speech model and download again.")
    try:
        prm = pw.whisper_full_default_params(pw.whisper_sampling_strategy.WHISPER_SAMPLING_GREEDY)
        prm.language = language or "auto"
        prm.translate = bool(translate)
        prm.n_threads = max(1, min(8, (os.cpu_count() or 2) - 1))
        prm.print_progress = False
        prm.print_realtime = False
        prm.print_timestamps = False
        prm.token_timestamps = True
        prm.max_len = int(max_chars)
        prm.split_on_word = True
        if progress:
            def _prog(*a):
                nums = [x for x in a if isinstance(x, (int, float)) and not isinstance(x, bool)]
                if nums:
                    progress(min(1.0, nums[-1] / 100.0))
            pw.assign_progress_callback(prm, _prog)
        if cancel:
            pw.assign_abort_callback(prm, lambda *a: bool(cancel()))
        pw.whisper_full(ctx, prm, audio, audio.size)
        out = []
        for i in range(pw.whisper_full_n_segments(ctx)):
            t0 = pw.whisper_full_get_segment_t0(ctx, i) / 100.0
            t1 = pw.whisper_full_get_segment_t1(ctx, i) / 100.0
            raw = pw.whisper_full_get_segment_text(ctx, i)
            text = (raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)).strip()
            if text and not (text.startswith("[") and text.endswith("]")) and t1 > t0:
                out.append((t0, t1, text))
        return out
    finally:
        pw.whisper_free(ctx)


def tidy(segments, min_len=0.8, gap=0.05):
    """captions that do not flash: at least min_len seconds, never on top of each other"""
    out = []
    for i, (a, b, t) in enumerate(segments):
        b = max(b, a + min_len)
        if i + 1 < len(segments):
            b = min(b, segments[i + 1][0] - gap) if segments[i + 1][0] - gap > a + 0.2 else b
        out.append((a, b, t))
    return out


def _rm(p):
    try:
        os.remove(p)
    except OSError:
        pass
