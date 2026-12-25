"""Portable transport and source regressions. These fixtures contain no publications."""

import io
import unittest

import openpyxl

from pages import Viewer
from workflow import validate


class Supplement(unittest.TestCase):
    def test_tabular_text(self):
        for name in ("note.txt", "table.csv", "extra.tsv"):
            viewer = Viewer([])
            viewer.files = [{"role": "SUPPORTING", "path": name}]
            viewer.load(1, name, b"Table S2\nAlpha\tBeta\n")
            a = viewer.handle("pages", dict(file=1, page=2))
            self.assertIn("Alpha", a[0]["text"])

    def test_sheet_and_row_binding(self):
        wb = openpyxl.Workbook()
        wb.active.title = "Table S3"
        wb.active["D4"] = "label"
        wb.active["E4"] = 0
        out = io.BytesIO()
        wb.save(out)
        viewer = Viewer([])
        viewer.load(1, "sheet.xlsx", out.getvalue())
        result = viewer.handle("find", dict(words="label"))[0]["text"]
        for key in ("Table S3", "D4=label", "E4=0"):
            self.assertIn(key, result)

    def test_malformed_answer_rejected(self):
        for ans in [
            {},
            dict(scope_only=1, rows=[], gaps=[], coverage=[]),
            dict(scope_only=False, rows=[], gaps=["x"] * 5, coverage=[]),
        ]:
            with self.assertRaises(ValueError):
                validate(ans)
