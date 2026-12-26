"""Colours, icons and the style sheet. Follows the desktop's light or dark mode."""
from functools import lru_cache

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QGuiApplication, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer

from core.system import MAC

LIGHT = dict(bg="#f5f5f7", panel="#fbfbfd", card="#ffffff", raised="#ffffff", hover="#ececf0", press="#e0e0e6",
             text="#1d1d1f", dim="#6e6e73", faint="#a1a1a6", line="#e3e3e8", accent="#0071e3", accent2="#0a84ff",
             pick="#ffffff", soft="#e5f0fd", desk="#e9e9ee", danger="#d92d20", good="#1f9d55", shadow="#30000000")
DARK = dict(bg="#1c1c1e", panel="#232326", card="#2a2a2d", raised="#343438", hover="#3a3a3e", press="#47474c",
            text="#f5f5f7", dim="#a1a1a6", faint="#6e6e73", line="#3a3a3e", accent="#0a84ff", accent2="#409cff",
            pick="#636368", soft="#17344f", desk="#141416", danger="#ff6961", good="#4cd07d", shadow="#90000000")
C = dict(LIGHT)

PAGE = "M6 3h8l4 4v14H6z M14 3v4h4"
ICONS = {
    # tools
    "merge": "M4 4h7v7H4z M13 13h7v7h-7z M15 7h3v3 M9 17H6v-3", "split": "M4 5h6v14H4z M14 5h6v14h-6z M12 3v18",
    "grid": "M4 4h7v7H4z M13 4h7v7h-7z M4 13h7v7H4z M13 13h7v7h-7z", "page-minus": PAGE + " M9 14h6",
    "page-out": "M12 3H5v18h9 M12 3l5 5v2 M12 3v5h5 M13 15h8 M18 12l3 3-3 3", "rotate": "M20 11a8 8 0 1 0-2.3 6.3 M20 5v6h-6",
    "scan": "M4 8V4h4 M16 4h4v4 M20 16v4h-4 M8 20H4v-4 M4 12h16", "page-plus": PAGE + " M12 11v6 M9 14h6",
    "compress": "M12 3v6 M9 6.5l3 3 3-3 M12 21v-6 M9 17.5l3-3 3 3 M4 12h16", "ocr": "M4 8V4h4 M16 4h4v4 M20 16v4h-4 M8 20H4v-4 M8.5 16l3.5-8 3.5 8 M9.8 13.3h4.4",
    "repair": "M14.5 6.5a4 4 0 0 1 5-1.9l-2.6 2.6.9 2.1 2.1.6 2-2A4.2 4.2 0 0 1 16 12.4L8.4 20a2.1 2.1 0 0 1-3-3L13 9.400a4 4 0 0 1 1.500-2.900z",
    "contrast": "M12 4a8 8 0 1 0 0 16 8 8 0 0 0 0-16z M12 4v16 M12 8h3.500 M12 12h7.500 M12 16h3.500",
    "layers": "M12 4l8 4-8 4-8-4z M4 12l8 4 8-4 M4 16l8 4 8-4", "resize": "M4 14v6h6 M20 10V4h-6 M4 20l7-7 M20 4l-7 7",
    "image": "M4 5h16v14H4z M4 16l4.500-4.500 4 4 2.500-2.500 5 5 M15.500 8.500h.01", "images": "M7 3h14v12H7z M3 8v13h14 M7 13l4-4 3 3 2-2 5 5",
    "doc": PAGE + " M9 12h6 M9 15h6 M9 18h3", "slides": "M4 4h16v11H4z M12 15v4 M8 20l4-2 4 2 M8 11l2.500-2.500 2 2L16 7.500",
    "sheet": "M4 4h16v16H4z M4 9.500h16 M4 14.500h16 M10 4v16", "table": "M4 5h16v14H4z M4 10h16 M12 5v14",
    "globe": "M12 4a8 8 0 1 0 0 16 8 8 0 0 0 0-16z M4 12h16 M12 4c5 5 5 11 0 16 M12 4c-5 5-5 11 0 16",
    "book": "M4 5c3-1 6-1 8 1 2-2 5-2 8-1v13c-3-1-6-1-8 1-2-2-5-2-8-1z M12 6v13", "text": "M5 6h14 M5 10h14 M5 14h14 M5 18h8",
    "convert": "M4 9h13 M14 5.500L17.500 9 14 12.500 M20 15H7 M10 11.500L6.500 15l3.500 3.500", "markdown": "M3 6h18v12H3z M6.500 15V9l2.500 3 2.500-3v6 M16.500 9v6 M14.500 13l2 2 2-2",
    "archive": "M4 4h16v5H4z M5.500 9v11h13V9 M10 13h4", "edit": "M4 20l1-4.500L16 4.500l3.500 3.500L8.500 19z M13.500 7l3.500 3.500",
    "highlight": "M9 14l-2 5h5l1.500-1.500 M9 14l7.500-9.500 4 3.500-7 9.500z M4 21h16", "form": "M4 5h16v5H4z M4 14h5v5H4z M5.500 16.500l1 1 1.500-2 M13 16.500h7",
    "form-plus": "M4 5h16v6H4z M4 15h7 M17 14v6 M14 17h6 M7 7v2", "stamp": "M9 13c1-3-1.500-4-1.500-6a4.500 4.500 0 0 1 9 0c0 2-2.500 3-1.500 6 M5 13h14v4H5z M5 20.500h14",
    "hash": "M9 4L7 20 M17 4l-2 16 M4 9h16 M4 15h16", "header": "M5 3h14v18H5z M8 7h8 M8 17h5", "crop": "M7 3v14h14 M3 7h14v14",
    "tag": "M4 4h7.500L20 12.500 12.500 20 4 11.500z M8 8h.01", "tag-off": "M8 4h3.500L20 12.500l-3 3 M14.500 18l-2 2L4 11.500V6 M3 3l18 18",
    "lock": "M5.500 11h13v9h-13z M8 11V8a4 4 0 0 1 8 0v3 M12 14.500v2", "unlock": "M5.500 11h13v9h-13z M8 11V8a4 4 0 0 1 7.500-2 M12 14.500v2",
    "sign": "M4 17c3-9 6-13 7.500-12S9 16 8 17.500 14 9 15 11s-2 6 0 6 3-2 5-2 M4 21h16", "redact": "M4 5h16 M4 19h10 M4 9.500h16v5H4z M4 11h16 M4 13h16",
    "erase": "M9 20l-5-5L14 5l6 6-9 9z M9 10l6 6 M9 20h11", "compare": "M4 5h6v14H4z M14 5h6v14h-6z M6 9h2 M6 12h2 M16 9h2 M16 15h2",
    "sparkle": "M11 4l1.800 5.200L18 11l-5.200 1.800L11 18l-1.800-5.200L4 11l5.200-1.800z M18.500 15.500l.8 2.200 2.200.8-2.200.8-.8 2.200-.8-2.200-2.200-.8 2.200-.8z",
    "chat": "M4 5h16v11h-9l-4 4v-4H4z M8 9h8 M8 12h5", "translate": "M3 6h10 M8 4v2 M11 6c-1 4-4 6.500-7.500 8 M5.500 9c1.500 2.500 3.500 4 6 5 M12.500 20l4-9.500 4 9.500 M14 17h5",
    # window
    "home": "M4 11l8-7 8 7v9h-5.500v-5.500h-5V20H4z", "sidebar": "M4 5h16v14H4z M9.500 5v14", "search": "M10.500 4.500a6 6 0 1 0 0 12 6 6 0 0 0 0-12z M15 15l5 5",
    "undo": "M9 6L4.500 10.500 9 15 M5 10.500h9a5 5 0 0 1 0 10h-2", "redo": "M15 6l4.500 4.500L15 15 M19 10.500h-9a5 5 0 0 0 0 10h2",
    "plus": "M12 5v14 M5 12h14", "minus": "M5 12h14", "close": "M6 6l12 12 M18 6L6 18", "back": "M14.500 5L7.500 12l7 7", "down": "M6 9l6 6 6-6", "up": "M6 15l6-6 6 6",
    "cursor": "M6 4l12 8-5.500 1.200L15 19l-2.500 1-2.500-5.800L6 18z", "hand": "M8 12V6.500a1.500 1.500 0 0 1 3 0V11 M11 10.500V5a1.500 1.500 0 0 1 3 0v6 M14 11V6.500a1.500 1.500 0 0 1 3 0V14c0 4-2 6.500-5.500 6.500S7 18.500 5 14.500c-.8-1.700 1-2.800 2.200-1.300L8 14.300",
    "addtext": "M5 7V5h11v2 M10.500 5v13 M8.500 18h4 M18 14v6 M15 17h6", "underline": "M7 4v7a5 5 0 0 0 10 0V4 M5 20h14", "strike": "M17 7c-1-4-10-4-10 .5 0 4 10 3 10 7.500s-9 5-10.500.5 M4 12h16",
    "pen": "M4 19c2-6 4-8 6-6s-1 6 2 5 3-6 8-12", "square": "M5 6h14v12H5z", "circle": "M12 5a7 7 0 1 0 0 14 7 7 0 0 0 0-14z", "line": "M5 19L19 5", "arrow": "M5 19L18 6 M10 5.500h8.500V14",
    "note": "M5 4h14v10l-5 6H5z M19 14h-5v6", "whiteout": "M5 5h14v14H5z M5 14l9-9 M5 19L19 5 M10 19l9-9", "check": "M5 12.500l4.500 4.500L19 7", "trash": "M5 7h14 M9 7V4h6v3 M7 7l1 13h8l1-13 M10.500 10.500v6 M13.500 10.500v6",
    "folder": "M4 6h6l2 2.500h8V19H4z", "copy": "M8 8h12v12H8z M16 8V4H4v12h4", "stop": "M7 7h10v10H7z", "fit": "M4 12h16 M7 9l-3 3 3 3 M17 9l3 3-3 3", "send": "M12 19V5 M6 11l6-6 6 6",
    "save": "M12 4v11 M7.500 11l4.500 4.500 4.500-4.500 M5 20h14", "file": PAGE, "checkbox": "M5 5h14v14H5z M8.500 12l2.500 2.500 4.500-5", "bold": "M8 5h5a3.500 3.500 0 0 1 0 7H8z M8 12h6a3.500 3.500 0 0 1 0 7H8z", "italic": "M10 5h7 M7 19h7 M14 5l-4 14",
    "clock": "M12 4a8 8 0 1 0 0 16 8 8 0 0 0 0-16z M12 8v4.500l3 2", "all": "M5 6h.01 M12 6h.01 M19 6h.01 M5 12h.01 M12 12h.01 M19 12h.01 M5 18h.01 M12 18h.01 M19 18h.01",
}


