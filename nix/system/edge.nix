# Edge area assertions; the area itself is in edge-system.nix and nix/home/edge.nix.
{ lib, config, cs, ... }:
let
  fw = config.crewship.lockdown.firewall;
  sshPorts = config.crewship.host.sshPorts;
  sshdPorts = config.crewship.lockdown.sshd.ports;
  tailscaleOn = cs.on "tailscale";
in
{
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
