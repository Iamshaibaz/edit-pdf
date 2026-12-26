"""Print one web page to PDF: python -m core.webpage ADDRESS OUT [landscape]"""
import os
import sys

from PySide6.QtCore import QMarginsF, QTimer, QUrl
from PySide6.QtGui import QPageLayout, QPageSize
from PySide6.QtNetwork import QNetworkProxy
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineUrlRequestInfo as Info, QWebEngineUrlRequestInterceptor
from PySide6.QtWidgets import QApplication
from shiboken6 import delete

LOOKS = (Info.ResourceTypeImage, Info.ResourceTypeStylesheet, Info.ResourceTypeScript, Info.ResourceTypeFontResource,
         Info.ResourceTypeMedia, Info.ResourceTypeFavicon)
FRAMES = (Info.ResourceTypeMainFrame, Info.ResourceTypeSubFrame)


class Guard(QWebEngineUrlRequestInterceptor):
    """An HTML file may come from anybody. It gets its pictures, styles and inner pages, but can't read files or go online."""

    def __init__(self, address):
        super().__init__()
        self.folder = QUrl(address).resolved(QUrl("."))

    def interceptRequest(self, info):
        url, kind = info.requestUrl(), info.resourceType()
        inner = kind in FRAMES and self.folder.isParentOf(url) and url.path().lower().endswith((".html", ".htm", ".xhtml", ".svg"))
        info.block(not (url.scheme() in ("data", "blob", "about") or url.isLocalFile() and (kind in LOOKS or inner)))


def main(address, out, landscape):
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    local = address.lower().startswith("file:")
    if local:   # the guard doesn't see every way out, so addresses lead nowhere and all else ends at a proxy that isn't there
        os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = (os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
            + ' --force-webrtc-ip-handling-policy=disable_non_proxied_udp --host-resolver-rules="MAP * ~NOTFOUND"')
        QNetworkProxy.setApplicationProxy(QNetworkProxy(QNetworkProxy.HttpProxy, "127.0.0.1", 9))
    app = QApplication(["edit-pdf"])
    profile = QWebEngineProfile()   # nothing is kept: no cookies, no history
    guard = Guard(address)
    if local:
        profile.setUrlRequestInterceptor(guard)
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
