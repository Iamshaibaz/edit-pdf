#!/usr/bin/env bash
# Installs Blue Pencil on macOS or Linux in one step, with everything its tools need.
#
#   curl -fsSL https://raw.githubusercontent.com/Iamshaibaz/edit-pdf/main/install.sh | bash
#
# Options: run it with --help.
set -euo pipefail

NAME="Blue Pencil"
REPO="Iamshaibaz/edit-pdf"
URL="https://github.com/$REPO"
AGAIN="curl -fsSL https://raw.githubusercontent.com/$REPO/main/install.sh | bash"
UV="0.11.15" PYTHON="3.13.13"

say()  { printf '%s\n' "$*"; }
step() { printf '\n==> %s\n' "$*"; }
die()  { printf 'Error: %s\n' "$*" >&2; exit 1; }
short() { case "$1" in "$HOME"/*) printf '~%s' "${1#"$HOME"}" ;; *) printf '%s' "$1" ;; esac; }  # ~ for the home folder

usage() {
  cat <<EOF
Installs $NAME, or updates it, with everything its tools need.

  $AGAIN

macOS: the app, and LibreOffice for Office files if it's missing. No password needed.
Linux: the app for you alone, and LibreOffice, Ghostscript and a few libraries from your distribution.

Options (put them after "bash -s --", such as "| bash -s -- --uninstall"):
  --uninstall   remove $NAME
  --no-deps     leave out LibreOffice, and on Linux the packages from your distribution
  --ref NAME    Linux only: install this tag or branch instead of the latest release
EOF
}

fetch() {  # fetch URL FILE [show]
  if command -v curl >/dev/null 2>&1; then
    if [ "${3:-}" = show ] && [ -t 2 ]; then curl -fL --retry 3 --progress-bar -o "$2" "$1"
    else curl -fsSL --retry 3 -o "$2" "$1"; fi
  elif command -v wget >/dev/null 2>&1; then wget -q -O "$2" "$1"
  else die "neither curl nor wget is installed."; fi && [ -s "$2" ]  # with --retry, the curl of macOS 27 calls a failure a success
}

sum() {  # the SHA-256 checksum of a file
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1"; else shasum -a 256 "$1"; fi | cut -d ' ' -f 1
}

# ------------------------------------------------------------------ macOS
DISK=""  # where a disk image is open right now
close_disk() {
  [ -n "$DISK" ] || return 0
  hdiutil detach -quiet "$DISK" 2>/dev/null || { sleep 2; hdiutil detach -quiet -force "$DISK" || true; }
  DISK=""
}

copy_app() {  # copy_app DISK_IMAGE APP: out of the disk image, into the folder for apps
  local app="${APPS:?}/${2:?}.app" new="${APPS:?}/.${2:?}.new" old="${APPS:?}/.${2:?}.old"
  rm -rf "${new:?}" "${old:?}"* 2>/dev/null || true
  old="$old.$$"   # a new name each time: what belongs to another account can be moved, but not removed
  mkdir -p "$TMP/disk"
  hdiutil attach -quiet -nobrowse -readonly -noautoopen -mountpoint "$TMP/disk" "$1" </dev/null || return 1
  DISK="$TMP/disk"
  NEW="$new"
  if ! ditto "$DISK/$2.app" "$new" || ! codesign --verify --deep --strict "$new"; then
    rm -rf "${new:?}"
    close_disk
    return 1
  fi
  close_disk
  [ ! -e "$app" ] || mv "$app" "$old" || return 1  # the old version stays until the new one is complete
  mv "$new" "$app" || { [ ! -e "$old" ] || mv "$old" "$app"; return 1; }
  NEW=""
  rm -rf "${old:?}" 2>/dev/null || true
}

libreoffice_there() { [ -d /Applications/LibreOffice.app ] || [ -d "$HOME/Applications/LibreOffice.app" ]; }

get_libreoffice() {  # from its makers, checked against their checksum and signature
  local from=https://download.documentfoundation.org/libreoffice/stable version file right tries=0
  version="$(curl -fsSL --retry 3 "$from/" | grep -oE 'href="[0-9]+(\.[0-9]+)+/"' | tr -d 'href="/' \
    | sort -t . -k 1,1n -k 2,2n -k 3,3n | tail -n 1)" || return 1
  [ -n "$version" ] || return 1
  if [ "$ARCH" = arm64 ]; then file="mac/aarch64/LibreOffice_${version}_MacOS_aarch64.dmg"
  else file="mac/x86_64/LibreOffice_${version}_MacOS_x86-64.dmg"; fi
  say "LibreOffice $version, about 300 MB"
  right="$(curl -fsSL --retry 3 "$from/$version/$file.sha256" | cut -d ' ' -f 1)" && [ -n "$right" ] || return 1
  # Each time, another of their many servers may answer, and now and then one of them has a wrong file.
  until fetch "$from/$version/$file" "$TMP/office.dmg" show && [ "$(sum "$TMP/office.dmg")" = "$right" ]; do
    [ $((tries += 1)) -lt 3 ] || return 1
    say "That download was wrong or incomplete. Trying again."
  done
  copy_app "$TMP/office.dmg" LibreOffice || return 1
  # 7P5S3ZLCN7 is The Document Foundation, which makes LibreOffice
  if ! codesign --verify --strict -R='anchor apple generic and certificate leaf[subject.OU] = "7P5S3ZLCN7"' "$APPS/LibreOffice.app"; then
    rm -rf "${APPS:?}/LibreOffice.app"
    return 1
  fi
}

quit_first() {
  ! pgrep -qf "$APPS/$NAME.app/Contents/MacOS/" || die "$NAME is open. Quit it, then run this again."
}

install_mac() {
  local file place
  ARCH="$(uname -m)"
  [ "$(sysctl -n hw.optional.arm64 2>/dev/null || echo 0)" != 1 ] || ARCH=arm64  # also in a Terminal that runs with Rosetta
  APPS=/Applications
  [ -w "$APPS" ] || APPS="$HOME/Applications"
  for place in /Applications "$HOME/Applications"; do  # an update goes where the app already is
    [ ! -d "$place/$NAME.app" ] || APPS="$place"
  done

  if [ "$UNINSTALL" = true ]; then
    step "Removing $NAME"
    quit_first
    rm -rf "${APPS:?}/${NAME:?}.app" "${HOME:?}/Library/Caches/edit-pdf"
    say "$NAME is removed. Your saved signatures are still in ~/Library/Application Support/edit-pdf."
    ! libreoffice_there || say "LibreOffice is still in Applications."
    return
  fi

  case "$(sw_vers -productVersion)" in 1[0-3].*|14.[0-3]|14.[0-3].*)
    die "$NAME needs macOS 14.4 (Sonoma) or newer. This Mac has macOS $(sw_vers -productVersion)." ;; esac
  mkdir -p "$APPS"
  [ -w "$APPS" ] || die "your account can't write to $APPS."
  quit_first

  step "Installing $NAME"
  if [ "$ARCH" = arm64 ]; then file="${NAME// /-}-Apple-silicon.dmg"; else file="${NAME// /-}-Intel.dmg"; fi
  if [ -n "${EDIT_PDF_FROM:-}" ]; then  # a folder with the disk images, to try them before a release
    cp "$EDIT_PDF_FROM/$file" "$TMP/app.dmg"
  else
    fetch "$URL/releases/latest/download/$file" "$TMP/app.dmg" show || die "couldn't download $file. Check your connection and try again."
    fetch "$URL/releases/latest/download/SHA256SUMS" "$TMP/sums" || die "couldn't download the checksums. Try again in a while."
    [ "$(sum "$TMP/app.dmg")" = "$(awk -v f="$file" '$2 == f { print $1 }' "$TMP/sums")" ] \
      || die "the download is damaged, so nothing was installed. Try again."
  fi
  copy_app "$TMP/app.dmg" "$NAME" || die "the app couldn't be copied to $APPS."
  rm -f "$TMP/app.dmg"
  /System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f "$APPS/$NAME.app" || true

  if [ "$DEPS" = true ] && ! libreoffice_there; then
    step "Installing LibreOffice, which reads Word, Excel and PowerPoint files"
    get_libreoffice || say "LibreOffice couldn't be installed, so Office files can't be converted yet. Everything else works.
Get LibreOffice from https://www.libreoffice.org, or run this command again later."
  fi

  step "Done"
  say "$NAME is in $(short "$APPS"). Open it there, or with: open -a \"$NAME\""
  say "To update it, run the same command again. To remove it: … | bash -s -- --uninstall"
}

# ------------------------------------------------------------------ Linux
as_root() {  # if it can't, it prints the command for somebody who may run it
  if [ "$(id -u)" -eq 0 ]; then "$@" && return
  elif command -v sudo >/dev/null 2>&1; then sudo "$@" && return; fi
  printf "This didn't work:"
  printf ' %q' "$@"
  echo
  return 1
}

# What Qt asks the system for. Fedora and openSUSE can install by these names, whatever their packages are called.
QT_NEEDS="libEGL.so.1 libGL.so.1 libICE.so.6 libSM.so.6 libX11-xcb.so.1 libXcomposite.so.1 libXdamage.so.1 libXfixes.so.3
  libXrandr.so.2 libXtst.so.6 libasound.so.2 libbrotlidec.so.1 libdbus-1.so.3 libfontconfig.so.1 libgbm.so.1 libglib-2.0.so.0
  libgssapi_krb5.so.2 liblcms2.so.2 libminizip.so.1 libnss3.so libopus.so.0 libsnappy.so.1 libwayland-client.so.0
  libwayland-cursor.so.0 libwayland-egl.so.1 libwebp.so.7 libwebpdemux.so.2 libwebpmux.so.3 libxcb-cursor.so.0 libxcb-dri3.so.0
  libxcb-glx.so.0 libxcb-icccm.so.4 libxcb-image.so.0 libxcb-keysyms.so.1 libxcb-randr.so.0 libxcb-render-util.so.0
  libxcb-shape.so.0 libxcb-sync.so.1 libxcb-util.so.1 libxcb-xfixes.so.0 libxcb-xkb.so.1 libxkbcommon-x11.so.0 libxkbfile.so.1"

packages() {  # LibreOffice, Ghostscript, scanning and fonts, then what Qt needs from the system
  local id="" like="" name needs=() office="libreoffice-writer libreoffice-calc libreoffice-impress libreoffice-draw"
  if [ -r /etc/os-release ]; then
    # shellcheck disable=SC1091
    id="$(. /etc/os-release && printf '%s' "${ID:-}")"
    # shellcheck disable=SC1091
    like="$(. /etc/os-release && printf '%s' "${ID_LIKE:-}")"
  fi
  for name in $QT_NEEDS; do needs+=("$name()(64bit)"); done
  # shellcheck disable=SC2086  # $office is meant to split into words
  case " $id $like " in
    *" debian "*|*" ubuntu "*)
      as_root env DEBIAN_FRONTEND=noninteractive apt-get update -q
      needs=()
      for name in libasound2 libglib2.0-0 libminizip1; do  # newer releases add t64 to these names
        if apt-cache show "${name}t64" >/dev/null 2>&1; then needs+=("${name}t64"); else needs+=("$name"); fi
      done
      # It waits for up to five minutes if the computer is just installing its own updates.
      as_root env DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends -o DPkg::Lock::Timeout=300 \
        ca-certificates $office ghostscript sane-utils \
        fontconfig fonts-liberation fonts-crosextra-carlito fonts-crosextra-caladea fonts-noto-core \
        fonts-droid-fallback fonts-nanum \
        libegl1 libgl1 libgbm1 libdbus-1-3 libfontconfig1 libgssapi-krb5-2 libice6 liblcms2-2 libnss3 libopus0 libsm6 libsnappy1v5 \
        libwayland-client0 libwayland-cursor0 libwayland-egl1 libwebp7 libwebpdemux2 libwebpmux3 libx11-xcb1 libxcb-cursor0 \
        libxcb-dri3-0 libxcb-glx0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-randr0 libxcb-render-util0 libxcb-shape0 \
        libxcb-sync1 libxcb-xfixes0 libxcb-xkb1 libxcomposite1 libxdamage1 libxfixes3 libxkbcommon-x11-0 libxkbfile1 libxrandr2 \
        libxtst6 "${needs[@]}" ;;
    *" fedora "*|*" rhel "*|*" centos "*)
      as_root dnf install -y -q --setopt=strict=0 --setopt=install_weak_deps=False $office ghostscript sane-backends \
        sane-backends-drivers-scanners fontconfig liberation-fonts google-carlito-fonts \
        google-crosextra-caladea-fonts default-fonts-other-sans "${needs[@]}" ;;
    *" arch "*|*" archlinux "*)
      office=libreoffice-fresh; ! command -v soffice >/dev/null 2>&1 || office=""  # Arch has two, and only one can be there
      as_root pacman -S --needed --noconfirm $office ghostscript sane fontconfig ttf-liberation ttf-carlito ttf-caladea noto-fonts \
        alsa-lib dbus glib2 krb5 lcms2 libglvnd libice libsm libwebp libxcomposite libxdamage libxfixes libxkbcommon-x11 libxkbfile \
        libxrandr libxtst mesa minizip nss opus snappy wayland xcb-util xcb-util-cursor xcb-util-image xcb-util-keysyms \
        xcb-util-renderutil xcb-util-wm \
        || die "pacman couldn't install the packages. If it says a package wasn't found, run 'sudo pacman -Syu' first." ;;
    *" suse "*|*" opensuse "*|*" opensuse-tumbleweed "*)
      as_root zypper --non-interactive --quiet --ignore-unknown install --no-recommends $office ghostscript sane-backends fontconfig \
        liberation-fonts google-carlito-fonts google-caladea-fonts \
        google-noto-sans-{devanagari,telugu,tamil,bengali,kannada,malayalam,gujarati,gurmukhi,arabic,hebrew}-fonts "${needs[@]}" ;;
    *)
      say "I don't know how to install packages on this system. For all the tools, install these yourself: LibreOffice,"
      say "Ghostscript, scanimage (SANE), fontconfig, the Liberation fonts, and the libraries that Qt 6 with WebEngine needs." ;;
  esac
}

latest() {  # the newest release, which github.com forwards to
  local found=""
  if command -v curl >/dev/null 2>&1; then
    found="$(curl -fsSLI --retry 3 -o /dev/null -w '%{url_effective}' "$URL/releases/latest")" || found=""
  else
    found="$(wget -S --spider "$URL/releases/latest" 2>&1 | sed -n 's/^ *Location: *\([^ ]*\).*/\1/p' | tail -n 1)" || found=""
  fi
  case "$found" in
    */releases/tag/*) say "${found##*/}" ;;
    *) die "couldn't look up the latest release. Check your connection and try again." ;;
  esac
}

