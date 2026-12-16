"""imessage-deploy (docs/imessage.md#rolling-deploys): the bridge is rolled out beside the running one, gated, handed
over, and rolled back on failure. The bridge runs against the fake spectrum-ts of test_imessage.py and a stub
systemctl that runs each slot as a plain process, so no real unit, line or text is involved."""

import json
import os
import shutil
import subprocess
import threading
import time

import pytest
from test_imessage import FAKE_UPSTREAM, ROOT, SEND, free_port, publish_json, wait_for

pytestmark = pytest.mark.skipif(
    not (shutil.which("bun") and shutil.which("curl") and shutil.which("flock")),
    reason="needs bun, curl and flock",
)

SYSTEMCTL = r"""#!/bin/bash
# Stub of `systemctl --user`: a slot is `bun bridge.ts` in $DIR/<slot>; the front unit's legacy process runs in $DIR.
shift
[ "${2:-}" = --quiet ] && set -- "$1" "${@:3}"
cmd=$1; name=${2:-}
slot=${name#fm-imessage@}; slot=${slot%.service}
[ "$name" = fm-imessage.service ] && slot=front
pidf=$RUN/$slot.pid
alive() { [ -f "$pidf" ] && kill -0 "$(cat "$pidf")" 2>/dev/null; }
case $cmd in
  start)
    [ "$slot" = front ] && ! [ -f "$RUN/front.legacy" ] && exit 0
    alive && exit 0
    [ -f "$RUN/$slot.failed" ] && exit 1
    if [ -f "$RUN/$slot.spent" ]; then touch "$RUN/$slot.failed"; exit 1; fi
    if [ "$slot" = front ]; then cd "$DIR"; else cd "$DIR/$slot"; export FM_IMESSAGE_SLOT=$slot; fi
    setsid bun bridge.ts >> "$RUN/$slot.log" 2>&1 < /dev/null &
    echo $! > "$pidf" ;;
  stop)
    rm -f "$RUN/$slot.failed"
    alive || exit 0
    pid=$(cat "$pidf"); kill -TERM "$pid"
    for _ in $(seq 150); do kill -0 "$pid" 2>/dev/null || break; sleep 0.1; done
    kill -KILL "$pid" 2>/dev/null; rm -f "$pidf"; [ "$slot" = front ] && rm -f "$RUN/front.legacy"; exit 0 ;;
  is-active) alive && ! [ -f "$RUN/$slot.activating" ] ;;
  reset-failed) rm -f "$RUN/$slot.failed" "$RUN/$slot.spent" ;;
  show)
    case "$*" in
      *MainPID*) if [ "$slot" = front ] && alive; then cat "$pidf"; else echo 0; fi ;;
      *)
        if [ -f "$RUN/$slot.failed" ]; then printf 'failed\nfailed\n'
        elif [ -f "$RUN/$slot.retry" ]; then
          printf 'activating\nauto-restart\n'
          if [ -f "$RUN/$slot.polled" ]; then touch "$RUN/$slot.following"; else touch "$RUN/$slot.polled"; fi
        elif [ -f "$RUN/$slot.activating" ]; then printf 'activating\nstart\n'
        elif alive; then printf 'active\nrunning\n'
        else printf 'inactive\ndead\n'
        fi ;;
    esac ;;
esac
"""


