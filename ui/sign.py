"""Make a signature: draw it, type it, or take it from a photo."""
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QPointF, QRect, QRectF, QStandardPaths, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QFontMetricsF, QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QDialog, QFileDialog, QHBoxLayout, QLineEdit, QStackedWidget, QToolButton, QVBoxLayout, QWidget

from core.system import MAC

from .theme import C
from .widgets import Segmented, Swatches, button, clear, label

INKS = ["#1d1d1f", "#1a3e8f", "#0071e3"]


def folder():
    path = Path(QStandardPaths.writableLocation(QStandardPaths.AppDataLocation)) / "signatures"
    path.mkdir(parents=True, exist_ok=True)
    path.chmod(0o700)   # a signature is private
    return path


def png(image):
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QBuffer.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(data)


def trim(image):
    """Cut the empty border off a see-through picture; None when it is all empty."""
    from PIL import Image
    image = image.convertToFormat(QImage.Format_RGBA8888)
    im = Image.frombuffer("RGBA", (image.width(), image.height()), bytes(image.constBits()), "raw", "RGBA", image.bytesPerLine(), 1)
    box = im.getchannel("A").getbbox()
    if not box:
        return None
    return image.copy(QRect(box[0], box[1], box[2] - box[0], box[3] - box[1]).adjusted(-6, -6, 6, 6) & image.rect())


def from_photo(path):
    """Keep the ink of a photographed signature and drop the paper."""
    from PIL import ImageChops, ImageFilter, ImageOps

    from core.to_pdf import load_image
    im = load_image(path)
    im.thumbnail((1400, 1400))
    if im.mode in ("RGBA", "LA") and im.getchannel("A").getextrema()[0] < 40:
        im = im.convert("RGBA")
    else:
        rgb = im.convert("RGB")
        gray = ImageOps.grayscale(rgb)
        # Paper is rarely evenly lit, so compare with the brightness around each spot.
        paper = gray.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(25))
        ink = ImageChops.subtract(paper, gray)
        im = rgb.convert("RGBA")
        im.putalpha(ink.point(lambda v: 0 if v < 28 else min(255, (v - 28) * 4)))
    return QImage(im.tobytes(), im.width, im.height, im.width * 4, QImage.Format_RGBA8888).copy()


class Pad(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedSize(560, 200)
        self.setCursor(Qt.CrossCursor)
        self.strokes, self.color = [], INKS[1]

    def mousePressEvent(self, e):
        self.strokes.append([e.position()])
        self.update()

    def mouseMoveEvent(self, e):
        if self.strokes and (e.position() - self.strokes[-1][-1]).manhattanLength() > 1.5:
            self.strokes[-1].append(e.position())
            self.update()

    def draw(self, p):
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(self.color), 3.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        for s in self.strokes:
            path = QPainterPath(s[0])
            if len(s) == 1:
                path.lineTo(s[0] + QPointF(0.5, 0))
            for a, b in zip(s[1:], s[2:]):   # curves through the middles look like a pen
                path.quadTo(a, (a + b) / 2)
            path.lineTo(s[-1])
            p.drawPath(path)

    def image(self):
        im = QImage(self.width() * 3, self.height() * 3, QImage.Format_ARGB32)
        im.fill(Qt.transparent)
        p = QPainter(im)
        p.scale(3, 3)
        self.draw(p)
        p.end()
        return trim(im)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(QColor("white"))
        p.setPen(QPen(QColor(C["line"])))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 14, 14)
        p.setPen(QPen(QColor("#c7c7cc"), 1, Qt.DashLine))
        p.drawLine(40, 150, self.width() - 40, 150)
        if not self.strokes:
            p.setPen(QColor("#a1a1a6"))
            p.drawText(self.rect(), Qt.AlignCenter, f"Sign here with the mouse or {'trackpad' if MAC else 'touchpad'}")
        self.draw(p)


