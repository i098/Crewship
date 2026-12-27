{ lib, config, pkgs, cs, ... }:
let
  memoryCapsLib = import ./memory-caps-lib.nix { inherit lib; };
  facts = config.crewship.facts;
  caps = memoryCapsLib.compute {
    memtotal_mb = facts.memtotal_mb or null;
    swaptotal_mb = facts.swaptotal_mb or null;
  };
  on = (((cs.doc.fleet or { }).memory_caps or { }).enabled or true);
  startServices = cs.doc.start_services;
  user = cs.doc.user;
  workspace = cs.doc.workspace;
  home = cs.doc.home;
  fmHome = "${workspace}/firstmate";

  userSliceDropIn = pkgs.writeText "60-crewship-memory.conf" (memoryCapsLib.userSliceDropIn caps);
  sliceDropIn = pkgs.writeText "60-crewship-memory.conf" (memoryCapsLib.sliceDropIn caps);
  sshDropIn = pkgs.writeText "60-crewship-memory.conf" (memoryCapsLib.sshDropIn caps);
  tailscaleDropIn = pkgs.writeText "60-crewship-memory.conf" (memoryCapsLib.tailscaleDropIn caps);
  infinitarySliceDropIn = pkgs.writeText "60-crewship-memory.conf" (memoryCapsLib.infinitarySliceDropIn caps);
  infinitaryDropIn = pkgs.writeText "60-crewship-memory.conf" (memoryCapsLib.infinitaryServiceDropIn caps);
  systemUnits = pkgs.runCommand "crewship-memory-caps-units" { } ''
    mkdir -p \
      $out/lib/systemd/system/user.slice.d \
      $out/lib/systemd/system/system.slice.d \
      $out/lib/systemd/system/crew-recovery-ssh.service.d \
      $out/lib/systemd/system/ssh.service.d \
      $out/lib/systemd/system/sshd.service.d \
      $out/lib/systemd/system/tailmux.service.d \
      $out/lib/systemd/system/tailscaled.service.d \
      $out/lib/systemd/system/crewship-tailscaled.service.d \
      $out/lib/systemd/system/infinitary.service.d \
      $out/lib/systemd/user/app.slice.d \
      $out/lib/systemd/user/infinitary.service.d
    cp ${userSliceDropIn} $out/lib/systemd/system/user.slice.d/60-crewship-memory.conf
    cp ${sliceDropIn} $out/lib/systemd/system/system.slice.d/60-crewship-memory.conf
    cp ${sshDropIn} $out/lib/systemd/system/crew-recovery-ssh.service.d/60-crewship-memory.conf
    cp ${sshDropIn} $out/lib/systemd/system/ssh.service.d/60-crewship-memory.conf
    cp ${sshDropIn} $out/lib/systemd/system/sshd.service.d/60-crewship-memory.conf
    cp ${tailscaleDropIn} $out/lib/systemd/system/tailmux.service.d/60-crewship-memory.conf
    cp ${tailscaleDropIn} $out/lib/systemd/system/tailscaled.service.d/60-crewship-memory.conf
    cp ${tailscaleDropIn} $out/lib/systemd/system/crewship-tailscaled.service.d/60-crewship-memory.conf
    cp ${infinitaryDropIn} $out/lib/systemd/system/infinitary.service.d/60-crewship-memory.conf
    cp ${infinitarySliceDropIn} $out/lib/systemd/user/app.slice.d/60-crewship-memory.conf
    cp ${infinitaryDropIn} $out/lib/systemd/user/infinitary.service.d/60-crewship-memory.conf
  '';

  guardScript = ../../blueprint/fleet/doctor/memory-guard.sh;
  earlyoomIgnore = "^(sshd|sshd-session|ssh|tailmux|tailscaled|infinitary|systemd-journal)$";

  checkUse = pkgs.writeShellScript "crewship-system-memory-caps-check" ''
    set -eu
    sctl="''${CREWSHIP_MEMORY_CAPS_SYSTEMCTL:-${cs.paths.systemctl}}"
    current="$("$sctl" show -p MemoryCurrent --value user.slice 2>/dev/null || true)"
    case "$current" in ""|infinity|"[not set]"|*[!0-9]*) exit 0 ;; esac
    cap=$(( ${toString caps.userMaxMiB} * 1048576 ))
    if [ "$current" -ge "$cap" ]; then
      echo "crewship-memory-caps: user.slice uses $((current / 1048576)) MiB, at or above its ${toString caps.userMaxMiB} MiB cap; lower memory use and run the apply again" >&2
      exit 1
    fi
  '';

  applyRuntime = pkgs.writeShellScript "crewship-system-memory-caps-apply" ''
    set -eu
    sctl="''${CREWSHIP_MEMORY_CAPS_SYSTEMCTL:-${cs.paths.systemctl}}"
    prop() { "$sctl" show -p "$2" --value "$1" 2>/dev/null || true; }
    set_if_changed() {
      unit=$1
      name=$2
      desired=$3
      setting=$4
      if [ "$(prop "$unit" "$name")" != "$desired" ]; then
        "$sctl" set-property --runtime "$unit" "$setting"
      fi
    }
    user_unit="user.slice"
    user_bytes=$(( ${toString caps.userMaxMiB} * 1048576 ))
    if "$sctl" is-active --quiet "$user_unit"; then
      current="$(prop "$user_unit" MemoryCurrent)"
      case "$current" in ""|infinity|"[not set]"|*[!0-9]*) current=0 ;; esac
      if [ "$current" -lt "$user_bytes" ]; then
        set_if_changed "$user_unit" MemoryMax "$user_bytes" "MemoryMax=${toString caps.userMaxMiB}M"
      elif [ "$(prop "$user_unit" MemoryMax)" != "$user_bytes" ]; then
        echo "crewship-memory-caps: $user_unit uses $((current / 1048576)) MiB, at or above its ${toString caps.userMaxMiB} MiB cap, so the cap was not set on the running unit" >&2
      fi
    fi
    low_bytes=$(( ${toString caps.systemMinMiB} * 1048576 ))
    set_if_changed system.slice MemoryMin "$low_bytes" "MemoryMin=${toString caps.systemMinMiB}M"
  '';
