# Home-manager half of the desktop area: VNC/noVNC user units and scripts (desktop),
# and the fleet browser ladder (fleet-browsers: obscura, chrome, voxl, sync, gc, cookie seed, env).
{ lib, pkgs, cs, ... }:
let
  inherit (cs.doc) home;
  desktopOn = cs.on "desktop";
  fleetBrowsersOn = (cs.on "fleet_browsers") || (cs.on "fleet_guards");

  desktopCfg = cs.doc.desktop or { };
  display = desktopCfg.display or 1;
  novncPort = desktopCfg.novnc_port or 6080;
  geometry = desktopCfg.geometry or "1440x900";
  rfbPort = 5900 + display;
  vncDir = "${home}/.vnc";
  vncPasswordFile = "${vncDir}/passwd";
  vncChromeProfile = "${home}/.vnc-chrome-profile";
  novncWebRoot = "${pkgs.novnc}/share/webapps/novnc/";

  fleetBrowsersDir = "${home}/oss-fleet/browsers";
  userUnits = "${home}/.config/systemd/user";
  voxlWebPort = cs.vars.crewship_fleet_browser_voxl_web_port or 6913;

  obscuraPkg = cs.callPkg ../pkgs/obscura.nix { };
  voxlPkg = cs.callPkg ../pkgs/voxl.nix { };
  chromiumBin = "${pkgs.chromium}/bin/chromium";
  xvfbBin = "${pkgs.xorg.xorgserver}/bin/Xvfb";

  desktopStoreBins = lib.concatStringsSep ":" [
    "${pkgs.xfce.xfce4-session}/bin"
    "${pkgs.xfce.xfconf}/bin"
    "${pkgs.xfce.xfce4-settings}/bin"
    "${pkgs.xfce.xfwm4}/bin"
    "${pkgs.xfce.xfce4-panel}/bin"
    "${pkgs.xfce.xfdesktop}/bin"
    "${pkgs.xfce.xfce4-terminal}/bin"
    "${pkgs.dbus}/bin"
    "${pkgs.xorg.xrdb}/bin"
    "${pkgs.xorg.xauth}/bin"
    "${pkgs.xorg.xsetroot}/bin"
    "${pkgs.chromium}/bin"
    "/run/system-manager/sw/bin"
  ];

  desktopDataDirs = lib.concatStringsSep ":" [
    "${pkgs.xfce.xfconf}/share"
    "${pkgs.xfce.xfce4-session}/share"
    "${pkgs.xfce.xfce4-settings}/share"
    "${pkgs.xfce.xfwm4}/share"
    "${pkgs.xfce.xfce4-panel}/share"
    # On a host that ran the Ubuntu desktop, ~/.config keeps Ubuntu's panel layout, which names the
    # pulseaudio plugin. The panel loads a plugin only from the lib dir beside one of these share dirs.
    "${pkgs.xfce4-pulseaudio-plugin}/share"
    "${pkgs.xfce.xfdesktop}/share"
    "/run/system-manager/sw/share"
    "/usr/local/share:/usr/share"
  ];

  desktopConfigDirs = lib.concatStringsSep ":" [
    "${pkgs.xfce.xfce4-session}/etc/xdg"
    "${pkgs.xfce.xfce4-settings}/etc/xdg"
    "${pkgs.xfce.xfce4-panel}/etc/xdg"
    "/etc/xdg"
  ];

  desktopPath = "${desktopStoreBins}:%h/.nix-profile/bin:%h/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin";

  voxlPath = lib.concatStringsSep ":" [
    "${pkgs.xorg.xorgserver}/bin"
    "${pkgs.xfce.xfwm4}/bin"
    "${pkgs.chromium}/bin"
    "/run/system-manager/sw/bin"
    "%h/.nix-profile/bin"
    "%h/.local/bin:%h/.bun/bin"
    "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
  ];

  vncXstartup = ''
    #!/bin/sh
    # Crewship managed (Nix)
    export PATH="${desktopStoreBins}:$PATH"
    export XDG_DATA_DIRS="${desktopDataDirs}''${XDG_DATA_DIRS:+:$XDG_DATA_DIRS}"
    export XDG_CONFIG_DIRS="${desktopConfigDirs}''${XDG_CONFIG_DIRS:+:$XDG_CONFIG_DIRS}"
    unset SESSION_MANAGER
    unset DBUS_SESSION_BUS_ADDRESS
    if [ -r "$HOME/.Xresources" ]; then
        xrdb "$HOME/.Xresources"
    fi
    # Nix's dbus-launch reads /etc/dbus-1/session.conf by default, which Ubuntu does not have.
    exec dbus-launch --config-file=${pkgs.dbus}/share/dbus-1/session.conf --exit-with-session startxfce4
  '';

  vncChrome = ''
    #!/bin/sh
    # Crewship managed (Nix)
    set -eu
    PROFILE="${vncChromeProfile}"
    DISPLAY="''${DISPLAY:-:${toString display}}"
    export DISPLAY
    for arg in "$@"; do
        case "$arg" in
            --user-data-dir|--user-data-dir=*|--profile-directory|--profile-directory=*)
                echo "vnc-chrome: refusing $arg." >&2
                echo "vnc-chrome: this desktop drives exactly one profile, $PROFILE." >&2
                echo "vnc-chrome: for a non-persistent session use --incognito instead." >&2
                exit 64
                ;;
        esac
    done
    # Prefer existing /usr/bin/google-chrome so hosts with an established Chrome profile keep their logins.
    BROWSER=/usr/bin/google-chrome
    if [ ! -x "$BROWSER" ]; then
        BROWSER="${chromiumBin}"
    fi
    if [ ! -x "$BROWSER" ]; then
        echo "vnc-chrome: no Chrome or Chromium binary is installed." >&2
        exit 69
    fi
    if [ ! -d "$PROFILE" ]; then
        echo "vnc-chrome: $PROFILE is missing." >&2
        exit 69
    fi
    exec "$BROWSER" \
        --user-data-dir="$PROFILE" \
        --profile-directory=Default \
        --no-first-run \
        --no-default-browser-check \
        "$@"
  '';

  # Nix's TigerVNC vncserver script takes no -xstartup and needs the host's Xsession and a session desktop file,
  # so xinit runs Xvnc with the xstartup script. As vncserver does, each start gives the display a new cookie,
  # so only this account's clients can open it. The cookie goes to xauth on standard input, because other accounts can
  # read a process's arguments.
  vncStart = pkgs.writeShellScript "crewship-vnc-start" ''
    set -eu
    export XAUTHORITY="$HOME/.Xauthority"
    cookie=$(${pkgs.coreutils}/bin/od -An -N16 -tx1 /dev/urandom | ${pkgs.coreutils}/bin/tr -d ' \n')
    ${pkgs.xorg.xauth}/bin/xauth -q -f "$XAUTHORITY" source - <<EOF
    add :${toString display} . $cookie
    EOF
    exec ${pkgs.xinit}/bin/xinit ${vncDir}/xstartup -- ${pkgs.tigervnc}/bin/Xvnc :${toString display} -auth "$XAUTHORITY" -localhost -SecurityTypes VncAuth -rfbauth ${vncPasswordFile} -geometry ${geometry} -depth 24
  '';

  vncService = ''
    # Crewship managed (Nix)
    [Unit]
    Description=Crewship review desktop (TigerVNC :${toString display}, loopback only)
    Documentation=https://github.com/TigerVNC/tigervnc/wiki/Secure-your-connection
    ConditionPathExists=${vncPasswordFile}

    [Service]
    Type=simple
    Environment=PATH=${desktopPath}
    ExecStart=${vncStart}
    KillMode=control-group
    TimeoutStopSec=30
    Restart=on-failure
    RestartSec=5

    [Install]
    WantedBy=default.target
  '';

  novncService = ''
    # Crewship managed (Nix)
    [Unit]
    Description=Crewship noVNC bridge (127.0.0.1:${toString novncPort}, loopback only)
    Documentation=https://github.com/novnc/websockify
    Requires=crewship-vnc.service
    After=crewship-vnc.service

    [Service]
    Type=simple
    Environment=PATH=/run/system-manager/sw/bin:%h/.nix-profile/bin:%h/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
    ExecStart=${pkgs.python3Packages.websockify}/bin/websockify --web=${novncWebRoot} 127.0.0.1:${toString novncPort} 127.0.0.1:${toString rfbPort}
    Restart=on-failure
    RestartSec=5

    [Install]
    WantedBy=default.target
  '';

  obscuraService = ''
    # Crewship managed (Nix)
    [Unit]
    Description=Fleet browser tier 1 - Obscura CDP server on 127.0.0.1:9222 (Crewship managed)
    ConditionPathExists=${fleetBrowsersDir}/obscura

    [Service]
    Type=simple
    Environment=PATH=/run/system-manager/sw/bin:%h/.nix-profile/bin:%h/.local/bin:%h/.bun/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
    Environment=OBSCURA_ALLOW_PRIVATE_NETWORK=1
    ExecStartPre=/bin/mkdir -p %h/.fleet-browser/obscura
    ExecStart=${fleetBrowsersDir}/fleet-browser _run-obscura
    Restart=always
    RestartSec=3
    MemoryMax=3G
    Nice=2

    [Install]
    WantedBy=default.target
  '';

  chromeService = ''
    # Crewship managed (Nix)
    [Unit]
    Description=Fleet browser tier 2 - headless Chromium on 127.0.0.1:9522 (Crewship managed)
    ConditionPathExists=${fleetBrowsersDir}/fleet-browser

    [Service]
    Type=simple
    Environment=PATH=${voxlPath}
    ExecStart=/bin/sh -c 'if [ ! -x /usr/bin/google-chrome ]; then export FLEET_CHROME_BIN=${chromiumBin}; fi; exec ${fleetBrowsersDir}/fleet-browser _run-chrome'
    Restart=on-failure
    RestartSec=5
    MemoryMax=4G
  '';

  voxlService = ''
    # Crewship managed (Nix)
    [Unit]
    Description=Fleet browser tier 3 - voxl display with headed Chromium on 127.0.0.1:9523 (Crewship managed)
    ConditionPathExists=${fleetBrowsersDir}/fleet-browser
    ConditionPathExists=${fleetBrowsersDir}/voxl
    ConditionPathExists=${xvfbBin}

    [Service]
    Type=simple
    Environment=PATH=${voxlPath}
    Environment=VOXL_WEB_PORT=${toString voxlWebPort}
    ExecStartPre=${fleetBrowsersDir}/fleet-browser _wait-jar
    ExecStart=/bin/sh -c 'if [ ! -x /usr/bin/google-chrome ]; then export FLEET_CHROME_BIN=${chromiumBin}; fi; exec ${fleetBrowsersDir}/fleet-browser _run-voxl'
    Restart=on-failure
    RestartSec=5
    TimeoutStartSec=180
    MemoryMax=4G
  '';

  syncService = ''
    # Crewship managed (Nix)
    [Unit]
    Description=Fleet browser session sync - converge cookies across live tiers (Crewship managed)
    ConditionPathExists=${fleetBrowsersDir}/cookie-sync.ts

    [Service]
    Type=oneshot
    Environment=PATH=/run/system-manager/sw/bin:%h/.nix-profile/bin:%h/.local/bin:%h/.bun/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
    ExecStart=${fleetBrowsersDir}/fleet-browser sync
    TimeoutStartSec=120
  '';

  syncTimer = ''
    # Crewship managed (Nix)
    [Unit]
    Description=Fleet browser session sync every 2 min (Crewship managed)

    [Timer]
    OnBootSec=2min
    OnUnitActiveSec=2min
    Unit=fleet-browser-sync.service

    [Install]
    WantedBy=timers.target
  '';

  gcService = ''
    # Crewship managed (Nix)
    [Unit]
    Description=Fleet browser gc - stop fallback tiers idle >= 30 min (Crewship managed)
    ConditionPathExists=${fleetBrowsersDir}/fleet-browser

    [Service]
    Type=oneshot
    Environment=PATH=/run/system-manager/sw/bin:%h/.nix-profile/bin:%h/.local/bin:%h/.bun/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
    ExecStart=${fleetBrowsersDir}/fleet-browser gc
    TimeoutStartSec=120
  '';

  gcTimer = ''
    # Crewship managed (Nix)
    [Unit]
    Description=Fleet browser gc every 5 min (Crewship managed)

    [Timer]
    OnBootSec=5min
    OnUnitActiveSec=5min
    Unit=fleet-browser-gc.service

    [Install]
    WantedBy=timers.target
  '';
