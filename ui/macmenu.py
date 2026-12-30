"""The menu bar every Mac app has. On Linux the same commands are in the window only."""
from PySide6.QtCore import QUrl
from PySide6.QtGui import QAction, QDesktopServices, QIcon, QKeySequence
from PySide6.QtWidgets import QApplication, QMessageBox

from core.registry import GROUPS, TOOLS
from core.system import ROOT

from .theme import icon

PAGE = "https://github.com/Iamshaibaz/edit-pdf"


def build(window):
    """Fill the menu bar. The editor's own actions are used again, so every shortcut exists once."""
    bar, editor, keys = window.menuBar(), window.editor, window.editor.keys
    in_editor = []

    def add(menu, text, slot, key=None, only_editor=False):
        a = QAction(text, window)
        if key:
            a.setShortcut(QKeySequence(key))
        a.triggered.connect(lambda: slot())
        menu.addAction(a)
        in_editor.extend([a] if only_editor else [])
        return a

    def reuse(menu, name, text):
        keys[name].setText(text)
        menu.addAction(keys[name])
        in_editor.append(keys[name])

    file = bar.addMenu("File")
    add(file, "New PDF", lambda: window.open_tool("create"), "Ctrl+N")
    add(file, "Open\u2026", window.choose_file, "Ctrl+O")
    recent = file.addMenu("Open Recent")

    def fill_recent():
        recent.clear()
        for path in window.recent_there()[:12]:
            recent.addAction(path.rsplit("/", 1)[-1].replace("&", "&&"), lambda p=path: window.open_path(p))
        recent.menuAction().setEnabled(not recent.isEmpty())
    file.aboutToShow.connect(fill_recent)
    file.addSeparator()
    add(file, "Close", window.close_step, "Ctrl+W")
    reuse(file, "save", "Save")
    reuse(file, "save_as", "Save As\u2026")
    add(file, "Save Chosen Pages As\u2026", editor.extract, only_editor=True)
    file.addSeparator()
    reuse(file, "insert", "Add Pages From File\u2026")

    menu = bar.addMenu("Edit")
    reuse(menu, "undo", "Undo")
    reuse(menu, "redo", "Redo")
    menu.addSeparator()

    def text_command(name):
        """Cut, copy and paste belong to whatever has the cursor."""
        w = QApplication.focusWidget()
        if hasattr(w, name):
            getattr(w, name)()
    add(menu, "Cut", lambda: text_command("cut"), "Ctrl+X")
    reuse(menu, "copy", "Copy")
    in_editor.remove(keys["copy"])
    add(menu, "Paste", lambda: text_command("paste"), "Ctrl+V")
    add(menu, "Select All", lambda: text_command("selectAll"), "Ctrl+A")
    menu.addSeparator()
    reuse(menu, "find", "Find\u2026")

    view = bar.addMenu("View")
    reuse(view, "zoom_in", "Zoom In")
    reuse(view, "zoom_out", "Zoom Out")
    reuse(view, "actual", "Actual Size")
    reuse(view, "fit", "Fit Width")
    add(view, "Fit Page", lambda: editor.canvas.fit_page("page"), only_editor=True)
    view.addSeparator()
    add(view, "Page Overview", editor.toggle_side, only_editor=True)
    add(view, "Organize Pages", lambda: editor.organize(not editor.organizing), only_editor=True)
    add(view, "Assistant", lambda: editor.show_assistant(editor.assistant.isHidden()), only_editor=True)

    tools = bar.addMenu("Tools")
    for group in GROUPS:
        menu = tools.addMenu(group)
        for t in (t for t in TOOLS if t.group == group):
            menu.addAction(icon(t.icon), t.name, lambda i=t.id: window.open_tool_here(i)).setData(t.icon)

    win = bar.addMenu("Window")
    add(win, "Minimize", window.showMinimized, "Ctrl+M")
    add(win, "Zoom", lambda: window.showNormal() if window.isMaximized() else window.showMaximized())

    help_ = bar.addMenu("Help")
    add(help_, f"{window.NAME} on GitHub", lambda: QDesktopServices.openUrl(QUrl(PAGE)))
    about = add(help_, f"About {window.NAME}", lambda: show_about(window))
    about.setMenuRole(QAction.AboutRole)   # macOS moves it to the menu named after the app

    def refresh(*_):
        on = window.stack.currentWidget() is editor and bool(editor.file)
        for a in in_editor:
            a.setEnabled(on)
        tools.setEnabled(not window.tools.process)
    window.stack.currentChanged.connect(refresh)
    editor.title_changed.connect(refresh)
    window.tools.running.connect(refresh)
    refresh()


def version():
    file = ROOT / "VERSION"
    return file.read_text().strip() if file.exists() else ""


def show_about(window):
    box = QMessageBox(window)
    box.setWindowTitle(f"About {window.NAME}")
    box.setIconPixmap(QIcon(str(ROOT / "icon/edit-pdf.png")).pixmap(72, 72))
    box.setText(f"{window.NAME} {version()}".strip())
    box.setInformativeText("Edit PDF files and convert them to and from other formats.\n"
                           "Your files stay on this computer.\n\n"
                           "\u00a9 2026 the authors of Blue Pencil. You may share and change this app under the GNU AGPL 3.0. "
                           "It comes without any warranty.\n"
                           f"Licence and source code: {PAGE.removeprefix('https://')}")
    box.exec()
