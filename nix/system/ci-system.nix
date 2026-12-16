# Native Nix system-manager module for the CI area:
# - Docker engine from Nix (modeled on crewship-fleet/hosts/spare/system.nix) + preActivation data-root guard
# - Small root-owned fixed-command Docker helper for CI runners (crewship-ci-docker-helper)
# - runner-up slice, per-repository ci-* JIT coordinators (SCR-581 fix 3), and timers
# - Forgejo under svc-forgejo (SCR-581 fix 8) with Secrets-backed encrypted keys, preActivation migration guard, and init units
# - Cloudflare container runner deploy + dispatcher under svc-cf-runner with encrypted credentials
# - Every service key arrives exclusively via LoadCredentialEncrypted (SCR-581 fix 1, SCR-469)
{ lib, config, pkgs, cs, ... }:
let
  inherit (cs) doc on repo lockdown;
  ciCfg = config.crewship.ci;
  ciLib = import ./ci-lib.nix { inherit lib; };
  ru = ciLib.mkRunnerUp {
    inherit doc lockdown;
    facts = config.crewship.facts;
    vars = config.crewship.vars;
    overrides = ciCfg.runnerUpOverrides;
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
  ghPkg = callCrewPkg ../pkgs/gh.nix { };

  # --- Docker ---------------------------------------------------------------
  dockerDataRoot =
    if (config.crewship.vars.crewship_docker_data_root or "") != "" then
      config.crewship.vars.crewship_docker_data_root
    else if doc.data_dir != "" then
      "${doc.data_dir}/docker"
    else
      "/var/lib/docker";
  dockerHasCustomRoot =
    (config.crewship.vars.crewship_docker_data_root or "") != "" || doc.data_dir != "";
  dockerDaemonJson = builtins.toJSON (
    ciCfg.dockerDaemonSettings
    // {
      init = doc.docker.init or true;
      "live-restore" = doc.docker.live_restore or true;
    }
    // lib.optionalAttrs dockerHasCustomRoot { "data-root" = dockerDataRoot; }
  ) + "\n";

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
  runnerUpDockerBin = "${pkgs.docker}/bin/docker";
  runnerUpPath = "${runnerUpShimDir}:${runnerUpPkg}/bin:${ghPkg}/bin:${pkgs.docker}/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin";
  buildGateDir = "/run/crewship-build-gate";
  ciDockerSockDir = "/run/crewship-ci-docker";
  ciDockerHelperSock = "${ciDockerSockDir}/helper.sock";
  # Reference the single helper script directly (not ${repo}) so unrelated repo releases never restart the helper.
  ciDockerHelperScript = ../../blueprint/maintenance/ci-docker-helper.py;
  ciDockerClientDir = pkgs.runCommand "crewship-ci-docker-client" { } ''
    mkdir -p $out
    cat > $out/docker <<'EOF'
#!/bin/sh
exec ${pkgs.python3}/bin/python3 ${ciDockerHelperScript} --client --socket ${ciDockerHelperSock} "$@"
EOF
    cat > $out/cf-build-and-push <<'EOF'
#!/bin/sh
case "''${1-}" in
  build) shift; exec ${pkgs.python3}/bin/python3 ${ciDockerHelperScript} --cf-build --socket ${ciDockerHelperSock} "$@" ;;
  push) shift; exec ${pkgs.python3}/bin/python3 ${ciDockerHelperScript} --cf-push --socket ${ciDockerHelperSock} "$@" ;;
  *) echo "usage: cf-build-and-push <build|push> ..." >&2; exit 2 ;;
