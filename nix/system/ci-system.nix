# Native Nix system-manager module for the CI area:
# - Docker engine from Nix (modeled on crewship-fleet/hosts/spare/system.nix)
# - runner-up slice, per-repository ci-* JIT coordinators (SCR-581 fix 3), and maintenance timers
# - Forgejo under svc-forgejo (SCR-581 fix 8) with one-time encrypted-credential setup units
# - Cloudflare container runner dispatcher under svc-cf-runner with encrypted credentials
# - Every service key arrives exclusively via LoadCredentialEncrypted (SCR-581 fix 1, SCR-469)
{ lib, config, pkgs, cs, ... }:
let
  inherit (cs) doc on repo lockdown;
  ciCfg = config.crewship.ci;
  ciLib = import ./ci-lib.nix { inherit lib; };
  ru = ciLib.mkRunnerUp {
    inherit doc lockdown;
    facts = config.crewship.facts;
  };
  credDir = lockdown.encryptedCredentialsDir;

  dockerEnabled = on "docker";
  forgejoEnabled = on "forgejo";
  cfEnabled = doc ? cloudflare_runner;
  anyCi = dockerEnabled || ru.enabled || forgejoEnabled || cfEnabled;

  # Pinned packages from nix/pkgs/.
  caBundle = pkgs.callPackage ../pkgs/ca-bundle.nix { };
  callCrewPkg = lib.callPackageWith (pkgs // { "ca-bundle" = caBundle; callPackage = callCrewPkg; });
  runnerUpPkg = callCrewPkg ../pkgs/runner-up.nix { };
  forgejoPkg = callCrewPkg ../pkgs/forgejo.nix { };

  # --- Docker ---------------------------------------------------------------
  dockerDataRoot = if doc.data_dir != "" then "${doc.data_dir}/docker" else "/var/lib/docker";
  dockerDaemonJson = builtins.toJSON (
    {
      init = doc.docker.init or true;
      "live-restore" = doc.docker.live_restore or true;
    }
    // lib.optionalAttrs (doc.data_dir != "") { "data-root" = dockerDataRoot; }
  ) + "\n";

  dockerPreStart = pkgs.writeShellScript "crewship-docker-prestart" ''
    set -eu
    desired="${dockerDataRoot}"
    if [ -S /var/run/docker.sock ] && command -v docker >/dev/null 2>&1; then
      current="$(docker info --format '{{.DockerRootDir}}' 2>/dev/null || true)"
      if [ -n "$current" ] && [ "$current" != "$desired" ]; then
        running="$(docker ps -q 2>/dev/null || true)"
        if [ -n "$running" ]; then
          echo "crewship-docker: refusing to switch data-root ($current -> $desired) while containers are running" >&2
          exit 1
        fi
      fi
    fi
  '';

  # --- runner-up ------------------------------------------------------------
  runnerUpShimDir = pkgs.runCommand "crewship-runner-up-shims" { } ''
    mkdir -p $out
    install -m 0755 ${repo}/blueprint/maintenance/runner-up-docker $out/docker
    ${lib.optionalString ru.hasDind ''
      printf '%s\n' ${lib.escapeShellArg ru.dindImage} > $out/dind-image
    ''}
  '';
  runnerUpMaintain = "${repo}/blueprint/maintenance/runner-up-maintain";
  runnerUpBuildGateBin = "${repo}/blueprint/maintenance/build-gate";
  runnerUpDockerfile = "${repo}/blueprint/containers/ci-runner.Dockerfile";
  runnerUpDindDockerfile = "${repo}/blueprint/containers/runner-up-dind.Dockerfile";
  runnerUpPath = "${runnerUpShimDir}:${runnerUpPkg}/bin:${pkgs.docker}/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin";

  # Per-repository ci-* users, configs, and coordinator services (SCR-581 fix 3 & 8).
  ciUsers = lib.optionalAttrs (ru.enabled && lockdown.ciJitRunners) (
    lib.listToAttrs (map (inst: lib.nameValuePair "ci-${inst}" {
      isSystemUser = true;
      group = "ci-${inst}";
      home = "/var/lib/ci-${inst}";
      createHome = true;
      shell = "/usr/sbin/nologin";
    }) ru.instances)
  );
  ciGroups = lib.optionalAttrs (ru.enabled && lockdown.ciJitRunners) (
    lib.listToAttrs (map (inst: lib.nameValuePair "ci-${inst}" { }) ru.instances)
  );
  runnerUpConfigs = lib.optionalAttrs (ru.enabled && lockdown.ciJitRunners) (
    lib.listToAttrs (map (pair: lib.nameValuePair "crewship/runner-up/${pair.snd}.json" {
      text = builtins.toJSON (ru.mkRepoConfig pair.fst pair.snd) + "\n";
      mode = "0644";
    }) ru.repoPairs)
  );
  runnerUpServices = lib.optionalAttrs (ru.enabled && lockdown.ciJitRunners) (
    lib.listToAttrs (map (pair:
      let
        inst = pair.snd;
        cfgPath = "/etc/crewship/runner-up/${inst}.json";
        baseSvc = {
          Slice = ru.slice;
          Environment = [
            "PATH=${runnerUpPath}"
            "RUNNER_UP_SLICE=${ru.slice}"
            "RUNNER_UP_SHARED_CACHE=${ru.sharedCache}"
            "RUNNER_UP_CACHE_MAX_GB=${toString ru.cacheMaxGb}"
            "RUNNER_UP_JOB_CPUS=${toString ru.jobCpus}"
            "RUNNER_UP_IMAGE=${ru.image}"
            "RUNNER_UP_DOCKERFILE=${runnerUpDockerfile}"
          ]
          ++ lib.optionals ru.buildGate [ "RUNNER_UP_BUILD_GATE=${runnerUpBuildGateBin}" ]
          ++ lib.optionals ru.hasDind [
            "RUNNER_UP_GUARD_PATH=${ru.guardPath}"
            "RUNNER_UP_DIND_DOCKERFILE=${runnerUpDindDockerfile}"
          ];
          LoadCredentialEncrypted = [ "github-jit-token:${credDir}/runner-up-${inst}.cred" ];
          ExecStartPre = "${runnerUpMaintain} start ${cfgPath}";
          ExecStart = "${runnerUpPkg}/bin/runner-up serve --config ${cfgPath}";
          TimeoutStartSec = ru.imageTimeout;
          Restart = "on-failure";
          RestartSec = 10;
          KillMode = "process";
          Nice = ru.nice;
          IOSchedulingClass = "best-effort";
          IOSchedulingPriority = 7;
        };
      in
      lib.nameValuePair "runner-up-${inst}" {
        description = "runner-up JIT coordinator for ${inst} (Crewship managed, Nix)";
        wantedBy = [ "system-manager.target" ];
        after = [ "network-online.target" "docker.service" "runner-up-image-boot.service" ];
        wants = [ "network-online.target" "runner-up-image-boot.service" ];
        serviceConfig =
          if lockdown.serviceSandbox then
            ciLib.sandboxBlock {
              user = "ci-${inst}";
              stateDir = "runner-up/${inst}";
              readWritePaths = [ ru.sharedCache ];
              extraServiceConfig = baseSvc;
            }
          else
            baseSvc // { User = "ci-${inst}"; Group = "ci-${inst}"; StateDirectory = "runner-up/${inst}"; };
      }
    ) ru.repoPairs)
  );

  # --- Forgejo --------------------------------------------------------------
  forgejoUser = if lockdown.serviceSandbox then "svc-forgejo" else doc.user;
  forgejoWork = if lockdown.serviceSandbox then "/var/lib/forgejo" else "${doc.home}/.local/share/forgejo";
  forgejoDumpDir = if doc.data_dir != "" then "${doc.data_dir}/forgejo-dumps" else "${forgejoWork}/dumps";
  forgejoPort = ciCfg.forgejoPort;
  forgejoRootUrl = ciCfg.forgejoRootUrl;
  forgejoAdmin = doc.user;
  forgejoCreds = [
    "secret-key:${credDir}/forgejo-secret-key.cred"
    "internal-token:${credDir}/forgejo-internal-token.cred"
    "jwt-secret:${credDir}/forgejo-jwt-secret.cred"
  ];

  # app.ini holds zero secrets; the wrapper passes file:$CREDENTIALS_DIRECTORY/* URIs at runtime.
  forgejoAppIni = ''
    # Managed by Crewship (Nix). Secrets arrive via systemd LoadCredentialEncrypted.
    APP_NAME = Forgejo
    RUN_USER = ${forgejoUser}
    RUN_MODE = prod
    WORK_PATH = ${forgejoWork}

    [server]
    PROTOCOL = http
    HTTP_ADDR = 127.0.0.1
    HTTP_PORT = ${toString forgejoPort}
    ROOT_URL = ${forgejoRootUrl}
    DISABLE_SSH = true
    START_SSH_SERVER = false
    OFFLINE_MODE = true
    LFS_START_SERVER = false

    [database]
    DB_TYPE = sqlite3
    PATH = ${forgejoWork}/data/forgejo.db
    SQLITE_JOURNAL_MODE = WAL

    [security]
    INSTALL_LOCK = true

    [service]
    DISABLE_REGISTRATION = true
    REQUIRE_SIGNIN_VIEW = true
    DEFAULT_KEEP_EMAIL_PRIVATE = true

    [repository]
    DEFAULT_PRIVATE = private

    [actions]
    ENABLED = false

    [mirror]
    ENABLED = false

    [cron.update_checker]
    ENABLED = false

    [log]
    MODE = console
    LEVEL = Info
  '';

  forgejoWrapper = pkgs.writeShellScript "crewship-forgejo" ''
    set -eu
    : "''${CREDENTIALS_DIRECTORY:?systemd CREDENTIALS_DIRECTORY is required}"
    export FORGEJO__security__SECRET_KEY_URI="file:''${CREDENTIALS_DIRECTORY}/secret-key"
    export FORGEJO__security__INTERNAL_TOKEN_URI="file:''${CREDENTIALS_DIRECTORY}/internal-token"
    export FORGEJO__oauth2__JWT_SECRET_URI="file:''${CREDENTIALS_DIRECTORY}/jwt-secret"
    exec ${forgejoPkg}/bin/forgejo --config /etc/crewship/forgejo/app.ini --work-path ${lib.escapeShellArg forgejoWork} "$@"
  '';

  forgejoInitSecretsScript = pkgs.writeShellScript "crewship-forgejo-init-secrets" ''
    set -eu
    umask 077
    install -d -m 0700 ${lib.escapeShellArg credDir}
    gen_cred() {
      kind="$1"
      name="$2"
      dest="${credDir}/forgejo-$name.cred"
      if [ -f "$dest" ]; then
        return 0
      fi
      ${forgejoPkg}/bin/forgejo generate secret "$kind" \
        | systemd-creds encrypt --with-key=auto --name="$name" - "$dest.new"
      mv -f "$dest.new" "$dest"
      chmod 0600 "$dest"
    }
    gen_cred SECRET_KEY secret-key
    gen_cred INTERNAL_TOKEN internal-token
    gen_cred JWT_SECRET jwt-secret
  '';

  forgejoInitAdminScript = pkgs.writeShellScript "crewship-forgejo-init-admin" ''
    set -eu
    umask 077
    # Wait for Forgejo HTTP healthz before running admin CLI.
    ready=0
    for _ in $(seq 1 30); do
      if ${pkgs.curl}/bin/curl -fsS "http://127.0.0.1:${toString forgejoPort}/api/healthz" >/dev/null 2>&1; then
        ready=1
        break
      fi
      sleep 2
    done
    [ "$ready" = 1 ] || { echo "forgejo did not answer /api/healthz" >&2; exit 1; }

    # Install the global GitHub push post-receive hook.
    hook_dir="${forgejoWork}/data/home/hooks/post-receive.d"
    install -d -m 0755 "$hook_dir"
    cat > "$hook_dir/crewship-github-push.new" <<'HOOK'
    #!/bin/sh
    # Managed by Crewship (Nix).
    exec ${repo}/blueprint/maintenance/forgejo-github-push hook
    HOOK
    chmod 0755 "$hook_dir/crewship-github-push.new"
    mv -f "$hook_dir/crewship-github-push.new" "$hook_dir/crewship-github-push"

    admins="$(${forgejoWrapper} admin user list --admin)"
    cred_path="${credDir}/forgejo-admin-password.cred"
    if printf '%s\n' "$admins" | grep -Eq '^[0-9]+[[:space:]]+${forgejoAdmin}[[:space:]]'; then
      if [ ! -f "$cred_path" ]; then
        echo "The Forgejo admin account ${forgejoAdmin} exists, but $cred_path does not." >&2
        exit 1
      fi
      exit 0
    fi

    # Encrypt the generated password directly into credstore without leaving plaintext on disk.
    ${forgejoWrapper} admin user create --admin --username ${lib.escapeShellArg forgejoAdmin} \
      --email ${lib.escapeShellArg "${forgejoAdmin}@localhost"} \
      --random-password --random-password-length 32 --must-change-password=false \
      | sed -n "s/^generated random password is '\(.*\)'$/\1/p" \
      | systemd-creds encrypt --with-key=auto --name=forgejo-admin-password - "$cred_path.new"
    test -s "$cred_path.new"
    mv -f "$cred_path.new" "$cred_path"
    chmod 0600 "$cred_path"
  '';

  forgejoInitTokenScript = pkgs.writeShellScript "crewship-forgejo-init-no-mistakes-token" ''
    set -eu
    umask 077
    cred_path="${credDir}/forgejo-no-mistakes-token.cred"
    if [ -f "$cred_path" ]; then
      exit 0
    fi
    ${forgejoWrapper} admin user generate-access-token --raw \
      --username ${lib.escapeShellArg forgejoAdmin} \
      --token-name crewship-no-mistakes \
      --scopes write:repository,write:issue,read:user,read:organization \
      | systemd-creds encrypt --with-key=auto --name=forgejo-no-mistakes-token - "$cred_path.new"
    test -s "$cred_path.new"
    mv -f "$cred_path.new" "$cred_path"
    chmod 0600 "$cred_path"
  '';

  forgejoDumpScript = pkgs.writeShellScript "crewship-forgejo-dump" ''
    set -eu
    umask 077
    cd ${lib.escapeShellArg forgejoDumpDir}
    t="$(date -u +%Y%m%dT%H%M%SZ)"
    trap 'rm -rf "forgejo-dump-$t.tmp"' EXIT
    rm -rf forgejo-dump-*.tmp
    mkdir "forgejo-dump-$t.tmp"
    ${forgejoWrapper} dump --quiet --type tar.zst --tempdir "forgejo-dump-$t.tmp" \
      --file "forgejo-dump-$t.tmp/dump.tar.zst"
    mv "forgejo-dump-$t.tmp/dump.tar.zst" "forgejo-dump-$t.tar.zst"
    ls -1t forgejo-dump-*.tar.zst | tail -n +${toString (ciCfg.forgejoDumpKeep + 1)} | xargs -r rm -f --
  '';

  forgejoTailscaleServeScript = pkgs.writeShellScript "crewship-forgejo-tailscale-serve" ''
    set -eu
    if ! command -v tailscale >/dev/null 2>&1; then
      exit 0
    fi
    status="$(tailscale status --json 2>/dev/null || true)"
    [ -n "$status" ] || exit 0
    host="$(printf '%s' "$status" | ${pkgs.jq}/bin/jq -r 'if .BackendState == "Running" and ((.CertDomains // []) | length > 0) then (.Self.DNSName | sub("\\.$"; "")) else "" end')"
    [ -n "$host" ] || exit 0
    served="$(tailscale serve status --json 2>/dev/null | ${pkgs.jq}/bin/jq -c --arg k "$host:${toString forgejoPort}" '.Web[$k].Handlers // {}')"
    expected='{"/":{"Proxy":"http://127.0.0.1:${toString forgejoPort}"}}'
    if [ "$served" = "$expected" ]; then
      exit 0
    fi
    if [ "$served" != "{}" ]; then
      echo "tailscale serve already uses HTTPS port ${toString forgejoPort} for something else" >&2
      exit 1
    fi
    timeout 60 tailscale serve --bg "--https=${toString forgejoPort}" "http://127.0.0.1:${toString forgejoPort}"
  '';

  # --- Cloudflare container runner ------------------------------------------
  cf = doc.cloudflare_runner or { };
  cfUser = if lockdown.serviceSandbox then "svc-cf-runner" else doc.user;
  cfStateDir = if lockdown.serviceSandbox then "/var/lib/cf-runner" else "${doc.home}/.local/state/cf-runner";
  cfSourceDir = "${repo}/blueprint/containers/cf-runner";
  cfConfigJson = builtins.toJSON {
    repos = cf.repos or [ ];
    # Plaintext credentials_file is never used in Nix; secrets arrive via LoadCredentialEncrypted.
    credentials_file = null;
    max_instances = cf.max_instances or 4;
    poll_seconds = cf.poll_seconds or 60;
    state_dir = cfStateDir;
    source_dir = cfSourceDir;
  } + "\n";

  cfInitTokenScript = pkgs.writeShellScript "crewship-cf-runner-init-token" ''
    set -eu
    umask 077
    install -d -m 0700 ${lib.escapeShellArg credDir}
    dest="${credDir}/cf-runner-dispatch-token.cred"
    if [ -f "$dest" ]; then
      exit 0
    fi
    head -c 32 /dev/urandom | base64 | tr -d '/+=\n' \
      | systemd-creds encrypt --with-key=auto --name=dispatch-token - "$dest.new"
    mv -f "$dest.new" "$dest"
    chmod 0600 "$dest"
  '';
in
{
  users.groups =
    lib.optionalAttrs dockerEnabled { docker = { }; }
    // ciGroups
    // lib.optionalAttrs (forgejoEnabled && lockdown.serviceSandbox) { "svc-forgejo" = { }; }
    // lib.optionalAttrs (cfEnabled && lockdown.serviceSandbox) { "svc-cf-runner" = { }; };

  users.users =
    lib.optionalAttrs dockerEnabled (
      lib.genAttrs ciCfg.dockerGroupUsers (_: { extraGroups = [ "docker" ]; })
    )
    // ciUsers
    // lib.optionalAttrs (forgejoEnabled && lockdown.serviceSandbox) {
      "svc-forgejo" = {
        isSystemUser = true;
        group = "svc-forgejo";
        home = forgejoWork;
        createHome = true;
        shell = "/usr/sbin/nologin";
      };
    }
    // lib.optionalAttrs (cfEnabled && lockdown.serviceSandbox) {
      "svc-cf-runner" = {
        isSystemUser = true;
        group = "svc-cf-runner";
        home = cfStateDir;
        createHome = true;
        shell = "/usr/sbin/nologin";
      };
    };

  environment.systemPackages =
    lib.optionals dockerEnabled [ pkgs.docker pkgs.docker-compose ]
    ++ lib.optionals ru.enabled [ runnerUpPkg ]
    ++ lib.optionals forgejoEnabled [ forgejoPkg ];

  environment.etc =
    lib.optionalAttrs dockerEnabled {
      "docker/daemon.json" = {
        text = dockerDaemonJson;
        mode = "0644";
      };
    }
    // runnerUpConfigs
    // lib.optionalAttrs forgejoEnabled {
      "crewship/forgejo/app.ini" = {
        text = forgejoAppIni;
        mode = "0644";
      };
    }
    // lib.optionalAttrs cfEnabled {
      "crewship/cf-runner/config.json" = {
        text = cfConfigJson;
        mode = "0644";
      };
    };

  systemd.tmpfiles.rules =
    lib.optionals anyCi [ "d ${credDir} 0700 root root -" ]
    ++ lib.optionals (ru.enabled && ru.buildGate) [ "d /tmp/build-gate 1777 root root -" ]
    ++ lib.optionals (ru.enabled && lockdown.ciJitRunners) [
      "d ${ru.sharedCache} 0755 root root -"
    ]
    ++ lib.optionals forgejoEnabled [
      "d ${forgejoWork} 0700 ${forgejoUser} ${forgejoUser} -"
      "d ${forgejoWork}/data/forgejo-repositories 0700 ${forgejoUser} ${forgejoUser} -"
      "d ${forgejoDumpDir} 0700 ${forgejoUser} ${forgejoUser} -"
    ];

  systemd.slices = lib.optionalAttrs ru.enabled {
    runnerup = {
      description = "runner-up CI jobs (Crewship managed)";
      sliceConfig = {
        CPUWeight = ru.cpuWeight;
        IOWeight = ru.ioWeight;
        MemoryMax = ru.memoryMax;
        CPUQuota = ru.cpuQuota;
      } // lib.optionalAttrs (ru.ioWriteDevice != "") {
        IOWriteBandwidthMax = "${ru.ioWriteDevice} ${toString ru.ioWriteMb}M";
        IOWriteIOPSMax = "${ru.ioWriteDevice} ${toString ru.ioWriteIops}";
      };
    };
  };

  systemd.services =
    lib.optionalAttrs dockerEnabled {
      docker = {
        description = "Docker engine (Crewship managed, Nix)";
        wantedBy = [ "system-manager.target" ];
        wants = [ "network-online.target" ];
        after = [ "network-online.target" ];
        path = [ pkgs.apparmor-parser pkgs.docker ];
        restartTriggers = [ config.environment.etc."docker/daemon.json".source ];
        serviceConfig = {
          ExecStartPre = "${dockerPreStart}";
          ExecStart = "${pkgs.docker}/bin/dockerd";
          Delegate = true;
          KillMode = "process";
          LimitNOFILE = "infinity";
          Restart = "on-failure";
        };
      };
    }
    // runnerUpServices
    // lib.optionalAttrs (ru.enabled && lockdown.ciJitRunners) {
      runner-up-image-boot = {
        description = "runner-up job image: build at boot when missing (Crewship managed, Nix)";
        wantedBy = [ "system-manager.target" ];
        after = [ "network-online.target" "docker.service" ];
        wants = [ "network-online.target" ];
        serviceConfig = {
          Type = "oneshot";
          Slice = ru.slice;
          Environment = [
            "PATH=${runnerUpPath}"
            "RUNNER_UP_SLICE=${ru.slice}"
            "RUNNER_UP_IMAGE=${ru.image}"
            "RUNNER_UP_DOCKERFILE=${runnerUpDockerfile}"
          ] ++ lib.optionals ru.hasDind [
            "RUNNER_UP_GUARD_PATH=${ru.guardPath}"
            "RUNNER_UP_DIND_DOCKERFILE=${runnerUpDindDockerfile}"
          ];
          ExecStart = "${runnerUpMaintain} image --ensure";
          TimeoutStartSec = ru.imageTimeout;
          Nice = 10;
          IOSchedulingClass = "idle";
        };
      };
      runner-up-image = {
        description = "runner-up job image: rebuild from official runner image (Crewship managed, Nix)";
        serviceConfig = {
          Type = "oneshot";
          Slice = ru.slice;
          Environment = [
            "PATH=${runnerUpPath}"
            "RUNNER_UP_SLICE=${ru.slice}"
            "RUNNER_UP_IMAGE=${ru.image}"
            "RUNNER_UP_DOCKERFILE=${runnerUpDockerfile}"
          ] ++ lib.optionals ru.hasDind [
            "RUNNER_UP_GUARD_PATH=${ru.guardPath}"
            "RUNNER_UP_DIND_DOCKERFILE=${runnerUpDindDockerfile}"
            "RUNNER_UP_REFRESH_BASE=1"
          ];
          ExecStart = "${runnerUpMaintain} image";
          TimeoutStartSec = ru.imageTimeout;
          Nice = 10;
          IOSchedulingClass = "idle";
        };
      };
      runner-up-clean = {
        description = "runner-up disk cleanup (Crewship managed, Nix)";
        serviceConfig = {
          Type = "oneshot";
          Slice = ru.slice;
          Environment = [
            "PATH=${runnerUpPath}"
            "RUNNER_UP_SLICE=${ru.slice}"
            "RUNNER_UP_DISK_MAX_GB=${toString ru.diskMaxGb}"
          ];
          ExecStart = "${runnerUpMaintain} clean";
          TimeoutStartSec = 900;
          Nice = 19;
          IOSchedulingClass = "idle";
        };
      };
      runner-up-guard = {
        description = "runner-up disk guard (Crewship managed, Nix)";
        serviceConfig = {
          Type = "oneshot";
          Slice = ru.slice;
          Environment = [
            "PATH=${runnerUpPath}"
            "RUNNER_UP_SLICE=${ru.slice}"
            "RUNNER_UP_GUARD_PATH=${ru.guardPath}"
            "RUNNER_UP_PAUSE_PCT=${toString ru.pausePct}"
            "RUNNER_UP_RESUME_PCT=${toString ru.resumePct}"
            "RUNNER_UP_JOB_GB=${toString ru.jobGb}"
            "RUNNER_UP_INSTANCES=${lib.concatStringsSep " " ru.instances}"
            "RUNNER_UP_IO_HEAVY=${lib.concatStringsSep " " ru.ioHeavy}"
          ];
          ExecStart = "${runnerUpMaintain} guard";
          TimeoutStartSec = 60;
          Nice = 19;
          IOSchedulingClass = "idle";
        };
      };
    }
    // lib.optionalAttrs forgejoEnabled ({
      forgejo-init-secrets = {
        description = "Generate Forgejo internal secrets once as encrypted credentials (Crewship managed, Nix)";
        wantedBy = [ "system-manager.target" ];
        before = [ "forgejo.service" ];
        serviceConfig = {
          Type = "oneshot";
          RemainAfterExit = true;
          UMask = "0077";
          ExecStart = "${forgejoInitSecretsScript}";
        };
      };
      forgejo = {
        description = "Forgejo git forge on 127.0.0.1:${toString forgejoPort} (Crewship managed, Nix)";
        wantedBy = [ "system-manager.target" ];
        after = [ "network-online.target" "forgejo-init-secrets.service" ];
        wants = [ "forgejo-init-secrets.service" ];
        restartTriggers = [ config.environment.etc."crewship/forgejo/app.ini".source ];
        serviceConfig =
          let
            baseSvc = {
              Type = "simple";
              Environment = [ "PATH=${forgejoPkg}/bin:${pkgs.git}/bin:/usr/local/bin:/usr/bin:/bin" ];
              LoadCredentialEncrypted = forgejoCreds;
              ExecStart = "${forgejoWrapper} web";
              Restart = "always";
              RestartSec = 5;
            };
          in
          if lockdown.serviceSandbox then
            ciLib.sandboxBlock {
              user = forgejoUser;
              stateDir = "forgejo";
              readWritePaths = [ forgejoWork ];
              extraServiceConfig = baseSvc;
            }
          else
            baseSvc // { User = forgejoUser; Group = forgejoUser; };
      };
      forgejo-init-admin = {
        description = "Create Forgejo admin account and push hook once (Crewship managed, Nix)";
        wantedBy = [ "system-manager.target" ];
        after = [ "forgejo.service" ];
        requires = [ "forgejo.service" ];
        serviceConfig = {
          Type = "oneshot";
          RemainAfterExit = true;
          UMask = "0077";
          LoadCredentialEncrypted = forgejoCreds;
          ExecStart = "${forgejoInitAdminScript}";
        };
      };
      forgejo-dump = {
        description = "Forgejo nightly dump (Crewship managed, Nix)";
        serviceConfig =
          let
            baseSvc = {
              Type = "oneshot";
              WorkingDirectory = forgejoDumpDir;
              UMask = "0077";
              LoadCredentialEncrypted = forgejoCreds;
              ExecStart = "${forgejoDumpScript}";
            };
          in
          if lockdown.serviceSandbox then
            ciLib.sandboxBlock {
              user = forgejoUser;
              readWritePaths = [ forgejoDumpDir forgejoWork ];
              extraServiceConfig = baseSvc;
            }
          else
            baseSvc // { User = forgejoUser; Group = forgejoUser; };
      };
    }
    // lib.optionalAttrs (on "agents") {
      forgejo-init-no-mistakes-token = {
        description = "Create Forgejo no-mistakes token once as encrypted credential (Crewship managed, Nix)";
        wantedBy = [ "system-manager.target" ];
        after = [ "forgejo-init-admin.service" ];
        requires = [ "forgejo-init-admin.service" ];
        unitConfig.ConditionPathExists = "!${credDir}/forgejo-no-mistakes-token.cred";
        serviceConfig = {
          Type = "oneshot";
          RemainAfterExit = true;
          UMask = "0077";
          LoadCredentialEncrypted = forgejoCreds;
          ExecStart = "${forgejoInitTokenScript}";
        };
      };
    }
    // lib.optionalAttrs (on "tailscale" && ciCfg.forgejoTailscaleServe) {
      forgejo-tailscale-serve = {
        description = "Publish Forgejo on the tailnet via tailscale serve (Crewship managed, Nix)";
        wantedBy = [ "system-manager.target" ];
        after = [ "forgejo.service" "tailscaled.service" ];
        serviceConfig = {
          Type = "oneshot";
          RemainAfterExit = true;
          ExecStart = "${forgejoTailscaleServeScript}";
        };
      };
    })
    // lib.optionalAttrs cfEnabled {
      cf-runner-init-token = {
        description = "Generate Cloudflare runner dispatch token once as encrypted credential (Crewship managed, Nix)";
        wantedBy = [ "system-manager.target" ];
        before = [ "cf-runner-dispatch.service" ];
        unitConfig.ConditionPathExists = "!${credDir}/cf-runner-dispatch-token.cred";
        serviceConfig = {
          Type = "oneshot";
          RemainAfterExit = true;
          UMask = "0077";
          ExecStart = "${cfInitTokenScript}";
        };
      };
      cf-runner-dispatch = {
        description = "Cloudflare container runner dispatcher (Crewship managed, Nix)";
        wantedBy = [ "system-manager.target" ];
        after = [ "network-online.target" "cf-runner-init-token.service" ];
        wants = [ "network-online.target" "cf-runner-init-token.service" ];
        serviceConfig =
          let
            baseSvc = {
              Environment = [
                "CF_RUNNER_CONFIG=/etc/crewship/cf-runner/config.json"
                "PATH=${pkgs.python3}/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
              ];
              LoadCredentialEncrypted = [
                "dispatch-token:${credDir}/cf-runner-dispatch-token.cred"
                "github-token:${credDir}/cf-runner-github-token.cred"
              ];
              ExecStart = "${pkgs.python3}/bin/python3 ${repo}/blueprint/maintenance/cf-runner.py dispatch";
              Restart = "on-failure";
              RestartSec = 10;
              Nice = 10;
            };
          in
          if lockdown.serviceSandbox then
            ciLib.sandboxBlock {
              user = cfUser;
              stateDir = "cf-runner";
              readWritePaths = [ cfStateDir ];
              extraServiceConfig = baseSvc;
            }
          else
            baseSvc // { User = cfUser; Group = cfUser; };
      };
    };

  systemd.timers =
    lib.optionalAttrs (ru.enabled && lockdown.ciJitRunners) {
      runner-up-clean = {
        description = "runner-up disk cleanup every hour (Crewship managed, Nix)";
        wantedBy = [ "timers.target" ];
        timerConfig = { OnBootSec = "15min"; OnUnitActiveSec = "1h"; };
      };
      runner-up-guard = {
        description = "runner-up disk guard every 2 minutes (Crewship managed, Nix)";
        wantedBy = [ "timers.target" ];
        timerConfig = { OnBootSec = "2min"; OnUnitActiveSec = "2min"; };
      };
      runner-up-image = {
        description = "runner-up job image every hour (Crewship managed, Nix)";
        wantedBy = [ "timers.target" ];
        timerConfig = { OnBootSec = "5min"; OnUnitActiveSec = "1h"; };
      };
    }
    // lib.optionalAttrs forgejoEnabled {
      forgejo-dump = {
        description = "Forgejo nightly dump (Crewship managed, Nix)";
        wantedBy = [ "timers.target" ];
        timerConfig = {
          OnCalendar = "*-*-* 03:30:00";
          RandomizedDelaySec = "30min";
          Persistent = true;
        };
      };
    };
}
