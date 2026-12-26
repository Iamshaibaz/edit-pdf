#!/usr/bin/env python3
"""Edit-PDF: a small PDF editor for Linux (PySide6 + PyMuPDF)."""
import sys
from pathlib import Path

import pymupdf
from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QAction, QActionGroup, QIcon, QImage, QKeySequence, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QGraphicsPixmapItem, QGraphicsPolygonItem,
    QGraphicsRectItem, QGraphicsScene, QGraphicsView, QInputDialog, QLabel, QListWidget,
    QMainWindow, QMessageBox, QSplitter, QToolBar,
)

import textedit

HIGHLIGHT = (1, 0.9, 0)
FONT_SIZE = 14


def to_pixmap(page, zoom):
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    img = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format_RGB888)
    return QPixmap.fromImage(img.copy())


class PageView(QGraphicsView):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.setScene(QGraphicsScene(self))
        self.item = QGraphicsPixmapItem()
        self.item.setTransformationMode(Qt.SmoothTransformation)
        self.scene().addItem(self.item)
        self.setBackgroundBrush(Qt.darkGray)
        self.setFrameShape(QGraphicsView.NoFrame)
        self.start = None
        self.band = None
        self.outline = QGraphicsPolygonItem()   # the line the Edit text tool would open
        self.outline.setPen(QPen(Qt.blue, 1))
        self.scene().addItem(self.outline)
        self.setMouseTracking(True)

    def set_pixmap(self, pm):
        self.outline.setPolygon(QPolygonF())
        self.item.setPixmap(pm)
        self.scene().setSceneRect(QRectF(pm.rect()))

    def mousePressEvent(self, e):
        if self.win.tool == "pan" or e.button() != Qt.LeftButton:
            return super().mousePressEvent(e)
        self.start = self.mapToScene(e.position().toPoint())
        if self.win.tool in ("highlight", "erase"):
            self.band = QGraphicsRectItem()
            self.band.setPen(QPen(Qt.red, 1, Qt.DashLine))
            self.scene().addItem(self.band)

    def mouseMoveEvent(self, e):
        if self.band is not None:
            cur = self.mapToScene(e.position().toPoint())
            self.band.setRect(QRectF(self.start, cur).normalized())
        elif self.win.tool == "edit":
            self.outline.setPolygon(
                self.win.outline_at(self.mapToScene(e.position().toPoint())))
        else:
            super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        if self.start is None:
            return super().mouseReleaseEvent(e)
        end = self.mapToScene(e.position().toPoint())
        start, self.start = self.start, None
        if self.band is not None:
            self.scene().removeItem(self.band)
            self.band = None
        self.win.apply_tool(start, end)

    def wheelEvent(self, e):
        if e.modifiers() & Qt.ControlModifier:
            self.win.zoom_by(1.15 if e.angleDelta().y() > 0 else 1 / 1.15)
        else:
            super().wheelEvent(e)


