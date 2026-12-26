"""Change existing text in a PDF: find a line, take the old words out, write new ones.

No Qt in here. A PDF has no paragraphs, only glyphs at fixed positions, so an edit
removes the glyphs from the first changed letter onwards and writes new ones in the
same place, size and colour. The PDF's own font is reused when it holds every letter
needed; otherwise a similar installed font is used.
"""
import io
import re
from collections import Counter
from dataclasses import dataclass
from difflib import SequenceMatcher
from statistics import median

import pymupdf
from fontTools.ttLib import TTFont

from . import spoken
from .draw import for_writer, unit
from .fonts import COMPLEX, FAMILIES, installed_font, with_letter_table
from .upright import settle

# Keep "ABCDEF+" prefixes: they tell apart two cut-down copies of the same font.
pymupdf.TOOLS.set_subset_fontnames(True)

TEXT_FLAGS = pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_MEDIABOX_CLIP
MIN_SCALE = 0.5
ITALIC, SERIF, MONO, BOLD = 2, 4, 8, 16
BUILTIN = {
    "Helvetica": "helv", "Helvetica-Bold": "hebo", "Helvetica-Oblique": "heit",
    "Helvetica-BoldOblique": "hebi", "Times-Roman": "tiro", "Times-Bold": "tibo",
    "Times-Italic": "tiit", "Times-BoldItalic": "tibi", "Courier": "cour",
    "Courier-Bold": "cobo", "Courier-Oblique": "coit", "Courier-BoldOblique": "cobi",
}


# Fonts draw these pairs with one shape; read them as the plain letter so that
# searching and copying keep working after an edit.
PLAIN = {0xA0: 0x20, 0xAD: 0x2D}


class EditError(Exception):
    """The edit is not possible; the message is meant for the user."""


@dataclass(frozen=True)
class Style:
    font: str
    size: float
    color: int
    alpha: int
    flags: int


@dataclass
class Char:
    c: str
    style: Style
    x: float     # distance along the line from its first letter
    y: float     # distance off the baseline (superscripts)
    width: float


@dataclass
class Line:
    chars: list
    origin: pymupdf.Point
    dir: tuple
    bbox: pymupdf.Rect

    @property
    def text(self):
        return "".join(ch.c for ch in self.chars)

    @property
    def end(self):
        return max(ch.x + ch.width for ch in self.chars)


@dataclass
class Result:
    doc: pymupdf.Document
    scale: float        # below 1 when the text was shrunk to fit
    substitutes: list   # names of similar fonts used in place of the PDF's own


def page_lines(page):
    """Visible text lines, in the page's unrotated coordinates."""
    lines = []
    for block in page.get_text("rawdict", flags=TEXT_FLAGS)["blocks"]:
        for raw in block.get("lines", []):
            dx, dy = raw["dir"]
            found, origin = [], None
            for span in raw["spans"]:
                if span["alpha"] == 0:   # the hidden text layer of a scan
                    continue
                style = Style(span["font"], span["size"], span["color"],
                              span["alpha"], span["flags"])
                for ch in span["chars"]:
                    p = pymupdf.Point(ch["origin"])
                    origin = origin or p
                    v = p - origin
                    b = pymupdf.Rect(ch["bbox"])
                    width = abs(b.width * dx) if abs(dx) >= abs(dy) else abs(b.height * dy)
                    found.append(Char(ch["c"].translate(PLAIN), style, v.x * dx + v.y * dy,
                                      v.y * dx - v.x * dy, width))
            if "".join(ch.c for ch in found).strip():
                lines.append(Line(found, origin, (dx, dy), pymupdf.Rect(raw["bbox"])))
    return join_pieces(lines)


def join_pieces(lines):
    """Join lines that continue each other, such as an edited part and its untouched start."""
    rows = {}
    for ln in lines:
        (dx, dy), o = ln.dir, ln.origin
        rows.setdefault((round(dx, 2), round(dy, 2)), []).append(
            (round(o.y * dx - o.x * dy, 1), o.x * dx + o.y * dy, ln))
    joined = {}
    for row in rows.values():
        last = None   # (height, position of its first letter, line)
        for height, pos, ln in sorted(row, key=lambda r: r[:2]):
            size = ln.chars[0].style.size
            if last and abs(height - last[0]) < 0.15 \
                    and -0.1 * size < pos - last[1] - last[2].end < 0.4 * size:
                first = last[2]
                for ch in ln.chars:
                    ch.x += pos - last[1]
                first.chars += ln.chars
                first.bbox |= ln.bbox
                joined[id(ln)] = True
            else:
                last = (height, pos, ln)
    return [ln for ln in lines if id(ln) not in joined]


