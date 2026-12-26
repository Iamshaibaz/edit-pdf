"""Read a page as a document flows: paragraphs, tables and pictures, in reading order.

Word, Markdown, HTML and e-book export all build on this.
"""
import io
import re
from dataclasses import dataclass, field
from itertools import groupby
from statistics import median

import pymupdf
from PIL import Image

from .upright import upright

BULLET = re.compile(r"^\s*([\u2022\u25cf\u25aa\u25e6\u2023\u2043\uf0b7\u00b7]|[-\u2013*](?=\s)|\(?\d{1,2}[.)](?=\s)|\(?[a-zA-Z][.)](?=\s))\s*")

RIGHT = "\u0590-\u065f\u066d-\u06ef\u06fa-\u08ff\ufb1d-\ufdff\ufe70-\ufefc"   # Hebrew, Arabic, Urdu; their digits run from the left
FROM_RIGHT = re.compile(f"[{RIGHT}]")
PIECE = re.compile(rf"\s+|[{RIGHT}]+|[^\W{RIGHT}](?:[^\s{RIGHT}]*[^\W{RIGHT}])?|.")
NUMBER = re.compile(r"[$\u20ac\u00a3]?\d+(?:[-.,:/\u066b\u066c]\d+)*[%\u066a\u20ac\u00a3\u20aa]?|.", re.S)
MIXED = re.compile(f"[{RIGHT}\u0660-\u0669]")   # MuPDF gives numbers with these digits backwards
UNSORTED = re.compile("[\u0300-\u036f\u0590-\u1cff\ufb1d-\ufdff\ufe70-\ufefc]")   # letters that don't simply follow one another

SIGNS = "Dingbats"   # the font for ticks in forms, which calls a tick "4"
# Unicode has its signs in the same order, except those it had before, such as the dot of a chosen button.
SIGN = {n: n + 0x26e0 for n in range(0x21, 0x7f)} | dict(zip(b"%*+Hlnstuw", "\u260e\u261b\u261e\u2605\u25cf\u25a0\u25b2\u25bc\u25c6\u25d7"))


@dataclass
class Run:
    text: str
    size: float = 11
    bold: bool = False
    italic: bool = False
    color: int = 0
    font: str = ""
    link: str = ""


@dataclass
class Para:
    runs: list
    box: pymupdf.Rect
    align: str = "left"
    indent: float = 0
    tabs: list = field(default_factory=list)
    heading: int = 0
    even: bool = False   # its lines start below each other, so it isn't set to the right

    @property
    def text(self):
        return "".join(r.text for r in self.runs)

    @property
    def size(self):
        return max((r.size for r in self.runs if r.text.strip()), default=11)


@dataclass
class Table:
    rows: list
    box: pymupdf.Rect
    widths: list = field(default_factory=list)


@dataclass
class Picture:
    data: bytes
    ext: str
    box: pymupdf.Rect


def font_name(name):
    name = re.split("[,-]", name.split("+")[-1])[0]
    return re.sub("(?<=[a-z])(?=[A-Z])", " ", re.sub("(PS)?(MT)?$", "", name))


def _runs(line, links):
    runs = []
    for s in line["spans"]:
        text = s["text"].replace("\xad", "-").replace("\xa0", " ")
        middle = pymupdf.Point((s["bbox"][0] + s["bbox"][2]) / 2, (s["bbox"][1] + s["bbox"][3]) / 2)
        white = min(s["color"] >> k & 255 for k in (16, 8, 0)) > 220   # it stood on a dark band, which stays behind
        run = Run(text, round(s["size"] * 2) / 2, bool(s["flags"] & 16) or "bold" in s["font"].lower(),
                  bool(s["flags"] & 2), 0 if white else s["color"], font_name(s["font"]),
                  next((uri for box, uri in links if middle in box), ""))
        _add(runs, run)
    return runs


def _add(runs, run):
    last = runs[-1] if runs else None
    if last and (last.size, last.bold, last.italic, last.color, last.font, last.link) == \
            (run.size, run.bold, run.italic, run.color, run.font, run.link):
        last.text += run.text
    else:
        runs.append(run)


