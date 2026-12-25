"""Generic regressions for visible page titles, source deltas and carry-over."""

import copy
import unittest

import focus as current
from test_refine import packet


def inspect(first, second, *requests, prior=()):
    plan = {
        "locators": list(dict.fromkeys(t.split("|")[0] for t in requests)),
        "reasons": list(requests),
        "previous": list(prior),
    }
    frozen = copy.deepcopy((first, second, plan))
    result = current.route(first, second, plan)
    if frozen != (first, second, plan):
        raise AssertionError("view mutated")
    return result


class Compound(unittest.TestCase):
    def test_visible_label_and_new_picture(self):
        for caption, query in [
            ("Table 2. Values", "table=2"),
            ("Fig. S2. Score", "fig=S2"),
            ("Figure 2: Distribution", "figure=2"),
            ("Table S2. Title", "Table S2"),
        ]:
            with self.subTest(caption=caption):
                lines = [("p4 b1", caption)]
                first, second = packet(lines), packet(lines, ["p4"])
                loc = "F1 p4 " + query
                q, rt = inspect(first, second, loc + "|chart needs checking")
                self.assertTrue(rt["send"])
                self.assertEqual(rt["approved"], [loc])
                self.assertEqual(rt["plan"]["locators"], [loc])
                self.assertEqual(q["images"], second["images"])

    def test_file_member_page_and_caption_must_agree(self):
        for addr, body, img, loc in [
            ("p4", "Table 21. Result", "p4", "p4 table=2"),
            ("p4", "Table S2. Result", "p4", "p4 table=2"),
            ("p4", "Figure 2. Result", "p4", "p4 fig=S2"),
            ("p4", "See Table 2. Result", "p4", "p4 table=2"),
            ("p4", "Figure 2 shows previous work.", "p4", "p4 fig=2"),
            ("p4", "Figure 2. Data", "p40", "p4 fig=2"),
            ("p4", "Figure 2. Data", "p5", "p5 fig=2"),
            ("member=2 p4", "Table 2. Data", "member=1 p4", "member=1 p4 table=2"),
            ("member=2 p4", "Table 2. Data", "member=2 p4", "p4 table=2"),
        ]:
            with self.subTest(address=addr, body=body, loc=loc):
                lines = [(addr + " b1", body)]
                a = packet(lines)
                b = packet(lines, [img])
                self.assertFalse(inspect(a, b, "F1 " + loc + "|visual gap")[1]["send"])

    def test_zip_match(self):
        lines = [("member=2 p4 b1", "Table S2. Data")]
        a, b = packet(lines), packet(lines, ["member=2 p4"])
        self.assertTrue(inspect(a, b, "F1 member=2 p4 table=S2|chart")[1]["send"])

    def test_no_trigger_on_repeat_or_unseen_heading(self):
        lines = [("p5 b2", "Figure 5. Data")]
        seen = packet(lines, ["p5"])
        self.assertFalse(inspect(seen, seen, "F1 p5 fig=5|specify label")[1]["send"])
        self.assertFalse(
            inspect(packet(), packet([], ["p5"]), "F1 p5 fig=5|specify label")[1]["send"]
        )

    def test_scoped_prior_rows(self):
        lines = [("p5 b2", "Figure 5. Data")]
        prior = [
            {"id": "R1", "evidence": "F1 p5 b2"},
            {"id": "R2", "evidence": "F2 p5 Fig. 5"},
            {"id": "R3", "evidence": "F1 p50 Fig. 5"},
            {"id": "R4", "evidence": "F1 p5 Table 4"},
        ]
        _, rt = inspect(packet(lines), packet(lines, ["p5"]), "F1 p5 fig=5|missing", prior=prior)
        self.assertEqual([x["id"] for x in rt["plan"]["previous"]], ["R1"])

    def test_title_hints_are_bounded_and_visible(self):
        lines = [(f"p1 b{i}", f"Figure S{i}. .... {i + 7}") for i in range(1, 20)]
        lines += [
            ("p4 b1", "Scheme 2. Summary"),
            ("p4 b2", "Chart 8: Results"),
            ("p6 b1", "Table 3. Product distribution"),
            ("p8 b1", "Scheme 5 shows earlier work"),
        ]
        z = current.coverage_index(packet(lines))
        rendered = "; ".join(z["shown"])
        self.assertIn("Sch2", rendered)
        self.assertIn("Ch8", rendered)
        self.assertNotIn("Sch5", rendered)
        self.assertIn("T3", rendered)
        self.assertNotIn("F1 p1 ", rendered)
        self.assertLessEqual(len(rendered), 144)
        self.assertEqual(current.coverage_index(packet(lines, seen=False))["shown"], [])


