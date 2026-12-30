# What Blue Pencil is made of

The app brings these programs and libraries along, unchanged, but without the parts it doesn't need. Their licence texts are in the folder [licences](licences), next to each library inside the app, or behind the links.

| Part | What it does here | Licence |
| --- | --- | --- |
| [PyMuPDF](https://pymupdf.readthedocs.io) and [MuPDF](https://mupdf.com) | read, show and write PDFs | AGPL-3.0 |
| Inside MuPDF: FreeType, HarfBuzz, Leptonica, OpenJPEG, Little CMS, zxing-cpp, zint and others, and the fonts Noto, Charis SIL, Droid Sans Fallback and those by URW | pictures, letters and barcodes in PDFs | [BSD, MIT, Apache-2.0, OFL-1.1 and others](licences/MuPDF.txt) |
| [Tesseract](https://github.com/tesseract-ocr/tesseract), also inside MuPDF, and [its language files](https://github.com/tesseract-ocr/tessdata_fast) | reads text in scans | Apache-2.0 |
| [Qt and Qt for Python](https://doc.qt.io/qtforpython-6/), with Qt WebEngine | the window, and web pages | LGPL-3.0; [what Qt itself uses](https://doc.qt.io/qt-6/licenses-used-in-qt.html); the Chromium in Qt WebEngine: [BSD, LGPL-2.1 and others](https://doc.qt.io/qt-6/qtwebengine-licensing.html) |
| [Python](https://www.python.org) | runs the app | PSF-2.0; [OpenSSL and others in it](https://docs.python.org/3.13/license.html): Apache-2.0, MIT, BSD |
| [pillow-heif](https://github.com/bigcat88/pillow_heif), with libheif, libde265 and x265 | HEIC photos | BSD-3-Clause; libheif and libde265: LGPL-3.0 or later; x265: GPL-2.0 or later |
| [Pillow](https://python-pillow.github.io) | other pictures | MIT-CMU; the libraries in it: BSD, MIT and others |
| [python-docx](https://github.com/python-openxml/python-docx), [python-pptx](https://github.com/scanny/python-pptx), [openpyxl](https://openpyxl.readthedocs.io), et-xmlfile | Word, PowerPoint and Excel files | MIT |
| [XlsxWriter](https://github.com/jmcnamara/XlsxWriter) | Excel files | BSD-2-Clause |
| [lxml](https://lxml.de), [Markdown](https://python-markdown.github.io) | web pages and Markdown | BSD-3-Clause; in lxml, libxml2 and libxslt: MIT, libiconv: LGPL-2.1 or later |
| [fontTools](https://github.com/fonttools/fonttools) | fonts | MIT |
| typing-extensions | | PSF-2.0 |

LibreOffice and, on Linux, Ghostscript, SANE and fontconfig are installed as programs of their own.

## Source code

The source code of Blue Pencil is on [GitHub](https://github.com/Iamshaibaz/edit-pdf), with a tag for each version. For the parts under the AGPL, LGPL and GPL, this is the source code of the versions in the app:

- [PyMuPDF 1.28.2](https://github.com/pymupdf/PyMuPDF/tree/1.28.2) and [MuPDF 1.28.2](https://mupdf.com/downloads/archive/mupdf-1.28.2-source.tar.gz)
- [Qt 6.12.1](https://download.qt.io/official_releases/qt/6.12/6.12.1/single/), [Qt WebEngine 6.140.0](https://download.qt.io/official_releases/qtwebengine/6.140/6.140.0/src/) and [Qt for Python 6.12.1](https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.1-src/)
- [libheif 1.23.7](https://github.com/strukturag/libheif/tree/v1.23.7), [libde265 1.1.3](https://github.com/strukturag/libde265/tree/v1.1.3) and [x265 4.3](https://github.com/Multicorewareinc/x265/tree/4.3)
- [libiconv 1.18](https://ftp.gnu.org/pub/gnu/libiconv/libiconv-1.18.tar.gz), which is built into [lxml 6.2.1](https://github.com/lxml/lxml/tree/lxml-6.2.1)

Qt, libheif, libde265 and x265 are files of their own inside the app, so you can put your own versions in their place.
