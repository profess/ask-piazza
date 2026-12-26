import asyncio
import json

import pytest
import requests
from requests.cookies import RequestsCookieJar

from piazza_api.exceptions import AuthenticationError, RequestError

import ask_piazza
import ask_piazza.cli as cli
from ask_piazza.config import get_piazza_config
import ask_piazza.services.piazza.client as client_module
from ask_piazza.services.piazza import (
    PiazzaClient,
    PiazzaNormalizer,
    PiazzaService,
)
from ask_piazza.services.piazza.session import load_session, save_session
from tests.support import (
    LEAK_SENTINEL,
    assert_sensitive_value_absent,
    run_python_in_clean_process,
)


EMAIL = "student@example.edu"
PASSWORD = " private password "
STATUS = {
    "id": "me",
    "name": LEAK_SENTINEL,
    "networks": [{"status": "active"}, {"status": "inactive"}, "malformed"],
}


class FakeRPC:
    def __init__(self):
        self.session = requests.Session()
        self.session.cookies = RequestsCookieJar()
        self.calls = []
        self.login_error = None
        self.status = STATUS

    def user_login(self, email, password):
        self.calls.append(("login", email, password))
        if self.login_error is not None:
            raise self.login_error
        self.session.cookies.set("tracking", EMAIL, domain="piazza.com")
        self.session.cookies.set("session_id", "from-login", domain="piazza.com")

    def set_cookies(self, cookies):
        self.calls.append(("cookies", cookies))

    def get_user_status(self):
        self.calls.append(("status",))
        if isinstance(self.status, Exception):
            raise self.status
        return self.status


@pytest.fixture
def terminal(monkeypatch, tmp_path):
    """Answer prompts from a script and connect to a fake Piazza."""
    rpc = FakeRPC()
    rpc.path = tmp_path / "session.json"
    rpc.answers = [EMAIL, PASSWORD]

    def answer(prompt):
        value = rpc.answers.pop(0)
        if isinstance(value, BaseException):
            raise value
        return value

    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", answer)
    monkeypatch.setattr(cli, "getpass", answer)
    monkeypatch.setattr(cli, "create_rpc", lambda timeout: rpc)
    return rpc


def test_password_login_saves_only_the_session_cookie(terminal, capsys):
    terminal.answers = [f" {EMAIL} ", PASSWORD]

    assert ask_piazza.main(["login"]) == 0

    output = capsys.readouterr()
    assert terminal.calls == [("login", EMAIL, PASSWORD), ("status",)]
    assert json.loads(terminal.path.read_text(encoding="utf-8")) == {
        "version": 1,
        "cookies": {"session_id": "from-login"},
    }
    assert "Found 2 enrolled courses" in output.out
    assert str(terminal.path) in output.out
    for private in (EMAIL, PASSWORD, "from-login", LEAK_SENTINEL):
        assert_sensitive_value_absent(output.out + output.err, private)


def test_login_accepts_a_cookie_held_by_two_domains(terminal):
    terminal.session.cookies.set("session_id", "older", domain="a.piazza.com")

    assert ask_piazza.main(["login"]) == 0
    assert load_session(terminal.path) in {"from-login", "older"}


def test_cookie_login_saves_the_typed_value(terminal):
    terminal.answers = [" typed-cookie\n"]

    assert ask_piazza.main(["login", "--cookie"]) == 0
    assert terminal.calls == [
        ("cookies", {"session_id": "typed-cookie"}),
        ("status",),
    ]
    assert load_session(terminal.path) == "typed-cookie"


@pytest.mark.parametrize(
    ("login_error", "status", "message"),
    [
        (AuthenticationError(LEAK_SENTINEL), STATUS, "did not accept"),
        (IndexError(LEAK_SENTINEL), STATUS, "did not accept"),
        (None, RequestError(LEAK_SENTINEL), "did not accept"),
        (
            None,
            requests.exceptions.JSONDecodeError(LEAK_SENTINEL, "", 0),
            "did not accept",
        ),
        (None, {"networks": []}, "did not accept"),
        (None, LEAK_SENTINEL, "did not accept"),
        (requests.ConnectionError(LEAK_SENTINEL), STATUS, "Unable to reach"),
        (None, requests.Timeout(LEAK_SENTINEL), "Unable to reach"),
    ],
)
def test_failed_login_keeps_the_old_session_and_hides_details(
    terminal, capsys, login_error, status, message
):
    save_session(terminal.path, "old")
    terminal.login_error = login_error
    terminal.status = status

    assert ask_piazza.main(["login"]) == 1

    output = capsys.readouterr()
    assert output.err.startswith(message) or message in output.err
    assert len(output.err.splitlines()) == 1
    assert load_session(terminal.path) == "old"
    assert_sensitive_value_absent(output.out + output.err, LEAK_SENTINEL)


