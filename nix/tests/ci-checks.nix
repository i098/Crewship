# Bounded formal checks of the native Nix CI modules (nix/system/ci*.nix, nix/home/ci.nix).
# Evaluated by `nix flake check` against the real system-manager and home-manager modules.
{ pkgs, system-manager, home-manager }:
let
  lib = pkgs.lib;

  evalSystem = doc: extra: system-manager.lib.makeSystemConfig {
    modules = [
      ../system/base.nix
      ({
        crewship = {
          config = doc;
          facts = { processor_vcpus = 8; memtotal_mb = 16384; swaptotal_mb = 0; distribution_release = "noble"; };
        } // extra;
      })
    ];
  };

  evalHome = doc: extra: home-manager.lib.homeManagerConfiguration {
    inherit pkgs;
    modules = [
      ../home/crew.nix
      ({
        crewship = {
          config = doc;
          facts = { processor_vcpus = 8; memtotal_mb = 16384; swaptotal_mb = 0; distribution_release = "noble"; };
        } // extra;
      })
    ];
  };

  fullDoc = {
    profiles = { docker = true; forgejo = true; agents = true; tailscale = true; };
    runner_up = {
      build_gate = true;
      repos = [
        { repo = "i098/crewship"; slots = 2; labels = [ "crewship" ]; }
        { repo = "i098/stargazing"; slots = 1; labels = [ "stargazing" ]; }
      ];
      machines = [
        { name = "mac"; ssh = [ "mac" ]; cores = 2; memory_gb = 4; }
      ];
    };
  };

  fullCi = {
    dockerDaemonSettings = { default-cgroupns-mode = "private"; };
    runnerUpOverrides = {
      i098-crewship = cfg: cfg // { logKeepDays = 14; };
    };
    runnerUpKnownHosts = "mac ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIExampleKeyForMacHost\n";
    forgejoGithubPushCred = "/etc/credstore.encrypted/forgejo-github-push.cred";
  };

  fullSys = (evalSystem fullDoc { ci = fullCi; }).config;
  fullHome = (evalHome fullDoc { ci = fullCi; }).config;

  # Host-path override check: crewship.vars.crewship_docker_data_root and crewship_runner_up_state_dir,
  # plus a custom local-place image set through runnerUpOverrides.
  hostPathSys = (evalSystem fullDoc {
    ci = fullCi // {
      dockerDaemonSettings = fullCi.dockerDaemonSettings // { storage-driver = "overlay2"; };
      runnerUpOverrides = {
        i098-crewship = cfg: cfg // {
          machines = map (m:
            if m.name == "local" then
              m // { places = map (p: p // { image = "crewship-custom-ci:v1"; }) m.places; }
            else
              m
          ) cfg.machines;
        };
      };
    };
    vars = {
      crewship_docker_data_root = "/sdb-disk/docker";
      crewship_runner_up_state_dir = "/sdb-disk/runner-up";
    };
  }).config;

  # Repo-removal switch check: drop i098/stargazing and verify its unit, config, and ci-* user disappear.
  reducedDoc = fullDoc // {
    runner_up = fullDoc.runner_up // {
      repos = [ { repo = "i098/crewship"; slots = 2; labels = [ "crewship" ]; } ];
    };
  };
  reducedSys = (evalSystem reducedDoc { ci = fullCi; }).config;
  dindSys = (evalSystem (fullDoc // {
    runner_up.repos = [ ((lib.head fullDoc.runner_up.repos) // { docker = "dind"; }) ];
  }) { ci = fullCi; }).config;

  # Opt-out lockdown checks:
  # (a) ciJitRunners = false with serviceSandbox = true AND dockerGroupUsers = [ "crew" ]
  #     (must keep state/cache outside /home AND preserve both docker and ci-docker groups).
  optOutSandboxedSys = (evalSystem fullDoc {
    ci = fullCi // { dockerGroupUsers = [ "crew" ]; };
    lockdown = { ciJitRunners = false; serviceSandbox = true; };
  }).config;
  # (b) ciJitRunners = false with serviceSandbox = false.
  optOutUnsandboxedSys = (evalSystem fullDoc {
    ci = fullCi;
    lockdown = { ciJitRunners = false; serviceSandbox = false; };
  }).config;

  requiredSandboxKeys = [
    "NoNewPrivileges" "ProtectSystem" "ProtectHome" "PrivateTmp" "PrivateDevices"
    "ProtectKernelTunables" "ProtectKernelModules" "ProtectControlGroups"
    "RestrictNamespaces" "RestrictAddressFamilies" "LockPersonality"
    "SystemCallFilter" "CapabilityBoundingSet"
  ];
  privilegedGroups = [ "sudo" "admin" "docker" "lxd" ];

  sandboxedServiceNames = [
    "runner-up-i098-crewship"
    "runner-up-i098-stargazing"
    "forgejo"
    "forgejo-dump"
  ];

  credentialServiceNames = [
    "runner-up-i098-crewship"
    "runner-up-i098-stargazing"
    "forgejo"
    "forgejo-no-mistakes-token@"
  ];

  hasNoEnvFile = svc: !(svc.serviceConfig ? EnvironmentFile);
  hasEncryptedCreds = svc:
    (svc.serviceConfig ? LoadCredentialEncrypted)
    && (builtins.length svc.serviceConfig.LoadCredentialEncrypted > 0)
    && builtins.all (c: lib.hasInfix "/etc/credstore.encrypted/" c) svc.serviceConfig.LoadCredentialEncrypted;

  hasFullSandbox = svc:
    builtins.all (k: svc.serviceConfig ? ${k}) requiredSandboxKeys
    && svc.serviceConfig.NoNewPrivileges == true
    && svc.serviceConfig.ProtectSystem == "strict"
    && svc.serviceConfig.ProtectHome == true
    && svc.serviceConfig.CapabilityBoundingSet == "";

  ciAndSvcUsers = [ "ci-i098-crewship" "ci-i098-stargazing" "svc-forgejo" ];

  userIsUnprivileged = name:
    let u = fullSys.users.users.${name};
    in (u.isSystemUser or false) == true
      && (u.shell or "") == "/usr/sbin/nologin"
      && builtins.all (g: !(builtins.elem g (u.extraGroups or [ ]))) privilegedGroups;

  # Evaluate config.assertions directly through nix/system/host.nix (which imports ci.nix) so
  # deleting the wiring in ci.nix fails this check, and also prove makeSystemConfig aborts on failure.
  failedAssertions = doc: facts: ciExtra:
    let
      evaled = lib.evalModules {
        modules = [
          { options.assertions = lib.mkOption { type = lib.types.listOf lib.types.anything; default = [ ]; }; }
          ../system/host.nix
          {
            _module.args.pkgs = pkgs;
            crewship = {
              config = doc;
              inherit facts;
              ci = ciExtra;
            };
          }
        ];
      };
    in
    builtins.filter (a: !a.assertion) evaled.config.assertions;

  baseFacts = { processor_vcpus = 8; memtotal_mb = 16384; swaptotal_mb = 0; distribution = "Ubuntu"; distribution_version = "24.04"; };

  invalidCases = [
    { name = "runner-up-no-docker"; expect = "requires the docker profile"; doc = { profiles.docker = false; runner_up.repos = [ { repo = "a/b"; slots = 1; labels = [ "x" ]; } ]; }; facts = baseFacts; ci = { }; }
    { name = "runner-up-empty-repos"; expect = "needs repos"; doc = { profiles.docker = true; runner_up.repos = [ ]; }; facts = baseFacts; ci = { }; }
    { name = "runner-up-traversal"; expect = "must not traverse"; doc = { profiles.docker = true; runner_up = { data_dir = "/tmp/../etc"; repos = [ { repo = "a/b"; slots = 1; labels = [ "x" ]; } ]; }; }; facts = baseFacts; ci = { }; }
    { name = "runner-up-dup-repo"; expect = "names a repository twice"; doc = { profiles.docker = true; runner_up.repos = [ { repo = "a/b"; slots = 1; labels = [ "x" ]; } { repo = "A/B"; slots = 1; labels = [ "y" ]; } ]; }; facts = baseFacts; ci = { }; }
    { name = "runner-up-dup-instance"; expect = "map to one runner-up instance name"; doc = { profiles.docker = true; runner_up.repos = [ { repo = "a/b-c"; slots = 1; labels = [ "x" ]; } { repo = "a/b_c"; slots = 1; labels = [ "y" ]; } ]; }; facts = baseFacts; ci = { }; }
    { name = "runner-up-reserved-only"; expect = "needs a label besides"; doc = { profiles.docker = true; runner_up.repos = [ { repo = "a/b"; slots = 1; labels = [ "self-hosted" "linux" ]; } ]; }; facts = baseFacts; ci = { }; }
    { name = "runner-up-hosted-label"; expect = "looks like a GitHub-hosted runner"; doc = { profiles.docker = true; runner_up.repos = [ { repo = "a/b"; slots = 1; labels = [ "ubuntu-latest" ]; } ]; }; facts = baseFacts; ci = { }; }
    { name = "runner-up-mixed-dind"; expect = "serves both plain and Docker-in-Docker"; doc = { profiles.docker = true; runner_up.repos = [ { repo = "a/b"; name = "p1"; slots = 1; labels = [ "ci" ]; } { repo = "a/b"; name = "p2"; slots = 1; labels = [ "ci" ]; docker = "dind"; } ]; }; facts = baseFacts; ci = { }; }
    { name = "runner-up-bad-docker-mode"; expect = "must be \"dind\""; doc = { profiles.docker = true; runner_up.repos = [ { repo = "a/b"; slots = 1; labels = [ "ci" ]; docker = "rootless"; } ]; }; facts = baseFacts; ci = { }; }
    { name = "runner-up-local-machine"; expect = "unique and not `local`"; doc = { profiles.docker = true; runner_up = { repos = [ { repo = "a/b"; slots = 1; labels = [ "ci" ]; } ]; machines = [ { name = "local"; ssh = [ "h" ]; cores = 2; memory_gb = 4; } ]; }; }; facts = baseFacts; ci = { runnerUpKnownHosts = "h ssh-ed25519 AAAA\n"; }; }
    { name = "runner-up-dup-machine"; expect = "unique and not `local`"; doc = { profiles.docker = true; runner_up = { repos = [ { repo = "a/b"; slots = 1; labels = [ "ci" ]; } ]; machines = [ { name = "m1"; ssh = [ "h1" ]; cores = 2; memory_gb = 4; } { name = "m1"; ssh = [ "h2" ]; cores = 2; memory_gb = 4; } ]; }; }; facts = baseFacts; ci = { runnerUpKnownHosts = "h1 ssh-ed25519 AAAA\n"; }; }
    { name = "runner-up-missing-known-hosts"; expect = "requires crewship.ci.runnerUpKnownHosts"; doc = { profiles.docker = true; runner_up = { repos = [ { repo = "a/b"; slots = 1; labels = [ "ci" ]; } ]; machines = [ { name = "mac"; ssh = [ "mac" ]; cores = 2; memory_gb = 4; } ]; }; }; facts = baseFacts; ci = { }; }
    { name = "runner-up-unknown-override"; expect = "runnerUpOverrides names unknown repository"; doc = { profiles.docker = true; runner_up.repos = [ { repo = "a/b"; slots = 1; labels = [ "ci" ]; } ]; }; facts = baseFacts; ci = { runnerUpOverrides = { typo-repo = cfg: cfg; }; }; }
    { name = "runner-up-low-build-gate"; expect = "build_gate_slots is below"; doc = { profiles.docker = true; runner_up = { build_gate = true; build_gate_slots = 1; total_slots = 2; repos = [ { repo = "a/b"; slots = 1; labels = [ "ci" ]; } ]; }; }; facts = baseFacts; ci = { }; }
    { name = "runner-up-bad-io-device"; expect = "io_write_device must be an absolute path"; doc = { profiles.docker = true; runner_up = { io_write_device = "dev/sda"; repos = [ { repo = "a/b"; slots = 1; labels = [ "ci" ]; } ]; }; }; facts = baseFacts; ci = { }; }
    { name = "runner-up-bad-io-mb"; expect = "io_write_mb and io_write_iops must be positive"; doc = { profiles.docker = true; runner_up = { io_write_mb = 0; repos = [ { repo = "a/b"; slots = 1; labels = [ "ci" ]; } ]; }; }; facts = baseFacts; ci = { }; }
    { name = "runner-up-dind-on-2604"; expect = "requires Ubuntu 24.04"; doc = { profiles.docker = true; runner_up.repos = [ { repo = "a/b"; slots = 1; labels = [ "ci" ]; docker = "dind"; } ]; }; facts = baseFacts // { distribution_version = "26.04"; }; ci = { }; }
  ];

  # Fixed expected runner-up config for i098/crewship
  # plus the SSH credential options injected for remote machine `mac` and the logKeepDays = 14 override.
  expectedCrewshipRuJson = {
    stateDir = "/var/lib/runner-up/i098-crewship";
    github = { repos = [ "i098/crewship" ]; };
    pools = [ { label = "crewship"; } ];
    machines = [
      {
        name = "local";
        cores = 4;
        memoryMB = 8192;
        places = [
          { id = "i098-crewship-1"; provider = "docker"; pools = [ "crewship" ]; cores = 4; memoryMB = 8192; image = "crewship-ci-runner:latest"; }
          { id = "i098-crewship-2"; provider = "docker"; pools = [ "crewship" ]; cores = 4; memoryMB = 8192; image = "crewship-ci-runner:latest"; }
        ];
      }
      {
        name = "mac";
        ssh = [ "mac" "-i" "/run/credentials/runner-up-i098-crewship.service/ssh-key" "-o" "UserKnownHostsFile=/etc/crewship/runner-up/known_hosts" ];
        cores = 2;
        memoryMB = 4096;
        places = [
          { id = "mac-1"; provider = "docker"; pools = [ "crewship" ]; cores = 4; memoryMB = 8192; }
        ];
      }
    ];
    logKeepDays = 14;
  };

  dropInText = fullHome.home.file.".config/systemd/user/no-mistakes-daemon-.service.d/forgejo.conf".text;
  appIniText = fullSys.environment.etc."crewship/forgejo/app.ini".text;

  caBundle = pkgs.callPackage ../pkgs/ca-bundle.nix { };
  callCrewPkg = lib.callPackageWith (pkgs // { "ca-bundle" = caBundle; callPackage = callCrewPkg; });
  forgejoPkg = callCrewPkg ../pkgs/forgejo.nix { };

  # Live proof: Forgejo crash-looped with "Error saving internal token" because it ignores FORGEJO__* variables
  # and tried to write its read-only app.ini, and the token the units read from the CLI's stdout carried a warning.
  # Run the module's wrapper and app.ini read-only, moving only their paths into $TMPDIR, with the CLI units' bare PATH.
  forgejoWrapper = lib.head (lib.splitString " " fullSys.systemd.services.forgejo.serviceConfig.ExecStart);
  forgejoSecretsCheck = pkgs.runCommand "crewship-ci-forgejo-reads-secrets-from-read-only-app-ini"
    { nativeBuildInputs = [ forgejoPkg ]; } ''
      export HOME=$TMPDIR/home
      secrets=$TMPDIR/secrets work=$TMPDIR/work conf=$TMPDIR/conf
      mkdir -p "$HOME" "$secrets" "$work" "$conf"
      forgejo generate secret SECRET_KEY > "$secrets/secret-key"
      forgejo generate secret INTERNAL_TOKEN > "$secrets/internal-token"
      forgejo generate secret JWT_SECRET > "$secrets/jwt-secret"
      sed -E -e 's#file:/[^ ]*/(secret-key|internal-token|jwt-secret)$#file:'"$secrets"'/\1#' \
        -e "s|/var/lib/forgejo|$work|g" -e "s|^RUN_USER = .*|RUN_USER = $(id -un)|" \
        ${pkgs.writeText "app.ini" appIniText} > "$conf/app.ini"
      chmod 0444 "$conf/app.ini"
      chmod 0555 "$conf"
      sed -e "s|/etc/crewship/forgejo/app.ini|$conf/app.ini|" -e "s|/var/lib/forgejo|$work|g" ${forgejoWrapper} > fj
      chmod +x fj
      bare=${lib.makeBinPath [ pkgs.coreutils ]}
      PATH=$bare ./fj migrate
      PATH=$bare ./fj admin user create --admin --username crew --email crew@localhost --random-password > /dev/null
      PATH=$bare ./fj admin user list --admin | grep -Eq '^1[[:space:]]+crew[[:space:]]'
      token=$(PATH=$bare ./fj admin user generate-access-token --raw --username crew --token-name probe --scopes read:user)
      [[ "$token" =~ ^[0-9a-f]{40}$ ]] || { echo "the Forgejo CLI's stdout is not one access token" >&2; exit 1; }
      touch $out
    '';

  # Live proof: the activation printed "awk: command not found" and left legacy runner-up@ user units running.
  # Run the real activation snippet with only coreutils on PATH and a systemctl that logs its calls.
  fakeSystemctl = pkgs.writeShellScript "fake-systemctl" ''
    printf '%s\n' "$*" >> "$SCTL_LOG"
    case "$*" in
      *list-units*) echo 'runner-up@i098-crewship.service loaded active running runner-up i098-crewship' ;;
      *is-active*) exit 3 ;;
    esac
  '';
  stopLegacyScript = pkgs.writeText "stop-legacy-ci-user-units"
    (builtins.replaceStrings [ fullHome.systemd.user.systemctlPath ] [ "${fakeSystemctl}" ]
      fullHome.home.activation.stopLegacyCiUserUnits.data);
  # Live proof: with forgejoGithubPushCred set and its file missing, forgejo.service looped on "Failed to set up
  # credentials: Protocol error". Run the module's check against a credential folder that lacks only that file.
  forgejoCheckSecretsCheck = pkgs.runCommand "crewship-ci-forgejo-check-secrets-names-every-credential" { } ''
    sed "s|/etc/credstore.encrypted/|$TMPDIR/creds/|g" ${fullSys.systemd.services.forgejo-check-secrets.serviceConfig.ExecStart} > check
    mkdir creds
    for n in secret-key internal-token jwt-secret; do echo x > "creds/forgejo-$n.cred"; done
    if bash check 2> err; then echo "the check passed without forgejo-github-push.cred" >&2; exit 1; fi
    grep -F "missing encrypted credential $TMPDIR/creds/forgejo-github-push.cred" err
    echo x > creds/forgejo-github-push.cred
    bash check
    touch $out
  '';

  homeStopCheck = pkgs.runCommand "crewship-ci-home-stops-legacy-runner-up-instances"
    { nativeBuildInputs = [ pkgs.python3 ]; } ''
      export XDG_RUNTIME_DIR=$TMPDIR/xdg SCTL_LOG=$TMPDIR/sctl.log
      mkdir -p "$XDG_RUNTIME_DIR"
      python3 -c 'import socket, sys; socket.socket(socket.AF_UNIX).bind(sys.argv[1])' "$XDG_RUNTIME_DIR/bus"
      PATH=${lib.makeBinPath [ pkgs.coreutils ]} ${pkgs.bash}/bin/bash -euo pipefail ${stopLegacyScript}
      grep -qx -- '--user stop runner-up@i098-crewship.service' "$SCTL_LOG"
      grep -qx -- '--user disable runner-up@i098-crewship.service' "$SCTL_LOG"
      touch $out
    '';

  dockerJson = builtins.fromJSON (builtins.unsafeDiscardStringContext fullSys.environment.etc."docker/daemon.json".text);
  hostDockerJson = builtins.fromJSON (builtins.unsafeDiscardStringContext hostPathSys.environment.etc."docker/daemon.json".text);
  crewshipRuJson = builtins.fromJSON (builtins.unsafeDiscardStringContext fullSys.environment.etc."crewship/runner-up/i098-crewship.json".text);
  hostRuJson = builtins.fromJSON (builtins.unsafeDiscardStringContext hostPathSys.environment.etc."crewship/runner-up/i098-crewship.json".text);
  optOutSandboxedRuJson = builtins.fromJSON (builtins.unsafeDiscardStringContext optOutSandboxedSys.environment.etc."crewship/runner-up/i098-crewship.json".text);

  helperExec = fullSys.systemd.services.crewship-ci-docker-helper.serviceConfig.ExecStart;

  # Live proof: a fresh host's first switch failed with "Detected unsafe path transition /var/lib/forgejo (owned by
  # svc-forgejo) -> /var/lib/forgejo/data (owned by root)", because systemd-tmpfiles creates a missing parent as root.
  # Below each directory a rule gives to an account other than root, every parent of a deeper rule needs a rule too.
  tmpfilesParentsRuled = sys:
    let
      # Some modules align their columns with several spaces.
      fields = r: builtins.filter (f: f != "") (lib.splitString " " r);
      rules = map (r: let f = fields r; in { type = lib.head f; path = lib.elemAt f 1; user = lib.elemAt f 3; })
        sys.systemd.tmpfiles.rules;
      created = builtins.filter (r: builtins.elem r.type [ "d" "f" ]) rules;
      ruled = map (r: r.path) created;
      tops = map (r: r.path) (builtins.filter (r: r.type == "d" && r.user != "root") created);
      parentsBelow = top: path:
        let parts = lib.init (lib.splitString "/" (lib.removePrefix "${top}/" path));
        in lib.genList (n: "${top}/${lib.concatStringsSep "/" (lib.take (n + 1) parts)}") (builtins.length parts);
    in
    builtins.all (top: builtins.all (path:
      !(lib.hasPrefix "${top}/" path) || builtins.all (dir: builtins.elem dir ruled) (parentsBelow top path)
    ) ruled) tops;

  # Live proof: systemd sets StateDirectoryMode, 0755 unless the unit names one, at every start, so the tmpfiles
  # modes alone left /var/lib/forgejo open to every account on a live host. The CI units all set User=; units
  # without one, such as system-manager's userborn, run as root and are not this module's.
  stateDirsClosedToOthers = sys: builtins.all (svc:
    !(svc.serviceConfig ? StateDirectory && svc.serviceConfig ? User)
    || builtins.match "0?[0-7][0-7]0" (svc.serviceConfig.StateDirectoryMode or "0755") != null
  ) (builtins.attrValues sys.systemd.services);

  # Live proof: runner-up serve starts its agent without --state-dir, and in a sandboxed coordinator the agent failed
  # with "mkdir /var/lib/ci-<instance>/.local: read-only file system". Each such unit must point XDG_STATE_HOME,
  # where the agent keeps its folder, inside a folder the unit may write.
  coordinators = sys: builtins.filter (svc: lib.hasInfix "crewship-runner-up-serve" (toString (svc.serviceConfig.ExecStart or "")))
    (builtins.attrValues sys.systemd.services);
  agentStateWritable = svc:
    let
      sc = svc.serviceConfig;
      writable = (sc.ReadWritePaths or [ ]) ++ lib.optional (sc ? StateDirectory) "/var/lib/${sc.StateDirectory}";
      xdg = lib.findFirst (e: lib.hasPrefix "XDG_STATE_HOME=" e) null sc.Environment;
      dir = lib.removePrefix "XDG_STATE_HOME=" xdg;
    in
    (sc.ProtectSystem or null) != "strict"
    || (xdg != null && builtins.any (w: dir == w || lib.hasPrefix "${w}/" dir) writable);

  runnerSwitchSafe = sys: dind:
    let
      services = sys.systemd.services;
      boot = services.runner-up-image-boot;
      bootUnit = "runner-up-image-boot.service";
      scheduledBy = targets: svc: !svc.restartIfChanged && svc.wantedBy == targets && svc.requiredBy == [ ];
      atBoot = scheduledBy [ "multi-user.target" ];
    in
    atBoot boot && builtins.elem "docker.service" boot.after
    && builtins.all (scheduledBy [ ])
      [ services.runner-up-image services.runner-up-clean services.runner-up-guard ]
    && coordinators sys != [ ] && builtins.all (svc:
      atBoot svc && builtins.elem bootUnit svc.after && !(builtins.elem bootUnit svc.wants)
      && builtins.elem bootUnit svc.requires == dind
      && builtins.elem "crewship-ci-docker-helper.service" svc.requires
    ) (coordinators sys);

  # Bounded check for runner-up-guard.service Environment quoting (0, 1, and multiple entries).
  # systemd splits unquoted spaces in Environment= into separate assignments and drops entries without '='.
  guardEnvValid = { sys, instances, ioHeavy }:
    let
      text = sys.systemd.units."runner-up-guard.service".text;
      envLines = builtins.filter (l: lib.hasPrefix "Environment=" l) (lib.splitString "\n" text);
      lineOk = l:
        (lib.hasPrefix ''Environment="'' l && lib.hasSuffix ''"'' l)
        || !(lib.hasInfix " " l);
      pathIdx = lib.lists.findFirstIndex (l: lib.hasPrefix "Environment=PATH=" l) (-1) envLines;
      defaultPathIdx = lib.lists.findFirstIndex (l: lib.hasPrefix ''Environment="PATH='' l) (-1) envLines;
    in
    builtins.all lineOk envLines
    && builtins.elem ''Environment="RUNNER_UP_INSTANCES=${lib.concatStringsSep " " instances}"'' envLines
    && builtins.elem ''Environment="RUNNER_UP_IO_HEAVY=${lib.concatStringsSep " " ioHeavy}"'' envLines
    && defaultPathIdx >= 0
    && pathIdx > defaultPathIdx;

  guardCases = [
    {
      sys = fullSys;
      instances = [ "i098-crewship" "i098-stargazing" ];
      ioHeavy = [ ];
    }
    {
      sys = (evalSystem (fullDoc // {
        runner_up = fullDoc.runner_up // { io_heavy = [ "i098-crewship" "i098-stargazing" ]; };
      }) { ci = fullCi; }).config;
      instances = [ "i098-crewship" "i098-stargazing" ];
      ioHeavy = [ "i098-crewship" "i098-stargazing" ];
    }
    {
      sys = reducedSys;
      instances = [ "i098-crewship" ];
      ioHeavy = [ ];
    }
    {
      sys = (evalSystem (reducedDoc // {
        runner_up = reducedDoc.runner_up // { io_heavy = [ "i098-crewship" ]; };
      }) { ci = fullCi; }).config;
      instances = [ "i098-crewship" ];
      ioHeavy = [ "i098-crewship" ];
    }
  ];

  checks = [
    {
      name = "valid-full-doc-assertions-pass";
      ok = (failedAssertions fullDoc baseFacts fullCi) == [ ];
    }
    {
      name = "all-17-invalid-configs-rejected-with-expected-message";
      ok = builtins.all (c:
        builtins.any (a: lib.hasInfix c.expect a.message) (failedAssertions c.doc c.facts c.ci)
      ) invalidCases;
    }
    {
      name = "makeSystemConfig-aborts-on-failed-assertion";
      ok = !(builtins.tryEval (builtins.deepSeq (evalSystem (builtins.head invalidCases).doc { }).config.assertions true)).success;
    }
    {
      name = "all-ci-services-use-encrypted-credentials-no-env-file";
      ok = builtins.all (n:
        (fullSys.systemd.services ? ${n})
        && hasEncryptedCreds fullSys.systemd.services.${n}
        && hasNoEnvFile fullSys.systemd.services.${n}
      ) credentialServiceNames;
    }
    {
      name = "all-ci-services-carry-full-fix8-sandbox";
      ok = builtins.all (n:
        (fullSys.systemd.services ? ${n})
        && hasFullSandbox fullSys.systemd.services.${n}
      ) sandboxedServiceNames;
    }
    {
      name = "all-ci-and-svc-users-unprivileged";
      ok = builtins.all userIsUnprivileged ciAndSvcUsers;
    }
    {
      name = "native-docker-config-preactivation-guard-and-extra-settings";
      ok = (fullSys.systemd.services ? docker)
        && (fullSys.system-manager.preActivationAssertions ? crewship-docker-root-guard)
        && builtins.all (sys:
          let
            file = sys.environment.etc."docker/daemon.json";
            verify = builtins.fromJSON (builtins.unsafeDiscardStringContext sys.environment.etc."crewship/verify.json".source.text);
          in !file.enable && !file.replaceExisting
            && verify.docker_config == toString file.source
            && verify.docker_data_root == (sys.crewship.vars.crewship_docker_data_root or "")
            && sys.systemd.services.docker.serviceConfig.ExecStart == "${pkgs.docker}/bin/dockerd --config-file ${file.source}"
        ) [ fullSys hostPathSys ]
        && dockerJson.init == true
        && dockerJson."live-restore" == true
        && dockerJson.default-cgroupns-mode == "private"
        && !(builtins.elem "docker" (fullSys.users.users.crew.extraGroups or [ ]));
    }
    {
      name = "host-path-vars-honored-for-docker-and-runner-up";
      ok = hostDockerJson."data-root" == "/sdb-disk/docker"
        && hostDockerJson.storage-driver == "overlay2"
        && hostRuJson.stateDir == "/sdb-disk/runner-up/i098-crewship"
        && lib.hasInfix "--allowed-image crewship-custom-ci:v1" hostPathSys.systemd.services.crewship-ci-docker-helper.serviceConfig.ExecStart;
    }
    {
      name = "native-runner-up-full-config-parity-helper-guard-gh-and-no-uv-delay";
      ok = (fullSys.systemd.slices ? runnerup)
        && (fullSys.systemd.services ? crewship-ci-docker-helper)
        && lib.hasInfix "--runner-up-bin " helperExec
        && lib.hasInfix ".runner-up-wrapped" helperExec
        && builtins.elem "d /var/cache/runner-up/ci-shared-cache 0750 root ci-docker -" fullSys.systemd.tmpfiles.rules
        && (fullSys.environment.etc ? "crewship/runner-up/known_hosts")
        && fullSys.systemd.slices.runnerup.sliceConfig.CPUWeight == 20
        && fullSys.systemd.slices.runnerup.sliceConfig.MemoryMax == "50%"
        && crewshipRuJson == expectedCrewshipRuJson
        && builtins.elem "ci-docker" fullSys.users.users.ci-i098-crewship.extraGroups
        && builtins.any (e: lib.hasPrefix "RUNNER_UP_DOCKER=" e && lib.hasInfix "crewship-ci-docker-client" e) fullSys.systemd.services.runner-up-i098-crewship.serviceConfig.Environment
        && builtins.any (e: e == "RUNNER_UP_DOCKER_SOCK=/run/crewship-ci-docker/helper.sock") fullSys.systemd.services.runner-up-i098-crewship.serviceConfig.Environment
        && !(builtins.any (e: lib.hasPrefix "DOCKER_HOST=" e) fullSys.systemd.services.runner-up-i098-crewship.serviceConfig.Environment)
        && builtins.any (e: lib.hasPrefix "PATH=" e && lib.hasInfix "gh-" e) fullSys.systemd.services.runner-up-i098-crewship.serviceConfig.Environment
        && !(builtins.any (e: lib.hasPrefix "UV_CONFIG_FILE=" e) fullSys.systemd.services.runner-up-i098-crewship.serviceConfig.Environment)
        && !(fullSys.environment.etc ? "crewship/ci-uv.toml")
        && !(fullSys.environment.etc ? "uv/uv.toml")
        && fullSys.systemd.services.runner-up-guard.serviceConfig.RuntimeDirectory == "runner-up-guard"
        && builtins.any (e: e == "RUNNER_UP_SYSTEMCTL_SCOPE=system") fullSys.systemd.services.runner-up-guard.serviceConfig.Environment
        && builtins.any (e: e == "RUNNER_UP_UNIT_PREFIX=runner-up-") fullSys.systemd.services.runner-up-guard.serviceConfig.Environment
        && builtins.any (c: lib.hasPrefix "ssh-key:" c) fullSys.systemd.services.runner-up-i098-crewship.serviceConfig.LoadCredentialEncrypted;
    }
    {
      name = "forgejo-secrets-check-socket-preactivation-and-push-cred";
      ok = (fullSys.systemd.services ? forgejo-check-secrets)
        && !(fullSys.systemd.services ? forgejo-init-secrets)
        && (fullSys.system-manager.preActivationAssertions ? crewship-forgejo-old-data)
        && (fullSys.systemd.services ? forgejo-reset-admin-password)
        && fullSys.systemd.services.forgejo-reset-admin-password.wantedBy == [ ]
        && fullSys.systemd.services.forgejo-reset-admin-password.restartIfChanged == false
        && fullSys.systemd.services.forgejo.serviceConfig.TimeoutStartSec == 900
        && builtins.any (c: lib.hasPrefix "github-push-token:" c) fullSys.systemd.services.forgejo.serviceConfig.LoadCredentialEncrypted
        && (fullSys.systemd.sockets ? forgejo-no-mistakes-token)
        && builtins.elem "system-manager.target" fullSys.systemd.sockets.forgejo-no-mistakes-token.wantedBy
        && (fullSys.systemd.services ? "forgejo-no-mistakes-token@")
        && !(lib.hasInfix "SECRET_KEY =" appIniText)
        && !(lib.hasInfix "INTERNAL_TOKEN =" appIniText)
        && !(lib.hasInfix "JWT_SECRET =" appIniText);
    }
    {
      name = "no-mistakes-dropin-routes-daemon-through-wrapper-and-socket";
      ok = lib.hasInfix "FORGEJO_TOKEN_SOCKET=/run/crewship-forgejo/no-mistakes-token.sock" dropInText
        && lib.hasInfix "ExecStart=\nExecStart=" dropInText
        && lib.hasInfix "crewship-no-mistakes-daemon" dropInText
        && !(lib.hasInfix "EnvironmentFile" dropInText)
        && !(lib.hasInfix "LoadCredentialEncrypted" dropInText);
    }
    {
      name = "repo-removal-drops-unit-config-and-ci-user";
      ok = (fullSys.systemd.services ? runner-up-i098-stargazing)
        && !(reducedSys.systemd.services ? runner-up-i098-stargazing)
        && !(reducedSys.environment.etc ? "crewship/runner-up/i098-stargazing.json")
        && !(reducedSys.users.users ? "ci-i098-stargazing")
        && (reducedSys.systemd.services ? runner-up-i098-crewship)
        && reducedSys.systemd.services.crewship-ci-docker-helper.serviceConfig.ExecStart == helperExec;
    }
    {
      name = "lockdown-opt-out-keeps-ci-under-main-user-helper-and-docker-group";
      ok = !(optOutSandboxedSys.users.users ? "ci-i098-crewship")
        && (optOutSandboxedSys.systemd.services ? runner-up-i098-crewship)
        && (optOutSandboxedSys.systemd.services ? crewship-ci-docker-helper)
        && optOutSandboxedSys.systemd.services.runner-up-i098-crewship.serviceConfig.User == "crew"
        && builtins.any (e: e == "RUNNER_UP_DOCKER_SOCK=/run/crewship-ci-docker/helper.sock") optOutSandboxedSys.systemd.services.runner-up-i098-crewship.serviceConfig.Environment
        && builtins.elem "ci-docker" (optOutSandboxedSys.users.users.crew.extraGroups or [ ])
        && builtins.elem "docker" (optOutSandboxedSys.users.users.crew.extraGroups or [ ])
        && optOutSandboxedRuJson.stateDir == "/var/lib/runner-up/i098-crewship"
        && !(optOutUnsandboxedSys.users.users ? "svc-forgejo")
        && (optOutUnsandboxedSys.systemd.services ? forgejo)
        && (optOutUnsandboxedSys.systemd.services ? crewship-ci-docker-helper)
        && builtins.any (e: e == "RUNNER_UP_DOCKER_SOCK=/run/crewship-ci-docker/helper.sock") optOutUnsandboxedSys.systemd.services.runner-up-i098-crewship.serviceConfig.Environment
        && builtins.elem "ci-docker" (optOutUnsandboxedSys.users.users.crew.extraGroups or [ ]);
    }
    {
      name = "tmpfiles-parents-below-a-service-account-folder-have-rules";
      ok = builtins.all tmpfilesParentsRuled [ fullSys optOutSandboxedSys optOutUnsandboxedSys ];
    }
    {
      name = "state-directories-closed-to-other-accounts";
      ok = builtins.all stateDirsClosedToOthers [ fullSys optOutSandboxedSys optOutUnsandboxedSys ];
    }
    {
      name = "sandboxed-runner-up-agents-keep-state-in-writable-folders";
      ok = builtins.all (sys: coordinators sys != [ ] && builtins.all agentStateWritable (coordinators sys))
        [ fullSys optOutSandboxedSys optOutUnsandboxedSys ];
    }
    {
      name = "runner-up-switch-skips-image-work-and-preserves-boot-order";
      ok = runnerSwitchSafe fullSys false && runnerSwitchSafe dindSys true;
    }
    {
      name = "runner-up-guard-environment-assignments-quoted";
      ok = builtins.all guardEnvValid guardCases;
    }
  ];

  failures = builtins.filter (c: !c.ok) checks;
in
{
  ci-forgejo-check-secrets = forgejoCheckSecretsCheck;
  ci-forgejo-secrets = forgejoSecretsCheck;
  ci-home-legacy-units = homeStopCheck;
  ci-invariants =
    if failures != [ ] then
      throw "CI Nix invariant checks failed: ${lib.concatStringsSep ", " (map (f: f.name) failures)}"
    else
      pkgs.runCommand "crewship-ci-invariants" { } ''
        ${fullSys.systemd.services.docker.serviceConfig.ExecStart} --validate
        validate() {
          ${hostPathSys.systemd.services.docker.serviceConfig.ExecStart} --validate "$@"
        }
        validate
        for setting in data-root=/sdb-disk/docker storage-driver=overlay2; do
          if validate "--$setting" >error 2>&1; then
            echo "dockerd accepted duplicate --$setting" >&2
            exit 1
          fi
          grep -F "''${setting%%=*}: (from flag:" error
        done
        printf '%s\n' ${lib.escapeShellArgs (map (c: "PASS ${c.name}") checks)} > $out
      '';
}
