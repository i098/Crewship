"""The static site publishes harbor signs and crawlable repository documentation."""

import importlib.util
import json
import re
import struct
import xml.etree.ElementTree as ET
from collections import Counter
from functools import partial
from html import unescape
from html.parser import HTMLParser
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

ROOT = Path(__file__).parents[1]
SPEC = importlib.util.spec_from_file_location("harbor_build", ROOT / "site/build.py")
build = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(build)
SERVE_SPEC = importlib.util.spec_from_file_location("harbor_serve", ROOT / "site/serve.py")
serve = importlib.util.module_from_spec(SERVE_SPEC)
SERVE_SPEC.loader.exec_module(serve)


class Manifest(HTMLParser):
    """The built page's points of interest: their spots and every link inside them."""

    def __init__(self):
        super().__init__()
        self.spots, self.links, self.inside, self.text = [], [], False, {}

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "li" and "data-spot" in attrs:
            self.spots.append(attrs["data-spot"])
            self.text[attrs["data-spot"]] = ""
            self.inside = True
        elif tag == "a" and self.inside:
            self.links.append(attrs)

    def handle_data(self, data):
        if self.inside and self.spots:
            self.text[self.spots[-1]] += data

    def handle_endtag(self, tag):
        if tag == "li":
            self.inside = False


def built(tmp_path, monkeypatch, readme, index=None):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "README.md").write_text(readme)
    (root / "SETUP.md").write_text((ROOT / "SETUP.md").read_text())
    (root / "CHANGELOG.md").write_text((ROOT / "CHANGELOG.md").read_text())
    (root / "docs").mkdir()
    (root / "docs/features.md").write_text(
        (ROOT / "docs/features.md").read_text() if index is None else index
    )
    monkeypatch.setattr(build, "ROOT", root)
    manifest = Manifest()
    manifest.feed((build.build(tmp_path / "dist") / "index.html").read_text())
    return manifest


def test_mapped_features_and_docs_index_appear_once(tmp_path, monkeypatch, capsys):
    readme = (ROOT / "README.md").read_text()
    unmapped = "docs/brand-new-page.md"
    readme = readme.replace(
        "\n## More docs\n",
        f"\n## More docs\n- [Brand new]({unmapped})\n",
        1,
    )
    index = (ROOT / "docs/features.md").read_text()
    links = [link for _, link, _ in build.features(readme, index) if link in build.SCENE]
    manifest = built(tmp_path, monkeypatch, readme)

    hrefs = Counter(a["href"] for a in manifest.links)
    assert {link: hrefs[build.site_href(link)] for link in links} == dict.fromkeys(links, 1)
    assert hrefs[f"{build.REPO}#features"] == 1
    assert hrefs[f"{build.REPO}/blob/main/{unmapped}"] == 1
    assert len(manifest.spots) == len(set(manifest.spots))
    assert all(a.get("target") == "_blank" for a in manifest.links)
    assert "docsboard" in manifest.spots
    assert unmapped in capsys.readouterr().err


def test_mapped_rows_get_their_own_spot_and_no_board(tmp_path, monkeypatch, capsys):
    readme = (ROOT / "README.md").read_text()
    index = (ROOT / "docs/features.md").read_text()
    mapped = [row for row in build.features(readme, index) if row[1] in build.SCENE]
    section = readme.split("\n## Features\n", 1)[1].split("\n## ", 1)[0]
    only = "\n".join(f"- [{title}]({link}): {desc}" for title, link, desc in mapped)
    readme = readme.replace(section, f"\n{only}\n", 1)
    more_docs = readme.split("\n## More docs\n", 1)[1].split("\n## ", 1)[0]
    readme = readme.replace(more_docs, "", 1)
    manifest = built(tmp_path, monkeypatch, readme, index="")

    assert "docsboard" not in manifest.spots
    assert {build.SCENE[link][0] for _, link, _ in mapped} <= set(manifest.spots)
    assert capsys.readouterr().err == ""


