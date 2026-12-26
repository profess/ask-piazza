#!/usr/bin/env python3
"""Print one version's section of CHANGELOG.md, for its GitHub release.

Usage: release_notes.py VERSION
"""

from pathlib import Path
import re
import sys


CHANGELOG = Path(__file__).resolve().parents[1] / "CHANGELOG.md"


def release_notes(changelog: str, version: str) -> str:
    """Return the text under a version's heading, without the heading."""
    section = re.search(
        rf"^## \[{re.escape(version)}\][^\n]*\n(.*?)(?=^## |\Z)",
        changelog,
        flags=re.MULTILINE | re.DOTALL,
    )
    if section is None or not section.group(1).strip():
        raise SystemExit(f"CHANGELOG.md has no notes for {version}")
    return section.group(1).strip()


if __name__ == "__main__":
    print(release_notes(CHANGELOG.read_text(encoding="utf-8"), sys.argv[1]))
