"""Tests for nix/tests/verify_firewall.py and blueprint/maintenance/crewship-{listen-watch,firewall-load,firewall-release,sshd-reload}.

Note: these pytest tests exercise the nftables verifier (verify_firewall.py) and
the maintenance scripts (crewship-listen-watch, crewship-firewall-load,
crewship-firewall-release, and crewship-sshd-reload) directly. The real Nix ruleset generator
(nix/system/firewall-ruleset.nix) is bounded-checked across all 35 combinations
in nix/tests/golden.nix (firewall-bounded-check).
"""

from __future__ import annotations

import importlib.util
import itertools
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "verify_firewall", ROOT / "nix/tests/verify_firewall.py"
)
verify_firewall = importlib.util.module_from_spec(_spec)
# dataclasses resolves its string annotations through sys.modules[cls.__module__].
sys.modules[_spec.name] = verify_firewall
_spec.loader.exec_module(verify_firewall)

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

    port_range = tmp_path / "ip_local_port_range"
    port_range.write_text("32768\t60999\n")

    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "CREWSHIP_LOCAL_PORT_RANGE_FILE": str(port_range),
        **env_extra,
    }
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

    # The Nix proof VM's systemd-timesyncd held an unconnected NTP client socket on a kernel ephemeral port at each
    # poll and failed the watch. UDP in the ephemeral range is skipped; a TCP listener on the same port still counts,
    # and so does UDP outside the range.
    ntp_client = _run_listen_watch(
        tmp_path / "ntpclient",
        "udp UNCONN 0 0 *:48913 *:*\nudp UNCONN 0 0 0.0.0.0:34760 0.0.0.0:*\n",
        {"CREWSHIP_TAILSCALE_ENABLED": "0", "CREWSHIP_SSH_PORTS": "22"},
    )
    assert ntp_client.returncode == 0, ntp_client.stdout + ntp_client.stderr
    tcp_ephemeral = _run_listen_watch(
        tmp_path / "tcpephemeral",
        "tcp LISTEN 0 128 0.0.0.0:48913 0.0.0.0:*\nudp UNCONN 0 0 0.0.0.0:5353 0.0.0.0:*\n",
        {"CREWSHIP_TAILSCALE_ENABLED": "0", "CREWSHIP_SSH_PORTS": "22"},
    )
    assert tcp_ephemeral.returncode == 1
    assert "0.0.0.0:48913" in tcp_ephemeral.stderr
    assert "0.0.0.0:5353" in tcp_ephemeral.stderr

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


FIREWALL_LOAD = ROOT / "blueprint" / "maintenance" / "crewship-firewall-load"
FIREWALL_RELEASE = ROOT / "blueprint" / "maintenance" / "crewship-firewall-release"
SSHD_RELOAD = ROOT / "blueprint" / "maintenance" / "crewship-sshd-reload"


def _write_exec(path: Path, body: str) -> Path:
    path.write_text(body)
    path.chmod(0o755)
    return path


def _run_firewall_load(
    case_dir: Path,
    *,
    network_active: bool = True,
    sys_state: str = "running",
    ssh_ports: str = "22",
    ruleset_text: str = "table inet crewship_firewall {}\n",
    accepted_text: str | None = None,
    sshd_t_out: str = "port 22\n",
    sshd_t_rc: int = 0,
    sshd_present: bool = True,
    ss_out: str = "",
    ssh_socket_active: bool = False,
    ssh_socket_enabled: bool = False,
    ssh_socket_listen: str = "",
    ufw_active: bool = False,
):
    case_dir.mkdir(parents=True, exist_ok=True)
    bin_dir = case_dir / "bin"
    bin_dir.mkdir(exist_ok=True)
    log_file = case_dir / "calls.log"
    ruleset = case_dir / "crewship-firewall.nft"
    ruleset.write_text(ruleset_text)
    accepted = case_dir / "state" / "firewall-accepted.nft"
    if accepted_text is not None:
        accepted.parent.mkdir(parents=True, exist_ok=True)
        accepted.write_text(accepted_text)

    nft_bin = _write_exec(
        bin_dir / "nft",
        f'#!/bin/sh\necho "nft $*" >> {log_file}\n',
    )
    ss_bin = _write_exec(
        bin_dir / "ss",
        f"#!/bin/sh\ncat <<'EOF'\n{ss_out}EOF\n",
    )
    systemctl_bin = _write_exec(
        bin_dir / "systemctl",
        f"""#!/bin/sh
echo "systemctl $*" >> {log_file}
case "$1" in
  is-system-running)
    echo "{sys_state}"
    case "{sys_state}" in
      running) exit 0 ;;
      *) exit 1 ;;
    esac
    ;;
  is-active)
    if [ "$3" = "network.target" ] && [ "{1 if network_active else 0}" = "1" ]; then
      exit 0
    fi
    if [ "$3" = "ssh.socket" ] && [ "{1 if ssh_socket_active else 0}" = "1" ]; then
      exit 0
    fi
    exit 3
    ;;
  is-enabled)
    if [ "$3" = "ssh.socket" ] && [ "{1 if ssh_socket_enabled else 0}" = "1" ]; then
      exit 0
    fi
    exit 1
    ;;
  show)
    cat <<'EOF'
{ssh_socket_listen}EOF
    exit 0
    ;;
esac
exit 0
""",
    )
    sshd_bin = ""
    if sshd_present:
        sshd_bin = str(
            _write_exec(
                bin_dir / "sshd",
                f"""#!/bin/sh
echo "sshd $*" >> {log_file}
if [ "$1" = "-T" ]; then
  cat <<'EOF'
{sshd_t_out}EOF
  exit {sshd_t_rc}
fi
exit 0
""",
            )
        )
    ufw_bin = str(
        _write_exec(
            bin_dir / "ufw",
            f"""#!/bin/sh
echo "ufw $*" >> {log_file}
if [ "$1" = "status" ]; then
  echo "Status: {"active" if ufw_active else "inactive"}"
fi
exit 0
""",
        )
    )
    ufw_init = _write_exec(bin_dir / "ufw-init", f'#!/bin/sh\necho "ufw-init $*" >> {log_file}\n')

    env = {
        **os.environ,
        "CREWSHIP_SSH_PORTS": ssh_ports,
        "CREWSHIP_FIREWALL_RULESET": str(ruleset),
        "CREWSHIP_FIREWALL_ACCEPTED": str(accepted),
        "CREWSHIP_NFT_BIN": str(nft_bin),
        "CREWSHIP_SS_BIN": str(ss_bin),
        "CREWSHIP_SYSTEMCTL_BIN": str(systemctl_bin),
        "CREWSHIP_SSHD_BIN": sshd_bin,
        "CREWSHIP_UFW_BIN": ufw_bin,
        "CREWSHIP_UFW_INIT": str(ufw_init),
    }
    proc = subprocess.run([str(FIREWALL_LOAD)], env=env, capture_output=True, text=True)
    calls = log_file.read_text().splitlines() if log_file.exists() else []
    return proc, calls, accepted


