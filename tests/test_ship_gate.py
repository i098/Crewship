"""blueprint/maintenance/ship-gate: what stops gh, against stub sentrux, ponytail-review and gh programs."""

import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "blueprint/maintenance/ship-gate"
GOOD = "Quality:      6334 -> 6334\\n✓ No degradation detected"


def stub(path, body):
    path.write_text(f"#!/usr/bin/env bash\n{body}\n")
    path.chmod(0o755)


@pytest.fixture
def host(tmp_path):
    bin_dir, guard, repo = tmp_path / ".local/bin", tmp_path / ".local/share/crewship/gh-guard", tmp_path / "repo"
    head = tmp_path / "pr-head"
    bin_dir.mkdir(parents=True)
    guard.mkdir(parents=True)
    for name in ("gh", "gh-axi"):
        (guard / name).write_bytes((SCRIPT.parent / "gh").read_bytes())
        (guard / name).chmod(0o755)
        (bin_dir / name).symlink_to(guard / name)
        stub(guard / f"{name}-real", f'case "$*" in *"pr view"*headRefOid*) echo "$*" >>{tmp_path}/.local/gh-calls; cat {head} ;; *graphql*) echo "https://pr/1 $(cat {head})" ;; *) echo "real {name} $*" ;; esac')
    (bin_dir / "ship-gate").symlink_to(SCRIPT)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "GH_", "FM_", "CREWSHIP_GITHUB"))}
    env |= {"PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(tmp_path)}
    env |= {f"GIT_{who}_{what}": "t@example.com" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}

    class Host:
        records = tmp_path / ".local/state/ship-gate"
        path = repo
        pr_head = head

        def run(self, *cmd, **extra):
            return subprocess.run([str(c) for c in cmd], cwd=repo, env=env | extra, capture_output=True, text=True)

        def tools(self, sentrux=GOOD, ponytail=0):
            stub(bin_dir / "sentrux", f"[ \"$2\" = --save ] && mkdir -p .sentrux && echo '{{}}' > .sentrux/baseline.json\nprintf '{sentrux}\\n'")
            stub(bin_dir / "ponytail-review", f"cat >{tmp_path}/reviewed; exit {ponytail}")

        def sha(self):
            return self.run("git", "rev-parse", "HEAD").stdout.strip()

        def commit(self, text):
            (repo / "a.txt").write_text(text)
            self.run("git", "add", "a.txt")
            self.run("git", "commit", "-qm", text)

        def write(self, *lines):
            with open(self.records / self.sha(), "a") as record:
                record.write("".join(line + "\n" for line in lines))

        def reviews(self, commit=None):
            report = tmp_path / "report.md"
            report.write_text(f"Reviewed {commit or self.sha()}")
            self.write(f"pstack: pass - {report}", f"review: pass - {report}")

    repo.mkdir()
    host = Host()
    host.tools()
    host.run("git", "init", "-qb", "main")
    host.commit("one")
    host.run("git", "switch", "-qc", "work")
    host.commit("two")
    assert host.run("ship-gate", "on").returncode == 0
    return host


def create(host):
    return host.run("gh", "pr", "create", "--title", "x")


def test_a_checked_commit_passes_and_a_new_commit_does_not(host):
    assert host.run("ship-gate", "run", "main").returncode == 0
    host.reviews()
    assert create(host).stdout == "real gh pr create --title x\n"
    host.commit("three")
    assert create(host).returncode == 3


def test_typed_results_do_not_replace_the_tools(host):
    host.write("sentrux: pass - 1 -> 1", "ponytail: pass - clean")
    host.reviews()
    result = create(host)
    assert result.returncode == 3
    assert "no passing record for: sentrux ponytail" in result.stderr


@pytest.mark.parametrize(
    ("tools", "line", "code"),
    [
        ({"sentrux": "DEGRADED"}, "sentrux: does not apply - docs", 3),
        ({"sentrux": GOOD.replace("-> 6334", "-> 6084")}, "", 0),
        ({"sentrux": GOOD.replace("-> 6334", "-> 6083")}, "", 3),
        ({"sentrux": "DEGRADED"}, "sentrux: accepted - the new module is on purpose", 0),
        ({"sentrux": "no files"}, "sentrux: accepted - nothing dropped", 3),
        ({"sentrux": "no files"}, "", 3),
        ({"sentrux": "no files"}, "sentrux: does not apply - no source files", 0),
        ({"ponytail": 2}, "", 3),
        ({"ponytail": 2}, "ponytail: pass - cut both findings", 0),
        ({"ponytail": 1}, "ponytail: pass - it did not run", 3),
    ],
)
def test_an_answer_counts_only_where_it_can(host, tools, line, code):
    host.tools(**tools)
    host.run("ship-gate", "run", "main")
    host.reviews()
    host.write(line)
    assert create(host).returncode == code


def test_a_review_of_another_commit_does_not_count(host):
    host.run("ship-gate", "run", "main")
    host.reviews(commit="0" * 40)
    assert "no passing record for: pstack review" in create(host).stderr


def passed(host):
    assert host.run("ship-gate", "run", "main").returncode == 0
    host.reviews()
    return host.sha()


@pytest.mark.parametrize("verb", ["ready", "reopen", "merge"])
def test_the_other_verbs_check_the_pull_request_head_and_not_the_local_one(host, verb):
    checked = passed(host)
    host.pr_head.write_text("0" * 40)
    assert host.run("gh", "pr", verb, "1").returncode == 3
    assert host.run("ship-gate", "sweep").stdout == f"https://pr/1 {'0' * 40} sentrux ponytail pstack review \n"
    host.pr_head.write_text(checked)
    host.commit("local only")
    pin = f" --match-head-commit {checked}" if verb == "merge" else ""
    assert host.run("gh", "pr", verb, "1").stdout == f"real gh pr {verb} 1{pin}\n"
    assert host.run("ship-gate", "sweep").returncode == 0


def test_head_flag_needs_a_record_for_every_pushed_copy_of_the_branch(host, tmp_path):
    command = ("gh", "pr", "create", "--head", "someone:work")
    for name in ("upstream", "someone"):
        host.run("git", "init", "-q", "--bare", tmp_path / name / "repo")
        host.run("git", "remote", "add", name, tmp_path / name / "repo")
    passed(host)
    assert "push the branch" in host.run(*command).stderr
    host.run("git", "push", "-q", "someone", "work")
    assert host.run(*command).returncode == 0
    assert "is for alice;" in host.run("gh", "pr", "create", "--head", "alice:work").stderr
    plain = ("gh", "pr", "create", "--head", "work", "--repo")
    assert host.run(*plain, "someone/repo").returncode == 0
    assert host.run(*plain, "https://github.com/someone/repo.git").returncode == 0
    assert "is for someone/other;" in host.run(*plain, "someone/other").stderr
    assert "is for someone/other;" in host.run(*command, GH_REPO="someone/other").stderr
    assert "is for someone/other;" in host.run(*command, "--repo", "Someone/other").stderr
    host.commit("unchecked")
    host.run("git", "push", "-q", "upstream", "work")
    host.run("git", "reset", "-q", "--hard", "HEAD~1")
    assert "no passing record" in host.run(*command).stderr
    host.run("git", "remote", "set-url", "upstream", tmp_path / "gone")
    result = host.run(*command)
    assert "cannot read the remote upstream" in result.stderr
    assert (result.returncode, "push the branch" in result.stderr) == (3, False)


@pytest.mark.parametrize(
    ("args", "lookup"),
    [
        ("merge 5 --repo o/r", "pr view 5 -R o/r --json"),
        ("merge -st title 5", "pr view 5 --json"),
        ("merge --squash", "pr view --json"),
        ("ready --hostname github.com 5", "pr view 5 --json"),
    ],
)
def test_the_lookup_uses_the_pull_request_that_the_command_names(host, args, lookup):
    host.pr_head.write_text(passed(host))
    assert host.run("gh", "pr", *args.split(), GH_REPO="o/r").returncode == 0
    assert lookup in (host.records.parents[1] / "gh-calls").read_text()


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ("pr merge 5 -Ro/r", "cannot read -Ro/r"),
        ("pr merge 5 --auto", "nobody checked"),
        ("pr merge 5 --auto=1", "nobody checked"),
        ("pr merge 5 --match-head-commit 1111111", "commit 1111111 has no passing record"),
        ("--hostname github.com pr create", "no passing record"),
    ],
)
def test_a_command_that_could_ship_another_commit_stops(host, args, message):
    host.pr_head.write_text(passed(host))
    host.commit("unchecked")
    result = host.run("gh-axi", *args.split())
    assert (result.returncode, message in result.stderr) == (3, True)


