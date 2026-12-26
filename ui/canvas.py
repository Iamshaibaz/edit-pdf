"""The pages of a PDF, one under the other, and everything done to them with the mouse.

The scene is measured in PDF points; zooming only scales the view. Pages are drawn
sharp shortly after, so scrolling and zooming never wait for a page.
"""
import pymupdf
from PySide6.QtCore import QEasingCurve, QEvent, QPointF, QRectF, QSizeF, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import (
    QBrush, QColor, QCursor, QFont, QFontDatabase, QFontMetricsF, QGuiApplication, QImage, QPainter, QPainterPath, QPen, QPixmap,
    QTransform,
)
from PySide6.QtWidgets import (
    QFrame, QGraphicsItem, QGraphicsObject, QGraphicsPathItem, QGraphicsScene, QGraphicsView, QLineEdit, QTextEdit,
)

from core import edit, textedit
from core.fonts import FAMILIES
from core.system import MAC

from .theme import C

GAP, EDGE = 18, 26
BASE = 96 / 72           # 100% shows a page at its printed size
MAX_PIXELS = 24_000_000  # beyond this a page is drawn a little softer instead of eating memory
DRAG = {"rect", "ellipse", "line", "arrow", "whiteout", "redact", "crop", "text-field", "check-field"}
MARKS = {"highlight", "underline", "strike"}


def to_pixmap(page, scale):
    pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
    return QPixmap.fromImage(QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format_RGB888).copy())


def qrect(r):
    return QRectF(r.x0, r.y0, r.width, r.height)


class PageItem(QGraphicsItem):
    def __init__(self, n):
        super().__init__()
        self.n, self.size, self.pixmap, self.key = n, QSizeF(1, 1), None, None

    def boundingRect(self):
        return QRectF(-8, -4, self.size.width() + 16, self.size.height() + 16)

    def paint(self, p, *_):
        r = QRectF(QPointF(0, 0), self.size)
        p.setPen(Qt.NoPen)
        for k in range(5):
            p.setBrush(QColor(0, 0, 0, 9))
            p.drawRoundedRect(r.adjusted(-k, -k + 2, k, k + 2), k + 1, k + 1)
        p.fillRect(r, Qt.white)
        if self.pixmap:
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.drawPixmap(r, self.pixmap, QRectF(self.pixmap.rect()))


class Placer(QGraphicsObject):
    """A picture that can be moved and resized before it becomes part of the page."""
    done = Signal(bool)

    def __init__(self, pixmap, rect):
        super().__init__()
        self.pixmap, self.rect = pixmap, QRectF(rect)
        self.ratio = pixmap.height() / max(1, pixmap.width())
        self.grab_, self.from_ = None, None
        self.setAcceptHoverEvents(True)
        self.setZValue(50)

    def scale_(self):
        return self.scene().views()[0].transform().m11() if self.scene() else 1

    def handle(self):
        return 7 / self.scale_()

    def boundingRect(self):
        m = 12 / max(self.scale_(), 0.1)
        return self.rect.adjusted(-m, -m, m, m)

    def corners(self):
        r = self.rect
        return [r.topLeft(), r.topRight(), r.bottomLeft(), r.bottomRight()]

    def paint(self, p, *_):
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        p.drawPixmap(self.rect, self.pixmap, QRectF(self.pixmap.rect()))
        pen = QPen(QColor(C["accent"]), 1.5)
        pen.setCosmetic(True)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawRect(self.rect)
        p.setBrush(QColor("white"))
        for c in self.corners():
            p.drawEllipse(c, self.handle(), self.handle())

    def corner_at(self, pos):
        near = 14 / self.scale_()
        return next((n for n, c in enumerate(self.corners()) if (c - pos).manhattanLength() < near * 1.4), None)

    def hoverMoveEvent(self, e):
        n = self.corner_at(e.pos())
        self.setCursor(Qt.SizeAllCursor if n is None else Qt.SizeFDiagCursor if n in (0, 3) else Qt.SizeBDiagCursor)

    def mousePressEvent(self, e):
        self.grab_, self.from_ = self.corner_at(e.pos()), (e.pos(), QRectF(self.rect))
        e.accept()

    def mouseMoveEvent(self, e):
        start, r = self.from_
        self.prepareGeometryChange()
        if self.grab_ is None:
            self.rect = r.translated(e.pos() - start)
        else:
            fixed = [r.bottomRight(), r.bottomLeft(), r.topRight(), r.topLeft()][self.grab_]
            w = max(abs(e.pos().x() - fixed.x()), 12)
            h = w * self.ratio if not e.modifiers() & Qt.ShiftModifier else max(abs(e.pos().y() - fixed.y()), 8)
            left, top = self.grab_ in (0, 2), self.grab_ in (0, 1)
            self.rect = QRectF(fixed.x() - w if left else fixed.x(), fixed.y() - h if top else fixed.y(), w, h)
        self.update()

    def mouseDoubleClickEvent(self, _):
        self.done.emit(True)


class LineBox(QLineEdit):
    """Typing over a line of the page; Enter keeps it, Escape doesn't."""
    finished = Signal(bool)

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.finished.emit(True)
        elif e.key() == Qt.Key_Escape:
            self.finished.emit(False)
        else:
            super().keyPressEvent(e)

    def focusOutEvent(self, e):
        super().focusOutEvent(e)
        if e.reason() not in (Qt.PopupFocusReason, Qt.ActiveWindowFocusReason):
            self.finished.emit(True)


