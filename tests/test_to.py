import base64
import http.server
import io
import json
import os
import socketserver
import subprocess
import sys
import threading
import time
import unittest
import urllib.request
import zipfile
from pathlib import Path
from unittest import mock

import pymupdf
from PIL import Image

from core import ai, to_pdf
from core.job import ToolError
from core.system import MAC

from .helpers import ToolCase, picture


class ToPdf(ToolCase):
    def file(self, name, data):
        path = self.dir / name
        path.write_bytes(data if isinstance(data, bytes) else data.encode())
        return path

    def serve(self, pages):
        """The address of a small web server; `calls` counts who comes by."""
        self.calls = 0

        class Pages(http.server.BaseHTTPRequestHandler):
            def setup(handler):
                self.calls += 1
                super().setup()

            def log_message(self, *_):
                pass

            def do_GET(self):
                kind, data, *more = pages.get(self.path, ("text/html", b""))
                self.send_response(200)
                for name, value in {"Content-Type": kind, **(more[0] if more else {})}.items():
                    self.send_header(name, value)
                self.end_headers()
                for part in [data] if isinstance(data, bytes) else data():
                    self.wfile.write(part)
        server = Server(("127.0.0.1", 0), Pages)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}"

    def test_images(self):
        files = [self.file("a.png", picture()), self.file("b.jpg", picture("JPEG")), self.file("c.bmp", picture("BMP"))]
        Image.open(files[0]).save(self.dir / "d.tiff", save_all=True, append_images=[Image.open(files[1])])
        Image.open(files[0]).save(self.dir / "e.webp")
        import pillow_heif
        pillow_heif.from_pillow(Image.open(files[0])).save(self.dir / "f.heic")
        self.file("g.svg", '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="50"><rect width="50" height="50" fill="red"/></svg>')
        doc = self.pdf("img-pdf", *files, self.dir / "d.tiff", self.dir / "e.webp", self.dir / "f.heic", self.dir / "g.svg")
        self.assertEqual(len(doc), 8)
        self.assertEqual(doc.extract_image(doc[1].get_images()[0][0])["image"], files[1].read_bytes())   # untouched JPEG
        self.assertEqual(len(self.run_tool("img-pdf", *files, together=False, size="A4")), 3)
        self.assertEqual(pymupdf.open(self.job.results[0])[0].rect.width, 842)   # wide picture, wide page

    def test_phone_photo_is_upright(self):
        im = Image.new("RGB", (200, 100), "blue")
        exif = im.getexif()
        exif[0x0112] = 6
        im.save(self.dir / "photo.jpg", exif=exif)
        r = self.pdf("img-pdf", self.dir / "photo.jpg")[0].rect
        self.assertLess(r.width, r.height)

    def test_photos_keep_their_size_and_shades(self):
        import pillow_heif
        photo = self.dir / "photo.heic"
        pillow_heif.from_pillow(Image.open(io.BytesIO(picture(size=(900, 600))))).save(photo)
        photo.rename(self.dir / "renamed.jpg")
        doc = self.pdf("img-pdf", self.dir / "renamed.jpg")
        self.assertEqual(doc.extract_image(doc[0].get_images()[0][0])["ext"], "jpeg")
        Image.new("I;16", (50, 50), 32768).save(self.dir / "scan.tif")
        self.assertAlmostEqual(self.pdf("img-pdf", self.dir / "scan.tif")[0].get_pixmap().pixel(20, 20)[0], 128, delta=2)
        with mock.patch.object(to_pdf.Path, "read_bytes", return_value=picture()):   # the size of a photo with 200 million points
            to_pdf.open_image("a.png")
        self.assertGreater(2 * Image.MAX_IMAGE_PIXELS, 16320 * 12240)

    def test_text_files(self):
        for name, text, want in (("a.txt", "hello <b> \u0939\u093f\n  world", "hello <b>"), ("b.md", "# Title\n\n- one\n\n|a|b|\n|-|-|\n|x|y|", "Title"),
                                 ("c.xml", "<a>\n <b>1</b>\n</a>", "<b>1</b>"), ("d.csv", "x,y\n1,2", "x"),
                                 ("e.eml", "From: a@b.c\nSubject: Hi there\nContent-Type: text/html\n\n<p>Body</p><img src='http://track.er/x'>", "Hi there")):
            self.assertIn(want, "".join(p.get_text() for p in self.pdf("any-pdf", self.file(name, text))), name)

    def test_long_words_wide_tables_and_zeros_are_kept(self):
        many = "|".join(f"Column{n}" for n in range(14))
        for name, text in (("a.json", '{"' + "abcdefghij" * 40 + 'END": 1}'), ("b.log", "one\0two\nEND"),
                           ("c.md", f"|{many}|\n|{'-|' * 14}\n|{many.replace('Column13', 'END')}|")):
            page = self.pdf("text-pdf", self.file(name, text))[0]
            self.assertIn("END", page.get_text(clip=page.rect).replace("\n", ""), name)

    def test_mail_is_complete(self):
        data = base64.b64encode(picture()).decode()
        story = "<table><tr><td><h2>Story</h2>" + "<p>Some words that fill a line or two of the page. </p>" * 60 + "LASTSTORY</td></tr></table>"
        mail = self.file("news.eml", f"""From: a@b.c
Subject: News
Content-Type: multipart/mixed; boundary=X

--X
Content-Type: multipart/related; boundary=Y

--Y
Content-Type: text/html

<div style="width:900px">{"wide " * 40}</div>{story}<table><tr><td colspan="2">Order 7</td></tr><tr><td>Tea</td><td>4.00</td></tr><tr><td>Milk</td><td>1.00</td></tr><tr></tr></table>
<img src="cid:pic@1" width="900"><img src="http://track.er/x">
--Y
Content-Type: image/png
Content-ID: <pic@1>
Content-Transfer-Encoding: base64

{data}
--Y--
--X
Content-Type: application/pdf
Content-Disposition: attachment; filename=contract.pdf

x
--X
Content-Type: text/plain; charset=x-mac-roman

Sign it before 5 January
--X
Content-Type: message/rfc822

Subject: Older mail

hello
--X--
""")
        doc = self.pdf("text-pdf", mail)   # never ended while the long table was one
        text = " ".join(" ".join(p.get_text(clip=p.rect) for p in doc).split())
        for want in ("wide " * 40, "LASTSTORY", "Sign it before 5 January", "Attached: contract.pdf, Older mail"):
            self.assertIn(want, text)
        self.assertEqual(sum(len(p.get_images()) for p in doc), 1)
        words = {w[4]: w for p in doc for w in p.get_text("words")}
        self.assertAlmostEqual(words["Tea"][1], words["4.00"][1], delta=1)

    def test_markdown_shows_pictures_from_its_own_folder(self):
        (self.dir / "notes/img").mkdir(parents=True)
        for name in "notes/img/in it.png", "outside.png":
            self.file(name, picture())
        doc = self.pdf("text-pdf", self.file("notes/a.md", "![one](<img/in it.png>) ![other](../outside.png) ![web](http://a.b/c.png) ![long](%s.png)" % ("x" * 5000)))
        self.assertEqual(len(doc[0].get_images()), 1)
        self.assertIn("[other] [web] [long]", doc[0].get_text())
        self.assertIn("left out", self.job.notes[0])

    def test_office(self):
        import docx
        import openpyxl
        import pptx
        d = docx.Document()
        d.add_paragraph("word words")
        d.save(self.dir / "a.docx")
        b = openpyxl.Workbook()
        b.active["A1"] = "cell words"
        b.save(self.dir / "b.xlsx")
        s = pptx.Presentation()
        s.slides.add_slide(s.slide_layouts[0]).shapes.title.text = "slide words"
        s.save(self.dir / "c.pptx")
        for tool, name, want in (("word-pdf", "a.docx", "word words"), ("excel-pdf", "b.xlsx", "cell words"), ("ppt-pdf", "c.pptx", "slide words")):
            self.assertIn(want, self.pdf(tool, self.dir / name)[0].get_text())
        with self.assertRaises(ToolError):
            self.run_tool("ppt-pdf", self.file("bad.pptx", b"PK\x03\x04 rubbish"))

    def test_office_draws_the_letters_of_many_languages(self):
        """Where LibreOffice finds no font it draws boxes or nothing, and the text of the PDF is right all the same."""
        import docx
        import openpyxl

        def fonts_for(language):
            return MAC or subprocess.run(["fc-list", f":lang={language}"], capture_output=True).stdout

        if not fonts_for("te"):
            self.skipTest("no font with these letters")
        lines = ["Rent ₹500 → ✓", "किराया", "అద్దె", "வாடகை", "ಬಾಡಿಗೆ", "വാടക", "ভাড়া", "ભાડું", "ਕਿਰਾਇਆ",
                 "إيجار", "שכירות", *(["租金", "家賃", "임대료"] if fonts_for("ko") else [])]
        d, b = docx.Document(), openpyxl.Workbook()
        d.add_paragraph().add_run("Georgia").font.name = "Georgia"
        for line in lines:
            d.add_paragraph(line)
            b.active.append([line])
        d.save(self.dir / "a.docx")
        b.save(self.dir / "b.xlsx")
        for tool, name in (("excel-pdf", "b.xlsx"), ("word-pdf", "a.docx")):
            page = self.pdf(tool, self.dir / name)[0]
            missing = {chr(letter[0]) for span in page.get_texttrace() for letter in span["chars"] if letter[1] == 0}
            self.assertEqual(missing, set(), name)
        self.assertTrue(not MAC or any("Georgia" in font[3] for font in page.get_fonts()), page.get_fonts())

    def test_zip(self):
        path = self.dir / "bundle.zip"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("page10.txt", "ten")
            z.writestr("page2.txt", "two")
            z.writestr("../../evil.txt", "evil")
            z.writestr("skip.exe", "no")
        doc = self.pdf("any-pdf", path, together=True)
        self.assertEqual([p.get_text().strip() for p in doc], ["evil", "two", "ten"])
        self.assertFalse((self.dir.parent / "evil.txt").exists())
        self.assertIn("skip.exe", self.job.notes[0])
        with zipfile.ZipFile(path, "w") as z:
            z.write(self.report(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="pw"), "locked.pdf")
            z.writestr("a.txt", "a")
        with self.assertRaisesRegex(ToolError, "locked.pdf is locked"):
            self.run_tool("any-pdf", path, together=True)
        damaged = self.dir / "damaged.zip"
        with zipfile.ZipFile(damaged, "w", zipfile.ZIP_LZMA) as z:
            z.writestr("a.txt", "a" * 500)
        damaged.write_bytes(damaged.read_bytes().replace(b"]\0\0", b"\xff\0\0", 1))
        self.assertEqual(len(self.run_tool("any-pdf", damaged, self.file("b.txt", "b"))), 1)
        self.assertIn("damaged.zip could not be unpacked", self.job.notes[0])
        path.write_bytes(path.read_bytes()[:200])
        with self.assertRaisesRegex(ToolError, "bundle.zip could not be unpacked"):
            self.run_tool("any-pdf", path)

    def test_one_bad_file_does_not_stop_the_others(self):
        files = [self.file("a.png", picture()), self.file("bad.jpg", "rubbish"), self.file("c.png", picture())]
        self.assertEqual([p.name for p in self.run_tool("img-pdf", *files, together=False)], ["a.pdf", "c.pdf"])
        self.assertEqual(self.job.notes, ["bad.jpg could not be read; it may be damaged."])
        for tool in "img-pdf", "merge":   # one PDF is complete or isn't made
            with self.assertRaisesRegex(ToolError, "bad.jpg"):
                self.run_tool(tool, *files)
        with self.assertRaisesRegex(ToolError, "bad.jpg"):
            self.run_tool("img-pdf", files[1])
        # What was made before an error is still told to the window, and what there is to know about it.
        request = {"tool": "repair", "files": [str(self.report()), str(self.file("bad.pdf", "%PDF-1.4 rubbish"))], "options": {}, "folder": str(self.dir)}
        said = subprocess.run([sys.executable, "-m", "core.worker"], input=json.dumps(request), capture_output=True, text=True,
                              cwd=Path(to_pdf.__file__).parent.parent).stdout.splitlines()[-1]
        self.assertEqual((len(json.loads(said)["results"]), json.loads(said)["notes"]), (1, ["report.pdf: 3 pages recovered"]))
        self.assertTrue(json.loads(said)["error"])

    def test_ebook(self):
        book = self.run_tool("pdf-epub", self.report())[0]
        self.assertIn("banana", "".join(p.get_text() for p in self.pdf("book-pdf", book)))

    def test_web_page(self):
        page = self.file("page.html", "<title>My page</title><h1>Web words</h1><script>alert('Hello'); document.body.append('from script ' + confirm('Sure?'))</script>")
        text = self.pdf("web-pdf", page)[0].get_text()
        self.assertIn("Web words", text)
        self.assertIn("from script false", text)   # and no question waits for somebody to answer
        with self.assertRaisesRegex(ToolError, "Check the address"):
            self.run_tool("web-pdf", address="http://127.0.0.1:9/none")
        with self.assertRaisesRegex(ToolError, "not an address is not a web address"):
            self.run_tool("web-pdf", address="not an address")

    def test_web_page_as_in_a_window(self):
        shop = b"""<title>Shop</title><p id=size></p><p id=drawn></p><div style="height:3000px"></div><p id=late>not there yet</p><script>
            size.textContent = innerWidth + ' wide'; requestAnimationFrame(() => drawn.textContent = 'chart drawn')
            new IntersectionObserver(seen => { if (seen[0].isIntersecting) late.textContent = 'seen on scrolling' }).observe(late)</script>"""
        url = self.serve({"/": ("text/html", b"<meta http-equiv=refresh content='0;url=/shop'>"), "/shop": ("text/html", shop),
                          "/bill.pdf": ("application/pdf", self.report(pages=1).read_bytes()), "/bad.pdf": ("application/pdf", b"%PDF-1.4 rubbish")})
        page, bill = self.run_tool("web-pdf", address=f"{url.replace('http', 'HTTP')}/\n{url}/bad.pdf\n{url}/bill.pdf")
        self.assertEqual(self.job.notes, [f"The PDF at {url}/bad.pdf is damaged."])
        text = "".join(p.get_text() for p in pymupdf.open(page))
        for want in "1000 wide", "chart drawn", "seen on scrolling":
            self.assertIn(want, text)
        self.assertEqual(bill.name, "Fruit report.pdf")
        self.assertEqual(bill.read_bytes(), (self.dir / "report.pdf").read_bytes())

    def test_web_page_that_is_drawn_late(self):   # as on a slow computer
        url = self.serve({"/": ("text/html", b"""<p>Shop</p><div style="height:3000px"></div><p id=late>not there yet</p><script>
            new IntersectionObserver(seen => { if (seen[0].isIntersecting) late.textContent = 'seen on scrolling' }).observe(late)
            document.startViewTransition(() => new Promise(go => setTimeout(go, 1500)))</script>""")})
        self.assertIn("seen on scrolling", "".join(p.get_text() for p in self.pdf("web-pdf", address=url)))

    def test_web_page_that_forbids_scripts(self):   # nothing there says when it has been drawn
        url = self.serve({"/": ("text/html", b"<p>Only words</p>", {"Content-Security-Policy": "sandbox"})})
        began = time.monotonic()
        self.assertIn("Only words", self.pdf("web-pdf", address=url)[0].get_text())
        self.assertLess(time.monotonic() - began, 20)

    def test_web_page_that_leads_to_a_slow_pdf(self):   # the PDF is wanted, not the page that says it is coming
        bill = self.report(pages=1).read_bytes()

        def slowly():
            yield bill[:500]
            time.sleep(2.5)
            yield bill[500:]
        url = self.serve({"/": ("text/html", b"Your bill is coming<script>onload = () => setTimeout(() => location = '/bill.pdf', 100)</script>"),
                          "/bill.pdf": ("application/pdf", slowly)})
        self.assertEqual(self.run_tool("web-pdf", address=url)[0].read_bytes(), bill)

    def test_web_page_as_root(self):   # Chromium doesn't start then
        with mock.patch.object(to_pdf.os, "geteuid", return_value=0), mock.patch.object(to_pdf.sys, "platform", "linux"):
            with self.assertRaisesRegex(ToolError, "as root"):
                self.run_tool("web-pdf", address="http://127.0.0.1:9/")

    def test_html_file_reads_no_other_files_and_calls_nobody(self):
        url = self.serve({})
        self.file("red.png", picture())
        self.file("inner.html", "inner page")
        self.file("secret.txt", "SECRET")
        text = self.pdf("web-pdf", self.file("page.html", f"""<h1>Bill</h1><img src="red.png"><iframe src="inner.html"></iframe>
            <iframe src="secret.txt"></iframe><iframe src="./"></iframe><link rel="preconnect" href="{url}"><script>
            const get = new XMLHttpRequest(); get.onload = () => document.body.append(get.responseText); get.open('GET', 'secret.txt'); get.send()
            for (const from of [window, document.body.appendChild(document.createElement('iframe')).contentWindow]) {{
                const code = `fetch('${{new URL('secret.txt', location)}}').then(r => r.text()).then(postMessage)`
                new from.Worker(URL.createObjectURL(new Blob([code]))).onmessage = e => document.body.append(e.data) }}
            new WebSocket('{url.replace("http", "ws")}/')</script>"""))[0]
        self.assertTrue(text.get_images())
        self.assertIn("inner page", text.get_text())
        self.assertNotIn("SECRET", text.get_text())
        self.assertNotIn("secret.txt", text.get_text())
        self.assertEqual(self.calls, 0)

    def test_scan(self):
        def scanner(cmd, **_):
            Image.new("RGB", (850, 1100), "white").save(cmd[cmd.index("-o") + 1])
            return subprocess.CompletedProcess(cmd, 0, "", "")
        with mock.patch.object(to_pdf.subprocess, "run", scanner):
            doc = self.pdf("scan", device="test:0", count=2, dpi="150", ocr=False)
        self.assertEqual((len(doc), doc[0].rect.width), (2, 408))
        with self.assertRaises(ToolError):
            self.run_tool("scan")

        def jam(cmd, **_):   # after two pages
            return subprocess.CompletedProcess(cmd, 7, "", "paper jam") if "scan2" in cmd[-1] else scanner(cmd)
        with mock.patch.object(to_pdf.subprocess, "run", jam), mock.patch("core.pages.ocr_languages", return_value=[]):
            self.assertEqual(len(self.pdf("scan", device="test:0", count=4, dpi="150")), 2)
        self.assertIn("only 2 of 4 pages are here: paper jam", self.job.notes[0])
        self.assertIn("language files", self.job.notes[1])


