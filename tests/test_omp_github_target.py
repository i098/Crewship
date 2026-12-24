"""Run the installed gh and gh-axi guard wrappers through PATH and bash in front of recording stubs."""

import hashlib
import importlib.util
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
SPEC = importlib.util.spec_from_file_location("provisions", ROOT / "scripts/provisions.py")
provisions = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(provisions)

CONTRACT = "i098/sanctum"
UPSTREAM = "upstream/firstmate"
R = ["--repo", CONTRACT]

STUB = f"""#!{sys.executable}
import json, os, sys
record = {{"argv": sys.argv[1:], "cwd": os.getcwd(), "probe": os.environ.get("GH_PROBE")}}
if os.environ.get("GH_STUB_STDIN"):
    record["stdin"] = sys.stdin.read()
with open(os.environ["GH_STUB_CALLS"], "a") as calls:
    calls.write(json.dumps(record) + "\\n")
sys.exit(int(os.environ.get("GH_STUB_STATUS", "0")))
"""

LOOKUP = "query=query { repository { parent: issue(number: 1) { id } } }"
TYPES = "query=query { repository { issueTypes(first: 25) { nodes { id name } } } }"
TYPE_MUTATION = "query=mutation($id:ID!){updateIssue(input:{id:$id,issueTypeId:null}){issue{id}}}"

AXI = f"#!{sys.executable}\n" + r"""
import json, os, subprocess, sys
LOOKUP, TYPES, TYPE_MUTATION = AXI_CONSTANTS
argv = sys.argv[1:]
with open(os.environ["AXI_STARTS"], "a") as starts:
    starts.write(json.dumps(argv) + "\n")
if "--help" in argv or argv in (["--version"], ["-v"], ["-V"]):
    print("help")
    sys.exit(0)
rest, repo, i = [], None, 0
while i < len(argv):
    word = argv[i]
    if word in ("-R", "--repo", "--hostname") and i + 1 < len(argv):
        repo = argv[i + 1] if word != "--hostname" else repo
        i += 2
        continue
    if word.startswith(("-R=", "--repo=")):
        repo = word.split("=", 1)[1]
    elif not word.startswith("--hostname="):
        rest.append(word)
    i += 1
repo = repo or os.environ.get("GH_REPO")
context = ["--repo", repo] if repo else []

def gh(*args, context=context):
    code = subprocess.run(["gh", *args, *context]).returncode
    if code:
        sys.exit(code)

if rest[:1] == ["api"]:
    args, method = rest[1:], None
    for index, word in enumerate(args):
        if word == "-X":
            method = args[index + 1]
            del args[index:index + 2]
            break
        if word.startswith("-X="):
            method = word[3:]
            del args[index]
            break
    if args and args[0].upper() in ("GET", "HEAD", "POST", "PATCH", "PUT", "DELETE"):
        method = args.pop(0)
    gh("api", args.pop(0), "--method", (method or "GET").upper(), *args)
elif rest[:2] == ["issue", "subissue"] and rest[2:3] in (["add"], ["remove"]):
    gh("api", "graphql", "-f", LOOKUP, context=[])
    name = "addSubIssue" if rest[2] == "add" else "removeSubIssue"
    gh("api", "graphql", "-f", "query=mutation { %s(input: {}) { clientMutationId } }" % name, context=[])
elif rest[:1] == ["issue"] and ("--type" in rest or "--no-type" in rest):
    if "--type" in rest:
        gh("api", "graphql", "-f", TYPES, context=[])
        del rest[rest.index("--type"):rest.index("--type") + 2]
    else:
        rest.remove("--no-type")
    gh(*rest)
    gh("api", "graphql", "-f", "id=I_1", "-f", TYPE_MUTATION, context=[])
elif rest[:2] == ["issue", "transfer"]:
    gh("issue", "transfer", rest[2], rest[rest.index("--to-repo") + 1])
else:
    if rest[:1] == ["issue"] and rest[1:2] in (["close"], ["reopen"], ["lock"], ["unlock"], ["pin"], ["unpin"]):
        gh("issue", "view", rest[2], "--json", "state")
    gh(*rest)
""".replace("AXI_CONSTANTS", repr((LOOKUP, TYPES, TYPE_MUTATION)))


@pytest.fixture
def home(tmp_path):
    home = tmp_path / "home"
    real = home / ".local/share/crewship/tools/gh/2.0.0/x86_64/gh_2.0.0/bin/gh"
    real.parent.mkdir(parents=True)
    real.write_text(STUB)
    real.chmod(0o755)
    provisions.install_gh_guard(home, real)
    axi = tmp_path / "packages/gh-axi/dist/bin/gh-axi.js"
    axi.parent.mkdir(parents=True)
    axi.write_text(AXI)
    axi.chmod(0o755)
    provisions.install_gh_guard(home, axi, "gh-axi")
    (tmp_path / "work").mkdir()
    return home


@pytest.fixture
def run(home, tmp_path):
    calls, starts = tmp_path / "calls.jsonl", tmp_path / "axi-starts.jsonl"
    base = {
        key: value for key, value in os.environ.items()
        if not key.startswith(("CREWSHIP_GITHUB_", "GH_"))
    }
    base["PATH"] = f"{home / '.local/bin'}:{base['PATH']}"
    base["HOME"] = str(home)
    base["GH_STUB_CALLS"] = str(calls)
    base["GH_NO_CACHE"] = "1"
    base["AXI_STARTS"] = str(starts)

    def run(script, *, contract=CONTRACT, approved=None, stdin=None, **extra):
        env = {**base, **extra}
        if contract:
            env["CREWSHIP_GITHUB_REPO"] = contract
        if approved:
            env["CREWSHIP_GITHUB_APPROVED_REPO"] = approved
        calls.unlink(missing_ok=True)
        starts.unlink(missing_ok=True)
        result = subprocess.run(
            ["bash", "-c", script], cwd=tmp_path / "work", env=env, input=stdin,
            capture_output=True, text=True, timeout=30,
        )
        result.calls = [json.loads(line) for line in calls.read_text().splitlines()] if calls.exists() else []
        result.starts = [json.loads(line) for line in starts.read_text().splitlines()] if starts.exists() else []
        return result

    return run


def assert_blocked(result):
    assert result.calls == [], result.stderr
    assert result.starts == [], result.stderr
    assert result.returncode == 2
    assert "Blocked:" in result.stderr


