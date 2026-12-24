# Crewship container worker.
#
# This image is a repeatable, isolated, NON-ROOT worker and a provisioning smoke
# surface. It is deliberately NOT a native host:
#   * no systemd, no user manager, no `loginctl enable-linger`
#   * no SSH server, no Tailscale daemon, no XFCE/TigerVNC/noVNC desktop
#   * no host Docker socket, no host PID/network namespace, no credential binds
# Those live only on a real host switched to its Nix config with
# crewship.start_services=true. Inside this image the Crewship configuration sets
# start_services=false and disables the docker/tailscale/desktop profiles, so
# `./ship.sh switch` switches the account's home only (no systemd, so no
# system-manager) and then runs crewship-verify from the built system config.
#
# Base image: ubuntu:latest, the newest Ubuntu LTS, pulled from mirror.gcr.io
# (Google's Docker Hub mirror: the same official image, no anonymous pull
# limit). Nothing is pinned; the registry's content digests verify the layers
# that are pulled.
#
# Size, one line per step (3.7 GB -> 2.88 GB uncompressed; 1.21 GB -> 0.99 GB
# compressed):
#   1. Slim base: measured, NOT applied. ubuntu 113 MB, debian:stable-slim
#      86 MB, alpine 9 MB. Effect 0 MB: Crewship supports Ubuntu only,
#      and alpine (musl) breaks the glibc builds of node, bun and omp addons.
#   2. Multi-stage: applied. `builder` provisions and cleans up; `worker` is
#      separate. Compilers stay (rustc links with cc). 0 MB alone; it makes
#      step 5 possible.
#   3. Manifests before source: applied. pyproject.toml, uv.lock, onboard.sh and
#      scripts/provisions.py are copied before `COPY .`; the Dockerfile is kept
#      out of the context. Size 0. After a README edit the onboard layer is
#      cached; after a Dockerfile-only edit every builder layer is cached,
#      including the switch.
#   4. Lockfile installs: applied. Python uses `uv sync --locked`; every
#      toolchain comes from the Nix store at the versions flake.lock and
#      nix/pkgs/pins.json pin. 0 MB.
#   5. Final stage copies only built output: applied. `FROM scratch` +
#      `COPY --from=builder / /`. 3.7 GB -> 2.88 GB uncompressed, 1.21 GB ->
#      0.99 GB compressed. The same builder without this step is 2.25 GB
#      compressed.
#   6. Tight .dockerignore: applied. Context is 2.3 MB in 267 files; Dockerfile,
#      CHANGELOG.md, CONTRIBUTING.md, SETUP.md and install.sh are excluded.
#      About -70 KB.
#
# Build targets:
#   base     OS packages and the Crewship account only (no repository content)
#   builder  base + the provisioning run, its caches and its build-only files
#   worker   the builder's filesystem without them, as one layer; compose and CI
#            default
#   smoke    worker + tests/container-smoke.sh as CMD (behavior smoke)
#
# Distribution packages are intentionally not version-frozen: docs/security.md
# treats operating-system security updates as an OS responsibility rather than
# pinning a whole vulnerable package index. See docs/dependencies.md for tool
# release selection, download verification, and exceptions.

ARG UBUNTU_IMAGE=mirror.gcr.io/library/ubuntu:latest

FROM ${UBUNTU_IMAGE} AS base

ARG DEBIAN_FRONTEND=noninteractive
ARG CREWSHIP_USER=coder
ARG CREWSHIP_UID=1000
ARG CREWSHIP_GID=1000
ARG CREWSHIP_HOME=/home/coder
ARG CREWSHIP_WORKSPACE=/home/coder/Dev

