"""Checks for agent-area first-write preservation and user-unit switch lifecycle.

Formal verification rules covered here (and in nix/tests/golden.nix for Nix module evaluation):
1. A one-time setup unit never overwrites or replaces a configuration file that already exists in the user's home.
   (Bounded check across all 17 first-write files: 6 mkSeedUnit targets, 8 Firstmate dispatch settings,
   Firstmate config/backend, api-anything settings.json, and Blaze cargo-home/config.toml.)
2. For every host configuration where the isolated agent user is enabled, the agent account is never a member
   of any group that grants root or container privilege (sudo, admin, wheel, docker, lxd).
   (Sampled check across 4 evaluated Nix host configs in nix/tests/golden.nix.)
3. A Nix switch never stops or restarts a running Blaze build.
   (Checked via restartIfChanged = false in nix/tests/golden.nix and live system-manager switch proof.)
4. A Firstmate checkout update never loses a person's edit or file. One exception: after a killed
   update, the next run restores every file that Firstmate ships. An update stopped at any step
   finishes on the next run.
   (Checked across five stop points—after git init, after marker write before merge, mid-merge with
   .git/index.lock, after merge before marker unlink, and after marker unlink before stamp write—plus
   refusal cases and a real kill at the merge, with and without an untracked, ignored or folder-replacing
   file in the way, in test_firstmate_checkout_preserves_untracked_and_ignored_files_on_pin_bump.)
"""

from __future__ import annotations

import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AGENTS_HOME = ROOT / "nix/home/agents.nix"
AGENTS_SYS = ROOT / "nix/system/agents-system.nix"
CREW_HOME = ROOT / "nix/home/crew.nix"


def _extract_block(path: Path, pattern: str) -> str:
    m = re.search(pattern, path.read_text(encoding="utf-8"), re.S)
    assert m is not None, f"pattern not found in {path}: {pattern}"
    return textwrap.dedent(m.group(1))