def assert_ran(result, command, work):
    assert result.returncode == 0, result.stderr
    assert [call["argv"] for call in result.calls] == [shlex.split(command)]
    assert result.calls[0]["cwd"] == str(work)
    assert result.starts == []


def check(run, tmp_path, command, allowed, **options):
    result = run(f"gh {command}", **options)
    if allowed:
        assert_ran(result, command, tmp_path / "work")
    else:
        assert_blocked(result)


def axi(run, command, calls, **options):
    result = run(f"gh-axi {command}", **options)
    if calls is None:
        assert_blocked(result)
    else:
        assert result.returncode == 0, result.stderr
        assert result.starts == [shlex.split(command)]
        assert [call["argv"] for call in result.calls] == calls
    return result


@pytest.mark.parametrize("command,expected", [
    ("api -X GET repos/i098/sanctum/pulls", ["api", "--cache", "60s", "repos/i098/sanctum/pulls"]),
    ("api --method=get repos/i098/sanctum/pulls", ["api", "--cache", "60s", "repos/i098/sanctum/pulls"]),
    ("api -X GET repos/o/r/pulls -f state=open", ["api", "-X", "GET", "repos/o/r/pulls", "-f", "state=open"]),
    ("api -XGET repos/o/r/pulls -fstate=open", ["api", "-XGET", "repos/o/r/pulls", "-fstate=open"]),
    ("api --method GET repos/o/r/pulls -Fstate=open", ["api", "--method", "GET", "repos/o/r/pulls", "-Fstate=open"]),
    ("api repos/i098/sanctum/pulls -f state=open", ["api", "repos/i098/sanctum/pulls", "-f", "state=open"]),
    ("api -X PATCH repos/i098/sanctum/pulls/1 -f body=x", ["api", "-X", "PATCH", "repos/i098/sanctum/pulls/1", "-f", "body=x"]),
    ("pr list", ["pr", "list"]),
])
def test_plain_rest_reads_use_the_response_cache(run, command, expected):
    result = run(f"gh {command}", GH_NO_CACHE="", contract=None)
    assert result.returncode == 0, result.stderr
    assert [call["argv"] for call in result.calls] == [expected]


def test_both_commands_resolve_to_managed_wrappers(home, run):
    result = run("command -v gh gh-axi")
    assert result.stdout.split() == [str(home / ".local/bin/gh"), str(home / ".local/bin/gh-axi")]
    guard = home / ".local/share/crewship/gh-guard"
    assert (home / ".local/bin/gh-axi").resolve() == guard / "gh-axi"
    assert (guard / "gh-axi-real").resolve().name == "gh-axi.js"


def test_repository_reads_go_through_the_read_token_helper_and_writes_do_not(home, run, tmp_path):
    helper = home / ".local/bin/gh-read-token"
    seen = tmp_path / "helper-calls"
    helper.write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" >> {seen}\nshift\nexec "$@"\n')
    helper.chmod(0o755)
    assert run("gh api repos/o/r/pulls").returncode == 0
    assert run("gh api -X POST repos/o/r/labels -f name=x", contract="o/r").returncode == 0
    assert run("gh api user").returncode == 0
    real = home / ".local/share/crewship/gh-guard/gh-real"
    assert seen.read_text().splitlines() == [f"run {real.resolve()} api repos/o/r/pulls"]


def test_argv_cwd_env_stdin_and_status_pass_through(run, tmp_path):
    (tmp_path / "work/sub").mkdir()
    argv = ["issue", "create", "-R", CONTRACT, "--title", "two words", "--body", "$x 'q' \\n"]
    result = run(
        f"cd sub && gh {shlex.join(argv)}", stdin="piped input\n",
        GH_STUB_STDIN="1", GH_STUB_STATUS="7", GH_PROBE="kept",
    )
    assert result.returncode == 7
    assert result.calls == [{
        "argv": argv, "cwd": str(tmp_path / "work/sub"), "probe": "kept", "stdin": "piped input\n",
    }]


@pytest.mark.parametrize("name", ["gh", "gh-axi"])
def test_real_link_cannot_recurse_through_local_bin(home, run, name):
    real = home / f".local/share/crewship/gh-guard/{name}-real"
    real.unlink()
    real.symlink_to(home / f".local/bin/{name}")
    result = run(f"{name} issue list")
    assert result.returncode == 2
    assert (result.calls, result.starts) == ([], [])


def test_original_missing_target_incident_blocks(run):
    assert_blocked(run("gh-axi issue create --title incident --body regression"))


@pytest.mark.parametrize("script", [
    "cd /tmp && gh issue create --title incident",
    "bash <<< 'gh issue create --title incident'",
    "bash <<'EOF'\ngh issue create --title incident\nEOF",
    "cat <<'EOF' | bash\ngh-axi issue create --title incident\nEOF",
    'value="$(gh issue create --title incident)"',
    "value=`gh-axi issue create --title incident`",
    "eval 'gh issue create --title incident'",
    "bash -c 'gh-axi issue create --title incident'",
    "GH_REPO=i098/sanctum gh issue create --title incident",
    "gh issue create --title incident # -R i098/sanctum",
])
def test_missing_target_blocks_in_every_shell_form(run, script):
    result = run(script)
    assert (result.calls, result.starts) == ([], []), result.stderr
    assert "Blocked:" in result.stderr


@pytest.mark.parametrize("script", [
    "cd /tmp && gh issue create -R i098/sanctum --title incident",
    "bash <<< 'gh issue create -R i098/sanctum --title incident'",
    "bash <<'EOF'\ngh issue create --repo=i098/sanctum --title incident\nEOF",
    'value="$(gh issue create -R i098/sanctum --title incident)"',
    "eval 'gh issue create -R i098/sanctum --title incident'",
])
def test_explicit_target_runs_in_every_shell_form(run, script):
    result = run(script)
    assert result.returncode == 0, result.stderr
    assert len(result.calls) == 1
    assert result.calls[0]["argv"][:2] == ["issue", "create"]


@pytest.mark.parametrize("script", [
    "gh issue list -R i098/sanctum; gh issue create --title incident",
    "gh issue list -R i098/sanctum\nbash <<< 'gh issue create --title incident'",
    "gh api repos/i098/sanctum/issues && gh api -X POST 'repos/{owner}/{repo}/issues' -f title=x",
    "bash <<< 'gh-axi issue create --title incident'; gh issue list -R i098/sanctum",
])
def test_read_target_does_not_authorize_another_write(run, script):
    result = run(script)
    assert result.starts == []
    assert len(result.calls) == 1, result.stderr
    assert result.calls[0]["argv"][1] in {"list", "repos/i098/sanctum/issues"}
    assert "Blocked:" in result.stderr