class Rig:
    def __init__(self, tmp_path):
        self.root = tmp_path
        self.dir, self.state, self.fake, self.run = (
            tmp_path / d for d in ("imessage", "state", "fake", "run")
        )
        self.notes = tmp_path / "notes"
        self.cgroup_file = tmp_path / "cgroup"
        self.in_cgroup("app.slice/run-user-shell.scope")
        bin_dir = tmp_path / "bin"
        for d in (
            self.dir,
            self.state,
            self.run,
            bin_dir,
            self.fake / "inbound",
            self.fake / "messages",
            self.fake / "edits",
        ):
            d.mkdir(parents=True)
        (self.fake / "down").write_text("0")
        (self.fake / "typing-down").touch()
        pkg = self.dir / "node_modules/spectrum-ts"
        pkg.mkdir(parents=True)
        (pkg / "package.json").write_text(
            json.dumps(
                {
                    "name": "spectrum-ts",
                    "type": "module",
                    "exports": {".": "./index.js", "./providers/imessage": "./index.js"},
                }
            )
        )
        (pkg / "index.js").write_text(FAKE_UPSTREAM)
        stubs = {
            "systemctl": SYSTEMCTL[SYSTEMCTL.index("\n") + 1 :],
            "omp": "echo ok",
            "fm-inbox": f'printf "%s\\n" "$*" >> {self.notes}',
        }
        for name, body in stubs.items():
            (bin_dir / name).write_text(f"#!/bin/bash\n{body}\n")
            (bin_dir / name).chmod(0o755)
        self.port, self.next_port, card = free_port(), free_port(), free_port()
        self.env = {
            **os.environ,
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "FAKE_DIR": str(self.fake),
            "RUN": str(self.run),
            "DIR": str(self.dir),
            "FM_HOME": str(tmp_path),
            "FM_INBOX_CMD": str(bin_dir / "fm-inbox"),
            "FM_IMESSAGE_OWNER": "+10000000000",
            "FM_IMESSAGE_PORT": str(self.port),
            "FM_IMESSAGE_NEXT_PORT": str(self.next_port),
            "FM_IMESSAGE_CARD_URL": f"http://127.0.0.1:{card}",
            "FM_IMESSAGE_CARD_PORT": str(card),
            "FM_IMESSAGE_RETRY_MS": "20",
            "PHOTON_PROJECT_ID": "fake",
            "PHOTON_PROJECT_SECRET": "fake",
            "STATE_DIRECTORY": str(self.state),
            "FM_IMESSAGE_DIR": str(self.dir),
            "FM_IMESSAGE_TEST": "1",
            "FM_IMESSAGE_TEST_QUIET_MS": "2000",
            "FM_IMESSAGE_TEST_NATIVES": f"test ! -e {self.fake}/natives-broken",
            "FM_DEPLOY_POLL_MS": "200",
            "FM_DEPLOY_GATE_MS": "40000",
            "FM_DEPLOY_OWN_MS": "30000",
            "FM_DEPLOY_BACK_MS": "40000",
            "FM_DEPLOY_CGROUP_FILE": str(self.cgroup_file),
        }
        self.sent_file = self.fake / "sent"

    def in_cgroup(self, path):
        """Names the cgroup that the tool reads instead of /proc/self/cgroup (a cgroup v2 line)."""
        self.cgroup_file.write_text(f"0::/user.slice/user-1000.slice/user@1000.service/{path}\n")

    def stage(self, plant=None):
        """Copies the bridge into <dir>/stage the way the Ansible role does."""
        stage = self.dir / "stage"
        shutil.rmtree(stage, ignore_errors=True)
        shutil.copytree(
            ROOT / "apps/imessage",
            stage,
            ignore=shutil.ignore_patterns("fm-*", "*.test.ts", "bluebubbles-relay"),
        )
        if plant:
            plant(stage)

    def legacy(self):
        """The pre-slot bridge: files directly in <dir>, run by the front unit."""
        shutil.copytree(
            ROOT / "apps/imessage",
            self.dir,
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns("fm-*", "*.test.ts", "bluebubbles-relay"),
        )
        (self.run / "front.legacy").touch()
        subprocess.run(
            ["systemctl", "--user", "start", "fm-imessage.service"], env=self.env, check=True
        )
        wait_for(lambda: self.health(), "the legacy bridge")

    def health(self, port=None):
        r = subprocess.run(
            [
                "curl",
                "-s",
                "-o",
                "/dev/null",
                "-w",
                "%{http_code}",
                "-H",
                "X-Firstmate: 1",
                f"http://127.0.0.1:{port or self.port}/health",
            ],
            capture_output=True,
            text=True,
        )
        return r.stdout == "200"

    def inbound(self, mid):
        publish_json(
            self.fake / "inbound" / f"{mid}.json",
            {
                "id": mid,
                "space": "iMessage;-;+10000000000",
                "sender": "+10000000000",
                "text": "hello",
            },
        )
        wait_for(
            lambda: f"photon-{mid} " in (self.notes.read_text() if self.notes.exists() else ""),
            f"note {mid}",
        )

    def send(self, text):
        r = subprocess.run(
            [str(SEND), "--", text], capture_output=True, text=True, env=self.env, timeout=30
        )
        assert r.returncode == 0, r.stderr

    def sent(self):
        return sorted(self.sent_file.read_text().splitlines()) if self.sent_file.exists() else []

    def deploy(self):
        return subprocess.run(
            ["bun", str(ROOT / "apps/imessage/deploy.ts")],
            capture_output=True,
            text=True,
            env=self.env,
            timeout=180,
        )

    def needed(self):
        return subprocess.run(
            ["bun", str(ROOT / "apps/imessage/deploy.ts"), "needed"],
            capture_output=True,
            text=True,
            env=self.env,
            timeout=60,
        ).returncode

    def gap_during(self, action):
        """Runs action while polling /health; returns (action result, longest stretch in seconds with no answer)."""
        stop, longest, down_since = threading.Event(), [0.0], [None]

        def poll():
            while not stop.is_set():
                now = time.monotonic()
                if self.health():
                    down_since[0] = None
                else:
                    down_since[0] = down_since[0] or now
                    longest[0] = max(longest[0], time.monotonic() - down_since[0])
                time.sleep(0.05)

        thread = threading.Thread(target=poll)
        thread.start()
        try:
            return action(), longest[0]
        finally:
            stop.set()
            thread.join()

    def alive(self, slot):
        return (
            subprocess.run(
                ["systemctl", "--user", "is-active", f"fm-imessage@{slot}.service"], env=self.env
            ).returncode
            == 0
        )

    def active(self):
        return (self.state / "active").read_text().strip()

    def close(self):
        for pidf in self.run.glob("*.pid"):
            try:
                os.kill(int(pidf.read_text()), 9)
            except (OSError, ValueError):
                pass