def test_firewall_load_reads_the_ports_of_openssh_10_6(tmp_path: Path):
    """Bug (NixOS VM release gate): OpenSSH 10.6 prints `sshd -T` keywords as written (`Port 22`, real output of
    nixpkgs openssh-10.6p2), and the lower-case match refused every ruleset with "returned no ports"."""
    p, calls, accepted = _run_firewall_load(
        tmp_path / "allowed", ssh_ports="22", sshd_t_out="Port 22\nAddressFamily any\nListenAddress 0.0.0.0:22\n"
    )
    assert p.returncode == 0, p.stderr
    assert any(c.startswith("nft -f ") for c in calls)
    assert accepted.exists()

    p, calls, _ = _run_firewall_load(tmp_path / "refused", ssh_ports="22", sshd_t_out="Port 2222\n")
    assert p.returncode == 1
    assert "2222" in p.stderr
    assert not any(c.startswith("nft ") for c in calls)


def test_firewall_load_script_matrix(tmp_path: Path):
    """Rule (crewship-firewall-load header): no boot and no switch loads a ruleset that misses a port SSH listens on."""
    # 1. Switch, accepted port, UFW off.
    p, calls, accepted = _run_firewall_load(tmp_path / "sw_ok_ufw_off", ufw_active=False)
    assert p.returncode == 0, p.stderr
    assert any(c.startswith("nft -f ") and c.endswith("crewship-firewall.nft") for c in calls)
    assert accepted.exists()
    assert "ufw-init force-stop" not in calls

    # 2. Switch, accepted port, UFW on -> UFW's rules stopped only AFTER nft -f, and UFW stays enabled.
    p, calls, accepted = _run_firewall_load(tmp_path / "sw_ok_ufw_on", ufw_active=True)
    assert p.returncode == 0, p.stderr
    nft_idx = next(i for i, c in enumerate(calls) if c.startswith("nft -f "))
    assert nft_idx < calls.index("ufw-init force-stop")
    assert "ufw disable" not in calls
    assert accepted.exists()

    # 3. Switch, refused port from sshd -T -> no nft load, old accepted copy kept, UFW untouched.
    p, calls, accepted = _run_firewall_load(
        tmp_path / "sw_refuse_cfg",
        ssh_ports="22",
        sshd_t_out="port 2222\n",
        accepted_text="# old accepted\n",
        ufw_active=True,
    )
    assert p.returncode == 1
    assert "2222" in p.stderr
    assert not any(c.startswith("nft ") for c in calls)
    assert "ufw-init force-stop" not in calls
    assert accepted.read_text() == "# old accepted\n"

    # 4. Switch, sshd -T fails -> fails closed.
    p, calls, _ = _run_firewall_load(
        tmp_path / "sw_sshd_err", sshd_t_rc=1, sshd_t_out="bad config\n"
    )
    assert p.returncode == 1
    assert not any(c.startswith("nft ") for c in calls)

    # 5. Switch, live sshd listener on non-allowed port -> refused.
    p, calls, _ = _run_firewall_load(
        tmp_path / "sw_live_refuse",
        ssh_ports="22",
        ss_out='LISTEN 0 128 0.0.0.0:2222 0.0.0.0:* users:(("sshd",pid=100,fd=3))\n',
    )
    assert p.returncode == 1
    assert "2222" in p.stderr
    assert not any(c.startswith("nft ") for c in calls)

    # 6. Switch, loopback ssh -R / X11 forwarded ports on sshd do NOT cause refusal.
    p, calls, _ = _run_firewall_load(
        tmp_path / "sw_loopback_tunnel",
        ssh_ports="22",
        ss_out=(
            'LISTEN 0 128 0.0.0.0:22 0.0.0.0:* users:(("sshd",pid=100,fd=3))\n'
            'LISTEN 0 128 127.0.0.1:6010 0.0.0.0:* users:(("sshd",pid=101,fd=8))\n'
            'LISTEN 0 128 [::1]:6010 [::]:* users:(("sshd",pid=101,fd=9))\n'
        ),
    )
    assert p.returncode == 0, p.stderr
    assert any(c.startswith("nft -f ") for c in calls)

    # 7. Switch, port held only by ssh.socket (systemd owner, no sshd process yet): refused when missing, accepted when present.
    p, calls, _ = _run_firewall_load(
        tmp_path / "sw_socket_refuse",
        ssh_ports="22",
        ssh_socket_active=True,
        ssh_socket_listen="Listen=[::]:2222 (Stream)\n",
    )
    assert p.returncode == 1
    assert "2222" in p.stderr
    assert not any(c.startswith("nft ") for c in calls)

    p, calls, _ = _run_firewall_load(
        tmp_path / "sw_socket_ok",
        ssh_ports="22 2222",
        ssh_socket_active=True,
        ssh_socket_listen="Listen=[::]:2222 (Stream)\nListen=127.0.0.1:9999 (Stream)\n",
    )
    assert p.returncode == 0, p.stderr
    assert any(c.startswith("nft -f ") for c in calls)

    # 8. Early boot (network.target not active) after a refused switch loads last accepted copy and skips sshd -T.
    p, calls, accepted = _run_firewall_load(
        tmp_path / "boot_accepted",
        network_active=False,
        sys_state="starting",
        ruleset_text="# refused new ruleset\n",
        accepted_text="# last accepted ruleset\n",
        sshd_t_rc=1,
    )
    assert p.returncode == 0, p.stderr
    assert any(c == f"nft -f {accepted}" for c in calls)
    assert not any(c.startswith("sshd ") for c in calls)

    # 8b. Boot with no accepted copy: ssh.socket is enabled but has not started yet, and a drop-in moved it to 2222.
    p, calls, accepted = _run_firewall_load(
        tmp_path / "boot_socket_not_started",
        network_active=False,
        sys_state="starting",
        ssh_ports="22",
        sshd_t_out="port 22\n",
        ssh_socket_enabled=True,
        ssh_socket_listen="Listen=[::]:2222 (Stream)\n",
        ufw_active=True,
    )
    assert p.returncode == 1
    assert "2222" in p.stderr
    assert not any(c.startswith("nft ") for c in calls)
    assert not accepted.exists()
    assert "ufw-init force-stop" not in calls

    # 9. Switch while system is still 'starting' (late boot / cloud-init, network.target active) MUST still check SSH ports.
    p, calls, accepted = _run_firewall_load(
        tmp_path / "switch_during_boot_refused",
        network_active=True,
        sys_state="starting",
        ssh_ports="22",
        sshd_t_out="port 2222\n",
        accepted_text="# prior accepted\n",
        ufw_active=True,
    )
    assert p.returncode == 1
    assert "2222" in p.stderr
    assert not any(c.startswith("nft ") for c in calls)
    assert "ufw-init force-stop" not in calls
    assert accepted.read_text() == "# prior accepted\n"


