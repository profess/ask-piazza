import pytest

import ask_piazza.config.piazza as piazza_config_module
from tests.support import assert_sensitive_value_absent


PIAZZA_ENV_VARS = ("PIAZZA_EMAIL", "PIAZZA_PASSWORD", "PIAZZA_COURSES")


def isolate_config(monkeypatch):
    monkeypatch.setattr(piazza_config_module, "load_project_env", lambda: None)
    for name in PIAZZA_ENV_VARS:
        monkeypatch.delenv(name, raising=False)


def configure(monkeypatch):
    monkeypatch.setenv("PIAZZA_EMAIL", "student@example.edu")
    monkeypatch.setenv("PIAZZA_PASSWORD", "private-password")
    monkeypatch.setenv(
        "PIAZZA_COURSES",
        '{"abc123":"CMSC 132","xyz_789":"CMSC 216"}',
    )


def test_piazza_config_loads_credentials_and_course_allowlist(monkeypatch):
    isolate_config(monkeypatch)
    configure(monkeypatch)

    config = piazza_config_module.get_piazza_config()

    assert config.email == "student@example.edu"
    assert config.password == "private-password"
    assert dict(config.courses) == {
        "abc123": "CMSC 132",
        "xyz_789": "CMSC 216",
    }


def test_piazza_config_needs_no_settings(monkeypatch):
    isolate_config(monkeypatch)
    monkeypatch.setenv("PIAZZA_COURSES", "  ")

    config = piazza_config_module.get_piazza_config()

    assert (config.email, config.password, config.courses) == (None, None, None)


@pytest.mark.parametrize("missing", ["PIAZZA_EMAIL", "PIAZZA_PASSWORD"])
def test_piazza_config_rejects_half_a_login(monkeypatch, missing):
    isolate_config(monkeypatch)
    configure(monkeypatch)
    monkeypatch.setenv(missing, " ")

    with pytest.raises(RuntimeError, match="Set both") as error:
        piazza_config_module.get_piazza_config()

    assert_sensitive_value_absent(error.value, "private-password")


def test_piazza_config_repr_hides_the_login(monkeypatch):
    isolate_config(monkeypatch)
    configure(monkeypatch)

    config = piazza_config_module.get_piazza_config()

    assert_sensitive_value_absent(config, "private-password")
    assert_sensitive_value_absent(config, "student@example.edu")


@pytest.mark.parametrize(
    ("windows", "environment", "expected"),
    [
        (False, {"PIAZZA_SESSION_FILE": "~/s.json"}, "home/s.json"),
        (True, {"PIAZZA_SESSION_FILE": "~/s.json"}, "home/s.json"),
        (False, {}, "home/.config/ask-piazza/session.json"),
        (False, {"XDG_CONFIG_HOME": " "}, "home/.config/ask-piazza/session.json"),
        (False, {"XDG_CONFIG_HOME": "~/xdg"}, "home/xdg/ask-piazza/session.json"),
        (True, {"APPDATA": "~/app"}, "home/app/ask-piazza/session.json"),
        (True, {}, "home/AppData/Roaming/ask-piazza/session.json"),
    ],
)
def test_session_file_location(
    monkeypatch, tmp_path, windows, environment, expected
):
    isolate_config(monkeypatch)
    for name in ("PIAZZA_SESSION_FILE", "XDG_CONFIG_HOME", "APPDATA"):
        monkeypatch.delenv(name, raising=False)
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(tmp_path / "home"))
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(piazza_config_module, "_IS_WINDOWS", windows)

    assert piazza_config_module.get_session_file() == tmp_path / expected
    assert (
        piazza_config_module.get_piazza_config().session_file
        == tmp_path / expected
    )


@pytest.mark.parametrize(
    "value",
    [
        "not-json",
        "[]",
        "{}",
        '{"":"Course"}',
        '{"bad/id":"Course"}',
        '{"abc123":""}',
        '{"abc123":4}',
        '{"abc123":"' + "x" * 201 + '"}',
    ],
)
def test_piazza_config_rejects_invalid_course_maps(monkeypatch, value):
    isolate_config(monkeypatch)
    configure(monkeypatch)
    monkeypatch.setenv("PIAZZA_COURSES", value)

    with pytest.raises(RuntimeError, match="PIAZZA_COURSES"):
        piazza_config_module.get_piazza_config()


def test_piazza_config_rejects_duplicate_course_ids(monkeypatch):
    isolate_config(monkeypatch)
    configure(monkeypatch)
    monkeypatch.setenv(
        "PIAZZA_COURSES",
        '{"abc123":"First","abc123":"Second"}',
    )

    with pytest.raises(RuntimeError, match="duplicate course ID"):
        piazza_config_module.get_piazza_config()
