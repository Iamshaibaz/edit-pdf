"""Tools that keep a PDF a PDF: organise, optimise, mark, protect."""
import datetime
import glob
import itertools
import os
import re
import subprocess
from difflib import SequenceMatcher
from pathlib import Path

import pymupdf

from . import draw, edit, layers, spoken
from .job import ToolError, color, is_pdf, only_pictures, page_list, plural
from .system import ROOT, program
from .upright import set_crop, upright

SIZES = {"A3": (842, 1191), "A4": (595, 842), "A5": (420, 595),
         "Letter": (612, 792), "Legal": (612, 1008)}


# ---- organise ----
def merge(job):
    from .to_pdf import convert
    if len(job.files) < 2:
        raise ToolError("Add at least two files to merge.")
    out, toc, layered = pymupdf.open(), [], False
    for n, path in enumerate(job.files):
        job.progress(n / len(job.files), path.name)
        if is_pdf(path):
            doc = job.open(path)
            if doc.locked:
                job.note("One of the files had a password. The merged PDF has none; "
                         "use Protect PDF to add one.")
        else:
            doc = pymupdf.open(convert(job, path))
        start = len(out)
        layered |= layers.mark(doc)
        edit.add_pages(out, doc)
        named = job.get("bookmarks", True)
        if named:
            toc.append([1, path.stem, start + 1])
        toc += [[lv + named, title, page + start] for lv, title, page in _bookmarks(doc)]
    if layered:
        layers.keep(out)
    out.set_toc(toc)
    job.save(out, job.out(job.files[0].with_name("Merged.pdf")))


def _bookmarks(doc):
    """The bookmarks as [level, title, page]. A heading that only groups others leads to the first of them."""
    toc = [item[:3] for item in doc.get_toc()]
    for n, item in enumerate(toc):
        if item[2] < 1:
            below = itertools.takewhile(lambda t: t[0] > item[0], toc[n + 1:])
            item[2] = next((t[2] for t in below if t[2] > 0), -1)
    return [item for item in toc if item[2] > 0]


def _pick(job, path, pages, target):
    doc = job.open(path)
    edit.take_pages(doc, pages)
    return job.save(doc, target)


def split(job):
    for path, doc in job.each_pdf():
        total, mode = len(doc), job["mode"]
        if mode == "every":
            size = max(1, int(job["size"]))
            groups = [(f"{a + 1}" if size == 1 else f"{a + 1}-{min(a + size, total)}",
                       list(range(a, min(a + size, total)))) for a in range(0, total, size)]
        elif mode == "ranges":
            text = job["ranges"].strip()
            if not text:
                raise ToolError("Write the pages for each file, for example 1-3, 4-10.")
            groups = [(part.strip(), page_list(part, total, repeat=True)) for part in text.split(",") if part.strip()]
        else:
            starts = sorted({max(0, t[2] - 1): t[1] for t in reversed(_bookmarks(doc)) if t[0] == 1}.items())
            if not starts:
                raise ToolError(f"{path.name} has no bookmarks to split at.")
            if starts[0][0] > 0:
                starts.insert(0, (0, "Start"))
            ends = [s[0] for s in starts[1:]] + [total]
            groups = [(title, list(range(a, b))) for (a, title), b in zip(starts, ends)]
        if len(groups) == 1 and mode == "every":
            raise ToolError(f"{path.name} would stay in one piece; choose fewer pages per file.")
        folder = job.out_folder(path, " split")
        job.folder, keep = folder, job.folder
        width = len(str(total))
        for n, (name, pages) in enumerate(groups):
            job.progress(n / len(groups), f"{path.name}: {n + 1} of {len(groups)}")
            label = name if mode != "every" else "-".join(p.zfill(width) for p in name.split("-"))
            _pick(job, path, pages, job.out(path, f" - {label}"))
        job.folder = keep


def remove_pages(job):
    for path, doc in job.each_pdf():
        if not job["pages"].strip():
            raise ToolError("Write which pages to remove, for example 2, 5-7.")
        gone = set(page_list(job["pages"], len(doc)))
        if len(gone) == len(doc):
            raise ToolError("That would remove every page.")
        edit.delete_pages(doc, gone)
        job.save(doc, job.out(path, " - pages removed"))


def extract_pages(job):
    for path, doc in job.each_pdf():
        if not job["pages"].strip():
            raise ToolError("Write which pages to take out, for example 2, 5-7.")
        _pick(job, path, page_list(job["pages"], len(doc), repeat=True), job.out(path, " - extracted"))


