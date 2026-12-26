"""Forget what a PDF says about words that are gone.

A PDF can hold a second, hidden copy of its words (/ActualText, /Alt, /E) for copying, searching and
reading aloud. MuPDF takes the letters off the page but leaves most of these copies.
"""
import re
from collections import Counter
from string import punctuation

KEYS = ("ActualText", "Alt", "E")
STRING = rb"\((?:\\.|[^\\()])*\)|<[0-9A-Fa-f\s]*>"
COPY = re.compile(rb"/(?:ActualText|Alt|E)\s*(" + STRING + rb")", re.S)
INNER = rb"(?:" + STRING + rb"|[^<>()])*"
PART = re.compile(rb"<<(?:" + STRING + rb"|<<" + INNER + rb">>|[^<>()])*>>\s*BDC(\s*EMC)?", re.S)   # the copy stands on the page itself
NAMED = re.compile(rb"/([^\s/<>()\[\]{}%]+)\s+BDC\s*EMC")                           # it stands in a list, and nothing is shown any more
UP = re.compile(r"/P (\d+) \d+ R")
ON = re.compile(r"/(?:Pg|Obj) (\d+) \d+ R")
NOTED = re.compile(r"/(ActualText|Alt|E|T)\s*[(<]")


def words_on(page):
    return Counter(w[4] for w in page.get_text("words"))


def _plain(raw):
    """The words in a string as a page writes it."""
    if raw[:1] == b"<":
        digits = re.sub(rb"[<>\s]", b"", raw).decode()
        data = bytes.fromhex(digits + "0" * (len(digits) % 2))
    else:
        data = re.sub(rb"\\([0-7]{1,3}|.)", lambda m: bytes([int(m[1], 8) & 255]) if m[1].isdigit() else
                      {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f"}.get(m[1], m[1]), raw[1:-1], flags=re.S)
    return data.decode("utf-16" if data[:2] in (b"\xfe\xff", b"\xff\xfe") else
                       "utf-8-sig" if data[:3] == b"\xef\xbb\xbf" else "latin-1", "replace")


def _holds(said, words):
    """Whether a copy holds one of these words. A copy of one or two letters alone may be a syllable needed elsewhere."""
    parts = said.lower().split()
    said = " ".join(parts)
    return any(w in said if len(w) > 2 else len(parts) > 1 and w in parts for w in words)


def _bare(words):
    return {" ".join(w.split()).strip(punctuation).lower() or w for w in words}


def _find(doc, xref, *names):
    """Where to read and write keys of an inner list: (object that holds it, path inside that object)."""
    path = ""
    for name in names:
        kind, value = doc.xref_get_key(xref, path + name)
        xref, path = (int(value.split()[0]), "") if kind == "xref" else (xref, f"{path}{name}/")
    return xref, path


def forget(page, words):
    """Drop the copies on a page that hold one of these words, and those of parts that show nothing any more.

    Not every copy: Hindi and other joining scripts need theirs, or the rest could no longer be searched."""
    doc, words = page.parent, _bare(words)
    empty, forms = set(), {o[0] for o in page.get_xobjects()}

    def part(m):
        return COPY.sub(lambda c: b"" if m[1] or _holds(_plain(c[1]), words) else c[0], m[0])

    for x in {*page.get_contents()} | forms:
        old = doc.xref_stream(x) or b""
        empty |= {name.decode("latin-1") for name in NAMED.findall(old)}
        new = PART.sub(part, old)
        if new != old:
            doc.update_stream(x, new)
    for at in {page.xref} | forms:
        x, path = _find(doc, at, "Resources", "Properties")
        lists = doc.xref_get_key(x, path[:-1])[1] if path else doc.xref_object(x, compressed=True)
        for name in re.findall(r"/([^\s/<>()\[\]{}%]+)\s*(?:<<|\d+ \d+ R)", lists):
            own, inside = _find(doc, x, *path.split("/")[:-1], name)
            for key in KEYS:
                kind, said = doc.xref_get_key(own, inside + key)
                if kind == "string" and (name in empty or _holds(said, words)):
                    doc.xref_set_key(own, inside + key, "null")


def forget_tags(doc, words, page=None):
    """The same for the outline of a tagged PDF: headings, paragraphs, tables and so on.

    With `page`, only for what stands on it: descriptions of pictures on other pages may well use the same words."""
    words = _bare(words)
    if not words or doc.xref_get_key(doc.pdf_catalog(), "StructTreeRoot")[0] == "null":
        return
    tags, near = {}, set()
    for x in range(1, doc.xref_length()):   # there can be many thousands, and reading each key is slow
        tag = doc.xref_object(x, compressed=True)
        if "/S/" in tag:
            tags[x] = tag
    here = page and re.compile(rf"\b{page.xref} 0 R")
    for x in [x for x, tag in tags.items() if page and here.search(tag)]:
        while x in tags and x not in near:   # and the parts it belongs to
            near.add(x)
            up = UP.search(tags[x])
            x = int(up[1]) if up else 0
    for x, tag in tags.items():
        if NOTED.search(tag) and (x in near or not page or "/Pg" not in tag):
            for key in (*KEYS, "T"):
                kind, said = doc.xref_get_key(x, key) if f"/{key}" in tag else ("null", "")
                if kind == "string" and _holds(said, words) and doc.xref_get_key(x, "S")[0] == "name":
                    doc.xref_set_key(x, key, "null")


def forget_pages(doc, gone):
    """The same for what stood on pages, or in notes, that are gone. These are their numbers."""
    if doc.xref_get_key(doc.pdf_catalog(), "StructTreeRoot")[0] == "null":
        return
    lost, kept, notes, above = set(), set(), {}, {}
    for x in range(1, doc.xref_length()):
        tag = doc.xref_object(x, compressed=True)
        if up := UP.search(tag):
            above[x] = int(up[1])
        if found := NOTED.findall(tag):
            notes[x] = found
        for n in ON.findall(tag):
            (lost if int(n) in gone else kept).add(x)

    def parts(tags):
        """These tags and all they are part of."""
        found = set()
        for x in tags:
            while x and x not in found:
                found.add(x)
                x = above.get(x)
        return found
    for x in notes.keys() & (lost | parts(lost) - parts(kept)):
        if doc.xref_get_key(x, "S")[0] == "name":
            for key in notes[x]:
                doc.xref_set_key(x, key, "null")
