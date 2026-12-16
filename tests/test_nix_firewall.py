"""Tests for nix/tests/verify_firewall.py and blueprint/maintenance/crewship-{listen-watch,firewall-load,firewall-release,sshd-reload}.

Note: these pytest tests exercise the nftables verifier (verify_firewall.py) and
the maintenance scripts (crewship-listen-watch, crewship-firewall-load,
crewship-firewall-release, and crewship-sshd-reload) directly. The real Nix ruleset generator
(nix/system/firewall-ruleset.nix) is bounded-checked across all 35 combinations
in nix/tests/golden.nix (firewall-bounded-check).
"""

from __future__ import annotations

import itertools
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
    ufw_marker = case_dir / "state" / "firewall-disabled-ufw"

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

    env = {
        **os.environ,
        "CREWSHIP_SSH_PORTS": ssh_ports,
        "CREWSHIP_FIREWALL_RULESET": str(ruleset),
        "CREWSHIP_FIREWALL_ACCEPTED": str(accepted),
        "CREWSHIP_UFW_MARKER": str(ufw_marker),
        "CREWSHIP_NFT_BIN": str(nft_bin),
        "CREWSHIP_SS_BIN": str(ss_bin),
        "CREWSHIP_SYSTEMCTL_BIN": str(systemctl_bin),
        "CREWSHIP_SSHD_BIN": sshd_bin,
        "CREWSHIP_UFW_BIN": ufw_bin,
    }
    proc = subprocess.run([str(FIREWALL_LOAD)], env=env, capture_output=True, text=True)
    calls = log_file.read_text().splitlines() if log_file.exists() else []
    return proc, calls, accepted, ufw_marker


