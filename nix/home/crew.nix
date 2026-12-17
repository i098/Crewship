# The crew account: home-manager links the home half of the rendered tasks (user units, scripts, configs).
# No sd-switch: its first run stopped every active user unit while the account's login sessions closed.
# Instead, manageUserUnits reloads the user manager and manages ONLY the units the home generation lists in its
# wants folders (leaving foreign units such as no-mistakes-daemon-* alone): it starts enabled timers and new
# oneshot setup units in batch so After=/Wants= ordering holds, restarts changed oneshots and long-running
# services (including X-Restart-Triggers changes), and stops removed managed units.
{ lib, cs, config, pkgs, ... }:
let
  inherit (cs.doc) user home;
  rendered = "${cs.render "home" home null}/files";
  # Firstmate runs only regular-file checks: its watcher and fm-check-register.sh refuse a symlink.
  # So every file under firstmate/state is split out of the linked tree and installed by the activation entry below.
  stateFiles = "\\( -name '*.check.sh' -o -path '*/firstmate/state/*' \\) ! -type d";
  files = pkgs.runCommand "crewship-home-links" { } ''
    cp -a ${rendered} $out
    chmod -R u+w $out
    find $out ${stateFiles} -delete
  '';
  checks = pkgs.runCommand "crewship-home-checks" { } ''
    mkdir $out
    cd ${rendered}
    find . ${stateFiles} -exec cp --parents {} $out \;
  '';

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
    failed = []

    def run_ctl(*args, allow=(0,)):
        if subprocess.run([systemctl, "--user", *args], check=False).returncode not in allow:
            failed.append(" ".join(args))

    def units_dir(gen_path):
        return pathlib.Path(gen_path) / "home-files/.config/systemd/user"

    def collect(gen_path):
        # A generation's own wants folders list the units it owns; a unit another tool linked into /nix/store is not
        # Crewship's. Rendered wants links point into the live home, so read the unit file kept beside the wants folder.
        base_dir = units_dir(gen_path)
        units = {}
        for wants in ("default.target.wants", "timers.target.wants"):
            wdir = base_dir / wants
            if not wdir.is_dir():
                continue
            for entry in sorted(wdir.iterdir()):
                name = entry.name
                if "@" in name or not (name.endswith(".service") or name.endswith(".timer")):
                    continue
                target = (base_dir / name).resolve()
                if not target.is_file():
                    continue
                raw = target.read_bytes()
                lines = [line.strip() for line in raw.decode("utf-8", errors="replace").splitlines()]
                units[name] = {
                    "sha256": hashlib.sha256(raw).hexdigest(),
                    "oneshot": "Type=oneshot" in lines,
                    "requires": [u for line in lines if line.startswith("Requires=") for u in line[9:].split()],
                }
        return units

    prev = {}
    if state_file.is_file():
        try:
            prev = json.loads(state_file.read_text(encoding="utf-8"))
        except Exception:
            prev = {}
    elif os.environ.get("CREWSHIP_OLD_GEN_PATH", "").strip():
        # First switch with this script on an existing Nix host: compare against oldGenPath
        # so changed services and oneshots restart while unchanged services stay running.
        prev = collect(os.environ["CREWSHIP_OLD_GEN_PATH"].strip())

    new_dir = units_dir(os.environ["CREWSHIP_NEW_GEN_PATH"])
    current = collect(os.environ["CREWSHIP_NEW_GEN_PATH"])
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

    run_ctl("daemon-reload")

    # Stop managed units that left the generation. A removed timer stops first, then its service, which ends a run
    # in progress (usage export, token report) without the timer starting another.
    removed = sorted(set(prev) - set(current))
    timers_gone = [n for n in removed if n.endswith(".timer")]
    for name in dict.fromkeys(timers_gone + [n[: -len(".timer")] + ".service" for n in timers_gone] + removed):
        if ours(name):
            # 5: the unit is no longer loaded because it was already stopped, as after a rollback.
            run_ctl("stop", name, allow=(0, 5))

    timers = sorted(n for n in current if n.endswith(".timer"))
    if timers:
        run_ctl("start", "--no-block", *timers)

    # A check unit a timer requires may refuse until its condition holds (the token suggestions receipt check does
    # until a manual cycle succeeds). Its refusal keeps that timer stopped by design, so it is queued, never awaited.
    gates = {u for n, meta in current.items() if n.endswith(".timer") for u in meta.get("requires", ())}

    # Batch oneshot units so systemd honors After=/Wants= ordering across them;
    # restart oneshots whose recorded unit text or X-Restart-Triggers changed so RemainAfterExit units re-run.
    oneshot_start = []
    oneshot_restart = []
    for name in sorted(n for n, meta in current.items() if n.endswith(".service") and meta["oneshot"]):
        if name in gates:
            run_ctl("restart" if changed(name) else "start", "--no-block", name)
        else:
            (oneshot_restart if changed(name) else oneshot_start).append(name)
    if oneshot_start:
        run_ctl("start", *oneshot_start)
    if oneshot_restart:
        run_ctl("restart", *oneshot_restart)

    # Start new long-running managed services and restart ones whose unit text or X-Restart-Triggers changed.
    for name in sorted(n for n, meta in current.items() if n.endswith(".service") and not meta["oneshot"]):
        run_ctl("restart" if changed(name) else "start", "--no-block", name)

    # A failed setup (such as a refused Firstmate pin) fails the switch and leaves the last good record, so the
    # next switch compares against it and tries again.
    if failed:
        sys.exit("crewship: these user unit actions failed, so this switch is not recorded: " + "; ".join(failed))
    state_file.parent.mkdir(parents=True, exist_ok=True)
    tmp = state_file.with_suffix(".tmp")
    tmp.write_text(json.dumps(current, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(state_file)
  '';
in
{
  imports = [ ../system/host.nix ./base.nix ./agents.nix ./ci.nix ./edge.nix ./messaging.nix ./desktop.nix ./guards.nix ];

  home = {
    username = user;
    homeDirectory = home;
    stateVersion = "26.11";
  };
  crewship.rendered = rendered;
  systemd.user.startServices = false;
  # Home Manager's own reload step runs `systemctl --user daemon-reload` even with startServices false. It stays empty:
  # manageUserUnits reloads when service management is on, and start_services false allows no reload (CONTRIBUTING.md).
  home.activation.reloadSystemd = lib.mkForce (lib.hm.dag.entryAfter [ "linkGeneration" ] "");
  home.activation.retireDispatcher = lib.hm.dag.entryBetween [ "linkGeneration" ] [ "writeBoundary" ] ''
    run ${pkgs.runtimeShell} ${../../blueprint/maintenance/retire-dispatcher.sh} offline ${config.systemd.user.systemctlPath}
  '';
  # After seedCargoConfig: the Blaze cargo unit copies ~/.cargo/config.toml and is skipped while it is absent.
  # With start_services false the switch writes units and their wants links but makes no systemd call (CONTRIBUTING.md),
  # and the record of the last managed generation stays, so the next managed switch catches up on what changed meanwhile.
  home.activation.manageUserUnits = lib.mkIf cs.doc.start_services (lib.hm.dag.entryAfter [ "linkGeneration" "seedCargoConfig" ] ''
    xdg_runtime="''${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
    if [ -z "''${DRY_RUN:-}" ] && [ -S "$xdg_runtime/bus" ]; then
      export XDG_RUNTIME_DIR="$xdg_runtime"
      export CREWSHIP_OLD_GEN_PATH="''${oldGenPath:-}"
      export CREWSHIP_NEW_GEN_PATH="$newGenPath"
      ${manageUserUnitsScript}
    fi
  '');
  home.activation.installChecks = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
    cd ${checks}
    find . ${stateFiles} | while read -r f; do
      dest="$HOME/''${f#./}"
      run mkdir -p "$(dirname "$dest")"
      run install -m 0700 "$f" "$dest.new"
      run mv -f "$dest.new" "$dest"
    done
  '';
  home.file = lib.genAttrs cs.renderedHomeEntries
    (name: { source = "${files}/${name}"; recursive = true; });
}
