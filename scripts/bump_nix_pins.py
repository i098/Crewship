#!/usr/bin/env python3
"""Update pinned Nix package releases in nix/pkgs/pins.json.

Only promotes a release once it is at least 72 hours (3 days) old, matching the
supply-chain cooldown policy, and after verifying the publisher's checksum (and
for Forgejo, its OpenPGP release signature against the refreshed release key).
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import http.client
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import tomllib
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
FORGEJO_KEY_URL = f"https://keys.openpgp.org/vks/v1/by-fingerprint/{FORGEJO_KEY_FINGERPRINT}"
TSLP_REPO = "xberg-io/tree-sitter-language-pack"
DEFAULT_MIN_AGE_HOURS = 72.0
DEFAULT_PLATFORM = "linux-x86_64"
TRANSIENT_HTTP_STATUSES = frozenset({403, 408, 429, 500, 502, 503, 504})
SITE_RETRY_ATTEMPTS = 3
SITE_RETRY_BACKOFF_SECONDS = 2.0
BLAZE_PINNED_TAG = "v0.20261105.4"
BLAZE_OFFLINE_REPO = "indexable-inc/blaze"
BLAZE_OFFLINE_ASSET = "blaze-v{v}-x86_64-unknown-linux-gnu.tar.gz"
# Tools bumped only by their own workflow lane (--only), each in a pull request of its own:
# a new Blaze release can change its archive layout, and a failing build there must not hold
# back the other pins.
OWN_LANE = {"blaze-offline"}

# Extra GitHub release binaries beyond provisions.GITHUB_LATEST (Nix-only pins).
EXTRA_GITHUB_TOOLS = {
    "ratchet": (
        "itsthecsguy/ratchet",
        "v",
        "ratchet-v{v}-{gnu}-unknown-linux-gnu.tar.gz",
        {"ratchet": "ratchet-v*/ratchet"},
    ),
}

# Extra npm packages beyond provisions.NPM_LATEST that Nix packages install.
EXTRA_NPM_PACKAGES = {
    "spectrum-ts": "spectrum-ts",
    "tz-lookup": "tz-lookup",
}

EXTRA_NPM_TOOLS = {
    "tla-ts": "tla-ts",
}

# Git repositories pinned by commit or tag SHA rather than release assets.
GIT_SOURCES = {
    "firstmate": ("kunchenguid/firstmate", "branch", "main"),
    "kun": ("kunchenguid/kun", "branch", "main"),
    "optmem": ("VictorTaelin/OptMem", "branch", "main"),
    "security-audit": ("cloudflare/security-audit-skill", "branch", "main"),
    "sgrep": ("context-dot-dev/sgrep", "branch", "main"),
    "vision": ("kunchenguid/vision", "branch", "main"),
    "vphone-linux": ("YahiaAngelo/vphone-linux", "tag", None),
}

SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
SEMVER_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")
MAX_SEMVER_KEY = (999_999_999, 999_999_999, 999_999_999)
MIN_SEMVER_KEY = (-1, -1, -1)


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
        return dt.datetime.strptime(text, "%Y-%m-%d").replace(
            hour=23, minute=59, second=59, tzinfo=dt.timezone.utc
        )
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


def _effective_github_timestamp(
    release: dict[str, Any], asset: dict[str, Any] | None = None
) -> dt.datetime:
    """Return the latest of release published_at/created_at and asset updated_at.

    Checking asset.updated_at prevents an asset replaced inside an older release
    from bypassing the 3-day cooldown.
    """
    ts_raw = release.get("published_at") or release.get("created_at")
    if not ts_raw:
        raise ValueError(f"release {release.get('tag_name')!r} has no publication timestamp")
    effective = parse_iso8601(ts_raw)
    if asset and asset.get("updated_at"):
        asset_ts = parse_iso8601(asset["updated_at"])
        if asset_ts > effective:
            effective = asset_ts
    return effective


def select_eligible_github_release(
    releases: list[dict[str, Any]],
    now: dt.datetime,
    *,
    prerelease: bool,
    min_age_hours: float = DEFAULT_MIN_AGE_HOURS,
    asset_name_fn: Any = None,
) -> dict[str, Any] | None:
    """Choose the newest non-draft GitHub release that satisfies the age gate."""
    eligible: list[tuple[dt.datetime, dict[str, Any]]] = []
    for rel in releases:
        if rel.get("draft"):
            continue
        if not prerelease and rel.get("prerelease"):
            continue
        asset = None
        if asset_name_fn is not None:
            wanted = asset_name_fn(rel)
            asset = next((a for a in rel.get("assets", []) if a.get("name") == wanted), None)
        try:
            pub = _effective_github_timestamp(rel, asset)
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
    current_version: str | None = None,
) -> tuple[str, dict[str, Any], dt.datetime] | None:
    """Choose the highest stable npm version meeting the age gate and pin floor."""
    times = metadata.get("time") or {}
    versions = metadata.get("versions") or {}
    current_key = next(
        filter(None, (_semver_key(current_version) if current_version else MIN_SEMVER_KEY, MAX_SEMVER_KEY))
    )
    eligible: list[tuple[tuple[int, int, int], str, dict[str, Any], dt.datetime]] = []
    for ver, info in versions.items():
        key = _semver_key(ver)
        if key is None or (current_key is not None and key < current_key):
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
        if not (
            integrity.startswith(("sha512-", "sha256-")) or re.fullmatch(r"[0-9a-f]{40}", shasum)
        ):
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


def refresh_forgejo_release_key(
    key_path: Path = DEFAULT_FORGEJO_KEY,
    expected_fingerprint: str = FORGEJO_KEY_FINGERPRINT,
) -> bool:
    """Refresh the vendored Forgejo release key from keys.openpgp.org by full fingerprint.

    Keeps the vendored key current across signing subkey rotations while refusing
    any key whose primary fingerprint does not match expected_fingerprint.
    """
    key_bytes = provisions.fetch(FORGEJO_KEY_URL, "Forgejo release key")
    gpg = shutil.which("gpg")
    if not gpg:
        raise RuntimeError("gpg is required to verify refreshed Forgejo release key")
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="cs-fkey-") as tmp:
        tmp_key = Path(tmp) / "key.asc"
        tmp_key.write_bytes(key_bytes)
        show = subprocess.run(
            [gpg, "--batch", "--show-keys", "--with-colons", str(tmp_key)],
            env={**os.environ, "GNUPGHOME": tmp},
            capture_output=True,
            text=True,
        )
        if show.returncode != 0:
            raise ValueError(f"refreshed Forgejo key is unreadable: {show.stderr.strip()}")
        primary_fprs = [
            line.split(":")[9] for line in show.stdout.splitlines() if line.startswith("fpr:")
        ]
        if not primary_fprs or primary_fprs[0] != expected_fingerprint:
            raise ValueError(
                f"refreshed Forgejo key fingerprint mismatch: expected {expected_fingerprint}, got {primary_fprs[:1]}"
            )
    if key_path.is_file() and key_path.read_bytes() == key_bytes:
        return False
    key_path.parent.mkdir(parents=True, exist_ok=True)
    key_path.write_bytes(key_bytes)
    return True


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
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="cs-fgpg-") as tmp:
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


def _github_publisher_sha256(
    tool: str, release: dict[str, Any], asset: dict[str, Any], name: str, version: str
) -> str:
    """Return the publisher's SHA-256 for a release asset: a .sha256 file, checksums.txt, or the asset digest."""
    assets = release.get("assets", [])
    checksum = (asset.get("digest") or "").removeprefix("sha256:")
    if tool in provisions.SHA256_FILE:
        sums = next((a for a in assets if a["name"] == name + ".sha256"), None)
        if not sums and tool == "blaze":
            raise ValueError(f"{tool} {version} publishes no {name}.sha256")
        if sums:
            checksum = (
                provisions.fetch(sums["browser_download_url"], f"{tool} sha256").decode().split()[0]
            )
    if tool in provisions.CHECKSUMS_TXT:
        sums = next((a for a in assets if a["name"] == "checksums.txt"), None)
        if not sums:
            raise ValueError(f"{tool} {version} publishes no checksums.txt")
        text = provisions.fetch(sums["browser_download_url"], f"{tool} checksums").decode()
        match = re.search(rf"^([0-9a-f]{{64}})  {re.escape(name)}$", text, re.M)
        checksum = match[1] if match else ""
    if not is_valid_sha256(checksum):
        raise ValueError(f"{tool} {version} publishes no valid SHA-256 for {name}")
    return checksum


