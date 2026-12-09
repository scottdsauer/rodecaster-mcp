"""Assemble the static website preview (#117 phase 3).

    uv run python scripts/build_web.py [--out dist/try-rodecaster] [--zip] [--skip-check]

Copies the preview's files from ``web/`` and the panel's static UI into one
folder, writes ``demo-data.js`` from ``web/data/demo.json``, and (with ``--zip``)
also writes ``<out>.zip``. Refuses a stale ``web/data/demo.json`` by running
``scripts/web_golden.py --check`` first; ``--skip-check`` is for quick local
rebuilds only. The output has no Python and needs no server logic.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
PANEL = ROOT / "src" / "rodecaster_mcp" / "panel" / "static"

WEB_FILES = ["index.html", "engine.js", "intents.js", "chat.js", "chat.css", "start.js", "boot.js"]
PANEL_FILES = ["panel.js", "panel.css", "desk.js"]


def build(out: Path, make_zip: bool, skip_check: bool) -> int:
    if not skip_check:
        r = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "web_golden.py"), "--check"],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        if r.returncode != 0:
            sys.stderr.write(r.stdout + r.stderr)
            sys.stderr.write("web/data/demo.json is stale: run scripts/web_golden.py\n")
            return 1
    data = json.loads((WEB / "data" / "demo.json").read_text(encoding="utf-8"))

    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    for name in WEB_FILES:
        shutil.copyfile(WEB / name, out / name)
    for name in PANEL_FILES:
        shutil.copyfile(PANEL / name, out / name)
    payload = json.dumps(data, ensure_ascii=False)
    (out / "demo-data.js").write_text(
        f"window.RODECASTER_DEMO_DATA = {payload};\n", encoding="utf-8"
    )

    if make_zip:
        zpath = out.parent / f"{out.name}.zip"
        zpath.unlink(missing_ok=True)
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
            for p in sorted(out.rglob("*")):
                if p.is_file():
                    z.write(p, Path(out.name) / p.relative_to(out))
        print(f"wrote {zpath}")
    print(f"built {out}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=ROOT / "dist" / "try-rodecaster")
    ap.add_argument("--zip", action="store_true", help="also write <out>.zip")
    ap.add_argument("--skip-check", action="store_true", help="skip the staleness check")
    args = ap.parse_args()
    return build(args.out.resolve(), args.zip, args.skip_check)


if __name__ == "__main__":
    raise SystemExit(main())
