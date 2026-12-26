"""An open PDF with undo, and saving that keeps the file's own password."""
import errno
import os
import tempfile
from pathlib import Path

import pymupdf

from .system import copy_tags

KEEP = pymupdf.PDF_ENCRYPT_KEEP
MAX_STEPS, MAX_UNDO_BYTES = 50, 400_000_000
BIG = 1 << 31   # MuPDF crashes on a file of 2 GB and more that is in memory


class NeedPassword(Exception):
    """The PDF is locked and no password, or a wrong one, was given."""

    def __init__(self, path, wrong=False):
        super().__init__(f"{Path(path).name} is locked with a password.")
        self.path, self.wrong = str(path), wrong


def open_pdf(path, password="", data=None):
    """Open a PDF file, unlocking it when needed. `data`: what is in it, when that was read before."""
    if not data:
        open(path, "rb").close()   # says so when reading is not allowed; PyMuPDF would call the file damaged
    try:
        doc = pymupdf.open("pdf", data) if data else pymupdf.open(str(path))
    except pymupdf.FileDataError:   # its own words are about a stream or a long path
        raise ValueError(f"{Path(path).name} is damaged. Repair PDF may be able to rescue it.") from None
    if not doc.is_pdf:
        raise ValueError(f"{Path(path).name} is not a PDF.")
    # Kept here, because asking a file again once it is unlocked makes the rest of it unreadable.
    doc.locked = bool(doc.needs_pass)
    if doc.locked and not doc.authenticate(password or ""):
        raise NeedPassword(path, wrong=bool(password))
    if len(doc) == 0:
        raise ValueError(f"{Path(path).name} has no pages.")
    _number_notes(doc)
    return doc


def open_data(data, password=""):
    """Open a PDF that was made here and is in memory. A very large one goes by way of a file."""
    if len(data) < BIG:
        doc = pymupdf.open("pdf", data)
    else:
        with tempfile.NamedTemporaryFile(prefix="edit-pdf-", suffix=".pdf") as f:   # gone at once, but readable while it is open
            f.write(data)
            f.flush()
            doc = pymupdf.open(f.name)
    if doc.needs_pass:
        doc.authenticate(password)
    return doc


def _number_notes(doc):
    """Some programs write notes, links and form boxes straight into the list of a page. All else here finds them by number."""
    mu, pdf = pymupdf.mupdf, pymupdf._as_pdf_document(doc)
    for n in range(len(doc)):
        try:
            notes = mu.pdf_dict_gets(mu.pdf_lookup_page_obj(pdf, n), "Annots")
        except mu.FzErrorBase:   # a damaged page
            continue
        for k in reversed(range(mu.pdf_array_len(notes))):
            note = mu.pdf_array_get(notes, k)
            if not mu.pdf_is_dict(note):   # listed, but not in the file: such a page could not be duplicated
                mu.pdf_array_delete(notes, k)
            elif not mu.pdf_is_indirect(note):
                mu.pdf_array_put(notes, k, mu.pdf_add_object(pdf, note))


def write_file(path, data):
    """Replace a file in one step, so a crash or full disk can't leave half a PDF."""
    path = Path(os.path.realpath(path))
    if path.exists() and not os.access(path, os.W_OK):   # a new file in its place would get around the protection
        raise PermissionError(errno.EACCES, "the file is write-protected", str(path))
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=f".edit-pdf-{os.getpid()}-")   # the number tells whose it is when Cancel leaves it behind
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if path.exists():
            mode = path.stat().st_mode & 0o777
            copy_tags(path, temp)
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
    def __init__(self, doc, path=None, password="", data=None):
        self.doc, self.path, self.password = doc, path, password
        self._data = data   # what the file held when it was opened or saved here
        self._repaired = doc.is_repaired   # undo gives another document, which no longer knows
        self._undo, self._redo = [], []   # (bytes, state number, page)
        self._state = self._next = 0
        self._saved = 0 if path else None

    @classmethod
    def open(cls, path, password=""):
        # All of it now: another program may write to the file while it is open.
        data = Path(path).read_bytes() if os.path.getsize(path) < BIG else None
        doc = open_pdf(path, password, data)
        for n in range(len(doc)):   # a file that was cut off can list pages it doesn't have, and saving would lose more
            xref = doc.page_xref(n)   # 0 when the page is written right into the list of pages
            if xref and doc.xref_object(xref) == "null" or not doc[n].rect:
                raise ValueError(f"Page {n + 1} is missing.")
        return cls(doc, Path(path), password, data)

    @classmethod
    def blank(cls, width=595, height=842):
        doc = pymupdf.open()
        doc.new_page(width=width, height=height)
        return cls(doc)

    # Snapshots stay encrypted the way the file was, so undo can't drop a password.
    def snapshot(self):
        # With a password, MuPDF spoils what is empty unless it packs it, and the rest of that page is gone with it.
        return self.doc.tobytes(encryption=KEEP, deflate=bool(self.doc.metadata.get("encryption")))

    def load(self, data):
        return open_data(data, self.password)

    @property
    def dirty(self):
        return self._state != self._saved

    @property
    def replaced(self):
        """Another program wrote something else to the file since it was opened or saved here."""
        try:
            return self._data is not None and self.path.read_bytes() != self._data
        except OSError:   # gone, so there is nothing to lose
            return False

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
        data, state, _ = self._undo[-1]
        self.doc = self.load(data)   # first: a very large file needs room on the disk for this
        self._state, self._redo = state, self._ahead
        self._undo.pop()

    def _step(self, source, target, page):
        if not source:
            return None
        data, state, back_to = source[-1]
        doc = self.load(data)   # first, as in cancel()
        target.append((self.snapshot(), self._state, page))
        source.pop()
        self.doc, self._state = doc, state
        return min(back_to, len(self.doc) - 1)

    def undo(self, page=0):
        return self._step(self._undo, self._redo, page)

    def redo(self, page=0):
        return self._step(self._redo, self._undo, page)

    can_undo = property(lambda self: bool(self._undo))
    can_redo = property(lambda self: bool(self._redo))

    def save(self, path=None):
        path = Path(path or self.path)
        if self._data and not self.dirty and not self._repaired:   # the same to the last byte, or a digital signature would break
            data = self._data
        else:
            # Tidying up gives everything a new number, and the window still knows the selected note by its old one.
            # So a copy is tidied.
            data = self.load(self.snapshot()).tobytes(garbage=3, deflate=True, encryption=KEEP)
        write_file(path, data)
        self.path, self._saved, self._data = path, self._state, data
