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

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import bump_nix_pins as bmp  # noqa: E402
import provisions  # noqa: E402

PINS_PATH = ROOT / "nix/pkgs/pins.json"
NPM_LOCKS_DIR = ROOT / "nix/pkgs/locks/npm"
OPENTUI_NIX = ROOT / "nix/pkgs/opentui-deps.nix"
UTC = dt.timezone.utc


def test_pins_manifest_covers_every_expected_tool() -> None:
    """Every tool in provisions.py plus Firstmate and extra Ansible package tools is pinned."""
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
            "PATH": "/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin",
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
    old_rev = "1" * 40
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
            return json.dumps({"status": "ahead"}).encode()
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
        if f"/compare/{retracted_rev}...main" in url:
            return json.dumps({"status": "diverged"}).encode()
        if f"/compare/{surviving_rev}...main" in url:
            return json.dumps({"status": "ahead"}).encode()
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


def test_firstmate_bump_rejects_candidate_when_patch_layer_conflicts(tmp_path: Path) -> None:
    """Firstmate pin stays at verified revision and errors when carried patches no longer apply."""
    import io
    import tarfile as tf_mod

    now = dt.datetime(2026, 12, 15, 12, 0, 0, tzinfo=UTC)
    old_ts = (now - dt.timedelta(hours=100)).isoformat().replace("+00:00", "Z")
    old_rev = "a" * 40
    new_rev = "b" * 40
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

    buf = io.BytesIO()
    with tf_mod.open(fileobj=buf, mode="w:gz") as tar:
        info = tf_mod.TarInfo("firstmate-broken/bin/fm-watch.sh")
        content = b"#!/usr/bin/env bash\n# conflicting upstream rewrite\n"
        info.size = len(content)
        tar.addfile(info, io.BytesIO(content))
    bad_archive = buf.getvalue()

    def fake_fetch(url: str, what: str) -> bytes:
        if "/activity?" in url:
            return json.dumps(
                [{"activity_type": "pr_merge", "after": new_rev, "timestamp": old_ts}]
            ).encode()
        if "/compare/" in url:
            return json.dumps({"status": "identical"}).encode()
        return bad_archive

    with mock.patch.object(provisions, "fetch", side_effect=fake_fetch):
        res = bmp.bump_pins(pins_file, now=now, only=["firstmate"], min_age_hours=72.0)

    assert res["changed"] == []
    assert len(res["errors"]) == 1
    assert "patch layer no longer applies" in res["errors"][0]["error"]
    saved = json.loads(pins_file.read_text(encoding="utf-8"))
    assert saved["tools"]["firstmate"]["rev"] == old_rev


def test_firstmate_bump_promotes_candidate_when_patch_layer_fits(tmp_path: Path) -> None:
    """Firstmate pin advances cleanly when scripts/firstmate-patch-layer.sh check passes."""
    import io
    import tarfile as tf_mod

    now = dt.datetime(2026, 12, 15, 12, 0, 0, tzinfo=UTC)
    old_ts = (now - dt.timedelta(hours=100)).isoformat().replace("+00:00", "Z")
    old_rev = "a" * 40
    new_rev = "d" * 40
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

    buf = io.BytesIO()
    with tf_mod.open(fileobj=buf, mode="w:gz") as tar:
        info = tf_mod.TarInfo("firstmate-clean/README.md")
        content = b"# Clean candidate where carried patches fit\n"
        info.size = len(content)
        tar.addfile(info, io.BytesIO(content))
    good_archive = buf.getvalue()

    def fake_fetch(url: str, what: str) -> bytes:
        if "/activity?" in url:
            return json.dumps(
                [{"activity_type": "pr_merge", "after": new_rev, "timestamp": old_ts}]
            ).encode()
        if "/compare/" in url:
            return json.dumps({"status": "identical"}).encode()
        return good_archive

    with mock.patch.object(provisions, "fetch", side_effect=fake_fetch):
        res = bmp.bump_pins(pins_file, now=now, only=["firstmate"], min_age_hours=72.0)

    assert res["errors"] == []
    assert res["changed"] == [{"tool": "firstmate", "from": old_rev[:12], "to": new_rev[:12]}]
    saved = json.loads(pins_file.read_text(encoding="utf-8"))
    assert saved["tools"]["firstmate"]["rev"] == new_rev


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
                return json.dumps({"status": "identical"}).encode()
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
    """Intent (SCR-1063 part 5): ratchet pin update promotes a newer release >=72h old for both Linux CPU types and skips younger ones."""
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
