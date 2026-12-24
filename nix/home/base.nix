# Native home-manager module for the ported base task files:
# account.yml (shell profile blocks, environment.d, bulk defaults, cargo seed), tools.yml (cli, schedules, tui wrappers,
# blaze link), btop.yml (launcher and config), nvim.yml (first-write LazyVim seed), and omp_models.yml (models.yml merge).
{ lib, pkgs, config, cs, ... }:
let
  inherit (cs.doc) home workspace;
  dataDir = cs.doc.data_dir;
  uid = cs.host.uid;
  localBin = "${home}/.local/bin";
  shareDir = "${home}/.local/share/crewship";
  firstmateDir = "${workspace}/firstmate";
  arch = cs.host.architecture;

  caBundle = pkgs.callPackage ../pkgs/ca-bundle.nix { };
  caFile = "${caBundle}/etc/ssl/certs/ca-bundle.crt";

  trustEnv = {
    SSL_CERT_FILE = caFile;
    REQUESTS_CA_BUNDLE = caFile;
    PIP_CERT = caFile;
    PIP_USE_DEPRECATED = "legacy-certs";
  };
  blazeCacheEnv = {
    BLAZE_CACHE_MAX = "20G";
    BLAZE_STORE_MAX_GB = "12";
  };
  managedShellEnv = lib.optionalAttrs (cs.on "agents") {
    CHROME_DEVTOOLS_AXI_MCP_PATH = "${localBin}/chrome-devtools-mcp";
    API_ANYTHING_HOME = "${home}/.local/state/crewship/api-anything";
    API_ANYTHING_BROWSER_ROOTS = "[]";
    FM_OMP_ARM_READY_TIMEOUT_MS = "45000";
    FM_WATCH_ARM_RETIRE_TIMEOUT_MS = "10000";
  };
  sccacheEnv = lib.optionalAttrs (dataDir != "" && cs.on "development") {
    RUSTC_WRAPPER = "sccache";
    SCCACHE_DIR = "${dataDir}/cache/sccache";
    SCCACHE_CACHE_SIZE = "20G";
    CARGO_INCREMENTAL = "0";
  };
  dataCacheEnv = lib.optionalAttrs (dataDir != "") ({
    DENO_DIR = "${dataDir}/cache/deno";
    BUN_RUNTIME_TRANSPILER_CACHE_PATH = "${dataDir}/cache/bun-transpiler";
    TMPDIR = "${dataDir}/tmp";
    TMP = "${dataDir}/tmp";
    TEMP = "${dataDir}/tmp";
  } // sccacheEnv);
  boardEnv = lib.optionalAttrs (cs.doc ? board) {
    CREWBOARD_SOCKET = "/run/user/${toString uid}/crewboard.sock";
  };

  renderEnvFile = attrs:
    lib.concatStringsSep "\n" (lib.mapAttrsToList (k: v: "${k}=${v}") attrs) + "\n";
  renderDefaultEnvFile = attrs:
    lib.concatStringsSep "\n" (lib.mapAttrsToList (k: v: "${k}=\${${k}:-${v}}") attrs) + "\n";
  renderDefaultShellExports = attrs:
    lib.concatStringsSep "\n" (lib.mapAttrsToList (k: v: ''export ${k}="''${${k}:-${v}}"'') attrs) + "\n";

  tuis = [
    { dir = "usage-tui"; bin = "usage-tui"; }
    { dir = "crewboard-tui"; bin = "crewboard-tui"; }
    { dir = "browser-tui"; bin = "browser-tui"; }
    { dir = "fleet-health"; bin = "fleet-health-tui"; }
    { dir = "runs-tui"; bin = "runs-tui"; }
    { dir = "lavish-tui"; bin = "lavish-tui"; }
  ];

  # Default-only exports preserve any value the user already set (matching Ansible's ${KEY:-value}).
  defaultShellBlock =
    renderDefaultShellExports blazeCacheEnv
    + lib.optionalString (cs.host.manageProfilePath && dataDir != "") (renderDefaultShellExports dataCacheEnv);

  nodeOptionsBlock = ''
    # Node rejects --use-openssl-ca beside an enabled --use-system-ca or --use-bundled-ca.
    case " ''${NODE_OPTIONS-}" in
      *" --no-use-system-ca --no-use-bundled-ca --use-openssl-ca") ;;
      *) NODE_OPTIONS="''${NODE_OPTIONS:+$NODE_OPTIONS }--no-use-system-ca --no-use-bundled-ca --use-openssl-ca" ;;
    esac
    export NODE_OPTIONS
  '';

  pythonWithYaml = pkgs.python3.withPackages (p: [ p.pyyaml ]);
  ompModelsOverrides = ../../blueprint/config/omp-models.yml;
  nvimSeedDir = ../../blueprint/config/nvim;
  maxTrees = (cs.doc.fleet or { }).max_trees or null;
  runnerUpBuildGate = (cs.doc.runner_up or { }).build_gate or false;
