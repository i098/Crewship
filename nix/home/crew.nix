# The crew account: home-manager links the home half of the rendered tasks (user units, scripts, configs).
# No sd-switch: its first run stopped every active user unit while the account's login sessions closed.
# Instead, manageUserUnits reloads the user manager and manages ONLY Crewship-owned units whose symlinks
# resolve into /nix/store (leaving foreign units such as no-mistakes-daemon-* alone): it starts enabled
# timers and new oneshot setup units in batch so After=/Wants= ordering holds, restarts changed oneshots
# and long-running services (including X-Restart-Triggers changes), and stops removed managed units.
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

    home_dir = pathlib.Path(os.environ["HOME"])
    systemctl = os.environ.get("CREWSHIP_SYSTEMCTL", ${builtins.toJSON config.systemd.user.systemctlPath})
    managed_prefix = os.environ.get("CREWSHIP_MANAGED_PREFIX", "/nix/store/")
    unit_dir = home_dir / ".config/systemd/user"
    state_file = home_dir / ".local/state/crewship/managed-user-units.json"

    def run_ctl(*args):
        subprocess.run([systemctl, "--user", *args], check=False)

    def collect_from_dir(base_dir, require_prefix, read_beside=False):
        units = {}
        for wants in ("default.target.wants", "timers.target.wants"):
            wdir = base_dir / wants
            if not wdir.is_dir():
                continue
            for entry in sorted(wdir.iterdir()):
                name = entry.name
                if "@" in name or not (name.endswith(".service") or name.endswith(".timer")):
                    continue
                if read_beside:
                    # Rendered wants links point into the live home, which already holds the new
                    # generation after linkGeneration; read the unit file beside the wants folder.
                    candidate = base_dir / name
                    if not (candidate.is_symlink() or candidate.exists()):
                        continue
                    target = candidate.resolve()
                else:
                    target = entry.resolve()
                if not target.is_file():
                    continue
                if require_prefix and not str(target).startswith(managed_prefix):
                    continue
                raw = target.read_bytes()
                digest = hashlib.sha256(raw).hexdigest()
                is_oneshot = any(
                    line.strip() == "Type=oneshot"
                    for line in raw.decode("utf-8", errors="replace").splitlines()
                )
                units[name] = {"sha256": digest, "oneshot": is_oneshot}
        return units

    prev = {}
    if state_file.is_file():
        try:
            prev = json.loads(state_file.read_text(encoding="utf-8"))
        except Exception:
            prev = {}
    else:
        # First switch with this script on an existing Nix host: compare against oldGenPath
        # so changed services and oneshots restart while unchanged services stay running.
        old_gen = os.environ.get("CREWSHIP_OLD_GEN_PATH", "").strip()
        if old_gen:
            old_units = pathlib.Path(old_gen) / "home-files/.config/systemd/user"
            if old_units.is_dir():
                prev = collect_from_dir(old_units, require_prefix=False, read_beside=True)

    current = collect_from_dir(unit_dir, require_prefix=True)
    run_ctl("daemon-reload")

    # Stop managed units that left the generation.
    for old_name in sorted(set(prev) - set(current)):
        run_ctl("stop", old_name)

    # Start enabled timers.
    timers = sorted(n for n in current if n.endswith(".timer"))
    if timers:
        run_ctl("start", "--no-block", *timers)

    # Batch oneshot units so systemd honors After=/Wants= ordering across them;
    # restart oneshots whose recorded unit text or X-Restart-Triggers changed so RemainAfterExit units re-run.
    oneshot_start = []
    oneshot_restart = []
    for name in sorted(n for n, meta in current.items() if n.endswith(".service") and meta["oneshot"]):
        old_meta = prev.get(name)
        old_hash = old_meta["sha256"] if isinstance(old_meta, dict) else old_meta
        if old_hash is not None and old_hash != current[name]["sha256"]:
            oneshot_restart.append(name)
        else:
            oneshot_start.append(name)
    if oneshot_start:
        run_ctl("start", *oneshot_start)
    if oneshot_restart:
        run_ctl("restart", *oneshot_restart)

    # Start new long-running managed services and restart ones whose unit text or X-Restart-Triggers changed.
    for name in sorted(n for n, meta in current.items() if n.endswith(".service") and not meta["oneshot"]):
        old_meta = prev.get(name)
        old_hash = old_meta["sha256"] if isinstance(old_meta, dict) else old_meta
        if old_hash is not None and old_hash != current[name]["sha256"]:
            run_ctl("restart", "--no-block", name)
        else:
            run_ctl("start", "--no-block", name)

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
  home.activation.retireDispatcher = lib.hm.dag.entryBetween [ "linkGeneration" ] [ "writeBoundary" ] ''
    run ${pkgs.runtimeShell} ${../../blueprint/maintenance/retire-dispatcher.sh} offline ${config.systemd.user.systemctlPath}
  '';
  # After seedCargoConfig: the Blaze cargo unit copies ~/.cargo/config.toml and is skipped while it is absent.
  home.activation.manageUserUnits = lib.hm.dag.entryAfter [ "linkGeneration" "seedCargoConfig" ] ''
    xdg_runtime="''${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
    if [ -z "''${DRY_RUN:-}" ] && [ -S "$xdg_runtime/bus" ]; then
      export XDG_RUNTIME_DIR="$xdg_runtime"
      export CREWSHIP_OLD_GEN_PATH="''${oldGenPath:-}"
      ${manageUserUnitsScript}
    fi
  '';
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