in
{
  config = lib.mkIf on {
    systemd.packages = [ systemUnits ];

    environment.etc = lib.mkIf (!cs.nixos) {
      "systemd/user/app.slice.d/60-crewship-memory.conf".text = memoryCapsLib.infinitarySliceDropIn caps;
      "systemd/user/infinitary.service.d/60-crewship-memory.conf".text = memoryCapsLib.infinitaryServiceDropIn caps;
    };

    system-manager.preActivationAssertions.crewshipMemoryCaps = lib.mkIf startServices {
      enable = true;
      script = "${checkUse}";
    };

    systemd.services.crewship-memory-caps = lib.mkIf startServices {
      description = "Apply Crewship memory caps to running units (Crewship managed)";
      wantedBy = [ "system-manager.target" ];
      restartTriggers = [ userSliceDropIn sliceDropIn ];
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        ExecStart = "${applyRuntime}";
      };
    };

    systemd.services.crewship-memory-guard = lib.mkIf startServices {
      description = "Protect SSH, Tailscale and Infinitary, cap tmpfs, and alert on low memory (Crewship managed)";
      wantedBy = [ "multi-user.target" "system-manager.target" ];
      path = [ pkgs.bash pkgs.coreutils pkgs.gawk pkgs.procps pkgs.util-linux ];
      environment = {
        FM_HOME = fmHome;
        MEMORY_ALERT_USER = user;
        MEMORY_MEMINFO = "/proc/meminfo";
        MEMORY_MOUNTS = "/proc/mounts";
        MEMORY_PROC = "/proc";
        MEMORY_CGROUP_ROOT = "/sys/fs/cgroup";
        MEMORY_SYSTEM_MIN_MIB = toString caps.systemMinMiB;
        MEMORY_SSH_MIN_MIB = toString caps.sshMinMiB;
        MEMORY_TAILSCALE_MIN_MIB = toString caps.tailscaleMinMiB;
        MEMORY_INFINITARY_MIN_MIB = toString caps.infinitaryMinMiB;
        MEMORY_TMPFS_MAX_MIB = toString caps.tmpfsMaxMiB;
        MEMORY_ALERT_AVAIL_MIB = toString caps.alertAvailMiB;
        MEMORY_RESERVE_MIB = toString caps.reserveMiB;
        MEMORY_LIMIT_MIB = toString caps.userMaxMiB;
        MEMORY_TMPFS_ALERT_PCT = toString caps.tmpfsAlertPct;
        MEMORY_REPEAT_MIN = toString caps.alertRepeatMin;
        MEMORY_STATE_DIR = "/run/crewship-memory-guard";
        MEMORY_NOTIFY_MASTER = "${home}/oss-fleet/doctor/notify-master.sh";
      };
      restartTriggers = [ guardScript ];
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${pkgs.bash}/bin/bash ${guardScript}";
        TimeoutStartSec = "60s";
        OOMScoreAdjust = -900;
      };
    };

    systemd.timers.crewship-memory-guard = lib.mkIf startServices {
      description = "Run the Crewship memory guard every ${toString caps.guardIntervalSec} seconds (Crewship managed)";
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnBootSec = "5s";
        OnUnitActiveSec = "${toString caps.guardIntervalSec}s";
        AccuracySec = "1s";
        Unit = "crewship-memory-guard.service";
      };
    };

    systemd.services.crewship-earlyoom = lib.mkIf startServices {
      description = "Stop the largest crew run before memory runs out (Crewship managed)";
      wantedBy = [ "multi-user.target" "system-manager.target" ];
      serviceConfig = {
        Type = "simple";
        ExecStart = "${pkgs.earlyoom}/bin/earlyoom -M ${toString (caps.earlyoomTriggerMiB * 1024)},${toString (caps.earlyoomKillMiB * 1024)} -s 100,100 -r 60 --ignore '${earlyoomIgnore}'";
        Restart = "always";
        RestartSec = 2;
        OOMScoreAdjust = -1000;
        Nice = -20;
      };
    };
  };
}