@pytest.mark.parametrize("command,options,allowed", [
    ("issue create -R i098/sanctum --title x", {}, True),
    ("issue create -Ri098/sanctum --title x", {}, True),
    ("issue create -R upstream/firstmate --title x", {}, False),
    ("issue create -R upstream/firstmate --title x", {"approved": UPSTREAM}, True),
    ("issue create -R upstream/firstmate --title x", {"approved": "upstream/other"}, False),
    ("issue create -R upstream/firstmate --title x", {"contract": None}, True),
    ("issue create --title x", {"contract": None}, False),
    ("issue create -R upstream/firstmate -R i098/sanctum --title x", {}, True),
    ("issue create -R i098/sanctum -R upstream/firstmate --title x", {}, False),
])
def test_contract_and_approval(run, tmp_path, command, options, allowed):
    check(run, tmp_path, command, allowed, **options)


@pytest.mark.parametrize("text", [
    "-R upstream/firstmate", "--repo=i098/other", "https://github.com/upstream/firstmate/issues/2",
    "repos/upstream/firstmate/issues/2",
])
def test_title_body_and_comment_text_never_affect_targets(run, tmp_path, text):
    quoted = shlex.quote(text)
    check(run, tmp_path, f"issue create -R i098/sanctum --title {quoted} --body {quoted}", True)
    check(run, tmp_path, f"issue close 5 -R i098/sanctum -c {quoted}", True)
    check(run, tmp_path, f"issue create --title {quoted} --body {quoted}", False)
    check(run, tmp_path, f"issue close 5 -c {quoted}", False)


@pytest.mark.parametrize("command,options,allowed", [
    ("issue transfer 1 upstream/firstmate -R i098/sanctum", {}, False),
    ("issue transfer 1 upstream/firstmate -R i098/sanctum", {"approved": UPSTREAM}, True),
    ("issue transfer 1 i098/sanctum -R i098/sanctum", {}, True),
    ("issue develop 1 -R i098/sanctum --branch-repo upstream/firstmate --name x", {}, False),
    ("issue develop 1 -R i098/sanctum --branch-repo=upstream/firstmate", {"approved": UPSTREAM}, True),
    ("issue develop 1 -R i098/sanctum --branch-repo https://github.com/i098/sanctum", {}, True),
    ("issue develop 1 -R i098/sanctum --branch-repo upstream/firstmate --branch-repo i098/sanctum", {}, True),
    ("issue develop 1 -R i098/sanctum --branch-repo i098/sanctum --branch-repo upstream/firstmate", {}, False),
    ("issue develop 1 --list", {}, True),
    ("issue develop 1 -l", {}, True),
    ("issue develop 1 --list=false", {}, False),
    ("issue create --title x --help", {}, True),
    ("issue create --title x -h", {}, True),
    ("issue create --title x --help=true", {}, True),
    ("issue create --title x --help=false", {}, False),
])
def test_destinations_listing_and_help(run, tmp_path, command, options, allowed):
    check(run, tmp_path, command, allowed, **options)


@pytest.mark.parametrize("command,options,allowed", [
    ("issue edit https://github.com/i098/sanctum/issues/2 --title x", {}, True),
    ("issue edit https://github.com/i098/sanctum/issues/2 -R upstream/firstmate --title x", {}, True),
    ("issue edit https://github.com/upstream/firstmate/issues/2 -R i098/sanctum --title x", {"approved": UPSTREAM}, True),
    ("issue edit 1 2 -R i098/sanctum --title x", {}, True),
    ("issue edit 1 https://github.com/upstream/firstmate/issues/2 -R i098/sanctum --title x", {}, False),
    ("issue edit https://github.com/i098/sanctum/issues/2 http://github.com/upstream/firstmate/pull/3 --title x", {}, False),
    ("issue comment https://github.com/upstream/firstmate/issues/1 -R i098/sanctum --body x", {}, False),
    ("issue edit 1 -R i098/sanctum --add-blocked-by https://github.com/upstream/firstmate/issues/2", {}, False),
    ("issue edit 1 -R i098/sanctum --add-blocking 3,https://github.com/upstream/firstmate/issues/2", {}, False),
    ("issue edit 1 -R i098/sanctum --add-blocking https://github.com/i098/sanctum/issues/2", {}, True),
    ("issue edit 1 -R i098/sanctum --parent 2", {}, False),
    ("issue edit 1 -R i098/sanctum --remove-parent", {}, False),
    ("issue edit 1 -R i098/sanctum --parent 2", {"approved": "i098/other"}, False),
    ("issue edit 1 -R i098/sanctum --title x --remove-parent=false", {}, True),
])
def test_selectors_and_relationship_targets(run, tmp_path, command, options, allowed):
    check(run, tmp_path, command, allowed, **options)


@pytest.mark.parametrize("command,options,allowed", [
    ("api repos/upstream/firstmate/issues", {}, True),
    ("api -X GET repos/upstream/firstmate/issues -f page=1", {}, True),
    ("api repos/upstream/firstmate/issues -f title=x", {}, False),
    ("api repos/upstream/firstmate/issues -f title=x", {"approved": UPSTREAM}, True),
    ("api -X POST repos/upstream/firstmate/issues", {}, False),
    ("api --method=PATCH repos/upstream/firstmate/issues/1", {}, False),
    ("api -XDELETE repos/upstream/firstmate/issues/comments/1", {}, False),
    ("api -X POST repos/i098/sanctum/issues -f title=x", {}, True),
    ("api -X POST /repos/i098/sanctum/issues/1/comments -f body=x", {}, True),
    ("api 'repos/{owner}/{repo}/issues'", {}, True),
    ("api -X POST 'repos/{owner}/{repo}/issues' -f title=x", {}, False),
    ("api -X PATCH '$ENDPOINT' -f title=x", {}, False),
    ("api -X PATCH 'repos/{owner}/{repo}/pulls/42' -f body=x", {}, True),
    ("api -X POST repos/upstream/firstmate/pulls/42/comments -f body=x", {}, True),
    ("api -X POST 'repos/{owner}/{repo}/commits/abc/comments' -f body=x", {}, True),
    ("api -X PATCH https://api.github.com/repos/upstream/firstmate/comments/1 -f body=x", {}, True),
    ("api --unknown-flag -X POST repos/i098/sanctum/issues", {}, False),
])
def test_rest_api_methods_and_paths(run, tmp_path, command, options, allowed):
    check(run, tmp_path, command, allowed, **options)


