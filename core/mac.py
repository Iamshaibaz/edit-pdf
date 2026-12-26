"""What macOS can do by itself: find installed fonts and write PDF/A.

Both are called in the system's own libraries, so nothing has to be installed for them.
"""
import ctypes
from ctypes import POINTER, Structure, byref, c_bool, c_char, c_char_p, c_double, c_int, c_long, c_size_t, c_uint32, c_void_p
from functools import lru_cache

UTF8, DOUBLE, SINT32 = 0x08000100, 13, 3
ITALIC = 1


class Rect(Structure):
    _fields_ = [("x", c_double), ("y", c_double), ("w", c_double), ("h", c_double)]


class Point(Structure):
    _fields_ = [("x", c_double), ("y", c_double)]


@lru_cache(maxsize=None)
def _library(name):
    return ctypes.CDLL(f"/System/Library/Frameworks/{name}.framework/{name}")


@lru_cache(maxsize=None)
def _function(library, name, result, *takes):
    f = getattr(_library(library), name)
    f.restype, f.argtypes = result, takes
    return f


def cf(name, result, *takes):
    return _function("CoreFoundation", name, result, *takes)


def ct(name, result, *takes):
    return _function("CoreText", name, result, *takes)


def cg(name, result, *takes):
    return _function("CoreGraphics", name, result, *takes)


def constant(library, name):
    return c_void_p.in_dll(_library(library), name)


class Kept:
    """Holds on to what the system hands out, and gives all of it back at the end."""

    def __init__(self):
        self.things = []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        for thing in reversed(self.things):
            cf("CFRelease", None, c_void_p)(thing)

    def keep(self, thing):
        if thing:
            self.things.append(thing)
        return thing

    def text(self, value):
        return self.keep(cf("CFStringCreateWithCString", c_void_p, c_void_p, c_char_p, c_uint32)(None, value.encode(), UTF8))

    def number(self, value):
        make = cf("CFNumberCreate", c_void_p, c_void_p, c_long, c_void_p)
        whole = isinstance(value, int)
        return self.keep(make(None, SINT32 if whole else DOUBLE, byref(c_int(value) if whole else c_double(value))))

    def file(self, path):
        raw = str(path).encode()
        make = cf("CFURLCreateFromFileSystemRepresentation", c_void_p, c_void_p, c_char_p, c_long, c_bool)
        return self.keep(make(None, raw, len(raw), False))

    def address(self, uri):
        raw = uri.encode()
        make = cf("CFURLCreateWithBytes", c_void_p, c_void_p, c_char_p, c_long, c_uint32, c_void_p)
        return self.keep(make(None, raw, len(raw), UTF8, None))

    def table(self, pairs):
        calls = [c_void_p(ctypes.addressof(c_char.in_dll(_library("CoreFoundation"), f"kCFTypeDictionary{n}CallBacks"))) for n in ("Key", "Value")]
        made = self.keep(cf("CFDictionaryCreateMutable", c_void_p, c_void_p, c_long, c_void_p, c_void_p)(None, 0, *calls))
        for key, value in pairs:
            if value:
                cf("CFDictionarySetValue", None, c_void_p, c_void_p, c_void_p)(made, key, value)
        return made

    def list(self, values):
        calls = c_void_p(ctypes.addressof(c_char.in_dll(_library("CoreFoundation"), "kCFTypeArrayCallBacks")))
        made = self.keep(cf("CFArrayCreateMutable", c_void_p, c_void_p, c_long, c_void_p)(None, 0, calls))
        for value in values:
            cf("CFArrayAppendValue", None, c_void_p, c_void_p)(made, value)
        return made


def _string(value):
    out = ctypes.create_string_buffer(4096)
    ok = value and cf("CFStringGetCString", c_bool, c_void_p, c_char_p, c_long, c_uint32)(value, out, len(out), UTF8)
    return out.value.decode() if ok else ""


def _path(url):
    out = ctypes.create_string_buffer(4096)
    ok = url and cf("CFURLGetFileSystemRepresentation", c_bool, c_void_p, c_bool, c_char_p, c_long)(url, True, out, len(out))
    return out.value.decode() if ok else ""


