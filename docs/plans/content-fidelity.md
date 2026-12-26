# Content fidelity

## Problem

Post text is flattened to one line, so code loses its indentation, lists run
together, and link targets and images disappear. For programming courses that
makes many answers wrong or useless.

## Technical Plan

Render post bodies as readable Markdown-style text. Keep short labels on one
line. The change is inside normalization: no tool, input, field or length limit
changes.

### Baseline

`PiazzaNormalizer` in `src/ask_piazza/services/piazza/normalizer.py` sends every
text value through the static method `_plain_text(value) -> str | None`. That
method parses HTML with BeautifulSoup, drops `script` and `style`, and collapses
all whitespace to single spaces. `_first_bounded(values, limit)` returns
`(text, truncated)` for the first value with text; `_bounded_field(raw, field,
limit)` calls it with the newest history value, then the top-level value.
Cutting is a plain `text[:limit]`.

### Which rendering applies

| Value | Rendering |
| --- | --- |
| Thread body | block |
| Answer, follow-up and reply bodies, whichever upstream field they come from | block |
| Revision body | block |
| Every subject field, summary snippet, folder, course name, number and term | inline (today's behavior) |

Piazza stores follow-up text in the upstream field `subject`. It is still a
message body, so it uses block rendering.

## Alternatives

- **`markdownify` or `html2text`:** rejected. Each adds a dependency, and we would
  still need our own link safety, image and truncation rules.
- **Return raw HTML:** rejected. It wastes context and hides content in markup.
- **Add a second field with formatted text:** rejected. It doubles output size,
  and nobody benefits from the flattened version.

## Detailed Implementation

### New module `src/ask_piazza/services/piazza/text.py`

Three pure functions, no I/O:

- `render_inline(value: object) -> str | None`: today's `_plain_text`, moved.
- `render_block(value: object) -> str | None`: rules below.
- `truncate_block(text: str, limit: int) -> str`: rules below.

Remove `_plain_text` from the normalizer. Give `_first_bounded` and
`_bounded_field` a keyword-only `block: bool = False` that selects the renderer
and the cutting function.

### `render_block` input detection

1. A non-string returns `None`.
2. Remove control characters except tab, newline and carriage return.
3. If the whole value is wrapped in `<md>...</md>` (case-insensitive, closing tag
   optional), its inside is **Markdown source**.
4. Otherwise, if it contains a real HTML tag, it is **HTML**. Real tags are `a b
   blockquote br code div em h1-h6 i img li ol p pre script span strong style sub
   sup table tbody td th thead tr tt u ul`. A generic `<word>` test is wrong,
   because `vector<int>` in plain text is not HTML.
5. Otherwise treat it as Markdown source.

An empty result is `None`.

### Markdown source

Unescape HTML entities once. Convert `\r\n` and `\r` to `\n`. Strip trailing
spaces from each line and blank lines from both ends. Outside fenced code, rewrite
image syntax `![alt](` to `[image: alt](`, or to `[image](` when alt is empty.
Change nothing else, and never parse it as HTML.

### HTML

| Element | Output |
| --- | --- |
| `script`, `style`, comments | removed |
| `p`, `div`, headings, `table`, `blockquote`, `section`, `article` | separated by one blank line |
| `br` | newline |
| `pre` | fenced block, whitespace kept exactly, `br` inside becomes newline |
| `code`, `tt` outside `pre` | `` `text` `` on one line; no backticks added if the text contains one |
| `ul`, `ol` | `- ` or `1. ` items; child lines indented by the marker's width |
| `tr` | cells joined with ` \| `, one row per line |
| `a` | `[text](url)`; only the URL if the text is empty or equals the URL |
| `img` | `[image: alt](url)`, or `[image](url)` without alt |
| anything else | its contents |

- Outside `pre`, collapse runs of spaces, trim each line, and allow at most one
  blank line in a row. Inside a list item allow no blank lines.
- A fence is three backticks, or one more than the longest backtick run inside.
- Keep `$$...$$` math unchanged.
- Keep content that sits directly in a `ul` or `ol` without an `li`, such as a
  nested list, indented under the previous item.
- A link around an image outputs the image, then the link's URL if it differs.
- If nesting is too deep to walk, fall back to `render_inline`.

**URLs.** Resolve relative URLs against `https://piazza.com/`. Allow only `http`,
`https` and `mailto`. Reject URLs over 2,000 characters, containing whitespace, or
that cannot be parsed. Percent-encode `(` and `)`. For a rejected link output only
its text; for a rejected image output only `[image: alt]` or `[image]`.

**Never emit `![`.** Many clients load Markdown images automatically, so an image
in a post could be used to track whoever asks about it. Outside fenced code, break
any `![` left after rendering into `! [`. This includes one formed by joining text to
a link, as in `wow!<a href=...>`.

### `truncate_block`

Return text within the limit unchanged. Otherwise cut at the limit and strip
trailing whitespace. If the cut leaves a code fence open, cut earlier and append a
newline and the closing fence. The result is never longer than `limit` and never
has an open fence. Close the fence at its own indentation, or leave the code block out
if there is no room for it. `truncated` is true whenever the rendered text exceeded the
limit, as today. Text budgets keep counting rendered characters.

### Required examples

These outputs were produced by a prototype. Use them as parametrized tests.

| Input | `render_block` output |
| --- | --- |
| `<p>Why?</p><pre>def f(x):\n    return 1</pre>` | `` Why?\n\n```\ndef f(x):\n    return 1\n``` `` |
| `<ul><li>one</li><li>two<ol><li>a</li><li>b</li></ol></li></ul>` | `- one\n- two\n  1. a\n  2. b` |
| `See <a href="/class/abc?cid=7">@7</a>.` | `See [@7](https://piazza.com/class/abc?cid=7).` |
| `<a href="javascript:alert(1)">click</a>` | `click` |
| `<img src="/redirect/s3?a=1&amp;b=2" alt="trace">` | `[image: trace](https://piazza.com/redirect/s3?a=1&b=2)` |
| `<img src="data:image/png;base64,AAAA">` | `[image]` |
| `<md>a &lt; b ![p](https://e.com/a.png)</md>` | `a < b [image: p](https://e.com/a.png)` |
| `vector<int> v;\nif (a < b) go();` | unchanged |
| `List&lt;int&gt;\nsecond line` | `List<int>\nsecond line` |
| `one<br>two` | `one\ntwo` |
| `<table><tr><th>A</th><th>B</th></tr><tr><td>1</td><td>2</td></tr></table>` | `A \| B\n1 \| 2` |
| `<p>  </p>` | `None` |

`\n` means a newline and `\|` a plain `|`.

### Tests

- New `tests/services/piazza/test_piazza_text.py`: the examples above; a `pre`
  containing three backticks gets a four-backtick fence; for a long `pre`, every
  limit from 20 up to the text length satisfies both truncation guarantees.
- `tests/services/piazza/test_piazza_normalizer.py`: thread body, instructor
  answer, a follow-up stored in `subject`, and a revision body each keep a newline.
  A subject and a snippet containing `<br>` stay on one line.
- Update an existing assertion only if it encoded flattened body text.

### Also change

- README tool reference: bodies are Markdown-style text; images appear as links.
- `get-piazza-post` description: add "Bodies are Markdown-style text; images
  appear as [image] links." Update `tests/fixtures/mcp_tool_catalog.json` to match.

### Done when

The checks in `AGENTS.md` pass, and `git diff` shows no output schema change.