@pytest.mark.parametrize(
    ("arguments", "answers"),
    [
        (["login"], [" ", PASSWORD]),
        (["login"], [EMAIL, ""]),
        (["login", "--cookie"], [" "]),
    ],
)
def test_blank_answers_are_rejected_without_a_request(
    terminal, capsys, arguments, answers
):
    terminal.answers = answers

    assert ask_piazza.main(arguments) == 1
    assert "did not accept" in capsys.readouterr().err
    assert terminal.calls == []


@pytest.mark.parametrize("interruption", [KeyboardInterrupt(), EOFError()])
def test_cancelled_login_saves_nothing(terminal, capsys, interruption):
    terminal.answers = [EMAIL, interruption]

    assert ask_piazza.main(["login"]) == 1
    assert capsys.readouterr().err == "Cancelled\n"
    assert not terminal.path.exists()


def test_login_reports_a_session_file_it_cannot_write(
    terminal, monkeypatch, tmp_path, capsys
):
    blocker = tmp_path / "file"
    blocker.write_text("", encoding="utf-8")
    monkeypatch.setenv("PIAZZA_SESSION_FILE", str(blocker / "session.json"))

    assert ask_piazza.main(["login"]) == 1
    assert capsys.readouterr().err == "Unable to save the Piazza session file\n"


def test_login_works_with_broken_settings_and_warns_about_overrides(
    terminal, monkeypatch, capsys
):
    monkeypatch.setenv("PIAZZA_COURSES", "not json")
    monkeypatch.setenv("PIAZZA_EMAIL", EMAIL)
    monkeypatch.setenv("PIAZZA_PASSWORD", PASSWORD)

    assert ask_piazza.main(["login"]) == 0
    assert "server will use them instead" in capsys.readouterr().out


def test_login_requires_a_terminal(terminal, monkeypatch, capsys):
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: False, raising=False)

    assert ask_piazza.main(["login"]) == 1
    assert capsys.readouterr().err == "Run this command in a terminal\n"
    assert terminal.calls == []


def test_logout_deletes_the_session_and_can_be_repeated(tmp_path, capsys):
    path = tmp_path / "session.json"
    save_session(path, "old")

    assert ask_piazza.main(["logout"]) == 0
    assert not path.exists()
    assert ask_piazza.main(["logout"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "Logged out.",
        "There was no saved Piazza session.",
    ]


def test_logout_reports_a_file_it_cannot_delete(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("PIAZZA_SESSION_FILE", str(tmp_path))

    assert ask_piazza.main(["logout"]) == 1
    assert capsys.readouterr().err == "Unable to delete the Piazza session file\n"


def test_version_does_not_start_the_server(tmp_path):
    result = run_python_in_clean_process(
        "import sys, ask_piazza\n"
        "code = ask_piazza.main(['--version'])\n"
        "print(code, 'fastmcp' in sys.modules)",
        cwd=tmp_path,
    )

    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert lines[0].startswith("ask-piazza ")
    assert lines[1] == "0 False"


def test_login_is_all_the_server_needs_to_list_courses(terminal, monkeypatch):
    terminal.status = {"id": "me", "networks": [{"id": "abc123", "name": "Algebra"}]}
    monkeypatch.setattr(client_module, "create_rpc", lambda timeout: terminal)

    assert ask_piazza.main(["login"]) == 0
    config = get_piazza_config()
    service = PiazzaService(config, PiazzaClient(config), PiazzaNormalizer())
    result = asyncio.run(service.list_courses())

    assert [course["name"] for course in result["courses"]] == ["Algebra"]
    assert ("cookies", {"session_id": "from-login"}) in terminal.calls
