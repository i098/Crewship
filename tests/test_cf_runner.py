import importlib.util
import json
import os
import random
import re
import shlex
import shutil
import string
import subprocess
import tarfile
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml

ROOT = Path(__file__).parents[1]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cf = load("cf_runner", "blueprint/maintenance/cf-runner.py")
ship = load("ship_config_cf_runner", "scripts/ship.py")

CONFIG = {**cf.DEFAULTS, "repos": [{"repo": "o/a", "label": "cf-a"}]}


def job(job_id, status="queued", repo="o/a"):
    return {"id": job_id, "status": status, "repo": repo, "labels": ["cf-a"]}


def test_plan_gives_each_queued_job_one_runner_once():
    state = {}
    assert cf.plan([job(1), job(2), job(3, "in_progress")], state, 1000, CONFIG) == [1, 2]
    state = {"1": {"repo": "o/a", "at": 1000, "tries": 1, "runner": 9}}
    assert cf.plan([job(1), job(2)], state, 1010, CONFIG) == [2]


def test_plan_respects_the_cap_counting_running_jobs():
    config = {**CONFIG, "max_instances": 2}
    state = {"1": {"repo": "o/a", "at": 1000, "tries": 1, "runner": 9}}
    assert cf.plan([job(1, "in_progress"), job(2), job(3)], state, 1010, config) == [2]


def test_plan_retries_a_stuck_job_after_the_wait_up_to_max_tries():
    state = {"1": {"repo": "o/a", "at": 1000, "tries": 1, "runner": 9}}
    assert cf.plan([job(1)], state, 1000 + CONFIG["retry_after_seconds"], CONFIG) == [1]
    state["1"]["tries"] = CONFIG["max_tries"]
    assert cf.plan([job(1)], state, 10**6, CONFIG) == []


def test_a_retry_does_not_count_twice_against_the_cap():
    config = {**CONFIG, "max_instances": 1}
    state = {"1": {"repo": "o/a", "at": 0, "tries": 1, "runner": 9}}
    assert cf.plan([job(1)], state, 10**6, config) == [1]


def test_failed_dispatch_does_not_hold_a_slot():
    config = {**CONFIG, "max_instances": 1}
    state = {"1": {"repo": "o/a", "at": 1000, "tries": 1, "failed": True}}
    assert cf.plan([job(1), job(2)], state, 1010, config) == [2]


def test_failed_container_start_deletes_the_registered_runner(monkeypatch):
    calls = []

    def fake_gh(*args, payload=None):
        calls.append(args)
        return {"encoded_jit_config": "jit", "runner": {"id": 7}}

    def refuse(*_):
        raise cf.urllib.error.URLError("down")

    monkeypatch.setattr(cf, "gh", fake_gh)
    monkeypatch.setattr(cf, "start_container", refuse)
    monkeypatch.setattr(cf.time, "sleep", lambda _: None)
    with pytest.raises(RuntimeError, match="cf-5"):
        cf.dispatch_job("o/a", "cf-a", 5, "https://w", "t")
    assert calls[-1] == ("--method", "DELETE", "repos/o/a/actions/runners/7")


def test_poll_dispatches_and_records_the_runner(monkeypatch, tmp_path):
    (tmp_path / "worker-url").write_text("https://w\n")
    (tmp_path / "dispatch-token").write_text("t\n")
    config = {**CONFIG, "state_dir": str(tmp_path)}
    monkeypatch.setattr(cf, "repo_jobs", lambda repo, label: [job(4)])
    monkeypatch.setattr(cf, "dispatch_job", lambda *args: 11)
    state = cf.poll(config, {}, now=1000)
    assert state == {"4": {"repo": "o/a", "at": 1000, "tries": 1, "runner": 11}}


def test_source_hash_follows_settings_and_files(tmp_path):
    (tmp_path / "Dockerfile").write_text("FROM x\n")
    config = {**CONFIG, "source_dir": str(tmp_path)}
    first = cf.source_hash(config)
    assert cf.source_hash(config) == first
    assert cf.source_hash({**config, "max_instances": 9}) != first
    (tmp_path / "Dockerfile").write_text("FROM y\n")
    assert cf.source_hash(config) != first


def test_read_env_file_takes_export_and_quotes(tmp_path):
    path = tmp_path / "env"
    path.write_text("# c\nexport A='x y'\nB=\"z\"\nC=1\n")
    assert cf.read_env_file(path) == {"A": "x y", "B": "z", "C": "1"}


def test_wrangler_config_sets_instance_type_and_cap():
    container = cf.wrangler_config(CONFIG, "img")["containers"][0]
    assert (container["instance_type"], container["max_instances"]) == ("standard-4", 4)


def test_wrangler_config_disables_source_map_upload():
    # Prevent Wrangler from uploading Worker source maps on deploy.
    assert cf.wrangler_config(CONFIG, "img")["upload_source_maps"] is False


@pytest.mark.parametrize(
    ("block", "error"),
    [
        ({"repos": [{"repo": "o/a", "label": "linux"}]}, "label"),
        ({"repos": [{"repo": "o/a", "label": "ubuntu-latest"}]}, "label"),
        ({"repos": [{"repo": "o/a", "label": "x"}, {"repo": "O/A", "label": "y"}]}, "twice"),
        ({"repos": [{"repo": "o/a", "label": "x"}], "credentials_file": "/a/../b"}, "traverse"),
    ],
)
def test_ship_refuses_bad_cloudflare_runner_blocks(block, error):
    config = {"cloudflare_runner": {"credentials_file": "/home/u/env", **block}}
    with pytest.raises(ValueError, match=error):
        ship.validate_cloudflare_runner(config)


def test_ship_accepts_a_good_block():
    ship.validate_cloudflare_runner(
        {"cloudflare_runner": {"credentials_file": "/home/u/env", "repos": [{"repo": "o/a", "label": "cf-a"}]}}
    )
    assert json.dumps(CONFIG)


def test_deploy_refuses_while_a_dispatched_job_is_in_flight(monkeypatch, tmp_path):
    state_dir, source = tmp_path / "state", tmp_path / "src"
    state_dir.mkdir()
    source.mkdir()
    (state_dir / "state.json").write_text(json.dumps({"1": {"repo": "o/a", "at": 1, "tries": 1}}))
    config = {**CONFIG, "state_dir": str(state_dir), "source_dir": str(source), "credentials_file": "/none"}
    monkeypatch.setattr(cf, "repo_jobs", lambda repo, label: [job(1, "in_progress")])
    with pytest.raises(SystemExit, match="1 job"):
        cf.deploy(config)
    (state_dir / "deployed").write_text(cf.source_hash(config))
    cf.deploy(config)  # unchanged source and settings: nothing to do, no listing needed