refresh_menu() {
  ! command -v update-desktop-database >/dev/null 2>&1 || update-desktop-database "$1/applications" 2>/dev/null || true
  ! command -v gtk-update-icon-cache >/dev/null 2>&1 || gtk-update-icon-cache -qtf "$1/icons/hicolor" 2>/dev/null || true
}

install_linux() {
  local lib="${HOME:?}/.local/lib/edit-pdf" bin="$HOME/.local/bin" share="${XDG_DATA_HOME:-$HOME/.local/share}" arch py uv
  if [ "$UNINSTALL" = true ]; then
    step "Removing $NAME"
    rm -rf "${lib:?}" "${XDG_CACHE_HOME:-${HOME:?}/.cache}/edit-pdf"
    rm -f "$bin/edit-pdf" "$share/applications/edit-pdf.desktop" "$share/icons/hicolor/scalable/apps/edit-pdf.svg"
    refresh_menu "$share"
    say "$NAME is removed. Your settings and saved signatures are still in ~/.config/edit-pdf and $(short "$share/edit-pdf")."
    return
  fi
  arch="$(uname -m)"
  case "$arch" in x86_64|aarch64) ;; *) die "$NAME needs a 64-bit Intel, AMD or ARM processor, and this is $arch." ;; esac
  command -v tar >/dev/null 2>&1 || die "tar isn't installed."

  if [ "$DEPS" = true ]; then
    step "Installing LibreOffice, Ghostscript and the libraries for the window"
    [ "$(id -u)" -eq 0 ] || say "Your package manager may ask for your password."
    packages || die "the packages couldn't be installed (see above). If your account may not do that, ask an administrator to run