@lru_cache(maxsize=2000)
def pixmap(name, color, size, dpr=2.0, weight=1.7):
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" '
           f'stroke-width="{weight}" stroke-linecap="round" stroke-linejoin="round"><path d="{ICONS[name]}"/></svg>')
    pm = QPixmap(round(size * dpr), round(size * dpr))
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    QSvgRenderer(QByteArray(svg.encode())).render(p, QRectF(0, 0, size * dpr, size * dpr))
    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


def icon(name, color=None, size=20):
    ic = QIcon(pixmap(name, color or C["text"], size))
    ic.addPixmap(pixmap(name, C["faint"], size), QIcon.Disabled)
    return ic


def is_dark():
    return QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark


def apply(app, dark=None):
    C.update(DARK if (is_dark() if dark is None else dark) else LIGHT)
    pal = QPalette()
    for role, key in ((QPalette.Window, "bg"), (QPalette.Base, "card"), (QPalette.AlternateBase, "panel"), (QPalette.Button, "raised"),
                      (QPalette.WindowText, "text"), (QPalette.Text, "text"), (QPalette.ButtonText, "text"), (QPalette.PlaceholderText, "faint"),
                      (QPalette.Highlight, "accent"), (QPalette.ToolTipBase, "raised"), (QPalette.ToolTipText, "text"), (QPalette.Link, "accent2")):
        pal.setColor(role, QColor(C[key]))
    pal.setColor(QPalette.HighlightedText, QColor("white"))
    app.setPalette(pal)
    if MAC:
        font = QFontDatabase.systemFont(QFontDatabase.GeneralFont)
        font.setPointSizeF(13.5)   # points on a Mac are pixels
        app.setFont(font)
    else:
        families = set(QFontDatabase.families())
        name = next((f for f in ("Inter", "SF Pro Text", "Noto Sans", "Cantarell") if f in families), None)
        if name:
            font = QFont(name)
            font.setPointSizeF(10.5)
            font.setHintingPreference(QFont.PreferNoHinting)
            app.setFont(font)
    app.setStyleSheet(sheet())


