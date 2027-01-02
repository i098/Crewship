#!/usr/bin/env python3
import collections
import errno
import grp
import hashlib
import itertools
import json
import os
import pwd
import re
import secrets
import sqlite3
import stat
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

LIB = Path(__file__).resolve().parent
STATE = Path(os.environ.get("STATE_DIRECTORY", "/var/lib/crew-key-sweep"))
REQUIRED_SKIPS = {"/root/backups-archive", "/home/administrator/ops-secrets", "/opt/secrets"}
SYSTEM_HOMES = ("/bin", "/sbin", "/usr", "/dev", "/run", "/proc", "/sys", "/nonexistent")
FIXED_ROOTS = {"/root", "/home", "/etc", "/srv", "/var/log"}
SCANNER_OPTIONS = ("--no-banner", "--no-color", "--ignore-gitleaks-allow", "--exit-code", "0",
                   "--log-level", "warn", "--report-format", "template", "--report-path", "-")
FILES_PER_SCAN = 5000
FILES_PER_READ = 20000
READERS = 16
LONGEST_CHECKED_PLACE = 6000
LONGEST_ALERT = 400
MOST_PLACE_LINES = 500
WITHHELD = "[path withheld]"
GONE = {errno.ENOENT, errno.ENOTDIR, errno.ELOOP}
FOLDERS_THE_RULES_NAME = re.compile(
    r"(?i)(?:env|objects|vendor|node_modules|bower_components|\.mvn|@octokit|python)/|lib(?:64)?/python|\.dist-info"
    r"|gitleaks\.toml|verification-metadata|refactorlog|/var/log/|\.fallow/mutation/|\./dll$")


class Refused(Exception):
    pass


def say(priority, text):
    print(f"<{priority}>{text}", flush=True)


def is_inside(path, folder):
    return path == folder or path.startswith(folder.rstrip("/") + "/")


def is_canonical(path):
    return len(path) > 1 and path[0] == "/" and path[1] != "/" and os.path.normpath(path) == path


def load_skips(path):
    try:
        skips = Path(path).read_text().splitlines()
    except OSError:
        raise Refused("skip.list does not name all three decoys") from None
    if not all(map(is_canonical, skips)) or not REQUIRED_SKIPS <= set(skips):
        raise Refused("skip.list does not name all three decoys")
    return set(skips)


def load_expected(path):
    rows = []
    try:
        for line in Path(path).read_text().splitlines():
            if line and not line.startswith("#"):
                place, rule, owner, group, mode = line.split("\t")
                if not (place.startswith("^/") and place.endswith("$") and re.fullmatch("[0-7]{3}", mode)):
                    raise ValueError
                rows.append((re.compile(place), rule, owner, group, int(mode, 8)))
    except (OSError, ValueError, re.error):
        raise Refused("expected.list is missing or malformed") from None
    return rows


def box_roots(homes):
    return FIXED_ROOTS | {h for h in homes if h != "/" and not any(is_inside(h, s) for s in SYSTEM_HOMES)}


def scan_roots(asked, skips):
    if not all(map(is_canonical, asked)):
        raise Refused("a scan root is not a canonical path")
    roots = []
    for root in sorted(asked):
        reached_by_link = os.path.realpath(root) != root
        hidden = any(is_inside(root, s) for s in skips)
        if os.path.isdir(root) and not (reached_by_link or hidden or any(is_inside(root, r) for r in roots)):
            roots.append(root)
    if not roots:
        raise Refused("it found no folder to scan")
    return roots


def list_folder(folder, skips):
    with os.scandir(folder) as entries:
        kept = [entry for entry in entries if entry.path not in skips]
        return ([entry.path for entry in kept if entry.is_dir(follow_symlinks=False)],
                [entry.path for entry in kept if entry.is_file(follow_symlinks=False)])


def list_files(pool, roots, skips, on_error):
    listings = collections.deque(pool.submit(list_folder, root, skips) for root in roots)
    while listings:
        try:
            folders, files = listings.popleft().result()
        except OSError as error:
            on_error(error)
            continue
        listings.extend(pool.submit(list_folder, folder, skips) for folder in folders)
        yield from files


