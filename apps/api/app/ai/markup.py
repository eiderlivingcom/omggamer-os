"""AI descriptions: keep them customer-facing and turn their Markdown into the store's HTML.

Models (and long master prompts) often put SEO metadata, keyword lists, internal-linking ideas and
research notes inside the description, and write Markdown (#, **, tables). On the store that shows up as
raw symbols with no real headings. These helpers move the SEO values to their own fields, drop the notes
that are not for customers, and render the rest as clean HTML: h2/h3/h4, paragraphs, lists and tables.
"""

import html
import re

# "- **SEO Title:** ..." style lines -> the SEO field they belong to (None: dropped, not kept anywhere).
_META_LINE = re.compile(
    r"^[\s\-*\u2022\u2013\u2014+>]*\**\s*(?P<label>seo title|meta title|title tag|meta description|"
    r"primary keyword|focus keyword|"
    r"main keyword|secondary keywords?|long[- ]tail keywords?|lsi keywords?|related keywords?|keywords?|"
    r"search intent|url slug|slug|suggested url|canonical|target audience|word count|reading level)"
    r"\s*\**\s*[:\uff1a]\s*\**\s*(?P<value>.*?)\s*\**\s*$",
    re.IGNORECASE,
)
_META_FIELD = {
    "seo title": "meta_title",
    "meta title": "meta_title",
    "title tag": "meta_title",
    "meta description": "meta_description",
    "primary keyword": "focus_keyword",
    "focus keyword": "focus_keyword",
    "main keyword": "focus_keyword",
}

# Sections that are notes for the writer or SEO team, not product copy.
_DROP_SECTION = re.compile(
    r"\b(seo|metadata|meta data|keywords?|search intent|internal link\w*|linking|backlinks?|research|"
    r"fact[- ]?check\w*|sources?|references?|citations?|editor'?s? notes?|writer'?s? notes?|notes for|"
    r"schema|structured data|content brief|word count|outline)\b",
    re.IGNORECASE,
)
_HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
_RULE = re.compile(r"^\s*([-*_\u2014\u2013=]\s*){1,}$")
_BULLET = re.compile(r"^\s*(?:[-*\u2022+\u2013\u2014])\s+(.*)$")
_ORDERED = re.compile(r"^\s*\d{1,2}[.)]\s+(.*)$")
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def _plain(text: str) -> str:
    """Heading/label text without Markdown emphasis, numbering or trailing colon."""
    t = re.sub(r"[*_`]+", "", text).strip()
    t = re.sub(r"^\d{1,2}[.)]\s*", "", t)
    return t.rstrip(":").strip()


def split_seo(text: str) -> tuple[str, dict[str, str]]:
    """Take SEO metadata lines out of a description. Returns the remaining text and the values found
    (meta_title, meta_description, focus_keyword) so they can fill those fields when they are empty."""
    found: dict[str, str] = {}
    kept: list[str] = []
    for line in (text or "").splitlines():
        m = _META_LINE.match(line)
        if m:
            field = _META_FIELD.get(m.group("label").lower())
            value = _plain(m.group("value")).strip("\"'“”")
            if field and value and field not in found:
                found[field] = value
            continue
        kept.append(line)
    return "\n".join(kept), found


def clean_description(text: str) -> str:
    """Customer-facing Markdown: no SEO/notes sections, no H1 (the product name is the page's H1), no rules,
    numbered headings without numbers, and no heading repeated straight under its parent."""
    text, _ = split_seo(text)
    lines = text.replace("\r\n", "\n").splitlines()
    out: list[str] = []
    drop_level = 0  # inside a dropped section until a heading of this level or higher
    last_heading = ""
    for line in lines:
        h = _HEADING.match(line)
        if h:
            level, title = len(h.group(1)), _plain(h.group(2))
            if drop_level and level > drop_level:
                continue
            drop_level = 0
            if level == 1 or not title:
                continue
            if _DROP_SECTION.search(title):
                drop_level = level
                continue
            if title.lower() == last_heading:
                continue  # "## 1. Game Overview" followed by "### Game Overview"
            last_heading = title.lower()
            out.append(f"{'#' * level} {title}")
            continue
        if drop_level:
            continue
        if _RULE.match(line) and line.strip():
            continue
        if line.strip():
            last_heading = ""
        out.append(line.rstrip())
    cleaned = re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()
    return cleaned


