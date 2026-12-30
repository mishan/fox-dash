#!/bin/sh
# Renders dashboard.html as the panel shows it: 800x480, black and white only.
set -eu
cd "$(dirname "$0")"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
chromium --headless --user-data-dir="$work/profile" --hide-scrollbars --force-device-scale-factor=1 \
  --window-size=800,480 --screenshot="$work/raw.png" "file://$PWD/dashboard.html" 2>"$work/log" || { cat "$work/log" >&2; exit 1; }
magick "$work/raw.png" -threshold 55% -strip -define png:bit-depth=1 -define png:color-type=0 \
  -define png:exclude-chunks=date,time panel.png
magick panel.png -filter point -resize 200% -strip -define png:exclude-chunks=date,time panel-2x.png