def read_blocks(page, more=0):
    """The text of a page, down to single letters. With flags for more, also pictures and so on."""
    blocks = page.get_text("rawdict", flags=pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_MEDIABOX_CLIP | more)["blocks"]
    lines = [line for b in blocks if b["type"] == 0 for line in b["lines"]]
    if page.rotation:   # MuPDF counts as if the page weren't turned
        spans = [s for line in lines for s in line["spans"]]
        for part in blocks + lines + spans + [c for s in spans for c in s["chars"]]:
            part["bbox"] = tuple(pymupdf.Rect(part["bbox"]) * page.rotation_matrix)
        for line in lines:
            line["dir"] = tuple(pymupdf.Point(line["dir"]) * pymupdf.Matrix(page.rotation))
    for line in lines:
        for s in line["spans"]:
            for c in s["chars"]:   # half a letter can't be written to a file
                c["c"] = "\ufffd" if "\ud800" <= c["c"] <= "\udfff" else c["c"]
            if SIGNS in s["font"]:
                for c in s["chars"]:
                    c["c"] = c["c"].translate(SIGN)
                s["font"], s["signs"] = "", True   # the font knows them by the old names only
            s["text"] = "".join(c["c"] for c in s["chars"])
    texts = [b for b in blocks if b["type"] == 0]
    whole = _words(texts)
    for b in texts:
        back = _from_right(_words([b]), whole)
        for line in b["lines"]:
            line["back"] = back
            if line["dir"][0] > 0.7 and any(MIXED.search(s["text"]) for s in line["spans"]):
                line["spans"] = _reading_order(line["spans"], back)
    return blocks


def _words(blocks):
    return "".join(s["text"] for b in blocks for line in b["lines"] for s in line["spans"])


def _from_right(text, page=None):
    """Whether a text runs from the right. A few words with a foreign name in them go by the rest of the page."""
    if not FROM_RIGHT.search(text):
        return False
    return sum(len(FROM_RIGHT.findall(t)) / (len(re.findall(r"[^\W\d_]", t)) or 1) for t in (text, page or text)) > 0.7


def _reading_order(spans, back):
    """The words of a line in the order they are read, a span each, such as numbers between Hebrew words.

    MuPDF knows how a Hebrew or Arabic word is read, but leaves words and numbers on one line as they stand."""
    parts, runs = [], []
    for s in spans:
        for m in PIECE.finditer(s["text"]):
            letters = [] if m[0].isspace() else s["chars"][m.start():m.end()]
            whole = re.search(r"[^\W\d_]", m[0])
            parts += [(_around(c), whole, s, c) for c in ([letters] if whole else [[c] for c in letters])]
    for part in sorted(parts, key=lambda p: p[0].x0):   # numbers are put together the way they stand
        if not runs or _apart(runs[-1][-1][0], part[0], part[2]):
            runs.append([])
        runs[-1].append(part)
    parts, ways = [], []
    for run in runs:
        for m in NUMBER.finditer("".join(" " if whole else letters[0]["c"] for _, whole, _, letters in run)):
            letters = [c for part in run[m.start():m.end()] for c in part[3]]
            text, before = "".join(c["c"] for c in letters), ways[-1] if ways else None
            parts.append((_around(letters), text, run[m.start()][2], letters))
            # In Hebrew only numbers that follow a foreign word go with it.
            ways.append(True if FROM_RIGHT.match(text) else False if re.search(r"[^\W\d_]", text)
                        else before is not False if back and re.search(r"\d", text) else None)
    for n, way in enumerate(ways):   # signs go with the words on both sides of them
        if way is None:
            after = next((w for w in ways[n:] if w is not None), None)
            ways[n] = after if n and after is ways[n - 1] else back
    groups = [(right, [p for _, p in group]) for right, group in groupby(zip(ways, parts), lambda g: g[0])]
    out, last = [], None
    for right, group in groups[::-1 if back else 1]:
        edges = group[0][0] | group[-1][0]
        for n, (box, text, s, letters) in enumerate(group[::-1 if right else 1]):
            if last and _apart(last, box if n else edges, s):
                letters, text = [{**letters[0], "c": " "}] + letters, " " + text
            out.append({**s, "chars": letters, "text": text, "bbox": tuple(box)})
            last = box
        last = edges
    return out


