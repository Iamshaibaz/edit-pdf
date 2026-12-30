import json
import os
import re
import subprocess
import sys
import unittest
from io import BytesIO
from pathlib import Path
from unittest import mock

import pymupdf
from PIL import Image

from core import edit
from core.document import NeedPassword
from core.job import ToolError, page_list
from core.pages import ocr_languages, ocr_page
from core.upright import upright

from .helpers import ToolCase, picture

AES = {"encryption": pymupdf.PDF_ENCRYPT_AES_256, "user_pw": "pw", "owner_pw": "boss"}


class PageLists(unittest.TestCase):
    def test_reads(self):
        for text, want in (("", [0, 1, 2, 3, 4]), ("2", [1]), ("1-3, 5", [0, 1, 2, 4]), ("4-", [3, 4]), ("-2", [0, 1]),
                           ("3-1", [2, 1, 0]), ("odd", [0, 2, 4]), ("even", [1, 3]), ("last", [4]), ("1 \u2013 2;4", [0, 1, 3])):
            self.assertEqual(page_list(text, 5), want, text)
        self.assertEqual(page_list("1-3, 2", 5), [0, 1, 2])
        self.assertEqual(page_list("1-3, 2", 5, repeat=True), [0, 1, 2, 1])

    def test_refuses(self):
        for text in ("6", "0", "2-9", "abc"):
            with self.assertRaises(ToolError, msg=text):
                page_list(text, 5)
        for text in ("2", "1-2"):
            with self.assertRaisesRegex(ToolError, "has 1 page\\."):
                page_list(text, 1)


