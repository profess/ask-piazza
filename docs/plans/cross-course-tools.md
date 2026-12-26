# Cross-course tools

## Problem

"What did I miss?" needs one call per course and many more per post, and the model
must work out dates itself. Searching every course or reading several threads has
the same problem.

## Technical Plan

Add three read-only tools that combine existing single-course operations:

| Tool | Answers |
| --- | --- |
| `list-piazza-recent-activity` | What changed in my courses in the last N hours? |
| `search-piazza-all-courses` | Which of my courses mentions this? |
| `get-piazza-posts` | Read these threads together |

### Baseline (after `post-state` and `course-discovery-and-login`)

- `PiazzaService` in `src/ask_piazza/services/piazza/service.py` has
  `search_posts(course_id, query, max_results)`, `get_post(course_id,
  post_number)`, `_course_directory()` (all permitted courses, cached) and
  `_require_course(course_id)`. `_cached(key, loader)` caches for 60 seconds and
  returns stale data with `"stale": True` if a refresh fails. `_response(**values)`
  adds the standard metadata (`source`, `content_trust`, `fetched_at`, `stale`,
  `limitations`).
- `PiazzaClient.list_posts(course_id, limit, offset)` returns raw feed items,
  most recently updated first, with pinned posts possibly ahead of the others. An
  `asyncio.Lock` makes all upstream requests sequential.
- Summaries carry nullable `updated_at` and `is_pinned`. Courses carry `course_id`,
  `name` and nullable `is_active`.
- Client errors: `PiazzaTimeoutError`, `PiazzaResponseError` and
  `PiazzaAuthenticationError`, all subclasses of `PiazzaClientError`.
- Tools are registered in `mcp_tools/piazza.py` and must call the service through
  `boundary.run_tool`. Schemas are in `mcp_schemas/piazza.py`.

## Alternatives

- **An `updated_after` timestamp instead of `hours`:** rejected. Models often do not
  know the current time; the server does.
- **Run courses in parallel:** rejected. The session is shared, and bursts risk
  Piazza blocking the account.
- **Page back until the cutoff is reached:** rejected. It is unbounded for busy
  courses. We report incomplete coverage instead.
- **Rank search results across courses:** rejected. Piazza gives no comparable score.
- **Return full threads from recent activity:** rejected. It would mark everything as
  read and flood the context.

## Detailed Implementation

### Request spacing

In `PiazzaClient`, leave at least 0.5 seconds between the starts of upstream
operations: `MIN_REQUEST_INTERVAL_SECONDS = 0.5`, applied inside the existing lock
before each operation. Inject the clock and sleep function through the constructor
so tests do not wait, including existing client tests that run several operations.
Login and probe requests, and a retry after logging in again, are not spaced.

### Choosing courses

Validate every other argument first, then the shape and uniqueness of `course_ids`,
then the courses themselves.

Both cross-course tools take `course_ids`: an optional list of 1 to 10 unique IDs.

- Given: check each with `_require_course`, keep the order. Any invalid ID fails the
  call before any feed or search request. Duplicates raise
  `PiazzaValidationError("course_ids must be unique")`. `name` in the output is
  `config.courses[course_id]` when there is an allowlist, with no course-list request,
  and otherwise the name in `_course_directory()`.
- Omitted: every course in `_course_directory()` whose `is_active` is not false, in
  name order. None: raise `PiazzaClientError("No active Piazza courses found")`.
  More than 10: raise `PiazzaValidationError("More than 10 active courses; pass
  course_ids")`.

An error while loading the course list fails the whole call.

### Failures in one course

Process courses one at a time. `PiazzaAuthenticationError` fails the whole call.
Any other `PiazzaClientError` marks that course failed and continues. If every
course fails, raise the first error. Error codes: `timeout` for
`PiazzaTimeoutError`, `invalid_response` for `PiazzaResponseError`, otherwise
`unavailable`. Never include upstream text. `_cached` already serves stale data for
client errors other than authentication failures when it has a cached copy; that
course then counts as `ok` and the response as stale. An unusable post from
`get_post` is a plain `PiazzaClientError`, so its code is `unavailable`. Any other
exception, including `PiazzaValidationError`, fails the whole call.

### Metadata of combined responses

A combined response is assembled outside the cache from cached parts. Its parts are
the successful per-course or per-post results, plus the course list when `course_ids`
was omitted, because a stale list may miss a course. For all three tools:

- `stale` is true if any part is stale.
- `fetched_at` is the earliest `fetched_at` of any part, never the assembly time.

### `list-piazza-recent-activity`

Inputs: `course_ids` as above; `hours`, integer 1-720, default 24; `max_results`,
integer 1-50, default 25.

1. For each course load one feed page, `list_posts(course_id, 100, 0)`, normalize
   it, and cache it with `_cached` under `activity:{course_id}`. The cached value
   includes the raw item count and the number of items skipped as unusable.