class FakeModel(http.server.BaseHTTPRequestHandler):
    loaded, asked, end, running = True, [], b"data: [DONE]\n\n", None

    def log_message(self, *_):
        pass

    def reply(self, data):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.running is not None and self.path == "/api/v0/models":   # the way Ollama does it
            return self.send_error(404)
        if self.path == "/api/ps":
            return self.reply(json.dumps({"models": [{"model": m} for m in self.running]}).encode())
        self.reply(json.dumps({"data": [{"id": "tiny", "type": "llm", "state": "loaded" if self.loaded else "not-loaded"}]}).encode())

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.asked.append(body)
        said = body["messages"][-1]["content"]
        if "Translate into" in body["messages"][0]["content"]:
            answer = said.replace("Chapter", "\u0905\u0927\u094d\u092f\u093e\u092f")
        else:
            answer = "It is about fruit (page 1)."
        for piece in ("<think>hmm", "</think>", answer[:5], answer[5:]):
            self.wfile.write(b"" if piece != "<think>hmm" else b"HTTP/1.0 200 OK\r\n\r\n")
            self.wfile.write(f"data: {json.dumps({'choices': [{'delta': {'content': piece}}]})}\n\n".encode())
        self.wfile.write(self.end)


class Server(http.server.ThreadingHTTPServer):
    def server_bind(self):   # without looking up its own name, which can take half a minute
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address


