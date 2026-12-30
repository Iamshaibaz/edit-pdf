"""Turn a PDF into other kinds of file."""
import csv
import html
import io
import re
import uuid
import zipfile
from collections import Counter
from pathlib import Path

import pymupdf

from .flow import BULLET, Para, Picture, Table, mark_headings, plain_text, read_blocks, read_page, table_rows
from .job import ToolError, only_pictures, page_list
from .pages import ghostscript
from .system import MAC
from .upright import upright


def _need_text(job, path, doc):
    if not any(p.get_text().strip() for p in doc):
        raise ToolError(f"{path.name} is a scan: its pages are pictures. "
                        "Run OCR PDF on it first, then convert the result.")
    empty = sum(not p.get_text().strip() and bool(p.get_images()) for p in doc)
    if empty:
        job.note(f"{path.name}: {only_pictures(empty)} without text. OCR PDF can read text in pictures.")


def _read(job, path, doc, pictures=True):
    pages = []
    for page in doc:
        job.progress(page.number / len(doc) * 0.8, f"Reading page {page.number + 1} of {len(doc)}")
        pages.append(read_page(page, pictures))
    mark_headings(pages)
    return pages


# XML-based formats refuse control characters.
def _safe(text):
    return re.sub("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff\ud800-\udfff]", "", text)


def _png(data):
    """Office apps read few picture types; PNG always works."""
    pix = pymupdf.Pixmap(data)
    if pix.colorspace and pix.colorspace.n > 3:
        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
    return pix.tobytes("png")


def _picture(p):
    return p.data if p.ext in ("png", "jpeg", "jpg") else _png(p.data)


def _word_picture(p):
    """python-docx refuses JPEGs that start like those of many scanners and of Adobe's programs."""
    data = _picture(p)
    if data[:2] != b"\xff\xd8" or data[6:10] in (b"JFIF", b"Exif"):
        return data
    pix = pymupdf.Pixmap(data)
    if pix.colorspace and pix.colorspace.n > 3:
        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
    return pix.tobytes("jpg", jpg_quality=95)