def _ssh_ports(ruleset: str) -> set[int]:
    match = re.search(r"tcp dport \{ ([0-9, ]+) \} accept", ruleset)
    return {int(p) for p in match.group(1).split(", ")} if match else set()


def _ufw_stubs(bin_dir: Path) -> tuple[Path, Path]:
    """ufw and ufw-init stand-ins that keep UFW's state in $STATE_DIR, following Ubuntu's ufw 0.36.2.

    ufw.enabled is ENABLED=yes in /etc/ufw/ufw.conf, ufw.running is UFW's rules in the kernel,
    ufw.rules is the saved user rules as 'ufw show added' prints them, comments kept, without 'ufw '.
    'ufw-init start' does nothing when UFW is disabled or already running, and otherwise applies
    /etc/ufw/sysctl.conf, which sets log_martians to 0. 'ufw-init force-stop' removes the running
    rules and keeps ENABLED. 'ufw allow' saves the rule with its comment, and fails with 'Could not
    update running firewall' when UFW is enabled but not running. 'ufw show added' prints the saved
    rules. ufw.start-fails, ufw.status-fails and ufw.allow-fails make that command fail.
    """
    ufw_init = _write_exec(
        bin_dir / "ufw-init",
        """#!/bin/sh
case "$1" in
  start)
    [ -f "$STATE_DIR/ufw.enabled" ] || exit 0
    [ ! -f "$STATE_DIR/ufw.running" ] || exit 0
    [ ! -f "$STATE_DIR/ufw.start-fails" ] || exit 1
    touch "$STATE_DIR/ufw.running"
    echo 0 > "$STATE_DIR/log_martians"
    ;;
  force-stop) rm -f "$STATE_DIR/ufw.running" ;;
  *) exit 2 ;;
esac
""",
    )
    ufw = _write_exec(
        bin_dir / "ufw",
        """#!/bin/sh
case "$1" in
  status)
    [ ! -f "$STATE_DIR/ufw.status-fails" ] || exit 1
    if [ -f "$STATE_DIR/ufw.running" ]; then echo "Status: active"; else echo "Status: inactive"; fi
    ;;
  show)
    [ "$2" = added ] || exit 2
    echo "Added user rules (see 'ufw status' for running firewall):"
    if [ -s "$STATE_DIR/ufw.rules" ]; then sed 's/^/ufw /' "$STATE_DIR/ufw.rules"; else echo "(None)"; fi
    ;;
  allow)
    [ ! -f "$STATE_DIR/ufw.allow-fails" ] || exit 1
    shift
    rule=allow
    while [ $# -gt 0 ] && [ "$1" != comment ]; do rule="${rule:+$rule }$1"; shift; done
    [ $# -eq 0 ] || rule="$rule comment '$2'"
    echo "$rule" >> "$STATE_DIR/ufw.rules"
    if [ -f "$STATE_DIR/ufw.enabled" ] && [ ! -f "$STATE_DIR/ufw.running" ]; then
      echo "ERROR: Could not update running firewall" >&2
      exit 1
    fi
    ;;
  disable) rm -f "$STATE_DIR/ufw.enabled" "$STATE_DIR/ufw.running" ;;
  *) exit 2 ;;
esac
""",
    )
    return ufw, ufw_init