def _resolve_github_tool(
    tool: str,
    now: dt.datetime,
    platform_key: str,
    min_age_hours: float,
    existing: dict[str, Any] | None,
    ignore_pin_lock: bool,
) -> dict[str, Any] | None:
    repo, prefix, pattern, binaries = (
        provisions.GITHUB_LATEST[tool]
        if tool in provisions.GITHUB_LATEST
        else EXTRA_GITHUB_TOOLS[tool]
    )
    pin_locked = tool == "blaze" and not ignore_pin_lock
    api = provisions.GITHUB_API.format(repo)

    def _asset_name(rel: dict[str, Any]) -> str:
        ver = rel["tag_name"].removeprefix(prefix)
        return pattern.format(v=ver, key=platform_key, **provisions.ARCH[platform_key])

    if pin_locked:
        release = _fetch_json(f"{api}/tags/{urllib.parse.quote(BLAZE_PINNED_TAG, safe='')}", tool)
    else:
        release = select_eligible_github_release(
            _fetch_json(f"{api}?per_page=20", f"{tool} releases"),
            now,
            prerelease=tool in provisions.PRERELEASE_CHANNEL,
            min_age_hours=min_age_hours,
            asset_name_fn=_asset_name,
        )
        if release is None:
            return None

    version = release["tag_name"].removeprefix(prefix)
    name = _asset_name(release)
    asset = next((a for a in release.get("assets", []) if a["name"] == name), None)
    if not asset:
        if tool in provisions.OPTIONAL:
            return None
        raise ValueError(f"{tool} {version} has no asset {name}")

    effective_pub = _effective_github_timestamp(release, asset)
    if not pin_locked and not is_release_mature(effective_pub, now, min_age_hours):
        return None

    entry: dict[str, Any] = {
        "kind": "github",
        "repo": repo,
        "version": version,
        "published_at": effective_pub.isoformat().replace("+00:00", "Z"),
        "url": asset.get("browser_download_url", ""),
        "sha256": _github_publisher_sha256(tool, release, asset, name, version),
        "asset": name,
        "binaries": binaries,
    }
    if pin_locked:
        entry["pin_locked"] = True
    return entry