these commands, then run this again with 'bash -s -- --no-deps' in place of 'bash'."
  fi

  step "Downloading $NAME"
  mkdir -p "$TMP/src" "$TMP/uv" "$HOME/.local/lib" "$bin" "$share/applications" "$share/icons/hicolor/scalable/apps"
  if [ -n "${EDIT_PDF_FROM:-}" ]; then  # a folder with the code, to try it before a release
    tar -C "$EDIT_PDF_FROM" --exclude=.git --exclude=.venv --exclude=dist -cf - . | tar -C "$TMP/src" -xf -
  else
    [ -n "$REF" ] || REF="$(latest)"
    say "$REPO, $REF"
    fetch "$URL/archive/$REF.tar.gz" "$TMP/src.tar.gz" || die "couldn't download $NAME at $REF."
    tar -xzf "$TMP/src.tar.gz" -C "$TMP/src" --strip-components=1 || die "couldn't unpack the download, so nothing was installed."
  fi

  step "Getting Python and the packages, about 400 MB"
  uv="uv-$arch-unknown-linux-gnu.tar.gz"
  for file in "$uv" "$uv.sha256"; do
    fetch "https://github.com/astral-sh/uv/releases/download/$UV/$file" "$TMP/$file" || die "couldn't download uv, which fetches the packages."
  done
  [ "$(sum "$TMP/$uv")" = "$(cut -d ' ' -f 1 "$TMP/$uv.sha256")" ] || die "the download of uv is damaged, so nothing was installed. Try again."
  tar -xzf "$TMP/$uv" -C "$TMP/uv" --strip-components=1
  export UV_CACHE_DIR="${UV_CACHE_DIR:-$TMP/cache}" UV_NO_CONFIG=1
  # Everything goes in a new folder beside the old one, so an update that fails leaves the old one working.
  NEW="$(mktemp -d "$HOME/.local/lib/.edit-pdf.XXXXXX")"
  "$TMP/uv/uv" python install --quiet --no-bin --install-dir "$TMP/python" "$PYTHON" || die "couldn't get Python, so nothing was changed."
  mv "$TMP/python/cpython-$PYTHON-linux-$arch-gnu" "$NEW/python"
  py="$NEW/python/bin/python3.13"
  "$TMP/uv/uv" pip install --quiet --python "$py" --break-system-packages --only-binary :all: --no-deps -r "$TMP/src/packaging/packages.txt" \
    || die "the packages couldn't be installed, so nothing was changed."
  cp -R "$TMP/src/core" "$TMP/src/ui" "$TMP/src/icon" "$TMP/src/editpdf.py" "$TMP/src/VERSION" "$TMP/src/LICENSE" \
    "$TMP/src/THIRD-PARTY.md" "$TMP/src/licences" "$NEW/"
  sh "$TMP/src/packaging/ocr-languages.sh" "$NEW/tessdata" \
    || say "The files for text recognition couldn't be downloaded. Run this command again later to get them."
  (cd "$NEW" && QT_QPA_PLATFORM=offscreen "$py" -c 'import ui.window, core.webpage, PySide6.QtWidgets as w; w.QApplication([])') \
    || die "$NAME can't start here (see the message above), so nothing was changed. A library may be missing."
  "$py" -m compileall -q "$NEW/core" "$NEW/ui" || true
  chmod 755 "$NEW"
  rm -rf "${lib:?}"
  mv "$NEW" "$lib"

  printf '#!/bin/sh\nexec "%s/python/bin/python3.13" "%s/editpdf.py" "$@"\n' "$lib" "$lib" > "$bin/edit-pdf"
  chmod 755 "$bin/edit-pdf"
  cp "$lib/icon/edit-pdf.svg" "$share/icons/hicolor/scalable/apps/edit-pdf.svg"
  cat > "$share/applications/edit-pdf.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=$NAME
