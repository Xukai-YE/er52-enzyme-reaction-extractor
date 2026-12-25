"""Synthetic counterexamples. No documents, labels, or model access."""

import copy
import json
import unittest

import policy
import profile_er52
from test_refine import packet, part, row


def handoff(a, b, text="Observed results", second=None, loc="para 3"):
    x = packet([(loc, text)], role="MAIN_XML")
    y = packet([(loc, second or text), ("para 4", "New")], role="MAIN_XML")
    return policy.finalize("D", [part(a, view=x, gaps=["F1 para 4|missing"]), part(b, view=y)])


class Continuity(unittest.TestCase):
    def test_caution_only_cross_pass(self):
        for loc in ("para 3", "p2 b4"):
            evidence = "F1 " + loc
            a = row("step 2", ev=evidence)
            b = row(key="B1", product="Beta-1", ev=evidence)
            z = handoff(a, b, loc=loc)
            self.assertEqual([t["status"] for t in z["active"]], ["A", "A"])
            self.assertEqual(z["checks"]["links"]["R000003"], [["R000001", evidence]])
            self.assertEqual(z["active"][1]["product"], "Beta-1")
            self.assertTrue(all(not t["strict_release"] for t in z["active"]))

    def test_control_or_different_scope(self):
        a = row("step 2", ev="F1 para 3, Fig. 2A")
        for b in (
            row(key="B1", ev="F1 para 3 Fig. 2B"),
            row(key="B1", ev="F1 para 3 panel C"),
            row(key="B1", ev="F1 para 3", variant="V2"),
            row(key="B1", ev="F1 para 3", substrate="Other"),
            row(key="B1", ev="F1 para 30"),
            row(key="B1", ev="F1 para 3-8"),
            row(key="B1", ev="F1 para 3", note="independently measured"),
            row(key="B1", ev="F1 para 3", note="blank control"),
        ):
            self.assertEqual(handoff(a, b)["active"][1]["status"], "P", b)
        self.assertEqual(
            handoff(a, row(ev="F1 para 3"), second="Edited")["active"][1]["status"], "P"
        )
        self.assertEqual(
            handoff(a, row(ev="F1 para 3"), text="Comparison with purified enzyme")["active"][1][
                "status"
            ],
            "P",
        )

    def test_no_guess_from_unplaced_marker(self):
        for v in ("-", "?", "unknown"):
            z = handoff(row("step 2", ev="F1 para 3", variant=v), row(ev="F1 para 3", variant=v))
            self.assertEqual(z["active"][1]["status"], "P")
        for s in ("S", "U", "N"):
            z = handoff(row("step 2", ev="F1 para 3"), row(status=s, ev="F1 para 3", key="B1"))
            self.assertEqual(z["active"][1]["status"], s)

    def test_negative_independence_not_a_waiver(self):
        for note in ("step 2; not independently tested", "step 2; not an independent assay"):
            self.assertEqual(policy.finalize("D", [part(row(note))])["active"][0]["status"], "A")
        self.assertEqual(
            policy.finalize("D", [part(row("step 2; independently tested"))])["active"][0][
                "status"
            ],
            "P",
        )

    def test_caption_scope(self):
        for label, ev in (
            ("Table 3", "F1 p1 b1 Table 3 row 7"),
            ("Figure S2", "F1 p1 b1 Fig. S2B"),
        ):
            view = packet([("p1 b1", label + ". Whole-cell conversion of matched samples.")])
            t = policy.finalize("D", [part(row(ev=ev), view=view)])["active"][0]
            self.assertEqual(t["status"], "A")
            self.assertIn("F1 p1 b1", t["anchors"])
        for caption in (
            "Table 1. No whole-cell conversion.",
            "Table 1. Whole-cell conversion vs. purified samples.",
            "Table 1. Whole-cell conversion. Control in vitro.",
            "Table 1. Whole-cell conversion (A) and (B).",
        ):
            view = packet([("p1 b2", caption)])
            self.assertEqual(
                policy.finalize("D", [part(row(ev="F1 p1 b1 Table 1"), view=view)])["active"][0][
                    "status"
                ],
                "P",
            )

    def test_panel_claim_only_for_its_declared_members(self):
        for marker in ("(B–D)", "(B-D)", "(B, C, D)", "(C)", "(B and C)"):
            caption = f"Figure S5. Overview. (A) Purified sample. {marker} Assay of whole-cell activity. (E) Control."
            view = packet([("p2 b3", caption)])
            for cite, expected in (
                ("FigS5C", "A"),
                ("Fig. S5(C)", "A"),
                ("Figure S5 panel C", "A"),
                ("Fig S5A", "P"),
                ("Fig S5E", "P"),
                ("Fig S5B-C", "P"),
                ("Fig S5C and E", "P"),
            ):
                t = policy.finalize("D", [part(row(ev="F1 p2 " + cite), view=view)])["active"][0]
                self.assertEqual(t["status"], expected, (marker, cite))
                if expected == "A":
                    self.assertEqual(t["anchors"], ["F1 p2 b3"])

    def test_absent_mixed_or_ambiguous_panel(self):
        for detail in (
            "(A-C) Whole-cell conversion. (B) Other samples.",
            "(B) Control without whole-cell conversion.",
            "(B) Purified sample versus whole-cell conversion.",
            "(B) Not a whole-cell assay.",
            "(B) Background from whole-cell samples.",
            "(A) Whole-cell conversion. (B) Other samples.",
        ):
            view = packet([("p2 b3", "Fig. 8. Overview. " + detail)])
            self.assertEqual(
                policy.finalize("D", [part(row(ev="F1 p2 Fig 8B"), view=view)])["active"][0][
                    "status"
                ],
                "P",
            )

    def test_local_support_in_a_long_block(self):
        a = row("step 2", ev="F1 para 3")
        b = row(ev="F1 para 3", product="Beta-1", key="B2")
        text = "Previous work used purified samples. E yielded Beta here."
        self.assertEqual(handoff(a, b, text=text)["active"][1]["status"], "A")
        for body in (
            "E measured purified Beta.",
            "Previous sample. E yielded Betamax.",
            "Previous E. Other sample gave Beta.",
        ):
            self.assertEqual(handoff(a, b, text=body)["active"][1]["status"], "P")
        self.assertEqual(
            handoff(a, row(ev="F1 para 3", product="Betamax"), text=text)["active"][1]["status"],
            "P",
        )

    def test_disambiguate_address(self):
        for ev in ("F1 p3 Table 1", "F1 p1 b1 Table 10", "F1 p1 b1 Tables 1-2"):
            view = packet([("p1 b2", "Table 1. Whole-cell conversion.")])
            self.assertEqual(
                policy.finalize("D", [part(row(ev=ev), view=view)])["active"][0]["status"], "P"
            )
        view = packet(
            [("p1 b2", "Table 1. Whole-cell conversion."), ("p1 b3", "Table 1. Other samples.")]
        )
        self.assertEqual(
            policy.finalize("D", [part(row(ev="F1 p1 b1 Table 1"), view=view)])["active"][0][
                "status"
            ],
            "P",
        )