def test_every_scene_object_has_a_manifest_entry(tmp_path, monkeypatch):
    """harbor.js show() reads the entry of any object the player aims at."""
    manifest = built(tmp_path, monkeypatch, (ROOT / "README.md").read_text())
    scene = set(re.findall(r'\bspot: "(\w+)"', (ROOT / "site/public/harbor.js").read_text()))
    assert scene - set(manifest.spots) == set()


def test_long_descriptions_are_short_and_escape_html(tmp_path, monkeypatch):
    readme = (ROOT / "README.md").read_text()
    readme = readme.replace(
        "Discord, Slack, and",
        "<script>alert(1)</script> " + "long description " * 20,
    )
    root = tmp_path / "repo"
    root.mkdir()
    (root / "README.md").write_text(readme)
    (root / "SETUP.md").write_text((ROOT / "SETUP.md").read_text())
    (root / "CHANGELOG.md").write_text((ROOT / "CHANGELOG.md").read_text())
    (root / "docs").mkdir()
    (root / "docs/features.md").write_text((ROOT / "docs/features.md").read_text())
    monkeypatch.setattr(build, "ROOT", root)
    page = (build.build(tmp_path / "dist") / "index.html").read_text()
    manifest = Manifest()
    manifest.feed(page)
    assert "<script>alert(1)</script>" not in page
    assert "<script>alert(1)</script>" in manifest.text["antenna"]
    assert len(manifest.text["antenna"]) <= len("Chat clients") + 52


class Head(HTMLParser):
    """The built page's meta properties and names, and its link rels, with their values."""

    def __init__(self):
        super().__init__()
        self.meta, self.links = {}, {}
        self.anchors, self.ids = [], []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "meta" and "content" in attrs:
            self.meta[attrs.get("property") or attrs.get("name")] = attrs["content"]
        elif tag == "link":
            self.links[attrs["rel"]] = attrs["href"]
        elif tag == "a":
            self.anchors.append(attrs["href"])
        if "id" in attrs:
            self.ids.append(attrs["id"])


def png_size(path):
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR", path
    return struct.unpack(">II", data[16:24])


def test_home_links_published_docs_on_crewship_si(tmp_path):
    dist = build.build(tmp_path / "dist")
    head = Head()
    head.feed((dist / "index.html").read_text())
    published = set(build.doc_routes().values())
    assert not [a for a in head.anchors if "/blob/main/docs/" in a and a.split("/blob/main/")[1].split("#")[0] in build.doc_routes()]
    for anchor in head.anchors:
        if anchor.startswith("/docs/"):
            path, _, fragment = anchor.partition("#")
            assert path in published, anchor
            if fragment:
                page = Head()
                page.feed((dist / f"{path.lstrip('/')}.html").read_text())
                assert fragment in page.ids, anchor


def test_link_preview_tags_point_at_absolute_urls_and_real_images(tmp_path):
    dist = build.build(tmp_path / "dist")
    head = Head()
    head.feed((dist / "index.html").read_text())

    assert head.meta["og:title"] == "Crewship"
    assert head.meta["og:type"] == "website"
    assert head.meta["twitter:card"] == "summary_large_image"
    assert head.meta["og:url"] == "https://crewship.si/"
    assert head.meta["twitter:image"] == head.meta["og:image"]
    image = urlparse(head.meta["og:image"])
    assert (image.scheme, image.netloc) == ("https", "crewship.si")
    assert png_size(dist / image.path.lstrip("/")) == (1200, 630)
    assert (head.meta["og:image:width"], head.meta["og:image:height"]) == ("1200", "630")
    assert png_size(dist / head.links["apple-touch-icon"]) == (180, 180)
    assert (dist / head.links["icon"]).read_text().startswith("<svg ")


