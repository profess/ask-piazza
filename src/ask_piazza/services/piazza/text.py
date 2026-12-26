"""Turn untrusted Piazza HTML or Markdown into safe, readable text."""

import html
import re
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup, NavigableString, Tag
from bs4.element import PreformattedString


_BASE_URL = "https://piazza.com/"
_MAX_URL_LENGTH = 2_000
_URL_SCHEMES = {"http", "https", "mailto"}

_WHITESPACE = re.compile(r"\s+")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_UNSAFE_URL_CHARACTER = re.compile(r"[\s\x00-\x1f\x7f]")
# Named tags only: a generic match would treat ``vector<int>`` as HTML.
_HTML_TAG = re.compile(
    r"</?(?:a|b|blockquote|br|code|div|em|h[1-6]|i|img|li|ol|p|pre|script|span"
    r"|strong|style|sub|sup|table|tbody|td|th|thead|tr|tt|u|ul)"
    r"(?:\s[^<>]*)?/?>",
    re.IGNORECASE,
)
_BLOCK_TAGS = {
    "article",
    "blockquote",
    "div",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "p",
    "section",
    "table",
}
_MARKDOWN_IMAGE = re.compile(r"!\[([^\[\]\n]*)\]\(")
_FENCE_LINE = re.compile(r"([ \t]*)(`{3,}|~{3,})(.*)")

# Stand-ins used while HTML whitespace is collapsed. Input cannot contain them
# because control characters are removed from all text first.
_CODE_BLOCK = re.compile("\x00(\\d+)\x00")
_KEPT_SPACE = "\x01"


def render_inline(value: object) -> str | None:
    """Return text on a single line, or ``None`` when there is none."""
    if not isinstance(value, str):
        return None
    soup = BeautifulSoup(value, "html.parser")
    for element in soup(["script", "style"]):
        element.decompose()
    return _one_line(soup.get_text(" ", strip=True)) or None


def render_block(value: object) -> str | None:
    """Return Markdown-style text that keeps code, lists, and links."""
    if not isinstance(value, str):
        return None
    text = _CONTROL.sub("", value)
    wrapped = text.strip()
    lowered = wrapped.lower()
    if lowered.startswith("<md>") and (
        lowered.endswith("</md>") or "</md>" not in lowered
    ):
        end = -5 if lowered.endswith("</md>") else None
        return _render_markdown(wrapped[4:end])
    if not _HTML_TAG.search(text):
        return _render_markdown(text)
    try:
        return _HtmlRenderer().render(text)
    except RecursionError:
        # Absurdly nested markup must not make the whole post unreadable.
        return render_inline(text)


def truncate_block(text: str, limit: int) -> str:
    """Cut text to ``limit`` characters without leaving a code fence open."""
    if len(text) <= limit:
        return text
    cut = text[:limit].rstrip()
    opened = _open_fence(cut)
    if opened is None:
        return cut
    fence_start, closing = opened
    shorter = text[: max(0, limit - len(closing) - 1)].rstrip()
    if _open_fence(shorter) == opened:
        return f"{shorter}\n{closing}"
    # There is no room for the fence, so leave the code block out.
    return text[:fence_start].rstrip()


def _one_line(text: str) -> str:
    return _WHITESPACE.sub(" ", text).strip()


def _fence_after(line: str, fence: str | None) -> str | None:
    """Return the code fence that is open after ``line``, if any."""
    match = _FENCE_LINE.fullmatch(line)
    if match is None:
        return fence
    marker, rest = match.group(2), match.group(3)
    if fence is None:
        # A backtick after the marker makes it inline code, not a fence.
        return None if marker[0] == "`" and "`" in rest else marker
    closes = (
        marker[0] == fence[0] and len(marker) >= len(fence) and not rest.strip()
    )
    return None if closes else fence


def _open_fence(text: str) -> tuple[int, str] | None:
    """Return the start and closing line of a fence left open in ``text``."""
    fence = None
    opened = None
    position = 0
    for line in text.split("\n"):
        updated = _fence_after(line, fence)
        if updated is None:
            opened = None
        elif fence is None:
            indent = line[: len(line) - len(line.lstrip(" \t"))]
            opened = (position, indent + updated)
        fence = updated
        position += len(line) + 1
    return opened


def _defuse_images(text: str) -> str:
    """Rewrite image syntax, which clients may load without being asked."""
    text = _MARKDOWN_IMAGE.sub(
        lambda match: (
            f"[image: {match.group(1)}](" if match.group(1) else "[image]("
        ),
        text,
    )
    return text.replace("![", "! [")


def _render_markdown(source: str) -> str | None:
    text = html.unescape(source).replace("\r\n", "\n").replace("\r", "\n")
    lines = []
    fence = None
    for line in _CONTROL.sub("", text).split("\n"):
        updated = _fence_after(line, fence)
        if fence is None and updated is None:
            line = _defuse_images(line)
        fence = updated
        lines.append(line.rstrip())
    rendered = "\n".join(lines).strip("\n")
    return rendered if rendered.strip() else None