@pytest.fixture
def rig(tmp_path):
    r = Rig(tmp_path)
    yield r
    r.close()


def test_rolls_out_over_a_running_bridge_and_a_planted_broken_build_rolls_back(rig):
    rig.legacy()
    rig.inbound("m1")
    (rig.fake / "send-hold").touch()  # the legacy bridge holds these texts in its outbox
    rig.send("one")
    rig.send("two")
    rig.stage()

    good, gap = rig.gap_during(rig.deploy)
    assert good.returncode == 0, good.stdout + good.stderr
    print(f"handover gap: {gap:.1f} s")
    assert gap < 30  # the line answers /health again within seconds of the old slot stopping
    assert rig.active() == "blue" and rig.alive("blue") and not (rig.run / "front.pid").exists()
    (rig.fake / "send-hold").unlink()
    wait_for(lambda: len(rig.sent()) == 2, "the held texts")
    assert rig.sent() == ["send one", "send two"]  # each exactly once across the handover

    # the next build comes up with broken natives: the gate fails and the serving slot is never touched
    (rig.fake / "natives-broken").touch()
    (rig.fake / "send-hold").touch()
    rig.send("three")
    rig.stage()
    bad = rig.deploy()
    assert bad.returncode == 1, bad.stdout + bad.stderr
    assert "natives do not load" in bad.stdout
    assert (
        "skipped: natives failed" in bad.stdout
    )  # the paid desk call is not made for a build whose natives do not load
    assert rig.active() == "blue" and rig.alive("blue") and not rig.alive("green")
    (rig.fake / "send-hold").unlink()
    wait_for(lambda: len(rig.sent()) == 3, "the text queued during the failed deploy")
    assert rig.sent() == ["send one", "send three", "send two"]
    assert rig.health()


def test_a_gate_failure_on_the_first_install_leaves_the_state_as_it_was(rig):
    rig.legacy()
    rig.inbound("m1")
    (rig.fake / "natives-broken").touch()
    rig.stage()
    bad = rig.deploy()
    assert bad.returncode == 1 and "natives do not load" in bad.stdout, bad.stdout + bad.stderr
    assert not (rig.state / "active").exists() and rig.alive("front") and rig.health()

    (rig.fake / "natives-broken").unlink()
    good = rig.deploy()
    assert good.returncode == 0, good.stdout + good.stderr
    assert rig.active() == "blue" and rig.alive("blue") and not rig.alive("legacy") and rig.health()


def test_a_slot_that_fails_after_the_handover_rolls_back_to_the_old_slot(rig):
    rig.legacy()
    rig.inbound("m1")
    rig.stage()
    assert rig.deploy().returncode == 0  # first rolling install: legacy to blue
    rig.send("kept")
    wait_for(lambda: rig.sent() == ["send kept"], "the first text")

    rig.stage(plant_after_handover)
    result = rig.deploy()
    assert result.returncode == 1, result.stdout + result.stderr
    assert "rolling back to blue" in result.stdout
    assert rig.active() == "blue" and rig.alive("blue") and rig.health()
    rig.send("after")
    wait_for(lambda: len(rig.sent()) == 2, "a text through the restored slot")
    assert rig.sent() == ["send after", "send kept"]
    wait_for(
        lambda: not list((rig.state / "outbox").glob("*.json")), "an empty outbox"
    )  # no item left behind


PLANT_AFTER_HANDOVER = (
    "memory = new Memory(",
    'if (process.env.FM_IMESSAGE_SLOT) throw new Error("planted failure after the handover");\nmemory = new Memory(',
)


def plant_after_handover(stage):  # the build passes the gate, then dies when it takes the line
    bridge = stage / "bridge.ts"
    bridge.write_text(bridge.read_text().replace(*PLANT_AFTER_HANDOVER, 1))


def test_a_failed_first_install_leaves_the_legacy_slot_and_the_next_deploy_still_works(rig):
    rig.legacy()
    rig.inbound("m1")
    rig.stage(plant_after_handover)
    assert rig.needed() == 3
    failed = rig.deploy()
    assert failed.returncode == 1 and "rolling back to legacy" in failed.stdout, (
        failed.stdout + failed.stderr
    )
    assert rig.active() == "legacy" and rig.alive("legacy") and rig.health()
    assert rig.needed() == 3  # a failed deploy is not recorded, so the next apply tries again

    rig.stage()
    good = rig.deploy()
    assert good.returncode == 0, good.stdout + good.stderr
    assert rig.active() == "blue" and rig.alive("blue") and not rig.alive("legacy") and rig.health()
    assert rig.needed() == 0
    rig.stage(lambda stage: (stage / "extra.ts").write_text("// a new build\n"))
    assert rig.needed() == 3


