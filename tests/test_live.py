"""Live studio engine: stream to an RTMP server (ffmpeg plays the server) + record at the same time; a broken
connection must not stop the rest; stream keys never appear in messages; keys file only for this user."""
import math
import os
import struct
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from videokit import live, media  # noqa: E402

tmp = tempfile.mkdtemp()
os.environ["XDG_CONFIG_HOME"] = os.environ["APPDATA"] = tmp
ff = media.find_ffmpeg()
got = os.path.join(tmp, "got.flv")
rec = os.path.join(tmp, "rec.mkv")
srv = subprocess.Popen([ff, "-hide_banner", "-loglevel", "error", "-listen", "1", "-i",
                        "rtmp://127.0.0.1:19352/live/topsecret", "-c", "copy", "-y", got])
time.sleep(1.0)
mic = live.AudioFeed()
targets = [("custom", live.target_url("rtmp://127.0.0.1:19352/live/", "topsecret")),
           ("twitch", "rtmp://127.0.0.1:9/app/broken")]                    # nothing listens there
enc = live.Encoder((640, 360), 30, targets, record=rec, audio=[mic])
assert "topsecret" not in live.hide_key(" ".join(enc.command()), {"c": {"key": "topsecret"}})
enc.start()
t0 = time.time()
n = 0
frame = 0
while time.time() - t0 < 5:
    v = int(127 + 100 * math.sin(frame / 10))
    enc.feed(bytes([v, 80, 255 - v, 0]) * (640 * 360))
    frame += 1
    pcm = b"".join(struct.pack("<hh", s, s) for s in
                   (int(6000 * math.sin(2 * math.pi * 440 * (n + i) / 48000)) for i in range(1600)))
    n += 1600
    mic.push(pcm)
    time.sleep(1 / 30)
assert enc.alive, enc.stats
print("stats", enc.stats)
assert "twitch" in enc.stats["failed"], enc.stats            # the broken one is noticed …
enc.stop()
srv.wait(timeout=15)
for f in (got, rec):                                          # … and the rest went on
    i = media.probe(f)
    assert i.width == 640 and i.has_audio and 4.0 < (i.duration or 0) < 6.5, (f, i.duration)
mp4 = live.finish_recording(rec, rec[:-4] + ".mp4")
assert mp4.endswith(".mp4") and not os.path.exists(rec)
# no microphone: silence at real-time speed
enc = live.Encoder((320, 180), 30, [], record=os.path.join(tmp, "quiet.mkv"))
enc.start()
for _ in range(60):
    enc.feed(bytes(320 * 180 * 4))
    time.sleep(1 / 30)
enc.stop()
d = media.probe(os.path.join(tmp, "quiet.mkv")).duration
assert d and d < 4, d
# a mixer with 8 inputs: only inputs 3 + 4 are used, as stereo
mix = live.AudioFeed(48000, 8, "s16le", pick=(3, 4))
enc = live.Encoder((320, 180), 30, [], record=os.path.join(tmp, "mixer.mkv"), audio=[mix])
enc.start()
n = 0
for _ in range(60):
    enc.feed(bytes(320 * 180 * 4))
    frame8 = b""
    for i in range(1600):
        v = int(9000 * math.sin(2 * math.pi * 440 * (n + i) / 48000))
        frame8 += struct.pack("<8h", 0, 0, v, v, 0, 0, 0, 0)          # sound only on inputs 3 and 4
    n += 1600
    mix.push(frame8)
    time.sleep(1 / 30)
enc.stop()
pcm = subprocess.run([ff, "-v", "error", "-i", os.path.join(tmp, "mixer.mkv"), "-f", "s16le", "-ac", "2", "-"],
                     capture_output=True).stdout
peak = max(abs(x) for x in struct.unpack(f"<{len(pcm) // 2}h", pcm[:len(pcm) // 2 * 2]))
assert peak > 3000, peak
assert media.probe(os.path.join(tmp, "mixer.mkv")).has_audio
# the director: who talks gets the camera; short words do not cut; silence -> everyone
from videokit import voice  # noqa: E402
d = voice.Director()
seq = [(0.0, {0: (True, -20), 1: (False, -80)}), (1.0, {0: (True, -20), 1: (False, -80)}),
       (2.5, {0: (False, -80), 1: (True, -18)}), (2.7, {0: (False, -80), 1: (False, -80)}),   # a short "mhm"
       (3.0, {0: (True, -20), 1: (False, -80)}), (5.0, {0: (False, -80), 1: (True, -18)}),
       (5.6, {0: (False, -80), 1: (True, -18)}), (9.5, {0: (False, -80), 1: (False, -80)})]
got = [d.update(t, a) for t, a in seq]
assert got == [None, 0, 0, 0, 0, 0, 1, None], got
# the voice AI: speech is talking, noise is not
if not voice.available():
    import numpy as np
    det = voice.VoiceDetector()
    noise = (np.random.randn(48000 * 3) * 0.05).astype(np.float32)
    for i in range(0, len(noise), 960):
        det.push("noise", noise[i:i + 960], 48000)
    time.sleep(1.5)
    assert not det.status("noise")[0]
    wav = os.environ.get("SPEECH_WAV")
    if wav and os.path.exists(wav):
        pcm = subprocess.run([ff, "-v", "error", "-i", wav, "-f", "f32le", "-ar", "48000", "-ac", "1", "-"],
                             capture_output=True).stdout
        sp = np.frombuffer(pcm, np.float32)
        talk = n = 0
        for i in range(0, len(sp), 960):
            det.push("speech", sp[i:i + 960], 48000)
            time.sleep(0.005)
            talk += det.status("speech")[0]
            n += 1
        assert talk / n > 0.2, talk / n
        print("voice AI hears speech", round(talk / n, 2))
# connections file: only for this user
c = live.load_connections()
c["youtube"].update(on=True, key="abcd-1234")
live.save_connections(c)
assert live.load_connections()["youtube"]["key"] == "abcd-1234"
if os.name != "nt":
    assert os.stat(live.connections_file()).st_mode & 0o077 == 0
assert live.ready_targets(live.load_connections()) == [("youtube", "rtmps://a.rtmps.youtube.com:443/live2/abcd-1234")]
print("live engine ok")