def _nft_stub(bin_dir: Path) -> Path:
    """nft stand-in: $STATE_DIR/loaded.nft is table inet crewship_firewall in the kernel."""
    return _write_exec(
        bin_dir / "nft",
        """#!/bin/sh
case "$1 $2" in
  "-f "*) cp "$2" "$STATE_DIR/loaded.nft" ;;
  "add table") [ -f "$STATE_DIR/loaded.nft" ] || : > "$STATE_DIR/loaded.nft" ;;
  "list table") [ -f "$STATE_DIR/loaded.nft" ] ;;
  "delete table") [ -f "$STATE_DIR/loaded.nft" ] || exit 1; rm "$STATE_DIR/loaded.nft" ;;
  *) exit 2 ;;
esac
""",
    )


def _sysctl_stub(bin_dir: Path) -> Path:
    return _write_exec(
        bin_dir / "sysctl",
        """#!/bin/sh
[ "$1 $2" = "-q -p" ] || exit 2
sed -n 's/^net.ipv4.conf.all.log_martians = //p' "$3" > "$STATE_DIR/log_martians"
""",
    )


def _sshd_stub(bin_dir: Path, port: int) -> Path:
    return _write_exec(bin_dir / "sshd", f'#!/bin/sh\n[ "$1" = "-T" ] && echo "port {port}"\n')


# The lockdown file base.nix writes when crewship.lockdown.sysctl is on.
LOCKDOWN_SYSCTL = (
    "fs.suid_dumpable = 0\n"
    "net.ipv4.conf.all.log_martians = 1\n"
    "net.ipv4.conf.default.log_martians = 1\n"
)


