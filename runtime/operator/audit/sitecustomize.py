"""Python startup hook for prediction operators."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

spec = spec_from_file_location(
    "_phase2_startup_audit", Path(__file__).resolve().parents[2] / "foundation/operator_audit.py"
)
audit = module_from_spec(spec)
spec.loader.exec_module(audit)
audit.install()