def line_at(lines, point, slack=2):
    hits = [ln for ln in lines if point in ln.bbox + (-slack, -slack, slack, slack)]
    return min(hits, default=None, key=lambda ln: abs(
        (ln.bbox.y0 + ln.bbox.y1) / 2 - point.y) + abs((ln.bbox.x0 + ln.bbox.x1) / 2 - point.x) / 1000)


# ---- fonts ----
def used_glyphs(doc, page, font_name):
    """{letter: {glyph number: width}} for one font, gathered from this and nearby pages."""
    found = {}
    near = sorted(range(len(doc)), key=lambda n: abs(n - page.number))[:20]
    for n in near:
        if n != page.number and not any(
                f[3][:31] == font_name[:31] for f in doc.get_page_fonts(n)):
            continue
        for span in doc[n].get_texttrace():
            if span["font"][:31] != font_name[:31] or not span["size"]:
                continue
            flat = abs(span["dir"][0]) >= abs(span["dir"][1])
            chars = span["chars"]
            for (uni, gid, _, bbox), after in zip(chars, [*chars[1:], (0, 0)]):
                if after[1] < 0:   # one glyph drawing two letters, such as "ti"
                    continue
                uni = PLAIN.get(uni, uni)
                if gid > 0 and uni != 0xFFFD:
                    b = pymupdf.Rect(bbox)
                    found.setdefault(uni, {})[gid] = (b.width if flat else b.height) / span["size"]
    return found


def rebuild_truetype(data, used):
    """Give an embedded font a letter table again; returns (font, letters it can draw).

    PDF writers strip that table, or leave it listing letters whose shapes were removed.
    """
    tt = TTFont(io.BytesIO(data))
    order, glyf, hmtx = tt.getGlyphOrder(), tt["glyf"], tt["hmtx"]
    upem = tt["head"].unitsPerEm

    def drawable(uni, name):
        return chr(uni).isspace() or glyf[name].numberOfContours != 0

    table = {}
    if "cmap" in tt:
        table = {u: n for u, n in (tt.getBestCmap() or {}).items() if drawable(u, n)}
    for uni, gids in used.items():
        for gid, width in gids.items():
            if gid < len(order) and drawable(uni, order[gid]) \
                    and abs(hmtx[order[gid]][0] / upem - width) < 0.03:
                table[uni] = order[gid]
    if not table:
        return None
    return with_letter_table(tt, table)


def original_font(doc, page, name):
    """The PDF's own font as (font, letters it can draw), or None if it can't be reused."""
    used = used_glyphs(doc, page, name)
    best = None
    for xref, _, _, base, *_ in page.get_fonts(full=True):
        if base[:31] != name[:31]:
            continue
        try:
            data = doc.extract_font(xref)[3]
            if not data:
                if base not in BUILTIN:
                    continue
                font = pymupdf.Font(BUILTIN[base])
                got = font, {u for u in font.valid_codepoints() if u < 0x250 or u in used}
            elif data[:4] in (b"\0\1\0\0", b"true"):
                got = rebuild_truetype(data, used)
            else:
                font = pymupdf.Font(fontbuffer=data)
                got = font, {u for u, g in used.items() if font.has_glyph(u) in g}
        except Exception:   # damaged or unusual font: a similar one is used instead
            continue
        if got and (best is None or len(got[1]) > len(best[1])):
            best = got
    return best


def family_of(name):
    """The plain family in a PDF font name: "TimesNewRomanPS-BoldMT" is "Times New Roman"."""
    family = re.split("[,-]", name)[0]
    family = re.sub("(PS)?(MT)?$", "", family)
    family = re.sub("(?<=[a-z])(?=[A-Z])", " ", family)
    return re.sub("[^A-Za-z0-9 ]", "", family).strip()