@pytest.mark.parametrize("arguments", [
    "-X POST repos/i098/sanctum/issues/1/sub_issues -F sub_issue_id=123",
    "-X DELETE repos/i098/sanctum/issues/1/sub_issue -F sub_issue_id=123",
    "-X POST repos/i098/sanctum/issues/1/dependencies/blocked_by --input payload.json",
])
@pytest.mark.parametrize("approved", [None, CONTRACT, UPSTREAM])
def test_rest_relationship_ids_never_use_approval_as_a_target(run, tmp_path, arguments, approved):
    check(run, tmp_path, f"api {arguments}", False, approved=approved)


CREATE_ISSUE = 'query=mutation { createIssue(input: {repositoryId: "x"}) { clientMutationId } }'


@pytest.mark.parametrize("arguments,approved,allowed", [
    (f"--field {shlex.quote(CREATE_ISSUE)}", None, False),
    (f"-f {shlex.quote(CREATE_ISSUE)}", UPSTREAM, False),
    ("--input payload.json", None, False),
    ("--input payload.json", CONTRACT, False),
    ("-F query=@query.graphql", None, False),
    ("-f 'query=query { viewer { login } }'", None, True),
    ("-f 'query=mutation { mergePullRequest(input: {}) { clientMutationId } }'", None, True),
])
def test_graphql_issue_writes_and_opaque_input_are_blocked(run, tmp_path, arguments, approved, allowed):
    check(run, tmp_path, f"api graphql {arguments}", allowed, approved=approved)


def test_approved_upstream_write_ignores_unrelated_body_repository(run, tmp_path):
    check(
        run, tmp_path,
        "issue create -R upstream/firstmate --title fix "
        "--body 'See https://github.com/python/cpython/issues/1'",
        True, approved=UPSTREAM,
    )


@pytest.mark.parametrize("script,expected", [
    ("cat <<'EOF'\ngh-axi issue create --title example\nEOF", "gh-axi issue create --title example\n"),
    ("printf '%s' 'gh issue create --title example'", "gh issue create --title example"),
])
def test_printing_issue_examples_does_not_invoke_guard(run, script, expected):
    result = run(script)
    assert (result.returncode, result.stdout, result.calls) == (0, expected, [])


@pytest.mark.parametrize("command", [
    "issue view 1 --comments",
    "issue list --app x",
    "issue view 1 -R upstream/firstmate --comments",
])
def test_read_only_issue_flags_pass_to_real_gh(run, tmp_path, command):
    check(run, tmp_path, command, True)


@pytest.mark.parametrize("command", [
    "issue create -R i098/sanctum --future-option value --title incident",
    "issue edit 1 -R i098/sanctum --future-boolean --title incident",
])
def test_unknown_write_flags_still_block_before_real_gh(run, tmp_path, command):
    check(run, tmp_path, command, False)


@pytest.mark.parametrize("approved", [None, CONTRACT])
def test_lookup_does_not_authorize_opaque_graphql_mutation(run, tmp_path, approved):
    lookup = [
        "api", "graphql", "-f",
        'query=query { repository(owner: "i098", name: "sanctum") { parent: issue(number: 1) { id number } c0: issue(number: 2) { id number } } }',
    ]
    mutation = [
        "api", "graphql", "-f",
        'query=mutation { addSubIssue(input: { issueId: "I_parent", subIssueId: "I_child" }) { subIssue { number } } }',
    ]
    script = shlex.join(["gh", *lookup]) + "; " + shlex.join(["gh", *mutation])
    result = run(script, approved=approved)
    assert result.returncode == 2
    assert [call["argv"] for call in result.calls] == [lookup]
    assert all(call["cwd"] == str(tmp_path / "work") for call in result.calls)
    assert "Blocked:" in result.stderr


AXI_WRITES = [
    "issue create --title x", "issue edit 1 --title x", "issue comment 1 --body x", "issue close 1",
    "issue reopen 1", "issue delete 1", "issue lock 1", "issue unlock 1", "issue pin 1", "issue unpin 1",
    "issue transfer 1 --to-repo i098/sanctum", "issue subissue add 1 2", "issue subissue remove 1 2",
    "issue create --title x --type Bug", "issue edit 1 --type Bug", "issue edit 1 --no-type",
]


@pytest.mark.parametrize("command", AXI_WRITES)
@pytest.mark.parametrize("target,env", [
    ("", {}),
    ("", {"GH_REPO": CONTRACT}),
    ("-R upstream/firstmate", {}),
    ("--repo=upstream/firstmate", {}),
    ("-R=upstream/firstmate", {"GH_REPO": CONTRACT}),
    ("-R i098/sanctum -R upstream/firstmate", {}),
    ("--repo i098/sanctum --repo=upstream/firstmate", {}),
])
def test_gh_axi_writes_without_matching_repo_flag_block_before_real_gh_axi(run, command, target, env):
    axi(run, f"{command} {target}", None, approved=CONTRACT, **env)


@pytest.mark.parametrize("command", [
    "issue close https://github.com/i098/sanctum/issues/1",
    "issue create -R i098/sanctum --title x --body --repo upstream/firstmate",
    "issue create -R i098/sanctum --title x --body --repo=upstream/firstmate",
    "issue comment 1 -R i098/sanctum --body -R upstream/firstmate",
    "issue close 1 -R i098/sanctum --comment -R=upstream/firstmate",
    "issue create -R '' --title x",
    "issue transfer 1 -R i098/sanctum",
    "issue transfer 1 -R i098/sanctum --to-repo upstream/firstmate",
    "issue transfer 1 -R i098/sanctum --to-repo upstream/firstmate --to-repo i098/sanctum",
    "issue create --title x --version",
    "issue create --title x -h",
    "issue create --title x --help=true",
])
def test_gh_axi_hidden_or_wrong_targets_block_before_real_gh_axi(run, command):
    axi(run, command, None, GH_REPO=CONTRACT)


