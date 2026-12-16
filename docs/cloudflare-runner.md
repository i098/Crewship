# Cloudflare container runner

Runs GitHub Actions jobs in [Cloudflare Containers](https://developers.cloudflare.com/containers/): one fresh container for each job, started 2-3 seconds after the job queues.
It is opt-in and off by default. [runner-up](runner-up.md) keeps serving everything else.

## Turn it on

Add a `cloudflare_runner` block to `.local/host.yml`.
`credentials_file` and `repos` are required.

```yaml
crewship:
  cloudflare_runner:
    credentials_file: /home/you/.config/cf-runner/cloudflare.env   # only CLOUDFLARE_API_TOKEN and CLOUDFLARE_ACCOUNT_ID
    repos:
      - { repo: owner/name, label: cf-name }   # workflows use `runs-on: cf-name`
  #   max_instances: 4                       # most containers at one time
  #   poll_seconds: 60
```

`inspect` refuses a label that every runner has (`self-hosted`, `linux`, ...) or that looks GitHub-hosted, and a repository named twice.
`./ship.sh launch` installs the dispatcher and the Worker sources, makes the token between them, deploys the Worker, and starts `cf-runner-dispatch.service`.
A second apply changes nothing.
Deploying needs `node`, `npm`, Docker and `bwrap` (the `bubblewrap` package, which every apply installs) on the host; the first image build is slow on a busy host.

## How it works

1. `cf-runner-dispatch.service` polls each repository for queued jobs whose `runs-on` has its label.
2. For each one it asks GitHub for a just-in-time runner named `cf-<job id>` (the host's `gh` login; the token never leaves the host) and posts only that runner config to the Worker.
3. The Worker starts one container. Its entrypoint runs the runner once; GitHub removes the runner after the job, and the container stops.

If the container does not start, the dispatcher deletes the runner it registered. A job still queued after 15 minutes gets a new runner, up to three tries.
At most `max_instances` jobs run at one time; the Worker's own limit is the same number.

## Deploying and changing it

`cf-runner.py deploy` runs a deploy only when the Worker source or its settings changed, and refuses while a dispatched job is in flight, because a deploy replaces running containers.

`npm ci` installs the Worker's whole dependency tree from the committed [`package-lock.json`](../blueprint/containers/cf-runner/package-lock.json), and refuses a download that does not match its SHA-512 there.
Without that lockfile the deploy stops before it copies or installs anything.
Dependabot proposes newer versions each week.
After you change `package.json` yourself, run `npm install --package-lock-only` in `blueprint/containers/cf-runner` and commit both files.

`npm ci` runs with `--ignore-scripts`, so no install script of a package, or of the Worker's own `package.json`, runs, and `node_modules` holds only the packages that the lockfile names.
`wrangler deploy` and `wrangler secret put` run code from npm packages.
So the deploy runs these two steps and `npm ci` in a [bubblewrap](https://github.com/containers/bubblewrap) sandbox, as [`cf-sandbox`](security.md#test-sandbox) does for tests.
A step sees only these files of the host:

- `/usr`, `/etc` and the system libraries, read-only.
- The `node` program and the npm package, read-only at `/node`.
- The build folder, a copy of the Worker sources next to them, read-write.
- An empty `/tmp`, which is also its `HOME`.

So a step cannot read the home: not `credentials_file`, `~/super.env`, `~/.ssh`, `~/.npmrc` or the dispatch token.
`/run` is not mounted, so a step cannot reach the Docker socket or the user bus.
A step has its own pid space, so it cannot read the files or environment of another process through `/proc`.
The deploy stops before it copies or runs anything when one of these folders, or the Worker sources, holds the home, `credentials_file` or the state folder, for example a `credentials_file` under `/etc` or in the Worker sources.

The Docker socket gives access to every file of the host, so no sandboxed step gets it.
`cf-runner.py` builds the job image itself, pushes it to the account's Cloudflare registry with a push login that lasts 15 minutes, and logs out again.
Wrangler then deploys the pushed image and needs no Docker.

Right before `wrangler deploy`, the deploy compares the build folder with the Worker sources.
When a file, folder or link was added, changed or removed, it names each one and stops, and Wrangler does not run.
The packages in the top `node_modules` are not compared; only `npm ci` writes them.

Each step gets only the variables it needs, never the whole environment of the shell or Ansible run that started the deploy:

- `npm ci` gets `HOME=/tmp`, `TMPDIR=/tmp`, `PATH=/node/bin:/usr/bin:/bin` and the caller's `LANG`.
- The two Wrangler steps get the same, `WRANGLER_SEND_METRICS=false`, and `CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_ACCOUNT_ID`.
  The two Cloudflare values come from `credentials_file`; a value the file does not have comes from the caller's environment.
- The `docker` commands get the caller's `HOME`, `PATH`, `LANG`, `TMPDIR`, `DOCKER_HOST`, `DOCKER_CONTEXT`, `DOCKER_CONFIG`, `DOCKER_CERT_PATH` and `DOCKER_TLS_VERIFY` when they are set.

No other line of `credentials_file` reaches any step.
A step cannot read `~/.npmrc`, so npm uses its default registry.
No step gets a proxy variable, so the host must reach the npm registry and the Cloudflare API directly.
Wrangler cannot read a usage opt-out saved in the home, so the deploy turns its usage data off.
Point `credentials_file` at a file of mode `600` that holds only the two Cloudflare values, not at a shared env file such as `~/super.env`.

- The Worker is always `crewship-cf-runner` on `standard-4` (4 vCPU, 12 GiB, 20 GB disk).
- The deploy runs `wrangler deploy`, then `wrangler secret put DISPATCH_TOKEN`. Until the secret exists, the Worker answers every request with 503.
- A refused deploy (a job in flight) makes the apply fail. Apply again when the jobs end.
- The dispatcher reads its config only when it starts, and an apply never restarts it. After you change `repos` or `poll_seconds`, run `systemctl --user restart cf-runner-dispatch.service`.

## Limits

- The dispatcher reads a run's jobs once. A run with no job for a configured label on that first read is ignored for good, so a labelled job that appears later (a `needs:` stage) waits for a runner that never comes. Put every labelled job in a run that has a labelled job in its first stage, or keep such workflows on runner-up.

- A container has at most 20 GB of disk. A Rust job whose target directory is larger fails with "No space left on device". Keep it on runner-up until Cloudflare raises the limit for the account.
- The disk is ephemeral, so compile caches start cold.
- Cost is what the containers use: about $0.40 an hour for `standard-4`, billed while the container runs.

## Fill a shared cluster

A repository entry may also carry a `kvz` block. Its jobs then run on a shared Kubernetes cluster ([kvz](https://github.com/kvz-platform/kvz)) while the cluster has spare capacity, and on this host otherwise. It is off unless the block is there, and it runs Linux jobs only (the schema accepts only `os: linux`).

```yaml
crewship:
  cloudflare_runner:
    repos:
      - repo: owner/name
        label: kvz-name                  # workflows use `runs-on: [self-hosted, kvz-name]`
        kvz:
          ssh: user@cluster-host         # runs `kvz kubectl`; key auth, no prompt
          node: [node-a, node-b]         # nodes that may take a job, in order
          image: ghcr.io/actions/actions-runner:latest
  #       namespace: crewship-ci         # the one namespace of ours; created when missing
  #       max: 1                         # most jobs in the cluster at one time
  #       cpu: "2"  memory: 4Gi          # request and limit of each job
  #       cpu_pct: 60  mem_pct: 60       # busy above this share of a node requested
  #       path: /opt/homebrew/bin        # put in front of PATH on the cluster host
```

`credentials_file` is needed only while some repository has no `kvz` block.
For each queued job the dispatcher registers one single-use runner, then decides where it starts:

- **Cluster** only when the job is safe and `kvz-idle-check.sh` says `FREE` for a node. The script is read-only. It says `FREE` only when the node is Ready with no pressure condition, no pod of another user is pending, fewer than `max` jobs of ours are active, and the CPU and memory requests on the node are under `cpu_pct` and `mem_pct`.
- **This host** (`docker run --rm`, the same image and command) in every other case: busy, any error reading the cluster, or a failed cluster start. The cluster never starts a job on a guess.

Safety rules in the code:

- A job of a fork pull request, or of a `pull_request_target` or `workflow_run` run, never goes to the cluster. A run with no head repository counts as a fork.
- At most `max` jobs of ours run in the cluster (default 1), counted from the cluster's Job objects.
- The Job and its Secret hold the runner config; the dispatcher deletes both, and the runner, once the Job has finished (the Job also expires 5 minutes after it ends), and at once when a cluster start fails. Nothing else of the cluster is changed: an existing namespace is not edited, and the dispatcher needs no cluster-wide object.
- What the cluster's administrators can see: the job's source checkout, logs and runner config, because they can read any pod. Keep signing keys and deploy tokens out of these jobs.

Roll back: remove the `kvz` block and apply, then restart the dispatcher. Delete what is left with `kvz kubectl delete namespace <namespace>` if you let the dispatcher create it.

## Roll back

Change `runs-on` back to the runner-up label. Removing the block does not stop anything: an apply skips the feature, so the dispatcher keeps running. Stop it with `systemctl --user disable --now cf-runner-dispatch.service`. The Worker stays deployed until you delete it with `wrangler delete`.