GenericName=PDF Editor
Comment=Edit, sign, merge and convert PDF files
Exec="$bin/edit-pdf" %F
Icon=edit-pdf
Terminal=false
Categories=Office;Viewer;Qt;
Keywords=pdf;sign;merge;split;convert;ocr;
MimeType=application/pdf;
StartupWMClass=edit-pdf
EOF
  refresh_menu "$share"

  step "Done"
  say "$NAME is in your app menu."
  case ":$PATH:" in *":$bin:"*) say "Or start it with: edit-pdf" ;; *) say "Or start it with: $bin/edit-pdf" ;; esac
  say "To update it, run the same command again. To remove it: … | bash -s -- --uninstall"
}

# ------------------------------------------------------------------ main
finish() {
  close_disk
  rm -rf "${TMP:?}"
  [ -z "$NEW" ] || rm -rf "${NEW:?}"  # what is left of an installation that failed or was stopped
}

main() {
  UNINSTALL=false DEPS=true REF="" NEW=""
  while [ $# -gt 0 ]; do
    case "$1" in
      --uninstall) UNINSTALL=true ;;
      --no-deps) DEPS=false ;;
      --ref) [ $# -ge 2 ] || die "--ref needs a tag or a branch"; REF="$2"; shift ;;
      --help|-h) usage; return ;;
      *) die "unknown option: $1 (see --help)" ;;
    esac
    shift
  done
  [ -n "${HOME:-}" ] || die "HOME isn't set."
  # With sudo, everything would go to the home folder of root, where nobody finds it.
  [ "$(id -u)" -ne 0 ] || [ "${SUDO_USER:-root}" = root ] || die "run this without sudo. It asks for your password itself where one is needed."
  TMP="$(mktemp -d)"
  trap finish EXIT
  case "$(uname -s)" in
    Darwin) install_mac ;;
    Linux) install_linux ;;
    *) die "$NAME runs on macOS and Linux." ;;
  esac
}

main "$@"