class Organize(ToolCase):
    def test_merge_keeps_order_and_bookmarks(self):
        photo = self.dir / "photo.png"
        photo.write_bytes(picture())
        doc = self.pdf("merge", self.report("a.pdf", 2), photo, self.report("b.pdf", 1))
        self.assertEqual(len(doc), 4)
        self.assertEqual([t[1] for t in doc.get_toc() if t[0] == 1], ["a", "photo", "b"])
        self.assertIn("Chapter 1", doc[3].get_text())

    def test_merge_keeps_replies(self):
        doc = pymupdf.open()
        page = doc.new_page()
        for text in ("Why?", "Because"):
            page.add_text_annot((72, 72), text)
        first, reply = [a.xref for a in page.annots()]
        doc.xref_set_key(reply, "IRT", f"{first} 0 R")
        doc.save(self.dir / "notes.pdf")
        page = self.pdf("merge", self.report("a.pdf", 1), self.dir / "notes.pdf")[1]
        self.assertEqual([(a.info["content"], a.irt_xref > 0) for a in page.annots()], [("Why?", False), ("Because", True)])

    def test_split(self):
        path = self.report(pages=5)
        for options, want in (({"mode": "every", "size": 2}, [2, 2, 1]), ({"mode": "ranges", "ranges": "1-2, 5"}, [2, 1]),
                              ({"mode": "bookmarks"}, [1] * 5)):
            got = self.run_tool("split", path, **options)
            self.assertEqual([len(pymupdf.open(p)) for p in got], want)
        self.assertIn("Chapter 5", pymupdf.open(got[4])[0].get_text())

    def test_remove_and_extract(self):
        path = self.report(pages=4)
        self.assertEqual([p.get_text().split()[1] for p in self.pdf("remove", path, pages="2-3")], ["1", "4"])
        self.assertEqual([p.get_text().split()[1] for p in self.pdf("extract", path, pages="3,1")], ["3", "1"])
        self.assertEqual(len(self.pdf("extract", path, pages="1-3, 2")), 4)
        self.assertLess(len(os.fsencode(self.job.out(self.dir / ("\u0939" * 90), " - extracted").name)), 256)
        with self.assertRaises(ToolError):
            self.run_tool("remove", path, pages="1-4")

    def test_rotate_and_resize(self):
        path = self.report()
        self.assertEqual([p.rotation for p in self.pdf("rotate", path, angle="90", pages="2")], [0, 90, 0])
        doc = self.pdf("resize", self.run_tool("rotate", path, angle="90")[0], size="A5")
        self.assertEqual((round(doc[0].rect.width), round(doc[0].rect.height)), (595, 420))
        self.assertIn("banana", doc[0].get_text())

    def test_locked_pdf_stays_locked(self):
        path = self.report(**AES)
        with self.assertRaises(NeedPassword):
            self.run_tool("rotate", path)
        for tool, more in (("rotate", {}), ("extract", {"pages": "1"}), ("watermark", {}), ("compress", {"level": "strong"})):
            doc = self.pdf(tool, path, passwords={str(path): "pw"}, **more)
            self.assertTrue(doc.needs_pass, tool)
            self.assertEqual(doc.authenticate("boss"), 4, tool)

    def test_locked_pdf_can_be_merged_and_resized(self):
        path, open_one = self.report(**AES), self.report("open.pdf")
        for tool, files, more in (("merge", (open_one, path), {}), ("resize", (path,), {"size": "A5"}), ("pdfa", (path,), {})):
            doc = self.pdf(tool, *files, passwords={str(path): "pw"}, **more)
            self.assertFalse(doc.needs_pass, tool)
            self.assertIn("password", " ".join(self.job.notes), tool)
            for page in doc:
                self.assertIn("banana", page.get_text(), tool)
                self.assertEqual(len(page.get_images()), 1, tool)

    def test_copied_pages_keep_layers_links_and_headings(self):
        doc = pymupdf.open()
        page = doc.new_page()
        shown, hidden = doc.add_ocg("Prices"), doc.add_ocg("Remarks", on=False)
        page.insert_text((72, 100), "Visible", fontsize=30, oc=shown)
        page.insert_text((72, 200), "Internal", fontsize=30, oc=hidden)
        page.add_highlight_annot((72, 250, 200, 280)).set_oc(hidden)
        doc.new_page().insert_text((72, 100), "Chapter")
        page = doc[0]
        page.insert_link({"kind": pymupdf.LINK_GOTO, "from": page.search_for("Visible")[0], "page": 1, "to": pymupdf.Point(72, 90)})
        page.insert_link({"kind": pymupdf.LINK_URI, "from": page.search_for("Visible")[0], "uri": "https://example.com/"})
        for action in ("GoToR/F(prices.pdf)/D[4/Fit]", "URI/URI(https://example.com/a\\(b)"):
            page.insert_link({"kind": pymupdf.LINK_URI, "from": page.search_for("Visible")[0], "uri": "-"})
            doc.xref_set_key(page.annot_xrefs()[-1][0], "A", f"<</S/{action}>>")
        doc.set_toc([[1, "Part", -1], [2, "Website", -1], [2, "Chapter", 2]])
        path = self.dir / "layers.pdf"
        doc.save(path)
        inked = lambda page, box: min(page.get_pixmap(clip=box).samples) < 200
        for tool, files, n, box in (("merge", (self.report(pages=1), path), 1, (60, 60, 300, 90)), ("resize", (path,), 0, (60, 60, 300, 90)),
                                    ("compare", (path, path), 0, (70, 90, 310, 120)), ("flatten", (path,), 0, (60, 60, 300, 90))):
            doc = self.pdf(tool, *files, **({"size": "A4"} if tool == "resize" else {}))
            self.assertTrue(inked(doc[n], box), tool)
            self.assertFalse(inked(doc[n], pymupdf.Rect(box) + (0, 90, 0, 190)), tool)
            if tool == "merge":
                self.assertEqual(doc.get_toc()[-3:], [[1, "layers", 2], [2, "Part", 3], [3, "Chapter", 3]])
            if tool == "resize":
                self.assertEqual([k.get("uri") or k.get("file") or k["page"] for k in doc[0].get_links()],
                                 [1, "https://example.com/", "prices.pdf", "https://example.com/a(b"])
                for link in doc[0].get_links():
                    self.assertIn("Visible", doc[0].get_textbox(link["from"] + (-1, -1, 1, 1)))


    def test_notes_written_into_the_page_itself(self):
        """Most programs give each note, link and form box a number of its own, but not all."""
        doc = pymupdf.open()
        doc.new_page().insert_text((72, 100), "Alice")
        doc.new_page()
        doc.xref_set_key(doc.page_xref(0), "Annots", "[<</Type/Annot/Subtype/Link/Rect[72 700 90 720]/A<</S/URI/URI(https://example.com/)>>>>"
                         "<</Type/Annot/Subtype/Square/C[1 0 0]/Rect[72 600 90 620]/Contents(Alice)>>"
                         "<</Type/Annot/Subtype/Widget/FT/Tx/T(a)/V(Alice)/Rect[72 500 90 520]/DA(/Helv 12 Tf 0 g)>>]")
        path = self.dir / "inline.pdf"
        doc.save(path)
        for tool, options in (("grayscale", {}), ("flatten", {}), ("resize", {}), ("remove", {"pages": "2"}), ("extract", {"pages": "1"}), ("redact", {"words": "Alice"})):
            page = self.pdf(tool, path, **options)[0]
            self.assertEqual([k["uri"] for k in page.get_links()], ["https://example.com/"], tool)
            self.assertEqual("Alice" in page.get_text(), tool != "redact")