def rotate(job):
    for path, doc in job.each_pdf():
        for n in page_list(job["pages"], len(doc)):
            doc[n].set_rotation((doc[n].rotation + int(job["angle"])) % 360)
        job.save(doc, job.out(path, " - rotated"))


def resize(job):
    for path, doc in job.each_pdf():
        if doc.locked:
            job.note("The resized PDF has no password; use Protect PDF to add one.")
        _bake(doc)
        out, spots, layered = pymupdf.open(), [], layers.mark(doc)
        for page in doc:
            w, h = SIZES[job["size"]]
            if job["direction"] == "landscape" or job["direction"] == "auto" and page.rect.width > page.rect.height:
                w, h = h, w
            new = out.new_page(width=w, height=h)
            m = float(job["margin"])
            upright(page)
            spot, r = new.rect + (m, m, -m, -m), page.rect
            new.show_pdf_page(spot, doc, page.number)
            zoom = min(spot.width / r.width, spot.height / r.height)   # it fits the page in the middle like this
            spots.append(pymupdf.Matrix(zoom, 0, 0, zoom, (w - r.width * zoom) / 2, (h - r.height * zoom) / 2))
        for page, new, spot in zip(doc, out, spots):   # links are not part of what is shown
            for link in page.get_links():
                if link["kind"] in (pymupdf.LINK_GOTO, pymupdf.LINK_NAMED) and link.get("page", -1) >= 0:
                    new.insert_link({"kind": pymupdf.LINK_GOTO, "from": link["from"] * spot, "page": link["page"],
                                     "to": pymupdf.Point(link.get("to") or (0, 0)) * spots[link["page"]]})
            for x, kind, _ in page.annot_xrefs():
                if kind != pymupdf.PDF_ANNOT_LINK or doc.xref_get_key(x, "A/S")[1] not in ("/URI", "/Launch", "/GoToR"):
                    continue
                how, action = doc.xref_get_key(x, "A")   # copied as it is, because insert_link() stumbles over some addresses
                action = doc.xref_object(int(action.split()[0]), compressed=True) if how == "xref" else action
                box = [float(v) for v in re.findall(r"[-+.\d]+", doc.xref_get_key(x, "Rect")[1])]
                if len(box) == 4 and not layers.REF.search(action):
                    new.insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(box) * page.transformation_matrix * spot, "uri": "-"})
                    out.xref_set_key(new.annot_xrefs()[-1][0], "A", action)
        if layered:
            layers.keep(out)
        out.set_toc(doc.get_toc())
        out.set_metadata(doc.metadata)
        job.save(out, job.out(path, f" - {job['size']}"))


# ---- optimise ----
LEVELS = {"light": (220, 200, 85), "recommended": (170, 144, 72), "strong": (110, 96, 50)}


def compress(job):
    for path, doc in job.each_pdf():
        above, target, quality = LEVELS[job["level"]]
        try:
            doc.rewrite_images(dpi_threshold=above, dpi_target=target, quality=quality, bitonal=False)
            # Small print in black and white has no greys to stay readable with, so it needs about 300 dots per inch.
            doc.rewrite_images(dpi_threshold=400, dpi_target=290, quality=quality, lossy=False, lossless=False, color=False, gray=False)
        except Exception:
            job.note("Some pictures could not be made smaller.")
        try:
            doc.subset_fonts()
        except Exception:
            pass   # fonts just stay as they are
        data = doc.tobytes(garbage=4, deflate=True, deflate_images=True, deflate_fonts=True,
                           use_objstms=1, encryption=pymupdf.PDF_ENCRYPT_KEEP)
        old = path.stat().st_size
        if len(data) >= old * 0.99:
            job.note(f"{path.name} is already as small as this level can make it, so no new file was made.")
            continue
        job.write(job.out(path, " - compressed"), data)
        job.note(f"{path.name}: {nice_size(old)} \u2192 {nice_size(len(data))} "
                 f"({(old - len(data)) * 100 // old}% smaller)")


def nice_size(n):
    return f"{n / 1e6:.1f} MB" if n >= 1e6 else f"{max(1, round(n / 1e3))} KB"


def ghostscript(source, target, *args):
    done = subprocess.run(
        [program("gs") or "gs", "-dSAFER", "-dBATCH", "-dNOPAUSE", "-dQUIET", "-sDEVICE=pdfwrite",
         f"-sOutputFile={target}", *args, str(source)], capture_output=True, text=True)
    if done.returncode or not Path(target).exists():
        raise ToolError("Ghostscript could not process this file.")


