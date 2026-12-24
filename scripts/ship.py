#!/usr/bin/env python3
"""Crewship configuration, provisioning, and readiness checks."""

import argparse
import json
import os
import platform
import pwd
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import jsonschema
import yaml

ROOT = Path(__file__).resolve().parent.parent
STALE_FIRSTMATE_URL = "https://github.com/i098/firstmate.git"
LEGACY_BROWSER_KEYS = ("obscura_version", "obscura_sha256")
REMOVED_PROFILE = "shared_supabase"
REMOVED_FLEET_KEYS = ("supabase_project_id", "fixture_archive", "worktree_pools")
RETIRED_STACK = "oss-fleet/shared-supabase"
OLD_ROOT, NEW_ROOT = "factory", "crewship"
# Old profile names a host config may still use: old name -> the name the code reads.
PROFILE_ALIASES = {"shared_postgres": "project_databases"}
# The opt-in features of a new host, in checklist order: name -> (what it adds, what it needs).
# Every name is a profile, except board, which is a block (docs/board.md).
OPT_IN = {
    "public_skills": ("the public skills and rules for omp and Claude Code", ()),
    "agent_instructions": ("the global instructions for Claude Code, omp and Codex", ()),
    "development": ("the Rust toolchain and build tools", ()),
    "docker": ("the Docker engine and Compose", ()),
    "chat": ("the Discord and Slack terminal clients", ()),
    "gateway": ("one password for the host's web pages over a Cloudflare tunnel", ()),
    "jj": ("the Jujutsu (jj) version control tool", ()),
    "fdu": ("fdu, a fast gitignore-aware du for large worktrees", ()),
    "vphone": ("a vphone-linux checkout, a virtual iPhone for app tests", ()),
    "fleet_guards": ("the Docker guard, reapers and storage guard", ("docker",)),
    "project_databases": ("one dev database per project", ("docker",)),
    "fleet_browsers": ("the browser ladder", ()),
    "forgejo": ("a self-hosted Forgejo git server on loopback for agent pushes", ()),
    "tailscale": ("the Tailscale daemon", ()),
    "koncreet": ("the Koncreet host hardening toolkit, installed as root and never run", ()),
    "desktop": ("an XFCE desktop over noVNC", ()),
    "board": ("the crew message board", ("development",)),
    "sgrep": ("semantic code search, built with the Rust toolchain", ()),
}
# The files agent_instructions writes (scripts/instructions.py TARGETS), under the home.
INSTRUCTION_FILES = (".claude/CLAUDE.md", ".omp/agent/AGENTS.md", ".codex/AGENTS.md")
INSTRUCTION_MODES = {
    "skip": "leave them as they are",
    "overwrite": "replace them, after a timestamped .bak",
    "append": "add one marked block",
}
# A container worker image has no Docker, no user services, no desktop and no Firstmate.
NOT_IN_CONTAINER = {
    "docker",
    "chat",
    "gateway",
    "fleet_guards",
    "project_databases",
    "tailscale",
    "desktop",
    "board",
    "koncreet",
    "forgejo",
    "vphone",
}


def validate_document(document, schema_name):
    schema = json.loads((ROOT / "blueprint/schemas" / schema_name).read_text())
    jsonschema.Draft202012Validator.check_schema(schema)
    try:
        jsonschema.Draft202012Validator(schema).validate(document)
    except jsonschema.ValidationError as error:
        location = ".".join(str(part) for part in error.absolute_path) or "<root>"
        raise ValueError(f"{schema_name}: invalid {location} ({error.validator})") from None


# Pool labels runner-up refuses: internal/config checkLabel in kunchenguid/runner-up.
RUNNER_UP_RESERVED_LABELS = (
    "self-hosted",
    "linux",
    "windows",
    "macos",
    "x64",
    "arm64",
    "arm",
    "x86",
)
RUNNER_UP_HOSTED_PREFIXES = ("ubuntu-", "windows-", "macos-")


def entry_slugs(entries):
    """Slot prefixes."""
    return [
        re.sub(r"[^a-z0-9]+", "-", (e.get("name") or e["repo"]).lower()).strip("-") for e in entries
    ]


def validate_runner_up(config):
    runner = config["runner_up"]
    if not config["profiles"]["docker"]:
        raise ValueError("runner_up requires the docker profile")
    if ".." in Path(runner.get("data_dir", "/")).parts:
        raise ValueError("runner_up.data_dir must not traverse; give a plain path")
    entries = runner.get("repos")
    if not entries:
        raise ValueError("runner_up needs repos: the repositories it runs jobs for")
    if len(set(entry_slugs(entries))) != len(entries):
        raise ValueError("runner_up.repos names a repository twice (or two that share a slot name)")
    validate_runner_up_pools(entries)
    names = [m["name"] for m in runner.get("machines", [])]
    if len(set(names)) != len(names) or "local" in names:
        raise ValueError("runner_up.machines names must be unique and not `local`")


def validate_runner_up_pools(entries):
    pool_modes = {}
    for entry in entries:
        pools = [
            label for label in entry["labels"] if label.lower() not in RUNNER_UP_RESERVED_LABELS
        ]
        if not pools:
            raise ValueError(
                f"{entry['repo']}: runner-up needs a label besides {', '.join(RUNNER_UP_RESERVED_LABELS)}"
                " for its pool; workflows use it as `runs-on`"
            )
        for label in pools:
            if label.lower().startswith(RUNNER_UP_HOSTED_PREFIXES):
                raise ValueError(
                    f"{entry['repo']}: label {label} looks like a GitHub-hosted runner"
                )
            key = (entry["repo"].lower(), label.lower())
            mode = entry.get("docker")
            if pool_modes.setdefault(key, mode) != mode:
                raise ValueError(
                    f"{entry['repo']}: pool {label} serves both plain and Docker-in-Docker places"
                )


def validate_runner_up_apply(runner):
    schema = json.loads((ROOT / "blueprint/schemas/crewship.schema.json").read_text())
    fields = schema["properties"]["crewship"]["properties"]["runner_up"]["properties"]
    docker = fields["repos"]["items"]["properties"]["docker"]
    for entry in runner["repos"]:
        if "docker" in entry:
            jsonschema.Draft202012Validator(docker).validate(entry["docker"])
    for name in ("io_write_device", "io_write_mb", "io_write_iops"):
        if name in runner:
            jsonschema.Draft202012Validator(fields[name]).validate(runner[name])
    validate_runner_up_pools(runner["repos"])


