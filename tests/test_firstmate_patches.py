"""tasks/firstmate.yml keeps the checkout at the pinned revision plus
blueprint/patches/firstmate/.

The pin in nix/pkgs/pins.json is the one base: live upstream
main never reaches a host, and only the pin bump moves the base.
Patch-layer tests drive the real task file with ansible-playbook against
throwaway repositories and two generated patches.
Crew board tests apply the carried patch to an exported upstream checkout.
"""

import getpass
import grp
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
import yaml
from host_path import host_path

ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / "scripts/firstmate-patch-layer.sh"
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
OLD_NAME = yaml.safe_load((ROOT / "blueprint/ansible/tasks/rename.yml").read_text())[0]["vars"]["crewship_renamed_word"]


def git(repo, *args):
    return subprocess.run(
        [*GIT, "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def commit(repo, path, lines, message):
    (repo / path).write_text("".join(f"{line}\n" for line in lines))
    git(repo, "add", path)
    git(repo, "commit", "-q", "-m", message)


@pytest.fixture
def host(tmp_path):
    upstream = tmp_path / "upstream.git"
    dev = tmp_path / "dev"
    patches = tmp_path / "patches"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(upstream)], check=True)
    subprocess.run(["git", "clone", "-q", str(upstream), str(dev)], check=True)
    (dev / ".gitignore").write_text("config/\n")
    git(dev, "add", ".gitignore")
    lines = [f"line {n}" for n in range(1, 41)]
    commit(dev, "watch.sh", lines, "upstream: initial")
    git(dev, "push", "-q", "origin", "HEAD:main")
    git(dev, "checkout", "-q", "-b", "fix")
    lines[4] = "line 5 patched"
    commit(dev, "watch.sh", lines, "fix: first")
    lines[29] = "line 30 patched"
    commit(dev, "watch.sh", lines, "fix: second")
    git(dev, "format-patch", "-q", "-o", str(patches), "main..fix")
    git(dev, "checkout", "-q", "main")
    git(dev, "branch", "-q", "-D", "fix")
    return {
        "pin": git(dev, "rev-parse", "HEAD"),
        "tmp": tmp_path,
        "upstream": upstream,
        "dev": dev,
        "patches": patches,
        "checkout": tmp_path / "firstmate",
        "first": next(patches.glob("0001-*.patch")),
    }


def apply(host, **firstmate):
    playbook = host["tmp"] / "firstmate.yml"
    playbook.write_text(
        yaml.safe_dump(
            [
                {
                    "hosts": "localhost",
                    "connection": "local",
                    "gather_facts": False,
                    "tasks": [
                        {"ansible.builtin.import_tasks": str(ROOT / "blueprint/ansible/tasks/firstmate.yml")}
                    ],
                }
            ]
        )
    )
    variables = {
        **yaml.safe_load((ROOT / "blueprint/ansible/group_vars/all/agent_config.yml").read_text()),
        # The dispatch-settings tasks ask for root; nothing here needs it.
        "ansible_become": False,
        "crewship_repo": str(ROOT), "crewship_blueprint": str(ROOT / "blueprint"),
        "crewship_path_checker": str(ROOT / "scripts/check_paths.py"),
        "crewship_become_target": False,
        "crewship_user_env": {},
        "crewship_group": grp.getgrgid(os.getgid()).gr_name,
        "crewship_firstmate_dir": str(host["checkout"]),
        "crewship_firstmate_patch_dir": str(host["patches"]),
        "crewship_firstmate_pin": host["pin"],
        "crewship_cfg": {
            "user": getpass.getuser(),
            "firstmate": {"url": str(host["upstream"]), **firstmate},
        },
    }
    result = subprocess.run(
        [
            Path(sys.executable).parent / "ansible-playbook",
            "-i",
            "localhost,",
            str(playbook),
            "--extra-vars",
            json.dumps(variables),
        ],
        cwd=host["tmp"],
        capture_output=True,
        text=True,
    )
    recap = result.stdout.rsplit("changed=", 1)
    changed = int(recap[1].split()[0]) if len(recap) == 2 else None
    return result, changed


def push_upstream(host, path, lines, message):
    commit(host["dev"], path, lines, message)
    git(host["dev"], "push", "-q", "origin", "HEAD:main")
    return git(host["dev"], "rev-parse", "HEAD")


def layer(host, count):
    """Subjects of the top <count> commits on main, oldest first."""
    return git(host["checkout"], "log", "--reverse", "--format=%s", f"-{count}").splitlines()


def verify(host):
    return subprocess.run(
        ["bash", SCRIPT, "verify", host["checkout"], host["pin"], host["patches"]],
        capture_output=True,
        text=True,
    )


def test_fresh_clone_gets_the_layer_and_a_second_apply_changes_nothing(host):
    result, changed = apply(host)
    assert result.returncode == 0, result.stdout
    assert changed > 0
    checkout = host["checkout"]
    assert git(checkout, "rev-parse", "HEAD~2") == host["pin"]
    assert layer(host, 2) == ["fix: first", "fix: second"]
    assert git(checkout, "rev-parse", "--abbrev-ref", "HEAD") == "main"
    assert git(checkout, "rev-parse", "--abbrev-ref", "main@{upstream}") == "origin/main"
    assert git(checkout, "status", "--porcelain") == ""
    assert verify(host).returncode == 0
    head = git(checkout, "rev-parse", "HEAD")

    result, changed = apply(host)
    assert result.returncode == 0, result.stdout
    assert changed == 0
    assert git(checkout, "rev-parse", "HEAD") == head


