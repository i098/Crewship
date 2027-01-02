"""Tests and property checks for scripts/bump_nix_pins.py, nix/pkgs/pins.json, and lock parity."""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import random
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

import pytest
from host_path import host_path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import bump_nix_pins as bmp  # noqa: E402
import provisions  # noqa: E402

PINS_PATH = ROOT / "nix/pkgs/pins.json"
NPM_LOCKS_DIR = ROOT / "nix/pkgs/locks/npm"
OPENTUI_NIX = ROOT / "nix/pkgs/opentui-deps.nix"
UTC = dt.timezone.utc


def _compare_reading(url: str, branch: list[str], forks: dict[str, int] | None = None) -> bytes:
    """GitHub's /compare/{base}...{head} answer for a linear branch.

    branch lists its commits oldest first, and "main" names its tip. forks maps a
    commit that is no longer on the branch, such as one a force push dropped, to
    the index of its parent on the branch.
    """
    base, head = url.rsplit("/compare/", 1)[1].split("...")
    pos = {rev: i for i, rev in enumerate(branch)} | {"main": len(branch) - 1}
    forks = forks or {}
    if base == head or (base in pos and head in pos and pos[base] == pos[head]):
        status = "identical"
    elif base in pos and head in pos:
        status = "ahead" if pos[head] > pos[base] else "behind"
    elif base in pos and head in forks:
        status = "ahead" if pos[base] <= forks[head] else "diverged"
    elif base in forks and head in pos:
        status = "behind" if pos[head] <= forks[base] else "diverged"
    else:
        status = "diverged"
    return json.dumps({"status": status}).encode()


def test_pins_manifest_covers_every_expected_tool() -> None:
    """Every tool in provisions.py plus Firstmate and the extra Nix package tools is pinned."""
    data = json.loads(PINS_PATH.read_text(encoding="utf-8"))
    assert data["schema_version"] == 1
    assert data["min_age_hours"] == 72
    tools = data["tools"]

    expected = set(bmp.all_tool_names())
    missing = sorted(expected - set(tools.keys()))
    assert missing == [], f"missing tools in nix/pkgs/pins.json: {missing}"

    for name, entry in tools.items():
        assert entry.get("version"), f"{name} missing version"
        assert entry.get("url", "").startswith("https://"), f"{name} url must be https"
        assert bmp.is_valid_sha256(entry.get("sha256")), (
            f"{name} has invalid sha256: {entry.get('sha256')!r}"
        )
        if name == "forgejo":
            assert entry["key_fingerprint"] == bmp.FORGEJO_KEY_FINGERPRINT
            assert bmp.is_valid_sha256(entry.get("signature_sha256"))
            assert entry.get("signature_url", "").startswith("https://")


def test_optmem_git_pin_keeps_archive_asset_and_binary_mapping() -> None:
    """OptMem bumps must retain the archive asset and memo binary mapping."""
    now = dt.datetime(2026, 12, 20, tzinfo=UTC)
    published = now - dt.timedelta(hours=100)
    with mock.patch.object(bmp, "_mature_branch_commit", return_value=("a" * 40, published)), mock.patch.object(
        bmp.provisions, "fetch", return_value=b"optmem archive"
    ):
        entry = bmp._resolve_git_source("optmem", now, 72.0, None)
    assert entry["asset"] == "OptMem-*.tar.gz"
    assert entry["binaries"] == {"memo": "OptMem-*/memo"}


def test_npm_locks_match_pins_json() -> None:
    """Every pinned npm tool has a committed full-dependency lockfile matching pins.json."""
    tools = json.loads(PINS_PATH.read_text(encoding="utf-8"))["tools"]
    for name, entry in tools.items():
        if entry["kind"] != "npm" or name in bmp.EXTRA_NPM_PACKAGES:
            continue
        lock_file = NPM_LOCKS_DIR / f"{name}.json"
        assert lock_file.is_file(), f"missing npm lockfile {lock_file}"
        lock = json.loads(lock_file.read_text(encoding="utf-8"))
        assert lock["packages"], f"{name} lockfile has no packages"
        root_path = f"node_modules/{entry['package']}"
        root_entries = [p for p in lock["packages"] if p["path"] == root_path]
        assert len(root_entries) == 1, f"{name} lockfile missing root {root_path}"
        assert root_entries[0]["url"] == entry["url"]
        assert root_entries[0]["hash"] == entry["integrity"]

    imsg_lock = json.loads((NPM_LOCKS_DIR / "imessage-deps.json").read_text(encoding="utf-8"))
    imsg_by_path = {p["path"]: p for p in imsg_lock["packages"]}
    for pkg in ("spectrum-ts", "tz-lookup"):
        assert f"node_modules/{pkg}" in imsg_by_path
        assert imsg_by_path[f"node_modules/{pkg}"]["url"] == tools[pkg]["url"]


def test_opentui_deps_matches_all_bun_lockfiles() -> None:
    """nix/pkgs/opentui-deps.nix stays in sync with every tools/*/bun.lock."""
    nix_text = OPENTUI_NIX.read_text(encoding="utf-8")
    nix_entries = dict(
        (m.group(1), (m.group(2), m.group(3)))
        for m in re.finditer(r'\(pkg "([^"]+)" "([^"]+)" "(sha512-[^"]+)"\)', nix_text)
    )
    assert nix_entries, "failed to parse pkg entries from opentui-deps.nix"

    lockfiles = sorted((ROOT / "tools").glob("*/bun.lock"))
    assert lockfiles, "expected tools/*/bun.lock files"
    for lf in lockfiles:
        matched = 0
        for line in lf.read_text(encoding="utf-8").splitlines():
            m = re.match(r'\s*"([^"]+)":\s*\["([^"]+)",.*"(sha512-[^"]+)"\]', line)
            if not m or "@" not in m.group(2):
                continue
            pkg_name, spec, sri = m.groups()
            ver = spec.rsplit("@", 1)[1]
            # Skip non-linux/non-x64/musl optional platform packages and dev-only typescript.
            if (
                any(x in pkg_name for x in ("-darwin-", "-win32-", "-arm64", "-musl"))
                or pkg_name == "typescript"
            ):
                continue
            matched += 1
            assert pkg_name in nix_entries, f"{lf}: {pkg_name} missing from opentui-deps.nix"
            assert nix_entries[pkg_name] == (ver, sri), (
                f"{lf}: {pkg_name} drifted: lock={(ver, sri)}, nix={nix_entries[pkg_name]}"
            )
        assert matched == len(nix_entries), (
            f"{lf}: expected {len(nix_entries)} packages, matched {matched}"
        )


def test_age_gate_boundary_exact_72_hours() -> None:
    """71h59m59s is rejected; exactly 72h00m00s is accepted."""
    now = dt.datetime(2026, 12, 15, 12, 0, 0, tzinfo=UTC)
    too_new = now - dt.timedelta(hours=72) + dt.timedelta(seconds=1)
    exact = now - dt.timedelta(hours=72)
    older = now - dt.timedelta(hours=72, seconds=1)

    assert not bmp.is_release_mature(too_new, now, 72.0)
    assert bmp.is_release_mature(exact, now, 72.0)
    assert bmp.is_release_mature(older, now, 72.0)


def test_date_only_timestamp_uses_end_of_utc_day() -> None:
    """Date-only strings (nodejs.org index.json) never prematurely pass the 72h gate."""
    pub = bmp.parse_iso8601("2026-12-12")
    assert pub == dt.datetime(2026, 12, 12, 23, 59, 59, tzinfo=UTC)
    before = dt.datetime(2026, 12, 15, 23, 59, 58, tzinfo=UTC)
    after = dt.datetime(2026, 12, 15, 23, 59, 59, tzinfo=UTC)
    assert not bmp.is_release_mature(pub, before, 72.0)
    assert bmp.is_release_mature(pub, after, 72.0)


def test_verify_sri_and_sha256_accepts_valid_and_rejects_mismatch() -> None:
    payload = b"crewship-pinned-npm-tarball-bytes"
    sha512_sri = "sha512-" + base64.b64encode(hashlib.sha512(payload).digest()).decode("ascii")
    expected_sha256 = hashlib.sha256(payload).hexdigest()

    assert bmp.verify_sri_and_sha256(payload, integrity=sha512_sri) == expected_sha256

    with pytest.raises(ValueError, match="sha512 integrity mismatch"):
        bmp.verify_sri_and_sha256(payload + b"tampered", integrity=sha512_sri)

    with pytest.raises(ValueError, match="neither integrity nor shasum"):
        bmp.verify_sri_and_sha256(payload)


def test_forgejo_gpg_verification_rejects_tampered_binary_or_wrong_key() -> None:
    """Real gpg/gpgv check rejects a tampered payload and a mismatched key fingerprint."""
    if not (shutil.which("gpg") and shutil.which("gpgv")):
        pytest.skip("gpg and gpgv not available")

    with tempfile.TemporaryDirectory(dir="/tmp", prefix="cs-gpg-") as tmp:
        tmp_path = Path(tmp)
        gnupg_home = tmp_path / "gnupg"
        gnupg_home.mkdir(mode=0o700)
        env = {
            "GNUPGHOME": str(gnupg_home),
            "PATH": host_path("/usr/local/bin", "/opt/homebrew/bin"),
        }
        batch = (
            "%no-protection\n"
            "Key-Type: eddsa\n"
            "Key-Curve: ed25519\n"
            "Name-Real: Test Forgejo Key\n"
            "Name-Email: test@example.invalid\n"
            "%commit\n"
        )
        subprocess.run(
            ["gpg", "--batch", "--gen-key"],
            input=batch,
            text=True,
            env=env,
            check=True,
            capture_output=True,
        )
        fpr_out = subprocess.run(
            ["gpg", "--with-colons", "--list-keys"],
            text=True,
            env=env,
            check=True,
            capture_output=True,
        ).stdout
        fpr = next(line.split(":")[9] for line in fpr_out.splitlines() if line.startswith("fpr:"))

        pub_asc = tmp_path / "key.asc"
        subprocess.run(
            ["gpg", "--batch", "--armor", "--output", str(pub_asc), "--export", fpr],
            env=env,
            check=True,
            capture_output=True,
        )
        payload = tmp_path / "forgejo"
        payload.write_bytes(b"fake-forgejo-binary")
        sig = tmp_path / "forgejo.asc"
        subprocess.run(
            ["gpg", "--batch", "--armor", "--output", str(sig), "--detach-sign", str(payload)],
            env=env,
            check=True,
            capture_output=True,
        )

        bmp.verify_forgejo_signature(payload, sig, key_path=pub_asc, expected_fingerprint=fpr)

        with pytest.raises(ValueError, match="signature verification failed"):
            bmp.verify_forgejo_signature(
                payload, sig, key_path=pub_asc, expected_fingerprint=bmp.FORGEJO_KEY_FINGERPRINT
            )

        tampered = tmp_path / "forgejo-tampered"
        tampered.write_bytes(b"fake-forgejo-binary-tampered")
        with pytest.raises(ValueError, match="signature verification failed"):
            bmp.verify_forgejo_signature(tampered, sig, key_path=pub_asc, expected_fingerprint=fpr)


