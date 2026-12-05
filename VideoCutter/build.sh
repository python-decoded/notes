#!/bin/sh
set -eu

script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
python="$script_dir/.venv/bin/python"
if [ -x "$script_dir/.venv/Scripts/python.exe" ] && [ ! -x "$python" ]; then
    python="$script_dir/.venv/Scripts/python.exe"
elif [ ! -x "$python" ]; then
    python=python3
fi

exec "$python" "$script_dir/build_desktop.py" "$@"
