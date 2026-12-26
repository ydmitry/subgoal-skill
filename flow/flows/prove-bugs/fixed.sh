#!/bin/bash
# fixed.sh TEST RUN DIR [OTHER...]: exit 0 when TEST passes and so does the whole suite. DIR: the folder of the tests, where nothing
# may change ('' when the code is in it too); files that git ignores do not count. OTHER: the tests of bugs that are still open.
# They fail and are meant to, so the suite runs in a copy of the files without them. The copy shares the linked folders (--link).
[ -f "$1" ] || { echo "there is no file $1"; exit 1; }
test=$1 run=$2 dir=$3; shift 3
if [ -n "$dir" ]; then
  changed=$(git status --porcelain -uall -- "$dir") || exit 2
  [ -z "$changed" ] || { printf 'nothing in %s may change; put this back:\n%s\n' "$dir" "$changed"; exit 1; }
fi
bash -c "$run \"\$1\"" run "$test" || exit 1
copy=$(mktemp -d "$(cd "$(dirname "$0")/.." && pwd -P)/suite.XXXXXX") || exit 2
trap 'rm -rf -- "$copy"' EXIT
cp -RP ./. "$copy/" && cd "$copy" || exit 2
for t; do rm -f -- "$t"; done
bash -c "$run" && exit 0
echo "$test passes, but a test of the suite that passed before the fix fails now (above)"; exit 1