@pytest.mark.parametrize("command,calls,env", [
    ("issue create -R i098/sanctum --title x", [["issue", "create", "--title", "x", *R]], {}),
    ("issue create -R upstream/firstmate -R i098/sanctum --title x", [["issue", "create", "--title", "x", *R]], {}),
    ("issue edit 1 --repo=i098/sanctum --title x", [["issue", "edit", "1", "--title", "x", *R]], {}),
    ("issue comment 1 -R=i098/sanctum --body x", [["issue", "comment", "1", "--body", "x", *R]], {}),
    ("issue delete 1 -R i098/sanctum", [["issue", "delete", "1", *R]], {"GH_REPO": UPSTREAM}),
    ("issue transfer 1 -R i098/sanctum --to-repo i098/sanctum --to-repo upstream/firstmate",
     [["issue", "transfer", "1", CONTRACT, *R]], {}),
    *[(f"issue {op} 1 -R i098/sanctum",
       [["issue", "view", "1", "--json", "state", *R], ["issue", op, "1", *R]], {"GH_REPO": UPSTREAM})
      for op in ("close", "reopen", "lock", "unlock", "pin", "unpin")],
])
def test_gh_axi_explicit_contract_writes_reach_real_gh_axi(run, command, calls, env):
    axi(run, command, calls, **env)


GRAPHQL_PATHS = [
    "issue subissue add 1 2", "issue subissue remove 1 2",
    "issue create --title x --type Bug", "issue edit 1 --type Bug", "issue edit 1 --no-type",
]


@pytest.mark.parametrize("command", GRAPHQL_PATHS)
@pytest.mark.parametrize("approved", [None, CONTRACT, "i098/other", UPSTREAM])
def test_gh_axi_internal_graphql_paths_stop_before_any_read(run, command, approved):
    axi(run, f"{command} -R i098/sanctum", None, approved=approved)


def test_gh_axi_upstream_writes_need_matching_approval(run):
    command = "issue transfer 1 -R i098/sanctum --to-repo upstream/firstmate"
    axi(run, command, None, approved="upstream/other")
    axi(run, command, [["issue", "transfer", "1", UPSTREAM, *R]], approved=UPSTREAM)
    axi(run, "issue subissue add 1 2 -R upstream/firstmate", None, approved=CONTRACT)
    axi(
        run, "issue subissue add 1 2 -R upstream/firstmate",
        None, approved=UPSTREAM,
    )
    axi(
        run, "issue create -R upstream/firstmate --title fix --body 'See https://github.com/python/cpython/issues/1'",
        [["issue", "create", "--title", "fix", "--body", "See https://github.com/python/cpython/issues/1",
          "--repo", UPSTREAM]],
        approved=UPSTREAM,
    )


@pytest.mark.parametrize("text", [
    "-R upstream/firstmate", "https://github.com/upstream/firstmate/issues/2", "repos/upstream/firstmate/issues/2",
])
def test_gh_axi_body_repository_text_is_ignored(run, text):
    axi(
        run, f"issue create -R i098/sanctum --title x --body {shlex.quote(text)}",
        [["issue", "create", "--title", "x", "--body", text, *R]],
    )
    axi(run, f"issue create --title x --body {shlex.quote(text)}", None)


@pytest.mark.parametrize("command,env", [
    ("api POST repos/upstream/firstmate/issues --field title=x", {}),
    ("api post repos/upstream/firstmate/issues --field title=x", {}),
    ("api -X POST repos/upstream/firstmate/issues --field title=x", {}),
    ("api -X=PATCH repos/upstream/firstmate/issues/1 --field title=x", {}),
    ("api DELETE repos/upstream/firstmate/issues/comments/1", {}),
    ("api POST 'repos/{owner}/{repo}/issues' --field title=x", {}),
    ("api POST 'repos/{owner}/{repo}/issues' --field title=x", {"GH_REPO": CONTRACT}),
    ("api POST repos/i098/sanctum/issues/1/sub_issues --field sub_issue_id=1", {}),
    (f"api graphql --field {shlex.quote(CREATE_ISSUE)}", {}),
    ("api graphql --input payload.json", {}),
])
def test_gh_axi_api_writes_block_before_real_gh_axi(run, command, env):
    axi(run, command, None, **env)


@pytest.mark.parametrize("command,call,approved", [
    ("api repos/upstream/firstmate/issues --field page=1",
     ["api", "repos/upstream/firstmate/issues", "--method", "GET", "--field", "page=1"], None),
    ("api GET repos/upstream/firstmate/issues", ["api", "repos/upstream/firstmate/issues", "--method", "GET"], None),
    ("api POST repos/i098/sanctum/issues --field title=x",
     ["api", "repos/i098/sanctum/issues", "--method", "POST", "--field", "title=x"], None),
    ("api -X POST /repos/i098/sanctum/issues/1/comments --field body=x",
     ["api", "/repos/i098/sanctum/issues/1/comments", "--method", "POST", "--field", "body=x"], None),
    ("api PATCH repos/upstream/firstmate/pulls/1 --field body=x",
     ["api", "repos/upstream/firstmate/pulls/1", "--method", "PATCH", "--field", "body=x"], None),
    ("api graphql --field 'query=query { viewer { login } }'",
     ["api", "graphql", "--method", "GET", "--field", "query=query { viewer { login } }"], None),
    ("api POST repos/upstream/firstmate/issues --field title=x",
     ["api", "repos/upstream/firstmate/issues", "--method", "POST", "--field", "title=x"], UPSTREAM),
])
def test_gh_axi_api_reads_and_matching_writes_reach_real_gh_axi(run, command, call, approved):
    axi(run, command, [call], approved=approved)


@pytest.mark.parametrize("command,calls,env", [
    ("issue list", [["issue", "list"]], {}),
    ("issue list", [["issue", "list", "--repo", UPSTREAM]], {"GH_REPO": UPSTREAM}),
    ("issue view 1 -R upstream/firstmate --comments", [["issue", "view", "1", "--comments", "--repo", UPSTREAM]], {}),
    ("issue subissue list 1", [["issue", "subissue", "list", "1"]], {}),
    ("pr view 42", [["pr", "view", "42"]], {}),
    ("pr comment 42 --body x", [["pr", "comment", "42", "--body", "x"]], {}),
    ("--help", [], {}),
    ("--version", [], {}),
    ("issue create --title x --help", [], {}),
    ("issue subissue add 1 2 --help", [], {}),
])
def test_gh_axi_reads_and_bare_help_reach_real_gh_axi(run, command, calls, env):
    axi(run, command, calls, **env)


@pytest.mark.parametrize("command", ["issue create --title incident", "issue edit 1 --title incident"])
@pytest.mark.parametrize("flags", [
    "--type Bug --type ''",
    "--type=Bug --type=",
    "--type Bug --type=",
    "--type '' --type Bug",
    "--type=",
])
@pytest.mark.parametrize("approved", [None, CONTRACT, UPSTREAM])
def test_every_type_flag_is_blocked_before_gh_axi_starts(run, command, flags, approved):
    axi(run, f"{command} -R i098/sanctum {flags}", None, approved=approved)


