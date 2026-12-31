"""Turn other kinds of file into PDF."""
import base64
import email
import email.policy
import datetime
import errno
import fcntl
import html
import io
import os
import re
import signal
import subprocess
import sys
import zipfile
from pathlib import Path
from urllib.parse import unquote

import pymupdf

from .document import NeedPassword, open_pdf
from .job import ToolError, is_pdf
from .system import MAC, ROOT, cache_folder, libreoffice, program, user_folder

IMAGES = {"jpg", "jpeg", "jfif", "png", "webp", "gif", "bmp", "tif", "tiff", "heic", "heif", "avif", "ico"}
BOOKS = {"epub", "mobi", "fb2", "cbz", "xps", "oxps", "svg"}
WORD = {"doc", "docx", "docm", "dot", "dotx", "odt", "rtf", "wps", "wpd", "pages"}
SLIDES = {"ppt", "pptx", "pptm", "pps", "ppsx", "odp", "key"}
SHEETS = {"xls", "xlsx", "xlsm", "ods", "csv", "tsv", "numbers"}
OTHER = {"pub", "vsd", "vsdx", "odg", "dxf", "wmf", "emf"}
TEXT = {"txt", "md", "markdown", "xml", "json", "log", "eml"}
WEB = {"html", "htm"}
OFFICE = WORD | SLIDES | SHEETS | OTHER
ALL = IMAGES | BOOKS | OFFICE | TEXT | WEB | {"zip", "ai", "pdf"}


def ext(path):
    return Path(path).suffix.lower().lstrip(".")


def office(job, path, kind="pdf"):
    """Convert with LibreOffice; returns the new file in a folder of its own."""
    import tempfile
    out = Path(tempfile.mkdtemp(dir=job.temp))
    soffice, profile = libreoffice(), cache_folder() / "libreoffice"   # its own, so an open LibreOffice isn't disturbed
    if not soffice:
        raise ToolError("Converting this kind of file needs LibreOffice, which isn't installed. "
                        "Get it from libreoffice.org, or run the install command again.")
    fonts = {"FONTCONFIG_FILE": str(ROOT / "core/mac-fonts.conf"), "XDG_CACHE_HOME": str(cache_folder())} if MAC else {}
    try:
        # One at a time: two LibreOffices can't share a profile.
        with open(profile.with_name("libreoffice.lock"), "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            subprocess.run([soffice, f"-env:UserInstallation={profile.as_uri()}", "--headless", "--norestore",
                            "--convert-to", kind, "--outdir", str(out), str(Path(path).resolve())],
                           env={**os.environ, **fonts}, capture_output=True, timeout=300)
    except subprocess.TimeoutExpired:
        if os.getpgrp() == os.getpid():   # on Linux only its starter has ended; the tool's group holds the program itself
            before = signal.signal(signal.SIGTERM, signal.SIG_IGN)
            os.killpg(0, signal.SIGTERM)
            signal.signal(signal.SIGTERM, before)
        raise ToolError(f"{Path(path).name} took too long to convert.") from None
    made = [p for p in out.iterdir() if p.suffix == f".{kind.split(':')[0]}"]
    if not made:
        raise ToolError(f"LibreOffice could not open {Path(path).name}. It may be damaged or have a password.")
    return made[0]


def open_image(path):
    """Phones save HEIC, which some apps then call .jpg, and up to 200 million points."""
    import pillow_heif
    from PIL import Image
    pillow_heif.register_heif_opener()
    Image.MAX_IMAGE_PIXELS = 110_000_000   # Pillow refuses twice as much
    return Image.open(io.BytesIO(Path(path).read_bytes()))


def load_image(path):
    from PIL import ImageOps
    im = open_image(path)
    kind, im = im.format, ImageOps.exif_transpose(im)
    im.format = kind   # which the turned copy doesn't know
    return im