def test_firewall_load_script_matrix(tmp_path: Path):
    """Rule (crewship-firewall-load header): no boot and no switch loads a ruleset that misses a port SSH listens on."""
    # 1. Switch, accepted port, UFW off.
    p, calls, accepted, marker = _run_firewall_load(tmp_path / "sw_ok_ufw_off", ufw_active=False)
    assert p.returncode == 0, p.stderr
    assert any(c.startswith("nft -f ") and c.endswith("crewship-firewall.nft") for c in calls)
    assert accepted.exists() and not marker.exists()
    assert not any(c == "ufw disable" for c in calls)

    # 2. Switch, accepted port, UFW on -> UFW disabled only AFTER nft -f.
    p, calls, accepted, marker = _run_firewall_load(tmp_path / "sw_ok_ufw_on", ufw_active=True)
    assert p.returncode == 0, p.stderr
    nft_idx = next(i for i, c in enumerate(calls) if c.startswith("nft -f "))
    ufw_idx = next(i for i, c in enumerate(calls) if c == "ufw disable")
    assert nft_idx < ufw_idx
    assert accepted.exists() and marker.exists()

    # 3. Switch, refused port from sshd -T -> no nft load, old accepted copy kept, UFW untouched.
    p, calls, accepted, marker = _run_firewall_load(
        tmp_path / "sw_refuse_cfg",
        ssh_ports="22",
        sshd_t_out="port 2222\n",
        accepted_text="# old accepted\n",
        ufw_active=True,
    )
    assert p.returncode == 1
    assert "2222" in p.stderr
    assert not any(c.startswith("nft ") for c in calls)
    assert not any(c == "ufw disable" for c in calls)
    assert accepted.read_text() == "# old accepted\n"
    assert not marker.exists()

    # 4. Switch, sshd -T fails -> fails closed.
    p, calls, _, _ = _run_firewall_load(
        tmp_path / "sw_sshd_err", sshd_t_rc=1, sshd_t_out="bad config\n"
    )
    assert p.returncode == 1
    assert not any(c.startswith("nft ") for c in calls)

    # 5. Switch, live sshd listener on non-allowed port -> refused.
    p, calls, _, _ = _run_firewall_load(
        tmp_path / "sw_live_refuse",
        ssh_ports="22",
        ss_out='LISTEN 0 128 0.0.0.0:2222 0.0.0.0:* users:(("sshd",pid=100,fd=3))\n',
    )
    assert p.returncode == 1
    assert "2222" in p.stderr
    assert not any(c.startswith("nft ") for c in calls)

    # 6. Switch, loopback ssh -R / X11 forwarded ports on sshd do NOT cause refusal.
    p, calls, _, _ = _run_firewall_load(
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
    p, calls, _, _ = _run_firewall_load(
        tmp_path / "sw_socket_refuse",
        ssh_ports="22",
        ssh_socket_active=True,
        ssh_socket_listen="Listen=[::]:2222 (Stream)\n",
    )
    assert p.returncode == 1
    assert "2222" in p.stderr
    assert not any(c.startswith("nft ") for c in calls)

    p, calls, _, _ = _run_firewall_load(
        tmp_path / "sw_socket_ok",
        ssh_ports="22 2222",
        ssh_socket_active=True,
        ssh_socket_listen="Listen=[::]:2222 (Stream)\nListen=127.0.0.1:9999 (Stream)\n",
    )
    assert p.returncode == 0, p.stderr
    assert any(c.startswith("nft -f ") for c in calls)

    # 8. Early boot (network.target not active) after a refused switch loads last accepted copy and skips sshd -T.
    p, calls, accepted, _ = _run_firewall_load(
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
    p, calls, accepted, marker = _run_firewall_load(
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
    assert not any(c == "ufw disable" for c in calls)
    assert not marker.exists()

    # 9. Switch while system is still 'starting' (late boot / cloud-init, network.target active) MUST still check SSH ports.
    p, calls, accepted, marker = _run_firewall_load(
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
    assert not any(c == "ufw disable" for c in calls)
    assert accepted.read_text() == "# prior accepted\n"
    assert not marker.exists()


def test_firewall_load_bounded_event_sequences(tmp_path: Path):
    """Bounded check of the rules in the headers of crewship-firewall-load and crewship-firewall-release:

    'No boot and no switch loads a ruleset that misses a port SSH listens on, and from
    the first accepted ruleset until a switch drops crewship-firewall.service, every
    boot and every switch has one loaded.'
    'Once the active system generation has no crewship-firewall.service, no Crewship
    firewall state remains, and UFW is on again if the firewall turned it off.'

    Exercises the real crewship-firewall-load and crewship-firewall-release scripts
    across every sequence of 1..3 events from {boot, switch_during_boot (network.target
    active, system starting), switch_later (network.target active, system running),
    drop (switch to a generation without crewship-firewall.service)}, each switch with
    the live SSH port either allowed or missing, for both UFW initially on and off.
    sshd always listens on 2222, and a boot runs with the port list of the last
    switch, because that is the unit file it starts from. A boot without the unit
    loads nothing. A drop leaves the table loaded, as a live switch did: system-manager
    never runs the stop command of a unit it removed. Every switch then runs the
    release with --if-unmanaged, as bootstrap.sh and crewship-pull do.
    """
    events = [
        ("boot", False, "starting", True),
        ("switch_during_boot_ok", True, "starting", True),
        ("switch_during_boot_bad", True, "starting", False),
        ("switch_later_ok", True, "running", True),
        ("switch_later_bad", True, "running", False),
        ("drop", True, "running", True),
    ]
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    nft_bin = _write_exec(
        bin_dir / "nft",
        """#!/bin/sh
case "$1" in
  -f) cp "$2" "$STATE_DIR/loaded.nft" ;;
  delete) [ -f "$STATE_DIR/loaded.nft" ] || exit 1; rm "$STATE_DIR/loaded.nft" ;;
esac
""",
    )
    ss_bin = _write_exec(bin_dir / "ss", "#!/bin/sh\nexit 0\n")
    ufw_bin = _write_exec(
        bin_dir / "ufw",
        """#!/bin/sh
if [ "$1" = "status" ]; then
  if [ -f "$STATE_DIR/ufw.active" ]; then echo "Status: active"; else echo "Status: inactive"; fi
  exit 0
fi
if [ "$1" = "disable" ]; then
  rm -f "$STATE_DIR/ufw.active"
  exit 0
fi
if [ "$1 $2" = "--force enable" ]; then
  echo 1 > "$STATE_DIR/ufw.active"
  exit 0
fi
exit 0
""",
    )
    sshd_bin = _write_exec(
        bin_dir / "sshd",
        """#!/bin/sh
if [ "$1" = "-T" ]; then
  echo "port 2222"
  exit 0
fi
exit 0
""",
    )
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
    for ufw_init in (False, True):
        for length in (1, 2, 3):
            for seq in itertools.product(events, repeat=length):
                case_dir = tmp_path / f"seq_{int(ufw_init)}_{checked}"
                state_dir = case_dir / "state"
                state_dir.mkdir(parents=True)
                if ufw_init:
                    (state_dir / "ufw.active").write_text("1")
                ruleset = case_dir / "crewship-firewall.nft"
                accepted = state_dir / "firewall-accepted.nft"
                loaded = state_dir / "loaded.nft"
                ufw_marker = state_dir / "firewall-disabled-ufw"
                unit = case_dir / "crewship-firewall.service"
                # Host starts on a generation with the unit and a valid ruleset in /etc (e.g. from image/prior install)
                unit.write_text("[Service]\n")
                ruleset.write_text("VALID:port-2222\n")
                ports_ok = True
                ever_accepted = False

                def host_state() -> tuple:
                    return (
                        loaded.read_text() if loaded.exists() else None,
                        accepted.read_text() if accepted.exists() else None,
                        (state_dir / "ufw.active").exists(),
                        ufw_marker.exists(),
                    )

                for step_idx, (kind, net_active, sys_state, port_ok) in enumerate(seq):
                    where = f"{seq} step {step_idx}"
                    env = {
                        **os.environ,
                        "STATE_DIR": str(state_dir),
                        "SIM_NET_ACTIVE": "1" if net_active else "0",
                        "SIM_SYS_STATE": sys_state,
                        "CREWSHIP_SSH_PORTS": "22 2222" if ports_ok else "22",
                        "CREWSHIP_FIREWALL_RULESET": str(ruleset),
                        "CREWSHIP_FIREWALL_ACCEPTED": str(accepted),
                        "CREWSHIP_FIREWALL_UNIT": str(unit),
                        "CREWSHIP_UFW_MARKER": str(ufw_marker),
                        "CREWSHIP_NFT_BIN": str(nft_bin),
                        "CREWSHIP_SS_BIN": str(ss_bin),
                        "CREWSHIP_SYSTEMCTL_BIN": str(systemctl_bin),
                        "CREWSHIP_SSHD_BIN": str(sshd_bin),
                        "CREWSHIP_UFW_BIN": str(ufw_bin),
                    }
                    if kind == "boot":
                        # Reboot clears in-kernel nftables table; /etc holds whatever last switch wrote.
                        loaded.unlink(missing_ok=True)
                        if not unit.exists():
                            assert host_state() == (None, None, ufw_init, False), where
                            continue
                    elif kind == "drop":
                        unit.unlink(missing_ok=True)
                        proc = subprocess.run(
                            [str(FIREWALL_RELEASE), "--if-unmanaged"],
                            env=env,
                            capture_output=True,
                            text=True,
                        )
                        assert proc.returncode == 0, f"{where}: {proc.stderr}"
                        assert host_state() == (None, None, ufw_init, False), (
                            f"{where}: firewall state left after its unit was dropped"
                        )
                        ever_accepted = False
                        continue
                    else:
                        unit.write_text("[Service]\n")
                        ports_ok = port_ok
                        env["CREWSHIP_SSH_PORTS"] = "22 2222" if ports_ok else "22"
                        ruleset.write_text(
                            f"VALID:step-{step_idx}:port-2222\n"
                            if port_ok
                            else f"BAD:step-{step_idx}:missing-2222\n"
                        )
                    expect_load = ports_ok or (kind == "boot" and ever_accepted)
                    loaded_before = loaded.read_text() if loaded.exists() else None
                    ufw_before = (state_dir / "ufw.active").exists()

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
                    assert loaded_after is None or loaded_after.startswith("VALID:"), (
                        f"{where}: loaded {loaded_after!r}, which misses SSH port 2222"
                    )
                    if expect_load:
                        assert proc.returncode == 0, f"{where}: {proc.stderr}"
                        assert loaded_after == accepted.read_text()
                        assert not (state_dir / "ufw.active").exists()
                        ever_accepted = True
                    else:
                        assert proc.returncode == 1, f"{where}: refused load exited 0"
                        assert loaded_after == loaded_before, (
                            f"{where}: refused load changed the loaded ruleset"
                        )
                        assert (state_dir / "ufw.active").exists() == ufw_before, (
                            f"{where}: UFW state changed on refused load"
                        )
                    if ever_accepted:
                        assert loaded_after is not None, (
                            f"{where}: no ruleset loaded after one was accepted"
                        )
                checked += 1
    assert checked == 516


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
