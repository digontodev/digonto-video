# To do - Digonto Video

Updated 22 Dec 2026. Tick items off (`- [x]`) or remove them when done.

## Done in 1.2.0
- [x] Remove background with a small offline AI (Robust Video Matting + ONNX Runtime, inside the installer): new background = blur, colour, picture or video
- [x] Background removal for overlays (V2/V3) and in the playing preview
- [x] Live studio: screen / window + camera (AI cut-out, circle, box) in any corner, record + stream to many platforms at once, viewer window, connections
- [x] Up to 6 cameras (podcast: side by side / grid), devices plugged in or out appear by themselves, mixer input choice (e.g. 3 + 4)
- [x] Automatic camera switching by voice (Silero VAD, offline) + keys 1-6 / 0; PNG / SVG logo watermark; "Digonto Live" shortcut; glass windows

## Live studio: next
- [ ] Test on real machines: Mac screen-recording permission, Windows camera, Linux Wayland (portal), real YouTube/Twitch/TikTok streams
- [ ] Computer sound without extra drivers (Windows WASAPI loopback, macOS ScreenCaptureKit audio)
- [ ] Scenes (switch between "Just chatting", "Game", "Be right back") and a logo / text / chat overlay
- [ ] Sign in with the platform (OAuth) instead of copying the stream key - needs an app registered with each platform
- [ ] Show the viewers' chat

## Next: easy "Premiere" tools (one click each)
- [ ] Speed ramps: fast, then slow, then fast inside one clip (speed points on the clip, smooth curve)
- [ ] Smooth slow motion (frame blending / motion interpolation with ffmpeg minterpolate)
- [ ] Freeze frame
- [ ] Sound effects library (free, offline: whoosh, pop, click, swoosh, applause …) with drag onto the timeline
- [ ] Auto ducking already there - add voice "boost" and loudness per clip
- [ ] Video effects: glitch, shake, zoom punch, light leaks, film grain, VHS, mirror, RGB split
- [ ] Keyframes for position, size, turn, see-through (overlays and titles)
- [ ] Stabilize shaky video (ffmpeg vidstab)

## Next: AI (offline)
- [ ] Track a face/object so a title or sticker follows it
- [ ] Auto vertical (keep the person in the middle when making 9:16 from 16:9)
- [ ] Smart mode: pick music + cut on the beat + auto speed ramps + captions, in one step

## Phone apps: Digonto Video for Android and iPhone / iPad (start: after the accounts are ready)
Same features as the desktop app, in `mobile/` of this repo (like Sync's `android/`):
- [ ] Shared code: Kotlin Multiplatform + Compose Multiplatform (one UI for Android and iOS), same project file (.dvid)
- [ ] Editor: timeline, cuts, speed, titles, music, colour, export presets (Android Media3 Transformer, iOS AVFoundation)
- [ ] AI background removal: the same RVM model with ONNX Runtime Mobile (Android AAR, iOS framework), offline
- [ ] Live studio: camera(s) + screen, voice switching, logo, (Android MediaProjection, iOS ReplayKit broadcast extension: the whole screen,
      iPhone has no "one window"), RTMP(S) to the same platforms (RootEncoder on Android, HaishinKit on iOS),
      same connections, viewer screen
- [ ] External cameras: Android USB (UVC) cameras; iPad with USB-C camera (iPadOS 17+); iPhone uses its own cameras
      (front + back at once on newer models). External mics / mixers: USB audio on both
- [ ] Accounts: Apple Developer Program (99 USD a year) + Google Play Console (25 USD once). New personal Play
      accounts: closed test with 12 testers for 14 days before the app can go public
- [ ] With the Apple account also: sign + notarize all Digonto Mac apps (no more "Open Anyway")

## Other
- [ ] Timeline and preview area: theme colours
- [ ] Hardware encoding (VideoToolbox / NVENC / VAAPI) for faster export
- [ ] Night Sky theme: check every area the app paints itself (not style sheets) and use the theme colours (frame SOLID/FIELD/LINE, theme_colour())
- [ ] Test on a real Mac (Apple chip + Intel) and Windows (x64 + ARM) after each release; DigontoOS for the theme switch

## Phone apps (android/, ios/) - 1.3.0
- [ ] Test on a real phone: export with music and title, live to YouTube, podcast sound-only recording
- [ ] iOS: sign with the Apple Developer account, TestFlight in the workflow
- [ ] Later: several platforms at once from the phone (needs a relay server), guests in a podcast

