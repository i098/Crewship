"""Patch layer: a patch for a file the checkout lacks is skipped; the rest apply (#1695)."""

import subprocess
from pathlib import Path

from system_path import system_path

SCRIPT = Path(__file__).parents[1] / "scripts/firstmate-patch-layer.sh"
ENV = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null", "PATH": f"{system_path()}:/usr/local/bin"}


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True, env=ENV).stdout


def make_patch(repo, patch_dir, name, path, text):
    (repo / path).parent.mkdir(exist_ok=True)
    (repo / path).write_text(text)
    git(repo, "add", path)
    out = git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "diff", "--cached", "--binary")
    git(repo, "reset", "-q", "--hard")
    (patch_dir / name).write_text(
        "From 0000000000000000000000000000000000000000 Mon Sep 17 00:00:00 2001\n"
        "From: T <t@t>\nDate: Mon, 1 Jan 2024 00:00:00 +0000\nSubject: [PATCH] " + name + "\n\n---\n" + out
    )


def run(mode, repo, patch_dir):
    return subprocess.run(
        ["bash", str(SCRIPT), mode, str(repo), "HEAD", str(patch_dir)], capture_output=True, text=True, env=ENV
    )


def test_missing_file_patch_is_skipped(tmp_path):
    repo, patches = tmp_path / "repo", tmp_path / "patches"
    repo.mkdir()
    patches.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "have.txt").write_text("one\n")
    git(repo, "add", ".")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init")
    # the "missing" file exists only while the patch is built
    (repo / "gone.txt").write_text("a\n")
    git(repo, "add", "gone.txt")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "gone")
    (repo / "gone.txt").write_text("b\n")
    out = git(repo, "diff", "--binary")
    (patches / "0002-gone.patch").write_text(
        "From 0000000000000000000000000000000000000000 Mon Sep 17 00:00:00 2001\n"
        "From: T <t@t>\nDate: Mon, 1 Jan 2024 00:00:00 +0000\nSubject: [PATCH] gone\n\n---\n" + out
    )
    git(repo, "reset", "-q", "--hard", "HEAD~1")
    make_patch(repo, patches, "0001-have.patch", "have.txt", "two\n")

    r = run("apply", repo, patches)
    assert r.returncode == 0, r.stderr
    assert "skip 0002-gone.patch: gone.txt is not in this checkout" in r.stdout
    assert "applied: 0001-have.patch" in r.stdout
    assert (repo / "have.txt").read_text() == "two\n"
    assert run("verify", repo, patches).returncode == 0


def test_create_only_patch_applies(tmp_path):
    repo, patches = tmp_path / "repo", tmp_path / "patches"
    repo.mkdir()
    patches.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "have.txt").write_text("one\n")
    git(repo, "add", ".")
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init")
    (repo / "new1.txt").write_text("a\n")
    (repo / "new2.txt").write_text("b\n")
    git(repo, "add", "new1.txt", "new2.txt")
    out = git(repo, "diff", "--cached", "--binary")
    git(repo, "reset", "-q", "--hard")
    (patches / "0001-new.patch").write_text(
        "From 0000000000000000000000000000000000000000 Mon Sep 17 00:00:00 2001\n"
        "From: T <t@t>\nDate: Mon, 1 Jan 2024 00:00:00 +0000\nSubject: [PATCH] new\n\n---\n" + out
    )

    r = run("apply", repo, patches)
    assert r.returncode == 0, r.stderr
    assert "skip" not in r.stdout
    assert "applied: 0001-new.patch" in r.stdout
    assert r.stdout.rstrip().endswith("changed")