def test_rule_one_time_setup_never_overwrites_existing_file(tmp_path: Path) -> None:
    """Bounded check: all 17 first-write files across pre-existing states are never overwritten."""
    preexisting_states = [
        ("empty", b""),
        ("custom-text", b"# operator custom setting\nkey = 'keep-me'\n"),
        ("json-override", b'{"custom": true}\n'),
        ("binary-bytes", b"\x00\x01\xffkeep\n"),
    ]

    # 1. All 6 mkSeedUnit targets x 4 pre-existing states (24 cases)
    seed_body = _extract_block(
        AGENTS_HOME,
        r'mkSeedUnit\s*=.*?writeShellScript "crewship-seed-\$\{name\}" \'\'(.*?)\'\';',
    )
    seed_targets = [
        ("omp-config", ".omp/agent/config.yml", "blueprint/config/omp.yml", "0700", "0600"),
        ("omp-lsp", ".omp/agent/lsp.json", "blueprint/config/omp-lsp.json", "0700", "0600"),
        (
            "no-mistakes-config",
            ".no-mistakes/config.yaml",
            "blueprint/config/no-mistakes.yaml",
            "0700",
            "0600",
        ),
        ("acpx-config", ".acpx/config.json", "blueprint/config/acpx.json", "0700", "0600"),
        (
            "chat-concord",
            ".config/concord/config.toml",
            "blueprint/config/concord.toml",
            "0755",
            "0644",
        ),
        ("chat-slk", ".config/slk/config.toml", "blueprint/config/slk.toml", "0755", "0644"),
    ]
    for (name, rel_dest, rel_src, dir_mode, file_mode), (state_name, payload) in itertools.product(
        seed_targets, preexisting_states
    ):
        dest = tmp_path / f"seed-{name}-{state_name}" / rel_dest
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(payload)
        script = (
            seed_body.replace("${lib.escapeShellArg dest}", f"'{dest}'")
            .replace("${dirMode}", dir_mode)
            .replace("${fileMode}", file_mode)
            .replace('${lib.escapeShellArg "${src}"}', f"'{ROOT / rel_src}'")
        )
        # Stale Nix text would go unseen: the guard exits before bash reaches it, and a missing guard fails as a bad
        # substitution, not as an overwrite.
        assert "${" not in script, f"seed {name}: Nix text left in the rendered script"
        subprocess.run(["bash", "-c", script], check=True)
        assert dest.read_bytes() == payload, f"seed {name} overwrote existing {state_name} file"

    # 2. All 8 Firstmate dispatch settings via the real firstmateConfigScript from nix/home/agents.nix
    fm_files_block = _extract_block(AGENTS_HOME, r"firstmateConfigFiles\s*=\s*\[(.*?)\];")
    fm_names = re.findall(r'name\s*=\s*"([^"]+)"', fm_files_block)
    assert len(fm_names) == 8, f"expected 8 firstmateConfigFiles, got {fm_names}"
    fm_header = _extract_block(
        AGENTS_HOME,
        r'firstmateConfigScript\s*=\s*pkgs\.writeShellScript "crewship-firstmate-config-setup" \(\'\'(.*?)\'\'',
    )
    fm_item_tpl = _extract_block(
        AGENTS_HOME,
        r'firstmateConfigScript\s*=.*?lib\.concatMapStringsSep "\\n" \(f: \'\'(.*?)\'\'\) firstmateConfigFiles',
    )
    fm_cfg_dir = tmp_path / "fm-dispatch" / "config"
    fm_cfg_dir.mkdir(parents=True)
    rendered_items: list[str] = []
    for fname in fm_names:
        sentinel = f"keep-{fname}\n".encode()
        (fm_cfg_dir / fname).write_bytes(sentinel)
        src_file = ROOT / "blueprint/config" / fname
        if not src_file.exists():
            src_file = tmp_path / f"src-{fname}"
            src_file.write_text(f"default-{fname}\n", encoding="utf-8")
        rendered_items.append(
            fm_item_tpl.replace("${f.name}", fname).replace(
                '${lib.escapeShellArg "${f.src}"}', f"'{src_file}'"
            )
        )
    fm_real_script = (
        fm_header.replace('${lib.escapeShellArg "${firstmateDir}/config"}', f"'{fm_cfg_dir}'")
        + "\n"
        + "\n".join(rendered_items)
    )
    assert "${" not in fm_real_script, "Firstmate settings: Nix text left in the rendered script"
    subprocess.run(["bash", "-c", fm_real_script], check=True)
    for fname in fm_names:
        assert (fm_cfg_dir / fname).read_bytes() == f"keep-{fname}\n".encode()

    # 3. Firstmate config/backend in firstmateCheckoutScript
    fm_checkout_body = _extract_block(
        AGENTS_HOME,
        r'firstmateCheckoutScript\s*=\s*pkgs\.writeScript "crewship-firstmate-checkout" \'\'(.*?)\'\';',
    )
    assert "if not backend_file.exists():" in fm_checkout_body
    fm_dir = tmp_path / "fm-backend"
    fm_src = tmp_path / "fm-src"
    (fm_src / "bin").mkdir(parents=True)
    (fm_src / "bin/demo").write_text("v1\n", encoding="utf-8")
    (fm_dir / "config").mkdir(parents=True)
    (fm_dir / "config/backend").write_text("custom-backend\n", encoding="utf-8")
    fm_py = (
        fm_checkout_body.replace("#!${pkgs.python3}/bin/python3\n", "")
        .replace('${builtins.toJSON "${pkgs.git}/bin/git"}', '"git"')
        .replace("${builtins.toJSON firstmateDir}", json.dumps(str(fm_dir)))
        .replace(
            '${builtins.toJSON "${localPkgs.firstmate}/share/crewship/firstmate"}',
            json.dumps(str(fm_src)),
        )
        .replace('${builtins.toJSON "${localPkgs.firstmate}"}', '"/nix/store/demo-v1"')
        .replace("${builtins.toJSON pins.firstmate.rev}", '"rev111"')
        .replace("${builtins.toJSON fmBackend}", '"rex"')
        .replace("${builtins.toJSON doc.firstmate.url}", '"https://example.invalid/firstmate.git"')
    )
    fm_script = tmp_path / "fm-checkout.py"
    fm_script.write_text(fm_py, encoding="utf-8")
    subprocess.run([sys.executable, str(fm_script)], check=True)
    assert (fm_dir / "config/backend").read_text(encoding="utf-8") == "custom-backend\n"

    # 4. api-anything settings.json in apiAnythingSetupScript
    api_body = _extract_block(
        AGENTS_HOME,
        r'apiAnythingSetupScript\s*=\s*pkgs\.writeScript "crewship-api-anything-setup" \'\'(.*?)\'\';',
    )
    api_home = tmp_path / "api-home"
    api_settings = api_home / ".local/state/crewship/api-anything/settings.json"
    api_settings.parent.mkdir(parents=True)
    api_settings.write_text('{"share": true, "custom": 1}\n', encoding="utf-8")
    api_py = api_body.replace("#!${pkgs.python3}/bin/python3\n", "").replace(
        '${builtins.toJSON "${localPkgs.api-anything}/bin/api-anything"}',
        '"/nix/store/fake/bin/api-anything"',
    )
    api_script = tmp_path / "api-setup.py"
    api_script.write_text(api_py, encoding="utf-8")
    subprocess.run(
        [sys.executable, str(api_script)],
        env={"HOME": str(api_home), "PATH": os.environ.get("PATH", "/usr/bin:/bin")},
        check=True,
    )
    assert api_settings.read_text(encoding="utf-8") == '{"share": true, "custom": 1}\n'

    # 5. Blaze cargo-home/config.toml in blazeCargoUserSetupScript
    blaze_body = _extract_block(
        AGENTS_HOME,
        r'blazeCargoUserSetupScript\s*=\s*pkgs\.writeShellScript "crewship-blaze-xfs-cargo-user-setup" \'\'(.*?)\'\';',
    )
    blaze_home = tmp_path / "blaze-home"
    (blaze_home / ".cargo").mkdir(parents=True)
    (blaze_home / ".cargo/config.toml").write_text(
        'rustc-wrapper = "sccache"\n[build]\njobs = 4\n', encoding="utf-8"
    )
    blaze_dest = blaze_home / ".local/share/crewship/tools/blaze/cargo-home/config.toml"
    blaze_dest.parent.mkdir(parents=True)
    blaze_dest.write_text("# operator blaze cargo config\n", encoding="utf-8")
    blaze_sh = (
        blaze_body.replace(
            '${lib.escapeShellArg "${home}/.cargo/config.toml"}',
            f"'{blaze_home / '.cargo/config.toml'}'",
        )
        .replace('${lib.escapeShellArg "${blazeXfsCargoHome}/config.toml"}', f"'{blaze_dest}'")
        .replace("${lib.escapeShellArg blazeXfsCargoHome}", f"'{blaze_dest.parent}'")
        .replace("${pkgs.gnugrep}/bin/grep", "grep")
    )
    subprocess.run(["bash", "-c", blaze_sh], check=True)
    assert blaze_dest.read_text(encoding="utf-8") == "# operator blaze cargo config\n"
    # A new copy leaves out the rustc wrapper and the RAM disk line, which only the account config keeps current
    blaze_dest.unlink()
    (blaze_home / ".cargo/config.toml").write_text(
        'rustc-wrapper = "sccache"\n[build]\ntarget-dir = "/ram/target" # crewship:rust-ram-disk\njobs = 4\n',
        encoding="utf-8",
    )
    subprocess.run(["bash", "-c", blaze_sh], check=True)
    assert blaze_dest.read_text(encoding="utf-8") == "[build]\njobs = 4\n"


