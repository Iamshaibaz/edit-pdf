"""An open PDF with undo, and saving that keeps the file's own password."""
import os
import tempfile
from pathlib import Path

import pymupdf

KEEP = pymupdf.PDF_ENCRYPT_KEEP
MAX_STEPS, MAX_UNDO_BYTES = 50, 400_000_000


class NeedPassword(Exception):
    """The PDF is locked and no password, or a wrong one, was given."""

    def __init__(self, path, wrong=False):
        super().__init__(f"{Path(path).name} is locked with a password.")
        self.path, self.wrong = str(path), wrong


def open_pdf(path, password=""):
    """Open a PDF file, unlocking it when needed."""
    doc = pymupdf.open(str(path))
    if not doc.is_pdf:
        raise ValueError(f"{Path(path).name} is not a PDF.")
    # Kept here, because asking a file again once it is unlocked makes the rest of it unreadable.
    doc.locked = bool(doc.needs_pass)
    if doc.locked and not doc.authenticate(password or ""):
        raise NeedPassword(path, wrong=bool(password))
    if len(doc) == 0:
        raise ValueError(f"{Path(path).name} has no pages.")
    return doc


def write_file(path, data):
    """Replace a file in one step, so a crash or full disk can't leave half a PDF."""
    path = Path(os.path.realpath(path))
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=".edit-pdf-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if path.exists():
            mode = path.stat().st_mode & 0o777
        else:
            mask = os.umask(0)
            os.umask(mask)
            mode = 0o666 & ~mask
        os.chmod(temp, mode)
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


class PdfFile:
    def __init__(self, doc, path=None, password=""):
        self.doc, self.path, self.password = doc, path, password
        self._undo, self._redo = [], []   # (bytes, state number, page)
        self._state = self._next = 0
        self._saved = 0 if path else None

    @classmethod
    def open(cls, path, password=""):
        return cls(open_pdf(path, password), Path(path), password)

    @classmethod
    def blank(cls, width=595, height=842):
        doc = pymupdf.open()
        doc.new_page(width=width, height=height)
        return cls(doc)

    # Snapshots stay encrypted the way the file was, so undo can't drop a password.
    def snapshot(self):
        return self.doc.tobytes(encryption=KEEP)

    def load(self, data):
        doc = pymupdf.open("pdf", data)
        if doc.needs_pass:
            doc.authenticate(self.password)
        return doc

    @property
    def dirty(self):
        return self._state != self._saved

    @property
    def signed(self):
        return self.doc.get_sigflags() == 3

    def begin(self, page=0):
        """Call before every change. Returns the PDF as it is now, as bytes."""
        data = self.snapshot()
        self._undo.append((data, self._state, page))
        self._ahead, self._redo = self._redo, []   # cancel() brings it back
        while len(self._undo) > 1 and (len(self._undo) > MAX_STEPS or
                                       sum(len(u[0]) for u in self._undo) > MAX_UNDO_BYTES):
            del self._undo[0]
        self._next += 1
        self._state = self._next
        return data

    def cancel(self):
        """Take back the last begin(), when the change failed."""
        data, self._state, _ = self._undo.pop()
        self._redo = self._ahead
        self.doc = self.load(data)

    def _step(self, source, target, page):
        if not source:
            return None
        target.append((self.snapshot(), self._state, page))
        data, self._state, back_to = source.pop()
        self.doc = self.load(data)
        return min(back_to, len(self.doc) - 1)

    def undo(self, page=0):
        return self._step(self._undo, self._redo, page)

    def redo(self, page=0):
        return self._step(self._redo, self._undo, page)

    can_undo = property(lambda self: bool(self._undo))
    can_redo = property(lambda self: bool(self._redo))

    def save(self, path=None):
        path = Path(path or self.path)
        write_file(path, self.doc.tobytes(garbage=3, deflate=True, encryption=KEEP))
        self.path, self._saved = path, self._state