# Prerequisites for: the uv bootstrap, the single-user Nix install
# (curl/ca-certificates/xz), the run-time tool steps (unzip), the
# development profile (rustup toolchains need a C toolchain and pkg-config),
# and the behavior smoke script (procps/iproute2/jq).
#
# This step first reads the Ubuntu archive as snapshot.ubuntu.com kept it an hour
# before the build, not from the archive.ubuntu.com and security.ubuntu.com
# mirrors. A mirror in mid-sync can serve an index that no longer matches its
# InRelease ("File has unexpected size ... Mirror sync in progress?"), and that
# failed this step. The hour lets an archive publication that was running at
# that time finish, so the snapshot no longer changes while apt reads it.
# `apt-get --snapshot` is no help: apt then downloads the mirrors' indexes as
# well. The snapshot sources live in a scratch directory for this step only,
# so the image keeps the regular sources and the live archive.
# snapshot.ubuntu.com answers only over HTTPS, and the base image has no CA
# store until this step installs ca-certificates, so the apt commands that use
# it skip the certificate check for that host alone. apt still checks the archive
# signature on each InRelease and the hashes of every index and package, as it
# does over the mirrors' plain HTTP. ports.ubuntu.com (arm64) has no snapshot
# service, so arm64 builds keep their sources.
#
# snapshot.ubuntu.com can be slow or answer 502 and 503 for longer than apt's
# own retries last. The step therefore tries it once, with a time limit, and
# then uses the image's regular sources, so only a failure of both at the same
# time fails the build. The limit covers only the downloads, because a stopped
# dpkg leaves packages half configured. --error-on=any makes a failed connection
# for an index an error; by default apt only warns, and the install can then
# pick an older version from the indexes that did arrive.
RUN set -eux; \
    snapshot="$(date -u -d '1 hour ago' +%Y%m%dT%H%M%SZ)"; \
    mkdir /tmp/snapshot-sources; \
    sed -E "s#^URIs: https?://(archive|security)\.ubuntu\.com/ubuntu/?\$#URIs: https://snapshot.ubuntu.com/ubuntu/${snapshot}/#" \
        /etc/apt/sources.list.d/ubuntu.sources > /tmp/snapshot-sources/ubuntu.sources; \
    apt_options="-o Dir::Etc::SourceParts=/tmp/snapshot-sources -o Acquire::https::snapshot.ubuntu.com::Verify-Peer=false"; \
    set -- \
        bash \
        build-essential \
        ca-certificates \
        curl \
        git \
        iproute2 \
        jq \
        less \
        libssl-dev \
        openssh-client \
        pkg-config \
        procps \
        python3 \
        rsync \
        python3-venv \
        sudo \
        tar \
        unzip \
        xz-utils \
        zstd; \
    if ! { timeout 300 apt-get ${apt_options} update --error-on=any \
        && timeout 300 apt-get ${apt_options} install -y --no-install-recommends --download-only "$@"; }; then \
        apt_options=; \
        apt-get update --error-on=any; \
    fi; \
    apt-get ${apt_options} install -y --no-install-recommends "$@"; \
    # Ubuntu 26.04 defaults to uutils coreutils. A host gets GNU sha256sum from its system-manager
    # generation, which a container has none of, and crewship-verify fails on the uutils one.
    # Only sha256sum moves, as on a host: swapping in coreutils-from-gnu would remove build-essential,
    # which depends on coreutils-from-uutils. 24.04 has no gnusha256sum and is GNU already.
    if [ -x /usr/bin/gnusha256sum ]; then ln -s /usr/bin/gnusha256sum /usr/local/bin/sha256sum; fi; \
    sha256sum --version | grep -q 'GNU coreutils'; \
    rm -rf /tmp/snapshot-sources /var/lib/apt/lists/*

# Ubuntu 24.04 ships an "ubuntu" account on uid/gid 1000. Release the id before
# claiming it for the Crewship user so uid/gid stay configurable and stable.
RUN set -eux; \
    if getent passwd "${CREWSHIP_UID}" >/dev/null; then \
        existing_user="$(getent passwd "${CREWSHIP_UID}" | cut -d: -f1)"; \
        if [ "${existing_user}" != "${CREWSHIP_USER}" ]; then \
            userdel -r "${existing_user}" >/dev/null 2>&1 || userdel "${existing_user}"; \
        fi; \
    fi; \
    if getent group "${CREWSHIP_GID}" >/dev/null; then \
        existing_group="$(getent group "${CREWSHIP_GID}" | cut -d: -f1)"; \
        if [ "${existing_group}" != "${CREWSHIP_USER}" ]; then groupdel "${existing_group}"; fi; \
    fi; \
    if ! getent group "${CREWSHIP_USER}" >/dev/null; then \
        groupadd --gid "${CREWSHIP_GID}" "${CREWSHIP_USER}"; \
    fi; \
    if ! getent passwd "${CREWSHIP_USER}" >/dev/null; then \
        useradd --create-home --home-dir "${CREWSHIP_HOME}" \
                --uid "${CREWSHIP_UID}" --gid "${CREWSHIP_GID}" \
                --shell /bin/bash "${CREWSHIP_USER}"; \
    fi; \
    install -d -o "${CREWSHIP_USER}" -g "${CREWSHIP_USER}" -m 0755 \
        "${CREWSHIP_HOME}/.local" \
        "${CREWSHIP_HOME}/.local/bin" \
        "${CREWSHIP_HOME}/.local/share" \
        "${CREWSHIP_HOME}/.local/state" \
        "${CREWSHIP_HOME}/.config" \
        "${CREWSHIP_HOME}/.cache" \
        "${CREWSHIP_WORKSPACE}" \
        /opt/crewship; \
    # Single-user Nix: the account owns /nix, since a container runs no nix-daemon.
    install -d -o "${CREWSHIP_USER}" -g "${CREWSHIP_USER}" -m 0755 /nix; \
    # sudo for the unprivileged Crewship user (the account's own apt installs). The
    # container publishes no ports by default, mounts no host socket and holds no host
    # credentials, so the blast radius of this sudoers entry is the container itself.
    # A real host keeps its own sudo policy; no Nix module writes this file.
    printf '%s ALL=(ALL) NOPASSWD:ALL\n' "${CREWSHIP_USER}" > /etc/sudoers.d/90-crewship; \
    chmod 0440 /etc/sudoers.d/90-crewship; \
    visudo -cf /etc/sudoers.d/90-crewship

ENV LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    CREWSHIP_USER=${CREWSHIP_USER} \
    CREWSHIP_HOME=${CREWSHIP_HOME} \
    HOME=${CREWSHIP_HOME} \
    USER=${CREWSHIP_USER} \
    CREWSHIP_WORKSPACE=${CREWSHIP_WORKSPACE} \
    CREWSHIP_ROOT=/opt/crewship \
    NIX_REMOTE=local \
    PATH=${CREWSHIP_HOME}/.local/bin:/nix/var/nix/profiles/default/bin:${CREWSHIP_HOME}/.cargo/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

# ---------------------------------------------------------------------------
# builder: provisioned through the repository's own CLI interfaces.
# ---------------------------------------------------------------------------
FROM base AS builder

ARG CREWSHIP_USER=coder
ARG CREWSHIP_HOME=/home/coder
ARG CREWSHIP_WORKSPACE=/home/coder/Dev
ARG CREWSHIP_CONFIG_FILE=blueprint/containers/crewship.container.yml

RUN set -eux; \
    printf 'role=worker\nsource=/opt/crewship\nuser=%s\nhome=%s\nworkspace=%s\nconfig=%s\nsystemd=absent\ntailscale=absent\ndesktop=absent\n' \
        "${CREWSHIP_USER}" "${CREWSHIP_HOME}" "${CREWSHIP_WORKSPACE}" "${CREWSHIP_CONFIG_FILE}" \
        > /etc/crewship-image; \
    chmod 0444 /etc/crewship-image

USER ${CREWSHIP_USER}
WORKDIR /opt/crewship

# Manifests before source: the locked Python environment depends only on these
# files, so a change elsewhere in the repository reuses this layer. Latest uv
# bootstrap + locked Python dependencies (no provisioning yet). The one uv
# lookup takes the same optional `github_token` secret as the switch.
COPY --chown=${CREWSHIP_USER}:${CREWSHIP_USER} pyproject.toml uv.lock onboard.sh /opt/crewship/
COPY --chown=${CREWSHIP_USER}:${CREWSHIP_USER} scripts/provisions.py /opt/crewship/scripts/
RUN --mount=type=secret,id=github_token,env=GITHUB_TOKEN \
    set -eux; bash ./onboard.sh

COPY --chown=${CREWSHIP_USER}:${CREWSHIP_USER} . /opt/crewship

# Executable bits are part of the interface: ./onboard.sh, ./ship.sh and the
# smoke scripts are invoked directly, including from a context that lost them.
RUN set -eux; chmod +x onboard.sh ship.sh tests/container-smoke.sh

# Schema validation through the repository's own validator.
RUN set -eux; ./ship.sh inspect --config "${CREWSHIP_CONFIG_FILE}"

# A valid document is not automatically the right document: this guard parses it
# and compares it with the live image account, then refuses any capability an
# ordinary container cannot host.
RUN set -eux; uv run --project . --locked python blueprint/containers/assert-image-config.py "${CREWSHIP_CONFIG_FILE}"

# Nix from the installer bootstrap.sh uses, with flakes and the fleet cache. A container runs no nix-daemon
# (--init none), so the account owns the store and runs Nix itself. Stopgap: a build container on a fleet host
# sometimes gets a non-TLS reply (curl 35, wrong version number), cause not found; --retry-all-errors retries it.
RUN set -eux; \
    curl -sSfL --retry 5 --retry-all-errors https://artifacts.nixos.org/nix-installer -o /tmp/nix-installer; \
    sudo sh /tmp/nix-installer install linux --init none --no-confirm \
        --extra-conf 'experimental-features = nix-command flakes' \
        --extra-conf 'extra-substituters = https://pub-e320d05b07bb4ef7a14eb2b68889e382.r2.dev' \
        --extra-conf 'extra-trusted-public-keys = crewship-nix-cache-1:ouFNR1IKQcR4oZ4UeI32Xc52pjdikveKCm5hiVNaJvw= crewship-nix-cache-2:nTks//ri3Ztbj2SOOSTmuknZLAekDhu22RSkPcozDVM='; \
    # The account builds without build users (NIX_REMOTE=local); a non-root store refuses a build-users-group.
    sudo sed -i 's/^build-users-group = .*/build-users-group =/' /etc/nix/nix.conf; \
    sudo chown -R "${CREWSHIP_USER}:${CREWSHIP_USER}" /nix; \
    rm /tmp/nix-installer

