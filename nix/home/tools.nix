# Native home-manager module for the tool installs (scripts/provisions.py --nix): every pinned
# command linked into ~/.local/bin, with the same selection by profile. A tool's version is its
# pin in nix/pkgs/pins.json or nix/pkgs/locks/npm/, which the bump-nix-pins job moves.
{ lib, pkgs, cs, ... }:
let
  doc = cs.doc;
  on = cs.on;
  localPkgs = import ../pkgs/lib/local-pkgs.nix pkgs;
  imessageCards = (doc.imessage or { }).cards or null;
  rustOn = on "development" || on "sgrep" || on "fleet_browsers" || on "fleet_guards";

  # gh, gh-axi and slk run through the guard wrappers of blueprint/maintenance. A wrapper finds its
  # <name>-real beside its resolved path and gh-read-token four folders up in bin/, so all of them
  # live in one store path with that layout.
  guarded = name: src: real: pkgs.runCommand "crewship-guard-${name}" { buildInputs = [ pkgs.python3 ]; } ''
    mkdir -p $out/share/crewship/gh-guard $out/bin
    install -m755 ${src} $out/share/crewship/gh-guard/${name}
    ln -s ${real} $out/share/crewship/gh-guard/${name}-real
    install -m755 ${../../blueprint/maintenance/gh-read-token} $out/bin/gh-read-token
    patchShebangs $out/share/crewship/gh-guard/${name} $out/bin/gh-read-token
    ln -s ../share/crewship/gh-guard/${name} $out/bin/${name}
  '';
  ghGuard = guarded "gh" ../../blueprint/maintenance/gh "${localPkgs.gh}/bin/gh";
  ghAxiGuard = guarded "gh-axi" ../../blueprint/maintenance/gh "${localPkgs.gh-axi}/bin/gh-axi";
  slkGuard = guarded "slk" ../../blueprint/maintenance/slk "${localPkgs.slk}/bin/slk";

  # command name -> store file, in the order scripts/provisions.py --nix lists them.
  commands =
    {
      node = "${localPkgs.node}/bin/node";
      npm = "${localPkgs.node}/bin/npm";
      npx = "${localPkgs.node}/bin/npx";
      bun = "${localPkgs.bun}/bin/bun";
      # bun runs as bunx when it is started under that name.
      bunx = "${localPkgs.bun}/bin/bun";
      uv = "${localPkgs.uv}/bin/uv";
      uvx = "${localPkgs.uv}/bin/uvx";
      # ~/.local/bin/btop is the launcher of base.nix, which starts btop-bin beside it.
      btop-bin = "${localPkgs.btop}/bin/btop-bin";
      tuios = "${localPkgs.tuios}/bin/tuios";
      sentrux = "${localPkgs.sentrux}/bin/sentrux";
      fallow = "${localPkgs.fallow}/bin/fallow";
      tla = "${localPkgs.tla-ts}/bin/tla";
      tla-ts = "${localPkgs.tla-ts}/bin/tla-ts";
      pyrefly = "${localPkgs.pyrefly}/bin/pyrefly";
      nvim = "${localPkgs.nvim}/bin/nvim";
      # base.nix links blaze to blaze-bin unless the runner-up build gate owns blaze.
      blaze-bin = "${localPkgs.blaze}/bin/blaze-bin";
    }
    // lib.optionalAttrs (on "chat") {
      concord = "${localPkgs.concord}/bin/concord";
      slk = "${slkGuard}/bin/slk";
    }
    // lib.optionalAttrs (on "jj") { jj = "${localPkgs.jj}/bin/jj"; }
    // lib.optionalAttrs (doc ? runner_up) { runner-up = "${localPkgs.runner-up}/bin/runner-up"; }
    // lib.optionalAttrs (doc ? signal) { signal-cli = "${localPkgs.signal-cli}/bin/signal-cli"; }
    // lib.optionalAttrs (on "gateway" || imessageCards != null) {
      cloudflared = "${localPkgs.cloudflared}/bin/cloudflared";
    }
    // lib.optionalAttrs (on "agents") {
      gh = "${ghGuard}/bin/gh";
      no-mistakes = "${localPkgs.no-mistakes}/bin/no-mistakes";
      treehouse = "${localPkgs.treehouse}/bin/treehouse";
      gws = "${localPkgs.gws}/bin/gws";
      rtk = "${localPkgs.rtk}/bin/rtk";
      # omp-as-pi and crewship-verify's preflight find omp on the account's PATH.
      omp = "${localPkgs.omp}/bin/omp";
      chrome-devtools-axi = "${localPkgs.chrome-devtools-axi}/bin/chrome-devtools-axi";
      gh-axi = "${ghAxiGuard}/bin/gh-axi";
      lavish-axi = "${localPkgs.lavish-axi}/bin/lavish-axi";
      quota-axi = "${localPkgs.quota-axi}/bin/quota-axi";
      tasks-axi = "${localPkgs.tasks-axi}/bin/tasks-axi";
      acpx = "${localPkgs.acpx}/bin/acpx";
      chrome-devtools = "${localPkgs.chrome-devtools-mcp}/bin/chrome-devtools";
      chrome-devtools-mcp = "${localPkgs.chrome-devtools-mcp}/bin/chrome-devtools-mcp";
      forgejo-axi = "${localPkgs.forgejo-axi}/bin/forgejo-axi";
      ondine = "${localPkgs.ondine}/bin/ondine";
      backpass = "${localPkgs.backpass}/bin/backpass";
      api-anything = "${localPkgs.api-anything}/bin/api-anything";
    }
    // lib.optionalAttrs rustOn {
      rustup-init = "${localPkgs.rustup-init}/bin/rustup-init";
      sccache = "${localPkgs.sccache}/bin/sccache";
    }
    // lib.optionalAttrs (on "sgrep") { sgrep = "${localPkgs.sgrep}/bin/sgrep"; };

  # What no publisher pins stays at run time: the omp marketplace plugins, the stable Rust
  # toolchain, the vphone-linux tag and fdu (scripts/provisions.py --nix).
  runtimeFlags =
    lib.optional (on "agents") "--npm"
    ++ lib.optional rustOn "--rust"
    ++ lib.optional (on "vphone") "--vphone"
    ++ lib.optional (on "fdu") "--fdu";
in
{
  # force: a pre-Nix host's own links to ~/.local/share/crewship/tools give way on its first switch.
  home.file =
    lib.mapAttrs' (name: target: lib.nameValuePair ".local/bin/${name}" { source = target; force = true; }) commands
    // {
      # The grammars of the pinned sentrux release, so sentrux never downloads unverified ones.
      ".sentrux/plugins" = { source = "${localPkgs.sentrux}/share/sentrux/grammars"; recursive = true; force = true; };
    };

  home.activation.runtimeTools = lib.mkIf (runtimeFlags != [ ]) (lib.hm.dag.entryAfter [ "linkGeneration" ] ''
    if [ -z "''${DRY_RUN:-}" ]; then
      PATH="$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin" \
        ${pkgs.python3}/bin/python3 ${cs.repo}/scripts/provisions.py --home "$HOME" --nix ${lib.concatStringsSep " " runtimeFlags} >/dev/null
    fi
  '');
}