def test_pages_carry_json_ld(tmp_path):
    dist = build.build(tmp_path / "dist")

    def ld(name):
        page = (dist / name).read_text()
        return [
            json.loads(b)
            for b in re.findall(r'<script type="application/ld\+json">(.*?)</script>', page)
        ]

    graph = {n["@type"]: n for n in ld("index.html")[0]["@graph"]}
    assert set(graph) == {"WebSite", "Organization", "SoftwareApplication"}
    assert graph["WebSite"]["alternateName"] == "crewship.si"
    org = graph["Organization"]["@id"]
    assert graph["WebSite"]["publisher"]["@id"] == graph["SoftwareApplication"]["publisher"]["@id"] == org
    logo = urlparse(graph["Organization"]["logo"])
    assert (logo.scheme, logo.netloc) == ("https", "crewship.si")
    assert png_size(dist / logo.path.lstrip("/")) == (180, 180)
    faq = ld("about.html")[0]
    assert faq["@type"] == "FAQPage"
    page = (dist / "about.html").read_text()
    visible = re.findall(
        r"<h3>(.*?)</h3>\s*<p>(.*?)</p>", page.split("Short factual answers")[-1], re.S
    )
    assert [(q["name"], q["acceptedAnswer"]["text"]) for q in faq["mainEntity"]] == visible
    assert 'href="/how"' in (dist / "about.html").read_text()


def test_preview_serves_published_urls_and_rejects_unknown_routes(tmp_path):
    dist = build.build(tmp_path / "dist")
    with ThreadingHTTPServer(("127.0.0.1", 0), partial(serve.Handler, directory=dist)) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        connection = HTTPConnection(*server.server_address, timeout=5)
        try:
            for path, filename in [
                ("/", "index.html"),
                ("/how", "how.html"),
                ("/how?preview=1", "how.html"),
                ("/about", "about.html"),
                ("/about?preview=1", "about.html"),
                ("/changelog", "changelog.html"),
                ("/docs", "docs.html"),
                ("/docs?preview=1", "docs.html"),
                ("/docs/setup", "docs/setup.html"),
                ("/docs/setup?preview=1", "docs/setup.html"),
                ("/harbor.css", "harbor.css"),
                ("/harbor.js", "harbor.js"),
                ("/robots.txt", "robots.txt"),
                ("/sitemap.xml", "sitemap.xml"),
            ]:
                connection.request("GET", path)
                response = connection.getresponse()
                body = response.read()
                assert response.status == 200, path
                assert response.getheader("Location") is None, path
                assert body == (dist / filename).read_bytes(), path
                if filename == "robots.txt":
                    assert body == (ROOT / "site/public" / filename).read_bytes()
                if filename == "sitemap.xml":
                    sitemap = ET.fromstring(body)
                    assert [
                        url.find("{http://www.sitemaps.org/schemas/sitemap/0.9}loc").text
                        for url in sitemap
                    ] == [
                        "https://crewship.si/",
                        "https://crewship.si/how",
                        "https://crewship.si/about",
                        "https://crewship.si/changelog",
                        "https://crewship.si/docs",
                        "https://crewship.si/docs/readme",
                        "https://crewship.si/docs/setup",
                        *[
                            f"https://crewship.si/docs/{p.stem}"
                            for p in sorted((ROOT / "docs").glob("*.md"))
                            if p.stem not in {"default-config", "validation-postmortems", "usage"}
                        ],
                    ]
                if filename == "robots.txt":
                    robots = RobotFileParser()
                    robots.parse(body.decode().splitlines())
                    assert robots.site_maps() == ["https://crewship.si/sitemap.xml"]
                    for agent in ("Googlebot", "OAI-SearchBot", "GPTBot", "ClaudeBot"):
                        for route in ("/", "/how", "/about", "/docs", "/docs/setup"):
                            assert robots.can_fetch(agent, route)
                if filename.endswith(".html"):
                    assert response.getheader("Content-Type").startswith("text/html")
                    head = Head()
                    head.feed(body.decode())
                    assert head.links["canonical"] == "https://crewship.si" + urlparse(path).path
                    assert head.meta["og:url"] == head.links["canonical"], path
            for method, path, status in [
                ("HEAD", "/how?preview=1", 200),
                ("HEAD", "/about?preview=1", 200),
                ("HEAD", "/docs?preview=1", 200),
                ("HEAD", "/docs/setup?preview=1", 200),
                ("GET", "/docs/missing", 404),
                ("GET", "/docs/missing/", 404),
                ("GET", "/missing", 404),
                ("GET", "/missing.js", 404),
                ("HEAD", "/missing", 404),
            ]:
                connection.request(method, path)
                response = connection.getresponse()
                response.read()
                assert response.status == status, (method, path)
            for path, location in [
                ("/index.html", "/"),
                ("/how.html", "/how"),
                ("/about/", "/about"),
                ("/docs/", "/docs"),
                ("/docs.html?preview=1", "/docs?preview=1"),
                ("/docs/index", "/docs"),
                ("/docs/index.html", "/docs"),
                ("/docs/setup/", "/docs/setup"),
                ("/docs/setup.html", "/docs/setup"),
                ("/docs/setup/index.html", "/docs/setup"),
            ]:
                connection.request("GET", path)
                response = connection.getresponse()
                response.read()
                assert response.status == 308, path
                assert response.getheader("Location") == location, path
        finally:
            connection.close()
            server.shutdown()
            thread.join()