def add_image(doc, path, options):
    """Add a picture as pages; photos from a phone are turned the right way up."""
    from PIL import ImageSequence
    size, margin = options.get("size", "fit"), float(options.get("margin", 0))
    raw = open_image(path)
    turned = (raw.getexif().get(0x0112, 1) or 1) != 1
    frames = ImageSequence.Iterator(raw) if getattr(raw, "n_frames", 1) > 1 and ext(path) in ("tif", "tiff") else [raw]
    for frame in frames:
        if raw.format in ("JPEG", "PNG") and not turned and not isinstance(frames, ImageSequence.Iterator):
            data, (w, h) = Path(path).read_bytes(), raw.size   # untouched, so no quality is lost
        else:
            im = load_image(path) if not isinstance(frames, ImageSequence.Iterator) else frame.copy()
            w, h = im.size
            out = io.BytesIO()
            see_through = im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info
            photo = raw.format in ("JPEG", "HEIF", "WEBP", "MPO") and not see_through
            how = {"quality": 93, "icc_profile": im.info.get("icc_profile") if im.mode == "RGB" else None} if photo else {}
            if im.mode.startswith("I;16"):   # 65536 shades of grey, of which convert() makes white
                im = im.convert("I").point(lambda v: v / 257).convert("L")
            im = im.convert("RGBA" if see_through else "RGB") if im.mode != "1" else im
            im.save(out, "JPEG" if photo else "PNG", **how)
            data = out.getvalue()
        if size == "fit":
            dpi = raw.info.get("dpi", (0, 0))[0] or 0
            scale = 72 / (float(dpi) if 60 <= dpi <= 1200 else 96)
            pw, ph = w * scale + 2 * margin, h * scale + 2 * margin
            fit = min(1, 14000 / max(pw, ph))   # the largest page a PDF viewer accepts
            pw, ph = pw * fit, ph * fit
        else:
            from .pages import SIZES
            pw, ph = SIZES[size]
            if w > h:
                pw, ph = ph, pw
        page = doc.new_page(width=max(pw, 10), height=max(ph, 10))
        page.insert_image(page.rect + (margin, margin, -margin, -margin), stream=data)


def story_pdf(body, widths=(595, 842, 1190)):
    """Lay HTML out on A4 pages. Never loads anything from the internet."""
    style = ("@page{margin:56px}body{font-family:sans-serif;font-size:11px;line-height:1.4;overflow-wrap:break-word}"
             "pre,code{font-family:monospace;font-size:9.5px}pre{white-space:pre-wrap}h1{font-size:22px}h2{font-size:17px}"
             "h3{font-size:14px}td,th{border:1px solid #999;padding:3px 6px;overflow-wrap:normal}")
    page = f"<html><head><style>{style}</style></head><body>{body}</body></html>".replace("\0", "")   # MuPDF stops at a zero
    # Not a Story: that one never ends when something is taller than a page.
    doc = pymupdf.open(stream=page.encode(errors="replace"), filetype="html")
    for wide in widths:   # a table with many columns gets larger paper instead of losing some
        doc.layout(width=wide, height=842 * wide / 595, fontsize=11)
        if wide == widths[-1] or max((box[2] for p in doc for _, box in p.get_bboxlog()), default=0) < wide - 40:
            break
    return doc.convert_to_pdf()


