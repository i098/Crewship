# Home-manager half of the messaging area: iMessage bridge (imessage),
# Signal bridge (signal), and Instagram DM alerts + front desk + curator (instagram_dm).
{ lib, pkgs, cs, ... }:
let
  inherit (cs.doc) home workspace;
  firstmateOn = cs.on "firstmate";
  imessage = cs.doc.imessage or null;
  imessageOn = firstmateOn && imessage != null;
  signal = cs.doc.signal or null;
  signalOn = signal != null;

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

  # Host variables crewship_instagram_* (crewship.vars) tune the Instagram desk.
  igOperator = cs.vars.crewship_instagram_dm_operator or "";
  igOn = firstmateOn && igOperator != "";
  igBackend = cs.vars.crewship_instagram_dm_backend or "instagrapi";
  igInterval = cs.vars.crewship_instagram_dm_interval or 300;
  igCuratorOn = cs.vars.crewship_instagram_curator_enabled or false;
  igDeskModel = cs.vars.crewship_instagram_desk_model or "claude-haiku-5-5";
  igDeskOwnerName = cs.vars.crewship_instagram_desk_owner_name or "the owner";
  igDeskSupervisorModel = cs.vars.crewship_instagram_desk_supervisor_model or "";
  igDeskQuietMs = cs.vars.crewship_instagram_desk_quiet_ms or 8000;
  igDeskReelQuietMs = cs.vars.crewship_instagram_desk_reel_quiet_ms or 60000;
  igAgentOn = igOn && (cs.vars.crewship_instagram_agent_enabled or false);
  igAgentModel = cs.vars.crewship_instagram_agent_model or "claude-haiku-5-5";
  igAgentQuietMs = cs.vars.crewship_instagram_agent_quiet_ms or 8000;
  igAgentReelQuietMs = cs.vars.crewship_instagram_agent_reel_quiet_ms or 60000;

  localBin = "${home}/.local/bin";
  shareDir = "${home}/.local/share/crewship";
  firstmateDir = "${workspace}/firstmate";
  userUnits = "${home}/.config/systemd/user";

  imessageDir = "${shareDir}/imessage";
  igDeskDir = "${shareDir}/instagram-desk";
  igScript = "${localBin}/instagram_dm.py";
  igCuratorScript = "${localBin}/reel_curator.py";
  igSession = "${home}/.config/crewship/instagram/session.json";
  igSessionDir = "${home}/.config/crewship/instagram";
  igState = "${firstmateDir}/state/.instagram-dms";
  igLog = "${firstmateDir}/state/instagram-dms.jsonl";
  igNotify = if igAgentOn then "" else "${firstmateDir}/bin/fm-inbox.sh note";
  igCuratorSession = "${home}/.config/crewship/instagram/curator-session.json";
  igCuratorState = "${home}/.local/state/crewship/instagram/curator-dm";
  igCuratorConfig = "${home}/.config/crewship/instagram/curator.json";
  igCuratorLog = "${home}/.local/state/crewship/instagram/reels.jsonl";

  bunPkg = cs.callPkg ../pkgs/bun.nix { };
  uvPkg = cs.callPkg ../pkgs/uv.nix { };
  cloudflaredPkg = cs.callPkg ../pkgs/cloudflared.nix { };
  signalCliPkg = cs.callPkg ../pkgs/signal-cli.nix { };
  imessageDepsPkg = cs.callPkg ../pkgs/imessage-deps.nix { };
  optmemPkg = cs.callPkg ../pkgs/optmem.nix { };

  imessageStageFiles = [
    "bridge.ts" "bluebubbles.ts" "cards.ts" "clean.ts" "commute.ts" "desk.ts" "direct-send.ts"
    "desk-actions.ts" "desk-claim.ts" "desk-files.ts" "desk-fresh.ts" "desk-deadline.ts"
    "desk-delegate.ts" "desk-deny.ts" "desk-helper.ts" "desk-outcome.ts" "desk-pane.ts"
    "desk-sandbox.ts" "desk-scripts.ts" "desk-session.ts" "desk-session-turn.ts" "desk-tools.yml"
    "dispatch-policy.ts" "errands.ts" "front.ts" "heic.ts" "rex-watch.ts" "image.ts"
    "inception-desk.ts" "instagram-webhook.ts" "mac-tasks.ts" "memory.ts" "outbox.ts"
    "ownership.ts" "photon-secret.ts" "proposal.ts" "quiet-places.ts" "relay.ts" "standby.ts" "reply-target.ts"
    "selfheal.ts" "sender-log.ts" "ste.ts" "stuck-watch.ts" "subagent.ts" "tokenlog.ts"
    "transcribe.ts" "webchat.ts" "zone.ts" "zoom.ts"
  ];
  imessageBinFiles = [ "fm-imessage" "fm-location" "fm-call" "fm-desk" "fm-claim" "desk-claim.ts" "clean.ts" ];
  # Include every relative sibling imported by instagram-desk.ts and desk.ts.
  igDeskFiles = [
    "instagram-desk.ts" "desk.ts" "desk-deadline.ts" "memory.ts" "ste.ts" "zoom.ts" "instagram-graph.ts"
    "tokenlog.ts" "desk-sandbox.ts" "transcribe.ts" "heic.ts" "instagram-thread-agent.ts" "fm-ig-agent.ts"
  ];

  # Build each multi-file module tree as ONE store directory so Bun/Python relative imports
  # resolve beside the symlink's realpath. node_modules stays outside stage so deploy.ts copies it into each slot.
  imessageStageDir = pkgs.runCommand "crewship-imessage-stage" { } ''
    mkdir -p $out
    ${lib.concatMapStringsSep "\n" (f: ''cp ${../../apps/imessage + "/${f}"} "$out/${f}"'') imessageStageFiles}
    cp -r ${../../apps/imessage/ste-vale} "$out/ste-vale"
  '';

  imessageBinDir = pkgs.runCommand "crewship-imessage-bin" { } ''
    mkdir -p $out
    ${lib.concatMapStringsSep "\n" (f: ''install -m 0755 ${../../apps/imessage + "/${f}"} "$out/${f}"'') imessageBinFiles}
    install -m 0755 ${../../apps/imessage/deploy.ts} "$out/imessage-deploy.ts"
    install -m 0755 ${../../apps/imessage/ownership.ts} "$out/ownership.ts"
    install -m 0755 ${../../apps/imessage/selfheal.ts} "$out/imessage-selfheal.ts"
  '';

  igDeskDirDrv = pkgs.runCommand "crewship-instagram-desk" { } ''
    mkdir -p $out
    ${lib.concatMapStringsSep "\n" (f: ''cp ${../../apps/imessage + "/${f}"} "$out/${f}"'') igDeskFiles}
  '';

  igScriptsDir = pkgs.runCommand "crewship-instagram-scripts" { } ''
    mkdir -p $out
    install -m 0755 ${../../blueprint/skills/public/instagram-dm/instagram_dm.py} "$out/instagram_dm.py"
    install -m 0755 ${../../blueprint/skills/public/instagram-dm/reel_curator.py} "$out/reel_curator.py"
  '';

  boolStr = b: if b then "true" else "false";
  imessageCfg = cs.imessage;
  systemdEnvValue = s: lib.replaceStrings [ "\\" "\"" ] [ "\\\\" "\\\"" ] s;
  imessagePortEnv = ''Environment="FM_IMESSAGE_PORT=${toString imessageCfg.port}"'';
  imessageCredNameEnv = ''Environment="FM_IMESSAGE_PHOTON_CRED_NAME=${imessageCfg.credentialName}"'';
  imessageRelayEnvLine = lib.optionalString (imessageCfg.alertRelayCmd != null) ''Environment="FM_IMESSAGE_ALERT_RELAY_CMD=${systemdEnvValue imessageCfg.alertRelayCmd}"
    '';
  imessageTransports = if imessage != null then (imessage.transports or [ "photon" ]) else [ "photon" ];
  imessageDeskProvider = if imessage != null then (imessage.desk_provider or "omp") else "omp";
  imessageDeskModel = if imessage != null then (imessage.desk_model or "claude-haiku-5-5") else "claude-haiku-5-5";
  imessageDeskReasoning = if imessage != null then (imessage.desk_reasoning or "off") else "off";
  imessageSupervisorModel = if imessage != null then (imessage.supervisor_model or "") else "";
  imessageOwnerName = if imessage != null then (imessage.owner_name or "the owner") else "the owner";
  imessageCards = if imessage != null then (imessage.cards or null) else null;
  imessageCardPort = if imessageCards != null then (imessageCards.port or 8767) else 8767;
  imessageCardTokenEnv = if imessageCards != null then (imessageCards.tunnel_token_env or "CARDS_TUNNEL_TOKEN") else "CARDS_TUNNEL_TOKEN";
  imessageCardMetrics = "127.0.0.1:20242";
  imessageWeb = if imessage != null then (imessage.web or null) else null;

  fmImessageService = ''
    # Crewship managed (Nix)
    [Unit]
    Description=iMessage bridge front, follows the active slot (Crewship managed)
    After=network-online.target
    # With no deployed slot there is nothing to follow; a switch with no Photon credentials skips the deploy and
    # still passes when systemd skips this unit instead of letting follow exit 78.
    ConditionPathExists=%S/fm-imessage/active

    [Service]
    Restart=always
    RestartPreventExitStatus=78
    RestartSec=15
    WorkingDirectory=${imessageDir}
    Environment=PATH=%h/.local/bin:%h/.bun/bin:/usr/local/bin:/usr/bin:/bin
    Environment="FM_IMESSAGE_DIR=${imessageDir}"
    ${imessagePortEnv}
    StateDirectory=fm-imessage
    StateDirectoryMode=0700
    UMask=0077
    ExecStart=/bin/sh -c 'exec "${bunPkg}/bin/bun" "${localBin}/imessage-deploy.ts" follow'
    ExecStop=/bin/sh -c '[ -n "''${MAINPID}" ] || exit 0; exec "${bunPkg}/bin/bun" "${localBin}/imessage-deploy.ts" stop-all'

    [Install]
    WantedBy=default.target
  '';

  fmImessageSlotService = ''
    # Crewship managed (Nix)
    [Unit]
    Description=iMessage bridge slot %i between the owner and Firstmate (Crewship managed)
    After=network-online.target
    OnFailure=fm-imessage-heal@%i.service
    StartLimitIntervalSec=600
    StartLimitBurst=5

    [Service]
    WorkingDirectory=${imessageDir}/%i
    Environment=FM_IMESSAGE_SLOT=%i
    Environment=FM_IMESSAGE_DESK_SANDBOX=1
    Environment="FM_IMESSAGE_DIR=${imessageDir}"
    Environment="FM_IMESSAGE_DEPLOY_TOOL=${localBin}/imessage-deploy.ts"
    ${imessagePortEnv}
    ${imessageCredNameEnv}
    ${imessageRelayEnvLine}Environment=PATH=%h/.local/bin:%h/.bun/bin:/usr/local/bin:/usr/bin:/bin
    Environment="FM_HOME=${firstmateDir}"
    Environment="FM_IMESSAGE_OWNER=${imessage.owner or ""}"
    Environment="FM_IMESSAGE_LOCATION_FEATURES=${boolStr (imessage.location_features or false)}"
    Environment="FM_IMESSAGE_DESK_V2=${boolStr (imessage.desk_v2 or false)}"
    Environment="FM_IMESSAGE_DESK_SESSION=${boolStr (imessage.desk_session or true)}"
    Environment="FM_IMESSAGE_REX_ALERTS=${boolStr (imessage.rex_alerts or false)}"
    Environment="FM_IMESSAGE_DESK_PROVIDER=${imessageDeskProvider}"
    Environment="FM_IMESSAGE_DESK_MODEL=${imessageDeskModel}"
    ${lib.optionalString (imessage != null && builtins.hasAttr "desk_model" imessage) ''Environment="FM_IMESSAGE_DESK_VETTED=${imessageDeskProvider} ${imessageDeskModel}"''}
    Environment="FM_IMESSAGE_DESK_REASONING=${imessageDeskReasoning}"
    Environment="FM_IMESSAGE_SUPERVISOR_MODEL=${imessageSupervisorModel}"
    Environment="FM_IMESSAGE_OWNER_NAME=${imessageOwnerName}"
    Environment="FM_IMESSAGE_TRANSPORTS=${lib.concatStringsSep " " imessageTransports}"
    ${lib.optionalString (lib.elem "bluebubbles" imessageTransports) ''
    Environment="FM_BLUEBUBBLES_RELAYS=${lib.concatMapStringsSep " " (r: "${r.url},${r.password_env or "BLUEBUBBLES_PASSWORD"}") (imessage.bluebubbles.relays or [ ])}"
    Environment="FM_BLUEBUBBLES_WEBHOOK=${imessage.bluebubbles.webhook_listen or ""}"
    ''}
    ${lib.optionalString (imessageCards != null) ''
    Environment="FM_IMESSAGE_CARD_URL=${imessageCards.url or ""}"
    Environment="FM_IMESSAGE_CARD_PORT=${toString imessageCardPort}"
    ''}
    ${lib.optionalString (imessageWeb != null) ''
    Environment="FM_IMESSAGE_WEB_PORT=${toString (imessageWeb.port or 8768)}"
    Environment="FM_IMESSAGE_WEB_HOST=${imessageWeb.host or ""}"
    ''}
    ${lib.optionalString (igBackend == "graph") ''
    Environment=INSTAGRAM_DM_BACKEND=graph
    Environment=INSTAGRAM_DM_OPERATOR=${igOperator}
    Environment=INSTAGRAM_DM_LOG=${igLog}
    Environment="INSTAGRAM_DM_NOTIFY=${igNotify}"
    EnvironmentFile=-${igSessionDir}/dm.env
    ''}
    StateDirectory=fm-imessage
    StateDirectoryMode=0700
    UMask=0077
    LoadCredentialEncrypted=${imessageCfg.credentialName}:${imessageCfg.credentialFile}
    ${fmMountPreLines [ "state" "config" "data" ]}ExecStartPre=/bin/sh -c 'exec "${bunPkg}/bin/bun" selfheal.ts start'
    ExecStart=${bunPkg}/bin/bun bridge.ts
    WatchdogSec=300
    WatchdogSignal=SIGTERM
    NotifyAccess=all
    ExecStartPost=-/bin/sh -c 'exec systemctl --user start --no-block fm-imessage.service'
    KillMode=mixed
    TimeoutStopSec=10
    Restart=always
    RestartSec=15

    [Install]
    WantedBy=default.target
  '';

  fmImessageHealService = ''
    # Crewship managed (Nix)
    [Unit]
    Description=Report a failed iMessage slot (Crewship managed)

    [Service]
    Type=oneshot
    WorkingDirectory=${imessageDir}
    Environment=PATH=%h/.local/bin:%h/.bun/bin:/usr/local/bin:/usr/bin:/bin
    Environment=FM_IMESSAGE_SLOT=%i
    Environment="FM_HOME=${firstmateDir}"
    ${imessagePortEnv}
    ${imessageRelayEnvLine}StateDirectory=fm-imessage
    StateDirectoryMode=0700
    UMask=0077
    ${fmMountPreLines [ "state" "config" "data" ]}ExecStart="${bunPkg}/bin/bun" "${localBin}/imessage-selfheal.ts" failed
  '';

  fmImessageCheckService = ''
    # Crewship managed (Nix)
    [Unit]
    Description=Check that the iMessage bridge answers and alert once on outage (Crewship managed)

    [Service]
    Type=oneshot
    WorkingDirectory=${imessageDir}
    Environment=PATH=%h/.local/bin:%h/.bun/bin:/usr/local/bin:/usr/bin:/bin
    Environment="FM_HOME=${firstmateDir}"
    ${imessagePortEnv}
    ${imessageRelayEnvLine}StateDirectory=fm-imessage
    StateDirectoryMode=0700
    UMask=0077
    ${fmMountPreLines [ "state" "config" "data" ]}ExecStart="${bunPkg}/bin/bun" "${localBin}/imessage-selfheal.ts" check
  '';

  fmImessageCheckTimer = ''
    # Crewship managed (Nix)
    [Unit]
    Description=Check the iMessage bridge every 5 min (Crewship managed)

    [Timer]
    OnBootSec=2min
    OnUnitActiveSec=5min
    Unit=fm-imessage-check.service

    [Install]
    WantedBy=timers.target
  '';

  fmCardsTunnelService = ''
    # Crewship managed (Nix)
    [Unit]
    Description=Cloudflare tunnel to the iMessage card pages (Crewship managed)
    After=network-online.target

    [Service]
    Type=simple
    ExecStart=/bin/sh -c 'TUNNEL_TOKEN="$$${imessageCardTokenEnv}" exec "${cloudflaredPkg}/bin/cloudflared" tunnel --config /dev/null --no-autoupdate --metrics ${imessageCardMetrics} run'
    Restart=always
    RestartSec=5

    [Install]
    WantedBy=default.target
  '';

  fmSignalService = ''
    # Crewship managed (Nix)
    [Unit]
    Description=Signal bridge, saves secrets sent to Note to Self (Crewship managed)
    After=network-online.target
    Wants=network-online.target
    ConditionPathExists=%h/.local/share/signal-cli/data/accounts.json

    [Service]
    Environment=PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin
    UMask=0077
    NoNewPrivileges=yes
    ExecStart=${localBin}/fm-signal --account ${signal.account or ""} --secrets-file ${signal.secrets_file or "${home}/.config/crewship-signal.env"} --signal-cli ${signalCliPkg}/bin/signal-cli
    Restart=on-failure
    RestartSec=30

    [Install]
    WantedBy=default.target
  '';

  fmInstaReplyScript = ''
    #!/usr/bin/env bash
    export INSTAGRAM_DM_OPERATOR=${lib.escapeShellArg igOperator}
    export INSTAGRAM_DM_SESSION=${lib.escapeShellArg igSession}
    export INSTAGRAM_DM_DIR=${lib.escapeShellArg igState}
    export INSTAGRAM_DM_INTERVAL=${lib.escapeShellArg (toString igInterval)}
    export INSTAGRAM_DM_NOTIFY=${lib.escapeShellArg igNotify}
    export FM_HOME=${lib.escapeShellArg firstmateDir}
    [ ! -f ${lib.escapeShellArg "${igSessionDir}/dm.env"} ] || { set -a; . ${lib.escapeShellArg "${igSessionDir}/dm.env"}; set +a; }
    ${if igBackend == "graph" then ''
    export INSTAGRAM_DM_LOG=${lib.escapeShellArg igLog}
    exec ${lib.escapeShellArg "${bunPkg}/bin/bun"} ${lib.escapeShellArg "${igDeskDir}/instagram-graph.ts"} reply "$@"
    '' else ''
    exec ${lib.escapeShellArg "${uvPkg}/bin/uv"} run --no-project --isolated --quiet --with instagrapi --with 'certifi>=2026.10.19' python ${lib.escapeShellArg igScript} reply "$@"
    ''}
  '';

  igDeskService = ''
    # Crewship managed (Nix)
    [Unit]
    Description=Instagram front desk (Crewship managed)
    After=network-online.target
    Conflicts=instagram-thread-agent.service

    [Service]
    WorkingDirectory=${igDeskDir}
    Environment=PATH=%h/.local/bin:%h/.bun/bin:/usr/local/bin:/usr/bin:/bin
    Environment="FM_HOME=${firstmateDir}"
    Environment=INSTAGRAM_DM_DIR=${igState}
    Environment=INSTAGRAM_DM_LOG=${igLog}
    Environment="FM_INSTAGRAM_DESK_MODEL=${igDeskModel}"
    Environment="FM_INSTAGRAM_DESK_OWNER_NAME=${igDeskOwnerName}"
    Environment="FM_INSTAGRAM_DESK_SUPERVISOR_MODEL=${igDeskSupervisorModel}"
    Environment=FM_INSTAGRAM_DESK_QUIET_MS=${toString igDeskQuietMs}
    Environment=FM_INSTAGRAM_DESK_REEL_QUIET_MS=${toString igDeskReelQuietMs}
    StateDirectory=instagram-desk
    StateDirectoryMode=0700
    UMask=0077
    ${fmMountPreLines [ "state" ]}ExecStart=${bunPkg}/bin/bun instagram-desk.ts
    KillMode=mixed
    TimeoutStopSec=10
    Restart=always
    RestartSec=15

    [Install]
    WantedBy=default.target
  '';

  igAgentService = ''
    # Crewship managed (Nix)
    [Unit]
    Description=Independent Instagram thread agent (Crewship managed)
    After=network-online.target instagram-dm-listen.service
    Conflicts=instagram-desk.service

    [Service]
    WorkingDirectory=${igDeskDir}
    Environment=PATH=%h/.local/bin:%h/.bun/bin:${optmemPkg}/bin:/run/current-system/sw/bin:/usr/local/bin:/usr/bin:/bin
    Environment="FM_HOME=${firstmateDir}"
    Environment="INSTAGRAM_DM_DIR=${igState}"
    Environment="INSTAGRAM_DM_LOG=${igLog}"
    Environment="INSTAGRAM_DM_SENT=${igState}/sent.jsonl"
    Environment="INSTAGRAM_AGENT_STATE=${home}/.local/state/instagram-agent"
    Environment="INSTAGRAM_AGENT_MEMO=${optmemPkg}/bin/memo"
    Environment="MEMORY_DIR=${home}/.local/state/instagram-agent/memory"
    Environment="INSTAGRAM_AGENT_MODEL=${igAgentModel}"
    Environment="INSTAGRAM_AGENT_QUIET_MS=${toString igAgentQuietMs}"
    Environment="INSTAGRAM_AGENT_REEL_QUIET_MS=${toString igAgentReelQuietMs}"
    Environment="INSTAGRAM_AGENT_NOTIFY=${firstmateDir}/bin/fm-inbox.sh note"
    Environment="FM_INSTA_REPLY_CMD=${localBin}/fm-insta-reply"
    Environment="INSTAGRAM_AGENT_MODEL_CMD=${localBin}/omp -p --no-tools --no-extensions --no-skills --no-rules --no-session --model ${igAgentModel}"
    StateDirectory=instagram-agent
    StateDirectoryMode=0700
    UMask=0077
    ${fmMountPreLines [ "state" ]}ExecStart=${bunPkg}/bin/bun ${igDeskDir}/instagram-thread-agent.ts
    Restart=always
    RestartSec=15

    [Install]
    WantedBy=default.target
  '';

  fmIgAgentScript = ''
    #!/usr/bin/env bash
    exec env INSTAGRAM_AGENT_STATE=${lib.escapeShellArg "${home}/.local/state/instagram-agent"} ${bunPkg}/bin/bun ${lib.escapeShellArg "${igDeskDir}/fm-ig-agent.ts"} "$@"
  '';
  igListenService = ''
    # Crewship managed (Nix)
    [Unit]
    Description=Instagram DM realtime listener (Crewship managed)
    After=network-online.target
    ConditionPathExists=${igSession}

    [Service]
    Environment=PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin
    Environment=FM_HOME=${firstmateDir}
    Environment=INSTAGRAM_DM_OPERATOR=${igOperator}
    Environment=INSTAGRAM_DM_SESSION=${igSession}
    Environment=INSTAGRAM_DM_DIR=${igState}
    Environment=INSTAGRAM_DM_LOG=${igLog}
    Environment="INSTAGRAM_DM_NOTIFY=${igNotify}"
    Environment=INSTAGRAM_DM_INTERVAL=${toString igInterval}
    EnvironmentFile=-${igSessionDir}/dm.env
    ${fmMountPreLines [ "state" ]}ExecStart=${uvPkg}/bin/uv run --no-project --isolated --quiet --with instagrapi --with 'certifi>=2026.10.19' python ${igScript} listen
    Restart=on-failure
    RestartSec=30

    [Install]
    WantedBy=default.target
  '';

  igPollService = ''
    # Crewship managed (Nix)
    [Unit]
    Description=Poll the agent Instagram DMs (Crewship managed)
    ConditionPathExists=${igSession}

    [Service]
    Type=oneshot
    Environment=PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin
    Environment=FM_HOME=${firstmateDir}
    Environment=INSTAGRAM_DM_OPERATOR=${igOperator}
    Environment=INSTAGRAM_DM_SESSION=${igSession}
    Environment=INSTAGRAM_DM_DIR=${igState}
    Environment=INSTAGRAM_DM_LOG=${igLog}
    Environment="INSTAGRAM_DM_NOTIFY=${igNotify}"
    Environment=INSTAGRAM_DM_INTERVAL=${toString igInterval}
    EnvironmentFile=-${igSessionDir}/dm.env
    ${fmMountPreLines [ "state" ]}ExecStart=${uvPkg}/bin/uv run --no-project --isolated --quiet --with instagrapi --with 'certifi>=2026.10.19' python ${igScript} poll
  '';

  igPollTimer = ''
    # Crewship managed (Nix)
    [Unit]
    Description=Poll the agent Instagram DMs (Crewship managed)

    [Timer]
    Unit=instagram-dm-poll.service
    OnCalendar=*:0/${toString (lib.max 1 (lib.min 30 (igInterval / 60)))}
    RandomizedDelaySec=60s
    AccuracySec=10s
    Persistent=true

    [Install]
    WantedBy=timers.target
  '';

  igGraphRefreshService = ''
    # Crewship managed (Nix)
    [Unit]
    Description=Refresh the Instagram API token (Crewship managed)
    ConditionPathExists=${igState}/graph-token.json

    [Service]
    Type=oneshot
    WorkingDirectory=${igDeskDir}
    Environment=INSTAGRAM_DM_DIR=${igState}
    EnvironmentFile=-${igSessionDir}/dm.env
    UMask=0077
    ${fmMountPreLines [ "state" ]}ExecStart=${bunPkg}/bin/bun instagram-graph.ts refresh
  '';

  igGraphRefreshTimer = ''
    # Crewship managed (Nix)
    [Unit]
    Description=Refresh the Instagram API token weekly (Crewship managed)

    [Timer]
    Unit=instagram-graph-refresh.service
    OnCalendar=weekly
    RandomizedDelaySec=1h
    Persistent=true

    [Install]
    WantedBy=timers.target
  '';

  igCuratorService = ''
    # Crewship managed (Nix)
    [Unit]
    Description=Send the operator a few Instagram reels worth watching (Crewship managed)
    After=network-online.target
    ConditionPathExists=${igCuratorSession}
    ConditionPathExists=${igCuratorConfig}

    [Service]
    Type=oneshot
    TimeoutStartSec=2h
    Environment=PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin
    Environment=INSTAGRAM_DM_OPERATOR=${igOperator}
    Environment=INSTAGRAM_DM_SESSION=${igCuratorSession}
    Environment=INSTAGRAM_DM_DIR=${igCuratorState}
    Environment=CURATOR_DM_SESSION=${igSession}
    Environment=CURATOR_DM_DIR=${igState}
    Environment=CURATOR_DM_LOG=${igLog}
    EnvironmentFile=-${igSessionDir}/dm.env
    Environment=INSTAGRAM_DM_INTERVAL=${toString igInterval}
    Environment=CURATOR_CONFIG=${igCuratorConfig}
    Environment=CURATOR_LOG=${igCuratorLog}
    ${fmMountPreLines [ "state" ]}ExecStart=${uvPkg}/bin/uv run --no-project --isolated --quiet --with instagrapi --with 'certifi>=2026.10.19' python ${igCuratorScript} run
  '';

  igCuratorTimer = ''
    # Crewship managed (Nix)
    [Unit]
    Description=Send the operator a few Instagram reels worth watching, three times a day (Crewship managed)

    [Timer]
    Unit=instagram-reel-curator.service
    OnCalendar=*-*-* 09,14,19:00:00
    RandomizedDelaySec=90min
    AccuracySec=1min

    [Install]
    WantedBy=timers.target
  '';
