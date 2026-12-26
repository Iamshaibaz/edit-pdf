"""The start page: open a file, search, and every tool as a card."""
from pathlib import Path

from PySide6.QtCore import QEasingCurve, QRectF, QSize, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QAbstractButton, QButtonGroup, QFrame, QHBoxLayout, QLineEdit, QScrollArea, QVBoxLayout, QWidget

from core.registry import COLORS, GROUPS, TOOLS

from .theme import C, icon, pixmap
from .widgets import Flow, button, clear, label

GROUP_ICONS = dict(zip(GROUPS, ("grid", "compress", "convert", "page-out", "edit", "lock", "sparkle")))


class ToolCard(QAbstractButton):
    def __init__(self, tool):
        super().__init__()
        self.tool, self.lift = tool, 0.0
        self.setText(tool.name)
        self.setToolTip(tool.about)
        self.setAccessibleDescription(tool.about)
        self.setCursor(Qt.PointingHandCursor)
        self.rise = QVariantAnimation(self, duration=140, easingCurve=QEasingCurve(QEasingCurve.OutCubic))
        self.rise.valueChanged.connect(self._lift)

    def sizeHint(self):
        return QSize(240, 128)

    def _lift(self, v):
        self.lift = v
        self.update()

    def _go(self, to):
        self.rise.stop()
        self.rise.setStartValue(self.lift)
        self.rise.setEndValue(to)
        self.rise.start()

    def enterEvent(self, _):
        self._go(1.0)

    def leaveEvent(self, _):
        self._go(0.0)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        tint = QColor(COLORS[self.tool.group])
        r = QRectF(self.rect()).adjusted(3, 4 - 2 * self.lift, -3, -6 - 2 * self.lift)
        for n in range(4):   # soft shadow that grows as the card lifts
            shade = QColor(0, 0, 0, round((5 + 7 * self.lift)))
            p.setPen(Qt.NoPen)
            p.setBrush(shade)
            p.drawRoundedRect(r.adjusted(-n / 2, 1 + n * (0.4 + self.lift), n / 2, n * (0.4 + self.lift)), 16 + n / 2, 16 + n / 2)
        p.setBrush(QColor(C["card"]))
        p.setPen(QPen(QColor(C["accent"]) if self.hasFocus() else tint if self.lift > 0.5 else QColor(C["line"]), 1.6 if self.hasFocus() else 1))
        p.drawRoundedRect(r, 16, 16)
        box = QRectF(r.x() + 16, r.y() + 16, 38, 38)
        path = QPainterPath()
        path.addRoundedRect(box, 11, 11)
        p.fillPath(path, tint)
        p.drawPixmap(int(box.x() + 8), int(box.y() + 8), pixmap(self.tool.icon, "white", 22))
        font = QFont(self.font())
        font.setPointSizeF(font.pointSizeF() + 0.5)
        font.setWeight(QFont.DemiBold)
        p.setFont(font)
        p.setPen(QColor(C["text"]))
        p.drawText(QRectF(box.right() + 12, box.y(), r.right() - box.right() - 22, 38), Qt.AlignVCenter | Qt.TextWordWrap, self.tool.name)
        font = QFont(self.font())
        font.setPointSizeF(font.pointSizeF() - 0.8)
        p.setFont(font)
        p.setPen(QColor(C["dim"]))
        p.drawText(QRectF(r.x() + 16, box.bottom() + 9, r.width() - 28, r.bottom() - box.bottom() - 14), Qt.AlignTop | Qt.TextWordWrap, self.tool.about)


class DropZone(QFrame):
    clicked = Signal()

    def __init__(self, title, about, action):
        super().__init__()
        self.setMinimumHeight(128)
        self.setCursor(Qt.PointingHandCursor)
        self.hot = False
        row = QHBoxLayout(self)
        row.setContentsMargins(28, 20, 28, 20)
        row.setSpacing(18)
        self.mark = label()
        text = QVBoxLayout()
        text.setSpacing(3)
        text.addStretch()
        text.addWidget(label(title, "h3"))
        text.addWidget(label(about, "dim", wrap=True))
        text.addStretch()
        row.addWidget(self.mark)
        row.addLayout(text, 1)
        row.addWidget(button(action, self.clicked.emit, "primary"))
        self.recolor()

    def recolor(self):
        self.mark.setPixmap(pixmap("page-plus", C["accent2"], 44, weight=1.3))

    def set_hot(self, on):
        self.hot = on
        self.update()

    def mouseReleaseEvent(self, _):
        self.clicked.emit()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(QColor(C["soft"] if self.hot else C["card"]))
        p.setPen(QPen(QColor(C["accent"] if self.hot else C["faint"]), 1.5, Qt.DashLine))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 18, 18)


class RecentRow(QAbstractButton):
    def __init__(self, path):
        super().__init__()
        self.path = Path(path)
        self.setText(self.path.name)
        self.setToolTip(str(path))
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(32)

    def sizeHint(self):
        return QSize(180, 32)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if self.underMouse() or self.hasFocus():
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(C["hover"]))
            p.drawRoundedRect(self.rect(), 9, 9)
        p.drawPixmap(10, 7, pixmap("file", C["dim"], 18))
        p.setPen(QColor(C["text"]))
        p.drawText(self.rect().adjusted(36, 0, -8, 0), Qt.AlignVCenter,
                   QFontMetrics(p.font()).elidedText(self.path.name, Qt.ElideMiddle, self.width() - 46))

    def enterEvent(self, _):
        self.update()

    leaveEvent = enterEvent


