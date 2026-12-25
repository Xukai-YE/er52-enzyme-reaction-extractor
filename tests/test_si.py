"""Fixtures contain invented document labels and readings only."""

import copy
import unittest
from types import SimpleNamespace

import si_select as si


def doc(fid, *units, role="SUPPORTING", targets=()):
    values = [(loc, f"[{fid} {loc}] {value}\n", 80) for loc, value in units]
    return SimpleNamespace(id=fid, units=values, r=role, q=list(targets))


def chosen(*docs, body="", cap=2000):
    raw = copy.deepcopy(docs)
    keys, info = si.select(docs, body, cap)
    assert raw == docs
    assert sum(len(d.units[j][1]) for d in docs for j in keys[d.id]) == info["sent"] <= cap
    return {d.id: [d.units[i][0] for i in sorted(keys[d.id])] for d in docs}


class Supplement(unittest.TestCase):
    def test_keyword_then_bundle(self):
        d = doc(
            "F2",
            ("p1 b1", "Index"),
            ("p2 b1", "Table S4. Product yield"),
            ("p2 b2", "Sample Name Value %"),
            ("p2 b3", "A 18"),
            ("p2 b4", "B n.d."),
            ("p2 b5", "n.d. means not detected"),
            ("p3 b1", "Author affiliations"),
        )
        self.assertEqual(chosen(d)["F2"], [f"p2 b{x}" for x in range(1, 6)])

    def test_printed_label_not_ordinal(self):
        d = doc(
            "F2",
            ("table=1 header", "Table S12. Summary"),
            ("table=1 row 1", "Unit"),
            ("table=1 row 2", "A=8"),
            ("table=1 foot", "a = not tested"),
            ("table=12 header", "Table S1. Other"),
            ("table=12 row 1", "Address"),
        )
        self.assertEqual(len(chosen(d, body="See Table S12.")["F2"]), 4)
        # A footnote about a negative result is independently relevant.
        _, info = si.select([d], "Table S120", 2000)
        self.assertNotIn("main_reference", info["groups"][0]["signals"])
        self.assertIn("readout", info["groups"][0]["signals"])
        _, info = si.select([d], "Table S12", 2000)
        self.assertIn("main_reference", info["groups"][0]["signals"])

    def test_large_sheet_cannot_starve_second_file(self):
        d = doc(
            "F2",
            ("table=1 header", "Product yield (%)"),
            *[(f"table=1 row {i}", "A=1 B=2") for i in range(1, 300)],
        )
        e = doc("F3", ("p2 b1", "Substrate conversion 25%"))
        a = chosen(d, e, cap=270)
        self.assertTrue(a["F2"] and a["F3"])

    def test_docx_context(self):
        d = doc(
            "F3",
            ("para 1", "Supplementary Table 8. Results"),
            ("table=4 row 1", "A=Name"),
            ("table=4 row 2", "A=Y"),
            ("para 2", "Note: ND = not detected."),
            ("para 3", "Acknowledgements"),
        )
        self.assertEqual(
            chosen(d, body="Supplementary Table 8")["F3"],
            ["para 1", "table=4 row 1", "table=4 row 2", "para 2"],
        )

    def test_zip_namespace(self):
        d = doc(
            "F2",
            ("member=1", "a.xlsx"),
            ('member=1 sheet="A" row 1', "A1=Product yield"),
            ('member=1 sheet="A" row 2', "A2=8"),
            ("member=2", "b.xlsx"),
            ('member=2 sheet="A" row 1', "A1=Addresses"),
        )
        self.assertEqual(
            chosen(d)["F2"], ["member=1", 'member=1 sheet="A" row 1', 'member=1 sheet="A" row 2']
        )

    def test_sheet_foot_and_negative(self):
        k = 'sheet="Results"'
        d = doc(
            "F3",
            (k, "merged=A1:F1"),
            (k + " row 1", "A1=Sample F1=Conversion (%)"),
            (k + " row 2", "A2=first F2=0"),
            (k + " row 3", "A3=second F3=n.d."),
            (k + " row 5", "Note: n.d. = not detected"),
            ('sheet="Contacts" row 1', "A1=email"),
        )
        self.assertEqual(len(chosen(d)["F3"]), 5)

    def test_target_overrides_keyword_rank(self):
        d = doc(
            "F3",
            ("p2 b3", "Product yield 13%"),
            ("p8 b2", "Other title"),
            ("p8 b3", "Result B"),
            targets=["p8"],
        )
        self.assertEqual(chosen(d, cap=49)["F3"], ["p8 b2", "p8 b3"])

    def test_context_not_orphaned(self):
        d = doc(
            "F3",
            ("table=9 header", "Product yield " + ("x" * 70)),
            ("table=9 row 1", "A"),
            ("table=9 row 2", "8"),
            ("table=9 foot", "ND"),
        )
        self.assertEqual(chosen(d, cap=42)["F3"], [])

    def test_isolated_supplement(self):
        d = doc("F3", ("para 1", "Acknowledgements"), ("para 2", "References"), ("para 3", "Other"))
        self.assertEqual(chosen(d)["F3"], [])
        self.assertEqual(chosen(d, cap=0)["F3"], [])

    def test_repeated_figure_numbers(self):
        a = doc("F2", ("p1 b2", "Figure S1. Overview"))
        b = doc("F3", ("p1 b2", "Figure S11. Overview"))
        self.assertEqual(chosen(a, b, body="See Fig. S1."), {"F2": ["p1 b2"], "F3": []})

    def test_distribute_across_files(self):
        d = doc("F2", ("p1 b2", "Product yield 8%"), ("p2 b2", "Product yield 9%"))
        e = doc("F3", ("p1 b2", "Substrate conversion"))
        self.assertEqual(chosen(d, e, cap=61), {"F2": ["p1 b2"], "F3": ["p1 b2"]})

    def test_quantitative_or_control_chinese(self):
        d = doc("F2", ("p1 b2", "转化率和产物分布"), ("p1 b3", "对照组 未检出"))
        self.assertEqual(len(chosen(d)["F2"]), 2)

    def test_dont_confuse_plain_label(self):
        d = doc("F2", ("p1 b2", "Table 1. Overview"))
        self.assertEqual(chosen(d, body="Table 1 in main text.")["F2"], [])

    def test_long_result_is_bounded(self):
        head = [("table=3 header", "Product yield (%)"), ("table=3 row 1", "A=Name B=%")]
        d = doc(
            "F2",
            *head,
            *[(f"table=3 row {i}", f"A=item B={i}") for i in range(2, 202)],
            ("table=3 foot", "Note: untested cells are blank."),
        )
        a = chosen(d, cap=300)["F2"]
        self.assertTrue({"table=3 header", "table=3 row 1", "table=3 foot"} <= set(a))
        self.assertTrue(3 < len(a) < 203)

    def test_explicit_sheet_selection(self):
        k = 'sheet="Notes"'
        d = doc(
            "F2",
            (k, "state=visible"),
            (k + " row 1", "A1=Name"),
            *[(k + " row " + str(i), "A" + str(i) + "=x") for i in range(2, 82)],
            targets=['sheet="Notes" rows=70-71'],
        )
        a = chosen(d, cap=360)["F2"]
        self.assertIn(k + " row 70", a)
        self.assertIn(k + " row 71", a)
        self.assertIn(k + " row 1", a)
