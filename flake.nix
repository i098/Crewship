{
  description = "Crewship fleet tools, pinned";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.11";
    system-manager = {
      url = "github:numtide/system-manager/release-26.11";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    home-manager = {
      url = "github:nix-community/home-manager/release-26.11";
      inputs.nixpkgs.follows = "nixpkgs";
    };
  };

  outputs = inputs@{ self, nixpkgs, home-manager, ... }:
    let
      system-manager = import ./nix/system-manager.nix inputs.system-manager;
      systems = [ "x86_64-linux" ];
      forAll = f: nixpkgs.lib.genAttrs systems (s: f nixpkgs.legacyPackages.${s});
      # One package per .nix file in nix/pkgs; the file name is the package name.
      pkgsFor = import ./nix/pkgs/lib/local-pkgs.nix;
      golden = import ./nix/tests/golden.nix {
        pkgs = nixpkgs.legacyPackages.x86_64-linux;
        inherit system-manager home-manager;
      };
      # A full NixOS host: the system-manager modules with their NixOS meaning, and the crew home in the same generation.
      nixosModule = import ./nix/system/nixos.nix { inherit home-manager; };
      ciChecks = import ./nix/tests/ci-checks.nix {
        pkgs = nixpkgs.legacyPackages.x86_64-linux;
        inherit system-manager home-manager;
      };
    in {
      packages = forAll (pkgs: pkgsFor pkgs // {
        # The bootstrap runs these two with `nix run`, so the cache must hold them.
        system-manager = system-manager.packages.${pkgs.stdenv.hostPlatform.system}.default;
        home-manager = home-manager.packages.${pkgs.stdenv.hostPlatform.system}.default;
      });
      checks = forAll (pkgs: pkgsFor pkgs // golden.checks // ciChecks // {
        fleet-compat = import ./nix/tests/fleet-compat.nix {
          inherit pkgs system-manager;
          hostContract = self.lib.hostContract;
        };
        # The release gate for NixOS hosts: boot, health, switch, rollback (nix/tests/nixos-vm.nix).
        nixos-host = import ./nix/tests/nixos-vm.nix { inherit pkgs nixosModule; };
        # A switch or rollback to a generation that no longer replaces a host /etc file restores it.
        system-manager-backups = import ./nix/tests/system-manager-backups.nix { inherit pkgs system-manager; };
        # A switch or rollback to a generation that no longer declares a tmpfiles symlink removes the old link.
        system-manager-tmpfiles-links = import ./nix/tests/system-manager-tmpfiles-links.nix { inherit pkgs system-manager; };
        system-manager-tmpfiles-reload = import ./nix/tests/system-manager-tmpfiles-reload.nix { inherit pkgs system-manager; };
        blaze-prune-slow-disk = import ./nix/tests/blaze-prune-slow-disk.nix { inherit pkgs system-manager; };
        # TLC on the pull and Instagram poll models and Z3 on the pull idle guard (nix/tests/model).
        pull-model = pkgs.runCommand "crewship-pull-model" { nativeBuildInputs = [ pkgs.tlaplus pkgs.z3 ]; } ''
          cp ${./nix/tests/model}/* .
          tlc -workers auto -config Pull.cfg Pull.tla
          tlc -workers auto -config InstagramPoll.cfg InstagramPoll.tla
          [ "$(z3 guard.smt2 | tr '\n' ' ')" = "unsat unsat sat " ]
          touch $out
        '';
        # #1829 and #1853: the iMessage bridge finds omp's pinned packages from the omp program's folder,
        # checked with the start check's natives check (apps/imessage/selfheal.ts), which also needs no
        # ~/.omp/natives for this omp built from npm packages.
        # The build sandbox has no network, so Bun cannot download a stand-in: "ok" means the pinned copy loaded.
        omp-desk-lookup = let p = pkgsFor pkgs; in pkgs.runCommand "crewship-omp-desk-lookup" { } ''
          cd ${nixpkgs.lib.fileset.toSource {
            root = ./apps/imessage;
            fileset = nixpkgs.lib.fileset.unions [ ./apps/imessage/selfheal.ts ./apps/imessage/ownership.ts ];
          }}
          result=$(HOME=$TMPDIR ${p.bun}/bin/bun -e '
            const { natives } = await import("./selfheal.ts");
            console.log(await natives({ PATH: "${p.omp}/bin" }));
          ')
          [ "$result" = ok ]
          touch $out
        '';
        # A shipped sentrux grammar without plugin.toml and queries/tags.scm is
        # invisible to sentrux. Check every grammar carries its plugin files and
        # that the real gate loads them and counts import and call edges.
        sentrux-plugins = let p = pkgsFor pkgs; in pkgs.runCommand "crewship-sentrux-plugins" { nativeBuildInputs = [ pkgs.git ]; } ''
          export HOME=$TMPDIR/home
          mkdir -p "$HOME/.sentrux"
          ln -s ${p.sentrux}/share/sentrux/grammars "$HOME/.sentrux/plugins"
          touch "$HOME/.sentrux/telemetry_opt_out"
          for grammar in ${p.sentrux}/share/sentrux/grammars/*/grammars/*.so; do
            plugin=$(dirname "$(dirname "$grammar")")
            test -f "$plugin/plugin.toml"
            test -f "$plugin/queries/tags.scm"
          done
          SENTRUX_SKIP_GRAMMAR_DOWNLOAD=1 DO_NOT_TRACK=1 ${p.sentrux}/bin/sentrux plugin list > "$TMPDIR/plugins.txt" 2>&1
          grep -q '^  python ' "$TMPDIR/plugins.txt"
          grep -q '^  vlang ' "$TMPDIR/plugins.txt"
          test -f "$HOME/.sentrux/plugins/vlang/grammars/linux-x86_64.so"
          SENTRUX_SKIP_GRAMMAR_DOWNLOAD=1 DO_NOT_TRACK=1 ${p.sentrux}/bin/sentrux plugin validate "$HOME/.sentrux/plugins/vlang" > "$TMPDIR/vlang-validate.txt" 2>&1
          grep -q 'plugin.toml OK' "$TMPDIR/vlang-validate.txt"
          grep -q 'grammars/linux-x86_64.so: OK' "$TMPDIR/vlang-validate.txt"
          mkdir -p "$TMPDIR/repo"
          cd "$TMPDIR/repo"
          printf 'from b import value\n\ndef run():\n    return value()\n' > a.py
          printf 'def value():\n    return 1\n' > b.py
          git init -q
          git add a.py b.py
          SENTRUX_SKIP_GRAMMAR_DOWNLOAD=1 DO_NOT_TRACK=1 ${p.sentrux}/bin/sentrux gate --save . > "$TMPDIR/save.txt" 2>&1
          SENTRUX_SKIP_GRAMMAR_DOWNLOAD=1 DO_NOT_TRACK=1 ${p.sentrux}/bin/sentrux gate . > "$TMPDIR/gate.txt" 2>&1
          ! grep -q 'No language plugins loaded' "$TMPDIR/gate.txt"
          grep -Eq '[1-9][0-9]* import, [1-9][0-9]* call' "$TMPDIR/gate.txt"
          mkdir -p "$TMPDIR/vrepo/src/lsp/log" "$TMPDIR/vrepo/.sentrux"
          cd "$TMPDIR/vrepo"
          printf "Module {\n\tname: 'sample'\n}\n" > v.mod
          printf 'module log\n\npub fn emit() int {\n\treturn 1\n}\n' > src/lsp/log/log.v
          printf 'module main\n\nimport lsp.log\n\nfn main() {\n\t_ = log.emit()\n}\n' > src/main.v
          printf '[constraints]\nmax_cycles = 10\n' > .sentrux/rules.toml
          git init -q
          git add v.mod src/lsp/log/log.v src/main.v .sentrux/rules.toml
          SENTRUX_SKIP_GRAMMAR_DOWNLOAD=1 DO_NOT_TRACK=1 ${p.sentrux}/bin/sentrux check . > "$TMPDIR/vcheck-pass.txt" 2>&1
          grep -Eq '[1-9][0-9]* import, [1-9][0-9]* call' "$TMPDIR/vcheck-pass.txt"
          printf '[[boundaries]]\nfrom = "src/main.v"\nto = "src/lsp/**"\nreason = "main must not import lsp"\n' >> .sentrux/rules.toml
          if SENTRUX_SKIP_GRAMMAR_DOWNLOAD=1 DO_NOT_TRACK=1 ${p.sentrux}/bin/sentrux check . > "$TMPDIR/vcheck-fail.txt" 2>&1; then
            echo "sentrux check missed prohibited V import" >&2
            cat "$TMPDIR/vcheck-fail.txt" >&2
            exit 1
          fi
          grep -q 'Boundary violation' "$TMPDIR/vcheck-fail.txt"
          touch $out
        '';
      });
      # The host flake `ship.sh dock` writes calls this with its document and facts (nix/host-flake.nix).
      nixosModules.default = nixosModule;
      lib.hostFlake = import ./nix/host-flake.nix { inherit nixpkgs system-manager home-manager; crewship = self; };
      inherit (golden) homeConfigurations;
      # What every host built from nix/home/crew.nix gets; checked by golden's host-contract check.
      lib.hostContract = import ./nix/host-contract.nix { inherit (nixpkgs) lib; };
      systemConfigs = {
        test-v1 = import ./nix/tests/smoke.nix { pkgs = nixpkgs.legacyPackages.x86_64-linux; inherit system-manager; } "v1" "";
        test-v2 = import ./nix/tests/smoke.nix { pkgs = nixpkgs.legacyPackages.x86_64-linux; inherit system-manager; } "v2" "added=in-v2\n";
      } // golden.systemConfigs;
    };
}