def rules_version():
    version = hashlib.sha256(repr(SCANNER_OPTIONS).encode())
    for name in ("gitleaks", "gitleaks.toml"):
        version.update(hashlib.sha256((LIB / name).read_bytes()).digest())
    return version.digest()


def load_secret_key(path):
    try:
        with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as file:
            file.write(secrets.token_bytes(32))
    except FileExistsError:
        pass
    key = path.read_bytes()
    if len(key) != 32:
        raise Refused("its own hash key is damaged")
    return key


def part_the_rules_see(path):
    return path if FOLDERS_THE_RULES_NAME.search(path) else os.path.basename(path)


Seen = collections.namedtuple("Seen", "record content changed_at")


class Digests:
    def __init__(self, key, rules):
        self.key = key
        self.rules = rules

    def keyed(self, data=b""):
        return hashlib.blake2b(data, key=self.key, digest_size=16)

    def of_value(self, value):
        return self.keyed(b"value" + value.encode("utf-8", "surrogateescape")).digest()

    def of_file(self, path):
        if not stat.S_ISREG(os.lstat(path).st_mode):
            return None
        with open(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as file:
            changed_at = os.fstat(file.fileno()).st_ctime_ns
            content = hashlib.file_digest(file, self.keyed).digest()
        record = self.keyed(b"file" + self.rules + content + os.fsencode(part_the_rules_see(path))).digest()
        return Seen(record, content, changed_at)

    def of_moving_file(self, path, seen):
        return self.keyed(b"moving" + seen.record + os.fsencode(f"{seen.changed_at} {path}")).digest()


def one_line_value(value):
    return re.sub(r"\\+[nrt]|\s", "", value)


def scanner_problems(done):
    lines = done.stderr.decode(errors="replace").splitlines()
    ignored = ("WRN leaks found: ", "no such file or directory")
    count = sum(1 for line in lines if line.strip() and not any(text in line for text in ignored))
    return count + (done.returncode != 0)


def run_scanner(mode, *arguments, **options):
    return subprocess.run(
        [LIB / "gitleaks", mode, *SCANNER_OPTIONS, "--config", LIB / "gitleaks.toml",
         "--gitleaks-ignore-path", LIB, "--report-template", LIB / "report.tmpl", *arguments],
        cwd=LIB, capture_output=True, check=False, **options)


def report_rows(done):
    rows, damaged = [], 0
    for line in filter(None, done.stdout.splitlines()):
        try:
            link, number, rule, value = json.loads(line)
            rows.append((link, int(number), rule, value))
        except (ValueError, TypeError):
            damaged += 1
    return rows, damaged


def is_expected(path, found_rule, expected):
    for place, rule, owner, group, mode in expected:
        if rule == found_rule and place.search(path):
            try:
                held = os.stat(path, follow_symlinks=False)
                return stat.S_ISREG(held.st_mode) and stat.S_IMODE(held.st_mode) == mode and (
                    held.st_uid, held.st_gid) == (pwd.getpwnam(owner).pw_uid, grp.getgrnam(group).gr_gid)
            except (OSError, KeyError):
                return False
    return False


def cut_in_middle(place):
    kept = (LONGEST_ALERT - 3) // 2
    return place if len(place) <= LONGEST_ALERT else f"{place[:kept]}...{place[-kept:]}"


def different_files_first(places):
    earlier = collections.Counter()
    turns = []
    for place in places:
        file = place.rsplit(" line ", 1)[0]
        turns.append((earlier[file], len(turns), place))
        earlier[file] += 1
    return [place for *_, place in sorted(turns)]


def short_list(places):
    shown = []
    for place in map(cut_in_middle, places):
        if len("; ".join([*shown, place]).encode()) > LONGEST_ALERT:
            return "; ".join([*shown, f"and {len(places) - len(shown)} more"])
        shown.append(place)
    return "; ".join(shown)


class Sweep:
    def __init__(self, database, digests):
        self.digests = digests
        self.db = sqlite3.connect(database)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS scanned (file BLOB PRIMARY KEY) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS findings (file BLOB, line INTEGER, rule TEXT, value BLOB, size INTEGER,
                PRIMARY KEY (file, line, rule, value)) WITHOUT ROWID;
            CREATE TABLE IF NOT EXISTS alerted (value BLOB PRIMARY KEY) WITHOUT ROWID;
        """)
        self.scanned = {file for file, in self.db.execute("SELECT file FROM scanned")}
        self.with_findings = {file for file, in self.db.execute("SELECT DISTINCT file FROM findings")}
        self.present = set()
        self.copies = {}
        self.scan_again = []
        self.places = collections.defaultdict(list)
        self.problems = collections.Counter()
        self.files = self.changed = 0

    def note(self, error):
        if error.errno not in GONE:
            self.problems[errno.errorcode.get(error.errno, "unknown")] += 1

    def digest(self, path):
        try:
            return self.digests.of_file(path)
        except OSError as error:
            return error

    def changed_files(self, roots, skips):
        with ThreadPoolExecutor(READERS) as pool:
            for some in itertools.batched(list_files(pool, roots, skips, self.note), FILES_PER_READ):
                for path, seen in zip(some, pool.map(self.digest, some)):
                    if isinstance(seen, OSError):
                        self.note(seen)
                    elif seen:
                        self.files += 1
                        self.present.add(seen.record)
                        if seen.record in self.scanned:
                            if seen.record in self.with_findings:
                                self.places[seen.record].append(path)
                        elif seen.record in self.copies:
                            self.copies[seen.record].append((path, seen))
                        else:
                            self.copies[seen.record] = []
                            yield path, seen

    def scan(self, some):
        self.changed += len(some)
        with tempfile.TemporaryDirectory() as links:
            for number, (path, _) in enumerate(some):
                os.symlink(path, f"{links}/{number}")
            done = run_scanner("dir", "--follow-symlinks", links, stdin=subprocess.DEVNULL)
        rows, damaged = report_rows(done)
        problems = scanner_problems(done) + damaged
        self.problems["scanner"] += problems
        files, unchanged, places = [], [], collections.defaultdict(list)
        for path, seen in some:
            copies = self.copies.pop(seen.record, [])
            if self.digest(path) == seen:
                unchanged.append(seen.record)
                files.append(seen.record)
                places[seen.record] += [path, *(copy for copy, _ in copies)]
            else:
                files.append(self.digests.of_moving_file(path, seen))
                places[files[-1]].append(path)
                self.scan_again += copies
        found = []
        for link, line, rule, value in rows:
            number = int(os.path.basename(link))
            value = one_line_value(value) or f"{rule} {some[number][1].content.hex()}"
            found.append((files[number], line, rule, self.digests.of_value(value), len(value)))
        for file in {file for file, *_ in found}:
            self.with_findings.add(file)
            self.places[file] += places[file]
        recorded = [] if problems else unchanged
        self.scanned.update(recorded)
        with self.db:
            self.db.executemany("INSERT OR IGNORE INTO findings VALUES (?, ?, ?, ?, ?)", found)
            self.db.executemany("INSERT OR IGNORE INTO scanned VALUES (?)", [(file,) for file in recorded])

    def scan_changed(self, roots, skips):
        for some in itertools.batched(self.changed_files(roots, skips), FILES_PER_SCAN):
            self.scan(some)
        while self.scan_again:
            some, self.scan_again = self.scan_again[:FILES_PER_SCAN], self.scan_again[FILES_PER_SCAN:]
            self.scan(some)

    def findings(self, expected):
        rows = self.db.execute("SELECT file, line, rule, value FROM findings ORDER BY value, rule, line")
        current = [(path, *found) for file, *found in rows if file in self.places for path in self.places[file]]
        return [row for row in current if not is_expected(row[0], row[2], expected)]

    def masked(self, path, values):
        hidden = set()
        for size, known in values.items():
            for start in range(len(path) - size + 1):
                if self.digests.of_value(path[start:start + size]) in known:
                    hidden.update(range(start, start + size))
        shown = "".join("\0" if at in hidden else char for at, char in enumerate(path))
        return re.sub("\0+", "[key]", shown)

    def shown_places(self, paths):
        values = collections.defaultdict(set)
        for size, value in self.db.execute("SELECT DISTINCT size, value FROM findings"):
            values[size].add(value)
        shown = [json.dumps(self.masked(path, values)) for path in paths]
        shown = [place if len(place) <= LONGEST_CHECKED_PLACE else WITHHELD for place in shown]
        done = run_scanner("stdin", input="".join(place + "\n\n" for place in shown).encode())
        rows, damaged = report_rows(done)
        problems = scanner_problems(done) + damaged
        if problems:
            self.problems["place check"] += problems
            return dict.fromkeys(paths, WITHHELD)
        for _, line, _, value in rows:
            at = (line - 1) // 2
            shown[at] = shown[at].replace(value, "[key]") if value in shown[at] else WITHHELD
        return dict(zip(paths, shown))

    def alert(self, findings):
        places = self.shown_places(sorted({path for path, *_ in findings}))
        alerted = {value for value, in self.db.execute("SELECT value FROM alerted")}
        first = {}
        listed = []
        for path, line, rule, value in findings:
            first.setdefault(value, f"{places[path]} line {line} rule {rule}")
            state = "known" if value in alerted else "new"
            listed.append(f"{len(first)}\t{state}\t{places[path]}\t{line}\t{rule}\n")
        new = [place for value, place in first.items() if value not in alerted]
        for place in new[:MOST_PLACE_LINES]:
            say(4, f"new likely key: {place}")
        if new:
            say(1, f"new likely keys: {len(new)}; {short_list(different_files_first(new))}")
        with self.db:
            if not self.problems.total():
                self.db.execute("DELETE FROM alerted")
            self.db.executemany("INSERT OR IGNORE INTO alerted VALUES (?)", [(value,) for value in first])
        return first, listed

    def forget_gone_files(self):
        with self.db:
            left = [(file,) for file in self.scanned - self.present]
            self.db.executemany("DELETE FROM scanned WHERE file = ?", left)
            gone = [(file,) for file, in self.db.execute("SELECT DISTINCT file FROM findings") if file not in self.places]
            self.db.executemany("DELETE FROM findings WHERE file = ?", gone)


def run(asked):
    skips = load_skips(LIB / "skip.list")
    expected = load_expected(LIB / "expected.list")
    roots = scan_roots(asked or box_roots(account.pw_dir for account in pwd.getpwall()), skips)
    name = "check" if asked else "last"
    digests = Digests(load_secret_key(STATE / "hash.key"), rules_version())
    sweep = Sweep(STATE / f"{name}.sqlite", digests)
    sweep.scan_changed(roots, skips)
    findings = sweep.findings(expected)
    different, listed = sweep.alert(findings)
    (STATE / f"{name}-findings.tsv").write_text("".join(listed))
    say(6, f"sweep read {sweep.files} files and scanned the {sweep.changed} with new content; "
           f"{len(different)} different likely keys in {len(findings)} findings")
    if sweep.problems.total():
        reasons = ", ".join(f"{count} {reason}" for reason, count in (+sweep.problems).items())
        say(3, f"sweep incomplete: {reasons}")
        return 1
    sweep.forget_gone_files()
    return 0


def main(arguments):
    os.umask(0o077)
    match arguments:
        case ["run", *asked]:
            return run(asked)
        case ["check-lists", folder]:
            load_skips(Path(folder, "skip.list"))
            load_expected(Path(folder, "expected.list"))
            return 0
    print("usage: crew-key-sweep.py run [FOLDER...] | check-lists FOLDER", file=sys.stderr)
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Refused as reason:
        say(3, f"sweep did not run: {reason}")
    except Exception as error:
        say(3, f"sweep stopped: {type(error).__name__}")
    sys.exit(1)
