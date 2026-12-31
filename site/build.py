"""Build the harbor and crawlable repository documentation using only the standard library.

The scene's features and release follow README.md, docs/features.md, and CHANGELOG.md.
README.md, SETUP.md, and docs/*.md also become HTML guides under /docs.
"""

import html
import json
import posixpath
import re
import shutil
import sys
import textwrap
from datetime import date as Date
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit

HARBOR = Path(__file__).resolve().parent
ROOT = HARBOR.parent
REPO = "https://github.com/i098/Crewship"
ORIGIN = "https://crewship.si"
MARK = "<!-- points: site/build.py fills this list from README.md and CHANGELOG.md -->"
# Maintainer pages stay published and linked from /docs but are omitted from sitemap.xml.
UNLISTED = {"/docs/default-config", "/docs/validation-postmortems", "/docs/usage"}

# Each Features link maps to its scene object; unmapped docs share a summary and index link.
SCENE = {
    "docs/configuration.md": ("helm", "The helm"),
    "docs/dependencies.md": ("hold", "The cargo hold"),
    "docs/fleet-guards.md": ("lantern", "The bow lantern"),
    "docs/rex.md": ("nest", "The crow's nest"),
    "docs/upgrade-rex.md": ("spyglass", "The spyglass"),
    "docs/omp.md": ("mast", "The mast"),
    "docs/chat.md": ("antenna", "The radio mast"),
    "docs/imessage.md": ("bell", "The ship's bell"),
    "docs/capacity.md": ("barrels", "The barrels"),
    "docs/architecture.md": ("lighthouse", "The lighthouse"),
    "docs/recovery.md": ("lifeboat", "The lifeboat"),
    "docs/security.md": ("cabin", "The cabin"),
    "docs/secrets.md": ("strongbox", "The strongbox"),
    "docs/google-workspace.md": ("mailbox", "The mailbox"),
    "docs/agent-host-move.md": ("tender", "The tender"),
}

GUIDE_GROUPS = {
    "Start here": "readme features install setup configuration default-config",
    "Run the crew": "omp rex upgrade-rex herdr runner-up board github-board github-webhook jj usage",
    "Talk to it": "chat imessage google-workspace",
    "Keep it safe": "security gateway secrets fleet-guards",
    "Look after the host": "capacity recovery agent-host-move project-databases forgejo",
    "How it is built": "architecture dependencies review-evidence validation-postmortems",
}
BAR = '<header class="bar"></header>'


def page_bar(route):
    def current(href):
        if route == href:
            return ' aria-current="page"'
        return ' aria-current="true"' if route.startswith(href + "/") else ""

    links = "".join(
        f'<a href="{href}"{current(href)}>{name}</a>'
        for href, name in (("/about", "About"), ("/docs", "Docs"), ("/changelog", "What's new"), (REPO, "GitHub"))
    )
    return (
        '<header class="bar"><a class="home" href="/" aria-label="Crewship, back to the harbor">'
        '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M13.5 8H2.6M7 3.4 2.4 8 7 12.6"/></svg>'
        f'<span>Crewship</span></a><nav aria-label="Site">{links}</nav></header>'
    )


def features(readme, index=""):
    """(title, link, description) for each Features link: README highlights (and the links inside
    them), the docs/features.md list given as `index`, and the More docs row."""
    section = readme.split("\n## Features\n", 1)[1].split("\n## ", 1)[0]
    rows = re.findall(r"^- \*{0,2}\[([^\]]+)\]\(([^)]+)\):\*{0,2} (.+)$", section, re.M)
    rows += [
        (title, link, desc)
        for _, _, desc in rows
        for title, link in re.findall(r"\[([^\]]+)\]\(([^)]+)\)", desc)
    ]
    # The list sits in docs/, so its links are relative to it. It only gives scene objects their
    # entry; its other rows stay out of the docs board's sign.
    rows.extend(
        (title, link, desc)
        for title, link, desc in (
            (title, posixpath.normpath(f"docs/{link}"), desc)
            for title, link, desc in re.findall(
                r"^- \[([^\]]+)\]\(([^)]+)\): (.+)$", index, re.M
            )
        )
        if link in SCENE
    )
    more_docs = readme.split("\n## More docs\n", 1)[1].split("\n## ", 1)[0]
    rows.extend(
        (title, link, "Documentation")
        for title, link in re.findall(r"^- \[([^\]]+)\]\(([^)]+)\)$", more_docs, re.M)
    )
    return rows


