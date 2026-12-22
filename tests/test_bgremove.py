"""Background removal (offline AI): make the matte of a clip, then export it over each kind of new background."""
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from videokit import matting, media, model, render  # noqa: E402

why = matting.available()
assert not why, why
ff = media.find_ffmpeg()
tmp = tempfile.mkdtemp()
src = os.path.join(tmp, "clip.mp4")
subprocess.run([ff, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=25:d=2", "-f", "lavfi",
                "-i", "sine=f=440:d=2", "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", src], check=True)
pic = os.path.join(tmp, "bg.png")
subprocess.run([ff, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=red:s=320x180:d=1", "-frames:v", "1",
                pic], check=True)
info = media.probe(src)
p = model.Project()
c = model.Clip(src, 0, 2, "video", True, (info.width, info.height))
c.src_len = 2
p.clips.append(c)
seen = []
matting.make_matte(c, progress=seen.append)
assert matting.has_matte(c) and seen and seen[-1] > 0.9, seen[-3:]
assert media.probe(matting.matte_path(c)).duration > 1.5
for kind, val in (("blur", ""), ("color", "#00B140"), ("image", pic), ("video", src)):
    c.bg = {"kind": kind, "value": val}
    out = os.path.join(tmp, f"out-{kind}.mp4")
    render.export(p, out)
    d = media.probe(out).duration
    assert d and abs(d - 2.0) < 0.2, (kind, d)
    print("background", kind, "ok")
stop = [False]
try:
    matting.drop_matte(c)
    matting.make_matte(c, progress=lambda f: stop.__setitem__(0, True), cancel=lambda: stop[0])
    raise SystemExit("cancel did not stop")
except InterruptedError:
    assert not matting.has_matte(c)
print("background removal ok")
