"""Installed fonts, cut down to the letters needed so PDFs stay small."""
import io
import logging
import re
import subprocess
from functools import lru_cache

import pymupdf
from fontTools import subset
from fontTools.ttLib import TTCollection, TTFont, newTable
from fontTools.ttLib.tables._c_m_a_p import cmap_format_12

from .system import MAC, libreoffice_app

logging.getLogger("fontTools").setLevel(logging.ERROR)

# Always there, and with letters as wide as on the other system.
FAMILIES = {"Sans": "Arial", "Serif": "Times New Roman", "Mono": "Courier New"} if MAC else \
    {"Sans": "Liberation Sans", "Serif": "Liberation Serif", "Mono": "Liberation Mono"}
# Macs lack these; the twin takes up the same room and comes with LibreOffice.
TWINS = {"Calibri": "Carlito", "Cambria": "Caladea"}

LATIN = frozenset({*range(0x20, 0x180), *range(0x2010, 0x2030), 0x2022, 0x20AC})
# Scripts whose letters join or reorder, so they can't be written letter by letter.
COMPLEX = re.compile("[\u0590-\u109f\u1780-\u17ff\ufb1d-\ufdff\ufe70-\ufeff]")


def with_letter_table(tt, table):
    """Load a fontTools font with this {letter: glyph} table; returns (font, its letters)."""
    # One letter per glyph, the lowest code: the PDF maps each glyph back to one letter.
    lowest = {}
    for uni in sorted(table, reverse=True):
        lowest[table[uni]] = uni
    table = {uni: name for name, uni in lowest.items()}
    sub = cmap_format_12(12)
    sub.platformID, sub.platEncID, sub.language = 3, 10, 0
    sub.format, sub.reserved, sub.length, sub.nGroups = 12, 0, 0, 0
    sub.cmap = table
    tt["cmap"] = newTable("cmap")
    tt["cmap"].tableVersion, tt["cmap"].tables = 0, [sub]
    out = io.BytesIO()
    tt.save(out)
    return pymupdf.Font(fontbuffer=out.getvalue()), set(table)


def open_installed(families, bold, italic):
    """The first installed family in "A,B,C", opened with fontTools."""
    if not MAC:
        pattern = families + ":variable=false" + (":bold" if bold else "") + (":italic" if italic else "")
        path, index = subprocess.run(
            ["fc-match", "-f", "%{file}|%{index}", pattern],
            capture_output=True, text=True, timeout=10, check=True).stdout.split("|")
        return TTFont(path, fontNumber=int(index))
    from .mac import find_font
    office, style = libreoffice_app(), ("Bold" if bold else "") + ("Italic" if italic else "") or "Regular"
    for name in families.split(","):
        for family in filter(None, (name, TWINS.get(name))):
            if found := find_font(family, bold, italic):
                path, face = found
                fonts = TTCollection(path, lazy=True).fonts if path.lower().endswith((".ttc", ".otc")) else [TTFont(path)]
                tt = next(f for f in fonts if len(fonts) == 1 or f["name"].getDebugName(6) == face)
                if "fvar" not in tt:   # one file for all weights can't be cut down to one of them
                    return tt
            file = office and office / f"Contents/Resources/fonts/truetype/{family.replace(' ', '')}-{style}.ttf"
            if file and file.exists():
                return TTFont(file)
    raise LookupError(families)


@lru_cache(maxsize=64)
def installed_font(families, bold=False, italic=False, letters=frozenset()):
    """(font, letters it has) for the first installed family in "A,B,C"."""
    try:
        tt = open_installed(families, bold, italic)
        cut = subset.Subsetter(subset.Options(layout_features=[], name_IDs=["*"], notdef_outline=True))
        cut.populate(unicodes=LATIN | letters)
        cut.subset(tt)
        font, has = with_letter_table(tt, tt.getBestCmap())
    except Exception:   # no such font, or one fontTools can't cut down
        low = families.lower()
        kind = "co" if "mono" in low or "courier" in low else \
            "ti" if "serif" in low.replace("sans serif", "") or "times" in low else "he"
        plain = {"co": "cour", "ti": "tiro", "he": "helv"}[kind]
        font = pymupdf.Font(kind + "bi" if bold and italic else kind + "bo" if bold
                            else kind + "it" if italic else plain)
        has = {u for u in LATIN | letters if font.has_glyph(u)}
    return font, has