# ---- office ----
def build_docx(job, path, doc):
    import docx
    from docx.enum.section import WD_SECTION
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.opc.constants import RELATIONSHIP_TYPE
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt, RGBColor

    word = docx.Document()
    normal = word.styles["Normal"]
    normal.paragraph_format.space_after = normal.paragraph_format.space_before = Pt(0)
    normal.paragraph_format.line_spacing = 1.0

    def add_run(para, run):
        r = para.add_run(_safe(run.text))
        r.font.size, r.bold, r.italic = Pt(run.size), run.bold or None, run.italic or None
        if run.font and not run.font.lower().startswith("fon"):
            r.font.name = run.font
        if run.color:
            r.font.color.rgb = RGBColor(*(run.color >> s & 255 for s in (16, 8, 0)))
        if run.link:
            link = OxmlElement("w:hyperlink")
            link.set(qn("r:id"), para.part.relate_to(run.link, RELATIONSHIP_TYPE.HYPERLINK, is_external=True))
            para._p.append(link)
            link.append(r._r)

    pages = _read(job, path, doc)
    # Table cells carry no style of their own, so they use the document's usual one.
    usual = Counter()
    for run in (r for items in pages for i in items if isinstance(i, Para) for r in i.runs):
        usual[run.font, run.size] += len(run.text)
    if usual:
        (font, points), _ = usual.most_common(1)[0]
        normal.font.size = Pt(points)
        if font and not font.lower().startswith("fon"):
            normal.font.name = font
    size = None
    for page, items in zip(doc, pages):
        boxes = [i.box for i in items]
        rect = page.rect
        margins = (min([b.x0 for b in boxes] + [72]), min([b.y0 for b in boxes] + [72]),
                   min([rect.width - max((b.x1 for b in boxes), default=0)] + [72]),
                   min([rect.height - max((b.y1 for b in boxes), default=0)] + [60]))
        section = word.sections[0] if size is None else word.add_section(WD_SECTION.NEW_PAGE)
        size = (rect.width, rect.height)
        section.page_width, section.page_height = Pt(size[0]), Pt(size[1])
        section.left_margin, section.top_margin, section.right_margin, section.bottom_margin = \
            (Pt(max(m, 14)) for m in margins)
        section.header_distance = section.footer_distance = Pt(10)
        room = rect.width - max(margins[0], 14) - max(margins[2], 14)
        above = margins[1]
        for item in items:
            gap = Pt(min(max(0, item.box.y0 - above), 60))
            above = item.box.y1
            if isinstance(item, Table):
                word.add_paragraph().paragraph_format.space_before = gap
                table = word.add_table(len(item.rows), max(len(r) for r in item.rows), style="Table Grid")
                if item.widths:
                    table.autofit = False
                    # Word's usual cell padding would squeeze text that fitted in the PDF.
                    padding = OxmlElement("w:tblCellMar")
                    for side in ("left", "right"):
                        edge = OxmlElement(f"w:{side}")
                        edge.set(qn("w:w"), "40")
                        edge.set(qn("w:type"), "dxa")
                        padding.append(edge)
                    look = table._tbl.tblPr.find(qn("w:tblLook"))
                    look.addprevious(padding) if look is not None else table._tbl.tblPr.append(padding)
                    for column, width in zip(table.columns, item.widths):
                        column.width = Pt(width)
                        for cell in column.cells:
                            cell.width = Pt(width)
                for cells, row in zip(table.rows, item.rows):
                    for cell, text in zip(cells.cells, row):
                        cell.text = _safe(text)
                continue
            para = word.add_paragraph()
            para.paragraph_format.space_before = gap
            if isinstance(item, Picture):
                try:
                    para.add_run().add_picture(io.BytesIO(_word_picture(item)), width=Pt(min(item.box.width, room)))
                except Exception:
                    job.note("A picture in an unusual format was left out.")
                para.paragraph_format.left_indent = Pt(max(0, item.box.x0 - margins[0]))
                continue
            if item.heading:
                para.style = word.styles[f"Heading {item.heading}"]
                para.paragraph_format.space_after = Pt(0)
                para.paragraph_format.space_before = gap
                for run in item.runs:   # a heading style would turn black text blue
                    run.color = run.color or 0x010101
            para.alignment = {"center": WD_ALIGN_PARAGRAPH.CENTER, "right": WD_ALIGN_PARAGRAPH.RIGHT}.get(item.align)
            if item.align == "left" and item.indent > 1:
                para.paragraph_format.left_indent = Pt(item.indent)
            for tab in item.tabs:
                para.paragraph_format.tab_stops.add_tab_stop(Pt(tab))
            for run in item.runs:
                add_run(para, run)
    out = io.BytesIO()
    word.save(out)
    return out.getvalue()


def to_word(job):
    from .to_pdf import office
    kind = job.get("format", "docx")
    for path, doc in job.each_pdf():
        _need_text(job, path, doc)
        data = build_docx(job, path, doc)
        if kind == "docx":
            job.write(job.out(path, "", ".docx"), data)
        else:
            temp = job.temp / f"{path.stem}.docx"
            temp.write_bytes(data)
            job.write(job.out(path, "", f".{kind}"), office(job, temp, kind).read_bytes())


