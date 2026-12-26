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
| `email: str \| None`, `password: str \| None` | Both set or both `None`. Use `field(repr=False)` on both. |
| `courses: Mapping[str, str] \| None` | Allowlist, or `None` when `PIAZZA_COURSES` is unset or blank |
| `session_file: Path` | See below |
| `request_timeout_seconds: float = 10.0` | unchanged |

- Exactly one of email and password set: raise `PiazzaConfigError("Set both
  PIAZZA_EMAIL and PIAZZA_PASSWORD, or neither")`.
- A set `PIAZZA_COURSES` keeps all current validation. `{}` is still an error.
- Missing credentials are no longer a configuration error; the client reports them.
- `session_file` is `PIAZZA_SESSION_FILE` if set (expand `~`). Otherwise it is
  `%APPDATA%\ask-piazza\session.json` on Windows, with `~\AppData\Roaming` if
  `APPDATA` is unset, and `$XDG_CONFIG_HOME/ask-piazza/session.json` elsewhere, with
  `~/.config` as the default for `XDG_CONFIG_HOME`.
- Blank values of any of these variables count as unset.
- Put the path logic in `get_session_file()` in `config/piazza.py`, which loads the
  project `.env` first, as `get_piazza_config()` does. Both the configuration and the
  command line use it, so they always agree.

### Session file

New module `src/ask_piazza/services/piazza/session.py`:

- `save_session(path, session_id)`: create the parent folder with mode 700 if it is
  missing; never change an existing folder's mode. Write
  `{"version": 1, "cookies": {"session_id": value}}` to a temporary file in that
  folder, created with mode 600, then `os.replace` it over the target. Delete the
  temporary file if anything fails. On Windows the user's profile permissions apply.
  `session_id` is the only cookie ever saved.
- `load_session(path) -> str | None`: the `session_id`, or `None` if the file is missing.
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
   call `rpc.set_cookies({"session_id": value})`. Read the file on every authentication, so a
   login made while the server runs is picked up without a restart.
3. Neither: raise `PiazzaAuthenticationError("Not logged in to Piazza. Run
   ask-piazza login in a terminal, then try again")`.

### Expired sessions

An attempt is authentication, if there is no session yet, followed by the operation.
Make at most two attempts. "Drop the session" means the next attempt authenticates
again.

**Failures while authenticating** end the call at once, on either attempt:

| Failure | Raise |
| --- | --- |
| Missing or unusable session file | its own `PiazzaAuthenticationError`, unchanged |
| `requests.Timeout` | `PiazzaTimeoutError`, as today |
| Another `requests.RequestException` that is not a `ValueError` | "Unable to reach Piazza", as today |
| Anything else, including a rejected password | `PiazzaAuthenticationError("Unable to authenticate with Piazza")` |

So a wrong password is sent only once per call, which avoids locking the account.

**Failures during the operation**, checked in this order:

| Failure | Action |
| --- | --- |
| any `PiazzaClientError` | re-raise unchanged |
| `requests.Timeout` | raise `PiazzaTimeoutError`, as today |
| `AuthenticationError`, `NotAuthenticatedError`, `requests.cookies.CookieConflictError`, or an expired status (see "Discovering courses") | the session expired |
| `RequestError`, or `ValueError` including invalid JSON | probe the session |
| other `requests.RequestException` | raise "Unable to reach Piazza", as today |
| anything else | raise "Unable to load Piazza data", as today |

`requests`' JSON error is both a `RequestException` and a `ValueError`; this order
treats it as invalid JSON.

**Probe:** call `piazza.get_user_status()` once.

- Returns a dictionary with a truthy `id`: the session works, so the request itself
  failed. Raise `PiazzaResponseError("Piazza returned an invalid response")` for a
  `ValueError`, or `PiazzaClientError("Piazza rejected the request")` for a
  `RequestError`. Keep the session and do not retry.
- Raises `requests.Timeout`, or another `RequestException` that is not a `ValueError`:
  raise the matching error above.