class Optimize(ToolCase):
    def test_compress(self):
        doc = pymupdf.open()
        doc.new_page().insert_image((50, 50, 300, 250), stream=picture("PNG", (2000, 1600)))
        path = self.dir / "big.pdf"
        doc.save(path)
        small = self.run_tool("compress", path, level="recommended")[0]
        self.assertLess(small.stat().st_size, path.stat().st_size / 4)
        self.assertEqual(self.run_tool("compress", small, level="light"), [])
        self.assertIn("already", self.job.notes[0])

    def test_compress_keeps_fax_scans_readable(self):
        for dpi, least in ((200, 200), (300, 300), (600, 280)):
            page = pymupdf.open(self.report(pages=1))[0].get_pixmap(dpi=dpi).pil_image().convert("1")
            page.save(self.dir / "scan.pdf", resolution=dpi)
            made = self.run_tool("compress", self.dir / "scan.pdf", level="strong") or [self.dir / "scan.pdf"]
            self.assertGreaterEqual(pymupdf.open(made[0])[0].get_images()[0][2] / 8.27, least - 2, dpi)

    @unittest.skipUnless(ocr_languages(), "no OCR languages")
    def test_ocr(self):
        doc = pymupdf.open()
        scan = pymupdf.open(self.report(pages=1))[0].get_pixmap(dpi=200)
        doc.new_page().insert_image((0, 0, 595, 842), pixmap=scan)
        path = self.dir / "scan.pdf"
        doc.save(path)
        page = self.pdf("ocr", path)[0]
        self.assertIn("banana", page.get_text())
        box = page.search_for("banana")[0]
        true = pymupdf.open(self.dir / "report.pdf")[0].search_for("banana")[0]
        self.assertLess(abs(box.x0 - true.x0) + abs(box.y1 - true.y1), 12)
        self.assertEqual(self.run_tool("ocr", self.report()), [])

    def test_repair(self):
        path = self.report()
        data = path.read_bytes()
        broken = self.dir / "broken.pdf"
        broken.write_bytes(data[:data.rfind(b"xref")] + b"junk")
        self.assertIn("Chapter 3", self.pdf("repair", broken)[2].get_text())
        broken.write_bytes(b"%PDF-1.7 nothing here")
        with self.assertRaises(ToolError):
            self.run_tool("repair", broken)

    def test_repair_names_lost_pages(self):
        self.addCleanup(pymupdf.TOOLS.mupdf_display_errors, pymupdf.TOOLS.mupdf_display_errors())
        pymupdf.TOOLS.mupdf_display_errors(False)
        path, locked, cut = self.report(pages=8), self.dir / "locked.pdf", self.dir / "cut.pdf"
        data = path.read_bytes()
        for end in (data.rfind(b"/Type/Page/") + 14, data.rfind(b"endobj", 0, data.rfind(b"/Type/Page/"))):   # inside an object, between two
            cut.write_bytes(data[:end])
            doc = self.pdf("repair", cut)
            found = [int(p.get_text().split()[1]) for p in doc]
            self.assertEqual(found, list(range(1, len(doc) + 1)))
            self.assertIn(f"{len(doc)} pages recovered, but these could not be read: {', '.join(map(str, range(len(doc) + 1, 9)))}", self.job.notes[0])
        pymupdf.open(path).save(locked, deflate=True, **AES)
        cut.write_bytes(locked.read_bytes()[:-400])
        with self.assertRaises(ToolError):   # the key is lost, so every page would be empty
            self.run_tool("repair", cut)

    def test_grayscale_and_flatten(self):
        page = self.pdf("grayscale", self.report())[0]
        pix = page.get_pixmap()
        colored = sum(max(pix.pixel(x, y)) - min(pix.pixel(x, y)) > 6 for x in range(60, 300, 3) for y in range(60, 460, 3))
        self.assertEqual(colored, 0)
        doc = pymupdf.open()
        page = doc.new_page(height=300)
        note, stamp = page.add_freetext_annot((50, 50, 200, 80), "Please check"), page.add_stamp_annot((50, 100, 250, 140), 0)
        doc.xref_set_key(note.xref, "C", "[1 1 0]")
        doc.xref_set_key(note.xref, "DA", "(/Helv 12 Tf 1 0 0 rg)")
        doc.update_stream(int(doc.xref_get_key(stamp.xref, "AP/N")[1].split()[0]), b"1 0 0 rg 0 0 100 20 re f 0 0 1 rg BT /Helv 9 Tf 2 5 Td (Invoice 118) Tj ET")
        doc.xref_set_key(stamp.xref, "C", "[1 0 0]")
        w = pymupdf.Widget()
        w.field_name, w.field_type, w.rect, w.field_value = "a", pymupdf.PDF_WIDGET_TYPE_TEXT, pymupdf.Rect(50, 200, 200, 230), "Asha"
        w.fill_color, w.text_color = (1, 1, 0), (0, 0, 1)
        page.add_widget(w)
        path = self.dir / "notes.pdf"
        doc.save(path)
        page = self.pdf("grayscale", path)[0]
        pix = page.get_pixmap().pil_image()
        self.assertTrue(all(max(c) - min(c) < 4 for _, c in pix.getcolors(10000)))
        self.assertIn("Invoice 118", page.get_text())
        self.assertEqual([w.field_value for w in page.widgets()], ["Asha"])
        # Nothing is ticked, or written in another way, by making it gray.
        doc = pymupdf.open()
        page = doc.new_page()
        field, one, two, amount, on, off, said = (doc.get_new_xref() for _ in range(7))
        for look, tick in ((on, "0 1 1 0 k 0 0 20 20 re f 0 g 5 5 10 10 re f"), (off, "1 0 0 rg 0 0 20 20 re f"), (said, "BT 0 0 1 rg /Helv 4 Tf 1 4 Td ($1,250.00) Tj ET")):
            doc.update_object(look, "<</Type/XObject/Subtype/Form/BBox[0 0 20 20]>>")
            doc.update_stream(look, tick.encode())
        box = "/Type/Annot/Subtype/Widget/MK<</BG[1 0 0]>>/F 4"
        doc.update_object(field, f"<</FT/Btn/Ff 49152/T(size)/V/One/Kids[{one} 0 R {two} 0 R]>>")
        doc.update_object(one, f"<<{box}/Parent {field} 0 R/Rect[100 700 120 720]/AS/One/AP<</N<</One {on} 0 R/Off {off} 0 R>>>>>>")
        doc.update_object(two, f"<<{box}/Parent {field} 0 R/Rect[200 700 220 720]/AS/Off/AP<</N<</Two {on} 0 R/Off {off} 0 R>>>>>>")
        doc.update_object(amount, f"<<{box}/FT/Tx/T(amount)/V(1250)/DA(/Helv 12 Tf 0 0 1 rg)/Rect[100 600 200 620]/AP<</N {said} 0 R>>>>")
        doc.xref_set_key(page.xref, "Annots", f"[{one} 0 R {two} 0 R {amount} 0 R]")
        doc.xref_set_key(doc.pdf_catalog(), "AcroForm", f"<</Fields[{field} 0 R {amount} 0 R]>>")
        doc.save(path)
        doc = self.pdf("grayscale", path)
        self.assertTrue(all(max(c) - min(c) < 4 for _, c in doc[0].get_pixmap().pil_image().getcolors(10000)))
        self.assertIn("$1,250.00", doc[0].get_text())
        ticked = [doc.xref_get_key(w.xref, "AS")[1] for w in doc[0].widgets()]
        self.assertEqual((ticked[:2], doc.xref_get_key(edit.refs(doc, next(doc[0].widgets()).xref, "Parent")[0], "V")[1]), (["/One", "/Off"], "/One"))
        doc = pymupdf.open()
        p = doc.new_page()
        p.add_highlight_annot((50, 50, 100, 70))
        w = pymupdf.Widget()
        w.field_name, w.field_type, w.rect, w.field_value = "a", pymupdf.PDF_WIDGET_TYPE_TEXT, pymupdf.Rect(50, 100, 200, 120), "filled in"
        p.add_widget(w)
        path = self.dir / "form.pdf"
        doc.save(path)
        p = self.pdf("flatten", path)[0]
        self.assertEqual((len(list(p.annots())), len(list(p.widgets()))), (0, 0))
        self.assertIn("filled in", p.get_text())


