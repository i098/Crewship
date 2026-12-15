# Nixpkgs equivalents for the apt package sets in blueprint/ansible/group_vars/all/packages.yml,
# docker.yml, tailscale.yml, and fleet-browsers.yml.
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
    gtk3
  ];

  headlessBrowser = [
    xorg.libXcomposite
    xorg.libXdamage
    xorg.libXfixes
    xorg.libXrandr
    alsa-lib
    atk
    at-spi2-atk
    at-spi2-core
    mesa
    nss
    nspr
    libxkbcommon
    dejavu_fonts
  ];

  chat = [
    libGL
    pipewire
    libva
  ];

  development = [
    gcc
    gnumake
    pkg-config
    openssl.dev
    python3
    cmake
    mold
  ];

  docker = [
    docker
    docker-compose
  ];

  desktop = [
    xfce.xfwm4
    xfce.xfce4-terminal
    dbus
    xorg.xauth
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

  voxlBuild = [
    clang
    pkg-config
    x264
    libyuv
    libopus
    libpulseaudio
    xorg.libxcb
    esbuild
  ];
}