def test_bump_pins_end_to_end_rejects_young_asset_tampered_hash_and_backdated_git(
    tmp_path: Path,
) -> None:
    """Drives bump_pins() and main() with stubbed fetches for 3-day gate, tampering, and exit code."""
    now = dt.datetime(2026, 12, 15, 12, 0, 0, tzinfo=UTC)
    old_ts = (now - dt.timedelta(hours=100)).isoformat().replace("+00:00", "Z")
    young_ts = (now - dt.timedelta(hours=12)).isoformat().replace("+00:00", "Z")
    good_sha = "a" * 64
    tampered_sha = "b" * 64

    pins_file = tmp_path / "pins.json"
    pins_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "min_age_hours": 72,
                "platform": "linux-x86_64",
                "tools": {
                    "gh": {
                        "kind": "github",
                        "repo": "cli/cli",
                        "version": "2.100.0",
                        "published_at": old_ts,
                        "url": "https://github.com/cli/cli/releases/download/v2.100.0/gh_2.100.0_linux_amd64.tar.gz",
                        "sha256": good_sha,
                        "asset": "gh_2.100.0_linux_amd64.tar.gz",
                        "binaries": {"gh": "gh_*/bin/gh"},
                    },
                    "jj": {
                        "kind": "github",
                        "repo": "jj-vcs/jj",
                        "version": "0.40.0",
                        "published_at": old_ts,
                        "url": "https://github.com/jj-vcs/jj/releases/download/v0.40.0/jj-v0.40.0-x86_64-unknown-linux-musl.tar.gz",
                        "sha256": good_sha,
                        "asset": "jj-v0.40.0-x86_64-unknown-linux-musl.tar.gz",
                        "binaries": {"jj": "jj"},
                    },
                    "kun": {
                        "kind": "git",
                        "repo": "kunchenguid/kun",
                        "version": "111111111111",
                        "rev": "1" * 40,
                        "published_at": old_ts,
                        "url": "https://github.com/kunchenguid/kun/archive/" + "1" * 40 + ".tar.gz",
                        "sha256": good_sha,
                    },
                },
            }
        )
    )

    def fake_fetch(url: str, what: str) -> bytes:
        # gh: release published 100h ago, BUT asset updated_at only 12h ago -> must NOT be promoted.
        if "cli/cli/releases" in url:
            return json.dumps(
                [
                    {
                        "tag_name": "v2.101.0",
                        "draft": False,
                        "prerelease": False,
                        "published_at": old_ts,
                        "assets": [
                            {
                                "name": "gh_2.101.0_linux_amd64.tar.gz",
                                "browser_download_url": "https://github.com/cli/cli/releases/download/v2.101.0/gh_2.101.0_linux_amd64.tar.gz",
                                "digest": f"sha256:{good_sha}",
                                "updated_at": young_ts,
                            }
                        ],
                    }
                ]
            ).encode()
        # jj: same version 0.40.0 with a DIFFERENT sha256 -> must fail with tampering error and exit 1.
        if "jj-vcs/jj/releases" in url:
            return json.dumps(
                [
                    {
                        "tag_name": "v0.40.0",
                        "draft": False,
                        "prerelease": False,
                        "published_at": old_ts,
                        "assets": [
                            {
                                "name": "jj-v0.40.0-x86_64-unknown-linux-musl.tar.gz",
                                "browser_download_url": "https://github.com/jj-vcs/jj/releases/download/v0.40.0/jj-v0.40.0-x86_64-unknown-linux-musl.tar.gz",
                                "digest": f"sha256:{tampered_sha}",
                                "updated_at": old_ts,
                            }
                        ],
                    }
                ]
            ).encode()
        # kun: only a young direct push (12h ago) in activity API -> errors (not silently skipped).
        if "kunchenguid/kun/activity" in url:
            return json.dumps(
                [
                    {
                        "activity_type": "push",
                        "after": "2" * 40,
                        "timestamp": young_ts,
                    }
                ]
            ).encode()
        raise AssertionError(f"unexpected fetch URL: {url}")

    with mock.patch.object(provisions, "fetch", side_effect=fake_fetch):
        rc = bmp.main(
            [
                "--pins",
                str(pins_file),
                "--only",
                "gh,jj,kun",
                "--now",
                now.isoformat().replace("+00:00", "Z"),
            ]
        )

    assert rc == 1, "tampered checksum or ineligible branch activity must exit non-zero"
    saved = json.loads(pins_file.read_text(encoding="utf-8"))
    assert saved["tools"]["gh"]["version"] == "2.100.0"
    assert saved["tools"]["jj"]["sha256"] == good_sha
    assert saved["tools"]["kun"]["rev"] == "1" * 40


def test_direct_push_branch_advances_after_3_days_via_activity_api(
    tmp_path: Path,
) -> None:
    """A branch with daily unsigned direct pushes (like kun) advances to the newest push >= 72h old."""
    day0 = dt.datetime(2026, 12, 10, 12, 0, 0, tzinfo=UTC)
    day4 = day0 + dt.timedelta(days=4)
    old_rev = "a" * 40
    # 5 daily direct pushes (day4..day0); idx=3 (72h old at day4) must be selected.
    activity_events = [
        {
            "activity_type": "push",
            "after": f"{idx}" * 40,
            "timestamp": (day4 - dt.timedelta(days=idx)).isoformat().replace("+00:00", "Z"),
        }
        for idx in range(5)
    ]
    pins_file = tmp_path / "pins.json"
    pins_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "min_age_hours": 72,
                "platform": "linux-x86_64",
                "tools": {
                    "kun": {
                        "kind": "git",
                        "repo": "kunchenguid/kun",
                        "version": old_rev[:12],
                        "rev": old_rev,
                        "published_at": day0.isoformat().replace("+00:00", "Z"),
                        "url": f"https://github.com/kunchenguid/kun/archive/{old_rev}.tar.gz",
                        "sha256": "a" * 64,
                    }
                },
            }
        )
    )

    def fake_fetch(url: str, what: str) -> bytes:
        if "/activity?" in url:
            return json.dumps(activity_events).encode()
        if "/compare/" in url:
            return _compare_reading(url, [old_rev] + [f"{idx}" * 40 for idx in range(4, -1, -1)])
        return b"archive-bytes-for-day1"

    with mock.patch.object(provisions, "fetch", side_effect=fake_fetch):
        res = bmp.bump_pins(pins_file, now=day4, only=["kun"], min_age_hours=72.0)

    assert res["errors"] == []
    assert res["changed"] == [{"tool": "kun", "from": old_rev[:12], "to": "3" * 12}]
    saved = json.loads(pins_file.read_text(encoding="utf-8"))
    assert saved["tools"]["kun"]["rev"] == "3" * 40


def test_force_push_removed_commit_is_skipped_via_compare(tmp_path: Path) -> None:
    """A commit removed from main by a later force_push is skipped even once 72h old."""
    now = dt.datetime(2026, 12, 15, 12, 0, 0, tzinfo=UTC)
    old_rev = "1" * 40
    retracted_rev = "2" * 40
    surviving_rev = "3" * 40
    activity_events = [
        {
            "activity_type": "force_push",
            "after": "4" * 40,
            "timestamp": (now - dt.timedelta(hours=12)).isoformat().replace("+00:00", "Z"),
        },
        {
            "activity_type": "push",
            "after": retracted_rev,
            "timestamp": (now - dt.timedelta(hours=80)).isoformat().replace("+00:00", "Z"),
        },
        {
            "activity_type": "push",
            "after": surviving_rev,
            "timestamp": (now - dt.timedelta(hours=96)).isoformat().replace("+00:00", "Z"),
        },
    ]
    pins_file = tmp_path / "pins.json"
    pins_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "min_age_hours": 72,
                "platform": "linux-x86_64",
                "tools": {
                    "kun": {
                        "kind": "git",
                        "repo": "kunchenguid/kun",
                        "version": old_rev[:12],
                        "rev": old_rev,
                        "published_at": (now - dt.timedelta(days=10))
                        .isoformat()
                        .replace("+00:00", "Z"),
                        "url": f"https://github.com/kunchenguid/kun/archive/{old_rev}.tar.gz",
                        "sha256": "a" * 64,
                    }
                },
            }
        )
    )

    def fake_fetch(url: str, what: str) -> bytes:
        if "/activity?" in url:
            return json.dumps(activity_events).encode()
        if "/compare/" in url:
            return _compare_reading(
                url, [old_rev, surviving_rev, "4" * 40], forks={retracted_rev: 1}
            )
        return b"archive-bytes-for-surviving"

    with mock.patch.object(provisions, "fetch", side_effect=fake_fetch):
        res = bmp.bump_pins(pins_file, now=now, only=["kun"], min_age_hours=72.0)

    assert res["errors"] == []
    assert res["changed"] == [{"tool": "kun", "from": old_rev[:12], "to": surviving_rev[:12]}]
    saved = json.loads(pins_file.read_text(encoding="utf-8"))
    assert saved["tools"]["kun"]["rev"] == surviving_rev


def test_branch_with_no_eligible_activity_reports_error(tmp_path: Path) -> None:
    """A branch-tracked source with no eligible activity entry reports an error (not a silent skip)."""
    now = dt.datetime(2026, 12, 15, 12, 0, 0, tzinfo=UTC)
    young_ts = (now - dt.timedelta(hours=12)).isoformat().replace("+00:00", "Z")
    old_rev = "1" * 40
    pins_file = tmp_path / "pins.json"
    pins_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "min_age_hours": 72,
                "platform": "linux-x86_64",
                "tools": {
                    "kun": {
                        "kind": "git",
                        "repo": "kunchenguid/kun",
                        "version": old_rev[:12],
                        "rev": old_rev,
                        "published_at": (now - dt.timedelta(days=10))
                        .isoformat()
                        .replace("+00:00", "Z"),
                        "url": f"https://github.com/kunchenguid/kun/archive/{old_rev}.tar.gz",
                        "sha256": "a" * 64,
                    }
                },
            }
        )
    )

    def fake_fetch(url: str, what: str) -> bytes:
        if "/activity?" in url:
            return json.dumps(
                [{"activity_type": "push", "after": "2" * 40, "timestamp": young_ts}]
            ).encode()
        raise AssertionError(f"unexpected fetch URL: {url}")

    with mock.patch.object(provisions, "fetch", side_effect=fake_fetch):
        res = bmp.bump_pins(pins_file, now=now, only=["kun"], min_age_hours=72.0)

    assert res["changed"] == []
    assert res["skipped"] == []
    assert len(res["errors"]) == 1
    assert res["errors"][0]["tool"] == "kun"
    assert "no branch activity entry" in res["errors"][0]["error"]