class Edit(ToolCase):
    def test_words_land_right_on_pages_from_browsers(self):
        """They leave their own scale on at the end of a page. Reading a scan has to cope with that, too."""
        doc = pymupdf.open()
        page = doc.new_page()
        page.insert_text((100, 300), "Printed words")
        page.set_cropbox((0, 50, 595, 800))
        read = page.get_textpage()   # as if it had been read off a picture
        doc.update_stream(page.get_contents()[0], b".24 0 0 -.24 0 842 cm")
        with mock.patch.object(pymupdf.Page, "get_textpage_ocr", lambda self, **how: read):
            self.assertEqual(ocr_page(page, "eng"), 2)
        path = self.dir / "web.pdf"
        doc.save(path)
        page = self.pdf("numbers", path, format="Page {n}", position="bottom left")[0]
        for spot, want in ((page.search_for("Page 1")[0], (28, 750 - 28)), (page.search_for("Printed words")[0], (100, 253))):
            self.assertLess(max(abs(spot.x0 - want[0]), abs(spot.y1 - want[1])), 4)

    def test_stamps_sit_right_on_turned_pages(self):
        for angle in ("90", "180", "270"):
            path = self.run_tool("rotate", self.report(), angle=angle)[0]
            page = self.pdf("numbers", path, format="Page {n} of {total}", position="bottom right")[0]
            spot = page.search_for("Page 1 of 3")[0]
            self.assertGreater(spot.y0, page.rect.height - 60)
            self.assertGreater(spot.x1, page.rect.width - 60)
            line = next(ln for b in page.get_text("dict")["blocks"] for ln in b.get("lines", [])
                        if "Page 1" in ln["spans"][0]["text"])
            self.assertAlmostEqual(line["dir"][0], 1, places=3)

    def test_straightening_keeps_the_look(self):
        for turn in (90, 180, 270):
            doc = pymupdf.open()
            page = doc.new_page()
            page.insert_text((72, 90), "Heading", fontsize=24)
            page.insert_text((72, 780), "cropped away", fontsize=24)
            page.add_highlight_annot(pymupdf.Rect(72, 70, 170, 96))
            page.add_freetext_annot(pymupdf.Rect(72, 150, 300, 200), "A note that is long enough", fontsize=14)
            page.add_text_annot(pymupdf.Point(300, 100), "sticky")
            page.insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(72, 70, 170, 96), "uri": "https://example.com/"})
            edit.add_field(page, "text", (72, 300, 300, 324))
            for field in page.widgets():
                field.field_value = "typed answer"
                field.update()
            page.set_cropbox(pymupdf.Rect(40, 50, 500, 700))
            page.set_rotation(turn)
            page = pymupdf.open("pdf", doc.tobytes())[0]
            look, link = page.get_pixmap(dpi=60), pymupdf.Rect(page.get_links()[0]["from"])
            upright(page)
            self.assertEqual(page.rotation, 0)
            self.assertLooksLike(page.get_pixmap(dpi=60), look)
            self.assertLess(max(abs(a - b) for a, b in zip(link, page.get_links()[0]["from"])), 0.1)
            for field in page.widgets():
                field.update()   # written again, as if someone had typed in it
            self.assertLooksLike(page.get_pixmap(dpi=60), look)

    def test_header(self):
        page = self.pdf("header", self.report(), head_left="{file}", foot_right="\u0939\u093f\u0928\u094d\u0926\u0940 {n}")[1]
        self.assertLess(page.search_for("report")[0].y1, 60)
        self.assertIn("2", page.get_text(clip=(300, 780, 595, 842)))

    def test_watermark_is_centred(self):
        for text in ("SECRET", "\u0c30\u0c39\u0c38\u0c4d\u0c2f\u0c02"):
            for angle in (0, 45, -30):
                with self.subTest(text=text, angle=angle):
                    doc = pymupdf.open()
                    doc.new_page()
                    path = self.dir / "empty.pdf"
                    doc.save(path)
                    pix = self.pdf("watermark", path, text=text, angle=angle, opacity=100)[0].get_pixmap()
                    ink = [(x, y) for x in range(0, pix.width, 3) for y in range(0, pix.height, 3) if pix.pixel(x, y)[1] < 200]
                    self.assertTrue(ink)
                    xs, ys = [p[0] for p in ink], [p[1] for p in ink]
                    self.assertLess(abs((min(xs) + max(xs)) / 2 - pix.width / 2), 30)
                    self.assertLess(abs((min(ys) + max(ys)) / 2 - pix.height / 2), 45)
                    self.assertGreater(max(xs) - min(xs), 200)
                    if angle:   # a positive slant rises to the right
                        left = [y for x, y in ink if x < pix.width / 2 - 60]
                        right = [y for x, y in ink if x > pix.width / 2 + 60]
                        self.assertEqual(sum(left) / len(left) > sum(right) / len(right), angle > 0)

    def test_picture_and_tiled_watermark(self):
        logo = self.dir / "logo.png"
        logo.write_bytes(picture())
        page = self.pdf("watermark", self.report(), kind="image", image=str(logo), position="tile", size=20)[0]
        self.assertGreater(len(page.get_image_rects(page.get_images()[-1][0])), 5)

    def test_crop(self):
        page = self.pdf("crop", self.report(), mode="auto")[0]
        self.assertLess(page.rect.width, 480)
        self.assertIn("banana", page.get_text())
        path = self.run_tool("rotate", self.report(), angle="90")[0]
        before = pymupdf.open(path)[0].rect
        page = self.pdf("crop", path, mode="margins", left=25.4, top=0, right=0, bottom=0)[0]
        self.assertAlmostEqual(before.width - page.rect.width, 72, delta=1)
        self.assertAlmostEqual(before.height, page.rect.height, delta=1)

    def test_details(self):
        doc = self.pdf("metadata", self.report(), title="New title", author="Me")
        self.assertEqual((doc.metadata["title"], doc.metadata["author"]), ("New title", "Me"))
        doc = self.pdf("metadata", self.job.results[0], subject="Plans", author=" ")
        self.assertEqual([doc.metadata[k] for k in ("title", "author", "subject")], ["New title", "", "Plans"])


