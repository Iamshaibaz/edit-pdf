#!/bin/bash
# Builds the Mac app with everything it needs inside, and packs it for a release.
# Usage: packaging/build-mac.sh [arm64|x86_64]
# Needs uv (https://docs.astral.sh/uv) and Apple's command line tools (xcode-select --install).
set -euo pipefail
cd "$(dirname "$0")/.."
NAME="Blue Pencil" ID="io.github.iamshaibaz.edit-pdf" PYTHON="3.13.13" MACOS="14.4"
ARCH="${1:-$(uname -m)}" VERSION="$(cat VERSION)" OUT="$PWD/dist"
[ "$ARCH" = arm64 ] && KIND=aarch64 || KIND="$ARCH"
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
FAT="$WORK/fat" APP="$WORK/$NAME.app"
export MACOSX_DEPLOYMENT_TARGET="$MACOS"   # uv picks the packages for this system, too
say() { printf '\n==> %s\n' "$1"; }

say "Python $PYTHON and the packages, for $ARCH"
uv python install --quiet --no-bin --install-dir "$WORK/python" "cpython-$PYTHON-macos-$KIND-none"
mkdir -p "$FAT"
cp -R "$WORK/python/cpython-$PYTHON-macos-$KIND-none/lib" "$FAT/lib"
uv pip install --quiet --python-version "${PYTHON%.*}" --python-platform "$KIND-apple-darwin" --only-binary :all: --no-deps \
    --target "$FAT/lib/python3.13/site-packages" -r packaging/packages.txt

say "Leaving out what isn't used"
uv run --quiet --no-project --python "$PYTHON" python packaging/slim.py "$FAT"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
ditto --arch "$ARCH" "$FAT/lib" "$APP/Contents/lib"
[ "$ARCH" = arm64 ] && OTHER=x86_64 || OTHER=arm64
find "$APP" -name "v8_context_snapshot.$OTHER.bin" -delete

say "The app itself"
RES="$APP/Contents/Resources"
cp -R editpdf.py VERSION LICENSE THIRD-PARTY.md licences core ui "$RES/"
mkdir "$RES/icon" "$RES/tessdata"
cp icon/edit-pdf.icns "$RES/"
cp icon/edit-pdf.png "$RES/icon/"
packaging/ocr-languages.sh "$RES/tessdata"
find "$APP" -name __pycache__ -prune -exec rm -rf {} +
uv run --quiet --no-project --python "$PYTHON" python -m compileall -q -j 0 --invalidation-mode unchecked-hash "$APP/Contents/lib/python3.13" "$RES" || true
install_name_tool -id @rpath/libpython3.13.dylib "$APP/Contents/lib/libpython3.13.dylib" 2>/dev/null
cc -O2 -Wall -Werror -arch "$ARCH" -o "$APP/Contents/MacOS/$NAME" packaging/launcher.c \
    -L"$APP/Contents/lib" -lpython3.13 -Wl,-rpath,@executable_path/../lib
sed -e "s/@NAME@/$NAME/g" -e "s/@ID@/$ID/g" -e "s/@VERSION@/$VERSION/g" -e "s/@MACOS@/$MACOS/g" packaging/Info.plist > "$APP/Contents/Info.plist"
plutil -lint -s "$APP/Contents/Info.plist"

say "Signing"   # by nobody in particular, which Apple's processors ask for at least
xattr -cr "$APP"
codesign --force --deep --timestamp=none --sign - "$APP"
codesign --verify --deep --strict "$APP"

say "Packing"
mkdir -p "$OUT"
[ "$ARCH" = arm64 ] && KIND=Apple-silicon || KIND=Intel
FILE="$OUT/${NAME// /-}-$KIND"
rm -rf "$FILE.dmg" "${OUT:?}/$NAME.app"
mkdir "$WORK/disk"
ditto "$APP" "$WORK/disk/$NAME.app"
ln -s /Applications "$WORK/disk/Applications"
tries=0
until hdiutil create -ov -volname "$NAME" -srcfolder "$WORK/disk" -fs HFS+ -format ULMO "$FILE.dmg"; do  # GitHub's Macs fail at this now and then
  [ $((tries += 1)) -lt 3 ] || exit 1
  sleep 10
done
ditto "$APP" "$OUT/$NAME.app"
du -sh "$OUT/$NAME.app" "$FILE.dmg"
