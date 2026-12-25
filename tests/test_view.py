from pathlib import Path
import unittest, sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent" / "bench"))
from pages import Viewer


class ReadOnly(unittest.TestCase):
    def setUp(self):
        self.v = Viewer([])
        self.v.files = [{"role": "MAIN_PDF", "path": "doc.pdf"}]
        self.v.data = {1: ("pdf", ["x" * 30 + " A term and B term " + "x" * 120, "second"], None)}

    def test_recoverable(self):
        args = {"page": 1, "file": 1}
        a = self.v.handle("pages", args)
        b = self.v.handle("pages", args)
        self.assertLess(len(b[0]["text"]), len(a[0]["text"]))
        self.assertEqual(a, self.v.handle("pages", {**args, "repeat": True}))
        self.assertIn("second", self.v.handle("pages", {**args, "page": 2})[0]["text"])

    def test_no_silent_loss(self):
        out = self.v.handle("find", dict(words="A term|B term"))[0]["text"]
        self.assertEqual(out.count("A term"), 1)
        self.assertEqual(out.count("B term"), 1)
        self.v.data[1] = ("pdf", ["A term"] * 85, None)
        self.assertIn("offset", self.v.handle("find", dict(words="A term"))[0]["text"])
        self.assertIn("unit 85", self.v.handle("find", dict(words="A term", offset=65))[0]["text"])

    def test_citation_anchors_and_continuation(self):
        self.v.data[1] = ("pdf", ["a" * 30000 + "end"], None)
        page = self.v.handle("pages", dict(page=1, file=1))[0]["text"]
        self.assertIn("offset 27000", page)
        self.assertIn("end", self.v.handle("pages", dict(page=1, file=1, offset=27000))[0]["text"])


if __name__ == "__main__":
    unittest.main()
