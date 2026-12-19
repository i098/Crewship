"""Apply the file tasks of blueprint/ansible/site.yml to a directory, the way the playbook applies them to a host.

Variables come from blueprint/ansible/group_vars/all and resolve lazily, as Ansible resolves them;
the spec's `vars` (the host's `crewship` document, facts, run-time results) override them like extra vars.
Usage: render.py <repo> <spec.json> <out>. Only the site.yml imports named in the spec's `tasks` run.
`when`, `loop`, `vars`, `set_fact`, blocks and nested imports work as in Ansible. The file tasks write
<out>/files/<path below spec root>: template, copy, file (directory, link) and the [Install] links of
`systemd_service: enabled: true`. Paths outside the root or under `exclude` belong to the other config.
Every non-file task reachable from site.yml (regardless of conditions, including direct site.yml tasks
and handlers), any seed (`force: false`), any site.yml task file not in `crewship.tasks`, and any
file task that needs a run-time result is listed in <out>/unported, so the golden files show it.
<out>/manifest.json lists the top-level entries under <out>/files and the non-systemd /etc files,
so the checked-in Nix manifest can be verified against the rendered tree.
"""

import ast
import itertools
import json
import os
import re
import shlex
import shutil
import sys
from pathlib import Path

import jinja2
import jinja2.nativetypes
import yaml


def to_bool(v):
    return v if isinstance(v, bool) else str(v).strip().lower() in ("1", "yes", "true", "on", "y")


def combine(*dicts, recursive=False):
    out = {}
    for d in dicts:
        for k, v in (d or {}).items():
            nested = recursive and isinstance(v, dict) and isinstance(out.get(k), dict)
            out[k] = combine(out[k], v, recursive=True) if nested else v
    return out


FILTERS = {
    "bool": to_bool,
    "comment": lambda s: "#\n" + "".join(f"# {line}\n" for line in str(s).splitlines()) + "#",
    "to_json": json.dumps,
    "to_nice_json": lambda v, indent=4: json.dumps(v, indent=indent, sort_keys=True),
    "from_json": json.loads,
    "from_yaml": yaml.safe_load,
    "combine": combine,
    "quote": lambda s: shlex.quote(str(s)),
    "regex_replace": lambda s, pat, rep="": re.sub(pat, re.sub(r"\\(\d)", r"\\g<\1>", rep), str(s)),
    "ternary": lambda c, a, b: a if c else b,
    "dirname": os.path.dirname,
    "basename": os.path.basename,
    "mandatory": lambda v: v,
    "intersect": lambda a, b: [x for x in a if x in b],
    "difference": lambda a, b: [x for x in a if x not in b],
    "dict2items": lambda d: [{"key": k, "value": v} for k, v in d.items()],
    "zip": lambda *ls: [list(t) for t in zip(*ls)],
    "product": lambda *ls: [list(t) for t in itertools.product(*ls)],
    "items2dict": lambda items: {i["key"]: i["value"] for i in items},
}
TESTS = {
    "directory": os.path.isdir,
    "match": lambda s, p: re.match(p, str(s)) is not None,
    "search": lambda s, p: re.search(p, str(s)) is not None,
    "string": lambda v: isinstance(v, str),
    "subset": lambda a, b: set(a) <= set(b),
}


