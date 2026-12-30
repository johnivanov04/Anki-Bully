#!/bin/sh
# Accessibility audit of every screen (demo scenes, Simulator only): light and dark,
# default and largest text. Results: build/audit/<variant>.xcresult (screenshots inside).
set -eu
cd "$(dirname "$0")/.."
DEVICE="${AUDIT_DEVICE:-iPhone 17 Pro}"
./generate.sh >/dev/null
xcrun simctl boot "$DEVICE" 2>/dev/null || true
status=0
for appearance in light dark; do
  xcrun simctl ui "$DEVICE" appearance "$appearance"
  for text in 0 1; do
    name="$appearance-$([ "$text" = 1 ] && echo largest || echo default)"
    rm -rf "build/audit/$name.xcresult"
    if TEST_RUNNER_ANKIBULLY_LARGEST_TEXT=$text xcodebuild -project AnkiBully.xcodeproj \
        -scheme AnkiBullyAudit -destination "platform=iOS Simulator,name=$DEVICE" \
        -resultBundlePath "build/audit/$name.xcresult" test >"build/audit-$name.log" 2>&1; then
      echo "PASS $name"
    else
      echo "FAIL $name (build/audit-$name.log)"; status=1
    fi
  done
done
xcrun simctl ui "$DEVICE" appearance light
exit $status