def repair(job):
    for n, path in enumerate(job.files):
        job.progress(n / len(job.files), path.name)
        try:
            try:
                doc = pymupdf.open(str(path), filetype="pdf")
            except pymupdf.FileDataError:   # cut off inside an object, which can hide all others
                data = path.read_bytes()
                doc = pymupdf.open(stream=data[:data.rfind(b"endobj") + 6], filetype="pdf")
            if doc.needs_pass:
                doc = job.open(path)
            left, sound = [_left(doc, p) for p in range(len(doc))], not doc.is_repaired
        except (RuntimeError, ValueError, pymupdf.FileDataError, pymupdf.mupdf.FzErrorBase):
            left, sound = [], False
        if not any(left):
            fixed = job.temp / "fixed.pdf"
            try:
                ghostscript(path, fixed)
            except (ToolError, OSError):
                raise ToolError(f"{path.name} is too damaged; no pages could be recovered.") from None
            doc = pymupdf.open(fixed)
            left, sound = [1] * len(doc), False
        if not all(left):   # lost pages would break the new file
            edit.reorder(doc, [p for p, much in enumerate(left) if much])
        # Sound files may well be blank; a repaired one that shows nothing has lost its key or its pictures.
        if not sound and all(p.get_pixmap(dpi=20).is_unicolor for p in doc):
            raise ToolError(f"{path.name} is too damaged; no pages could be recovered.")
        # Not clean=True: it gives new objects the numbers of lost ones, so damaged pages would show parts of others.
        job.save(doc, job.out(path, " - repaired"), garbage=4)
        lost, part = (", ".join(str(p + 1) for p, much in enumerate(left) if much == how) for how in (0, 0.5))
        job.note(f"{path.name}: {plural(len(doc), 'page')} recovered" + (f", but these could not be read: {lost}" if lost else "") +
                 (f". Something is missing on these: {part}" if part else ""))


def _left(doc, n):
    """How much of a page is still in the file: 0, 0.5 for a part of it, or 1."""
    def there(x):   # a protected file without its key has streams that give nothing
        return doc.xref_is_stream(x) and bool(doc.xref_stream(x) or len(doc.xref_stream_raw(x)) < 20)
    try:
        page = doc.page_xref(n)
        if not doc.xref_get_keys(page):
            return 0
        kind, value = doc.xref_get_key(page, "Contents")
        if kind == "xref" and not doc.xref_is_stream(int(value.split()[0])):
            value = doc.xref_object(int(value.split()[0]))   # a list of its own
        parts = [x != "null" and int(x.split()[0]) < doc.xref_length() and there(int(x.split()[0]))
                 for x in re.findall(r"\d+ \d+ R|null", value if kind != "null" else "")]
        doc[n].get_pixmap(dpi=20)
    except Exception:
        return 0
    return 1 if all(parts) else 0.5 if any(parts) else 0


def ocr_files():
    """{language: folder its file is in}: the app's own first, then what the system has."""
    spots = [os.environ.get("TESSDATA_PREFIX"), str(ROOT / "tessdata"), "/usr/share/tesseract/tessdata", "/usr/share/tessdata",
             *sorted(glob.glob("/usr/share/tesseract*/*/tessdata")), "/opt/homebrew/share/tessdata", "/usr/local/share/tessdata"]
    return {p.stem: spot for spot in reversed(spots) if spot for p in Path(spot).glob("*.traineddata") if p.stem != "osd"}


def ocr_languages():
    return sorted(ocr_files())


def ocr_page(page, language, force=False):
    """Lay invisible, selectable words over a scanned page. Returns how many."""
    if page.get_text().strip() and not force:
        return 0
    upright(page)
    read = page.get_textpage_ocr(flags=0, language=language, dpi=300, full=True,
                                 tessdata=ocr_files().get(language))
    font = pymupdf.Font("helv")
    writer, count = pymupdf.TextWriter(page.rect), 0
    for x0, y0, x1, y1, word, *_ in page.get_text("words", textpage=read):
        length = font.text_length(word, 1)
        if length <= 0 or x1 <= x0:
            continue
        size = (x1 - x0) / length   # as wide as the printed word, so selecting it looks right
        writer.append(draw.for_writer(page, (x0, y1 - (y1 - y0) * 0.2)), word + " ", font=font, fontsize=min(size, (y1 - y0) * 2) / draw.unit(page))
        count += 1
    if count:
        writer.write_text(page, render_mode=3)
    return count