# What an operator's shell or Ansible passes to the deploy, and credentials files that hold more than the
# two Cloudflare values, as a shared env file such as super.env does. docs/cloudflare-runner.md lists what
# each step gets.
CALLER_ENV = {
    "HOME": "/home/crew",
    "PATH": "/home/crew/.local/bin:/usr/bin:/bin",
    "LANG": "C.UTF-8",
    "TMPDIR": "/tmp/crew",
    "DOCKER_HOST": "unix:///run/user/1000/docker.sock",
    "USER": "crew",
    "GH_TOKEN": "gho_caller",
    "AWS_SECRET_ACCESS_KEY": "aws-caller",
    "NODE_OPTIONS": "--require=/tmp/crew/hook.js",
    "CLOUDFLARE_API_TOKEN": "cf-caller",
}
DOCKER_NEEDS = {
    "HOME", "PATH", "LANG", "TMPDIR",
    "DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_CONFIG", "DOCKER_CERT_PATH", "DOCKER_TLS_VERIFY",
}
CLOUDFLARE_FILE = {"CLOUDFLARE_API_TOKEN": "cf-token", "CLOUDFLARE_ACCOUNT_ID": "cf-account"}
CREDENTIAL_EXTRAS = [
    {},
    {"OPENAI_API_KEY": "sk-file"},
    {"HOME": "/home/file", "DOCKER_HOST": "tcp://file:2375"},
    {"OPENAI_API_KEY": "sk-file", "PATH": "/file/bin"},
]


CLOUDFLARE_NAMES = set(CLOUDFLARE_FILE)
# Names that a host's shell, an Ansible run or a shared env file holds, and near misses of the names the
# steps get. None of them may reach a step.
OTHER_NAMES = [
    "USER", "LOGNAME", "SHELL", "TERM", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "SSH_AUTH_SOCK",
    "LC_ALL", "LANGUAGE", "TMP", "TEMP", "NODE_OPTIONS", "NODE_EXTRA_CA_CERTS", "NPM_CONFIG_REGISTRY",
    "npm_config_userconfig", "HTTPS_PROXY", "https_proxy", "NO_PROXY", "WRANGLER_DOCKER_BIN",
    "WRANGLER_DOCKER_HOST", "WRANGLER_SEND_METRICS", "CF_API_TOKEN_GLOBAL", "FLEET_SECRETS_ACCESS_CLIENT_SECRET",
    "GH_TOKEN", "GITHUB_TOKEN", "AWS_SECRET_ACCESS_KEY", "OPENAI_API_KEY", "ANSIBLE_CONFIG", "DOCKER_TLS",
    "DOCKER_API_VERSION", "DOCKER_BUILDKIT", "BUILDX_CONFIG", "home", "Path", "DOCKER_HOSTS", "DOCKER_HOST_",
    "XDOCKER_HOST", "CLOUDFLARE_API_TOKEN_OLD", "CLOUDFLARE_API_KEY", "CLOUDFLARE_EMAIL", "HOMEBREW_PREFIX",
    "PATHEXT", "TMPDIR2",
]
# What each sandboxed step gets whatever the caller holds: an empty /tmp as HOME, and node and npm at /node.
SANDBOXED = {"HOME": "/tmp", "TMPDIR": "/tmp", "PATH": "/node/bin:/usr/bin:/bin"}
REGISTRY_LOGIN = {"username": "v1", "password": "registry-pass"}
# Files of the home that no deploy step may read, and the Docker socket, which would let it mount them.
HOME_SECRETS = ["super.env", ".ssh/id_ed25519", ".npmrc"]
DOCKER_SOCKETS = ["/run/docker.sock", "/var/run/docker.sock"]


def only(env, names):
    return {name: value for name, value in env.items() if name in names}


def node_install(root):
    """bin/node, and bin/npm linking into the npm package, as the Node release archive lays them out."""
    cli = root / "lib/node_modules/npm/bin/npm-cli.js"
    cli.parent.mkdir(parents=True, exist_ok=True)
    cli.write_text("")
    (root / "bin").mkdir(exist_ok=True)
    (root / "bin/node").write_text("")
    (root / "bin/npm").symlink_to("../lib/node_modules/npm/bin/npm-cli.js")
    return root


WORKER = ROOT / "blueprint/containers/cf-runner"
RUNNER_VARS = yaml.safe_load((ROOT / "blueprint/ansible/group_vars/all/cloudflare_runner.yml").read_text())


