#!/bin/bash
# green.sh TEST RUN: exit 0 when TEST passes, and the whole suite with it.
[ -f "$1" ] || { echo "there is no file $1"; exit 1; }
bash -c "$2 \"\$1\"" run "$1" || exit 1
bash -c "$2" && exit 0
echo "$1 passes, but the whole suite does not (above)"; exit 1