# ---- fonts ----
def installed_faces(family):
    """Every style of an installed font family, as (file, PostScript name, weight, width, italic)."""
    with Kept() as k:
        name = constant("CoreText", "kCTFontFamilyNameAttribute")
        want = k.keep(ct("CTFontDescriptorCreateWithAttributes", c_void_p, c_void_p)(k.table([(name, k.text(family))])))
        must = (c_void_p * 1)(name)
        calls = c_void_p(ctypes.addressof(c_char.in_dll(_library("CoreFoundation"), "kCFTypeSetCallBacks")))
        must = k.keep(cf("CFSetCreate", c_void_p, c_void_p, c_void_p, c_long, c_void_p)(None, must, 1, calls))
        found = k.keep(ct("CTFontDescriptorCreateMatchingFontDescriptors", c_void_p, c_void_p, c_void_p)(want, must))
        faces = []
        for n in range(cf("CFArrayGetCount", c_long, c_void_p)(found) if found else 0):
            face = cf("CFArrayGetValueAtIndex", c_void_p, c_void_p, c_long)(found, n)
            part = lambda key: k.keep(ct("CTFontDescriptorCopyAttribute", c_void_p, c_void_p, c_void_p)(face, constant("CoreText", key)))
            traits = part("kCTFontTraitsAttribute")

            def trait(key, kind, holder):
                value = traits and cf("CFDictionaryGetValue", c_void_p, c_void_p, c_void_p)(traits, constant("CoreText", key))
                if value:
                    cf("CFNumberGetValue", c_bool, c_void_p, c_long, c_void_p)(value, kind, byref(holder))
                return holder.value
            faces.append((_path(part("kCTFontURLAttribute")), _string(part("kCTFontNameAttribute")), trait("kCTFontWeightTrait", DOUBLE, c_double(0)),
                          trait("kCTFontWidthTrait", DOUBLE, c_double(0)), bool(trait("kCTFontSymbolicTrait", SINT32, c_int(0)) & ITALIC)))
        return [f for f in faces if f[0]]


def find_font(family, bold=False, italic=False):
    """(file, PostScript name) of the installed style closest to what is asked, or None."""
    faces = installed_faces(family)
    if not faces:
        return None
    best = min(faces, key=lambda f: (abs(f[2] - (0.4 if bold else 0)) + 2 * abs(f[3]) + 3 * (f[4] != bool(italic))))
    return best[:2]


# ---- PDF/A ----
def write_pdfa(source, target, sizes, links, outline, details):
    """Draw every page of `source` into a new PDF/A-2b file.

    `sizes` holds a box per page in PDF units; `links` holds (page, box, address or (page, point));
    `outline` holds nested (title, page counted from 1, children). Points and boxes count from the bottom left.
    """
    with Kept() as k:
        doc = k.keep(cg("CGPDFDocumentCreateWithURL", c_void_p, c_void_p)(k.file(source)))
        if not doc or cg("CGPDFDocumentGetNumberOfPages", c_size_t, c_void_p)(doc) != len(sizes):
            return False
        wanted = [(constant("CoreGraphics", "kCGPDFContextCreatePDFA"), constant("CoreFoundation", "kCFBooleanTrue"))]
        wanted += [(constant("CoreGraphics", f"kCGPDFContext{key.capitalize()}"), k.text(text)) for key, text in details.items() if text]
        paper = k.keep(cg("CGPDFContextCreateWithURL", c_void_p, c_void_p, c_void_p, c_void_p)(k.file(target), None, k.table(wanted)))
        if not paper:
            return False
        spots = {}   # places links lead to have to be named on the page they are on

        def name(page, point):
            return spots.setdefault((page, *(round(v, 1) for v in point)), f"spot{len(spots)}")
        jumps = [(page, box, to if isinstance(to, str) else name(*to), isinstance(to, str)) for page, box, to in links]

        def branch(items):
            made = []
            for title, page, children in items:
                pairs = [(constant("CoreGraphics", "kCGPDFOutlineTitle"), k.text(title or " ")),
                         (constant("CoreGraphics", "kCGPDFOutlineDestination"), k.number(page))]
                if children:
                    pairs.append((constant("CoreGraphics", "kCGPDFOutlineChildren"), branch(children)))
                made.append(k.table(pairs))
            return k.list(made)
        for n, size in enumerate(sizes):
            cg("CGContextBeginPage", None, c_void_p, POINTER(Rect))(paper, byref(Rect(*size)))
            for (page, x, y), spot in spots.items():
                if page == n:
                    cg("CGPDFContextAddDestinationAtPoint", None, c_void_p, c_void_p, Point)(paper, k.text(spot), Point(x, y))
            for page, box, to, web in jumps:
                if page == n and web:
                    address = k.address(to)
                    if address:
                        cg("CGPDFContextSetURLForRect", None, c_void_p, c_void_p, Rect)(paper, address, Rect(*box))
                elif page == n:
                    cg("CGPDFContextSetDestinationForRect", None, c_void_p, c_void_p, Rect)(paper, k.text(to), Rect(*box))
            cg("CGContextDrawPDFPage", None, c_void_p, c_void_p)(paper, cg("CGPDFDocumentGetPage", c_void_p, c_void_p, c_size_t)(doc, n + 1))
            cg("CGContextEndPage", None, c_void_p)(paper)
        if outline:
            root = k.table([(constant("CoreGraphics", "kCGPDFOutlineChildren"), branch(outline))])
            cg("CGPDFContextSetOutline", None, c_void_p, c_void_p)(paper, root)
        cg("CGPDFContextClose", None, c_void_p)(paper)
        return True
