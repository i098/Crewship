import fcntl
import json
import os
import signal
import subprocess
import sys
from datetime import timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import jsonschema
import pytest
import yaml
from test_token_suggestions import CUTOFF, ledger_fixture, snapshot_fixture
from test_token_suggestions import report as report

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = json.loads((ROOT / "blueprint/schemas/crewship.schema.json").read_text())
DEFAULTS = yaml.safe_load((ROOT / "blueprint/config/default.yml").read_text())


@pytest.mark.parametrize("settings", [
    {"fm_home": "/srv/reports", "snapshots": ["/srv/saved.json"]},
    {"fm_home": "/srv/reports", "ledger": "/srv/usage.sqlite", "enabled": False},
    {"fm_home": "/srv/reports", "omp_sessions": "/srv/omp/sessions"},
    {"fm_home": "/home/your-user/.reports", "ledger": "/home/your-user/.usage/usage.sqlite",
     "omp_sessions": "/home/your-user/.omp/agent/sessions",
     "snapshots": ["/home/your-user/.reports/saved.json"]},
])
def test_optional_reader_configuration_is_accepted(settings):
    config = {**DEFAULTS, "crewship": {**DEFAULTS["crewship"], "token_suggestions": settings}}
    jsonschema.validate(config, SCHEMA)


@pytest.mark.parametrize("settings", [
    {}, {"fm_home": "relative"}, {"fm_home": "/srv/reports", "enabled": "yes"},
    {"fm_home": "/srv/reports", "ledger": "relative.sqlite"},
    {"fm_home": "/srv/reports", "omp_sessions": "relative"},
    {"fm_home": "/srv/reports", "snapshots": ["/srv/saved.json"] * 9},
    {"fm_home": "/srv/reports", "scan_sessions": True},
])
def test_unsafe_reader_configuration_is_rejected(settings):
    config = {**DEFAULTS, "crewship": {**DEFAULTS["crewship"], "token_suggestions": settings}}
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(config, SCHEMA)


@pytest.mark.parametrize("field", ["fm_home", "ledger", "omp_sessions", "snapshots"])
@pytest.mark.parametrize("path", ["/.", "/..", "/srv/./sessions", "/srv/../sessions",
                                 "/srv/sessions/.", "/srv/sessions/.."])
def test_reader_paths_reject_traversal_components(field, path):
    settings = {"fm_home": "/srv/reports", field: [path] if field == "snapshots" else path}
    config = {**DEFAULTS, "crewship": {**DEFAULTS["crewship"], "token_suggestions": settings}}
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(config, SCHEMA)


def saved_report(path, cutoff):
    end = cutoff.astimezone(ZoneInfo("America/Los_Angeles")).replace(
        hour=0, minute=0, second=0, microsecond=0)
    path.write_text(json.dumps({
        "schema": "caveman.learn.v1", "basis": "inferred", "caveats": [],
        "window": {"from": (end - timedelta(days=1)).isoformat(), "to": end.isoformat()},
        "sinks": [{"sink_id": "recurring_context:repaste:fixture", "evidence": {
            "recurrence_sessions": 3, "occurrences_total": 4, "block_tokens": 200,
            "occurrence_tokens_total": 800}}],
    }))


@pytest.mark.parametrize("failure", ["termination", "startup_deadline", "elapsed_deadline",
                                     "sqlite_termination", "sqlite_deadline"])
def test_interrupted_cli_records_failure_and_preserves_report(tmp_path, report, failure):
    snapshot = tmp_path / "snapshot.json"
    snapshot.write_text(json.dumps(snapshot_fixture(report.windows(CUTOFF))))
    config = {"fm_home": str(tmp_path / "home"), "snapshots": [str(snapshot)]}
    ledger = tmp_path / "usage.sqlite"
    ledger_fixture(ledger, report.windows(CUTOFF))
    config["ledger"] = str(ledger)
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps(config))
    report.publish(config, CUTOFF)
    latest = tmp_path / "home/data/token-savings/latest.md"
    before = latest.read_bytes()
    script = f"""
import builtins, os, runpy, signal, sys, time
sys.path.insert(0, {str(ROOT / "scripts")!r})
original_import = builtins.__import__
def import_source(name, *args, **kwargs):
    module = original_import(name, *args, **kwargs)
    if name == "token_suggestions_sources":
        if {failure!r} == "startup_deadline":
            clock = time.monotonic
            time.monotonic = lambda: clock() + 60
        elif {failure!r} == "elapsed_deadline":
            read_snapshot = module.read_snapshot
            def expire(*args):
                clock = time.monotonic
                time.monotonic = lambda: clock() + 60
                return read_snapshot(*args)
            module.read_snapshot = expire
        elif {failure!r}.startswith("sqlite_"):
            normalize = module.normalized_input
            def interrupt(*args):
                if {failure!r} == "sqlite_termination":
                    os.kill(os.getpid(), signal.SIGTERM)
                else:
                    signal.setitimer(signal.ITIMER_REAL, 0.001)
                    time.sleep(0.05)
                return normalize(*args)
            module.normalized_input = interrupt
        else:
            def terminate(*args):
                os.kill(os.getpid(), signal.SIGTERM)
            module.read_snapshot = terminate
    return module
builtins.__import__ = import_source
sys.argv = ["token_suggestions.py", "--config", {str(config_path)!r},
            "--cutoff", {CUTOFF.isoformat()!r}]
runpy.run_path({str(ROOT / "scripts/token_suggestions.py")!r}, run_name="__main__")
"""
    result = subprocess.run([sys.executable, "-B", "-c", script],
                            capture_output=True, text=True, timeout=10)
    status_path = latest.with_name("status.json")
    assert json.loads(status_path.read_text())["state"] == "failed", result.stderr
    assert result.returncode == 1
    assert latest.read_bytes() == before
    report.publish(config, CUTOFF)
    assert "previous cycle failed" in latest.read_text()


