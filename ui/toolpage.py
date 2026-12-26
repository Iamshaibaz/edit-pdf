"""One tool: its files on the left, its options on the right, one button to run it."""
import json
import os
import signal
import sys
import tempfile
from contextlib import suppress
from pathlib import Path

from PySide6.QtCore import QProcess, QProcessEnvironment, QSettings, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QImageReader, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QFileDialog, QFrame, QHBoxLayout, QInputDialog, QLineEdit, QListWidget, QListWidgetItem,
    QPlainTextEdit, QProgressBar, QScrollArea, QSizePolicy, QSlider, QSpinBox, QStackedWidget, QVBoxLayout, QWidget,
)

from core.pages import nice_size, ocr_languages
from core.registry import COLORS
from core.system import MAC, ROOT
from core.to_pdf import ext

from .home import DropZone
from .theme import C, pixmap
from .widgets import Choice, IconButton, Segmented, Swatches, Switch, button, clear, label, sure

LANGS = {"eng": "English", "hin": "Hindi", "tel": "Telugu", "tam": "Tamil", "kan": "Kannada", "mal": "Malayalam", "mar": "Marathi", "ben": "Bengali",
         "urd": "Urdu", "guj": "Gujarati", "pan": "Punjabi", "ara": "Arabic", "fra": "French", "deu": "German", "spa": "Spanish", "ita": "Italian",
         "por": "Portuguese", "rus": "Russian", "jpn": "Japanese", "kor": "Korean", "chi_sim": "Chinese"}


def files_in(folder, kinds):
    """The files of these kinds in a folder, without the hidden ones a Mac leaves on other disks."""
    with suppress(OSError):
        return sorted(p for p in Path(folder).iterdir() if ext(p) in kinds and not p.name.startswith("."))
    return []


def show_file(path):
    """Open the folder a file is in; the Finder can point at the file too."""
    if MAC:
        QProcess.startDetached("open", ["-R", str(path)])
    else:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))


class FileRow(QWidget):
    def __init__(self, path, page):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 6, 8, 6)
        row.setSpacing(12)
        mark = label()
        reader = QImageReader(str(path))
        if ext(path) not in ("pdf", "ai") and reader.canRead():
            reader.setAutoTransform(True)
            size = reader.size()
            if size.isValid():
                reader.setScaledSize(size.scaled(QSize(68, 68), Qt.KeepAspectRatio))
            pm = QPixmap.fromImageReader(reader)
            pm.setDevicePixelRatio(2)
            mark.setPixmap(pm)
        else:
            mark.setPixmap(pixmap("file", C["dim"], 28, weight=1.3))
        mark.setFixedWidth(36)
        mark.setAlignment(Qt.AlignCenter)
        text = QVBoxLayout()
        text.setSpacing(0)
        name = label(path.name)
        name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        name.setToolTip(str(path))
        text.addWidget(name)
        text.addWidget(label(nice_size(path.stat().st_size), "small"))
        row.addWidget(mark)
        row.addLayout(text, 1)
        if page.tool.many:
            row.addWidget(IconButton("up", "Move up", lambda: page.shift(path, -1), size=16))
            row.addWidget(IconButton("down", "Move down", lambda: page.shift(path, 1), size=16))
        row.addWidget(IconButton("close", "Take off the list", lambda: page.remove(path), size=16))


