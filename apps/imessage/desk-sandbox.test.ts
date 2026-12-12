import { expect, test } from "bun:test";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { spawnDesk } from "./desk.ts";
import { spawnHelper } from "./desk-helper.ts";
import { DeskSession } from "./desk-session.ts";
import { controlEnv, sandboxed, sandboxProperties } from "./desk-sandbox.ts";

const bridge = {
  FM_IMESSAGE_DESK_SANDBOX: "1", FM_IMESSAGE_DIR: "/srv/bridge", FM_IMESSAGE_DEPLOY_TOOL: "/srv/bin/imessage-deploy.ts",
  STATE_DIRECTORY: "/var/state/fm", XDG_RUNTIME_DIR: "/run/user/7", XDG_CONFIG_HOME: "/cfg", HOME: "/home/x", FM_IMESSAGE_SLOT: "blue",
};

test("the properties come from the bridge environment", () => {
  expect(sandboxProperties(bridge, 44.2)).toEqual([
    "NoNewPrivileges=yes",
    "PrivateTmp=yes",
    "ReadOnlyPaths=/srv/bridge -/cfg/systemd/user",
    "ReadWritePaths=/var/state/fm",
    "InaccessiblePaths=-/srv/bin/imessage-deploy.ts -/run/user/7/systemd -/run/user/7/bus",
    "InaccessiblePaths=-/home/x/super.env -/home/x/.config/crewship/credentials -/home/x/.config/fleet-secrets.env -/home/x/.ssh",
    "BindsTo=fm-imessage@blue.service",
    "RuntimeMaxSec=45",
  ]);
  const { FM_IMESSAGE_SLOT, STATE_DIRECTORY, XDG_CONFIG_HOME, ...bare } = bridge;
  expect(sandboxProperties(bare)).toEqual([
    "NoNewPrivileges=yes",
    "PrivateTmp=yes",
    "ReadOnlyPaths=/srv/bridge -/home/x/.config/systemd/user",
    "ReadWritePaths=/home/x/.local/state/fm-imessage",
    "InaccessiblePaths=-/srv/bin/imessage-deploy.ts -/run/user/7/systemd -/run/user/7/bus",
    "InaccessiblePaths=-/home/x/super.env -/home/x/.config/crewship/credentials -/home/x/.config/fleet-secrets.env -/home/x/.ssh",
  ]);
});

test("a path the sandbox cannot protect stops the spawn instead of weakening it", () => {
  expect(() => sandboxProperties({ ...bridge, FM_IMESSAGE_DIR: undefined })).toThrow("FM_IMESSAGE_DIR is not set");
  expect(() => sandboxProperties({ ...bridge, FM_IMESSAGE_DIR: "/srv/my bridge" })).toThrow("whitespace");
});

// systemd's rule for the paths above: the deepest listed path decides; inaccessible beats read-only beats the default (writable).
function access(path: string, properties: string[]) {
  const listed = properties.filter((p) => /^(ReadOnly|ReadWrite|Inaccessible)Paths=/.test(p)).flatMap((p) => {
    const [name, value] = p.split("=");
    return value!.split(" ").map((entry) => ({ name: name!, path: entry.replace(/^-/, "") }));
  }).filter(({ path: root }) => path === root || path.startsWith(`${root}/`)).sort((a, b) => b.path.length - a.path.length);
  const kind = listed[0]?.name;
  return kind === "InaccessiblePaths" ? "none" : kind === "ReadOnlyPaths" ? "read" : "write";
}

