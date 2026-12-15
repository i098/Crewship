#!/usr/bin/env python3
"""Update pinned Nix package releases in nix/pkgs/pins.json.

Only promotes a release once it is at least 72 hours (3 days) old, matching the
supply-chain cooldown policy, and after verifying the publisher's checksum (and
for Forgejo, its OpenPGP release signature against the pinned release key).
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import provisions  # noqa: E402

DEFAULT_PINS_PATH = ROOT / "nix/pkgs/pins.json"
DEFAULT_FORGEJO_KEY = ROOT / "nix/pkgs/keys/forgejo-release-key.asc"
FORGEJO_KEY_FINGERPRINT = "EB114F5E6C0DC2BCDD183550A4B61A2DC5923710"
DEFAULT_MIN_AGE_HOURS = 72.0
DEFAULT_PLATFORM = "linux-x86_64"
BLAZE_PINNED_TAG = "v0.20261105.4"

# Extra npm packages beyond provisions.NPM_LATEST that Ansible installs at run time.
EXTRA_NPM_PACKAGES = {
    "spectrum-ts": "spectrum-ts",
    "tz-lookup": "tz-lookup",
}

# Git repositories pinned by commit or tag SHA rather than release assets.
GIT_SOURCES = {
    "kun": ("kunchenguid/kun", "branch", "main"),
    "sgrep": ("context-dot-dev/sgrep", "branch", "main"),
    "vphone-linux": ("YahiaAngelo/vphone-linux", "tag", None),
}

SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
SEMVER_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")


def parse_iso8601(raw: str) -> dt.datetime:
    """Parse an ISO-8601 timestamp or YYYY-MM-DD date as UTC.

    Date-only strings (such as nodejs.org index.json dates) are treated as end
    of that UTC day (23:59:59Z) so a release is never treated as older than it
    actually is.
    """
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError(f"missing or empty timestamp: {raw!r}")
    text = raw.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        parsed = dt.datetime.strptime(text, "%Y-%m-%d").replace(
            hour=23, minute=59, second=59, tzinfo=dt.timezone.utc
        )
        return parsed
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = dt.datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def is_release_mature(
    published_at: dt.datetime,
    now: dt.datetime,
    min_age_hours: float = DEFAULT_MIN_AGE_HOURS,
) -> bool:
    """Return True iff published_at is at least min_age_hours before now."""
    if min_age_hours < 0:
        raise ValueError("min_age_hours must be non-negative")
    pub_utc = published_at.astimezone(dt.timezone.utc)
    now_utc = now.astimezone(dt.timezone.utc)
    return (now_utc - pub_utc) >= dt.timedelta(hours=min_age_hours)


def is_valid_sha256(value: Any) -> bool:
    return isinstance(value, str) and bool(SHA256_RE.fullmatch(value))


def _semver_key(version: str) -> tuple[int, int, int] | None:
    m = SEMVER_RE.fullmatch(version.strip())
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def select_eligible_github_release(
    releases: list[dict[str, Any]],
    now: dt.datetime,
    *,
    prerelease: bool,
    min_age_hours: float = DEFAULT_MIN_AGE_HOURS,
) -> dict[str, Any] | None:
    """Choose the newest non-draft GitHub release that satisfies the age gate."""
    eligible: list[tuple[dt.datetime, dict[str, Any]]] = []
    for rel in releases:
        if rel.get("draft"):
            continue
        if not prerelease and rel.get("prerelease"):
            continue
        ts_raw = rel.get("published_at") or rel.get("created_at")
        if not ts_raw:
            continue
        try:
            pub = parse_iso8601(ts_raw)
        except ValueError:
            continue
        if is_release_mature(pub, now, min_age_hours):
            eligible.append((pub, rel))
    if not eligible:
        return None
    eligible.sort(key=lambda item: item[0], reverse=True)
    return eligible[0][1]


def select_eligible_node_release(
    releases: list[dict[str, Any]],
    now: dt.datetime,
    *,
    min_age_hours: float = DEFAULT_MIN_AGE_HOURS,
) -> dict[str, Any] | None:
    """Choose the highest stable Node release that passes security minimums and age gate."""
    eligible: list[tuple[tuple[int, int, int], dict[str, Any]]] = []
    for rel in releases:
        ver = rel.get("version", "")
        key = _semver_key(ver)
        if key is None:
            continue
        try:
            provisions.require_secure_node(ver)
            pub = parse_iso8601(rel.get("date", ""))
        except ValueError:
            continue
        if is_release_mature(pub, now, min_age_hours):
            eligible.append((key, rel))
    if not eligible:
        return None
    eligible.sort(key=lambda item: item[0], reverse=True)
    return eligible[0][1]


def select_eligible_npm_version(
    metadata: dict[str, Any],
    now: dt.datetime,
    *,
    min_age_hours: float = DEFAULT_MIN_AGE_HOURS,
) -> tuple[str, dict[str, Any], dt.datetime] | None:
    """Choose the highest stable npm version meeting the age gate with dist metadata."""
    times = metadata.get("time") or {}
    versions = metadata.get("versions") or {}
    eligible: list[tuple[tuple[int, int, int], str, dict[str, Any], dt.datetime]] = []
    for ver, info in versions.items():
        key = _semver_key(ver)
        if key is None:
            continue
        ts_raw = times.get(ver)
        if not ts_raw:
            continue
        try:
            pub = parse_iso8601(ts_raw)
        except ValueError:
            continue
        if not is_release_mature(pub, now, min_age_hours):
            continue
        dist = info.get("dist") or {}
        tarball = dist.get("tarball", "")
        integrity = dist.get("integrity", "")
        shasum = dist.get("shasum", "")
        if not tarball.startswith("https://"):
            continue
        if not (integrity.startswith(("sha512-", "sha256-")) or re.fullmatch(r"[0-9a-f]{40}", shasum)):
            continue
        eligible.append((key, ver, dist, pub))
    if not eligible:
        return None
    eligible.sort(key=lambda item: item[0], reverse=True)
    _, ver, dist, pub = eligible[0]
    return ver, dist, pub


def verify_sri_and_sha256(data: bytes, integrity: str = "", shasum: str = "") -> str:
    """Verify npm dist integrity/shasum and return the lowercase 64-hex SHA-256."""
    if integrity:
        if integrity.startswith("sha512-"):
            expected = integrity.removeprefix("sha512-")
            actual = base64.b64encode(hashlib.sha512(data).digest()).decode("ascii")
            if actual != expected:
                raise ValueError(f"sha512 integrity mismatch: expected {expected}, got {actual}")
        elif integrity.startswith("sha256-"):
            expected = integrity.removeprefix("sha256-")
            actual = base64.b64encode(hashlib.sha256(data).digest()).decode("ascii")
            if actual != expected:
                raise ValueError(f"sha256 integrity mismatch: expected {expected}, got {actual}")
        else:
            raise ValueError(f"unsupported integrity algorithm: {integrity!r}")
    elif shasum:
        actual_sha1 = hashlib.sha1(data).hexdigest()
        if actual_sha1 != shasum:
            raise ValueError(f"shasum mismatch: expected {shasum}, got {actual_sha1}")
    else:
        raise ValueError("neither integrity nor shasum provided for npm tarball")
    return hashlib.sha256(data).hexdigest()


def verify_forgejo_signature(
    binary_path: Path,
    sig_path: Path,
    key_path: Path = DEFAULT_FORGEJO_KEY,
    expected_fingerprint: str = FORGEJO_KEY_FINGERPRINT,
) -> None:
    """Verify a Forgejo binary against its detached .asc signature and pinned release key."""
    if not key_path.is_file():
        raise ValueError(f"Forgejo release key not found at {key_path}")
    gpg = shutil.which("gpg")
    gpgv = shutil.which("gpgv")
    if not gpg or not gpgv:
        raise RuntimeError("gpg and gpgv are required to verify the Forgejo release signature")
    with tempfile.TemporaryDirectory(prefix="crewship-forgejo-gpg-") as tmp:
        tmp_path = Path(tmp)
        keyring = tmp_path / "release-key.gpg"
        env = {**os.environ, "GNUPGHOME": str(tmp_path)}
        dearmor = subprocess.run(
            [gpg, "--batch", "--dearmor", "--output", str(keyring), str(key_path)],
            env=env,
            capture_output=True,
            text=True,
        )
        if dearmor.returncode != 0:
            raise ValueError(f"failed to dearmor Forgejo release key: {dearmor.stderr.strip()}")
        check = subprocess.run(
            [gpgv, "--status-fd", "1", "--keyring", str(keyring), str(sig_path), str(binary_path)],
            env=env,
            capture_output=True,
            text=True,
        )
        pattern = re.compile(rf"^[^ ]+ VALIDSIG .* {re.escape(expected_fingerprint)}$", re.M)
        if check.returncode != 0 or not pattern.search(check.stdout):
            raise ValueError(
                f"Forgejo signature verification failed for {binary_path.name} "
                f"(expected primary fingerprint {expected_fingerprint}): {check.stderr.strip()}"
            )


def _fetch_json(url: str, what: str) -> Any:
    return json.loads(provisions.fetch(url, what))


def _resolve_github_tool(
    tool: str,
    now: dt.datetime,
    platform_key: str,
    min_age_hours: float,
    existing: dict[str, Any] | None,
    ignore_pin_lock: bool,
) -> dict[str, Any] | None:
    repo, prefix, pattern, binaries = provisions.GITHUB_LATEST[tool]
    prerelease = tool in provisions.PRERELEASE_CHANNEL
    api = provisions.GITHUB_API.format(repo)

    if tool == "blaze" and not ignore_pin_lock:
        release = _fetch_json(f"{api}/tags/{urllib.parse.quote(BLAZE_PINNED_TAG, safe='')}", tool)
    else:
        releases = _fetch_json(f"{api}?per_page=20", f"{tool} releases")
        release = select_eligible_github_release(
            releases, now, prerelease=prerelease, min_age_hours=min_age_hours
        )
        if release is None:
            return None

    version = release["tag_name"].removeprefix(prefix)
    published_at = release.get("published_at") or release.get("created_at") or ""
    name = pattern.format(v=version, key=platform_key, **provisions.ARCH[platform_key])
    asset = next((a for a in release.get("assets", []) if a["name"] == name), None)
    if not asset:
        if tool in provisions.OPTIONAL:
            return None
        raise ValueError(f"{tool} {version} has no asset {name}")

    checksum = (asset.get("digest") or "").removeprefix("sha256:")
    url = asset.get("browser_download_url", "")
    if tool in provisions.SHA256_FILE:
        sums = next((a for a in release.get("assets", []) if a["name"] == name + ".sha256"), None)
        if not sums and tool == "blaze":
            raise ValueError(f"{tool} {version} publishes no {name}.sha256")
        if sums:
            checksum = provisions.fetch(sums["browser_download_url"], f"{tool} sha256").decode().split()[0]
    if tool in provisions.CHECKSUMS_TXT:
        sums = next((a for a in release.get("assets", []) if a["name"] == "checksums.txt"), None)
        if not sums:
            raise ValueError(f"{tool} {version} publishes no checksums.txt")
        text = provisions.fetch(sums["browser_download_url"], f"{tool} checksums").decode()
        match = re.search(rf"^([0-9a-f]{{64}})  {re.escape(name)}$", text, re.M)
        checksum = match[1] if match else ""

    if not is_valid_sha256(checksum):
        raise ValueError(f"{tool} {version} publishes no valid SHA-256 for {name}")

    entry: dict[str, Any] = {
        "kind": "github",
        "repo": repo,
        "version": version,
        "published_at": published_at,
        "url": url,
        "sha256": checksum,
        "asset": name,
        "binaries": binaries,
    }
    if tool == "blaze" and not ignore_pin_lock:
        entry["pin_locked"] = True
    return entry


def _resolve_rex(now: dt.datetime, platform_key: str, min_age_hours: float) -> dict[str, Any] | None:
    release = _fetch_json("https://blob.superlogical.com/api/releases/rex/stable", "rex release")
    ts_raw = release.get("publishedAt") or release.get("createdAt")
    if not ts_raw or not is_release_mature(parse_iso8601(ts_raw), now, min_age_hours):
        return None
    name = f"rex-linux-{provisions.ARCH[platform_key]['go']}.tar.gz"
    asset = next((a for a in release.get("artifacts", []) if a["filename"] == name), None)
    if not asset:
        raise ValueError(f"rex {release['version']} publishes no {name}")
    checksum = asset.get("sha256") or ""
    if not is_valid_sha256(checksum):
        raise ValueError(f"rex {release['version']} publishes no valid SHA-256 for {name}")
    return {
        "kind": "rex",
        "version": release["version"],
        "published_at": ts_raw,
        "url": asset["downloadUrl"],
        "sha256": checksum,
        "asset": name,
        "binaries": {"rex": "rex"},
    }


def _resolve_node(now: dt.datetime, platform_key: str, min_age_hours: float) -> dict[str, Any] | None:
    releases = _fetch_json("https://nodejs.org/dist/index.json", "node releases")
    rel = select_eligible_node_release(releases, now, min_age_hours=min_age_hours)
    if rel is None:
        return None
    tag = rel["version"]
    name = f"node-{tag}-linux-{provisions.ARCH[platform_key]['node']}.tar.xz"
    sums = provisions.fetch(f"https://nodejs.org/dist/{tag}/SHASUMS256.txt", "node checksums").decode()
    match = re.search(rf"^([0-9a-f]{{64}})  {re.escape(name)}$", sums, re.M)
    checksum = match[1] if match else ""
    if not is_valid_sha256(checksum):
        raise ValueError(f"node {tag} publishes no valid SHA-256 for {name}")
    return {
        "kind": "node",
        "version": tag.removeprefix("v"),
        "published_at": rel["date"],
        "url": f"https://nodejs.org/dist/{tag}/{name}",
        "sha256": checksum,
        "asset": name,
        "binaries": {c: f"node-v*/bin/{c}" for c in ("node", "npm", "npx")},
    }


def _resolve_forgejo(
    now: dt.datetime,
    platform_key: str,
    min_age_hours: float,
    verify_gpg: bool,
) -> dict[str, Any] | None:
    releases = _fetch_json(provisions.FORGEJO_RELEASES + "&limit=15", "forgejo releases")
    eligible = []
    for rel in releases:
        if rel.get("draft") or rel.get("prerelease"):
            continue
        ts_raw = rel.get("published_at") or rel.get("created_at")
        if not ts_raw:
            continue
        pub = parse_iso8601(ts_raw)
        if is_release_mature(pub, now, min_age_hours):
            nums = tuple(int(n) for n in re.findall(r"\d+", rel["tag_name"]))
            eligible.append((nums, rel))
    if not eligible:
        return None
    eligible.sort(key=lambda item: item[0], reverse=True)
    release = eligible[0][1]
    version = release["tag_name"].removeprefix("v")
    name = f"forgejo-{version}-linux-{provisions.ARCH[platform_key]['go']}"
    urls = {a["name"]: a["browser_download_url"] for a in release.get("assets", [])}
    if name not in urls or (name + ".sha256") not in urls or (name + ".asc") not in urls:
        raise ValueError(f"forgejo {version} is missing binary, .sha256, or .asc asset")
    checksum = provisions.fetch(urls[name + ".sha256"], "forgejo checksum").decode().split()[0]
    if not is_valid_sha256(checksum):
        raise ValueError(f"forgejo {version} publishes no valid SHA-256")
    sig_bytes = provisions.fetch(urls[name + ".asc"], "forgejo signature")
    sig_sha256 = hashlib.sha256(sig_bytes).hexdigest()

    if verify_gpg:
        with tempfile.TemporaryDirectory(prefix="crewship-forgejo-verify-") as tmp:
            bin_path = Path(tmp) / name
            sig_path = Path(tmp) / (name + ".asc")
            sig_path.write_bytes(sig_bytes)
            provisions.download(urls[name], checksum, bin_path)
            verify_forgejo_signature(bin_path, sig_path)

    return {
        "kind": "forgejo",
        "version": version,
        "published_at": release.get("published_at") or release.get("created_at") or "",
        "url": urls[name],
        "sha256": checksum,
        "signature_url": urls[name + ".asc"],
        "signature_sha256": sig_sha256,
        "key_fingerprint": FORGEJO_KEY_FINGERPRINT,
        "asset": name,
        "binaries": {"forgejo": name},
    }


def _resolve_rustup_init(now: dt.datetime, platform_key: str, min_age_hours: float) -> dict[str, Any] | None:
    req = urllib.request.Request("https://static.rust-lang.org/rustup/release-stable.toml")
    with urllib.request.urlopen(req, timeout=60) as resp:
        last_mod = resp.headers.get("Last-Modified")
        toml = resp.read().decode()
    if last_mod:
        pub = dt.datetime.strptime(last_mod, "%a, %d %b %Y %H:%M:%S %Z").replace(tzinfo=dt.timezone.utc)
        if not is_release_mature(pub, now, min_age_hours):
            return None
        published_at = pub.isoformat().replace("+00:00", "Z")
    else:
        published_at = ""
    match = re.search(r"^version = '([0-9.]+)'$", toml, re.M)
    if not match:
        raise ValueError("cannot read rustup-init version")
    version = match[1]
    url = f"https://static.rust-lang.org/rustup/archive/{version}/{provisions.ARCH[platform_key]['gnu']}-unknown-linux-gnu/rustup-init"
    checksum = provisions.fetch(url + ".sha256", "rustup-init checksum").decode().split()[0]
    if not is_valid_sha256(checksum):
        raise ValueError(f"rustup-init {version} publishes no valid SHA-256")
    return {
        "kind": "rustup-init",
        "version": version,
        "published_at": published_at,
        "url": url,
        "sha256": checksum,
        "asset": "rustup-init",
        "binaries": {"rustup-init": "rustup-init"},
    }


def _resolve_npm_tool(
    tool: str,
    package: str,
    now: dt.datetime,
    min_age_hours: float,
    existing: dict[str, Any] | None,
) -> dict[str, Any] | None:
    metadata = _fetch_json(f"https://registry.npmjs.org/{package}", f"npm {package}")
    selected = select_eligible_npm_version(metadata, now, min_age_hours=min_age_hours)
    if selected is None:
        return None
    version, dist, pub = selected
    if existing and existing.get("version") == version and is_valid_sha256(existing.get("sha256")):
        return existing
    tarball_url = dist["tarball"]
    integrity = dist.get("integrity", "")
    shasum = dist.get("shasum", "")
    data = provisions.fetch(tarball_url, f"npm tarball {package}@{version}")
    sha256 = verify_sri_and_sha256(data, integrity=integrity, shasum=shasum)
    return {
        "kind": "npm",
        "package": package,
        "version": version,
        "published_at": pub.isoformat().replace("+00:00", "Z"),
        "url": tarball_url,
        "integrity": integrity,
        "sha256": sha256,
    }


def _resolve_git_source(
    tool: str,
    now: dt.datetime,
    min_age_hours: float,
    existing: dict[str, Any] | None,
) -> dict[str, Any] | None:
    repo, mode, ref = GIT_SOURCES[tool]
    if mode == "branch":
        commits = _fetch_json(
            f"https://api.github.com/repos/{repo}/commits?sha={ref}&per_page=20",
            f"{tool} commits",
        )
        chosen = None
        for c in commits:
            date_str = ((c.get("commit") or {}).get("committer") or {}).get("date")
            if not date_str:
                continue
            pub = parse_iso8601(date_str)
            if is_release_mature(pub, now, min_age_hours):
                chosen = (c["sha"], pub)
                break
        if chosen is None:
            return None
        rev, pub = chosen
        version = rev[:12]
    else:
        releases = _fetch_json(f"https://api.github.com/repos/{repo}/releases?per_page=20", f"{tool} releases")
        rel = select_eligible_github_release(releases, now, prerelease=False, min_age_hours=min_age_hours)
        if rel is None:
            return None
        rev = rel["tag_name"]
        pub = parse_iso8601(rel.get("published_at") or rel.get("created_at") or "")
        version = rev.removeprefix("v")

    if existing and existing.get("rev") == rev and is_valid_sha256(existing.get("sha256")):
        return existing
    tarball_url = f"https://github.com/{repo}/archive/{rev}.tar.gz"
    data = provisions.fetch(tarball_url, f"{tool} archive {rev}")
    sha256 = hashlib.sha256(data).hexdigest()
    return {
        "kind": "git",
        "repo": repo,
        "version": version,
        "rev": rev,
        "published_at": pub.isoformat().replace("+00:00", "Z"),
        "url": tarball_url,
        "sha256": sha256,
    }


def all_tool_names() -> list[str]:
    names = list(provisions.GITHUB_LATEST.keys())
    names += ["rex", "node", "forgejo", "rustup-init"]
    names += list(provisions.NPM_LATEST.keys())
    names += list(EXTRA_NPM_PACKAGES.keys())
    names += list(GIT_SOURCES.keys())
    return sorted(set(names))


def resolve_one(
    tool: str,
    now: dt.datetime,
    platform_key: str,
    min_age_hours: float,
    existing: dict[str, Any] | None,
    *,
    verify_gpg: bool,
    ignore_pin_lock: bool,
) -> dict[str, Any] | None:
    if tool in provisions.GITHUB_LATEST:
        return _resolve_github_tool(tool, now, platform_key, min_age_hours, existing, ignore_pin_lock)
    if tool == "rex":
        return _resolve_rex(now, platform_key, min_age_hours)
    if tool == "node":
        return _resolve_node(now, platform_key, min_age_hours)
    if tool == "forgejo":
        return _resolve_forgejo(now, platform_key, min_age_hours, verify_gpg=verify_gpg)
    if tool == "rustup-init":
        return _resolve_rustup_init(now, platform_key, min_age_hours)
    if tool in provisions.NPM_LATEST:
        return _resolve_npm_tool(tool, provisions.NPM_LATEST[tool], now, min_age_hours, existing)
    if tool in EXTRA_NPM_PACKAGES:
        return _resolve_npm_tool(tool, EXTRA_NPM_PACKAGES[tool], now, min_age_hours, existing)
    if tool in GIT_SOURCES:
        return _resolve_git_source(tool, now, min_age_hours, existing)
    raise ValueError(f"unknown pinned tool: {tool}")


def bump_pins(
    pins_path: Path,
    *,
    now: dt.datetime,
    min_age_hours: float = DEFAULT_MIN_AGE_HOURS,
    only: list[str] | None = None,
    platform_key: str = DEFAULT_PLATFORM,
    dry_run: bool = False,
    verify_gpg: bool = True,
    ignore_pin_lock: bool = False,
) -> dict[str, Any]:
    if pins_path.is_file():
        doc = json.loads(pins_path.read_text(encoding="utf-8"))
    else:
        doc = {"schema_version": 1, "min_age_hours": int(min_age_hours), "platform": platform_key, "tools": {}}

    tools_map: dict[str, Any] = dict(doc.get("tools") or {})
    targets = only if only else all_tool_names()
    changed: list[dict[str, str]] = []
    unchanged: list[str] = []
    skipped: list[dict[str, str]] = []

    def _worker(name: str) -> tuple[str, dict[str, Any] | None, str | None]:
        try:
            res = resolve_one(
                name,
                now,
                platform_key,
                min_age_hours,
                tools_map.get(name),
                verify_gpg=verify_gpg,
                ignore_pin_lock=ignore_pin_lock,
            )
            return name, res, None
        except Exception as exc:  # noqa: BLE001
            return name, None, str(exc)

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(_worker, targets))

    for name, resolved, err in results:
        if err is not None:
            skipped.append({"tool": name, "reason": err})
            print(f"bump_nix_pins: skipped {name}: {err}", file=sys.stderr)
            continue
        if resolved is None:
            skipped.append({"tool": name, "reason": f"no release >= {min_age_hours:g}h old"})
            continue
        prev = tools_map.get(name)
        if prev == resolved:
            unchanged.append(name)
        else:
            changed.append(
                {
                    "tool": name,
                    "from": (prev or {}).get("version", "<new>"),
                    "to": resolved["version"],
                }
            )
            tools_map[name] = resolved

    new_doc = {
        "schema_version": 1,
        "min_age_hours": int(min_age_hours),
        "platform": platform_key,
        "tools": dict(sorted(tools_map.items())),
    }
    if changed and not dry_run:
        pins_path.parent.mkdir(parents=True, exist_ok=True)
        pins_path.write_text(json.dumps(new_doc, indent=2, sort_keys=False) + "\n", encoding="utf-8")
        # Refresh vendored Cargo.lock snapshots when Rust source pins move.
        locks_dir = pins_path.parent / "locks"
        for item in changed:
            if item["tool"] in ("voxl", "sgrep"):
                entry = tools_map[item["tool"]]
                with tempfile.NamedTemporaryFile(suffix=".tar.gz") as tmp_arc:
                    provisions.download(entry["url"], entry["sha256"], Path(tmp_arc.name))
                    with tarfile.open(tmp_arc.name) as tf:
                        member = next(
                            (m for m in tf.getmembers() if m.name.endswith("/Cargo.lock")), None
                        )
                        if member is not None:
                            locks_dir.mkdir(parents=True, exist_ok=True)
                            (locks_dir / f"{item['tool']}.Cargo.lock").write_bytes(
                                tf.extractfile(member).read()
                            )

    return {"changed": changed, "unchanged": sorted(unchanged), "skipped": skipped}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pins", type=Path, default=DEFAULT_PINS_PATH)
    parser.add_argument("--min-age-hours", type=float, default=DEFAULT_MIN_AGE_HOURS)
    parser.add_argument("--only", help="Comma-separated subset of tool names")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--skip-gpg", action="store_true", help="Skip local gpgv check for Forgejo (testing only)")
    parser.add_argument("--ignore-pin-lock", action="store_true")
    parser.add_argument("--now", help="Override current UTC time (ISO-8601) for deterministic runs")
    args = parser.parse_args(argv)

    now = parse_iso8601(args.now) if args.now else dt.datetime.now(dt.timezone.utc)
    only = [t.strip() for t in args.only.split(",") if t.strip()] if args.only else None
    report = bump_pins(
        args.pins,
        now=now,
        min_age_hours=args.min_age_hours,
        only=only,
        dry_run=args.dry_run,
        verify_gpg=not args.skip_gpg,
        ignore_pin_lock=args.ignore_pin_lock,
    )
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
