# Home-manager half of the edge area: password gateway + Cloudflare Quick Tunnel (gateway),
# optional `ssh mac` key + Host block (mac_ssh), and optional Dia cookie sync (dia_cookies).
{ lib, pkgs, config, cs, ... }:
let
  inherit (cs.doc) user home;
  gatewayOn = cs.on "gateway";
  macSsh = cs.doc.mac_ssh or null;
  diaCookiesOn = macSsh != null && (macSsh.dia_cookies or false);

  localBin = "${home}/.local/bin";
  userUnits = "${home}/.config/systemd/user";
  gatewayScript = "${localBin}/crewship-gateway";
  gatewayPort = 20240;
  gatewayMetrics = "127.0.0.1:20241";
  allowHours = (cs.doc.gateway or { }).allow_hours or 24;
  # Keep the documented key path (~/.ssh/id_ed25519_mac) so existing `ssh mac` trust is preserved.
  macSshKey = "${home}/.ssh/id_ed25519_mac";
  diaCookiesBin = "${localBin}/dia-cookies";
  # dia-cookies encrypts with cryptography.fernet, which the host python3 need not have, so both the timer and a
  # hand-run `dia-cookies list|get|import-fleet` start it with this Python.
  diaCookiesPython = pkgs.python3.withPackages (p: [ p.cryptography ]);
  diaCookiesScript = pkgs.runCommand "dia-cookies" { } ''
    substitute ${../../tools/dia-cookies/dia-cookies} $out \
      --replace-fail "#!/usr/bin/env python3" "#!${diaCookiesPython}/bin/python3"
    chmod +x $out
  '';
  tailnetIp = if cs.host.tailnetAddress != null then cs.host.tailnetAddress else "<this host tailnet IP>";

  cloudflaredPkg = cs.callPkg ../pkgs/cloudflared.nix { };

  gatewayService = ''
    # Crewship managed (Nix)
    # Password gateway (docs/gateway.md): one password, then the visitor's address is
    # allowed for ${toString allowHours} h. It listens on 127.0.0.1:${toString gatewayPort} only;
    # crewship-tunnel.service is its one remote client.

    [Unit]
    Description=Crewship password gateway on 127.0.0.1:${toString gatewayPort} (Crewship managed)

    [Service]
    Type=simple
    Environment=PATH=/usr/local/bin:/usr/bin:/bin
    Environment=CREWSHIP_GATEWAY_PORT=${toString gatewayPort}
    Environment=CREWSHIP_TUNNEL_METRICS=${gatewayMetrics}
    Environment=ALLOW_HOURS=${toString allowHours}
    ExecStart=${pkgs.python3}/bin/python3 ${gatewayScript} serve
    Restart=always
    RestartSec=2

    [Install]
    WantedBy=default.target
  '';

  tunnelService = ''
    # Crewship managed (Nix)
    # Cloudflare Quick Tunnel (docs/gateway.md): a random https://*.trycloudflare.com
    # address, no Cloudflare account. Its only origin is the gateway, so it exposes
    # nothing when the gateway is down.

    [Unit]
    Description=Cloudflare Quick Tunnel to the Crewship gateway (Crewship managed)
    Wants=crewship-gateway.service
    After=crewship-gateway.service network-online.target

    [Service]
    Type=simple
    ExecStart=${cloudflaredPkg}/bin/cloudflared tunnel --config /dev/null --no-autoupdate --metrics ${gatewayMetrics} --url http://127.0.0.1:${toString gatewayPort}
    Restart=always
    RestartSec=5

    [Install]
    WantedBy=default.target
  '';

  diaCookiesService = ''
    # Crewship managed (Nix)

    [Unit]
    Description=Export Dia cookies per profile, encrypted (Crewship managed)

    [Service]
    Type=oneshot
    ExecStart=${diaCookiesBin} refresh
    SuccessExitStatus=3
    Nice=10
    UMask=0077
  '';

  diaCookiesTimer = ''
    # Crewship managed (Nix)

    [Unit]
    Description=Refresh the Dia cookie export every 30 minutes (Crewship managed)

    [Timer]
    OnBootSec=2min
    OnUnitActiveSec=30min
    Persistent=true

    [Install]
    WantedBy=timers.target
  '';