def test_a_second_run_replaces_both_tool_results_and_their_answers(host):
    host.tools(ponytail=2)
    passed(host)
    host.write("ponytail: pass - cut both findings")
    assert create(host).returncode == 0
    host.run("ship-gate", "run", "main")
    assert "no passing record for: ponytail" in create(host).stderr
    host.tools()
    stub(host.records.parents[1] / "bin/sentrux", "echo no licence; exit 1")
    host.run("ship-gate", "run", "main")
    assert "no passing record for: sentrux" in create(host).stderr
    host.write("sentrux: does not apply - no licence")
    assert create(host).returncode == 0
    host.run("ship-gate", "run", "main")
    assert "no passing record for: sentrux" in create(host).stderr
    assert "no licence" in (host.records / f"auto/{host.sha()}.sentrux").read_text()


def test_a_second_run_at_the_same_time_stops(host):
    lock = host.records / f"auto/{host.sha()}.lock"
    lock.mkdir(parents=True)
    assert "another run checks this commit" in host.run("ship-gate", "run", "main").stderr
    assert lock.exists()
    lock.rmdir()
    assert host.run("ship-gate", "run", "main", TMPDIR="/nonexistent").returncode != 0
    passed(host)
    assert not lock.exists()


def test_run_leaves_the_repository_alone(host, tmp_path):
    outside = tmp_path / "outside.json"
    outside.write_text("mine")
    (host.path / ".sentrux").mkdir()
    (host.path / ".sentrux/baseline.json").symlink_to(outside)
    host.run("git", "add", ".sentrux")
    host.commit("three")
    scratch = tmp_path / "it's scratch"
    scratch.mkdir()
    git, before = host.path / ".git", host.sha()
    stub(tmp_path / "post-checkout", f"echo hook >{host.path}/a.txt")
    host.run("git", "config", "--global", "core.hooksPath", tmp_path)
    result = host.run("ship-gate", "run", "main", TMPDIR=str(scratch), GIT_DIR=str(git), GIT_INDEX_FILE=str(git / "index"))
    assert "sentrux: pass" in result.stdout
    assert outside.read_text() == "mine"
    assert list(scratch.iterdir()) == []
    status = host.run("git", "status", "--porcelain")
    assert (status.returncode, status.stdout, host.sha()) == (0, "", before)
    assert host.run("git", "branch", "--show-current").stdout == "work\n"


