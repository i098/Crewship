import errno
import importlib.util
import json
import os
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "instructions", Path(__file__).parents[1] / "scripts/instructions.py"
)
instructions = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(instructions)

BEGIN, END = instructions.BEGIN, instructions.END
CLAUDE, OMP, CODEX = (instructions.CLAUDE, instructions.OMP, instructions.CODEX)


@pytest.fixture
def host(tmp_path):
    home, text = tmp_path / "home", tmp_path / "AGENTS.md"
    home.mkdir()
    text.write_text("generic v1\n")
    return home, text


def block(body):
    return f"{BEGIN}\n{body}{END}\n"


def test_overwrite_backs_up_only_a_user_change_and_omp_imports_claude(host, tmp_path):
    home, text = host
    claude, omp, codex = (home / rel for rel in (CLAUDE, OMP, CODEX))
    claude.parent.mkdir(parents=True)
    claude.write_text("generic v1\n\n@RTK.md\n")  # already what Crewship writes: no backup
    (home / ".claude/RTK.md").write_text("rtk")
    dotfile = tmp_path / "dotfile"
    dotfile.write_text("dotfiles\n")
    codex.parent.mkdir()
    codex.symlink_to(dotfile)  # a user's link: kept as the backup, never written through

    result = instructions.install(home, text, "overwrite")
    [backup] = result["backups"]
    assert result["changed"] and Path(backup).readlink() == dotfile and dotfile.read_text() == "dotfiles\n"
    assert claude.read_text() == "generic v1\n\n@RTK.md\n"
    assert omp.read_text() == "@~/.claude/CLAUDE.md\n"
    assert codex.read_text() == "generic v1\n" and not codex.is_symlink()
    assert instructions.install(home, text, "overwrite") == {**result, "changed": False, "backups": []}

    # A new text replaces an untouched file in place; a hand-edited one is moved aside.
    codex.write_text("mine\n")
    text.write_text("generic v2\n")
    result = instructions.install(home, text, "overwrite")
    [backup] = result["backups"]
    assert Path(backup).parent == codex.parent and Path(backup).read_text() == "mine\n"
    assert codex.read_text() == "generic v2\n"
    assert not instructions.install(home, text, "overwrite")["changed"]


def test_skip_leaves_a_file_that_exists_and_writes_a_missing_one(host):
    home, text = host
    (home / ".codex").mkdir()
    (home / CODEX).write_text("mine\n")
    for _ in range(2):
        instructions.install(home, text, "skip")
        assert (home / CODEX).read_text() == "mine\n"
        assert (home / CLAUDE).read_text() == block("generic v1\n")
        assert (home / OMP).read_text() == block("@~/.claude/CLAUDE.md\n")


def test_append_keeps_the_user_text_and_one_block_replaced_in_place(host):
    home, text = host
    claude = home / CLAUDE
    claude.parent.mkdir(parents=True)
    claude.write_text("mine\n")
    result = instructions.install(home, text)
    assert result["changed"] and result["backups"] == []
    assert claude.read_text() == "mine\n\n" + block("generic v1\n")
    first = claude.read_text()
    assert not instructions.install(home, text)["changed"]

    claude.write_text(first + "after\n")  # the user adds text around the block
    text.write_text("generic v2\n")
    assert instructions.install(home, text)["changed"]
    assert claude.read_text() == "mine\n\n" + block("generic v2\n") + "after\n"
    assert claude.read_text().count(BEGIN) == 1
    assert not instructions.install(home, text)["changed"]


def test_append_turns_a_file_crewship_wrote_whole_into_a_block_without_a_backup(host):
    home, text = host
    instructions.install(home, text, "overwrite")
    result = instructions.install(home, text)
    assert result["changed"] and result["backups"] == []
    assert (home / CODEX).read_text() == block("generic v1\n")
    assert not list(home.rglob("*.bak"))
    assert instructions.install(home, text) == {**result, "changed": False}


def test_append_leaves_a_broken_marker_alone(host):
    home, text = host
    claude = home / CLAUDE
    claude.parent.mkdir(parents=True)
    claude.write_text(f"{BEGIN}\nhalf\n")
    result = instructions.install(home, text)
    assert claude.read_text() == f"{BEGIN}\nhalf\n"
    assert len(result["skipped"]) == 1 and CLAUDE in result["skipped"][0]


def test_auto_updates_only_a_host_that_already_has_managed_files(host):
    home, text = host
    assert instructions.install(home, text, enabled="auto")["installed"] == []
    assert not (home / CLAUDE).exists()
    instructions.install(home, text)
    text.write_text("generic v2\n")
    assert instructions.install(home, text, enabled="auto")["changed"]
    assert (home / CLAUDE).read_text() == block("generic v2\n")
    assert instructions.install(home, text, enabled="no") == {
        "changed": False, "installed": [], "backups": [], "skipped": []
    }


def test_a_failed_target_still_records_the_earlier_writes(host):
    home, text = host
    instructions.install(home, text, "overwrite")
    text.write_text("generic v2\n")
    (home / CODEX).unlink()
    (home / ".codex").rmdir()
    (home / ".codex").write_text("in the way")
    try:
        instructions.install(home, text, "overwrite")
    except OSError:
        pass
    (home / ".codex").unlink()
    text.write_text("generic v3\n")
    assert instructions.install(home, text, "overwrite")["backups"] == []