def to_powerpoint(job):
    import pptx
    from pptx.dml.color import RGBColor
    from pptx.oxml.ns import qn
    from pptx.util import Pt

    for path, doc in job.each_pdf():
        deck = pptx.Presentation()
        first = doc[0].rect
        deck.slide_width, deck.slide_height = Pt(first.width), Pt(first.height)
        plain = job.open(path)
        plain.bake()   # form answers become part of the page, so their words can be taken off it too
        for page in doc:
            job.progress(page.number / len(doc), f"Slide {page.number + 1} of {len(doc)}")
            upright(page)
            scale = min(first.width / page.rect.width, first.height / page.rect.height)
            slide = deck.slides.add_slide(deck.slide_layouts[6])
            blocks = read_blocks(page)
            back = plain[page.number]   # everything but the text becomes the backdrop
            upright(back)
            if blocks:
                back.add_redact_annot(back.rect, fill=False)
                back.apply_redactions(images=0, graphics=0, text=0)
            pix = back.get_pixmap(dpi=150)
            if pix.samples.count(255) < len(pix.samples):   # not all white; is_unicolor takes a second for each empty page
                slide.shapes.add_picture(io.BytesIO(pix.tobytes("png")), 0, 0,
                                         Pt(page.rect.width * scale), Pt(page.rect.height * scale))
            for b in blocks:
                for line in b["lines"]:
                    if not "".join(s["text"] for s in line["spans"]).strip():
                        continue
                    x0, y0, x1, y1 = (v * scale for v in line["bbox"])
                    turn = {(0, 1): 90, (0, -1): 270}.get(tuple(round(v) for v in line["dir"]), 0)
                    if turn:   # a slide wants the box as it was before it was turned about its middle
                        x, y = (x0 + x1) / 2 - 3, (y0 + y1) / 2 + (3 if turn == 90 else -3)
                        half, high = (y1 - y0) / 2, (x1 - x0) / 2
                        x0, y0, x1, y1 = x - half, y - high, x + half, y + high
                    shape = slide.shapes.add_textbox(Pt(x0), Pt(y0), Pt(x1 - x0 + 6), Pt(y1 - y0))
                    shape.rotation, frame = turn, shape.text_frame
                    frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
                    frame.word_wrap = False
                    for s in line["spans"]:
                        run = frame.paragraphs[0].add_run()
                        run.text = _safe(s["text"].replace("\xa0", " "))
                        run.font.size = Pt(max(1, round(s["size"] * scale, 1)))
                        run.font.bold, run.font.italic = bool(s["flags"] & 16), bool(s["flags"] & 2)
                        run.font.color.rgb = RGBColor(*(s["color"] >> k & 255 for k in (16, 8, 0)))
                        if not s["alpha"]:   # words that OCR laid over a scan can be searched, but aren't seen twice
                            shade = run._r.find(".//" + qn("a:srgbClr"))
                            shade.append(shade.makeelement(qn("a:alpha"), {"val": "0"}))
        out = io.BytesIO()
        deck.save(out)
        job.write(job.out(path, "", ".pptx"), out.getvalue())


COMMA = re.compile(r"\D{0,4}\d{1,3}((\.?\d{3})*,\d\d?|(\.\d{3}){2,})[^\d,]{0,4}")   # 12,50 or 1.250,00 or 1.250.000
POINT = re.compile(r"\D{0,4}\d{1,3}((,?\d{3})*\.\d\d?|(,\d{3}){2,})[^\d.]{0,4}")   # 12.50 or 1,250.00 or 1,250,000


def _number(text, commas, points):
    """Numbers become numbers; codes such as 007 or phone numbers stay text.

    Where most decimals have a comma, 1.250 and 1,250 can each mean two things, so only plain digits are safe."""
    t = text.strip().replace("\u2212", "-")
    kind = r"0|[1-9]\d{0,14}" if commas > points else r"(0|[1-9]\d{0,14}|[1-9]\d{0,2}(,\d{3})+|[1-9]\d?(,\d{2})+,\d{3})(\.\d+)?"
    if re.fullmatch(f"-?({kind})", t) and not (commas and re.fullmatch(r"-?\d{1,3}\.\d{3}", t)):
        value = float(t.replace(",", ""))
        return int(value) if value.is_integer() and "." not in t else value
    return text


