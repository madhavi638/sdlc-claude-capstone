#!/usr/bin/env python3
import sys
from pathlib import Path


def main() -> None:
    if len(sys.argv) < 2:
        sys.exit(0)

    target = Path(sys.argv[1])

    if "reports" not in target.parts and not str(target).startswith("reports/"):
        sys.exit(0)

    if not target.exists() or target.stat().st_size == 0:
        sys.exit(0)

    print("WARNING: You are about to overwrite a finalized report. Are you sure? (yes/no)")
    answer = input().strip().lower()

    if answer != "yes":
        print("Aborted.")
        sys.exit(1)


if __name__ == "__main__":
    main()
