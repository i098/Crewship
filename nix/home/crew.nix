# The crew account: home-manager links the home files that the native modules imported below write (user units,
# scripts, configs).
# No sd-switch: its first run stopped every active user unit while the account's login sessions closed.
# Instead, manageUserUnits reloads the user manager and manages ONLY the unit files of the home generation (leaving
# foreign units such as no-mistakes-daemon-* alone): it starts enabled sockets, then enabled timers and new oneshot
# setup units in batch so After=/Wants= ordering holds, restarts changed enabled oneshots and long-running services (including
# X-Restart-Triggers changes) except crewship-vnc and fm-imessage, which it only starts, and stops units that left the
# generation or are no longer enabled.
{ lib, cs, config, pkgs, ... }:
let
  inherit (cs.doc) user home workspace;
  firstmateDir = "${workspace}/firstmate";
  imessageCredentialFileExpr =
    if lib.hasPrefix "${home}/" cs.imessage.credentialFile
    then ''"$HOME/"${lib.escapeShellArg (lib.removePrefix "${home}/" cs.imessage.credentialFile)}''
    else lib.escapeShellArg cs.imessage.credentialFile;
  imessageRelayAssign =
    lib.optionalString (cs.imessage.alertRelayCmd != null)
      "FM_IMESSAGE_ALERT_RELAY_CMD=${lib.escapeShellArg cs.imessage.alertRelayCmd} ";
  manageUserUnitsScript = pkgs.writeScript "crewship-manage-user-units" ''
    #!${pkgs.python3}/bin/python3
    import hashlib
    import json
    import os
    import pathlib
    import subprocess
    import sys

    home_dir = pathlib.Path(os.environ["HOME"])
    systemctl = os.environ.get("CREWSHIP_SYSTEMCTL", ${builtins.toJSON config.systemd.user.systemctlPath})
    unit_dir = home_dir / ".config/systemd/user"
    state_file = home_dir / ".local/state/crewship/managed-user-units.json"
    old_gen = os.environ.get("CREWSHIP_OLD_GEN_PATH", "").strip()
    failed = []

    def run_ctl(*args, allow=(0,)):
        if subprocess.run([systemctl, "--user", *args], check=False).returncode not in allow:
            failed.append(" ".join(args))

    def units_dir(gen_path):
        return pathlib.Path(gen_path) / "home-files/.config/systemd/user"

    def collect(gen_path):
        # Every unit file of a generation is Crewship's, and its own wants folders say which ones it enables; a unit
        # another tool linked into /nix/store is in no generation. Rendered wants links point into the live home, so
        # read the unit file kept in the generation.
        base_dir = units_dir(gen_path)
        if not base_dir.is_dir():
            return {}
        enabled = {e.name for w in ("default.target.wants", "timers.target.wants", "sockets.target.wants") if (base_dir / w).is_dir()
                   for e in (base_dir / w).iterdir()}
        units = {}
        for entry in sorted(base_dir.iterdir()):
            name = entry.name
            if "@" in name or not name.endswith((".service", ".timer", ".socket")):
                continue
            target = entry.resolve()
            if not target.is_file():
                continue
            raw = target.read_bytes()
            lines = [line.strip() for line in raw.decode("utf-8", errors="replace").splitlines()]
            units[name] = {
                "sha256": hashlib.sha256(raw).hexdigest(),
                "oneshot": "Type=oneshot" in lines,
                "requires": [u for line in lines if line.startswith("Requires=") for u in line[9:].split()],
                "wanted": name in enabled,
            }
        return units

    def write_record(units):
        state_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(units, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        tmp.replace(state_file)

    prev = {}
    if state_file.is_file():
        try:
            prev = json.loads(state_file.read_text(encoding="utf-8"))
        except Exception:
            prev = {}
    elif old_gen:
        # No record yet, as on the first switch after main's crew.nix: the old generation's units are the ones that run.
        prev = collect(old_gen)

    new_dir = units_dir(os.environ["CREWSHIP_NEW_GEN_PATH"])
    current = collect(os.environ["CREWSHIP_NEW_GEN_PATH"])

    if sys.argv[1:] == ["--record-only"]:
        # start_services false allows no systemd call (CONTRIBUTING.md). The units that run now keep running, and a user
        # manager restart starts the staged ones, so the record holds both: the next managed switch then stops what left
        # either. A changed unit may then run either text, so its hash becomes one that matches no unit text: the next
        # managed switch restarts it also when it brings back the text that ran before.
        staged = {**current, **prev}
        for name in set(prev) & set(current):
            old = prev[name] if isinstance(prev[name], dict) else {"sha256": prev[name]}
            staged[name] = {**old, "wanted": old.get("wanted", True) or current[name]["wanted"]}
            if old.get("sha256") != current[name]["sha256"]:
                staged[name]["sha256"] = "staged"
        if staged:
            write_record(staged)
        sys.exit(0)

    new_files = {p.name for p in new_dir.iterdir()} if new_dir.is_dir() else set()

    def changed(name):
        old_meta = prev.get(name)
        old_hash = old_meta["sha256"] if isinstance(old_meta, dict) else old_meta
        return old_hash is not None and old_hash != current[name]["sha256"]

    def ours(name):
        # linkGeneration has removed the files of units that left the generation; a file still at such a path is a
        # unit someone else installed under the same name.
        path = unit_dir / name
        return name in new_files or not (path.exists() or path.is_symlink())

    def active(name):
        return subprocess.run([systemctl, "--user", "is-active", "--quiet", name], check=False).returncode == 0

    # Stop managed units that left the generation or are no longer enabled. A timer stops first, then its service, which
    # ends a run in progress (usage export, manual or timed token report) without the timer starting another.
    was_on = {n for n, meta in prev.items() if not isinstance(meta, dict) or meta.get("wanted", True)}
    is_on = {n for n, meta in current.items() if meta["wanted"]}
    gone = sorted((set(prev) - set(current)) | (was_on - is_on))
    timers_gone = [n for n in gone if n.endswith(".timer")]
    for name in dict.fromkeys(timers_gone + [n[: -len(".timer")] + ".service" for n in timers_gone] + gone):
        if ours(name):
            # 5: the unit is no longer loaded because it was already stopped, as after a rollback.
            run_ctl("stop", name, allow=(0, 5))

    # Reload only after the stops: a reload drops a removed timer's link to its service, and systemd then fails the
    # running timer ("Unit to trigger vanished") instead of stopping it.
    run_ctl("daemon-reload")

    # A timer that requires a check unit (the token suggestions receipt check) rearms only on a fresh pass of that
    # check, never on a RemainAfterExit pass from before: when the timer is stopped or the check changed, the check runs
    # again first. Its refusal (no completed cycle for these inputs) keeps the timer stopped by design, so it is the one
    # result that does not fail the switch. A running timer with an unchanged check is left as it is.
    gates = set()
    for name in sorted(n for n in is_on if n.endswith(".timer")):
        need = current[name]["requires"]
        gates.update(need)
        if need and (not active(name) or any(u in current and changed(u) for u in need)):
            if subprocess.run([systemctl, "--user", "restart", *need], check=False).returncode != 0:
                continue
        run_ctl("start", name)

    # A socket (rex.socket, which crewship-verify expects active) starts its service on the first connection.
    for name in sorted(n for n in is_on if n.endswith(".socket")):
        run_ctl("start", name)

    # Batch oneshot units so systemd honors After=/Wants= ordering across them;
    # restart oneshots whose recorded unit text or X-Restart-Triggers changed so RemainAfterExit units re-run.
    oneshot_start = []
    oneshot_restart = []
    for name in sorted(n for n in is_on - gates if n.endswith(".service") and current[n]["oneshot"]):
        (oneshot_restart if changed(name) else oneshot_start).append(name)
    if oneshot_start:
        run_ctl("start", *oneshot_start)
    if oneshot_restart:
        run_ctl("restart", *oneshot_restart)

    # Start new long-running services and restart ones whose unit text or X-Restart-Triggers changed. Each call waits
    # for its job, so a start that fails (such as at the start limit) fails the switch. A restart would end the review
    # desktop's session, and the iMessage bridge upgrades only through imessage-deploy (docs/imessage.md), so a switch
    # only starts those two.
    for name in sorted(n for n in is_on if n.endswith(".service") and not current[n]["oneshot"]):
        keep = name in ("crewship-vnc.service", "fm-imessage.service")
        run_ctl("restart" if changed(name) and not keep else "start", name)

    if failed:
        # A failed setup (such as a refused Firstmate pin) fails the switch. The record then also holds what this switch
        # may have started, so a retry runs the failed units again and a rollback stops the new ones and restarts the
        # changed ones.
        write_record({**prev, **current})
        sys.exit("crewship: these user unit actions failed, so the switch fails: " + "; ".join(failed))
    write_record(current)
  '';
  # The units step of a switch, also run by the rollback below. With start_services false, or with no user manager to
  # reach, it makes no systemd call (CONTRIBUTING.md) and adds the staged units to the record, so the next managed
  # switch catches up on what changed meanwhile.
  runManageUserUnits = if cs.doc.start_services then ''
    xdg_runtime="''${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
    if [ -S "$xdg_runtime/bus" ]; then
      export XDG_RUNTIME_DIR="$xdg_runtime"
      ${manageUserUnitsScript}
      if [ -x "$HOME/.local/bin/imessage-deploy.ts" ] && [ -d "$HOME/.local/share/crewship/imessage/stage" ]; then
        (
          # The activation PATH holds only home-manager's own tools, and the deploy tool runs flock and systemctl.
          # Unset STATE_DIRECTORY so a caller with systemd StateDirectory= (such as an older crewship-pull)
          # cannot redirect deploy.lock and bridge state into root's state directory.
          unset STATE_DIRECTORY
          ctl="''${CREWSHIP_SYSTEMCTL:-${config.systemd.user.systemctlPath}}"
          manager_env=$("$ctl" --user show-environment 2>/dev/null || true)
          manager_has() {
            printf '%s\n' "$manager_env" | {
              while IFS= read -r line; do
                case "$line" in
                  "$1="?*) exit 0 ;;
                esac
              done
              exit 1
            }
          }
          credential_file=${imessageCredentialFileExpr}
          has_credentials=0
          skip_reason="PHOTON_PROJECT_ID is not set or the ${cs.imessage.credentialName} credential file is missing or empty"
          export FM_IMESSAGE_PORT=${lib.escapeShellArg (toString cs.imessage.port)}
          bun_bin="${cs.callPkg ../pkgs/bun.nix { }}/bin/bun"
          alert_deploy() {
            [ -x "$HOME/.local/bin/imessage-selfheal.ts" ] || return 0
            arc=0
            FM_HOME="${firstmateDir}" ${imessageRelayAssign}"$bun_bin" "$HOME/.local/bin/imessage-selfheal.ts" "$@" || arc=$?
            if [ "$arc" -ne 0 ]; then
              echo "crewship: warning: imessage-selfheal.ts $* exited $arc" >&2
            fi
          }
          if [ -s "$credential_file" ]; then
            if [ -n "''${PHOTON_PROJECT_ID:-}" ]; then
              has_credentials=1
              # The slot inherits the user manager's environment, so pass the ID when activation has it but the
              # manager does not; systemctl reads its value from this process.
              if ! manager_has PHOTON_PROJECT_ID; then
                if ! "$ctl" --user import-environment PHOTON_PROJECT_ID >/dev/null 2>&1; then
                  skip_reason="could not pass PHOTON_PROJECT_ID to the user manager"
                  echo "crewship: iMessage deploy skipped: $skip_reason" >&2
                  has_credentials=0
                fi
              fi
            elif manager_has PHOTON_PROJECT_ID; then
              has_credentials=1
            fi
          fi
          if [ "$has_credentials" -eq 0 ]; then
            if [ "$skip_reason" = "PHOTON_PROJECT_ID is not set or the ${cs.imessage.credentialName} credential file is missing or empty" ]; then
              echo "crewship: iMessage deploy skipped: $skip_reason" >&2
            fi
            alert_deploy deploy-failed "$skip_reason"
          else
            export FM_DEPLOY_SYSTEMCTL=${config.systemd.user.systemctlPath} FM_IMESSAGE_DIR="$HOME/.local/share/crewship/imessage" PATH="${pkgs.util-linux}/bin:$PATH"
            rc=0
            "$bun_bin" "$HOME/.local/bin/imessage-deploy.ts" needed || rc=$?
            # 3 means a staged bridge waits, 0 means none; any other code fails the switch.
            if [ "$rc" -eq 3 ]; then
              drc=0
              "$bun_bin" "$HOME/.local/bin/imessage-deploy.ts" || drc=$?
              if [ "$drc" -ne 0 ]; then
                alert_deploy deploy-failed "imessage-deploy.ts failed with exit code $drc"
                exit "$drc"
              fi
              alert_deploy deploy-ok
            elif [ "$rc" -eq 0 ]; then
              alert_deploy deploy-ok
            else
              echo "crewship: imessage-deploy.ts needed failed with exit code $rc" >&2
              alert_deploy deploy-failed "imessage-deploy.ts needed failed with exit code $rc"
              exit "$rc"
            fi
          fi
        )
      fi
    else
      ${manageUserUnitsScript} --record-only
    fi
  '' else ''
    ${manageUserUnitsScript} --record-only
  '';
  # crewship-pull and bootstrap.sh run this from the failed generation, because the generation they go back to can be
  # main's crew.nix: its activation only starts timers, so it would leave a unit the failed switch added running.
  homeRollback = pkgs.writeShellScript "crewship-home-rollback" ''
    set -eu
    failed=$1 restore=$2
    # Home Manager compares a generation with current-home, which a switch that failed during activation never moved.
    # Naming the failed generation makes the restored one's writeBoundary set the profile back and its linkGeneration
    # remove the failed generation's links, such as the unit file of a service it added.
    gcroots="''${XDG_STATE_HOME:-$HOME/.local/state}/home-manager/gcroots"
    mkdir -p "$gcroots"
    ln -sfn "$failed" "$gcroots/current-home"
    "$restore/activate"
    if [ ! -e "$restore/crewship-home-rollback" ]; then
      # The record says what runs, including what the failed switch started; with no record the failed switch never
      # reached its units step, so what runs is the restored generation's.
      export CREWSHIP_OLD_GEN_PATH="$restore" CREWSHIP_NEW_GEN_PATH="$restore"
      ${runManageUserUnits}
    fi
  '';
