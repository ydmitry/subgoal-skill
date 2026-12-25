#!/bin/bash
# red.sh TEST RUN: exit 0 only when the file TEST is there, no older file was changed, and RUN TEST ends with exit 1, which is
# how most test runners say "a test failed". Once the fix is in (flow.js leaves `fixed` beside this script), a pass is fine too.
[ -f "$1" ] || { echo "there is no file $1 yet"; exit 1; }
changed=$(git diff --name-only --diff-filter=a HEAD -- . ":(exclude,literal)$1" ':(exclude)*.pyc') || exit 2
[ -z "$changed" ] || { printf 'only %s may change. Put these back as they were:\n%s\n' "$1" "$changed"; exit 1; }
bash -c "$2 \"\$1\"" run "$1"; code=$?
[ "$code" -eq 1 ] && exit 0
[ "$code" -eq 0 ] && [ -f "$(dirname "$0")/fixed" ] && exit 0
echo "the test has to fail, with exit 1; it ended with exit $code"; exit 1
