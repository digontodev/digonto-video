# CONTEXT – Digonto Video

> Read this first. Status and open work: [PROJECT_NOTES.md](PROJECT_NOTES.md).

## What it is
**Digonto Video** – an easy video editor for content creators (Premiere-like basics, much simpler): timeline with
clips, titles and music; export presets for YouTube, Shorts, TikTok, Instagram, Facebook, X; then open the
site's upload page (no account sign-in inside the app in version 1).

## Structure
- `digonto_video.py` – the window: media list, preview (Qt Multimedia, QGraphicsVideoItem), settings panel,
  timeline, export dialog
- `videokit/model.py` – the edit (Clip, TextItem, MusicItem, Project: split, move, undo/redo, save/load `.dvid`)
- `videokit/media.py` – private ffmpeg (imageio-ffmpeg): probe, thumbnails, waveforms
- `videokit/render.py` – export presets and the ffmpeg filter graph (titles drawn with Qt into PNGs and overlaid,
  so every font and script works without libfreetype); music ducking under clip sound
- `videokit/timeline.py` – the timeline widget (drag to reorder, edges to trim, Ctrl+wheel zoom)
- `digonto_ui.py`, `digonto_frame.py` – shared Digonto look (same copy as the other apps)
- `packaging/` – the shared build script; `.github/workflows/release.yml` – builds all systems

## Release
Raise `version` in `digonto-app.json` (and `VERSION` in `digonto_video.py`), then Actions → Release (publish).

## Rules
Same as all Digonto apps: offline, light, few pinned dependencies (SHA-256), simple English, Windows + macOS +
Linux, Digonto Dusk look, commits signed off (DCO).
