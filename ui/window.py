"""The main window: start page, tools and editor, and moving between them."""
import os
from pathlib import Path

from PySide6.QtCore import QEasingCurve, QProcess, QPropertyAnimation, QSettings, QTimer
from PySide6.QtGui import QAction, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QGraphicsOpacityEffect, QInputDialog, QLineEdit, QMainWindow, QMessageBox, QPushButton,
    QStackedWidget,
)

from core.document import NeedPassword, PdfFile
from core.registry import BY_ID
from core.system import MAC, program
from core.to_pdf import ALL, ext

from . import theme
from .editor import Editor
from .home import Home
from .theme import icon
from .toolpage import ToolPage, files_in
from .widgets import IconButton, Toast, shortcut


class Window(QMainWindow):
    NAME = "Blue Pencil"

    def __init__(self):
        super().__init__()
        self.setWindowTitle(self.NAME)
        self.setMinimumSize(1080, 640)
        room = self.screen().availableGeometry()
        self.resize(min(1320, room.width()), min(860, room.height() - 30))
        if box := QSettings().value("window"):
            self.restoreGeometry(box)
        self.setAcceptDrops(True)
        self.stack = QStackedWidget()
        self.setCentralWidget(self.stack)
        self.toast = Toast(self)
        self._pages()
        if MAC:
            from .macmenu import build
            build(self)
        else:
            QShortcut(QKeySequence("Ctrl+O"), self, self.choose_file)
            QShortcut(QKeySequence("Ctrl+Q"), self, self.close)
        shortcut(self.tools, "Escape", self.tools.leave)
        QGuiApplication.styleHints().colorSchemeChanged.connect(self.recolor)

    def _pages(self):
        self.home, self.editor, self.tools = Home(self.NAME), Editor(), ToolPage()
        for w in (self.home, self.editor, self.tools):
            self.stack.addWidget(w)
        self.home.open_file.connect(self.choose_file)
        self.home.open_recent.connect(self.open_path)
        self.home.open_tool.connect(self.open_tool)
        self.editor.home.connect(self.go_home)
        self.editor.said.connect(self.say)
        self.editor.title_changed.connect(self._title)
        self.editor.saved.connect(self.remember)
        self.tools.back.connect(lambda: self.show_page(self.editor if self.editor.file else self.home))
        self.tools.edit.connect(self.open_path)
        self.tools.said.connect(self.say)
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
        f = self.editor.file if self.stack.currentWidget() is self.editor else None
        name = f.path.name if f and f.path else "Untitled.pdf"
        if MAC:   # the title bar shows the file's icon, and a dot in the red button while there are changes
            self.setWindowFilePath(str(f.path) if f and f.path else "")
            self.setWindowTitle(name.replace("[*]", "[*][*]") + "[*]" if f else self.NAME)
            self.setWindowModified(bool(f and f.dirty))
        else:
            self.setWindowTitle(f"{name}{' *' if f.dirty else ''} - {self.NAME}" if f else self.NAME)

    def go_home(self):
        """Back to the tools; the open file stays open and is offered again under Recent."""
        if self.leave_file():
            self.editor.file = None
            self.show_recent()
            self.show_page(self.home)

    def close_step(self):
        """Close what is open: a tool, then the file, then the window."""
        here = self.stack.currentWidget()
        self.tools.leave() if here is self.tools else self.go_home() if here is self.editor else self.close()

    # ---- recent files ----
    def remember(self, path):
        paths = [str(path)] + [p for p in self.recent() if p != str(path)]
        QSettings().setValue("recent", paths[:12])
        self.show_recent()

    def recent(self):
        value = QSettings().value("recent", [])
        return [value] if isinstance(value, str) else list(value or [])

    def recent_there(self):
        return [p for p in self.recent() if os.path.exists(p)]

    def show_recent(self):
        self.home.set_recent(self.recent_there())

    # ---- opening ----
    def leave_file(self):
        """Ask about unsaved changes. False means stay."""
        if not self.editor.canvas.finish():
            return False
        f = self.editor.file
        if not f or not f.dirty or not f.can_undo and not f.path:
            return True
        box = QMessageBox(QMessageBox.Question, self.NAME, f"Save changes to {f.path.name if f.path else 'this new PDF'}?",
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
        path = Path(os.path.abspath(path))
        if not os.path.isfile(path):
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
            except OSError as ex:
                return self.say(f"{path.name} could not be opened: {ex.strerror}", "close")
            except Exception:
                self.say(f"{path.name} could not be opened. Repair PDF may be able to rescue it.", "close")
                return
        QSettings().setValue("folder", str(path.parent))
        self.remember(path)
        self.show_editor(file, start)
        if file.doc.is_repaired:
            self.say("This PDF was damaged. Check that nothing is missing before you save it.", "note")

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

    def open_tool_here(self, tool):
        """A tool from the menu bar starts with the file that is open, unless that has changes to save."""
        f = self.editor.file if self.stack.currentWidget() is self.editor else None
        self.open_tool(tool, [f.path] if f and f.path and not f.dirty and "pdf" in BY_ID[tool].takes else ())

    def open_tool(self, tool, files=()):
        spec = BY_ID[tool]
        if tool == "scan" and MAC and not program("scanimage"):
            QProcess.startDetached("open", ["-a", "Image Capture"])
            self.say("Image Capture scans on a Mac. Save as PDF there, then open the file here.", "scan")
        elif spec.editor == "blank":
            if self.leave_file():
                self.show_editor(PdfFile.blank())
        elif spec.editor:
            self.choose_file(spec.editor)
        elif not self.tools.may_stop():
            self.show_page(self.tools)
        else:
            self.tools.start(spec, files)
            self.show_page(self.tools)

    # ---- dropping files ----
    def dragEnterEvent(self, e):
        paths = [Path(u.toLocalFile()) for u in e.mimeData().urls() if u.isLocalFile()]
        if paths and any(os.path.isdir(p) or ext(p) in ALL for p in paths):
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
        QTimer.singleShot(0, self, lambda: self.take_files(paths))   # a question would keep the other program waiting

    def take_files(self, paths):
        paths = [os.path.abspath(p) for p in paths]   # tools run in a folder of their own
        here = self.stack.currentWidget()
        if here is self.tools and self.tools.process:
            self.say("Wait until this is done, or cancel it first", "clock")
        elif here is self.tools and self.tools.tool.takes:
            self.tools.add(paths)
        else:
            files = [f for p in paths for f in (files_in(p, ALL) if os.path.isdir(p) else [p])]
            if len(files) == 1:
                self.open_path(files[0])
            elif files:
                self.open_tool("merge" if any(ext(f) == "pdf" for f in files) else "any-pdf", files)   # only Merge takes PDFs too
            elif paths:
                self.say("There is no file in that folder that can be used here", "close")

    # ---- window ----
    def recolor(self, *_):
        """The desktop switched between light and dark."""
        theme.apply(QApplication.instance())
        for b in self.findChildren(IconButton):
            b.recolor()
        for b in self.findChildren(QPushButton):   # those with a name have white or coloured icons
            if getattr(b, "icon_name", "") and (not b.objectName() or b.icon_name == "all"):
                b.setIcon(icon(b.icon_name, size=18))
        for a in self.findChildren(QAction):   # the tools in the menu bar of a Mac
            if a.data():
                a.setIcon(icon(a.data()))
        self.editor.canvas.recolor()
        if self.editor.file:
            self.editor._show_tool(self.editor.canvas.tool)
        self.home.drop.recolor()
        self.tools.drop.recolor()
        for w in self.findChildren(type(self.home)):
            w.update()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.toast.place()

    def closeEvent(self, e):
        if self.leave_file() and self.tools.may_stop():
            self.editor.assistant.halt()
            QSettings().setValue("window", self.saveGeometry())
            e.accept()
        else:
            e.ignore()
