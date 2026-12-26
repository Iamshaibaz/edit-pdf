#!/usr/bin/env python3
"""Edit-PDF: a PDF editor and toolbox for Linux."""
import sys

from PySide6.QtWidgets import QApplication

from ui import theme
from ui.window import Window


def main():
    QApplication.setOrganizationName("edit-pdf")
    QApplication.setApplicationName("edit-pdf")
    QApplication.setDesktopFileName("edit-pdf")
    app = QApplication(sys.argv)
    app.setApplicationDisplayName("")
    app.setStyle("Fusion")
    theme.apply(app)
    window = Window()
    window.show()
    if len(sys.argv) > 1:
        window.take_files(sys.argv[1:])
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