def test_append_leaves_symlink_targets_unchanged(host, tmp_path):
    home, text = host
    originals = {
        CLAUDE: "# operator file outside home\n",
        CODEX: "mine\n\n" + block("old\n"),
        OMP: "@~/.claude/CLAUDE.md\n",
    }
    links = {}
    for rel, content in originals.items():
        outside = tmp_path / f"outside-{rel.replace('/', '-')}"
        outside.write_text(content)
        target = home / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.symlink_to(outside)
        links[rel] = (target, outside)

    result = instructions.install(home, text)
    assert result["changed"] is False
    assert result["backups"] == []
    for rel, (target, outside) in links.items():
        assert target.is_symlink() and target.readlink() == outside
        assert outside.read_text() == originals[rel]
        assert any(rel in note for note in result["skipped"])

    (home / OMP).unlink()
    auto_result = instructions.install(home, text, enabled="auto")
    assert auto_result["changed"] is True
    assert (home / OMP).read_text() == block("@~/.claude/CLAUDE.md\n")
    assert (home / CLAUDE).is_symlink() and (home / CODEX).is_symlink()
    assert links[CLAUDE][1].read_text() == originals[CLAUDE]
    assert links[CODEX][1].read_text() == originals[CODEX]
    assert any(CLAUDE in note for note in auto_result["skipped"])
    assert any(CODEX in note for note in auto_result["skipped"])


def test_append_skips_broken_symlink_directory_link_and_owned_symlink(host, tmp_path):
    home, text = host
    instructions.install(home, text, "overwrite")
    manifest = home / instructions.MANIFEST
    before_manifest = json.loads(manifest.read_text())

    outside_owned = tmp_path / "owned.md"
    outside_owned.write_text((home / OMP).read_text())
    (home / OMP).unlink()
    (home / OMP).symlink_to(outside_owned)

    missing = tmp_path / "does-not-exist.md"
    (home / CLAUDE).unlink()
    (home / CLAUDE).symlink_to(missing)

    outside_dir = tmp_path / "outside-dir"
    outside_dir.mkdir()
    (home / CODEX).unlink()
    (home / CODEX).symlink_to(outside_dir)

    result = instructions.install(home, text, "append")
    assert result["changed"] is False
    assert result["backups"] == []
    assert len(result["skipped"]) == 3
    for rel, expected in ((CLAUDE, missing), (CODEX, outside_dir), (OMP, outside_owned)):
        target = home / rel
        assert target.is_symlink() and target.readlink() == expected
        assert any(rel in note for note in result["skipped"])
    assert not missing.exists()
    assert list(outside_dir.iterdir()) == []
    assert outside_owned.read_text() == "@~/.claude/CLAUDE.md\n"
    assert json.loads(manifest.read_text()) == before_manifest


SYMLINK_CONTENTS = {
    "plain": "operator text\n",
    "with_block": f"before\n\n{BEGIN}\nold\n{END}\nafter\n",
    "exact_want": "generic v1\n",
}


def setup_symlink_case(home, outside, shape, owned):
    if shape in SYMLINK_CONTENTS:
        outside.write_text(SYMLINK_CONTENTS[shape])
        if owned:
            manifest = home / instructions.MANIFEST
            manifest.parent.mkdir(parents=True, exist_ok=True)
            manifest.write_text(json.dumps({CLAUDE: instructions.sha(SYMLINK_CONTENTS[shape])}) + "\n")
    elif shape == "dir":
        outside.mkdir()


def assert_outside_unchanged(outside, shape):
    if shape in SYMLINK_CONTENTS:
        assert outside.read_text() == SYMLINK_CONTENTS[shape]
    elif shape == "dir":
        assert outside.is_dir() and list(outside.iterdir()) == []
    else:
        assert not outside.exists()


def assert_symlink_outcome(target, outside, mode, shape, owned, result):
    if mode == "overwrite" and shape != "exact_want":
        assert not target.is_symlink() and target.read_text() == "generic v1\n"
        expected_backups = 0 if owned and shape in SYMLINK_CONTENTS else 1
        assert len(result["backups"]) == expected_backups
        if result["backups"]:
            backup = Path(result["backups"][0])
            assert backup.is_symlink() and backup.readlink() == outside
        return
    assert target.is_symlink() and target.readlink() == outside
    if mode == "append":
        assert result["backups"] == []
        assert any(CLAUDE in note for note in result["skipped"])
    elif mode == "skip":
        assert result["skipped"] == []
    else:
        assert result["backups"] == []


@pytest.mark.parametrize("mode", instructions.MODES)
@pytest.mark.parametrize("shape", ("plain", "with_block", "exact_want", "broken", "dir"))
@pytest.mark.parametrize("owned", (False, True))
def test_symlink_target_never_changes_across_modes_and_shapes(host, tmp_path, mode, shape, owned):
    home, text = host
    target = home / CLAUDE
    target.parent.mkdir(parents=True, exist_ok=True)
    outside = tmp_path / "outside"
    setup_symlink_case(home, outside, shape, owned)
    target.symlink_to(outside)

    result = instructions.install(home, text, mode)

    assert_outside_unchanged(outside, shape)
    assert_symlink_outcome(target, outside, mode, shape, owned, result)


def test_read_and_write_regular_refuse_symlinks_and_fifos(tmp_path):
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"\xff\xfe")
    link = tmp_path / "link.md"
    link.symlink_to(outside)
    assert instructions.read_regular(link) is None
    with pytest.raises(OSError) as caught:
        instructions.write_regular(link, "updated\n")
    assert caught.value.errno == errno.ELOOP
    assert outside.read_bytes() == b"\xff\xfe"

    fifo = tmp_path / "pipe.md"
    os.mkfifo(fifo)
    assert instructions.read_regular(fifo) is None