class Typed(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedSize(560, 200)
        have = set(QFontDatabase.families())
        wish = ("Dancing Script", "Great Vibes", "Alex Brush", "Pacifico", "Caveat", "Z003", "URW Chancery L", "Comic Neue", "Charis SIL", "DejaVu Serif",
                "Snell Roundhand", "Savoye LET", "Bradley Hand", "Noteworthy")   # the last four are on every Mac
        self.fonts = [f for f in wish if f in have][:4] or [self.font().family()]
        self.family, self.color = self.fonts[0], INKS[1]
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        self.text = QLineEdit(placeholderText="Type your name")
        self.text.textChanged.connect(self.update)
        col.addWidget(self.text)
        col.addStretch()
        pick = Segmented([(f, f"Style {n}") for n, f in enumerate(self.fonts, 1)], self.family)
        pick.changed.connect(self._pick)
        pick.setVisible(len(self.fonts) > 1)
        col.addWidget(pick)

    def _pick(self, f):
        self.family = f
        self.update()

    def pen_font(self, size):
        font = QFont(self.family)
        font.setPixelSize(size)
        font.setItalic(self.family in ("Charis SIL", "DejaVu Serif", "Comic Neue"))
        return font

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(1, 46, 558, 104)
        p.setBrush(QColor("white"))
        p.setPen(QPen(QColor(C["line"])))
        p.drawRoundedRect(r, 14, 14)
        p.setFont(self.pen_font(52))
        p.setPen(QColor(self.color))
        p.drawText(r, Qt.AlignCenter, self.text.text())

    def image(self):
        text = self.text.text().strip()
        if not text:
            return None
        font = self.pen_font(150)
        m = QFontMetricsF(font)
        im = QImage(int(m.horizontalAdvance(text)) + 160, int(m.height()) + 80, QImage.Format_ARGB32)
        im.fill(Qt.transparent)
        p = QPainter(im)
        p.setRenderHint(QPainter.Antialiasing)
        p.setFont(font)
        p.setPen(QColor(self.color))
        p.drawText(im.rect(), Qt.AlignCenter, text)
        p.end()
        return trim(im)


class Photo(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedSize(560, 200)
        self.picture = None
        col = QVBoxLayout(self)
        self.show_ = label("A photo or scan of your signature on white paper works well.", "dim", wrap=True)
        self.show_.setAlignment(Qt.AlignCenter)
        col.addWidget(self.show_, 1)
        col.addWidget(button("Choose picture", self.choose, icon_name="image"), 0, Qt.AlignHCenter)

    def choose(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose a picture", "", "Pictures (*.png *.jpg *.jpeg *.webp *.bmp *.heic *.tif *.tiff)")
        if path:
            self.load(path)

    def load(self, path):
        try:
            self.picture = trim(from_photo(path))
        except Exception:
            self.picture = None
        if self.picture:
            self.show_.setStyleSheet("background:white;border-radius:14px")
            self.show_.setPixmap(QPixmap.fromImage(self.picture).scaled(520, 130, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        else:
            self.show_.setText("No signature could be found in that picture.")

    def image(self):
        return self.picture


class SignDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Your signature")
        self.data = None
        col = QVBoxLayout(self)
        col.setContentsMargins(26, 24, 26, 22)
        col.setSpacing(16)
        col.addWidget(label("Your signature", "h2"))
        self.saved = QHBoxLayout()
        self.saved.setSpacing(10)
        col.addLayout(self.saved)
        self.show_saved()
        tabs = Segmented([(0, "Draw"), (1, "Type"), (2, "From a photo")], 0)
        col.addWidget(tabs)
        self.stack = QStackedWidget()
        self.pad, self.typed, self.photo = Pad(), Typed(), Photo()
        for w in (self.pad, self.typed, self.photo):
            self.stack.addWidget(w)
        col.addWidget(self.stack)
        row = QHBoxLayout()
        self.inks = Swatches(INKS, INKS[1])
        self.inks.changed.connect(self._ink)
        row.addWidget(self.inks)
        self.again = button("Clear", self._clear, "link")
        row.addWidget(self.again)
        row.addStretch()
        row.addWidget(button("Cancel", self.reject))
        use = button("Use signature", self.use, "primary")
        use.setDefault(True)
        row.addWidget(use)
        col.addLayout(row)
        tabs.changed.connect(lambda n: (self.stack.setCurrentIndex(n), self.inks.setVisible(n < 2), self.again.setVisible(n == 0)))
        self.problem = label("", "small")
        col.addWidget(self.problem)

    def show_saved(self):
        clear(self.saved)
        for path in sorted(folder().glob("*.png"), key=lambda p: -p.stat().st_mtime)[:3]:
            b = QToolButton()
            b.setIcon(QPixmap(str(path)))
            b.setIconSize(b.iconSize() * 5)
            b.setFixedSize(150, 64)
            b.setToolTip("Use this signature")
            b.setStyleSheet(f"QToolButton{{background:white;border:1px solid {C['line']};border-radius:12px}} QToolButton:hover{{border-color:{C['accent']}}}")
            b.clicked.connect(lambda _=False, p=path: self._take(p.read_bytes()))
            remove = button("Delete", lambda p=path: (p.unlink(missing_ok=True), self.show_saved()), "link")
            box = QVBoxLayout()
            box.setSpacing(0)
            box.addWidget(b)
            box.addWidget(remove, 0, Qt.AlignHCenter)
            self.saved.addLayout(box)
        self.saved.addStretch()

    def _ink(self, c):
        self.pad.color = self.typed.color = c
        self.stack.currentWidget().update()

    def _clear(self):
        self.pad.strokes = []
        self.pad.update()

    def _take(self, data):
        self.data = data
        self.accept()

    def use(self):
        image = self.stack.currentWidget().image()
        if image is None:
            self.problem.setText("There is no signature yet.")
            return
        data = png(image)
        n = 1
        while (folder() / f"{n}.png").exists():
            n += 1
        (folder() / f"{n}.png").write_bytes(data)
        self._take(data)
