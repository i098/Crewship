Stop foreground Firstmate watcher checkpoints with `TERM` instead of `INT` so Bash 5.2 honors native fatal-signal cleanup instead of dropping `SIGINT` and escalating to `SIGKILL` (exit 137).