class Home(QWidget):
    open_file = Signal()
    open_recent = Signal(str)
    open_tool = Signal(str)

    def __init__(self, name):
        super().__init__()
        self.setObjectName("page")
        self.setAttribute(Qt.WA_StyledBackground)
        self.group = None
        whole = QHBoxLayout(self)
        whole.setContentsMargins(0, 0, 0, 0)
        whole.setSpacing(0)

        side = QFrame()
        side.setObjectName("side")
        side.setFixedWidth(224)
        self.nav = QVBoxLayout(side)
        self.nav.setContentsMargins(12, 20, 12, 12)
        self.nav.setSpacing(2)
        title = label(name, "h2")
        title.setContentsMargins(10, 0, 0, 12)
        self.nav.addWidget(title)
        self.tabs = QButtonGroup(self)
        for name, mark in ((None, "all"), *GROUP_ICONS.items()):
            b = button(name or "All tools", lambda n=name: self.choose(n), "nav", mark)
            b.setIcon(icon(mark, COLORS.get(name, C["text"]), 18))
            b.setIconSize(QSize(18, 18))
            b.setCheckable(True)
            b.setChecked(name is None)
            self.tabs.addButton(b)
            self.nav.addWidget(b)
        self.recent_title = label("Recent", "small")
        self.recent_title.setContentsMargins(10, 18, 0, 4)
        self.nav.addWidget(self.recent_title)
        self.recent = QVBoxLayout()
        self.recent.setSpacing(1)
        self.nav.addLayout(self.recent)
        self.nav.addStretch()
        note = label("Your files stay on this computer.", "small", wrap=True)
        note.setContentsMargins(10, 0, 0, 4)
        self.nav.addWidget(note)
        whole.addWidget(side)

        self.scroll = QScrollArea(widgetResizable=True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        inner = QWidget()
        inner.setObjectName("clear")
        outer = QHBoxLayout(inner)
        outer.setContentsMargins(36, 30, 36, 40)
        column = QWidget()
        column.setMaximumWidth(1320)
        self.body = QVBoxLayout(column)
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(16)
        outer.addWidget(column, 1)
        head = QHBoxLayout()
        self.title = label("What would you like to do?", "h1")
        head.addWidget(self.title, 1)
        self.search = QLineEdit(placeholderText="Search tools", clearButtonEnabled=True)
        self.search.setObjectName("search")
        self.search.setFixedWidth(280)
        self.find_action = self.search.addAction(icon("search", C["dim"], 18), QLineEdit.LeadingPosition)
        self.search.textChanged.connect(self.show_tools)
        self.search.returnPressed.connect(self._first)
        head.addWidget(self.search)
        self.body.addLayout(head)
        self.drop = DropZone("Open a PDF to read or edit it", "Drop a file anywhere in this window, or choose one. "
                             "Word files, pictures and more are turned into a PDF first.", "Open file")
        self.drop.clicked.connect(self.open_file)
        self.body.addWidget(self.drop)
        self.sections = {}
        for g in GROUPS:
            head = label(g, "h3")
            head.setContentsMargins(4, 10, 0, 0)
            box = QWidget()
            grid = Flow(238, 134)
            box.setLayout(grid)
            cards = []
            for t in (t for t in TOOLS if t.group == g):
                card = ToolCard(t)
                card.clicked.connect(lambda _=False, i=t.id: self.open_tool.emit(i))
                grid.addWidget(card)
                cards.append(card)
            self.body.addWidget(head)
            self.body.addWidget(box)
            self.sections[g] = (head, box, cards)
        self.nothing = label("No tool matches that. Try words like join, shrink, password or picture.", "dim")
        self.body.addWidget(self.nothing)
        self.body.addStretch()
        self.scroll.setWidget(inner)
        whole.addWidget(self.scroll, 1)
        self.show_tools()

    def choose(self, group):
        self.group = group
        self.search.clear()
        self.show_tools()
        self.scroll.verticalScrollBar().setValue(0)

    def matches(self, tool):
        words = self.search.text().lower().split()
        text = f"{tool.name} {tool.about} {tool.also} {tool.group}".lower()
        return all(w in text for w in words)

    def show_tools(self):
        searching = bool(self.search.text().strip())
        found = False
        for g, (head, box, cards) in self.sections.items():
            here = searching or self.group in (None, g)
            hits = [c for c in cards if self.matches(c.tool)]
            for c in cards:
                c.setVisible(c in hits)
            head.setVisible(here and bool(hits))
            box.setVisible(here and bool(hits))
            box.layout().invalidate()
            box.updateGeometry()
            found = found or bool(here and hits)
        self.nothing.setVisible(not found)
        self.drop.setVisible(not searching and self.group is None)
        self.title.setText("Search" if searching else self.group or "What would you like to do?")

    def _first(self):
        for _, _, cards in self.sections.values():
            for c in cards:
                if self.matches(c.tool):
                    self.open_tool.emit(c.tool.id)
                    return

    def set_recent(self, paths):
        clear(self.recent)
        for path in paths[:7]:
            row = RecentRow(path)
            row.clicked.connect(lambda _=False, p=path: self.open_recent.emit(p))
            self.recent.addWidget(row)
        self.recent_title.setVisible(bool(paths))
