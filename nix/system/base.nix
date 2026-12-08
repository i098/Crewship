# Every host: the crew account, linger, the base packages, the cache, and the system half of the rendered tasks
# (account.yml system part, packages.yml, syslog.yml). Run-time steps are listed in the render's `unported` file.
{ lib, pkgs, cs, ... }:
let
  inherit (cs.doc) user home;
  files = "${cs.render "system" "/" home}/files";
  # The rendered /etc files outside /etc/systemd/system, which system-manager owns as one directory.
  etcFiles = lib.filter (p: !lib.hasPrefix "systemd/system/" p)
    (map (p: builtins.unsafeDiscardStringContext (lib.removePrefix "${files}/etc/" (toString p)))
      (lib.optionals (builtins.pathExists "${files}/etc") (lib.filesystem.listFilesRecursive "${files}/etc")));
  units = pkgs.runCommand "crewship-render-system-units" { } ''
    mkdir -p $out/lib/systemd/system
    if [ -d ${files}/etc/systemd/system ]; then cp -a ${files}/etc/systemd/system/. $out/lib/systemd/system/; fi
  '';
in
{
  imports = [ ./host.nix ../cache.nix ];

  nixpkgs.hostPlatform = lib.mkDefault "x86_64-linux";
  system-manager.allowAnyDistro = true;
  nix.enable = true;
  crewship.rendered = files;

  # account.yml: one account with its own group and bash, not in sudo; lingering so the user units run without a login.
  users.groups.${user} = { };
  users.users.${user} = { isNormalUser = true; group = user; inherit home; shell = "/bin/bash"; };
  systemd.tmpfiles.rules = [
    "d ${home} 0750 ${user} ${user} -"
    "f /var/lib/systemd/linger/${user} 0644 root root -"
  ];

  # packages.yml base set; the distro keeps its kernel, libc, CA store and the -dev, -venv and GTK packages.
  environment.systemPackages = with pkgs; [
    curl git gcc gnupg jq gnutar unzip xz zstd procps ripgrep bubblewrap acl python3 openssl rsync mosh zoxide
  ];

  environment.etc = lib.genAttrs etcFiles (p: { source = "${files}/etc/${p}"; });
  systemd.packages = [ units ];
  # The Ansible `load agent host sysctl` handler, run again when the file changes.
  systemd.services.crewship-sysctl = lib.mkIf (lib.elem "sysctl.d/60-agent-host.conf" etcFiles) {
    description = "Load the agent host sysctl settings (Crewship managed)";
    wantedBy = [ "system-manager.target" ];
    restartTriggers = [ "${files}/etc/sysctl.d/60-agent-host.conf" ];
    serviceConfig = { Type = "oneshot"; RemainAfterExit = true; ExecStart = "${pkgs.procps}/bin/sysctl -p /etc/sysctl.d/60-agent-host.conf"; };
  };
}