@pytest.mark.parametrize("new_build", [False, True])
def test_rollout_does_not_reset_an_exhausted_target(rig, new_build):
    rig.legacy()
    rig.inbound("m1")
    rig.stage()
    assert rig.deploy().returncode == 0 and rig.active() == "blue"
    start_limit = rig.run / "green.failed"
    start_limit.touch()
    if new_build:
        rig.stage(plant_after_handover)
    assert rig.deploy().returncode == 1
    assert start_limit.exists() and rig.active() == "blue" and rig.health()


def test_the_confirm_step_fails_when_there_is_no_text_to_read_back(rig):
    rig.legacy()  # no inbound text: the bridge knows no latest text, so a probe would reach no transport
    rig.stage()
    result = rig.deploy()
    assert result.returncode == 1 and "rolling back to legacy" in result.stdout, (
        result.stdout + result.stderr
    )
    assert rig.active() == "legacy" and rig.alive("legacy") and rig.health()


def deploy_while_sending(rig):
    """Runs the deploy while a thread keeps sending texts; returns the deploy result and each send's (exit code, seconds)."""
    results, stop = [], threading.Event()

    def keep_sending():
        n = 0
        while not stop.is_set():
            began = time.monotonic()
            r = subprocess.run(
                [str(SEND), "--", f"text {n}"],
                capture_output=True,
                text=True,
                env=rig.env,
                timeout=200,
            )
            results.append((r.returncode, time.monotonic() - began))
            n += 1
            time.sleep(0.05)

    sender = threading.Thread(target=keep_sending)
    sender.start()
    try:
        deploy = rig.deploy()
    finally:
        stop.set()
        sender.join()
    return deploy, results


def assert_each_text_went_out_once(rig, results):
    assert results and {code for code, _ in results} == {
        0
    }  # no send was refused, whichever side of the handover it hit
    assert max(took for _, took in results) > 1.0, (
        results
    )  # at least one send met the gap and was retried after the 1 s sleep
    wait_for(lambda: len(rig.sent()) == len(results), "every text")
    assert rig.sent() == sorted(f"send text {n}" for n in range(len(results)))  # each exactly once


def test_texts_sent_through_the_handover_wait_for_the_line_and_go_out_exactly_once(rig):
    rig.legacy()
    rig.inbound("m1")
    rig.stage()
    deploy, results = deploy_while_sending(rig)
    assert deploy.returncode == 0, deploy.stdout + deploy.stderr
    assert_each_text_went_out_once(rig, results)


@pytest.mark.parametrize("spent", [False, True])
def test_rollback_respects_the_old_slots_start_budget(rig, spent):
    rig.legacy()
    rig.inbound("m1")
    rig.stage()
    assert rig.deploy().returncode == 0  # first rolling install: legacy to blue
    old_pid = (rig.run / "blue.pid").read_text()
    rig.stage(
        plant_after_handover
    )  # green passes the gate, takes the line and dies: blue is stopped, then restarted
    if spent:
        budget = rig.run / "blue.spent"
        budget.touch()
        deploy = rig.deploy()
        assert deploy.returncode == 1 and "rolling back to blue" in deploy.stdout, (
            deploy.stdout + deploy.stderr
        )
        assert rig.active() == "blue" and not rig.alive("blue") and not rig.health()
        assert budget.exists() and (rig.run / "blue.failed").exists()
        return
    deploy, results = deploy_while_sending(rig)
    assert deploy.returncode == 1 and "rolling back to blue" in deploy.stdout, (
        deploy.stdout + deploy.stderr
    )
    assert rig.active() == "blue" and rig.health()
    assert (rig.run / "blue.pid").read_text() != old_pid
    assert_each_text_went_out_once(rig, results)


@pytest.mark.parametrize("failed_slot, alerts", [("green", True), ("blue", False)])
def test_heal_unit_reports_only_the_active_slot_with_installed_code(tmp_path, failed_slot, alerts):
    """Run the rendered ExecStart while the active slot still has an old self-heal script."""
    import shlex

    from jinja2 import Environment

    jinja = Environment()
    jinja.filters["comment"] = lambda text: "# " + text
    dir_, state, bin_dir = tmp_path / "imessage", tmp_path / "state", tmp_path / "bin"
    for d in (dir_ / "green", state, bin_dir):
        d.mkdir(parents=True)
    (dir_ / "green/selfheal.ts").write_text('throw new Error("used the rollback slot");')
    (state / "active").write_text("green\n")
    (bin_dir / "bun").symlink_to(shutil.which("bun"))
    shutil.copyfile(ROOT / "apps/imessage/selfheal.ts", bin_dir / "imessage-selfheal.ts")
    shutil.copyfile(ROOT / "apps/imessage/ownership.ts", bin_dir / "ownership.ts")
    unit = jinja.from_string(
        (ROOT / "blueprint/ansible/templates/fm-imessage-heal@.service.j2").read_text()
    ).render(
        ansible_managed="test",
        crewship_imessage_dir=str(dir_),
        crewship_local_bin=str(bin_dir),
        crewship_firstmate_dir=str(tmp_path),
    )
    start = next(
        line.removeprefix("ExecStart=")
        for line in unit.splitlines()
        if line.startswith("ExecStart=")
    )
    slot_env = next(
        line.removeprefix("Environment=")
        for line in unit.splitlines()
        if line.startswith("Environment=FM_IMESSAGE_SLOT=")
    )
    slot_key, slot_value = slot_env.split("=", 1)
    out = tmp_path / "out"
    env = {
        **os.environ,
        "STATE_DIRECTORY": str(state),
        "FM_IMESSAGE_SEND": "false",
        "FM_IMESSAGE_PORT": "1",
        "FM_IMESSAGE_ALERT_STATUS": str(out),
        slot_key: slot_value.replace("%i", failed_slot),
    }
    for _ in range(2):
        subprocess.run(shlex.split(start), cwd=dir_, env=env, check=True)
    assert out.exists() == alerts
    if alerts:
        [line] = out.read_text().splitlines()
        assert "iMessage slot green exhausted its retries" in line


