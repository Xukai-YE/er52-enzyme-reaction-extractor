"""Problem-family fixtures use abstract labels only."""

import copy
import unittest

from policy import finalize, focus_plan, refine_first, route


def packet(lines=(), pics=(), role="MAIN_PDF", file_id="F1", seen=True):
    text = "".join(f"[{file_id} {a}] {b}\n" for a, b in lines)
    header = "Inventory\n" + "".join(
        f"Image {i} = {file_id} {loc}\n" for i, loc in enumerate(pics, 1)
    )
    header += f"{file_id} {role} input | supplied view\n"
    doc = {
        "id": file_id,
        "sha256": "1" * 64,
        "role": role,
        "sections": [a for a, _ in lines],
        "text_chars": len(text),
        "provided": seen,
        "issues": [],
        "image_locations": list(pics),
        "unsent_images": [],
        "unsent_text_units": [],
        "truncated": False,
    }
    cov = {
        "files": [doc],
        "images": [
            {"source": file_id, "location": a, "sha256": str(i) * 64} for i, a in enumerate(pics)
        ],
    }
    return {"text": header + text, "images": [a + ".png" for a in pics], "coverage": cov}


def row(
    note="-",
    status="P",
    product="Beta",
    ev="F1 p1 b1",
    key="T1",
    variant="V1",
    substrate="Alpha",
    qty="-",
):
    return f"{key}|{status}|E|{variant}|{substrate}|{product}|reported|{qty}|-|-|{ev}|{note}"


def part(*rr, view=None, gaps=()):
    return {
        "packet": view or packet([("p1 b1", "caption")]),
        "answer": {"scope_only": False, "rows": list(rr), "coverage": [], "gaps": list(gaps)},
    }


class Ledger(unittest.TestCase):
    def test_note_conflict_preserved_but_not_named(self):
        for s in ("P", "S"):
            for t in (
                "Not detected; not a measured zero",
                "not observed.",
                "未检出，不能写成零",
                "Beta was not detected",
                "No product was observed",
                "below the limit of detection",
            ):
                a = part(row(t, s))
                before = copy.deepcopy(a)
                z = finalize("D", [a])
                o = z["active"][0]
                self.assertEqual(o["status"], "U", t)
                self.assertEqual(o["original_status"], s)
                self.assertFalse(o["named"])
                self.assertEqual(z["relations"][0]["named"], [])
                self.assertEqual(z["counts"]["statuses"], {"U": 1})
                self.assertEqual(a, before)

    def test_other_outcome_is_not_a_veto(self):
        for t in (
            "Measured on Beta; R not detected",
            "Gamma not detected",
            "not detected in controls",
            "not detected initially but later confirmed",
            "Beta not detected in the blank",
            "Blank: not detected",
            "not below the detection limit",
            "ND defined in note",
            "elsewhere",
        ):
            self.assertEqual(finalize("D", [part(row(t))])["active"][0]["status"], "P", t)

    def test_control_cannot_promote_a_baseline_hold(self):
        o = finalize("D", [part(row("对照未检出"))])["active"][0]
        self.assertEqual(o["status"], "A")
        self.assertTrue(o["named"])

    def test_conflicting_negative_remains_unresolved(self):
        z = finalize("D", [part(row("Not detected"), row("-", "N"))])
        self.assertEqual([o["status"] for o in z["active"]], ["U", "U"])
        self.assertTrue(z["conflicts"])

    def test_second_observation_id_and_original_labels(self):
        a = part(row(), gaps=["F1 p2|more evidence"])
        b = part(
            row("Beta could not even be detected", "S", key="T2"), view=packet([("p2 b1", "print")])
        )
        o = finalize("D", [a, b])["active"][-1]
        self.assertEqual((o["id"], o["status"], o["original_status"]), ("R000003", "U", "S"))

    def test_only_same_row_conflicts(self):
        d = finalize(
            "D",
            [
                part(
                    row("Not detected"),
                    row("Gamma not detected", key="T2"),
                    row("not detected", "N", key="T3"),
                )
            ],
        )
        self.assertEqual([t["status"] for t in d["active"]], ["U", "P", "N"])
        self.assertFalse(any(o["strict_release"] for o in d["active"]))

    def test_replacement_cannot_erase_evidence(self):
        a = part(row(), gaps=["F1 p2|new evidence"])
        b = part(
            row("REPLACES R000001 Not detected", ev="F1 p2 b1"), view=packet([("p2 b1", "printed")])
        )
        b["packet"]["coverage"]["requested"] = ["F1 p2"]
        d = finalize("D", [a, b])
        self.assertFalse(d["replaced"])
        self.assertEqual([x["status"] for x in d["active"]], ["P", "U"])

    def test_linked_stages_hold_direct_claim_only(self):
        a = part(
            row("observed in a two-step sequence"),
            row("isolated assay", key="T2"),
            row("isolated assay", "S", key="T3"),
        )
        d = finalize("D", [a])
        self.assertEqual([t["status"] for t in d["active"]], ["A", "P", "S"])
        self.assertEqual(d["relations"][0]["pending"], ["R000001"])
        self.assertEqual(d["relations"][0]["direct"], ["R000002"])

    def test_same_sample_and_panel(self):
        p = part(
            row(status="S", product="Alpha", substrate="Start", ev="F1 Fig. 2A"),
            row(ev="F1 Fig. 2A"),
            row(ev="F1 Fig. 2B"),
            row(ev="F1 Fig. 2A", variant="V2"),
            row(ev="F1 Fig. 2A", key="T2"),
        )
        self.assertEqual(
            [t["status"] for t in finalize("D", [p])["active"]], ["S", "A", "P", "P", "P"]
        )

    def test_scope_and_unknowns(self):
        x = part(row())
        x["answer"]["scope_only"] = True
        self.assertEqual(finalize("D", [x])["active"], [])
        self.assertEqual(
            finalize("D", [part(row("Not detected", "U"))])["active"][0]["status"], "U"
        )
        self.assertEqual(finalize("D", [part(row(product="-"))])["active"][0]["status"], "U")