def _resolve_blaze_offline(
    now: dt.datetime,
    min_age_hours: float,
    *,
    ignore_pin_lock: bool = False,
) -> dict[str, Any] | None:
    pin_locked = not ignore_pin_lock
    api = provisions.GITHUB_API.format(BLAZE_OFFLINE_REPO)

    def _asset_name(rel: dict[str, Any]) -> str:
        return BLAZE_OFFLINE_ASSET.format(v=rel["tag_name"].removeprefix("v"))

    if pin_locked:
        release = _fetch_json(
            f"{api}/tags/{urllib.parse.quote(BLAZE_PINNED_TAG, safe='')}",
            "blaze-offline",
        )
    else:
        releases = _fetch_json(f"{api}?per_page=30", "blaze releases")
        with_archive = [
            rel
            for rel in releases
            if any(a.get("name") == _asset_name(rel) for a in rel.get("assets", []))
        ]
        release = select_eligible_github_release(
            with_archive,
            now,
            prerelease=True,
            min_age_hours=min_age_hours,
            asset_name_fn=_asset_name,
        )
        if release is None:
            return None
    version = release["tag_name"].removeprefix("v")
    name = _asset_name(release)
    assets = {a["name"]: a for a in release.get("assets", [])}
    asset = assets.get(name)
    if not asset:
        raise ValueError(f"blaze-offline {version} has no asset {name}")
    sums = assets.get("SHA256SUMS")
    if not sums:
        raise ValueError(f"blaze-offline {version} publishes no SHA256SUMS")
    text = provisions.fetch(sums["browser_download_url"], "blaze-offline SHA256SUMS").decode()
    match = re.search(rf"^([0-9a-f]{{64}})  {re.escape(name)}$", text, re.M)
    checksum = match[1] if match else ""
    digest = (asset.get("digest") or "").removeprefix("sha256:")
    if not is_valid_sha256(checksum) or (digest and digest != checksum):
        raise ValueError(
            f"blaze-offline {version}: SHA256SUMS line {checksum!r} does not match "
            f"GitHub digest {digest!r} for {name}"
        )
    entry: dict[str, Any] = {
        "kind": "github",
        "repo": BLAZE_OFFLINE_REPO,
        "version": version,
        "published_at": _effective_github_timestamp(release, asset)
        .isoformat()
        .replace("+00:00", "Z"),
        "url": asset["browser_download_url"],
        "sha256": checksum,
        "asset": name,
    }
    library = next(
        (a for n, a in assets.items() if n.startswith("library-") and n.endswith(".tar.xz")), None
    )
    if library:
        lib_sha = (library.get("digest") or "").removeprefix("sha256:")
        if not is_valid_sha256(lib_sha):
            raise ValueError(f"blaze-offline {version} has no SHA-256 for {library['name']}")
        entry["library"] = {
            "url": library["browser_download_url"],
            "sha256": lib_sha,
            "asset": library["name"],
        }
    if pin_locked:
        entry["pin_locked"] = True
    return entry


def _resolve_rex(
    now: dt.datetime, platform_key: str, min_age_hours: float
) -> dict[str, Any] | None:
    release = _fetch_json("https://blob.superlogical.com/api/releases/rex/stable", "rex release")
    ts_raw = release.get("publishedAt") or release.get("createdAt")
    if not ts_raw:
        raise ValueError("rex release has no publication timestamp")
    if not is_release_mature(parse_iso8601(ts_raw), now, min_age_hours):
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


def _resolve_node(
    now: dt.datetime, platform_key: str, min_age_hours: float
) -> dict[str, Any] | None:
    releases = _fetch_json("https://nodejs.org/dist/index.json", "node releases")
    rel = select_eligible_node_release(releases, now, min_age_hours=min_age_hours)
    if rel is None:
        return None
    tag = rel["version"]
    name = f"node-{tag}-linux-{provisions.ARCH[platform_key]['node']}.tar.xz"
    sums = provisions.fetch(
        f"https://nodejs.org/dist/{tag}/SHASUMS256.txt", "node checksums"
    ).decode()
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


def _newest_mature_forgejo_release(
    releases: list[dict[str, Any]], now: dt.datetime, min_age_hours: float
) -> dict[str, Any] | None:
    """Return the highest-numbered stable Forgejo release that passes the age gate."""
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
    return eligible[0][1]


def _resolve_forgejo(
    now: dt.datetime,
    platform_key: str,
    min_age_hours: float,
    verify_gpg: bool,
    dry_run: bool,
) -> dict[str, Any] | None:
    releases = _fetch_json(provisions.FORGEJO_RELEASES + "&limit=15", "forgejo releases")
    release = _newest_mature_forgejo_release(releases, now, min_age_hours)
    if release is None:
        return None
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
        if not dry_run:
            refresh_forgejo_release_key()
        with tempfile.TemporaryDirectory(dir="/tmp", prefix="cs-fver-") as tmp:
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


def _resolve_rustup_init(
    now: dt.datetime, platform_key: str, min_age_hours: float
) -> dict[str, Any] | None:
    manifest_url = "https://static.rust-lang.org/rustup/release-stable.toml"
    req = urllib.request.Request(manifest_url)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            last_mod = resp.headers.get("Last-Modified")
            toml = resp.read().decode()
    except (OSError, http.client.IncompleteRead) as exc:
        status = exc.code if isinstance(exc, urllib.error.HTTPError) else None
        raise provisions.SourceFetchError(
            f"cannot resolve the latest rustup-init metadata from {manifest_url}: {exc}",
            url=manifest_url,
            status=status,
            attempts=1,
        ) from exc
    if not last_mod:
        raise ValueError("rustup-init release-stable.toml response missing Last-Modified header")
    pub = dt.datetime.strptime(last_mod, "%a, %d %b %Y %H:%M:%S %Z").replace(tzinfo=dt.timezone.utc)
    if not is_release_mature(pub, now, min_age_hours):
        return None
    published_at = pub.isoformat().replace("+00:00", "Z")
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
    selected = select_eligible_npm_version(
        metadata,
        now,
        min_age_hours=min_age_hours,
        current_version=(existing or {}).get("version"),
    )
    if selected is None:
        return None
    version, dist, pub = selected
    tarball_url = dist["tarball"]
    integrity = dist.get("integrity", "")
    shasum = dist.get("shasum", "")
    if (
        existing
        and existing.get("version") == version
        and existing.get("integrity") == integrity
        and is_valid_sha256(existing.get("sha256"))
    ):
        return existing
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


FIRSTMATE_PATCH_DIR = ROOT / "blueprint/patches/firstmate"
PATCH_REFITS = "_patch_refits"
GIT_CLONE_URL = "https://github.com/{repo}.git"


def _layer(*args: str | Path) -> subprocess.CompletedProcess[str]:
    bash = shutil.which("bash")
    if not bash or not shutil.which("git"):
        raise RuntimeError("git and bash are required to check the Firstmate patch layer")
    return subprocess.run(
        [bash, str(ROOT / "scripts/firstmate-patch-layer.sh"), *map(str, args)],
        capture_output=True,
        text=True,
    )