class ToolPage(QWidget):
    back = Signal()
    edit = Signal(str)
    said = Signal(str, str)
    running = Signal(bool)

    def __init__(self):
        super().__init__()
        self.setObjectName("page")
        self.setAttribute(Qt.WA_StyledBackground)
        self.tool, self.files, self.controls, self.passwords, self.process, self.folder = None, [], {}, {}, None, None
        whole = QVBoxLayout(self)
        whole.setContentsMargins(0, 0, 0, 0)
        whole.setSpacing(0)
        bar = QFrame()
        bar.setObjectName("bar")
        row = QHBoxLayout(bar)
        row.setContentsMargins(14, 9, 18, 9)
        row.setSpacing(12)
        self.back_button = IconButton("back", "Back to all tools (Esc)", self.leave)
        self.mark = label()
        self.mark.setFixedSize(34, 34)
        self.mark.setAlignment(Qt.AlignCenter)
        names = QVBoxLayout()
        names.setSpacing(0)
        self.name, self.about = label("", "h3"), label("", "small")
        names.addWidget(self.name)
        names.addWidget(self.about)
        for w in (self.back_button, self.mark):
            row.addWidget(w)
        row.addLayout(names, 1)
        whole.addWidget(bar)

        middle = QHBoxLayout()
        middle.setContentsMargins(32, 26, 32, 28)
        middle.setSpacing(24)
        self.left = QStackedWidget()
        middle.addWidget(self.left, 3)
        filesbox = QWidget()
        col = QVBoxLayout(filesbox)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(14)
        self.drop = DropZone("Add files", "", "Choose files")
        self.drop.clicked.connect(self.choose)
        col.addWidget(self.drop)
        self.list = QListWidget()
        self.list.setObjectName("card")
        self.list.setStyleSheet("QListWidget{padding:8px} QListWidget::item{border-radius:10px} QListWidget::item:selected{background:palette(alternate-base)}")
        self.list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.list.model().rowsMoved.connect(self._reordered)
        col.addWidget(self.list, 1)
        self.space = QWidget()
        col.addWidget(self.space, 1)
        self.left.addWidget(filesbox)

        self.busy = QWidget()
        col = QVBoxLayout(self.busy)
        col.addStretch()
        self.busy_text = label("", "h2")
        self.busy_text.setAlignment(Qt.AlignCenter)
        self.busy_step = label("", "dim")
        self.busy_step.setAlignment(Qt.AlignCenter)
        self.meter = QProgressBar(textVisible=False)
        self.meter.setFixedSize(340, 6)
        for w in (self.busy_text, self.busy_step):
            col.addWidget(w)
        col.addSpacing(14)
        col.addWidget(self.meter, 0, Qt.AlignHCenter)
        col.addSpacing(18)
        col.addWidget(button("Cancel", self.cancel), 0, Qt.AlignHCenter)
        col.addStretch()
        self.left.addWidget(self.busy)

        self.done = QFrame()
        self.done.setObjectName("card")
        self.done_col = QVBoxLayout(self.done)
        self.done_col.setContentsMargins(26, 24, 26, 24)
        self.done_col.setSpacing(10)
        self.left.addWidget(self.done)

        self.side = QFrame()
        self.side.setObjectName("card")
        self.side.setFixedWidth(360)
        side = QVBoxLayout(self.side)
        side.setContentsMargins(20, 18, 20, 20)
        side.setSpacing(12)
        self.scroll = QScrollArea(widgetResizable=True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        side.addWidget(self.scroll, 1)
        self.where = button("", self.choose_folder, icon_name="folder")
        self.where.setToolTip("Where new files are saved")
        side.addWidget(label("Save to", "small"))
        side.addWidget(self.where)
        self.go = button("", self.run, "big")
        side.addWidget(self.go)
        middle.addWidget(self.side)
        whole.addLayout(middle, 1)

    # ---- setting up ----
    def start(self, tool, files=()):
        self.tool, self.files, self.passwords, self.folder = tool, [], {}, None
        color = COLORS[tool.group]
        self.mark.setPixmap(pixmap(tool.icon, "white", 20))
        self.mark.setStyleSheet(f"background:{color};border-radius:10px")
        self.name.setText(tool.name)
        self.about.setText(tool.about)
        self.go.setText(tool.button or "Start")
        self.list.setDragDropMode(QAbstractItemView.InternalMove if tool.many else QAbstractItemView.NoDragDrop)
        takes = tool.takes
        self.drop.setVisible(bool(takes) and tool.id != "scan")
        kinds = "PDF files" if takes == {"pdf"} else ", ".join(sorted(takes)).upper()
        self.drop.setToolTip(kinds)
        if len(takes) > 20:   # the whole list would fill the box
            kinds = ("PDFs, pictures" if "pdf" in takes else "Pictures") + ", Word, Excel and PowerPoint files, web pages, e-books and more"
        self.drop.findChildren(type(self.name))[2].setText(f"Drop them here, or choose them. {kinds}")
        self._options()
        self.add(files)
        self._show_files()
        self.left.setCurrentIndex(0)
        self.side.setEnabled(True)

    def _options(self):
        self.controls = {}
        inner = QWidget()
        inner.setObjectName("clear")
        col = QVBoxLayout(inner)
        col.setContentsMargins(0, 0, 8, 0)
        col.setSpacing(14)
        for o in self.tool.options:
            box = QWidget()
            row = QHBoxLayout(box) if o.kind in ("switch", "color") else QVBoxLayout(box)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(6)
            name = label(o.label, "" if o.kind in ("switch", "color") else "small", wrap=o.kind in ("switch", "color"))
            row.addWidget(name, 1 if o.kind in ("switch", "color") else 0)
            control, read = self._control(o, name)
            control.setAccessibleName(o.label)
            row.addWidget(control)
            self.controls[o.key] = (o, box, read)
            col.addWidget(box)
        if not self.tool.options:
            col.addWidget(label("Nothing to set. Add your files and go.", "dim", wrap=True))
        col.addStretch()
        self.scroll.setWidget(inner)
        self._hide_unused()

    def _control(self, o, name):
        kind = o.kind
        if kind == "choice":
            if len(o.choices) <= 3 and sum(len(t) for _, t in o.choices) < 30:
                w = Segmented(o.choices, o.default)
                w.changed.connect(self._hide_unused)
            else:
                w = Choice(o.choices, o.default)
                w.currentIndexChanged.connect(self._hide_unused)
            return w, w.value
        if kind == "switch":
            w = Switch(o.default)
            w.toggled.connect(self._hide_unused)
            return w, w.isChecked
        if kind == "number":
            w = QSpinBox(minimum=o.choices[0], maximum=o.choices[1], value=o.default)
            return w, w.value
        if kind == "slider":
            w = QSlider(Qt.Horizontal, minimum=o.choices[0], maximum=o.choices[1], value=o.default)
            show = lambda v: name.setText(f"{o.label}: {v}")
            w.valueChanged.connect(show)
            show(o.default)
            return w, w.value
        if kind == "color":
            w = Swatches(["#1d1d1f", "#d63b3b", "#0071e3", "#1f9d55", "#8e8e93"], o.default)
            return w, w.value
        if kind == "lines":
            w = QPlainTextEdit(placeholderText=o.hint)
            w.setFixedHeight(110)
            w.setTabChangesFocus(True)
            return w, w.toPlainText
        if kind == "image":
            w = button("Choose picture", icon_name="image")
            w.path = ""

            def choose():
                path, _ = QFileDialog.getOpenFileName(self, "Choose a picture", "", "Pictures (*.png *.jpg *.jpeg *.webp *.bmp *.gif *.tif *.tiff *.heic)")
                if path:
                    w.path = path
                    w.setText(Path(path).name[:34].replace("&", "&&"))   # one alone would underline the next letter
            w.clicked.connect(choose)
            return w, lambda: w.path
        if kind == "scanner":
            from core.to_pdf import scanners
            found = scanners()
            w = Choice(found or [("", "No scanner found")])
            return w, w.value
        if kind == "ocr":
            have = ocr_languages()
            w = Choice([(c, LANGS.get(c, c)) for c in have] or [("", "No language files installed")], "eng" if "eng" in have else None)
            return w, w.value
        w = QLineEdit(str(o.default), placeholderText=o.hint)
        if kind == "password":
            w.setEchoMode(QLineEdit.Password)
        w.returnPressed.connect(self.run)
        return w, w.text

    def values(self):
        return {k: read() for k, (_, _, read) in self.controls.items()}

    def _hide_unused(self, *_):
        now = self.values()
        for o, box, _ in self.controls.values():
            box.setVisible(not o.when or now.get(o.when[0]) == o.when[1])

    # ---- files ----
    def choose(self):
        kinds = " ".join(f"*.{k} *.{k.upper()}" for k in sorted(self.tool.takes))
        start = str(self.files[-1].parent) if self.files else QSettings().value("folder", "")
        paths, _ = QFileDialog.getOpenFileNames(self, self.tool.name, start, f"Files ({kinds})")
        self.add(paths)

    def add(self, paths):
        wrong = 0
        for path in map(Path, paths):
            if os.path.isdir(path):
                self.add(files_in(path, self.tool.takes))
            elif ext(path) not in self.tool.takes or not os.path.isfile(path):
                wrong += 1
            elif path not in self.files:
                self.files = self.files + [path] if self.tool.many else [path]
        if self.files:
            QSettings().setValue("folder", str(self.files[-1].parent))
        if wrong:
            self.said.emit(f"{wrong} of those files can't be used here", "close")
        if self.left.currentIndex() == 2:
            self.left.setCurrentIndex(0)
        self._show_files()

    def remove(self, path):
        self.files.remove(path)
        self._show_files()

    def shift(self, path, step):
        n = self.files.index(path)
        if 0 <= n + step < len(self.files):
            self.files.insert(n + step, self.files.pop(n))
            self._show_files()

    def _reordered(self, *_):
        self.files = [Path(self.list.item(n).data(Qt.UserRole)) for n in range(self.list.count())]

    def _show_files(self):
        self.list.clear()
        gone = [path for path in self.files if not os.path.isfile(path)]
        if gone:
            self.files = [path for path in self.files if path not in gone]
            self.said.emit(f"{gone[0].name} is not there any more", "close")
        for path in self.files:
            item = QListWidgetItem()
            item.setData(Qt.UserRole, str(path))
            item.setSizeHint(QSize(100, 54))
            self.list.addItem(item)
            self.list.setItemWidget(item, FileRow(path, self))
        self.list.setVisible(bool(self.files))
        self.space.setVisible(not self.files)
        self.go.setEnabled(bool(self.files) or not self.tool.files)
        self._show_where()

    def choose_folder(self):
        path = QFileDialog.getExistingDirectory(self, "Save new files in", str(self.folder or (self.files[0].parent if self.files else Path.home())))
        if path:
            self.folder = Path(path)
            self._show_where()

    def _show_where(self):
        first = {"scan": "Documents", "web-pdf": "Downloads"}.get(self.tool.id, "Same folder as the file")
        self.where.setText(self.folder.name.replace("&", "&&") or "/" if self.folder else first)

    # ---- running ----
    def run(self):
        if self.process or not self.go.isEnabled():
            return
        options = self.values()
        if self.tool.id == "translate":
            options["server"] = QSettings().value("ai_server", "http://localhost:1234")
        request = {"tool": self.tool.id, "files": [str(f) for f in self.files], "options": options,
                   "folder": str(self.folder) if self.folder else None, "passwords": self.passwords}
        self.outcome, self.buffer, self.made = {}, b"", []
        p = self.process = QProcess(self)
        p.setWorkingDirectory(str(ROOT))
        # A group of its own, so Cancel also stops LibreOffice or whatever else it started.
        p.setUnixProcessParameters(QProcess.UnixProcessFlag.CreateNewSession)
        # Its scratch files too: they go away even when it is stopped half-way.
        self.temp = tempfile.TemporaryDirectory(prefix="edit-pdf-", ignore_cleanup_errors=True)
        env = QProcessEnvironment.systemEnvironment()
        env.insert("TMPDIR", self.temp.name)
        p.setProcessEnvironment(env)
        p.readyReadStandardOutput.connect(lambda: self._read(p))
        p.readyReadStandardError.connect(lambda: sys.stderr.write(bytes(p.readAllStandardError()).decode(errors="replace")))
        p.finished.connect(self._finished)
        p.errorOccurred.connect(lambda e: e == QProcess.FailedToStart and self._finished())
        p.start(sys.executable, ["-m", "core.worker"])
        self.pid = p.processId()
        p.write(json.dumps(request).encode() + b"\n")   # on stdin, so passwords never show in the process list
        p.closeWriteChannel()
        self.busy_text.setText(f"{self.tool.name}\u2026")
        self.busy_step.setText("Starting")
        self.meter.setRange(0, 0)
        self.left.setCurrentIndex(1)
        self.side.setEnabled(False)
        self.running.emit(True)

    def _read(self, p):
        self.buffer += bytes(p.readAllStandardOutput())
        *lines, self.buffer = self.buffer.split(b"\n")
        for line in lines:
            message = json.loads(line)
            if "done" in message:
                if message["done"] > 0:
                    self.meter.setRange(0, 1000)
                    self.meter.setValue(round(message["done"] * 1000))
                self.busy_step.setText(message["text"][:90])
            elif "made" in message:
                self.made.append(Path(message["made"]))
            else:
                self.outcome = message

    def _remove(self, made=()):
        """After a run was cut short: remove the file it was busy with, and those it had `made`."""
        parts = [part for folder in {path.parent for path in self.made} for part in folder.glob(f".edit-pdf-{self.pid}-*")]
        for path in [*parts, *reversed(made)]:   # the files in a new folder come before the folder
            with suppress(OSError):
                path.rmdir() if path.is_dir() else path.unlink()

    def _finished(self, *_):
        if not self.process:
            return
        self._read(self.process)
        self.process.deleteLater()
        self.process = None
        self.temp.cleanup()
        self.side.setEnabled(True)
        self.running.emit(False)
        out = self.outcome
        if "password" in out:
            self._remove(self.made)   # the run starts over, or not at all
            self.left.setCurrentIndex(0)
            text, ok = QInputDialog.getText(self, "Password", ("That password is not right. " if out.get("wrong") else "")
                                            + f"Password for {Path(out['password']).name}:", QLineEdit.Password)
            if ok and text:
                self.passwords[out["password"]] = text
                self.run()
            elif self.made:
                self.said.emit("Stopped. Nothing was saved.", "close")
            return
        if not out:
            self._remove()
            out = {"error": "The tool stopped unexpectedly. The file may be damaged; try Repair PDF first."}
        self._show_done({"results": [p for p in self.made if p.is_file()], **out})

    def cancel(self):
        if self.process:
            p, self.process = self.process, None
            try:
                os.killpg(p.processId(), signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                p.kill()
            p.finished.disconnect()
            p.readyReadStandardOutput.disconnect()
            p.waitForFinished(2000)
            self._read(p)
            self._remove(self.made)
            p.deleteLater()
            self.temp.cleanup()
            self.running.emit(False)
            self.said.emit("Stopped. Nothing was saved.", "close")
        self.side.setEnabled(True)
        self.left.setCurrentIndex(0)

    def may_stop(self):
        """Ask before a running tool is stopped. False when it goes on, or is done by now and shows its files."""
        if self.process and not (sure(self, f"{self.tool.name} is still running. Stop it? What it has made so far will be removed.")
                                 and self.process):
            return False
        self.cancel()
        return True

    def leave(self):
        if self.may_stop():
            self.back.emit()

    # ---- results ----
    def _show_done(self, out):
        clear(self.done_col)
        results, error = [Path(p) for p in out.get("results", [])], out.get("error")
        head = QHBoxLayout()
        head.setSpacing(12)
        mark = label()
        kind, color = ("close", C["danger"]) if error else ("check", C["good"]) if results else ("note", C["dim"])
        mark.setPixmap(pixmap(kind, color, 30, weight=2.2))
        head.addWidget(mark)
        many = f"{len(results)} files are ready" if len(results) > 1 else "Your file is ready"
        head.addWidget(label("That didn't work" if error else many if results else "Nothing to do", "h2"), 1)
        self.done_col.addLayout(head)
        for text in ([error] if error else []) + out.get("notes", []):
            line = label(text, "dim", wrap=True)
            line.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.done_col.addWidget(line)
        for path in results[:6]:
            row = QHBoxLayout()
            row.setSpacing(8)
            mark = label()
            mark.setPixmap(pixmap("file", C["dim"], 22))
            row.addWidget(mark)
            name = label(path.name)
            name.setToolTip(str(path))
            name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            row.addWidget(name, 1)
            row.addWidget(label(nice_size(path.stat().st_size) if path.exists() else "", "small"))
            if ext(path) == "pdf":
                row.addWidget(button("Edit", lambda p=path: self.edit.emit(str(p))))
            row.addWidget(button("Open", lambda p=path: QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))))
            self.done_col.addLayout(row)
        if len(results) > 6:
            self.done_col.addWidget(label(f"and {len(results) - 6} more", "small"))
        row = QHBoxLayout()
        if results:
            row.addWidget(button("Show in Finder" if MAC else "Show in folder", lambda: show_file(results[0]), "primary", "folder"))
        row.addWidget(button("Change options" if error else "Do another", self._again))
        row.addStretch()
        self.done_col.addSpacing(6)
        self.done_col.addLayout(row)
        self.done_col.addStretch()
        self.left.setCurrentIndex(2)
        self.failed = bool(error)

    def _again(self):
        if not self.failed:
            self.files = []
            self._show_files()
        self.left.setCurrentIndex(0)