def test_markdown_renders_repository_syntax_and_escapes_unsafe_html():
    markdown = r"""# Guide & reference

Read **bold** and *italic* with `a < b`, [setup](../SETUP.md#start),
[local](other.md?view=1#section), [source](../scripts/ship.py), and <https://example.com>.
![Screenshot](images/demo.png)
[![Build](https://example.com/build.svg)](https://example.com/build)

## Repeated `heading`
## Repeated `heading`

- Parent
  - Nested **item**

  Continuation.

3. Third
4. Fourth

   ```sh
   echo "<script> & untouched"
   ```

> Quoted **text**.
>
> Another paragraph.

| Name | Value |
| --- | --- |
| `one\|two` | [other](other.md#section) |

<picture>
<source media="(prefers-color-scheme: dark)" srcset="images/dark.svg">
<img src="images/demo.png" alt="A &amp; B" onerror="alert(1)">
</picture>

<script>alert(1)</script>
[unsafe](javascript:alert%281%29)
"""
    body = build.render_markdown(
        markdown, "docs/guide.md", {"SETUP.md": "/docs/setup", "docs/other.md": "/docs/other"}
    )
    assert '<h1 id="guide--reference">Guide &amp; reference</h1>' in body
    assert '<h2 id="repeated-heading">' in body
    assert '<h2 id="repeated-heading-1">' in body
    assert "<strong>bold</strong>" in body and "<em>italic</em>" in body
    assert "<code>a &lt; b</code>" in body
    assert '<a href="/docs/setup#start">setup</a>' in body
    assert '<a href="/docs/other?view=1#section">local</a>' in body
    assert 'href="https://github.com/i098/Crewship/blob/main/scripts/ship.py"' in body
    assert 'src="https://raw.githubusercontent.com/i098/Crewship/main/docs/images/demo.png"' in body
    assert '<a href="https://example.com/build"><img' in body
    assert '<source media="(prefers-color-scheme: dark)"' in body
    assert "<ul>\n<li><p>Parent</p>\n<ul>" in body
    assert '<ol start="3">' in body and "<p>Continuation.</p>" in body
    assert '<pre><code class="language-sh">echo &quot;&lt;script&gt; &amp; untouched&quot;' in body
    assert "<blockquote><p>Quoted <strong>text</strong>.</p>" in body
    assert "<th>Name</th>" in body and "<td><code>one|two</code></td>" in body
    assert "onerror=" not in body and "<script>" not in body and "javascript:" not in body
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in body