def inline(text, limit=None):
    """Markdown inline text as HTML: links become their words, code spans stay code."""
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text).replace("**", "")
    if limit and len(text) > limit:
        text = text[: limit - 1].rsplit(" ", 1)[0] + "\u2026"
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", html.escape(text, quote=False))


def first_sentence(markdown):
    prose = next(p for p in markdown.split("\n\n") if p.strip() and p.strip()[0] not in "#<[!|>`-")
    return " ".join(prose.replace("**", "").split()).split(". ", 1)[0].rstrip(".") + "."


def points(readme, changelog, index=""):
    """(spot, title, href, body HTML) for every point of interest."""
    rows, extra = [], []
    for title, link, desc in features(readme, index):
        href = site_href(link)
        if link in SCENE:
            rows.append((SCENE[link][0], title, href, inline(desc, 52)))
        else:
            print(
                f"harbor: no scene object for {link}; listing it on the docs board", file=sys.stderr
            )
            url = f"{REPO}/{link[len('../../') :]}" if link.startswith("../../") else href
            extra.append(
                (
                    title.removeprefix("Private ")
                    .removeprefix("Shared ")
                    .replace("Browser ladder", "Browsers")
                    .lower(),
                    url,
                )
            )
    if extra:
        links = ", ".join(
            f'<a target="_blank" rel="noopener" href="{html.escape(url)}">{html.escape(name)}</a>'
            for name, url in extra
        )
        rows.append(("docsboard", "More docs", f"{REPO}#features", links))
    version = re.search(r"^## \[(\d[^\]]*)\]", changelog, re.M).group(1)
    quick = readme.split("\n## Quick start\n", 1)[1]
    rows += [
        (
            "gangway",
            "Quick start",
            f"{REPO}#quick-start",
            inline(first_sentence(quick), 52),
        ),
        (
            "sign",
            "Crewship on GitHub",
            REPO,
            inline(first_sentence(readme), 52),
        ),
        (
            "office",
            f"Releases (v{version})",
            f"{REPO}/releases",
            f"The latest release is v{version}.",
        ),
        (
            "how",
            "How this is built",
            "/how",
            "How the text scene works.",
        ),
    ]
    return rows


def doc_routes():
    """One stable URL per published source; keep nested developer docs on GitHub."""
    sources = [ROOT / "README.md", ROOT / "SETUP.md", *sorted((ROOT / "docs").glob("*.md"))]
    return {p.relative_to(ROOT).as_posix(): f"/docs/{p.stem.lower()}" for p in sources}


def site_href(link):
    """The crewship.si page for a published repository doc, else its GitHub page."""
    path, hash_, fragment = link.partition("#")
    route = doc_routes().get(path)
    return route + hash_ + fragment if route else f"{REPO}/blob/main/{link}"


def doc_link(link, source, routes, image=False):
    """Resolve links from their Markdown location, not from the generated HTML path."""
    parsed = urlsplit(html.unescape(link))
    if parsed.scheme or parsed.netloc:
        return link if parsed.scheme.lower() in ("http", "https", "mailto", "") else "#"
    if not parsed.path:
        return link
    path = posixpath.normpath(posixpath.join(posixpath.dirname(source), unquote(parsed.path)))
    if not image and path in routes:
        return urlunsplit(("", "", routes[path], parsed.query, parsed.fragment))
    base = "https://raw.githubusercontent.com/i098/Crewship/main/" if image else f"{REPO}/blob/main/"
    return urljoin(base + source, link)


