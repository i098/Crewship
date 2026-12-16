# Native home-manager module for the agent area:
# rex.yml, chat.yml, agents.yml, omp_models.yml, usage.yml, token_suggestions.yml,
# browser_prune.yml, firstmate.yml, dead_man_switch.yml, gh_webhook.yml,
# token_accel.yml, gh_replies.yml, github_board.yml, board.yml,
# project_databases.yml, and user-side blaze_xfs cargo-config seeding.
#
# nix/home/crew.nix manages user unit starts, X-Restart-Triggers restarts, and
# removal stops on every switch without sd-switch. First-write-only configs use
# ConditionPathExists-guarded oneshot units; pinned packages come from nix/pkgs/.
{ lib, pkgs, cs, ... }:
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

  rulesDir = ../../blueprint/rules/public;
  skipRules = lib.optionals (!on "fleet_browsers") [
    "drive-the-browser-yourself.md"
    "fleet-browser-default-tier.md"
  ];
  ruleNames = lib.filter (n: lib.hasSuffix ".md" n && n != "README.md" && !lib.elem n skipRules)
    (lib.attrNames (builtins.readDir rulesDir));

  skillsDir = ../../blueprint/skills/public;
  publicSkillNames = lib.attrNames (
    lib.filterAttrs (_: t: t == "directory") (builtins.readDir skillsDir)
  );
  # Grouped skills (e.g. ui-ux/app-dashboard, ui-ux/landing-marketing): folders without a SKILL.md
  # of their own whose child folders each hold a SKILL.md get top-level links in both skill roots.
  groupedSkills = lib.flatten (map (group:
    if builtins.pathExists (skillsDir + "/${group}/SKILL.md") then [ ]
    else
      let
        children = lib.attrNames (
          lib.filterAttrs (n: t: t == "directory" && builtins.pathExists (skillsDir + "/${group}/${n}/SKILL.md"))
            (builtins.readDir (skillsDir + "/${group}"))
        );
      in
      map (name: { inherit group name; }) children
  ) publicSkillNames);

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
  tsInputs =
    { inherit (tsCfg) fm_home snapshots; }
    // lib.optionalAttrs (tsCfg.ledger != "") { inherit (tsCfg) ledger; }
    // lib.optionalAttrs (tsCfg.omp_sessions != "") { inherit (tsCfg) omp_sessions; };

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
      script = pkgs.writeShellScript "crewship-seed-${name}" ''
        set -euo pipefail
        dest=${lib.escapeShellArg dest}
        if [ -e "$dest" ]; then
          exit 0
        fi
        mkdir -p "$(dirname "$dest")"
        chmod ${dirMode} "$(dirname "$dest")"
        install -m ${fileMode} ${lib.escapeShellArg (toString src)} "$dest"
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

  # omp_models.yml: seed or merge shipped provider overrides (excluding inception) into ~/.omp/agent/models.yml.
  ompModelsMergeScript = pkgs.writeScript "crewship-omp-models-merge" ''
    #!${pythonWithYaml}/bin/python3
    import json
    import os
    import pathlib
    import sys
    import yaml

    overrides_path = pathlib.Path(${builtins.toJSON "${../../blueprint/config/omp-models.yml}"})
    agent_dir = pathlib.Path(os.environ["HOME"]) / ".omp/agent"
    agent_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(agent_dir, 0o700)

    overrides = yaml.safe_load(overrides_path.read_text(encoding="utf-8")) or {}
    existing_path = next(
        (agent_dir / n for n in ("models.yml", "models.yaml", "models.json") if (agent_dir / n).exists()),
        None,
    )
    dest = agent_dir / "models.yml"

    def deep_merge(base, patch):
        out = dict(base)
        for k, v in patch.items():
            if isinstance(v, dict) and isinstance(out.get(k), dict):
                out[k] = deep_merge(out[k], v)
            else:
                out[k] = v
        return out

    if existing_path is None:
        wanted = overrides
        current = None
    else:
        current = yaml.safe_load(existing_path.read_text(encoding="utf-8")) or {}
        providers = {k: v for k, v in (overrides.get("providers") or {}).items() if k != "inception"}
        wanted = deep_merge(current, {"providers": providers})

    if wanted != current or not dest.exists():
        tmp = dest.with_suffix(".yml.tmp")
        tmp.write_text(json.dumps(wanted, indent=2) + "\n", encoding="utf-8")
        os.chmod(tmp, 0o600)
        tmp.replace(dest)
  '';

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

  # Firstmate pinned git checkout updater: keeps a real git checkout on branch `main`,
  # updates ONLY git-tracked files and symlinks (both file and directory symlinks) when the
  # pinned store path (rev + patch layer) changes, preserves all untracked and ignored files,
  # refuses untracked collisions / dirty trees / unknown local commits, excludes its stamp files
  # via .git/info/exclude, and recovers cleanly if an earlier update stopped mid-copy.
  firstmateCheckoutScript = pkgs.writeScript "crewship-firstmate-checkout" ''
    #!${pkgs.python3}/bin/python3
    import os
    import pathlib
    import shutil
    import subprocess
    import sys

    git = ${builtins.toJSON "${pkgs.git}/bin/git"}
    dest = pathlib.Path(${builtins.toJSON firstmateDir})
    src = pathlib.Path(${builtins.toJSON "${localPkgs.firstmate}/share/crewship/firstmate"})
    store_stamp = ${builtins.toJSON "${localPkgs.firstmate}"}
    pin_rev = ${builtins.toJSON pins.firstmate.rev}
    backend = ${builtins.toJSON fmBackend}
    stamp_file = dest / ".crewship-store-path"
    sha_file = dest / ".crewship-sha"

    def run_git(*args, capture=False):
        return subprocess.run(
            [git, "-C", str(dest), *args],
            check=True,
            capture_output=capture,
            text=capture,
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

    def collect_src_entries():
        entries = set()
        for root, dirs, files in os.walk(src, followlinks=False):
            rel_root = pathlib.Path(root).relative_to(src)
            for dname in list(dirs):
                full_d = pathlib.Path(root) / dname
                if full_d.is_symlink():
                    rel = (rel_root / dname).as_posix()
                    entries.add(rel)
                    dirs.remove(dname)
            for fname in files:
                rel = (rel_root / fname).as_posix()
                if rel in (".crewship-sha", ".crewship-store-path"):
                    continue
                entries.add(rel)
        return entries

    def remove_path(target):
        if target.is_symlink() or target.is_file():
            target.unlink()
        elif target.is_dir():
            shutil.rmtree(target)

    def install_entry(rel):
        src_path = src / rel
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if src_path.is_symlink():
            link_target = os.readlink(src_path)
            if target.exists() or target.is_symlink():
                remove_path(target)
            os.symlink(link_target, target)
        else:
            if target.is_symlink() or target.is_dir():
                remove_path(target)
            shutil.copy2(src_path, target)
            os.chmod(target, (os.stat(target).st_mode | 0o200))

    if not (dest / ".git").is_dir():
        dest.mkdir(parents=True, exist_ok=True)
        src_entries = collect_src_entries()
        for rel in sorted(src_entries):
            install_entry(rel)
        run_git("init", "-q", "-b", "main")
        run_git("config", "user.name", "Crewship Nix")
        run_git("config", "user.email", "crewship@localhost")
        ensure_info_exclude()
        run_git("add", "--", *sorted(src_entries))
        run_git("commit", "-q", "-m", f"firstmate {pin_rev} (Crewship pinned)")
        sha_file.write_text(f"{pin_rev}\n", encoding="utf-8")
        stamp_file.write_text(f"{store_stamp}\n", encoding="utf-8")
    elif not (stamp_file.is_file() and stamp_file.read_text(encoding="utf-8").strip() == store_stamp):
        ensure_info_exclude()
        updating_marker = dest / ".git/crewship-updating"
        if not updating_marker.exists():
            dirty = run_git("status", "--porcelain", "--untracked-files=no", capture=True).stdout.strip()
            if dirty:
                sys.exit(f"refusing to update dirty Firstmate checkout at {dest}")
        branch = run_git("rev-parse", "--abbrev-ref", "HEAD", capture=True).stdout.strip()
        if branch != "main":
            sys.exit(f"refusing to update Firstmate checkout on branch {branch} (expected main)")
        has_origin = subprocess.run(
            [git, "-C", str(dest), "rev-parse", "--verify", "-q", "origin/main"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ).returncode == 0
        if has_origin:
            revs = run_git("rev-list", "origin/main..HEAD", capture=True).stdout.splitlines()
            for sha in revs:
                msg = run_git("log", "-1", "--format=%B", sha, capture=True).stdout
                if "Crewship-Patch:" not in msg and "(Crewship pinned)" not in msg:
                    sys.exit(f"refusing to overwrite unknown local commit {sha} in {dest}")
        else:
            head_msg = run_git("log", "-1", "--format=%B", "HEAD", capture=True).stdout
            if "(Crewship pinned)" not in head_msg:
                sys.exit(f"refusing to overwrite unknown local commit in {dest}")

        # Update ONLY git-tracked files and symlinks; leave every untracked or ignored file untouched.
        tracked_raw = subprocess.run(
            [git, "-C", str(dest), "ls-files", "-z"],
            check=True,
            capture_output=True,
        ).stdout
        old_tracked = {p.decode("utf-8") for p in tracked_raw.split(b"\x00") if p}
        src_entries = collect_src_entries()

        # Refuse if a newly tracked path would overwrite an existing untracked file.
        if not updating_marker.exists():
            collisions = [
                rel for rel in sorted(src_entries - old_tracked)
                if (dest / rel).exists() or (dest / rel).is_symlink()
            ]
            if collisions:
                sys.exit(f"refusing to overwrite untracked path(s) in {dest}: {', '.join(collisions)}")

        updating_marker.write_text(f"{store_stamp}\n", encoding="utf-8")

        removed = sorted(old_tracked - src_entries)
        for rel in removed:
            remove_path(dest / rel)

        for rel in sorted(src_entries):
            install_entry(rel)

        if removed:
            run_git("rm", "-q", "--ignore-unmatch", "--", *removed)
        if src_entries:
            run_git("add", "--", *sorted(src_entries))
        diff_rc = subprocess.run([git, "-C", str(dest), "diff", "--cached", "--quiet"]).returncode
        if diff_rc != 0:
            run_git(
                "-c", "user.name=Crewship Nix",
                "-c", "user.email=crewship@localhost",
                "commit", "-q", "-m", f"firstmate {pin_rev} (Crewship pinned)",
            )
        updating_marker.unlink(missing_ok=True)
        # Write stamps last so an interrupted update never looks complete.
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
      install -m 0600 ${lib.escapeShellArg (toString f.src)} "$cfg_dir/${f.name}"
    fi
  '') firstmateConfigFiles);

  rexSetupScript = pkgs.writeShellScript "crewship-rex-setup" ''
    set -euo pipefail
    exec ${localPkgs.rex}/bin/rex server install --user --json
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

  # Stage a writable repo layout under ~/.cache/crewship/skills-repo so scripts/skills.py
  # gets writable copies of the packaged public skills/rules and writes private skills/rules
  # without touching /nix or preserving read-only /nix/store directory modes.
  privateSkillsScript = pkgs.writeShellScript "crewship-private-skills-setup" ''
    set -euo pipefail
    stage="$HOME/.cache/crewship/skills-repo"
    rm -rf "$stage/blueprint/skills/public" "$stage/blueprint/rules/public"
    mkdir -p "$stage/scripts" "$stage/blueprint/skills/private" "$stage/blueprint/rules/private"
    cp -r --no-preserve=mode ${lib.escapeShellArg "${localPkgs.crewship-skills}/share/crewship/skills/public"} "$stage/blueprint/skills/public"
    cp -r --no-preserve=mode ${lib.escapeShellArg "${localPkgs.crewship-skills}/share/crewship/rules/public"} "$stage/blueprint/rules/public"
    # Copy (not symlink) skills.py so Path(__file__).resolve().parents[1] resolves to $stage, not /nix/store.
    cp -f ${lib.escapeShellArg "${../../scripts/skills.py}"} "$stage/scripts/skills.py"
    exec ${pkgs.python3}/bin/python3 "$stage/scripts/skills.py" \
      --home "$HOME" \
      --private-source ${lib.escapeShellArg (privateSkillsCfg.private_source or "")} \
      --private-ref ${lib.escapeShellArg (privateSkillsCfg.private_ref or "HEAD")} \
      --public ${if on "public_skills" then "yes" else "no"} \
      ${lib.optionalString (!on "fleet_browsers") "--skip-rule drive-the-browser-yourself.md --skip-rule fleet-browser-default-tier.md"} \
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
    ${pkgs.gnugrep}/bin/grep -Ev '^[[:space:]]*rustc-(workspace-)?wrapper[[:space:]]*=' "$src" > "$dest.tmp" || true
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

  home.packages =
    [ localPkgs.rex ]
    ++ lib.optionals chatOn [ localPkgs.concord localPkgs.slk ]
    ++ lib.optionals agentsOn [
      localPkgs.api-anything
      localPkgs.compact-adviser
      localPkgs.omp-as-pi
      localPkgs.rtk
    ]
    ++ lib.optionals browserPruneOn [ localPkgs.chrome-autoprune-python ]
    ++ lib.optionals (firstmateOn && devOn) [ localPkgs.fm-gh-webhook localPkgs.fm-token-accel ]
    ++ lib.optionals boardOn [ localPkgs.crewboard ];

  home.file =
    # rex.yml: pinned rex binary in ~/.local/bin for scripts referencing %h/.local/bin/rex
    {
      ".local/bin/rex".source = "${localPkgs.rex}/bin/rex";
    }
    # chat.yml: headless discord script
    // lib.optionalAttrs chatOn {
      ".local/bin/discord" = {
        source = ../../blueprint/maintenance/discord;
        executable = true;
      };
    }
    # agents.yml: rules, skills, global instructions, maintenance scripts, omp extensions, omp-as-pi.
    # When private_source is configured, skills.py alone owns public + private skills/rules so private overrides win.
    // lib.optionalAttrs (on "public_skills" && !privateSkillsOn) (
      lib.listToAttrs (
        map (n: lib.nameValuePair ".omp/agent/rules/${n}" {
          source = "${localPkgs.crewship-skills}/share/crewship/rules/public/${n}";
        }) ruleNames
        ++ map (n: lib.nameValuePair ".omp/agent/skills/${n}" {
          source = "${localPkgs.crewship-skills}/share/crewship/skills/public/${n}";
          recursive = true;
        }) publicSkillNames
        ++ map (n: lib.nameValuePair ".claude/skills/${n}" {
          source = "${localPkgs.crewship-skills}/share/crewship/skills/public/${n}";
          recursive = true;
        }) publicSkillNames
        ++ map (g: lib.nameValuePair ".omp/agent/skills/${g.name}" {
          source = "${localPkgs.crewship-skills}/share/crewship/skills/public/${g.group}/${g.name}";
          recursive = true;
        }) groupedSkills
        ++ map (g: lib.nameValuePair ".claude/skills/${g.name}" {
          source = "${localPkgs.crewship-skills}/share/crewship/skills/public/${g.group}/${g.name}";
          recursive = true;
        }) groupedSkills
      )
    )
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
      ".local/share/crewship/compact-adviser/current".source = "${localPkgs.compact-adviser}/lib";

      # omp-as-pi and no-mistakes daemon overlay drop-in
      ".no-mistakes/omp-as-pi" = { source = "${localPkgs.omp-as-pi}/libexec/omp-as-pi"; recursive = true; };
      ".no-mistakes/omp-config.yml".source = ../../blueprint/config/no-mistakes-omp.yml;
      ".config/systemd/user/no-mistakes-daemon-.service.d/crewship.conf".text = ''
        # Managed by Crewship (Nix) (docs/omp.md#no-mistakes-pipeline-agent).
        [Service]
        Environment="PI_CONFIG_FILES=${home}/.no-mistakes/omp-config.yml"
      '';
    }
    # usage.yml: usage card scripts + optional export assets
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
    # token_suggestions.yml
    // lib.optionalAttrs tsConfigured {
      ".local/share/crewship/token-suggestions/token_suggestions.py".source = ../../scripts/token_suggestions.py;
      ".local/share/crewship/token-suggestions/token_suggestions_sources.py".source = ../../scripts/token_suggestions_sources.py;
      ".local/share/crewship/token-suggestions/usage.py".source = ../../scripts/usage.py;
      ".local/share/crewship/token-suggestions/config.json".text = builtins.toJSON tsInputs + "\n";
    }
    # browser_prune.yml
    // lib.optionalAttrs browserPruneOn {
      ".local/bin/chrome-autoprune.py" = {
        source = ../../blueprint/maintenance/chrome-autoprune.py;
        executable = true;
      };
    }
    # gh_webhook.yml & token_accel.yml
    // lib.optionalAttrs (firstmateOn && devOn) {
      ".local/bin/fm-gh-webhook".source = "${localPkgs.fm-gh-webhook}/bin/fm-gh-webhook";
      ".local/bin/fm-token-accel".source = "${localPkgs.fm-token-accel}/bin/fm-token-accel";
    }
    # gh_replies.yml (script only; state/gh-replies.check.sh is installed as a regular 0700 file by crewship-gh-replies-register)
    // lib.optionalAttrs ghRepliesOn {
      ".local/bin/fm-gh-replies" = {
        source = ../../blueprint/maintenance/fm-gh-replies;
        executable = true;
      };
    }
    # github_board.yml
    // lib.optionalAttrs ghBoardOn {
      ".local/bin/github-board.py" = {
        source = ../../blueprint/maintenance/github-board.py;
        executable = true;
      };
    }
    # board.yml
    // lib.optionalAttrs boardOn {
      ".local/bin/crewboard".source = "${localPkgs.crewboard}/bin/crewboard";
    }
    # project_databases.yml
    // lib.optionalAttrs projectDbOn {
      ".local/bin/crewship-db" = {
        source = ../../blueprint/fleet/bin/crewship-db;
        executable = true;
      };
    };

  systemd.user.services =
    # rex.yml: re-runs whenever the pinned rex package changes so user socket/service stay current.
    {
      crewship-rex-setup = {
        Unit = {
          Description = "Install or update Rex user socket and server (Crewship managed)";
          X-Restart-Triggers = [ "${localPkgs.rex}" ];
        };
        Service = {
          Type = "oneshot";
          RemainAfterExit = true;
          ExecStart = "${rexSetupScript}";
        };
        Install.WantedBy = [ "default.target" ];
      };
    }
    # chat.yml: one-time config seeds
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
    # agents.yml + omp_models.yml: first-write seeds, models merge, api-anything, rtk Claude hook, no-mistakes agent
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
      crewship-omp-models-merge = {
        Unit = {
          Description = "Merge shipped provider overrides into omp models (Crewship managed)";
          X-Restart-Triggers = [ "${../../blueprint/config/omp-models.yml}" ];
        };
        Service = {
          Type = "oneshot";
          RemainAfterExit = true;
          ExecStart = "${ompModelsMergeScript}";
        };
        Install.WantedBy = [ "default.target" ];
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
    // lib.optionalAttrs privateSkillsOn {
      # No RemainAfterExit so every switch refreshes skills from the private source.
      crewship-private-skills-setup = {
        Unit = {
          Description = "Sync private Crewship skills and rules (Crewship managed)";
          X-Restart-Triggers = [ (privateSkillsCfg.private_source or "") (privateSkillsCfg.private_ref or "HEAD") ];
        };
        Service = {
          Type = "oneshot";
          ExecStart = "${privateSkillsScript}";
        };
        Install.WantedBy = [ "default.target" ];
      };
    }
    # firstmate.yml: pinned git checkout updater, per-file dispatch config seed, dead-man switch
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
        };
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
        };
        Install.WantedBy = [ "default.target" ];
      };
      # dead_man_switch.yml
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
          ];
          ExecStart = "${home}/.local/bin/fm-main-dead-man-switch";
        };
      };
    }
    # gh_replies.yml: ordered after Firstmate checkout; installs regular 0700 check file and registers it.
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
        };
        Install.WantedBy = [ "default.target" ];
      };
    }
    # usage.yml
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
    # token_suggestions.yml: scheduled run gated on --check-cycle for these exact inputs.
    // lib.optionalAttrs tsConfigured {
      crewship-token-suggestions = {
        Unit = {
          Description = "Write private metadata-only token suggestions (Crewship managed)";
          X-Restart-Triggers = [ "${../../scripts/token_suggestions.py}" (builtins.toJSON tsInputs) ];
        };
        Service = {
          Type = "oneshot";
          ExecStartPre = "${pkgs.python3}/bin/python3 -B -E \"${tsAssets}/token_suggestions.py\" --config \"${tsAssets}/config.json\" --check-cycle";
          ExecStart = "${pkgs.python3}/bin/python3 -B -E \"${tsAssets}/token_suggestions.py\" --config \"${tsAssets}/config.json\"";
          TimeoutStartSec = 60;
          Nice = 19;
          NoNewPrivileges = true;
          UMask = "0077";
        };
      };
    }
    # browser_prune.yml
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
    # gh_webhook.yml & token_accel.yml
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
    # github_board.yml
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
        };
      };
    }
    # board.yml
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
    # project_databases.yml: re-runs when projects directory or helper changes.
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
        };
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
        };
      };
    }
    # blaze_xfs.yml: seeds Blaze cargo config once ~/.cargo/config.toml exists after home switch.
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
        Unit.Description = "Write private token suggestions daily (Crewship managed)";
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