def validate_config(document):
    config = document.get("crewship") if isinstance(document, dict) else None
    if isinstance(config, dict) and "cloudflare_runner" in config:
        raise ValueError("crewship.cloudflare_runner was removed. Delete that block from the host config.")
    if isinstance(config, dict) and (
        isinstance(config.get("profiles"), dict)
        and REMOVED_PROFILE in config["profiles"]
        or isinstance(config.get("fleet"), dict)
        and any(key in config["fleet"] for key in REMOVED_FLEET_KEYS)
    ):
        raise ValueError(
            "Shared Supabase support was removed. Remove profiles.shared_supabase, "
            "fleet.supabase_project_id, fleet.fixture_archive, and fleet.worktree_pools "
            "from the host config; use profiles.project_databases "
            "(docs/project-databases.md). Existing stacks and volumes remain untouched."
        )
    validate_document(document, "crewship.schema.json")
    profiles = document["crewship"]["profiles"]
    for alias, name in PROFILE_ALIASES.items():
        if alias in profiles:
            if profiles.setdefault(name, profiles[alias]) != profiles[alias]:
                raise ValueError(
                    f"profiles.{alias} is another name of profiles.{name}; set only one"
                )
            del profiles[alias]
            print(
                f"NOTE: crewship.profiles.{alias} is now crewship.profiles.{name}; "
                "the old name still works, rename it in your host config.",
                file=sys.stderr,
            )
    config = document["crewship"]
    home, workspace = Path(config["home"]), Path(config["workspace"])
    if (
        ".." in home.parts
        or ".." in workspace.parts
        or home == Path("/home")
        or not workspace.is_relative_to(home)
        or workspace == home
    ):
        raise ValueError(
            "workspace must be a proper descendant of an operator home; traversal is forbidden"
        )
    if config["user"] == "root":
        raise ValueError("use a non-root operator account")
    if config["profiles"]["firstmate"] and not config["profiles"]["agents"]:
        raise ValueError("Firstmate requires the agents profile")
    if config["profiles"].get("fleet_guards"):
        if not (config["profiles"]["docker"] and config["profiles"]["firstmate"]):
            raise ValueError("fleet guards require the docker and firstmate profiles")
    if config["profiles"].get("project_databases"):
        if not (config["profiles"]["docker"] and config["profiles"]["firstmate"]):
            raise ValueError("project databases require the docker and firstmate profiles")
    skills = config.get("skills", {})
    if "private_ref" in skills and skills["private_source"].startswith("/"):
        raise ValueError(
            "skills.private_ref applies only to a git source; remove it for a local path"
        )
    for block in ("imessage", "github_board"):
        if block in config and not config["profiles"]["firstmate"]:
            raise ValueError(f"{block} requires the firstmate profile")
    if "board" in config and not (
        config["profiles"]["firstmate"] and config["profiles"]["development"]
    ):
        raise ValueError(
            "board requires the firstmate profile and the development profile (it builds with cargo)"
        )
    if "runner_up" in config:
        validate_runner_up(config)
    if "signal" in config and platform.machine().lower() not in ("x86_64", "amd64"):
        raise ValueError("signal needs an x86_64 host: the signal-cli native build is x86_64 only")
    prune = config["browser_prune"]
    if prune["enabled"] and not config["profiles"]["agents"]:
        raise ValueError("browser pruning requires the agents profile")
    if (
        prune["max_gap_seconds"] < 2 * prune["poll_seconds"]
        or prune["idle_seconds"] < 2 * prune["poll_seconds"]
    ):
        raise ValueError("pruning idle/gap windows must allow at least two observation intervals")
    return document


def migrate_terminal(document):
    cfg = document.get(NEW_ROOT)
    if not isinstance(cfg, dict):
        return False
    firstmate = cfg.get("firstmate")
    imessage = cfg.get("imessage")
    changed = "herdr" in cfg
    cfg.pop("herdr", None)
    if isinstance(firstmate, dict) and firstmate.get("backend") == "herdr":
        firstmate["backend"] = "rex"
        changed = True
    if isinstance(imessage, dict) and "herdr_alerts" in imessage:
        imessage.setdefault("rex_alerts", imessage.pop("herdr_alerts"))
        changed = True
    return changed


def migrate_config(path, document):
    """Upgrade legacy recipes once, keeping the original bytes for recovery."""
    if not isinstance(document, dict):
        return document
    old_root = OLD_ROOT in document
    if old_root and NEW_ROOT in document:
        raise ValueError(
            "host config contains both old and new keys; resolve them before rewriting"
        )
    document = {NEW_ROOT if key == OLD_ROOT else key: value for key, value in document.items()}
    migrated = migrate_terminal(document)
    if not migrated and not old_root:
        return document
    backup = path.with_name(path.name + (".bak" if old_root else ".before-rex"))
    # Exclusive creation keeps the first backup and refuses an ambiguous retry.
    try:
        descriptor = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise ValueError(
            f"Backup already exists: {backup}; keep it and move it aside before retrying {path}"
        ) from None
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(path.read_bytes())
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", dir=path.parent, prefix=f".{path.name}.", delete=False
        ) as stream:
            temporary = Path(stream.name)
            yaml.safe_dump(document, stream, sort_keys=False)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    print(
        f"Rewrote {path} to Crewship config keys; original comments remain only in backup: {backup}",
        file=sys.stderr,
    )
    return document


def load_config(path):
    try:
        document = yaml.safe_load(path.read_text())
    except yaml.YAMLError:
        raise ValueError("malformed host YAML; configuration contents omitted") from None
    document = migrate_config(path, document)
    validate_config(document)
    if any(key in document["crewship"].get("browsers", {}) for key in LEGACY_BROWSER_KEYS):
        print(
            "WARNING: crewship.browsers.obscura_version and crewship.browsers.obscura_sha256 "
            "are no longer used and are ignored; Obscura always resolves to its latest release. "
            f"Remove them from {path} when convenient.",
            file=sys.stderr,
        )
    return document


def parse_choice(text, names):
    """Names, checklist numbers, all or none, split by commas or spaces; ValueError on any other word."""
    chosen = []
    for word in text.replace(",", " ").split():
        word = PROFILE_ALIASES.get(word.lower(), word.lower())
        if word == "none":
            continue
        if word == "all":
            chosen += names
        elif word.isdigit() and 0 < int(word) <= len(names):
            chosen.append(names[int(word) - 1])
        elif word in OPT_IN:
            chosen.append(word)
        else:
            raise ValueError(f"unknown choice {word!r}; names: {', '.join(names)}")
    return chosen


