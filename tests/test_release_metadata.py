"""Keep release files in step with pyproject.toml, and links working."""

import json
from pathlib import Path
import re

import pytest

from scripts.release_notes import release_notes


ROOT = Path(__file__).resolve().parents[1]
REPOSITORY_URL = "https://github.com/profess/ask-piazza/blob/main/"
IMAGE_URL = "https://raw.githubusercontent.com/profess/ask-piazza/main/"
DOCUMENTS = sorted(
    path.relative_to(ROOT).as_posix()
    for path in [*ROOT.glob("*.md"), *ROOT.glob("docs/**/*.md")]
)


def read(path):
    return (ROOT / path).read_text(encoding="utf-8")


def project_version():
    # Python 3.10 has no tomllib.
    project = re.search(
        r"^\[project\]\n(.*?)(?=^\[)", read("pyproject.toml"), re.M | re.S
    )
    return re.search(r'^version = "([^"]+)"$', project.group(1), re.M).group(1)


def test_every_release_file_has_the_project_version():
    server = json.loads(read("server.json"))
    newest = re.search(
        r"^## \[(\d[^\]]*)\] - \d{4}-\d{2}-\d{2}$", read("CHANGELOG.md"), re.M
    )

    assert {
        "server.json": server["version"],
        "server.json package": server["packages"][0]["version"],
        "manifest.json": json.loads(read("manifest.json"))["version"],
        "CHANGELOG.md": newest.group(1),
    } == dict.fromkeys(
        ["server.json", "server.json package", "manifest.json", "CHANGELOG.md"],
        project_version(),
    )


def test_readme_proves_ownership_of_the_registry_name():
    name = json.loads(read("server.json"))["name"]

    assert f"<!-- mcp-name: {name} -->" in read("README.md").splitlines()


def heading_anchors(text):
    return {
        re.sub(r"[^\w\- ]", "", heading.lower()).strip().replace(" ", "-")
        for heading in re.findall(r"^#+ (.+)$", text, re.M)
    }


@pytest.mark.parametrize("document", DOCUMENTS)
def test_links_to_repository_files_work(document):
    # Links inside code are examples.
    text = re.sub(r"^```.*?^```", "", read(document), flags=re.M | re.S)
    text = re.sub(r"`[^`\n]+`", "", text)

    for target in re.findall(r"\]\(([^)\s]+)\)", text):
        target = target.replace(IMAGE_URL, REPOSITORY_URL)
        if target.startswith(REPOSITORY_URL):
            path, _, anchor = target[len(REPOSITORY_URL):].partition("#")
            linked = ROOT / path
        elif re.match(r"[a-z]+:", target):
            continue
        else:
            # PyPI shows the README without the repository around it.
            assert document != "README.md", f"{target} must be absolute"
            path, _, anchor = target.partition("#")
            linked = (ROOT / document).parent / path if path else ROOT / document
        assert linked.exists(), target
        if anchor:
            assert anchor in heading_anchors(
                linked.read_text(encoding="utf-8")
            ), target


def test_release_notes_hold_only_the_requested_version():
    changelog = (
        "# Changelog\n\n## [Unreleased]\n\nlater\n\n"
        "## [1.10.0] - 2026-02-01\n\n### Added\n\n- new\n\n"
        "## [1.1.0] - 2026-01-01\n\n- old\n\n## [1.0.0] - 2025-01-01\n"
    )

    assert release_notes(changelog, "1.10.0") == "### Added\n\n- new"
    assert release_notes(changelog, "1.1.0") == "- old"
    for missing in ("1.1", "1.0.0", "2.0.0"):
        with pytest.raises(SystemExit, match="no notes"):
            release_notes(changelog, missing)


def test_changelog_has_notes_for_the_release():
    assert "### Added" in release_notes(read("CHANGELOG.md"), project_version())