@pytest.mark.parametrize("mainpid, stops", [("", False), ("4242", True)])
def test_the_front_unit_stops_the_slots_only_when_it_is_stopped_on_purpose(
    tmp_path, mainpid, stops
):
    """ExecStop as rendered, with systemd's ${MAINPID} substitution applied (it is empty when the process exited on its own)."""
    import shlex

    from jinja2 import Environment

    jinja = Environment()
    jinja.filters["comment"] = lambda text: "# " + text
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "bun").write_text('#!/bin/bash\necho "$*" >> "$OUT"\n')
    (bin_dir / "bun").chmod(0o755)
    unit = jinja.from_string(
        (ROOT / "blueprint/ansible/templates/fm-imessage.service.j2").read_text()
    ).render(
        ansible_managed="test", crewship_imessage_dir=str(tmp_path), crewship_local_bin=str(bin_dir)
    )
    stop = next(
        line.removeprefix("ExecStop=") for line in unit.splitlines() if line.startswith("ExecStop=")
    )
    out = tmp_path / "out"
    subprocess.run(
        shlex.split(stop.replace("${MAINPID}", mainpid)),
        env={**os.environ, "OUT": str(out)},
        check=True,
    )
    assert out.exists() == stops
    if stops:
        assert out.read_text().strip().endswith("imessage-deploy.ts stop-all")


def test_an_sdk_upgrade_that_breaks_the_gate_leaves_the_old_slot_on_its_own_modules(rig):
    rig.legacy()
    rig.stage(plant_after_handover)
    assert (
        rig.deploy().returncode == 1
    )  # the first install snapshots the legacy slot, then rolls back to it
    legacy_sdk = rig.dir / "legacy/node_modules/spectrum-ts"
    before = (legacy_sdk / "package.json").read_text(), (legacy_sdk / "index.js").read_text()

    sdk = rig.dir / "node_modules/spectrum-ts"  # what `bun add spectrum-ts@<new>` leaves in <dir>
    (sdk / "package.json").write_text(
        json.dumps({**json.loads((sdk / "package.json").read_text()), "version": "9.9.9"})
    )
    (sdk / "index.js").write_text('throw new Error("the new SDK does not load");\n')
    rig.stage()
    failed = rig.deploy()
    assert failed.returncode == 1 and "legacy was not touched" in failed.stdout, (
        failed.stdout + failed.stderr
    )
    assert (
        (legacy_sdk / "package.json").read_text(),
        (legacy_sdk / "index.js").read_text(),
    ) == before
    assert rig.active() == "legacy" and rig.alive("legacy") and rig.health()
    for verb in (
        "stop",
        "start",
    ):  # a restart of the old slot, as a rollback does, loads the modules it kept
        subprocess.run(
            ["systemctl", "--user", verb, "fm-imessage@legacy.service"], env=rig.env, check=True
        )
    wait_for(rig.health, "legacy restarted on its own modules")
    assert (
        rig.needed() == 3
    )  # the SDK is part of what a deploy records, so the failed upgrade is retried


def test_stop_all_waits_out_a_short_lock_hold_and_still_stops_the_slots(rig):
    rig.stage()
    assert rig.deploy().returncode == 0 and rig.alive("blue")
    holder = subprocess.Popen(
        ["flock", str(rig.state / "deploy.lock"), "sleep", "1.5"]
    )  # what follow's poll does for a moment
    try:
        time.sleep(0.3)
        result = subprocess.run(
            ["bun", str(ROOT / "apps/imessage/deploy.ts"), "stop-all"],
            capture_output=True,
            text=True,
            env=rig.env,
            timeout=60,
        )
    finally:
        holder.wait()
    assert result.returncode == 0, result.stderr
    assert not rig.alive("blue")