def choose(args, names):
    """The opt-ins of a new host: --with, else a checklist on a terminal, else none."""
    if args.with_ is not None:
        chosen = parse_choice(" ".join(args.with_), names)
        missing = [name for name in chosen if name not in names]
        if missing:
            raise ValueError(f"{', '.join(missing)} cannot be turned on with --container")
    elif sys.stdin.isatty():
        print("Crewship installs the core: omp agents and Firstmate. Choose what else to install.")
        for number, name in enumerate(names, 1):
            print(f"  {number:>2}. {name:<16} {OPT_IN[name][0]}")
        while True:
            try:
                answer = input("Numbers or names, separated by spaces; all; Enter for none: ")
                chosen = parse_choice(answer, names)
                break
            except ValueError as error:
                print(error)
            except EOFError:
                chosen = []
                break
    else:
        chosen = []
    for name in list(chosen):  # what a choice needs comes with it
        chosen += [need for need in OPT_IN[name][1] if need not in chosen]
    return chosen


def ask_instructions_mode(args, chosen, home):
    """The checklist's mode for a file the instructions would touch; None when it does not ask (append is the default)."""
    if "agent_instructions" not in chosen or args.with_ is not None or not sys.stdin.isatty():
        return None
    found = [
        rel
        for rel in INSTRUCTION_FILES
        if (Path(home) / rel).exists() or (Path(home) / rel).is_symlink()
    ]
    if not found:
        return None
    print(
        f"These files already exist: {', '.join('~/' + rel for rel in found)}. What should Crewship do with them?"
    )
    for mode, text in INSTRUCTION_MODES.items():
        print(f"  {mode:<10} {text}")
    while True:
        try:
            answer = (
                input("skip, overwrite or append; Enter for append: ").strip().lower() or "append"
            )
        except EOFError:
            return None
        if answer in INSTRUCTION_MODES:
            return answer
        print(f"unknown mode {answer!r}")


def initialize(args):
    config = yaml.safe_load((ROOT / "blueprint/config/default.yml").read_text())
    current = pwd.getpwuid(os.getuid())
    user = args.user or (current.pw_name if current.pw_uid != 0 else "coder")
    home = args.home or (
        current.pw_dir if user == current.pw_name and current.pw_uid != 0 else f"/home/{user}"
    )
    config["crewship"].update(user=user, home=home, workspace=str(Path(home) / "Dev"))
    if args.container:
        config["crewship"].update(start_services=False, enable_linger=False)
        config["crewship"]["profiles"]["firstmate"] = False
        config["crewship"]["browser_prune"]["enabled"] = False
    names = [name for name in OPT_IN if not (args.container and name in NOT_IN_CONTAINER)]
    chosen = choose(args, names)
    mode = ask_instructions_mode(args, chosen, home)
    if mode:
        config["crewship"]["instructions_mode"] = mode
    for name in OPT_IN:
        if name == "board":
            if name in chosen:
                config["crewship"]["board"] = {}
        elif not (args.container and name in NOT_IN_CONTAINER):
            config["crewship"]["profiles"][name] = name in chosen
    destination = ROOT / ".local/host.yml"
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Validate before writing; a bad argument must not strand an unusable config.
    validate_config(config)
    with destination.open("x") as stream:
        yaml.safe_dump(config, stream, sort_keys=False)
    destination.chmod(0o600)
    print(
        f"Created {destination}; review profiles before {shlex.quote(str(ROOT / 'ship.sh'))} switch."
    )

HOST_FLAKE = ROOT / ".local/host-flake"
# Where Ansible's `data_dir: auto` looked: mounted ext4/xfs/btrfs disks of 100 GiB or more outside the system paths.
DATA_MIN_BYTES = 100 * 1024**3
DATA_FSTYPES = {"ext4", "xfs", "btrfs"}
SYSTEM_MOUNT = re.compile(r"^/(boot|snap|usr|var|home|media|run|tmp|etc)(/|$)")
BULK_TMPDIR = re.compile(r"(?m)^TMPDIR=\$\{TMPDIR:-(/.*)/tmp\}$")
REPLACED = {
    "launch": "switch",
    "chart": "plan",
}


def resolve_data_dir(config):
    """Ansible's `data_dir: auto` (tasks/data_dir.yml), resolved once when the host flake is written."""
    if config.get("data_dir", "auto") != "auto":
        return config["data_dir"]
    home = Path(config["home"])
    mounted, candidates = set(), []
    for line in Path("/proc/self/mounts").read_text().splitlines():
        device, mount, fstype = line.split()[:3]
        mount = mount.replace("\\040", " ")
        mounted.add(mount)
        if (
            device.startswith("/dev/")
            and not device.startswith("/dev/loop")
            and fstype in DATA_FSTYPES
            and mount != "/"
            and not SYSTEM_MOUNT.match(mount)
            and shutil.disk_usage(mount).total >= DATA_MIN_BYTES
        ):
            candidates.append((shutil.disk_usage(mount).total, mount))
    bulk = home / ".config/environment.d/60-crewship-bulk.conf"
    recorded = BULK_TMPDIR.search(bulk.read_text()) if bulk.is_file() else None
    if recorded:
        if recorded.group(1) not in mounted:
            raise ValueError(
                f"The data disk {recorded.group(1)} recorded by an earlier apply is not mounted. "
                "Mount it, or set crewship.data_dir explicitly."
            )
        return recorded.group(1)
    if (home / ".treehouse").exists():
        return ""
    return max(candidates)[1] if candidates else ""


def host_facts():
    """The facts the unported templates still read (nix/system/host.nix `facts`)."""
    release = dict(
        line.split("=", 1) for line in Path("/etc/os-release").read_text().splitlines() if "=" in line
    )
    meminfo = {
        line.split(":")[0]: int(line.split()[1]) // 1024
        for line in Path("/proc/meminfo").read_text().splitlines()
        if line.split(":")[0] in ("MemTotal", "SwapTotal")
    }
    return {
        "architecture": platform.machine(),
        "distribution": release.get("NAME", "").strip('"').split()[0],
        "distribution_version": release.get("VERSION_ID", "").strip('"'),
        "distribution_release": release.get("VERSION_CODENAME", "").strip('"'),
        "processor_vcpus": os.cpu_count() or 1,
        "memtotal_mb": meminfo.get("MemTotal", 0),
        "swaptotal_mb": meminfo.get("SwapTotal", 0),
    }