in
{
  home.packages = lib.optionals fleetBrowsersOn [ obscuraPkg voxlPkg ];

  home.file =
    lib.optionalAttrs desktopOn {
      ".vnc/xstartup" = {
        text = vncXstartup;
        executable = true;
      };
      ".local/bin/vnc-chrome" = {
        text = vncChrome;
        executable = true;
      };
      ".config/systemd/user/crewship-vnc.service".text = vncService;
      ".config/systemd/user/crewship-novnc.service".text = novncService;
      ".config/systemd/user/default.target.wants/crewship-vnc.service".source =
        cs.mkLink "crewship-vnc" "${userUnits}/crewship-vnc.service";
      ".config/systemd/user/default.target.wants/crewship-novnc.service".source =
        cs.mkLink "crewship-novnc" "${userUnits}/crewship-novnc.service";
    }
    // lib.optionalAttrs fleetBrowsersOn {
      "oss-fleet/browsers/obscura".source = "${obscuraPkg}/bin/obscura";
      "oss-fleet/browsers/obscura-worker".source = "${obscuraPkg}/bin/obscura-worker";
      "oss-fleet/browsers/voxl".source = "${voxlPkg}/bin/voxl";
      "oss-fleet/browsers/fleet-browser" = {
        source = ../../blueprint/fleet/browsers/fleet-browser;
        executable = true;
      };
      "oss-fleet/browsers/api-anything-fleet" = {
        source = ../../blueprint/fleet/browsers/api-anything-fleet;
        executable = true;
      };
      "oss-fleet/browsers/chrome-devtools-axi" = {
        source = ../../blueprint/fleet/browsers/chrome-devtools-axi;
        executable = true;
      };
      "oss-fleet/browsers/cookie-sync.ts".source = ../../blueprint/fleet/browsers/cookie-sync.ts;
      "oss-fleet/browsers/use-notice.ts".source = ../../blueprint/fleet/browsers/use-notice.ts;
      "oss-fleet/browsers/geonode-proxy.py" = {
        source = ../../blueprint/fleet/browsers/geonode-proxy.py;
        executable = true;
      };
      "oss-fleet/browsers/env.sh".source = ../../blueprint/fleet/browsers/env.sh;
      ".config/systemd/user/fleet-browser-obscura.service".text = obscuraService;
      ".config/systemd/user/fleet-browser-chrome.service".text = chromeService;
      ".config/systemd/user/fleet-browser-voxl.service".text = voxlService;
      ".config/systemd/user/fleet-browser-sync.service".text = syncService;
      ".config/systemd/user/fleet-browser-sync.timer".text = syncTimer;
      ".config/systemd/user/fleet-browser-gc.service".text = gcService;
      ".config/systemd/user/fleet-browser-gc.timer".text = gcTimer;
      ".config/systemd/user/default.target.wants/fleet-browser-obscura.service".source =
        cs.mkLink "fleet-browser-obscura" "${userUnits}/fleet-browser-obscura.service";
      ".config/systemd/user/default.target.wants/fleet-browser-voxl.service".source =
        cs.mkLink "fleet-browser-voxl" "${userUnits}/fleet-browser-voxl.service";
      ".config/systemd/user/timers.target.wants/fleet-browser-sync.timer".source =
        cs.mkLink "fleet-browser-sync" "${userUnits}/fleet-browser-sync.timer";
      ".config/systemd/user/timers.target.wants/fleet-browser-gc.timer".source =
        cs.mkLink "fleet-browser-gc" "${userUnits}/fleet-browser-gc.timer";
    };

  # Home Manager owns ~/.profile and ~/.bashrc (programs.bash in base.nix links them into the read-only
  # store), so the browser defaults are sourced from there: an activation rewrite of either file replaced the
  # store link with a plain file. mkBefore keeps the line first, so later lines can override its defaults.
  programs.bash = lib.mkIf fleetBrowsersOn (
    let
      line = ''
        . "${fleetBrowsersDir}/env.sh" 2>/dev/null
      '';
    in
    {
      profileExtra = lib.mkBefore line;
      bashrcExtra = lib.mkBefore line;
    }
  );

  home.activation =
    lib.optionalAttrs desktopOn {
      crewshipDesktopDirs = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
        if [ -z "''${DRY_RUN:-}" ]; then
          run mkdir -p "${vncDir}" "${vncChromeProfile}"
          run chmod 0700 "${vncDir}" "${vncChromeProfile}"
        fi
      '';
    }
    // lib.optionalAttrs fleetBrowsersOn {
      crewshipFleetBrowserSeed = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
        if [ -z "''${DRY_RUN:-}" ]; then
          run mkdir -p "${home}/.fleet-browser"
          if [ ! -f "${home}/.fleet-browser/cookies.json" ]; then
            printf '{}\n' > "${home}/.fleet-browser/cookies.json"
            chmod 0600 "${home}/.fleet-browser/cookies.json"
          fi
        fi
      '';
    };
}
