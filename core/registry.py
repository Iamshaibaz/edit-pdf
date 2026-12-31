"""Every tool in the app: what it's called, what it takes, and what runs it."""
from dataclasses import dataclass

from . import ai, from_pdf, pages, to_pdf


@dataclass(frozen=True)
class Opt:
    key: str
    kind: str        # choice, text, lines, pages, number, slider, switch, color, password, image, scanner, ocr
    label: str
    default: object = ""
    choices: tuple = ()      # ((value, label), ...), or (lowest, highest) for number and slider
    hint: str = ""
    when: tuple = ()         # (other option, value): only shown then


@dataclass(frozen=True)
class Tool:
    id: str
    name: str
    about: str
    group: str
    icon: str
    run: object = None       # None: opens in the editor instead
    options: tuple = ()
    takes: frozenset = frozenset({"pdf"})
    many: bool = True
    button: str = ""
    editor: str = ""         # editor tool or panel to start with
    files: bool = True       # False when it needs no input file
    also: str = ""           # more words the search box should find it by


PAGES = Opt("pages", "pages", "Pages", "", hint="All pages, or 1-3, 5, 8-")
FONT = Opt("font", "choice", "Font", "Sans", (("Sans", "Sans"), ("Serif", "Serif"), ("Mono", "Mono")))
SPOT = tuple((f"{a} {b}", f"{a} {b}".capitalize()) for a in ("top", "bottom") for b in ("left", "center", "right"))
PAPER = (("fit", "Same as picture"), ("A4", "A4"), ("Letter", "Letter"), ("A3", "A3"), ("A5", "A5"))
TOGETHER = Opt("together", "switch", "Put everything in one PDF", False)
DPI = (("96", "Screen (96)"), ("150", "Good (150)"), ("300", "Print (300)"))

ORGANIZE, OPTIMIZE, TO, FROM, EDIT, SECURE, AI = GROUPS = (
    "Organize", "Optimize", "Convert to PDF", "Convert from PDF", "Edit", "Security", "AI")
COLORS = {ORGANIZE: "#ff6b4a", OPTIMIZE: "#34b36a", TO: "#3b82f6", FROM: "#8b5cf6",
          EDIT: "#e0499a", SECURE: "#5b6b8c", AI: "#0ea5a5"}