def host_name():
    return re.sub(r"[^A-Za-z0-9-]", "-", platform.node().split(".")[0]) or "host"


def write_host_flake(document, source, allow_build=True):
    """Write .local/host-flake: the Crewship flake as input plus this host's document and facts."""
    if platform.machine().lower() not in ("x86_64", "amd64"):
        raise SystemExit(f"Crewship's Nix packages are built for x86_64 only; this host is {platform.machine()}")
    config = dict(document["crewship"])
    config["data_dir"] = resolve_data_dir(config)
    try:
        uid = pwd.getpwnam(config["user"]).pw_uid
    except KeyError:
        # A new account takes the first free uid from 1000, as useradd would (a cloud image's ubuntu user has 1000).
        taken = {entry.pw_uid for entry in pwd.getpwall()}
        uid = next(n for n in range(1000, 60000) if n not in taken)
    config.setdefault("uid", uid)
    name = host_name()
    HOST_FLAKE.mkdir(mode=0o700, parents=True, exist_ok=True)
    # The values go through JSON, not Nix string syntax: builtins.fromJSON reads every character as written.
    files = {
        "host.json": json.dumps(
            {"name": name, "allowBuild": allow_build, "facts": host_facts(), "config": config},
            indent=2, sort_keys=True, ensure_ascii=False,
        ) + "\n",
        "flake.nix": (
            "# Written by ship.sh from .local/host.yml; ship.sh switch rewrites it. Edit host.yml, not this file.\n"
            "{\n"
            f"  inputs.crewship.url = {json.dumps(source)};\n"
            "  outputs = { crewship, ... }: crewship.lib.hostFlake (builtins.fromJSON (builtins.readFile ./host.json));\n"
            "}\n"
        ),
    }
    for file, text in files.items():
        path = HOST_FLAKE / file
        if not path.exists() or path.read_text(encoding="utf-8") != text:
            path.write_text(text, encoding="utf-8")
    return name


def source_flake():
    """This checkout as the host flake's input, without the host's own files.

    A git clone gives its tracked files (uncommitted edits included). A release install is a
    `git archive` tree plus .local/ and .venv/: a copy without them is the input, since a plain
    `path:` of the tree would put .local/ (host config, private skills) in the world-readable store.
    """
    if (ROOT / ".git").exists():
        return f"git+file://{ROOT}"
    snapshot = Path(pwd.getpwuid(os.getuid()).pw_dir) / ".local/share/crewship/flake-source"
    snapshot.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "rsync", "-a", "--delete", "--delete-excluded",
            *(f"--exclude=/{name}" for name in (".local", ".venv")),
            "--exclude=__pycache__", "--exclude=node_modules", "--exclude=.pytest_cache",
            f"{ROOT}/", f"{snapshot}/",
        ],
        check=True,
    )
    return f"path:{snapshot}"


def nix_environment():
    profile = "/nix/var/nix/profiles/default/bin"
    return {**os.environ, "PATH": f"{profile}:{os.environ.get('PATH', '')}"}


def nix_ready():
    return Path("/nix/var/nix/profiles/default/bin/nix").exists()


def run_logged(argv, **kwargs):
    install_log = os.environ.get("CREWSHIP_INSTALL_LOG")
    if install_log:
        with open(install_log, "a") as output:
            return subprocess.run(argv, stdout=output, stderr=subprocess.STDOUT, **kwargs).returncode
    return subprocess.run(argv, **kwargs).returncode


def lock_host_flake():
    """Pin the host flake's crewship input to this checkout, as the account (root would own flake.lock)."""
    return run_logged(
        ["nix", "flake", "update", "crewship", "--flake", f"path:{HOST_FLAKE}"], env=nix_environment()
    )


def has_systemd():
    return Path("/run/systemd/system").is_dir()


SYSTEM_UNITS = Path("/etc/systemd/system")
# takeover.sh moves the Ansible files here; the units it only disables stay behind with their header.
ANSIBLE_BACKUP = Path("/var/lib/crewship/ansible-backup")


def ansible_unit(home):
    """A unit file an Ansible apply wrote on a host that takeover.sh has not taken over, or None."""
    if ANSIBLE_BACKUP.exists():
        return None
    for folder in (SYSTEM_UNITS, Path(home) / ".config/systemd/user"):
        for unit in sorted(folder.iterdir()) if folder.is_dir() else []:
            # Every Ansible unit template starts with {{ ansible_managed | comment }}; Nix units are store links.
            if unit.is_file() and not unit.is_symlink():
                with unit.open(encoding="utf-8", errors="replace") as text:
                    if "Ansible managed" in text.read(200):
                        return unit
    return None


def oneshot_units(units_dir):
    """The enabled Type=oneshot user units of a home generation as (name, conditions, commands), After= order first."""
    wants = units_dir / "default.target.wants"
    units = {}
    for link in sorted(wants.iterdir()) if wants.is_dir() else []:
        unit = units_dir / link.name
        # A wants link can name a unit file this generation does not ship.
        if not unit.is_file():
            continue
        keys = {}
        for line in unit.read_text(encoding="utf-8").splitlines():
            key, sep, value = line.strip().partition("=")
            if sep:
                keys.setdefault(key, []).append(value)
        if keys.get("Type") == ["oneshot"]:
            after = {name for value in keys.get("After", []) for name in value.split()}
            units[link.name] = (after, keys.get("ConditionPathExists", []), keys.get("ExecStart", []))
    ordered, seen = [], set()

    def visit(name):
        if name in seen or name not in units:
            return
        seen.add(name)
        for before in sorted(units[name][0]):
            visit(before)
        ordered.append((name, *units[name][1:]))

    for name in units:
        visit(name)
    return ordered


def run_oneshot_units(home):
    """Run what systemd would start at login: a host without systemd has no user manager to run the setup units."""
    units_dir = (home / ".local/state/nix/profiles/home-manager").resolve() / "home-files/.config/systemd/user"
    for name, conditions, commands in oneshot_units(units_dir):
        # Read when the unit starts, as systemd does: an earlier unit can create the path (!PATH skips if it exists).
        if not all(not Path(c[1:]).exists() if c.startswith("!") else Path(c).exists() for c in conditions):
            continue
        for command in commands:
            result = run_logged(shlex.split(command))
            if result:
                print(f"switch: {name} failed (exit {result})", file=sys.stderr)
                return result
    return 0


