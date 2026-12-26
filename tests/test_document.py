import os
import subprocess
import tempfile
import unittest
from pathlib import Path

import pymupdf

from core import textedit
from core.document import NeedPassword, PdfFile
from core.system import MAC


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

    @unittest.skipIf(os.geteuid() == 0, "root may write everything")
    def test_write_protected_file_stays(self):
        f, before = PdfFile.open(self.path, "user"), self.path.read_bytes()
        self.path.chmod(0o444)
        f.begin()
        with self.assertRaisesRegex(PermissionError, "write-protected"):
            f.save()
        self.assertEqual(self.path.read_bytes(), before)

    def test_unchanged_copy_is_the_same_file(self):
        f, before = PdfFile.open(self.path, "user"), self.path.read_bytes()
        self.path.unlink()
        for name in ("locked.pdf", "copy.pdf"):
            f.save(Path(self.dir.name) / name)
            self.assertEqual(f.path.read_bytes(), before)

    def test_tags_survive_saving(self):
        def tag(*change):
            if MAC:
                args = ["-w", "user.tag", change[0]] if change else ["-p", "user.tag"]
                return subprocess.run(["xattr", *args, self.path], check=True, capture_output=True).stdout.strip()
            return os.setxattr(self.path, "user.tag", change[0].encode()) if change else os.getxattr(self.path, "user.tag")
        try:
            tag("red")
        except OSError:
            self.skipTest("this disk keeps no tags")
        os.utime(self.path, (1e9, 1e9))
        f = PdfFile.open(self.path, "user")
        f.begin()
        f.save()
        self.assertEqual(tag(), b"red")
        self.assertGreater(self.path.stat().st_mtime, 1e9)
        if MAC:
            self.assertEqual(self.path.stat().st_birthtime, 1e9)

    def test_file_with_missing_pages_is_refused(self):
        doc = pymupdf.open()
        for _ in range(2):
            doc.new_page()
        self.path.write_bytes(doc.tobytes().replace(b"\n%d 0 obj" % doc.page_xref(1), b"\n99 0 obj"))
        self.assertEqual(len(pymupdf.open(self.path)), 2)
        with self.assertRaisesRegex(ValueError, "Page 2 is missing"):
            PdfFile.open(self.path)


if __name__ == "__main__":
    unittest.main()
