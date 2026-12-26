"""Print one web page to PDF: python -m core.webpage ADDRESS OUT [landscape]"""
import os
import sys

from PySide6.QtCore import QMarginsF, QTimer, QUrl
from PySide6.QtGui import QPageLayout, QPageSize
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
from PySide6.QtWidgets import QApplication
from shiboken6 import delete


def main(address, out, landscape):
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication(["edit-pdf"])
    profile = QWebEngineProfile()   # nothing is kept: no cookies, no history
    page = QWebEnginePage(profile)
    layout = QPageLayout(QPageSize(QPageSize.A4), QPageLayout.Landscape if landscape else QPageLayout.Portrait,
                         QMarginsF(12, 12, 12, 12), QPageLayout.Millimeter)

    def loaded(ok):
        if not ok:
            app.exit(3)
            return
        # Let late pictures and scripts settle first.
        QTimer.singleShot(1200, lambda: page.printToPdf(out, layout))

    page.loadFinished.connect(loaded)
    page.pdfPrintingFinished.connect(lambda _, ok: app.exit(0 if ok else 4))
    QTimer.singleShot(90000, lambda: app.exit(5))
    page.load(QUrl(address))
    code = app.exec()
    delete(page)   # has to go before its profile
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2], "landscape" in sys.argv[3:]))