def _around(letters):
    box = pymupdf.Rect(letters[0]["bbox"])
    for c in letters:
        box |= c["bbox"]
    return box


def _apart(a, b, span):
    return max(a.x0 - b.x1, b.x0 - a.x1) > 0.1 * span["size"]


def _rows(pieces):
    """Pieces of text, as (box, text, from the right), in printed rows from top to bottom, each row in the order it is read."""
    rows = []
    for piece in sorted(pieces, key=lambda p: p[0].y1):
        box, above = piece[0], rows[-1][0][0] if rows else None
        # On the same line, or level with it, such as a large answer beside a small question.
        if rows and min(box.y1 - above.y1, abs(box.y0 + box.y1 - above.y0 - above.y1) / 2) < 0.35 * min(box.height, above.height):
            rows[-1].append(piece)
        else:
            rows.append([piece])
    for row in rows:
        row.sort(key=lambda p: p[0].x0, reverse=any(p[2] for p in row))
    return rows


def read_tables(page, blocks):
    """Tables with drawn borders. Guessing at borderless ones garbles normal text.

    The lines of text that stand in them get the mark "inside"."""
    if not page.get_drawings():
        return []
    found, lines = [], [line for b in blocks if b["type"] == 0 for line in b["lines"]]
    for t in page.find_tables().tables:
        # Not t.extract(): it sorts letters by position, which turns Urdu around and splits Hindi.
        grid, texts, inside = t.rows, {}, []
        for line in lines:
            box = pymupdf.Rect(line["bbox"])
            near = [(r, n, c) for r, row in enumerate(grid) if row.bbox[1] < box.y1 and row.bbox[3] > box.y0
                    for n, c in enumerate(row.cells) if c and c[0] < box.x1 and c[2] > box.x0]
            letters = []
            for c in (c for s in line["spans"] for c in s["chars"] if near):
                x, y = (c["bbox"][0] + c["bbox"][2]) / 2, (c["bbox"][1] + c["bbox"][3]) / 2
                letters.append((c["c"], next(((r, n) for r, n, (x0, y0, x1, y1) in near if x0 <= x < x1 and y0 <= y < y1), None)))
            solid = [cell for c, cell in letters if not c.isspace()]
            # A wrongly guessed edge can run through words beside the table; a line is never torn apart.
            if sum(cell is not None for cell in solid) * 2 <= len(solid):
                continue
            inside.append(line)
            parts, last = {}, next(cell for cell in solid if cell)
            for c, cell in letters:
                last = cell or last
                parts[last] = parts.get(last, "") + c
            for cell, text in parts.items():
                if text.strip():
                    texts.setdefault(cell, []).append((box, " ".join(text.split()), line["back"]))
        rows = [["\n".join(" ".join(p[1] for p in row) for row in _rows(texts.get((r, n), []))) for n in range(t.col_count)]
                for r in range(len(grid))]
        rows = [r for r in rows if any(r)]   # doubled lines look like extra, empty cells
        used = [n for n in range(t.col_count) if any(r[n] for r in rows)]
        rows = [[r[n] for n in used] for r in rows]
        if len(used) > 1 and len(rows) > 1:
            for line in inside:
                line["inside"] = True
            box = pymupdf.Rect(t.bbox)
            lefts = [min((r.cells[n][0] for r in grid if r.cells[n]), default=None) for n in used]
            ends = lefts[1:] + [box.x1]
            good = all(a is not None and b is not None and b - a > 5 for a, b in zip(lefts, ends))
            found.append(Table(rows, box, [b - a for a, b in zip(lefts, ends)] if good else []))
    return found


