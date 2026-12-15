# Every host: the crew account, linger, base and development packages, cache, lockdown options,
# bounded syslog on data_dir, CA distrust, crewship-verify unit, and the system half of still-unported tasks.
{ lib, pkgs, cs, ... }:
let
  inherit (cs.doc) user home workspace;
  group = cs.host.group;
  dataDir = cs.doc.data_dir;
  dataMount = cs.host.dataMount;
  startServices = cs.doc.start_services;
  enableLinger = cs.doc.enable_linger;
  crewshipVerify = pkgs.callPackage ../pkgs/crewship-verify.nix { };

  files = "${cs.render "system" "/" home}/files";
  # The rendered /etc files outside /etc/systemd/system, which system-manager owns as one directory.
  etcFiles = lib.filter (p: !lib.hasPrefix "systemd/system/" p)
    (map (p: builtins.unsafeDiscardStringContext (lib.removePrefix "${files}/etc/" (toString p)))
      (lib.optionals (builtins.pathExists "${files}/etc") (lib.filesystem.listFilesRecursive "${files}/etc")));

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
  syslogRotate = pkgs.writeShellScript "crewship-syslog-rotate" ''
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
    if [ "$changed" = 1 ] && command -v update-ca-certificates >/dev/null 2>&1; then
      update-ca-certificates --fresh
    fi
  '';

  expectedUserUnits =
    [ "rex.socket" ]
    ++ lib.optionals (cs.on "agents" && (cs.doc.browser_prune.enabled or true)) [ "chrome-autoprune.timer" ]
    ++ lib.optionals (cs.on "desktop") [ "crewship-vnc.service" "crewship-novnc.service" ]
    ++ lib.optionals (cs.doc ? board) [ "crewboard.service" ];

  verifyConfig = pkgs.writeText "crewship-verify.json" (builtins.toJSON {
    inherit user group home workspace;
    uid = cs.host.uid;
    data_dir = dataDir;
    start_services = startServices;
    manage_profile_path = cs.host.manageProfilePath;
    lockdown_private_home = cs.lockdown.privateHomeAndTokens;
    lockdown_sysctl = cs.lockdown.sysctl;
    profiles = {
      agents = cs.on "agents";
      desktop = cs.on "desktop";
      docker = cs.on "docker";
      firstmate = cs.on "firstmate";
      gateway = cs.on "gateway";
      browser_prune_enabled = cs.doc.browser_prune.enabled or true;
    };
    desktop_novnc_port = cs.doc.desktop.novnc_port or 6080;
    desktop_vnc_rfb_port = 5900 + (cs.doc.desktop.display or 1);
    expected_user_units = expectedUserUnits;
    expected_paths = [
      "${home}/.local/bin/btop"
      "${home}/.config/btop/btop.conf"
      "${home}/.local/bin/crewship"
      "${home}/.config/crewship/schedules.json"
    ];
  });

  units = pkgs.runCommand "crewship-render-system-units" { } ''
    mkdir -p $out/lib/systemd/system
    if [ -d ${files}/etc/systemd/system ]; then cp -a ${files}/etc/systemd/system/. $out/lib/systemd/system/; fi
    ${lib.optionalString (dataDir != "") ''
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

  homeMode = if cs.lockdown.privateHomeAndTokens then "0700" else "0750";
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
  imports = [ ./host.nix ../cache.nix ];

  nixpkgs.hostPlatform = lib.mkDefault (
    if lib.elem cs.host.architecture [ "aarch64" "arm64" ] then "aarch64-linux" else "x86_64-linux"
  );
  system-manager.allowAnyDistro = true;
  nix.enable = true;
  crewship.rendered = files;

  # account.yml: one account with its own group and bash, not in sudo unless explicitly requested.
  users.groups.${group} = { };
  users.users.${user} = {
    isNormalUser = true;
    uid = cs.host.uid;
    inherit group home;
    shell = "/bin/bash";
    extraGroups = lib.optionals cs.host.userSudo [ "sudo" ];
  };

  systemd.tmpfiles.rules =
    [ "d ${home} ${homeMode} ${user} ${group} -" ]
    ++ map (d: "d ${d} 0755 ${user} ${group} -") homeLayoutDirs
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
    ++ lib.optionals (dataDir != "") [
      "d ${dataDir}/cache 0700 ${user} ${group} -"
      "d ${dataDir}/.treehouse 0700 ${user} ${group} -"
      "d ${dataDir}/tmp 0700 ${user} ${group} -"
      "d ${dataDir}/downloads 0700 ${user} ${group} -"
      "d ${dataDir}/host-logs 0755 root adm -"
      "d ${syslogDir} 2750 syslog adm -"
    ];

  # packages.yml base and development sets; distro keeps kernel, libc, CA store, and -dev/-venv/GTK packages.
  environment.systemPackages = with pkgs; [
    curl git gcc gnupg jq gnutar unzip xz zstd procps ripgrep bubblewrap acl python3 openssl rsync mosh zoxide
    crewshipVerify
  ] ++ lib.optionals (cs.on "development") [
    pkg-config cmake mold
  ];

  environment.etc =
    lib.genAttrs etcFiles (p: { source = "${files}/etc/${p}"; })
    // {
      "crewship/verify.json".source = verifyConfig;
    }
    // lib.optionalAttrs startServices {
      "sysctl.d/60-agent-host.conf".source = agentSysctlFile;
    }
    // lib.optionalAttrs (startServices && cs.lockdown.sysctl) {
      "sysctl.d/98-crew-harden-2.conf".source = lockdownSysctlFile;
    }
    // lib.optionalAttrs (dataDir != "") {
      "crewship/syslog-rotate".source = syslogRotate;
    };

  systemd.packages = [ units ];

  # Load agent host and lockdown sysctl settings whenever either file changes.
  systemd.services.crewship-sysctl = lib.mkIf startServices {
    description = "Load Crewship sysctl settings (Crewship managed)";
    wantedBy = [ "system-manager.target" ];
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
  systemd.services.crewship-ca-trust = lib.mkIf startServices {
    description = "Distrust compromised emSign CA roots (Crewship managed)";
    wantedBy = [ "system-manager.target" ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
      ExecStart = "${caTrustScript}";
    };
  };

  # Post-switch verification unit; bootstrap.sh and crewship-pull run it after every switch and roll back on failure.
  # No RemainAfterExit so every `systemctl start crewship-verify.service` re-runs the checks fresh.
  systemd.services.crewship-verify = {
    description = "Verify Crewship host state after switch (Crewship managed)";
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${crewshipVerify}/bin/crewship-verify --config /etc/crewship/verify.json";
    };
  };
}