@pytest.mark.parametrize("backend", [None, "tmux", "zellij", "orca", "cmux", "paseo", "rex"])
def test_new_checkout_seeds_the_selected_backend_once(host, backend):
    selected = {} if backend is None else {"backend": backend}
    result, _ = apply(host, **selected)
    assert result.returncode == 0, result.stdout
    destination = host["checkout"] / "config/backend"
    assert destination.read_text() == f"{backend or 'rex'}\n"
    result, changed = apply(host, backend="tmux" if backend != "tmux" else "herdr")
    assert result.returncode == 0, result.stdout
    assert changed == 0
    assert destination.read_text() == f"{backend or 'rex'}\n"


@pytest.mark.parametrize("backend", [None, "", "herdr\n", "tmux\n", "zellij\n", "orca\n", "cmux\n", "paseo\n", "rex\n"])
def test_existing_checkout_preserves_explicit_and_implicit_backends(host, backend):
    git(host["tmp"], "clone", "-q", str(host["upstream"]), str(host["checkout"]))
    destination = host["checkout"] / "config/backend"
    destination.parent.mkdir()
    if backend is not None:
        destination.write_text(backend)
    result, _ = apply(host, backend="herdr")
    assert result.returncode == 0, result.stdout
    if backend is None:
        assert not destination.exists()
    else:
        assert destination.read_text() == backend
    result, changed = apply(host, backend="herdr")
    assert result.returncode == 0, result.stdout
    assert changed == 0


@pytest.mark.parametrize("backend", [None, "zellij"])
def test_failed_fresh_setup_keeps_the_backend_on_retry(host, backend):
    selected = {} if backend is None else {"backend": backend}
    patch = host["first"].read_bytes()
    host["first"].write_text("invalid patch\n")
    result, _ = apply(host, **selected)
    assert result.returncode != 0
    destination = host["checkout"] / "config/backend"
    assert destination.read_text() == f"{backend or 'rex'}\n"
    host["first"].write_bytes(patch)
    result, _ = apply(host, **selected)
    assert result.returncode == 0, result.stdout
    assert destination.read_text() == f"{backend or 'rex'}\n"


def test_upstream_advance_leaves_the_host_on_the_pin(host):
    """An upstream push never reaches a host: only a pin bump moves the base."""
    assert apply(host)[0].returncode == 0
    head = git(host["checkout"], "rev-parse", "HEAD")
    push_upstream(host, "other.sh", ["echo new"], "upstream: unrelated")
    lines = [f"line {n}" for n in range(1, 41)]
    lines[4] = "line 5 rewritten upstream"
    push_upstream(host, "watch.sh", lines, "upstream: conflicting edit")

    result, changed = apply(host)
    assert result.returncode == 0, result.stdout + result.stderr
    assert changed == 0
    assert git(host["checkout"], "rev-parse", "HEAD") == head
    assert verify(host).returncode == 0


def test_a_pin_bump_rebuilds_the_layer_on_the_new_pin(host):
    assert apply(host)[0].returncode == 0
    old = git(host["checkout"], "rev-parse", "HEAD")
    host["pin"] = push_upstream(host, "other.sh", ["echo new"], "upstream: unrelated")

    result, changed = apply(host)
    assert result.returncode == 0, result.stdout
    assert changed > 0
    assert git(host["checkout"], "rev-parse", "HEAD~2") == host["pin"]
    assert layer(host, 3) == ["upstream: unrelated", "fix: first", "fix: second"]
    assert git(host["checkout"], "branch", "--contains", old) == ""
    assert verify(host).returncode == 0


def test_a_patch_upstream_already_has_is_skipped(host):
    assert apply(host)[0].returncode == 0
    git(host["dev"], "am", "-q", str(host["first"]))
    git(host["dev"], "push", "-q", "origin", "HEAD:main")
    host["pin"] = git(host["dev"], "rev-parse", "HEAD")

    result, changed = apply(host)
    assert result.returncode == 0, result.stdout
    assert f"skipped, upstream already has it: {host['first'].name}" in result.stdout
    assert changed > 0
    assert git(host["checkout"], "rev-parse", "HEAD~1") == host["pin"]
    assert layer(host, 1) == ["fix: second"]
    assert verify(host).returncode == 0


def test_a_patch_that_no_longer_applies_to_the_pin_stops_and_leaves_the_checkout_as_it_was(host):
    assert apply(host)[0].returncode == 0
    before = git(host["checkout"], "rev-parse", "HEAD")
    lines = [f"line {n}" for n in range(1, 41)]
    lines[4] = "line 5 rewritten upstream"
    host["pin"] = push_upstream(host, "watch.sh", lines, "upstream: conflicting edit")

    result, _ = apply(host)
    assert result.returncode != 0
    message = result.stdout + result.stderr
    assert f"{host['first'].name} no longer applies" in message
    assert host["pin"] in message
    assert git(host["checkout"], "rev-parse", "HEAD") == before
    assert git(host["checkout"], "status", "--porcelain") == ""


def test_a_pin_the_clone_lacks_stops_and_leaves_the_checkout_as_it_was(host):
    assert apply(host)[0].returncode == 0
    before = git(host["checkout"], "rev-parse", "HEAD")
    host["pin"] = "0" * 40

    result, _ = apply(host)
    assert result.returncode != 0
    assert f"has no commit {host['pin']}" in result.stdout
    assert git(host["checkout"], "rev-parse", "HEAD") == before