def switch_home_only(config, name):
    """A host with no systemd (the worker image): the home switch, then crewship-verify run directly.

    system-manager needs systemd, and start_services false keeps the home off it too; crewship-verify then skips
    its sysctl, unit and firewall checks. The account owns the store here (no nix-daemon)."""
    if not nix_ready():
        print("switch: no systemd and no Nix; install Nix for this account first (Dockerfile shows how)", file=sys.stderr)
        return 1
    result = lock_host_flake()
    if result:
        return result
    flake = f"path:{HOST_FLAKE}"
    environment = nix_environment()
    result = run_logged(
        ["nix", "run", f"{flake}#home-manager", "--", "switch", "-b", "crewship-bak", "--flake",
         f"{flake}#{config['user']}@{name}"],
        env=environment,
    )
    if result:
        return result
    built = subprocess.run(
        ["nix", "build", "--no-link", "--print-out-paths", f"{flake}#systemConfigs.{name}"],
        env=environment, capture_output=True, text=True,
    )
    if built.returncode:
        print(built.stderr, file=sys.stderr, end="")
        return built.returncode
    entries = json.loads((Path(built.stdout.split()[0]) / "etcFiles/etcFiles.json").read_text())["entries"]
    verify = Path(entries["crewship/verify.json"]["source"]) / "crewship/verify.json"
    # The home's modes (0700 home and token folders) come from the system config's tmpfiles rules; only the
    # rules under the account's own home apply, since the account cannot chown or create anything outside it.
    tmpfiles = subprocess.run(
        ["nix", "build", "--no-link", "--print-out-paths", f"{flake}#systemd-tmpfiles^out"],
        env=environment, capture_output=True, text=True,
    )
    if tmpfiles.returncode:
        print(tmpfiles.stderr, file=sys.stderr, end="")
        return tmpfiles.returncode
    rules = Path(entries["tmpfiles.d"]["source"]) / "tmpfiles.d/00-system-manager.conf"
    result = run_logged(
        [f"{tmpfiles.stdout.split()[0]}/bin/systemd-tmpfiles", "--create", f"--prefix={config['home']}", str(rules)],
        env=environment,
    )
    if result:
        return result
    result = run_oneshot_units(Path(config["home"]))
    if result:
        return result
    return run_logged(["nix", "run", f"{flake}#crewship-verify", "--", "--config", str(verify)], env=environment)


def switch(document):
    """Write the host flake, then bootstrap.sh switches it: system, home, then crewship-verify (a failure rolls back)."""
    config = document["crewship"]
    unit = ansible_unit(config["home"])
    if unit:
        print(
            f"ship.sh switch: Ansible manages this host ({unit}). Take it over with Nix first: "
            "docs/agent-host-move.md#take-over-an-ansible-host-with-nix",
            file=sys.stderr,
        )
        return 1
    name = write_host_flake(document, source_flake())
    if not has_systemd():
        return switch_home_only(config, name)
    bootstrap = [str(ROOT / "blueprint/nix/bootstrap.sh"), "--user", config["user"], "--allow-build"]
    if os.geteuid() != 0:
        bootstrap = ["sudo", *([] if sys.stdin.isatty() else ["-n"]), *bootstrap]
    if not nix_ready():
        result = run_logged([*bootstrap, "--flake", f"path:{HOST_FLAKE}#{name}", "--nix-only"])
        if result:
            return result
    result = lock_host_flake()
    if result:
        return result
    return run_logged([*bootstrap, "--flake", f"path:{HOST_FLAKE}#{name}"])


GENERATION_FILES = (
    ("unit", "services/services.json", "storePath"),
    ("file", "etcFiles/etcFiles.json", "source"),
)


def generation_entries(path):
    """Units and /etc files of a system generation, and the files of a home generation, each with its store path."""
    entries = {}
    if path is None:
        return entries
    for kind, rel, field in GENERATION_FILES:
        index = path / rel
        if index.is_file():
            data = json.loads(index.read_text())
            data = data.get("entries", data)
            for key, value in data.items():
                if kind == "file" and not value.get("enable", True):
                    continue
                entries[f"{kind} /etc/{key}" if kind == "file" else f"unit {key}"] = value.get(field) or value.get("text", "")
    files = path / "home-files"
    if files.is_dir():
        for item in sorted(files.rglob("*")):
            if item.is_symlink() or item.is_file():
                target = os.readlink(item) if item.is_symlink() else item
                entries[f"home ~/{item.relative_to(files)}"] = str(target)
    return entries


def plan_diff(old, new):
    """+ added, - removed, ~ changed: one line each, sorted."""
    lines = []
    for key in sorted(old.keys() | new.keys()):
        if key not in old:
            lines.append(f"+ {key}")
        elif key not in new:
            lines.append(f"- {key}")
        elif old[key] != new[key]:
            lines.append(f"~ {key}")
    return lines


def current_generation(path):
    try:
        return Path(path).resolve(strict=True)
    except OSError:
        return None


def plan(document):
    """Build the host flake's system and home without switching, and list what a switch changes."""
    config = document["crewship"]
    if not nix_ready():
        print("plan: Nix is not installed yet; the first ship.sh switch installs it and switches everything.")
        return 0
    name = write_host_flake(document, source_flake())
    environment = nix_environment()
    if lock_host_flake():
        return 1
    flake = f"path:{HOST_FLAKE}"
    built = {}
    for kind, attr in (
        ("system", f"{flake}#systemConfigs.{name}"),
        ("home", f'{flake}#homeConfigurations."{config["user"]}@{name}".activationPackage'),
    ):
        result = subprocess.run(
            ["nix", "build", "--no-link", "--print-out-paths", attr],
            env=environment, capture_output=True, text=True,
        )
        if result.returncode:
            print(result.stderr, file=sys.stderr, end="")
            return result.returncode
        built[kind] = Path(result.stdout.split()[0])
    old_system = current_generation("/nix/var/nix/profiles/system-manager-profiles/system-manager")
    old_home = current_generation(Path(config["home"]) / ".local/state/nix/profiles/home-manager")
    lines = plan_diff(
        {**generation_entries(old_system), **generation_entries(old_home)},
        {**generation_entries(built["system"]), **generation_entries(built["home"])},
    )
    print("\n".join(lines) if lines else "No change: a switch keeps every unit and file.")
    print(f"{len(lines)} changes; ship.sh switch applies them.")
    return 0