def to_excel(job):
    import openpyxl
    from openpyxl.styles import Alignment, Font
    from openpyxl.utils import get_column_letter

    for path, doc in job.each_pdf():
        _need_text(job, path, doc)
        book = openpyxl.Workbook()
        book.remove(book.active)
        pages = []
        for page in doc:
            job.progress(page.number / len(doc), f"Page {page.number + 1} of {len(doc)}")
            pages.append(table_rows(page))
        cells = [text.strip() for tables in pages for rows in tables for row in rows for text in row]
        commas, points = (sum(bool(kind.fullmatch(t)) for t in cells) for kind in (COMMA, POINT))
        for n, tables in enumerate(pages, 1):
            for k, rows in enumerate(tables):
                sheet = book.create_sheet(f"Page {n}" + (f" table {k + 1}" if len(tables) > 1 else ""))
                for r, row in enumerate(rows, 1):
                    for c, text in enumerate(row, 1):
                        cell = sheet.cell(r, c)
                        value = _number(_safe(text), commas, points)
                        cell.value = value
                        if isinstance(value, str):
                            cell.data_type = "s"   # text starting with = must not become a formula
                            cell.alignment = Alignment(wrap_text="\n" in value, vertical="top")
                        if r == 1:
                            cell.font = Font(bold=True)
                for c in range(1, max(len(r) for r in rows) + 1):
                    longest = max((len(line) for r in rows if c <= len(r) for line in r[c - 1].split("\n")), default=8)
                    sheet.column_dimensions[get_column_letter(c)].width = min(max(longest + 2, 9), 60)
        out = io.BytesIO()
        book.save(out)
        job.write(job.out(path, "", ".xlsx"), out.getvalue())


def to_csv(job):
    for path, doc in job.each_pdf():
        _need_text(job, path, doc)
        out = io.StringIO()
        writer = csv.writer(out)
        for page in doc:
            for rows in table_rows(page):
                writer.writerows(rows)
        job.write(job.out(path, "", ".csv"), "\ufeff" + out.getvalue())   # the mark makes Excel read UTF-8


# ---- pictures ----
def to_images(job):
    from PIL import Image
    from PIL.TiffImagePlugin import AppendingTiffWriter
    kind, dpi = job["format"], int(job["dpi"])
    for path, doc in job.each_pdf():
        pages = page_list(job["pages"], len(doc))
        many = len(pages) > 1 and kind != "tiff"
        folder, keep = (job.out_folder(path, " images") if many else None), job.folder
        job.folder = folder or keep
        whole = io.BytesIO()
        tiff = AppendingTiffWriter(whole)
        for k, n in enumerate(pages):
            job.progress(k / len(pages), f"Page {n + 1} of {len(doc)}")
            target = job.out(path, f" - {n + 1:0{len(str(len(doc)))}}" if many else "", f".{kind}")
            if kind == "svg":
                job.write(target, doc[n].get_svg_image())
                continue
            pix = doc[n].get_pixmap(dpi=dpi)
            if kind in ("png", "jpg"):
                job.write(target, pix.tobytes("png") if kind == "png" else pix.tobytes("jpg", jpg_quality=92))
                continue
            im = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            if kind == "tiff":
                im.save(tiff, "TIFF", compression="tiff_lzw", dpi=(dpi, dpi))   # one by one: they are too big to keep
                tiff.newFrame()
                continue
            out = io.BytesIO()
            im.save(out, kind.upper(), **({"quality": 90} if kind == "webp" else {}))
            job.write(target, out.getvalue())
        if kind == "tiff":
            tiff.close()
            job.write(job.out(path, "", ".tiff"), whole.getvalue())
        job.folder = keep


def extract_images(job):
    for path, doc in job.each_pdf():
        seen, found = set(), []
        for page in doc:
            for info in page.get_images(full=True):
                xref, mask = info[0], info[1]
                if xref in seen:
                    continue
                seen.add(xref)
                image = doc.extract_image(xref)
                if not image or image["width"] < 8 or image["height"] < 8:
                    continue
                if mask:   # see-through pictures keep their soft edges
                    pix = pymupdf.Pixmap(doc, xref)
                    if pix.colorspace and pix.colorspace.n > 3:
                        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
                    try:
                        found.append((pymupdf.Pixmap(pix, pymupdf.Pixmap(doc, mask)).tobytes("png"), "png"))
                        continue
                    except Exception:
                        pass
                found.append((image["image"], image["ext"]) if image["ext"] in ("png", "jpeg", "jpg")
                             else (_png(image["image"]), "png"))
        if not found:
            job.note(f"{path.name} has no pictures in it.")
            continue
        folder, keep = job.out_folder(path, " pictures"), job.folder
        job.folder = folder
        for n, (data, ext) in enumerate(found, 1):
            job.write(job.out(path, f" - picture {n}", "." + ext.replace("jpeg", "jpg")), data)
        job.folder = keep


