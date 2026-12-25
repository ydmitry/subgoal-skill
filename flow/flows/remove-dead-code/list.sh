#!/bin/bash
# list.sh LIST FOUND MOST OVER...: runs LIST and keeps its lines in unused.txt beside the run, without line numbers, since those
# move with every removal. Prints the first MOST that are not in OVER. Fails when LIST ends with another exit code than 0 or FOUND.
out="$(dirname "$0")/../unused.txt"
bash -c "$1" > "$out.raw" 2> "$out.err"; code=$?
[ "$code" -eq 0 ] || [ "$code" -eq "$2" ] || { echo "$1: exit $code"; tail -n 20 "$out.raw" "$out.err"; exit 2; }
sed -E 's/:[0-9]+(:[0-9]+)?(:|[[:space:]]|$)/\2/; s/[[:space:]]+$//' "$out.raw" | grep . | sort -u > "$out"
most="$3"; shift 3; printf '%s\n' "$@" | grep . > "$out.over"
grep -vxFf "$out.over" "$out" | head -n "$most"; exit 0
