"""Grade a WAV file: ``python -m rodecaster_mcp.audiocheck voice.wav``.

Console settings are unknown here, so effect checks rely on the audio only.
"""

from __future__ import annotations

import argparse
import sys

try:
    from rodecaster_mcp.audiocheck.analyze import analyze
    from rodecaster_mcp.audiocheck.grade import grade
    from rodecaster_mcp.audiocheck.report import format_report
    from rodecaster_mcp.audiocheck.wavio import read_wav
except ImportError:  # numpy / pyloudnorm missing
    print(
        "error: the voice check needs the audio extra: pip install 'rodecaster-mcp[audio]'",
        file=sys.stderr,
    )
    raise SystemExit(2) from None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m rodecaster_mcp.audiocheck")
    ap.add_argument("wav", help="PCM WAV file with a voice recording")
    ap.add_argument(
        "--channel",
        type=int,
        default=None,
        metavar="N",
        help="1-based track to grade (required for files with more than 2 channels)",
    )
    args = ap.parse_args(argv)
    try:
        samples, rate = read_wav(args.wav, args.channel)
        m = analyze(samples, rate)
    except (OSError, ValueError) as exc:  # ClipTooShortError is a ValueError
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(format_report(m, grade(m)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
