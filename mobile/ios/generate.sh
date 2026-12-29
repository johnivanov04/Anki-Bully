#!/bin/sh
# Generates AnkiBully.xcodeproj (plus Info.plists and entitlements) from project.yml.
# ANKIBULLY_BUNDLE_PREFIX: reverse-DNS prefix for the bundle identifiers, App Group and
# Keychain group (default: the development placeholder dev.ankibully).
set -eu
cd "$(dirname "$0")"
: "${ANKIBULLY_BUNDLE_PREFIX:=dev.ankibully}"
case "$ANKIBULLY_BUNDLE_PREFIX" in
  *[!A-Za-z0-9.-]* | "" | .* | *. ) echo "invalid ANKIBULLY_BUNDLE_PREFIX" >&2; exit 2 ;;
esac
export ANKIBULLY_BUNDLE_PREFIX
exec xcodegen generate --spec project.yml
