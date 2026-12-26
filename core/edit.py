"""Changes the editor makes to a page. All points are as seen on screen, in PDF units."""
import re
from collections import Counter
from urllib.parse import quote

import pymupdf

from . import draw, spoken
from .upright import PAIR, REF, upright

MARKS = {"highlight": "add_highlight_annot", "underline": "add_underline_annot", "strike": "add_strikeout_annot"}
MOVABLE = {pymupdf.PDF_ANNOT_SQUARE, pymupdf.PDF_ANNOT_CIRCLE, pymupdf.PDF_ANNOT_INK, pymupdf.PDF_ANNOT_LINE,
           pymupdf.PDF_ANNOT_TEXT, pymupdf.PDF_ANNOT_FREE_TEXT, pymupdf.PDF_ANNOT_STAMP}


def words_between(page, a, b):
    """Words from point a to point b in reading order, as [(line box, text)]."""
    a, b = pymupdf.Point(a) * page.derotation_matrix, pymupdf.Point(b) * page.derotation_matrix
    words = page.get_text("words")
    if not words:
        return []

    def nearest(p):
        def far(w):
            dx = max(w[0] - p.x, 0, p.x - w[2])
            dy = max(w[1] - p.y, 0, p.y - w[3])
            return dy * 3 + dx
        return min(range(len(words)), key=lambda k: far(words[k]))
    i, j = sorted((nearest(a), nearest(b)))
    lines = []
    for w in words[i:j + 1]:
        if lines and lines[-1][2] == w[5:7]:
            lines[-1][0] |= pymupdf.Rect(w[:4])
            lines[-1][1] += " " + w[4]
        else:
            lines.append([pymupdf.Rect(w[:4]), w[4], w[5:7]])
    return [(box, text) for box, text, _ in lines]


def mark_text(page, kind, a, b, rgb):
    """Highlight, underline or strike the words between two points."""
    boxes = [box for box, _ in words_between(page, a, b)]
    if not boxes:
        return False
    annot = getattr(page, MARKS[kind])([box.quad for box in boxes])
    annot.set_colors(stroke=rgb)
    annot.update()
    return True


def add_text(page, point, text, **look):
    upright(page)
    draw.text_at(page, point, text, **look)


def add_image(page, rect, data):
    upright(page)
    page.insert_image(pymupdf.Rect(rect), stream=data, keep_proportion=False)


def add_shape(page, kind, a, b, rgb, width=2, filled=False):
    m = page.derotation_matrix
    a, b = pymupdf.Point(a) * m, pymupdf.Point(b) * m
    if kind in ("line", "arrow"):
        annot = page.add_line_annot(a, b)
        if kind == "arrow":
            annot.set_line_ends(pymupdf.PDF_ANNOT_LE_NONE, pymupdf.PDF_ANNOT_LE_CLOSED_ARROW)
    else:
        rect = pymupdf.Rect(a, b).normalize()
        annot = page.add_rect_annot(rect) if kind == "rect" else page.add_circle_annot(rect)
    annot.set_border(width=width)
    fill = rgb if filled or kind == "arrow" else None
    annot.set_colors(stroke=rgb, fill=fill) if fill else annot.set_colors(stroke=rgb)
    annot.update()


def add_ink(page, strokes, rgb, width=2):
    m = page.derotation_matrix
    annot = page.add_ink_annot([[tuple(pymupdf.Point(p) * m) for p in s] for s in strokes])
    annot.set_border(width=width)
    annot.set_colors(stroke=rgb)
    annot.update()


def add_note(page, point, text):
    page.add_text_annot(pymupdf.Point(point) * page.derotation_matrix, text, icon="Note")


def whiteout(page, rect):
    """Paint over an area. What is below stays in the file; redact() removes it."""
    upright(page)
    page.draw_quad(pymupdf.Rect(rect).quad, color=None, fill=(1, 1, 1))   # draw_rect() ignores the page's unit


def refs(doc, xref, key):
    """The numbers of the objects a key names, such as a field's /Kids."""
    kind, value = doc.xref_get_key(xref, key)
    if kind == "xref" and key.split("/")[-1] in ("Kids", "Annots", "Fields"):
        value = doc.xref_object(int(value.split()[0]), compressed=True)
    return [int(n) for n in re.findall(r"(\d+) \d+ R", value)]


