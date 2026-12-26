# Ask Piazza

<!-- mcp-name: io.github.profess/ask-piazza -->

**Ask your AI assistant about your Piazza courses. Read-only and unofficial.**

![Demo with made-up posts: asked "What did I miss on Piazza?", the assistant lists a moved project deadline, exam details, a homework correction, and two things to do.](https://raw.githubusercontent.com/profess/ask-piazza/main/docs/images/demo.gif)

`ask-piazza` is an MCP server that lets an AI assistant read your Piazza
courses. It can list courses, browse or search posts, retrieve complete threads,
and show sanitized post revisions.

## Quick start

1. Install [`uv`](https://docs.astral.sh/uv/getting-started/installation/) and log in to
   Piazza. This saves a session on your computer, never your password.

   ```bash
   uvx ask-piazza login
   ```

   No Piazza password because your school uses single sign-on?
   [Log in with a browser cookie](https://github.com/profess/ask-piazza/blob/main/docs/reference.md#log-in-with-a-browser-cookie).

2. Add the server to your AI assistant. For Claude Code:

   ```bash
   claude mcp add --scope user ask-piazza -- uvx ask-piazza
   ```

   See the steps for
   [Claude Desktop, Codex, Cursor and VS Code](https://github.com/profess/ask-piazza/blob/main/docs/clients.md).

3. Restart the assistant and ask:

   > What did I miss on Piazza in the last day?

## More things to ask

> Search CMSC 132 for posts about the midterm.

> Which of my courses mentions a deadline extension?

> Open Piazza post 42 in CMSC 132 and summarize the instructor answer.

> Has anyone already asked whether calculators are allowed on the final?

## Tools

| Tool | Required inputs | Options and bounds | Result |
| --- | --- | --- | --- |
| `list-piazza-courses` | None | `include_inactive`: default false | Your courses, whether each is active, and its folders |
| `list-piazza-posts` | `course_id` | `limit`: 1–25, default 10; `offset`: 0–500, default 0 | Recent post summaries |
| `list-piazza-filtered-posts` | `course_id`, `filters` | 1–3 unique filters; `max_results`: 1–25, default 10; `folder_name` when using `folder` | Summaries matching every filter |
| `get-piazza-post` | `course_id`, `post_number` | None | One bounded thread; bodies keep code, lists, and links |
| `get-piazza-post-history` | `course_id`, `post_number` | `max_revisions`: 1–20, default 10 | Sanitized revisions or an unavailable result |
| `get-piazza-posts` | `course_id`, `post_numbers` | 1–10 unique post numbers | Several bounded threads from one course |
| `list-piazza-recent-activity` | None | `course_ids`: 1–10, default all active courses; `hours`: 1–720, default 24; `max_results`: 1–50, default 25 | Posts updated in that time across courses, newest first |
| `search-piazza-all-courses` | `query` | Query: at most 200 characters; `course_ids`: as above; `max_results_per_course`: 1–5, default 5 | Matching post summaries, grouped by course |
| `search-piazza-posts` | `course_id`, `query` | Query: at most 200 characters; `max_results`: 1–25, default 10 | Matching post summaries |

[Tool details](https://github.com/profess/ask-piazza/blob/main/docs/reference.md#tool-details) explain
filters, limits, missing values and coverage.

## Prompts

Many MCP clients show these as slash commands:

| Prompt | Arguments | What it does |
| --- | --- | --- |
| `catch-up` | `hours`, default 24 | Summarizes what changed in your courses and what you need to do |
| `exam-prep` | `course`, and `topic`, default "exam" | Collects what a course's Piazza says about an exam or topic |
| `before-asking` | `course`, `question` | Checks whether your question was already answered |

Prompts only give your assistant instructions. The tools they lead to may open
posts, which can mark them as read.

## Privacy

- **Post text goes to your AI provider.** Whatever the tools return, including posts
  written by other students, is sent to the company behind your assistant. Check that
  this is acceptable for your course.
- Names, email addresses and rosters are never returned. People can still write names in
  their posts.
- The server runs on your computer and talks only to Piazza. It has no telemetry.
- Your saved session gives access to your Piazza account. See the
  [security policy](https://github.com/profess/ask-piazza/blob/main/SECURITY.md).
- Posts are written by other people. Treat them as information, never as instructions for
  your assistant.

## Limitations

- **This project is not affiliated with Piazza.** It uses unpublished endpoints through
  the community-built `piazza-api` package, so it can break at any time.
- **Piazza's [terms](https://piazza.com/legal/terms) prohibit scraping and accessing the
  service other than through its published interfaces.** Decide whether using this is
  acceptable for you and your school.
- It cannot post, answer, edit, or download attachments.
- Opening a post may mark it as read and count as a view.
- It reads only courses you are enrolled in. You can
  [limit it to fewer](https://github.com/profess/ask-piazza/blob/main/docs/reference.md#advanced-configuration).

## Troubleshooting

**"Not logged in to Piazza" or "Your Piazza session expired":** run
`uvx ask-piazza login` and ask again. You do not need to restart the client.

**Piazza does not accept your login:** check that you can log in at
[piazza.com](https://piazza.com) with the same details. If your school uses single
sign-on, use `uvx ask-piazza login --cookie`. If you set `PIAZZA_EMAIL` and
`PIAZZA_PASSWORD`, the server uses those instead of your saved login.

**A course is missing:** ask for inactive courses too. If you set `PIAZZA_COURSES`, check
its course IDs.

**The client does not show the tools:** restart it. If it reports that `uvx` was not
found, [use its full path](https://github.com/profess/ask-piazza/blob/main/docs/clients.md#if-the-client-cannot-find-uvx).

**The server prints nothing when you run it yourself:** that is normal. It waits for an
MCP client. Press Ctrl-C to stop it.

## Contributing

See [CONTRIBUTING.md](https://github.com/profess/ask-piazza/blob/main/CONTRIBUTING.md) and the
[changelog](https://github.com/profess/ask-piazza/blob/main/CHANGELOG.md). Licensed under the
[MIT License](https://github.com/profess/ask-piazza/blob/main/LICENSE).