def provision(document, check):
    home = Path(document["crewship"]["home"])
    if (home / RETIRED_STACK).exists():
        print(
            "Existing Supabase stack remains untouched: to remove it manually, stop the "
            "crewship-/flotilla-shared-supabase and worktree-env-seed user units, run "
            "~/oss-fleet/shared-supabase/node_modules/.bin/supabase stop --workdir "
            "~/oss-fleet/shared-supabase, then remove those units, the CLI shim and scripts; "
            "keep all Docker volumes. Use docs/project-databases.md for the replacement."
        )
    environment = {**os.environ, "ANSIBLE_CONFIG": str(ROOT / "blueprint/ansible/ansible.cfg")}
    install_log = os.environ.get("CREWSHIP_INSTALL_LOG")
    argv = [
        "ansible-playbook",
        "-i",
        str(ROOT / "blueprint/ansible/inventory.yml"),
        str(ROOT / "blueprint/ansible/site.yml"),
        "--extra-vars",
        json.dumps(document),
    ]
    if check:
        argv.append("--check")
    if (
        os.geteuid() != 0
        and subprocess.run(
            ["sudo", "-n", "true"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        ).returncode
    ):
        if not sys.stdin.isatty():
            raise ValueError(
                "sudo access required; run interactively to supply the become password"
            )
        argv.append("--ask-become-pass")
        install_log = None
    if install_log:
        with open(install_log, "a") as output:
            return subprocess.run(
                argv, cwd=ROOT, env=environment, stdout=output, stderr=subprocess.STDOUT
            ).returncode
    return subprocess.run(argv, cwd=ROOT, env=environment).returncode


def firstmate_memory_ready(config):
    if not config["profiles"]["firstmate"]:
        return True
    floor = int((ROOT / "blueprint/config/spawn-memory-floor-mb").read_text())
    try:
        available = next(
            int(line.split()[1]) // 1024
            for line in Path("/proc/meminfo").read_text().splitlines()
            if line.startswith("MemAvailable:")
        )
    except (OSError, ValueError, IndexError, StopIteration):
        print("Firstmate worker spawning: NOT READY; cannot read available RAM from /proc/meminfo.")
        return False
    ready = available >= floor
    print(
        f"Firstmate worker spawning: {'memory floor met' if ready else 'NOT READY'} "
        f"({available:,} MB available; {floor:,} MB required)."
    )
    if not ready:
        print(
            "Free memory or add RAM before starting workers. Swap does not count toward this floor."
        )
    return ready


def host_environment(config):
    home = Path(config["home"])
    return {
        **os.environ,
        "HOME": str(home),
        "PATH": str(home / ".local/bin") + ":/usr/local/bin:/usr/bin:/bin",
    }


def tool_checks(config, environment):
    tools = ["rex", "node", "bun", "uv", "git", "rg"]
    if config["profiles"].get("sgrep", False):
        tools.append("sgrep")
    if config["profiles"]["agents"]:
        tools += [
            "omp",
            "gh",
            "no-mistakes",
            "treehouse",
            "gws",
            "rtk",
            "gh-axi",
            "chrome-devtools-axi",
            "tasks-axi",
            "quota-axi",
            "lavish-axi",
            "acpx",
            "backpass",
        ]
    if config["profiles"]["development"]:
        tools += ["rustc", "cargo"]
    if config["profiles"].get("gateway"):  # off unless the host config turns it on
        tools.append("cloudflared")
    for name in tools:
        path = shutil.which(name, path=environment["PATH"])
        if not path:
            yield name, False, f"MISSING {name}"
            continue
        try:
            result = subprocess.run(
                [path, "version" if name == "rex" else "--version"],
                env=environment, capture_output=True, text=True, timeout=20,
            )
            if result.returncode:
                yield name, False, f"FAILED {name}: exit {result.returncode}"
            else:
                text = (result.stdout or result.stderr).splitlines()
                yield name, True, f"OK {name}: {text[0] if text else path}"
        except (OSError, subprocess.TimeoutExpired):
            yield name, False, f"FAILED {name}: version command unavailable or timed out"


def github_signed_in(environment):
    try:
        return (
            subprocess.run(
                ["gh", "auth", "status", "--hostname", "github.com"],
                env=environment,
                cwd=environment["HOME"],
                capture_output=True,
                timeout=20,
            ).returncode
            == 0
        )
    except (OSError, subprocess.TimeoutExpired):
        return False


def omp_signed_in(environment):
    try:
        probe = subprocess.run(
            ["omp", "models", "--json"],
            env=environment,
            cwd=environment["HOME"],
            capture_output=True,
            text=True,
            timeout=30,
        )
        models = json.loads(probe.stdout)["models"]
        return probe.returncode == 0 and isinstance(models, list) and bool(models)
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError):
        return False


def doctor(document):
    config = document["crewship"]
    environment = host_environment(config)
    checks = list(tool_checks(config, environment))
    failed = [name for name, ok, _ in checks if not ok]
    for _, _, message in checks:
        print(message)
    if config["profiles"]["agents"]:
        authenticated = github_signed_in(environment)
        print(
            "GitHub authentication: "
            + ("present" if authenticated else "manual gh auth login required")
        )
        print(
            "Provider access: authenticate OMP interactively; subscriptions/model availability are not inferred."
        )
    if config["start_services"]:
        print(
            "Native services: verify systemctl --user status rex.socket chrome-autoprune.timer as the operator."
        )
    memory_ready = firstmate_memory_ready(config)
    print(
        "Software checks: "
        + (
            "FAILED " + ", ".join(failed)
            if failed
            else "passed; authentication/network prerequisites are separate"
        )
    )
    return 1 if failed or not memory_ready else 0


def firstmate_checks(config, environment):
    pending = []
    if not config["profiles"]["firstmate"]:
        return pending
    home = Path(config["home"])
    if not (Path(config["workspace"]) / "firstmate/bin/fm-home-seed.sh").is_file():
        pending.append("Firstmate installation")
    if not (home / ".local/share/crewship/new-host-questions-done").is_file():
        pending.append("new-host questions")
    if not config["start_services"]:
        return pending
    runtime = f"/run/user/{os.getuid()}"
    environment = {
        **environment,
        "XDG_RUNTIME_DIR": runtime,
        "DBUS_SESSION_BUS_ADDRESS": f"unix:path={runtime}/bus",
    }
    try:
        service = subprocess.run(
            ["systemctl", "--user", "is-active", "--quiet", "rex.socket"],
            env=environment,
            capture_output=True,
            timeout=20,
        )
        if service.returncode:
            pending.append("Rex socket")
    except (OSError, subprocess.TimeoutExpired):
        pending.append("Rex socket")
    return pending


