"""Packet-level verifier for Crewship's Nix-generated nftables firewall ruleset.

Rule checked: every firewall ruleset the Nix edge module can produce lets SSH
in on the tailnet (iifname "tailscale0") for every configured SSH port, enforces
default-deny inbound on unallowed public traffic, and allows tailscale0 plus
41641/udp if and only if Tailscale is enabled.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Packet:
    iifname: str
    proto: str
    dport: int | None = None
    sport: int | None = None
    saddr: str | None = None
    ct_state: str = "new"


@dataclass(frozen=True)
class Rule:
    raw: str
    verdict: str
    iifname: str | None = None
    proto: str | None = None
    dports: frozenset[int] | None = None
    sports: frozenset[int] | None = None
    saddr: str | None = None
    ct_states: frozenset[str] | None = None

    def matches(self, pkt: Packet) -> bool:
        if self.iifname is not None and pkt.iifname != self.iifname:
            return False
        if self.proto is not None and pkt.proto != self.proto:
            return False
        if self.dports is not None and pkt.dport not in self.dports:
            return False
        if self.sports is not None and pkt.sport not in self.sports:
            return False
        if self.saddr is not None:
            if pkt.saddr is None:
                return False
            net = ipaddress.ip_network(self.saddr, strict=False)
            addr = ipaddress.ip_address(pkt.saddr)
            if addr.version != net.version or addr not in net:
                return False
        if self.ct_states is not None and pkt.ct_state not in self.ct_states:
            return False
        return True


def _parse_ports(spec: str) -> frozenset[int]:
    spec = spec.strip()
    if spec.startswith("{") and spec.endswith("}"):
        items = [part.strip() for part in spec[1:-1].split(",") if part.strip()]
    else:
        items = [spec]
    ports = set()
    for item in items:
        if not item.isdigit():
            raise ValueError(f"non-numeric port in nftables rule: {spec!r}")
        p = int(item)
        if not (1 <= p <= 65535):
            raise ValueError(f"out-of-range port in nftables rule: {p}")
        ports.add(p)
    if not ports:
        raise ValueError(f"empty port set in nftables rule: {spec!r}")
    return frozenset(ports)


def _parse_rule(line: str) -> Rule:
    m_verdict = re.search(r"\b(accept|drop|reject)\s*$", line)
    if not m_verdict:
        raise ValueError(f"unsupported nftables rule without verdict: {line!r}")
    verdict = m_verdict.group(1)
    body = line[: m_verdict.start()].strip()

    iifname = None
    proto = None
    dports = None
    ct_states = None

    # Tokenize known clauses strictly so unexpected constructs fail instead of silently matching.
    rest = body
    m = re.match(r'^iifname\s+"([^"]+)"\s*(.*)$', rest)
    if m:
        iifname, rest = m.group(1), m.group(2).strip()

    if rest == "":
        return Rule(raw=line, verdict=verdict, iifname=iifname)

    m = re.match(r"^ct\s+state\s+([a-z,]+)$", rest)
    if m:
        ct_states = frozenset(s.strip() for s in m.group(1).split(",") if s.strip())
        return Rule(raw=line, verdict=verdict, iifname=iifname, ct_states=ct_states)

    m = re.match(r"^(?:ip\s+protocol|ip6\s+nexthdr)\s+(icmp|icmpv6)$", rest)
    if m:
        proto = m.group(1)
        return Rule(raw=line, verdict=verdict, iifname=iifname, proto=proto)

    m = re.match(
        r"^ip6\s+saddr\s+([0-9a-fA-F:/]+)\s+udp\s+sport\s+([0-9]+)\s+udp\s+dport\s+([0-9]+)$", rest
    )
    if m:
        return Rule(
            raw=line,
            verdict=verdict,
            iifname=iifname,
            proto="udp",
            saddr=m.group(1),
            sports=_parse_ports(m.group(2)),
            dports=_parse_ports(m.group(3)),
        )

    m = re.match(r"^(tcp|udp)\s+dport\s+(\{[^}]+\}|[0-9]+)$", rest)
    if m:
        proto = m.group(1)
        dports = _parse_ports(m.group(2))
        return Rule(raw=line, verdict=verdict, iifname=iifname, proto=proto, dports=dports)

    raise ValueError(f"unrecognized nftables rule syntax: {line!r}")


def parse_ruleset(text: str) -> tuple[str, list[Rule], str]:
    """Parse table inet crewship_firewall and return (input_policy, input_rules, output_policy)."""
    lines = [re.sub(r"#.*$", "", raw).strip() for raw in text.splitlines()]
    lines = [ln for ln in lines if ln]

    if (
        len(lines) < 3
        or lines[0] != "table inet crewship_firewall"
        or lines[1] != "delete table inet crewship_firewall"
    ):
        raise ValueError(
            "ruleset must begin with atomic table create+delete header for inet crewship_firewall"
        )

    body = "\n".join(lines[2:])
    m_table = re.match(r"^table\s+inet\s+crewship_firewall\s*\{(.*)\}$", body, re.S)
    if not m_table:
        raise ValueError("missing 'table inet crewship_firewall { ... }' block")

    table_body = m_table.group(1)
    chains: dict[str, str] = {}
    pos = 0
    while True:
        m_chain = re.search(r"chain\s+([a-zA-Z0-9_]+)\s*\{", table_body[pos:])
        if not m_chain:
            break
        name = m_chain.group(1)
        start = pos + m_chain.end()
        depth = 1
        idx = start
        while idx < len(table_body) and depth > 0:
            if table_body[idx] == "{":
                depth += 1
            elif table_body[idx] == "}":
                depth -= 1
            idx += 1
        if depth != 0:
            raise ValueError(f"unclosed chain block for {name!r}")
        chains[name] = table_body[start : idx - 1]
        pos = idx

    if "input" not in chains:
        raise ValueError("missing 'chain input'")
    if "output" not in chains:
        raise ValueError("missing 'chain output'")

    input_lines = [ln.strip() for ln in chains["input"].splitlines() if ln.strip()]
    m_in_hook = re.match(
        r"^type\s+filter\s+hook\s+input\s+priority\s+0\s*;\s*policy\s+(drop|accept)\s*;$",
        input_lines[0],
    )
    if not m_in_hook:
        raise ValueError(f"invalid input chain header: {input_lines[0]!r}")
    input_policy = m_in_hook.group(1)
    input_rules = [_parse_rule(ln) for ln in input_lines[1:]]

    output_lines = [ln.strip() for ln in chains["output"].splitlines() if ln.strip()]
    m_out_hook = re.match(
        r"^type\s+filter\s+hook\s+output\s+priority\s+0\s*;\s*policy\s+(drop|accept)\s*;$",
        output_lines[0],
    )
    if not m_out_hook:
        raise ValueError(f"invalid output chain header: {output_lines[0]!r}")
    output_policy = m_out_hook.group(1)

    return input_policy, input_rules, output_policy


def evaluate_packet(policy: str, rules: list[Rule], pkt: Packet) -> str:
    for rule in rules:
        if rule.matches(pkt):
            return rule.verdict
    return policy


def verify_ruleset(
    text: str,
    *,
    ssh_ports: list[int],
    tailscale: bool,
    ssh_on_tailnet_only: bool,
) -> None:
    if not ssh_ports:
        raise ValueError("ssh_ports must be non-empty")
    input_policy, input_rules, output_policy = parse_ruleset(text)

    if input_policy != "drop":
        raise AssertionError(f"input chain policy must be drop, got {input_policy!r}")
    if output_policy != "accept":
        raise AssertionError(f"output chain policy must be accept, got {output_policy!r}")

    # Loopback, established, and link-local DHCPv6 replies must be accepted.
    if evaluate_packet(input_policy, input_rules, Packet("lo", "tcp", 8080)) != "accept":
        raise AssertionError("loopback traffic was not accepted")
    if (
        evaluate_packet(
            input_policy, input_rules, Packet("eth0", "tcp", 54321, ct_state="established")
        )
        != "accept"
    ):
        raise AssertionError("established inbound traffic was not accepted")
    if (
        evaluate_packet(
            input_policy,
            input_rules,
            Packet("eth0", "udp", dport=546, sport=547, saddr="fe80::1"),
        )
        != "accept"
    ):
        raise AssertionError("link-local DHCPv6 reply (udp 547 -> 546) was not accepted")
    if (
        evaluate_packet(
            input_policy,
            input_rules,
            Packet("eth0", "udp", dport=546, sport=547, saddr="2001:db8::1"),
        )
        != "drop"
    ):
        raise AssertionError("non-link-local UDP 546 traffic was not dropped")

    # Core rule: every configured SSH port must be accepted on the tailnet (tailscale0).
    for port in sorted(set(ssh_ports)):
        verdict_ts = evaluate_packet(input_policy, input_rules, Packet("tailscale0", "tcp", port))
        if verdict_ts != "accept":
            raise AssertionError(
                f"SSH port {port}/tcp on tailscale0 evaluated to {verdict_ts!r}, expected 'accept'"
            )

        verdict_pub = evaluate_packet(input_policy, input_rules, Packet("eth0", "tcp", port))
        expected_pub = "drop" if ssh_on_tailnet_only else "accept"
        if verdict_pub != expected_pub:
            raise AssertionError(
                f"SSH port {port}/tcp on eth0 evaluated to {verdict_pub!r}, expected {expected_pub!r}"
            )

    # Pick a non-SSH probe port that is not in ssh_ports.
    probe_port = next(p for p in (8080, 8081, 8082, 8083) if p not in ssh_ports)
    if evaluate_packet(input_policy, input_rules, Packet("eth0", "tcp", probe_port)) != "drop":
        raise AssertionError(f"unallowed public TCP port {probe_port} on eth0 was not dropped")
    if evaluate_packet(input_policy, input_rules, Packet("eth0", "udp", 9999)) != "drop":
        raise AssertionError("unallowed public UDP port 9999 on eth0 was not dropped")

    # Tailscale interface and WireGuard UDP port 41641 iff tailscale is enabled.
    ts_probe = evaluate_packet(input_policy, input_rules, Packet("tailscale0", "tcp", probe_port))
    wg_probe = evaluate_packet(input_policy, input_rules, Packet("eth0", "udp", 41641))
    if tailscale:
        if ts_probe != "accept":
            raise AssertionError("tailscale0 traffic was not accepted when tailscale=true")
        if wg_probe != "accept":
            raise AssertionError("41641/udp was not accepted when tailscale=true")
    else:
        if ts_probe != "drop":
            raise AssertionError("tailscale0 non-SSH traffic was accepted when tailscale=false")
        if wg_probe != "drop":
            raise AssertionError("41641/udp was accepted when tailscale=false")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Verify Crewship nftables rulesets against bounded cases."
    )
    parser.add_argument(
        "manifest",
        type=Path,
        help="JSON file listing {file, sshPorts, tailscale, sshOnTailnetOnly} cases",
    )
    args = parser.parse_args()
    cases = json.loads(args.manifest.read_text(encoding="utf-8"))
    for case in cases:
        text = Path(case["file"]).read_text(encoding="utf-8")
        verify_ruleset(
            text,
            ssh_ports=case["sshPorts"],
            tailscale=case["tailscale"],
            ssh_on_tailnet_only=case["sshOnTailnetOnly"],
        )
    print(f"ok: verified {len(cases)} bounded firewall ruleset cases")
    return 0


if __name__ == "__main__":
    sys.exit(main())
