import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pymupdf

from core import edit, textedit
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

    def test_empty_page_of_a_locked_file(self):
        f = PdfFile.open(self.path, "user")
        f.begin()
        f.doc.new_page()
        edit.copy_page(f.doc, 1, 2)
        edit.add_text(f.doc[2], (72, 72), "new words")
        f.save()
        page = PdfFile.open(self.path, "user").doc[2]
        self.assertEqual(page.get_text().strip(), "new words")
        self.assertEqual(page.parent.xref_stream(page.get_contents()[0]).strip(), b"")   # not what stands next in the file

    def test_missing_note(self):
        doc = pymupdf.open()
        page = doc.new_page()
        edit.add_note(page, (72, 72), "here")
        doc.xref_set_key(page.xref, "Annots", f"[null 999 0 R {next(page.annots()).xref} 0 R]")
        doc.save(self.path)
        doc = PdfFile.open(self.path).doc
        edit.copy_page(doc, 0, 1)
        edit.delete_pages(doc, [0])
        self.assertEqual([a.info["content"] for a in doc[0].annots()], ["here"])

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

    def test_notes_keep_their_numbers_when_saved(self):
        f = PdfFile.open(self.path, "user")
        for n in range(3):
            edit.add_note(f.doc[0], (100 + 60 * n, 200), f"note {n}")
        edit.delete_annot(f.doc[0], next(f.doc[0].annots()).xref)
        before = [(a.xref, a.info["content"]) for a in f.doc[0].annots()]
        f.save()
        self.assertEqual([(a.xref, a.info["content"]) for a in f.doc[0].annots()], before)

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

    def test_page_inside_the_list_of_pages(self):
        page = b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 300]>>"
        self.path.write_bytes(b"%PDF-1.7\n1 0 obj\n<</Type/Catalog/Pages 2 0 R>>\nendobj\n2 0 obj\n<</Type/Pages/Count 1/Kids["
                              + page + b"]>>\nendobj\ntrailer\n<</Root 1 0 R/Size 3>>\n")
        self.assertEqual(PdfFile.open(self.path).doc[0].rect.width, 200)

    def test_file_of_more_than_2_gb(self):
        doc = pymupdf.open()
        doc.new_page()
        data, far = doc.tobytes(), 1 << 31
        with open(self.path, "wb") as f:   # a hole in the middle, which takes no room on the disk
            f.write(data)
            f.seek(far)
            f.write(data[data.rindex(b"\nxref") + 1:data.rindex(b"startxref")] + b"startxref\n%d\n%%%%EOF\n" % far)
        f = PdfFile.open(self.path)
        self.assertEqual((len(f.doc), f.doc.is_repaired), (1, False))
        f.begin()
        f.doc.new_page()
        self.assertFalse(f.replaced)
        f.save()
        self.assertEqual(len(PdfFile.open(self.path).doc), 2)

    def test_changes_to_a_very_large_file(self):
        real = pymupdf.open

        def careful(*args):   # MuPDF ends the app on 2 GB in memory
            self.assertEqual(len(args), 1)
            return real(*args)
        with mock.patch("core.document.BIG", 1), mock.patch.object(pymupdf, "open", careful):
            f = PdfFile.open(self.path, "user")
            data = f.begin()
            f.doc = textedit.replace_line(data, 0, textedit.page_lines(f.doc[0])[0], "hello there", "user").doc
            f.save()
            f.undo()
            self.assertEqual(f.doc[0].get_text().strip(), "hello world")
            self.assertEqual(PdfFile.open(self.path, "user").doc[0].get_text().strip(), "hello there")

    def test_undo_without_room_changes_nothing(self):
        f = PdfFile.open(self.path, "user")
        f.begin()
        f.doc.new_page()
        for step in (f.undo, f.cancel):
            with mock.patch.object(f, "load", side_effect=OSError(28, "No space left on device")), self.assertRaises(OSError):
                step()
            self.assertEqual((len(f.doc), f.dirty, f.can_undo, f.can_redo), (2, True, True, False))
        f.undo()
        self.assertEqual((len(f.doc), f.dirty, f.can_undo, f.can_redo), (1, False, False, True))

    def test_copy_of_a_damaged_file_is_sound(self):
        doc = pymupdf.open()
        doc.new_page()
        self.path.write_bytes(doc.tobytes()[:-60])
        f = PdfFile.open(self.path)
        f.begin()
        f.undo()
        f.save(Path(self.dir.name) / "copy.pdf")
        self.assertFalse(pymupdf.open(f.path).is_repaired)


if __name__ == "__main__":
    unittest.main()
