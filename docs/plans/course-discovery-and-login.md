# Course discovery and login

## Problem

Setup requires cloning the repository, finding course IDs in URLs and keeping a
plaintext password in a file. Students whose school uses single sign-on (SSO) may
have no Piazza password at all. When a session expires, the server does not log in
again.

## Technical Plan

- Find the account's courses automatically. `PIAZZA_COURSES` becomes an optional
  restriction.
- Add `ask-piazza login`, which saves session cookies, never a password.
- Detect an expired session, log in again once, and otherwise say what to run.

After this, setup is `uvx ask-piazza login` plus one client registration.
(`uvx` works once the package is on PyPI; before that use `uv run ask-piazza`.)

### Baseline

- `src/ask_piazza/__init__.py`: `main()` runs the stdio server. It sets
  `FASTMCP_ENV_FILE` before anything imports FastMCP; keep that first. The console
  command `ask-piazza` calls `ask_piazza:main`.
- `config/piazza.py`: `get_piazza_config()` returns a frozen `PiazzaConfig(email,
  password, courses, request_timeout_seconds=10.0)`. All three `PIAZZA_*` values
  are required. `courses` maps ID to display name. Errors are `PiazzaConfigError`,
  whose text is shown to the client, so it must never contain a value.
- `services/piazza/factory.py`: builds one service lazily, on the first tool call.
- `services/piazza/client.py`: `PiazzaClient._run_sync(operation)` logs in when
  needed and makes up to two attempts. It logs in again only for `piazza-api`'s
  `AuthenticationError` and `NotAuthenticatedError`. The library reports most
  failures, including an expired session, as `RequestError`, which today becomes
  "Unable to load Piazza data". Invalid JSON drops the session and raises.
- `services/piazza/service.py`: `_validate_course(course_id)` is synchronous and
  accepts only IDs in `config.courses`. `_cached(key, loader)` keeps a response for
  60 seconds and serves it as stale when a refresh fails.

## Alternatives

- **System keychain through `keyring`:** rejected for now. It adds a dependency,
  fails on headless Linux, and still needs a file fallback. A cookie file readable
  only by its owner is one path that works everywhere.
- **Read cookies out of the user's browsers:** rejected. It decrypts browser
  storage, triggers security prompts, and is what credential stealers do.
- **A local login web page:** rejected. A terminal prompt does the same with no
  server to secure.
- **Accept course names instead of IDs in tools:** rejected. Names are ambiguous
  across terms, and `list-piazza-courses` already supplies IDs.

## Detailed Implementation

### Configuration

`PiazzaConfig` becomes:

| Field | Meaning |
| --- | --- |
| `email: str \| None`, `password: str \| None` | Both set or both `None`. Use `field(repr=False)` on `password`. |
| `courses: Mapping[str, str] \| None` | Allowlist, or `None` when `PIAZZA_COURSES` is unset or blank |
| `session_file: Path` | See below |
| `request_timeout_seconds: float = 10.0` | unchanged |

- Exactly one of email and password set: raise `PiazzaConfigError("Set both
  PIAZZA_EMAIL and PIAZZA_PASSWORD, or neither")`.
- A set `PIAZZA_COURSES` keeps all current validation. `{}` is still an error.
- Missing credentials are no longer a configuration error; the client reports them.
- `session_file` is `PIAZZA_SESSION_FILE` if set (expand `~`). Otherwise it is
  `%APPDATA%\ask-piazza\session.json` on Windows, and
  `$XDG_CONFIG_HOME/ask-piazza/session.json` elsewhere, with `~/.config` as the
  default for `XDG_CONFIG_HOME`.

### Session file

New module `src/ask_piazza/services/piazza/session.py`:

- `save_session(path, cookies)`: create the parent folder with mode 700. Write
  `{"version": 1, "cookies": {name: value}}` to a temporary file in that folder,
  created with mode 600, then `os.replace` it over the target. On Windows the
  user's profile permissions apply.
- `load_session(path) -> dict[str, str] | None`: `None` if the file is missing.
  Unreadable, malformed, wrong-version or without a non-empty string `session_id`:
  raise `PiazzaAuthenticationError("The saved Piazza session is unusable. Run
  ask-piazza login")`.
- `delete_session(path) -> bool`: true if a file was removed.

`PiazzaAuthenticationError` currently lives in `client.py`. Move it and its base
`PiazzaClientError` to `services/piazza/errors.py`, and keep importing both in
`client.py` so existing imports work.

### Logging in

`PiazzaClient._authenticate()` chooses in this order:

1. Email and password in the configuration: password login, as today. Do not write
   the session file.
2. A saved session: create the RPC object with the timeout session as today, then
   call `rpc.set_cookies(cookies)`. Read the file on every authentication, so a
   login made while the server runs is picked up without a restart.
3. Neither: raise `PiazzaAuthenticationError("Not logged in to Piazza. Run
   ask-piazza login in a terminal, then try again")`.

### Expired sessions

Replace the error handling in `_run_sync` with at most two attempts:

| Failure during the operation | Action |
| --- | --- |
| `requests.Timeout` | raise `PiazzaTimeoutError`, as today |
| `AuthenticationError`, `NotAuthenticatedError` | drop the session; try again |
| `RequestError`, or `ValueError` including invalid JSON | probe the session |
| other `requests.RequestException` | raise "Unable to reach Piazza", as today |
| any `PiazzaClientError` | re-raise unchanged |
| anything else | raise "Unable to load Piazza data", as today |

`requests`' JSON error is both a `RequestException` and a `ValueError`, so check
`ValueError` before `RequestException`, and `Timeout` before both.

**Probe:** call `piazza.get_user_status()` once.

