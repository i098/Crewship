import { expect, test } from "bun:test";
import { sandboxed, sandboxProperties } from "./desk-sandbox.ts";

const bridge = {
  FM_IMESSAGE_DESK_SANDBOX: "1", FM_IMESSAGE_DIR: "/srv/bridge", FM_IMESSAGE_DEPLOY_TOOL: "/srv/bin/imessage-deploy.ts",
  STATE_DIRECTORY: "/var/state/fm", XDG_RUNTIME_DIR: "/run/user/7", XDG_CONFIG_HOME: "/cfg", HOME: "/home/x", FM_IMESSAGE_SLOT: "blue",
};

test("the properties come from the bridge environment", () => {
  expect(sandboxProperties(bridge, 44.2)).toEqual([
    "NoNewPrivileges=yes",
    "ReadOnlyPaths=/srv/bridge -/cfg/systemd/user",
    "ReadWritePaths=/var/state/fm",
    "InaccessiblePaths=-/srv/bin/imessage-deploy.ts -/run/user/7/systemd -/run/user/7/bus",
    "BindsTo=fm-imessage@blue.service",
    "RuntimeMaxSec=45",
  ]);
  const { FM_IMESSAGE_SLOT, STATE_DIRECTORY, XDG_CONFIG_HOME, ...bare } = bridge;
  expect(sandboxProperties(bare)).toEqual([
    "NoNewPrivileges=yes",
    "ReadOnlyPaths=/srv/bridge -/home/x/.config/systemd/user",
    "ReadWritePaths=/home/x/.local/state/fm-imessage",
    "InaccessiblePaths=-/srv/bin/imessage-deploy.ts -/run/user/7/systemd -/run/user/7/bus",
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
