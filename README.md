# Blue Pencil

A PDF editor and toolbox for Linux: edit the text in a PDF, sign, merge, split, compress, convert and more. Everything runs on your computer; files are never uploaded.

Built with Python, PySide6 (Qt 6) and PyMuPDF. Follows the desktop's light or dark mode.

## Editor

Continuous pages, smooth zoom (Ctrl+wheel), find (Ctrl+F), undo and redo, and a page overview to drag pages around in.

| Tool | Key | |
|---|---|---|
| Select | V | Select text, move or delete notes and shapes, fill in forms |
| Edit text | X | Click a line and change its words, right on the page |
| Add text, Picture, Sign | T, I, S | Signatures can be drawn, typed or taken from a photo |
| Highlight, Draw, Shapes, Note | L, D, B, N | Also underline, strike out, boxes, circles, lines, arrows |
| Cover, Redact | W, E | Cover paints over; Redact removes what is below from the file |
| Crop, Form | C, F | Crop one or all pages; add text fields and tick boxes |

A PDF with a password keeps it when saved.

## Tools

- **Organize**: merge, split, organize, remove, extract and rotate pages, scan, blank PDF
- **Optimize**: compress, OCR, repair, grayscale, flatten, resize pages
- **Convert to PDF**: pictures (also HEIC, SVG), Word, PowerPoint, Excel, web pages, e-books, text, Markdown, e-mail, ZIP and more
- **Convert from PDF**: Word, ODT, RTF, PowerPoint, Excel, CSV, pictures, text, Markdown, HTML, EPUB, PDF/A, extract images
- **Edit**: watermark, page numbers, header and footer, crop, details
- **Security**: protect, unlock (with the password), redact words, remove metadata, compare
- **AI**: summarize, chat, translate. These use a model already loaded in LM Studio (or a compatible server) on this computer; the app never loads one itself

New files are saved next to the original. Existing files are never replaced.

## Limits

- Edit text works one line at a time; paragraphs don't re-flow, and a line that gets too long is shrunk. A similar font is used when the PDF's own lacks a letter. Underlines keep their length
- Text in Hindi, Telugu, Arabic and other joining scripts can be added but not edited
- An edited line is stored after the rest of the page, so programs that copy out all the text may list it last
- PDF to Word and Excel rebuild the layout; complicated pages need some tidying
- Not supported: DWG, DjVu, CHM and CBR files, MOBI output, sending a PDF to others for signing

## Install

```bash
python3 -m venv --system-site-packages .venv
.venv/bin/pip install -r requirements.txt
./edit-pdf [file.pdf ...]
```

Some tools use programs from your distribution: LibreOffice (Office files), Ghostscript (PDF/A, repair), `tesseract-langpack-eng` or other language packs (OCR), `scanimage` (scanning), fontconfig (matching fonts).

## Code

`core/` does the PDF work and knows nothing about windows. `core/registry.py` lists every tool with its options, and `core/worker.py` runs one in its own process. `ui/` is the window.

```bash
./run-tests
```
