"""Side panel to summarise a PDF or ask about it, with the model on this computer."""
import threading

from PySide6.QtCore import QObject, QSettings, Qt, QTimer, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QInputDialog, QLineEdit, QScrollArea, QVBoxLayout, QWidget

from core import ai
from core.job import ToolError

from .widgets import IconButton, button, clear, label


class Bridge(QObject):
    """Carries text from the worker thread to the window."""
    text = Signal(int, str)
    step = Signal(int, str)
    done = Signal(int, str, bool)


class Assistant(QFrame):
    closed = Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("assistant")
        self.setFixedWidth(370)
        self.pages, self.history, self.run_, self.stop_ = [], [], 0, None
        self.get_pages = lambda: []
        col = QVBoxLayout(self)
        col.setContentsMargins(16, 12, 16, 16)
        col.setSpacing(10)
        head = QHBoxLayout()
        head.addWidget(label("Assistant", "h3"), 1)
        head.addWidget(IconButton("close", "Close", self.closed.emit, size=16))
        col.addLayout(head)
        self.scroll = QScrollArea(widgetResizable=True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        inner = QWidget()
        inner.setObjectName("clear")
        self.talk = QVBoxLayout(inner)
        self.talk.setContentsMargins(0, 4, 6, 4)
        self.talk.setSpacing(10)
        self.talk.setAlignment(Qt.AlignTop)
        self.scroll.setWidget(inner)
        col.addWidget(self.scroll, 1)
        self.sum = button("Summarize this PDF", self.summarize, icon_name="sparkle")
        col.addWidget(self.sum)
        row = QHBoxLayout()
        self.input = QLineEdit(placeholderText="Ask about this PDF")
        self.input.returnPressed.connect(self.ask)
        self.send = IconButton("send", "Send", self.ask)
        row.addWidget(self.input, 1)
        row.addWidget(self.send)
        col.addLayout(row)
        foot = QHBoxLayout()
        self.runs = label("", "small", wrap=True)
        foot.addWidget(self.runs, 1)
        foot.addWidget(button("Server", self.set_server, "link"))
        col.addLayout(foot)
        self.bottom = QTimer(self, singleShot=True, interval=30,
                             timeout=lambda: self.scroll.verticalScrollBar().setValue(self.scroll.verticalScrollBar().maximum()))
        self.bridge = Bridge()
        self.bridge.text.connect(self._text)
        self.bridge.step.connect(self._step)
        self.bridge.done.connect(self._done)
        self.reset()

    def server(self):
        return QSettings().value("ai_server", ai.DEFAULT)

    def set_server(self):
        text, ok = QInputDialog.getText(self, "AI server", "Address of LM Studio or a compatible server.\n"
                                        "If it is on another computer, the text of your PDFs is sent there.", text=self.server())
        text = text.strip().rstrip("/").removesuffix("/v1")
        if ok and text:
            self.halt()   # an answer that is still running would go on sending text to the old address
            QSettings().setValue("ai_server", text if "://" in text else f"http://{text}")
            self._say_where()

    def _say_where(self):
        home = ai.at_home(self.server())
        self.runs.setText(f"Runs on {'this' if home else 'another'} computer. Check answers.")
        self.hint.setText("Ask a question, or get a summary. " + (
            "This uses the model you have loaded in LM Studio; nothing is sent online." if home else
            f"The text of the PDF is sent to the AI server at {self.server()}."))

    def reset(self):
        self.halt()
        self.history = []
        clear(self.talk)
        self.hint = self._bubble("", "hint")
        self._say_where()

    def _bubble(self, text, who):
        w = label(text, "dim" if who == "hint" else who, wrap=True)
        w.setTextInteractionFlags(Qt.TextSelectableByMouse)
        w.setMinimumWidth(1)   # or a long address or word would push everything out of the panel
        if who == "ai":
            w.setTextFormat(Qt.MarkdownText)
        self.talk.addWidget(w)
        self._down()
        return w

    def _down(self):
        self.bottom.start()   # once the new text has been laid out

    def summarize(self):
        self._start("Summarize this PDF", lambda pages, server, text, step, stop: ai.summary(pages, server, text, step, stop))

    def ask(self):
        question = self.input.text().strip()
        if self.stop_:
            return self.halt()
        if question:
            self.input.clear()
            history = list(self.history)
            self._start(question, lambda pages, server, text, step, stop: ai.answer(pages, history, question, server, text, stop))

    def _start(self, question, work):
        if self.stop_:
            return
        self._bubble(question, "me")
        self.reply, self.question = self._bubble("\u2026", "ai"), question
        self.run_ += 1
        run, stop, pages, server = self.run_, threading.Event(), self.get_pages(), self.server()
        self.stop_ = stop
        self.send.set_icon("stop")
        self.sum.setEnabled(False)
        say = self.bridge

        def go():   # only text and the network here; the PDF itself stays in the main thread
            try:
                say.done.emit(run, work(pages, server, lambda t: say.text.emit(run, t), lambda t: say.step.emit(run, t), stop.is_set), True)
            except ToolError as ex:
                say.done.emit(run, str(ex), False)
            except Exception as ex:
                say.done.emit(run, f"The AI model could not answer. ({ex})", False)
        threading.Thread(target=go, daemon=True).start()

    def _text(self, run, text):
        if run == self.run_ and text:
            self.reply.setText(text)
            self._down()

    def _step(self, run, text):
        if run == self.run_:
            self.reply.setText(f"*{text}\u2026*")

    def _done(self, run, text, good):
        if run != self.run_:
            return
        self.reply.setText(text or "*Stopped.*")
        if good and text:
            self.history += [{"role": "user", "content": self.question}, {"role": "assistant", "content": text}]
        self._idle()
        self._down()

    def _idle(self):
        self.stop_ = None
        self.send.set_icon("send")
        self.sum.setEnabled(True)

    def halt(self):
        if self.stop_:
            self.stop_.set()
            self.run_ += 1   # whatever still arrives is ignored
            self.reply.setText(self.reply.text() if self.reply.text() != "\u2026" else "*Stopped.*")
            self._idle()
