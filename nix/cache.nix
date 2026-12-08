# Host settings for the shared Crewship binary cache (R2 bucket crewship-nix-cache).
# Import this module in each host config. The public key is not a secret.
# The matching private key lives only in the repo secret NIX_CACHE_KEY.
{
  nix.settings = {
    substituters = [ "https://pub-e320d05b07bb4ef7a14eb2b68889e382.r2.dev" ];
    trusted-public-keys = [ "crewship-nix-cache-1:ouFNR1IKQcR4oZ4UeI32Xc52pjdikveKCm5hiVNaJvw=" ];
    # A cache miss fails the run: a host never builds its own config.
    max-jobs = 0;
  };
}
