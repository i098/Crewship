# Nixpkgs package sets for every host (base, development) and for the areas that import
# the sets they own (docker, tailscale, fleet browsers).
pkgs: with pkgs; {
  base = [
    curl
    git
    gcc
    gnupg
    jq
    gnutar
    unzip
    xz
    zstd
    procps
    ripgrep
    bubblewrap
    acl
    python3
    openssl
    rsync
    mosh
    zoxide
  ];

  development = [
    pkg-config
    cmake
    mold
  ];

  docker = [
    docker
    docker-compose
  ];

  desktop = [
    xfce.xfce4-session
    xfce.xfconf
    xfce.xfce4-settings
    xfce.xfwm4
    xfce.xfce4-panel
    xfce.xfdesktop
    xfce.xfce4-terminal
    dbus
    xorg.xauth
    xorg.xrdb
    xorg.xsetroot
    dejavu_fonts
    tigervnc
    novnc
    python3Packages.websockify
    iproute2
  ];

  tailscale = [
    tailscale
  ];

  voxlRuntime = [
    xorg.xorgserver
    xfce.xfwm4
  ];
}
