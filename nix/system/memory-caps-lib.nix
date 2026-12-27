{ lib }:
let
  systemMinMiB = 1024;
  sshMinMiB = 256;
  tailscaleMinMiB = 512;
  infinitaryMinMiB = 512;
  protectedOomScoreAdjust = -900;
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
      tmpfsMaxMiB = lib.min 32768 (lib.max 512 (memTotalMiB * 13 / 100));
      earlyoomMarginMiB = lib.max 512 (memTotalMiB * 2 / 100);
      alertMarginMiB = lib.max 1024 (memTotalMiB * 8 / 100);
    in
    {
      inherit
        memTotalMiB
        swapTotalMiB
        swapKnown
        reserveMiB
        userMaxMiB
        systemMinMiB
        sshMinMiB
        tailscaleMinMiB
        infinitaryMinMiB
        protectedOomScoreAdjust
        tmpfsMaxMiB
        earlyoomMarginMiB
        alertMarginMiB
        terminalTasksMax
        startLimitIntervalSec
        startLimitBurst
        ;
      enoughRam = builtins.isInt memtotal_mb && memtotal_mb > 0 && userMaxMiB >= 1024;
      terminalMaxMiB = userMaxMiB * 90 / 100;
      terminalSwapMaxMiB = swapTotalMiB * 90 / 100;
      earlyoomTriggerMiB = reserveMiB + earlyoomMarginMiB;
      earlyoomKillMiB = reserveMiB;
      alertAvailMiB = reserveMiB + alertMarginMiB;
      tmpfsAlertPct = 80;
      alertRepeatMin = 30;
      guardIntervalSec = 5;
    };
in
{
  inherit compute;

  userSliceDropIn = c: ''
    [Slice]
    MemoryMax=${toString c.userMaxMiB}M
  '';

  sliceDropIn = c: ''
    [Slice]
    MemoryMin=${toString c.systemMinMiB}M
  '';

  sshDropIn = c: ''
    [Service]
    MemoryMin=${toString c.sshMinMiB}M
    OOMScoreAdjust=${toString c.protectedOomScoreAdjust}
  '';

  tailscaleDropIn = c: ''
    [Service]
    MemoryMin=${toString c.tailscaleMinMiB}M
    OOMScoreAdjust=${toString c.protectedOomScoreAdjust}
  '';

  infinitarySliceDropIn = c: ''
    [Slice]
    MemoryMin=${toString c.infinitaryMinMiB}M
  '';

  infinitaryServiceDropIn = c: ''
    [Service]
    MemoryMin=${toString c.infinitaryMinMiB}M
    OOMScoreAdjust=${toString c.protectedOomScoreAdjust}
  '';

  terminalLimitsDropIn = c: ''
    [Unit]
    StartLimitIntervalSec=${toString c.startLimitIntervalSec}
    StartLimitBurst=${toString c.startLimitBurst}

    [Service]
    OOMPolicy=continue
    TasksMax=${toString c.terminalTasksMax}
  '';

  terminalMemoryDropIn = c: ''
    [Service]
    MemoryMax=${toString c.terminalMaxMiB}M
    MemorySwapMax=${toString c.terminalSwapMaxMiB}M
  '';
}
