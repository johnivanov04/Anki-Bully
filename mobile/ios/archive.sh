#!/bin/sh
# Release archive of the iPhone app, from a clean build, with checks and a manifest.
#
#   ANKIBULLY_TEAM_ID=<team id> mobile/ios/archive.sh <build number> [--export]
#
# - Uses the permanent prefix com.johnivanov.ankibully (override: ANKIBULLY_BUNDLE_PREFIX).
# - The team ID comes from the environment and is never written to the repository.
# - Refuses a dirty working tree, so an archive always matches a commit.
# - Checks both bundles' entitlements, the icon, the export-compliance key, that strict
#   focus is compiled out and that no debug-only code is inside, and records
#   the commit, Xcode version and SHA-256 of the unsigned executables in
#   build/archive/<name>/MANIFEST.txt.
# - --export also runs `xcodebuild -exportArchive` with ExportOptions.plist (App Store
#   Connect, export to a local .ipa, no upload). That needs an Apple Distribution
#   certificate and Family Controls (Distribution) on both identifiers.
# Nothing here uploads anything.
set -eu
cd "$(dirname "$0")"
build="${1:?usage: ANKIBULLY_TEAM_ID=<team> archive.sh <build number> [--export]}"
case "$build" in *[!0-9]* | "") echo "build number must be digits" >&2; exit 2 ;; esac
team="${ANKIBULLY_TEAM_ID:?set ANKIBULLY_TEAM_ID (never committed)}"
export ANKIBULLY_BUNDLE_PREFIX="${ANKIBULLY_BUNDLE_PREFIX:-com.johnivanov.ankibully}"

if [ -n "$(git status --porcelain -- . ../../.gitignore)" ]; then
  echo "mobile/ios has uncommitted changes; commit first so the archive matches a commit" >&2
  [ "${ANKIBULLY_ALLOW_DIRTY:-}" = 1 ] || exit 1
fi
commit=$(git rev-parse --short HEAD)
version=$(sed -n 's/^ *MARKETING_VERSION: "\(.*\)"$/\1/p' project.yml)
name="AnkiBully-$version-$build"
out="build/archive/$name"
rm -rf "$out" build/archive-dd
mkdir -p "$out"

./generate.sh >/dev/null
xcodebuild -project AnkiBully.xcodeproj -scheme AnkiBully -configuration Release \
  -destination generic/platform=iOS -derivedDataPath build/archive-dd \
  -archivePath "$out/$name.xcarchive" \
  DEVELOPMENT_TEAM="$team" CURRENT_PROJECT_VERSION="$build" -allowProvisioningUpdates \
  clean archive >"$out/xcodebuild.log" 2>&1 || { echo "archive failed: $out/xcodebuild.log" >&2; exit 1; }

app="$out/$name.xcarchive/Products/Applications/AnkiBully.app"
ext="$app/PlugIns/AnkiBullyMonitor.appex"
fail=0
for bundle in "$app" "$ext"; do
  ents=$(codesign -d --entitlements :- "$bundle" 2>/dev/null)
  for key in com.apple.developer.family-controls "group.$ANKIBULLY_BUNDLE_PREFIX.companion" \
             "$ANKIBULLY_BUNDLE_PREFIX.companion.shared"; do
    printf '%s' "$ents" | grep -q "$key" || { echo "missing in $(basename "$bundle"): $key" >&2; fail=1; }
  done
done
for bin in "$app/AnkiBully" "$ext/AnkiBullyMonitor"; do
  if strings -a "$bin" | grep -qE "Fake[A-Z]|fromLaunchArguments|-demo"; then
    echo "debug-only code in $(basename "$bin")" >&2; fail=1
  fi