def test_bump_pr_body_passes_check_pr_body(tmp_path: Path) -> None:
    """Generated bump PR body passes scripts/check_pr_body.py and requires --tracking-issue."""
    body = bmp.format_bump_pr_body([{"tool": "gh", "from": "2.100.0", "to": "2.107.0"}], 1777)
    body_file = tmp_path / "pr-body.md"
    body_file.write_text(body, encoding="utf-8")
    res = subprocess.run(
        [sys.executable, str(ROOT / "scripts/check_pr_body.py"), str(body_file)],
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, f"check_pr_body.py failed: {res.stdout}\n{res.stderr}"

    with pytest.raises(SystemExit) as exc:
        bmp.main(["--pr-body-out", str(body_file), "--dry-run"])
    assert exc.value.code == 2


def test_refresh_npm_lock_passes_before_cutoff(tmp_path: Path) -> None:
    """_refresh_npm_lock passes --before=<cutoff> to npm so transitive deps honor the 3-day delay."""
    cutoff = dt.datetime(2026, 12, 12, 12, 0, 0, tzinfo=UTC)
    captured_cmd: list[str] = []

    def fake_run(
        cmd: list[str], *, cwd: Path, **kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        captured_cmd.extend(cmd)
        (cwd / "package-lock.json").write_text(
            json.dumps(
                {
                    "packages": {
                        "": {},
                        "node_modules/gh-axi": {
                            "resolved": "https://registry.npmjs.org/gh-axi/-/gh-axi-0.1.53.tgz",
                            "integrity": "sha512-abc==",
                            "bin": {"gh-axi": "dist/cli.js"},
                        },
                    }
                }
            )
        )
        return subprocess.CompletedProcess(cmd, 0, "", "")

    with (
        mock.patch.object(bmp.shutil, "which", return_value="/usr/bin/npm"),
        mock.patch.object(subprocess, "run", side_effect=fake_run),
    ):
        bmp._refresh_npm_lock(tmp_path, "gh-axi", {"gh-axi": "0.1.53"}, cutoff=cutoff)

    assert "--before=2026-12-12T12:00:00Z" in captured_cmd
    lock = json.loads((tmp_path / "gh-axi.json").read_text(encoding="utf-8"))
    assert lock["bins"] == {"gh-axi": "node_modules/gh-axi/dist/cli.js"}


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false",
         "-C", str(repo), *args],
        check=True, capture_output=True, text=True,
    ).stdout.strip()


@pytest.fixture
def firstmate_upstream(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    """A local Firstmate upstream at the old pin, with one carried patch written on that pin.

    The bump clones it in place of GitHub and writes refit patches to its patch directory.
    """
    upstream = tmp_path / "firstmate"
    upstream.mkdir()
    _git(upstream, "init", "-q", "-b", "main")
    lines = [f"line {n}" for n in range(1, 41)]
    (upstream / "watch.sh").write_text("".join(f"{x}\n" for x in lines))
    _git(upstream, "add", "watch.sh")
    _git(upstream, "commit", "-q", "-m", "upstream: initial")
    old_rev = _git(upstream, "rev-parse", "HEAD")
    _git(upstream, "checkout", "-q", "-b", "fix")
    patched = list(lines)
    patched[4] = "line 5 patched"
    (upstream / "watch.sh").write_text("".join(f"{x}\n" for x in patched))
    _git(upstream, "commit", "-q", "-am", "fix: carried")
    patches = tmp_path / "patches"
    _git(upstream, "format-patch", "-q", "-o", str(patches), "main..fix")
    _git(upstream, "checkout", "-q", "main")
    monkeypatch.setattr(bmp, "FIRSTMATE_PATCH_DIR", patches)
    monkeypatch.setattr(bmp, "GIT_CLONE_URL", str(upstream))
    return {"repo": upstream, "lines": lines, "old_rev": old_rev, "patches": patches}


def _bump_firstmate_to(tmp_path: Path, up: dict[str, object], lines: list[str]) -> tuple[str, dict]:
    """Push <lines> upstream as a mature commit and run the Firstmate bump against it."""
    repo = up["repo"]
    (repo / "watch.sh").write_text("".join(f"{x}\n" for x in lines))
    _git(repo, "commit", "-q", "-am", "upstream: edit")
    new_rev = _git(repo, "rev-parse", "HEAD")
    archive = subprocess.run(
        ["git", "-C", str(repo), "archive", "--format=tar.gz", f"--prefix=firstmate-{new_rev}/", new_rev],
        check=True, capture_output=True,
    ).stdout
    now = dt.datetime(2026, 12, 15, 12, 0, 0, tzinfo=UTC)
    old_ts = (now - dt.timedelta(hours=100)).isoformat().replace("+00:00", "Z")
    old_rev = up["old_rev"]
    pins_file = tmp_path / "pins.json"
    pins_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "min_age_hours": 72,
                "platform": "linux-x86_64",
                "tools": {
                    "firstmate": {
                        "kind": "git",
                        "repo": "kunchenguid/firstmate",
                        "version": old_rev[:12],
                        "rev": old_rev,
                        "published_at": old_ts,
                        "url": f"https://github.com/kunchenguid/firstmate/archive/{old_rev}.tar.gz",
                        "sha256": "c" * 64,
                    }
                },
            }
        )
    )

    def fake_fetch(url: str, what: str) -> bytes:
        if "/activity?" in url:
            return json.dumps(
                [{"activity_type": "pr_merge", "after": new_rev, "timestamp": old_ts}]
            ).encode()
        if "/compare/" in url:
            return _compare_reading(url, [old_rev, new_rev])
        return archive

    with mock.patch.object(provisions, "fetch", side_effect=fake_fetch):
        res = bmp.bump_pins(pins_file, now=now, only=["firstmate"], min_age_hours=72.0)
    return new_rev, res


def test_firstmate_bump_rejects_candidate_when_patch_layer_conflicts(
    tmp_path: Path, firstmate_upstream: dict
) -> None:
    """The pin and the patches stay when upstream rewrote the line a carried patch changes."""
    patch = next(firstmate_upstream["patches"].glob("*.patch"))
    before = patch.read_text()
    lines = list(firstmate_upstream["lines"])
    lines[4] = "line 5 rewritten upstream"

    _, res = _bump_firstmate_to(tmp_path, firstmate_upstream, lines)

    assert res["changed"] == []
    assert len(res["errors"]) == 1
    assert "patch layer no longer applies" in res["errors"][0]["error"]
    saved = json.loads((tmp_path / "pins.json").read_text(encoding="utf-8"))
    assert saved["tools"]["firstmate"]["rev"] == firstmate_upstream["old_rev"]
    assert patch.read_text() == before


def test_firstmate_bump_promotes_candidate_when_patch_layer_fits(
    tmp_path: Path, firstmate_upstream: dict
) -> None:
    """An upstream change away from every patch moves the pin and rewrites no patch."""
    patch = next(firstmate_upstream["patches"].glob("*.patch"))
    before = patch.read_text()
    lines = list(firstmate_upstream["lines"])
    lines[30] = "line 31 edited upstream"

    new_rev, res = _bump_firstmate_to(tmp_path, firstmate_upstream, lines)

    assert res["errors"] == []
    assert res["changed"] == [
        {"tool": "firstmate", "from": firstmate_upstream["old_rev"][:12], "to": new_rev[:12]}
    ]
    assert res["refit"] == []
    saved = json.loads((tmp_path / "pins.json").read_text(encoding="utf-8"))
    assert saved["tools"]["firstmate"]["rev"] == new_rev
    assert "_patch_refits" not in saved["tools"]["firstmate"]
    assert patch.read_text() == before


def test_firstmate_bump_refits_a_patch_that_drifted_with_the_pin(
    tmp_path: Path, firstmate_upstream: dict
) -> None:
    """The bump carries the patch layer to the new pin.

    Upstream edits a context line of the carried patch. The patch file no longer
    fits the new revision's archive as written, so before this change the bump
    errored and the patches were refit by hand. Now the bump moves the pin and
    rewrites the patch against the new revision in the same change.
    """
    patch = next(firstmate_upstream["patches"].glob("*.patch"))
    lines = list(firstmate_upstream["lines"])
    lines[2] = "line 3 edited upstream"

    new_rev, res = _bump_firstmate_to(tmp_path, firstmate_upstream, lines)

    assert res["errors"] == []
    assert res["changed"] == [
        {"tool": "firstmate", "from": firstmate_upstream["old_rev"][:12], "to": new_rev[:12]}
    ]
    assert res["refit"] == [patch.name]
    saved = json.loads((tmp_path / "pins.json").read_text(encoding="utf-8"))
    assert saved["tools"]["firstmate"]["rev"] == new_rev
    assert "_patch_refits" not in saved["tools"]["firstmate"]
    refit = patch.read_text()
    assert "Subject: [PATCH] fix: carried" in refit
    assert " line 3 edited upstream" in refit
    assert "+line 5 patched" in refit
    # The refit file fits the history-less archive Nix builds from the new pin.
    archive = subprocess.run(
        ["git", "-C", str(firstmate_upstream["repo"]), "archive", "--format=tar.gz", "--prefix=x/", new_rev],
        check=True, capture_output=True,
    ).stdout
    bmp._check_firstmate_patch_layer(archive, new_rev)


