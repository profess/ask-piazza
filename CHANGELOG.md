# Changelog

This file follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and
versions follow [Semantic Versioning](https://semver.org/).

## [0.2.0] - 2026-12-26

### Added

- `ask-piazza login`, which saves a session instead of a password, and
  `login --cookie` for schools that use single sign-on. `logout` and `--version`.
- Automatic course discovery. `PIAZZA_COURSES` is now optional, and
  `list-piazza-courses` returns each course's folders and whether it is active.
- `list-piazza-recent-activity`, `search-piazza-all-courses` and
  `get-piazza-posts`, which work across courses or threads.
- The prompts `catch-up`, `exam-prep` and `before-asking`, and server instructions.
- `unread` and `unanswered` filters.
- Instructor endorsements, open follow-up counts, and unread and pinned state.
- A Claude Desktop bundle.

### Changed

- The project is now called `ask-piazza`. It was `piazza-mcp`.
- Post bodies keep code, lists, line breaks, links and image links.
- The server logs in again once when a Piazza session expires.
- Requests to Piazza start at least half a second apart.

### Fixed

- `resolved` now says whether a question has an answer.
- Search and feed summaries include their text snippet.

## [0.1.0] - 2026-08-24

First tagged version, as `piazza-mcp`: read-only tools to list courses and posts,
search a course, and read threads and their edit history.
