# Home half of worker caps (docs/fleet-guards.md#worker-caps): the two user
# slices that bound fm-job and fm-agent-scope totals. The launchers live in
# nix/system/worker-caps-system.nix. A slice applies to units placed in it, so
# nothing starts or restarts.
{ lib, config, cs, ... }:
let
  docFleet = cs.doc.fleet or { };
  workerCapsOn = (docFleet.worker_caps or { }).enabled or false;

  facts = config.crewship.facts;
  # Half the CPUs (100% is one CPU) for all queued jobs together.
  jobsCpuQuota = toString (lib.max 100 ((facts.processor_vcpus or 2) * 50)) + "%";
  # Two thirds of swap for all placed workers together.
  agentsSwapMib = (facts.swaptotal_mb or 0) * 2 / 3;

  header = ''
    #
    # Crewship managed (Nix)
    #'';

  jobsSlice = ''
    ${header}
    # Heavy lint, test and build jobs that fm-job starts (docs/fleet-guards.md#worker-caps),
    # outside the agents' own cgroups, so a runaway job cannot throttle an agent or the dashboard.
    # Room for fm-job's two slots at their largest profile (15% of RAM and 512 tasks
    # each), so a job is only ever killed at its own cap. Percentages are of the host's RAM.

    [Unit]
    Description=Bounded heavy jobs (fm-job)

    [Slice]
    MemoryMax=30%
    MemorySwapMax=0
    TasksMax=1536
    CPUQuota=${jobsCpuQuota}
    CPUWeight=20
  '';

  agentsSlice = ''
    ${header}
    # Firstmate workers that fm-agent-scope places, each in its own capped scope
    # (docs/fleet-guards.md#worker-caps). No MemoryHigh: below MemoryMax it throttles
    # every allocating worker instead of letting the kernel end the one that grew.
    # Percentages are of the host's RAM.

    [Unit]
    Description=Firstmate workers (fm-agent-scope)

    [Slice]
    MemoryMax=60%
    MemorySwapMax=${toString agentsSwapMib}M
    TasksMax=8192
  '';
in
{
  home.file = lib.optionalAttrs workerCapsOn {
    ".config/systemd/user/fm-jobs.slice".text = jobsSlice;
    ".config/systemd/user/fm-agents.slice".text = agentsSlice;
  };
}