- Anything else: the session expired.

**When the session expired:** drop it. On the first attempt, try again. On the second,
raise `PiazzaAuthenticationError`: "Unable to authenticate with Piazza" for password
login, or "Your Piazza session expired. Run ask-piazza login in a terminal, then try
again" for a saved session.

**Stale data:** `_cached` must re-raise `PiazzaAuthenticationError` instead of serving
stale data, because the user has to act. Other client errors still serve stale data.

`test_client_limits_failed_authentication_to_two_attempts` in
`tests/services/piazza/test_piazza_client.py` now expects one attempt. In the same
file, `test_client_discards_session_after_invalid_json` encodes the old behavior;
rewrite it to these tables.

### Discovering courses

`PiazzaClient.list_courses()` stops using the library's `get_user_classes()`, which
drops useful fields. It calls `get_user_status()` and returns one dictionary per
dictionary in its `networks` list:

| Key | Source |
| --- | --- |
| `nid` | `id` |
| `name`, `term`, `status`, `folders` | same name |
| `num` | `course_number` |
| `is_ta` | whether the status `id` is in this course's `prof_hash` when that is a dict or list, else `None` |

A status that is not a dictionary, or has no truthy `id`, is an expired session: handle
it as described above. A status with an `id` but no `networks` list raises
`PiazzaResponseError("Piazza returned an invalid course list")`.

Normalized courses gain two fields, also added to the model, schema and `required`:

Skip a course whose `id` is not text or does not fully match `[A-Za-z0-9_-]{1,200}`.

- `is_active: bool | null`: true for status `active`, false for another non-empty
  string, otherwise null.
- `folders`: the first 200 usable names in Piazza's order; `[]` if missing. Skip
  entries that are not text, are blank or are over 100 characters. Never shorten a name, because
  a shortened name would not work as a folder filter.

`name` is the allowlist name if there is one, else Piazza's name, else the course
number, else the course ID.

In the service, a private `_course_directory()` loads and caches all permitted
courses under the existing cache key `courses`. Permitted means in the allowlist
and enrolled, or just enrolled when there is no allowlist. It may be empty: only
`list-piazza-courses` turns an empty result into an error.

`list-piazza-courses` gains the input `include_inactive: bool = false`.

- With an allowlist, return every permitted course, whatever its status.
- Without one, leave out courses whose `is_active` is false unless
  `include_inactive` is true. Null counts as active.
- Keep sorting by name. If nothing remains, raise `PiazzaClientError`: "No
  configured Piazza courses are accessible" with an allowlist, "No active Piazza
  courses found; try include_inactive" without one, or "No Piazza courses found" if
  `include_inactive` was already true.

### Checking course access

Replace `_validate_course` with `async _require_course(course_id)`:

1. Not a string, over 200 characters, or not fully matching `[A-Za-z0-9_-]+`: raise
   `PiazzaValidationError("course_id is not a valid course ID")`.
2. With an allowlist: reject IDs not in it with today's message, "course_id is not
   a configured Piazza course". Make no request.
3. Without one: look it up in `_course_directory()`. If missing, raise
   `PiazzaValidationError("course_id is not one of your Piazza courses")`. Inactive
   courses are allowed.

In each tool method, validate all other arguments first, then call `_require_course`,
so bad input never causes a request and its error wins over a course error.

### Command line

`main()` parses arguments with `argparse`, importing the server only when needed:

| Command | Behavior |
| --- | --- |
| `ask-piazza` | Run the server, exactly as today |
| `ask-piazza login` | Ask for email with `input` and password with `getpass`, log in, verify, save |
| `ask-piazza login --cookie` | Ask for the `session_id` cookie with `getpass`, verify, save. For SSO accounts. |
| `ask-piazza logout` | Delete the session file; print whether there was one |
| `ask-piazza --version` | Print the installed package version |

- Put the commands in `src/ask_piazza/cli.py`. Use the same timeout session as the
  server, with the default timeout. Usage errors keep `argparse`'s behavior.
