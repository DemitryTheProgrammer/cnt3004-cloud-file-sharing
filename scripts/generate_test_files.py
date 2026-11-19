"""Create random test files of the sizes used in the testing plan.

Usage: python scripts/generate_test_files.py [--out test_files] [--sizes 1KiB 1MiB 10MiB 100MiB]
"""

from __future__ import annotations

import argparse
import os
import re
from pathlib import Path

DEFAULT_SIZES = ["1KiB", "100KiB", "1MiB", "10MiB", "100MiB"]
UNITS = {"B": 1, "KIB": 1024, "MIB": 1024**2, "GIB": 1024**3}


def parse_size(text: str) -> int:
    match = re.fullmatch(r"(\d+)\s*([KMG]iB|B)?", text.strip(), re.IGNORECASE)
    if not match:
        raise argparse.ArgumentTypeError(f"bad size {text!r}; use e.g. 512KiB, 10MiB")
    return int(match.group(1)) * UNITS[(match.group(2) or "B").upper()]


def create(path: Path, size: int, block: int = 1024 * 1024) -> None:
    with open(path, "wb") as fh:
        remaining = size
        while remaining:
            n = min(block, remaining)
            fh.write(os.urandom(n))  # random data defeats compression effects
            remaining -= n


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("test_files"))
    parser.add_argument("--sizes", nargs="+", default=DEFAULT_SIZES)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    for label in args.sizes:
        size = parse_size(label)
        path = args.out / f"test_{label}.bin"
        if path.exists() and path.stat().st_size == size:
            print(f"exists  {path}")
            continue
        create(path, size)
        print(f"created {path} ({size} bytes)")


if __name__ == "__main__":
    main()
