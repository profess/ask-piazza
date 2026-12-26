import re

import pytest

from ask_piazza.services.piazza.text import (
    render_block,
    render_inline,
    truncate_block,
)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "<p>Why?</p><pre>def f(x):\n    return 1</pre>",
            "Why?\n\n```\ndef f(x):\n    return 1\n```",
        ),
        (
            "<ul><li>one</li><li>two<ol><li>a</li><li>b</li></ol></li></ul>",
            "- one\n- two\n  1. a\n  2. b",
        ),
        (
            "<ul><li>x<pre>if y:\n    z</pre></li></ul>",
            "- x\n  ```\n  if y:\n      z\n  ```",
        ),
        (
            "<ul><li>a</li><ul><li>b</li></ul></ul>",
            "- a\n  - b",
        ),
        (
            'See <a href="/class/abc?cid=7">@7</a>.',
            "See [@7](https://piazza.com/class/abc?cid=7).",
        ),
        ('<a href="https://e.com/a">https://e.com/a</a>', "https://e.com/a"),
        (
            '<img src="/redirect/s3?a=1&amp;b=2" alt="trace">',
            "[image: trace](https://piazza.com/redirect/s3?a=1&b=2)",
        ),
        (
            "<md>a &lt; b ![p](https://e.com/a.png)</md>",
            "a < b [image: p](https://e.com/a.png)",
        ),
        (
            "<md>Run:\n\n```rust\nlet v = vec![1];\n```\n- one</md>",
            "Run:\n\n```rust\nlet v = vec![1];\n```\n- one",
        ),
        ("vector<int> v;\nif (a < b) go();", "vector<int> v;\nif (a < b) go();"),
        ("    indented\nnext", "    indented\nnext"),
        ("List&lt;int&gt;\nsecond line", "List<int>\nsecond line"),
        ("one<br>two", "one\ntwo"),
        ("use <code>x  = 1</code> now", "use `x = 1` now"),
        (
            "<table><tr><th>A</th><th>B</th></tr>"
            "<tr><td>1</td><td>2</td></tr></table>",
            "A | B\n1 | 2",
        ),
        ("<p>Euler $$e^{i\\pi}$$</p><script>bad()</script>", "Euler $$e^{i\\pi}$$"),
        ("<pre>a ``` b</pre>", "````\na ``` b\n````"),
        ("<p>  </p>", None),
        ("<md> </md>", None),
        (None, None),
    ],
)
def test_block_text_keeps_its_structure(source, expected):
    assert render_block(source) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ('<a href="javascript:alert(1)">click</a>', "click"),
        ('<a href="https://[bad">click</a>', "click"),
        (f'<a href="https://e.com/{"x" * 2_000}">click</a>', "click"),
        ('<img src="data:image/png;base64,AAAA">', "[image]"),
        (
            '<a href="https://e.com/a_(b)">wiki</a>',
            "[wiki](https://e.com/a_%28b%29)",
        ),
    ],
)
def test_unsafe_or_awkward_urls_cannot_become_links(source, expected):
    assert render_block(source) == expected


@pytest.mark.parametrize(
    "source",
    [
        '<p>wow!<a href="https://e.com/a.png">x</a></p>',
        "<p>![x](https://e.com/a.png)</p>",
        "<md>![x](https://e.com/a.png)</md>",
        "<md>![x][ref]\n\n[ref]: https://e.com/a.png</md>",
        "<md>```not a fence``` ![x](https://e.com/a.png)</md>",
    ],
)
def test_posts_cannot_emit_images_that_clients_load_automatically(source):
    rendered = render_block(source)

    assert "https://e.com/a.png" in rendered
    assert "![" not in rendered


def test_input_cannot_forge_internal_code_block_markers():
    assert render_block("<p>a&#0;0&#0;b\x000\x00&#1;c</p>").count("\x00") == 0
    assert render_block("<pre>secret</pre><p>\x000\x00</p>").count("secret") == 1


def test_deeply_nested_html_still_returns_its_text():
    assert render_block("<div>" * 5_000 + "needle") == "needle"


@pytest.mark.parametrize(
    "source",
    [
        "<pre>" + "\n".join(f"line {n}" for n in range(40)) + "</pre>",
        "<ul><li>x<pre>"
        + "\n".join(f"line {n}" for n in range(40))
        + "</pre></li></ul><p>after</p>",
        "<p>before</p><pre>a ``` b\nmore\nlines</pre><p>after</p>",
    ],
)
def test_truncation_never_exceeds_limit_or_leaves_a_fence_open(source):
    text = render_block(source)
    fence = max(re.findall(r"`{3,}", text), key=len)
    fence_line = re.compile(rf"^ *{fence}$", re.MULTILINE)

    for limit in range(1, len(text)):
        cut = truncate_block(text, limit)
        assert len(cut) <= limit
        assert len(fence_line.findall(cut)) % 2 == 0, limit
    assert truncate_block(text, len(text)) == text


def test_truncation_closes_a_list_code_block_at_its_own_indent():
    text = render_block("<ul><li>x<pre>aaaa\nbbbb\ncccc</pre></li></ul>")

    assert truncate_block(text, 26) == "- x\n  ```\n  aaaa\n  b\n  ```"


def test_inline_text_stays_on_one_line():
    assert render_inline("<p>one<br>two</p>\n three") == "one two three"
