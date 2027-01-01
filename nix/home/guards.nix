# Home-manager half of the guards area: fleet doctor scripts (fleet_guards)
# and their systemd user units and timers (fleet_units).
{ lib, cs, ... }:
let
  inherit (cs.doc) home workspace data_dir;
  guardsOn = cs.on "fleet_guards";
  firstmateOn = cs.on "firstmate";

  # ID-mapped Firstmate mount guards (CREW-229 Part 2): match Part 1's agentUser.enable gate.
  agentUserCfg = (cs.lockdown or { }).agentUser or { };
  firstmateIdmapOn =
    firstmateOn
    && (agentUserCfg.enable or true)
    && (agentUserCfg.firstmateIdmap or false);
  fmMountPreLines = dirs:
    lib.optionalString firstmateIdmapOn (
      lib.concatMapStrings (d: "ExecStartPre=/usr/bin/mountpoint -q -- ${firstmateDir}/${d}\n    ") dirs
    );

  envLine = name: value:
    let assignment = "${name}=${lib.replaceStrings [ "%" ] [ "%%" ] (toString value)}";
    in
    if builtins.match ".*[[:space:]\"'\\\\].*" assignment == null
    then "Environment=${assignment}"
    else "Environment=\"${lib.escape [ "\"" "\\" ] assignment}\"";

  fleetDoctorDir = "${home}/oss-fleet/doctor";
  firstmateDir = "${workspace}/firstmate";
  userUnits = "${home}/.config/systemd/user";

  fleetCfg = cs.doc.fleet or { };
  workspaceGuardOn = (fleetCfg.workspace_guard or { }).enabled or false;
  dockerStoppedHours = (fleetCfg.docker_guard or { }).stopped_hours or 24;
  # The runner-up image names (nix/system/ci-lib.nix), so storage/pressure prune keeps real CI images.
  runnerUpImage = cs.vars.crewship_runner_up_image or "crewship-ci-runner:latest";
  runnerUpDindImage = cs.vars.crewship_runner_up_dind_image or "crewship-ci-runner-dind:latest";

  dockerGuardService = ''
    # Crewship managed (Nix)
    [Unit]
    Description=Fleet Docker guard - remove stale stopped containers, report long-running ones (Crewship managed)
    ConditionPathExists=${fleetDoctorDir}/docker-guard.sh

    [Service]
    Type=oneshot
    Environment=PATH=%h/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
    ${envLine "DOCKER_GUARD_STOPPED_HOURS" dockerStoppedHours}
    ExecStart=${fleetDoctorDir}/docker-guard.sh
    TimeoutStartSec=600
    Nice=5
  '';

  dockerGuardTimer = ''
    # Crewship managed (Nix)
    [Unit]
    Description=Fleet Docker guard every hour (Crewship managed)

    [Timer]
    OnBootSec=10min
    OnUnitActiveSec=1h
    Unit=crewship-docker-guard.service

    [Install]
    WantedBy=timers.target
  '';

  devServerReaperService = ''
    # Crewship managed (Nix)
    [Unit]
    Description=Fleet dev-server reaper - drop dev servers that outlived their lane (Crewship managed)
    ConditionPathExists=${fleetDoctorDir}/dev-server-reaper.sh

    [Service]
    Type=oneshot
    Environment=PATH=%h/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
    ExecStart=${fleetDoctorDir}/dev-server-reaper.sh
    TimeoutStartSec=120
    Nice=5
  '';

  devServerReaperTimer = ''
    # Crewship managed (Nix)
    [Unit]
    Description=Fleet dev-server reaper every 2 min (Crewship managed)

    [Timer]
    OnBootSec=4min
    OnUnitActiveSec=2min
    Unit=crewship-dev-server-reaper.service

    [Install]
    WantedBy=timers.target
  '';

  storageGuardService = ''
    # Crewship managed (Nix)
    [Unit]
    Description=Fleet storage guard - alert on disk use, prune regenerable worktree output and Docker data at CRIT (Crewship managed)
    ConditionPathExists=${fleetDoctorDir}/storage-guard.sh

    [Service]
    Type=oneshot
    Environment=PATH=%h/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
    ${envLine "RUNNER_UP_IMAGE" runnerUpImage}
    ${envLine "RUNNER_UP_DIND_IMAGE" runnerUpDindImage}
    ${envLine "FM_HOME" firstmateDir}
    Environment="STORAGE_DATA_DIR=${data_dir}"
    Environment=STORAGE_WARN_PCT=85
    Environment=STORAGE_CRIT_PCT=92
    Environment=STORAGE_HYSTERESIS_PCT=3
    Environment=STORAGE_IMAGE_AGE_HOURS=168
    Environment=STORAGE_FILL_HORIZON_HOURS=6
    Environment=STORAGE_FILL_MIN_PCT=70
    Environment=STORAGE_REPEAT_MIN=30
    Environment=STORAGE_CRIT_REMIND_MIN=1440
    Environment=WORKTREE_PRUNE_AGE_DAYS=7
    ${fmMountPreLines [ "state" ]}ExecStart=${fleetDoctorDir}/storage-guard.sh
    TimeoutStartSec=3600
    Nice=5
    IOSchedulingClass=best-effort
    IOSchedulingPriority=7
  '';

  storageGuardTimer = ''
    # Crewship managed (Nix)
    [Unit]
    Description=Fleet storage guard every 5 min (Crewship managed)

    [Timer]
    OnBootSec=3min
    OnUnitActiveSec=5min
    Unit=crewship-storage-guard.service

    [Install]
    WantedBy=timers.target
  '';

  pressureGuardService = ''
    # Crewship managed (Nix)
    [Unit]
    Description=Fleet pressure guard - prune safe targets and alert above 70% disk or RAM (Crewship managed)
    ConditionPathExists=${fleetDoctorDir}/pressure-guard.sh

    [Service]
    Type=oneshot
    Environment=PATH=%h/.local/bin:%h/.bun/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
    ${envLine "RUNNER_UP_IMAGE" runnerUpImage}
    ${envLine "RUNNER_UP_DIND_IMAGE" runnerUpDindImage}
    ${envLine "FM_HOME" firstmateDir}
    Environment="STORAGE_DATA_DIR=${data_dir}"
    Environment=PRESSURE_PCT=70
    Environment=PRESSURE_REPEAT_MIN=30
    ${fmMountPreLines [ "state" ]}ExecStart=${fleetDoctorDir}/pressure-guard.sh
    TimeoutStartSec=1800
    Nice=5
    IOSchedulingClass=best-effort
    IOSchedulingPriority=7
  '';

  pressureGuardTimer = ''
    # Crewship managed (Nix)
    [Unit]
    Description=Fleet pressure guard every 5 min (Crewship managed)

    [Timer]
    OnBootSec=3min
    OnUnitActiveSec=5min
    Unit=crewship-pressure-guard.service

    [Install]
    WantedBy=timers.target
  '';

  workspaceGuardService = ''
    # Crewship managed (Nix)
    [Unit]
    Description=Workspace quota guard (pauses, never kills)

    [Service]
    ExecStart=/usr/local/bin/fm-workspace-guard watch
    Restart=always
    RestartSec=10s
    Nice=19
    MemoryMax=256M
    TasksMax=64

    [Install]
    WantedBy=default.target
  '';

  devtoolsBridgeReaperService = ''
    # Crewship managed (Nix)
    [Unit]
    Description=Fleet devtools-bridge reaper - stop idle attached chrome-devtools-axi bridges (Crewship managed)
    ConditionPathExists=${fleetDoctorDir}/devtools-bridge-reaper.sh

    [Service]
    Type=oneshot
    Environment=PATH=%h/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
    ExecStart=${fleetDoctorDir}/devtools-bridge-reaper.sh
    TimeoutStartSec=300
    Nice=5
  '';

  devtoolsBridgeReaperTimer = ''
    # Crewship managed (Nix)
    [Unit]
    Description=Fleet devtools-bridge reaper every 10 min (Crewship managed)

    [Timer]
    OnBootSec=6min
    OnUnitActiveSec=10min
    Unit=crewship-devtools-bridge-reaper.service

    [Install]
    WantedBy=timers.target
  '';
