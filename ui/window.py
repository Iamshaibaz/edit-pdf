"""The main window: start page, tools and editor, and moving between them."""
from pathlib import Path

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QSettings
from PySide6.QtGui import QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QGraphicsOpacityEffect, QInputDialog, QLineEdit, QMainWindow, QMessageBox, QStackedWidget,
)

from core.document import NeedPassword, PdfFile
from core.registry import BY_ID
from core.to_pdf import ALL, ext

from . import theme
from .editor import Editor
from .home import Home
from .toolpage import ToolPage
from .widgets import IconButton, Toast, shortcut


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Edit-PDF")
        self.setMinimumSize(1080, 640)
        self.resize(1320, 860)
        if box := QSettings().value("window"):
            self.restoreGeometry(box)
        self.setAcceptDrops(True)
        self.stack = QStackedWidget()
        self.setCentralWidget(self.stack)
        self.toast = Toast(self)
        self._pages()
        QShortcut(QKeySequence("Ctrl+O"), self, self.choose_file)
        QShortcut(QKeySequence("Ctrl+Q"), self, self.close)
        shortcut(self.tools, "Escape", self.tools.leave)
        QGuiApplication.styleHints().colorSchemeChanged.connect(self.recolor)

    def _pages(self):
        self.home, self.editor, self.tools = Home(), Editor(), ToolPage()
        for w in (self.home, self.editor, self.tools):
            self.stack.addWidget(w)
        self.home.open_file.connect(self.choose_file)
        self.home.open_recent.connect(self.open_path)
        self.home.open_tool.connect(self.open_tool)
        self.editor.home.connect(self.go_home)
        self.editor.said.connect(self.say)
        self.editor.title_changed.connect(self._title)
        self.editor.saved.connect(self.remember)
        self.tools.back.connect(lambda: self.show_page(self.editor if self.from_editor else self.home))
        self.tools.edit.connect(self.open_path)
        self.tools.said.connect(self.say)
        self.from_editor = False
        self.show_recent()

    def say(self, text, kind="check"):
        self.toast.say(text, kind)

    def show_page(self, page):
        if self.stack.currentWidget() is page:
            return
        self.stack.setCurrentWidget(page)
        fade = QGraphicsOpacityEffect(page)
        page.setGraphicsEffect(fade)
        run = QPropertyAnimation(fade, b"opacity", page, duration=170, startValue=0.0, endValue=1.0, easingCurve=QEasingCurve(QEasingCurve.OutCubic))
        run.finished.connect(lambda: page.setGraphicsEffect(None))   # the effect would slow scrolling down
        run.start(QPropertyAnimation.DeleteWhenStopped)
        self._title()

    def _title(self):
        f = self.editor.file
        if self.stack.currentWidget() is self.editor and f:
            self.setWindowTitle(f"{f.path.name if f.path else 'Untitled.pdf'}{' *' if f.dirty else ''} - Edit-PDF")
        else:
            self.setWindowTitle("Edit-PDF")

    def go_home(self):
        """Back to the tools; the open file stays open and is offered again under Recent."""
        self.editor.canvas.finish()
        if self.leave_file():
            self.editor.file = None
            self.show_recent()
            self.show_page(self.home)

    # ---- recent files ----
    def remember(self, path):
        paths = [str(path)] + [p for p in self.recent() if p != str(path)]
        QSettings().setValue("recent", paths[:12])
        self.show_recent()

    def recent(self):
        value = QSettings().value("recent", [])
        return [value] if isinstance(value, str) else list(value or [])

    def show_recent(self):
        self.home.set_recent([p for p in self.recent() if Path(p).exists()])

    # ---- opening ----
    def leave_file(self):
        """Ask about unsaved changes. False means stay."""
        self.editor.canvas.finish()
        f = self.editor.file
        if not f or not f.dirty or not f.can_undo and not f.path:
            return True
        box = QMessageBox(QMessageBox.Question, "Edit-PDF", f"Save changes to {f.path.name if f.path else 'this new PDF'}?",
                          QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, self)
        box.setDefaultButton(QMessageBox.Save)
        answer = box.exec()
        return answer == QMessageBox.Discard or answer == QMessageBox.Save and self.editor.save()

    def choose_file(self, start=""):
        kinds = "PDF (*.pdf)" if start else "PDF (*.pdf);;Everything that can become a PDF (" + " ".join(f"*.{k}" for k in sorted(ALL)) + ")"
        path, _ = QFileDialog.getOpenFileName(self, "Open", QSettings().value("folder", ""), kinds)
        if path:
            self.open_path(path, start)

    def open_path(self, path, start=""):
        path = Path(path)
        if not path.is_file():
            self.say(f"{path.name} is not there any more", "close")
            return self.show_recent()
        if ext(path) != "pdf":
            return self.convert_first(path)
        if not self.leave_file():
            return
        password, wrong = "", False
        while True:
            try:
                file = PdfFile.open(path, password)
                break
            except NeedPassword as ex:
                wrong = ex.wrong
                password, ok = QInputDialog.getText(self, "Password", ("That password is not right. " if wrong else "")
                                                    + f"Password for {path.name}:", QLineEdit.Password)
                if not ok or not password:
                    return
            except Exception:
                self.say(f"{path.name} could not be opened. Repair PDF may be able to rescue it.", "close")
                return
        QSettings().setValue("folder", str(path.parent))
        self.remember(path)
        self.show_editor(file, start)

    def convert_first(self, path):
        tool = next((t for t in ("img-pdf", "word-pdf", "ppt-pdf", "excel-pdf", "web-pdf", "book-pdf", "text-pdf", "any-pdf")
                     if ext(path) in BY_ID[t].takes), None)
        if not tool:
            return self.say(f"{path.name} can't be turned into a PDF", "close")
        self.open_tool(tool, [path])

    def show_editor(self, file, start=""):
        self.show_page(self.editor)
        QApplication.processEvents()   # the pages need the final window size to fit
        self.editor.show_file(file, start)
        self._title()

    def open_tool(self, tool, files=()):
        spec = BY_ID[tool]
        if spec.editor == "blank":
            if self.leave_file():
                self.show_editor(PdfFile.blank())
        elif spec.editor:
            self.choose_file(spec.editor)
        else:
            self.from_editor = self.stack.currentWidget() is self.editor
            self.tools.start(spec, files)
            self.show_page(self.tools)

    # ---- dropping files ----
    def dragEnterEvent(self, e):
        paths = [Path(u.toLocalFile()) for u in e.mimeData().urls() if u.isLocalFile()]
        if paths and any(p.is_dir() or ext(p) in ALL for p in paths):
            e.acceptProposedAction()
            self._hot(True)

    def dragLeaveEvent(self, _):
        self._hot(False)

    def _hot(self, on):
        self.home.drop.set_hot(on)
        self.tools.drop.set_hot(on)

    def dropEvent(self, e):
        self._hot(False)
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        e.acceptProposedAction()
        self.take_files(paths)

    def take_files(self, paths):
        here = self.stack.currentWidget()
        if here is self.tools and self.tools.tool.takes and not self.tools.process:
            self.tools.add(paths)
        elif len(paths) == 1:
            self.open_path(paths[0])
        elif paths:
            self.open_tool("merge" if all(ext(p) == "pdf" for p in paths) else "any-pdf", paths)

    # ---- window ----
    def recolor(self, *_):
        """The desktop switched between light and dark."""
        theme.apply(QApplication.instance())
        for b in self.findChildren(IconButton):
            b.recolor()
        self.editor.canvas.recolor()
        if self.editor.file:
            self.editor._show_tool(self.editor.canvas.tool)
        self.home.drop.recolor()
        for w in self.findChildren(type(self.home)):
            w.update()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.toast.place()

    def closeEvent(self, e):
        if self.leave_file():
            self.tools.cancel()
            self.editor.assistant.halt()
            QSettings().setValue("window", self.saveGeometry())
            e.accept()
        else:
            e.ignore()
