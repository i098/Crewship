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

  outputs = { self, nixpkgs, system-manager, home-manager }:
    let
      systems = [ "x86_64-linux" ];
      forAll = f: nixpkgs.lib.genAttrs systems (s: f nixpkgs.legacyPackages.${s});
      # One package per .nix file in nix/pkgs; the file name is the package name.
      pkgsFor = pkgs: nixpkgs.lib.fix (self:
        let callPkg = nixpkgs.lib.callPackageWith (pkgs // self // { callPackage = callPkg; }); in
        nixpkgs.lib.mapAttrs' (f: _: {
          name = nixpkgs.lib.removeSuffix ".nix" f;
          value = callPkg (./nix/pkgs + "/${f}") { };
        }) (nixpkgs.lib.filterAttrs (f: t: t == "regular" && nixpkgs.lib.hasSuffix ".nix" f)
          (builtins.readDir ./nix/pkgs)));
      golden = import ./nix/tests/golden.nix {
        pkgs = nixpkgs.legacyPackages.x86_64-linux;
        inherit system-manager home-manager;
      };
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
        # TLC on the pull model and Z3 on its idle guard (nix/tests/model).
        pull-model = pkgs.runCommand "crewship-pull-model" { nativeBuildInputs = [ pkgs.tlaplus pkgs.z3 ]; } ''
          cp ${./nix/tests/model}/* .
          tlc -workers auto -config Pull.cfg Pull.tla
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
      });
      inherit (golden) homeConfigurations;
      systemConfigs = {
        test-v1 = import ./nix/tests/smoke.nix { pkgs = nixpkgs.legacyPackages.x86_64-linux; inherit system-manager; } "v1" "";
        test-v2 = import ./nix/tests/smoke.nix { pkgs = nixpkgs.legacyPackages.x86_64-linux; inherit system-manager; } "v2" "added=in-v2\n";
      } // golden.systemConfigs;
    };
}
