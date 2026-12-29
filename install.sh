#!/bin/sh
set -eu
here=$(CDPATH= cd -P "$(dirname "$0")" && pwd)
exec sh "$here/kit/.aidev/tools/python.sh" -B "$here/install.py" "$@"
