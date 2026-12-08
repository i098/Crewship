# Host settings for the shared Crewship binary cache (R2 bucket crewship-nix-cache).
# Import this module in each host config. The public key is not a secret.
# The matching private key lives only in the repo secret NIX_CACHE_KEY.
{
  nix.settings = {
    substituters = [ "https://pub-e320d05b07bb4ef7a14eb2b68889e382.r2.dev" ];
    # crewship-nix-cache-2 signs the fleet repo's build.yml pushes; its private key is that repo's NIX_CACHE_KEY.
    trusted-public-keys = [
      "crewship-nix-cache-1:ouFNR1IKQcR4oZ4UeI32Xc52pjdikveKCm5hiVNaJvw="
      "crewship-nix-cache-2:nTks//ri3Ztbj2SOOSTmuknZLAekDhu22RSkPcozDVM="
    ];
    # A cache miss fails the run: a host never builds its own config.
    max-jobs = 0;
    # Trivial builders (etc links, restart triggers) set allowSubstitutes = false; fetch them anyway.
    always-allow-substitutes = true;
  };
}