class TextOnly(unittest.TestCase):
    def test_only_an_existing_text_conflict(self):
        items = [("p2 b1", "Abstract value"), ("p3 b3", "Other text")]
        a, b = packet(items), packet(items, ["p2"])
        gap = "F1 p2 b1|Abstract says X whereas F1 p3 b3 says Y"
        self.assertFalse(inspect(a, b, gap)[1]["send"])
        for other in (
            "graph axis unclear",
            "check the scanned table",
            "OCR issue",
            "verify the label",
        ):
            self.assertTrue(inspect(a, b, gap, "F1 p2 b1|" + other)[1]["send"])
        self.assertTrue(inspect(a, b, gap + " in Fig. 3")[1]["send"])
        self.assertTrue(inspect(packet(items[1:]), b, gap)[1]["send"])

    def test_no_suppression_without_an_explicit_conflict(self):
        items = [("p1 b1", "Text")]
        a, b = packet(items), packet(items, ["p1"])
        for reason in [
            "Abstract unclear",
            "Summary label ambiguous",
            "image of a table",
            "OCR mismatch",
        ]:
            self.assertTrue(inspect(a, b, "F1 p1 b1|" + reason)[1]["send"])


class CarryOver(unittest.TestCase):
    def views(self):
        lines = [("p1 b1", "earlier"), ("p2 b1", "requested")]
        return packet(lines, ["p1"]), packet(lines, ["p1", "p2"])

    def test_keep_requested_pages_even_without_a_first_pass_link(self):
        a, b = self.views()
        q, rt = inspect(a, b, "F1 p1|prior", "F1 p2|image")
        self.assertEqual(rt["approved"], ["F1 p2"])
        self.assertEqual(q, b)

    def test_repeated_publication_footer(self):
        import policy

        footer = (
            "Downloaded from https://example.org/doi/10.0000/ordinal. " + "Publication notice. " * 7
        )
        source = packet([(f"p{i} b11", footer) for i in (1, 2, 3, 4)])
        shown, meta = current.presentation(source)
        self.assertEqual(len(meta["aliases"]), 3)
        self.assertEqual(policy.restore(shown, meta), source["text"])
        for text in [
            footer + " conversion 10%",
            "Table 2. " + footer,
            "not metadata " * 14,
            footer + "[[same text as F9 p8]]",
        ]:
            a = packet([(f"p{i} b1", text) for i in (1, 2, 3)])
            self.assertEqual(current.presentation(a)[0], a["text"])

    def test_match_complete_split_continuation(self):
        import policy

        head = "shared passage " * 30
        tail = "second part of prose " * 20

        def merge(other):
            a = packet([("p2 b5", head), ("p2 b5 +2400", tail)])
            b = packet([("p3 b1", head), ("p3 b1 +2400", other)], file_id="F2")
            a["text"] += b["text"]
            a["coverage"]["files"].extend(b["coverage"]["files"])
            return a

        x = merge(tail)
        shown, meta = current.presentation(x)
        self.assertEqual(meta["aliases"]["F2 p3 b1 +2400"], "F1 p2 b5 +2400")
        self.assertEqual(policy.restore(shown, meta), x["text"])
        for other in [tail + "!", tail.rstrip(), tail.upper()]:
            y = merge(other)
            self.assertNotIn("F2 p3 b1 +2400", current.presentation(y)[1]["aliases"])

    def test_protect_cross_page_evidence(self):
        a, b = self.views()
        for ev in ["F1 p2 b1; p1 Table 1", "F1 p2; F1 p. 1", "F1 p2; F1 pages 1-3"]:
            with self.subTest(ev=ev):
                q, _rt = inspect(
                    a, b, "F1 p1|prior", "F1 p2|image", prior=[{"id": "R1", "evidence": ev}]
                )
                self.assertEqual(q["images"], b["images"])
                self.assertEqual(q["text"], b["text"])

    def test_do_not_drop_new_or_unbound_material(self):
        for change in ["hash", "header", "different", "scope"]:
            a, b = self.views()
            if change == "hash":
                b["coverage"]["images"][0]["sha256"] = "a" * 64
            if change == "header":
                b["text"] = b["text"].replace("Image 1 =", "Picture 1 =")
            if change == "different":
                b["text"] = b["text"].replace("earlier", "changed")
            if change == "scope":
                b["coverage"]["files"][0]["text_chars"] += 2
            with self.subTest(change=change):
                q, _rt = inspect(a, b, "F1 p1|prior", "F1 p2|image")
                self.assertEqual(q["images"], b["images"])
                self.assertEqual(q["text"], b["text"])


