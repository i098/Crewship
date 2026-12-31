#!/usr/bin/env python3
"""Pre-push and pre-queue PR check for Crewship branches.

scripts/check_pr.py BODY_FILE [--base origin/main] [--head HEAD] [--ui | --no-ui] [--title TITLE]
scripts/check_pr.py --pre-queue [BODY_FILE] [--base origin/main] [--head HEAD] [--title TITLE]
"""

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

from check_pr_body import (
    COMMIT_REMEDY,
    TEMPLATE,
    answers_errors,
    changes_ui,
    check_issue_reference,
    check_screenshots,
    closing_keyword_errors,
    commit_messages,
    git,
    sections,
)

TYPES = "build|chore|ci|docs|feat|fix|perf|refactor|revert|style|test"
SUBJECT = re.compile(rf"(?:{TYPES})(?:\([a-z0-9][a-z0-9._/-]*\))?!?: \S.*")
PIPELINE = re.compile(r"no-mistakes\([a-z]+\): \S.*")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
PLAN = re.compile(r"\s{0,3}(?:[-*] )?\**Review plan\**:\**\s*\S", re.I)

NIX_SYSTEM = "x86_64-linux"
CORE_NIX_CHECKS = ("bad-host-assertions", "host-contract", "golden-agent", "golden-fleet")
CI_NIX_CHECKS = (
    "ci-invariants",
    "ci-forgejo-check-secrets",
    "ci-forgejo-secrets",
    "ci-home-legacy-units",
)
NIX_EXACT_CHECKS = {
    "nix/system/ci.nix": (False, CI_NIX_CHECKS),
    "nix/system/ci-system.nix": (False, CI_NIX_CHECKS),
    "nix/system/ci-lib.nix": (False, CI_NIX_CHECKS),
    "nix/home/ci.nix": (False, CI_NIX_CHECKS),
    "nix/tests/ci-checks.nix": (False, CI_NIX_CHECKS),
    "nix/system/memory-caps.nix": (False, ("memory-caps",)),
    "nix/system/memory-caps-lib.nix": (False, ("memory-caps",)),
    "nix/system/tmp-hardening.nix": (False, ("tmp-hardening", "tmp-inode-guard")),
    "nix/system/firewall-ruleset.nix": (False, ("firewall-bounded-check",)),
    "nix/tests/verify_firewall.py": (False, ("firewall-bounded-check",)),
    "nix/system/rust-ram-disk.nix": (False, ("rust-ram-disk",)),
    "nix/system/blaze.nix": (False, ("blaze-ram-cache", "blaze-patched", "blaze-prune-slow-disk")),
    "nix/system/worker-caps-system.nix": (False, ("worker-caps",)),
    "nix/home/worker-caps.nix": (False, ("worker-caps",)),
    "nix/system/agents-system.nix": (
        False,
        ("agent-area", "native-units-check", "infinitary-update-right", "key-sweep", "firstmate-idmap-guards"),
    ),
    "nix/system/agents.nix": (
        False,
        ("agent-area", "native-units-check", "infinitary-update-right", "key-sweep", "firstmate-idmap-guards"),
    ),
    "nix/home/agents.nix": (
        False,
        (
            "agent-area",
            "native-units-check",
            "workspace-guard-check",
            "token-suggestions-removal",
            "omp-as-pi-finds-omp",
            "firstmate-idmap-guards",
            "golden-agent",
            "golden-fleet",
        ),
    ),
    "nix/home/crew.nix": (
        False,
        ("host-contract", "home-rollback", "shell-rc-from-programs-bash", "golden-agent", "golden-fleet"),
    ),
    "nix/home/messaging.nix": (False, ("omp-desk-lookup", "golden-fleet")),
    "nix/home/tools.nix": (False, ("tools-on-path", "golden-fleet")),
    "nix/home/desktop.nix": (False, ("native-units-check", "golden-fleet")),
    "nix/home/edge.nix": (False, ("native-units-check", "golden-fleet")),
    "nix/home/guards.nix": (False, ("native-units-check", "golden-fleet")),
    "nix/system/desktop-system.nix": (False, ("native-units-check", "golden-fleet")),
    "nix/system/edge.nix": (False, ("native-units-check", "golden-fleet")),
    "nix/system/edge-system.nix": (False, ("native-units-check", "golden-fleet")),
    "nix/system/guards-system.nix": (False, ("native-units-check", "golden-fleet")),
    "nix/home/base.nix": (False, ("golden-agent", "golden-fleet")),
    "nix/system/base.nix": (True, CORE_NIX_CHECKS),
    "nix/system/host.nix": (True, CORE_NIX_CHECKS),
    "nix/system/nixos.nix": (True, CORE_NIX_CHECKS),
    "nix/tests/golden.nix": (True, CORE_NIX_CHECKS),
    "nix/tests/system-manager-backups.nix": (False, ("system-manager-backups",)),
    "nix/tests/blaze-prune-slow-disk.nix": (False, ("blaze-prune-slow-disk",)),
    "nix/tests/nixos-vm.nix": (False, ("nixos-host",)),
    "nix/tests/smoke.nix": (True, ()),
}
QUALITY_ENV = {
    "DO_NOT_TRACK": "1",
    "FALLOW_UPDATE_CHECK": "off",
    "SENTRUX_SKIP_GRAMMAR_DOWNLOAD": "1",
}
OUTPUT_TAIL_LINES = 20

