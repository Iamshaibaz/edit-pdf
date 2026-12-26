"""Small shared controls."""
from PySide6.QtCore import Property, QEasingCurve, QPoint, QPropertyAnimation, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPen, QShortcut
from PySide6.QtWidgets import (
    QAbstractButton, QButtonGroup, QColorDialog, QComboBox, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel,
    QLayout, QMessageBox, QPushButton, QSizePolicy, QToolButton, QWidget,
)

from .theme import C, icon, pixmap


def label(text="", name="", wrap=False):
    w = QLabel(text)
    w.setObjectName(name)
    w.setWordWrap(wrap)
    w.setTextFormat(Qt.PlainText)
    return w


class Name(QLabel):
    """A file name; dots take the place of its middle when there is little room."""

    def __init__(self):
        super().__init__()
        self.setObjectName("h3")
        self.setTextFormat(Qt.PlainText)

    def paintEvent(self, _):
        p, r = QPainter(self), self.contentsRect()
        p.setPen(QColor(C["text"]))
        p.drawText(r, Qt.AlignVCenter, self.fontMetrics().elidedText(self.text(), Qt.ElideMiddle, r.width()))


def button(text, slot=None, name="", icon_name=""):
    b = QPushButton(text)
    b.setObjectName(name)
    b.setCursor(Qt.PointingHandCursor)
    b.icon_name = icon_name
    if icon_name:
        b.setIcon(icon(icon_name, "white" if name in ("primary", "big") else None, 18))
    if slot:
        b.clicked.connect(lambda: slot())
    return b


class IconButton(QToolButton):
    """Icon, with a caption below when `text` is given. Recoloured when the theme changes."""

    def __init__(self, name, tip, slot=None, text="", checkable=False, size=20):
        super().__init__()
        self.name, self.size_ = name, size
        self.setToolTip(tip)
        self.setAccessibleName(tip)
        self.setCheckable(checkable)
        self.setIconSize(QSize(size, size))
        self.setFocusPolicy(Qt.TabFocus)
        if text:
            self.setText(text)
            self.setObjectName("tool")
            self.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        if slot:
            self.clicked.connect(lambda: slot())
        self.toggled.connect(self.recolor)
        self.recolor()

    def set_icon(self, name):
        self.name = name
        self.recolor()

    def recolor(self, *_):
        self.setIcon(icon(self.name, C["accent2"] if self.isChecked() else C["text"], self.size_))


class Switch(QAbstractButton):
    def __init__(self, on=False):
        super().__init__()
        self.setCheckable(True)
        self.setChecked(on)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(42, 25)
        self._spot = float(on)
        self.move_ = QPropertyAnimation(self, b"spot", self)
        self.move_.setDuration(160)
        self.move_.setEasingCurve(QEasingCurve.OutCubic)
        self.toggled.connect(self._slide)

    def _slide(self, on):
        self.move_.stop()
        self.move_.setEndValue(float(on))
        self.move_.start()

    def _get(self):
        return self._spot

    def _set(self, v):
        self._spot = v
        self.update()

    spot = Property(float, _get, _set)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        off, on = QColor(C["press"]), QColor(C["good"])
        t = self._spot
        p.setBrush(QColor(*(round(a + (b - a) * t) for a, b in zip(off.getRgb()[:3], on.getRgb()[:3]))))
        p.setPen(QPen(QColor(C["accent"]), 2) if self.hasFocus() else Qt.NoPen)
        p.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 12, 12)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("white"))
        p.drawEllipse(QRect(round(3 + t * 17), 3, 19, 19))