2. The cutoff is now minus `hours`, using an injected UTC clock. `since` is the cutoff
   in ISO format. Compare parsed datetimes, not strings: `updated_at` may use `Z` or
   another offset, and Python 3.10 cannot parse `Z` by itself. The normalizer's
   existing timestamp parser handles this.
3. A post matches when `updated_at` is at or after the cutoff. Posts without
   `updated_at` never match and are counted.
4. Merge all matches, newest first; break ties by course order, then higher post
   number. Return the first `max_results`.

A course's `coverage_complete` is true if the page had fewer than 100 raw items, or
contains a post with `is_pinned` false and `updated_at` before the cutoff. Otherwise
it is false: older pages may hold more matches.

```json
{
  "hours": 24,
  "since": "2026-10-01T12:00:00+00:00",
  "returned_count": 1,
  "truncated": false,
  "posts": ["post summary objects, as in list-piazza-posts"],
  "courses": [
    {
      "course_id": "abc123",
      "name": "CMSC 132",
      "status": "ok",
      "error_code": null,
      "matched_count": 1,
      "undated_post_count": 0,
      "skipped_post_count": 0,
      "coverage_complete": true
    }
  ]
}
```

Standard metadata is added. `truncated` is true when matches were cut by
`max_results`; `matched_count` is counted before that cut. For a failed course, `status` is `failed`, counts are 0 and
`coverage_complete` is false.

Description: "List posts with new activity in the last N hours across your Piazza
courses, newest first. Returns summaries and does not mark posts as read. If
coverage_complete is false for a course, say that older activity may be missing."

### `search-piazza-all-courses`

Inputs: `query`, 1-200 characters as in `search-piazza-posts`; `course_ids` as
above; `max_results_per_course`, integer 1-5, default 5.

Call `search_posts` for each course, which reuses its validation and cache. Check
the query before any request. Return standard metadata plus `query` (this call's
input, stripped), total
`returned_count`, and `courses`: one object per course, in course order, with
`course_id`, `name`, `status`, `error_code`, `returned_count`, `truncated` and
`posts`. Keep Piazza's order within a course. A failed course has no posts and
`truncated` false.

Description: "Search all your active Piazza courses at once. Results are grouped by
course and are not ranked across courses."

### `get-piazza-posts`

Inputs: `course_id`; `post_numbers`, 1-10 unique integers from 1 to 1,000,000,000.
Duplicates raise `PiazzaValidationError("post_numbers must be unique")`. Check all
numbers, then the course, before the first fetch.

Call `get_post` for each number in the given order and collect its `thread`. Before
each fetch, stop if the threads collected so far reach 100,000 characters, measured
as the length of `json.dumps(thread, ensure_ascii=False)`. The remaining numbers go
to `omitted_post_numbers` and are **not fetched**, so they are not marked as read.

Return standard metadata plus `course_id`, `returned_count`, `threads` (the same
object as in `get-piazza-post`), `failed` (objects with `post_number` and
`error_code`) and `omitted_post_numbers`. Failure rules are those above, per post
instead of per course.

Description: "Read up to 10 Piazza threads from one course in one call. Opening a
post may mark it as read in Piazza and count as a view. If omitted_post_numbers is
not empty, request those in another call."

### All three tools

- End each description with the module's existing `_UNTRUSTED_CONTENT_WARNING` and
  use `_READ_ONLY_ANNOTATIONS`.
- Advertise `uniqueItems` on list inputs, as `list-piazza-filtered-posts` does. The
  service enforces it.
- Schemas set `additionalProperties: false` and the limits above. Counts of skipped
  and undated posts have no maximum, like the existing `skipped_post_count`.
- Add the names to `EXPECTED_TOOLS` in `scripts/smoke_stdio.py`, to
  `tests/fixtures/mcp_tool_catalog.json`, to `TOOL_CALLS` in
  `tests/mcp_tools/test_mcp_tools.py`, and to the README tool table.

### Tests

- Activity: an item exactly at the cutoff is included and one second older is not;
  newest first across two courses; each `coverage_complete` case, including a page
  of 100 where only a pinned post is old; undated posts are counted.
- Two calls with different `hours` within 60 seconds make one feed request per course.
- One failed course keeps the others; all failed raises; an authentication failure
  stops at once with no further requests.
- A stale part makes the response stale and keeps its original `fetched_at`.
- An allowlisted course is named without a course-list request.
- Eleven active courses without `course_ids` makes no feed request.
- Batch: order kept; after the size limit, the fake client's call history proves
  the omitted posts were never requested.
- Spacing: with a fake clock, three operations sleep twice.
- Stdio contract: each tool's catalog entry, dispatch, invalid input and output. The
  scripted client's summaries need an `updated` time for activity to return posts.

### Done when

The checks in `AGENTS.md` pass and "What did I miss in the last day?" needs one call.