INLINE = re.compile(
    r"\\[\\`*_{}\[\]()#+.!|>-]"
    r"|(?P<ticks>`+)(?P<code>.+?)(?P=ticks)(?!`)"
    r"|(?P<image>!?)\[(?P<label>(?:[^\[\]]|\[[^\[\]]*\])*)\]"
    r'\((?P<url><[^>]+>|(?:\\.|[^()\s]|\([^()]*\))+)(?:\s+"[^"]*")?\)'
    r"|(?P<auto><(?:https?://|mailto:)[^>]+>)"
    r"|(?P<strong>\*\*|__)(?P<bold>.+?)(?P=strong)"
    r"|(?P<em>\*|(?<!\w)_)(?P<italic>.+?)(?P=em)(?!\w)"
)


def doc_inline(text, source, routes):
    parts, end = [], 0
    for match in INLINE.finditer(text):
        parts.append(html.escape(text[end : match.start()]))
        if match.group("code") is not None:
            value = f'<code>{html.escape(match["code"])}</code>'
        elif match.group("url") is not None:
            url = doc_link(match["url"].strip("<>"), source, routes, bool(match["image"]))
            if match["image"]:
                value = (
                    f'<img src="{html.escape(url)}" alt="{html.escape(match["label"])}"'
                    ' loading="lazy">'
                )
            else:
                value = f'<a href="{html.escape(url)}">{doc_inline(match["label"], source, routes)}</a>'
        elif match.group("auto") is not None:
            url = match["auto"][1:-1]
            value = f'<a href="{html.escape(doc_link(url, source, routes))}">{html.escape(url)}</a>'
        elif match.group("bold") is not None:
            value = f'<strong>{doc_inline(match["bold"], source, routes)}</strong>'
        elif match.group("italic") is not None:
            value = f'<em>{doc_inline(match["italic"], source, routes)}</em>'
        else:
            value = html.escape(match[0][1:])
        parts.append(value)
        end = match.end()
    parts.append(html.escape(text[end:]))
    return "".join(parts)


class DocHTML(HTMLParser):
    """Keep repository pictures and links, never arbitrary HTML or event attributes."""

    def __init__(self, source, routes):
        super().__init__()
        self.source, self.routes, self.parts = source, routes, []

    def handle_starttag(self, tag, attrs):
        allowed = {
            "a": ("href",),
            "picture": (),
            "source": ("srcset", "media"),
            "img": ("src", "alt"),
            "br": (),
        }
        if tag == "div":
            return
        if tag not in allowed:
            self.parts.append(html.escape(self.get_starttag_text()))
            return
        safe = []
        for key, value in attrs:
            if key not in allowed[tag] or value is None:
                continue
            if key in ("href", "src", "srcset"):
                value = doc_link(value, self.source, self.routes, key != "href")
            safe.append(f' {key}="{html.escape(value)}"')
        if tag == "img":
            safe.append(' loading="lazy"')
        self.parts.append(f"<{tag}{''.join(safe)}>")

    def handle_endtag(self, tag):
        if tag in ("a", "picture"):
            self.parts.append(f"</{tag}>")
        elif tag not in ("div", "source", "img", "br"):
            self.parts.append(html.escape(f"</{tag}>"))

    def handle_data(self, data):
        self.parts.append(html.escape(data))