def _layer_error(rev: str, res: subprocess.CompletedProcess[str]) -> ValueError:
    detail = (res.stderr or res.stdout).strip().splitlines()[-1:]
    return ValueError(
        f"firstmate {rev[:12]}: carried patch layer no longer applies "
        f"({detail[0] if detail else 'check failed'})"
    )


def _check_firstmate_patch_layer(
    archive_bytes: bytes, rev: str, patch_dir: Path | None = None
) -> None:
    """Verify the patches in patch_dir apply as written to a candidate Firstmate archive."""
    git = shutil.which("git")
    if not git:
        raise RuntimeError("git and bash are required to check the Firstmate patch layer")
    with tempfile.TemporaryDirectory(prefix="cs-fm-check-") as tmp:
        tmp_path = Path(tmp)
        arc = tmp_path / "firstmate.tar.gz"
        arc.write_bytes(archive_bytes)
        src = tmp_path / "src"
        src.mkdir()
        with tarfile.open(arc) as tf:
            members = tf.getmembers()
            prefix = members[0].name.split("/", 1)[0] + "/" if members else ""
            for m in members:
                if prefix and m.name.startswith(prefix):
                    m.name = m.name[len(prefix) :]
                if m.name and not m.name.startswith("/") and ".." not in Path(m.name).parts:
                    tf.extract(m, src, filter="data")
        subprocess.run([git, "init", "-q", "-b", "main"], cwd=src, check=True)
        subprocess.run([git, "config", "user.name", "Crewship Bump"], cwd=src, check=True)
        subprocess.run([git, "config", "user.email", "crewship@localhost"], cwd=src, check=True)
        subprocess.run([git, "add", "-A"], cwd=src, check=True)
        subprocess.run([git, "commit", "-q", "-m", f"firstmate {rev}"], cwd=src, check=True)
        res = _layer("check", src, "HEAD", patch_dir or FIRSTMATE_PATCH_DIR)
        if res.returncode != 0:
            raise _layer_error(rev, res)


def _refit_firstmate_patch_layer(archive_bytes: bytes, rev: str, repo: str) -> dict[str, str]:
    """Rebase the carried patch layer onto candidate rev and return the refit patch files.

    The bump is the only step that moves the Firstmate base, so it carries the
    layer with it: each patch is applied three-way on a clone with history at rev,
    and a patch that fits only three-way is rewritten against rev. The refit layer
    must then apply as written to the history-less archive Nix builds.
    Returns {file name: new text} for each rewritten patch.
    """
    git = shutil.which("git")
    if not git:
        raise RuntimeError("git and bash are required to check the Firstmate patch layer")
    with tempfile.TemporaryDirectory(prefix="cs-fm-refit-") as tmp:
        tmp_path = Path(tmp)
        clone = tmp_path / "clone"
        subprocess.run(
            [git, "clone", "-q", "--no-checkout", GIT_CLONE_URL.format(repo=repo), str(clone)],
            check=True,
            capture_output=True,
        )
        patches = tmp_path / "patches"
        shutil.copytree(FIRSTMATE_PATCH_DIR, patches, ignore=shutil.ignore_patterns("README.md"))
        res = _layer("refit", clone, rev, patches)
        if res.returncode != 0:
            raise _layer_error(rev, res)
        _check_firstmate_patch_layer(archive_bytes, rev, patches)
        return {
            name: (patches / name).read_text(encoding="utf-8")
            for line in res.stdout.splitlines()
            if line.startswith("refit: ")
            for name in [line.removeprefix("refit: ")]
        }


def _is_commit_on_branch(repo: str, sha: str, ref: str, tool: str) -> bool:
    """Confirm sha is still reachable from ref (skips commits removed by a later force_push)."""
    cmp_data = _fetch_json(
        f"https://api.github.com/repos/{repo}/compare/{sha}...{ref}",
        f"{tool} compare {sha[:12]}...{ref}",
    )
    return cmp_data.get("status") in ("ahead", "identical")


def extract_cargo_lock_crate_version(lock_text: str, crate_name: str) -> str:
    """Return the locked version of crate_name from a Cargo.lock document."""
    doc = tomllib.loads(lock_text)
    versions = [
        pkg["version"]
        for pkg in doc.get("package", [])
        if pkg.get("name") == crate_name and isinstance(pkg.get("version"), str)
    ]
    if not versions:
        raise ValueError(f"Cargo.lock missing crate {crate_name!r}")
    if len(set(versions)) != 1:
        raise ValueError(f"Cargo.lock has multiple versions for {crate_name!r}: {versions}")
    return versions[0]


def _sgrep_cargo_lock_text(tarball_bytes: bytes) -> str:
    """Return the Cargo.lock text from an sgrep source tarball."""
    with tarfile.open(fileobj=io.BytesIO(tarball_bytes)) as tf:
        member = next((m for m in tf.getmembers() if m.name.endswith("/Cargo.lock")), None)
        if member is None:
            raise ValueError("sgrep archive missing Cargo.lock")
        extracted = tf.extractfile(member)
        if extracted is None:
            raise ValueError("sgrep archive Cargo.lock is not a regular file")
        return extracted.read().decode("utf-8")


