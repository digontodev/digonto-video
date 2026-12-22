# PROJECT NOTES – Digonto Video

Updated 22 Dec 2026. Context and rules: [CONTEXT.md](CONTEXT.md).

## Status
- Version **1.0.0** – first version (18 Dec 2026), Premiere-like basics: V1 + transitions, V2/V3 overlays (PiP, logo,
  green screen), titles with templates/fonts/animation, A1 music + A2 voice with ducking, colour/effects, Ken Burns,
  speed/reverse/freeze frame, reframe focus, denoise, -14 LUFS, markers, snapping, auto captions (pywhispercpp, model
  ggml-large-v3-turbo-q5_0 downloaded once, SHA-256 checked), .srt in/out, export presets + quality/fps/sound only,
  exact paused preview (one frame rendered by the export engine).
- Tests: tests/test_export.py (22 checks), GUI end-to-end 19/19, button robot clean. CI job "test" runs the export test
  and a real speech test (espeak-ng + ggml-base) before any build.

## Next
- Keyframes (position / scale over time), audio waveform for V1 clips, voice recording in the app
- Smart auto-reframe (follow the face), more title animations, stickers
- Direct upload to YouTube (needs Razaur's own Google Cloud project) – later
- Add to Digonto Studio's program list and to digonto.dev

## Background removal (1.1.0, overlays + playing preview 1.2.0)
- `videokit/matting.py`: Robust Video Matting MobileNetV3 (GPL-3.0, fits our AGPL-3.0) run by ONNX Runtime, offline.
  The model (15 MB) is downloaded at build time by `packaging/get-ai-model.sh` (SHA-256 checked) into `assets/ai/`
  (not in git). Engine: `requirements-ai.txt`, installed with `--no-deps` (needs only numpy). Macs use 1.23.2
  (Intel Macs + macOS 13), the rest 1.32.0. CoreML / DirectML / CUDA are used when ONNX Runtime has them.
- The AI makes a grey "matte" video (ffv1 .mkv) of the part of the source the clip uses, cached in the user cache
  (`digonto-video/mattes`). The clip keeps `matte = {path, in, out}`, so cuts/trims inside that part and the paused
  preview keep it. `clip.bg = {"kind": blur|color|image|video, "value"}`; the export does alphamerge + overlay.
- About 5 frames a second at 1080p on 2 slow CPU cores; much faster on Apple chips (CoreML) and newer PCs.
- Test: `tests/test_bgremove.py` (CI test job).
- Overlays: alphamerge of the matte first (colour look applied before it, eq would drop the alpha), then the normal
  overlay chain. Playing preview: `render.cutout_proxy()` makes a 640 px cut-out video of the matte's range at 1x
  (cached as p-*.mp4); the player plays it from `matte["in"]`. Overlay pixmaps: `render.cutout_still()`.

## Live studio (1.2.0) - `digonto_live.py` + `videokit/live.py`
- Capture with Qt Multimedia: QScreenCapture / QWindowCapture (one session) and QCamera (second session), frames from
  QVideoSink. A compose thread paints screen + camera with QPainter on a QImage at the output size.
- Camera background removal live: `live.LiveMatter` (same RVM model, 512 px, keeps its recurrent state; ~20 fps on
  2 slow cores) in its own thread, newest frame only. Shapes: cut-out, circle, rounded box, box (brand gradient behind).
- Encoder: ffmpeg reads raw bgr0 frames from stdin, written by our own clock (frames repeated so video = real time),
  sound = raw PCM per device over local TCP sockets (`tcp://127.0.0.1:port?listen=1`, same on every OS), mixed with
  amix; no microphone -> `-re anullsrc` + `-shortest`. One encode, `-f tee` to every RTMP(S) target
  (`onfail=ignore`: one broken platform does not stop the others) + a .mkv recording (survives a crash), remuxed to
  .mp4 at the end and offered to the project. Graphics-chip encoders are test-encoded before they are offered.
- Connections: server + stream key per platform in `<config>/digonto/video/live-connections.json` (mode 600), keys
  never shown in messages (`hide_key`). YouTube/Twitch/Facebook servers from OBS's services.json; Instagram, TikTok,
  Kick, X, LinkedIn give a new server in their dashboard. No platform sign-in (OAuth): that needs registered apps.
- macOS: Info.plist camera/microphone texts via "mac_plist" in digonto-app.json (build.py); screen recording asks
  by itself. Ad-hoc signing: macOS may ask again after an update.
- Test: `tests/test_live.py` (ffmpeg as the RTMP server, a broken second target, recording, keys file).
- Cameras: `Cam` objects (up to 6, `MAX_CAMS`), each with its own QCamera session, look, place and LiveMatter thread.
  `Studio.arrange("row"|"grid")` = podcast layouts. QMediaDevices videoInputsChanged / audioInputsChanged refresh the
  lists (sound only when not on air). Mixers: QAudioSource opened with all inputs (maximumChannelCount);
  `live.pan_filter` picks inputs (e.g. 3+4) or mixes all to stereo.
- Voice switching: `videokit/voice.py` - Silero VAD v6.3 (MIT, 2 MB, assets/ai, downloaded + SHA-checked by
  get-ai-model.sh) per paired input (key = (device id, input or None)); `Director` rules: cut after 0.5 s of clear
  talking, a shot lasts at least 2 s, the current speaker keeps it unless another is 6 dB louder, 3 s silence ->
  everyone. Keys 1-6 / 0 (or the Show buttons) win for 8 s. Layout targets per camera are animated (`Cam.disp`).
  "Find it" listens to every input of every device for 4 s and pairs the loudest clear voice.
- Logo: PNG/WebP/JPG or SVG (QSvgRenderer, rendered at the needed height), corner / size / visibility, on top.
- Shortcut "Digonto Live" = the same program with `--live` (Linux: deb_extra digonto-live + .desktop; Windows:
  win_shortcuts in build.py's Inno Setup; macOS: Dock menu). A running copy gets a "digonto-live-request" file.
- Live windows are QMainWindows with our header -> the shared glass frame (title bar, glass buttons, grip, themes).