def test_firewall_load_bounded_event_sequences(tmp_path: Path):
    """Bounded check of the rules in the headers of crewship-firewall-load and crewship-firewall-release:

    'No boot and no switch loads a ruleset that misses a port SSH listens on, and from
    the first accepted ruleset until a switch drops crewship-firewall.service, every
    boot and every switch has one loaded. UFW stays enabled, so a host with UFW
    enabled always runs UFW or the Crewship table.'
    'After it runs in a system generation without crewship-firewall.service, no Crewship
    firewall state remains, UFW runs when it is enabled, UFW allows each SSH port that its
    saved rules do not name, from where the table allowed it, and Crewship's lockdown sysctl
    values are in force.'

    Exercises the real scripts across every sequence of 1..3 events from {boot,
    switch_during_boot (network.target active, system starting), switch_later
    (network.target active, system running), drop (a switch by this version's
    bootstrap.sh or crewship-pull to a generation without crewship-firewall.service),
    drop_old (the same switch by an older crewship-pull, which has no release)}, each
    switch with the live SSH port either allowed or missing, with UFW enabled and running
    at the start or never enabled. sshd listens on 2222, and UFW's saved rules allow only
    22, as on a 0.4 host that allowed 22 before Nix moved sshd. A boot runs with
    the port list of the last switch, because that is the unit file it starts from. A boot
    clears the kernel's rules, starts UFW when it is enabled, as ufw.service does, sets
    log_martians to 1, as crewship-sysctl.service does after ufw.service, and then runs
    the load when the unit exists. A drop leaves the table loaded, as a live switch did:
    system-manager never runs the stop command of a unit it removed. Every switch by this
    version then runs the release with --if-unmanaged.
    """
    events = [
        ("boot", False, "starting", True),
        ("switch_during_boot_ok", True, "starting", True),
        ("switch_during_boot_bad", True, "starting", False),
        ("switch_later_ok", True, "running", True),
        ("switch_later_bad", True, "running", False),
        ("drop", True, "running", True),
        ("drop_old", True, "running", True),
    ]
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    nft_bin = _nft_stub(bin_dir)
    ufw_bin, ufw_init_bin = _ufw_stubs(bin_dir)
    ss_bin = _write_exec(bin_dir / "ss", "#!/bin/sh\nexit 0\n")
    sshd_bin = _sshd_stub(bin_dir, 2222)
    sysctl_bin = _sysctl_stub(bin_dir)
    lockdown_sysctl = tmp_path / "98-crew-harden-2.conf"
    lockdown_sysctl.write_text(LOCKDOWN_SYSCTL)
    systemctl_bin = _write_exec(
        bin_dir / "systemctl",
        """#!/bin/sh
case "$1" in
  is-system-running)
    echo "$SIM_SYS_STATE"
    [ "$SIM_SYS_STATE" = "running" ] && exit 0 || exit 1
    ;;
  is-active)
    if [ "$3" = "network.target" ] && [ "$SIM_NET_ACTIVE" = "1" ]; then exit 0; fi
    exit 3
    ;;
  is-enabled) exit 1 ;;
esac
exit 0
""",
    )

    checked = 0
    for ufw_on in (False, True):
        for length in (1, 2, 3):
            for seq in itertools.product(events, repeat=length):
                case_dir = tmp_path / f"seq_{int(ufw_on)}_{checked}"
                state_dir = case_dir / "state"
                state_dir.mkdir(parents=True)
                enabled = state_dir / "ufw.enabled"
                running = state_dir / "ufw.running"
                rules = state_dir / "ufw.rules"
                if ufw_on:
                    enabled.touch()
                    running.touch()
                    rules.write_text("allow 22/tcp\n")
                martians = state_dir / "log_martians"
                martians.write_text("1\n")
                ruleset = case_dir / "crewship-firewall.nft"
                accepted = state_dir / "firewall-accepted.nft"
                loaded = state_dir / "loaded.nft"
                unit = case_dir / "crewship-firewall.service"
                # The host starts on a generation with the unit and a valid ruleset in /etc.
                unit.write_text("[Service]\n")
                ruleset.write_text(
                    _sample_ruleset([22, 2222], tailscale=False, ssh_on_tailnet_only=False)
                )
                ports_ok = True
                ever_accepted = False

                def host_state() -> tuple:
                    return tuple(
                        f.read_text() if f.exists() else None
                        for f in (loaded, accepted, enabled, running, rules, martians)
                    )

                for step_idx, (kind, net_active, sys_state, port_ok) in enumerate(seq):
                    where = f"ufw_on={ufw_on} {[e[0] for e in seq]} step {step_idx}"
                    env = {
                        **os.environ,
                        "STATE_DIR": str(state_dir),
                        "SIM_NET_ACTIVE": "1" if net_active else "0",
                        "SIM_SYS_STATE": sys_state,
                        "CREWSHIP_SSH_PORTS": "22 2222" if ports_ok else "22",
                        "CREWSHIP_FIREWALL_RULESET": str(ruleset),
                        "CREWSHIP_FIREWALL_ACCEPTED": str(accepted),
                        "CREWSHIP_FIREWALL_UNIT": str(unit),
                        "CREWSHIP_NFT_BIN": str(nft_bin),
                        "CREWSHIP_SS_BIN": str(ss_bin),
                        "CREWSHIP_SYSTEMCTL_BIN": str(systemctl_bin),
                        "CREWSHIP_SSHD_BIN": str(sshd_bin),
                        "CREWSHIP_UFW_BIN": str(ufw_bin),
                        "CREWSHIP_UFW_INIT": str(ufw_init_bin),
                        "CREWSHIP_SYSCTL_BIN": str(sysctl_bin),
                        "CREWSHIP_LOCKDOWN_SYSCTL": str(lockdown_sysctl),
                    }
                    had_accepted = accepted.exists()
                    if kind == "boot":
                        loaded.unlink(missing_ok=True)
                        running.unlink(missing_ok=True)
                        subprocess.run([str(ufw_init_bin), "start"], env=env, check=True)
                        martians.write_text("1\n")
                    elif kind in ("drop", "drop_old"):
                        unit.unlink(missing_ok=True)
                        ever_accepted = False
                        if kind == "drop":
                            _assert_release_after_drop(env, where, state_dir, ufw_on, had_accepted)
                    else:
                        unit.write_text("[Service]\n")
                        ports_ok = port_ok
                        env["CREWSHIP_SSH_PORTS"] = "22 2222" if ports_ok else "22"
                        ruleset.write_text(
                            f"# step {step_idx}\n"
                            + _sample_ruleset(
                                [22, 2222] if port_ok else [22],
                                tailscale=False,
                                ssh_on_tailnet_only=False,
                            )
                        )
                    if unit.exists():
                        expect_load = ports_ok or (kind == "boot" and had_accepted)
                        loaded_before = loaded.read_text() if loaded.exists() else None
                        running_before = running.exists()
                        proc = subprocess.run(
                            [str(FIREWALL_LOAD)], env=env, capture_output=True, text=True
                        )
                        if kind != "boot":
                            state_before_release = host_state()
                            release = subprocess.run(
                                [str(FIREWALL_RELEASE), "--if-unmanaged"],
                                env=env,
                                capture_output=True,
                                text=True,
                            )
                            assert release.returncode == 0, f"{where}: {release.stderr}"
                            assert host_state() == state_before_release, (
                                f"{where}: release changed a generation that has the unit"
                            )
                        loaded_after = loaded.read_text() if loaded.exists() else None
                        if expect_load:
                            assert proc.returncode == 0, f"{where}: {proc.stderr}"
                            assert loaded_after == accepted.read_text()
                            assert not running.exists(), f"{where}: UFW still runs beside the table"
                            ever_accepted = True
                        else:
                            assert proc.returncode == 1, f"{where}: refused load exited 0"
                            assert loaded_after == loaded_before, (
                                f"{where}: refused load changed the loaded ruleset"
                            )
                            assert running.exists() == running_before, (
                                f"{where}: UFW state changed on refused load"
                            )

                    _assert_host_invariants(where, state_dir, ufw_on, ever_accepted)
                checked += 1
    assert checked == 798


