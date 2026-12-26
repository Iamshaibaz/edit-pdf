"""Where Linux and macOS differ: how keys are called, and where programs and files are."""
import ctypes
import os
import shutil
import sys
from contextlib import suppress
from pathlib import Path

MAC = sys.platform == "darwin"
ROOT = Path(__file__).parent.parent
# Apps started from the Finder don't get the PATH of a terminal, so Homebrew's folders are tried too.
MORE_PLACES = ["/opt/homebrew/bin", "/usr/local/bin", "/opt/local/bin"] if MAC else []


def program(name):
    """The full path of another program, or None when it isn't installed."""
    return shutil.which(name, path=os.pathsep.join([os.environ.get("PATH", os.defpath), *MORE_PLACES]))


def libreoffice():
    """The program that starts LibreOffice, or None."""
    app = libreoffice_app()
    return str(app / "Contents/MacOS/soffice") if app else program("soffice") or program("libreoffice")


def libreoffice_app():
    """The folder of LibreOffice on a Mac, or None."""
    spots = [Path("/Applications"), Path.home() / "Applications"] if MAC else []
    return next((s / "LibreOffice.app" for s in spots if (s / "LibreOffice.app/Contents/MacOS/soffice").exists()), None)


def cache_folder():
    """For files that can be made again at any time."""
    base = Path.home() / "Library/Caches" if MAC else Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    folder = base / "edit-pdf"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def copy_tags(old, new):
    """Give a file that takes the place of another what the system keeps with it, such as tags and notes."""
    with suppress(OSError):   # a disk that can't keep them is no reason not to save
        if MAC:
            ctypes.CDLL(None).copyfile(os.fsencode(old), os.fsencode(new), None, 1 << 2)   # COPYFILE_XATTR
            made = os.stat(old).st_birthtime
            os.utime(new, (made, made))   # takes the day it was made back too, and the next line leaves that alone
        else:
            shutil.copystat(old, new)
    with suppress(OSError):
        os.utime(new)


def user_folder(name):
    """The "Download" or "Documents" folder of this person, whatever it is called on their computer."""
    from PySide6.QtCore import QStandardPaths
    folder = Path(QStandardPaths.writableLocation(getattr(QStandardPaths, name + "Location")))
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def keys(text):
    """Shortcuts the way people here write them: "Ctrl+Shift+S" is "\u21e7\u2318S" on a Mac."""
    if not MAC:
        return text
    return text.replace("Ctrl+Shift+", "\u21e7\u2318").replace("Ctrl+", "\u2318").replace("Ctrl", "\u2318")
