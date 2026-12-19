A new Crewship Nix module hardens `/tmp` and `/var/tmp` with `nosuid,nodev,noexec` and sets `fs.suid_dumpable=0`, keeping `/tmp` executable on agent hosts where sandbox homes are bound from it.