def archive_check(host, revision, patches):
    """scripts/firstmate-patch-layer.sh check on a one-commit copy of <revision>, as Nix builds it."""
    tree = Path(tempfile.mkdtemp(dir=host["tmp"], prefix="archive-"))
    subprocess.run(
        f"git -C {host['upstream']} archive {revision} | tar -x -C {tree}", shell=True, check=True
    )
    git(tree, "init", "-q", "-b", "main")
    git(tree, "add", "-A")
    git(tree, "commit", "-q", "-m", "archive")
    return layer_cli("check", tree, "HEAD", patches)


def test_refit_rewrites_a_patch_that_fits_only_three_way_so_the_archive_takes_it(host):
    """The pin bump rebases the layer, so Nix's history-less archive build still applies it."""
    lines = [f"line {n}" for n in range(1, 41)]
    # Upstream edits a context line of the first patch's hunk, not the line it changes.
    lines[2] = "line 3 edited upstream"
    pin = push_upstream(host, "watch.sh", lines, "upstream: nearby edit")
    second = next(host["patches"].glob("0002-*.patch")).read_text()
    assert archive_check(host, pin, host["patches"]).returncode != 0
    clone = host["tmp"] / "refit-clone"
    subprocess.run(["git", "clone", "-q", "--no-checkout", str(host["upstream"]), str(clone)], check=True)
    head = git(clone, "rev-parse", "HEAD")

    result = layer_cli("refit", clone, pin, host["patches"])
    assert result.returncode == 0, result.stderr
    assert f"refit: {host['first'].name}" in result.stdout
    assert "refit: 0002" not in result.stdout
    assert next(host["patches"].glob("0002-*.patch")).read_text() == second
    refit = host["first"].read_text()
    assert "Subject: [PATCH] fix: first" in refit
    assert "+line 5 patched" in refit
    assert " line 3 edited upstream" in refit
    assert "Crewship-Patch" not in refit
    assert archive_check(host, pin, host["patches"]).returncode == 0
    assert git(clone, "rev-parse", "HEAD") == head


def test_an_unknown_local_commit_is_still_refused(host):
    assert apply(host)[0].returncode == 0
    commit(host["checkout"], "mine.txt", ["local work"], "local: unpushed")
    before = git(host["checkout"], "rev-parse", "HEAD")
    push_upstream(host, "other.sh", ["echo new"], "upstream: unrelated")

    result, _ = apply(host)
    assert result.returncode != 0
    assert "Crewship-Patch" in result.stdout
    assert "--local apply" in result.stdout
    assert git(host["checkout"], "rev-parse", "HEAD") == before
    assert (host["checkout"] / "mine.txt").exists()


def test_a_layer_built_before_the_rename_is_rebuilt(host):
    assert apply(host)[0].returncode == 0
    checkout = host["checkout"]
    tip = git(checkout, "rev-parse", "HEAD~2")
    for sha in git(checkout, "rev-list", "--reverse", "HEAD~2..HEAD").splitlines():
        message = git(checkout, "log", "-1", "--format=%B", sha)
        old = message.replace("Crewship-Patch:", f"{OLD_NAME.title()}-Patch:")
        tip = subprocess.run(
            [*GIT, "-C", str(checkout), "commit-tree", f"{sha}^{{tree}}", "-p", tip],
            input=old, check=True, capture_output=True, text=True,
        ).stdout.strip()
    git(checkout, "reset", "-q", "--hard", tip)

    result, changed = apply(host)
    assert result.returncode == 0, result.stdout
    assert changed > 0
    assert layer(host, 2) == ["fix: first", "fix: second"]
    assert verify(host).returncode == 0


def test_an_edited_patch_rebuilds_the_layer_on_a_host_that_has_the_old_one(host):
    assert apply(host)[0].returncode == 0
    old = git(host["checkout"], "rev-parse", "HEAD")
    dev = host["dev"]
    git(dev, "checkout", "-q", "-b", "edit")
    lines = [f"line {n}" for n in range(1, 41)]
    lines[4] = "line 5 edited"
    commit(dev, "watch.sh", lines, "fix: first v2")
    edited = Path(git(dev, "format-patch", "-1", "-o", str(host["tmp"] / "edit")))
    git(dev, "checkout", "-q", "main")
    git(dev, "branch", "-q", "-D", "edit")
    host["first"].write_text(edited.read_text())

    result, changed = apply(host)
    assert result.returncode == 0, result.stdout
    assert changed > 0
    assert layer(host, 2) == ["fix: first v2", "fix: second"]
    assert git(host["checkout"], "branch", "--contains", old) == ""
    assert verify(host).returncode == 0
    assert apply(host)[1] == 0


def test_a_dropped_patch_rebuilds_the_layer_on_a_host_that_has_the_old_one(host):
    assert apply(host)[0].returncode == 0
    next(host["patches"].glob("0002-*.patch")).unlink()

    result, changed = apply(host)
    assert result.returncode == 0, result.stdout
    assert changed > 0
    assert git(host["checkout"], "rev-parse", "HEAD~1") == git(
        host["upstream"], "rev-parse", "main"
    )
    assert layer(host, 1) == ["fix: first"]
    assert verify(host).returncode == 0


def fork(host, *, detached):
    """A clone of upstream with a local commit of its own, the way a fork home looks."""
    checkout = host["checkout"]
    subprocess.run(["git", "clone", "-q", str(host["upstream"]), str(checkout)], check=True)
    commit(checkout, "mine.txt", ["local work"], "local: unpushed")
    if detached:
        git(checkout, "checkout", "-q", "--detach")
    return checkout


