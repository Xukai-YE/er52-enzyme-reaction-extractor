"""Synthetic bibliographic fixtures. No article IDs, credentials or judge labels."""

import copy
import unittest

import reader as core


def row(
    status="P",
    assay="A",
    metric="result",
    amount="3",
    unit="u",
    base="total",
    evidence="F1 p2 b4",
    note="-",
    variant="v",
    product="Q",
):
    return "|".join(
        [assay, status, "E", variant, "X", product, metric, amount, unit, base, evidence, note]
    )


def supplied(*lines, text="", gaps=None, block=False, fs=("F1",)):
    return dict(
        answer=dict(scope_only=block, rows=list(lines), coverage=[], gaps=gaps or []),
        packet=dict(
            text=text,
            coverage={
                "files": [
                    dict(
                        id=f,
                        provided=True,
                        sha256=f[-1] * 64,
                        role="MAIN",
                        issues=[],
                        sections=[text],
                        image_locations=[],
                    )
                    for f in fs
                ]
            },
        ),
    )


def read(*xs, **kw):
    return core.build("t", [supplied(*xs, **kw)])


class Reader(unittest.TestCase):
    def test_prior_fields(self):
        a = read(row())["active"][0]
        self.assertTrue(a["named"] and a["direct_candidate"])
        self.assertEqual(a["reader_status"], "P")
        self.assertEqual(a["status"], "P")
        self.assertFalse(a["strict_release"])

    def test_direct_vs_named(self):
        book = read(row(note="whole-cell endpoint"))
        a = book["active"][0]
        self.assertEqual(
            (a["reader_status"], a["status"], a["named"], a["direct_candidate"]),
            ("P", "A", True, False),
        )
        self.assertEqual((a["quantity"], a["unit"], a["denominator"]), ("3", "u", "total"))
        self.assertEqual(book["relations"][0]["pending"], [a["id"]])
        self.assertEqual(book["relations"][0]["direct"], [])
        self.assertEqual(book["relations"][0]["named"], [a["id"]])
        self.assertIn("system", a["review"])
        self.assertEqual(set(book["trace"]), {"t/R000001"})

    def test_not_a_system(self):
        for note in (
            "not a whole-cell experiment",
            "no lysate",
            "unlike whole cells, purified enzyme",
            "isolated yield",
            "coupling efficiency",
            "product mixture",
            "control active",
            "not from a cascade",
            "without a crude extract",
            "cell-free purified enzyme",
        ):
            with self.subTest(note=note):
                self.assertTrue(read(row(note=note))["active"][0]["direct_candidate"])

    def test_explicit_signal_variants(self):
        for note in (
            "whole\u2011cell",
            "net endpoint",
            "co-expression",
            "lysate",
            "multi enzyme cascade",
            "in vivo",
            "coupled assay",
            "\u5168\u7ec6\u80de",
        ):
            with self.subTest(note=note):
                self.assertEqual(read(row(note=note))["active"][0]["status"], "A")

    def test_indirect(self):
        for metric in (
            "substrate remaining",
            "residual substrate",
            "unreacted material",
            "activity proxy",
        ):
            self.assertIn("proxy", read(row(metric=metric))["active"][0]["review"])

    def test_keeps_distinct_roles_and_negatives(self):
        for status in "SUN":
            a = read(row(status, note="whole-cell result"))["active"][0]
            self.assertEqual(
                (a["status"], a["named"], a["direct_candidate"]), (status, status == "S", False)
            )

    def test_mixed_same_name(self):
        book = read(row(note="cell lysate"), row(assay="B", note="purified enzyme"))
        self.assertEqual(len(book["relations"]), 1)
        self.assertEqual(book["relations"][0]["direct"], ["R000002"])
        self.assertEqual(len(book["experiments"]), 2)
        self.assertEqual(len(book["targets"]), 2)

    def test_unique_address(self):
        a = read(row(), text="[F1 p2 b4] Whole-cell endpoint.")["active"][0]
        self.assertIn("system", a["review"])
        self.assertEqual(a["anchors"], ["F1 p2 b4"])
        self.assertEqual(
            read(row(evidence="F1 para 8"), text="[F1 para 8] Crude extract.")["active"][0][
                "status"
            ],
            "A",
        )

    def test_no_borrowed_paragraph(self):
        for text in (
            "[F2 p2 b4] Whole cell",
            "[F1 p2 b5] Whole cells",
            "[F1 p2 b4] Whole cells\n[F1 p2 b4] Purified enzyme",
            "[F1 p2 b4] Purified enzyme vs whole cells.",
            "[F1 p2 b4] Earlier work reported whole cells.",
        ):
            with self.subTest(text=text):
                self.assertEqual(
                    read(row(), text=text, fs=("F1", "F2"))["active"][0]["status"], "P"
                )

    def test_caption_is_local(self):
        text = "[F1 p1 b2] Table S2. Whole-cell endpoint.\n[F1 p2 b1] Table 2. Other result."
        for addr, expected in [
            ("F1 Table S2 row 4", "A"),
            ("F1 Table 2", "P"),
            ("F2 Table S2", "P"),
            ("F1 Table S20", "P"),
            ("F1 p1", "P"),
        ]:
            self.assertEqual(
                read(row(evidence=addr), text=text, fs=("F1", "F2"))["active"][0]["status"],
                expected,
            )

    def test_paper_level_context_is_insufficient(self):
        a = read(row(evidence="F1 p2"), text="[F1 p2 b4] Whole cells.")["active"][0]
        self.assertFalse(a["review"])

    def test_table_heading_is_a_distinct_source_unit(self):
        for caption in (
            "Table S7 Overview. In vivo conversion of the listed items. ",
            "TABLE S7: Grouped system endpoints. Whole-cell conversion of all entries. ",
            "Table S7. Summary. Measurements in whole cells for these entries. ",
        ):
            text = "[F2 p6 b4] " + caption + ("Row labels. " * 50)
            with self.subTest(caption=caption):
                a = read(row(evidence="F2 p6 Table S7 column C"), text=text, fs=("F1", "F2"))[
                    "active"
                ][0]
                self.assertEqual((a["status"], a["anchors"]), ("A", ["F2 p6 b4"]))
                self.assertIn("caption", a["review"])

    def test_title_guard(self):
        for lead in (
            "Table S7 shows an in vivo conversion.",
            "Table S7 Summary. In vitro and in vivo conversion.",
            "Table S7 Summary. No in vivo conversion.",
            "Table S7 Summary. Earlier in vivo conversion.",
            "Table S7 Summary. In vivo conversion was not measured.",
            "Table S7 Summary. In vivo conversion of the control only.",
            "Table S7 Results. Product levels. Later text mentions in vivo conversion.",
        ):
            with self.subTest(lead=lead):
                text = "[F2 p6 b4] " + lead + (" Other entries." * 40)
                a = read(row(evidence="F2 p6 Table S7 column C"), text=text, fs=("F1", "F2"))[
                    "active"
                ][0]
                self.assertEqual(a["status"], "P")

    def test_scoped_table_reference(self):
        text = "[F1 p6 b2] Table 9 Material. In vivo conversion. " + ("Other entries. " * 40)
        for ev in (
            "F2 p6 Table 9",
            "F1 p5 Table 9",
            "F1 p6 Table 9-11",
            "F1 p6 Table S9",
            "F1 p6 b2",
            "F1 Table 9 and 10",
            "F1 Table 9 / 12",
        ):
            with self.subTest(evidence=ev):
                self.assertEqual(
                    read(row(evidence=ev), text=text, fs=("F1", "F2"))["active"][0]["status"], "P"
                )

    def test_short_prose_mentions_are_not_titles(self):
        for line in (
            "Table 8 shows whole-cell endpoint.",
            "Table 8 compares whole-cell endpoints.",
            "Table 8. In vitro and in vivo conversion.",
        ):
            a = read(row(evidence="F1 Table 8"), text="[F1 p1 b2] " + line)["active"][0]
            self.assertEqual(a["status"], "P")

    def test_header_needs_explicit_measurement_scope(self):
        for text in (
            "Table 2. Cell lysate. Other measurements.",
            "Table 2 Results. Authors. In vivo conversion in a later sentence.",
            "Table 2 Summary. Whole-cell data from previous work.",
            "Table 2. In vivo conversion of control samples.",
            "Table 2 Material. Whole-cell conversion. In vitro results are also included.",
        ):
            with self.subTest(text=text):
                a = read(row(evidence="F1 Table 2"), text="[F1 p2 b4] " + text)["active"][0]
                self.assertEqual(a["status"], "P")

    def test_caption_changes_attribution_only(self):
        for scope in (
            "Cell-based assays",
            "Measurements in cell extracts",
            "Cascade yields",
            "Production by whole cells",
            "In planta activity",
        ):
            text = "[F1 p3 b4] Table 2. " + scope + "."
            a = read(row(evidence="F1 Table 2"), text=text)["active"][0]
            self.assertEqual((a["status"], a["quantity"], a["named"]), ("A", "3", True))
            for status in "SUN":
                b = read(row(status, evidence="F1 Table 2"), text=text)["active"][0]
                self.assertEqual(b["status"], status)

    def test_long_block_needs_bound_sentence(self):
        prefix = "[F1 p2 b4] " + ("Unrelated background. " * 19)
        for clause, expected in [
            ("Whole cells yielded sample Quartz at 27%.", "A"),
            ("Whole cells yielded sample Quartz at 127%.", "P"),
            ("Whole cells yielded sample Quartz at 27.5%.", "P"),
            ("Whole cells yielded sample Quartz at 27 hours.", "P"),
            ("Whole cells yielded a different sample at 27%.", "P"),
            ("Whole cells were discussed. Sample Quartz at 27%.", "P"),
            ("In previous work whole cells yielded sample Quartz at 27%.", "P"),
            ("No whole cells yielded sample Quartz at 27%.", "P"),
        ]:
            with self.subTest(clause=clause):
                a = read(row(product="Quartz", amount="27", unit="%"), text=prefix + clause)[
                    "active"
                ][0]
                self.assertEqual(a["status"], expected)

    def test_page_qualified_caption(self):
        text = "[F1 p6 b2] Table 5. Whole-cell endpoints."
        for addr, expected in [
            ("F1 p6 Table 5 row 8", "A"),
            ("F1 p8 Table 5 row 8", "P"),
            ("F1 Table 5-7", "P"),
            ("F1 Tables 5 and 6", "P"),
        ]:
            self.assertEqual(read(row(evidence=addr), text=text)["active"][0]["status"], expected)

    def test_no_pending_for_comparison_or_ambiguous_figure(self):
        text = "[F1 p6 b2] Figure 1. Whole-cell endpoint.\n[F1 p9 b1] Fig. 1. Different result."
        a = read(row(evidence="F1 Figure 1"), text=text)["active"][0]
        self.assertEqual(a["status"], "P")

    def test_no_revisit_answer_if_view_unchanged(self):
        first = supplied(row(), gaps=["F1 p2|missing label"])
        second = supplied()
        second.pop("answer")
        a = core.build("t", [first, second])
        self.assertEqual(a["issues"], [dict(issue="no_new_view")])
        self.assertEqual(len(a["active"]), 1)

    def test_no_promotion_after_reader_validation(self):
        a = read(row(amount="not tested", note="whole cells"))["active"][0]
        self.assertEqual((a["original_status"], a["reader_status"], a["status"]), ("P", "U", "U"))

    def test_file_inventory(self):
        with self.assertRaises(ValueError):
            read(row(), fs=("F1", "F1"))
        with self.assertRaises(ValueError):
            read(row(), fs=("F0",))

    def test_scope(self):
        for passes in (
            [supplied(row(), block=True)],
            [
                supplied(row(), gaps=["F1 p2|missing label"]),
                supplied(row(), block=True, text="more"),
            ],
        ):
            book = core.build("t", passes)
            self.assertTrue(book["scope_only"])
            for k in ("active", "observations", "relations", "targets"):
                self.assertFalse(book[k])

    def test_unavailable_or_incomplete(self):
        for s in (row(evidence="F8 p3"), row(product="-"), row(amount="0"), row(evidence="-")):
            a = read(s)["active"][0]
            self.assertEqual(a["status"], "U")
            self.assertFalse(a["named"])

    def test_legacy_file_boundary(self):
        self.assertEqual(read(row(evidence="F1 panel F11a"))["active"][0]["status"], "P")
        self.assertEqual(read(row(evidence="F1 panel F11"))["active"][0]["status"], "U")

    def test_positive_negative_conflict(self):
        a = read(row(note="cascade"), row("N"))
        self.assertEqual([r["status"] for r in a["active"]], ["U", "U"])
        self.assertEqual(a["relations"][0]["named"], [])

    def test_replace_and_no_source_leak(self):
        first = supplied(row(), text="[F1 p2 b4] Whole cells.", gaps=["F1 p2|missing label"])
        second = supplied(
            row(note="REPLACES R000001", amount="5"), text="[F1 p2 b4] Corrected value."
        )
        book = core.build("t", [first, second])
        self.assertEqual(book["replaced"], {"R000001": "R000003"})
        self.assertEqual([r["status"] for r in book["active"]], ["P"])
        self.assertEqual(book["active"][0]["quantity"], "5")
        self.assertFalse(book["observations"][0]["direct_candidate"])

    def test_reject_unsolicited_second_pass(self):
        with self.assertRaises(ValueError):
            core.build("t", [supplied(row()), supplied(row(), text="new")])

    def test_reject_mismatched_document(self):
        first = supplied(row(), gaps=["F1 p2|missing label"])
        second = supplied(row(), text="new")
        second["packet"]["coverage"]["files"][0]["sha256"] = "d" * 64
        with self.assertRaises(ValueError):
            core.build("t", [first, second])

    def test_separate_measurements(self):
        book = read(
            row(),
            row(amount="4"),
            row(base="other"),
            row(metric="class"),
            row(unit="v"),
            row(variant="other"),
        )
        self.assertEqual(len(book["targets"]), 5)
        self.assertEqual(len(book["active"]), 6)
        self.assertEqual(
            [t["witnesses"] for t in book["targets"] if t["disagreement"]], [["R000001", "R000002"]]
        )

    def test_malformed_inputs(self):
        a = read("malformed", row())
        self.assertEqual(a["issues"][0]["issue"], "unparsed")
        self.assertEqual(a["active"][0]["id"], "R000002")
        for batches in ([], [supplied()] * 3):
            with self.assertRaises(ValueError):
                core.build("t", batches)

    def test_deterministic_and_no_mutation(self):
        batch = supplied(
            row(), row("N"), row("P", assay="B", note="whole cells"), row("N", assay="B")
        )
        raw = copy.deepcopy(batch)
        a = core.build("t", [batch])
        self.assertEqual(a, core.build("t", [batch]))
        self.assertEqual(raw, batch)


if __name__ == "__main__":
    unittest.main()
