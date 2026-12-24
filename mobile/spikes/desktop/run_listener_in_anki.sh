#!/bin/sh
# Phase 6B: run the listener inside an isolated, headless Anki and connect an outside client.
#
#   sh run_listener_in_anki.sh <python with aqt> <site-packages> <output folder> <client command>
#
# The client command gets the pairing URI as its last argument, e.g. the Swift CLI:
#   ".../companion-cli" -> runs "companion-cli <uri>"; extra args go before it.
set -u
PY=$1; SITE=$2; OUT=$3; shift 3
HERE=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$OUT"
BASE=$OUT/base  # Anki's data folder: the isolation guard creates it and refuses one it didn't
QT_QPA_PLATFORM=offscreen "$PY" "$HERE/run_listener_in_anki.py" "$SITE" "$BASE" > "$OUT/anki.log" 2>&1 &
ANKI=$!
i=0
while [ ! -s "$BASE/offer.txt" ] && [ $i -lt 120 ]; do sleep 1; i=$((i + 1)); done
if [ -s "$BASE/offer.txt" ]; then
    "$@" "$(cat "$BASE/offer.txt")" > "$OUT/client.log" 2>&1
    echo "client exit $?"
else
    echo "no offer after 120 s"
fi
[ -d "$BASE" ] && touch "$BASE/client.done"
wait $ANKI
grep "\[listener\]" "$OUT/anki.log"