def ocr(job):
    if not ocr_languages():
        raise ToolError("Text recognition needs language files, and none were found. "
                        "Running the install command again brings them.")
    for path, doc in job.each_pdf():
        words = 0
        for n, page in enumerate(doc):
            job.progress(n / len(doc), f"Reading page {n + 1} of {len(doc)}")
            words += ocr_page(page, job["language"], job.get("force", False))
        if not words:
            job.note(f"{path.name} already has text, or no words were found, so no new file was made.")
            continue
        job.save(doc, job.out(path, " - searchable"))
        job.note(f"{path.name}: {plural(words, 'word')} recognised")


def grayscale(job):
    for path, doc in job.each_pdf():
        # recolor() makes pages gray, and how notes look, but no form boxes. So one note carries their looks for a while:
        # drawing the boxes anew could change what is ticked, and the way an amount or a date is written.
        first, carrier, looks = doc.page_xref(0), doc.get_new_xref(), set()
        had = doc.xref_get_key(first, "Annots")[1]
        doc.update_object(carrier, "<</Type/Annot/Subtype/Stamp/F 2/Rect[0 0 1 1]>>")
        doc.xref_set_key(first, "Annots", f"[{' '.join(f'{x} 0 R' for x in [*edit.refs(doc, first, 'Annots'), carrier])}]")
        for page in doc:
            signed = {w.xref for w in page.widgets() if w.field_type == pymupdf.PDF_WIDGET_TYPE_SIGNATURE}
            for x, kind, _ in page.annot_xrefs():
                if x in signed:
                    continue
                for key in ("C", "IC", "MK/BG", "MK/BC"):
                    at, inner = spoken.find(doc, x, *key.split("/")[:-1])
                    inner += key.split("/")[-1]
                    values = doc.xref_get_key(at, inner)[1].strip("[]").split()
                    if len(values) in (3, 4):
                        doc.xref_set_key(at, inner, "[%g]" % _gray(values))
                for owner in (x, *edit.refs(doc, x, "Parent")):   # a form box may leave its style to its field
                    style = doc.xref_get_key(owner, "DA")[1]
                    gray = re.sub(r"((?:[\d.]+\s+){3,4})(?:rg|k)\b", lambda m: "%g g" % _gray(m[1].split()), style)
                    if gray != style:
                        doc.xref_set_key(owner, "DA", pymupdf.get_pdf_str(gray))
                parts, seen = edit.refs(doc, x, "AP") if kind == pymupdf.PDF_ANNOT_WIDGET else [], set()
                for n in parts:   # one look for each state, such as on and off
                    if doc.xref_is_stream(n):
                        looks.add(n)
                    elif n not in seen:
                        seen.add(n)
                        parts += map(int, layers.REF.findall(doc.xref_object(n, compressed=True)))
        doc.xref_set_key(carrier, "AP", f"<<{''.join(f'/N{n} {n} 0 R' for n in looks)}>>")
        doc.recolor(1)
        doc.xref_set_key(first, "Annots", had)
        for page in doc:
            for note in page.annots():
                if note.xref != carrier and doc.xref_get_key(note.xref, "AP/N")[0] == "null":
                    note.update()
        job.save(doc, job.out(path, " - grayscale"))


def _gray(values):
    if len(values) == 4:   # inks: cyan, magenta, yellow and black
        *inks, black = map(float, values)
        values = [(1 - v) * (1 - black) for v in inks]
    return sum(float(v) * share for v, share in zip(values, (0.299, 0.587, 0.114)))


def _bake(doc):
    """Make notes and form answers part of the page. Those that neither screen nor paper shows are not brought to light."""
    state = layers.shown(doc)
    for page in doc:
        for x, *_ in page.annot_xrefs():
            flags, layer = doc.xref_get_key(x, "F")[1], edit.refs(doc, x, "OC")
            if layer and layer[0] not in state:   # a group of layers
                layer = edit.refs(doc, layer[0], "OCGs")
            if flags.isdigit() and int(flags) & 36 == 32 or layer and not any(state.get(n, True) for n in layer):
                doc.xref_set_key(x, "F", "2")   # hidden, which bake() leaves out
    doc.bake()


def flatten(job):
    for path, doc in job.each_pdf():
        _bake(doc)
        job.save(doc, job.out(path, " - flattened"))