- Commands use only `get_session_file()`. They never validate or need `PIAZZA_COURSES`
  or the credentials, so a mistake there cannot block login or logout. `login` prints
  a note when both `PIAZZA_EMAIL` and `PIAZZA_PASSWORD` are set after loading `.env`,
  because the server will prefer them.
- Strip whitespace from the email and the cookie, never from the password. An empty
  answer counts as rejected details, with no request.
- Verify by calling `get_user_status()` and requiring a truthy `id`. Save only after
  that. For `--cookie`, save the value typed. For a password login, save the last
  non-empty `session_id` found when iterating the RPC session's cookie jar after
  verification; if there is none, the login
  failed. Go through the jar's cookies directly, because looking one up by name
  raises an error when two domains hold the same name.
- On success print the number of enrolled courses and the session file path. Count the
  dictionaries in `networks`, whatever their status and ignoring the allowlist; no list
  counts as 0. Print no name, email or course.
- Every failure prints one fixed sentence to stderr and exits 1, with no traceback:

  | Failure | Sentence |
  | --- | --- |
  | `requests.Timeout`, or another `RequestException` that is not a `ValueError` | Unable to reach Piazza |
  | Any other login or verification failure | Piazza did not accept those details |
  | `OSError` while saving | Unable to save the Piazza session file |
  | `OSError` while deleting | Unable to delete the Piazza session file |
  | Ctrl-C at any point, or end of input at a prompt | Cancelled |
  | `login` when stdin is not a terminal | Run this command in a terminal |

  `requests` errors are also `OSError`s, so handle login and saving separately. Never
  print the library's exception: it can contain the full login page.
- `logout` and `--version` work without a terminal. `logout` exits 0 whether or not
  there was a file. `--version` prints `ask-piazza 0.1.0`.
- Never accept a password or cookie as an argument, because shells record them.

### Documentation

- `AGENTS.md`: change "configured-course allowlist" under "Secrets and External
  Data" to "enrolled-course check, the optional `PIAZZA_COURSES` allowlist". Add the
  session file to the list of things never to read or print.
- README quick start: log in, register, ask. Move `.env` and `PIAZZA_COURSES` to an
  "Advanced configuration" section. Explain how to copy the `session_id` cookie from
  browser developer tools, and that this cookie grants access to the account. Say that a
  running server keeps its session until it expires, so restart the client after
  switching accounts or logging out, and that a custom `PIAZZA_SESSION_FILE` or
  `XDG_CONFIG_HOME` must be set for the MCP client too, as an absolute path.
- `.env.example`: mark all three values optional. Update `list-piazza-courses` in
  `tests/fixtures/mcp_tool_catalog.json`, and drop "configured" from the other tool
  descriptions, since a course no longer has to be configured.

### Tests

- Configuration: nothing set is valid; one credential alone is rejected; platform
  paths; `repr(config)` does not contain a password sentinel.
- Session file: round trip; no temporary file is left after a failure; mode 600 (skip on Windows); malformed files give the
  fixed error without file contents; a failed write leaves the old file intact.
- Client: each row of both failure tables; at most two attempts; one attempt for a
  rejected password; a session file
  replaced between attempts is used on the second.
- Service: an authentication failure is raised even when stale data exists; with an
  allowlist a foreign ID makes no request; without one, a foreign
  ID makes only the course request; invalid `limit` makes none.
- Command line: a failed login with a sentinel in the library exception prints no
  sentinel and writes no file; a successful login file holds only `session_id`; each row
  of the command failure table; login works with a malformed `PIAZZA_COURSES`.
- Stdio: with nothing configured, `tools/list` works and a tool call returns the
  "Not logged in" message. Give the test server a session path in its temporary
  folder and no `.env`, so tests can never use a real account.
- Importing the server still needs no configuration and reads no session file.

### Done when

The checks in `AGENTS.md` pass, and with an empty environment and a fake Piazza,
login followed by `list-piazza-courses` works without `PIAZZA_COURSES`.
