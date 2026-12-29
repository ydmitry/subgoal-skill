#!/bin/bash
# fits.sh PATCH TEST: runs TEST with PATCH in, in a copy of the files, so that nothing stays behind when it is killed. The copy has no
# .git, and shares the linked folders (--link). With no PATCH it tries the files as they are. Exit 0: TEST passes; 1: it fails; 3: PATCH does not apply.
up="$(cd "$(dirname "$0")/.." && pwd -P)"; copy=$(mktemp -d "$up/fits.XXXXXX") || exit 2
trap 'rm -rf -- "$copy"' EXIT
cp -RP ./. "$copy/" && rm -rf -- "$copy/.git" && cd "$copy" || exit 2
[ -z "$1" ] || GIT_CEILING_DIRECTORIES="$up" git apply --whitespace=nowarn "$1" || exit 3
PYTHONDONTWRITEBYTECODE=1 bash -c "$2" || exit 1
