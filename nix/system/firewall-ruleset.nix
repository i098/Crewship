# Pure Nix generator for the host nftables ruleset (/etc/nftables.d/crewship-firewall.nft).
# Kept pure so nix flake check and bounded formal verification evaluate the exact function
# that system-manager installs.
{ lib }:
{
  sshPorts,
  tailscale ? false,
  sshOnTailnetOnly ? false,
}:
let
  validPort = p: builtins.isInt p && p >= 1 && p <= 65535;
  badPorts = lib.filter (p: !validPort p) sshPorts;
  ports = lib.sort (a: b: a < b) (lib.unique sshPorts);
  portSet = "{ ${lib.concatMapStringsSep ", " toString ports} }";
  sshRule =
    if sshOnTailnetOnly then
      ''    iifname "tailscale0" tcp dport ${portSet} accept''
    else
      ''    tcp dport ${portSet} accept'';
  tailscaleRules = lib.optionalString tailscale ''
    iifname "tailscale0" accept
    udp dport 41641 accept
'';
in
if ports == [ ] then
  throw "crewship.host.sshPorts must contain at least one valid TCP port (1..65535)"
else if badPorts != [ ] then
  throw "crewship.host.sshPorts contains invalid port(s): ${lib.concatMapStringsSep ", " toString badPorts}"
else if sshOnTailnetOnly && !tailscale then
  throw "crewship.lockdown.firewall.sshOnTailnetOnly requires profiles.tailscale = true"
else
  ''
    # Managed by Crewship (Nix): boot-persisted host firewall ruleset.
    # Atomic reload: declare the table if absent, delete it, then recreate it cleanly.
    table inet crewship_firewall
    delete table inet crewship_firewall

    table inet crewship_firewall {
      chain input {
        type filter hook input priority 0; policy drop;
        iifname "lo" accept
        ct state established,related accept
        ip protocol icmp accept
        ip6 nexthdr icmpv6 accept
        ip6 saddr fe80::/10 udp sport 547 udp dport 546 accept
    ${sshRule}
    ${tailscaleRules}  }

      chain output {
        type filter hook output priority 0; policy accept;
      }
    }
  ''
