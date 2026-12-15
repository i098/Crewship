"""Print the Crewship systemd unit list, /etc tree, and unported steps of a host or rendered config.

Usage: golden.py <system root> <home root> [--live]. Each line is `unit system|user <path>`,
`etc <path> <sha256>`, or (without --live) `unported <step>`.
With --live (a switched host: / and the crew home) only entries whose link chain passes through a
`crewship-render-` store path count, so distro units and files stay out. Without it (the rendered trees)
every entry counts, and absolute links into the crew home resolve inside <home root>.
"""

import hashlib
import os
import sys

HOME = "/home/crew"


def chain(path, home_root, live):
    hops = [path]
    while os.path.islink(path) and len(hops) < 40:
        target = os.readlink(path)
        if not live and target.startswith(HOME + "/"):
            target = home_root + target[len(HOME) :]
        path = os.path.normpath(os.path.join(os.path.dirname(path), target))
        hops.append(path)
    return hops


def entries(top, home_root, live):
    top = os.path.realpath(top)
    for d, dirs, files in os.walk(top):
        for name in sorted(files + [n for n in dirs if os.path.islink(os.path.join(d, n))]):
            hops = chain(os.path.join(d, name), home_root, live)
            if not live or any("-crewship-render-" in h for h in hops):
                yield os.path.relpath(os.path.join(d, name), top), hops[-1]


def main():
    sys_root, home_root, live = sys.argv[1], sys.argv[2], "--live" in sys.argv
    units = os.path.join(sys_root, "etc/systemd/system")
    lines = [f"unit system {p}" for p, _ in entries(units, home_root, live)]
    lines += [
        f"unit user {p}"
        for p, _ in entries(os.path.join(home_root, ".config/systemd/user"), home_root, live)
    ]
    for p, real in entries(os.path.join(sys_root, "etc"), home_root, live):
        if not p.startswith("systemd/system/"):
            lines.append(f"etc {p} {hashlib.sha256(open(real, 'rb').read()).hexdigest()}")
    if not live:
        unported = set()
        for root in (sys_root, home_root):
            path = os.path.join(os.path.dirname(os.path.realpath(root)), "unported")
            if os.path.isfile(path):
                with open(path, encoding="utf-8") as f:
                    for line in f:
                        line = line.rstrip("\n")
                        if not line:
                            continue
                        parts = line.split(": ", 2)
                        unported.add(f"{parts[0]}: {parts[1]}" if len(parts) >= 2 else line)
        lines += [f"unported {line}" for line in unported]
    print("\n".join(sorted(lines)))


if __name__ == "__main__":
    main()
