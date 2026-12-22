"""One declared test PATH (weekly architecture review, fix 1).

Each test wrote its own PATH as /usr/bin:/bin. That folder pair holds every system program on
Ubuntu, the only CI host, but only env and sh on NixOS, so NixOS hosts broke the tests one at a
time. tests/host_path.py now owns the PATH, and these tests keep it that way.
"""

import io
import re
import subprocess
import tokenize
from pathlib import Path

import host_path as module
from host_path import host_path

TESTS = Path(__file__).parent
HAND_WRITTEN = re.compile(r"/usr/bin:/bin\b")


def hand_written_paths(path):
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".sh":
        return [
            f"{path.name}:{number}"
            for number, line in enumerate(text.splitlines(), 1)
            if not line.lstrip().startswith("#") and HAND_WRITTEN.search(line)
        ]
    strings = (tokenize.STRING, tokenize.FSTRING_MIDDLE)
    return [
        f"{path.name}:{token.start[0]}"
        for token in tokenize.generate_tokens(io.StringIO(text).readline)
        if token.type in strings and HAND_WRITTEN.search(token.string)
    ]


def test_no_test_writes_its_own_system_path():
    files = sorted(p for p in [*TESTS.glob("*.py"), *TESTS.glob("*.sh")] if p.name not in {"host_path.py", Path(__file__).name})
    found = [hit for path in files for hit in hand_written_paths(path)]
    assert found == [], "use host_path() from tests/host_path.py instead of a literal PATH"


def test_the_guard_finds_a_literal_path_in_code_but_not_in_a_comment(tmp_path):
    sample = tmp_path / "test_sample.py"
    sample.write_text(
        '# the task runs it with PATH=/usr/bin:/bin\n'
        'env = {"PATH": f"{stub}:/usr/bin:/bin"}\n'
    )
    script = tmp_path / "sample.sh"
    script.write_text('# PATH=/usr/bin:/bin\nexport PATH="$fb:/usr/bin:/bin"\n')
    assert hand_written_paths(sample) == ["test_sample.py:2"]
    assert hand_written_paths(script) == ["sample.sh:2"]


def test_the_declared_toolset_comes_after_the_stubs_and_before_the_system(monkeypatch, tmp_path):
    tools = tmp_path / "tools/bin"
    monkeypatch.setenv("CREWSHIP_TEST_TOOLS", str(tools))
    monkeypatch.setattr(module, "NIXOS_SYSTEM", tmp_path / "no-nixos")
    assert host_path(tmp_path / "stub") == f"{tmp_path}/stub:{tools}:/usr/bin:/bin"


def test_without_a_toolset_a_nixos_host_adds_its_system_folder(monkeypatch, tmp_path):
    monkeypatch.delenv("CREWSHIP_TEST_TOOLS", raising=False)
    monkeypatch.setattr(module, "NIXOS_SYSTEM", tmp_path)
    assert host_path() == f"/usr/bin:/bin:{tmp_path}"


def test_a_script_finds_its_tools_in_the_declared_toolset(monkeypatch, tmp_path):
    tools = tmp_path / "tools"
    tools.mkdir()
    marker = tools / "crewship-test-tool"
    marker.write_text("#!/bin/sh\necho from-toolset\n")
    marker.chmod(0o755)
    monkeypatch.setenv("CREWSHIP_TEST_TOOLS", str(tools))
    run = subprocess.run(["sh", "-c", "crewship-test-tool"], env={"PATH": host_path()}, capture_output=True, text=True)
    assert run.stdout == "from-toolset\n"
