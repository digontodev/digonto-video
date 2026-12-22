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

## Background removal (1.1.0)
- `videokit/matting.py`: Robust Video Matting MobileNetV3 (GPL-3.0, fits our AGPL-3.0) run by ONNX Runtime, offline.
  The model (15 MB) is downloaded at build time by `packaging/get-ai-model.sh` (SHA-256 checked) into `assets/ai/`
  (not in git). Engine: `requirements-ai.txt`, installed with `--no-deps` (needs only numpy). Macs use 1.23.2
  (Intel Macs + macOS 13), the rest 1.32.0. CoreML / DirectML / CUDA are used when ONNX Runtime has them.
- The AI makes a grey "matte" video (ffv1 .mkv) of the part of the source the clip uses, cached in the user cache
  (`digonto-video/mattes`). The clip keeps `matte = {path, in, out}`, so cuts/trims inside that part and the paused
  preview keep it. `clip.bg = {"kind": blur|color|image|video, "value"}`; the export does alphamerge + overlay.
- About 5 frames a second at 1080p on 2 slow CPU cores; much faster on Apple chips (CoreML) and newer PCs.
- Test: `tests/test_bgremove.py` (CI test job).