def _assert_release_after_drop(
    env: dict[str, str], where: str, state_dir: Path, ufw_on: bool, had_accepted: bool
) -> None:
    proc = subprocess.run(
        [str(FIREWALL_RELEASE), "--if-unmanaged"], env=env, capture_output=True, text=True
    )
    assert proc.returncode == 0, f"{where}: {proc.stderr}"
    assert not (state_dir / "loaded.nft").exists(), (
        f"{where}: table left after its unit was dropped"
    )
    assert not (state_dir / "firewall-accepted.nft").exists(), (
        f"{where}: accepted copy left after its unit was dropped"
    )
    assert (state_dir / "ufw.running").exists() == ufw_on, f"{where}: UFW is not running"
    if ufw_on and had_accepted:
        assert (
            "allow 2222/tcp comment 'Crewship SSH'"
            in (state_dir / "ufw.rules").read_text().splitlines()
        ), f"{where}: UFW came back without the SSH port"


def _assert_host_invariants(where: str, state_dir: Path, ufw_on: bool, ever_accepted: bool) -> None:
    loaded = state_dir / "loaded.nft"
    if loaded.exists():
        assert 2222 in _ssh_ports(loaded.read_text()), (
            f"{where}: loaded a ruleset that misses SSH port 2222"
        )
    if ever_accepted:
        assert loaded.exists(), f"{where}: no ruleset loaded after one was accepted"
    assert (state_dir / "ufw.enabled").exists() == ufw_on, f"{where}: UFW's ENABLED setting changed"
    if ufw_on:
        assert loaded.exists() or (state_dir / "ufw.running").exists(), (
            f"{where}: UFW is enabled, but neither UFW nor the Crewship table runs"
        )
    assert (state_dir / "log_martians").read_text() == "1\n", f"{where}: log_martians is not 1"


def _run_firewall_release(
    case_dir: Path,
    *,
    accepted_text: str | None,
    sshd_port: int = 2222,
    ufw_rules: str = "allow 22/tcp\n",
    table_loaded: bool = True,
    fails: tuple[str, ...] = (),
    nft_bin: str | None = None,
) -> tuple[subprocess.CompletedProcess, Path]:
    """Run crewship-firewall-release --if-unmanaged on a host whose generation has just lost the unit.

    UFW is enabled but stopped, and the Crewship table is loaded when an accepted copy exists and
    table_loaded is set. fails names the UFW commands that fail: start, status or allow.
    """
    bin_dir = case_dir / "bin"
    state_dir = case_dir / "state"
    bin_dir.mkdir(parents=True)
    state_dir.mkdir()
    ufw_bin, ufw_init_bin = _ufw_stubs(bin_dir)
    (state_dir / "ufw.enabled").touch()
    (state_dir / "ufw.rules").write_text(ufw_rules)
    (state_dir / "log_martians").write_text("1\n")
    for command in fails:
        (state_dir / f"ufw.{command}-fails").touch()
    accepted = state_dir / "firewall-accepted.nft"
    if accepted_text is not None:
        accepted.write_text(accepted_text)
        if table_loaded:
            (state_dir / "loaded.nft").write_text(accepted_text)
    lockdown_sysctl = case_dir / "98-crew-harden-2.conf"
    lockdown_sysctl.write_text(LOCKDOWN_SYSCTL)
    env = {
        **os.environ,
        "STATE_DIR": str(state_dir),
        "CREWSHIP_FIREWALL_ACCEPTED": str(accepted),
        "CREWSHIP_FIREWALL_UNIT": str(case_dir / "crewship-firewall.service"),
        "CREWSHIP_NFT_BIN": nft_bin or str(_nft_stub(bin_dir)),
        "CREWSHIP_SSHD_BIN": str(_sshd_stub(bin_dir, sshd_port)),
        "CREWSHIP_UFW_BIN": str(ufw_bin),
        "CREWSHIP_UFW_INIT": str(ufw_init_bin),
        "CREWSHIP_SYSCTL_BIN": str(_sysctl_stub(bin_dir)),
        "CREWSHIP_LOCKDOWN_SYSCTL": str(lockdown_sysctl),
    }
    proc = subprocess.run(
        [str(FIREWALL_RELEASE), "--if-unmanaged"], env=env, capture_output=True, text=True
    )
    return proc, state_dir