# ---- edit ----
def _place(rect, w, h, where, margin):
    """Top left corner for a w x h box at a spot such as "bottom right"."""
    row, col = where.split()
    x = {"left": rect.x0 + margin, "center": (rect.x0 + rect.x1 - w) / 2, "right": rect.x1 - margin - w}[col]
    y = {"top": rect.y0 + margin, "middle": (rect.y0 + rect.y1 - h) / 2, "bottom": rect.y1 - margin - h}[row]
    return x, y


def page_numbers(job):
    for path, doc in job.each_pdf():
        pages = page_list(job["pages"], len(doc))
        first, size = int(job["start"]), float(job["size"])
        for k, n in enumerate(pages):
            page = doc[n]
            upright(page)
            text = job["format"].replace("{n}", str(first + k)).replace("{total}", str(first + len(pages) - 1))
            w = draw.measure(text, size, job["font"])
            x, y = _place(page.rect, w, size, job["position"], 28)
            draw.text_at(page, (x, y + size * 0.8), text, size, color(job["color"]), job["font"])
        job.save(doc, job.out(path, " - numbered"))


def header_footer(job):
    if not any(job[k].strip() for k in SPOTS):
        raise ToolError("Write at least one header or footer text.")
    for path, doc in job.each_pdf():
        size = float(job["size"])
        for n in page_list(job["pages"], len(doc)):
            page = doc[n]
            upright(page)
            for key, where in SPOTS.items():
                text = job[key].strip()
                for mark, value in (("{n}", n + 1), ("{total}", len(doc)), ("{file}", path.stem),
                                    ("{date}", datetime.date.today().strftime("%d %b %Y"))):
                    text = text.replace(mark, str(value))
                if text:
                    w = draw.block_width(text, size, job["font"], False)
                    x, y = _place(page.rect, w, size, where, 28)
                    draw.text_at(page, (x, y + size * 0.8), text, size, color(job["color"]), job["font"])
        job.save(doc, job.out(path, " - header and footer"))


SPOTS = {f"{edge}_{side}": f"{'top' if edge == 'head' else 'bottom'} {side}"
         for edge in ("head", "foot") for side in ("left", "center", "right")}


def watermark(job):
    image = job.get("image", "")
    text = job["text"].strip()
    if job["kind"] == "image" and not image:
        raise ToolError("Choose a picture for the watermark.")
    if job["kind"] == "text" and not text:
        raise ToolError("Write the watermark text.")
    opacity, angle, below = int(job["opacity"]) / 100, float(job["angle"]), job.get("below", False)
    stamp = None
    if job["kind"] == "image":
        stamp = _faded(image, opacity, angle)
    for path, doc in job.each_pdf():
        for n in page_list(job["pages"], len(doc)):
            page = doc[n]
            upright(page)
            r = page.rect
            if stamp:
                data, w, h = stamp
                scale = r.width * int(job["size"]) / 100 / w
                w, h = w * scale, h * scale
                for x, y in _spots(r, w, h, job["position"]):
                    page.insert_image((x, y, x + w, y + h), stream=data, overlay=not below)
            else:
                size = r.width * int(job["size"]) / 100 / max(draw.block_width(text, 1, "Sans", True), 0.1)
                w, h = draw.block_width(text, size, "Sans", True), size * 1.2 * len(text.split("\n"))
                for x, y in _spots(r, w, h, job["position"]):
                    draw.text_at(page, (x, y + size * 0.9), text, size, color(job["color"]), "Sans",
                                 bold=True, opacity=opacity, angle=angle,
                                 pivot=(x + w / 2, y + h / 2), overlay=not below)
        job.save(doc, job.out(path, " - watermark"))


def _spots(rect, w, h, where):
    if where != "tile":
        return [_place(rect, w, h, where, 36)]
    across, down = max(w * 1.3, 60), max(h * 2.5, w * 0.9, 60)
    spots, y, row = [], rect.y0 + 20, 0
    while y < rect.y1:
        x = rect.x0 + 10 - (across / 2 if row % 2 else 0)
        while x < rect.x1:
            spots.append((x, y))
            x += across
        y, row = y + down, row + 1
    return spots


def _faded(path, opacity, angle):
    import io

    from PIL import Image

    from .to_pdf import load_image
    im = load_image(path).convert("RGBA")
    im.thumbnail((1600, 1600))
    if angle:
        im = im.rotate(angle, expand=True, resample=Image.Resampling.BICUBIC)
    im.putalpha(im.getchannel("A").point(lambda v: round(v * opacity)))
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue(), im.width, im.height


