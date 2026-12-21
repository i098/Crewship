"""fm-usage-remind decision logic (stubbed fm-usage-brief and fm-imessage) and fm-usage-brief averaging."""

import importlib.machinery
import importlib.util
import json
import os
import re
import shlex
import struct
import subprocess
import time
import zlib
from html.parser import HTMLParser
from pathlib import Path

import jinja2
import pytest

MAINT = Path(__file__).parents[1] / "blueprint/maintenance"


def load(name):
    loader = importlib.machinery.SourceFileLoader(name.replace("-", "_"), str(MAINT / name))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(mod)
    return mod


def style_rule(page, selector):
    style = re.search(r"<style>(.*?)</style>", page, re.S).group(1)
    match = re.search(rf"(?:^|[\s}}]){re.escape(selector)}\{{([^}}]*)\}}", style)
    assert match, f"no {selector} rule in the page style"
    return match.group(1)


def luminance(color):
    channels = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    red, green, blue = (c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast(a, b):
    high, low = sorted((luminance(a), luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def png_chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def rgba_png(width, height, rows):
    raw = b"".join(b"\0" + bytes(row) for row in rows)
    return (b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + png_chunk(b"IDAT", zlib.compress(raw)) + png_chunk(b"IEND", b""))


class CardCells(HTMLParser):
    """The direct children of the card element, with their text."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.cells, self.texts = [], []

    def handle_starttag(self, tag, attrs):
        if self.depth == 0:
            if tag == "div" and dict(attrs).get("class") == "card":
                self.depth = 1
            return
        if self.depth == 1:
            self.cells.append(dict(attrs).get("class") or tag)
            self.texts.append("")
        self.depth += 1

    def handle_endtag(self, tag):
        if self.depth:
            self.depth -= 1

    def handle_data(self, data):
        if self.depth >= 2:
            self.texts[-1] += data


@pytest.fixture
def host(tmp_path):
    home = tmp_path / "firstmate"
    (home / "state/inbox").mkdir(parents=True)
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    calls = tmp_path / "calls"
    for name, body in {
        "fm-usage-brief": 'echo "brief $*" >> "$CALLS"; : > "$2"',
        "fm-imessage": 'echo "imessage $*" >> "$CALLS"',
    }.items():
        (bin_ / name).write_text(f"#!/bin/sh\n{body}\n")
        (bin_ / name).chmod(0o755)

    class Host:
        def note(self, age=10, text="[iMessage from the owner; answer with fm-imessage] hi"):
            path = home / "state/inbox/a.note"
            path.write_text(text)
            os.utime(path, (time.time() - age,) * 2)

        def stamp(self, age):
            (home / "state/.usage-remind-last").write_text(str(int(time.time() - age)))

        @property
        def sends(self):
            return calls.read_text().splitlines() if calls.exists() else []

        def run(self, **env):
            return subprocess.run(
                [str(MAINT / "fm-usage-remind")],
                capture_output=True,
                text=True,
                check=False,
                env={**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "FM_HOME": str(home), "CALLS": str(calls), **env},
            )

    Host.home = home
    return Host()


def test_no_note_sends_nothing(host):
    assert host.run().returncode == 0
    assert host.sends == []


def test_recent_owner_note_sends_card_and_stamps(host):
    host.note()
    assert host.run().returncode == 0
    assert [s.split()[0] for s in host.sends] == ["brief", "imessage"]
    assert (host.home / "state/.usage-remind-last").exists()


@pytest.mark.parametrize(("age", "sent"), [(3500, False), (3700, True)])
def test_once_per_interval(host, age, sent):
    host.note()
    host.stamp(age)
    host.run()
    assert bool(host.sends) is sent


def test_every_variable_overrides_interval(host):
    host.note()
    host.stamp(100)
    host.run()
    assert host.sends == []
    host.run(EVERY="50")
    assert len(host.sends) == 2


@pytest.mark.parametrize(("age", "text"), [(300, "[iMessage from the owner] hi"), (10, "a stalled wake")])
def test_old_or_foreign_note_sends_nothing(host, age, text):
    host.note(age, text)
    host.run()
    assert host.sends == []


def test_usage_averages_accounts_and_takes_soonest_reset(monkeypatch):
    brief = load("fm-usage-brief")
    now = 1_000_000.0

    def limit(used, reset):
        return {"scope": {"windowId": "5h"}, "amount": {"used": used}, "window": {"resetsAt": (now + reset) * 1000}}

    reports = {
        "reports": [
            {"provider": "anthropic", "limits": [limit(10, 7200), limit(30, 3600)]},
            {"provider": "anthropic", "limits": [{**limit(99, 60), "scope": {"windowId": "5h", "tier": "opus"}}]},
            {"provider": "other", "limits": [limit(90, 60)]},
        ]
    }
    monkeypatch.setattr(brief.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, json.dumps(reports), ""))
    assert brief.usage(now) == [("Claude", "5h", 20, "1h 0m")]


def test_text_card_maps_line_kinds():
    page, height = load("fm-text-card").render("Title & co\n# Sec\n- item\nkey: val\nplain <b>\n\nend")
    assert "<h1>Title &amp; co</h1>" in page
    assert "<h2>Sec</h2>" in page and 'class="b"' in page and 'class="k">key' in page
    assert "plain &lt;b&gt;" in page and 'class="gap"' in page
    assert height > 0


def test_text_card_page_is_transparent_with_even_padding():
    card = load("fm-text-card")
    page, _ = card.render("Usage\n# Model\nClaude: 20%")
    assert "background" not in style_rule(page, "body")
    assert f"padding:{card.PAD}px" in style_rule(page, ".card")


def test_text_card_text_reads_on_white_and_black():
    card = load("fm-text-card")
    assert contrast(card.FG, "#ffffff") >= 4.5
    assert contrast(card.FG, "#000000") >= 4.5


def test_shoot_renders_transparent_and_crops(tmp_path, monkeypatch):
    card = load("fm-text-card")
    out = str(tmp_path / "card.png")
    calls, cropped = [], []
    monkeypatch.setattr(card, "chrome", lambda: "chrome")
    monkeypatch.setattr(card.subprocess, "run", lambda argv, **kw: calls.append(argv) or subprocess.CompletedProcess(argv, 0))
    monkeypatch.setattr(card, "crop", lambda path: cropped.append(path), raising=False)
    card.shoot("<p>x</p>", 100, out)
    assert "--default-background-color=00000000" in calls[0]
    assert f"--window-size={card.CARD_WIDTH},100" in calls[0]
    assert cropped == [out]


def test_usage_card_lays_rows_in_one_shared_transparent_grid(tmp_path, monkeypatch):
    brief, card = load("fm-usage-brief"), load("fm-text-card")
    bars = [("Claude", "5h", 20, "3h 10m"), ("Claude", "7d", 71, "2d 4h"), ("Codex", "5h", 5, "55m")]
    server = [("CPU", 62, "16 of 24 cores"), ("RAM", 48, "15 / 32 GB"), ("Disk", 70, "")]
    monkeypatch.setattr(brief, "usage", lambda: bars)
    monkeypatch.setattr(brief, "server", lambda: server)
    monkeypatch.setenv("CHROME", "/usr/bin/chrome-stub")
    out, seen = tmp_path / "usage.png", {}

    def run(argv, **kw):
        seen["argv"] = argv
        seen["page"] = Path(next(a for a in argv if a.startswith("file://"))[len("file://"):]).read_text()
        shot = Path(next(a.split("=", 1)[1] for a in argv if a.startswith("--screenshot=")))
        pixel = bytes([87, 171, 90, 255]) * 4
        rows = [bytes(400)] * 100
        rows[40:44] = [bytes(160) + pixel + bytes(224)] * 4
        shot.write_bytes(rgba_png(100, 100, rows))
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(subprocess, "run", run)
    brief.png(str(out))

    assert "--default-background-color=00000000" in seen["argv"]
    page = seen["page"]
    assert "background" not in style_rule(page, "body")
    card_css = style_rule(page, ".card")
    assert "display:grid" in card_css
    assert "grid-template-columns:max-content 1fr max-content max-content" in card_css
    assert "gap:16px 20px" in card_css
    assert "grid-column:1/-1" in style_rule(page, "h2")
    assert "margin-top" not in re.search(r"<style>(.*?)</style>", page, re.S).group(1)
    cells = CardCells()
    cells.feed(page)
    rows = [(f"{n} {wid}", p, f"resets in {r}" if r else "") for n, wid, p, r in bars] + list(server)
    cells_per_row = ("lbl", "track", "pct", "note")
    assert cells.cells == ["h2", *(c for _ in rows[:len(bars)] for c in cells_per_row),
                           "h2", *(c for _ in rows[len(bars):] for c in cells_per_row)]
    assert [t for t, c in zip(cells.texts, cells.cells) if c == "h2"] == ["MODEL USAGE", "SERVER"]
    assert [t for t, c in zip(cells.texts, cells.cells) if c == "lbl"] == [r[0] for r in rows]
    assert [t for t, c in zip(cells.texts, cells.cells) if c == "pct"] == [f"{r[1]}%" for r in rows]
    assert [t for t, c in zip(cells.texts, cells.cells) if c == "note"] == [r[2] for r in rows]
    width, height = struct.unpack(">II", out.read_bytes()[16:24])
    assert (width, height) == (4 + 2 * card.PAD, 4 + 2 * card.PAD)


@pytest.mark.parametrize(("ask", "cards_on"), [(False, True), (True, True), (True, False)])
def test_text_card_send_is_a_png_unless_a_card_is_asked_for(monkeypatch, ask, cards_on):
    card = load("fm-text-card")
    calls, shots = [], []

    def run(argv, **kw):
        calls.append((argv, kw.get("input")))
        return subprocess.CompletedProcess(argv, 0 if cards_on or argv[1] == "--image" else 22)

    monkeypatch.setattr(card.subprocess, "run", run)
    monkeypatch.setattr(card, "shoot", lambda page, height, out: shots.append(out))
    card.send("Deploy\n# Steps\n- build\nstatus: ok\n" + "x" * 300, ask)
    if ask:
        assert calls[0][0] == ["fm-imessage", "--card", "-"]
        sent = json.loads(calls.pop(0)[1])
        assert sent == {"kind": "text", "key": "text-card", "title": "Deploy", "lines": ["# Steps", "- build", "status: ok", "x" * 200]}
    if ask and cards_on:
        assert not calls and not shots
    else:
        assert [c[0] for c in calls] == [["fm-imessage", "--image", shots[0]]] and not os.path.exists(shots[0])


def test_crop_keeps_pad_around_drawn_pixels(tmp_path):
    card = load("fm-text-card")
    w, h, pixel = 10, 8, bytes([200, 100, 50, 255])
    rows = [bytes(4 * w) for _ in range(h)]
    rows[2] = bytes(12) + pixel + bytes(4 * w - 16)
    raw, prev = b"", bytes(4 * w)
    for y, r in enumerate(rows):  # cycle Sub, Up, Average, Paeth (the pixel row is Average, the row under it Paeth)
        ft, enc = y % 4 + 1, bytearray()
        for i in range(4 * w):
            left, up, ul = (r[i - 4], prev[i], prev[i - 4]) if i >= 4 else (0, prev[i], 0)
            pa, pb, pc = abs(up - ul), abs(left - ul), abs(left + up - 2 * ul)
            paeth = left if pa <= pb and pa <= pc else up if pb <= pc else ul
            enc.append((r[i] - (left, up, (left + up) >> 1, paeth)[ft - 1]) & 255)
        raw += bytes([ft]) + enc
        prev = r

    png = tmp_path / "c.png"
    png.write_bytes(b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
                    + png_chunk(b"IDAT", zlib.compress(raw)) + png_chunk(b"IEND", b""))
    card.crop(png, pad=1)
    data = png.read_bytes()
    assert struct.unpack(">II", data[16:24]) == (3, 3)
    out = zlib.decompress(data[41:-12])
    assert [out[i * 13 + 1:(i + 1) * 13] for i in range(3)] == [bytes(12), bytes(4) + pixel + bytes(4), bytes(12)]


def test_chrome_falls_back_to_omp_puppeteer(tmp_path, monkeypatch):
    card = load("fm-text-card")
    old, new = (tmp_path / ".omp/puppeteer/chrome" / v / "chrome-linux64/chrome" for v in ("linux-1.0", "linux-2.0"))
    for path in (old, new):
        path.parent.mkdir(parents=True)
        path.touch()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("CHROME", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert card.chrome() == str(new)
    monkeypatch.setenv("CHROME", "/custom/chrome")
    assert card.chrome() == "/custom/chrome"
    monkeypatch.delenv("CHROME")
    monkeypatch.setenv("HOME", str(tmp_path / "none"))
    with pytest.raises(SystemExit):
        card.chrome()


def test_stall_nudge_service_runs_usage_remind_after_nudge_failure():
    env = jinja2.Environment(loader=jinja2.FileSystemLoader(MAINT.parents[1] / "blueprint/ansible/templates"))
    env.filters["comment"] = lambda s: "# " + s
    unit = env.get_template("fm-main-stall-nudge.service.j2")
    text = unit.render(
        ansible_managed="", crewship_stall_nudge_script="/bin/nudge", crewship_local_bin="/bin", crewship_herdr_bin="h",
        crewship_stall_nudge_session="s", crewship_firstmate_dir="f", crewship_stall_nudge_note_max=1,
        crewship_stall_nudge_wake_max=1, crewship_stall_nudge_board_max=1, crewship_stall_nudge_gap=1,
        crewship_stall_nudge_pane="p", crewship_usage_remind_every=1, crewship_usage_disks=["/", "/data"],
    )
    execs = [line.partition("=")[2] for line in text.splitlines() if line.startswith("ExecStart=")]
    assert execs == ["-/bin/nudge", "-/bin/fm-usage-remind"]
    # systemd splits an Environment= line on unquoted whitespace, so a multi-disk value must survive that split.
    env_vars = dict(a.split("=", 1) for line in text.splitlines() if line.startswith("Environment=") for a in shlex.split(line.partition("=")[2]))
    assert env_vars["USAGE_DISKS"] == "/ /data"


def test_remind_deletes_card_even_when_send_fails(host):
    host.note()
    sent = host.home.parent / "sent"
    (host.home.parent / "bin/fm-imessage").write_text(f'#!/bin/sh\necho "$2" > {sent}\nexit 1\n')
    host.run()
    assert not Path(sent.read_text().strip()).exists()