def test_every_document_is_indexed_with_unique_metadata_and_working_links(tmp_path):
    dist = build.build(tmp_path / "dist")
    sources = [ROOT / "README.md", ROOT / "SETUP.md", *sorted((ROOT / "docs").glob("*.md"))]
    routes = {"/docs", *(f"/docs/{source.stem.lower()}" for source in sources)}
    assert set(build.doc_routes()) == {source.relative_to(ROOT).as_posix() for source in sources}
    pages, titles = {}, []
    for route in routes:
        page = (dist / f"{route.lstrip('/')}.html").read_text()
        head = Head()
        head.feed(page)
        pages[route] = head
        title = unescape(re.search(r"<title>(.*?)</title>", page)[1])
        titles.append(title)
        assert title.endswith(" - Crewship docs")
        assert head.links["canonical"] == f"https://crewship.si{route}"
        assert 70 <= len(head.meta["description"]) <= 160 or route == "/docs", route
        assert title[0].isalnum(), title
        assert head.meta["og:url"] == head.links["canonical"]
        assert (head.meta["og:title"], head.meta["og:description"]) == (title, head.meta["description"])
        assert {"/", "/about", "/docs"} <= set(head.anchors)
        assert head.links["stylesheet"] == "/pages.css"
        assert len(head.ids) == len(set(head.ids)), route
        assert len(re.findall(r"<h1\b", page)) == 1, route
        structured = json.loads(
            re.search(r'<script type="application/ld\+json">(.*?)</script>', page)[1]
        )
        assert structured["@type"] == "BreadcrumbList"
        assert structured["itemListElement"][-1]["item"] == head.links["canonical"]
    assert len(titles) == len(set(titles))
    assert routes - {"/docs"} <= set(pages["/docs"].anchors)
    for route, head in pages.items():
        for link in head.anchors:
            parsed = urlparse(link)
            if parsed.scheme or parsed.netloc or (parsed.path and not parsed.path.startswith("/docs")):
                continue
            target = parsed.path or route
            assert target in pages, (route, link)
            if parsed.fragment:
                assert parsed.fragment in pages[target].ids, (route, link)
    for link in re.findall(r"https://crewship.si(/docs[\w/-]*)", (dist / "llms.txt").read_text()):
        assert link in pages


def test_changelog_page_shows_fragments_then_released_versions_with_issue_links(tmp_path):
    fragments = tmp_path / "changelog.d"
    fragments.mkdir()
    (fragments / "template.md").write_text("not a fragment\n")
    (fragments / "9.fixed.md").write_text("Fix the `thing`.\n")
    (fragments / "12.added.md").write_text("Add a <b>thing</b>\n")
    (fragments / "7.added.md").write_text("Add another thing.\n")
    released = (
        "## [Unreleased]\n\n## [1.2.0] - 2026-01-02\n\n### Added\n\n"
        "- Add a long entry that wraps\n  onto a second line ([#5](https://github.com/i098/Crewship/issues/5)).\n"
        "- Add one without an issue.\n\n### Fixed\n\n- Fix it.\n\n"
        "## [1.1.0] - 2025-12-01\n\n### Changed\n\n- Change it.\n"
    )
    tags = {"1.2.0": "https://example.test/tag/v1.2.0"}

    page = build.changelog_page(
        build.fragment_notes(fragments), build.release_notes(released), tags
    )

    versions = re.findall(r"<details([^>]*)><summary>(.*?)</summary>", page)
    assert [(unescape(re.sub(r"<[^>]+>", "", text)), "open" in attrs) for attrs, text in versions] == [
        ("Coming next Not released yet 2 added 1 fixed", False),
        ("1.2.0 2 January 2026 2 added 1 fixed", True),
        ("1.1.0 1 December 2025 1 changed", False),
    ]
    assert '<a href="https://example.test/tag/v1.2.0">1.2.0 on GitHub</a>' in page
    unreleased = page.split('id="1.2.0"')[0]
    assert unreleased.index("#12") < unreleased.index("#7"), "newest fragment first"
    assert "&lt;b&gt;thing&lt;/b&gt;" in unreleased and "template" not in page
    assert "<code>thing</code>" in unreleased
    assert 'href="https://github.com/i098/Crewship/issues/5">#5</a>' in page
    assert "second line" not in page, "only the first line of an entry is shown"
    notes = "".join(re.findall(r'<div class="notes".*?</div>', page))
    assert notes.count("<li>") == 7 and notes.count("/issues/") == 4
    assert len(re.findall(r"<h1\b", page)) == 1


