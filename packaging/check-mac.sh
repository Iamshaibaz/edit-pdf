#!/bin/bash
# Runs all tests with the Python and the packages inside a built app: packaging/check-mac.sh "dist/Blue Pencil.app"
set -euo pipefail
APP="$(cd "$1" && pwd)"
cd "$(dirname "$0")/.."
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
codesign --verify --deep --strict "$APP"

needs() { otool -l "$1" 2>/dev/null | awk '$1 == "cmd" { load = $2 ~ /LC_LOAD(_WEAK)?_DYLIB/ } load && $1 == "name" { print $2 }'; }
OUTSIDE="$(find "$APP" -type f \( -perm +111 -o -name "*.so" -o -name "*.dylib" \) | while read -r f; do needs "$f"; done | sort -u \
    | grep -vE '^(/usr/lib/|/System/Library/|@rpath/|@loader_path/|@executable_path/)' || true)"
[ -z "$OUTSIDE" ] || { echo "The app needs files that other Macs don't have:"; echo "$OUTSIDE"; exit 1; }

ditto "$APP" "$WORK/Test.app"
RUN="$(ls "$WORK/Test.app/Contents/MacOS/"*)" INSIDE="$WORK/Test.app/Contents/Resources"
QT="$WORK/Test.app/Contents/lib/python3.13/site-packages/PySide6"
# The window tests press buttons with a part of Qt that the app itself doesn't need.
MACOSX_DEPLOYMENT_TARGET=14.4 uv pip install --quiet --python-version 3.13 --only-binary :all: --no-deps --target "$WORK/qt" \
    --python-platform "$(lipo -archs "$RUN" | sed s/arm64/aarch64/)-apple-darwin" "$(grep -i '^pyside6-essentials' packaging/packages.txt)"
cp "$WORK/qt/PySide6/QtTest.abi3.so" "$QT/"
cp -R "$WORK/qt/PySide6/Qt/lib/QtTest.framework" "$QT/Qt/lib/"
cp -R tests run-tests "$INSIDE/"
PYTHON="$RUN" "$INSIDE/run-tests"