def crop(job):
    for path, doc in job.each_pdf():
        for n in page_list(job["pages"], len(doc)):
            page = doc[n]
            if job["mode"] == "auto":
                upright(page)
                boxes = [pymupdf.Rect(b[:4]) for b in page.get_text("blocks")]
                boxes += [pymupdf.Rect(i["bbox"]) for i in page.get_image_info()]
                boxes += [d["rect"] for d in page.get_drawings()]
                boxes = [b & page.rect for b in boxes if not b.is_empty and b.intersects(page.rect)]
                if not boxes:
                    continue
                area = boxes[0]
                for b in boxes[1:]:
                    area |= b
                area = (area + (-12, -12, 12, 12)) & page.rect
            else:
                upright(page)
                mm = 72 / 25.4
                area = page.rect + (float(job["left"]) * mm, float(job["top"]) * mm,
                                    -float(job["right"]) * mm, -float(job["bottom"]) * mm)
            crop_page(page, area)
        job.save(doc, job.out(path, " - cropped"))


def crop_page(page, area):
    """Crop to an area given in the coordinates of an unrotated page."""
    if area.is_empty or area.width < 10 or area.height < 10:
        raise ToolError("Those margins leave nothing of the page.")
    box = page.cropbox
    set_crop(page, pymupdf.Rect(area) + (box.x0, box.y0, box.x0, box.y0))


def metadata(job):
    for path, doc in job.each_pdf():
        meta = {k: v for k, v in doc.metadata.items() if k not in ("format", "encryption")}
        for key in ("title", "author", "subject", "keywords"):
            if job[key]:
                meta[key] = job[key].strip()
        doc.set_metadata(meta)
        doc.del_xml_metadata()   # a second copy that would still hold the old values
        job.save(doc, job.out(path, " - details"))


# ---- security ----
def protect(job):
    if not job["password"]:
        raise ToolError("Write a password.")
    if job["password"] != job["again"]:
        raise ToolError("The two passwords are not the same.")
    limits = [k for k in ("no_print", "no_copy", "no_edit") if job.get(k)]
    if limits and (not job["owner"] or job["owner"] == job["password"]):
        raise ToolError("To limit printing, copying or changes, also write a different owner "
                        "password. It is the one that lifts the limits.")
    perm = -1
    P = pymupdf
    if job.get("no_print"):
        perm &= ~(P.PDF_PERM_PRINT | P.PDF_PERM_PRINT_HQ)
    if job.get("no_copy"):
        perm &= ~P.PDF_PERM_COPY
    if job.get("no_edit"):
        perm &= ~(P.PDF_PERM_MODIFY | P.PDF_PERM_ANNOTATE | P.PDF_PERM_ASSEMBLE | P.PDF_PERM_FORM)
    for path, doc in job.each_pdf():
        job.save(doc, job.out(path, " - protected"), encryption=pymupdf.PDF_ENCRYPT_AES_256,
                 user_pw=job["password"], owner_pw=job["owner"] or job["password"], permissions=perm)


def unlock(job):
    for path, doc in job.each_pdf():
        if not doc.metadata.get("encryption"):
            job.note(f"{path.name} has no password, so no new file was made.")
            continue
        job.save(doc, job.out(path, " - unlocked"), encryption=pymupdf.PDF_ENCRYPT_NONE)


