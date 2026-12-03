#!/bin/sh
set -eu
lab=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
venv="$lab/.cache/plots"
if [ ! -x "$venv/bin/python" ]; then python3 -m venv "$venv"; fi
if ! "$venv/bin/python" -c 'import matplotlib; assert matplotlib.__version__ == "3.9.4"' >/dev/null 2>&1; then
  "$venv/bin/python" -m pip --disable-pip-version-check install --cache-dir "$lab/.cache/pip" matplotlib==3.9.4
fi
export MPLCONFIGDIR="$lab/.cache/matplotlib"
exec "$venv/bin/python" "$lab/charts.py" "$@"
