"""Bounded formal-verification and regression tests for safe host firewall setup.

Intent: Crewship host setup enables UFW safely (allowing SSH ports and, when
Tailscale is enabled, tailscale0 and 41641/udp first, then enabling UFW), and
verify stops when no firewall is active on a host that starts services.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
FIREWALL_TASKS = ROOT / "blueprint/ansible/tasks/firewall.yml"
VERIFY_TASKS = ROOT / "blueprint/ansible/tasks/verify.yml"

FAKE_UFW = """import json
import os
import sys
from pathlib import Path

state_path = Path(os.environ["FAKE_UFW_STATE"])
log_path = Path(os.environ["FAKE_UFW_LOG"])
drop_rule = os.environ.get("FAKE_UFW_DROP_RULE", "")

state = json.loads(state_path.read_text())
args = sys.argv[1:]

with log_path.open("a") as fh:
    fh.write(json.dumps({
        "args": args,
        "rules_before": list(state["rules"]),
        "active_before": state["active"],
        "incoming_before": state["incoming"],
    }) + "\\n")

if args == ["status", "verbose"]:
    if not state["active"]:
        print("Status: inactive")
    else:
        print("Status: active")
        print(f"Default: {state['incoming']} (incoming), {state['outgoing']} (outgoing), disabled (routed)")
elif args == ["status"]:
    print("Status: active" if state["active"] else "Status: inactive")
elif args == ["show", "added"]:
    print("Added user rules (see 'ufw status' for running firewall):")
    for rule in state["rules"]:
        print(f"ufw {rule}")
elif args[:1] == ["allow"]:
    if "comment" in args:
        idx = args.index("comment")
        rule = " ".join(args[:idx])
    else:
        rule = " ".join(args)
    if drop_rule and drop_rule in rule:
        print("Rule added")
    elif rule in state["rules"]:
        print("Skipping adding existing rule")
    else:
        state["rules"].append(rule)
        state_path.write_text(json.dumps(state))
        print("Rule added")
elif args == ["default", "deny", "incoming"]:
    state["incoming"] = "deny"
    state_path.write_text(json.dumps(state))
    print("Default incoming policy changed to 'deny'")
elif args == ["default", "allow", "outgoing"]:
    state["outgoing"] = "allow"
    state_path.write_text(json.dumps(state))
    print("Default outgoing policy changed to 'allow'")
elif args == ["--force", "enable"]:
    state["active"] = True
    state_path.write_text(json.dumps(state))
    print("Firewall is active and enabled on system startup")
else:
    print(f"unexpected ufw args: {args}", file=sys.stderr)
    sys.exit(2)
"""

FAKE_SSHD = """import os
import sys

if sys.argv[1:] == ["-T"]:
    for line in os.environ.get("FAKE_SSHD_LINES", "").splitlines():
        print(line)
    sys.exit(0)
