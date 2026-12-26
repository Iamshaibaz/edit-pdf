"""The editor: toolbar, page overview, the pages, and the assistant."""
import os
from pathlib import Path

import pymupdf
from PySide6.QtCore import QEasingCurve, QEvent, QPoint, QPropertyAnimation, QSettings, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QCursor, QKeySequence
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QFrame, QHBoxLayout, QLineEdit, QMenu, QPlainTextEdit, QSpinBox, QTextEdit, QVBoxLayout, QWidget,
)

from core import edit, layers, textedit
from core.document import PdfFile, open_pdf
from core.flow import plain_text
from core.system import MAC, keys

from .assistant import Assistant
from .canvas import MARKS, Canvas
from .pagegrid import PageGrid
from .theme import icon
from .widgets import Choice, IconButton, Name, Segmented, Swatches, button, clear, divider, label, shortcut, spacer, sure

INKS = ["#ff3b30", "#ff9500", "#34c759", "#0a84ff", "#af52de", "#1d1d1f"]
PENS = ["#ffd60a", "#7ee787", "#7cc7ff", "#ffa7c4", "#ffb86b"]
TOOLS = (("select", "cursor", "Select", "V", "Select text, move notes and shapes, fill in forms"),
         ("hand", "hand", "Hand", "H", "Drag the page around"), None,
         ("edit", "edit", "Edit text", "X", "Click a line and change its words"),
         ("text", "addtext", "Add text", "T", "Click anywhere and type"),
         ("image", "image", "Picture", "I", "Place a picture on the page"),
         ("sign", "sign", "Sign", "S", "Add your signature"), None,
         ("highlight", "highlight", "Highlight", "L", "Drag across words to mark them"),
         ("draw", "pen", "Draw", "D", "Draw freely"),
         ("rect", "square", "Shapes", "B", "Boxes, circles, lines and arrows"),
         ("note", "note", "Note", "N", "Pin a note to the page"), None,
         ("whiteout", "whiteout", "Cover", "W", "Paint an area white; what is below stays in the file"),
         ("redact", "redact", "Redact", "E", "Remove everything in an area for good"),
         ("crop", "crop", "Crop", "C", "Cut the page down to an area"),
         ("text-field", "form-plus", "Form", "F", "Add fields that people can fill in"))
FAMILY = {"underline": "highlight", "strike": "highlight", "ellipse": "rect", "line": "rect", "arrow": "rect", "check-field": "text-field"}
HINTS = {"select": "", "hand": "", "edit": "Point at a line until a blue box appears, then click it. Enter keeps the change, Esc drops it.",
         "whiteout": "Drag over an area to paint it white. The words below can still be found; use Redact to remove them.",
         "redact": "Drag over what must disappear. Words, pictures and drawings there are deleted for good.",
         "note": "Click where the note belongs. Double-click a note to change it."}


