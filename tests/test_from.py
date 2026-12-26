import io
import re
import unittest
import zipfile
from xml.dom.minidom import parseString

import pymupdf
from PIL import Image

from core.job import ToolError

from .helpers import ToolCase, picture


def grid(page, x, y, rows, wide=120, high=14):
    """A table with lines around its cells."""
    for r, row in enumerate(rows):
        for c, cell in enumerate(row):
            page.draw_rect((x + c * wide, y + r * high, x + (c + 1) * wide, y + (r + 1) * high))
            page.insert_text((x + c * wide + 5, y + (r + 1) * high - 3), cell)


def script(page, x, y, text, way="ltr"):
    page.insert_htmlbox((x, y, x + 300, y + 30), f'<p dir="{way}">{text}</p>')


class FromPdf(ToolCase):
    def one(self, tool, **options):
        results = self.run_tool(tool, self.report(), **options)
        self.assertEqual(len(results), 1)
        return results[0]

    def convert(self, doc, *tools):
        """The file each tool makes of a new PDF."""
        path = self.dir / "in.pdf"
        doc.save(path)
        for tool in tools:
            yield self.run_tool(tool, path)[0]

    def test_word(self):
        import docx
        doc = docx.Document(self.one("pdf-word"))
        paras = [p for p in doc.paragraphs if p.text.strip()]
        self.assertEqual((paras[0].text, paras[0].style.name), ("Chapter 1", "Heading 1"))
        body = next(p for p in paras if "banana" in p.text)
        self.assertIn("The line goes on over a second line.", body.text)   # two printed lines, one paragraph
        self.assertTrue(next(r for p in paras for r in p.runs + [r for h in p.hyperlinks for r in h.runs] if r.text == "Important").bold)
        self.assertEqual([[c.text for c in r.cells] for r in doc.tables[0].rows], [["Item", "Price"], ["Tea", "1,250"], ["Code", "007"]])
        self.assertAlmostEqual(doc.tables[0].columns[0].cells[0].width.pt, 120, delta=6)
        self.assertEqual((len(doc.tables), len(doc.inline_shapes), len(doc.sections)), (3, 3, 3))
        self.assertIn("https://example.com/", [r.target_ref for r in doc.part.rels.values()])

    def test_other_word_formats(self):
        for kind, start in (("odt", b"PK"), ("rtf", b"{\\rtf"), ("doc", b"\xd0\xcf\x11\xe0")):
            self.assertTrue(self.one("pdf-word", format=kind).read_bytes().startswith(start), kind)

    def test_powerpoint(self):
        import pptx
        deck = pptx.Presentation(self.one("pdf-ppt"))
        self.assertEqual(len(deck.slides), 3)
        texts = [s.text_frame.text for s in deck.slides[1].shapes if s.has_text_frame]
        self.assertIn("Chapter 2", texts)
        back = next(s for s in deck.slides[1].shapes if s.shape_type == 13)
        im = Image.open(io.BytesIO(back.image.blob)).convert("L")
        # The words must not also be painted into the backdrop.
        self.assertGreater(min(im.crop((140, 130, 700, 200)).tobytes()), 250)
        self.assertLess(min(im.tobytes()), 100)

    def test_excel_and_csv(self):
        import openpyxl
        sheet = openpyxl.load_workbook(self.one("pdf-excel")).worksheets[0]
        self.assertEqual([[c.value for c in r] for r in sheet.rows], [["Item", "Price"], ["Tea", 1250], ["Code", "007"]])
        self.assertIn('Tea,"1,250"', self.one("pdf-csv").read_text("utf-8-sig"))

    def test_table_without_lines(self):
        doc = pymupdf.open()
        p = doc.new_page()
        for r, row in enumerate([("Name", "Qty", "Rate"), ("Green tea leaf", "2", "50.5"), ("Milk", "10", "=1+1")]):
            for x, cell in zip((72, 250, 350), row):
                p.insert_text((x, 100 + r * 18), cell)
        path = self.dir / "plain.pdf"
        doc.save(path)
        import openpyxl
        sheet = openpyxl.load_workbook(self.run_tool("pdf-excel", path)[0]).worksheets[0]
        self.assertEqual([[c.value for c in r] for r in sheet.rows], [["Name", "Qty", "Rate"], ["Green tea leaf", 2, 50.5], ["Milk", 10, "=1+1"]])
        self.assertEqual(sheet["C3"].data_type, "s")

    def test_words_and_pictures_at_a_table(self):
        import docx
        doc = pymupdf.open()
        p = doc.new_page()
        p.insert_text((77, 97), "Order from May")
        grid(p, 72, 100, [("Item", "Price"), ("Tea <green>", "a*b_c"), ("Milk", "4.00")])
        p.insert_text((77, 153), "Total due: 9.00")
        p.insert_text((77, 167), "Pay to account 12-34")
        p.insert_image((250, 114, 275, 128), stream=picture())
        word, md, page = self.convert(doc, "pdf-word", "pdf-md", "pdf-html")
        word = docx.Document(word)
        self.assertEqual([p.text for p in word.paragraphs if p.text], ["Order from May", "Total due: 9.00", "Pay to account 12-34"])
        self.assertEqual((len(word.tables[0].rows), len(word.inline_shapes)), (3, 1))
        self.assertIn(r"| Tea \<green\> | a\*b\_c |", md.read_text())
        for text in (md.read_text(), page.read_text()):
            for words in ("Order from May", "Total due", "Pay to account", "Milk"):
                self.assertEqual(text.count(words), 1, words)

    def test_decimal_commas_stay_as_written(self):
        import openpyxl
        for rows, want in (([("Tee", "12,50"), ("Tisch", "1.250"), ("Kisten", "1250")], ["12,50", "1.250", 1250]),
                           ([("Tea", "12.50"), ("Desk", "12,50,000"), ("List", "10,11,12")], [12.5, 1250000, "10,11,12"]),
                           ([("1.", "1.1"), ("2.", "1.2"), ("Tee", "12,50"), ("Tisch", "1.250")], [1.1, 1.2, "12,50", "1.250"]),
                           ([("Tisch", "1.250.000"), ("Stuhl", "1.250")], ["1.250.000", "1.250"])):
            doc = pymupdf.open()
            grid(doc.new_page(), 72, 100, rows)
            sheet = openpyxl.load_workbook(next(self.convert(doc, "pdf-excel"))).worksheets[0]
            self.assertEqual([row[1].value for row in sheet.rows], want)

    def test_other_scripts(self):
        import openpyxl
        doc = pymupdf.open()
        p = doc.new_page()
        grid(p, 60, 200, [("", "1"), ("", "2")], wide=200, high=30)
        for y, text in ((50, "कृपया सोमवार से पहले"), (80, "กรุณาชำระเงิน"), (110, "براہ کرم رقم ادا کریں"), (203, "נא לשלם"), (233, "सोमवार से")):
            script(p, 66, y, text)
        x = 60
        for text in ("2027", "בינואר", "31", "עד", "תשלום"):   # one line, as browsers write it
            script(p, x, 140, text)
            x = max(w[2] for w in p.get_text("words") if 135 < w[1] < 170) + 5
        text, book = self.convert(doc, "pdf-text", "pdf-excel")
        for want in ("कृपया सोमवार से पहले", "กรุณาชําระเงิน", "براہ کرم رقم ادا کریں", "תשלום עד 31 בינואר 2027"):
            self.assertIn(want, text.read_text())
        self.assertEqual([[c.value for c in r] for r in openpyxl.load_workbook(book).worksheets[0].rows], [["נא לשלם", 1], ["सोमवार से", 2]])

    def test_numbers_and_foreign_words_between_other_scripts(self):
        from core.flow import _reading_order, plain_text, table_rows
        doc = pymupdf.open()
        p = doc.new_page()
        grid(p, 60, 200, [("", ""), ("", "")], wide=200, high=30)
        for x, y, text in ((66, 203, "٢٤/١٢/٢٠٢٦"), (266, 203, "شاي"), (66, 233, "١٢٫٥٠"), (266, 233, "ورق")):
            script(p, x, y, text)
        self.assertEqual([table_rows(p)[0][1][0], table_rows(p)[0][0][0]], ["١٢٫٥٠", "٢٤/١٢/٢٠٢٦"])
        for way, around, line in (("rtl", "שלום לכולם וברוכים הבאים", "קובץ report-2026.pdf נשלח"),
                                  ("ltr", "An ordinary letter in English", "The word שלום means peace")):
            p = doc.new_page()
            script(p, 60, 50, around, way)
            script(p, 60, 90, line, way)
            self.assertIn(line, plain_text(p))
        letters, x = [], 0   # one line as browsers write it, where the full stop stands to the left of the year
        for word in (".", "2027", " ", "ינואר", " ", "31", " ", "Tea Ltd", " ", "עד", " ", ":", "תשלום"):
            spots = range(x, x + 6 * len(word), 6)
            letters += [{"c": c, "bbox": (at, 0, at + 6, 10)} for c, at in zip(word, spots if word < "\u0590" else spots[::-1])]
            x += 6 * len(word)
        spans = _reading_order([{"text": "".join(c["c"] for c in letters), "chars": letters, "size": 10}], True)
        self.assertEqual("".join(s["text"] for s in spans), "תשלום: עד Tea Ltd 31 ינואר 2027.")

    def test_two_columns(self):
        doc = pymupdf.open()
        p = doc.new_page()
        for y, text in ((60, "A study of tea drinking in small towns of the north"), (90, "Ann Example, Bob Sample and Carl Test, University")):
            p.insert_textbox((60, y, 535, y + 25), text, align=1, fontsize=14)
        for n in range(8):
            x, y = 60 + n // 4 * 245, 130 + n % 4 * 80
            p.insert_textbox((x, y, x + 230, y + 70), f"[{n}] " + "ordinary words that fill the narrow column " * 4)
        for made in self.convert(doc, "pdf-text", "pdf-md"):
            self.assertEqual(re.findall(r"\[(\d)", made.read_text().replace("\\", "")), list("01234567"), made)

    def test_text_of_pages_on_their_side(self):
        doc, words = pymupdf.open(), "tea and sugar are on the table in the kitchen of the old house. " * 6
        doc.new_page().insert_textbox((60, 60, 160, 700), words, rotate=90)
        for turn in (90, 180):
            page = doc.new_page()
            page.insert_textbox((60, 60, 535, 200), words)
            page.set_rotation(turn)
        text = next(self.convert(doc, "pdf-text")).read_text()
        self.assertEqual(" ".join(text.split()), " ".join((words * 3).split()))

    def test_ticks(self):
        doc = pymupdf.open()
        p = doc.new_page()
        p.insert_text((60, 112), "I agree")
        box = pymupdf.Widget()
        box.field_type, box.field_name, box.rect, box.field_value = pymupdf.PDF_WIDGET_TYPE_CHECKBOX, "agree", pymupdf.Rect(150, 100, 166, 116), True
        p.add_widget(box)
        text, table = (path.read_text("utf-8-sig") for path in self.convert(doc, "pdf-text", "pdf-csv"))
        self.assertEqual((text.split(), table.split("\n")[0]), (["I", "agree", "\u2713"], "I agree,\u2713"))
        doc = pymupdf.open()   # the dot of a chosen button must not turn into a cross
        doc.new_page().insert_text((60, 112), "l 8", fontname="zadb")
        self.assertEqual([path.read_text("utf-8-sig").strip() for path in self.convert(doc, "pdf-text", "pdf-csv")], ["\u25cf \u2718"] * 2)

    def test_answers_and_text_on_the_right(self):
        import docx
        doc = pymupdf.open()
        p = doc.new_page()
        for x, name, value in ((60, "Name", "Anna Example"), (300, "City", "Berlin")):
            p.insert_text((x, 115), name)
            box = pymupdf.Widget()   # its words stand a little higher than the question
            box.field_type, box.field_name, box.rect, box.field_value = pymupdf.PDF_WIDGET_TYPE_TEXT, name, pymupdf.Rect(x + 60, 100, x + 200, 122), value
            box.text_fontsize = 11
            p.add_widget(box)
        p.insert_textbox((330, 200, 535, 400), "The words beside a picture start below each other on the left. " * 5)
        paras = docx.Document(next(self.convert(doc, "pdf-word"))).paragraphs
        self.assertEqual(next(p.text for p in paras if p.text), "Name\tAnna Example\tCity\tBerlin")
        self.assertNotEqual(next(p for p in paras if "picture" in p.text).alignment, 2)

    def test_pictures_look_as_on_the_page(self):
        from core.flow import Para, Picture, read_page
        im = Image.new("RGBA", (120, 60), (0, 0, 255, 0))
        im.paste((255, 0, 0, 255), (0, 0, 60, 60))
        logo = io.BytesIO()
        im.save(logo, "PNG")
        doc = pymupdf.open()
        p = doc.new_page()
        p.insert_image((100, 100, 160, 220), stream=logo.getvalue(), rotate=90)
        p.draw_rect((60, 300, 400, 340), fill=(0, 0, 0.5))
        p.insert_text((70, 325), "White on blue", color=(1, 1, 1))
        for x, high in ((100, 40), (140, 70), (180, 55)):   # a chart
            p.draw_rect((x, 500 - high, x + 30, 500), color=None, fill=(0, 0.5, 0))
        p.draw_line((95, 500), (230, 500))
        p.draw_rect((300, 420, 400, 500), radius=0.1)   # just a frame
        p.set_rotation(90)
        shown = p.get_pixmap(dpi=72)
        items = read_page(p)
        self.assertEqual([r.color for i in items if isinstance(i, Para) for r in i.runs], [0])
        pictures = [i for i in items if isinstance(i, Picture)]
        self.assertEqual(len(pictures), 2)
        for i in pictures:
            got = Image.open(io.BytesIO(i.data)).convert("RGBA")
            got = Image.alpha_composite(Image.new("RGBA", got.size, "white"), got).convert("RGB").resize((round(i.box.width), round(i.box.height)))
            want = Image.frombytes("RGB", (shown.width, shown.height), shown.samples).crop([round(v) for v in i.box])
            for spot in ((0.2, 0.2), (0.8, 0.2), (0.2, 0.8), (0.8, 0.8)):
                x, y = round(got.width * spot[0]), round(got.height * spot[1])
                self.assertLess(max(abs(a - b) for a, b in zip(got.getpixel((x, y)), want.getpixel((x, y)))), 60, (i.box, spot))
        p = doc.new_page()   # the border of a certificate
        p.draw_rect((40, 40, 555, 800))
        for spot in ((40, 40), (555, 40), (40, 800), (555, 800)):
            p.draw_circle(spot, 15, fill=(0.7, 0.5, 0))
        p.insert_text((150, 300), "Certificate")
        self.assertEqual([type(i) for i in read_page(p)], [Para])

    def test_scan_that_only_stores_its_ink(self):
        from core.flow import Picture, read_page
        doc = pymupdf.open()
        p = doc.new_page()
        p.insert_image((100, 100, 200, 200), stream=picture())
        doc.update_object(p.get_images()[0][0], "<</Type/XObject/Subtype/Image/Width 8/Height 8/BitsPerComponent 1/ImageMask true>>")
        doc.update_stream(p.get_images()[0][0], b"\0" * 4 + b"\xff" * 4)   # ink in the upper half
        scan = next(i for i in read_page(pymupdf.open("pdf", doc.tobytes())[0]) if isinstance(i, Picture))
        im = Image.open(io.BytesIO(scan.data)).convert("RGBA")
        self.assertEqual((im.getpixel((4, 1)), im.getpixel((4, 6))[3]), ((0, 0, 0, 255), 0))

    def test_photos_without_the_usual_start(self):
        import docx
        photo = picture("JPEG")
        photo = photo[:2] + photo[4 + int.from_bytes(photo[4:6], "big"):]   # as many scanners write them
        doc = pymupdf.open()
        p = doc.new_page()
        p.insert_text((72, 60), "Offer with a photo")
        p.insert_image((72, 100, 222, 200), stream=photo)
        self.assertEqual(len(docx.Document(next(self.convert(doc, "pdf-word"))).inline_shapes), 1)

    def test_slides_show_words_once(self):
        import pptx
        doc = pymupdf.open()
        p = doc.new_page()
        p.insert_text((72, 100), "Read by OCR", render_mode=3)
        p.insert_text((60, 400), "Visitors per month", rotate=90)
        field = pymupdf.Widget()
        field.field_type, field.field_name, field.rect = pymupdf.PDF_WIDGET_TYPE_TEXT, "name", pymupdf.Rect(200, 200, 400, 230)
        field.field_value = "Ann Example"
        p.add_widget(field)
        shapes = {s.text_frame.text if s.has_text_frame else "": s
                  for s in pptx.Presentation(next(self.convert(doc, "pdf-ppt"))).slides[0].shapes}
        self.assertEqual(set(shapes) - {""}, {"Read by OCR", "Visitors per month", "Ann Example"})
        self.assertEqual([s._element.xml.count('<a:alpha val="0"/>') for t, s in sorted(shapes.items()) if t], [0, 1, 0])
        label = shapes["Visitors per month"]
        self.assertEqual((label.rotation, label.width > label.height), (270, True))
        self.assertNotIn("", shapes)   # nothing is left for the backdrop

    def test_images(self):
        path = self.report()
        for kind in ("jpg", "png", "webp", "bmp", "gif"):
            got = self.run_tool("pdf-img", path, format=kind, dpi="96")
            self.assertEqual(len(got), 3, kind)
            self.assertEqual(Image.open(got[0]).size[0], 794, kind)
        self.assertEqual(Image.open(self.run_tool("pdf-img", path, format="tiff")[0]).n_frames, 3)
        self.assertIn("<svg", self.run_tool("pdf-img", path, format="svg", pages="2")[0].read_text())
        self.assertEqual(len(self.run_tool("pdf-pics", path)), 3 if len({p.read_bytes() for p in self.job.results}) > 1 else 1)

    def test_text_formats(self):
        self.assertIn("banana", self.one("pdf-text").read_text())
        md = self.one("pdf-md").read_text()
        for want in ("# Chapter 1", "- first point", "| Tea | 1,250 |", "[**Important**](https://example.com/)"):
            self.assertIn(want, md)
        page = self.one("pdf-html").read_text()
        for want in ("<h1>", "<td>Tea</td>", "data:image/", 'href="https://example.com/"'):
            self.assertIn(want, page)

    def test_epub_opens(self):
        path = self.one("pdf-epub")
        with zipfile.ZipFile(path) as z:
            self.assertEqual(z.namelist()[0], "mimetype")
            for n in z.namelist():
                if n.endswith((".xhtml", ".opf", ".xml")):
                    parseString(z.read(n))
        book = pymupdf.open(path)
        self.assertIn("banana", "".join(p.get_text() for p in book))
        self.assertEqual([t[1] for t in book.get_toc()], ["Chapter 1", "Chapter 2", "Chapter 3"])

    def test_pdfa(self):
        doc = pymupdf.open(self.one("pdfa"))
        self.assertIn("<pdfaid:part>2", doc.get_xml_metadata().replace("pdfaid:part='2'", "<pdfaid:part>2"))
        self.assertIn("OutputIntents", doc.xref_object(doc.pdf_catalog()))
        self.assertIn("banana", doc[0].get_text())

    def test_scans_get_a_clear_message(self):
        doc = pymupdf.open()
        doc.new_page().draw_rect((10, 10, 90, 90))
        path = self.dir / "scan.pdf"
        doc.save(path)
        for tool in ("pdf-word", "pdf-excel", "pdf-text", "pdf-md", "pdf-epub"):
            with self.assertRaisesRegex(ToolError, "OCR"):
                self.run_tool(tool, path)


if __name__ == "__main__":
    unittest.main()