sys.exit(1)
"""


def _write_fake_tool(bin_dir: Path, name: str, script_source: str) -> None:
    impl = bin_dir / f"_{name}.py"
    impl.write_text(script_source)
    wrapper = bin_dir / name
    wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{impl}" "$@"\n')
    wrapper.chmod(wrapper.stat().st_mode | stat.S_IXUSR)


def _make_fake_bin(
    case_dir: Path,
    *,
    active: bool,
    incoming: str,
    outgoing: str,
    rules: list[str],
    sshd_lines: list[str] | None,
) -> tuple[Path, Path, Path]:
    bin_dir = case_dir / "bin"
    bin_dir.mkdir(parents=True)
    state_path = case_dir / "ufw_state.json"
    log_path = case_dir / "ufw_log.jsonl"
    state_path.write_text(
        json.dumps({"active": active, "incoming": incoming, "outgoing": outgoing, "rules": list(rules)})
    )
    log_path.write_text("")

    _write_fake_tool(bin_dir, "ufw", FAKE_UFW)

    if sshd_lines is not None:
        _write_fake_tool(bin_dir, "sshd", FAKE_SSHD)

    return bin_dir, state_path, log_path


def _run_playbook(tmp_path: Path, plays: list[dict], *extra_args: str) -> subprocess.CompletedProcess[str]:
    playbook = tmp_path / "playbook.yml"
    playbook.write_text(yaml.safe_dump(plays))
    return subprocess.run(
        [str(Path(sys.executable).parent / "ansible-playbook"), "-i", "localhost,", str(playbook), *extra_args],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )


def _firewall_play(
    bin_dir: Path,
    state_path: Path,
    log_path: Path,
    *,
    tailscale: bool,
    sshd_lines: list[str] | None,
    drop_rule: str = "",
) -> dict:
    path_env = f"{bin_dir}:{os.environ['PATH']}"
    env = {
        "PATH": path_env,
        "FAKE_UFW_STATE": str(state_path),
        "FAKE_UFW_LOG": str(log_path),
        "FAKE_UFW_DROP_RULE": drop_rule,
        "FAKE_SSHD_LINES": "\n".join(sshd_lines or []),
    }
    return {
        "hosts": "localhost",
        "connection": "local",
        "gather_facts": False,
        "environment": env,
        "vars": {
            "ansible_become": False,
            "crewship_cfg": {"profiles": {"tailscale": tailscale}},
        },
        "tasks": [
            {"ansible.builtin.import_tasks": str(FIREWALL_TASKS)},
        ],
    }


SSH_PORT_CASES = [
    ("absent_sshd", None, [22]),
    ("default_22", ["port 22"], [22]),
    ("custom_2222", ["port 2222"], [2222]),
    ("multi_22_2222", ["port 22", "port 2222", "port 22"], [22, 2222]),
    ("mixed_invalid", ["port 0", "port 70000", "port abc", "port 2200"], [2200]),
]

INITIAL_STATES = [
    ("inactive", False, "allow", "allow"),
    ("active_allow", True, "allow", "allow"),
    ("active_deny", True, "deny", "allow"),
]


@pytest.mark.parametrize(("port_name", "sshd_lines", "expected_ports"), SSH_PORT_CASES)
def test_firewall_bounded_order_invariant(
    tmp_path: Path, port_name: str, sshd_lines: list[str] | None, expected_ports: list[int]
):
    """Bounded check across all 30 combinations of SSH ports, Tailscale, and initial UFW state.

    Rule: for every combination of detected SSH ports, Tailscale profile, and
    initial UFW state, firewall.yml never sets default-deny incoming or enables
    UFW unless every required SSH port allow rule (and tailscale0 + 41641/udp
    when Tailscale is enabled) is already present in UFW rules.
    """
    plays = []
    cases = []
    for tailscale in (False, True):
        for state_name, active, incoming, outgoing in INITIAL_STATES:
            case_id = f"{port_name}_ts{int(tailscale)}_{state_name}"
            case_dir = tmp_path / case_id
            initial_rules: list[str] = []
            if state_name == "active_deny":
                initial_rules = [f"allow {p}/tcp" for p in expected_ports]
                if tailscale:
                    initial_rules.extend(["allow in on tailscale0", "allow 41641/udp"])
            bin_dir, state_path, log_path = _make_fake_bin(
                case_dir,
                active=active,
                incoming=incoming,
                outgoing=outgoing,
                rules=initial_rules,
                sshd_lines=sshd_lines,
            )
            plays.append(
                _firewall_play(
                    bin_dir,
                    state_path,
                    log_path,
                    tailscale=tailscale,
                    sshd_lines=sshd_lines,
                )
            )
            cases.append((case_id, expected_ports, tailscale, state_name, state_path, log_path))

    result = _run_playbook(tmp_path, plays)
    assert result.returncode == 0, result.stdout + result.stderr

    for case_id, expected_ports, tailscale, state_name, state_path, log_path in cases:
        required_rules = {f"allow {p}/tcp" for p in expected_ports}
        if tailscale:
            required_rules.update({"allow in on tailscale0", "allow 41641/udp"})

        entries = [json.loads(line) for line in log_path.read_text().splitlines() if line.strip()]
        for entry in entries:
            args = entry["args"]
            if args in (["default", "deny", "incoming"], ["--force", "enable"]):
                rules_before = set(entry["rules_before"])
                assert required_rules.issubset(rules_before), (
                    f"{case_id}: {args} ran before required rules were present "
                    f"(missing={required_rules - rules_before}, log={entries})"
                )

        final_state = json.loads(state_path.read_text())
        assert final_state["active"] is True, case_id
        assert final_state["incoming"] == "deny", case_id
        assert final_state["outgoing"] == "allow", case_id
        assert required_rules.issubset(set(final_state["rules"])), case_id
        if not tailscale:
            assert "allow in on tailscale0" not in final_state["rules"], case_id
            assert "allow 41641/udp" not in final_state["rules"], case_id
        if state_name == "active_deny":
            mutating = [
                e["args"] for e in entries if e["args"] in (["default", "deny", "incoming"], ["--force", "enable"])
            ]
            assert mutating == [], f"{case_id}: already-active firewall should not re-enable or reset defaults"


@pytest.mark.parametrize(
    ("tailscale", "drop_rule"),
    [
        (False, "allow 22/tcp"),
        (True, "allow in on tailscale0"),
    ],
)
def test_firewall_refuses_to_enable_when_allow_rule_is_missing(tmp_path: Path, tailscale: bool, drop_rule: str):
    bin_dir, state_path, log_path = _make_fake_bin(
        tmp_path / "case",
        active=False,
        incoming="allow",
        outgoing="allow",
        rules=[],
        sshd_lines=["port 22"],
    )
    play = _firewall_play(
        bin_dir,
        state_path,
        log_path,
        tailscale=tailscale,
        sshd_lines=["port 22"],
        drop_rule=drop_rule,
    )
    result = _run_playbook(tmp_path, [play])
    assert result.returncode != 0, result.stdout + result.stderr
    assert "Refusing to enable ufw" in result.stdout

    entries = [json.loads(line)["args"] for line in log_path.read_text().splitlines() if line.strip()]
    assert ["default", "deny", "incoming"] not in entries
    assert ["--force", "enable"] not in entries
    final_state = json.loads(state_path.read_text())
    assert final_state["active"] is False


def test_firewall_idempotent_and_check_mode_safe(tmp_path: Path):
    bin_dir, state_path, log_path = _make_fake_bin(
        tmp_path / "case",
        active=False,
        incoming="allow",
        outgoing="allow",
        rules=[],
        sshd_lines=["port 2222"],
    )
    play = _firewall_play(bin_dir, state_path, log_path, tailscale=True, sshd_lines=["port 2222"])

    check_run = _run_playbook(tmp_path, [play], "--check")
    assert check_run.returncode == 0, check_run.stdout + check_run.stderr
    assert "changed=0" in check_run.stdout
    assert json.loads(state_path.read_text())["active"] is False

    first_run = _run_playbook(tmp_path, [play])
    assert first_run.returncode == 0, first_run.stdout + first_run.stderr
    assert "changed=0" not in first_run.stdout
    assert json.loads(state_path.read_text())["active"] is True

    second_run = _run_playbook(tmp_path, [play])
    assert second_run.returncode == 0, second_run.stdout + second_run.stderr
    assert "changed=0" in second_run.stdout


@pytest.mark.parametrize(
    ("manage_services", "ufw_active", "ufw_present", "expect_ok"),
    [
        (True, True, True, True),
        (True, False, True, False),
        (True, False, False, False),
        (False, False, False, True),
    ],
)
def test_verify_stops_when_firewall_is_inactive(
    tmp_path: Path,
    manage_services: bool,
    ufw_active: bool,
    ufw_present: bool,
    expect_ok: bool,
):
    verify_doc = yaml.safe_load(VERIFY_TASKS.read_text())
    verify_block = next(task["block"] for task in verify_doc if "block" in task)
    firewall_verify_tasks = [
        task for task in verify_block if task.get("name") in {"Check host firewall status", "Assert the host firewall is active"}
    ]
    assert len(firewall_verify_tasks) == 2

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    env = {"PATH": str(bin_dir)}
    if ufw_present:
        state_path = tmp_path / "ufw_state.json"
        log_path = tmp_path / "ufw_log.jsonl"
        state_path.write_text(json.dumps({"active": ufw_active, "incoming": "deny", "outgoing": "allow", "rules": []}))
        log_path.write_text("")
        _write_fake_tool(bin_dir, "ufw", FAKE_UFW)
        env["FAKE_UFW_STATE"] = str(state_path)
        env["FAKE_UFW_LOG"] = str(log_path)

    play = {
        "hosts": "localhost",
        "connection": "local",
        "gather_facts": False,
        "environment": env,
        "vars": {
            "ansible_become": False,
            "crewship_manage_services": manage_services,
        },
        "tasks": firewall_verify_tasks,
    }
    result = _run_playbook(tmp_path, [play])
    if expect_ok:
        assert result.returncode == 0, result.stdout + result.stderr
    else:
        assert result.returncode != 0, result.stdout + result.stderr
        assert "No active host firewall detected" in result.stdout