def test_firstmate_pin_newer_than_mature_commit_is_kept(tmp_path: Path) -> None:
    """Replays the scheduled bump of 2026-12-17, which tried to move Firstmate back.

    A reviewed pull request had pinned 901ede9d (pushed 2026-12-16) with the patch
    layer refit to it. The newest push at least 72h old was 35a1b8e6, 16 commits
    older, and the refit layer does not apply to it. The bump must keep the pin.
    """
    now = dt.datetime(2026, 12, 17, 14, 20, 42, tzinfo=UTC)
    pin = {
        "kind": "git",
        "repo": "kunchenguid/firstmate",
        "version": "901ede9da61d",
        "rev": "901ede9da61d5e22685997f08d5efe6f944b6c0f",
        "published_at": "2026-12-16T20:26:07Z",
        "url": "https://github.com/kunchenguid/firstmate/archive/901ede9da61d5e22685997f08d5efe6f944b6c0f.tar.gz",
        "sha256": "3b1977e3858ddad75809b22fbf8f64972aa1001c40defedb12da96867b4436f0",
    }
    # GitHub's activity feed for refs/heads/main at that time, newest first. Every
    # entry is a squash merge, so the branch is this list in reverse.
    activity = [
        ("9a88e88789fcfcf9e821387b02e31e7fc1046395", "2026-12-17T12:03:09Z"),
        ("f184e176873bca1918c0a9994deac0487902adb0", "2026-12-17T07:19:28Z"),
        ("1ad57ab789bcb1c57e7b2955540116183458e5e2", "2026-12-17T03:35:11Z"),
        ("a0c51db7a1d3d044c8aa444f46acf8748036a691", "2026-12-17T03:16:37Z"),
        ("a479b110ff7ef40aab098d718c6588b4f9a0bb23", "2026-12-16T23:53:36Z"),
        ("901ede9da61d5e22685997f08d5efe6f944b6c0f", "2026-12-16T20:26:07Z"),
        ("4b3e979b36107aded69ce3170b326004c25c93e9", "2026-12-16T19:16:54Z"),
        ("d718b408753a3a4fa195bface0ace0989bade26d", "2026-12-16T15:45:18Z"),
        ("5435b268fd5799e9ec7c8e473a5d0799292d5fe7", "2026-12-16T15:20:55Z"),
        ("4b30dc9b07765f7e52e29635ab016f161a74fb3a", "2026-12-16T11:26:39Z"),
        ("5353b20852b448307c604ed464ffe893329e16cc", "2026-12-16T07:36:16Z"),
        ("cbac78925231c66b92d23a5156985c9bbc0f12f8", "2026-12-16T03:24:45Z"),
        ("b7134097f0a991a120d15daad5ec99cbfcd52165", "2026-12-15T19:41:37Z"),
        ("9e1f638fccd7a7df680c0cc5bdd93a83f3eb9790", "2026-12-15T19:16:39Z"),
        ("94a0ec7a9986f1f5118e867d7dd87a86d0bedd21", "2026-12-15T15:46:09Z"),
        ("1f5c2cc989f2f9c2473d2efa93163ff3078464c1", "2026-12-15T15:22:29Z"),
        ("b9e555706e093e07f733e3cce9f5fff8ae295e89", "2026-12-15T11:50:29Z"),
        ("470dcbc9d7841fa1aecfb9d27d4fab93c981a798", "2026-12-15T11:20:57Z"),
        ("0bf4503c9846798747bc42ac5db7e014780b8409", "2026-12-15T07:46:09Z"),
        ("1eb9c939d814fcc68d07b55b325bc5f0e7dceaee", "2026-12-15T07:21:46Z"),
        ("1e7552c5201828fec1dc678795575f5dd4350166", "2026-12-14T23:12:42Z"),
        ("35a1b8e68b0e4d5312f5eaac715d49a4ce7721d2", "2026-12-13T07:16:40Z"),
        ("ac21569169f3f14bdb59a19e87f1ea9e554207f7", "2026-12-13T03:45:42Z"),
        ("595f44046d18cc7c318ca1e0a44cb164e5293202", "2026-12-12T23:21:48Z"),
    ]
    branch = [sha for sha, _ in reversed(activity)]
    pins_file = tmp_path / "pins.json"
    pins_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "min_age_hours": 72,
                "platform": "linux-x86_64",
                "tools": {"firstmate": pin},
            }
        )
    )

    def fake_fetch(url: str, what: str) -> bytes:
        if "/activity?" in url:
            return json.dumps(
                [
                    {"activity_type": "pr_merge", "after": sha, "timestamp": ts}
                    for sha, ts in activity
                ]
            ).encode()
        if "/compare/" in url:
            return _compare_reading(url, branch)
        raise AssertionError(f"unexpected fetch: {url}")

    with mock.patch.object(provisions, "fetch", side_effect=fake_fetch):
        res = bmp.bump_pins(pins_file, now=now, only=["firstmate"], min_age_hours=72.0)

    assert res["errors"] == []
    assert res["changed"] == []
    assert res["unchanged"] == ["firstmate"]
    saved = json.loads(pins_file.read_text(encoding="utf-8"))
    assert saved["tools"]["firstmate"] == pin


def test_bounded_branch_pin_moves_only_forward_to_a_mature_push(tmp_path: Path) -> None:
    """Formal verification, bounded check over every case up to 6 pushes.

    Rule (docs/dependencies.md, 72-hour delay; the 2026-12-17 downgrade): a branch pin
    moves only to the newest push at least 72 hours old that is still on the branch,
    and it stays put when that push is older than a pin that is still on the branch.

    Cases: every linear branch of 1 to 6 pushes a day apart, every pin on the branch
    or on a commit off it (such as one a force push dropped) at each branch position,
    and every count of pushes past the 72h cut, 224 cases in all.
    """
    t0 = dt.datetime(2026, 12, 1, 12, 0, 0, tzinfo=UTC)

    def iso(t: dt.datetime) -> str:
        return t.isoformat().replace("+00:00", "Z")

    cases = 0
    for n in range(1, 7):
        branch = [f"{i + 1:040x}" for i in range(n)]
        pushed = [t0 + dt.timedelta(days=i) for i in range(n)]
        pins = [(rev, pushed[i], None) for i, rev in enumerate(branch)] + [
            (f"f{q + 1:039x}", pushed[q] + dt.timedelta(hours=1), q) for q in range(n)
        ]
        for mature in range(n + 1):
            # Push mature-1 is exactly 72h old and push mature is 48h old.
            now = t0 + dt.timedelta(hours=48) + dt.timedelta(days=mature)
            feed = [
                {"activity_type": "push", "after": rev, "timestamp": iso(t)}
                for rev, t in reversed(list(zip(branch, pushed)))
                if t <= now
            ]
            for pin_rev, pin_pub, fork_of in pins:
                cases += 1
                case = f"n={n} mature={mature} pin={pin_rev[-2:]}"
                pin = {
                    "kind": "git",
                    "repo": "kunchenguid/kun",
                    "version": pin_rev[:12],
                    "rev": pin_rev,
                    "published_at": iso(pin_pub),
                    "url": f"https://github.com/kunchenguid/kun/archive/{pin_rev}.tar.gz",
                    "sha256": "a" * 64,
                }
                pins_file = tmp_path / "pins.json"
                pins_file.write_text(
                    json.dumps(
                        {
                            "schema_version": 1,
                            "min_age_hours": 72,
                            "platform": "linux-x86_64",
                            "tools": {"kun": pin},
                        }
                    )
                )
                forks = {pin_rev: fork_of} if fork_of is not None else {}

                def fake_fetch(url: str, what: str) -> bytes:
                    if "/activity?" in url:
                        return json.dumps(feed).encode()
                    if "/compare/" in url:
                        return _compare_reading(url, branch, forks)
                    return f"archive {url}".encode()

                with mock.patch.object(provisions, "fetch", side_effect=fake_fetch):
                    res = bmp.bump_pins(pins_file, now=now, only=["kun"], min_age_hours=72.0)
                saved = json.loads(pins_file.read_text(encoding="utf-8"))["tools"]["kun"]

                if mature == 0:
                    assert res["changed"] == [], case
                    assert "no branch activity entry" in res["errors"][0]["error"], case
                    assert saved == pin, case
                    continue
                assert res["errors"] == [], case
                candidate = branch[mature - 1]
                if fork_of is None and branch.index(pin_rev) >= mature - 1:
                    assert res["changed"] == [], case
                    assert saved == pin, case
                else:
                    assert res["changed"] == [
                        {"tool": "kun", "from": pin_rev[:12], "to": candidate[:12]}
                    ], case
                    assert saved["rev"] == candidate, case
                    assert now - bmp.parse_iso8601(saved["published_at"]) >= dt.timedelta(
                        hours=72
                    ), case
    assert cases == 224


def test_property_age_and_checksum_gate() -> None:
    """Formal-verification property test (seed=crewship-pins-v1, 500 cases).

    Rule: The pin bumper never promotes a release that is younger than 72 hours
    (3 days), lacks a valid 64-hex SHA-256 publisher checksum, or (for Node)
    falls below the security minimum version.
    """
    rng = random.Random("crewship-pins-v1")
    now = dt.datetime(2026, 12, 15, 12, 0, 0, tzinfo=UTC)

    for _ in range(500):
        releases = []
        expected_eligible = []
        for idx in range(rng.randint(1, 8)):
            age_secs = rng.choice(
                [0, 3600, 72 * 3600 - 1, 72 * 3600, 72 * 3600 + 1, rng.randint(-3600, 200 * 3600)]
            )
            pub = now - dt.timedelta(seconds=age_secs)
            draft = rng.random() < 0.2
            pre = rng.random() < 0.25
            rel = {
                "tag_name": f"v1.0.{idx}",
                "draft": draft,
                "prerelease": pre,
                "published_at": pub.isoformat().replace("+00:00", "Z"),
            }
            releases.append(rel)
            if not draft and not pre and age_secs >= 72 * 3600:
                expected_eligible.append((pub, rel))

        chosen = bmp.select_eligible_github_release(
            releases, now, prerelease=False, min_age_hours=72.0
        )
        if not expected_eligible:
            assert chosen is None
        else:
            assert chosen is not None
            assert not chosen["draft"]
            assert not chosen["prerelease"]
            chosen_pub = bmp.parse_iso8601(chosen["published_at"])
            assert (now - chosen_pub) >= dt.timedelta(hours=72)
            newest_pub = max(p for p, _ in expected_eligible)
            assert chosen_pub == newest_pub

        major = rng.choice([18, 20, 22, 24, 26, 28])
        minor = rng.randint(0, 30)
        patch = rng.randint(0, 15)
        days_ago = rng.randint(0, 10)
        date_str = (now - dt.timedelta(days=days_ago)).strftime("%Y-%m-%d")
        node_rel = {"version": f"v{major}.{minor}.{patch}", "date": date_str}
        node_chosen = bmp.select_eligible_node_release([node_rel], now, min_age_hours=72.0)

        min_req = provisions.NODE_SECURITY_MINIMUMS.get(major)
        is_secure = (min_req is not None and (major, minor, patch) >= min_req) or (
            major > max(provisions.NODE_SECURITY_MINIMUMS)
        )
        end_of_day = dt.datetime.strptime(date_str, "%Y-%m-%d").replace(
            hour=23, minute=59, second=59, tzinfo=UTC
        )
        is_old_enough = (now - end_of_day) >= dt.timedelta(hours=72)
        if is_secure and is_old_enough:
            assert node_chosen == node_rel
        else:
            assert node_chosen is None

        good_hex = "".join(rng.choice("0123456789abcdef") for _ in range(64))
        assert bmp.is_valid_sha256(good_hex)
        bad_candidate = rng.choice(
            [
                "",
                good_hex[:-1],
                good_hex + "a",
                good_hex.upper(),
                "g" + good_hex[1:],
                "sha256:" + good_hex,
            ]
        )
        assert not bmp.is_valid_sha256(bad_candidate)


