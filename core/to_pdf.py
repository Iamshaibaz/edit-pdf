"""Turn other kinds of file into PDF."""
import email
import email.policy
import datetime
import fcntl
import html
import io
import re
import subprocess
import sys
import zipfile
from pathlib import Path

import pymupdf

from .job import ToolError, is_pdf
from .system import cache_folder, libreoffice, program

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
        raise ToolError("Converting this kind of file needs LibreOffice, which isn't installed.")
    try:
        # One at a time: two LibreOffices can't share a profile.
        with open(profile.with_name("libreoffice.lock"), "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            subprocess.run([soffice, f"-env:UserInstallation={profile.as_uri()}", "--headless", "--norestore",
                            "--convert-to", kind, "--outdir", str(out), str(Path(path).resolve())],
                           capture_output=True, timeout=300)
    except subprocess.TimeoutExpired:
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


def story_pdf(body, css=""):
    """Lay HTML out on A4 pages. Never loads anything from the internet."""
    out = io.BytesIO()
    story = pymupdf.Story(body, user_css="body{font-family:sans-serif;font-size:11px;line-height:1.4}"
                          "pre,code{font-family:monospace;font-size:9.5px}h1{font-size:22px}h2{font-size:17px}"
                          "h3{font-size:14px}td,th{border:1px solid #999;padding:3px 6px}" + css)
    writer, page = pymupdf.DocumentWriter(out), pymupdf.Rect(0, 0, 595, 842)
    more = 1
    while more:
        device = writer.begin_page(page)
        more, _ = story.place(page + (56, 56, -56, -56))
        story.draw(device)
        writer.end_page()
    writer.close()
    return out.getvalue()