def test_front_leaves_an_exhausted_active_slot_failed(rig):
    (rig.state / "active").write_text("green\n")
    retry, failed = rig.run / "green.retry", rig.run / "green.failed"
    retry.touch()
    command = ["bun", str(ROOT / "apps/imessage/deploy.ts"), "follow"]
    env = {**rig.env, "FM_DEPLOY_FOLLOW_MS": "10"}
    with subprocess.Popen(
        command, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    ) as front:
        try:
            wait_for(
                (rig.run / "green.following").exists,
                "the front to follow a retry after boot",
                timeout=4,
            )
            failed.touch()
            out, _ = front.communicate(timeout=5)
        finally:
            if front.poll() is None:
                front.kill()
    assert front.returncode == 78, out
    assert out.splitlines() == ["imessage-deploy: no slot serves the line (active: green)"]
    assert failed.exists(), "the front must not clear the slot's systemd start limit"

    retry.unlink()
    rig.stage()
    (rig.dir / "stage").rename(rig.dir / "green")
    restarted = subprocess.run(command, env=env, capture_output=True, text=True, timeout=10)
    assert restarted.returncode == 78, restarted.stdout + restarted.stderr
    assert failed.exists()
    assert not rig.health()

    recovered = subprocess.run(
        [*command[:-1], "recover"], env=env, capture_output=True, text=True, timeout=10
    )
    assert recovered.returncode == 0, recovered.stdout + recovered.stderr
    wait_for(rig.health, "explicit recovery to start the active slot", timeout=15)


def test_front_does_not_stay_down_when_the_active_slot_was_stopped(rig):
    rig.stage()
    assert rig.deploy().returncode == 0 and rig.active() == "blue"
    subprocess.run(
        ["systemctl", "--user", "stop", "fm-imessage@blue.service"], env=rig.env, check=True
    )
    command = ["bun", str(ROOT / "apps/imessage/deploy.ts"), "follow"]
    env = {**rig.env, "FM_DEPLOY_FOLLOW_MS": "10"}
    with subprocess.Popen(
        command, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
    ) as front:
        try:
            wait_for(rig.health, "boot to start the stopped slot", timeout=20)
            subprocess.run(
                ["systemctl", "--user", "stop", "fm-imessage@blue.service"], env=rig.env, check=True
            )  # a deploy attempt stops it
            out, _ = front.communicate(timeout=10)
        finally:
            if front.poll() is None:
                front.kill()
    assert front.returncode not in (0, 78), f"78 keeps systemd from restarting the front: {out}"
    assert "no slot serves the line (active: blue)" in out
    restarted = subprocess.Popen(
        command, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )  # systemd's restart of the front
    try:
        wait_for(rig.health, "the restarted front to start the slot", timeout=20)
    finally:
        restarted.kill()


def test_every_start_of_a_slot_starts_the_front_unit(tmp_path):
    """ExecStartPost of the unit file (it has no template variable): systemd runs it on each start of a slot, including its own Restart=."""
    import shlex

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "systemctl").write_text('#!/bin/bash\necho "$*" >> "$OUT"\n')
    (bin_dir / "systemctl").chmod(0o755)
    unit = (ROOT / "blueprint/ansible/templates/fm-imessage@.service.j2").read_text()
    post = next(
        line.removeprefix("ExecStartPost=-")
        for line in unit.splitlines()
        if line.startswith("ExecStartPost=-")
    )
    out = tmp_path / "out"
    subprocess.run(
        shlex.split(post),
        env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "OUT": str(out)},
        check=True,
    )
    assert out.read_text().split() == ["--user", "start", "--no-block", "fm-imessage.service"]


def test_the_usage_line_names_the_file_that_a_host_has(rig):
    result = subprocess.run(
        ["bun", str(ROOT / "apps/imessage/deploy.ts"), "bogus"],
        capture_output=True,
        text=True,
        env=rig.env,
        timeout=30,
    )
    assert (
        result.returncode != 0
        and "imessage-deploy.ts [needed|follow|stop-all|recover]" in result.stderr
    )


def test_a_command_line_in_the_systemctl_variable_runs_its_program_with_the_leading_arguments(rig):
    log = rig.root / "argv"
    stub = rig.root / "bin/systemctl"
    stub.write_text(f'#!/bin/bash\necho "$*" >> {log}\n')
    rig.env["FM_DEPLOY_SYSTEMCTL"] = "systemctl --user"
    assert (
        rig.deploy().returncode != 0
    )  # the stub starts nothing, so the gate fails after its first calls
    first = log.read_text().splitlines()[0].split()
    assert first[:2] == ["--user", "--user"] and first[2] != "--user"


@pytest.mark.parametrize(
    "cgroup, unit",
    [
        ("app.slice/fm-imessage@blue.service", "fm-imessage@blue.service"),
        ("app.slice/fm-imessage@green.service/sub.scope", "fm-imessage@green.service"),
        ("app.slice/fm-imessage.service", "fm-imessage.service"),
    ],
)
def test_a_deploy_inside_a_bridge_cgroup_is_refused_and_changes_nothing(rig, cgroup, unit):
    rig.stage()
    rig.in_cgroup(cgroup)
    result = rig.deploy()
    assert (
        result.returncode != 0 and unit in result.stdout and len(result.stdout.splitlines()) == 1
    ), result.stdout + result.stderr
    assert (
        not (rig.state / "active").exists()
        and not (rig.dir / "blue").exists()
        and not rig.alive("blue")
    )
    assert not (rig.state / "deploys.jsonl").exists() and not list(rig.dir.glob("*.bak-*"))


