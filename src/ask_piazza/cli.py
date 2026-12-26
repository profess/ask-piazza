"""Command line for running the server and managing the saved login."""

import argparse
import asyncio
from collections.abc import Callable, Sequence
from getpass import getpass
from importlib.metadata import version
import os
from typing import Any
import sys

import requests

from ask_piazza.config import REQUEST_TIMEOUT_SECONDS, get_session_file
from ask_piazza.services.piazza.client import create_rpc
from ask_piazza.services.piazza.session import delete_session, save_session


class _LoginRejected(Exception):
    """Raised when Piazza did not accept the login details."""


def run(argv: Sequence[str] | None = None) -> int:
    """Run one command and return its exit code."""
    parser = argparse.ArgumentParser(
        prog="ask-piazza",
        description=(
            "Read-only MCP server for Piazza. Without a command, it runs the "
            "server over standard input and output."
        ),
    )
    parser.add_argument(
        "--version",
        action="store_true",
        help="print the version and exit",
    )
    commands = parser.add_subparsers(dest="command")
    login = commands.add_parser("login", help="log in and save the session")
    login.add_argument(
        "--cookie",
        action="store_true",
        help="use a session_id cookie from your browser, for school SSO",
    )
    commands.add_parser("logout", help="delete the saved session")
    arguments = parser.parse_args(argv)

    if arguments.version:
        print(f"ask-piazza {version('ask-piazza')}")
        return 0
    if arguments.command == "login":
        try:
            return _login(arguments.cookie)
        except (KeyboardInterrupt, EOFError):
            return _fail("Cancelled")
    if arguments.command == "logout":
        return _logout()

    # Imported here so that the other commands do not start FastMCP.
    from ask_piazza import server

    asyncio.run(server.main())
    return 0


def _fail(message: str) -> int:
    print(message, file=sys.stderr)
    return 1


def _login(use_cookie: bool) -> int:
    if not sys.stdin.isatty():
        return _fail("Run this command in a terminal")

    path = get_session_file()
    if os.environ.get("PIAZZA_EMAIL", "").strip() and os.environ.get(
        "PIAZZA_PASSWORD"
    ):
        print(
            "Note: PIAZZA_EMAIL and PIAZZA_PASSWORD are set, so the server "
            "will use them instead of this login."
        )

    prompt = _cookie_login if use_cookie else _password_login
    # Library errors can contain the whole login page, so never print them.
    try:
        session_id, course_count = _verified_session(prompt)
    except requests.RequestException as error:
        if isinstance(error, ValueError):
            return _fail("Piazza did not accept those details")
        return _fail("Unable to reach Piazza")
    except EOFError:
        raise
    except Exception:
        return _fail("Piazza did not accept those details")

    try:
        save_session(path, session_id)
    except OSError:
        return _fail("Unable to save the Piazza session file")
    print(f"Logged in. Found {course_count} enrolled courses.")
    print(f"Session saved to {path}")
    return 0


def _verified_session(
    log_in: Callable[[Any], str | None],
) -> tuple[str, int]:
    """Log in, confirm that Piazza accepts it, and count the courses."""
    rpc = create_rpc(REQUEST_TIMEOUT_SECONDS)
    session_id = log_in(rpc)
    status = rpc.get_user_status()
    if not isinstance(status, dict) or not status.get("id"):
        raise _LoginRejected
    session_id = session_id or _session_cookie(rpc)
    if not session_id:
        raise _LoginRejected
    networks = status.get("networks")
    if not isinstance(networks, list):
        networks = []
    return session_id, sum(isinstance(item, dict) for item in networks)


def _password_login(rpc: Any) -> None:
    email = input("Piazza email: ").strip()
    password = getpass("Piazza password: ")
    if not email or not password:
        raise _LoginRejected
    rpc.user_login(email=email, password=password)


def _cookie_login(rpc: Any) -> str:
    session_id = getpass("session_id cookie from piazza.com: ").strip()
    if not session_id:
        raise _LoginRejected
    rpc.set_cookies({"session_id": session_id})
    return session_id


def _session_cookie(rpc: Any) -> str | None:
    """Return the last session cookie in the jar.

    Looking it up by name raises an error if two domains hold the same name.
    """
    found = None
    for cookie in rpc.session.cookies:
        if cookie.name == "session_id" and cookie.value:
            found = cookie.value
    return found


def _logout() -> int:
    try:
        deleted = delete_session(get_session_file())
    except OSError:
        return _fail("Unable to delete the Piazza session file")
    print("Logged out." if deleted else "There was no saved Piazza session.")
    return 0