def test_activation_requires_a_completed_cycle_for_exact_inputs(tmp_path, report):
    snapshot = tmp_path / "saved.json"
    saved_report(snapshot, CUTOFF)
    config = {"fm_home": str(tmp_path / "home"), "snapshots": [str(snapshot)]}
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config))
    args = ["--config", str(path), "--check-cycle"]
    assert report.main(args) == 1
    report.publish(config, CUTOFF)
    status = tmp_path / "home/data/token-savings/status.json"
    latest = status.with_name("latest.md")
    before = status.read_bytes(), latest.read_bytes(), snapshot.read_bytes()
    assert report.main(args) == 0
    assert before == (status.read_bytes(), latest.read_bytes(), snapshot.read_bytes())
    fd = os.open(status.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert report.main(args) == 1
    finally:
        os.close(fd)
    assert before == (status.read_bytes(), latest.read_bytes(), snapshot.read_bytes())
    other = tmp_path / "other.json"
    other.write_bytes(snapshot.read_bytes())
    path.write_text(json.dumps({**config, "snapshots": [str(other)]}))
    assert report.main(args) == 1
    path.write_text(json.dumps(config))
    with pytest.raises(ValueError):
        report.publish({**config, "snapshots": []}, CUTOFF)
    assert report.main(args) == 1
    assert latest.read_bytes() == before[1]


@pytest.mark.parametrize("boundary", ["latest.md", "status.json"])
def test_killed_publication_never_proves_a_cycle(tmp_path, report, boundary):
    snapshot = tmp_path / "saved.json"
    saved_report(snapshot, CUTOFF)
    config = {"fm_home": str(tmp_path / "home"), "snapshots": [str(snapshot)]}
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config))
    script = f"""
import os, signal, sys
sys.path.insert(0, {str(ROOT / "scripts")!r})
import token_suggestions as report
write = report.atomic_write
def kill_before(path, content):
    if path.name == {boundary!r}:
        os.kill(os.getpid(), signal.SIGKILL)
    write(path, content)
report.atomic_write = kill_before
sys.exit(report.main(["--config", {str(path)!r}, "--cutoff", {CUTOFF.isoformat()!r}]))
"""
    result = subprocess.run([sys.executable, "-B", "-c", script], capture_output=True,
                            text=True, timeout=120)
    assert result.returncode == -signal.SIGKILL
    assert report.main(["--config", str(path), "--check-cycle"]) == 1


def test_receipt_write_failure_keeps_previous_report(tmp_path, report, monkeypatch):
    snapshot = tmp_path / "saved.json"
    saved_report(snapshot, CUTOFF)
    config = {"fm_home": str(tmp_path / "home"), "snapshots": [str(snapshot)]}
    report.publish(config, CUTOFF)
    latest = tmp_path / "home/data/token-savings/latest.md"
    before = latest.read_bytes()
    data = json.loads(snapshot.read_text())
    data["sinks"][0]["evidence"]["occurrence_tokens_total"] = 1200
    snapshot.write_text(json.dumps(data))
    write = report.atomic_write

    def fail_receipt(path, content):
        if path.name == "status.json" and json.loads(content)["state"] == "complete":
            raise OSError("synthetic receipt write failure")
        write(path, content)

    monkeypatch.setattr(report, "atomic_write", fail_receipt)
    with pytest.raises(OSError, match="synthetic receipt"):
        report.publish(config, CUTOFF)
    assert latest.read_bytes() == before
    assert json.loads(latest.with_name("status.json").read_text())["state"] == "failed"