def _inline(text: str) -> str:
    t = html.escape(text.strip(), quote=False)
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)  # links: keep the words (model-made URLs are not trusted)
    t = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: f"<strong>{m.group(1) or m.group(2)}</strong>", t)
    t = re.sub(r"(?<![*\w])\*(?!\s)(.+?)(?<!\s)\*(?![*\w])", r"<em>\1</em>", t)
    t = re.sub(r"`([^`]+)`", r"\1", t)
    return t.replace("**", "").strip()


def _cells(row: str) -> list[str]:
    row = row.strip()
    if row.startswith("|"):
        row = row[1:]
    if row.endswith("|"):
        row = row[:-1]
    return [c.strip() for c in row.split("|")]


def to_html(text: str) -> str:
    """Markdown (or plain paragraphs) -> safe HTML for the store. #/## -> h2, ### -> h3, deeper -> h4."""
    lines = (text or "").replace("\r\n", "\n").splitlines()
    out: list[str] = []
    para: list[str] = []
    list_tag = ""

    def flush() -> None:
        nonlocal list_tag
        if para:
            out.append(f"<p>{_inline(' '.join(para))}</p>")
            para.clear()
        if list_tag:
            out.append(f"</{list_tag}>")
            list_tag = ""

    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip() or (_RULE.match(line) and line.strip()):
            flush()
            i += 1
            continue
        h = _HEADING.match(line)
        if h:
            flush()
            level = min(4, max(2, len(h.group(1))))
            title = _inline(h.group(2))
            if title:
                out.append(f"<h{level}>{title}</h{level}>")
            i += 1
            continue
        if line.lstrip().startswith("|"):
            flush()
            rows = []
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                rows.append(lines[i])
                i += 1
            head: list[str] = []
            if len(rows) > 1 and _TABLE_SEP.match(rows[1]):
                head = _cells(rows[0])
                rows = rows[2:]
            body = [r for r in rows if not _TABLE_SEP.match(r)]
            table = ["<table>"]
            if head:
                table.append(
                    "<thead><tr>" + "".join(f"<th>{_inline(c)}</th>" for c in head) + "</tr></thead>"
                )
            table.append(
                "<tbody>"
                + "".join(
                    "<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in _cells(r)) + "</tr>" for r in body
                )
                + "</tbody></table>"
            )
            out.append("".join(table))
            continue
        b, o = _BULLET.match(line), _ORDERED.match(line)
        if b or o:
            tag = "ul" if b else "ol"
            item = (b or o).group(1)  # type: ignore[union-attr]
            if para:
                out.append(f"<p>{_inline(' '.join(para))}</p>")
                para.clear()
            if list_tag != tag:
                if list_tag:
                    out.append(f"</{list_tag}>")
                out.append(f"<{tag}>")
                list_tag = tag
            out.append(f"<li>{_inline(item)}</li>")
            i += 1
            continue
        if list_tag:
            out.append(f"</{list_tag}>")
            list_tag = ""
        para.append(line.strip())
        i += 1
    flush()
    return "".join(out)


def strip_markdown(text: str) -> str:
    """One line of plain text (FAQ answers, short fields): no Markdown symbols."""
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text or "")
    t = re.sub(r"[*_`#>]+", "", t)
    return re.sub(r"\s+", " ", t).strip()


def short_html(text: str) -> str:
    """Short description: unchanged plain text, or HTML when it uses Markdown."""
    if re.search(r"\*\*|^\s*#|^\s*[-*]\s|^\s*\|", text or "", re.MULTILINE):
        return to_html(text)
    return text or ""