class Views(unittest.TestCase):
    def go(self, first, second, loc, reason):
        return route(
            first, second, {"locators": [loc], "reasons": [loc + "|" + reason], "previous": []}
        )

    def test_unrelated_delta_cannot_trigger(self):
        first = packet([("p1 b2", "old")])
        other = packet([("p3 b1", "irrelevant")])
        _, audit = self.go(first, other, "F1 p1", "identity uncertain")
        self.assertFalse(audit["send"])
        self.assertEqual(audit["deferred"], ["F1 p1"])

    def test_repeat_and_targeted_figure(self):
        p = packet(pics=["p3"])
        self.assertFalse(self.go(p, p, "F1 p3", "figure not readable")[1]["send"])
        _, audit = self.go(p, packet(pics=["p4"]), "F1 p4", "unknown figure label")
        self.assertTrue(audit["send"])

    def test_missing_figure_with_label_only(self):
        p = packet(role="INLINE_FIGURE", seen=False)
        q = packet(pics=["image"], role="INLINE_FIGURE")
        self.assertTrue(self.go(p, q, "F1 figure=4", "new label")[1]["send"])

    def test_first_visible_scan_is_not_a_repeat(self):
        self.assertTrue(
            self.go(packet(seen=False), packet(pics=["p1"]), "F1 p1", "Sections disagree")[1][
                "send"
            ]
        )

    def test_changed_source_not_allowed(self):
        p = packet()
        s = packet(pics=["p1"])
        s["coverage"]["files"][0]["sha256"] = "0" * 64
        with self.assertRaises(ValueError):
            self.go(p, s, "F1 p1", "missing")

    def test_no_loss_of_ambiguous_content(self):
        first = packet([("para 1", "old")], role="MAIN_XML")
        other = packet([("para 2", "new")], role="MAIN_XML")
        other["coverage"]["files"][0]["text_chars"] += 1
        q, d = self.go(first, other, "F1 ambiguous pointer", "unknown")
        self.assertEqual(q, other)
        self.assertTrue(d["send"])

    def test_only_prose_conflict_with_repeat_text(self):
        p = packet([("p1 b1", "earlier result")])
        s = packet([("p1 b1", "earlier result")], ["p1"])
        self.assertFalse(self.go(p, s, "F1 p1", "Sections report different values")[1]["send"])
        self.assertTrue(self.go(p, s, "F1 p1", "Panel labels disagree with Table 2")[1]["send"])

    def test_table_not_a_prefix(self):
        p = packet([("para 1", "intro")], role="MAIN_XML")
        s = packet([("table=10 row 1", "other")], role="MAIN_XML")
        self.assertFalse(self.go(p, s, "F1 table=1", "different value")[1]["send"])

    def test_xml_neighborhood(self):
        p = packet([(f"para {i}", str(i)) for i in range(1, 12) if i != 6], role="MAIN_XML")
        s = packet([(f"para {i}", str(i)) for i in range(1, 12)], role="MAIN_XML")
        q, a = self.go(p, s, "F1 para 6", "missing link")
        self.assertTrue(a["send"])
        self.assertIn("para 5]", q["text"])
        self.assertNotIn("para 1]", q["text"])
        self.assertIn("para 7]", q["text"])
        self.assertEqual(q["coverage"]["files"][0]["sections"], ["para 5", "para 6", "para 7"])

    def test_keep_table_whole_and_addressable(self):
        items = [
            ("para 1", "Decoy"),
            ("table=2 header", "key"),
            ("table=2 row 1", "data"),
            ("table=2 row 1 +1", "tail"),
            ("table=2 foot", "notes"),
        ]
        p = packet(items[:1], role="MAIN_XML")
        s = packet(items, role="MAIN_XML")
        q, a = self.go(p, s, "F1 table=2", "missing table")
        self.assertTrue(a["send"])
        self.assertEqual(q["coverage"]["files"][0]["sections"], [t[0] for t in items[1:]])

    def test_named_member(self):
        p = packet(role="SUPPORTING", seen=False)
        s = packet([("member=1 p2 b1", "A"), ("member=2 p2 b1", "B")], role="SUPPORTING")
        q, a = self.go(p, s, "F1 member=2 p2", "missing result")
        self.assertTrue(a["send"])
        self.assertNotIn("] A", q["text"])

    def test_earlier_citations_not_truncated_to_first_fifty(self):
        items = [
            ("para 1", "Cited before"),
            ("para 2", "noise"),
            ("para 3", "context"),
            ("para 4", "changed"),
        ]
        p = packet(items[:3], role="MAIN_XML")
        s = packet(items, role="MAIN_XML")
        plan = {"locators": ["F1 para 4"], "reasons": [], "previous": []}
        q, a = route(p, s, plan, [{"evidence": "F2 para 4; F1 para 1"}])
        self.assertTrue(a["send"])
        self.assertIn("para 1]", q["text"])
        self.assertNotIn("para 2]", q["text"])

    def test_citation_lists_ranges_and_file_boundaries(self):
        lines = [(f"para {i}", f"paragraph {i}") for i in range(1, 13)]
        first = packet(lines[:-1], role="MAIN_XML")
        next_view = packet(lines, role="MAIN_XML")
        plan = {"locators": ["F1 para 12"], "reasons": [], "previous": []}
        for ev in (
            "F1 paras 1,4,6–8 and 9; F2 para 2",
            "F2 para 2; F1 paragraphs 1, 4, 6 to 8 & 9",
            "F1 paras. 1,4,6-8,9; F2 para 2",
        ):
            q, _ = route(first, next_view, plan, [{"evidence": ev}])
            self.assertEqual(
                q["coverage"]["files"][0]["sections"],
                [f"para {i}" for i in (1, 4, 6, 7, 8, 9, 11, 12)],
                ev,
            )

    def test_unbounded_citation_does_not_allocate_or_truncate(self):
        lines = [(f"para {i}", f"paragraph {i}") for i in range(1, 13)]
        first = packet(lines[:-1], role="MAIN_XML")
        next_view = packet(lines, role="MAIN_XML")
        plan = {"locators": ["F1 para 12"], "reasons": [], "previous": []}
        q, _ = route(first, next_view, plan, [{"evidence": "F1 paras 1–9999999999"}])
        self.assertEqual(q, next_view)

    def test_only_prior_records_at_target(self):
        plan = {
            "locators": ["F1 p8"],
            "reasons": ["F1 p8|caption"],
            "previous": [
                {"id": "R1", "evidence": "F1 p80 b7"},
                {"id": "R2", "evidence": "F2 p8 b1; F1 p2"},
                {"id": "R3", "evidence": "F1 p8 b4"},
            ],
        }
        x = focus_plan(plan, ["F1 p8"])
        self.assertEqual([a["id"] for a in x["previous"]], ["R3"])

    def test_si_keep_signals_and_images(self):
        p = packet(
            [
                ("p1 b1", "Contents"),
                ("p2 b1", "Blank administrative material"),
                ("p3 b1", "Table S3 yields"),
                ("p3 b2", "note"),
            ],
            ["p2"],
            "SI_PDF",
        )
        info = {
            "protected": ["F1"],
            "groups": [
                {"file": "F1", "location": "p3", "signals": ["main_reference"], "state": "complete"}
            ],
        }
        x, _a = refine_first(p, info)
        self.assertIn("p3 b2]", x["text"])
        self.assertEqual(x["images"], p["images"])
        self.assertIn("p2 b1", x["coverage"]["files"][0]["unsent_text_units"])
        self.assertNotIn("p2 b1]", x["text"])

    def test_keep_tables_and_unprotected_si(self):
        p = packet([("p1 b1", "label"), ("p2 b1", "other")], role="SI_PDF")
        self.assertEqual(refine_first(p, {"groups": [], "protected": []})[0], p)
        t = packet([("table=1 row 1", "unused"), ("table=1 foot", "foot")], role="SI_DOCX")
        self.assertEqual(refine_first(t, {"groups": [], "protected": ["F1"]})[0], t)