def read_text(path):
    data = Path(path).read_bytes()
    for enc in ("utf-8-sig", "utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8", "cp1252"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


def text_html(path):
    kind = ext(path)
    if kind in ("md", "markdown"):
        import markdown
        return markdown.markdown(read_text(path), extensions=["tables", "fenced_code", "sane_lists"])
    if kind == "eml":
        mail = email.message_from_bytes(Path(path).read_bytes(), policy=email.policy.default)
        head = "".join(f"<p><b>{k}:</b> {html.escape(str(mail[k]))}</p>" for k in ("From", "To", "Cc", "Date", "Subject") if mail[k])
        part = mail.get_body(("html", "plain"))
        text = part.get_content() if part else ""
        if part and part.get_content_type() == "text/plain":
            text = "<p>" + html.escape(text).replace("\n", "<br>") + "</p>"
        text = re.sub(r"(?is)<(script|style|head)\b.*?</\1>|<img\b[^>]*>", "", text)
        files = [a.get_filename() or "file" for a in mail.iter_attachments()]
        return head + "<hr>" + text + (f"<hr><p><b>Attached:</b> {html.escape(', '.join(files))}</p>" if files else "")
    rows = html.escape(read_text(path)).replace("\t", "    ").split("\n")
    if kind == "txt":
        return "".join(f"<p style='margin:0;white-space:pre-wrap'>{r or '&nbsp;'}</p>" for r in rows)
    return "".join(f"<pre style='margin:0;white-space:pre-wrap'>{r or ' '}</pre>" for r in rows)


def web_pdf(job, address, landscape=False):
    """Print a web page the way a browser would."""
    out = job.temp / f"web{len(list(job.temp.glob('web*')))}.pdf"
    done = subprocess.run([sys.executable, "-m", "core.webpage", address, str(out), "landscape" if landscape else ""],
                          cwd=Path(__file__).parent.parent, capture_output=True, text=True, timeout=120)
    if done.returncode or not out.exists():
        raise ToolError(f"The page {address} could not be loaded."
                        + (" Check the address and your internet." if done.returncode == 3 else ""))
    return out


def convert(job, path):
    """Path of a PDF made from any supported file."""
    kind = ext(path)
    if is_pdf(path):   # includes most .ai files
        return path
    n = len(list(job.temp.iterdir()))
    out = job.temp / f"made{n}.pdf"
    try:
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
            out.write_bytes(story_pdf(text_html(path)))
        elif kind in WEB:
            return web_pdf(job, Path(path).resolve().as_uri(), job.get("landscape", False))
        elif kind in OFFICE:
            return office(job, path)
        else:
            raise ToolError(f"{Path(path).name}: this kind of file can't be turned into a PDF.")
    except (ToolError, OSError, subprocess.TimeoutExpired):
        raise
    except Exception as ex:
        raise ToolError(f"{Path(path).name} could not be read; it may be damaged. ({ex})") from ex
    return out



def files_to_pdf(job):
    files = []
    for path in job.files:
        files += unzip(job, path) if ext(path) == "zip" else [(path, path)]
    together = job.get("together", False) and len(files) > 1
    out = pymupdf.open() if together else None
    for n, (path, source) in enumerate(files):
        job.progress(n / len(files), Path(path).name)
        made = convert(job, path)
        if together:
            out.insert_pdf(pymupdf.open(made))
        else:
            target = job.out(source if source == path else Path(source).with_name(Path(path).name))
            job.write(target, Path(made).read_bytes())
    if together:
        job.save(out, job.out(files[0][1], " - combined"))


def unzip(job, path):
    """Files from a ZIP that can become PDFs, in natural order."""
    found, total = [], 0
    folder = job.temp / f"zip{len(list(job.temp.iterdir()))}"
    with zipfile.ZipFile(path) as z:
        names = [i for i in z.infolist() if not i.is_dir() and ext(i.filename) in ALL - {"zip"}
                 and not Path(i.filename).name.startswith(".") and "__MACOSX" not in i.filename]
        names.sort(key=lambda i: [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", i.filename.lower())])
        if not names:
            raise ToolError(f"{path.name} has no files in it that can become a PDF.")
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
    return found


def web_to_pdf(job):
    addresses = [a.strip() for a in job["address"].split("\n") if a.strip()]
    if not addresses and not job.files:
        raise ToolError("Write a web address, or add an HTML file.")
    home = job.folder or Path.home() / "Downloads"
    for n, address in enumerate(addresses):
        if not re.match(r"https?://", address):
            address = "https://" + address
        job.progress(n / len(addresses), address)
        made = web_pdf(job, address, job.get("landscape", False))
        title = pymupdf.open(made).metadata.get("title") or re.sub(r"https?://(www\.)?", "", address)
        job.write(job.out(home / (title.replace("/", "-")[:80].strip() + ".pdf")), made.read_bytes())
    if job.files:
        files_to_pdf(job)


def scan(job):
    if not job.get("device"):
        raise ToolError("No scanner found. Turn it on, connect it, and open this tool again.")
    out, pages = pymupdf.open(), int(job["count"])
    for n in range(pages):
        job.progress(n / pages, f"Scanning page {n + 1} of {pages}")
        image = job.temp / f"scan{n}.png"
        done = subprocess.run([program("scanimage"), "-d", job["device"], "--format=png", "--mode", job["mode"],
                               "--resolution", str(job["dpi"]), "-o", str(image)], capture_output=True, text=True, timeout=600)
        if done.returncode or not image.exists() or not image.stat().st_size:
            raise ToolError("The scanner did not answer: " + (done.stderr.strip().split("\n")[-1] or "unknown problem"))
        im = load_image(image).convert("L" if job["mode"] != "Color" else "RGB")
        data = io.BytesIO()
        im.save(data, "JPEG", quality=85)
        w, h = (v * 72 / int(job["dpi"]) for v in im.size)
        out.new_page(width=w, height=h).insert_image((0, 0, w, h), stream=data.getvalue())
    if job.get("ocr"):
        from .pages import ocr_languages, ocr_page
        for page in out if job["language"] in ocr_languages() else ():
            job.progress(0.95, "Reading the text")
            ocr_page(page, job["language"])
    home = job.folder or Path.home() / "Documents"
    job.save(out, job.out(home / f"Scan {datetime.datetime.now():%Y-%m-%d %H.%M}.pdf"))


def scanners():
    if not program("scanimage"):
        return []
    try:
        out = subprocess.run([program("scanimage"), "-f", "%d|%v %m%n"], capture_output=True, text=True, timeout=40).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    return [tuple(line.split("|", 1)) for line in out.splitlines() if "|" in line]