BOARD_STUB = f"#!{sys.executable}\n" + r"""
import json, os, sys
from pathlib import Path
calls = Path(os.environ["BOARD_STUB_CALLS"])
argv = sys.argv[1:]
with calls.open("a") as log:
    log.write(json.dumps(argv) + "\n")
args = argv[1:]
state = Path(os.environ["BOARD_STUB_STATE"])
item = json.loads(state.read_text()) if state.exists() else None
path = args[2] if args[0] == "-X" else args[0]
if path == "users/i098":
    answer = {"type": "User"}
elif path.endswith("/fields?per_page=100"):
    options = [{"id": f"option-{name}", "name": {"raw": name}} for name in ("Queued", "In progress", "In review", "Done")]
    answer = [[{"id": 9, "name": "Status", "data_type": "single_select", "options": options}]]
elif path.endswith("/items?per_page=100"):
    answer = [[item]] if item else [[]]
elif path.endswith("/items"):
    item = {"id": 101, "content_type": "Issue", "content": {"url": "https://api.github.com/repos/i098/sanctum/issues/1"}}
    state.write_text(json.dumps(item))
    answer = {"id": item["id"]}
elif "/items/" in path:
    item["status"] = args[-1].removeprefix("fields[][value]=option-")
    state.write_text(json.dumps(item))
    answer = {}
elif path.endswith("/issues"):
    answer = {"number": 1}
else:
    answer = {}
print(json.dumps(answer))
"""


def rendered_board_service(home, repo):
    """The github-board unit's PATH and command as nix/home/agents.nix writes them, with the board's repo and
    project 3 filled in and python3 from this interpreter."""
    text = (ROOT / "nix/home/agents.nix").read_text()
    unit = text[text.index("github-board = {"):]
    path = re.search(r'Environment = \[ "PATH=([^"]+)" \];', unit).group(1)
    exec_start = re.search(r'ExecStart = "(.+)";\n', unit).group(1)
    exec_start = (
        exec_start.replace("${pkgs.python3}/bin/python3", sys.executable)
        .replace('\\"${firstmateDir}\\"', str(home / "Dev/firstmate"))
        .replace("${doc.github_board.repo}", repo)
        .replace("${toString doc.github_board.project}", "3")
    )
    assert "${" not in exec_start, exec_start
    return {"PATH": path.replace("%h", str(home))}, shlex.split(exec_start.replace("%h", str(home)))


def test_the_rendered_board_service_syncs_its_repo_through_the_guard(tmp_path):
    home = tmp_path / "home"
    real = home / ".local/share/crewship/tools/gh/2.0.0/bin/gh"
    real.parent.mkdir(parents=True)
    real.write_text(BOARD_STUB)
    real.chmod(0o755)
    env, command = rendered_board_service(home, CONTRACT)
    assert env["PATH"].split(":")[0] == str(home / ".local/bin")
    provisions.install_gh_guard(home, real)
    assert command[1] == str(home / ".local/bin/github-board.py")
    shutil.copy(ROOT / "blueprint/maintenance/github-board.py", command[1])
    calls = tmp_path / "board-calls.jsonl"
    env.update(HOME=str(home), GH_NO_CACHE="1", BOARD_STUB_CALLS=str(calls), BOARD_STUB_STATE=str(tmp_path / "project-item.json"))
    firstmate = Path(command[2])
    (firstmate / "data").mkdir(parents=True)
    (firstmate / "state").mkdir()
    state = home / ".local/state/github-board/state.json"

    def sync(section):
        (firstmate / "data/backlog.md").write_text(f"## {section}\n- [ ] a - work a (repo: r)\n")
        calls.unlink(missing_ok=True)
        result = subprocess.run([sys.executable, *command[1:]], env=env, capture_output=True, text=True, timeout=60)
        assert result.returncode == 0, result.stderr
        made = [json.loads(line) for line in calls.read_text().splitlines()]
        project_writes = [call for call in made if "/projectsV2/" in " ".join(call) and ("-X" in call or "-f" in call)]
        assert project_writes[-1] == [
            "api", "-X", "PATCH", "users/i098/projectsV2/3/items/101",
            "-F", "fields[][id]=9", "-f", f"fields[][value]=option-{section if section == 'Done' else 'In progress'}",
        ]
        assert not any("graphql" in call for call in made)
        return made, json.loads(state.read_text())

    made, saved = sync("In flight")
    assert made[0][:2] == ["api", f"repos/{CONTRACT}/issues"]
    assert saved["items"]["a"] == {"issue": 1, "status": "In progress", "posted": 0}

    made, saved = sync("Done")
    assert ["api", "-X", "PATCH", f"repos/{CONTRACT}/issues/1", "-f", "state=closed"] in made
    assert saved == {"repo": CONTRACT, "project": 3,
                     "items": {"a": {"issue": 1, "status": "Done", "posted": 0}}}

    calls.unlink()
    blocked = subprocess.run(
        ["gh", "api", "graphql", "-f", "query=mutation { addProjectV2ItemById(input: {}) { clientMutationId } }"],
        env={**env, "CREWSHIP_GITHUB_APPROVED_REPO": CONTRACT}, capture_output=True, text=True, timeout=30,
    )
    assert blocked.returncode == 2 and "Blocked:" in blocked.stderr
    assert not calls.exists()


@pytest.mark.parametrize("flags", [
    "--no-type --no-type=false",
    "--no-type=false --no-type",
    "--no-type --no-type=0",
    "--no-type --no-type=f",
])
@pytest.mark.parametrize("approved", [None, CONTRACT, UPSTREAM])
def test_literal_no_type_cannot_be_cancelled_before_gh_axi_starts(run, flags, approved):
    axi(run, f"issue edit 1 -R i098/sanctum --title renamed {flags}", None, approved=approved)


@pytest.mark.skipif(shutil.which("bun") is None, reason="needs bun")
def test_process_guard_keeps_original_eval_json_matching():
    code = f"""
import extension from {json.dumps(str(ROOT / "blueprint/config/omp-no-pattern-kill.ts"))};
let handler;
extension({{ on: (_event, callback) => {{ handler = callback; }} }});
const result = await handler({{
    toolName: "eval", input: {{ code: 'import os\\nkillall = "example"' }}
}});
console.log(JSON.stringify(result));
"""
    result = subprocess.run(["bun", "-e", code], capture_output=True, text=True, check=True)
    assert json.loads(result.stdout) == {}