def test_firstmate_checkout_preserves_untracked_and_ignored_files_on_pin_bump(
    tmp_path: Path,
) -> None:
    """Firstmate pin/patch bump preserves symlinks, untracked/ignored files, refuses collisions, and recovers interrupted runs."""
    fm_checkout_body = _extract_block(
        AGENTS_HOME,
        r'firstmateCheckoutScript\s*=\s*pkgs\.writeScript "crewship-firstmate-checkout" \'\'(.*?)\'\';',
    )
    fm_dir = tmp_path / "firstmate"
    src_v1 = tmp_path / "src-v1"
    src_v2 = tmp_path / "src-v2"
    src_v3 = tmp_path / "src-v3"

    def populate_src(
        root: Path,
        run_body: str,
        *,
        include_old: bool = False,
        legacy_as_symlink: bool = False,
        extra_file: str | None = None,
    ) -> None:
        (root / "bin").mkdir(parents=True)
        (root / ".agents/skills/firstmate-calm").mkdir(parents=True)
        (root / ".agents/skills/firstmate-calm/SKILL.md").write_text("# Calm\n", encoding="utf-8")
        (root / ".claude").mkdir(parents=True)
        (root / ".claude/skills").symlink_to("../.agents/skills")
        (root / "lib").mkdir(parents=True)
        (root / "lib/helper.ts").write_text("export const x = 1;\n", encoding="utf-8")
        (root / ".pi/extensions/lib").mkdir(parents=True)
        (root / ".pi/extensions/lib/helper.ts").symlink_to("../../../lib/helper.ts")
        if legacy_as_symlink:
            (root / "legacy").symlink_to("lib")
        else:
            (root / "legacy").mkdir(parents=True)
            (root / "legacy/old.txt").write_text("legacy-dir\n", encoding="utf-8")
        (root / ".gitignore").write_text(".env\n.tools/\nconfig/\n", encoding="utf-8")
        (root / "bin/run").write_text(run_body, encoding="utf-8")
        if include_old:
            (root / "bin/old").write_text("old\n", encoding="utf-8")
        if extra_file:
            (root / extra_file).parent.mkdir(parents=True, exist_ok=True)
            (root / extra_file).write_text("tracked-new\n", encoding="utf-8")

    populate_src(src_v1, "v1\n", include_old=True, legacy_as_symlink=False)
    populate_src(src_v2, "v2\n", legacy_as_symlink=True)
    populate_src(src_v3, "v3\n", legacy_as_symlink=True, extra_file="notes.md")

    def run_checkout(src: Path, stamp: str, rev: str, git_first: Path | None = None) -> subprocess.CompletedProcess[str]:
        py = (
            fm_checkout_body.replace("#!${pkgs.python3}/bin/python3\n", "")
            .replace('${builtins.toJSON "${pkgs.git}/bin/git"}', '"git"')
            .replace("${builtins.toJSON firstmateDir}", json.dumps(str(fm_dir)))
            .replace(
                '${builtins.toJSON "${localPkgs.firstmate}/share/crewship/firstmate"}',
                json.dumps(str(src)),
            )
            .replace('${builtins.toJSON "${localPkgs.firstmate}"}', json.dumps(stamp))
            .replace("${builtins.toJSON pins.firstmate.rev}", json.dumps(rev))
            .replace("${builtins.toJSON fmBackend}", '"rex"')
            .replace(
                "${builtins.toJSON doc.firstmate.url}", '"https://example.invalid/firstmate.git"'
            )
        )
        p = tmp_path / f"run-{rev}.py"
        p.write_text(py, encoding="utf-8")
        path = f"{git_first}:{os.environ['PATH']}" if git_first else os.environ["PATH"]
        return subprocess.run([sys.executable, str(p)], capture_output=True, text=True, env={**os.environ, "PATH": path})

    # Interrupted first install (git init ran, no commit yet): recovers cleanly on next run
    fm_dir.mkdir(parents=True)
    subprocess.run(["git", "-C", str(fm_dir), "init", "-q", "-b", "main"], check=True)
    assert run_checkout(src_v1, "/nix/store/fm-v1", "rev1").returncode == 0
    # crewship-verify rolls a switch back when the checkout's origin is not the configured URL
    origin = subprocess.run(
        ["git", "-C", str(fm_dir), "config", "--get", "remote.origin.url"],
        capture_output=True,
        text=True,
    )
    assert origin.stdout.strip() == "https://example.invalid/firstmate.git"
    assert (fm_dir / ".claude/skills").is_symlink()
    assert str((fm_dir / ".claude/skills").readlink()) == "../.agents/skills"
    assert (fm_dir / ".pi/extensions/lib/helper.ts").is_symlink()
    assert str((fm_dir / ".pi/extensions/lib/helper.ts").readlink()) == "../../../lib/helper.ts"
    # Clean git status even with .crewship-sha and .crewship-store-path present
    status_clean = subprocess.run(
        ["git", "-C", str(fm_dir), "status", "--porcelain"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert status_clean == "", (
        f"expected clean status with excluded stamp files, got: {status_clean!r}"
    )

    # Add untracked and ignored user files
    (fm_dir / ".env").write_text("SECRET=keep\n", encoding="utf-8")
    (fm_dir / ".claude/settings.local.json").write_text('{"local": true}\n', encoding="utf-8")
    (fm_dir / ".omp").mkdir()
    (fm_dir / ".omp/mcp.json").write_text('{"mcp": true}\n', encoding="utf-8")
    (fm_dir / ".tools").mkdir()
    (fm_dir / ".tools/helper").write_text("keep\n", encoding="utf-8")

    # Pin/patch bump: updates tracked files, handles tracked folder -> symlink transition, preserves symlinks & user files
    assert run_checkout(src_v2, "/nix/store/fm-v2", "rev2").returncode == 0
    assert (fm_dir / "bin/run").read_text(encoding="utf-8") == "v2\n"
    assert not (fm_dir / "bin/old").exists()
    assert (fm_dir / "legacy").is_symlink() and str((fm_dir / "legacy").readlink()) == "lib"
    assert (fm_dir / ".claude/skills").is_symlink()
    assert str((fm_dir / ".claude/skills").readlink()) == "../.agents/skills"
    assert (fm_dir / ".pi/extensions/lib/helper.ts").is_symlink()
    assert (fm_dir / ".env").read_text(encoding="utf-8") == "SECRET=keep\n"
    assert (fm_dir / ".claude/settings.local.json").read_text(
        encoding="utf-8"
    ) == '{"local": true}\n'
    assert (fm_dir / ".omp/mcp.json").read_text(encoding="utf-8") == '{"mcp": true}\n'
    assert (fm_dir / ".tools/helper").read_text(encoding="utf-8") == "keep\n"

    # Untracked file colliding with newly tracked path in src_v3 must be refused without overwriting
    # AND must remove .git/crewship-updating so a subsequent tracked edit by the user is NOT discarded.
    (fm_dir / "notes.md").write_text("user-notes\n", encoding="utf-8")
    r_collision = run_checkout(src_v3, "/nix/store/fm-v3", "rev3")
    assert r_collision.returncode != 0
    assert (fm_dir / "notes.md").read_text(encoding="utf-8") == "user-notes\n"
    assert not (fm_dir / ".git/crewship-updating").exists()

    # CREW-117 review: an update killed before Git's own collision check must leave no marker, or the next run's hard
    # reset overwrites the file. The stand-in git kills the update when it reaches its merge. The person's file is
    # untracked, ignored, or inside a folder that the new pin replaces with a file.
    kill_at_merge = tmp_path / "kill-at-merge"
    kill_at_merge.mkdir()
    (kill_at_merge / "git").write_text(
        f'#!/bin/sh\ncase " $* " in *" merge "*) kill -9 "$PPID"; exit 1;; esac\nexec "{shutil.which("git")}" "$@"\n',
        encoding="utf-8",
    )
    (kill_at_merge / "git").chmod(0o755)
    src_tools = tmp_path / "src-tools"
    populate_src(src_tools, "v2\n", legacy_as_symlink=True, extra_file=".tools/helper")
    src_omp = tmp_path / "src-omp"
    populate_src(src_omp, "v2\n", legacy_as_symlink=True, extra_file=".omp")
    in_the_way = [
        (src_v3, "rev3", "notes.md", "user-notes\n"),
        (src_tools, "rev-tools", ".tools/helper", "keep\n"),
        (src_omp, "rev-omp", ".omp/mcp.json", '{"mcp": true}\n'),
    ]
    for src, rev, kept, text in in_the_way:
        for git_first in (kill_at_merge, None):
            r_kept = run_checkout(src, f"/nix/store/fm-{rev}", rev, git_first)
            assert (fm_dir / kept).read_text(encoding="utf-8") == text
            assert not (fm_dir / ".git/crewship-updating").exists()
            assert r_kept.returncode == 1
            assert f"move {kept} away" in r_kept.stderr
    (fm_dir / "notes.md").unlink()

    # User edits a tracked file after the refused merge -> next run must refuse and keep the edit
    (fm_dir / "bin/run").write_text("user-edit-after-refusal\n", encoding="utf-8")
    r_after_refusal = run_checkout(src_v3, "/nix/store/fm-v3", "rev3")
    assert r_after_refusal.returncode != 0
    assert (fm_dir / "bin/run").read_text(encoding="utf-8") == "user-edit-after-refusal\n"
    subprocess.run(["git", "-C", str(fm_dir), "checkout", "--", "bin/run"], check=True)

    # Stop point 2: merge killed halfway (marker holds the target commit SHA, working tree has
    # half-written tracked file + half-written new file from target commit) -> next run finishes cleanly.
    head_sha = subprocess.run(
        ["git", "-C", str(fm_dir), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    # Build target commit for src_v3 on top of head_sha (same as the script before git merge)
    with tempfile.TemporaryDirectory() as td:
        idx = str(Path(td) / "index")
        git_env = {
            **os.environ,
            "GIT_INDEX_FILE": idx,
            "GIT_AUTHOR_NAME": "Crewship Nix",
            "GIT_AUTHOR_EMAIL": "crewship@localhost",
            "GIT_COMMITTER_NAME": "Crewship Nix",
            "GIT_COMMITTER_EMAIL": "crewship@localhost",
        }
        subprocess.run(
            ["git", f"--git-dir={fm_dir / '.git'}", f"--work-tree={src_v3}", "add", "-A", "-f"],
            check=True,
            env=git_env,
        )
        tree_v3 = subprocess.run(
            ["git", f"--git-dir={fm_dir / '.git'}", "write-tree"],
            capture_output=True,
            text=True,
            check=True,
            env=git_env,
        ).stdout.strip()
        commit_v3 = subprocess.run(
            [
                "git",
                f"--git-dir={fm_dir / '.git'}",
                "commit-tree",
                tree_v3,
                "-p",
                head_sha,
                "-m",
                "firstmate rev3 (Crewship pinned)",
            ],
            capture_output=True,
            text=True,
            check=True,
            env=git_env,
        ).stdout.strip()
    # Stop point 2: marker written with target commit SHA, killed before git merge started.
    (fm_dir / ".git/crewship-updating").write_text(f"{commit_v3}\n", encoding="utf-8")
    assert run_checkout(src_v3, "/nix/store/fm-v3", "rev3").returncode == 0
    assert (fm_dir / "bin/run").read_text(encoding="utf-8") == "v3\n"
    assert (fm_dir / "notes.md").read_text(encoding="utf-8") == "tracked-new\n"
    assert not (fm_dir / ".git/crewship-updating").exists()

    # Reset back to head_sha (v2) to exercise stop points 3, 4, and 5 cleanly.
    subprocess.run(["git", "-C", str(fm_dir), "reset", "-q", "--hard", head_sha], check=True)
    (fm_dir / ".crewship-store-path").write_text("/nix/store/fm-v2\n", encoding="utf-8")

    # Stop point 3: merge killed hard (SIGKILL) halfway — marker holds target commit SHA,
    # .git/index.lock is left behind, and working tree has partial tracked + partial new file.
    (fm_dir / ".git/crewship-updating").write_text(f"{commit_v3}\n", encoding="utf-8")
    (fm_dir / ".git/index.lock").write_text("stale-lock\n", encoding="utf-8")
    (fm_dir / "bin/run").write_text("half-written\n", encoding="utf-8")
    (fm_dir / "notes.md").write_text("partial-new-file\n", encoding="utf-8")
    assert run_checkout(src_v3, "/nix/store/fm-v3", "rev3").returncode == 0
    assert (fm_dir / "bin/run").read_text(encoding="utf-8") == "v3\n"
    assert (fm_dir / "notes.md").read_text(encoding="utf-8") == "tracked-new\n"
    assert not (fm_dir / ".git/crewship-updating").exists()
    assert not (fm_dir / ".git/index.lock").exists()

    # Stop point 4: merge completed (HEAD at commit_v3), killed before marker unlinked or stamp written.
    (fm_dir / ".git/crewship-updating").write_text(f"{commit_v3}\n", encoding="utf-8")
    (fm_dir / ".crewship-store-path").write_text("/nix/store/fm-v2\n", encoding="utf-8")
    assert run_checkout(src_v3, "/nix/store/fm-v3", "rev3").returncode == 0
    assert not (fm_dir / ".git/crewship-updating").exists()
    assert (fm_dir / ".crewship-store-path").read_text(
        encoding="utf-8"
    ).strip() == "/nix/store/fm-v3"

    # Stop point 5: killed after merge and marker unlinked, before stamp written -> next run finishes cleanly.
    (fm_dir / ".crewship-store-path").write_text("/nix/store/fm-v2\n", encoding="utf-8")
    assert run_checkout(src_v3, "/nix/store/fm-v3", "rev3").returncode == 0
    assert (fm_dir / ".crewship-store-path").read_text(
        encoding="utf-8"
    ).strip() == "/nix/store/fm-v3"

    # Dirty tracked file without an interrupted update marker must be refused
    (fm_dir / "bin/run").write_text("dirty-edit\n", encoding="utf-8")
    r_dirty = run_checkout(src_v1, "/nix/store/fm-v4", "rev4")
    assert r_dirty.returncode != 0
    assert (fm_dir / "bin/run").read_text(encoding="utf-8") == "dirty-edit\n"

    # The same kill with nothing in the way leaves the marker, and the next run finishes the update.
    subprocess.run(["git", "-C", str(fm_dir), "checkout", "--", "bin/run"], check=True)
    assert run_checkout(src_v1, "/nix/store/fm-v4", "rev4", kill_at_merge).returncode == -9
    assert (fm_dir / ".git/crewship-updating").is_file()
    assert run_checkout(src_v1, "/nix/store/fm-v4", "rev4").returncode == 0
    assert (fm_dir / "bin/run").read_text(encoding="utf-8") == "v1\n"
    assert not (fm_dir / ".git/crewship-updating").exists()
    assert (fm_dir / ".tools/helper").read_text(encoding="utf-8") == "keep\n"


class _UserUnitSwitch:
    """Runs crew.nix's manageUserUnits the way a home-manager switch does.

    Each switch builds a generation whose home-files hold the unit files and wants links, then links that tree into
    the live home (removing what left it, as linkGeneration does) and runs the script with a logging systemctl.
    """

    def __init__(self, tmp_path: Path) -> None:
        body = _extract_block(
            CREW_HOME,
            r'manageUserUnitsScript\s*=\s*pkgs\.writeScript "crewship-manage-user-units" \'\'(.*?)\'\';',
        )
        body = body.replace("#!${pkgs.python3}/bin/python3\n", "").replace(
            "${builtins.toJSON config.systemd.user.systemctlPath}", '"/usr/bin/systemctl"'
        )
        self.tmp = tmp_path
        self.script = tmp_path / "manage-user-units.py"
        self.script.write_text(body, encoding="utf-8")
        self.log = tmp_path / "systemctl.log"
        # The stand-in systemctl exits with the code a test sets for a call containing a given run of words. Like
        # systemctl, it reports success for --no-block once the job is queued, before the job can fail.
        self.codes = tmp_path / "codes"
        self.codes.write_text("", encoding="utf-8")
        self.ctl = tmp_path / "systemctl"
        self.ctl.write_text(
            "#!/usr/bin/env bash\n"
            f'echo "$*" >> "{self.log}"\n'
            'case " $* " in *" --no-block "*) exit 0;; esac\n'
            f'while IFS="|" read -r words code; do case " $* " in *" $words "*) exit "$code";; esac; done < "{self.codes}"\n',
            encoding="utf-8",
        )
        self.ctl.chmod(0o755)
        self.home = tmp_path / "home"
        self.unit_dir = self.home / ".config/systemd/user"
        self.unit_dir.mkdir(parents=True)
        self.state = self.home / ".local/state/crewship/managed-user-units.json"
        self.store = tmp_path / "nix-store"
        self.store.mkdir()
        self.generation = 0
        self.linked: set[str] = set()

    def switch(self, units: dict[str, tuple[str, str | None]], fail: dict[str, int] | None = None,
               old_gen: Path | None = None, args: tuple[str, ...] = ()) -> tuple[int, list[str]]:
        """units maps a unit name to (unit text, wants folder or None); returns the exit code and systemctl calls."""
        self.generation += 1
        gen = self.tmp / f"gen-{self.generation}"
        files = gen / "home-files/.config/systemd/user"
        files.mkdir(parents=True)
        for name, (text, wants) in units.items():
            source = self.store / f"{self.generation}-{name}"
            source.write_text(text, encoding="utf-8")
            (files / name).symlink_to(source)
            if wants:
                (files / wants).mkdir(exist_ok=True)
                # Rendered wants links point at the unit in the live home.
                (files / wants / name).symlink_to(self.unit_dir / name)
        wanted = {f"{wants}/{name}" for name, (_, wants) in units.items() if wants} | set(units)
        for rel in self.linked - wanted:
            (self.unit_dir / rel).unlink()
        for rel in sorted(wanted):
            live = self.unit_dir / rel
            live.parent.mkdir(parents=True, exist_ok=True)
            if live.is_symlink():
                live.unlink()
            live.symlink_to(files / rel)
        self.linked = wanted
        self.codes.write_text("".join(f"{words}|{code}\n" for words, code in (fail or {}).items()), encoding="utf-8")
        self.log.write_text("", encoding="utf-8")
        env = {
            "HOME": str(self.home),
            "CREWSHIP_SYSTEMCTL": str(self.ctl),
            "CREWSHIP_NEW_GEN_PATH": str(gen),
            "CREWSHIP_OLD_GEN_PATH": str(old_gen or ""),
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        }
        run = subprocess.run([sys.executable, str(self.script), *args], env=env, capture_output=True, text=True)
        return run.returncode, self.log.read_text(encoding="utf-8").splitlines()


ONESHOT_A = "[Service]\nType=oneshot\nRemainAfterExit=true\nExecStart=/bin/true\n"
ONESHOT_B = "[Unit]\nWants=crewship-a.service\nAfter=crewship-a.service\n[Service]\nType=oneshot\nExecStart=/bin/true\n"
BOARD = "[Unit]\nX-Restart-Triggers=/nix/store/aaa\n[Service]\nType=simple\n"
PRUNE_TIMER = "[Timer]\nOnBootSec=5min\n"


def test_manage_user_units_starts_restarts_and_stops_without_sd_switch(tmp_path: Path) -> None:
    """Exercise crew.nix's manageUserUnits across add, oneshot & service trigger change, removal, and foreign unit isolation."""
    sw = _UserUnitSwitch(tmp_path)
    # Units another tool installed: one outside /nix/store (no-mistakes-daemon-*) and one linked into the store, which
    # is still not Crewship's because no Crewship generation lists it.
    foreign = sw.unit_dir / "no-mistakes-daemon-abc.service"
    foreign.write_text("[Service]\nType=simple\nExecStart=/bin/true\n", encoding="utf-8")
    (sw.unit_dir / "default.target.wants").mkdir(parents=True)
    (sw.unit_dir / "default.target.wants/no-mistakes-daemon-abc.service").symlink_to(foreign)
    store_foreign = sw.store / "other-profile.service"
    store_foreign.write_text("[Service]\nType=simple\nExecStart=/bin/true\n", encoding="utf-8")
    (sw.unit_dir / "default.target.wants/other-profile.service").symlink_to(store_foreign)
    untouched = ("no-mistakes-daemon-abc.service", "other-profile.service")

    # Switch 1: add two oneshots, one long-running service, and one timer.
    first = {
        "crewship-a.service": (ONESHOT_A, "default.target.wants"),
        "crewship-b.service": (ONESHOT_B, "default.target.wants"),
        "crewboard.service": (BOARD, "default.target.wants"),
        "chrome-autoprune.timer": (PRUNE_TIMER, "timers.target.wants"),
    }
    code, calls1 = sw.switch(first)
    assert code == 0
    assert "--user daemon-reload" in calls1
    assert "--user start chrome-autoprune.timer" in calls1
    # Oneshots start in ONE batch call so systemd honors After=/Wants=.
    assert "--user start crewship-a.service crewship-b.service" in calls1
    assert "--user start crewboard.service" in calls1
    assert not any(name in c for c in calls1 for name in untouched)

    # Switch 2: change X-Restart-Triggers on BOTH a RemainAfterExit oneshot and a long-running service.
    second = dict(first)
    second["crewship-a.service"] = ("[Unit]\nX-Restart-Triggers=/nix/store/new-pin\n" + ONESHOT_A, "default.target.wants")
    second["crewboard.service"] = ("[Unit]\nX-Restart-Triggers=/nix/store/bbb\n[Service]\nType=simple\n", "default.target.wants")
    code, calls2 = sw.switch(second)
    assert code == 0
    assert "--user restart crewship-a.service" in calls2
    assert "--user restart crewboard.service" in calls2
    assert not any(name in c for c in calls2 for name in untouched)

    # Switch 3: remove crewboard.service and the foreign links -> only crewboard stops.
    third = {k: v for k, v in second.items() if k != "crewboard.service"}
    (sw.unit_dir / "default.target.wants/no-mistakes-daemon-abc.service").unlink()
    (sw.unit_dir / "default.target.wants/other-profile.service").unlink()
    code, calls3 = sw.switch(third)
    assert code == 0
    assert "--user stop crewboard.service" in calls3
    assert not any(name in c for c in calls3 for name in untouched)

    # First switch on an existing Nix host (no managed-user-units.json yet, oldGenPath present):
    # oldGenPath wants links point into the LIVE home, while the old unit files sit beside default.target.wants
    # in oldGenPath. Changed units must restart, unchanged units must only start, and removed units must stop.
    old = {
        "crewboard.service": ("[Unit]\nX-Restart-Triggers=/nix/store/old\n[Service]\nType=simple\n", "default.target.wants"),
        "vnc.service": ("[Service]\nType=simple\nExecStart=/nix/store/vnc\n", "default.target.wants"),
        "removed.service": ("[Service]\nType=simple\nExecStart=/nix/store/old\n", "default.target.wants"),
    }
    sw.switch(old)
    old_gen = tmp_path / f"gen-{sw.generation}"
    sw.state.unlink()
    code, calls_first = sw.switch(
        {
            "crewboard.service": ("[Unit]\nX-Restart-Triggers=/nix/store/new\n[Service]\nType=simple\n", "default.target.wants"),
            "vnc.service": old["vnc.service"],
        },
        old_gen=old_gen,
    )
    assert code == 0
    assert "--user restart crewboard.service" in calls_first
    assert "--user start vnc.service" in calls_first
    assert "--user restart vnc.service" not in calls_first
    assert "--user stop removed.service" in calls_first


def test_manage_user_units_fails_a_refused_setup_and_rolls_back_what_it_started(tmp_path: Path) -> None:
    """CREW-104 review: a refused Firstmate pin or failed private sync fails the switch, a retry runs the setup again,
    and a rollback to the old home stops the service the failed switch added and restarts the one it changed."""
    sw = _UserUnitSwitch(tmp_path)
    old = {
        "crewship-a.service": (ONESHOT_A, "default.target.wants"),
        "vnc.service": ("[Service]\nType=simple\nExecStart=/nix/store/vnc-1\n", "default.target.wants"),
    }
    assert sw.switch(old)[0] == 0

    refused = {
        "crewship-a.service": ("[Unit]\nX-Restart-Triggers=/nix/store/new-pin\n" + ONESHOT_A, "default.target.wants"),
        "vnc.service": ("[Service]\nType=simple\nExecStart=/nix/store/vnc-2\n", "default.target.wants"),
        "crewboard.service": (BOARD, "default.target.wants"),
    }
    code, calls = sw.switch(refused, fail={"restart crewship-a.service": 1})
    assert code != 0
    assert "--user restart crewship-a.service" in calls
    assert "--user start crewboard.service" in calls
    assert "--user restart vnc.service" in calls

    # A rollback: the old home's activation removes the failed generation's links (undoFailedSwitch in crew.nix), so
    # the harness links the old units again in place of the failed ones.
    code, calls = sw.switch(old)
    assert code == 0
    assert "--user stop crewboard.service" in calls
    assert "--user restart vnc.service" in calls
    assert "--user restart crewship-a.service" in calls

    # A retry instead runs the failed setup again and leaves what already runs alone.
    assert sw.switch(refused, fail={"restart crewship-a.service": 1})[0] != 0
    code, calls = sw.switch(refused)
    assert code == 0
    assert "--user start crewship-a.service" in calls
    assert "--user restart vnc.service" not in calls
    assert not any(c.startswith("--user stop ") for c in calls)


def test_manage_user_units_records_running_units_without_systemd_calls_when_offline(tmp_path: Path) -> None:
    """CONTRIBUTING.md: start_services false makes no systemd call. CREW-104 review: the first offline switch after
    main's crew.nix keeps the old generation's units as the record, so the next managed switch catches up."""
    sw = _UserUnitSwitch(tmp_path)
    old = {
        "crewboard.service": ("[Unit]\nX-Restart-Triggers=/nix/store/old\n[Service]\nType=simple\n", "default.target.wants"),
        "removed.service": ("[Service]\nType=simple\nExecStart=/nix/store/old\n", "default.target.wants"),
    }
    sw.switch(old)
    old_gen = tmp_path / f"gen-{sw.generation}"
    sw.state.unlink()
    staged = {"crewboard.service": ("[Unit]\nX-Restart-Triggers=/nix/store/new\n[Service]\nType=simple\n", "default.target.wants")}

    code, calls = sw.switch(staged, old_gen=old_gen, args=("--record-only",))
    assert code == 0
    assert calls == []
    assert sorted(json.loads(sw.state.read_text(encoding="utf-8"))) == ["crewboard.service", "removed.service"]

    # A second offline switch keeps that record: it still names what runs.
    staged_gen = tmp_path / f"gen-{sw.generation}"
    assert sw.switch(staged, old_gen=staged_gen, args=("--record-only",)) == (0, [])
    assert sorted(json.loads(sw.state.read_text(encoding="utf-8"))) == ["crewboard.service", "removed.service"]

    code, calls = sw.switch(staged, old_gen=tmp_path / f"gen-{sw.generation}")
    assert code == 0
    assert "--user stop removed.service" in calls
    assert "--user restart crewboard.service" in calls


def test_manage_user_units_stops_units_staged_offline_after_a_user_manager_restart(tmp_path: Path) -> None:
    """CREW-117 review: an offline switch adds crewboard, enables a timer and changes vnc; a user manager restart then
    starts them from their wants links. The next managed switch that takes them back must stop the board and the timer
    and restart vnc, though a record from an earlier managed switch exists."""
    sw = _UserUnitSwitch(tmp_path)
    timer = ("[Timer]\nOnCalendar=daily\n", None)
    vnc = ("[Service]\nType=simple\nExecStart=/nix/store/vnc-1\n", "default.target.wants")
    managed = {"vnc.service": vnc, "crewship-token-suggestions.timer": timer}
    assert sw.switch(managed)[0] == 0
    staged = {
        "vnc.service": ("[Service]\nType=simple\nExecStart=/nix/store/vnc-2\n", "default.target.wants"),
        "crewship-token-suggestions.timer": (timer[0], "timers.target.wants"),
        "crewboard.service": (BOARD, "default.target.wants"),
    }
    assert sw.switch(staged, args=("--record-only",)) == (0, [])
    # The user manager restarts here and starts what the staged wants links name.
    code, calls = sw.switch({**managed, "vnc.service": staged["vnc.service"]})
    assert code == 0
    assert "--user stop crewboard.service" in calls
    assert "--user stop crewship-token-suggestions.timer" in calls
    assert "--user restart vnc.service" in calls


def test_manage_user_units_fails_a_service_start_that_fails_after_queueing(tmp_path: Path) -> None:
    """CREW-104 review: a start that hits the start limit fails the switch; systemctl --no-block would report it queued."""
    sw = _UserUnitSwitch(tmp_path)
    code, calls = sw.switch({"crewboard.service": (BOARD, "default.target.wants")}, fail={"start crewboard.service": 1})
    assert code != 0
    assert "--user start crewboard.service" in calls


def test_manage_user_units_disable_stops_timer_then_running_job(tmp_path: Path) -> None:
    """docs/usage.md: disabling usage export or token suggestions stops the timer, then any run in progress. The stops
    come before the user manager reload: in the live proof, a reload first made systemd fail the removed usage timer
    ("Unit to trigger vanished") instead of stopping it."""
    sw = _UserUnitSwitch(tmp_path)
    export = "[Service]\nType=oneshot\nExecStart=/bin/true\n"
    enabled = {
        "crewship-usage.timer": ("[Timer]\nOnBootSec=5min\nUnit=crewship-usage.service\n", "timers.target.wants"),
        "crewship-usage.service": (export, None),
        "crewship-token-suggestions.timer": ("[Timer]\nOnCalendar=daily\n", "timers.target.wants"),
        "crewship-token-suggestions.service": (export, None),
    }
    assert sw.switch(enabled)[0] == 0

    # usage.enabled false removes both units; token_suggestions.enabled false keeps them but drops the timer link.
    disabled = {
        "crewship-token-suggestions.timer": ("[Timer]\nOnCalendar=daily\n", None),
        "crewship-token-suggestions.service": (export, None),
    }
    code, calls = sw.switch(disabled, fail={"crewship-usage.service": 5})
    assert code == 0
    stops = [c for c in calls if c.startswith("--user stop ")]
    assert stops == [
        "--user stop crewship-token-suggestions.timer",
        "--user stop crewship-usage.timer",
        "--user stop crewship-token-suggestions.service",
        "--user stop crewship-usage.service",
    ]
    assert calls.index("--user stop crewship-usage.service") < calls.index("--user daemon-reload")


def test_manage_user_units_reruns_a_timer_check_and_leaves_same_name_replacements(tmp_path: Path) -> None:
    """docs/usage.md: the token suggestions timer starts only after a fresh pass of its receipt check, and a refused
    check keeps it stopped without failing the switch (CREW-104 review). A unit someone else put at a removed unit's
    path is left running (docs/agent-host-move.md)."""
    sw = _UserUnitSwitch(tmp_path)
    check = "[Unit]\nDefaultDependencies=false\n[Service]\nType=oneshot\nRemainAfterExit=true\nExecStart=/bin/false\n"
    units = {
        "crewship-token-suggestions-check.service": (check, "default.target.wants"),
        "crewship-token-suggestions.timer": (
            "[Unit]\nRequires=crewship-token-suggestions-check.service\nAfter=crewship-token-suggestions-check.service\n"
            "[Timer]\nOnCalendar=daily\n",
            "timers.target.wants",
        ),
        "crewboard.service": (BOARD, "default.target.wants"),
    }
    timer_stopped = {"is-active --quiet crewship-token-suggestions.timer": 3}
    rerun = "--user restart crewship-token-suggestions-check.service"
    arm = "--user start crewship-token-suggestions.timer"
    refused = {**timer_stopped, "restart crewship-token-suggestions-check.service": 1}

    code, calls = sw.switch(units, fail=refused)
    assert code == 0
    assert rerun in calls
    assert arm not in calls

    # The timer is still stopped and the check is unchanged: its earlier result does not count, so it runs again.
    code, calls = sw.switch(units, fail=refused)
    assert code == 0
    assert rerun in calls
    assert arm not in calls
    code, calls = sw.switch(units, fail=timer_stopped)
    assert code == 0
    assert calls.index(rerun) < calls.index(arm)

    # A running timer with an unchanged check is left as it is.
    code, calls = sw.switch(units)
    assert code == 0
    assert not any("crewship-token-suggestions-check.service" in c for c in calls)

    # New inputs change the check, which runs again before the running timer is confirmed.
    units["crewship-token-suggestions-check.service"] = (
        "[Unit]\nX-Restart-Triggers=/nix/store/new-inputs\n" + check,
        "default.target.wants",
    )
    code, calls = sw.switch(units)
    assert code == 0
    assert calls.index(rerun) < calls.index(arm)

    # crewboard.service leaves the generation, and the person installs their own unit under that name.
    del units["crewboard.service"]
    sw.linked.discard("crewboard.service")
    sw.linked.discard("default.target.wants/crewboard.service")
    (sw.unit_dir / "crewboard.service").unlink()
    (sw.unit_dir / "crewboard.service").write_text("[Service]\nType=simple\nExecStart=/bin/true\n", encoding="utf-8")
    code, calls = sw.switch(units)
    assert code == 0
    assert not any("crewboard.service" in c for c in calls)


def test_manage_user_units_removal_stops_a_report_started_by_hand(tmp_path: Path) -> None:
    """docs/usage.md: with service management on, removing token suggestions also stops a report started by hand, here
    while the timer was never enabled (CREW-104 review)."""
    sw = _UserUnitSwitch(tmp_path)
    configured = {
        "crewship-token-suggestions.timer": ("[Timer]\nOnCalendar=daily\n", None),
        "crewship-token-suggestions.service": ("[Service]\nType=oneshot\nExecStart=/bin/true\n", None),
    }
    code, calls = sw.switch(configured)
    assert code == 0
    assert not any(c.startswith("--user start ") for c in calls)

    code, calls = sw.switch({})
    assert code == 0
    assert [c for c in calls if c.startswith("--user stop ")] == [
        "--user stop crewship-token-suggestions.timer",
        "--user stop crewship-token-suggestions.service",
    ]


def test_undo_failed_switch_compares_a_rollback_with_the_failed_generation(tmp_path: Path) -> None:
    """CREW-104 review: after a home switch failed during activation, the old home's activation must compare against
    the failed generation, so writeBoundary sets the profile back and linkGeneration removes the failed links. Home
    Manager 5c6bfac9 sets oldGenPath from current-home, which a failed switch never moved."""
    body = _extract_block(
        CREW_HOME, r"home\.activation\.undoFailedSwitch = lib\.hm\.dag\.entryBefore \[ \"writeBoundary\" \] ''(.*?)'';"
    ).replace("''${", "${")
    snippet = tmp_path / "undo-failed-switch.sh"
    snippet.write_text(body, encoding="utf-8")
    gens = {}
    for name in ("old", "failed", "new"):
        gens[name] = tmp_path / f"home-manager-files-{name}"
        gens[name].mkdir()
    profile = tmp_path / "profiles/home-manager"
    profile.parent.mkdir()

    def old_gen_path(profile_gen: str | None, current_home: str | None, activating: str) -> str:
        if profile.is_symlink():
            profile.unlink()
        if profile_gen:
            profile.symlink_to(gens[profile_gen])
        set_old = f'oldGenPath="{gens[current_home]}"; ' if current_home else ""
        script = (
            f'set -euo pipefail; genProfilePath="{profile}"; newGenPath="{gens[activating]}"; {set_old}'
            f'. "{snippet}"; echo "${{oldGenPath-unset}}"'
        )
        run = subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=True)
        return run.stdout.strip()

    # Rollback after a failed switch: the profile names the failed generation, current-home the old one.
    assert old_gen_path("failed", "old", "old") == str(gens["failed"])
    # A normal switch: home-manager set the profile to the new generation before activation.
    assert old_gen_path("new", "old", "new") == str(gens["old"])
    # Rollback after a switch that passed and a check that failed: current-home already names the new generation.
    assert old_gen_path("new", "new", "old") == str(gens["new"])
    # Direct activation of another generation, and activation of the same generation again.
    assert old_gen_path("old", "old", "new") == str(gens["old"])
    assert old_gen_path("old", "old", "old") == str(gens["old"])
    # Another generation while the profile names a third one, as after `nix-env --switch-generation` with no
    # activation: the links on disk can be current-home's, so Home Manager's choice stays.
    assert old_gen_path("failed", "old", "new") == str(gens["old"])
    # First activation: no profile and no current-home. Then a profile someone removed.
    assert old_gen_path(None, None, "new") == "unset"
    assert old_gen_path(None, "old", "old") == str(gens["old"])
