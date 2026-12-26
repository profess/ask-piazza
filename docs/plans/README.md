# Ask Piazza roadmap

Goal: make `ask-piazza` the most useful Piazza MCP server that exists, while
staying read-only. Each spec below is self-contained: implement it from the spec
and `AGENTS.md` alone.

## Order

| # | Spec | Depends on | Status |
| --- | --- | --- | --- |
| 1 | [content-fidelity](content-fidelity.md) | nothing | Implemented |
| 2 | [post-state](post-state.md) | 1 | Implemented; new filters unconfirmed |
| 3 | [course-discovery-and-login](course-discovery-and-login.md) | 2 | Implemented; live login unconfirmed |
| 4 | [cross-course-tools](cross-course-tools.md) | 2, 3 | Implemented |
| 5 | [guided-prompts](guided-prompts.md) | 4 | Implemented |
| 6 | [public-release](public-release.md) | 1-5 | Implemented; owner steps remain |
| 7 | Attachments and course resources | 6 | Not specified, see below |

Implement one spec per branch and pull request, in this order. Start each
branch from `main`.

## Which spec fixes what

| Problem or gap | Spec |
| --- | --- |
| Code, lists, line breaks, links and images are lost | 1 |
| `resolved` is wrong; summary snippets are probably empty | 2 |
| No unread or unanswered filter | 2 |
| Endorsements and follow-up status are missing | 2 |
| Opening a post may mark it read, undisclosed | 2 |
| Cloning, editing `.env`, finding course IDs by hand | 3 |
| No SSO login; plaintext password required | 3 |
| Expired sessions are never renewed | 3 |
| No folder list | 3 |
| "What did I miss?", cross-course search, batch reading | 4 |
| Catch-up, exam-prep and before-asking prompts | 5 |
| PyPI, MCP registry, desktop bundle, client docs, changelog, security policy, `CONTRIBUTING.md`, Windows CI | 6 |

## Decisions that apply to every spec

- **Read-only.** No tool posts, edits, answers, endorses or marks anything.
- **No identities.** No output contains names, emails, user IDs or rosters. Say
  "instructor" or "student", never who.
- **Unknown is `null`.** A missing upstream field never becomes `false` or `0`.
- **Existing tool names, inputs and output fields stay.** Specs may add fields,
  enum values and tools. Output schemas use `additionalProperties: false`, so
  every added field must also be added to its schema and to `required`.
- **The allowlist is optional.** Without `PIAZZA_COURSES`, every enrolled course is
  allowed.
- **Upstream field names are second-hand.** Piazza has no public API. Names in
  these specs come from `piazza-api` 0.16 and from the MIT-licensed
  `jadenpxrk/mcp-piazza`. Code must tolerate any of them being absent.

## Deferred: attachments and course resources

This is not ready to implement. Before a spec can be written we need, from an
account owner who agrees to it: a real attachment link, its redirect chain, and
the shape of a course's Resources page. Constraints already decided: HTTPS only,
`piazza.com` hosts only for requests that carry the session, a hard size cap,
no writing to disk, and no following links found in post text to other sites.

## Running the goldfish test

For each spec, start a **new** session in this repository and run:

```text
/goldfish-test docs/plans/<spec>.md
```

Load only that spec and `AGENTS.md`. Pass means the session can explain the
feature, finds no ambiguity that changes behavior, and could start immediately.
Put every gap it finds back into the spec, then test again in another new session.

The `plans/` folder at the repository root is older, git-ignored design work.
These specs replace it.
