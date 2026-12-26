# Post state

## Problem

The server misreports whether questions are answered, because it reads Piazza's
`status: "active"` as "unresolved" when that only means the post is live. It also
has no unread or unanswered filter, omits endorsements and follow-up status, and
does not disclose that opening a post may mark it as read.

## Technical Plan

Derive state from Piazza's answer flags, add state fields to summaries and
threads, and add two feed filters. Return `null` whenever a flag is missing.

### Baseline

- `src/ask_piazza/services/piazza/normalizer.py`: `PiazzaNormalizer` turns raw
  dictionaries into frozen dataclasses from `src/ask_piazza/models/piazza.py`
  (`PiazzaPostSummary`, `PiazzaThread`, `PiazzaMessage`). `_resolved(raw)` returns
  a boolean `resolved`, else maps `status` `"resolved"` to true and `"active"` to
  false. Snippets are read from `content_snip`, `snippet`, `content`, then history.
- `services/piazza/service.py`: `_serialize_summary`, `_serialize_thread` and
  `_serialize_message` build output. `PIAZZA_FILTER_ORDER = ("updated",
  "following", "folder")` drives filter validation, whose maximum count is
  `len(PIAZZA_FILTER_ORDER)`. `PIAZZA_LIMITATIONS` is returned with every response.
- `services/piazza/client.py`: `list_filtered_posts(course_id, filter_name,
  folder_name)` maps a name to a `piazza-api` filter class. That library's
  `unread()` filter actually sends Piazza's `updated` flag.
- Output schemas are in `mcp_schemas/piazza.py`, tools in `mcp_tools/piazza.py`.

## Alternatives

- **A separate `get-piazza-post-status` tool:** rejected. State belongs on the
  summaries a model already reads, and a status call would mark the post as read.
- **Infer "answered" from the presence of an answer:** rejected. Unknown stays
  `null`; a thread already shows its answers.
- **Rename the `updated` filter to `unread`:** rejected. It breaks a published
  input, and the two flags may select different posts.
- **Mark posts unread again after reading:** rejected. It is a write.

## Detailed Implementation

### Reading raw values

- `_flag(value)`: a boolean returns itself; integer 0 or 1 returns false or true;
  anything else returns `None`.
- `_count(value)`: a non-negative integer that is not a boolean, capped at
  1,000,000; anything else returns `None`.
- `tags` is used only when it is a list.

### `resolved`

Keep the field, on summaries and threads. It now means "this question has an
answer". Apply in order:

1. A boolean `resolved` in the raw post: return it.
2. `type` is not `question`: `None`.
3. `tags` contains `unanswered`: `False`.
4. `_flag(no_answer)` is not `None`: return its opposite.
5. Otherwise `None`.

Never read `status`. Open follow-ups do not change `resolved`; they have their own
field.

### New fields

On **summaries**, all nullable:

| Output field | Rule |
| --- | --- |
| `has_instructor_answer` | `_flag(has_i)` |
| `has_student_answer` | `_flag(has_s)` |
| `unresolved_followup_count` | `_count(no_answer_followup)` |
| `instructor_endorsed` | true if `_flag` of `tag_endorse_prof` or `tag_good_prof` is true; else false if either is false; else null |
| `is_unread` | `_flag(is_new)` |
| `is_pinned` | true if `_flag` of `pin` (feed items) or `is_pinned` (threads) is true, `tags` contains `pin`, or `bucket_name` is `Pinned`; else false if either flag is false, `tags` is a list, or `bucket_name` is a string; else null |

On **threads**: `unresolved_followup_count` and `is_pinned`, by the same rules, and
`instructor_endorsed`, by the rule below.
On **messages** at every nesting level: `resolved` and `instructor_endorsed`.

- For threads and messages, `instructor_endorsed` comes from `tag_good`: null if it
  is not a list; true if any dictionary in it has `role` equal to `instructor`,
  `professor` or `ta`; otherwise false. Match roles exactly; a role that is not a
  string does not match. Never output anything else from `tag_good`.
- A summary's `instructor_endorsed` covers the question or one of its answers. On a
  thread or message it covers only that item, so the two can differ. Say this in the
  README.
- Message `resolved` applies only to kind `followup`: the opposite of
  `_flag(no_answer)`, or null when that is null. All other kinds return null.

Add each field to its dataclass (default `None`), serializer, schema properties and
schema `required` list. The message schema is recursive, so all levels get both.

Responses stay cached for 60 seconds as today, so `is_unread` can lag briefly after
a post is opened. Do not add cache invalidation.

### Other normalization fixes