# ---- text ----
def to_text(job):
    for path, doc in job.each_pdf():
        _need_text(job, path, doc)
        job.write(job.out(path, "", ".txt"), "\n\f\n".join(plain_text(upright(p)).strip() for p in doc) + "\n")


def _md(text):
    """Text whose signs have no meaning in Markdown."""
    return re.sub(r"([\\`*_\[\]<>])", r"\\\1", text)


def _md_runs(runs):
    out = ""
    for r in runs:
        text = _md(r.text.replace("\t", "  "))
        core = text.strip()
        if core:
            mark = "**" * r.bold + "*" * r.italic
            shown = f"{mark}{core}{mark[::-1]}"
            shown = f"[{shown}]({r.link})" if r.link else shown
            text = text[:len(text) - len(text.lstrip())] + shown + text[len(text.rstrip()):]
        out += text
    return out.strip()


def markdown(job, path, doc):
    out = []
    for items in _read(job, path, doc, pictures=False):
        for item in items:
            if isinstance(item, Table):
                rows = [[_md(c).replace("|", "\\|").replace("\n", "<br>") for c in r] for r in item.rows]
                out.append("\n".join("| " + " | ".join(r) + " |" for r in
                                     [rows[0], ["---"] * len(rows[0]), *rows[1:]]))
            elif isinstance(item, Para) and item.text.strip():
                if item.heading:
                    out.append("#" * item.heading + " " + re.sub(r"\*\*", "", _md_runs(item.runs)))
                    continue
                text, bullet = _md_runs(item.runs), BULLET.match(item.text)
                if bullet:
                    mark = bullet[1]
                    body = text.split(mark, 1)[-1].lstrip("* ") if mark in text else text
                    number = re.fullmatch(r"(\d+)[.)]", mark)
                    text = f"{number[1]}. {body}" if number else f"- {body}" if not mark[0].isalnum() and mark[0] != "(" else text
                out.append(text)
    return "\n\n".join(out) + "\n"


def to_markdown(job):
    for path, doc in job.each_pdf():
        _need_text(job, path, doc)
        job.write(job.out(path, "", ".md"), markdown(job, path, doc))


def _html_items(items, picture):
    parts = []
    for item in items:
        if isinstance(item, Table):
            parts.append("<table>" + "".join("<tr>" + "".join(
                f"<td>{html.escape(_safe(c)).replace(chr(10), '<br/>')}</td>" for c in row) + "</tr>"
                for row in item.rows) + "</table>")
        elif isinstance(item, Picture):
            parts.append(f'<p><img src="{picture(item)}" alt=""/></p>')
        elif item.text.strip():
            text = ""
            for r in item.runs:
                t = html.escape(_safe(r.text)).replace("\t", " &#160; ")
                for tag, on in (("b", r.bold and not item.heading), ("i", r.italic)):
                    t = f"<{tag}>{t}</{tag}>" if on else t
                t = f'<span style="color:#{r.color:06x}">{t}</span>' if r.color else t
                text += f'<a href="{html.escape(r.link)}">{t}</a>' if r.link else t
            tag = f"h{item.heading}" if item.heading else "p"
            align = f' style="text-align:{item.align}"' if item.align != "left" else ""
            parts.append(f"<{tag}{align}>{text}</{tag}>")
    return "\n".join(parts)


CSS = ("body{font-family:sans-serif;line-height:1.5;max-width:46em;margin:2em auto;padding:0 1em}"
       "table{border-collapse:collapse}td{border:1px solid #bbb;padding:.3em .6em}img{max-width:100%}")


