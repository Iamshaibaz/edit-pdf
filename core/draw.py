"""Put new text on a page, in any language."""
import html

import pymupdf

from .fonts import COMPLEX, LATIN, installed_font

FAMILIES = {"Sans": "Liberation Sans", "Serif": "Liberation Serif", "Mono": "Liberation Mono"}


def upright(page):
    """Make a turned page a normal one that looks the same, so new things sit straight."""
    if page.rotation:
        page.remove_rotation()
        # The turn is now part of the page's drawing; keep it from affecting what comes after.
        pymupdf.TOOLS._insert_contents(page, b"q\n", False)
        pymupdf.TOOLS._insert_contents(page, b"\nQ\n", True)
    return page


def measure(text, size, family="Sans", bold=False, italic=False):
    font, _ = installed_font(FAMILIES.get(family, family), bold, italic)
    return max((font.text_length(line, size) for line in text.split("\n")), default=0)


def text_at(page, point, text, size=12, rgb=(0, 0, 0), family="Sans", bold=False, italic=False,
            opacity=1, angle=0, pivot=None, overlay=True):
    """Write lines of text whose first baseline starts at `point`."""
    point = pymupdf.Point(point)
    letters = frozenset(ord(c) for c in text if not c.isspace())
    font, has = installed_font(FAMILIES.get(family, family), bold, italic, letters - LATIN)
    turn = (pymupdf.Point(pivot or point), pymupdf.Matrix(angle)) if angle else None
    if letters <= has and not COMPLEX.search(text):
        writer = pymupdf.TextWriter(page.rect, opacity=opacity, color=rgb)
        for n, line in enumerate(text.split("\n")):
            if line.strip():
                writer.append(point + (0, n * size * 1.2), line, font=font, fontsize=size)
        writer.write_text(page, morph=turn, overlay=overlay)
        return
    # Joining scripts and rare symbols need real text shaping.
    lines = text.split("\n")
    box = pymupdf.Rect(point.x, point.y - size, point.x + len(max(lines, key=len)) * size * 1.2 + size,
                       point.y - size + len(lines) * size * 1.8 + size)
    style = (f"font-family:{'serif' if family == 'Serif' else 'monospace' if family == 'Mono' else 'sans-serif'};"
             f"font-size:{size}px;line-height:1.2;margin:0;white-space:pre-wrap;"
             f"color:rgb({','.join(str(round(v * 255)) for v in rgb)});"
             + ("font-weight:bold;" if bold else "") + ("font-style:italic;" if italic else ""))
    body = "<br>".join(html.escape(line) for line in lines)
    if angle:
        # Lay it out on a sheet of its own, then place that sheet turned around the pivot.
        w = block_width(text, size, family, bold) + size * 0.2
        h = len(lines) * size * 1.8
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
