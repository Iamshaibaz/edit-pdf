"""Take out what the app never uses, mostly parts of Qt: python slim.py CONTENTS_FOLDER"""
import shutil
import subprocess
import sys
from pathlib import Path

MODULES = ("QtCore", "QtGui", "QtWidgets", "QtSvg", "QtNetwork", "QtPrintSupport", "QtWebChannel", "QtWebEngineCore", "QtWebEngineWidgets")
PLUGINS = ("platforms/libqcocoa", "platforms/libqoffscreen", "iconengines/libqsvgicon", "tls/libqsecuretransportbackend",
           *(f"imageformats/libq{kind}" for kind in ("gif", "icns", "ico", "jpeg", "svg", "tiff", "webp", "macheif", "macjp2")))
contents = Path(sys.argv[1])
python, packages = contents / "lib/python3.13", contents / "lib/python3.13/site-packages"
pyside = packages / "PySide6"
qt = pyside / "Qt"


def drop(*paths):
    for p in paths:
        shutil.rmtree(p) if p.is_dir() and not p.is_symlink() else p.unlink(missing_ok=True)


def link(place, target):
    drop(place)
    place.symlink_to(target)


drop(*(p for p in (contents / "lib").iterdir() if p.name not in ("python3.13", "libpython3.13.dylib")))
drop(*(python / n for n in ("test", "idlelib", "tkinter", "turtledemo", "ensurepip", "pydoc_data", "turtle.py")), *python.glob("config-*"),
     *(python / "lib-dynload").glob("_t[ek]*"), *(python / "lib-dynload").glob("_ctypes_test*"))
drop(packages / "bin", packages / "pymupdf/mupdf-devel", *packages.glob("pip*"), *packages.rglob("*.pyi"), *packages.rglob("*.h"),
     *packages.glob("*.dist-info/sboms"), *packages.glob("*.dist-info/RECORD"))
keep = {"Qt", "support", "__init__.py", "_config.py", "_git_pyside_version.py", *(f"{m}.abi3.so" for m in MODULES)}
drop(*(p for p in pyside.iterdir() if p.name not in keep and not p.name.startswith("libpyside6.")))
drop(*(p for p in qt.iterdir() if p.name not in ("lib", "plugins")))
wanted = {str(qt / "plugins" / f"{p}.dylib") for p in PLUGINS}
drop(*(p for p in qt.glob("plugins/*/*") if str(p) not in wanted))
drop(*(p for p in qt.glob("plugins/*") if not any(p.iterdir())))

# Of the frameworks, whatever is left needs, directly or through another one.
todo = [*pyside.glob("*.so"), *pyside.glob("*.dylib"), *(packages / "shiboken6").glob("*.so"), *qt.glob("plugins/*/*.dylib"),
        *qt.glob("lib/QtWebEngineCore.framework/Versions/A/Helpers/QtWebEngineProcess.app/Contents/MacOS/*")]
needed = set()
while todo:
    listed = subprocess.run(["otool", "-L", str(todo.pop())], capture_output=True, text=True, check=True).stdout
    for name in {part.split(".framework")[0].rsplit("/", 1)[-1] for part in listed.split("\n") if ".framework/" in part}:
        file = qt / f"lib/{name}.framework/Versions/A/{name}"
        if name not in needed and file.exists():
            needed.add(name)
            todo.append(file)
drop(*(p for p in (qt / "lib").iterdir() if p.name.split(".")[0] not in needed))
for framework in (qt / "lib").glob("*.framework"):   # the packages can't hold links and bring everything twice
    real = framework / "Versions/A"
    drop(real / "Headers", framework / "Headers", *real.rglob("*.prl"))
    link(framework / "Versions/Current", "A")
    for part in real.iterdir():
        link(framework / part.name, f"Versions/Current/{part.name}")
web = qt / "lib/QtWebEngineCore.framework/Versions/A/Resources"
drop(web / "qtwebengine_devtools_resources.pak", *(p for p in web.glob("qtwebengine_locales/*") if p.name != "en-US.pak"))
print("Qt parts kept:", " ".join(sorted(needed)))
