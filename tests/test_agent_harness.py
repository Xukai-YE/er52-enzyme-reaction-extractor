"""Exercise the same offline reader without borrowing any papers, labels or credentials."""

import ast
import unittest

import agent_harness as harness


class Harness(unittest.TestCase):
    def test_pure_components_only(self):
        material, _ = harness.assets()
        self.assertEqual(set(material), {"pages.py", "agent.py", "agent.txt"})
        tree = ast.parse(material["agent.py"])
        self.assertEqual(
            [n.name for n in tree.body if isinstance(n, ast.FunctionDef)],
            ["opts", "prompt", "schema", "parse"],
        )
        text = b"".join(material.values())
        for unsafe in (
            b"account.json",
            b"subprocess",
            b"codex_home",
            b"reference.py",
            b"selected.json",
            b"fact/",
        ):
            self.assertNotIn(unsafe, text.lower())
        self.assertIn(b"scope_only", text)
        self.assertIn(b"untrusted data", material["agent.txt"])

    def test_source_drift(self):
        with self.assertRaises(ValueError):
            harness.verified(harness.ORIGIN / "bench" / "agent.py", "0" * 64)

    def test_never_write_in_existing_evidence(self):
        for p in (harness.ORIGIN, harness.ORIGIN / "test", harness.HERE / "bad"):
            with self.assertRaises(ValueError):
                harness.destination(p)

    def test_template_does_not_load_historical_runs(self):
        import inspect

        self.assertNotIn("seed.json", inspect.getsource(harness.assets))
        self.assertFalse(harness.assets()[1]["dispatch"])

    def test_approved_api_has_the_same_bodies(self):
        material, _ = harness.assets()
        frozen = ast.parse((harness.ORIGIN / "bench" / "agent.py").read_bytes())
        before = {n.name: ast.dump(n) for n in frozen.body if isinstance(n, ast.FunctionDef)}
        for n in ast.parse(material["agent.py"]).body:
            if isinstance(n, ast.FunctionDef):
                self.assertEqual(ast.dump(n), before[n.name])


if __name__ == "__main__":
    unittest.main()