in
{
  home.sessionPath = lib.mkIf cs.host.manageProfilePath [
    "$HOME/.bun/bin"
    "$HOME/.local/bin"
  ];

  home.sessionVariables =
    trustEnv
    // lib.optionalAttrs cs.host.manageProfilePath (managedShellEnv // boardEnv);

  programs.bash = {
    enable = true;
    profileExtra = defaultShellBlock + nodeOptionsBlock;
    initExtra = ''
      ${defaultShellBlock}
      ${nodeOptionsBlock}
      # Interactive shells only: agents and omp's bash tool never get `z`.
      case $- in
        *i*) if command -v zoxide >/dev/null 2>&1; then eval "$(zoxide init bash)"; fi ;;
      esac
    '';
  };

  home.file =
    {
      # account.yml: user-manager environment.d defaults
      ".config/environment.d/60-crewship-trust.conf".text =
        renderEnvFile trustEnv
        + "NODE_OPTIONS=\${NODE_OPTIONS:+\${NODE_OPTIONS} }--no-use-system-ca --no-use-bundled-ca --use-openssl-ca\n";
      ".config/environment.d/60-crewship-blaze.conf".text = renderDefaultEnvFile blazeCacheEnv;

      # btop.yml: launcher and saved config
      ".local/bin/btop" = {
        source = ../../blueprint/maintenance/btop.sh;
        executable = true;
      };
      ".config/btop/btop.conf".source = ../../blueprint/config/btop.conf;

      # tools.yml: crewship CLI, schedule viewer, TUI sources and wrappers
      ".local/share/crewship/cli/crewship.js" = {
        source = ../../tools/npm/crewship.js;
        executable = true;
      };
      ".local/share/crewship/cli/package.json".source = ../../tools/npm/package.json;
      ".local/bin/crewship".source = config.lib.file.mkOutOfStoreSymlink "${shareDir}/cli/crewship.js";

      ".local/share/crewship/schedules/main.ts".source = ../../tools/schedules/main.ts;
      ".local/share/crewship/schedules/package.json".source = ../../tools/schedules/package.json;
      ".local/share/crewship/schedules/bun.lock".source = ../../tools/schedules/bun.lock;
      ".local/share/crewship/schedules/collector.py".source = ../../blueprint/maintenance/crewship-schedules.py;

      ".local/share/crewship/tui/tui-theme" = {
        source = ../../tools/tui-theme;
        recursive = true;
      };
      ".local/share/crewship/docs/validation-postmortems.md".source = ../../docs/validation-postmortems.md;

      ".local/bin/usage-tui-detect" = {
        executable = true;
        text = ''
          #!/bin/sh
          exec '${localBin}/bun' '${shareDir}/tui/usage-tui/detect.ts' "$@"
        '';
      };

      ".config/crewship/schedules.json".text =
        builtins.toJSON { home = if cs.on "firstmate" then firstmateDir else null; } + "\n";
    }
    // lib.optionalAttrs (dataDir != "") {
      ".config/environment.d/60-crewship-bulk.conf".text = renderDefaultEnvFile dataCacheEnv;
    }
    // lib.listToAttrs (map (t: lib.nameValuePair ".local/share/crewship/tui/${t.dir}" {
      source = ../../tools + "/${t.dir}";
      recursive = true;
    }) tuis)
    // lib.listToAttrs (map (t: lib.nameValuePair ".local/bin/${t.bin}" {
      executable = true;
      text = ''
        #!/bin/sh
        exec '${localBin}/bun' '${shareDir}/tui/${t.dir}/${t.bin}.ts' "$@"
      '';
    }) tuis);

  # account.yml: add missing native bulk defaults (treehouse max_trees, data_dir tool caches) without overwriting user settings.
  # Include ~/.local/bin and /usr/bin on PATH so bulk-defaults.py finds pnpm as account.yml did.
  home.activation.bulkDefaults = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
    if [ -z "''${DRY_RUN:-}" ]; then
      PATH="$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin:$PATH" \
        ${pkgs.python3}/bin/python3 ${cs.repo}/scripts/bulk-defaults.py --home "$HOME" \
        ${lib.optionalString (dataDir != "") "--data-dir ${lib.escapeShellArg dataDir}"} \
        ${lib.optionalString (maxTrees != null) "--max-trees ${lib.escapeShellArg (toString maxTrees)}"} >/dev/null
    fi
  '';

  # tools.yml: link ~/.local/bin/blaze to the Nix-managed blaze when enabled (the Nix package bundles
  # share/blaze/library beside the binary and updates via Nix, whereas blaze-bin does not), or to blaze-bin when disabled.
  home.activation.linkBlaze = lib.mkIf (!(cs.doc ? runner_up) || !runnerUpBuildGate) (lib.hm.dag.entryAfter [ "writeBoundary" ] ''
    if [ -z "''${DRY_RUN:-}" ]; then
      ${if cs.blaze.enable then ''
        if [ -x /run/system-manager/sw/bin/blaze ]; then
          ln -sfn /run/system-manager/sw/bin/blaze "$HOME/.local/bin/blaze"
        elif [ -L "$HOME/.local/bin/blaze" ] && [ "$(readlink "$HOME/.local/bin/blaze")" = "$HOME/.local/bin/blaze-bin" ]; then
          rm -f "$HOME/.local/bin/blaze"
        fi
      '' else ''
        if [ -e "$HOME/.local/bin/blaze-bin" ]; then
          ln -sfn "$HOME/.local/bin/blaze-bin" "$HOME/.local/bin/blaze"
        fi
      ''}
    fi
  '');

  # nvim.yml: seed LazyVim once when ~/.config/nvim is absent or an empty real directory.
  home.activation.seedNvim = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
    if [ -z "''${DRY_RUN:-}" ]; then
      nvim_dir="$HOME/.config/nvim"
      if [ ! -e "$nvim_dir" ] && [ ! -L "$nvim_dir" ]; then
        run mkdir -p "$nvim_dir"
        run cp -r ${nvimSeedDir}/. "$nvim_dir/"
        run chmod -R u+w "$nvim_dir"
      elif [ -d "$nvim_dir" ] && [ ! -L "$nvim_dir" ] && [ -z "$(ls -A "$nvim_dir")" ]; then
        run cp -r ${nvimSeedDir}/. "$nvim_dir/"
        run chmod -R u+w "$nvim_dir"
      fi
    fi
  '';

  # account.yml: seed ~/.cargo/config.toml once for development hosts without replacing a user's own file.
  home.activation.seedCargoConfig = lib.mkIf (cs.on "development") (lib.hm.dag.entryAfter [ "writeBoundary" ] ''
    if [ -z "''${DRY_RUN:-}" ] && [ ! -e "$HOME/.cargo/config.toml" ]; then
      cargo_cfg="$HOME/.cargo/config.toml"
      run mkdir -p "$HOME/.cargo"
      cat > "$cargo_cfg" <<'EOF'
[build]
rustc-wrapper = "${localBin}/sccache"

[target.${arch}-unknown-linux-gnu]
rustflags = ["-C", "link-arg=-fuse-ld=mold"]
${lib.optionalString (dataDir != "") ''

# BEGIN crewship sccache
[env]
SCCACHE_DIR = "${dataDir}/cache/sccache"
# END crewship sccache
''}
EOF
      run chmod 0644 "$cargo_cfg"
    fi
  '');

  # Point ~/.cargo/config.toml target-dir at the Rust RAM disk when this account can write the mounted tmpfs, and remove the managed line otherwise.
  home.activation.rustRamDiskCargoConfig = lib.mkIf cs.rustRamDisk.enable (
    lib.hm.dag.entryAfter ([ "writeBoundary" ] ++ lib.optionals (cs.on "development") [ "seedCargoConfig" ]) ''
      if [ -z "''${DRY_RUN:-}" ]; then
        ${pkgs.python3}/bin/python3 ${cs.repo}/scripts/rust-ram-disk-cargo-config.py \
          --cargo-config "$HOME/.cargo/config.toml" \
          --mount ${lib.escapeShellArg cs.rustRamDisk.mountPoint}
      fi
    ''
  );

  # omp_models.yml: seed or merge shipped provider overrides (excluding inception) into ~/.omp/agent/models.yml (mode 0600).
  home.activation.mergeOmpModels = lib.mkIf (cs.on "agents") (lib.hm.dag.entryAfter [ "writeBoundary" ] ''
    if [ -z "''${DRY_RUN:-}" ]; then
      ${pythonWithYaml}/bin/python3 - "${ompModelsOverrides}" "$HOME/.omp/agent" <<'PY'
import json, os, pathlib, sys, yaml

overrides = yaml.safe_load(pathlib.Path(sys.argv[1]).read_text()) or {}
agent_dir = pathlib.Path(sys.argv[2])
agent_dir.mkdir(parents=True, exist_ok=True)
if os.stat(agent_dir.parent).st_mode & 0o077:
    os.chmod(agent_dir.parent, 0o700)

existing_path = next((agent_dir / n for n in ("models.yml", "models.yaml", "models.json") if (agent_dir / n).exists()), None)
def merge(a, b):
    out = dict(a)
    for k, v in b.items():
        out[k] = merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out

if existing_path is None:
    wanted = overrides
else:
    raw = existing_path.read_text()
    current = (json.loads(raw) if existing_path.suffix == ".json" else yaml.safe_load(raw)) or {}
    managed = {"providers": {k: v for k, v in (overrides.get("providers") or {}).items() if k != "inception"}}
    wanted = merge(current, managed)

dest = agent_dir / "models.yml"
tmp = agent_dir / "models.yml.tmp"
tmp.write_text(json.dumps(wanted, indent=2) + "\n")
os.chmod(tmp, 0o600)
tmp.replace(dest)
PY
    fi
  '');
}