def to_html(job):
    import base64
    for path, doc in job.each_pdf():
        _need_text(job, path, doc)

        def inline(p):
            data = _picture(p)
            kind = "png" if data[:4] == b"\x89PNG" else "jpeg"
            return f"data:image/{kind};base64," + base64.b64encode(data).decode()
        body = "\n<hr/>\n".join(_html_items(items, inline) for items in _read(job, path, doc))
        job.write(job.out(path, "", ".html"),
                  f'<!DOCTYPE html>\n<html><head><meta charset="utf-8"><title>{html.escape(path.stem)}</title>'
                  f"<style>{CSS}</style></head><body>\n{body}\n</body></html>\n")


def to_epub(job):
    for path, doc in job.each_pdf():
        _need_text(job, path, doc)
        images = {}

        def store(p):
            data = _picture(p)
            name = images.get(data) or f"img{len(images) + 1}.{'png' if data[:4] == b'\x89PNG' else 'jpg'}"
            images[data] = name
            return name
        title = html.escape(doc.metadata.get("title") or path.stem)
        author = html.escape(doc.metadata.get("author") or "")
        chapters, current = [], []   # a new chapter at every top heading, else every 10 pages
        for n, items in enumerate(_read(job, path, doc)):
            for item in items:
                if current and isinstance(item, Para) and item.heading == 1 and len(current) > 3:
                    chapters.append(current)
                    current = []
                current.append(item)
            if len(current) > 400 or (n % 10 == 9 and not any(isinstance(i, Para) and i.heading for i in current)):
                chapters.append(current)
                current = []
        chapters += [current] if current else []
        page = ('<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n<html xmlns="http://www.w3.org/1999/xhtml"'
                '{}><head><title>{}</title><style>{}</style></head><body>\n{}\n</body></html>')
        names = [next((html.escape(i.text.strip()[:80]) for i in c if isinstance(i, Para) and i.heading),
                      f"Part {n}") for n, c in enumerate(chapters, 1)]
        bodies = [page.format("", name, CSS, _html_items(c, store)) for name, c in zip(names, chapters)]
        nav = page.format(' xmlns:epub="http://www.idpf.org/2007/ops"', title, CSS, '<nav epub:type="toc"><ol>' + "".join(
            f'<li><a href="c{n}.xhtml">{name}</a></li>' for n, name in enumerate(names, 1)) + "</ol></nav>")
        manifest = "".join(f'<item id="c{n}" href="c{n}.xhtml" media-type="application/xhtml+xml"/>'
                           for n in range(1, len(bodies) + 1))
        manifest += "".join(f'<item id="{n.split(".")[0]}" href="{n}" media-type="image/'
                            f'{"png" if n.endswith("png") else "jpeg"}"/>' for n in images.values())
        opf = ('<?xml version="1.0" encoding="utf-8"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" '
               'unique-identifier="id"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
               f'<dc:identifier id="id">urn:uuid:{uuid.uuid4()}</dc:identifier><dc:title>{title}</dc:title>'
               f'<dc:language>en</dc:language>{f"<dc:creator>{author}</dc:creator>" if author else ""}'
               '<meta property="dcterms:modified">2000-01-01T00:00:00Z</meta></metadata><manifest>'
               '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
               f'{manifest}</manifest><spine>'
               + "".join(f'<itemref idref="c{n}"/>' for n in range(1, len(bodies) + 1)) + "</spine></package>")
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("mimetype", "application/epub+zip", zipfile.ZIP_STORED)
            z.writestr("META-INF/container.xml", '<?xml version="1.0"?><container version="1.0" '
                       'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile '
                       'full-path="OEBPS/book.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
            z.writestr("OEBPS/book.opf", opf)
            z.writestr("OEBPS/nav.xhtml", nav)
            for n, body in enumerate(bodies, 1):
                z.writestr(f"OEBPS/c{n}.xhtml", body)
            for data, name in images.items():
                z.writestr(f"OEBPS/{name}", data)
        job.write(job.out(path, "", ".epub"), out.getvalue())


def _archive_linux(job, doc, source, target):
    """PDF/A by Ghostscript."""
    icc = next(iter(Path("/usr/share").glob("**/ghostscript/iccprofiles/default_rgb.icc")), None) \
        or next(iter(Path("/usr/share/ghostscript").glob("**/iccprofiles/default_rgb.icc")), None)
    if not icc:
        raise ToolError("Making PDF/A files needs Ghostscript and its colour profiles.")
    doc.save(source, encryption=pymupdf.PDF_ENCRYPT_NONE)
    head = job.temp / "pdfa.ps"
    head.write_text(
        "%!\n[/_objdef {icc} /type /stream /OBJ pdfmark\n[{icc} <</N 3>> /PUT pdfmark\n"
        f"[{{icc}} ({icc}) (r) file /PUT pdfmark\n"
        "[/_objdef {intent} /type /dict /OBJ pdfmark\n[{intent} <</Type /OutputIntent /S /GTS_PDFA1 "
        "/DestOutputProfile {icc} /OutputConditionIdentifier (sRGB)>> /PUT pdfmark\n"
        "[{Catalog} <</OutputIntents [{intent}]>> /PUT pdfmark\n")
    ghostscript(source, target, f"--permit-file-read={icc}", "-dPDFA=2", "-dPDFACompatibilityPolicy=1",
                "-sColorConversionStrategy=RGB", str(head))


def _archive_mac(job, doc, source, target):
    """PDF/A by macOS itself, which draws the pages anew; links and bookmarks are handed over apart."""
    from .mac import write_pdfa
    doc.bake()   # form answers, notes and marks become part of the page
    for page in doc:
        upright(page)
    doc.save(source, encryption=pymupdf.PDF_ENCRYPT_NONE)
    doc = pymupdf.open(source)
    back = [~page.transformation_matrix for page in doc]   # to PDF units, which count from the bottom left

    def box(n, rect):
        r = (pymupdf.Rect(rect) * back[n]).normalize()
        return r.x0, r.y0, r.width, r.height

    def spot(n, point):
        return n, tuple(pymupdf.Point(point or (0, 0)) * back[n])
    links = []
    for n, page in enumerate(doc):
        for link in page.get_links():
            to = link.get("uri") or (0 <= link.get("page", -1) < len(doc) and spot(link["page"], link.get("to")))
            if to:
                links.append((n, box(n, link["from"]), to))
    levels = [[]]   # the bookmarks as a tree: the open branch at every depth
    for level, title, n in doc.get_toc():
        del levels[level:]
        levels[-1].append((title, max(1, n), []))
        levels.append(levels[-1][-1][2])
    known = {k: doc.metadata.get(k) for k in ("title", "author", "subject", "keywords", "creator")}
    if not write_pdfa(source, target, [box(n, page.rect) for n, page in enumerate(doc)], links, levels[0], known):
        raise ToolError("macOS could not read this PDF. Repair PDF may be able to rescue it.")
    made = pymupdf.open("pdf", target.read_bytes())
    for page in made:   # the standard wants links marked as printable, which macOS leaves out
        for link in page.get_links():
            made.xref_set_key(link["xref"], "F", "4")
    target.write_bytes(made.tobytes())


def to_pdfa(job):
    for path, doc in job.each_pdf():
        source, target = job.temp / "in.pdf", job.temp / "out.pdf"
        if doc.locked:
            job.note("PDF/A files can't have a password, so the new file has none.")
        target.unlink(missing_ok=True)
        (_archive_mac if MAC else _archive_linux)(job, doc, source, target)
        made = pymupdf.open(target)
        if "pdfaid" not in (made.get_xml_metadata() or "") or len(made) != len(doc):
            raise ToolError(f"{path.name} can't be turned into PDF/A.")
        job.write(job.out(path, " - PDF-A"), target.read_bytes())
