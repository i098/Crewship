"""Start one service with literal credentials. Never evaluate shell source or log a line."""

import os
import re
import shlex
import stat
import sys
from pathlib import Path


def credentials(name: str) -> dict[str, str]:
    path = Path.home() / ".config/crewship/credentials" / f"{name}.env"
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, encoding="utf-8") as stream:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError
        values = {}
        for line in stream:
            fields = shlex.split(line, comments=True)
            if not fields:
                continue
            if fields[0] == "export":
                fields = fields[1:]
            if len(fields) != 1:
                raise ValueError
            key, sep, value = fields[0].partition("=")
            if not sep or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key) or "\0" in value:
                raise ValueError
            values[key] = value
        return values


def main() -> None:
    service, *cmd = sys.argv[1:]
    keep = {
        "HOME",
        "USER",
        "LANG",
        "PATH",
        "XDG_RUNTIME_DIR",
        "XDG_CONFIG_HOME",
        "DBUS_SESSION_BUS_ADDRESS",
        "STATE_DIRECTORY",
        "NOTIFY_SOCKET",
        "WATCHDOG_USEC",
        "WATCHDOG_PID",
        "INVOCATION_ID",
        "JOURNAL_STREAM",
    }
    values = credentials(service)
    if service == "cards-tunnel":
        token = values[cmd.pop(0)]
        if not token:
            raise ValueError
        selected = {"TUNNEL_TOKEN": token}
    elif service == "imessage":
        keep.update(k for k in os.environ if k.startswith(("FM_", "INSTAGRAM_")))
        keys = {
            "IMESSAGE_DIRECT_SEND_TOKEN",
            "WEB_ACCESS_PASSWORD",
            "ANTHROPIC_API_KEY",
            "ANTHROPIC_OAUTH_TOKEN",
            "ANTHROPIC_BASE_URL",
            "INCEPTION_API_KEY",
        }
        provider = os.getenv("FM_IMESSAGE_DESK_PROVIDER", "omp")
        keys.add(re.sub("[^A-Z0-9]", "_", provider.upper()) + "_API_KEY")
        transports = os.getenv("FM_IMESSAGE_TRANSPORTS", "photon").split()
        required = (
            {"PHOTON_PROJECT_ID", "PHOTON_PROJECT_SECRET"} if "photon" in transports else set()
        )
        if "bluebubbles" in transports:
            relays = os.getenv("FM_BLUEBUBBLES_RELAYS", "").split()
            if not relays:
                raise ValueError
            required.update(relay.rsplit(",", 1)[-1] for relay in relays)
        if not all(values.get(k) for k in required):
            raise ValueError
        keys.update(required)
        selected = {k: values[k] for k in keys if k in values}
    else:
        raise ValueError
    inherited = {k: os.environ[k] for k in keep if k in os.environ}
    os.execvpe(cmd[0], cmd, inherited | selected)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, IndexError):
        sys.exit("Cannot start service. Check the private credential file and executable.")