def drop_fields(page, gone):
    """Delete the form fields for which gone(field) is true; answers are kept apart from the page's own words."""
    doc, fields = page.parent, [w for w in page.widgets() if gone(w)]
    empty = set()
    for w in fields:
        up = refs(doc, w.xref, "Parent")
        page.delete_widget(w)
        while up and empty.issuperset(refs(doc, up[0], "Kids")):   # the answer may belong to a parent, which stays
            for key in ("V", "DV", "RV"):
                doc.xref_set_key(up[0], key, "null")
            empty.add(up[0])
            up = refs(doc, up[0], "Parent")
    kind, form = doc.xref_get_key(doc.pdf_catalog(), "AcroForm")
    if fields and kind != "null":   # some forms hold a second copy of every answer
        doc.xref_set_key(*(int(form.split()[0]), "XFA") if kind == "xref" else (doc.pdf_catalog(), "AcroForm/XFA"), "null")
    return len(fields)


def notes(page):
    """The notes and marks on a page, one by one. Deleting one also deletes its replies."""
    for xref in [a.xref for a in page.annots()]:
        if any(xref == left for left, *_ in page.annot_xrefs()):
            yield page.load_annot(xref)


def _letters(page, areas=None):
    """The letters on a page, or those with their middle in one of these areas."""
    around = [(*q.rect, q) for q in areas or ()]   # asking a quad is slow, and there can be a hundred on a page

    def within(c):
        x, y = (c["bbox"][0] + c["bbox"][2]) / 2, (c["bbox"][1] + c["bbox"][3]) / 2
        return any(x0 <= x <= x1 and y0 <= y <= y1 and pymupdf.Point(x, y) in q for x0, y0, x1, y1, q in around)
    return Counter(c["c"] for block in page.get_text("rawdict", flags=0)["blocks"] for line in block.get("lines", ())
                   for span in line["spans"] for c in span["chars"] if c["c"].strip() and (areas is None or within(c)))


def remove_letters(page, areas, slim):
    """Remove the letters in these areas and leave pictures and drawings alone.

    A letter goes as soon as the box of its line is touched, and that box is taller than the letter.
    A slimmer area is enough then, and spares the lines above and below."""
    before, wanted = _letters(page), _letters(page, areas)
    for tries in (map(slim, areas), areas):
        for q in tries:
            page.add_redact_annot(q, fill=False)
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
        if wanted <= before - _letters(page):   # some fonts give a wrong box for their lines
            break


def _only_behind(page, area):
    """Whether all drawings in an area just pass through it, as backgrounds, frames and table lines do.

    Signatures, bars and drawn letters bend or end inside it."""
    if page.parent.get_ocgs():   # what a hidden layer holds is not in the list
        return False
    for d in page.get_drawings():
        pad = max((d.get("width") or 0) / 2, 0.1)
        edge = (-pad, -pad, pad, pad)
        for kind, *points in (item[:5] for item in d["items"]):
            box = points[0] if kind == "re" else points[0].rect if kind == "qu" else pymupdf.Rect(
                min(p.x for p in points), min(p.y for p in points), max(p.x for p in points), max(p.y for p in points))
            box = pymupdf.Rect(box) + edge
            through = kind != "c" and (box.x0 <= area.x0 and box.x1 >= area.x1 or box.y0 <= area.y0 and box.y1 >= area.y1)
            if box.intersects(area) and not through:
                return False
    return True


def redact(page, rect, fill=(0, 0, 0)):
    """Remove everything in an area: words, pictures, drawings and form answers."""
    upright(page)
    rect = pymupdf.Rect(rect)
    drop_fields(page, lambda w: w.rect.intersects(rect))
    for annot in notes(page):   # they would still show what was below
        if annot.rect.intersects(rect):
            page.delete_annot(annot)
    before = spoken.words_on(page)
    less = min(2, rect.height * 0.15)
    remove_letters(page, [rect.quad], lambda q: (q.rect + (0, less, 0, -less)).quad)
    page.add_redact_annot(rect, fill=False)
    page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS, text=pymupdf.PDF_REDACT_TEXT_NONE,
                          graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_COVERED)
    # MuPDF takes strokes for up to ten times as wide as they are, so some that are covered can still be there.
    rest = pymupdf.PDF_REDACT_LINE_ART_NONE if _only_behind(page, rect) else pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED
    page.add_redact_annot(rect, fill=fill)
    page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE, text=pymupdf.PDF_REDACT_TEXT_NONE, graphics=rest)
    gone = before - spoken.words_on(page)
    spoken.forget(page, gone)
    spoken.forget_tags(page.parent, gone, page)


def crop(doc, pages, rect):
    from .pages import crop_page
    for n in pages:
        page = upright(doc[n])
        area = pymupdf.Rect(rect) & page.rect
        if area.width >= 10 and area.height >= 10:
            crop_page(page, area)


