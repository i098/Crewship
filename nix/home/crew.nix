# The crew account: home-manager links the home half of the rendered tasks (user units, scripts, configs).
# No sd-switch: its first run stopped every active user unit while the account's login sessions closed.
# Instead, manageUserUnits reloads the user manager, starts enabled timers and oneshot setup units,
# restarts long-running services whose unit text (including X-Restart-Triggers) changed, and stops
# previously managed units that left the generation.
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

    def run_ctl(*args):
        subprocess.run([systemctl, "--user", *args], check=False)

    def collect_enabled():
        units = {}
        for wants in ("default.target.wants", "timers.target.wants"):
            wdir = unit_dir / wants
            if not wdir.is_dir():
                continue
            for entry in sorted(wdir.iterdir()):
                name = entry.name
                if "@" in name or not (name.endswith(".service") or name.endswith(".timer")):
                    continue
                target = entry.resolve()
                if not target.is_file():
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

    current = collect_enabled()
    run_ctl("daemon-reload")

    # Stop units that were managed in the previous generation and removed from this one.
    for old_name in sorted(set(prev) - set(current)):
        run_ctl("stop", old_name)

    # Start enabled timers.
    for name in sorted(n for n in current if n.endswith(".timer")):
        run_ctl("start", "--no-block", name)

    # Run enabled oneshot setup units so ConditionPathExists and ordering take effect immediately.
    for name in sorted(n for n, meta in current.items() if n.endswith(".service") and meta["oneshot"]):
        run_ctl("start", name)

    # Start new long-running services and restart ones whose unit text or X-Restart-Triggers changed.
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
  home.activation.manageUserUnits = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
    xdg_runtime="''${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
    if [ -z "''${DRY_RUN:-}" ] && [ -S "$xdg_runtime/bus" ]; then
      export XDG_RUNTIME_DIR="$xdg_runtime"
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
