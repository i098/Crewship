# Opt-in memory caps (crewship.fleet.memory_caps): cap the account's whole user manager and
# protect system.slice from reclaim; the home module caps Rex and writes its limits.
{ lib, config, pkgs, cs, ... }:
let
  memoryCapsLib = import ./memory-caps-lib.nix { inherit lib; };
  facts = config.crewship.facts;
  caps = memoryCapsLib.compute {
    memtotal_mb = facts.memtotal_mb or null;
    swaptotal_mb = facts.swaptotal_mb or null;
  };
  on = (((cs.doc.fleet or { }).memory_caps or { }).enabled or false);
  startServices = cs.doc.start_services;
  uid = cs.host.uid;

  userDropIn = pkgs.writeText "60-crewship-memory.conf" (memoryCapsLib.userDropIn caps);
  sliceDropIn = pkgs.writeText "60-crewship-memory.conf" (memoryCapsLib.sliceDropIn caps);
  systemUnits = pkgs.runCommand "crewship-memory-caps-units" { } ''
    mkdir -p $out/lib/systemd/system/user@${toString uid}.service.d $out/lib/systemd/system/system.slice.d
    cp ${userDropIn} $out/lib/systemd/system/user@${toString uid}.service.d/60-crewship-memory.conf
    cp ${sliceDropIn} $out/lib/systemd/system/system.slice.d/60-crewship-memory.conf
  '';

  # Refuse the switch before system-manager links a cap below the user manager's current use.
  checkUse = pkgs.writeShellScript "crewship-system-memory-caps-check" ''
    set -eu
    sctl="''${CREWSHIP_MEMORY_CAPS_SYSTEMCTL:-${cs.paths.systemctl}}"
    current="$("$sctl" show -p MemoryCurrent --value "user@${toString uid}.service" 2>/dev/null || true)"
    case "$current" in ""|infinity|"[not set]"|*[!0-9]*) exit 0 ;; esac
    cap=$(( ${toString caps.userMaxMiB} * 1048576 ))
    if [ "$current" -ge "$cap" ]; then
      echo "crewship-memory-caps: user@${toString uid}.service uses $((current / 1048576)) MiB, at or above its ${toString caps.userMaxMiB} MiB cap; lower memory use and run the apply again" >&2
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
    user_unit="user@${toString uid}.service"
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
    low_bytes=$(( ${toString caps.systemLowMiB} * 1048576 ))
    set_if_changed system.slice MemoryLow "$low_bytes" "MemoryLow=${toString caps.systemLowMiB}M"
  '';
in
{
  config = lib.mkIf on {
    systemd.packages = [ systemUnits ];

    system-manager.preActivationAssertions.crewshipMemoryCaps = lib.mkIf startServices {
      enable = true;
      script = "${checkUse}";
    };

    systemd.services.crewship-memory-caps = lib.mkIf startServices {
      description = "Apply Crewship memory caps to running units (Crewship managed)";
      wantedBy = [ "system-manager.target" ];
      restartTriggers = [ userDropIn sliceDropIn ];
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        ExecStart = "${applyRuntime}";
      };
    };
  };
}