# The real switch: the home generation of the host flake ship.sh writes (every
# toolchain from the Nix store, omp included), then crewship-verify. The home's
# run-time steps (omp marketplace plugins, the Rust toolchain) read the optional
# `github_token` BuildKit secret; it is never an ARG, ENV, layer file or history
# entry.
RUN --mount=type=secret,id=github_token,env=GITHUB_TOKEN \
    set -eux; ./ship.sh switch --config "${CREWSHIP_CONFIG_FILE}"

# Size: files no worker process reads. The worker stage copies the filesystem
# without the layers, so what is deleted here is gone from the image.
#   * package-manager caches, the apt indexes (the next apt run refreshes them)
#     and rustup docs
#   * Nix store paths no generation reaches (build inputs the cache sent)
#   * Mesa's GPU driver and its LLVM (libgbm1, which chrome-headless-shell links,
#     depends on them, but libgbm loads the driver only to open a GPU device;
#     the shell renders with its own bundled SwiftShader).
#     `sudo apt-get install --reinstall mesa-libgallium libllvm21` restores them
# The Nix store keeps its bytes: a store path is read-only and its hash covers it.
RUN set -eux; \
    sudo rm -rf /var/lib/apt/lists/* /usr/lib/*/libLLVM*.so* /usr/lib/*/libgallium-*.so \
        /usr/lib/*/dri/*_drv_video.so /usr/lib/*/gbm/dri_gbm.so; \
    rm -rf "${CREWSHIP_HOME}/.npm" "${CREWSHIP_HOME}/.cache/uv" "${CREWSHIP_HOME}/.cache/nix" \
        "${CREWSHIP_HOME}/.bun/install/cache" "${CREWSHIP_HOME}/.cache/pip" \
        "${CREWSHIP_HOME}/.cargo/registry" "${CREWSHIP_HOME}/.cargo/git" \
        "${CREWSHIP_HOME}"/.rustup/toolchains/*/share/doc; \
    # No generation refers to the host flake's input sources, so the collection would delete them and every later
    # switch, plan or crewship-verify build in the worker would fetch them again from GitHub.
    /nix/var/nix/profiles/default/bin/nix flake archive --json "path:$CREWSHIP_ROOT/.local/host-flake" \
        | jq -r '.. | objects | .path? // empty' \
        | while read -r input; do \
            ln -sfn "$input" "/nix/var/nix/gcroots/crewship-$(basename "$input")"; \
        done; \
    /nix/var/nix/profiles/default/bin/nix-collect-garbage

# ---------------------------------------------------------------------------
# worker: the builder's final filesystem as one layer. A file a later builder
# step changed or deleted is stored once or not at all, instead of once per
# layer. FROM scratch inherits no configuration, so the base ENV is restated.
# ---------------------------------------------------------------------------
FROM scratch AS worker

ARG CREWSHIP_USER=coder
ARG CREWSHIP_HOME=/home/coder
ARG CREWSHIP_WORKSPACE=/home/coder/Dev
ARG CREWSHIP_CONFIG_FILE=blueprint/containers/crewship.container.yml

COPY --from=builder / /

ENV LANG=C.UTF-8 \
    LC_ALL=C.UTF-8 \
    CREWSHIP_USER=${CREWSHIP_USER} \
    CREWSHIP_HOME=${CREWSHIP_HOME} \
    HOME=${CREWSHIP_HOME} \
    USER=${CREWSHIP_USER} \
    CREWSHIP_WORKSPACE=${CREWSHIP_WORKSPACE} \
    CREWSHIP_ROOT=/opt/crewship \
    NIX_REMOTE=local \
    PATH=${CREWSHIP_HOME}/.local/bin:/nix/var/nix/profiles/default/bin:${CREWSHIP_HOME}/.cargo/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

USER ${CREWSHIP_USER}

ENV CREWSHIP_IMAGE=worker \
    CREWSHIP_CONFIG=/opt/crewship/${CREWSHIP_CONFIG_FILE}

LABEL org.opencontainers.image.title="crewship-worker" \
      org.opencontainers.image.description="Isolated non-root Crewship worker; no systemd, Tailscale or desktop." \
      org.opencontainers.image.source="https://github.com/i098/Crewship" \
      org.opencontainers.image.licenses="FSL-1.1-ALv2" \
      org.opencontainers.image.base.name="mirror.gcr.io/library/ubuntu:latest"

WORKDIR ${CREWSHIP_WORKSPACE}
CMD ["/bin/bash"]

# ---------------------------------------------------------------------------
# smoke: identical filesystem, runs the behavior smoke as its default command.
# ---------------------------------------------------------------------------
FROM worker AS smoke

ENV CREWSHIP_IMAGE=smoke

LABEL org.opencontainers.image.title="crewship-smoke" \
      org.opencontainers.image.description="Crewship worker image running tests/container-smoke.sh."

WORKDIR /opt/crewship
CMD ["/opt/crewship/tests/container-smoke.sh", "--in-container"]
