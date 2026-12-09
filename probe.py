#!/usr/bin/env python3
"""Standalone runtime capability probe."""
import argparse
from pathlib import Path

from lib.probe import probe_environment
from lib.util import write_json


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    write_json(Path(args.out) / "probe.json", probe_environment())


if __name__ == "__main__":
    main()