def test_a_deploy_beside_the_bridge_units_runs(rig):
    rig.stage()
    rig.in_cgroup(
        "app.slice/fm-imessage-heal@blue.service"
    )  # a unit whose name only starts like a bridge unit
    result = rig.deploy()
    assert result.returncode == 0 and rig.alive("blue"), result.stdout + result.stderr


def test_the_modes_that_the_units_run_stay_allowed_inside_their_cgroups(rig):
    rig.stage()
    assert rig.deploy().returncode == 0 and rig.alive("blue")
    rig.in_cgroup("app.slice/fm-imessage@blue.service")
    assert rig.needed() == 0  # a slot's process may ask
    rig.in_cgroup("app.slice/fm-imessage.service")
    result = subprocess.run(
        ["bun", str(ROOT / "apps/imessage/deploy.ts"), "stop-all"],
        capture_output=True,
        text=True,
        env=rig.env,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr  # the front unit's ExecStop
    assert not rig.alive("blue")


def test_a_swap_keeps_a_copy_of_the_old_slot_and_records_the_deploy(rig):
    import hashlib

    rig.stage()
    first = rig.deploy()
    assert first.returncode == 0 and rig.active() == "blue", first.stdout + first.stderr
    rig.inbound("m1")  # the confirm step of the next deploy reads the latest text back
    (rig.dir / "blue/marker.txt").write_text("the first build")
    rig.stage()
    second = rig.deploy()
    assert second.returncode == 0 and rig.active() == "green", second.stdout + second.stderr
    (backup,) = rig.dir.glob("blue.bak-*")  # the old slot, kept beside itself
    assert (backup / "marker.txt").read_text() == "the first build" and (
        backup / "bridge.ts"
    ).read_bytes() == (rig.dir / "blue/bridge.ts").read_bytes()
    assert (backup / "node_modules/spectrum-ts/package.json").exists()
    rows = [json.loads(line) for line in (rig.state / "deploys.jsonl").read_text().splitlines()]
    head = subprocess.run(
        ["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    assert [r["slot"] for r in rows] == ["blue", "green"]
    assert all(
        set(r) == {"time", "slot", "commit", "bridge_sha256"} and r["commit"] == head for r in rows
    )
    assert (
        rows[1]["bridge_sha256"]
        == hashlib.sha256((rig.dir / "green/bridge.ts").read_bytes()).hexdigest()
    )
    assert str(rig.root) not in (rig.state / "deploys.jsonl").read_text()
    rig.stage()
    third = rig.deploy()
    assert third.returncode == 0, third.stdout + third.stderr
    assert len(list(rig.dir.glob("green.bak-*"))) == 1 and backup.exists()  # an older copy stays


def test_the_record_names_no_commit_when_the_source_is_not_a_git_worktree(rig):
    rig.stage()
    rig.env["FM_DEPLOY_SOURCE_DIR"] = str(rig.root)
    assert rig.deploy().returncode == 0
    (row,) = [json.loads(line) for line in (rig.state / "deploys.jsonl").read_text().splitlines()]
    assert row["commit"] == "none" and row["slot"] == "blue"
    assert not list(rig.dir.glob("*.bak-*"))  # the first install has no old slot to keep


def test_a_slot_that_is_still_starting_is_waited_for_and_the_deploy_stays_gated(rig):
    rig.stage()
    assert rig.deploy().returncode == 0 and rig.active() == "blue"
    rig.inbound("m1")
    (
        rig.run / "blue.activating"
    ).touch()  # systemd says activating, as in the first minutes after a restart
    threading.Timer(2, lambda: (rig.run / "blue.activating").unlink()).start()
    result = rig.deploy()
    assert result.returncode == 0, result.stdout + result.stderr
    assert "serving slot: blue" in result.stdout and "green passed the gate" in result.stdout
    assert rig.active() == "green" and rig.health()


@pytest.mark.parametrize("exhausted", [False, True])
def test_a_failed_deploy_on_a_downed_line_preserves_the_previous_slot(rig, exhausted):
    rig.stage()
    assert rig.deploy().returncode == 0 and rig.active() == "blue"
    subprocess.run(
        ["systemctl", "--user", "stop", "fm-imessage@blue.service"], env=rig.env, check=True
    )
    assert not rig.health()
    start_limit = rig.run / "blue.failed"
    if exhausted:
        start_limit.touch()
    rig.stage(plant_after_handover)
    failed = rig.deploy()
    assert failed.returncode == 1 and "serving slot: none" in failed.stdout, (
        failed.stdout + failed.stderr
    )
    assert rig.active() == "blue" and not rig.alive("green")
    if exhausted:
        assert start_limit.exists() and not rig.alive("blue")
    else:
        wait_for(rig.health, "the previous slot serving again")


def test_a_host_chosen_desk_model_is_rendered_as_vetted():
    """Issue 1655: an install renders the config's desk model into the unit and vets it, so the bridge keeps it."""
    from jinja2 import Environment

    jinja = Environment()
    jinja.filters.update(
        comment=lambda t: "# " + t, dirname=os.path.dirname, ternary=lambda v, y, n: y if v else n
    )
    template = jinja.from_string(
        (ROOT / "blueprint/ansible/templates/fm-imessage@.service.j2").read_text()
    )

    def render(imessage):
        return template.render(
            ansible_managed="x",
            crewship_cfg={"imessage": {"owner": "", **imessage}},
            crewship_local_bin="/b",
            crewship_imessage_dir="/d",
            crewship_firstmate_dir="/f",
            crewship_imessage_desk_provider=imessage.get("desk_provider", "omp"),
            crewship_imessage_desk_model=imessage.get("desk_model", "claude-haiku-5-5"),
            crewship_imessage_desk_reasoning="off",
            crewship_imessage_supervisor_model="",
            crewship_imessage_owner_name="o",
            crewship_instagram_dm_backend="",
        )

    assert 'Environment="FM_IMESSAGE_DESK_VETTED=wafer Some-Model"' in render(
        {"desk_provider": "wafer", "desk_model": "Some-Model"}
    )
    assert "DESK_VETTED" not in render({})


def test_deploy_handles_readonly_symlinked_stage_and_node_modules(tmp_path):
    """Nix home-manager links stage files and node_modules into a read-only store; deploy must dereference and hash them."""
    store = tmp_path / "nix-store"
    store_stage = store / "stage"
    store_mods = store / "node_modules" / "spectrum-ts"
    store_stage.mkdir(parents=True)
    store_mods.mkdir(parents=True)
    bridge_src = store_stage / "bridge.ts"
    bridge_src.write_text('console.log("v1");\n')
    (store_mods / "package.json").write_text('{"name":"spectrum-ts","version":"1.0.0"}\n')
    # Make store entries read-only like /nix/store.
    bridge_src.chmod(0o444)
    (store_mods / "package.json").chmod(0o444)
    store_stage.chmod(0o555)
    store_mods.chmod(0o555)
    (store / "node_modules").chmod(0o555)

    try:
        imessage_dir = tmp_path / "imessage"
        (imessage_dir / "stage").mkdir(parents=True)
        (imessage_dir / "stage" / "bridge.ts").symlink_to(bridge_src)
        (imessage_dir / "node_modules").symlink_to(store / "node_modules")
        state_dir = tmp_path / "state"
        state_dir.mkdir()
        unit_dir = tmp_path / "units"
        unit_dir.mkdir()

        # Run deploy.ts `needed` against symlinked stage + node_modules (must exit 3, not crash or ignore symlinks).
        fake_sc = tmp_path / "fake-systemctl"
        fake_sc.write_text("#!/bin/sh\nexit 0\n")
        fake_sc.chmod(0o755)
        env = {
            **os.environ,
            "HOME": str(tmp_path),
            "FM_IMESSAGE_DIR": str(imessage_dir),
            "STATE_DIRECTORY": str(state_dir),
            "FM_DEPLOY_UNIT_DIR": str(unit_dir),
            "FM_DEPLOY_SYSTEMCTL": str(fake_sc),
        }
        bun_bin = shutil.which("bun")
        if bun_bin is None:
            pytest.skip("bun not installed")

        res = subprocess.run(
            [bun_bin, str(ROOT / "apps/imessage/deploy.ts"), "needed"],
            env=env,
            capture_output=True,
            text=True,
        )
        assert res.returncode == 3, res.stdout + res.stderr

        # Verify dereferenced copy produces a writable slot with node_modules even from a read-only store.
        script = (
            'import { chmodSync, cpSync, existsSync, statSync } from "node:fs";\n'
            f"const dir = {json.dumps(str(imessage_dir))};\n"
            "cpSync(`${dir}/stage`, `${dir}/blue`, { recursive: true, dereference: true });\n"
            "chmodSync(`${dir}/blue`, 0o755);\n"
            "cpSync(`${dir}/node_modules`, `${dir}/blue/node_modules`, { recursive: true, dereference: true });\n"
            "if (!existsSync(`${dir}/blue/bridge.ts`) || !existsSync(`${dir}/blue/node_modules/spectrum-ts/package.json`)) process.exit(2);\n"
            "if (statSync(`${dir}/blue/bridge.ts`).isSymbolicLink()) process.exit(3);\n"
        )
        copy_res = subprocess.run([bun_bin, "-e", script], capture_output=True, text=True)
        assert copy_res.returncode == 0, copy_res.stdout + copy_res.stderr
    finally:
        # Restore write permissions so pytest tmp_path cleanup succeeds.
        for p in [store_stage, store_mods, store / "node_modules"]:
            p.chmod(0o755)
        bridge_src.chmod(0o644)
        (store_mods / "package.json").chmod(0o644)