class Download(io.BytesIO):
    def __init__(self, body, url="https://downloads.example.test/tool"):
        super().__init__(body)
        self.url = url

    def geturl(self):
        return self.url


def gh_release(monkeypatch, version):
    archive = io.BytesIO()
    payload = f"#!/bin/sh\nprintf 'gh {version} %s\\n' \"$*\"\n".encode()
    with tarfile.open(fileobj=archive, mode="w:gz") as stream:
        member = tarfile.TarInfo(f"gh_{version}_linux_amd64/bin/gh")
        member.size, member.mode = len(payload), 0o755
        stream.addfile(member, io.BytesIO(payload))
    body = archive.getvalue()
    monkeypatch.setattr(provisions.urllib.request, "urlopen", lambda *a, **k: Download(body))
    return {
        "version": version,
        "assets": {
            "linux-x86_64": {
                "url": "https://downloads.example.test/gh.tar.gz",
                "sha256": hashlib.sha256(body).hexdigest(),
                "format": "tar",
                "binaries": provisions.GITHUB_LATEST["gh"][3],
            }
        },
    }


def native_gh(home, version):
    tools = home / ".local/share/crewship/tools/gh"
    return tools / version / "linux-x86_64" / f"gh_{version}_linux_amd64/bin/gh"


def assert_guarded(home, version):
    guard = home / ".local/share/crewship/gh-guard"
    command = home / ".local/bin/gh"
    assert command.is_symlink() and command.resolve() == guard / "gh"
    assert Path(os.readlink(guard / "gh-real")) == native_gh(home, version)
    answer = subprocess.run([command, "--version"], capture_output=True, text=True, check=True)
    assert answer.stdout.strip() == f"gh {version} --version"
    blocked = subprocess.run(
        [command, "issue", "create", "--title", "incident"], capture_output=True, text=True
    )
    assert blocked.returncode == 2
    assert "explicit repository target" in blocked.stderr


def test_gh_installs_behind_the_guard_and_an_upgrade_keeps_it(tmp_path, monkeypatch):
    for version in ("1.0.0", "2.0.0"):
        spec = gh_release(monkeypatch, version)
        assert provisions.install_asset(tmp_path, "gh", spec, "linux-x86_64")
        assert_guarded(tmp_path, version)
        assert not provisions.install_asset(tmp_path, "gh", spec, "linux-x86_64")


def test_gh_guard_replaces_the_old_managed_link_to_the_native_gh(tmp_path, monkeypatch):
    spec = gh_release(monkeypatch, "1.0.0")
    assert provisions.install_asset(tmp_path, "gh", spec, "linux-x86_64")
    native = native_gh(tmp_path, "1.0.0")
    shipped = native.read_bytes()
    command = tmp_path / ".local/bin/gh"
    command.unlink()
    command.symlink_to(native)
    assert provisions.install_asset(tmp_path, "gh", spec, "linux-x86_64")
    assert_guarded(tmp_path, "1.0.0")
    assert native.read_bytes() == shipped


def test_unmanaged_gh_is_preserved(tmp_path, monkeypatch):
    command = tmp_path / ".local/bin/gh"
    command.parent.mkdir(parents=True)
    command.write_bytes(b"user-owned")
    with pytest.raises(ValueError, match="unmanaged command"):
        provisions.install_asset(tmp_path, "gh", gh_release(monkeypatch, "1.0.0"), "linux-x86_64")
    assert not command.is_symlink() and command.read_bytes() == b"user-owned"


def test_an_updated_gh_wrapper_source_is_installed_once(tmp_path, monkeypatch):
    source = tmp_path / "source/gh"
    source.parent.mkdir()
    source.write_bytes(provisions.GH_GUARD_SOURCE.read_bytes())
    monkeypatch.setattr(provisions, "GH_GUARD_SOURCE", source)
    spec = gh_release(monkeypatch, "1.0.0")
    assert provisions.install_asset(tmp_path, "gh", spec, "linux-x86_64")
    source.write_text("#!/bin/sh\nprintf 'updated wrapper\\n'\nexit 7\n")
    assert provisions.install_gh_guard(tmp_path, native_gh(tmp_path, "1.0.0"))
    result = subprocess.run(
        [tmp_path / ".local/bin/gh", "--version"], capture_output=True, text=True
    )
    assert (result.returncode, result.stdout) == (7, "updated wrapper\n")
    assert not provisions.install_gh_guard(tmp_path, native_gh(tmp_path, "1.0.0"))


def gh_axi_package(home, version):
    destination = home / ".local/share/crewship/gh-axi" / version
    root = destination / "node_modules/gh-axi"
    (root / "bin").mkdir(parents=True)
    (root / "package.json").write_text(json.dumps({"version": version, "bin": {"gh-axi": "bin/gh-axi.js"}}))
    entry = root / "bin/gh-axi.js"
    entry.write_text(f"#!/bin/sh\ntouch \"$0.started\"\nprintf 'gh-axi {version} %s\\n' \"$*\"\n")
    entry.chmod(0o755)
    return destination, entry


def assert_axi_guarded(home, entry, version):
    guard = home / ".local/share/crewship/gh-guard"
    command = home / ".local/bin/gh-axi"
    assert command.is_symlink() and command.resolve() == guard / "gh-axi"
    assert Path(os.readlink(guard / "gh-axi-real")) == entry.resolve()
    environment = {k: v for k, v in os.environ.items() if k != "GH_REPO"}
    blocked = subprocess.run(
        [command, "issue", "create", "--title", "incident"],
        capture_output=True, text=True, env=environment,
    )
    assert blocked.returncode != 0 and not Path(f"{entry}.started").exists()
    answer = subprocess.run([command, "--version"], capture_output=True, text=True, env=environment)
    assert answer.stdout.strip() == f"gh-axi {version} --version"


def test_gh_axi_installs_behind_the_guard_and_an_upgrade_keeps_it(tmp_path):
    for version in ("1.0.0", "2.0.0"):
        destination, entry = gh_axi_package(tmp_path, version)
        assert provisions.link_package_bins(tmp_path, destination, ["gh-axi"])
        assert_axi_guarded(tmp_path, entry, version)
        Path(f"{entry}.started").unlink()
        assert not provisions.link_package_bins(tmp_path, destination, ["gh-axi"])
    assert not (tmp_path / ".local/bin/gh").exists()


