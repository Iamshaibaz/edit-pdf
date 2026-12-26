import tempfile
import unittest
from pathlib import Path

import pymupdf

from core import textedit
from core.document import NeedPassword, PdfFile


class Document(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "locked.pdf"
        doc = pymupdf.open()
        doc.new_page().insert_text((72, 72), "hello world")
        doc.save(self.path, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="user",
                 owner_pw="owner", permissions=pymupdf.PDF_PERM_PRINT)

    def tearDown(self):
        self.dir.cleanup()

    def test_locked_file_asks(self):
        for password, wrong in (("", False), ("nope", True)):
            with self.assertRaises(NeedPassword) as got:
                PdfFile.open(self.path, password)
            self.assertEqual(got.exception.wrong, wrong)

    def test_password_survives_edits_undo_and_save(self):
        f = PdfFile.open(self.path, "user")
        data = f.begin()
        line = textedit.page_lines(f.doc[0])[0]
        f.doc = textedit.replace_line(data, 0, line, "hello there", "user").doc
        f.begin()
        f.doc.new_page()
        f.undo()
        f.redo()
        f.undo()
        f.save()
        again = pymupdf.open(self.path)
        self.assertTrue(again.needs_pass)
        self.assertEqual(again.authenticate("user"), 2)
        self.assertFalse(again.permissions & pymupdf.PDF_PERM_COPY)
        self.assertEqual((len(again), again[0].get_text().strip()), (1, "hello there"))
        self.assertEqual(pymupdf.open(self.path).authenticate("owner"), 4)

    def test_dirty_follows_undo(self):
        f = PdfFile.open(self.path, "user")
        self.assertFalse(f.dirty)
        f.begin()
        f.doc.new_page()
        self.assertTrue(f.dirty)
        f.save()
        self.assertFalse(f.dirty)
        f.undo()
        self.assertTrue(f.dirty)
        f.redo()
        self.assertFalse(f.dirty)

    def test_failed_save_keeps_old_file(self):
        f = PdfFile.open(self.path, "user")
        before = self.path.read_bytes()
        with self.assertRaises(OSError):
            f.save(Path(self.dir.name) / "missing" / "x.pdf")
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual([p.name for p in Path(self.dir.name).iterdir()], ["locked.pdf"])


if __name__ == "__main__":
    unittest.main()
