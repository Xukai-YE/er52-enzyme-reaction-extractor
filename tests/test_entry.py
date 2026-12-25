"""Synthetic source references only. The blind reader must keep its original decisions."""

import copy
import unittest

from er52_entry import assemble_book

import reader


def batch(
    ev="F1 T2 F12", value="17", text="[F1 table=2 row 12] F=17", note="-", status="P", gap=False
):
    fields = ["M", status, "Object", "-", "I", "O", "m", value, "u", "basis", ev, note]
    files = [
        dict(
            id="F1",
            provided=True,
            role="MAIN",
            sha256="1" * 64,
            sections=[text],
            image_locations=[],
            issues=[],
        )
    ]
    return dict(
        packet=dict(text=text, coverage=dict(files=files)),
        answer=dict(
            rows=["|".join(fields)],
            coverage=[],
            gaps=["F1 p1|missing"] if gap else [],
            scope_only=False,
        ),
    )


class EntryTest(unittest.TestCase):
    def result(self, *ps):
        old = reader.build("test", ps)
        frozen = copy.deepcopy(ps)
        z = assemble_book("test", ps)
        self.assertEqual(ps, frozen)
        extra = z.pop("completion")
        self.assertEqual(z, old)
        return extra

    def test_located_not_promoted(self):
        for ev in ("F1 T2 F12", "F1 Table 2 F12", "F1 table=2 F12; F1 p7 b3"):
            x = self.result(batch(ev))
            self.assertEqual(x["counts"]["located"], 1)
            self.assertEqual(x["locations"][0]["cell"], "F12")
            self.assertEqual(x["locations"][0]["match"], "exact")
            self.assertEqual(x["locations"][0]["disposition"], "review_only")

    def test_sheet_footnote(self):
        x = self.result(
            batch('F1 sheet="Sheet A" F12', text='[F1 sheet="Sheet A" row 12] F12=17[4]')
        )
        self.assertEqual(x["locations"][0]["match"], "footnote")

    def test_range_secondary_file_and_no_location(self):
        for ev in (
            "F12 p2",
            "F1 T2 F12 p3 b4",
            "F1 T2 F12; F8 p2",
            "F1 T2 F12:F15",
            "F1 p1 F12",
            "F1 T2 F12; F12 p3",
            "F1 T2 C12:F12",
            "F1 T2 F12 + F15",
            "F1 T2 F12; F12",
            "F1 T2 F12 / F12",
            "F1 T2 F12, F12",
            "F1 T2 F12-F14",
        ):
            with self.subTest(ev=ev):
                self.assertEqual(self.result(batch(ev))["counts"]["located"], 0)

    def test_conflicting_cell_or_wrong_sheet(self):
        for text in (
            "[F1 table=3 row 12] F=17",
            "[F1 table=2 row 14] F=17",
            "[F1 table=2 row 12] F=170",
            "[F1 table=2 row 12] F=17.0",
            "[F1 table=2 row 12] F=17\n[F1 table=2 row 12] F=17",
            "[F1 table=2 row 12] F=1 7",
            "[F1 table=2 row 12] E=17",
            "[F1 table=2 row 12] F=17±2",
            "[F2 table=2 row 12] F=17",
        ):
            with self.subTest(text=text):
                self.assertEqual(self.result(batch(text=text))["counts"]["located"], 0)

    def test_real_missing_file_is_not_a_cell(self):
        p = batch()
        p["packet"]["coverage"]["files"].append(
            dict(id="F12", provided=False, role="MAIN", issues=[], sha256="2" * 64)
        )
        self.assertEqual(self.result(p)["counts"]["located"], 0)

    def test_scope_only(self):
        p = batch()
        p["answer"]["scope_only"] = True
        x = self.result(p)
        self.assertEqual(x["followup"], "scope_only")
        self.assertEqual(x["locations"], [])

    def test_followup_is_explicit(self):
        p = batch(gap=True)
        self.assertEqual(self.result(p)["followup"], "pending")
        same = copy.deepcopy(p)
        same.pop("answer")
        self.assertEqual(self.result(p, same)["followup"], "no_new_view")
        changed = batch("F1 p4", text="[F1 p4 b5] Other text.")
        self.assertEqual(self.result(p, changed)["followup"], "received")
        self.assertEqual(self.result(batch())["followup"], "not_requested")

    def test_no_borrowed_cells(self):
        a = batch(gap=True, text="[F1 p4 b2] Different text.")
        b = batch(ev="F1 p4")
        self.assertEqual(self.result(a, b)["counts"]["located"], 0)

    def test_existing_uncertainty_stays_visible(self):
        for status in ("U", "N"):
            self.assertEqual(self.result(batch(status=status))["counts"]["located"], 0)
        self.assertEqual(
            self.result(batch(value="0", text="[F1 table=2 row 12] F=0"))["counts"]["located"], 0
        )
        self.assertEqual(self.result(batch(ev="F1 p3 b4"))["counts"]["located"], 0)


if __name__ == "__main__":
    unittest.main()
