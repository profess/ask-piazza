#!/usr/bin/env python3
"""Check a packed Claude Desktop bundle: its files, and that it starts.

Usage: check_bundle.py BUNDLE.mcpb. Needs ``uv`` and ``git``, but no credentials,
and makes no Piazza calls.
"""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

import smoke_stdio


PROJECT_ROOT = Path(__file__).resolve().parents[1]
BUNDLED_PATHS = [
    "manifest.json",
    "pyproject.toml",
    "uv.lock",
    "README.md",
    "LICENSE",
    "src/ask_piazza",
]


def main(bundle: str) -> None:
    listing = subprocess.run(
        ["git", "ls-tree", "-r", "--name-only", "HEAD", "--", *BUNDLED_PATHS],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    expected = set(listing.stdout.splitlines())
    with tempfile.TemporaryDirectory(prefix="ask-piazza-bundle-") as folder:
        with zipfile.ZipFile(bundle) as archive:
            packed = {
                name for name in archive.namelist() if not name.endswith("/")
            }
            if packed != expected:
                raise SystemExit(
                    f"Unexpected files: {sorted(packed - expected)}; "
                    f"missing files: {sorted(expected - packed)}"
                )
            archive.extractall(folder)
        manifest = json.loads(
            Path(folder, "manifest.json").read_text(encoding="utf-8")
        )
        launch = manifest["server"]["mcp_config"]
        smoke_stdio.main(
            [
                launch["command"],
                *(
                    argument.replace("${__dirname}", folder)
                    for argument in launch["args"]
                ),
            ]
        )


if __name__ == "__main__":
    main(sys.argv[1])
