import json
import os
import sys

import pytest

from ask_piazza.services.piazza import PiazzaAuthenticationError
from ask_piazza.services.piazza.session import (
    delete_session,
    load_session,
    save_session,
)
from tests.support import LEAK_SENTINEL, assert_sensitive_value_absent


def test_session_round_trip_replaces_and_deletes(tmp_path):
    path = tmp_path / "new" / "session.json"

    assert load_session(path) is None
    assert delete_session(path) is False
    save_session(path, "first")
    save_session(path, "second")
    assert load_session(path) == "second"
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "version": 1,
        "cookies": {"session_id": "second"},
    }
    assert delete_session(path) is True
    assert load_session(path) is None


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_session_is_readable_only_by_its_owner(tmp_path):
    shared = tmp_path / "shared"
    shared.mkdir()
    shared.chmod(0o755)
    existing = shared / "session.json"
    existing.write_text("old", encoding="utf-8")
    existing.chmod(0o644)
    created = tmp_path / "created" / "session.json"

    save_session(existing, "value")
    save_session(created, "value")

    assert existing.stat().st_mode & 0o777 == 0o600
    assert created.stat().st_mode & 0o777 == 0o600
    assert created.parent.stat().st_mode & 0o777 == 0o700
    assert shared.stat().st_mode & 0o777 == 0o755


def test_failed_save_keeps_the_old_session_and_no_leftovers(
    monkeypatch, tmp_path
):
    path = tmp_path / "session.json"
    save_session(path, "old")

    def fail(source, target):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError, match="disk full"):
        save_session(path, "new")

    assert load_session(path) == "old"
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize(
    "content",
    [
        LEAK_SENTINEL,
        json.dumps([LEAK_SENTINEL]),
        json.dumps({"version": 2, "cookies": {"session_id": LEAK_SENTINEL}}),
        json.dumps({"version": 1, "cookies": LEAK_SENTINEL}),
        json.dumps({"version": 1, "cookies": {"other": LEAK_SENTINEL}}),
        json.dumps({"version": 1, "cookies": {"session_id": ""}}),
        json.dumps({"version": 1, "cookies": {"session_id": [LEAK_SENTINEL]}}),
    ],
)
def test_unusable_session_gives_fixed_advice(tmp_path, content):
    path = tmp_path / "session.json"
    path.write_text(content, encoding="utf-8")

    with pytest.raises(PiazzaAuthenticationError, match="ask-piazza login") as error:
        load_session(path)

    assert_sensitive_value_absent(error.value, LEAK_SENTINEL)
