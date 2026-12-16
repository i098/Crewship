# Edge area: ported to native Nix (edge-system.nix and nix/home/edge.nix).
# The legacy Ansible task files stay on disk for ship.sh launch; nix/render.py skips them.
{ lib, config, cs, ... }:
let
  fw = config.crewship.lockdown.firewall;
  sshPorts = config.crewship.host.sshPorts;
  sshdPorts = config.crewship.lockdown.sshd.ports;
  tailscaleOn = cs.on "tailscale";
in
{
  crewship.ported = [
    "gateway.yml"
    "tailscale.yml"
    "firewall.yml"
    "mac_ssh.yml"
    "dia_cookies.yml"
    "koncreet.yml"
  ];

  assertions = [
    {
      assertion = (!fw.enable) || (sshPorts != [ ] && lib.all (p: builtins.isInt p && p >= 1 && p <= 65535) sshPorts);
      message = "crewship.host.sshPorts must contain at least one valid TCP port (1..65535) when the firewall is enabled.";
    }
    {
      assertion = (!fw.enable) || (!fw.sshOnTailnetOnly) || tailscaleOn;
      message = "crewship.lockdown.firewall.sshOnTailnetOnly requires profiles.tailscale = true.";
    }
    {
      assertion = (!config.crewship.lockdown.sshd.enable) || (sshdPorts != [ ] && lib.all (p: lib.elem p sshPorts) sshdPorts);
      message = "Every port in crewship.lockdown.sshd.ports must be allowed in crewship.host.sshPorts.";
    }
  ];
}