def firstmate_recovery_command(pending, launch):
    if "Rex socket" not in pending:
        return launch
    runtime = f"/run/user/{os.getuid()}"
    start_service = (
        f"XDG_RUNTIME_DIR={runtime} DBUS_SESSION_BUS_ADDRESS=unix:path={runtime}/bus "
        "systemctl --user start rex.socket"
    )
    return f"{launch} && {start_service}" if len(pending) > 1 else start_service


def setup_status(document, config_path):
    config = document["crewship"]
    command = shlex.join([str(ROOT / "ship.sh"), "switch", "--config", str(config_path)])
    resume = shlex.join([str(ROOT / "ship.sh"), "setup", "--config", str(config_path)])
    if pwd.getpwuid(os.getuid()).pw_name != config["user"]:
        resume = shlex.join(
            [
                "sudo",
                "-iu",
                config["user"],
                str(ROOT / "ship.sh"),
                "setup",
                "--config",
                str(config_path),
            ]
        )
        for section in ("Software", "Sign-ins", "Fleet ready"):
            print(f"{section}: unchecked; run: {resume}")
        return 1
    environment = host_environment(config)
    failed = [name for name, ok, _ in tool_checks(config, environment) if not ok]
    print(
        f"Software: missing or failed {', '.join(failed)}; run: {command}"
        if failed
        else "Software: ready"
    )
    missing = []
    if config["profiles"]["agents"]:
        if not github_signed_in(environment):
            gh = shlex.quote(shutil.which("gh", path=environment["PATH"]) or "gh")
            missing.append(f"{gh} auth login --hostname github.com --git-protocol https --web")
        if not omp_signed_in(environment):
            missing.append(shlex.quote(str(Path(config["home"]) / ".local/bin/omp")))
    print(f"Sign-ins: pending; run: {' && '.join(missing)}" if missing else "Sign-ins: ready")
    pending = firstmate_checks(config, environment)
    memory_ready = firstmate_memory_ready(config)
    if failed or missing:
        print(f"Fleet ready: no; finish the commands above, then run: {resume}")
    elif pending:
        command = firstmate_recovery_command(pending, command)
        print(f"Fleet ready: no ({', '.join(pending)}); run: {command}")
    elif not memory_ready:
        print(f"Fleet ready: no (memory floor); free memory or add RAM, then run: {resume}")
    elif not config["profiles"]["firstmate"]:
        print("Fleet ready: not enabled (worker-only profile)")
    else:
        print("Fleet ready: setup checks passed; a live agent task is not verified")
    return int(bool(failed or missing or pending or not memory_ready))


def dia_cookies_offer(document, config_path):
    """Offer the optional Dia cookie sync once, after `ssh mac` is set; own marker, separate from the new-host questions."""
    config = document["crewship"]
    if "mac_ssh" not in config or "dia_cookies" in config["mac_ssh"]:
        return 0
    home = Path(config["home"])
    marker = home / ".local/share/crewship/dia-cookies-offer-done"
    if marker.exists():
        return 0
    if (
        not sys.stdin.isatty()
        or os.environ.get("CI")
        or pwd.getpwuid(os.getuid()).pw_name != config["user"]
    ):
        print(
            "Dia cookie sync not offered (needs an interactive terminal); enable it later by setting "
            f"crewship.mac_ssh.dia_cookies to true in {config_path}"
        )
        return 0
    environment = host_environment(config)
    if not omp_signed_in(environment):
        print(
            "Dia cookie sync not offered: sign in to omp with /login, then rerun ship.sh switch interactively"
        )
        return 0
    try:
        reachable = (
            subprocess.run(
                ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "mac", "true"],
                env=environment,
                capture_output=True,
                timeout=30,
            ).returncode
            == 0
        )
    except (OSError, subprocess.TimeoutExpired):
        reachable = False
    if not reachable:
        print(
            "Dia cookie sync not offered: `ssh mac` does not work yet; rerun ship.sh switch interactively "
            f"once it does, or set crewship.mac_ssh.dia_cookies to true in {config_path}"
        )
        return 0
    prompt = (
        "Ask one short question: sync each Dia browser profile's cookies from the Mac to private "
        "files on this host every 30 minutes? If yes, set "
        f"crewship.mac_ssh.dia_cookies to true in {config_path}, follow "
        f"{ROOT / 'docs/security.md'}#optional-dia-cookie-sync, and never print cookie values."
    )
    argv = [home / ".local/bin/omp", prompt]
    if os.environ.get("CREWSHIP_INSTALL_LOG"):
        argv = [
            "script",
            "--quiet",
            "--return",
            "--command",
            shlex.join(map(str, argv)),
            "/dev/null",
        ]
    returncode = subprocess.run(
        argv, cwd=Path(config["workspace"]) / "firstmate", env=environment
    ).returncode
    if returncode:
        print(
            f"Dia cookie sync offer did not complete (omp exited {returncode}); rerun ship.sh switch interactively"
        )
        return returncode
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.touch()
    return 0