def decode(data):
    for enc in ("utf-8-sig", "utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8", "cp1252"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


def _attribute(tag, name):
    m = re.search(rf"""(?is)\s{name}\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+))""", tag)
    return html.unescape(next(filter(None, m.groups()), "")) if m else ""


def _pictures(text, find, lost=lambda: None):
    """Put the pictures that `find` has into the text itself; of all others only the description stays."""
    def show(m):
        source, wide, about = (_attribute(m[0], name) for name in ("src", "width", "alt"))
        if source.startswith("data:"):
            return m[0]
        try:
            data = find(unquote(source))
            pymupdf.Pixmap(data)
        except Exception:   # nothing there, or of a kind that MuPDF doesn't know
            lost()
            return f"[{html.escape(about)}]" if about else ""
        wide = f' width="{min(int(wide), 480)}"' if wide.isdecimal() else ""
        return f'<img{wide} src="data:image/png;base64,{base64.b64encode(data).decode()}"/>'
    return re.sub(r"(?is)<img\b[^>]*>", show, text)


def _mail_text(part):
    """All the text of a mail in order: a file in the middle cuts it into pieces."""
    kind = part.get_content_type()
    if part.is_attachment():
        return
    if part.is_multipart() and kind.startswith("multipart/"):
        inside = list(part.iter_parts())
        if kind == "multipart/alternative":   # the same text several times; the last one is the fullest
            yield from next(filter(any, (list(_mail_text(p)) for p in reversed(inside))), ())
            return
        if kind == "multipart/related":   # a page, then the pictures in it
            inside = inside[:1]
        for p in inside:
            yield from _mail_text(p)
    elif kind in ("text/html", "text/plain"):
        try:
            text = part.get_content()
        except LookupError:   # a character set that Python doesn't know
            text = decode(part.get_payload(decode=True))
        yield text if kind == "text/html" else "<p>" + html.escape(text).replace("\n", "<br>") + "</p>"


def _mail_files(mail):
    """The names of what is attached; a mail inside the mail goes by its subject."""
    for part in mail.iter_parts() if mail.is_multipart() else ():
        if part.get_content_type() == "message/rfc822":
            yield part.get_filename() or str(part.get_content()["Subject"] or "mail")
        elif part.get_filename() or part.is_attachment():
            yield part.get_filename() or "file"
        else:
            yield from _mail_files(part)


def _loosen(m):
    """Mails use tables to place things, which gives narrow columns on paper. Only one that holds rows and columns stays."""
    if m[1]:
        rows = [cells for row in re.split(r"(?i)<tr\b", m[1])[1:] if (cells := re.findall(r"(?i)<t[dh]\b[^>]*", row))]
        if sum(len(cells) > 1 for cells in rows) > 1 and all(len(cells) > 1 or "colspan" in cells[0].lower() for cells in rows):
            return m[1]
    return re.sub(r"(?i)<(/?)(?:table|tbody|thead|tfoot|tr|td|th)\b[^>]*>", r"<\1div>", m[0])


def mail_html(path):
    mail = email.message_from_bytes(Path(path).read_bytes(), policy=email.policy.default)
    head = "".join(f"<p><b>{k}:</b> {html.escape(str(mail[k]))}</p>" for k in ("From", "To", "Cc", "Date", "Subject") if mail[k])
    text = re.sub(r"(?is)<(script|style|head)\b.*?</\1>", "", "".join(_mail_text(mail)))
    text = re.sub(r"(?is)(<table\b(?:(?!</?table\b).)*</table>)|</?(?:table|tbody|thead|tfoot|tr|td|th)\b[^>]*>", _loosen, text)
    text = re.sub(r"<[^>]*>", lambda m: re.sub(r"(?i)(?<![-\w])(?:min-)?width\s*:[^;\"'>]*;?", "", m[0]), text)   # meant for a screen
    own = {str(p["Content-ID"]).strip().strip("<>"): p for p in mail.walk() if p["Content-ID"]}
    # Pictures on the internet, often there to tell the sender who reads the mail, stay out.
    text = _pictures(text, lambda name: own[name[4:]].get_payload(decode=True) if name[4:] in own else None)
    files = ", ".join(_mail_files(mail))
    return head + "<hr>" + text + (f"<hr><p><b>Attached:</b> {html.escape(files)}</p>" if files else "")


def markdown_html(job, path):
    import markdown
    folder = Path(path).resolve().parent

    def find(name):   # only what lies beside the document or below it
        file = (folder / name).resolve()
        return file.read_bytes() if ext(file) in IMAGES and file.is_relative_to(folder) else None
    return _pictures(markdown.markdown(decode(Path(path).read_bytes()), extensions=["tables", "fenced_code", "sane_lists"]), find, lambda: job.note(
        f"Some pictures of {Path(path).name} were left out. They have to be in its folder, as PNG, JPG, GIF, BMP or TIFF."))


def text_html(job, path):
    kind = ext(path)
    if kind in ("md", "markdown"):
        return markdown_html(job, path)
    if kind == "eml":
        return mail_html(path)
    text = re.sub(r"[!-~]{2000}", r"\g<0>\n", decode(Path(path).read_bytes()))   # a file packed into one word would take MuPDF minutes
    rows = html.escape(text).replace("\t", "    ").split("\n")
    if kind == "txt":
        return "".join(f"<p style='margin:0;white-space:pre-wrap'>{r or '&nbsp;'}</p>" for r in rows)
    return "".join(f"<pre style='margin:0;white-space:pre-wrap'>{r or ' '}</pre>" for r in rows)


def web_pdf(job, address, landscape=False):
    """Print a web page the way a browser would."""
    if sys.platform == "linux" and os.geteuid() == 0:   # Chromium refuses to run as root
        raise ToolError("Web pages can't be converted as root. Start Blue Pencil as a normal user.")
    out = job.temp / f"web{len(list(job.temp.glob('web*')))}.pdf"
    try:
        code = subprocess.run([sys.executable, "-m", "core.webpage", address, str(out), "landscape" if landscape else ""],
                              cwd=Path(__file__).parent.parent, capture_output=True, timeout=120).returncode
    except subprocess.TimeoutExpired:
        code = None
    if code not in (0, 6) or not out.exists() or not is_pdf(out):
        raise ToolError(f"The page {address} could not be loaded."
                        + (" Check the address and your internet." if code == 3 else ""))
    if code == 6:
        job.note(f"The page {address} never finished loading, so parts of it may be missing.")
    return out


def convert(job, path):
    """Path of a PDF made from any supported file."""
    kind = ext(path)
    out = job.temp / f"made{len(list(job.temp.iterdir()))}.pdf"
    try:
        if is_pdf(path):   # includes most .ai files
            return path
        if kind in IMAGES:
            doc = pymupdf.open()
            add_image(doc, path, job.options)
            doc.save(out, garbage=3, deflate=True)
        elif kind in BOOKS:
            book = pymupdf.open(str(path))
            toc = book.get_toc()
            doc = pymupdf.open("pdf", book.convert_to_pdf())
            if toc:
                doc.set_toc(toc)
            doc.save(out, garbage=3, deflate=True)
        elif kind in TEXT:
            out.write_bytes(story_pdf(text_html(job, path), *([] if kind in ("md", "markdown", "eml") else [(595,)])))
        elif kind in WEB:
            return web_pdf(job, Path(path).resolve().as_uri(), job.get("landscape", False))
        elif kind in OFFICE:
            return office(job, path)
        else:
            raise ToolError(f"{Path(path).name}: this kind of file can't be turned into a PDF.")
    except ToolError:
        raise
    except Exception as ex:
        if isinstance(ex, OSError) and ex.errno and str(ex.filename) != str(path):   # a full disk, say, isn't the file's fault
            raise
        why = getattr(ex, "strerror", None) or ("" if isinstance(ex, (OSError, pymupdf.FileDataError)) else ex)
        raise ToolError(f"{Path(path).name} could not be read; it may be damaged." + (f" ({why})" if why else "")) from ex
    return out


def tell(job, failed):
    """What didn't work goes below the results, or is the error when there are none."""
    failed = failed[:5] + ([f"{len(failed) - 5} more could not be converted."] if len(failed) > 5 else [])
    if failed and not job.results:
        raise ToolError("\n".join(failed))
    for text in failed:
        job.note(text)


def files_to_pdf(job, failed=()):
    files, failed, together = [], list(failed), job.get("together", False)
    for path in job.files:
        try:
            files += unzip(job, path) if ext(path) == "zip" else [(path, path)]
        except ToolError as ex:
            if together:
                raise
            failed.append(str(ex))
    together = together and len(files) > 1
    out = pymupdf.open() if together else None
    for n, (path, source) in enumerate(files):
        job.progress(n / len(files), Path(path).name)
        try:
            made = convert(job, path)
        except ToolError as ex:
            if together:   # one PDF without a word about what isn't in it would be worse than none
                raise
            failed.append(str(ex))
            continue
        if together:
            try:
                out.insert_pdf(open_pdf(made))
            except NeedPassword:
                raise ToolError(f"{Path(path).name} is locked with a password. Unlock it first.") from None
            except (RuntimeError, ValueError):
                raise ToolError(f"{Path(path).name} could not be read; it may be damaged.") from None
        else:
            target = job.out(source if source == path else Path(source).with_name(Path(path).name))
            job.write(target, Path(made).read_bytes())
    if together:
        job.save(out, job.out(files[0][1], " - combined"))
    tell(job, failed)


def unzip(job, path):
    """Files from a ZIP that can become PDFs, in natural order."""
    try:
        return _unzip(job, path)
    except ToolError:
        raise
    except Exception as ex:   # each way of packing has errors of its own
        if getattr(ex, "errno", None) in (errno.ENOSPC, errno.EDQUOT):   # a full disk isn't the file's fault
            raise
        raise ToolError(f"{path.name} could not be unpacked; it may be damaged.") from ex


def _unzip(job, path):
    found, total = [], 0
    folder = job.temp / f"zip{len(list(job.temp.iterdir()))}"
    with zipfile.ZipFile(path) as z:
        inside = [i for i in z.infolist() if not i.is_dir() and not Path(i.filename).name.startswith(".") and "__MACOSX" not in i.filename]
        for i in inside:
            if not i.flag_bits & 0x800:   # the Finder doesn't say that its names are in UTF-8
                try:
                    i.filename = i.filename.encode("cp437").decode()
                except UnicodeError:
                    pass
        names = [i for i in inside if ext(i.filename) in ALL - {"zip"}]
        names.sort(key=lambda i: [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", i.filename.lower())])
        if not names:
            raise ToolError(f"{path.name} has no files in it that can become a PDF.")
        if any(i.flag_bits & 1 for i in names):
            raise ToolError(f"{path.name} is locked with a password. Unpack it first, then add the files.")
        if len(names) > 1000:
            raise ToolError(f"{path.name} has too many files in it.")
        for n, info in enumerate(names):
            total += info.file_size
            if total > 2_000_000_000:
                raise ToolError(f"{path.name} is too large when unpacked.")
            spot = folder / str(n)   # own folder and plain name: a ZIP can't write elsewhere
            spot.mkdir(parents=True)
            target = spot / Path(info.filename).name
            with z.open(info) as src, open(target, "wb") as dst:
                left = info.file_size
                while chunk := src.read(min(1 << 20, left + 1)):
                    left -= len(chunk)
                    if left < 0:
                        raise ToolError(f"{path.name} is damaged.")
                    dst.write(chunk)
            found.append((target, path))
    other = [Path(i.filename).name for i in inside if i not in names]
    if other:
        job.note(f"Left out of {path.name}, because they can't become a PDF: {', '.join(other[:5])}"
                 + (f" and {len(other) - 5} more" if len(other) > 5 else ""))
    return found


def web_to_pdf(job):
    addresses = [a.strip() for a in job["address"].split("\n") if a.strip()]
    if not addresses and not job.files:
        raise ToolError("Write a web address, or add an HTML file.")
    home, failed = job.folder or addresses and user_folder("Download"), []
    for n, address in enumerate(addresses):
        if not re.match(r"(?i)https?://", address):
            address = "https://" + address
        job.progress(n / len(addresses), address)
        try:
            if not re.match(r"(?i)https?://[^\s/?#]+([/?#]|$)", address):
                raise ToolError(f"{addresses[n]} is not a web address.")
            made = web_pdf(job, address, job.get("landscape", False))
            title = (pymupdf.open(made).metadata or {}).get("title") or re.sub(r"(?i)https?://(www\.)?|\.pdf$", "", address)
        except ToolError as ex:
            failed.append(str(ex))
            continue
        except pymupdf.FileDataError:
            failed.append(f"The PDF at {address} is damaged.")
            continue
        job.write(job.out(home / (title.replace("/", "-")[:80].strip() + ".pdf")), made.read_bytes())
    if job.files:
        return files_to_pdf(job, failed)
    tell(job, failed)


def scan(job):
    if not job.get("device"):
        raise ToolError("No scanner found. Turn it on, connect it, and open this tool again.")
    out, pages = pymupdf.open(), int(job["count"])
    for n in range(pages):
        job.progress(n / pages, f"Scanning page {n + 1} of {pages}")
        image = job.temp / f"scan{n}.png"
        try:
            done = subprocess.run([program("scanimage"), "-d", job["device"], "--format=png", "--mode", job["mode"],
                                   "--resolution", str(job["dpi"]), "-o", str(image)], capture_output=True, text=True, timeout=600)
            why = done.stderr.strip().split("\n")[-1] or "unknown problem"
        except subprocess.TimeoutExpired:
            done, why = None, "it took too long"
        if not done or done.returncode or not image.exists() or not image.stat().st_size:
            if not n:
                raise ToolError("The scanner did not answer: " + why)
            job.note(f"The scanner stopped, so only {n} of {pages} pages are here: {why}")
            break
        im = load_image(image).convert("L" if job["mode"] != "Color" else "RGB")
        data = io.BytesIO()
        im.save(data, "JPEG", quality=85)
        w, h = (v * 72 / int(job["dpi"]) for v in im.size)
        out.new_page(width=w, height=h).insert_image((0, 0, w, h), stream=data.getvalue())
    if job.get("ocr"):
        from .pages import ocr_languages, ocr_page
        try:
            if job["language"] not in ocr_languages():
                raise ToolError("Text recognition needs language files, and running the install command again brings them.")
            for page in out:
                job.progress(0.95, "Reading the text")
                ocr_page(page, job["language"])
        except Exception as ex:   # the scan itself is fine
            job.note(f"The text can't be searched. {ex if isinstance(ex, ToolError) else 'Reading it failed.'}")
    home = job.folder or user_folder("Documents")
    job.save(out, job.out(home / f"Scan {datetime.datetime.now():%Y-%m-%d %H.%M}.pdf"))


def scanners():
    if not program("scanimage"):
        return []
    try:
        out = subprocess.run([program("scanimage"), "-f", "%d|%v %m%n"], capture_output=True, text=True, timeout=40).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    return [tuple(line.split("|", 1)) for line in out.splitlines() if "|" in line]
