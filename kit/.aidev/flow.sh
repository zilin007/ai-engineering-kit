#!/bin/sh
set -eu
here=$(CDPATH= cd -P "$(dirname "$0")" && pwd)
exec sh "$here/tools/python.sh" -B "$here/flow.py" "$@"