def read_page(page, pictures=True):
    """Everything on the page as a list of Para, Table and Picture."""
    upright(page)
    links = [(pymupdf.Rect(k["from"]), k["uri"]) for k in page.get_links() if k.get("uri")]
    blocks = read_blocks(page, pymupdf.TEXT_PRESERVE_IMAGES)
    items = read_tables(page, blocks)
    texts = [b for b in blocks if b["type"] == 0]
    left = min((b["bbox"][0] for b in texts), default=0)
    right = max((b["bbox"][2] for b in texts), default=page.rect.width)
    form = bool(page.first_widget)
    for b in blocks:
        box = pymupdf.Rect(b["bbox"])
        if b["type"] == 1:
            if pictures and box.width > 8 and box.height > 8 and b["image"]:
                items.append(Picture(*_as_shown(b), box))
            continue
        for inside, lines in groupby(b["lines"], lambda line: "inside" in line):
            if not inside:   # words close to a table often share a block with its rows
                lines = list(lines)
                # Two questions side by side share a block, but each belongs in front of its own answer.
                level = form and all(abs(line["bbox"][3] - lines[0]["bbox"][3]) < 3 for line in lines)
                for part in [[line] for line in lines] if level else [lines]:
                    items += _paragraphs(part, left, right, links)
    if pictures:
        taken = [(i.box, isinstance(i, Table)) for i in items if not isinstance(i, Para)]
        items += _drawn(page, taken, [line for b in texts for line in b["lines"]])
    width = page.rect.width
    column = _by_column([i.box for i in items], width, _from_right(_words(texts))) if _columns(texts, width) else None
    items.sort(key=lambda i: column(i.box) if column else (round(i.box.y0), i.box.x0))
    for n, b in enumerate(items):   # an answer often stands a little higher than its question
        while n and not column and isinstance(a := items[n - 1], Para) and isinstance(b, Para) \
                and b.box.x1 <= a.box.x0 + 1 and b.box.y0 - a.box.y0 < 0.4 * b.size:
            items[n - 1:n + 1], n = (b, a), n - 1
    return _join_rows(items, left)


def _drawn(page, taken, lines):
    """Charts, diagrams and drawn logos, as pictures. Rules, frames and boxes around words are none."""
    paths = [d for d in page.get_drawings() if abs(d["rect"]) < 0.8 * abs(page.rect)]
    if len(paths) > 2000:   # such as a map; sorting it out would take minutes
        return []
    lines, found = [pymupdf.Rect(line["bbox"]) for line in lines], []
    groups = [box for box in page.cluster_drawings(drawings=paths)
              if min(box.width, box.height) > 20 and abs(box) < 0.8 * abs(page.rect)]   # not the border of a certificate
    for box in sorted(groups, key=lambda r: -abs(r)):
        parts, words = [d for d in paths if d["rect"] in box], [line for line in lines if line.intersects(box)]
        bars = [d for d in parts if min(d["fill"] or [1]) < 0.9 and min(d["rect"].width, d["rect"].height) > 3
                and not any(d["rect"].intersects(line) for line in words)]
        if (len(bars) > 2 or any(map(_curved, parts))) \
                and (not words or len(parts) > 2 and sum(abs(box & line) for line in words) < 0.15 * abs(box)) \
                and not any(abs(box & t) > 0.5 * abs(box) or box.intersects(t) and table for t, table in taken) \
                and not any(box in other.box for other in found):
            box = (box + (-1, -1, 1, 1)) & page.rect
            pix = page.get_pixmap(clip=box, dpi=200)
            if not pix.is_unicolor:   # white on white
                found.append(Picture(pix.tobytes("png"), "png", box))
    return found


def _curved(path):
    """Curves and slanted lines, but not just a box with round corners."""
    lines = [i for i in path["items"] if i[0] == "l"]
    return any(min(abs(a.x - b.x), abs(a.y - b.y)) > 2 for _, a, b in lines) \
        or any(i[0] == "c" for i in path["items"]) and not (lines and len(path["items"]) < 10)