FENCE = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")
HEADING = re.compile(r"^ {0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
HTML_HEADING = re.compile(r"<h([1-6])(?:\s[^>]*)?>(.*?)</h\1>", re.I)
LIST = re.compile(r"^(\s*)([-+*]|\d+[.)])\s+(.+)$")
RAW_HTML = re.compile(r"</?(?:a|div|picture|source|img|br)\b", re.I)
RULE = re.compile(r"^ {0,3}(?:-{3,}|\*{3,}|_{3,})\s*$")


def plain_text(markup):
    return " ".join(html.unescape(re.sub(r"<[^>]*>", "", markup)).split())


def table_cells(line):
    return [
        cell.replace(r"\|", "|")
        for cell in re.split(r"(?<!\\)\|", line.strip().removeprefix("|").removesuffix("|"))
    ]


def _table_at(lines, index):
    return (
        index + 1 < len(lines)
        and "|" in lines[index]
        and all(re.fullmatch(r"\s*:?-{3,}:?\s*", c) for c in table_cells(lines[index + 1]))
    )


def _block_at(lines, index):
    line = lines[index].strip()
    return (
        FENCE.match(line) or HEADING.match(line) or HTML_HEADING.fullmatch(line)
        or LIST.match(lines[index]) or line.startswith((">", "<!--"))
        or RAW_HTML.match(line) or RULE.fullmatch(line) or _table_at(lines, index)
    )


def _fenced_block(lines, i, fence):
    code = []
    closing = rf"\s*{re.escape(fence[1][0])}{{{len(fence[1])},}}\s*"
    while i < len(lines) and not re.fullmatch(closing, lines[i]):
        code.append(lines[i])
        i += 1
    language = re.sub(r"[^a-zA-Z0-9_+-]", "", fence[2].strip().split(" ")[0])
    body = f'<pre><code class="language-{language}">'
    return body + html.escape("\n".join(code) + "\n") + "</code></pre>", i + 1


def _heading_block(heading, source, routes, headings):
    level = len(heading[1]) if heading[1].startswith("#") else int(heading[1])
    text = doc_inline(heading[2], source, routes)
    slug = re.sub(r"[^\w\s-]", "", plain_text(text).lower()).strip()
    slug = re.sub(r"\s", "-", slug)
    number = headings.get(slug, 0)
    headings[slug] = number + 1
    anchor = f"{slug}-{number}" if number else slug
    return f'<h{level} id="{html.escape(anchor)}">{text}</h{level}>'


def _quoted_block(lines, i, source, routes, headings):
    quote = [re.sub(r"^>\s?", "", lines[i].strip())]
    i += 1
    while i < len(lines) and lines[i].lstrip().startswith(">"):
        quote.append(re.sub(r"^\s*>\s?", "", lines[i]))
        i += 1
    body = render_markdown("\n".join(quote), source, routes, headings)
    return "<blockquote>" + body + "</blockquote>", i


def _list_block(lines, i, source, routes, headings):
    first = LIST.match(lines[i])
    ordered = first[2][0].isdigit()
    tag = "ol" if ordered else "ul"
    start = f' start="{int(first[2][:-1])}"' if ordered else ""
    output = [f"<{tag}{start}>"]
    indent = len(first[1])
    while i < len(lines):
        item = LIST.match(lines[i])
        if not item or len(item[1]) != indent or item[2][0].isdigit() != ordered:
            break
        width = item.start(3)
        content = [item[3]]
        i += 1
        while i < len(lines):
            next_line = lines[i]
            if next_line.strip() and len(next_line) - len(next_line.lstrip()) <= indent:
                break
            content.append(next_line[width:])
            i += 1
        output.append(
            "<li>" + render_markdown("\n".join(content), source, routes, headings) + "</li>"
        )
    return "\n".join([*output, f"</{tag}>"]), i


def _table_block(lines, i, source, routes):
    output = ['<div class="scroll"><table><thead><tr>']
    output.extend(
        f"<th>{doc_inline(c.strip(), source, routes)}</th>" for c in table_cells(lines[i].strip())
    )
    output.append("</tr></thead><tbody>")
    i += 2
    while i < len(lines) and "|" in lines[i] and lines[i].strip():
        output.append("<tr>")
        output.extend(f"<td>{doc_inline(c.strip(), source, routes)}</td>" for c in table_cells(lines[i]))
        output.append("</tr>")
        i += 1
    return "\n".join([*output, "</tbody></table></div>"]), i


def _paragraph_block(lines, i, source, routes):
    paragraph = [lines[i].strip()]
    i += 1
    while i < len(lines) and lines[i].strip() and not _block_at(lines, i):
        paragraph.append(lines[i].strip())
        i += 1
    return f'<p>{doc_inline(" ".join(paragraph), source, routes)}</p>', i


def _render_block(lines, i, source, routes, headings):
    line = lines[i].strip()
    if fence := FENCE.match(line):
        return _fenced_block(lines, i + 1, fence)
    if line.startswith("<!--"):
        i += 1
        while "-->" not in line and i < len(lines):
            line = lines[i]
            i += 1
        return "", i
    if (heading := HEADING.match(line)) or (heading := HTML_HEADING.fullmatch(line)):
        return _heading_block(heading, source, routes, headings), i + 1
    if RULE.fullmatch(line):
        return "<hr>", i + 1
    if line.startswith(">"):
        return _quoted_block(lines, i, source, routes, headings)
    if LIST.match(lines[i]):
        return _list_block(lines, i, source, routes, headings)
    if _table_at(lines, i):
        return _table_block(lines, i, source, routes)
    if RAW_HTML.match(line):
        raw = DocHTML(source, routes)
        raw.feed(line)
        return "".join(raw.parts), i + 1
    return _paragraph_block(lines, i, source, routes)


def render_markdown(markdown, source, routes, headings=None):
    """Render the repository's Markdown subset, including nested lists and safe pictures."""
    headings = {} if headings is None else headings
    lines, output, i = markdown.splitlines(), [], 0
    while i < len(lines):
        if not lines[i].strip():
            i += 1
            continue
        block, i = _render_block(lines, i, source, routes, headings)
        output.append(block)
    return "\n".join(output)


def doc_page(title, description, route, body, source=None):
    canonical = ORIGIN + route
    crumbs = [("Crewship", ORIGIN + "/"), ("Documentation", ORIGIN + "/docs")]
    if source:
        crumbs.append((title, canonical))
    structured = json.dumps({
        "@context": "https://schema.org", "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": i, "name": name, "item": url}
            for i, (name, url) in enumerate(crumbs, 1)
        ],
    }, ensure_ascii=False).replace("<", "\\u003c")
    footer = (
        '<footer><p><a href="/docs">All documentation</a> · '
        f'<a href="{REPO}/blob/main/{html.escape(source)}">View Markdown source</a></p></footer>'
        if source else ""
    )
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>{html.escape(title)} - Crewship docs</title>
<meta name="description" content="{html.escape(description)}">
<link rel="canonical" href="{canonical}">
<meta property="og:type" content="article">
<meta property="og:url" content="{canonical}">
<meta property="og:title" content="{html.escape(title)} - Crewship docs">
<meta property="og:description" content="{html.escape(description)}">
<meta property="og:image" content="{ORIGIN}/og.png">
<meta name="twitter:card" content="summary_large_image">
<meta name="theme-color" content="#eef4f2">
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<link rel="stylesheet" href="/look.css">
<link rel="stylesheet" href="/pages.css">
<script type="application/ld+json">{structured}</script>{"" if source else '<script src="/pages.js" defer></script>'}
</head>
<body class="cs">
{page_bar(route)}
{f'<main class="prose">{body}</main>' if source else f"<main>{body}</main>"}
{footer}
</body>
</html>
"""


def build_docs(dist):
    routes, entries = doc_routes(), {}
    (dist / "docs").mkdir()
    for source, route in routes.items():
        body = render_markdown((ROOT / source).read_text(), source, routes)
        heading = re.search(r"<h1\b[^>]*>(.*?)</h1>", body, re.S)
        title = plain_text(heading[1]) if heading else Path(source).stem
        title = "Crewship overview" if source == "README.md" else re.sub(r"^[\W_]+", "", title)
        paragraphs = [
            t
            for p in re.findall(r"<p>(.*?)</p>", body, re.S)
            if (t := plain_text(p)) and " · " not in t
        ]
        description = paragraphs.pop(0) if paragraphs else title
        while len(description) < 70 and paragraphs:  # a one-line first paragraph is too thin for a snippet
            description += " " + paragraphs.pop(0)
        if len(description) > 160:
            description = description[:157].rsplit(" ", 1)[0] + "..."
        (dist / f"{route.lstrip('/')}.html").write_text(
            doc_page(title, description, route, body, source)
        )
        summary = re.match(r".{18,150}?[.!?](?=\s|$)", description.removesuffix("..."))
        words = " ".join([title, description, *(plain_text(h) for h in re.findall(r"<h[2-6][^>]*>(.*?)</h", body))]).lower()
        entries[route.removeprefix("/docs/")] = (
            f'<li data-find="{html.escape(words)}"><a href="{route}">'
            f'<b>{html.escape(title.removesuffix(" (for an AI agent)"))}</b> '
            f'<span>{html.escape(summary[0] if summary else textwrap.shorten(description, 120, placeholder="…"))}</span></a></li>'
        )
    description = "Crewship guides for installation, configuration, coding agents, and host operations."
    groups = {name: slugs.split() for name, slugs in GUIDE_GROUPS.items()}
    groups["How it is built"] += entries.keys() - set(sum(groups.values(), []))
    sections = "\n".join(
        f'<section class="group"><div><h2>{name} <span>{len(found)}</span></h2><ul>' + "\n".join(found) + "</ul></div></section>"
        for name, slugs in groups.items()
        if (found := [entries[slug] for slug in slugs if slug in entries])
    )
    index = f"""<h1 id="documentation">Crewship documentation</h1>