in
{
  home.file = lib.optionalAttrs guardsOn {
    "oss-fleet/doctor/crew-guard.sh".source = ../../blueprint/fleet/doctor/crew-guard.sh;
    "oss-fleet/doctor/docker-guard.sh" = {
      source = ../../blueprint/fleet/doctor/docker-guard.sh;
      executable = true;
    };
    "oss-fleet/doctor/dev-server-reaper.sh" = {
      source = ../../blueprint/fleet/doctor/dev-server-reaper.sh;
      executable = true;
    };
    "oss-fleet/doctor/storage-guard.sh" = {
      source = ../../blueprint/fleet/doctor/storage-guard.sh;
      executable = true;
    };
    "oss-fleet/doctor/pressure-guard.sh" = {
      source = ../../blueprint/fleet/doctor/pressure-guard.sh;
      executable = true;
    };
    "oss-fleet/doctor/worktree-prune.sh" = {
      source = ../../blueprint/fleet/doctor/worktree-prune.sh;
      executable = true;
    };
    "oss-fleet/doctor/treehouse-roots.py" = {
      source = ../../blueprint/fleet/doctor/treehouse-roots.py;
      executable = true;
    };
    "oss-fleet/doctor/devtools-bridge-reaper.sh" = {
      source = ../../blueprint/fleet/doctor/devtools-bridge-reaper.sh;
      executable = true;
    };
    ".config/systemd/user/crewship-docker-guard.service".text = dockerGuardService;
    ".config/systemd/user/crewship-docker-guard.timer".text = dockerGuardTimer;
    ".config/systemd/user/crewship-dev-server-reaper.service".text = devServerReaperService;
    ".config/systemd/user/crewship-dev-server-reaper.timer".text = devServerReaperTimer;
    ".config/systemd/user/crewship-storage-guard.service".text = storageGuardService;
    ".config/systemd/user/crewship-storage-guard.timer".text = storageGuardTimer;
    ".config/systemd/user/crewship-pressure-guard.service".text = pressureGuardService;
    ".config/systemd/user/crewship-pressure-guard.timer".text = pressureGuardTimer;
    ".config/systemd/user/crewship-devtools-bridge-reaper.service".text = devtoolsBridgeReaperService;
    ".config/systemd/user/crewship-devtools-bridge-reaper.timer".text = devtoolsBridgeReaperTimer;
    ".config/systemd/user/timers.target.wants/crewship-docker-guard.timer".source =
      cs.mkLink "crewship-docker-guard" "${userUnits}/crewship-docker-guard.timer";
    ".config/systemd/user/timers.target.wants/crewship-dev-server-reaper.timer".source =
      cs.mkLink "crewship-dev-server-reaper" "${userUnits}/crewship-dev-server-reaper.timer";
    ".config/systemd/user/timers.target.wants/crewship-storage-guard.timer".source =
      cs.mkLink "crewship-storage-guard" "${userUnits}/crewship-storage-guard.timer";
    ".config/systemd/user/timers.target.wants/crewship-pressure-guard.timer".source =
      cs.mkLink "crewship-pressure-guard" "${userUnits}/crewship-pressure-guard.timer";
    ".config/systemd/user/timers.target.wants/crewship-devtools-bridge-reaper.timer".source =
      cs.mkLink "crewship-devtools-bridge-reaper" "${userUnits}/crewship-devtools-bridge-reaper.timer";
  } // lib.optionalAttrs workspaceGuardOn {
    ".config/systemd/user/fm-workspace-guard.service".text = workspaceGuardService;
    ".config/systemd/user/default.target.wants/fm-workspace-guard.service".source =
      cs.mkLink "fm-workspace-guard" "${userUnits}/fm-workspace-guard.service";
  };
}