class EditPDF(QMainWindow):
    def __init__(self):
        super().__init__()
        self.resize(1200, 800)
        self.setAcceptDrops(True)
        self.doc = None
        self.path = None
        self.page_no = 0
        self.zoom = 1.3
        self.tool = "pan"
        self.undo_stack = []
        self.dirty = False
        self.lines = None   # text lines of the page on screen, found when first needed

        self.thumbs = QListWidget()
        self.thumbs.setIconSize(QSize(110, 150))
        self.thumbs.setMaximumWidth(170)
        self.thumbs.currentRowChanged.connect(self.goto)
        self.view = PageView(self)
        split = QSplitter()
        split.addWidget(self.thumbs)
        split.addWidget(self.view)
        split.setStretchFactor(1, 1)
        self.setCentralWidget(split)
        self.status = QLabel("Open a PDF with Ctrl+O, or drop one here")
        self.statusBar().addWidget(self.status)
        self.build_menus()
        self.refresh()

    # ---- UI ----
    def act(self, text, keys, fn, menu=None, tool=None):
        a = QAction(text, self)
        if keys:
            a.setShortcuts([QKeySequence(k) for k in keys])
        a.triggered.connect(fn)
        if menu:
            menu.addAction(a)
        if tool:
            tool.addAction(a)
        return a

    def build_menus(self):
        mb = self.menuBar()
        f = mb.addMenu("&File")
        self.act("Open...", ["Ctrl+O"], self.open_dialog, f)
        self.save_act = self.act("Save", ["Ctrl+S"], self.save, f)
        self.act("Save as...", ["Ctrl+Shift+S"], self.save_as, f)
        f.addSeparator()
        self.act("Quit", ["Ctrl+Q"], self.close, f)

        e = mb.addMenu("&Edit")
        self.act("Undo", ["Ctrl+Z"], self.undo, e)
        e.addSeparator()
        self.act("Rotate page right", ["R"], lambda: self.rotate(90), e)
        self.act("Rotate page left", ["Shift+R"], lambda: self.rotate(-90), e)
        self.act("Move page up", ["Ctrl+Up"], lambda: self.move(-1), e)
        self.act("Move page down", ["Ctrl+Down"], lambda: self.move(1), e)
        self.act("Delete page", ["Delete"], self.delete_page, e)
        self.act("Insert pages from PDF...", ["Ctrl+I"], self.insert_pdf, e)

        v = mb.addMenu("&View")
        self.act("Previous page", ["PgUp", "Left"], lambda: self.step(-1), v)
        self.act("Next page", ["PgDown", "Right"], lambda: self.step(1), v)
        self.act("Zoom in", ["+", "="], lambda: self.zoom_by(1.25), v)
        self.act("Zoom out", ["-"], lambda: self.zoom_by(0.8), v)
        self.act("Fit width", ["F"], self.fit_width, v)

        tb = QToolBar("Tools")
        tb.setMovable(False)
        self.addToolBar(tb)
        group = QActionGroup(self)
        for name, label, key in [
            ("pan", "Hand", "H"), ("edit", "Edit text", "X"), ("text", "Add text", "T"),
            ("highlight", "Highlight", "L"), ("erase", "Erase area", "E"),
        ]:
            a = self.act(label, [key], lambda _=False, n=name: self.set_tool(n), None, tb)
            a.setCheckable(True)
            a.setChecked(name == "pan")
            a.setData(name)
            group.addAction(a)
        self.tool_group = group

    def set_tool(self, name):
        self.tool = name
        self.view.outline.setPolygon(QPolygonF())
        self.view.setDragMode(
            QGraphicsView.ScrollHandDrag if name == "pan" else QGraphicsView.NoDrag)
        self.view.viewport().setCursor(
            Qt.OpenHandCursor if name == "pan" else Qt.CrossCursor)
        for a in self.tool_group.actions():
            a.setChecked(a.data() == name)

    # ---- file handling ----
    def open_dialog(self):
        if not self.confirm_discard():
            return
        p, _ = QFileDialog.getOpenFileName(self, "Open PDF", "", "PDF (*.pdf)")
        if p:
            self.open_path(Path(p))

    def open_path(self, path):
        try:
            doc = pymupdf.open(str(path))
            if doc.needs_pass:
                pw, ok = QInputDialog.getText(self, "Password", "This PDF is locked. Password:")
                if not ok or not doc.authenticate(pw):
                    QMessageBox.warning(self, "Edit-PDF", "Wrong password.")
                    return
        except Exception as ex:
            QMessageBox.warning(self, "Edit-PDF", f"Cannot open {path.name}:\n{ex}")
            return
        self.doc, self.path = doc, path
        self.undo_stack.clear()
        self.dirty = False
        self.page_no = 0
        self.rebuild_thumbs()
        self.refresh()

    def save(self):
        if self.doc is None:
            return
        if self.path is None:
            return self.save_as()
        self.write(self.path)

    def save_as(self):
        if self.doc is None:
            return
        p, _ = QFileDialog.getSaveFileName(
            self, "Save PDF", str(self.path or "edited.pdf"), "PDF (*.pdf)")
        if p:
            self.write(Path(p if p.lower().endswith(".pdf") else p + ".pdf"))

    def write(self, path):
        try:
            data = self.doc.tobytes(garbage=3, deflate=True)
            path.write_bytes(data)
        except Exception as ex:
            QMessageBox.warning(self, "Edit-PDF", f"Could not save:\n{ex}")
            return
        self.path = path
        self.dirty = False
        self.refresh()

    def confirm_discard(self):
        if self.doc is None or not self.dirty:
            return True
        r = QMessageBox.question(
            self, "Edit-PDF", "You have unsaved changes. Discard them?",
            QMessageBox.Discard | QMessageBox.Cancel)
        return r == QMessageBox.Discard

    def closeEvent(self, e):
        e.accept() if self.confirm_discard() else e.ignore()

    # ---- editing ----
    def change(self):
        """Call before each edit so it can be undone."""
        self.undo_stack.append((self.doc.tobytes(), self.page_no))
        del self.undo_stack[:-30]
        self.dirty = True

    def undo(self):
        if not self.undo_stack:
            return
        data, page = self.undo_stack.pop()
        self.doc = pymupdf.open("pdf", data)
        self.page_no = min(page, len(self.doc) - 1)
        self.dirty = bool(self.undo_stack)
        self.rebuild_thumbs()
        self.refresh()

    def apply_tool(self, a, b):
        if self.doc is None or self.tool == "pan":
            return
        page = self.doc[self.page_no]
        s = self.zoom
        p1 = pymupdf.Point(a.x() / s, a.y() / s) * page.derotation_matrix
        p2 = pymupdf.Point(b.x() / s, b.y() / s) * page.derotation_matrix
        rect = pymupdf.Rect(p1, p2).normalize()
        if self.tool == "edit":
            return self.edit_text(p2)
        if self.tool == "text":
            text, ok = QInputDialog.getMultiLineText(self, "Add text", "Text:")
            if not ok or not text.strip():
                return
            self.change()
            page.insert_text(p1, text, fontsize=FONT_SIZE, fontname="helv")
        elif rect.width < 3 or rect.height < 3:
            return
        elif self.tool == "highlight":
            self.change()
            page.draw_rect(rect, color=None, fill=HIGHLIGHT, fill_opacity=0.4)
        elif self.tool == "erase":
            self.change()
            page.add_redact_annot(rect, fill=(1, 1, 1))
            page.apply_redactions()
        self.refresh(thumb=True)

    def page_lines(self):
        if self.lines is None:
            self.lines = textedit.page_lines(self.doc[self.page_no])
        return self.lines

    def outline_at(self, pos):
        """Box around the text line under the mouse, in view coordinates."""
        if self.doc is None:
            return QPolygonF()
        page = self.doc[self.page_no]
        point = pymupdf.Point(pos.x() / self.zoom, pos.y() / self.zoom) * page.derotation_matrix
        line = textedit.line_at(self.page_lines(), point)
        if line is None:
            return QPolygonF()
        r = (line.bbox * page.rotation_matrix).normalize() * self.zoom
        return QPolygonF(QRectF(r.x0, r.y0, r.width, r.height))

    def edit_text(self, point):
        line = textedit.line_at(self.page_lines(), point)
        if line is None:
            if self.page_lines():
                self.status.setText("No text there. Point at a line until a blue box appears.")
            else:
                QMessageBox.information(
                    self, "Edit-PDF", "This page has no editable text. It is probably a "
                    "scan, which is a picture of the page.")
            return
        dlg = QInputDialog(self)
        dlg.setWindowTitle("Edit text")
        dlg.setLabelText("Change the text (leave empty to delete the line):")
        dlg.setTextValue(line.text)
        dlg.resize(700, dlg.sizeHint().height())
        if not dlg.exec() or dlg.textValue() == line.text:
            return
        was_dirty = self.dirty
        self.change()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            res = textedit.replace_line(
                self.undo_stack[-1][0], self.page_no, line, dlg.textValue())
        except Exception as ex:
            self.undo_stack.pop()
            self.dirty = was_dirty
            QApplication.restoreOverrideCursor()
            why = str(ex) if isinstance(ex, textedit.EditError) else f"Could not edit this text:\n{ex}"
            QMessageBox.warning(self, "Edit-PDF", why)
            return
        QApplication.restoreOverrideCursor()
        self.doc = res.doc
        self.refresh(thumb=True)
        notes = []
        if res.scale < 1:
            notes.append(f"text shrunk to {round(res.scale * 100)}% to fit")
        if res.substitutes:
            notes.append("similar font used: " + ", ".join(res.substitutes))
        if notes:
            self.status.setText(self.status.text() + "   Edited; " + "; ".join(notes))

    def rotate(self, deg):
        if self.doc is None:
            return
        self.change()
        page = self.doc[self.page_no]
        page.set_rotation((page.rotation + deg) % 360)
        self.refresh(thumb=True)

    def move(self, d):
        if self.doc is None:
            return
        to = self.page_no + d
        if not 0 <= to < len(self.doc):
            return
        self.change()
        self.doc.move_page(self.page_no, to if d < 0 else to + 1)
        self.page_no = to
        self.rebuild_thumbs()
        self.refresh()

    def delete_page(self):
        if self.doc is None:
            return
        if len(self.doc) == 1:
            QMessageBox.information(self, "Edit-PDF", "A PDF needs at least one page.")
            return
        self.change()
        self.doc.delete_page(self.page_no)
        self.page_no = min(self.page_no, len(self.doc) - 1)
        self.rebuild_thumbs()
        self.refresh()

    def insert_pdf(self):
        if self.doc is None:
            return
        p, _ = QFileDialog.getOpenFileName(self, "Insert pages from", "", "PDF (*.pdf)")
        if not p:
            return
        try:
            other = pymupdf.open(p)
            self.change()
            self.doc.insert_pdf(other, start_at=self.page_no + 1)
        except Exception as ex:
            QMessageBox.warning(self, "Edit-PDF", f"Cannot insert:\n{ex}")
            return
        self.page_no += 1
        self.rebuild_thumbs()
        self.refresh()

    # ---- navigation / drawing ----
    def goto(self, row):
        if self.doc is not None and 0 <= row < len(self.doc) and row != self.page_no:
            self.page_no = row
            self.refresh()

    def step(self, d):
        if self.doc is not None:
            self.thumbs.setCurrentRow(max(0, min(len(self.doc) - 1, self.page_no + d)))

    def zoom_by(self, f):
        self.zoom = max(0.2, min(6.0, self.zoom * f))
        self.refresh()

    def fit_width(self):
        if self.doc is None:
            return
        w = self.view.viewport().width() - 20
        self.zoom = w / self.doc[self.page_no].rect.width
        self.refresh()

    def rebuild_thumbs(self):
        self.thumbs.blockSignals(True)
        self.thumbs.clear()
        for i in range(len(self.doc)):
            self.thumbs.addItem(str(i + 1))
            self.set_thumb(i)
        self.thumbs.setCurrentRow(self.page_no)
        self.thumbs.blockSignals(False)

    def set_thumb(self, i):
        pm = to_pixmap(self.doc[i], 0.25)
        self.thumbs.item(i).setIcon(QIcon(pm))

    def refresh(self, thumb=False):
        self.lines = None
        if self.doc is None:
            self.setWindowTitle("Edit-PDF")
            return
        self.view.set_pixmap(to_pixmap(self.doc[self.page_no], self.zoom))
        if thumb:
            self.set_thumb(self.page_no)
        self.thumbs.blockSignals(True)
        self.thumbs.setCurrentRow(self.page_no)
        self.thumbs.blockSignals(False)
        name = self.path.name if self.path else "Untitled"
        self.setWindowTitle(f"{name}{' *' if self.dirty else ''} - Edit-PDF")
        self.status.setText(
            f"Page {self.page_no + 1} of {len(self.doc)}   {round(self.zoom * 100)}%")

    # ---- drag and drop ----
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        for url in e.mimeData().urls():
            p = Path(url.toLocalFile())
            if p.suffix.lower() == ".pdf" and self.confirm_discard():
                self.open_path(p)
                break


def main():
    app = QApplication(sys.argv)
    w = EditPDF()
    w.show()
    w.set_tool("pan")
    if len(sys.argv) > 1:
        w.open_path(Path(sys.argv[1]))
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
