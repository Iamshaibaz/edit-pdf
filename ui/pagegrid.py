"""Small pictures of every page: click to go there, drag to reorder."""
from PySide6.QtCore import QMimeData, QPoint, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QDrag, QPainter, QPen
from PySide6.QtWidgets import QAbstractScrollArea, QApplication, QFrame

from .canvas import to_pixmap
from .theme import C

MIME = "application/x-edit-pdf-pages"


class PageGrid(QAbstractScrollArea):
    opened = Signal(int)
    moved = Signal(list, int)       # pages, before which page
    menu = Signal(QPoint)
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.setFrameShape(QFrame.NoFrame)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("Page overview")
        self.viewport().setAcceptDrops(True)
        self.setAcceptDrops(True)
        self.doc, self.pics, self.current = None, {}, 0
        self.chosen, self.anchor, self.wide, self.press, self.drop = set(), 0, 132, None, None
        self.passing = False   # the choice only counts while its page is in sight
        self.timer = QTimer(self, singleShot=True, interval=0, timeout=self._draw_next)
        self.verticalScrollBar().valueChanged.connect(lambda: (self.viewport().update(), self.timer.start()))

    def set_doc(self, doc, touched=None):
        if self.doc is None or touched is None or len(self.pics) > len(doc):
            self.pics.clear()
        for n in touched or ():
            self.pics.pop(n, None)
        self.doc = doc
        self.chosen = {n for n in self.chosen if n < len(doc)}
        self.current, self.anchor = min(self.current, len(doc) - 1), min(self.anchor, len(doc) - 1)
        self._measure()
        self.timer.start()
        self.viewport().update()

    def set_wide(self, wide):
        self.wide = wide
        self.pics.clear()
        self._measure()
        self.timer.start()
        self.viewport().update()

    def set_current(self, n, reveal=True):
        self.current = n
        if reveal and self.doc and self.isVisible():
            r = self.cell(n)
            bar, h = self.verticalScrollBar(), self.viewport().height()
            if r.top() < 0:
                bar.setValue(bar.value() + r.top() - 8)
            elif r.bottom() > h:
                bar.setValue(bar.value() + r.bottom() - h + 8)
        self.viewport().update()

    # ---- layout ----
    def _columns(self):
        return max(1, (self.viewport().width() - 8) // (self.wide + 26))

    def _high(self):
        return round(self.wide * 1.36) + 30

    def _measure(self):
        rows = -(-len(self.doc) // self._columns()) if self.doc else 0
        self.verticalScrollBar().setRange(0, max(0, rows * self._high() + 16 - self.viewport().height()))
        self.verticalScrollBar().setPageStep(self.viewport().height())
        self.verticalScrollBar().setSingleStep(40)

    def cell(self, n):
        r, c = divmod(n, self._columns())
        each = self.viewport().width() / self._columns()
        return QRect(round(c * each), 8 + r * self._high() - self.verticalScrollBar().value(), round(each), self._high())

    def paper(self, n):
        cell, size = self.cell(n), self.doc[n].rect
        room = QRectF(cell.center().x() - self.wide / 2, cell.y() + 4, self.wide, cell.height() - 32)
        k = min(room.width() / size.width, room.height() / size.height)
        w, h = size.width * k, size.height * k
        return QRectF(room.center().x() - w / 2, room.center().y() - h / 2, w, h)

    def at(self, pos):
        return next((n for n in range(len(self.doc) if self.doc else 0) if self.cell(n).contains(pos)), None)

    def seen(self):
        if not self.doc:
            return range(0)
        top, cols = self.verticalScrollBar().value(), self._columns()
        first = max(0, (top // self._high()) * cols)
        return range(first, min(len(self.doc), first + (self.viewport().height() // self._high() + 2) * cols))

    def resizeEvent(self, _):
        self._measure()
        self.timer.start()

    def showEvent(self, _):
        self._measure()
        self.timer.start()

    def _draw_next(self):
        if not self.isVisible():
            return
        for n in self.seen():
            if n not in self.pics:
                size = self.doc[n].rect
                try:
                    self.pics[n] = to_pixmap(self.doc[n], self.wide * self.devicePixelRatioF() / max(size.width, size.height / 1.36))
                except Exception:
                    self.pics[n] = None
                self.viewport().update()
                self.timer.start()
                return

    def paintEvent(self, _):
        p = QPainter(self.viewport())
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        for n in self.seen():
            cell, r = self.cell(n), self.paper(n)
            on = n in self.chosen
            if on:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(C["soft"]))
                p.drawRoundedRect(QRectF(cell).adjusted(4, 0, -4, -2), 10, 10)
            for k in range(3):
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(0, 0, 0, 14))
                p.drawRoundedRect(r.adjusted(-k, -k + 1, k, k + 1), 2 + k, 2 + k)
            p.fillRect(r, Qt.white)
            if self.pics.get(n):
                p.drawPixmap(r, self.pics[n], QRectF(self.pics[n].rect()))
            if n == self.current or on:
                p.setPen(QPen(QColor(C["accent"]), 2))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(r.adjusted(-2, -2, 2, 2), 3, 3)
            p.setPen(QColor(C["accent2"] if n == self.current else C["dim"]))
            p.drawText(QRect(cell.x(), cell.bottom() - 25, cell.width(), 20), Qt.AlignCenter, str(n + 1))
        if self.drop is not None:
            cols, last = self._columns(), self.drop == len(self.doc)
            cell = self.cell(self.drop - 1 if last else self.drop)
            p.setPen(QPen(QColor(C["accent"]), 3, Qt.SolidLine, Qt.RoundCap))
            if cols == 1:
                y = cell.bottom() if last else cell.top()
                p.drawLine(cell.x() + 14, y, cell.right() - 14, y)
            else:
                x = cell.right() if last else cell.left()
                p.drawLine(x, cell.top() + 8, x, cell.bottom() - 28)

    # ---- choosing and dragging ----
    def pages(self):
        """What an action applies to: the chosen pages, else the current one."""
        return sorted(self.chosen) or [self.current]

    def selectAll(self):
        self.choose(range(len(self.doc)) if self.doc else ())

    def choose(self, pages, passing=False):
        self.chosen, self.passing = set(pages), passing
        self.changed.emit()
        self.viewport().update()

    def mousePressEvent(self, e):
        n = self.at(e.position().toPoint())
        if n is None:
            return self.choose([])
        if e.button() == Qt.RightButton:
            if n not in self.chosen:
                self.choose([n], True)
                self.anchor = n
            self.opened.emit(n)
            self.menu.emit(e.globalPosition().toPoint())
            return
        self.press = e.position().toPoint()
        if e.modifiers() & Qt.ControlModifier:
            self.choose(self.chosen ^ {n})
            self.anchor = n
        elif e.modifiers() & Qt.ShiftModifier:
            self.choose(range(min(self.anchor, n), max(self.anchor, n) + 1))
        else:
            self.anchor = n
            if n not in self.chosen:
                self.choose([n], True)
            self.opened.emit(n)

    def mouseReleaseEvent(self, e):
        n = self.at(e.position().toPoint())
        if self.press and n is not None and not e.modifiers() and len(self.chosen) > 1 and e.button() == Qt.LeftButton:
            self.choose([n], True)
        self.press = None

    def mouseMoveEvent(self, e):
        if not self.press or (e.position().toPoint() - self.press).manhattanLength() < QApplication.startDragDistance():
            return
        n, self.press = self.at(self.press), None
        if n is None:
            return
        if n not in self.chosen:
            self.choose([n], True)
        drag, data = QDrag(self), QMimeData()
        data.setData(MIME, b"pages")
        drag.setMimeData(data)
        if self.pics.get(n):
            pm = self.pics[n].scaledToWidth(90, Qt.SmoothTransformation)
            if len(self.chosen) > 1:
                p = QPainter(pm)
                p.setRenderHint(QPainter.Antialiasing)
                p.setBrush(QColor(C["accent"]))
                p.setPen(Qt.NoPen)
                p.drawEllipse(4, 4, 28, 28)
                p.setPen(QColor("white"))
                p.drawText(QRect(4, 4, 28, 28), Qt.AlignCenter, str(len(self.chosen)))
                p.end()
            drag.setPixmap(pm)
            drag.setHotSpot(QPoint(45, 40))
        drag.exec(Qt.MoveAction)
        self.drop = None
        self.viewport().update()

    def _drop_spot(self, pos):
        n = self.at(pos)
        if n is None:
            return len(self.doc) if pos.y() > self.cell(0).top() else 0
        cell = self.cell(n)
        after = pos.y() > cell.center().y() if self._columns() == 1 else pos.x() > cell.center().x()
        return n + after

    def dragEnterEvent(self, e):
        if e.source() is self and e.mimeData().hasFormat(MIME):
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragMoveEvent(self, e):
        pos = e.position().toPoint()
        self.drop = self._drop_spot(pos)
        bar = self.verticalScrollBar()
        if pos.y() < 40:
            bar.setValue(bar.value() - 14)
        elif pos.y() > self.viewport().height() - 40:
            bar.setValue(bar.value() + 14)
        self.viewport().update()
        e.accept()

    def dragLeaveEvent(self, _):
        self.drop = None
        self.viewport().update()

    def dropEvent(self, e):
        spot, self.drop = self._drop_spot(e.position().toPoint()), None
        pages = self.pages()
        e.acceptProposedAction()
        # Nothing to do when the block would land where it already is.
        if pages != list(range(pages[0], pages[-1] + 1)) or not pages[0] <= spot <= pages[-1] + 1:
            QTimer.singleShot(0, lambda: self.moved.emit(pages, spot))
        self.viewport().update()

    def keyPressEvent(self, e):
        step = {Qt.Key_Left: -1, Qt.Key_Right: 1, Qt.Key_Up: -self._columns(), Qt.Key_Down: self._columns()}.get(e.key())
        if e.key() == Qt.Key_A and e.modifiers() & Qt.ControlModifier:
            self.selectAll()
        elif step and self.doc:
            n = max(0, min(len(self.doc) - 1, self.current + step))
            self.choose([n], True)
            self.anchor = n
            self.opened.emit(n)
        else:
            super().keyPressEvent(e)