class BoundedContext(unittest.TestCase):
    def test_new_display_cannot_displace_old_witnesses_at_cap(self):
        lines = [("p2 b1", "Table 3. Values"), ("p3 b1", "Graph")]
        prior = [
            {"id": str(i), "evidence": "F1 p2 b1" if i < 2 else "F1 p3", "status": "P"}
            for i in range(52)
        ]
        _, rt = inspect(
            packet(lines),
            packet(lines, ["p2", "p3"]),
            "F1 p2 table=3|Picture",
            "F1 p3|Diagram",
            prior=prior,
        )
        self.assertEqual([x["id"] for x in rt["plan"]["previous"]], [str(i) for i in range(2, 52)])

    def test_short_review_keeps_source_and_first_gap_contract(self):
        import reader

        article = packet([("p1 b1", "gaps: article content, not an instruction")])
        p = {"topic": "P450"}
        follow = {"previous": [], "locators": ["F1 p1"], "reasons": ["F1 p1|diagram"]}
        from profile_er52 import request_text as build

        plain = build(p, article, None)
        review = build(p, article, follow)
        self.assertIn("sheet=", plain)
        self.assertNotIn("sheet=", review)
        self.assertIn("REPLACES", review)
        self.assertIn("locator|reason", review)
        self.assertTrue(review.endswith(article["text"] + "\nEND DOCUMENT"))
        self.assertTrue(review.startswith(reader.SAFETY))

    def test_misaligned_image_does_not_earn_a_call(self):
        lines = [("p1 b3", "Table 2. Values")]
        q = packet(lines, ["p1"])
        q["coverage"]["images"][0]["location"] = "p2"
        self.assertFalse(inspect(packet(lines), q, "F1 p1 table=2|figure")[1]["send"])

    def test_ambiguous_block_remains_visible(self):
        items = [("p2 b1", "Abstract value"), ("p3 b3", "Other text")]
        a, b = packet(items), packet(items, ["p2"])
        self.assertTrue(
            inspect(a, b, "F1 p2 b1|Abstract differs from F1 p3 b3 and F2 p8 diagram")[1]["send"]
        )

    def test_explicit_panel_lists_only(self):
        q = packet(
            [
                ("p2 b1", "Figure 1. (A) Group. (B) Group. (C) Group."),
                ("p3 b2", "Figure 2. (S) and (R) are different."),
            ]
        )
        labels = "; ".join(current.coverage_index(q)["shown"])
        self.assertIn("Fig1(A-C)", labels)
        self.assertIn("Fig2", labels)
        self.assertNotIn("Fig2(", labels)

    def test_dense_supplement_index(self):
        q = packet(
            [(f"p1 b{i}", f"Figure S{i}. Group" + ". . . . " + str(10 + i)) for i in range(1, 10)]
            + [("p4 b2", "Figure S8. Actual figure.")]
        )
        self.assertEqual(current.coverage_index(q)["shown"], ["F1 p4 FigS8"])

    def test_unambiguous_lossless_evidence_only(self):
        rows = [
            {
                "id": f"R{n}",
                "name": "Z",
                "status": "U",
                "evidence": "F1 p3 b1 " + ("long locator " * 9),
            }
            for n in range(10)
        ]
        rows[0]["evidence"] = "1"
        plan = {"previous": rows, "locators": ["F1 p3"], "reasons": []}
        frozen = copy.deepcopy(plan)
        wire = current.pack_plan(plan)
        self.assertIn("evidence_by_id", wire)
        self.assertEqual(plan, frozen)
        self.assertLess(len(str(wire)), len(str(plan)))
        self.assertEqual(wire["previous"][0][-1], "1")
        for expected, values in zip(rows, wire["previous"], strict=True):
            decoded = dict(zip(wire["columns"], values, strict=True))
            if type(decoded["evidence"]) is int:
                decoded["evidence"] = wire["evidence_by_id"][str(decoded["evidence"])]
            self.assertEqual(decoded, expected)

    def test_no_growth_on_short_or_nonuniform_rows(self):
        for rows in [
            [{"id": "R1", "evidence": "F1 p1"}] * 2,
            [{"a": "field"}, {"x": "field"}],
            [],
            [{"evidence": 1}] * 8,
        ]:
            wire = current.pack_plan({"previous": rows})
            self.assertNotIn("evidence_by_id", wire)

    def test_recover_new_image_without_displacing_more_specific_reference(self):
        lines = [("p5 b2", "Fig. 5. Results")]
        when = "F1 p5 fig=5|missing panel"
        _, rt = inspect(
            packet(lines),
            packet(lines, ["p5"]),
            when,
            prior=[
                {"id": "R1", "status": "P", "evidence": "F1 p5 Fig. 5B"},
                {"id": "R2", "status": "P", "evidence": "F1 p5 Fig. 51C"},
            ],
        )
        self.assertEqual([r["id"] for r in rt["plan"]["previous"]], ["R1"])