# MuPDF calls every font "serif" whose file doesn't clearly say otherwise, so the name has to agree.
SERIF_NAMES = re.compile("times|tinos|(?<!sans)serif|georgia|garamond|palatino|cambria|constantia|bookman|bookantiqua|"
                         "century(?!gothic)|baskerville|didot|bodoni|caslon|minion|charter|cochin|hoefler|goudy|"
                         "merriweather|playfair|crimson|libertin|nimbusrom|termes|pagella|bonum|schola|lmroman|"
                         "^cm[brt]|^sfrm|song|mingliu|mincho|batang", re.I)


def generic_of(style):
    name = re.split("[,-]", style.font.split("+")[-1])[0].replace(" ", "")   # without "Book" or "Roman", which are weights
    serif = style.flags & SERIF and SERIF_NAMES.search(name)
    return FAMILIES["Mono" if style.flags & MONO else "Serif" if serif else "Sans"]


def similar_font(style, letters):
    """An installed font that looks like the one named in the PDF."""
    name = style.font.split("+")[-1]
    low = name.lower()
    bold = style.flags & BOLD or re.search("bold|black|heavy", low)
    italic = style.flags & ITALIC or re.search("italic|oblique", low)
    font, has = installed_font(",".join(filter(None, [family_of(name), generic_of(style)])), bool(bold),
                               bool(italic), frozenset(letters))
    return font, has & set(letters)


# ---- the edit ----
def match_letters(line, new):
    """For each new letter: (letter, index of the old letter it came from or None, style)."""
    old = line.text
    a, b = (re.findall(r"\s+|\S+", s) for s in (old, new))
    out, i = [], 0
    for op, i1, i2, j1, j2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        added = "".join(b[j1:j2])
        if op == "equal":
            out += [(c, i + k, line.chars[i + k].style) for k, c in enumerate(added)]
        else:
            near = i if op == "replace" else max(i - 1, 0)
            out += [(c, None, line.chars[near].style) for c in added]
        i += len("".join(a[i1:i2]))
    head = 0
    while head < min(len(old), len(new)) and old[head] == new[head]:
        out[head] = (new[head], head, line.chars[head].style)
        head += 1
    tail = 0
    while tail < min(len(old), len(new)) - head and old[-1 - tail] == new[-1 - tail]:
        k = len(old) - 1 - tail
        out[-1 - tail] = (old[k], k, line.chars[k].style)
        tail += 1
    return out, head, tail


def room_for(page, line, lines):
    """How far the line may reach before it hits other text or the page margin."""
    dx, dy = line.dir
    if max(abs(dx), abs(dy)) < 0.999:   # slanted
        return float("inf")

    def level(box):
        """A box as it is when the page is held so that this line runs from left to right."""
        return (box * pymupdf.Matrix(dx, -dy, dy, dx, 0, 0)).normalize()

    sheet, own, boxes = level(page.rect * page.derotation_matrix), level(line.bbox), [level(o.bbox) for o in lines]
    left = line.origin.x * dx + line.origin.y * dy
    right = left + line.end
    beside = [b.x0 for o, b in zip(lines, boxes) if o is not line and b.x0 >= right - 1
              and min(b.y1, own.y1) - max(b.y0, own.y0) > 0.4 * min(b.height, own.height)]
    if beside:
        limit = min(beside) - 0.6 * line.chars[0].style.size
    else:
        margin = min(b.x0 for b in boxes) - sheet.x0
        limit = min(max([sheet.x1 - margin] + [b.x1 for b in boxes]), sheet.x1 - 5)
    return max(limit, right) - left


