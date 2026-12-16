"""Tests for nix/tests/verify_firewall.py and blueprint/maintenance/crewship-listen-watch.

Note: these pytest tests exercise the nftables verifier (verify_firewall.py) and
the listener-watch script (crewship-listen-watch) directly. The real Nix ruleset
generator (nix/system/firewall-ruleset.nix) is bounded-checked across all 35
combinations in nix/tests/golden.nix (firewall-bounded-check).
"""

from __future__ import annotations

import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "nix/tests"))

import verify_firewall  # noqa: E402

LISTEN_WATCH = ROOT / "blueprint/maintenance/crewship-listen-watch"


def _sample_ruleset(ssh_ports: list[int], *, tailscale: bool, ssh_on_tailnet_only: bool) -> str:
    ports = ", ".join(str(p) for p in sorted(set(ssh_ports)))
    ssh_rule = (
        f'    iifname "tailscale0" tcp dport {{ {ports} }} accept'
        if ssh_on_tailnet_only
        else f"    tcp dport {{ {ports} }} accept"
    )
    ts_rules = '    iifname "tailscale0" accept\n    udp dport 41641 accept\n' if tailscale else ""
    return (
        "table inet crewship_firewall\n"
        "delete table inet crewship_firewall\n"
        "table inet crewship_firewall {\n"
        "  chain input {\n"
        "    type filter hook input priority 0; policy drop;\n"
        '    iifname "lo" accept\n'
        "    ct state established,related accept\n"
        "    ip protocol icmp accept\n"
        "    ip6 nexthdr icmpv6 accept\n"
        "    ip6 saddr fe80::/10 udp sport 547 udp dport 546 accept\n"
        f"{ssh_rule}\n"
        f"{ts_rules}"
        "  }\n"
        "  chain output {\n"
        "    type filter hook output priority 0; policy accept;\n"
        "  }\n"
        "}\n"
    )


@pytest.mark.parametrize(
    ("ssh_ports", "tailscale", "ssh_on_tailnet_only"),
    [
        ([22], False, False),
        ([22], True, False),
        ([22], True, True),
        ([22, 2222], False, False),
        ([22, 2222], True, True),
        ([1, 65535], True, False),
    ],
)
def test_verify_firewall_accepts_valid_rulesets(
    ssh_ports: list[int], tailscale: bool, ssh_on_tailnet_only: bool
) -> None:
    ruleset = _sample_ruleset(
        ssh_ports, tailscale=tailscale, ssh_on_tailnet_only=ssh_on_tailnet_only
    )
    verify_firewall.verify_ruleset(
        ruleset,
        ssh_ports=ssh_ports,
        tailscale=tailscale,
        ssh_on_tailnet_only=ssh_on_tailnet_only,
    )


def test_verify_firewall_rejects_broken_rulesets() -> None:
    good_no_ts = _sample_ruleset([22, 2222], tailscale=False, ssh_on_tailnet_only=False)
    good_ts = _sample_ruleset([22, 2222], tailscale=True, ssh_on_tailnet_only=True)

    # 1. Dropping SSH port 2222 when Tailscale is off must fail tailnet SSH reachability.
    missing_port = good_no_ts.replace("{ 22, 2222 }", "{ 22 }")
    with pytest.raises(AssertionError, match="2222/tcp"):
        verify_firewall.verify_ruleset(
            missing_port, ssh_ports=[22, 2222], tailscale=False, ssh_on_tailnet_only=False
        )

    # 2. Putting a drop on tailscale0 before accept must fail tailnet SSH reachability.
    drop_before = good_ts.replace(
        '    iifname "tailscale0" tcp dport { 22, 2222 } accept',
        '    iifname "tailscale0" drop\n    iifname "tailscale0" tcp dport { 22, 2222 } accept',
    )
    with pytest.raises(AssertionError, match="tailscale0 evaluated to 'drop'"):
        verify_firewall.verify_ruleset(
            drop_before, ssh_ports=[22, 2222], tailscale=True, ssh_on_tailnet_only=True
        )

    # 3. Default-accept input policy must fail.
    open_policy = good_ts.replace("policy drop;", "policy accept;")
    with pytest.raises(AssertionError, match="input chain policy must be drop"):
        verify_firewall.verify_ruleset(
            open_policy, ssh_ports=[22, 2222], tailscale=True, ssh_on_tailnet_only=True
        )

    # 4. Missing 41641/udp when tailscale=True must fail.
    missing_wg = good_ts.replace("    udp dport 41641 accept\n", "")
    with pytest.raises(AssertionError, match="41641/udp"):
        verify_firewall.verify_ruleset(
            missing_wg, ssh_ports=[22, 2222], tailscale=True, ssh_on_tailnet_only=True
        )

    # 5. Missing DHCPv6 reply accept rule must fail.
    missing_dhcpv6 = good_ts.replace(
        "    ip6 saddr fe80::/10 udp sport 547 udp dport 546 accept\n", ""
    )
    with pytest.raises(AssertionError, match="DHCPv6"):
        verify_firewall.verify_ruleset(
            missing_dhcpv6, ssh_ports=[22, 2222], tailscale=True, ssh_on_tailnet_only=True
        )


