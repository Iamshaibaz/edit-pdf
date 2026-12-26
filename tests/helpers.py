import io
import shutil
import tempfile
import unittest
from pathlib import Path

import pymupdf
from PIL import Image

from core.job import Job
from core.registry import BY_ID, defaults


def picture(kind="PNG", size=(300, 200), color=(200, 40, 40)):
    im = Image.effect_noise(size, 60).convert("RGB")
    im.paste(color, (20, 20, 120, 120))
    out = io.BytesIO()
    im.save(out, kind)
    return out.getvalue()


class ToolCase(unittest.TestCase):
    def assertLooksLike(self, a, b, far=0.05):
        """Two drawn pages of the same size without a visible difference."""
        self.assertEqual((a.width, a.height), (b.width, b.height))
        self.assertLess(sum(abs(x - y) for x, y in zip(a.samples, b.samples)) / len(a.samples), far)

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="edit-pdf-test-"))
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def report(self, name="report.pdf", pages=3, **save):
        """Heading, mixed text, a bordered table, a picture and a link; one page per number."""
        doc = pymupdf.open()
        for n in range(1, pages + 1):
            p = doc.new_page()
            p.insert_text((72, 90), f"Chapter {n}", fontsize=24, fontname="hebo", color=(0.1, 0.3, 0.6))
            p.insert_text((72, 130), f"This is body text on page {n} with the word banana in it. The line goes on", fontsize=11)
            p.insert_text((72, 144), "over a second line.", fontsize=11)
            p.insert_text((72, 180), "Important", fontsize=11, fontname="hebo")
            p.insert_text((72, 210), "\u2022 first point", fontsize=11)
            p.insert_text((72, 226), "\u2022 second point", fontsize=11)
            for r, row in enumerate([("Item", "Price"), ("Tea", "1,250"), ("Code", "007")]):
                for c, cell in enumerate(row):
                    box = pymupdf.Rect(72 + c * 120, 260 + r * 24, 192 + c * 120, 284 + r * 24)
                    p.draw_rect(box, color=(0, 0, 0))
                    p.insert_text((box.x0 + 6, box.y0 + 16), cell, fontsize=11)
            p.insert_image((72, 360, 222, 460), stream=picture())
            p.insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(72, 170, 140, 184), "uri": "https://example.com/"})
        doc.set_toc([[1, f"Chapter {n}", n] for n in range(1, pages + 1)])
        doc.set_metadata({"title": "Fruit report", "author": "Someone Private"})
        path = self.dir / name
        doc.save(path, **save)
        return path

    def run_tool(self, tool, *files, passwords=None, **options):
        spec = BY_ID[tool]
        unknown = set(options) - set(defaults(spec)) - {"server"}
        self.assertFalse(unknown, f"{tool} has no option {unknown}")
        out = self.dir / "out"
        out.mkdir(exist_ok=True)
        self.job = Job(files, {**defaults(spec), **options}, out, passwords)
        self.addCleanup(self.job.close)
        before = [Path(f).read_bytes() for f in files]
        spec.run(self.job)
        self.assertEqual(before, [Path(f).read_bytes() for f in files], "a source file was changed")
        return self.job.results

    def pdf(self, tool, *files, **options):
        results = self.run_tool(tool, *files, **options)
        self.assertEqual(len(results), 1, self.job.notes)
        return pymupdf.open(results[0])