class Vars(dict):
    """Ansible variables: a string value is templated when it is read."""

    def __init__(self, raw, native, globals_):
        super().__init__(raw)
        self.native, self.globals_ = native, globals_

    def __contains__(self, key):
        return dict.__contains__(self, key) or key in self.globals_

    def __getitem__(self, key):
        if not dict.__contains__(self, key):
            return self.globals_[key]
        return self.resolve(dict.__getitem__(self, key))

    def get(self, key, default=None):
        return self[key] if key in self else default

    def resolve(self, value):
        if isinstance(value, str) and ("{{" in value or "{%" in value):
            return self.render(self.native, value)
        if isinstance(value, dict):
            return {k: self.resolve(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.resolve(v) for v in value]
        return value

    def render(self, env, text):
        template = env.from_string(text)
        out = list(template.root_render_func(template.new_context(self, shared=True)))
        return env.concat(out) if env is self.native else "".join(out)


class Undefined(jinja2.StrictUndefined):
    """Ansible's undefined: strict on use, but `a.missing.port | default(x)` reaches the filter."""

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return self

    def __getitem__(self, key):  # a slice too, as in `results[2:]`
        return self


def environment(cls, repo):
    env = cls(
        undefined=Undefined,
        keep_trailing_newline=True,
        trim_blocks=True,
        extensions=["jinja2.ext.loopcontrols"],
        loader=jinja2.FileSystemLoader(repo / "blueprint/ansible/templates"),
    )
    env.filters.update(FILTERS)
    env.tests.update(TESTS)
    env.globals["lookup"] = lambda kind, path: Path(path).read_text().rstrip("\n")
    return env


def as_list(x):
    return [] if x is None else x if isinstance(x, list) else [x]


def template_header(env, source):
    """Ansible's `#jinja2:key: value, ...` first line: environment overrides for that template, not output."""
    head, _, rest = source.partition("\n")
    if not head.startswith("#jinja2:"):
        return env, source
    opts = (o.split(":", 1) for o in head.removeprefix("#jinja2:").split(","))
    return env.overlay(**{k.strip(): ast.literal_eval(v.strip()) for k, v in opts}), rest


def target(t):
    """The task file a task imports or includes (`include_tasks` may take a `file:` mapping), or None."""
    imp = t.get("ansible.builtin.import_tasks") or t.get("ansible.builtin.include_tasks")
    return (imp["file"] if isinstance(imp, dict) else imp).removeprefix("tasks/") if imp else None


def module(t):
    for k, a in t.items():
        if k.startswith("ansible.builtin."):
            return k.removeprefix("ansible.builtin."), a
    return None, None


class Run:
    def __init__(self, repo, spec, out):
        self.repo, self.out = repo, out / "files"
        self.text, self.native = (
            environment(jinja2.Environment, repo),
            environment(jinja2.nativetypes.NativeEnvironment, repo),
        )
        self.raw = {"ansible_check_mode": False}
        for f in sorted((repo / "blueprint/ansible/group_vars/all").glob("*.yml")):
            self.raw.update(yaml.safe_load(f.read_text()) or {})
        self.extra = spec["vars"]
        self.raw.update(self.extra)
        self.root = spec["root"].rstrip("/") + "/"
        self.exclude = spec.get("exclude")
        self.ported = set(spec.get("ported", []))
        self.unported, self.enable = [], []

    def vars(self, scope):
        return Vars({**self.raw, **scope}, self.native, self.text.globals)

    def tasks(self, name):
        return yaml.safe_load((self.repo / "blueprint/ansible/tasks" / name).read_text()) or []

    def walk(self, tasks, whens, scope, file, only_imports=False):
        for t in tasks:
            w, sc = whens + as_list(t.get("when")), {**scope, **t.get("vars", {})}
            if "block" in t:
                self.walk(t["block"] + t.get("always", []), w, sc, file, only_imports=only_imports)
                continue
            imp = target(t)
            if imp and "loop" not in t:
                self.walk(self.tasks(imp), w, sc, imp, only_imports=imp in self.ported)
            elif not only_imports:
                self.task(t, w, sc, file)

    def skip(self, file, t, why):
        self.unported.append(f"{file}: {t.get('name', '?')}: {why}")

    def task(self, t, whens, scope, file):
        kind, args = module(t)
        loop_var = (t.get("loop_control") or {}).get("loop_var", "item")
        try:
            # Ansible skips a task whose inherited conditions fail before it reads the loop.
            outer = [c for c in whens if loop_var not in str(c)]
            v = self.vars(scope)
            if not all(to_bool(v.render(self.native, "{{ (%s) | bool }}" % c)) for c in outer):
                return
            items = list(self.vars(scope).resolve(t["loop"])) if "loop" in t else [None]
        except (jinja2.TemplateError, KeyError, TypeError, OSError) as err:
            return self.skip(file, t, f"loop needs a run-time value ({err})")
        for item in items:
            v = self.vars({**scope, loop_var: item})
            try:
                if all(to_bool(v.render(self.native, "{{ (%s) | bool }}" % c)) for c in whens):
                    self.apply(v, kind, args, t, file)
            except (jinja2.TemplateError, KeyError, TypeError, OSError) as err:
                self.skip(file, t, f"needs a run-time value ({err})")

    def path(self, v, dest):
        full = v.render(self.text, dest)
        if not full.startswith(self.root) or (self.exclude and full.startswith(self.exclude)):
            return None
        return self.out / full[len(self.root) :]

    def apply(self, v, kind, args, t, file):
        if kind == "set_fact":
            for k, val in args.items():
                if k not in self.extra and k != "cacheable":
                    self.raw[k] = v.resolve(val)
            return
        if kind == "systemd_service" and str(args.get("enabled")).lower() in ("true", "yes"):
            self.enable.append((v.render(self.text, args["name"]), args.get("scope", "system")))
        if kind not in ("template", "copy", "file"):
            return self.skip(file, t, f"{kind} acts at run time")
        if str(args.get("force", True)).lower() in ("false", "no"):
            # A seed (cookie jar, koncreet.conf, chat configs): the host owns it after the first write.
            return self.skip(file, t, "a seed (force: false) stays the host's file")
        state = args.get("state", "file")
        if kind == "file" and state not in ("directory", "link", "touch"):
            return
        dest = self.path(v, args.get("dest") or args.get("path"))
        if dest is None:
            return
        if kind == "file":
            return self.file(v, args, state, dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        self.write(v, kind, args, dest)
        mode = str(v.resolve(args.get("mode", "0644")))
        # Octal or symbolic (`u=rwx,go=rx`); `X` and `preserve` keep the source bits.
        if (int(mode, 8) & 0o111) if mode.isdigit() else "x" in mode:
            dest.chmod(0o755)

    def file(self, v, args, state, dest):
        """The `file` module: a directory, a symlink or an empty file."""
        if state == "directory":
            return dest.mkdir(parents=True, exist_ok=True)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if state == "touch":
            return dest.touch()
        if dest.is_symlink():
            dest.unlink()
        dest.symlink_to(v.render(self.text, args["src"]))

    def write(self, v, kind, args, dest):
        """`copy` of a file or tree, or `copy content` / `template` rendered with the task variables."""
        if kind == "copy" and "content" not in args:
            src = Path(v.render(self.text, args["src"]))
            return (
                shutil.copytree(src, dest, dirs_exist_ok=True)
                if src.is_dir()
                else shutil.copy(src, dest)
            )
        if kind == "copy":
            source, env = args["content"], self.text
        else:
            source = self.text.loader.get_source(self.text, v.render(self.text, args["src"]))[0]
            env, source = template_header(self.text, source)
        dest.write_text(v.render(env, source))

    def links(self):
        """`systemctl enable`: the [Install] WantedBy links of the units the tasks enable."""
        for name, scope in self.enable:
            d = self.out / (".config/systemd/user" if scope == "user" else "etc/systemd/system")
            unit = d / re.sub(r"@[^.]+", "@", name)
            if not unit.exists():
                continue
            for target in " ".join(re.findall(r"^WantedBy=(.*)$", unit.read_text(), re.M)).split():
                link = d / f"{target}.wants" / name
                link.parent.mkdir(parents=True, exist_ok=True)
                if not link.is_symlink():
                    link.symlink_to(f"../{unit.name}")


def _is_unported_task(t):
    kind, args = module(t)
    if kind not in ("template", "copy", "file", "set_fact"):
        return kind, True
    return kind, str(args.get("force", True)).lower() in ("false", "no")


def _walk_static_tasks(repo, tasks, file, wanted, ported, seen_files, out, only_imports=False):
    for t in tasks:
        if not isinstance(t, dict):
            continue
        if "block" in t:
            nested = t["block"] + t.get("rescue", []) + t.get("always", [])
            _walk_static_tasks(repo, nested, file, wanted, ported, seen_files, out, only_imports)
            continue
        imp = target(t)
        if imp:
            imp_ported = imp in ported
            if file == "site.yml" and not imp_ported and imp not in wanted:
                out.append(f"{imp}: task file not in crewship.tasks")
            if imp not in seen_files:
                seen_files.add(imp)
                p = repo / "blueprint/ansible/tasks" / imp
                if p.exists():
                    loaded = yaml.safe_load(p.read_text()) or []
                    _walk_static_tasks(
                        repo, loaded, imp, wanted, ported, seen_files, out, imp_ported
                    )
            continue
        if only_imports:
            continue
        kind, unported = _is_unported_task(t)
        if unported:
            out.append(f"{file}: {t.get('name', '?')}: {kind}")


def static_unported(repo, plays, wanted, ported=frozenset()):
    """Collect every non-file task, seed, and unlisted site.yml task file reachable from site.yml."""
    out = []
    seen_files = set()
    for play in plays:
        for section in ("pre_tasks", "tasks", "post_tasks", "handlers"):
            _walk_static_tasks(
                repo, play.get(section, []), "site.yml", wanted, ported, seen_files, out
            )
    return out


def main():
    repo, spec, out = (
        Path(sys.argv[1]),
        json.loads(Path(sys.argv[2]).read_text()),
        Path(sys.argv[3]),
    )
    run = Run(repo, spec, out)
    defaults = run.vars({})["crewship_defaults"]["profiles"]
    assert defaults == spec["profileDefaults"], (
        f"nix/system/host.nix profile defaults differ from default.yml: {defaults}"
    )
    run.out.mkdir(parents=True)
    wanted = set(spec["tasks"])
    ported = set(spec.get("ported", []))
    plays = yaml.safe_load((repo / "blueprint/ansible/site.yml").read_text())
    for play in plays:
        for section in ("pre_tasks", "tasks", "post_tasks"):
            for t in play.get(section, []):
                imp = target(t)
                if imp in wanted or imp in ported:
                    run.walk([t], [], {}, imp, only_imports=imp in ported)
    run.links()
    unported = run.unported + static_unported(repo, plays, wanted, ported)
    (out / "unported").write_text("".join(f"{line}\n" for line in unported))
    files = out / "files"
    etc_root = files / "etc"
    etc = sorted(
        p.relative_to(etc_root).as_posix()
        for p in etc_root.rglob("*")
        if p.is_file()
        and not p.relative_to(etc_root).as_posix().startswith("systemd/system/")
    ) if etc_root.is_dir() else []
    rendered = {
        "entries": sorted(p.name for p in files.iterdir()) if files.is_dir() else [],
        "etc": etc,
    }
    (out / "manifest.json").write_text(json.dumps(rendered, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
