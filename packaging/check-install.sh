#!/bin/bash
# Does what a new user does, on a Mac that is only there for trying things, such as GitHub's: installs the app with the
# one command, opens a PDF with it, installs it once more on top, runs all tests with it and takes it away again.
# Usage: packaging/check-install.sh FOLDER_WITH_THE_DISK_IMAGES
set -euo pipefail
FROM="$(cd "$1" && pwd)"
cd "$(dirname "$0")/.."
APP="/Applications/$(sed -n 's/^NAME="\(.*\)"$/\1/p' install.sh).app"
[ ! -e "$APP" ] || { echo "$APP is here already. This check would replace it, so it stops."; exit 1; }

EDIT_PDF_FROM="$FROM" bash < install.sh
[ -d /Applications/LibreOffice.app ]

/usr/sbin/cupsfilter README.md > "$FROM/sample.pdf" 2>/dev/null
open -a "$APP" "$FROM/sample.pdf"
sleep 20
screencapture -x "$FROM/screen.png" || true
pkill -f "$APP/Contents/MacOS/" || { echo "The app didn't stay open."; exit 1; }
sleep 2

EDIT_PDF_FROM="$FROM" bash < install.sh
packaging/check-mac.sh "$APP"
bash -s -- --uninstall < install.sh
[ ! -e "$APP" ]