PYTHON_TEST_PREFIX = "tests/"
CONFIG_SMOKE_PATHS = (
    "blueprint/config/",
    "blueprint/containers/",
    "scripts/ship.py",
    "scripts/provisions.py",
    "ship.sh",
    "tests/test_configuration.py",
    "tests/test_herdr_patch.py",
    "tests/test_token_suggestions_install.py",
    "pyproject.toml",
    "uv.lock",
)
DESK_TEST_PATHS = (
    "apps/imessage/",
    "tests/test_imessage_session.py",
    "tests/test_imessage_v2.py",
    "tests/test_imessage_smoke.py",
    "tests/test_rex_status_screen.py",
    "nix/pkgs/omp.nix",
    "nix/pkgs/bun.nix",
    "nix/pkgs/locks/npm/",
)
RUNTIME_SMOKE_PATHS = (
    "tests/project-databases-smoke.sh",
    "tests/test_project_databases.py",
    "tests/test_removed_backend.py",
    "tests/test_configuration.py",
    "tests/test_provisions.py",
    "compose.yml",
    "scripts/provisions.py",
)
CREWBOARD_PATHS = ("apps/crewboard/",)
CONTAINER_SMOKE_PATHS = (
    "Dockerfile",
    ".dockerignore",
    ".devcontainer/",
    "compose.yml",
    "tests/container-smoke.sh",
    "blueprint/",
    "nix/pkgs/",
    "scripts/",
    "ship.sh",
)


def touches(changed, paths):
    return any(path == prefix or path.startswith(prefix) for path in changed for prefix in paths)


def touched_python_tests(changed):
    return tuple(path for path in changed if path.startswith(PYTHON_TEST_PREFIX) and path.endswith(".py"))


def test_commands(changed):
    commands = []
    python_tests = touched_python_tests(changed)
    if python_tests:
        commands.append(
            (
                "pytest",
                ["uv", "run", "--locked", "--only-group", "dev", "pytest", "-q", *python_tests],
                None,
                1800,
            )
        )
    if touches(changed, CONFIG_SMOKE_PATHS):
        commands.extend(
            (
                (
                    "config-token-suggestions",
                    ["uv", "run", "--locked", "--only-group", "dev", "pytest", "-q", "tests/test_token_suggestions_install.py"],
                    None,
                    900,
                ),
                (
                    "config-herdr-patch",
                    ["uvx", "--python", "3.9", "pytest", "tests/test_herdr_patch.py"],
                    None,
                    900,
                ),
                ("config-smokes", ["bash", "blueprint/config/omp-as-pi/test.sh"], None, 120),
                ("config-default", ["./ship.sh", "inspect", "--config", "blueprint/config/default.yml"], None, 180),
                ("config-container", ["./ship.sh", "inspect", "--config", "blueprint/containers/crewship.container.yml"], None, 180),
            )
        )
    if touches(changed, DESK_TEST_PATHS):
        commands.append(
            (
                "desk-tests",
                [
                    "uv", "run", "--locked", "--only-group", "dev", "pytest", "-q",
                    "tests/test_imessage_session.py", "tests/test_imessage_v2.py",
                    "tests/test_imessage_smoke.py", "tests/test_rex_status_screen.py",
                ],
                {"FM_DESK_SMOKE_STRICT": "1"},
                1200,
            )
        )
    if touches(changed, RUNTIME_SMOKE_PATHS):
        commands.append(("runtime-smoke", ["bash", "tests/project-databases-smoke.sh"], None, 1200))
    if touches(changed, CREWBOARD_PATHS):
        commands.extend(
            (
                ("crewboard-build", ["cargo", "build", "--locked"], None, 900),
                ("crewboard-test", ["cargo", "test", "--locked"], None, 900),
                ("crewboard-clippy", ["cargo", "clippy", "--locked", "--all-targets", "--", "-D", "warnings"], None, 900),
            )
        )
    if touches(changed, CONTAINER_SMOKE_PATHS):
        commands.append(("container-smoke", ["bash", "tests/container-smoke.sh"], None, 2700))
    return commands