class ReviewContext(unittest.TestCase):
    def test_full_context_protects_named_and_negative(self):
        import reader

        a = part(
            *[row(ev="F1 p2 b1", key=str(i), status="P" if i < 47 else "N") for i in range(49)],
            row(ev="F1 p2 b1", key="X", status="U", product="?"),
            row(ev="F1 p2 b2", key="Y", product="?", qty="13"),
            view=packet([("p2 b1", "A")]),
            gaps=["F1 p2|missing"],
        )
        z = reader.build("D", [a])
        _, audit = policy.route(a["packet"], packet([("p2 b2", "B")]), z["target"], z["active"])
        self.assertEqual(audit["context"]["added"], ["R000051"])
        self.assertEqual(audit["context"]["deprioritized"], ["R000050"])
        self.assertEqual(len(audit["plan"]["previous"]), 50)
        self.assertEqual(len(z["active"]), 51)

    def test_compact_lossless_and_no_mutation(self):
        rows = [
            {
                "id": str(i),
                "evidence": "F1 p1 b2: [x] | \nα",
                "assay": "A",
                "status": "U",
                "value": "?",
            }
            for i in range(12)
        ]
        start = {"previous": rows, "locators": ["F1 p1"], "reasons": []}
        original = copy.deepcopy(start)
        packed = policy.pack_plan(start)
        self.assertLess(len(json.dumps(packed)), len(json.dumps(start)))
        self.assertEqual(start, original)
        self.assertEqual(
            [dict(zip(packed["columns"], r, strict=True)) for r in packed["previous"]], rows
        )
        self.assertIsNone(policy.pack_plan(None))
        self.assertEqual(policy.pack_plan({"previous": rows[:1]}), {"previous": rows[:1]})

    def test_recover_later_page_within_file(self):
        for ev in ["F1 p2 b1, p4 b1", "F1 p2 b1; page 4", "F1 p2, p4"]:
            self.assertTrue(policy.mentions_page(ev, "F1 p4"))
        for ev in ["F1 p2; F2 p4", "F1 p40", "F1 member=2 p4", "F1 p1; sample 4", "F1 p1 b4"]:
            self.assertFalse(policy.mentions_page(ev, "F1 p4"))
        self.assertFalse(policy.mentions_page("F1 p4", "F1 p4 table=3"))

    def test_extra_only_for_one_missing_name_and_visible_target(self):
        import reader

        a = part(
            *[row(ev="F1 p4 b3", key=str(i)) for i in range(12)],
            row(ev="F1 p2 b3; p4 b8", key="X", product="?", qty="23"),
            row(ev="F1 p2 b3; p4 b9", key="Y", product="?", substrate="-", qty="23"),
            row(ev="F1 p2 b3; p4 b10", key="Z", product="?", status="N", qty="23"),
            row(ev="F1 p2 b3; p4 b11", key="W", product="?", qty="0"),
            view=packet([("p2 b3", "Source")]),
            gaps=["F1 p4|missing"],
        )
        z = reader.build("D", [a])
        p = packet([("p4 b8", "Added")])
        _, audit = policy.route(a["packet"], p, z["target"], z["active"])
        self.assertEqual(audit["context"]["added"], ["R000013"])
        self.assertLessEqual(audit["context"]["wire_chars"], audit["context"]["old_chars"])
        self.assertEqual(len(audit["plan"]["previous"]), 13)
        self.assertIn("REPLACES", profile_er52.request_text({"topic": "E"}, p, audit["plan"]))
        self.assertEqual(audit["plan"]["previous"][-1]["product"], "?")