def test_guides_sit_in_six_groups_and_a_new_guide_still_shows(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    (root / "docs").mkdir(parents=True)
    for source in [*build.doc_routes(), "CHANGELOG.md"]:
        (root / source).write_text((ROOT / source).read_text())
    (root / "docs/new-thing.md").write_text("# New thing\n\nA guide that no group names.\n")
    monkeypatch.setattr(build, "ROOT", root)
    page = (build.build(tmp_path / "dist") / "docs.html").read_text()

    groups = {
        re.search(r"<h2>(.*?) <span>", body)[1]: re.findall(r'<li [^>]*><a href="(/docs/[^"]+)">', body)
        for body in re.findall(r'<section class="group">(.*?)</section>', page, re.S)
    }
    assert list(groups) == [
        "Start here", "Run the crew", "Talk to it", "Keep it safe", "Look after the host", "How it is built",
    ]
    assert groups["Talk to it"] == ["/docs/chat", "/docs/imessage", "/docs/google-workspace"]
    assert "/docs/new-thing" in groups["How it is built"]
    published = ["/docs/readme", "/docs/setup", *(f"/docs/{p.stem}" for p in (root / "docs").glob("*.md"))]
    assert sorted(sum(groups.values(), [])) == sorted(published)


def test_whats_new_holds_every_released_change_and_opens_the_newest_version(tmp_path):
    changelog = (ROOT / "CHANGELOG.md").read_text()
    released = re.split(r"^## \[(?!Unreleased)", changelog, flags=re.M)[1:]
    page = (build.build(tmp_path / "dist") / "changelog.html").read_text()

    versions = re.findall(r'<details class="release"( open)?>.*?<div class="notes" id="([^"]+)">(.*?)</div>', page)
    assert [version for opened, version, _ in versions if opened] == [released[0].split("]")[0]]
    assert {version: notes.count("<li>") for _, version, notes in versions if version != "unreleased"} == {
        text.split("]")[0]: len(re.findall(r"^- ", text, re.M)) for text in released
    }
    assert re.findall(r'<li><a href="#([^"]+)">', page) == [version for _, version, _ in versions]
    filters = re.findall(r'data-kind="(\w+)" aria-pressed="(\w+)"', page)
    assert filters == [
        ("all", "true"), ("added", "false"), ("changed", "false"), ("fixed", "false"), ("security", "false"),
    ]


def test_content_pages_share_one_bar_and_keep_their_search_data(tmp_path):
    dist = build.build(tmp_path / "dist")
    expected = {
        "about.html": ("About Crewship: a cloud host for coding agents", "https://crewship.si/about", ' aria-current="page"'),
        "docs.html": ("Documentation - Crewship docs", "https://crewship.si/docs", ' aria-current="page"'),
        "docs/setup.html": (
            "Set up Crewship (for an AI agent) - Crewship docs", "https://crewship.si/docs/setup", ' aria-current="true"',
        ),
        "changelog.html": ("What's new - Crewship", "https://crewship.si/changelog", ' aria-current="page"'),
        "how.html": ("How this is built: Crewship harbor", "https://crewship.si/how", ""),
        "404.html": ("Page not found - Crewship", None, ""),
    }
    bars = set()
    for name, (title, canonical, current) in expected.items():
        page = (dist / name).read_text()
        head = Head()
        head.feed(page)
        assert unescape(re.search(r"<title>(.*?)</title>", page)[1]) == title
        assert head.links.get("canonical") == canonical
        (bar,) = re.findall(r'<header class="bar">.*?</header>', page)
        assert re.findall(r' aria-current="\w+"', bar) == ([current] if current else []), name
        bars.add(re.sub(r' aria-current="\w+"', "", bar))
    assert len(bars) == 1
    assert re.findall(r'href="([^"]+)"', bars.pop()) == [
        "/", "/about", "/docs", "/changelog", "https://github.com/i098/Crewship",
    ]