<p class="lead">Guides for setup, agents, safety and the host.</p>
<search class="find"><label for="find">Find a guide</label><input id="find" type="search" autocomplete="off" spellcheck="false" placeholder="Type a word, such as backup"><output for="find">{len(entries)} guides</output></search>
<div class="groups">{sections}</div>
<p class="none" hidden>No guide has that word. Try a shorter one.</p>"""
    (dist / "docs.html").write_text(doc_page("Documentation", description, "/docs", index))
    urls = ["/", "/how", "/about", "/changelog", "/docs", *(r for r in routes.values() if r not in UNLISTED)]
    (dist / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "".join(f"  <url><loc>{ORIGIN}{url}</loc></url>\n" for url in urls)
        + "</urlset>\n"
    )


KINDS = ("Added", "Changed", "Deprecated", "Removed", "Fixed", "Security")
ISSUE = re.compile(r"\s*\(?\[#(\d+)\]\([^)]*\)\)?")


def note(lines):
    """(HTML, issue) for one entry: its first line, with the issue link split off."""
    issue = ISSUE.search(" ".join(lines))
    return inline(ISSUE.sub("", lines[0])), issue and issue[1]


def release_notes(markdown):
    """[(version, date, {kind: [note]})] for every released version in CHANGELOG.md, newest first."""
    releases, kind = [], None
    for line in markdown.splitlines():
        if head := re.match(r"## \[([^\]]+)\](?: - (\S+))?$", line):
            releases.append((head[1], head[2], {}))
            kind = None
        elif releases and (h := re.match(r"### (\w+)$", line)):
            kind = h[1]
        elif releases and kind and line.startswith("- "):
            releases[-1][2].setdefault(kind, []).append([line[2:]])
        elif releases and kind and line.startswith("  ") and releases[-1][2][kind]:
            releases[-1][2][kind][-1].append(line.strip())
    return [(v, d, {k: [note(n) for n in ns] for k, ns in kinds.items()}) for v, d, kinds in releases if v != "Unreleased"]


def fragment_notes(directory):
    """{kind: [note]} for the unreleased fragments, newest issue first."""
    found = []
    for path in directory.glob("*.md"):
        text = path.read_text().strip()
        if (m := re.fullmatch(r"(\d+)\.(\w+)\.md", path.name)) and text:
            found.append((int(m[1]), m[2].capitalize(), text.splitlines()[0]))
    kinds = {}
    for number, kind, text in sorted(found, reverse=True):
        kinds.setdefault(kind, []).append((inline(text), str(number)))
    return kinds


def release_name(version):
    return "Coming next" if version == "Unreleased" else html.escape(version)


def release_html(version, date, kinds, href=None, opened=False):
    if date:
        day = Date.fromisoformat(date)
        stamp = f'<time class="when" datetime="{date}">{day.day} {day:%B %Y}</time>'
    else:
        stamp = '<span class="when">Not released yet</span>'
    shown = [kind for kind in KINDS if kinds.get(kind)]
    totals = " ".join(f"<span>{len(kinds[kind])} {kind.lower()}</span>" for kind in shown)
    groups = "".join(
        f'<section data-kind="{kind.lower()}"><h3>{kind}</h3><ul>'
        + "".join(
            f"<li>{text}"
            + (f' <a href="{REPO}/issues/{issue}">#{issue}</a>' if issue else "")
            + "</li>"
            for text, issue in kinds[kind]
        )
        + "</ul></section>"
        for kind in shown
    )
    link = f'<p><a href="{html.escape(href)}">{html.escape(version)} on GitHub</a></p>' if href else ""
    return (
        f'<details class="release"{" open" if opened else ""}><summary><h2>{release_name(version)}</h2> {stamp} '
        f'<span class="sum">{totals}</span></summary><div class="notes" id="{version.lower()}">{groups}{link}</div></details>'
    )


def changelog_page(unreleased, releases, tags):
    canonical = ORIGIN + "/changelog"
    description = "What changed in each Crewship release, with the changes that have not shipped yet."
    listed = ([("Unreleased", None, unreleased)] if unreleased else []) + releases
    sections = "".join(release_html(v, d, k, tags.get(v), v == releases[0][0]) for v, d, k in listed)
    versions = "".join(f'<li><a href="#{v.lower()}">{release_name(v)}</a></li>' for v, _, _ in listed)
    kinds = "".join(
        f'<button type="button" data-kind="{kind.lower()}" aria-pressed="{str(kind == "All").lower()}">{kind}</button>'
        for kind in ("All", "Added", "Changed", "Fixed", "Security")
    )
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>What's new - Crewship</title>
<meta name="description" content="{description}">
<link rel="canonical" href="{canonical}">
<meta property="og:type" content="website">
<meta property="og:url" content="{canonical}">
<meta property="og:title" content="What's new - Crewship">
<meta property="og:description" content="{description}">
<meta property="og:image" content="{ORIGIN}/og.png">
<meta name="twitter:card" content="summary_large_image">
<meta name="theme-color" content="#eef4f2">
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<link rel="stylesheet" href="/look.css">
<link rel="stylesheet" href="/pages.css">
<script src="/pages.js" defer></script>
</head>
<body class="cs">
{page_bar("/changelog")}
<main>
<h1>What's new</h1>
<p class="lead">Every version of Crewship, newest first.</p>
<div class="tabs" role="group" aria-label="Show">{kinds}</div>
<output class="said"></output>
<div class="cols">
<nav class="side" aria-labelledby="versions"><h2 id="versions">Versions</h2><ul>{versions}</ul></nav>
<div>{sections}</div>
</div>
</main>
<footer><p><a href="{REPO}/blob/main/CHANGELOG.md">Full changelog on GitHub</a></p></footer>
</body>
</html>
"""