class Security(ToolCase):
    def test_protect_and_unlock(self):
        path = self.report()
        with self.assertRaises(ToolError):
            self.run_tool("protect", path, password="a", again="b")
        with self.assertRaises(ToolError):
            self.run_tool("protect", path, password="a", again="a", no_copy=True)
        locked = self.run_tool("protect", path, password="a", again="a", no_copy=True, owner="o")[0]
        doc = pymupdf.open(locked)
        self.assertTrue(doc.needs_pass and doc.authenticate("a"))
        self.assertFalse(doc.permissions & pymupdf.PDF_PERM_COPY)
        self.assertTrue(doc.permissions & pymupdf.PDF_PERM_PRINT)
        doc = self.pdf("unlock", locked, passwords={str(locked): "a"})
        self.assertFalse(doc.needs_pass)
        self.assertTrue(doc.permissions & pymupdf.PDF_PERM_COPY)

    def test_redact_leaves_no_trace(self):
        results = self.run_tool("redact", self.report(), words="banana\nFruit")
        doc = pymupdf.open(results[0])
        self.assertFalse(any("banana" in p.get_text() for p in doc))
        everything = b"".join(doc.xref_stream(x) or b"" for x in range(1, doc.xref_length()) if doc.xref_is_stream(x))
        self.assertNotIn(b"banana", everything + results[0].read_bytes())
        self.assertNotIn("Fruit", doc.metadata["title"])
        self.assertIn("body text", doc[0].get_text())

    def test_redact_finds_words_beside_the_page(self):
        doc = pymupdf.open(self.report(pages=2))
        page = doc[0]
        page.insert_text((72, 800), "Banana at the bottom")
        page.add_text_annot((300, 300), "Ask about banana")
        page.add_highlight_annot(page.search_for("Important")).set_info(content="Banana")
        page.insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(300, 500, 400, 520), "uri": "https://example.com/banana"})
        for n, answer in enumerate(("Mr Banana", "Cherry")):
            field = pymupdf.Widget()
            field.field_name, field.field_type, field.field_value = f"f{n}", pymupdf.PDF_WIDGET_TYPE_TEXT, answer
            field.rect = pymupdf.Rect(300, 600 + 40 * n, 400, 620 + 40 * n)
            page.add_widget(field)
        doc.set_toc([[1, "Banana", 1], [1, "Cherry", 2]])
        doc.set_metadata({"title": "About Banana"})
        about = int(doc.xref_get_key(-1, "Info")[1].split()[0])
        doc.update_object(about, doc.xref_object(about).rstrip("> \n") + "/Customer#20name(Banana Ltd)>>")
        doc.embfile_add("list.txt", b"-")
        doc.add_ocg("Remarks", on=False)
        for p, turn in zip(doc, (90, 0)):
            p.set_cropbox((0, 0, 595, 750))
            p.set_rotation(turn)
        doc.save(self.dir / "fruit.pdf")
        doc = self.pdf("redact", self.dir / "fruit.pdf", words="banana")
        self.assertEqual([p.rect.br for p in doc], [(750, 595), (595, 750)])
        self.assertEqual([w.field_value for w in doc[0].widgets()], ["Cherry"])
        self.assertEqual([k["uri"] for k in doc[0].get_links()], ["https://example.com/"])
        self.assertEqual([title for _, title, _ in doc.get_toc()], ["\u2026", "Cherry"])
        self.assertEqual([note.endswith("not searched.") for note in self.job.notes], [True, True, False])
        everything = b"".join(doc.xref_object(x).encode() + (doc.xref_stream(x) or b"") for x in range(1, doc.xref_length()))
        self.assertNotIn(b"banana", everything.lower())

    def test_redact_leaves_tick_boxes(self):
        doc = pymupdf.open(self.report(pages=1))
        for n in (0, 1):
            edit.add_field(doc[0], "check", (300, 500 + 40 * n, 316, 516 + 40 * n))
        edit.fill(doc[0], next(doc[0].widgets()).xref, True)
        doc.save(self.dir / "ticks.pdf")
        doc = self.pdf("redact", self.dir / "ticks.pdf", words="banana\nyes\noff")   # as an empty and a ticked box say
        self.assertEqual([edit.ticked(doc, w.xref) for w in doc[0].widgets()], [True, False])

    def test_redact_spares_the_lines_around(self):
        doc = pymupdf.open()
        page = doc.new_page()
        for n, line in enumerate(("Bill to: Northwind", "Contact: Alice Example", "To pay: 14,250.00")):
            page.insert_text((72, 200 + 12 * n), line, fontsize=10)
        stamp = page.add_freetext_annot((300, 100, 400, 120), "Alice")
        doc.xref_set_key(page.add_text_annot((300, 100), "Alice?").xref, "IRT", f"{stamp.xref} 0 R")   # a reply, which goes with it
        doc.save(self.dir / "invoice.pdf")
        page = self.pdf("redact", self.dir / "invoice.pdf", words="alice example\nalice")[0]
        self.assertEqual(page.get_text().split(), "Bill to: Northwind Contact: To pay: 14,250.00".split())
        self.assertEqual(list(page.annots()), [])

    def test_clean(self):
        results = self.run_tool("clean", self.report())
        self.assertNotIn(b"Private", results[0].read_bytes())
        doc = pymupdf.open(results[0])
        self.assertFalse(doc.metadata["author"])
        self.assertIn("banana", doc[0].get_text())
        self.assertTrue(doc[0].get_links())
        about, photo, path = Image.Exif(), self.dir / "photo.jpg", self.dir / "photo.pdf"
        about[0x010F] = "Zebraphone"
        Image.effect_noise((300, 200), 60).convert("RGB").save(photo, exif=about, comment=b"by Zebra")
        doc = pymupdf.open()
        page = doc.new_page()
        page.insert_image((50, 50, 350, 250), filename=photo)
        page.add_text_annot((400, 100), "please check").set_info(title="Zebra")
        page.add_file_annot((400, 200), b"secret", "Zebra.txt")
        for key, value in (("PieceInfo", "<</App<</Private(Zebra)>>>>"), ("AF", "[<</Type/Filespec/F(Zebra.xml)>>]"), ("OpenAction", "<</S/JavaScript/JS(Zebra)>>")):
            doc.xref_set_key(doc.pdf_catalog(), key, value)
        doc.save(path)
        self.assertIn(b"Zebraphone", path.read_bytes())
        doc = self.pdf("clean", path)
        self.assertFalse(re.search(b"Zebra|" + b"Zebra".hex().encode(), self.job.results[0].read_bytes(), re.I))
        self.assertEqual([a.info["content"] for a in doc[0].annots()], ["please check"])
        self.assertEqual(Image.open(BytesIO(doc.extract_image(doc[0].get_images()[0][0])["image"])).tobytes(), Image.open(photo).tobytes())

    def test_compare(self):
        a, b = self.report("a.pdf"), self.dir / "b.pdf"
        doc = pymupdf.open(a)
        doc[1].add_redact_annot(doc[1].search_for("banana")[0], text="cherry", fontsize=9)
        doc[1].apply_redactions()
        doc.save(b)
        out = self.pdf("compare", a, b)
        self.assertEqual(len(out), 3)
        self.assertIn("1 difference found", self.job.notes[0])
        tint = [d for d in out[1].get_drawings() if d["fill_opacity"] and d["fill_opacity"] < 0.5]
        self.assertEqual(len(tint), 2)