def sheet():
    return """
* { outline: none; }
QWidget { color: %(text)s; }
QMainWindow, #page { background: %(bg)s; }
QToolTip { background: %(raised)s; color: %(text)s; border: 1px solid %(line)s; padding: 5px 8px; }
QLabel { background: transparent; }
#h1 { font-size: 30px; font-weight: 700; letter-spacing: -0.6px; }
#h2 { font-size: 21px; font-weight: 650; letter-spacing: -0.3px; }
#h3 { font-size: 15px; font-weight: 600; }
#dim { color: %(dim)s; } #small { color: %(dim)s; font-size: 12px; }
#side { background: %(panel)s; border-right: 1px solid %(line)s; }
#bar { background: %(panel)s; border-bottom: 1px solid %(line)s; }
#options { background: %(panel)s; border-bottom: 1px solid %(line)s; }
#assistant { background: %(panel)s; border-left: 1px solid %(line)s; }
#card { background: %(card)s; border: 1px solid %(line)s; border-radius: 16px; }
#pill { background: %(raised)s; border: 1px solid %(line)s; border-radius: 19px; }
#findbar { background: %(raised)s; border: 1px solid %(line)s; border-radius: 14px; }
#divider { background: %(line)s; }
#toast { background: %(raised)s; border: 1px solid %(line)s; border-radius: 14px; }
#me { background: %(accent)s; color: white; border-radius: 14px; padding: 9px 13px; }
#ai { background: %(card)s; border: 1px solid %(line)s; border-radius: 14px; padding: 9px 13px; }

QPushButton { background: %(raised)s; border: 1px solid %(line)s; border-radius: 10px; padding: 8px 16px; font-weight: 500; }
QPushButton:hover { background: %(hover)s; } QPushButton:pressed { background: %(press)s; }
QPushButton:disabled { color: %(faint)s; }
QPushButton:focus { border-color: %(accent)s; }
QPushButton#primary { background: %(accent)s; color: white; border: 1px solid %(accent)s; font-weight: 600; }
QPushButton#primary:hover { background: %(accent2)s; } QPushButton#primary:disabled { background: %(press)s; border-color: %(press)s; color: %(faint)s; }
QPushButton#primary:focus { border-color: %(text)s; }
QPushButton#big { background: %(accent)s; color: white; border: none; border-radius: 13px; padding: 13px 20px; font-size: 15px; font-weight: 600; }
QPushButton#big:hover { background: %(accent2)s; } QPushButton#big:disabled { background: %(press)s; color: %(faint)s; }
QPushButton#link { background: transparent; border: none; color: %(accent2)s; padding: 4px 6px; } QPushButton#link:hover { text-decoration: underline; }
QPushButton#nav { background: transparent; border: none; border-radius: 9px; text-align: left; padding: 8px 10px; font-weight: 500; }
QPushButton#nav:hover { background: %(hover)s; } QPushButton#nav:checked { background: %(soft)s; color: %(accent2)s; font-weight: 600; }

#segmented { background: %(hover)s; border-radius: 10px; }
#segmented QPushButton { background: transparent; border: none; padding: 6px 12px; border-radius: 8px; }
#segmented QPushButton:checked { background: %(pick)s; font-weight: 600; }

QToolButton { background: transparent; border: none; border-radius: 9px; padding: 6px; }
QToolButton:hover { background: %(hover)s; } QToolButton:pressed { background: %(press)s; }
QToolButton:checked { background: %(soft)s; color: %(accent2)s; }
QToolButton:focus { background: %(hover)s; }
QToolButton#tool { padding: 5px 7px 4px 7px; font-size: 11px; }
QToolButton::menu-indicator { image: none; }

QLineEdit, QTextEdit, QPlainTextEdit, QSpinBox, QComboBox { background: %(card)s; border: 1px solid %(line)s; border-radius: 9px; padding: 7px 10px; selection-background-color: %(accent)s; selection-color: white; }
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QSpinBox:focus, QComboBox:focus { border: 1px solid %(accent)s; }
QLineEdit#search { border-radius: 12px; padding: 10px 14px 10px 8px; font-size: 14px; }
QComboBox::drop-down { border: none; width: 26px; }
QComboBox::down-arrow { image: none; }
QComboBox QAbstractItemView { background: %(raised)s; border: 1px solid %(line)s; border-radius: 8px; padding: 4px; selection-background-color: %(accent)s; selection-color: white; }
QSpinBox::up-button, QSpinBox::down-button { width: 0; border: none; }
QSlider { min-height: 24px; }
QSlider::groove:horizontal { height: 4px; border-radius: 2px; background: %(press)s; } QSlider::sub-page:horizontal { background: %(accent)s; border-radius: 2px; }
QSlider::handle:horizontal { width: 18px; height: 18px; margin: -7px 0; border-radius: 9px; background: white; border: 1px solid %(line)s; }
QProgressBar { background: %(press)s; border: none; border-radius: 3px; height: 6px; } QProgressBar::chunk { background: %(accent)s; border-radius: 3px; }

QMenu { background: %(raised)s; border: 1px solid %(line)s; border-radius: 10px; padding: 6px; }
QMenu::item { padding: 7px 28px 7px 12px; border-radius: 6px; } QMenu::item:selected { background: %(accent)s; color: white; } QMenu::item:disabled { color: %(faint)s; }
QMenu::separator { height: 1px; background: %(line)s; margin: 5px 8px; } QMenu::icon { padding-left: 8px; }
QDialog, QMessageBox { background: %(bg)s; }
QScrollArea, QScrollArea > QWidget > QWidget#clear { background: transparent; border: none; }
QScrollBar:vertical { background: transparent; width: 12px; margin: 2px; } QScrollBar:horizontal { background: transparent; height: 12px; margin: 2px; }
QScrollBar::handle { background: %(press)s; border-radius: 4px; min-height: 36px; min-width: 36px; } QScrollBar::handle:hover { background: %(faint)s; }
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page { background: transparent; border: none; width: 0; height: 0; }
""" % C
