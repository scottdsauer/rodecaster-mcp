"""The website preview's exported data and golden stream are current (#117 phase 3)."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent


def test_web_exports_are_current() -> None:
    r = subprocess.run(
        [sys.executable, "scripts/web_golden.py", "--check"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert r.returncode == 0, r.stdout + r.stderr
