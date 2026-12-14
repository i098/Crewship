# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.4.12] - 2026-12-14

### Added

- The iMessage bridge and the `crewship schedules` view show their times in the time zone of the shared location while the owner travels, with the zone name next to each time, and in the home zone when the location is unknown (`FM_IMESSAGE_HOME_TZ`). The bridge texts need `location_features: true` ([#1479](https://github.com/i098/Crewship/issues/1479)).
- Added Mac-only tasks: `mac task add|done` and `mac tasks` keep a list, and the bridge sends the open list once when the shared location arrives at `home` ([#1480](https://github.com/i098/Crewship/issues/1480)).
- Added errand nudge: `errand add <text> at <place>` links a task to a tagged place, and the bridge sends one reminder per visit when the shared location enters its radius ([#1481](https://github.com/i098/Crewship/issues/1481)).
- The recipe installs Blaze `v0.20261105.4` and checks the archive against its published `.sha256` file.
  Set `crewship_blaze_version` to change the release ([#1495](https://github.com/i098/Crewship/issues/1495)) ([#1495](https://github.com/i098/Crewship/issues/1495)).
- Added the main dead-man switch: `fm-main-dead-man-switch.timer` texts the owner once when a wake waits 30 minutes or the watcher is silent for 10, through the bridge direct send path. It starts in dry mode for 24 hours ([#1579](https://github.com/i098/Crewship/issues/1579)) ([#1579](https://github.com/i098/Crewship/issues/1579)).
- The brief rules of a new home tell a worker to keep its drafts and scratch files in a scratch directory of its own task ([#1622](https://github.com/i098/Crewship/issues/1622)) ([#1622](https://github.com/i098/Crewship/issues/1622)).
- The brief rules of a new home tell a Rust task to run the ohmyrust gate before it opens its pull request ([#1654](https://github.com/i098/Crewship/issues/1654)).
- `fm-imessage --outcome` submits a report to the iMessage front desk through the new `POST /outcome` route: the desk model sends it in its own voice, sends it with its source, or skips it, and a skipped report writes an `outcome-skipped` line in `desk.log` ([#1668](https://github.com/i098/Crewship/issues/1668)) ([#1668](https://github.com/i098/Crewship/issues/1668)).
- `flake.nix` pins nixos-26.11 and builds `crewboard`, `fm-imessage`, `fm-location`, `fm-text-card`, `fm-usage-brief` and `ponytail-review` as Nix packages, and a new `nix` workflow builds each one ([#1716](https://github.com/i098/Crewship/issues/1716)).
- Add a shared Nix binary cache on the R2 bucket crewship-nix-cache: `nix/cache.nix` for hosts and a main-only CI job that builds, signs and pushes the test system configs, system-manager and home-manager ([#1718](https://github.com/i098/Crewship/issues/1718)).
- Port the Ansible host tasks to Nix: `nix/system/base.nix`, `nix/system/host.nix` and `nix/home/crew.nix` render the units and files of the agent, CI and edge areas with their Ansible names through `nix/render.py` ([#1720](https://github.com/i098/Crewship/issues/1720)).
- Port the messaging, desktop and guards areas of the Ansible host tasks to Nix modules, with the same unit names (`fm-imessage@`, `fm-imessage-heal@`, the VNC, fleet browser and guard units) ([#1721](https://github.com/i098/Crewship/issues/1721)).
- Add golden Nix roles (an agent host and a fleet host) and a flake check per role that fails when the rendered systemd unit list or `/etc` tree differs from `nix/tests/golden/<role>` ([#1722](https://github.com/i098/Crewship/issues/1722)).
- Nix hosts can pull the fleet release with `crewship-pull`: it fetches the release with a read-only deploy key, switches when the host is idle, and rolls back a release that fails its health check ([#1729](https://github.com/i098/Crewship/issues/1729)).
- Nix hosts that Ansible provisioned can move to Nix in place with `blueprint/nix/takeover.sh`, which keeps a backup of the Ansible files; a Nix home now has the omp rules and global instructions too ([#1731](https://github.com/i098/Crewship/issues/1731)) ([#1731](https://github.com/i098/Crewship/issues/1731)).
- `lavish-board` runs `lavish-axi` only after the managed `lavish-axi-server.service` owns the board port: it stops a server the unit does not own, restarts the unit when nothing answers or it is older than the CLI, and exits 1 instead of letting `lavish-axi` start a second server. The `agents` role installs it and the board skills and rule use it ([#1744](https://github.com/i098/Crewship/issues/1744)) ([#1744](https://github.com/i098/Crewship/issues/1744)).
- The Nix docs now cover activation, the automatic pull and rollback ([#1752](https://github.com/i098/Crewship/issues/1752)).
- Rex tabs show action icons and omp checklist progress, and the optional `rex-crew` pane adds a status line below each agent.

### Changed

- The pull request body check now demands `Closes #N` by default; `Refs #N` passes only with a stated reason on the same line, so an issue closes when its PR merges unless known work stays open ([#1649](https://github.com/i098/Crewship/issues/1649)).
- Guided setup offers the Rex Mac app, installs the personal Rex server on Ubuntu and migrates idle Crewship-managed Herdr installations with backups.
- Rex replaces Herdr in worker images and new Firstmate installations. Explicit third-party backends remain selectable.

### Fixed

- With `runner_up.blaze_xfs_mount` the pinned Blaze keeps its store, every lane target and the std cache on one XFS image: the blaze shim sets `CARGO_TARGET_DIR` under the mount, a `blaze-pinned` daemon unit starts again after an `io_uring` ENOMEM failure, and a daily timer removes the targets of lane copies that left the pool and trims the image ([#1495](https://github.com/i098/Crewship/issues/1495)) ([#1495](https://github.com/i098/Crewship/issues/1495)).
- Cap both blaze stores on every recipe host with `BLAZE_CACHE_MAX=20G` (ra-jit cache, read by blaze 0.20261027.0) and `BLAZE_STORE_MAX_GB=12` (shared store, read from v0.20261127.0), in the shell profiles and the user manager, also without `data_dir` ([#1497](https://github.com/i098/Crewship/issues/1497)) ([#1497](https://github.com/i098/Crewship/issues/1497)).
- The iMessage desk hands a task that names a credential to a mate, and refuses a `message_mate` text that holds a secret value ([#1537](https://github.com/i098/Crewship/issues/1537)) ([#1537](https://github.com/i098/Crewship/issues/1537)).
- A pull request that changes `apps/imessage/` now runs every Python test, not three iMessage test files ([#1543](https://github.com/i098/Crewship/issues/1543)) ([#1543](https://github.com/i098/Crewship/issues/1543)).
- The usage TUI keeps its Mercury token count on disk, so a restart reads only new session bytes ([#1545](https://github.com/i098/Crewship/issues/1545)) ([#1545](https://github.com/i098/Crewship/issues/1545)).
- The usage TUI no longer spills about 100 MB of SQLite temp files to disk at every 10 s refresh ([#1549](https://github.com/i098/Crewship/issues/1549)) ([#1549](https://github.com/i098/Crewship/issues/1549)).
- Compare blaze in the fleet health tool with the newest release that has an archive for the host CPU, and show in the row note when a newer release has none ([#1550](https://github.com/i098/Crewship/issues/1550)) ([#1550](https://github.com/i098/Crewship/issues/1550)).
- The usage TUI reads `rtk gain` once per ten minutes, not every minute, so rtk no longer writes about 157 GB a day to its history file ([#1553](https://github.com/i098/Crewship/issues/1553)) ([#1553](https://github.com/i098/Crewship/issues/1553)).
- `dia-cookies refresh` says what a 404 from the Dia debug port means (Dia runs without `--remote-debugging-port=9222`, or another process holds the port); the unit fails on a failed read once the rendered unit and the tool are installed together ([#1557](https://github.com/i098/Crewship/issues/1557)) ([#1557](https://github.com/i098/Crewship/issues/1557)).
- Type the zone lookup of the iMessage bridge as async, so the strict type check of `apps/imessage/zone.ts` reports no error ([#1560](https://github.com/i098/Crewship/issues/1560)) ([#1560](https://github.com/i098/Crewship/issues/1560)).
- Add `dia-cookies import-fleet <profile> --domain SITE`: it merges one profile's cookies for the named sites (never Google) into the fleet browser jar and syncs the fleet browser, so an install from the repository keeps the command ([#1561](https://github.com/i098/Crewship/issues/1561)) ([#1561](https://github.com/i098/Crewship/issues/1561)).
- The token suggestions session scan now stops at 65536 entries instead of 8192, so hosts with more than 43k sessions are read in full ([#1564](https://github.com/i098/Crewship/issues/1564)).
- Keep voxl up after a cookie sync that deletes stale cookies: the voxl guard no longer treats a jar fall written by a sync as a drop, and still stops voxl for a fall that no sync wrote ([#1565](https://github.com/i098/Crewship/issues/1565)) ([#1565](https://github.com/i098/Crewship/issues/1565)).
- A stopped iMessage slot no longer leaves the front unit down: the front exits 1 (not 78) and restarts, and every start of a slot also starts `fm-imessage.service` ([#1567](https://github.com/i098/Crewship/issues/1567)) ([#1567](https://github.com/i098/Crewship/issues/1567)).
- Each fleet storage guard FILL line now names the heaviest disk writers by cgroup, process and rate, so a build job shows as the cause ([#1568](https://github.com/i098/Crewship/issues/1568)) ([#1568](https://github.com/i098/Crewship/issues/1568)).
- Tracks the removal of three models from the host omp config; the new tracked file and test keep them out ([#1569](https://github.com/i098/Crewship/issues/1569)) ([#1569](https://github.com/i098/Crewship/issues/1569)).
- Token suggestions walk now sees every session directory; the scan still reads only the newest files, up to its file and byte limits ([#1571](https://github.com/i098/Crewship/issues/1571)).
- Track the host omp extension `ratchet-omp.ts` in `blueprint/config` and install it on every apply. `ratchet approve` now works with arguments or an output pipe such as `| tail -3`; before, only the bare command was accepted and the gate stopped the push of an agent again ([#1572](https://github.com/i098/Crewship/issues/1572)) ([#1572](https://github.com/i098/Crewship/issues/1572)).
- The stranded-wake omp extension now sends its wake with `deliverAs: "steer"`, so the wake starts a turn in an idle firstmate session whatever the last context message is ([#1575](https://github.com/i098/Crewship/issues/1575)) ([#1575](https://github.com/i098/Crewship/issues/1575)).
- The Firstmate patch layer now has `--local` for a fork home: it layers the patches on the checkout's own HEAD, detached or ahead of `origin/main`, and the refusal of the default apply prints that command. The patch README names one command for each home on this server ([#1583](https://github.com/i098/Crewship/issues/1583)).
- The iMessage desk session now runs in a systemd sandbox that cannot stop or redeploy the bridge or write to the live slots, `stage/` or the unit files (takes effect with the next bridge deploy) ([#1584](https://github.com/i098/Crewship/issues/1584)).
- The iMessage desk counts only a short answer such as `approve` or `go` as an approval; a question or a text that only mentions the word no longer blocks a message to a mate ([#1585](https://github.com/i098/Crewship/issues/1585)) ([#1585](https://github.com/i098/Crewship/issues/1585)).
- The imessage-deploy tool no longer starts a deploy from inside the cgroup of a bridge unit, which stopped its own slot and left the line down ([#1586](https://github.com/i098/Crewship/issues/1586)) ([#1586](https://github.com/i098/Crewship/issues/1586)).
- The imessage-deploy tool now copies the old slot beside itself after each swap and appends the slot, commit and hash of each deploy to `deploys.jsonl` ([#1590](https://github.com/i098/Crewship/issues/1590)) ([#1590](https://github.com/i098/Crewship/issues/1590)).
- The iMessage desk model now reads each text of the owner and says whether it is an approval, a choice, a question, an order or talk. No word list or regular expression decides an approval or a hold any more; a handoff to Firstmate is never refused, Firstmate's own reports are never masked, and each reading is logged ([#1591](https://github.com/i098/Crewship/issues/1591), [#1598](https://github.com/i098/Crewship/issues/1598)) ([#1591](https://github.com/i098/Crewship/issues/1591)).
- The firstmate primary watch now sends its wake with `deliverAs: "steer"` instead of `deliverAs: "followUp"`, so the wake starts a turn in an idle firstmate session whatever the last context message is ([#1595](https://github.com/i098/Crewship/issues/1595)) ([#1595](https://github.com/i098/Crewship/issues/1595)).
- The iMessage desk answers a question about a cause, a state or progress only from a source read in the same turn (`fleet_status` or `mate_replies`), or asks the owning mate with `delegate_task`. The desk reads each owner text by its meaning with the `reading` tool, with no word list, and the memory notes of each turn are marked as old notes ([#1596](https://github.com/i098/Crewship/issues/1596)) ([#1596](https://github.com/i098/Crewship/issues/1596)).
- Patch 0009 no longer breaks the Firstmate test `test_ask_await_close_round_trip`: the decision-queue suite now closes records through a send stub, so the whole patch layer passes it ([#1597](https://github.com/i098/Crewship/issues/1597)) ([#1597](https://github.com/i098/Crewship/issues/1597)).
- The Firstmate watcher no longer repeats a signal wake for a status line that the wake drain already presented ([#1600](https://github.com/i098/Crewship/issues/1600)) ([#1600](https://github.com/i098/Crewship/issues/1600)).
- The iMessage bridge has an authenticated `POST /send-direct` route that sends one text with no desk turn and no model call, for the dead-man alarm; it is off until `IMESSAGE_DIRECT_SEND_TOKEN` is set ([#1604](https://github.com/i098/Crewship/issues/1604)) ([#1604](https://github.com/i098/Crewship/issues/1604)).
- On start, the iMessage bridge files every owner text that has no answer to the first mate inbox and starts no desk turn ([#1605](https://github.com/i098/Crewship/issues/1605)).
- With bin/fm-check-mate-model.sh the firstmate home flags a second mate whose live model is outside the omp allowlist or off the model that config/secondmate-harness names. ([#1609](https://github.com/i098/Crewship/issues/1609)) ([#1609](https://github.com/i098/Crewship/issues/1609)).
- The steering-inbox ring re-reads the composer after a delivery attempt and submits a stuck copy of its doorbell line once, and the watcher runs that check also when no message is pending ([#1610](https://github.com/i098/Crewship/issues/1610)) ([#1610](https://github.com/i098/Crewship/issues/1610)).
- A second mate restarts once at its first idle moment after the omp model allowlist changes: `fm-secondmate-restart.sh --after-allowlist-change` is a check that a supervision pass can run ([#1611](https://github.com/i098/Crewship/issues/1611)) ([#1611](https://github.com/i098/Crewship/issues/1611)).
- A decision close with no live worker record now writes the resolution to the first mate's open-decisions ledger and returns 0, so the board stops listing the stale decision; a live worker keeps resolving through `fm-send --resolve-key`, and any other send failure still returns 1 with the reason on stderr ([#1612](https://github.com/i098/Crewship/issues/1612)) ([#1612](https://github.com/i098/Crewship/issues/1612)).
- `fm-control relaunch` keeps the output of its launch in `state/<id>.relaunch.log` and prints its last lines when the launch fails, and it refuses before it stops the old agent when a spawn lock for the task stays held or a harness executable is missing; a second mate's liveness lock is held for the whole relaunch, so the watcher cannot respawn the mate that was just stopped, and a launch that fails after the stop leaves its reason in the status file and the journal ([#1613](https://github.com/i098/Crewship/issues/1613)). The patch runs in no Firstmate home yet ([#1613](https://github.com/i098/Crewship/issues/1613)).
- A failed or refused mate relaunch keeps the prior `state/<id>.meta`, and a spawn that its spawn lock refuses prints one error line that names the lock holder and the age of the lock ([#1614](https://github.com/i098/Crewship/issues/1614)) ([#1614](https://github.com/i098/Crewship/issues/1614)).
- A second mate whose last relaunch attempt failed stays relaunchable: a missing Herdr pane is read as closed on purpose only when no failed attempt is behind it, and a successful relaunch removes a stale closed marker ([#1615](https://github.com/i098/Crewship/issues/1615)) ([#1615](https://github.com/i098/Crewship/issues/1615)).
- The iMessage bridge deploy accepts a command line, such as `systemctl --user`, in `FM_DEPLOY_SYSTEMCTL` and no longer fails with `Executable not found in $PATH` ([#1620](https://github.com/i098/Crewship/issues/1620)) ([#1620](https://github.com/i098/Crewship/issues/1620)).
- The `image` maintenance step now removes containers in state `dead`, which an interrupted build of the CI runner image leaves behind ([#1621](https://github.com/i098/Crewship/issues/1621)).
  Docker 29 accepts no `status` filter on `container prune`, so the step lists the dead containers and removes them with `docker rm` ([#1621](https://github.com/i098/Crewship/issues/1621)).
- A second mate answer with no `corr=` token now gets one informational note in the parent status file instead of looking like silence; this is the Firstmate patch `0020`, and it runs in no Firstmate home yet ([#1625](https://github.com/i098/Crewship/issues/1625)) ([#1625](https://github.com/i098/Crewship/issues/1625)).
- An escalation for a delivery that was never proven now ends: the recovery send runs once after 30 minutes while the mate endpoint is alive, and the record closes with one `resolved` line after 6 hours with no delivery marker; this is the Firstmate patch `0021`, and it runs in no Firstmate home yet ([#1626](https://github.com/i098/Crewship/issues/1626)) ([#1626](https://github.com/i098/Crewship/issues/1626)).
- The iMessage front desk no longer refuses an owner order of work in its own words: the bridge refuses such a reply and the desk hands the order to Firstmate ([#1630](https://github.com/i098/Crewship/issues/1630)) ([#1630](https://github.com/i098/Crewship/issues/1630)).
- The iMessage front desk texts a deadline only with a date that a fresh source of the same turn holds, and otherwise says it does not know ([#1631](https://github.com/i098/Crewship/issues/1631)) ([#1631](https://github.com/i098/Crewship/issues/1631)).
- The iMessage stuck watch now counts a mate's status file and a `working` pane as signs of life, so a working mate is not reported stuck; the owner text says only that notes are unread since a time ([#1632](https://github.com/i098/Crewship/issues/1632)).
- `fm-imessage` now prints the curl error at the first failed try and a waiting line to stderr while it retries, instead of staying silent ([#1633](https://github.com/i098/Crewship/issues/1633)) ([#1633](https://github.com/i098/Crewship/issues/1633)).
- The iMessage bridge rebuilds its last 10 owner texts from the routing log at start, so `fm-imessage --reply-id ID` still finds an id after a restart ([#1634](https://github.com/i098/Crewship/issues/1634)) ([#1634](https://github.com/i098/Crewship/issues/1634)).
- A HEIC photo sent to the iMessage bridge is decoded in full to a JPEG before the desk reads it, so the desk no longer sees only the first 512x512 tile ([#1636](https://github.com/i098/Crewship/issues/1636)) ([#1636](https://github.com/i098/Crewship/issues/1636)).
- The usage display runs `rtk gain -f json` at most once per 15 minutes, and after a restart it reuses the reading saved in its snapshot ([#1637](https://github.com/i098/Crewship/issues/1637)) ([#1637](https://github.com/i098/Crewship/issues/1637)).
- The main firstmate home has a complete patch layer: the five patches already on it keep their commits, and seven more patches stack on top ([#1643](https://github.com/i098/Crewship/issues/1643)) ([#1643](https://github.com/i098/Crewship/issues/1643)).
- The no-server-tools desks (iMessage and Instagram) start omp with `--tools=zoom --only-mcp=none --no-lsp` instead of `--no-tools`, which omp 19.4 refuses together with `-e`, and the desk reads a `REACT:` or `SKIP` verdict after narration, so narration is never sent as a text ([#1646](https://github.com/i098/Crewship/issues/1646)) ([#1646](https://github.com/i098/Crewship/issues/1646)).
- The stuck-session watch times unread inbox notes only while a session is idle; a session in one live turn gets no bump and one owner text at the busy limit ([#1648](https://github.com/i098/Crewship/issues/1648)) ([#1648](https://github.com/i098/Crewship/issues/1648)).
- A status line whose time tag holds no digits, such as `[at=%s]`, now gets the current time when Firstmate stamps it, so the line no longer sits in the status file with no time ([#1651](https://github.com/i098/Crewship/issues/1651)) ([#1651](https://github.com/i098/Crewship/issues/1651)).
- A desk provider and model that the host config sets stay vetted by the iMessage bridge across installs: the unit renders `FM_IMESSAGE_DESK_VETTED` ([#1655](https://github.com/i098/Crewship/issues/1655)) ([#1655](https://github.com/i098/Crewship/issues/1655)).
- A desk no longer answers a direct question from the owner with a tapback: the Instagram desk drops the reaction, and its prompt asks for one short text for a question or a task ask ([#1657](https://github.com/i098/Crewship/issues/1657)) ([#1657](https://github.com/i098/Crewship/issues/1657)).
- CI downloads Bun through the API with the workflow token, because the setup-bun action fetched the release asset with no token and stopped with HTTP 403 when many runs started together ([#1660](https://github.com/i098/Crewship/issues/1660)) ([#1660](https://github.com/i098/Crewship/issues/1660)).
- A text that the Instagram cap refuses now goes to the operator through iMessage, waits in a pending file for the next free slot, and gives Firstmate one note; `fm-insta-reply` exits 75 and prints the first free slot ([#1662](https://github.com/i098/Crewship/issues/1662)) ([#1662](https://github.com/i098/Crewship/issues/1662)).
- One Yes on a live front-desk offer (a typed Yes or a thread reply, to an offer text or an offer poll) now sends the offered task once; no tool refusal tells the desk to call the tool it just called; a work request goes to the mate with the owner's words; and a desk text states a repository fact or a worker start only after a read in the same turn ([#1665](https://github.com/i098/Crewship/issues/1665)) ([#1665](https://github.com/i098/Crewship/issues/1665)).
- `fm-imessage --outcome` now prints the verdict of the desk review: `sent`, `held: <reason>` or `dropped: <reason>`. A report that is not sent writes an `outcome-held` or `outcome-dropped` line with the reason in `desk.log`, and `sent.jsonl` records only a report that was sent ([#1668](https://github.com/i098/Crewship/issues/1668)) ([#1668](https://github.com/i098/Crewship/issues/1668)).
- The storage fill note now waits for two consecutive growing intervals before it warns, so a short CI burst no longer predicts a full disk ([#1669](https://github.com/i098/Crewship/issues/1669)) ([#1669](https://github.com/i098/Crewship/issues/1669)).
- CI now checks the Bun download against the SHASUMS256.txt that the same latest release publishes, so a tampered or truncated archive fails the job before any Bun command runs ([#1671](https://github.com/i098/Crewship/issues/1671)) ([#1671](https://github.com/i098/Crewship/issues/1671)).
- The iMessage desk no longer calls an Inception model when it runs on another model: the voice pass of a subagent answer, the front, the status answer and the STE rewrite use the desk model, and `inception/mercury-3` leaves the vetted desk models and the dispatch menu (simple coding uses `deepseek/deepseek-flash` at effort `high`). A subagent call sends at most 32,768 bytes of memory view, and its voice pass writes a `voice` token row ([#1675](https://github.com/i098/Crewship/issues/1675)).
- `reviewOutcome` keeps every link of a report: a rewrite that drops a link written inside a sentence now sends that link on its own line as one more bubble ([#1676](https://github.com/i098/Crewship/issues/1676)) ([#1676](https://github.com/i098/Crewship/issues/1676)).
- The desk monitor no longer texts the owner that a mate is stuck while the status file of that mate changed within the stuck limit; the note to the mate stays ([#1677](https://github.com/i098/Crewship/issues/1677)) ([#1677](https://github.com/i098/Crewship/issues/1677)).
- A fake clock in the Instagram DM tests no longer moves the clock of the standard library, so a held answer waits for its free slot on a slow host ([#1678](https://github.com/i098/Crewship/issues/1678)) ([#1678](https://github.com/i098/Crewship/issues/1678)).
- Bun desk tests (`desk-session.test.ts`, `desk-session-turn.test.ts`) no longer write their fake 90000-token rows into the host's live token log: each file now points `STATE_DIRECTORY` at a temp directory and asserts the row lands there ([#1680](https://github.com/i098/Crewship/issues/1680)) ([#1680](https://github.com/i098/Crewship/issues/1680)).
- The firstmate patch layer skips a patch that edits a file the checkout lacks, such as on a second-mate home, prints one `skip` line, and applies the other patches ([#1695](https://github.com/i098/Crewship/issues/1695)) ([#1695](https://github.com/i098/Crewship/issues/1695)).
- The self-heal natives check of the iMessage bridge accepts the single `pi_natives.linux-x64.node` file of omp 19.4, so a new slot starts on that omp ([#1697](https://github.com/i098/Crewship/issues/1697)) ([#1697](https://github.com/i098/Crewship/issues/1697)).
- The iMessage bridge now treats the owner's wafer desk (`wafer DeepSeek-V4.1-Flash-1017`) as a vetted desk, so `fm-imessage --outcome` and direct desk answers work on the host that runs it ([#1700](https://github.com/i098/Crewship/issues/1700)) ([#1700](https://github.com/i098/Crewship/issues/1700)).
- Desk 401 and undefined notes fixed: sessions forward the provider's own key; textless events no longer reach memory; a 401 is logged loudly and texted once ([#1712](https://github.com/i098/Crewship/issues/1712)).
- The Nix render reads the `#jinja2:` first line of an Ansible template as settings, as Ansible does, and no longer writes it into the file, so the runner-up config of a Nix host is valid JSON ([#1727](https://github.com/i098/Crewship/issues/1727)) ([#1727](https://github.com/i098/Crewship/issues/1727)).
- A host with the firstmate and development profiles finishes `./ship.sh launch` again: the webhook and token acceleration units no longer stop the run with "ansible_managed is undefined" ([#1731](https://github.com/i098/Crewship/issues/1731)) ([#1731](https://github.com/i098/Crewship/issues/1731)).
- A Nix takeover, bootstrap or pull no longer restarts every running user unit through sd-switch, and every home activation reloads the user manager and starts the enabled user timers ([#1734](https://github.com/i098/Crewship/issues/1734)) ([#1734](https://github.com/i098/Crewship/issues/1734)).
- A home-manager switch installs every file under the Firstmate `state/` directory (the `*.check.sh` checks) as a regular owner file with mode 0700 instead of a symlink into the Nix store, so the Firstmate watcher runs them again ([#1738](https://github.com/i098/Crewship/issues/1738)).
- A Herdr server already running outside `herdr.service` (for example from a login scope) is now refused by an `ExecCondition=` guard with one alert, instead of retried in a loop; the unit also allows at most 3 starts in 5 minutes ([#1743](https://github.com/i098/Crewship/issues/1743)) ([#1743](https://github.com/i098/Crewship/issues/1743)).
- The runner-up guard decides by free GB for the running places, not by disk percent, so a disk that rests between `resume_pct` and `pause_pct` no longer keeps every coordinator stopped for hours; the percent levels stay as the fallback when `docker ps` or `df` gives no answer ([#1745](https://github.com/i098/Crewship/issues/1745)) ([#1745](https://github.com/i098/Crewship/issues/1745)).
- The `crewship-pull` home switch runs with one local build job, so files no cache serves (such as `hm-news.json`) build instead of failing the pull ([#1750](https://github.com/i098/Crewship/issues/1750)) ([#1750](https://github.com/i098/Crewship/issues/1750)).
- The iMessage desk sends a task to a second mate as an idempotent fire-and-forget steer with a stable delivery id, waits up to 30 s for it, and tries once more after a lost receipt, so a slow `fm-send` no longer ends in "couldn't verify delivery" and a retry cannot deliver twice ([#1754](https://github.com/i098/Crewship/issues/1754)) ([#1754](https://github.com/i098/Crewship/issues/1754)).
- The unii memory extension skips print mode (`omp -p`), and the api-anything step keeps `subliminal` in `disabledServers` of the omp `mcp.json`, so a Nix switch no longer reverts both host fixes ([#1740](https://github.com/i098/Crewship/issues/1740)).

## [0.4.11] - 2026-12-05

### Added

- Added a commute brief: when the shared location starts moving toward a tagged `home` or `office`, the bridge sends one card with the open decisions and the finished work since the last card, once per trip ([#1478](https://github.com/i098/Crewship/issues/1478)).
- `build-gate` gains a worker pool (`BUILD_GATE_WORKER_SLOTS`, default 4) for host worker builds and tests, with a `blaze` shim beside the `cargo` one, and the install puts the shims before rustup's binaries on the worker shell path ([#1499](https://github.com/i098/Crewship/issues/1499)).
- A fresh ship or scout spawn now reads provider quota headroom before launch and defers with exit 75 when neither the chosen model nor any model of its fallback chain has quota left. Worker fallback chains in `blueprint/config/omp.yml` now list worker models only ([#1501](https://github.com/i098/Crewship/issues/1501)).
- Added `blueprint/skills/README.md`, the rules for adding a skill to the skills folder ([#1515](https://github.com/i098/Crewship/issues/1515)).

### Changed

- The Rex recipe for a Mac without SSH in `docs/security.md` now names the macOS Rex app route, where the app runs the server and its settings switch on Tailscale ([#1403](https://github.com/i098/Crewship/issues/1403)).

### Fixed

- Remove denied models (GPT Sol 6.1, GPT Astra 6, Fable 5.1) from the seeded omp model list and switch roles and fallback chains to Fable 5.2 ([#1502](https://github.com/i098/Crewship/issues/1502)).
- Drop a keyless repeat text when the same content went out in the last 30 minutes, while a keyed text keeps the same-day rule and a desk answer always goes out ([#1503](https://github.com/i098/Crewship/issues/1503)).
- Make the fifth build-gate worker slot wait test deterministic so it does not depend on host scheduling ([#1510](https://github.com/i098/Crewship/issues/1510)).
- Closing a decision on the decision board (answering or dismissing it) now also resolves the decision in the first mate's open-decisions ledger for the same key, so the first mate stops asking about a decision the captain already closed ([#1511](https://github.com/i098/Crewship/issues/1511)).
- fm-imessage now turns a literal backslash-n into a real line break, so a URL followed by `\n\n` stays a working link ([#1514](https://github.com/i098/Crewship/issues/1514)).
- A runner-up job that the build gate holds on a busy disk or io no longer waits for a runner that runner-up removes at its idle timeout: the docker shim asks the gate for a free slot only (`BUILD_GATE_SLOTS_ONLY`), a new place with no flag still waits on disk and io, and the disk guard still pauses new places ([#1519](https://github.com/i098/Crewship/issues/1519)).
- Firstmate now requires a guarded merge in the turn that receives captain approval. Its heartbeat lists approved GitHub pull requests that are still ready and unmerged at the reviewed commit. Worker briefs ask for the verified merge outcome ([#1522](https://github.com/i098/Crewship/issues/1522)).
- Refresh the Firstmate patch layer so it applies again to live upstream Firstmate `main` and a fresh install no longer stops at the layer check ([#1525](https://github.com/i098/Crewship/issues/1525)).
- The iMessage desk monitor texts now read in plain words, a thread reply to a picture carries the newest picture caption, a protected owner order is handed to Firstmate instead of bounced, and the typing indicator stops after 45 seconds ([#1531](https://github.com/i098/Crewship/issues/1531)).
- The iMessage desk rewords a final text the claim guard refused, and acks plus hands off if that also fails ([#1533](https://github.com/i098/Crewship/issues/1533)).

### Security

- Keep iMessage location features off until the owner enables them. Texts held by quiet places before stay held until then ([#1479](https://github.com/i098/Crewship/issues/1479)).

## [0.4.11-rc.1] - 2026-11-29

### Added

- Added quiet places: text commands to tag, list and remove places; non-urgent texts are held while the shared location is inside one, urgent texts pass, and one digest is sent after leaving ([#1477](https://github.com/i098/Crewship/issues/1477)).

### Changed

- Drive provider quota sources (Claude, Codex, GLM, Mercury) from one config template in `tools/usage-tui/quota.ts`. The row builder and the loader read every entry through the same code, so a new provider source needs no code branch there. It still needs its two input fields and its row in the detect list ([#1473](https://github.com/i098/Crewship/issues/1473)).
- Cap blaze's shared store (the ra-jit cache) at 20 GB via `BLAZE_CACHE_MAX` in the managed build environment ([#1497](https://github.com/i098/Crewship/issues/1497)).

### Fixed

- Rebuild the Firstmate patch layer against current upstream and guard fresh installs against upstream drift: the installer falls back to the verified revision when the layer stops fitting, and a daily workflow checks it ([#1491](https://github.com/i098/Crewship/issues/1491)).
- `slk` sends one Slack read text for each agent, workspace and channel in 30 minutes, with a read count, not one text for each read ([#1492](https://github.com/i098/Crewship/issues/1492)).

## [0.4.10] - 2026-11-28

### Added

- Show both DeepSeek coding plans (Max and the normal plan) with their 5h and 7d windows in the usage tracker ([#1057](https://github.com/i098/Crewship/issues/1057)).
- Add scripts/check_pr.py, a pre-push PR check for commit format, issue link, Review plan line and UI screenshots ([#1159](https://github.com/i098/Crewship/issues/1159)).
- Add the structured-thinker public skill for premise-dependent answers ([#1163](https://github.com/i098/Crewship/issues/1163)).
- Apply sets a Treehouse `max_trees` default that scales with the host's cores and RAM; override it with `fleet.max_trees` ([#1165](https://github.com/i098/Crewship/issues/1165)).
- Add the `pick-crewmate-work` skill so Firstmate can turn unfinished work, ready work, or a research question into a concrete brief ([#1166](https://github.com/i098/Crewship/issues/1166)).
- The pull request guide defines review evidence by change kind, and the body check requires GitHub screenshots for listed UI paths ([#1167](https://github.com/i098/Crewship/issues/1167)).
- Add an empty-pane pruner: herdr-prune-empty.timer closes idle bare-shell Herdr panes and the tabs and workspaces they leave empty, with a dry run and a journal line per close ([#1168](https://github.com/i098/Crewship/issues/1168)).
- Add usage-tui-detect: setup detects the host's subscriptions and accounts and writes the usage pane provider list, with a command to re-detect ([#1174](https://github.com/i098/Crewship/issues/1174)).
- The `agents` profile installs the latest `rtk` release, checked against its `checksums.txt`, and wires its command-rewrite hook for Claude Code and omp ([#1175](https://github.com/i098/Crewship/issues/1175)).
- Add a shared build cache for runner-up jobs and worktrees: sccache on the data disk with a size cap, one cargo registry and package stores for local jobs, and per-job target directories that go with the job ([#1178](https://github.com/i098/Crewship/issues/1178)).
- Add local `runner_up.repos` entries with `docker: dind` for jobs that need their own Docker daemon under `runnerup.slice` ([#1179](https://github.com/i098/Crewship/issues/1179)).
- Add the untangle-codebase public skill, vendored unchanged from caldoai/skills, for whole-codebase untangling passes ([#1185](https://github.com/i098/Crewship/issues/1185)).
- Add a helper to the iMessage desk: it handles an install, lookup or read-link ask itself, with tools and environment scoped to the kind, and sends every other ask to Firstmate ([#1189](https://github.com/i098/Crewship/issues/1189)).
- The Usage TUI shows the tokens that `rtk gain` reports as saved, when rtk is installed ([#1190](https://github.com/i098/Crewship/issues/1190)).
- Add an opt-in `crewship.cloudflare_runner` block: it deploys a Cloudflare Worker that runs one container for each GitHub Actions job, and a host dispatcher that gives each queued job of a configured repository a just-in-time runner ([#1203](https://github.com/i098/Crewship/issues/1203)).
- Added the `fleet-health-tui`, `runs-tui` and `lavish-tui` commands to the install, and `launch` now opens each as a Herdr tab in the `machine` workspace beside `schedules`.
  Set `crewship.herdr.fleet_health_tab`, `runs_tab` or `lavish_tab` to `false` to skip a tab; all default to `true` ([#1218](https://github.com/i098/Crewship/issues/1218)).
- Install the latest [tuios](https://github.com/Gaurav-Gosain/tuios) release on every host (checksum verified), list it in fleet health and credits, and add the `machine-tuios` launcher that gathers the machine TUIs into one tuios session ([#1224](https://github.com/i098/Crewship/issues/1224)) ([#1224](https://github.com/i098/Crewship/issues/1224)).
- Create `~/.cargo/config.toml` once with the sccache wrapper and the mold linker on the `development` profile (installing `mold`), and point sccache at `<data_dir>/cache/sccache` through Cargo `[env]`, so every build uses the cache on the data disk ([#1233](https://github.com/i098/Crewship/issues/1233)) ([#1233](https://github.com/i098/Crewship/issues/1233)).
- Add `fm-desk`: lists recent front desk turns and opens the chosen one in omp over a read-only copy of the session file; `fm-desk --follow` streams the next turn live until its final assistant message and a 10 s grace with nothing after it (or 60 s of quiet) and `--loop` keeps following ([#1234](https://github.com/i098/Crewship/issues/1234)).
- Check each desk reply for Simplified Technical English with Vale before it is sent, and send one model rewrite when the check fails ([#1238](https://github.com/i098/Crewship/issues/1238)).
- Add `cf-sandbox`, a bubblewrap wrapper that runs a test command with a private HOME, runtime directory, `/tmp` and pid space and no path to the live Herdr or TUIOS sockets; the `agents` profile installs it with `bubblewrap`, and the repository test step runs through it ([#1240](https://github.com/i098/Crewship/issues/1240)) ([#1240](https://github.com/i098/Crewship/issues/1240)).
- `runner-up-guard.timer` stops the runner-up coordinators when the data disk is at or above 88% and starts them again below 85%; running jobs finish (`pause_pct`, `resume_pct`) ([#1241](https://github.com/i098/Crewship/issues/1241)).
- `build-gate` puts runner-up jobs and host Cargo builds (through a `cargo` shim) behind one shared job pool with one host-wide slot count, and holds them while `/sdc-disk` is above 85% or io pressure is above 40. The `codex-gpui`-first rollout is a host step ([#1247](https://github.com/i098/Crewship/issues/1247)).
- The browser ladder is now obscura (headless) -> chrome (headless) -> voxl (headed; the agent clicks Turnstile itself), and at each tier the agent first tries without the proxy, then with `fleet-browser up <tier> --proxy`, which routes that tier through a Geonode residential sticky session; Dia is only for cookie pulls ([#1250](https://github.com/i098/Crewship/issues/1250)) ([#1250](https://github.com/i098/Crewship/issues/1250)).
- Add `fm-status-card`, a visual status card 1170 px wide: one row per project with a progress bar, big merged, open and today counts and state chips, plus load, RAM and disk gauges, in a dark or a light theme. It reads the `fm-text-card` text format or JSON, and `--send` texts the PNG ([#1251](https://github.com/i098/Crewship/issues/1251)).
- Make the iMessage line self-heal: a systemd watchdog fed by the bridge health check, automatic pi-natives repair, and one alert on the second failed heal ([#1257](https://github.com/i098/Crewship/issues/1257)).
- The browser rules now follow the final ladder (obscura, chrome headless, chrome headed in voxl, each direct first and then through the Geonode proxy) and fire on Cloudflare Turnstile blocks and on waiting for the owner's Mac, and `never-bounce-login-back-to-the-owner` ships with the recipe ([#1261](https://github.com/i098/Crewship/issues/1261)) ([#1261](https://github.com/i098/Crewship/issues/1261)).
- The runner-up guard pauses the `io_heavy` coordinators, newest start first, when IO pressure stays above 40% for 3 minutes, and starts them again, one per run, after it stays below 40% for 2 minutes; `runner-up-maintain io-pause <unit...>` records manual pauses for the same resume ([#1262](https://github.com/i098/Crewship/issues/1262)).
- Add the MIT-licensed stack-diagram public skill by caru-ini, vendored unchanged at commit `1ed53e3`, for architecture diagrams with official logos ([#1264](https://github.com/i098/Crewship/issues/1264)).
- `gh-read-token` gives the fleet's read-only GitHub calls an app installation token, so they stop spending the user token's REST budget ([#1266](https://github.com/i098/Crewship/issues/1266)).
- The Usage TUI hides detected providers with no key in use or no use in the last 7 days (Claude, Codex, the DeepSeek reseller, Mercury and GLM always show) and adds a GitHub API row with the core and graphql requests left and the reset time ([#1267](https://github.com/i098/Crewship/issues/1267)).
- A usage notifier (`tools/usage-notify`) texts one line when a quota window drops below each 10% step and once when its burn rate accelerates ([#1272](https://github.com/i098/Crewship/issues/1272)).
- `board-phone-fit` checks that a board fits a 390x844 phone and prints shared mobile CSS; agents run it before they send a board link, and PR-preview boards now fit a phone ([#1274](https://github.com/i098/Crewship/issues/1274)).
- Usage TUI writes a quota snapshot after each refresh, which triggers the usage notifier ([#1291](https://github.com/i098/Crewship/issues/1291)).
- The iMessage bridge now installs through `imessage-deploy.ts`, a rolling blue/green deploy: the new build starts beside the old one, must pass a health gate (natives, one desk stub reply, Photon connect, `/health`), takes over the line under a lock, and rolls back on any failure, so an upgrade no longer leaves the line down for about 100 s or live with broken natives ([#1303](https://github.com/i098/Crewship/issues/1303)).
- An opt-in `signal` block installs `signal-cli` and a Signal bridge that saves a `secret NAME=value` note from Note to Self into the secrets file, deletes the note with `remoteDelete`, and replies `saved NAME` (see apps/signal/README.md). The block needs an x86_64 host ([#1334](https://github.com/i098/Crewship/issues/1334)).
- The CI runner image now includes `tmux` and a preinstalled Node LTS in `/opt/hostedtoolcache` ([#1337](https://github.com/i098/Crewship/issues/1337)).
- Resolve `crewship.data_dir: auto` (the new default) to the largest mounted data disk of 100 GiB or more on a fresh account, so pools and tool caches start off the system disk. Accounts with an existing `~/.treehouse` keep the legacy layout; `data_dir: ""` opts out ([#1339](https://github.com/i098/Crewship/issues/1339)).
- A slot with an empty tool cache now copies the runner image's preinstalled Node LTS from `/opt/hostedtoolcache` into it, so `actions/setup-node` does not download Node again on a new pool host ([#1345](https://github.com/i098/Crewship/issues/1345)).
- Add a desk guard that refuses a reply naming the owner in the third person, so the text cleaner no longer turns it into broken second person ([#1357](https://github.com/i098/Crewship/issues/1357)).
- The `cloudflare_runner` dispatcher takes an optional `kvz` block per repository: its Linux jobs run on a shared Kubernetes cluster while `kvz-idle-check.sh` says it is idle, and on the local host otherwise. Fork pull requests never go to the cluster. See `docs/cloudflare-runner.md` ([#1363](https://github.com/i098/Crewship/issues/1363)).
- Add a web chat page to the iMessage bridge: it shows the thread with images, updates live, and files typed text as an inbox note marked `[web chat]`. It is off until `imessage.web` is set and listens on the loopback address only. The page has no sign-in of its own: publish it only with `tailscale serve` or behind an access gateway that enforces sign-in on public requests ([#1388](https://github.com/i098/Crewship/issues/1388)).
- The iMessage desk now texts the owner one short line for each relay to a second mate: which mate got which text, cut to 80 characters. Closes #1390 ([#1390](https://github.com/i098/Crewship/issues/1390)).
- The iMessage bridge now detects a main session or second mate that sits on a prompt or leaves its inbox notes unread, bumps it, and texts the owner once per incident ([#1391](https://github.com/i098/Crewship/issues/1391)).
- Let the iMessage front desk answer omp selection prompts on a pane and run allowlisted scripts. The desk refuses prompts and scripts that concern credentials, payments or public posts ([#1394](https://github.com/i098/Crewship/issues/1394)).
- Document how to reach a Mac without SSH by using Rex over Tailscale ([#1403](https://github.com/i098/Crewship/issues/1403)).
- The `gws-<label>` mail wrapper texts the owner which agent read which mail and why, without the subject, body, links or digit-bearing sender words ([#1409](https://github.com/i098/Crewship/issues/1409)) ([#1409](https://github.com/i098/Crewship/issues/1409)).
- Track fm-call in apps/imessage and send one critical Bark page when a ring goes unanswered ([#1410](https://github.com/i098/Crewship/issues/1410)).
- Add the prune-tests public skill, vendored unchanged from caldoai/skills, to remove tests that guard no behavior ([#1411](https://github.com/i098/Crewship/issues/1411)).
- Texts the owner once when an agent starts using a browser: which browser on the fleet ladder or Dia, what for, and the open tabs in each ([#1413](https://github.com/i098/Crewship/issues/1413)) ([#1413](https://github.com/i098/Crewship/issues/1413)).
- Document how to set up Witch for live view and replay of agent sessions on Crewship hosts ([#1414](https://github.com/i098/Crewship/issues/1414)).
- Add `fm-token-accel`, a Rust service that texts a usage status card (rate now, rate before, top 3 consumers, quota left) when the fleet token rate speeds up past a threshold, with a cooldown and quiet hours 00:00 to 08:00 Pacific time ([#1415](https://github.com/i098/Crewship/issues/1415)).
- Give the iMessage desk `write_file` and `send_file` tools, guarded by a durable atomic claim per owner text and per action (`fm-claim`), so the desk and Firstmate never repeat an action ([#1417](https://github.com/i098/Crewship/issues/1417)).
- Add a public skill for resumable file downloads with `aria2c` and for video and audio downloads with `yt-dlp` ([#1435](https://github.com/i098/Crewship/issues/1435)).

### Changed

- The Usage TUI drops the direct DeepSeek row; the `deepseek (reseller)` row shows 5h and 7d percent left and reset time from the reseller quotaMe call instead of money spent ([#1173](https://github.com/i098/Crewship/issues/1173)).
- Refresh the herdr sidebar worker line (issue, +/- lines, files, PR) every 30 seconds instead of up to 5 minutes, with git run at low priority and capped at 2 concurrent calls ([#1177](https://github.com/i098/Crewship/issues/1177)).
- `runner_up` now needs its own `repos` list and no longer takes repositories, caps or `data_dir` from the deprecated `ci_pool`, and the `ci-pool` Herdr tab is gone. `crewship.herdr.ci_pool_tab` is removed in #1187 ([#1186](https://github.com/i098/Crewship/issues/1186)).
- Write front desk replies in ASD-STE100 Simplified Technical English instead of the short, blunt style ([#1215](https://github.com/i098/Crewship/issues/1215)).
- Give omp watcher arms 45 s to become ready and 10 s to retire on a loaded host, through the managed shell and Herdr environment (#1306) ([#1306](https://github.com/i098/Crewship/issues/1306)).
- The README, two docs, the npm package description and the crewship.si title, description and structured data now name the same search phrases: set up AI coding agents on a VPS, run parallel coding agents, self-hosted AI coding agent server, and coding agent orchestrator ([#1320](https://github.com/i098/Crewship/issues/1320)).
- Run only the tests that a change affects in the validation test step, with pytest-testmon; GitHub CI keeps the full suite. Any changed non-Python file, or an unknown merge base, runs the full suite ([#1359](https://github.com/i098/Crewship/issues/1359)).
- Run the token suggestion and other non-pytest smoke steps in the new `config_smokes` CI job, so Python test shard 1 no longer takes longer than the other shards ([#1377](https://github.com/i098/Crewship/issues/1377)).
- Shard the project database runtime smoke job over four parallel labs so it finishes in about a quarter of the serial time ([#1378](https://github.com/i098/Crewship/issues/1378)).
- Split the CI Python test shards by measured duration (tests/shard_durations.json) so they finish together ([#1381](https://github.com/i098/Crewship/issues/1381)).
- Running /no-mistakes before review is optional for contributors. A maintainer runs it on a direct PR ([#1407](https://github.com/i098/Crewship/issues/1407)).
- Require Refs #N in PR bodies and reject closing keywords in bodies, titles, and commit messages: a merge never closes an issue ([#1445](https://github.com/i098/Crewship/issues/1445)).
- Cap the sccache compile cache at 20 GB by default (was 150 GB) on the host and in runner job containers; the cache churned about 28 MB a second at a 6 percent hit rate ([#1460](https://github.com/i098/Crewship/issues/1460)).
- The runner-up guard also pauses when the free space is below `job_gb` (default 30 GB) for each running place, and the default pause and resume levels are now 80% and 75%, below the 85% stop of the build gate ([#1462](https://github.com/i098/Crewship/issues/1462)).
- Add a shared config template for usage quota resellers, so a new reseller needs one entry in `tools/usage-tui/resellers.ts` and no code branch ([#1473](https://github.com/i098/Crewship/issues/1473)).

### Removed

- Removed the `crewship.ci_pool` feature: its task, script, docs, `ci-pool-tui`, schema entry, `ship.py` checks, tests and `ci-pool-smoke` workflow. Use `runner_up`. A config that still sets `ci_pool` or `herdr.ci_pool_tab` is now refused. Apply stops and disables the units an earlier apply made (`ci-runner@*`, `ci-pool-watch`, `ci-pool-image`) and leaves their files on the host ([#1187](https://github.com/i098/Crewship/issues/1187)).
- Remove the browsers tuios view and its maintenance script, which the owner asked to remove ([#1228](https://github.com/i098/Crewship/issues/1228)) ([#1228](https://github.com/i098/Crewship/issues/1228)).

### Fixed

- Fix release-artifact.yml on a stable release: no longer marks the draft latest, which gh rejects, so the files attach; publication sets latest ([#1161](https://github.com/i098/Crewship/issues/1161)).
- Fix the empty-pane pruner so prose after `home:` in secondmates.md is no longer read as a home path ([#1171](https://github.com/i098/Crewship/issues/1171)).
- The Usage TUI shortens reseller DeepSeek plan labels (for example `deepseek max`) and cuts every row name to the account column with an ellipsis, so all bars start in the same column ([#1181](https://github.com/i098/Crewship/issues/1181)).
- Fix the iMessage desk prompt: a link read or web lookup, also after the desk's own refused read, goes to the helper instead of Firstmate ([#1194](https://github.com/i098/Crewship/issues/1194)).
- The location command no longer fails with HTTP 500, and `fm-location --check` prints the age and accuracy of the shared location without coordinates ([#1196](https://github.com/i098/Crewship/issues/1196)).
- Set the runner-up slice write caps from the recipe (`io_write_device`, `io_write_mb` 120, `io_write_iops` 600), so a low runtime cap no longer starves CI jobs for hours ([#1199](https://github.com/i098/Crewship/issues/1199)).
  The runner-up cleanup runs its three prune steps one by one with a time limit, so one failed or hung step no longer skips the others and lets the build cache grow ([#1199](https://github.com/i098/Crewship/issues/1199)) ([#1199](https://github.com/i098/Crewship/issues/1199)).
- The runner-up cleanup trims the build cache with `--keep-storage`, which the legacy `docker builder prune` accepts, so the hourly unit no longer fails ([#1201](https://github.com/i098/Crewship/issues/1201)) ([#1201](https://github.com/i098/Crewship/issues/1201)).
- The job image creates `~/.cargo` and `~/.cache` owned by the runner user, so a job can install a Rust toolchain with the shared build cache mounted ([#1209](https://github.com/i098/Crewship/issues/1209)) ([#1209](https://github.com/i098/Crewship/issues/1209)).
- Fix the Cloudflare runner dispatcher: its start request to the Worker is no longer refused with 403 (error 1010) ([#1213](https://github.com/i098/Crewship/issues/1213)).
- Every owner-visible front desk prompt now carries one shared ASD-STE100 style rule, because the live session prompt told the desk to write like a text message ([#1221](https://github.com/i098/Crewship/issues/1221)).
- The iMessage bridge no longer logs `SQLITE_READONLY` when it loads OMP authentication, because it reads a private snapshot of the OMP database ([#1229](https://github.com/i098/Crewship/issues/1229)).
- Runner-up jobs start with `CARGO_BUILD_JOBS` set to the CPUs of the job and `MOLD_JOBS=1`, so a Rust job starts no more compiles than its CPU share, and only one mold link runs at a time in the job ([#1232](https://github.com/i098/Crewship/issues/1232)).
- Write one "delivery may be incomplete" note for each message and skip the note when the mate inbox already holds the request id ([#1239](https://github.com/i098/Crewship/issues/1239)).
- Fix the runner-up guard unit: quote the instance list so the guard stops every coordinator, not only the first one ([#1246](https://github.com/i098/Crewship/issues/1246)).
- Cut the REST calls of the cf-runner dispatcher (default poll 60 s, ETag conditional reads) and give the gh guard a 60 s read cache that also covers `-X GET` ([#1252](https://github.com/i098/Crewship/issues/1252)).
- Look up the Herdr sidebar pull request only on a branch change, a new local HEAD or when the cached result expires (10 minutes after a hit, 1 minute after no PR was found, 5 minutes after a failed lookup), share the result on disk between omp processes, and skip the default branch and branches with no commits beyond it ([#1253](https://github.com/i098/Crewship/issues/1253)).
- Fix the iMessage v2 desk: a handed-off text with no answer after five minutes now files one more Firstmate inbox note. The bridge persists that note in the routing log and skips texts older than two hours at startup, so a restart does not repeat it ([#1254](https://github.com/i098/Crewship/issues/1254)).
- Fix a stuck front-desk turn. Cause: the pi-natives 18.17.0 `.node` files were missing from the bun cache, so front masking was off. Every desk turn then handed off, and typing stayed on until delivery. A turn over 150 s now hands off to Firstmate and sends one honest reply. Desk typing now stops at a handoff or an empty turn ([#1255](https://github.com/i098/Crewship/issues/1255)).
- Add the omp extension `fm-stranded-wake.ts`: a firstmate home that sits idle with an owner note or watcher wake waiting over 45 s now gets a turn, so a context compaction no longer leaves main silent. The iMessage desk tells the owner once, in plain words, when it woke main ([#1256](https://github.com/i098/Crewship/issues/1256)).
- The status card counts "today" from local midnight in `STATUS_CARD_TZ`, else `TZ`, else the host time zone, not from midnight UTC. `fm-status-card --today-start` prints that time. The sender passes it as the JSON field `today_since`, and the card footer then names the zone. Without `today_since` the card prints no zone footer ([#1260](https://github.com/i098/Crewship/issues/1260)).
- Fix three causes of the iMessage test failures on main: cf-sandbox now mounts the bun package cache, test records use today's date, and the desk stub answers omp model discovery ([#1271](https://github.com/i098/Crewship/issues/1271)).
- A status card send now waits longer for Chrome on a busy host. `fm-text-card` waits up to 300 s when the load per core is high, and `fm-status-card` retries a failed screenshot once, then falls back to the lighter `fm-text-card` page. If that also fails, the error is raised as before ([#1277](https://github.com/i098/Crewship/issues/1277)).
- The `cargo` shim of `build_gate` now runs `cargo.wrap` beside it when that file exists, so a host target-dir wrapper survives an apply ([#1278](https://github.com/i098/Crewship/issues/1278)).
- Fix the gh guard turning `gh api -XGET <path> -fkey=value` into a POST: attached `-f`/`-F` fields now keep the explicit GET and the cache is skipped ([#1280](https://github.com/i098/Crewship/issues/1280)).
- The `build-gate` now hands its standard input to the command it runs, so a runner that gets its job config on stdin no longer exits at once and the job waits again ([#1286](https://github.com/i098/Crewship/issues/1286)).
- The iMessage bridge now marks owner texts answered one by one: a `--reply` text answers only its target, a plain text answers only earlier texts, and a secondmate text or a tapback answers none ([#1296](https://github.com/i098/Crewship/issues/1296)).
- iMessage thread replies now pin their target by message id (`fm-imessage --reply-id`), so a newer text no longer moves the reply under the wrong text ([#1299](https://github.com/i098/Crewship/issues/1299)).
- Fix a silent iMessage desk after a restart. Cause: the bun cache copy of pi-natives had no `.node`, and the self-heal only checked `~/.omp/natives`. The start check and each watchdog beat now also import the pi-natives that the bridge loads, copy the `.node` from the platform package when it fails, and fail the start (exit non-zero) when the repair cannot work ([#1301](https://github.com/i098/Crewship/issues/1301)).
- Name a running main that has not loaded `fm-stranded-wake.ts`. omp loads extensions only at process start, so a main that started before the install ran without the guard and stayed silent for 13 hours with owner texts waiting. The extension now writes `state/.stranded-wake.loaded/<pid>` at session start and removes it at shutdown. The apply warns with the pid and home of each firstmate omp session that has no marker. A running main restarts once to load the extension ([#1302](https://github.com/i098/Crewship/issues/1302)).
- The tooling-conventions skill now tells agents to run the installed `lavish-axi` binary and never to run it through `npx` or `bunx` ([#1307](https://github.com/i098/Crewship/issues/1307)).
- Skip snapcompact in the compact-adviser fallback when the session model is text-only, so compaction falls through to remote or soft ([#1310](https://github.com/i098/Crewship/issues/1310)).
- The iMessage bridge now runs each compaction call in its own process group, kills the group on timeout, exit or more than 1 MB of output, and keeps serving when a call fails ([#1311](https://github.com/i098/Crewship/issues/1311)).
- The iMessage bridge no longer marks an owner text read on arrival or on a desk answer. It marks the text read when Firstmate acknowledges its inbox note, or when a mate takes the delivered message ([#1313](https://github.com/i098/Crewship/issues/1313)).
- The iMessage desk now texts the owner a fixed "queued" line when it delegates a task instead of a model-written claim that a send happened, counts an `fm-send` killed after the inbox write as delivered, and tells the owner "send it again" only when no inbox ever took the task. A timed-out mate task goes to that mate once more and Firstmate gets a short note ([#1314](https://github.com/i098/Crewship/issues/1314)).
- Show the compact adviser mode (`hint`, `auto` or `off`) as a status-line segment in omp, because the package never sets one ([#1315](https://github.com/i098/Crewship/issues/1315)).
- The runner-up guard starts a coordinator in the failed state when no pause holds it (disk below the pause level, not in either pause record, and an `io_heavy` unit only while IO pressure is not high), and the IO calm window shrinks from 10 to 2 minutes, so CI heals itself within about 2 minutes; a unit stopped by hand stays stopped ([#1316](https://github.com/i098/Crewship/issues/1316)) ([#1316](https://github.com/i098/Crewship/issues/1316)).
- The iMessage desk now sees 64-96 KB of the memory view, sized to the provider's input budget, so older facts stay in its prompt ([#1317](https://github.com/i098/Crewship/issues/1317)).
- Fixed the stall watchdog nudging about Lavish boards the user already ended; the board reminder now appears only for board nudges ([#1328](https://github.com/i098/Crewship/issues/1328)).
- iMessage thread replies now pass the whole quoted parent message, JSON-escaped and labelled as untrusted, to the desk and the Firstmate inbox note ([#1329](https://github.com/i098/Crewship/issues/1329)).
- Fix the test helper that runs `bun -e` snippets: it now links the `@oh-my-pi/pi-natives` platform package, so tests that call `dispatchModels` load ([#1332](https://github.com/i098/Crewship/issues/1332)).
- Ship the worker stow step with a readable path: the brief include now names the installed Firstmate checkout's stow SKILL.md instead of `skill://stow` ([#1336](https://github.com/i098/Crewship/issues/1336)) ([#1336](https://github.com/i098/Crewship/issues/1336)).
- The iMessage desk now acknowledges the owner before it hands off slow requests. Internal notes to Firstmate now name Firstmate, so they do not read as commands to the owner ([#1338](https://github.com/i098/Crewship/issues/1338)).
- Point the chrome-devtools MCP path at the command the installer links from the package's own `bin`, so a release that moves its entry file keeps working ([#1341](https://github.com/i098/Crewship/issues/1341)).
- Fix [#1347](https://github.com/i098/Crewship/issues/1347): the iMessage bridge now sends one read receipt per owner text once it has taken the text in, including texts only the desk answers and texts that arrive while it is down, within the transport catch-up window ([#1347](https://github.com/i098/Crewship/issues/1347)).
- The iMessage bridge now tells the desk and Firstmate who sent the message a thread reply answers, shortens its quote, and says so when that message is not in local history ([#1348](https://github.com/i098/Crewship/issues/1348)).
- Skip the iMessage bridge tests, or end the session in CI, when the bun bridge cannot start ([#1351](https://github.com/i098/Crewship/issues/1351)).
- Stop the iMessage bridge discarding a complete compaction summary when the call stalls on exit, name the 60 second bound and bytes received in a timeout error, and log a service stop that ends a compaction call as a cancel, not a failure ([#1352](https://github.com/i098/Crewship/issues/1352)).
- The iMessage front desk no longer backs a direct answer with stored chat, so it cannot repeat an old "in progress" claim for work that has merged; only status, a tool result, or model identity can back an answer, and otherwise the desk hands off ([#1355](https://github.com/i098/Crewship/issues/1355)).
- Fix the iMessage tests: the pi-natives pin no longer needs an installed omp, the bun environment is built per call, and the read-mark test checks the one receipt sent when the bridge takes a text in ([#1362](https://github.com/i098/Crewship/issues/1362)).
- Keep iMessage test paths short and outside Git worktrees, and reduce repeated line-size computation when shrinking the memory view (#1365) ([#1365](https://github.com/i098/Crewship/issues/1365)).
- Fixed the installed `runs-tui` showing no post-mortem notes: the install now copies `docs/validation-postmortems.md` to `<share>/docs`, where the tool at `<share>/tui/runs-tui` looks for it ([#1366](https://github.com/i098/Crewship/issues/1366)).
- Fix `scripts/test-affected`: each checkout now has its own testmon database by default, so parallel runs no longer fail with `FOREIGN KEY constraint failed` ([#1367](https://github.com/i098/Crewship/issues/1367)).
- Fix two iMessage desk tests that waited on a signal a read receipt could also set, so they hung until the 120 s deadline ([#1370](https://github.com/i098/Crewship/issues/1370)).
- Keep typing on through a desk handoff until the real answer goes out ([#1382](https://github.com/i098/Crewship/issues/1382)).
- Fix the web chat page behind a gateway path prefix such as `/chat/`: the page now uses relative links ([#1393](https://github.com/i098/Crewship/issues/1393)).
- Fix two iMessage tests that were red on main: the compactReply test now expects `ended`, and the bridge probe no longer inherits a test's `BUN_OPTIONS` preload ([#1397](https://github.com/i098/Crewship/issues/1397)).
- Fix the web chat: it now shows [hidden] in place of the `WEB_ACCESS_PASSWORD` value in the thread it serves (#1400) ([#1400](https://github.com/i098/Crewship/issues/1400)).
- `fm-imessage` now finds bun when `PATH` is minimal, so the outbound filter runs under cron ([#1402](https://github.com/i098/Crewship/issues/1402)).
- The storage guard now files one CRIT alert per episode and repeats it only after 24 hours (`crewship_storage_guard_crit_remind_min`), instead of every 30 minutes ([#1404](https://github.com/i098/Crewship/issues/1404)).
- Fix the iMessage stuck watch on a model rate limit: it now sends one fleet text with the cause and the reset time in Pacific time, and rings each stopped session once when the limit clears ([#1405](https://github.com/i098/Crewship/issues/1405)).
- Send the browser notice (browser, purpose, open tab counts, once per session) when an agent starts a browser session through omp browser tools, not only through `chrome-devtools-axi` ([#1416](https://github.com/i098/Crewship/issues/1416)).
- The iMessage desk no longer tells the owner an order, purchase or send is done unless an action tool succeeded in that turn ([#1419](https://github.com/i098/Crewship/issues/1419)).
- `fm-imessage --reply` now threads the first bubble to its target even when the target is still the last bubble in the chat ([#1428](https://github.com/i098/Crewship/issues/1428)).
- Fix `scripts/test-affected`: `changelog.d/` changes no longer run the full suite, `apps/imessage/` changes run its bun tests and `tests/test_imessage*.py`, and `CREWSHIP_TEST_TIMEOUT_SCALE` scales test subprocess timeouts ([#1431](https://github.com/i098/Crewship/issues/1431)).
- Fix the iMessage bridge natives self-check for omp 19.1, which unpacks natives into `~/.omp/natives/<version>/embedded-<hash>/` ([#1433](https://github.com/i098/Crewship/issues/1433)).
- In desk session mode, route iMessage thread replies by transport message ID, not by quoted text.
  Stop the bridge front after the active slot exhausts its retries.
  Keep sender IDs after a lost BlueBubbles response only when the relay match is unambiguous.
  Preserve owner thread routing after restart.
  Reset the active slot's start limit only with `bun ~/.local/bin/imessage-deploy.ts recover`.
  Report an exhausted active slot once ([#1436](https://github.com/i098/Crewship/issues/1436)).
- Fix the runner-up docker shim: it waits for a leftover container of the same place to go away before it runs a job, so a slow removal no longer makes the coordinator place the job again in a loop (Refs #1444) ([#1444](https://github.com/i098/Crewship/issues/1444)).
- Fix build-gate starving placed runners: the default gate slot count now covers every runner-up place. Host builds still share the same pool, so a place can wait when host builds fill the margin ([#1444](https://github.com/i098/Crewship/issues/1444)).
- `scripts/check_pr.py` no longer rejects commits that the no-mistakes pipeline made ([#1450](https://github.com/i098/Crewship/issues/1450)).
- Runner-up job images carry the informational label `runner-up.keep=1`; the disk guards keep them by name (`RUNNER_UP_IMAGE`, `RUNNER_UP_DIND_IMAGE`); `runner-up-image-boot.service` builds a missing image at boot before the coordinators start ([#1455](https://github.com/i098/Crewship/issues/1455)) ([#1455](https://github.com/i098/Crewship/issues/1455)).
- Update tokio to 1.53.3 in the Crewboard lockfile for RUSTSEC-2026-0386 ([#1458](https://github.com/i098/Crewship/issues/1458)).
- Fix flaky iMessage tests: the web chat test no longer reads a trailing `status` poll as the filed note, and test timeouts now stretch with the host load (`CREWSHIP_TEST_TIMEOUT_SCALE`) ([#1459](https://github.com/i098/Crewship/issues/1459)).
- Raise the sccache server startup timeout to 60 s in the runner image so loaded hosts no longer fail with "Timed out waiting for server startup" ([#1460](https://github.com/i098/Crewship/issues/1460)).
- The runner-up shim holds back a place container that keeps ending within 30 s, with a wait that grows from 5 s to 300 s, so a failing runner no longer restarts many times per minute ([#1461](https://github.com/i098/Crewship/issues/1461)).
- The host pressure guard and `main` are one version again: the builder cache and unused images are pruned only when older than 24 hours ([#1466](https://github.com/i098/Crewship/issues/1466)).
- Fix the iMessage desk zoom tool failing to load with omp 19.2.1: import isReadableUrlPath from the coding-agent package, where it now lives ([#1470](https://github.com/i098/Crewship/issues/1470)).
- Wake the supervisor when decision dispatch stops, so the owner can get the reason and permitted options without a raw status message ([#1475](https://github.com/i098/Crewship/issues/1475)).
- Run all four website deploy event checks in one Node process to reduce test timeouts on CI runners ([#1482](https://github.com/i098/Crewship/issues/1482)).
- Fix the iMessage catalog effort test failing with omp 19.2.1: the test checks each advertised effort through the installed CLI's `--thinking` flag, not through a module that omp no longer ships ([#1484](https://github.com/i098/Crewship/issues/1484)).

## [0.4.9] - 2026-11-05

### Added

- Install the upstream `security-audit` skill from cloudflare/security-audit-skill on every host through the skills installer ([#990](https://github.com/i098/Crewship/issues/990)).
- The crewboard TUI has a read-only front desk view (`m` or `--desk`) showing the iMessage bridge state, pending, sent and failed bubbles, retries, oldest pending age and desk reply latency, plus the recent turns: each inbound text, its route and the desk reply. `launch` and `crewship update` open a `frontdesk` herdr tab for it, under the `crewboard_tab` switch ([#996](https://github.com/i098/Crewship/issues/996)).
- Add `mate-archive`, a search and zoom tool over the full text of past omp chat, with a skill that tells agents to use it for detail a compact removed ([#999](https://github.com/i098/Crewship/issues/999)).
- A new `browser-tui` terminal view, opened as the `browsers` Herdr tab, lists every running headed and headless browser with its CDP pages and can copy a CDP URL, close a page or stop a browser after a y/n prompt ([#1001](https://github.com/i098/Crewship/issues/1001)).
- Filter outbound `fm-imessage` texts and sub-agent answers: strip decision tags, key/corr tags, mate ids, raw paths, "decision stuck" lines and status prefixes ([#1005](https://github.com/i098/Crewship/issues/1005)).
- Drop a bare leading colon after stripping and turn "the owner" or "the captain" into "you" in filtered outbound texts ([#1010](https://github.com/i098/Crewship/issues/1010)).
- The pressure guard prunes Docker build cache and images, finished `/tmp/pytest-of-*` dirs and the uv and bun caches, then alerts, when disk or RAM use exceeds 70% (`crewship_pressure_guard_pct`); `pressure-guard.sh --dry-run` previews it ([#1013](https://github.com/i098/Crewship/issues/1013)).
- Added the `claude-account-onboarding` public skill: a checklist to onboard a new Claude account without suspension ([#1014](https://github.com/i098/Crewship/issues/1014)).
- Add a public skill for consistent AI-generated design, with encoded standards, user-like review, and adversarial critique ([#1025](https://github.com/i098/Crewship/issues/1025)).
- Add a public iOS app checklist based on an Instagram reel about App Store submission ([#1026](https://github.com/i098/Crewship/issues/1026)).
- Add a public skill with evidence checks for 20 website launch checklist items ([#1031](https://github.com/i098/Crewship/issues/1031)).
- Install UniiChat memory in every omp session by default, second mates included: turns are logged outside the session file and the summary view returns after a compaction ([#1033](https://github.com/i098/Crewship/issues/1033)).
- Document the default optimizations in `docs/default-config.md` and state that the defaults are the owner's own setup ([#1034](https://github.com/i098/Crewship/issues/1034)).
- Add the Appllama skills (`appllama-usage`, `appllama-app-design-skill`) to the public skills, vendored unchanged from Appllama/appllama-skills (MIT) ([#1039](https://github.com/i098/Crewship/issues/1039)).
- Add guidance for repeatable marketing tests, reviewable variants, and evidence-based ad decisions from the AI marketing engineer reel ([#1040](https://github.com/i098/Crewship/issues/1040)).
- Add guidance for adjusting photo backgrounds behind text without hiding their details ([#1045](https://github.com/i098/Crewship/issues/1045)).
- Add a service resilience skill for finite dependency timeouts, circuit breakers, and safe fallbacks ([#1047](https://github.com/i098/Crewship/issues/1047)).
- Add guidance for intent-driven TanStack Query prefetching from the Instagram reel ([#1049](https://github.com/i098/Crewship/issues/1049)).
- Add guidance for fair subscription retention and rhythmic spoken marketing scripts from Instagram reels ([#1051](https://github.com/i098/Crewship/issues/1051)).
- Add practical motion guidance to the mobile app skill, with a source link ([#1053](https://github.com/i098/Crewship/issues/1053)).
- Add a public skill for verified TruffleHog scans of authorized Git repositories, with safe handling guidance ([#1055](https://github.com/i098/Crewship/issues/1055)).
- Add a public skill, break-it, that tries to break a new UI or feature with worst-case input and fixes what breaks ([#1059](https://github.com/i098/Crewship/issues/1059)).
- Add the opt-in `vphone` profile, which clones the latest vphone-linux release so agents can test iOS apps on a virtual iPhone ([#1063](https://github.com/i098/Crewship/issues/1063)).
- Add opt-in iMessage alerts from herdr agent status: the desk texts when a worker is done, blocked, or idle, with a debounce and one batched text per poll ([#1064](https://github.com/i098/Crewship/issues/1064)).
- Add the public skill `ci-cd-setup`: ordered steps and a checklist for setting up CI/CD in a new repository ([#1066](https://github.com/i098/Crewship/issues/1066)).
- Add a What's new page at `/changelog` that lists the unreleased changelog fragments and every released version, in light and dark ([#1074](https://github.com/i098/Crewship/issues/1074)).
- Document stale-while-revalidate in the prod-readiness caching check: serve a bounded-stale copy while refreshing, never for exact data ([#1080](https://github.com/i098/Crewship/issues/1080)).
- Read GitHub webhook events before polling: a small Rust receiver and a Firstmate patch cut the merged-PR check from one API read every 15 seconds to one every 600 seconds, with a quota guard (see docs/github-webhook.md) ([#1090](https://github.com/i098/Crewship/issues/1090)).
- Add `ci-pool-tui`, a read-only terminal view of the CI pool: each slot with its container, runner, and job, queued and running workflow runs, jobs held over 5 minutes, stuck slots with the cause, and Forgejo runs. It opens as the `ci-pool` Herdr tab (switch `crewship.herdr.ci_pool_tab`) on hosts with `crewship.ci_pool`, and makes at most 20 GitHub calls a minute (#1091) ([#1091](https://github.com/i098/Crewship/issues/1091)).
- Let the iMessage desk answer status questions itself and log each desk and compaction call's token use to a daily-totalled journal ([#1105](https://github.com/i098/Crewship/issues/1105)).
- Install the latest `compact-adviser` with the `agents` profile and load it in omp in automatic mode, so a session compacts at a checkpoint TypeSafe Jev judges finished. A compaction it starts tries snapcompact three times, then remote, then soft. The extension reads `TYPESAFE_API_KEY` from the environment or `~/super.env`, skips sessions that match `~/.omp/agent/compact-adviser-deny.json`, and stays off where `COMPACT_ADVISER_DISABLE=1` is set ([#1108](https://github.com/i098/Crewship/issues/1108)) ([#1108](https://github.com/i098/Crewship/issues/1108)).
- Add a desk smoke test that sends real texts through the iMessage bridge, front and desk, and fails on the routing receipt or an empty status answer. With `FM_DESK_SMOKE_STRICT=1` it also fails when the front secret masker cannot load; run it that way before each desk release ([#1111](https://github.com/i098/Crewship/issues/1111)).
- A `slk` wrapper texts one `fm-imessage` line when an agent runs `slk export` or opens the bare `slk` TUI, naming the agent and, for export, the workspace and channel ([#1115](https://github.com/i098/Crewship/issues/1115)).
- With `imessage.desk_v2`, the desk now runs as one persistent omp session (`imessage.desk_session`, on by default; set it to `false` to keep the one-shot V2 loop), and its `delegate_task` tool replies at once and texts the answer from Firstmate or a second mate later ([#1121](https://github.com/i098/Crewship/issues/1121)).
- Install api-anything with the `agents` profile for omp and Claude Code, with a private catalog, sharing off, and `api-anything-fleet` to log in from the fleet browser cookie jar and renew the login on `auth` ([#1123](https://github.com/i098/Crewship/issues/1123)).
- An opt-in `runner_up` block runs the CI pool's repositories on runner-up, one container per waiting job, behind CPU, I/O, memory and disk caps ([#1126](https://github.com/i098/Crewship/issues/1126)).
- Offer an optional Dia per-profile cookie sync (`mac_ssh.dia_cookies`) after the `ssh mac` step; it exports cookies to private files on the host ([#1131](https://github.com/i098/Crewship/issues/1131)).
- The iMessage desk can message a second mate directly and read its status lines, a second mate can push a text to the owner with `fm-imessage --key`, and a keyed text already sent the same day with the same content is skipped ([#1139](https://github.com/i098/Crewship/issues/1139)).
- The runner-up slice has a `CPUQuota` (`cpu_share`, default 50% of the host CPUs), so all coordinators together stay under it ([#1145](https://github.com/i098/Crewship/issues/1145)).
- Add the `discord` command to the chat profile: it reads and sends Discord messages with Concord's saved login and needs no Concord TUI ([#1150](https://github.com/i098/Crewship/issues/1150)) ([#1150](https://github.com/i098/Crewship/issues/1150)).

### Changed

- Each runner-up job starts with `CARGO_BUILD_JOBS` set to `job_cpus` and `MOLD_JOBS=1`, so a Rust job no longer starts a compile and a link for every CPU of the host, and only one mold link runs at a time in a job ([#1232](https://github.com/i098/Crewship/issues/1232)).
- Move the website link to a badge and remove the sponsor badge from the README header ([#984](https://github.com/i098/Crewship/issues/984)).
- Credit UniiChat and its gist in the front desk memory header; the desk keeps its own memory code and stored chat unchanged ([#1000](https://github.com/i098/Crewship/issues/1000)).
- The crewboard TUI new and unread counts now track what agents have read, not what you have viewed, using a per-topic `read_seq` on the board and a `--viewer` flag on `crewboard sub` and `tail` ([#1008](https://github.com/i098/Crewship/issues/1008)).
- Add a UI/UX rule to set `text-wrap: pretty` by default and to override it only where an orphan is wanted ([#1061](https://github.com/i098/Crewship/issues/1061)).
- Say "set up AI agents on a VPS" in the crewship.si home page title and description ([#1065](https://github.com/i098/Crewship/issues/1065)).
- Point the public mobile skills at vphone-linux instead of the iOS Simulator, with its screenshot, tap and film tools ([#1073](https://github.com/i098/Crewship/issues/1073)).
- Run one probe for retired and switched-off assets and gate the 12 removal tasks on it, which cuts up to 14.9 s from a cold install ([#1083](https://github.com/i098/Crewship/issues/1083)).
- Shard the Python tests of CI over four parallel runners, so the required gate waits for the slowest shard instead of one 17-minute pytest run; add an optional `scripts/pre-push` hook ([#1097](https://github.com/i098/Crewship/issues/1097)).
- A `slk` wrapper texts one `fm-imessage` line at once, with no cooldown, every time an agent runs `slk export` or opens the bare `slk` TUI, naming the agent and, for export, the workspace and channel ([#1119](https://github.com/i098/Crewship/issues/1119)).
- The browser ladder's last tier is now `voxl`, replacing the TigerVNC and noVNC tier: `fleet-browser up voxl` streams the headed browser with [voxl](https://github.com/tembo/voxl) on the same port 6909, behind a password kept in `~/.fleet-browser/voxl-password` (never printed), with the same browser profile, so the shared logins stay. The `fleet_browsers` and `fleet_guards` profiles build the latest voxl release crate, verified against its published SHA-256, and install the Rust toolchain for it. Apply installs the new `fleet-browser` script only after that check, and keeps the old `fleet-browser-vnc.service` unit running until the new voxl build answers on a spare port (401 without the password, 200 with it), then removes it; a failed check fails the apply and leaves the old tier in place ([#1125](https://github.com/i098/Crewship/issues/1125)) ([#1125](https://github.com/i098/Crewship/issues/1125)).
- The usage TUI reads DeepSeek usage from an optional command set in USAGE_TUI_DEEPSEEK_CMD, shows n/a when it is absent or fails, and no longer opens a browser ([#1135](https://github.com/i098/Crewship/issues/1135)).
- The CI pool smoke job runs on runner-up: `runs-on` is the label `crewship` alone ([#1136](https://github.com/i098/Crewship/issues/1136)).
- The recipe runs one runner-up coordinator for each repository (`runner-up@<repo>`), each with only its own pool labels, so a repository no longer gets a scale set for every label ([#1140](https://github.com/i098/Crewship/issues/1140)).
- The browser ladder's voxl tier is now a permanent user service on port 6913, enabled at boot and started once the shared cookie jar exists. `fleet-browser-gc.timer` no longer stops it. A guard logs and stops voxl if the jar count falls more than 5% between two checks. Apply publishes `https://<tailnet host>:6913/` with `tailscale serve` when Tailscale has HTTPS certificates, and the old noVNC packages stay installed and inactive as the rollback ([#1149](https://github.com/i098/Crewship/issues/1149)) ([#1149](https://github.com/i098/Crewship/issues/1149)).

### Fixed

- A send of one chat and sender no longer holds the outbox of another, so the front desk acknowledges a new text at once ([#983](https://github.com/i098/Crewship/issues/983)).
- The btop tab no longer stays stale and torn after a long idle: the launcher restarts a btop that is blocked on an unread pty ([#991](https://github.com/i098/Crewship/issues/991)).
- The btop launcher test now waits for launcher states instead of fixed sleeps, so a loaded runner no longer fails it ([#998](https://github.com/i098/Crewship/issues/998)).
- Fix a flaky `voice-fail` iMessage test: the 100 ms voice timeout could kill the fake omp before it wrote `voice-started` ([#1022](https://github.com/i098/Crewship/issues/1022)).
- Fix the node release lookup in `scripts/provisions.py` crashing on pre-release versions such as `v27.0.0-alpha.0.0.0`: only stable `v<major>.<minor>.<patch>` releases are considered ([#1037](https://github.com/i098/Crewship/issues/1037)).
- The iMessage bridge now refuses raw internal status lines (a bare PR link, a task or mate id prefix, key=/corr= tokens, or commit hashes with a colon detail clause) with HTTP 422, so only plain-prose mate texts reach the owner ([#1041](https://github.com/i098/Crewship/issues/1041)).
- The iMessage status guard no longer refuses a plain sentence that holds a public link whose random hex key looked like a commit hash ([#1043](https://github.com/i098/Crewship/issues/1043)).
- Fix crewship.si docs titles and short descriptions, add a 404 page, and keep maintainer pages out of the sitemap ([#1069](https://github.com/i098/Crewship/issues/1069)).
- Fix btop restarting on an unread pty: a full pty still took a short write, so the clear did not block. The launcher now writes 8 KiB of NULs first ([#1094](https://github.com/i098/Crewship/issues/1094)).
- Stop the iMessage V2 desk from sending the fixed line "I am routing this request to ..." for every text; a status question gets the desk answer and other texts get only the real answer ([#1107](https://github.com/i098/Crewship/issues/1107)).
- The CI pool image build now removes its intermediate containers, also when the build fails, so the hourly rebuild no longer leaks one 1.77 GB container per run ([#1113](https://github.com/i098/Crewship/issues/1113)).
- A `ci_pool.repos` entry with a `name` is a separate slot group again: its slots, runners, and units use that name, so the quick runners no longer drop offline after an install ([#1117](https://github.com/i098/Crewship/issues/1117)).
- The iMessage desk session now reminds a model that ended its turn in plain words to use the reply tool, and sends those words as the reply if it still answers in words, instead of handing the text to Firstmate ([#1127](https://github.com/i098/Crewship/issues/1127)).
- The iMessage desk session now sees the listed second mates: `fleet_status` names each mate with its scope, so the model can relay or delegate to a real mate id ([#1129](https://github.com/i098/Crewship/issues/1129)).
- Split a text longer than 1,000 characters into several iMessage bubbles at a line, sentence, or word instead of letting iMessage cut it short ([#1130](https://github.com/i098/Crewship/issues/1130)).
- Pyrefly and gws releases that publish no `.sha256` file are now verified against the GitHub release-asset digest instead of being refused ([#1141](https://github.com/i098/Crewship/issues/1141)).

## [0.4.8] - 2026-10-28

### Added

- Add a public skill that points to Floorplan, a third-party Claude Code plugin for interactive codebase maps.
- Add search crawler access, a GPTBot block, a sitemap, and canonical page metadata to the Crewship site ([#759](https://github.com/i098/Crewship/issues/759)).
- Add a readable About page at `/about` and a product summary in the home page's HTML and initial harbor sign ([#760](https://github.com/i098/Crewship/issues/760)).
- The Harbor start menu now waits for Explore before animation and sound. Settings saves graphics, motion, and sound choices.
  Map selections remain visible when landmarks share a cell ([#761](https://github.com/i098/Crewship/issues/761)).
- Add `crewship init` with load, extra storage, browser sizing, a starter choice, and nominal capacity checks.
  Support manual or SSH setup with existing keys, matching releases, and curl prerequisites.
  Restrict guided SSH setup to public-key authentication and show both sizing formulas for loads above the presets ([#762](https://github.com/i098/Crewship/issues/762)).
- Added `crewship schedules`, a read-only OpenTUI viewer for local cron entries, systemd timers, and registered Firstmate checks.
  It shows purpose labels, proven owners, schedules, service results, source errors, and journal details without running jobs.
  The viewer puts failed jobs first, colors results, and keeps raw properties behind a key.
  The inventory includes check metadata from every validated registry home and uses only executable, script, unit, and working-directory paths to prove ownership.
  The viewer normalizes home paths before identity matching and renders control and format characters as visible escapes.
  The viewer shows `ExecCondition` skips as non-failure results, even without main-process history.
  Metadata read errors preserve stale checks without scanning unvalidated homes, and unresolved command expansions no longer prove ownership ([#771](https://github.com/i098/Crewship/issues/771)).
- The Slack relay has an optional explicit-mention-only filter and a read-only dry run that sends no notifications ([#773](https://github.com/i098/Crewship/issues/773)).
- The Slack relay accepts `"mention_only": "direct"` to notify for every eligible direct mention and one-to-one DM, regardless of the model's verdict.
  Failed model calls or missing lines use the plain sender, channel, and message text, including during replay.
  Boolean filtering, deduplication, and notification limits stay unchanged.
  Switching to direct mode clears queued lines and does not automatically replay old dropped messages.
  An optional `dbs` list reads multiple slk profile caches read-only, with shared deduplication and per-workspace self IDs ([#781](https://github.com/i098/Crewship/issues/781)).
- The Slack relay can keep `@everyone`, `@channel`, and `@here` messages in direct mode for each workspace with `broadcasts: true`.
  The option defaults to false and preserves deduplication, delivery limits, and read-only Slack access.
  Notifications for enabled workspaces include the workspace name.
  All notification paths collapse whitespace and remove URLs before queuing each message as one line, without decoding message text again.
  If URL removal empties a model line, the notification uses the cached sender, channel, and message text ([#785](https://github.com/i098/Crewship/issues/785)).
- New hosts get limited models and environment-based Inception credentials; apply preserves model choices but seeds missing model files and enforces Codex context overrides ([#791](https://github.com/i098/Crewship/issues/791)).
- The `agents` profile caps Opus 5.5 effort at `high` in Firstmate-spawned omp sessions and no-mistakes `pi` gates.
  Primary omp sessions, other models, and lower effort levels remain unchanged.
  Set `FM_OPUS_EFFORT_UNCAPPED=1` in the process environment to disable the cap ([#792](https://github.com/i098/Crewship/issues/792)).
- With services enabled, `launch` creates a missing `schedules` tab in the Herdr `machine` workspace and starts `crewship schedules` there.
  It creates missing workspaces and preserves custom tabs and focus.
  It never sends input to an existing tab or pane.
  If the schedules tab exists, `launch` leaves it unchanged and prints: `run crewship schedules in the schedules tab`.
  Set `crewship.herdr.schedules_tab: false` to skip this setup.
  The existing installer supplies the CLI link in `~/.local/bin` ([#795](https://github.com/i098/Crewship/issues/795)).
- Install the opt-in `fm-gluttony.ts` omp extension for Firstmate crewmates and scouts.
  Each home enables it with `config/gluttony`; it stays off by default.
  Bound vibe workers, ordinary subagents, retries, and restored workers; require a good worker to handle status appends, edits, and commits.
  Set native Codex Sol workers to `priority` and direct OpenAI Sol workers to `ultrafast`, including subagents and restored workers.
  Leave shared tier defaults unchanged.
  Document model prerequisites, the omp 18.12.1 API dependency, and the Luna ultrafast limitation ([#802](https://github.com/i098/Crewship/issues/802)).
- The iMessage front desk selects a reply target within each burst.
  Strictly social reactions can complete without a supervisor handoff.
  Approvals, requests, sensitive content, and mixed bursts still reach Firstmate.
  Routing records, checked answers, draft cancellation, and delivery recovery remain in place.
  Desk answers remain in their original chat and transport during delivery recovery.
  Thread metadata does not change authored-text classification.
  Unsupported reactions cause a handoff, while uncertain reactions retain their durable delivery state.
  Unsupported typing remains silent when no healthy relay enables the Private API.
  Failed Photon reaction lookups allow delivery recovery without clearing uncertainty from earlier reaction attempts.
  A crash during a Photon lookup no longer creates false delivery uncertainty.
  BlueBubbles records reaction uncertainty only after health and capability checks, immediately before sending.
  The front-desk regression tests use a controlled clock with real disk writes for fast, repeatable recovery checks ([#804](https://github.com/i098/Crewship/issues/804)).
- The iMessage desk adds typing indicators.
  See [the typing lifecycle](docs/imessage.md#what-it-does) for refresh timing, cleanup, and chat restrictions ([#814](https://github.com/i098/Crewship/issues/814)).
- Give the desk up to 12 recent messages beside the whole-chat summary, with message ids and source kinds.
  Keep the original text up to 500 UTF-8 bytes per message, bound the block to 6,000 bytes, and drop older messages first.
  Preserve zoom, the input limits, and the rule that owner text cannot support a direct answer ([#815](https://github.com/i098/Crewship/issues/815)).
- The iMessage desk now rewrites checked text replies in the owner's short chat style.
  The change also cancels queued desk bubbles and drops restored desk text after a restart.
  See the [iMessage behavior and recovery contract](https://github.com/i098/Crewship/blob/main/docs/imessage.md#what-it-does) for voice checks, cancellation, and delivery evidence ([#824](https://github.com/i098/Crewship/issues/824)).
- Add the iMessage bridge [mute switch](https://github.com/i098/Crewship/blob/main/docs/imessage.md#mute) ([#832](https://github.com/i098/Crewship/issues/832)).
- The iMessage desk can route clear single-domain work to a registered second mate while keeping Firstmate informed. Unclear or sensitive requests and failed deliveries stay with Firstmate.
  Registered routing preserves evidence-backed short answers, including questions about approval counts and policies.
  Mate delivery does not block the bridge, and cancellation preserves delivery uncertainty without repeating sends.
  Each mate send rechecks the registry; changed entries send the remaining texts to Firstmate ([#835](https://github.com/i098/Crewship/issues/835)).
- Document Treehouse worker isolation, pool locations, configuration, reuse, and safe cleanup ([#838](https://github.com/i098/Crewship/issues/838)).
- Add native iMessage desk tools and direct mate delivery, and include transcription in installed bridges.
  Align desk test runners with the native result protocol ([#840](https://github.com/i098/Crewship/issues/840)).
- Add standalone guarded front, worker, dispatch, and relay modules without replacing the bridge loop.
  See [guarded front modules](../docs/imessage.md#guarded-front-modules) for their contracts and integration limits ([#849](https://github.com/i098/Crewship/issues/849)).
- Add the default-off `imessage.desk_v2` setting to select the V2 front desk while retaining the legacy loop for rollback ([#850](https://github.com/i098/Crewship/issues/850)).
- A read-only terminal view shows token usage and cost by period, day, hour and model ([#859](https://github.com/i098/Crewship/issues/859)).
- A read-only terminal viewer shows crewboard topics, unread counts and messages ([#861](https://github.com/i098/Crewship/issues/861)).
- Add `tools/fleet-health`, a read-only TUI that lists every Crewship component with its installed version, latest version, and an up-to-date, outdated, unknown, custom or not-installed state ([#868](https://github.com/i098/Crewship/issues/868)).
- Add the omp composer token rate and compact tui spacing to the default theme ([#870](https://github.com/i098/Crewship/issues/870)).
- Added the `usage-tui` and `crewboard-tui` commands to the install, and `launch` now opens each as a Herdr tab in the `machine` workspace beside `schedules`.
  Set `crewship.herdr.usage_tab` or `crewboard_tab` to `false` to skip a tab; both default to `true`.
  `crewship update` opens the new tabs in an existing `machine` workspace once, without duplicates, and leaves running panes alone ([#871](https://github.com/i098/Crewship/issues/871)).
- Add one-line summaries to crew board threads, set and read with the crewboard command and refreshed by a debounced model call outside the daemon ([#873](https://github.com/i098/Crewship/issues/873)).
- Show each topic's one-line summary in crewboard-tui, under the topic name and at the top of the message pane ([#880](https://github.com/i098/Crewship/issues/880)).
- Add desk helpers the V2 front desk needs: secret values export, read result type, voice word-order guard, multi-clause exact output ([#881](https://github.com/i098/Crewship/issues/881)).
- The usage TUI shows how much quota is left per account and window, with the reset time, and has a `--once` text mode ([#886](https://github.com/i098/Crewship/issues/886)).
- Add the relay target and dispatch policy modules the V2 front desk uses ([#888](https://github.com/i098/Crewship/issues/888)).
- Add the front desk classifier module for the V2 desk ([#894](https://github.com/i098/Crewship/issues/894)).
- Install the kun skill during apply and tell agents to load it when unsure how to implement something ([#896](https://github.com/i098/Crewship/issues/896)).
- Install backpass with the `agents` profile, and tell agents in the default global instructions to edit AGENTS.md and CLAUDE.md through it. Existing hosts keep their instructions file ([#897](https://github.com/i098/Crewship/issues/897)).
- Install the vision skill (kunchenguid/vision) by default with the Crewship skills step, at the newest default-branch commit, and add a draft VISION.md for Crewship ([#898](https://github.com/i098/Crewship/issues/898)).
- The tooling-conventions skill turns answered Lavish boards into a tasks-axi task list and works it to completion ([#899](https://github.com/i098/Crewship/issues/899)).
- Add the desk subagent module for the V2 desk ([#907](https://github.com/i098/Crewship/issues/907)).
- Wire the V2 front desk into the iMessage bridge: a typed front answer, silent social turns as one tapback, and a fail-closed handoff to Firstmate ([#912](https://github.com/i098/Crewship/issues/912)).
- Add the `observability` public skill: a seven-level checklist for logs, metrics, traces, correlation, alerts, SLOs, and cardinality ([#915](https://github.com/i098/Crewship/issues/915)).
- Add an HSL color palette rule to the UI shared basics: one brand hue, fixed neutral lightness steps, and dark and light mode values ([#917](https://github.com/i098/Crewship/issues/917)).
- Add a tasks view to crewboard-tui (key `t`, `--once` for a plain snapshot): per agent the current task, next queued items, open decisions and time since last progress, with stalled agents pinned on top, grouped by mate and project, collapsed by default, filterable and virtualized ([#919](https://github.com/i098/Crewship/issues/919)).
- Add a shared validation post-mortem log, a script that rejects empty fields, and a contributor rule to land prevention changes ([#929](https://github.com/i098/Crewship/issues/929)).
- `runs-tui` shows validation post-mortem lines under the run that they name in the current view, and key `p` lists the lines that name no visible run. It reads `docs/validation-postmortems.md` and the files named by `CREWSHIP_POSTMORTEM_PATHS` ([#931](https://github.com/i098/Crewship/issues/931)).
- A new `lavish-tui` terminal view lists every lavish board with its owner worker and flags open boards whose worker is torn down, and `lavish-keep` keeps the boards of a worker loading after its worktree is cleaned up ([#941](https://github.com/i098/Crewship/issues/941)).
- Add the MIT-licensed be-ambitious public skill with source attribution ([#942](https://github.com/i098/Crewship/issues/942)).
- Publish the README, setup guide, and repository guides as crawlable HTML at crewship.si/docs with linked navigation, per-page metadata, breadcrumb structured data, a generated sitemap, and a dependency-free build and local preview ([#951](https://github.com/i098/Crewship/issues/951)).
- crewship.si hosts an IndexNow key file, so changed pages can be submitted to Bing, Yandex, and other IndexNow search engines ([#953](https://github.com/i098/Crewship/issues/953)).
- crewship.si serves the Google Search Console verification file ([#957](https://github.com/i098/Crewship/issues/957)).
- The crewship.si About, How, and docs pages show a title, description, and preview image when shared ([#965](https://github.com/i098/Crewship/issues/965)).
- crewship.si structured data names the site crewship.si and gives search engines the Crewship logo and official profiles ([#971](https://github.com/i098/Crewship/issues/971)).
- The base packages now include zoxide, and apply adds a guarded block to `~/.bashrc` that loads `z` and `zi` in interactive Bash only. Agent shells and omp's bash tool do not get it ([#973](https://github.com/i098/Crewship/issues/973)).
- Add a Firstmate patch that queues needs-decision and blocked lines, sends each to one crewmate that texts the owner, and texts a progress line when a second mate finishes a chunk ([#977](https://github.com/i098/Crewship/issues/977)).
- Add a decision queue view to crewboard-tui (key `d`, `--once --queue` for a plain snapshot): per mate the count of open, in progress, answered, closed and stuck decisions, then one row per queued record. It is read-only.
  `launch` and `crewship update` open it as a `decision-queue` tab in the `machine` workspace, under the `crewship.herdr.crewboard_tab` switch ([#980](https://github.com/i098/Crewship/issues/980)).
- A new `runs-tui` terminal view lists every no-mistakes validation run on the host with its home, mate, task, repo, PR, current step, fix loops, elapsed time and outcome. Use `--json` to print the runs and their post-mortem lines as one JSON document for agents.
- Add the apple-hig public skill: a short Apple Human Interface Guidelines digest with current iOS design and SwiftUI resources, for iOS, macOS and mobile UI work.

### Changed

- Skip file-removal calls for absent managed paths in the disabled board, GitHub board, gateway, usage and token suggestion cleanups, using the read-only path checker ([#747](https://github.com/i098/Crewship/issues/747)).
- Resolve independent release sources concurrently while keeping one lookup per GitHub repository per apply and all publisher checksum checks ([#751](https://github.com/i098/Crewship/issues/751)).
- Isolate prereleases from stable release channels, require owner approval for stable releases, and preserve legacy archive installation through an approved installer ([#763](https://github.com/i098/Crewship/issues/763)).
- Document the guided server quick start, existing-key SSH setup, and hosting advice. Clarify where commands run and that the gateway is opt-in ([#764](https://github.com/i098/Crewship/issues/764)).
- Read the default omp plugin registry directly during apply to avoid an extra process on warm runs.
  Keep marketplace refreshes, missing-plugin installation, and upgrades.
  Use the CLI fallback for custom registry layouts and when supported dotenv files exist ([#780](https://github.com/i098/Crewship/issues/780)).
- The iMessage front desk starts reading inbox status before saving the message and refreshes the read for each new text.
  Slow disk writes no longer delay status startup ([#786](https://github.com/i098/Crewship/issues/786)).
- Firstmate dispatch now selects Mercury 3 at high thinking for simple coding and limits Opus profiles to high thinking.
  Fable remains outside explicit spawn choices; the automatic Opus fallback is unchanged.
  The configuration guide explains how to keep local dispatch settings ([#793](https://github.com/i098/Crewship/issues/793)).
- Check home-layout directory ownership in one batch before applying filesystem changes.
  Skip unchanged real directories while preserving their modes.
  Keep the existing Ansible task for missing paths, links, type errors, and ownership repairs ([#819](https://github.com/i098/Crewship/issues/819)).
- The iMessage desk starts a turn after 350 milliseconds of silence, with a two-second cap on continuous text batching. New text still cancels an older draft, and Firstmate activity still stops the desk. Status reads start with each text; Instagram timing stays unchanged ([#822](https://github.com/i098/Crewship/issues/822)).
- The iMessage desk now chooses occasional fitting social reactions and can add a short, checked acknowledgement. Requests, questions, approvals, sensitive messages, and mixed bursts receive no desk reaction. A combined response keeps its text delivery progress through reaction retries and restarts.
  Delivered replies use stable memory identities, so a restart between delivery progress and memory recording neither loses nor duplicates the reply.
  Transport checks cover social reactions and work-request handoffs separately on Photon and BlueBubbles ([#823](https://github.com/i098/Crewship/issues/823)).
- Reject desk voice rewrites that turn `paused` into `running` or `cannot start` into `can start`, while keeping contractions and shorter wording valid ([#829](https://github.com/i098/Crewship/issues/829)).
- New Firstmate checkouts default to Herdr through `firstmate.backend`, while existing backend choices and pane safeguards remain intact on current upstream ([#845](https://github.com/i098/Crewship/issues/845)).
- The schedules terminal view uses a shared palette and a transparent background ([#858](https://github.com/i098/Crewship/issues/858)).
- Seed the compaction and tool-output spill settings in the omp config and state that GPT-6 Astra is never a worker model ([#860](https://github.com/i098/Crewship/issues/860)).
- The docs recommend WezTerm as the terminal on the computer you attach from, with the install line and a short config example ([#876](https://github.com/i098/Crewship/issues/876)).
- crewship.si now allows GPTBot, adds SoftwareApplication, WebSite and FAQPage JSON-LD, and links the How and About pages ([#879](https://github.com/i098/Crewship/issues/879)).
- New crewship omp configs compact with snapcompact first, then remote as fallback (`compaction.methodOrder`) ([#883](https://github.com/i098/Crewship/issues/883)).
- Show the DeepSeek prepaid balance, labelled with its wallet currency, in the usage TUI quota row, read from the signed-in DeepSeek platform site through Dia over CDP in a background tab, with an unavailable note when the read fails. A second `deepseek (reseller)` row shows the spend so far on the reseller key, read from a response header of a 1-token chat call ([#903](https://github.com/i098/Crewship/issues/903)).
- Crewmate and scout briefs now include a rule that a feature branch built from several slices gets one validation run ([#920](https://github.com/i098/Crewship/issues/920)).
- The README skill now compares peer repositories and forbids Last commit and Updated badges ([#938](https://github.com/i098/Crewship/issues/938)).
- The GitHub Actions workflows now use `astral-sh/setup-uv` 10.3.2 ([#945](https://github.com/i098/Crewship/issues/945)).
- Lead the README Quick start with the agent-assisted setup instruction and move the manual commands into a collapsed Manual setup block ([#955](https://github.com/i098/Crewship/issues/955)).
- The README and the npm package page link to crewship.si and its docs ([#959](https://github.com/i098/Crewship/issues/959)).
- The crewship.si home page and harbor signs link feature guides to their crewship.si docs pages, not to GitHub ([#967](https://github.com/i098/Crewship/issues/967)).

### Fixed

- The test retries up to 3 times when load makes the 15 s collector timeout drop a record ([#754](https://github.com/i098/Crewship/issues/754)).
- Start the storage guard test `notify-master` stub with `sh` to reduce the chance of a dropped fallback broadcast under load ([#755](https://github.com/i098/Crewship/issues/755)).
- Bound npm release lookups with 10-second socket timeouts and one full-document fallback for timeouts or HTTP 5xx.
  Include the URL and attempt count in final lookup errors, including incomplete reads, invalid npm JSON, and missing npm metadata fields ([#775](https://github.com/i098/Crewship/issues/775)).
- Fix devcontainer startup by selecting the provisioned builder stage, so Dev Containers does not try to pull `scratch`.
  The published worker image and its isolation remain unchanged ([#777](https://github.com/i098/Crewship/issues/777)).
- Create missing CLI and schedule directories during checkout and cloud-init previews for existing target accounts.
  Preview the command symlink before its target is installed, without changing existing files or directory access ([#778](https://github.com/i098/Crewship/issues/778)).
- Run the harbor browser checks in the matching Playwright image instead of downloading Ubuntu packages during CI. Keep the 10-minute job limit and all browser checks ([#784](https://github.com/i098/Crewship/issues/784)).
- The iMessage bridge and optional card tunnel now source `~/super.env` through the service shell. This supports shell `export` assignments and prevents systemd from logging rejected secret assignments through its environment-file parser ([#794](https://github.com/i098/Crewship/issues/794)).
- Keep the last Herdr sidebar usage percentages when `omp usage` fails, mark them stale after one hour, and allow 60 seconds for refreshes ([#799](https://github.com/i098/Crewship/issues/799)).
- Refresh the gluttony credential check at each worker spawn, and check credentials only on the first entry read of a restored session, so a sign-in after session start works ([#807](https://github.com/i098/Crewship/issues/807)).
- Bound the `smol` helper role in gluttony child sessions to the fast tier: its model, provider and effort follow the same bounds as fast workers. When no fast model has a usable credential, `smol` keeps its configured model ([#808](https://github.com/i098/Crewship/issues/808)).
- Bound the CI fakeroot installation to five minutes with apt retries and network timeouts, skip installation when fakeroot is available, and allow 35 minutes for the Python and configuration job ([#809](https://github.com/i098/Crewship/issues/809)).
- Use the public release Atom feed when the prerelease API returns no non-draft releases, so an empty or all-draft response does not stop tool provisioning ([#811](https://github.com/i098/Crewship/issues/811)).
- Limit Herdr sidebar disk refreshes to one due home and 30 seconds per run. Slow refreshes keep the last good disk value, and deferred homes retry on the next run. Other sidebar rows wait at most 30 seconds for disk work ([#820](https://github.com/i098/Crewship/issues/820)).
- The iMessage bridge fixes unanswered requests and expired typing.
  Targeted replies preserve older unanswered requests, chat deadlines do not interrupt another chat's draft, and restart recovery has no age cutoff.
  Synchronous inbox commands remain limited to five seconds each and can delay the deadline and typing timers.
  Initial card replay confirms acceptance without treating later edits as new answers, and cross-chat desk answers preserve other chats' unanswered requests.
  Explicit replies include current edits, and the deadline clears typing without waiting for active mate delivery.
  Known Photon edits retain the original chat reference when raw events use a different chat identifier.
  Cancellation tests wait for asynchronous transport completion.
  Native-tool tests control deadline time independently of model-call duration.
  Missing-session tests check halted behavior without requiring untruncated diagnostic text.
  Desk answer rejection uses one branch while retaining handoff tracing.
  See [the routing and typing contract](docs/imessage.md#what-it-does) for timing, trace fields, and recovery limits.
  Queued supervisor responses retain their original request coverage, including when a later request arrives in the same millisecond.
  Accepted bubbles and reactions keep their outbox progress when response confirmation fails, so journal errors do not resend them.
  Transport acceptance traces keep their original timestamps through confirmation failures; history checks, confirmation recovery, and card edits use separate event labels.
  Routing tests wait for outbox completion before checking response confirmations, so accepted sends cannot race those checks.
  The BlueBubbles plain-reply test checks transport acceptance instead of the obsolete empty return value ([#841](https://github.com/i098/Crewship/issues/841)).
- Fix [iMessage replies](https://github.com/i098/Crewship/blob/main/docs/imessage.md#what-it-does) to use plain wording, preserve requested exact output, and mask credential placeholders consistently ([#844](https://github.com/i098/Crewship/issues/844)).
- Skip the redundant CA-store inspection when changed distrust settings already force a rebuild; keep both pre-network trust checks ([#846](https://github.com/i098/Crewship/issues/846)).
- Send iMessage desk text as normal messages, including text sent with a reaction, even when later messages follow the selected target ([#852](https://github.com/i098/Crewship/issues/852)).
- Stop the iMessage desk from sending the fixed "I saved ...; no confirmed answer yet" receipt after eight seconds.
  The deadline still stops typing and hands unassigned requests to Firstmate, and the owner now gets only real answers ([#853](https://github.com/i098/Crewship/issues/853)).
- Send a short V2 iMessage front reply before relay or dispatch work, without completing the request or stopping its typing indicator ([#857](https://github.com/i098/Crewship/issues/857)).
- Desk no longer replies "I'll check <his words>"; the prompt forbids it, and the desk drops "I'll check", "I will check", "I'll look into" and "Let me check" replies ([#862](https://github.com/i098/Crewship/issues/862)).
- Stop the usage-tui stats sync from making herdr list its pane as an omp agent ([#891](https://github.com/i098/Crewship/issues/891)).
- Block the "I'll ask about" echo template in desk replies ([#901](https://github.com/i098/Crewship/issues/901)).
- The usage TUI quota refresh runs `omp usage --json` in its own session, so the pane no longer flickers as an `omp` agent ([#902](https://github.com/i098/Crewship/issues/902)).
- The crewship.si How page links to the About page ([#949](https://github.com/i098/Crewship/issues/949)).
- The ASCII harbor loads its unchanged start view sooner by building the walking graph only when an animated map walk first needs it ([#961](https://github.com/i098/Crewship/issues/961)).
- The Sentrux baseline accepts the intended How and About page links, so the quality gate passes on main again ([#962](https://github.com/i098/Crewship/issues/962)).
- The crewship.si home footer links to the Architecture docs page on crewship.si ([#969](https://github.com/i098/Crewship/issues/969)).

### Security

- Distrust the four emSign roots before Ansible network lookups and recover interrupted trust rebuilds.
  Update the system CA package and check the CA bundle and hashed certificate directories.
  Keep latest Node selection while enforcing the 22.23.4, 24.22.1, and 26.12.1 security minimums.
  Enforce pip 26.2.2 and certifi 2026.10.19 minimums when present in the repository, pruner, and fdu Python environments.
  Leave absent packages absent and retain Ubuntu certifi's system CA store.
  Report Python upgrades accurately with inherited packages and keep fdu replay unchanged under lowest-version resolver settings.
  Direct Node, requests, and pip to filtered system trust in shell profiles and the user-service environment.
  Disable pip's additive truststore backend and conflicting Node CA selectors while preserving unrelated flags.
  Honor custom uv project environments and reject unsafe Node archives before installation.
  Isolate runtime trust checks from inherited XDG configuration paths ([#830](https://github.com/i098/Crewship/issues/830)).
- Run the four instagrapi entrypoints in isolated uv environments with certifi>=2026.10.19. Exclude older pip and certifi packages from the base interpreter and current project without adding an unused pip installation ([#833](https://github.com/i098/Crewship/issues/833)).

## [0.4.7] - 2026-10-21

### Added

- Add a private, read-only token-suggestions report for existing usage metadata and saved Caveman measurements ([#668](https://github.com/i098/Crewship/issues/668)).
- Shared UI skills now cover ten missing UX decision rules, including response timing, progressive disclosure, input tolerance, and task completion ([#672](https://github.com/i098/Crewship/issues/672)).
- Add the public `prod-readiness` skill with 20 ordered checks, evidence-based verdicts, and links to existing guidance before production releases ([#673](https://github.com/i098/Crewship/issues/673)).
- Add optional private token-suggestions reader installation, a bounded manual service, and state-preserving disable and removal ([#677](https://github.com/i098/Crewship/issues/677)).
- Add `ship.sh setup` to report software, sign-ins and Firstmate readiness separately, with commands for missing steps from any directory.
  Check the running Herdr service regardless of `start_services`, and preserve the selected config in setup recovery commands.
  Recover a stopped Herdr service without another apply when other checks pass ([#692](https://github.com/i098/Crewship/issues/692)).
- The required pull request body check reruns after body edits and rejects invalid opening references, empty sections, missing checklist items, and unexplained unchecked items ([#695](https://github.com/i098/Crewship/issues/695)).
- Add opt-in daily private token-suggestion delivery, gated by a completed cycle for the configured inputs ([#722](https://github.com/i098/Crewship/issues/722)).
- Add bounded, metadata-only omp session support to private token-saving reports, including nested subagent and advisor sessions ([#729](https://github.com/i098/Crewship/issues/729)).

### Changed

- Pipeline pull requests use the repository template, omit generated intent, and keep validation evidence in a collapsed section ([#685](https://github.com/i098/Crewship/issues/685)).
- Lead the README with server requirements, the curl installer, and source-available license terms ([#691](https://github.com/i098/Crewship/issues/691)).
- Document issue form fields, dry-run commands, and pull request formatting for people and agents ([#694](https://github.com/i098/Crewship/issues/694)).
- Explain omp's first-run screens and remote GitHub device login without a server browser or clipboard ([#696](https://github.com/i098/Crewship/issues/696)).
- Provide a standalone Docker worker launch command, shell access, and the worker-only boundary ([#697](https://github.com/i098/Crewship/issues/697)).
- Recommend curl for fresh servers and explain Bun, Node.js, and pnpm launcher prerequisites and release selection ([#698](https://github.com/i098/Crewship/issues/698)).
- The one-command installer no longer repeats the full Ansible preview before applying; run `./ship.sh chart` for a separate preview ([#711](https://github.com/i098/Crewship/issues/711)).
- Semantic search is now opt-in with `--with sgrep` or `profiles.sgrep: true`; core installs skip its Rust build and model downloads ([#712](https://github.com/i098/Crewship/issues/712)).
- Run project-database smoke and Python checks on separate CI runners while preserving the combined required check ([#718](https://github.com/i098/Crewship/issues/718)).
- Link the private token-suggestions installation guide and its real-user CI checks from the configuration and architecture references ([#720](https://github.com/i098/Crewship/issues/720)).
- Complete the semantic-search opt-in documentation, migration guidance, credits, and optional-tool instructions ([#724](https://github.com/i098/Crewship/issues/724)).
- Batch read-only checks of required inputs, installed outputs, and legacy paths without changing missing-path or error behavior ([#726](https://github.com/i098/Crewship/issues/726)).
- Skip the redundant local plugin upgrade check on a fresh account while retaining marketplace updates and upgrades for existing installations ([#728](https://github.com/i098/Crewship/issues/728)).
- Batch remaining setup path checks while preserving input order, first-write configuration, existing directory permissions, check-mode behavior, and installation privileges ([#734](https://github.com/i098/Crewship/issues/734)).
- Install up to four independent native tools concurrently without changing latest-release resolution, checksum verification, dependent setup order, or unchanged-repeat behavior.
  Keep concurrent download progress messages on separate lines ([#735](https://github.com/i098/Crewship/issues/735)).
- Migration skips commands for missing legacy paths after stopping writers and refreshing collision checks, preserving existing data, migration order, and unchanged-repeat behavior ([#740](https://github.com/i098/Crewship/issues/740)).
- Load inactive setup task files only when selected, while preserving profile behavior, privilege boundaries, tags, and existing configurations ([#741](https://github.com/i098/Crewship/issues/741)).
- Batch Firstmate source inspection while retaining directory-aware copying, first-write behavior, symlink handling, and existing path-checker output ([#743](https://github.com/i098/Crewship/issues/743)).

### Fixed

- ETA and timeline charts keep date labels and the now marker clear, show completion only when supplied, and allow finish estimates based on stated evidence.
  Fixed-day intervals that can occur twice in one month retain distinct day labels ([#653](https://github.com/i098/Crewship/issues/653)).
- `ponytail-review` accepts one approved verdict unless a line starts with a finding location or negative net summary; it trusts prose-only cuts as clean.
  Finding locations support file paths with spaces ([#676](https://github.com/i098/Crewship/issues/676)).
- The guides clarify that unchanged applies report `changed=0` when no upstream tool has published a new release or source update since the last apply ([#680](https://github.com/i098/Crewship/issues/680)).
- Skip absent Herdr, Herdr Spaces, Chrome pruner and stall nudge units during install previews, including notified restarts. Keep installed-unit errors visible and leave real service starts unchanged ([#681](https://github.com/i098/Crewship/issues/681)).
- `scripts/new-issue` sends form data through the GitHub REST API and shows the child error summary and HTTP response body when issue creation fails ([#683](https://github.com/i098/Crewship/issues/683)).
- Print the selected Crewship release before main package setup. Explain pnpm's release-age policy when the registry lists a newer release ([#687](https://github.com/i098/Crewship/issues/687)).
- Ansible provisioning avoids injected-fact deprecation warnings and skips absent legacy directories while preserving migration through directory symlinks ([#688](https://github.com/i098/Crewship/issues/688)).
- Check available RAM before Firstmate setup questions and during `survey` and `setup`. Report the 8,000 MB worker spawn floor without changing it ([#689](https://github.com/i098/Crewship/issues/689)).
- Show short install progress lines, keep full output in private log files outside migration paths, and print the log path on success or failure.
  Keep password-required apply output visible.
  Keep the interactive terminal visible during new-host questions while capturing its output.
  Drain both output streams before the terminal session closes ([#690](https://github.com/i098/Crewship/issues/690)).
- Local provisioning now resolves the host configuration once and enables Ansible pipelining, while keeping the same tasks, tool versions, and verification ([#704](https://github.com/i098/Crewship/issues/704)).
- Managed `gh` and `gh-axi` wrappers now reject missing, unauthorized, or unresolved issue-write targets before either CLI starts, while worker-image checks verify the wrapped release paths ([#727](https://github.com/i098/Crewship/issues/727)).
- Include Mesa Vulkan drivers in the CI pool image for headless GPU tests ([#748](https://github.com/i098/Crewship/issues/748)).

## [0.4.6] - 2026-10-20

### Added

- Optional `board.github_sink` settings manage a user service that copies crew board messages to a GitHub issue ([#429](https://github.com/i098/Crewship/issues/429)).

### Fixed

- Fix fresh-host `ship.sh chart` previews for missing directories and Obscura releases, and fix the fleet-browser journald task ([#441](https://github.com/i098/Crewship/issues/441)).
- Restore fresh default installs by rebasing the Firstmate pane lifecycle patch onto current upstream code while preserving repeat-apply behavior ([#663](https://github.com/i098/Crewship/issues/663)).
- The installer waits up to ten minutes for package locks instead of failing during first-boot updates ([#664](https://github.com/i098/Crewship/issues/664)).

## [0.4.5] - 2026-10-20

### Added

- `instagram_dm.py stop` and a halt now write one flag file that `poll`, `listen`, `reply`, the reel curator, the Instagram front desk and `reel_watch.py` all honor ([#497](https://github.com/i098/Crewship/issues/497)).
- Watch Instagram reels without a login with `reel_watch.py` in the `instagram-dm` skill: one fetch at a time, at least 20 s apart, no cookies ([#499](https://github.com/i098/Crewship/issues/499)).
- Route anonymous Instagram reel fetches through the Geonode residential proxy when `GEONODE_*` settings are present in `reel_watch.py` (`instagram-dm` skill); with none set, the fetch stays direct ([#508](https://github.com/i098/Crewship/issues/508)).
- Install the global agent instructions only with `profiles.agent_instructions` (a host that already has them keeps them), set `instructions_mode` to skip, overwrite after a backup, or append one marked block to a file that exists, and make `~/.omp/agent/AGENTS.md` a one-line import of `~/.claude/CLAUDE.md` ([#510](https://github.com/i098/Crewship/issues/510)).
- Offer the global agent instructions on the installer checklist, off by default, and ask whether to skip, overwrite or append when one of the files already exists ([#511](https://github.com/i098/Crewship/issues/511)).
- Transcribe iMessage voice memos and audio attachments on the host with ffmpeg and whisperx, and file the note as `[voice memo, Ns] <words>` with the saved path; the front desk sees the same text ([#512](https://github.com/i098/Crewship/issues/512)).
- Install sgrep (local search by meaning for code and documents) on every host, with ripgrep and the Rust toolchain it needs, warm its models once, and tell agents in the global instructions to use it ([#519](https://github.com/i098/Crewship/issues/519)).
- The herdr Spaces host line shows how many agent panes are working, as "◉ working/total", after the machine shares ([#534](https://github.com/i098/Crewship/issues/534)).
- Seven public skills, `clean-code-classes`, `-comments`, `-errors`, `-formatting`, `-functions`, `-naming` and `-tests`, give rules for class design, comments, error handling, layout, functions, names and unit tests; they install only with `profiles.public_skills` ([#536](https://github.com/i098/Crewship/issues/536)).
- Four more public skills, `frontend-ui-craft`, `credentials`, `fleet-browser` and `third-party-signups`, cover UI hierarchy, handling secrets, the browser ladder and signups on an owner's standing authorization; they install only with `profiles.public_skills` ([#537](https://github.com/i098/Crewship/issues/537)).
- `blueprint/maintenance/mac-runner.sh` runs macOS GitHub Actions jobs on a Mac with just-in-time runners, one launchd agent per repository, all in one folder that one command removes ([#541](https://github.com/i098/Crewship/issues/541)).
- The CI pool job image now has Postgres 18 with pgvector. Postgres 17 stays. Each job starts the version it needs with `pg_ctlcluster` ([#552](https://github.com/i098/Crewship/issues/552)).
- A CI pool repository with `docker: dind` gets a Docker daemon of its own in each slot: a rootless `docker:dind-rootless` sidecar on the slot's own network, reached over TLS through `DOCKER_HOST`, never the host's socket. The job image now has the `docker compose` plugin ([#553](https://github.com/i098/Crewship/issues/553)).
- The `fm-imessage` card-page listener takes signed Instagram DM webhooks at `/instagram/webhook` and files each DM of the operator like the instagrapi poller does ([#556](https://github.com/i098/Crewship/issues/556)).
- `instagram-graph.ts` sends Instagram replies through the official API inside the 24-hour window, stores the API token with mode 600, and refreshes it ([#557](https://github.com/i098/Crewship/issues/557)).
- With `crewship_instagram_dm_backend: graph`, `fm-insta-reply` sends through the official Instagram API, `fm-imessage` takes the DM webhook, and a weekly timer refreshes the API token ([#558](https://github.com/i098/Crewship/issues/558)).
- The CI pool job image now includes the codex-gpui build dependencies (clang, cmake, OpenSSL, font, audio, Wayland, X11 and Vulkan development packages), so those jobs no longer install them on every run ([#559](https://github.com/i098/Crewship/issues/559)).
- Add opt-in request metadata, durable 35-day storage, retry-safe OTLP export, Pacific reports, and SigNoz custom dashboards ([#577](https://github.com/i098/Crewship/issues/577)).
- The harbor site now includes `/llms.txt` with links to the canonical Crewship documentation ([#588](https://github.com/i098/Crewship/issues/588)).
- The native usage adapter now keeps metadata in a bounded retry spool (`scripts/usage.py --store spool`) until SigNoz acknowledges it, packs an offline backlog by hour and model with lossless compression, and sends it in gzip requests with jittered spacing ([#593](https://github.com/i098/Crewship/issues/593)).
- `scripts/put-secret.sh NAME` creates or updates one Cloudflare Secrets Store secret from stdin without deletes or a Worker deploy, and the fleet-secrets Worker serves the one secret named in `FLEET_SECRETS_READABLE` at `GET /NAME`, which `scripts/fetch-secrets.sh NAME` prints ([#594](https://github.com/i098/Crewship/issues/594)).
- The Herdr Spaces sidebar shows cached Claude and OpenAI account quota means and each workspace's working/total agent count ([#597](https://github.com/i098/Crewship/issues/597)).
- Add an optical alignment rule to the `frontend-ui-craft` skill: center glyphs by visual mass, not bounding box, and check at the real viewing size ([#603](https://github.com/i098/Crewship/issues/603)).
- Add loading-policy, enabled-submit, relative-unit and UX-law rules to the `frontend-ui-craft` skill from five routed reels ([#606](https://github.com/i098/Crewship/issues/606)).
- The iMessage front desk takes `desk_provider` (`omp` or `inception`) and `desk_reasoning` settings; the default stays Claude Haiku 5.5 through omp with thinking off ([#615](https://github.com/i098/Crewship/issues/615)).
- `crewship.ci_pool.nice` lowers the CPU priority of CI: the slots get that `Nice=`, and job containers start in `ci.slice` with a lower `CPUWeight` and no CPU cap, so CI yields the CPU to agents and interactive work and still uses idle CPU ([#624](https://github.com/i098/Crewship/issues/624)).
- Add the `signal-chunks` public skill: a weekly deadline and eighteen-hour chunk method with CHUNK status updates ([#627](https://github.com/i098/Crewship/issues/627)).
- Add the public `mobile-app-first-build` skill for idea validation, platform choice, flow planning, building, testing, and release, with credit to u/olenami's guide ([#642](https://github.com/i098/Crewship/issues/642)).
- Add optional SigNoz usage installation with storage access checks, authenticated export, randomized scheduling and requests, deferred unit reloads, and data-preserving removal ([#644](https://github.com/i098/Crewship/issues/644)).

### Changed

- `instagram_dm.py` sends, tapbacks, typing indicators and read receipts now share one limiter (20-30 s apart, 10 texts an hour and 40 a day, 20 tapbacks and typing an hour, no sends for 30 min after an error), realtime events cause at most one poll every 30 s, and the poll timer jitters by 60 s ([#494](https://github.com/i098/Crewship/issues/494)).
- The Instagram front desk now waits 60 s of quiet after a reel link and answers a run of two or more links with one "got N reels" text and one tapback ([#495](https://github.com/i098/Crewship/issues/495)).
- The Instagram reel curator is now off by default (`crewship_instagram_curator_enabled`) and runs only on its own account, never the DM bot's, with at most 40 Instagram calls a run, no run within 60 min of DM activity or 24 h of a halt, and no run while the line is stopped ([#496](https://github.com/i098/Crewship/issues/496)).
- The Instagram DM note now carries a shared reel's author, caption and duration from the DM payload, and the bot makes no media, clip, user or download request of its own ([#498](https://github.com/i098/Crewship/issues/498)).
- Rename the `shared_postgres` profile to `project_databases`, because it holds a database of any engine for each project; a host config that still says `shared_postgres` keeps working ([#520](https://github.com/i098/Crewship/issues/520)).
- The storage guard now watches every mounted real block filesystem, not only the ones holding `/`, `/var/log`, the home and Docker, names the entries that grew most, and sends each alert to Firstmate as an inbox note ([#530](https://github.com/i098/Crewship/issues/530)).
- The storage guard FILL alert ignores a mount below STORAGE_FILL_MIN_PCT (70) use; WARN and CRIT are unchanged ([#532](https://github.com/i098/Crewship/issues/532)).
- The CI pool builds one runner image on the host with a compiler, GTK, Postgres 17, and bun, rebuilds it every hour, and starts every job from it ([#545](https://github.com/i098/Crewship/issues/545)).
- CI pool jobs keep the bun, npm, pnpm, cargo, and apt package caches between jobs, and write their heavy temporary data (/tmp, Postgres, apt) to the data disk ([#546](https://github.com/i098/Crewship/issues/546)).
- The CI pool watch runs every minute and restarts a slot only when GitHub shows its runner offline and the Docker daemon twice lists no container for it; slots stop their container with a grace period and wait for its removal ([#547](https://github.com/i098/Crewship/issues/547)).
- A Herdr pane and its agent now end together: closing either one ends both, a pane you close is never relaunched, and a crashed agent is still recovered. Herdr no longer resumes agents after a server restart, and the Firstmate patch layer gains `0005-herdr-pane-life.patch` ([#565](https://github.com/i098/Crewship/issues/565)).
- The iMessage desk answers supported basic questions with Haiku 5.5 and uses durable, deduplicated Firstmate handoffs for all other requests ([#578](https://github.com/i098/Crewship/issues/578)).
- The dependency patch table now describes queued inbox note timing independently of iMessage routing and links to the routing documentation ([#582](https://github.com/i098/Crewship/issues/582)).
- Arrange the SigNoz usage dashboard in shared rows, with the request and token line graphs side by side at the top ([#587](https://github.com/i098/Crewship/issues/587)).
- The `frontend-ui-craft` skill now covers fewer symbols, clearer value groups, readable actions and measured progress ([#591](https://github.com/i098/Crewship/issues/591)).
- The `frontend-ui-craft` skill is now two skills in one `ui-ux` folder, `app-dashboard` and `landing-marketing`, that share one `shared-basics.md`; the skill installer installs a skill in a group folder under its own name ([#612](https://github.com/i098/Crewship/issues/612)).
- The eta-timeline skill separates an ETA (when the current task or tasks finish) from a timeline (how long each project needs to reach its full vision, phase by phase with estimated dates) ([#616](https://github.com/i098/Crewship/issues/616)).
- The Herdr sidebar usage row shows each provider's percentage with no extra mark, also when an account has no weekly quota left ([#625](https://github.com/i098/Crewship/issues/625)).
- The agents profile installs the latest Ondine release, and public agent rules use it by default.
  Documentation diagrams use Ondine images with preserved source and flow-specific alternative text ([#645](https://github.com/i098/Crewship/issues/645)).
- The dashboard UI skill now requires Playwright measurements for skeleton layouts and a check for zero layout shift, with credit to Aiden Bai ([#646](https://github.com/i098/Crewship/issues/646)).

### Removed

- Remove the Updated badge from the README and preserve all other badges ([#567](https://github.com/i098/Crewship/issues/567)).

### Fixed

- `instagram_dm.py` no longer logs in by itself: a missing or dead session, or the first challenge, suspension, `feedback_required`, `login_required` or please-wait, halts the Instagram line until a human runs `resume`, and every failure names its exception class and endpoint ([#493](https://github.com/i098/Crewship/issues/493)).
- README feature and layout bullets now fit on one line, and the star history chart URL has a cache-busting parameter ([#517](https://github.com/i098/Crewship/issues/517)).
- A CI pool slot that hangs in `docker create` now times out and restarts, jobs no longer pull the runner image each time, and a watch timer restarts slots that stay without a container ([#543](https://github.com/i098/Crewship/issues/543)).
- The storage guard attempts alerts before scans or reclaim even when state initialization or pending writes fail.
  It retains saved requests for stable-ID retries.
  It derives state placement from the configured data directory.
  Only the lock owner changes saved state; only first-pass CRIT pressure enables reclaim ([#569](https://github.com/i098/Crewship/issues/569)).
- Configured data disks now supply supported native bulk defaults without replacing existing tool settings, credentials, or data.
  New bulk directories use mode `0700`; existing directory modes remain unchanged.
  Explicit environment values win, and bulk-only Herdr changes wait for its next start.
  Apply and preview reject unavailable pnpm configuration links before writing native defaults.
  Native settings that share a symbolic-link target retain all defaults after one apply.
  Legacy apply and preview tolerate a missing Bash startup file.
  User-manager defaults load before inactive services start without restarting active services.
  Pip cache overrides retain precedence across supported configuration locations and equivalent key spellings.
  Read-only pip override checks skip unavailable files, as pip does.
  Herdr reloads updated units before startup so stopped services do not inherit retired cache overrides.
  Worktree pruning tests disable automatic Git maintenance to prevent repository-copy races ([#570](https://github.com/i098/Crewship/issues/570)).
- Configured data filesystems now hold general syslog with native 128 MiB rotation, eight archives, mount protection and narrow access, while existing history remains intact.
  Validated activation now completes before old rotation ownership changes; unchanged service-enabled applies retry deferred or failed activation.
  Service-enabled applies clear failed activation limits and start an unchanged stopped or failed logger before rotation cleanup, without restarting a healthy logger.
  The setgid log directory preserves `adm` reader access after native rotation recreates the active file ([#571](https://github.com/i098/Crewship/issues/571)).
- Project database discovery now includes native configured Treehouse roots while keeping explicit root overrides, legacy home pools and registered projects ([#572](https://github.com/i098/Crewship/issues/572)).
- Fleet cleanup now covers native configured Treehouse roots and legacy home pools while preserving output-pruning checks and No-Mistakes reaper coverage ([#573](https://github.com/i098/Crewship/issues/573)).
- The mobile settlement test isolates host process metrics while keeping its no-change and changed-pane checks and the sidebar suite's subprocess entrypoint coverage ([#574](https://github.com/i098/Crewship/issues/574)).
- Fix the generated usage dashboard's Float64 metadata predicate and Pacific calendar labels for ClickHouse 25.12 ([#581](https://github.com/i098/Crewship/issues/581)).
- The preview and manual deploy commands in `site/README.md` now use the correct `site/` directory ([#595](https://github.com/i098/Crewship/issues/595)).
- The Spaces usage row now shows the Claude and OpenAI marks (Nerd Font glyphs) in place of the stand-in symbols `✳` and `◎` ([#600](https://github.com/i098/Crewship/issues/600)).
- `ci-pool.py watch` no longer fails on every run after an interrupted or failed write left its state file empty: the file is replaced whole, so a failed write keeps the old state, and an empty one counts as no sightings ([#602](https://github.com/i098/Crewship/issues/602)).
- A CI pool repository with `docker: dind` can set `userns: true`, so its sidecars run under an AppArmor profile that allows the user namespace rootless Docker needs on a host with `kernel.apparmor_restrict_unprivileged_userns=1`; other sidecars, job containers, and the host setting stay unchanged ([#607](https://github.com/i098/Crewship/issues/607)).
- Correct `frontend-ui-craft` rules 14 and 15 to match their reels: the equal-corner check applies to the play triangle only, and a skeleton is for known waits under about three seconds ([#609](https://github.com/i098/Crewship/issues/609)).
- The Herdr sidebar usage row shows the shared weekly quota left as the account mean that `omp usage` shows, labelled `7d left`, instead of an unlabelled mean of each account's fullest window of any length or model tier ([#614](https://github.com/i098/Crewship/issues/614)).
- The OMP usage patch applies again to the installed omp 18.12.1 release, so native usage collection and its tests work again ([#618](https://github.com/i098/Crewship/issues/618)).
- Herdr tests can no longer reach the live `default` session: pytest refuses an unstubbed `herdr`, and `tests/herdr-lab` runs real Herdr calls only in a named `fm-lab-*` session ([#622](https://github.com/i098/Crewship/issues/622)).
- `herdr-patch` keeps its image channel socket in `/run/user/<uid>`, so a cleaner of idle `/tmp` folders no longer turns the images of a long mosh connection into half-block characters ([#626](https://github.com/i098/Crewship/issues/626)).
- Document that the CI pool image has the `docker` CLI and `buildx`, and that a job that builds an image, such as `wrangler deploy` for a Worker with containers, needs `docker: dind` for a daemon ([#632](https://github.com/i098/Crewship/issues/632)).
- CI pool slots of one repository no longer share their tool, `~/.cache`, and cargo caches, so a job's cache cleanup cannot delete files under another job's running build. Each slot keeps its own caches in `<data_dir>/ci-pool/cache/<slot>/` ([#635](https://github.com/i098/Crewship/issues/635)).
- The messaging front desk accepts only structured replies or explicit actions, so raw model reasoning cannot become a text bubble.
  The worktree-prune tests disable automatic Git maintenance to prevent repository copy races in CI ([#638](https://github.com/i098/Crewship/issues/638)).
- The `ponytail-review` wrapper now requires exactly one approved positive verdict and permits only approved progress and information lines after Markdown normalization.
  Unapproved output, including cuts, negative summaries, findings, and free prose, fails the review ([#652](https://github.com/i098/Crewship/issues/652)).
- The iMessage bridge bounds startup requests, starts fallback transports in the background, and opens the listener without waiting for saved-message reads ([#654](https://github.com/i098/Crewship/issues/654)).
- Keep metered model calls independent of slow or failed usage collection, including process exit, with a bounded shutdown write and explicit unknown coverage ([#655](https://github.com/i098/Crewship/issues/655)).

## [0.4.4] - 2026-10-14

### Added

- A password gateway, on by default for a new host, opens the host's web pages over a Cloudflare Quick Tunnel: one password allows the visitor's address for 24 hours (`crewship.gateway.allow_hours`), and `--no-gateway` turns it off. An existing host keeps it off until `profiles.gateway: true` is set in `.local/host.yml` ([#369](https://github.com/i098/Crewship/issues/369)).
- The new public skill `openmontage` makes videos on demand with OpenMontage: install pointer, key names, `render.py` for Remotion props and three.js scenes (a rotating moon sample included), and `screencast.mjs`, which records a live site through Chrome DevTools into the cache dir that is pruned after 1 day; `render.py` can send a poster frame with `fm-imessage --image` (#392) ([#392](https://github.com/i098/Crewship/issues/392)).
- Add an Instagram front desk that answers DMs main has left alone for about 8 seconds ([#393](https://github.com/i098/Crewship/issues/393)).
- The `openmontage` skill now has a Motion and sound section (Remotion `spring()` for every move, synthesized click track, cuts on beat frames) and a Self-review step that scores segments and re-renders any under 8; `render.py --frames-every N` dumps review frames and `scenes/beat.tsx` is a spring and beat sample (#400) ([#400](https://github.com/i098/Crewship/issues/400)).
- The `instagram-dm` skill now has a reel curator, `reel_curator.py`, and a user timer `instagram-reel-curator.timer` that runs it three times a day: it pulls new reels from the accounts and hashtags in a host config file, skips any reel already logged or in the operator's thread, transcribes them with the `watch` skill, scores them with one `omp -p` call, rejects engagement bait, and shares at most three a day with one line (what, repo link, why), logging every pick and rejection in `reels.jsonl` (#403) ([#403](https://github.com/i098/Crewship/issues/403)).
- The new `slack-relay` skill relays important Slack messages to iMessage: it reads the slk TUI cache read-only, keeps DMs, mentions, thread replies, decisions, deadlines, asks and incidents with one `omp -p` call, sends at most one `fm-imessage` text per minute, dedupes by message ts and logs every kept or dropped message. It ships an opt-in `systemd --user` unit and never writes to Slack (#410) ([#410](https://github.com/i098/Crewship/issues/410)).
- A `site-walkthrough-video` skill records a smooth walk-through of a 3D or WebGL site, with real keyboard and mouse-look input, a planned route, spring turns, frame-exact parallel capture and a per-leg review ([#412](https://github.com/i098/Crewship/issues/412)).
- The `forgejo` profile now shows in [Configuration](docs/configuration.md#profiles) and [Default config](docs/default-config.md) with the other profiles, and `blueprint/config/default.yml` sets it to `false`. [Self-hosted Forgejo](docs/forgejo.md) also covers the published URL, security and removal ([#418](https://github.com/i098/Crewship/issues/418)).
- `fm-imessage --card` sends an iMessage app card: a `choice` card whose tap files `[iMessage card pick] <key>: <choice>` with the Firstmate inbox and edits the bubble in place, or a `bars`, `timeline` or `table` card drawn on its page. A card-only listener serves the pages by single-use, expiring tokens behind a named Cloudflare tunnel (`crewship.imessage.cards`) ([#419](https://github.com/i098/Crewship/issues/419)).
- The opt-in `forgejo` profile (`crewship.profiles.forgejo`) runs a self-hosted Forgejo; [Self-hosted Forgejo](docs/forgejo.md) describes it. The recipe (`blueprint/ansible/tasks/forgejo.yml`) runs the latest Forgejo release on `127.0.0.1:20250` with SQLite after its checksum and its release-key signature match. It publishes Forgejo to the tailnet over HTTPS when Tailscale runs with HTTPS certificates enabled, and otherwise keeps the installed tailnet URL; it uses the loopback URL only on a first install. It creates an admin account with a host-local password, and dumps Forgejo every night with a copy of its secret files, which a restore needs. Before a new release first starts, the installed release makes the same dump, also when the service is stopped; if that dump fails, the apply stops and Forgejo keeps the installed release ([#420](https://github.com/i098/Crewship/issues/420)).
- `forgejo-github-push enable <owner>/<repo> <GitHub URL>` makes a Forgejo repository push every branch that a push created or updated, except `main`, `master` and its default branch, to GitHub. Each push leases on the commit the hook last pushed for that branch, so a rebased branch replaces it, but a commit made only on GitHub (Update branch, a suggestion, a web edit) is never overwritten: the push fails and each later push of the branch warns until the branch merges it. It never pushes `main`, `master`, the default branch or tags and never deletes a GitHub branch. A push that fails three times for another reason stays as a failed `forgejo-github-push-*` user unit. Forgejo mirrors are off, also in the API, because a push mirror deletes every GitHub branch that it does not push ([#421](https://github.com/i098/Crewship/issues/421)).
- Apply installs `forgejo-axi` with the `agents` profile. With the Forgejo recipe and the `agents` profile, apply also creates a scoped Forgejo token once in a mode-600 file, and gives the no-mistakes daemon the Forgejo base URL and that token through a drop-in. Apply never restarts the daemon; a restart loads the drop-in ([#422](https://github.com/i098/Crewship/issues/422)).
- `crewboard github-sink` posts the messages of crew board topics (default `fleet`) as one batched REST comment on a GitHub issue every 5 minutes or more, through the host's gh login ([#427](https://github.com/i098/Crewship/issues/427)).
- With the crew board on, a message on the board's `fm` topic wakes Firstmate within about a second, and an optional `config/board-doorbell` rings the pane of a task that gets a `task/<id>` message, through the carried Firstmate patch `0004-watch-crewboard-event-source.patch` ([#434](https://github.com/i098/Crewship/issues/434)).
- iMessage cards have a `text` kind that reads the `fm-text-card` lines, `fm-text-card --send` and `eta_timeline.py --send` can send a text or timeline card, and the docs name the Mac limit of app cards ([#435](https://github.com/i098/Crewship/issues/435)).
- An opt-in `jj` profile installs the latest Jujutsu release for agents, verified against its published digest, and [docs/jj.md](docs/jj.md) explains how to use it colocated with git, with one `jj workspace` per worktree and without `jj undo` or `jj op restore` ([#448](https://github.com/i098/Crewship/issues/448)).
- The eta-timeline skill shows the percent complete of each bar: an optional `percent` per item, else the elapsed share of start..end, with a darker fill for the done part ([#451](https://github.com/i098/Crewship/issues/451)).
- The new public skill `repo-readme` teaches the README structure for a repository: hero with badges and a Sponsor button, a live screenshot, present-tense features, quick start, a how-it-works diagram, repository layout and license, with a fill-in template and a polish checklist (community files, templates, topics, social preview). (#458) ([#458](https://github.com/i098/Crewship/issues/458)).
- `bunx crewship`, `install.sh` and `./ship.sh dock` show one checklist of every opt-in feature on a new host, and `--with NAMES` answers it (`--with none` for the core only). `--with` replaces `dock --board`, and a choice brings what it needs, such as `docker` for `fleet_guards` ([#461](https://github.com/i098/Crewship/issues/461)).
- The opt-in `fdu` profile installs [fdu](https://github.com/jlevy/fdu), a fast gitignore-aware `du` for large worktrees, with `uv tool install` and moves it to the newest release on each apply ([#470](https://github.com/i098/Crewship/issues/470)).
- At CRIT the storage guard also removes gitignored build output (`node_modules`, `.venv`, `target`, `dist`, `.next`, ...) that nothing changed for 7 days in Treehouse pool worktrees. `find` discovers it, and the opt-in `fdu` profile only supplies the sizes in the report (`du` otherwise). It never touches tracked files, uncommitted or unpushed work, or paths outside the pools, and `worktree-prune.sh --dry-run` lists what it would remove ([#471](https://github.com/i098/Crewship/issues/471)).
- The install checklist and `--with` offer the `fdu` profile ([#483](https://github.com/i098/Crewship/issues/483)).
- The opt-in install checklist (`bunx crewship`, `install.sh --with`, `SETUP.md`) now offers `forgejo`, the self-hosted Forgejo. A container worker image does not offer it, because Forgejo runs as a host service ([#486](https://github.com/i098/Crewship/issues/486)).

### Changed

- The worker image is smaller: a `builder` stage provisions it and deletes the files no worker process reads (apt indexes, node C headers, source maps and TypeScript declarations in the npm tool prefixes, omp's unused `onnxruntime-web` and extra `onnxruntime-node`, the AVX2 copy of omp's native addon, and Mesa's GPU driver and LLVM), strips the symbol tables of the rustup toolchain and the npm native addons, and the `worker` stage copies the result into one layer; `.dockerignore` also keeps the Dockerfile, the changelog, the contributor and setup guides and `install.sh` out of the build context ([#391](https://github.com/i098/Crewship/issues/391)).
- **Breaking:** the `shared_postgres` profile no longer runs one host-wide Postgres container. Each project gets one dev database container of the engine its own compose file names (Postgres, MySQL, MariaDB or Redis), shared by all of its worktrees, with its own port, password and data volume, and the seeder writes `DATABASE_URL` or `REDIS_URL` into each worktree's `.env.local`. The `crewship-shared-postgres` container and its volume stay untouched; [Project databases](docs/shared-postgres.md#migrate-from-the-host-wide-postgres) explains how to move the data ([#426](https://github.com/i098/Crewship/issues/426)).
- `fm-imessage --card` sends a Spectrum app bubble with its live view again by default (`"app": false` keeps the link), the bubble shows the title and one status line, and the card page looks like an iOS view in light and dark mode ([#432](https://github.com/i098/Crewship/issues/432)).
- `fm-text-card --send` and `eta_timeline.py --send` send their PNG image by default again; `--card` sends a `text` or `timeline` card first, with the PNG as the fallback ([#438](https://github.com/i098/Crewship/issues/438)).
- The per-project database CI steps, Ansible task names and `scripts/ship.py` errors now say "project database" instead of "shared Postgres" ([#447](https://github.com/i098/Crewship/issues/447)).
- The architecture, agent-host-move, agents/architecture and fleet-guards docs now link to the per-project dev databases instead of the host-wide Postgres ([#449](https://github.com/i098/Crewship/issues/449)).
- The public skills and rules install only when `profiles.public_skills` is true. A new host gets none; a host that already has them keeps them, and turning the key off deletes nothing ([#460](https://github.com/i098/Crewship/issues/460)).
- A new host config now turns on only `agents` and `firstmate`. `development`, `docker`, `chat` and `gateway` are off until chosen, and `./ship.sh dock` no longer opens the gateway or takes `--no-gateway`. A host config that already sets these keys keeps its values; a host config with no `chat` key no longer gets the chat clients ([#462](https://github.com/i098/Crewship/issues/462)).
- The Koncreet host hardening toolkit installs only with `profiles.koncreet`, which the install checklist offers. A new host config turns it off; a host config without the key keeps getting it ([#472](https://github.com/i098/Crewship/issues/472)).

### Fixed

- The installer no longer fails when GitHub's API rate limit (60 requests an hour per IP without `GITHUB_TOKEN`) is spent: `scripts/provisions.py` then reads each tool's latest release from github.com's public pages (the `releases/latest` redirect, the release Atom feed and the asset list with its SHA-256 digests), which have no request budget, and prints a message saying so ([#397](https://github.com/i098/Crewship/issues/397)).
- The `./ship.sh chart` preview no longer fails on a fresh host with a missing `~/.config/btop` directory, because the btop configuration preview now waits for the directory ([#398](https://github.com/i098/Crewship/issues/398)).
- The release lookups in `scripts/provisions.py` now retry a dropped connection, a TLS EOF, a timeout or a 5xx answer three times, as the downloads already did, so one network hiccup no longer fails an apply ([#399](https://github.com/i098/Crewship/issues/399)).
- The reel curator now sends only English reels: before scoring it drops a reel whose spoken language (the language the `watch` skill names, else a common-word count) or caption is not English, and logs it as `non-english:<lang>` (#406) ([#406](https://github.com/i098/Crewship/issues/406)).
- The link preview image (`site/public/og.png`) and the repository social preview show only "Crewship", without the subtitle (#416) ([#416](https://github.com/i098/Crewship/issues/416)).
- `fm-imessage --card` now sends the card page's URL as a plain text by default, which iMessage shows as a link preview from the page's Open Graph tags, because a Spectrum app card shows only a plain balloon on a phone without the Spectrum app; `"app": true` still sends the app bubble ([#428](https://github.com/i098/Crewship/issues/428)).
- The project database seeder now removes the legacy `DATABASE_URL` line, left by the old host-wide Postgres, from the `.env.local` of a Redis project ([#442](https://github.com/i098/Crewship/issues/442)).
- An iMessage card now opens as a full-width sheet, and its page fills the width Messages gives it: text, bars and tables reflow with no fixed width. A card is a live bubble only with `"live": true`; the live bubble has a narrow width that Messages sets (#443) ([#443](https://github.com/i098/Crewship/issues/443)).
- An apply for a second account, such as a sandbox or test home, no longer repoints the host's `/usr/local/bin/herdr` and `/usr/local/bin/herdr-patch` links. Apply changes these links only when they are missing or already point into the account's own home, and verify checks them only for that account ([#464](https://github.com/i098/Crewship/issues/464)).

## [0.4.3] - 2026-10-13

### Added

- `fm-imessage --image PATH [caption]` sends a photo (png, jpg or webp) over the Photon line, downscaling a side over 2048 px and queueing it like a text bubble ([#340](https://github.com/i098/Crewship/issues/340)).
- Hosts with the `firstmate` profile now install a user timer that types a nudge into main Firstmate's herdr pane when an operator note or a wake waits too long, so an idle main session starts a turn again ([#346](https://github.com/i098/Crewship/issues/346)).
- The stall nudge also wakes main Firstmate once for each Lavish board answer that nobody replied to within 300 s, and now nudges after an operator note waits 45 s, checking every 15 s with at least 120 s between nudges ([#349](https://github.com/i098/Crewship/issues/349)).
- The `firstmate` profile installs a registered Firstmate check that clears stale unsent text from a second mate input box and rings its doorbell ([#356](https://github.com/i098/Crewship/issues/356)).
- Hosts that set `crewship_gh_replies_account` get a registered Firstmate check that wakes main when someone else comments on or reviews a GitHub PR or issue ([#357](https://github.com/i098/Crewship/issues/357)).
- Hosts with the `firstmate` profile now install `fm-usage-brief`, `fm-usage-remind` and `fm-text-card`: while the owner texts Firstmate, the stall nudge service sends an image card of Claude and Codex use, server load, RAM and disks at most once an hour, and `fm-text-card` renders any short update as an image card ([#358](https://github.com/i098/Crewship/issues/358)).
- Add `scripts/new-issue`, which files issues that follow the issue forms ([#360](https://github.com/i098/Crewship/issues/360)).
- The new public skill `eta-timeline` answers an ETA question with a timeline chart: an 840 px wide PNG in the operator's local time, with one bar per item, done dots, moved items in amber and a "now" line, rendered by headless Chrome (#375).
  The new public skill `usage-card` answers usage, quota, resource, server load and disk questions with the `fm-usage-brief --png` card (#375) ([#375](https://github.com/i098/Crewship/issues/375)).
- The new public skill `manim` explains math and diagrams with Manim animations: a scene template and `render.py`, which renders mp4 or gif into one cache dir pruned after 1 day and can send the gif with `fm-imessage --image` (#381) ([#381](https://github.com/i098/Crewship/issues/381)).
- Added the public `instagram-dm` skill: it reads the agent Instagram DMs with `instagrapi` and passes each shared post link, normalised to the `/reel/` form, to yt-dlp. It is read-only by default ([#382](https://github.com/i098/Crewship/issues/382)).
- The `instagram-dm` skill now uses `instagrapi` (saved session, email-code login). With `crewship_instagram_dm_operator` set, a `firstmate` host keeps a realtime listener and a backstop poll timer that file each new DM from the operator with the Firstmate inbox (read receipt included), and installs `fm-insta-reply` to answer by text, reaction or typing indicator. No media is downloaded ([#385](https://github.com/i098/Crewship/issues/385)).

### Changed

- The how page explains movement, the shape list, windows and zoom, and the harbor shows a one-time zoom hint ([#338](https://github.com/i098/Crewship/issues/338)).
- The landing page folder `harbor/` is now `site/`, `proxy-fixes/` is now `blueprint/patches/proxy-fixes/`, and `SECURITY.md`, `SUPPORT.md`, and `CODE_OF_CONDUCT.md` are now in `.github/` ([#348](https://github.com/i098/Crewship/issues/348)).
- Split `blueprint/ansible/group_vars/all.yml` into one file per topic under `blueprint/ansible/group_vars/all/`, with the same variables and values ([#352](https://github.com/i098/Crewship/issues/352)).
- The top level is grouped into `blueprint/` (the Ansible playbook and everything it provisions), `apps/` (`crewboard`, `imessage`, `fleet-secrets`), and `tools/` (`npm`, `herdr-patch`, `dia-debug`); `install.sh` moves private skills and rules from an older install into `blueprint/skills/private/` and `blueprint/rules/private/` ([#354](https://github.com/i098/Crewship/issues/354)).
- The installer puts omp and the agent CLIs in place with `bun add -g` instead of npm, `~/.bun/bin` is on the `PATH` of shells and user units, and the docs show `bunx crewship` first with `npx crewship` and `pnpm dlx crewship` as the other ways to run the package ([#367](https://github.com/i098/Crewship/issues/367)).
- The worker image drops the package-manager caches (npm, uv, bun, pip, cargo), the rustup docs, the onnxruntime-node binaries for other operating systems and CPU architectures, and the onnxruntime CUDA and TensorRT providers, which makes it smaller with the same tools; `.dockerignore` also keeps `docs/`, `changelog.d/` and all tests except `tests/container-smoke.sh` out of the build context ([#377](https://github.com/i098/Crewship/issues/377)).

### Fixed

- Every `pr-preview` board now ends with a roomy approval form: stacked choices, a full-width comment box for "Request changes", a right-aligned Send, and pass badges that no longer wrap (#342) ([#342](https://github.com/i098/Crewship/issues/342)).
- The iMessage bridge tests pick their ports without collisions under xdist, so the bridge no longer exits at start with EADDRINUSE ([#344](https://github.com/i098/Crewship/issues/344)).
- The `herdr-patch` escape-sequence patterns spell their byte ranges as explicit hex escapes, which closes CodeQL alerts #6 and #7; the bytes they match do not change ([#365](https://github.com/i098/Crewship/issues/365)).
- `npx crewship` and `npm i -g crewship` no longer fail with EBADPLATFORM on macOS and Windows (#368): the package has no `os` restriction, `crewship --version` prints the package version, and off Ubuntu the launcher prints one line saying to run it on the server ([#368](https://github.com/i098/Crewship/issues/368)).
- Two iMessage tests no longer fail at random: the fake Photon's outage counter was overwritten by the bridge (#374) ([#374](https://github.com/i098/Crewship/issues/374)).

## [0.4.2] - 2026-10-11

### Added

- `npx crewship update` installs the newest release over a host, keeping its `.local/` files, and migrates a v0.4.0 host's tool links and removed `host.yml` keys first; the README says so ([#284](https://github.com/i098/Crewship/issues/284)) ([#284](https://github.com/i098/Crewship/issues/284)).
- The crewship.si harbor plays positional ambient sound after the first click or tap: sea and surf, the fountain, wind in the trees, the ship's creaking timbers, fire in the rooms, and distant gulls, each fading with distance, with a speaker button that mutes it and remembers the choice ([#287](https://github.com/i098/Crewship/issues/287)).

### Changed

- The harbor island now rises into gentle, slope-shaded hills with curving dirt roads, and its grass, sand and roads blend without square patches ([#203](https://github.com/i098/Crewship/issues/203)).
- The harbor ship's deck stairs are now a steep companionway ladder with thick handrails on posts, and the ship's wheel stands on the cabin roof with eight handled spokes, a hub, and a pedestal.
  The upright wheel now runs across the ship, with its axle along the keel and its handles and hub cap pointing aft toward the helmsman.
  Keyboard and touch movement now use short segments so slow frames do not skip the ladder treads.
  The exterior now reduces glyph detail during slow rendering or missed frames to keep the stern scene responsive.
  The CI checks now cover exterior and interior detail adaptation and use fixed grids for browser geometry checks ([#222](https://github.com/i098/Crewship/issues/222)).
- CI runs the Python tests in parallel with pytest-xdist, splits the slow harbor scene test into six parts, overlaps the shared Postgres smoke with the tests, and runs only the iMessage tests, plus a short core, for a pull request that changes only `imessage/` ([#269](https://github.com/i098/Crewship/issues/269)).
- README setup is one line to paste into your AI, and Opus 5.5 falls back to Fable 5.1 at medium thinking ([#274](https://github.com/i098/Crewship/issues/274)).
- The harbor scene now starts zoomed out like Cmd-minus once and stays that way while you walk: glyphs are 0.9 times as tall up to 2560 by 1440 stages (larger stages get taller glyphs to cap the cell count) and drawn on whole device pixels, and a slow outdoor frame casts every other row instead of growing the glyphs (only a touch device whose fields and shadows are already off may grow them, up to 1.5 times, and they shrink back when frames are fast) ([#278](https://github.com/i098/Crewship/issues/278)).
- The README puts How it works below Quick start, and its Show all features and Default config lists moved to docs/features.md and docs/default-config.md ([#280](https://github.com/i098/Crewship/issues/280)).
- The daily sponsors workflow and its script are removed, because the README has no Sponsors section for them to fill ([#282](https://github.com/i098/Crewship/issues/282)) ([#282](https://github.com/i098/Crewship/issues/282)).
- The harbor's house windows, ship cabin windows and gun ports are now openings you see through both ways: the outside from inside each room, and the lit room from outside ([#291](https://github.com/i098/Crewship/issues/291)).
- The README and the crewship.si landing page link each feature and section to its docs page again, and the Architecture page is linked from both ([#293](https://github.com/i098/Crewship/issues/293)) ([#293](https://github.com/i098/Crewship/issues/293)).
- README tagline is now "This makes it super easy to start using agents in the cloud, enjoy!", and the landing page and npm package descriptions match it ([#296](https://github.com/i098/Crewship/issues/296)).
- The `pr-preview` skill renders every board in GitHub dark mode only ([#304](https://github.com/i098/Crewship/issues/304)).
- The harbor's how page now leads with a plain explanation that the scene is drawn natively by a ray caster on a 2D canvas, with a step diagram, the shapes used and measured frame costs ([#311](https://github.com/i098/Crewship/issues/311)).
- On a desktop, the harbor on crewship.si now casts and draws its rows in web workers on the other cores, so slow frames never cost rows, shadows or glyph size; only a slow phone turns shadows off and then grows glyphs, never past 1.5 times ([#314](https://github.com/i098/Crewship/issues/314)).
- Sync the recipe with the current host: the home model runs Opus 5.5 at high thinking, OpenAI requests use the priority tier, ordinary crew work goes to Sonnet 5.5 first and to Sol 6.1 only when the Anthropic quota is exhausted, and secondmates run Opus 5.5 at medium thinking ([#334](https://github.com/i098/Crewship/issues/334)).

### Fixed

- The night clouds now use soft, wind-stretched noise with holes, tapered cumulus sides, cached moon-side light, and dim stars through thin cloud ([#223](https://github.com/i098/Crewship/issues/223)).
- The installer installs GitHub's source archive of the tag, after checking its commit against the tag, when a release has no install artifact; releases are immutable, so the release steps now attach the artifact to the draft before publishing ([#265](https://github.com/i098/Crewship/issues/265)).
- Pushes to main no longer cancel each other's CI runs, so the README badge reflects the latest run ([#276](https://github.com/i098/Crewship/issues/276)).
- The pre-rename migration no longer stops `crewship update` on a v0.4.0 host: the share directory the installer already created (releases, tools, lock file) no longer counts as a clash, and the old directory is merged into it ([#284](https://github.com/i098/Crewship/issues/284)) ([#284](https://github.com/i098/Crewship/issues/284)).
- Fence posts and signs in the harbor scene keep level ground under them again: trees no longer build the ground-seating grid before the rest of the scenery stands ([#288](https://github.com/i098/Crewship/issues/288)).
- The harbor page footer keeps its Architecture link, and the code-quality gate no longer reports a coupling regression for it ([#298](https://github.com/i098/Crewship/issues/298)).
- The harbor page now gives every scene object a doc sign, so the iPhone WebKit check passes again, and a sign with no entry no longer throws ([#300](https://github.com/i098/Crewship/issues/300)).
- Inside the ship's cabin on crewship.si, the ambient sound now comes from the right place: the listener and the cabin lantern use the world position and heading, not the room's own turned frame ([#322](https://github.com/i098/Crewship/issues/322)).
- CI no longer starts two runs for one PR head when a label is added; the changelog check now runs as its own workflow ([#330](https://github.com/i098/Crewship/issues/330)).

## [0.4.1] - 2026-10-11

### Added

- The iMessage bridge can use self-hosted BlueBubbles relays on Macs, alone or as the fallback line when Photon fails, with relay failover, no double sends, and de-duplicated inbound messages ([#62](https://github.com/i098/Crewship/issues/62)).
- Firstmate briefs add optional crew board instructions, and supervisor start output adds a read-only subscription step while the status file remains the durable ledger ([#120](https://github.com/i098/Crewship/issues/120)).
- The harbor plaza has a stone fountain with flowing water, a solid basin, and a mini map marker ([#134](https://github.com/i098/Crewship/issues/134)).
- Visitors can enter the harbor house, explore a warmly lit ASCII room, and walk back outside with keyboard or touch controls.
  See the [house guidance](https://github.com/i098/Crewship/tree/main/harbor#harbor) for controls and the [frame loop](https://crewship.si/how.html#frame-loop) for adaptive detail ([#153](https://github.com/i098/Crewship/issues/153)).
- `fm-imessage --reply N` checks ordered history across BlueBubbles relays; plain sends never thread, and `--no-thread` forces plain ([#156](https://github.com/i098/Crewship/issues/156)).
- The harbor hides the initial page text and adds a skippable ASCII noise intro that fades in from black and respects reduced motion ([#158](https://github.com/i098/Crewship/issues/158)).
- Add opt-in shared Postgres with Docker access checks, TCP readiness, per-project databases and roles, and private environment files for serialized worktree seeding ([#164](https://github.com/i098/Crewship/issues/164)).
- The harbor ship's cabin is detailed and opens onto a furnished room, and its deck stairs have real treads, risers, and hand rails ([#194](https://github.com/i098/Crewship/issues/194)).
- Visitors can climb down a lantern-lit hatch on the pirate ship to a gun deck with a cannon on a wheeled carriage at every gun port, racks of round shot, dark cross-beams, and the moonlit sea outside the ports, and climb back up with keyboard or touch controls ([#196](https://github.com/i098/Crewship/issues/196)).
- The crewship.si night sky has three layers of moonlit clouds that move with the wind and pass in front of the moon and the stars ([#198](https://github.com/i098/Crewship/issues/198)).
- Links to https://crewship.si show a link preview: the title, the tagline, and a 1200x630 image of the ship, the house, and the moon drawn by the landing page's own renderer, with a new favicon and an apple-touch-icon ([#200](https://github.com/i098/Crewship/issues/200)).
- The harbor island has tufts of tall grass that sway in the wind, densest along path edges and on the beach slopes, and still with reduced motion ([#204](https://github.com/i098/Crewship/issues/204)).
- The harbor house shows four framed public-domain paintings by Hokusai, Vernet, Aivazovsky, and Turner, drawn as glyphs with brass name plaques ([#226](https://github.com/i098/Crewship/issues/226)).
- Crewship installs checksum-verified Pyrefly musl releases on every host for Python type checks and language-server support ([#231](https://github.com/i098/Crewship/issues/231)).
- Every host gets verified Neovim, compiler prerequisites, and a LazyVim/Pyrefly starter for missing or empty configuration directories, while other paths remain unchanged ([#232](https://github.com/i098/Crewship/issues/232)).
- A public skill, `code-clarity` (MIT, by Lakr233), for readable code: naming, early return, abstraction levels and class design. Vendored unchanged from [Lakr233/code-clarity](https://github.com/Lakr233/code-clarity) at commit `a0d5802` ([#233](https://github.com/i098/Crewship/issues/233)).
- A public skill, `pr-preview`, that builds a Lavish board recreating the GitHub PR, issue or comment page before it is posted: the header with "wants to merge N commits into base from fork:branch", the body rendered by GitHub's Markdown API with the Primer Markdown CSS (vendored from `github-markdown-css`, MIT), and Commits and Files changed tabs from the real branch ([#236](https://github.com/i098/Crewship/issues/236)).
- Add an optional `--rules` contribution rules cross-reference table to the `pr-preview` skill ([#247](https://github.com/i098/Crewship/issues/247)).

### Changed

- **Breaking:** renamed the config keys and variables to Crewship names, with no aliases. `ship.sh` rewrites an old host config once, keeps a private backup beside it, and prints a notice. Update these names by hand: Compose, devcontainer, and image `FACTORY_USER`, `FACTORY_UID`, `FACTORY_GID`, `FACTORY_HOME`, `FACTORY_WORKSPACE`, `CODE_FACTORY_TAG`, `CODE_FACTORY_SECRET_DIR`, `CODE_FACTORY_ROOT`, `CODE_FACTORY_CONFIG`, `CODE_FACTORY_IMAGE` are now `CREWSHIP_USER`, `CREWSHIP_UID`, `CREWSHIP_GID`, `CREWSHIP_HOME`, `CREWSHIP_WORKSPACE`, `CREWSHIP_TAG`, `CREWSHIP_SECRET_DIR`, `CREWSHIP_ROOT`, `CREWSHIP_CONFIG`, `CREWSHIP_IMAGE`; the Docker build argument `FACTORY_CONFIG` is now `CREWSHIP_CONFIG_FILE`; direct `ansible-playbook -e factory_*` overrides are now `crewship_*`, and `code_factory_repo` is now `crewship_repo` ([#97](https://github.com/i098/Crewship/issues/97)).
- **Breaking:** renamed the on-host paths and unit names from `code-factory` to `crewship`, with no aliases: for example `~/.local/share/crewship`, `~/.cache/crewship`, `~/.local/state/crewship`, `/usr/local/lib/crewship`, `crewship-vnc.service`, `crewship-novnc.service`, the omp extensions `crewship-herdr-sidebar.ts` and `crewship-quality-gate.ts`, the Compose project and image `crewship/worker`, `/opt/crewship` in the image, and the Firstmate patch trailer `Crewship-Patch`. The playbook migrates an existing install once: it stops and removes the old units, moves the old paths to the new names, and then installs and enables the new units; a second apply changes nothing. Compose and devcontainer volumes get new names; copy their data by hand ([#98](https://github.com/i098/Crewship/issues/98)).
- The CI runner label is now `crewship` ([#99](https://github.com/i098/Crewship/issues/99)).
- Crewship adds tiered crewmate models, verified Pi-only gate selection, and Codex long-context overrides that preserve user configuration across YAML and legacy JSONC formats ([#110](https://github.com/i098/Crewship/issues/110)).
- The harbor house now has roof and wall trim, framed warm windows with sills, and a framed door with a step.
  The house trim preserves Releases targeting, the feature anchor, collision bounds, and map cells ([#135](https://github.com/i098/Crewship/issues/135)).
- The harbor island has varied paving, stones and grass tufts, textured trees, and a clearer shoreline with foam and rocks ([#136](https://github.com/i098/Crewship/issues/136)).
- Document the release version policy: patch bumps only, with minor or major bumps requiring owner approval ([#137](https://github.com/i098/Crewship/issues/137)).
- Crewmates use per-task model tiers with Sonnet 5.5 or GPT-6.1 Sol as the default, and the README checks these tiers against `config/crew-dispatch.json` ([#138](https://github.com/i098/Crewship/issues/138)).
- The harbor ship has a larger tapered hull, two square-rigged masts with pale sails, a pirate flag, cannons, railings, and warm lanterns.
  Map walks from the dock and ship use supported gangway and stair connections and avoid deck obstacles in both directions.
  Ship cloth shading uses a separate path to keep the structural complexity gate clean ([#154](https://github.com/i098/Crewship/issues/154)).
- The mobile harbor joystick now sits at the bottom-left with safe-area spacing, while touch look remains available on the right ([#155](https://github.com/i098/Crewship/issues/155)).
- Harbor pop-ups now use short ASCII signs with clickable grid links and off-screen keyboard and screen reader access.
  The docs link opens the feature index.
  Signs reflow on narrow phones and use compact scene placement when no clear rectangle fits.
  Compact signs keep their links clear of the touch move pad.
  Keyboard link focus closes the map and cancels pending automatic selection ([#159](https://github.com/i098/Crewship/issues/159)).
- Replace architecture prose with six diagrams and preserve the detailed reference for agents with updated section links ([#160](https://github.com/i098/Crewship/issues/160)).
- The crewship.si scene runs at a higher frame rate: it tests only the objects each part of the screen can see and redraws only changed cells ([#161](https://github.com/i098/Crewship/issues/161)).
- The README features section now uses a distinct label for its collapsed list ([#186](https://github.com/i098/Crewship/issues/186)).
- One scene wind fills the harbor ship's sails into gently moving curved bellies with taut sheets. A black skull-and-crossbones flag and the pennants stream with it ([#195](https://github.com/i098/Crewship/issues/195)).
- The harbor house room now has a fireplace with a fire, a bookcase, chairs, an armchair, sea charts, crates, a sea chest, potted plants, and a rug ([#197](https://github.com/i098/Crewship/issues/197)).
- The README footer now lists documentation links with short, readable labels ([#199](https://github.com/i098/Crewship/issues/199)).
- The iMessage desk now requests Luna 6 for memory compaction with thinking off and the priority service tier, without changing the desk model ([#218](https://github.com/i098/Crewship/issues/218)).
- The harbor's oak, lime, and birch trees have tapered trunks that branch into ragged clumps of leaves, with gaps that show the sky.
  The palms have curved, ringed trunks and drooping fronds of many leaflets, and all trees sway in the scene's wind ([#227](https://github.com/i098/Crewship/issues/227)).
- Skip heavy CI jobs on documentation-only pull requests while required checks still report.
  Keep classification and changelog failures blocking through an existing required check, and keep the quality gate PR-only ([#250](https://github.com/i098/Crewship/issues/250)).
- The installer downloads and verifies a release tarball and its checksum into a versioned directory instead of running `git clone`; rerunning it updates and keeps `.local/host.yml`, and an existing git install moves to a backup beside the new layout ([#255](https://github.com/i098/Crewship/issues/255)).
- The crewboard daemon and CLI now default to `$XDG_RUNTIME_DIR/crewboard.sock` (else `/run/user/<uid>/crewboard.sock`) when `CREWBOARD_SOCKET` is unset, so running agents need no restart. The Firstmate board patch gates use the same default ([#257](https://github.com/i098/Crewship/issues/257)).
- Skip heavy CI jobs for pull requests limited to harbor files, documentation, or both.
  Keep the changelog check and the separate harbor deployment workflow unchanged ([#259](https://github.com/i098/Crewship/issues/259)).

### Removed

- **Breaking:** remove the shared Supabase profile and installer; use [Shared Postgres](../docs/shared-postgres.md), remove `profiles.shared_supabase`, `fleet.supabase_project_id`, `fleet.fixture_archive`, and `fleet.worktree_pools`, and remove existing stacks manually when no longer needed ([#165](https://github.com/i098/Crewship/issues/165)).
- Remove the stale `opus-speed` public skill; the skills installer removes its installed copies on the next apply ([#237](https://github.com/i098/Crewship/issues/237)).

### Fixed

- BlueBubbles relay setup now writes a password and disables public tunnels before the first launch, then checks that the API requires the password ([#117](https://github.com/i098/Crewship/issues/117)).
- The BlueBubbles bridge skips typing and tapbacks and sends replies without a thread when a relay's Private API is off ([#141](https://github.com/i098/Crewship/issues/141)).
- The crewship.si landing page no longer crashes on iPhone Safari: phones and tablets draw the scene one glyph at a time at 2 device pixels per CSS pixel at most ([#143](https://github.com/i098/Crewship/issues/143)).
- Keep main CI runs from being cancelled by newer pushes ([#146](https://github.com/i098/Crewship/issues/146)).
- Harbor map walks now route around every walking obstacle from shared collision bounds, including trees, hedges, the fountain basin, and the house.
  Map walks use the local floor height and continuous ground coverage, including sloped beaches and the dock-to-gangway crossing.
  Map walks reach the mast and bow sign from nearby deck positions instead of reporting arrival at the starting position ([#150](https://github.com/i098/Crewship/issues/150)).
- The harbor keeps its first grid and field of view, waits for fonts, and redraws resizes without blank frames ([#157](https://github.com/i098/Crewship/issues/157)).
- The BlueBubbles bridge reports a refused relay connection as "connection refused" with Bun 1.4.3 and later, which use the `ECONNREFUSED` error code ([#168](https://github.com/i098/Crewship/issues/168)).
- The landing page no longer shows the plain page when a browser add-on adds a failing resource or promise, and large high-DPR windows keep the canvas within browser size limits ([#178](https://github.com/i098/Crewship/issues/178)).
- The iMessage bridge tests publish complete fake messages atomically and wait for queue completion without reading files that can disappear ([#189](https://github.com/i098/Crewship/issues/189)).
- Touch signs use compact link rows with padded tap regions, so the welcome sign hides less of the ship ([#190](https://github.com/i098/Crewship/issues/190)).
- Harbor ASCII signs now seat rectangular frames on the lowest projected support top, covering each post, with compact layouts when space is limited ([#201](https://github.com/i098/Crewship/issues/201)).
- Proactive iMessage sends stay in the owner's latest direct chat, including through transport startup outages, without delivery-confirmation blocking ([#207](https://github.com/i098/Crewship/issues/207)).
- The iMessage desk uses small compaction chunks and retries failures with exponential backoff while keeping source messages intact.
  Each compaction chunk and reduction retains the source message's kind ([#208](https://github.com/i098/Crewship/issues/208)).
- The iMessage routing tests wait for recorded sends before checking results, which removes outbox read races ([#215](https://github.com/i098/Crewship/issues/215)).
- The harbor fountain's water now falls as droplets well inside its upper bowl and basin, breaking up as it falls, with splashes, spreading ripples, and mist where the streams land ([#224](https://github.com/i098/Crewship/issues/224)).
- The crewship.si landing page no longer draws a pale band of dotted rows on the horizon; low, dark hills rise from the sea on part of it instead ([#225](https://github.com/i098/Crewship/issues/225)).
- The iMessage bridge stops its running model children within a few seconds on SIGTERM or SIGINT, with a 10-second systemd stop limit ([#228](https://github.com/i098/Crewship/issues/228)).
- The iMessage bridge disables inherited compaction memory work and saves a shared exponential cooldown across restarts without delaying desk replies ([#235](https://github.com/i098/Crewship/issues/235)).
- The harbor ship now sways gently at its mooring: a much smaller roll and bob, a slower eased period, still scaled by the wind.
  The cabin and gun deck now share the gentle sway, with a small pitch and moving lanterns.
  Reduced motion keeps the ship and both rooms still ([#243](https://github.com/i098/Crewship/issues/243)).

## [0.4.0] - 2026-10-10

### Added

- Default omp rules: `rules/public/` (committed) and `rules/private/` (git-ignored) rule files, installed to omp's global rules folder by the `agents` profile with the skills installer; `skills.private_source` also fills `rules/private/` from the `rules/` folder of that source, a private rule wins over a public one of the same name, and rules added by hand are never touched.
  The browser rules install only when `fleet_browsers` or `fleet_guards` enables the ladder; disabling it removes only manifest-owned copies ([#89](https://github.com/i098/Crewship/issues/89)).
- Opt-in crew board configuration now exports `CREWBOARD_SOCKET` to new shells and Herdr agents ([#119](https://github.com/i098/Crewship/issues/119)).

### Changed

- Renamed the repository-only names that still said factory: `containers/factory.container.yml` is `containers/crewship.container.yml`, `schemas/factory.schema.json` is `schemas/crewship.schema.json` (with its `$id`), the Python project is `crewship`, and the docs say Crewship; host config keys, paths and unit names do not change ([#96](https://github.com/i098/Crewship/issues/96)).
- README: the Features list shows each opt-in feature with an "(opt-in)" tag, and a new collapsed Default config part lists what a fresh host gets; `tests/test_readme.py` checks both against the host config schema, `config/default.yml`, and `config/omp.yml` ([#100](https://github.com/i098/Crewship/issues/100)).
- The README puts documentation links in the Features list and links issue forms from its footer ([#108](https://github.com/i098/Crewship/issues/108)).

### Fixed

- `harbor/`: the island ground has no square patches of bare earth, moss or flowers; the grass mixes its greens blade by blade and the flowers are small dots ([#81](https://github.com/i098/Crewship/issues/81)).
- The npm publish workflow no longer fails when the release PR already set `npm/package.json` to the release version; it checks that the version matches the tag and stops with an error before the publish when they differ ([#122](https://github.com/i098/Crewship/issues/122)).
- Fixed Python test collection by loading the renamed Crewship schema in the README checks ([#129](https://github.com/i098/Crewship/issues/129)).

## [0.3.0] - 2026-10-10

### Added

- Optional `skills.private_source` host setting (a local directory or a git URL, with an optional `skills.private_ref`) that fills `skills/private/` before the skills install; git uses the account's own sign-in, without the setting nothing is fetched, and removing it removes the skills an earlier fill added ([#57](https://github.com/i098/Crewship/issues/57)).
- README: a Built with section that lists each third-party project Crewship installs or builds on, with a link and its license ([#73](https://github.com/i098/Crewship/issues/73)).
- Eleven public skills in `skills/public/` with general working rules: code navigation, engineering standards, git and PR habits, IEEE documentation, operating rules, Opus speed, process safety, progress bars, quality gates, talk style, and tooling conventions; a test fails when a public skill holds a private detail such as a home path, an email or a host address ([#85](https://github.com/i098/Crewship/issues/85)).
- Generic global instructions in `config/AGENTS.md`, installed by the `agents` profile as `~/.claude/CLAUDE.md`, `~/.omp/agent/AGENTS.md` and `~/.codex/AGENTS.md`; a file changed on the host is moved to a timestamped backup first, and an unchanged apply changes nothing ([#86](https://github.com/i098/Crewship/issues/86)).
- Optional crew board (`factory.board`, `./ship.sh dock --board`, or a new-host question): apply builds `crewboard/` with cargo and runs it as the user service `crewboard.service` with a memory limit; without the key, apply stops and removes the service and the binary ([#95](https://github.com/i098/Crewship/issues/95)).

### Changed

- Each pull request adds its changelog entry as its own file, `changelog.d/<issue>.<type>.md`, and no longer edits `CHANGELOG.md`, so pull requests that run at the same time do not conflict; the release step assembles the files into `CHANGELOG.md` with `towncrier build`, and CI fails a pull request without a fragment unless it has the `no changelog` label ([#90](https://github.com/i098/Crewship/issues/90)).
- README: the install part is labeled command blocks, and host sizing is one sentence ([#91](https://github.com/i098/Crewship/issues/91)).
- Deployments link each GHCR image push to the package page and each landing page deploy to https://crewship.si instead of its `workers.dev` address ([#102](https://github.com/i098/Crewship/issues/102)).
- The README tagline, the landing page description, and the npm package description are now "Orchestrate hundreds of agents effortlessly - hardware is the limit." ([#105](https://github.com/i098/Crewship/issues/105)).
- The README now links to CREDITS.md for the full third-party list ([#115](https://github.com/i098/Crewship/issues/115)).

### Fixed

- `npx crewship --help` and `install.sh --help` print the usage and change nothing; a bad option prints the usage and exits with an error ([#94](https://github.com/i098/Crewship/issues/94)).

## [0.2.0] - 2026-10-09

### Added

- README screenshot of a finished host, captured from demo repositories ([#35](https://github.com/i098/Crewship/issues/35)).
- Git conventions and branch rules in `CONTRIBUTING.md`, issue forms, a pull request template, `SUPPORT.md`, and `CODEOWNERS` for `.github/` ([#47](https://github.com/i098/Crewship/issues/47)).
- Sponsor button on the repository page, from `.github/FUNDING.yml`, that opens the i098 GitHub Sponsors profile ([#59](https://github.com/i098/Crewship/issues/59)).
- Optional GitHub board (`factory.github_board`): a user timer mirrors Firstmate work items to issues in a repository you choose, keeps a Project `Status` field in step (queued, in progress, in review, done), and posts new status lines as batched issue comments. The new-host questions ask whether to turn it on; without the key the host makes no GitHub calls for it ([#45](https://github.com/i098/Crewship/issues/45)).
- README: a centered header with a badge row and short links, a Why Crewship list, a collapsed Features list, a Get a machine part with sizing, a Sponsors section, and a star-history chart; `SECURITY.md`, `CODE_OF_CONDUCT.md`, and a 1280x640 social preview image ([#39](https://github.com/i098/Crewship/issues/39)).
- `skills/public/` (committed) and `skills/private/` (git-ignored) skill folders, installed for omp and Claude Code by the `agents` profile; a private skill wins over a public one of the same name, and skills added by hand are never touched ([#56](https://github.com/i098/Crewship/issues/56)).
- Each release publishes the worker container image to the GitHub Container Registry as `ghcr.io/i098/crewship:X.Y.Z` and `:latest`, so the repository page lists it under Packages ([#54](https://github.com/i098/Crewship/issues/54)).
- README sponsor list: a daily `sponsors` workflow writes the GitHub Sponsors of i098 into the Sponsors section and opens one pull request when the list changes; while there are no sponsors, the "be the first" line stays ([#68](https://github.com/i098/Crewship/issues/68)).
- One-command install for a fresh Ubuntu machine: `install.sh` (`curl … | bash`) and the `crewship` npm package (`npx crewship`), published from each release with npm trusted publishing ([#40](https://github.com/i098/Crewship/issues/40)).
- `crewboard/`, a Rust daemon and command line tool for an opt-in, host-local, in-memory message board between agents over a Unix socket; nothing installs or runs it yet ([#71](https://github.com/i098/Crewship/issues/71)).
- `harbor/`: the crewship.si landing page, a first-person ASCII walk around the docked ship that opens a card per feature, deployed to Cloudflare Workers from GitHub Actions and kept out of every host and image ([#49](https://github.com/i098/Crewship/issues/49)).

### Changed

- The license is now FSL-1.1-Apache-2.0 (SPDX `FSL-1.1-ALv2`), not MIT: each version becomes Apache 2.0 two years after its release, and releases up to and including v0.1.0 stay MIT ([#50](https://github.com/i098/Crewship/issues/50)).
- **Breaking:** the fleet guard units are now `crewship-*`, not `flotilla-*`; apply stops and deletes the old units, except that the old shared Supabase unit is deleted without being stopped, so the shared stack keeps running through the rename. The Docker guard is general and runs every hour: it removes stopped containers 24 h after they exit and reports running ones 48 h old (fixed), and it never touches a container with the `crewship.keep` label or a restart policy, volumes or images. It no longer removes second Supabase stacks; `docker-guard-allow.txt` is deleted. Tune the stopped age with `fleet.docker_guard.stopped_hours` ([#43](https://github.com/i098/Crewship/issues/43)).
- **Breaking:** renamed the entry points and scripts to nautical names, and the old names no longer exist: `bootstrap.sh` is `onboard.sh`; `factory` is `ship.sh`, with `init`, `validate`, `plan`, `apply`, `doctor` now `dock`, `inspect`, `chart`, `launch`, `survey`; `scripts/factory.py`, `install_tools.py`, `push-super-env.sh`, `fetch-super-env.sh` are now `ship.py`, `provisions.py`, `stow-secrets.sh`, `fetch-secrets.sh`. Update notes and scripts that use the old commands ([#44](https://github.com/i098/Crewship/issues/44)).
- Renamed the project to Crewship; the repository is now i098/Crewship ([#38](https://github.com/i098/Crewship/issues/38)).
- README screenshot now shows a real Herdr session with Firstmate, with the other project names and agent text changed to generic examples ([#35](https://github.com/i098/Crewship/issues/35)).

### Fixed

- `scripts/stow-secrets.sh` no longer fails with `maximum_secrets_exceeded` once `super.env` has more than 100 variables: it stores the whole file in a few chunks instead of one secret per variable, and it deletes the per-variable secrets the chunks replace. On a full store it deletes just enough of them before creating the chunks, so fetches can fail for a few seconds during that one push ([#58](https://github.com/i098/Crewship/issues/58)).
- The worker image and the compose backing services pull from `mirror.gcr.io`, Google's Docker Hub mirror, so the CI image build no longer fails on Docker Hub's anonymous pull limit (`429 Too Many Requests`); the images are the same official ones ([#63](https://github.com/i098/Crewship/issues/63)).
- The iMessage bridge no longer loses messages when the Photon service is down: every send and tapback, including the desk's and the "firstmate did not get that" reply, goes to a durable outbox that retries transient errors with backoff and keeps the order, failed attachment downloads are retried and their note is filed again with the saved path, an item that can never pass moves to a dead-letter folder instead of blocking the queue, typing errors never fail a send, and an `UNAVAILABLE` reply is logged as one line ([#61](https://github.com/i098/Crewship/issues/61)).
- The iMessage bridge no longer drops the owner's edited texts: each edit becomes a new inbox note, `[edited] <new text> (was: <old text>)`, that wakes Firstmate; when the bridge does not know the old text, the note says so ([#80](https://github.com/i098/Crewship/issues/80)).

## [0.1.0] - 2026-10-09

### Added

- Ansible recipe and `factory` CLI (`init`, `validate`, `plan`, `apply`, `doctor`) that turn a fresh Ubuntu host into an AI-agent coding host: Herdr, Firstmate, the omp agent fleet, fleet guards, Docker, and the Concord and slk chat clients, from latest checksum-verified releases.
- `herdr-patch` command that removes Herdr's opaque background fill over mosh and restores mosh images ([#2](https://github.com/i098/Crewship/pull/2), [#9](https://github.com/i098/Crewship/pull/9)).
- Fleet-browser VNC tier packages ([#7](https://github.com/i098/Crewship/pull/7)).
- Optional data disk for the Docker data root and the npm and pip caches ([#14](https://github.com/i098/Crewship/pull/14)).
- `gws` install and multi-account Google sign-in docs ([#15](https://github.com/i098/Crewship/pull/15)).
- Self-hosted CI pool of just-in-time GitHub Actions runners ([#16](https://github.com/i098/Crewship/pull/16)).
- `dia-debug`: keeps Dia running on a Mac with a prompt-free CDP port ([#18](https://github.com/i098/Crewship/pull/18)).
- Optional iMessage bridge to Firstmate over Photon Spectrum, with a persistent compressed chat memory for the front desk ([#22](https://github.com/i098/Crewship/pull/22), [#26](https://github.com/i098/Crewship/pull/26)).
- sentrux and fallow quality gate for omp agents and CI ([#32](https://github.com/i098/Crewship/pull/32)).

### Changed

- Recipe synced with the running host: chat profile, inotify limit, omp and Herdr settings ([#10](https://github.com/i098/Crewship/pull/10)).
- README shows Concord and slk in the default install ([#21](https://github.com/i098/Crewship/pull/21)).

### Fixed

- `herdr-mosh` is installed from `herdr-patch` and linked into `/usr/local/bin` ([#4](https://github.com/i098/Crewship/pull/4)).
- iMessage front desk waits a 4-second quiet period, sends multi-bubble replies, and keeps the full intake ([#25](https://github.com/i098/Crewship/pull/25), [#28](https://github.com/i098/Crewship/pull/28)).
- Firstmate inbox wake patches apply on top of upstream main ([#30](https://github.com/i098/Crewship/pull/30)).

[Unreleased]: https://github.com/i098/Crewship/compare/v0.4.12...HEAD
[0.4.12]: https://github.com/i098/Crewship/releases/tag/v0.4.12
[0.4.11-rc.1]: https://github.com/i098/Crewship/releases/tag/v0.4.11-rc.1
[0.4.10]: https://github.com/i098/Crewship/releases/tag/v0.4.10
[0.4.9]: https://github.com/i098/Crewship/releases/tag/v0.4.9
[0.4.8]: https://github.com/i098/Crewship/releases/tag/v0.4.8
[0.4.7]: https://github.com/i098/Crewship/releases/tag/v0.4.7
[0.4.6]: https://github.com/i098/Crewship/releases/tag/v0.4.6
[0.4.5]: https://github.com/i098/Crewship/releases/tag/v0.4.5
[0.4.4]: https://github.com/i098/Crewship/releases/tag/v0.4.4
[0.4.3]: https://github.com/i098/Crewship/releases/tag/v0.4.3
[0.4.2]: https://github.com/i098/Crewship/releases/tag/v0.4.2
[0.4.1]: https://github.com/i098/Crewship/releases/tag/v0.4.1
[0.4.0]: https://github.com/i098/Crewship/releases/tag/v0.4.0
[0.3.0]: https://github.com/i098/Crewship/releases/tag/v0.3.0
[0.2.0]: https://github.com/i098/Crewship/releases/tag/v0.2.0
[0.1.0]: https://github.com/i098/Crewship/releases/tag/v0.1.0