in
{
  home.packages =
    lib.optionals imessageOn [ bunPkg ]
    ++ lib.optionals (imessageOn && imessageCards != null) [ cloudflaredPkg ]
    ++ lib.optionals signalOn [ signalCliPkg ]
    ++ lib.optionals igOn [ bunPkg uvPkg ];

  home.file =
    lib.optionalAttrs imessageOn (
      lib.listToAttrs (map (f:
        lib.nameValuePair ".local/bin/${f}" { source = "${imessageBinDir}/${f}"; }
      ) (imessageBinFiles ++ [ "imessage-deploy.ts" "ownership.ts" "imessage-selfheal.ts" ]))
      // {
        ".local/share/crewship/imessage/stage" = {
          source = imessageStageDir;
          recursive = true;
        };
        ".local/share/crewship/imessage/node_modules".source = "${imessageDepsPkg}/lib/node_modules";
        ".config/systemd/user/fm-imessage.service".text = fmImessageService;
        ".config/systemd/user/fm-imessage@.service".text = fmImessageSlotService;
        ".config/systemd/user/fm-imessage-heal@.service".text = fmImessageHealService;
        ".config/systemd/user/fm-imessage-check.service".text = fmImessageCheckService;
        ".config/systemd/user/fm-imessage-check.timer".text = fmImessageCheckTimer;
        ".config/systemd/user/default.target.wants/fm-imessage.service".source =
          cs.mkLink "fm-imessage" "${userUnits}/fm-imessage.service";
        ".config/systemd/user/timers.target.wants/fm-imessage-check.timer".source =
          cs.mkLink "fm-imessage-check" "${userUnits}/fm-imessage-check.timer";
      }
      // lib.optionalAttrs (imessageCards != null) {
        ".config/systemd/user/fm-cards-tunnel.service".text = fmCardsTunnelService;
        ".config/systemd/user/default.target.wants/fm-cards-tunnel.service".source =
          cs.mkLink "fm-cards-tunnel" "${userUnits}/fm-cards-tunnel.service";
      }
    )
    // lib.optionalAttrs signalOn {
      ".local/bin/fm-signal" = {
        source = ../../apps/signal/signal_bridge.py;
        executable = true;
      };
      ".config/systemd/user/fm-signal.service".text = fmSignalService;
      ".config/systemd/user/default.target.wants/fm-signal.service".source =
        cs.mkLink "fm-signal" "${userUnits}/fm-signal.service";
    }
    // lib.optionalAttrs igOn {
      ".local/share/crewship/instagram-desk" = {
        source = igDeskDirDrv;
        recursive = true;
      };
      ".local/bin/instagram_dm.py".source = "${igScriptsDir}/instagram_dm.py";
      ".local/bin/reel_curator.py".source = "${igScriptsDir}/reel_curator.py";
      ".local/bin/fm-insta-reply" = {
        text = fmInstaReplyScript;
        executable = true;
      };
      ".config/systemd/user/instagram-desk.service".text = igDeskService;
      ".config/systemd/user/instagram-dm-listen.service".text = igListenService;
      ".config/systemd/user/instagram-dm-poll.service".text = igPollService;
      ".config/systemd/user/instagram-dm-poll.timer".text = igPollTimer;
      ".config/systemd/user/default.target.wants/instagram-dm-listen.service".source =
        cs.mkLink "instagram-dm-listen" "${userUnits}/instagram-dm-listen.service";
      ".config/systemd/user/timers.target.wants/instagram-dm-poll.timer".source =
        cs.mkLink "instagram-dm-poll" "${userUnits}/instagram-dm-poll.timer";
    }
    // lib.optionalAttrs (!igAgentOn) {
      ".config/systemd/user/default.target.wants/instagram-desk.service".source =
        cs.mkLink "instagram-desk" "${userUnits}/instagram-desk.service";
    }
    // lib.optionalAttrs igAgentOn {
      ".config/systemd/user/instagram-thread-agent.service".text = igAgentService;
      ".local/bin/fm-ig-agent" = { text = fmIgAgentScript; executable = true; };
      ".config/systemd/user/default.target.wants/instagram-thread-agent.service".source =
        cs.mkLink "instagram-thread-agent" "${userUnits}/instagram-thread-agent.service";
    }
    // lib.optionalAttrs (igOn && igBackend == "graph") {
      ".config/systemd/user/instagram-graph-refresh.service".text = igGraphRefreshService;
      ".config/systemd/user/instagram-graph-refresh.timer".text = igGraphRefreshTimer;
      ".config/systemd/user/timers.target.wants/instagram-graph-refresh.timer".source =
        cs.mkLink "instagram-graph-refresh" "${userUnits}/instagram-graph-refresh.timer";
    }
    // lib.optionalAttrs (igOn && igCuratorOn) {
      ".config/systemd/user/instagram-reel-curator.service".text = igCuratorService;
      ".config/systemd/user/instagram-reel-curator.timer".text = igCuratorTimer;
      ".config/systemd/user/timers.target.wants/instagram-reel-curator.timer".source =
        cs.mkLink "instagram-reel-curator" "${userUnits}/instagram-reel-curator.timer";
    };
}
