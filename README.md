# Digonto Video

Easy video editor for content creators — the basics of Premiere, kept simple. Part of the [Digonto](https://digonto.dev) programs.

**Timeline**
- V1 main track: cut (S), trim by dragging the edges, reorder by dragging, ripple (no gaps)
- Transitions: cross dissolve, dip to black / white, wipe, slide, circle, push
- V2 / V3 overlays: picture in picture, logo / watermark, green screen (chroma key), size, place, turn, see-through
- Remove background with a small AI that runs on your computer (nothing is uploaded): put yourself on a blurred, coloured, picture or video background - no green screen needed. Works on overlays too (you over the main video), and the playing preview shows it
- Live studio (its own "Digonto Live" shortcut, or File > Live studio, Ctrl+L): your whole screen or one window (a game, a call) with your camera in any corner - background removed by the AI, or in a circle / rounded box. Record it, and/or go live on YouTube, Twitch, Facebook, Instagram, TikTok, Kick, X, LinkedIn or any RTMP server, several at once. Up to 6 cameras for podcasts (side by side or grid) that switch to whoever talks (offline voice AI, each camera paired with its mic or mixer input; keys 1-6 by hand), a PNG / SVG logo watermark, external USB cameras, capture cards, microphones and mixers (pick the inputs you need). A viewer window shows exactly what your viewers see; recordings go straight into your project
- Titles track with templates (simple, big, lower third, subtitle, top banner), any font and language, fade or slide in
- A1 music and A2 voice-over; music gets quieter while the clips have sound (ducking)
- Markers (M), snapping, zoom, undo / redo, projects saved as `.dvid`

**Effects**
- Colour: brightness, contrast, saturation, temperature, vignette, black and white; blur and sharpen
- Motion (Ken Burns): zoom in / out, pan left / right
- Speed 0.25× – 4×, reverse, freeze frame, fade in / out
- Fit (black bars) or fill with a focus point — reframe a wide video for Shorts, TikTok and Reels
- Clean voice (noise removal), even loudness for the web (-14 LUFS)

**Captions**
- Auto captions from speech, made on your computer (Whisper large-v3 turbo, one download of about 550 MB, then offline;
  many languages incl. English, German, Italian, Bengali, Hindi, Arabic; can translate to English)
- Import and export `.srt`

**Export**
- YouTube 1080p / 4K, YouTube Shorts, TikTok, Instagram Reels / post / square, Facebook, X, small 720p
- Quality Standard / High / Best, 24 – 60 frames a second, sound only (.m4a), save a frame as picture (thumbnail)
- **Upload** opens the site's upload page with the file ready
- When paused, the preview shows the exact picture of the export

Offline. Windows, macOS (Apple chip and Intel), Linux. Free and open source (AGPL-3.0-or-later).
Auto captions are not available on Intel Macs and Windows on ARM (no speech engine builds for them).

Developer run: `pip install --require-hashes -r requirements.txt && python digonto_video.py` · tests: `python tests/test_export.py`
