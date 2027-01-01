# Every host: the crew account, linger, base and development packages, cache, lockdown options,
# bounded syslog on data_dir, CA distrust, crewship-verify unit, and the Infinitary update right.
{ config, lib, pkgs, cs, ... }:
let
  inherit (cs.doc) user home workspace;
  group = cs.host.group;
  dataDir = cs.doc.data_dir;
  dataMount = cs.host.dataMount;
  startServices = cs.doc.start_services;
  enableLinger = cs.doc.enable_linger;
  crewshipVerify = pkgs.callPackage ../pkgs/crewship-verify.nix { };
  # Install only GNU coreutils sha256sum in /run/system-manager/sw/bin (ahead of
  # ~/.nix-profile/bin and /usr/bin) so bazelisk's hash-only binary and Ubuntu's
  # uutils default never shadow it without replacing other tools such as timeout.
  gnuSha256sum = pkgs.runCommand "crewship-gnu-sha256sum" { } ''
    mkdir -p $out/bin
    ln -s ${pkgs.coreutils}/bin/sha256sum $out/bin/sha256sum
  '';
  infinitaryAccount =
    let configured = cs.doc.infinitary.account or "";
    in if configured == "" then user else configured;
  infinitarySudoers = "sudoers.d/91-${infinitaryAccount}-infinitary-update";
  updateRightsScript = "${crewshipVerify}/libexec/update-rights/check.sh";
  pkgSets = import ../pkgs/lib/pkg-sets.nix pkgs;
  caBundle = pkgs.callPackage ../pkgs/ca-bundle.nix { };
  caFile = "${caBundle}/etc/ssl/certs/ca-bundle.crt";
  infinitaryUpdater = "/opt/infinitary/resources/updater/infinitary-update";
  infinitaryFirstInstall = pkgs.writeShellApplication {
    name = "crewship-infinitary-first-install";
    runtimeInputs = [ pkgs.coreutils pkgs.curl ];
    runtimeEnv.CURL_CA_BUNDLE = caFile;
    text = builtins.readFile ../../blueprint/maintenance/update-rights/first-install.sh;
  };
  infinitarySudo = pkgs.replaceVarsWith {
    src = ../../blueprint/maintenance/update-rights/sudo.sh;
    isExecutable = true;
    replacements.firstInstall = lib.getExe infinitaryFirstInstall;
  };
  infinitarySudoersFile = pkgs.writeText "infinitary-update-sudoers" ''
    # Crewship managed: Infinitary installs and updates itself as ${infinitaryAccount}, with these commands only.
    ${infinitaryAccount} ALL=(root) NOPASSWD: ${infinitaryUpdater} check, ${infinitaryUpdater} stable *, ${infinitaryUpdater} alpha *, ${lib.getExe infinitaryFirstInstall} *
  '';

  agentSysctlFile = pkgs.writeText "60-agent-host.conf" ''
    # Managed by Crewship (docs/capacity.md).
    fs.inotify.max_user_instances = 8192
  '';
  lockdownSysctlFile = pkgs.writeText "98-crew-harden-2.conf" ''
    # Managed by Crewship (host lockdown sysctl).
    fs.suid_dumpable = 0
    net.ipv4.conf.all.log_martians = 1
    net.ipv4.conf.default.log_martians = 1
  '';

  syslogDir = "${dataDir}/host-logs/rsyslog";
  # Ubuntu's rsyslog keeps syslog on data_dir; a NixOS host logs to journald and has no syslog account.
  boundedSyslog = dataDir != "" && !cs.nixos;
  # Real /bin/sh file installed at /usr/local/libexec/crewship-syslog-rotate (not a Nix store symlink)
  # so Ubuntu's rsyslogd AppArmor profile matches the fixed path and host /bin/sh.
  syslogRotateSrc = pkgs.writeText "crewship-syslog-rotate" ''
    #!/bin/sh
    set -eu
    [ "$#" -eq 0 ] || { [ "$#" -eq 1 ] && [ "$1" = '${syslogDir}/syslog' ]; } || exit 2
    /usr/bin/mountpoint -q -- '${dataMount}' || exit 1
    cd -P -- '${syslogDir}'
    [ "$PWD" = '${syslogDir}' ] || exit 1
    for file in syslog syslog.1 syslog.2 syslog.3 syslog.4 syslog.5 syslog.6 syslog.7 syslog.8; do
      [ ! -L "$file" ] || exit 1
      [ ! -e "$file" ] || [ -f "$file" ] || exit 1
    done
    [ -f syslog ] || exit 1
    n=7
    while [ "$n" -ge 1 ]; do
      if [ -f "syslog.$n" ]; then /usr/bin/mv -fT -- "syslog.$n" "syslog.$((n + 1))"; fi
      n=$((n - 1))
    done
    /usr/bin/mv -T -- syslog syslog.1
  '';
  mountUnit =
    let stripped = lib.removePrefix "/" dataMount;
    in "${lib.replaceStrings [ "/" ] [ "-" ] stripped}.mount";

  syslogConfigure = pkgs.writeScript "crewship-syslog-configure" ''
    #!${pkgs.python3}/bin/python3
    import os, pathlib, re, subprocess, sys

    syslog_dir = ${builtins.toJSON syslogDir}
    rotate_src = pathlib.Path(${builtins.toJSON "${syslogRotateSrc}"})
    rotate_cmd = "/usr/local/libexec/crewship-syslog-rotate"
    action = (
        f'action(type="omfile" file="{syslog_dir}/syslog" '
        f'fileOwner="syslog" fileGroup="adm" fileCreateMode="0640" createDirs="off" '
        f'rotation.sizeLimit="134217728" rotation.sizeLimitCommand="{rotate_cmd}" '
        f'action.resumeRetryCount="-1") # crewship bounded syslog'
    )

    changed = False
    # 0. Install the /bin/sh rotation helper as a real regular file at the fixed AppArmor-allowed path.
    rotate_dest = pathlib.Path(rotate_cmd)
    rotate_dest.parent.mkdir(parents=True, exist_ok=True)
    src_bytes = rotate_src.read_bytes()
    if rotate_dest.is_symlink() or not rotate_dest.is_file() or rotate_dest.read_bytes() != src_bytes:
        tmp = rotate_dest.with_suffix(".tmp")
        tmp.write_bytes(src_bytes)
        os.chmod(tmp, 0o755)
        os.chown(tmp, 0, 0)
        tmp.replace(rotate_dest)
        changed = True
    subprocess.run(["/bin/sh", "-n", rotate_cmd], check=True)

    # 1. AppArmor local policy if Ubuntu ships rsyslog confinement.
    aa_profile = pathlib.Path("/etc/apparmor.d/usr.sbin.rsyslogd")
    if aa_profile.is_file():
        if "local/usr.sbin.rsyslogd" not in aa_profile.read_text(encoding="utf-8"):
            sys.exit("crewship-syslog: rsyslog AppArmor profile lacks local include")
        exes = [os.path.realpath(p) for p in ("/bin/sh", "/usr/bin/mv", "/usr/bin/mountpoint") if os.path.exists(p)]
        block_lines = [
            "# BEGIN CREWSHIP BOUNDED SYSLOG",
            f'"{syslog_dir}/" r,',
            f'"{syslog_dir}/syslog{{,.[1-8]}}" rw,',
            f"{rotate_cmd} rix,",
            *[f'"{e}" rix,' for e in exes],
            "/proc/*/mounts r,",
            "/proc/*/mountinfo r,",
            "# END CREWSHIP BOUNDED SYSLOG",
        ]
        block = "\n".join(block_lines) + "\n"
        aa_local = pathlib.Path("/etc/apparmor.d/local/usr.sbin.rsyslogd")
        old_aa = aa_local.read_text(encoding="utf-8") if aa_local.is_file() else ""
        pat = re.compile(r"(?ms)^# BEGIN CREWSHIP BOUNDED SYSLOG\n.*?^# END CREWSHIP BOUNDED SYSLOG\n?")
        new_aa = pat.sub(block, old_aa) if pat.search(old_aa) else (old_aa + ("\n" if old_aa and not old_aa.endswith("\n") else "") + block)
        if new_aa != old_aa:
            aa_local.parent.mkdir(parents=True, exist_ok=True)
            aa_local.write_text(new_aa, encoding="utf-8")
            os.chmod(aa_local, 0o644)
            changed = True
        subprocess.run(["/usr/sbin/apparmor_parser", "-Q", "-T", "-K", str(aa_profile)], check=True)

    # 2. Replace the single general syslog action and validate with rsyslogd -N1.
    conf = pathlib.Path("/etc/rsyslog.d/50-default.conf")
    if not conf.is_file():
        sys.exit(0)
    orig = conf.read_text(encoding="utf-8")
    rule_re = re.compile(
        r'^([^#\s][^\n]*?[ \t]+)(?:-?/var/log/syslog[ \t]*|action\(type="omfile"[^\n]*# crewship bounded syslog)$',
        re.M,
    )
    matches = rule_re.findall(orig)
    if len(matches) != 1:
        sys.exit(f"crewship-syslog: expected 1 general syslog action in {conf}, found {len(matches)}")
    updated = rule_re.sub(lambda m: m.group(1) + action, orig, count=1)
    if updated != orig:
        conf.write_text(updated, encoding="utf-8")
        res = subprocess.run(["/usr/sbin/rsyslogd", "-N1"], capture_output=True, text=True)
        if res.returncode != 0:
            conf.write_text(orig, encoding="utf-8")
            sys.exit(f"crewship-syslog: rsyslogd -N1 failed; restored {conf}: {res.stderr}")
        changed = True

    if changed:
        subprocess.run(["/usr/bin/systemctl", "daemon-reload"], check=True)
        subprocess.run(["/usr/bin/systemctl", "restart", "rsyslog.service"], check=True)

    # 3. Remove /var/log/syslog from distribution logrotate ownership once active.
    lr = pathlib.Path("/etc/logrotate.d/rsyslog")
    if lr.is_file():
        lr_orig = lr.read_text(encoding="utf-8")
        lr_new = re.sub(r"(?m)^[ \t]*/var/log/syslog[ \t]*\n", "", lr_orig)
        if lr_new != lr_orig:
            lr.write_text(lr_new, encoding="utf-8")
  '';

  caTrustScript = pkgs.writeShellScript "crewship-ca-trust" ''
    set -eu
    conf=/etc/ca-certificates.conf
    [ -f "$conf" ] || exit 0
    changed=0
    for root in \
      mozilla/emSign_ECC_Root_CA_-_C3.crt \
      mozilla/emSign_ECC_Root_CA_-_G3.crt \
      mozilla/emSign_Root_CA_-_C1.crt \
      mozilla/emSign_Root_CA_-_G1.crt; do
      if ${pkgs.gnugrep}/bin/grep -qx "$root" "$conf"; then
        ${pkgs.gnused}/bin/sed -i "s|^$root$|!$root|" "$conf"
        changed=1
      elif ! ${pkgs.gnugrep}/bin/grep -qx "!$root" "$conf"; then
        printf '!%s\n' "$root" >> "$conf"
        changed=1
      fi
    done
    if [ "$changed" = 1 ]; then
      if [ ! -x /usr/sbin/update-ca-certificates ]; then
        echo "crewship-ca-trust: /usr/sbin/update-ca-certificates not found" >&2
        exit 1
      fi
      /usr/sbin/update-ca-certificates --fresh
    fi
  '';

  userUnitsDir = "${home}/.config/systemd/user";
  firstmateDir = "${workspace}/firstmate";
  expectedUserUnits =
    [ "rex.socket" ]
    ++ lib.optionals (cs.on "agents" && (cs.doc.browser_prune.enabled or true)) [ "chrome-autoprune.timer" ]
    ++ lib.optionals (cs.on "desktop") [ "crewship-vnc.service" "crewship-novnc.service" ]
    ++ lib.optionals (cs.doc ? board) [ "crewboard.service" ];

  expectedPaths =
    [
      "${home}/.local/bin/btop"
      "${home}/.config/btop/btop.conf"
      "${home}/.local/bin/crewship"
      "${home}/.config/crewship/schedules.json"
    ]
    ++ lib.optionals (cs.on "agents") [
      "${userUnitsDir}/no-mistakes-daemon-.service.d/crewship.conf"
    ]
    ++ lib.optionals (cs.on "agents" && (cs.doc.browser_prune.enabled or true)) [
      "${userUnitsDir}/chrome-autoprune.service"
      "${userUnitsDir}/chrome-autoprune.timer"
      "${userUnitsDir}/timers.target.wants/chrome-autoprune.timer"
    ]
    ++ lib.optionals (cs.on "desktop") [
      "${userUnitsDir}/crewship-vnc.service"
      "${userUnitsDir}/crewship-novnc.service"
      "${userUnitsDir}/default.target.wants/crewship-vnc.service"
      "${userUnitsDir}/default.target.wants/crewship-novnc.service"
    ]
    ++ lib.optionals (cs.doc ? board) [
      "${userUnitsDir}/crewboard.service"
      "${userUnitsDir}/default.target.wants/crewboard.service"
    ];

  bulkEnvKeys =
    [ "BLAZE_CACHE_MAX" "BLAZE_STORE_MAX_GB" ]
    ++ lib.optionals (dataDir != "") [ "DENO_DIR" "BUN_RUNTIME_TRANSPILER_CACHE_PATH" "TMPDIR" "TMP" "TEMP" ]
    ++ lib.optionals (dataDir != "" && cs.on "development") [ "RUSTC_WRAPPER" "SCCACHE_DIR" "SCCACHE_CACHE_SIZE" "CARGO_INCREMENTAL" ];

  verifyConfig = pkgs.writeText "crewship-verify.json" (builtins.toJSON {
    inherit user group home;
    uid = cs.host.uid;
    data_dir = dataDir;
    docker_config = if cs.on "docker" then config.environment.etc."docker/daemon.json".source else null;
    docker_data_root = config.crewship.vars.crewship_docker_data_root or "";
    start_services = startServices;
    manage_profile_path = cs.host.manageProfilePath;
    lockdown_private_home = cs.lockdown.privateHomeAndTokens;
    lockdown_sysctl = cs.lockdown.sysctl;
    lockdown_tmp_mounts = config.crewship.lockdown.tmpMounts.enable;
    lockdown_tmp_mount = config.crewship.lockdown.tmpMounts.tmpEnable;
    lockdown_var_tmp_mount = config.crewship.lockdown.tmpMounts.varTmpEnable;
    lockdown_tmp_noexec = config.crewship.lockdown.tmpMounts.tmpNoexec;
    lockdown_var_tmp_noexec = config.crewship.lockdown.tmpMounts.varTmpNoexec;
    profiles = {
      agents = cs.on "agents";
      desktop = cs.on "desktop";
      docker = cs.on "docker";
      firstmate = cs.on "firstmate";
      browser_prune_enabled = cs.doc.browser_prune.enabled or true;
    };
    firstmate_dir = firstmateDir;
    firstmate_url = cs.doc.firstmate.url or "";
    infinitary_account = infinitaryAccount;
    update_rights_script = updateRightsScript;
    desktop_novnc_port = cs.doc.desktop.novnc_port or 6080;
    desktop_vnc_rfb_port = 5900 + (cs.doc.desktop.display or 1);
    bulk_env_keys = bulkEnvKeys;
    expected_user_units = expectedUserUnits;
    expected_paths = expectedPaths;
  });

  units = pkgs.runCommand "crewship-system-units" { } ''
    mkdir -p $out/lib/systemd/system
    ${lib.optionalString boundedSyslog ''
      mkdir -p $out/lib/systemd/system/rsyslog.service.d
      cat > $out/lib/systemd/system/rsyslog.service.d/crewship-data-mount.conf <<'EOF'
[Unit]
StopPropagatedFrom=${mountUnit}
After=${mountUnit}
[Service]
ExecStartPre=/usr/bin/mountpoint -q -- ${dataMount}
EOF
    ''}
  '';

  homeMode = if cs.lockdown.privateHomeAndTokens then "0700" else ":0750";
  homeLayoutDirs = [
    "${home}/.config"
    "${home}/.config/environment.d"
    "${home}/.local"
    "${home}/.local/bin"
    "${home}/.local/share"
    "${home}/.local/state"
    "${home}/.local/share/crewship"
    "${home}/.local/share/crewship/cli"
    "${home}/.local/share/crewship/schedules"
    "${home}/.local/share/crewship/tui"
    "${home}/.local/share/crewship/docs"
    "${home}/.config/systemd"
    "${home}/.config/systemd/user"
    workspace
  ];