def test_firewall_release_keeps_the_table_when_it_cannot_finish(tmp_path: Path):
    """Rule (crewship-firewall-release): UFW starts before the table goes. When it fails, the table and
    its copy stay, and a failure before the last allow stops UFW while the table is loaded."""
    ruleset = _sample_ruleset([22, 2222], tailscale=True, ssh_on_tailnet_only=False)

    # UFW fails to start: the table and the accepted copy stay, so the host keeps a firewall.
    proc, state = _run_firewall_release(
        tmp_path / "start_fails", accepted_text=ruleset, fails=("start",)
    )
    assert proc.returncode != 0
    assert (state / "loaded.nft").read_text() == ruleset
    assert (state / "firewall-accepted.nft").exists()
    assert (state / "ufw.rules").read_text() == "allow 22/tcp\n"

    # sshd moved to 2222, which UFW's saved rules do not allow. UFW starts, then its status or the allow
    # fails: UFW stops again, so SSH on 2222 still passes the table, which stays with its copy.
    for failing in ("status", "allow"):
        proc, state = _run_firewall_release(
            tmp_path / f"{failing}_fails", accepted_text=ruleset, fails=(failing,)
        )
        assert proc.returncode != 0, failing
        assert not (state / "ufw.running").exists(), (
            f"UFW runs without SSH port 2222 after a failed {failing}"
        )
        assert (state / "ufw.enabled").exists()
        assert (state / "loaded.nft").read_text() == ruleset
        assert (state / "firewall-accepted.nft").exists()

    # The same failure without the table loaded, as after a reboot: UFW is the only firewall and keeps running.
    proc, state = _run_firewall_release(
        tmp_path / "allow_fails_no_table",
        accepted_text=ruleset,
        table_loaded=False,
        fails=("allow",),
    )
    assert proc.returncode != 0
    assert (state / "ufw.running").exists()
    assert (state / "firewall-accepted.nft").exists()

    # The table delete fails: the accepted copy stays, so the failure shows and a later run can finish.
    failing_nft = _write_exec(tmp_path / "nft-fails", '#!/bin/sh\n[ "$1" = add ] || exit 1\n')
    proc, state = _run_firewall_release(
        tmp_path / "delete_fails", accepted_text=ruleset, nft_bin=str(failing_nft)
    )
    assert proc.returncode != 0
    assert (state / "firewall-accepted.nft").exists()

    # No nft on PATH: the same.
    proc, state = _run_firewall_release(
        tmp_path / "no_nft", accepted_text=ruleset, nft_bin=str(tmp_path / "missing" / "nft")
    )
    assert proc.returncode != 0
    assert (state / "firewall-accepted.nft").exists()

    # A host that never accepted a ruleset has nothing to take down, even without nft.
    proc, state = _run_firewall_release(
        tmp_path / "never_loaded", accepted_text=None, nft_bin=str(tmp_path / "missing" / "nft")
    )
    assert proc.returncode == 0, proc.stderr
    assert not (state / "ufw.running").exists()


def test_firewall_release_allows_the_ports_sshd_listens_on(tmp_path: Path):
    """Rule (crewship-firewall-release): UFW allows each SSH port of the accepted ruleset and of sshd -T
    that its saved rules do not name, from where the table allowed it, and keeps the host's own rule for
    a port it names."""
    # The rollback left sshd configured for 2200, while the accepted ruleset holds the ports it listened on.
    # The host limits 2222 itself. Its UDP rule, its outbound rule and a comment that name 2200 do not let
    # SSH in on 2200, and a comment that names UDP does not hide the 2222 rule.
    host_rules = [
        "allow 22/tcp comment 'SSH was on 2200 before'",
        "limit 2222/tcp comment 'SSH; mosh adds udp 60000:61000'",
        "allow 2200/udp",
        "allow out 2200/tcp",
    ]
    proc, state = _run_firewall_release(
        tmp_path / "public",
        accepted_text=_sample_ruleset([2222, 22], tailscale=True, ssh_on_tailnet_only=False),
        sshd_port=2200,
        ufw_rules="".join(f"{rule}\n" for rule in host_rules),
    )
    assert proc.returncode == 0, proc.stderr
    assert (state / "ufw.running").exists()
    assert (state / "ufw.rules").read_text().splitlines() == [
        *host_rules,
        "allow 2200/tcp comment 'Crewship SSH'",
    ]
    assert (state / "log_martians").read_text() == "1\n"
    assert not (state / "loaded.nft").exists()
    assert not (state / "firewall-accepted.nft").exists()

    # The table took SSH only on tailscale0, so UFW gets no public rule for a port it did not name.
    proc, state = _run_firewall_release(
        tmp_path / "tailnet_only",
        accepted_text=_sample_ruleset([2222, 22], tailscale=True, ssh_on_tailnet_only=True),
        sshd_port=2200,
    )
    assert proc.returncode == 0, proc.stderr
    assert (state / "ufw.running").exists()
    assert (state / "ufw.rules").read_text().splitlines() == [
        "allow 22/tcp",
        "allow in on tailscale0 to any port 2200 proto tcp comment 'Crewship SSH'",
        "allow in on tailscale0 to any port 2222 proto tcp comment 'Crewship SSH'",
    ]
    assert (state / "log_martians").read_text() == "1\n"
    assert not (state / "loaded.nft").exists()
    assert not (state / "firewall-accepted.nft").exists()


