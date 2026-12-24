# System-manager half of worker caps (docs/fleet-guards.md#worker-caps):
# root-owned fm-job, fm-job-selftest and fm-agent-scope in /usr/local/bin.
# The store copies are linked through /etc/crewship so a worker cannot edit
# their policy. The user slices live in nix/home/worker-caps.nix.
{ lib, cs, ... }:
let
  docFleet = cs.doc.fleet or { };
  workerCapsOn = (docFleet.worker_caps or { }).enabled or false;
in
{
  environment.etc = lib.optionalAttrs workerCapsOn {
    "crewship/fm-job".source = ../../blueprint/fleet/host/fm-job;
    "crewship/fm-job-selftest".source = ../../blueprint/fleet/host/fm-job-selftest;
    "crewship/fm-agent-scope".source = ../../blueprint/fleet/host/fm-agent-scope;
  };

  # Earlier releases installed these into /usr/local/bin; Nix links the same path so
  # Firstmate's default PATH finds them without a second copy.
  systemd.tmpfiles.rules = lib.optionals workerCapsOn [
    "L+ /usr/local/bin/fm-job - root root - /etc/crewship/fm-job"
    "L+ /usr/local/bin/fm-job-selftest - root root - /etc/crewship/fm-job-selftest"
    "L+ /usr/local/bin/fm-agent-scope - root root - /etc/crewship/fm-agent-scope"
  ];
}
