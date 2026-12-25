"""Offline checks. No model API, no publication, no scoring files written."""

import json
import unittest
import judge as j


def row(name, status="P", quantity="one", **aux):
    return dict(
        status=status,
        enzyme="A",
        variant="V",
        substrate="B",
        product=name,
        quantity=quantity,
        evidence="F1 table 2",
        **aux,
    )


def mix(archive, new, refs=None):
    return j._mix("P450", "100", new, archive, refs or {}, 1, "SOURCE ONLY")


def keyed(s):
    return {e["t"][-1]: k for k, e in s["entries"].items()}


def response(lines):
    return {"lines": lines}


class Comparison(unittest.TestCase):
    def test_matching(self):
        edges = {"1": {"1", "2"}, "2": {"1"}, "3": {"2", "3"}}
        self.assertEqual(len(j.matching(edges, {"1", "2", "3"})), 3)
        self.assertEqual(len(j.matching(edges, {"1", "2", "3"}, {"1": "1", "2": "1", "3": "3"})), 2)

    def test_mask(self):
        a = [row("X", quantity="1%", note="archiveHidden"), row("Y", status="U")]
        b = [row("Z", quantity="2%", note="pipelineHidden"), row("X", status="S", quantity="2%")]
        refs = {"6": ["referenceHidden"]}
        s, q = mix(a, b, refs)
        other, inv = mix(b[::-1], a[::-1], refs)
        self.assertEqual(q, inv)
        self.assertNotIn("referenceHidden", q["fact"])
        self.assertIn("referenceHidden", q["link"])
        for side in ("archiveHidden", "pipelineHidden"):
            self.assertNotIn(side, j.wire(q))
        self.assertNotIn("1%", q["link"])
        self.assertEqual(len(s["fact_ids"]), 2)
        self.assertEqual(len(s["link_ids"]), 3)
        self.assertEqual(j.wire(json.loads(j.wire(s))), j.wire(s))

    def test_alias_target(self):
        a = [row("X", quantity="1%"), row("Y", quantity="2%"), row("A", "U")]
        b = [row("X", "S", "3%"), row("Z", "P"), row("D", "N")]
        s, q = mix(a, b, {"5": ["a"], "8": ["b"], "9": ["c"]})
        keys = keyed(s)
        alias = min([keys["X"], keys["Y"]], key=int)
        lines = []
        for k in s["fact_ids"]:
            e = s["entries"][k]
            name = e["t"][-1]
            if name in ("X", "Y"):
                ms = ",".join(
                    a + ":" + ("X" if s["measurements"][a]["text"].startswith("3%") else "V") + ":1"
                    for a in e["m"]
                )
                lines.append(f"{k}|D|{alias}|F1|T1|{ms}")
            elif name == "D":
                lines.append(f"{k}|F|{k}|F1|T2|-")
            else:
                lines.append(f"{k}|U|{k}|-|unknown|-")
        x, y, z = keys["X"], keys["Y"], keys["Z"]
        result = j.score(
            s,
            {
                "fact": response(lines),
                "link": response([f"5|{x},{y}|-|yes", f"8|{x}|-|yes", f"9|{z}|-|yes"]),
            },
        )
        self.assertEqual(result["issues"], {"fact": {}, "link": {}})
        self.assertEqual(result["overlap"], dict(common=1, gain=0, lost=0))
        self.assertEqual(result["arms"]["archive"]["hit"], 2)
        self.assertEqual(result["arms"]["archive"]["unique_hit"], 1)
        self.assertEqual(result["arms"]["pipeline"]["hit"], 2)
        self.assertEqual(result["arms"]["pipeline"]["verified_hit"], 1)
        self.assertEqual(result["arms"]["archive"]["paired_verified"], 1)
        self.assertEqual(result["arms"]["pipeline"]["paired_false"], 1)
        self.assertEqual(result["arms"]["pipeline"]["U"], 1)
        self.assertEqual(result["arms"]["archive"]["uncertain"], 1)
        self.assertEqual(j.rates(result["arms"]["pipeline"])["distinct_lower"], 50.0)
        self.assertEqual(j.rates(result["arms"]["archive"])["distinct_precision"], 100.0)

    def test_measurement_nonpair(self):
        s, q = mix([row("X", quantity="1%")], [row("X", quantity="2%")])
        output = j.score(s, {"fact": response(["1|D|1|F1|T2|1:V:1,2:V:2"])})
        for a in j.ARMS:
            self.assertEqual(output["arms"][a]["paired_measurements"], 0)
            self.assertEqual(output["arms"][a]["quantity_unpaired"], 1)
            self.assertIsNone(j.rates(output["arms"][a])["paired_quantity_pct"])

    def test_two_distinct_runs_same_readout(self):
        s, q = mix(
            [row("X", quantity="1%")],
            [row("X", quantity="1%", assay="A1"), row("X", quantity="1%", assay="A2")],
        )
        self.assertEqual(len(s["measurements"]), 3)
        self.assertNotIn("A1", q["fact"])
        self.assertNotIn("A2", q["fact"])
        r = j.score(s, {"fact": response(["1|D|1|F1|T2|1:V:1,2:V:2,3:V:3"])})
        self.assertEqual(r["arms"]["pipeline"]["quantity_claims"], 2)
        self.assertEqual(r["arms"]["pipeline"]["paired_measurements"], 0)

    def test_assigned_only(self):
        s, q = mix([], [], {"1": ["b"]})
        self.assertEqual(q, {})
        output = j.score(s, {})
        self.assertEqual(output["arms"]["archive"]["rows"], 1)
        self.assertEqual(output["arms"]["pipeline"]["hit"], 0)
        self.assertIsNone(j.rates(output["arms"]["archive"])["distinct_lower"])
        s, q = mix([row("X", "U")], [])
        self.assertEqual(q, {})
        self.assertEqual(j.score(s, {})["arms"]["archive"]["U"], 0)
        s, q = mix([row("X")], [row("X", "S")])
        with self.assertRaises(ValueError):
            j.score(s, {})
        self.assertTrue(j.score(s, {"fact": response(["SCOPE_ONLY"])})["scope_only"])

    def test_no_silent_promotion(self):
        s, q = mix([row("X")], [row("X"), row("Y")], {"1": ["x"]})
        for line in [
            ["1|D|1|F4|T2|-"],
            ["1|S|1|F1|T2|-", "1|S|1|F1|T2|-"],
            ["1|D|1|F1|-|-"],
            ["1|D|7|F1|T2|-"],
        ]:
            output = j.score(s, {"fact": response(line), "link": response(["1|1|1|conflict"])})
            for a in j.ARMS:
                self.assertEqual(output["arms"][a]["C"], 0)
                self.assertEqual(output["arms"][a]["hit"], 0)
                self.assertEqual(output["arms"][a]["U"], output["arms"][a]["pos"])
            self.assertTrue(output["issues"]["fact"])
            self.assertTrue(output["issues"]["link"])


if __name__ == "__main__":
    unittest.main()
