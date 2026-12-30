#!/bin/sh
# Turn the chosen concept into the app icon: a 1024 x 1024 opaque PNG in an asset catalogue
# (iOS 17+ needs only this one size), and point the app target at it. Run after choosing:
#   branding/make_icon.sh a-glare | b-megaphone | c-timeout
set -eu
cd "$(dirname "$0")/.."
concept="${1:?usage: branding/make_icon.sh <concept>}"
svg="branding/concepts/$concept.svg"
[ -f "$svg" ] || { echo "no such concept: $svg" >&2; exit 2; }
set_dir="Resources/Assets.xcassets/AppIcon.appiconset"
mkdir -p "$set_dir"
printf '{ "info" : { "author" : "xcode", "version" : 1 } }\n' > Resources/Assets.xcassets/Contents.json
rsvg-convert -w 1024 -h 1024 -b '#FFFFFF' "$svg" -o "$set_dir/AppIcon.png.tmp"
# App Store icons must have no alpha channel.
python3 - "$set_dir/AppIcon.png.tmp" "$set_dir/AppIcon-1024.png" <<'PY'
import sys
from PIL import Image
Image.open(sys.argv[1]).convert("RGB").save(sys.argv[2], optimize=True)
PY
rm "$set_dir/AppIcon.png.tmp"
cat > "$set_dir/Contents.json" <<'JSON'
{
  "images" : [
    { "filename" : "AppIcon-1024.png", "idiom" : "universal", "platform" : "ios", "size" : "1024x1024" }
  ],
  "info" : { "author" : "xcode", "version" : 1 }
}
JSON
# Point the app target at the icon and include the catalogue (idempotent).
python3 - <<'PY'
p = "project.yml"; s = open(p).read()
s = s.replace('ASSETCATALOG_COMPILER_APPICON_NAME: ""', "ASSETCATALOG_COMPILER_APPICON_NAME: AppIcon")
entry = "      - path: Resources/Assets.xcassets\n"
if entry not in s:
    s = s.replace("      - path: Resources/PrivacyInfo.xcprivacy\n", entry + "      - path: Resources/PrivacyInfo.xcprivacy\n", 1)
open(p, "w").write(s)
PY
echo "icon: $set_dir/AppIcon-1024.png ($concept); regenerate the project with ./generate.sh"