class Ai(ToolCase):
    def setUp(self):
        super().setUp()
        FakeModel.loaded, FakeModel.asked, FakeModel.end, FakeModel.running = True, [], b"data: [DONE]\n\n", None
        self.server = Server(("127.0.0.1", 0), FakeModel)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def test_summary_and_chat(self):
        seen = []
        self.assertEqual(ai.summary(["about fruit"], self.url, seen.append), "It is about fruit (page 1).")
        self.assertNotIn("think", "".join(seen))
        ai.summary(["x " * 9000, "y " * 9000], self.url)
        pages = ["nothing here " * 900, "the invoice total is 42 " * 5, "more filler " * 900]
        ai.answer(pages, [], "What is the invoice total?", self.url)
        self.assertIn("total is 42", FakeModel.asked[-1]["messages"][0]["content"])

    def test_finds_the_page_in_any_language(self):
        filler = "\u0915\u093f\u0930\u093e\u092f\u093e \u0939\u0930 the what of is rent \u79df\u91d1\u6bcf\u6708" * 100
        for question, page in (("What is the deposit?", "The deposit comes to 42"), ("\u091c\u092e\u093e \u0930\u093e\u0936\u093f \u0915\u094d\u092f\u093e \u0939\u0948?", "\u091c\u092e\u093e \u0930\u093e\u0936\u093f 42"),
                               ("\u62bc\u91d1\u662f\u591a\u5c11", "\u62bc\u91d142\u5143")):
            self.assertIn("42", ai.relevant([filler] * 8 + [page + " filler" * 300, filler], question), question)

    def test_long_summary_reaches_the_last_page(self):
        def model(messages, *_, **__):   # keeps the start of every part and says a lot
            said = messages[-1]["content"]
            asked.append(said)
            return " ".join(w for w in said.split() if w.startswith("fact")) + (" and" * 500 if "List the key" in said else "")
        asked = []
        with mock.patch.object(ai, "ask", model):
            ai.summary([f"fact{n} " + "word " * 1200 for n in range(30)], self.url)
        self.assertIn("fact29", asked[-1])
        self.assertIn("fact0", asked[-1])

    def test_half_an_answer_is_not_taken_for_a_whole_one(self):
        too_long = b'data: {"choices": [{"delta": {}, "finish_reason": "length"}]}\n\ndata: [DONE]\n\n'
        for FakeModel.end, why in ((b"", "connection to the AI model was lost"), (b'data: {"cho', "connection to the AI model was lost"), (too_long, "length limit")):
            self.assertRegex(ai.answer(["about fruit"], [], "What?", self.url), f"^It is about fruit.*\n\n.*{why}, so the answer stops here")
            with self.assertRaisesRegex(ToolError, why):
                self.run_tool("translate", self.report(pages=1), server=self.url)
        said = ai.summary(["x " * 9000], self.url)   # half of the notes went missing before the answer began
        self.assertNotIn("stops here", FakeModel.asked[-1]["messages"][1]["content"])
        self.assertIn("parts of it may be missing", said)

    def test_never_goes_through_a_proxy(self):
        urllib.request.install_opener(None)   # or it would remember that there was none
        with mock.patch.dict(os.environ, http_proxy="http://127.0.0.1:9", no_proxy=""):
            self.assertIn("about fruit", ai.summary(["about fruit"], self.url))

    def test_never_loads_a_model(self):
        FakeModel.loaded = False
        with self.assertRaisesRegex(ToolError, "no model is loaded"):
            ai.summary(["text"], self.url)
        self.assertEqual(FakeModel.asked, [])
        FakeModel.running = ["small"]
        self.assertEqual(ai.loaded_model(self.url), "small")
        FakeModel.running = []
        with self.assertRaisesRegex(ToolError, "no model is loaded"):
            ai.loaded_model(self.url)
        with self.assertRaisesRegex(ToolError, "Start LM Studio"):
            ai.loaded_model("http://127.0.0.1:9")

    def test_says_where_the_model_runs(self):
        for server, home in (("http://localhost:1234", True), ("http://127.0.0.1:1234", True), ("http://[::1]:1234", True),
                             ("http://192.168.1.5:1234", False), ("https://localhost.example.com", False), ("http://[1", False), ("", False)):
            self.assertEqual(ai.at_home(server), home, server)
        with self.assertRaisesRegex(ToolError, "at http://far.invalid:9 doesn't answer"):
            ai.loaded_model("http://far.invalid:9")
        self.run_tool("translate", self.report(pages=1), language="Hindi", server=self.url)
        self.assertIn("on this computer", self.job.notes[-1])
        with mock.patch.object(ai, "at_home", return_value=False):
            self.run_tool("translate", self.report(pages=1), language="Hindi", server=self.url)
        self.assertIn(f"at {self.url}.", self.job.notes[-1])

    def test_translate_keeps_layout(self):
        doc = self.pdf("translate", self.report(pages=1), language="Hindi", server=self.url)
        text = doc[0].get_text()
        self.assertNotIn("Chapter", text)
        self.assertIn("banana", text)
        self.assertTrue(doc[0].get_images() and doc[0].get_drawings())
        self.assertLess(abs(doc[0].search_for("banana")[0].y0 - 120), 14)
        self.assertEqual([k["uri"] for k in doc[0].get_links()], ["https://example.com/"])

    def test_translate_leaves_close_and_upright_words_in_place(self):
        doc = pymupdf.open()
        page = doc.new_page()
        for y, x, text in ((100, 120, "900.00"), (111, 72, "Chapter with the rent"), (122, 120, "945.50")):
            page.insert_text((x, y), text, fontsize=11)
        page.insert_text((50, 400), "Chapter along the edge", fontsize=12, rotate=90)
        page.insert_text((300, 400), "SLANTED Chapter", morph=(pymupdf.Point(300, 400), pymupdf.Matrix(30)))
        doc.save(self.dir / "close.pdf")
        page = self.pdf("translate", self.dir / "close.pdf", server=self.url)[0]
        lines = {"".join(s["text"] for s in ln["spans"]).strip(): ln for b in page.get_text("dict")["blocks"] for ln in b.get("lines", ())}
        for want in "900.00", "945.50", "SLANTED Chapter":
            self.assertIn(want, page.get_text())
        edge = next(ln for text, ln in lines.items() if "along the edge" in text)
        self.assertEqual((round(edge["dir"][1]), round(edge["spans"][0]["size"])), (-1, 12))

    def test_translate_says_that_scans_stay_as_they_are(self):
        doc = pymupdf.open(self.report(pages=1))
        page = doc.new_page()
        page.insert_image(page.rect, stream=picture(), keep_proportion=False)
        page.insert_text((72, 90), "words from OCR", render_mode=3)
        doc.save(self.dir / "mixed.pdf")
        self.run_tool("translate", self.dir / "mixed.pdf", server=self.url)
        self.assertIn("not translated: 2", self.job.notes[0])
        doc.select([1])
        doc.save(self.dir / "scan.pdf")
        with self.assertRaisesRegex(ToolError, "no words that can be translated"):
            self.run_tool("translate", self.dir / "scan.pdf", server=self.url)

    def test_translate_leaves_form_answers_alone(self):
        doc = pymupdf.open(self.report(pages=1))
        field = pymupdf.Widget()
        field.field_name, field.field_type, field.field_value = "name", pymupdf.PDF_WIDGET_TYPE_TEXT, "Chapter Smith"
        field.rect = pymupdf.Rect(72, 600, 300, 620)
        doc[0].add_widget(field)
        doc.save(self.dir / "form.pdf")
        page = self.pdf("translate", self.dir / "form.pdf", server=self.url)[0]
        self.assertEqual(page.get_text().count("Smith"), 1)

    def test_table_cells_are_translated_one_by_one(self):
        doc = pymupdf.open()
        doc.new_page().insert_htmlbox((50, 50, 400, 200), "<table><tr><td>Month name</td><td>Bugs found</td></tr></table>",
                                      css="td{border:1px solid;padding:4px 30px}")
        doc.save(self.dir / "t.pdf")
        page = pymupdf.open(self.dir / "t.pdf")[0]
        for text in ai._pieces([ln for b in page.get_text("dict")["blocks"] for ln in b["lines"]]):
            self.assertIn(text[1].strip(), ("Month name", "Bugs found"))


if __name__ == "__main__":
    unittest.main()
