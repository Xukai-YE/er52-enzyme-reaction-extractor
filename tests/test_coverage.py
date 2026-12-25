"""Coverage hints are derived from visible titles, never prior labels."""

import copy
import unittest

import policy
import profile_er52
import reader
import visuals
from test_refine import packet


class Coverage(unittest.TestCase):
    def test_cover_each_same_page_item_without_guessing(self):
        q = packet(
            [
                ("p2 b1", "Table 2. Summary of outcomes"),
                ("p2 b2", "Figure S1. Results. (A) Group. (B) Group."),
                ("p2 b3", "The study cites Table 8."),
                ("p3 b1", "Figure 6 shows examples from prior work."),
            ]
        )
        a = copy.deepcopy(q)
        audit = {}
        req = profile_er52.request_text({"topic": "P450"}, q, None, audit)
        self.assertEqual(q, a)
        self.assertEqual(audit["coverage_index"]["shown"], ["F1 p2 T2,FigS1(A-B)"])
        self.assertIn("F1 p2 T2,FigS1", req.split("\nBEGIN DOCUMENT\n")[0])
        self.assertNotIn("T8", req.split("\nBEGIN DOCUMENT\n")[0])
        self.assertTrue(req.startswith(reader.SAFETY))
        self.assertTrue(req.endswith(q["text"] + "\nEND DOCUMENT"))

    def test_occluded_and_prior_data_never_used_as_hints(self):
        q = packet([("p1 b1", "Table 2. not provided")], seen=False)
        self.assertEqual(visuals.coverage_index(q)["shown"], [])
        q = packet([("p1 b1", "Table 2. Name")])
        plan = {"previous": [], "locators": ["F1 p3"], "reasons": []}
        audit = {}
        req = profile_er52.request_text({"topic": "P450"}, q, plan, audit)
        self.assertNotIn("coverage_index", audit)
        self.assertNotIn("F1 p1 T2", req.split("\nBEGIN DOCUMENT\n")[0])
        self.assertIn("REPLACES", req)

    def test_bounded_even_for_many_panels(self):
        q = packet([(f"p{i} b1", f"Table {i}. Summary") for i in range(1, 60)])
        a = visuals.coverage_index(q)
        self.assertTrue(0 < len(a["shown"]) <= 8)
        self.assertLessEqual(len("; ".join(a["shown"])), 144)
        self.assertEqual(a["total"], 59)
        self.assertEqual(a, visuals.coverage_index(q))

    def test_more_precise_later_pages(self):
        for ev in ("F1 p. 3, p.4", "F1 page 4", "F1 p4, row 5"):
            self.assertTrue(policy.mentions_page(ev, "F1 p4"))
        for ev in ("F1 p. 40", "F2 p.4", "F1 p3; F2 p.4", "F1 member=2 p.4"):
            self.assertFalse(policy.mentions_page(ev, "F1 p4"))
        self.assertTrue(policy.mentions_page("F1 p4", "F1 p. 4"))
