# Edit-PDF

A small PDF editor for Linux. Built with Python, PySide6 (Qt 6) and PyMuPDF.

## Features

- **View**: page thumbnails on the left, zoom with +/- or Ctrl+wheel, F fits to width
- **Add text**: pick the Add text tool (T), click where it should go, type
- **Highlight**: drag a yellow box over an area (L)
- **Erase area**: drag a box to remove everything inside it, text included (E)
- **Pages**: rotate (R), move up/down (Ctrl+Up/Down), delete (Delete), insert pages from another PDF (Ctrl+I)
- **Undo**: Ctrl+Z, up to 30 steps
- **Save**: Ctrl+S or Ctrl+Shift+S; password-protected PDFs ask for the password

## Install

```bash
python3 -m venv --system-site-packages .venv
.venv/bin/pip install -r requirements.txt
./edit-pdf [file.pdf]
```
