"""Export: turns the edit into one finished video file with ffmpeg (H.264 + AAC MP4, plays everywhere)."""
import os
import re
import subprocess
import tempfile

from .media import NOWIN, find_ffmpeg

# name: (width, height, fps, quality (crf), upload page, hint)
PRESETS = {
    "YouTube (1080p)": (1920, 1080, 30, 20, "https://www.youtube.com/upload", "16:9, Full HD"),
    "YouTube (4K)": (3840, 2160, 30, 20, "https://www.youtube.com/upload", "16:9, Ultra HD - big file"),
    "YouTube Shorts": (1080, 1920, 30, 20, "https://www.youtube.com/upload", "9:16 upright, up to 3 minutes"),
    "TikTok": (1080, 1920, 30, 21, "https://www.tiktok.com/upload", "9:16 upright"),
    "Instagram Reels": (1080, 1920, 30, 21, "https://www.instagram.com/", "9:16 upright, up to 3 minutes"),
    "Instagram post (4:5)": (1080, 1350, 30, 21, "https://www.instagram.com/", "4:5, best for the feed"),
    "Instagram square (1:1)": (1080, 1080, 30, 21, "https://www.instagram.com/", "1:1"),
    "Facebook": (1920, 1080, 30, 21, "https://www.facebook.com/", "16:9"),
    "X (Twitter)": (1280, 720, 30, 22, "https://x.com/compose/post", "16:9, small and fast"),
    "Small file (720p)": (1280, 720, 30, 24, "", "for sending in chats"),
}


def _atempo(speed):
    """atempo only takes 0.5 .. 2.0 per step: chain it"""
    parts, s = [], float(speed)
    while s > 2.0:
        parts.append("atempo=2.0")
        s /= 2.0
    while s < 0.5:
        parts.append("atempo=0.5")
        s /= 0.5
    if abs(s - 1.0) > 1e-6:
        parts.append(f"atempo={s:.5f}")
    return ",".join(parts)


def text_png(item, w, h, path):
    """draw one title into a see-through picture the size of the video (Qt, so every font and script works)"""
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor, QFont, QFontMetricsF, QGuiApplication, QImage, QPainter, QPainterPath, QPen
    if QGuiApplication.instance() is None:
        QGuiApplication([])
    img = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    f = QFont()
    f.setPixelSize(max(8, int(item.size * h)))
    f.setBold(bool(item.bold))
    p.setFont(f)
    fm = QFontMetricsF(f)
    lines = (item.text or "").split("\n")
    lw = max((fm.horizontalAdvance(t) for t in lines), default=0)
    lh = fm.height()
    th = lh * len(lines)
    cx, cy = item.x * w, item.y * h
    box = QRectF(cx - lw / 2, cy - th / 2, lw, th)
    if item.box:
        pad = lh * 0.35
        bg = box.adjusted(-pad, -pad * 0.6, pad, pad * 0.6)
        path_ = QPainterPath()
        path_.addRoundedRect(bg, lh * 0.25, lh * 0.25)
        p.fillPath(path_, QColor(0, 0, 0, 150))
    else:                                         # thin dark outline keeps white text readable
        p.setPen(QPen(QColor(0, 0, 0, 180), max(2, lh * 0.06)))
        for i, t in enumerate(lines):
            tp = QPainterPath()
            tp.addText(cx - fm.horizontalAdvance(t) / 2, box.top() + i * lh + fm.ascent(), f, t)
            p.drawPath(tp)
    p.setPen(QColor(item.color))
    for i, t in enumerate(lines):
        p.drawText(QRectF(box.left(), box.top() + i * lh, lw, lh), Qt.AlignHCenter | Qt.AlignVCenter, t)
    p.end()
    img.save(path, "PNG")
    return path