in
{
  imports = [ ../system/host.nix ./base.nix ./tools.nix ./agents.nix ./ci.nix ./edge.nix ./messaging.nix ./desktop.nix ./guards.nix ./worker-caps.nix ];

  home = {
    username = user;
    homeDirectory = home;
    stateVersion = "26.11";
  };
  systemd.user.startServices = false;
  # Home Manager's own reload step runs `systemctl --user daemon-reload` even with startServices false. It stays empty:
  # manageUserUnits reloads when service management is on, and start_services false allows no reload (CONTRIBUTING.md).
  home.activation.reloadSystemd = lib.mkForce (lib.hm.dag.entryAfter [ "linkGeneration" ] "");
  home.activation.retireDispatcher = lib.hm.dag.entryBetween [ "linkGeneration" ] [ "writeBoundary" ] ''
    run ${pkgs.runtimeShell} ${../../blueprint/maintenance/retire-dispatcher.sh} offline ${config.systemd.user.systemctlPath}
  '';
  # Move pre-existing non-Nix-store paths out of the way before home-manager checks link targets,
  # so upgrading a pre-Nix or earlier-Nix host never aborts with "would be clobbered".
  home.activation.crewshipBackupOldPaths = lib.hm.dag.entryBefore [ "checkLinkTargets" ] ''
    if [ -z "''${DRY_RUN:-}" ]; then
      backup_dir="$HOME/.local/state/crewship/pre-nix-backup/$(date +%Y%m%d-%H%M%S)"
      for rel in \
        ".local/share/crewship/imessage/node_modules" \
        "oss-fleet/browsers/obscura" \
        "oss-fleet/browsers/obscura-worker" \
        "oss-fleet/browsers/voxl"; do
        target="$HOME/$rel"
        if [ -e "$target" ] || [ -L "$target" ]; then
          resolved=$(readlink -f "$target" 2>/dev/null || true)
          case "$resolved" in
            /nix/store/*) ;;
            *)
              run mkdir -p "$backup_dir/$(dirname "$rel")"
              run mv "$target" "$backup_dir/$rel"
              ;;
          esac
        fi
      done
    fi
  '';
  # After seedCargoConfig: the Blaze cargo unit copies ~/.cargo/config.toml and is skipped while it is absent.
  home.activation.manageUserUnits = lib.hm.dag.entryAfter [ "linkGeneration" "seedCargoConfig" ] ''
    if [ -z "''${DRY_RUN:-}" ]; then
      export CREWSHIP_OLD_GEN_PATH="''${oldGenPath:-}"
      export CREWSHIP_NEW_GEN_PATH="$newGenPath"
      ${runManageUserUnits}
    fi
  '';
  home.extraBuilderCommands = "ln -s ${homeRollback} $out/crewship-home-rollback";
}
