#!/bin/sh
# App Store screenshots (6.9-inch, 1320 x 2868) from the debug demo scenes on the Simulator:
# fake data only, nothing real behind it. Output: build/screenshots/<appearance>/<screen>.png
set -eu
cd "$(dirname "$0")/.."
DEVICE="${SCREENSHOT_DEVICE:-iPhone 17 Pro Max}"
./generate.sh >/dev/null
xcrun simctl boot "$DEVICE" 2>/dev/null || true
xcrun simctl status_bar "$DEVICE" override --time 9:41 --batteryState charged --batteryLevel 100 \
  --wifiBars 3 --cellularMode notSupported
for appearance in light dark; do
  xcrun simctl ui "$DEVICE" appearance "$appearance"
  result="build/screenshots/$appearance.xcresult"; out="build/screenshots/$appearance"
  rm -rf "$result" "$out"; mkdir -p "$out"
  xcodebuild -project AnkiBully.xcodeproj -scheme AnkiBullyAudit \
    -destination "platform=iOS Simulator,name=$DEVICE" -resultBundlePath "$result" test \
    >"build/screenshots-$appearance.log" 2>&1 || { echo "audit failed: build/screenshots-$appearance.log"; exit 1; }
  xcrun xcresulttool export attachments --path "$result" --output-path "$out/raw" >/dev/null
  python3 - "$out" <<'PY'
import json, os, re, shutil, sys
out = sys.argv[1]
for test in json.load(open(os.path.join(out, "raw", "manifest.json"))):
    for a in test.get("attachments", []):
        m = re.match(r"([a-z]+)_0_.*\.png$", a.get("suggestedHumanReadableName", ""))
        if m:
            shutil.copy(os.path.join(out, "raw", a["exportedFileName"]), os.path.join(out, m.group(1) + ".png"))
shutil.rmtree(os.path.join(out, "raw"))
PY
done
xcrun simctl ui "$DEVICE" appearance light
xcrun simctl status_bar "$DEVICE" clear
sips -g pixelWidth -g pixelHeight build/screenshots/light/home.png | tail -2