def _run_sshd_reload(
    case_dir: Path,
    *,
    network_active: bool = True,
    sys_state: str = "running",
    sshd_present: bool = True,
    sshd_t_rc: int = 0,
    sshd_T_out: str = (
        "passwordauthentication no\n"
        "kbdinteractiveauthentication no\n"
        "permitrootlogin without-password\n"
        "x11forwarding no\n"
        "allowagentforwarding no\n"
        "maxauthtries 3\n"
        "logingracetime 30\n"
    ),
    ssh_socket_active: bool = False,
    ssh_service_active: bool = True,
    env_overrides: dict[str, str] | None = None,
):
    case_dir.mkdir(parents=True, exist_ok=True)
    bin_dir = case_dir / "bin"
    bin_dir.mkdir(exist_ok=True)
    log_file = case_dir / "calls.log"

    systemctl_bin = _write_exec(
        bin_dir / "systemctl",
        f"""#!/bin/sh
echo "systemctl $*" >> {log_file}
case "$1" in
  is-system-running)
    echo "{sys_state}"
    case "{sys_state}" in
      running) exit 0 ;;
      *) exit 1 ;;
    esac
    ;;
  is-active)
    if [ "$3" = "network.target" ] && [ "{1 if network_active else 0}" = "1" ]; then exit 0; fi
    if [ "$3" = "ssh.socket" ] && [ "{1 if ssh_socket_active else 0}" = "1" ]; then exit 0; fi
    if [ "$3" = "ssh.service" ] && [ "{1 if ssh_service_active else 0}" = "1" ]; then exit 0; fi
    exit 3
    ;;
esac
exit 0
""",
    )
    sshd_bin = ""
    if sshd_present:
        sshd_bin = str(
            _write_exec(
                bin_dir / "sshd",
                f"""#!/bin/sh
echo "sshd $*" >> {log_file}
if [ "$1" = "-t" ]; then
  exit {sshd_t_rc}
fi
if [ "$1" = "-T" ]; then
  cat <<'EOF'
{sshd_T_out}EOF
  exit 0
fi
exit 0
""",
            )
        )

    env = {
        **os.environ,
        "CREWSHIP_SYSTEMCTL_BIN": str(systemctl_bin),
        "CREWSHIP_SSHD_BIN": sshd_bin,
        "CREWSHIP_SSHD_PASSWORD_AUTH": "no",
        "CREWSHIP_SSHD_KBD_INTERACTIVE": "no",
        "CREWSHIP_SSHD_PERMIT_ROOT_LOGIN": "prohibit-password",
        "CREWSHIP_SSHD_X11_FORWARDING": "no",
        "CREWSHIP_SSHD_ALLOW_AGENT_FORWARDING": "no",
        "CREWSHIP_SSHD_MAX_AUTH_TRIES": "3",
        "CREWSHIP_SSHD_LOGIN_GRACE_TIME": "30",
        **(env_overrides or {}),
    }
    proc = subprocess.run([str(SSHD_RELOAD)], env=env, capture_output=True, text=True)
    calls = log_file.read_text().splitlines() if log_file.exists() else []
    return proc, calls


def test_sshd_reload_script(tmp_path: Path):
    """Validate boot skip, absent sshd, without-password alias, ssh.socket restart, and mismatch refusal."""
    # Early boot (network.target inactive) skips sshd -t/-T and reload.
    p, calls = _run_sshd_reload(
        tmp_path / "boot_early", network_active=False, sys_state="starting", sshd_t_rc=1
    )
    assert p.returncode == 0, p.stderr
    assert not any(c.startswith("sshd ") for c in calls)

    # Switch while system is still 'starting' (network.target active) MUST still validate and reload.
    p, calls = _run_sshd_reload(
        tmp_path / "switch_during_boot",
        network_active=True,
        sys_state="starting",
        ssh_socket_active=True,
        ssh_service_active=True,
    )
    assert p.returncode == 0, p.stderr
    assert "sshd -t" in calls and "sshd -T" in calls
    assert "systemctl reload ssh.service" in calls

    # Absent sshd exits 0 cleanly.
    p, calls = _run_sshd_reload(tmp_path / "no_sshd", sshd_present=False)
    assert p.returncode == 0, p.stderr
    assert "not installed" in p.stdout

    # Valid switch accepts without-password for prohibit-password and restarts ssh.socket + reloads ssh.service.
    p, calls = _run_sshd_reload(
        tmp_path / "ok_socket", ssh_socket_active=True, ssh_service_active=True
    )
    assert p.returncode == 0, p.stderr
    assert "sshd -t" in calls and "sshd -T" in calls
    assert "systemctl daemon-reload" in calls
    assert "systemctl restart ssh.socket" in calls
    assert "systemctl reload ssh.service" in calls

    # Failed sshd -t stops before reload.
    p, calls = _run_sshd_reload(tmp_path / "bad_syntax", sshd_t_rc=1)
    assert p.returncode != 0
    assert not any("reload" in c for c in calls)

    # Effective sshd -T mismatch (e.g. cloud-init override) fails before reload.
    p, calls = _run_sshd_reload(
        tmp_path / "mismatch",
        sshd_T_out="passwordauthentication yes\npermitrootlogin no\n",
    )
    assert p.returncode == 1
    assert "passwordauthentication=yes" in p.stderr
    assert not any("reload" in c for c in calls)