TOOLS = (
    Tool("merge", "Merge PDF", "Join PDFs, pictures and documents in the order you like", ORGANIZE, "merge", pages.merge,
         (Opt("bookmarks", "switch", "Add a bookmark for each file", True),), frozenset(to_pdf.ALL - {"zip"}),
         button="Merge", also="combine join"),
    Tool("split", "Split PDF", "Cut one PDF into several files", ORGANIZE, "split", pages.split,
         (Opt("mode", "choice", "Split", "every", (("every", "Every few pages"), ("ranges", "By page ranges"), ("bookmarks", "At bookmarks"))),
          Opt("size", "number", "Pages in each file", 1, (1, 999), when=("mode", "every")),
          Opt("ranges", "text", "Ranges, one file each", "", hint="1-3, 4-10, 11-", when=("mode", "ranges"))), button="Split"),
    Tool("organize", "Organize PDF", "Drag pages into a new order, turn, copy or delete them", ORGANIZE, "grid", editor="organize",
         many=False, also="rearrange reorder sort move pages"),
    Tool("remove", "Remove pages", "Delete the pages you don't need", ORGANIZE, "page-minus", pages.remove_pages,
         (Opt("pages", "pages", "Pages to remove", "", hint="2, 5-7"),), button="Remove pages", also="delete"),
    Tool("extract", "Extract pages", "Take some pages out into a new PDF", ORGANIZE, "page-out", pages.extract_pages,
         (Opt("pages", "pages", "Pages to take out", "", hint="2, 5-7"),), button="Extract"),
    Tool("rotate", "Rotate PDF", "Turn pages in one or many PDFs", ORGANIZE, "rotate", pages.rotate,
         (Opt("angle", "choice", "Turn", "90", (("90", "Right"), ("270", "Left"), ("180", "Upside down"))), PAGES), button="Rotate"),
    Tool("scan", "Scan to PDF", "Scan paper straight into a PDF", ORGANIZE, "scan", to_pdf.scan,
         (Opt("device", "scanner", "Scanner"), Opt("count", "number", "Pages to scan", 1, (1, 200)),
          Opt("mode", "choice", "Colour", "Color", (("Color", "Colour"), ("Gray", "Grey"))),
          Opt("dpi", "choice", "Quality", "300", (("150", "Draft (150)"), ("300", "Good (300)"), ("600", "Fine (600)"))),
          Opt("ocr", "switch", "Make the text searchable", True),
          Opt("language", "ocr", "Language of the text", "eng", when=("ocr", True))), files=False, button="Scan"),
    Tool("create", "Create PDF", "Start with an empty page", ORGANIZE, "page-plus", editor="blank", files=False, also="new blank"),

    Tool("compress", "Compress PDF", "Make files smaller for e-mail and uploads", OPTIMIZE, "compress", pages.compress,
         (Opt("level", "choice", "Level", "recommended", (("light", "Light, best quality"), ("recommended", "Recommended"),
                                                           ("strong", "Strong, smallest"))),), button="Compress", also="reduce size shrink"),
    Tool("ocr", "OCR PDF", "Make scanned pages searchable and copyable", OPTIMIZE, "ocr", pages.ocr,
         (Opt("language", "ocr", "Language of the text", "eng"),
          Opt("force", "switch", "Also read pages that already have text", False)), button="Read text", also="recognize recognise scan text"),
    Tool("repair", "Repair PDF", "Rescue what can be read from a damaged file", OPTIMIZE, "repair", pages.repair, button="Repair", also="fix recover"),
    Tool("grayscale", "Grayscale PDF", "Turn all colours into shades of grey", OPTIMIZE, "contrast", pages.grayscale,
         button="Make grey", also="black white grey gray"),
    Tool("flatten", "Flatten PDF", "Fix form answers and notes into the page", OPTIMIZE, "layers", pages.flatten, button="Flatten"),
    Tool("resize", "Resize pages", "Change every page to A4, Letter and more", OPTIMIZE, "resize", pages.resize,
         (Opt("size", "choice", "Paper", "A4", tuple((k, k) for k in pages.SIZES)),
          Opt("direction", "choice", "Direction", "auto", (("auto", "Same as page"), ("portrait", "Upright"), ("landscape", "Sideways"))),
          Opt("margin", "number", "Extra margin (points)", 0, (0, 100))), button="Resize"),

    Tool("img-pdf", "Images to PDF", "JPG, PNG, HEIC, WebP, TIFF, GIF, BMP", TO, "image", to_pdf.files_to_pdf,
         (Opt("together", "switch", "Put everything in one PDF", True), Opt("size", "choice", "Page size", "fit", PAPER),
          Opt("margin", "choice", "Margin", "0", (("0", "None"), ("20", "Small"), ("40", "Big")))),
         frozenset(to_pdf.IMAGES | {"svg"}), button="Convert", also="jpg jpeg png photo picture heic tiff svg gif bmp jfif heif"),
    Tool("word-pdf", "Word to PDF", "DOC, DOCX, ODT, RTF, Pages, WPS", TO, "doc", to_pdf.files_to_pdf, (TOGETHER,),
         frozenset(to_pdf.WORD), button="Convert", also="docx odt rtf"),
    Tool("ppt-pdf", "PowerPoint to PDF", "PPT, PPTX, ODP slides", TO, "slides", to_pdf.files_to_pdf, (TOGETHER,),
         frozenset(to_pdf.SLIDES), button="Convert", also="pptx presentation"),
    Tool("excel-pdf", "Excel to PDF", "XLS, XLSX, ODS, CSV sheets", TO, "sheet", to_pdf.files_to_pdf, (TOGETHER,),
         frozenset(to_pdf.SHEETS), button="Convert", also="xlsx csv spreadsheet"),
    Tool("web-pdf", "Web page to PDF", "Save a web address or an HTML file", TO, "globe", to_pdf.web_to_pdf,
         (Opt("address", "lines", "Web addresses, one per line", "", hint="https://example.com"),
          Opt("landscape", "switch", "Sideways pages", False)), frozenset(to_pdf.WEB), files=False, button="Convert", also="html url website link"),
    Tool("book-pdf", "E-book to PDF", "EPUB, MOBI, FB2, CBZ comics, XPS", TO, "book", to_pdf.files_to_pdf, (TOGETHER,),
         frozenset(to_pdf.BOOKS - {"svg"}), button="Convert", also="kindle epub mobi"),
    Tool("text-pdf", "Text to PDF", "TXT, Markdown, XML, JSON, e-mail (EML)", TO, "text", to_pdf.files_to_pdf, (TOGETHER,),
         frozenset(to_pdf.TEXT), button="Convert", also="md markdown email"),
    Tool("any-pdf", "Any file to PDF", "Mixed files, ZIPs, Publisher, Visio, DXF and more", TO, "convert", to_pdf.files_to_pdf, (TOGETHER,),
         frozenset(to_pdf.ALL - {"pdf"}), button="Convert", also="zip pub vsd dxf converter"),

    Tool("pdf-word", "PDF to Word", "Editable DOCX, ODT, RTF or DOC", FROM, "doc", from_pdf.to_word,
         (Opt("format", "choice", "Format", "docx", (("docx", "Word (DOCX)"), ("odt", "ODT"), ("rtf", "RTF"), ("doc", "Old Word (DOC)"))),),
         button="Convert", also="docx odt rtf"),
    Tool("pdf-ppt", "PDF to PowerPoint", "Slides with text you can edit", FROM, "slides", from_pdf.to_powerpoint, button="Convert", also="pptx"),
    Tool("pdf-excel", "PDF to Excel", "Pull tables into a spreadsheet", FROM, "sheet", from_pdf.to_excel, button="Convert", also="xlsx table"),
    Tool("pdf-img", "PDF to images", "JPG, PNG, WebP, TIFF, BMP, GIF, SVG", FROM, "image", from_pdf.to_images,
         (Opt("format", "choice", "Format", "jpg", tuple((k, k.upper()) for k in ("jpg", "png", "webp", "tiff", "bmp", "gif", "svg"))),
          Opt("dpi", "choice", "Quality", "150", DPI), PAGES), button="Convert", also="jpg png picture"),
    Tool("pdf-text", "PDF to text", "Just the words, as a TXT file", FROM, "text", from_pdf.to_text, button="Extract text", also="txt extract"),
    Tool("pdf-md", "PDF to Markdown", "Headings, lists and tables kept", FROM, "markdown", from_pdf.to_markdown, button="Convert", also="md"),
    Tool("pdf-epub", "PDF to e-book", "EPUB for phones, tablets and Kindle", FROM, "book", from_pdf.to_epub, button="Convert", also="epub mobi"),
    Tool("pdf-html", "PDF to web page", "One HTML file with everything in it", FROM, "globe", from_pdf.to_html, button="Convert", also="html"),
    Tool("pdf-csv", "PDF to CSV", "Tables as plain rows and commas", FROM, "table", from_pdf.to_csv, button="Convert"),
    Tool("pdf-pics", "Extract images", "Save the pictures inside a PDF", FROM, "images", from_pdf.extract_images, button="Extract"),
    Tool("pdfa", "PDF to PDF/A", "The format for long-term archiving", FROM, "archive", from_pdf.to_pdfa, button="Convert", also="archive"),

    Tool("edit", "Edit PDF", "Change text, add text, pictures and shapes", EDIT, "edit", editor="edit", many=False, also="change words text"),
    Tool("annotate", "Annotate PDF", "Highlight, underline, draw and add notes", EDIT, "highlight", editor="highlight", many=False, also="comment mark note"),
    Tool("forms", "Fill in a form", "Type into forms and tick boxes", EDIT, "form", editor="select", many=False, also="filler"),
    Tool("make-form", "Create a form", "Add text fields and tick boxes to a PDF", EDIT, "form-plus", editor="field", many=False, also="fillable"),
    Tool("watermark", "Add watermark", "Stamp text or a picture across the pages", EDIT, "stamp", pages.watermark,
         (Opt("kind", "choice", "Watermark", "text", (("text", "Text"), ("image", "Picture"))),
          Opt("text", "text", "Text", "CONFIDENTIAL", when=("kind", "text")),
          Opt("color", "color", "Colour", "#d63b3b", when=("kind", "text")),
          Opt("image", "image", "Picture", "", when=("kind", "image")),
          Opt("size", "slider", "Width (% of page)", 60, (10, 100)), Opt("opacity", "slider", "Strength (%)", 25, (5, 100)),
          Opt("angle", "slider", "Slant", 45, (-90, 90)),
          Opt("position", "choice", "Place", "middle center", (("middle center", "Middle"), ("tile", "Repeat over the page"), *SPOT)),
          Opt("below", "switch", "Behind the text", False), PAGES), button="Add watermark"),
    Tool("numbers", "Page numbers", "Number the pages, any style and place", EDIT, "hash", pages.page_numbers,
         (Opt("position", "choice", "Place", "bottom center", SPOT),
          Opt("format", "choice", "Style", "{n}", (("{n}", "1"), ("{n} / {total}", "1 / 10"), ("Page {n}", "Page 1"), ("Page {n} of {total}", "Page 1 of 10"))),
          Opt("start", "number", "First number", 1, (0, 99999)), Opt("size", "number", "Text size", 11, (5, 48)),
          FONT, Opt("color", "color", "Colour", "#333333"), PAGES), button="Add numbers"),
    Tool("header", "Header and footer", "Repeat a title, date or file name", EDIT, "header", pages.header_footer,
         (*(Opt(k, "text", k.replace("head_", "Header, ").replace("foot_", "Footer, "), "",
                hint="{n} page, {total} pages, {date}, {file}") for k in pages.SPOTS),
          Opt("size", "number", "Text size", 10, (5, 48)), FONT, Opt("color", "color", "Colour", "#333333"), PAGES), button="Add"),
    Tool("crop", "Crop PDF", "Cut away margins", EDIT, "crop", pages.crop,
         (Opt("mode", "choice", "Crop", "auto", (("auto", "Trim empty edges"), ("margins", "Set each side"))),
          *(Opt(k, "number", f"{k.capitalize()} (mm)", 10, (0, 500), when=("mode", "margins")) for k in ("left", "top", "right", "bottom")), PAGES),
         button="Crop", also="trim"),
    Tool("metadata", "Edit details", "Change title, author and keywords", EDIT, "tag", pages.metadata,
         tuple(Opt(k, "text", k.capitalize(), hint="Leave empty to keep; a space clears it") for k in ("title", "author", "subject", "keywords")), button="Save details", also="metadata"),

    Tool("protect", "Protect PDF", "Lock with a password and strong encryption", SECURE, "lock", pages.protect,
         (Opt("password", "password", "Password to open"), Opt("again", "password", "Password again"),
          Opt("no_print", "switch", "Don't allow printing", False), Opt("no_copy", "switch", "Don't allow copying text", False),
          Opt("no_edit", "switch", "Don't allow changes", False),
          Opt("owner", "password", "Owner password, only for the limits above")), button="Protect", also="encrypt lock password"),
    Tool("unlock", "Unlock PDF", "Remove a password you know", SECURE, "unlock", pages.unlock, button="Unlock", also="decrypt password remove"),
    Tool("sign", "Sign PDF", "Draw, type or add a picture of your signature", SECURE, "sign", editor="sign", many=False, also="signature"),
    Tool("redact", "Redact words", "Permanently remove names, numbers and more", SECURE, "redact", pages.redact,
         (Opt("words", "lines", "Words to remove, one per line"),
          Opt("fill", "choice", "Cover with", "black", (("black", "Black"), ("white", "White")))), button="Redact", also="black out hide"),
    Tool("redact-area", "Redact an area", "Draw boxes over what must disappear", SECURE, "erase", editor="redact", many=False, also="whiteout erase"),
    Tool("clean", "Remove metadata", "Strip author, history and hidden extras", SECURE, "tag-off", pages.clean, button="Remove", also="privacy"),
    Tool("compare", "Compare PDF", "See what changed between two versions", SECURE, "compare", pages.compare, button="Compare", also="difference"),

    Tool("summary", "Summarize PDF", "The key points, from AI on your computer", AI, "sparkle", editor="summary", many=False, also="summarise ai"),
    Tool("chat", "Chat with PDF", "Ask questions about a document", AI, "chat", editor="chat", many=False, also="ask question ai"),
    Tool("translate", "Translate PDF", "Another language, same layout", AI, "translate", ai.translate,
         (Opt("language", "choice", "Translate into", "Hindi", tuple((k, k) for k in ai.LANGUAGES)),), button="Translate", also="language"),
)
BY_ID = {t.id: t for t in TOOLS}


def defaults(tool):
    return {o.key: o.default for o in tool.options}
