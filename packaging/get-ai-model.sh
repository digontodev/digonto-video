#!/bin/sh
# Downloads the background-removal model into assets/ai (checked by its SHA-256 fingerprint).
set -e
D="$(cd "$(dirname "$0")/.." && pwd)/assets/ai"
F="$D/rvm_mobilenetv3_fp32.onnx"
SUM=88d4531297118f595bf2fd60f6f566aec2e559393802d1f436c380f0cbbd2828
mkdir -p "$D"
curl -fL --retry 5 -o "$F.part" https://github.com/PeterL1n/RobustVideoMatting/releases/download/v1.0.0/rvm_mobilenetv3_fp32.onnx
GOT=$( (sha256sum "$F.part" 2>/dev/null || shasum -a 256 "$F.part") | cut -d' ' -f1)
[ "$GOT" = "$SUM" ] || { echo "wrong file: $GOT"; rm -f "$F.part"; exit 1; }
mv "$F.part" "$F"
echo "model ok: $F"
# the voice AI (who is talking - automatic camera switching in the Live studio), Silero VAD v6.3, MIT
V="$D/silero_vad.onnx"
VSUM=f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31
curl -fL --retry 5 -o "$V.part" https://raw.githubusercontent.com/snakers4/silero-vad/v6.3/src/silero_vad/data/silero_vad.onnx
GOT=$( (sha256sum "$V.part" 2>/dev/null || shasum -a 256 "$V.part") | cut -d' ' -f1)
[ "$GOT" = "$VSUM" ] || { echo "wrong file: $GOT"; rm -f "$V.part"; exit 1; }
mv "$V.part" "$V"
echo "voice model ok: $V"
