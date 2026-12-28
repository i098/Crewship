{ pkgs, system-manager }:
let
  dropIn = timeout: pkgs.writeText "99-crewship-timeout.conf" ''
    [Service]
    TimeoutStopSec=${timeout}
  '';
  gen = timeout: system-manager.lib.makeSystemConfig {
    modules = [{
      nixpkgs.hostPlatform = pkgs.stdenv.hostPlatform.system;
      system-manager.allowAnyDistro = true;
      systemd.tmpfiles.rules = [
        "d /run/systemd/system/crewship-dropin-target.service.d 0755 root root -"
        "L+ /run/systemd/system/crewship-dropin-target.service.d/99-crewship-timeout.conf - root root - ${dropIn timeout}"
      ];
    }];
  };
  v1 = gen "60";
  v2 = gen "300";
in
pkgs.testers.runNixOSTest {
  name = "crewship-system-manager-tmpfiles-reload";
  nodes.host.virtualisation.additionalPaths = [ v1 v2 ];
  testScript = ''
    host.wait_for_unit("multi-user.target")
    host.succeed(
        "cat <<'EOF' > /run/systemd/system/crewship-dropin-target.service\n"
        "[Unit]\n"
        "Description=Crewship drop-in reload target\n"
        "[Service]\n"
        "ExecStart=${pkgs.coreutils}/bin/sleep infinity\n"
        "TimeoutStopSec=90\n"
        "EOF"
    )
    host.succeed("systemctl daemon-reload")
    host.succeed("systemctl start crewship-dropin-target.service")

    def unit_state():
        out = host.succeed(
            "systemctl show crewship-dropin-target.service "
            "-p MainPID -p TimeoutStopUSec -p NeedDaemonReload"
        )
        return dict(line.split("=", 1) for line in out.strip().splitlines())

    initial = unit_state()
    initial_pid = initial["MainPID"]
    assert initial_pid not in ("", "0"), f"unexpected MainPID: {initial}"
    assert initial["TimeoutStopUSec"] == "1min 30s", f"unexpected initial timeout: {initial}"

    with subtest("first switch loads a drop-in created by tmpfiles without restart"):
        host.succeed("${v1}/bin/activate")
        state = unit_state()
        assert state["TimeoutStopUSec"] == "1min", f"expected 1min after v1: {state}"
        assert state["NeedDaemonReload"] == "no", f"expected NeedDaemonReload=no after v1: {state}"
        assert state["MainPID"] == initial_pid, f"unit restarted after v1: {initial} -> {state}"

    with subtest("second switch loads an updated drop-in without restart"):
        host.succeed("${v2}/bin/activate")
        state = unit_state()
        assert state["TimeoutStopUSec"] == "5min", f"expected 5min after v2: {state}"
        assert state["NeedDaemonReload"] == "no", f"expected NeedDaemonReload=no after v2: {state}"
        assert state["MainPID"] == initial_pid, f"unit restarted after v2: {initial} -> {state}"

    with subtest("switching back loads the previous drop-in without restart"):
        host.succeed("${v1}/bin/activate")
        state = unit_state()
        assert state["TimeoutStopUSec"] == "1min", f"expected 1min after rollback: {state}"
        assert state["NeedDaemonReload"] == "no", f"expected NeedDaemonReload=no after rollback: {state}"
        assert state["MainPID"] == initial_pid, f"unit restarted after rollback: {initial} -> {state}"
  '';
}