def _safe_url(value: object) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        url = urljoin(_BASE_URL, value.strip())
        scheme = urlsplit(url).scheme
    except ValueError:
        return None
    if (
        scheme not in _URL_SCHEMES
        or len(url) > _MAX_URL_LENGTH
        or _UNSAFE_URL_CHARACTER.search(url)
    ):
        return None
    return url.replace("(", "%28").replace(")", "%29")


class _HtmlRenderer:
    """Render one HTML fragment; holds its code blocks while text is tidied."""

    def __init__(self) -> None:
        self._code_blocks: list[str] = []

    def render(self, source: str) -> str | None:
        soup = BeautifulSoup(source, "html.parser")
        for element in soup(["script", "style"]):
            element.decompose()
        text = _defuse_images(self._tidy(self._children(soup)))
        text = text.replace(_KEPT_SPACE, " ")
        return _CODE_BLOCK.sub(self._restore_code_block, text) or None

    def _restore_code_block(self, match: re.Match[str]) -> str:
        """Insert a code block, indented to match the list item around it."""
        line_start = match.string.rfind("\n", 0, match.start()) + 1
        indent = " " * (match.start() - line_start)
        return self._code_blocks[int(match.group(1))].replace(
            "\n", f"\n{indent}"
        )

    @staticmethod
    def _tidy(text: str) -> str:
        text = re.sub(r" +", " ", text)
        text = re.sub(r" ?\n ?", "\n", text)
        return re.sub(r"\n{3,}", "\n\n", text).strip()

    def _children(self, tag: Tag) -> str:
        return "".join(self._node(child) for child in tag.children)

    def _node(self, node: object) -> str:
        if isinstance(node, PreformattedString):
            return ""  # Comments, doctypes, and similar non-content.
        if isinstance(node, NavigableString):
            return _WHITESPACE.sub(" ", _CONTROL.sub("", node))
        if not isinstance(node, Tag):
            return ""
        if node.name == "br":
            return "\n"
        if node.name == "pre":
            return self._pre(node)
        if node.name in {"code", "tt"}:
            return self._code(node)
        if node.name == "a":
            return self._link(node)
        if node.name == "img":
            return self._image(node)
        if node.name in {"ul", "ol"}:
            return self._list(node)
        if node.name == "li":
            return f"\n{self._item('- ', node)}\n"
        if node.name == "tr":
            return self._row(node)
        content = self._children(node)
        return f"\n\n{content}\n\n" if node.name in _BLOCK_TAGS else content

    def _pre(self, tag: Tag) -> str:
        for line_break in tag("br"):
            line_break.replace_with("\n")
        code = _CONTROL.sub("", tag.get_text())
        code = code.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
        if not code.strip():
            return ""
        longest = max((len(run) for run in re.findall(r"`+", code)), default=0)
        fence = "`" * max(3, longest + 1)
        self._code_blocks.append(f"{fence}\n{code}\n{fence}")
        return f"\n\n\x00{len(self._code_blocks) - 1}\x00\n\n"

    def _code(self, tag: Tag) -> str:
        if tag.find("pre"):
            return self._children(tag)
        for line_break in tag("br"):
            line_break.replace_with(" ")
        code = _one_line(_CONTROL.sub("", tag.get_text()))
        return f"`{code}`" if code and "`" not in code else code

    def _link(self, tag: Tag) -> str:
        content = self._children(tag)
        if _CODE_BLOCK.search(content):
            return content
        text = _one_line(content)
        url = _safe_url(tag.get("href"))
        if url is None:
            return text
        if not text or text == url:
            return url
        if tag.find("img"):
            # The image is already a link, and links cannot be nested.
            return text if f"({url})" in text else f"{text} {url}"
        return f"[{text}]({url})"

    @staticmethod
    def _image(tag: Tag) -> str:
        alt = _one_line(_CONTROL.sub("", str(tag.get("alt") or "")))
        label = f"[image: {alt}]" if alt else "[image]"
        url = _safe_url(tag.get("src"))
        return f"{label}({url})" if url else label

    def _list(self, tag: Tag) -> str:
        lines: list[str] = []
        number = 0
        indent = _KEPT_SPACE * 2
        for child in tag.children:
            if isinstance(child, Tag) and child.name == "li":
                number += 1
                marker = f"{number}. " if tag.name == "ol" else "- "
                indent = _KEPT_SPACE * len(marker)
                lines.append(self._item(marker, child))
                continue
            # Invalid but common: a nested list placed directly in its parent.
            stray = self._compact(self._node(child))
            if stray:
                lines.append(indent + stray.replace("\n", f"\n{indent}"))
        return "\n\n" + "\n".join(lines) + "\n\n"

    def _item(self, marker: str, tag: Tag) -> str:
        content = self._compact(self._children(tag))
        indent = _KEPT_SPACE * len(marker)
        return marker.replace(" ", _KEPT_SPACE) + content.replace(
            "\n", f"\n{indent}"
        )

    def _compact(self, text: str) -> str:
        return re.sub(r"\n{2,}", "\n", self._tidy(text))

    def _row(self, tag: Tag) -> str:
        cells = [
            self._children(child)
            for child in tag.children
            if isinstance(child, Tag)
        ]
        if any(_CODE_BLOCK.search(cell) for cell in cells):
            return "\n\n".join(cells)
        return " | ".join(_one_line(cell) for cell in cells) + "\n"
