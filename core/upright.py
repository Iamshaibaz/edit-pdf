"""Make a turned page a normal one that looks exactly the same, so new things sit straight on it.

PyMuPDF has something like this, but it brings back what was cropped away and draws form fields anew,
and which marks it moves to the right place depends on its version. Here nothing is drawn again.
"""
import re

import pymupdf

REF, PAIR = re.compile(r"(\d+) \d+ R\b"), re.compile(r"([-+.\d]+)\s+([-+.\d]+)")
NO_ROTATE = 16


def _text(values):
    return " ".join(f"{v:.4f}".rstrip("0").rstrip(".") for v in values)


def _numbers(found, count):
    kind, value = found
    values = [float(v) for v in re.findall(r"[-+.\d]+", value)] if kind == "array" and not REF.search(value) else []
    return values if len(values) == count else None


def set_crop(page, box):
    """Write the crop box, counted from the top. PyMuPDF refuses boxes that reach the edge of the page when rounding is off."""
    top = page.mediabox.y1
    page.parent.xref_set_key(page.xref, "CropBox", f"[{_text((box.x0, top - box.y1, box.x1, top - box.y0))}]")


def settle(page):
    """Cut a crop box that sticks out of the page down to the page, as every reader does."""
    whole, crop = page.mediabox, page.cropbox
    inside = crop & pymupdf.Rect(whole.x0, 0, whole.x1, whole.height)
    if not inside.is_empty and max(abs(a - b) for a, b in zip(inside, crop)) > 0.01:
        set_crop(page, inside)


def upright(page):
    settle(page)
    page.wrap_contents()   # browsers leave their own scale on at the end of a page
    turn, doc = page.rotation, page.parent
    if not turn:
        return page
    whole, crop = page.mediabox, page.cropbox   # the second counts from the top, all others from the bottom
    boxes = {name: _numbers(doc.xref_get_key(page.xref, name), 4) for name in ("BleedBox", "TrimBox", "ArtBox")}
    boxes |= {"MediaBox": whole, "CropBox": (crop.x0, whole.y1 - crop.y1, crop.x1, whole.y1 - crop.y0)}
    move = pymupdf.Matrix(*{90: (0, -1, 1, 0, -whole.y0, whole.x1), 180: (-1, 0, 0, -1, whole.x1, whole.y1),
                            270: (0, 1, -1, 0, whole.y1, -whole.x0)}[turn])
    pymupdf.TOOLS._insert_contents(page, f"q\n{_text(move)} cm\n".encode(), False)
    pymupdf.TOOLS._insert_contents(page, b"\nQ\n", True)
    for name, box in boxes.items():
        if box:
            doc.xref_set_key(page.xref, name, f"[{_text(pymupdf.Rect(box) * move)}]")
    doc.xref_set_key(page.xref, "Rotate", "0")
    links, looks = [], {}
    for xref, kind, _ in page.annot_xrefs():
        _move_mark(doc, xref, turn, move, looks)
        if kind == pymupdf.PDF_ANNOT_LINK:
            links.append(xref)
    if links:   # MuPDF read the places of links before; this makes it look again
        doc.update_object(links[-1], doc.xref_object(links[-1]), page=page)
    return page


def _move_mark(doc, xref, turn, move, looks):
    """Move a note, mark, link or form field along with its page."""
    def read(key):
        return doc.xref_get_key(xref, key)

    def write(key, value):
        doc.xref_set_key(xref, key, value)

    def turned(match):
        """A look that is turned as well. Others may use the same one, so this is always a copy."""
        n = int(match[1])
        if n not in looks and not doc.xref_is_stream(n):   # one look for each state, such as on and off
            looks[n] = REF.sub(turned, doc.xref_object(n, compressed=True))
        elif n not in looks:
            new = doc.get_new_xref()
            doc.update_object(new, "<<>>")
            doc.xref_copy(n, new)
            before = pymupdf.Matrix(*(_numbers(doc.xref_get_key(n, "Matrix"), 6) or (1, 0, 0, 1, 0, 0)))
            doc.xref_set_key(new, "Matrix", f"[{_text(before * pymupdf.Matrix(*tuple(move)[:4], 0, 0))}]")
            looks[n] = f"{new} 0 R"
        return looks[n]

    box = _numbers(read("Rect"), 4)
    if not box:
        return
    box, flags = pymupdf.Rect(box).normalize(), read("F")
    if flags[0] == "int" and int(flags[1]) & NO_ROTATE:   # stays upright on every page; only its top left corner moves
        corner = pymupdf.Point(box.x0, box.y1) * move
        write("Rect", f"[{_text((corner.x, corner.y - box.height, corner.x + box.width, corner.y))}]")
        return
    write("Rect", f"[{_text(box * move)}]")
    for key in ("QuadPoints", "Vertices", "L", "CL", "InkList"):
        kind, value = read(key)
        if kind == "array":
            write(key, PAIR.sub(lambda m: _text(pymupdf.Point(float(m[1]), float(m[2])) * move), value))
    edges = _numbers(read("RD"), 4)   # left, top, right, bottom
    if edges:
        n = turn // 90
        write("RD", f"[{_text(edges[-n:] + edges[:-n])}]")
    kind, look = read("AP")
    if kind == "xref":
        look = doc.xref_object(int(look.split()[0]), compressed=True)
    if kind in ("xref", "dict"):
        write("AP", REF.sub(turned, look))
    # How text is turned when it is written again. Both count the other way round than pages do.
    if read("Subtype")[1] == "/FreeText":
        kind, before = read("Rotate")
        write("Rotate", str(((int(before) if kind == "int" else 0) - turn) % 360))
    elif read("Subtype")[1] == "/Widget":
        kind, extra = read("MK")
        if kind == "xref":
            write("MK", doc.xref_object(int(extra.split()[0]), compressed=True))
        kind, before = read("MK/R")
        write("MK/R", str(((int(before) if kind == "int" else 0) - turn) % 360))
