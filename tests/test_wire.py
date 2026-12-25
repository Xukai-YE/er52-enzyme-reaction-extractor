"""Round trips and refusal cases for the on-wire main-text representation."""

import copy
import unittest

import policy
import profile_er52
from test_refine import packet


def joined(a, b):
    x = packet([("p2 b3", a)])
    y = packet([("para 6", b)], role="MAIN_XML", file_id="F2")
    x["text"] += y["text"]
    x["coverage"]["files"].extend(y["coverage"]["files"])
    return x


class Wire(unittest.TestCase):
    paragraph = "The exact source string with a distinct label, 21%.\u00a0" * 9

    def test_exact_only_and_reversible(self):
        p = joined(self.paragraph, self.paragraph)
        before = copy.deepcopy(p)
        shown, meta = policy.presentation(p)
        self.assertEqual(len(meta["aliases"]), 1)
        self.assertIn("[F2 para 6]", shown)
        self.assertEqual(shown.count(self.paragraph), 1)
        self.assertEqual(policy.restore(shown, meta), p["text"])
        self.assertEqual(p, before)
        request = profile_er52.request_text({"topic": "other"}, p, None)
        self.assertTrue(request.endswith("\nBEGIN DOCUMENT\n" + shown + "\nEND DOCUMENT"))
        self.assertLess(len(shown), len(p["text"]))
        with self.assertRaises(ValueError):
            policy.restore(shown.replace("21%", "22%"), meta)
        with self.assertRaises(ValueError):
            policy.restore(shown.replace("para 6", "para 5"), meta)

    def test_never_collapses_close_values_or_tables(self):
        for left, right in [
            (self.paragraph, self.paragraph[:-1]),
            (self.paragraph, self.paragraph.replace("21%", "22%")),
            ("Short", "Short"),
            ("Table 3. " + self.paragraph,) * 2,
            ("Figure 1. " + self.paragraph,) * 2,
        ]:
            p = joined(left, right)
            self.assertEqual(policy.presentation(p)[0], p["text"])

    def test_ambiguous_or_non_main_text(self):
        for why in ("si", "unprovided", "ambiguous", "coverage", "marker"):
            value = self.paragraph + (" [[same text as F9 para 1]]" if why == "marker" else "")
            p = joined(value, value)
            if why == "si":
                p["coverage"]["files"][-1]["role"] = "SUPPORTING"
            if why == "ambiguous":
                p["text"] += "[F1 p2 b3] different\n"
            if why == "coverage":
                p["coverage"]["files"][0]["sections"] = []
            if why == "unprovided":
                p["coverage"]["files"][0]["provided"] = False
            self.assertEqual(policy.presentation(p)[0], p["text"], why)

    def test_no_alias_chain_or_nested_rewrite(self):
        p = joined(self.paragraph, self.paragraph)
        x = packet([("p3 b7", self.paragraph)], file_id="F3")
        p["text"] += x["text"]
        p["coverage"]["files"].extend(x["coverage"]["files"])
        shown, meta = policy.presentation(p)
        self.assertEqual(set(meta["aliases"].values()), {"F1 p2 b3"})
        self.assertEqual(policy.restore(shown, meta), p["text"])

    def test_repeated_unrelated_heading_cannot_hide_a_unique_paragraph(self):
        p = joined(self.paragraph, self.paragraph)
        extra = "[F2 heading 1] First\n[F2 heading 1] Second\n"
        f = p["coverage"]["files"][-1]
        f["sections"] += ["heading 1", "heading 1"]
        f["text_chars"] += len(extra)
        p["text"] += extra + "[F1 p4 b1] Additional material\n"
        shown, meta = policy.presentation(p)
        self.assertEqual(len(meta["aliases"]), 1)
        self.assertEqual(policy.restore(shown, meta), p["text"])
        self.assertIn(extra, shown)
        self.assertIn("[F1 p4 b1] Additional material", shown)
