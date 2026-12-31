<p align="center"><img src="icon/edit-pdf.png" width="128" alt=""></p>
<h1 align="center">Blue Pencil</h1>
<p align="center">A PDF editor and toolbox for macOS and Linux.<br>Change the words in a PDF, sign it, or merge, split, shrink and convert files. No account, no cloud.</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/editor-dark.png">
    <img src="docs/images/editor.png" width="800" alt="The editor, with a line of an agreement being changed">
  </picture>
</p>

## Install

Paste this into a terminal. The same command also updates it.

```sh
curl -fsSL https://raw.githubusercontent.com/Iamshaibaz/edit-pdf/main/install.sh | bash
```

- **macOS** 14.4 (Sonoma) or newer, on Apple silicon or Intel. No password needed.
- **Linux**: Debian 13, Ubuntu 24.04 and newer, Fedora, openSUSE, Arch and their relatives, on 64-bit Intel, AMD or ARM. If `curl` is missing, put `wget -qO-` in place of `curl -fsSL`.

The command brings everything along, so there is nothing else to install: Python, text recognition in 21 languages and, if it's missing, LibreOffice, which reads Word, Excel and PowerPoint files.

- Leave out LibreOffice, and on Linux the other packages from your distribution: put `bash -s -- --no-deps` in place of `bash`.
- Remove Blue Pencil: put `bash -s -- --uninstall` in place of `bash`. Your settings and saved signatures stay.
- Without a terminal, on a Mac: get the disk image for [Apple silicon](https://github.com/Iamshaibaz/edit-pdf/releases/latest/download/Blue-Pencil-Apple-silicon.dmg) or [Intel](https://github.com/Iamshaibaz/edit-pdf/releases/latest/download/Blue-Pencil-Intel.dmg), open it and drag Blue Pencil onto Applications. macOS blocks it the first time, because it isn't registered with Apple: click **Done**, then go to System Settings › Privacy & Security, scroll down and click **Open Anyway**. For Office files, also get [LibreOffice](https://www.libreoffice.org).

## What it does

<table>
  <tr>
    <td width="50%" valign="top"><img src="docs/images/marks.png" alt="A page with highlighted words and two signatures"><br><b>Mark and sign.</b> Highlight, draw, add notes, fill in forms, and sign with a drawn, typed or photographed signature.</td>
    <td width="50%" valign="top"><img src="docs/images/organize.png" alt="All pages of a PDF as small pictures"><br><b>Organize pages.</b> Drag them into a new order, turn, copy or delete them, or add pages from another file.</td>
  </tr>
  <tr>
    <td valign="top"><img src="docs/images/home.png" alt="The home screen with all tools"><br><b>52 tools in one place.</b> Search for what you want to do, or drop a file on the window.</td>
    <td valign="top"><img src="docs/images/merge.png" alt="Three PDFs, ready to be merged"><br><b>Join almost anything.</b> Merge takes PDFs, pictures, Office files, saved web pages and e-books, in the order you like.</td>
  </tr>
</table>

### In the editor

| Tool | Key | Use it to |
| --- | --- | --- |
| **Select**, Hand | V, H | select text, move or delete notes and shapes, fill in forms, or drag the page around |
| **Edit text** | X | click a line and change its words, right on the page |
| **Add text**, Picture, Sign | T, I, S | place new text, a picture or your signature anywhere |
| **Highlight**, Draw, Shapes, Note | L, D, B, N | mark words, underline or strike them out, and add drawings, boxes, circles, arrows and notes |
| **Cover**, Redact | W, E | paint an area white (Cover), or black it out and delete what is below it from the file (Redact) |
| **Crop**, Form | C, F | crop one page or all, add text fields and tick boxes |

Find, undo, save and zoom have the usual keys, with ⌘ on a Mac and Ctrl on Linux. The app follows the light or dark mode of your computer.

### All tools

| For | Tools |
| --- | --- |
| **Organize** | merge, split, reorder, remove, extract and rotate pages, scan paper, start with an empty page |
| **Optimize** | compress, recognize text in scans (OCR), repair, make grey, flatten, resize pages |
| **To PDF** | pictures (also HEIC and SVG), Word, PowerPoint, Excel, web pages, e-books, text, Markdown, e-mail, ZIP and more |
| **From PDF** | Word, ODT, RTF, PowerPoint, Excel, CSV, pictures, text, Markdown, web page, EPUB, PDF/A, or just the pictures inside |
| **Edit** | watermark, page numbers, header and footer, crop, forms, title and author |
| **Security** | protect with a password, unlock with it, sign, redact words or areas, remove metadata, compare two versions |
| **AI** | summarize, chat, translate |

## Good to know

- **Your originals are safe.** Tools save new files next to the original and never replace one. Only Save in the editor changes the open file, and a password stays on it.
- **AI stays on your computer, too.** These three tools use a model that you have loaded in [LM Studio](https://lmstudio.ai) or a compatible program. Blue Pencil never loads one itself. If you enter the address of another computer under **Server**, the text of the PDF is sent there.
- **Redact words** also covers form answers, notes, links, bookmarks and document details. It can't look into pictures and attached files, and can miss a word that is split over two lines, so check the result before you share it.
- **Text recognition** knows English, Hindi, Telugu, Tamil, Kannada, Malayalam, Marathi, Bengali, Urdu, Gujarati, Punjabi, Arabic, French, German, Spanish, Italian, Portuguese, Russian, Japanese, Korean and simplified Chinese.
- **Scanning** works with SANE on Linux. On a Mac, Image Capture opens for it.

## Limits

- Edit text works on one line at a time. Paragraphs don't flow into the next line, and a line that gets too long is made smaller. If the PDF's own font lacks a letter, a similar one is used.
- Text in Hindi, Telugu, Arabic and other joined scripts can be added, but not edited.
- Word, Excel and PowerPoint files made from a PDF rebuild its layout. Complicated pages need some tidying.
- HTML files are opened without the internet, so pictures from the web are missing. For a web page, give its address.
- Not supported: DWG, DjVu, CHM and CBR files, making MOBI files, and sending a PDF to others for signing.

## Work on it

Needs Python 3.12 or newer.

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
./edit-pdf file.pdf
```

| Command | Does |
| --- | --- |
| `packaging/ocr-languages.sh tessdata` | gets the files for text recognition |
| `./run-tests` | runs all tests |
| `packaging/build-mac.sh` | builds the Mac app and its disk image in `dist/`; needs a Mac, [uv](https://docs.astral.sh/uv) and Apple's command line tools |
| `EDIT_PDF_FROM=dist bash install.sh` | installs what you built. On Linux it is `EDIT_PDF_FROM=.`, for the code in this folder |

`core/` does the PDF work and knows nothing about windows, `ui/` is the window. `core/registry.py` lists every tool with its options, and `core/worker.py` runs one in a process of its own. Built with [PyMuPDF](https://pymupdf.readthedocs.io), [Qt for Python](https://doc.qt.io/qtforpython-6/) and [Tesseract](https://github.com/tesseract-ocr/tesseract).

To publish a version, change it in `VERSION` and push a tag such as `v1.0.1`. GitHub then runs all tests on Linux and on Macs with Intel and Apple silicon, builds the disk images and publishes them.

## Licence

[GNU AGPL 3.0](LICENSE). You may use, change and share Blue Pencil for free. Whoever gets it from you, changed or not, must also get its source code and the same rights. So must people who use your changed version over a network. [What it is made of](THIRD-PARTY.md)