class Choice(QComboBox):
    """A drop-down holding (value, label) pairs. The wheel scrolls the page instead of changing it."""

    def __init__(self, choices, value=None):
        super().__init__()
        for v, text in choices:
            self.addItem(text, v)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        if value is not None:
            self.setCurrentIndex(max(0, self.findData(value)))

    def value(self):
        return self.currentData()

    def wheelEvent(self, e):
        e.ignore()

    def paintEvent(self, e):
        super().paintEvent(e)
        QPainter(self).drawPixmap(self.width() - 24, (self.height() - 14) // 2, pixmap("down", C["dim"], 14))


class Segmented(QFrame):
    """A row of joined buttons where one is chosen."""
    changed = Signal(object)

    def __init__(self, choices, value):
        super().__init__()
        self.setStyleSheet(f"QFrame{{background:{C['hover']};border-radius:10px}}"
                           "QPushButton{background:transparent;border:none;padding:6px 12px;border-radius:8px}"
                           f"QPushButton:checked{{background:{C['pick']};font-weight:600}}")
        row = QHBoxLayout(self)
        row.setContentsMargins(3, 3, 3, 3)
        row.setSpacing(2)
        self.group = QButtonGroup(self)
        self._value = value
        for v, text in choices:
            b = button(text)
            b.setCheckable(True)
            b.setChecked(v == value)
            b.clicked.connect(lambda _=False, v=v: self._pick(v))
            self.group.addButton(b)
            row.addWidget(b, 1)

    def _pick(self, v):
        if v != self._value:
            self._value = v
            self.changed.emit(v)

    def value(self):
        return self._value


class Swatches(QWidget):
    """Round colour buttons plus one for any other colour."""
    changed = Signal(str)

    def __init__(self, colors, value):
        super().__init__()
        self.colors, self._value = list(colors), value
        if value not in self.colors:
            self.colors[-1] = value
        self.setFixedSize(len(colors) * 28 + 28, 28)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Colour")
        self.setFocusPolicy(Qt.TabFocus)

    def value(self):
        return self._value

    def set_value(self, v):
        if v not in self.colors:
            self.colors[-1] = v
        self._value = v
        self.update()
        self.changed.emit(v)

    def mousePressEvent(self, e):
        n = int(e.position().x() // 28)
        if n < len(self.colors):
            self.set_value(self.colors[n])
        else:
            c = QColorDialog.getColor(QColor(self._value), self, "Colour")
            if c.isValid():
                self.set_value(c.name())

    def keyPressEvent(self, e):
        step = {Qt.Key_Left: -1, Qt.Key_Right: 1}.get(e.key())
        if step is None:
            return super().keyPressEvent(e)
        self.set_value(self.colors[(self.colors.index(self._value) + step) % len(self.colors)])

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        for n, c in enumerate(self.colors):
            if c == self._value:
                p.setPen(QPen(QColor(C["accent"]), 2))
                p.setBrush(Qt.NoBrush)
                p.drawEllipse(n * 28 + 2, 2, 24, 24)
            p.setPen(QPen(QColor(C["faint"]), 1))
            p.setBrush(QColor(c))
            p.drawEllipse(n * 28 + 5, 5, 18, 18)
        p.drawPixmap(len(self.colors) * 28 + 5, 5, pixmap("plus", C["dim"], 18))


class Flow(QLayout):
    """Cards in as many equal columns as fit."""

    def __init__(self, least=230, height=None, gap=14):
        super().__init__()
        self.items, self.least, self.fixed, self.gap = [], least, height, gap

    def addItem(self, item):
        self.items.append(item)

    def count(self):
        return len(self.items)

    def itemAt(self, n):
        return self.items[n] if 0 <= n < len(self.items) else None

    def takeAt(self, n):
        return self.items.pop(n) if 0 <= n < len(self.items) else None

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._place(QRect(0, 0, width, 0), False)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._place(rect, True)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        return QSize(self.least, self.fixed or 80)

    def _place(self, rect, really):
        shown = [i for i in self.items if not i.isEmpty()]
        columns = max(1, (rect.width() + self.gap) // (self.least + self.gap))
        width = (rect.width() - self.gap * (columns - 1)) // columns
        high = self.fixed or max((i.sizeHint().height() for i in shown), default=0)
        if really:
            for n, item in enumerate(shown):
                r, c = divmod(n, columns)
                item.setGeometry(QRect(rect.x() + c * (width + self.gap), rect.y() + r * (high + self.gap), width, high))
        rows = -(-len(shown) // columns)
        return rows * high + max(0, rows - 1) * self.gap


class Toast(QFrame):
    """A short message that floats in at the bottom and leaves by itself."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("toast")
        row = QHBoxLayout(self)
        row.setContentsMargins(16, 10, 16, 10)
        row.setSpacing(10)
        self.mark, self.text = QLabel(), label(wrap=False)
        self.action = button("", name="link")
        for w in (self.mark, self.text, self.action):
            row.addWidget(w)
        self.fade = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self.fade)
        self.show_ = QPropertyAnimation(self.fade, b"opacity", self)
        self.show_.setDuration(180)
        self.timer = QTimer(self, singleShot=True, timeout=self.leave)
        self.show_.finished.connect(lambda: self.fade.opacity() < 0.05 and self.hide())
        self.slot = None
        self.action.clicked.connect(lambda: (self.leave(), self.slot and self.slot()))
        self.hide()

    def say(self, text, kind="check", action="", slot=None, stay=4200):
        color = {"check": C["good"], "close": C["danger"]}.get(kind, C["accent2"])
        self.mark.setPixmap(pixmap(kind, color, 20))
        self.text.setText(text)
        self.action.setText(action)
        self.action.setVisible(bool(action))
        self.slot = slot
        self.adjustSize()
        self.place()
        self.show()
        self.raise_()
        self.show_.stop()
        self.show_.setStartValue(self.fade.opacity() if self.isVisible() else 0.0)
        self.show_.setEndValue(1.0)
        self.show_.start()
        self.timer.start(stay)

    def place(self):
        p = self.parentWidget()
        self.move(QPoint((p.width() - self.width()) // 2, p.height() - self.height() - 74))

    def leave(self):
        self.show_.stop()
        self.show_.setStartValue(self.fade.opacity())
        self.show_.setEndValue(0.0)
        self.show_.start()


def shortcut(widget, keys, slot, context=Qt.WidgetWithChildrenShortcut):
    """A key that only works inside `widget`."""
    s = QShortcut(QKeySequence(keys), widget)
    s.setContext(context)   # given to the constructor, PySide drops it without a word
    s.activated.connect(lambda: slot())
    return s


def sure(widget, text):
    """Ask before something is lost."""
    box = QMessageBox(QMessageBox.Question, widget.window().NAME, text, QMessageBox.Yes | QMessageBox.Cancel, widget.window())
    box.setDefaultButton(QMessageBox.Cancel)
    return box.exec() == QMessageBox.Yes


def divider(vertical=True):
    w = QFrame()
    w.setObjectName("divider")
    w.setFixedSize(1, 26) if vertical else w.setFixedHeight(1)
    return w


def spacer():
    w = QWidget()
    w.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
    return w


def clear(layout):
    while layout.count():
        item = layout.takeAt(0)
        if item.widget():
            item.widget().hide()
            item.widget().deleteLater()
        elif item.layout():
            clear(item.layout())