def add_field(page, kind, rect):
    upright(page)
    rect = pymupdf.Rect(rect)
    names = {w.field_name for p in page.parent for w in p.widgets()}
    n = 1
    while f"{kind}{n}" in names:
        n += 1
    field = pymupdf.Widget()
    field.field_name, field.rect = f"{kind}{n}", rect
    field.border_color, field.border_width = (0.6, 0.65, 0.75), 1
    if kind == "check":
        field.field_type, field.field_value = pymupdf.PDF_WIDGET_TYPE_CHECKBOX, False
    else:
        field.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
        field.text_fontsize = min(12, max(6, rect.height * 0.6))
        field.fill_color = (0.96, 0.97, 1)
        if rect.height > 40:
            field.field_flags = pymupdf.PDF_TX_FIELD_IS_MULTILINE
            field.text_fontsize = 11
    page.add_widget(field)


def widget_at(page, point):
    p = pymupdf.Point(point) * page.derotation_matrix
    return next((w for w in page.widgets() if p in w.rect), None)


def ticked(doc, xref):
    """Whether this very box is ticked; its field may have others."""
    return doc.xref_get_key(xref, "AS")[1] not in ("null", "/Off")


def fill(page, xref, value, label=None):
    """Answer a form field. For tick boxes and round buttons `value` is True or False.

    `label` is what a choice says on the page, where the form keeps a code for it."""
    doc = page.parent
    field = next(w for w in page.widgets() if w.xref == xref)
    if field.field_type == pymupdf.PDF_WIDGET_TYPE_RADIOBUTTON:
        for other in page.widgets():
            if other.field_name == field.field_name and other.xref != xref and other.field_value not in (False, "Off"):
                other.field_value = False
                other.update()
        field = next(w for w in page.widgets() if w.xref == xref)
    shown = value if label is None else label
    field.field_value = " " if shown == "" else shown   # PyMuPDF would leave the old answer when there is no new one
    field.update()
    parent = refs(doc, xref, "Parent") if doc.xref_get_key(xref, "T")[0] == "null" else []
    boxes = refs(doc, parent[0], "Kids") if parent else []
    if field.field_type not in (pymupdf.PDF_WIDGET_TYPE_CHECKBOX, pymupdf.PDF_WIDGET_TYPE_RADIOBUTTON):
        for n in range(len(doc)) if len(boxes) > 1 else ():   # such as a name that every page repeats
            for box in {*boxes} & {*refs(doc, doc.page_xref(n), "Annots")} - {xref}:
                sheet = doc[n]
                other = sheet.load_widget(box)
                other.field_value = field.field_value
                other.update()
    elif parent:
        state = doc.xref_get_key(xref, "AS")[1][1:]
        name = "/" + quote(state, safe="").replace("%", "#")   # how a PDF writes spaces and other letters in a name
        doc.xref_set_key(parent[0], "V", name)
        if field.field_type == pymupdf.PDF_WIDGET_TYPE_RADIOBUTTON:   # MuPDF did those on this page, but not on a copy of it
            boxes = {*boxes} - {*refs(doc, page.xref, "Annots")}
        for box in boxes:   # such as Yes and No: only one stays ticked
            doc.xref_set_key(box, "V", "null")
            if box != xref:
                doc.xref_set_key(box, "AS", name if doc.xref_get_key(box, "AP/N/" + state)[0] != "null" else "/Off")
    if shown != value or value == "":
        doc.xref_set_key(*parent or [xref], "V", pymupdf.get_pdf_str(value))


def annot_at(page, point):
    """The topmost note, mark or shape at a point: (number, box as seen, movable, type name, note text)."""
    p = pymupdf.Point(point) * page.derotation_matrix
    hit = None
    for a in page.annots():
        if a.type[0] in (pymupdf.PDF_ANNOT_POPUP, pymupdf.PDF_ANNOT_LINK, pymupdf.PDF_ANNOT_WIDGET):
            continue
        if p in a.rect + (-3, -3, 3, 3):
            hit = (a.xref, (a.rect * page.rotation_matrix).normalize(), a.type[0] in MOVABLE, a.type[1],
                   a.info.get("content", ""))
    return hit


def _annot(page, xref):
    return next(a for a in page.annots() if a.xref == xref)


def delete_annot(page, xref):
    page.delete_annot(_annot(page, xref))


def set_note(page, xref, text):
    a = _annot(page, xref)
    a.set_info(content=text)
    a.update()