def build_changelog(dist):
    text = (ROOT / "CHANGELOG.md").read_text()
    tags = dict(re.findall(r"^\[([^\]]+)\]: (https://\S+/releases/tag/\S+)$", text, re.M))
    page = changelog_page(fragment_notes(ROOT / "changelog.d"), release_notes(text), tags)
    (dist / "changelog.html").write_text(page)


def build(dist=HARBOR / "dist"):
    readme = (ROOT / "README.md").read_text()
    changelog = (ROOT / "CHANGELOG.md").read_text()
    index = (ROOT / "docs/features.md").read_text()
    items = "\n".join(
        f'      <li data-spot="{spot}"{" data-doc" if "/blob/main/" in href or href.startswith("/docs/") else ""}>'
        f'<a target="_blank" rel="noopener" href="{href}">'
        f"{html.escape(title)}</a><p>{body}</p></li>"
        for spot, title, href, body in points(readme, changelog, index)
    )
    shutil.rmtree(dist, ignore_errors=True)
    shutil.copytree(HARBOR / "public", dist)
    page = dist / "index.html"
    page.write_text(page.read_text().replace(MARK, items))
    for name in ("about", "how", "404"):
        page = dist / f"{name}.html"
        page.write_text(page.read_text().replace(BAR, page_bar(f"/{name}")))
    build_docs(dist)
    build_changelog(dist)
    return dist


if __name__ == "__main__":
    print(build())