class TextBox(QTextEdit):
    """New text or a note. Enter starts a new line; clicking elsewhere keeps it."""
    finished = Signal(bool)

    def __init__(self, parent):
        super().__init__(parent)
        self.setAcceptRichText(False)
        self.setLineWrapMode(QTextEdit.NoWrap)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(0)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.finished.emit(False)
        elif e.key() in (Qt.Key_Return, Qt.Key_Enter) and e.modifiers() & Qt.ControlModifier:
            self.finished.emit(True)
        else:
            super().keyPressEvent(e)

    def focusOutEvent(self, e):
        super().focusOutEvent(e)
        if e.reason() not in (Qt.PopupFocusReason, Qt.ActiveWindowFocusReason):
            self.finished.emit(True)


class Canvas(QGraphicsView):
    page_changed = Signal(int)
    zoom_changed = Signal(float)
    said = Signal(str, str)                 # message, icon
    change = Signal(object, object, str)    # function(document), pages touched, name
    replace = Signal(int, object, str)      # page, text line, new text
    placed = Signal()
    tool_done = Signal()
    selected = Signal(bool)

    def __init__(self):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setFrameShape(QFrame.NoFrame)
        self.setTransformationAnchor(QGraphicsView.NoAnchor)
        self.setResizeAnchor(QGraphicsView.NoAnchor)
        self.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.setMouseTracking(True)
        self.setAcceptDrops(False)   # files dropped here are for the window
        self.setAccessibleName("Pages")
        self.setViewportUpdateMode(QGraphicsView.SmartViewportUpdate)
        self.doc, self.items_, self.current, self.zoom = None, [], 0, 1.0
        self.fit, self.tool, self.version = "width", "select", 0
        self.look = dict(size=14, rgb="#1d1d1f", family="Sans", bold=False, italic=False)   # new text
        self.ink = dict(rgb="#ff3b30", width=2, filled=False)
        self.mark_rgb = "#ffd60a"
        self.stamp = None         # picture bytes waiting to be placed
        self.lines, self.start, self.path = {}, None, []
        self.words, self.annot, self.hits, self.hit = [], None, [], -1
        self.box = self.box_at = self.box_line = self.box_page = self.box_note = None
        self.placer = None
        self.space = self.settled = False
        self.overlay = self._item(40)       # selection, hover outline, search results
        self.found = self._item(30)
        self.rubber = self._item(45)
        self.draw_timer = QTimer(self, singleShot=True, interval=0, timeout=self._draw_next)
        self.sharpen = QTimer(self, singleShot=True, interval=130, timeout=self._draw_next)
        self.glide = QVariantAnimation(self, duration=220, easingCurve=QEasingCurve(QEasingCurve.OutCubic))
        self.glide.valueChanged.connect(lambda v: self.verticalScrollBar().setValue(round(v)))
        self.goal = None
        self.glide.finished.connect(lambda: setattr(self, "goal", None))
        self.verticalScrollBar().valueChanged.connect(self._scrolled)
        self.horizontalScrollBar().valueChanged.connect(self._place_box)
        self.recolor()

    def _item(self, z):
        item = QGraphicsPathItem()
        item.setZValue(z)
        self.scene().addItem(item)
        return item

    def recolor(self):
        self.setBackgroundBrush(QColor(C["desk"]))

    # ---- pages ----
    def set_doc(self, doc, touched=None):
        """Show a document. `touched` lists changed pages; None means all of them."""
        same = self.doc is not None and len(self.items_) == len(doc)
        self.doc = doc
        self.version += 1
        self.lines.clear()
        self.clear_selection()
        self.hits, self.hit = [], -1   # the words found may be elsewhere now
        self.found.setPath(QPainterPath())
        while len(self.items_) > len(doc):
            self.scene().removeItem(self.items_.pop())
        while len(self.items_) < len(doc):
            item = PageItem(len(self.items_))
            self.items_.append(item)
            self.scene().addItem(item)
        for n, item in enumerate(self.items_):
            if not same or touched is None or n in touched:
                item.key = None   # keeps showing the old picture until the new one is ready
        self.current = min(self.current, len(doc) - 1)   # fitting a whole page looks at this one
        self._layout()

    def forget(self):
        """Drop all page pictures, for when a different file is opened."""
        for item in self.items_:
            self.scene().removeItem(item)
        self.items_, self.doc, self.current = [], None, 0

    def _layout(self):
        y, widest = EDGE, 0
        for n, item in enumerate(self.items_):
            r = self.doc[n].rect
            size = QSizeF(r.width, r.height)
            if size != item.size:
                item.prepareGeometryChange()
                if abs(size.width() / size.height() - item.size.width() / item.size.height()) > 0.01:
                    item.pixmap = None
                item.size = size
            item.setPos(-size.width() / 2, y)
            y += size.height() + GAP
            widest = max(widest, size.width())
        self.scene().setSceneRect(-widest / 2 - EDGE, 0, widest + 2 * EDGE, y - GAP + EDGE)
        if self.fit:
            self.fit_page(self.fit)
        self.draw_timer.start()

    def visible(self, top=None):
        """The pages in sight, or those that will be when the view has glided to `top`."""
        area = self.mapToScene(self.viewport().rect()).boundingRect()
        if top is not None:
            area.moveTop(top / self.transform().m22())
        return [n for n, i in enumerate(self.items_)
                if i.y() < area.bottom() and i.y() + i.size.height() > area.top()]

    def _key(self, item):
        scale = self.transform().m11() * self.devicePixelRatioF()
        pixels = item.size.width() * item.size.height() * scale * scale
        return round(scale * min(1, (MAX_PIXELS / max(pixels, 1)) ** 0.5), 4)

    def _draw_next(self):
        """Draw one page that needs it, then come back for the next, so input stays quick."""
        if not self.doc:
            return
        seen = self.visible()
        if not seen:
            return
        near = [n for n in (seen[-1] + 1, seen[0] - 1) if 0 <= n < len(self.items_)]
        for n in seen + near:
            item = self.items_[n]
            key = self._key(item)
            if item.key != key:
                try:
                    item.pixmap = to_pixmap(self.doc[n], key)
                except Exception:
                    item.pixmap = None   # a damaged page stays white
                item.key = key
                item.update()
                self.draw_timer.start()
                return
        for n, item in enumerate(self.items_):   # far away pages give their memory back
            if item.pixmap and not seen[0] - 4 <= n <= seen[-1] + 4:
                item.pixmap = item.key = None

    def _scrolled(self, *_):
        self._place_box()
        seen = self.visible()
        if seen:
            middle = self.mapToScene(self.viewport().rect().center()).y()
            n = min(seen, key=lambda k: 0 if self.items_[k].y() - GAP <= middle <= self.items_[k].y() + self.items_[k].size.height()
                    else min(abs(self.items_[k].y() - middle), abs(self.items_[k].y() + self.items_[k].size.height() - middle)))
            if n != self.current:
                self.current = n
                self.page_changed.emit(n)
        if not self.draw_timer.isActive():
            self.draw_timer.start()

    def scroll_to(self, y, smooth=True):
        bar = self.verticalScrollBar()
        y = max(bar.minimum(), min(bar.maximum(), y))
        self.glide.stop()
        if not smooth or not self.isVisible():
            self.goal = None
            bar.setValue(round(y))
            return
        self.goal = y
        self.glide.setStartValue(float(bar.value()))
        self.glide.setEndValue(float(y))
        self.glide.start()

    def go_to(self, n, smooth=True):
        if self.items_:
            n = max(0, min(len(self.items_) - 1, n))
            self.scroll_to((self.items_[n].y() - 12) * self.transform().m22(), smooth)
            if n != self.current:
                self.current = n
                self.page_changed.emit(n)

    def arrive(self):
        """End a glide at its goal, before the same number means another place."""
        self.glide.stop()
        if self.goal is not None:
            goal, self.goal = self.goal, None
            self.verticalScrollBar().setValue(round(goal))

    # ---- zoom ----
    def set_zoom(self, zoom, at=None, fit=None):
        zoom = max(0.1, min(5.0, zoom))
        self.fit = fit
        self.arrive()
        at = at if at is not None else QPointF(self.viewport().rect().center())
        spot = self.mapToScene(at.toPoint())
        self.zoom = zoom
        self.setTransform(QTransform.fromScale(zoom * BASE, zoom * BASE))
        moved = self.mapFromScene(spot) - at.toPoint()
        self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() + moved.x())
        self.verticalScrollBar().setValue(self.verticalScrollBar().value() + moved.y())
        self.zoom_changed.emit(zoom)
        self._place_box()
        self.sharpen.start()

    def fit_page(self, how="width"):
        if not self.items_:
            return
        widest = max(i.size.width() for i in self.items_)
        bar = 0 if self.verticalScrollBar().isVisible() else 14   # it may appear once the pages are larger
        zoom = (self.viewport().width() - bar - 2) / (widest + 2 * EDGE) / BASE
        if how == "page":
            zoom = min(zoom, (self.viewport().height() - 40) / self.items_[self.current].size.height() / BASE)
        elif how == "width":
            zoom = min(zoom, 1.6)   # on a wide screen a full-width page would be huge
        self.set_zoom(zoom, fit=how)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.fit and self.items_:
            self.arrive()
            n, inside = self.current, 0
            if self.items_[n].size.height():
                inside = self.mapToScene(0, 0).y() - self.items_[n].y()
            self.fit_page(self.fit)
            self.verticalScrollBar().setValue(round((self.items_[n].y() + inside) * self.transform().m22()))
        self.draw_timer.start()

    def viewportEvent(self, e):
        if e.type() == QEvent.NativeGesture:   # two fingers on a touchpad: pinch to zoom, tap twice to fit
            if e.gestureType() == Qt.ZoomNativeGesture:
                self.set_zoom(self.zoom * (1 + e.value()), e.position())
                return True
            if e.gestureType() == Qt.SmartZoomNativeGesture:
                self.set_zoom(self.zoom * 2, e.position()) if self.fit == "width" else self.fit_page("width")
                return True
        return super().viewportEvent(e)

    def wheelEvent(self, e):
        if e.modifiers() & Qt.ControlModifier:
            step = e.angleDelta().y() or e.pixelDelta().y()
            self.set_zoom(self.zoom * 1.0015 ** step, e.position())
        elif MAC and not e.pixelDelta().isNull():   # as far as the fingers move, like everywhere on a Mac
            for bar, step in ((self.horizontalScrollBar(), e.pixelDelta().x()), (self.verticalScrollBar(), e.pixelDelta().y())):
                bar.setValue(bar.value() - step)
        elif e.modifiers() & Qt.ShiftModifier or not e.pixelDelta().isNull() or not e.angleDelta().y():
            super().wheelEvent(e)   # a touchpad is smooth already
        else:
            bar = self.verticalScrollBar()
            self.scroll_to((self.goal if self.goal is not None else bar.value()) - e.angleDelta().y() * 1.1)
        e.accept()

    # ---- finding the spot under the mouse ----
    def spot(self, view_pos, stay=None):
        """(page, point on it) under a view position; `stay` keeps to one page during a drag."""
        s = self.mapToScene(view_pos.toPoint())
        if stay is None:
            stay = next((n for n, i in enumerate(self.items_) if QRectF(i.pos(), i.size).contains(s)), None)
            if stay is None:
                return None
        i = self.items_[stay]
        p = s - i.pos()
        return stay, pymupdf.Point(min(max(p.x(), 0), i.size.width()), min(max(p.y(), 0), i.size.height()))

    def on_scene(self, n, rect):
        return QRectF(rect.x0, rect.y0, rect.width, rect.height).translated(self.items_[n].pos())

    def seen_rect(self, n, rect):
        """A box in the page's own coordinates, as it appears in the scene."""
        return self.on_scene(n, (rect * self.doc[n].rotation_matrix).normalize())

    def page_lines(self, n):
        if n not in self.lines:
            self.lines[n] = textedit.page_lines(self.doc[n])
        return self.lines[n]

    # ---- tools ----
    def set_tool(self, tool):
        self.finish()
        self.clear_selection()
        self.tool = tool
        self.setDragMode(QGraphicsView.NoDrag)
        self._cursor()

    def _cursor(self):
        t = self.tool
        shape = Qt.OpenHandCursor if t == "hand" or self.space else Qt.ArrowCursor if t == "select" else \
            Qt.IBeamCursor if t in MARKS | {"edit", "text"} else Qt.CrossCursor
        self.viewport().setCursor(shape)

    def finish(self, keep=True):
        """Settle whatever is still open: typing, or a picture not yet placed.

        False means that a changed line was refused and is open again, to be put right."""
        if self.box:
            self._box_done(keep)
        if self.placer:
            self._place_done(keep)
        return not self.box

    def clear_selection(self):
        self.words, self.annot, self.start, self.path = [], None, None, []
        self.overlay.setPath(QPainterPath())
        self.rubber.setPath(QPainterPath())
        self.selected.emit(False)

    def _outline(self, rects, fill=None, pen=None, round_=2):
        path = QPainterPath()
        for r in rects:
            path.addRoundedRect(r, round_, round_)
        self.overlay.setPath(path)
        self.overlay.setBrush(QBrush(fill) if fill else QBrush())
        p = QPen(pen or Qt.transparent, 1.6)
        p.setCosmetic(True)
        self.overlay.setPen(p if pen else Qt.NoPen)

    def mousePressEvent(self, e):
        if self.settled and (self.box or self.tool in ("text", "note")):
            return
        self.setFocus()
        if self.placer:
            if self.placer.contains(self.placer.mapFromScene(self.mapToScene(e.position().toPoint()))) \
                    or self.placer.corner_at(self.mapToScene(e.position().toPoint())) is not None:
                return super().mousePressEvent(e)
            self.finish()
            return
        if self.box:
            self.finish()
            return
        if e.button() == Qt.MiddleButton or e.button() == Qt.LeftButton and (self.tool == "hand" or self.space):
            self.start = ("pan", e.position(), self.horizontalScrollBar().value(), self.verticalScrollBar().value())
            self.glide.stop()
            self.goal = None
            self.viewport().setCursor(Qt.ClosedHandCursor)
            return
        if e.button() != Qt.LeftButton or not self.doc:
            return super().mousePressEvent(e)
        at = self.spot(e.position())
        if at is None:
            self.clear_selection()
            return
        n, p = at
        if self.tool == "select":
            self._select_press(n, p)
        elif self.tool == "edit":
            self._edit_line(n, p)
        elif self.tool == "text":
            self._new_text(n, p)
        elif self.tool == "note":
            self._note_box(n, p)
        elif self.tool in ("image", "sign"):
            if self.stamp:
                self._start_placing(n, p)
        elif self.tool == "draw":
            self.start, self.path = ("draw", n), [p]
        else:
            self.start = (self.tool, n, p)

    def mouseMoveEvent(self, e):
        if self.placer:
            return super().mouseMoveEvent(e)
        if not self.start:
            return self._hover(e)
        kind = self.start[0]
        if kind == "pan":
            _, at, x, y = self.start
            self.horizontalScrollBar().setValue(round(x + at.x() - e.position().x()))
            self.verticalScrollBar().setValue(round(y + at.y() - e.position().y()))
            return
        n = self.start[1]
        _, p = self.spot(e.position(), n)
        if kind == "draw":
            self.path.append(p)
            self._show_ink(n)
        elif kind == "move":
            d = p - self.start[2]
            self._outline([self.on_scene(n, self.annot[1] + (d.x, d.y, d.x, d.y))], pen=QColor(C["accent"]))
        elif kind in MARKS | {"words"}:
            self.words = edit.words_between(self.doc[n], self.start[2], p) if abs(p - self.start[2]) > 2 else []
            color = QColor(self.mark_rgb if kind != "words" else C["accent"])
            color.setAlpha(110 if kind != "words" else 80)
            self._outline([self.seen_rect(n, box) for box, _ in self.words], fill=color)
        else:
            self._show_shape(n, self.start[2], self._straight(kind, self.start[2], p, e.modifiers()))

    def _straight(self, kind, a, b, keys):
        """Shift keeps lines level or slanted at 45 degrees, and boxes square."""
        if not keys & Qt.ShiftModifier:
            return b
        dx, dy = b.x - a.x, b.y - a.y
        if kind in ("line", "arrow"):
            if abs(dx) > 2 * abs(dy):
                return pymupdf.Point(b.x, a.y)
            if abs(dy) > 2 * abs(dx):
                return pymupdf.Point(a.x, b.y)
        side = max(abs(dx), abs(dy))
        return pymupdf.Point(a.x + (side if dx > 0 else -side), a.y + (side if dy > 0 else -side))

    def mouseReleaseEvent(self, e):
        if self.placer:
            return super().mouseReleaseEvent(e)
        if not self.start:
            return super().mouseReleaseEvent(e)
        start, self.start = self.start, None
        kind = start[0]
        if kind == "pan":
            self._cursor()
            return
        n = start[1]
        _, p = self.spot(e.position(), n)
        if kind == "words":
            self.selected.emit(bool(self.words))
            return
        if kind == "move":
            d = p - start[2]
            if abs(d) > 2:
                xref = self.annot[0]
                self.change.emit(lambda doc: edit.move_annot(doc[n], xref, d.x, d.y), [n], "")
                self._pick(n, p)
            return
        self.rubber.setPath(QPainterPath())
        rgb = QColor(self.ink["rgb"]).getRgbF()[:3]
        if kind == "draw":
            path, self.path = [tuple(q) for q in self.path], []
            if len(path) == 1:
                path.append((path[0][0] + 0.5, path[0][1]))
            width = self.ink["width"]
            self.change.emit(lambda doc: edit.add_ink(doc[n], [path], rgb, width), [n], "")
            return
        if kind in MARKS:
            self.overlay.setPath(QPainterPath())
            a, color = start[2], QColor(self.mark_rgb if kind == "highlight" else self.ink["rgb"]).getRgbF()[:3]
            if abs(p - a) < 2:
                self.said.emit("Drag across the words you want to mark", "highlight")
            elif not self.words:
                self.said.emit("There is no text there to mark. Scans need OCR PDF first.", "highlight")
            else:
                self.change.emit(lambda doc: edit.mark_text(doc[n], kind, a, p, color), [n], "")
            return
        a, b = start[2], self._straight(kind, start[2], p, e.modifiers())
        rect = pymupdf.Rect(a, b).normalize()
        if kind == "check-field" and rect.width < 6:
            rect = pymupdf.Rect(a.x, a.y, a.x + 14, a.y + 14)
        if kind == "text-field" and rect.width < 6:
            rect = pymupdf.Rect(a.x, a.y, a.x + 160, a.y + 20)
        if max(rect.width, rect.height) < 4 or kind not in ("line", "arrow") and min(rect.width, rect.height) < 3:
            return
        self._finish_drag(kind, n, a, b, rect, rgb)

    def _finish_drag(self, kind, n, a, b, rect, rgb):
        ink = dict(self.ink)
        if kind == "crop":
            self.crop_box = (n, rect)
            self._outline([self.on_scene(n, rect)], pen=QColor(C["accent"]))
            self.selected.emit(True)
        elif kind == "whiteout":
            self.change.emit(lambda doc: edit.whiteout(doc[n], rect), [n], "")
        elif kind == "redact":
            self.change.emit(lambda doc: edit.redact(doc[n], rect), [n], "Everything in that box is gone from the file")
        elif kind.endswith("-field"):
            self.change.emit(lambda doc: edit.add_field(doc[n], kind[:-6], rect), [n], "")
        else:
            self.change.emit(lambda doc: edit.add_shape(doc[n], kind, a, b, rgb, ink["width"], ink["filled"]), [n], "")

    def _pen(self):
        pen = QPen(QColor(self.ink["rgb"]), self.ink["width"], Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        return pen

    def _show_ink(self, n):
        path = QPainterPath(QPointF(*self.path[0]) + self.items_[n].pos())
        for p in self.path[1:]:
            path.lineTo(QPointF(*p) + self.items_[n].pos())
        self.rubber.setPen(self._pen())
        self.rubber.setBrush(Qt.NoBrush)
        self.rubber.setPath(path)

    def _show_shape(self, n, a, b):
        kind, off = self.start[0], self.items_[n].pos()
        a, b = QPointF(*a) + off, QPointF(*b) + off
        path, r = QPainterPath(), QRectF(a, b).normalized()
        pen, brush = self._pen(), QBrush()
        if kind in ("line", "arrow"):
            path.moveTo(a)
            path.lineTo(b)
        elif kind == "ellipse":
            path.addEllipse(r)
        else:
            path.addRect(r)
        if kind in ("rect", "ellipse"):
            brush = QBrush(QColor(self.ink["rgb"])) if self.ink["filled"] else brush
        elif kind not in ("line", "arrow"):
            pen = QPen(QColor(C["accent"]), 1.5, Qt.DashLine)
            pen.setCosmetic(True)
            tint = QColor("black" if kind == "redact" else "white" if kind == "whiteout" else C["accent"])
            tint.setAlpha({"redact": 190, "whiteout": 230}.get(kind, 30))
            brush = QBrush(tint)
        self.rubber.setPen(pen)
        self.rubber.setBrush(brush)
        self.rubber.setPath(path)

    def _hover(self, e):
        at = self.spot(e.position()) if self.doc else None
        if self.tool == "edit" and not self.box:
            line = at and textedit.line_at(self.page_lines(at[0]), at[1] * self.doc[at[0]].derotation_matrix)
            self._outline([self.seen_rect(at[0], line.bbox).adjusted(-2, -1, 2, 1)] if line else [], pen=QColor(C["accent"]))
        elif self.tool == "select" and at and not self.words and not self.space:
            page = self.doc[at[0]]
            if edit.widget_at(page, at[1]) or self._link(page, at[1]):
                shape = Qt.PointingHandCursor
            elif edit.annot_at(page, at[1]):
                shape = Qt.SizeAllCursor
            else:
                p = at[1] * page.derotation_matrix
                shape = Qt.IBeamCursor if any(p in ln.bbox for ln in self.page_lines(at[0])) else Qt.ArrowCursor
            self.viewport().setCursor(shape)

    # ---- select tool ----
    def _link(self, page, p):
        p = p * page.derotation_matrix
        return next((k for k in page.get_links() if p in k["from"]), None)

    def _pick(self, n, p):
        self.annot = edit.annot_at(self.doc[n], p)
        if self.annot:
            self.annot_page = n
            self._outline([self.on_scene(n, self.annot[1]).adjusted(-2, -2, 2, 2)], pen=QColor(C["accent"]))
            self.selected.emit(True)
        return self.annot

    def _select_press(self, n, p):
        page = self.doc[n]
        self.clear_selection()
        if widget := edit.widget_at(page, p):
            return self._fill(n, widget)
        if self._pick(n, p):
            self.start = ("move", n, p) if self.annot[2] else None
            return
        if link := self._link(page, p):
            if link.get("page", -1) >= 0 and link["kind"] in (pymupdf.LINK_GOTO, pymupdf.LINK_NAMED):
                self.go_to(link["page"])
            elif link.get("uri"):
                self.open_link(link["uri"])
            return
        self.start = ("words", n, p)

    def open_link(self, uri):
        """Ask first: a PDF from someone else can point anywhere."""
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        from PySide6.QtWidgets import QMessageBox
        url = QUrl(uri)
        if url.scheme() in ("http", "https", "mailto") and QMessageBox.question(
                self, "Open link", f"Open this address?\n\n{uri[:300]}") == QMessageBox.Yes:
            QDesktopServices.openUrl(url)

    def mouseDoubleClickEvent(self, e):
        at = self.spot(e.position()) if self.doc and not self.placer else None
        if self.placer:
            return super().mouseDoubleClickEvent(e)
        if self.tool == "select" and at:
            if self.annot and self.annot[3] == "Text":
                self.start = None
                return self._note_box(self.annot_page, self.annot[1].tl, self.annot)
            self.start = None
            p = at[1] * self.doc[at[0]].derotation_matrix
            words = [w for w in self.doc[at[0]].get_text("words") if p in pymupdf.Rect(w[:4])]
            if words:
                self.words = [(pymupdf.Rect(words[0][:4]), words[0][4])]
                color = QColor(C["accent"])
                color.setAlpha(80)
                self._outline([self.seen_rect(at[0], self.words[0][0])], fill=color)
                self.selected.emit(True)
        else:
            self.mousePressEvent(e)

    def copy(self):
        if self.words:
            QGuiApplication.clipboard().setText("\n".join(t for _, t in self.words))
            self.said.emit("Copied", "copy")

    def delete_selected(self):
        if self.annot:
            n, xref = self.annot_page, self.annot[0]
            self.clear_selection()
            self.change.emit(lambda doc: edit.delete_annot(doc[n], xref), [n], "")

    def _fill(self, n, widget):
        kind, xref = widget.field_type, widget.xref
        if widget.field_flags & 1:
            self.said.emit("This form field can't be changed", "lock")
        elif kind in (pymupdf.PDF_WIDGET_TYPE_CHECKBOX, pymupdf.PDF_WIDGET_TYPE_RADIOBUTTON):
            on = kind == pymupdf.PDF_WIDGET_TYPE_RADIOBUTTON or not edit.ticked(self.doc, xref)
            self.change.emit(lambda doc: edit.fill(doc[n], xref, on), None, "")   # other pages may show the same field
        elif kind in (pymupdf.PDF_WIDGET_TYPE_COMBOBOX, pymupdf.PDF_WIDGET_TYPE_LISTBOX):
            from PySide6.QtWidgets import QMenu
            menu = QMenu(self)
            for choice in widget.choice_values or []:
                value, text = choice if isinstance(choice, (tuple, list)) else (choice, choice)
                menu.addAction(str(text).replace("&", "&&"), lambda v=value, t=str(text): self.change.emit(
                    lambda doc: edit.fill(doc[n], xref, v, t), None, ""))
            menu.exec(QCursor.pos())
        elif kind == pymupdf.PDF_WIDGET_TYPE_TEXT:
            rect = (widget.rect * self.doc[n].rotation_matrix).normalize()
            size = widget.text_fontsize or min(12, rect.height * 0.65)
            multi = widget.field_flags & pymupdf.PDF_TX_FIELD_IS_MULTILINE
            box = (TextBox if multi else LineBox)(self.viewport())
            box.setPlainText(widget.field_value or "") if multi else box.setText(widget.field_value or "")
            if multi:
                box.setLineWrapMode(QTextEdit.WidgetWidth)
            elif widget.text_maxlen:
                box.setMaxLength(widget.text_maxlen)
            old = widget.field_value or ""

            def keep(text):
                if text != old:
                    self.change.emit(lambda doc: edit.fill(doc[n], xref, text), None, "")
            self._open_box(box, n, rect, size, "#1d1d1f", keep, grow=False)

    # ---- typing on the page ----
    def _open_box(self, box, n, rect, size, rgb, keep, family="", bold=False, italic=False, grow=True, back="white"):
        self.overlay.setPath(QPainterPath())
        self.box, self.box_page, self.box_rect, self.box_keep = box, n, pymupdf.Rect(rect), keep
        self.box_look = (size, rgb, family, bold, italic, grow, back)
        box.finished.connect(self._box_done)
        box.textChanged.connect(lambda *_: self._place_box())
        self._place_box()
        box.show()
        box.setFocus()
        box.selectAll() if isinstance(box, QLineEdit) and not grow else None

    def _place_box(self, *_):
        if not self.box:
            return
        size, rgb, family, bold, italic, grow, back = self.box_look
        scale = self.transform().m11()
        r = self.mapFromScene(self.on_scene(self.box_page, self.box_rect)).boundingRect()
        font = QFont(family or FAMILIES["Sans"])
        font.setPixelSize(max(6, round(size * scale)))
        font.setBold(bold)
        font.setItalic(italic)
        self.box.setFont(font)   # the style sheet would win over setFont alone
        self.box.setStyleSheet(f"background:{back};color:{rgb};border:2px solid {C['accent']};border-radius:4px;padding:0 3px;"
                               f"font-family:'{font.family()}';font-size:{font.pixelSize()}px;"
                               f"font-weight:{700 if bold else 400};font-style:{'italic' if italic else 'normal'};")
        m = QFontMetricsF(font)
        many = isinstance(self.box, QTextEdit)
        text = self.box.toPlainText() if many else self.box.text()
        w, h = r.width() + 10, max(r.height() + 4, m.height() + 6)
        if grow:
            w = max(w, max(m.horizontalAdvance(t) for t in text.split("\n")) + 26)
            if many:
                h = m.lineSpacing() * (text.count("\n") + 1) + 12
        self.box.setGeometry(r.x() - 5, round(r.center().y() - h / 2) if not many else r.y() - 3, round(w), round(h))

    def _box_done(self, keep=True):
        box, self.box = self.box, None
        if not box:
            return
        text = box.toPlainText() if isinstance(box, QTextEdit) else box.text()
        box.blockSignals(True)   # it may lose the focus only later, when another one is open
        box.hide()
        box.deleteLater()
        # The click that ends typing arrives right after this; it should do nothing more.
        self.settled = True
        QTimer.singleShot(0, lambda: setattr(self, "settled", False))
        self.setFocus()
        if keep:
            self.box_keep(text)

    def _edit_line(self, n, p):
        page = self.doc[n]
        line = textedit.line_at(self.page_lines(n), p * page.derotation_matrix)
        if not line:
            if not self.page_lines(n):
                self.said.emit("This page is a picture of text. Run OCR PDF or use Add text.", "ocr")
            return
        box = self.open_line(n, line, line.text)
        r = self.mapFromScene(self.on_scene(n, self.box_rect)).boundingRect()
        box.setCursorPosition(box.cursorPositionAt(box.mapFrom(self.viewport(), self.mapFromScene(
            self.items_[n].pos() + QPointF(p.x, p.y))))) if r.height() < r.width() * 3 else None

    def open_line(self, n, line, text):
        """Type over a line, starting with `text`: its own words, or the changed ones that were refused."""
        style = max({c.style for c in line.chars}, key=lambda s: sum(c.style == s for c in line.chars))
        name = style.font.split("+")[-1]
        family = next((f for f in (textedit.family_of(name), textedit.generic_of(style)) if f in _families()), "")

        def keep(new):
            if new != line.text:
                self.replace.emit(n, line, new)
        box = LineBox(self.viewport())
        box.setText(text)
        self._open_box(box, n, (line.bbox * self.doc[n].rotation_matrix).normalize(), style.size, f"#{style.color:06x}", keep, family,
                       bool(style.flags & 16) or "bold" in name.lower(), bool(style.flags & 2), back=self._paper(n, line))
        return box

    def _paper(self, n, line):
        """The colour behind a line, so white text on a dark band stays readable while typing."""
        item = self.items_[n]
        if not item.pixmap:
            return "white"
        k = item.pixmap.width() / item.size.width()
        r = (line.bbox * self.doc[n].rotation_matrix).normalize()
        im = item.pixmap.copy(max(0, int(r.x0 * k) - 3), max(0, int(r.y0 * k)), 2, max(1, int(r.height * k))).toImage()
        return im.pixelColor(0, im.height() // 2).name() if not im.isNull() else "white"

    def _new_text(self, n, p):
        look = dict(self.look)
        top = p.y - look["size"] * 0.6
        rect = pymupdf.Rect(p.x, top, p.x + 60, top + look["size"] * 1.2)

        def keep(text):
            if text.strip():
                rgb = QColor(look["rgb"]).getRgbF()[:3]
                self.change.emit(lambda doc: edit.add_text(
                    doc[n], (p.x, top + look["size"] * 0.93), text.rstrip(), size=look["size"], rgb=rgb,
                    family=look["family"], bold=look["bold"], italic=look["italic"]), [n], "")
        self._open_box(TextBox(self.viewport()), n, rect, look["size"], look["rgb"], keep, FAMILIES[look["family"]],
                       look["bold"], look["italic"])

    def restyle(self):
        """The text options changed while typing."""
        if isinstance(self.box, TextBox) and self.tool == "text":   # not a refused line, which stays open
            text, (n, rect) = self.box.toPlainText(), (self.box_page, self.box_rect)
            self.box_keep = lambda _: None
            self._box_done()
            self._new_text(n, pymupdf.Point(rect.x0, rect.y0 + self.look["size"] * 0.6))
            self.box.setPlainText(text)
            self.box.moveCursor(self.box.textCursor().MoveOperation.End)

    def _note_box(self, n, p, old=None):
        box = TextBox(self.viewport())
        box.setPlaceholderText("Write a note")
        box.setLineWrapMode(QTextEdit.WidgetWidth)
        box.setPlainText(old[4] if old else "")
        w, h = 200 / self.transform().m11() * BASE, 90 / self.transform().m11() * BASE

        def keep(text):
            if old and text != old[4]:
                self.change.emit(lambda doc: edit.set_note(doc[n], old[0], text), [n], "")
            elif not old and text.strip():
                self.change.emit(lambda doc: edit.add_note(doc[n], p, text.strip()), [n], "")
        self._open_box(box, n, pymupdf.Rect(p.x, p.y, p.x + w, p.y + h), 13 / self.transform().m11(), "#3a3000", keep, grow=False, back="#fff4b8")

    # ---- pictures and signatures ----
    def _start_placing(self, n, p):
        pm = QPixmap()
        pm.loadFromData(self.stamp)
        if pm.isNull():
            return
        room = self.items_[n].size
        w = min(room.width() * (0.3 if self.tool == "sign" else 0.5), pm.width() * 0.75)
        h = w * pm.height() / pm.width()
        if h > room.height() * 0.8:
            w, h = w * room.height() * 0.8 / h, room.height() * 0.8
        x = min(max(p.x - w / 2, 0), room.width() - w)
        y = min(max(p.y - h / 2, 0), room.height() - h)
        self.placer = Placer(pm, QRectF(x, y, w, h).translated(self.items_[n].pos()))
        self.placer.picture = self.stamp   # another one may be chosen before this one is settled
        self.placer.done.connect(self._place_done)
        self.scene().addItem(self.placer)
        self.said.emit("Drag to move, pull a corner to resize, then press Enter", self.tool)

    def _place_done(self, keep=True):
        placer, self.placer = self.placer, None
        self.scene().removeItem(placer)
        if keep:
            middle = placer.rect.center()
            n = min(range(len(self.items_)), key=lambda k: abs(self.items_[k].y() + self.items_[k].size.height() / 2 - middle.y()))
            r, data = placer.rect.translated(-self.items_[n].pos()), placer.picture
            self.change.emit(lambda doc: edit.add_image(doc[n], (r.left(), r.top(), r.right(), r.bottom()), data), [n], "")
            self.placed.emit()

    # ---- search ----
    def search(self, text):
        self.hits, self.hit = [], -1
        if text.strip() and self.doc:
            for n, page in enumerate(self.doc):
                self.hits += [(n, r) for r in page.search_for(text)]
        if self.hits:
            self.hit = next((k for k, h in enumerate(self.hits) if h[0] >= self.current), 0)
        self._show_hits()
        return len(self.hits)

    def next_hit(self, step=1):
        if self.hits:
            self.hit = (self.hit + step) % len(self.hits)
            self._show_hits()

    def _show_hits(self):
        path = QPainterPath()
        for n, r in self.hits:
            path.addRoundedRect(self.seen_rect(n, r), 2, 2)
        self.found.setPath(path)
        self.found.setPen(Qt.NoPen)
        self.found.setBrush(QColor(255, 204, 0, 110))
        if self.hits:
            r = self.seen_rect(*self.hits[self.hit])
            self._outline([r.adjusted(-1, -1, 1, 1)], pen=QColor("#ff9500"))
            top = r.center().y() * self.transform().m22() - self.viewport().height() / 2
            self.scroll_to(top)
        else:
            self.overlay.setPath(QPainterPath())

    # ---- keys ----
    def keyPressEvent(self, e):
        k = e.key()
        if self.placer and k in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Escape, Qt.Key_Delete, Qt.Key_Backspace):
            self._place_done(k in (Qt.Key_Return, Qt.Key_Enter))
        elif k == Qt.Key_Escape:
            self.clear_selection()
            if self.tool != "select":
                self.tool_done.emit()
        elif k in (Qt.Key_Delete, Qt.Key_Backspace):
            self.delete_selected()
        elif k == Qt.Key_Space and not e.isAutoRepeat():
            self.space = True
            self._cursor()
        elif k in (Qt.Key_PageDown, Qt.Key_PageUp):
            step = self.viewport().height() * 0.9
            self.scroll_to((self.goal or self.verticalScrollBar().value()) + (step if k == Qt.Key_PageDown else -step))
        elif k in (Qt.Key_Down, Qt.Key_Up):
            self.scroll_to((self.goal if self.goal is not None else self.verticalScrollBar().value()) + (90 if k == Qt.Key_Down else -90))
        elif k in (Qt.Key_Right, Qt.Key_Left):
            self.go_to(self.current + (1 if k == Qt.Key_Right else -1))
        elif k in (Qt.Key_Home, Qt.Key_End):
            self.go_to(0 if k == Qt.Key_Home else len(self.items_) - 1)
        else:
            super().keyPressEvent(e)

    def keyReleaseEvent(self, e):
        if e.key() == Qt.Key_Space and not e.isAutoRepeat():
            self.space = False
            self._cursor()
        super().keyReleaseEvent(e)


_known = None


def _families():
    global _known
    if _known is None:
        _known = set(QFontDatabase.families())
    return _known
