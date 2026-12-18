"""The worker image's base package step keeps the build going when snapshot.ubuntu.com fails.

Runs 50017546844 and 50024009931 failed on it: the service was slow and answered 502 and 503
for minutes, longer than apt's own retries. A healthy snapshot stays the only source, because
a mirror in the middle of a sync failed the same step before (#1819).
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

DOCKERFILE = Path(__file__).parents[1] / "Dockerfile"

# The entries of ubuntu:latest's own ubuntu.sources.
UBUNTU_SOURCES = """\
Types: deb
URIs: http://archive.ubuntu.com/ubuntu/
Suites: resolute resolute-updates resolute-backports
Components: main universe restricted multiverse
Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg

Types: deb
URIs: http://security.ubuntu.com/ubuntu/
Suites: resolute-security
Components: main universe restricted multiverse
Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg
"""

# Reads the sources that the step selects, and like apt it exits 100 when a fetch fails or
# when a source has no index yet. A package that was downloaded needs no second fetch.
APT_GET = """\
#!/bin/sh
root={root}
sources=$root/etc/apt/sources.list.d
for arg; do
    case $arg in Dir::Etc::SourceParts=*) sources=${{arg#*=}};; esac
done
hosts=$(sed -nE 's#^URIs: https?://([^/]+)/.*#\\1#p' "$sources"/*.sources | sort -u | paste -sd+)
fetch() {{
    case $hosts-{outage} in
        snapshot.ubuntu.com-$1) exit 100;;
        snapshot.ubuntu.com-slow-$1) sleep 60;;
    esac
}}
case " $* " in
    *" update "*) fetch update; touch "$root/index-$hosts";;
    *" --download-only "*) [ -e "$root/index-$hosts" ] || exit 100; fetch download; touch "$root/debs-$hosts";;
    *" install "*)
        [ -e "$root/index-$hosts" ] || exit 100
        [ -e "$root/debs-$hosts" ] || fetch download
        echo "$hosts" >> "$root/installed-from";;
esac
"""


@pytest.mark.parametrize("outage", ["none", "update", "download", "slow-update", "slow-download"])
def test_base_packages_install_through_a_snapshot_outage(tmp_path, outage):
    step = next(
        run
        for run in re.findall(r"^RUN ((?:.*\\\n)*.*)$", DOCKERFILE.read_text(), re.M)
        if "/tmp/snapshot-sources" in run
    )
    for directory in ("etc/apt/sources.list.d", "tmp", "var/lib/apt/lists", "bin"):
        (tmp_path / directory).mkdir(parents=True)
    (tmp_path / "etc/apt/sources.list.d/ubuntu.sources").write_text(UBUNTU_SOURCES)
    # Cuts any limit the step sets to half a second, but only for a slow service: a busy host
    # must not time out a healthy one.
    limit = f"{shutil.which('timeout')} 0.5" if outage.startswith("slow") else ""
    stubs = {
        "apt-get": APT_GET.format(root=tmp_path, outage=outage),
        "timeout": f'#!/bin/sh\nshift\nexec {limit} "$@"\n',
    }
    for name, text in stubs.items():
        (tmp_path / "bin" / name).write_text(text)
        (tmp_path / "bin" / name).chmod(0o755)

    script = re.sub(r"(?<![\w.:/}])/(etc|tmp|var)/", rf"{tmp_path}/\1/", step)
    result = subprocess.run(
        ["sh", "-c", f'PATH="{tmp_path}/bin:$PATH"; {script}'],
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert result.returncode == 0, result.stderr
    source = "snapshot.ubuntu.com" if outage == "none" else "archive.ubuntu.com+security.ubuntu.com"
    assert (tmp_path / "installed-from").read_text().splitlines() == [source]