in
{
  home.packages = lib.optionals gatewayOn [ cloudflaredPkg ];

  home.file =
    lib.optionalAttrs gatewayOn {
      ".local/bin/crewship-gateway" = {
        source = ../../blueprint/maintenance/crewship-gateway;
        executable = true;
      };
      ".config/systemd/user/crewship-gateway.service".text = gatewayService;
      ".config/systemd/user/crewship-tunnel.service".text = tunnelService;
      ".config/systemd/user/default.target.wants/crewship-gateway.service".source =
        cs.mkLink "crewship-gateway" "${userUnits}/crewship-gateway.service";
      ".config/systemd/user/default.target.wants/crewship-tunnel.service".source =
        cs.mkLink "crewship-tunnel" "${userUnits}/crewship-tunnel.service";
    }
    // lib.optionalAttrs diaCookiesOn {
      ".local/bin/dia-cookies".source = diaCookiesScript;
      ".config/systemd/user/dia-cookies.service".text = diaCookiesService;
      ".config/systemd/user/dia-cookies.timer".text = diaCookiesTimer;
      ".config/systemd/user/timers.target.wants/dia-cookies.timer".source =
        cs.mkLink "dia-cookies" "${userUnits}/dia-cookies.timer";
    };

  home.activation =
    lib.optionalAttrs gatewayOn {
      crewshipGatewayPassword = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
        if [ -z "''${DRY_RUN:-}" ]; then
          pw_path=$(${pkgs.python3}/bin/python3 "${gatewayScript}" password --if-missing)
          if [ -n "$pw_path" ]; then
            echo "Crewship gateway initial password written to: $pw_path"
          fi
        fi
      '';
    }
    // lib.optionalAttrs (!gatewayOn && cs.doc.start_services) {
      # Turning profiles.gateway off must stop any running tunnel and gateway immediately (docs/gateway.md);
      # start_services false allows no systemd call (CONTRIBUTING.md).
      crewshipGatewayStop = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
        xdg_runtime="''${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
        if [ -z "''${DRY_RUN:-}" ] && [ -S "$xdg_runtime/bus" ]; then
          export XDG_RUNTIME_DIR="$xdg_runtime"
          ${config.systemd.user.systemctlPath} --user stop crewship-tunnel.service crewship-gateway.service 2>/dev/null || true
        fi
      '';
    }
    // lib.optionalAttrs (macSsh != null) {
      crewshipMacSsh = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
        if [ -z "''${DRY_RUN:-}" ]; then
          run mkdir -p "${home}/.ssh"
          run chmod 0700 "${home}/.ssh"
          if [ ! -f "${macSshKey}" ]; then
            run ${pkgs.openssh}/bin/ssh-keygen -q -t ed25519 -N "" \
              -C "${user}@$(hostname) crewship mac" -f "${macSshKey}"
          fi
          ${pkgs.python3}/bin/python3 - "${home}/.ssh/config" \
            ${lib.escapeShellArg (macSsh.host or "")} \
            ${lib.escapeShellArg (macSsh.user or "")} \
            ${lib.escapeShellArg macSshKey} <<'PY'
import os, pathlib, re, sys
cfg_path, host, ssh_user, key_path = pathlib.Path(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]
begin = "# BEGIN crewship Host mac"
end = "# END crewship Host mac"
block = (
    f"{begin}\n"
    f"Host mac\n"
    f"  HostName {host}\n"
    f"  User {ssh_user}\n"
    f"  IdentityFile {key_path}\n"
    f"  IdentitiesOnly yes\n"
    f"  ConnectTimeout 5\n"
    f"{end}\n"
)
existing = cfg_path.read_text(encoding="utf-8") if cfg_path.exists() else ""
pattern = re.compile(rf"{re.escape(begin)}\n.*?{re.escape(end)}\n?", re.S)
rest = pattern.sub("", existing)
new_text = block + rest
if new_text != existing:
    tmp = cfg_path.with_suffix(".crewship.tmp")
    tmp.write_text(new_text, encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(cfg_path)
PY
          if [ -f "${macSshKey}.pub" ]; then
            pub=$(cat "${macSshKey}.pub")
            printf 'from="%s" %s\n' ${lib.escapeShellArg tailnetIp} "$pub" > "${macSshKey}.authorized_keys.tmp"
            chmod 0644 "${macSshKey}.authorized_keys.tmp"
            mv -f "${macSshKey}.authorized_keys.tmp" "${macSshKey}.authorized_keys"
          fi
        fi
      '';
    };
}