test("the desk state stays writable; each slot, stage/ and the deploy tool are not", () => {
  const properties = sandboxProperties(bridge);
  expect(access("/var/state/fm/desk/call-1/x", properties)).toBe("write");
  for (const slot of ["blue", "green", "legacy"]) expect(access(`/srv/bridge/${slot}/desk.ts`, properties)).toBe("read");
  expect(access("/srv/bridge/stage/desk.ts", properties)).toBe("read");
  expect(access("/cfg/systemd/user/fm-imessage@.service", properties)).toBe("read");
  expect(access("/srv/bin/imessage-deploy.ts", properties)).toBe("none");
  for (const path of ["/home/x/super.env", "/home/x/.config/fleet-secrets.env", "/home/x/.config/crewship/credentials/imessage.env", "/home/x/.ssh/id_ed25519"]) {
    expect(access(path, properties)).toBe("none");
  }
  expect(access("/run/user/7/bus", properties)).toBe("none");
  expect(access("/run/user/7/systemd/private", properties)).toBe("none");
});

test("the command runs the argv in a transient user service and passes the child's variables by name", () => {
  const child = { HOME: "/home/x", PATH: "/usr/bin", ANTHROPIC_API_KEY: "sk-secret", GONE: undefined };
  const run = sandboxed({ ...bridge, DBUS_SESSION_BUS_ADDRESS: "unix:path=/run/user/7/bus" }, ["omp", "-p", "--model", "m"], child, { cwd: "/var/state/fm/desk", maxSec: 45 });
  const split = run.argv.indexOf("--");
  expect(run.argv.slice(0, 7)).toEqual(["systemd-run", "--user", "--quiet", "--pipe", "--wait", "--collect", "-E"]);
  expect(run.argv.slice(split)).toEqual(["--", "omp", "-p", "--model", "m"]);
  const flags = run.argv.slice(0, split);
  expect(flags.filter((_, i) => flags[i - 1] === "-E")).toEqual(["HOME", "PATH", "ANTHROPIC_API_KEY"]);
  expect(flags).toContain("--working-directory=/var/state/fm/desk");
  expect(flags.filter((_, i) => flags[i - 1] === "-p")).toEqual(sandboxProperties(bridge, 45));
  expect(run.argv.join(" ")).not.toContain("sk-secret");
  expect(run.env).toEqual({ ...child, XDG_RUNTIME_DIR: "/run/user/7", DBUS_SESSION_BUS_ADDRESS: "unix:path=/run/user/7/bus" });
});

test("without the switch the argv and the environment are untouched", () => {
  const child = { PATH: "/usr/bin" };
  const argv = ["omp", "-p"];
  for (const flag of [undefined, "0", ""]) expect(sandboxed({ ...bridge, FM_IMESSAGE_DESK_SANDBOX: flag }, argv, child)).toEqual({ argv, env: child });
});

// A cancelled turn kills the process the bridge tracks, which is the systemd-run client, not omp. These run real transient units on
// the user manager and skip without one (a bare CI runner, a sandbox with no user bus).
const hasManager = !!Bun.which("systemd-run") && Bun.spawnSync(["systemd-run", "--user", "--quiet", "--pipe", "--wait", "--collect", "true"], { stdout: "ignore", stderr: "ignore" }).exitCode === 0;
const units = () => Bun.spawnSync(["systemctl", "--user", "list-units", "fm-desk-*", "--plain", "--no-legend", "--state=active,activating"]).stdout.toString().split("\n").map((line) => line.split(" ")[0]).filter(Boolean);
const alive = (pid: number) => { try { return process.kill(pid, 0); } catch { return false; } };
async function waitFor(check: () => boolean, ms: number) {
  for (const end = Date.now() + ms; Date.now() < end && !check();) await Bun.sleep(50);
  return check();
}