class Editor(QWidget):
    home = Signal()
    said = Signal(str, str)
    title_changed = Signal()
    saved = Signal(str)

    def __init__(self):
        super().__init__()
        self.setObjectName("page")
        self.setAttribute(Qt.WA_StyledBackground)
        self.file, self.warned = None, False
        whole = QVBoxLayout(self)
        whole.setContentsMargins(0, 0, 0, 0)
        whole.setSpacing(0)
        whole.addWidget(self._bar())
        self.options = QFrame()
        self.options.setObjectName("options")
        self.options_row = QHBoxLayout(self.options)
        self.options_row.setContentsMargins(18, 7, 18, 7)
        self.options_row.setSpacing(12)
        self.options.setMaximumHeight(0)
        self.unfold = QPropertyAnimation(self.options, b"maximumHeight", self)
        self.unfold.setDuration(170)
        self.unfold.setEasingCurve(QEasingCurve.OutCubic)
        self.unfold.finished.connect(self._float)
        whole.addWidget(self.options)

        middle = QHBoxLayout()
        middle.setContentsMargins(0, 0, 0, 0)
        middle.setSpacing(0)
        self.side = QFrame()
        self.side.setObjectName("side")
        side = QVBoxLayout(self.side)
        side.setContentsMargins(0, 0, 0, 0)
        side.setSpacing(0)
        self.pagebar = QFrame()
        tools = QHBoxLayout(self.pagebar)
        tools.setContentsMargins(10, 8, 10, 6)
        tools.setSpacing(2)
        self.big = [label(keys("Drag pages to reorder them. Ctrl or Shift picks several."), "dim"), spacer()]
        for w in self.big:
            tools.addWidget(w)
        for name, tip, slot in (("rotate", "Turn right", lambda: self.rotate(90)), ("copy", "Duplicate", self.duplicate),
                                ("page-plus", "Add pages", self.add_menu), ("page-out", "Save these pages as a new PDF", self.extract),
                                ("trash", "Delete pages", self.delete_pages)):
            tools.addWidget(IconButton(name, tip, slot, size=18))
        self.done_button = button("Done", lambda: self.organize(False), "primary")
        tools.addWidget(self.done_button)
        side.addWidget(self.pagebar)
        self.grid = PageGrid()
        side.addWidget(self.grid, 1)
        middle.addWidget(self.side)
        self.canvas = Canvas()
        middle.addWidget(self.canvas, 1)
        self.assistant = Assistant()
        self.assistant.get_pages, self.texts = self._texts, (None, [])
        self.assistant.closed.connect(lambda: self.show_assistant(False))
        self.assistant.hide()
        middle.addWidget(self.assistant)
        whole.addLayout(middle, 1)

        self._pill()
        self._findbar()
        c = self.canvas
        c.page_changed.connect(self._page_changed)
        c.zoom_changed.connect(lambda z: self.percent.setText(f"{round(z * 100)}%"))
        c.said.connect(self.said)
        c.change.connect(self.change)
        c.replace.connect(self.replace_text)
        c.placed.connect(lambda: self.set_tool("select"))
        c.tool_done.connect(lambda: self.set_tool("select"))
        c.selected.connect(self._selection)
        c.verticalScrollBar().valueChanged.connect(self._read_on, Qt.QueuedConnection)   # zooming passes other places on its way
        self.grid.opened.connect(lambda n: c.go_to(n))
        self.grid.moved.connect(self.move_pages)
        self.grid.menu.connect(self.page_menu)
        self._shortcuts()
        self.organize(False)

    # ---- building ----
    def _bar(self):
        bar = QFrame()
        bar.setObjectName("bar")
        row = QHBoxLayout(bar)
        row.setContentsMargins(12, 6, 14, 6)
        row.setSpacing(3)
        row.addWidget(IconButton("home", "All tools", self.home.emit))
        self.side_button = IconButton("sidebar", "Page overview", self.toggle_side)
        row.addWidget(self.side_button)
        self.name = Name()
        self.name.setContentsMargins(8, 0, 0, 0)
        self.name.setMinimumWidth(60)
        self.name.setMaximumWidth(260)
        row.addWidget(self.name)
        row.addWidget(spacer())
        self.buttons = {}
        for t in TOOLS:
            if t is None:
                row.addSpacing(5)
                row.addWidget(divider())
                row.addSpacing(5)
                continue
            tool, mark, text, key, tip = t
            b = IconButton(mark, f"{tip} ({key})", lambda t=tool: self.set_tool(t), text, True)
            self.buttons[tool] = b
            row.addWidget(b)
        row.addWidget(spacer())
        self.undo_button = IconButton("undo", keys("Undo (Ctrl+Z)"), self.undo)
        self.redo_button = IconButton("redo", keys("Redo (Ctrl+Shift+Z)"), self.redo)
        row.addWidget(self.undo_button)
        row.addWidget(self.redo_button)
        row.addWidget(IconButton("search", keys("Find (Ctrl+F)"), self.find))
        self.ai_button = IconButton("sparkle", "Assistant: summarize and ask", lambda: self.show_assistant(self.assistant.isHidden()))
        row.addWidget(self.ai_button)
        row.addSpacing(6)
        self.save_button = button("Save", self.save, "primary")
        self.save_button.setMinimumWidth(70)
        self.save_button.setToolTip(keys("Save (Ctrl+S). Save as: Ctrl+Shift+S"))
        row.addWidget(self.save_button)
        return bar

    def _pill(self):
        self.pill = QFrame(self)
        self.pill.setObjectName("pill")
        row = QHBoxLayout(self.pill)
        row.setContentsMargins(12, 3, 8, 3)
        row.setSpacing(4)
        self.number = QSpinBox(minimum=1)
        self.number.setAlignment(Qt.AlignCenter)
        self.number.setFixedWidth(46)
        self.number.setAccessibleName("Page number")
        self.number.setStyleSheet("padding:3px;border-radius:7px")
        self.number.editingFinished.connect(lambda: self.number.value() != self.canvas.current + 1 and self.canvas.go_to(self.number.value() - 1))
        self.total = label("", "dim")
        self.percent = button("100%", self.zoom_menu, "link")
        self.percent.setMinimumWidth(56)
        for w in (self.number, self.total, divider(), IconButton("minus", keys("Zoom out (Ctrl+-)"), lambda: self.canvas.set_zoom(self.canvas.zoom / 1.2), size=16),
                  self.percent, IconButton("plus", keys("Zoom in (Ctrl++)"), lambda: self.canvas.set_zoom(self.canvas.zoom * 1.2), size=16),
                  IconButton("fit", keys("Fit width (Ctrl+0)"), lambda: self.canvas.fit_page("width"), size=16)):
            row.addWidget(w)

    def _findbar(self):
        self.findbar = QFrame(self)
        self.findbar.setObjectName("findbar")
        row = QHBoxLayout(self.findbar)
        row.setContentsMargins(10, 8, 8, 8)
        row.setSpacing(4)
        self.find_text = QLineEdit(placeholderText="Find in this PDF")
        self.find_text.setFixedWidth(230)
        self.find_text.returnPressed.connect(self._find_next)
        self.find_text.textEdited.connect(lambda: self.found.setText(""))
        self.found = label("", "small")
        self.found.setMinimumWidth(64)
        self.searched = None
        for w in (self.find_text, self.found, IconButton("up", "Previous", lambda: self._find_next(-1), size=16),
                  IconButton("down", "Next (Enter)", self._find_next, size=16), IconButton("close", "Close (Esc)", self._find_close, size=16)):
            row.addWidget(w)
        shortcut(self.findbar, "Escape", self._find_close)
        self.findbar.hide()

    def _shortcuts(self):
        self.keys = {}   # by name, for the menu bar of the Mac

        def add(name, slot, *combinations):
            for key in combinations:
                a = QAction(self)
                a.setShortcut(QKeySequence(key))
                a.setShortcutContext(Qt.WidgetWithChildrenShortcut)
                a.triggered.connect(lambda: slot())
                self.addAction(a)
                self.keys.setdefault(name, a)
        for t in filter(None, TOOLS):
            add(t[0], lambda t=t[0]: self.set_tool(t), t[3])
        z = self.canvas
        for name, slot, *combinations in (
                ("undo", self.undo, "Ctrl+Z"), ("redo", self.redo, "Ctrl+Shift+Z", "Ctrl+Y"), ("save", self.save, "Ctrl+S"),
                ("save_as", self.save_as, "Ctrl+Shift+S"), ("find", self.find, "Ctrl+F"), ("copy", self.copy, "Ctrl+C"),
                ("zoom_in", lambda: z.set_zoom(z.zoom * 1.2), "Ctrl++", "Ctrl+=", "+"), ("zoom_out", lambda: z.set_zoom(z.zoom / 1.2), "Ctrl+-", "-"),
                ("fit", lambda: z.fit_page("width"), "Ctrl+0"), ("actual", lambda: z.set_zoom(1), "Ctrl+1"),
                ("right", lambda: self.rotate(90), "R"), ("left", lambda: self.rotate(-90), "Shift+R"), ("up", lambda: self.shift(-1), "Ctrl+Up"),
                ("down", lambda: self.shift(1), "Ctrl+Down"), ("insert", self.insert_file, "Ctrl+I")):
            add(name, slot, *combinations)
        # Delete removes pages only while the overview has the focus, a note or shape otherwise.
        for key in ("Delete", "Backspace") if MAC else ("Delete",):   # the big key on a Mac says delete, but is Backspace
            shortcut(self.grid, key, self.delete_pages, Qt.WidgetShortcut)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        # Captions need room; in a small window the icons and their tooltips do the job.
        style = Qt.ToolButtonIconOnly if self.width() < 1290 else Qt.ToolButtonTextUnderIcon
        for b in self.buttons.values():
            b.setToolButtonStyle(style)
        self._float()

    def _float(self):
        area = self.canvas.geometry()
        self.pill.adjustSize()
        self.pill.move(area.center().x() - self.pill.width() // 2, area.bottom() - self.pill.height() - 18)
        self.findbar.adjustSize()
        self.findbar.move(area.right() - self.findbar.width() - 24, area.top() + 14)
        self.pill.raise_()
        self.findbar.raise_()

    # ---- opening ----
    def show_file(self, file, start=""):
        self.file, self.warned = file, False
        self.canvas.forget()
        self.grid.doc = None
        self.grid.chosen, self.grid.current, self.grid.anchor = set(), 0, 0
        self.assistant.reset()
        self._find_close()
        self.canvas.fit = "width"
        self.show_doc()
        self.canvas.go_to(0, smooth=False)
        self.organize(start == "organize")
        self.show_assistant(start in ("summary", "chat"))
        self.set_tool({"edit": "edit", "highlight": "highlight", "field": "text-field", "redact": "redact", "sign": "sign"}.get(start, "select"))
        if start == "summary":
            self.assistant.summarize()
        elif start == "chat":
            self.assistant.input.setFocus()

    def show_doc(self, touched=None):
        doc = self.file.doc
        self.canvas.set_doc(doc, touched)
        self.found.setText("")
        self.grid.set_doc(doc, touched)
        self.number.setMaximum(len(doc))
        self.total.setText(f"of {len(doc)}")
        self._page_changed(min(self.canvas.current, len(doc) - 1))
        self._state()
        self._float()

    def _state(self):
        self.undo_button.setEnabled(self.file.can_undo)
        self.redo_button.setEnabled(self.file.can_redo)
        self.save_button.setEnabled(self.file.dirty or not self.file.path)
        name = self.file.path.name if self.file.path else "Untitled.pdf"
        self.name.setText(name)
        self.name.setToolTip(str(self.file.path or ""))
        self.title_changed.emit()

    def _page_changed(self, n):
        self.number.blockSignals(True)
        self.number.setValue(n + 1)
        self.number.blockSignals(False)
        self.grid.set_current(n)

    def _read_on(self):
        """The page buttons work on a page that was only clicked while it is in sight, then on the one being read."""
        if self.grid.passing and not self.organizing and not self.grid.chosen & set(self.canvas.visible(self.canvas.goal)):
            self.grid.choose([])

    # ---- changing ----
    def change(self, work, touched=None, message=""):
        """Run work(document) as one undo step; if it fails, nothing changes."""
        if not self.canvas.finish():   # words still being typed belong to the page as it is now
            return False
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.file.begin(self.canvas.current)
            try:
                work(self.file.doc)
            except Exception as ex:
                self.file.cancel()
                self.show_doc()
                self.said.emit(f"That could not be done: {ex}", "close")
                return False
        finally:
            QApplication.restoreOverrideCursor()
        self.show_doc(touched)
        self._warn_signed()
        if message:
            self.said.emit(message, "check")
        return True

    def _warn_signed(self):
        if self.file.signed and not self.warned:
            self.warned = True
            # later, or the message about the change itself would take its place at once
            QTimer.singleShot(0, self, lambda: self.said.emit("This PDF has a digital signature. Saving changes makes it invalid.", "lock"))

    def replace_text(self, n, line, text):
        QApplication.setOverrideCursor(Qt.WaitCursor)
        data = self.file.begin(self.canvas.current)
        try:
            result = textedit.replace_line(data, n, line, text, self.file.password)
        except Exception as ex:
            self.file.cancel()
            self.show_doc([n])
            why = str(ex) if isinstance(ex, textedit.EditError) else f"This text could not be edited: {ex}."
            self.said.emit(f"{why.removesuffix('.')}. Esc brings the old text back.", "close")
            self.canvas.open_line(n, line, text)
            return
        finally:
            QApplication.restoreOverrideCursor()
        self.file.doc = result.doc
        self.show_doc([n])
        self._warn_signed()
        notes = [f"text shrunk to {round(result.scale * 100)}% to fit"] if result.scale < 1 else []
        notes += ["similar font used: " + ", ".join(result.substitutes)] if result.substitutes else []
        if notes:
            text = "; ".join(notes)
            self.said.emit(text[0].upper() + text[1:], "text")

    def undo(self):
        self._back(self.file.undo)

    def redo(self):
        self._back(self.file.redo)

    def _back(self, step):
        if not self.canvas.finish():
            return
        try:
            page = step(self.canvas.current)
        except OSError as ex:   # a very large file needs room on the disk for this
            return self.said.emit(f"That could not be done: {ex.strerror}", "close")
        if page is not None:
            self.grid.choose([])   # the same numbers may be other pages now
            self.show_doc()
            if page != self.canvas.current:
                self.canvas.go_to(page)

    # ---- saving ----
    def save(self):
        if not self.canvas.finish():
            return False
        path = self.file.path
        if not path:
            return self.save_as()
        replaced = self.file.replaced
        if not self.file.dirty and not replaced and os.path.exists(path):
            self.said.emit("Nothing to save", "check")
            return True
        if replaced and not sure(self, f"{path.name} was changed by another program since you opened it. Replace that version with yours?"):
            return False
        return self.save_to(path)

    def save_as(self):
        if not self.canvas.finish():
            return False
        start = self.file.path or Path(QSettings().value("folder", str(Path.home()))) / "Untitled.pdf"
        path = self.ask_name("Save PDF", start)
        return bool(path) and self.save_to(path)

    def ask_name(self, title, start):
        """Where to save, always with .pdf at the end. None when it was cancelled."""
        path, _ = QFileDialog.getSaveFileName(self, title, str(start), "PDF (*.pdf)")
        if not path or path.lower().endswith(".pdf"):
            return Path(path) if path else None
        path = Path(path + ".pdf")   # the dialog only looked for a file with the name as it was typed
        return path if not os.path.lexists(path) or sure(self, f"{path.name} already exists. Replace it?") else None

    def save_to(self, path):
        try:
            self.file.save(path)
        except Exception as ex:
            self.said.emit(f"Could not save: {getattr(ex, 'strerror', None) or ex}", "close")
            return False
        self._state()
        self.said.emit(f"Saved {path.name}", "check")
        self.saved.emit(str(path))
        return True

    # ---- tools ----
    def set_tool(self, tool):
        if not self.file:
            return
        if self.organizing and tool != "select":
            self.organize(False)
        if tool == "image":
            path, _ = QFileDialog.getOpenFileName(self, "Choose a picture", "", "Pictures (*.png *.jpg *.jpeg *.webp *.bmp *.gif *.tif *.tiff *.heic *.svg)")
            if not path or not self._load_picture(path):
                tool = "select"
        elif tool == "sign":
            from .sign import SignDialog
            dialog = SignDialog(self)
            if dialog.exec() and dialog.data:
                self.canvas.stamp = dialog.data
            else:
                tool = "select"
        self.canvas.set_tool(tool)
        self._show_tool(tool)
        if tool == "sign":
            self.said.emit("Click where the signature goes", "sign")
        elif tool == "image":
            self.said.emit("Click where the picture goes", "image")

    def _load_picture(self, path):
        import io

        from core.to_pdf import load_image
        try:
            if path.lower().endswith(".svg"):
                self.canvas.stamp = pymupdf.open(path)[0].get_pixmap(dpi=300, alpha=True).tobytes("png")
            else:
                im, out = load_image(path), io.BytesIO()
                photo = im.format == "JPEG" or im.mode == "RGB" and path.lower().endswith((".jpg", ".jpeg", ".heic"))
                im.convert("RGB" if photo else "RGBA").save(out, "JPEG" if photo else "PNG", **({"quality": 93} if photo else {}))
                self.canvas.stamp = out.getvalue()
            return True
        except Exception:
            self.said.emit("That picture could not be read", "close")
            return False

    def _show_tool(self, tool):
        for t, b in self.buttons.items():
            b.setChecked(t == FAMILY.get(tool, tool))
        clear(self.options_row)
        c, add = self.canvas, self.options_row.addWidget

        def variants(choices):
            w = Segmented(choices, tool)
            w.changed.connect(lambda t: (c.set_tool(t), self._show_tool(t)))
            add(w)

        def colors(store, key, values):
            w = Swatches(values, store[key])
            w.changed.connect(lambda v: (store.__setitem__(key, v), c.restyle()))
            add(w)

        def widths():
            w = Choice([(1, "Thin"), (2, "Normal"), (4, "Thick"), (8, "Very thick")], c.ink["width"])
            w.currentIndexChanged.connect(lambda: c.ink.update(width=w.value()))
            add(w)
        shown = True
        if tool in MARKS:
            variants((("highlight", "Highlight"), ("underline", "Underline"), ("strike", "Strike out")))
            if tool == "highlight":
                w = Swatches(PENS, c.mark_rgb)
                w.changed.connect(lambda v: setattr(c, "mark_rgb", v))
                add(w)
            else:
                colors(c.ink, "rgb", INKS)
            add(label("Drag across the words", "dim"))
        elif tool in ("rect", "ellipse", "line", "arrow"):
            variants((("rect", "Box"), ("ellipse", "Circle"), ("line", "Line"), ("arrow", "Arrow")))
            colors(c.ink, "rgb", INKS)
            widths()
            if tool in ("rect", "ellipse"):
                fill = Segmented(((False, "Outline"), (True, "Filled")), c.ink["filled"])
                fill.changed.connect(lambda v: c.ink.update(filled=v))
                add(fill)
            add(label("Hold Shift for squares and straight lines", "dim"))
        elif tool == "draw":
            colors(c.ink, "rgb", INKS)
            widths()
        elif tool == "text":
            look = c.look
            family = Choice([(f, f) for f in ("Sans", "Serif", "Mono")], look["family"])
            family.currentIndexChanged.connect(lambda: (look.update(family=family.value()), c.restyle()))
            size = QSpinBox(minimum=4, maximum=200, value=look["size"])
            size.setToolTip("Size")
            size.setFixedWidth(58)
            size.valueChanged.connect(lambda v: look.update(size=v))
            size.editingFinished.connect(c.restyle)
            add(family)
            add(size)
            for key, mark, tip in (("bold", "bold", "Bold"), ("italic", "italic", "Italic")):
                b = IconButton(mark, tip, checkable=True)
                b.setChecked(look[key])
                b.setFocusPolicy(Qt.NoFocus)
                b.toggled.connect(lambda on, k=key: (look.__setitem__(k, on), c.restyle()))
                add(b)
            colors(look, "rgb", ["#1d1d1f", "#d63b3b", "#0071e3", "#1f9d55", "#8e8e93"])
            add(label("Click on the page and type. Click elsewhere to finish.", "dim"))
        elif tool in ("text-field", "check-field"):
            variants((("text-field", "Text field"), ("check-field", "Tick box")))
            add(label("Click or drag where the field goes. Fill it in with Select.", "dim"))
        elif tool == "crop":
            add(label("Drag around the part to keep", "dim"))
            self.crop_one = button("Crop this page", lambda: self.crop(False), "primary")
            self.crop_all = button("Crop all pages", lambda: self.crop(True))
            for b in (self.crop_one, self.crop_all):
                b.setEnabled(False)
                add(b)
        elif HINTS.get(tool):
            add(label(HINTS[tool], "dim"))
        else:
            shown = False
        self.options_row.addStretch()
        self.unfold.stop()
        self.unfold.setStartValue(self.options.maximumHeight())
        self.unfold.setEndValue(54 if shown else 0)
        self.unfold.start()

    def _selection(self, on):
        if self.canvas.tool == "crop" and hasattr(self, "crop_one"):
            try:
                self.crop_one.setEnabled(on)
                self.crop_all.setEnabled(on)
            except RuntimeError:   # those buttons belong to an options row that is gone
                pass

    def crop(self, everywhere):
        n, rect = self.canvas.crop_box
        pages = list(range(len(self.file.doc))) if everywhere else [n]
        if self.change(lambda doc: edit.crop(doc, pages, rect), pages):
            self.set_tool("select")

    # ---- pages ----
    def organize(self, on):
        if on and not self.canvas.finish():
            return
        self.organizing = on
        if on:
            self.set_tool("select")
        for w in (*self.big, self.done_button):
            w.setVisible(on)
        self.canvas.setVisible(not on)
        self.pill.setVisible(not on)
        self.side.setMaximumWidth(16777215 if on else 188)
        self.side.setMinimumWidth(188)
        self.grid.set_wide(168 if on else 132)
        self.side.show()
        if on:
            self.grid.setFocus()

    def toggle_side(self):
        if self.organizing:
            self.organize(False)
        else:
            self.side.setVisible(self.side.isHidden())
        self._later()

    def _later(self):
        QApplication.postEvent(self, QEvent(QEvent.LayoutRequest))

    def event(self, e):
        done = super().event(e)
        if e.type() == QEvent.LayoutRequest and hasattr(self, "pill"):
            self._float()
        return done

    def move_pages(self, pages, before):
        spot = []
        if self.change(lambda doc: spot.append(edit.move_pages(doc, pages, before))):
            self.grid.choose(range(spot[0], spot[0] + len(pages)), len(pages) == 1)
            self.canvas.go_to(spot[0])

    def shift(self, step):
        if isinstance(QApplication.focusWidget(), (QLineEdit, QTextEdit, QPlainTextEdit, QSpinBox)):
            return   # there the same keys move the cursor
        pages = self.grid.pages()
        before = pages[0] - 1 if step < 0 else pages[-1] + 2
        if 0 <= before <= len(self.file.doc):
            self.move_pages(pages, before)

    def rotate(self, angle):
        pages = self.grid.pages() if self.organizing or self.grid.hasFocus() else [self.canvas.current]

        def turn(doc):
            for n in pages:
                doc[n].set_rotation((doc[n].rotation + angle) % 360)
        self.change(turn, pages)

    def delete_pages(self):
        pages = self.grid.pages()
        if len(pages) >= len(self.file.doc):
            self.said.emit("A PDF needs at least one page", "close")
            return
        if self.change(lambda doc: edit.delete_pages(doc, pages)):
            self.grid.choose([])
            self.said.emit(keys(f"{len(pages)} pages deleted. Ctrl+Z brings them back." if len(pages) > 1
                                else f"Page {pages[0] + 1} deleted. Ctrl+Z brings it back."), "trash")

    def duplicate(self):
        pages = self.grid.pages()

        def copy(doc):
            for k, n in enumerate(pages):
                edit.copy_page(doc, n, pages[-1] + 1 + k if pages[-1] + 1 + k < len(doc) else -1)
        self.change(copy)

    def extract(self):
        if not self.canvas.finish():
            return
        pages = self.grid.pages()
        stem = (self.file.path or Path("Untitled.pdf")).stem
        start = (self.file.path.parent if self.file.path else Path.home()) / f"{stem} - pages.pdf"
        path = self.ask_name("Save these pages as", start)
        if path:
            try:
                copy = PdfFile(self.file.load(self.file.snapshot()), None, self.file.password)
                edit.take_pages(copy.doc, pages)
                copy.save(path)
                self.said.emit(f"Saved {path.name}", "check")
            except OSError as ex:
                self.said.emit(f"Could not save: {ex.strerror}", "close")

    def add_menu(self):
        menu = QMenu(self)
        menu.addAction(icon("page-plus"), "Empty page", self.insert_blank)
        menu.addAction(icon("file"), "From a PDF or picture\u2026", self.insert_file)
        menu.exec(QCursor.pos())

    def insert_blank(self):
        after = self.grid.pages()[-1]
        r = self.file.doc[after].rect
        if self.change(lambda doc: doc.new_page(after + 1, r.width, r.height)):
            self.grid.choose([after + 1], True)
            self.canvas.go_to(after + 1)

    def insert_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Add pages from", "", "PDF and pictures (*.pdf *.png *.jpg *.jpeg *.webp *.tif *.tiff *.heic)")
        if path:
            self.insert_from(path)

    def insert_from(self, path):
        after = self.grid.pages()[-1]

        def insert(doc):
            if path.lower().endswith(".pdf"):
                other = open_pdf(path)
            else:
                from core.to_pdf import add_image
                other = pymupdf.open()
                try:
                    add_image(other, path, {"size": "A4"})
                except OSError:   # its own words are about something in memory
                    raise ValueError(f"{Path(path).name} could not be read; it may be damaged.") from None
            hidden = layers.mark(other)
            doc.insert_pdf(other, start_at=after + 1)
            if hidden:
                layers.keep(doc)
                self.file.doc = self.file.load(self.file.snapshot())   # an open PDF reads its list of layers only once
        if self.change(insert):
            self.grid.choose([after + 1], True)
            self.canvas.go_to(after + 1)

    def page_menu(self, pos):
        many = len(self.grid.pages()) > 1
        menu = QMenu(self)
        for mark, text, slot in self._menu_items(many):
            if mark is None:
                menu.addSeparator()
            else:
                menu.addAction(icon(mark), text, slot)
        menu.exec(pos)

    def _menu_items(self, many):
        return (("rotate", "Turn right", lambda: self.rotate_chosen(90)), ("undo", "Turn left", lambda: self.rotate_chosen(-90)),
                ("copy", "Duplicate", self.duplicate), ("page-out", "Save as new PDF\u2026", self.extract), (None, "", None),
                ("page-plus", "Add empty page after", self.insert_blank), ("file", "Add pages from file\u2026", self.insert_file), (None, "", None),
                ("trash", f"Delete {len(self.grid.pages())} pages" if many else "Delete page", self.delete_pages))

    def rotate_chosen(self, angle):
        self.grid.setFocus()
        self.rotate(angle)

    # ---- zoom, search, assistant ----
    def zoom_menu(self):
        menu, c = QMenu(self), self.canvas
        menu.addAction("Fit width", lambda: c.fit_page("width"))
        menu.addAction("Fit page", lambda: c.fit_page("page"))
        menu.addSeparator()
        for z in (50, 75, 100, 125, 150, 200, 300, 400):
            menu.addAction(f"{z}%", lambda z=z: c.set_zoom(z / 100))
        menu.exec(self.percent.mapToGlobal(QPoint(0, -menu.sizeHint().height() - 6)))

    def copy(self):
        """Words chosen on the page, or in a text field when the cursor is in one."""
        w = QApplication.focusWidget()
        w.copy() if isinstance(w, (QLineEdit, QTextEdit, QPlainTextEdit)) else self.canvas.copy()

    def find(self):
        if self.organizing:
            self.organize(False)
        self.findbar.show()
        self._float()
        self.find_text.setFocus()
        self.find_text.selectAll()

    def _find_next(self, step=1):
        text = self.find_text.text()
        key = (text, self.canvas.version)
        if self.searched != key:
            self.searched = key
            self.canvas.search(text)
        else:
            self.canvas.next_hit(step)
        total = len(self.canvas.hits)
        self.found.setText(f"{self.canvas.hit + 1} of {total}" if total else "Not found")

    def _find_close(self):
        self.findbar.hide()
        self.searched = None
        self.found.setText("")
        self.canvas.search("")
        self.canvas.setFocus()

    def _texts(self):
        """The words of every page. Reading a long file takes seconds, so they are kept until it changes."""
        if self.texts[0] != self.canvas.version:
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                self.texts = self.canvas.version, [plain_text(p) for p in self.file.doc]
            finally:
                QApplication.restoreOverrideCursor()
        return self.texts[1]

    def show_assistant(self, on):
        self.assistant.setVisible(on)
        if on:
            self.assistant.input.setFocus()
        self._later()