def test_sgrep_tslp_bundle_matches_cargo_lock() -> None:
    """sgrep.tslp_bundle in pins.json matches tree-sitter-language-pack in sgrep.Cargo.lock."""
    tools = json.loads(PINS_PATH.read_text(encoding="utf-8"))["tools"]
    bundle = tools["sgrep"]["tslp_bundle"]
    lock_ver = bmp.extract_cargo_lock_crate_version(
        (ROOT / "nix/pkgs/locks/sgrep.Cargo.lock").read_text(encoding="utf-8"),
        "tree-sitter-language-pack",
    )
    assert bundle["version"] == lock_ver
    assert bundle["url"].startswith("https://")
    assert bundle["sha256_url"].startswith("https://")
    assert bmp.is_valid_sha256(bundle["sha256"])
    assert bmp.is_valid_sha256(bundle["sha256_file_sha256"])


def test_sgrep_bump_refreshes_and_gates_tslp_bundle(tmp_path: Path) -> None:
    """Bumping sgrep refreshes tslp_bundle after 72h and checksum checks, keeping old pin on error."""
    import io
    import tarfile

    now = dt.datetime(2026, 12, 16, 12, 0, 0, tzinfo=UTC)
    old_rev = "1" * 40
    new_rev = "2" * 40
    old_entry = {
        "kind": "git",
        "repo": "context-dot-dev/sgrep",
        "version": old_rev[:12],
        "rev": old_rev,
        "published_at": "2026-10-16T03:56:02Z",
        "url": f"https://github.com/context-dot-dev/sgrep/archive/{old_rev}.tar.gz",
        "sha256": "a" * 64,
        "tslp_bundle": {
            "version": "1.21.0",
            "published_at": "2026-10-04T20:26:35Z",
            "url": "https://example.invalid/parser-sources-1.21.0.tar.zst",
            "sha256": "b" * 64,
            "sha256_url": "https://example.invalid/parser-sources-1.21.0.tar.zst.sha256",
            "sha256_file_sha256": "c" * 64,
        },
    }

    lock_content = b'[[package]]\nname = "tree-sitter-language-pack"\nversion = "1.22.0"\n'
    arc_buf = io.BytesIO()
    with tarfile.open(fileobj=arc_buf, mode="w:gz") as tf:
        info = tarfile.TarInfo(name=f"sgrep-{new_rev}/Cargo.lock")
        info.size = len(lock_content)
        tf.addfile(info, io.BytesIO(lock_content))
    sgrep_tarball = arc_buf.getvalue()

    tslp_archive_bytes = b"fake-zst-parser-bundle-1.22.0"
    tslp_archive_sha = hashlib.sha256(tslp_archive_bytes).hexdigest()
    good_sidecar = f"{tslp_archive_sha}  parser-sources-1.22.0.tar.zst\n".encode()
    bad_sidecar = f"{'0' * 64}  parser-sources-1.22.0.tar.zst\n".encode()

    def _run_case(bundle_updated_at: str, sidecar_bytes: bytes) -> tuple[dict, dict]:
        pins_file = tmp_path / "pins.json"
        pins_file.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "min_age_hours": 72,
                    "platform": "linux-x86_64",
                    "tools": {"sgrep": old_entry},
                }
            ),
            encoding="utf-8",
        )
        rel_payload = {
            "draft": False,
            "prerelease": False,
            "published_at": "2026-12-01T00:00:00Z",
            "assets": [
                {
                    "name": "parser-sources-1.22.0.tar.zst",
                    "updated_at": bundle_updated_at,
                    "browser_download_url": "https://example.invalid/parser-sources-1.22.0.tar.zst",
                },
                {
                    "name": "parser-sources-1.22.0.tar.zst.sha256",
                    "updated_at": bundle_updated_at,
                    "browser_download_url": "https://example.invalid/parser-sources-1.22.0.tar.zst.sha256",
                },
            ],
        }

        def fake_fetch(url: str, _label: str) -> bytes:
            if "/activity?" in url:
                return json.dumps(
                    [
                        {
                            "activity_type": "push",
                            "after": new_rev,
                            "timestamp": "2026-12-10T00:00:00Z",
                        }
                    ]
                ).encode()
            if "/compare/" in url:
                return _compare_reading(url, [old_rev, new_rev])
            if url.endswith(f"/archive/{new_rev}.tar.gz"):
                return sgrep_tarball
            if "/releases/tags/v1.22.0" in url:
                return json.dumps(rel_payload).encode()
            if url.endswith(".tar.zst.sha256"):
                return sidecar_bytes
            if url.endswith(".tar.zst"):
                return tslp_archive_bytes
            raise AssertionError(f"unexpected URL: {url}")

        def fake_download(_url: str, _sha: str, dest: Path) -> None:
            dest.write_bytes(sgrep_tarball)

        with (
            mock.patch.object(provisions, "fetch", side_effect=fake_fetch),
            mock.patch.object(provisions, "download", side_effect=fake_download),
        ):
            res = bmp.bump_pins(
                pins_file, only={"sgrep"}, now=now, min_age_hours=72.0, dry_run=False
            )
        saved = json.loads(pins_file.read_text(encoding="utf-8"))
        return res, saved

    # 1. Eligible bundle >= 72h old with matching checksum promotes sgrep, tslp_bundle, and Cargo.lock.
    ok_res, ok_saved = _run_case("2026-12-12T00:00:00Z", good_sidecar)
    assert ok_res["errors"] == []
    assert [c["tool"] for c in ok_res["changed"]] == ["sgrep"]
    assert ok_saved["tools"]["sgrep"]["rev"] == new_rev
    assert ok_saved["tools"]["sgrep"]["tslp_bundle"]["version"] == "1.22.0"
    assert ok_saved["tools"]["sgrep"]["tslp_bundle"]["sha256"] == tslp_archive_sha
    assert (
        ok_saved["tools"]["sgrep"]["tslp_bundle"]["sha256_file_sha256"]
        == hashlib.sha256(good_sidecar).hexdigest()
    )
    assert (tmp_path / "locks/sgrep.Cargo.lock").read_bytes() == lock_content

    # 2. Bundle asset updated_at < 72h old reports an error and keeps the old sgrep pin.
    young_res, young_saved = _run_case("2026-12-15T12:00:00Z", good_sidecar)
    assert young_res["changed"] == []
    assert any(
        e["tool"] == "sgrep" and "younger than 72h" in e["error"] for e in young_res["errors"]
    )
    assert young_saved["tools"]["sgrep"]["rev"] == old_rev

    # 3. Checksum mismatch against .sha256 sidecar reports an error and keeps the old sgrep pin.
    bad_res, bad_saved = _run_case("2026-12-12T00:00:00Z", bad_sidecar)
    assert bad_res["changed"] == []
    assert any(e["tool"] == "sgrep" and "SHA-256 mismatch" in e["error"] for e in bad_res["errors"])
    assert bad_saved["tools"]["sgrep"]["rev"] == old_rev


