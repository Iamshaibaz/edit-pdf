"""What a tool gets to work with: its files, its options, and where to put results."""
import os
import re
import shutil
import tempfile
from pathlib import Path

import pymupdf

from .document import KEEP, open_pdf, write_file


class ToolError(Exception):
    """The tool can't do this; the message is meant for the user."""


class Job:
    def __init__(self, files, options=None, folder=None, passwords=None, progress=None):
        self.files = [Path(f) for f in files]
        self.options = options or {}
        self.folder = Path(folder) if folder else None
        self.passwords = passwords or {}
        self.progress = progress or (lambda done, text="": None)
        self.results, self.notes = [], []
        self._temp = None
        self.made = lambda path: None   # told of every file and folder just before it is written

    def __getitem__(self, key):
        return self.options[key]

    def get(self, key, default=None):
        return self.options.get(key, default)

    def note(self, text):
        if text not in self.notes:
            self.notes.append(text)

    def open(self, path):
        return open_pdf(path, self.passwords.get(str(path), ""))

    def each_pdf(self):
        """Every input as (path, open PDF), reporting progress along the way."""
        for n, path in enumerate(self.files):
            self.progress(n / len(self.files), path.name)
            yield path, self.open(path)

    @property
    def temp(self):
        if self._temp is None:
            self._temp = Path(tempfile.mkdtemp(prefix="edit-pdf-"))
        return self._temp

    def close(self):
        if self._temp:
            shutil.rmtree(self._temp, ignore_errors=True)

    def out(self, source, suffix="", ext=".pdf"):
        """A free file name next to the source; existing files are never replaced."""
        source = Path(source)
        folder = self.folder or source.parent
        stem = re.sub(r'[/\\:*?"<>|\n]', "-", source.stem + suffix)[:120]
        while len(os.fsencode(stem)) > 230:   # Linux counts bytes, and a Hindi letter takes three
            stem = stem[:-1]
        path, n = folder / (stem + ext), 2
        while path.exists():
            path, n = folder / f"{stem} ({n}){ext}", n + 1
        return path

    def out_folder(self, source, suffix):
        path = self.out(source, suffix, "")
        self.made(path)
        path.mkdir(parents=True)
        return path

    def write(self, path, data):
        self.made(path)
        write_file(path, data if isinstance(data, bytes) else data.encode())
        self.results.append(path)
        return path

    def save(self, doc, path, **how):
        """Save a PDF; it stays locked with the same password unless told otherwise."""
        how = {"garbage": 3, "deflate": True, "encryption": KEEP, **how}
        return self.write(path, doc.tobytes(**how))


def plural(n, thing):
    return f"{n} {thing}" if n == 1 else f"{n} {thing}s"


def only_pictures(n):
    return "1 page is a picture" if n == 1 else f"{n} pages are pictures"


def page_list(text, count, repeat=False):
    """Page indexes for text such as "1-3, 5, 8-", "odd", "even" or "last"; each page once, unless it may repeat."""
    text = (text or "").strip().lower()
    if not text or text == "all":
        return list(range(count))
    pages = []
    for part in filter(None, re.split(r"[,;\s]+", re.sub(r"\s*[-\u2013]\s*", "-", text))):
        part = part.replace("last", str(count))
        if part in ("odd", "even"):
            found = range(0 if part == "odd" else 1, count, 2)
        elif m := re.fullmatch(r"(\d*)-(\d*)", part):
            a, b = int(m[1] or 1), int(m[2] or count)
            if not (1 <= a <= count and 1 <= b <= count):
                raise ToolError(f'"{part}" is outside this PDF, which has {plural(count, "page")}.')
            found = range(a - 1, b) if a <= b else range(a - 1, b - 2, -1)
        elif part.isdigit() and 1 <= int(part) <= count:
            found = [int(part) - 1]
        elif part.isdigit():
            raise ToolError(f"There is no page {part}. This PDF has {plural(count, 'page')}.")
        else:
            raise ToolError(f'"{part}" is not a page. Write pages like 1-3, 5, 8-.')
        pages += found
    return pages if repeat else list(dict.fromkeys(pages))


def color(text):
    text = text.lstrip("#")
    return tuple(int(text[i:i + 2], 16) / 255 for i in (0, 2, 4))


def is_pdf(path):
    with open(path, "rb") as f:
        return b"%PDF-" in f.read(1024)


__all__ = ["Job", "ToolError", "plural", "only_pictures", "page_list", "color", "is_pdf", "pymupdf"]
