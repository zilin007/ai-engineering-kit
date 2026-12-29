#!/bin/sh
set -eu
here=$(CDPATH= cd -P "$(dirname "$0")" && pwd)
cd "$here"
exec sh "$here/kit/.aidev/tools/python.sh" -B -m unittest discover -s tests -v "$@"
