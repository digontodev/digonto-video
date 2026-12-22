"""Export: turns the edit into one finished video file with ffmpeg (H.264 + AAC MP4, plays everywhere).

Main track: each clip is trimmed, sped up / slowed / reversed, fitted or filled (with a focus point for upright
videos), moved (Ken Burns), coloured and faded, then joined with cuts or transitions (xfade / acrossfade).
On top: overlay clips (picture in picture, logo, green screen), then the titles (drawn by Qt into pictures).
Sound: the clips, the overlays' sound, music and voice (quieter while the clips talk), levelled to -14 LUFS."""
import copy
import os
import re
import subprocess
import tempfile

from . import matting, model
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
QUALITY = {"Standard": (0, "veryfast"), "High": (-2, "faster"), "Best": (-4, "medium")}
SLIDE = 0.45                                       # seconds a "Slide up" title takes to come in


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
    return parts


def _fades(c, L, alpha=False):
    out, a = [], ":alpha=1" if alpha else ""
    if c.fade_in > 0:
        out.append(f"fade=t=in:st=0:d={min(c.fade_in, L):.3f}{a}")
    if c.fade_out > 0:
        out.append(f"fade=t=out:st={max(0.0, L - c.fade_out):.3f}:d={min(c.fade_out, L):.3f}{a}")
    return out


def _look(e):
    """colour and detail effects (Lumetri-like basics)"""
    out = []
    b, ct, s = float(e.get("brightness", 0)), float(e.get("contrast", 1)), float(e.get("saturation", 1))
    if abs(b) > 1e-3 or abs(ct - 1) > 1e-3 or abs(s - 1) > 1e-3:
        out.append(f"eq=brightness={b:.3f}:contrast={ct:.3f}:saturation={s:.3f}")
    k = int(e.get("temperature", 6500))
    if abs(k - 6500) > 50:
        out.append(f"colortemperature=temperature={k}")
    if e.get("bw"):
        out.append("hue=s=0")
    if float(e.get("blur", 0)) > 0.05:
        out.append(f"gblur=sigma={float(e['blur']):.2f}")
    if float(e.get("sharpen", 0)) > 0.01:
        out.append(f"unsharp=5:5:{min(1.5, float(e['sharpen'])):.2f}:5:5:0")
    if float(e.get("vignette", 0)) > 0.01:
        out.append(f"vignette=angle={0.2 + 0.9 * min(1.0, float(e['vignette'])):.3f}")
    return out


def _motion(m, W, H, fps, L):
    """Ken Burns: slow zoom or pan over the frame"""
    N = max(1, int(round(L * fps)))
    zp = {"Zoom in": ("1+0.18*on/{N}", "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"),
          "Zoom out": ("1.18-0.18*on/{N}", "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"),
          "Pan left": ("1.18", "(iw-iw/zoom)*(1-on/{N})", "ih/2-(ih/zoom/2)"),
          "Pan right": ("1.18", "(iw-iw/zoom)*on/{N}", "ih/2-(ih/zoom/2)")}.get(m)
    if not zp:
        return []
    z, x, y = (s.format(N=N) for s in zp)
    return [f"scale={W * 2}:{H * 2}", f"zoompan=z='{z}':x='{x}':y='{y}':d=1:s={W}x{H}:fps={fps}"]