- Returns a dictionary with an `id`: the session works, so the request itself
  failed. Raise `PiazzaResponseError("Piazza returned an invalid response")` for a
  `ValueError`, or `PiazzaClientError("Piazza rejected the request")` for a
  `RequestError`. Do not retry.
- Raises a timeout or connection error: raise the matching error above.
- Anything else: the session expired. Drop it and try again.

If the second attempt also ends in an authentication failure or an expired session,
raise `PiazzaAuthenticationError`. The message is "Unable to authenticate with
Piazza" for password login, and "Your Piazza session expired. Run ask-piazza login
in a terminal, then try again" for a saved session.

`tests/services/piazza/test_piazza_client.py::test_client_discards_session_after_invalid_json`
encodes the old behavior; rewrite it to this table.

### Discovering courses

`PiazzaClient.list_courses()` stops using the library's `get_user_classes()`, which
drops useful fields. It calls `get_user_status()` and returns one dictionary per
dictionary in its `networks` list:

| Key | Source |
| --- | --- |
| `nid` | `id` |
| `name`, `term`, `status`, `folders` | same name |
| `num` | `course_number` |
| `is_ta` | whether the status `id` is in `prof_hash` when that is a dict or list, else `None` |

A status that is not a dictionary, or without a `networks` list, raises
`PiazzaResponseError("Piazza returned an invalid course list")`.

Normalized courses gain two fields, also added to the model, schema and `required`:

- `is_active: bool | null`: true for status `active`, false for another non-empty
  string, null if missing.
- `folders`: up to 200 names of at most 100 characters; `[]` if missing.

`name` is the allowlist name if there is one, else Piazza's name, else the course
number, else the course ID.

In the service, a private `_course_directory()` loads and caches all permitted
courses under the existing cache key `courses`. Permitted means in the allowlist
and enrolled, or just enrolled when there is no allowlist.

`list-piazza-courses` gains the input `include_inactive: bool = false`.

- With an allowlist, return every permitted course, whatever its status.
- Without one, leave out courses whose `is_active` is false unless
  `include_inactive` is true. Null counts as active.
- Keep sorting by name. If nothing remains, raise `PiazzaClientError`: "No
  configured Piazza courses are accessible" with an allowlist, "No active Piazza
  courses found; try include_inactive" without one.

### Checking course access

Replace `_validate_course` with `async _require_course(course_id)`:

1. Not a string, over 200 characters, or not matching `^[A-Za-z0-9_-]+$`: raise
   `PiazzaValidationError("course_id is not a valid course ID")`.
2. With an allowlist: reject IDs not in it with today's message, "course_id is not
   a configured Piazza course". Make no request.
3. Without one: look it up in `_course_directory()`. If missing, raise
   `PiazzaValidationError("course_id is not one of your Piazza courses")`. Inactive
   courses are allowed.

In each tool method, validate all other arguments before step 3, so bad input never
causes a request.

### Command line

`main()` parses arguments with `argparse`, importing the server only when needed:

| Command | Behavior |
| --- | --- |
| `ask-piazza` | Run the server, exactly as today |
| `ask-piazza login` | Ask for email with `input` and password with `getpass`, log in, verify, save |
| `ask-piazza login --cookie` | Ask for the `session_id` cookie with `getpass`, verify, save. For SSO accounts. |
| `ask-piazza logout` | Delete the session file; print whether there was one |
| `ask-piazza --version` | Print the installed package version |

- Put the commands in `src/ask_piazza/cli.py`.
- Commands ignore `PIAZZA_EMAIL` and `PIAZZA_PASSWORD`, except that `login` prints a
  note when both are set, because the server will prefer them.
- Verify by calling `get_user_status()` and requiring an `id`. Save only after that.
- On success print the number of courses found and the session file path. Print no
  name, email or course.
- On failure print one fixed sentence to stderr and exit 1: "Piazza did not accept
  those details" or "Unable to reach Piazza". Never print the library's exception:
  it can contain the full login page.
- If stdin is not a terminal, exit 1 with "Run this command in a terminal". Never
  accept a password or cookie as an argument, because shells record them.

### Documentation

- `AGENTS.md`: change "configured-course allowlist" under "Secrets and External
  Data" to "enrolled-course check, the optional `PIAZZA_COURSES` allowlist". Add the
  session file to the list of things never to read or print.
- README quick start: log in, register, ask. Move `.env` and `PIAZZA_COURSES` to an
  "Advanced configuration" section. Explain how to copy the `session_id` cookie from
  browser developer tools, and that this cookie grants access to the account.
- `.env.example`: mark all three values optional. Update `list-piazza-courses` in
  `tests/fixtures/mcp_tool_catalog.json`.

### Tests

- Configuration: nothing set is valid; one credential alone is rejected; platform
  paths; `repr(config)` does not contain a password sentinel.
- Session file: round trip; mode 600 (skip on Windows); malformed files give the
  fixed error without file contents; a failed write leaves the old file intact.
- Client: each row of the failure table; exactly two attempts; a session file
  replaced between attempts is used on the second.
- Service: with an allowlist a foreign ID makes no request; without one, a foreign
  ID makes only the course request; invalid `limit` makes none.
- Command line: a failed login with a sentinel in the library exception prints no
  sentinel and writes no file; a successful login file has no email or password.
- Stdio: with nothing configured, `tools/list` works and a tool call returns the
  "Not logged in" message. Give the test server a session path in its temporary
  folder, so tests can never read a real session.
- Importing the server still needs no configuration and reads no session file.

### Done when

The checks in `AGENTS.md` pass, and with an empty environment and a fake Piazza,
login followed by `list-piazza-courses` works without `PIAZZA_COURSES`.
