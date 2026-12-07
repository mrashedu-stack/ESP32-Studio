#!/usr/bin/env bash
# macOS / Linux launcher. Real boards appear as /dev/ttyUSB* or /dev/cu.usbserial-*
# (on Linux add yourself to the 'dialout' group once: sudo usermod -aG dialout $USER, then log in again).
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  python3 -m venv .venv && .venv/bin/python -m pip install -q --upgrade pip && .venv/bin/python -m pip install -q -r requirements.txt || exit 1
fi
exec .venv/bin/python server/app.py "$@"
