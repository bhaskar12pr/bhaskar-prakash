"""Summarize VCD waveforms with vcdvcd.

    python -m python_for_soc_verification.waves sim_build/icarus/<test>/waves.vcd
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

from vcdvcd import VCDVCD


@dataclass
class SignalSummary:
    name: str
    width: int
    toggles: int
    final: str


def summarize(path: str | Path) -> dict[str, SignalSummary]:
    vcd = VCDVCD(str(path))
    out = {}
    for name in vcd.signals:
        sig = vcd[name]
        tv = sig.tv
        out[name] = SignalSummary(
            name=name,
            width=int(sig.size),
            toggles=max(len(tv) - 1, 0),
            final=tv[-1][1] if tv else "x",
        )
    return out


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    if len(argv) != 1:
        print(__doc__)
        return 2
    for s in summarize(argv[0]).values():
        print(f"{s.name:<40} w={s.width:<3} toggles={s.toggles:<6} final={s.final}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
