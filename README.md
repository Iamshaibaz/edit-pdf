# Edit-PDF

A small PDF editor for Linux. Built with Python, PySide6 (Qt 6) and PyMuPDF.

## Features

- **View**: page thumbnails on the left, zoom with +/- or Ctrl+wheel, F fits to width
- **Edit text**: pick the Edit text tool (X), point at a line until a blue box appears, click it and change the words. Leave it empty to delete the line
- **Add text**: pick the Add text tool (T), click where it should go, type
- **Highlight**: drag a yellow box over an area (L)
- **Erase area**: drag a box to remove everything inside it, text included (E)
- **Pages**: rotate (R), move up/down (Ctrl+Up/Down), delete (Delete), insert pages from another PDF (Ctrl+I)
- **Undo**: Ctrl+Z, up to 30 steps
- **Save**: Ctrl+S or Ctrl+Shift+S; password-protected PDFs ask for the password

### Limits of Edit text

- It edits one line at a time; paragraphs don't re-flow. A line that gets too long is shrunk to fit
- The PDF's own font is reused when it holds every letter needed, otherwise a similar installed font (needs `fc-match`, part of fontconfig)
- Scanned pages, form fields, signature boxes, and languages with joining letters (Hindi, Telugu, Arabic...) can't be edited
- Underlines are drawn separately in a PDF, so they keep their old length
- Edited words are stored after the rest of the page, so programs that copy out all the text may list them last

## Install

```bash
python3 -m venv --system-site-packages .venv
.venv/bin/pip install -r requirements.txt
./edit-pdf [file.pdf]
```

## Test

```bash
.venv/bin/python -m unittest
```
