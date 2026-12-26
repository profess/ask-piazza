# Reference

## Managing your login

| Command | What it does |
| --- | --- |
| `uvx ask-piazza login` | Log in with an email and password |
| `uvx ask-piazza login --cookie` | Log in with a `session_id` cookie |
| `uvx ask-piazza logout` | Delete the saved session |
| `uvx ask-piazza --version` | Print the installed version |

The session is saved in `~/.config/ask-piazza/session.json`, or
`%APPDATA%\ask-piazza\session.json` on Windows. On macOS and Linux only your user
account can read the file.

A running server keeps its session until that session expires. After you switch
accounts or log out, restart the MCP client. `logout` deletes the saved file but
does not end the session on Piazza's side.

### Log in with a browser cookie

Use this if your school uses single sign-on (SSO) and you have no Piazza password.

1. Log in to [piazza.com](https://piazza.com) in your browser.
2. Open the browser's developer tools and find the cookies for `https://piazza.com`,
   under **Application** in Chrome or Edge and **Storage** in Firefox or Safari.
3. Copy the value of the cookie named `session_id`.
4. Run `uvx ask-piazza login --cookie` and paste the value.

The session cookie gives access to your Piazza account. Treat it like a password: never
share it, commit it, or paste it into a prompt. See the
[security policy](../SECURITY.md).

## Advanced configuration

Every setting is optional. Set them in your MCP client's environment settings for this
server. In a repository checkout you can instead copy `.env.example` to `.env` and run
`chmod 600 .env`.

| Variable | Purpose |
| --- | --- |
| `PIAZZA_COURSES` | Limit the server to these courses. A JSON object that maps each course ID to the name you want to see, such as `{"abc123":"CMSC 132"}`. |
| `PIAZZA_EMAIL`, `PIAZZA_PASSWORD` | Log in with these instead of the saved session. Set both or neither. This keeps your password in plain text, so prefer `ask-piazza login`. |
| `PIAZZA_SESSION_FILE` | Save the session somewhere else. |

A course ID is the part after `/class/` in the course's URL. For example, the ID
in `https://piazza.com/class/abc123` is `abc123`.

If you change `PIAZZA_SESSION_FILE` or `XDG_CONFIG_HOME`, use an absolute path and
set the same value for the MCP client, so that the server finds the file that
`login` saved.

Process environment variables take precedence over values in `.env`. The
checkout-local `.env` is loaded only when a command or tool needs it. An installed
wheel outside this checkout does not read it, so use the process environment.

Keep `.env` private. Never commit it, paste its values into prompts, or include
credentials, cookies, course IDs, or post contents in logs.

## Tool details

All course-scoped tools accept only courses you are enrolled in. If you set
`PIAZZA_COURSES`, they accept only the courses listed there.

Important behavior:

- `list-piazza-courses` leaves out inactive courses unless `include_inactive` is
  true. With `PIAZZA_COURSES` set, it returns every listed course you can access,
  active or not.
- Start `list-piazza-posts` at offset 0. Request another page only when the
  previous response reports `truncated: true`.
- Filter choices are `updated` (Piazza's "updated" filter), `unread` (posts you
  have not read), `unanswered` (questions without an answer), `following`, and
  `folder`. Multiple filters use AND semantics.
- `resolved` means a question has an answer. Open follow-ups are counted
  separately in `unresolved_followup_count`.
- Summaries also report `has_instructor_answer`, `has_student_answer`,
  `instructor_endorsed`, `is_unread`, and `is_pinned`. Threads report
  `instructor_endorsed` and `is_pinned`. Each answer and reply reports
  `instructor_endorsed`, and each follow-up reports `resolved`.
- `null` in any of these fields means Piazza did not say. It does not mean no.
- In a summary, `instructor_endorsed` covers the question or one of its answers.
  In a thread, it covers only the item it appears on, so the two can differ.
- Piazza permits only one filter per upstream request. Combined filters use up
  to three sequential requests and intersect post numbers locally, so the
  result is not an atomic snapshot.
- Filtered feeds are not paginated. The server scans at most 500 entries from
  each feed and returns at most 25 summaries.
- The cross-course tools ask Piazza for one course at a time, at least half a
  second apart. If one course fails, the others are still returned and that
  course is marked `failed`. With more than 10 active courses, pass `course_ids`.
- `list-piazza-recent-activity` checks up to 100 posts per course.
  `coverage_complete: false` means older activity may be missing.
- `get-piazza-posts` stops opening threads once it has about 100,000 characters.
  The rest are listed in `omitted_post_numbers` and are not opened.
- Post history is available only when Piazza includes it in the post response.
  A revision's `sequence` is its position in the current response, not a
  stable Piazza revision ID.

- Bodies are Markdown-style text. Images appear as `[image]` links and are not loaded or
  downloaded.
- Returned text is bounded and labeled as untrusted user-generated content. Large
  threads and result sets may be truncated.
- Post revisions leave out author, editor and audit details.
- Responses are cached in memory for 60 seconds. After a refresh failure, the server may
  return cached data marked as stale. It never does this when you need to log in again.

## Compatibility

- Python 3.10 through 3.14. `uvx` downloads a suitable Python if you have none.
- Any MCP client that can launch a local server over standard input and output.
- Built on FastMCP 4 and the MCP Python SDK v2, which are installed automatically.
- `FASTMCP_*` settings in `.env` are ignored. Do not set `FASTMCP_LOG_LEVEL=DEBUG`,
  because it logs tool arguments such as course IDs and search queries.