def redact(job):
    words = [w.strip() for w in job["words"].split("\n") if w.strip()]
    if not words:
        raise ToolError("Write the words to remove, one per line.")
    fill = (0, 0, 0) if job["fill"] == "black" else (1, 1, 1)
    # Like the search on a page: capital letters and line breaks make no difference.
    any_word = re.compile("|".join(r"\s+".join(map(re.escape, w.split())) for w in sorted(words, key=len, reverse=True)), re.I)
    for path, doc in job.each_pdf():
        hits = pictures = 0
        for page in doc:
            _, crop = doc.xref_get_key(page.xref, "CropBox")   # what was cropped away is still in the file
            doc.xref_set_key(page.xref, "CropBox", f"[{' '.join(f'{v:.5f}' for v in page.mediabox)}]")
            found = [q for w in words for q in page.search_for(w, quads=True)]
            edit.drop_fields(page, lambda f: any((q.ul + q.lr) / 2 in f.rect for q in found))
            ticks = (pymupdf.PDF_WIDGET_TYPE_CHECKBOX, pymupdf.PDF_WIDGET_TYPE_RADIOBUTTON)   # "Yes" and "Off" are no answers in words
            hits += len(found) + edit.drop_fields(page, lambda f: f.field_type not in ticks and any_word.search(str(f.field_value or "")))
            for link in page.get_links():
                if any_word.search(link.get("uri") or ""):
                    page.delete_link(link)
                    hits += 1
            for note in edit.notes(page):
                said = {"Contents": note.info["content"], "T": note.info["title"], "Subj": note.info["subject"]}
                kind, rich = doc.xref_get_key(note.xref, "RC")   # the same words with their looks
                rich = rich if kind == "string" else ""
                if any_word.search(note.get_text()):   # such as a stamp
                    page.delete_annot(note)
                elif any_word.search("\n".join([*said.values(), rich])):
                    for key, text in said.items():
                        if any_word.search(text):
                            doc.xref_set_key(note.xref, key, pymupdf.get_pdf_str(any_word.sub("", text)))
                    doc.xref_set_key(note.xref, "RC", "null")
                    hits += 1
            before = spoken.words_on(page)
            if found:
                edit.remove_letters(page, found, _middle)
                for q in found:
                    page.add_redact_annot(q, fill=fill)
                page.apply_redactions(text=pymupdf.PDF_REDACT_TEXT_NONE)
            spoken.forget(page, {*words, *(before - spoken.words_on(page))})
            pictures += not page.get_text().strip() and bool(page.get_images())
            doc.xref_set_key(page.xref, "CropBox", crop)
        spoken.forget_tags(doc, words)
        for n, (_, title, *_) in enumerate(doc.get_toc()):
            if any_word.search(title):
                doc.set_toc_item(n, title=any_word.sub("", title).strip() or "\u2026")
                hits += 1
        details = {k: v or "" for k, v in doc.metadata.items() if k not in ("format", "encryption")}
        hits += sum(bool(any_word.search(v)) for v in details.values())
        for x in edit.refs(doc, -1, "Info"):
            for key in {*doc.xref_get_keys(x)} - {k[0].upper() + k[1:] for k in details}:   # programs add details of their own
                if any_word.search(doc.xref_get_key(x, key)[1]):
                    # Such names can hold spaces, which xref_set_key() refuses.
                    pymupdf.mupdf.pdf_dict_dels(pymupdf.mupdf.pdf_new_indirect(pymupdf._as_pdf_document(doc), x, 0), key)
                    hits += 1
        if pictures:
            job.note(f"{path.name}: {only_pictures(pictures)}, where words can't be found. "
                     "Run OCR PDF first, or cover them with the Redact tool in the editor.")
        if doc.embfile_count():
            job.note(f"{path.name}: the files attached to it were not searched.")
        if not all(layers.shown(doc).values()):
            job.note(f"{path.name}: hidden layers were not searched.")
        if not hits:
            job.note(f"{path.name}: none of those words were found, so no new file was made.")
            continue
        doc.set_metadata({k: any_word.sub("", v) for k, v in details.items()})
        doc.del_xml_metadata()
        job.save(doc, job.out(path, " - redacted"), garbage=4)
        job.note(f"{path.name}: removed in {plural(hits, 'place')}. Check the result before sharing it.")


def _middle(q):
    """The middle fifth of a found word, along its line."""
    a, b = q.ll - q.ul, q.lr - q.ur
    return pymupdf.Quad(q.ul + a * 0.4, q.ur + b * 0.4, q.ul + a * 0.6, q.ur + b * 0.6)


def clean(job):
    for path, doc in job.each_pdf():
        doc.scrub(hidden_text=False, remove_links=False, reset_fields=False, reset_responses=False,
                  redactions=False, clean_pages=False)
        doc.set_metadata({})
        _clean_rest(doc)
        job.save(doc, job.out(path, " - no metadata"), garbage=4)


