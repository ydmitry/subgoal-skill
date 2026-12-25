#!/bin/bash
# leaves.sh: run after the tests, before any work. Prints the files they made or changed that git does not ignore; exit 1 if any.
# They would end up in every agent's patch, and the patches would collide. Linked folders (--link) are symbolic links: not meant.
{ git ls-files --others --exclude-standard; git diff --name-only; } | while IFS= read -r f; do [ -L "$f" ] || echo "$f"; done | grep . && exit 1
exit 0
