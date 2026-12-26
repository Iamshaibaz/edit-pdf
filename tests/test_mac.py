"""What only a Mac does: its own font search and PDF/A."""
import unittest
from pathlib import Path

import pymupdf

from core import edit
from core.system import MAC

from .helpers import ToolCase, picture


@unittest.skipUnless(MAC, "uses parts of macOS")
class Mac(ToolCase):
    def test_find_font(self):
        from core.mac import find_font
        for style, want in (((False, False), "ArialMT"), ((True, False), "Arial-BoldMT"), ((True, True), "Arial-BoldItalicMT")):
            file, name = find_font("Arial", *style)
            self.assertEqual(name, want)
            self.assertTrue(Path(file).exists())
        self.assertIsNone(find_font("No Such Family"))

    def test_pdfa_keeps_everything(self):
        doc = pymupdf.open()
        for n in range(1, 5):
            page = doc.new_page()
            page.insert_text((72, 90), f"Chapter {n}", fontsize=24)
            page.insert_image((72, 360, 222, 460), stream=picture())
            page.draw_rect((300, 300, 400, 400), fill=(1, 0, 0), fill_opacity=0.4)
        doc[0].insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(72, 170, 140, 184), "uri": "https://example.com/"})
        doc[1].insert_link({"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(72, 200, 140, 214), "page": 3, "to": pymupdf.Point(72, 300)})
        edit.add_field(doc[0], "text", (72, 500, 300, 520))
        for field in doc[0].widgets():
            field.field_value = "typed answer"
            field.update()
        doc[1].set_rotation(90)
        doc[2].set_cropbox(pymupdf.Rect(50, 60, 500, 700))
        toc = [[1, "One", 1], [2, "One a", 2], [3, "deep", 2], [1, "Two", 3], [2, "Two a", 4]]
        doc.set_toc(toc)
        doc.set_metadata({"title": "Fr\u00fcchte", "author": "Someone"})
        path = self.dir / "tricky.pdf"
        doc.save(path)
        source, made = pymupdf.open(path), self.pdf("pdfa", path)
        self.assertRegex(made.get_xml_metadata(), "pdfaid:part.*2")
        self.assertEqual((made.metadata["title"], made.metadata["author"], made.get_toc()), ("Fr\u00fcchte", "Someone", toc))
        self.assertIn("typed answer", made[0].get_text())
        for a, b in zip(source, made):
            self.assertLooksLike(*(p.get_pixmap(dpi=40, colorspace="gray") for p in (a, b)), far=0.5)
        web, jump = made[0].get_links()[0], made[1].get_links()[0]
        self.assertEqual((web["uri"], [round(v) for v in web["from"]]), ("https://example.com/", [72, 170, 140, 184]))
        self.assertEqual((jump["page"], round(jump["to"].y)), (3, 300))
        for link in (web, jump):
            self.assertEqual(made.xref_get_key(link["xref"], "F"), ("int", "4"))   # the standard asks for it
