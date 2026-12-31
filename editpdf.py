#!/usr/bin/env python3
"""Blue Pencil: a PDF editor and toolbox for Linux and macOS."""
import os
import sys
from pathlib import Path

from PySide6.QtCore import QEvent, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from core.system import MAC, ROOT
from ui import theme
from ui.macmenu import version
from ui.window import Window


class App(QApplication):
    """On a Mac, files opened in the Finder don't come with the command but as events, one for each file."""

    def __init__(self, args):
        super().__init__(args)
        self.window, self.waiting = None, []
        self.gather = QTimer(self, singleShot=True, interval=150, timeout=self.open_waiting)

    def event(self, e):
        if e.type() != QEvent.FileOpen:
            return super().event(e)
        if e.file():
            self.waiting.append(e.file())
            self.gather.start()
        return True

    def open_waiting(self):
        if not self.window or self.activeModalWidget():   # not ready, or a question still waits for its answer
            self.gather.start()
            return
        files, self.waiting = self.waiting, []
        self.window.showNormal() if self.window.isMinimized() else self.window.raise_()
        self.window.take_files(files)


def main():
    if {"-h", "--help"} & set(sys.argv[1:]):
        return print(f"Usage: edit-pdf [FILE]...\nOpens {Window.NAME}, with these files if there are any. --version shows which one it is.")
    if "--version" in sys.argv[1:]:
        return print(Window.NAME, version())
    QApplication.setOrganizationName("edit-pdf")
    QApplication.setApplicationName("edit-pdf")
    QApplication.setDesktopFileName("edit-pdf")
    app = App(sys.argv)
    app.setApplicationDisplayName("")
    app.setStyle("Fusion")
    if not MAC or "/Contents/Resources" not in str(ROOT):   # an installed Mac app brings its icon itself
        app.setWindowIcon(QIcon(str(ROOT / "icon/edit-pdf.png")))
    theme.apply(app)
    app.window = Window()
    app.window.show()
    if len(sys.argv) > 1:
        app.window.take_files(sys.argv[1:])
    elif os.getcwd() == "/":   # where the Finder starts an app, and the first Open would show the whole disk
        os.chdir(Path.home())
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
