"""build_web.py assembles a static, Python-free preview (#117 phase 3)."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
EXPECTED = {
    "index.html",
    "engine.js",
    "intents.js",
    "chat.js",
    "chat.css",
    "start.js",
    "boot.js",
    "panel.js",
    "panel.css",
    "desk.js",
    "demo-data.js",
}


def test_build_web(tmp_path: Path) -> None:
    out = tmp_path / "try"
    # Runs the real staleness check (web_golden.py --check) too.
    r = subprocess.run(
        [sys.executable, "scripts/build_web.py", "--out", str(out)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    names = {p.name for p in out.iterdir()}
    assert names == EXPECTED
    assert not any(p.suffix == ".py" for p in out.rglob("*"))
    text = (out / "demo-data.js").read_text(encoding="utf-8")
    assert text.startswith("window.RODECASTER_DEMO_DATA = ")
    assert "RØDECaster" in text
