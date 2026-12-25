"""Only synthetic data. The scorer is not loaded into the extraction subprocess."""

from pathlib import Path
import sys
import unittest

root = Path(__file__).resolve().parents[1]
sys.path.extend([str(root), str(root / "evaluation"), str(root / "agent/bench")])
result = unittest.TextTestRunner(verbosity=1).run(
    unittest.defaultTestLoader.discover(str(root / "tests"))
)
if not result.wasSuccessful() or result.skipped or result.testsRun == 0:
    sys.exit(1)