def _tslp_release_assets(
    rel: dict[str, Any], ver: str, archive_name: str, sha_name: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return the parser archive and .sha256 assets of a non-draft, non-prerelease TSLP release."""
    if rel.get("draft") or rel.get("prerelease"):
        raise ValueError(f"tree-sitter-language-pack v{ver} is draft or prerelease")
    assets = {a.get("name"): a for a in rel.get("assets", []) if isinstance(a, dict)}
    archive_asset = assets.get(archive_name)
    sha_asset = assets.get(sha_name)
    if not archive_asset or not sha_asset:
        raise ValueError(
            f"tree-sitter-language-pack v{ver} missing {archive_name} or {sha_name} release asset"
        )
    return archive_asset, sha_asset


def _tslp_effective_timestamp(
    rel: dict[str, Any],
    archive_asset: dict[str, Any],
    sha_asset: dict[str, Any],
    ver: str,
    archive_name: str,
    sha_name: str,
) -> dt.datetime:
    """Return the latest of the release and both asset timestamps, refusing any that is missing."""
    timestamps = []
    for raw_ts, label in (
        (rel.get("published_at") or rel.get("created_at"), "release published_at"),
        (archive_asset.get("updated_at"), f"{archive_name} updated_at"),
        (sha_asset.get("updated_at"), f"{sha_name} updated_at"),
    ):
        if not raw_ts:
            raise ValueError(f"tree-sitter-language-pack v{ver} missing {label}")
        timestamps.append(parse_iso8601(raw_ts))
    return max(timestamps)


def _reusable_tslp_bundle(
    existing_bundle: dict[str, Any] | None, ver: str, expected_sha: str, sha_file_sha: str
) -> dict[str, Any] | None:
    """Return the existing bundle pin for the same version, refusing a changed checksum."""
    if not (
        existing_bundle
        and existing_bundle.get("version") == ver
        and is_valid_sha256(existing_bundle.get("sha256"))
        and is_valid_sha256(existing_bundle.get("sha256_file_sha256"))
    ):
        return None
    if (
        existing_bundle["sha256"] != expected_sha
        or existing_bundle["sha256_file_sha256"] != sha_file_sha
    ):
        raise ValueError(
            f"tree-sitter-language-pack v{ver} checksum changed without a version bump; "
            "refusing possible tampering"
        )
    return existing_bundle


def _resolve_sgrep_tslp_bundle(
    tarball_bytes: bytes,
    now: dt.datetime,
    min_age_hours: float,
    existing_bundle: dict[str, Any] | None,
) -> dict[str, Any]:
    """Resolve and verify the tree-sitter-language-pack parser bundle matching sgrep's Cargo.lock."""
    lock_text = _sgrep_cargo_lock_text(tarball_bytes)
    ver = extract_cargo_lock_crate_version(lock_text, "tree-sitter-language-pack")
    rel = _fetch_json(
        f"https://api.github.com/repos/{TSLP_REPO}/releases/tags/v{ver}",
        f"tree-sitter-language-pack release v{ver}",
    )
    archive_name = f"parser-sources-{ver}.tar.zst"
    sha_name = f"{archive_name}.sha256"
    archive_asset, sha_asset = _tslp_release_assets(rel, ver, archive_name, sha_name)
    effective_ts = _tslp_effective_timestamp(
        rel, archive_asset, sha_asset, ver, archive_name, sha_name
    )
    if not is_release_mature(effective_ts, now, min_age_hours):
        raise ValueError(
            f"tree-sitter-language-pack v{ver} parser bundle is younger than {min_age_hours:g}h"
        )

    sha_url = sha_asset["browser_download_url"]
    archive_url = archive_asset["browser_download_url"]
    sha_bytes = provisions.fetch(sha_url, f"tree-sitter-language-pack {sha_name}")
    sha_file_sha = hashlib.sha256(sha_bytes).hexdigest()
    expected_sha = sha_bytes.decode("utf-8").strip().split()[0].lower()
    if not is_valid_sha256(expected_sha):
        raise ValueError(
            f"tree-sitter-language-pack {sha_name} has invalid SHA-256: {expected_sha!r}"
        )

    reusable = _reusable_tslp_bundle(existing_bundle, ver, expected_sha, sha_file_sha)
    if reusable is not None:
        return reusable

    archive_bytes = provisions.fetch(archive_url, f"tree-sitter-language-pack {archive_name}")
    actual_sha = hashlib.sha256(archive_bytes).hexdigest()
    if actual_sha != expected_sha:
        raise ValueError(
            f"tree-sitter-language-pack {archive_name} SHA-256 mismatch: "
            f"expected {expected_sha}, got {actual_sha}"
        )
    return {
        "version": ver,
        "published_at": effective_ts.isoformat().replace("+00:00", "Z"),
        "url": archive_url,
        "sha256": actual_sha,
        "sha256_url": sha_url,
        "sha256_file_sha256": sha_file_sha,
    }


def _mature_branch_commit(
    tool: str, repo: str, ref: str, now: dt.datetime, min_age_hours: float
) -> tuple[str, dt.datetime]:
    """Return the newest commit pushed to ref at least min_age_hours ago that is still on ref."""
    # GitHub's repository activity API records server-side push/pr_merge timestamps
    # that committers cannot backdate, and works for both PR merges and direct pushes.
    activity = _fetch_json(
        f"https://api.github.com/repos/{repo}/activity?ref=refs/heads/{ref}&direction=desc&per_page=30",
        f"{tool} activity",
    )
    for ev in activity:
        if ev.get("activity_type") not in ("push", "pr_merge", "force_push"):
            continue
        sha = ev.get("after") or ""
        ts_raw = ev.get("timestamp")
        if not re.fullmatch(r"[0-9a-f]{40}", sha) or not ts_raw:
            continue
        pub = parse_iso8601(ts_raw)
        if not is_release_mature(pub, now, min_age_hours):
            continue
        if not _is_commit_on_branch(repo, sha, ref, tool):
            continue
        return sha, pub
    raise ValueError(
        f"{tool}: no branch activity entry on refs/heads/{ref} at least {min_age_hours:g}h old"
    )


def _reusable_git_pin(tool: str, existing: dict[str, Any] | None, rev: str) -> bool:
    """Return True when the existing pin is complete and already at rev."""
    has_existing_extras = tool != "sgrep" or (
        isinstance((existing or {}).get("tslp_bundle"), dict)
        and is_valid_sha256(existing["tslp_bundle"].get("sha256"))
        and is_valid_sha256(existing["tslp_bundle"].get("sha256_file_sha256"))
        and bool(existing["tslp_bundle"].get("version"))
    )
    return bool(
        existing
        and existing.get("rev") == rev
        and is_valid_sha256(existing.get("sha256"))
        and has_existing_extras
    )


def _resolve_git_source(
    tool: str,
    now: dt.datetime,
    min_age_hours: float,
    existing: dict[str, Any] | None,
) -> dict[str, Any] | None:
    repo, mode, ref = GIT_SOURCES[tool]
    if mode == "branch":
        rev, pub = _mature_branch_commit(tool, repo, ref, now, min_age_hours)
        # A reviewed pull request can pin a newer commit by hand, with its patch layer
        # refit to that commit. The mature commit is then an ancestor of the pin: keep
        # the pin while it is still on the branch, since moving back would drop
        # upstream fixes and the refit layer. A pin a force push dropped still moves.
        pinned = (existing or {}).get("rev")
        if (
            pinned
            and pinned != rev
            and _is_commit_on_branch(repo, rev, pinned, tool)
            and _is_commit_on_branch(repo, pinned, ref, tool)
        ):
            return existing
        version = rev[:12]
    else:
        releases = _fetch_json(
            f"https://api.github.com/repos/{repo}/releases?per_page=20", f"{tool} releases"
        )
        rel = select_eligible_github_release(
            releases, now, prerelease=False, min_age_hours=min_age_hours
        )
        if rel is None:
            return None
        rev = rel["tag_name"]
        pub = parse_iso8601(rel.get("published_at") or rel.get("created_at") or "")
        version = rev.removeprefix("v")

    if _reusable_git_pin(tool, existing, rev):
        return existing
    tarball_url = f"https://github.com/{repo}/archive/{rev}.tar.gz"
    data = provisions.fetch(tarball_url, f"{tool} archive {rev}")
    refits = _refit_firstmate_patch_layer(data, rev, repo) if tool == "firstmate" else None
    sha256 = hashlib.sha256(data).hexdigest()
    entry: dict[str, Any] = {
        "kind": "git",
        "repo": repo,
        "version": version,
        "rev": rev,
        "published_at": pub.isoformat().replace("+00:00", "Z"),
        "url": tarball_url,
        "sha256": sha256,
    }
    if tool == "optmem":
        entry["asset"] = "OptMem-*.tar.gz"
        entry["binaries"] = {"memo": "OptMem-*/memo"}
    if tool == "sgrep":
        entry["tslp_bundle"] = _resolve_sgrep_tslp_bundle(
            data, now, min_age_hours, (existing or {}).get("tslp_bundle")
        )
    if refits:
        # Not a pin field: bump_pins writes these patch files and drops the key.
        entry[PATCH_REFITS] = refits
    return entry


def _refresh_npm_lock(
    locks_dir: Path,
    name: str,
    deps_map: dict[str, str],
    *,
    cutoff: dt.datetime,
) -> None:
    npm = shutil.which("npm")
    if not npm:
        raise RuntimeError(f"npm is required to refresh lockfile for {name}")
    before_iso = cutoff.astimezone(dt.timezone.utc).isoformat().replace("+00:00", "Z")
    with tempfile.TemporaryDirectory(prefix=f"npmlock-{name}-") as tmp:
        tp = Path(tmp)
        (tp / "package.json").write_text(
            json.dumps({"name": f"crewship-lock-{name}", "private": True, "dependencies": deps_map})
        )
        res = subprocess.run(
            [
                npm,
                "install",
                "--package-lock-only",
                "--omit=dev",
                "--ignore-scripts",
                "--os=linux",
                "--cpu=x64",
                f"--before={before_iso}",
                "--no-audit",
                "--no-fund",
            ],
            cwd=tp,
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            raise RuntimeError(f"npm lock refresh failed for {name}: {res.stderr.strip()}")
        lock = json.loads((tp / "package-lock.json").read_text())
        entries = []
        root_bins: dict[str, str] = {}
        for pkg_path, meta in sorted(lock.get("packages", {}).items()):
            if not pkg_path:
                continue
            resolved = meta.get("resolved")
            integrity = meta.get("integrity")
            if not resolved or not integrity:
                continue
            entries.append({"path": pkg_path, "url": resolved, "hash": integrity})
            for dep_pkg in deps_map:
                if pkg_path == f"node_modules/{dep_pkg}" and meta.get("bin"):
                    b = meta["bin"]
                    if isinstance(b, str):
                        root_bins[dep_pkg.split("/")[-1]] = f"{pkg_path}/{b.lstrip('./')}"
                    elif isinstance(b, dict):
                        for bname, bpath in sorted(b.items()):
                            root_bins[bname] = f"{pkg_path}/{bpath.lstrip('./')}"
        locks_dir.mkdir(parents=True, exist_ok=True)
        (locks_dir / f"{name}.json").write_text(
            json.dumps({"packages": entries, "bins": root_bins}, indent=2) + "\n", encoding="utf-8"
        )


def all_tool_names() -> list[str]:
    names = list(provisions.GITHUB_LATEST.keys())
    names += list(EXTRA_GITHUB_TOOLS.keys())
    names += ["rex", "node", "forgejo", "rustup-init"]
    names += sorted(OWN_LANE)
    names += list(provisions.NPM_LATEST.keys())
    names += list(EXTRA_NPM_PACKAGES.keys())
    names += list(EXTRA_NPM_TOOLS.keys())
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
    dry_run: bool = False,
) -> dict[str, Any] | None:
    if tool in provisions.GITHUB_LATEST or tool in EXTRA_GITHUB_TOOLS:
        return _resolve_github_tool(
            tool, now, platform_key, min_age_hours, existing, ignore_pin_lock
        )
    if tool == "blaze-offline":
        return _resolve_blaze_offline(now, min_age_hours, ignore_pin_lock=ignore_pin_lock)
    if tool == "rex":
        return _resolve_rex(now, platform_key, min_age_hours)
    if tool == "node":
        return _resolve_node(now, platform_key, min_age_hours)
    if tool == "forgejo":
        return _resolve_forgejo(
            now, platform_key, min_age_hours, verify_gpg=verify_gpg, dry_run=dry_run
        )
    if tool == "rustup-init":
        return _resolve_rustup_init(now, platform_key, min_age_hours)
    if tool in provisions.NPM_LATEST:
        return _resolve_npm_tool(tool, provisions.NPM_LATEST[tool], now, min_age_hours, existing)
    if tool in EXTRA_NPM_PACKAGES:
        return _resolve_npm_tool(tool, EXTRA_NPM_PACKAGES[tool], now, min_age_hours, existing)
    if tool in EXTRA_NPM_TOOLS:
        return _resolve_npm_tool(tool, EXTRA_NPM_TOOLS[tool], now, min_age_hours, existing)
    if tool in GIT_SOURCES:
        return _resolve_git_source(
            tool,
            now,
            min_age_hours,
            existing,
        )
    raise ValueError(f"unknown pinned tool: {tool}")


def format_bump_pr_body(changed: list[dict[str, str]], tracking_issue: int) -> str:
    """Format a bump pull request body conforming to .github/PULL_REQUEST_TEMPLATE.md."""
    bullets = (
        "\n".join(f"- `{c['tool']}`: `{c['from']}` -> `{c['to']}`" for c in changed)
        or "- No tool pins changed."
    )
    return (
        f"Refs #{tracking_issue}: automated 3-day-delayed Nix tool pin bump.\n\n"
        "## Summary\n\n"
        "Updates pinned Nix tool releases in `nix/pkgs/pins.json` and their locked dependency trees "
        "once each release is at least 72 hours old and passes publisher checksum verification.\n\n"
        "## What changed and why\n\n"
        f"{bullets}\n\n"
        "## Test evidence\n\n"
        "- `uv run --locked python scripts/bump_nix_pins.py --min-age-hours 72` verified publisher "
        "checksums, the 72-hour maturity delay, Forgejo OpenPGP release signatures, and Firstmate patch-layer fit.\n"
        "- Required CI checks run on this pull request via the GitHub App token.\n\n"
        "## Checklist\n\n"
        "- [x] One concern in this PR.\n"
        "- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.\n"
        "- [ ] Tests pass (`uv run pytest`). Not applicable: CI runs the full pytest suite on this pull request.\n"
        "- [ ] Lint clean (`uv run ruff check`). Not applicable: no Python files changed in this pin bump.\n"
        "- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.\n"
        "- [x] `/no-mistakes` run on the branch, or left for a maintainer to run.\n"
    )


def _is_site_unavailable(exc: BaseException) -> bool:
    if isinstance(exc, provisions.SourceFetchError):
        return exc.status is None or exc.status in TRANSIENT_HTTP_STATUSES
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in TRANSIENT_HTTP_STATUSES
    return isinstance(
        exc,
        (urllib.error.URLError, TimeoutError, ConnectionError, http.client.IncompleteRead),
    )


def _resolve_one_with_retry(
    tool: str,
    now: dt.datetime,
    platform_key: str,
    min_age_hours: float,
    existing: dict[str, Any] | None,
    *,
    verify_gpg: bool,
    ignore_pin_lock: bool,
    dry_run: bool = False,
) -> dict[str, Any] | None:
    for attempt in range(1, SITE_RETRY_ATTEMPTS + 1):
        try:
            return resolve_one(
                tool,
                now,
                platform_key,
                min_age_hours,
                existing,
                verify_gpg=verify_gpg,
                ignore_pin_lock=ignore_pin_lock,
                dry_run=dry_run,
            )
        except Exception as exc:  # noqa: BLE001
            already_exhausted = (
                isinstance(exc, provisions.SourceFetchError)
                and exc.attempts >= SITE_RETRY_ATTEMPTS
            )
            if not _is_site_unavailable(exc) or attempt == SITE_RETRY_ATTEMPTS or already_exhausted:
                raise
            time.sleep(SITE_RETRY_BACKOFF_SECONDS * attempt)
    raise AssertionError("unreachable")


def _record_resolved(
    results: list[tuple[str, dict[str, Any] | None, Exception | str | None]],
    tools_map: dict[str, Any],
    min_age_hours: float,
) -> dict[str, list[Any]]:
    """Sort resolver results into changed, unchanged, skipped, warnings and errors, updating tools_map."""
    changed: list[dict[str, str]] = []
    unchanged: list[str] = []
    skipped: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    errors: list[dict[str, str]] = []
    for name, resolved, err in results:
        if err is not None:
            if (
                isinstance(err, BaseException)
                and _is_site_unavailable(err)
                and tools_map.get(name) is not None
            ):
                prev_ver = tools_map[name].get("version", "<unknown>")
                msg = f"preserved prior pin {prev_ver}: {err}"
                warnings.append({"tool": name, "warning": msg})
                print(f"bump_nix_pins: WARNING {name}: {msg}", file=sys.stderr)
                continue
            errors.append({"tool": name, "error": str(err)})
            print(f"bump_nix_pins: ERROR {name}: {err}", file=sys.stderr)
            continue
        if resolved is None:
            skipped.append(
                {"tool": name, "reason": f"no eligible release >= {min_age_hours:g}h old"}
            )
            continue
        prev = tools_map.get(name)
        # Refuse a silent checksum change on an unchanged version (possible upstream asset tampering).
        if (
            prev is not None
            and prev.get("version") == resolved.get("version")
            and prev.get("rev") == resolved.get("rev")
            and prev.get("sha256") != resolved.get("sha256")
        ):
            msg = (
                f"{name} {resolved['version']}: SHA-256 changed without a version bump "
                f"({prev.get('sha256')} -> {resolved.get('sha256')}); refusing possible tampering"
            )
            errors.append({"tool": name, "error": msg})
            print(f"bump_nix_pins: ERROR {msg}", file=sys.stderr)
            continue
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
    return {
        "changed": changed,
        "unchanged": unchanged,
        "skipped": skipped,
        "warnings": warnings,
        "errors": errors,
    }


def _write_archive_cargo_lock(entry: dict[str, Any], dest: Path) -> None:
    """Download a pinned source archive and copy its Cargo.lock, if any, to dest."""
    with tempfile.NamedTemporaryFile(suffix=".tar.gz") as tmp_arc:
        provisions.download(entry["url"], entry["sha256"], Path(tmp_arc.name))
        with tarfile.open(tmp_arc.name) as tf:
            member = next((m for m in tf.getmembers() if m.name.endswith("/Cargo.lock")), None)
            if member is not None:
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(tf.extractfile(member).read())


def _refresh_changed_locks(
    changed: list[dict[str, str]],
    tools_map: dict[str, Any],
    locks_dir: Path,
    cutoff: dt.datetime,
) -> None:
    """Refresh the Cargo and npm lockfiles of every changed tool."""
    imessage_changed = False
    for item in changed:
        t = item["tool"]
        entry = tools_map[t]
        if t in ("voxl", "sgrep"):
            _write_archive_cargo_lock(entry, locks_dir / f"{t}.Cargo.lock")
        elif t in provisions.NPM_LATEST or t in EXTRA_NPM_TOOLS:
            _refresh_npm_lock(
                locks_dir / "npm", t, {entry["package"]: entry["version"]}, cutoff=cutoff
            )
        elif t in EXTRA_NPM_PACKAGES:
            imessage_changed = True
    if imessage_changed and "spectrum-ts" in tools_map and "tz-lookup" in tools_map:
        _refresh_npm_lock(
            locks_dir / "npm",
            "imessage-deps",
            {
                "spectrum-ts": tools_map["spectrum-ts"]["version"],
                "tz-lookup": tools_map["tz-lookup"]["version"],
            },
            cutoff=cutoff,
        )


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
        doc = {
            "schema_version": 1,
            "min_age_hours": int(min_age_hours),
            "platform": platform_key,
            "tools": {},
        }

    tools_map: dict[str, Any] = dict(doc.get("tools") or {})
    targets = only if only else [n for n in all_tool_names() if n not in OWN_LANE]

    def _worker(name: str) -> tuple[str, dict[str, Any] | None, Exception | None]:
        try:
            res = _resolve_one_with_retry(
                name,
                now,
                platform_key,
                min_age_hours,
                tools_map.get(name),
                verify_gpg=verify_gpg,
                ignore_pin_lock=ignore_pin_lock,
                dry_run=dry_run,
            )
            return name, res, None
        except Exception as exc:  # noqa: BLE001
            return name, None, exc

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(_worker, targets))
    refits = {
        name: res.pop(PATCH_REFITS) for name, res, _ in results if res and PATCH_REFITS in res
    }

    report = _record_resolved(results, tools_map, min_age_hours)
    moved = {c["tool"] for c in report["changed"]}
    refit_files = refits.get("firstmate", {}) if "firstmate" in moved else {}
    new_doc: dict[str, Any] = {
        "schema_version": 1,
        "min_age_hours": int(min_age_hours),
        "platform": platform_key,
        "tools": dict(sorted(tools_map.items())),
    }

    if report["changed"] and not dry_run:
        pins_path.parent.mkdir(parents=True, exist_ok=True)
        pins_path.write_text(
            json.dumps(new_doc, indent=2, sort_keys=False) + "\n", encoding="utf-8"
        )
        _refresh_changed_locks(
            report["changed"],
            tools_map,
            pins_path.parent / "locks",
            now - dt.timedelta(hours=min_age_hours),
        )
        for name, text in refit_files.items():
            (FIRSTMATE_PATCH_DIR / name).write_text(text, encoding="utf-8")

    return {
        "changed": report["changed"],
        "refit": sorted(refit_files),
        "unchanged": sorted(report["unchanged"]),
        "skipped": report["skipped"],
        "warnings": report["warnings"],
        "errors": report["errors"],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pins", type=Path, default=DEFAULT_PINS_PATH)
    parser.add_argument("--min-age-hours", type=float, default=DEFAULT_MIN_AGE_HOURS)
    parser.add_argument("--only", help="Comma-separated subset of tool names")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--skip-gpg", action="store_true", help="Skip local gpgv check for Forgejo (testing only)"
    )
    parser.add_argument("--ignore-pin-lock", action="store_true")
    parser.add_argument(
        "--pr-body-out", type=Path, help="Write a template-compliant PR body to this path"
    )
    parser.add_argument(
        "--tracking-issue",
        type=int,
        default=None,
        help="Open tracking issue number for Refs #N in PR body (required with --pr-body-out)",
    )
    parser.add_argument("--now", help="Override current UTC time (ISO-8601) for deterministic runs")
    args = parser.parse_args(argv)

    if args.pr_body_out and not args.tracking_issue:
        parser.error("--tracking-issue is required when --pr-body-out is set")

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
    if args.pr_body_out and report["changed"]:
        args.pr_body_out.parent.mkdir(parents=True, exist_ok=True)
        args.pr_body_out.write_text(
            format_bump_pr_body(report["changed"], args.tracking_issue), encoding="utf-8"
        )
    print(json.dumps(report, indent=2))

    if os.environ.get("GITHUB_ACTIONS") == "true":
        for w in report["warnings"]:
            print(
                f"::warning title=Pin bump warning ({w['tool']})::{w['warning']}",
                file=sys.stderr,
            )

    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        lines = ["## Nix pin bump summary", ""]
        if report["changed"]:
            lines.append("### Updated")
            for c in report["changed"]:
                lines.append(f"- `{c['tool']}`: `{c['from']}` -> `{c['to']}`")
            lines.append("")
        if report["warnings"]:
            lines.append("### Warnings")
            for w in report["warnings"]:
                lines.append(f"- `{w['tool']}`: {w['warning']}")
            lines.append("")
        if report["errors"]:
            lines.append("### Errors")
            for e in report["errors"]:
                lines.append(f"- `{e['tool']}`: {e['error']}")
            lines.append("")
        with open(summary_path, "a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")

    return 1 if report["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