- Snippets: read `content_snipet` first (Piazza's own spelling), then today's names.
  A value that is not a string or has no text falls through, as today.
- `updated_at` on summaries: `updated`, else `modified`.
- `updated_at` on threads: `updated`, else `modified`, else `history[0].created`
  (Piazza lists the newest revision first).

An unparseable timestamp counts as missing, so the next source is tried.

### Filters

- `PIAZZA_FILTER_ORDER = ("updated", "unread", "unanswered", "following",
  "folder")`. Add `MAX_PIAZZA_FILTERS = 3` and use it for the maximum count, so a
  call still makes at most three upstream requests.
- Add `unread` and `unanswered` to the input `Literal` and the output schema enum.
  Update the validation message to list all five names.
- In the client, for these two names call the authenticated library object
  directly, because the library has no class for them:

  ```python
  rpc = piazza._rpc_api
  result = rpc.request(
      "network.filter_feed", {"sort": "updated", filter_name: 1}, nid=course_id
  )
  ```

  If the result is not a dictionary, or has a truthy `error`, raise
  `PiazzaResponseError("Piazza rejected the feed filter")`. Never include the
  upstream error text. Exceptions raised by the request take the same path as in the
  existing filters. Otherwise pass `result.get("result")` to `_extract_posts`.
- Describe them in the tool as: `updated` = Piazza's "updated" filter; `unread` =
  posts you have not read; `unanswered` = questions without an answer.

### Disclosing read marks

- Append `opening_posts_may_mark_read` to `PIAZZA_LIMITATIONS`.
- Add to the `get-piazza-post` and `get-piazza-post-history` descriptions: "Opening
  a post may mark it as read in Piazza and count as a view."
- Add the same sentence to "Safety and Limitations" in the README.

Keep `readOnlyHint: true`: the tools change no course content.

### Profiler and optional live check

The upstream names above are second-hand. The profiler change is required; only
running it against Piazza is optional. Extend `PiazzaShapeProfiler` with
`flag_value_counts`: for each of `no_answer`, `no_answer_followup`, `has_i`,
`has_s`, `is_new`, `pin`, `tag_endorse_prof`, `tag_good_prof`, count how many
sampled summaries fall into each class: `missing`, `null`, `false`, `true`, `zero`,
`one`, `other`. Print classes only, never values.

Run `scripts/inspect_piazza_shapes.py` only if the account owner says yes in the
current session: it logs in to a real account and opens one thread, which may mark
it as read. **Do not wait for this check.** Without it, ship the rules above and
say in the pull request that field names are unconfirmed. If it shows a different
field name, change only the matching rule here and in code.

Result of the check on 2026-12-26, from five summaries and one thread, all pinned
notes: `content_snipet`, `is_new`, `pin`, `no_answer_followup`, `tag_good_prof`,
`updated`, `modified`, `bucket_name` and `tags` exist on summaries; `is_pinned`,
`tag_good` and `no_answer_followup` exist on threads. The sample had no questions, so
`no_answer`, `has_i` and `has_s` are still unconfirmed, as are both new filters.
`tag_good_prof` appeared on only one summary, so Piazza may omit flags that are off.

A second check the same day read 50 summaries (29 questions) and opened no threads.
`no_answer` was present on every question, always 0, so `resolved` works for answered
questions. `has_i` was true on 28 and missing on 1; `has_s` was true on 2 and missing on
27. Piazza therefore omits these two when they are off, and they show as null. The
sample had no unanswered question, so `no_answer: 1` and both new filters are still
unconfirmed.

### Tests

- Normalizer: `status: "active"` with no flags gives `resolved` null;
  `no_answer` 0 gives true and 1 gives false; a note gives null; an `unanswered`
  tag beats `no_answer: 0`; malformed flags (`"yes"`, 2, `[]`) give null.
- `is_pinned`: `{"pin": "yes"}` alone gives null, `{"tags": []}` gives false, and a
  `pin` tag gives true.
- `unresolved_followup_count`: 0 stays 0; `true`, -1 and `"2"` give null; a value over
  the cap gives 1,000,000.
- A follow-up with `no_answer` 1 has `resolved` false; a reply with it has null.
- `content_snipet` reaches `snippet`; `modified` is used when `updated` is missing or
  unparseable; a thread falls back to `history[0].created`.
- An endorser entry with a unique sentinel as name and ID yields
  `instructor_endorsed` true and the sentinel appears nowhere in the output.
- Client: `unread` and `unanswered` each make exactly one request with the
  parameters above; an upstream `error` holding a sentinel does not leak it.
- Profiler: `flag_value_counts` classifies each class, and a sentinel flag value
  counts as `other` without appearing in the output.
- Service: four filters are rejected before any request.
- Update `tests/fixtures/mcp_tool_catalog.json` and any test that encoded
  `active` as unresolved.

### Done when

The checks in `AGENTS.md` pass and the README documents the new fields and filters.