def build(project, out, work, preview=False):
    """the ffmpeg command for the whole edit. work: folder for the title pictures."""
    ff = find_ffmpeg()
    if not ff:
        raise RuntimeError("ffmpeg is missing - reinstall Digonto Video.")
    if not project.clips:
        raise ValueError("The timeline is empty. Add a video or picture first.")
    W, H, fps = project.width, project.height, project.fps
    if preview:                                     # quick, small check of the edit
        W, H = (W // 2) // 2 * 2, (H // 2) // 2 * 2
    args = [ff, "-hide_banner", "-y", "-loglevel", "error", "-progress", "pipe:1", "-nostats"]
    fl = []
    n = 0
    starts = project.clip_starts()
    talk = []                                       # timeline parts where the clips have their own sound
    for i, c in enumerate(project.clips):
        if c.kind == "image":
            args += ["-loop", "1", "-framerate", str(fps), "-t", f"{c.length:.3f}", "-i", c.src]
        else:
            args += ["-ss", f"{c.src_in:.3f}", "-t", f"{(c.src_out - c.src_in):.3f}", "-i", c.src]
        vin = n
        n += 1
        fit = (f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=black"
               if c.fit != "fill" else
               f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}")
        L = c.length
        v = [f"setpts=(PTS-STARTPTS)/{c.speed:.5f}" if c.kind != "image" else "setpts=PTS-STARTPTS", fit, "setsar=1",
             f"fps={fps}", "format=yuv420p", f"trim=duration={L:.3f}", "setpts=PTS-STARTPTS"]
        if c.fade_in > 0:
            v.append(f"fade=t=in:st=0:d={min(c.fade_in, L):.3f}")
        if c.fade_out > 0:
            v.append(f"fade=t=out:st={max(0.0, L - c.fade_out):.3f}:d={min(c.fade_out, L):.3f}")
        fl.append(f"[{vin}:v]{','.join(v)}[v{i}]")
        if c.has_audio and not c.muted and c.volume > 0:
            a = ["asetpts=PTS-STARTPTS"]
            t = _atempo(c.speed)
            if t:
                a.append(t)
            a += [f"volume={c.volume:.3f}", "aresample=48000", "aformat=sample_fmts=fltp:channel_layouts=stereo",
                  "apad", f"atrim=duration={L:.3f}"]
            if c.fade_in > 0:
                a.append(f"afade=t=in:st=0:d={min(c.fade_in, L):.3f}")
            if c.fade_out > 0:
                a.append(f"afade=t=out:st={max(0.0, L - c.fade_out):.3f}:d={min(c.fade_out, L):.3f}")
            fl.append(f"[{vin}:a]{','.join(a)}[a{i}]")
            talk.append((starts[i], starts[i] + L))
        else:
            fl.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={L:.3f},aformat=sample_fmts=fltp[a{i}]")
    fl.append("".join(f"[v{i}][a{i}]" for i in range(len(project.clips)))
              + f"concat=n={len(project.clips)}:v=1:a=1[vc][ac]")
    total = project.duration
    last = "vc"
    for k, t in enumerate(project.texts):
        if t.start >= total or not (t.text or "").strip():
            continue
        png = text_png(t, W, H, os.path.join(work, f"title{k}.png"))
        args += ["-loop", "1", "-framerate", str(fps), "-t", f"{total:.3f}", "-i", png]
        ti = n
        n += 1
        end = min(total, t.start + t.dur)
        fd = min(t.fade, (end - t.start) / 2)
        tf = ["format=rgba"]
        if fd > 0:
            tf += [f"fade=t=in:st={t.start:.3f}:d={fd:.3f}:alpha=1", f"fade=t=out:st={end - fd:.3f}:d={fd:.3f}:alpha=1"]
        fl.append(f"[{ti}:v]{','.join(tf)}[t{k}]")
        fl.append(f"[{last}][t{k}]overlay=0:0:enable='between(t,{t.start:.3f},{end:.3f})':shortest=1[o{k}]")
        last = f"o{k}"
    mix = ["ac"]
    for k, m in enumerate(project.music):
        if m.start >= total:
            continue
        dur = min(m.dur, total - m.start)
        args += ["-ss", f"{m.src_in:.3f}", "-t", f"{dur:.3f}", "-i", m.src]
        mi = n
        n += 1
        a = ["asetpts=PTS-STARTPTS", "aresample=48000", "aformat=sample_fmts=fltp:channel_layouts=stereo",
             f"volume={m.volume:.3f}"]
        if m.fade_in > 0:
            a.append(f"afade=t=in:st=0:d={min(m.fade_in, dur):.3f}")
        if m.fade_out > 0:
            a.append(f"afade=t=out:st={max(0.0, dur - m.fade_out):.3f}:d={min(m.fade_out, dur):.3f}")
        if m.start > 0:
            ms = int(m.start * 1000)
            a.append(f"adelay={ms}|{ms}")
        if m.duck:                                   # quieter while people talk in the clips
            for (s, e) in talk:
                a.append(f"volume=0.35:enable='between(t,{s:.3f},{e:.3f})'")
        fl.append(f"[{mi}:a]{','.join(a)}[m{k}]")
        mix.append(f"m{k}")
    if len(mix) > 1:
        fl.append("".join(f"[{x}]" for x in mix) + f"amix=inputs={len(mix)}:duration=first:normalize=0[aout]")
        aout = "aout"
    else:
        aout = "ac"
    crf = 28 if preview else PRESETS.get(project.preset, (0, 0, 0, 21))[3]
    args += ["-filter_complex", ";".join(fl), "-map", f"[{last}]", "-map", f"[{aout}]",
             "-c:v", "libx264", "-preset", "ultrafast" if preview else "veryfast", "-crf", str(crf),
             "-pix_fmt", "yuv420p", "-r", str(fps), "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
             "-movflags", "+faststart", "-t", f"{total:.3f}", out]
    return args


def export(project, out, progress=None, cancel=None, preview=False):
    """render; progress(fraction) is called while it works; cancel() -> True stops. Returns (ok, message)."""
    total = max(project.duration, 0.01)
    with tempfile.TemporaryDirectory(prefix="digonto-video-") as work:
        cmd = build(project, out + ".part.mp4", work, preview)
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace", **NOWIN)
        for line in p.stdout:
            m = re.match(r"out_time_(?:us|ms)=(\d+)", line.strip())
            if m and progress:
                progress(min(0.999, int(m.group(1)) / 1e6 / total))
            if cancel and cancel():
                p.kill()
                p.wait()
                _rm(out + ".part.mp4")
                return False, "Export stopped."
        err = p.stderr.read()
        p.wait()
    if p.returncode != 0 or not os.path.exists(out + ".part.mp4"):
        _rm(out + ".part.mp4")
        return False, "The export did not work:\n" + (err.strip()[-1200:] or f"ffmpeg ended with {p.returncode}")
    os.replace(out + ".part.mp4", out)
    if progress:
        progress(1.0)
    return True, out


def _rm(p):
    try:
        os.remove(p)
    except OSError:
        pass