def questions(document, config_path):
    """Open Firstmate on omp to ask the operator the new-host move questions."""
    config = document["crewship"]
    command = shlex.join([str(ROOT / "ship.sh"), "switch", "--config", str(config_path)])
    home = Path(config["home"])
    environment = host_environment(config)
    marker = home / ".local/share/crewship/new-host-questions-done"
    if (
        not sys.stdin.isatty()
        or os.environ.get("CI")
        or pwd.getpwuid(os.getuid()).pw_name != config["user"]
    ):
        print(
            "New-host questions skipped (needs an interactive terminal); "
            f"rerun {command} interactively as {config['user']} to start them "
            f"(asked once, then {marker} records it)"
        )
        return 0
    if marker.exists():
        print(
            f"New-host questions already asked ({marker} exists); delete it and rerun "
            f"{command} interactively as {config['user']} to ask them again"
        )
        return 0
    omp = home / ".local/bin/omp"
    firstmate = Path(config["workspace"]) / "firstmate"
    if not omp_signed_in(environment):
        print(
            f"New-host questions not started: sign in to omp with /login (run omp as "
            f"{config['user']}), then rerun {command} interactively"
        )
        return 0
    source = f"the runbook {ROOT / 'docs/agent-host-move.md'}"
    checklist = config["firstmate"].get("checklist")
    if checklist:
        api = f"repos/{checklist['repo']}/contents/{checklist['path']}"
        try:
            readable = (
                subprocess.run(
                    ["gh", "api", api, "--silent"], env=environment, capture_output=True, timeout=20
                ).returncode
                == 0
            )
        except (OSError, subprocess.TimeoutExpired):
            readable = False
        if readable:
            source = (
                f"the operator's private checklist (read it with `gh api {api} "
                "-H 'Accept: application/vnd.github.raw'`; never copy its contents "
                "into a public repository)"
            )
        else:
            print(
                f"Checklist {checklist['repo']}:{checklist['path']} is not readable; using {source}"
            )
    prompt = (
        "Crewship software is installed on this host. Walk me through the new-host move "
        "decisions one question at a time, waiting for my answer before the next: which "
        "secondmate homes, services, tools and unpushed work to bring over from the old "
        f"host. Use {source} as the checklist."
    )
    if "github_board" not in config:
        prompt += (
            " Then ask one short question: turn on the optional GitHub board, which mirrors "
            f"Firstmate work to issues and a Project? If yes, follow {ROOT / 'docs/github-board.md'}."
        )
    if "board" not in config and config["profiles"]["development"]:
        prompt += (
            " Then ask one short question: turn on the crew board, a host-local message "
            f"board for agent-to-agent messages? If yes, follow {ROOT / 'docs/board.md'}."
        )
    if not config["profiles"].get("project_databases"):
        prompt += (
            " Then ask one short question: enable the optional per-project dev databases? "
            "It is off by default and needs Docker and Firstmate. "
            "If yes, set crewship.profiles.project_databases to true in "
            f"{config_path} and follow {ROOT / 'docs/project-databases.md'}."
        )
    argv = [omp, prompt]
    if os.environ.get("CREWSHIP_INSTALL_LOG"):
        argv = [
            "script",
            "--quiet",
            "--return",
            "--command",
            shlex.join(map(str, argv)),
            "/dev/null",
        ]
    returncode = subprocess.run(argv, cwd=firstmate, env=environment).returncode
    if returncode:
        print(
            f"New-host questions did not complete (omp exited {returncode}); rerun "
            f"{command} interactively as {config['user']} to ask them again"
        )
        return returncode
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.touch()
    return 0


def main():
    parser = argparse.ArgumentParser(prog="ship.sh", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    dock = commands.add_parser(
        "dock", help="create ignored host config for this login; never overwrite"
    )
    dock.add_argument("--user")
    dock.add_argument("--home")
    dock.add_argument("--container", action="store_true")
    dock.add_argument(
        "--with",
        dest="with_",
        action="append",
        metavar="NAMES",
        help="opt-in features to turn on, comma separated, instead of the checklist "
        f"(none for none): {', '.join(OPT_IN)}",
    )
    for name, text in (
        ("inspect", "check the host config against the schema; old config keys are rewritten once"),
        ("plan", "build the host flake without switching and list the units and files a switch changes"),
        (
            "switch",
            "write the host flake from the host config, switch it with Nix and run crewship-verify",
        ),
        ("chart", "replaced by plan"),
        ("launch", "replaced by switch"),
        ("survey", "check expected tools; old config keys are rewritten once"),
        (
            "setup",
            "report software, sign-ins and Firstmate readiness; rerun after each missing step",
        ),
    ):
        command = commands.add_parser(name, help=text)
        command.add_argument("--config", type=Path, default=None)
    args = parser.parse_args()
    if args.command == "dock":
        initialize(args)
        return 0
    # The legacy Ansible path stays reachable for a host returned to Ansible, until Ansible is deleted.
    undo = args.command == "launch" and os.environ.get("CREWSHIP_TAKEOVER_UNDO") == "1"
    if args.command in REPLACED and not undo:
        print(
            f"ship.sh {args.command} is replaced: Crewship installs with Nix now. Run "
            f"{shlex.join([str(ROOT / 'ship.sh'), REPLACED[args.command]])} instead (docs/install.md).",
            file=sys.stderr,
        )
        return 2
    path = args.config or (
        ROOT / ".local/host.yml"
        if args.command == "setup" or (ROOT / ".local/host.yml").exists()
        else ROOT / "blueprint/config/default.yml"
    )
    path = path.resolve()
    if args.command == "setup" and not path.is_file():
        if args.config:
            recovery = (
                f"restore the selected config with: ${{EDITOR:-nano}} {shlex.quote(str(path))}"
            )
        else:
            recovery = f"run: {shlex.join([str(ROOT / 'ship.sh'), 'dock'])}"
        print(f"Software: unchecked (missing config {path}); {recovery}")
        print(f"Sign-ins: unchecked; {recovery}")
        print(f"Fleet ready: no; {recovery}")
        return 1
    document = load_config(path)
    if args.command == "setup":
        return setup_status(document, path)
    if args.command == "inspect":
        print(f"Valid host configuration: {path}")
        return 0
    if args.command == "survey":
        return doctor(document)
    if args.command == "switch" and args.config is None and not (ROOT / ".local/host.yml").exists():
        raise ValueError(
            f"run {shlex.quote(str(ROOT / 'ship.sh'))} dock and review {ROOT / '.local/host.yml'} "
            "before switching, or pass an explicit --config"
        )
    if args.command == "plan":
        return plan(document)
    result = provision(document, False) if undo else switch(document)
    config = document["crewship"]
    if config["profiles"]["firstmate"]:
        if config["firstmate"]["url"] == STALE_FIRSTMATE_URL:
            print(
                f"WARNING: firstmate.url is the stale fork {STALE_FIRSTMATE_URL}; this host "
                "is not tracking upstream Firstmate. Move it with the steps in "
                f"{ROOT / 'docs/configuration.md'} (Moving off the old Firstmate fork).",
                file=sys.stderr,
            )
        if result == 0:
            if not firstmate_memory_ready(config):
                print(
                    "Software is installed, but Firstmate cannot start workers until the memory check passes."
                )
                return 1
            questions(document, path)
            dia_cookies_offer(document, path)
    return result

if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, jsonschema.ValidationError, subprocess.TimeoutExpired) as error:
        print(f"ship.sh: {error}", file=sys.stderr)
        sys.exit(1)
