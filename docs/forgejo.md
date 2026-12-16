# Self-hosted Forgejo

`crewship.profiles.forgejo` is off by default.
It runs a Forgejo git server for the target account on the agent host.
It does not move a repository to Forgejo.

## Enable

Set the profile in your host config:

```yaml
crewship:
  profiles:
    forgejo: true
```

Run `./ship.sh chart` to preview, then `./ship.sh launch` to apply.
When you set the profile to `false`, apply stops changes to Forgejo.
The service, its data and its secrets stay on the host.

## What apply installs

- The latest Forgejo release from Codeberg in `~/.local/share/crewship/forgejo/<version>/forgejo`. Apply verifies it against its `.sha256` file and its signature by the Forgejo release key, primary fingerprint `EB114F5E6C0DC2BCDD183550A4B61A2DC5923710`.
- The user units `forgejo.service`, `forgejo-dump.service` and `forgejo-dump.timer`. Forgejo uses SQLite and listens on `127.0.0.1:20250` only.
- The work directory `~/.local/share/forgejo`, with the database and the repositories in `data/`.
- The configuration directory `~/.config/crewship/forgejo`, mode 700. It holds `app.ini`, the generated `secret-key`, `internal-token` and `jwt-secret` files, `admin-password` and, with the `agents` profile, `no-mistakes.env`. Apply writes each secret one time and never prints it.
- An admin account with the name of the target account and a generated password in `admin-password`, mode 600.
- `~/.local/bin/forgejo-github-push` and its post-receive hook. See [GitHub push](#github-push).
- With the `agents` profile, the no-mistakes Forgejo setup. See [no-mistakes](#no-mistakes).

When Tailscale runs with HTTPS certificates, `tailscale serve` publishes Forgejo at `https://<tailnet host>:20250/`.
Without HTTPS certificates, apply does not use `tailscale serve`.
Apply does not change an HTTPS port 20250 that `tailscale serve` gives to a different service; it stops with an error.
Clone URLs, pull request links and the no-mistakes base URL use the root URL that apply sets in `app.ini`:

- When `tailscale serve` publishes Forgejo, apply uses the published URL.
- Otherwise apply keeps a root URL in `app.ini` that is not on `http://127.0.0.1:`, for example the tailnet URL, so a Tailscale outage does not change it.
- Without such a root URL in `app.ini`, apply uses the loopback URL `http://127.0.0.1:<port>/` with the current port.

Apply never uses Funnel, so Forgejo is never on the public internet.

## Admin password recovery

Apply stops when the admin account exists but `admin-password` does not.
To recover, set a new password and save it in that file.
Run these commands as the target account; replace `<version>`:

```sh
cd ~/.config/crewship/forgejo
umask 077
head -c 24 /dev/urandom | base64 > admin-password
~/.local/share/crewship/forgejo/<version>/forgejo --config ~/.config/crewship/forgejo/app.ini \
  --work-path ~/.local/share/forgejo admin user change-password \
  --username "$USER" --password "$(cat admin-password)" --must-change-password=false
```

Then run apply again.

## Backups

`forgejo-dump.timer` runs `forgejo dump` every night at about 03:30.
The dump goes to `<data_dir>/forgejo-dumps` when `crewship.data_dir` is set, else to `~/.local/share/forgejo/dumps`.
Each run writes `forgejo-dump-<time>.tar.zst` and `forgejo-dump-<time>.secrets.tar` beside it, both mode 600.
The dump does not hold the secret files, so a restore needs the secrets tar with the dump.
Put the files from the secrets tar back into `~/.config/crewship/forgejo` with mode 600.
The timer keeps the newest 7 dumps and secrets tars. A failed dump removes nothing and leaves no partial files.
If a dump is stopped while it runs, the next run removes its temporary files.

Before a new Forgejo release first starts, apply runs `forgejo-dump.service` one time with the installed release.
The new release changes the database on its first start, and an older release cannot open the result.
If that dump fails, apply stops and Forgejo keeps the installed release.
`journalctl --user -u forgejo-dump.service` shows the error.

## no-mistakes

Apply installs `forgejo-axi` on every host with the `agents` profile, also without the Forgejo profile.
no-mistakes uses it for Forgejo pull requests and CI.

With the Forgejo profile and the `agents` profile, apply also does these steps:

- It creates the Forgejo token `crewship-no-mistakes` one time, with the scopes `write:repository`, `write:issue`, `read:user` and `read:organization`.
  It writes the token as `FORGEJO_TOKEN` to `~/.config/crewship/forgejo/no-mistakes.env`, mode 600.
- It writes the drop-in `~/.config/systemd/user/no-mistakes-daemon-.service.d/forgejo.conf`.
  The drop-in sets `FORGEJO_BASE_URL` to the Forgejo URL and loads `no-mistakes.env`.

Apply never restarts the no-mistakes daemon, because a restart stops the pipeline runs in progress.
The daemon loads the drop-in only after a restart.
When no pipeline run is active, run `no-mistakes daemon restart`.

Apply creates the token only when `no-mistakes.env` does not exist.
Forgejo refuses a second token with the name `crewship-no-mistakes`, so a removed file alone stops apply at the token task.
To make a new token, do these steps:

1. Sign in to Forgejo as the admin account, with the password in `admin-password`.
2. Delete the token `crewship-no-mistakes` in **Settings** > **Applications**.
3. Remove `~/.config/crewship/forgejo/no-mistakes.env`.
4. Run apply again, then restart the no-mistakes daemon.

## GitHub push

`forgejo-github-push` pushes feature branches from a Forgejo repository to GitHub.
It acts only on a repository that you enable:

```sh
forgejo-github-push enable OWNER/REPO https://github.com/OWNER/REPO.git
forgejo-github-push disable OWNER/REPO
```

After each push to an enabled repository, the hook pushes the branches that the push created or updated.
It pushes every branch except `main`, `master` and the repository's default branch, which it reads from the repository `HEAD`.
It pushes each branch to the same name on GitHub with a lease on the commit that it pushed last for that branch, or on no branch for a new one.
So a rebased or amended branch replaces what the hook pushed before, but a commit that exists only on GitHub is never overwritten.
It never pushes `main`, `master`, the default branch, tags or a deletion, so it never deletes a GitHub branch.
The push runs in a transient user unit and uses the account's git credential helper.
The units of one repository push one at a time.
When GitHub has a commit that the Forgejo branch does not contain, for example from "Update branch", a review suggestion or a web edit, the lease fails and the unit fails.
Until the branch contains that commit, each push of the branch prints a warning and the hook does not push it; `git fetch <GitHub URL> <branch> && git merge FETCH_HEAD` merges it.
When the GitHub branch no longer exists, for example after its PR merged, the hook pushes it again as a new branch.
When the GitHub branch is only behind the Forgejo branch, for example on a branch that existed before `enable`, the hook pushes it again with a lease on the GitHub commit.
The hook keeps its state in the repository's git config, as `crewship-github.<branch>.pushed` and `crewship-github.<branch>.ahead`.
Other push errors get three tries, and a unit that fails all three tries stays as a failed unit.
To find failed pushes, run `systemctl --user list-units --failed 'forgejo-github-push-*'`; `journalctl --user -u <unit>` shows the error.
`systemctl --user reset-failed 'forgejo-github-push-*'` removes them.

Forgejo mirrors are off, in the web UI and in the API.
A push mirror deletes every GitHub branch that it does not push.

## Security

Forgejo runs as `crewship.user`, the account that also runs the agents.
Every agent can read the admin password, the token and the database, so Forgejo is not a security boundary between agents on this host.
It is a working remote that keeps the agents' git traffic off GitHub.

## Turn it off

Set `forgejo: false` and apply.
Apply then stops managing Forgejo: the service, its data, its secrets and the `tailscale serve` entry stay as they are.
To remove Forgejo, stop and disable `forgejo.service` and `forgejo-dump.timer`, delete their unit files, the drop-in and `~/.local/bin/forgejo-github-push`, and run `sudo tailscale serve --https=20250 off`.
Then delete the directories in [What apply installs](#what-apply-installs) after you keep a backup.

## Nix module

On Nix-managed hosts (`nix/system/ci.nix`, `nix/system/ci-system.nix`, `nix/home/ci.nix`), Forgejo runs as a system service under `svc-forgejo` with the systemd sandbox block (`crewship.lockdown.serviceSandbox = true`, default) and data in `/var/lib/forgejo`.

- **Encrypted credentials**: Forgejo's three internal secrets (`SECRET_KEY`, `INTERNAL_TOKEN`, `JWT_SECRET`) are generated once (`forgejo generate secret SECRET_KEY`, `INTERNAL_TOKEN`, `JWT_SECRET`), stored in Secrets, and provisioned encrypted per host into `/etc/credstore.encrypted/forgejo-{secret-key,internal-token,jwt-secret}.cred` via `systemd-creds encrypt --with-key=auto --name=<name> - /etc/credstore.encrypted/forgejo-<name>.cred`.
  `forgejo-check-secrets.service` verifies all three encrypted files exist before Forgejo starts.
  `forgejo-init-admin` and `forgejo-init-no-mistakes-token` create `forgejo-admin-password.cred` and `forgejo-no-mistakes-token.cred` once on first boot.
  Read the generated admin password with `sudo systemd-creds decrypt --name=forgejo-admin-password /etc/credstore.encrypted/forgejo-admin-password.cred -`.
  `no-mistakes` receives the token through the local socket `/run/crewship-forgejo/no-mistakes-token.sock` (mode 0600, owned by `crewship.config.user`), never a plaintext file.
- **Cross-host restore**:
  1. Provision the three internal secrets from Secrets into `/etc/credstore.encrypted/forgejo-{secret-key,internal-token,jwt-secret}.cred` via `systemd-creds encrypt`.
  2. Stop `forgejo.service` and unpack the `forgejo-dump-*.tar.zst` archive into a staging directory.
  3. Restore the SQLite database from `forgejo-db.sql` (or `data/forgejo.db` when present in the dump) into `/var/lib/forgejo/data/forgejo.db`, move `repos/` from the dump into `/var/lib/forgejo/data/forgejo-repositories/`, and copy any `data/` attachments, avatars, and LFS objects into `/var/lib/forgejo/data/`.
  4. Set ownership to `svc-forgejo:svc-forgejo` (`sudo chown -R svc-forgejo:svc-forgejo /var/lib/forgejo`) and start `forgejo.service`.
  5. Delete the restored `crewship-no-mistakes` token row with Python's built-in `sqlite3` module so Forgejo accepts a fresh token, remove the stale encrypted token file, and run `forgejo-init-no-mistakes-token.service` to generate and encrypt the replacement token:
     ```sh
     sudo python3 -c 'import sqlite3; c = sqlite3.connect("/var/lib/forgejo/data/forgejo.db"); c.execute("DELETE FROM access_token WHERE name = ?", ("crewship-no-mistakes",)); c.commit()'
     sudo rm -f /etc/credstore.encrypted/forgejo-no-mistakes-token.cred
     sudo systemctl start forgejo-init-no-mistakes-token.service
     ```
     Reset the admin password through Forgejo's admin API (passing the generated password in the HTTP request body, never on a command line) and encrypt it only after confirming a non-empty password and HTTP 200:
     ```sh
     sudo systemd-run --wait --pipe -p User=svc-forgejo -p Group=svc-forgejo \
       -p LoadCredentialEncrypted=secret-key:/etc/credstore.encrypted/forgejo-secret-key.cred \
       -p LoadCredentialEncrypted=internal-token:/etc/credstore.encrypted/forgejo-internal-token.cred \
       -p LoadCredentialEncrypted=jwt-secret:/etc/credstore.encrypted/forgejo-jwt-secret.cred \
       /bin/sh -c 'export FORGEJO_WORK_DIR=/var/lib/forgejo \
         FORGEJO__security__SECRET_KEY="$(cat "$CREDENTIALS_DIRECTORY/secret-key")" \
         FORGEJO__security__INTERNAL_TOKEN="$(cat "$CREDENTIALS_DIRECTORY/internal-token")" \
         FORGEJO__oauth2__JWT_SECRET="$(cat "$CREDENTIALS_DIRECTORY/jwt-secret")"; \
         forgejo --config /etc/crewship/forgejo/app.ini admin user generate-access-token --raw \
           --username <admin> --token-name restore-tmp --scopes write:admin' \
     | sudo python3 -c '
     ```

import json, secrets, subprocess, sys, urllib.request
tok = sys.stdin.read().strip()
assert tok, "failed to generate temporary admin token"
pw = secrets.token_urlsafe(24)
assert pw, "generated empty password"
body = json.dumps({"login_name": "<admin>", "password": pw, "must_change_password": False}).encode()
req = urllib.request.Request(
"http://127.0.0.1:20250/api/v1/admin/users/<admin>",
data=body,
method="PATCH",
headers={"Authorization": f"token {tok}", "Content-Type": "application/json"},
)
with urllib.request.urlopen(req, timeout=30) as resp:
assert resp.status == 200, f"unexpected status {resp.status}"
subprocess.run(
["systemd-creds", "encrypt", "--with-key=auto", "--name=forgejo-admin-password", "-", "/etc/credstore.encrypted/forgejo-admin-password.cred.new"],
input=pw.encode(), check=True,
)
subprocess.run(["mv", "-f", "/etc/credstore.encrypted/forgejo-admin-password.cred.new", "/etc/credstore.encrypted/forgejo-admin-password.cred"], check=True)
subprocess.run(["chmod", "0600", "/etc/credstore.encrypted/forgejo-admin-password.cred"], check=True)
del_req = urllib.request.Request(
"http://127.0.0.1:20250/api/v1/users/<admin>/tokens/restore-tmp",
method="DELETE",
headers={"Authorization": f"token {tok}"},
)
urllib.request.urlopen(del_req, timeout=30).close()
'
```

- **Options**: `crewship.ci.forgejoPort` (default `20250`), `crewship.ci.forgejoRootUrl` (default loopback URL; set to `https://<tailnet-host>:<port>/` when publishing on the tailnet), `crewship.ci.forgejoDumpKeep` (default `7`), `crewship.ci.forgejoTailscaleServe` (default `false`; opt in to publish via `tailscale serve`), and `crewship.ci.forgejoGithubPushCred` (optional encrypted GitHub token for `forgejo-github-push`).
- **Migrating existing data**: if `~/.local/share/forgejo/data/forgejo.db` exists while `/var/lib/forgejo/data/forgejo.db` is absent, `crewship-forgejo-old-data` (a `system-manager` pre-activation check) refuses the switch so Forgejo never opens an empty database.
  Run these steps before switching again:
  1. Create the `svc-forgejo` system account and encrypted credential directory if the refused switch has not created them yet: `sudo useradd --system --home-dir /var/lib/forgejo --shell /usr/sbin/nologin svc-forgejo` and `sudo install -d -m 0700 /etc/credstore.encrypted`.
  2. Stop and disable the legacy user units: `systemctl --user disable --now forgejo.service forgejo-dump.timer`.
  3. Copy the data tree to `/var/lib/forgejo` with `svc-forgejo` ownership: `sudo cp -a ~/.local/share/forgejo /var/lib/forgejo && sudo chown -R svc-forgejo:svc-forgejo /var/lib/forgejo && sudo chmod 0700 /var/lib/forgejo`.
  4. Encrypt each legacy secret from `~/.config/crewship/forgejo/` into `/etc/credstore.encrypted/` using the exact credential name each service loads:
     - `forgejo-secret-key.cred`: `--name=secret-key`
     - `forgejo-internal-token.cred`: `--name=internal-token`
     - `forgejo-jwt-secret.cred`: `--name=jwt-secret`
     - `forgejo-admin-password.cred`: `--name=forgejo-admin-password`
     - `forgejo-no-mistakes-token.cred`: `--name=forgejo-no-mistakes-token` (the `FORGEJO_TOKEN` value from `no-mistakes.env`)
       Then shred the plaintext copies and run the Nix switch again.