def _as_shown(b):
    """The data of a picture, turned and mirrored as on the page, with see-through parts kept."""
    a, down, right, d = b["transform"][:4]
    lying = abs(down) > abs(a)
    across, down = (right, down) if lying else (a, d)
    stencil = not b["colorspace"] and b["bpc"] == 1   # many scans only say where the ink is
    if not (lying or across < 0 or down < 0 or b.get("mask") or stencil):
        return b["image"], b["ext"]
    try:
        pix = pymupdf.Pixmap(b["image"])
        if pix.colorspace and pix.colorspace.n > 3:
            pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
        mode = {1: "L", 3: "RGB"}.get(pix.n)   # a PNG of a whole scan takes a second
        im = Image.frombytes(mode, (pix.width, pix.height), pix.samples) if mode else Image.open(io.BytesIO(pix.tobytes("png")))
        if stencil:
            im = Image.merge("LA", (Image.new("L", im.size), im.convert("L")))
        if b.get("mask"):
            mask = Image.open(io.BytesIO(pymupdf.Pixmap(b["mask"]).tobytes("png"))).convert("L")
            im = im.convert("RGB").resize(max(im.size, mask.size))
            im.putalpha(mask.resize(im.size))
        for wanted, way in ((lying, Image.Transpose.TRANSPOSE), (across < 0, Image.Transpose.FLIP_LEFT_RIGHT),
                            (down < 0, Image.Transpose.FLIP_TOP_BOTTOM)):
            im = im.transpose(way) if wanted else im
        photo = b["ext"] in ("jpeg", "jpg") and im.mode in ("L", "RGB")   # as a PNG a scan gets many times larger
        out = io.BytesIO()
        im.save(out, "JPEG" if photo else "PNG", **({"quality": 92} if photo else {}))
        return out.getvalue(), "jpeg" if photo else "png"
    except Exception:   # better as it is stored than not at all
        return b["image"], b["ext"]


def _side(box, width):
    """0 for the left column, 1 for the right one, -1 for what runs across the middle."""
    return 0 if box[2] <= width / 2 + 5 else 1 if box[0] >= width / 2 - 5 else -1


def _columns(texts, width, sure=False):
    """Two columns: plenty of blocks on both halves, and hardly any other text but a title or an abstract."""
    sides = [_side(b["bbox"], width) for b in texts]
    tall = [(side, b) for side, b in zip(sides, texts) if side >= 0 and len(b["lines"]) > 2]
    broad = [(side, b) for side, b in tall if b["bbox"][2] - b["bbox"][0] > 0.3 * width]   # not addresses or prices
    if _both(broad) and sum(len(b["lines"]) for _, b in broad) > 0.7 * sum(len(b["lines"]) for b in texts):
        return True
    return not sure and _both(tall) and sides.count(-1) <= 1


def _both(blocks):
    return all(sum(side == n for side, _ in blocks) > 1 for n in (0, 1))


def _by_column(boxes, width, back):
    """Sorts by column, from the right in Hebrew or Arabic. Whatever runs across the middle ends the columns above it."""
    tops = [box[1] for box in boxes if _side(box, width) < 0]

    def key(box):
        side = _side(box, width)
        return sum(y <= box[1] for y in tops), 1 - side if back and side >= 0 else side, round(box[1]), box[0]
    return key


