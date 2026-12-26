"""Run with: .venv/bin/python -m unittest"""
import subprocess
import unittest

import pymupdf

from core import draw
from core import textedit as te
from core.edit import whiteout
from core.fonts import FAMILIES
from core.upright import upright


def make(draw, rotation=0):
    doc = pymupdf.open()
    page = doc.new_page()
    draw(page)
    page.set_rotation(rotation)
    return doc.tobytes()


def edit(data, old, new):
    lines = te.page_lines(pymupdf.open("pdf", data)[0])
    line = next(ln for ln in lines if old in ln.text)
    res = te.replace_line(data, 0, line, line.text.replace(old, new))
    # Reopen from bytes: what matters is what lands in the saved file.
    return pymupdf.open("pdf", res.doc.tobytes(garbage=3, deflate=True))[0], res


def find(page, text):
    return next(ln for ln in te.page_lines(page) if text in ln.text)


class EditText(unittest.TestCase):
    def test_replaces_text_and_keeps_look(self):
        data = make(lambda p: p.insert_text((72, 100), "Total 2023 due", fontsize=17, color=(1, 0, 0)))
        page, res = edit(data, "2023", "April")
        self.assertEqual(page.get_text().strip(), "Total April due")
        ln = find(page, "April")
        self.assertEqual({(round(c.style.size), c.style.color) for c in ln.chars}, {(17, 0xFF0000)})
        self.assertAlmostEqual(ln.origin.y, 100, places=1)
        self.assertEqual((res.scale, res.substitutes), (1, []))

    def test_old_words_are_gone_from_file(self):
        page, _ = edit(make(lambda p: p.insert_text((72, 100), "secret plan")), "secret", "public")
        self.assertFalse(page.search_for("secret"))

    def test_tight_lines_images_and_boxes_survive(self):
        def draw(p):
            p.draw_rect((60, 80, 400, 130), fill=(0.8, 0.9, 1))
            for i, t in enumerate(["line above", "edit me here", "line below"]):
                p.insert_text((72, 95 + i * 11), t, fontsize=12)
        page, _ = edit(make(draw), "me", "this")
        self.assertEqual([ln.text for ln in sorted(te.page_lines(page), key=lambda n: n.origin.y)], ["line above", "edit this here", "line below"])
        self.assertEqual(len(page.get_drawings()), 1)
        self.assertLess(page.get_pixmap().pixel(350, 105)[0], 210)   # not painted white

    def test_link_survives(self):
        def draw(p):
            p.insert_text((72, 100), "mail me@old.com now")
            p.insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(95, 90, 160, 103), "uri": "https://a.b"})
        page, _ = edit(make(draw), "old", "new")
        self.assertEqual([k["uri"] for k in page.get_links()], ["https://a.b"])

    def test_longer_text_shrinks_and_stays_off_neighbour(self):
        for turn in (0, 90, 180, 270):   # as on pages that are stored lying on their side
            with self.subTest(text=turn):
                def draw(p):
                    p.insert_text((300, 400), "Name", rotate=turn)
                    p.insert_text(pymupdf.Point(58, 0) * pymupdf.Matrix(-turn) + (300, 400), "Value", rotate=turn)
                page, res = edit(make(draw), "Name", "Name of customer")
                self.assertTrue(0.5 < res.scale < 1)
                self.assertLess(find(page, "customer").end, 58)
                with self.assertRaises(te.EditError):
                    edit(make(draw), "Name", "Name " * 20)

    def test_mixed_styles_keep_their_own(self):
        def draw(p):
            p.insert_text((72, 100), "Skills: ", fontname="hebo")
            p.insert_text((72 + pymupdf.get_text_length("Skills: ", "hebo"), 100), "Java and SQL")
        page, _ = edit(make(draw), "Java", "Python")
        fonts = {c.style.font for c in find(page, "Python").chars if c.c in "Python"}
        ln = find(page, "Python")
        self.assertEqual(ln.text, "Skills: Python and SQL")
        self.assertIn("Bold", ln.chars[0].style.font)
        self.assertNotIn("Bold", ln.chars[9].style.font, fonts)

    def test_edited_line_can_be_edited_again(self):
        def draw(p):
            for i, t in enumerate(["above", "one two three four", "below"]):
                p.insert_text((72, 100 + i * 14), t)
        page, _ = edit(make(draw), "two", "2222")
        page, _ = edit(page.parent.tobytes(), "2222 three", "2 3")
        self.assertEqual(find(page, "one").text, "one 2 3 four")

    def test_whole_words_stay_findable(self):
        def draw(p):
            p.insert_text((72, 80), "above")
            p.insert_text((72, 100), "Chapter one of the book")
            p.insert_text((72, 120), "below")
        page, _ = edit(make(draw), "Chapter one", "Clicked away")
        self.assertIn("Clicked away of the book", page.get_text())

    def test_delete_line(self):
        page, _ = edit(make(lambda p: p.insert_text((72, 100), "remove")), "remove", "")
        self.assertEqual(page.get_text().strip(), "")

    def test_rotated_page_and_sideways_text(self):
        for rot in (0, 90, 180, 270):
            for turn, d in ((0, (1, 0)), (90, (0, -1)), (270, (0, 1))):
                with self.subTest(page=rot, text=turn):
                    data = make(lambda p: p.insert_text((200, 300), "turn around", rotate=turn), rot)
                    page, _ = edit(data, "around", "back")
                    ln = find(page, "turn back")
                    self.assertAlmostEqual(ln.dir[0], d[0], places=3)
                    self.assertAlmostEqual(ln.dir[1], d[1], places=3)
                    self.assertLess(abs(ln.origin - pymupdf.Point(200, 300)), 0.5)

    def test_words_stay_in_place_on_pages_with_other_boxes(self):
        for box, unit in (("[50 142 500 592]", 1), ("[-20 -20 615 900]", 1), ("[50 142 500 592]", 2)):
            for rot in (0, 90):
                with self.subTest(crop=box, unit=unit, turned=rot):
                    doc = pymupdf.open("pdf", make(lambda p: p.insert_text((200, 400), "Total 2023 due"), rot))
                    doc.xref_set_key(doc[0].xref, "MediaBox", "[4.09739 -10.29 599.2506 831.6834]")
                    doc.xref_set_key(doc[0].xref, "CropBox", box)
                    doc.xref_set_key(doc[0].xref, "UserUnit", str(unit))
                    data = pymupdf.open("pdf", doc.tobytes()).tobytes()
                    old = find(pymupdf.open("pdf", data)[0], "2023")
                    page, _ = edit(data, "2023", "April")
                    new = find(page, "April")
                    self.assertLess(abs(new.origin - old.origin), 0.5)
                    self.assertAlmostEqual(new.chars[0].style.size, old.chars[0].style.size, places=1)
                    draw.text_at(upright(page), (150, 300), "Added")
                    self.assertLess(abs(find(page, "Added").origin - (150, 300)), 0.5)
                    whiteout(page, (80, 100, 200, 120))
                    self.assertEqual([round(v) for v in page.get_drawings()[-1]["rect"]], [80, 100, 200, 120])

    def test_cut_down_font(self):
        path = subprocess.run(["fc-match", "-f", "%{file}", "Carlito"], capture_output=True, text=True).stdout
        if "Carlito" not in path:
            self.skipTest("Carlito not installed")

        def draw(p):
            p.insert_text((72, 100), "Senior Tester role", fontname="F1", fontfile=path)
        doc = pymupdf.open("pdf", make(draw))
        doc.subset_fonts()
        data = doc.tobytes(garbage=3)
        page, res = edit(data, "Tester", "Sorter")    # every letter is in the cut-down font
        self.assertEqual((page.get_text().strip(), res.substitutes), ("Senior Sorter role", []))
        page, res = edit(data, "Tester", "QA Wizard")  # these are not
        self.assertEqual(page.get_text().strip(), "Senior QA Wizard role")
        self.assertTrue(res.substitutes)
        again, _ = edit(page.parent.tobytes(), "Wizard", "Jumper")
        self.assertEqual(again.get_text().strip(), "Senior QA Jumper role")

    def test_similar_font_has_the_same_kind_of_letters(self):
        for kind, names in (("Serif", "TimesNewRomanPSMT Georgia-Bold ABCDEF+Times-Roman BookAntiqua CenturySchL-Roma NotoSerif-Regular CMR10 STSong-Light"),
                            ("Sans", "Helvetica-Bold HelveticaNeueLTStd-Roman ABCDEF+Avenir-Book CenturyGothic MicrosoftSansSerif Verdana CMSS10")):
            for name in names.split():
                self.assertEqual(te.generic_of(te.Style(name, 12, 0, 255, te.SERIF)), FAMILIES[kind], name)

    def test_joined_letters_do_not_overlap(self):
        def draw(p):
            w = pymupdf.TextWriter(p.rect)
            w.append((72, 100), "old \ufb01le \ufb01nder", font=pymupdf.Font("tiro"))
            w.write_text(p)
        data = make(draw)
        before = te.page_lines(pymupdf.open("pdf", data)[0])[0]
        self.assertTrue(any(c.width == 0 for c in before.chars), "sample has no joined letters")
        page, _ = edit(data, "old", "brand new")
        chars = find(page, "finder").chars
        self.assertEqual(find(page, "finder").text.strip(), "brand new file finder")
        for a, b in zip(chars, chars[1:]):
            self.assertGreater(b.x - a.x, 0.5 * a.width, a.c + b.c)

    def test_hidden_scan_text_is_not_offered(self):
        data = make(lambda p: p.insert_text((72, 100), "ocr layer", render_mode=3))
        self.assertEqual(te.page_lines(pymupdf.open("pdf", data)[0]), [])

    def test_unsupported_script_is_refused(self):
        with self.assertRaises(te.EditError):
            edit(make(lambda p: p.insert_text((72, 100), "hello")), "hello", "\u0c24\u0c46\u0c32")


if __name__ == "__main__":
    unittest.main()
