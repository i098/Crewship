"""Tests and property checks for scripts/bump_nix_pins.py and nix/pkgs/pins.json."""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import random
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import bump_nix_pins as bmp  # noqa: E402
import provisions  # noqa: E402

PINS_PATH = ROOT / "nix/pkgs/pins.json"
UTC = dt.timezone.utc


def test_pins_manifest_covers_every_expected_tool() -> None:
    """Every tool in provisions.py plus extra Ansible package tools is pinned with a valid SHA-256."""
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
        assert bmp.is_valid_sha256(entry.get("sha256")), f"{name} has invalid sha256: {entry.get('sha256')!r}"
        if name == "forgejo":
            assert entry["key_fingerprint"] == bmp.FORGEJO_KEY_FINGERPRINT
            assert bmp.is_valid_sha256(entry.get("signature_sha256"))
            assert entry.get("signature_url", "").startswith("https://")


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

    # Use a short /tmp path so gpg-agent's UNIX domain socket never exceeds sun_path limits.
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="cs-gpg-") as tmp:
        tmp_path = Path(tmp)
        gnupg_home = tmp_path / "gnupg"
        gnupg_home.mkdir(mode=0o700)
        env = {"GNUPGHOME": str(gnupg_home), "PATH": "/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin"}
        batch = (
            "%no-protection\n"
            "Key-Type: eddsa\n"
            "Key-Curve: ed25519\n"
            "Name-Real: Test Forgejo Key\n"
            "Name-Email: test@example.invalid\n"
            "%commit\n"
        )
        subprocess.run(["gpg", "--batch", "--gen-key"], input=batch, text=True, env=env, check=True, capture_output=True)
        fpr_out = subprocess.run(
            ["gpg", "--with-colons", "--list-keys"], text=True, env=env, check=True, capture_output=True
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

        # Matching key + unmodified binary passes.
        bmp.verify_forgejo_signature(payload, sig, key_path=pub_asc, expected_fingerprint=fpr)

        # Wrong expected fingerprint fails even though signature is valid for pub_asc.
        with pytest.raises(ValueError, match="signature verification failed"):
            bmp.verify_forgejo_signature(
                payload, sig, key_path=pub_asc, expected_fingerprint=bmp.FORGEJO_KEY_FINGERPRINT
            )

        # Tampered binary fails.
        tampered = tmp_path / "forgejo-tampered"
        tampered.write_bytes(b"fake-forgejo-binary-tampered")
        with pytest.raises(ValueError, match="signature verification failed"):
            bmp.verify_forgejo_signature(tampered, sig, key_path=pub_asc, expected_fingerprint=fpr)


def test_property_age_and_checksum_gate() -> None:
    """Formal-verification property test (seed=crewship-pins-v1, 500 cases).

    Rule: The pin bumper never promotes a release that is younger than 72 hours
    (3 days), lacks a valid 64-hex SHA-256 publisher checksum, or (for Node)
    falls below the security minimum version.
    """
    rng = random.Random("crewship-pins-v1")
    now = dt.datetime(2026, 12, 15, 12, 0, 0, tzinfo=UTC)

    for _ in range(500):
        # 1. GitHub release age + draft/prerelease gate
        releases = []
        expected_eligible = []
        for idx in range(rng.randint(1, 8)):
            age_secs = rng.choice([0, 3600, 72 * 3600 - 1, 72 * 3600, 72 * 3600 + 1, rng.randint(-3600, 200 * 3600)])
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

        chosen = bmp.select_eligible_github_release(releases, now, prerelease=False, min_age_hours=72.0)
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

        # 2. Node security minimum + age gate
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

        # 3. SHA-256 format gate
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