def test_gh_axi_guard_replaces_the_old_managed_link(tmp_path):
    destination, entry = gh_axi_package(tmp_path, "1.0.0")
    command = tmp_path / ".local/bin/gh-axi"
    command.parent.mkdir(parents=True)
    command.symlink_to(entry)
    assert provisions.link_package_bins(tmp_path, destination, ["gh-axi"])
    assert_axi_guarded(tmp_path, entry, "1.0.0")


def test_unmanaged_gh_axi_is_preserved(tmp_path):
    destination, _ = gh_axi_package(tmp_path, "1.0.0")
    command = tmp_path / ".local/bin/gh-axi"
    command.parent.mkdir(parents=True)
    command.write_bytes(b"user-owned")
    with pytest.raises(ValueError, match="unmanaged command"):
        provisions.link_package_bins(tmp_path, destination, ["gh-axi"])
    assert not command.is_symlink() and command.read_bytes() == b"user-owned"


def test_an_updated_gh_axi_wrapper_source_is_installed_once(tmp_path, monkeypatch):
    source = tmp_path / "source/gh"
    source.parent.mkdir()
    source.write_bytes(provisions.GH_GUARD_SOURCE.read_bytes())
    monkeypatch.setattr(provisions, "GH_GUARD_SOURCE", source)
    destination, entry = gh_axi_package(tmp_path, "1.0.0")
    assert provisions.link_package_bins(tmp_path, destination, ["gh-axi"])
    source.write_text("#!/bin/sh\nprintf 'updated wrapper\\n'\nexit 7\n")
    assert provisions.install_gh_guard(tmp_path, entry, "gh-axi")
    result = subprocess.run([tmp_path / ".local/bin/gh-axi"], capture_output=True, text=True)
    assert (result.returncode, result.stdout) == (7, "updated wrapper\n")
    assert not provisions.install_gh_guard(tmp_path, entry, "gh-axi")


def test_gh_guard_rejects_other_names(tmp_path):
    with pytest.raises(ValueError, match="unsupported guarded command"):
        provisions.install_gh_guard(tmp_path, tmp_path / "tool", "tool")


@pytest.mark.parametrize("operation", ["create", "new"])
@pytest.mark.parametrize("parent,approved,allowed", [
    ("https://github.com/i098/other/issues/1", None, False),
    ("http://github.com/i098/other/issues/1", None, False),
    ("https://github.com/i098/other/issues/1", "i098/other", True),
    ("https://github.com/i098/sanctum/issues/1", None, True),
    ("1", None, True),
])
def test_new_issue_parent_targets_are_checked(run, tmp_path, operation, parent, approved, allowed):
    check(
        run, tmp_path,
        f"issue {operation} -R {CONTRACT} --title x --body y --parent {parent}",
        allowed, approved=approved,
    )


@pytest.mark.parametrize("command", ["issue create", "issue edit 1"])
@pytest.mark.parametrize("flags", [
    "--title --type Bug --body x", "--title --no-type --body x",
    "--title x --type=Bug", "--title x --type Bug --type ''",
])
@pytest.mark.parametrize("approved", [None, CONTRACT, UPSTREAM])
def test_hidden_type_operations_never_start_gh_axi(run, command, flags, approved):
    axi(run, f"{command} -R {CONTRACT} {flags}", None, approved=approved)


@pytest.mark.parametrize("repo", [
    "https://github.com/i098/sanctum", "http://github.com/i098/sanctum",
    "i098/sanctum/", "github.com/i098/sanctum",
])
@pytest.mark.parametrize("command", ["issue close 1", "issue list", "api repos/i098/sanctum/issues"])
def test_gh_axi_rejects_nonliteral_repository_flags(run, command, repo):
    result = axi(run, f"{command} --repo {repo}", None)
    assert "literal owner/repo" in result.stderr


@pytest.mark.parametrize("cli", ["gh", "gh-axi"])
@pytest.mark.parametrize("operation", [
    "createIssue", "updateIssue", "closeIssue", "addComment", "deleteIssueComment",
    "addProjectV2ItemById", "updateProjectV2ItemFieldValue",
])
def test_graphql_issue_mutations_are_blocked_even_with_approval(run, cli, operation):
    field = shlex.quote(f'query=mutation {{ {operation}(input: {{id: "upstream-node"}}) {{ clientMutationId }} }}')
    flag = "-f" if cli == "gh" else "--field"
    result = run(f"{cli} api graphql {flag} {field}", approved=CONTRACT)
    assert_blocked(result)
    assert "Approval cannot replace an unresolved target" in result.stderr


@pytest.mark.parametrize("pinned", [True, False])
def test_image_release_check_follows_guard_to_the_pinned_release(tmp_path, pinned):
    """Intent: the image check follows gh-axi through its guard to the release nix/pkgs/pins.json pins."""
    pins = json.loads((ROOT / "nix/pkgs/pins.json").read_text())["tools"]
    store, home = tmp_path / "store", tmp_path / "home"
    bin_dir = home / ".local/bin"
    bin_dir.mkdir(parents=True)

    def package(name, version):
        tool = store / f"hash-{name}-{version}/bin/{name}"
        tool.parent.mkdir(parents=True)
        tool.write_text(f"#!/bin/sh\necho '{name} {version}'\n")
        tool.chmod(0o755)
        return tool

    for name in ("gh", "no-mistakes", "treehouse", "gws", "rtk", "nvim", "omp"):
        (bin_dir / name).symlink_to(package(name, pins[name]["version"]))
    real = package("gh-axi", pins["gh-axi"]["version"] if pinned else "0.0.1")
    guard = store / "hash-gh-axi-guard/share/crewship/gh-guard"
    guard.mkdir(parents=True)
    shutil.copy(ROOT / "blueprint/maintenance/gh", guard / "gh-axi")
    (guard / "gh-axi-real").symlink_to(real)
    (bin_dir / "gh-axi").symlink_to(guard / "gh-axi")
    result = subprocess.run(
        ["bash", str(ROOT / "tests/container-smoke.sh"), "--in-container", "--only", "pinned-releases"],
        env={**os.environ, "HOME": str(home), "CREWSHIP_IMAGE": "test", "CREWSHIP_ROOT": str(ROOT),
             "NIX_STORE_DIR": str(store)},
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == (0 if pinned else 1), result.stdout + result.stderr
    if not pinned:
        assert "gh-axi guard runs" in result.stdout