def replace_line(snapshot, page_no, line, new, password=""):
    """Return a Result holding an edited copy of the PDF bytes `snapshot`."""

    def load():
        doc = pymupdf.open("pdf", snapshot)
        if doc.needs_pass:
            doc.authenticate(password)
        return doc

    new = re.sub(r"[\r\n\t]+", " ", new).translate(PLAIN)
    if new == line.text:
        raise EditError("The text was not changed.")
    src = load()
    page = src[page_no]
    lines = page_lines(page)
    line = next((o for o in lines if o.text == line.text
                 and abs(o.origin - line.origin) < 0.5), None)
    if line is None:
        raise EditError("That text could not be found on the page any more.")

    letters, head, tail = match_letters(line, new)
    old = line.chars
    if any(line.bbox.intersects(w.rect) for w in page.widgets()):
        raise EditError("This text is inside a form field or a digital signature, "
                        "so it can't be edited here.")
    # Never split a word: search would no longer find it. That also keeps "fi" pairs whole.
    start = line.text.rfind(" ", 0, head) + 1

    # Fonts: once one letter is missing, that style is redrawn from its first letter
    # on, so a word never mixes two fonts.
    fonts, own = {}, {}

    def needed(style):
        return {ord(c) for c, _, st in letters[start:] if st == style}

    def choose_fonts():
        nonlocal start
        changing = True
        while changing:
            changing = False
            for style in {st for _, _, st in letters[start:]}:
                if style.font not in own:
                    own[style.font] = original_font(src, page, style.font)
                if style in fonts and fonts[style] is not own[style.font]:
                    continue   # already on a similar font
                if own[style.font] and needed(style) <= own[style.font][1]:
                    fonts[style] = own[style.font]
                    continue
                fonts[style] = similar_font(style, {ord(c) for c, _, st in letters if st == style})
                first = next((k for k in range(head) if old[k].style == style), start)
                start, changing = min(start, first), True

    choose_fonts()

    # Better still, write the whole line anew, so it stays one line to other programs too.
    # Only when the PDF's own fonts can do it; otherwise the untouched part keeps its look.
    if start:
        for style in {st for _, _, st in letters}:
            if style.font not in own:
                own[style.font] = original_font(src, page, style.font)
        if all(c.isspace() or own[st.font] and ord(c) in own[st.font][1] for c, _, st in letters):
            start = 0
            choose_fonts()

    def paired(k):
        """Whether old letter k shares one glyph with a neighbour, such as "ti"."""
        return old[k].width == 0 or k + 1 < len(old) and old[k + 1].width == 0

    def layout(start, scale):
        x = old[start].x if start < len(old) else line.end
        placed = []
        for j in range(start, len(letters)):
            c, k, st = letters[j]
            font = fonts[st][0]
            same = fonts[st] is own[st.font]
            follows = j + 1 < len(letters) and k is not None and letters[j + 1][1] == k + 1
            if same and follows and not paired(k):
                step = old[k + 1].x - old[k].x
            else:
                step = font.glyph_advance(ord(c)) * st.size + (extra(st, c) if same else 0)
            near = k if k is not None else min(max(j, 0), len(old) - 1)
            y = old[near].y if old[near].style == st else 0
            placed.append((c, st, x, y))
            x += step * scale
        return placed, x

    def extra(style, c):
        """Letter spacing the PDF adds on top of the font's own widths."""
        gaps = [old[k + 1].x - old[k].x - fonts[style][0].glyph_advance(ord(old[k].c)) * style.size
                for k in range(len(old) - 1)
                if old[k].style == style == old[k + 1].style and (old[k].c == " ") == (c == " ")
                and ord(old[k].c) in fonts[style][1] and not paired(k)]
        return median(gaps) if gaps else 0

    scale = 1.0
    placed, end = layout(start, 1)
    limit = room_for(page, line, lines)
    if letters and end > limit + 0.5 and end > line.end + 0.5:
        style = letters[min(start, len(letters) - 1)][2]
        start = min(start, next((k for k in range(start) if old[k].style == style), start))
        choose_fonts()
        x0 = old[start].x if start < len(old) else line.end
        _, end = layout(start, 1)
        scale = (limit - x0) / (end - x0)
        if scale < MIN_SCALE:
            raise EditError("That text is too long to fit in this spot. "
                            "Shorten it, or put part of it on another line.")
        placed, end = layout(start, scale)

    drawn = "".join(c for c, *_ in placed)
    if COMPLEX.search(drawn) or COMPLEX.search(line.text[start:]):
        raise EditError("This language's letters join together, and this app can't "
                        "write them correctly yet.")
    if "\ufffd" in drawn:
        raise EditError("This PDF doesn't say which letters these shapes are, "
                        "so the text can't be edited.")
    lost = sorted({c for c, st, *_ in placed if not c.isspace() and ord(c) not in fonts[st][1]})
    if lost:
        raise EditError("No installed font has: " + " ".join(lost))

    # If what follows the change stays exactly where it was, leave it alone.
    stop = len(old)
    while tail and not old[-tail].c.isspace():
        tail -= 1
    if scale == 1 and tail and start and len(placed) > tail:
        _, _, x, _ = placed[-tail]
        if abs(x - old[-tail].x) < 0.05:
            stop, placed = len(old) - tail, placed[:-tail]

    doc = load()
    if not remove_letters(doc[page_no], line, start, stop):
        raise EditError("This text is built in an unusual way and can't be edited safely. "
                        "Nothing was changed.")
    settle(doc[page_no])
    write_letters(doc[page_no], line, placed, fonts, scale)
    swapped = {fonts[st][0].name for _, st, *_ in placed if fonts[st] is not own[st.font]}
    return Result(doc, scale, sorted(swapped))