// An omp that has read its prompt and then ignores stdin, as a model call in flight does.
function sandbox() {
  const dir = mkdtempSync(join(process.env.TMPDIR || "/tmp", "desk-sandbox-"));
  for (const name of ["root", "state", "cfg", "bin"]) mkdirSync(join(dir, name));
  writeFileSync(join(dir, "bin/omp"), `#!/bin/sh\ncat > /dev/null\necho $$ > "${dir}/pid"\nexec sleep 300\n`, { mode: 0o755 });
  const env = { PATH: `${dir}/bin:${process.env.PATH}`, HOME: process.env.HOME };
  const bridge = { ...env, FM_IMESSAGE_DESK_SANDBOX: "1", FM_IMESSAGE_DIR: `${dir}/root`, FM_IMESSAGE_DEPLOY_TOOL: `${dir}/bin/deploy.ts`, STATE_DIRECTORY: `${dir}/state`, XDG_RUNTIME_DIR: process.env.XDG_RUNTIME_DIR, XDG_CONFIG_HOME: `${dir}/cfg` };
  return { dir, env, bridge, pid: () => Number(readFileSync(`${dir}/pid`, "utf8")) };
}

// Runs `start`, which spawns one sandboxed omp; `stop` then cancels it. The new unit and the omp process must end within seconds.
async function cancels(stop: (proc: { kill: (signal?: NodeJS.Signals) => void }) => void, start: (s: ReturnType<typeof sandbox>) => { kill: (signal?: NodeJS.Signals) => void }) {
  const s = sandbox();
  const before = new Set(units());
  const proc = start(s);
  try {
    expect(await waitFor(() => existsSync(`${s.dir}/pid`), 15000)).toBe(true);
    const pid = s.pid();
    const fresh = units().filter((unit) => !before.has(unit));
    expect(fresh).toHaveLength(1);
    stop(proc);
    const ended = await waitFor(() => !units().includes(fresh[0]!) && !alive(pid), 5000); // far below RuntimeMaxSec
    if (!ended) Bun.spawnSync(["systemctl", "--user", "stop", fresh[0]!]);
    expect(ended).toBe(true);
  } finally { rmSync(s.dir, { recursive: true, force: true }); }
}

for (const signal of ["SIGTERM", "SIGKILL"] as const) {
  test.skipIf(!hasManager)(`${signal} on the one-shot desk ends its service and its omp child`, () =>
    cancels((proc) => proc.kill(signal), ({ dir, bridge }) =>
      spawnDesk({ provider: "omp", model: "m", system: "s", prompt: "p", spent: 0, memoryDir: dir, cwd: dir, env: bridge } as never)), 30000);

  test.skipIf(!hasManager)(`${signal} on the desk helper ends its service and its omp child`, () =>
    cancels((proc) => proc.kill(signal), ({ dir, env, bridge }) =>
      spawnHelper({ model: "m", reasoning: "off", thresholdKey: "anthropic/m", owner: "o", dir: `${dir}/helper`, kind: "lookup", track: (proc) => proc, env, bridgeEnv: bridge } as never, "task")), 30000);

  test.skipIf(!hasManager)(`${signal} on the desk session ends its service and its omp child`, () =>
    cancels((proc) => proc.kill(signal), ({ dir, env, bridge }) => {
      const run = sandboxed(bridge, ["/bin/sh", "-c", `echo $$ > ${dir}/pid; exec sleep 300`], env, { cwd: dir }); // never says ready: the session waits for it with the prompt unread
      const session = new DeskSession({ argv: run.argv, cwd: dir, sessionDir: `${dir}/sessions`, tools: [], model: "m", env: run.env });
      void session.ask(() => "hi", new AbortController().signal, async () => "ok").catch(() => {});
      return { kill: (sig) => (session as unknown as { proc: { kill: (s?: NodeJS.Signals) => void } }).proc.kill(sig) };
    }), 30000);
}

test("control programs do not inherit the bridge credentials or other environment entries", () => {
  const env = controlEnv({ HOME: "/home/demo", FM_HOME: "/fleet", PATH: "/bin",
    PHOTON_PROJECT_SECRET: "synthetic", CUSTOM_RELAY_PASSWORD: "synthetic", UNUSED: "other" });
  expect(env).toEqual({ HOME: "/home/demo", FM_HOME: "/fleet", PATH: "/bin" });
});