def move_annot(page, xref, dx, dy):
    """The stored look follows the box by itself. It is not drawn again, so words, strength and dashes stay as they were."""
    m, doc = page.derotation_matrix, page.parent
    step = (pymupdf.Point(dx, dy) * m - pymupdf.Point(0, 0) * m) / draw.unit(page)
    for key in ("Rect", "L", "InkList", "CL"):   # those made of points have them besides the box
        kind, value = doc.xref_get_key(xref, key)
        for _ in range(2):   # a list can stand apart, and each stroke in it again
            value = REF.sub(lambda r: doc.xref_object(int(r[1]), compressed=True), value)
        if kind in ("array", "xref"):
            doc.xref_set_key(xref, key, PAIR.sub(lambda p: f"{float(p[1]) + step.x:g} {float(p[2]) - step.y:g}", value))
    if doc.xref_get_key(xref, "AP/N")[0] == "null":
        _annot(page, xref).update()


def move_pages(doc, pages, before):
    """Move pages in front of the page now at `before`. Returns where the first one went."""
    order = [n for n in range(len(doc)) if n not in pages]
    spot = sum(n < before for n in order)
    arrange(doc, order[:spot] + sorted(pages) + order[spot:])
    return spot


def copy_page(doc, n, to):
    """Put a copy of page n at `to`, further down. PyMuPDF leaves out the replies to notes and doesn't tell the form about its new boxes."""
    doc.fullcopy_page(n, to if to < len(doc) else -1)
    page = doc.page_xref(to)
    old = [x for x in refs(doc, doc.page_xref(n), "Annots") if doc.xref_get_key(x, "Subtype")[1] != "/Popup"]
    replies = [x for x in old if doc.xref_get_key(x, "IRT")[0] != "null"]
    twin = dict(zip((x for x in old if x not in replies), refs(doc, page, "Annots")))
    _copy_fields(doc, page, [x for x in twin.values() if doc.xref_get_key(x, "Subtype")[1] == "/Widget"])
    twin |= {x: doc.get_new_xref() for x in replies}
    for x in replies:
        doc.update_object(twin[x], doc.xref_object(x))
        first = refs(doc, x, "IRT")
        for key, value in (("IRT", f"{twin.get(*first, *first)} 0 R" if first else "null"), ("P", f"{page} 0 R"), ("Popup", "null")):
            doc.xref_set_key(twin[x], key, value)
    if replies:
        doc.xref_set_key(page, "Annots", f"[{' '.join(f'{x} 0 R' for x in twin.values())}]")


def _copy_fields(doc, page, boxes):
    """Add the boxes of a copied page to the form, or deleting the first page would take their answers along."""
    fields, new = {}, {}   # new: what to add to the list of each parent; None is the form itself
    for x in boxes:
        doc.xref_set_key(x, "P", f"{page} 0 R")   # saving would make one box of two that are the same
        up = next(iter(refs(doc, x, "Parent")), None)
        (fields if up and doc.xref_get_key(x, "T")[0] == "null" else new).setdefault(up, []).append(x)
    for old, kids in fields.items():   # the parent has the name and the answer: a copy of it lets each page be filled on its own
        x = doc.get_new_xref()
        doc.update_object(x, doc.xref_object(old))
        doc.xref_set_key(x, "Kids", f"[{' '.join(f'{k} 0 R' for k in kids)}]")
        for k in kids:
            doc.xref_set_key(k, "Parent", f"{x} 0 R")
        new.setdefault(next(iter(refs(doc, old, "Parent")), None), []).append(x)
    form, path = spoken.find(doc, doc.pdf_catalog(), "AcroForm")
    for up, more in new.items():
        at, key = (up, "Kids") if up else (form, path + "Fields")
        doc.xref_set_key(at, key, f"[{' '.join(f'{k} 0 R' for k in refs(doc, at, key) + more)}]")


def add_pages(doc, other, **where):
    """insert_pdf() leaves out the replies to notes. Under another name, what makes them replies comes along."""
    for n in range(len(other)):
        for x in refs(other, other.page_xref(n), "Annots"):
            for first in refs(other, x, "IRT"):
                for at, key, value in ((x, "EditPdfReply", f"{first} 0 R"), (x, "IRT", "null"), (first, "P", "null"), (first, "Popup", "null")):
                    other.xref_set_key(at, key, value)
    count = doc.xref_length()
    doc.insert_pdf(other, **where)
    for x in range(count, doc.xref_length()):
        kind, first = doc.xref_get_key(x, "EditPdfReply")
        if kind == "xref":
            doc.xref_set_key(x, "IRT", first)
            doc.xref_set_key(x, "EditPdfReply", "null")


def delete_pages(doc, pages):
    arrange(doc, [n for n in range(len(doc)) if n not in pages])


