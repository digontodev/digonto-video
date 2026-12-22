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
# the playing preview: a small cut-out video of the clip on its background
c.bg = {"kind": "color", "value": "#00B140"}
prox = render.cutout_proxy(c, 640, 360)
assert prox and abs((media.probe(prox).duration or 0) - 2.0) < 0.2, prox
# an overlay (V2) with its background removed: the main video shows through
o = model.Overlay.from_dict(c.to_dict())
o.id, o.start, o.bg = "ov1", 0.0, {"kind": "under", "value": ""}
p2 = model.Project()
p2.clips.append(model.Clip(pic, 0, 2, "image", False, (320, 180)))
p2.overlays.append(o)
out = os.path.join(tmp, "out-overlay.mp4")
render.export(p2, out)
assert abs((media.probe(out).duration or 0) - 2.0) < 0.2
assert render.cutout_still(o, 0.5, os.path.join(tmp, "still.png"))
# a cut inside the AI part keeps its matte
p.clips[0].bg = {"kind": "blur", "value": ""}
assert p.split(1.0, snap=False) and all(matting.has_matte(x) for x in p.clips)
render.export(p, os.path.join(tmp, "out-split.mp4"))
print("overlay, preview and cut ok")
stop = [False]
c = model.Clip(src, 0.5, 1.5, "video", True, (info.width, info.height))     # a part without a matte yet
try:
    matting.make_matte(c, progress=lambda f: stop.__setitem__(0, True), cancel=lambda: stop[0])
    raise SystemExit("cancel did not stop")
except InterruptedError:
    assert not matting.has_matte(c)
print("background removal ok")