def test_other_commands_pass_and_off_turns_the_gate_off(host):
    assert host.run("gh", "pr", "list").stdout == "real gh pr list\n"
    assert host.run("gh-axi", "pr", "view", "merge").stdout == "real gh-axi pr view merge\n"
    assert host.run("gh", "pr", "ready", "1", "--undo=true").returncode == 0
    assert host.run("gh-axi", "pr", "create").returncode == 3
    host.run("ship-gate", "off")
    assert create(host).stdout == "real gh pr create --title x\n"


def test_on_needs_the_guard_that_asks_the_gate(host):
    gh = host.records.parents[1] / "bin/gh"
    host.run("ship-gate", "off")
    gh.unlink()
    stub(gh, "# another ship-gate")
    result = host.run("ship-gate", "on")
    assert (result.returncode, "not the Crewship guard" in result.stderr) == (3, True)
    assert not (host.records / "on").exists()


def test_run_needs_committed_work_and_a_valid_limit(host):
    assert "whole number" in host.run("ship-gate", "run", "main", FM_QUALITY_MAX_DROP="abc").stderr
    assert host.run("ship-gate", "run", "work").returncode == 3
    (host.path / "a.txt").write_text("open edit")
    assert "commit your changes first" in host.run("ship-gate", "run", "main").stderr
    (host.path / ".git/index").write_text("broken")
    assert "git status failed" in host.run("ship-gate", "run", "main").stderr


def test_the_review_sees_the_whole_diff_from_a_subfolder(host, tmp_path):
    (host.path / "sub").mkdir()
    (host.path / "sub/b.txt").write_text("b")
    host.run("git", "add", "sub")
    host.commit("three")
    host.run("git", "config", "diff.relative", "true")
    host.run("bash", "-c", "cd sub && ship-gate run main")
    reviewed = (tmp_path / "reviewed").read_text()
    assert "b/a.txt" in reviewed
    assert "b/sub/b.txt" in reviewed