def take_pages(doc, pages):
    """Make a PDF of just these pages. What belongs to the whole file, such as attachments, stays behind."""
    arrange(doc, pages)
    root = doc.pdf_catalog()
    for key in ("Names/EmbeddedFiles", "AF", "Collection", "OpenAction", "PageLabels"):
        if doc.xref_get_key(root, key)[0] != "null":
            doc.xref_set_key(root, key, "null")


def arrange(doc, order):
    """Keep only these pages, in this order, with nothing of the others left in the file.

    PyMuPDF's select() would also drop the form, attachments, page labels, language and links to named places."""
    out = set(range(len(doc))) - set(order)
    kept = {doc.page_xref(n) for n in order}
    kept |= {x for page in kept for x in refs(doc, page, "Annots")}   # one object can be used on several pages
    gone = {x for n in out for x in (doc.page_xref(n), *refs(doc, doc.page_xref(n), "Annots"))} - kept
    if out:
        _drop_answers(doc, gone)
        _drop_bookmarks(doc, out)
        doc._remove_links_to(out)
    reorder(doc, order)
    if gone:
        spoken.forget_pages(doc, gone)
    for x in gone:   # names, tags and the like still point there
        doc.update_object(x, "<<>>")


def reorder(doc, order):
    """Write only the list of pages anew."""
    pdf, mu = pymupdf._as_pdf_document(doc), pymupdf.mupdf
    kids = [doc.page_xref(n) for n in order]
    top = int(doc.xref_get_key(doc.pdf_catalog(), "Pages")[1].split()[0])
    for x in {*kids}:   # size, turn and fonts may come from the group a page is in
        mu.pdf_flatten_inheritable_page_items(mu.pdf_new_indirect(pdf, x, 0))
        doc.xref_set_key(x, "Parent", f"{top} 0 R")
    doc.xref_set_key(top, "Kids", f"[{' '.join(f'{x} 0 R' for x in kids)}]")
    doc.xref_set_key(top, "Count", str(len(kids)))
    if pdf.m_internal.rev_page_map:
        mu.ll_pdf_drop_page_tree(pdf.m_internal)
    doc._reset_page_refs()


def _drop_answers(doc, gone):
    """Take the boxes that are gone out of the form, and every field that has none left. Its number joins them."""
    x, path = spoken.find(doc, doc.pdf_catalog(), "AcroForm")
    seen, taken = set(), []

    def stay(at, key):
        fields = refs(doc, at, key)
        left = [f for f in fields if holds(f)]
        if len(left) < len(fields):
            taken.append(at)
            doc.xref_set_key(at, key, f"[{' '.join(f'{f} 0 R' for f in left)}]")
        return left or not fields

    def holds(field):
        if field not in seen and field not in gone:
            seen.add(field)
            if not stay(field, "Kids"):
                gone.add(field)
        return field not in gone
    stay(x, path + "Fields")
    if taken:   # some forms hold a second copy of every answer
        doc.xref_set_key(x, path + "XFA", "null")


def _drop_bookmarks(doc, out):
    """Take away the bookmarks of these pages, except where others below them stay."""
    top = refs(doc, doc.pdf_catalog(), "Outlines")
    items, path, below = [], top, {}   # below: what stays under each
    for (level, _, page, *_), x in zip(doc.get_toc(), doc.get_outline_xrefs()):
        path = path[:level]
        items.append((x, page, path[-1]))
        path.append(x)
    groups = {up for *_, up in items}
    for x, page, up in reversed(items):
        if page - 1 in out or page < 1 and x in groups:   # a heading may only group those below it
            if x not in below:
                continue
            if page > 0:
                doc._remove_toc_item(x)
        below.setdefault(up, []).insert(0, x)
    if len(items) == sum(map(len, below.values())):
        return
    shown = {}
    for up in [x for x, *_ in reversed(items) if x in groups] + top:
        inner = below.get(up)
        if not inner:
            for key in ("First", "Last", "Count"):
                doc.xref_set_key(up, key, "null")
            continue
        for x, before, after in zip(inner, [0, *inner], [*inner[1:], 0]):
            for key, to in (("Prev", before), ("Next", after)):
                doc.xref_set_key(x, key, f"{to} 0 R" if to else "null")
        doc.xref_set_key(up, "First", f"{inner[0]} 0 R")
        doc.xref_set_key(up, "Last", f"{inner[-1]} 0 R")
        count, folded = len(inner) + sum(shown.get(x, 0) for x in inner), doc.xref_get_key(up, "Count")[1].startswith("-")
        doc.xref_set_key(up, "Count", str(-count if folded else count))
        shown[up] = 0 if folded else count