def check_commits(subjects):
    errors = []
    for subject in subjects:
        if PIPELINE.fullmatch(subject):
            continue
        if len(subject) > 100:
            errors.append(f"Commit subject is over 100 characters: {subject}")
        elif not SUBJECT.fullmatch(subject) or subject.endswith("."):
            errors.append(
                f"Commit subject is not '<type>(<scope>): <text>' with no final period: {subject}"
            )
    return errors


def prose(body):
    fence, lines = "", []
    for line in body.splitlines():
        marker = FENCE.match(line)
        if fence:
            if marker and marker[1][0] == fence[0] and len(marker[1]) >= len(fence):
                fence = ""
        elif marker:
            fence = marker[1]
        else:
            lines.append(line)
    return lines


def check_body(body, ui):
    lines = prose(body)
    errors = check_issue_reference(body)
    if not any(PLAN.match(line) for line in lines):
        errors.append("Add a 'Review plan: <how a reviewer checks this>' line to the body.")
    if ui:
        errors.extend(check_screenshots(sections(body)))
    return errors


def is_nix_path(path):
    return path.startswith("nix/") or path.startswith("flake.") or path == ".github/workflows/nix.yml"


def pkg_check_name(path, root=None):
    name = None
    if re.fullmatch(r"nix/pkgs/[^/]+\.nix", path):
        name = Path(path).stem
    elif re.fullmatch(r"nix/pkgs/locks/npm/[^/]+\.json", path):
        name = Path(path).stem
    elif re.fullmatch(r"nix/pkgs/locks/[^/]+\.Cargo\.lock", path):
        name = Path(path).name.removesuffix(".Cargo.lock")
    if name is None:
        return None
    if root is not None and not (root / f"nix/pkgs/{name}.nix").exists():
        return None
    return name


def select_nix_checks(paths, root=None):
    flake_eval = False
    checks = set()
    for path in paths:
        if not is_nix_path(path):
            continue
        if path in NIX_EXACT_CHECKS:
            needs_eval, names = NIX_EXACT_CHECKS[path]
            flake_eval = flake_eval or needs_eval
            checks.update(names)
        elif path.startswith("nix/pkgs/blaze-x86_64-linux/"):
            checks.update(("blaze-offline", "blaze-patched"))
        elif path.startswith("nix/tests/model/"):
            checks.add("pull-model")
        elif (pkg := pkg_check_name(path, root)):
            checks.add(pkg)
        else:
            flake_eval = True
    return flake_eval, tuple(sorted(checks))


def changed_files(base, head="HEAD"):
    out = git("diff", "--name-only", "--no-renames", "--no-relative", f"{base}...{head}")
    return [line for line in out.splitlines() if line]


def nix_commands(changed, root):
    flake_eval, names = select_nix_checks(changed, root)
    commands = []
    if flake_eval:
        commands.append(("nix-eval", ["nix", "flake", "check", "--no-build"], None, 1800))
    if names:
        targets = [f".#checks.{NIX_SYSTEM}.{name}" for name in names]
        commands.append(("nix-build", ["nix", "build", "--no-link", "--print-build-logs", *targets], None, 2700))
    return commands


