import unittest

import pymupdf

from core import edit, textedit

from .helpers import ToolCase, picture


class EditPage(ToolCase):
    def page(self, rotation=0):
        doc = pymupdf.open(self.report(pages=3))
        doc[0].set_rotation(rotation)
        self.doc = doc
        return doc[0]

    def seen(self, page, word):
        """Middle of a word as it appears on the turned page."""
        r = (page.search_for(word)[0] * page.rotation_matrix).normalize()
        return pymupdf.Point((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2)

    def save(self):
        self.doc = pymupdf.open("pdf", self.doc.tobytes(garbage=3))
        return self.doc[0]

    def test_marks_follow_words(self):
        for rotation in (0, 90, 270):
            page = self.page(rotation)
            word = self.seen(page, "banana")
            self.assertEqual(edit.words_between(page, word, word)[0][1], "banana")
            for kind in edit.MARKS:
                self.assertTrue(edit.mark_text(page, kind, word, word, (1, 0.9, 0)))
            page = self.save()
            self.assertEqual([a.type[1] for a in page.annots()], ["Highlight", "Underline", "StrikeOut"])
            self.assertIn(page.search_for("banana")[0].tl + (3, 4), next(page.annots()).rect)
            self.assertEqual(edit.annot_at(page, self.seen(page, "banana"))[3], "StrikeOut")

    def test_text_and_images_are_upright_on_turned_pages(self):
        for rotation in (0, 90, 180, 270):
            page = self.page(rotation)
            edit.add_text(page, (300, 500), "Added", size=20, rgb=(1, 0, 0), bold=True)
            edit.add_image(page, (400, 100, 500, 150), picture())
            page = self.save()
            box = page.search_for("Added")[0]
            self.assertLess(abs(box.x0 - 300) + abs(box.y1 - 505), 8, rotation)
            self.assertGreater(box.width, box.height)
            self.assertTrue(any(abs(i["bbox"][0] - 400) < 1 and abs(i["bbox"][1] - 100) < 1 for i in page.get_image_info()))

    def test_tall_letters_are_whole(self):
        page = pymupdf.open().new_page()
        edit.add_text(page, (100, 200), "\u0e17\u0e35\u0e48", size=40)   # Thai, with two marks above each other
        above = page.get_pixmap(clip=(100, 100, 200, 159))
        self.assertLess(min(above.samples), 100)

    def test_shapes_move_and_go(self):
        page = self.page()
        for n, kind in enumerate(("rect", "ellipse", "line", "arrow")):
            edit.add_shape(page, kind, (300, 100 + n * 100), (400, 150 + n * 100), (1, 0, 0), filled=kind == "rect")
        edit.add_ink(page, [[(450, 100), (460, 120), (480, 90)]], (0, 0, 1))
        edit.add_note(page, (500, 500), "Remember")
        page = self.save()
        for point in ((350, 125), (350, 225), (350, 325), (350, 425), (465, 105), (508, 508)):
            xref, box, movable, kind, note = edit.annot_at(page, point)
            self.assertTrue(movable)
            edit.move_annot(page, xref, 20, 30)
            now = edit.annot_at(page, (point[0] + 20, point[1] + 30))
            self.assertEqual((now[3], now[4]), (kind, note))
            self.assertLess(max(abs(p - q) for p, q in zip(now[1], box + (20, 30, 20, 30))), 0.1, kind)   # and no larger
        for a in [a.xref for a in page.annots()]:
            edit.delete_annot(page, a)
        self.assertEqual(list(self.save().annots()), [])

    def test_moved_strokes_keep_their_look(self):
        for rotation in (0, 90, 180, 270):
            for stored in (True, False):   # some programs leave the drawing to the reader
                self.doc = pymupdf.open()
                page = self.doc.new_page()
                page.set_rotation(rotation)
                m = page.derotation_matrix
                ink = page.add_ink_annot([[tuple(pymupdf.Point(p) * m) for p in ((300, 500), (350, 510), (400, 500))]])
                ink.set_border(width=9)
                ink.set_opacity(0.4)
                line = page.add_line_annot(pymupdf.Point(300, 400) * m, pymupdf.Point(400, 400) * m)
                line.set_border(width=3, dashes=[4, 3])
                for a in (ink, line):
                    a.update()
                    if not stored:
                        self.doc.xref_set_key(a.xref, "AP", "null")
                page = self.save()
                before = page.get_pixmap(clip=(280, 380, 420, 530))
                for a in [a.xref for a in page.annots()]:
                    edit.move_annot(page, a, 40, -25)
                page = self.save()
                self.assertLooksLike(before, page.get_pixmap(clip=(320, 355, 460, 505)), 0.3)
                ink, line = page.annots()
                self.assertEqual((round(ink.opacity, 1), line.border["dashes"]), (0.4, (4, 3)))
                self.assertLess(max(abs(p - q) for p, q in zip(pymupdf.Point(line.vertices[0]) * page.rotation_matrix, (340, 375))), 0.1)

    def test_moved_notes_keep_their_look(self):
        page = self.page()
        stamp, box = page.add_stamp_annot((300, 400, 500, 440), 0), page.add_freetext_annot((300, 500, 500, 540), "Big and small")
        for a in (stamp, box):
            look = int(self.doc.xref_get_key(a.xref, "AP/N")[1].split()[0])
            self.doc.update_stream(look, self.doc.xref_stream(look) + b" 0 0 1 rg 5 5 60 9 re f")
        ink = page.add_ink_annot([[(300, 600), (400, 640)]]).xref
        stroke = self.doc.get_new_xref()
        self.doc.update_object(stroke, self.doc.xref_get_key(ink, "InkList")[1][1:-1])
        self.doc.xref_set_key(ink, "InkList", f"[{stroke} 0 R]")   # some programs keep each stroke apart
        before = self.save().get_pixmap(clip=(280, 380, 520, 560))
        for a in [a.xref for a in self.doc[0].annots()]:
            edit.move_annot(self.doc[0], a, 40, -25)
        page = self.doc[0]
        self.assertEqual([a.vertices for a in page.annots([pymupdf.PDF_ANNOT_INK])], [[[(340, 575), (440, 615)]]])
        self.assertLooksLike(before, self.save().get_pixmap(clip=(320, 355, 560, 535)), 0.3)

    def test_redact_removes_but_whiteout_covers(self):
        page = self.page(90)
        r = (page.search_for("banana")[0] * page.rotation_matrix).normalize()
        edit.whiteout(page, r)
        self.assertIn("banana", page.get_text())
        edit.redact(page, r)
        page = self.save()
        self.assertNotIn("banana", page.get_text())
        self.assertIn("with the word", page.get_text())
        self.assertEqual(page.get_pixmap().pixel(int(r.x0 + r.width / 2), int(r.y0 + r.height / 2)), (0, 0, 0))

    def test_redact_spares_what_is_around(self):
        doc = pymupdf.open()
        page = doc.new_page()
        for n, line in enumerate(("Bill to: Northwind", "Contact: Alice Example", "To pay: 14,250.00")):
            page.insert_text((72, 200 + 12 * n), line, fontsize=10)
        asked = page.add_text_annot((120, 200), "Is it Alice?")
        for reply in (page.add_text_annot((120, 200), "Yes, Alice"), page.add_text_annot((300, 400), "Thanks")):
            doc.xref_set_key(reply.xref, "IRT", f"{asked.xref} 0 R")   # these go together with the first
        edit.redact(page, (110, 203, 180, 215))
        self.assertEqual(list(page.annots()), [])
        self.assertEqual(page.get_text().split(), "Bill to: Northwind Contact: To pay: 14,250.00".split())
        for signed in ([(100, 212), (140, 180), (160, 240), (190, 212)], [(115, 209), (130, 205), (150, 213), (175, 209)], None):
            page = doc.new_page()   # nothing of what was drawn stays below, partly or all; a background does
            page.draw_rect(page.rect, color=None, fill=(0.9, 0.9, 1))
            if signed:
                page.draw_bezier(*signed, width=2)
            edit.redact(page, (110, 203, 180, 215))
            self.assertEqual(len(page.get_drawings()), 1 if signed else 2)

    def test_redact_and_edit_leave_no_second_copy(self):
        """Form answers and the hidden copies of words, for reading aloud, are kept apart from the page."""
        def paper():
            doc = pymupdf.open()
            page = doc.new_page()
            page.insert_text((72, 100), "font")
            doc.update_stream(page.get_contents()[0], b"/Span <</ActualText (Secret plan)>> BDC BT /helv 11 Tf 72 742 Td (Secret plan) Tj ET EMC "
                              b"/Span <</ActualText (Open door)>> BDC BT /helv 11 Tf 72 700 Td (Open door) Tj ET EMC")
            edit.add_field(page, "text", (72, 200, 200, 220))
            box, field, tag = next(page.widgets()).xref, doc.get_new_xref(), doc.get_new_xref()
            edit.fill(page, box, "Secret answer")
            doc.update_object(field, f"<</FT/Tx/T(id)/V(Secret answer)/Kids[{box} 0 R]>>")   # one answer can have several boxes
            for key, value in (("Parent", f"{field} 0 R"), ("T", "null"), ("V", "null")):
                doc.xref_set_key(box, key, value)
            doc.xref_set_key(doc.pdf_catalog(), "AcroForm/Fields", f"[{field} 0 R]")
            doc.update_object(tag, "<</Type/StructElem/S/P/ActualText(Secret plan)>>")
            doc.xref_set_key(doc.pdf_catalog(), "StructTreeRoot", f"<</K {tag} 0 R>>")
            return pymupdf.open("pdf", doc.tobytes())

        def everything(doc):
            doc = pymupdf.open("pdf", doc.tobytes(garbage=3))
            return b"".join(doc.xref_object(x).encode() + (doc.xref_stream(x) or b"") for x in range(1, doc.xref_length()))
        self.assertEqual(everything(paper()).count(b"Secret"), 5)
        doc = paper()
        edit.redact(doc[0], (60, 80, 210, 110))
        edit.redact(doc[0], (60, 195, 210, 210))
        left = everything(doc)
        self.assertNotIn(b"Secret", left)
        self.assertEqual(left.count(b"Open door"), 2)

        doc = paper()
        line = next(ln for ln in textedit.page_lines(doc[0]) if "Secret plan" in ln.text)
        left = everything(textedit.replace_line(doc.tobytes(), 0, line, "Public plan").doc)
        self.assertNotIn(b"Secret plan", left)
        self.assertEqual(left.count(b"Open door"), 2)

    def test_descriptions_of_other_pages_stay(self):
        def paper():
            doc = pymupdf.open(self.report(pages=2))
            tags = [doc.get_new_xref() for _ in range(4)]
            for tag, about in zip(tags, (f"/Pg {doc[0].xref} 0 R/P 999 0 R/Alt(Over the harbour)", f"/Pg {doc[1].xref} 0 R/Alt(Over the city)",
                                         "/ActualText(over a second line)", f"/Pg {doc[0].xref} 0 R/P {tags[2]} 0 R")):
                doc.update_object(tag, f"<</Type/StructElem/S/P{about}>>")
            doc.xref_set_key(doc.pdf_catalog(), "StructTreeRoot", f"<</K {tags[0]} 0 R>>")
            return pymupdf.open("pdf", doc.tobytes()), tags[:3]

        def said(doc, tags):
            return ["(" in doc.xref_object(x, compressed=True) for x in tags]
        doc, tags = paper()
        edit.redact(doc[0], (60, 134, 200, 148))   # "over a second line."
        self.assertEqual(said(doc, tags), [False, True, False])
        doc, tags = paper()
        line = next(ln for ln in textedit.page_lines(doc[0]) if "banana" in ln.text)
        doc = textedit.replace_line(doc.tobytes(), 0, line, line.text.replace("with the word", "with a word")).doc
        self.assertEqual(said(doc, tags), [True, True, True])

    def test_forms(self):
        page = self.page()
        edit.add_field(page, "text", (300, 500, 450, 520))
        edit.add_field(page, "text", (300, 530, 450, 550))
        edit.add_field(page, "check", (300, 560, 316, 576))
        page = self.save()
        self.assertEqual([w.field_name for w in page.widgets()], ["text1", "text2", "check1"])
        edit.fill(page, edit.widget_at(page, (310, 510)).xref, "Asha")
        edit.fill(page, edit.widget_at(page, (308, 568)).xref, True)
        page = self.save()
        self.assertEqual(edit.widget_at(page, (310, 510)).field_value, "Asha")
        self.assertNotIn(edit.widget_at(page, (308, 568)).field_value, (False, "Off", ""))
        edit.fill(page, edit.widget_at(page, (310, 510)).xref, "")
        page = self.save()
        self.assertEqual(edit.widget_at(page, (310, 510)).field_value, "")
        self.assertNotIn("Asha", page.get_text())

    def test_boxes_that_share_a_field(self):
        doc = pymupdf.open()
        page, field = doc.new_page(), doc.get_new_xref()
        for n in range(3):
            edit.add_field(page, "check", (100, 100 + 30 * n, 116, 116 + 30 * n))
        boxes = [w.xref for w in page.widgets()]
        doc.update_object(field, f"<</FT/Btn/T(sex)/V/Off/Kids[{' '.join(f'{x} 0 R' for x in boxes)}]>>")
        for x, state in zip(boxes, ("Female", "Male", "Not#20said")):
            doc.xref_set_key(x, "AP/N", doc.xref_get_key(x, "AP/N")[1].replace("/Yes", f"/{state}"))
            doc.xref_set_key(x, "T", "null")
            doc.xref_set_key(x, "Parent", f"{field} 0 R")
        for click, want in ((0, "/Female"), (1, "/Male"), (2, "/Not said"), (2, "/Off")):
            doc = pymupdf.open("pdf", doc.tobytes())
            x = boxes[click]
            edit.fill(doc[0], x, not edit.ticked(doc, x))
            self.assertEqual([edit.ticked(doc, b) for b in boxes], [b == x and want != "/Off" for b in boxes])
            self.assertEqual(doc.xref_get_key(field, "V"), ("name", want))

    def test_a_name_on_every_page_changes_everywhere(self):
        doc = pymupdf.open()
        field = doc.get_new_xref()
        for _ in range(2):
            page = doc.new_page()
            edit.add_field(page, "text", (100, 100, 300, 120))
            edit.fill(page, next(page.widgets()).xref, "Old name")
        boxes = [next(page.widgets()).xref for page in doc]
        doc.update_object(field, f"<</FT/Tx/T(who)/V(Old name)/Kids[{' '.join(f'{x} 0 R' for x in boxes)}]>>")
        for x in boxes:
            for key, value in (("T", "null"), ("V", "null"), ("Parent", f"{field} 0 R")):
                doc.xref_set_key(x, key, value)
        doc = pymupdf.open("pdf", doc.tobytes())
        edit.fill(doc[0], boxes[0], "Asha Rao")
        self.assertEqual([p.get_text().strip() for p in pymupdf.open("pdf", doc.tobytes())], ["Asha Rao"] * 2)

    def test_round_buttons_shown_on_two_pages(self):
        doc = pymupdf.open()
        field, look = doc.get_new_xref(), doc.get_new_xref()
        doc.update_object(look, "<</Type/XObject/Subtype/Form/BBox[0 0 20 20]>>")
        doc.update_stream(look, b"0 0 20 20 re f")
        pages = []
        for sheet in range(2):
            page, boxes = doc.new_page().xref, [doc.get_new_xref() for _ in range(2)]
            for n, x in enumerate(boxes):
                doc.update_object(x, f"<</Type/Annot/Subtype/Widget/Rect[72 {600 + 40 * n} 92 {620 + 40 * n}]/Parent {field} 0 R/P {page} 0 R/AS/Off"
                                     f"/AP<</N<</o{n} {look} 0 R/Off {look} 0 R>>>>>>")
            doc.xref_set_key(page, "Annots", f"[{boxes[0]} 0 R {boxes[1]} 0 R]")
            pages.append(boxes)
        doc.update_object(field, f"<</FT/Btn/Ff 49152/T(pick)/Kids[{' '.join(f'{x} 0 R' for x in pages[0] + pages[1])}]>>")
        doc.xref_set_key(doc.pdf_catalog(), "AcroForm", f"<</Fields[{field} 0 R]>>")
        for sheet, n in ((1, 1), (0, 0)):
            edit.fill(doc[sheet], pages[sheet][n], True)
            for boxes in pages:
                self.assertEqual([edit.ticked(doc, x) for x in boxes], [n == 0, n == 1])

    def test_own_fields_stay_apart_on_the_copy_of_a_page(self):
        doc = pymupdf.open()
        edit.add_field(doc.new_page(), "text", (72, 72, 272, 92))
        edit.copy_page(doc, 0, 1)
        doc = pymupdf.open("pdf", doc.tobytes(garbage=3))
        self.assertNotEqual(*(next(page.widgets()).xref for page in doc))

    def test_copy_of_a_page_stands_alone(self):
        doc = pymupdf.open()
        page, field = doc.new_page(), doc.get_new_xref()
        edit.add_field(page, "text", (100, 100, 300, 120))
        box = next(page.widgets()).xref
        edit.fill(page, box, "Asha")
        doc.update_object(field, f"<</FT/Tx/T(who)/V(Asha)/Kids[{box} 0 R]>>")
        for key, value in (("T", "null"), ("V", "null"), ("Parent", f"{field} 0 R")):
            doc.xref_set_key(box, key, value)
        doc.xref_set_key(doc.pdf_catalog(), "AcroForm/Fields", f"[{field} 0 R]")
        edit.add_note(page, (72, 72), "Why?")
        note = page.add_text_annot((72, 72), "Because")
        doc.xref_set_key(note.xref, "IRT", f"{next(page.annots()).xref} 0 R")
        edit.copy_page(doc, 0, 1)
        edit.fill(doc[1], next(doc[1].widgets()).xref, "Ravi")
        self.assertEqual([next(p.widgets()).field_value for p in doc], ["Asha", "Ravi"])
        edit.delete_pages(doc, [0])
        doc = pymupdf.open("pdf", doc.tobytes(garbage=3))
        self.assertEqual([(w.field_name, w.field_value) for w in doc[0].widgets()], [("who", "Ravi")])
        first, reply = doc[0].annots()
        self.assertEqual((first.info["content"], reply.info["content"]), ("Why?", "Because"))
        self.assertEqual(doc.xref_get_key(reply.xref, "IRT"), ("xref", f"{first.xref} 0 R"))

    def test_choice_shows_its_words_and_keeps_its_code(self):
        page = self.page()
        field = pymupdf.Widget()
        field.field_name, field.field_type, field.rect = "land", pymupdf.PDF_WIDGET_TYPE_COMBOBOX, pymupdf.Rect(300, 500, 450, 520)
        field.choice_values, field.field_value = [("DE", "Germany"), ("IN", "India")], "DE"
        page.add_widget(field)
        edit.fill(page, next(page.widgets()).xref, "IN", "India")
        page = self.save()
        self.assertIn("India", page.get_text())
        self.assertEqual(next(page.widgets()).field_value, "IN")

    def test_crop_up_to_the_edge(self):
        for low in (-10.29, 20.456, 33.3333):   # pages that don't start at 0
            page = self.page()
            self.doc.xref_set_key(page.xref, "MediaBox", f"[4.0974 {low} 599.2506 831.6834]")
            corner = self.save().rect.br
            edit.crop(self.doc, [0], (50, 50, *corner))
            self.assertLess(abs(self.save().rect.br - (corner - (50, 50))), 0.01)

    def test_crop_and_reorder(self):
        self.page()
        edit.crop(self.doc, [0, 1], (50, 50, 400, 500))
        self.assertEqual([round(p.rect.width) for p in self.doc], [350, 350, 595])
        edit.crop(self.doc, [0], (10, 10, 200, 200))
        self.assertEqual(round(self.doc[0].rect.width), 190)
        self.assertIn("Chapter", self.doc[0].get_text())
        order = lambda: [p.get_text().split()[1] for p in self.doc]
        self.assertEqual(edit.move_pages(self.doc, [0], 3), 2)
        self.assertEqual(order(), ["2", "3", "1"])
        self.assertEqual(edit.move_pages(self.doc, [1, 2], 0), 0)
        self.assertEqual(order(), ["3", "1", "2"])

    def test_pages_go_and_move_without_harm(self):
        def paper():
            doc = pymupdf.open()
            for text in ("One", "Secret two", "Three", "Four"):
                page = doc.new_page()
                page.insert_text((72, 100), text)
                edit.add_field(page, "text", (72, 200, 200, 220))
                edit.fill(page, next(page.widgets()).xref, f"{text} answer")
            for n in (1, 2):
                doc[0].insert_link({"kind": pymupdf.LINK_GOTO, "from": pymupdf.Rect(72, 90 * n, 100, 90 * n + 10), "page": n, "to": pymupdf.Point(0, 0)})
            doc.set_toc([[1, "Part", -1], [2, "Secret", 2], [2, "Three", 3], [1, "Secret end", 2]])
            doc.embfile_add("list.txt", b"-")
            root, sheets = doc.pdf_catalog(), [p.xref for p in doc]
            tree, part, *tags = [doc.get_new_xref() for _ in range(5)]
            doc.update_object(tree, f"<</Type/StructTreeRoot/K {part} 0 R>>")
            doc.update_object(part, f"<</S/Sect/P {tree} 0 R/T(Part)/K[{' '.join(f'{x} 0 R' for x in tags)}]>>")
            for tag, sheet, about in zip(tags, sheets, ("One", "Secret", "Three")):
                doc.update_object(tag, f"<</S/Figure/P {part} 0 R/Pg {sheet} 0 R/Alt({about})>>")
            doc.xref_set_key(root, "StructTreeRoot", f"{tree} 0 R")
            doc.xref_set_key(root, "Names/Dests", f"<</Names[(here)[{sheets[1]} 0 R/Fit]]>>")
            doc.xref_set_key(root, "Lang", "(en)")
            return doc

        def saved(doc):
            doc = pymupdf.open("pdf", doc.tobytes(garbage=3))
            everything = b"".join(doc.xref_object(x).encode() + (doc.xref_stream(x) or b"") for x in range(1, doc.xref_length()))
            return doc, everything.count(b"Secret") + everything.count(b"Secret".hex().encode())
        words = lambda doc: [p.get_text().split()[0] for p in doc]
        self.assertGreater(saved(paper())[1], 5)
        for act, order, files in ((lambda doc: edit.delete_pages(doc, [1]), ["One", "Three", "Four"], ["list.txt"]),
                                  (lambda doc: edit.take_pages(doc, [2, 0, 0]), ["Three", "One", "One"], [])):
            doc = paper()
            act(doc)
            doc, secrets = saved(doc)
            self.assertEqual((words(doc), secrets, doc.embfile_names()), (order, 0, files))
            self.assertEqual([t[:2] for t in doc.get_toc()], [[1, "Part"], [2, "Three"]])
            self.assertNotIn("color", doc.get_toc(False)[0][3])   # not grayed out: it never led to a page
            self.assertEqual([k["page"] for k in doc[order.index("One")].get_links()], [order.index("Three")])
            self.assertEqual(next(doc[0].widgets()).field_value, f"{order[0]} answer")
            self.assertTrue(doc.is_form_pdf)
            self.assertEqual(sum("/Alt (" in doc.xref_object(x) for x in range(1, doc.xref_length())), 2)
        doc = paper()
        before = set(doc.xref_get_keys(doc.pdf_catalog()))
        edit.move_pages(doc, [0], 4)
        doc, _ = saved(doc)
        self.assertEqual((words(doc), doc.embfile_names()), (["Secret", "Three", "Four", "One"], ["list.txt"]))
        self.assertLessEqual(before, set(doc.xref_get_keys(doc.pdf_catalog())))
        self.assertEqual([k["page"] for k in doc[3].get_links()], [0, 1])


if __name__ == "__main__":
    unittest.main()
