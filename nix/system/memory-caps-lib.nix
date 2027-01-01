{ lib }:
let
  records = map (lib.splitString " ") (
    builtins.filter (line: line != "") (
      lib.splitString "\n" (builtins.readFile ../../blueprint/fleet/doctor/memory-caps.spec)
    )
  );
  ofKind = kind: map builtins.tail (builtins.filter (record: builtins.head record == kind) records);
  settings = builtins.listToAttrs (
    map (record: lib.nameValuePair (builtins.head record) (lib.last record)) (ofKind "set")
  );
  setting = name: lib.toInt settings.${name};

  systemMinMiB = setting "systemMinMiB";
  sshMinMiB = setting "sshMinMiB";
  tailscaleMinMiB = setting "tailscaleMinMiB";
  infinitaryMinMiB = setting "infinitaryMinMiB";
  protectedOomScoreAdjust = setting "protectedOomScoreAdjust";
  terminalTasksMax = 8192;
  startLimitIntervalSec = 900;
  startLimitBurst = 5;

  compute =
    { memtotal_mb ? null, swaptotal_mb ? null, levels ? { } }:
    let
      memTotalMiB = if builtins.isInt memtotal_mb && memtotal_mb > 0 then memtotal_mb else 0;
      swapKnown = builtins.isInt swaptotal_mb && swaptotal_mb >= 0;
      swapTotalMiB = if swapKnown then swaptotal_mb else 0;
      share = pct: floor: lib.max (setting floor) (memTotalMiB * setting pct / 100);
      reserveMiB = share "reservePct" "reserveFloorMiB";
      userMaxMiB = memTotalMiB - reserveMiB;
      tmpfsMaxMiB = levels.tmpfs_max_mib or (lib.min (setting "tmpfsCeilMiB") (share "tmpfsPct" "tmpfsFloorMiB"));
      shmMaxMiB = levels.shm_max_mib or tmpfsMaxMiB;
      earlyoomTriggerMiB = levels.earlyoom_mib or (reserveMiB + earlyoomMarginMiB);
      earlyoomKillMiB = levels.earlyoom_kill_mib or reserveMiB;
      alertAvailMiB = levels.alert_mib or (reserveMiB + alertMarginMiB);
      earlyoomMarginMiB = share "earlyoomMarginPct" "earlyoomMarginFloorMiB";
      alertMarginMiB = share "alertMarginPct" "alertMarginFloorMiB";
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
        shmMaxMiB
        earlyoomTriggerMiB
        earlyoomKillMiB
        alertAvailMiB
        earlyoomMarginMiB
        alertMarginMiB
        terminalTasksMax
        startLimitIntervalSec
        startLimitBurst
        ;
      enoughRam = builtins.isInt memtotal_mb && memtotal_mb > 0 && userMaxMiB >= 1024;
      terminalMaxMiB = userMaxMiB * 90 / 100;
      terminalSwapMaxMiB = swapTotalMiB * 90 / 100;
      tmpfsAlertPct = setting "tmpfsAlertPct";
      alertRepeatMin = setting "alertRepeatMin";
      guardIntervalSec = setting "guardIntervalSec";
    };
  levelsOk = c: c.earlyoomKillMiB <= c.earlyoomTriggerMiB && c.earlyoomTriggerMiB < c.memTotalMiB;
in
{
  inherit compute levelsOk;

  earlyoomIgnore = settings.earlyoomIgnore;

  dropIns = c:
    lib.concatMap (
      record:
      let
        scope = builtins.elemAt record 0;
        section = builtins.elemAt record 1;
        units = lib.splitString "," (builtins.elemAt record 2);
        lines = [ "[${section}]" ] ++ lib.drop 3 record;
        placeholders = builtins.attrNames c;
        text = builtins.replaceStrings
          (map (name: "@${name}@") placeholders)
          (map (name: toString c.${name}) placeholders)
          (lib.concatMapStrings (line: line + "\n") lines);
      in
      map (unit: { inherit scope unit text; }) units
    ) (ofKind "dropin");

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
