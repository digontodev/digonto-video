# PROJECT NOTES – Digonto Video

Updated 19 Dec 2026. Context and rules: [CONTEXT.md](CONTEXT.md).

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