class Worker(ToolCase):
    def call(self, **request):
        done = subprocess.run([sys.executable, "-m", "core.worker"], input=json.dumps(request) + "\n", text=True,
                              capture_output=True, cwd=Path(__file__).parent.parent)
        return json.loads(done.stdout.strip().split("\n")[-1])

    def test_messages(self):
        path = str(self.report())
        got = self.call(tool="rotate", files=[path], options={}, folder=str(self.dir))
        self.assertEqual(len(got["results"]), 1)
        self.assertIn("error", self.call(tool="remove", files=[path], options={"pages": "99"}))
        locked = str(self.report("locked.pdf", **AES))
        self.assertEqual(self.call(tool="rotate", files=[locked], options={})["password"], locked)
        self.assertTrue(self.call(tool="rotate", files=[locked], options={}, passwords={locked: "x"})["wrong"])
        self.assertIn("error", self.call(tool="rotate", files=["/nowhere.pdf"], options={}))
        shut = self.report("shut.pdf")
        shut.chmod(0)
        if not os.access(shut, os.R_OK):   # an administrator can read everything
            got = self.call(tool="rotate", files=[path, str(shut)], options={})
            self.assertEqual((got["error"], len(got["results"])), ("No permission to read shut.pdf.", 1))


if __name__ == "__main__":
    unittest.main()
