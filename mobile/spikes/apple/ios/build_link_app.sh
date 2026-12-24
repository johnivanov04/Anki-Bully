#!/bin/sh
# Build, sign and (optionally) install the iOS link spike without an Xcode project.
#
#   SPIKE_TEAM_ID=ABCDE12345 \
#   SPIKE_SIGN_IDENTITY="Apple Development: ..." \
#   SPIKE_PROFILE=/path/to/wildcard-development.mobileprovision \
#   SPIKE_DEVICE=<devicectl identifier>   # optional: install too
#   sh build_link_app.sh <output dir>
#
# Needs only a development profile that covers the bundle id (a wildcard team
# profile does: the app uses no special capabilities). Nothing is uploaded.
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
OUT=${1:?output directory}
BUNDLE_ID=${SPIKE_BUNDLE_ID:-dev.ankibully.spike.link}
APP="$OUT/LinkSpike.app"
SDK=$(xcrun --sdk iphoneos --show-sdk-path)

rm -rf "$APP" && mkdir -p "$APP"
xcrun --sdk iphoneos swiftc -O -parse-as-library -target arm64-apple-ios17.0 -sdk "$SDK" \
    "$HERE/../Shared/CompanionLink.swift" "$HERE/../Shared/InteropScript.swift" \
    "$HERE/LinkSpikeApp.swift" -o "$APP/LinkSpike"

cat > "$APP/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleIdentifier</key><string>$BUNDLE_ID</string>
  <key>CFBundleExecutable</key><string>LinkSpike</string>
  <key>CFBundleName</key><string>AB Link Spike</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>0.0.1</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>CFBundleSupportedPlatforms</key><array><string>iPhoneOS</string></array>
  <key>MinimumOSVersion</key><string>17.0</string>
  <key>UIDeviceFamily</key><array><integer>1</integer></array>
  <key>LSRequiresIPhoneOS</key><true/>
  <key>UILaunchScreen</key><dict/>
  <key>NSLocalNetworkUsageDescription</key>
  <string>Development spike: connects to the Anki Bully test server on this network.</string>
</dict></plist>
EOF

cp "${SPIKE_PROFILE:?development profile}" "$APP/embedded.mobileprovision"
cat > "$OUT/entitlements.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>application-identifier</key><string>${SPIKE_TEAM_ID:?team id}.$BUNDLE_ID</string>
  <key>com.apple.developer.team-identifier</key><string>$SPIKE_TEAM_ID</string>
  <key>get-task-allow</key><true/>
</dict></plist>
EOF
codesign --force --sign "${SPIKE_SIGN_IDENTITY:?signing identity}" \
    --entitlements "$OUT/entitlements.plist" "$APP"
codesign --verify --verbose=1 "$APP"

if [ -n "${SPIKE_DEVICE:-}" ]; then
    xcrun devicectl device install app --device "$SPIKE_DEVICE" "$APP"
fi