def _paragraphs(lines, left, right, links):
    rows = []   # lines printed on the same height belong together, tabs between them
    for line in lines:
        if not "".join(s["text"] for s in line["spans"]).strip():
            continue
        box = pymupdf.Rect(line["bbox"])
        if rows and abs(rows[-1][0].y1 - box.y1) < 0.35 * box.height and box.x0 >= rows[-1][0].x1 - 1:
            rows[-1][1].append((box, _runs(line, links)))
            rows[-1][0] |= box
        else:
            rows.append([pymupdf.Rect(box), [(box, _runs(line, links))]])
    paras, width = [], max((r[0].x1 for r in rows), default=0)
    for box, parts in rows:
        runs, tabs = list(parts[0][1]), []
        for before, part in zip(parts, parts[1:]):
            if part[0].x0 - before[0].x1 > 1.2 * part[1][0].size:
                runs.append(Run("\t", part[1][0].size))
                tabs.append(part[0].x0 - left)
            elif not runs[-1].text.endswith(" "):
                runs[-1].text += " "
            for r in part[1]:
                _add(runs, r)
        text = "".join(r.text for r in runs)
        last = paras[-1] if paras else None
        # The line above ran to the edge, so this one carries on the same sentence.
        first_word = text.split(maxsplit=1)[0] if text.split() else ""
        room = width - last.box.x1 if last else 0
        if last and not tabs and not last.tabs and not BULLET.match(text) \
                and abs(last.size - max(r.size for r in runs)) < 1 \
                and last.runs[-1].bold == runs[0].bold \
                and room < len(first_word) * 0.55 * last.size + 2:
            tail = last.runs[-1]
            if re.search(r"[a-z]-$", tail.text) and text[:1].islower():
                tail.text = tail.text[:-1]
            elif not tail.text.endswith(" "):
                tail.text += " "
            for r in runs:
                _add(last.runs, r)
            last.even = abs(box.x0 - last.box.x0) < 1
            last.box = pymupdf.Rect(last.box.x0, last.box.y0, width, box.y1)
        else:
            paras.append(Para(runs, pymupdf.Rect(box), tabs=tabs))
    for p in paras:
        gap_l, gap_r = p.box.x0 - left, right - p.box.x1
        if gap_l > 20 and abs(gap_l - gap_r) < 6:
            p.align = "center"
        elif gap_l > 0.4 * (right - left) and gap_r < 3 and not p.even:
            p.align = "right"
        else:
            p.indent = max(0, gap_l)
    return paras


def _join_rows(items, left):
    """A bullet or a right-hand date is often a block of its own beside its text."""
    out = []
    for item in items:
        last = out[-1] if out else None
        if isinstance(item, Para) and isinstance(last, Para) and item.box.x0 >= last.box.x1 - 1 \
                and abs(item.box.y0 - last.box.y0) < 0.4 * item.size and not last.box.height > 2.5 * last.size:
            gap = item.box.x0 - last.box.x1
            if BULLET.fullmatch(last.text + " ") or gap < item.size:
                last.runs[-1].text = last.runs[-1].text.rstrip() + " "
            else:
                last.runs.append(Run("\t", item.size))
                last.tabs.append(item.box.x0 - left)
            last.align, last.indent = "left", max(0, last.box.x0 - left)
            last.runs += item.runs
            last.box |= item.box
        else:
            out.append(item)
    return out


