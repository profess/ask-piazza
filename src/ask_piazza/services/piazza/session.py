"""Store the Piazza session cookie in a file only its owner can read."""

import json
import os
from pathlib import Path
import tempfile

from .errors import PiazzaAuthenticationError


_FORMAT_VERSION = 1
_UNUSABLE_MESSAGE = (
    "The saved Piazza session is unusable. Run ask-piazza login"
)


def save_session(path: Path, session_id: str) -> None:
    """Replace the saved session, leaving the old one intact on failure."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    content = json.dumps(
        {"version": _FORMAT_VERSION, "cookies": {"session_id": session_id}}
    )
    # mkstemp creates the file with mode 600.
    descriptor, temporary = tempfile.mkstemp(
        dir=path.parent,
        prefix=f".{path.name}.",
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as file:
            file.write(content)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def load_session(path: Path) -> str | None:
    """Return the saved session ID, or ``None`` when nothing is saved."""
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        raise PiazzaAuthenticationError(_UNUSABLE_MESSAGE) from None

    if isinstance(saved, dict) and saved.get("version") == _FORMAT_VERSION:
        cookies = saved.get("cookies")
        session_id = (
            cookies.get("session_id") if isinstance(cookies, dict) else None
        )
        if isinstance(session_id, str) and session_id:
            return session_id
    raise PiazzaAuthenticationError(_UNUSABLE_MESSAGE)


def delete_session(path: Path) -> bool:
    """Delete the saved session and report whether there was one."""
    try:
        path.unlink()
    except FileNotFoundError:
        return False
    return True