def layer_cli(*args):
    return subprocess.run(["bash", SCRIPT, *args], capture_output=True, text=True)


@pytest.mark.parametrize("detached", [True, False])
def test_a_fork_gets_the_layer_on_its_own_head_and_can_undo_it(host, detached):
    checkout = fork(host, detached=detached)
    base = git(checkout, "rev-parse", "HEAD")
    cli = ["--local", "apply", checkout, "HEAD", host["patches"]]

    result = layer_cli(*cli)
    assert result.returncode == 0, result.stderr
    assert git(checkout, "rev-parse", "HEAD~2") == base
    assert git(checkout, "log", "--format=%s", "-3").splitlines() == ["fix: second", "fix: first", "local: unpushed"]
    assert git(checkout, "rev-parse", "--abbrev-ref", "HEAD") == ("HEAD" if detached else "main")
    assert layer_cli("--local", "verify", checkout, "HEAD", host["patches"]).returncode == 0
    assert layer_cli(*cli).stdout.splitlines()[-1] == "unchanged"

    undone = layer_cli("undo", checkout)
    assert undone.returncode == 0, undone.stderr
    assert git(checkout, "rev-parse", "HEAD") == base
    assert (checkout / "mine.txt").exists()
    assert layer_cli("undo", checkout).returncode != 0


def test_a_fork_rebuilds_its_layer_when_a_patch_is_edited(host):
    checkout = fork(host, detached=True)
    cli = ["--local", "apply", checkout, "HEAD", host["patches"]]
    assert layer_cli(*cli).returncode == 0
    dev = host["dev"]
    git(dev, "checkout", "-q", "-b", "edit")
    lines = [f"line {n}" for n in range(1, 41)]
    lines[4] = "line 5 edited"
    commit(dev, "watch.sh", lines, "fix: first v2")
    edited = Path(git(dev, "format-patch", "-1", "-o", str(host["tmp"] / "edit")))
    host["first"].write_text(edited.read_text())

    result = layer_cli(*cli)
    assert result.returncode == 0, result.stderr
    assert git(checkout, "log", "--format=%s", "-3").splitlines() == ["fix: second", "fix: first v2", "local: unpushed"]
    assert layer_cli("--local", "verify", checkout, "HEAD", host["patches"]).returncode == 0


def test_a_fork_commit_that_clashes_with_a_patch_stops_the_run_and_names_the_port(host):
    checkout = fork(host, detached=True)
    lines = [f"line {n}" for n in range(1, 41)]
    lines[4] = "line 5 rewritten locally"
    commit(checkout, "watch.sh", lines, "local: clashing edit")
    before = git(checkout, "rev-parse", "HEAD")

    result = layer_cli("--local", "apply", checkout, "HEAD", host["patches"])
    assert result.returncode != 0
    assert f"{host['first'].name} no longer applies" in result.stderr
    assert "Fork homes" in result.stderr
    assert git(checkout, "rev-parse", "HEAD") == before


def test_the_upstream_mode_refuses_a_detached_fork_and_prints_the_local_command(host):
    checkout = fork(host, detached=True)
    before = git(checkout, "rev-parse", "HEAD")

    result = layer_cli("apply", checkout, "origin/main", host["patches"])
    assert result.returncode != 0
    assert f"bash {SCRIPT} --local apply {checkout} HEAD {host['patches']}" in result.stderr
    assert git(checkout, "rev-parse", "HEAD") == before


def assert_default_socket(tmp_path, monkeypatch, env, render, enabled):
    """CREWBOARD_SOCKET unset or empty falls back to $XDG_RUNTIME_DIR/crewboard.sock."""
    runtime = tmp_path / "run"
    runtime.mkdir()
    env["XDG_RUNTIME_DIR"] = str(runtime)
    with socket.socket(socket.AF_UNIX) as board, monkeypatch.context() as context:
        # Bind relative to avoid the Unix socket path limit in deep worktrees.
        context.chdir(runtime)
        board.bind("crewboard.sock")
        board.listen()
        for value in (None, ""):
            if value is None:
                env.pop("CREWBOARD_SOCKET", None)
            else:
                env["CREWBOARD_SOCKET"] = value
            assert render() == enabled


@pytest.fixture
def crewboard_firstmate(tmp_path):
    """Exercise the carried patches against a clone of a supplied upstream checkout."""
    source = os.environ.get("FIRSTMATE_TEST_SOURCE")
    if not source:
        pytest.skip("Set FIRSTMATE_TEST_SOURCE to an upstream Firstmate source tree")
    checkout = tmp_path / "source"
    # A clone, not an export: the layer applies three-way and needs upstream's history.
    subprocess.run(["git", "clone", "-q", "--no-checkout", source, str(checkout)], check=True)
    target = git(Path(source), "rev-parse", "HEAD")
    git(checkout, "checkout", "-q", "-B", "main", target)
    scripts = ("fm-brief.sh", "fm-supervision-instructions.sh")
    for script in scripts:
        shutil.copyfile(checkout / "bin" / script, checkout / "bin" / f"baseline-{script}")
    # The real layer script puts every carried patch on top of upstream, as apply does on a host.
    subprocess.run(
        ["bash", SCRIPT, "apply", checkout, target, ROOT / "blueprint/patches/firstmate"],
        check=True, capture_output=True,
    )
    for script in (*scripts, "fm-watch.sh", "fm-board-bridge.sh", "fm-task-inbox-lib.sh"):
        subprocess.run(["bash", "-n", checkout / "bin" / script], check=True)
    return checkout


