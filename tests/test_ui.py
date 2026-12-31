"""Drives the real window with a pretend mouse and keyboard."""
import contextlib
import io
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"
_home = tempfile.TemporaryDirectory(prefix="edit-pdf-ui-")   # never touch real settings or signatures

import pymupdf
from PIL import Image
from PySide6.QtCore import QMimeData, QPoint, QPointF, QProcess, QSettings, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QDropEvent, QFileOpenEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QLabel, QMessageBox

from core import edit
from core.registry import TOOLS
from core.system import MAC
from editpdf import App, main
from ui import sign, theme
from ui.macmenu import version
from ui.widgets import Segmented
from ui.window import Window

from .helpers import ToolCase, picture

QSettings.setDefaultFormat(QSettings.IniFormat)
QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, _home.name)
sign.folder = lambda: Path(_home.name)
app = App([])
app.setOrganizationName("edit-pdf-test")
app.setApplicationName("edit-pdf-test")
app.setStyle("Fusion")
theme.apply(app, dark=False)


def wait(done, seconds=8):
    end = time.time() + seconds
    while not done():
        if time.time() > end:
            raise AssertionError("waited too long")
        QTest.qWait(15)


class Ui(ToolCase):
    def setUp(self):
        super().setUp()
        self.w = Window()
        self.w.resize(1400, 900)
        self.w.show()
        self.w.activateWindow()
        QTest.qWaitForWindowActive(self.w)
        self.e, self.c = self.w.editor, self.w.editor.canvas
        self.errors, self.started = [], []
        for patch in (mock.patch("sys.excepthook", lambda *a: self.errors.append(a)),
                      mock.patch.object(QProcess, "startDetached", lambda *a: self.started.append(a))):   # start no other programs
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(self.close)

    def close(self):
        if self.e.file:
            self.e.file._saved = self.e.file._state
        self.w.close()
        self.w.deleteLater()
        QTest.qWait(1)
        self.assertEqual(self.errors, [])

    def open(self, pages=3, **save):
        self.path = self.report(pages=pages, **save)
        self.w.open_path(self.path)
        self.settle()

    def settle(self):
        QTest.qWait(30)
        wait(lambda: self.c.goal is None and not self.c.draw_timer.isActive() and not self.c.sharpen.isActive())

    def doc(self):
        return self.e.file.doc

    def view(self, n, x, y):
        """View position of a point on page n, scrolled into sight first."""
        item = self.c.items_[n]
        self.c.scroll_to((item.y() + y) * self.c.transform().m22() - 300, smooth=False)
        return self.c.mapFromScene(item.pos() + QPointF(x, y))

    def click(self, n, x, y):
        at = self.view(n, x, y)
        QTest.mouseMove(self.c.viewport(), at)
        QTest.mouseClick(self.c.viewport(), Qt.LeftButton, Qt.NoModifier, at)

    def drag(self, n, a, b):
        start = self.view(n, *a)
        end = self.c.mapFromScene(self.c.items_[n].pos() + QPointF(*b))
        v = self.c.viewport()
        QTest.mousePress(v, Qt.LeftButton, Qt.NoModifier, start)
        for k in (1, 2, 3):
            QTest.mouseMove(v, start + (end - start) * k / 3)
        QTest.mouseRelease(v, Qt.LeftButton, Qt.NoModifier, end)

    def key(self, key, mod=Qt.NoModifier):
        QTest.keyClick(self.w.focusWidget() or self.c, key, mod)

    def spot(self, word, n=0):
        r = self.doc()[n].search_for(word)[0]
        return (r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2

    # ---- editor ----
    def test_edit_text_in_place(self):
        self.open()
        self.key(Qt.Key_X)
        self.assertEqual(self.c.tool, "edit")
        self.click(1, *self.spot("Chapter", 1))
        self.assertEqual(self.c.box.text(), "Chapter 2")
        self.c.box.selectAll()
        QTest.keyClicks(self.c.box, "Results rex")   # letters that are also shortcuts
        self.key(Qt.Key_Return)
        self.assertIn("Results rex", self.doc()[1].get_text())
        self.assertTrue(self.e.save_button.isEnabled())
        self.click(1, *self.spot("Results", 1))
        QTest.keyClicks(self.c.box, "zzz")
        self.key(Qt.Key_Escape)
        self.assertNotIn("zzz", self.doc()[1].get_text())
        self.click(0, *self.spot("Chapter", 0))
        self.c.box.setText("Clicked away")
        self.click(0, 450, 600)
        self.assertIn("Clicked away", self.doc()[0].get_text())
        self.key(Qt.Key_Z, Qt.ControlModifier)
        self.assertIn("Chapter 1", self.doc()[0].get_text())
        self.key(Qt.Key_Z, Qt.ControlModifier | Qt.ShiftModifier)
        self.assertIn("Clicked away", self.doc()[0].get_text())
        self.c.box and self.fail("still typing")
        self.key(Qt.Key_S, Qt.ControlModifier)
        self.assertIn("Results rex", pymupdf.open(self.path)[1].get_text())
        self.assertFalse(self.e.file.dirty)

    def test_saving_while_typing_keeps_the_words(self):
        self.open()
        self.e.set_tool("edit")
        self.click(0, *self.spot("Chapter"))
        self.c.box.setText("Half typed")
        self.e.save()
        self.assertIn("Half typed", pymupdf.open(self.path)[0].get_text())

    def test_refused_line_stays_open(self):
        self.open()
        self.e.rotate(90)
        self.e.undo()
        self.e.set_tool("edit")
        self.click(0, *self.spot("Item"))
        long = "Item " * 30
        self.c.box.setText(long)
        self.key(Qt.Key_Return)
        self.assertIn("too long", self.w.toast.text.text())
        self.assertTrue(self.e.file.can_redo)
        for leave in (self.e.save, self.e.undo, self.e.redo, self.e.delete_pages, self.e.insert_blank, self.e.extract, self.w.go_home,
                      lambda: self.click(0, 450, 700), lambda: self.e.organize(True), lambda: self.w.open_tool("merge"),
                      lambda: (self.c.hide(), self.e.delete_pages(), self.c.show()), self.w.tools.back.emit, lambda: self.e.set_tool("text"), self.c.restyle):
            with mock.patch.object(QFileDialog, "getSaveFileName", lambda *a: self.fail("asked where to save")):
                leave()
            self.assertEqual((self.c.box and self.c.box.text(), self.c.current), (long, 0))
        self.assertEqual((len(self.doc()), self.doc()[0].rotation, self.w.stack.currentWidget()), (3, 0, self.e))
        self.key(Qt.Key_Escape)
        self.assertIsNone(self.c.box)
        self.assertIn("Item", self.doc()[0].get_text())

    def test_page_buttons_settle_what_is_open(self):
        self.open(4)
        photo = self.dir / "p.png"
        photo.write_bytes(picture())
        self.e.set_tool("text")
        self.click(1, 300, 500)
        QTest.keyClicks(self.c.box, "Typed")
        self.e.duplicate()
        self.assertEqual(["Typed" in p.get_text() for p in self.doc()], [False, True, True, False, False])
        with mock.patch.object(QFileDialog, "getOpenFileName", lambda *a: (str(photo), "")):
            self.e.set_tool("image")
        self.click(1, 300, 600)
        self.e.grid.choose([1])
        self.e.delete_pages()
        self.assertEqual([len(p.get_image_info()) for p in self.doc()], [1, 1, 1, 1])

    def test_add_text_shapes_and_marks(self):
        self.open()
        self.e.set_tool("text")
        self.c.look.update(size=20, bold=True)
        self.click(0, 300, 500)
        QTest.keyClicks(self.c.box, "New words")
        self.click(0, 100, 700)
        self.assertLess(abs(self.doc()[0].search_for("New words")[0].x0 - 300), 4)
        self.assertIsNone(self.c.box)
        self.e.set_tool("highlight")
        x, y = self.spot("banana")
        self.drag(0, (x - 60, y), (x + 60, y))
        for tool, a in (("rect", 520), ("ellipse", 560), ("line", 600), ("arrow", 640), ("draw", 680)):
            self.c.set_tool(tool)
            self.drag(0, (300, a), (380, a + 25))
        self.assertEqual([a.type[1] for a in self.doc()[0].annots()], ["Highlight", "Square", "Circle", "Line", "Line", "Ink"])
        self.e.set_tool("select")
        self.click(0, 340, 532)
        self.assertEqual(self.c.annot[3], "Square")
        self.drag(0, (340, 532), (340, 480))
        self.assertLess(self.c.annot[1].y0, 480)
        self.key(Qt.Key_Delete)
        self.assertEqual(len(list(self.doc()[0].annots())), 5)
        self.assertEqual(len(self.doc()), 3)

    def test_notes(self):
        self.open()
        self.e.set_tool("note")
        self.click(0, 400, 600)
        QTest.keyClicks(self.c.box, "Check this")
        self.click(0, 100, 700)
        self.e.set_tool("select")
        QTest.mouseDClick(self.c.viewport(), Qt.LeftButton, Qt.NoModifier, self.view(0, 408, 608))
        self.click(0, 408, 608)
        QTest.mouseDClick(self.c.viewport(), Qt.LeftButton, Qt.NoModifier, self.view(0, 408, 608))
        self.assertEqual(self.c.box.toPlainText(), "Check this")
        self.c.box.setPlainText("Done")
        self.click(0, 100, 700)
        self.assertEqual(next(self.doc()[0].annots()).info["content"], "Done")

    def test_select_copy_and_find(self):
        self.open()
        x, y = self.spot("banana")
        self.drag(0, (x, y), (x + 1, y + 0.5))
        self.drag(0, (x - 40, y), (x + 5, y))
        self.key(Qt.Key_C, Qt.ControlModifier)
        self.assertIn("banana", app.clipboard().text())
        self.key(Qt.Key_F, Qt.ControlModifier)
        QTest.keyClicks(self.e.find_text, "banana")
        self.key(Qt.Key_Return)
        self.assertEqual(self.e.found.text(), "1 of 3")
        self.key(Qt.Key_Return)
        self.settle()
        self.assertEqual((self.e.found.text(), self.c.current), ("2 of 3", 1))
        self.assertFalse(self.c.found.path().isEmpty())
        self.e.rotate(90)
        self.assertEqual((self.e.found.text(), self.c.found.path().isEmpty()), ("", True))
        self.e.find_text.setFocus()
        self.key(Qt.Key_Return)
        self.assertIn("of 3", self.e.found.text())
        self.key(Qt.Key_Escape)
        self.assertTrue(self.e.findbar.isHidden())

    def test_cover_redact_crop(self):
        self.open()
        r = self.doc()[0].search_for("banana")[0]
        self.e.set_tool("whiteout")
        self.drag(0, (r.x0, r.y0 + 2), (r.x1, r.y1 - 2))
        self.assertIn("banana", self.doc()[0].get_text())
        self.e.set_tool("redact")
        self.drag(0, (r.x0, r.y0 + 2), (r.x1, r.y1 - 2))
        self.assertNotIn("banana", self.doc()[0].get_text())
        self.e.set_tool("crop")
        self.assertFalse(self.e.crop_all.isEnabled())
        self.drag(0, (50, 60), (400, 300))
        self.assertTrue(self.e.crop_all.isEnabled())
        self.e.crop_all.click()
        self.assertEqual({round(p.rect.width) for p in self.doc()}, {350})

    def test_forms(self):
        self.open()
        self.e.set_tool("text-field")
        self.drag(0, (300, 500), (450, 520))
        self.c.set_tool("check-field")
        self.click(0, 300, 560)
        self.e.set_tool("select")
        self.click(0, 370, 510)
        QTest.keyClicks(self.c.box, "Asha")
        self.key(Qt.Key_Return)
        self.click(0, 307, 567)
        self.assertEqual([w.field_value for w in self.doc()[0].widgets()][0], "Asha")
        self.assertNotIn([w.field_value for w in self.doc()[0].widgets()][1], (False, "Off"))

    def test_form_choice_with_an_ampersand(self):
        self.path = self.report()
        doc, field = pymupdf.open("pdf", self.path.read_bytes()), pymupdf.Widget()
        field.field_name, field.field_type, field.rect = "team", pymupdf.PDF_WIDGET_TYPE_COMBOBOX, pymupdf.Rect(300, 500, 450, 520)
        field.choice_values = ["Sales", "R&D"]
        doc[0].add_widget(field)
        doc.save(self.path)
        self.w.open_path(self.path)
        self.settle()
        shown = []

        def choose():
            menu = QApplication.activePopupWidget()
            shown.extend(a.text() for a in menu.actions())
            menu.actions()[1].trigger()
            menu.close()
        QTimer.singleShot(200, choose)
        self.click(0, 370, 510)
        self.assertEqual(shown, ["Sales", "R&&D"])   # one & alone would underline the next letter
        self.assertEqual(next(self.doc()[0].widgets()).field_value, "R&D")

    def test_answer_shown_on_two_pages(self):
        path = self.report(pages=2)
        doc = pymupdf.open(path)
        field = doc.get_new_xref()
        for n in (0, 1):
            edit.add_field(doc[n], "text", (300, 500, 450, 520))
        boxes = [next(doc[n].widgets()).xref for n in (0, 1)]
        doc.update_object(field, f"<</FT/Tx/T(name)/Kids[{boxes[0]} 0 R {boxes[1]} 0 R]>>")
        for x in boxes:
            doc.xref_set_key(x, "T", "null")
            doc.xref_set_key(x, "Parent", f"{field} 0 R")
        doc.xref_set_key(doc.pdf_catalog(), "AcroForm/Fields", f"[{field} 0 R]")
        self.path = self.dir / "form.pdf"
        doc.save(self.path)
        self.w.open_path(self.path)
        self.settle()
        old = self.c.items_[1].pixmap.cacheKey()
        self.click(0, 370, 510)
        QTest.keyClicks(self.c.box, "Asha")
        self.key(Qt.Key_Return)
        self.settle()
        self.assertNotEqual(self.c.items_[1].pixmap.cacheKey(), old)
        self.e.save()
        doc = pymupdf.open(self.path)
        look = int(doc.xref_get_key(next(doc[1].widgets()).xref, "AP/N")[1].split()[0])
        self.assertIn(b"Asha", doc.xref_stream(look))

    def test_place_picture_and_signature(self):
        self.open()
        photo = self.dir / "p.png"
        photo.write_bytes(picture())
        with mock.patch.object(QFileDialog, "getOpenFileName", lambda *a: (str(photo), "")):
            self.e.set_tool("image")
        self.click(1, 300, 600)
        before = self.c.placer.rect.center()
        a = self.c.mapFromScene(before)
        QTest.mousePress(self.c.viewport(), Qt.LeftButton, Qt.NoModifier, a)
        QTest.mouseMove(self.c.viewport(), a + QPoint(40, 30))
        QTest.mouseRelease(self.c.viewport(), Qt.LeftButton, Qt.NoModifier, a + QPoint(40, 30))
        self.assertGreater(self.c.placer.rect.center().x(), before.x() + 20)
        self.key(Qt.Key_Return)
        self.assertEqual(len(self.doc()[1].get_images()), 2)
        self.assertEqual(self.c.tool, "select")

        red, blue = self.dir / "red.png", self.dir / "blue.png"   # the second is chosen while the first still waits
        for path, size, color in ((red, (200, 100), "red"), (blue, (100, 200), "blue")):
            Image.new("RGB", size, color).save(path)
            with mock.patch.object(QFileDialog, "getOpenFileName", lambda *a: (str(path), "")):
                self.e.set_tool("image")
            self.click(1, 400, 200 if path is red else 700)
        self.key(Qt.Key_Return)
        self.assertEqual([(i["width"], i["height"]) for i in self.doc()[1].get_image_info()[-2:]], [(200, 100), (100, 200)])

        from ui.sign import SignDialog

        def draw():
            d = app.activeModalWidget()
            QTest.mousePress(d.pad, Qt.LeftButton, Qt.NoModifier, QPoint(100, 100))
            for x in range(110, 300, 10):
                QTest.mouseMove(d.pad, QPoint(x, 100 + x % 30))
            QTest.mouseRelease(d.pad, Qt.LeftButton, Qt.NoModifier, QPoint(300, 100))
            d.use()
        QTimer.singleShot(80, draw)
        self.e.set_tool("sign")
        self.click(2, 300, 700)
        self.key(Qt.Key_Return)
        self.assertEqual(len(self.doc()[2].get_images()), 2)
        # Paper around a photographed signature disappears.
        dialog = SignDialog()
        from PIL import ImageDraw
        im = Image.new("RGB", (600, 300), (225, 220, 210))
        ImageDraw.Draw(im).line((100, 150, 500, 170), (20, 20, 90), 6)
        im.save(self.dir / "sig.jpg")
        dialog.photo.load(str(self.dir / "sig.jpg"))
        got = dialog.photo.image()
        self.assertEqual(got.pixelColor(2, 2).alpha(), 0)
        self.assertLess(got.height(), 80)
        dialog.typed.text.setText("Asha")
        self.assertIsNotNone(dialog.typed.image())

    # ---- pages ----
    def names(self):
        return [p.get_text().split()[1] if p.get_text() else "-" for p in self.doc()]

    def test_page_overview(self):
        self.open(5)
        g = self.e.grid
        g.choose([0, 1])
        g.moved.emit([0, 1], 4)
        self.assertEqual(self.names(), ["3", "4", "1", "2", "5"])
        self.assertEqual(g.pages(), [2, 3])
        self.e.duplicate()
        self.assertEqual(self.names(), ["3", "4", "1", "2", "1", "2", "5"])
        g.choose([4, 5])
        g.setFocus()
        self.key(Qt.Key_Delete)
        self.assertEqual(self.names(), ["3", "4", "1", "2", "5"])
        g.choose([1])
        self.e.insert_blank()
        self.assertEqual(self.names(), ["3", "4", "-", "1", "2", "5"])
        g.choose([0])
        g.setFocus()
        self.e.rotate(90)
        self.assertEqual([p.rotation for p in self.doc()][:2], [90, 0])
        photo = self.dir / "p.jpg"
        photo.write_bytes(picture("JPEG"))
        g.choose([5])
        self.e.insert_from(str(photo))
        self.assertEqual(len(self.doc()), 7)
        photo.write_bytes(b"no picture")
        self.e.insert_from(str(photo))
        self.assertIn("p.jpg could not be read", self.w.toast.text.text())
        self.assertEqual(len(self.doc()), 7)
        with mock.patch.object(QFileDialog, "getSaveFileName", lambda *a: (str(self.dir / "some.pdf"), "")):
            g.choose([0, 3])
            self.e.extract()
        self.assertEqual(len(pymupdf.open(self.dir / "some.pdf")), 2)
        for _ in range(6):
            self.e.undo()
        self.assertEqual(self.names(), ["1", "2", "3", "4", "5"])
        self.assertFalse(self.e.file.dirty)

    def test_delete_a_page_on_the_way_to_it(self):
        self.open(4)
        self.c.fit_page("page")
        self.c.go_to(3)
        self.e.delete_pages()
        self.settle()
        self.assertEqual((self.names(), self.e.number.value()), (["1", "2", "3"], 3))

    def thumb(self, n, mod=Qt.NoModifier):
        self.e.grid.set_current(n)
        QTest.mouseClick(self.e.grid.viewport(), Qt.LeftButton, mod, self.e.grid.cell(n).center())

    def test_page_buttons_follow_the_page_being_read(self):
        self.open(8)
        g = self.e.grid
        self.thumb(7)
        self.settle()
        self.assertEqual(g.chosen, {7})
        self.c.go_to(3)
        self.settle()
        self.e.delete_pages()
        self.assertEqual(self.names(), ["1", "2", "3", "5", "6", "7", "8"])
        self.assertIn("Page 4 deleted", self.w.toast.text.text())
        for act in (self.e.insert_blank, lambda: self.e.move_pages([0], 2)):
            act()
            self.assertTrue(g.chosen)
            self.c.go_to(5)
            self.settle()
            self.assertEqual(g.pages(), [5])
        self.thumb(0)
        self.thumb(1, Qt.ControlModifier)   # picked on purpose
        self.c.go_to(5)
        self.settle()
        self.assertEqual(g.pages(), [0, 1])
        self.e.undo()
        self.assertEqual(g.pages(), [self.c.current])
        self.thumb(6)
        self.e.save()
        self.open(3)
        self.thumb(1, Qt.ShiftModifier)
        self.assertEqual(g.pages(), [0, 1])
        self.e.find()
        self.key(Qt.Key_Down, Qt.ControlModifier)
        self.assertEqual(self.names(), ["1", "2", "3"])

    def test_glide_ends_when_a_tool_is_chosen(self):
        self.open(8)
        self.thumb(3)
        self.key(Qt.Key_X)
        self.settle()
        self.assertEqual((self.c.current, self.e.grid.pages()), (3, [3]))

    def test_added_pages_keep_layers_hidden(self):
        self.open(1)
        other = pymupdf.open()
        other.new_page().insert_text((72, 100), "Internal", oc=other.add_ocg("Remarks", on=False))
        other.save(self.dir / "layers.pdf")
        for n in (1, 2):   # the second time there is a list to add to, which some programs keep apart
            self.e.insert_from(str(self.dir / "layers.pdf"))
            self.assertTrue(self.doc()[1].get_pixmap().is_unicolor)
            doc, listed = self.doc(), self.doc().get_new_xref()
            doc.update_object(listed, doc.xref_get_key(doc.pdf_catalog(), "OCProperties")[1])
            doc.xref_set_key(doc.pdf_catalog(), "OCProperties", f"{listed} 0 R")

    def test_drop_between_pages(self):
        self.open(4)
        self.e.organize(True)
        QTest.qWait(30)
        g = self.e.grid
        g.choose([0])
        cell = g.cell(2)
        g.dropEvent(QDropEvent(QPointF(cell.right() - 5, cell.center().y()), Qt.MoveAction, QMimeData(), Qt.LeftButton, Qt.NoModifier))
        QTest.qWait(30)
        self.assertEqual(self.names(), ["2", "3", "1", "4"])
        self.e.organize(False)

    def test_scrolling_and_zoom(self):
        self.open(6)
        self.assertIsNotNone(self.c.items_[0].pixmap)
        self.c.go_to(4)
        self.settle()
        self.assertEqual((self.c.current, self.e.number.value(), self.e.grid.current), (4, 5, 4))
        self.assertIsNotNone(self.c.items_[4].pixmap)
        self.c.set_zoom(2)
        self.settle()
        sharp = self.c.items_[self.c.current].pixmap.width()
        self.assertAlmostEqual(sharp, 595 * 2 * 96 / 72 * self.c.devicePixelRatioF(), delta=3)
        self.assertEqual(self.e.percent.text(), "200%")
        self.assertEqual(self.c.current, 4)

    def test_glide_ends_where_zooming_starts(self):
        self.open(12)
        self.c.go_to(6, smooth=False)
        self.settle()
        for stop in (lambda: self.c.set_zoom(self.c.zoom * 1.3), lambda: self.c.set_zoom(self.c.zoom / 1.3),
                     lambda: QTest.mouseClick(self.c.viewport(), Qt.MiddleButton, Qt.NoModifier, QPoint(300, 300))):
            self.key(Qt.Key_Down)
            stop()
            self.key(Qt.Key_Down)
            self.settle()
            self.assertEqual(self.c.current, 6)

    def test_links_to_named_places(self):
        path = self.report(pages=4)
        doc = pymupdf.open(path)
        doc.xref_set_key(doc.pdf_catalog(), "Dests", f"<</there[{doc[3].xref} 0 R/Fit]>>")
        doc[0].insert_link({"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(300, 500, 400, 520), "page": 1})
        link = doc[0].get_links()[-1]["xref"]
        doc.update_object(link, "<</Type/Annot/Subtype/Link/Rect[300 322 400 342]/Dest/there>>")
        self.path = self.dir / "links.pdf"
        doc.save(self.path)
        self.w.open_path(self.path)
        self.settle()
        self.click(0, 350, 510)
        self.settle()
        self.assertEqual(self.c.current, 3)

    # ---- files ----
    def answer(self, button):
        """Answer the next questions with this button; the texts are kept in self.asked."""
        self.asked = []
        patch = mock.patch.object(QMessageBox, "exec", lambda box: (self.asked.append(box.text()), button)[1])
        patch.start()
        self.addCleanup(patch.stop)

    def test_save_as_asks_before_replacing(self):
        self.open()
        other = self.report("other.pdf", 1)
        before = other.read_bytes()
        typed = [str(self.dir / "other"), str(self.dir / "other"), str(other), str(self.dir / "new")]
        with mock.patch.object(QFileDialog, "getSaveFileName", lambda *a: (typed.pop(0), "")):
            self.answer(QMessageBox.No)
            self.assertFalse(self.e.save_as())
            self.e.extract()
            self.assertEqual((len(self.asked), other.read_bytes()), (2, before))
            self.e.extract()   # with .pdf typed, the dialog itself has asked
            self.e.extract()
        self.assertEqual((len(self.asked), len(pymupdf.open(other)), (self.dir / "new.pdf").exists()), (2, 1, True))

    def test_newer_version_is_not_replaced_unasked(self):
        self.open()
        self.e.rotate(90)
        self.report("report.pdf", 5)   # another program, writing into the same file
        self.answer(QMessageBox.No)
        self.assertFalse(self.e.save())
        self.assertEqual(len(pymupdf.open(self.path)), 5)
        self.answer(QMessageBox.Yes)
        self.assertTrue(self.e.save())
        self.e.rotate(90)
        self.assertTrue(self.e.save())
        self.assertEqual((len(self.asked), len(pymupdf.open(self.path)), pymupdf.open(self.path)[0].rotation), (1, 3, 180))
        self.thumb(0)
        with mock.patch.object(QFileDialog, "getSaveFileName", lambda *a: (str(self.path), "")):
            self.e.extract()   # one page takes the place of the open file
        self.assertTrue(self.e.save())
        self.assertEqual((len(self.asked), len(pymupdf.open(self.path))), (2, 3))

    def test_signed_file(self):
        self.open()
        before = self.path.stat()
        self.assertTrue(self.e.save())
        after = self.path.stat()   # reading it may have changed st_atime
        self.assertEqual((after.st_ino, after.st_mtime_ns, after.st_size), (before.st_ino, before.st_mtime_ns, before.st_size))
        with mock.patch.object(type(self.e.file), "signed", True):
            self.e.delete_pages()
            QTest.qWait(1)
        self.assertIn("signature", self.w.toast.text.text())

    def test_delete_after_saving(self):
        self.open()
        self.e.set_tool("rect")
        for y in (500, 540, 580, 620):
            self.drag(0, (300, y), (380, y + 25))
        self.e.set_tool("select")
        self.click(0, 340, 512)
        self.key(Qt.Key_Delete)
        self.click(0, 340, 552)
        self.e.save()
        self.key(Qt.Key_Delete)
        self.assertEqual([round(a.rect.y0 / 10) * 10 for a in self.doc()[0].annots()], [580, 620])

    def test_locked_file(self):
        answers = iter([("wrong", True), ("pw", True)])
        with mock.patch.object(QInputDialog, "getText", lambda *a, **k: next(answers)):
            self.open(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="pw", owner_pw="boss")
        self.e.set_tool("edit")
        self.click(0, *self.spot("Chapter"))
        self.c.box.setText("Secret chapter")
        self.key(Qt.Key_Return)
        self.e.save()
        doc = pymupdf.open(self.path)
        self.assertTrue(doc.needs_pass and doc.authenticate("pw"))
        self.assertIn("Secret chapter", doc[0].get_text())
        self.e.undo()
        self.assertIn("Chapter 1", self.doc()[0].get_text())

    def test_unsaved_changes_are_asked_about(self):
        self.open()
        self.e.rotate(90)
        with mock.patch.object(QMessageBox, "exec", lambda *_: QMessageBox.Cancel):
            self.w.go_home()
            self.assertIs(self.w.stack.currentWidget(), self.e)
        with mock.patch.object(QMessageBox, "exec", lambda *_: QMessageBox.Discard):
            self.w.go_home()
        self.assertIs(self.w.stack.currentWidget(), self.w.home)
        self.assertEqual(pymupdf.open(self.path)[0].rotation, 0)
        self.assertEqual(self.w.recent()[0], str(self.path))

    @unittest.skipUnless(MAC, "only a Mac sends files this way")
    def test_files_opened_in_the_finder(self):
        app.window = self.w
        self.addCleanup(setattr, app, "window", None)
        one, two = self.report("one.pdf"), self.report("two.pdf")
        app.sendEvent(app, QFileOpenEvent(str(one)))
        wait(lambda: self.e.file)
        self.assertEqual(self.e.file.path, one)
        for path in (one, two):
            app.sendEvent(app, QFileOpenEvent(str(path)))
        wait(lambda: self.w.stack.currentWidget() is self.w.tools)
        self.assertEqual((self.w.tools.tool.id, self.w.tools.files), ("merge", [one, two]))

    @unittest.skipUnless(MAC, "only a Mac has a menu bar")
    def test_menu_bar(self):
        def commands(menu):
            for a in menu.actions():
                yield from commands(a.menu()) if a.menu() else [] if a.isSeparator() else [a]
        all_ = {a.text(): a for top in self.w.menuBar().actions() for a in commands(top.menu())}
        shortcuts = [a.shortcut().toString() for a in all_.values() if not a.shortcut().isEmpty()]
        self.assertEqual(len(shortcuts), len(set(shortcuts)))
        for name in ("Save", "Undo", "Find\u2026", "Page Overview"):
            self.assertFalse(all_[name].isEnabled(), name)
        self.open()
        self.assertTrue(all_["Find\u2026"].isEnabled())
        all_["Merge PDF"].trigger()
        self.assertEqual((self.w.tools.tool.id, self.w.tools.files), ("merge", [self.path]))
        for place in (self.e, self.w.home):   # one step back at a time
            all_["Close"].trigger()
            self.assertIs(self.w.stack.currentWidget(), place)
        self.assertLessEqual({t.name for t in TOOLS}, set(all_))

    def test_broken_file(self):
        bad = self.dir / "bad.pdf"
        bad.write_bytes(b"nope")
        self.w.open_path(bad)
        self.assertIn("could not be opened", self.w.toast.text.text())
        self.assertIsNone(self.e.file)
        good = self.report()
        good.write_bytes(good.read_bytes()[:-60])   # only its end is gone
        self.w.open_path(good)
        self.assertEqual(len(self.doc()), 3)
        self.assertIn("damaged", self.w.toast.text.text())

    @unittest.skipIf(os.geteuid() == 0, "root may read everything")
    def test_recent_file_in_a_locked_folder(self):
        (self.dir / "shared").mkdir()
        path = self.report("shared/report.pdf")
        self.w.open_path(path)
        self.addCleanup(path.parent.chmod, 0o700)
        path.parent.chmod(0)
        self.assertNotIn(str(path), Window().recent_there())
        self.w.open_path(path)
        self.assertIn("can't be found", self.w.toast.text.text())
        path.parent.chmod(0o700)
        path.chmod(0)
        self.w.open_path(path)
        self.assertIn("Permission denied", self.w.toast.text.text())

    def test_names_from_the_command_line(self):
        self.report("a.pdf")
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.dir)
        self.w.take_files(["a.pdf"])
        self.assertTrue(self.e.file.path.is_absolute())
        self.w.take_files(["a.pdf", "a.pdf"])
        self.assertEqual(self.w.tools.files, [self.e.file.path])

    def drop(self, widget, *paths):
        """Let go of files over a widget: the first one below the mouse that takes files gets them."""
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
        while not widget.acceptDrops():
            widget = widget.parentWidget()
        widget.dropEvent(QDropEvent(QPointF(5, 5), Qt.CopyAction, data, Qt.LeftButton, Qt.NoModifier))
        QTest.qWait(5)

    def test_dropped_files_and_folders(self):
        self.open()
        folder = self.dir / "papers"
        folder.mkdir()
        one = self.report("papers/one.pdf")
        (folder / "._one.pdf").write_bytes(b"what a Mac leaves on other disks")
        self.drop(self.c.viewport(), one)
        self.assertEqual(self.e.file.path, one)
        two = self.report("papers/two.pdf")
        self.drop(self.w, folder)
        t = self.w.tools
        self.assertEqual((t.tool.id, t.files), ("merge", [one, two]))
        one.unlink()
        self.drop(t.drop, self.path)
        self.assertEqual((t.files, t.list.count()), ([two, self.path], 2))
        self.assertIn("one.pdf is not there", self.w.toast.text.text())
        photo = folder / "photo.png"
        photo.write_bytes(picture())
        self.w.show_page(self.e)
        self.drop(self.w, folder)
        self.assertEqual((t.tool.id, t.files), ("merge", [photo, two]))

    # ---- tools ----
    def test_every_tool_screen_opens(self):
        with mock.patch("core.to_pdf.scanners", lambda: [("x", "Test scanner")]), mock.patch("ui.window.program", lambda name: name):
            for t in (t for t in TOOLS if t.run):
                self.w.open_tool(t.id)
                self.assertEqual(set(self.w.tools.values()), {o.key for o in t.options}, t.id)
                self.assertEqual(self.w.tools.go.isEnabled(), not t.files, t.id)

    def test_run_a_tool(self):
        a, b = self.report("a.pdf", 2), self.report("b.pdf", 1)
        t = self.w.tools
        self.w.take_files([str(a), str(b)])
        self.assertEqual(t.tool.id, "merge")
        t.shift(b, -1)
        t.go.click()
        wait(lambda: t.process is None)
        self.assertEqual(t.left.currentIndex(), 2)
        self.assertEqual(len(pymupdf.open(self.dir / "Merged.pdf")), 3)
        self.w.open_path(self.dir / "Merged.pdf")
        self.assertIs(self.w.stack.currentWidget(), self.e)

    def test_tool_asks_for_password(self):
        path = self.report("lock.pdf", encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="pw", owner_pw="pw")
        t = self.w.tools
        self.w.open_tool("unlock", [path])
        with mock.patch.object(QInputDialog, "getText", lambda *a, **k: ("pw", True)):
            t.run()
            wait(lambda: t.left.currentIndex() == 2)
        self.assertFalse(pymupdf.open(self.dir / "lock - unlocked.pdf").needs_pass)

    def test_cancel_and_errors(self):
        path = self.report()
        t = self.w.tools
        self.w.open_tool("remove", [path])
        t.run()
        wait(lambda: t.process is None)
        self.assertTrue(t.failed)
        t._again()
        self.assertEqual(t.files, [path])
        self.w.open_tool("pdf-word", [path])
        t.run()
        scratch = Path(t.temp.name)
        t.cancel()
        self.assertEqual((t.left.currentIndex(), t.process, scratch.exists()), (0, None, False))

    def test_a_run_that_is_stopped_leaves_nothing(self):
        path, t = self.report("big.pdf", 150), self.w.tools
        before = set(self.dir.iterdir())
        for stop in (t.cancel, t.leave):
            self.w.open_tool("split", [path])
            t.run()
            wait(lambda: len(t.made) > 5)
            (t.made[-1].parent / f".edit-pdf-{t.pid}-half").touch()   # as when it is stopped while writing
            self.answer(QMessageBox.No)
            for leave in (lambda: self.w.open_tool("merge"), t.leave, self.w.close):
                leave()
                self.assertEqual((t.tool.id, bool(t.process), self.w.isVisible()), ("split", True, True))
            self.answer(QMessageBox.Yes)
            stop()
            self.assertEqual((set(self.dir.iterdir()), t.process), (before, None))
            self.assertIn("Nothing was saved", self.w.toast.text.text())
        self.assertIs(self.w.stack.currentWidget(), self.w.home)

    def test_back_to_the_open_file(self):
        path, t = self.report("big.pdf", 150), self.w.tools
        self.answer(QMessageBox.No)
        for close, back in ((lambda: None, self.e), (self.w.go_home, self.w.home)):
            self.w.open_tool("split", [path])
            t.run()
            self.open()
            close()
            self.w.open_tool("merge")   # not stopped, so the running tool is shown
            self.assertEqual((self.w.stack.currentWidget(), t.tool.id), (t, "split"))
            t.cancel()
            t.leave()
            self.assertIs(self.w.stack.currentWidget(), back)

    def test_files_made_before_a_problem(self):
        good, bad, t = self.report("good.pdf"), self.dir / "bad.pdf", self.w.tools
        bad.write_bytes(b"nope")
        lock = self.report("lock.pdf", encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="pw", owner_pw="pw")
        self.w.open_tool("rotate", [good, lock])
        with mock.patch.object(QInputDialog, "getText", lambda *a, **k: ("", False)):
            t.run()
            wait(lambda: t.process is None)
        self.assertFalse((self.dir / "good - rotated.pdf").exists())
        self.w.open_tool("rotate", [good, bad])
        t.run()
        wait(lambda: t.process is None)
        self.assertTrue(t.failed)
        said = [w.text() for w in t.done.findChildren(QLabel)]
        self.assertIn("good - rotated.pdf", said)
        self.assertIn("bad.pdf is damaged. Repair PDF may be able to rescue it.", said)

    def test_questions_on_a_terminal(self):
        for option, answer in (("--version", f"{Window.NAME} {version()}"), ("--help", "Usage: edit-pdf")):
            with mock.patch.object(sys, "argv", ["edit-pdf", option]), contextlib.redirect_stdout(io.StringIO()) as said:
                main()
            self.assertIn(answer, said.getvalue())

    def test_search_tools(self):
        h = self.w.home
        for word, first in (("shrink", "compress"), ("recognize", "ocr"), ("password", "protect"), ("jpg", "img-pdf"), ("combine", "merge")):
            h.search.setText(word)
            seen = [c.tool.id for _, _, cards in h.sections.values() for c in cards if not c.isHidden()]
            self.assertIn(first, seen)

    def test_theme_switch(self):
        self.open()
        self.w.open_tool("rotate")
        choice = self.w.tools.findChild(Segmented)
        marks = [a for a in self.w.findChildren(QAction) if a.data()]   # in the menu bar of a Mac
        self.assertEqual(len(marks), len(TOOLS) if MAC else 0)
        for dark in (True, False):
            with mock.patch.object(theme, "is_dark", lambda d=dark: d):
                self.w.recolor()
            QTest.qWait(10)
            self.assertEqual(choice.grab().toImage().pixelColor(choice.width() // 2, 1).name(), theme.C["hover"])
            for a in marks:
                self.assertEqual(a.icon().pixmap(20).toImage(), theme.icon(a.data()).pixmap(20).toImage())
        self.assertEqual(theme.C["bg"], theme.LIGHT["bg"])

    def test_asking_leaves_turned_pages_alone(self):
        self.path = self.report()
        doc = pymupdf.open("pdf", self.path.read_bytes())
        doc[0].set_rotation(90)
        doc.save(self.path)
        self.w.open_path(self.path)
        self.settle()
        self.assertIn("banana", self.e.assistant.get_pages()[0])
        self.assertEqual(self.doc()[0].rotation, 90)

    def test_assistant(self):
        self.open()
        a = self.e.assistant
        self.e.show_assistant(True)
        with mock.patch("core.ai.answer", lambda pages, history, q, server, text, stop: f"{len(pages)} pages, {q}"):
            a.input.setText("How long?")
            a.ask()
            wait(lambda: a.stop_ is None)
        self.assertEqual(a.reply.text(), "3 pages, How long?")
        self.assertIs(a.get_pages(), a.get_pages())   # read once
        self.e.delete_pages()
        self.assertEqual(len(a.get_pages()), 2)
        with mock.patch("ui.assistant.Assistant.server", lambda _: "http://127.0.0.1:9"):
            a.summarize()
            wait(lambda: a.stop_ is None)
        self.assertIn("LM Studio", a.reply.text())
        self.assertIn("this computer", a.runs.text())
        self.assertIn("nothing is sent", a.hint.text())
        for typed, saved in ((" 192.168.1.5:1234/v1/ ", "http://192.168.1.5:1234"), ("https://ai.example.com/", "https://ai.example.com"), ("[1", "http://[1")):
            with mock.patch.object(QInputDialog, "getText", return_value=(typed, True)):
                a.set_server()
            self.assertEqual(a.server(), saved)
            self.assertIn("another computer", a.runs.text())
            self.assertIn(f"sent to the AI server at {saved}.", a.hint.text())
        a._bubble("https://" + "a" * 90 + ".example.com", "hint")   # too long for a line, but the rest stays readable
        QTest.qWait(50)
        self.assertEqual(a.scroll.widget().width(), a.scroll.viewport().width())
        asked = []

        def slowly(pages, history, question, server, text, stop):
            asked.append(server)
            while not stop():
                time.sleep(0.01)
            asked.append("stopped")
        with mock.patch("core.ai.answer", slowly), mock.patch.object(QInputDialog, "getText", return_value=("[1", True)):
            a.input.setText("Who reads this?")
            a.ask()
            wait(lambda: asked)
            a.set_server()   # the old server must not get any more of the text
            wait(lambda: len(asked) == 2)
        self.assertIsNone(a.stop_)
        with mock.patch.object(QInputDialog, "getText", return_value=("", True)):   # nothing typed: it stays as it was
            a.set_server()
        self.assertEqual(a.server(), "http://[1")
        QSettings().remove("ai_server")
        a.reset()
        self.assertIn("this computer", a.runs.text())


if __name__ == "__main__":
    unittest.main()
