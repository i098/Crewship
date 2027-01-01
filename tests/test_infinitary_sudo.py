"""Infinitary's install steps reach only its own updater (blueprint/maintenance/update-rights/sudo.sh)."""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

import pytest
from host_path import host_path

ROOT = Path(__file__).resolve().parent.parent
RIGHTS = ROOT / "blueprint/maintenance/update-rights"
STAGE = "echo infinitary:ready; : infinitary:deb infinitary:received"
JOIN = 'cp "$1" "$d/i.deb"; apt-get install -y --allow-downgrades "$d/i.deb"'
PACKAGE = b"a package\nwith more than one line\n"
SHA256 = hashlib.sha256(PACKAGE).hexdigest()


def _write_exe(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8")
    path.chmod(0o755)
    return path


class Host:
    """A computer whose real sudo allows the named commands and records each one it runs."""

    def __init__(
        self, folder: Path, *, installed: bool, allows: tuple[str, ...], version: str
    ) -> None:
        self.ran = folder / "ran"
        self.ran.touch()
        self.folder = folder
        self.updater = folder / "infinitary-update"
        self.first_install = folder / "first-install"
        if installed:
            _write_exe(self.updater, "#!/bin/sh\n")
        allowed = "|".join(f"'{name}'*" for name in allows) or "''"
        real_sudo = _write_exe(
            folder / "real-sudo",
            f"""#!/bin/sh
case "$*" in
{allowed}) echo "$*" | head -n 1 >>'{self.ran}' ;;
*) echo "sudo: a password is required" >&2; exit 1 ;;
esac
""",
        )
        stubs = folder / "bin"
        stubs.mkdir()
        _write_exe(stubs / "dpkg-deb", f"#!/bin/sh\necho '{version}'\n")
        shim = (RIGHTS / "sudo.sh").read_text(encoding="utf-8")
        for name, path in {
            "/usr/bin/sudo": real_sudo,
            "/opt/infinitary/resources/updater/infinitary-update": self.updater,
            "@firstInstall@": self.first_install,
        }.items():
            shim = shim.replace(name, str(path))
        self.shim = _write_exe(folder / "sudo", shim)
        self.path = host_path(stubs)

    def sudo(self, *words: str, stdin: bytes = b"") -> subprocess.CompletedProcess[bytes]:
        (self.folder / "tmp").mkdir(exist_ok=True)
        return subprocess.run(
            [str(self.shim), *words],
            input=stdin,
            env={"PATH": self.path, "TMPDIR": str(self.folder / "tmp")},
            capture_output=True,
            check=False,
        )

    def stage(self, stdin: bytes, sha256: str = SHA256) -> subprocess.CompletedProcess[bytes]:
        return self.sudo(
            "-n",
            "--",
            "/bin/sh",
            "-c",
            STAGE,
            "firstmate",
            str(len(PACKAGE)),
            sha256,
            "install",
            stdin=stdin,
        )

    def commands(self) -> list[str]:
        return self.ran.read_text(encoding="utf-8").replace(f"{self.folder}/", "").splitlines()


@pytest.fixture
def host(tmp_path: Path):
    def make(
        *,
        installed: bool = True,
        allows: tuple[str, ...] | None = None,
        version: str = "0.8.24~alpha.304",
    ):
        narrow = (f"-n {tmp_path}/infinitary-update", f"-n {tmp_path}/first-install")
        return Host(
            tmp_path,
            installed=installed,
            allows=narrow if allows is None else allows,
            version=version,
        )

    return make


SENT = b"infinitary:deb\n" + PACKAGE + b"install\n"


@pytest.mark.parametrize(
    ("installed", "version", "command"),
    [
        (True, "0.8.24~alpha.304", "-n infinitary-update alpha 0.8.24-alpha.304"),
        (True, "0.8.24", "-n infinitary-update stable 0.8.24"),
        (False, "0.8.24~alpha.304", "-n first-install 0.8.24-alpha.304"),
    ],
)
def test_the_install_step_installs_the_published_version_of_the_sent_package(
    host, installed, version, command
) -> None:
    computer = host(installed=installed, version=version)
    ran = computer.stage(SENT)
    assert ran.returncode == 0, ran.stderr
    assert ran.stdout == b"infinitary:ready\ninfinitary:received\n"
    assert computer.commands()[-1] == command
    assert list((computer.folder / "tmp").iterdir()) == []


@pytest.mark.parametrize(
    ("sent", "sha256", "code"),
    [
        (b"", SHA256, 6),
        (SENT.removesuffix(b"install\n"), SHA256, 6),
        (SENT, "0" * 64, 4),
    ],
    ids=["let go before the package", "let go before the install", "another package"],
)
def test_a_step_that_is_let_go_or_sends_another_package_installs_nothing(
    host, sent, sha256, code
) -> None:
    computer = host()
    assert computer.stage(sent, sha256).returncode == code
    assert computer.commands() == ["-n infinitary-update check"]


@pytest.mark.parametrize(("sha256", "installs"), [(SHA256, True), ("0" * 64, False)])
def test_the_join_command_installs_only_the_package_it_checked(
    host, tmp_path, sha256, installs
) -> None:
    computer = host(installed=False)
    package = tmp_path / "infinitary.deb"
    package.write_bytes(PACKAGE)
    ran = computer.sudo("/bin/sh", "-c", JOIN, "firstmate", str(package), "crew", sha256)
    assert (ran.returncode == 0) is installs
    assert ("-n first-install 0.8.24-alpha.304" in computer.commands()) is installs


def test_the_look_finds_the_install_right_where_the_rule_gives_it(host) -> None:
    assert host().sudo("-n", "true").returncode == 0


def test_the_look_of_an_account_with_no_rule_gets_sudos_own_answer(host) -> None:
    computer = host(allows=())
    look = computer.sudo("-n", "true")
    assert look.returncode == 1
    assert look.stderr == b"sudo: a password is required\n"
    assert computer.stage(SENT).returncode == 1


@pytest.mark.parametrize(
    "words", [("-n", "sh", "-c", "id"), ("-n", "--", "/bin/sh", "-c", "id -u"), ("-n", "id")]
)
def test_any_other_command_stays_refused_by_sudo(host, words) -> None:
    computer = host()
    ran = computer.sudo(*words)
    assert ran.returncode == 1
    assert ran.stderr == b"sudo: a password is required\n"
    assert computer.commands() == []


def test_an_account_with_full_sudo_runs_the_steps_unchanged(host) -> None:
    computer = host(allows=("-n",))
    computer.stage(SENT)
    assert computer.commands() == [
        "-n true",
        f"-n -- /bin/sh -c {STAGE} firstmate {len(PACKAGE)} {SHA256} install",
    ]
