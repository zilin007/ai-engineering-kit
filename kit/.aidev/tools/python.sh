#!/bin/sh
set -eu
export PYTHONUTF8=1
for python in python3 python; do
    if command -v "$python" >/dev/null 2>&1 &&
        "$python" -c 'import sys; sys.exit(sys.version_info < (3, 10))' >/dev/null 2>&1; then
        exec "$python" -X utf8 "$@"
    fi
done
echo 'Python 3.10+ is required. Check PATH or activate a virtual environment.' >&2
exit 127