def build_pre_queue_commands(base, changed, root):
    return [
        ("changelog", ["uv", "run", "--locked", "--only-group", "dev", "towncrier", "check", "--compare-with", base], None, 60),
        ("ruff", ["uv", "run", "--locked", "--only-group", "dev", "ruff", "check", "."], None, 60),
        ("sentrux", ["bun", "blueprint/config/omp-quality-gate.ts"], QUALITY_ENV, 60),
        ("fallow", ["fallow", "audit", "--base", base], QUALITY_ENV, 120),
        ("ratchet", ["ratchet", "check", "--ci", "--base", base], QUALITY_ENV, 120),
        *test_commands(changed),
        *nix_commands(changed, root),
    ]


def collect_gate_failures(results):
    failures = []
    for name, error in results:
        if not error:
            continue
        failures.append(error if error.startswith(f"{name}:") else f"{name}: {error}")
    return failures


def run_command_check(name, cmd, *, cwd, env=None, timeout=120):
    full_env = {**os.environ, **env} if env else None
    try:
        result = subprocess.run(
            cmd, cwd=cwd, env=full_env, text=True, capture_output=True, timeout=timeout
        )
    except FileNotFoundError:
        return f"{name}: command not found: {cmd[0]}"
    except OSError as error:
        return f"{name}: cannot run {cmd[0]}: {error}"
    except subprocess.TimeoutExpired:
        return f"{name}: timed out after {timeout}s"
    if result.returncode == 0:
        return None
    output = "\n".join(part.strip() for part in (result.stdout, result.stderr) if part.strip())
    tail = "\n".join(output.splitlines()[-OUTPUT_TAIL_LINES:])
    return f"{name}: exited {result.returncode}\n{tail}" if tail else f"{name}: exited {result.returncode}"


def report_status(name, error):
    label = "FAIL" if error else "PASS"
    print(f"[{label}] {name}")


def run_pre_queue_checks(base, head, root):
    if git("rev-parse", head).strip() != git("rev-parse", "HEAD").strip():
        return [f"pre-queue: check out {head} before running --pre-queue (external checks read HEAD)."]
    changed = changed_files(base, head)
    answers = answers_errors(base, head, TEMPLATE.read_text(), each_commit=True)
    answer_err = "\n".join(answers) if answers else None
    report_status("pr.d", answer_err)
    results = [("pr.d", answer_err)]
    commands = build_pre_queue_commands(base, changed, root)
    for name, cmd, env, timeout in commands:
        err = run_command_check(name, cmd, cwd=root, env=env, timeout=timeout)
        report_status(name, err)
        results.append((name, err))
    if not any(name.startswith("nix-") for name, *_ in commands):
        print("[SKIP] nix (no Nix files changed)")
    return collect_gate_failures(results)


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("body_file", nargs="?", help="PR body file, or - for stdin")
    parser.add_argument("--base", default="origin/main")
    parser.add_argument("--head", default="HEAD")
    parser.add_argument("--title", default="", help="pull request title to check")
    parser.add_argument("--pre-queue", action="store_true", help="run all batch checks locally")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--ui", action="store_true", help="force the screenshot check")
    group.add_argument("--no-ui", action="store_true", help="skip the screenshot check")
    args = parser.parse_args()
    if not args.pre_queue and args.body_file is None:
        parser.error("body_file is required unless --pre-queue is set")
    return args


def main():
    args = parse_args()
    body = None
    if args.body_file is not None:
        body = sys.stdin.read() if args.body_file == "-" else Path(args.body_file).read_text()
    try:
        messages = commit_messages(args.base, args.head)
        subjects = [message.split("\n", 1)[0] for message in messages]
        ui = args.ui or (not args.no_ui and changes_ui(args.base, head=args.head))
        root = Path(git("rev-parse", "--show-toplevel").strip())
    except subprocess.CalledProcessError as error:
        print(error.stderr.strip() or f"git failed for base {args.base}", file=sys.stderr)
        return 2
    errors = (
        check_commits(subjects)
        + closing_keyword_errors(messages, remedy=COMMIT_REMEDY)
        + closing_keyword_errors([args.title], "Title")
    )
    if body is not None:
        errors.extend(check_body(body, ui))
    elif args.pre_queue and args.ui:
        errors.append("--ui requires BODY_FILE to check screenshots.")
    if args.pre_queue:
        errors.extend(run_pre_queue_checks(args.base, args.head, root))
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print("Pre-queue checks passed." if args.pre_queue else "PR is ready to open.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
