import copy
import unittest
from types import SimpleNamespace

import reader

import prepare_si as prep


def source(i, role, items, **extras):
    fid = f"F{i}"
    units = [(loc, f"[{fid} {loc}] {value}\n", 100) for loc, value in items]
    data = dict(
        role=role,
        id=fid,
        sha256=str(i) * 64,
        provided=bool(units),
        image_locations=[],
        sections=[a[0] for a in units],
        text_chars=sum(len(a[1]) for a in units),
        issues=[],
        truncated=False,
    )
    data.update(extras)
    return SimpleNamespace(id=fid, r=role, units=units, q=[], meta=data)


def manuscript(*docs):
    text = "Original file numbers F#\n" + "".join(
        unit[1] for d in docs for unit in d.units if unit[0] in d.meta["sections"]
    )
    return dict(
        text=text,
        images=[],
        coverage=dict(
            files=[copy.deepcopy(d.meta) for d in docs],
            images=[],
            requested=None,
            complete=False,
            reviewed=False,
            chars=len(text),
            text_sha256=reader.ds(text),
        ),
    )


class Preparation(unittest.TestCase):
    def test_auto_reserves_visible_linked_sheet_and_drops_unrelated_document(self):
        main = source(1, "MAIN_XML", [("para 1", "See Table S4.")])
        data = source(
            2,
            "SI_XLSX",
            [('sheet="S" row 1', "Table S4. Product yield")]
            + [(f'sheet="S" row {i}', f"A{i}=sample | B{i}=18") for i in range(2, 705)],
        )
        other = source(3, "SI_DOCX", [("para 1", "Other text " * 800)])
        pack = manuscript(main, data, other)
        x, a = prep.compact(pack, [main, data, other], None)
        self.assertEqual(x["coverage"]["files"][1]["sections"], data.meta["sections"])
        self.assertFalse(x["coverage"]["files"][2]["provided"])
        self.assertIn("F2", a["protected"])
        self.assertLess(a["sent"], a["original_si"])
        y, h = prep.compact(pack, [main, data, other], 800)
        self.assertLessEqual(h["sent"], 800)
        self.assertLess(len(y["coverage"]["files"][1]["sections"]), 700)

    def test_avoid_swapping_out_visible_pages_for_another_item(self):
        m = source(1, "MAIN_XML", [("para 1", "See Figure S1.")])
        s = source(
            2,
            "SI_PDF",
            [("p1 b1", "Figure S1. Activity"), ("p2 b2", "B 23."), ("p3 b3", "Conversion 15%.")],
        )
        s.meta.update(sections=["p1 b1", "p2 b2"], text_chars=sum(len(x[1]) for x in s.units[:2]))
        x, _ = prep.compact(manuscript(m, s), [m, s], None)
        self.assertIn("p2 b2", x["coverage"]["files"][1]["sections"])

    def test_only_hashed_originals_in_output_tree(self):
        for path, ok in [
            ("m57/acq/originals/p/p.pdf", True),
            ("m43_4/originals/foo/a.xlsx", True),
            ("m57/metrics/p.pdf", False),
            ("m57/processed/a.pdf", False),
            ("m57/acq/originals/p/answer.json", False),
        ]:
            self.assertEqual(
                prep.archived_source(
                    (prep.RUNS / "archives/outputs").as_posix().casefold() + "/" + path, "1" * 64
                ),
                ok,
            )
        self.assertFalse(
            prep.archived_source(
                (prep.RUNS / "archives/outputs/m57/acq/originals/p/p.pdf").as_posix().casefold(),
                None,
            )
        )

    def test_body_stays_and_omissions_are_addressable(self):
        a = source(1, "MAIN_XML", [("para 1", "See Table S2."), ("para 2", "No keyword here.")])
        b = source(
            2,
            "SI_PDF",
            [
                ("p7 b1", "Table S2. Summary."),
                ("p7 b2", "X = 17"),
                ("p9 b3", "Unrelated words. " * 100),
            ],
        )
        packet = manuscript(a, b)
        x, info = prep.compact(packet, [a, b], 500)
        self.assertIn(a.units[1][1], x["text"])
        self.assertIn(b.units[1][1], x["text"])
        self.assertNotIn(b.units[2][1], x["text"])
        self.assertIn("p9 b3", x["coverage"]["files"][1]["unsent_text_units"])
        self.assertEqual(info["original_si"], b.meta["text_chars"])
        self.assertEqual(x["coverage"]["text_sha256"], reader.ds(x["text"]))
        self.assertEqual(x["coverage"]["chars"], len(x["text"]))
        self.assertEqual(packet, manuscript(a, b))

    def test_earlier_truncation_can_be_retrieved(self):
        a = source(1, "MAIN_XML", [("para 1", "See Table S8.")])
        b = source(2, "SUPPORTING", [("p1 b1", "Other " * 100), ("p2 b1", "Table S8. Source.")])
        b.meta.update(sections=["p1 b1"], text_chars=len(b.units[0][1]))
        x, info = prep.compact(manuscript(a, b), [a, b], 90)
        self.assertIn("Table S8. Source.", x["text"])
        self.assertEqual(info["added_units"], 1)

    def test_image_only_file_stays_visible(self):
        a = source(1, "MAIN_PDF", [("p1 b1", "Body.")])
        b = source(2, "SI_PDF", [], provided=True, image_locations=["p5"])
        packet = manuscript(a, b)
        packet["images"] = ["example.png"]
        packet["coverage"]["images"] = [dict(source="F2", location="p5")]
        x, info = prep.compact(packet, [a, b], 50)
        self.assertTrue(x["coverage"]["files"][1]["provided"])
        self.assertEqual(x["images"], packet["images"])
        self.assertEqual(info["image_count"], 1)

    def test_files_do_not_get_renumbered(self):
        a = source(1, "MAIN_XML", [("para 1", "Body.")])
        b = source(2, "SI_DOCX", [("para 3", "Other text.")])
        c = source(3, "SUPPLEMENT", [("para 2", "Product yield 40%")])
        x, _ = prep.compact(manuscript(a, b, c), [a, b, c], 100)
        self.assertFalse(x["coverage"]["files"][1]["provided"])
        self.assertIn("[F3 para 2]", x["text"])
        ans = dict(rows=["A|P|E|v|X|Q|m|2|u|-|F2 para 3|-"], scope_only=False, gaps=[], coverage=[])
        self.assertEqual(
            reader.build("test", [dict(packet=x, answer=ans)])["active"][0]["status"], "U"
        )

    def test_only_original_packet_if_no_si(self):
        a = source(1, "MAIN_XML", [("para 1", "Article body")])
        x, _ = prep.compact(manuscript(a), [a], 50)
        self.assertEqual(x["text"], manuscript(a)["text"])

    def test_high_priority_revisit(self):
        a = source(1, "MAIN_XML", [("para 1", "Article body")])
        b = source(
            2,
            "SUPPLEMENT",
            [("p1 b1", "Other " * 100), ("p4 b2", "Conversion 35%")],
            pdf_block_counts={"p1": 1, "p4": 1},
        )
        x, _ = prep.compact(manuscript(a, b), [a, b], 0)
        self.assertEqual(x["coverage"]["files"][1]["pdf_no_view"][0], "p4")

    def test_scope_precedes_filter(self):
        a = source(1, "MAIN_XML", [("para 1", "Title")])
        b = source(2, "SUPPORTING", [("para 1", "weaponization")])
        with self.assertRaises(prep.ScopeOnly):
            prep.compact(manuscript(a, b), [a, b], 0)
