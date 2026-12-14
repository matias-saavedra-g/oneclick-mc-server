#!/usr/bin/env bash
# One-Click Minecraft Server launcher (Linux / macOS)
# Creates a private Python environment (.venv) on first run, installs the
# TUI dependency and opens the launcher. Extra arguments are passed through,
# e.g. ./run.sh doctor   ./run.sh backup   ./run.sh update
set -euo pipefail

cd "$(dirname "$(readlink -f "$0" 2>/dev/null || echo "$0")")"

VENV=".venv"
REQ="requirements.txt"
STAMP="$VENV/.requirements.sha"

find_python() {
    for candidate in python3.14 python3.13 python3.12 python3.11 python3.10 python3.9 python3 python; do
        if command -v "$candidate" >/dev/null 2>&1 &&
           "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>/dev/null; then
            echo "$candidate"
            return 0
        fi
    done
    return 1
}

if [ ! -x "$VENV/bin/python" ]; then
    if ! PY="$(find_python)"; then
        echo "Python 3.9 or newer is required."
        echo "  Debian/Ubuntu: sudo apt install python3 python3-venv"
        echo "  Fedora:        sudo dnf install python3"
        echo "  Arch:          sudo pacman -S python"
        echo "  macOS:         brew install python  (or https://www.python.org/downloads/)"
        exit 1
    fi
    echo "Creating Python environment with $("$PY" --version)..."
    if ! "$PY" -m venv "$VENV"; then
        rm -rf "$VENV"
        echo "Could not create a virtual environment."
        echo "  Debian/Ubuntu: sudo apt install python3-venv"
        exit 1
    fi
fi

hash_req() {
    if command -v sha256sum >/dev/null 2>&1; then sha256sum "$REQ" | cut -d' ' -f1
    else shasum -a 256 "$REQ" | cut -d' ' -f1; fi
}

if [ ! -f "$STAMP" ] || [ "$(cat "$STAMP")" != "$(hash_req)" ]; then
    echo "Installing launcher dependencies..."
    "$VENV/bin/python" -m pip install --disable-pip-version-check -q --upgrade pip
    "$VENV/bin/python" -m pip install --disable-pip-version-check -q -r "$REQ"
    hash_req > "$STAMP"
fi

exec "$VENV/bin/python" -m mc_launcher "$@"
