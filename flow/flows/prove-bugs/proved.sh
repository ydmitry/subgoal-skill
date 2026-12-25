#!/bin/bash
# proved.sh TEST RUN STATE: exit 0 when TEST does what it should. open: RUN TEST ends with exit 1, which is how most test runners
# say "a test failed". fixed: it may pass as well. gone: set aside or given up, so nothing is asked of it.
[ "$3" = gone ] && exit 0
[ -f "$1" ] || { echo "there is no file $1, or its patch changed other files too"; exit 1; }
bash -c "$2 \"\$1\"" run "$1"; code=$?
[ "$code" -eq 1 ] && exit 0
[ "$code" -eq 0 ] && [ "$3" = fixed ] && exit 0
echo "the test has to fail, with exit 1; it ended with exit $code"; exit 1