@pytest.mark.parametrize(
    ("platform_key", "gnu_arch", "new_sha"),
    [
        ("linux-x86_64", "x86_64", "1" * 64),
        ("linux-aarch64", "aarch64", "2" * 64),
    ],
)
def test_ratchet_bump_promotes_mature_release_for_both_linux_arches(
    tmp_path: Path, platform_key: str, gnu_arch: str, new_sha: str
) -> None:
    """Ratchet pin update promotes a newer release >=72h old for both Linux CPU types and skips younger ones."""
    now = dt.datetime(2026, 12, 20, 12, 0, 0, tzinfo=UTC)
    old_ts = (now - dt.timedelta(days=10)).isoformat().replace("+00:00", "Z")
    mature_ts = (now - dt.timedelta(hours=80)).isoformat().replace("+00:00", "Z")
    young_ts = (now - dt.timedelta(hours=24)).isoformat().replace("+00:00", "Z")
    old_sha = "0" * 64
    old_asset = f"ratchet-v0.3.0-{gnu_arch}-unknown-linux-gnu.tar.gz"
    mature_asset = f"ratchet-v0.4.0-{gnu_arch}-unknown-linux-gnu.tar.gz"
    young_asset = f"ratchet-v0.5.0-{gnu_arch}-unknown-linux-gnu.tar.gz"

    pins_file = tmp_path / "pins.json"
    pins_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "min_age_hours": 72,
                "platform": platform_key,
                "tools": {
                    "ratchet": {
                        "kind": "github",
                        "repo": "itsthecsguy/ratchet",
                        "version": "0.3.0",
                        "published_at": old_ts,
                        "url": f"https://github.com/itsthecsguy/ratchet/releases/download/v0.3.0/{old_asset}",
                        "sha256": old_sha,
                        "asset": old_asset,
                        "binaries": {"ratchet": "ratchet-v*/ratchet"},
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    releases_payload = [
        {
            "tag_name": "v0.5.0",
            "draft": False,
            "prerelease": False,
            "published_at": young_ts,
            "assets": [
                {
                    "name": young_asset,
                    "browser_download_url": f"https://github.com/itsthecsguy/ratchet/releases/download/v0.5.0/{young_asset}",
                    "digest": f"sha256:{'9' * 64}",
                    "updated_at": young_ts,
                }
            ],
        },
        {
            "tag_name": "v0.4.0",
            "draft": False,
            "prerelease": False,
            "published_at": mature_ts,
            "assets": [
                {
                    "name": mature_asset,
                    "browser_download_url": f"https://github.com/itsthecsguy/ratchet/releases/download/v0.4.0/{mature_asset}",
                    "digest": f"sha256:{new_sha}",
                    "updated_at": mature_ts,
                }
            ],
        },
    ]

    def fake_fetch(url: str, what: str) -> bytes:
        assert "itsthecsguy/ratchet/releases" in url, f"unexpected fetch URL: {url}"
        return json.dumps(releases_payload).encode()

    with mock.patch.object(provisions, "fetch", side_effect=fake_fetch):
        res = bmp.bump_pins(
            pins_file, now=now, only=["ratchet"], platform_key=platform_key, min_age_hours=72.0
        )

    assert res["errors"] == []
    assert res["changed"] == [{"tool": "ratchet", "from": "0.3.0", "to": "0.4.0"}]
    saved = json.loads(pins_file.read_text(encoding="utf-8"))
    entry = saved["tools"]["ratchet"]
    assert entry["version"] == "0.4.0"
    assert entry["asset"] == mature_asset
    assert entry["sha256"] == new_sha
    assert entry["binaries"] == {"ratchet": "ratchet-v*/ratchet"}


# indexable-inc/blaze's release list read on 2026-12-24, trimmed to the assets the resolver reads.
BLAZE_RELEASES = json.loads((ROOT / "tests/blaze_releases.json").read_text(encoding="utf-8"))
BLAZE_SUMS = {
    "v0.20261222.2": "02a3633b38f690a1ccf3d15b8ca09e178ffd8a34b246850846384f657c2a1a7a  "
    "blaze-v0.20261222.2-aarch64-apple-darwin.tar.gz\n"
    "b7014a6ecfdf7ab9bfc93412be0e13b27850bb3900fe1dc3818d1cba953f67f4  "
    "blaze-v0.20261222.2-x86_64-unknown-linux-gnu.tar.gz\n",
    "v0.20261122.0": "45d5e42537f84a02146921f5dc8ad6ee0bea4db3cba610e597f8daef2ae0e1c9  "
    "blaze-v0.20261122.0-x86_64-unknown-linux-gnu.tar.gz\n"
    "c5e2437ab2b6aa40bb4528a290b257547fa632be64ab2a2d3914c2ea2c8e6f31  "
    "blaze-v0.20261122.0-x86_64-unknown-linux-gnu.tar.xz\n",
}


def _blaze_fetch(sums: dict[str, str]):
    def fake_fetch(url: str, what: str) -> bytes:
        if url.startswith("https://api.github.com/repos/indexable-inc/blaze/releases"):
            return json.dumps(BLAZE_RELEASES).encode()
        tag = url.split("/download/")[1].split("/")[0]
        assert url.endswith("/SHA256SUMS"), url
        return sums[tag].encode()

    return fake_fetch


@pytest.mark.parametrize(
    ("now", "version", "sha256", "library"),
    [
        # 0.20261222.x is under 72 hours old, so the newest mature x86-64 archive is 0.20261122.0;
        # the releases between them ship no x86-64 archive.
        (
            dt.datetime(2026, 12, 24, 12, tzinfo=UTC),
            "0.20261122.0",
            "45d5e42537f84a02146921f5dc8ad6ee0bea4db3cba610e597f8daef2ae0e1c9",
            "f90bbe551f640fe7fc0cb83ae77e3895912dd85e010bcaa1455f0eaa355aab6c",
        ),
        (
            dt.datetime(2026, 12, 26, 8, tzinfo=UTC),
            "0.20261222.2",
            "b7014a6ecfdf7ab9bfc93412be0e13b27850bb3900fe1dc3818d1cba953f67f4",
            None,
        ),
    ],
)
def test_blaze_offline_unlocked_follows_newest_mature_x86_64_archive(
    now: dt.datetime, version: str, sha256: str, library: str | None
) -> None:
    with mock.patch.object(provisions, "fetch", side_effect=_blaze_fetch(BLAZE_SUMS)):
        entry = bmp.resolve_one(
            "blaze-offline",
            now,
            "linux-x86_64",
            72.0,
            None,
            verify_gpg=False,
            ignore_pin_lock=True,
        )
    asset = f"blaze-v{version}-x86_64-unknown-linux-gnu.tar.gz"
    assert entry["version"] == version
    assert entry["asset"] == asset
    assert entry["url"] == (
        f"https://github.com/indexable-inc/blaze/releases/download/v{version}/{asset}"
    )
    assert entry["sha256"] == sha256
    assert entry.get("library", {}).get("sha256") == library
    assert "pin_locked" not in entry


def test_blaze_offline_pin_locks_to_vendored_fork_by_default() -> None:
    pinned_ver = bmp.BLAZE_PINNED_TAG.removeprefix("v")
    pinned_asset = f"blaze-v{pinned_ver}-x86_64-unknown-linux-gnu.tar.gz"
    pinned_sha = "a" * 64
    lib_sha = "b" * 64
    lib_asset = "library-7583968753f8b40892d4906a9627af6870a73eb90525c9f0712cd843cc621691.tar.xz"
    tag_release = {
        "tag_name": bmp.BLAZE_PINNED_TAG,
        "published_at": "2026-11-05T20:03:00Z",
        "assets": [
            {
                "name": pinned_asset,
                "browser_download_url": f"https://github.com/indexable-inc/blaze/releases/download/{bmp.BLAZE_PINNED_TAG}/{pinned_asset}",
                "digest": f"sha256:{pinned_sha}",
                "updated_at": "2026-11-05T20:03:00Z",
            },
            {
                "name": "SHA256SUMS",
                "browser_download_url": f"https://github.com/indexable-inc/blaze/releases/download/{bmp.BLAZE_PINNED_TAG}/SHA256SUMS",
                "updated_at": "2026-11-05T20:03:00Z",
            },
            {
                "name": lib_asset,
                "browser_download_url": f"https://github.com/indexable-inc/blaze/releases/download/{bmp.BLAZE_PINNED_TAG}/{lib_asset}",
                "digest": f"sha256:{lib_sha}",
                "updated_at": "2026-11-05T20:03:00Z",
            },
        ],
    }
    requested: list[str] = []

    def fake_fetch(url: str, what: str) -> bytes:
        requested.append(url)
        if url.endswith(f"/tags/{bmp.BLAZE_PINNED_TAG}"):
            return json.dumps(tag_release).encode()
        if url.endswith("/SHA256SUMS"):
            return f"{pinned_sha}  {pinned_asset}\n".encode()
        raise AssertionError(f"unexpected url: {url}")

    with mock.patch.object(provisions, "fetch", side_effect=fake_fetch):
        entry = bmp.resolve_one(
            "blaze-offline",
            dt.datetime(2026, 12, 28, 21, tzinfo=UTC),
            "linux-x86_64",
            72.0,
            None,
            verify_gpg=False,
            ignore_pin_lock=False,
        )
    assert entry is not None
    assert entry["version"] == pinned_ver
    assert entry["sha256"] == pinned_sha
    assert entry["library"]["sha256"] == lib_sha
    assert entry["pin_locked"] is True
    assert all("/releases?" not in u for u in requested)


def test_blaze_offline_refuses_sha256sums_that_disagree_with_github_digest() -> None:
    """A SHA256SUMS line that differs from GitHub's digest of the archive stops the bump."""
    tampered = {"v0.20261222.2": BLAZE_SUMS["v0.20261222.2"].replace("b7014a6e", "00000000")}
    with (
        mock.patch.object(provisions, "fetch", side_effect=_blaze_fetch(tampered)),
        pytest.raises(ValueError, match="does not match GitHub digest"),
    ):
        bmp.resolve_one(
            "blaze-offline",
            dt.datetime(2026, 12, 26, 8, tzinfo=UTC),
            "linux-x86_64",
            72.0,
            None,
            verify_gpg=False,
            ignore_pin_lock=True,
        )


def test_property_blaze_offline_pin_lock_never_moves_past_fork() -> None:
    rng = random.Random("crewship-blaze-pin-lock-v1")
    pinned_ver = bmp.BLAZE_PINNED_TAG.removeprefix("v")
    pinned_asset = f"blaze-v{pinned_ver}-x86_64-unknown-linux-gnu.tar.gz"
    for _ in range(400):
        pinned_sha = "".join(rng.choice("0123456789abcdef") for _ in range(64))
        bad_sum = rng.random() < 0.25
        sum_sha = ("0" if pinned_sha[0] != "0" else "1") + pinned_sha[1:] if bad_sum else pinned_sha
        has_lib = rng.random() < 0.8
        lib_sha = "".join(rng.choice("0123456789abcdef") for _ in range(64))
        assets = [
            {
                "name": pinned_asset,
                "browser_download_url": f"https://github.com/indexable-inc/blaze/releases/download/{bmp.BLAZE_PINNED_TAG}/{pinned_asset}",
                "digest": f"sha256:{pinned_sha}",
                "updated_at": "2026-11-05T20:03:00Z",
            },
            {
                "name": "SHA256SUMS",
                "browser_download_url": f"https://github.com/indexable-inc/blaze/releases/download/{bmp.BLAZE_PINNED_TAG}/SHA256SUMS",
                "updated_at": "2026-11-05T20:03:00Z",
            },
        ]
        if has_lib:
            assets.append(
                {
                    "name": "library-test.tar.xz",
                    "browser_download_url": f"https://github.com/indexable-inc/blaze/releases/download/{bmp.BLAZE_PINNED_TAG}/library-test.tar.xz",
                    "digest": f"sha256:{lib_sha}",
                    "updated_at": "2026-11-05T20:03:00Z",
                }
            )
        tag_release = {
            "tag_name": bmp.BLAZE_PINNED_TAG,
            "published_at": "2026-11-05T20:03:00Z",
            "assets": assets,
        }
        now = dt.datetime(2026, 12, 28, tzinfo=UTC) + dt.timedelta(days=rng.randint(0, 365))

        def fake_fetch(url: str, what: str) -> bytes:
            if url.endswith(f"/tags/{bmp.BLAZE_PINNED_TAG}"):
                return json.dumps(tag_release).encode()
            if url.endswith("/SHA256SUMS"):
                return f"{sum_sha}  {pinned_asset}\n".encode()
            raise AssertionError(f"pin-locked resolver must not query {url}")

        with mock.patch.object(provisions, "fetch", side_effect=fake_fetch):
            if bad_sum:
                with pytest.raises(ValueError, match="does not match GitHub digest"):
                    bmp.resolve_one(
                        "blaze-offline",
                        now,
                        "linux-x86_64",
                        72.0,
                        None,
                        verify_gpg=False,
                        ignore_pin_lock=False,
                    )
            else:
                entry = bmp.resolve_one(
                    "blaze-offline",
                    now,
                    "linux-x86_64",
                    72.0,
                    None,
                    verify_gpg=False,
                    ignore_pin_lock=False,
                )
                assert entry is not None
                assert entry["version"] == pinned_ver
                assert entry["pin_locked"] is True
                assert entry["sha256"] == pinned_sha
                assert (entry.get("library") or {}).get("sha256") == (lib_sha if has_lib else None)


def test_blaze_offline_bumps_only_in_its_own_lane(tmp_path: Path) -> None:
    """A run without --only leaves blaze-offline to its own lane and pull request."""
    seen: list[str] = []

    def fake_resolve(name: str, *args: object, **kwargs: object) -> None:
        seen.append(name)

    pins_file = tmp_path / "pins.json"
    now = dt.datetime(2026, 12, 26, 8, tzinfo=UTC)
    with mock.patch.object(bmp, "resolve_one", side_effect=fake_resolve):
        bmp.bump_pins(pins_file, now=now, dry_run=True)
        assert "blaze-offline" not in seen
        assert "blaze" in seen
        seen.clear()
        bmp.bump_pins(pins_file, now=now, dry_run=True, only=["blaze-offline"])
    assert seen == ["blaze-offline"]


def test_property_blaze_offline_picks_newest_mature_x86_64_release() -> None:
    """Formal-verification property test (seed=crewship-blaze-lane-v1, 400 cases).

    Rule (d:d-71s7dk): the Blaze lane picks the newest non-draft release, prereleases included,
    that is at least 72 hours old and ships the x86-64 Linux archive, or nothing when none does.
    """
    rng = random.Random("crewship-blaze-lane-v1")
    now = dt.datetime(2026, 12, 26, 8, tzinfo=UTC)
    for _ in range(400):
        releases = []
        expected: list[tuple[dt.datetime, str]] = []
        for idx in range(rng.randint(0, 10)):
            tag = f"v0.202612{idx:02d}.{rng.randint(0, 3)}"
            pub = now - dt.timedelta(
                seconds=rng.choice([0, 72 * 3600 - 1, 72 * 3600, rng.randint(0, 900 * 3600)])
            )
            stamp = pub.isoformat().replace("+00:00", "Z")
            draft = rng.random() < 0.15
            has_archive = rng.random() < 0.5
            name = f"blaze-{tag}-x86_64-unknown-linux-gnu.tar.gz"
            sha = "".join(rng.choice("0123456789abcdef") for _ in range(64))
            assets = [
                {
                    "name": "SHA256SUMS",
                    "browser_download_url": f"https://github.com/indexable-inc/blaze/releases/download/{tag}/SHA256SUMS",
                    "updated_at": stamp,
                },
                *(
                    [
                        {
                            "name": name,
                            "browser_download_url": f"https://github.com/indexable-inc/blaze/releases/download/{tag}/{name}",
                            "digest": f"sha256:{sha}",
                            "updated_at": stamp,
                        }
                    ]
                    if has_archive
                    else []
                ),
            ]
            releases.append(
                {
                    "tag_name": tag,
                    "draft": draft,
                    "prerelease": rng.random() < 0.4,
                    "published_at": stamp,
                    "assets": assets,
                    "sha": sha,
                }
            )
            if has_archive and not draft and now - pub >= dt.timedelta(hours=72):
                expected.append((pub, tag))

        def fake_fetch(url: str, what: str) -> bytes:
            if url.startswith("https://api.github.com/repos/indexable-inc/blaze/releases"):
                return json.dumps(releases).encode()
            tag = url.split("/download/")[1].split("/")[0]
            rel = next(r for r in releases if r["tag_name"] == tag)
            return f"{rel['sha']}  blaze-{tag}-x86_64-unknown-linux-gnu.tar.gz\n".encode()

        with mock.patch.object(provisions, "fetch", side_effect=fake_fetch):
            entry = bmp.resolve_one(
                "blaze-offline",
                now,
                "linux-x86_64",
                72.0,
                None,
                verify_gpg=False,
                ignore_pin_lock=True,
            )
        if not expected:
            assert entry is None
            continue
        newest = max(p for p, _ in expected)
        assert entry is not None
        assert bmp.parse_iso8601(entry["published_at"]) == newest
        assert f"v{entry['version']}" in {t for p, t in expected if p == newest}


def test_bump_nix_pins_workflow_gates_lanes_without_job_level_matrix_if(tmp_path: Path) -> None:
    import os

    import yaml

    wf = yaml.safe_load((ROOT / ".github/workflows/bump-nix-pins.yml").read_text(encoding="utf-8"))
    job = wf["jobs"]["bump"]
    assert "matrix." not in str(job.get("if", ""))
    steps = job["steps"]
    gate = next(s for s in steps if s.get("id") == "gate")
    for step in steps[1:]:
        assert "steps.gate.outputs.run == 'true'" in str(step.get("if", "")), step["name"]
    bump_step = next(s for s in steps if s.get("id") == "bump")
    assert bump_step["env"]["ONLY"] == "${{ steps.gate.outputs.only }}"

    cases = [
        ("", "", "true", ""),
        ("blaze-offline", "", "true", "blaze-offline"),
        ("", "omp", "true", "omp"),
        ("blaze-offline", "omp", "false", ""),
        ("", "blaze-offline", "false", ""),
        ("blaze-offline", "blaze-offline", "true", "blaze-offline"),
        ("", "omp, blaze-offline", "true", "omp"),
        ("blaze-offline", "omp, blaze-offline", "true", "blaze-offline"),
    ]
    out_file = tmp_path / "out"
    for lane, raw, want_run, want_only in cases:
        out_file.write_text("", encoding="utf-8")
        res = subprocess.run(
            ["bash", "-e", "-c", gate["run"]],
            env={**os.environ, "LANE_ONLY": lane, "INPUT_ONLY": raw, "GITHUB_OUTPUT": str(out_file)},
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 0, res.stderr
        kv = dict(line.split("=", 1) for line in out_file.read_text(encoding="utf-8").splitlines())
        assert kv == {"run": want_run, "only": want_only}, (lane, raw, kv)


def test_tla_ts_bump_promotes_mature_release_and_refreshes_own_lock(tmp_path: Path) -> None:
    now = dt.datetime(2026, 12, 31, 12, 0, 0, tzinfo=UTC)
    old_ts = "2026-12-27T02:13:35.014000Z"
    mature_ts = (now - dt.timedelta(hours=80)).isoformat().replace("+00:00", "Z")
    young_ts = (now - dt.timedelta(hours=24)).isoformat().replace("+00:00", "Z")
    mature_bytes = b"tla-ts-0.0.31-tarball"
    mature_sri = "sha512-" + base64.b64encode(hashlib.sha512(mature_bytes).digest()).decode("ascii")
    mature_sha256 = hashlib.sha256(mature_bytes).hexdigest()
    mature_url = "https://registry.npmjs.org/tla-ts/-/tla-ts-0.0.31.tgz"
    young_url = "https://registry.npmjs.org/tla-ts/-/tla-ts-0.0.32.tgz"

    pins_file = tmp_path / "pins.json"
    pins_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "min_age_hours": 72,
                "platform": "linux-x86_64",
                "tools": {
                    "tla-ts": {
                        "kind": "npm",
                        "package": "tla-ts",
                        "version": "0.0.30",
                        "published_at": old_ts,
                        "url": "https://registry.npmjs.org/tla-ts/-/tla-ts-0.0.30.tgz",
                        "integrity": "sha512-DRAyrE4Uj79apk+lq6QQpd3vK0N9wn+J0ey3Tw/ymlgKibfkxIN+R4LMbQEZ/V7gXH6Bm5pH/fQ8TZsr0UTAQg==",
                        "sha256": "cb9fcb460ca7a1c3fae2a1c0da3bffb2426978f3cb046498132ea53e06052cec",
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    metadata = {
        "time": {"0.0.30": old_ts, "0.0.31": mature_ts, "0.0.32": young_ts},
        "versions": {
            "0.0.30": {"dist": {"tarball": "https://registry.npmjs.org/tla-ts/-/tla-ts-0.0.30.tgz", "integrity": "sha512-old"}},
            "0.0.31": {"dist": {"tarball": mature_url, "integrity": mature_sri}},
            "0.0.32": {"dist": {"tarball": young_url, "integrity": "sha512-young"}},
        },
    }

    def fake_fetch(url: str, what: str) -> bytes:
        if url == "https://registry.npmjs.org/tla-ts":
            return json.dumps(metadata).encode()
        if url == mature_url:
            return mature_bytes
        raise AssertionError(f"unexpected fetch URL: {url}")

    assert "tla-ts" in bmp.all_tool_names()
    assert "tla-ts" not in bmp.EXTRA_NPM_PACKAGES

    with (
        mock.patch.object(provisions, "fetch", side_effect=fake_fetch),
        mock.patch.object(bmp, "_refresh_npm_lock") as refresh_lock,
    ):
        res = bmp.bump_pins(pins_file, now=now, only=["tla-ts"], min_age_hours=72.0)

    assert res["errors"] == []
    assert res["changed"] == [{"tool": "tla-ts", "from": "0.0.30", "to": "0.0.31"}]
    saved = json.loads(pins_file.read_text(encoding="utf-8"))
    assert saved["tools"]["tla-ts"]["version"] == "0.0.31"
    assert saved["tools"]["tla-ts"]["sha256"] == mature_sha256
    assert saved["tools"]["tla-ts"]["integrity"] == mature_sri
    refresh_lock.assert_called_once_with(
        tmp_path / "locks/npm",
        "tla-ts",
        {"tla-ts": "0.0.31"},
        cutoff=now - dt.timedelta(hours=72),
    )


def test_tla_ts_bump_refuses_a_mature_version_below_current_pin(tmp_path: Path) -> None:
    now = dt.datetime(2026, 12, 31, 12, 0, 0, tzinfo=UTC)
    current_version = "0.0.30"
    lower_version = "0.0.27"
    lower_bytes = b"tla-ts-0.0.27-tarball"
    lower_sri = "sha512-" + base64.b64encode(hashlib.sha512(lower_bytes).digest()).decode("ascii")
    lower_url = "https://registry.npmjs.org/tla-ts/-/tla-ts-0.0.27.tgz"
    published_at = (now - dt.timedelta(hours=80)).isoformat().replace("+00:00", "Z")
    pins_file = tmp_path / "pins.json"
    pins_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "min_age_hours": 72,
                "platform": "linux-x86_64",
                "tools": {
                    "tla-ts": {
                        "kind": "npm",
                        "package": "tla-ts",
                        "version": current_version,
                        "published_at": published_at,
                        "url": "https://registry.npmjs.org/tla-ts/-/tla-ts-0.0.30.tgz",
                        "integrity": "sha512-current",
                        "sha256": "a" * 64,
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    metadata = {
        "time": {lower_version: published_at},
        "versions": {
            lower_version: {
                "dist": {"tarball": lower_url, "integrity": lower_sri}
            }
        },
    }

    def fake_fetch(url: str, what: str) -> bytes:
        if url == "https://registry.npmjs.org/tla-ts":
            return json.dumps(metadata).encode()
        if url == lower_url:
            return lower_bytes
        raise AssertionError(f"unexpected fetch URL: {url}")

    with (
        mock.patch.object(provisions, "fetch", side_effect=fake_fetch),
        mock.patch.object(bmp, "_refresh_npm_lock") as refresh_lock,
    ):
        res = bmp.bump_pins(pins_file, now=now, only=["tla-ts"], min_age_hours=72.0)

    assert res["errors"] == []
    assert res["changed"] == []
    assert res["skipped"] == [
        {"tool": "tla-ts", "reason": "no eligible release >= 72h old"}
    ]
    saved = json.loads(pins_file.read_text(encoding="utf-8"))
    assert saved["tools"]["tla-ts"]["version"] == current_version
    assert saved["tools"]["tla-ts"]["sha256"] == "a" * 64
    refresh_lock.assert_not_called()


def test_npm_selection_allows_a_new_pin() -> None:
    now = dt.datetime(2026, 12, 31, 12, 0, 0, tzinfo=UTC)
    published_at = (now - dt.timedelta(hours=80)).isoformat().replace("+00:00", "Z")
    version = "0.0.27"
    metadata = {
        "time": {version: published_at},
        "versions": {
            version: {
                "dist": {
                    "tarball": f"https://registry.npmjs.org/tla-ts/-/tla-ts-{version}.tgz",
                    "integrity": "sha512-placeholder",
                }
            }
        },
    }

    assert bmp.select_eligible_npm_version(metadata, now, min_age_hours=72.0) is not None
    assert bmp.select_eligible_npm_version(
        metadata, now, min_age_hours=72.0, current_version="bad"
    ) is None


def test_transient_site_outage_retries_warns_and_preserves_prior_pin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    now = dt.datetime(2026, 12, 31, 12, 0, 0, tzinfo=UTC)
    old_ts = (now - dt.timedelta(hours=100)).isoformat().replace("+00:00", "Z")
    good_sha = "a" * 64
    new_sha = "c" * 64

    for status in (504, 403):
        hits = {"codeberg": 0, "github": 0}

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                if "codeberg" in self.path:
                    hits["codeberg"] += 1
                    self.send_response(status)
                    self.end_headers()
                    self.wfile.write(b"unavailable")
                    return
                hits["github"] += 1
                body = json.dumps(
                    [
                        {
                            "tag_name": "v2.101.0",
                            "draft": False,
                            "prerelease": False,
                            "published_at": old_ts,
                            "assets": [
                                {
                                    "name": "gh_2.101.0_linux_amd64.tar.gz",
                                    "browser_download_url": "https://github.com/cli/cli/releases/download/v2.101.0/gh_2.101.0_linux_amd64.tar.gz",
                                    "digest": f"sha256:{new_sha}",
                                    "updated_at": old_ts,
                                }
                            ],
                        }
                    ]
                ).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args: object) -> None:
                pass

        srv = HTTPServer(("127.0.0.1", 0), Handler)
        port = srv.server_address[1]
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        try:
            pins_file = tmp_path / f"pins-{status}.json"
            pins_file.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "min_age_hours": 72,
                        "platform": "linux-x86_64",
                        "tools": {
                            "forgejo": {
                                "kind": "forgejo",
                                "version": "17.0.5",
                                "published_at": old_ts,
                                "url": "https://codeberg.org/forgejo/forgejo/releases/download/v17.0.5/forgejo-17.0.5-linux-amd64",
                                "sha256": good_sha,
                                "asset": "forgejo-17.0.5-linux-amd64",
                            },
                            "gh": {
                                "kind": "github",
                                "repo": "cli/cli",
                                "version": "2.100.0",
                                "published_at": old_ts,
                                "url": "https://github.com/cli/cli/releases/download/v2.100.0/gh_2.100.0_linux_amd64.tar.gz",
                                "sha256": good_sha,
                                "asset": "gh_2.100.0_linux_amd64.tar.gz",
                                "binaries": {"gh": "gh_*/bin/gh"},
                            },
                        },
                    }
                ),
                encoding="utf-8",
            )
            summary_file = tmp_path / f"summary-{status}.md"
            monkeypatch.setenv("GITHUB_ACTIONS", "true")
            monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary_file))
            with (
                mock.patch.object(
                    provisions,
                    "FORGEJO_RELEASES",
                    f"http://127.0.0.1:{port}/codeberg/releases?draft=false",
                ),
                mock.patch.object(
                    provisions, "GITHUB_API", f"http://127.0.0.1:{port}/github/{{}}"
                ),
                mock.patch.object(provisions.time, "sleep"),
                mock.patch.object(bmp.time, "sleep"),
            ):
                rc = bmp.main(
                    [
                        "--pins",
                        str(pins_file),
                        "--only",
                        "forgejo,gh",
                        "--now",
                        now.isoformat().replace("+00:00", "Z"),
                    ]
                )
            captured = capsys.readouterr()
            report = json.loads(captured.out)
            assert rc == 0
            assert hits["codeberg"] == bmp.SITE_RETRY_ATTEMPTS
            assert hits["github"] == 1
            assert report["errors"] == []
            assert len(report["warnings"]) == 1
            assert report["warnings"][0]["tool"] == "forgejo"
            assert "::warning title=Pin bump warning (forgejo)::" in captured.err
            assert "### Warnings" in summary_file.read_text(encoding="utf-8")
            saved = json.loads(pins_file.read_text(encoding="utf-8"))
            assert saved["tools"]["forgejo"]["version"] == "17.0.5"
            assert saved["tools"]["forgejo"]["sha256"] == good_sha
            assert saved["tools"]["gh"]["version"] == "2.101.0"
        finally:
            srv.shutdown()
            srv.server_close()


def test_transient_403_recovers_within_retry_limit(tmp_path: Path) -> None:
    now = dt.datetime(2026, 12, 31, 12, 0, 0, tzinfo=UTC)
    old_ts = (now - dt.timedelta(hours=100)).isoformat().replace("+00:00", "Z")
    good_sha = "a" * 64
    new_sha = "d" * 64
    pins_file = tmp_path / "pins.json"
    pins_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "min_age_hours": 72,
                "platform": "linux-x86_64",
                "tools": {
                    "gh": {
                        "kind": "github",
                        "repo": "cli/cli",
                        "version": "2.100.0",
                        "published_at": old_ts,
                        "url": "https://github.com/cli/cli/releases/download/v2.100.0/gh_2.100.0_linux_amd64.tar.gz",
                        "sha256": good_sha,
                        "asset": "gh_2.100.0_linux_amd64.tar.gz",
                        "binaries": {"gh": "gh_*/bin/gh"},
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    attempts = 0

    def fake_fetch(url: str, what: str) -> bytes:
        nonlocal attempts
        attempts += 1
        if attempts < 2:
            raise provisions.SourceFetchError("HTTP 403", url=url, status=403, attempts=1)
        return json.dumps(
            [
                {
                    "tag_name": "v2.101.0",
                    "draft": False,
                    "prerelease": False,
                    "published_at": old_ts,
                    "assets": [
                        {
                            "name": "gh_2.101.0_linux_amd64.tar.gz",
                            "browser_download_url": "https://github.com/cli/cli/releases/download/v2.101.0/gh_2.101.0_linux_amd64.tar.gz",
                            "digest": f"sha256:{new_sha}",
                            "updated_at": old_ts,
                        }
                    ],
                }
            ]
        ).encode()

    with (
        mock.patch.object(provisions, "fetch", side_effect=fake_fetch),
        mock.patch.object(bmp.time, "sleep") as sleep_mock,
    ):
        report = bmp.bump_pins(pins_file, now=now, only=["gh"], min_age_hours=72.0)

    assert attempts == 2
    assert sleep_mock.call_count == 1
    assert report["errors"] == []
    assert report["warnings"] == []
    assert report["changed"] == [{"tool": "gh", "from": "2.100.0", "to": "2.101.0"}]


def test_blocking_failures_and_missing_prior_pin_stay_errors(tmp_path: Path) -> None:
    now = dt.datetime(2026, 12, 31, 12, 0, 0, tzinfo=UTC)
    old_ts = (now - dt.timedelta(hours=100)).isoformat().replace("+00:00", "Z")
    good_sha = "a" * 64
    pins_file = tmp_path / "pins.json"
    pins_file.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "min_age_hours": 72,
                "platform": "linux-x86_64",
                "tools": {
                    "forgejo": {
                        "kind": "forgejo",
                        "version": "17.0.5",
                        "published_at": old_ts,
                        "url": "https://codeberg.org/forgejo/forgejo/releases/download/v17.0.5/forgejo-17.0.5-linux-amd64",
                        "sha256": good_sha,
                        "asset": "forgejo-17.0.5-linux-amd64",
                    },
                    "gh": {
                        "kind": "github",
                        "repo": "cli/cli",
                        "version": "2.100.0",
                        "published_at": old_ts,
                        "url": "https://github.com/cli/cli/releases/download/v2.100.0/gh_2.100.0_linux_amd64.tar.gz",
                        "sha256": good_sha,
                        "asset": "gh_2.100.0_linux_amd64.tar.gz",
                        "binaries": {"gh": "gh_*/bin/gh"},
                    },
                },
            }
        ),
        encoding="utf-8",
    )

    def fake_fetch(url: str, what: str) -> bytes:
        if "codeberg" in url:
            raise provisions.SourceFetchError("HTTP 404", url=url, status=404, attempts=1)
        if "cli/cli" in url:
            raise ValueError("checksum mismatch for gh")
        raise provisions.SourceFetchError("HTTP 504", url=url, status=504, attempts=3)

    with (
        mock.patch.object(provisions, "fetch", side_effect=fake_fetch),
        mock.patch.object(bmp.time, "sleep"),
    ):
        rc = bmp.main(
            [
                "--pins",
                str(pins_file),
                "--only",
                "forgejo,gh,rex",
                "--now",
                now.isoformat().replace("+00:00", "Z"),
            ]
        )

    assert rc == 1


def test_rustup_init_wraps_http_error_as_source_fetch_error() -> None:
    import io
    import urllib.error

    now = dt.datetime(2026, 12, 31, 12, 0, 0, tzinfo=UTC)
    http_err = urllib.error.HTTPError(
        "https://static.rust-lang.org/rustup/release-stable.toml",
        503,
        "Service Unavailable",
        {},
        io.BytesIO(b""),
    )
    with mock.patch.object(urllib.request, "urlopen", side_effect=http_err):
        with pytest.raises(provisions.SourceFetchError) as exc_info:
            bmp._resolve_rustup_init(now, "linux-x86_64", 72.0)

    assert exc_info.value.status == 503