def _run_listen_watch(
    tmp_path: Path, ss_output: str, env_extra: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    ss_stub = bin_dir / "ss"
    ss_stub.write_text(f"#!/bin/sh\ncat <<'EOF'\n{ss_output}EOF\n")
    ss_stub.chmod(ss_stub.stat().st_mode | stat.S_IXUSR)
    logger_stub = bin_dir / "logger"
    logger_stub.write_text("#!/bin/sh\nexit 0\n")
    logger_stub.chmod(logger_stub.stat().st_mode | stat.S_IXUSR)

    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", **env_extra}
    return subprocess.run([str(LISTEN_WATCH)], env=env, capture_output=True, text=True)


def test_listen_watch_allows_ssh_and_tailnet_and_flags_public_listener(tmp_path: Path) -> None:
    allowed_ss = (
        "tcp LISTEN 0 128 127.0.0.1:20240 0.0.0.0:*\n"
        "tcp LISTEN 0 128 [::1]:8767 [::]:*\n"
        "tcp LISTEN 0 128 0.0.0.0:22 0.0.0.0:*\n"
        "tcp LISTEN 0 128 [::]:22 [::]:*\n"
        "tcp LISTEN 0 128 100.64.0.1:22 0.0.0.0:*\n"
        "udp UNCONN 0 0 0.0.0.0:41641 0.0.0.0:*\n"
        "udp UNCONN 0 0 [::]:41641 [::]:*\n"
        "tcp LISTEN 0 128 [fd7a:115c:a1e0::1]:53 [::]:*\n"
        "udp UNCONN 0 0 0.0.0.0%eno1:68 0.0.0.0:*\n"
        "udp UNCONN 0 0 [fe80::1]%eno1:546 [::]:*\n"
    )
    ok = _run_listen_watch(
        tmp_path / "ok",
        allowed_ss,
        {
            "CREWSHIP_TAILSCALE_ENABLED": "1",
            "CREWSHIP_TAILNET_ADDRESS": "100.64.0.1",
            "CREWSHIP_SSH_PORTS": "22",
            "CREWSHIP_SSH_TAILNET_ONLY": "0",
        },
    )
    assert ok.returncode == 0, ok.stdout + ok.stderr

    # With sshOnTailnetOnly=1, 0.0.0.0:22 must be flagged.
    ts_only = _run_listen_watch(
        tmp_path / "tsonly",
        "tcp LISTEN 0 128 0.0.0.0:22 0.0.0.0:*\n",
        {
            "CREWSHIP_TAILSCALE_ENABLED": "1",
            "CREWSHIP_TAILNET_ADDRESS": "100.64.0.1",
            "CREWSHIP_SSH_PORTS": "22",
            "CREWSHIP_SSH_TAILNET_ONLY": "1",
        },
    )
    assert ts_only.returncode == 1
    assert "0.0.0.0:22" in ts_only.stderr

    # With Tailscale on and tailnetAddress unset, Tailscale 100.x sockets are allowed.
    ts_unset = _run_listen_watch(
        tmp_path / "tsunset",
        "tcp LISTEN 0 128 100.64.0.1:5000 0.0.0.0:*\n",
        {
            "CREWSHIP_TAILSCALE_ENABLED": "1",
            "CREWSHIP_TAILNET_ADDRESS": "",
            "CREWSHIP_SSH_PORTS": "22",
        },
    )
    assert ts_unset.returncode == 0, ts_unset.stdout + ts_unset.stderr

    # Unexpected public listener is flagged.
    bad = _run_listen_watch(
        tmp_path / "bad",
        allowed_ss + "tcp LISTEN 0 128 0.0.0.0:8080 0.0.0.0:*\n",
        {
            "CREWSHIP_TAILSCALE_ENABLED": "1",
            "CREWSHIP_TAILNET_ADDRESS": "100.64.0.1",
            "CREWSHIP_SSH_PORTS": "22",
        },
    )
    assert bad.returncode == 1
    assert "0.0.0.0:8080" in bad.stderr

    # With Tailscale off, 41641/udp is unexpected and must be flagged.
    ts_off = _run_listen_watch(
        tmp_path / "tsoff",
        "udp UNCONN 0 0 0.0.0.0:41641 0.0.0.0:*\n",
        {"CREWSHIP_TAILSCALE_ENABLED": "0", "CREWSHIP_TAILNET_ADDRESS": ""},
    )
    assert ts_off.returncode == 1
    assert "0.0.0.0:41641" in ts_off.stderr

    # Extra allowed patterns via file preserve backslashes and multiple lines.
    extra_file = tmp_path / "extra.txt"
    extra_file.write_text("^192\\.168\\.1\\.5:8080$\n^10\\.0\\.0\\.2:9000$\n")
    extra_ok = _run_listen_watch(
        tmp_path / "extra",
        "tcp LISTEN 0 128 192.168.1.5:8080 0.0.0.0:*\ntcp LISTEN 0 128 10.0.0.2:9000 0.0.0.0:*\n",
        {
            "CREWSHIP_TAILSCALE_ENABLED": "0",
            "CREWSHIP_EXTRA_ALLOWED_FILE": str(extra_file),
        },
    )
    assert extra_ok.returncode == 0, extra_ok.stdout + extra_ok.stderr