def _clean_rest(doc):
    """What scrub() leaves: where a photo was taken, attached invoices, who wrote a note, private data of programs."""
    if doc.xref_get_key(doc.pdf_catalog(), "OpenAction/S")[1] == "/JavaScript":
        doc.xref_set_key(doc.pdf_catalog(), "OpenAction", "null")
    for x in range(1, doc.xref_length()):
        if doc.xref_get_key(x, "Subtype")[1] == "/Image" and doc.xref_get_key(x, "Filter")[1].strip("[ ]") == "/DCTDecode":
            old = doc.xref_stream_raw(x)
            new = plain_jpeg(old)
            if new != old:
                how = doc.xref_get_key(x, "DecodeParms")[1]
                doc.update_stream(x, new, compress=False)
                doc.xref_set_key(x, "Filter", "/DCTDecode")
                doc.xref_set_key(x, "DecodeParms", how.strip("[]"))
        for key in ("PieceInfo", "AF", "LastModified", "AAPL:AKExtras"):   # the last one is a Mac's own copy of a note
            if doc.xref_get_key(x, key)[0] != "null":
                doc.xref_set_key(x, key, "null")
    for page in doc:
        for note in edit.notes(page):
            if note.type[0] == pymupdf.PDF_ANNOT_FILE_ATTACHMENT:   # its file is empty now
                page.delete_annot(note)
            else:
                doc.xref_set_key(note.xref, "T", "null")


def plain_jpeg(data):
    """A JPEG without Exif, Photoshop and comment parts and without what phones add after its end. The picture itself
    is not touched; colour profiles (APP2) and Adobe's colour mark (APP14) are needed for it and stay."""
    out, at, drawn = bytearray(data[:2]), 2, False
    while at + 4 <= len(data) + 2 and data[at:at + 1] == b"\xff":
        kind = data[at + 1]
        if kind == 0xD9:
            break
        if kind == 0xFF:   # padding
            at += 1
            continue
        end = at + 2 + int.from_bytes(data[at + 2:at + 4], "big")
        if kind == 0xDA:   # picture data follows, up to the next mark
            mark = re.compile(rb"\xff[^\x00\xff\xd0-\xd7]").search(data, end)
            end, drawn = mark.start() if mark else len(data), True
        part, at = data[at:end], end
        if kind not in (0xE1, 0xED, 0xFE) and not (kind == 0xE2 and part[4:15] != b"ICC_PROFILE"):
            out += part
    return bytes(out) + b"\xff\xd9" if drawn else data


def compare(job):
    if len(job.files) != 2:
        raise ToolError("Choose exactly two PDFs: the old one first, then the new one.")
    old, new = (job.open(f) for f in job.files)
    layered = [layers.mark(doc) for doc in (old, new)]
    out, changes = pymupdf.open(), 0
    a, b = ([(w[4], n, pymupdf.Rect(w[:4])) for n, page in enumerate(d)
             for w in upright(page).get_text("words", sort=True)] for d in (old, new))
    marks = {0: {}, 1: {}}
    job.progress(0.2, "Comparing the text")
    for op, i1, i2, j1, j2 in SequenceMatcher(None, [w[0] for w in a], [w[0] for w in b],
                                              autojunk=False).get_opcodes():
        if op == "equal":
            continue
        changes += 1
        for side, words in ((0, a[i1:i2]), (1, b[j1:j2])):
            for _, n, box in words:
                marks[side].setdefault(n, []).append(box)
    pictures = 0
    for n in range(max(len(old), len(new))):
        job.progress(0.4 + 0.6 * n / max(len(old), len(new)), f"Page {n + 1}")
        sides = [d[n] if n < len(d) else None for d in (old, new)]
        w = max(p.rect.width for p in sides if p)
        h = max(p.rect.height for p in sides if p)
        sheet = out.new_page(width=2 * w + 30, height=h + 40)
        pictures += any(p and not p.get_text().strip() and p.get_images() for p in sides)
        for side, (page, tint) in enumerate(zip(sides, ((0.95, 0.3, 0.25), (0.2, 0.7, 0.35)))):
            x = 10 + side * (w + 10)
            draw.text_at(sheet, (x, 20), f"{'Old' if side == 0 else 'New'}: {job.files[side].name}  "
                                         f"\u2022  page {n + 1}", 9, (0.4, 0.4, 0.4))
            if not page:
                continue
            place = pymupdf.Rect(x, 30, x + page.rect.width, 30 + page.rect.height)
            sheet.show_pdf_page(place, (old, new)[side], n)
            sheet.draw_rect(place, color=(0.8, 0.8, 0.8), width=0.5)
            for box in marks[side].get(n, []):
                sheet.draw_rect(box + (x, 30, x, 30), color=None, fill=tint, fill_opacity=0.35)
    if pictures:
        job.note(f"{only_pictures(pictures)} without text and could not be compared. Run OCR PDF first.")
    if any(layered):
        layers.keep(out)
    job.save(out, job.out(job.files[1], " - compared"))
    job.note(f"{plural(changes, 'difference')} found: removed words are red on the left, added words green on the right."
             if changes else "The text of both files is the same.")
