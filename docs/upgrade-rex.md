# Upgrade from Herdr to Rex

Run the upgrade from a separate SSH shell on the VPS.
A live terminal process cannot move between multiplexers.
Finish the current tasks and save work in the old sessions first.
The migration refuses to stop live Herdr processes.

1. Install the [Rex client](rex.md#connect) on your laptop.
2. Review every running Herdr session. After draining them, close the sessions and stop the old managed server with `systemctl --user stop herdr.service`. Stopping a server with work still running can interrupt that work.
3. From the separate SSH shell, run `npx crewship update` on the VPS as the original account.
4. Check `systemctl --user is-active rex.socket` and `rex --autostart=false whoami --json`. Run `"$HOME/Crewship/ship.sh" setup` and complete any outstanding sign-ins.
5. Connect with **Add Remote Host** in Rex. Start Firstmate from its checkout and follow [Run a crew](rex.md#run-a-crew).

## What changes

The installer preserves the original host recipe next to it as `host.yml.before-rex`, or `host.yml.bak` for a pre-Crewship config.
The old sidebar settings are removed, and the legacy iMessage status alert preference becomes `rex_alerts`.
Existing local Firstmate and registered secondmate homes switch to Rex if the backend was Herdr, empty or missing.
Explicit third-party choices are preserved. Upgrade remote secondmate servers separately.

The upgrade archives the managed Herdr units, launchers, extensions and replaced backend files under `~/.local/state/crewship/before-rex-*`.
It leaves personal settings and unrelated services alone.
If you see an active-process warning, finish draining the old sessions and repeat the update.
Review the original recipe and archived files before restoring any overrides.
No prior terminal processes are restored.

Open the [dashboard commands](configuration.md#terminal-panes) on demand.
The old pane pruner, Herdr stall nudge and stuck-composer check do not run on new Rex installations.
