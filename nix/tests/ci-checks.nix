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
          facts = { processor_vcpus = 8; memtotal_mb = 16384; distribution_release = "noble"; };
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
          facts = { processor_vcpus = 8; memtotal_mb = 16384; distribution_release = "noble"; };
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
    cloudflare_runner = {
      repos = [
        { repo = "i098/crewship"; label = "cf-crewship"; }
        {
          repo = "i098/kvz-demo";
          label = "cf-kvz";
          kvz = {
            ssh = "kvz-host";
            node = [ "n1" ];
            namespace = "ci";
            image = "ghcr.io/i098/kvz-runner:latest";
            cpu = "2";
            memory = "4Gi";
            max = 1;
            cpu_pct = 80;
            mem_pct = 80;
          };
        }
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
    cfRunnerKvzSshCred = "/etc/credstore.encrypted/cf-runner-kvz-ssh.cred";
    cfRunnerKvzKnownHosts = "kvz-host ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIExampleKeyForKvzHost\n";
  };

  fullSys = (evalSystem fullDoc { ci = fullCi; }).config;
  fullHome = (evalHome fullDoc { ci = fullCi; }).config;

  # Host-path override check: crewship.vars.crewship_docker_data_root and crewship_runner_up_state_dir,
  # plus a custom local-place image set through runnerUpOverrides.
  hostPathSys = (evalSystem fullDoc {
    ci = fullCi // {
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
    "cf-runner-deploy"
    "cf-runner-dispatch"
  ];

  credentialServiceNames = [
    "runner-up-i098-crewship"
    "runner-up-i098-stargazing"
    "forgejo"
    "forgejo-no-mistakes-token@"
    "cf-runner-deploy"
    "cf-runner-dispatch"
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

  ciAndSvcUsers = [ "ci-i098-crewship" "ci-i098-stargazing" "svc-forgejo" "svc-cf-runner" ];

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

  baseFacts = { processor_vcpus = 8; memtotal_mb = 16384; distribution = "Ubuntu"; distribution_version = "24.04"; };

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
    { name = "cf-empty-repos"; expect = "cloudflare_runner.repos must not be empty"; doc = { cloudflare_runner.repos = [ ]; }; facts = baseFacts; ci = { }; }
    { name = "cf-dup-repo"; expect = "names a repository twice"; doc = { cloudflare_runner.repos = [ { repo = "a/b"; label = "l1"; } { repo = "A/B"; label = "l2"; } ]; }; facts = baseFacts; ci = { }; }
    { name = "cf-reserved-label"; expect = "give a label of its own"; doc = { cloudflare_runner.repos = [ { repo = "a/b"; label = "linux"; } ]; }; facts = baseFacts; ci = { }; }
    { name = "cf-hosted-label"; expect = "give a label of its own"; doc = { cloudflare_runner.repos = [ { repo = "a/b"; label = "ubuntu-24.04"; } ]; }; facts = baseFacts; ci = { }; }
    { name = "cf-traversal"; expect = "must not traverse"; doc = { cloudflare_runner = { credentials_file = "/tmp/../secret"; repos = [ { repo = "a/b"; label = "cf"; } ]; }; }; facts = baseFacts; ci = { }; }
    { name = "cf-bad-max-instances"; expect = "max_instances must be >= 1"; doc = { cloudflare_runner = { max_instances = 0; repos = [ { repo = "a/b"; label = "cf"; } ]; }; }; facts = baseFacts; ci = { }; }
    { name = "cf-bad-poll-seconds"; expect = "poll_seconds >= 5"; doc = { cloudflare_runner = { poll_seconds = 2; repos = [ { repo = "a/b"; label = "cf"; } ]; }; }; facts = baseFacts; ci = { }; }
    { name = "cf-kvz-missing-known-hosts"; expect = "requires crewship.ci.cfRunnerKvzKnownHosts"; doc = { cloudflare_runner.repos = [ { repo = "a/b"; label = "cf"; kvz = { ssh = "h"; node = [ "n1" ]; namespace = "ci"; image = "img"; }; } ]; }; facts = baseFacts; ci = { }; }
  ];

  # Fixed expected runner-up config for i098/crewship matching Ansible's runner-up.config.json.j2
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

  cfConfig = builtins.fromJSON (builtins.unsafeDiscardStringContext fullSys.environment.etc."crewship/cf-runner/config.json".text);
  dockerJson = builtins.fromJSON (builtins.unsafeDiscardStringContext fullSys.environment.etc."docker/daemon.json".text);
  hostDockerJson = builtins.fromJSON (builtins.unsafeDiscardStringContext hostPathSys.environment.etc."docker/daemon.json".text);
  crewshipRuJson = builtins.fromJSON (builtins.unsafeDiscardStringContext fullSys.environment.etc."crewship/runner-up/i098-crewship.json".text);
  hostRuJson = builtins.fromJSON (builtins.unsafeDiscardStringContext hostPathSys.environment.etc."crewship/runner-up/i098-crewship.json".text);
  optOutSandboxedRuJson = builtins.fromJSON (builtins.unsafeDiscardStringContext optOutSandboxedSys.environment.etc."crewship/runner-up/i098-crewship.json".text);

  helperExec = fullSys.systemd.services.crewship-ci-docker-helper.serviceConfig.ExecStart;
  kvzRepo = builtins.head (builtins.filter (r: r ? kvz) cfConfig.repos);

  cfDeploy = fullSys.systemd.services.cf-runner-deploy;
  cfBwrapLoader = fullSys.systemd.services.cf-runner-bwrap-apparmor;
  cfBwrapProfile = fullSys.environment.etc."crewship/cf-runner/bwrap.apparmor";
  # lib.hasInfix builds a regex, which may not hold store paths, so these compare as plain text.
  cfBwrapProfileText = builtins.unsafeDiscardStringContext cfBwrapProfile.text;
  cfDeployPath = lib.splitString ":" (builtins.unsafeDiscardStringContext
    (lib.removePrefix "PATH=" (lib.findFirst (e: lib.hasPrefix "PATH=" e) "PATH=" cfDeploy.serviceConfig.Environment)));
  # cf-runner.py runs the first bwrap on this PATH. Of its folders, only the bubblewrap package and the
  # host's own folders can hold one, and Ubuntu 24.04 has no profile for /usr/bin/bwrap.
  cfFirstBwrapDir = lib.findFirst
    (d: builtins.elem d [ "/usr/local/sbin" "/usr/local/bin" "/usr/sbin" "/usr/bin" "/sbin" "/bin" ]
      || builtins.match ".*-bubblewrap-[^/]*/bin" d != null)
    null cfDeployPath;
  cfUnprivBwrapBlock = lib.last (lib.splitString "profile crewship-nix-unpriv-bwrap " cfBwrapProfileText);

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

  checks = [
    {
      name = "valid-full-doc-assertions-pass";
      ok = (failedAssertions fullDoc baseFacts fullCi) == [ ];
    }
    {
      name = "all-25-invalid-configs-rejected-with-expected-message";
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
        && (fullSys.environment.etc."docker/daemon.json".replaceExisting == true)
        && dockerJson.init == true
        && dockerJson."live-restore" == true
        && dockerJson.default-cgroupns-mode == "private"
        && !(builtins.elem "docker" (fullSys.users.users.crew.extraGroups or [ ]));
    }
    {
      name = "host-path-vars-honored-for-docker-and-runner-up";
      ok = hostDockerJson."data-root" == "/sdb-disk/docker"
        && hostRuJson.stateDir == "/sdb-disk/runner-up/i098-crewship"
        && lib.hasInfix "--allowed-image crewship-custom-ci:v1" hostPathSys.systemd.services.crewship-ci-docker-helper.serviceConfig.ExecStart;
    }
    {
      name = "native-runner-up-full-config-parity-helper-guard-gh-and-no-uv-delay";
      ok = (fullSys.systemd.slices ? runnerup)
        && (fullSys.systemd.services ? crewship-ci-docker-helper)
        && lib.hasInfix "--runner-up-bin " helperExec
        && lib.hasInfix ".runner-up-wrapped" helperExec
        && lib.hasInfix "--cf-builder-user svc-cf-runner" helperExec
        && lib.hasInfix "--cf-source-dir " helperExec
        && lib.hasInfix "--allowed-image ghcr.io/i098/kvz-runner:latest" helperExec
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
      name = "cf-runner-deploy-retry75-bwrap-gh-proxy-kvz-ssh-and-no-plaintext-file";
      ok = (fullSys.systemd.services ? cf-runner-deploy)
        && !(fullSys.systemd.timers ? cf-runner-deploy)
        && (fullSys.systemd.services ? cf-runner-dispatch)
        && fullSys.systemd.services.cf-runner-deploy.serviceConfig.Type == "exec"
        && fullSys.systemd.services.cf-runner-deploy.serviceConfig.Restart == "no"
        && fullSys.systemd.services.cf-runner-deploy.serviceConfig.RestartForceExitStatus == 75
        && fullSys.systemd.services.cf-runner-deploy.serviceConfig.RestrictNamespaces == false
        && fullSys.systemd.services.cf-runner-deploy.serviceConfig.ProtectKernelTunables == false
        && builtins.elem "@mount" fullSys.systemd.services.cf-runner-deploy.serviceConfig.SystemCallFilter
        && builtins.any (e: lib.hasPrefix "CF_RUNNER_DOCKER_HELPER=" e && lib.hasInfix "cf-build-and-push" e) fullSys.systemd.services.cf-runner-deploy.serviceConfig.Environment
        && builtins.any (e: lib.hasPrefix "PATH=" e && lib.hasInfix "gh-" e) fullSys.systemd.services.cf-runner-dispatch.serviceConfig.Environment
        && builtins.any (c: lib.hasPrefix "kvz-ssh-key:" c) fullSys.systemd.services.cf-runner-dispatch.serviceConfig.LoadCredentialEncrypted
        && cfConfig.credentials_file == "/run/credentials/cf-runner-deploy.service/cloudflare-creds"
        && kvzRepo.kvz.ssh_key == "/run/credentials/cf-runner-dispatch.service/kvz-ssh-key"
        && kvzRepo.kvz.ssh_known_hosts == "/etc/crewship/cf-runner/known_hosts"
        && (fullSys.environment.etc ? "crewship/cf-runner/known_hosts");
    }
    {
      name = "cf-runner-deploy-bwrap-is-the-profiled-one-and-its-children-lose-capabilities";
      ok = cfFirstBwrapDir != null
        && builtins.match ".*-bubblewrap-[^/]*/bin" cfFirstBwrapDir != null
        && lib.hasInfix "profile crewship-nix-bwrap ${cfFirstBwrapDir}/bwrap " cfBwrapProfileText
        && lib.hasInfix "allow pix /** -> &crewship-nix-bwrap//&crewship-nix-unpriv-bwrap," cfBwrapProfileText
        && lib.hasInfix "audit deny capability," cfUnprivBwrapBlock
        && !(lib.hasInfix "allow capability" cfUnprivBwrapBlock)
        && !(lib.hasInfix "unconfined" cfBwrapProfileText)
        && (cfBwrapLoader.unitConfig.ConditionSecurity or null) == "apparmor"
        && builtins.elem "system-manager.target" cfBwrapLoader.wantedBy
        && lib.hasSuffix "/bin/apparmor_parser --replace ${cfBwrapProfile.source}" cfBwrapLoader.serviceConfig.ExecStart
        && builtins.elem "cf-runner-bwrap-apparmor.service" cfDeploy.after
        && builtins.elem "cf-runner-bwrap-apparmor.service" cfDeploy.wants;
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
        printf '%s\n' ${lib.escapeShellArgs (map (c: "PASS ${c.name}") checks)} > $out
      '';
}
