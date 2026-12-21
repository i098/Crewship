# Sizes and drop-in text for crewship.fleet.memory_caps (docs/fleet-guards.md#memory-caps).
# Pure over the host RAM and swap facts, so the system module, home module and Nix checks share one formula.
{ lib }:
let
  systemLowMiB = 512;
  terminalTasksMax = 8192;
  startLimitIntervalSec = 900;
  startLimitBurst = 5;

  compute =
    { memtotal_mb ? null, swaptotal_mb ? null }:
    let
      memTotalMiB = if builtins.isInt memtotal_mb && memtotal_mb > 0 then memtotal_mb else 0;
      swapKnown = builtins.isInt swaptotal_mb && swaptotal_mb >= 0;
      swapTotalMiB = if swapKnown then swaptotal_mb else 0;
      reserveMiB = lib.max 1024 (memTotalMiB * 8 / 100);
      userMaxMiB = memTotalMiB - reserveMiB;
    in
    {
      inherit
        memTotalMiB
        swapTotalMiB
        swapKnown
        reserveMiB
        userMaxMiB
        systemLowMiB
        terminalTasksMax
        startLimitIntervalSec
        startLimitBurst
        ;
      enoughRam = builtins.isInt memtotal_mb && memtotal_mb > 0 && userMaxMiB >= 1024;
      terminalMaxMiB = userMaxMiB * 90 / 100;
      terminalSwapMaxMiB = swapTotalMiB * 90 / 100;
    };
in
{
  inherit compute;

  userDropIn = c: ''
    # Crewship memory caps (docs/fleet-guards.md#memory-caps): ${toString c.reserveMiB} MiB of
    # ${toString c.memTotalMiB} MiB RAM stay outside the account's workload.
    [Service]
    MemoryMax=${toString c.userMaxMiB}M
  '';

  sliceDropIn = c: ''
    # Crewship memory caps (docs/fleet-guards.md#memory-caps): sshd, journald and tailscaled keep this much.
    [Slice]
    MemoryLow=${toString c.systemLowMiB}M
  '';

  terminalLimitsDropIn = c: ''
    # Crewship memory caps (docs/fleet-guards.md#memory-caps).
    [Unit]
    # A crash loop stops after 5 starts in 15 minutes instead of running forever.
    StartLimitIntervalSec=${toString c.startLimitIntervalSec}
    StartLimitBurst=${toString c.startLimitBurst}

    [Service]
    # One agent killed at the cap must not stop Rex and every other agent.
    OOMPolicy=continue
    TasksMax=${toString c.terminalTasksMax}
  '';

  terminalMemoryDropIn = c: ''
    # Crewship memory caps (docs/fleet-guards.md#memory-caps).
    [Service]
    MemoryMax=${toString c.terminalMaxMiB}M
    MemorySwapMax=${toString c.terminalSwapMaxMiB}M
  '';
}
