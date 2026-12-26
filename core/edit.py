"""Changes the editor makes to a page. All points are as seen on screen, in PDF units."""
import re
from urllib.parse import quote

import pymupdf

from . import draw, spoken
from .upright import upright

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


def _refs(doc, xref, key):
    """The numbers of the objects a key names, such as a field's /Kids."""
    kind, value = doc.xref_get_key(xref, key)
    if kind == "xref" and key == "Kids":
        value = doc.xref_object(int(value.split()[0]), compressed=True)
    return [int(n) for n in re.findall(r"(\d+) \d+ R", value)]


def drop_fields(page, gone):
    """Delete the form fields for which gone(field) is true; answers are kept apart from the page's own words."""
    doc, fields = page.parent, [w for w in page.widgets() if gone(w)]
    empty = set()
    for w in fields:
        up = _refs(doc, w.xref, "Parent")
        page.delete_widget(w)
        while up and empty.issuperset(_refs(doc, up[0], "Kids")):   # the answer may belong to a parent, which stays
            for key in ("V", "DV", "RV"):
                doc.xref_set_key(up[0], key, "null")
            empty.add(up[0])
            up = _refs(doc, up[0], "Parent")
    kind, form = doc.xref_get_key(doc.pdf_catalog(), "AcroForm")
    if fields and kind != "null":   # some forms hold a second copy of every answer
        doc.xref_set_key(*(int(form.split()[0]), "XFA") if kind == "xref" else (doc.pdf_catalog(), "AcroForm/XFA"), "null")
    return len(fields)


def redact(page, rect, fill=(0, 0, 0)):
    """Remove everything in an area: words, pictures, drawings and form answers."""
    upright(page)
    rect = pymupdf.Rect(rect)
    drop_fields(page, lambda w: w.rect.intersects(rect))
    for annot in list(page.annots()):   # notes and marks there would still show what was below
        if annot.rect.intersects(rect):
            page.delete_annot(annot)
    before = spoken.words_on(page)
    page.add_redact_annot(rect, fill=fill)
    page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_PIXELS,
                          graphics=pymupdf.PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED)
    gone = before - spoken.words_on(page)
    spoken.forget(page, gone)
    spoken.forget_tags(page.parent, gone)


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
    field.field_value = value if label is None else label
    field.update()
    parent = _refs(doc, xref, "Parent") if doc.xref_get_key(xref, "T")[0] == "null" else []
    if parent and field.field_type in (pymupdf.PDF_WIDGET_TYPE_CHECKBOX, pymupdf.PDF_WIDGET_TYPE_RADIOBUTTON):
        state = doc.xref_get_key(xref, "AS")[1][1:]
        name = "/" + quote(state, safe="").replace("%", "#")   # how a PDF writes spaces and other letters in a name
        doc.xref_set_key(parent[0], "V", name)
        boxes = _refs(doc, parent[0], "Kids") if field.field_type == pymupdf.PDF_WIDGET_TYPE_CHECKBOX else []
        for box in boxes:   # such as Yes and No: only one stays ticked
            doc.xref_set_key(box, "V", "null")
            if box != xref:
                doc.xref_set_key(box, "AS", name if doc.xref_get_key(box, "AP/N/" + state)[0] != "null" else "/Off")
    elif label not in (None, value):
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
    a, m = _annot(page, xref), page.derotation_matrix
    step = pymupdf.Point(dx, dy) * m - pymupdf.Point(0, 0) * m
    kind, info, border, colors = a.type[0], a.info, a.border, a.colors
    if kind in (pymupdf.PDF_ANNOT_LINE, pymupdf.PDF_ANNOT_INK):
        # These are made of points, which have to move along with the box.
        points, ends = a.vertices, a.line_ends
        page.delete_annot(a)
        if kind == pymupdf.PDF_ANNOT_LINE:
            new = page.add_line_annot(*(pymupdf.Point(p) + step for p in points))
            new.set_line_ends(*ends)
        else:
            new = page.add_ink_annot([[tuple(pymupdf.Point(p) + step) for p in s] for s in points])
        new.set_border(width=border["width"])
        new.set_colors(stroke=colors["stroke"], **({"fill": colors["fill"]} if colors.get("fill") else {}))
        new.set_info(info)
        new.update()
    else:
        a.set_rect(a.rect + (step.x, step.y, step.x, step.y))
        a.update()


def move_pages(doc, pages, before):
    """Move pages in front of the page now at `before`. Returns where the first one went."""
    order = [n for n in range(len(doc)) if n not in pages]
    spot = sum(n < before for n in order)
    doc.select(order[:spot] + sorted(pages) + order[spot:])
    return spot
