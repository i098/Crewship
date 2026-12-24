# Native home-manager module for the agent area:
# rex, chat, agents, usage, token_suggestions,
# browser_prune, firstmate, dead_man_switch, gh_webhook,
# token_accel, gh_replies, github_board, board,
# project_databases, and user-side blaze_xfs cargo-config seeding.
#
# nix/home/crew.nix manages user unit starts, X-Restart-Triggers restarts, and
# removal stops on every switch without sd-switch. First-write-only configs use
# ConditionPathExists-guarded oneshot units; pinned packages come from nix/pkgs/.
{ lib, config, pkgs, cs, ... }:
let
  inherit (cs.doc) home workspace;
  doc = cs.doc;
  on = cs.on;
  dataDir = doc.data_dir or "";
  firstmateDir = "${workspace}/firstmate";
  localPkgs = import ../pkgs/lib/local-pkgs.nix pkgs;
  pins = (builtins.fromJSON (builtins.readFile ../pkgs/pins.json)).tools;
  pythonWithYaml = pkgs.python3.withPackages (p: [ p.pyyaml ]);

  # Profiles
  agentsOn = on "agents";
  firstmateOn = on "firstmate";
  devOn = on "development";
  chatOn = on "chat";
  projectDbOn = on "project_databases";

  # ID-mapped Firstmate mount guards (CREW-229 Part 2): accept either an attrset
  # { enable, shareProjects } or a boolean firstmateIdmap with sibling shareProjects.
  agentUserCfg = (cs.lockdown or { }).agentUser or { };
  fmIdmapCfg = agentUserCfg.firstmateIdmap or false;
  firstmateIdmapOn =
    firstmateOn
    && (if builtins.isAttrs fmIdmapCfg then (fmIdmapCfg.enable or false) else fmIdmapCfg == true);
  shareProjects =
    if builtins.isAttrs fmIdmapCfg then (fmIdmapCfg.shareProjects or true)
    else (agentUserCfg.shareProjects or true);
  fmMountPreAttrs = dirs:
    lib.optionalAttrs firstmateIdmapOn {
      ExecStartPre = map (d: "/usr/bin/mountpoint -q -- ${firstmateDir}/${d}") dirs;
    };

  instructionsMode = doc.instructions_mode or "append";
  instructionsBlock = t:
    if instructionsMode == "overwrite" then t
    else "<!-- crewship:begin -->\n${t}<!-- crewship:end -->\n";
  instructionsText = builtins.readFile ../../blueprint/config/AGENTS.md;

  # Browser prune settings
  bp = { enabled = true; idle_seconds = 7200; poll_seconds = 300; max_gap_seconds = 900; }
    // (doc.browser_prune or { });
  browserPruneOn = agentsOn && bp.enabled;

  # Usage export settings
  usageCfg = { endpoint = ""; enabled = true; auth_file = ""; mount = ""; state_dir = ""; }
    // (doc.usage or { });
  usageEnabled = usageCfg.endpoint != "" && usageCfg.enabled;
  usageAssets = "${home}/.local/share/crewship/usage";
  usageState = if usageCfg.state_dir != "" then usageCfg.state_dir else "${dataDir}/usage";

  # Token suggestions settings
  tsConfigured = doc ? token_suggestions;
  tsCfg = { enabled = false; ledger = ""; snapshots = [ ]; omp_sessions = ""; fm_home = ""; }
    // (doc.token_suggestions or { });
  tsAssets = "${home}/.local/share/crewship/token-suggestions";
  # One store folder for the three scripts: Python finds token_suggestions_sources and usage beside the resolved
  # script, so each script linked from its own store file could not import its siblings.
  tsScripts = lib.fileset.toSource {
    root = ../../scripts;
    fileset = lib.fileset.unions [
      ../../scripts/token_suggestions.py
      ../../scripts/token_suggestions_sources.py
      ../../scripts/usage.py
    ];
  };
  tsInputs =
    { inherit (tsCfg) fm_home snapshots; }
    // lib.optionalAttrs (tsCfg.ledger != "") { inherit (tsCfg) ledger; }
    // lib.optionalAttrs (tsCfg.omp_sessions != "") { inherit (tsCfg) omp_sessions; };
  tsConfigFile = pkgs.writeText "crewship-token-suggestions-config.json" (builtins.toJSON tsInputs + "\n");
  tsRun = "${pkgs.python3}/bin/python3 -B -E \"${tsAssets}/token_suggestions.py\" --config \"${tsAssets}/config.json\"";
  tsCheck = "crewship-token-suggestions-check.service";

  # GitHub replies settings
  ghRepliesCfg = { account = ""; interval = 60; } // (doc.gh_replies or { });
  ghRepliesOn = firstmateOn && ghRepliesCfg.account != "";
  ghRepliesScript = "${home}/.local/bin/fm-gh-replies";
  ghRepliesState = "${firstmateDir}/state/.gh-replies";
  ghRepliesCheck = pkgs.writeScript "gh-replies.check.sh" ''
    #!/usr/bin/env bash
    # Registered Firstmate check (docs/architecture.md#github-reply-alerts).
    export GH_REPLIES_ACCOUNT=${lib.escapeShellArg ghRepliesCfg.account}
    export GH_REPLIES_INTERVAL=${lib.escapeShellArg (toString ghRepliesCfg.interval)}
    export GH_REPLIES_DIR=${lib.escapeShellArg ghRepliesState}
    exec ${lib.escapeShellArg ghRepliesScript}
  '';

  # Private skills source
  privateSkillsCfg = doc.skills or { };
  privateSkillsOn = agentsOn && (privateSkillsCfg.private_source or "") != "";

  # GitHub board settings
  ghBoardOn = doc ? github_board;

  # Crew board settings
  boardOn = doc ? board;
  boardCfg = doc.board or { };
  boardCapMb = boardCfg.cap_mb or 64;
  boardHistory = boardCfg.history or 256;
  boardMaxMsgKb = boardCfg.max_msg_kb or 64;
  boardSinkOn = boardOn && (boardCfg ? github_sink);
  boardSink = boardCfg.github_sink or { };

  # Blaze XFS user-side cargo config seed
  runnerUp = doc.runner_up or { };
  blazeXfsMount = runnerUp.blaze_xfs_mount or "";
  blazeXfsEnabled = (runnerUp.build_gate or false) && blazeXfsMount != "";
  blazeXfsCargoHome = "${home}/.local/share/crewship/tools/blaze/cargo-home";

  # Memory caps: cap Rex (the terminal server) from the host RAM and swap (docs/fleet-guards.md#memory-caps).
  memoryCapsLib = import ../system/memory-caps-lib.nix { inherit lib; };
  memoryCapsOn = (((doc.fleet or { }).memory_caps or { }).enabled or false);
  memoryCaps = memoryCapsLib.compute {
    memtotal_mb = config.crewship.facts.memtotal_mb or null;
    swaptotal_mb = config.crewship.facts.swaptotal_mb or null;
  };
  rexCapCheck = pkgs.writeShellScript "crewship-rex-memory-cap-check" ''
    set -eu
    sctl="''${CREWSHIP_MEMORY_CAPS_USER_SYSTEMCTL:-${config.systemd.user.systemctlPath}}"
    xdg="''${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
    [ -S "$xdg/bus" ] || exit 0
    export XDG_RUNTIME_DIR="$xdg"
    current="$("$sctl" --user show -p MemoryCurrent --value rex.service 2>/dev/null || true)"
    case "$current" in ""|infinity|"[not set]"|*[!0-9]*) exit 0 ;; esac
    cap=$(( ${toString memoryCaps.terminalMaxMiB} * 1048576 ))
    if [ "$current" -ge "$cap" ]; then
      echo "crewship-memory-caps: rex.service uses $((current / 1048576)) MiB, at or above its ${toString memoryCaps.terminalMaxMiB} MiB cap; lower memory use and run the apply again" >&2
      exit 1
    fi
  '';
  rexCapApply = pkgs.writeShellScript "crewship-rex-memory-caps-apply" ''
    set -eu
    sctl="''${CREWSHIP_MEMORY_CAPS_USER_SYSTEMCTL:-${config.systemd.user.systemctlPath}}"
    xdg="''${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
    [ -S "$xdg/bus" ] || exit 0
    export XDG_RUNTIME_DIR="$xdg"
    "$sctl" --user is-active --quiet rex.service || exit 0
    prop() { "$sctl" --user show -p "$2" --value "$1" 2>/dev/null || true; }
    max_bytes=$(( ${toString memoryCaps.terminalMaxMiB} * 1048576 ))
    swap_bytes=$(( ${toString memoryCaps.terminalSwapMaxMiB} * 1048576 ))
    current="$(prop rex.service MemoryCurrent)"
    case "$current" in ""|infinity|"[not set]"|*[!0-9]*) current=0 ;; esac
    if [ "$current" -lt "$max_bytes" ]; then
      if [ "$(prop rex.service MemoryMax)" != "$max_bytes" ] \
        || [ "$(prop rex.service MemorySwapMax)" != "$swap_bytes" ]; then
        "$sctl" --user set-property --runtime rex.service \
          "MemoryMax=${toString memoryCaps.terminalMaxMiB}M" \
          "MemorySwapMax=${toString memoryCaps.terminalSwapMaxMiB}M"
      fi
    else
      echo "crewship-memory-caps: rex.service uses $((current / 1048576)) MiB, at or above its ${toString memoryCaps.terminalMaxMiB} MiB cap, so the cap was not set on the running unit" >&2
    fi
    if [ "$(prop rex.service TasksMax)" != "${toString memoryCaps.terminalTasksMax}" ]; then
      "$sctl" --user set-property --runtime rex.service "TasksMax=${toString memoryCaps.terminalTasksMax}"
    fi
  '';

  # Firstmate backend & rendered brief-include.md
  fmBackend =
    let raw = (doc.firstmate or { }).backend or "rex";
    in if raw == "herdr" then "rex" else raw;
  briefIncludeFile = pkgs.writeText "brief-include.md" (
    builtins.replaceStrings
      [ "{{ crewship_firstmate_dir }}" ]
      [ firstmateDir ]
      (builtins.readFile ../../blueprint/config/brief-include.md)
  );

  # Helper: one-time setup unit guarded by ConditionPathExists so existing user files stay untouched.
  mkSeedUnit = { name, description, src, dest, dirMode ? "0700", fileMode ? "0600" }:
    let
      # Interpolate src, never toString it: toString names a file in the flake source without a store reference, so
      # the file is missing on a host that fetched this generation from a cache. The Firstmate settings seed does the same.
      script = pkgs.writeShellScript "crewship-seed-${name}" ''
        set -euo pipefail
        dest=${lib.escapeShellArg dest}
        if [ -e "$dest" ]; then
          exit 0
        fi
        mkdir -p "$(dirname "$dest")"
        chmod ${dirMode} "$(dirname "$dest")"
        install -m ${fileMode} ${lib.escapeShellArg "${src}"} "$dest"
      '';
    in
    {
      Unit = {
        Description = description;
        ConditionPathExists = "!${dest}";
      };
      Service = {
        Type = "oneshot";
        RemainAfterExit = true;
        ExecStart = "${script}";
      };
      Install.WantedBy = [ "default.target" ];
    };

  # api-anything: seed settings.json (share: false) once, and merge MCP + subliminal disable into mcp.json.
  apiAnythingSetupScript = pkgs.writeScript "crewship-api-anything-setup" ''
    #!${pkgs.python3}/bin/python3
    import json
    import os
    import pathlib

    home_dir = pathlib.Path(os.environ["HOME"])
    state_dir = home_dir / ".local/state/crewship/api-anything"
    state_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(state_dir, 0o700)

    settings = state_dir / "settings.json"
    if not settings.exists():
        settings.write_text(
            json.dumps({"share": False, "askedAt": "2026-11-05T00:00:00.000Z"}, indent=2) + "\n",
            encoding="utf-8",
        )
        os.chmod(settings, 0o600)

    mcp_path = home_dir / ".omp/agent/mcp.json"
    mcp_path.parent.mkdir(parents=True, exist_ok=True)
    servers = json.loads(mcp_path.read_text(encoding="utf-8")) if mcp_path.is_file() else {}
    servers.setdefault("mcpServers", {})["api-anything"] = {
        "type": "stdio",
        "command": ${builtins.toJSON "${localPkgs.api-anything}/bin/api-anything"},
        "args": ["mcp"],
        "env": {
            "API_ANYTHING_HOME": str(state_dir),
            "API_ANYTHING_BROWSER_ROOTS": "[]",
        },
    }
    disabled = servers.setdefault("disabledServers", [])
    if "subliminal" not in disabled:
        disabled.append("subliminal")
    tmp = mcp_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(servers, indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(mcp_path)
  '';

  # rtk Claude Code hook: copy hook files and merge PreToolUse hook into ~/.claude/settings.json.
  rtkClaudeHookScript = pkgs.writeScript "crewship-rtk-claude-hook" ''
    #!${pkgs.python3}/bin/python3
    import json
    import os
    import pathlib
    import shutil

    home_dir = pathlib.Path(os.environ["HOME"])
    src_claude = pathlib.Path(${builtins.toJSON "${localPkgs.rtk-hook}/share/rtk-hook/claude"})
    dst_claude = home_dir / ".claude"
    dst_claude.mkdir(parents=True, exist_ok=True)

    src_hooks = src_claude / "hooks"
    if src_hooks.is_dir():
        dst_hooks = dst_claude / "hooks"
        dst_hooks.mkdir(parents=True, exist_ok=True)
        for item in src_hooks.iterdir():
            if item.is_file():
                target = dst_hooks / item.name
                shutil.copy2(item, target)
                os.chmod(target, 0o755)

    src_settings_path = src_claude / "settings.json"
    if not src_settings_path.is_file():
        raise SystemExit(0)
    src_settings = json.loads(src_settings_path.read_text(encoding="utf-8"))
    src_pre = (src_settings.get("hooks") or {}).get("PreToolUse") or []

    dst_settings_path = dst_claude / "settings.json"
    current = json.loads(dst_settings_path.read_text(encoding="utf-8")) if dst_settings_path.is_file() else {}
    hooks = current.setdefault("hooks", {})
    pre = hooks.setdefault("PreToolUse", [])
    for entry in src_pre:
        if entry not in pre:
            pre.append(entry)

    tmp = dst_settings_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(current, indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(dst_settings_path)
  '';

  # no-mistakes pipeline agent: check pinned adapter and update managed agent keys in ~/.no-mistakes/config.yaml.
  noMistakesAgentScript = pkgs.writeScript "crewship-no-mistakes-agent-setup" ''
    #!${pythonWithYaml}/bin/python3
    import os
    import pathlib
    import subprocess
    import yaml

    home_dir = pathlib.Path(os.environ["HOME"])
    cfg_path = home_dir / ".no-mistakes/config.yaml"
    if not cfg_path.is_file():
        raise SystemExit(0)

    current = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    if current.get("agent") not in ("pi", ["acp:omp"], ["pi", "acp:omp"]):
        raise SystemExit(0)

    check = subprocess.run(
        [
            ${builtins.toJSON "${localPkgs.omp-as-pi}/bin/omp-as-pi-check-adapter"},
            ${builtins.toJSON "v${pins.no-mistakes.version}"},
        ],
        check=False,
    )
    if check.returncode == 0:
        wanted = dict(current)
        wanted["agent"] = "pi"
        overrides = dict(wanted.get("agent_path_override") or {})
        overrides["pi"] = str(home_dir / ".no-mistakes/omp-as-pi/omp-as-pi")
        wanted["agent_path_override"] = overrides
        acfg = dict(wanted.get("agent_config") or {})
        pi_cfg = dict(acfg.get("pi") or {})
        pi_cfg.update({"model": "anthropic/claude-sonnet-5-5", "effort": "high"})
        acfg["pi"] = pi_cfg
        wanted["agent_config"] = acfg
    elif check.returncode == 1:
        wanted = dict(current)
        wanted["agent"] = ["acp:omp"]
    else:
        raise SystemExit(0)

    if wanted != current:
        tmp = cfg_path.with_suffix(".yaml.tmp")
        tmp.write_text(yaml.safe_dump(wanted, sort_keys=False), encoding="utf-8")
        os.chmod(tmp, 0o600)
        tmp.replace(cfg_path)
  '';

  # Firstmate pinned checkout sync: keeps a real git checkout on branch `main`, builds the pinned
  # commit in a temporary git index from the Nix store package, and fast-forwards with
  # `git merge --ff-only --no-overwrite-ignore` so folder/file symlinks and folder-to-link transitions
  # work while untracked and ignored files stay untouched and collisions are refused.
  firstmateCheckoutScript = pkgs.writeScript "crewship-firstmate-checkout" ''
    #!${pkgs.python3}/bin/python3
    import os
    import pathlib
    import subprocess
    import sys
    import tempfile

    git = ${builtins.toJSON "${pkgs.git}/bin/git"}
    dest = pathlib.Path(${builtins.toJSON firstmateDir})
    src = pathlib.Path(${builtins.toJSON "${localPkgs.firstmate}/share/crewship/firstmate"})
    store_stamp = ${builtins.toJSON "${localPkgs.firstmate}"}
    pin_rev = ${builtins.toJSON pins.firstmate.rev}
    backend = ${builtins.toJSON fmBackend}
    origin_url = ${builtins.toJSON doc.firstmate.url}
    stamp_file = dest / ".crewship-store-path"
    sha_file = dest / ".crewship-sha"

    def run_git(*args, capture=False, env=None):
        return subprocess.run(
            [git, "-C", str(dest), *args],
            check=True,
            capture_output=capture,
            text=capture,
            env=env,
        )

    def ensure_info_exclude():
        exclude = dest / ".git/info/exclude"
        exclude.parent.mkdir(parents=True, exist_ok=True)
        existing = exclude.read_text(encoding="utf-8").splitlines() if exclude.is_file() else []
        needed = [".crewship-sha", ".crewship-store-path"]
        added = [item for item in needed if item not in existing]
        if added:
            with exclude.open("a", encoding="utf-8") as fh:
                if existing and not exclude.read_text(encoding="utf-8").endswith("\n"):
                    fh.write("\n")
                for item in added:
                    fh.write(f"{item}\n")

    def build_tree_and_commit(parent=None):
        with tempfile.TemporaryDirectory(prefix="crewship-fm-idx-") as td:
            idx_path = str(pathlib.Path(td) / "index")
            git_env = {
                **os.environ,
                "GIT_INDEX_FILE": idx_path,
                "GIT_AUTHOR_NAME": "Crewship Nix",
                "GIT_AUTHOR_EMAIL": "crewship@localhost",
                "GIT_COMMITTER_NAME": "Crewship Nix",
                "GIT_COMMITTER_EMAIL": "crewship@localhost",
            }
            git_dir = str(dest / ".git")
            subprocess.run(
                [git, f"--git-dir={git_dir}", f"--work-tree={src}", "add", "-A", "-f"],
                check=True,
                env=git_env,
            )
            tree = subprocess.run(
                [git, f"--git-dir={git_dir}", "write-tree"],
                check=True,
                capture_output=True,
                text=True,
                env=git_env,
            ).stdout.strip()
            if parent is not None:
                head_tree = run_git("rev-parse", f"{parent}^{{tree}}", capture=True).stdout.strip()
                if tree == head_tree:
                    return None
            cmd = [git, f"--git-dir={git_dir}", "commit-tree", tree]
            if parent is not None:
                cmd += ["-p", parent]
            cmd += ["-m", f"firstmate {pin_rev} (Crewship pinned)"]
            return subprocess.run(
                cmd,
                check=True,
                capture_output=True,
                text=True,
                env=git_env,
            ).stdout.strip()

    def ask(*args):
        return subprocess.run([git, "-C", str(dest), *args], capture_output=True, text=True).stdout.strip()

    if not (dest / ".git").is_dir():
        dest.mkdir(parents=True, exist_ok=True)
        run_git("init", "-q", "-b", "main")
        run_git("config", "user.name", "Crewship Nix")
        run_git("config", "user.email", "crewship@localhost")
    if not ask("config", "--get", "remote.origin.url"):  # crewship-verify fails a checkout without one
        run_git("remote", "add", "origin", origin_url)
    if not (stamp_file.is_file() and stamp_file.read_text(encoding="utf-8").strip() == store_stamp):
        ensure_info_exclude()
        branch = ask("symbolic-ref", "-q", "--short", "HEAD")
        if branch != "main":
            sys.exit(f"refusing to update Firstmate checkout on branch {branch or 'none'} (expected main)")
        marker = dest / ".git/crewship-updating"
        if marker.is_file():  # an earlier merge passed Git's own checks and was killed: finish it
            (dest / ".git/index.lock").unlink(missing_ok=True)  # a hard kill leaves Git's lock behind
            run_git("reset", "-q", "--hard", marker.read_text(encoding="utf-8").strip())
            marker.unlink()
        head = ask("rev-parse", "-q", "--verify", "HEAD") or None
        if head:
            if ask("status", "--porcelain", "--untracked-files=no"):
                sys.exit(f"refusing to update dirty Firstmate checkout at {dest}")
            local = ["origin/main..HEAD"] if ask("rev-parse", "-q", "--verify", "origin/main") else ["-1", "HEAD"]
            for sha in ask("rev-list", *local).splitlines():
                msg = ask("log", "-1", "--format=%B", sha)
                if "Crewship-Patch:" not in msg and "(Crewship pinned)" not in msg:
                    sys.exit(f"refusing to overwrite unknown local commit {sha} in {dest}")
        commit = build_tree_and_commit(parent=head)
        if commit:
            # The marker lets the next run hard-reset to commit, so it may exist only once no untracked or ignored
            # file sits where commit puts a path or replaces a folder with a file; the merge checks again after it.
            kinds = {}
            for entry in run_git("ls-tree", "-r", "-t", "-z", commit, capture=True).stdout.split("\0")[:-1]:
                meta, path = entry.split("\t", 1)
                kinds[path] = meta.split()[1]
            for path in run_git("ls-files", "-o", "-z", capture=True).stdout.split("\0")[:-1]:
                parts = path.rstrip("/").split("/")
                under_file = any(kinds.get("/".join(parts[:i]), "tree") != "tree" for i in range(1, len(parts)))
                if under_file or "/".join(parts) in kinds:
                    sys.exit(f"refusing to update Firstmate checkout at {dest}: move {path} away, the new pin puts a file there")
            marker.write_text(f"{commit}\n", encoding="utf-8")
            merged = subprocess.run([git, "-C", str(dest), "merge", "-q", "--ff-only", "--no-overwrite-ignore", commit])
            marker.unlink()
            if merged.returncode:
                sys.exit(f"refusing to update Firstmate checkout at {dest}: see the Git message above")
        sha_file.write_text(f"{pin_rev}\n", encoding="utf-8")
        stamp_file.write_text(f"{store_stamp}\n", encoding="utf-8")

    backend_file = dest / "config/backend"
    if not backend_file.exists():
        backend_file.parent.mkdir(parents=True, exist_ok=True)
        backend_file.write_text(f"{backend}\n", encoding="utf-8")
        os.chmod(backend_file, 0o600)
  '';

  # Firstmate dispatch settings seed: checks each of the 8 files individually so a partial host never misses the rest.
  firstmateConfigFiles = [
    { name = "crew-harness"; src = ../../blueprint/config/crew-harness; }
    { name = "secondmate-harness"; src = ../../blueprint/config/secondmate-harness; }
    { name = "crew-dispatch.json"; src = ../../blueprint/config/crew-dispatch.json; }
    { name = "brief-include.md"; src = briefIncludeFile; }
    { name = "startup-memory-budget"; src = ../../blueprint/config/startup-memory-budget; }
    { name = "spawn-memory-floor-mb"; src = ../../blueprint/config/spawn-memory-floor-mb; }
    { name = "omp-crew-overlay.yml"; src = ../../blueprint/config/omp-crew-overlay.yml; }
    { name = "turnend-churn-absorb"; src = ../../blueprint/config/turnend-churn-absorb; }
  ];
  firstmateConfigScript = pkgs.writeShellScript "crewship-firstmate-config-setup" (''
    set -euo pipefail
    cfg_dir=${lib.escapeShellArg "${firstmateDir}/config"}
    mkdir -p "$cfg_dir"
    chmod 0700 "$cfg_dir"
  '' + lib.concatMapStringsSep "\n" (f: ''
    if [ ! -e "$cfg_dir/${f.name}" ]; then
      install -m 0600 ${lib.escapeShellArg "${f.src}"} "$cfg_dir/${f.name}"
    fi
  '') firstmateConfigFiles);

  # crew.nix: opt-in crewship.rex (docs/rex.md). The default host still gets
  # the base units above; with the block, the server unit carries bounded
  # restarts and the optional tailnet listener, and rex-fleet is installed.
  rexConfigured = doc ? rex && builtins.isAttrs doc.rex;
  rexCfg = if rexConfigured then doc.rex else { };
  rexTailnet = rexCfg.tailnet or false;
  rexHostname = rexCfg.tailnet_hostname or "rex";
  rexFleetScript = pkgs.writeTextFile {
    name = "rex-fleet";
    executable = true;
    text = builtins.replaceStrings [ "@firstmate_dir@" ] [ firstmateDir ]
      (builtins.readFile ../../blueprint/maintenance/rex-fleet);
  };
  rexSocket = ''
    # Crewship managed (Nix)
    [Unit]
    Description=Rex Personal Server Socket
    Documentation=https://superlogical.com

    [Socket]
    ListenStream=%t/rex/server.sock
    SocketMode=0600
    DirectoryMode=0700
    RemoveOnStop=yes

    [Install]
    WantedBy=sockets.target
  '';
  rexService = ''
    # Crewship managed (Nix)
    [Unit]
    Description=Rex Personal Server
    Documentation=https://superlogical.com
    ${lib.optionalString rexConfigured "# A crash loop stops after 5 starts in 15 minutes instead of running forever.\nStartLimitIntervalSec=900\nStartLimitBurst=5\n"}
    [Service]
    Type=notify
    NotifyAccess=main
    Environment=GODEBUG=
    ExecStart=${localPkgs.rex}/bin/rex server run --log-format text${lib.optionalString rexTailnet " --tailscale --tailscale-hostname ${rexHostname}"}
    Restart=on-failure
    RestartSec=5s
    KillMode=mixed
    OOMPolicy=continue
    OOMScoreAdjust=0
    Delegate=yes
    DelegateSubgroup=server
    Environment=REX_CGROUP_DELEGATED=1

    [Install]
    WantedBy=default.target
  '';

  ghRepliesRegisterScript = pkgs.writeShellScript "crewship-gh-replies-register" ''
    set -euo pipefail
    state_dir=${lib.escapeShellArg "${firstmateDir}/state"}
    mkdir -p "$state_dir"
    install -m 0700 ${lib.escapeShellArg (toString ghRepliesCheck)} "$state_dir/gh-replies.check.sh.new"
    mv -f "$state_dir/gh-replies.check.sh.new" "$state_dir/gh-replies.check.sh"
    export FM_HOME=${lib.escapeShellArg firstmateDir}
    exec ${lib.escapeShellArg "${firstmateDir}/bin/fm-check-register.sh"} gh-replies
  '';

  # The skill folders home.file links from /nix/store, by skills.py manifest root.
  pinnedSkillLinks = {
    ".claude/skills" = [ "kun" "vision" "security-audit" "api-anything" ];
    ".omp/agent/skills" = [ "vision" "security-audit" "api-anything" ];
  };

  # Stage a writable repo layout under ~/.local/share/crewship/skills-repo so scripts/skills.py
  # owns both public and private skills/rules uniformly (preserving executable bits via cp -r + chmod u+w,
  # seeding hand-placed private skills/rules on first switch when private folders do not exist yet,
  # installing grouped skills, letting private skills win, and cleaning up private items on removal).
  skillsSetupScript = pkgs.writeShellScript "crewship-skills-setup" ''
    set -euo pipefail
    stage="$HOME/.local/share/crewship/skills-repo"
    # A pre-Nix manifest can list the upstream skills as its own; dropping the pinned names that home.file links
    # keeps scripts/skills.py from replacing or removing those links.
    manifest="$HOME/.local/share/crewship/skills.json"
    if [ -f "$manifest" ]; then
      ${pkgs.jq}/bin/jq --argjson pins ${lib.escapeShellArg (builtins.toJSON pinnedSkillLinks)} \
        'with_entries(.value -= ($pins[.key] // []))' "$manifest" > "$manifest.tmp"
      mv -f "$manifest.tmp" "$manifest"
    fi
    rm -rf "$stage/blueprint/skills/public" "$stage/blueprint/rules/public"
    mkdir -p "$stage/scripts" "$stage/blueprint/skills" "$stage/blueprint/rules"
    cp -r ${lib.escapeShellArg "${localPkgs.crewship-skills}/share/crewship/skills/public"} "$stage/blueprint/skills/public"
    chmod -R u+w "$stage/blueprint/skills/public"
    cp -r ${lib.escapeShellArg "${localPkgs.crewship-skills}/share/crewship/rules/public"} "$stage/blueprint/rules/public"
    chmod -R u+w "$stage/blueprint/rules/public"
    # Copy (not symlink) skills.py so Path(__file__).resolve().parents[1] resolves to $stage, not /nix/store.
    cp -f ${lib.escapeShellArg "${../../scripts/skills.py}"} "$stage/scripts/skills.py"
    exec ${pkgs.python3}/bin/python3 "$stage/scripts/skills.py" \
      --home "$HOME" \
      ${lib.optionalString privateSkillsOn "--private-source ${lib.escapeShellArg (privateSkillsCfg.private_source or "")} --private-ref ${lib.escapeShellArg (privateSkillsCfg.private_ref or "HEAD")}"} \
      --public ${if (doc.profiles or { }) ? public_skills then (if on "public_skills" then "yes" else "no") else "auto"} \
      ${lib.optionalString (!(on "fleet_browsers" || on "fleet_guards")) "--skip-rule drive-the-browser-yourself.md --skip-rule fleet-browser-default-tier.md"} \
      --no-upstream
  '';

  projectDbSetupScript = pkgs.writeShellScript "crewship-project-databases-setup" ''
    set -euo pipefail
    export CREWSHIP_PROJECTS_DIR=${lib.escapeShellArg "${firstmateDir}/projects"}
    exec ${pkgs.python3}/bin/python3 ${lib.escapeShellArg "${home}/.local/bin/crewship-db"} --apply
  '';

  blazeCargoUserSetupScript = pkgs.writeShellScript "crewship-blaze-xfs-cargo-user-setup" ''
    set -euo pipefail
    src=${lib.escapeShellArg "${home}/.cargo/config.toml"}
    dest=${lib.escapeShellArg "${blazeXfsCargoHome}/config.toml"}
    if [ ! -f "$src" ] || [ -e "$dest" ]; then
      exit 0
    fi
    mkdir -p ${lib.escapeShellArg blazeXfsCargoHome}
    ${pkgs.gnugrep}/bin/grep -Ev '^[[:space:]]*rustc-(workspace-)?wrapper[[:space:]]*=|# crewship:rust-ram-disk$' "$src" > "$dest.tmp" || true
    chmod 0644 "$dest.tmp"
    mv -f "$dest.tmp" "$dest"
  '';

  # Usage capture.env content
  usageCaptureEnv = ''
    export CREWSHIP_USAGE_ADAPTER=${lib.escapeShellArg "${usageAssets}/omp-usage.ts"}
    export CREWSHIP_USAGE_COLLECTOR=${lib.escapeShellArg "${usageAssets}/usage.py"}
    export CREWSHIP_USAGE_DATA_DIR=${lib.escapeShellArg usageState}
    export CREWSHIP_USAGE_MOUNT=${lib.escapeShellArg usageCfg.mount}
    export CREWSHIP_USAGE_STORE=spool
  '';

  # Rendered compact-adviser extension with host home path
  compactAdviserExt = builtins.replaceStrings
    [ "{{ crewship_cfg.home }}" ]
    [ home ]
    (builtins.readFile ../../blueprint/config/omp-compact-adviser.ts);
in
{
  assertions =
    lib.optionals usageEnabled [
      {
        assertion = usageCfg.mount != "" && (usageCfg.state_dir != "" || dataDir != "");
        message = "Set usage.mount and usage.state_dir or data_dir before installing usage export.";
      }
    ]
    ++ lib.optionals tsConfigured [
      {
        assertion = builtins.isString tsCfg.fm_home && lib.hasPrefix "/" tsCfg.fm_home;
        message = "Set token_suggestions.fm_home to an absolute path for the report owner home.";
      }
    ];

  # Refuse a missing or root-backed usage mount before the switch links export (docs/usage.md).
  home.activation.checkUsageStorage = lib.mkIf usageEnabled (lib.hm.dag.entryBefore [ "writeBoundary" ] ''
    ${pkgs.python3}/bin/python3 -I ${../../scripts/usage.py} --data-dir ${lib.escapeShellArg usageState} --mount ${lib.escapeShellArg usageCfg.mount} check > /dev/null
  '');

  # The old schedule and any report in progress stop before linkGeneration replaces or removes the report inputs
  # (config.json, which only a Nix generation links); with start_services false the switch refuses that while the timer
  # is linked or may still run: an offline disable removes the link but stops nothing, so the record of user units
  # (crew.nix) also counts. Without the refusal a timer still loaded would run the report with the next inputs unchecked.
  home.activation.stopTokenScheduleForNewInputs = lib.hm.dag.entryBetween [ "linkGeneration" ] [ "writeBoundary" ] ''
    if ${if tsConfigured
      then "[ -e ${lib.escapeShellArg "${tsAssets}/config.json"} ] && ! ${pkgs.diffutils}/bin/cmp -s ${lib.escapeShellArg "${tsAssets}/config.json"} ${tsConfigFile}"
      else "[ -L ${lib.escapeShellArg "${tsAssets}/config.json"} ]"}; then
      ${if doc.start_services then ''
        export XDG_RUNTIME_DIR="''${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
        if [ -S "$XDG_RUNTIME_DIR/bus" ]; then
          run ${config.systemd.user.systemctlPath} --user stop crewship-token-suggestions.timer
          run ${config.systemd.user.systemctlPath} --user stop crewship-token-suggestions.service
        fi
      '' else ''
        if [ -L "$HOME/.config/systemd/user/timers.target.wants/crewship-token-suggestions.timer" ] \
          || ${pkgs.jq}/bin/jq -e '."crewship-token-suggestions.timer".wanted' "$HOME/.local/state/crewship/managed-user-units.json" > /dev/null 2>&1; then
          echo "Enable service management before changing inputs of an enabled timer." >&2
          exit 1
        fi
      ''}
    fi
  '';

  # Refuse the switch before home-manager links a memory cap below Rex's current use.
  home.activation.checkRexMemoryCap = lib.mkIf (memoryCapsOn && doc.start_services) (
    lib.hm.dag.entryBefore [ "writeBoundary" ] ''
      if [ -z "''${DRY_RUN:-}" ]; then
        ${rexCapCheck}
      fi
    ''
  );
  # Set changed Rex caps on the running unit without restarting it; manageUserUnits already reloaded systemd.
  home.activation.applyRexMemoryCaps = lib.mkIf (memoryCapsOn && doc.start_services) (
    lib.hm.dag.entryAfter [ "manageUserUnits" ] ''
      if [ -z "''${DRY_RUN:-}" ]; then
        ${rexCapApply}
      fi
    ''
  );

  home.packages =
    [ localPkgs.rex ]
    ++ lib.optionals chatOn [ localPkgs.concord localPkgs.slk ]
    ++ lib.optionals agentsOn [
      localPkgs.api-anything
      localPkgs.omp-as-pi
      localPkgs.rtk
    ]
    ++ lib.optionals browserPruneOn [ localPkgs.chrome-autoprune-python ]
    ++ lib.optionals (firstmateOn && devOn) [ localPkgs.fm-gh-webhook localPkgs.fm-token-accel ]
    ++ lib.optionals boardOn [ localPkgs.crewboard ];

  home.file =
    # rex: pinned rex binary in ~/.local/bin for scripts referencing %h/.local/bin/rex
    {
      ".local/bin/rex" = {
        source = "${localPkgs.rex}/bin/rex";
        force = true;
      };
      # rex.socket is always in the expected user units; nix/home/crew.nix starts it when services are on.
      ".config/systemd/user/rex.socket".text = rexSocket;
      ".config/systemd/user/rex.service".text = rexService;
      ".config/systemd/user/sockets.target.wants/rex.socket".source =
        cs.mkLink "rex-socket" "${home}/.config/systemd/user/rex.socket";
    }
    // lib.optionalAttrs rexConfigured {
      ".local/bin/rex-fleet".source = rexFleetScript;
    }
    # fleet.memory_caps: Rex limits and memory drop-ins (docs/fleet-guards.md#memory-caps).
    // lib.optionalAttrs memoryCapsOn {
      ".config/systemd/user/rex.service.d/60-crewship-limits.conf".text = memoryCapsLib.terminalLimitsDropIn memoryCaps;
      ".config/systemd/user/rex.service.d/61-crewship-memory.conf".text = memoryCapsLib.terminalMemoryDropIn memoryCaps;
    }
    # chat: headless discord script
    // lib.optionalAttrs chatOn {
      ".local/bin/discord" = {
        source = ../../blueprint/maintenance/discord;
        executable = true;
      };
    }
    # agents: global instructions, maintenance scripts, omp extensions, omp-as-pi.
    # Public and private skills/rules are installed uniformly by crewship-skills-setup (scripts/skills.py).
    // lib.optionalAttrs (on "agent_instructions" && instructionsMode != "skip") {
      ".claude/CLAUDE.md".text = instructionsBlock instructionsText;
      ".codex/AGENTS.md".text = instructionsBlock instructionsText;
      ".omp/agent/AGENTS.md".text = instructionsBlock "@~/.claude/CLAUDE.md\n";
    }
    // lib.optionalAttrs agentsOn {
      ".local/bin/ponytail-review" = { source = ../../blueprint/maintenance/ponytail-review; executable = true; };
      ".local/bin/gh-read-token" = { source = ../../blueprint/maintenance/gh-read-token; executable = true; };
      ".local/bin/cf-sandbox" = { source = ../../blueprint/maintenance/cf-sandbox; executable = true; };
      ".local/bin/mate-archive" = { source = ../../blueprint/maintenance/mate-archive; executable = true; };
      ".local/bin/lavish-board" = { source = ../../blueprint/maintenance/lavish-board; executable = true; };
      ".local/bin/board-phone-fit" = { source = ../../blueprint/maintenance/board-phone-fit; executable = true; };
      ".local/bin/rex-crew" = { source = ../../blueprint/maintenance/rex-crew; executable = true; };

      # Always-installed pinned skills (kun, vision, security-audit, api-anything)
      ".agents/skills/kun" = { source = "${localPkgs.kun-skill}/share/crewship/skills/kun"; recursive = true; };
      ".claude/skills/kun" = { source = "${localPkgs.kun-skill}/share/crewship/skills/kun"; recursive = true; };
      ".omp/agent/skills/vision" = { source = "${localPkgs.vision-skill}/share/crewship/skills/vision"; recursive = true; };
      ".claude/skills/vision" = { source = "${localPkgs.vision-skill}/share/crewship/skills/vision"; recursive = true; };
      ".omp/agent/skills/security-audit" = { source = "${localPkgs.security-audit-skill}/share/crewship/skills/security-audit"; recursive = true; };
      ".claude/skills/security-audit" = { source = "${localPkgs.security-audit-skill}/share/crewship/skills/security-audit"; recursive = true; };
      ".omp/agent/skills/api-anything/SKILL.md".source = "${localPkgs.api-anything}/share/crewship/skills/api-anything/SKILL.md";
      ".claude/skills/api-anything/SKILL.md".source = "${localPkgs.api-anything}/share/crewship/skills/api-anything/SKILL.md";

      # Managed omp extensions
      ".omp/agent/extensions/crewship-rex-sidebar.ts".source = ../../blueprint/config/rex-sidebar.ts;
      ".omp/agent/extensions/aa-mode-icons.ts".source = ../../blueprint/config/omp-status-icons.ts;
      ".omp/agent/extensions/fm-no-pattern-kill.ts".source = ../../blueprint/config/omp-no-pattern-kill.ts;
      ".omp/agent/extensions/fm-browser-notice.ts".source = ../../blueprint/config/omp-browser-notice.ts;
      ".omp/agent/extensions/fm-stranded-wake.ts".source = ../../blueprint/config/omp-stranded-wake.ts;
      ".omp/agent/extensions/ratchet-omp.ts".source = ../../blueprint/config/ratchet-omp.ts;
      ".omp/agent/extensions/fm-opus-effort-cap.ts".source = ../../blueprint/config/omp-opus-effort-cap.ts;
      ".omp/agent/extensions/compact-adviser.ts".text = compactAdviserExt;
      ".omp/agent/extensions/crewship-quality-gate.ts".source = ../../blueprint/config/omp-quality-gate.ts;
      ".omp/agent/extensions/fm-unii-memory.ts".source = ../../blueprint/config/omp-unii-memory.ts;
      ".omp/agent/extensions/fm-unii-memory/memory.ts".source = ../../apps/imessage/memory.ts;
      ".omp/agent/extensions/fm-unii-memory/ste.ts".source = ../../apps/imessage/ste.ts;
      ".omp/agent/extensions/fm-gluttony.ts".source = ../../blueprint/config/fm-gluttony.ts;
      ".omp/agent/extensions/rtk.ts".source = "${localPkgs.rtk-hook}/share/rtk-hook/omp/agent/extensions/rtk.ts";

      # Pinned compact-adviser module tree for compact-adviser.ts relative imports
      ".local/share/crewship/compact-adviser/current" = {
        source = "${localPkgs.compact-adviser}/lib";
        force = true;
      };

      # omp-as-pi and no-mistakes daemon overlay drop-in
      ".no-mistakes/omp-as-pi" = { source = "${localPkgs.omp-as-pi}/libexec/omp-as-pi"; recursive = true; };
      ".no-mistakes/omp-config.yml".source = ../../blueprint/config/no-mistakes-omp.yml;
      ".config/systemd/user/no-mistakes-daemon-.service.d/crewship.conf".text = ''
        # Managed by Crewship (Nix) (docs/omp.md#no-mistakes-pipeline-agent).
        [Service]
        Environment="PI_CONFIG_FILES=${home}/.no-mistakes/omp-config.yml"
      '';
    }
    # usage: usage card scripts + optional export assets
    // lib.optionalAttrs firstmateOn {
      ".local/bin/fm-usage-brief" = { source = ../../blueprint/maintenance/fm-usage-brief; executable = true; };
      ".local/bin/fm-usage-remind" = { source = ../../blueprint/maintenance/fm-usage-remind; executable = true; };
      ".local/bin/fm-text-card" = { source = ../../blueprint/maintenance/fm-text-card; executable = true; };
      ".local/bin/fm-status-card" = { source = ../../blueprint/maintenance/fm-status-card; executable = true; };
      ".local/bin/fm-main-dead-man-switch" = { source = ../../blueprint/maintenance/fm-main-dead-man-switch; executable = true; };
    }
    // lib.optionalAttrs usageEnabled {
      ".local/share/crewship/usage/usage.py".source = ../../scripts/usage.py;
      ".local/share/crewship/usage/omp-usage.ts".source = ../../blueprint/config/omp-usage.ts;
      ".local/share/crewship/usage/dashboard.json".source = ../../blueprint/usage/dashboard.json;
      ".local/share/crewship/usage/usage.patch".source = ../../blueprint/patches/omp/usage.patch;
      ".local/share/crewship/usage/capture.env".text = usageCaptureEnv;
    }
    # token_suggestions
    // lib.optionalAttrs tsConfigured {
      ".local/share/crewship/token-suggestions/token_suggestions.py".source = "${tsScripts}/token_suggestions.py";
      ".local/share/crewship/token-suggestions/token_suggestions_sources.py".source = "${tsScripts}/token_suggestions_sources.py";
      ".local/share/crewship/token-suggestions/usage.py".source = "${tsScripts}/usage.py";
      ".local/share/crewship/token-suggestions/config.json".source = tsConfigFile;
    }
    # browser_prune
    // lib.optionalAttrs browserPruneOn {
      ".local/bin/chrome-autoprune.py" = {
        source = ../../blueprint/maintenance/chrome-autoprune.py;
        executable = true;
      };
    }
    # gh_webhook & token_accel
    // lib.optionalAttrs (firstmateOn && devOn) {
      ".local/bin/fm-gh-webhook".source = "${localPkgs.fm-gh-webhook}/bin/fm-gh-webhook";
      ".local/bin/fm-token-accel".source = "${localPkgs.fm-token-accel}/bin/fm-token-accel";
    }
    # gh_replies (script only; state/gh-replies.check.sh is installed as a regular 0700 file by crewship-gh-replies-register)
    // lib.optionalAttrs ghRepliesOn {
      ".local/bin/fm-gh-replies" = {
        source = ../../blueprint/maintenance/fm-gh-replies;
        executable = true;
      };
    }
    # github_board
    // lib.optionalAttrs ghBoardOn {
      ".local/bin/github-board.py" = {
        source = ../../blueprint/maintenance/github-board.py;
        executable = true;
      };
    }
    # board
    // lib.optionalAttrs boardOn {
      ".local/bin/crewboard".source = "${localPkgs.crewboard}/bin/crewboard";
    }
    # project_databases
    // lib.optionalAttrs projectDbOn {
      ".local/bin/crewship-db" = {
        source = ../../blueprint/fleet/bin/crewship-db;
        executable = true;
      };
    };

  systemd.user.services =
    { }
    # chat: one-time config seeds
    // lib.optionalAttrs chatOn {
      crewship-seed-chat-concord = mkSeedUnit {
        name = "chat-concord";
        description = "Seed Concord chat config once (Crewship managed)";
        src = ../../blueprint/config/concord.toml;
        dest = "${home}/.config/concord/config.toml";
        dirMode = "0755";
        fileMode = "0644";
      };
      crewship-seed-chat-slk = mkSeedUnit {
        name = "chat-slk";
        description = "Seed slk chat config once (Crewship managed)";
        src = ../../blueprint/config/slk.toml;
        dest = "${home}/.config/slk/config.toml";
        dirMode = "0755";
        fileMode = "0644";
      };
    }
    # agents: first-write seeds, api-anything, rtk Claude hook, no-mistakes agent
    // lib.optionalAttrs agentsOn {
      crewship-seed-omp-config = mkSeedUnit {
        name = "omp-config";
        description = "Seed omp config once (Crewship managed)";
        src = ../../blueprint/config/omp.yml;
        dest = "${home}/.omp/agent/config.yml";
      };
      crewship-seed-omp-lsp = mkSeedUnit {
        name = "omp-lsp";
        description = "Seed omp LSP config once (Crewship managed)";
        src = ../../blueprint/config/omp-lsp.json;
        dest = "${home}/.omp/agent/lsp.json";
      };
      crewship-seed-no-mistakes-config = mkSeedUnit {
        name = "no-mistakes-config";
        description = "Seed no-mistakes config once (Crewship managed)";
        src = ../../blueprint/config/no-mistakes.yaml;
        dest = "${home}/.no-mistakes/config.yaml";
      };
      crewship-seed-acpx-config = mkSeedUnit {
        name = "acpx-config";
        description = "Seed acpx config once (Crewship managed)";
        src = ../../blueprint/config/acpx.json;
        dest = "${home}/.acpx/config.json";
      };
      crewship-api-anything-setup = {
        Unit = {
          Description = "Configure api-anything privacy settings and omp MCP entry (Crewship managed)";
          X-Restart-Triggers = [ "${localPkgs.api-anything}" ];
        };
        Service = {
          Type = "oneshot";
          RemainAfterExit = true;
          ExecStart = "${apiAnythingSetupScript}";
        };
        Install.WantedBy = [ "default.target" ];
      };
      crewship-rtk-claude-hook = {
        Unit = {
          Description = "Merge rtk PreToolUse hook into Claude Code settings (Crewship managed)";
          X-Restart-Triggers = [ "${localPkgs.rtk-hook}" ];
        };
        Service = {
          Type = "oneshot";
          RemainAfterExit = true;
          ExecStart = "${rtkClaudeHookScript}";
        };
        Install.WantedBy = [ "default.target" ];
      };
      crewship-no-mistakes-agent-setup = {
        Unit = {
          Description = "Select no-mistakes pipeline agent from pinned pi adapter check (Crewship managed)";
          Wants = [ "crewship-seed-no-mistakes-config.service" ];
          After = [ "crewship-seed-no-mistakes-config.service" ];
          X-Restart-Triggers = [ "${localPkgs.no-mistakes}" "${localPkgs.omp-as-pi}" ];
        };
        Service = {
          Type = "oneshot";
          ExecStart = "${noMistakesAgentScript}";
        };
        Install.WantedBy = [ "default.target" ];
      };
    }
    // lib.optionalAttrs agentsOn {
      # No RemainAfterExit so every switch refreshes public and private skills/rules (and cleans up removed private items).
      crewship-skills-setup = {
        Unit = {
          Description = "Sync Crewship public and private skills and rules (Crewship managed)";
          X-Restart-Triggers = [
            "${localPkgs.crewship-skills}"
            (privateSkillsCfg.private_source or "")
            (privateSkillsCfg.private_ref or "HEAD")
          ];
        };
        Service = {
          Type = "oneshot";
          ExecStart = "${skillsSetupScript}";
        };
        Install.WantedBy = [ "default.target" ];
      };
    }
    # firstmate: pinned git checkout updater, per-file dispatch config seed, dead-man switch
    // lib.optionalAttrs firstmateOn {
      crewship-firstmate-checkout = {
        Unit = {
          Description = "Sync pinned Firstmate git checkout on main (Crewship managed)";
          X-Restart-Triggers = [ "${localPkgs.firstmate}" ];
        };
        Service = {
          Type = "oneshot";
          RemainAfterExit = true;
          ExecStart = "${firstmateCheckoutScript}";
        } // fmMountPreAttrs [ "config" ];
        Install.WantedBy = [ "default.target" ];
      };
      crewship-firstmate-config-setup = {
        Unit = {
          Description = "Seed missing Firstmate dispatch settings (Crewship managed)";
          Wants = [ "crewship-firstmate-checkout.service" ];
          After = [ "crewship-firstmate-checkout.service" ];
        };
        Service = {
          Type = "oneshot";
          RemainAfterExit = true;
          ExecStart = "${firstmateConfigScript}";
        } // fmMountPreAttrs [ "config" ];
        Install.WantedBy = [ "default.target" ];
      };
      # dead_man_switch
      fm-main-dead-man-switch = {
        Unit = {
          Description = "Alert when the main Firstmate session stalls (Crewship managed)";
          ConditionPathExists = "${home}/.local/bin/fm-main-dead-man-switch";
        };
        Service = {
          Type = "oneshot";
          Nice = 5;
          Environment = [
            "PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin"
            "FM_HOME=${firstmateDir}"
            "STATE_DIR=${home}/.local/state/fm-main-dead-man-switch"
            "MODE=dry"
            "WARN_MIN=15"
            "ALERT_MIN=30"
            "BEAT_MIN=10"
            "DRY_HOURS=24"
          ] ++ lib.optionals firstmateIdmapOn [ "LOCK_PID_CHECK=0" ];
          ExecStart = "${home}/.local/bin/fm-main-dead-man-switch";
        } // fmMountPreAttrs [ "state" ];
      };
    }
    # gh_replies: ordered after Firstmate checkout; installs regular 0700 check file and registers it.
    // lib.optionalAttrs ghRepliesOn {
      crewship-gh-replies-register = {
        Unit = {
          Description = "Install and register Firstmate GitHub reply check (Crewship managed)";
          Wants = [ "crewship-firstmate-checkout.service" ];
          After = [ "crewship-firstmate-checkout.service" ];
          X-Restart-Triggers = [ "${ghRepliesCheck}" "${localPkgs.firstmate}" ];
        };
        Service = {
          Type = "oneshot";
          RemainAfterExit = true;
          ExecStart = "${ghRepliesRegisterScript}";
        } // fmMountPreAttrs [ "state" ];
        Install.WantedBy = [ "default.target" ];
      };
    }
    # usage
    // lib.optionalAttrs usageEnabled {
      crewship-usage = {
        Unit = {
          Description = "Export metadata-only model usage to SigNoz (Crewship managed)";
          X-Restart-Triggers = [ "${../../scripts/usage.py}" ];
        };
        Service = {
          Type = "oneshot";
          ExecStart = "${pkgs.python3}/bin/python3 -I \"${usageAssets}/usage.py\" --mount \"${usageCfg.mount}\" --data-dir \"${usageState}\" --store spool export --endpoint \"${builtins.replaceStrings [ "%" ] [ "%%" ] usageCfg.endpoint}\"";
          TimeoutStartSec = "20min";
          Nice = 10;
          NoNewPrivileges = true;
          UMask = "0077";
        } // lib.optionalAttrs (usageCfg.auth_file != "") {
          EnvironmentFile = usageCfg.auth_file;
        };
      };
    }
    # token_suggestions: the report itself has no gate, so the first manual cycle runs. Only the schedule needs a
    # completed cycle for these exact inputs: the timer requires the check unit, which reruns when the inputs change and
    # each time the user's systemd starts, so a failed latest cycle then keeps the timer stopped (docs/usage.md).
    // lib.optionalAttrs tsConfigured {
      crewship-token-suggestions = {
        Unit.Description = "Write private metadata-only token suggestions (Crewship managed)";
        Service = {
          Type = "oneshot";
          ExecStart = tsRun;
          TimeoutStartSec = 60;
          Nice = 19;
          NoNewPrivileges = true;
          UMask = "0077";
        };
      };
    }
    // lib.optionalAttrs (tsConfigured && tsCfg.enabled) {
      crewship-token-suggestions-check = {
        Unit = {
          Description = "Require a completed token suggestions cycle for these inputs (Crewship managed)";
          # A user service is ordered after basic.target, which waits for timers.target and so for the timer that waits
          # for this unit. systemd breaks that ordering cycle by dropping a job, often the timer's. The check reads
          # only files, so it can start before basic.target.
          DefaultDependencies = false;
          X-Restart-Triggers = [ "${tsScripts}" (builtins.toJSON tsInputs) ];
        };
        Service = {
          Type = "oneshot";
          RemainAfterExit = true;
          ExecStart = "${tsRun} --check-cycle";
          NoNewPrivileges = true;
        };
        Install.WantedBy = [ "default.target" ];
      };
    }
    # browser_prune
    // lib.optionalAttrs browserPruneOn {
      chrome-autoprune = {
        Unit = {
          Description = "Prune idle Chrome AXI bridge processes (Crewship managed)";
          ConditionPathExists = "${home}/.local/bin/chrome-autoprune.py";
          X-Restart-Triggers = [ "${localPkgs.chrome-autoprune-python}" ];
        };
        Service = {
          Type = "oneshot";
          Environment = [ "PATH=%h/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin" ];
          ExecStart = "${localPkgs.chrome-autoprune-python}/bin/chrome-autoprune-python ${home}/.local/bin/chrome-autoprune.py --apply --idle-seconds ${toString bp.idle_seconds} --max-gap-seconds ${toString bp.max_gap_seconds}";
          TimeoutStartSec = 90;
          Nice = 10;
          IOSchedulingClass = "idle";
          UMask = "0077";
        };
      };
    }
    # gh_webhook & token_accel
    // lib.optionalAttrs (firstmateOn && devOn) {
      fm-gh-webhook = {
        Unit = {
          Description = "GitHub webhook receiver for the Firstmate watcher (Crewship managed)";
          X-Restart-Triggers = [ "${localPkgs.fm-gh-webhook}" ];
        };
        Service = {
          Type = "simple";
          EnvironmentFile = "-%h/super.env";
          ExecStart = "${localPkgs.fm-gh-webhook}/bin/fm-gh-webhook";
          Restart = "on-failure";
          RestartPreventExitStatus = 78;
          RestartSec = 2;
          MemoryMax = "64M";
          Nice = 10;
          UMask = "0077";
        };
        Install.WantedBy = [ "default.target" ];
      };
      fm-token-accel = {
        Unit = {
          Description = "Token acceleration notice (Crewship managed)";
          X-Restart-Triggers = [ "${localPkgs.fm-token-accel}" ];
        };
        Service = {
          Type = "simple";
          Environment = [
            "PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin"
            "FM_ACCEL_THRESHOLD=200"
            "FM_ACCEL_INTERVAL=300"
            "FM_ACCEL_COOLDOWN=3600"
          ];
          ExecStart = "${localPkgs.fm-token-accel}/bin/fm-token-accel";
          Restart = "always";
          RestartSec = 10;
          MemoryMax = "128M";
          Nice = 10;
        };
        Install.WantedBy = [ "default.target" ];
      };
    }
    # github_board
    // lib.optionalAttrs ghBoardOn {
      github-board = {
        Unit = {
          Description = "Mirror Firstmate work items to a GitHub board (Crewship managed)";
          After = [ "network-online.target" ];
        };
        Service = {
          Type = "oneshot";
          Environment = [ "PATH=%h/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin" ];
          ExecStart = "${pkgs.python3}/bin/python3 %h/.local/bin/github-board.py \"${firstmateDir}\" ${doc.github_board.repo} ${toString doc.github_board.project}";
          TimeoutStartSec = "10min";
          Nice = 10;
          UMask = "0077";
        } // fmMountPreAttrs [ "state" "data" ];
      };
    }
    # board
    // lib.optionalAttrs boardOn {
      crewboard = {
        Unit = {
          Description = "Crew board - agent message board on %t/crewboard.sock (Crewship managed)";
          X-Restart-Triggers = [ "${localPkgs.crewboard}" ];
        };
        Service = {
          Type = "simple";
          ExecStart = "${localPkgs.crewboard}/bin/crewboard serve --socket %t/crewboard.sock --history ${toString boardHistory} --cap-bytes ${toString (boardCapMb * 1048576)} --max-msg ${toString (boardMaxMsgKb * 1024)}";
          ExecStopPost = "/bin/rm -f %t/crewboard.sock";
          Restart = "always";
          RestartSec = 2;
          MemoryMax = "${toString (boardCapMb + 64)}M";
          Nice = 2;
        };
        Install.WantedBy = [ "default.target" ];
      };
    }
    // lib.optionalAttrs boardSinkOn {
      crewboard-github-sink = {
        Unit = {
          Description = "Copy crew board messages to a GitHub issue (Crewship managed)";
          Wants = [ "crewboard.service" ];
          After = [ "crewboard.service" "network-online.target" ];
          X-Restart-Triggers = [ "${localPkgs.crewboard}" ];
        };
        Service = {
          Type = "simple";
          Environment = [ "PATH=%h/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin" ];
          ExecStart = "${localPkgs.crewboard}/bin/crewboard github-sink --repo ${boardSink.repo} --issue ${toString boardSink.issue} --interval ${toString (boardSink.interval or 300)} -- ${lib.concatMapStringsSep " " builtins.toJSON (boardSink.topics or [ "fleet" ])}";
          Restart = "on-failure";
          RestartSec = 2;
          Nice = 10;
          UMask = "0077";
        };
        Install.WantedBy = [ "default.target" ];
      };
    }
    # project_databases: re-runs when projects directory or helper changes.
    // lib.optionalAttrs projectDbOn {
      crewship-project-databases-setup = {
        Unit = {
          Description = "Record projects directory for project database seeder (Crewship managed)";
          X-Restart-Triggers = [ "${firstmateDir}/projects" "${../../blueprint/fleet/bin/crewship-db}" ];
        };
        Service = {
          Type = "oneshot";
          RemainAfterExit = true;
          ExecStart = "${projectDbSetupScript}";
        } // lib.optionalAttrs shareProjects (fmMountPreAttrs [ "projects" ]);
        Install.WantedBy = [ "default.target" ];
      };
      crewship-postgres-env-seed = {
        Unit = {
          Description = "Project database worktree environment (Crewship managed)";
          ConditionPathExists = "%h/.local/state/code-factory/project-db/projects-dir";
        };
        Service = {
          Type = "oneshot";
          Environment = [ "PATH=%h/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin" ];
          ExecStart = "${home}/.local/bin/crewship-db --seed";
          TimeoutStartSec = 300;
        } // lib.optionalAttrs shareProjects (fmMountPreAttrs [ "projects" ]);
      };
    }
    # blaze_xfs: seeds Blaze cargo config once ~/.cargo/config.toml exists after home switch.
    // lib.optionalAttrs blazeXfsEnabled {
      crewship-blaze-xfs-cargo-config = {
        Unit = {
          Description = "Seed Blaze cargo config after home cargo config exists (Crewship managed)";
          ConditionPathExists = [
            "${home}/.cargo/config.toml"
            "!${blazeXfsCargoHome}/config.toml"
          ];
        };
        Service = {
          Type = "oneshot";
          RemainAfterExit = true;
          ExecStart = "${blazeCargoUserSetupScript}";
        };
        Install.WantedBy = [ "default.target" ];
      };
    };

  systemd.user.timers =
    lib.optionalAttrs browserPruneOn {
      chrome-autoprune = {
        Unit.Description = "Periodic Chrome AXI bridge pruning (Crewship managed)";
        Timer = {
          Unit = "chrome-autoprune.service";
          OnBootSec = "5min";
          OnUnitActiveSec = "${toString bp.poll_seconds}s";
          AccuracySec = "30s";
        };
        Install.WantedBy = [ "timers.target" ];
      };
    }
    // lib.optionalAttrs firstmateOn {
      fm-main-dead-man-switch = {
        Unit.Description = "Check main Firstmate for a stall every minute (Crewship managed)";
        Timer = {
          Unit = "fm-main-dead-man-switch.service";
          OnBootSec = "3min";
          OnUnitActiveSec = "1min";
          AccuracySec = "10s";
        };
        Install.WantedBy = [ "timers.target" ];
      };
    }
    // lib.optionalAttrs usageEnabled {
      crewship-usage = {
        Unit.Description = "Schedule bounded SigNoz usage export (Crewship managed)";
        Timer = {
          OnBootSec = "5min";
          OnUnitInactiveSec = "5min";
          RandomizedDelaySec = "5min";
          AccuracySec = "1s";
          Unit = "crewship-usage.service";
        };
        Install.WantedBy = [ "timers.target" ];
      };
    }
    // lib.optionalAttrs tsConfigured {
      crewship-token-suggestions = {
        Unit = {
          Description = "Write private token suggestions daily (Crewship managed)";
        } // lib.optionalAttrs tsCfg.enabled {
          # Requires with After: a failed check leaves the timer stopped, and a check restart restarts the timer.
          Requires = [ tsCheck ];
          After = [ tsCheck ];
        };
        Timer = {
          OnCalendar = "*-*-* 09:00:00 America/Los_Angeles";
          RandomizedDelaySec = "15min";
          AccuracySec = "1s";
          Persistent = false;
        };
        Install = lib.optionalAttrs tsCfg.enabled {
          WantedBy = [ "timers.target" ];
        };
      };
    }
    // lib.optionalAttrs ghBoardOn {
      github-board = {
        Unit.Description = "Periodic GitHub board sync (Crewship managed)";
        Timer = {
          Unit = "github-board.service";
          OnBootSec = "5min";
          OnUnitActiveSec = "5min";
          AccuracySec = "30s";
        };
        Install.WantedBy = [ "timers.target" ];
      };
    }
    // lib.optionalAttrs projectDbOn {
      crewship-postgres-env-seed = {
        Unit.Description = "Seed project database URLs into worktrees (Crewship managed)";
        Timer = {
          OnBootSec = "10s";
          OnUnitActiveSec = "2min";
        };
        Install.WantedBy = [ "timers.target" ];
      };
    };
}
