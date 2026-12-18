"""End-to-end test of the export (makes its own test media with the private ffmpeg): python tests/test_export.py"""
import os, sys, subprocess, re, json
os.environ["QT_QPA_PLATFORM"]="offscreen"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from videokit import model, media, render
R=[]
def ck(n,ok,x=""): R.append(ok); print(("PASS " if ok else "FAIL ")+n+(f"  ({x})" if x else ""))
import tempfile
D=tempfile.mkdtemp(prefix="dv-test-")+"/"
FF=media.find_ffmpeg()
def mk(*a): subprocess.run([FF,"-hide_banner","-loglevel","error","-y",*a],check=True)
mk("-f","lavfi","-i","testsrc=size=1280x720:rate=30:d=6","-f","lavfi","-i","sine=f=440:d=6","-c:v","libx264","-c:a","aac","-shortest",D+"a.mp4")
mk("-f","lavfi","-i","smptebars=size=720x1280:rate=25:d=4","-c:v","libx264",D+"b_portrait_nosound.mp4")
mk("-f","lavfi","-i","color=c=red:s=800x600","-frames:v","1",D+"c.png")
mk("-f","lavfi","-i","sine=f=220:d=20","-c:a","libmp3lame",D+"music.mp3")
ia=media.probe(D+"a.mp4"); ib=media.probe(D+"b_portrait_nosound.mp4"); im=media.probe(D+"music.mp3"); ic=media.probe(D+"c.png")
ck("probe video", abs(ia.duration-6)<0.1 and (ia.width,ia.height)==(1280,720) and ia.has_audio, vars(ia))
ck("probe no-sound portrait", ib.has_video and not ib.has_audio and (ib.width,ib.height)==(720,1280))
ck("probe music", im.has_audio and not im.has_video and abs(im.duration-20)<0.2)
ck("thumbnail", (media.thumbnail(D+"a.mp4",1) or b"")[:4]==b"\x89PNG")
ck("waveform", len(media.peaks(D+"music.mp3",100))>50)
p=model.Project()
p.clips=[model.Clip(D+"a.mp4",0,6,"video",True,(1280,720)), model.Clip(D+"b_portrait_nosound.mp4",0,4,"video",False,(720,1280)),
         model.Clip(D+"c.png",0,3,"image",False,(800,600))]
ck("duration 13s", abs(p.duration-13)<1e-6)
ck("split at 2s", p.split(2.0) and len(p.clips)==4 and abs(p.clips[0].src_out-2)<1e-6 and abs(p.clips[1].src_in-2)<1e-6)
p.clips[1].speed=2.0   # 4s of source -> 2s
p.clips[0].fade_in=0.5; p.clips[3].fade_out=1.0
ck("speed changes length", abs(p.duration-11)<1e-6, p.duration)
ck("undo", p.undo() and len(p.clips)==3)
ck("redo", p.redo() and len(p.clips)==4)
t=model.TextItem("Hallo বাংলা", 0.5, 3); p.texts=[t]
m=model.MusicItem(D+"music.mp3",0,0,20); p.music=[m]
p.preset="YouTube (1080p)"
out=D+"out.mp4"
prog=[]
ok,msg=render.export(p,out,progress=prog.append)
ck("export ok", ok, msg[-300:] if not ok else "")
if ok:
    oi=media.probe(out)
    ck("output 1920x1080", (oi.width,oi.height)==(1920,1080))
    ck("output length = timeline (11s)", abs(oi.duration-p.duration)<0.15, oi.duration)
    ck("output has sound", oi.has_audio)
    ck("progress reported", len(prog)>2 and prog[-1]==1.0)
    def px(tt,x,y):
        raw=subprocess.run([FF,"-loglevel","error","-ss",str(tt),"-i",out,"-frames:v","1","-vf",f"crop=2:2:{x}:{y}","-f","rawvideo","-pix_fmt","rgb24","-"],capture_output=True).stdout
        return tuple(raw[:3])
    r,g,b=px(10.0,960,300); ck("picture clip is red at 10s", r>180 and g<70 and b<70,(r,g,b))
    r,g,b=px(6.5,200,540); ck("portrait clip has black side bars", r<20 and g<20 and b<20,(r,g,b))
    r,g,b=px(0.05,960,540); ck("fade-in starts dark", max(r,g,b)<60,(r,g,b))
    # title box present at 2s near bottom centre (dark box), absent at 5s
    def avg(tt):
        raw=subprocess.run([FF,"-loglevel","error","-ss",str(tt),"-i",out,"-frames:v","1","-vf","crop=600:60:660:890,scale=1:1","-f","rawvideo","-pix_fmt","rgb24","-"],capture_output=True).stdout
        return tuple(raw[:3])
    a2,a5=avg(2.0),avg(5.0); ck("title shown only in its time", a2!=a5,(a2,a5))
    # loudness: music ducked while clip 1 talks
    def vol(ss,d):
        e=subprocess.run([FF,"-hide_banner","-ss",str(ss),"-t",str(d),"-i",out,"-af","volumedetect","-f","null","-"],capture_output=True,text=True).stderr
        return float(re.search(r"mean_volume: (-?[\d.]+)",e).group(1))
    ck("sound present at 7s (music under silent clip)", vol(7,1)>-40, vol(7,1))
# save/load
pp=D+"proj.dvid"; p.save(pp); q=model.Project.load(pp)
ck("save + open project", len(q.clips)==4 and q.texts[0].text=="Hallo বাংলা" and abs(q.duration-p.duration)<1e-6)
# other presets render shape
p.preset="TikTok"; p.width,p.height,_,_,_,_=render.PRESETS["TikTok"]
ok,msg=render.export(p,D+"tt.mp4",preview=True)
oi=media.probe(D+"tt.mp4") if ok else None
ck("upright preview export (540x960)", ok and (oi.width,oi.height)==(540,960), msg[-200:] if not ok else "")
print(f"\n{sum(R)}/{len(R)} passed")
sys.exit(0 if all(R) else 1)