def mark_headings(pages):
    """Decide headings from sizes across the whole document."""
    paras = [i for items in pages for i in items if isinstance(i, Para) and i.text.strip()]
    if not paras:
        return
    sizes = [p.size for p in paras for _ in range(max(1, len(p.text) // 20))]
    body = median(sizes)
    steps = sorted({p.size for p in paras if p.size > body * 1.15 and len(p.text) < 160}, reverse=True)
    for p in paras:
        if p.size in steps and not BULLET.match(p.text):
            p.heading = min(steps.index(p.size) + 1, 4)


def plain_text(page):
    """The words of a page, two columns one after the other. Only looks at the page, also when it is turned."""
    width, flags = page.rect.width, pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_MEDIABOX_CLIP
    texts = [{"bbox": b[:4], "lines": b[4].splitlines()} for b in page.get_text("blocks", flags=flags)]
    # sort=True would straighten a turned page in the open document, turn Urdu around and drop the vowel signs of Hindi.
    plain = not page.rotation and not UNSORTED.search("".join(line for b in texts for line in b["lines"]))
    if plain and not _columns(texts, width, sure=True) and not _odd(page, texts):   # reading single letters takes much longer
        return page.get_text(sort=True)
    texts = read_blocks(page, pymupdf.TEXT_CID_FOR_UNKNOWN_UNICODE)
    parts = [("", texts)]
    if _columns(texts, width, sure=True):
        column = _by_column([b["bbox"] for b in texts], width, _from_right(_words(texts)))
        parts = groupby(sorted(texts, key=lambda b: column(b["bbox"])), lambda b: column(b["bbox"])[:2])
    return "\n\n".join(_printed([line for b in blocks for line in b["lines"]]) for _, blocks in parts)


def _odd(page, texts):
    """Has ticks, or runs up, down or upside down, so that sorting would strew its words over the page."""
    if page.first_widget or any(SIGNS in f[3] for f in page.get_fonts()):
        return True
    most = max(texts, key=lambda b: len("".join(b["lines"])), default=None)   # looking at all of them takes longer
    lines = [line for b in page.get_text("dict", clip=most["bbox"], flags=0)["blocks"] for line in b["lines"]] if most else []
    return sum(line["dir"][0] < 0.7 for line in lines) > len(lines) / 2


def _printed(lines):
    """Lines of text the way they stand on the page, upright ones at the end."""
    flat, turned = [], []
    for line in lines:
        text = "".join(s["text"] for s in line["spans"]).strip()
        if text:
            (flat if line["dir"][0] > 0.7 else turned).append((pymupdf.Rect(line["bbox"]), text, line["back"]))
    out, below, left = [], None, min((p[0].x0 for p in flat), default=0)
    letter = max(1, median(p[0].width / len(p[1]) for p in flat)) if flat else 1
    for row in _rows(flat):
        top, line, last = min(p[0].y0 for p in row), "", None
        if below is not None and top - below > 0.6 * row[0][0].height:
            out.append("")
        below = max(p[0].y1 for p in row)
        back = any(p[2] for p in row)
        for box, text, _ in row:
            if back:
                gap = (last.x0 - box.x1) / letter if last else 0
            else:
                gap = (box.x0 - left) / letter - len(line)
            line += " " * max(round(gap), 1 if last else 0) + text
            last = box
        out.append(line)
    return "\n".join(out + [p[1] for p in turned])


def table_rows(page):
    """The page as spreadsheet rows: real tables, else text lined up in columns."""
    upright(page)
    blocks = read_blocks(page)
    tables = read_tables(page, blocks)
    if tables:
        return [t.rows for t in tables]
    lines, whole, spans = {}, _words(blocks), [s for b in blocks for line in b["lines"] for s in line["spans"]]
    signs = [s["bbox"] for s in spans if "signs" in s]
    for x0, y0, x1, y1, word, *_ in sorted(page.get_text("words"), key=lambda w: (w[3], w[0])):
        if any(a < (x0 + x1) / 2 < c and b < (y0 + y1) / 2 < d for a, b, c, d in signs):
            word = word.translate(SIGN)
        key = next((k for k in lines if abs(k - y1) < 0.4 * (y1 - y0)), y1)
        lines.setdefault(key, []).append((x0, x1, word, y1 - y0))
    cells = []
    for y in sorted(lines):
        row = []
        for x0, x1, word, h in sorted(lines[y]):
            if row and x0 - row[-1][1] < 0.6 * h:
                row[-1] = (row[-1][0], x1, row[-1][2] + " " + word)
            else:
                row.append((x0, x1, word))
        for n, (x0, x1, text) in enumerate(row):
            if MIXED.search(text):
                inside = [s for s in spans if abs(s["bbox"][3] - y) < 0.4 * s["size"] and x0 <= (s["bbox"][0] + s["bbox"][2]) / 2 <= x1]
                ordered = "".join(s["text"] for s in _reading_order(inside, _from_right(text, whole)))
                if len("".join(ordered.split())) >= len("".join(text.split())):   # better in the wrong order than lost
                    row[n] = x0, x1, ordered
        cells.append(row)
    # Columns are the gaps no cell of a multi-cell row reaches into.
    spans = sorted((c[0], c[1]) for row in cells if len(row) > 1 for c in row)
    columns = []
    for a, b in spans:
        if columns and a < columns[-1][1] + 1:
            columns[-1][1] = max(columns[-1][1], b)
        else:
            columns.append([a, b])
    rows = []
    for row in cells:
        out = [""] * max(1, len(columns))
        for x0, _, text in row:
            k = max((n for n, c in enumerate(columns) if x0 >= c[0] - 2), default=0)
            out[k] = (out[k] + " " + text).strip()
        rows.append(out)
    return [rows] if rows else []
