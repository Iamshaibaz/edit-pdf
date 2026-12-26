"""Put new text on a page, in any language."""
import html

import pymupdf

from .fonts import COMPLEX, FAMILIES, LATIN, installed_font


def measure(text, size, family="Sans", bold=False, italic=False):
    font, _ = installed_font(FAMILIES.get(family, family), bold, italic)
    return max((font.text_length(line, size) for line in text.split("\n")), default=0)


def unit(page):
    """How many points one unit of the page is worth: 1, except on very large plans."""
    kind, value = page.parent.xref_get_key(page.xref, "UserUnit")
    return float(value) if kind in ("int", "float") else 1


def for_writer(page, point):
    """The point to give a TextWriter so that text lands on `point`.

    On a cropped page PyMuPDF moves text by the height cut off at the top, where the height cut off
    at the bottom is needed. It also counts in the page's own unit, sizes included."""
    crop, u = page.cropbox, unit(page)
    return pymupdf.Point(point) / u + (0, 2 * crop.y0 + u * crop.height - page.mediabox.height)


def text_at(page, point, text, size=12, rgb=(0, 0, 0), family="Sans", bold=False, italic=False,
            opacity=1, angle=0, pivot=None, overlay=True):
    """Write lines of text whose first baseline starts at `point`."""
    point = pymupdf.Point(point)
    letters = frozenset(ord(c) for c in text if not c.isspace())
    font, has = installed_font(FAMILIES.get(family, family), bold, italic, letters - LATIN)
    turn = (pymupdf.Point(pivot or point), pymupdf.Matrix(angle)) if angle else None
    if letters <= has and not COMPLEX.search(text):
        point, turn, size = for_writer(page, point), turn and (for_writer(page, turn[0]), turn[1]), size / unit(page)
        writer = pymupdf.TextWriter(page.rect, opacity=opacity, color=rgb)
        for n, line in enumerate(text.split("\n")):
            if line.strip():
                writer.append(point + (0, n * size * 1.2), line, font=font, fontsize=size)
        if overlay:
            page.wrap_contents()   # browsers leave their own scale on at the end of a page
        writer.write_text(page, morph=turn, overlay=overlay)
        return
    # Joining scripts and rare symbols need real text shaping.
    lines = text.split("\n")
    # An empty line on top: what stands above tall letters, as in Thai or Khmer, would be cut off at the edge.
    box = pymupdf.Rect(point.x, point.y - 2 * size, point.x + len(max(lines, key=len)) * size * 1.2 + size,
                       point.y - size + len(lines) * size * 1.8 + size)
    style = (f"font-family:{'serif' if family == 'Serif' else 'monospace' if family == 'Mono' else 'sans-serif'};"
             f"font-size:{size}px;line-height:1.2;margin:0;padding-top:{size}px;white-space:pre-wrap;"
             f"color:rgb({','.join(str(round(v * 255)) for v in rgb)});"
             + ("font-weight:bold;" if bold else "") + ("font-style:italic;" if italic else ""))
    body = "<br>".join(html.escape(line) for line in lines)
    if angle:
        # Lay it out on a sheet of its own, then place that sheet turned around the pivot.
        w = block_width(text, size, family, bold) + size * 0.2
        h = len(lines) * size * 1.8 + 2 * size   # as much below as above keeps the text in the middle
        temp = pymupdf.open()
        sheet = temp.new_page(width=w, height=h)
        sheet.insert_htmlbox(sheet.rect + (0, 0, size, 0), f'<p style="{style}">{body}</p>', opacity=opacity)
        turned = sheet.rect * pymupdf.Matrix(angle)
        x, y = turn[0]
        page.show_pdf_page(pymupdf.Rect(x - turned.width / 2, y - turned.height / 2,
                                        x + turned.width / 2, y + turned.height / 2), temp, 0,
                           rotate=angle, overlay=overlay)
        return
    page.insert_htmlbox(box, f'<p style="{style}">{body}</p>', opacity=opacity, overlay=overlay)


def block_width(text, size, family, bold):
    """Width for centring; joining scripts are measured by laying them out."""
    if not COMPLEX.search(text):
        return measure(text, size, family, bold)
    temp = pymupdf.open().new_page(width=3000, height=300)
    text_at(temp, (10, 100), text, size, family=family, bold=bold)
    boxes = [pymupdf.Rect(b[:4]) for b in temp.get_text("blocks")]
    return max((b.x1 for b in boxes), default=10) - 10