def test_approved_pr_check_reports_only_current_open_ready_heads(crewboard_firstmate):
    """Run the approval check and watcher with controlled forge responses in a fresh home."""
    env = {key: val for key, val in os.environ.items() if not key.startswith("FM_")}
    result = subprocess.run(
        ["bash", "tests/fm-pr-approval.test.sh"],
        cwd=crewboard_firstmate,
        env=env,
        capture_output=True,
        text=True,
        timeout=45,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    print(result.stdout, end="")


def test_herdr_patch_layer_is_unchanged_on_repeat_apply(crewboard_firstmate):
    checkout = crewboard_firstmate
    before = git(checkout, "rev-parse", "HEAD")
    target = git(checkout, "rev-parse", "origin/main")
    result = subprocess.run(
        ["bash", SCRIPT, "apply", checkout, target, ROOT / "blueprint/patches/firstmate"],
        check=True, capture_output=True, text=True,
    )
    assert result.stdout.splitlines()[-1] == "unchanged"
    assert git(checkout, "rev-parse", "HEAD") == before


@pytest.mark.parametrize("running, expected", [("true", "skipped"), ("false", "relaunchable")])
def test_herdr_missing_pane_respects_server_state(crewboard_firstmate, tmp_path, running, expected):
    state = tmp_path / "home/state"
    state.mkdir(parents=True)
    meta = state / "sm1.meta"
    meta.write_text("window=sess:w1:p1\nbackend=herdr\nkind=secondmate\nharness=omp\n")
    fakebin = tmp_path / "bin"
    fakebin.mkdir()
    herdr = fakebin / "herdr"
    herdr.write_text(
        '#!/bin/sh\ncase "$1 $2" in\n'
        '  "pane get") echo \'{"error":{"code":"pane_not_found"}}\'; exit 1 ;;\n'
        '  "status --json") printf \'{"server":{"running":%s}}\\n\' "$FM_FAKE_HERDR_RUNNING" ;;\n'
        '  *) exit 1 ;;\nesac\n'
    )
    herdr.chmod(0o755)
    result = subprocess.run(
        ["bash", "-c",
         '. "$1/bin/fm-secondmate-liveness-lib.sh"; '
         'fm_secondmate_liveness_probe "$2" sm1 poll; '
         'printf "%s|%s\\n" "$FM_SM_LIVE_STATUS" "$FM_SM_LIVE_STATE"',
         "probe", str(crewboard_firstmate), str(meta)],
        env={**os.environ, "PATH": f"{fakebin}{os.pathsep}{os.environ['PATH']}",
             "FM_HOME": str(state.parent), "STATE": str(state), "FM_FAKE_HERDR_RUNNING": running},
        check=True, capture_output=True, text=True, timeout=30,
    )
    assert result.stdout.strip() == f"{expected}|missing"
    assert (state / ".secondmate-closed-sm1").exists() == (running == "true")


@pytest.mark.parametrize(
    "arguments",
    [
        ["sample", "project", "--mode", "no-mistakes"],
        ["sample", "project", "--scout"],
        ["sample", "--secondmate", "--no-projects"],
    ],
)
def test_crewboard_brief_output(crewboard_firstmate, tmp_path, arguments, monkeypatch):
    checkout = crewboard_firstmate
    home = tmp_path / "home"
    (home / "config").mkdir(parents=True)
    # Patch 0024 adds the scratch-folder rule unless the home's include has it,
    # so an include that holds it keeps the baseline equal to the patched brief
    # apart from the crew board section.
    scratch_rule = next(
        line for line in (ROOT / "blueprint/config/brief-include.md").read_text().splitlines()
        if line.startswith("A worker keeps its drafts and scratch files")
    )
    (home / "config/brief-include.md").write_text(scratch_rule + "\n")
    env = {**os.environ, "FM_HOME": str(home)}
    env.pop("CREWBOARD_SOCKET", None)
    # An absent runtime dir keeps the default socket path from naming the real board.
    env["XDG_RUNTIME_DIR"] = str(tmp_path / "run")
    brief = home / "data/sample/brief.md"

    def render(script):
        subprocess.run(["bash", checkout / "bin" / script, *arguments], env=env, check=True)
        result = brief.read_bytes()
        brief.unlink()
        return result

    baseline = render("baseline-fm-brief.sh")
    regular = tmp_path / "regular"
    regular.touch()
    for value in (None, "", str(tmp_path / "absent"), str(regular)):
        if value is None:
            env.pop("CREWBOARD_SOCKET", None)
        else:
            env["CREWBOARD_SOCKET"] = value
        assert render("fm-brief.sh") == baseline

    with socket.socket(socket.AF_UNIX) as board:
        path = tmp_path / "board.sock"
        # Bind relative to avoid the Unix socket path limit in deep worktrees.
        with monkeypatch.context() as context:
            context.chdir(tmp_path)
            board.bind(path.name)
        board.listen()
        env["CREWBOARD_SOCKET"] = str(path)
        enabled = render("fm-brief.sh")
        assert_default_socket(tmp_path, monkeypatch, env, lambda: render("fm-brief.sh"), enabled)
        section = (
            b"\n\n# Crew board\n"
            b"The board permits direct peer coordination; report task states only to Firstmate through the status file.\n"
            b"Use `crewboard pub task/<peer-id> 'message'` for a peer and `crewboard pub fleet 'message'` for the crew.\n"
            b"Use `crewboard pub fm 'message'` to tell Firstmate something it must read now; it wakes Firstmate within about a second. Use `crewboard pub fleet` for notes that must not wake it.\n"
            b"Read `crewboard tail task/sample` and `crewboard tail fleet` at natural checkpoints, or subscribe in a separate pane.\n"
            b"Use `crewboard sub task/sample fleet` for that subscription; it waits for messages.\n"
            b"Firstmate observes the board and never relays messages. The steering inbox remains unchanged.\n"
            b"The board stores messages only in memory. Keep working, done, needs-decision, blocked, failed, and paused in the status file.\n"
        )
        anchor = baseline.index(b"\n\n#", baseline.index(b"# Firstmate instruction inbox\n"))
        assert enabled.count(b"# Crew board\n") == 1
        assert enabled == baseline[:anchor] + section + baseline[anchor:]


@pytest.mark.parametrize("harness", ["claude", "codex", "opencode", "pi", "grok", "cursor", "omp", "unknown"])
def test_crewboard_supervisor_output(crewboard_firstmate, tmp_path, harness, monkeypatch):
    checkout = crewboard_firstmate
    env = {**os.environ, "FM_HOME": str(tmp_path / "home")}
    env.pop("CREWBOARD_SOCKET", None)
    # An absent runtime dir keeps the default socket path from naming the real board.
    env["XDG_RUNTIME_DIR"] = str(tmp_path / "run")

    def render(script, *options):
        return subprocess.run(
            ["bash", checkout / "bin" / script, "--harness", harness, *options],
            env=env, check=True, capture_output=True,
        ).stdout

    baseline = render("baseline-fm-supervision-instructions.sh")
    regular = tmp_path / "regular"
    regular.touch()
    for value in (None, "", str(tmp_path / "absent"), str(regular)):
        if value is None:
            env.pop("CREWBOARD_SOCKET", None)
        else:
            env["CREWBOARD_SOCKET"] = value
        assert render("fm-supervision-instructions.sh") == baseline

    with socket.socket(socket.AF_UNIX) as board:
        path = tmp_path / "board.sock"
        # Bind relative to avoid the Unix socket path limit in deep worktrees.
        with monkeypatch.context() as context:
            context.chdir(tmp_path)
            board.bind(path.name)
        board.listen()
        env["CREWBOARD_SOCKET"] = str(path)
        enabled = render("fm-supervision-instructions.sh")
        assert_default_socket(tmp_path, monkeypatch, env, lambda: render("fm-supervision-instructions.sh"), enabled)
        note = (
            b"- Crew board: open a separate pane and run crewboard sub '*'; observe, never relay. "
            b"A message on the fm topic wakes you as check: crew board fm; the status file remains the durable ledger.\n"
        )
        assert enabled.count(note) == 1
        anchor = baseline.index(b"- Ordinary wake:")
        assert enabled == baseline[:anchor] + note + baseline[anchor:]
        assert render("fm-supervision-instructions.sh", "--repair-line") == render(
            "baseline-fm-supervision-instructions.sh", "--repair-line"
        )


def test_crewboard_event_source_suite_passes_on_the_patched_tree(crewboard_firstmate):
    """The patch's own shell suite: fm rows, cursor resume, doorbell opt-in, real watcher wake."""
    if not shutil.which("jq") or not shutil.which("python3"):
        pytest.skip("the suite needs jq and python3")
    env = {k: v for k, v in os.environ.items() if k not in ("CREWBOARD_SOCKET", "FM_HOME", "FM_TASK_ID")}
    result = subprocess.run(
        ["bash", "tests/fm-board-bridge.test.sh"],
        cwd=crewboard_firstmate, env=env, capture_output=True, text=True, timeout=300,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.count("ok - ") == 7


@pytest.fixture
def decision_queue_firstmate(tmp_path):
    """Apply the decision queue to the supplied upstream Firstmate tree."""
    source = os.environ.get("FIRSTMATE_TEST_SOURCE")
    if not source:
        pytest.skip("Set FIRSTMATE_TEST_SOURCE to an upstream Firstmate source tree")
    checkout = tmp_path / "source"
    subprocess.run(["git", "clone", "-q", "--no-checkout", source, str(checkout)], check=True)
    target = git(Path(source), "rev-parse", "HEAD")
    git(checkout, "checkout", "-q", "-B", "main", target)
    patches = tmp_path / "patches"
    patches.mkdir()
    shutil.copy(next((ROOT / "blueprint/patches/firstmate").glob("0006-*.patch")), patches)
    subprocess.run(["bash", SCRIPT, "apply", checkout, target, patches], check=True, capture_output=True)
    return checkout

@pytest.fixture
def decision_queue_parent_firstmate(tmp_path):
    """Apply the decision queue and its board-close fix to upstream Firstmate."""
    source = os.environ.get("FIRSTMATE_TEST_SOURCE")
    if not source:
        pytest.skip("Set FIRSTMATE_TEST_SOURCE to an upstream Firstmate source tree")
    checkout = tmp_path / "source"
    subprocess.run(["git", "clone", "-q", "--no-checkout", source, str(checkout)], check=True)
    target = git(Path(source), "rev-parse", "HEAD")
    git(checkout, "checkout", "-q", "-B", "main", target)
    patches = tmp_path / "patches"
    patches.mkdir()
    for patch in ("0006-*.patch", "0009-*.patch"):
        shutil.copy(next((ROOT / "blueprint/patches/firstmate").glob(patch)), patches)
    subprocess.run(["bash", SCRIPT, "apply", checkout, target, patches], check=True, capture_output=True)
    return checkout


@pytest.mark.parametrize(
    ("suite", "passes"),
    [("fm-decision-queue-parent", 3), ("fm-decision-queue", 11)],
)
def test_decision_queue_suites_pass_with_the_board_close_applied(decision_queue_parent_firstmate, suite, passes):
    """Board close resolves the first mate's open decision for the same key.

    It closes records through fm-send, so the 0006 suite needs its send stub too.
    """
    env = {k: v for k, v in os.environ.items() if not k.startswith("FM_")}
    result = subprocess.run(
        ["bash", f"tests/{suite}.test.sh"],
        cwd=decision_queue_parent_firstmate, env=env, capture_output=True, text=True, timeout=300,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.count("ok - ") == passes


def test_decision_queue_suite_passes_on_the_patched_tree(decision_queue_firstmate):
    """Drive the patched queue and watcher hook in their own shell suite."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("FM_")}
    result = subprocess.run(
        ["bash", "tests/fm-decision-queue.test.sh"],
        cwd=decision_queue_firstmate, env=env, capture_output=True, text=True, timeout=300,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.count("ok - ") == 11


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
@pytest.mark.parametrize("fallback", [True, False], ids=["supervisor", "worker"])
def test_decision_queue_reply_uses_the_captured_message(
    decision_queue_firstmate, tmp_path, fallback,
):
    from test_imessage import SEND, fake_bridge, free_port, wait_for

    bin_dir = decision_queue_firstmate / "bin"
    home = tmp_path / "supervisor"
    state = home / "state"
    state.mkdir(parents=True)
    (home / "config").mkdir()
    (home / "config/backend").write_text("tmux\n")
    (state / "worker.meta").write_text("kind=ship\nwindow=lab:fm-worker\n")
    status = state / "worker.status"
    status.write_text(
        "blocked [at=1] [key=ci-other]: Another check needs a decision.\n"
        "needs-decision [at=2] [key=ci]: A closing issue link is missing. corr=private\n"
    )
    # The doorbell is not needed for the worker to read its durable steering inbox.
    bell = tmp_path / "tmux"
    bell.write_text("#!/bin/sh\nexit 0\n")
    bell.chmod(0o755)
    port = str(free_port())
    fake, routing, _, _, start, inbound, _, text = fake_bridge(
        tmp_path / "capture",
        env_overrides={
            "FM_HOME": str(home),
            "FM_INBOX_CMD": str(bin_dir / "fm-inbox.sh"),
            "FM_IMESSAGE_PORT": port,
        },
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("FM_")}
    env.update(
        FM_HOME=str(home),
        FM_DQ_ATTEMPTS="1",
        FM_DQ_BRIEF=str(tmp_path / "brief"),
        FM_DQ_SPAWN="/bin/false" if fallback else "/bin/true",
        FM_DQ_IMESSAGE=str(SEND),
        FM_IMESSAGE_PORT=port,
        FM_DQ_REPLY_LOG=str(routing / "routing.jsonl"),
        PATH=f"{tmp_path}:{env['PATH']}",
    )
    brief = tmp_path / "brief"
    brief.write_text(
        '#!/bin/sh\nmkdir -p "$FM_HOME/data/$1"\n'
        'printf "%s\\n" "{TASK}" "{FIRSTMATE_SPEC}" > "$FM_HOME/data/$1/brief.md"\n'
    )
    brief.chmod(0o755)

    def run(script, *args, check=True):
        return subprocess.run(
            [bin_dir / script, *args], env=env, text=True, capture_output=True,
            check=check, timeout=15,
        )

    def dq(*args, check=True):
        return run("fm-decision-queue.sh", *args, check=check)

    origin = "worker+ci"
    dq("enqueue", "worker", "ci", "needs-decision", "A closing issue link is missing. corr=private")
    dq("dispatch")
    wake = run("fm-wake-drain.sh", check=False)
    inbox = run("fm-inbox.sh", "list").stdout
    if fallback:
        assert "Decision queue needs supervisor review" in wake.stdout
        assert f"handoff {origin}" in inbox
        assert "A closing issue link is missing." in dq("handoff", origin).stdout
    else:
        assert dq("list", "dispatched").stdout.strip() == origin
        assert "Decision queue needs supervisor review" not in wake.stdout
        assert f"handoff {origin}" not in inbox

    bridge = start(1)
    try:
        inbound("seed", wait_note=False, text="Ready for a question.")
        paragraphs = [
            "CI needs a closing issue link.\nKeep the original issue open.",
            "1. Link the approved child issue.\nRerun CI.",
            "2. Keep CI paused.",
            "I recommend option 1.",
        ]
        reply_prompt = "Reply to this bubble, or start a new text with the line above."
        dq("ask", origin, "\n\n".join(paragraphs))
        wait_for(lambda: reply_prompt in text(fake / "sent"), "the reply bubble in the capture transport")
        bubbles = [
            json.loads(line)["line"].removeprefix("send ")
            for line in text(fake / "delivery-events").splitlines()
        ]
        header, _, reason = bubbles[0].partition("\n")
        assert header.startswith("Decision ")
        assert [reason, *bubbles[1:-1]] == paragraphs
        assert bubbles[-1] == f"{header}\n{reply_prompt}"
        assert "corr=private" not in "\n".join(bubbles)
        target = next(fake.glob("last-*")).read_text()
        inbound("unrelated", wait_note=False, text="Approve an unrelated change.")
        assert dq("await", origin, "--timeout", "0", check=False).returncode == 3

        def reply(mid, answer):
            inbound(mid, wait_note=False, content={
                "type": "reply", "content": {"type": "text", "text": answer},
                "target": {"id": target, "content": {"type": "text", "text": bubbles[-1]}},
            })
            assert dq("await", origin, "--timeout", "0").stdout.strip() == answer

        reply("defer", "2. Keep CI paused.")
        assert "resolved" not in status.read_text()
        assert dq("list", "stuck" if fallback else "dispatched").stdout.strip() == origin
        answer = "1. Link the approved child issue and rerun CI."
        reply("choose", answer)
        if fallback:
            dq("resolve", origin, answer)
        else:
            run("fm-send.sh", "worker", "--resolve-key", "ci", f"Owner instruction: {answer}")
            dq("close", origin, "answered")
        assert f"Owner instruction: {answer}" in (state / "worker.inbox/001.msg").read_text()
        resolutions = [line for line in status.read_text().splitlines() if line.startswith("resolved ")]
        assert len(resolutions) == 1
        assert "[key=ci]" in resolutions[0]
        assert dq("list", "closed").stdout.strip() == origin
        assert dq("resolve", origin, answer, check=False).returncode != 0
        assert not (state / "worker.inbox/002.msg").exists()
        if fallback:
            print(next(line for line in wake.stdout.splitlines() if "Decision queue needs supervisor review" in line))
        else:
            print("The spawn stub succeeded. The queue did not wake the supervisor.")
        print("Captured question bubbles:\n" + "\n\n".join(bubbles))
        print("Captured deferral: 2. Keep CI paused. The decision stayed open.")
        print(f"Captured answer: {answer} The worker inbox received it. Only ci closed.")
    finally:
        bridge.terminate()
        bridge.wait(10)


def test_webhook_events_suite_passes_on_the_patched_tree(tmp_path):
    """0007 alone on a clone of the supplied upstream; its own shell suite drives the real poll with a fake gh."""
    source = os.environ.get("FIRSTMATE_TEST_SOURCE")
    if not source:
        pytest.skip("Set FIRSTMATE_TEST_SOURCE to an upstream Firstmate source tree")
    checkout = tmp_path / "source"
    subprocess.run(["git", "clone", "-q", "--no-checkout", source, str(checkout)], check=True)
    target = git(Path(source), "rev-parse", "HEAD")
    git(checkout, "checkout", "-q", "-B", "main", target)
    patches = tmp_path / "patches"
    patches.mkdir()
    shutil.copy(next((ROOT / "blueprint/patches/firstmate").glob("0007-*.patch")), patches)
    subprocess.run(["bash", SCRIPT, "apply", checkout, target, patches], check=True, capture_output=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("FM_")}
    result = subprocess.run(
        ["bash", "tests/fm-pr-poll-webhook.test.sh"],
        cwd=checkout, env=env, capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.count("ok - ") == 9


def test_spawn_quota_gate_suite_passes_on_the_patched_tree(tmp_path):
    """0008 alone on a clone of the supplied upstream; its shell suite drives fm-spawn.sh with a fake quota-axi."""
    source = os.environ.get("FIRSTMATE_TEST_SOURCE")
    if not source:
        pytest.skip("Set FIRSTMATE_TEST_SOURCE to an upstream Firstmate source tree")
    checkout = tmp_path / "source"
    subprocess.run(["git", "clone", "-q", "--no-checkout", source, str(checkout)], check=True)
    target = git(Path(source), "rev-parse", "HEAD")
    git(checkout, "checkout", "-q", "-B", "main", target)
    patches = tmp_path / "patches"
    patches.mkdir()
    shutil.copy(next((ROOT / "blueprint/patches/firstmate").glob("0008-*.patch")), patches)
    subprocess.run(["bash", SCRIPT, "apply", checkout, target, patches], check=True, capture_output=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("FM_")}
    env["CREWSHIP_HOST_PATH"] = f"{host_path()}:/usr/sbin:/sbin"
    result = subprocess.run(
        ["bash", ROOT / "tests/fm-spawn-quota-check.test.sh", checkout],
        cwd=checkout, env=env, capture_output=True, text=True, timeout=240,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.count("ok - ") >= 10


def test_layer_fits_the_pinned_archive_with_no_history():
    """An archive is one commit, so a three-way apply finds no base and each patch must fit as written.

    nix/pkgs/firstmate.nix applies the layer to the pinned archive, and every host installs that pin.
    """
    revision = json.loads((ROOT / "nix/pkgs/pins.json").read_text())["tools"]["firstmate"]["rev"]
    source = os.environ.get("FIRSTMATE_TEST_SOURCE")
    if not source:
        pytest.skip("Set FIRSTMATE_TEST_SOURCE to an upstream Firstmate source tree")
    prefix = f"--prefix=firstmate-{revision}/"
    archive = subprocess.run(
        ["git", "-C", source, "archive", "--format=tar.gz", prefix, revision],
        check=True,
        capture_output=True,
    ).stdout
    sys.path.insert(0, str(ROOT / "scripts"))
    import bump_nix_pins

    bump_nix_pins._check_firstmate_patch_layer(archive, revision)


def test_main_home_directory_keeps_the_applied_patches_first():
    """A --local re-run replays the directory in glob order, so the five commits already on the main home must stay first and keep their names."""
    home = sorted((ROOT / "blueprint/patches/firstmate-main-home").glob("*.patch"))
    names = [p.name for p in home]
    assert names[:5] == [
        "0006-decision-queue.patch",
        "0008-spawn-quota-check.patch",
        "0009-decision-queue-board-close.patch",
        "0011-watch-wake-as-steer.patch",
        "0014-mate-model-check.patch",
    ]
    assert all(n > "0014-" for n in names[5:])
