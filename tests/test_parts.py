"""What the app is made of: THIRD-PARTY.md has to name the source code of the versions that are really inside."""
import ctypes
import re
import unittest

import lxml.etree
import pillow_heif
import pymupdf
from PySide6.QtCore import qVersion
from PySide6.QtWebEngineCore import qWebEngineVersion

from core.system import ROOT


@unittest.skipIf((ROOT / "packaging").exists(), "only for the installed app, which has the exact versions")
class Parts(unittest.TestCase):
    text = (ROOT / "THIRD-PARTY.md").read_text(encoding="utf-8")

    def test_source_code_is_of_these_versions(self):
        heif = pillow_heif.libheif_info()
        iconv = ctypes.c_int.in_dll(ctypes.CDLL(lxml.etree.__file__), "_libiconv_version").value
        for part, version in (("PyMuPDF", pymupdf.VersionBind), ("MuPDF", pymupdf.VersionFitz), ("Qt", qVersion()), ("Qt for Python", qVersion()),
                              ("Qt WebEngine", qWebEngineVersion()), ("lxml", ".".join(map(str, lxml.etree.LXML_VERSION[:3]))),
                              ("libiconv", f"{iconv >> 8}.{iconv & 255}"), ("libheif", heif["libheif"]),
                              ("libde265", heif["decoders"]["libde265"].split()[-1]), ("x265", re.search(r"\(([\d.]+)", heif["encoders"]["x265"])[1])):
            with self.subTest(part):
                self.assertRegex(self.text, rf"\[{part} {re.escape(version)}\]\([^)]*{re.escape(version)}")

    def test_licence_texts_came_along(self):
        files = {f for f in re.findall(r"\]\(([^):]+)\)", self.text)} | {"LICENSE", "licences/GPL-3.0.txt", "licences/LGPL-3.0.txt",
                                                                       "licences/LGPL-2.1.txt", "licences/Apache-2.0.txt"}
        self.assertEqual([f for f in sorted(files) if not (ROOT / f).exists()], [])