def ink(page):
    return Counter(ch.c for ln in page_lines(page) for ch in ln.chars if not ch.c.isspace())


def clear_height(line, lines, size):
    """Offset from the baseline to cut along, touching as few other lines as possible.

    Some fonts claim boxes twice as tall as their letters, reaching into nearby lines.
    """
    usual = -0.2 * size
    if line.dir[0] < 0.999:
        return usual
    others = [o.bbox for o in lines if abs(o.origin - line.origin) > 0.5
              and o.bbox.x0 < line.bbox.x1 and o.bbox.x1 > line.bbox.x0]
    top, height = line.bbox.y0 - line.origin.y, line.bbox.height
    offsets = [usual] + [top + height * n / 20 for n in range(2, 19)]
    return min(offsets, key=lambda d: (
        sum(b.y0 - 0.06 * size < line.origin.y + d < b.y1 + 0.06 * size for b in others),
        abs(d - usual)))


def remove_letters(page, line, start, stop):
    """Take old letters out of the page; False if anything else would go with them."""
    if start >= stop:
        return True
    before, links = ink(page), page.get_links()
    dx, dy = line.dir
    size = max(ch.style.size for ch in line.chars[start:stop])

    def at(x, y):
        return pymupdf.Point(line.origin.x + x * dx - y * dy, line.origin.y + x * dy + y * dx)

    drop, words = clear_height(line, page_lines(page), size), spoken.words_on(page)
    k = start
    while k < stop:   # one thin strip per run on the same height, clear of nearby lines
        m = k
        while m + 1 < stop and abs(line.chars[m + 1].y - line.chars[k].y) < 0.01:
            m += 1
        a, b = line.chars[k], line.chars[m]
        x0, x1 = a.x + a.width * 0.2, b.x + b.width * 0.8
        if x1 > x0:
            hi, lo = a.y + drop - 0.05 * size, a.y + drop + 0.05 * size
            page.add_redact_annot(
                pymupdf.Quad(at(x0, hi), at(x1, hi), at(x0, lo), at(x1, lo)), fill=False)
        k = m + 1
    page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE,
                          graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                          text=pymupdf.PDF_REDACT_TEXT_REMOVE)
    spoken.forget(page, words - spoken.words_on(page))
    spoken.forget_tags(page.parent, [line.text], page)

    left = [(ln["kind"], tuple(round(v) for v in ln["from"])) for ln in page.get_links()]
    for ln in links:   # removing text also drops links lying on it
        if (ln["kind"], tuple(round(v) for v in ln["from"])) not in left:
            page.insert_link(ln)
    gone = Counter(ch.c for ch in line.chars[start:stop] if not ch.c.isspace())
    return ink(page) == before - gone


def write_letters(page, line, placed, fonts, scale):
    dx, dy = line.dir
    o, u = for_writer(page, line.origin), unit(page)
    turn = None if (dx, dy) == (1, 0) else (o, pymupdf.Matrix(dx, -dy, dy, dx, 0, 0))
    k = 0
    while k < len(placed):
        style = placed[k][1]
        writer = pymupdf.TextWriter(page.rect)
        drew = False
        while k < len(placed) and placed[k][1] == style:
            c, _, x, y = placed[k]
            writer.append((o.x + x / u, o.y + y * scale / u), c, font=fonts[style][0],
                          fontsize=style.size * scale / u)
            drew, k = True, k + 1
        if drew:
            rgb = tuple((style.color >> s & 255) / 255 for s in (16, 8, 0))
            writer.write_text(page, color=rgb, opacity=style.alpha / 255, morph=turn)