def _clip_video(c, W, H, fps, L):
    e = c.effects
    v = []
    if e.get("reverse") and c.kind == "video":
        v.append("reverse")
    v.append(f"setpts=(PTS-STARTPTS)/{c.speed:.5f}" if c.kind != "image" else "setpts=PTS-STARTPTS")
    if c.fit == "fill":
        f = min(1.0, max(0.0, float(e.get("focus", 0.5))))
        v += [f"scale={W}:{H}:force_original_aspect_ratio=increase", f"crop={W}:{H}:(iw-ow)*{f:.3f}:(ih-oh)/2"]
    else:
        v += [f"scale={W}:{H}:force_original_aspect_ratio=decrease", f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=black"]
    v += ["setsar=1", f"fps={fps}"]
    v += _motion(e.get("motion", "None"), W, H, fps, L)
    v += _look(e)
    v += ["format=yuv420p", f"trim=duration={L:.3f}", "setpts=PTS-STARTPTS"] + _fades(c, L) + ["settb=AVTB"]
    return v


def _clip_audio(c, L):
    a = []
    if c.effects.get("reverse"):
        a.append("areverse")
    a.append("asetpts=PTS-STARTPTS")
    a += _atempo(c.speed)
    a.append(f"volume={c.volume:.3f}")
    if c.effects.get("denoise"):
        a += ["highpass=f=80", "afftdn=nf=-25"]
    a += ["aresample=48000", "aformat=sample_fmts=fltp:channel_layouts=stereo", "apad", f"atrim=duration={L:.3f}"]
    if c.fade_in > 0:
        a.append(f"afade=t=in:st=0:d={min(c.fade_in, L):.3f}")
    if c.fade_out > 0:
        a.append(f"afade=t=out:st={max(0.0, L - c.fade_out):.3f}:d={min(c.fade_out, L):.3f}")
    return a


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
    f = QFont(item.font) if getattr(item, "font", "") else QFont()
    f.setPixelSize(max(8, int(item.size * h)))
    f.setBold(bool(item.bold))
    p.setFont(f)
    fm = QFontMetricsF(f)
    lines = (item.text or "").split("\n")
    lw = max((fm.horizontalAdvance(t) for t in lines), default=0)
    lh = fm.height()
    th = lh * len(lines)
    left_aligned = getattr(item, "align", "center") == "left"
    left = item.x * w if left_aligned else item.x * w - lw / 2
    box = QRectF(left, item.y * h - th / 2, lw, th)
    flag = (Qt.AlignLeft if left_aligned else Qt.AlignHCenter) | Qt.AlignVCenter
    if item.box:
        pad = lh * 0.35
        bg = box.adjusted(-pad, -pad * 0.6, pad, pad * 0.6)
        path_ = QPainterPath()
        path_.addRoundedRect(bg, lh * 0.25, lh * 0.25)
        p.fillPath(path_, QColor(0, 0, 0, 150))
        if left_aligned:                           # lower third: an accent bar on the left
            p.fillRect(QRectF(bg.left(), bg.top(), max(4.0, lh * 0.12), bg.height()), QColor("#D8456A"))
    else:                                         # dark outline keeps the text readable on any picture
        p.setPen(QPen(QColor(0, 0, 0, 190), max(2.0, lh * 0.07)))
        for i, t in enumerate(lines):
            tx = box.left() if left_aligned else item.x * w - fm.horizontalAdvance(t) / 2
            tp = QPainterPath()
            tp.addText(tx, box.top() + i * lh + fm.ascent(), f, t)
            p.drawPath(tp)
    p.setPen(QColor(item.color))
    for i, t in enumerate(lines):
        p.drawText(QRectF(box.left(), box.top() + i * lh, lw, lh), flag, t)
    p.end()
    img.save(path, "PNG")
    return path


def _input(args, c, fps, L=None):
    if c.kind == "image":
        args += ["-loop", "1", "-framerate", str(fps), "-t", f"{(L or c.length):.3f}", "-i", c.src]
    else:
        args += ["-ss", f"{c.src_in:.3f}", "-t", f"{(c.src_out - c.src_in):.3f}", "-i", c.src]


def _fill(W, H, fps):
    return [f"scale={W}:{H}:force_original_aspect_ratio=increase", f"crop={W}:{H}", "setsar=1", f"fps={fps}"]


def _cutout(args, fl, c, i, vin, n, W, H, fps, L):
    """the clip with its background removed (AI matte) over its new background -> [v{i}]. Returns the next input no."""
    e = c.effects
    bg = c.bg or {}
    kind, val = bg.get("kind", "blur"), bg.get("value", "")
    sw, sh = c.size
    src_fps = getattr(c, "src_fps", 0) or fps
    mp, off = matting.matte_for(c)
    args += ["-ss", f"{off:.3f}", "-t", f"{(c.src_out - c.src_in):.3f}", "-i", mp]
    mi = n
    n += 1
    fl.append(f"[{vin}:v]fps={src_fps:.4f},split[src{i}][raw{i}]")
    fl.append(f"[{mi}:v]scale={sw}:{sh},format=gray[mat{i}]")
    fl.append(f"[src{i}]scale={sw}:{sh},format=rgba[srgb{i}]")
    fl.append(f"[srgb{i}][mat{i}]alphamerge[am{i}]")
    pre = []
    if e.get("reverse"):
        pre.append("reverse")
    pre.append(f"setpts=(PTS-STARTPTS)/{c.speed:.5f}")
    if c.fit == "fill":
        f = min(1.0, max(0.0, float(e.get("focus", 0.5))))
        pre += [f"scale={W}:{H}:force_original_aspect_ratio=increase", f"crop={W}:{H}:(iw-ow)*{f:.3f}:(ih-oh)/2"]
    else:
        pre += [f"scale={W}:{H}:force_original_aspect_ratio=decrease",
                f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=black@0"]
    pre += ["setsar=1", f"fps={fps}", "format=rgba", f"trim=duration={L:.3f}", "setpts=PTS-STARTPTS"]
    fl.append(f"[am{i}]{','.join(pre)}[fg{i}]")
    if kind == "color":
        col = (val or "#00B140").lstrip("#")
        fl.append(f"color=c=0x{col}:s={W}x{H}:r={fps}:d={L:.3f},setsar=1[bg{i}]")
    elif kind == "image" and val and os.path.isfile(val):
        args += ["-loop", "1", "-framerate", str(fps), "-t", f"{L:.3f}", "-i", val]
        fl.append(f"[{n}:v]{','.join(_fill(W, H, fps))},trim=duration={L:.3f}[bg{i}]")
        n += 1
    elif kind == "video" and val and os.path.isfile(val):
        args += ["-stream_loop", "-1", "-t", f"{L:.3f}", "-i", val]
        fl.append(f"[{n}:v]setpts=PTS-STARTPTS,{','.join(_fill(W, H, fps))},trim=duration={L:.3f}[bg{i}]")
        n += 1
    else:                                           # the clip itself, blurred (like a portrait photo)
        b = []
        if e.get("reverse"):
            b.append("reverse")
        b.append(f"setpts=(PTS-STARTPTS)/{c.speed:.5f}")
        b += _fill(W, H, fps) + ["boxblur=24:2", f"trim=duration={L:.3f}", "setpts=PTS-STARTPTS"]
        fl.append(f"[raw{i}]{','.join(b)}[bg{i}]")
    if kind != "blur":
        fl.append(f"[raw{i}]nullsink")
    post = _look(e) + ["format=yuv420p", f"trim=duration={L:.3f}", "setpts=PTS-STARTPTS"] + _fades(c, L) + ["settb=AVTB"]
    fl.append(f"[bg{i}][fg{i}]overlay=format=auto:shortest=1,{','.join(post)}[v{i}]")
    return n


def build(project, out, work, preview=False, quality="Standard", audio_only=False, video_only=False, frames=None):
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
    total = project.duration
    talk = []                                       # timeline parts where the clips have their own sound
    for i, c in enumerate(project.clips):
        L = c.length
        _input(args, c, fps, L)
        vin = n
        n += 1
        if c.kind == "video" and c.bg and matting.has_matte(c):
            n = _cutout(args, fl, c, i, vin, n, W, H, fps, L)
        else:
            fl.append(f"[{vin}:v]{','.join(_clip_video(c, W, H, fps, L))}[v{i}]")
        if video_only:
            continue
        if c.has_audio and not c.muted and c.volume > 0:
            fl.append(f"[{vin}:a]{','.join(_clip_audio(c, L))}[a{i}]")
            talk.append((starts[i], starts[i] + L))
        else:
            fl.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={L:.3f},aformat=sample_fmts=fltp[a{i}]")
    # join: cuts (concat) or transitions (xfade + acrossfade)
    cv, ca = "v0", "a0"
    for k in range(1, len(project.clips)):
        td = project.trans_len(k - 1)
        if video_only:
            if td > 0:
                xt = model.TRANSITIONS[project.clips[k - 1].transition]
                fl.append(f"[{cv}][v{k}]xfade=transition={xt}:duration={td:.3f}:offset={starts[k]:.3f}[jv{k}]")
            else:
                fl.append(f"[{cv}][v{k}]concat=n=2:v=1:a=0[jv{k}]")
        elif td > 0:
            xt = model.TRANSITIONS[project.clips[k - 1].transition]
            fl.append(f"[{cv}][v{k}]xfade=transition={xt}:duration={td:.3f}:offset={starts[k]:.3f}[jv{k}]")
            fl.append(f"[{ca}][a{k}]acrossfade=d={td:.3f}[ja{k}]")
        else:
            fl.append(f"[{cv}][{ca}][v{k}][a{k}]concat=n=2:v=1:a=1[jv{k}][ja{k}]")
        cv, ca = f"jv{k}", f"ja{k}"
    last = cv
    extra_audio = []
    # overlays: picture in picture, logo, green screen (V2 under V3)
    for k, o in enumerate(sorted(project.overlays, key=lambda x: x.track)):
        if o.start >= total:
            continue
        L = min(o.length, total - o.start)
        _input(args, o, fps, L)
        oi = n
        n += 1
        e = o.effects
        f = []
        src = f"{oi}:v"
        if o.kind == "video" and o.bg and matting.has_matte(o):     # AI cut-out: the person over the main video
            mp, off = matting.matte_for(o)
            args += ["-ss", f"{off:.3f}", "-t", f"{(o.src_out - o.src_in):.3f}", "-i", mp]
            sw, sh = o.size
            sf = getattr(o, "src_fps", 0) or fps
            look = ",".join(_look(e))
            fl.append(f"[{oi}:v]fps={sf:.4f},{look + ',' if look else ''}scale={sw}:{sh},format=rgba[ovs{k}]")
            fl.append(f"[{n}:v]scale={sw}:{sh},format=gray[ovm{k}]")
            fl.append(f"[ovs{k}][ovm{k}]alphamerge[ova{k}]")
            src = f"ova{k}"
            n += 1
        if e.get("reverse") and o.kind == "video":
            f.append("reverse")
        f.append(f"setpts=(PTS-STARTPTS)/{o.speed:.5f}" if o.kind != "image" else "setpts=PTS-STARTPTS")
        f.append(f"fps={fps}")
        if src == f"{oi}:v":
            f += _look(e)
        f.append("format=rgba")
        if o.key_green:
            f.append("colorkey=0x00D000:0.32:0.10")
        ow = max(2, int(round(W * o.scale / 2)) * 2)
        f.append(f"scale={ow}:-2")
        if abs(o.rotation) > 0.01:
            f.append(f"rotate={o.rotation:.2f}*PI/180:c=none:ow=rotw({o.rotation:.2f}*PI/180):"
                     f"oh=roth({o.rotation:.2f}*PI/180)")
        if o.opacity < 0.999:
            f.append(f"colorchannelmixer=aa={max(0.0, o.opacity):.3f}")
        f += [f"trim=duration={L:.3f}"] + _fades(o, L, alpha=True)
        f.append(f"setpts=PTS-STARTPTS+{o.start:.3f}/TB")
        fl.append(f"[{src}]{','.join(f)}[ov{k}]")
        fl.append(f"[{last}][ov{k}]overlay=x='W*{o.x:.4f}-w/2':y='H*{o.y:.4f}-h/2':"
                  f"enable='between(t,{o.start:.3f},{o.start + L:.3f})':eof_action=pass[ovo{k}]")
        last = f"ovo{k}"
        if o.kind == "video" and o.has_audio and not o.muted and o.volume > 0 and not video_only:
            a = _clip_audio(o, L)
            ms = int(o.start * 1000)
            if ms > 0:
                a.append(f"adelay={ms}|{ms}")
            fl.append(f"[{oi}:a]{','.join(a)}[oa{k}]")
            extra_audio.append(f"oa{k}")
    # titles
    for k, t in enumerate(project.texts):
        if t.start >= total or not (t.text or "").strip():
            continue
        png = text_png(t, W, H, os.path.join(work, f"title{k}.png"))
        args += ["-loop", "1", "-framerate", str(fps), "-t", f"{total:.3f}", "-i", png]
        ti = n
        n += 1
        end = min(total, t.start + t.dur)
        fd = min(t.fade, (end - t.start) / 2) if t.anim != "None" else 0
        tf = ["format=rgba"]
        if fd > 0:
            tf += [f"fade=t=in:st={t.start:.3f}:d={fd:.3f}:alpha=1", f"fade=t=out:st={end - fd:.3f}:d={fd:.3f}:alpha=1"]
        fl.append(f"[{ti}:v]{','.join(tf)}[t{k}]")
        y = "0"
        if t.anim == "Slide up":
            y = f"'if(lt(t-{t.start:.3f},{SLIDE}),(1-(t-{t.start:.3f})/{SLIDE})*H*0.06,0)'"
        fl.append(f"[{last}][t{k}]overlay=0:{y}:enable='between(t,{t.start:.3f},{end:.3f})':shortest=1[o{k}]")
        last = f"o{k}"
    # music and voice
    mix = ["{ca}".format(ca=ca)] + extra_audio
    for k, m in enumerate([] if video_only else project.music):
        if m.start >= total:
            continue
        dur = min(m.dur, total - m.start)
        args += ["-ss", f"{m.src_in:.3f}", "-t", f"{dur:.3f}", "-i", m.src]
        mi = n
        n += 1
        a = ["asetpts=PTS-STARTPTS", "aresample=48000", "aformat=sample_fmts=fltp:channel_layouts=stereo",
             f"volume={m.volume:.3f}"]
        if m.denoise:
            a += ["highpass=f=80", "afftdn=nf=-25"]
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
    if len(mix) > 1 and not video_only:
        fl.append("".join(f"[{x}]" for x in mix) + f"amix=inputs={len(mix)}:duration=first:normalize=0[amix]")
        aout = "amix"
    else:
        aout = ca
    if project.loudness and not preview and not video_only:
        fl.append(f"[{aout}]loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000[aloud]")
        aout = "aloud"
    crf0 = PRESETS.get(project.preset, (0, 0, 0, 21))[3]
    dq, speed = QUALITY.get(quality, QUALITY["Standard"])
    crf = 28 if preview else crf0 + dq
    if audio_only:                                  # the picture is made but not kept
        fl.append(f"[{last}]nullsink")
    args += ["-filter_complex", ";".join(fl)]
    if audio_only:
        args += ["-map", f"[{aout}]", "-vn", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-t", f"{total:.3f}", out]
        return args
    args += ["-map", f"[{last}]"]
    if video_only:
        args += ["-an"]
    else:
        args += ["-map", f"[{aout}]", "-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
    if frames:
        args += ["-frames:v", str(frames), out]
        return args
    args += ["-c:v", "libx264", "-preset", "ultrafast" if preview else speed, "-crf", str(crf),
             "-pix_fmt", "yuv420p", "-r", str(fps), "-movflags", "+faststart", "-t", f"{total:.3f}", out]
    return args


def _run(cmd, total, progress=None, cancel=None, part=None):
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace", **NOWIN)
    for line in p.stdout:
        m = re.match(r"out_time_(?:us|ms)=(\d+)", line.strip())
        if m and progress:
            progress(min(0.999, int(m.group(1)) / 1e6 / max(total, 0.01)))
        if cancel and cancel():
            p.kill()
            p.wait()
            if part:
                _rm(part)
            return -1, "Export stopped."
    err = p.stderr.read()
    p.wait()
    return p.returncode, err


def export(project, out, progress=None, cancel=None, preview=False, quality="Standard", audio_only=False):
    """render; progress(fraction) is called while it works; cancel() -> True stops. Returns (ok, message)."""
    total = max(project.duration, 0.01)
    ext = os.path.splitext(out)[1] or (".m4a" if audio_only else ".mp4")
    part = out + ".part" + ext
    with tempfile.TemporaryDirectory(prefix="digonto-video-") as work:
        cmd = build(project, part, work, preview, quality, audio_only)
        rc, err = _run(cmd, total, progress, cancel, part)
    if rc == -1:
        return False, err
    if rc != 0 or not os.path.exists(part):
        _rm(part)
        return False, "The export did not work:\n" + (err.strip()[-1200:] or f"ffmpeg ended with {rc}")
    os.replace(part, out)
    if progress:
        progress(1.0)
    return True, out


def moment(project, t):
    """a small project with only what is on screen at time t (for one exact frame)"""
    sub = model.Project()
    sub.width, sub.height, sub.fps, sub.preset = project.width, project.height, project.fps, project.preset
    sub.loudness = False
    i, c, into = project.clip_at(min(t, max(0.0, project.duration - 0.001)))
    if c is None:
        return None
    one = model.Clip.from_dict(c.to_dict())
    step = max(0.2, 3.0 / max(project.fps, 1)) * c.speed
    if c.kind == "video":
        if c.effects.get("reverse"):
            end = c.src_out - into * c.speed
            one.src_in, one.src_out = max(c.src_in, end - step), end
        else:
            st = c.src_in + into * c.speed
            one.src_in, one.src_out = st, min(c.src_out, st + step)
            if one.src_out - one.src_in < 0.05:
                one.src_in = max(0.0, one.src_out - 0.05)
    else:
        one.src_out = one.src_in + 0.2
    one.fade_in = one.fade_out = 0.0
    if c.effects.get("motion", "None") != "None":       # the zoom / pan at this moment of the clip
        one.effects["motion"] = "None"
    one.transition = "None"
    sub.clips = [one]
    for o in project.overlays:
        if o.start <= t < o.start + o.length:
            x = model.Overlay.from_dict(o.to_dict())
            x.start = 0.0
            if x.kind == "video":
                x.src_in = o.src_in + (t - o.start) * o.speed
                x.src_out = min(o.src_out, x.src_in + step)
            x.fade_in = x.fade_out = 0.0
            sub.overlays.append(x)
    for tx in project.texts:
        if tx.start <= t < tx.start + tx.dur:
            y = model.TextItem.from_dict(dict(tx.to_dict()))
            y.start, y.dur, y.anim = 0.0, 5.0, "None"
            sub.texts.append(y)
    return sub


def frame(project, t, png, half=False):
    """one exact picture of the finished video at time t (paused preview, 'Save frame as picture')"""
    sub = moment(project, t)
    if sub is None:
        return False
    with tempfile.TemporaryDirectory(prefix="digonto-frame-") as work:
        cmd = build(sub, png, work, preview=half, video_only=True, frames=1)
        cmd = [x for x in cmd if x not in ("-progress", "pipe:1", "-nostats")]
        r = subprocess.run(cmd, capture_output=True, **NOWIN)
    return r.returncode == 0 and os.path.exists(png)


def speech_wav(project, wav):
    """the clips' own sound (no music), 16 kHz mono - what auto captions listen to"""
    sub = copy.copy(project)
    sub.music, sub.texts, sub.loudness = [], [], False
    with tempfile.TemporaryDirectory(prefix="digonto-cap-") as work:
        cmd = build(sub, wav + ".m4a", work, preview=True, audio_only=True)
        rc, err = _run(cmd, project.duration)
        if rc != 0:
            raise RuntimeError(err[-600:])
        ff = find_ffmpeg()
        r = subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-y", "-i", wav + ".m4a", "-ac", "1", "-ar",
                            "16000", "-c:a", "pcm_s16le", wav], capture_output=True, **NOWIN)
        _rm(wav + ".m4a")
    if r.returncode != 0:
        raise RuntimeError(r.stderr.decode(errors="replace")[-600:])
    return wav


def _rm(p):
    try:
        os.remove(p)
    except OSError:
        pass


# ---------------------------------------------------------------- AI cut-out previews (for the playing preview)
def _cut_key(c, W, H):
    m = matting.matte_for(c)
    bg = dict(c.bg or {})
    v = bg.get("value", "")
    if v and os.path.isfile(v):
        v += f"@{int(os.path.getmtime(v))}"
    return f"{m[0] if m else ''}|{(c.matte or {}).get('in')}|{bg.get('kind')}|{v}|{W}x{H}|{c.fit}|" \
           f"{c.effects.get('focus', 0.5)}|v1"


def cutout_proxy_path(c, W, H):
    import hashlib
    return os.path.join(matting.cache_dir(), "p-" + hashlib.sha1(_cut_key(c, W, H).encode()).hexdigest()[:20] + ".mp4")


def cutout_proxy(c, W, H):
    """a small video of the clip's AI part (the matte's range, 1x speed) on its new background, so the playing
    preview shows it. Plays from matte["in"]. Returns the path ('' when there is no matte)."""
    if not (c.kind == "video" and c.bg and matting.has_matte(c) and c.matte):
        return ""
    out = cutout_proxy_path(c, W, H)
    if os.path.isfile(out):
        return out
    sub = model.Project()
    sub.width, sub.height = max(2, W // 2 * 2), max(2, H // 2 * 2)
    sub.fps = int(round(getattr(c, "src_fps", 0) or 30))
    sub.loudness = False
    one = model.Clip.from_dict(c.to_dict())
    one.src_in, one.src_out, one.speed = c.matte["in"], c.matte["out"], 1.0
    keep = {"focus": c.effects.get("focus", 0.5)}
    one.effects = dict(model.EFFECTS)
    one.effects.update(keep)
    one.fade_in = one.fade_out = 0.0
    one.transition = "None"
    sub.clips = [one]
    with tempfile.TemporaryDirectory(prefix="digonto-proxy-") as work:
        cmd = build(sub, out + ".part.mp4", work)
        cmd = [x if x != "veryfast" else "ultrafast" for x in cmd]
        rc, err = _run(cmd, one.length)
    if rc != 0 or not os.path.exists(out + ".part.mp4"):
        _rm(out + ".part.mp4")
        return ""
    os.replace(out + ".part.mp4", out)
    return out


def cutout_still(o, t, png, height=360):
    """one picture of an overlay with its background removed (see-through PNG) at source time t"""
    m = matting.matte_for(o)
    if not m:
        return False
    ff = find_ffmpeg()
    off = max(0.0, m[1] + (t - o.src_in))
    sw, sh = o.size
    r = subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{t:.3f}", "-i", o.src,
                        "-ss", f"{off:.3f}", "-i", m[0], "-filter_complex",
                        f"[0:v]scale={sw}:{sh},format=rgba[a];[1:v]scale={sw}:{sh},format=gray[b];"
                        f"[a][b]alphamerge,scale=-2:{height}", "-frames:v", "1", png], capture_output=True, **NOWIN)
    return r.returncode == 0 and os.path.exists(png)
