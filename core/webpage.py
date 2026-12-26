"""Print one web page to PDF: python -m core.webpage ADDRESS OUT [landscape]

Ends with 0 when all is well, 3 when the page can't be loaded and 6 when it was printed without ever finishing.
"""
import os
import sys

from PySide6.QtCore import QMarginsF, QTimer, QUrl
from PySide6.QtGui import QPageLayout, QPageSize
from PySide6.QtNetwork import QNetworkProxy
from PySide6.QtWebEngineCore import (QWebEnginePage, QWebEngineProfile, QWebEngineScript, QWebEngineUrlRequestInfo as Info,
                                     QWebEngineUrlRequestInterceptor)
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication
from shiboken6 import delete

from .system import MAC

LOOKS = (Info.ResourceTypeImage, Info.ResourceTypeStylesheet, Info.ResourceTypeScript, Info.ResourceTypeFontResource,
         Info.ResourceTypeMedia, Info.ResourceTypeFavicon)
FRAMES = (Info.ResourceTypeMainFrame, Info.ResourceTypeSubFrame)
PATIENCE = 45000
# What a worker of a page reads never passes the guard, so there are none. A rule also holds for empty frames, which no script reaches.
NO_WORKERS = """(() => {
    const [head, rule] = ["head", "meta"].map(name => document.createElementNS("http://www.w3.org/1999/xhtml", name))
    rule.httpEquiv = "Content-Security-Policy"
    rule.content = "worker-src 'none'"
    head.append(rule)
    document.append(head)
    head.remove()
})()"""


class Page(QWebEnginePage):
    """Nobody is there to answer when a page asks something."""
    def javaScriptAlert(self, *_):
        pass

    def javaScriptConfirm(self, *_):
        return False

    def javaScriptPrompt(self, *_):
        return False, ""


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
    if not MAC:
        os.environ["QT_QUICK_BACKEND"] = "software"   # there may be no graphics card that draws without a screen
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
        rule = QWebEngineScript()
        rule.setSourceCode(NO_WORKERS)
        rule.setInjectionPoint(QWebEngineScript.DocumentCreation)
        rule.setWorldId(QWebEngineScript.MainWorld)
        rule.setRunsOnSubFrames(True)
        profile.scripts().insert(rule)
    page = Page(profile)
    view = QWebEngineView()   # without one a page is 0 pixels wide and hidden, and its charts stay empty
    view.setPage(page)
    view.resize(1000, 1200)
    view.show()   # not on the screen, thanks to the platform above
    layout = QPageLayout(QPageSize(QPageSize.A4), QPageLayout.Landscape if landscape else QPageLayout.Portrait,
                         QMarginsF(12, 12, 12, 12), QPageLayout.Millimeter)
    top, good, taken = 0, 0, []
    scroll = QTimer(interval=60)   # much of a page only appears once somebody gets there
    settle = QTimer(singleShot=True, interval=1200)   # late pictures and scripts, or a page that forwards to another
    wait = QTimer(singleShot=True, interval=PATIENCE)

    def step():
        nonlocal top
        page.runJavaScript(f"scrollTo({{top: {top}, behavior: 'instant'}}); document.documentElement.scrollHeight", 0, reached)
        top += 1000

    def reached(height):
        if scroll.isActive() and top >= min(height or 0, 60000):
            scroll.stop()
            page.runJavaScript("scrollTo({top: 0, behavior: 'instant'})")
            settle.start()

    def loaded(ok):
        nonlocal top
        if ok:
            settle.stop()
            top = 0
            scroll.start()
        else:   # the address of a PDF counts as a page that failed before it counts as a download
            QTimer.singleShot(400, lambda: taken or app.exit(3))

    def download(item):
        if local or taken or not (item.mimeType() == "application/pdf" or item.downloadFileName().lower().endswith(".pdf")):
            return
        taken.append(item)
        item.setDownloadDirectory(os.path.dirname(out))
        item.setDownloadFileName(os.path.basename(out))
        item.isFinishedChanged.connect(lambda: app.exit(0 if item.state() == item.DownloadState.DownloadCompleted else 3))
        item.accept()

    def finish():
        wait.stop()
        page.printToPdf(out, layout)

    def enough():
        if not taken:
            page.loadFinished.disconnect(loaded)
            page.runJavaScript("document.body ? document.body.innerText.trim().length : 0", 0, unfinished)

    def unfinished(words):   # something on the page never arrives, so what is there has to do
        nonlocal good
        good = 6
        loaded(True) if words else app.exit(3)

    scroll.timeout.connect(step)
    settle.timeout.connect(finish)
    wait.timeout.connect(enough)
    profile.downloadRequested.connect(download)
    page.loadFinished.connect(loaded)
    page.pdfPrintingFinished.connect(lambda _, ok: app.exit(good if ok else 4))
    wait.start()
    QTimer.singleShot(2 * PATIENCE, lambda: app.exit(5))
    page.load(QUrl(address))
    code = app.exec()
    delete(view)
    delete(page)   # has to go before its profile
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2], "landscape" in sys.argv[3:]))