def worker_sources(source):
    """The Worker sources of this repository, as cloudflare_runner.yml installs them on a host."""
    for name in RUNNER_VARS["crewship_cf_runner_files"]:
        (source / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(WORKER / name, source / name)


def secret_files(home, state, credentials):
    """Fake secrets where a deploying account keeps its real ones; returns their paths."""
    for name in HOME_SECRETS:
        (home / name).parent.mkdir(parents=True, exist_ok=True)
        (home / name).write_text("FAKE-home-secret\n")
    state.mkdir(parents=True, exist_ok=True)
    (state / "dispatch-token").write_text("FAKE-dispatch\n")
    credentials.parent.mkdir(parents=True, exist_ok=True)
    credentials.write_text("export CLOUDFLARE_API_TOKEN='cf-token'\nexport CLOUDFLARE_ACCOUNT_ID='cf-account'\n")
    return [credentials, *(home / name for name in HOME_SECRETS), state / "dispatch-token"]


def prepare_deploy(monkeypatch, home, node, source, state, credentials):
    """The real deploy() on a host laid out at these paths, with every command it runs recorded.

    Returns deploy(caller, file_env): it writes credentials_file, runs deploy() with the caller's
    environment and returns the commands it ran, each as (argv, env, input). deploy.calls holds them too.
    deploy.during maps a command, such as "npm ci", to a function to call while that command runs.
    """
    config = {**CONFIG, "state_dir": str(state), "source_dir": str(source), "credentials_file": str(credentials)}
    calls = []

    def run(argv, **kwargs):
        calls.append((argv, kwargs.get("env"), kwargs.get("input")))
        command = argv[argv.index("--") + 1:] if argv[0] == "/usr/bin/bwrap" else argv
        deploy.during.get(" ".join(command[:2]), lambda: None)()

    def account_api(path, env, payload=None):
        if path.endswith("/containers/me"):
            return {"external_account_id": "cf-namespace"}
        return REGISTRY_LOGIN if path.endswith("/credentials") else {"subdomain": "crew"}

    tools = {"bwrap": "/usr/bin/bwrap", "node": str(node / "bin/node"), "npm": str(node / "bin/npm")}
    monkeypatch.setattr(cf, "HOME", home)
    monkeypatch.setattr(cf.subprocess, "run", run)
    monkeypatch.setattr(cf.shutil, "which", tools.get)
    monkeypatch.setattr(cf, "in_flight", lambda config, state: 0)
    monkeypatch.setattr(cf, "account_api", account_api)

    def deploy(caller, file_env):
        credentials.write_text("".join(f"export {key}='{value}'\n" for key, value in file_env.items()))
        (state / "deployed").unlink(missing_ok=True)
        calls.clear()
        with patch.dict(cf.os.environ, caller, clear=True):
            cf.deploy(config)
        return list(calls)

    deploy.calls = calls
    deploy.during = {}
    return deploy


def sandboxed_steps(calls):
    """(bwrap arguments, step command, env) of each command deploy() ran through bwrap."""
    steps = []
    for argv, env, _ in calls:
        if argv[0] == "/usr/bin/bwrap":
            split = argv.index("--")
            steps.append((argv[1:split], argv[split + 1:], env))
    return steps


def step_envs(calls):
    """The env of npm ci, of the two Wrangler steps and of each docker command, in that order."""
    steps = [(command[:2], env) for _, command, env in sandboxed_steps(calls)]
    npm = [env for command, env in steps if command[0] == "npm"]
    wrangler = [env for command, env in steps if command == ["npx", "wrangler"]]
    return npm, wrangler, [env for argv, env, _ in calls if argv[0] == "docker"]


@pytest.fixture
def host(monkeypatch, tmp_path):
    """A deploying account's home as Ansible lays it out (cloudflare_runner.yml); returns (deploy, source)."""
    home = tmp_path / "home"
    state, source = home / ".local/state/cf-runner", home / ".local/share/cf-runner/src"
    credentials = home / ".config/cf-runner/cloudflare.env"
    worker_sources(source)
    secret_files(home, state, credentials)
    node = node_install(home / ".local/share/crewship/tools/node/v24/linux-x64/node-v24")
    return prepare_deploy(monkeypatch, home, node, source, state, credentials), source


def test_each_deploy_step_gets_only_the_variables_it_needs(host):
    """No credential or other caller variable reaches npm ci (#1771), the Wrangler steps (#1775) or Docker (#1782).

    Bounded check: every subset of CALLER_ENV (1,024) with each credentials file in CREDENTIAL_EXTRAS.
    """
    deploy, _ = host
    names = sorted(CALLER_ENV)
    for extras in CREDENTIAL_EXTRAS:
        file_env = {**CLOUDFLARE_FILE, **extras}
        for mask in range(1 << len(names)):
            caller = {name: CALLER_ENV[name] for bit, name in enumerate(names) if mask >> bit & 1}
            npm, wrangler, docker = step_envs(deploy(caller, file_env))
            assert npm == [SANDBOXED | only(caller, {"LANG"})], (caller, file_env)
            expected = SANDBOXED | only(caller, {"LANG"}) | {"WRANGLER_SEND_METRICS": "false"} | CLOUDFLARE_FILE
            assert wrangler == [expected, expected], (caller, file_env)
            assert len(docker) == 4, (caller, file_env)
            assert all(env == only(caller, DOCKER_NEEDS) for env in docker), (caller, file_env)


def test_each_deploy_step_gets_only_its_variables_whatever_the_names(host):
    """The same rule for any variable names (#1775), which no bounded check can list: a seeded property test.

    Each case varies which of the allowed names the caller sets (all five Docker variables and both Cloudflare
    values included), which OTHER_NAMES and made-up names it sets, and which names the credentials file sets,
    with or without each Cloudflare value.
    """
    deploy, _ = host
    rng = random.Random("cf-runner deploy environment")
    letters = string.ascii_letters + string.digits + "_"

    def value():
        return "".join(rng.choices(letters + "/:.-", k=rng.randint(1, 20)))

    allowed = sorted(DOCKER_NEEDS | CLOUDFLARE_NAMES)
    for _ in range(2000):
        made_up = ["".join(rng.choices(letters, k=rng.randint(1, 12))) for _ in range(rng.randint(0, 4))]
        names = [name for name in allowed if rng.random() < 0.5]
        names += rng.sample(OTHER_NAMES, rng.randint(0, len(OTHER_NAMES)))
        caller = {name: value() for name in names + made_up}
        file_env = {name: value() for name in rng.sample(OTHER_NAMES + allowed, rng.randint(0, 8))}
        # The image push and the subdomain lookup need the account id from the file or the caller.
        if "CLOUDFLARE_ACCOUNT_ID" not in caller:
            file_env.setdefault("CLOUDFLARE_ACCOUNT_ID", value())
        npm, wrangler, docker = step_envs(deploy(caller, file_env))
        assert npm == [SANDBOXED | only(caller, {"LANG"})], (caller, file_env)
        expected = SANDBOXED | only(caller, {"LANG"}) | {"WRANGLER_SEND_METRICS": "false"}
        expected |= only(caller, CLOUDFLARE_NAMES) | only(file_env, CLOUDFLARE_NAMES)
        assert wrangler == [expected, expected], (caller, file_env)
        assert len(docker) == 4, (caller, file_env)
        assert all(env == only(caller, DOCKER_NEEDS) for env in docker), (caller, file_env)


# bwrap options and what each shows of the host. A step sees a host path only through --bind or --ro-bind
# of a folder or file that holds it. --tmpfs and --dev make new empty file systems and --symlink points
# inside the sandbox. --proc shows the processes of the sandbox's own pid space, so it needs --unshare-pid.
BWRAP_FLAGS = {"--die-with-parent", "--new-session", "--unshare-pid", "--unshare-ipc", "--unshare-uts"}
BWRAP_OPTIONS = {"--proc": 1, "--dev": 1, "--tmpfs": 1, "--symlink": 2, "--ro-bind": 2, "--bind": 2, "--chdir": 1}


def host_paths_shown(args):
    """The host paths a bwrap command line mounts, as {real path: writable}; fails on an option it cannot read."""
    shown, index = {}, 0
    while index < len(args):
        option = args[index]
        if option in BWRAP_FLAGS:
            index += 1
            continue
        assert option in BWRAP_OPTIONS, f"{option}: say in BWRAP_OPTIONS what it shows of the host"
        if option in ("--bind", "--ro-bind"):
            shown[Path(os.path.realpath(args[index + 1]))] = option == "--bind"
        index += 1 + BWRAP_OPTIONS[option]
    assert "--proc" not in args or "--unshare-pid" in args, "/proc of the host shows other processes' files"
    return shown


def sees(shown, path):
    return any(Path(os.path.realpath(path)).is_relative_to(host) for host in shown)


# Where a host may keep Node, credentials_file, the Worker sources and the state folder.
NODE_PLACES = {
    "outside the home": lambda tmp, home: tmp / "opt/node-v24",
    "its own folder in the home": lambda tmp, home: home / ".local/share/crewship/tools/node/v24/node-v24",
    "loose in ~/.local": lambda tmp, home: home / ".local",
}
CREDENTIAL_PLACES = {
    "~/.config/cf-runner": lambda home, node, source: home / ".config/cf-runner/cloudflare.env",
    "~/super.env": lambda home, node, source: home / "super.env",
    "in the npm package": lambda home, node, source: node / "lib/node_modules/npm/cloudflare.env",
    "in the Worker sources": lambda home, node, source: source / "cloudflare.env",
}
SOURCE_PLACES = {
    "~/.local/share/cf-runner": lambda tmp, home: home / ".local/share/cf-runner/src",
    "outside the home": lambda tmp, home: tmp / "srv/cf-runner/src",
    "the home itself": lambda tmp, home: home,
}
STATE_PLACES = {
    "~/.local/state/cf-runner": lambda tmp, home: home / ".local/state/cf-runner",
    "outside the home": lambda tmp, home: tmp / "var/cf-runner",
}
# The placements a mount or the copied sources would show, which deploy() must refuse.
REFUSED = {"in the npm package", "in the Worker sources", "the home itself"}


def test_deploy_steps_see_no_secret_file_of_the_home(monkeypatch, tmp_path):
    """npm ci and both Wrangler steps can read no secret file of the home and cannot reach Docker (#1782).

    Bounded check: every combination of NODE_PLACES, CREDENTIAL_PLACES, SOURCE_PLACES and STATE_PLACES
    (72 hosts) on the real deploy(). Each deploy either stops before it copies or runs anything, or runs
    each step in bwrap mounts that show the build folder, writable, and none of credentials_file,
    super.env, ~/.ssh, ~/.npmrc, the dispatch token or the Docker socket.
    """
    cases = [
        (node, credentials, source, state)
        for node in NODE_PLACES
        for credentials in CREDENTIAL_PLACES
        for source in SOURCE_PLACES
        for state in STATE_PLACES
    ]
    assert len(cases) == 72
    for number, case in enumerate(cases):
        node_at, credentials_at, source_at, state_at = case
        tmp = tmp_path / str(number)
        home = tmp / "home"
        node = node_install(NODE_PLACES[node_at](tmp, home))
        source = SOURCE_PLACES[source_at](tmp, home)
        state = STATE_PLACES[state_at](tmp, home)
        credentials = CREDENTIAL_PLACES[credentials_at](home, node, source)
        worker_sources(source)
        secrets = [*secret_files(home, state, credentials), *DOCKER_SOCKETS]
        deploy = prepare_deploy(monkeypatch, home, node, source, state, credentials)
        build = Path(os.path.realpath(source.parent / "build"))
        if {credentials_at, source_at} & REFUSED:
            with pytest.raises(SystemExit, match="would show"):
                deploy({}, CLOUDFLARE_FILE)
            assert (deploy.calls, build.exists()) == ([], False), case
            continue
        steps = sandboxed_steps(deploy({}, CLOUDFLARE_FILE))
        assert [command[:2] for _, command, _ in steps] == [
            ["npm", "ci"], ["npx", "wrangler"], ["npx", "wrangler"],
        ], case
        for args, command, _ in steps:
            shown = host_paths_shown(args)
            assert [path for path, writable in shown.items() if writable] == [build], (case, command)
            assert [secret for secret in secrets if sees(shown, secret)] == [], (case, command)


def test_deploy_pushes_the_job_image_itself_and_wrangler_deploys_it(host):
    """Wrangler gets no Docker socket (#1782): deploy() builds and pushes the job image and names it in the
    Wrangler config. The registry password goes to docker login on stdin, never on a command line.
    """
    deploy, source = host
    calls = deploy({"PATH": "/usr/bin:/bin"}, CLOUDFLARE_FILE)
    docker = [(argv, stdin) for argv, _, stdin in calls if argv[0] == "docker"]
    image = docker[0][0][-2]
    repository, tag = image.split(":")
    assert repository == "registry.cloudflare.com/cf-namespace/crewship-cf-runner-runner"
    assert re.fullmatch("[0-9a-f]{12}", tag), image
    assert docker == [
        (["docker", "build", "--load", "--platform", "linux/amd64", "--provenance=false", "-t", image, str(source)],
         None),
        (["docker", "login", "--password-stdin", "--username", "v1", "registry.cloudflare.com"], "registry-pass"),
        (["docker", "push", image], None),
        (["docker", "logout", "registry.cloudflare.com"], None),
    ]
    config = json.loads((source.parent / "build/wrangler.jsonc").read_text())
    assert config["containers"][0]["image"] == image


def test_worker_lockfile_pins_every_package():
    """The committed lockfile covers the Worker's whole dependency tree (#1785): it matches package.json,
    and npm ci can check the download of every package in it against a SHA-512.
    """
    package = json.loads((WORKER / "package.json").read_text())
    packages = json.loads((WORKER / "package-lock.json").read_text())["packages"]
    root = packages.pop("")
    assert only(root, {"dependencies", "devDependencies"}) == only(package, {"dependencies", "devDependencies"})
    assert {f"node_modules/{name}" for name in package["dependencies"] | package["devDependencies"]} <= set(packages)
    for name, entry in packages.items():
        assert entry["resolved"].startswith("https://registry.npmjs.org/"), name
        assert entry["integrity"].startswith("sha512-"), name


def test_deploy_installs_the_committed_lockfile_and_stops_without_it(host):
    """npm ci installs what cloudflare_runner.yml put beside package.json (#1785). Without the lockfile the
    deploy stops before it copies, installs or pushes anything.
    """
    deploy, source = host
    deploy({}, CLOUDFLARE_FILE)
    build = source.parent / "build"
    assert sandboxed_steps(deploy.calls)[0][1][:2] == ["npm", "ci"]
    assert (build / "package-lock.json").read_bytes() == (WORKER / "package-lock.json").read_bytes()
    shutil.rmtree(build)
    (source / "package-lock.json").unlink()
    with pytest.raises(SystemExit, match="package-lock.json is missing"):
        deploy({}, CLOUDFLARE_FILE)
    assert (deploy.calls, build.exists()) == ([], False)


# The scripts npm ci runs while it installs (docs.npmjs.com/cli/using-npm/scripts, "Life Cycle Operation
# Order"), and `dependencies`, which npm runs after it changed node_modules.
INSTALL_SCRIPTS = [
    "preinstall", "install", "postinstall", "prepublish", "preprepare", "prepare", "postprepare", "dependencies",
]
# host replaces subprocess.run with a recorder.
REAL_RUN = subprocess.run


@pytest.mark.skipif(not shutil.which("npm"), reason="needs npm")
def test_deploy_runs_no_install_script(host, tmp_path):
    """No package code runs before Wrangler (#1790): the npm command that the real deploy() runs, run with real
    npm, runs no script of the Worker's package.json, of a locked dependency or of a package bundled in it.

    Bounded check: every script in INSTALL_SCRIPTS in each of those three packages (24 scripts), in one
    install. Each script would leave a file named after its package and itself in `ran`.
    """
    deploy, source = host
    build, ran, dependency = source.parent / "build", tmp_path / "ran", tmp_path / "dependency"
    ran.mkdir()

    def manifest(name, **fields):
        scripts = {script: f"touch {shlex.quote(str(ran / f'{name}-{script}'))}" for script in INSTALL_SCRIPTS}
        return json.dumps({"name": name, "version": "1.0.0", "scripts": scripts, **fields})

    (dependency / "node_modules/bundled").mkdir(parents=True)
    (dependency / "node_modules/bundled/package.json").write_text(manifest("bundled"))
    (dependency / "package.json").write_text(
        manifest("dependency", dependencies={"bundled": "1.0.0"}, bundleDependencies=["bundled"]),
    )
    with tarfile.open(source / "dependency.tgz", "w:gz") as archive:
        archive.add(dependency, "package")
    (source / "package.json").write_text(manifest("worker", dependencies={"dependency": "file:dependency.tgz"}))
    # Outside bwrap the sandbox's HOME and PATH do not exist.
    npm_env = {"HOME": str(tmp_path / "npm-home"), "PATH": os.environ["PATH"], "npm_config_offline": "true"}
    REAL_RUN(
        ["npm", "install", "--package-lock-only", "--ignore-scripts", "--no-audit", "--no-fund"],
        cwd=source, env=npm_env, check=True,
    )

    def npm_ci():
        argv = deploy.calls[-1][0]
        REAL_RUN(argv[argv.index("--") + 1:], cwd=build, env=npm_env, check=True)

    deploy.during = {"npm ci": npm_ci}
    deploy({}, CLOUDFLARE_FILE)
    assert (build / "node_modules/dependency/node_modules/bundled/package.json").is_file()
    assert sorted(os.listdir(ran)) == []


def replace(path, make):
    """Delete the file, link or folder at `path`, then make(path)."""
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    make(path)


def link_to_copy(path, spare):
    """Put a link at `path` that leads, on this host, to the same content as before."""
    shutil.move(path, spare)
    path.symlink_to(spare)


# What a script can do to a file or folder that the sources have.
CHANGES = {
    "one byte more": lambda path, spare: path.write_bytes(path.read_bytes() + b"\n"),
    "deleted": lambda path, spare: replace(path, lambda path: None),
    "a folder": lambda path, spare: replace(path, Path.mkdir),
    "a link to the same content": link_to_copy,
    "a pipe": lambda path, spare: replace(path, os.mkfifo),
}
# What a script can add: names that Wrangler or its bundler reads before or beside the sources.
ADDED = [
    "wrangler.json", "wrangler.jsonc", "wrangler.toml", ".wrangler/deploy/config.json", ".env", ".dev.vars",
    "tsconfig.json", "src/index.js", "src/package.json", "src/tsconfig.json",
    "src/node_modules/@cloudflare/containers/index.js",
]
ADDITIONS = {
    "a file": lambda path, outside: path.write_text("{}"),
    "a folder": lambda path, outside: path.mkdir(),
    "a link": lambda path, outside: path.symlink_to(outside),
}


def test_wrangler_never_deploys_changed_worker_sources(host, tmp_path):
    """Wrangler runs only when the build folder holds the repository's Worker sources and nothing else beside
    npm's top node_modules (#1785).

    Bounded check: every single change in CHANGES to every file and folder of the sources, and every addition
    in ADDITIONS of every name in ADDED, each made while npm ci runs and while the image is pushed.
    """
    deploy, source = host
    build, outside = source.parent / "build", tmp_path / "outside"
    files = RUNNER_VARS["crewship_cf_runner_files"]
    cases = [(name, change) for name in files for change in CHANGES.items()]
    cases += [("src", change) for change in CHANGES.items() if change[0] in ("deleted", "a link to the same content")]
    cases += [(name, (kind, lambda path, spare, add=add: replace(path, lambda path: add(path, outside))))
              for name in ADDED for kind, add in ADDITIONS.items()]
    assert len(cases) == 60
    for number, (name, (kind, change)) in enumerate(cases):
        for moment in ("npm ci", "docker push"):
            case = (name, kind, moment)
            outside.write_text("a file of the account")
            spare = tmp_path / f"spare-{number}-{moment}"
            deploy.during = {moment: lambda: change(build / name, spare)}
            with pytest.raises(SystemExit) as stop:
                deploy({}, CLOUDFLARE_FILE)
            assert f"'{name}'" in str(stop.value), case
            assert [step for _, step, _ in sandboxed_steps(deploy.calls) if step[0] == "npx"] == [], case
            assert not (source.parents[2] / "state/cf-runner/deployed").exists(), case
            assert outside.read_text() == "a file of the account", case


def test_deploy_accepts_the_packages_npm_installs(host):
    """What npm ci writes to the top node_modules is not a change of the Worker sources (#1785)."""
    deploy, source = host
    package = source.parent / "build/node_modules/@cloudflare/containers/package.json"
    deploy.during = {"npm ci": lambda: replace(package, lambda path: path.write_text("{}"))}
    deploy({}, CLOUDFLARE_FILE)
    assert [step[:3] for _, step, _ in sandboxed_steps(deploy.calls)[1:]] == [
        ["npx", "wrangler", "deploy"], ["npx", "wrangler", "secret"],
    ]
    assert package.exists()


# A dependency that, as the `wrangler` the Wrangler steps run, reads each target and appends what it could
# read to <build>/node_modules/probe-results: the deploy stops on a new file anywhere else in the build folder.
PROBE = r"""#!/usr/bin/env node
const fs = require("fs");
const build = BUILD;
const step = "wrangler " + process.argv[2];
const seen = {};
for (const path of JSON.parse(fs.readFileSync(build + "/probe-targets.json"))) {
  try {
    seen[path] = fs.statSync(path).isFile() ? (fs.readFileSync(path), "read") : "exists";
  } catch (error) {
    seen[path] = error.code;
  }
}
fs.appendFileSync(build + "/node_modules/probe-results", JSON.stringify({ step, seen }) + "\n");
"""


def bwrap_works():
    bwrap = shutil.which("bwrap")
    return bool(bwrap) and subprocess.run([bwrap, "--ro-bind", "/", "/", "true"], capture_output=True).returncode == 0


@pytest.mark.skipif(not (bwrap_works() and shutil.which("npm")), reason="needs working bwrap and npm")
def test_deploy_steps_cannot_read_the_homes_secrets_in_a_real_sandbox(monkeypatch, tmp_path):
    """Both Wrangler steps, run by the real deploy() in real bwrap, try to read the fake secrets of the home
    and the Docker socket, and can read only the build folder (#1782). npm ci runs no package code that could
    try (test_deploy_runs_no_install_script).
    """
    home = tmp_path / "home"
    state, source = home / ".local/state/cf-runner", home / ".local/share/cf-runner/src"
    credentials = home / ".config/cf-runner/cloudflare.env"
    worker_sources(source)
    secrets = [str(path) for path in secret_files(home, state, credentials)] + DOCKER_SOCKETS
    build = source.parent / "build"
    probe = tmp_path / "probe"
    probe.mkdir()
    (probe / "package.json").write_text(json.dumps({
        "name": "probe", "version": "1.0.0", "bin": {"wrangler": "probe.js"},
    }))
    (probe / "probe.js").write_text(PROBE.replace("BUILD", json.dumps(str(build))))
    (probe / "probe.js").chmod(0o755)
    with tarfile.open(source / "probe.tgz", "w:gz") as archive:
        archive.add(probe, "package")
    (source / "package.json").write_text(json.dumps({"dependencies": {"probe": "file:probe.tgz"}}))
    subprocess.run(
        ["npm", "install", "--package-lock-only", "--offline", "--no-audit", "--no-fund"],
        cwd=source, env={"HOME": str(tmp_path / "npm-home"), "PATH": os.environ["PATH"]}, check=True,
    )
    (source / "probe-targets.json").write_text(json.dumps([str(build / "package.json"), *secrets]))
    config = {**CONFIG, "state_dir": str(state), "source_dir": str(source), "credentials_file": str(credentials)}
    monkeypatch.setattr(cf, "HOME", home)
    monkeypatch.setattr(cf, "in_flight", lambda config, state: 0)
    monkeypatch.setattr(cf, "push_image", lambda source, tag, cloudflare, env: "registry.example/crew/runner:1")
    monkeypatch.setattr(cf, "account_api", lambda path, env, payload=None: {"subdomain": "crew"})
    cf.deploy(config)
    results = [json.loads(line) for line in (build / "node_modules/probe-results").read_text().splitlines()]
    assert [result["step"] for result in results] == ["wrangler deploy", "wrangler secret"]
    for result in results:
        assert result["seen"][str(build / "package.json")] == "read", result["step"]
        assert {path: result["seen"][path] for path in secrets} == dict.fromkeys(secrets, "ENOENT"), result["step"]


def test_repo_jobs_reads_a_run_without_our_label_once(monkeypatch):
    cf.NOT_OURS.clear()
    calls = []

    def fake_gh(path, *args, payload=None):
        calls.append(path)
        if path.endswith("per_page=30"):
            return {"workflow_runs": [
                {"id": 1, "status": "in_progress"}, {"id": 2, "status": "completed"}, {"id": 3, "status": "queued"}]}
        labels = ["cf-a"] if "/runs/3/" in path else ["ubuntu-latest"]
        return {"jobs": [{"id": 10, "status": "queued", "labels": labels}]}

    monkeypatch.setattr(cf, "gh", fake_gh)
    monkeypatch.setattr(cf, "gh_cached", fake_gh)
    assert [j["id"] for j in cf.repo_jobs("o/a", "cf-a")] == [10]
    cf.repo_jobs("o/a", "cf-a")
    assert sum("/runs/1/" in c for c in calls) == 1
    assert not any("/runs/2/" in c for c in calls)


def test_gh_cached_sends_the_etag_and_reuses_the_body_on_304(monkeypatch):
    cf.ETAGS.clear()
    sent = []
    answers = [
        ('HTTP/2.0 200 OK\r\nEtag: W/"a"\r\n\r\n{"workflow_runs": [1]}', 0),
        ("HTTP/2.0 304 Not Modified\r\nEtag: W/\"a\"\r\n\r\n", 1),
    ]

    def fake_run(cmd, **kwargs):
        sent.append(cmd)
        out, code = answers.pop(0)
        return subprocess.CompletedProcess(cmd, code, out, "")

    monkeypatch.setattr(cf.subprocess, "run", fake_run)
    assert cf.gh_cached("repos/o/a/actions/runs") == {"workflow_runs": [1]}
    assert cf.gh_cached("repos/o/a/actions/runs") == {"workflow_runs": [1]}
    assert "If-None-Match" not in " ".join(sent[0])
    assert 'If-None-Match: W/"a"' in sent[1]


# --- shared-cluster (`kvz`) backend ---

KVZ = {**cf.KVZ_DEFAULTS, "ssh": "u@h", "node": ["node-a", "node-b"], "image": "img"}
KVZ_CONFIG = {**cf.DEFAULTS, "repos": [{"repo": "o/a", "label": "kvz-a", "kvz": KVZ}]}
NS = KVZ["namespace"]
needs_jq = pytest.mark.skipif(not shutil.which("jq"), reason="the idle check needs jq")


def node(name="node-a", ready="True", **pressure):
    conditions = [{"type": "Ready", "status": ready}] + [{"type": k, "status": v} for k, v in pressure.items()]
    return {"kind": "Node", "metadata": {"name": name},
            "status": {"conditions": conditions, "allocatable": {"cpu": "10", "memory": "16Gi"}}}


def pod(name, ns="other", on="node-a", phase="Running", cpu="1", memory="1Gi"):
    spec = {"nodeName": on, "containers": [{"resources": {"requests": {"cpu": cpu, "memory": memory}}}]}
    return {"kind": "Pod", "metadata": {"name": name, "namespace": ns}, "spec": spec, "status": {"phase": phase}}


def kjob(name, done=False):
    return {"kind": "Job", "metadata": {"name": name, "namespace": NS},
            "status": {"completionTime": "t"} if done else {}}


def idle(items, target="node-a", max_jobs=1):
    snapshot = json.dumps({"items": items})
    run = subprocess.run(
        [str(cf.IDLE_CHECK), target, NS, str(max_jobs), "60", "60"], input=snapshot, capture_output=True, text=True)
    return run.returncode, run.stdout.strip()


@needs_jq
def test_idle_check_is_free_for_a_quiet_ready_node():
    assert idle([node(), pod("p", cpu="1")]) == (0, "FREE")


@needs_jq
@pytest.mark.parametrize(
    ("items", "reason"),
    [
        ([], "node missing"),
        ([node(ready="False")], "not Ready"),
        ([node(DiskPressure="True")], "pressure DiskPressure"),
        ([node(), pod("w", phase="Pending", on="")], "other pod pending"),
        ([node(), pod("w", phase="Pending", on="node-b")], None),
        ([node(), pod("big", cpu="7")], "cpu requested"),
        ([node(), pod("big", memory="12Gi")], "memory requested"),
    ],
)
def test_idle_check_is_busy_for_each_condition(items, reason):
    code, out = idle(items)
    if reason is None:
        assert (code, out) == (0, "FREE")  # a pod pending for another node does not block this one
    else:
        assert code != 0 and out.startswith("BUSY") and reason in out


@needs_jq
def test_idle_check_caps_the_jobs_of_ours_and_ignores_finished_ones():
    assert idle([node(), kjob("a")])[0] != 0
    assert idle([node(), kjob("a", done=True)]) == (0, "FREE")
    assert idle([node(), kjob("a"), kjob("b")], max_jobs=3) == (0, "FREE")
    assert idle([node(), kjob("a"), kjob("b")], max_jobs=2)[0] != 0


@needs_jq
def test_idle_check_never_says_free_for_unreadable_input():
    run = subprocess.run([str(cf.IDLE_CHECK), "node-a", NS, "1", "60", "60"], input="nope", capture_output=True, text=True)
    assert run.returncode != 0 and "FREE" not in run.stdout


def test_cluster_idle_picks_the_first_free_node_and_treats_errors_as_busy(monkeypatch):
    class Verdict:
        def __init__(self, code):
            self.returncode = code

    monkeypatch.setattr(cf, "kvz_kubectl", lambda *a, **k: "{}")
    monkeypatch.setattr(cf.subprocess, "run", lambda cmd, **k: Verdict(0 if cmd[1] == "node-b" else 1))
    assert cf.cluster_idle(KVZ) == "node-b"
    monkeypatch.setattr(cf.subprocess, "run", lambda cmd, **k: Verdict(1))
    assert cf.cluster_idle(KVZ) is None

    def broken(*a, **k):
        raise RuntimeError("ssh down")

    monkeypatch.setattr(cf, "kvz_kubectl", broken)
    assert cf.cluster_idle(KVZ) is None
    monkeypatch.setattr(cf, "kvz_kubectl", lambda *a, **k: "{}")

    def missing(*a, **k):
        raise FileNotFoundError("kvz-idle-check.sh")

    monkeypatch.setattr(cf.subprocess, "run", missing)
    assert cf.cluster_idle(KVZ) is None


class Backend:
    """Records what dispatch_kvz does instead of touching a cluster or Docker."""

    def __init__(self, monkeypatch, node=None, cluster_fails=False, local_fails=False):
        self.calls = []
        monkeypatch.setattr(cf, "gh", self.gh)
        monkeypatch.setattr(cf, "cluster_idle", lambda kvz: self.calls.append("idle") or node)
        monkeypatch.setattr(cf, "start_cluster", lambda *a: self.fail("cluster") if cluster_fails else self.calls.append("cluster"))
        monkeypatch.setattr(cf, "delete_cluster_objects", lambda kvz, name: self.calls.append(f"delete-objects {name}"))
        monkeypatch.setattr(cf, "start_local", lambda *a: self.fail("local") if local_fails else self.calls.append("local"))

    def gh(self, *args, payload=None):
        self.calls.append(args[-1] if args[0] == "--method" else "register")
        return {"encoded_jit_config": "jit", "runner": {"id": 7}}

    def fail(self, where):
        self.calls.append(where)
        raise RuntimeError(f"{where} down")


def kjob_in(event="push", fork=False):
    return {"id": 5, "repo": "o/a", "event": event, "fork": fork}


ENTRY = KVZ_CONFIG["repos"][0]


def test_dispatch_starts_on_the_cluster_only_when_idle(monkeypatch):
    backend = Backend(monkeypatch, node="node-a")
    assert cf.dispatch_kvz(ENTRY, kjob_in(), 1) == (7, "cluster")
    assert backend.calls == ["register", "idle", "cluster"]


def test_dispatch_falls_back_to_this_host_when_busy_or_unreadable(monkeypatch):
    backend = Backend(monkeypatch, node=None)  # cluster_idle returns None for both busy and error
    assert cf.dispatch_kvz(ENTRY, kjob_in(), 1) == (7, "local")
    assert "cluster" not in backend.calls


@pytest.mark.parametrize(
    "job_kwargs", [{"fork": True}, {"event": "pull_request_target"}, {"event": "workflow_run"}]
)
def test_dispatch_never_sends_unsafe_jobs_to_the_cluster(monkeypatch, job_kwargs):
    backend = Backend(monkeypatch, node="node-a")
    assert cf.dispatch_kvz(ENTRY, kjob_in(**job_kwargs), 1) == (7, "local")
    assert "idle" not in backend.calls and "cluster" not in backend.calls


def test_failed_cluster_start_deletes_its_objects_and_runs_here(monkeypatch):
    backend = Backend(monkeypatch, node="node-a", cluster_fails=True)
    assert cf.dispatch_kvz(ENTRY, kjob_in(), 2) == (7, "local")
    assert "delete-objects kvz-5-2" in backend.calls and backend.calls[-1] == "local"


def test_failed_local_start_deletes_the_runner(monkeypatch):
    backend = Backend(monkeypatch, node=None, local_fails=True)
    with pytest.raises(RuntimeError, match="local down"):
        cf.dispatch_kvz(ENTRY, kjob_in(), 1)
    assert backend.calls[-1] == "repos/o/a/actions/runners/7"


def test_manifest_keeps_the_runner_config_in_the_secret_only():
    items = cf.kvz_manifest(KVZ, "kvz-5-1", "SECRET-JIT", "node-a")["items"]
    secret, job = items
    assert secret["stringData"] == {"JITCONFIG": "SECRET-JIT"}
    assert "SECRET-JIT" not in json.dumps(job)
    pod_spec = job["spec"]["template"]["spec"]
    assert pod_spec["nodeSelector"] == {"kubernetes.io/hostname": "node-a"}
    assert pod_spec["restartPolicy"] == "Never" and job["spec"]["backoffLimit"] == 0
    assert "securityContext" not in pod_spec["containers"][0] and "hostPath" not in json.dumps(job)


class Cluster:
    def __init__(self, monkeypatch, jobs):
        self.deleted = []
        listing = json.dumps({"items": jobs})
        monkeypatch.setattr(cf, "kvz_kubectl", lambda kvz, *a, **k: listing)
        monkeypatch.setattr(cf, "delete_cluster_objects", lambda kvz, name: self.deleted.append(name))
        monkeypatch.setattr(cf, "delete_runner", lambda repo, runner: self.deleted.append(f"runner {runner}"))


def entry_state(name="kvz-5-1", **extra):
    return {"5": {"repo": "o/a", "at": 1, "tries": 1, "runner": 7, "where": "cluster", "name": name, **extra}}


def item(name, **status):
    return {"metadata": {"name": name}, "status": status}


def test_cleanup_deletes_finished_jobs_their_secret_and_runner(monkeypatch):
    for status in ({"completionTime": "t"}, {"conditions": [{"type": "Failed", "status": "True"}]}):
        cluster = Cluster(monkeypatch, [item("kvz-5-1", **status)])
        state = entry_state()
        cf.cleanup_cluster(ENTRY, state)
        assert cluster.deleted == ["kvz-5-1", "runner 7"] and state["5"]["cleaned"]


def test_cleanup_leaves_a_running_job_and_a_cleaned_entry_alone(monkeypatch):
    cluster = Cluster(monkeypatch, [item("kvz-5-1", active=1)])
    state = entry_state()
    cf.cleanup_cluster(ENTRY, state)
    assert cluster.deleted == [] and "cleaned" not in state["5"]
    cf.cleanup_cluster(ENTRY, entry_state(cleaned=True))
    assert cluster.deleted == []


def test_cleanup_also_removes_the_secret_of_a_job_that_expired(monkeypatch):
    cluster = Cluster(monkeypatch, [])
    cf.cleanup_cluster(ENTRY, entry_state())
    assert cluster.deleted == ["kvz-5-1", "runner 7"]


def test_poll_records_where_a_kvz_job_started_and_needs_no_worker(monkeypatch, tmp_path):
    config = {**KVZ_CONFIG, "state_dir": str(tmp_path)}
    monkeypatch.setattr(cf, "repo_jobs", lambda repo, label: [{**job(4), "labels": ["kvz-a"]}])
    monkeypatch.setattr(cf, "dispatch_kvz", lambda entry, job, tries: (11, "cluster"))
    monkeypatch.setattr(cf, "cleanup_cluster", lambda entry, state: None)
    state = cf.poll(config, {}, now=1000)
    assert state == {"4": {"repo": "o/a", "at": 1000, "tries": 1, "runner": 11, "where": "cluster", "name": "kvz-4-1"}}


def test_repo_jobs_marks_fork_and_event_from_the_run(monkeypatch):
    cf.NOT_OURS.clear()
    runs = [
        {"id": 1, "status": "queued", "event": "push", "head_repository": {"full_name": "O/a"}},
        {"id": 2, "status": "queued", "event": "pull_request", "head_repository": {"full_name": "x/a"}},
        {"id": 3, "status": "queued", "event": "pull_request", "head_repository": None},
    ]
    monkeypatch.setattr(cf, "gh_cached", lambda path: {"workflow_runs": runs})
    monkeypatch.setattr(cf, "gh", lambda path, **k: {"jobs": [{"id": int(path.split("/runs/")[1][0]) * 10, "labels": ["kvz-a"]}]})
    found = {j["id"]: (j["event"], j["fork"]) for j in cf.repo_jobs("o/a", "kvz-a")}
    assert found == {10: ("push", False), 20: ("pull_request", True), 30: ("pull_request", True)}


def test_load_config_fills_kvz_defaults(tmp_path):
    path = tmp_path / "c.json"
    path.write_text(json.dumps({"repos": [{"repo": "o/a", "label": "k", "kvz": {"ssh": "u@h", "node": ["n"], "image": "i"}},
                                          {"repo": "o/b", "label": "c"}]}))
    repos = cf.load_config(path)["repos"]
    assert repos[0]["kvz"]["max"] == 1 and repos[0]["kvz"]["namespace"] == "crewship-ci" and "kvz" not in repos[1]


def test_deploy_has_nothing_to_do_when_every_repository_uses_the_cluster(tmp_path):
    cf.deploy({**KVZ_CONFIG, "state_dir": str(tmp_path), "source_dir": str(tmp_path)})
    assert not list(tmp_path.iterdir())


def kvz_document(**kvz):
    block = {"ssh": "u@h", "node": ["node-a"], "image": "img", **kvz}
    base = yaml.safe_load((ROOT / "blueprint/config/default.yml").read_text())
    base["crewship"]["cloudflare_runner"] = {"repos": [{"repo": "o/a", "label": "kvz-a", "kvz": block}]}
    return base


def test_schema_accepts_a_linux_kvz_block_and_refuses_macos():
    ship.validate_document(kvz_document(os="linux"), "crewship.schema.json")
    with pytest.raises(ValueError, match="kvz.os"):
        ship.validate_document(kvz_document(os="macos"), "crewship.schema.json")


def test_credentials_file_is_needed_only_for_repositories_without_kvz():
    ship.validate_cloudflare_runner(kvz_document()["crewship"])
    plain = {"cloudflare_runner": {"repos": [{"repo": "o/a", "label": "cf-a"}]}}
    with pytest.raises(ValueError, match="credentials_file"):
        ship.validate_cloudflare_runner(plain)


def idle_verdict(request_mem):
    snapshot = {"items": [
        {"kind": "Node", "metadata": {"name": "n"},
         "status": {"conditions": [{"type": "Ready", "status": "True"}],
                    "allocatable": {"cpu": "3920m", "memory": "16Gi"}}},
        {"kind": "Pod", "metadata": {"namespace": "other", "name": "p"}, "status": {"phase": "Running"},
         "spec": {"nodeName": "n", "containers": [
             {"resources": {"requests": {"cpu": "100m", "memory": mem}}} for mem in request_mem]}},
    ]}
    return subprocess.run(
        ["bash", str(ROOT / "blueprint/maintenance/kvz-idle-check.sh"), "n", "ci", "3", "80", "80"],
        input=json.dumps(snapshot), capture_output=True, text=True)


@pytest.mark.skipif(shutil.which("jq") is None, reason="jq missing")
def test_idle_check_reads_millicores_and_decimal_memory_units():
    free = idle_verdict(["512M", "1G"])
    assert free.stdout.strip() == "FREE" and free.returncode == 0
    busy = idle_verdict(["2Ti"])
    assert busy.returncode != 0
    assert busy.stdout.startswith("BUSY: memory requested") and "unreadable" not in busy.stdout
