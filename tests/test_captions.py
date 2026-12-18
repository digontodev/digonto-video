"""Auto captions with a real speech model: python tests/test_captions.py speech.wav  (WHISPER_MODEL=path to a ggml model)
The release workflow speaks a sentence with espeak-ng and checks that the words come back."""
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from videokit import captions, media  # noqa: E402

src = sys.argv[1]
captions.model_path = lambda: os.environ["WHISPER_MODEL"]
with tempfile.TemporaryDirectory() as d:
    wav = os.path.join(d, "s.wav")
    subprocess.run([media.find_ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", "-i", src, "-ac", "1", "-ar", "16000",
                    "-c:a", "pcm_s16le", wav], check=True)
    audio = captions.read_wav(wav)
steps = []
segs = captions.transcribe(audio, "en", progress=steps.append)
text = " ".join(t for _, _, t in segs).lower()
print(segs)
ok = "hello" in text and "test" in text and all(b > a for a, b, _ in segs) and all(len(t) <= 60 for *_, t in segs)
print("PASS" if ok else "FAIL", text)
sys.exit(0 if ok else 1)
