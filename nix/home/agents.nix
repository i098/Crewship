# Native home-manager module for the agent area:
# rex.yml, chat.yml, agents.yml, omp_models.yml, usage.yml, token_suggestions.yml,
# browser_prune.yml, firstmate.yml, dead_man_switch.yml, gh_webhook.yml,
# token_accel.yml, gh_replies.yml, github_board.yml, board.yml,
# project_databases.yml, and the user-side blaze_xfs.yml env file.
#
# Service starts and restarts use WantedBy and X-Restart-Triggers; first-write-only
# configs (harness preferences, omp models, Firstmate config, chat configs) use
# one-time setup units guarded by ConditionPathExists. Pinned packages come from
# nix/pkgs/ (including the pinned Firstmate checkout moved by bump-nix-pins.yml).
{ lib, pkgs, cs, ... }:
let
  inherit (cs.doc) home workspace;
  doc = cs.doc;
  on = cs.on;
  dataDir = doc.data_dir or "";
  firstmateDir = "${workspace}/firstmate";
  localPkgs = import ../pkgs/lib/local-pkgs.nix pkgs;

  # Agents profile & rules/instructions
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

  # Blaze XFS user-side env file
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

  # Firstmate one-time checkout copy from pinned Nix package + backend seed
  firstmateCheckoutScript = pkgs.writeShellScript "crewship-firstmate-checkout-setup" ''
    set -euo pipefail
    dest=${lib.escapeShellArg firstmateDir}
    src=${lib.escapeShellArg "${localPkgs.firstmate}/share/crewship/firstmate"}
    if [ ! -e "$dest/.crewship-sha" ] && [ ! -d "$dest/.git" ]; then
      mkdir -p "$dest"
      cp -a "$src/." "$dest/"
      chmod -R u+w "$dest"
    fi
    if [ ! -e "$dest/config/backend" ]; then
      mkdir -p "$dest/config"
      printf '%s\n' ${lib.escapeShellArg fmBackend} > "$dest/config/backend"
      chmod 0600 "$dest/config/backend"
    fi
  '';

  # Firstmate one-time dispatch settings seed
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
    if [ -e ${lib.escapeShellArg "${home}/.config/systemd/user/rex.socket"} ]; then
      exit 0
    fi
    exec ${localPkgs.rex}/bin/rex server install --user --json
  '';

  projectDbSetupScript = pkgs.writeShellScript "crewship-project-databases-setup" ''
    set -euo pipefail
    if [ -e ${lib.escapeShellArg "${home}/.local/state/code-factory/project-db/projects-dir"} ]; then
      exit 0
    fi
    export CREWSHIP_PROJECTS_DIR=${lib.escapeShellArg "${firstmateDir}/projects"}
    exec ${pkgs.python3}/bin/python3 ${lib.escapeShellArg "${home}/.local/bin/crewship-db"} --apply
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
    ++ lib.optionals firstmateOn [ localPkgs.firstmate ]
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
    # agents.yml: rules, skills, global instructions, maintenance scripts, omp extensions, omp-as-pi
    // lib.optionalAttrs (on "public_skills") (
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

      # Pinned kun and api-anything skills
      ".agents/skills/kun" = { source = "${localPkgs.kun-skill}/share/crewship/skills/kun"; recursive = true; };
      ".claude/skills/kun" = { source = "${localPkgs.kun-skill}/share/crewship/skills/kun"; recursive = true; };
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
      ".local/share/crewship/firstmate".source = "${localPkgs.firstmate}/share/crewship/firstmate";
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
    # gh_replies.yml (script only; state/gh-replies.check.sh is installed as a regular file via activation)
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
    }
    # blaze_xfs.yml user-side env file
    // lib.optionalAttrs blazeXfsEnabled {
      ".config/blaze/xfs.env".text = ''
        BLAZE_XFS_MOUNT=${blazeXfsMount}
        BLAZE_HOME=${blazeXfsMount}/blaze-home
        XDG_CACHE_HOME=${blazeXfsMount}/cache
        CARGO_HOME=${blazeXfsCargoHome}
      '';
    };

  # gh_replies.yml: install firstmate/state/gh-replies.check.sh as a regular 0700 file
  # (Firstmate's watcher and fm-check-register.sh refuse symlinks under firstmate/state/).
  home.activation.installGhRepliesCheck = lib.mkIf ghRepliesOn (lib.hm.dag.entryAfter [ "writeBoundary" ] ''
    if [ -z "''${DRY_RUN:-}" ]; then
      state_dir=${lib.escapeShellArg "${firstmateDir}/state"}
      run mkdir -p "$state_dir"
      run install -m 0700 ${lib.escapeShellArg (toString ghRepliesCheck)} "$state_dir/gh-replies.check.sh.new"
      run mv -f "$state_dir/gh-replies.check.sh.new" "$state_dir/gh-replies.check.sh"
      if [ -x ${lib.escapeShellArg "${firstmateDir}/bin/fm-check-register.sh"} ]; then
        FM_HOME=${lib.escapeShellArg firstmateDir} ${lib.escapeShellArg "${firstmateDir}/bin/fm-check-register.sh"} gh-replies || true
      fi
    fi
  '');

  systemd.user.services =
    # rex.yml: one-time user socket/server install
    {
      crewship-rex-setup = {
        Unit = {
          Description = "Install Rex user socket and server once (Crewship managed)";
          ConditionPathExists = "!${home}/.config/systemd/user/rex.socket";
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
    # agents.yml + omp_models.yml: one-time harness preference & models seeds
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
      crewship-seed-omp-models = mkSeedUnit {
        name = "omp-models";
        description = "Seed omp models config once (Crewship managed)";
        src = ../../blueprint/config/omp-models.yml;
        dest = "${home}/.omp/agent/models.yml";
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
    }
    # firstmate.yml: one-time pinned checkout copy and dispatch config seed
    // lib.optionalAttrs firstmateOn {
      crewship-firstmate-checkout-setup = {
        Unit = {
          Description = "Seed pinned Firstmate checkout once (Crewship managed)";
          ConditionPathExists = "!${firstmateDir}/.crewship-sha";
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
          Description = "Seed Firstmate dispatch settings once (Crewship managed)";
          After = [ "crewship-firstmate-checkout-setup.service" ];
          ConditionPathExists = "!${firstmateDir}/config/crew-dispatch.json";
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
    # token_suggestions.yml
    // lib.optionalAttrs tsConfigured {
      crewship-token-suggestions = {
        Unit = {
          Description = "Write private metadata-only token suggestions (Crewship managed)";
          X-Restart-Triggers = [ "${../../scripts/token_suggestions.py}" (builtins.toJSON tsInputs) ];
        };
        Service = {
          Type = "oneshot";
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
    # project_databases.yml
    // lib.optionalAttrs projectDbOn {
      crewship-project-databases-setup = {
        Unit = {
          Description = "Record projects directory for project database seeder once (Crewship managed)";
          ConditionPathExists = "!${home}/.local/state/code-factory/project-db/projects-dir";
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
