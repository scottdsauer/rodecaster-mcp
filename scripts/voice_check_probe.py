"""Phase 0 desk-check helper for the voice check (#95).

Finds the RØDECaster's Core Audio device and answers two questions:

* ``levels``: which USB input channels carry signal while you talk, and how
  loud each one is. Run it with processing on, then with processing bypassed
  on the console, to tell processed tracks from raw ones.
* ``tone``: which USB output channel you hear in your headphones. Plays a
  quiet 1 kHz tone (-30 dBFS, 2 s) to one output channel at a time.

Nothing is written to disk: levels are printed and the audio is discarded.
This is audio over Core Audio only; it never opens the HID control interface.

Usage (sounddevice and numpy are not project dependencies yet):

    uv run --with sounddevice --with numpy python scripts/voice_check_probe.py list
    uv run --with sounddevice --with numpy python scripts/voice_check_probe.py levels
    uv run --with sounddevice --with numpy python scripts/voice_check_probe.py tone 1

``--device`` goes before the subcommand:

    uv run --with sounddevice --with numpy python scripts/voice_check_probe.py --device chat tone 1
"""

from __future__ import annotations

import argparse
import sys
from typing import Any

import numpy as np
import sounddevice as sd

MATCH = ("rodecaster", "rødecaster", "rode caster")


def find_device(kind: str, name: str | None) -> tuple[int, dict[str, Any]]:
    """The RØDECaster device with the most ``kind`` channels.

    macOS shows the Duo as two devices, "Main Multitrack" (20 inputs) and
    "Chat" (2 in / 2 out); the most channels, then "Main", wins. ``name`` (a
    case-insensitive substring) overrides the choice, e.g. ``--device chat``.
    """
    key = "max_input_channels" if kind == "input" else "max_output_channels"
    found = [
        (index, dev)
        for index, dev in enumerate(sd.query_devices())
        if any(m in dev["name"].lower() for m in MATCH)
        and dev[key] > 0
        and (name is None or name.lower() in dev["name"].lower())
    ]
    if not found:
        sys.exit(f"No RØDECaster {kind} device found. Is it connected over USB? Run 'list'.")
    return max(found, key=lambda item: (item[1][key], "main" in item[1]["name"].lower()))


def cmd_list(_: argparse.Namespace) -> None:
    for index, dev in enumerate(sd.query_devices()):
        print(
            f"{index:3d}  in={dev['max_input_channels']:2d} out={dev['max_output_channels']:2d}"
            f"  {dev['default_samplerate']:.0f} Hz  {dev['name']}"
        )


def cmd_levels(args: argparse.Namespace) -> None:
    index, dev = find_device("input", args.device)
    rate = int(dev["default_samplerate"])
    channels = dev["max_input_channels"]
    print(f"Recording {args.seconds} s from '{dev['name']}' ({channels} channels). Talk now.")
    data = sd.rec(int(args.seconds * rate), samplerate=rate, channels=channels, device=index)
    sd.wait()
    print("ch   rms dBFS   peak dBFS")
    for ch in range(channels):
        x = data[:, ch].astype(np.float64)
        rms = 20 * np.log10(max(float(np.sqrt(np.mean(x**2))), 1e-9))
        peak = 20 * np.log10(max(float(np.max(np.abs(x))), 1e-9))
        bar = "#" * max(0, int((rms + 80) / 2))
        print(f"{ch + 1:2d}   {rms:8.1f}   {peak:9.1f}   {bar}")
    del data  # discard the audio


def cmd_tone(args: argparse.Namespace) -> None:
    index, dev = find_device("output", args.device)
    rate = int(dev["default_samplerate"])
    channels = dev["max_output_channels"]
    if not 1 <= args.channel <= channels:
        sys.exit(f"'{dev['name']}' has output channels 1-{channels}")
    t = np.arange(int(2.0 * rate)) / rate
    out = np.zeros((len(t), channels), dtype=np.float32)
    out[:, args.channel - 1] = (10 ** (-30 / 20)) * np.sin(2 * np.pi * 1000 * t)
    print(f"Playing 1 kHz at -30 dBFS on output {args.channel} of '{dev['name']}' for 2 s.")
    sd.play(out, samplerate=rate, device=index)
    sd.wait()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--device", help="substring of the device name, e.g. 'chat'")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="list audio devices").set_defaults(func=cmd_list)
    p = sub.add_parser("levels", help="per-channel input levels while you talk")
    p.add_argument("--seconds", type=float, default=5.0)
    p.set_defaults(func=cmd_levels)
    p = sub.add_parser("tone", help="play a quiet tone on one output channel")
    p.add_argument("channel", type=int, help="1-based output channel")
    p.set_defaults(func=cmd_tone)
    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