done
icon=$(/usr/libexec/PlistBuddy -c "Print :CFBundleIcons:CFBundlePrimaryIcon:CFBundleIconName" "$app/Info.plist" 2>/dev/null || true)
[ -n "$icon" ] || { echo "no app icon (App Store Connect rejects uploads without one; branding/make_icon.sh)" >&2; fail=1; }
enc=$(/usr/libexec/PlistBuddy -c "Print :ITSAppUsesNonExemptEncryption" "$app/Info.plist" 2>/dev/null || echo unset)
[ "$enc" = false ] || { echo "ITSAppUsesNonExemptEncryption is $enc, expected false (release/APP-STORE.md §4)" >&2; fail=1; }
# Strict focus (app blocking) stays out of the beta: Shared/Core/Features.swift.
# swiftc receives -DANKIBULLY_STRICT_FOCUS; the name appears in the log only then (checked).
if grep -q "ANKIBULLY_STRICT_FOCUS" "$out/xcodebuild.log"; then
  strict=on
  [ "${ANKIBULLY_ALLOW_STRICT_FOCUS:-}" = 1 ] || { echo "strict focus is compiled in; not allowed in this beta" >&2; fail=1; }
else
  strict=off
fi

# SHA-256 of the executables without their signatures (signatures carry timestamps).
digest() { tmp=$(mktemp); cp "$1" "$tmp"; codesign --remove-signature "$tmp" 2>/dev/null; shasum -a 256 "$tmp" | cut -d' ' -f1; rm -f "$tmp"; }
{
  echo "archive:   $name"
  echo "commit:    $commit"
  echo "prefix:    $ANKIBULLY_BUNDLE_PREFIX"
  echo "version:   $version ($build)"
  echo "xcode:     $(xcodebuild -version | tr '\n' ' ')"
  echo "sdk:       $(xcrun --sdk iphoneos --show-sdk-version)"
  echo "icon:      ${icon:-none}"
  echo "ITSAppUsesNonExemptEncryption: $enc"
  echo "strict focus: $strict"
  echo "sha256 AnkiBully (unsigned):        $(digest "$app/AnkiBully")"
  echo "sha256 AnkiBullyMonitor (unsigned): $(digest "$ext/AnkiBullyMonitor")"
  echo "signed by: $(codesign -dvv "$app" 2>&1 | sed -n 's/^Authority=\(.*\)/\1/p' | head -1 | sed 's/ (.*)/ (…)/')"
} > "$out/MANIFEST.txt"
cat "$out/MANIFEST.txt"
[ "$fail" = 0 ] || { echo "archive checks failed" >&2; exit 1; }

if [ "${2:-}" = "--export" ]; then
  sed "s/__TEAM_ID__/$team/" ExportOptions.plist > "$out/ExportOptions.plist"
  xcodebuild -exportArchive -archivePath "$out/$name.xcarchive" -exportPath "$out/export" \
    -exportOptionsPlist "$out/ExportOptions.plist" -allowProvisioningUpdates \
    >"$out/export.log" 2>&1 || { echo "export failed: $out/export.log" >&2; exit 1; }
  rm "$out/ExportOptions.plist"
  ls -l "$out/export"
  # Family Controls (Distribution) must be granted to both identifiers
  # (ENTITLEMENT-REQUEST.md §4): read each embedded profile in the exported .ipa.
  ipa=$(ls "$out/export"/*.ipa | head -1)
  unz=$(mktemp -d); unzip -q "$ipa" -d "$unz"
  for bundle in "$unz/Payload/AnkiBully.app" "$unz/Payload/AnkiBully.app/PlugIns/AnkiBullyMonitor.appex"; do
    if security cms -D -i "$bundle/embedded.mobileprovision" 2>/dev/null | grep -q com.apple.developer.family-controls; then
      echo "family-controls (distribution profile): $(basename "$bundle") ok"
    else
      echo "family-controls missing from $(basename "$bundle")'s distribution profile" >&2; fail=1
    fi
  done
  rm -rf "$unz"
  [ "$fail" = 0 ] || { echo "export checks failed" >&2; exit 1; }
fi