esac
EOF
    chmod 0755 $out/docker $out/cf-build-and-push
  '';
  useDockerHelper = ru.enabled || (cfEnabled && dockerEnabled);

  runnerUpWrapper = pkgs.writeShellScript "crewship-runner-up-serve" ''
    set -euo pipefail
    : "''${CREDENTIALS_DIRECTORY:?systemd CREDENTIALS_DIRECTORY is required}"
    token_file="''${CREDENTIALS_DIRECTORY}/github-jit-token"
    if [ ! -s "$token_file" ]; then
      echo "runner-up: missing or empty github-jit-token credential in $CREDENTIALS_DIRECTORY" >&2
      exit 1
    fi
    GH_TOKEN="$(cat "$token_file")"
    export GH_TOKEN
    exec ${runnerUpPkg}/bin/runner-up serve --config "$1"
  '';

  dindStoragePreStart = lib.optionals (ru.hasDind && ru.ioWriteDevice != "") [
    "${repo}/blueprint/maintenance/runner-up-docker check-dind-storage ${ru.dataDir} ${ru.ioWriteDevice}"
  ];

  # Pre-computed per-repo configs so both etc and ssh-key detection see post-override machines.
  repoConfigs = lib.listToAttrs (map (pair:
    lib.nameValuePair pair.snd (ru.mkRepoConfig pair.fst pair.snd)
  ) ru.repoPairs);

  # Per-repository ci-* users when lockdown.ciJitRunners is true; otherwise coordinators run as doc.user.
  # ci-* users join only ci-docker (the root Docker helper socket), never docker, sudo, admin, or lxd.
  ciUsers = lib.optionalAttrs (ru.enabled && lockdown.ciJitRunners) (
    lib.listToAttrs (map (inst: lib.nameValuePair "ci-${inst}" {
      isSystemUser = true;
      group = "ci-${inst}";
      extraGroups = [ "ci-docker" ];
      home = "/var/lib/ci-${inst}";
      createHome = true;
      shell = "/usr/sbin/nologin";
    }) ru.instances)
  );
  ciGroups =
    lib.optionalAttrs useDockerHelper { "ci-docker" = { }; }
    // lib.optionalAttrs (ru.enabled && lockdown.ciJitRunners) (
      lib.listToAttrs (map (inst: lib.nameValuePair "ci-${inst}" { }) ru.instances)
    );
  runnerUpConfigs = lib.optionalAttrs ru.enabled (
    lib.mapAttrs' (inst: cfg: lib.nameValuePair "crewship/runner-up/${inst}.json" {
      text = builtins.toJSON cfg + "\n";
      mode = "0644";
    }) repoConfigs
    // lib.optionalAttrs ru.buildGate {
      "crewship/build-gate/slots" = {
        text = "${toString ru.buildGateSlots}\n";
        mode = "0644";
      };
      "crewship/build-gate/worker-slots" = {
        text = "${toString ru.buildGateWorkerSlots}\n";
        mode = "0644";
      };
    }
  );
  runnerUpServices = lib.optionalAttrs ru.enabled (
    lib.listToAttrs (map (pair:
      let
        inst = pair.snd;
        runUser = if lockdown.ciJitRunners then "ci-${inst}" else doc.user;
        cfgPath = "/etc/crewship/runner-up/${inst}.json";
        instCfg = repoConfigs.${inst};
        needsSshCred = builtins.any (m: m ? ssh) (instCfg.machines or [ ]);
        creds =
          [ "github-jit-token:${credDir}/runner-up-${inst}.cred" ]
          ++ lib.optionals needsSshCred [ "ssh-key:${credDir}/runner-up-ssh-key.cred" ];
        rwPaths =
          [ ru.sharedCache "${ru.stateBaseDir}/${inst}" ]
          ++ lib.optionals ru.buildGate [ buildGateDir ]
          ++ lib.optionals useDockerHelper [ ciDockerSockDir ];
        baseSvc = {
          Slice = ru.slice;
          Environment = [
            "PATH=${runnerUpPath}"
            "RUNNER_UP_DOCKER=${if useDockerHelper then "${ciDockerClientDir}/docker" else runnerUpDockerBin}"
            "RUNNER_UP_SLICE=${ru.slice}"
            "RUNNER_UP_SHARED_CACHE=${ru.sharedCache}"
            "RUNNER_UP_CACHE_MAX_GB=${toString ru.cacheMaxGb}"
            "RUNNER_UP_JOB_CPUS=${toString ru.jobCpus}"
            "RUNNER_UP_IMAGE=${ru.image}"
            "RUNNER_UP_DOCKERFILE=${runnerUpDockerfile}"
          ]
          ++ lib.optionals useDockerHelper [
            "RUNNER_UP_DOCKER_SOCK=${ciDockerHelperSock}"
          ]
          ++ lib.optionals ru.buildGate [
            "RUNNER_UP_BUILD_GATE=${runnerUpBuildGateBin}"
            "BUILD_GATE_SLOTS_FILE=/etc/crewship/build-gate/slots"
            "BUILD_GATE_WORKER_SLOTS_FILE=/etc/crewship/build-gate/worker-slots"
            "BUILD_GATE_DIR=${buildGateDir}"
          ]
          ++ lib.optionals ru.hasDind [
            "RUNNER_UP_GUARD_PATH=${ru.guardPath}"
            "RUNNER_UP_DIND_DOCKERFILE=${runnerUpDindDockerfile}"
          ];
          LoadCredentialEncrypted = creds;
          ExecStartPre = [ "${runnerUpMaintain} start ${cfgPath}" ];
          ExecStart = "${runnerUpWrapper} ${cfgPath}";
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
        after = [ "network-online.target" "docker.service" "runner-up-image-boot.service" ]
          ++ lib.optionals useDockerHelper [ "crewship-ci-docker-helper.service" ];
        wants = [ "network-online.target" ]
          ++ lib.optionals (!ru.hasDind) [ "runner-up-image-boot.service" ];
        requires =
          lib.optionals ru.hasDind [ "runner-up-image-boot.service" ]
          ++ lib.optionals useDockerHelper [ "crewship-ci-docker-helper.service" ];
        serviceConfig =
          if lockdown.serviceSandbox then
            ciLib.sandboxBlock {
              user = runUser;
              stateDir = "runner-up/${inst}";
              stateDirMode = "0750";
              readWritePaths = rwPaths;
              # runner-up serve starts its agent without --state-dir, so the agent keeps its folder in
              # $XDG_STATE_HOME/runner-up/agent, or else below the home, which this sandbox keeps read-only.
              extraServiceConfig = baseSvc // {
                Environment = baseSvc.Environment ++ [ "XDG_STATE_HOME=${ru.stateBaseDir}/${inst}" ];
              };
            }
          else
            baseSvc // { User = runUser; Group = runUser; StateDirectory = "runner-up/${inst}"; StateDirectoryMode = "0750"; };
      }
    ) ru.repoPairs)
  );

  # --- Forgejo --------------------------------------------------------------
  forgejoUser = if lockdown.serviceSandbox then "svc-forgejo" else doc.user;
  forgejoWork = if lockdown.serviceSandbox then "/var/lib/forgejo" else "${doc.home}/.local/share/forgejo";
  forgejoLegacyWork = "${doc.home}/.local/share/forgejo";
  forgejoDumpDir = if doc.data_dir != "" then "${doc.data_dir}/forgejo-dumps" else "${forgejoWork}/dumps";
  # Forgejo reads secrets only from app.ini; FORGEJO__* variables apply only through environment-to-ini.
  # So app.ini names file: URIs in forgejo.service's RuntimeDirectory, where ExecStartPre copies the decrypted
  # credentials; the units that run the Forgejo CLI need forgejo.service running and read the same copies.
  forgejoSecretsDir = "/run/forgejo/secrets";
  # Host PID 1 decrypts LoadCredentialEncrypted, so encrypt with the host's own systemd-creds;
  # system-manager's unit PATH carries systemd-minimal, which is built without encryption support.
  systemdCreds = "/usr/bin/systemd-creds";
  forgejoPort = ciCfg.forgejoPort;
  forgejoRootUrl = ciCfg.forgejoRootUrl;
  forgejoAdmin = doc.user;
  forgejoCreds = [
    "secret-key:${credDir}/forgejo-secret-key.cred"
    "internal-token:${credDir}/forgejo-internal-token.cred"
    "jwt-secret:${credDir}/forgejo-jwt-secret.cred"
  ];
  forgejoServiceCreds =
    forgejoCreds
    ++ lib.optionals (ciCfg.forgejoGithubPushCred != null) [
      "github-push-token:${ciCfg.forgejoGithubPushCred}"
    ];

  # app.ini holds zero secrets, only file: URIs into forgejoSecretsDir.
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
    SECRET_KEY_URI = file:${forgejoSecretsDir}/secret-key
    INTERNAL_TOKEN_URI = file:${forgejoSecretsDir}/internal-token

    [oauth2]
    JWT_SECRET_URI = file:${forgejoSecretsDir}/jwt-secret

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

  # Without bash (its SCRIPT_TYPE) on PATH the Forgejo CLI prints a warning on stdout, where the units read tokens.
  forgejoWrapper = pkgs.writeShellScript "crewship-forgejo" ''
    export PATH="${lib.makeBinPath [ pkgs.bash pkgs.git ]}:$PATH"
    exec ${forgejoPkg}/bin/forgejo --config /etc/crewship/forgejo/app.ini --work-path ${lib.escapeShellArg forgejoWork} "$@"
  '';

  # Copy the decrypted secrets to where app.ini names them, then dump with the previous Forgejo binary
  # before upgrades, logging if absent and pruning old preupgrade dumps.
  forgejoPreStartScript = pkgs.writeShellScript "crewship-forgejo-prestart" ''
    set -euo pipefail
    install -d -m 0700 ${forgejoSecretsDir}
    for name in secret-key internal-token jwt-secret; do
      install -m 0400 "''${CREDENTIALS_DIRECTORY}/$name" "${forgejoSecretsDir}/$name"
    done
    work=${lib.escapeShellArg forgejoWork}
    stamp="$work/.installed-release"
    current="${forgejoPkg}/bin/forgejo"
    if [ -f "$stamp" ]; then
      prev="$(cat "$stamp")"
      if [ -n "$prev" ] && [ "$prev" != "$current" ]; then
        if [ -x "$prev" ]; then
          umask 077
          t="$(date -u +%Y%m%dT%H%M%SZ)"
          dump_tmp="${forgejoDumpDir}/forgejo-preupgrade-$t.tmp"
          trap 'rm -rf "$dump_tmp"' EXIT
          mkdir -p "$dump_tmp"
          "$prev" --config /etc/crewship/forgejo/app.ini --work-path "$work" \
            dump --quiet --type tar.zst --tempdir "$dump_tmp" --file "$dump_tmp/dump.tar.zst"
          mv -f "$dump_tmp/dump.tar.zst" "${forgejoDumpDir}/forgejo-preupgrade-$t.tar.zst"
          ls -1t "${forgejoDumpDir}"/forgejo-preupgrade-*.tar.zst 2>/dev/null \
            | tail -n +${toString (ciCfg.forgejoDumpKeep + 1)} | xargs -r rm -f --
        else
          echo "forgejo: previous release binary $prev is no longer in /nix/store; skipping pre-upgrade dump" >&2
        fi
      fi
    fi
    printf '%s\n' "$current" > "$stamp.new"
    mv -f "$stamp.new" "$stamp"
  '';

  # Forgejo's three internal secrets live in Secrets and arrive encrypted per host so dumps restore cross-host.
  # A missing file in LoadCredentialEncrypted only shows as "Failed to set up credentials: Protocol error" in a
  # restart loop, so this names each file forgejo.service loads, the optional GitHub push token included.
  forgejoCheckSecretsScript = pkgs.writeShellScript "crewship-forgejo-check-secrets" ''
    set -euo pipefail
    missing=0
    for cred in ${lib.escapeShellArgs forgejoServiceCreds}; do
      name=''${cred%%:*} dest=''${cred#*:}
      if [ ! -s "$dest" ]; then
        echo "forgejo: missing encrypted credential $dest (provision from Secrets via systemd-creds encrypt --with-key=auto --name=$name - $dest; see docs/forgejo.md)" >&2
        missing=1
      fi
    done
    [ "$missing" = 0 ] || exit 1
  '';

  # The Forgejo CLI runs as RUN_USER (Forgejo 17 refuses root) while root encrypts its output into credDir.
  forgejoInitAdminScript = pkgs.writeShellScript "crewship-forgejo-init-admin" ''
    set -euo pipefail
    umask 077
    ready=0
    for _ in $(seq 1 30); do
      if ${pkgs.curl}/bin/curl -fsS "http://127.0.0.1:${toString forgejoPort}/api/healthz" >/dev/null 2>&1; then
        ready=1
        break
      fi
      sleep 2
    done
    [ "$ready" = 1 ] || { echo "forgejo did not answer /api/healthz" >&2; exit 1; }

    # Install the global GitHub push post-receive hook with the active repository directory.
    hook_dir="${forgejoWork}/data/home/hooks/post-receive.d"
    install -d -o ${lib.escapeShellArg forgejoUser} -g ${lib.escapeShellArg forgejoUser} -m 0755 "$hook_dir"
    cat > "$hook_dir/crewship-github-push.new" <<'HOOK'
    #!/bin/sh
    # Managed by Crewship (Nix).
    export FORGEJO_REPOS_DIR=${lib.escapeShellArg "${forgejoWork}/data/forgejo-repositories"}
    export FORGEJO_PUSH_DIRECT=1
    exec ${repo}/blueprint/maintenance/forgejo-github-push hook
    HOOK
    chown ${lib.escapeShellArg "${forgejoUser}:${forgejoUser}"} "$hook_dir/crewship-github-push.new"
    chmod 0755 "$hook_dir/crewship-github-push.new"
    mv -f "$hook_dir/crewship-github-push.new" "$hook_dir/crewship-github-push"

    admins="$(${pkgs.util-linux}/bin/runuser -u ${lib.escapeShellArg forgejoUser} -- \
      ${forgejoWrapper} admin user list --admin)"
    cred_path="${credDir}/forgejo-admin-password.cred"
    if printf '%s\n' "$admins" | grep -Eq '^[0-9]+[[:space:]]+${forgejoAdmin}[[:space:]]'; then
      if [ ! -f "$cred_path" ]; then
        echo "The Forgejo admin account ${forgejoAdmin} exists, but $cred_path does not." >&2
        exit 1
      fi
      exit 0
    fi

    out="$(${pkgs.util-linux}/bin/runuser -u ${lib.escapeShellArg forgejoUser} -- \
      ${forgejoWrapper} admin user create --admin \
      --username ${lib.escapeShellArg forgejoAdmin} \
      --email ${lib.escapeShellArg "${forgejoAdmin}@localhost"} \
      --random-password --random-password-length 32 --must-change-password=false)"
    pw="$(printf '%s\n' "$out" | sed -n "s/^generated random password is '\(.*\)'$/\1/p")"
    [ -n "$pw" ] || { echo "forgejo: failed to parse generated admin password" >&2; exit 1; }
    printf '%s' "$pw" | ${systemdCreds} encrypt --with-key=auto --name=forgejo-admin-password - "$cred_path.new"
    mv -f "$cred_path.new" "$cred_path"
    chmod 0600 "$cred_path"
  '';

  forgejoInitTokenScript = pkgs.writeShellScript "crewship-forgejo-init-no-mistakes-token" ''
    set -euo pipefail
    umask 077
    cred_path="${credDir}/forgejo-no-mistakes-token.cred"
    if [ -f "$cred_path" ]; then
      exit 0
    fi
    token="$(${pkgs.util-linux}/bin/runuser -u ${lib.escapeShellArg forgejoUser} -- \
      ${forgejoWrapper} admin user generate-access-token --raw \
      --username ${lib.escapeShellArg forgejoAdmin} \
      --token-name crewship-no-mistakes \
      --scopes write:repository,write:issue,read:user,read:organization)"
    [[ "$token" =~ ^[0-9a-f]{40}$ ]] || { echo "forgejo: no-mistakes access token output is not one token" >&2; exit 1; }
    printf '%s' "$token" | ${systemdCreds} encrypt --with-key=auto --name=forgejo-no-mistakes-token - "$cred_path.new"
    mv -f "$cred_path.new" "$cred_path"
    chmod 0600 "$cred_path"
  '';

  forgejoResetAdminPasswordScript = pkgs.writeShellScript "crewship-forgejo-reset-admin-password" ''
    set -euo pipefail
    umask 077
    ready=0
    for _ in $(seq 1 30); do
      if ${pkgs.curl}/bin/curl -fsS "http://127.0.0.1:${toString forgejoPort}/api/healthz" >/dev/null 2>&1; then
        ready=1
        break
      fi
      sleep 2
    done
    [ "$ready" = 1 ] || { echo "forgejo did not answer /api/healthz" >&2; exit 1; }
    # Remove any leftover restore-tmp token row first so retries never fail on a duplicate name.
    ${pkgs.python3}/bin/python3 -c 'import sqlite3; c = sqlite3.connect("${forgejoWork}/data/forgejo.db"); c.execute("DELETE FROM access_token WHERE name = ?", ("restore-tmp",)); c.commit()'
    tok="$(${pkgs.util-linux}/bin/runuser -u ${lib.escapeShellArg forgejoUser} -- \
      ${forgejoWrapper} admin user generate-access-token --raw \
      --username ${lib.escapeShellArg forgejoAdmin} \
      --token-name restore-tmp \
      --scopes write:admin)"
    [[ "$tok" =~ ^[0-9a-f]{40}$ ]] || { echo "forgejo: temporary admin token output is not one token" >&2; exit 1; }
    printf '%s' "$tok" | ${pkgs.python3}/bin/python3 -c '
import json, secrets, subprocess, sys, urllib.request
tok = sys.stdin.read().strip()
assert tok, "empty temporary admin token"
base = "http://127.0.0.1:${toString forgejoPort}"
admin = ${builtins.toJSON forgejoAdmin}
cred_path = "${credDir}/forgejo-admin-password.cred"
try:
    pw = secrets.token_urlsafe(24)
    assert pw, "generated empty password"
    body = json.dumps({"password": pw, "must_change_password": False}).encode("utf-8")
    req = urllib.request.Request(
        f"{base}/api/v1/admin/users/{admin}",
        data=body,
        method="PATCH",
        headers={"Authorization": f"token {tok}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        assert resp.status == 200, f"unexpected status {resp.status}"
    subprocess.run(
        ["${systemdCreds}", "encrypt", "--with-key=auto", "--name=forgejo-admin-password", "-", f"{cred_path}.new"],
        input=pw.encode("utf-8"),
        check=True,
    )
    subprocess.run(["mv", "-f", f"{cred_path}.new", cred_path], check=True)
    subprocess.run(["chmod", "0600", cred_path], check=True)
finally:
    del_req = urllib.request.Request(
        f"{base}/api/v1/admin/users/{admin}/tokens/restore-tmp",
        method="DELETE",
        headers={"Authorization": f"token {tok}"},
    )
    try:
        urllib.request.urlopen(del_req, timeout=30).close()
    except Exception:
        pass
'
  '';

  forgejoDumpScript = pkgs.writeShellScript "crewship-forgejo-dump" ''
    set -euo pipefail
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
    set -euo pipefail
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
  cfKvzKnownHostsPath = "/etc/crewship/cf-runner/known_hosts";
  cfHasKvzKnownHosts = lib.trim ciCfg.cfRunnerKvzKnownHosts != "";
  cfReposWithKvz = map (entry:
    if entry ? kvz then
      entry // {
        kvz = entry.kvz
          // lib.optionalAttrs (ciCfg.cfRunnerKvzSshCred != null) {
            ssh_key = "/run/credentials/cf-runner-dispatch.service/kvz-ssh-key";
          }
          // lib.optionalAttrs cfHasKvzKnownHosts {
            ssh_known_hosts = cfKvzKnownHostsPath;
          };
      }
    else
      entry
  ) (cf.repos or [ ]);
  # The deploy finds bwrap on its PATH, and this one comes first there. Ubuntu's
  # kernel.apparmor_restrict_unprivileged_userns blocks the user namespace of any bwrap that no
  # AppArmor profile names, and Ubuntu 24.04 ships none, even for /usr/bin/bwrap. This is Ubuntu
  # 26.04's bwrap-userns-restrict for the Nix path under names of our own, written for abi 4.0 so
  # 24.04's parser reads it too: bwrap may make the namespace, and every program it starts is stacked
  # with a profile that denies all capabilities, so no program it starts holds a capability in the namespace.
  # Stacking, not a plain transition, because the deploy runs with NoNewPrivileges.
  cfBwrapBin = "${pkgs.bubblewrap}/bin";
  cfBwrapProfileText = ''
    abi <abi/4.0>,

    include <tunables/global>

    profile crewship-nix-bwrap ${cfBwrapBin}/bwrap flags=(attach_disconnected,mediate_deleted) {
      allow capability,
      allow file rwlkm /{**,},
      allow network,
      allow unix,
      allow ptrace,
      allow signal,
      allow mqueue,
      allow io_uring,
      allow userns,
      allow mount,
      allow umount,
      allow pivot_root,
      allow dbus,
      allow pix /** -> &crewship-nix-bwrap//&crewship-nix-unpriv-bwrap,
    }

    profile crewship-nix-unpriv-bwrap flags=(attach_disconnected,mediate_deleted) {
      allow file rwlkm /{**,},
      allow network,
      allow unix,
      allow ptrace,
      allow signal,
      allow mqueue,
      allow io_uring,
      allow userns,
      allow mount,
      allow umount,
      allow pivot_root,
      allow dbus,
      allow pix /** -> &crewship-nix-unpriv-bwrap,
      audit deny capability,
    }
  '';
  cfKvzImages = lib.unique (
    lib.concatMap (r: lib.optional (r ? kvz && r.kvz ? image) r.kvz.image) (cf.repos or [ ])
  );
  cfConfigJson = builtins.toJSON {
    repos = cfReposWithKvz;
    # Secrets arrive via LoadCredentialEncrypted at systemd's fixed runtime path.
    credentials_file = "/run/credentials/cf-runner-deploy.service/cloudflare-creds";
    max_instances = cf.max_instances or 4;
    poll_seconds = cf.poll_seconds or 60;
    state_dir = cfStateDir;
    source_dir = cfSourceDir;
  } + "\n";

  cfInitTokenScript = pkgs.writeShellScript "crewship-cf-runner-init-token" ''
    set -euo pipefail
    umask 077
    install -d -m 0700 ${lib.escapeShellArg credDir}
    dest="${credDir}/cf-runner-dispatch-token.cred"
    if [ -f "$dest" ]; then
      exit 0
    fi
    val="$(head -c 32 /dev/urandom | base64 | tr -d '/+=\n')"
    [ -n "$val" ] || { echo "cf-runner: failed to generate dispatch token" >&2; exit 1; }
    printf '%s' "$val" | ${systemdCreds} encrypt --with-key=auto --name=dispatch-token - "$dest.new"
    mv -f "$dest.new" "$dest"
    chmod 0600 "$dest"
  '';

  cfRunWithGh = cmd: pkgs.writeShellScript "crewship-cf-runner-${cmd}" ''
    set -euo pipefail
    : "''${CREDENTIALS_DIRECTORY:?systemd CREDENTIALS_DIRECTORY is required}"
    gh_file="''${CREDENTIALS_DIRECTORY}/github-token"
    if [ ! -s "$gh_file" ]; then
      echo "cf-runner: missing or empty github-token credential in $CREDENTIALS_DIRECTORY" >&2
      exit 1
    fi
    GH_TOKEN="$(cat "$gh_file")"
    export GH_TOKEN
    exec ${pkgs.python3}/bin/python3 ${repo}/blueprint/maintenance/cf-runner.py ${cmd}
  '';

  cfDeployWrapper = pkgs.writeShellScript "crewship-cf-runner-deploy" ''
    set -euo pipefail
    : "''${CREDENTIALS_DIRECTORY:?systemd CREDENTIALS_DIRECTORY is required}"
    gh_file="''${CREDENTIALS_DIRECTORY}/github-token"
    if [ ! -s "$gh_file" ]; then
      echo "cf-runner: missing or empty github-token credential in $CREDENTIALS_DIRECTORY" >&2
      exit 1
    fi
    GH_TOKEN="$(cat "$gh_file")"
    export GH_TOKEN
    set +e
    err="$(${pkgs.python3}/bin/python3 ${repo}/blueprint/maintenance/cf-runner.py deploy 2>&1)"
    rc=$?
    set -e
    printf '%s\n' "$err" >&2
    if [ "$rc" != 0 ] && printf '%s' "$err" | grep -q 'job(s) in flight'; then
      exit 75
    fi
    exit "$rc"
  '';
  cfDispatchWrapper = cfRunWithGh "dispatch";

  cfDispatchCreds = [
    "dispatch-token:${credDir}/cf-runner-dispatch-token.cred"
    "github-token:${credDir}/cf-runner-github-token.cred"
  ] ++ lib.optionals (ciCfg.cfRunnerKvzSshCred != null) [
    "kvz-ssh-key:${ciCfg.cfRunnerKvzSshCred}"
  ];

  # Pre-create shared cache subdirs/locks and build-gate slot files as root so a second ci-* user
  # never hits fs.protected_regular or chmod EPERM.
  sharedCacheSubdirs = [ "cargo-registry" "cargo-git" "sccache" "bun" "npm" "pnpm-store" ];
  sharedCacheLocks = [ "cargo-lock" "cargo-lock-mutate" ];
  buildGateSlotRules = lib.optionals (ru.enabled && ru.buildGate) (
    [
      "d /tmp/build-gate 1777 root root -"
      "d ${buildGateDir} 1777 root root -"
    ]
    ++ map (n: "f ${buildGateDir}/slot-${toString n} 0666 root root -") (lib.range 1 ru.buildGateSlots)
  );
in
{
  # Run pre-activation checks before system-manager stops services or enters sandboxed units.
  system-manager.preActivationAssertions =
    lib.optionalAttrs dockerEnabled {
      crewship-docker-root-guard = {
        enable = true;
        script = ''
          desired=${lib.escapeShellArg dockerDataRoot}
          if systemctl is-active --quiet docker.service && [ -S /var/run/docker.sock ]; then
            current="$(${pkgs.docker}/bin/docker info --format '{{.DockerRootDir}}' 2>/dev/null || true)"
            if [ -n "$current" ] && [ "$current" != "$desired" ]; then
              running="$(${pkgs.docker}/bin/docker ps -q 2>/dev/null || true)"
              if [ -n "$running" ]; then
                echo "crewship-docker: refusing to switch data-root ($current -> $desired) while containers are running" >&2
                exit 1
              fi
            fi
          fi
        '';
      };
    }
    // lib.optionalAttrs (forgejoEnabled && forgejoWork != forgejoLegacyWork) {
      crewship-forgejo-old-data = {
        enable = true;
        script = ''
          if [ -f ${lib.escapeShellArg "${forgejoLegacyWork}/data/forgejo.db"} ] && [ ! -f ${lib.escapeShellArg "${forgejoWork}/data/forgejo.db"} ]; then
            echo "forgejo: existing data found at ${forgejoLegacyWork}/data/forgejo.db while ${forgejoWork}/data/forgejo.db is absent; migrate data first (see docs/forgejo.md)" >&2
            exit 1
          fi
        '';
      };
    };

  users.groups =
    lib.optionalAttrs dockerEnabled { docker = { }; }
    // ciGroups
    // lib.optionalAttrs (forgejoEnabled && lockdown.serviceSandbox) { "svc-forgejo" = { }; }
    // lib.optionalAttrs (cfEnabled && lockdown.serviceSandbox) { "svc-cf-runner" = { }; };

  users.users = lib.mkMerge [
    (lib.optionalAttrs dockerEnabled (
      lib.genAttrs ciCfg.dockerGroupUsers (_: { extraGroups = [ "docker" ]; })
    ))
    (lib.optionalAttrs (ru.enabled && !lockdown.ciJitRunners) {
      ${doc.user}.extraGroups = [ "ci-docker" ];
    })
    ciUsers
    (lib.optionalAttrs (forgejoEnabled && lockdown.serviceSandbox) {
      "svc-forgejo" = {
        isSystemUser = true;
        group = "svc-forgejo";
        home = forgejoWork;
        createHome = true;
        shell = "/usr/sbin/nologin";
      };
    })
    (lib.optionalAttrs (cfEnabled && lockdown.serviceSandbox) {
      "svc-cf-runner" = {
        isSystemUser = true;
        group = "svc-cf-runner";
        extraGroups = lib.optionals dockerEnabled [ "ci-docker" ];
        home = cfStateDir;
        createHome = true;
        shell = "/usr/sbin/nologin";
      };
    })
  ];

  environment.systemPackages =
    lib.optionals dockerEnabled [ pkgs.docker pkgs.docker-compose ]
    ++ lib.optionals ru.enabled [ runnerUpPkg ]
    ++ lib.optionals forgejoEnabled [ forgejoPkg ];

  environment.etc =
    lib.optionalAttrs dockerEnabled {
      "docker/daemon.json" = {
        text = dockerDaemonJson;
        mode = "0644";
        replaceExisting = true;
      };
    }
    // runnerUpConfigs
    // lib.optionalAttrs (ru.enabled && lib.trim ciCfg.runnerUpKnownHosts != "") {
      "crewship/runner-up/known_hosts" = {
        text = ciCfg.runnerUpKnownHosts;
        mode = "0644";
      };
    }
    // lib.optionalAttrs forgejoEnabled {
      "crewship/forgejo/app.ini" = {
        text = forgejoAppIni;
        mode = "0644";
      };
    }
    // lib.optionalAttrs cfEnabled (
      {
        "crewship/cf-runner/config.json" = {
          text = cfConfigJson;
          mode = "0644";
        };
        # Outside /etc/apparmor.d, so only cf-runner-bwrap-apparmor loads it, not Ubuntu's apparmor.service.
        "crewship/cf-runner/bwrap.apparmor" = {
          text = cfBwrapProfileText;
          mode = "0644";
        };
      }
      // lib.optionalAttrs cfHasKvzKnownHosts {
        "crewship/cf-runner/known_hosts" = {
          text = ciCfg.cfRunnerKvzKnownHosts;
          mode = "0644";
        };
      }
    );

  systemd.tmpfiles.rules =
    lib.optionals anyCi [ "d ${credDir} 0700 root root -" ]
    ++ buildGateSlotRules
    ++ lib.optionals ru.enabled (
      [
        "d ${ru.sharedCache} 0750 root ci-docker -"
        "d ${ru.stateBaseDir} 0755 root root -"
      ]
      ++ map (sub: "d ${ru.sharedCache}/${sub} 0777 root root -") sharedCacheSubdirs
      ++ map (lk: "f ${ru.sharedCache}/${lk} 0666 root root -") sharedCacheLocks
      ++ map (inst:
        let runUser = if lockdown.ciJitRunners then "ci-${inst}" else doc.user;
        in "d ${ru.stateBaseDir}/${inst} 0750 ${runUser} ${runUser} -"
      ) ru.instances
    )
    # systemd-tmpfiles creates a missing parent as root and then refuses the unsafe path transition from a
    # directory owned by another user into it, so every directory below forgejoWork needs its own rule.
    ++ lib.optionals forgejoEnabled [
      "d ${forgejoWork} 0700 ${forgejoUser} ${forgejoUser} -"
      "d ${forgejoWork}/data 0700 ${forgejoUser} ${forgejoUser} -"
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

  systemd.sockets = lib.optionalAttrs (forgejoEnabled && on "agents") {
    forgejo-no-mistakes-token = {
      description = "Authenticated socket serving the encrypted Forgejo no-mistakes token (Crewship managed, Nix)";
      wantedBy = [ "system-manager.target" "sockets.target" ];
      socketConfig = {
        ListenStream = "/run/crewship-forgejo/no-mistakes-token.sock";
        SocketUser = doc.user;
        SocketMode = "0600";
        DirectoryMode = "0755";
        Accept = true;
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
          ExecStart = "${pkgs.docker}/bin/dockerd";
          Delegate = true;
          KillMode = "process";
          LimitNOFILE = "infinity";
          Restart = "on-failure";
        };
      };
    }
    // lib.optionalAttrs useDockerHelper {
      crewship-ci-docker-helper = {
        description = "Root-owned fixed-command Docker helper for CI runners (Crewship managed, Nix)";
        wantedBy = [ "system-manager.target" ];
        after = [ "docker.service" ];
        requires = [ "docker.service" ];
        serviceConfig = {
          Type = "simple";
          RuntimeDirectory = "crewship-ci-docker";
          RuntimeDirectoryMode = "0755";
          ExecStart =
            let
              localPlaceImages = lib.optionals ru.enabled (
                lib.concatMap (cfg:
                  lib.concatMap (m:
                    lib.optionals (!(m ? ssh)) (
                      lib.concatMap (p: lib.optional (p ? image) p.image) (m.places or [ ])
                    )
                  ) (cfg.machines or [ ])
                ) (lib.attrValues repoConfigs)
              );
              allowedImages = lib.unique (
                lib.optionals ru.enabled [ ru.image ru.dindImage ] ++ localPlaceImages ++ cfKvzImages
              );
            in
            lib.concatStringsSep " " (
              [
                "${pkgs.python3}/bin/python3"
                "${ciDockerHelperScript}"
                "--listen" ciDockerHelperSock
                "--group" "ci-docker"
                "--docker-bin" runnerUpDockerBin
                "--required-slice" ru.slice
              ]
              ++ lib.optionals ru.enabled [
                "--dind-image" ru.dindImage
                "--shared-cache" ru.sharedCache
                "--cache-max-gb" (toString ru.cacheMaxGb)
                "--runner-up-bin" "${runnerUpPkg}/bin/.runner-up-wrapped"
              ]
              ++ lib.concatMap (img: [ "--allowed-image" img ]) allowedImages
              ++ lib.optionals cfEnabled [
                "--cf-builder-user" cfUser
                "--cf-source-dir" "${../../blueprint/containers/cf-runner}"
              ]
            );
          Restart = "always";
          RestartSec = 2;
        };
      };
    }
    // runnerUpServices
    // lib.optionalAttrs ru.enabled {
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
            "RUNNER_UP_DOCKER=${runnerUpDockerBin}"
            "RUNNER_UP_SLICE=${ru.slice}"
            "RUNNER_UP_IMAGE=${ru.image}"
            "RUNNER_UP_DOCKERFILE=${runnerUpDockerfile}"
          ] ++ lib.optionals ru.hasDind [
            "RUNNER_UP_GUARD_PATH=${ru.guardPath}"
            "RUNNER_UP_DIND_DOCKERFILE=${runnerUpDindDockerfile}"
          ];
          ExecStartPre = dindStoragePreStart;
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
            "RUNNER_UP_DOCKER=${runnerUpDockerBin}"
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
            "RUNNER_UP_DOCKER=${runnerUpDockerBin}"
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
          RuntimeDirectory = "runner-up-guard";
          RuntimeDirectoryMode = "0700";
          RuntimeDirectoryPreserve = "yes";
          Environment = [
            "PATH=${runnerUpPath}"
            "RUNNER_UP_DOCKER=${runnerUpDockerBin}"
            "RUNNER_UP_SYSTEMCTL_SCOPE=system"
            "RUNNER_UP_UNIT_PREFIX=runner-up-"
            "RUNNER_UP_SLICE=${ru.slice}"
            "RUNNER_UP_GUARD_PATH=${ru.guardPath}"
            "RUNNER_UP_GUARD_STATE=/run/runner-up-guard/guard.paused"
            "RUNNER_UP_IO_STATE=/run/runner-up-guard/io.paused"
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
      forgejo-check-secrets = {
        description = "Require Secrets-backed Forgejo encrypted credentials before start (Crewship managed, Nix)";
        wantedBy = [ "system-manager.target" ];
        before = [ "forgejo.service" ];
        serviceConfig = {
          Type = "oneshot";
          RemainAfterExit = true;
          ExecStart = "${forgejoCheckSecretsScript}";
        };
      };
      forgejo = {
        description = "Forgejo git forge on 127.0.0.1:${toString forgejoPort} (Crewship managed, Nix)";
        wantedBy = [ "system-manager.target" ];
        after = [ "network-online.target" "forgejo-check-secrets.service" ];
        requires = [ "forgejo-check-secrets.service" ];
        restartTriggers = [ config.environment.etc."crewship/forgejo/app.ini".source ];
        serviceConfig =
          let
            baseSvc = {
              Type = "simple";
              Environment = [ "PATH=${forgejoPkg}/bin:${pkgs.git}/bin:/usr/local/bin:/usr/bin:/bin" ];
              LoadCredentialEncrypted = forgejoServiceCreds;
              RuntimeDirectory = "forgejo";
              RuntimeDirectoryMode = "0700";
              ExecStartPre = "${forgejoPreStartScript}";
              ExecStart = "${forgejoWrapper} web";
              TimeoutStartSec = 900;
              Restart = "always";
              RestartSec = 5;
            };
          in
          if lockdown.serviceSandbox then
            ciLib.sandboxBlock {
              user = forgejoUser;
              stateDir = "forgejo";
              readWritePaths = [ forgejoWork forgejoDumpDir ];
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
          ExecStart = "${forgejoInitAdminScript}";
        };
      };
      forgejo-reset-admin-password = {
        description = "Reset Forgejo admin password and refresh forgejo-admin-password.cred after restore (manual, Crewship managed, Nix)";
        # system-manager reload-or-restarts every changed unit, which starts an inactive one; run this only on request.
        restartIfChanged = false;
        after = [ "forgejo.service" ];
        requires = [ "forgejo.service" ];
        serviceConfig = {
          Type = "oneshot";
          UMask = "0077";
          ExecStart = "${forgejoResetAdminPasswordScript}";
        };
      };
      forgejo-dump = {
        description = "Forgejo nightly dump (Crewship managed, Nix)";
        after = [ "forgejo.service" ];
        requisite = [ "forgejo.service" ];
        serviceConfig =
          let
            baseSvc = {
              Type = "oneshot";
              WorkingDirectory = forgejoDumpDir;
              UMask = "0077";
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
          ExecStart = "${forgejoInitTokenScript}";
        };
      };
      "forgejo-no-mistakes-token@" = {
        description = "Stream decrypted Forgejo no-mistakes token over local socket (Crewship managed, Nix)";
        serviceConfig = {
          Type = "oneshot";
          StandardInput = "socket";
          StandardOutput = "socket";
          LoadCredentialEncrypted = [ "forgejo-no-mistakes-token:${credDir}/forgejo-no-mistakes-token.cred" ];
          ExecStart = "/bin/sh -c 'cat \"$CREDENTIALS_DIRECTORY/forgejo-no-mistakes-token\"'";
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
        before = [ "cf-runner-deploy.service" "cf-runner-dispatch.service" ];
        unitConfig.ConditionPathExists = "!${credDir}/cf-runner-dispatch-token.cred";
        serviceConfig = {
          Type = "oneshot";
          RemainAfterExit = true;
          UMask = "0077";
          ExecStart = "${cfInitTokenScript}";
        };
      };
      cf-runner-bwrap-apparmor = {
        description = "Load the AppArmor profiles of the Nix bubblewrap that cf-runner-deploy uses (Crewship managed, Nix)";
        wantedBy = [ "system-manager.target" ];
        before = [ "cf-runner-deploy.service" ];
        unitConfig.ConditionSecurity = "apparmor";
        serviceConfig = {
          Type = "oneshot";
          RemainAfterExit = true;
          ExecStart = "${pkgs.apparmor-parser}/bin/apparmor_parser --replace ${config.environment.etc."crewship/cf-runner/bwrap.apparmor".source}";
        };
      };
      cf-runner-deploy = {
        description = "Deploy Cloudflare container runner Worker using encrypted credentials (Crewship managed, Nix)";
        wantedBy = [ "system-manager.target" ];
        after = [ "network-online.target" "cf-runner-init-token.service" "cf-runner-bwrap-apparmor.service" ]
          ++ lib.optionals dockerEnabled [ "crewship-ci-docker-helper.service" ];
        wants = [ "cf-runner-bwrap-apparmor.service" ];
        before = [ "cf-runner-dispatch.service" ];
        unitConfig.ConditionPathExists = "${credDir}/cf-runner-cloudflare.cred";
        serviceConfig =
          let
            baseSvc = {
              Type = "exec";
              # Retry ONLY when a deploy waited for an in-flight job (exit 75), never looping on a real failure.
              Restart = "no";
              RestartForceExitStatus = 75;
              RestartSec = 300;
              # Allow namespaces, mount syscalls, and /proc mount in this one unit for bubblewrap deploys.
              RestrictNamespaces = false;
              ProtectKernelTunables = false;
              SystemCallFilter = [ "@system-service" "@mount" ];
              Environment = [
                "CF_RUNNER_CONFIG=/etc/crewship/cf-runner/config.json"
                "PATH=${lib.optionalString dockerEnabled "${ciDockerClientDir}:"}${ghPkg}/bin:${pkgs.python3}/bin:${pkgs.nodejs}/bin:${cfBwrapBin}:${pkgs.docker}/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
              ] ++ lib.optionals dockerEnabled [
                "CF_RUNNER_DOCKER_HELPER=${ciDockerClientDir}/cf-build-and-push"
              ];
              LoadCredentialEncrypted = [
                "dispatch-token:${credDir}/cf-runner-dispatch-token.cred"
                "github-token:${credDir}/cf-runner-github-token.cred"
                "cloudflare-creds:${credDir}/cf-runner-cloudflare.cred"
              ];
              ExecStart = "${cfDeployWrapper}";
            };
          in
          if lockdown.serviceSandbox then
            ciLib.sandboxBlock {
              user = cfUser;
              stateDir = "cf-runner";
              readWritePaths = [ cfStateDir ] ++ lib.optionals dockerEnabled [ ciDockerSockDir ];
              extraServiceConfig = baseSvc;
            }
          else
            baseSvc // { User = cfUser; Group = cfUser; };
      };
      cf-runner-dispatch = {
        description = "Cloudflare container runner dispatcher (Crewship managed, Nix)";
        wantedBy = [ "system-manager.target" ];
        after = [ "network-online.target" "cf-runner-init-token.service" "cf-runner-deploy.service" ]
          ++ lib.optionals dockerEnabled [ "crewship-ci-docker-helper.service" ];
        wants = [ "network-online.target" "cf-runner-init-token.service" ];
        serviceConfig =
          let
            baseSvc = {
              Environment = [
                "CF_RUNNER_CONFIG=/etc/crewship/cf-runner/config.json"
                "PATH=${lib.optionalString dockerEnabled "${ciDockerClientDir}:"}${ghPkg}/bin:${pkgs.python3}/bin:${pkgs.docker}/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
              ];
              LoadCredentialEncrypted = cfDispatchCreds;
              ExecStart = "${cfDispatchWrapper}";
              Restart = "on-failure";
              RestartSec = 10;
              Nice = 10;
            };
          in
          if lockdown.serviceSandbox then
            ciLib.sandboxBlock {
              user = cfUser;
              stateDir = "cf-runner";
              readWritePaths = [ cfStateDir ] ++ lib.optionals dockerEnabled [ ciDockerSockDir ];
              extraServiceConfig = baseSvc;
            }
          else
            baseSvc // { User = cfUser; Group = cfUser; };
      };
    };

  systemd.timers =
    lib.optionalAttrs ru.enabled {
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