in
{
  imports = [ ./host.nix ./rust-ram-disk.nix ./blaze.nix ./tmp-hardening.nix ./memory-caps.nix ./ci-system.nix ./agents-system.nix ../cache.nix ./edge-system.nix ./desktop-system.nix ./guards-system.nix ./worker-caps-system.nix ./nix-build-kvm.nix ];

  nixpkgs.hostPlatform = lib.mkDefault (
    if cs.host.architecture == "aarch64" then "aarch64-linux" else "x86_64-linux"
  );
  system-manager.allowAnyDistro = true;
  nix.enable = true;

  # Agents bind sandbox homes from /tmp/cf-sandbox.*, and a bind mount inherits noexec, so keep /tmp
  # executable there while still hardening /var/tmp and core dumps.
  crewship.lockdown.tmpMounts.enable = lib.mkDefault startServices;
  crewship.lockdown.tmpMounts.tmpNoexec = lib.mkDefault (!(cs.on "agents"));

  # account: one account with its own group and bash, not in sudo unless explicitly requested.
  users.groups.${group} = { };
  users.users.${user} = {
    isNormalUser = true;
    uid = cs.host.uid;
    inherit group home;
    shell = cs.paths.bash;
    extraGroups = lib.optionals cs.host.userSudo [ cs.paths.sudoGroup ];
  };

  systemd.tmpfiles.rules =
    [ "d ${home} ${homeMode} ${user} ${group} -" ]
    # ':' prefix sets the mode only when creating a missing directory, preserving existing modes.
    ++ map (d: "d ${d} :0755 ${user} ${group} -") homeLayoutDirs
    ++ lib.optionals cs.lockdown.privateHomeAndTokens [
      "d ${home}/.config/crewship 0700 ${user} ${group} -"
      "z ${home}/.omp 0700 ${user} ${group} -"
      "z ${home}/.omp/antigravity-cli 0700 ${user} ${group} -"
      "z ${home}/.ssh 0700 ${user} ${group} -"
      "z ${home}/.gnupg 0700 ${user} ${group} -"
    ]
    ++ lib.optionals (startServices && enableLinger) [
      "f /var/lib/systemd/linger/${user} 0644 root root -"
    ]
    ++ lib.optionals (cs.on "agents" && !cs.nixos) [
      "L+ /usr/local/bin/sudo - root root - /etc/crewship/infinitary-sudo"
    ]
    ++ lib.optionals (dataDir != "") [
      "d ${dataDir}/cache :0700 ${user} ${group} -"
      "d ${dataDir}/.treehouse :0700 ${user} ${group} -"
      "d ${dataDir}/tmp :0700 ${user} ${group} -"
      "d ${dataDir}/downloads :0700 ${user} ${group} -"
    ]
    ++ lib.optionals boundedSyslog [
      "d ${dataDir}/host-logs 0755 root adm -"
      "d ${syslogDir} 2750 syslog adm -"
    ];

  # Base and development sets; the distro keeps kernel, libc, CA store, and -dev/-venv/GTK packages.
  # Area modules add their own daemon and runtime sets.
  environment.systemPackages =
    pkgSets.base
    ++ [ crewshipVerify gnuSha256sum ]
    ++ lib.optionals (cs.on "development") pkgSets.development;

  environment.etc =
    {
      "crewship/verify.json".source = verifyConfig;
      "crewship/ca-bundle.crt".source = caFile;
      "profile.d/60-crewship-trust.sh".text = ''
        # Managed by Crewship (Nix): emSign-free CA bundle for shells and Nix units.
        export SSL_CERT_FILE="${caFile}"
        export REQUESTS_CA_BUNDLE="${caFile}"
        export PIP_CERT="${caFile}"
        export PIP_USE_DEPRECATED="legacy-certs"
        case " ''${NODE_OPTIONS-}" in
          *" --no-use-system-ca --no-use-bundled-ca --use-openssl-ca") ;;
          *) NODE_OPTIONS="''${NODE_OPTIONS:+''${NODE_OPTIONS} }--no-use-system-ca --no-use-bundled-ca --use-openssl-ca" ;;
        esac
        export NODE_OPTIONS
      '';
    }
    // lib.optionalAttrs (cs.on "agents") {
      # Sudo ignores a sudoers file that is group- or world-writable, and an
      # earlier hand-added file can exist at this path, so own the mode and replace it.
      ${infinitarySudoers} = {
        source = infinitarySudoersFile;
        mode = "0440";
        replaceExisting = true;
      };
      "crewship/infinitary-sudo".source = infinitarySudo;
    }
    // lib.optionalAttrs startServices {
      "sysctl.d/60-agent-host.conf".source = agentSysctlFile;
    }
    // lib.optionalAttrs (startServices && cs.lockdown.sysctl) {
      "sysctl.d/98-crew-harden-2.conf".source = lockdownSysctlFile;
    };
  systemd.packages = [ units ];

  # Load agent host and lockdown sysctl settings at boot, whenever either file changes, and after apport restarts.
  systemd.services.crewship-sysctl = lib.mkIf startServices {
    description = "Load Crewship sysctl settings (Crewship managed)";
    wantedBy = [ "system-manager.target" ];
    # Starting UFW applies /etc/ufw/sysctl.conf, which sets log_martians to 0, and starting Ubuntu's apport sets
    # fs.suid_dumpable to 2, so these values go after both. Each apport package upgrade restarts apport.service,
    # and PartOf restarts this unit with it.
    after = [ "ufw.service" "apport.service" ];
    partOf = [ "apport.service" ];
    restartTriggers = [ agentSysctlFile ] ++ lib.optionals cs.lockdown.sysctl [ lockdownSysctlFile ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      ExecStart = pkgs.writeShellScript "crewship-sysctl-apply" ''
        set -eu
        ${pkgs.procps}/bin/sysctl -p /etc/sysctl.d/60-agent-host.conf
        ${lib.optionalString cs.lockdown.sysctl ''
          ${pkgs.procps}/bin/sysctl -p /etc/sysctl.d/98-crew-harden-2.conf
        ''}
      '';
    };
  };

  # Distrust compromised emSign roots (GHSA-6q48-6c7w-9gw2) before network tool use.
  systemd.services.crewship-ca-trust = lib.mkIf (startServices && !cs.nixos) {
    description = "Distrust compromised emSign CA roots (Crewship managed)";
    wantedBy = [ "system-manager.target" ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      ExecStart = "${caTrustScript}";
    };
  };

  # Bounded rsyslog action, AppArmor local policy, and logrotate cleanup on data_dir.
  systemd.services.crewship-syslog = lib.mkIf (startServices && boundedSyslog) {
    description = "Configure bounded rsyslog on data_dir (Crewship managed)";
    wantedBy = [ "system-manager.target" ];
    restartTriggers = [ syslogRotateSrc syslogConfigure ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      ExecStart = "${syslogConfigure}";
    };
  };

  # Post-switch verification unit; bootstrap.sh and crewship-pull run it after every switch and roll back on failure.
  # No RemainAfterExit so every `systemctl start crewship-verify.service` re-runs the checks fresh.
  # Include host sbin/bin in PATH so host tools (systemctl, runuser, ufw, nft, git) resolve under system-manager,
  # and the NixOS system profile and setuid wrappers, where a NixOS host keeps them.
  systemd.services.crewship-verify = {
    description = "Verify Crewship host state after switch (Crewship managed)";
    serviceConfig = {
      Type = "oneshot";
      Environment = "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/run/wrappers/bin:/run/current-system/sw/bin:${pkgs.coreutils}/bin:${pkgs.iproute2}/bin:${pkgs.git}/bin:${pkgs.nftables}/bin";
      ExecStart = "${crewshipVerify}/bin/crewship-verify --config /etc/crewship/verify.json";
    };
  };
}
